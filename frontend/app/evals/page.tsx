"use client";

import Link from "next/link";
import CombinationsSection from "@/components/evals/CombinationsSection";
import ContentUnderstandingSection from "@/components/evals/ContentUnderstandingSection";
import EvalsSection from "@/components/evals/EvalsSection";
import ExamSection from "@/components/evals/ExamSection";
import ForwardRecordSection from "@/components/evals/ForwardRecordSection";
import FunScoreboard, { FUN_TITLE } from "@/components/evals/FunScoreboard";
import GapList from "@/components/evals/GapList";
import LadderSection from "@/components/evals/LadderSection";
import NeedsListSection from "@/components/evals/NeedsListSection";
import ReadingGuide from "@/components/evals/ReadingGuide";
import RelationReportCard from "@/components/evals/RelationReportCard";
import RunTimeline from "@/components/evals/RunTimeline";
import SiblingFamilyExamSection from "@/components/evals/SiblingFamilyExamSection";
import SourceList from "@/components/evals/SourceList";
import TestLibrary from "@/components/evals/TestLibrary";
import TestsForTheTests, { BiteMeter } from "@/components/evals/TestsForTheTests";
import TopScreen, { EarlySnapshotsSection } from "@/components/evals/TopScreen";
import { BreakagesPicture, Chapter, ChecksPicture, CombiningPicture, ExamPicture, KindsPicture, OddsExample, ReviewerPicture, SourcesAccuracyPicture, UnderstandingPicture } from "@/components/evals/Topics";
import Watchers from "@/components/evals/Watchers";
import { useForwardRecord } from "@/components/evals/useForwardRecord";
import { useEvalsGroupings } from "@/components/evals/useEvalsGroupings";
import { useEvalsLadderGrades } from "@/components/evals/useEvalsLadderGrades";
import { mergeWatchersWithLiveSummary, useEvalsLiveSummary } from "@/components/evals/useEvalsLiveSummary";
import { useEvalsSearch } from "@/components/evals/useEvalsSearch";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import {
  COMBINATIONS_COPY,
  CONFUSION_COPY,
  CU_SCORECARD_COPY,
  EVALS_PAGE_TITLE,
  EXAM_COPY,
  FORWARD_COPY,
  GAPS_COPY,
  LIBRARY_COPY,
  READING_COPY,
  SOURCES_COPY,
  TESTS_FOR_TESTS_COPY,
  TIMELINE_COPY,
  STORY_COPY,
  WATCHERS_COPY,
} from "@/lib/evals/copy";
import { loadCombinationsStudy } from "@/lib/evals/combinationsStudy";
import { loadCuScorecard } from "@/lib/evals/contentUnderstanding";
import { loadFunBoard } from "@/lib/evals/funScoreboard";
import { GAPS, GAPS_REVIEWED_AT } from "@/lib/evals/gaps";
import { loadReviewerResults } from "@/lib/evals/reviewerResults";
import { loadReviewerStudy } from "@/lib/evals/reviewerStudy";
import { loadRuns } from "@/lib/evals/runs";
import { loadScoreboard } from "@/lib/evals/scoreboard";
import { loadSiblingFamilyExam } from "@/lib/evals/siblingFamilyExam";
import { loadExam } from "@/lib/evals/twinExam";
import { loadWatchers } from "@/lib/evals/watchers";
import { sourcesFor, type EvalsSectionId } from "@/lib/evals/sources";

/**
 * /evals — "How Bain Luck tests itself" (#12102).
 *
 * Built a section at a time from the plan on #11951 (Decide 43-A). A section
 * that has no data yet is absent, not empty. S1 carried the hero, the gaps, the
 * reading guide and the sources; S3 the exams on the record, the live forward
 * record and its hero tile; S4 the test library, the tests for the tests and
 * their hero tile; S5 the checks that run on their own; S2 the twin exam's
 * gates, its report card and its hero tile, from Builder B's scorer record.
 *
 * Since Alex's Nov 6 goal the page opens with the top screen (one plain answer
 * and three pictures) and then tells the whole story in plain words, one
 * chapter per step of the stack, each with at most a picture (Alex, 2:04 PM:
 * "tell our ENTIRE story to an interested party in approachable language").
 * The gaps stay open; every section above sits in one "full record" fold at
 * the bottom. No word that needs the glossary appears outside it, and none of
 * our internal names appears anywhere a reader looks (`topScreen.test.tsx`).
 *
 * Truth rules, each enforced by a test under `lib/evals/__tests__/` and
 * `components/evals/__tests__/`: every number renders through `Figure` with a
 * truth kind, an as-of time and a source link; a PLANNED item renders no figure;
 * a verdict is read from its record, never recomputed; held-out results are
 * counts only.
 */

/** The sections on the page, in order. Sources list only what these read. */
const EXAM = loadExam();
const SIBLING_EXAM = loadSiblingFamilyExam();
const COMBINATIONS_STUDY = loadCombinationsStudy();
const RUNS = loadRuns();
const SCOREBOARD = loadScoreboard();
const REVIEWER_STUDY = loadReviewerStudy();
const WATCHERS = loadWatchers();
const REVIEWER_RESULTS = loadReviewerResults(REVIEWER_STUDY);
const CU_SCORECARD = loadCuScorecard();

const PUBLIC_GAPS = GAPS.filter((gap) => Boolean(gap.target));

const SECTIONS_ON_PAGE: readonly EvalsSectionId[] = [
  "fun-picks",
  "forward-record",
  ...(EXAM ? (["exam", "confusion"] as const) : []),
  ...(COMBINATIONS_STUDY ? (["combinations-study"] as const) : []),
  ...(CU_SCORECARD ? (["market-understanding"] as const) : []),
  "timeline",
  ...(REVIEWER_STUDY ? (["tests-for-tests"] as const) : []),
  ...(SCOREBOARD ? (["test-library"] as const) : []),
  ...(WATCHERS ? (["watchers"] as const) : []),
  "gaps",
];

const SECTION_TITLES: Record<EvalsSectionId, string> = {
  "fun-picks": FUN_TITLE,
  exam: EXAM_COPY.title,
  confusion: CONFUSION_COPY.title,
  "combinations-study": COMBINATIONS_COPY.title,
  "market-understanding": CU_SCORECARD_COPY.title,
  timeline: TIMELINE_COPY.title,
  "forward-record": FORWARD_COPY.title,
  "test-library": LIBRARY_COPY.title,
  "tests-for-tests": TESTS_FOR_TESTS_COPY.title,
  watchers: WATCHERS_COPY.title,
  gaps: GAPS_COPY.title,
};

export default function EvalsPage() {
  // Its own page type (Fable, 42-A, on PR #12114), so /evals views, scroll
  // depth and engagement never count toward /about's.
  usePageTracking({ pageType: "evals", pageTitle: EVALS_PAGE_TITLE });
  useScrollDepth({ pageType: "evals" });
  useEngagementTime({ pageType: "evals" });
  const forward = useForwardRecord();
  const liveSummaryState = useEvalsLiveSummary();
  const liveSummary = liveSummaryState.status === "live" ? liveSummaryState.data : null;
  const activeWatchers = mergeWatchersWithLiveSummary(WATCHERS, liveSummary);
  const ladderGradesState = useEvalsLadderGrades();
  const searchEvalState = useEvalsSearch();
  const groupingsState = useEvalsGroupings();

  const JUMP_ITEMS = [
    { href: "#chapter-sources", label: STORY_COPY.jumpLinks.sources },
    { href: "#chapter-understanding", label: STORY_COPY.jumpLinks.understanding },
    { href: "#chapter-matching", label: STORY_COPY.jumpLinks.matching },
    { href: "#chapter-combining", label: STORY_COPY.jumpLinks.combining },
    { href: "#chapter-curating", label: STORY_COPY.jumpLinks.curating },
    { href: "#chapter-coming-true", label: STORY_COPY.jumpLinks.comingTrue },
    { href: "#chapter-code", label: STORY_COPY.jumpLinks.code },
    { href: "#chapter-live-checks", label: STORY_COPY.jumpLinks.liveChecks },
    { href: "#gaps", label: STORY_COPY.jumpLinks.gaps },
  ] as const;

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 space-y-6 sm:space-y-8 pb-12 overflow-x-hidden" data-testid="evals-page">
      <TopScreen
        forward={forward}
        study={REVIEWER_STUDY}
        results={REVIEWER_RESULTS}
        watchers={activeWatchers}
        board={SCOREBOARD}
        liveSummary={liveSummary}
        cuScorecard={CU_SCORECARD}
        exam={EXAM}
        combinationsStudy={COMBINATIONS_STUDY}
      />

      <nav
        aria-label={STORY_COPY.jumpLabel}
        data-evals-jump-strip=""
        className="-mx-4 px-4 sm:mx-0 sm:px-0 overflow-x-auto scrollbar-hide"
      >
        <ul className="flex items-center gap-2 min-w-max py-0.5">
          {JUMP_ITEMS.map((item) => (
            <li key={item.href}>
              <a
                href={item.href}
                className="inline-flex min-h-[44px] items-center rounded-full border border-surface-border bg-surface-card px-4 text-caption font-medium text-text-secondary hover:bg-surface-elevated hover:text-text-primary transition-colors whitespace-nowrap focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent-brand"
              >
                {item.label}
              </a>
            </li>
          ))}
        </ul>
      </nav>

      {/* The story, one chapter per step of the stack, in plain words with at
          most a picture each (Alex, Nov 6, 2:04 PM). Every record behind the
          numbers sits in the one fold at the bottom. */}
      <Chapter id="sources" {...STORY_COPY.sources}>
        <OddsExample />
      </Chapter>

      <Chapter id="understanding" {...STORY_COPY.understanding}>
        {CU_SCORECARD && <UnderstandingPicture scorecard={CU_SCORECARD} />}
      </Chapter>

      <Chapter id="matching" {...STORY_COPY.matching}>
        {EXAM && <ExamPicture exam={EXAM} />}
      </Chapter>

      <Chapter id="combining" {...STORY_COPY.combining}>
        <SourcesAccuracyPicture state={forward} />
        <div
          data-evals-why-combined=""
          className="rounded-xl border border-surface-border bg-surface-elevated px-4 py-3 space-y-2 max-w-3xl"
        >
          <h3 className="text-caption-strong text-text-primary">
            {STORY_COPY.combining.whyMoreAccurateHeading}
          </h3>
          <p className="text-caption text-text-secondary leading-relaxed">
            {STORY_COPY.combining.whyMoreAccurateBody}
          </p>
          <details data-evals-methodology-fold="" className="group pt-0.5">
            <summary className="cursor-pointer list-none text-caption font-medium text-accent-brand hover:underline [&::-webkit-details-marker]:hidden inline-flex items-center gap-1">
              <span aria-hidden="true" className="inline-block transition-transform group-open:rotate-90">
                ›
              </span>
              {STORY_COPY.combining.methodologySummary}
            </summary>
            <p className="mt-1.5 text-caption text-text-secondary leading-relaxed">
              {STORY_COPY.combining.methodologyBody}{" "}
              <Link href="/calibration" className="font-medium text-accent-brand hover:underline">
                {STORY_COPY.combining.methodologyLink}
              </Link>
              .
            </p>
          </details>
        </div>
      </Chapter>

      <Chapter id="curating" {...STORY_COPY.curating}>
        {COMBINATIONS_STUDY && <CombiningPicture study={COMBINATIONS_STUDY} />}
      </Chapter>

      <Chapter id="coming-true" {...STORY_COPY.comingTrue}>
        <KindsPicture state={forward} />
      </Chapter>

      <Chapter id="code" {...STORY_COPY.code}>
        {SCOREBOARD && <BreakagesPicture board={SCOREBOARD} />}
        {REVIEWER_STUDY && REVIEWER_RESULTS && <ReviewerPicture results={REVIEWER_RESULTS} study={REVIEWER_STUDY} />}
      </Chapter>

      <Chapter id="live-checks" {...STORY_COPY.liveChecks}>
        {activeWatchers && <ChecksPicture list={activeWatchers} />}
      </Chapter>

      {PUBLIC_GAPS.length > 0 && (
        <EvalsSection
          id="gaps"
          title={GAPS_COPY.title}
          lead={GAPS_COPY.lead}
          detail={GAPS_COPY.detail}
          truth={{ kind: "reviewed", asOf: GAPS_REVIEWED_AT }}
        >
          <GapList gaps={PUBLIC_GAPS} />
        </EvalsSection>
      )}

      <section data-evals-record="" aria-label={STORY_COPY.recordSummary} className="space-y-3">
        <p className="text-caption text-text-secondary">{STORY_COPY.recordLead}</p>
        <details data-evals-fold="record" className="group">
          <summary className="cursor-pointer list-none min-h-[44px] flex items-center rounded-xl border border-surface-border bg-surface-card px-4 py-3 text-body font-medium text-accent-brand hover:bg-surface-elevated transition-colors [&::-webkit-details-marker]:hidden">
            <span aria-hidden="true" className="mr-2 inline-block transition-transform group-open:rotate-90">
              ›
            </span>
            {STORY_COPY.recordSummary}
          </summary>
          <div className="space-y-8 pt-6">
            <EarlySnapshotsSection />
            <NeedsListSection
              exam={EXAM}
              siblingExam={SIBLING_EXAM}
              board={SCOREBOARD}
              groupingsState={groupingsState}
              searchEvalState={searchEvalState}
            />
            <LadderSection
              ladderGradesState={ladderGradesState}
              searchEvalState={searchEvalState}
            />
            <FunScoreboard board={loadFunBoard()} />
            <ForwardRecordSection state={forward} />
            {EXAM && <ExamSection exam={EXAM} />}
            {EXAM && <RelationReportCard exam={EXAM} />}
            {SIBLING_EXAM && <SiblingFamilyExamSection exam={SIBLING_EXAM} />}
            {COMBINATIONS_STUDY && <CombinationsSection study={COMBINATIONS_STUDY} />}
            {CU_SCORECARD && <ContentUnderstandingSection scorecard={CU_SCORECARD} />}
            <EvalsSection
              id="timeline"
              title={TIMELINE_COPY.title}
              lead={TIMELINE_COPY.lead}
              detail={TIMELINE_COPY.detail}
            >
              <RunTimeline runs={RUNS} />
            </EvalsSection>
            {REVIEWER_STUDY && <TestsForTheTests board={null} study={REVIEWER_STUDY} results={REVIEWER_RESULTS} />}
            {SCOREBOARD && (
              <TestLibrary board={SCOREBOARD}>
                <BiteMeter board={SCOREBOARD} />
              </TestLibrary>
            )}
            {activeWatchers && <Watchers list={activeWatchers} />}
            <EvalsSection
              id="how-to-read"
              title={READING_COPY.title}
              lead={READING_COPY.lead}
              detail={READING_COPY.detail}
            >
              <ReadingGuide />
            </EvalsSection>
            <EvalsSection
              id="sources"
              title={SOURCES_COPY.title}
              lead={SOURCES_COPY.lead}
              detail={SOURCES_COPY.detail}
            >
              <SourceList sources={sourcesFor(SECTIONS_ON_PAGE)} sectionTitles={SECTION_TITLES} />
            </EvalsSection>
          </div>
        </details>
      </section>
    </div>
  );
}
