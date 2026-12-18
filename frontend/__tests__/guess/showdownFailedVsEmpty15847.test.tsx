/** @jest-environment jsdom */
/**
 * Showdown (/guess/showdown) — failed vs truly empty served-deck states
 * plus sanitized server-round submission & rematch error copy.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: false,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
    signOut: jest.fn(),
    getToken: jest.fn(async () => null),
  }),
}));

import ShowdownPage from "@/app/guess/showdown/page";
import { ShowdownSharedResult } from "@/app/guess/showdown/ShowdownSharedResult";
import { GuessApiError, readerSafeRoundActionError } from "@/lib/guess/api";
import type { ShowdownSubmittedRoundView } from "@/lib/guess/showdownApi";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SERVED_CARDS = Array.from({ length: 20 }, (_, i) => ({
  id: `srv-showdown-${i}`,
  topic: "Sports",
  prompt: `Valley Foxes matchup ${i + 1}?`,
  sub: "Fixture world card",
  answer: 30 + ((i * 3) % 50),
}));

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("Showdown (/guess/showdown) — failed vs truly empty served-deck states", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
    jest.restoreAllMocks();
  });

  it("shows a retryable alert when /api/guess/rodeo/cards fails or returns malformed 200, and recovers on Try again", async () => {
    const fetchMock = jest
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 500,
        json: async () => ({ detail: "boom" }),
      } as Response)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ cards: SERVED_CARDS, read_at: "2025-12-10T12:00:00Z" }),
      } as Response);
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const errBox = host.querySelector('[data-testid="showdown-served-deck-error"]');
    expect(errBox).not.toBeNull();
    expect(errBox?.getAttribute("role")).toBe("alert");
    expect(errBox?.textContent).toContain("Live cards could not be loaded right now.");
    expect(host.querySelector('[data-testid="showdown-served-deck-empty"]')).toBeNull();

    const retryBtn = host.querySelector<HTMLButtonElement>('[data-testid="showdown-served-deck-retry"]');
    expect(retryBtn?.textContent).toBe("Try again");
    await act(async () => {
      retryBtn?.click();
    });
    await flushUi();

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(host.querySelector('[data-testid="showdown-served-deck-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-served-deck-empty"]')).toBeNull();
    const footnote = host.querySelector('[data-testid="showdown-footnote"]')?.textContent ?? "";
    expect(footnote).toContain("The numbers on these cards were read at");
    expect(footnote).not.toContain("A prototype");
  });

  it("shows a distinct neutral status (and no Try again button) when /api/guess/rodeo/cards returns empty", async () => {
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards: [], read_at: "2025-12-10T12:00:00Z" }),
    } as Response)) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const emptyBox = host.querySelector('[data-testid="showdown-served-deck-empty"]');
    expect(emptyBox).not.toBeNull();
    expect(emptyBox?.getAttribute("role")).toBe("status");
    expect(emptyBox?.textContent).toContain("No live cards are waiting right now.");
    expect(host.querySelector('[data-testid="showdown-served-deck-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-served-deck-retry"]')).toBeNull();
  });

  it("shows a distinct status notice without retry when /api/guess/rodeo/cards returns 404 or 410 (#16107 follow-up)", async () => {
    for (const status of [404, 410]) {
      globalThis.fetch = jest.fn(async () => ({
        ok: false,
        status,
        json: async () => ({ detail: `HTTP ${status}` }),
      } as Response)) as unknown as typeof fetch;

      await act(async () => {
        root?.render(<ShowdownPage />);
      });
      await flushUi();

      const box = host.querySelector('[data-testid="showdown-served-deck-not-found"]');
      expect(box).not.toBeNull();
      expect(box?.getAttribute("role")).toBe("status");
      expect(box?.textContent).toContain("Live cards were not found.");
      expect(box?.querySelector('a[href="/guess"]')?.textContent).toContain("Other ways to play");
      expect(host.querySelector('[data-testid="showdown-served-deck-retry"]')).toBeNull();
      expect(host.querySelector('[data-testid="showdown-served-deck-error"]')).toBeNull();
    }
  });

  it("readerSafeRoundActionError and Showdown rematch distinguish 404 and 410 from 500 without leaking raw details (#16107 follow-up)", async () => {
    const err404 = readerSafeRoundActionError(new GuessApiError(404, "raw 404 detail"), "Could not save your guesses right now. Try again.");
    const err410 = readerSafeRoundActionError(new GuessApiError(410, "raw 410 detail"), "Could not save your guesses right now. Try again.");
    const err500 = readerSafeRoundActionError(new GuessApiError(500, "Traceback"), "Could not save your guesses right now. Try again.");
    expect(err404).not.toBe(err500);
    expect(err410).not.toBe(err500);
    expect(err404).not.toBe(err410);
    expect(err404).toContain("does not exist");
    expect(err410).toContain("removed");

    const submittedRound: ShowdownSubmittedRoundView = {
      round_code: "round16107",
      share_path: "/guess/showdown/r/round16107",
      created_at: "2025-12-10T12:00:00Z",
      expires_at: "2025-12-11T12:00:00Z",
      seat_count: 2,
      seats_remaining: 0,
      viewer_seat: 1,
      cards: SERVED_CARDS.slice(0, 10).map((c) => ({
        id: c.id,
        topic: c.topic,
        prompt: c.prompt,
        sub: c.sub,
        answer: c.answer,
      })),
      luck_guesses: Array(10).fill(50),
      seats: [
        { seat_number: 1, nickname: "Maya", submitted_at: "2025-12-10T12:05:00Z", guesses: Array(10).fill(50) },
        { seat_number: 2, nickname: "Devon", submitted_at: "2025-12-10T12:06:00Z", guesses: Array(10).fill(45) },
      ],
      result: {
        rankings: [
          { seat_number: 1, nickname: "Maya", cards_won: 5, total_miss: 100 },
          { seat_number: 2, nickname: "Devon", cards_won: 5, total_miss: 120 },
        ],
        winner_seat_numbers: [1],
        is_tie: false,
        pure_luck: { total_miss: 150 },
      },
      rematch_round_code: null,
    };

    const messages: string[] = [];
    for (const status of [404, 410, 500]) {
      globalThis.fetch = jest.fn(async () => ({
        ok: false,
        status,
        json: async () => ({ detail: `internal ${status}` }),
      } as Response)) as unknown as typeof fetch;

      await act(async () => {
        root?.render(<ShowdownSharedResult round={submittedRound} seatToken="maya-seat" />);
      });
      await flushUi();
      const rematchBtn = host.querySelector<HTMLButtonElement>('[data-testid="showdown-rematch"]');
      await act(async () => {
        rematchBtn?.click();
      });
      await flushUi();
      const errEl = host.querySelector('[data-testid="showdown-rematch-error"]');
      expect(errEl).not.toBeNull();
      const msg = errEl?.textContent ?? "";
      expect(msg).not.toContain("internal");
      messages.push(msg);
    }
    expect(new Set(messages).size).toBe(3);

    const rateMsg = readerSafeRoundActionError(
      new GuessApiError(429, "raw detail: internal trace"),
      "Could not start a rematch right now. Try again.",
    );
    expect(rateMsg).toContain("Too many requests");
    expect(rateMsg).not.toContain("raw detail");
  });
});
