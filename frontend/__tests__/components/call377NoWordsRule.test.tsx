/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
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

import { isPlaceholderCardText } from "@/lib/ranking/noWordsRule";
import { isBlankOrPlaceholderSearchText } from "@/lib/searchEval";
import UnifiedLabelPage from "@/app/grade/label/page";
import GameNuggetsDeckView from "@/components/admin/GameNuggetsDeckView";
import ScoutPage from "@/app/grade/scout/page";
import SizePairsPage from "@/app/grade/size-pairs/page";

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

  test("49 Call 379 subjects: 31 no-words refused, 18 real kept in isPlaceholderCardText and Search Eval", () => {
    expect(SHARED_CASES).toHaveLength(49);
    expect(SHARED_CASES.filter((c) => c.no_words)).toHaveLength(31);
    expect(SHARED_CASES.filter((c) => !c.no_words)).toHaveLength(18);

    for (const c of SHARED_CASES) {
      expect(isPlaceholderCardText(c.subject)).toBe(c.no_words);
      expect(isBlankOrPlaceholderSearchText(c.subject)).toBe(c.no_words);
    }
    expect(isBlankOrPlaceholderSearchText("TBD vs Riverton")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("서울 마라톤 우승")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("Untitled Harbor Cup")).toBe(false);
  });

  test("Unified labeler, Game nuggets, Scout, and Size pairs refuse bare TBD / U+115F / U+1160 / U+3164 subjects", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    // 1. GameNuggetsDeckView: placeholder claim disables Yes/No buttons
    const gnHost = document.createElement("div");
    document.body.appendChild(gnHost);
    const gnRoot = createRoot(gnHost);
    const nuggetGame = {
      event_id: 77,
      home_team: "Owls",
      away_team: "Stags",
      sport: "nba",
      status: "scheduled",
      commence_time: null,
      nugget_count: 1,
      graded_count: 0,
      first_eight_kinds: 1,
      everything_map: [{ kind: "game_flow", label: "Game flow", count: 1, target_section: "totals-spreads" }],
      nuggets: [
        {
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
        },
      ],
    };
    await act(async () => {
      gnRoot.render(
        React.createElement(GameNuggetsDeckView, {
          deck: {
            slate_id: "s1",
            surface: "game_nuggets",
            built_at: "2026-06-15T12:00:00Z",
            games_count: 1,
            games: [nuggetGame],
            summary: { graded_count: 0, yes_count: 0, no_count: 0, repeat_rate: null, target_rate: 0.75, meets_target: false },
          },
          grader: "Devon",
          gamesById: { 77: nuggetGame },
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
    const gnYesBtn = Array.from(gnHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Yes — would repeat"),
    ) as HTMLButtonElement;
    expect(gnYesBtn.disabled).toBe(true);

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
    const scoutKeep = Array.from(scoutHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Keep"),
    ) as HTMLButtonElement;
    expect(scoutKeep.disabled).toBe(true);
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
    const leftPickBtn = Array.from(spHost.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Left is bigger"),
    ) as HTMLButtonElement;
    expect(leftPickBtn.disabled).toBe(true);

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
    const keepChoiceBtn = Array.from(
      lblHost.querySelectorAll('[data-testid="label-choices-container"] button'),
    ).find((b) => b.textContent?.includes("Keep")) as HTMLButtonElement;
    expect(keepChoiceBtn.disabled).toBe(true);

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
