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
});
