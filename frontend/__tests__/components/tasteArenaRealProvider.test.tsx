/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockAuthUid = "firebase-uid-1";
let mockAuthEmail: string | null = null;
let mockIdToken = "token-user-1";

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: { uid: mockAuthUid, email: mockAuthEmail },
  }),
}));

jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "bainluck_backend_auth",
  getIdTokenAfterAuthReady: async () => mockIdToken,
  getIdToken: async () => mockIdToken,
}));

// Mount the REAL AdminAuthProvider (no mock!) inside TasteArenaPage.
import TasteArenaPage from "@/app/grade/arena/page";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushEffects() {
  for (let i = 0; i < 10; i++) {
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

const cloverState = {
  xp: 20,
  stage: 1,
  stage_name: "Sprout Scout",
  min_xp: 0,
  next_stage_xp: 120,
  streak: 1,
  duels_today: 0,
  duels_total: 0,
  mood: "curious",
  last_quip: "Two cards.",
};

const walletState = {
  rate_cents: 25,
  earned_today_cents: 0,
  unpaid_balance_cents: 0,
  lifetime_paid_cents: 0,
  recent_payouts: [],
};

const pairOne = {
  duel_id: "duel_real_1",
  card_a: { id: 1, title: "Real Pair One A", category: "Sports", date_line: "Open", kind: "binary", options: [{ label: "Yes" }, { label: "No" }] },
  card_b: { id: 2, title: "Real Pair One B", category: "Tech", date_line: "Open", kind: "binary", options: [{ label: "Yes" }, { label: "No" }] },
};

const pairTwo = {
  duel_id: "duel_real_2",
  card_a: { id: 3, title: "Real Pair Two A", category: "Weather", date_line: "Open", kind: "binary", options: [{ label: "Yes" }, { label: "No" }] },
  card_b: { id: 4, title: "Real Pair Two B", category: "Politics", date_line: "Open", kind: "binary", options: [{ label: "Yes" }, { label: "No" }] },
};

describe("TasteArenaPage with REAL AdminAuthProvider", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockAuthUid = "firebase-uid-1";
    mockAuthEmail = null;
    mockIdToken = "token-user-1";
    window.localStorage.clear();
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

  it("propagates userId through the real AdminAuthProvider and resets state when switching accounts with missing display emails", async () => {
    const serverUserByToken: Record<string, number> = {
      "token-user-1": 501,
      "token-user-2": 502,
    };
    const stateLoads: number[] = [];
    const postedTurns: Array<{ duel_id: string; guess_a: unknown; issue_tags: string[] }> = [];

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const headers = new Headers(init?.headers);
      const authHeader = headers.get("Authorization") || "";
      const tok = authHeader.replace(/^Bearer\s+/i, "");
      const uid = serverUserByToken[tok] ?? 501;

      if (url.includes("/api/admin/access-levels/me")) {
        return Promise.resolve(
          jsonRes({
            authorized: true,
            user_id: uid,
            email: null,
            display_name: null,
            access_level: "labeler",
          }),
        );
      }
      if (url.includes("/api/admin/taste-arena/state")) {
        stateLoads.push(uid);
        return Promise.resolve(
          jsonRes({ user_id: uid, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(uid === 501 ? pairOne : pairTwo));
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

    expect(container.textContent).toContain("Real Pair One A");
    await act(async () => {
      (container.querySelector('[data-testid="guess-a-90"]') as HTMLButtonElement).click();
      (container.querySelector('[data-testid="tag-too_niche"]') as HTMLButtonElement).click();
    });

    // Switch signed-in UID + backend user_id while display emails remain absent!
    mockAuthUid = "firebase-uid-2";
    mockIdToken = "token-user-2";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();

    expect(stateLoads).toEqual([501, 502]);
    expect(container.textContent).toContain("Real Pair Two A");

    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flushEffects();
    expect(postedTurns[0].duel_id).toBe("duel_real_2");
    expect(postedTurns[0].guess_a).toBeNull();
    expect(postedTurns[0].issue_tags).toEqual([]);
  });

  it("hides the previous grader's pair while verifying a new Firebase UID", async () => {
    let holdSecondVerify = false;
    let resolveSecondVerify!: (res: Response) => void;

    global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const headers = new Headers(init?.headers);
      const tok = (headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
      const uid = tok === "token-user-2" ? 602 : 601;

      if (url.includes("/api/admin/access-levels/me")) {
        if (uid === 602 && holdSecondVerify) {
          return new Promise<Response>((resolve) => {
            resolveSecondVerify = resolve;
          });
        }
        return Promise.resolve(
          jsonRes({
            authorized: true,
            user_id: uid,
            email: null,
            display_name: null,
            access_level: "labeler",
          }),
        );
      }
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve(
          jsonRes({ user_id: uid, clover: cloverState, wallet: walletState, is_owner: false, has_previous_duel: false }),
        );
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve(jsonRes(uid === 601 ? pairOne : pairTwo));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(container.textContent).toContain("Real Pair One A");

    // Switch UID while holding verification response -> previous pair MUST NOT stay mounted!
    holdSecondVerify = true;
    mockAuthUid = "firebase-uid-2";
    mockIdToken = "token-user-2";
    await act(async () => {
      root.render(React.createElement(TasteArenaPage));
    });
    await flushEffects();
    expect(container.textContent).not.toContain("Real Pair One A");
    expect(container.querySelector('[data-testid="verdict-a_better"]')).toBeNull();
    expect(container.textContent).toContain("Loading admin...");

    // Release verification -> pair two mounts cleanly.
    await act(async () => {
      resolveSecondVerify(
        jsonRes({
          authorized: true,
          user_id: 602,
          email: null,
          display_name: null,
          access_level: "labeler",
        }),
      );
    });
    await flushEffects();
    expect(container.textContent).toContain("Real Pair Two A");
  });
});
