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

describe("Call 576: Back during pending Next preserves final pair and saved progress", () => {
  let container: HTMLDivElement;
  let root: Root;

  const makeStagedPair = (
    id: string,
    cardAId: number,
    cardBId: number,
    titleA: string,
    titleB: string,
    answered: number,
    remaining: number,
    kind: "binary" | "multi" = "binary",
  ) => {
    const options =
      kind === "multi"
        ? [
            { index: 0, id: "opt-0", label: "North" },
            { index: 1, id: "opt-1", label: "South" },
            { index: 2, id: "opt-2", label: "East" },
          ]
        : [{ label: "Yes" }, { label: "No" }];
    return {
      duel_id: id,
      card_a: { id: cardAId, title: titleA, category: "Sports", date_line: "Open", kind, options },
      card_b: { id: cardBId, title: titleB, category: "Weather", date_line: "Open", kind, options },
      deck: {
        mode: "staged_wave" as const,
        wave_label: "Wave Test",
        batch_id: "wave_test_50",
        batch_label: "Wave Test · 50 cards",
        completed_cards: answered,
        answered_cards: answered,
        offered_unanswered_cards: 0,
        unpaired_cards: 0,
        total_cards: 50,
        remaining_cards: remaining,
        all_answered: false,
        no_pairs_available: false,
        wave_complete: false,
      },
    };
  };

  const makeTurnResponse = (revised: boolean, kind: "binary" | "multi" = "binary") => ({
    actual_a: kind === "multi" ? 54 : 62,
    actual_b: kind === "multi" ? 41 : 38,
    options_a:
      kind === "multi"
        ? [
            { index: 0, id: "opt-0", label: "North", pct: 54 },
            { index: 1, id: "opt-1", label: "South", pct: 26 },
            { index: 2, id: "opt-2", label: "East", pct: 20 },
          ]
        : [
            { label: "Yes", pct: 62 },
            { label: "No", pct: 38 },
          ],
    options_b:
      kind === "multi"
        ? [
            { index: 0, id: "opt-0", label: "North", pct: 41 },
            { index: 1, id: "opt-1", label: "South", pct: 35 },
            { index: 2, id: "opt-2", label: "East", pct: 24 },
          ]
        : [
            { label: "Yes", pct: 38 },
            { label: "No", pct: 62 },
          ],
    reveal_line_a: "Revealed A",
    reveal_line_b: "Revealed B",
    accuracy_a_pts: 8,
    accuracy_b_pts: 12,
    earned_cents: revised ? 0 : 25,
    xp_gained: revised ? 0 : 30,
    stage_up: false,
    revised,
    clover_state: cloverState,
    wallet: walletState,
    quip: "Saved.",
  });

  const waveComplete = {
    duel_id: "stop_wave_complete",
    card_a: pairOne.card_a,
    card_b: pairOne.card_b,
    deck: {
      mode: "wave_complete" as const,
      wave_label: "Wave Test",
      batch_id: "wave_test_50",
      batch_label: "Wave Test · 50 cards",
      completed_cards: 50,
      answered_cards: 50,
      offered_unanswered_cards: 0,
      unpaired_cards: 0,
      total_cards: 50,
      remaining_cards: 0,
      all_answered: true,
      no_pairs_available: false,
      wave_complete: true,
    },
  };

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

  it("preserves the registered final pair when Back precedes the Next reply (KEEP verdict) and finishes 50/50", async () => {
    let duelCallCount = 0;
    let resolveSecondDuel!: (res: Response) => void;
    const postedTurns: Array<{ duel_id: string; verdict: string }> = [];

    const first = makeStagedPair("duel_47_48", 47, 48, "Card 47 Binary", "Card 48 Binary", 46, 4, "binary");
    const last = makeStagedPair("duel_49_50", 49, 50, "Card 49 Multi", "Card 50 Multi", 48, 2, "multi");

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCallCount += 1;
        if (duelCallCount === 1) return Promise.resolve(jsonRes(first));
        if (duelCallCount === 2) {
          return new Promise<Response>((resolve) => {
            resolveSecondDuel = resolve;
          });
        }
        return Promise.resolve(jsonRes(waveComplete));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        const body = JSON.parse(String(init?.body || "{}"));
        postedTurns.push(body);
        return Promise.resolve(jsonRes(makeTurnResponse(false, body.duel_id === "duel_49_50" ? "multi" : "binary")));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("46 of 50 answered");

    // Save pair 1 -> progress immediately advances to 48 of 50 answered
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns).toHaveLength(1);
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Press Next (held), then press Back while pending
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Deliver the registered final pair reply while revising pair 1
    await act(async () => {
      resolveSecondDuel(jsonRes(last));
      await Promise.resolve();
    });
    await flushEffects();

    // Restored pair 1 stays on screen and keeps 48 of 50 answered
    expect(container.textContent).toContain("Card 47 Binary");
    expect(container.textContent).not.toContain("Card 49 Multi");
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Keep verdict (no new turn POST) and press Next -> MUST show stashed final pair with NO extra /next-duel call
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCallCount).toBe(2);
    expect(container.textContent).toContain("Card 49 Multi");
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Save final pair -> progress immediately shows 50 of 50 answered
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns).toHaveLength(2);
    expect(postedTurns[1].duel_id).toBe("duel_49_50");
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("50 of 50 answered");

    // Press Next -> wave_complete at 50/50
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCallCount).toBe(3);
    expect(container.querySelector('[data-testid="arena-wave-complete"]')).not.toBeNull();
  });

  it("preserves the registered final pair through Back + REVISE without double-counting progress", async () => {
    let duelCallCount = 0;
    let resolveSecondDuel!: (res: Response) => void;
    const postedTurns: Array<{ duel_id: string; verdict: string }> = [];

    const first = makeStagedPair("duel_47_48", 47, 48, "Card 47 Multi", "Card 48 Binary", 46, 4, "multi");
    const last = makeStagedPair("duel_49_50", 49, 50, "Card 49 Binary", "Card 50 Binary", 48, 2, "binary");

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCallCount += 1;
        if (duelCallCount === 1) return Promise.resolve(jsonRes(first));
        if (duelCallCount === 2) {
          return new Promise<Response>((resolve) => {
            resolveSecondDuel = resolve;
          });
        }
        return Promise.resolve(jsonRes(waveComplete));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        const body = JSON.parse(String(init?.body || "{}"));
        postedTurns.push(body);
        const isRev = postedTurns.filter((t) => t.duel_id === body.duel_id).length > 1;
        return Promise.resolve(jsonRes(makeTurnResponse(isRev, body.duel_id === "duel_47_48" ? "multi" : "binary")));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    // Save pair 1 (46 -> 48)
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Next (held) -> Back -> reply arrives while revising -> revise pair 1 verdict
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      resolveSecondDuel(jsonRes(last));
      await Promise.resolve();
    });
    await flushEffects();

    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns).toHaveLength(2);
    expect(postedTurns[1]).toMatchObject({ duel_id: "duel_47_48", verdict: "b_better" });
    // Revision MUST NOT double-count 48 -> 50!
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Next MUST immediately display the stashed final pair with NO extra /next-duel request
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCallCount).toBe(2);
    expect(container.textContent).toContain("Card 49 Binary");

    // Save final pair -> 50 of 50 answered
    await act(async () => {
      (container.querySelector('[data-testid="verdict-both_great"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("50 of 50 answered");
  });

  it("reuses the in-flight /next-duel promise when Next is pressed again before the held reply resolves and advances to wave_complete", async () => {
    let duelCallCount = 0;
    let resolveSecondDuel!: (res: Response) => void;
    const first = makeStagedPair("duel_47_48", 47, 48, "Card 47", "Card 48", 46, 4);
    const last = makeStagedPair("duel_49_50", 49, 50, "Card 49 Final", "Card 50 Final", 48, 2);

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCallCount += 1;
        if (duelCallCount === 1) return Promise.resolve(jsonRes(first));
        if (duelCallCount === 2) {
          return new Promise<Response>((resolve) => {
            resolveSecondDuel = resolve;
          });
        }
        return Promise.resolve(jsonRes(waveComplete));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurnResponse(false)));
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

    // Next (held) -> Back -> Next again BEFORE reply resolves
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();

    // Must reuse the single in-flight request instead of issuing a third /next-duel call!
    expect(duelCallCount).toBe(2);

    await act(async () => {
      resolveSecondDuel(jsonRes(last));
      await Promise.resolve();
    });
    await flushEffects();
    expect(container.textContent).toContain("Card 49 Final");
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Save the final pair -> 50 of 50 answered, with no stale stash left behind
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCallCount).toBe(2);
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("50 of 50 answered");

    // Next MUST request /next-duel and render wave_complete instead of replaying Card 49 Final
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCallCount).toBe(3);
    expect(container.querySelector('[data-testid="arena-wave-complete"]')).not.toBeNull();
    expect(container.textContent).not.toContain("Card 49 Final");
  });

  it("keeps saved progress (48/50) when /next-duel fails before registration and succeeds on retry", async () => {
    let duelCallCount = 0;
    const first = makeStagedPair("duel_47_48", 47, 48, "Card 47 Retry", "Card 48 Retry", 46, 4);
    const last = makeStagedPair("duel_49_50", 49, 50, "Card 49 After Retry", "Card 50 After Retry", 48, 2);

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCallCount += 1;
        if (duelCallCount === 1) return Promise.resolve(jsonRes(first));
        if (duelCallCount === 2) {
          return Promise.resolve({
            ok: false,
            status: 503,
            json: async () => ({ detail: "Try again" }),
            text: async () => JSON.stringify({ detail: "Try again" }),
          } as unknown as Response);
        }
        return Promise.resolve(jsonRes(last));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurnResponse(false)));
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
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Failed Next leaves progress at 48/50
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCallCount).toBe(2);
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Retry issues a fresh /next-duel request and lands on final pair
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(duelCallCount).toBe(3);
    expect(container.textContent).toContain("Card 49 After Retry");
  });

  it("discards a late /next-duel offer from account A after switching to account B", async () => {
    let duelCallCount = 0;
    let resolveAccountANext!: (res: Response) => void;
    const accAFirst = makeStagedPair("duel_a_1", 1, 2, "Account A Card 1", "Account A Card 2", 46, 4);
    const accALate = makeStagedPair("duel_a_2", 3, 4, "Account A Leaked", "Account A Leaked 2", 48, 2);
    const accBFirst = makeStagedPair("duel_b_1", 11, 12, "Account B Card 1", "Account B Card 2", 0, 50);
    const accBSecond = makeStagedPair("duel_b_2", 13, 14, "Account B Card 2", "Account B Card 3", 2, 48);

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCallCount += 1;
        if (duelCallCount === 1) return Promise.resolve(jsonRes(accAFirst));
        if (duelCallCount === 2) {
          return new Promise<Response>((resolve) => {
            resolveAccountANext = resolve;
          });
        }
        if (duelCallCount === 3) return Promise.resolve(jsonRes(accBFirst));
        return Promise.resolve(jsonRes(accBSecond));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurnResponse(false)));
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

    // Switch to account B while account A's Next is pending
    mockUserId = 202;
    mockEmail = "helper-b@example.com";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(container.textContent).toContain("Account B Card 1");

    // Late account A offer resolves — must NOT overwrite or stash into account B
    await act(async () => {
      resolveAccountANext(jsonRes(accALate));
      await Promise.resolve();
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
    expect(container.textContent).toContain("Account B Card 2");
    expect(container.textContent).not.toContain("Account A Leaked");
  });

  it("does not leak a stashed staged-wave offer when switching to free-play mode", async () => {
    let duelCallCount = 0;
    let resolveStagedNext!: (res: Response) => void;
    const requestedUrls: string[] = [];
    const first = makeStagedPair("duel_47_48", 47, 48, "Staged 47", "Staged 48", 46, 4);
    const stagedSecond = makeStagedPair("duel_49_50", 49, 50, "Staged Final", "Staged Final 2", 48, 2);
    const livePair = {
      duel_id: "live_duel_1",
      card_a: { ...pairOne.card_a, id: 901, title: "Live Practice A" },
      card_b: { ...pairOne.card_b, id: 902, title: "Live Practice B" },
      deck: {
        mode: "live_pool" as const,
        wave_label: null,
        batch_id: null,
        batch_label: "Open Practice · Live Markets",
        completed_cards: null,
        total_cards: null,
        remaining_cards: null,
        wave_complete: false,
      },
    };

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        requestedUrls.push(url);
        duelCallCount += 1;
        if (url.includes("free_play=true")) return Promise.resolve(jsonRes(livePair));
        if (duelCallCount === 1) return Promise.resolve(jsonRes(first));
        if (duelCallCount === 2) {
          return new Promise<Response>((resolve) => {
            resolveStagedNext = resolve;
          });
        }
        return Promise.resolve(jsonRes(waveComplete));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurnResponse(false)));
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
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      resolveStagedNext(jsonRes(stagedSecond));
      await Promise.resolve();
    });
    await flushEffects();
    // Staged final pair is now stashed; finish staged pair 1 -> stagedSecond -> waveComplete
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.textContent).toContain("Staged Final");
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-complete"]')).not.toBeNull();
    // Switch to free play -> must hit ?free_play=true and render live pair
    await act(async () => {
      (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(requestedUrls.some((u) => u.includes("free_play=true"))).toBe(true);
    expect(container.textContent).toContain("Live Practice A");
    expect(container.textContent).not.toContain("Staged Final");
  });

  it("advances staged progress when a lost /turn reply is retried and returns revised: true (46->48 and 48->50), without double-counting real revisions", async () => {
    let duelCallCount = 0;
    let turnCallCount = 0;
    const first = makeStagedPair("duel_47_48", 47, 48, "Card 47 Lost", "Card 48 Lost", 46, 4);
    const last = makeStagedPair("duel_49_50", 49, 50, "Card 49 Lost", "Card 50 Lost", 48, 2);

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelCallCount += 1;
        return Promise.resolve(jsonRes(duelCallCount === 1 ? first : duelCallCount === 2 ? last : waveComplete));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        turnCallCount += 1;
        // Simulate dropped first reply on both pairs; retry returns revised: true without deck.
        if (turnCallCount === 1 || turnCallCount === 4) {
          return Promise.reject(new Error("Network connection dropped."));
        }
        return Promise.resolve(jsonRes(makeTurnResponse(true)));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("46 of 50 answered");

    // Pair 1: first reply dropped -> retry gets revised: true -> MUST advance 46 -> 48
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("46 of 50 answered");
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Real Back + revision on already-displayed pair 1 MUST keep 48 (not 50)
    await act(async () => {
      (container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    await act(async () => {
      (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");

    // Advance to final pair 49/50: first reply dropped -> retry gets revised: true -> MUST advance 48 -> 50
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.textContent).toContain("Card 49 Lost");
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("48 of 50 answered");
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("50 of 50 answered");
  });

  it("drops unconfirmed pairable/unpaired counts after /turn when res.deck is absent (3 same-kind left)", async () => {
    const pair = makeStagedPair("duel_48_49", 48, 49, "Card 48", "Card 49", 47, 2);
    pair.deck.unpaired_cards = 1;
    pair.deck.offered_unanswered_cards = 1;

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pair));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurnResponse(false)));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    const beforeText = container.querySelector('[data-testid="arena-wave-progress"]')?.textContent ?? "";
    expect(beforeText).toContain("47 of 50 answered");
    expect(beforeText).toContain("2 pairable");

    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    const afterText = container.querySelector('[data-testid="arena-wave-progress"]')?.textContent ?? "";
    expect(afterText).toContain("49 of 50 answered");
    expect(afterText).not.toContain("pairable");
    expect(afterText).not.toContain("unpaired");
    expect(afterText).not.toContain("unanswered offer");
  });

  it("does not fabricate '4 pairable' when 3+3 cards remained before /turn and res.deck is absent", async () => {
    const pair = makeStagedPair("duel_45_46", 45, 46, "Card 45", "Card 46", 44, 6);

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(pair));
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve(jsonRes(makeTurnResponse(false)));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("44 of 50 answered · 6 pairable");

    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    const afterText = container.querySelector('[data-testid="arena-wave-progress"]')?.textContent ?? "";
    expect(afterText).toContain("46 of 50 answered");
    expect(afterText).not.toContain("pairable");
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

describe("TasteArenaPage never loses a pair it was dealt (#16313)", () => {
  let container: HTMLDivElement;
  let root: Root;
  /** The server's side: a key brings back its pair until that pair is answered. */
  let offers: Map<string, typeof pairOne>;
  let answered: Set<string>;
  let dealt: number;
  let keysSent: string[];
  /** A wave of 50 with two pairs left, or live pairs without end. */
  let staged: boolean;
  /** What happens to the next replies, after the server has already saved the offer. */
  let dropNextDuelReply: boolean;
  let held: Promise<void> | null;
  /** The server saves the answer, and only its reply waits. */
  let heldSaveReply: Promise<void> | null;
  /** The next request for a pair waits before the server sees it. */
  let heldRequest: Promise<void> | null;
  let failState: boolean;

  const waveDeck = {
    mode: "staged_wave" as const,
    wave_label: "Wave Test",
    batch_id: "wave_test_50",
    batch_label: "Wave Test · 50 cards",
    answered_cards: 46,
    completed_cards: 46,
    offered_unanswered_cards: 0,
    unpaired_cards: 0,
    total_cards: 50,
    remaining_cards: 4,
    all_answered: false,
    no_pairs_available: false,
    wave_complete: false,
  };

  const open = async () => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
  };
  const close = async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
  };
  const click = async (testId: string) => {
    await act(async () => {
      (container.querySelector(`[data-testid="${testId}"]`) as HTMLElement).click();
    });
    await flushEffects();
  };
  /** Holds back what `keep` is given. The returned call lets it through. */
  const holdBack = (keep: (until: Promise<void> | null) => void) => {
    let release!: () => void;
    keep(new Promise<void>((resolve) => {
      release = resolve;
    }));
    return async () => {
      keep(null);
      await act(async () => {
        release();
      });
      await flushEffects();
    };
  };
  const holdReplies = () => holdBack((until) => { held = until; });
  const stayInTest = (event: Event) => event.preventDefault();

  beforeEach(() => {
    mockSecret = "tok-labeler";
    mockEmail = "helper@example.com";
    mockUserId = 101;
    mockAccessLevel = "labeler";
    window.sessionStorage.clear();
    document.body.addEventListener("click", stayInTest);
    offers = new Map();
    answered = new Set();
    dealt = 0;
    keysSent = [];
    staged = false;
    dropNextDuelReply = false;
    held = null;
    heldSaveReply = null;
    heldRequest = null;
    failState = false;
    const deal = (offerId: string): Promise<Response> => {
      const kept = offers.get(offerId);
      if (!kept || answered.has(kept.duel_id)) {
        const pair = dealt === 0 ? pairOne : pairTwo;
        offers.set(offerId, {
          ...pair,
          duel_id: `${pair.duel_id}_${dealt}`,
          ...(staged ? { deck: waveDeck } : {}),
        });
        dealt += 1;
      }
      if (dropNextDuelReply) return Promise.reject(new Error("Connection dropped"));
      const reply = jsonRes(offers.get(offerId)) as unknown as Response;
      return held ? held.then(() => reply) : Promise.resolve(reply);
    };
    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        if (failState) return Promise.reject(new Error("Connection dropped"));
        return Promise.resolve(
          jsonRes({ user_id: mockUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        const key = new URL(url, "http://localhost").searchParams.get("client_request_id") ?? "";
        keysSent.push(key);
        const offerId = `${mockUserId}:${key}`;
        const onTheWay = heldRequest;
        heldRequest = null;
        return onTheWay ? onTheWay.then(() => deal(offerId)) : deal(offerId);
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        answered.add(JSON.parse(String(init?.body)).duel_id);
        const saved = jsonRes({
          actual_a: 60, actual_b: 40,
          options_a: [{ label: "Yes", pct: 60 }, { label: "No", pct: 40 }],
          options_b: [{ label: "Yes", pct: 40 }, { label: "No", pct: 60 }],
          reveal_line_a: "60% Yes", reveal_line_b: "40% Yes",
          accuracy_a_pts: 10, accuracy_b_pts: 10, earned_cents: 25, xp_gained: 30,
          stage_up: false, revised: false, clover_state: cloverState, wallet: walletState, quip: "Saved.",
        });
        return heldSaveReply ? heldSaveReply.then(() => saved) : Promise.resolve(saved);
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;
  });

  afterEach(async () => {
    await close();
    document.body.removeEventListener("click", stayInTest);
    jest.restoreAllMocks();
  });

  it("brings the same pair back when the first reply is lost and the page is opened again", async () => {
    dropNextDuelReply = true;
    await open();
    expect(container.textContent).not.toContain("Pair One Card A");
    await close();

    dropNextDuelReply = false;
    await open();
    expect(container.textContent).toContain("Pair One Card A");
    expect(keysSent[0]).toBeTruthy();
    expect(keysSent).toEqual([keysSent[0], keysSent[0]]);
    expect(dealt).toBe(1);
  });

  it("brings the same pair back when the pair arrives and the read beside it fails", async () => {
    failState = true;
    await open();
    await close();

    failState = false;
    await open();
    expect(container.textContent).toContain("Pair One Card A");
    expect(dealt).toBe(1);
  });

  it("brings the same pair back when the reply to Next is lost and the page is opened again", async () => {
    await open();
    await click("verdict-a_better");
    dropNextDuelReply = true;
    await click("next-duel-btn");
    await close();

    dropNextDuelReply = false;
    await open();
    expect(container.textContent).toContain("Pair Two Card A");
    expect(dealt).toBe(2);
  });

  it.each([
    ["after the page is gone", false],
    ["while the next page is still opening", true],
  ])("brings a wave's last pair back when Classic is tapped during Next and the reply lands %s", async (_when, landsFirst) => {
    staged = true;
    await open();
    await click("verdict-a_better");
    const release = holdReplies();
    await click("next-duel-btn");
    expect(dealt).toBe(2);
    await click("classic-inbox-link");
    if (landsFirst) await release();
    await close();
    if (!landsFirst) await release();

    await open();
    expect(container.textContent).toContain("Pair Two Card A");
    expect(keysSent[2]).toBe(keysSent[1]);
    expect(dealt).toBe(2);
    await click("verdict-a_better");
    expect([...answered]).toEqual(["duel_pair_1_0", "duel_pair_2_1"]);
    await click("next-duel-btn");
    expect(dealt).toBe(3);
  });

  it.each([
    ["is on screen", "shown"],
    ["is still loading", "loading"],
    ["never reached the page", "lost"],
    ["is on screen and the old page is still alive", "old page alive"],
  ])("keeps a wave's last pair that %s when an old page's save reply lands late", async (_what, state) => {
    staged = true;
    await open();
    const letSaveReplyThrough = holdBack((until) => { heldSaveReply = until; });
    await click("verdict-a_better");
    expect([...answered]).toEqual(["duel_pair_1_0"]);
    const oldRoot = root;
    if (state !== "old page alive") await close();

    dropNextDuelReply = state === "lost";
    const letPairThrough = state === "loading" ? holdReplies() : null;
    await open();
    expect(dealt).toBe(2);
    await letSaveReplyThrough();
    await close();
    await letPairThrough?.();
    await act(async () => {
      oldRoot.unmount();
    });

    dropNextDuelReply = false;
    await open();
    expect(container.textContent).toContain("Pair Two Card A");
    expect(dealt).toBe(2);
  });

  it("keeps every pair of a wave when an old page's request reaches the server late", async () => {
    staged = true;
    await open();
    await click("verdict-a_better");
    const letRequestThrough = holdBack((until) => { heldRequest = until; });
    await click("next-duel-btn");
    await close();

    await open();
    expect(container.textContent).toContain("Pair Two Card A");
    await click("verdict-a_better");
    await letRequestThrough();
    expect(dealt).toBe(3);
    await click("next-duel-btn");
    expect(dealt).toBe(3);
  });

  it("brings a wave's open pair back until it is answered", async () => {
    staged = true;
    await open();
    await close();
    await open();
    expect(container.textContent).toContain("Pair One Card A");
    expect(keysSent[1]).toBe(keysSent[0]);
    await click("verdict-a_better");
    await close();

    await open();
    expect(container.textContent).toContain("Pair Two Card A");
  });

  it("keeps a wave's last pair when Back is pressed on it and the page is left", async () => {
    staged = true;
    await open();
    await click("verdict-a_better");
    await click("next-duel-btn");
    expect(container.textContent).toContain("Pair Two Card A");
    await click("back-duel-btn");
    await click("verdict-b_better");
    expect([...answered]).toEqual(["duel_pair_1_0"]);
    await close();

    await open();
    expect(container.textContent).toContain("Pair Two Card A");
    expect(dealt).toBe(2);
  });

  it("brings a live pair back when its reply lands after the page is gone", async () => {
    await open();
    await click("verdict-a_better");
    const release = holdReplies();
    await click("next-duel-btn");
    await close();
    await release();

    await open();
    expect(container.textContent).toContain("Pair Two Card A");
    expect(dealt).toBe(2);
  });

  it("asks with a new key once a live pair has been on screen", async () => {
    await open();
    expect(container.textContent).toContain("Pair One Card A");
    await close();
    await open();
    expect(keysSent[1]).toBeTruthy();
    expect(keysSent[1]).not.toBe(keysSent[0]);
  });

  it("never sends one grader's key for another", async () => {
    dropNextDuelReply = true;
    await open();
    await close();

    dropNextDuelReply = false;
    mockUserId = 202;
    mockEmail = "second@example.com";
    await open();
    expect(keysSent[1]).not.toBe(keysSent[0]);
    await close();

    mockUserId = 101;
    mockEmail = "helper@example.com";
    await open();
    expect(keysSent[2]).toBe(keysSent[0]);
    expect(container.textContent).toContain("Pair One Card A");
  });

  it("retries only /state on Try again without re-dealing when /next-duel already succeeded", async () => {
    staged = true;
    failState = true;
    await open();
    expect(container.querySelector('[data-testid="arena-error-banner"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="initial-load-retry-btn"]')).not.toBeNull();
    expect(container.textContent).not.toContain("Pair One Card A");
    expect(dealt).toBe(1);
    const dealCallsBefore = keysSent.length;

    failState = false;
    await click("initial-load-retry-btn");
    expect(container.textContent).toContain("Pair One Card A");
    expect(container.querySelector('[data-testid="initial-load-retry-btn"]')).toBeNull();
    expect(keysSent).toHaveLength(dealCallsBefore);
    expect(dealt).toBe(1);
  });

  it("retries only /next-duel with the same key on Try again when /state succeeded", async () => {
    staged = true;
    dropNextDuelReply = true;
    await open();
    expect(container.querySelector('[data-testid="arena-error-banner"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="initial-load-retry-btn"]')).not.toBeNull();
    expect(dealt).toBe(1);
    const stateCallsBefore = (global.fetch as jest.Mock).mock.calls.filter(([u]) =>
      String(u).includes("/api/admin/taste-arena/state"),
    ).length;

    dropNextDuelReply = false;
    await click("initial-load-retry-btn");
    expect(container.textContent).toContain("Pair One Card A");
    expect(keysSent).toEqual([keysSent[0], keysSent[0]]);
    expect(dealt).toBe(1);
    const stateCallsAfter = (global.fetch as jest.Mock).mock.calls.filter(([u]) =>
      String(u).includes("/api/admin/taste-arena/state"),
    ).length;
    expect(stateCallsAfter).toBe(stateCallsBefore);
  });

  it("recovers the same pair on in-page Try again even when sessionStorage is blocked", async () => {
    staged = true;
    dropNextDuelReply = true;
    jest.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("Blocked", "SecurityError");
    });
    jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Blocked", "SecurityError");
    });

    await open();
    expect(container.querySelector('[data-testid="initial-load-retry-btn"]')).not.toBeNull();
    expect(dealt).toBe(1);

    dropNextDuelReply = false;
    await click("initial-load-retry-btn");
    expect(container.textContent).toContain("Pair One Card A");
    expect(keysSent[0]).toBeTruthy();
    expect(keysSent).toEqual([keysSent[0], keysSent[0]]);
    expect(dealt).toBe(1);
  });

  it("resolves /state before dealing when userId is null and keeps the active duel when userId hydrates", async () => {
    staged = true;
    mockUserId = null;
    const callOrder: string[] = [];
    const baseFetch = global.fetch as jest.Mock;
    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        callOrder.push("state");
        return Promise.resolve(
          jsonRes({ user_id: 101, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        callOrder.push("next-duel");
      }
      return baseFetch(input, init);
    }) as unknown as typeof fetch;

    await open();
    expect(callOrder).toEqual(["state", "next-duel"]);
    expect(container.textContent).toContain("Pair One Card A");
    expect(dealt).toBe(1);
    const stored = JSON.parse(window.sessionStorage.getItem("taste_arena_pending_deal_keys") || "{}");
    expect(stored["101:wave"]).toBe(keysSent[0]);
    expect(stored["unknown:wave"]).toBeUndefined();

    // Hydrating useAdminAuth().userId to the same 101 must NOT reset or re-deal.
    mockUserId = 101;
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(container.textContent).toContain("Pair One Card A");
    expect(keysSent).toHaveLength(1);
    expect(dealt).toBe(1);
  });

  it("reuses the resolved /state snapshot and key when userId hydrates after a failed /next-duel", async () => {
    staged = true;
    mockUserId = null;
    dropNextDuelReply = true;
    let stateCalls = 0;
    const baseFetch = global.fetch as jest.Mock;
    let serverUserId: number | null = 101;
    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        stateCalls += 1;
        return Promise.resolve(
          jsonRes({ user_id: serverUserId, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        const savedMockUid = mockUserId;
        mockUserId = serverUserId;
        try {
          return baseFetch(input, init);
        } finally {
          mockUserId = savedMockUid;
        }
      }
      return baseFetch(input, init);
    }) as unknown as typeof fetch;

    await open();
    expect(stateCalls).toBe(1);
    expect(dealt).toBe(1);
    expect(container.querySelector('[data-testid="initial-load-retry-btn"]')).not.toBeNull();

    // Hydrate userId to 101 while the partial /state + key are held.
    mockUserId = 101;
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(stateCalls).toBe(1);
    expect(keysSent).toHaveLength(1);

    // Retry reuses /state and sends the exact same client_request_id.
    dropNextDuelReply = false;
    await click("initial-load-retry-btn");
    expect(stateCalls).toBe(1);
    expect(keysSent).toEqual([keysSent[0], keysSent[0]]);
    expect(dealt).toBe(1);
    expect(container.textContent).toContain("Pair One Card A");
  });
});
