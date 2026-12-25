"use client";

import type { CloverState } from "@/lib/tasteArena/types";

interface CloverCompanionProps {
  clover: CloverState;
  xpGainPulse?: number | null;
  stageUp?: boolean;
  compact?: boolean;
}

const MOOD_BADGE: Record<CloverState["mood"], string> = {
  curious: "bg-surface-elevated text-text-secondary",
  delighted: "bg-accent-live/15 text-accent-live",
  roasted: "bg-accent-warning/15 text-accent-warning",
  streak: "bg-accent-brand/15 text-accent-brand",
};

const MOOD_LABEL: Record<CloverState["mood"], string> = {
  curious: "Watching",
  delighted: "Spot on",
  roasted: "Plot twist",
  streak: "On a roll",
};

export function CloverSvg({ stage, mood }: { stage: CloverState["stage"]; mood: CloverState["mood"] }) {
  const leafColor =
    stage === 5
      ? "text-accent-warning"
      : stage === 4
        ? "text-accent-futures"
        : stage === 3
          ? "text-accent-brand"
          : "text-accent-live";

  const auraClass =
    stage === 5
      ? "text-accent-warning/20"
      : stage === 4
        ? "text-accent-futures/15"
        : stage >= 2
          ? "text-accent-brand/15"
          : "text-accent-live/10";

  return (
    <svg
      viewBox="0 0 80 80"
      role="img"
      aria-label={`Clover stage ${stage}`}
      className="h-14 w-14 shrink-0"
    >
      {/* Subtle aura rings evolve with stage */}
      {stage >= 2 && <circle cx="40" cy="40" r="34" fill="currentColor" className={auraClass} />}
      {stage >= 4 && (
        <circle
          cx="40"
          cy="40"
          r="37"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeDasharray="4 4"
          className={leafColor}
        />
      )}

      {/* Stage 5 crown halo */}
      {stage === 5 && (
        <path
          d="M27 19 L32 10 L40 16 L48 10 L53 19 Z"
          fill="currentColor"
          className="text-accent-warning"
        />
      )}

      {/* Stage 4 oracle floating sparkles */}
      {stage >= 4 && (
        <g fill="currentColor" className="text-accent-warning">
          <circle cx="16" cy="22" r="2.2" />
          <circle cx="64" cy="24" r="2.2" />
          <circle cx="18" cy="58" r="1.8" />
        </g>
      )}

      {/* Stem */}
      <path
        d="M40 46 Q41 60 36 69"
        fill="none"
        stroke="currentColor"
        strokeWidth="3.5"
        strokeLinecap="round"
        className="text-accent-brand"
      />

      {/* Leaves scale up from Sprout Scout (2 leaves) to 3 & 4 leaf Clover */}
      <g fill="currentColor" className={leafColor}>
        <circle cx="29" cy="35" r={stage === 1 ? 10 : 12} />
        <circle cx="51" cy="35" r={stage === 1 ? 10 : 12} />
        {stage >= 2 && <circle cx="40" cy="25" r="12" />}
        {stage >= 3 && <circle cx="40" cy="46" r="11" />}
      </g>

      {/* Center face plate */}
      <circle cx="40" cy="38" r="11" fill="currentColor" className="text-surface-card" />

      {/* Stage 3 Line Hound scarf / visor bar */}
      {stage === 3 && (
        <rect
          x="29"
          y="33"
          width="22"
          height="5"
          rx="2.5"
          fill="currentColor"
          className="text-text-primary/15"
        />
      )}

      {/* Stage 4+ monocle/spectacle rim */}
      {stage >= 4 && (
        <circle
          cx="35.5"
          cy="36"
          r="4.2"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.4"
          className="text-accent-warning"
        />
      )}

      {/* Eyes change by mood */}
      <g fill="currentColor" stroke="currentColor" className="text-text-primary">
        {mood === "delighted" ? (
          <>
            <path d="M33 37 Q35.5 34 38 37" fill="none" strokeWidth="1.8" strokeLinecap="round" />
            <path d="M42 37 Q44.5 34 47 37" fill="none" strokeWidth="1.8" strokeLinecap="round" />
          </>
        ) : mood === "roasted" ? (
          <>
            <circle cx="35.5" cy="36" r="1.5" stroke="none" />
            <path d="M42 36 H47" fill="none" strokeWidth="1.8" strokeLinecap="round" />
          </>
        ) : (
          <>
            <circle cx="35.5" cy="36" r="1.7" stroke="none" />
            <circle cx="44.5" cy="36" r="1.7" stroke="none" />
          </>
        )}
      </g>

      {/* Mouth */}
      {mood === "delighted" || mood === "streak" ? (
        <path
          d="M36 42 Q40 46 44 42"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          className="text-text-primary"
        />
      ) : mood === "roasted" ? (
        <path
          d="M36 43 Q40 41 44 43"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          className="text-text-primary"
        />
      ) : (
        <path
          d="M37 42.5 H43"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          className="text-text-primary"
        />
      )}
    </svg>
  );
}

export default function CloverCompanion({
  clover,
  xpGainPulse,
  stageUp,
  compact = false,
}: CloverCompanionProps) {
  const stageFloor = clover.min_xp;
  const stageCeil = clover.next_stage_xp ?? clover.xp;
  const span = Math.max(1, stageCeil - stageFloor);
  const progressPct =
    clover.next_stage_xp === null
      ? 100
      : Math.max(4, Math.min(100, Math.round(((clover.xp - stageFloor) / span) * 100)));

  return (
    <div
      data-testid="clover-companion"
      data-stage={clover.stage}
      data-mood={clover.mood}
      className={`flex items-start gap-3 rounded-card border border-surface-border bg-surface-card shadow-card ${
        compact ? "p-3" : "p-4"
      }`}
    >
      <div className="relative">
        <CloverSvg stage={clover.stage} mood={clover.mood} />
        {stageUp && (
          <span className="absolute -top-1 -right-1 rounded-full bg-accent-warning px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-text-primary">
            Lv up
          </span>
        )}
      </div>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-semibold text-text-primary">{clover.stage_name}</span>
          <span className="rounded-md bg-surface-elevated px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wide text-text-secondary tabular-nums">
            Stage {clover.stage}/5
          </span>
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${MOOD_BADGE[clover.mood]}`}
          >
            {MOOD_LABEL[clover.mood]}
          </span>
          {clover.streak > 0 && (
            <span className="rounded-full bg-accent-brand/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-accent-brand tabular-nums">
              {clover.streak} streak
            </span>
          )}
          {xpGainPulse ? (
            <span className="rounded-full bg-accent-live/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-accent-live tabular-nums">
              +{xpGainPulse} XP
            </span>
          ) : null}
        </div>

        {/* Speech bubble */}
        {clover.last_quip ? (
          <p
            data-testid="clover-quip"
            className="mt-2 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-sm text-text-primary"
          >
            {clover.last_quip}
          </p>
        ) : null}

        {/* XP progress bar */}
        <div className="mt-2.5 flex items-center gap-2">
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-elevated">
            <div
              className="h-full rounded-full bg-accent-brand transition-all duration-300 ease-out"
              style={{ width: `${progressPct}%` }}
            />
          </div>
          <span className="font-mono text-[11px] font-medium text-text-secondary tabular-nums">
            {clover.next_stage_xp !== null
              ? `${clover.xp} / ${clover.next_stage_xp} XP`
              : `${clover.xp} XP · Max`}
          </span>
        </div>
      </div>
    </div>
  );
}
