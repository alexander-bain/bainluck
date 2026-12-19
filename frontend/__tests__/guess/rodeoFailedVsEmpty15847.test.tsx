/** @jest-environment jsdom */
/**
 * Rodeo (/guess/rodeo) — failed vs truly empty served-deck states.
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

import RodeoPage from "@/app/guess/rodeo/page";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SERVED_CARDS = Array.from({ length: 20 }, (_, i) => ({
  id: `srv-fixture-${i}`,
  topic: "Sports",
  prompt: `Harbor Hawks matchup number ${i + 1}?`,
  sub: "Fixture world card",
  answer: 25 + ((i * 3) % 50),
}));

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("Rodeo (/guess/rodeo) — failed vs truly empty served-deck states", () => {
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
        ok: true,
        json: async () => ({ ok: true }),
      } as Response)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ cards: SERVED_CARDS, read_at: "2025-12-10T12:00:00Z" }),
      } as Response);
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();

    const errBox = host.querySelector('[data-testid="rodeo-served-deck-error"]');
    expect(errBox).not.toBeNull();
    expect(errBox?.getAttribute("role")).toBe("alert");
    expect(errBox?.textContent).toContain("Live cards could not be loaded right now.");
    expect(host.querySelector('[data-testid="rodeo-served-deck-empty"]')).toBeNull();

    const retryBtn = host.querySelector<HTMLButtonElement>('[data-testid="rodeo-served-deck-retry"]');
    expect(retryBtn?.textContent).toBe("Try again");
    expect(retryBtn?.className).toContain("min-h-[44px]");
    await act(async () => {
      retryBtn?.click();
    });
    await flushUi();

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(host.querySelector('[data-testid="rodeo-served-deck-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="rodeo-served-deck-empty"]')).toBeNull();
    expect(host.querySelector('[data-testid="rodeo-card"]')?.textContent).toContain("Harbor Hawks matchup");
  });

  it("shows a distinct neutral status (and no Try again button) when /api/guess/rodeo/cards returns empty", async () => {
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards: [], read_at: "2025-12-10T12:00:00Z" }),
    } as Response)) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();

    const emptyBox = host.querySelector('[data-testid="rodeo-served-deck-empty"]');
    expect(emptyBox).not.toBeNull();
    expect(emptyBox?.getAttribute("role")).toBe("status");
    expect(emptyBox?.textContent).toContain("No live cards are waiting right now.");
    expect(host.querySelector('[data-testid="rodeo-served-deck-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="rodeo-served-deck-retry"]')).toBeNull();
  });

  it("treats a nonempty reply with unreadable cards as failed (with retry) while a short valid deck falls back to empty", async () => {
    const fetchMock = jest
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          cards: Array.from({ length: 20 }, (_, i) => ({ id: i + 1 })),
          read_at: "2025-12-10T12:00:00Z",
        }),
      } as Response)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          cards: SERVED_CARDS.slice(0, 19),
          read_at: "2025-12-10T12:00:00Z",
        }),
      } as Response);
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();

    const errBox = host.querySelector('[data-testid="rodeo-served-deck-error"]');
    expect(errBox).not.toBeNull();
    expect(errBox?.getAttribute("role")).toBe("alert");
    expect(host.querySelector('[data-testid="rodeo-served-deck-empty"]')).toBeNull();

    const retryBtn = host.querySelector<HTMLButtonElement>('[data-testid="rodeo-served-deck-retry"]');
    expect(retryBtn).not.toBeNull();
    await act(async () => {
      retryBtn?.click();
    });
    await flushUi();

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(host.querySelector('[data-testid="rodeo-served-deck-error"]')).toBeNull();
    const emptyBox = host.querySelector('[data-testid="rodeo-served-deck-empty"]');
    expect(emptyBox).not.toBeNull();
    expect(emptyBox?.textContent).toContain("No live cards are waiting right now.");
  });

  it.each([404, 410])(
    "shows a distinct missing-resource notice without retry on HTTP %i (no status code on screen)",
    async (status) => {
      globalThis.fetch = jest.fn(async () => ({
        ok: false,
        status,
        json: async () => ({ detail: `Not found (${status})` }),
      } as Response)) as unknown as typeof fetch;

      await act(async () => {
        root?.render(<RodeoPage />);
      });
      await flushUi();

      const missingBox = host.querySelector('[data-testid="rodeo-served-deck-not-found"]');
      expect(missingBox).not.toBeNull();
      expect(missingBox?.getAttribute("role")).toBe("status");
      expect(missingBox?.textContent).toContain("Live cards were not found.");
      expect(missingBox?.textContent).not.toContain(String(status));
      expect(host.querySelector('[data-testid="rodeo-served-deck-error"]')).toBeNull();
      expect(host.querySelector('[data-testid="rodeo-served-deck-empty"]')).toBeNull();
      expect(host.querySelector('[data-testid="rodeo-served-deck-retry"]')).toBeNull();
      const nextStep = missingBox?.querySelector('a[href="/guess"]');
      expect(nextStep?.textContent).toContain("Other ways to play");
      expect(nextStep?.className).toContain("min-h-[44px]");
    },
  );
});
