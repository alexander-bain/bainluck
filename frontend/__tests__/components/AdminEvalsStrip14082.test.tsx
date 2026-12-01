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
import AdminEvalsStrip from "@/components/admin/AdminEvalsStrip";
import { useForwardRecord } from "@/components/evals/useForwardRecord";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";
import { forwardRecordView } from "@/lib/evals/forwardRecord";
import {
  buildAdminEvalRows,
  type AdminDashboardCoverageInput,
  type AdminLatencyStatsInput,
  type GuessEvalSummaryInput,
} from "@/lib/evals/programRows";
import { loadReviewerResults } from "@/lib/evals/reviewerResults";
import { loadReviewerStudy } from "@/lib/evals/reviewerStudy";
import { loadScoreboard } from "@/lib/evals/scoreboard";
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
  finished_games_7d: 30,
  boards_with_two_or_more_7d: 7,
  total_boards_7d: 17,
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

describe("AdminEvalsStrip (#14082)", () => {
  beforeEach(() => {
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
    expect(html).toContain("When we say 70%, it happens about 70% of the time");
    expect(html).toContain('href="#source-coverage"');
    expect(html).toContain("30 finished games");
    expect(html).toContain("+3 vs yesterday");
    expect(html).toContain("#14073");
    expect(html).toContain("Expected Not scheduled yet");

    // Extract the search row HTML chunk and confirm it says not measured yet and has NO toggle button
    const searchStart = html.indexOf('data-eval-row="search-finds-it"');
    const searchEnd = html.indexOf("</tr>", searchStart);
    const searchRowHtml = html.slice(searchStart, searchEnd);
    expect(searchRowHtml).toContain("not measured yet");
    expect(searchRowHtml).not.toContain("<button");
  });

  it("computes calibration, source coverage, code checks, speed, /guess breakdowns, and withhold rules accurately", () => {
    const study = loadReviewerStudy();
    const rows = buildAdminEvalRows({
      forward: { status: "ready", view: forwardRecordView(calibrationFixture()) },
      dashboard: DASHBOARD_FIXTURE,
      latency: LATENCY_FIXTURE,
      guessSummary: GUESS_FIXTURE,
      scoreboard: loadScoreboard(),
      reviewerStudy: study,
      reviewerResults: loadReviewerResults(study),
      watchers: loadWatchers(),
    });

    const cal = rows.find((r) => r.id === "comes-true");
    expect(cal?.status).toBe("met");
    expect(cal?.breakdown?.items.length).toBeGreaterThan(0);

    const cov = rows.find((r) => r.id === "at-least-once");
    expect(cov?.status).toBe("missed");
    expect(cov?.breakdown?.summary).toContain("1/2 active sports");

    const speed = rows.find((r) => r.id === "pages-open-fast");
    expect(speed?.status).toBe("met");
    expect(speed?.todayText).toContain("feed p95 820 ms");

    const guess = rows.find((r) => r.id === "guessing-game");
    expect(guess?.status).toBe("met");
    expect(guess?.sincePriorDay).toBe("+3 vs yesterday");
    const labels = guess?.breakdown?.items.map((i) => i.label) ?? [];
    expect(labels).toContain("share of guesses within 10 points");
    expect(labels).toContain("same nickname, next day");

    // Unmeasured rows MUST NOT have breakdowns (Done when #4)
    for (const unmeasuredId of [
      "search-finds-it",
      "only-once",
      "biggest-first",
      "discover-mix",
      "numbers-fresh",
      "combined-probability",
    ]) {
      const row = rows.find((r) => r.id === unmeasuredId);
      expect(row?.status).toBe("unmeasured");
      expect(row?.breakdown).toBeUndefined();
    }
  });

  it("handles unavailable endpoints cleanly with zero fabricated numbers", () => {
    const rows = buildAdminEvalRows({
      forward: { status: "unavailable" },
      dashboard: null,
      latency: null,
      guessSummary: null,
      scoreboard: null,
      reviewerResults: null,
      reviewerStudy: null,
      watchers: null,
    });
    for (const row of rows) {
      expect(row.status).toBe("unmeasured");
      expect(row.todayText).toContain("not measured yet");
      expect(row.breakdown).toBeUndefined();
    }
  });
});
