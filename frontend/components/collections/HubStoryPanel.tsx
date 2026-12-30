"use client";

import React from "react";
import {
  HUB_WITHHELD_COPY,
  PHASE_BADGE_LABELS,
  type GroundedCommentaryPayload,
  type StoryRankedModulesPayload,
} from "@/lib/hubStoryComposer";

export interface HubStoryPanelProps {
  rankedModules: StoryRankedModulesPayload | null | undefined;
  commentary: GroundedCommentaryPayload | null | undefined;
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
 * Phase-aware Story Composer panel for Collection / Event Hubs (#16814 & #12288).
 * Built strictly with light-mode `globals.css` tokens, ruling-138 wording,
 * zero causal terms, zero venue names, and overflow-safe mobile/desktop grids.
 */
export default function HubStoryPanel({
  rankedModules,
  commentary,
}: HubStoryPanelProps) {
  if (!rankedModules && !commentary) return null;

  const phase = rankedModules?.phase ?? commentary?.phase ?? null;
  const phaseKey = phase ?? "unknown";
  const phaseLabel = phase ? PHASE_BADGE_LABELS[phase] : "Unknown";
  const pillStyle = PHASE_PILL_STYLES[phaseKey] ?? PHASE_PILL_STYLES.unknown;

  const modules = rankedModules?.modules ?? [];
  const withheldCount = rankedModules?.withheld_modules?.length ?? 0;

  return (
    <section
      data-testid="hub-story-panel"
      data-phase={phaseKey}
      aria-label="Collection Brief"
      className="w-full overflow-hidden rounded-2xl border border-surface-border bg-surface-card shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surface-border px-4 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <span
            data-testid="hub-story-phase-badge"
            className={`inline-flex shrink-0 items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${pillStyle}`}
          >
            {phaseLabel}
          </span>
          <h2 className="truncate text-sm font-semibold text-text-primary">
            Collection Brief
          </h2>
        </div>
        {commentary?.source_label && (
          <span className="shrink-0 text-[11px] text-text-secondary">
            {commentary.source_label}
          </span>
        )}
      </div>

      {commentary && (
        <div
          data-testid="hub-story-commentary"
          data-status={commentary.status}
          className="border-b border-surface-border bg-surface-deep/70 px-4 py-3"
        >
          {commentary.status === "withheld" ? (
            <p
              data-testid="hub-story-withheld"
              className="text-xs font-medium text-text-secondary-strong"
            >
              {HUB_WITHHELD_COPY[commentary.withheld_reason ?? ""] ??
                "Summary withheld — verified probability unavailable."}
            </p>
          ) : (
            <ul className="space-y-1.5">
              {commentary.lines.map((line, idx) => (
                <li
                  key={`${line.kind}-${idx}`}
                  data-testid="hub-story-line"
                  className="text-sm leading-snug text-text-primary"
                >
                  {line.text}
                </li>
              ))}
            </ul>
          )}
          {commentary.status === "ready" && (
            <p className="mt-2 text-[11px] text-text-secondary">
              Observed probabilities only
            </p>
          )}
        </div>
      )}

      {modules.length > 0 && (
        <div className="p-4">
          <ol className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {modules.map((mod) => (
              <li
                key={mod.kind}
                data-testid="hub-story-module"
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
              </li>
            ))}
          </ol>
          {withheldCount > 0 && (
            <p
              data-testid="hub-story-withheld-count"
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
