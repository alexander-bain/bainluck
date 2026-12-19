/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ShowdownLinkRound from "@/app/guess/showdown/r/[roundCode]/ShowdownLinkRound";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushMicrotasks(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

const VALID_CARDS = Array.from({ length: 10 }, (_, idx) => ({
  id: `srv-sd-15847-${idx + 1}`,
  card_id: 9500 + idx,
  prompt: `Sample forecast ${idx + 1}: will Tavora Transit finish Phase ${idx + 1} on schedule?`,
  sub: "Invented test card",
  topic: "Tech",
  emoji: "🔬",
}));

describe("ShowdownLinkRound failed and empty states (#15847)", () => {
  let host: HTMLDivElement;
  const origFetch = global.fetch;

  beforeEach(() => {
    localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    global.fetch = origFetch;
    host.remove();
  });

  it("404 with 'Round not found' detail avoids duplicate wording, hides retry, and links to a fresh Showdown", async () => {
    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 404,
      json: async () => ({ detail: "Round not found" }),
    })) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="missing12345" />);
    });
    await flushMicrotasks();

    const errorBox = host.querySelector('[data-testid="showdown-link-error"]');
    expect(errorBox).not.toBeNull();
    expect(errorBox?.querySelector("h2")?.textContent).toBe("Round not found");
    expect(errorBox?.querySelector("p")?.textContent).not.toBe("Round not found");
    expect(host.querySelector('[data-testid="showdown-link-retry"]')).toBeNull();
    const freshLink = host.querySelector('[data-testid="showdown-link-new"]') as HTMLAnchorElement | null;
    expect(freshLink?.getAttribute("href")).toBe("/guess/showdown");

    await act(async () => root.unmount());
  });

  it("410 with 'Round expired' detail avoids duplicate wording and hides retry", async () => {
    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 410,
      json: async () => ({ detail: "Round expired" }),
    })) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="expired12345" />);
    });
    await flushMicrotasks();

    const errorBox = host.querySelector('[data-testid="showdown-link-error"]');
    expect(errorBox?.querySelector("h2")?.textContent).toBe("Round expired");
    expect(errorBox?.querySelector("p")?.textContent).not.toBe("Round expired");
    expect(host.querySelector('[data-testid="showdown-link-retry"]')).toBeNull();

    await act(async () => root.unmount());
  });

  it("429 offers retry and recovers cleanly into setup when retried", async () => {
    let calls = 0;
    global.fetch = jest.fn(async () => {
      calls += 1;
      if (calls === 1) {
        return {
          ok: false,
          status: 429,
          json: async () => ({ detail: "Rate limit exceeded" }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          round_code: "retryok12345",
          share_path: "/guess/showdown/r/retryok12345",
          created_at: "2024-11-15T10:00:00Z",
          expires_at: "2024-11-22T10:00:00Z",
          seat_count: 1,
          seats_remaining: 5,
          cards: VALID_CARDS,
          seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:00:00Z" }],
        }),
      };
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="retryok12345" />);
    });
    await flushMicrotasks();

    const errorBox = host.querySelector('[data-testid="showdown-link-error"]');
    expect(errorBox?.querySelector("h2")?.textContent).toBe("Too many requests");
    const retryBtn = host.querySelector('[data-testid="showdown-link-retry"]') as HTMLButtonElement | null;
    expect(retryBtn).not.toBeNull();

    await act(async () => {
      retryBtn?.click();
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-setup"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-link-inviter"]')?.textContent).toContain("Maya");

    await act(async () => root.unmount());
  });

  it("treats an open round with zero cards as unavailable rather than entering an empty play state", async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        round_code: "empty1234567",
        share_path: "/guess/showdown/r/empty1234567",
        created_at: "2024-11-15T10:00:00Z",
        expires_at: "2024-11-22T10:00:00Z",
        seat_count: 1,
        seats_remaining: 5,
        cards: [],
        seats: [{ seat_number: 1, nickname: "Devon", submitted_at: "2024-11-15T10:00:00Z" }],
      }),
    })) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="empty1234567" />);
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-setup"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-link-error"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-link-retry"]')).not.toBeNull();

    await act(async () => root.unmount());
  });

  it("hides raw browser 'Failed to fetch' strings on offline/network errors", async () => {
    global.fetch = jest.fn(async () => {
      throw new TypeError("Failed to fetch");
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="offline12345" />);
    });
    await flushMicrotasks();

    const errorBox = host.querySelector('[data-testid="showdown-link-error"]');
    expect(errorBox?.querySelector("h2")?.textContent).toBe("Could not open round");
    expect(errorBox?.textContent).not.toContain("Failed to fetch");
    expect(errorBox?.textContent).toContain("Could not open this Showdown round right now.");

    await act(async () => root.unmount());
  });

  it("hides raw API paths and JSON parser errors and wraps 110-character details at phone width", async () => {
    for (const rawMsg of [
      "HTTP 500 on /api/guess/showdown/rounds/abc",
      "Unexpected token '<', \"<html>\" is not valid JSON",
    ]) {
      global.fetch = jest.fn(async () => ({
        ok: false,
        status: 500,
        json: async () => ({ detail: rawMsg }),
      })) as jest.Mock;

      const root = createRoot(host);
      await act(async () => {
        root.render(<ShowdownLinkRound initialRoundCode="rawpath12345" />);
      });
      await flushMicrotasks();

      const errorBox = host.querySelector('[data-testid="showdown-link-error"]');
      expect(errorBox?.textContent).not.toContain("/api/guess");
      expect(errorBox?.textContent).not.toContain("Unexpected token");
      expect(errorBox?.textContent).toContain("Could not open this Showdown round right now.");
      await act(async () => root.unmount());
    }

    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 500,
      json: async () => ({ detail: "x".repeat(110) }),
    })) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="longerr12345" />);
    });
    await flushMicrotasks();

    const detail = host.querySelector('[data-testid="showdown-link-error-detail"]');
    expect(detail?.className).toContain("overflow-wrap:anywhere");
    expect(detail?.textContent).not.toContain("x".repeat(40));
    await act(async () => root.unmount());

    for (const [status, badDetail] of [
      [422, "TypeError: cannot read property id of null"],
      [422, "q".repeat(39)],
      [502, "Round not found"],
      [503, "z".repeat(110)],
    ] as const) {
      global.fetch = jest.fn(async () => ({
        ok: false,
        status,
        json: async () => ({ detail: badDetail }),
      })) as jest.Mock;

      const nextRoot = createRoot(host);
      await act(async () => {
        nextRoot.render(<ShowdownLinkRound initialRoundCode="gwerr1234567" />);
      });
      await flushMicrotasks();

      const gwBox = host.querySelector('[data-testid="showdown-link-error"]');
      expect(gwBox?.textContent).toContain("Could not open round");
      expect(gwBox?.textContent).toContain("Could not open this Showdown round right now.");
      expect(gwBox?.textContent).not.toContain("Round not found");
      expect(gwBox?.textContent).not.toContain("TypeError");
      expect(gwBox?.textContent).not.toContain("q".repeat(39));
      expect(gwBox?.textContent).not.toContain("z".repeat(40));
      expect(gwBox?.querySelector('[data-testid="showdown-link-retry"]')).not.toBeNull();
      await act(async () => nextRoot.unmount());
    }
  });

  it("retains submitted results when quiet refresh fails with raw path or empty open-round cards", async () => {
    let calls = 0;
    const submittedPayload = {
      round_code: "finalok12345",
      share_path: "/guess/showdown/r/finalok12345",
      created_at: "2024-11-15T10:00:00Z",
      expires_at: "2024-11-22T10:00:00Z",
      seat_count: 1,
      seats_remaining: 5,
      viewer_seat: 1,
      pure_luck_score: 700,
      answers: Array.from({ length: 10 }, () => 50),
      luck_guesses: Array.from({ length: 10 }, () => 50),
      cards: VALID_CARDS.map((card) => ({ ...card, answer: 50 })),
      seats: [
        {
          seat_number: 1,
          nickname: "Maya",
          submitted_at: "2024-11-15T10:00:00Z",
          guesses: Array.from({ length: 10 }, () => 50),
          cards_won: 6,
          score: 800,
          rank: 1,
          me: true,
        },
      ],
    };

    global.fetch = jest.fn(async () => {
      calls += 1;
      if (calls === 1) {
        return { ok: true, status: 200, json: async () => submittedPayload };
      }
      if (calls === 2) {
        return { ok: false, status: 500, json: async () => ({ detail: "Unexpected token '<' on /api/guess/showdown/rounds/finalok12345" }) };
      }
      if (calls === 3) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            round_code: "finalok12345",
            share_path: "/guess/showdown/r/finalok12345",
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
            seat_count: 1,
            seats_remaining: 5,
            cards: [],
            seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:00:00Z" }],
          }),
        };
      }
      if (calls === 4) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ ...submittedPayload, cards: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ ...submittedPayload, seats: [] }),
      };
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="finalok12345" />);
    });
    await flushMicrotasks();

    const refreshBtn = host.querySelector('[data-testid="showdown-check-friend"]') as HTMLButtonElement | null;
    expect(refreshBtn).not.toBeNull();

    // Refresh 1: 500 with technical message stays on final view with non-technical notice
    await act(async () => { refreshBtn?.click(); });
    await flushMicrotasks();
    expect(host.querySelector('[data-testid="showdown-check-friend"]')).not.toBeNull();
    const errText1 = host.querySelector('[data-testid="showdown-check-error"]')?.textContent ?? "";
    expect(errText1).not.toContain("/api/guess");
    expect(errText1).not.toContain("Unexpected token");

    // Refresh 2..4: empty cards / viewer_seat+cards:[] / viewer_seat+seats:[] preserve submitted results & winner
    for (let i = 0; i < 3; i += 1) {
      await act(async () => { refreshBtn?.click(); });
      await flushMicrotasks();
      expect(host.querySelector('[data-testid="showdown-check-friend"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="showdown-link-error"]')).toBeNull();
      expect(host.querySelector('[data-testid="showdown-check-error"]')?.textContent).toContain(
        "Could not refresh these Showdown results right now.",
      );
      expect(host.textContent).toContain("Maya");
      expect(host.textContent).not.toContain("Pure Luck wins");
    }

    await act(async () => root.unmount());
  });
});
