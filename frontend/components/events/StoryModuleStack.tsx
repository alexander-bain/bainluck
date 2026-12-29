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
  pre_event: "bg-surface-elevated text-text-secondary-strong border-surface-border",
  in_play: "bg-accent-live/10 text-accent-live border-accent-live/30",
  intermission: "bg-accent-warning/10 text-accent-warning border-accent-warning/30",
  delayed: "bg-accent-warning/15 text-accent-warning border-accent-warning/40",
  settled: "bg-surface-elevated text-text-primary border-surface-border",
  unknown: "bg-surface-elevated text-text-secondary border-surface-border",
};

/**
 * Phase-aware Story Module stack and number-grounded commentary panel
 * (#16814 Slice 2). Built with light-mode Bain Luck design-system tokens
 * (`bg-surface-*`, `text-text-*`, `border-surface-border`, `accent-*`) and
 * overflow-safe layout for 390px mobile and 1280px desktop.
 */
export default function StoryModuleStack({
  rankedModules,
  commentary,
  headlineProbability,
  headlineLabel,
}: StoryModuleStackProps) {
  if (!rankedModules && !commentary) return null;

  const phase = rankedModules?.phase ?? commentary?.phase ?? null;
  const phaseKey = phase ?? "unknown";
  const phaseLabel = phase ? PHASE_BADGE_LABELS[phase] : "Unknown";
  const pillStyle = PHASE_PILL_STYLES[phaseKey] ?? PHASE_PILL_STYLES.unknown;

  const formattedHeadline =
    typeof headlineProbability === "number" &&
    Number.isFinite(headlineProbability) &&
    headlineProbability >= 0 &&
    headlineProbability <= 1
      ? formatProbabilityPercent(headlineProbability)
      : null;

  const modules = rankedModules?.modules ?? [];
  const withheldCount = rankedModules?.withheld_modules?.length ?? 0;

  // Defense in depth: never render a ready commentary headline whose price
  // disagrees with the displayed hero probability on the same screen.
  const headlineLineProb = commentary?.lines?.find((l) => l.kind === "headline_prob")
    ?.metrics?.current_prob;
  const hasPriceMismatch =
    commentary?.status === "ready" &&
    formattedHeadline !== null &&
    typeof headlineLineProb === "number" &&
    Number.isFinite(headlineLineProb) &&
    formatProbabilityPercent(headlineLineProb) !== formattedHeadline;
  const effectiveCommentary: GroundedCommentaryPayload | null | undefined = hasPriceMismatch
    ? {
        ...commentary,
        status: "withheld",
        withheld_reason: "live_price_updated",
        lines: [],
      }
    : commentary;

  return (
    <section
      data-testid="story-module-stack"
      data-phase={phaseKey}
      className="w-full overflow-hidden rounded-2xl border border-surface-border bg-surface-card shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surface-border px-4 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <span
            data-testid="story-phase-badge"
            className={`inline-flex shrink-0 items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${pillStyle}`}
          >
            {phaseLabel}
          </span>
          <h2 className="truncate text-sm font-semibold text-text-primary">
            Below the Chart
          </h2>
        </div>
        {formattedHeadline && (
          <div className="flex shrink-0 items-baseline gap-1.5 text-xs text-text-secondary">
            {headlineLabel && <span className="truncate">{headlineLabel}</span>}
            <span
              data-testid="story-headline-prob"
              className="font-semibold tabular-nums text-text-primary"
            >
              {formattedHeadline}
            </span>
          </div>
        )}
      </div>

      {effectiveCommentary && (
        <div
          data-testid="story-grounded-commentary"
          data-status={effectiveCommentary.status}
          className="border-b border-surface-border bg-surface-deep/70 px-4 py-3"
        >
          {effectiveCommentary.status === "withheld" ? (
            <p
              data-testid="story-commentary-withheld"
              className="text-xs font-medium text-text-secondary-strong"
            >
              {WITHHELD_COPY[effectiveCommentary.withheld_reason ?? ""] ??
                "Commentary withheld — verified quote unavailable."}
            </p>
          ) : (
            <ul className="space-y-1.5">
              {effectiveCommentary.lines.map((line, idx) => (
                <li
                  key={`${line.kind}-${idx}`}
                  data-testid="story-commentary-line"
                  className="text-sm leading-snug text-text-primary"
                >
                  {line.text}
                </li>
              ))}
            </ul>
          )}
          {(effectiveCommentary.source_label || effectiveCommentary.status === "ready") && (
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-secondary">
              {effectiveCommentary.source_label && <span>Source: {effectiveCommentary.source_label}</span>}
              {effectiveCommentary.status === "ready" && (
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
                className="flex min-w-0 flex-col justify-between rounded-xl border border-surface-border bg-surface-card px-3.5 py-2.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-surface-elevated text-[11px] font-semibold tabular-nums text-text-secondary-strong">
                      {mod.rank}
                    </span>
                    <span className="truncate text-sm font-semibold text-text-primary">
                      {mod.title}
                    </span>
                  </div>
                  <span className="shrink-0 rounded-md bg-surface-elevated px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-text-secondary-strong">
                    {mod.item_count} {mod.item_count === 1 ? "item" : "items"}
                  </span>
                </div>
                {mod.summary && (
                  <p className="mt-1.5 line-clamp-2 text-xs leading-snug text-text-secondary">
                    {mod.summary}
                  </p>
                )}
              </li>
            ))}
          </ol>
          {withheldCount > 0 && (
            <p
              data-testid="story-withheld-modules-note"
              className="mt-2.5 text-[11px] text-text-secondary"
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
