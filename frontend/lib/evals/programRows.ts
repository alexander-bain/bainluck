/**
 * Shared eval program row registry for `/admin` strip and `/evals` top (#14082, #14083).
 *
 * Single source of truth for the promises, target bars, issue numbers, expected
 * dates, `510: A` calibration-first ordering, `511: A` planned-row summaries,
 * `512: A` speed bars, and honest row evaluation rules.
 */

import type { ForwardRecordView } from "@/lib/evals/forwardRecord";
import { GAP_TARGETS } from "@/lib/evals/gaps";
import { reviewerTally, type ReviewerResults } from "@/lib/evals/reviewerResults";
import type { ReviewerStudy } from "@/lib/evals/reviewerStudy";
import { recordedDate, type Scoreboard } from "@/lib/evals/scoreboard";
import { compactOutcomeCount } from "@/lib/calibrationProofFigures";
import { pacificDayLabel } from "@/lib/evals/truth";
import { watcherHealth, type WatcherList } from "@/lib/evals/watchers";

export type ProgramRowId =
  | "comes-true"
  | "at-least-once"
  | "code-checks"
  | "pages-open-fast"
  | "search-finds-it"
  | "guessing-game"
  | "only-once"
  | "biggest-first"
  | "discover-mix"
  | "numbers-fresh"
  | "combined-probability"
  | "one-number-everywhere"
  | "settled-means-settled"
  | "sets-hold-together"
  | "props-as-story"
  | "words-on-page"
  | "right-picture"
  | "chart-covers-life"
  | "cu-facts";

export interface ProgramRowSpec {
  id: ProgramRowId;
  /** Reader-facing promise from "What Bain Luck has to be good at, and how we know". */
  promise: string;
  /** Target bar against which today's number is judged. */
  bar: string;
  /** Primary GitHub issue number tracking this eval row. */
  issue: number;
  /** Rough expected date (`YYYY-MM-DD`) when known, or `null` when not scheduled yet. */
  expectedDate: string | null;
  /** Exact 1-line plan sentence for unmeasured rows shown on `/evals` (511: A). */
  plannedSummary?: string;
  /** True for the five planned rows surfaced immediately under measured rows on `/evals` (511: A). */
  plannedOnEvals?: boolean;
  /** Optional anchor link on `/admin` to the full breakdown panel already on the page. */
  adminSectionHref?: string;
}

const TARGETS = GAP_TARGETS.gaps;

function issueHref(issue: number): string {
  return `https://github.com/alexander-bain/bainluck/issues/${issue}`;
}

export function formatExpectedDate(isoDate: string | null): string {
  if (!isoDate) return "Not scheduled yet";
  const label = pacificDayLabel(`${isoDate}T12:00:00Z`);
  return label ?? isoDate;
}

export function formatMeasuredStamp(isoOrDay: string | null | undefined): string {
  if (!isoOrDay) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(isoOrDay)) {
    return pacificDayLabel(`${isoOrDay}T12:00:00Z`) ?? isoOrDay;
  }
  const day = pacificDayLabel(isoOrDay);
  if (day) return day;
  return isoOrDay;
}

/**
 * Canonical order led by calibration (510: A), then the draft's top group,
 * `/guess` (#12619), the five `511: A` planned rows, and remaining #14083 rows.
 */
export const PROGRAM_ROWS: readonly ProgramRowSpec[] = [
  {
    id: "comes-true",
    promise: "When we say 70%, it happens about 70% of the time",
    bar: "Average error at or below 2.0 points across graded cohorts",
    issue: 12108,
    expectedDate: "2026-12-07",
  },
  {
    id: "at-least-once",
    promise: "Everything our sources list appears on Bain Luck",
    bar: "Every active sport shows Odds API, prediction, and sportsbook coverage",
    issue: 14070,
    expectedDate: "2026-12-07",
    adminSectionHref: "#source-coverage",
  },
  {
    id: "code-checks",
    promise: "Code is checked before it reaches you",
    bar: "Tests catch every planted breakage and every watcher reports",
    issue: TARGETS["code-reviewer"]?.issue ?? 12515,
    expectedDate: TARGETS["code-reviewer"]?.target ?? "2026-12-04",
  },
  {
    id: "pages-open-fast",
    promise: "Pages open fast",
    bar: "At most 5% of reads over 2 seconds, then 1% (512: A)",
    issue: 14074,
    expectedDate: null,
  },
  {
    id: "search-finds-it",
    promise: "Search finds what you typed, and finds it first",
    bar: "Fixed query set returns the expected entity in slot 1",
    issue: 14073,
    expectedDate: null,
  },
  {
    id: "guessing-game",
    promise: "People finish the daily guessing game at /guess and come back",
    bar: "Track 7d finished games on boards, 2+ boards, 10pt guess spread, next-day floor",
    issue: 12619,
    expectedDate: "2026-12-07",
  },
  {
    id: "only-once",
    promise: "Each thing appears only once",
    bar: "Zero duplicate fixtures and zero cross-game mixes",
    issue: TARGETS["matching-audit"]?.issue ?? 12516,
    expectedDate: TARGETS["matching-audit"]?.target ?? "2026-12-23",
    plannedSummary: "Two counts: one thing shown twice, and two different things shown as one",
    plannedOnEvals: true,
  },
  {
    id: "biggest-first",
    promise: "The biggest thing comes first",
    bar: "90%+ agreement with a person's blind pick on 100 frozen pairs",
    issue: 11937,
    expectedDate: "2026-12-04",
    plannedSummary: "How often our order agrees with a person's blind pick, on 100 frozen pairs",
    plannedOnEvals: true,
  },
  {
    id: "discover-mix",
    promise: "Discover is not all one thing",
    bar: "Balanced mix by topic, form and source in the top 10 with zero stale items",
    issue: 14075,
    expectedDate: "2026-12-11",
    plannedSummary: "Kinds of card in the first ten, and a blind sample graded keep, fix or drop",
    plannedOnEvals: true,
  },
  {
    id: "numbers-fresh",
    promise: "The numbers are fresh",
    bar: "Displayed probabilities match each source's latest update",
    issue: 14076,
    expectedDate: "2026-12-11",
    plannedSummary: "How old the number on a page is, against its source's own latest",
    plannedOnEvals: true,
  },
  {
    id: "combined-probability",
    promise: "The combined number on each card beats any single source",
    bar: "Lower average error than any individual source alone",
    issue: TARGETS["combined-probability"]?.issue ?? 11850,
    expectedDate: TARGETS["combined-probability"]?.target ?? "2026-12-21",
    plannedSummary: "Is it closer to what happened than any one source alone?",
    plannedOnEvals: true,
  },
  {
    id: "one-number-everywhere",
    promise: "One number everywhere across cards, headers, charts and search",
    bar: "0% mismatch across surfaces for sampled games and markets",
    issue: 14071,
    expectedDate: null,
  },
  {
    id: "settled-means-settled",
    promise: "Settled means settled when a game or market ends",
    bar: "Accurate result across every part of the page soon after finish",
    issue: 14072,
    expectedDate: null,
  },
  {
    id: "sets-hold-together",
    promise: "Sets and groups hold together without strays",
    bar: "Every outcome on a board belongs to the same question frame",
    issue: 14077,
    expectedDate: null,
  },
  {
    id: "props-as-story",
    promise: "Props tell the story and grade accurately",
    bar: "Graded props match official box scores and highlight the key story",
    issue: 14078,
    expectedDate: null,
  },
  {
    id: "words-on-page",
    promise: "The words on the page read like plain English",
    bar: "Zero jargon or misleading phrasing in sampled cards and titles",
    issue: 14079,
    expectedDate: null,
  },
  {
    id: "right-picture",
    promise: "Every card carries the right team, league or topic image",
    bar: "Zero wrong or mismatched team/subject images",
    issue: 14080,
    expectedDate: null,
  },
  {
    id: "chart-covers-life",
    promise: "Charts cover the full life of the market",
    bar: "Charts align cleanly with displayed openings, moves, and endpoints",
    issue: 14081,
    expectedDate: null,
  },
  {
    id: "cu-facts",
    promise: "Content understanding: we know what every card is about",
    bar: "Two-rater fact agreement and scorecard on the sealed set",
    issue: TARGETS["cu-fact-labels"]?.issue ?? 13900,
    expectedDate: TARGETS["cu-fact-labels"]?.target ?? "2026-12-11",
  },
] as const;

export interface BreakdownItem {
  label: string;
  value: string;
  note?: string;
  tone?: "good" | "warning" | "danger" | "neutral";
}

export interface EvalRowBreakdown {
  summary: string;
  items: BreakdownItem[];
  footnote?: string;
}

export type EvalRowStatus = "met" | "missed" | "unmeasured";

export interface AdminEvalRowView {
  id: ProgramRowId;
  promise: string;
  bar: string;
  todayText: string;
  status: EvalRowStatus;
  statusLabel: "Met" | "Missed" | "Not measured yet";
  lastMeasured: string;
  sincePriorDay: string;
  sinceLastWeek: string;
  issue: number;
  issueUrl: string;
  expectedDate: string | null;
  expectedLabel: string;
  adminSectionHref?: string;
  breakdown?: EvalRowBreakdown;
}

export interface AdminDashboardCoverageInput {
  generated_at?: string;
  source_coverage?: {
    sport: string;
    total: number;
    live: number;
    odds_api: number;
    espn: number;
    statpal: number;
    espn_wp: number;
    model: number;
    mlb: number;
    kalshi: number;
    polymarket: number;
  }[];
  futures_coverage?: {
    sport: string;
    total_markets: number;
    odds_api: number;
    kalshi: number;
    polymarket: number;
    datagolf: number;
  }[];
}

export interface AdminLatencyStatsInput {
  generated_at?: string;
  window?: string;
  window_minutes?: number;
  endpoints?: {
    endpoint: string;
    samples: number;
    p50_ms: number | null;
    p95_ms: number | null;
    p99_ms: number | null;
    max_ms: number | null;
    no_samples_in_window?: boolean;
  }[];
}

export interface GuessEvalSummaryInput {
  generated_at?: string;
  window_days: number;
  start_day: string;
  end_day: string;
  per_day: {
    day: string;
    finished_games_joined_board: number;
    boards_with_two_or_more: number;
    total_boards: number;
  }[];
  today: {
    day: string;
    finished_games_joined_board: number;
    boards_with_two_or_more: number;
    total_boards: number;
  };
  yesterday: {
    day: string;
    finished_games_joined_board: number;
    boards_with_two_or_more: number;
    total_boards: number;
  } | null;
  finished_games_7d: number;
  boards_with_two_or_more_7d: number;
  total_boards_7d: number;
  within_10_points: {
    label: string;
    share: number | null;
    within_10_count: number;
    evaluable_guesses: number;
    frozen_set_carries_answers: boolean;
    note: string;
  };
  step_times: {
    sample_entries: number;
    median_total_seconds: number | null;
    step_medians_seconds: (number | null)[];
  };
  same_nickname_next_day: {
    label: string;
    count: number;
    prior_day_pairs: number;
    share: number | null;
    note: string;
  };
  cannot_count_note?: string;
}

export interface BuildAdminEvalsInput {
  forward: { status: "loading" | "ready" | "unavailable"; view?: ForwardRecordView };
  dashboard?: AdminDashboardCoverageInput | null;
  latency?: AdminLatencyStatsInput | null;
  guessSummary?: GuessEvalSummaryInput | null;
  scoreboard?: Scoreboard | null;
  reviewerResults?: ReviewerResults | null;
  reviewerStudy?: ReviewerStudy | null;
  watchers?: WatcherList | null;
}

const CALIBRATION_BAR_PP = 2.0;

function unmeasuredRow(
  spec: ProgramRowSpec,
  reason?: string
): AdminEvalRowView {
  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: reason ? `not measured yet (${reason})` : "not measured yet",
    status: "unmeasured",
    statusLabel: "Not measured yet",
    lastMeasured: "—",
    sincePriorDay: "—",
    sinceLastWeek: "—",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    adminSectionHref: spec.adminSectionHref,
  };
}

function buildCalibrationRow(
  spec: ProgramRowSpec,
  forward: BuildAdminEvalsInput["forward"]
): AdminEvalRowView {
  if (forward.status !== "ready" || !forward.view?.proof) {
    return unmeasuredRow(
      spec,
      forward.status === "loading" ? "loading live record" : "unavailable"
    );
  }
  const { proof, generatedAt, categories, categorySlices } = forward.view;
  const barPp = categories?.barPp ?? CALIBRATION_BAR_PP;
  const met = proof.errorPp <= barPp;
  const items: BreakdownItem[] = categorySlices.map((slice) => ({
    label: slice.label,
    value: `${slice.missText} pts off (${compactOutcomeCount(slice.outcomes)} outcomes)`,
    tone:
      slice.status === "at_bar"
        ? "good"
        : slice.status === "over_bar"
          ? "danger"
          : "warning",
    note:
      slice.status === "over_bar"
        ? `Above ${barPp.toFixed(1)} pt bar (+/- ${slice.uncertaintyText})`
        : slice.status === "uncertain"
          ? `Too few outcomes (+/- ${slice.uncertaintyText})`
          : slice.status === "partly_ungraded"
            ? "Includes partly ungraded outcomes"
            : undefined,
  }));

  return {
    id: spec.id,
    promise: spec.promise,
    bar: `<= ${barPp.toFixed(1)} pts off`,
    todayText: `${proof.errorText} pts off across ${compactOutcomeCount(proof.outcomes)} outcomes`,
    status: met ? "met" : "missed",
    statusLabel: met ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(generatedAt),
    sincePriorDay: "Not saved yet",
    sinceLastWeek: "Not saved yet",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    breakdown:
      items.length > 0
        ? {
            summary: `${categories?.atBar ?? 0}/${categories?.total ?? items.length} categories at or below ${barPp.toFixed(1)} pts`,
            items,
          }
        : undefined,
  };
}

function buildSourceCoverageRow(
  spec: ProgramRowSpec,
  dashboard: AdminDashboardCoverageInput | null | undefined
): AdminEvalRowView {
  const sc = dashboard?.source_coverage;
  if (!sc || sc.length === 0) {
    return unmeasuredRow(spec);
  }
  const activeSports = sc.filter((s) => s.total > 0);
  const darkOddsSports = activeSports.filter((s) => s.odds_api === 0);
  const totalEvents = activeSports.reduce((acc, s) => acc + s.total, 0);
  const totalFutures = (dashboard?.futures_coverage ?? []).reduce(
    (acc, f) => acc + (f.total_markets || 0),
    0
  );
  const met = darkOddsSports.length === 0 && activeSports.length > 0;
  const items: BreakdownItem[] = activeSports.map((s) => ({
    label: s.sport,
    value: `${s.total} events (${s.live} live) · Odds API ${s.odds_api}, ESPN ${s.espn}, Kalshi ${s.kalshi}, Poly ${s.polymarket}`,
    tone: s.odds_api === 0 ? "danger" : s.kalshi === 0 && s.polymarket === 0 ? "warning" : "good",
    note: s.odds_api === 0 ? "0 Odds API events covered" : undefined,
  }));

  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: `${activeSports.length} sports · ${totalEvents} events · ${totalFutures} futures (${darkOddsSports.length} dark Odds API)`,
    status: met ? "met" : "missed",
    statusLabel: met ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(dashboard?.generated_at),
    sincePriorDay: "Not saved yet",
    sinceLastWeek: "Not saved yet",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    adminSectionHref: spec.adminSectionHref,
    breakdown: {
      summary: `${activeSports.length - darkOddsSports.length}/${activeSports.length} active sports with Odds API coverage`,
      items,
    },
  };
}

function buildCodeChecksRow(
  spec: ProgramRowSpec,
  scoreboard: Scoreboard | null | undefined,
  reviewerResults: ReviewerResults | null | undefined,
  reviewerStudy: ReviewerStudy | null | undefined,
  watchers: WatcherList | null | undefined
): AdminEvalRowView {
  if (!scoreboard && !watchers) {
    return unmeasuredRow(spec);
  }
  const items: BreakdownItem[] = [];
  let failingWatchers = 0;
  let stoppedWatchers = 0;
  let biteMisses = 0;

  if (scoreboard) {
    biteMisses = scoreboard.bite.total - scoreboard.bite.caught;
    items.push({
      label: "Planted breakages caught",
      value: `${scoreboard.bite.caught} / ${scoreboard.bite.total}`,
      tone: biteMisses === 0 ? "good" : "danger",
      note: `${scoreboard.bite.realCode} of ${scoreboard.bite.total} exercise live site code`,
    });
    items.push({
      label: "Golden matching pairs",
      value: `${scoreboard.golden.passing} / ${scoreboard.golden.total} passing`,
      tone: scoreboard.golden.passing === scoreboard.golden.total ? "good" : "warning",
    });
  }
  if (reviewerResults && reviewerStudy) {
    const tally = reviewerTally(reviewerResults, reviewerStudy);
    const totalReviewed = tally.mistakes.reviewed + tally.harmless.reviewed;
    items.push({
      label: "AI reviewer study",
      value: `${tally.mistakes.right}/${tally.mistakes.reviewed || tally.mistakes.planned} planted caught`,
      tone: totalReviewed === 0 ? "neutral" : tally.mistakes.wrong > 0 ? "danger" : "good",
      note: `${tally.harmless.right}/${tally.harmless.reviewed} harmless passed`,
    });
  }
  if (watchers) {
    const health = watcherHealth(watchers);
    failingWatchers = health.stopped;
    stoppedWatchers = health.unknown;
    items.push({
      label: "Live site watchers",
      value: `${health.working} / ${health.total} reporting`,
      tone: health.stopped > 0 ? "danger" : health.unknown > 0 ? "warning" : "good",
      note: `${health.foundProblems} filing issues · ${health.stopped} stopped · ${health.unknown} unknown`,
    });
  }

  const met = biteMisses === 0 && failingWatchers === 0 && stoppedWatchers === 0;
  const dateStamp =
    watchers?.reviewedAt ?? (scoreboard ? recordedDate(scoreboard.recordedAtPt) : null);

  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: scoreboard
      ? `${scoreboard.bite.caught}/${scoreboard.bite.total} breakages caught · ${watchers ? `${watcherHealth(watchers).working}/${watcherHealth(watchers).total} watchers` : "recorded"}`
      : `${watcherHealth(watchers!).working}/${watcherHealth(watchers!).total} watchers reporting`,
    status: met ? "met" : "missed",
    statusLabel: met ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(dateStamp),
    sincePriorDay: "Not saved yet",
    sinceLastWeek: "Not saved yet",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    breakdown: {
      summary: "Committed test scoreboard, AI reviewer study, and site watchers",
      items,
    },
  };
}

const KEY_LATENCY_ENDPOINTS = ["/api/feed", "/api/events/search", "/api/events"] as const;

function buildSpeedRow(
  spec: ProgramRowSpec,
  latency: AdminLatencyStatsInput | null | undefined
): AdminEvalRowView {
  const endpoints = latency?.endpoints ?? [];
  const measurable = endpoints.filter(
    (ep) => !ep.no_samples_in_window && (ep.p95_ms !== null || ep.max_ms !== null)
  );
  if (measurable.length === 0) {
    return unmeasuredRow(spec);
  }
  const keyRows = KEY_LATENCY_ENDPOINTS.map((path) =>
    measurable.find((ep) => ep.endpoint === path)
  ).filter((row): row is NonNullable<typeof row> => Boolean(row));
  const focusRows = keyRows.length > 0 ? keyRows : measurable.slice(0, 4);
  const withP95 = focusRows.filter((r) => r.p95_ms !== null);
  if (withP95.length === 0) {
    return unmeasuredRow(spec, "too few 60m samples for p95");
  }
  const worstP95 = Math.max(...withP95.map((r) => r.p95_ms ?? 0));
  const met = worstP95 <= 2000;
  const summaryParts = withP95
    .slice(0, 3)
    .map((r) => `${r.endpoint.replace("/api/", "")} p95 ${Math.round(r.p95_ms ?? 0)} ms`);

  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: `60m sample: ${summaryParts.join(" · ")}`,
    status: met ? "met" : "missed",
    statusLabel: met ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(latency?.generated_at),
    sincePriorDay: "Not saved yet",
    sinceLastWeek: "Not saved yet",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    breakdown: {
      summary: `Last ${latency?.window_minutes ?? 60}m sampled endpoints (p95 <= 2000 ms aligns with 5% over 2s bar)`,
      items: measurable.slice(0, 8).map((ep) => ({
        label: ep.endpoint,
        value:
          ep.p95_ms !== null
            ? `p95 ${Math.round(ep.p95_ms)} ms · p50 ${ep.p50_ms != null ? Math.round(ep.p50_ms) : "—"} ms (n=${ep.samples})`
            : `max ${ep.max_ms != null ? Math.round(ep.max_ms) : "—"} ms (n=${ep.samples}, p95 needs 20+)`,
        tone: ep.p95_ms == null ? "neutral" : ep.p95_ms <= 2000 ? "good" : "danger",
      })),
    },
  };
}

function formatDayDelta(todayVal: number, yesterdayVal: number | undefined): string {
  if (yesterdayVal === undefined) return "Not saved yet";
  const delta = todayVal - yesterdayVal;
  if (delta === 0) return "0 vs yesterday";
  return delta > 0 ? `+${delta} vs yesterday` : `${delta} vs yesterday`;
}

function buildGuessRow(
  spec: ProgramRowSpec,
  guess: GuessEvalSummaryInput | null | undefined
): AdminEvalRowView {
  if (!guess) {
    return unmeasuredRow(spec);
  }
  const w10 = guess.within_10_points;
  const w10Text =
    w10.share !== null
      ? `${Math.round(w10.share * 100)}% (${w10.within_10_count}/${w10.evaluable_guesses})`
      : w10.note;
  const repeat = guess.same_nickname_next_day;
  const repeatText =
    repeat.share !== null
      ? `${repeat.count} of ${repeat.prior_day_pairs} (${Math.round(repeat.share * 100)}%)`
      : `${repeat.count} (${repeat.prior_day_pairs} prior day entries)`;

  const items: BreakdownItem[] = [
    ...guess.per_day.map((d) => ({
      label: d.day,
      value: `${d.finished_games_joined_board} finished games on boards · ${d.boards_with_two_or_more} boards 2+ (${d.total_boards} total)`,
      tone: "neutral" as const,
    })),
    {
      label: "share of guesses within 10 points",
      value: w10Text,
      tone: w10.share === null ? "neutral" : "good",
      note: w10.frozen_set_carries_answers
        ? "Evaluated on frozen percentage-slider cards (chance & duo)"
        : w10.note,
    },
    {
      label: "same nickname, next day",
      value: repeatText,
      tone: "neutral",
      note: repeat.note,
    },
    {
      label: "Median completion time",
      value:
        guess.step_times.median_total_seconds !== null
          ? `${guess.step_times.median_total_seconds}s across ${guess.step_times.sample_entries} finished games`
          : "No finished step times yet",
      tone: "neutral",
    },
  ];

  const hasActivity = guess.finished_games_7d > 0;
  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: `7d: ${guess.finished_games_7d} finished games · ${guess.boards_with_two_or_more_7d} boards 2+ (today ${guess.today.finished_games_joined_board})`,
    status: hasActivity ? "met" : "missed",
    statusLabel: hasActivity ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(guess.generated_at ?? guess.end_day),
    sincePriorDay: formatDayDelta(
      guess.today.finished_games_joined_board,
      guess.yesterday?.finished_games_joined_board
    ),
    sinceLastWeek: "Not saved yet",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    breakdown: {
      summary: `Per-day board counts (${guess.start_day} to ${guess.end_day}), 10pt guess spread, and same-nickname floor`,
      items,
      footnote: guess.cannot_count_note,
    },
  };
}

export function buildAdminEvalRows(input: BuildAdminEvalsInput): AdminEvalRowView[] {
  return PROGRAM_ROWS.map((spec) => {
    switch (spec.id) {
      case "comes-true":
        return buildCalibrationRow(spec, input.forward);
      case "at-least-once":
        return buildSourceCoverageRow(spec, input.dashboard);
      case "code-checks":
        return buildCodeChecksRow(
          spec,
          input.scoreboard,
          input.reviewerResults,
          input.reviewerStudy,
          input.watchers
        );
      case "pages-open-fast":
        return buildSpeedRow(spec, input.latency);
      case "guessing-game":
        return buildGuessRow(spec, input.guessSummary);
      default:
        return unmeasuredRow(spec);
    }
  });
}
