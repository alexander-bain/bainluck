/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockSecret = "tok-labeler";
let mockEmail: string | null = "helper@example.com";
let mockUserId: number | null = 101;
let mockAccessLevel: "labeler" | "owner" = "labeler";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: mockSecret,
    mode: "account",
    email: mockEmail,
    userId: mockUserId,
    displayName: "Maya",
    accessLevel: mockAccessLevel,
    clearSecret: jest.fn(),
  }),
}));

import TasteArenaPage from "@/app/grade/arena/page";
import TasteArenaDuel from "@/components/grade/TasteArenaDuel";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushEffects() {
  for (let i = 0; i < 6; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

const jsonRes = (body: unknown) =>
  ({
    ok: true,
    status: 200,
    json: async () => body,
    text: async () => JSON.stringify(body),
  }) as unknown as Response;

const pairOne = {
  duel_id: "duel_pair_1",
  card_a: {
    id: 1,
    title: "Pair One Card A",
    category: "Sports",
    date_line: "Open",
    kind: "binary",
    options: [{ label: "Yes" }, { label: "No" }],
  },
  card_b: {
    id: 2,
    title: "Pair One Card B",
    category: "Weather",
    date_line: "Open",
    kind: "binary",
    options: [{ label: "Yes" }, { label: "No" }],
  },
};

const pairTwo = {
  duel_id: "duel_pair_2",
  card_a: {
    id: 3,
    title: "Pair Two Card A",
    category: "Economics",
    date_line: "Open",
    kind: "binary",
    options: [{ label: "Yes" }, { label: "No" }],
  },
  card_b: {
    id: 4,
    title: "Pair Two Card B",
    category: "Tech",
    date_line: "Open",
    kind: "binary",
    options: [{ label: "Yes" }, { label: "No" }],
  },
};

const cloverState = {
  xp: 30,
  stage: 1,
  stage_name: "Sprout Scout",
  min_xp: 0,
  next_stage_xp: 120,
  streak: 1,
  duels_today: 1,
  duels_total: 1,
  mood: "curious" as const,
  last_quip: "Clean read.",
};

const walletState = {
  rate_cents: 25,
  earned_today_cents: 25,
  unpaid_balance_cents: 25,
  lifetime_paid_cents: 0,
  recent_payouts: [],
};

describe("TasteArenaPage Back-while-Next-pending race", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockSecret = "tok-labeler";
    mockEmail = "helper@example.com";
    mockUserId = 101;
    mockAccessLevel = "labeler";
    window.sessionStorage.clear();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    jest.restoreAllMocks();
  });

  it("ignores a stale /next-duel response that resolves after Back and keeps revision bound to pair 1", async () => {
    let duelCallCount = 0;
    let resolveNextDuel!: (res: Response) => void;
    const postedTurns: Array<{ duel_id: string; verdict: string; guess_a: unknown; issue_tags: string[] }> = [];

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCallCount += 1;
        if (duelCallCount === 1) return Promise.resolve(jsonRes(pairOne));
        return new Promise<Response>((resolve) => {
          resolveNextDuel = resolve;
        });
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        const body = JSON.parse(String(init?.body || "{}"));
        postedTurns.push(body);
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 12,
            earned_cents: postedTurns.length === 1 ? 25 : 0,
            xp_gained: postedTurns.length === 1 ? 30 : 0,
            stage_up: false,
            revised: postedTurns.length > 1,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Nice call.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    expect(container.textContent).toContain("Pair One Card A");

    // Pick guess, tag, and verdict on pair 1
    await act(async () => {
      (container.querySelector('[data-testid="guess-a-70"]') as HTMLButtonElement).click();
      (container.querySelector('[data-testid="tag-too_niche"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns).toHaveLength(1);
    expect(postedTurns[0].duel_id).toBe("duel_pair_1");

    // Click Next duel (response is HELD pending)
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // While /next-duel is pending, the reveal face remains (guess chips gone) and tag chips are disabled!
    expect(container.querySelector('[data-testid="guess-a-70"]')).toBeNull();
    expect((container.querySelector('[data-testid="tag-too_niche"]') as HTMLButtonElement).disabled).toBe(true);

    // Click Back WHILE /next-duel is still pending!
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Now release the stale pair 2 response — it MUST be ignored!
    await act(async () => {
      resolveNextDuel(jsonRes(pairTwo));
      await Promise.resolve();
    });
    await flushEffects();

    expect(container.textContent).toContain("Pair One Card A");
    expect(container.textContent).not.toContain("Pair Two Card A");
    expect(container.textContent).toContain("Changed your mind?");

    // Press "2" -> revision MUST go to duel_pair_1, NOT duel_pair_2!
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "2" }));
    });
    await flushEffects();

    expect(postedTurns).toHaveLength(2);
    expect(postedTurns[1].duel_id).toBe("duel_pair_1");
    expect(postedTurns[1].verdict).toBe("b_better");
    expect(postedTurns[1].guess_a).toBe(70);
    expect(postedTurns[1].issue_tags).toEqual(["too_niche"]);
  });

  it("disables Next duel while a revision POST is pending so no cross-pair response leaks", async () => {
    let turnCount = 0;
    let resolveRevision!: (res: Response) => void;

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pairOne));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        turnCount += 1;
        if (turnCount === 1) {
          return Promise.resolve(
            jsonRes({
              actual_a: 62,
              actual_b: 38,
              options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
              options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
              reveal_line_a: "62% Yes",
              reveal_line_b: "38% Yes",
              accuracy_a_pts: 8,
              accuracy_b_pts: 12,
              earned_cents: 25,
              xp_gained: 30,
              stage_up: false,
              revised: false,
              clover_state: cloverState,
              wallet: walletState,
              quip: "Initial.",
            }),
          );
        }
        return new Promise<Response>((resolve) => {
          resolveRevision = resolve;
        });
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Save pair 1
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Click Back to enter revision mode, then submit revision (HELD pending)
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Next duel AND Back must both be disabled while the revision POST is in flight
    expect((container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).disabled).toBe(true);
    expect((container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement | null)?.disabled ?? true).toBe(true);

    // Resolve revision and verify Next unlocks cleanly
    await act(async () => {
      resolveRevision(
        jsonRes({
          actual_a: 62,
          actual_b: 38,
          options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
          options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
          reveal_line_a: "62% Yes",
          reveal_line_b: "38% Yes",
          accuracy_a_pts: 8,
          accuracy_b_pts: 12,
          earned_cents: 0,
          xp_gained: 0,
          stage_up: false,
          revised: true,
          clover_state: cloverState,
          wallet: walletState,
          quip: "Revised.",
        }),
      );
      await Promise.resolve();
    });
    await flushEffects();
    expect((container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).disabled).toBe(false);
    expect(container.textContent).toContain("Verdict updated");
  });

  it("blocks voting while /undo is pending after reload and restores cleanly when /undo resolves", async () => {
    let resolveUndo!: (res: Response) => void;
    const postedTurns: unknown[] = [];

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: true }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/undo")) {
        return new Promise<Response>((resolve) => {
          resolveUndo = resolve;
        });
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        return Promise.resolve(jsonRes({}));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Click Back after fresh reload -> POST /undo is HELD pending
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Voting, guesses, tags, and Back must be locked while /undo is pending
    expect((container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).disabled).toBe(true);
    expect((container.querySelector('[data-testid="guess-a-70"]') as HTMLButtonElement).disabled).toBe(true);
    expect((container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).disabled).toBe(true);

    // Hotkey behind pending /undo must not submit
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "1" }));
    });
    expect(postedTurns).toHaveLength(0);

    // Resolve /undo -> restores Pair One in revision mode
    await act(async () => {
      resolveUndo(
        jsonRes({
          duel_id: pairOne.duel_id,
          card_a: pairOne.card_a,
          card_b: pairOne.card_b,
          guess_a: 70,
          guess_b: 30,
          verdict: "a_better",
          issue_tags: ["too_niche"],
          result: {
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: 25,
            xp_gained: 45,
            stage_up: false,
            revised: false,
            quip: "Restored.",
          },
        }),
      );
      await Promise.resolve();
    });
    await flushEffects();
    expect(container.textContent).toContain("Pair One Card A");
    expect(container.textContent).toContain("Changed your mind?");
  });

  it("keeps voting locked with Retry button when /next-duel fails after a submitted duel", async () => {
    let duelCall = 0;
    const postedTurns: unknown[] = [];

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCall += 1;
        if (duelCall === 1) return Promise.resolve(jsonRes(pairOne));
        return Promise.resolve({
          ok: false,
          status: 503,
          json: async () => ({ detail: "unavailable" }),
          text: async () => "unavailable",
        } as unknown as Response);
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: 25,
            xp_gained: 30,
            stage_up: false,
            revised: false,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Saved.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    await act(async () => {
      (container.querySelector('[data-testid="guess-a-70"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns).toHaveLength(1);

    // Click Next duel -> fails 503; submitted state MUST stay locked with Retry button!
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    expect((container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).disabled).toBe(true);
    expect(container.querySelector('[data-testid="guess-a-70"]')).toBeNull();
    expect((container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).textContent).toContain(
      "Retry next duel",
    );
    expect(postedTurns).toHaveLength(1);
  });

  it("clamps play_ms to 600000 after idling 660000ms", async () => {
    const nowSpy = jest.spyOn(Date, "now");
    let currentTime = 1_700_000_000_000;
    nowSpy.mockImplementation(() => currentTime);

    const postedTurns: Array<{ play_ms: number }> = [];
    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pairOne));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: 25,
            xp_gained: 30,
            stage_up: false,
            revised: false,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Saved.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Idle 660,000ms (11 minutes)
    currentTime += 660_000;

    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    expect(postedTurns).toHaveLength(1);
    expect(postedTurns[0].play_ms).toBe(600_000);
  });

  it("ignores same-account session token refresh and preserves stashed B guesses/tags across Back->Next", async () => {
    let duelCalls = 0;
    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCalls += 1;
        return Promise.resolve(jsonRes(duelCalls === 1 ? pairOne : pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: 25,
            xp_gained: 30,
            stage_up: false,
            revised: false,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Saved.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(duelCalls).toBe(1);

    // Same-account token rotates — MUST NOT refetch /next-duel or replace pairOne!
    mockSecret = "tok-labeler-refreshed-2";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(duelCalls).toBe(1);
    expect(container.textContent).toContain("Pair One Card A");

    // Save pairOne, advance to pairTwo, pick guess 90% + tag too_obvious on pairTwo
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCalls).toBe(2);
    expect(container.textContent).toContain("Pair Two Card A");

    await act(async () => {
      (container.querySelector('[data-testid="guess-a-90"]') as HTMLButtonElement).click();
      (container.querySelector('[data-testid="tag-too_obvious"]') as HTMLButtonElement).click();
    });

    // Go Back to pairOne, then continue Next back to stashed pairTwo -> B's guess & tag MUST survive!
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.textContent).toContain("Pair One Card A");

    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.textContent).toContain("Pair Two Card A");
    expect(
      (container.querySelector('[data-testid="guess-a-90"]') as HTMLButtonElement).getAttribute("aria-pressed"),
    ).toBe("true");
  });

  it("accumulates play_ms across Back->Next on stashed duel and resets all state when switching accounts", async () => {
    const nowSpy = jest.spyOn(Date, "now");
    let currentTime = 1_700_000_000_000;
    nowSpy.mockImplementation(() => currentTime);

    let duelCalls = 0;
    const postedTurns: Array<{ duel_id: string; play_ms: number }> = [];
    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCalls += 1;
        return Promise.resolve(jsonRes(duelCalls === 1 ? pairOne : duelCalls === 2 ? pairTwo : pairOne));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: 25,
            xp_gained: 30,
            stage_up: false,
            revised: false,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Saved.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Save pairOne and advance to pairTwo
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Spend 2000ms on pairTwo, go Back to pairOne, return to pairTwo, wait 150ms, vote!
    currentTime += 2000;
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    currentTime += 5000; // time spent revising pairOne should NOT count toward pairTwo
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    currentTime += 150;
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    expect(postedTurns[1].duel_id).toBe("duel_pair_2");
    expect(postedTurns[1].play_ms).toBe(2150);

    // Now switch to a DISTINCT account at the same accessLevel -> full reset & fresh fetch!
    mockUserId = 102;
    mockEmail = "other-helper@example.com";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    expect(duelCalls).toBe(3);
    expect(container.textContent).toContain("Pair One Card A");
    expect(container.querySelector('[data-testid="back-duel-btn"]')).toBeNull();
  });

  it("resets all local state when userId changes even with absent or equal emails", async () => {
    mockEmail = null;
    mockUserId = 201;
    const postedTurns: Array<{ duel_id: string; guess_a: unknown; issue_tags: string[] }> = [];

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(mockUserId === 201 ? pairOne : pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        return Promise.resolve(
          jsonRes({
            actual_a: 60,
            actual_b: 40,
            options_a: [{ label: "Yes", pct: 60 }, { label: "No", pct: 40 }],
            options_b: [{ label: "Yes", pct: 40 }, { label: "No", pct: 60 }],
            reveal_line_a: "60% Yes",
            reveal_line_b: "40% Yes",
            accuracy_a_pts: 10,
            accuracy_b_pts: 10,
            earned_cents: 25,
            xp_gained: 20,
            stage_up: false,
            revised: false,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Saved.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    await act(async () => {
      (container.querySelector('[data-testid="guess-a-90"]') as HTMLButtonElement).click();
      (container.querySelector('[data-testid="tag-too_niche"]') as HTMLButtonElement).click();
    });

    // Switch userId while email remains null at the same accessLevel
    mockUserId = 202;
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    expect(container.textContent).toContain("Pair Two Card A");
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns[0].duel_id).toBe("duel_pair_2");
    expect(postedTurns[0].guess_a).toBeNull();
    expect(postedTurns[0].issue_tags).toEqual([]);
  });

  it("ignores a slow owner overview from grader 1 after switching to grader 2 and keeps stable mark-paid idempotency_key", async () => {
    mockAccessLevel = "owner";
    mockUserId = 301;
    mockEmail = "owner1@example.com";
    let overviewCalls = 0;
    let resolveFirstOverview!: (res: Response) => void;
    const paidBodies: Array<{ idempotency_key?: string }> = [];
    let failFirstPay = true;

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: true, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pairOne));
      }
      if (url.includes("/api/admin/taste-arena/owner/overview")) {
        overviewCalls += 1;
        if (overviewCalls === 1) {
          return new Promise<Response>((resolve) => {
            resolveFirstOverview = resolve;
          });
        }
        return Promise.resolve(
          jsonRes({
            impact: {
              grades_by_surface: {},
              total_grades: 77,
              duels_completed: 22,
              mean_surprise_pts: 9.5,
              issue_tags: {},
              pipeline_counts: { open_markets: 100, tracked_events: 50, taste_arena_duels: 22 },
            },
            helpers: [
              {
                user_id: 9,
                display_name: "Helper Nine",
                email_masked: "h…@example.com",
                access_level: "labeler",
                duels_today: 2,
                duels_7d: 4,
                duels_total: 4,
                attentiveness_pct: 100,
                rate_cents: 25,
                unpaid_balance_cents: 100,
                lifetime_paid_cents: 0,
                last_active_at: null,
                payouts: [],
              },
            ],
          }),
        );
      }
      if (url.includes("/api/admin/taste-arena/owner/mark-paid")) {
        paidBodies.push(JSON.parse(String(init?.body || "{}")));
        if (failFirstPay) {
          failFirstPay = false;
          return Promise.resolve({
            ok: false,
            status: 503,
            json: async () => ({ detail: "lost reply" }),
            text: async () => "lost reply",
          } as unknown as Response);
        }
        return Promise.resolve(jsonRes({ status: "ok" }));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Open cockpit for owner 1 (overview held pending)
    await act(async () => {
      (container.querySelector('[data-testid="open-cockpit-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Switch to owner 2 and open cockpit (resolves with total_grades: 77)
    mockUserId = 302;
    mockEmail = "owner2@example.com";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="open-cockpit-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.textContent).toContain("77");

    // Late overview from owner 1 resolves with stale total_grades: 999 -> MUST be ignored!
    await act(async () => {
      resolveFirstOverview(
        jsonRes({
          impact: {
            grades_by_surface: {},
            total_grades: 999,
            duels_completed: 999,
            mean_surprise_pts: 1.0,
            issue_tags: {},
            pipeline_counts: { open_markets: 999, tracked_events: 999, taste_arena_duels: 999 },
          },
          helpers: [],
        }),
      );
    });
    await flushEffects();
    expect(container.textContent).toContain("77");
    expect(container.textContent).not.toContain("999");

    // Switch to Helpers tab and test stable idempotency_key across retry
    await act(async () => {
      (container.querySelector('[data-testid="cockpit-tab-helpers"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="mark-paid-9"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="mark-paid-9"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(paidBodies).toHaveLength(2);
    expect(paidBodies[0].idempotency_key).toBeTruthy();
    expect(paidBodies[1].idempotency_key).toBe(paidBodies[0].idempotency_key);
  });

  it("preserves duel A's original play_ms when revising A after spending time on B", async () => {
    const nowSpy = jest.spyOn(Date, "now");
    let currentTime = 1_700_000_000_000;
    nowSpy.mockImplementation(() => currentTime);

    let duelCalls = 0;
    const postedTurns: Array<{ duel_id: string; play_ms: number; verdict: string }> = [];
    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCalls += 1;
        return Promise.resolve(jsonRes(duelCalls === 1 ? pairOne : pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: postedTurns.length === 1 ? 25 : 0,
            xp_gained: postedTurns.length === 1 ? 20 : 0,
            stage_up: false,
            revised: postedTurns.length > 1,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Saved.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    currentTime += 150;
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns[0].play_ms).toBe(150);

    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    currentTime += 2000;
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    currentTime += 4000;
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns[1].duel_id).toBe("duel_pair_1");
    expect(postedTurns[1].play_ms).toBe(150);
  });

  it("renders server-Back pick markers for option_id, option_index, and exact full label when IDs are present", async () => {
    const multiCard = {
      id: 901,
      title: "Who wins?",
      category: "Sports",
      date_line: "Open",
      kind: "multi" as const,
      options: [
        { index: 0, id: "out_1", label: "Alpha Team" },
        { index: 1, id: "out_2", label: "Beta Team" },
      ],
    };
    const revealResult = {
      actual_a: 65,
      actual_b: 50,
      options_a: [
        { index: 0, id: "out_1", label: "Alpha Team", pct: 65 },
        { index: 1, id: "out_2", label: "Beta Team", pct: 35 },
      ],
      options_b: [
        { index: 0, id: "yes", label: "Yes", pct: 50 },
        { index: 1, id: "no", label: "No", pct: 50 },
      ],
      reveal_line_a: "Alpha leads",
      reveal_line_b: "50% Yes",
      accuracy_a_pts: 0,
      accuracy_b_pts: 0,
      earned_cents: 25,
      xp_gained: 20,
      stage_up: false,
      clover_state: { ...cloverState, stage: 1 as const },
      wallet: walletState,
      quip: "Nice.",
    };

    for (const guessValue of ["out_2", 1, "Beta Team"] as const) {
      await act(async () => {
        root.render(
          React.createElement(TasteArenaDuel, {
            duelId: "duel_marker",
            cardA: multiCard,
            cardB: pairOne.card_b as typeof multiCard,
            guessA: guessValue,
            guessB: 50,
            selectedTags: [],
            result: revealResult,
            submitting: false,
            onGuessA: jest.fn(),
            onGuessB: jest.fn(),
            onToggleTag: jest.fn(),
            onSubmitVerdict: jest.fn(),
            onNextDuel: jest.fn(),
          }),
        );
      });
      const cardAEl = container.querySelector('[data-testid="duel-card-a"]')!;
      // Only Beta Team (not Alpha Team) gets the result circle marker svg!
      const svgs = cardAEl.querySelectorAll("svg");
      expect(svgs.length).toBe(1);
    }
  });

  it("excludes /undo server latency from B's accumulated play_ms", async () => {
    const nowSpy = jest.spyOn(Date, "now");
    let currentTime = 1_700_000_000_000;
    nowSpy.mockImplementation(() => currentTime);

    let resolveUndo!: (res: Response) => void;
    const postedTurns: Array<{ duel_id: string; play_ms: number }> = [];

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: true }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/undo")) {
        return new Promise<Response>((resolve) => {
          resolveUndo = resolve;
        });
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: 0,
            xp_gained: 0,
            stage_up: false,
            revised: true,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Updated.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Spend 100ms on pairTwo, click Back (undo held for 900ms)
    currentTime += 100;
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    currentTime += 900;
    await act(async () => {
      resolveUndo(
        jsonRes({
          duel_id: pairOne.duel_id,
          card_a: pairOne.card_a,
          card_b: pairOne.card_b,
          guess_a: 50,
          guess_b: 50,
          verdict: "a_better",
          issue_tags: [],
          play_ms: 150,
          result: {
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 12,
            accuracy_b_pts: 12,
            earned_cents: 25,
            xp_gained: 20,
            stage_up: false,
            quip: "Saved.",
          },
        }),
      );
    });
    await flushEffects();

    // Return to pairTwo, spend another 100ms, vote -> B MUST send 200ms (NOT 1100ms!)
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    currentTime += 100;
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns[0].duel_id).toBe("duel_pair_2");
    expect(postedTurns[0].play_ms).toBe(200);
  });

  it("persists mark-paid idempotency_key across remount and isolates keys per owner identity", async () => {
    mockAccessLevel = "owner";
    mockUserId = 401;
    mockEmail = "owner1@example.com";
    const paidCalls: Array<{ owner: number; key: string }> = [];
    let holdFirstResolve!: (res: Response) => void;
    let callNum = 0;

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: true, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pairOne));
      }
      if (url.includes("/api/admin/taste-arena/owner/overview")) {
        return Promise.resolve(
          jsonRes({
            impact: {
              grades_by_surface: {},
              total_grades: 10,
              duels_completed: 5,
              mean_surprise_pts: 8,
              issue_tags: {},
              pipeline_counts: { open_markets: 10, tracked_events: 5, taste_arena_duels: 5 },
            },
            helpers: [
              {
                user_id: 9,
                display_name: "Helper Nine",
                email_masked: "h…@example.com",
                access_level: "labeler",
                duels_today: 2,
                duels_7d: 4,
                duels_total: 4,
                attentiveness_pct: 100,
                rate_cents: 25,
                unpaid_balance_cents: 100,
                lifetime_paid_cents: 0,
                last_active_at: null,
                payouts: [],
              },
            ],
          }),
        );
      }
      if (url.includes("/api/admin/taste-arena/owner/mark-paid")) {
        callNum += 1;
        const body = JSON.parse(String(init?.body || "{}"));
        paidCalls.push({ owner: mockUserId ?? 0, key: String(body.idempotency_key || "") });
        if (callNum === 1) {
          return Promise.resolve({
            ok: false,
            status: 503,
            json: async () => ({ detail: "lost reply" }),
            text: async () => "lost reply",
          } as unknown as Response);
        }
        if (callNum === 2) {
          return new Promise<Response>((resolve) => {
            holdFirstResolve = resolve;
          });
        }
        if (callNum === 3) {
          return Promise.resolve({
            ok: false,
            status: 503,
            json: async () => ({ detail: "lost reply owner 2" }),
            text: async () => "lost reply owner 2",
          } as unknown as Response);
        }
        return Promise.resolve(jsonRes({ status: "ok" }));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    const openHelpersAndPay = async () => {
      await act(async () => {
        (container.querySelector('[data-testid="open-cockpit-btn"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      await act(async () => {
        (container.querySelector('[data-testid="cockpit-tab-helpers"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      await act(async () => {
        (container.querySelector('[data-testid="mark-paid-9"]') as HTMLButtonElement).click();
      });
      await flushEffects();
    };

    // Mount 1: owner 401 fails with 503
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    await openHelpersAndPay();

    // Unmount and REMOUNT: owner 401 retry MUST send the EXACT SAME key! (Held in flight)
    await act(async () => {
      root.unmount();
    });
    root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    await openHelpersAndPay();
    expect(paidCalls[0].key).toBeTruthy();
    expect(paidCalls[1].key).toBe(paidCalls[0].key);

    // Switch to owner 402 while owner 401's 2nd call is STILL pending; owner 402 gets its OWN key and fails 503
    mockUserId = 402;
    mockEmail = "owner2@example.com";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    await openHelpersAndPay();
    expect(paidCalls[2].key).toBeTruthy();
    expect(paidCalls[2].key).not.toBe(paidCalls[0].key);

    // Now owner 401's late 200 resolves -> MUST NOT delete owner 402's pending key!
    await act(async () => {
      holdFirstResolve(jsonRes({ status: "ok" }));
    });
    await flushEffects();

    // Retry owner 402 -> MUST reuse owner 402's exact key!
    await act(async () => {
      (container.querySelector('[data-testid="mark-paid-9"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(paidCalls[3].key).toBe(paidCalls[2].key);

    // Return to owner 401 WITHOUT remount -> owner 401's completed key was cleared, so a FRESH key is generated!
    mockUserId = 401;
    mockEmail = "owner1@example.com";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    await openHelpersAndPay();
    expect(paidCalls[4].key).toBeTruthy();
    expect(paidCalls[4].key).not.toBe(paidCalls[0].key);
  });

  it("excludes failed /undo and failed /turn network waits from play_ms on retry", async () => {
    const nowSpy = jest.spyOn(Date, "now");
    let currentTime = 1_700_000_000_000;
    nowSpy.mockImplementation(() => currentTime);

    let rejectUndo!: (err: Error) => void;
    let rejectTurn!: (err: Error) => void;
    let turnAttempt = 0;
    const postedTurns: Array<{ duel_id: string; play_ms: number }> = [];

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: true }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/undo")) {
        return new Promise<Response>((_resolve, reject) => {
          rejectUndo = reject;
        });
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        turnAttempt += 1;
        postedTurns.push(JSON.parse(String(init?.body || "{}")));
        if (turnAttempt === 1) {
          return new Promise<Response>((_resolve, reject) => {
            rejectTurn = reject;
          });
        }
        return Promise.resolve(
          jsonRes({
            actual_a: 62,
            actual_b: 38,
            options_a: [{ label: "Yes", pct: 62 }, { label: "No", pct: 38 }],
            options_b: [{ label: "Yes", pct: 38 }, { label: "No", pct: 62 }],
            reveal_line_a: "62% Yes",
            reveal_line_b: "38% Yes",
            accuracy_a_pts: 8,
            accuracy_b_pts: 8,
            earned_cents: 25,
            xp_gained: 20,
            stage_up: false,
            revised: false,
            clover_state: cloverState,
            wallet: walletState,
            quip: "Saved.",
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Spend 100ms, failed /undo hangs 900ms
    currentTime += 100;
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    currentTime += 900;
    await act(async () => {
      rejectUndo(new Error("undo 500"));
    });
    await flushEffects();

    // Spend 50ms, failed /turn hangs 900ms
    currentTime += 50;
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    currentTime += 900;
    await act(async () => {
      rejectTurn(new Error("turn 500"));
    });
    await flushEffects();

    // Spend 50ms and retry -> MUST send 200ms (100 + 50 + 50), NOT 2000ms!
    currentTime += 50;
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns[0].play_ms).toBe(150);
    expect(postedTurns[1].play_ms).toBe(200);
  });
});

describe("TasteArenaPage lost-offer recovery client_request_id and copy", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockSecret = "tok-labeler";
    mockEmail = "helper@example.com";
    mockUserId = 101;
    mockAccessLevel = "labeler";
    window.sessionStorage.clear();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    jest.restoreAllMocks();
  });

  const makeTurn = () => ({
    actual_a: 60,
    actual_b: 40,
    options_a: [{ label: "Yes", pct: 60 }, { label: "No", pct: 40 }],
    options_b: [{ label: "Yes", pct: 40 }, { label: "No", pct: 60 }],
    reveal_line_a: "60% Yes",
    reveal_line_b: "40% Yes",
    accuracy_a_pts: 10,
    accuracy_b_pts: 10,
    earned_cents: 25,
    xp_gained: 30,
    stage_up: false,
    revised: false,
    clover_state: cloverState,
    wallet: walletState,
    quip: "Saved.",
  });

  it("reuses client_request_id on Retry after a dropped reply, then generates a fresh id after success", async () => {
    const reqIds: Array<string | null> = [];
    let duelCalls = 0;

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCalls += 1;
        const parsed = new URL(url, "http://localhost");
        reqIds.push(parsed.searchParams.get("client_request_id"));
        if (duelCalls === 1) return Promise.resolve(jsonRes(pairOne));
        if (duelCalls === 2) return Promise.reject(new Error("Connection dropped"));
        return Promise.resolve(jsonRes(pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurn()));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(duelCalls).toBe(1);

    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // First Next drops -> request id R1 sent
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCalls).toBe(2);
    expect(reqIds[1]).toBeTruthy();

    // Retry sends EXACT same client_request_id R1 and succeeds
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCalls).toBe(3);
    expect(reqIds[2]).toBe(reqIds[1]);
    expect(container.textContent).toContain("Pair Two Card A");

    // Save Pair Two and press Next -> MUST generate a FRESH client_request_id R2
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCalls).toBe(4);
    expect(reqIds[3]).toBeTruthy();
    expect(reqIds[3]).not.toBe(reqIds[1]);
  });

  it("keeps client_request_id across Back + keep/revise after a dropped /next-duel reply", async () => {
    const reqIds: Array<string | null> = [];
    let duelCalls = 0;

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCalls += 1;
        reqIds.push(new URL(url, "http://localhost").searchParams.get("client_request_id"));
        if (duelCalls === 1) return Promise.resolve(jsonRes(pairOne));
        if (duelCalls === 2) return Promise.reject(new Error("Connection dropped"));
        return Promise.resolve(jsonRes(pairTwo));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurn()));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(reqIds[1]).toBeTruthy();

    // Back -> revise -> Next MUST still send the same client_request_id
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(reqIds[2]).toBe(reqIds[1]);
    expect(container.textContent).toContain("Pair Two Card A");
  });

  it("clears pending client_request_id on account switch so account B gets a fresh id", async () => {
    const reqIds: Array<string | null> = [];
    let duelCalls = 0;

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCalls += 1;
        reqIds.push(new URL(url, "http://localhost").searchParams.get("client_request_id"));
        if (duelCalls === 2) return Promise.reject(new Error("Dropped for A"));
        return Promise.resolve(jsonRes(pairOne));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurn()));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(reqIds[1]).toBeTruthy();

    // Switch to account B
    mockUserId = 202;
    mockEmail = "helper-b@example.com";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(reqIds[3]).toBeTruthy();
    expect(reqIds[3]).not.toBe(reqIds[1]);
  });

  it("distinguishes offered from opened in the no_pairs_left message", async () => {
    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(
          jsonRes({
            duel_id: "stop_no_pairs",
            card_a: pairOne.card_a,
            card_b: pairOne.card_b,
            deck: {
              mode: "no_pairs_left",
              wave_label: "Wave Test",
              batch_id: "wave_test_50",
              batch_label: "Wave Test · No pairs left",
              completed_cards: 48,
              answered_cards: 48,
              offered_unanswered_cards: 2,
              unpaired_cards: 0,
              total_cards: 50,
              remaining_cards: 0,
              all_answered: false,
              no_pairs_available: true,
              wave_complete: false,
            },
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    const text = container.querySelector('[data-testid="arena-no-pairs-left"]')?.textContent ?? "";
    expect(text).toContain("2 cards previously offered without a saved answer (may not have reached your screen).");
    expect(text).not.toContain("previously opened");
  });
});
