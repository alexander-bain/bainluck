"use client";

import EvalsRefreshNotice from "@/components/evals/EvalsRefreshNotice";
import Figure from "@/components/evals/Figure";
import RepoRefLink from "@/components/evals/RepoRefLink";
import TruthChip from "@/components/evals/TruthChip";
import type { EvalsGroupingsState } from "@/components/evals/useEvalsGroupings";
import type { EvalsSearchState } from "@/components/evals/useEvalsSearch";
import { SEARCH_RIGHT_FIRST_BAR_PCT, sharePct } from "@/lib/evals/bars";
import { NEEDS_LIST_COPY as COPY, STORY_COPY } from "@/lib/evals/copy";
import { LATER_LIST_ISSUE } from "@/lib/evals/gaps";
import { MATCHING_AUDIT } from "@/lib/evals/matchingAudit";
import { libraryTruth, type Scoreboard } from "@/lib/evals/scoreboard";
import {
  siblingFamilyExamTruth,
  type SiblingFamilyExam,
} from "@/lib/evals/siblingFamilyExam";
import { CARD_QUALITY_14_NIGHTS } from "@/lib/evals/cardQuality";
import { KALSHI_NBA_COVERAGE } from "@/lib/evals/sourceCoverage";
import { SPEED_LOG_SAMPLE } from "@/lib/evals/speed";
import { issueRef, pacificDayLabel, type FigureTruth } from "@/lib/evals/truth";
import { examTruth, PASSES, type TwinExam } from "@/lib/evals/twinExam";

/** A number in a status line: always a `Figure`, printed the way the page prints counts. */
function N({ truth, value, plain = false }: { truth: FigureTruth; value: number | string; plain?: boolean }) {
  return (
    <Figure truth={truth} value={String(value)} className={plain ? "" : "font-semibold text-text-primary"}>
      {typeof value === "number" ? value.toLocaleString("en-US") : value}
    </Figure>
  );
}

function UnmeasuredLine({ issues }: { issues: readonly number[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-text-secondary">
      <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
      <span
        data-evals-not-measured=""
        className="inline-flex items-center rounded border border-surface-border bg-surface-elevated px-1.5 py-0.5 text-[11px] font-semibold leading-4 text-text-secondary"
      >
        {COPY.notMeasuredYet}
      </span>
      <span className="flex flex-wrap items-center gap-x-2">
        {issues.map((issue) => (
          <RepoRefLink key={issue} repoRef={issueRef(issue)} />
        ))}
      </span>
    </div>
  );
}

function MatchingStatus({
  exam,
  board,
}: {
  exam: TwinExam | null;
  board: Scoreboard | null;
}) {
  const matcherTruth = exam ? examTruth(exam) : null;
  const tries = exam ? PASSES.map((p) => exam.perPass[p].test) : [];
  const found = tries.length > 0 ? tries[0].perRelation.twin.recall.k : 0;
  const totalPairs = tries.length > 0 ? tries[0].perRelation.twin.recall.n : 0;
  const wrongCounts = tries.map((t) => t.wrongMerges);
  const wrongMin = wrongCounts.length > 0 ? Math.min(...wrongCounts) : 0;
  const wrongMax = wrongCounts.length > 0 ? Math.max(...wrongCounts) : 0;

  const boardTruth = board ? libraryTruth(board) : null;

  return (
    <div className="space-y-1.5 text-caption text-text-secondary">
      {exam && matcherTruth && (
        <div
          data-truth-scope={matcherTruth.kind}
          className="flex flex-wrap items-center gap-x-2 gap-y-1"
        >
          <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
          <span>
            {COPY.matchingExamBeforeFound}{" "}
            <Figure truth={matcherTruth} value={String(found)} className="font-semibold text-text-primary">
              {String(found)}
            </Figure>{" "}
            {COPY.matchingExamOf}{" "}
            <Figure truth={matcherTruth} value={String(totalPairs)} className="font-semibold text-text-primary">
              {String(totalPairs)}
            </Figure>{" "}
            {COPY.matchingExamMiddleWrong}{" "}
            <Figure truth={matcherTruth} value={String(wrongMin)} className="font-semibold text-text-primary">
              {String(wrongMin)}
            </Figure>
            {wrongMax !== wrongMin && (
              <>
                {" "}
                {COPY.matchingExamOr}{" "}
                <Figure truth={matcherTruth} value={String(wrongMax)} className="font-semibold text-text-primary">
                  {String(wrongMax)}
                </Figure>
              </>
            )}{" "}
            {COPY.matchingExamAfterWrong}
          </span>
          <TruthChip truth={matcherTruth} />
          <RepoRefLink repoRef={issueRef(11951)} />
        </div>
      )}
      {board && boardTruth && (
        <div
          data-truth-scope={boardTruth.kind}
          className="flex flex-wrap items-center gap-x-2 gap-y-1"
        >
          <span>
            {COPY.matchingListBefore}{" "}
            <Figure truth={boardTruth} value={String(board.golden.passing)} className="font-semibold text-text-primary">
              {board.golden.passing.toLocaleString("en-US")}
            </Figure>{" "}
            {COPY.matchingExamOf}{" "}
            <Figure truth={boardTruth} value={String(board.golden.total)} className="font-semibold text-text-primary">
              {board.golden.total.toLocaleString("en-US")}
            </Figure>{" "}
            {COPY.matchingListAfter}
          </span>
          <TruthChip truth={boardTruth} />
        </div>
      )}
      <MatchingAuditLine />
    </div>
  );
}

/** The dated check of games and the markets on their pages (#12516). */
function MatchingAuditLine() {
  const a = MATCHING_AUDIT;
  return (
    <div
      data-evals-matching-audit=""
      data-truth-scope={a.truth.kind}
      className="flex flex-wrap items-center gap-x-2 gap-y-1"
    >
      <span>
        {COPY.matchingAuditBefore} <N truth={a.truth} value={a.games} /> {COPY.matchingAuditGames}{" "}
        <N truth={a.truth} value={a.twoOrMoreSources} /> {COPY.matchingAuditTwo}{" "}
        <N truth={a.truth} value={a.oneSource} /> {COPY.matchingAuditOne}{" "}
        <N truth={a.truth} value={a.noSource} /> {COPY.matchingAuditNone} {COPY.matchingAuditLinkBefore}{" "}
        <N truth={a.truth} value={a.pagesChecked} plain /> {COPY.matchingAuditLinkMiddle}{" "}
        <N truth={a.truth} value={a.pagesWithMarket} /> {COPY.matchingAuditLinkAfter} {COPY.matchingAuditLinkBefore}{" "}
        <N truth={a.truth} value={a.seasonChecked} plain /> {COPY.matchingAuditLinkMiddle}{" "}
        <N truth={a.truth} value={a.seasonComplete} /> {COPY.matchingAuditSeasonAfter} {COPY.matchingAuditKindsBefore}{" "}
        <N truth={a.truth} value={a.kindsChecked} plain /> {COPY.matchingAuditKindsMiddle}{" "}
        <N truth={a.truth} value={a.kindsComplete} /> {COPY.matchingAuditKindsAfter}
      </span>
      <TruthChip truth={a.truth} />
      <RepoRefLink repoRef={issueRef(12516)} />
    </div>
  );
}

const SEARCH_EVALS_SOURCE = {
  label: "Live Search grades",
  href: "https://api.bainluck.com/api/evals/search",
} as const;

/** The live graded reading: how often the right result came first, by how often each search is typed. */
function SearchStatus({ state }: { state?: EvalsSearchState }) {
  if (!state || (state.status === "unavailable" && state.reason === "incomplete")) {
    return <UnmeasuredLine issues={[14073]} />;
  }
  if (state.status !== "ready") {
    return (
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-text-secondary">
        <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
        <span>{state.status === "loading" ? COPY.searchLoading : COPY.searchUnavailable}</span>
        <RepoRefLink repoRef={issueRef(14073)} />
      </div>
    );
  }
  const { practice, as_of } = state.data;
  const truth: FigureTruth = {
    kind: state.refreshError ? "last_run" : "live",
    asOf: as_of,
    source: SEARCH_EVALS_SOURCE,
  };
  const rightPct = `${sharePct(practice.right_first, practice.total_weight, SEARCH_RIGHT_FIRST_BAR_PCT)}%`;
  return (
    <div
      data-truth-scope={truth.kind}
      className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-text-secondary"
    >
      <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
      <span>
        {COPY.searchBefore} <N truth={truth} value={practice.graded} plain /> {COPY.searchOf}{" "}
        <N truth={truth} value={practice.searches} plain /> {COPY.searchMiddle} <N truth={truth} value={rightPct} />{" "}
        {COPY.searchAfter}
      </span>
      <TruthChip truth={truth} />
      <RepoRefLink repoRef={issueRef(14073)} />
    </div>
  );
}

const GROUPINGS_EVALS_SOURCE = {
  label: "Live Keep/Kill grades of proposed groupings",
  href: "https://api.bainluck.com/api/evals/groupings",
} as const;

function GroupingsStatus({
  siblingExam,
  groupingsState,
}: {
  siblingExam: SiblingFamilyExam | null;
  groupingsState?: EvalsGroupingsState;
}) {
  const gate = siblingExam?.gates.find((g) => g.id === "card_vs_single_member")?.observed ?? null;
  const hasExam = Boolean(siblingExam && gate);
  const liveReady = groupingsState?.status === "ready";
  if (!hasExam && !liveReady && groupingsState?.status !== "unavailable") {
    return <UnmeasuredLine issues={[14077, 14353]} />;
  }
  const examTruth = siblingExam ? siblingFamilyExamTruth(siblingExam) : null;
  const measuredDay = siblingExam
    ? pacificDayLabel(`${siblingExam.asOf}T12:00:00Z`) ?? siblingExam.asOf
    : null;
  const liveTruth: FigureTruth | null = liveReady
    ? {
        kind: groupingsState.refreshError ? "last_run" : "live",
        asOf: groupingsState.data.as_of,
        source: GROUPINGS_EVALS_SOURCE,
      }
    : null;
  const liveDay = liveReady
    ? pacificDayLabel(groupingsState.data.as_of) ?? groupingsState.data.as_of
    : null;
  const keepPct = liveReady ? Math.round(groupingsState.data.keep_rate * 100) : 0;

  return (
    <div className="space-y-1.5 text-caption text-text-secondary">
      {hasExam && siblingExam && gate && examTruth && measuredDay && (
        <div
          data-truth-scope={examTruth.kind}
          className="flex flex-wrap items-center gap-x-2 gap-y-1"
        >
          <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
          <span>
            {COPY.groupingsExamBefore}{" "}
            <Figure truth={examTruth} value={String(gate.k)} className="font-semibold text-text-primary">
              {String(gate.k)}
            </Figure>{" "}
            {COPY.matchingExamOf}{" "}
            <Figure truth={examTruth} value={String(gate.n)} className="font-semibold text-text-primary">
              {String(gate.n)}
            </Figure>{" "}
            {COPY.groupingsExamAfter}
          </span>
          <time dateTime={siblingExam.asOf} className="text-micro text-text-secondary">
            {measuredDay}
          </time>
          <TruthChip truth={examTruth} />
          <RepoRefLink repoRef={issueRef(14077)} />
        </div>
      )}
      {liveReady && liveTruth && liveDay ? (
        <div
          data-truth-scope={liveTruth.kind}
          className="flex flex-wrap items-center gap-x-2 gap-y-1"
        >
          <span className="font-semibold text-text-primary">Owner Keep/Kill:</span>
          <span>
            <Figure
              truth={liveTruth}
              value={String(groupingsState.data.keep)}
              className="font-semibold text-text-primary"
            >
              {String(groupingsState.data.keep)}
            </Figure>{" "}
            kept of{" "}
            <Figure
              truth={liveTruth}
              value={String(groupingsState.data.total)}
              className="font-semibold text-text-primary"
            >
              {String(groupingsState.data.total)}
            </Figure>{" "}
            proposed groupings (
            <Figure
              truth={liveTruth}
              value={`${keepPct}%`}
              className="font-semibold text-text-primary"
            >
              {`${keepPct}%`}
            </Figure>
            )
          </span>
          <time dateTime={groupingsState.data.as_of} className="text-micro text-text-secondary">
            {liveDay}
          </time>
          <TruthChip truth={liveTruth} />
          <RepoRefLink repoRef={issueRef(14353)} />
          {groupingsState.refreshError && groupingsState.onRetry && (
            <div className="basis-full pt-1">
              <EvalsRefreshNotice
                message={groupingsState.refreshError}
                onRetry={groupingsState.onRetry}
                testId="evals-groupings-retry"
              />
            </div>
          )}
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="font-semibold text-text-primary">Owner Keep/Kill:</span>
          <span>
            {groupingsState?.status === "loading" ? "loading…" : "not available"}
          </span>
          {groupingsState?.status === "unavailable" && groupingsState.reason === "error" && groupingsState.onRetry && (
            <button
              type="button"
              onClick={groupingsState.onRetry}
              data-testid="evals-groupings-retry"
              className="inline-flex min-h-[44px] items-center rounded-lg border border-surface-border bg-surface-elevated px-3 text-caption font-semibold text-text-primary hover:bg-surface-border transition-colors"
            >
              Try again
            </button>
          )}
          <RepoRefLink repoRef={issueRef(14353)} />
        </div>
      )}
    </div>
  );
}

function CardQualityStatus() {
  const record = CARD_QUALITY_14_NIGHTS;
  const measuredDay = pacificDayLabel(record.truth.asOf) ?? record.truth.asOf;
  const slices = [
    { key: "writer", label: COPY.cardQualityWriterLabel, slice: record.writer },
    { key: "scheduled", label: COPY.cardQualityScheduledLabel, slice: record.scheduled },
  ] as const;

  return (
    <div
      data-truth-scope={record.truth.kind}
      className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-text-secondary"
    >
      <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
      <span>
        {COPY.cardQualityLeadBefore}{" "}
        {slices.map((item, idx) => (
          <span key={item.key}>
            {idx > 0 ? "; " : ""}
            {item.label}{" "}
            <Figure
              truth={record.truth}
              value={`${item.slice.thumbsUpPct.toFixed(1)}%`}
              className="font-semibold text-text-primary"
            >
              {`${item.slice.thumbsUpPct.toFixed(1)}%`}
            </Figure>{" "}
            (
            <Figure
              truth={record.truth}
              value={String(item.slice.thumbsUp)}
              className="font-semibold text-text-primary"
            >
              {item.slice.thumbsUp.toLocaleString("en-US")}
            </Figure>{" "}
            {COPY.cardQualityOf}{" "}
            <Figure
              truth={record.truth}
              value={String(item.slice.ratings)}
              className="font-semibold text-text-primary"
            >
              {item.slice.ratings.toLocaleString("en-US")}
            </Figure>{" "}
            {COPY.cardQualityRatingsSuffix})
          </span>
        ))}
        . {COPY.coverageSourceBefore} {record.truth.source.label}.
      </span>
      <time dateTime={record.truth.asOf} className="text-micro text-text-secondary">
        {measuredDay}
      </time>
      <TruthChip truth={record.truth} />
      <RepoRefLink repoRef={issueRef(12619)} />
    </div>
  );
}

function CoverageStatus() {
  const coverage = KALSHI_NBA_COVERAGE;
  const measuredDay = pacificDayLabel(coverage.truth.asOf) ?? coverage.truth.asOf;
  return (
    <div
      data-truth-scope={coverage.truth.kind}
      className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-text-secondary"
    >
      <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
      <span>
        {COPY.coverageBeforeShown}{" "}
        <Figure truth={coverage.truth} value={String(coverage.shown)} className="font-semibold text-text-primary">
          {coverage.shown.toLocaleString("en-US")}
        </Figure>{" "}
        {COPY.coverageShownMiddle}{" "}
        <Figure truth={coverage.truth} value={String(coverage.listed)} className="font-semibold text-text-primary">
          {coverage.listed.toLocaleString("en-US")}
        </Figure>{" "}
        {COPY.coverageShownAfter}{" "}
        <Figure truth={coverage.truth} value={String(coverage.held)} className="font-semibold text-text-primary">
          {coverage.held.toLocaleString("en-US")}
        </Figure>{" "}
        {COPY.coverageHeldMiddle}{" "}
        <Figure truth={coverage.truth} value={String(coverage.games)} className="font-semibold text-text-primary">
          {String(coverage.games)}
        </Figure>{" "}
        {COPY.coverageGamesAfter} {COPY.coverageSourceBefore} {coverage.truth.source.label}.
      </span>
      <time dateTime={coverage.truth.asOf} className="text-micro text-text-secondary">
        {measuredDay}
      </time>
      <TruthChip truth={coverage.truth} />
      <RepoRefLink repoRef={issueRef(14070)} />
    </div>
  );
}

function SpeedStatus() {
  const sample = SPEED_LOG_SAMPLE;
  const seven = sample.sevenDay;
  const measuredDay = pacificDayLabel(sample.truth.asOf) ?? sample.truth.asOf;
  const groups = [
    { label: COPY.speedDiscoverLabel, group: sample.discover, misses: false },
    { label: COPY.speedSearchLabel, group: sample.search, misses: false },
    { label: COPY.speedRelatedMarketsLabel, group: sample.relatedMarkets, misses: seven.relatedMarketsMissesBar },
  ] as const;

  return (
    <div
      data-truth-scope={sample.truth.kind}
      className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-text-secondary"
    >
      <span className="font-semibold text-text-primary">{COPY.todayLabel}</span>
      <span>
        {COPY.speedSevenDayBefore}{" "}
        <Figure
          truth={sample.truth}
          value={`${seven.sharePct.toFixed(1)}%`}
          className="font-semibold text-text-primary"
        >
          {`${seven.sharePct.toFixed(1)}%`}
        </Figure>{" "}
        (
        <Figure
          truth={sample.truth}
          value={String(seven.overTwoSec)}
          className="font-semibold text-text-primary"
        >
          {seven.overTwoSec.toLocaleString("en-US")}
        </Figure>{" "}
        {COPY.speedOf}{" "}
        <Figure
          truth={sample.truth}
          value={String(seven.reads)}
          className="font-semibold text-text-primary"
        >
          {seven.reads.toLocaleString("en-US")}
        </Figure>
        , {COPY.speedHighestDayLabel}{" "}
        <Figure
          truth={sample.truth}
          value={`${seven.maxDaySharePct.toFixed(1)}%`}
          className="font-semibold text-text-primary"
        >
          {`${seven.maxDaySharePct.toFixed(1)}%`}
        </Figure>
        ) · {COPY.speedClearedFirstStep} (<time dateTime={seven.windowStart}>Dec 16</time> to{" "}
        <time dateTime={seven.windowEnd}>Dec 23</time>). {COPY.speedLeadBefore}{" "}
        {groups.map((item, idx) => (
          <span key={item.group.key}>
            {idx > 0 ? "; " : ""}
            {item.label}{" "}
            {item.group.sharePct !== null ? (
              <>
                <Figure
                  truth={sample.truth}
                  value={`${item.group.sharePct.toFixed(1)}%`}
                  className="font-semibold text-text-primary"
                >
                  {`${item.group.sharePct.toFixed(1)}%`}
                </Figure>{" "}
                (
                <Figure
                  truth={sample.truth}
                  value={String(item.group.overTwoSec)}
                  className="font-semibold text-text-primary"
                >
                  {item.group.overTwoSec.toLocaleString("en-US")}
                </Figure>{" "}
                {COPY.speedOf}{" "}
                <Figure
                  truth={sample.truth}
                  value={String(item.group.reads)}
                  className="font-semibold text-text-primary"
                >
                  {item.group.reads.toLocaleString("en-US")}
                </Figure>
                )
              </>
            ) : (
              <>
                <Figure
                  truth={sample.truth}
                  value={String(item.group.overTwoSec)}
                  className="font-semibold text-text-primary"
                >
                  {item.group.overTwoSec.toLocaleString("en-US")}
                </Figure>{" "}
                {COPY.speedOf}{" "}
                <Figure
                  truth={sample.truth}
                  value={String(item.group.reads)}
                  className="font-semibold text-text-primary"
                >
                  {item.group.reads.toLocaleString("en-US")}
                </Figure>
              </>
            )}
            {item.misses ? ` (${COPY.speedRelatedMissesNote})` : ""}
          </span>
        ))}
        . {COPY.speedCoverageNote} {COPY.coverageSourceBefore} {sample.truth.source.label}.
      </span>
      <time dateTime={sample.truth.asOf} className="text-micro text-text-secondary">
        {measuredDay}
      </time>
      <TruthChip truth={sample.truth} />
      <RepoRefLink repoRef={issueRef(14074)} />
    </div>
  );
}

export default function NeedsListSection({
  exam,
  siblingExam,
  board,
  groupingsState,
  searchEvalState,
}: {
  exam: TwinExam | null;
  siblingExam: SiblingFamilyExam | null;
  board: Scoreboard | null;
  groupingsState?: EvalsGroupingsState;
  searchEvalState?: EvalsSearchState;
}) {
  const rows = [
    {
      id: "search",
      ...COPY.items.search,
      status: <SearchStatus state={searchEvalState} />,
    },
    {
      id: "card-quality",
      ...COPY.items.cardQuality,
      status: <CardQualityStatus />,
    },
    {
      id: "visual-variety",
      ...COPY.items.visualVariety,
      status: <UnmeasuredLine issues={[14075]} />,
    },
    {
      id: "discover-order",
      ...COPY.items.discoverOrder,
      status: <UnmeasuredLine issues={[LATER_LIST_ISSUE]} />,
    },
    {
      id: "grouping-creativity",
      ...COPY.items.groupings,
      status: <GroupingsStatus siblingExam={siblingExam} groupingsState={groupingsState} />,
    },
    {
      id: "matching",
      ...COPY.items.matching,
      status: <MatchingStatus exam={exam} board={board} />,
    },
    {
      id: "coverage",
      ...COPY.items.coverage,
      status: <CoverageStatus />,
    },
    {
      id: "speed",
      ...COPY.items.speed,
      status: <SpeedStatus />,
    },
  ] as const;

  return (
    <section
      data-evals-needs-list=""
      aria-labelledby="evals-needs-list-heading"
      className="bg-surface-card rounded-xl border border-surface-border p-4 md:p-5 space-y-4"
    >
      <div className="space-y-1">
        <h2 id="evals-needs-list-heading" className="text-title-3 text-text-primary">
          {COPY.heading}
        </h2>
        <p className="text-body text-text-secondary">{COPY.lead}</p>
      </div>

      <ol className="space-y-3">
        {rows.map((row) => (
          <li
            key={row.id}
            data-evals-need={row.id}
            className="rounded-lg border border-surface-border bg-surface-elevated/60 p-3 space-y-2"
          >
            <h3 className="text-body-strong text-text-primary">{row.title}</h3>
            <p className="text-body text-text-primary">{row.need}</p>
            <p className="text-caption text-text-secondary">
              <span className="font-semibold text-text-primary">{COPY.howWeKnowLabel}</span>{" "}
              {row.howWeKnow}
            </p>
            <div
              data-evals-example=""
              aria-label={`${STORY_COPY.exampleLabel}: ${row.example}`}
              className="rounded-md border border-surface-border bg-surface-card px-3 py-2 text-caption text-text-secondary"
            >
              <span className="block text-micro font-semibold uppercase tracking-wide text-text-secondary">
                {STORY_COPY.exampleLabel}
              </span>
              <p className="mt-1 text-text-primary">{row.example}</p>
            </div>
            {row.status}
          </li>
        ))}
      </ol>
    </section>
  );
}
