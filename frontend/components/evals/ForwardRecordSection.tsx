"use client";

import Link from "next/link";

import CalibrationChart from "@/components/CalibrationChart";
import EvalsRefreshNotice from "@/components/evals/EvalsRefreshNotice";
import EvalsSection from "@/components/evals/EvalsSection";
import Figure, { Exhibit } from "@/components/evals/Figure";
import RepoRefLink from "@/components/evals/RepoRefLink";
import type { ForwardRecordState } from "@/components/evals/useForwardRecord";
import { FORWARD_COPY } from "@/lib/evals/copy";
import {
  CHART_THIN_FLOOR,
  DEFAULT_CURVE_COLOR,
  NORMAL_CADENCE_LINE,
  UNGRADED_OUTCOMES_ISSUE,
  barPointsText,
  isNormalCalibrationCadence,
} from "@/lib/evals/forwardRecord";
import { stalenessHeadline, stalenessInputSentence, type CalibrationStalenessNotice } from "@/lib/calibrationStaleness";
import { issueRef, pacificClockLabel, pacificDayLabel } from "@/lib/evals/truth";

/** A payload timestamp as "Oct 27, 1:54 PM PT", or null when it cannot be read. */
function pacificMoment(iso: string | null): string | null {
  if (!iso) return null;
  const day = pacificDayLabel(iso);
  const clock = pacificClockLabel(iso);
  return day && clock ? `${day}, ${clock}` : day;
}

/**
 * The staleness line: calm neutral note for normal `< 48h` settlement cadence,
 * or the accuracy page's own warning headline whenever multi-day drift,
 * `last-good`, or `undisclosed` status exists. Never predicts recovery.
 */
function StalenessLine({ notice }: { notice: CalibrationStalenessNotice }) {
  if (isNormalCalibrationCadence(notice)) {
    return (
      <p
        role="status"
        data-testid="evals-forward-staleness"
        data-staleness-kind={notice.kind}
        data-staleness-tone="normal"
        className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-caption text-text-secondary"
      >
        {NORMAL_CADENCE_LINE}
      </p>
    );
  }
  const staged = pacificMoment(notice.stagedAt);
  const built = pacificMoment(notice.generatedAt);
  return (
    <p
      role="status"
      data-testid="evals-forward-staleness"
      data-staleness-kind={notice.kind}
      data-staleness-tone="stale"
      className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-caption text-text-secondary"
    >
      <strong className="text-text-primary">{stalenessHeadline(notice)}</strong>{" "}
      {notice.kind === "frozen-inputs" && staged && (
        <>
          {FORWARD_COPY.stagedBefore} <time dateTime={notice.stagedAt ?? undefined}>{staged}</time>.
        </>
      )}
      {notice.kind === "last-good" && built && (
        <>
          {FORWARD_COPY.builtBefore} <time dateTime={notice.generatedAt ?? undefined}>{built}</time>.
        </>
      )}
      {notice.kind === "undisclosed" && stalenessInputSentence(notice)}
    </p>
  );
}

/** "Do market probabilities come true?" — the live forward record. */
export default function ForwardRecordSection({ state }: { state: ForwardRecordState }) {
  const ready = state.status === "ready" ? state : null;
  return (
    <EvalsSection
      id="forward-record"
      title={FORWARD_COPY.title}
      lead={FORWARD_COPY.lead}
      detail={FORWARD_COPY.detail}
      truth={ready?.truth}
    >
      <div data-forward-status={state.status} className="space-y-4">
        {state.status === "loading" && (
          <div className="min-h-[718px]" data-testid="evals-forward-loading">
            <p className="text-caption text-text-secondary">{FORWARD_COPY.loading}</p>
          </div>
        )}
        {state.status === "unavailable" && (
          <div className="space-y-2">
            <p className="text-caption text-text-secondary" data-testid="evals-forward-unavailable">
              {FORWARD_COPY.unavailable}
            </p>
            {state.reason === "error" && state.onRetry && (
              <button
                type="button"
                onClick={state.onRetry}
                data-testid="evals-forward-retry"
                className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-3 text-caption font-semibold text-text-primary hover:bg-surface-border transition-colors"
              >
                Try again
              </button>
            )}
          </div>
        )}
        {ready && (
          <>
            {ready.refreshError && ready.onRetry && (
              <EvalsRefreshNotice
                message={ready.refreshError}
                onRetry={ready.onRetry}
                testId="evals-forward-retry"
              />
            )}
            {ready.view.proof && (
              <p className="text-body text-text-primary" data-testid="evals-forward-proof">
                {FORWARD_COPY.proofBefore}{" "}
                <Figure truth={ready.truth} value={String(ready.view.proof.outcomes)}>
                  {ready.view.proof.outcomesText}
                </Figure>{" "}
                {FORWARD_COPY.proofMiddle}{" "}
                <Figure
                  truth={ready.truth}
                  value={String(ready.view.proof.errorPp)}
                  className="font-semibold"
                >
                  {ready.view.proof.errorText}
                </Figure>{" "}
                {FORWARD_COPY.proofAfter}
              </p>
            )}
            {ready.view.categories && (
              <div data-testid="evals-forward-categories">
                <p className="text-caption text-text-primary">
                  <Figure truth={ready.truth} value={String(ready.view.categories.atBar)}>
                    {String(ready.view.categories.atBar)}
                  </Figure>{" "}
                  {FORWARD_COPY.categoriesOf}{" "}
                  <Figure truth={ready.truth} value={String(ready.view.categories.total)}>
                    {String(ready.view.categories.total)}
                  </Figure>{" "}
                  {FORWARD_COPY.categoriesInside}{" "}
                  <Figure truth={ready.truth} value={String(ready.view.categories.barPp)}>
                    {barPointsText(ready.view.categories.barPp)}
                  </Figure>{" "}
                  {FORWARD_COPY.categoriesBar}
                </p>
                <div
                  aria-hidden="true"
                  className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-surface-elevated"
                >
                  <div
                    className="h-full rounded-full bg-green-600"
                    style={{
                      width: `${(100 * ready.view.categories.atBar) / ready.view.categories.total}%`,
                    }}
                  />
                </div>
              </div>
            )}
            {ready.view.categorySlices.some((s) => s.status !== "at_bar") && (
              <div data-testid="evals-forward-category-slices" className="space-y-2">
                <p className="text-caption text-text-secondary" data-testid="evals-forward-slices-note">
                  {FORWARD_COPY.slicesNoteBefore}{" "}
                  <RepoRefLink repoRef={issueRef(UNGRADED_OUTCOMES_ISSUE)} />
                  {FORWARD_COPY.slicesNoteAfter}
                </p>
                <details className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-caption text-text-secondary">
                  <summary className="cursor-pointer font-medium text-text-primary">
                    {FORWARD_COPY.slicesSummary}
                  </summary>
                  <ul className="mt-2 divide-y divide-surface-border">
                    {ready.view.categorySlices
                      .filter((s) => s.status !== "at_bar")
                      .map((s) => (
                        <li
                          key={s.key}
                          data-category-slice={s.key}
                          data-slice-status={s.status}
                          className="flex flex-wrap items-baseline justify-between gap-2 py-1.5"
                        >
                          <span className="font-medium text-text-primary">{s.label}</span>
                          <span>
                            <Figure truth={ready.truth} value={String(s.missPp)}>
                              {s.missText}
                            </Figure>{" "}
                            {FORWARD_COPY.slicePlusMinus}{" "}
                            <Figure truth={ready.truth} value={String(s.uncertaintyPp)}>
                              {s.uncertaintyText}
                            </Figure>{" "}
                            {FORWARD_COPY.slicePoints}
                            {s.status === "uncertain" && ` · ${FORWARD_COPY.sliceUncertain}`}
                            {s.status === "partly_ungraded" && s.ungradedIssue && (
                              <>
                                {" · "}
                                {FORWARD_COPY.slicePartlyUngraded} (
                                <RepoRefLink repoRef={issueRef(s.ungradedIssue)} />)
                              </>
                            )}
                          </span>
                        </li>
                      ))}
                  </ul>
                  {ready.view.smallSampleSlices.length > 0 && ready.view.minCategoryOutcomes !== null && (
                    <details className="mt-3 border-t border-surface-border pt-2" data-testid="evals-forward-small-slices">
                      <summary className="cursor-pointer text-micro uppercase tracking-wide text-text-tertiary">
                        {FORWARD_COPY.smallSlicesBefore}{" "}
                        <Figure truth={ready.truth} value={String(ready.view.minCategoryOutcomes)}>
                          {ready.view.minCategoryOutcomes.toLocaleString()}
                        </Figure>{" "}
                        {FORWARD_COPY.smallSlicesMiddle}
                        <Figure truth={ready.truth} value={String(ready.view.smallSampleSlices.length)}>
                          {String(ready.view.smallSampleSlices.length)}
                        </Figure>{" "}
                        {FORWARD_COPY.smallSlicesAfter}
                      </summary>
                      <ul className="mt-1.5 divide-y divide-surface-border">
                        {ready.view.smallSampleSlices.map((s) => (
                          <li
                            key={s.key}
                            data-small-slice={s.key}
                            data-slice-status={s.status}
                            className="flex flex-wrap items-baseline justify-between gap-2 py-1"
                          >
                            <span className="font-medium text-text-primary">{s.label}</span>
                            <span>
                              <Figure truth={ready.truth} value={String(s.missPp)}>
                                {s.missText}
                              </Figure>{" "}
                              {FORWARD_COPY.slicePlusMinus}{" "}
                              <Figure truth={ready.truth} value={String(s.uncertaintyPp)}>
                                {s.uncertaintyText}
                              </Figure>{" "}
                              {FORWARD_COPY.slicePoints} · {FORWARD_COPY.sliceUncertain}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                </details>
              </div>
            )}
            {ready.view.staleness && <StalenessLine notice={ready.view.staleness} />}
            {ready.view.curve && (
              <Exhibit truth={ready.truth} label={FORWARD_COPY.chartLabel}>
                <CalibrationChart
                  series={[
                    { data: ready.view.curve.data, color: DEFAULT_CURVE_COLOR, label: ready.view.curve.label },
                  ]}
                  width={700}
                  height={400}
                  thinFloor={CHART_THIN_FLOOR}
                />
              </Exhibit>
            )}
          </>
        )}
        <Link href="/calibration" className="inline-block text-caption text-accent-brand hover:underline">
          {FORWARD_COPY.more}
        </Link>
      </div>
    </EvalsSection>
  );
}
