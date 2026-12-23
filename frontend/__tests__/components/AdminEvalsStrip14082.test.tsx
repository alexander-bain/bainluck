import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("swr", () => ({
  __esModule: true,
  default: jest.fn(),
}));

jest.mock("@/components/evals/useForwardRecord", () => ({
  useForwardRecord: jest.fn(),
}));

import useSWR from "swr";
import AdminEvalsStrip, { AdminLatencySampleSection } from "@/components/admin/AdminEvalsStrip";
import { useForwardRecord } from "@/components/evals/useForwardRecord";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";
import { forwardRecordView } from "@/lib/evals/forwardRecord";
import type { EvalsGroupingsSummary, EvalsSearchSummary } from "@/lib/api";
import {
  buildAdminEvalRows,
  PROGRAM_ROWS,
  type AdminDashboardCoverageInput,
  type AdminLatencyStatsInput,
  type GuessEvalSummaryInput,
} from "@/lib/evals/programRows";
import { loadReviewerResults } from "@/lib/evals/reviewerResults";
import { loadReviewerStudy } from "@/lib/evals/reviewerStudy";
import { loadScoreboard } from "@/lib/evals/scoreboard";
import { loadSiblingFamilyExam } from "@/lib/evals/siblingFamilyExam";
import { loadWatchers } from "@/lib/evals/watchers";

const useSWRMock = useSWR as jest.Mock;
const useForwardRecordMock = useForwardRecord as jest.Mock;

const DASHBOARD_FIXTURE: AdminDashboardCoverageInput = {
  generated_at: "2026-12-01T06:00:00Z",
  source_coverage: [
    {
      sport: "basketball_nba",
      total: 12,
      live: 3,
      odds_api: 12,
      espn: 12,
      statpal: 0,
      espn_wp: 12,
      model: 12,
      mlb: 0,
      kalshi: 11,
      polymarket: 10,
    },
    {
      sport: "soccer_epl",
      total: 10,
      live: 0,
      odds_api: 0,
      espn: 10,
      statpal: 0,
      espn_wp: 8,
      model: 9,
      mlb: 0,
      kalshi: 7,
      polymarket: 8,
    },
  ],
  futures_coverage: [
    {
      sport: "NBA",
      total_markets: 18,
      odds_api: 10,
      kalshi: 15,
      polymarket: 16,
      datagolf: 0,
    },
  ],
};

const LATENCY_FIXTURE: AdminLatencyStatsInput = {
  generated_at: "2026-12-01T06:04:00Z",
  window_minutes: 60,
  endpoints: [
    { endpoint: "/api/feed", samples: 120, p50_ms: 190, p95_ms: 820, p99_ms: 1450, max_ms: 1700 },
    { endpoint: "/api/events/search", samples: 40, p50_ms: 110, p95_ms: 480, p99_ms: 690, max_ms: 750 },
  ],
};

const GUESS_FIXTURE: GuessEvalSummaryInput = {
  generated_at: "2026-12-01T06:05:00Z",
  window_days: 7,
  start_day: "2026-11-24",
  end_day: "2026-11-30",
  per_day: [
    { day: "2026-11-24", finished_games_joined_board: 2, boards_with_two_or_more: 0, total_boards: 2 },
    { day: "2026-11-25", finished_games_joined_board: 3, boards_with_two_or_more: 1, total_boards: 2 },
    { day: "2026-11-26", finished_games_joined_board: 1, boards_with_two_or_more: 0, total_boards: 1 },
    { day: "2026-11-27", finished_games_joined_board: 4, boards_with_two_or_more: 1, total_boards: 2 },
    { day: "2026-11-28", finished_games_joined_board: 5, boards_with_two_or_more: 1, total_boards: 3 },
    { day: "2026-11-29", finished_games_joined_board: 6, boards_with_two_or_more: 2, total_boards: 3 },
    { day: "2026-11-30", finished_games_joined_board: 9, boards_with_two_or_more: 2, total_boards: 4 },
  ],
  today: { day: "2026-11-30", finished_games_joined_board: 9, boards_with_two_or_more: 2, total_boards: 4 },
  yesterday: { day: "2026-11-29", finished_games_joined_board: 6, boards_with_two_or_more: 2, total_boards: 3 },
  finished_games_in_window: 30,
  boards_with_two_or_more_in_window: 7,
  total_boards_in_window: 17,
  within_10_points: {
    label: "share of guesses within 10 points",
    share: 0.72,
    within_10_count: 18,
    evaluable_guesses: 25,
    frozen_set_carries_answers: true,
    note: "18 of 25 guesses landed within 10 points.",
  },
  step_times: {
    sample_entries: 30,
    median_total_seconds: 52.5,
    step_medians_seconds: [15.0, 17.5, 20.0],
  },
  same_nickname_next_day: {
    label: "same nickname, next day",
    count: 4,
    prior_day_pairs: 21,
    share: 0.1905,
    note: "A nickname is not a person, so this is a floor on returning to the same board the next day.",
  },
  cannot_count_note:
    "Server tables hold finished games that joined a board only; starts, solo finishes, share opens and post-result taps live in consent-gated analytics.",
};

/** Made-up grades: 41 of 50 typed searches had the right result first. */
const SEARCH_FIXTURE: EvalsSearchSummary = {
  as_of: "2026-12-20T18:00:00Z",
  weighted_by: "search_count",
  practice: {
    searches: 12,
    graded: 11,
    total_weight: 50,
    right_first: 41,
    wrong_first: 6,
    unclear: 2,
    nothing_shown: 1,
  },
  held_back: { searches: 4, graded: 0 },
};

const groupGrades = (keep: number, total: number): EvalsGroupingsSummary => ({
  as_of: "2026-12-21T18:00:00Z",
  total,
  keep,
  kill: total - keep,
  keep_rate: keep / total,
});

/** The day after the newest committed reading (speed, Dec 23), so none of them is "today". */
const NOW = new Date("2026-12-24T20:00:00Z");

describe("AdminEvalsStrip (#14082)", () => {
  afterEach(() => jest.useRealTimers());
  beforeEach(() => {
    jest.useFakeTimers({ now: NOW });
    useSWRMock.mockReset();
    useForwardRecordMock.mockReset();
    useForwardRecordMock.mockReturnValue({
      status: "ready",
      view: forwardRecordView(calibrationFixture()),
      truth: {
        kind: "live",
        asOf: "2026-12-01T06:00:00Z",
        source: { label: "Live calibration", href: "/calibration" },
      },
    });
    useSWRMock.mockImplementation((key: unknown) => {
      const k = Array.isArray(key) ? String(key[0]) : "";
      if (k === "admin-evals-latency") return { data: LATENCY_FIXTURE };
      if (k === "admin-evals-guess-summary") return { data: GUESS_FIXTURE };
      if (key === "evals-search") return { data: SEARCH_FIXTURE };
      if (key === "evals-groupings") return { data: groupGrades(9, 12) };
      return { data: null };
    });
  });

  it("renders required columns, leads with calibration, links #source-coverage, and omits breakdown toggles on unmeasured rows", () => {
    const html = renderToStaticMarkup(
      <AdminEvalsStrip dashboardData={DASHBOARD_FIXTURE} secret="test-secret" />
    );

    for (const col of [
      "Promise",
      "Bar",
      "Today",
      "Status",
      "Last measured",
      "Since yesterday",
      "Since last week",
    ]) {
      expect(html).toContain(`>${col}</th>`);
    }

    const rowOrder = Array.from(html.matchAll(/data-eval-row="([^"]+)"/g)).map((m) => m[1]);
    expect(rowOrder[0]).toBe("comes-true");
    expect(rowOrder).toContain("judge-earns-job");
    expect(rowOrder).toHaveLength(20);
    expect(html).toContain("When we say 70%, it happens about 70% of the time");
    expect(html).toContain('href="#source-coverage"');
    expect(html).toContain('href="#latency-sample"');
    expect(html).toContain("30 finished games");
    expect(html).toContain("+3 vs yesterday");
    expect(html).toContain("#14073");
    expect(html).toContain("Not scheduled yet");
    expect(html).not.toContain("Expected Not scheduled yet");
    expect(html).not.toContain("text-green-700");
    expect(html).not.toContain("text-red-700");

    // A row with no reading says so, names the open issue that owns it, and has NO toggle button
    const judgeStart = html.indexOf('data-eval-row="judge-earns-job"');
    const judgeRowHtml = html.slice(judgeStart, html.indexOf("</tr>", judgeStart));
    expect(judgeRowHtml).toContain("not measured yet");
    expect(judgeRowHtml).toContain("#13906");
    expect(judgeRowHtml).not.toContain("<button");

    // The live Search and grouping reads reach their rows, each with its own day.
    const rowHtml = (id: string) => {
      const start = html.indexOf(`data-eval-row="${id}"`);
      return html.slice(start, html.indexOf("</tr>", start));
    };
    expect(rowHtml("search-finds-it")).toContain("Right result first 82% of the time, weighted by how often each search is typed (11 searches graded)");
    expect(rowHtml("search-finds-it")).toContain(">Met<");
    expect(rowHtml("search-finds-it")).toContain("Dec 20");
    expect(rowHtml("sets-hold-together")).toContain("9 of 12 groups kept (75%)");
    expect(rowHtml("sets-hold-together")).toContain(">Missed<");
    expect(rowHtml("sets-hold-together")).toContain("Dec 21");

    const sampleHtml = renderToStaticMarkup(<AdminLatencySampleSection secret="test-secret" />);
    expect(sampleHtml).toContain('id="latency-sample"');
    expect(sampleHtml).toContain("/api/feed");
    expect(sampleHtml).not.toContain("Met");
    expect(sampleHtml).not.toContain("Missed");
  });

  it("shows the coverage sample without a bar verdict and keeps the other row rules", () => {
    const study = loadReviewerStudy();
    const rows = buildAdminEvalRows({
      forward: { status: "ready", view: forwardRecordView(calibrationFixture()) },
      dashboard: {
        generated_at: "2026-12-01T06:00:00Z",
        source_coverage: [
          {
            sport: "basketball_nba",
            total: 258,
            live: 1,
            odds_api: 1,
            espn: 1,
            statpal: 0,
            espn_wp: 1,
            model: 1,
            mlb: 0,
            kalshi: 0,
            polymarket: 0,
          },
          {
            sport: "soccer_epl",
            total: 20,
            live: 0,
            odds_api: 5,
            espn: 20,
            statpal: 0,
            espn_wp: 0,
            model: 0,
            mlb: 0,
            kalshi: 0,
            polymarket: 0,
          },
        ],
      },
      latency: {
        generated_at: "2026-12-01T06:04:00Z",
        window_minutes: 60,
        endpoints: [
          ...LATENCY_FIXTURE.endpoints!,
          { endpoint: "/api/events", samples: 90, p50_ms: 150, p95_ms: 420, p99_ms: 600, max_ms: 700 },
          {
            endpoint: "/api/futures/181/history",
            samples: 25,
            p50_ms: 18000,
            p95_ms: 29000,
            p99_ms: 30000,
            max_ms: 30000,
          },
        ],
      },
      guessSummary: {
        ...GUESS_FIXTURE,
        finished_games_in_window: 1,
        boards_with_two_or_more_in_window: 0,
        total_boards_in_window: 1,
        same_nickname_next_day: {
          label: "same nickname, next day",
          count: 0,
          prior_day_pairs: 1,
          share: 0,
          note: "Floor",
        },
      },
      scoreboard: loadScoreboard(),
      reviewerStudy: study,
      reviewerResults: loadReviewerResults(study),
      watchers: loadWatchers(),
    });

    const cal = rows.find((r) => r.id === "comes-true");
    expect(cal?.status).toBe("met");
    expect(cal?.breakdown?.items.length).toBeGreaterThan(0);

    // The dated Kalshi sample supplies the count independently of the dashboard.
    const cov = rows.find((r) => r.id === "at-least-once");
    expect(cov?.status).toBe("no_bar");
    expect(cov?.statusLabel).toBe("No bar set");
    expect(cov?.todayText).toBe("1,309 of 1,411 shown before tip-off");
    expect(cov?.adminSectionHref).toBe("#source-coverage");
    expect(cov?.breakdown?.items).toContainEqual({ label: "Held and linked", value: "1,411" });
    expect(cov?.breakdown?.items).toContainEqual({ label: "With a pregame mark", value: "1,199" });
    expect(cov?.breakdown?.items).toEqual(expect.arrayContaining([
      { label: "Unshown with no chance on the market page", value: "17" },
      { label: "Unshown with a chance outside the display band", value: "66" },
      { label: "Unshown with a chance inside the display band", value: "19" },
    ]));

    // Seven-day production log reading (#14074#7996165510) clears the 5% bar while flagging related markets separately
    const speed = rows.find((r) => r.id === "pages-open-fast");
    expect(speed?.status).toBe("met");
    expect(speed?.statusLabel).toBe("Met");
    expect(speed?.todayText).toContain("3.6% (7,233 of 202,521) over 7 nights");
    expect(speed?.todayText).toContain("related markets 22.6% (182/807)");
    expect(speed?.adminSectionHref).toBe("#latency-sample");
    expect(speed?.breakdown?.items.some((i) => i.label.includes("related markets") && i.tone === "danger")).toBe(true);
    expect(speed?.breakdown?.summary).toContain("leaves out streams");

    // The reviewer study counts tries with a result, apart from the tries that were planned (#12515).
    expect(rows.find((r) => r.id === "code-checks")?.breakdown?.items).toContainEqual(
      expect.objectContaining({
        label: "AI reviewer study",
        value: "25/25 planted caught",
        note: "13/13 harmless passed · 7 of 45 planned tries have no result",
      })
    );

    // Point 1: /guess shows its numbers with NO Met and NO Missed verdict
    const guess = rows.find((r) => r.id === "guessing-game");
    expect(guess?.status).toBe("no_bar");
    expect(guess?.statusLabel).toBe("No bar set");
    expect(guess?.bar).toBe("No bar set yet");
    expect(guess?.todayText).toContain("7 days: 1 finished games");
    expect(guess?.sincePriorDay).toBe("+3 vs yesterday");
    const labels = guess?.breakdown?.items.map((i) => i.label) ?? [];
    expect(labels).toContain("share of guesses within 10 points");
    expect(labels).toContain("same nickname, next day");

    // Unmeasured rows MUST NOT have breakdowns (Done when #4)
    for (const [unmeasuredId, owner] of [
      ["only-once", 12516],
      ["biggest-first", 12095],
      ["discover-mix", 14075],
      ["numbers-fresh", 14076],
      ["combined-probability", 11850],
      ["judge-earns-job", 13906],
    ] as const) {
      const row = rows.find((r) => r.id === unmeasuredId);
      expect(row?.status).toBe("unmeasured");
      expect(row?.breakdown).toBeUndefined();
      expect([row?.issue, row?.expectedLabel]).toEqual([owner, "Not scheduled yet"]);
    }
    expect(rows.find((r) => r.id === "discover-mix")?.todayText).toContain("not measured yet (blind sample)");
    expect(rows.find((r) => r.id === "numbers-fresh")?.todayText).toContain("not measured yet (source lag)");
  });

  it("gives Search and groups a value, a day and a verdict from the live grades (#14073, #14077)", () => {
    const build = (kept: EvalsGroupingsSummary) =>
      buildAdminEvalRows({
        forward: { status: "unavailable" },
        searchGrades: { status: "ready", data: SEARCH_FIXTURE },
        groupingGrades: { status: "ready", data: kept },
        siblingExam: loadSiblingFamilyExam(),
        now: NOW,
      });
    const rows = build(groupGrades(80, 100));
    const seen = (id: string) => {
      const r = rows.find((x) => x.id === id)!;
      return [r.todayText, r.lastMeasured, r.statusLabel];
    };
    expect(seen("search-finds-it")).toEqual([
      "Right result first 82% of the time, weighted by how often each search is typed (11 searches graded)",
      "Dec 20",
      "Met",
    ]);
    expect(seen("sets-hold-together")).toEqual(["80 of 100 groups kept (80%)", "Dec 21", "Met"]);

    // The Search row names its measure in the bar too, and says what it does not look at.
    const search = rows.find((r) => r.id === "search-finds-it")!;
    expect(search.bar).toBe(
      "Weighted by how often each search is typed, the right result is first at least 80% of the time"
    );
    expect(search.breakdown!.footnote).toBe(
      "Only the first result is graded, so this does not say whether the right one was further down. The same live reading is on /evals."
    );

    // Under each row, what moves it: how the searches split, and the exam beside the live count.
    const items = (id: string) => rows.find((r) => r.id === id)!.breakdown!.items;
    expect(items("search-finds-it").map((i) => i.value)).toEqual([
      "82% (41 of 50 searches typed)",
      "12% (6 of 50 searches typed)",
      "4% (2 of 50 searches typed)",
      "2% (1 of 50 searches typed)",
      "0 of 4 graded",
    ]);
    expect(items("sets-hold-together").find((i) => i.label === "Exam on set-aside groups")).toMatchObject({
      value: "20 of 20 rated better than a single market",
      note: "Nov 10",
    });

    // The verdict follows the numbers.
    expect(build(groupGrades(79, 100)).find((r) => r.id === "sets-hold-together")?.statusLabel).toBe("Missed");
  });

  it("works met or missed out on the counts, never on the rounded share", () => {
    for (const [part, whole, share, verdict] of [
      [400, 500, "80%", "Met"],
      [39, 49, "79.6%", "Missed"],
      [399, 499, "79.96%", "Missed"],
      [398, 499, "79.8%", "Missed"],
      [79999, 100000, "79.999%", "Missed"],
      [80001, 100000, "80%", "Met"],
    ] as const) {
      const rows = buildAdminEvalRows({
        forward: { status: "unavailable" },
        searchGrades: {
          status: "ready",
          data: {
            ...SEARCH_FIXTURE,
            practice: {
              searches: 60,
              graded: 58,
              total_weight: whole,
              right_first: part,
              wrong_first: whole - part,
              unclear: 0,
              nothing_shown: 0,
            },
          },
        },
        groupingGrades: { status: "ready", data: groupGrades(part, whole) },
        now: NOW,
      });
      const search = rows.find((r) => r.id === "search-finds-it")!;
      const groups = rows.find((r) => r.id === "sets-hold-together")!;
      expect([search.todayText, search.statusLabel]).toEqual([
        `Right result first ${share} of the time, weighted by how often each search is typed (58 searches graded)`,
        verdict,
      ]);
      expect(search.breakdown!.items[0]).toMatchObject({
        value: `${share} (${part.toLocaleString("en-US")} of ${whole.toLocaleString("en-US")} searches typed)`,
        tone: verdict === "Met" ? "good" : "danger",
      });
      expect([groups.todayText, groups.statusLabel]).toEqual([
        `${part.toLocaleString("en-US")} of ${whole.toLocaleString("en-US")} groups kept (${share})`,
        verdict,
      ]);
    }
  });

  it("leaves no date on a row and no issue number in a bar", () => {
    expect(PROGRAM_ROWS.filter((r) => r.expectedDate !== null)).toEqual([]);
    expect(PROGRAM_ROWS.filter((r) => /#\d/.test(r.bar))).toEqual([]);
  });

  it("distinguishes loading and read failures ('loading' / 'could not be read') from 'not measured yet'", () => {
    const failedRows = buildAdminEvalRows({
      forward: { status: "unavailable" },
      dashboard: null,
      latency: null,
      guessSummary: null,
      searchGrades: { status: "unavailable", reason: "error" },
      groupingGrades: { status: "unavailable", reason: "error" },
      scoreboard: null,
      reviewerResults: null,
      reviewerStudy: null,
      watchers: null,
    });
    for (const liveId of ["comes-true", "search-finds-it", "guessing-game", "sets-hold-together"]) {
      const row = failedRows.find((r) => r.id === liveId);
      expect(row?.status).toBe("unmeasured");
      expect(row?.statusLabel).toBe("Could not be read");
      expect(row?.todayText).toBe("could not be read");
      expect(row?.breakdown).toBeUndefined();
    }
    expect(failedRows.find((r) => r.id === "pages-open-fast")?.todayText)
      .toContain("3.6% (7,233 of 202,521) over 7 nights");
    expect(failedRows.find((r) => r.id === "at-least-once")?.todayText)
      .toBe("1,309 of 1,411 shown before tip-off");
    // A read that worked and holds no grades yet is not a failure to read.
    const noGrades = buildAdminEvalRows({
      forward: { status: "unavailable" },
      searchGrades: { status: "unavailable", reason: "incomplete" },
      groupingGrades: { status: "unavailable", reason: "incomplete" },
    });
    for (const id of ["search-finds-it", "sets-hold-together"]) {
      expect(noGrades.find((r) => r.id === id)?.todayText).toBe("not measured yet");
    }

    // Rendered <AdminEvalsStrip> under SWR error state
    useSWRMock.mockImplementation(() => ({
      data: undefined,
      error: new Error("500"),
      isLoading: false,
    }));
    const errorHtml = renderToStaticMarkup(
      <AdminEvalsStrip dashboardData={null} dashboardError={true} secret="test-secret" />
    );
    const speedErrIdx = errorHtml.indexOf('data-eval-row="pages-open-fast"');
    const speedErrEnd = errorHtml.indexOf("</tr>", speedErrIdx);
    expect(errorHtml.slice(speedErrIdx, speedErrEnd)).toContain("3.6% (7,233 of 202,521) over 7 nights");
    expect(errorHtml.slice(speedErrIdx, speedErrEnd)).not.toContain("not measured yet");

    const searchErrIdx = errorHtml.indexOf('data-eval-row="search-finds-it"');
    const searchErrEnd = errorHtml.indexOf("</tr>", searchErrIdx);
    expect(errorHtml.slice(searchErrIdx, searchErrEnd)).toContain("could not be read");
    expect(errorHtml.slice(searchErrIdx, searchErrEnd)).not.toContain("not measured yet");

    const guessErrIdx = errorHtml.indexOf('data-eval-row="guessing-game"');
    const guessErrEnd = errorHtml.indexOf("</tr>", guessErrIdx);
    expect(errorHtml.slice(guessErrIdx, guessErrEnd)).toContain("could not be read");
    expect(errorHtml.slice(guessErrIdx, guessErrEnd)).not.toContain("not measured yet");

    // Rendered <AdminEvalsStrip> under SWR loading state
    useForwardRecordMock.mockReturnValue({ status: "loading" });
    useSWRMock.mockImplementation(() => ({
      data: undefined,
      error: undefined,
      isLoading: true,
    }));
    const loadingHtml = renderToStaticMarkup(
      <AdminEvalsStrip dashboardData={null} dashboardLoading={true} secret="test-secret" />
    );
    const guessLoadIdx = loadingHtml.indexOf('data-eval-row="guessing-game"');
    const guessLoadEnd = loadingHtml.indexOf("</tr>", guessLoadIdx);
    expect(loadingHtml.slice(guessLoadIdx, guessLoadEnd)).toContain("loading");
    expect(loadingHtml.slice(guessLoadIdx, guessLoadEnd)).not.toContain("not measured yet");
  });

  it("avoids disallowed shorthand and jargon across PROGRAM_ROWS and rendered output", () => {
    const html = renderToStaticMarkup(
      <AdminEvalsStrip dashboardData={DASHBOARD_FIXTURE} secret="test-secret" />
    );
    const forbidden = /\b(cohorts?|stale|dark|questions?|pts|10pt|7d)\b/i;
    for (const spec of PROGRAM_ROWS) {
      expect(spec.promise).not.toMatch(forbidden);
      expect(spec.bar).not.toMatch(forbidden);
      if (spec.plannedSummary) expect(spec.plannedSummary).not.toMatch(forbidden);
    }
    expect(html.replace(/<[^>]+>/g, " ")).not.toMatch(forbidden);
    expect(html).not.toContain("Expected Not scheduled yet");
  });

  it("reports older committed readings separately instead of counting them as measured today", () => {
    // The day after the newest committed reading (speed, Dec 23), whatever day the suite runs on.
    jest.useFakeTimers({ now: new Date("2026-12-24T20:00:00Z") });
    useForwardRecordMock.mockReturnValue({ status: "unavailable" });
    useSWRMock.mockImplementation(() => ({
      data: undefined,
      error: new Error("unavailable"),
      isLoading: false,
    }));
    const html = renderToStaticMarkup(
      <AdminEvalsStrip dashboardData={null} dashboardError={true} secret="test-secret" />
    );
    expect(html).toContain("0 of 20 rows measured today, 3 older recorded");
    expect(html).not.toContain("3 of 20 rows measured today");
  });
});
