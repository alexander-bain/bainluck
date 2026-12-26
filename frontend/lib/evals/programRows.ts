/**
 * Shared eval program row registry for `/admin` strip and `/evals` top (#14082, #14083).
 *
 * Single source of truth for the promises, target bars, issue numbers, expected
 * dates, `510: A` calibration-first ordering, `511: A` planned-row summaries,
 * `512: A` speed bars, and honest row evaluation rules.
 */

import type { EvalsGroupingsSummary, EvalsSearchSummary } from "@/lib/api";
import { GROUPS_KEPT_BAR_PCT, SEARCH_RIGHT_FIRST_BAR_PCT, gradeShare, type BarGrade } from "@/lib/evals/bars";
import type { ForwardRecordView } from "@/lib/evals/forwardRecord";
import { gapOwner, type GapTargetId } from "@/lib/evals/gaps";
import { reviewerTally, type ReviewerResults } from "@/lib/evals/reviewerResults";
import type { ReviewerStudy } from "@/lib/evals/reviewerStudy";
import { SCOREBOARD_UNREGISTERED_DATE, recordedDate, type Scoreboard } from "@/lib/evals/scoreboard";
import type { SiblingFamilyExam } from "@/lib/evals/siblingFamilyExam";
import { KALSHI_NBA_COVERAGE } from "@/lib/evals/sourceCoverage";
import { DISCOVER_MIX_OBSERVATION, STORED_AGE_OBSERVATION } from "@/lib/evals/observations572";
import { oneEveningText } from "@/lib/evals/oneEvening";
import { SPEED_LOG_SAMPLE } from "@/lib/evals/speed";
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
  | "judge-earns-job"
  | "cu-facts";

export interface ProgramRowSpec {
  id: ProgramRowId;
  /** Reader-facing promise from "What Bain Luck has to be good at, and how we know". */
  promise: string;
  /** Target bar against which today's number is judged. */
  bar: string;
  /**
   * The issue that holds this row's reading, or, while there is none, the open
   * issue that owns getting one.
   */
  issue: number;
  /** Rough expected date (`YYYY-MM-DD`) when known, or `null` when not scheduled yet. */
  expectedDate: string | null;
  /** Exact 1-line plan sentence for unmeasured rows shown on `/evals` (511: A). */
  plannedSummary?: string;
  /** True for the five planned rows surfaced immediately under measured rows on `/evals` (511: A). */
  plannedOnEvals?: boolean;
  /** Optional anchor link on `/admin` to the full breakdown panel already on the page. */
  adminSectionHref?: string;
  /** Optional anchor label on `/admin`. */
  adminSectionLabel?: string;
}

/** The owner and date a row takes from `gap-targets.json`, as the public list does. */
function owner(id: GapTargetId): Pick<ProgramRowSpec, "issue" | "expectedDate"> {
  const { issue, target } = gapOwner(id);
  return { issue, expectedDate: target };
}

function issueHref(issue: number): string {
  return `https://github.com/alexander-bain/bainluck/issues/${issue}`;
}

export function formatExpectedDate(isoDate: string | null): string {
  if (!isoDate) return "Not scheduled yet";
  const label = pacificDayLabel(`${isoDate}T12:00:00Z`);
  return label ?? isoDate;
}

export function pacificIsoDay(dateOrIso: Date | string | null | undefined): string | null {
  if (!dateOrIso) return null;
  if (typeof dateOrIso === "string") {
    const trimmed = dateOrIso.trim();
    if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return trimmed;
    const parsed = new Date(trimmed);
    if (Number.isNaN(parsed.getTime())) return null;
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/Los_Angeles",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(parsed);
  }
  if (Number.isNaN(dateOrIso.getTime())) return null;
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(dateOrIso);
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
    bar: "Average error at or below 2.0 points across finished groups",
    issue: 12108,
    expectedDate: null,
  },
  {
    id: "at-least-once",
    promise: "Everything our sources list appears on Bain Luck",
    bar: "Every non-crypto game and market a source lists is listed, held, and shown",
    ...owner("at-least-once"),
    adminSectionHref: "#source-coverage",
    adminSectionLabel: "Source table below",
  },
  {
    id: "code-checks",
    promise: "Code is checked before it reaches you",
    bar: "Tests catch every planted breakage and every watcher reports",
    issue: 12515,
    expectedDate: null,
  },
  {
    id: "pages-open-fast",
    promise: "Pages open fast",
    bar: "At most 5% of all reads over 2 seconds across seven nights, then 1%",
    issue: 14074,
    expectedDate: null,
    adminSectionHref: "#latency-sample",
    adminSectionLabel: "60-minute sample below",
  },
  {
    id: "search-finds-it",
    promise: "Search finds what you typed, and finds it first",
    bar: "No bar set yet",
    issue: 14073,
    expectedDate: null,
  },
  {
    id: "guessing-game",
    promise: "People finish the daily guessing game at /guess and come back",
    bar: "No bar set yet",
    issue: 12619,
    expectedDate: null,
  },
  {
    id: "only-once",
    promise: "Each thing appears only once",
    bar: "Zero duplicate fixtures and zero cross-game mixes",
    ...owner("matching-audit"),
    plannedSummary: "Two counts: one thing shown twice, and two different things shown as one",
    plannedOnEvals: true,
  },
  {
    id: "biggest-first",
    promise: "The biggest thing comes first",
    bar: "90%+ agreement with a person's blind pick on 100 frozen pairs",
    ...owner("biggest-first"),
    plannedSummary: "How often our order agrees with a person's blind pick, on 100 frozen pairs",
    plannedOnEvals: true,
  },
  {
    id: "discover-mix",
    promise: "Discover is not all one thing",
    bar: "Balanced mix by topic, form and source in the top 10 with zero outdated items",
    ...owner("discover-mix"),
    plannedSummary: "Kinds of card in the first ten, and a blind sample graded keep, fix or drop",
    plannedOnEvals: true,
  },
  {
    id: "numbers-fresh",
    promise: "The numbers are fresh",
    bar: "Displayed probabilities match each source's latest update",
    ...owner("numbers-fresh"),
    plannedSummary: "How old the number on a page is, against its source's own latest",
    plannedOnEvals: true,
  },
  {
    id: "combined-probability",
    promise: "The combined number on each card beats any single source",
    bar: "Lower average error than any individual source alone",
    ...owner("combined-probability"),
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
    bar: "No bar set yet",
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
    id: "judge-earns-job",
    promise: "The checkers themselves: a judge earns its job",
    bar: "As good as a second person and catches planted faults",
    issue: 13906,
    expectedDate: null,
  },
  {
    id: "cu-facts",
    promise: "Content understanding: we know what every card is about",
    bar: "Two-rater fact agreement and scorecard on the sealed set",
    ...owner("cu-fact-labels"),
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

export type EvalRowStatus = "met" | "missed" | "no_bar" | "unmeasured";

export interface AdminEvalRowView {
  id: ProgramRowId;
  promise: string;
  bar: string;
  todayText: string;
  status: EvalRowStatus;
  statusLabel:
    | "Met"
    | "Missed"
    | "No bar set"
    | "Not measured yet"
    | "Loading"
    | "Could not be read";
  lastMeasured: string;
  measuredDate?: string | null;
  measuredToday?: boolean;
  sincePriorDay: string;
  sinceLastWeek: string;
  issue: number;
  issueUrl: string;
  expectedDate: string | null;
  expectedLabel: string;
  adminSectionHref?: string;
  adminSectionLabel?: string;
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
  finished_games_in_window: number;
  boards_with_two_or_more_in_window: number;
  total_boards_in_window: number;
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
  return_forecast_available?: boolean;
  return_forecast_error?: string | null;
  return_forecast_grades?: {
    days: {
      day: string;
      n_graded: number;
      actual_return_rate: number | null;
      plain_rate_pct: number | null;
      model_brier: number | null;
      plain_brier: number | null;
      model_beats_plain: boolean | null;
      trailing_14d_days: number;
      trailing_14d_model_brier: number | null;
      trailing_14d_plain_brier: number | null;
      model_behind_plain_14d: boolean;
    }[];
    latest_run: {
      day: string;
      status: string;
      model_name: string;
      plain_rate_pct: number | null;
      estimated_cost_usd: number;
      cap_usd: number;
    } | null;
    model_behind_plain_14d: boolean;
    daily_cap_usd: number;
    signed_in_players_today?: number;
    small_sample_threshold?: number;
    observed_bases?: Record<
      string,
      {
        key: string;
        n: number;
        returned: number;
        pct: number | null;
        margin_pct: number | null;
        sentence: string | null;
      }
    >;
  };
}

export interface FunnelDoorSummary {
  door: "G" | "S" | "E";
  totals: Record<string, number>;
  per_day: {
    day: string;
    counts: Record<string, number>;
  }[];
}

export interface FunnelCampaignSummary {
  campaign: string;
  totals: Record<string, number>;
  by_door?: Record<string, Record<string, number>>;
}

export interface FunnelSummaryInput {
  window_days: number;
  start_day: string;
  end_day: string;
  available: boolean;
  error?: string | null;
  steps: string[];
  doors: FunnelDoorSummary[];
  campaigns?: FunnelCampaignSummary[];
}

/**
 * A reading the page fetches when it opens (`useEvalsSearch`, `useEvalsGroupings`).
 * `incomplete` means the read worked and holds no grades yet, which is not a
 * failure to read.
 */
export type LiveReading<T> =
  | { status: "loading" }
  | { status: "unavailable"; reason?: "error" | "incomplete" }
  | { status: "ready"; data: T };

export interface BuildAdminEvalsInput {
  forward: { status: "loading" | "ready" | "unavailable"; view?: ForwardRecordView };
  dashboard?: AdminDashboardCoverageInput | null;
  dashboardStatus?: "loading" | "ready" | "unavailable";
  latency?: AdminLatencyStatsInput | null;
  latencyStatus?: "loading" | "ready" | "unavailable";
  guessSummary?: GuessEvalSummaryInput | null;
  guessStatus?: "loading" | "ready" | "unavailable";
  scoreboard?: Scoreboard | null;
  reviewerResults?: ReviewerResults | null;
  reviewerStudy?: ReviewerStudy | null;
  watchers?: WatcherList | null;
  searchGrades?: LiveReading<EvalsSearchSummary>;
  groupingGrades?: LiveReading<EvalsGroupingsSummary>;
  siblingExam?: SiblingFamilyExam | null;
  now?: Date;
}

const CALIBRATION_BAR_PP = 2.0;

function unmeasuredRow(
  spec: ProgramRowSpec,
  state: "unmeasured" | "loading" | "unavailable" = "unmeasured"
): AdminEvalRowView {
  const statusLabel =
    state === "loading"
      ? "Loading"
      : state === "unavailable"
        ? "Could not be read"
        : "Not measured yet";
  const todayText =
    state === "loading"
      ? "loading"
      : state === "unavailable"
        ? "could not be read"
        : "not measured yet";
  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText,
    status: "unmeasured",
    statusLabel,
    lastMeasured: "—",
    measuredDate: null,
    measuredToday: false,
    sincePriorDay: "—",
    sinceLastWeek: "—",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    adminSectionHref: spec.adminSectionHref,
    adminSectionLabel: spec.adminSectionLabel,
  };
}

function resolveReadStatus<T>(
  explicit: "loading" | "ready" | "unavailable" | undefined,
  data: T | null | undefined
): "loading" | "ready" | "unavailable" | "unmeasured" {
  if (explicit) return explicit;
  if (data === null) return "unavailable";
  if (data === undefined) return "unmeasured";
  return "ready";
}

function buildCalibrationRow(
  spec: ProgramRowSpec,
  forward: BuildAdminEvalsInput["forward"],
  todayPt: string | null
): AdminEvalRowView {
  if (forward.status === "loading") {
    return unmeasuredRow(spec, "loading");
  }
  if (forward.status !== "ready" || !forward.view?.proof) {
    return unmeasuredRow(spec, "unavailable");
  }
  const { proof, generatedAt, categories, categorySlices } = forward.view;
  const barPp = categories?.barPp ?? CALIBRATION_BAR_PP;
  const met = proof.errorPp <= barPp;
  const items: BreakdownItem[] = categorySlices.map((slice) => ({
    label: slice.label,
    value: `${slice.missText} points off (${compactOutcomeCount(slice.outcomes)} outcomes)`,
    tone:
      slice.status === "at_bar"
        ? "good"
        : slice.status === "over_bar"
          ? "danger"
          : "warning",
    note:
      slice.status === "over_bar"
        ? `Above ${barPp.toFixed(1)} point bar (+/- ${slice.uncertaintyText})`
        : slice.status === "uncertain"
          ? `Too few outcomes (+/- ${slice.uncertaintyText})`
          : slice.status === "partly_ungraded"
            ? "Includes partly ungraded outcomes"
            : undefined,
  }));

  const measuredDate = pacificIsoDay(generatedAt);
  return {
    id: spec.id,
    promise: spec.promise,
    bar: `<= ${barPp.toFixed(1)} points off`,
    todayText: `${proof.errorText} points off across ${compactOutcomeCount(proof.outcomes)} outcomes`,
    status: met ? "met" : "missed",
    statusLabel: met ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(generatedAt),
    measuredDate,
    measuredToday: Boolean(measuredDate && todayPt && measuredDate === todayPt),
    sincePriorDay: "Not saved yet",
    sinceLastWeek: "Not saved yet",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    breakdown:
      items.length > 0
        ? {
            summary: `${categories?.atBar ?? 0}/${categories?.total ?? items.length} categories at or below ${barPp.toFixed(1)} points`,
            items,
          }
        : undefined,
  };
}

function buildSourceCoverageRow(spec: ProgramRowSpec, todayPt: string | null): AdminEvalRowView {
  const { games, held, listed, shown, pregameMarks, missingFromPlayerRows, stats, truth } =
    KALSHI_NBA_COVERAGE;
  const measuredDate = pacificIsoDay(truth.asOf);
  return {
    ...unmeasuredRow(spec),
    todayText: `${shown.toLocaleString("en-US")} of ${listed.toLocaleString("en-US")} shown before tip-off`,
    status: "no_bar",
    statusLabel: "No bar set",
    lastMeasured: formatMeasuredStamp(truth.asOf),
    measuredDate,
    measuredToday: Boolean(measuredDate && todayPt && measuredDate === todayPt),
    breakdown: {
      summary: `NBA player lines across ${games} games`,
      items: [
        { label: "Listed", value: listed.toLocaleString("en-US"), note: truth.source.label },
        { label: "Held and linked", value: held.toLocaleString("en-US") },
        { label: "Shown", value: shown.toLocaleString("en-US") },
        { label: "With a pregame mark", value: pregameMarks.toLocaleString("en-US") },
        ...stats.map((stat) => ({
          label: stat.label,
          value: `${stat.shown} shown of ${stat.listed} listed`,
          note: `${stat.held} held and linked`,
        })),
        ...missingFromPlayerRows.map(({ label, count }) => ({
          label,
          value: count.toLocaleString("en-US"),
        })),
      ],
    },
  };
}

function buildCodeChecksRow(
  spec: ProgramRowSpec,
  scoreboard: Scoreboard | null | undefined,
  reviewerResults: ReviewerResults | null | undefined,
  reviewerStudy: ReviewerStudy | null | undefined,
  watchers: WatcherList | null | undefined,
  now: Date = new Date(),
  todayPt: string | null = pacificIsoDay(now)
): AdminEvalRowView {
  if (!scoreboard && !watchers) {
    return unmeasuredRow(spec);
  }
  const items: BreakdownItem[] = [];
  let failingWatchers = 0;
  let overdueWatchers = 0;
  let stoppedWatchers = 0;
  let biteMisses = 0;

  if (scoreboard) {
    biteMisses = scoreboard.bite.total - scoreboard.bite.caught;
    const unrecordedMembers = scoreboard.families.reduce(
      (sum, f) => sum + f.members.filter((m) => m.last_result === null).length,
      0
    );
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
    items.push({
      label: "Test library inventory",
      value: `${scoreboard.registry.registered} registered in ${scoreboard.families.length} families`,
      tone: scoreboard.registry.unregistered > 0 ? "warning" : "neutral",
      note: `${scoreboard.registry.grandfathered} older · ${scoreboard.registry.unregistered} unregistered (${pacificDayLabel(SCOREBOARD_UNREGISTERED_DATE)}) · ${unrecordedMembers} without a recorded run`,
    });
  } else {
    items.push({
      label: "Planted breakages caught",
      value: "Unavailable",
      tone: "danger",
      note: "Test scoreboard could not be read; missing evidence cannot meet the bar",
    });
  }
  if (reviewerResults && reviewerStudy) {
    const tally = reviewerTally(reviewerResults, reviewerStudy);
    const totalReviewed = tally.mistakes.reviewed + tally.harmless.reviewed;
    const noResult = reviewerResults.planned - totalReviewed;
    items.push({
      label: "AI reviewer study",
      value: `${tally.mistakes.right}/${tally.mistakes.reviewed || tally.mistakes.planned} planted caught`,
      tone: totalReviewed === 0 ? "neutral" : tally.mistakes.wrong > 0 ? "danger" : "good",
      note: `${tally.harmless.right}/${tally.harmless.reviewed} harmless passed${
        noResult > 0 ? ` · ${noResult} of ${reviewerResults.planned} planned tries have no result` : ""
      }`,
    });
  }
  let watcherSummaryText: string | null = null;
  if (watchers) {
    const health = watcherHealth(watchers, now);
    failingWatchers = health.stopped;
    overdueWatchers = health.overdue;
    stoppedWatchers = health.unknown;
    watcherSummaryText =
      health.overdue > 0
        ? `${health.working}/${health.total} watchers (${health.overdue} overdue)`
        : `${health.working}/${health.total} watchers`;
    items.push({
      label: "Live site watchers",
      value: `${health.working} / ${health.total} reporting`,
      tone:
        health.stopped > 0
          ? "danger"
          : health.overdue > 0 || health.unknown > 0
          ? "warning"
          : "good",
      note:
        health.overdue > 0
          ? `${health.foundProblems} filing issues · ${health.overdue} overdue · ${health.stopped} stopped · ${health.unknown} unknown`
          : `${health.foundProblems} filing issues · ${health.stopped} stopped · ${health.unknown} unknown`,
    });
  } else {
    items.push({
      label: "Live site watchers",
      value: "Unavailable",
      tone: "danger",
      note: "Watcher source could not be read; missing evidence cannot meet the bar",
    });
  }

  const met =
    Boolean(scoreboard) &&
    Boolean(watchers) &&
    biteMisses === 0 &&
    failingWatchers === 0 &&
    overdueWatchers === 0 &&
    stoppedWatchers === 0;
  const dateStamp =
    watchers?.reviewedAt ?? (scoreboard ? recordedDate(scoreboard.recordedAtPt) : null);
  const measuredDate = pacificIsoDay(dateStamp);

  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: scoreboard
      ? `${scoreboard.bite.caught}/${scoreboard.bite.total} breakages caught · ${watcherSummaryText ?? "watcher record unavailable"}`
      : `${watcherSummaryText!} reporting · scoreboard unavailable`,
    status: met ? "met" : "missed",
    statusLabel: met ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(dateStamp),
    measuredDate,
    measuredToday: Boolean(measuredDate && todayPt && measuredDate === todayPt),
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

function buildSpeedRow(
  spec: ProgramRowSpec,
  _latency: AdminLatencyStatsInput | null | undefined,
  _explicitStatus: "loading" | "ready" | "unavailable" | undefined,
  todayPt: string | null
): AdminEvalRowView {
  const s = SPEED_LOG_SAMPLE;
  const seven = s.sevenDay;
  const measuredDate = pacificIsoDay(s.truth.asOf);
  const items: BreakdownItem[] = [
    {
      label: "Seven-day total (Dec 16, 5:48 AM PT to Dec 23, 5:48 AM PT)",
      value: `${seven.sharePct.toFixed(1)}% (${seven.overTwoSec.toLocaleString("en-US")} / ${seven.reads.toLocaleString("en-US")})`,
      tone: seven.clearedFirstStep ? "good" : "danger",
      note: `Highest day ${seven.maxDaySharePct.toFixed(1)}%. Clears ruled 5% first-step bar; next step is 1%.`,
    },
    {
      label: "Discover (last 24 hours)",
      value: `${s.discover.sharePct.toFixed(1)}% (${s.discover.overTwoSec} / ${s.discover.reads.toLocaleString("en-US")})`,
      tone: s.discover.sharePct <= seven.firstStepBarPct ? "good" : "danger",
    },
    {
      label: "Search (last 24 hours)",
      value: `${s.search.sharePct.toFixed(1)}% (${s.search.overTwoSec} / ${s.search.reads.toLocaleString("en-US")})`,
      tone: s.search.sharePct <= seven.firstStepBarPct ? "good" : "danger",
    },
    {
      label: "Game page related markets (last 24 hours)",
      value: `${s.relatedMarkets.sharePct.toFixed(1)}% (${s.relatedMarkets.overTwoSec} / ${s.relatedMarkets.reads.toLocaleString("en-US")})`,
      tone: "danger",
      note: "Still misses the 5% bar separately from the seven-day aggregate.",
    },
  ];
  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: `${seven.sharePct.toFixed(1)}% (${seven.overTwoSec.toLocaleString("en-US")} of ${seven.reads.toLocaleString("en-US")}) over 7 nights · related markets ${s.relatedMarkets.sharePct.toFixed(1)}% (${s.relatedMarkets.overTwoSec}/${s.relatedMarkets.reads})`,
    status: seven.clearedFirstStep ? "met" : "missed",
    statusLabel: seven.clearedFirstStep ? "Met" : "Missed",
    lastMeasured: formatMeasuredStamp(s.truth.asOf),
    measuredDate,
    measuredToday: Boolean(measuredDate && todayPt && measuredDate === todayPt),
    sincePriorDay: "Not saved yet",
    sinceLastWeek: "Not saved yet",
    issue: spec.issue,
    issueUrl: issueHref(spec.issue),
    expectedDate: spec.expectedDate,
    expectedLabel: formatExpectedDate(spec.expectedDate),
    adminSectionHref: spec.adminSectionHref,
    adminSectionLabel: spec.adminSectionLabel,
    breakdown: {
      summary: `${seven.coverageNote} Source: #14074`,
      items,
      footnote: "Next step in Decision 512: A is 1%. Separate related-markets route still misses 5%.",
    },
  };
}

const GRADE_TONE = { met: "good", missed: "danger", no_bar: "neutral" } as const;

/** A row with a number, a day, and a verdict when its bar is set. */
function measuredRow(
  spec: ProgramRowSpec,
  todayPt: string | null,
  reading: { asOf: string; todayText: string; grade: BarGrade; breakdown: EvalRowBreakdown }
): AdminEvalRowView {
  const measuredDate = pacificIsoDay(reading.asOf);
  return {
    ...unmeasuredRow(spec),
    todayText: reading.todayText,
    status: reading.grade.status,
    statusLabel: reading.grade.verdict,
    lastMeasured: formatMeasuredStamp(reading.asOf),
    measuredDate,
    measuredToday: Boolean(measuredDate && todayPt && measuredDate === todayPt),
    sincePriorDay: "Not saved yet",
    sinceLastWeek: "Not saved yet",
    breakdown: reading.breakdown,
  };
}

const count = (value: number) => value.toLocaleString("en-US");

function liveRowState<T>(
  reading: LiveReading<T> | undefined
): "loading" | "unavailable" | "unmeasured" | "ready" {
  if (!reading) return "unmeasured";
  if (reading.status === "unavailable" && reading.reason === "incomplete") return "unmeasured";
  return reading.status;
}

function buildSearchRow(
  spec: ProgramRowSpec,
  reading: LiveReading<EvalsSearchSummary> | undefined,
  todayPt: string | null
): AdminEvalRowView {
  const state = liveRowState(reading);
  if (state !== "ready" || reading?.status !== "ready") {
    return unmeasuredRow(spec, state === "ready" ? "unmeasured" : state);
  }
  const { practice, held_back, as_of } = reading.data;
  const typed = practice.total_weight;
  const grade = gradeShare(practice.right_first, typed, SEARCH_RIGHT_FIRST_BAR_PCT);
  const item = (
    label: string,
    value: number,
    tone: BreakdownItem["tone"] = "neutral",
    bar: number | null = null
  ): BreakdownItem => ({
    label,
    value: `${gradeShare(value, typed, bar).share} (${count(value)} of ${count(typed)} searches typed)`,
    tone,
  });
  return measuredRow(spec, todayPt, {
    asOf: as_of,
    todayText: `Right result first ${grade.share} of the time, weighted by how often each search is typed (${count(practice.graded)} searches graded)`,
    grade,
    breakdown: {
      summary: "A person's grade of the first result, each search counted as often as it is typed",
      items: [
        item("Right result first", practice.right_first, GRADE_TONE[grade.status], SEARCH_RIGHT_FIRST_BAR_PCT),
        item("Wrong result first", practice.wrong_first),
        item("Could not tell what they wanted", practice.unclear),
        item("Nothing shown", practice.nothing_shown),
        {
          label: "Kept apart for a later test",
          value: `${count(held_back.graded)} of ${count(held_back.searches)} graded`,
          tone: "neutral",
        },
      ],
      footnote:
        "Only the first result is graded, so this does not say whether the right one was further down. The same live reading is on /evals.",
    },
  });
}

function buildGroupsRow(
  spec: ProgramRowSpec,
  reading: LiveReading<EvalsGroupingsSummary> | undefined,
  exam: SiblingFamilyExam | null | undefined,
  todayPt: string | null
): AdminEvalRowView {
  const state = liveRowState(reading);
  if (state !== "ready" || reading?.status !== "ready") {
    return unmeasuredRow(spec, state === "ready" ? "unmeasured" : state);
  }
  const { keep, kill, total, as_of } = reading.data;
  const grade = gradeShare(keep, total, GROUPS_KEPT_BAR_PCT);
  const gate = exam?.gates.find((g) => g.id === "card_vs_single_member")?.observed;
  return measuredRow(spec, todayPt, {
    asOf: as_of,
    todayText: `${count(keep)} of ${count(total)} groups kept (${grade.share})`,
    grade,
    breakdown: {
      summary: "Keep or Kill, one answer for each group shown",
      items: [
        { label: "Kept", value: count(keep), tone: GRADE_TONE[grade.status] },
        { label: "Killed", value: count(kill), tone: "neutral" },
        ...(exam && gate
          ? [
              {
                label: "Exam on set-aside groups",
                value: `${gate.k} of ${gate.n} rated better than a single market`,
                note: formatMeasuredStamp(exam.asOf),
                tone: gate.k === gate.n ? ("good" as const) : ("warning" as const),
              },
            ]
          : []),
      ],
      footnote: "The same live totals are on /evals.",
    },
  });
}

function formatDayDelta(todayVal: number, yesterdayVal: number | undefined): string {
  if (yesterdayVal === undefined) return "Not saved yet";
  const delta = todayVal - yesterdayVal;
  if (delta === 0) return "0 vs yesterday";
  return delta > 0 ? `+${delta} vs yesterday` : `${delta} vs yesterday`;
}

function buildGuessRow(
  spec: ProgramRowSpec,
  guess: GuessEvalSummaryInput | null | undefined,
  explicitStatus: "loading" | "ready" | "unavailable" | undefined,
  todayPt: string | null
): AdminEvalRowView {
  const readStatus = resolveReadStatus(explicitStatus, guess);
  if (readStatus === "loading") {
    return unmeasuredRow(spec, "loading");
  }
  if (readStatus === "unavailable") {
    return unmeasuredRow(spec, "unavailable");
  }
  if (!guess) {
    return unmeasuredRow(spec, "unmeasured");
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

  const measuredStamp = guess.generated_at ?? guess.end_day;
  const measuredDate = pacificIsoDay(measuredStamp);
  return {
    id: spec.id,
    promise: spec.promise,
    bar: spec.bar,
    todayText: `${guess.window_days} days: ${guess.finished_games_in_window} finished games · ${guess.boards_with_two_or_more_in_window} boards 2+ (today ${guess.today.finished_games_joined_board})`,
    status: "no_bar",
    statusLabel: "No bar set",
    lastMeasured: formatMeasuredStamp(measuredStamp),
    measuredDate,
    measuredToday: Boolean(measuredDate && todayPt && measuredDate === todayPt),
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
      summary: `Per-day board counts (${guess.start_day} to ${guess.end_day}), 10 points guess spread, and same-nickname floor`,
      items,
      footnote: guess.cannot_count_note,
    },
  };
}

export function buildAdminEvalRows(input: BuildAdminEvalsInput): AdminEvalRowView[] {
  const now = input.now ?? new Date();
  const todayPt = pacificIsoDay(now);
  return PROGRAM_ROWS.map((spec) => {
    switch (spec.id) {
      case "comes-true":
        return buildCalibrationRow(spec, input.forward, todayPt);
      case "at-least-once":
        return buildSourceCoverageRow(spec, todayPt);
      case "code-checks":
        return buildCodeChecksRow(
          spec,
          input.scoreboard,
          input.reviewerResults,
          input.reviewerStudy,
          input.watchers,
          now,
          todayPt
        );
      case "pages-open-fast":
        return buildSpeedRow(spec, input.latency, input.latencyStatus, todayPt);
      case "search-finds-it":
        return buildSearchRow(spec, input.searchGrades, todayPt);
      case "sets-hold-together":
        return buildGroupsRow(spec, input.groupingGrades, input.siblingExam, todayPt);
      case "discover-mix":
        return {
          ...unmeasuredRow(spec),
          todayText: `not measured yet (blind sample); single Dec 23 5:44 AM PT snapshot: ${DISCOVER_MIX_OBSERVATION.politicsAndWorldCount}/${DISCOVER_MIX_OBSERVATION.cardsChecked} politics & world affairs, ${DISCOVER_MIX_OBSERVATION.pastEndDate} past end date`,
        };
      case "numbers-fresh":
        return {
          ...unmeasuredRow(spec),
          todayText: `not measured yet (source lag); Dec 23 5:44 AM PT stored age: ${STORED_AGE_OBSERVATION.liveGamesChecked} live games <${STORED_AGE_OBSERVATION.liveMaxMinutes}m, upcoming Polymarket ${STORED_AGE_OBSERVATION.polymarketUpcomingMedianHours.toFixed(1)}h median / ${STORED_AGE_OBSERVATION.polymarketUpcomingOldestDays.toFixed(1)}d oldest, ${STORED_AGE_OBSERVATION.discoverOverOneDayCount}/~${STORED_AGE_OBSERVATION.discoverMarketsApprox} Discover >1d; ${oneEveningText(spec.id)}`,
        };
      case "guessing-game":
        return buildGuessRow(spec, input.guessSummary, input.guessStatus, todayPt);
      default: {
        const row = unmeasuredRow(spec);
        const reading = oneEveningText(spec.id);
        return reading ? { ...row, todayText: `${row.todayText} (no bar); ${reading}` } : row;
      }
    }
  });
}
