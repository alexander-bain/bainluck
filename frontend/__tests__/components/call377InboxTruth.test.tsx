/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

let mockSearchString = "";
let mockPathname = "/grade";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(mockSearchString),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockAuthState: {
  secret: string;
  mode: "secret" | "account";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "tok-admin",
  mode: "account",
  email: "devon@example.com",
  displayName: "Devon",
  accessLevel: "admin",
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

jest.mock("@/components/collections/KitContainerPageView", () => ({
  __esModule: true,
  KitContainerPageView: ({ page }: { page: { title: string } }) =>
    React.createElement("div", { "data-testid": "mock-kit-page" }, page.title),
  default: ({ page }: { page: { title: string } }) =>
    React.createElement("div", { "data-testid": "mock-kit-page" }, page.title),
}));

jest.mock("@/components/DiscoverCard", () => ({
  __esModule: true,
  default: () => React.createElement("div", { "data-testid": "mock-discover-card" }, "Card"),
}));

import GradePage from "@/app/grade/page";
import UnifiedLabelPage from "@/app/grade/label/page";
import PairPage from "@/app/grade/pair/page";
import ContainersV2Page from "@/app/grade/containers-v2/page";
import GameNuggetsGradePage from "@/app/grade/game-nuggets/page";

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 377 (#14562) — inbox readiness, active grader identity, and empty/set/step rules", () => {
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-12-15T20:00:00Z"));
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: jest.fn().mockImplementation((query: string) => ({
        matches: true,
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      })),
    });
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
    mockPathname = "/grade";
    mockSearchString = "";
    window.history.replaceState(null, "", "/grade");
    mockAuthState = {
      secret: "tok-admin",
      mode: "account",
      email: "devon@example.com",
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
  });

  const jsonRes = (body: unknown, ok = true, status = 200) =>
    ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

  test("Item 1: finished sets read tally.today and move to Finished; not-ready or empty sets show no row", async () => {

    // Part A: Today's Morning & Groupings finished via `today`, Pair completed, Scout not ready -> under Finished, nothing Waiting.
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({ grader: "Devon", batches: [] });
      }
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return jsonRes({
          switch_on: true,
          slate_id: "2026-12-15",
          surface: "morning_opening",
          captured_at: "2026-12-15T15:15:00Z",
          ranker_version: "v1",
          items: Array.from({ length: 10 }, (_, i) => ({
            position: i + 1,
            item_key: `m-${i + 1}`,
            title: `Card ${i + 1}`,
            probability: 0.55,
            card: { type: "event", data: {} },
          })),
        });
      }
      if (url.includes("/api/admin/ranking/grades?")) {
        return jsonRes({ tally: [{ grader: "Devon", kid: false, today: 10 }] });
      }
      if (url.includes("/api/admin/ranking/pair-picks")) {
        return jsonRes({
          slate_id: "2026-12-15",
          current_grader: "user:101",
          picks: [{ pair: "p1", grader: "user:101" }],
        });
      }
      if (url.includes("/api/admin/ranking/pair")) {
        return jsonRes({
          slate_id: "2026-12-15",
          pair: "p1",
          captured_at: "2026-12-15T15:15:00Z",
          already_picked: true,
          left: [{ card: {} }],
          right: [{ card: {} }],
        });
      }
      if (url.includes("/api/admin/ranking/grouping-deck")) {
        return jsonRes({
          slate_id: "2026-12-15",
          items: Array.from({ length: 32 }, (_, i) => ({ item_key: `g-${i + 1}` })),
        });
      }
      if (url.includes("/api/admin/ranking/grouping-grades?")) {
        return jsonRes({ tally: [{ grader: "Devon", kid: false, today: 32 }] });
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({ status: "not_built_yet", pages: [] });
      }
      if (url.includes("/api/admin/ranking/game-nuggets/deck")) {
        return jsonRes({ slate_id: "s1", games: [{ event_id: 1, nugget_count: 0, graded_count: 0 }] });
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return jsonRes({ status: "not_ready", items: [] });
      }
      if (url.includes("/api/admin/ranking/screens")) {
        return jsonRes({ week: "2026-w50", screens: [] });
      }
      if (url.includes("/api/admin/ranking/size-pairs")) {
        return jsonRes({ slate_id: "size-pairs-v1", total_pairs: 0, graded_ids: [], pairs: [] });
      }
      if (url.includes("surface=grade_containers_deck")) {
        return jsonRes(Array.from({ length: 20 }, (_, i) => ({ market_name: `c-${i}`, label_metadata: { deck_id: "containers-blind-20-2026-11-23" } })));
      }
      if (url.includes("surface=grade_forms_deck")) {
        return jsonRes([{ created_at: "2026-12-15T15:00:00Z", label_metadata: { ui_version: 2, timestamp: "2026-12-15T15:00:00Z", deck_id: "forms-blind-deck-2026-11-27", piles: [{ item_ids: Array.from({ length: 11 }, (_, i) => `f-${i}`) }] } }]);
      }
      if (url.includes("surface=grade_sets_v2_deck")) {
        return jsonRes(Array.from({ length: 40 }, (_, i) => ({ market_name: `s-${i}`, label_metadata: { deck_id: "discover-blind-40-v2-2026-11-23" } })));
      }
      if (url.includes("/api/admin/ranking-judgments")) {
        return jsonRes([]);
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const waiting = container.querySelector('[data-testid="label-inbox-waiting"]');
    const finished = container.querySelector('[data-testid="label-inbox-finished"]');
    expect(waiting?.textContent).toContain("Nothing waiting right now.");
    expect(waiting?.querySelector('[data-testid="label-inbox-other-morning"]')).toBeNull();
    expect(waiting?.querySelector('[data-testid="label-inbox-other-groupings"]')).toBeNull();
    expect(finished?.querySelector('[data-testid="label-inbox-other-morning"]')?.textContent).toContain("Done");
    // /grade/groupings (Call 408) and retired frozen decks (Call 411) render NO row anywhere.
    expect(finished?.querySelector('[data-testid="label-inbox-other-groupings"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-other-containers"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-other-forms"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-other-screens"]')).toBeNull();
    expect(finished?.querySelector('[data-testid="label-inbox-other-pair"]')?.textContent).toContain("Done");
    // Not-ready or empty sets render NO row anywhere.
    expect(container.querySelector('[data-testid="label-inbox-other-containers-v2"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-other-game-nuggets"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-other-scout"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-other-screens"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-other-size-pairs"]')).toBeNull();

    // Part B: yesterday's Morning slate & 409 paused Pair show NO row and NO error banner.
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) return jsonRes({ grader: "Devon", batches: [] });
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return jsonRes({
          switch_on: true,
          slate_id: "2026-12-14",
          surface: "morning_opening",
          captured_at: "2026-12-14T15:15:00Z",
          items: [{ position: 1, item_key: "old-1", title: "Old", probability: 0.5, card: { type: "event", data: {} } }],
        });
      }
      if (url.includes("/api/admin/ranking/pair")) {
        return jsonRes({ detail: "Morning pair paused" }, false, 409);
      }
      if (url.includes("/api/admin/ranking-judgments")) return jsonRes([]);
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const cPrev = document.createElement("div");
    document.body.appendChild(cPrev);
    const rPrev = createRoot(cPrev);
    await act(async () => {
      rPrev.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(cPrev.querySelector('[data-testid="label-inbox-other-morning"]')).toBeNull();
    expect(cPrev.querySelector('[data-testid="label-inbox-other-pair"]')).toBeNull();
    expect(cPrev.querySelector('[data-testid="label-inbox-probe-error"]')).toBeNull();

    await act(async () => {
      root.unmount();
      rPrev.unmount();
    });
    container.remove();
    cPrev.remove();
  });

  test("Item 2: Maya finishing Containers v2 and Game nuggets keeps Devon's inbox rows Waiting and screens at 0 done", async () => {

    const kitPages = Array.from({ length: 5 }, (_, i) => ({
      slug: `kit-${i + 1}`,
      title: `Kit Page ${i + 1}`,
      kicker: "Kicker",
      variants: [],
    }));
    const mayaKitRows = kitPages.map((p) => ({
      market_name: p.slug,
      reviewer: "Maya",
      label: "Keep",
      label_metadata: { deck_id: "kit-v2-1", slug: p.slug, grade: "Keep", timestamp: "2026-12-15T16:00:00Z" },
    }));

    const seenNuggetHeaders: Array<string | null> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const hdrs = new Headers(init?.headers);
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          batches: [],
          inbox_order: ["containers-v2", "game-nuggets"].map((id, i) => ({
            id, place: i + 1, start_here: false, record_only: true,
          })),
        });
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({ status: "ready", deck_id: "kit-v2-1", pages: kitPages });
      }
      if (url.includes("surface=grade_containers_v2")) {
        return jsonRes(mayaKitRows);
      }
      if (url.includes("/api/admin/ranking/game-nuggets/deck")) {
        const gHeader = hdrs.get("X-Grader-Name");
        seenNuggetHeaders.push(gHeader);
        const doneCount = gHeader === "Devon" ? 0 : 6;
        return jsonRes({
          slate_id: "nug-1",
          surface: "game_nuggets",
          games_count: 1,
          games: [
            {
              event_id: 101,
              home_team: "Owls",
              away_team: "Stags",
              sport: "nba",
              status: "scheduled",
              commence_time: null,
              nugget_count: 6,
              graded_count: doneCount,
            },
          ],
          summary: { graded_count: doneCount, yes_count: doneCount, no_count: 0, repeat_rate: null, target_rate: 0.75, meets_target: false },
        });
      }
      if (url.includes("/api/admin/ranking/game-nuggets/games/101")) {
        return jsonRes({
          slate_id: "nug-1",
          game: {
            event_id: 101,
            home_team: "Owls",
            away_team: "Stags",
            sport: "nba",
            status: "scheduled",
            commence_time: null,
            nugget_count: 6,
            graded_count: 0,
            first_eight_kinds: 1,
            everything_map: [],
            nuggets: [{ id: "n1", position: 1, kind: "game_flow", kind_label: "Game flow", subject: { name: "Owls vs Stags" }, claim: "Spread moved", probability: 0.52, percent: 52, change_points: null, change_since: null, pregame_percent: null, form: "duel_bar", rank_reason: "Line" }],
          },
          summary: { graded_count: 0, yes_count: 0, no_count: 0, repeat_rate: null, target_rate: 0.75, meets_target: false },
        });
      }
      if (url.includes("/api/admin/ranking-judgments")) return jsonRes([]);
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const inboxEl = document.createElement("div");
    document.body.appendChild(inboxEl);
    const inboxRoot = createRoot(inboxEl);
    await act(async () => {
      inboxRoot.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const waiting = inboxEl.querySelector('[data-testid="label-inbox-waiting"]');
    const recordOnly = inboxEl.querySelector('[data-testid="label-inbox-record-only"]');
    expect(waiting?.querySelector('[data-testid="label-inbox-other-containers-v2"]')).toBeNull();
    expect(waiting?.querySelector('[data-testid="label-inbox-other-game-nuggets"]')).toBeNull();
    expect(recordOnly?.querySelector('[data-testid="label-inbox-other-containers-v2"]')?.textContent).toContain("Open");
    expect(recordOnly?.querySelector('[data-testid="label-inbox-other-game-nuggets"]')?.textContent).toContain("Open");
    expect(seenNuggetHeaders).toContain("Devon");

    // Screen behind Containers v2 sees 0/5 for Devon.
    const kv2El = document.createElement("div");
    document.body.appendChild(kv2El);
    const kv2Root = createRoot(kv2El);
    await act(async () => {
      kv2Root.render(React.createElement(ContainersV2Page));
    });
    await flushEffects();
    expect(kv2El.textContent).toContain("Grader: Devon");
    expect(kv2El.textContent).toContain("0/5");
    expect(kv2El.textContent).not.toContain("5/5");

    // Screen behind Game nuggets auto-resolves signed-in Devon and sends X-Grader-Name=Devon.
    seenNuggetHeaders.length = 0;
    const gnEl = document.createElement("div");
    document.body.appendChild(gnEl);
    const gnRoot = createRoot(gnEl);
    await act(async () => {
      gnRoot.render(React.createElement(GameNuggetsGradePage));
    });
    await flushEffects();
    expect(seenNuggetHeaders).toContain("Devon");
    expect(gnEl.textContent).not.toContain("6 graded");

    await act(async () => {
      inboxRoot.unmount();
      kv2Root.unmount();
      gnRoot.unmount();
    });
    inboxEl.remove();
    kv2El.remove();
    gnEl.remove();
  });

  test("Item 3: empty set never shows under Waiting or opens Finished 0 of 0; ?set= opens that set with no Step 3; /grade/pair save lands on Step 2", async () => {

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "Devon",
          batches: [
            {
              batch_id: "empty-set",
              surface: "label_claim",
              question_kind: "claim_truth",
              title: "Empty Scheduled Set",
              short_label: "0 items",
              intro: "Intro.",
              example_count: 0,
              total_items: 0,
              completed_count: 0,
            },
            {
              batch_id: "playable-set",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              title: "Active Daily Cards",
              short_label: "Judge cards",
              intro: "Judge.",
              example_count: 0,
              total_items: 12,
              completed_count: 2,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking-judgments")) return jsonRes([]);
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const inboxEl = document.createElement("div");
    document.body.appendChild(inboxEl);
    const inboxRoot = createRoot(inboxEl);
    await act(async () => {
      inboxRoot.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(inboxEl.querySelector('[data-testid="label-inbox-waiting"]')?.textContent).not.toContain("Empty Scheduled Set");
    expect(inboxEl.querySelector('[data-testid="label-inbox-finished"]')?.textContent ?? "").not.toContain("Empty Scheduled Set");
    expect(inboxEl.querySelector('[data-testid="label-inbox-waiting"]')?.textContent).toContain("Active Daily Cards");
    expect(inboxEl.querySelector('[data-testid="label-inbox-waiting"]')?.textContent).toContain("10 left");

    // Bare ?set=round-1 opens that set without "Step 3 of 3".
    const deckRequests: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      deckRequests.push(url);
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return jsonRes({
          switch_on: true,
          slate_id: "2026-12-15",
          surface: "discover",
          captured_at: "2026-12-14T15:15:00Z",
          ranker_version: "v1",
          mode: "spread",
          items: [
            {
              position: 1,
              item_key: "set-1",
              title: "Extra Set Card",
              probability: 0.55,
              card: { type: "event", data: {} },
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/grades?")) {
        return jsonRes({ tally: [] });
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    mockSearchString = "set=round-1";
    window.history.replaceState(null, "", "/grade?set=round-1");
    const setEl = document.createElement("div");
    document.body.appendChild(setEl);
    const setRoot = createRoot(setEl);
    await act(async () => {
      setRoot.render(React.createElement(GradePage));
    });
    await flushEffects();

    expect(deckRequests.some((u) => u.includes("/api/admin/ranking/grade-deck?slate=latest&set=round-1"))).toBe(true);
    expect(setEl.textContent).toContain("Who's grading?");
    expect(setEl.textContent).not.toContain("Step 3 of 3");
    expect(setEl.textContent).not.toContain("Step 2 of 3");
    expect(setEl.textContent).not.toContain("Start at Step 1");

    // Side-by-side save points to Step 2 with &step=2, and landing there shows "Step 2 of 3: the deck".
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/pair-picks")) {
        return jsonRes({ status: "ok", choice: "left", already_picked: false });
      }
      if (url.includes("/api/admin/ranking/pair")) {
        return jsonRes({
          slate_id: "2026-12-15",
          pair: "p3",
          captured_at: "2026-12-15T15:15:00Z",
          left: [{ card: {} }],
          right: [{ card: {} }],
        });
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    mockPathname = "/grade/pair";
    mockSearchString = "";
    window.history.replaceState(null, "", "/grade/pair");
    window.localStorage.setItem("bainluck_grader_name", "Devon");
    const pairEl = document.createElement("div");
    document.body.appendChild(pairEl);
    const pairRoot = createRoot(pairEl);
    await act(async () => {
      pairRoot.render(React.createElement(PairPage));
    });
    await flushEffects();

    expect(pairEl.textContent).toContain("Step 1 of 3: pick");
    const yesRadio = pairEl.querySelector('input[type="radio"]') as HTMLInputElement;
    await act(async () => {
      yesRadio.click();
    });
    const leftBtn = Array.from(pairEl.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Left is better"),
    ) as HTMLButtonElement;
    await act(async () => {
      leftBtn.click();
    });
    await flushEffects();

    const step2Link = Array.from(pairEl.querySelectorAll("a")).find((a) =>
      a.textContent?.includes("Continue to Step 2 of 3: the deck"),
    );
    expect(step2Link?.getAttribute("href")).toBe("/grade?slate=2026-12-15&set=p3&step=2");

    // Opening that link shows Step 2 of 3 (never Step 3 of 3).
    mockPathname = "/grade";
    mockSearchString = "slate=2026-12-15&set=p3&step=2";
    window.history.replaceState(null, "", "/grade?slate=2026-12-15&set=p3&step=2");
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return jsonRes({
          switch_on: true,
          slate_id: "2026-12-15",
          surface: "discover",
          captured_at: "2026-12-15T15:15:00Z",
          ranker_version: "v1",
          mode: "spread",
          items: [{ position: 1, item_key: "p3-1", title: "Step 2 Card", probability: 0.5, card: { type: "event", data: {} } }],
        });
      }
      if (url.includes("/api/admin/ranking/grades?")) return jsonRes({ tally: [] });
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const step2El = document.createElement("div");
    document.body.appendChild(step2El);
    const step2Root = createRoot(step2El);
    await act(async () => {
      step2Root.render(React.createElement(GradePage));
    });
    await flushEffects();

    expect(step2El.textContent).toContain("Step 2 of 3: the deck");
    expect(step2El.textContent).not.toContain("Step 3 of 3");

    await act(async () => {
      inboxRoot.unmount();
      setRoot.unmount();
      pairRoot.unmount();
      step2Root.unmount();
    });
    inboxEl.remove();
    setEl.remove();
    pairEl.remove();
    step2El.remove();
  });

  test("Collections v2 inbox count matches the page for no-email and email non-owner accounts", async () => {
    const pages = Array.from({ length: 5 }, (_, i) => ({
      kit_page_version: 1,
      state: "preview",
      slug: `sparrow-${i + 1}`,
      family_fingerprint: `sffp-${i + 1}`,
      page_fingerprint: `spfp-${i + 1}`,
      title: `Sparrow Page ${i + 1}`,
      subtitle: "Season standouts",
      kicker: "AWARDS",
      variants: ["hero"],
      sections: [],
    }));
    const savedRows = [
      // Saved under someone whose string happens to match displayName ("Devon"), and under Maya's email.
      {
        market_name: "sparrow-1",
        reviewer: "Devon",
        label: "Keep",
        label_metadata: { deck_id: "kit-v2-inbox", slug: "sparrow-1", grade: "Keep", timestamp: "2026-06-15T05:00:00Z" },
      },
      {
        market_name: "sparrow-2",
        reviewer: "maya@example.com",
        label: "Fix",
        label_metadata: { deck_id: "kit-v2-inbox", slug: "sparrow-2", grade: "Fix", timestamp: "2026-06-15T05:01:00Z" },
      },
      {
        market_name: "sparrow-3",
        reviewer: "devon@example.com",
        label: "Keep",
        label_metadata: { deck_id: "kit-v2-inbox", slug: "sparrow-3", grade: "Keep", timestamp: "2026-06-15T05:02:00Z" },
      },
      {
        market_name: "sparrow-4",
        reviewer: "devon@example.com",
        label: "Drop",
        label_metadata: { deck_id: "kit-v2-inbox", slug: "sparrow-4", grade: "Drop", timestamp: "2026-06-15T05:03:00Z" },
      },
    ];

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({ grader: "Devon", batches: [] });
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({ status: "ready", deck_id: "kit-v2-inbox", coverage_partial: false, pages });
      }
      if (url.includes("surface=grade_containers_v2")) {
        return jsonRes({ judgments: savedRows, count: savedRows.length });
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    // Case 1: non-owner signed-in account with email=null -> 0/5 on page and 5 left on inbox (not matched to "Devon" or others).
    mockAuthState = {
      secret: "tok-no-email",
      mode: "account",
      email: null,
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
    const noEmailInboxEl = document.createElement("div");
    const noEmailPageEl = document.createElement("div");
    document.body.append(noEmailInboxEl, noEmailPageEl);
    const noEmailInboxRoot = createRoot(noEmailInboxEl);
    const noEmailPageRoot = createRoot(noEmailPageEl);
    await act(async () => {
      noEmailInboxRoot.render(React.createElement(UnifiedLabelPage));
      noEmailPageRoot.render(React.createElement(ContainersV2Page));
    });
    await flushEffects();

    const noEmailRow = noEmailInboxEl.querySelector('[data-testid="label-inbox-other-containers-v2"]');
    expect(noEmailRow?.textContent).toContain("5 left");
    expect(noEmailPageEl.textContent).toContain("0/5");

    // Case 2: non-owner signed-in account with email="devon@example.com" -> 2/5 on page and 3 left on inbox.
    mockAuthState = {
      secret: "tok-devon",
      mode: "account",
      email: "devon@example.com",
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
    const devonInboxEl = document.createElement("div");
    const devonPageEl = document.createElement("div");
    document.body.append(devonInboxEl, devonPageEl);
    const devonInboxRoot = createRoot(devonInboxEl);
    const devonPageRoot = createRoot(devonPageEl);
    await act(async () => {
      devonInboxRoot.render(React.createElement(UnifiedLabelPage));
      devonPageRoot.render(React.createElement(ContainersV2Page));
    });
    await flushEffects();

    const devonRow = devonInboxEl.querySelector('[data-testid="label-inbox-other-containers-v2"]');
    expect(devonRow?.textContent).toContain("3 left");
    expect(devonPageEl.textContent).toContain("2/5");

    await act(async () => {
      noEmailInboxRoot.unmount();
      noEmailPageRoot.unmount();
      devonInboxRoot.unmount();
      devonPageRoot.unmount();
    });
    noEmailInboxEl.remove();
    noEmailPageEl.remove();
    devonInboxEl.remove();
    devonPageEl.remove();
  });

  it("Call 528: signed-in account mode keeps pair waiting when response lacks both current_grader and already_picked", async () => {
    localStorage.setItem("bainluck_grader_name", "Devon");
    mockAuthState.mode = "account";
    mockAuthState.email = "owner@example.com";
    mockAuthState.accessLevel = "owner";
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({ grader: "owner@example.com", batches: [] });
      }
      if (url.includes("/api/admin/ranking/pair-picks")) {
        return jsonRes({ slate_id: "2026-12-15", picks: [{ pair: "p1", grader: "Devon" }] });
      }
      if (url.includes("/api/admin/ranking/pair")) {
        return jsonRes({
          slate_id: "2026-12-15",
          pair: "p1",
          captured_at: "2026-12-15T15:15:00Z",
          left: [{ card: {} }],
          right: [{ card: {} }],
        });
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const pairRow = container.querySelector('[data-testid="label-inbox-waiting"] [data-testid="label-inbox-other-pair"]');
    expect(pairRow).not.toBeNull();
    expect(pairRow?.textContent).toContain("1 left");

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });
});
