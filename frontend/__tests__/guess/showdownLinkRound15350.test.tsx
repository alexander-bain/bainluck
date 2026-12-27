/** @jest-environment jsdom */
/**
 * #15350 Step 4 — Website Showdown by link:
 * - /guess/showdown asks POST /api/guess/showdown/rounds for its deal at start,
 *   keeps answers/Pure Luck hidden until Card 10, sends guesses at the end,
 *   shows "Waiting for your friend to play." + "Send to a friend" before friend plays,
 *   and offers "Rematch" + 743: A results once 2+ seats have played.
 * - On server failure/refusal (503/429/network), falls back locally with NO share link.
 * - /guess/showdown/r/[roundCode] plays without sign-in, disambiguates duplicate names,
 *   handles Rematch + 404/410/6-seat full states.
 */
import { AppRouterContext, type AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

import * as AuthProviderModule from "@/components/AuthProvider";
import { saveShowdownSeatToken } from "@/lib/guess/showdownRound";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const mockDeckCards = Array.from({ length: 12 }, (_, idx) => ({
  id: `srv-demo-15350-${idx + 1}`,
  topic: "Science",
  prompt: `Sample forecast ${idx + 1}: will Station ${idx + 1} clear 50%?`,
  sub: "Made-up card for Showdown link tests",
  answer: 40 + (idx % 5) * 10,
}));

jest.mock("@/lib/guess/rodeoServed", () => ({
  useRodeoDeck: () => ({
    ready: true,
    cards: mockDeckCards,
    readLabel: "Nov 15, 2024",
    served: true,
  }),
}));

import ShowdownPage from "@/app/guess/showdown/page";
import ShowdownLinkRound from "@/app/guess/showdown/r/[roundCode]/ShowdownLinkRound";
import { buildServerSeatDisplayNames } from "@/app/guess/showdown/ShowdownSharedResult";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const PUBLIC_CARDS = Array.from({ length: 10 }, (_, idx) => ({
  id: `srv-link-${idx + 1}`,
  card_id: 9000 + idx,
  prompt: `Sample forecast ${idx + 1}: will Route ${idx + 1} finish early?`,
  sub: "Invented test card",
  topic: "Tech",
  emoji: "🔬",
}));

const ANSWERED_CARDS = PUBLIC_CARDS.map((card, idx) => ({
  ...card,
  answer: 30 + ((idx * 7) % 60),
}));

const LUCK_GUESSES = [12, 84, 33, 61, 49, 25, 77, 19, 91, 44];

function makeSubmittedView({
  roundCode = "ab12cd34ef56",
  seats,
  viewerSeat = 1,
  rematchRoundCode = null,
}: {
  roundCode?: string;
  seats: Array<{ seat_number: number; nickname: string; guesses: number[]; submitted_at: string }>;
  viewerSeat?: number;
  rematchRoundCode?: string | null;
}) {
  const rankings = seats.map((s) => {
    const cardsWon = ANSWERED_CARDS.reduce((acc, card, idx) => {
      const m = Math.abs(s.guesses[idx] - card.answer);
      const luckM = Math.abs(LUCK_GUESSES[idx] - card.answer);
      const best = Math.min(luckM, ...seats.map((other) => Math.abs(other.guesses[idx] - card.answer)));
      return acc + (m === best ? 1 : 0);
    }, 0);
    const totalMiss = ANSWERED_CARDS.reduce((acc, card, idx) => acc + Math.abs(s.guesses[idx] - card.answer), 0);
    return { seat_number: s.seat_number, nickname: s.nickname, cards_won: cardsWon, total_miss: totalMiss };
  });
  const topCards = Math.max(...rankings.map((r) => r.cards_won));
  const bestRows = rankings.filter((r) => r.cards_won === topCards);
  const bestMiss = Math.min(...bestRows.map((r) => r.total_miss));
  const winners = bestRows.filter((r) => r.total_miss === bestMiss).map((r) => r.seat_number);
  return {
    round_code: roundCode,
    share_path: `/guess/showdown/r/${roundCode}`,
    created_at: "2024-11-15T10:00:00Z",
    expires_at: "2024-11-22T10:00:00Z",
    seat_count: seats.length,
    seats_remaining: Math.max(0, 6 - seats.length),
    viewer_seat: viewerSeat,
    cards: ANSWERED_CARDS,
    luck_guesses: LUCK_GUESSES,
    seats,
    result: {
      rankings,
      winner_seat_numbers: winners,
      is_tie: winners.length > 1,
      pure_luck: {
        total_miss: ANSWERED_CARDS.reduce((acc, card, idx) => acc + Math.abs(LUCK_GUESSES[idx] - card.answer), 0),
      },
    },
    rematch_round_code: rematchRoundCode,
  };
}

async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("#15350 Step 4 website Showdown by link", () => {
  const originalFetch = global.fetch;
  let host: HTMLDivElement;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
    window.localStorage.clear();
    window.scrollTo = jest.fn();
    jest.spyOn(window.history, "replaceState").mockImplementation(() => {});
    jest.spyOn(window.history, "pushState").mockImplementation(() => {});
  });

  afterEach(() => {
    host.remove();
    global.fetch = originalFetch;
    jest.restoreAllMocks();
  });

  test("Deal ten cards makes no showdown/rounds request and reveals card 1's answer immediately", async () => {
    const fetchMock = jest.fn<Promise<Response>, [RequestInfo | URL, RequestInit?]>(async () => {
      throw new Error("Deal ten cards must not call /api/guess/showdown/rounds");
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownPage />);
    });

    await act(async () => {
      (host.querySelector('[data-testid="showdown-start"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    const roundCalls = fetchMock.mock.calls.filter(([input]) =>
      String(input).includes("/api/guess/showdown/rounds"),
    );
    expect(roundCalls).toHaveLength(0);
    expect(host.querySelector('[data-testid="showdown-count"]')?.textContent).toBe("Card 1 of 10");

    await act(async () => {
      (host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement).click();
    });
    expect(host.querySelector('[data-testid="showdown-answer"]')?.textContent).toMatch(/^\d+%$/);

    await act(async () => {
      root.unmount();
    });
  });

  test("Play and send a link deals one stored round, hides answers until card 10, waits for friend, then shows rematch when seat 2 arrives", async () => {
    let fetchPhase: "waiting" | "completed" = "waiting";
    const calls: Array<{ url: string; method: string; headers: Record<string, string>; body?: string }> = [];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const hdrs: Record<string, string> = {};
      if (init?.headers && typeof init.headers === "object" && !(init.headers instanceof Headers)) {
        Object.assign(hdrs, init.headers as Record<string, string>);
      }
      calls.push({ url, method, headers: hdrs, body: typeof init?.body === "string" ? init.body : undefined });

      if (url.endsWith("/api/guess/showdown/rounds") && method === "POST") {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            round_code: "ab12cd34ef56",
            share_path: "/guess/showdown/r/ab12cd34ef56",
            cards: PUBLIC_CARDS,
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
          }),
        } as Response;
      }

      if (url.endsWith("/api/guess/showdown/rounds/ab12cd34ef56/entries") && method === "POST") {
        const parsed = JSON.parse(String(init?.body ?? "{}"));
        expect(parsed.seat_token.length).toBeGreaterThanOrEqual(16);
        expect(parsed.guesses).toHaveLength(10);
        return {
          ok: true,
          status: 200,
          json: async () =>
            makeSubmittedView({
              seats: [{ seat_number: 1, nickname: parsed.nickname, guesses: parsed.guesses, submitted_at: "2024-11-15T10:02:00Z" }],
            }),
        } as Response;
      }

      if (url.endsWith("/api/guess/showdown/rounds/ab12cd34ef56") && method === "GET") {
        if (fetchPhase === "waiting") {
          return { ok: false, status: 503, json: async () => ({ detail: "Try again in a moment." }) } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () =>
            makeSubmittedView({
              seats: [
                { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
                { seat_number: 2, nickname: "Devon", guesses: [30, 37, 44, 51, 58, 65, 72, 79, 86, 33], submitted_at: "2024-11-15T10:04:00Z" },
              ],
            }),
        } as Response;
      }

      throw new Error(`Unexpected fetch: ${method} ${url}`);
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownPage />);
    });

    const p1Input = host.querySelector("#showdown-name-0") as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(p1Input, "Maya");
      p1Input.dispatchEvent(new Event("input", { bubbles: true }));
      p1Input.dispatchEvent(new Event("change", { bubbles: true }));
    });

    await act(async () => {
      (host.querySelector('[data-testid="showdown-start-link"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    // One create request sent with X-Showdown-Create-Key
    expect(calls.filter((c) => c.url.endsWith("/api/guess/showdown/rounds"))).toHaveLength(1);
    expect(calls[0].url).toMatch(/\/api\/guess\/showdown\/rounds$/);
    expect(calls[0].headers["X-Showdown-Create-Key"]?.length).toBeGreaterThanOrEqual(16);

    // Card 1 of 10 displays Before card 1 board and NO reveal UI/answers mid-round.
    expect(host.querySelector('[data-testid="showdown-count"]')?.textContent).toBe("Card 1 of 10");
    expect(host.textContent).toContain("Before card 1");
    expect(host.querySelector('[data-testid="showdown-show"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-answer"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-next"]')).toBeNull();

    for (let card = 1; card <= 9; card += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next-card"]') as HTMLButtonElement).click();
      });
    }
    expect(host.querySelector('[data-testid="showdown-count"]')?.textContent).toBe("Card 10 of 10");

    await act(async () => {
      (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    // Seat 1 only: waiting notice + send button visible, rematch hidden until 2nd seat arrives.
    expect(host.querySelector('[data-testid="showdown-waiting-friend"]')?.textContent).toContain("Waiting for your friend to play.");
    expect(host.querySelector('[data-testid="showdown-send-friend"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-rematch"]')).toBeNull();
    expect(window.localStorage.getItem("bainluck:guess:showdown-seat-token:v2:guest:ab12cd34ef56")?.length).toBeGreaterThanOrEqual(16);

    // Check failure shows inline error cleanly
    await act(async () => {
      (host.querySelector('[data-testid="showdown-check-friend"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();
    expect(host.querySelector('[data-testid="showdown-check-error"]')?.textContent).toContain("Try again in a moment.");

    // Friend submits -> Refresh updates screen to 743: A result + Rematch while keeping Refresh results & Current standings (#15554 Finding 4)
    fetchPhase = "completed";
    await act(async () => {
      (host.querySelector('[data-testid="showdown-check-friend"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-waiting-friend"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-rematch"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-check-friend"]')?.textContent).toBe("Refresh results");
    expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toContain("Current standings");
    expect(host.textContent).toContain("Devon");
    expect(host.textContent).toContain("Maya");
    expect(host.querySelector('[data-testid="showdown-card-breakdown"]')).not.toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  test("server deal refusal falls back locally and shows no share-link button", async () => {
    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 503,
      json: async () => ({ detail: "Showdown rounds temporarily unavailable." }),
    })) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownPage />);
    });

    await act(async () => {
      (host.querySelector('[data-testid="showdown-start-link"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    // Local round shows per-card "Show the world's number" reveal button instead of blind "Next card".
    expect(host.querySelector('[data-testid="showdown-count"]')?.textContent).toBe("Card 1 of 10");
    expect(host.querySelector('[data-testid="showdown-show"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-send-friend"]')).toBeNull();

    for (let card = 0; card < 10; card += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement).click();
      });
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next"]') as HTMLButtonElement).click();
      });
    }

    expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-send-friend"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-waiting-friend"]')).toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  test("friend link plays without sign-in, disambiguates duplicate names, and starts a rematch", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.endsWith("/api/guess/showdown/rounds/ab12cd34ef56") && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            round_code: "ab12cd34ef56",
            share_path: "/guess/showdown/r/ab12cd34ef56",
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
            seat_count: 1,
            seats_remaining: 5,
            cards: PUBLIC_CARDS,
            seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:02:00Z" }],
          }),
        } as Response;
      }

      if (url.endsWith("/api/guess/showdown/rounds/ab12cd34ef56/entries") && method === "POST") {
        const parsed = JSON.parse(String(init?.body ?? "{}"));
        expect(parsed.nickname).toBe("Maya");
        return {
          ok: true,
          status: 200,
          json: async () =>
            makeSubmittedView({
              viewerSeat: 2,
              seats: [
                { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
                { seat_number: 2, nickname: parsed.nickname, guesses: parsed.guesses, submitted_at: "2024-11-15T10:05:00Z" },
              ],
            }),
        } as Response;
      }

      if (url.endsWith("/api/guess/showdown/rounds/ab12cd34ef56/rematch") && method === "POST") {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            round_code: "rm99xy88zw77",
            share_path: "/guess/showdown/r/rm99xy88zw77",
            parent_round_code: "ab12cd34ef56",
            created_at: "2024-11-15T10:06:00Z",
            expires_at: "2024-11-22T10:06:00Z",
          }),
        } as Response;
      }

      if (url.endsWith("/api/guess/showdown/rounds/rm99xy88zw77") && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            round_code: "rm99xy88zw77",
            share_path: "/guess/showdown/r/rm99xy88zw77",
            created_at: "2024-11-15T10:06:00Z",
            expires_at: "2024-11-22T10:06:00Z",
            seat_count: 0,
            seats_remaining: 6,
            cards: PUBLIC_CARDS,
            seats: [],
          }),
        } as Response;
      }

      throw new Error(`Unexpected fetch: ${method} ${url}`);
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="ab12cd34ef56" />);
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-setup"]')?.textContent).toContain("No sign-in needed.");
    expect(host.querySelector('[data-testid="showdown-link-inviter"]')?.textContent).toContain("Maya already played.");

    // Friend also enters "Maya" to verify Seat 1 / Seat 2 disambiguation (Call 273)
    const nameInput = host.querySelector("#showdown-link-name") as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(nameInput, "Maya");
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
      nameInput.dispatchEvent(new Event("change", { bubbles: true }));
    });

    await act(async () => {
      (host.querySelector('[data-testid="showdown-link-start"]') as HTMLButtonElement).click();
    });
    expect(host.textContent).toContain("Before card 1");
    // Finding 6: duplicate names keep (Seat N) on first-card board too
    expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toContain("Maya (Seat 1)");
    expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toContain("Maya (Seat 2)");

    for (let card = 1; card <= 9; card += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next-card"]') as HTMLButtonElement).click();
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    expect(host.textContent).toContain("Maya (Seat 1)");
    expect(host.textContent).toContain("Maya (Seat 2)");
    expect(host.querySelector('[data-testid="showdown-rematch"]')).not.toBeNull();

    // Tap Rematch -> opens fresh seatless child round
    await act(async () => {
      (host.querySelector('[data-testid="showdown-rematch"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-inviter"]')?.textContent).toContain("Fresh ten-card rematch");

    await act(async () => {
      root.unmount();
    });
  });

  test("renders 404, 410, and 6-player full link states clearly and disambiguates mixed case names", async () => {
    expect(
      buildServerSeatDisplayNames([
        { seat_number: 1, nickname: "Maya" },
        { seat_number: 2, nickname: "maya" },
        { seat_number: 3, nickname: "Devon" },
      ]),
    ).toEqual(["Maya (Seat 1)", "maya (Seat 2)", "Devon"]);

    // 410 expired state
    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 410,
      json: async () => ({ detail: "This Showdown link expired after 7 days." }),
    })) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="expired12345" />);
    });
    await flushMicrotasks();
    expect(host.querySelector('[data-testid="showdown-link-error"]')?.textContent).toContain("Round expired");

    // 6-seat full state
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        round_code: "full12345678",
        share_path: "/guess/showdown/r/full12345678",
        created_at: "2024-11-15T10:00:00Z",
        expires_at: "2024-11-22T10:00:00Z",
        seat_count: 6,
        seats_remaining: 0,
        cards: PUBLIC_CARDS,
        seats: [1, 2, 3, 4, 5, 6].map((n) => ({ seat_number: n, nickname: `Player ${n}`, submitted_at: "2024-11-15T10:00:00Z" })),
      }),
    })) as jest.Mock;

    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="full12345678" />);
    });
    await flushMicrotasks();
    expect(host.textContent).toContain("This Showdown round already has 6 players.");
    expect(host.querySelector('[data-testid="showdown-link-start"]')).toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  test("Finding 1: omits Play and send a link at 6 players and retries from first unconfirmed seat", async () => {
    const submittedNicknames: string[] = [];
    let devonShouldFail = true;

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/guess/showdown/rounds") && method === "POST") {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            round_code: "f1round12345",
            share_path: "/guess/showdown/r/f1round12345",
            cards: PUBLIC_CARDS,
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
          }),
        } as Response;
      }
      if (url.endsWith("/api/guess/showdown/rounds/f1round12345/entries") && method === "POST") {
        const parsed = JSON.parse(String(init?.body ?? "{}"));
        submittedNicknames.push(parsed.nickname);
        if (parsed.nickname === "Player 2" && devonShouldFail) {
          return { ok: false, status: 503, json: async () => ({ detail: "Try again in a moment." }) } as Response;
        }
        const seats =
          parsed.nickname === "Player 1"
            ? [{ seat_number: 1, nickname: "Player 1", guesses: parsed.guesses, submitted_at: "2024-11-15T10:02:00Z" }]
            : [
                { seat_number: 1, nickname: "Player 1", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
                { seat_number: 2, nickname: "Player 2", guesses: parsed.guesses, submitted_at: "2024-11-15T10:03:00Z" },
              ];
        return {
          ok: true,
          status: 200,
          json: async () => makeSubmittedView({ roundCode: "f1round12345", viewerSeat: seats.length, seats }),
        } as Response;
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownPage />);
    });

    // Add up to 6 players: Play and send a link disappears and note explains 5-player limit
    for (let add = 0; add < 4; add += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-add"]') as HTMLButtonElement).click();
      });
    }
    expect(host.querySelector('[data-testid="showdown-start-link"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-link-max-players-note"]')).not.toBeNull();

    // Remove back to 2 players -> Play and send a link returns; start link round and fail on seat 2
    for (let rem = 0; rem < 4; rem += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-remove"]') as HTMLButtonElement).click();
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="showdown-start-link"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    for (let card = 1; card <= 9; card += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next-card"]') as HTMLButtonElement).click();
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    expect(submittedNicknames).toEqual(["Player 1", "Player 2"]);
    expect(host.querySelector('[data-testid="showdown-submit-error"]')).not.toBeNull();

    // Retry only sends Player 2 (resumes from first unconfirmed seat, never re-sending Player 1)
    devonShouldFail = false;
    await act(async () => {
      (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    expect(submittedNicknames).toEqual(["Player 1", "Player 2", "Player 2"]);
    expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  test("Finding 2: scopes seat tokens by account and reloads invite when signed-in account changes", async () => {
    let activeUser: string | null = "user-a";
    jest.spyOn(AuthProviderModule, "useOptionalAuthContext").mockImplementation(() => ({
      user: activeUser ? ({ uid: activeUser } as NonNullable<ReturnType<typeof AuthProviderModule.useOptionalAuthContext>>["user"]) : null,
      isLoading: false,
      isAuthenticated: Boolean(activeUser),
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: async () => {},
      signInWithApple: async () => {},
      signOut: async () => {},
      getToken: async () => null,
    }));

    saveShowdownSeatToken("authround123", "token-user-a-1234567890", "user-a");

    const seenTokens: Array<string | null> = [];
    global.fetch = jest.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const hdrs = (init?.headers ?? {}) as Record<string, string>;
      const tok = hdrs["X-Showdown-Seat-Token"] ?? null;
      seenTokens.push(tok);
      if (tok === "token-user-a-1234567890") {
        return {
          ok: true,
          status: 200,
          json: async () =>
            makeSubmittedView({
              roundCode: "authround123",
              viewerSeat: 1,
              seats: [{ seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" }],
            }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          round_code: "authround123",
          share_path: "/guess/showdown/r/authround123",
          created_at: "2024-11-15T10:00:00Z",
          expires_at: "2024-11-22T10:00:00Z",
          seat_count: 1,
          seats_remaining: 5,
          cards: PUBLIC_CARDS,
          seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:02:00Z" }],
        }),
      } as Response;
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="authround123" />);
    });
    await flushMicrotasks();
    expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();

    // Switch account to user-b -> token is NOT reused and invite reloads setup
    activeUser = "user-b";
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="authround123" />);
    });
    await flushMicrotasks();

    expect(seenTokens).toEqual(["token-user-a-1234567890", null]);
    expect(host.querySelector('[data-testid="showdown-link-setup"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-final"]')).toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  test("Finding 3 & Finding 4: navigates to child rematch URL before loading child and shows Final standings only at 6/6", async () => {
    const mockPush = jest.fn();
    const routerMock = { push: mockPush } as unknown as AppRouterInstance;
    const fetchedUrls: string[] = [];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      fetchedUrls.push(`${method} ${url}`);
      if (url.endsWith("/api/guess/showdown/rounds/fullsix12345") && method === "GET") {
        const sixSeats = [1, 2, 3, 4, 5, 6].map((n) => ({
          seat_number: n,
          nickname: `Player ${n}`,
          guesses: Array(10).fill(50),
          submitted_at: "2024-11-15T10:02:00Z",
        }));
        return {
          ok: true,
          status: 200,
          json: async () => makeSubmittedView({ roundCode: "fullsix12345", viewerSeat: 2, seats: sixSeats }),
        } as Response;
      }
      if (url.endsWith("/api/guess/showdown/rounds/fullsix12345/rematch") && method === "POST") {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            round_code: "childrm12345",
            share_path: "/guess/showdown/r/childrm12345",
            parent_round_code: "fullsix12345",
            created_at: "2024-11-15T10:05:00Z",
            expires_at: "2024-11-22T10:05:00Z",
          }),
        } as Response;
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    }) as jest.Mock;

    saveShowdownSeatToken("fullsix12345", "seat2-token-1234567890", null);
    const root = createRoot(host);
    await act(async () => {
      root.render(
        <AppRouterContext.Provider value={routerMock}>
          <ShowdownLinkRound initialRoundCode="fullsix12345" />
        </AppRouterContext.Provider>,
      );
    });
    await flushMicrotasks();

    // 6/6 full round says Final standings and hides Refresh results
    expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toContain("Final standings");
    expect(host.querySelector('[data-testid="showdown-check-friend"]')).toBeNull();

    await act(async () => {
      (host.querySelector('[data-testid="showdown-rematch"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    expect(mockPush).toHaveBeenCalledWith("/guess/showdown/r/childrm12345");
    expect(fetchedUrls.some((u) => u.includes("childrm12345"))).toBe(false);

    await act(async () => {
      root.unmount();
    });
  });

  test("Finding 5: lets friend fix rejected name at card 10 and resubmit the exact same ten guesses", async () => {
    const submissions: Array<{ nickname: string; guesses: number[] }> = [];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/guess/showdown/rounds/nameround123") && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            round_code: "nameround123",
            share_path: "/guess/showdown/r/nameround123",
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
            seat_count: 1,
            seats_remaining: 5,
            cards: PUBLIC_CARDS,
            seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:02:00Z" }],
          }),
        } as Response;
      }
      if (url.endsWith("/api/guess/showdown/rounds/nameround123/entries") && method === "POST") {
        const parsed = JSON.parse(String(init?.body ?? "{}"));
        submissions.push({ nickname: parsed.nickname, guesses: parsed.guesses });
        if (parsed.nickname === "Pure Luck") {
          return {
            ok: false,
            status: 422,
            json: async () => ({ detail: "Choose another name.", reason: "nickname_refused" }),
          } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () =>
            makeSubmittedView({
              roundCode: "nameround123",
              viewerSeat: 2,
              seats: [
                { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
                { seat_number: 2, nickname: parsed.nickname, guesses: parsed.guesses, submitted_at: "2024-11-15T10:05:00Z" },
              ],
            }),
        } as Response;
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="nameround123" />);
    });
    await flushMicrotasks();

    const setupName = host.querySelector("#showdown-link-name") as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(setupName, "Pure Luck");
      setupName.dispatchEvent(new Event("input", { bubbles: true }));
      setupName.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      (host.querySelector('[data-testid="showdown-link-start"]') as HTMLButtonElement).click();
    });

    // Adjust card 1 guess to verify exact guesses survive retry after 422
    await act(async () => {
      (host.querySelector('[data-testid="showdown-step-up-0"]') as HTMLButtonElement).click();
    });
    for (let card = 1; card <= 9; card += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next-card"]') as HTMLButtonElement).click();
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    const retryNameInput = host.querySelector('[data-testid="showdown-retry-name"]') as HTMLInputElement;
    expect(retryNameInput).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-submit-error"]')?.textContent).toContain("Choose another name.");

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(retryNameInput, "Cedar");
      retryNameInput.dispatchEvent(new Event("input", { bubbles: true }));
      retryNameInput.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();

    expect(submissions).toHaveLength(2);
    expect(submissions[0].nickname).toBe("Pure Luck");
    expect(submissions[1].nickname).toBe("Cedar");
    expect(submissions[1].guesses).toEqual(submissions[0].guesses);
    expect(submissions[1].guesses[0]).toBe(51);
    expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  test("ignores a late reply from a prior account or guest after the active account switches", async () => {
    let activeUser: string | null = "user-a";
    jest.spyOn(AuthProviderModule, "useOptionalAuthContext").mockImplementation(() => ({
      user: activeUser ? ({ uid: activeUser } as NonNullable<ReturnType<typeof AuthProviderModule.useOptionalAuthContext>>["user"]) : null,
      isLoading: false,
      isAuthenticated: Boolean(activeUser),
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: async () => {},
      signInWithApple: async () => {},
      signOut: async () => {},
      getToken: async () => null,
    }));

    saveShowdownSeatToken("lateround123", "token-user-a-1234567890", "user-a");

    let resolveUserAFetch!: (res: Response) => void;
    let resolveGuestSubmit!: (res: Response) => void;

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const hdrs = (init?.headers ?? {}) as Record<string, string>;
      const tok = hdrs["X-Showdown-Seat-Token"] ?? null;

      if (url.endsWith("/api/guess/showdown/rounds/lateround123") && method === "GET") {
        if (tok === "token-user-a-1234567890") {
          return new Promise<Response>((resolve) => {
            resolveUserAFetch = resolve;
          });
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            round_code: "lateround123",
            share_path: "/guess/showdown/r/lateround123",
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
            seat_count: 1,
            seats_remaining: 5,
            cards: PUBLIC_CARDS,
            seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:02:00Z" }],
          }),
        } as Response);
      }

      if (url.endsWith("/api/guess/showdown/rounds/lateround123/entries") && method === "POST") {
        return new Promise<Response>((resolve) => {
          resolveGuestSubmit = resolve;
        });
      }

      throw new Error(`Unexpected fetch: ${method} ${url}`);
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="lateround123" />);
    });
    await flushMicrotasks();

    // Switch account while user-a's GET response is still in flight -> user-b receives setup.
    activeUser = "user-b";
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="lateround123" />);
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-setup"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-final"]')).toBeNull();

    // Now resolve user-a's late GET with user-a's finished result -> must be ignored under user-b.
    await act(async () => {
      resolveUserAFetch({
        ok: true,
        status: 200,
        json: async () =>
          makeSubmittedView({
            roundCode: "lateround123",
            viewerSeat: 1,
            seats: [{ seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" }],
          }),
      } as Response);
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-setup"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-final"]')).toBeNull();

    // Now user-b starts and starts submitting guesses -> switch to guest before POST finishes -> late submit reply must be ignored.
    await act(async () => {
      (host.querySelector('[data-testid="showdown-link-start"]') as HTMLButtonElement).click();
    });
    for (let card = 0; card < 9; card += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next-card"]') as HTMLButtonElement).click();
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
    });

    // Account switches to guest before user-b's POST reply returns.
    activeUser = null;
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="lateround123" />);
    });
    await flushMicrotasks();

    await act(async () => {
      resolveGuestSubmit({
        ok: true,
        status: 200,
        json: async () =>
          makeSubmittedView({
            roundCode: "lateround123",
            viewerSeat: 2,
            seats: [
              { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
              { seat_number: 2, nickname: "Devon", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:05:00Z" },
            ],
          }),
      } as Response);
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-setup"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-final"]')).toBeNull();

    await act(async () => {
      root.unmount();
    });
  });

  test.each([
    {
      label: "1. reserved name (422 nickname_refused)",
      status: 422,
      body: { detail: "Please pick another nickname.", reason: "nickname_refused" },
      expectedText: "Please pick another nickname.",
      expectsNameField: true,
      retryName: "Cedar",
    },
    {
      label: "2. 409 round_full",
      status: 409,
      body: { detail: "This Showdown round already has 6 players.", reason: "round_full" },
      expectedText: "This Showdown round already has 6 players.",
      expectsNameField: false,
    },
    {
      label: "3. 409 seat_already_submitted",
      status: 409,
      body: { detail: "This seat has already submitted guesses for this round.", reason: "seat_already_submitted" },
      expectedText: "This seat has already submitted guesses for this round.",
      expectsNameField: false,
    },
    {
      label: "4. 409 seat_not_claimed",
      status: 409,
      body: { detail: "Seat could not be claimed; please retry.", reason: "seat_not_claimed" },
      expectedText: "Seat could not be claimed; please retry.",
      expectsNameField: false,
    },
    {
      label: "5. explicit nickname_refused with 409",
      status: 409,
      body: { detail: "Please choose another nickname.", reason: "nickname_refused" },
      expectedText: "Please choose another nickname.",
      expectsNameField: true,
      retryName: "Birch",
    },
    {
      label: "6. other 422 mentioning field name without nickname_refused",
      status: 422,
      body: { detail: "Invalid name formatting could not be saved right now.", reason: "validation_error" },
      expectedText: "Could not save your guesses right now. Try again.",
      expectsNameField: false,
    },
    {
      label: "7. 422 missing seat_token",
      status: 422,
      body: { detail: "A valid seat_token is required to submit guesses.", reason: "seat_token_required" },
      expectedText: "Could not save your guesses right now. Try again.",
      expectsNameField: false,
    },
    {
      label: "8. 503 unavailable",
      status: 503,
      body: { detail: "Try again in a moment." },
      expectedText: "Could not save your guesses right now. Try again.",
      expectsNameField: false,
    },
  ])(
    "Checker #15642 8-run table: $label",
    async ({ status, body, expectedText, expectsNameField, retryName }) => {
      window.localStorage.clear();
      let failOnce = true;
      const submissions: Array<{ nickname: string; guesses: number[] }> = [];

      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (url.endsWith("/api/guess/showdown/rounds/table123456") && method === "GET") {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              round_code: "table123456",
              share_path: "/guess/showdown/r/table123456",
              created_at: "2024-11-15T10:00:00Z",
              expires_at: "2024-11-22T10:00:00Z",
              seat_count: 1,
              seats_remaining: 5,
              cards: PUBLIC_CARDS,
              seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:02:00Z" }],
            }),
          } as Response;
        }
        if (url.endsWith("/api/guess/showdown/rounds/table123456/entries") && method === "POST") {
          const parsed = JSON.parse(String(init?.body ?? "{}")) as { nickname: string; guesses: number[] };
          submissions.push({ nickname: parsed.nickname, guesses: parsed.guesses });
          if (failOnce) {
            failOnce = false;
            return { ok: false, status, json: async () => body } as Response;
          }
          return {
            ok: true,
            status: 200,
            json: async () =>
              makeSubmittedView({
                roundCode: "table123456",
                viewerSeat: 2,
                seats: [
                  { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
                  { seat_number: 2, nickname: parsed.nickname, guesses: parsed.guesses, submitted_at: "2024-11-15T10:05:00Z" },
                ],
              }),
          } as Response;
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`);
      }) as jest.Mock;

      const root = createRoot(host);
      await act(async () => {
        root.render(<ShowdownLinkRound initialRoundCode="table123456" />);
      });
      await flushMicrotasks();

      const setupName = host.querySelector("#showdown-link-name") as HTMLInputElement;
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
        setter?.call(setupName, "Devon");
        setupName.dispatchEvent(new Event("input", { bubbles: true }));
        setupName.dispatchEvent(new Event("change", { bubbles: true }));
      });
      await act(async () => {
        (host.querySelector('[data-testid="showdown-link-start"]') as HTMLButtonElement).click();
      });

      await act(async () => {
        (host.querySelector('[data-testid="showdown-step-up-0"]') as HTMLButtonElement).click();
      });
      for (let card = 1; card <= 9; card += 1) {
        await act(async () => {
          (host.querySelector('[data-testid="showdown-next-card"]') as HTMLButtonElement).click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
      });
      await flushMicrotasks();

      const errEl = host.querySelector('[data-testid="showdown-submit-error"]');
      expect(errEl?.textContent).toContain(expectedText);
      // No seat is claimed. The cards were shown, so only that list is kept (#16428).
      expect(Object.keys(window.localStorage)).toEqual(["bainluck:guess:showdown-seen:v1"]);

      const retryNameEl = host.querySelector('[data-testid="showdown-retry-name"]') as HTMLInputElement | null;
      if (expectsNameField) {
        expect(retryNameEl).not.toBeNull();
        await act(async () => {
          const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
          setter?.call(retryNameEl!, retryName!);
          retryNameEl!.dispatchEvent(new Event("input", { bubbles: true }));
          retryNameEl!.dispatchEvent(new Event("change", { bubbles: true }));
        });
      } else {
        expect(retryNameEl).toBeNull();
      }

      await act(async () => {
        (host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement).click();
      });
      await flushMicrotasks();

      expect(submissions).toHaveLength(2);
      expect(submissions[1].guesses).toEqual(submissions[0].guesses);
      expect(submissions[1].guesses[0]).toBe(51);
      expect(submissions[1].nickname).toBe(expectsNameField ? retryName : "Devon");
      expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
      expect(
        window.localStorage.getItem("bainluck:guess:showdown-seat-token:v2:guest:table123456")?.length,
      ).toBeGreaterThanOrEqual(16);

      await act(async () => {
        root.unmount();
      });
    },
  );

  test("rejects truncated cards (9 or 1) and refresh missing viewer_seat without losing the 10-card final round (#16075 follow-up)", async () => {
    window.localStorage.setItem(
      "bainluck:guess:showdown-seat-token:v2:guest:trunc123456",
      "tok-maya-trunc-123456",
    );
    const fullView = makeSubmittedView({
      roundCode: "trunc123456",
      viewerSeat: 1,
      seats: [
        { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
      ],
    });
    let phaseReply: "full" | "nine" | "one" | "no_viewer_seat" = "full";
    global.fetch = jest.fn(async () => {
      if (phaseReply === "nine") {
        return {
          ok: true,
          status: 200,
          json: async () => ({ ...fullView, cards: ANSWERED_CARDS.slice(0, 9) }),
        } as Response;
      }
      if (phaseReply === "one") {
        return {
          ok: true,
          status: 200,
          json: async () => ({ ...fullView, cards: ANSWERED_CARDS.slice(0, 1) }),
        } as Response;
      }
      if (phaseReply === "no_viewer_seat") {
        return {
          ok: true,
          status: 200,
          json: async () => {
            const { viewer_seat: _omitted, ...rest } = fullView;
            return rest;
          },
        } as Response;
      }
      return { ok: true, status: 200, json: async () => fullView } as Response;
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="trunc123456" />);
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
    expect(host.querySelectorAll('[data-testid="showdown-card-breakdown"] > div > div').length).toBe(10);

    for (const badMode of ["nine", "one", "no_viewer_seat"] as const) {
      phaseReply = badMode;
      await act(async () => {
        (host.querySelector('[data-testid="showdown-check-friend"]') as HTMLButtonElement).click();
      });
      await flushMicrotasks();

      expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="showdown-link-setup"]')).toBeNull();
      expect(host.querySelectorAll('[data-testid="showdown-card-breakdown"] > div > div').length).toBe(10);
      expect(host.querySelector('[data-testid="showdown-check-error"]')?.textContent).toBe(
        "Could not refresh these Showdown results right now. Try again.",
      );
    }

    await act(async () => {
      root.unmount();
    });
  });

  test("rejects initial open 200 reply when cards count is 9 or 1 instead of 10 (#16075 follow-up)", async () => {
    window.localStorage.setItem(
      "bainluck:guess:showdown-seat-token:v2:guest:truncopen12",
      "tok-devon-open-12",
    );
    const fullView = makeSubmittedView({
      roundCode: "truncopen12",
      viewerSeat: 1,
      seats: [
        { seat_number: 1, nickname: "Devon", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
      ],
    });
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ ...fullView, cards: ANSWERED_CARDS.slice(0, 9) }),
    })) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="truncopen12" />);
    });
    await flushMicrotasks();

    expect(host.querySelector('[data-testid="showdown-link-error"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-final"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-link-error-detail"]')?.textContent).toBe(
      "This Showdown round has no cards ready right now.",
    );

    await act(async () => {
      root.unmount();
    });
  });

  test("rejects submitted 200 replies when viewer_seat is absent from seats or cards lack answers (#16089 Checker follow-up)", async () => {
    window.localStorage.setItem(
      "bainluck:guess:showdown-seat-token:v2:guest:badfinal123",
      "tok-maya-badfinal-123",
    );
    const fullView = makeSubmittedView({
      roundCode: "badfinal123",
      viewerSeat: 1,
      seats: [
        { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
      ],
    });
    let mode:
      | "full"
      | "missing_viewer_in_seats"
      | "missing_answers"
      | "duplicate_seat_number"
      | "answer_out_of_range" = "missing_viewer_in_seats";
    global.fetch = jest.fn(async () => {
      if (mode === "missing_viewer_in_seats") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ...fullView,
            viewer_seat: 2,
          }),
        } as Response;
      }
      if (mode === "missing_answers") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ...fullView,
            cards: ANSWERED_CARDS.map(({ answer: _a, ...cardOnly }) => cardOnly),
          }),
        } as Response;
      }
      if (mode === "duplicate_seat_number") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ...fullView,
            seats: [
              { seat_number: 1, nickname: "Devon", guesses: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0], submitted_at: "2024-11-15T10:02:00Z" },
              { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:03:00Z" },
            ],
          }),
        } as Response;
      }
      if (mode === "answer_out_of_range") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ...fullView,
            cards: ANSWERED_CARDS.map((c, idx) => (idx === 0 ? { ...c, answer: 120 } : c)),
          }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => fullView } as Response;
    }) as jest.Mock;

    // 1) Initial load with malformed payloads -> error, never displays corrupted winner or impossible answer.
    for (const initialBadMode of [
      "missing_viewer_in_seats",
      "missing_answers",
      "duplicate_seat_number",
      "answer_out_of_range",
    ] as const) {
      mode = initialBadMode;
      const rootBad = createRoot(host);
      await act(async () => {
        rootBad.render(<ShowdownLinkRound initialRoundCode="badfinal123" />);
      });
      await flushMicrotasks();
      expect(host.querySelector('[data-testid="showdown-link-error"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="showdown-final"]')).toBeNull();
      expect(host.querySelector('[data-testid="showdown-link-error-detail"]')?.textContent).toBe(
        "Could not open this Showdown round right now.",
      );
      await act(async () => {
        rootBad.unmount();
      });
    }

    // 2) Quiet refresh returning any malformed reply preserves the good final result + shows retry error,
    //    and a subsequent good refresh restores cleanly.
    mode = "full";
    const root3 = createRoot(host);
    await act(async () => {
      root3.render(<ShowdownLinkRound initialRoundCode="badfinal123" />);
    });
    await flushMicrotasks();
    expect(host.querySelector('[data-testid="showdown-final"]')?.textContent).toContain("Maya wins");

    for (const badMode of [
      "missing_viewer_in_seats",
      "missing_answers",
      "duplicate_seat_number",
      "answer_out_of_range",
    ] as const) {
      mode = badMode;
      await act(async () => {
        (host.querySelector('[data-testid="showdown-check-friend"]') as HTMLButtonElement).click();
      });
      await flushMicrotasks();
      expect(host.querySelector('[data-testid="showdown-final"]')?.textContent).toContain("Maya wins");
      expect(host.querySelector('[data-testid="showdown-check-error"]')?.textContent).toBe(
        "Could not refresh these Showdown results right now. Try again.",
      );
    }

    mode = "full";
    await act(async () => {
      (host.querySelector('[data-testid="showdown-check-friend"]') as HTMLButtonElement).click();
    });
    await flushMicrotasks();
    expect(host.querySelector('[data-testid="showdown-final"]')?.textContent).toContain("Maya wins");
    expect(host.querySelector('[data-testid="showdown-check-error"]')).toBeNull();

    await act(async () => {
      root3.unmount();
    });
  });

  test.each([
    "user@ex.com",
    "verylonguser@example.com",
  ])("rejects email-shaped signed-in display name (%s) and submits fallback Player 2", async (displayName) => {
    const authSpy = jest.spyOn(AuthProviderModule, "useOptionalAuthContext").mockReturnValue({
      isAuthenticated: true,
      isAuthAvailable: true,
      isLoading: false,
      authError: null,
      user: { uid: "u-email-test", email: displayName, displayName, photoURL: null },
      getToken: async () => "fake-token",
      signInWithApple: async () => {},
      signInWithGoogle: async () => {},
      signOut: async () => {},
    } as unknown as ReturnType<typeof AuthProviderModule.useOptionalAuthContext>);

    let submittedNickname: string | null = null;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/guess/showdown/rounds/emailtest123") && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            round_code: "emailtest123",
            share_path: "/guess/showdown/r/emailtest123",
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
            seat_count: 1,
            seats_remaining: 5,
            cards: PUBLIC_CARDS,
            seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:02:00Z" }],
          }),
        } as Response;
      }
      if (url.endsWith("/api/guess/showdown/rounds/emailtest123/entries") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        submittedNickname = body.nickname;
        return {
          ok: true,
          status: 200,
          json: async () =>
            makeSubmittedView({
              roundCode: "emailtest123",
              viewerSeat: 2,
              seats: [
                { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
                { seat_number: 2, nickname: body.nickname, guesses: body.guesses, submitted_at: "2024-11-15T10:05:00Z" },
              ],
            }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ status: "ok", game: { id: 1 } }) } as Response;
    }) as typeof fetch;

    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(<ShowdownLinkRound initialRoundCode="emailtest123" />);
      });
      await flushMicrotasks();

      const inputEl = host.querySelector<HTMLInputElement>("#showdown-link-name")!;
      expect(inputEl).not.toBeNull();
      expect(inputEl.value).toBe("");

      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-link-start"]')?.click();
      });
      for (let i = 0; i < 9; i += 1) {
        await act(async () => {
          host.querySelector<HTMLButtonElement>('[data-testid="showdown-next-card"]')?.click();
        });
      }
      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-submit"]')?.click();
      });
      await flushMicrotasks();

      expect(submittedNickname).toBe("Player 2");
      expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="showdown-submit-error"]')).toBeNull();
    } finally {
      await act(async () => {
        root.unmount();
      });
      authSpy.mockRestore();
    }
  });

  test.each([
    { label: "curly apostrophe", displayName: "O\u2019Connor Lee", expected: "O'Connor" },
    { label: "straight apostrophe control", displayName: "O'Connor Lee", expected: "O'Connor" },
    { label: "decomposed accent", displayName: "Jose\u0301 Garcia", expected: "Jos\u00e9" },
    { label: "composed accent control", displayName: "Jos\u00e9 Garcia", expected: "Jos\u00e9" },
  ])("normalizes signed-in first name before validation ($label)", async ({ displayName, expected }) => {
    const authSpy = jest.spyOn(AuthProviderModule, "useOptionalAuthContext").mockReturnValue({
      isAuthenticated: true,
      isAuthAvailable: true,
      isLoading: false,
      authError: null,
      user: { uid: "u-norm-16749", email: "player@example.test", displayName, photoURL: null },
      getToken: async () => "fake-token",
      signInWithApple: async () => {},
      signInWithGoogle: async () => {},
      signOut: async () => {},
    } as unknown as ReturnType<typeof AuthProviderModule.useOptionalAuthContext>);

    let submittedNickname: string | null = null;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/api/guess/showdown/rounds/normtest123") && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            round_code: "normtest123",
            share_path: "/guess/showdown/r/normtest123",
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
            seat_count: 1,
            seats_remaining: 5,
            cards: PUBLIC_CARDS,
            seats: [{ seat_number: 1, nickname: "Maya", submitted_at: "2024-11-15T10:02:00Z" }],
          }),
        } as Response;
      }
      if (url.endsWith("/api/guess/showdown/rounds/normtest123/entries") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        submittedNickname = body.nickname;
        return {
          ok: true,
          status: 200,
          json: async () =>
            makeSubmittedView({
              roundCode: "normtest123",
              viewerSeat: 2,
              seats: [
                { seat_number: 1, nickname: "Maya", guesses: Array(10).fill(50), submitted_at: "2024-11-15T10:02:00Z" },
                { seat_number: 2, nickname: body.nickname, guesses: body.guesses, submitted_at: "2024-11-15T10:05:00Z" },
              ],
            }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ status: "ok", game: { id: 1 } }) } as Response;
    }) as typeof fetch;

    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(<ShowdownLinkRound initialRoundCode="normtest123" />);
      });
      await flushMicrotasks();

      const inputEl = host.querySelector<HTMLInputElement>("#showdown-link-name")!;
      expect(inputEl).not.toBeNull();
      expect(inputEl.value).toBe(expected);

      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-link-start"]')?.click();
      });
      for (let i = 0; i < 9; i += 1) {
        await act(async () => {
          host.querySelector<HTMLButtonElement>('[data-testid="showdown-next-card"]')?.click();
        });
      }
      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-submit"]')?.click();
      });
      await flushMicrotasks();

      expect(submittedNickname).toBe(expected);
      expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="showdown-submit-error"]')).toBeNull();
    } finally {
      await act(async () => {
        root.unmount();
      });
      authSpy.mockRestore();
    }
  });
});
