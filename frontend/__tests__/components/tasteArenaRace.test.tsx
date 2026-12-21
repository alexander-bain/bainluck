/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: "tok-labeler",
    mode: "account",
    email: "helper@example.com",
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

    // While /next-duel is pending, guess chips and tag chips are disabled!
    expect((container.querySelector('[data-testid="guess-a-70"]') as HTMLButtonElement).disabled).toBe(true);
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
});
