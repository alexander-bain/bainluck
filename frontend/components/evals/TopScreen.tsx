"use client";

import { AlarmSmoke, Bug, FileCheck } from "lucide-react";
import type { ReactNode } from "react";

import EvalsRefreshNotice from "@/components/evals/EvalsRefreshNotice";
import Figure, { Exhibit } from "@/components/evals/Figure";
import OneEvening from "@/components/evals/OneEvening";
import RepoRefLink from "@/components/evals/RepoRefLink";
import TruthChip from "@/components/evals/TruthChip";
import type { ForwardRecordState } from "@/components/evals/useForwardRecord";
import { useNow } from "@/components/evals/useNow";
import { LIVE_SUMMARY_SOURCE } from "@/components/evals/useEvalsLiveSummary";
import type { EvalsLiveSummaryResponse } from "@/lib/api";
import { compactOutcomeCount } from "@/lib/calibrationProofFigures";
import { stalenessHeadline } from "@/lib/calibrationStaleness";
import { CARD_QUALITY_14_NIGHTS } from "@/lib/evals/cardQuality";
import { combinationsStudyTruth, type CombinationsStudy } from "@/lib/evals/combinationsStudy";
import { cuRepeatabilityTruth, type CuScorecard } from "@/lib/evals/contentUnderstanding";
import { EVALS_PAGE_TITLE, PROGRAM_TOP_COPY, TOP_COPY as COPY } from "@/lib/evals/copy";
import { CHART_THIN_FLOOR, NORMAL_CADENCE_LINE, isNormalCalibrationCadence } from "@/lib/evals/forwardRecord";
import { reviewerTally, type ReviewerResults } from "@/lib/evals/reviewerResults";
import type { ReviewerStudy } from "@/lib/evals/reviewerStudy";
import { biteTruth, type Scoreboard } from "@/lib/evals/scoreboard";
import { KALSHI_NBA_COVERAGE } from "@/lib/evals/sourceCoverage";
import { DISCOVER_MIX_OBSERVATION, STORED_AGE_OBSERVATION } from "@/lib/evals/observations572";
import { SPEED_LOG_SAMPLE } from "@/lib/evals/speed";
import {
  TRUTH_PLOT,
  caseMarks,
  plotX,
  plotY,
  truthDots,
  truthExample,
  truthReading,
  wholePercent,
  type CaseMark,
} from "@/lib/evals/topScreen";
import { asOfCalendarDate, issueRef, pacificClockLabel, pacificDayLabel, type FigureTruth } from "@/lib/evals/truth";
import { examTruth, type TwinExam } from "@/lib/evals/twinExam";
import {
  isWatcherVerdictStale,
  watcherHealth,
  type WatcherList,
  type WatcherVerdict,
} from "@/lib/evals/watchers";

/**
 * THE TOP SCREEN OF /evals (Alex, Nov 6): one plain answer, then three pictures
 * a reader takes in without reading a number — do our probabilities come true,
 * does the AI reviewer catch planted mistakes, are the site watchers
 * working — all on one phone screen. Every figure is still a `Figure` with its
 * label and its link, and every picture is an `Exhibit` under the label of the
 * record it draws; each card's label sits on its last line.
 *
 * A picture whose record cannot be read is absent, never drawn empty.
 */

function Card({
  id,
  title,
  scope,
  footer,
  children,
}: {
  id: string;
  title: string;
  /** The label every figure in the card is under. */
  scope?: FigureTruth["kind"];
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      data-evals-top-card={id}
      data-truth-scope={scope}
      aria-labelledby={`evals-top-${id}`}
      className="min-w-0 bg-surface-card rounded-xl border border-surface-border p-4 space-y-2"
    >
      <h2 id={`evals-top-${id}`} className="text-body-strong text-text-primary">
        {title}
      </h2>
      {children}
      {footer && (
        <div data-card-footer="" className="flex flex-wrap items-center gap-x-2 gap-y-1 text-micro text-text-secondary">
          {footer}
        </div>
      )}
    </section>
  );
}

/** "Do our probabilities come true?" — the live curve as dots on the grey line where said equals happened. */
function TruthCard({ state }: { state: ForwardRecordState }) {
  const ready = state.status === "ready" ? state : null;
  const curve = ready?.view.curve ?? null;
  if (!ready || !curve) {
    return (
      <Card id="truth" title={COPY.truthTitle}>
        <div
          className={state.status === "loading" ? "min-h-[178px] md:min-h-[202px] lg:min-h-[186px] xl:min-h-[181px]" : "space-y-2"}
        >
          <p className="text-caption text-text-secondary" data-top-status={state.status}>
            {state.status === "loading" ? COPY.truthLoading : COPY.truthUnavailable}
          </p>
          {state.status === "unavailable" && state.reason === "error" && state.onRetry && (
            <button
              type="button"
              onClick={state.onRetry}
              data-testid="evals-top-truth-retry"
              className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-3 text-caption font-semibold text-text-primary hover:bg-surface-border transition-colors"
            >
              Try again
            </button>
          )}
        </div>
      </Card>
    );
  }
  const { view, truth } = ready;
  const dots = truthDots(curve.data, CHART_THIN_FLOOR);
  const reading = truthReading(view);
  const example = truthExample(dots);
  const { width, height, left, bottom } = TRUTH_PLOT;
  return (
    <Card
      id="truth"
      title={COPY.truthTitle}
      scope={truth.kind}
      footer={
        <>
          <TruthChip truth={truth} />
          {view.proof && (
            <span>
              <Figure truth={truth} value={String(view.proof.errorPp)}>
                {view.proof.errorText}
              </Figure>{" "}
              {COPY.truthPointsAfter}
            </span>
          )}
        </>
      }
    >
      {ready.refreshError && ready.onRetry && (
        <EvalsRefreshNotice
          message={ready.refreshError}
          onRetry={ready.onRetry}
          testId="evals-top-truth-retry"
        />
      )}
      <Exhibit truth={truth} label={COPY.truthChartLabel}>
        {/* The exhibit around it carries the label, so the drawing itself is not announced twice. */}
        <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-auto" aria-hidden="true">
          {[0, 100].map((t) => (
            <g key={t}>
              <text x={left - 4} y={plotY(t) + 3} textAnchor="end" className="fill-text-muted" fontSize={9}>
                {`${t}%`}
              </text>
              <text
                x={plotX(t)}
                y={height - bottom + 11}
                textAnchor={t === 0 ? "start" : "end"}
                className="fill-text-muted"
                fontSize={9}
              >
                {`${t}%`}
              </text>
            </g>
          ))}
          <rect
            x={plotX(0)}
            y={plotY(100)}
            width={plotX(100) - plotX(0)}
            height={plotY(0) - plotY(100)}
            className="fill-none stroke-surface-border"
            strokeWidth={1}
          />
          <line
            data-truth-line=""
            x1={plotX(0)}
            y1={plotY(0)}
            x2={plotX(100)}
            y2={plotY(100)}
            className="stroke-surface-elevated"
            strokeWidth={9}
            strokeLinecap="round"
          />
          {example && (
            <circle
              data-truth-example=""
              cx={example.cx}
              cy={example.cy}
              r={8}
              className="fill-none stroke-text-primary"
              strokeWidth={1.5}
            />
          )}
          {dots.map((d) => (
            <circle
              key={`${d.said}-${d.happened}`}
              data-truth-dot=""
              data-said={d.said}
              data-happened={d.happened}
              cx={d.cx}
              cy={d.cy}
              r={4}
              strokeWidth={1.5}
              className={d.thin ? "fill-surface-card stroke-accent-brand" : "fill-accent-brand stroke-surface-card"}
            />
          ))}
          <text x={plotX(0) + 4} y={plotY(100) + 10} className="fill-text-secondary" fontSize={10}>
            {COPY.truthHappened}
          </text>
          <text x={plotX(100) - 4} y={plotY(0) - 5} textAnchor="end" className="fill-text-secondary" fontSize={10}>
            {COPY.truthSaid}
          </text>
        </svg>
      </Exhibit>
      <p className="text-caption text-text-primary" data-truth-reading={reading}>
        {example ? (
          <>
            {COPY.truthExampleBefore}{" "}
            <Figure truth={truth} value={String(example.said)} className="font-semibold">
              {wholePercent(example.said)}
            </Figure>
            {COPY.truthExampleMiddle}{" "}
            <Figure truth={truth} value={String(example.happened)} className="font-semibold">
              {wholePercent(example.happened)}
            </Figure>{" "}
            {reading === "close" ? COPY.truthExampleClose : reading === "far" ? COPY.truthExampleFar : COPY.truthExamplePlain}
          </>
        ) : (
          COPY.truthPlain
        )}
      </p>
      {view.staleness && (
        isNormalCalibrationCadence(view.staleness) ? (
          <p
            className="text-micro text-text-secondary"
            data-testid="evals-top-forward-staleness"
            data-staleness-tone="normal"
          >
            {NORMAL_CADENCE_LINE}
          </p>
        ) : (
          // LIVE is the curve's label; when its inputs are genuinely drifted/stale,
          // the first screen says so in the accuracy page's own words (Fable on #12124).
          <p
            className="text-micro text-yellow-700"
            data-testid="evals-top-forward-staleness"
            data-staleness-tone="stale"
          >
            {stalenessHeadline(view.staleness)}
          </p>
        )
      )}
    </Card>
  );
}

const MARK_TONE: Record<CaseMark, string> = {
  right: "text-accent-brand",
  wrong: "text-accent-danger",
  not_yet: "text-text-muted",
};

/**
 * One bug per hidden mistake and one page per harmless decoy, coloured by what
 * the reviewer did with each: the top screen's picture, and, larger, its topic's.
 */
export function ReviewerMarks({
  results,
  study,
  large = false,
}: {
  results: ReviewerResults;
  study: ReviewerStudy;
  large?: boolean;
}) {
  const truth: FigureTruth = { kind: "last_run", asOf: results.asOf, source: results.receipt };
  const bug = large ? "h-8 w-8" : "h-5 w-5";
  const page = large ? "h-7 w-7" : "h-[18px] w-[18px]";
  return (
    <Exhibit truth={truth} label={COPY.reviewerChartLabel}>
      <div className={`flex flex-wrap items-center ${large ? "gap-x-4 gap-y-2" : "gap-x-2.5 gap-y-1"}`} aria-hidden="true">
        {/* Large, the bugs sit in rows of five, so ten read as two even rows instead of nine and a straggler. */}
        <span className={large ? "grid w-fit grid-cols-5 gap-1.5" : "flex flex-wrap gap-0.5"} data-review-marks="mistakes">
          {caseMarks(results, study, "defect").map((m, i) => (
            <Bug key={i} data-review-mark={m} className={`${bug} shrink-0 ${MARK_TONE[m]}`} strokeWidth={2.25} />
          ))}
        </span>
        <span className={`flex items-center ${large ? "gap-1" : "gap-0.5"}`} data-review-marks="harmless">
          {caseMarks(results, study, "control").map((m, i) => (
            <FileCheck key={i} data-review-mark={m} className={`${page} shrink-0 ${MARK_TONE[m]}`} strokeWidth={2} />
          ))}
        </span>
      </div>
    </Exhibit>
  );
}

/** "Does our AI reviewer spot mistakes?" — one bug per hidden mistake, coloured by what the reviewer did with it. */
function ReviewerCard({ results, study }: { results: ReviewerResults; study: ReviewerStudy }) {
  const tally = reviewerTally(results, study);
  const truth: FigureTruth = { kind: "last_run", asOf: results.asOf, source: results.receipt };
  const caseTruth: FigureTruth = { kind: "last_run", asOf: study.asOf, source: study.receipt };
  const n = (value: number, t: FigureTruth = truth, className = "") => (
    <Figure truth={t} value={String(value)} className={className}>
      {String(value)}
    </Figure>
  );
  const bugs = caseMarks(results, study, "defect");
  const decoys = caseMarks(results, study, "control");
  const noResult = results.planned - results.results.length;
  return (
    <Card id="reviewer" title={COPY.reviewerTitle} scope={truth.kind} footer={<TruthChip truth={truth} showClock />}>
      <p className="text-caption text-text-secondary" data-review-kind="mistakes">
        {tally.mistakes.reviewed > 0 ? (
          <>
            {COPY.reviewerCaughtBefore} <span className="text-title-3 text-text-primary">{n(tally.mistakes.right)}</span>{" "}
            {COPY.reviewerCaughtMiddle} <span className="text-title-3 text-text-primary">{n(tally.mistakes.reviewed)}</span>{" "}
            {COPY.reviewerCaughtAfter}
          </>
        ) : (
          COPY.reviewerNoneChecked
        )}
      </p>
      <ReviewerMarks results={results} study={study} />
      <p className="text-caption text-text-primary" data-review-kind="harmless">
        {COPY.reviewerHidBefore} {n(bugs.length, caseTruth)} {COPY.reviewerHidMiddle} {n(decoys.length, caseTruth)}{" "}
        {COPY.reviewerHidAfter}
        {noResult > 0 && (
          <>
            {" "}
            {n(noResult)} {COPY.reviewerNoResultOf} {n(results.planned)} {COPY.reviewerNoResultAfter}
          </>
        )}
      </p>
    </Card>
  );
}

export type Dot = "problems" | "fixed" | "overdue" | "stopped" | "unknown";

export const DOT_CLASS: Record<Dot, string> = {
  problems: "text-text-secondary",
  fixed: "text-accent-brand",
  overdue: "text-text-tertiary",
  stopped: "text-accent-danger",
  unknown: "text-text-muted opacity-50",
};

const DOT_WORDS: Record<Dot, string> = {
  problems: COPY.watchersProblems,
  fixed: COPY.watchersFixed,
  overdue: "last recorded run is overdue",
  stopped: COPY.watchersStopped,
  unknown: COPY.watchersUnknown,
};

const LIVE_DOT_WORDS: Partial<Record<Dot, string>> = {
  problems: "neutral had a failed run",
  fixed: "green completed its last run cleanly",
};

const dotOf = (verdict: WatcherVerdict | null, now: Date | null): Dot => {
  if (!verdict) return "unknown";
  if (verdict.state === "red_stopped") return "stopped";
  if (isWatcherVerdictStale(verdict, now)) return "overdue";
  if (verdict.state === "red_reporting") {
    if (verdict.issues.length === 0 && verdict.receipt === null) return "overdue";
    return "problems";
  }
  return "fixed";
};

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

interface ResolvedWatcherCounts {
  total: number;
  working: number;
  reporting: number;
  overdue: number;
  stopped: number;
  unknown: number;
  foundProblems: number;
  foundFixed: number;
  meta: FigureTruth;
}

function resolveWatcherCounts(
  watchers: WatcherList | null,
  liveSummary: EvalsLiveSummaryResponse | null,
  now: Date | null,
): ResolvedWatcherCounts | null {
  const base = watchers ? watcherHealth(watchers, now) : null;
  const live = liveSummary?.watchers ?? null;
  const liveValid =
    liveSummary !== null &&
    live !== null &&
    isFiniteNumber(live.total) &&
    live.total > 0 &&
    isFiniteNumber(live.working) &&
    isFiniteNumber(live.overdue);
  if (liveValid && live && liveSummary) {
    const eh = live.execution_health ?? null;
    const working = eh && isFiniteNumber(eh.working) ? eh.working : live.working;
    const overdue = eh && isFiniteNumber(eh.overdue) ? eh.overdue : live.overdue;
    const stopped = eh && isFiniteNumber(eh.stopped)
      ? eh.stopped
      : isFiniteNumber(live.stopped) ? live.stopped : 0;
    const unknown = eh && isFiniteNumber(eh.unknown)
      ? eh.unknown
      : isFiniteNumber(live.unknown) ? live.unknown : 0;
    const reporting = isFiniteNumber(live.reporting)
      ? live.reporting
      : Math.max(0, live.total - stopped - unknown);
    return {
      total: live.total,
      working,
      reporting,
      overdue,
      stopped,
      unknown,
      foundProblems: base?.foundProblems ?? 0,
      foundFixed: base?.foundFixed ?? 0,
      meta: { kind: "live", asOf: liveSummary.as_of, source: LIVE_SUMMARY_SOURCE },
    };
  }
  if (!watchers || !base) return null;
  return {
    ...base,
    reporting: Math.max(0, base.total - base.stopped - base.unknown),
    meta: { kind: "reviewed", asOf: watchers.reviewedAt, source: watchers.scheduleSource },
  };
}

/** One smoke alarm per watcher, faint where there is no public record: the top screen's picture, and its topic's. */
export function WatcherAlarms({
  list,
  large = false,
  dotsOverride = null,
  truthOverride = null,
}: {
  list: WatcherList;
  large?: boolean;
  dotsOverride?: { key: string; dot: Dot }[] | null;
  truthOverride?: FigureTruth | null;
}) {
  const now = useNow();
  const truth: FigureTruth = truthOverride ?? { kind: "reviewed", asOf: list.reviewedAt, source: list.scheduleSource };
  const size = large ? "h-9 w-9" : "h-6 w-6";
  const renderedDots = dotsOverride ?? list.watchers.map((w) => ({ key: w.id, dot: dotOf(w.verdict, now) }));
  return (
    <Exhibit truth={truth} label={COPY.watchersChartLabel}>
      {/* Large, the alarms sit in rows of six, so a dozen read as two even rows. */}
      <div className={large ? "grid w-fit grid-cols-6 gap-2" : "flex flex-wrap gap-1"} aria-hidden="true">
        {renderedDots.map(({ key, dot }) => (
          <AlarmSmoke
            key={key}
            data-watcher-dot={dot}
            className={`${size} shrink-0 ${DOT_CLASS[dot]}`}
            strokeWidth={dot === "unknown" || dot === "overdue" ? 1.75 : 2.25}
          />
        ))}
      </div>
    </Exhibit>
  );
}

/** "Are our site watchers working?" — one alarm per watcher, marked by what its newest run found. */
function WatchersCard({
  list,
  liveSummary = null,
}: {
  list: WatcherList;
  liveSummary?: EvalsLiveSummaryResponse | null;
}) {
  const now = useNow();
  const health = resolveWatcherCounts(list, liveSummary, now)!;
  const truth: FigureTruth = health.meta;
  const n = (value: number) => (
    <Figure truth={truth} value={String(value)}>
      {String(value)}
    </Figure>
  );
  // When live execution health arrives with `items: []` (no issue/closure evidence),
  // draw the alarms and legend from live execution health instead of stale static verdicts.
  const hasLiveExecutionOnly =
    truth.kind === "live" && (!liveSummary?.watchers?.items || liveSummary.watchers.items.length === 0);
  const liveDots: { key: string; dot: Dot; hasLinkedIssueOrClosure: boolean }[] | null = hasLiveExecutionOnly
    ? [
        ...Array.from({ length: Math.max(0, health.working) }, (_, i) => ({
          key: `live-working-${i}`,
          dot: "fixed" as Dot,
          hasLinkedIssueOrClosure: false,
        })),
        ...Array.from({ length: Math.max(0, health.overdue) }, (_, i) => ({
          key: `live-overdue-${i}`,
          dot: "overdue" as Dot,
          hasLinkedIssueOrClosure: false,
        })),
        ...Array.from({ length: Math.max(0, health.stopped) }, (_, i) => ({
          key: `live-stopped-${i}`,
          dot: "stopped" as Dot,
          hasLinkedIssueOrClosure: false,
        })),
        ...Array.from({ length: Math.max(0, health.unknown) }, (_, i) => ({
          key: `live-unknown-${i}`,
          dot: "unknown" as Dot,
          hasLinkedIssueOrClosure: false,
        })),
      ]
    : null;
  const dots =
    liveDots ??
    list.watchers.map((w) => ({
      key: w.id,
      dot: dotOf(w.verdict, now),
      hasLinkedIssueOrClosure: Boolean(w.verdict && (w.verdict.issues.length > 0 || w.verdict.closed.length > 0)),
    }));
  // The sentence names only the kinds of circle the picture has.
  const present = (["problems", "fixed", "overdue", "stopped", "unknown"] as Dot[]).filter((k) => dots.some((d) => d.dot === k));
  const dotWordFor = (k: Dot) => {
    const groupDots = dots.filter((d) => d.dot === k);
    if (truth.kind === "live" && groupDots.length > 0 && groupDots.every((d) => !d.hasLinkedIssueOrClosure)) {
      return LIVE_DOT_WORDS[k] ?? DOT_WORDS[k];
    }
    return DOT_WORDS[k];
  };
  return (
    <Card id="watchers" title={COPY.watchersTitle} scope={truth.kind} footer={<TruthChip truth={truth} />}>
      <p
        className="text-caption text-text-secondary"
        data-watchers-working={health.working}
        data-watchers-overdue={health.overdue}
        data-watchers-reporting={health.reporting}
      >
        <span className="text-title-3 text-text-primary">{n(health.working)}</span> {COPY.watchersOf}{" "}
        <span className="text-title-3 text-text-primary">{n(health.total)}</span> {COPY.watchersWorkingAfter}
        {health.overdue > 0 && (
          <>
            {" "}
            <span className="text-text-tertiary">({n(health.overdue)} overdue)</span>
          </>
        )}
        {truth.kind === "live" && health.reporting !== health.working && (
          <>
            {" "}
            <span className="text-text-tertiary">· {n(health.reporting)} reporting</span>
          </>
        )}
      </p>
      <WatcherAlarms
        list={list}
        dotsOverride={liveDots ? liveDots.map(({ key, dot }) => ({ key, dot })) : null}
        truthOverride={hasLiveExecutionOnly ? truth : null}
      />
      <p className="text-caption text-text-primary">
        {COPY.watchersSentenceStart}:{" "}
        {present.map((k, i) => (
          <span key={k}>
            {i > 0 && "; "}
            {dotWordFor(k)}
            {k === "unknown" && !hasLiveExecutionOnly && (
              <>
                {" "}
                <time dateTime={list.sinceAt}>{pacificDayLabel(list.sinceAt)}</time>
              </>
            )}
          </span>
        ))}
        .
      </p>
      {hasLiveExecutionOnly && (
        <p className="text-caption text-text-tertiary" data-watchers-history-note="true">
          Historical issue record is dated separately below.
        </p>
      )}
    </Card>
  );
}

/** The rows the owner asked this page to name (511: A) that still have no reading. */
export const PROGRAM_PLANNED_KEYS = [
  "matching-audit",
  "biggest-first",
  "discover-mix",
  "numbers-fresh",
  "combined-probability",
] as const;

function renderExampleDigits(text: string): ReactNode {
  const parts = text.split(/(70%|100)/);
  if (parts.length === 1) return text;
  return parts.map((part, idx) =>
    part === "70%" || part === "100" ? (
      <span key={idx} data-evals-example="">
        {part}
      </span>
    ) : (
      part
    )
  );
}

function formatLongOutcomes(outcomes: number): string {
  if (outcomes >= 1_000_000) {
    return `${(outcomes / 1_000_000).toFixed(1)} million`;
  }
  return compactOutcomeCount(outcomes) ?? String(outcomes);
}

function formatPacificWindowStamp(iso: string): string {
  const day = pacificDayLabel(iso);
  const clock = pacificClockLabel(iso);
  if (day && clock) return `${day}, ${clock}`;
  return day ?? iso;
}

type CardQualityGroupState =
  | { status: "rated"; thumbsUpPct: number; thumbsUp: number; ratings: number }
  | { status: "unrated"; ratings: number };

function isRatedCardQualitySlice(
  slice: unknown,
): slice is { thumbs_up_pct: number; thumbs_up: number; ratings: number } {
  if (!slice || typeof slice !== "object") return false;
  const s = slice as Record<string, unknown>;
  return (
    isFiniteNumber(s.ratings) &&
    s.ratings > 0 &&
    isFiniteNumber(s.thumbs_up) &&
    isFiniteNumber(s.thumbs_up_pct)
  );
}

function isUnratedCardQualitySlice(slice: unknown): slice is { thumbs_up_pct: number | null; thumbs_up: number; ratings: number } {
  if (!slice || typeof slice !== "object") return false;
  const s = slice as Record<string, unknown>;
  if (s.thumbs_up_pct === null && isFiniteNumber(s.ratings)) return true;
  return isFiniteNumber(s.ratings) && s.ratings === 0;
}

function ProgramTopSection({
  forward,
  board,
  watchers,
  liveSummary = null,
  cuScorecard = null,
  exam = null,
  combinationsStudy = null,
}: {
  forward: ForwardRecordState;
  board?: Scoreboard | null;
  watchers: WatcherList | null;
  liveSummary?: EvalsLiveSummaryResponse | null;
  cuScorecard?: CuScorecard | null;
  exam?: TwinExam | null;
  combinationsStudy?: CombinationsStudy | null;
}) {
  const ready = forward.status === "ready" ? forward : null;
  const proof = ready?.view.proof ?? null;
  const biteMeta = board ? biteTruth(board) : null;
  const liveTruth = (asOf: string): FigureTruth => ({
    kind: "live",
    asOf,
    source: LIVE_SUMMARY_SOURCE,
  });

  const liveCoverage = liveSummary?.coverage ?? null;
  const coverageValid =
    liveCoverage !== null &&
    isFiniteNumber(liveCoverage.shown) &&
    isFiniteNumber(liveCoverage.listed) &&
    isFiniteNumber(liveCoverage.held) &&
    isFiniteNumber(liveCoverage.games);
  const coverage = coverageValid
    ? {
        shown: liveCoverage.shown,
        listed: liveCoverage.listed,
        held: liveCoverage.held,
        games: liveCoverage.games,
        truth: liveTruth(liveCoverage.as_of ?? liveSummary!.as_of),
      }
    : KALSHI_NBA_COVERAGE;

  const liveSpeed = liveSummary?.speed ?? null;
  const liveSevenDay = liveSpeed?.seven_day ?? null;
  const sevenDayIsLive =
    liveSevenDay !== null &&
    isFiniteNumber(liveSevenDay.share_pct) &&
    isFiniteNumber(liveSevenDay.over_two_sec) &&
    isFiniteNumber(liveSevenDay.reads) &&
    isFiniteNumber(liveSevenDay.max_day_share_pct) &&
    typeof liveSevenDay.window_start === "string" &&
    asOfCalendarDate(liveSevenDay.window_start) !== null &&
    typeof liveSevenDay.window_end === "string" &&
    asOfCalendarDate(liveSevenDay.window_end) !== null;
  const discoverIsLive = isFiniteNumber(liveSpeed?.discover?.share_pct);
  const searchIsLive = isFiniteNumber(liveSpeed?.search?.share_pct);
  const relatedIsLive = isFiniteNumber(liveSpeed?.related_markets?.share_pct);

  const liveSpeedTruth: FigureTruth | null = liveSummary ? liveTruth(liveSummary.as_of) : null;
  const sevenDayTruth: FigureTruth =
    sevenDayIsLive && liveSpeedTruth ? liveSpeedTruth : SPEED_LOG_SAMPLE.truth;
  const discoverTruth: FigureTruth =
    discoverIsLive && liveSpeedTruth ? liveSpeedTruth : SPEED_LOG_SAMPLE.truth;
  const searchTruth: FigureTruth =
    searchIsLive && liveSpeedTruth ? liveSpeedTruth : SPEED_LOG_SAMPLE.truth;
  const relatedMarketsTruth: FigureTruth =
    relatedIsLive && liveSpeedTruth ? liveSpeedTruth : SPEED_LOG_SAMPLE.truth;

  const allSpeedLive = sevenDayIsLive && discoverIsLive && searchIsLive && relatedIsLive;
  const anySpeedLive = sevenDayIsLive || discoverIsLive || searchIsLive || relatedIsLive;
  const allSpeed24hSameTruth =
    discoverIsLive === searchIsLive && searchIsLive === relatedIsLive;

  const speed = {
    sevenDay: sevenDayIsLive
      ? {
          sharePct: liveSevenDay.share_pct,
          overTwoSec: liveSevenDay.over_two_sec,
          reads: liveSevenDay.reads,
          maxDaySharePct: liveSevenDay.max_day_share_pct,
          windowStart: liveSevenDay.window_start,
          windowEnd: liveSevenDay.window_end,
        }
      : SPEED_LOG_SAMPLE.sevenDay,
    discover: discoverIsLive
      ? { sharePct: liveSpeed!.discover!.share_pct }
      : SPEED_LOG_SAMPLE.discover,
    search: searchIsLive
      ? { sharePct: liveSpeed!.search!.share_pct }
      : SPEED_LOG_SAMPLE.search,
    relatedMarkets: relatedIsLive
      ? { sharePct: liveSpeed!.related_markets!.share_pct }
      : SPEED_LOG_SAMPLE.relatedMarkets,
  };

  const liveCardQuality = liveSummary?.card_quality ?? null;
  const writerRated = isRatedCardQualitySlice(liveCardQuality?.writer);
  const scheduledRated = isRatedCardQualitySlice(liveCardQuality?.scheduled);
  // In #17038's live 14-day window, an empty group is emitted as `null` rather than 0/0.
  // When the sibling group IS rated in this live window, treat the `null` group as unrated
  // in the same live window so we never mix two different date periods side by side.
  const writerUnrated =
    !writerRated &&
    (isUnratedCardQualitySlice(liveCardQuality?.writer) ||
      (scheduledRated && liveCardQuality?.writer === null));
  const scheduledUnrated =
    !scheduledRated &&
    (isUnratedCardQualitySlice(liveCardQuality?.scheduled) ||
      (writerRated && liveCardQuality?.scheduled === null));
  const writerHasLive = writerRated || writerUnrated;
  const scheduledHasLive = scheduledRated || scheduledUnrated;
  const liveCardTruth: FigureTruth | null =
    liveSummary && (writerHasLive || scheduledHasLive)
      ? liveTruth(liveCardQuality?.as_of ?? liveSummary.as_of)
      : null;
  const writerCardTruth: FigureTruth =
    writerHasLive && liveCardTruth ? liveCardTruth : CARD_QUALITY_14_NIGHTS.truth;
  const scheduledCardTruth: FigureTruth =
    scheduledHasLive && liveCardTruth ? liveCardTruth : CARD_QUALITY_14_NIGHTS.truth;
  const allCardQualityLive = writerHasLive && scheduledHasLive;
  const anyCardQualityLive = writerHasLive || scheduledHasLive;
  const writerGroup: CardQualityGroupState = writerRated
    ? {
        status: "rated",
        thumbsUpPct: liveCardQuality!.writer!.thumbs_up_pct!,
        thumbsUp: liveCardQuality!.writer!.thumbs_up,
        ratings: liveCardQuality!.writer!.ratings,
      }
    : writerUnrated
      ? { status: "unrated", ratings: 0 }
      : {
          status: "rated",
          thumbsUpPct: CARD_QUALITY_14_NIGHTS.writer.thumbsUpPct,
          thumbsUp: CARD_QUALITY_14_NIGHTS.writer.thumbsUp,
          ratings: CARD_QUALITY_14_NIGHTS.writer.ratings,
        };
  const scheduledGroup: CardQualityGroupState = scheduledRated
    ? {
        status: "rated",
        thumbsUpPct: liveCardQuality!.scheduled!.thumbs_up_pct!,
        thumbsUp: liveCardQuality!.scheduled!.thumbs_up,
        ratings: liveCardQuality!.scheduled!.ratings,
      }
    : scheduledUnrated
      ? { status: "unrated", ratings: 0 }
      : {
          status: "rated",
          thumbsUpPct: CARD_QUALITY_14_NIGHTS.scheduled.thumbsUpPct,
          thumbsUp: CARD_QUALITY_14_NIGHTS.scheduled.thumbsUp,
          ratings: CARD_QUALITY_14_NIGHTS.scheduled.ratings,
        };

  const now = useNow();
  const watchHealth = resolveWatcherCounts(watchers, liveSummary, now);
  const watchMeta: FigureTruth | null = watchHealth ? watchHealth.meta : null;

  const studyItems: { id: string; title: string; truth: FigureTruth }[] = [
    ...(cuScorecard?.repeatability
      ? [
          {
            id: "cu-repeatability",
            title: PROGRAM_TOP_COPY.studyCuTitle,
            truth: cuRepeatabilityTruth(cuScorecard.repeatability),
          },
        ]
      : []),
    ...(exam
      ? [
          {
            id: "matching-study",
            title: PROGRAM_TOP_COPY.studyMatchingTitle,
            truth: examTruth(exam),
          },
        ]
      : []),
    ...(combinationsStudy
      ? [
          {
            id: "card-lines-study",
            title: PROGRAM_TOP_COPY.studyCardLinesTitle,
            truth: combinationsStudyTruth(combinationsStudy),
          },
        ]
      : []),
  ];

  return (
    <section
      data-evals-program-top=""
      aria-labelledby="evals-program-top-heading"
      className="rounded-2xl border border-surface-border bg-surface-card p-4 sm:p-5 space-y-4"
    >
      <div className="space-y-2.5" data-evals-metric-group="live">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="evals-program-top-heading" className="text-body-strong text-text-primary">
            {PROGRAM_TOP_COPY.heading}
          </h2>
          <span className="text-micro font-semibold uppercase tracking-wide text-text-secondary">
            {PROGRAM_TOP_COPY.liveGroupHeading}
          </span>
        </div>

        <ol className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
        {/* 1. Calibration leads the list (510: A). */}
        <li
          data-evals-program-row="comes-true"
          data-truth-scope={ready ? ready.truth.kind : undefined}
          className="md:col-span-2 rounded-xl border border-surface-border bg-surface-deep/50 px-3.5 py-3 space-y-1 min-h-[168px] md:min-h-[96px]"
        >
          <div
            className={`flex flex-wrap items-start md:items-center justify-between gap-2${
              forward.status === "loading" ? " min-h-[81px] md:min-h-0" : ""
            }`}
          >
            <span className="text-body-strong text-text-primary">
              {renderExampleDigits(PROGRAM_TOP_COPY.calibrationTitle)}
            </span>
            {ready && <TruthChip truth={ready.truth} />}
          </div>
          <p className="text-caption text-text-secondary">
            {PROGRAM_TOP_COPY.calibrationWhy}{" "}
            {ready && proof ? (
              <>
                {PROGRAM_TOP_COPY.calibrationOffBefore}{" "}
                <Figure truth={ready.truth} value={String(proof.errorPp)} className="font-semibold text-text-primary">
                  {proof.errorText}
                </Figure>{" "}
                {PROGRAM_TOP_COPY.calibrationOffMiddle}{" "}
                <Figure truth={ready.truth} value={String(proof.outcomes)} className="font-semibold text-text-primary">
                  {formatLongOutcomes(proof.outcomes)}
                </Figure>{" "}
                {PROGRAM_TOP_COPY.calibrationOffAfter}
              </>
            ) : (
              <span className="text-text-muted">
                {forward.status === "loading" ? COPY.truthLoading : COPY.truthUnavailable}
              </span>
            )}
          </p>
        </li>

        {/* 2. Everything our sources list */}
        <li
          data-evals-program-row="at-least-once"
          data-truth-scope={coverage.truth.kind}
          className="rounded-xl border border-surface-border bg-surface-deep/50 px-3.5 py-3 space-y-1"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-body-strong text-text-primary">{PROGRAM_TOP_COPY.coverageTitle}</span>
            <TruthChip truth={coverage.truth} />
          </div>
          <p className="text-caption text-text-secondary">{PROGRAM_TOP_COPY.coveragePlan}.</p>
          <p className="text-caption text-text-secondary">
            NBA points, rebounds and assists ·{" "}
            <Figure truth={coverage.truth} value={String(coverage.shown)}>{coverage.shown.toLocaleString("en-US")}</Figure>
            {" "}of{" "}
            <Figure truth={coverage.truth} value={String(coverage.listed)}>{coverage.listed.toLocaleString("en-US")}</Figure>
            {" "}shown before tip-off.{" "}
            <Figure truth={coverage.truth} value={String(coverage.held)}>{coverage.held.toLocaleString("en-US")}</Figure>
            {" "}held and linked across{" "}
            <Figure truth={coverage.truth} value={String(coverage.games)}>{String(coverage.games)}</Figure>
            {" "}games.{" "}
            <span className="whitespace-nowrap">Source {coverage.truth.source.label}.</span>
          </p>
        </li>

        {/* 3. Code is checked before it reaches you */}
        <li
          data-evals-program-row="code-checks"
          className="rounded-xl border border-surface-border bg-surface-deep/50 px-3.5 py-3 space-y-1.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-body-strong text-text-primary">{PROGRAM_TOP_COPY.codeTitle}</span>
            <RepoRefLink repoRef={issueRef(12515)} />
          </div>
          <div className="flex flex-col gap-1 text-caption text-text-secondary">
            {board && biteMeta ? (
              <div data-truth-scope={biteMeta.kind} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span>
                  {PROGRAM_TOP_COPY.codeCaughtBefore}{" "}
                  <Figure truth={biteMeta} value={String(board.bite.caught)} className="font-semibold text-text-primary">
                    {String(board.bite.caught)}
                  </Figure>{" "}
                  {PROGRAM_TOP_COPY.codeOf}{" "}
                  <Figure truth={biteMeta} value={String(board.bite.total)} className="font-semibold text-text-primary">
                    {String(board.bite.total)}
                  </Figure>{" "}
                  {PROGRAM_TOP_COPY.codeBreakagesAfter}
                </span>
                <TruthChip truth={biteMeta} />
              </div>
            ) : (
              watchHealth && (
                <div data-scoreboard-unavailable="true" className="text-accent-danger">
                  Test library scoreboard: unavailable (missing evidence)
                </div>
              )
            )}
            {watchHealth && watchMeta ? (
              <div data-truth-scope={watchMeta.kind} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span>
                  <Figure truth={watchMeta} value={String(watchHealth.working)} className="font-semibold text-text-primary">
                    {String(watchHealth.working)}
                  </Figure>{" "}
                  {PROGRAM_TOP_COPY.codeOf}{" "}
                  <Figure truth={watchMeta} value={String(watchHealth.total)} className="font-semibold text-text-primary">
                    {String(watchHealth.total)}
                  </Figure>{" "}
                  {watchMeta.kind === "live" && watchHealth.reporting !== watchHealth.working
                    ? "site watchers working"
                    : PROGRAM_TOP_COPY.codeWatchersAfter}
                  {watchHealth.overdue > 0 && (
                    <>
                      {" "}
                      <span className="text-text-tertiary">
                        (
                        <Figure truth={watchMeta} value={String(watchHealth.overdue)} className="font-semibold text-text-primary">
                          {String(watchHealth.overdue)}
                        </Figure>{" "}
                        overdue)
                      </span>
                    </>
                  )}
                  {watchMeta.kind === "live" && watchHealth.reporting !== watchHealth.working && (
                    <>
                      {" · "}
                      <Figure truth={watchMeta} value={String(watchHealth.reporting)} className="font-semibold text-text-primary">
                        {String(watchHealth.reporting)}
                      </Figure>{" "}
                      reporting
                    </>
                  )}
                </span>
                <TruthChip truth={watchMeta} />
              </div>
            ) : (
              <div data-watchers-unavailable="true" className="text-accent-danger">
                Live site watchers: unavailable (missing evidence)
              </div>
            )}
          </div>
        </li>

        {/* 4. Speed — 7-day + 24-hour production HTTP log (#14074 / #15603) */}
        <li
          data-evals-program-row="pages-open-fast"
          data-truth-scope={
            allSpeedLive ? "live" : !anySpeedLive ? SPEED_LOG_SAMPLE.truth.kind : undefined
          }
          className="rounded-xl border border-surface-border bg-surface-deep/50 px-3.5 py-3 space-y-1.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-body-strong text-text-primary">{PROGRAM_TOP_COPY.speedTitle}</span>
            {allSpeedLive && liveSpeedTruth ? (
              <TruthChip truth={liveSpeedTruth} />
            ) : !anySpeedLive ? (
              <TruthChip truth={SPEED_LOG_SAMPLE.truth} />
            ) : null}
          </div>
          <p
            data-truth-scope={anySpeedLive && !allSpeedLive ? sevenDayTruth.kind : undefined}
            className="text-caption text-text-secondary"
          >
            {PROGRAM_TOP_COPY.speedSevenDayBefore}{" "}
            <Figure truth={sevenDayTruth} value={String(speed.sevenDay.sharePct)} className="font-semibold text-text-primary">
              {`${speed.sevenDay.sharePct.toFixed(1)}%`}
            </Figure>{" "}
            (
            <Figure truth={sevenDayTruth} value={String(speed.sevenDay.overTwoSec)} className="font-semibold text-text-primary">
              {speed.sevenDay.overTwoSec.toLocaleString("en-US")}
            </Figure>{" "}
            {PROGRAM_TOP_COPY.codeOf}{" "}
            <Figure truth={sevenDayTruth} value={String(speed.sevenDay.reads)} className="font-semibold text-text-primary">
              {speed.sevenDay.reads.toLocaleString("en-US")}
            </Figure>
            , {PROGRAM_TOP_COPY.speedHighestDayLabel}{" "}
            <Figure truth={sevenDayTruth} value={String(speed.sevenDay.maxDaySharePct)} className="font-semibold text-text-primary">
              {`${speed.sevenDay.maxDaySharePct.toFixed(1)}%`}
            </Figure>
            ) ·{" "}
            {speed.sevenDay.sharePct <= SPEED_LOG_SAMPLE.sevenDay.firstStepBarPct
              ? PROGRAM_TOP_COPY.speedClearedFirstStep
              : PROGRAM_TOP_COPY.speedRelatedMissesNote}
            .{" "}
            <time dateTime={speed.sevenDay.windowStart}>
              {formatPacificWindowStamp(speed.sevenDay.windowStart)}
            </time>{" "}
            to{" "}
            <time dateTime={speed.sevenDay.windowEnd}>
              {formatPacificWindowStamp(speed.sevenDay.windowEnd)}
            </time>
            .
            {anySpeedLive && !allSpeedLive && (
              <>
                {" "}
                <TruthChip truth={sevenDayTruth} />
              </>
            )}
          </p>
          <p
            data-truth-scope={
              anySpeedLive && !allSpeedLive && allSpeed24hSameTruth
                ? discoverTruth.kind
                : undefined
            }
            className="text-caption text-text-secondary"
          >
            {PROGRAM_TOP_COPY.speedMeasuredBefore}{" "}
            {PROGRAM_TOP_COPY.speedDiscoverLabel}{" "}
            <Figure truth={discoverTruth} value={String(speed.discover.sharePct)} className="font-semibold text-text-primary">
              {`${speed.discover.sharePct.toFixed(1)}%`}
            </Figure>
            {anySpeedLive && !allSpeedLive && !allSpeed24hSameTruth && (
              <>
                {" "}
                <TruthChip truth={discoverTruth} />
              </>
            )}
            , {PROGRAM_TOP_COPY.speedSearchLabel}{" "}
            <Figure truth={searchTruth} value={String(speed.search.sharePct)} className="font-semibold text-text-primary">
              {`${speed.search.sharePct.toFixed(1)}%`}
            </Figure>
            {anySpeedLive && !allSpeedLive && !allSpeed24hSameTruth && (
              <>
                {" "}
                <TruthChip truth={searchTruth} />
              </>
            )}
            , {PROGRAM_TOP_COPY.speedRelatedLabel}{" "}
            <Figure truth={relatedMarketsTruth} value={String(speed.relatedMarkets.sharePct)} className="font-semibold text-text-primary">
              {`${speed.relatedMarkets.sharePct.toFixed(1)}%`}
            </Figure>
            {speed.relatedMarkets.sharePct > SPEED_LOG_SAMPLE.sevenDay.firstStepBarPct
              ? ` (${PROGRAM_TOP_COPY.speedRelatedMissesNote})`
              : ""}
            {anySpeedLive && !allSpeedLive && !allSpeed24hSameTruth && (
              <>
                {" "}
                <TruthChip truth={relatedMarketsTruth} />
              </>
            )}
            .
            {anySpeedLive && !allSpeedLive && allSpeed24hSameTruth && (
              <>
                {" "}
                <TruthChip truth={discoverTruth} />
              </>
            )}
          </p>
          <p className="text-micro text-text-secondary">{PROGRAM_TOP_COPY.speedCoverageNote}</p>
        </li>

        {/* 5. 14-night player card ratings (#12619 / #15598) */}
        <li
          data-evals-program-row="card-quality"
          data-truth-scope={
            allCardQualityLive
              ? "live"
              : !anyCardQualityLive
                ? CARD_QUALITY_14_NIGHTS.truth.kind
                : undefined
          }
          className="rounded-xl border border-surface-border bg-surface-deep/50 px-3.5 py-3 space-y-1"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-body-strong text-text-primary">{PROGRAM_TOP_COPY.cardQualityTitle}</span>
            {allCardQualityLive && liveCardTruth ? (
              <TruthChip truth={liveCardTruth} />
            ) : !anyCardQualityLive ? (
              <TruthChip truth={CARD_QUALITY_14_NIGHTS.truth} />
            ) : null}
          </div>
          <p className="text-caption text-text-secondary">
            {PROGRAM_TOP_COPY.cardQualityLead}{" "}
            {writerGroup.status === "rated" ? (
              <>
                <Figure truth={writerCardTruth} value={String(writerGroup.thumbsUpPct)} className="font-semibold text-text-primary">
                  {`${writerGroup.thumbsUpPct.toFixed(1)}%`}
                </Figure>{" "}
                {PROGRAM_TOP_COPY.cardQualityWriterLabel} (
                <Figure truth={writerCardTruth} value={String(writerGroup.thumbsUp)}>
                  {String(writerGroup.thumbsUp)}
                </Figure>{" "}
                {PROGRAM_TOP_COPY.codeOf}{" "}
                <Figure truth={writerCardTruth} value={String(writerGroup.ratings)}>
                  {String(writerGroup.ratings)}
                </Figure>
                )
              </>
            ) : (
              <span data-card-quality-unrated="writer">
                {PROGRAM_TOP_COPY.cardQualityWriterLabel} unrated (0 ratings)
              </span>
            )}
            {anyCardQualityLive && !allCardQualityLive && (
              <>
                {" "}
                <TruthChip truth={writerCardTruth} />
              </>
            )}
            ,{" "}
            {scheduledGroup.status === "rated" ? (
              <>
                <Figure truth={scheduledCardTruth} value={String(scheduledGroup.thumbsUpPct)} className="font-semibold text-text-primary">
                  {`${scheduledGroup.thumbsUpPct.toFixed(1)}%`}
                </Figure>{" "}
                {PROGRAM_TOP_COPY.cardQualityScheduledLabel} (
                <Figure truth={scheduledCardTruth} value={String(scheduledGroup.thumbsUp)}>
                  {String(scheduledGroup.thumbsUp)}
                </Figure>{" "}
                {PROGRAM_TOP_COPY.codeOf}{" "}
                <Figure truth={scheduledCardTruth} value={String(scheduledGroup.ratings)}>
                  {String(scheduledGroup.ratings)}
                </Figure>
                )
              </>
            ) : (
              <span data-card-quality-unrated="scheduled">
                {PROGRAM_TOP_COPY.cardQualityScheduledLabel} unrated (0 ratings)
              </span>
            )}
            {anyCardQualityLive && !allCardQualityLive && (
              <>
                {" "}
                <TruthChip truth={scheduledCardTruth} />
              </>
            )}
            .
          </p>
        </li>
      </ol>
      </div>

      {studyItems.length > 0 && (
        <div
          data-evals-metric-group="studies"
          className="border-t border-surface-border pt-3.5 space-y-2"
        >
          <div className="space-y-0.5">
            <h3 className="text-caption-strong text-text-primary">
              {PROGRAM_TOP_COPY.studiesGroupHeading}
            </h3>
            <p className="text-micro text-text-secondary">
              {PROGRAM_TOP_COPY.studiesGroupLead}
            </p>
          </div>
          <ul className="grid grid-cols-1 md:grid-cols-3 gap-2">
            {studyItems.map((studyItem) => (
              <li
                key={studyItem.id}
                data-evals-study-card={studyItem.id}
                data-truth-scope={studyItem.truth.kind}
                className="rounded-xl border border-surface-border bg-surface-elevated/60 px-3 py-2.5 flex flex-wrap items-center justify-between gap-2"
              >
                <span className="text-caption font-medium text-text-primary">{studyItem.title}</span>
                <TruthChip truth={studyItem.truth} study />
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="pt-0.5">
        <a
          href="#gaps"
          data-evals-gaps-link=""
          className="inline-flex min-h-[44px] items-center gap-1.5 text-caption font-medium text-accent-brand hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent-brand rounded-md"
        >
          {PROGRAM_TOP_COPY.gapsLink} <span aria-hidden="true">↓</span>
        </a>
      </div>
    </section>
  );
}

/** Single-moment operational snapshots tucked inside the expandable full record so the top screen stays calm. */
export function EarlySnapshotsSection() {
  return (
    <section
      id="early-snapshots"
      data-evals-posted-observations=""
      aria-labelledby="evals-early-snapshots-heading"
      className="rounded-xl border border-surface-border bg-surface-card p-4 sm:p-5 space-y-3"
    >
      <h2 id="evals-early-snapshots-heading" className="text-body-strong text-text-primary">
        {PROGRAM_TOP_COPY.observationsHeading}
      </h2>
      <div data-evals-observation="discover-mix" data-truth-scope={DISCOVER_MIX_OBSERVATION.truth.kind} className="space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-caption font-semibold text-text-primary">{PROGRAM_TOP_COPY.mixSnapshotTitle}</span>
          <TruthChip truth={DISCOVER_MIX_OBSERVATION.truth} />
        </div>
        <p className="text-caption text-text-secondary">
          {PROGRAM_TOP_COPY.mixSnapshotBeforePolitics}{" "}
          <Figure truth={DISCOVER_MIX_OBSERVATION.truth} value={String(DISCOVER_MIX_OBSERVATION.politicsAndWorldCount)} className="font-semibold text-text-primary">
            {String(DISCOVER_MIX_OBSERVATION.politicsAndWorldCount)}
          </Figure>{" "}
          {PROGRAM_TOP_COPY.codeOf}{" "}
          <Figure truth={DISCOVER_MIX_OBSERVATION.truth} value={String(DISCOVER_MIX_OBSERVATION.cardsChecked)} className="font-semibold text-text-primary">
            {String(DISCOVER_MIX_OBSERVATION.cardsChecked)}
          </Figure>{" "}
          {PROGRAM_TOP_COPY.mixSnapshotAfterPolitics}{" "}
          <Figure truth={DISCOVER_MIX_OBSERVATION.truth} value={String(DISCOVER_MIX_OBSERVATION.politicsAndWorldTarget)}>
            {String(DISCOVER_MIX_OBSERVATION.politicsAndWorldTarget)}
          </Figure>
          );{" "}
          <Figure truth={DISCOVER_MIX_OBSERVATION.truth} value={String(DISCOVER_MIX_OBSERVATION.pastEndDate)} className="font-semibold text-text-primary">
            {String(DISCOVER_MIX_OBSERVATION.pastEndDate)}
          </Figure>{" "}
          {PROGRAM_TOP_COPY.mixSnapshotEndDatesMiddle}{" "}
          <Figure truth={DISCOVER_MIX_OBSERVATION.truth} value={String(DISCOVER_MIX_OBSERVATION.settled)} className="font-semibold text-text-primary">
            {String(DISCOVER_MIX_OBSERVATION.settled)}
          </Figure>{" "}
          {PROGRAM_TOP_COPY.mixSnapshotSettledAfter}{" "}
          <RepoRefLink repoRef={issueRef(14075)} />
        </p>
        <p className="text-micro text-text-secondary">{PROGRAM_TOP_COPY.mixSnapshotNote}</p>
      </div>

      <div data-evals-observation="stored-age" data-truth-scope={STORED_AGE_OBSERVATION.truth.kind} className="space-y-1 border-t border-surface-border pt-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-caption font-semibold text-text-primary">{PROGRAM_TOP_COPY.storedAgeTitle}</span>
          <TruthChip truth={STORED_AGE_OBSERVATION.truth} />
        </div>
        <p className="text-caption text-text-secondary">
          {PROGRAM_TOP_COPY.storedAgeLiveBefore}{" "}
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={String(STORED_AGE_OBSERVATION.liveGamesChecked)} className="font-semibold text-text-primary">
            {String(STORED_AGE_OBSERVATION.liveGamesChecked)}
          </Figure>{" "}
          {PROGRAM_TOP_COPY.storedAgeLiveAfter}{" "}
          {PROGRAM_TOP_COPY.storedAgeFirstSiteLabel}{" "}
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={`${STORED_AGE_OBSERVATION.kalshiLiveMedianSec}s`} className="font-semibold text-text-primary">
            {`${STORED_AGE_OBSERVATION.kalshiLiveMedianSec}s`}
          </Figure>
          /
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={`${STORED_AGE_OBSERVATION.kalshiLiveOldestSec}s`}>
            {`${STORED_AGE_OBSERVATION.kalshiLiveOldestSec}s`}
          </Figure>
          , {PROGRAM_TOP_COPY.storedAgeSecondSiteLabel}{" "}
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={`${STORED_AGE_OBSERVATION.polymarketLiveMedianSec}s`} className="font-semibold text-text-primary">
            {`${STORED_AGE_OBSERVATION.polymarketLiveMedianSec}s`}
          </Figure>
          /
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={`${STORED_AGE_OBSERVATION.polymarketLiveOldestSec}s`}>
            {`${STORED_AGE_OBSERVATION.polymarketLiveOldestSec}s`}
          </Figure>
          ; {PROGRAM_TOP_COPY.storedAgeUpcomingLabel}{" "}
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={`${STORED_AGE_OBSERVATION.polymarketUpcomingMedianHours.toFixed(1)}h`} className="font-semibold text-text-primary">
            {`${STORED_AGE_OBSERVATION.polymarketUpcomingMedianHours.toFixed(1)}h`}
          </Figure>{" "}
          ({PROGRAM_TOP_COPY.storedAgeOldestLabel}{" "}
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={`${STORED_AGE_OBSERVATION.polymarketUpcomingOldestDays.toFixed(1)}d`}>
            {`${STORED_AGE_OBSERVATION.polymarketUpcomingOldestDays.toFixed(1)}d`}
          </Figure>
          ); {PROGRAM_TOP_COPY.storedAgeDiscoverLabel}{" "}
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={String(STORED_AGE_OBSERVATION.discoverOverOneDayCount)} className="font-semibold text-text-primary">
            {String(STORED_AGE_OBSERVATION.discoverOverOneDayCount)}
          </Figure>{" "}
          {PROGRAM_TOP_COPY.codeOf} ~
          <Figure truth={STORED_AGE_OBSERVATION.truth} value={String(STORED_AGE_OBSERVATION.discoverMarketsApprox)}>
            {String(STORED_AGE_OBSERVATION.discoverMarketsApprox)}
          </Figure>
          . <RepoRefLink repoRef={issueRef(14076)} />
        </p>
        <p className="text-micro text-text-secondary">{PROGRAM_TOP_COPY.storedAgeNote}</p>
      </div>

      <OneEvening />
    </section>
  );
}

function RigorStrip() {
  return (
    <section
      data-evals-rigor-strip=""
      aria-labelledby="evals-rigor-heading"
      className="rounded-xl border border-surface-border bg-surface-card p-4 space-y-3"
    >
      <h2 id="evals-rigor-heading" className="text-body-strong text-text-primary">
        {COPY.rigorHeading}
      </h2>
      <ul className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
        {COPY.rigorItems.map((item) => (
          <li
            key={item.label}
            data-evals-rigor-item=""
            className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1"
          >
            <p className="text-caption-strong text-text-primary">{item.label}</p>
            <p className="text-micro text-text-secondary">{item.body}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function TopScreen({
  forward,
  study,
  results,
  watchers,
  board = null,
  liveSummary = null,
  cuScorecard = null,
  exam = null,
  combinationsStudy = null,
}: {
  forward: ForwardRecordState;
  study: ReviewerStudy | null;
  results: ReviewerResults | null;
  watchers: WatcherList | null;
  board?: Scoreboard | null;
  liveSummary?: EvalsLiveSummaryResponse | null;
  cuScorecard?: CuScorecard | null;
  exam?: TwinExam | null;
  combinationsStudy?: CombinationsStudy | null;
}) {
  return (
    <header data-evals-top="" className="space-y-4 md:space-y-5 pt-2 sm:pt-4">
      <div className="space-y-2 max-w-3xl">
        <h1 className="text-title-2 sm:text-title-1 font-semibold tracking-tight text-text-primary">
          {EVALS_PAGE_TITLE}
        </h1>
        <p className="text-body text-text-primary">{COPY.answer}</p>
        <p className="text-caption sm:text-body text-text-secondary">{COPY.sublead}</p>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <TruthCard state={forward} />
        {results && study && <ReviewerCard results={results} study={study} />}
        {watchers && <WatchersCard list={watchers} liveSummary={liveSummary} />}
      </div>
      <RigorStrip />
      <ProgramTopSection
        forward={forward}
        board={board}
        watchers={watchers}
        liveSummary={liveSummary}
        cuScorecard={cuScorecard}
        exam={exam}
        combinationsStudy={combinationsStudy}
      />
    </header>
  );
}
