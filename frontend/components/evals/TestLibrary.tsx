"use client";

import type { ReactNode } from "react";

import EvalsSection from "@/components/evals/EvalsSection";
import Figure from "@/components/evals/Figure";
import ResultChip from "@/components/evals/ResultChip";
import TruthChip from "@/components/evals/TruthChip";
import { CHANCE_FAILURES } from "@/lib/evals/chanceFailures";
import { LIBRARY_COPY } from "@/lib/evals/copy";
import {
  SCOREBOARD_INVENTORY_SHA,
  SCOREBOARD_UNREGISTERED_SHA,
  familyView,
  inventoryTruth,
  libraryTruth,
  recordedClock,
  unregisteredTruth,
  type Scoreboard,
} from "@/lib/evals/scoreboard";
import { sourceLink } from "@/lib/evals/sources";
import { pacificDayLabel, type FigureTruth, type MeasuredTruth } from "@/lib/evals/truth";

const REPO = "https://github.com/alexander-bain/bainluck";

/** How often a main-branch run failed and then passed on the same code (#12518). */
function ChanceFailures() {
  const c = CHANCE_FAILURES;
  const n = (text: string) => (
    <Figure truth={c.truth} value={text}>
      {text}
    </Figure>
  );
  return (
    <div
      data-testid="evals-chance-failures"
      data-truth-scope={c.truth.kind}
      className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2.5 text-caption text-text-secondary space-y-1"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-caption-strong text-text-primary">{LIBRARY_COPY.chanceTitle}</p>
        <TruthChip truth={c.truth} />
      </div>
      <p>
        {LIBRARY_COPY.chanceBefore} <time dateTime={c.truth.asOf}>{pacificDayLabel(c.truth.asOf)}</time>,{" "}
        {n(String(c.failedThenPassed))} {LIBRARY_COPY.chanceOf} {n(String(c.runs))} {LIBRARY_COPY.chanceRuns}{" "}
        {n(`${c.failedThenPassedPct}%`)} {LIBRARY_COPY.chanceLikely} {n(`${c.likelyLowPct}–${c.likelyHighPct}%`)}.{" "}
        {n(String(c.runAgain))} {LIBRARY_COPY.chanceAgain} {n(`${c.runAgainPct}%`)}
        {LIBRARY_COPY.chanceAgainAfter}
      </p>
      <p>{LIBRARY_COPY.chanceLimit}</p>
    </div>
  );
}

/**
 * "The test library" — the scoreboard's families in plain words, with the
 * recorded run's time and commit, and the answer key's count and floor.
 * `children` render last, inside the section: the page puts the planted-change
 * meter there, since it grades this library's own cases.
 *
 * A family's recorded run shows passed and failed always (skipped only when
 * there are skips), and how many of its checks have no recorded run, so a
 * family that is mostly unrecorded never reads as all green. A failure would
 * also put a FAIL chip beside its name.
 */
export default function TestLibrary({ board, children }: { board: Scoreboard; children?: ReactNode }) {
  const truth = libraryTruth(board);
  const inventory = inventoryTruth();
  const unregistered = unregisteredTruth();
  const golden: MeasuredTruth = { ...truth, source: sourceLink("golden-baseline") };
  const day = pacificDayLabel(truth.asOf);
  const inventoryDay = pacificDayLabel(inventory.asOf);
  const unregisteredDay = pacificDayLabel(unregistered.asOf);
  const clock = recordedClock(board.recordedAtPt);
  const shortSha = board.recordedSourceSha.slice(0, 10);
  const families = board.families.map(familyView);
  const n = (value: number, t: FigureTruth = truth) => (
    <Figure truth={t} value={String(value)}>
      {value.toLocaleString("en-US")}
    </Figure>
  );

  return (
    <EvalsSection
      id="test-library"
      title={LIBRARY_COPY.title}
      lead={LIBRARY_COPY.lead}
      detail={LIBRARY_COPY.detail}
      truth={truth}
    >
      <div className="space-y-4">
        <div className="space-y-1 text-caption text-text-secondary">
          <p data-testid="evals-library-recorded">
            {LIBRARY_COPY.recordedBefore}{" "}
            <time dateTime={truth.asOf}>{clock && day ? `${day}, ${clock}` : day}</time>{" "}
            {LIBRARY_COPY.recordedAt}{" "}
            <a
              href={`${REPO}/commit/${board.recordedSourceSha}`}
              target="_blank"
              rel="noopener noreferrer"
              data-evals-ref=""
              data-recorded-sha={board.recordedSourceSha}
              className="font-mono text-micro text-accent-brand hover:underline"
            >
              {shortSha}
            </a>
            .
          </p>
          <p data-testid="evals-library-inventory-source">
            {LIBRARY_COPY.inventoryBefore}{" "}
            <time dateTime={inventory.asOf}>{inventoryDay}</time>{" "}
            {LIBRARY_COPY.recordedAt}{" "}
            <a
              href={inventory.source.href}
              target="_blank"
              rel="noopener noreferrer"
              data-evals-ref=""
              data-inventory-sha={SCOREBOARD_INVENTORY_SHA}
              className="font-mono text-micro text-accent-brand hover:underline"
            >
              {SCOREBOARD_INVENTORY_SHA}
            </a>
            .
          </p>
          <p data-truth-scope={inventory.kind}>
            {n(board.registry.registered, inventory)} {LIBRARY_COPY.checksIn} {n(families.length, inventory)}{" "}
            {LIBRARY_COPY.families} {n(board.registry.grandfathered, inventory)} {LIBRARY_COPY.olderAfter}
            {board.registry.unregistered > 0 && (
              <>
                {" "}
                {n(board.registry.unregistered, unregistered)} {LIBRARY_COPY.unregisteredAfter} (
                {LIBRARY_COPY.unregisteredAsOf}{" "}
                <time dateTime={unregistered.asOf}>{unregisteredDay}</time>{" "}
                {LIBRARY_COPY.recordedAt}{" "}
                <a
                  href={unregistered.source.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-evals-ref=""
                  data-unregistered-sha={SCOREBOARD_UNREGISTERED_SHA}
                  className="font-mono text-micro text-accent-brand hover:underline"
                >
                  {SCOREBOARD_UNREGISTERED_SHA}
                </a>
                ).
              </>
            )}
          </p>
        </div>

        <ul className="divide-y divide-surface-border border-y border-surface-border" data-testid="evals-library-families">
          {families.map((f) => (
            <li key={f.canonical} data-family={f.canonical} data-failed={f.failed} className="py-2.5">
              <details className="group">
                <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden">
                  <span className="flex items-baseline justify-between gap-3">
                    <span className="flex flex-wrap items-center gap-2 text-caption-strong text-text-primary">
                      <span className="text-text-tertiary group-open:rotate-90 transition-transform" aria-hidden="true">
                        ›
                      </span>
                      {f.name}
                      {f.failed > 0 && <ResultChip result="fail" />}
                    </span>
                    <span
                      data-truth-scope={inventory.kind}
                      className="text-caption text-text-secondary whitespace-nowrap"
                    >
                      {n(f.cases, inventory)} {f.casesAtLeast ? LIBRARY_COPY.casesAtLeast : LIBRARY_COPY.cases}
                    </span>
                  </span>
                  <span className="mt-0.5 block pl-4 text-micro text-text-secondary">
                    {LIBRARY_COPY.recordedRun} {n(f.passed)} {LIBRARY_COPY.passed}, {n(f.failed)} {LIBRARY_COPY.failed}
                    {f.skipped > 0 && (
                      <>
                        , {n(f.skipped)} {LIBRARY_COPY.skipped}
                      </>
                    )}
                    .
                    {f.unrecorded > 0 && (
                      <span data-truth-scope={inventory.kind}>
                        {" "}
                        {n(f.unrecorded, inventory)} {LIBRARY_COPY.unrecordedOf} {n(f.evals, inventory)}{" "}
                        {f.unrecorded === 1
                          ? f.evals === 1
                            ? LIBRARY_COPY.unrecordedAfterOneOfOne
                            : LIBRARY_COPY.unrecordedAfterOne
                          : LIBRARY_COPY.unrecordedAfter}
                      </span>
                    )}
                  </span>
                </summary>
                <p className="mt-1.5 pl-4 text-caption text-text-secondary">
                  {f.checks}{" "}
                  <span data-truth-scope={inventory.kind}>
                    {n(f.evals, inventory)} {f.evals === 1 ? LIBRARY_COPY.checksOne : LIBRARY_COPY.checks}.
                  </span>
                </p>
              </details>
            </li>
          ))}
        </ul>

        <div
          data-testid="evals-golden"
          className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2.5 text-caption text-text-secondary space-y-1"
        >
          <p className="text-caption-strong text-text-primary">{LIBRARY_COPY.goldenTitle}</p>
          <p>
            {LIBRARY_COPY.goldenGets} {n(board.golden.passing, golden)} {LIBRARY_COPY.goldenOf}{" "}
            {n(board.golden.total, golden)} {LIBRARY_COPY.goldenAfter}
          </p>
          <p>
            {LIBRARY_COPY.floorBefore} {n(board.golden.floor, golden)}
            {LIBRARY_COPY.floorAfter}
          </p>
        </div>
        <ChanceFailures />
        {children}
      </div>
    </EvalsSection>
  );
}
