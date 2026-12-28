"use client";

import React from "react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import {
  PHASE_BADGE_LABELS,
  WITHHELD_COPY,
  type GroundedCommentaryPayload,
  type StoryRankedModulesPayload,
} from "@/lib/storyComposerModules";

export interface StoryModuleStackProps {
  rankedModules: StoryRankedModulesPayload | null | undefined;
  commentary: GroundedCommentaryPayload | null | undefined;
  /** Optional headline reading formatted via shared formatProbabilityPercent. */
  headlineProbability?: number | null;
  headlineLabel?: string;
}

const PHASE_PILL_STYLES: Record<string, string> = {
  pre_event: "bg-stone-100 text-stone-700 border-stone-200",
  in_play: "bg-emerald-50 text-emerald-800 border-emerald-200",
  intermission: "bg-amber-50 text-amber-800 border-amber-200",
  delayed: "bg-amber-50 text-amber-900 border-amber-300",
  settled: "bg-stone-100 text-stone-800 border-stone-300",
};

/**
 * Phase-aware Story Module stack and number-grounded commentary panel
 * (#16814 Slice 2). Built with light-mode Bain Luck tokens and overflow-safe
 * layout for 390px mobile and 1280px desktop.
 */
export default function StoryModuleStack({
  rankedModules,
  commentary,
  headlineProbability,
  headlineLabel,
}: StoryModuleStackProps) {
  if (!rankedModules && !commentary) return null;

  const phase = rankedModules?.phase ?? commentary?.phase ?? "pre_event";
  const phaseLabel = PHASE_BADGE_LABELS[phase] ?? phase;
  const pillStyle = PHASE_PILL_STYLES[phase] ?? PHASE_PILL_STYLES.pre_event;

  const formattedHeadline =
    typeof headlineProbability === "number" &&
    Number.isFinite(headlineProbability) &&
    headlineProbability >= 0 &&
    headlineProbability <= 1
      ? formatProbabilityPercent(headlineProbability)
      : null;

  const modules = rankedModules?.modules ?? [];
  const withheldCount = rankedModules?.withheld_modules?.length ?? 0;

  return (
    <section
      data-testid="story-module-stack"
      data-phase={phase}
      className="w-full overflow-hidden rounded-2xl border border-stone-200 bg-white shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-100 px-4 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <span
            data-testid="story-phase-badge"
            className={`inline-flex shrink-0 items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${pillStyle}`}
          >
            {phaseLabel}
          </span>
          <h2 className="truncate text-sm font-semibold text-stone-900">
            Below the Chart
          </h2>
        </div>
        {formattedHeadline && (
          <div className="flex shrink-0 items-baseline gap-1.5 text-xs text-stone-600">
            {headlineLabel && <span className="truncate">{headlineLabel}</span>}
            <span
              data-testid="story-headline-prob"
              className="font-semibold tabular-nums text-stone-900"
            >
              {formattedHeadline}
            </span>
          </div>
        )}
      </div>

      {commentary && (
        <div
          data-testid="story-grounded-commentary"
          data-status={commentary.status}
          className="border-b border-stone-100 bg-stone-50/70 px-4 py-3"
        >
          {commentary.status === "withheld" ? (
            <p
              data-testid="story-commentary-withheld"
              className="text-xs font-medium text-stone-600"
            >
              {WITHHELD_COPY[commentary.withheld_reason ?? ""] ??
                "Commentary withheld — verified quote unavailable."}
            </p>
          ) : (
            <ul className="space-y-1.5">
              {commentary.lines.map((line, idx) => (
                <li
                  key={`${line.kind}-${idx}`}
                  data-testid="story-commentary-line"
                  className="text-sm leading-snug text-stone-800"
                >
                  {line.text}
                </li>
              ))}
            </ul>
          )}
          {(commentary.source_label || commentary.status === "ready") && (
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-stone-500">
              {commentary.source_label && <span>Source: {commentary.source_label}</span>}
              {commentary.status === "ready" && (
                <span>Observed market readings only</span>
              )}
            </div>
          )}
        </div>
      )}

      {modules.length > 0 && (
        <div className="p-4">
          <ol className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {modules.map((mod) => (
              <li
                key={mod.kind}
                data-testid="story-ranked-module"
                data-module-kind={mod.kind}
                data-module-rank={mod.rank}
                className="flex min-w-0 flex-col justify-between rounded-xl border border-stone-200 bg-white px-3.5 py-2.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-stone-100 text-[11px] font-semibold tabular-nums text-stone-700">
                      {mod.rank}
                    </span>
                    <span className="truncate text-sm font-semibold text-stone-900">
                      {mod.title}
                    </span>
                  </div>
                  <span className="shrink-0 rounded-md bg-stone-100 px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-stone-600">
                    {mod.item_count} {mod.item_count === 1 ? "item" : "items"}
                  </span>
                </div>
                {mod.summary && (
                  <p className="mt-1.5 line-clamp-2 text-xs leading-snug text-stone-600">
                    {mod.summary}
                  </p>
                )}
              </li>
            ))}
          </ol>
          {withheldCount > 0 && (
            <p
              data-testid="story-withheld-modules-note"
              className="mt-2.5 text-[11px] text-stone-500"
            >
              {withheldCount} out-of-phase or unavailable{" "}
              {withheldCount === 1 ? "module" : "modules"} hidden
            </p>
          )}
        </div>
      )}
    </section>
  );
}
