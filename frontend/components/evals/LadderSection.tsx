"use client";

import EvalsRefreshNotice from "@/components/evals/EvalsRefreshNotice";
import Figure from "@/components/evals/Figure";
import RepoRefLink from "@/components/evals/RepoRefLink";
import TruthChip from "@/components/evals/TruthChip";
import { CHIP_SHAPE, RESULT_TONE } from "@/components/evals/chipStyles";
import { type EvalsLadderGradesState } from "@/components/evals/useEvalsLadderGrades";
import { type EvalsSearchState } from "@/components/evals/useEvalsSearch";
import { LADDER_COPY as COPY } from "@/lib/evals/copy";
import {
  LADDER_AREAS,
  LADDER_STEP_ORDER,
  type LadderAreaRow,
  type LadderCell,
  type LadderCount,
  type LadderStatus,
} from "@/lib/evals/ladder";
import { issueRef, pacificDayLabel, type FigureTruth } from "@/lib/evals/truth";

const STATUS_TONE: Record<LadderStatus, string> = {
  met: RESULT_TONE.pass,
  under_way: "bg-accent-brand/10 text-accent-brand border-accent-brand/25",
  tested_not_yet: RESULT_TONE.held,
  not_started: RESULT_TONE.not_run,
  not_applicable: RESULT_TONE.unknown,
};

function CountLine({ count, truth }: { count: LadderCount; truth: FigureTruth }) {
  const sep = /^[.,;:!?]/.test(count.after) ? "" : " ";
  if (count.kind === "single") {
    return (
      <span>
        {count.before ? `${count.before} ` : ""}
        <Figure
          truth={truth}
          value={String(count.value)}
          className="font-semibold text-text-primary"
        >
          {count.value.toLocaleString("en-US")}
        </Figure>
        {sep}
        {count.after}
      </span>
    );
  }
  if (count.kind === "pair") {
    return (
      <span>
        {count.before}{" "}
        <Figure
          truth={truth}
          value={String(count.first)}
          className="font-semibold text-text-primary"
        >
          {count.first.toLocaleString("en-US")}
        </Figure>{" "}
        {count.middle}{" "}
        <Figure
          truth={truth}
          value={String(count.second)}
          className="font-semibold text-text-primary"
        >
          {count.second.toLocaleString("en-US")}
        </Figure>
        {sep}
        {count.after}
      </span>
    );
  }
  if (count.kind === "comparison") {
    return (
      <span>
        {count.before}{" "}
        <Figure
          truth={truth}
          value={String(count.firstNumerator)}
          className="font-semibold text-text-primary"
        >
          {count.firstNumerator.toLocaleString("en-US")}
        </Figure>{" "}
        {COPY.ofWord}{" "}
        <Figure
          truth={truth}
          value={String(count.firstDenominator)}
          className="font-semibold text-text-primary"
        >
          {count.firstDenominator.toLocaleString("en-US")}
        </Figure>{" "}
        {count.middle}{" "}
        <Figure
          truth={truth}
          value={String(count.secondNumerator)}
          className="font-semibold text-text-primary"
        >
          {count.secondNumerator.toLocaleString("en-US")}
        </Figure>{" "}
        {COPY.ofWord}{" "}
        <Figure
          truth={truth}
          value={String(count.secondDenominator)}
          className="font-semibold text-text-primary"
        >
          {count.secondDenominator.toLocaleString("en-US")}
        </Figure>
        {sep}
        {count.after}
      </span>
    );
  }
  return (
    <span>
      {count.before ? `${count.before} ` : ""}
      <Figure
        truth={truth}
        value={String(count.numerator)}
        className="font-semibold text-text-primary"
      >
        {count.numerator.toLocaleString("en-US")}
      </Figure>{" "}
      {COPY.ofWord}{" "}
      <Figure
        truth={truth}
        value={String(count.denominator)}
        className="font-semibold text-text-primary"
      >
        {count.denominator.toLocaleString("en-US")}
      </Figure>
      {sep}
      {count.after}
    </span>
  );
}

function StepCellView({
  areaKey,
  stepKey,
  stepOrderLabel,
  stepTitle,
  cell,
}: {
  areaKey: string;
  stepKey: string;
  stepOrderLabel: string;
  stepTitle: string;
  cell: LadderCell;
}) {
  const dated = cell.truth ? pacificDayLabel(cell.truth.asOf) ?? cell.truth.asOf : null;

  return (
    <div
      data-testid={`evals-ladder-cell-${areaKey}-${stepKey}`}
      data-truth-scope={cell.truth?.kind}
      className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
    >
      <div className="md:hidden text-micro font-semibold text-text-muted">
        {stepOrderLabel} · {stepTitle}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className={`${CHIP_SHAPE} ${STATUS_TONE[cell.status]}`}>
          {COPY.stepBadgeLabel[cell.status]}
        </span>
        {cell.truth && dated && (
          <time dateTime={cell.truth.asOf} className="text-micro text-text-secondary">
            {dated}
          </time>
        )}
      </div>

      <p className="text-caption text-text-secondary leading-snug">
        {cell.count && cell.truth ? (
          <CountLine count={cell.count} truth={cell.truth} />
        ) : (
          cell.summary
        )}
      </p>

      {(cell.truth || cell.issueNumber) && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {cell.truth && <TruthChip truth={cell.truth} />}
          {cell.issueNumber && <RepoRefLink repoRef={issueRef(cell.issueNumber)} />}
        </div>
      )}

      {cell.waitsOn && (
        <p className="text-micro text-text-muted leading-snug">
          <span className="font-medium text-text-secondary">{COPY.waitsOnPrefix}</span>{" "}
          {cell.waitsOn}
        </p>
      )}
    </div>
  );
}

const LADDER_GRADES_SOURCE = {
  label: "Live grade counts",
  href: "https://api.bainluck.com/api/evals/ladder-grades",
};

const HUMAN_GRADES_TARGET = 200;
const HELD_BACK_TARGET = 50;

export interface LiveHumanGradeSource {
  graded: number;
  latest_at: string | null;
  held_back_graded?: number | null;
  verified_grader?: boolean | null;
}

export interface SearchHumanGradeSource {
  as_of: string;
  weighted_by: string;
  practice?: {
    searches: number;
    graded: number;
    excluded?: number;
    total_weight: number;
    right_first: number;
    wrong_first: number;
    unclear: number;
    nothing_shown: number;
  } | null;
  held_back?: {
    searches: number;
    graded: number;
  } | null;
  verified_grader?: boolean | null;
}

function isNonNegInt(n: unknown): n is number {
  return typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
}

export function resolveLiveHumanGradesStatus(entry: LiveHumanGradeSource): LadderStatus {
  if (
    entry.verified_grader === true &&
    isNonNegInt(entry.held_back_graded) &&
    entry.held_back_graded >= HELD_BACK_TARGET &&
    isNonNegInt(entry.graded) &&
    entry.graded >= HUMAN_GRADES_TARGET
  ) {
    return "met";
  }
  return "under_way";
}

export function resolveSearchHumanGradesStatus(data: SearchHumanGradeSource): LadderStatus {
  const hasPractice =
    isNonNegInt(data.practice?.graded) && isNonNegInt(data.practice?.searches);
  const hasHeldBack =
    isNonNegInt(data.held_back?.graded) && isNonNegInt(data.held_back?.searches);
  if (
    data.verified_grader === true &&
    hasPractice &&
    hasHeldBack &&
    data.practice!.graded >= data.practice!.searches &&
    data.held_back!.graded >= data.held_back!.searches &&
    data.held_back!.graded >= HELD_BACK_TARGET &&
    data.practice!.graded + data.held_back!.graded >= HUMAN_GRADES_TARGET
  ) {
    return "met";
  }
  return "under_way";
}

const LIVE_GRADE_AREA_KEYS: Record<string, "daily_cards" | "rodeo_cards" | "groupings"> = {
  "daily-cards": "daily_cards",
  "rodeo-cards": "rodeo_cards",
  groupings: "groupings",
};

function LiveHumanGradesCell({
  areaKey,
  stepOrderLabel,
  stepTitle,
  waitsOn,
  state,
}: {
  areaKey: string;
  stepOrderLabel: string;
  stepTitle: string;
  waitsOn?: string;
  state: EvalsLadderGradesState;
}) {
  const fieldKey = LIVE_GRADE_AREA_KEYS[areaKey];
  if (state.status === "unavailable" || !fieldKey) {
    return (
      <div
        data-testid={`evals-ladder-cell-${areaKey}-humanGrades`}
        className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
      >
        <div className="md:hidden text-micro font-semibold text-text-muted">
          {stepOrderLabel} · {stepTitle}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`${CHIP_SHAPE} ${RESULT_TONE.unknown}`}>not available</span>
        </div>
        <p className="text-caption text-text-secondary leading-snug">
          Live grade counts are not available right now.
        </p>
      </div>
    );
  }

  if (state.status === "loading") {
    return (
      <div
        data-testid={`evals-ladder-cell-${areaKey}-humanGrades`}
        className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
      >
        <div className="md:hidden text-micro font-semibold text-text-muted">
          {stepOrderLabel} · {stepTitle}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`${CHIP_SHAPE} ${STATUS_TONE.under_way}`}>
            {COPY.stepBadgeLabel.under_way}
          </span>
        </div>
        <p className="text-caption text-text-secondary leading-snug">
          Loading grade counts…
        </p>
      </div>
    );
  }

  const entry = state.data[fieldKey] as LiveHumanGradeSource;
  const latestAt = entry.latest_at;
  const dated = latestAt ? pacificDayLabel(latestAt) ?? latestAt : null;
  const truth: FigureTruth | undefined = latestAt
    ? { kind: "live", asOf: latestAt, source: LADDER_GRADES_SOURCE }
    : undefined;
  const hasHoldout =
    isNonNegInt(entry.held_back_graded) && entry.held_back_graded >= HELD_BACK_TARGET;
  const hasVerifiedGrader = entry.verified_grader === true;
  const status = resolveLiveHumanGradesStatus(entry);
  const coverageNote =
    status === "met"
      ? null
      : !hasVerifiedGrader && !hasHoldout
        ? "Shared coverage only. Single-grader separation and the fifty held-back items are not verified by this source."
        : !hasVerifiedGrader
          ? "Shared coverage only. Single-grader separation is not verified by this source."
          : "Coverage only. Fewer than fifty held-back items are verified.";

  return (
    <div
      data-testid={`evals-ladder-cell-${areaKey}-humanGrades`}
      data-truth-scope={truth?.kind}
      className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
    >
      <div className="md:hidden text-micro font-semibold text-text-muted">
        {stepOrderLabel} · {stepTitle}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className={`${CHIP_SHAPE} ${STATUS_TONE[status]}`}>
          {COPY.stepBadgeLabel[status]}
        </span>
        {latestAt && dated && (
          <time dateTime={latestAt} className="text-micro text-text-secondary">
            {dated}
          </time>
        )}
      </div>

      <p className="text-caption text-text-secondary leading-snug">
        {status === "met" && truth ? (
          <>
            <Figure truth={truth} value={String(entry.graded)} className="font-semibold text-text-primary">
              {entry.graded.toLocaleString("en-US")}
            </Figure>{" "}
            {COPY.ofWord}{" "}
            <Figure truth={truth} value="200" className="font-semibold text-text-primary">
              200
            </Figure>{" "}
            graded (
            <Figure
              truth={truth}
              value={String(entry.held_back_graded)}
              className="font-semibold text-text-primary"
            >
              {entry.held_back_graded!.toLocaleString("en-US")}
            </Figure>{" "}
            held back, intended grader verified).
          </>
        ) : status === "met" ? (
          `${entry.graded.toLocaleString("en-US")} of 200 graded (${entry.held_back_graded!.toLocaleString("en-US")} held back, intended grader verified).`
        ) : truth ? (
          <>
            <Figure truth={truth} value={String(entry.graded)} className="font-semibold text-text-primary">
              {entry.graded.toLocaleString("en-US")}
            </Figure>{" "}
            {COPY.ofWord}{" "}
            <Figure truth={truth} value="200" className="font-semibold text-text-primary">
              200
            </Figure>{" "}
            shared grades logged.
          </>
        ) : (
          `${entry.graded.toLocaleString("en-US")} of 200 shared grades logged.`
        )}
      </p>

      {coverageNote && (
        <p className="text-micro text-text-muted leading-snug">{coverageNote}</p>
      )}

      {truth && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <TruthChip truth={truth} />
        </div>
      )}

      {waitsOn && (
        <p className="text-micro text-text-muted leading-snug">
          <span className="font-medium text-text-secondary">{COPY.waitsOnPrefix}</span>{" "}
          {waitsOn}
        </p>
      )}
    </div>
  );
}

const SEARCH_EVALS_SOURCE = {
  label: "Live Search grades",
  href: "https://api.bainluck.com/api/evals/search",
};

function SearchHumanGradesCell({
  stepOrderLabel,
  stepTitle,
  state,
}: {
  stepOrderLabel: string;
  stepTitle: string;
  state: EvalsSearchState;
}) {
  const readyData =
    state.status === "ready" ? (state.data as SearchHumanGradeSource) : null;
  const hasPractice =
    readyData !== null &&
    isNonNegInt(readyData.practice?.graded) &&
    isNonNegInt(readyData.practice?.searches);

  if (state.status === "unavailable" || (state.status === "ready" && !hasPractice)) {
    const errorRetry =
      state.status === "unavailable" && state.reason === "error" ? state.onRetry : undefined;
    return (
      <div
        data-testid="evals-ladder-cell-search-humanGrades"
        className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
      >
        <div className="md:hidden text-micro font-semibold text-text-muted">
          {stepOrderLabel} · {stepTitle}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`${CHIP_SHAPE} ${RESULT_TONE.unknown}`}>not available</span>
        </div>
        <p className="text-caption text-text-secondary leading-snug">
          Search grade coverage is not available right now.
        </p>
        {errorRetry && (
          <div>
            <button
              type="button"
              onClick={errorRetry}
              data-testid="evals-search-retry"
              className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-3 text-caption font-semibold text-text-primary hover:bg-surface-border transition-colors"
            >
              Try again
            </button>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <RepoRefLink repoRef={issueRef(15675)} />
        </div>
      </div>
    );
  }

  if (state.status === "loading") {
    return (
      <div
        data-testid="evals-ladder-cell-search-humanGrades"
        className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
      >
        <div className="md:hidden text-micro font-semibold text-text-muted">
          {stepOrderLabel} · {stepTitle}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`${CHIP_SHAPE} ${STATUS_TONE.under_way}`}>
            {COPY.stepBadgeLabel.under_way}
          </span>
        </div>
        <p className="text-caption text-text-secondary leading-snug">
          Loading Search grade coverage…
        </p>
      </div>
    );
  }

  const data = readyData!;
  const practice = data.practice!;
  const hasHeldBack =
    isNonNegInt(data.held_back?.graded) && isNonNegInt(data.held_back?.searches);
  const truth: FigureTruth = {
    kind: state.refreshError ? "last_run" : "live",
    asOf: data.as_of,
    source: SEARCH_EVALS_SOURCE,
  };
  const dated = pacificDayLabel(data.as_of) ?? data.as_of;
  const status = resolveSearchHumanGradesStatus(data);
  const hasVerifiedGrader = data.verified_grader === true;
  const coverageNote =
    status === "met"
      ? null
      : !hasHeldBack
        ? "Coverage only. Held-back split is missing, and single-grader separation is not verified by this source."
        : data.held_back!.graded < HELD_BACK_TARGET && !hasVerifiedGrader
          ? "Shared coverage only. Fewer than fifty held-back items are graded, and single-grader separation is not verified by this source."
          : data.held_back!.graded < HELD_BACK_TARGET
            ? "Coverage only. Fewer than fifty held-back items are graded."
            : !hasVerifiedGrader
              ? "Shared coverage only. Single-grader separation is not verified by this source."
              : "Coverage only. Full target is not reached yet.";

  return (
    <div
      data-testid="evals-ladder-cell-search-humanGrades"
      data-truth-scope={truth.kind}
      className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
    >
      <div className="md:hidden text-micro font-semibold text-text-muted">
        {stepOrderLabel} · {stepTitle}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className={`${CHIP_SHAPE} ${STATUS_TONE[status]}`}>
          {COPY.stepBadgeLabel[status]}
        </span>
        <time dateTime={data.as_of} className="text-micro text-text-secondary">
          {dated}
        </time>
      </div>

      <p className="text-caption text-text-secondary leading-snug">
        {hasVerifiedGrader ? "Verified-grader Search coverage" : "Shared Search grade coverage"}, as of{" "}
        <time dateTime={data.as_of}>{dated}</time> (
        <Figure truth={truth} value={String(practice.graded)} className="font-semibold text-text-primary">
          {practice.graded.toLocaleString("en-US")}
        </Figure>{" "}
        of{" "}
        <Figure truth={truth} value={String(practice.searches)} className="font-semibold text-text-primary">
          {practice.searches.toLocaleString("en-US")}
        </Figure>{" "}
        practice searches, weighted by how often each is searched
        {(practice.excluded ?? 0) > 0 && (
          <>
            ;{" "}
            <Figure truth={truth} value={String(practice.excluded)} className="font-semibold text-text-primary">
              {(practice.excluded ?? 0).toLocaleString("en-US")}
            </Figure>{" "}
            left out as incomplete, not judged, or graded before the empty-search change
          </>
        )}
        {hasHeldBack ? (
          <>
            ;{" "}
            <Figure truth={truth} value={String(data.held_back!.graded)} className="font-semibold text-text-primary">
              {data.held_back!.graded.toLocaleString("en-US")}
            </Figure>{" "}
            of{" "}
            <Figure truth={truth} value={String(data.held_back!.searches)} className="font-semibold text-text-primary">
              {data.held_back!.searches.toLocaleString("en-US")}
            </Figure>{" "}
            held-back searches kept apart
          </>
        ) : (
          "; held-back split not reported"
        )}
        ):{" "}
        Right result first{" "}
        <Figure truth={truth} value={String(practice.right_first)} className="font-semibold text-text-primary">
          {practice.right_first.toLocaleString("en-US")}
        </Figure>
        , wrong result first{" "}
        <Figure truth={truth} value={String(practice.wrong_first)} className="font-semibold text-text-primary">
          {practice.wrong_first.toLocaleString("en-US")}
        </Figure>
        , could not tell what they wanted{" "}
        <Figure truth={truth} value={String(practice.unclear)} className="font-semibold text-text-primary">
          {practice.unclear.toLocaleString("en-US")}
        </Figure>
        , nothing shown{" "}
        <Figure truth={truth} value={String(practice.nothing_shown)} className="font-semibold text-text-primary">
          {practice.nothing_shown.toLocaleString("en-US")}
        </Figure>
        .
      </p>

      {coverageNote && (
        <p className="text-micro text-text-muted leading-snug">{coverageNote}</p>
      )}

      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <TruthChip truth={truth} />
        <RepoRefLink repoRef={issueRef(15675)} />
      </div>
      {state.refreshError && state.onRetry && (
        <EvalsRefreshNotice
          message={state.refreshError}
          onRetry={state.onRetry}
          testId="evals-search-retry"
        />
      )}
    </div>
  );
}

export interface LadderSectionProps {
  areas?: readonly LadderAreaRow[];
  ladderGradesState?: EvalsLadderGradesState;
  searchEvalState?: EvalsSearchState;
}

export default function LadderSection({
  areas = LADDER_AREAS,
  ladderGradesState = { status: "unavailable" },
  searchEvalState = { status: "unavailable" },
}: LadderSectionProps) {
  const resolvedSearchState = searchEvalState;
  return (
    <section
      id="ladder"
      aria-labelledby="ladder-heading"
      data-testid="evals-ladder-section"
      className="space-y-4"
    >
      <div className="space-y-1">
        <h2 id="ladder-heading" className="text-title-2 text-text-primary">
          {COPY.heading}
        </h2>
        <p className="text-body-sm text-text-secondary">{COPY.lead}</p>
      </div>

      <div className="overflow-x-auto">
        <table
          data-testid="evals-ladder-table"
          className="w-full block md:table md:table-fixed rounded-xl border border-surface-border bg-surface-card md:border-collapse"
        >
          <thead className="sr-only md:not-sr-only md:table-header-group border-b border-surface-border bg-surface-elevated/50">
            <tr>
              <th
                scope="col"
                className="p-3 text-left text-micro font-semibold uppercase tracking-wide text-text-muted md:w-[168px]"
              >
                {COPY.areaColumnLabel}
              </th>
              {LADDER_STEP_ORDER.map((stepKey) => {
                const step = COPY.steps[stepKey];
                return (
                  <th
                    key={stepKey}
                    scope="col"
                    className="p-3 text-left align-top md:border-l md:border-surface-border space-y-1"
                  >
                    <div className="text-micro font-semibold uppercase tracking-wide text-text-muted">
                      {step.orderLabel}
                    </div>
                    <div className="text-caption font-semibold text-text-primary normal-case">
                      {step.title}
                    </div>
                    <p className="text-micro font-normal text-text-secondary leading-snug normal-case">
                      {step.metWhen}
                    </p>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="block md:table-row-group divide-y divide-surface-border">
            {areas.map((area) => (
              <tr
                key={area.key}
                data-testid={`evals-ladder-row-${area.key}`}
                className="block md:table-row"
              >
                <th
                  scope="row"
                  className="block md:table-cell p-3 pb-1 md:p-3 text-left align-top font-normal break-words"
                >
                  <h3 className="text-body font-semibold md:text-title-3 text-text-primary break-words">
                    {area.name}
                  </h3>
                  {area.note && (
                    <div
                      data-testid={`evals-ladder-note-${area.key}`}
                      data-truth-scope={area.note.truth.kind}
                      className="mt-2 rounded-lg border border-surface-border bg-surface-deep/40 p-2.5 space-y-1.5"
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <time
                          dateTime={area.note.truth.asOf}
                          className="text-micro text-text-secondary"
                        >
                          {pacificDayLabel(area.note.truth.asOf) ?? area.note.truth.asOf}
                        </time>
                        <TruthChip truth={area.note.truth} />
                      </div>
                      {area.note.items.map((item, idx) => (
                        <p key={idx} className="text-micro text-text-secondary leading-snug">
                          <CountLine count={item} truth={area.note!.truth} />
                        </p>
                      ))}
                      {(area.note.footnote || area.note.footnoteSource) && (
                        <p className="text-micro text-text-muted leading-snug">
                          {area.note.footnote}{" "}
                          {area.note.footnoteSource && (
                            <a
                              href={area.note.footnoteSource.href}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="underline text-text-secondary hover:text-text-primary"
                            >
                              {area.note.footnoteSource.label}
                            </a>
                          )}
                        </p>
                      )}
                    </div>
                  )}
                </th>
                {LADDER_STEP_ORDER.map((stepKey) => {
                  const step = COPY.steps[stepKey];
                  const cellNode =
                    area.key === "search" && stepKey === "humanGrades" ? (
                      <SearchHumanGradesCell
                        stepOrderLabel={step.orderLabel}
                        stepTitle={step.title}
                        state={resolvedSearchState}
                      />
                    ) : stepKey === "humanGrades" && area.key in LIVE_GRADE_AREA_KEYS ? (
                      <LiveHumanGradesCell
                        areaKey={area.key}
                        stepOrderLabel={step.orderLabel}
                        stepTitle={step.title}
                        waitsOn={area.steps[stepKey].waitsOn}
                        state={ladderGradesState}
                      />
                    ) : (
                      <StepCellView
                        areaKey={area.key}
                        stepKey={stepKey}
                        stepOrderLabel={step.orderLabel}
                        stepTitle={step.title}
                        cell={area.steps[stepKey]}
                      />
                    );
                  return (
                    <td
                      key={stepKey}
                      className="block md:table-cell px-3 py-1.5 md:p-2.5 align-top md:border-l md:border-surface-border"
                    >
                      {cellNode}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
