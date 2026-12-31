"use client";

import Link from "next/link";
import { Fragment, type ReactNode } from "react";

import EvalsRefreshNotice from "@/components/evals/EvalsRefreshNotice";
import Figure, { Example, Exhibit } from "@/components/evals/Figure";
import RepoRefLink from "@/components/evals/RepoRefLink";
import ResultChip from "@/components/evals/ResultChip";
import TruthChip from "@/components/evals/TruthChip";
import { DOT_CLASS, ReviewerMarks, WatcherAlarms, type Dot } from "@/components/evals/TopScreen";
import type { ForwardRecordState } from "@/components/evals/useForwardRecord";
import { useNow } from "@/components/evals/useNow";
import { stalenessHeadline, stalenessInputSentence } from "@/lib/calibrationStaleness";
import {
  COMBINATION_ROUND_ORDER,
  combinationsStudyTruth,
  otherCount,
  waveSevenBStudyTruth,
  waveSixStudyTruth,
  type CombinationsStudy,
} from "@/lib/evals/combinationsStudy";
import {
  cuCoverageTruth,
  cuFaultLibraryTruth,
  cuRepeatabilityTruth,
  cuScorecardTruth,
  type CuScorecard,
} from "@/lib/evals/contentUnderstanding";
import { FORWARD_COPY, STORY_COPY, TOPIC_COPY, TOP_COPY } from "@/lib/evals/copy";
import { EXAMPLE_AMERICAN_ODDS, EXAMPLE_CONTRACT_CENTS, americanOddsText, americanToPercent } from "@/lib/evals/example";
import {
  NORMAL_CADENCE_LINE,
  UNGRADED_OUTCOMES_ISSUE,
  barPointsText,
  isNormalCalibrationCadence,
} from "@/lib/evals/forwardRecord";
import { reviewerTally, type ReviewerResults } from "@/lib/evals/reviewerResults";
import type { ReviewerStudy } from "@/lib/evals/reviewerStudy";
import { biteTruth, type Scoreboard } from "@/lib/evals/scoreboard";
import { issueRef, pacificClockLabel, pacificDayLabel, type FigureTruth, type Truth } from "@/lib/evals/truth";
import { acrossPasses, examTruth, type TwinExam } from "@/lib/evals/twinExam";
import { watcherHealth, type WatcherList } from "@/lib/evals/watchers";

/**
 * THE STORY BELOW THE TOP SCREEN (Alex, Nov 6, 2:04 PM: "tell our ENTIRE story
 * to an interested party in approachable language"). One chapter per step of
 * the stack: a title, a few plain sentences, and at most a picture. No word
 * that needs the glossary appears in a chapter (`topScreen.test.tsx`); the
 * records behind every number sit in one fold at the bottom of the page.
 */
/** Wrap illustrative prose tokens (`70%`, `100`) so `scanEvalsDom` never flags an example as an unlabelled metric. */
export function renderIllustrativeTokens(text: string): ReactNode {
  const parts = text.split(/(70%|100)/);
  if (parts.length === 1) return text;
  return parts.map((part, idx) =>
    part === "70%" || part === "100" ? (
      <span key={idx} data-evals-example="">
        {part}
      </span>
    ) : (
      <Fragment key={idx}>{part}</Fragment>
    )
  );
}

export function Chapter({
  id,
  step,
  title,
  paragraphs,
  children,
}: {
  id: string;
  step?: string;
  title: string;
  paragraphs: readonly string[];
  /** The chapter's picture, if it has one. */
  children?: ReactNode;
}) {
  return (
    <section
      id={`chapter-${id}`}
      data-evals-chapter={id}
      aria-labelledby={`chapter-${id}-title`}
      className="rounded-2xl border border-surface-border bg-surface-card p-5 sm:p-6 space-y-3 scroll-mt-20"
    >
      {step && (
        <div
          data-chapter-step=""
          className="text-micro font-semibold uppercase tracking-[0.06em] text-accent-brand"
        >
          {step}
        </div>
      )}
      <h2 id={`chapter-${id}-title`} className="!mt-1 text-title-3 text-text-primary">
        {renderIllustrativeTokens(title)}
      </h2>
      {paragraphs.map((text, i) => (
        <p key={i} className="text-body text-text-primary max-w-3xl">
          {renderIllustrativeTokens(text)}
        </p>
      ))}
      {children}
    </section>
  );
}

/** One view written two ways, and the one probability we show for both. Illustrative: see `lib/evals/example.ts`. */
export function OddsExample() {
  const C = STORY_COPY;
  const chance = americanToPercent(EXAMPLE_AMERICAN_ODDS);
  const odds = americanOddsText(EXAMPLE_AMERICAN_ODDS);
  const label = `${C.exampleAriaBefore} ${odds} ${C.exampleAriaMiddle} ${EXAMPLE_CONTRACT_CENTS} ${C.exampleAriaCents} ${C.exampleAriaAfter} ${chance}%.`;
  const source = (who: string, what: string) => (
    <div className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2">
      <p className="text-micro text-text-secondary">{who}</p>
      <p className="text-title-3 text-text-primary">{what}</p>
    </div>
  );
  return (
    <div className="bg-surface-card rounded-xl border border-surface-border p-4" data-chapter-picture="example">
      <Example caption={C.exampleLabel} label={label}>
        <div className="flex items-center gap-3" aria-hidden="true">
          <div className="grid flex-1 gap-2">
            {source(C.exampleBetting, odds)}
            {source(C.exampleMarket, `${EXAMPLE_CONTRACT_CENTS}¢`)}
          </div>
          <span className="text-title-3 text-text-secondary">→</span>
          <div className="rounded-lg bg-accent-brand/15 px-4 py-3 text-center">
            <p className="text-micro text-text-secondary">{C.exampleUs}</p>
            <p className="text-title-1 font-semibold text-accent-brand">{chance}%</p>
          </div>
        </div>
      </Example>
    </div>
  );
}

function PictureCard({ name, scope, children, footer }: { name: string; scope: Truth["kind"]; children: ReactNode; footer: ReactNode }) {
  return (
    <div data-truth-scope={scope} data-chapter-picture={name} className="bg-surface-card rounded-xl border border-surface-border p-4 space-y-3">
      {children}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-micro text-text-secondary">{footer}</div>
    </div>
  );
}

function pacificMoment(iso: string | null): string | null {
  if (!iso) return null;
  const day = pacificDayLabel(iso);
  const clock = pacificClockLabel(iso);
  return day && clock ? `${day}, ${clock}` : day;
}

/** Per-source accuracy summary inside Step three, paired with the pooled live record. */
export function SourcesAccuracyPicture({ state }: { state: ForwardRecordState }) {
  const C = TOPIC_COPY.sourcesAccuracy;
  const renderUnavailable = (retry?: (() => void) | null, refreshError?: string | null) => (
    <div
      data-chapter-picture="sources-accuracy"
      data-sources-accuracy-slot="unavailable"
      className="bg-surface-card rounded-xl border border-surface-border p-4 space-y-3"
    >
      <div className="space-y-1">
        <h3 className="text-caption-strong text-text-primary">{C.heading}</h3>
        <p className="text-caption text-text-secondary" data-sources-accuracy-unavailable="">
          {TOP_COPY.truthUnavailable}
        </p>
      </div>
      {refreshError && retry ? (
        <EvalsRefreshNotice
          message={refreshError}
          onRetry={retry}
          testId="sources-accuracy-retry"
        />
      ) : (
        retry && (
          <button
            type="button"
            onClick={retry}
            data-sources-accuracy-retry=""
            className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-elevated px-3 text-caption font-semibold text-text-primary hover:bg-surface-border transition-colors"
          >
            Try again
          </button>
        )
      )}
    </div>
  );
  if (state.status === "loading") {
    return (
      <div
        data-chapter-picture="sources-accuracy"
        data-sources-accuracy-slot="loading"
        className="bg-surface-card rounded-xl border border-surface-border p-4 min-h-[220px]"
      >
        <p className="text-caption text-text-secondary">{TOP_COPY.truthLoading}</p>
      </div>
    );
  }
  if (state.status === "unavailable") {
    return renderUnavailable(state.reason === "error" ? state.onRetry : null);
  }
  const measuredRows = state.view.sourceRows.filter((r) => r.state === "measured" && r.ece !== null);
  const withheldRows = state.view.sourceRows.filter((r) => r.state !== "measured");
  const { proof, staleness } = state.view;
  if (measuredRows.length === 0 && !proof) {
    return renderUnavailable(state.refreshError ? state.onRetry : null, state.refreshError);
  }
  const { truth } = state;
  const staged = staleness ? pacificMoment(staleness.stagedAt) : null;
  const built = staleness ? pacificMoment(staleness.generatedAt) : null;
  return (
    <PictureCard
      name="sources-accuracy"
      scope={truth.kind}
      footer={
        <div className="flex w-full flex-wrap items-center justify-between gap-x-3 gap-y-2">
          <TruthChip truth={truth} />
          <Link
            href="/calibration"
            className="inline-flex min-h-[44px] items-center text-caption font-medium text-accent-brand hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent-brand"
          >
            {C.moreLink}
          </Link>
        </div>
      }
    >
      <div className="space-y-1">
        <h3 className="text-caption-strong text-text-primary">{C.heading}</h3>
        <p className="text-caption text-text-secondary">{C.lead}</p>
      </div>
      {state.refreshError && state.onRetry && (
        <EvalsRefreshNotice
          message={state.refreshError}
          onRetry={state.onRetry}
          testId="sources-accuracy-retry"
        />
      )}
      {staleness && (
        isNormalCalibrationCadence(staleness) ? (
          <p
            role="status"
            data-sources-accuracy-staleness=""
            data-staleness-kind={staleness.kind}
            data-staleness-tone="normal"
            className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-caption text-text-secondary"
          >
            {NORMAL_CADENCE_LINE}
          </p>
        ) : (
          <p
            role="status"
            data-sources-accuracy-staleness=""
            data-staleness-kind={staleness.kind}
            data-staleness-tone="stale"
            className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-caption text-text-secondary"
          >
            <strong className="text-text-primary">{stalenessHeadline(staleness)}</strong>{" "}
            {staleness.kind === "frozen-inputs" && staged && (
              <>
                {FORWARD_COPY.stagedBefore} <time dateTime={staleness.stagedAt ?? undefined}>{staged}</time>.
              </>
            )}
            {staleness.kind === "last-good" && built && (
              <>
                {FORWARD_COPY.builtBefore} <time dateTime={staleness.generatedAt ?? undefined}>{built}</time>.
              </>
            )}
            {staleness.kind === "undisclosed" && stalenessInputSentence(staleness)}
          </p>
        )
      )}
      <Exhibit truth={truth} label={C.chartLabel}>
        <div className="space-y-2">
          {measuredRows.map((row) => {
            const ece = row.ece as number;
            return (
              <div
                key={row.provider}
                data-source-row={row.provider}
                data-row-state={row.state}
                className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2"
              >
                <div className="min-w-0 flex flex-wrap items-baseline gap-x-1.5">
                  <span className="text-body font-medium text-text-primary">{row.label}</span>
                  <span aria-hidden="true" className="text-text-secondary">
                    ·
                  </span>
                  <span className="text-caption text-text-secondary whitespace-nowrap">
                    <Figure truth={truth} value={String(row.n)}>
                      {row.n.toLocaleString("en-US")}
                    </Figure>{" "}
                    {C.outcomesLabel}
                  </span>
                </div>
                <div className="text-body text-text-primary">
                  <Figure truth={truth} value={String(ece)} className="text-title-3 font-semibold text-accent-brand">
                    {ece.toFixed(1)}
                  </Figure>{" "}
                  <span className="text-caption text-text-secondary">{C.pointsOffAfter}</span>
                </div>
              </div>
            );
          })}
          {proof && (
            <div
              data-sources-pooled=""
              className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-lg border border-surface-border bg-surface-card px-3 py-2"
            >
              <div className="min-w-0 flex flex-wrap items-baseline gap-x-1.5">
                <span className="text-body font-semibold text-text-primary">{C.pooledLabel}</span>
                <span aria-hidden="true" className="text-text-secondary">
                  ·
                </span>
                <span className="text-caption text-text-secondary whitespace-nowrap">
                  <Figure truth={truth} value={String(proof.outcomes)}>
                    {proof.outcomesText}
                  </Figure>{" "}
                  {C.outcomesLabel}
                </span>
              </div>
              <div className="text-body text-text-primary">
                <Figure truth={truth} value={String(proof.errorPp)} className="text-title-3 font-semibold text-text-primary">
                  {proof.errorText}
                </Figure>{" "}
                <span className="text-caption text-text-secondary">{C.pointsOffAfter}</span>
              </div>
            </div>
          )}
        </div>
      </Exhibit>
      {withheldRows.length > 0 && (
        <div
          className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 space-y-1.5"
          data-sources-withheld=""
        >
          <p className="text-caption text-text-secondary">{C.withheldNote}</p>
          <ul className="flex flex-wrap gap-1.5">
            {withheldRows.map((row) => (
              <li
                key={row.provider}
                data-source-row={row.provider}
                data-row-state={row.state}
                className="inline-flex items-center gap-1.5 rounded-full border border-surface-border bg-surface-card px-2.5 py-0.5 text-micro text-text-secondary"
              >
                <span className="font-medium text-text-primary">{row.label}</span>
                <span aria-hidden="true">·</span>
                <span>{C.notRankedLabel}.</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </PictureCard>
  );
}

/** Probabilities, kind by kind: one square per kind of market, green when it comes within the payload's own bar. */
export function KindsPicture({ state }: { state: ForwardRecordState }) {
  if (state.status === "loading") {
    return (
      <div
        data-chapter-picture="kinds"
        data-kinds-slot="loading"
        className="bg-surface-card rounded-xl border border-surface-border p-4 min-h-[487px] md:min-h-[302px] lg:min-h-[249px]"
      >
        <p className="text-caption text-text-secondary">{TOP_COPY.truthLoading}</p>
      </div>
    );
  }
  if (state.status !== "ready" || !state.view.categories) return null;
  const { truth } = state;
  const { atBar, total, barPp } = state.view.categories;
  const outsideSlices = state.view.categorySlices.filter((s) => s.status !== "at_bar");
  const C = TOPIC_COPY.probabilities;
  const n = (value: number, text = String(value), className = "") => (
    <Figure truth={truth} value={String(value)} className={className}>
      {text}
    </Figure>
  );
  const squareState = (i: number): "inside" | "uncertain" | "partly_ungraded" | "outside" => {
    if (i < atBar) return "inside";
    const s = outsideSlices[i - atBar];
    if (!s) return "outside";
    if (s.status === "over_bar") return "outside";
    if (s.status === "partly_ungraded") return "partly_ungraded";
    return "uncertain";
  };
  const squareClass = (kind: "inside" | "uncertain" | "partly_ungraded" | "outside") => {
    if (kind === "inside") return "bg-accent-brand";
    if (kind === "outside") return "bg-accent-danger";
    return "border border-surface-border bg-surface-elevated";
  };
  return (
    <PictureCard name="kinds" scope={truth.kind} footer={<TruthChip truth={truth} />}>
      <p className="text-caption text-text-secondary">{C.kindsBefore}</p>
      <Exhibit truth={truth} label={C.kindsLabel}>
        <div className="flex flex-wrap gap-1.5" aria-hidden="true" data-kinds-at-bar={atBar} data-kinds-total={total}>
          {Array.from({ length: total }, (_, i) => {
            const k = squareState(i);
            return <span key={i} data-kind-square={k} className={`h-7 w-7 rounded-md ${squareClass(k)}`} />;
          })}
        </div>
      </Exhibit>
      <p className="text-body text-text-primary">
        {n(atBar, String(atBar), "text-title-3")} {C.kindsOf} {n(total)} {C.kindsInsideBefore} {n(barPp, barPointsText(barPp))}{" "}
        {C.kindsInsideAfter}
      </p>
      <p className="text-caption text-text-secondary" data-kinds-note="">
        {C.kindsRestBefore}
        <RepoRefLink repoRef={issueRef(UNGRADED_OUTCOMES_ISSUE)} />
        {C.kindsRestAfter}
      </p>
    </PictureCard>
  );
}

/**
 * The matcher's exam, as two bars, under its result: FAIL stays FAIL. The bars
 * name their three tries, and the rule the red one counts is said in words,
 * since a short red bar under FAIL reads as a contradiction without it.
 */
export function ExamPicture({ exam }: { exam: TwinExam }) {
  const truth = examTruth(exam);
  const C = TOPIC_COPY.matching;
  const [foundLo, foundHi] = acrossPasses(exam, (p) => p.test.perRelation.twin.recall.k);
  const [wrongLo, wrongHi] = acrossPasses(exam, (p) => p.test.wrongMerges);
  const real = exam.perPass["1"].test.perRelation.twin.recall.n;
  const pairs = exam.perPass["1"].test.expected;
  const n = (value: number, className = "") => (
    <Figure truth={truth} value={String(value)} className={className}>
      {value.toLocaleString("en-US")}
    </Figure>
  );
  const range = (lo: number, hi: number) =>
    lo === hi ? (
      n(lo, "text-title-3")
    ) : (
      <>
        {n(lo, "text-title-3")} {C.or} {n(hi, "text-title-3")}
      </>
    );
  const bar = (part: number, whole: number, tone: string, kind: string) => (
    <div className="h-3 w-full overflow-hidden rounded-full bg-surface-elevated" data-exam-bar={kind}>
      <div className={`h-full rounded-full ${tone}`} style={{ width: `${whole > 0 ? (100 * part) / whole : 0}%` }} />
    </div>
  );
  return (
    <PictureCard name="exam" scope={truth.kind} footer={<TruthChip truth={truth} />}>
      <div className="flex items-center gap-2">
        <ResultChip result={exam.result} />
        <span className="text-body text-text-primary">{exam.result === "pass" ? C.passed : C.failed}</span>
      </div>
      <p className="text-caption text-text-secondary" data-exam-tries="">
        {C.triesBefore} {n(pairs)} {C.triesAfter}
      </p>
      <Exhibit truth={truth} label={C.label}>
        <div className="space-y-3">
          <div className="space-y-1">
            <p className="text-caption text-text-secondary">
              {C.foundBefore} {range(foundLo, foundHi)} {C.foundOf} {n(real)} {C.foundAfter}
            </p>
            {bar(foundLo, real, "bg-accent-brand", "found")}
          </div>
          <div className="space-y-1">
            <p className="text-caption text-text-secondary">
              {C.wrongBefore} {range(wrongLo, wrongHi)} {C.wrongAfter}
            </p>
            {bar(wrongHi, pairs, "bg-accent-danger", "wrong")}
          </div>
        </div>
      </Exhibit>
      <p className="text-caption text-text-secondary" data-exam-why="">
        {C.why}
      </p>
    </PictureCard>
  );
}

/** Combining markets: clean horizontal stacked bars plus one honest comparison callout. */
export function CombiningPicture({ study }: { study: CombinationsStudy }) {
  const truth = combinationsStudyTruth(study);
  const w6Truth = waveSixStudyTruth(study);
  const w7bTruth = waveSevenBStudyTruth(study);
  const C = TOPIC_COPY.combining;
  const w6Ctrl = study.wave_six_prospective.combinations.groups.matched_control;
  const w7bCtrl = study.wave_seven_b_prospective.combinations.groups.matched_control;
  const renderNum = (figTruth: FigureTruth, value: number, className = "") => (
    <Figure truth={figTruth} value={String(value)} className={className}>
      {value.toLocaleString("en-US")}
    </Figure>
  );
  const n = (value: number, className = "") => renderNum(truth, value, className);
  return (
    <PictureCard name="combining" scope={truth.kind} footer={<TruthChip truth={truth} />}>
      <div className="space-y-1">
        <h3 className="text-caption-strong text-text-primary">{C.heading}</h3>
        <p className="text-caption text-text-secondary">{C.lead}</p>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-micro text-text-secondary">
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-sm bg-accent-brand" />
          {C.legendGreat}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-sm bg-accent-brand/50" />
          {C.legendKeep}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-sm border border-surface-border bg-surface-deep" />
          {C.legendOther}
        </span>
      </div>
      <Exhibit truth={truth} label={C.chartLabel}>
        <div className="space-y-3">
          {COMBINATION_ROUND_ORDER.map((roundId) => {
            const row = study.rounds[roundId];
            const other = otherCount(row);
            const greatPct = row.total > 0 ? (100 * row.great) / row.total : 0;
            const keepPct = row.total > 0 ? (100 * row.keep) / row.total : 0;
            return (
              <div key={roundId} className="space-y-1" data-combining-round={roundId}>
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-caption">
                  <span className="font-medium text-text-primary">{C.roundLabels[roundId]}</span>
                  <span className="text-text-secondary">
                    {n(row.great, "font-semibold text-accent-brand")} {C.legendGreat} ·{" "}
                    {n(row.keep, "font-semibold text-text-primary")} {C.legendKeep} ·{" "}
                    {n(other)} {C.otherSuffix} ({C.ofWord} {n(row.total)})
                  </span>
                </div>
                <div
                  className="flex h-3 w-full overflow-hidden rounded-full border border-surface-border bg-surface-deep"
                  data-combining-bar={roundId}
                  aria-hidden="true"
                >
                  {row.great > 0 && (
                    <div className="h-full bg-accent-brand" style={{ width: `${greatPct}%` }} />
                  )}
                  {row.keep > 0 && (
                    <div className="h-full bg-accent-brand/50" style={{ width: `${keepPct}%` }} />
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </Exhibit>
      <p
        className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-caption text-text-secondary"
        data-combining-random-callout=""
      >
        {C.randomCalloutBefore}{" "}
        {renderNum(w6Truth, w6Ctrl.great, "font-semibold text-text-primary")} {C.randomCalloutMiddle}{" "}
        {renderNum(w6Truth, w6Ctrl.total)} {C.randomCalloutWaveSevenBefore}{" "}
        {renderNum(w7bTruth, w7bCtrl.great, "font-semibold text-text-primary")} {C.ofWord}{" "}
        {renderNum(w7bTruth, w7bCtrl.total)} {C.randomCalloutWaveSevenAfter}
      </p>
    </PictureCard>
  );
}

/** Our own tests: one block per planted breakage, green when a test caught it, and the honest limit beside it. */
export function BreakagesPicture({ board }: { board: Scoreboard }) {
  const truth = biteTruth(board);
  if (!truth.asOf) return null;
  const C = TOPIC_COPY.tests;
  const { total, caught, realCode } = board.bite;
  const n = (value: number, className = "") => (
    <Figure truth={truth} value={String(value)} className={className}>
      {value.toLocaleString("en-US")}
    </Figure>
  );
  return (
    <PictureCard name="breakages" scope={truth.kind} footer={<TruthChip truth={truth} />}>
      <p className="text-body text-text-primary">
        {C.caughtBefore} {n(caught, "text-title-3")} {C.caughtOf} {n(total)} {C.caughtAfter}
      </p>
      <Exhibit truth={truth} label={C.label}>
        {/* Rows of ten, so the count can be read off the picture. */}
        <div className="grid w-fit grid-cols-10 gap-1" aria-hidden="true">
          {Array.from({ length: total }, (_, i) => (
            <span
              key={i}
              data-breakage={i < caught ? "caught" : "missed"}
              className={`h-5 w-5 rounded-sm ${i < caught ? "bg-accent-brand" : "bg-accent-danger"}`}
            />
          ))}
        </div>
      </Exhibit>
      {/* The limit is said only while it is true, as the meter in the fold says it. */}
      <p className="text-caption text-text-secondary" data-breakages-limit="">
        {realCode === 0 ? (
          C.honest
        ) : (
          <>
            {n(realCode)} {C.realOf} {n(total)} {C.realAfter}
          </>
        )}
      </p>
    </PictureCard>
  );
}

/** The checks, larger: one alarm per check, the working count, and a legend with counts. */
export function ChecksPicture({ list }: { list: WatcherList }) {
  const now = useNow();
  const health = watcherHealth(list, now);
  const truth: FigureTruth = { kind: "reviewed", asOf: list.reviewedAt, source: list.scheduleSource };
  const C = TOPIC_COPY.checks;
  const n = (value: number, className = "") => (
    <Figure truth={truth} value={String(value)} className={className}>
      {String(value)}
    </Figure>
  );
  const counts: Record<Dot, number> = {
    problems: health.foundProblems,
    fixed: health.foundFixed,
    overdue: health.overdue,
    stopped: health.stopped,
    unknown: health.unknown,
  };
  const order: Dot[] = ["problems", "fixed", "overdue", "stopped", "unknown"];
  const legendLabel: Record<Dot, string> = {
    ...C.legend,
    overdue: "overdue (last recorded run is too old)",
  };
  return (
    <PictureCard name="checks" scope={truth.kind} footer={<TruthChip truth={truth} />}>
      <p className="text-body text-text-primary">
        {n(health.working, "text-title-3")} {C.of} {n(health.total)} {C.workingAfter}
      </p>
      <WatcherAlarms list={list} large />
      <ul className="space-y-1 text-caption text-text-primary" data-checks-legend="">
        {order
          .filter((d) => counts[d] > 0)
          .map((d) => (
            <li key={d} className="flex items-center gap-2" data-checks-legend-row={d}>
              <span aria-hidden="true" className={`inline-block h-3 w-3 shrink-0 rounded-full bg-current ${DOT_CLASS[d]}`} />
              <span>
                {n(counts[d])} {legendLabel[d]}
                {d === "unknown" && (
                  <>
                    {" "}
                    <time dateTime={list.sinceAt}>{pacificDayLabel(list.sinceAt)}</time>
                  </>
                )}
              </span>
            </li>
          ))}
      </ul>
    </PictureCard>
  );
}

/** The reviewer study, larger: the bugs and decoys, and what it has caught so far. */
export function ReviewerPicture({ results, study }: { results: ReviewerResults; study: ReviewerStudy }) {
  const tally = reviewerTally(results, study);
  const truth: FigureTruth = { kind: "last_run", asOf: results.asOf, source: results.receipt };
  const C = TOPIC_COPY.reviewer;
  const noResult = results.planned - results.results.length;
  const n = (value: number, className = "") => (
    <Figure truth={truth} value={String(value)} className={className}>
      {String(value)}
    </Figure>
  );
  return (
    <PictureCard name="reviewer" scope={truth.kind} footer={<TruthChip truth={truth} showClock />}>
      <p className="text-body text-text-primary" data-review-kind="mistakes">
        {tally.mistakes.reviewed > 0 ? (
          <>
            {TOP_COPY.reviewerCaughtBefore} {n(tally.mistakes.right, "text-title-3")} {TOP_COPY.reviewerCaughtMiddle}{" "}
            {n(tally.mistakes.reviewed, "text-title-3")} {TOP_COPY.reviewerCaughtAfter}
          </>
        ) : (
          TOP_COPY.reviewerNoneChecked
        )}
        {tally.harmless.reviewed > 0 && (
          <>
            . {C.passedBefore} {n(tally.harmless.right, "text-title-3")} {C.passedOf}{" "}
            {n(tally.harmless.reviewed, "text-title-3")} {C.passedAfter}
          </>
        )}
      </p>
      <ReviewerMarks results={results} study={study} large />
      <p className="text-caption text-text-secondary">
        {C.legendBefore}{" "}
        <Figure truth={{ kind: "last_run", asOf: results.asOf, source: results.planReceipt }} value={String(results.planned / study.cases.length)}>
          {String(results.planned / study.cases.length)}
        </Figure>{" "}
        {C.legendAfter}
        {noResult > 0 && (
          <>
            {" "}
            {n(noResult)} {TOP_COPY.reviewerNoResultOf} {n(results.planned)} {TOP_COPY.reviewerNoResultAfter}
          </>
        )}
      </p>
    </PictureCard>
  );
}

/** Market Understanding chapter picture: committed checkpoints and zero-AI permanent checks. */
export function UnderstandingPicture({ scorecard }: { scorecard: CuScorecard }) {
  const C = TOPIC_COPY.understanding;
  const cov = scorecard.coverage;
  const rep = scorecard.repeatability;
  const lib = scorecard.faultLibrary;
  if (!cov && !rep && !lib) return null;
  const scorecardTruth = cuScorecardTruth(scorecard);
  const covTruth = cov ? cuCoverageTruth(cov) : null;
  const repTruth = rep ? cuRepeatabilityTruth(rep) : null;
  const libTruth = lib ? cuFaultLibraryTruth(lib) : null;
  return (
    <PictureCard
      name="understanding"
      scope={scorecardTruth.kind}
      footer={<span>{scorecard.status === "measured" ? C.measuredNote : C.plannedNote}</span>}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-caption-strong text-text-primary">{C.heading}</p>
        <TruthChip truth={scorecardTruth} />
      </div>
      <div className="grid gap-2.5 sm:grid-cols-3">
        {cov && covTruth && (
          <div
            data-understanding-tile="coverage"
            data-truth-scope={covTruth.kind}
            className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-2"
          >
            <div className="space-y-1">
              <p className="text-micro text-text-secondary">{C.coverageLabel}</p>
              <p className="text-body text-text-primary">
                <Figure truth={covTruth} value={String(cov.profiledMarkets)} className="text-title-3 font-semibold text-accent-brand">
                  {cov.profiledMarkets.toLocaleString("en-US")}
                </Figure>{" "}
                <span className="text-caption text-text-secondary">
                  {C.coverageOf}{" "}
                  <Figure truth={covTruth} value={String(cov.checkedMarkets)}>
                    {cov.checkedMarkets.toLocaleString("en-US")}
                  </Figure>{" "}
                  {C.coverageChecked}
                </span>
              </p>
            </div>
            <TruthChip truth={covTruth} />
          </div>
        )}
        {rep && repTruth && (
          <div
            data-understanding-tile="repeatability"
            data-truth-scope={repTruth.kind}
            className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-2"
          >
            <div className="space-y-1">
              <p className="text-micro text-text-secondary">{C.repeatLabel}</p>
              <p className="text-body text-text-primary">
                <Figure truth={repTruth} value={String(rep.changedMarkets)} className="text-title-3 font-semibold text-text-primary">
                  {rep.changedMarkets.toLocaleString("en-US")}
                </Figure>{" "}
                <span className="text-caption text-text-secondary">
                  {C.repeatOf}{" "}
                  <Figure truth={repTruth} value={String(rep.totalMarkets)}>
                    {rep.totalMarkets.toLocaleString("en-US")}
                  </Figure>{" "}
                  {C.repeatMarkets}
                </span>
              </p>
            </div>
            <TruthChip truth={repTruth} />
          </div>
        )}
        {lib && libTruth && (
          <div
            data-understanding-tile="fault-library"
            data-truth-scope={libTruth.kind}
            className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-2"
          >
            <div className="space-y-1">
              <p className="text-micro text-text-secondary">{C.faultLabel}</p>
              <p className="text-body text-text-primary">
                <Figure truth={libTruth} value={String(lib.totalCases)} className="text-title-3 font-semibold text-accent-brand">
                  {lib.totalCases.toLocaleString("en-US")}
                </Figure>{" "}
                <span className="text-caption text-text-secondary">
                  {C.faultExamples}{" "}
                  <Figure truth={libTruth} value={String(lib.groupCount)}>
                    {String(lib.groupCount)}
                  </Figure>{" "}
                  {C.faultGroups} (
                  <Figure truth={libTruth} value={String(lib.modelCalls)}>
                    {String(lib.modelCalls)}
                  </Figure>{" "}
                  {C.faultAiCalls})
                </span>
              </p>
            </div>
            <TruthChip truth={libTruth} />
          </div>
        )}
      </div>
    </PictureCard>
  );
}
