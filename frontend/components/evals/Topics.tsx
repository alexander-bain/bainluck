"use client";

import { Fragment, type ReactNode } from "react";

import Figure, { Example, Exhibit } from "@/components/evals/Figure";
import RepoRefLink from "@/components/evals/RepoRefLink";
import ResultChip from "@/components/evals/ResultChip";
import TruthChip from "@/components/evals/TruthChip";
import { DOT_CLASS, ReviewerMarks, WatcherAlarms, type Dot } from "@/components/evals/TopScreen";
import type { ForwardRecordState } from "@/components/evals/useForwardRecord";
import {
  COMBINATION_ROUND_ORDER,
  combinationsStudyTruth,
  greatOrKeepCount,
  otherCount,
  waveFiveStudyTruth,
  waveFourStudyTruth,
  waveSevenBStudyTruth,
  waveSixStudyTruth,
  waveThreeStudyTruth,
  type CombinationsStudy,
} from "@/lib/evals/combinationsStudy";
import { COMBINATIONS_COPY, STORY_COPY, TOPIC_COPY, TOP_COPY } from "@/lib/evals/copy";
import { EXAMPLE_AMERICAN_ODDS, EXAMPLE_CONTRACT_CENTS, americanOddsText, americanToPercent } from "@/lib/evals/example";
import { UNGRADED_OUTCOMES_ISSUE, barPointsText } from "@/lib/evals/forwardRecord";
import { reviewerTally, type ReviewerResults } from "@/lib/evals/reviewerResults";
import type { ReviewerStudy } from "@/lib/evals/reviewerStudy";
import { biteTruth, type Scoreboard } from "@/lib/evals/scoreboard";
import { issueRef, pacificDayLabel, type FigureTruth } from "@/lib/evals/truth";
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
  title,
  paragraphs,
  children,
}: {
  id: string;
  title: string;
  paragraphs: readonly string[];
  /** The chapter's picture, if it has one. */
  children?: ReactNode;
}) {
  return (
    <section id={`chapter-${id}`} data-evals-chapter={id} aria-labelledby={`chapter-${id}-title`} className="space-y-3 scroll-mt-4">
      <h2 id={`chapter-${id}-title`} className="text-title-3 text-text-primary">
        {renderIllustrativeTokens(title)}
      </h2>
      {paragraphs.map((text, i) => (
        <p key={i} className="text-body text-text-primary">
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

function PictureCard({ name, scope, children, footer }: { name: string; scope: FigureTruth["kind"]; children: ReactNode; footer: ReactNode }) {
  return (
    <div data-truth-scope={scope} data-chapter-picture={name} className="bg-surface-card rounded-xl border border-surface-border p-4 space-y-3">
      {children}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-micro text-text-secondary">{footer}</div>
    </div>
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

/** Combining markets: three horizontal bars across rounds plus the standalone-part check summary. */
export function CombiningPicture({ study }: { study: CombinationsStudy }) {
  const truth = combinationsStudyTruth(study);
  const w3Truth = waveThreeStudyTruth(study);
  const w4Truth = waveFourStudyTruth(study);
  const w5Truth = waveFiveStudyTruth(study);
  const w6Truth = waveSixStudyTruth(study);
  const w7bTruth = waveSevenBStudyTruth(study);
  const C = TOPIC_COPY.combining;
  const c = study.component_check;
  const w3 = study.wave_three_prospective;
  const w4 = study.wave_four_prospective;
  const w5 = study.wave_five_prospective;
  const w6 = study.wave_six_prospective;
  const w7b = study.wave_seven_b_prospective;
  const renderNum = (figTruth: FigureTruth, value: number, className = "") => (
    <Figure truth={figTruth} value={String(value)} className={className}>
      {value.toLocaleString("en-US")}
    </Figure>
  );
  const n = (value: number, className = "") => renderNum(truth, value, className);
  const n3 = (value: number, className = "") => renderNum(w3Truth, value, className);
  const n4 = (value: number, className = "") => renderNum(w4Truth, value, className);
  const n5 = (value: number, className = "") => renderNum(w5Truth, value, className);
  const n6 = (value: number, className = "") => renderNum(w6Truth, value, className);
  const n7b = (value: number, className = "") => renderNum(w7bTruth, value, className);
  const renderDec = (figTruth: FigureTruth, value: number, className = "") => (
    <Figure truth={figTruth} value={String(value)} className={className}>
      {value.toFixed(3)}
    </Figure>
  );
  const dec4 = (value: number, className = "") => renderDec(w4Truth, value, className);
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
            const good = greatOrKeepCount(row);
            const other = otherCount(row);
            const greatPct = row.total > 0 ? (100 * row.great) / row.total : 0;
            const keepPct = row.total > 0 ? (100 * row.keep) / row.total : 0;
            return (
              <div key={roundId} className="space-y-1" data-combining-round={roundId}>
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-caption">
                  <span className="font-medium text-text-primary">{C.roundLabels[roundId]}</span>
                  <span className="text-text-secondary">
                    {n(good, "font-semibold text-accent-brand")} {C.ofWord} {n(row.total)} {C.greatKeepSuffix} ·{" "}
                    {n(other)} {C.otherSuffix}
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
      <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1" data-combining-synergy="">
        <h4 className="text-caption-strong text-text-primary">{C.synergyHeading}</h4>
        <p className="text-caption text-text-secondary">{C.synergyNote}</p>
        <p className="text-caption text-text-secondary">
          {C.synergyBefore} {n(c.great_combinations, "text-text-primary")} {C.synergyMiddleGreat}{" "}
          {n(c.great_without_great_part, "text-text-primary")} {C.synergyWithoutGreat}{" "}
          {n(c.great_from_all_dull_parts, "text-text-primary")} {C.synergyAllDull}
        </p>
        <p className="text-caption text-text-secondary">
          {C.synergyBeatBefore} {n(c.checked_combinations, "text-text-primary")} {C.synergyBeatMiddle}{" "}
          {n(c.beat_best_part, "text-text-primary")} {C.synergyBeatAfter}{" "}
          {n(c.matched_or_beat_best_part, "text-text-primary")} {C.synergyMatchedAfter}
        </p>
      </div>
      <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1.5" data-combining-wave-three="">
        <h4 className="text-caption-strong text-text-primary">{C.waveThreeHeading}</h4>
        <p className="text-caption text-text-secondary">
          {C.waveThreeLeadBefore} {n3(w3.cumulative_cards, "text-text-primary")}{" "}
          {C.waveThreeLeadAfter}
        </p>
        <ul className="space-y-1 text-caption text-text-secondary">
          <li>
            <span className="font-medium text-text-primary">{C.waveThreeDiscoverLabel}</span>{" "}
            {n3(w3.discover.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n3(greatOrKeepCount(w3.discover.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n3(w3.discover.overall.total)} {C.waveThreeKeepOrGreat}.{" "}
            {C.waveThreeTopVsLiveBefore}{" "}
            {n3(greatOrKeepCount(w3.discover.groups.top_ranked), "text-text-primary")}{" "}
            {C.waveThreeOf} {n3(w3.discover.groups.top_ranked.total)}{" "}
            {C.waveThreeTopVsLiveMiddle}{" "}
            {n3(greatOrKeepCount(w3.discover.groups.live_top), "text-text-primary")}{" "}
            {C.waveThreeOf} {n3(w3.discover.groups.live_top.total)}{" "}
            {C.waveThreeTopVsLiveAfter}
          </li>
          <li>
            <span className="font-medium text-text-primary">{C.waveThreeComboLabel}</span>{" "}
            {n3(w3.combinations.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n3(greatOrKeepCount(w3.combinations.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n3(w3.combinations.overall.total)} {C.waveThreeKeepOrGreat}.{" "}
            {C.waveThreeModelVsControlBefore}{" "}
            {n3(greatOrKeepCount(w3.combinations.groups.verified_model), "text-text-primary")}{" "}
            {C.waveThreeOf} {n3(w3.combinations.groups.verified_model.total)}{" "}
            {C.waveThreeModelVsControlMiddle}{" "}
            {n3(greatOrKeepCount(w3.combinations.groups.matched_control), "text-text-primary")}{" "}
            {C.waveThreeOf} {n3(w3.combinations.groups.matched_control.total)}{" "}
            {C.waveThreeModelVsControlAfter}
          </li>
        </ul>
        <p className="text-micro text-text-secondary">
          {C.waveThreeCaveatBefore} {n3(w3.discover.minutes_before_card_update)}{" "}
          {C.waveThreeCaveatAfter}
        </p>
      </div>
      <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1.5" data-combining-wave-four="">
        <h4 className="text-caption-strong text-text-primary">{C.waveFourHeading}</h4>
        <p className="text-caption text-text-secondary">
          {C.waveFourLeadBefore} {n4(w4.cumulative_cards, "text-text-primary")}{" "}
          {C.waveFourLeadAfter}
        </p>
        <ul className="space-y-1 text-caption text-text-secondary">
          <li>
            <span className="font-medium text-text-primary">{C.waveFourDiscoverLabel}</span>{" "}
            {n4(w4.discover.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n4(greatOrKeepCount(w4.discover.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n4(w4.discover.overall.total)} {C.waveThreeKeepOrGreat}.
          </li>
          <li>
            <span className="font-medium text-text-primary">{C.waveFourComboLabel}</span>{" "}
            {n4(w4.combinations.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n4(greatOrKeepCount(w4.combinations.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n4(w4.combinations.overall.total)} {C.waveThreeKeepOrGreat},{" "}
            {n4(w4.combinations.overall.drop, "text-text-primary")} {C.waveFourDropLabel}.{" "}
            {C.waveFourOrdinaryBefore}
            {n4(w4.combinations.great_from_low_standalone_parts, "text-text-primary")}{" "}
            {C.waveFourOrdinaryAfter}
          </li>
        </ul>
        <p className="text-micro text-text-secondary">
          {C.waveFourRubricBefore} {dec4(w4.combinations.ranking.rubric_auc_great_model, "text-text-primary")}{" "}
          {C.waveFourRubricMiddle} {dec4(w4.combinations.ranking.linear_auc_great_model, "text-text-primary")}{" "}
          {C.waveFourRubricAfter}
        </p>
      </div>
      <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1.5" data-combining-wave-five="">
        <h4 className="text-caption-strong text-text-primary">{C.waveFiveHeading}</h4>
        <p className="text-caption text-text-secondary">
          {C.waveFiveLeadBefore} {n5(w5.cumulative_cards, "text-text-primary")}{" "}
          {C.waveFiveLeadAfter}
        </p>
        <ul className="space-y-1 text-caption text-text-secondary">
          <li>
            <span className="font-medium text-text-primary">{C.waveFiveDiscoverLabel}</span>{" "}
            {n5(w5.discover.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n5(greatOrKeepCount(w5.discover.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n5(w5.discover.overall.total)} {C.waveThreeKeepOrGreat},{" "}
            {n5(w5.discover.overall.fix, "text-text-primary")} {C.waveFiveFixLabel}.
          </li>
          <li>
            <span className="font-medium text-text-primary">{C.waveFiveComboLabel}</span>{" "}
            {n5(w5.combinations.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n5(greatOrKeepCount(w5.combinations.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n5(w5.combinations.overall.total)} {C.waveThreeKeepOrGreat}.
          </li>
        </ul>
        <p className="text-micro text-text-secondary">{C.waveFiveExhaustionNote}</p>
      </div>
      <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1.5" data-combining-wave-six="">
        <h4 className="text-caption-strong text-text-primary">{C.waveSixHeading}</h4>
        <p className="text-caption text-text-secondary">
          {C.waveSixLeadBefore} {n6(w6.cumulative_cards, "text-text-primary")}{" "}
          {C.waveSixLeadAfter}
        </p>
        <ul className="space-y-1 text-caption text-text-secondary">
          <li>
            <span className="font-medium text-text-primary">{C.waveSixDiscoverLabel}</span>{" "}
            {n6(w6.discover.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n6(greatOrKeepCount(w6.discover.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n6(w6.discover.overall.total)} {C.waveThreeKeepOrGreat}.{" "}
            {C.waveSixFreshNoteBefore}{" "}
            {n6(w6.discover.groups.fresh_post_archive.great, "text-text-primary")} {C.waveThreeOf}{" "}
            {n6(w6.discover.groups.fresh_post_archive.total)} {C.waveSixFreshNoteMiddle}{" "}
            {n6(greatOrKeepCount(w6.discover.groups.fresh_post_archive), "text-text-primary")} {C.waveThreeOf}{" "}
            {n6(w6.discover.groups.fresh_post_archive.total)} {C.waveSixFreshNoteAfter}
          </li>
          <li>
            <span className="font-medium text-text-primary">{C.waveSixComboLabel}</span>{" "}
            {n6(w6.combinations.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n6(greatOrKeepCount(w6.combinations.groups.model_candidates), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n6(w6.combinations.groups.model_candidates.total)} {C.waveThreeKeepOrGreat}.
          </li>
        </ul>
        <p className="text-micro text-text-secondary">
          {C.waveSixTopicNoteBefore}{" "}
          {n6(w6.topic_diagnostic.low_interest.dull, "text-text-primary")} {C.waveThreeOf}{" "}
          {n6(w6.topic_diagnostic.low_interest.total)} {C.waveSixTopicNoteMiddle}{" "}
          {n6(greatOrKeepCount(w6.topic_diagnostic.mainstream), "text-text-primary")} {C.waveThreeOf}{" "}
          {n6(w6.topic_diagnostic.mainstream.total)} {C.waveSixTopicNoteAfter}
        </p>
      </div>
      <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1.5" data-combining-wave-seven-b="">
        <h4 className="text-caption-strong text-text-primary">{C.waveSevenBHeading}</h4>
        <p className="text-caption text-text-secondary">
          {C.waveSevenBLeadBefore}{" "}
          {n7b(w7b.discover.overall.total + w7b.combinations.overall.total, "text-text-primary")}{" "}
          {C.waveSevenBLeadMiddle} {n7b(w7b.cumulative_cards, "text-text-primary")}
          {C.waveSevenBLeadAfter}
        </p>
        <ul className="space-y-1 text-caption text-text-secondary">
          <li>
            <span className="font-medium text-text-primary">{C.waveSevenBDiscoverLabel}</span>{" "}
            {n7b(w7b.discover.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n7b(greatOrKeepCount(w7b.discover.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n7b(w7b.discover.overall.total)} {C.waveThreeKeepOrGreat}.{" "}
            {C.waveSevenBFreshGreatBefore}{" "}
            {n7b(w7b.discover.fresh_vs_archived.fresh.great, "text-text-primary")} {C.waveThreeOf}{" "}
            {n7b(w7b.discover.overall.great)} {C.waveSevenBFreshGreatAfter}
          </li>
          <li>
            <span className="font-medium text-text-primary">{C.waveSevenBComboLabel}</span>{" "}
            {n7b(w7b.combinations.overall.great, "text-text-primary")} {C.waveThreeGreat},{" "}
            {n7b(greatOrKeepCount(w7b.combinations.overall), "text-accent-brand font-semibold")}{" "}
            {C.waveThreeOf} {n7b(w7b.combinations.overall.total)} {C.waveThreeKeepOrGreat}.{" "}
            {C.waveSevenBControlNote}
          </li>
        </ul>
      </div>
      <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1" data-combining-trajectory="">
        <h4 className="text-caption-strong text-text-primary">{C.waveFiveTrajectoryHeading}</h4>
        <p className="text-caption text-text-secondary">
          {COMBINATIONS_COPY.waveFive.trajectoryWaveThree}:{" "}
          {renderDec(w3Truth, w3.combinations.ranking.auc_great_model, "text-text-primary font-medium")} ·{" "}
          {COMBINATIONS_COPY.waveFive.trajectoryWaveFour}:{" "}
          {renderDec(w4Truth, w4.combinations.ranking.rubric_auc_great_model, "text-text-primary font-medium")} ·{" "}
          {COMBINATIONS_COPY.waveFive.trajectoryWaveFive}:{" "}
          {renderDec(w5Truth, w5.combinations.ranking.rubric_auc_great_model, "text-text-primary font-medium")} ·{" "}
          {COMBINATIONS_COPY.waveFive.trajectoryWaveSix}:{" "}
          {renderDec(w6Truth, w6.combinations.ranking.rubric_auc_great_model, "text-text-primary font-medium")} ·{" "}
          {COMBINATIONS_COPY.waveFive.trajectoryWaveSevenB}:{" "}
          {renderDec(w7bTruth, w7b.combinations.ranking.rubric_auc_great_model, "text-accent-brand font-semibold")}
        </p>
        <p className="text-micro text-text-secondary">
          {C.waveFiveTrajectoryNoteBefore}{" "}
          {n7b(w7b.combinations.groups.model_pairs.great + w7b.combinations.groups.model_trio.great, "text-text-primary")}{" "}
          {C.waveFiveTrajectoryNoteMiddle}{" "}
          {n7b(w7b.combinations.groups.model_pairs.total + w7b.combinations.groups.model_trio.total, "text-text-primary")}{" "}
          {C.waveFiveTrajectoryNoteAfter}
        </p>
      </div>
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
  const health = watcherHealth(list);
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
    stopped: health.stopped,
    unknown: health.unknown,
  };
  const order: Dot[] = ["problems", "fixed", "stopped", "unknown"];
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
                {n(counts[d])} {C.legend[d]}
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
      </p>
      <ReviewerMarks results={results} study={study} large />
      <p className="text-caption text-text-secondary">
        {C.legendBefore}{" "}
        <Figure truth={{ kind: "last_run", asOf: results.asOf, source: results.planReceipt }} value={String(results.planned / study.cases.length)}>
          {String(results.planned / study.cases.length)}
        </Figure>{" "}
        {C.legendAfter}
      </p>
    </PictureCard>
  );
}
