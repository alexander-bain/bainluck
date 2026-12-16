/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import { TextEncoder as NodeTextEncoder } from "node:util";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/scout",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const MOCK_AUTH = {
  secret: "tok-admin",
  mode: "account" as const,
  email: "devon@example.com",
  displayName: "Devon",
  accessLevel: "admin" as const,
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => MOCK_AUTH,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

jest.mock("@/data/fun_scout_blind_40_deck_v2_2026_11_23.json", () => ({
  deck_id: "sets-test",
  created_at: "synthetic",
  seed: 42,
  card_count: 3,
  grade_options: ["Keep", "Fix", "Drop"],
  blind: true,
  sealed_checksum_sha256: "abc",
  cards: [
    { card_id: "sv-1", title: "Redwood Playoff Set", kicker: "NBA", category: "Sports", summary: "One.", look: "rows", grade_options: ["Keep", "Fix", "Drop"], members: [] },
    { card_id: "sv-bad", title: "(N/A)", kicker: "NBA", category: "Sports", summary: "Missing.", look: "rows", grade_options: ["Keep", "Fix", "Drop"], members: [] },
    { card_id: "sv-2", title: "Harbor Finals Set", kicker: "NBA", category: "Sports", summary: "Two.", look: "rows", grade_options: ["Keep", "Fix", "Drop"], members: [] },
  ],
}));

import { isPlaceholderCardText } from "@/lib/ranking/noWordsRule";
import { isBlankOrPlaceholderSearchText } from "@/lib/searchEval";
import UnifiedLabelPage from "@/app/grade/label/page";
import GameNuggetsDeckView from "@/components/admin/GameNuggetsDeckView";
import GameNuggetsGradePage from "@/app/grade/game-nuggets/page";
import ScoutPage from "@/app/grade/scout/page";
import SizePairsPage from "@/app/grade/size-pairs/page";
import GradeSetsV2DeckPage from "@/app/grade/sets-v2/page";
import GradeContainersV2Page from "@/app/grade/containers-v2/page";

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 377 item 5 + Call 379 v2 (#14562) — shared no-words rule across 49 cases and every website set", () => {
  const casesPath = path.resolve(__dirname, "../../../shared/text/no_words_cases_call379.json");
  const SHARED_CASES = JSON.parse(fs.readFileSync(casesPath, "utf8")) as Array<{
    subject: string;
    no_words: boolean;
  }>;

  beforeAll(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    if (typeof globalThis.TextEncoder === "undefined") {
      (globalThis as unknown as { TextEncoder?: typeof NodeTextEncoder }).TextEncoder = NodeTextEncoder;
    }
    window.scrollTo = jest.fn();
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: jest.fn().mockImplementation((q: string) => ({
        matches: true,
        media: q,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      })),
    });
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  test("53 Call 379 + 63/65/66/69 subjects: 35 no-words refused, 18 real kept in isPlaceholderCardText and Search Eval", () => {
    expect(SHARED_CASES).toHaveLength(53);
    expect(SHARED_CASES.filter((c) => c.no_words)).toHaveLength(35);
    expect(SHARED_CASES.filter((c) => !c.no_words)).toHaveLength(18);

    for (const c of SHARED_CASES) {
      expect(isPlaceholderCardText(c.subject)).toBe(c.no_words);
      expect(isBlankOrPlaceholderSearchText(c.subject)).toBe(c.no_words);
    }
    expect(isPlaceholderCardText("TBD/N/A")).toBe(true);
    expect(isPlaceholderCardText("＜headline＞")).toBe(true);
    expect(isPlaceholderCardText("<<title>>")).toBe(true);
    expect(isPlaceholderCardText("&lt;empty&gt;")).toBe(true);
    expect(isPlaceholderCardText("<2.5 goals")).toBe(false);
    expect(isPlaceholderCardText("<3.5>")).toBe(false);
    expect(isPlaceholderCardText("&lt;3.5 goals")).toBe(false);
    expect(isPlaceholderCardText("7/10")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("TBD vs Riverton")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("서울 마라톤 우승")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("Untitled Harbor Cup")).toBe(false);
  });

  test("Size pairs holds back a wordless pair, updates counts, and finishes cleanly on a 3-pair deck", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;
    window.localStorage.setItem("bainluck_grader_name", "Devon");
    const pickedIds: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/size-pairs-picks") && init?.method === "POST") {
        const parsed = JSON.parse(String(init.body)) as { pair_id: string };
        pickedIds.push(parsed.pair_id);
        return jsonRes({ ok: true });
      }
      if (url.includes("/api/admin/ranking/size-pairs-picks")) {
        return jsonRes({
          slate_id: "size-3p",
          grader: "Devon",
          summary: { passes: true, agree_count: 2, graded_count: 2, agreement_pct: 100 },
          pass_threshold: 90,
          disagreements: [],
        });
      }
      if (url.includes("/api/admin/ranking/size-pairs")) {
        return jsonRes({
          slate_id: "size-3p",
          surface: "size_pairs",
          pass_threshold: 90,
          total_pairs: 3,
          graded_ids: [],
          pairs: [
            { id: "sp-1", index: 1, kind: "game", left: { title: "Owls at Stags", subtitle: "NBA" }, right: { title: "Pines at Oaks", subtitle: "NBA" } },
            { id: "sp-2", index: 2, kind: "team", left: { title: "Harbor Hawks", subtitle: "NBA" }, right: { title: "TBD", subtitle: "" } },
            { id: "sp-3", index: 3, kind: "market", left: { title: "Harbor Cup Winner", subtitle: "Soccer" }, right: { title: "City Bowl Winner", subtitle: "Soccer" } },
          ],
        });
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(SizePairsPage));
    });
    await flushEffects();

    expect(host.querySelector('[data-testid="size-pairs-held-back-notice"]')?.textContent).toBe(
      "1 pair had no words and was held back.",
    );
    expect(host.textContent).toContain("Pair 1 of 2");
    expect(host.textContent).toContain("Owls at Stags");

    const leftBtn = () =>
      Array.from(host.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Left is bigger"),
      ) as HTMLButtonElement;
    await act(async () => {
      leftBtn().click();
    });
    await flushEffects();
    expect(host.textContent).toContain("Pair 2 of 2");
    expect(host.textContent).toContain("Harbor Cup Winner");
    expect(host.textContent).not.toContain("Harbor Hawks");

    await act(async () => {
      leftBtn().click();
    });
    await flushEffects();
    expect(pickedIds).toEqual(["sp-1", "sp-3"]);
    expect(host.textContent).toContain("All 2 pairs graded");
    expect(host.textContent).toContain("Agreed on 2 of 2");

    await act(async () => root.unmount());
    host.remove();
  });

  test("Scout holds back wordless cards before card 1, keeps counts accurate, and finishes", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;
    const savedIds: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (init?.method === "POST") {
        const parsed = JSON.parse(String(init.body)) as { market_name: string };
        savedIds.push(parsed.market_name);
        return jsonRes({ ok: true });
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return jsonRes({
          status: "ready",
          deck_date: "morning-test",
          surface: "grade_scout_morning_deck",
          items: [
            { item_id: "sc-1", kicker: "SPORTS", category: "sports", look: "rows", title: "Redwood First Card", summary: "First.", member_count: 0, members: [] },
            { item_id: "sc-bad", kicker: "SPORTS", category: "sports", look: "rows", title: "\u115F\u1160", summary: "Blank.", member_count: 0, members: [] },
            { item_id: "sc-2", kicker: "SPORTS", category: "sports", look: "rows", title: "Harbor Second Card", summary: "Second.", member_count: 0, members: [] },
          ],
        });
      }
      return jsonRes({ judgments: [] });
    }) as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(ScoutPage));
    });
    await flushEffects();

    expect(host.querySelector('[data-testid="scout-held-back-notice"]')?.textContent).toBe(
      "1 card had no words and was held back.",
    );
    expect(host.textContent).toContain("Card 1 of 2 (sc-1)");
    expect(host.textContent).toContain("0/2");

    const keepBtn = () =>
      Array.from(host.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Keep"),
      ) as HTMLButtonElement;
    await act(async () => {
      keepBtn().click();
    });
    await flushEffects();
    expect(host.textContent).toContain("Card 2 of 2 (sc-2)");
    expect(host.textContent).toContain("Harbor Second Card");

    await act(async () => {
      keepBtn().click();
    });
    await flushEffects();
    expect(savedIds).toEqual(["sc-1", "sc-2"]);
    expect(host.textContent).toContain("All 2 cards graded");

    await act(async () => root.unmount());
    host.remove();
  });

  test("Sets v2 holds back wordless cards, updates total, and finishes cleanly", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;
    const savedIds: string[] = [];
    global.fetch = jest.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        const parsed = JSON.parse(String(init.body)) as { market_name: string };
        savedIds.push(parsed.market_name);
        return jsonRes({ ok: true });
      }
      return jsonRes({ judgments: [] });
    }) as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(GradeSetsV2DeckPage));
    });
    await flushEffects();

    expect(host.querySelector('[data-testid="sets-v2-held-back-notice"]')?.textContent).toBe(
      "1 card had no words and was held back.",
    );
    expect(host.textContent).toContain("Set 1 of 2 (sv-1)");

    const keepBtn = () =>
      Array.from(host.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Keep"),
      ) as HTMLButtonElement;
    await act(async () => {
      keepBtn().click();
    });
    await flushEffects();
    expect(host.textContent).toContain("Set 2 of 2 (sv-2)");
    expect(host.textContent).toContain("Harbor Finals Set");

    await act(async () => {
      keepBtn().click();
    });
    await flushEffects();
    expect(savedIds).toEqual(["sv-1", "sv-2"]);
    expect(host.textContent).toContain("All 2 sets graded");

    await act(async () => root.unmount());
    host.remove();
  });

  test("Collections v2 holds back wordless pages, updates progress, and finishes cleanly", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;
    const savedSlugs: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (init?.method === "POST") {
        const parsed = JSON.parse(String(init.body)) as { market_name: string };
        savedSlugs.push(parsed.market_name);
        return jsonRes({ ok: true });
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({
          status: "ready",
          deck_id: "cv2-test",
          pages: [
            { kit_page_version: 1, state: "preview", slug: "slug-one", family_fingerprint: "fp1", title: "Redwood Cup", kicker: "SPORTS", caption: "2 markets", snapshot_captured_at: "snap", market_count: 2, section_count: 0, variants: [], sections: [] },
            { kit_page_version: 1, state: "preview", slug: "slug-bad", family_fingerprint: "fp2", title: "TBD", kicker: "SPORTS", caption: "1 market", snapshot_captured_at: "snap", market_count: 1, section_count: 0, variants: [], sections: [] },
            { kit_page_version: 1, state: "preview", slug: "slug-two", family_fingerprint: "fp3", title: "Harbor Derby", kicker: "SPORTS", caption: "2 markets", snapshot_captured_at: "snap", market_count: 2, section_count: 0, variants: [], sections: [] },
          ],
        });
      }
      return jsonRes({ judgments: [] });
    }) as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(GradeContainersV2Page));
    });
    await flushEffects();

    expect(host.querySelector('[data-testid="containers-v2-held-back-notice"]')?.textContent).toBe(
      "1 card had no words and was held back.",
    );
    expect(host.querySelector('[data-testid="current-page-meta"]')?.textContent).toContain("Page 1 of 2");
    expect(host.textContent).not.toContain("slug-bad");

    const keepBtn = () => host.querySelector('[data-testid="grade-btn-Keep"]') as HTMLButtonElement;
    await act(async () => {
      keepBtn().click();
    });
    await flushEffects();
    expect(host.querySelector('[data-testid="current-page-meta"]')?.textContent).toContain("Page 2 of 2");

    await act(async () => {
      keepBtn().click();
    });
    await flushEffects();
    expect(savedSlugs).toEqual(["slug-one", "slug-two"]);
    expect(host.querySelector('[data-testid="frozen-sha-card"]')?.textContent).toContain("All 2 pages graded");

    await act(async () => root.unmount());
    host.remove();
  });

  test("Game nuggets excludes wordless claim from counts while letting remaining claims grade and finish; label claim routes to missing wording", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    // Game nuggets: 1 graded usable claim + 1 placeholder claim -> shows 1/1 graded & completion banner
    const gnHost = document.createElement("div");
    document.body.appendChild(gnHost);
    const gnRoot = createRoot(gnHost);
    const mixedGame = {
      event_id: 77,
      home_team: "Owls",
      away_team: "Stags",
      sport: "nba",
      status: "scheduled",
      commence_time: null,
      nugget_count: 2,
      graded_count: 1,
      first_eight_kinds: 1,
      everything_map: [{ kind: "game_flow", label: "Game flow", count: 2, target_section: "totals-spreads" }],
      nuggets: [
        {
          id: "n-good",
          position: 1,
          kind: "game_flow",
          kind_label: "Game flow",
          subject: { name: "Owls vs Stags" },
          claim: "Owls favored at 58%",
          probability: 0.58,
          percent: 58,
          change_points: null,
          change_since: null,
          pregame_percent: null,
          form: "duel_bar",
          rank_reason: "Line",
          saved_grade: "yes" as const,
        },
        {
          id: "n-bad",
          position: 2,
          kind: "game_flow",
          kind_label: "Game flow",
          subject: { name: "Owls vs Stags" },
          claim: "TBD",
          probability: 0.5,
          percent: 50,
          change_points: null,
          change_since: null,
          pregame_percent: null,
          form: "duel_bar",
          rank_reason: "Line",
        },
      ],
    };
    await act(async () => {
      gnRoot.render(
        React.createElement(GameNuggetsDeckView, {
          deck: {
            slate_id: "s1",
            surface: "game_nuggets",
            built_at: null,
            games_count: 1,
            games: [mixedGame],
            summary: { graded_count: 1, yes_count: 1, no_count: 0, repeat_rate: 1, target_rate: 0.75, meets_target: true },
          },
          grader: "Devon",
          gamesById: { 77: mixedGame },
          selectedGameIdx: 0,
          loadingEventId: null,
          notice: null,
          error: null,
          gameError: null,
          notesByKey: {},
          savingKey: null,
          onSelectGame: jest.fn(),
          onChangeNote: jest.fn(),
          onSubmitGrade: jest.fn(),
        }),
      );
    });
    expect(gnHost.textContent).toContain("1/1 graded");
    expect(gnHost.textContent).toContain("1 kinds represented in top 1");
    expect(gnHost.querySelector('[data-testid="game-nuggets-held-back-notice"]')?.textContent).toBe(
      "1 card had no words and was held back.",
    );
    expect(gnHost.querySelector('[data-testid="game-nuggets-complete"]')).not.toBeNull();
    const disabledBtns = Array.from(gnHost.querySelectorAll("button")).filter(
      (b) => b.textContent?.includes("Yes — would repeat") && b.disabled,
    );
    expect(disabledBtns).toHaveLength(0);
    expect(gnHost.querySelectorAll("article")).toHaveLength(1);
    expect(gnHost.textContent).not.toContain("<missing>");

    // Unified Labeler: claim_truth with placeholder claim_text uses the standard missing-wording screen
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "Devon",
          batches: [
            {
              batch_id: "b-claim-bad",
              surface: "label_triage",
              question_kind: "claim_truth",
              title: "Claim Check",
              short_label: "Claim check",
              intro: "Intro.",
              example_count: 0,
              total_items: 1,
              completed_count: 0,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/b-claim-bad")) {
        return jsonRes({
          batch_id: "b-claim-bad",
          surface: "label_triage",
          question_kind: "claim_truth",
          title: "Claim Check",
          short_label: "Claim check",
          intro: "Intro.",
          instructions: [],
          choices: [
            { value: "true", label: "True", hint: "Supported." },
            { value: "false", label: "False", hint: "Unsupported." },
          ],
          examples: [],
          total_items: 1,
          already_completed: 0,
          items: [
            {
              item_key: "c-bad",
              position: 1,
              kind: "claim_truth",
              prompt: "Does this hold?",
              card: {
                title: "Owls",
                claim_text: "TBD",
                category: "NBA",
                context_line: "Line",
                source_line: "Source",
              },
            },
          ],
        });
      }
      return jsonRes([]);
    }) as unknown as typeof fetch;

    const lblHost = document.createElement("div");
    document.body.appendChild(lblHost);
    const lblRoot = createRoot(lblHost);
    await act(async () => {
      lblRoot.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();
    const startBtn = Array.from(lblHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    ) as HTMLButtonElement;
    await act(async () => {
      startBtn.click();
    });
    await flushEffects();
    const startAfterGuide = Array.from(lblHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    ) as HTMLButtonElement | undefined;
    if (startAfterGuide) {
      await act(async () => {
        startAfterGuide.click();
      });
      await flushEffects();
    }
    expect(lblHost.textContent).toContain(
      "This card is missing its wording. Reopen the set to try again.",
    );

    await act(async () => {
      gnRoot.unmount();
      lblRoot.unmount();
    });
    gnHost.remove();
    lblHost.remove();
  });

  test("Game nuggets hides placeholder claims and shows purpose when all nuggets are held back", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    // 1. GameNuggetsDeckView: placeholder claims are not rendered; readable cards stay interactive
    const gnHost = document.createElement("div");
    document.body.appendChild(gnHost);
    const gnRoot = createRoot(gnHost);
    const badNugget = {
      id: "n-bad",
      position: 1,
      kind: "game_flow",
      kind_label: "Game flow",
      subject: { name: "Owls vs Stags" },
      claim: "TBD",
      probability: 0.5,
      percent: 50,
      change_points: null,
      change_since: null,
      pregame_percent: null,
      form: "duel_bar",
      rank_reason: "Line",
    };
    const goodNugget = {
      id: "n-good",
      position: 2,
      kind: "game_flow",
      kind_label: "Game flow",
      subject: { name: "Owls vs Stags" },
      claim: "Owls hold a four-point lead at halftime.",
      probability: 0.62,
      percent: 62,
      change_points: 4,
      change_since: "24h" as const,
      pregame_percent: 58,
      form: "duel_bar",
      rank_reason: "Line",
    };
    const mixedGame = {
      event_id: 77,
      home_team: "Owls",
      away_team: "Stags",
      sport: "nba",
      status: "scheduled",
      commence_time: null,
      nugget_count: 3,
      graded_count: 0,
      first_eight_kinds: 2,
      everything_map: [
        { kind: "game_flow", label: "Game flow", count: 2, target_section: "totals-spreads" },
        { kind: "breaking_news", label: "Breaking news", count: 1, target_section: "news" },
      ],
      nuggets: [
        badNugget,
        { ...badNugget, id: "n-bad-news", position: 3, kind: "breaking_news", kind_label: "Breaking news" },
        goodNugget,
      ],
    };
    const submittedNuggetIds: string[] = [];
    await act(async () => {
      gnRoot.render(
        React.createElement(GameNuggetsDeckView, {
          deck: {
            slate_id: "s1",
            surface: "game_nuggets",
            built_at: "2026-06-15T12:00:00Z",
            games_count: 1,
            games: [mixedGame],
            summary: { graded_count: 0, yes_count: 0, no_count: 0, repeat_rate: null, target_rate: 0.75, meets_target: false },
          },
          grader: "Devon",
          gamesById: { 77: mixedGame },
          selectedGameIdx: 0,
          loadingEventId: null,
          notice: null,
          error: null,
          gameError: null,
          notesByKey: {},
          savingKey: null,
          onSelectGame: jest.fn(),
          onChangeNote: jest.fn(),
          onSubmitGrade: (_game, nugget) => {
            submittedNuggetIds.push(nugget.id);
          },
        }),
      );
    });
    expect(gnHost.textContent).not.toContain("TBD");
    expect(gnHost.textContent).toContain("Owls hold a four-point lead at halftime.");
    expect(gnHost.querySelector('[data-testid="game-nuggets-held-back-notice"]')?.textContent).toBe(
      "2 cards had no words and were held back.",
    );
    expect(gnHost.textContent).toContain("1 kinds represented in top 1");
    expect(gnHost.textContent).toContain("Game flow: 1");
    expect(gnHost.textContent).not.toContain("Game flow: 2");
    expect(gnHost.textContent).not.toContain("Breaking news: 1");
    const gnYesButtons = Array.from(gnHost.querySelectorAll("button")).filter((b) =>
      b.textContent?.includes("Yes — would repeat"),
    ) as HTMLButtonElement[];
    expect(gnYesButtons).toHaveLength(1);
    expect(gnYesButtons[0].disabled).toBe(false);
    await act(async () => {
      gnYesButtons[0].click();
    });
    expect(submittedNuggetIds).toEqual(["n-good"]);

    // 1b. When all nuggets are held back, draw zero answer cards/buttons and keep the purpose visible
    const allBadGame = { ...mixedGame, nugget_count: 1, nuggets: [badNugget] };
    await act(async () => {
      gnRoot.render(
        React.createElement(GameNuggetsDeckView, {
          deck: {
            slate_id: "s1",
            surface: "game_nuggets",
            built_at: "2026-06-15T12:00:00Z",
            games_count: 1,
            games: [allBadGame],
            summary: { graded_count: 0, yes_count: 0, no_count: 0, repeat_rate: null, target_rate: 0.75, meets_target: false },
          },
          grader: "Devon",
          gamesById: { 77: allBadGame },
          selectedGameIdx: 0,
          loadingEventId: null,
          notice: null,
          error: null,
          gameError: null,
          notesByKey: {},
          savingKey: null,
          onSelectGame: jest.fn(),
          onChangeNote: jest.fn(),
          onSubmitGrade: jest.fn(),
        }),
      );
    });
    expect(gnHost.querySelectorAll("article")).toHaveLength(0);
    expect(gnHost.querySelector('[data-testid="game-nuggets-nothing-to-grade"]')?.textContent).toContain("Nothing to grade for this game");
    expect(gnHost.querySelector('[data-testid="grade-used-for-game_nuggets"]')).not.toBeNull();
    expect(gnHost.querySelectorAll("article button")).toHaveLength(0);

    // 1c. Full page mount: held-back card can never send a grade; usable card posts only its own nugget_id
    const gnPostBodies: Array<Record<string, unknown>> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (init?.method === "POST" && url.includes("/api/admin/ranking/game-nuggets/grades")) {
        gnPostBodies.push(JSON.parse(String(init.body || "{}")) as Record<string, unknown>);
        return jsonRes({ ok: true });
      }
      if (url.includes("/api/admin/ranking/game-nuggets/deck")) {
        return jsonRes({
          slate_id: "s1",
          surface: "game_nuggets",
          built_at: "2026-06-15T12:00:00Z",
          games_count: 1,
          games: [{ ...mixedGame, nuggets: undefined }],
          summary: { graded_count: 0, yes_count: 0, no_count: 0, repeat_rate: null, target_rate: 0.75, meets_target: false },
        });
      }
      if (url.includes("/api/admin/ranking/game-nuggets/games/77")) {
        return jsonRes({
          game: mixedGame,
          summary: { graded_count: 0, yes_count: 0, no_count: 0, repeat_rate: null, target_rate: 0.75, meets_target: false },
        });
      }
      return jsonRes([]);
    }) as unknown as typeof fetch;

    const gnPageHost = document.createElement("div");
    document.body.appendChild(gnPageHost);
    const gnPageRoot = createRoot(gnPageHost);
    await act(async () => {
      gnPageRoot.render(React.createElement(GameNuggetsGradePage));
    });
    await flushEffects();
    expect(gnPageHost.textContent).toContain("Game flow: 1");
    expect(gnPageHost.textContent).not.toContain("Game flow: 2");
    expect(gnPageHost.textContent).not.toContain("Breaking news: 1");
    expect(gnPageHost.querySelectorAll("article")).toHaveLength(1);
    const pageYesBtn = Array.from(gnPageHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Yes — would repeat"),
    ) as HTMLButtonElement | undefined;
    expect(pageYesBtn).toBeDefined();
    await act(async () => {
      pageYesBtn?.click();
    });
    await flushEffects();
    expect(gnPostBodies.map((b) => b.nugget_id)).toEqual(["n-good"]);
    await act(async () => {
      gnPageRoot.unmount();
    });
    gnPageHost.remove();

    // 1d. Two-game deck: first game has 0/0 usable items and second is 1/1 graded -> shows completion banner & purpose
    const twoGameAllHeldFirst = { ...allBadGame, event_id: 77, nugget_count: 1, graded_count: 0 };
    const twoGameSecondGraded = {
      ...mixedGame,
      event_id: 78,
      home_team: "Hawks",
      away_team: "Bears",
      nugget_count: 1,
      graded_count: 1,
      nuggets: [{ ...goodNugget, id: "n-good-2", position: 1, saved_grade: "yes" as const }],
    };
    await act(async () => {
      gnRoot.render(
        React.createElement(GameNuggetsDeckView, {
          deck: {
            slate_id: "s1",
            surface: "game_nuggets",
            built_at: "2026-06-15T12:00:00Z",
            games_count: 2,
            games: [twoGameAllHeldFirst, twoGameSecondGraded],
            summary: { graded_count: 1, yes_count: 1, no_count: 0, repeat_rate: 1, target_rate: 0.75, meets_target: true },
          },
          grader: "Devon",
          gamesById: { 77: twoGameAllHeldFirst, 78: twoGameSecondGraded },
          selectedGameIdx: 1,
          loadingEventId: null,
          notice: null,
          error: null,
          gameError: null,
          notesByKey: {},
          savingKey: null,
          onSelectGame: jest.fn(),
          onChangeNote: jest.fn(),
          onSubmitGrade: jest.fn(),
        }),
      );
    });
    expect(gnHost.textContent).toContain("0/0 graded");
    expect(gnHost.textContent).toContain("1/1 graded");
    expect(gnHost.querySelector('[data-testid="game-nuggets-complete"]')?.textContent).toContain(
      "All 1 nuggets graded across 2 games.",
    );
    expect(gnHost.querySelector('[data-testid="game-nuggets-complete"] [data-testid="grade-used-for-game_nuggets"]')).not.toBeNull();

    // 2. Scout: U+115F filler title disables Keep/Fix/Drop buttons and blocks submit
    let scoutPostCalls = 0;
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (init?.method === "POST") scoutPostCalls += 1;
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return jsonRes({
          status: "ready",
          deck_date: "2026-06-15",
          surface: "grade_scout_morning_deck",
          items: [
            {
              item_id: "sc-bad",
              kicker: "NBA",
              category: "sports",
              look: "rows",
              title: "\u115F\u1160",
              summary: "",
              member_count: 0,
              members: [],
            },
          ],
        });
      }
      return jsonRes([]);
    }) as unknown as typeof fetch;

    const scoutHost = document.createElement("div");
    document.body.appendChild(scoutHost);
    const scoutRoot = createRoot(scoutHost);
    await act(async () => {
      scoutRoot.render(React.createElement(ScoutPage));
    });
    await flushEffects();
    expect(scoutHost.querySelector('[data-testid="scout-held-back-notice"]')?.textContent).toBe(
      "1 card had no words and was held back.",
    );
    expect(scoutHost.textContent).toContain("No usable cards in deck");
    expect(scoutPostCalls).toBe(0);

    // 3. Size pairs: blank/placeholder right side disables Left/Right/Same buttons
    window.localStorage.setItem("bainluck_grader_name", "Devon");
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/size-pairs")) {
        return jsonRes({
          slate_id: "size-v1",
          surface: "size_pairs",
          pass_threshold: 90,
          total_pairs: 1,
          graded_ids: [],
          pairs: [
            {
              id: "sp-bad",
              index: 1,
              kind: "game",
              left: { title: "Meadowlark Owls at Stags", subtitle: "NBA" },
              right: { title: "(N/A)", subtitle: "" },
            },
          ],
        });
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const spHost = document.createElement("div");
    document.body.appendChild(spHost);
    const spRoot = createRoot(spHost);
    await act(async () => {
      spRoot.render(React.createElement(SizePairsPage));
    });
    await flushEffects();
    expect(spHost.querySelector('[data-testid="size-pairs-held-back-notice"]')?.textContent).toBe(
      "1 pair had no words and was held back.",
    );
    expect(spHost.textContent).toContain("No pairs with usable words remain in this deck.");

    // 4. Unified Labeler: bare TBD title disables Keep/Fix/Dull/Drop buttons
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "Devon",
          batches: [
            {
              batch_id: "b-bad",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              title: "Daily Cards",
              short_label: "Keep or drop",
              intro: "Intro.",
              example_count: 0,
              total_items: 1,
              completed_count: 0,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/b-bad")) {
        return jsonRes({
          batch_id: "b-bad",
          surface: "label_triage",
          question_kind: "keep_fix_drop",
          title: "Daily Cards",
          short_label: "Keep or drop",
          intro: "Intro.",
          instructions: [],
          choices: [
            { value: "keep", label: "Keep", hint: "Good as it is." },
            { value: "drop", label: "Drop", hint: "Wrong or broken." },
          ],
          examples: [],
          total_items: 1,
          already_completed: 0,
          items: [
            {
              item_key: "k-bad",
              position: 1,
              kind: "keep_fix_drop",
              prompt: "Should this card stay?",
              card: {
                title: "TBD",
                headline: null,
                category: "Sports",
                date_line: "Season Finals",
                preview_rows: [],
                what_to_check: ["Check clarity."],
              },
            },
          ],
        });
      }
      return jsonRes([]);
    }) as unknown as typeof fetch;

    const lblHost = document.createElement("div");
    document.body.appendChild(lblHost);
    const lblRoot = createRoot(lblHost);
    await act(async () => {
      lblRoot.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();
    const startBtn = Array.from(lblHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    ) as HTMLButtonElement;
    await act(async () => {
      startBtn.click();
    });
    await flushEffects();
    const startAfterGuide = Array.from(lblHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    ) as HTMLButtonElement | undefined;
    if (startAfterGuide) {
      await act(async () => {
        startAfterGuide.click();
      });
      await flushEffects();
    }
    expect(lblHost.textContent).toContain(
      "This card is missing its wording. Reopen the set to try again.",
    );

    await act(async () => {
      gnRoot.unmount();
      scoutRoot.unmount();
      spRoot.unmount();
      lblRoot.unmount();
    });
    gnHost.remove();
    scoutHost.remove();
    spHost.remove();
    lblHost.remove();
  });
});
