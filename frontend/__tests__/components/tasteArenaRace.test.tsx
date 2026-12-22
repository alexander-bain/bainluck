/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockSecret = "tok-labeler";
let mockEmail = "helper@example.com";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: mockSecret,
    mode: "account",
    email: mockEmail,
    displayName: "Maya",
    accessLevel: "labeler",
    clearSecret: jest.fn(),
  }),
}));

import TasteArenaPage from "@/app/grade/arena/page";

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
  mood: "curious",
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
    mockEmail = "other-helper@example.com";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    expect(duelCalls).toBe(3);
    expect(container.textContent).toContain("Pair One Card A");
    expect(container.querySelector('[data-testid="back-duel-btn"]')).toBeNull();
  });
});
