"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { fetchGolfTournament, formatProbability } from "@/lib/api";
import {
  selectCutSweat,
  selectExpectationSurprises,
  selectPreTournamentBoard,
} from "@/lib/golfFanStory";
import { selectTopGolfProps } from "@/lib/golfPropRanking";
import { formatMovementPoints, movementPoints, NO_READING } from "@/lib/probabilityDisplay";
import type {
  GolfChampionRecap,
  GolfCutLine,
  GolfGolfer,
  GolfLiveState,
  GolfMover1h,
  GolfTournamentDetailResponse,
} from "@/lib/types";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import { EvolutionViewWithFallback } from "@/components/golf/GolfWinnerEvolutionChart";
import { MoversStrip } from "@/components/golf/MoversStrip";

const LIVE_POLL_INTERVAL_MS = 60_000;

function formatUtcDateRange(start?: string | null, end?: string | null): string | null {
  if (!start) return null;
  const fmt = (iso: string, opts: Intl.DateTimeFormatOptions) =>
    new Date(iso).toLocaleDateString("en-US", { ...opts, timeZone: "UTC" });
  const startLabel = fmt(start, { month: "short", day: "numeric" });
  if (!end) return startLabel;
  const fullOpts: Intl.DateTimeFormatOptions = { year: "numeric", month: "short", day: "numeric" };
  if (fmt(start, fullOpts) === fmt(end, fullOpts)) return startLabel;
  const sameMonth =
    fmt(start, { month: "short", year: "numeric" }) ===
    fmt(end, { month: "short", year: "numeric" });
  const endLabel = sameMonth
    ? fmt(end, { day: "numeric" })
    : fmt(end, { month: "short", day: "numeric" });
  return `${startLabel} – ${endLabel}`;
}

function formatUpdatedAt(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZone: "UTC",
    timeZoneName: "short",
  });
}

function resolveState(data: GolfTournamentDetailResponse): GolfLiveState {
  const explicit = data.tournament.live_state;
  if (
    explicit === "pre_tournament" ||
    explicit === "in_play" ||
    explicit === "delayed" ||
    explicit === "settled"
  ) {
    return explicit;
  }
  if (data.tournament.champion || data.tournament.schedule_status === "completed") {
    return "settled";
  }
  if (data.tournament.schedule_status === "in-progress") {
    return "in_play";
  }
  return "pre_tournament";
}

function isVerifiedPortrait(golfer: GolfGolfer): boolean {
  if (golfer.headshot_presentation !== "portrait") return false;
  const url = golfer.headshot_url?.trim() || "";
  if (!url.startsWith("https://")) return false;
  if (url.toLowerCase().includes("pexels")) return false;
  return true;
}

function GolferAvatar({ golfer }: { golfer: GolfGolfer }) {
  if (isVerifiedPortrait(golfer)) {
    return (
      <img
        src={golfer.headshot_url!}
        alt={golfer.name}
        width={28}
        height={28}
        loading="lazy"
        className="w-7 h-7 rounded-full object-cover object-top shrink-0 border border-surface-border bg-surface-elevated"
      />
    );
  }
  return (
    <span
      aria-hidden="true"
      data-testid="golfer-avatar-placeholder"
      className="w-7 h-7 rounded-full shrink-0 border border-surface-border bg-surface-elevated inline-flex items-center justify-center"
    />
  );
}

function formatWinProb(golfer: GolfGolfer): string {
  const prob = golfer.probability as number | null | undefined;
  if (prob == null || !Number.isFinite(prob)) return NO_READING;
  return formatProbability(
    prob,
    golfer.rendered_percent != null
      ? { rendered: golfer.rendered_percent }
      : undefined,
  );
}

function formatPosCell(golfer: GolfGolfer, state: GolfLiveState): string {
  if (state === "pre_tournament") {
    return golfer.rank != null ? String(golfer.rank) : NO_READING;
  }
  return golfer.position?.trim() || NO_READING;
}

function formatFinishProb(
  fraction: number | null | undefined,
  legacyPct: number | null | undefined,
  rendered?: number | null,
): string {
  if (fraction != null && Number.isFinite(fraction)) {
    return formatProbability(fraction, rendered != null ? { rendered } : undefined);
  }
  if (legacyPct != null && Number.isFinite(legacyPct)) {
    return formatProbability(legacyPct / 100);
  }
  return NO_READING;
}

function formatScoreCell(
  display: string | null | undefined,
  numeric: number | null | undefined,
): string {
  if (display != null && display.trim() !== "") return display;
  if (numeric == null || !Number.isFinite(numeric)) return NO_READING;
  if (numeric === 0) return "E";
  return numeric > 0 ? `+${numeric}` : `${numeric}`;
}

function formatThruCell(thru: string | null | undefined, state: GolfLiveState): string {
  if (state === "pre_tournament") return NO_READING;
  if (thru == null || thru.trim() === "") return NO_READING;
  return thru;
}

function scoreToneClass(numeric: number | null | undefined, display?: string | null): string {
  const val =
    numeric != null && Number.isFinite(numeric)
      ? numeric
      : display === "E"
        ? 0
        : display != null && /^[+-]\d+$/.test(display.trim())
          ? Number(display)
          : null;
  if (val == null) return "text-text-muted";
  if (val < 0) return "text-emerald-700 font-semibold";
  if (val > 0) return "text-rose-700";
  return "text-text-secondary";
}

function SwingCell({ movement }: { movement: number | null | undefined }) {
  const pts = movementPoints(movement);
  if (pts == null || pts === 0) {
    return <span className="text-text-muted">{NO_READING}</span>;
  }
  const isUp = pts > 0;
  return (
    <span className={`whitespace-nowrap ${isUp ? "text-emerald-700 font-medium" : "text-rose-700 font-medium"}`}>
      {isUp ? "▲" : "▼"} {formatMovementPoints(movement)} pts
    </span>
  );
}

function formatSignedPts(pts: number | null | undefined): string {
  if (pts == null || !Number.isFinite(pts)) return NO_READING;
  const rounded = Math.round(pts * 10) / 10;
  if (rounded === 0) return "0.0";
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(1)}`;
}

function VsPreCell({ pts }: { pts: number | null | undefined }) {
  if (pts == null || !Number.isFinite(pts)) {
    return <span className="text-text-muted">{NO_READING}</span>;
  }
  const rounded = Math.round(pts * 10) / 10;
  if (rounded === 0) {
    return <span className="text-text-secondary">0.0</span>;
  }
  const isUp = rounded > 0;
  return (
    <span className={isUp ? "text-emerald-700 font-medium" : "text-rose-700 font-medium"}>
      {formatSignedPts(rounded)} pts
    </span>
  );
}

function sourceDisplayLabel(src?: string): string | null {
  if (!src) return null;
  const map: Record<string, string> = {
    datagolf: "DataGolf",
    datagolf_model: "DataGolf model",
    polymarket: "Polymarket",
    kalshi: "Kalshi",
    odds_api: "Sportsbooks",
  };
  return map[src] ?? src.charAt(0).toUpperCase() + src.slice(1);
}

function HowItWasWonPanel({ recap }: { recap: GolfChampionRecap }) {
  const hasPre = recap.pre_tournament_win_prob != null && Number.isFinite(recap.pre_tournament_win_prob);
  const rawLow =
    recap.lowest_in_play_win_prob_raw != null && Number.isFinite(recap.lowest_in_play_win_prob_raw)
      ? recap.lowest_in_play_win_prob_raw
      : recap.lowest_in_play_win_prob != null && Number.isFinite(recap.lowest_in_play_win_prob)
        ? recap.lowest_in_play_win_prob / 100
        : null;
  const hasLow = rawLow != null;
  const outperformers = recap.top_outperformers ?? [];
  if (!hasPre && !hasLow && outperformers.length === 0) return null;

  return (
    <div
      data-testid="golf-how-it-was-won"
      className="w-full min-w-0 rounded-lg border border-emerald-200/80 bg-emerald-50/40 p-3 sm:p-3.5 space-y-2.5"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-emerald-900">
          How It Was Won
        </h2>
        <span className="text-[11px] text-emerald-800/80">{recap.champion}</span>
      </div>
      {(hasPre || hasLow) && (
        <div className="grid grid-cols-2 sm:flex sm:flex-wrap gap-3 text-xs">
          {hasPre && (
            <div className="rounded-md border border-emerald-200 bg-surface-card px-2.5 py-1.5 min-w-0">
              <div className="text-[10px] font-medium uppercase tracking-wide text-text-muted">
                Pre-Tournament
              </div>
              <div className="font-mono font-semibold text-text-primary tabular-nums mt-0.5">
                {formatProbability((recap.pre_tournament_win_prob as number) / 100)}
                {recap.pre_tournament_rank != null && (
                  <span className="font-sans font-normal text-text-muted">
                    {" "}
                    · #{recap.pre_tournament_rank} fav
                  </span>
                )}
              </div>
            </div>
          )}
          {hasLow && (
            <div className="rounded-md border border-emerald-200 bg-surface-card px-2.5 py-1.5 min-w-0">
              <div className="text-[10px] font-medium uppercase tracking-wide text-text-muted">
                Lowest Live Win %
              </div>
              <div className="font-mono font-semibold text-text-primary tabular-nums mt-0.5">
                {formatProbability(rawLow as number)}
              </div>
            </div>
          )}
        </div>
      )}
      {outperformers.length > 0 && (
        <div className="pt-1 border-t border-emerald-200/70">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-emerald-900/80 mb-1.5">
            Biggest Top-10 Outperformers
          </div>
          <div className="flex flex-wrap gap-2">
            {outperformers.map((p) => (
              <div
                key={p.name}
                className="rounded-md border border-emerald-200 bg-surface-card px-2.5 py-1 text-xs flex items-center gap-1.5 min-w-0 max-w-full"
              >
                <span className="font-medium text-text-primary truncate">{p.name}</span>
                <span className="font-mono text-text-secondary shrink-0">{p.position}</span>
                <span className="text-text-muted shrink-0">
                  · Pre {formatProbability(p.pre_tournament_win_prob / 100)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function FavoritesAndSleepersBoard({
  favorites,
  sleepers,
}: {
  favorites: GolfGolfer[];
  sleepers: GolfGolfer[];
}) {
  if (favorites.length === 0) return null;
  const renderRow = (g: GolfGolfer) => {
    const pct =
      g.pre_tournament_win_prob != null
        ? formatProbability(g.pre_tournament_win_prob / 100)
        : formatWinProb(g);
    return (
      <div
        key={g.name}
        className="flex items-center justify-between gap-2 rounded-lg border border-surface-border bg-surface-elevated/30 px-2.5 py-2 min-w-0"
      >
        <div className="flex items-center gap-2 min-w-0">
          <GolferAvatar golfer={g} />
          <span className="text-xs sm:text-sm font-medium text-text-primary truncate">{g.name}</span>
        </div>
        <span className="font-mono text-xs sm:text-sm font-semibold text-text-primary tabular-nums shrink-0">
          {pct}
        </span>
      </div>
    );
  };
  return (
    <section
      data-testid="golf-favorites-sleepers"
      className="w-full min-w-0 rounded-xl border border-surface-border bg-surface-card p-3.5 sm:p-4"
    >
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 min-w-0">
        <div className="space-y-2 min-w-0">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-text-secondary">
            Favorites
          </h2>
          <div className="space-y-1.5">{favorites.map(renderRow)}</div>
        </div>
        {sleepers.length > 0 && (
          <div className="space-y-2 min-w-0">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-text-secondary">
              Sleepers to Watch
            </h2>
            <div className="space-y-1.5">{sleepers.map(renderRow)}</div>
          </div>
        )}
      </div>
    </section>
  );
}

function SurprisesVsExpectationsCard({
  risers,
  fallers,
}: {
  risers: GolfGolfer[];
  fallers: GolfGolfer[];
}) {
  if (risers.length === 0 && fallers.length === 0) return null;
  const renderList = (items: GolfGolfer[], positive: boolean) => (
    <div className="space-y-1.5 min-w-0">
      {items.map((g) => (
        <div
          key={g.name}
          className="flex items-center justify-between gap-2 rounded-lg border border-surface-border bg-surface-elevated/25 px-2.5 py-2 min-w-0"
        >
          <div className="flex items-center gap-2 min-w-0">
            <GolferAvatar golfer={g} />
            <div className="min-w-0">
              <div className="text-xs sm:text-sm font-medium text-text-primary truncate">{g.name}</div>
              <div className="text-[11px] text-text-muted tabular-nums">
                {g.pre_tournament_win_prob != null
                  ? `Pre ${formatProbability(g.pre_tournament_win_prob / 100)}`
                  : "Pre —"}{" "}
                → {formatWinProb(g)}
              </div>
            </div>
          </div>
          <span
            className={`font-mono text-xs font-semibold tabular-nums shrink-0 ${
              positive ? "text-emerald-700" : "text-rose-700"
            }`}
          >
            {formatSignedPts(g.vs_expectation_pts)} pts
          </span>
        </div>
      ))}
    </div>
  );
  return (
    <section
      data-testid="golf-surprises-vs-expectations"
      className="w-full min-w-0 rounded-xl border border-surface-border bg-surface-card p-3.5 sm:p-4 space-y-3"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-text-secondary">
          Surprises vs. Expectations
        </h2>
        <span className="text-[11px] text-text-muted shrink-0">vs Pre-Tournament</span>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 min-w-0">
        {risers.length > 0 && (
          <div className="space-y-2 min-w-0">
            <h3 className="text-[11px] font-semibold uppercase tracking-wide text-emerald-800">
              Biggest Risers
            </h3>
            {renderList(risers, true)}
          </div>
        )}
        {fallers.length > 0 && (
          <div className="space-y-2 min-w-0">
            <h3 className="text-[11px] font-semibold uppercase tracking-wide text-rose-800">
              Stumbling Favorites
            </h3>
            {renderList(fallers, false)}
          </div>
        )}
      </div>
    </section>
  );
}

function CutSweatModule({
  favoritesInDanger,
  bubbleGrinders,
  cutDisplay,
}: {
  favoritesInDanger: { golfer: GolfGolfer; makeCutProb: number }[];
  bubbleGrinders: { golfer: GolfGolfer; makeCutProb: number }[];
  cutDisplay: string | null | undefined;
}) {
  const renderCandidate = (
    item: { golfer: GolfGolfer; makeCutProb: number },
    dangerTone: boolean,
  ) => {
    const g = item.golfer;
    const scoreText = formatScoreCell(g.total_score_display, g.total_score);
    return (
      <div
        key={g.name}
        className="flex items-center justify-between gap-2 rounded-lg border border-surface-border bg-surface-card px-2.5 py-2 min-w-0"
      >
        <div className="flex items-center gap-2 min-w-0">
          <GolferAvatar golfer={g} />
          <div className="min-w-0">
            <div className="text-xs sm:text-sm font-medium text-text-primary truncate">{g.name}</div>
            <div className="text-[11px] text-text-muted tabular-nums">
              {g.position?.trim() || NO_READING} · {scoreText}
              {g.thru ? ` · thru ${g.thru}` : ""}
              {g.pre_tournament_win_prob != null
                ? ` · Pre ${formatProbability(g.pre_tournament_win_prob / 100)}`
                : ""}
            </div>
          </div>
        </div>
        <div className="text-right shrink-0">
          <div
            className={`font-mono text-xs sm:text-sm font-semibold tabular-nums ${
              dangerTone ? "text-rose-700" : "text-amber-800"
            }`}
          >
            {formatProbability(item.makeCutProb)}
          </div>
          <div className="text-[10px] text-text-muted">to make cut</div>
        </div>
      </div>
    );
  };

  return (
    <section
      data-testid="golf-cut-sweat"
      className="w-full min-w-0 rounded-xl border border-amber-300/80 bg-amber-50/40 p-3.5 sm:p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-amber-900">
          Cut Sweat · On the Bubble
        </h2>
        {cutDisplay && (
          <span className="rounded-full border border-amber-300 bg-surface-card px-2 py-0.5 text-[11px] font-medium text-amber-900">
            Projected cut: {cutDisplay}
          </span>
        )}
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 min-w-0">
        {favoritesInDanger.length > 0 && (
          <div className="space-y-2 min-w-0">
            <h3 className="text-[11px] font-semibold uppercase tracking-wide text-rose-800">
              Favorites in Danger
            </h3>
            <div className="space-y-1.5">
              {favoritesInDanger.map((item) => renderCandidate(item, true))}
            </div>
          </div>
        )}
        {bubbleGrinders.length > 0 && (
          <div className="space-y-2 min-w-0">
            <h3 className="text-[11px] font-semibold uppercase tracking-wide text-amber-900">
              On the Bubble
            </h3>
            <div className="space-y-1.5">
              {bubbleGrinders.map((item) => renderCandidate(item, false))}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}

function TopTournamentPropsSection({
  props,
  liveState,
}: {
  props: ReturnType<typeof selectTopGolfProps>;
  liveState: GolfLiveState;
}) {
  if (props.length === 0) return null;
  const isSettled = liveState === "settled";
  return (
    <section
      data-testid="golf-top-props"
      aria-label="Top Tournament Props"
      className="w-full min-w-0 rounded-xl border border-surface-border bg-surface-card p-3.5 sm:p-4 space-y-3"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-text-primary">
          {isSettled ? "Resolved Tournament Props" : "Top Tournament Props"}
        </h2>
        <span className="text-xs text-text-muted shrink-0">
          {isSettled ? "Final results" : "Ranked by drama"}
        </span>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 min-w-0">
        {props.map((item) => {
          const srcLabel = sourceDisplayLabel(item.market.source);
          const movePts = isSettled ? null : movementPoints(item.maxAbsMove);
          return (
            <Link
              key={item.market.market_id}
              href={`/futures/${item.market.market_id}`}
              className="block rounded-lg border border-surface-border bg-surface-elevated/25 p-3 hover:bg-surface-elevated/60 hover:border-[#006747]/40 transition-colors min-w-0"
            >
              <div className="flex items-center justify-between gap-2 mb-1.5">
                <span className="rounded-full border border-surface-border bg-surface-card px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-text-secondary shrink-0">
                  {item.sectionLabel}
                </span>
                {srcLabel && (
                  <span className="text-[10px] text-text-muted truncate">{srcLabel}</span>
                )}
              </div>
              <div className="text-xs sm:text-sm font-medium text-text-primary line-clamp-2 break-words">
                {item.market.market_name}
              </div>
              <div className="mt-2 flex items-center justify-between gap-2 text-xs min-w-0">
                <span className="text-text-secondary truncate">{item.leadOutcomeName}</span>
                <div className="flex items-center gap-2 shrink-0 font-mono tabular-nums">
                  {movePts != null && movePts > 0 && (
                    <span className="text-[11px] text-text-muted">
                      ±{formatMovementPoints(item.maxAbsMove)} pts
                    </span>
                  )}
                  <span className="font-semibold text-text-primary">
                    {item.isResolved && isSettled ? "Final" : formatProbability(item.leadProb)}
                  </span>
                </div>
              </div>
            </Link>
          );
        })}
      </div>
    </section>
  );
}

function WhatJustMovedStrip({ movers }: { movers: GolfMover1h[] }) {
  if (!movers || movers.length === 0) return null;
  return (
    <section data-testid="golf-what-just-moved" className="w-full max-w-full min-w-0 overflow-hidden">
      <div className="flex items-center justify-between gap-2 mb-2.5">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-text-secondary">
          What just moved (1h)
        </h2>
        <span className="text-[11px] text-text-muted shrink-0">Win prob swing</span>
      </div>
      <div className="flex w-full max-w-full gap-2.5 overflow-x-auto pb-1">
        {movers.map((mover) => {
          const pts = movementPoints(mover.movement_1h);
          if (pts == null || pts === 0) return null;
          const isUp = pts > 0;
          return (
            <div
              key={mover.name}
              className="flex-shrink-0 w-[164px] rounded-lg border border-surface-border bg-surface-card p-3"
            >
              <div
                className={`text-sm font-bold tabular-nums ${
                  isUp ? "text-emerald-700" : "text-rose-700"
                }`}
              >
                {isUp ? "▲" : "▼"} {formatMovementPoints(mover.movement_1h)} pts
              </div>
              <div className="text-sm font-medium text-text-primary truncate mt-0.5">
                {mover.name}
              </div>
              <div className="text-xs font-mono text-text-secondary mt-1 tabular-nums">
                {formatProbability(mover.probability)} to win
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function cutLineLabel(
  cutLine: GolfCutLine | null | undefined,
  state?: GolfLiveState,
): string | null {
  if (!cutLine || !cutLine.cut_line_display) return null;
  const prefix =
    cutLine.cut_line_status === "final" || state === "settled"
      ? "Official cut"
      : "Projected cut";
  return `${prefix}: ${cutLine.cut_line_display}`;
}

function orderLeaderboardRows(
  golfers: GolfGolfer[],
  state: GolfLiveState,
  cutLine: GolfCutLine | null | undefined,
): { rows: GolfGolfer[]; cutDividerIndex: number } {
  if (state === "pre_tournament") {
    return { rows: golfers, cutDividerIndex: -1 };
  }
  const hasAnyCutFlag = golfers.some((g) => g.is_cut === true);
  const made = golfers.filter((g) => g.is_cut !== true);
  const missed = golfers.filter((g) => g.is_cut === true);
  const ordered = hasAnyCutFlag ? [...made, ...missed] : golfers;
  const showCutDivider =
    cutLine?.cut_line_display != null &&
    hasAnyCutFlag &&
    made.length > 0 &&
    missed.length > 0;
  return {
    rows: ordered,
    cutDividerIndex: showCutDivider ? made.length : -1,
  };
}

function StateBadge({ state, round }: { state: GolfLiveState; round?: number | null }) {
  const roundSuffix = round != null ? ` · R${round}` : "";
  if (state === "in_play") {
    return (
      <span
        data-testid="golf-state-badge"
        className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 text-xs font-semibold text-emerald-800"
      >
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-600 animate-pulse" aria-hidden="true" />
        Live{roundSuffix}
      </span>
    );
  }
  if (state === "delayed") {
    return (
      <span
        data-testid="golf-state-badge"
        className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 border border-amber-200 px-2.5 py-0.5 text-xs font-semibold text-amber-900"
      >
        <span className="h-1.5 w-1.5 rounded-full bg-amber-500" aria-hidden="true" />
        Play Delayed{roundSuffix}
      </span>
    );
  }
  if (state === "settled") {
    return (
      <span
        data-testid="golf-state-badge"
        className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 border border-slate-200 px-2.5 py-0.5 text-xs font-semibold text-slate-700"
      >
        Final
      </span>
    );
  }
  return (
    <span
      data-testid="golf-state-badge"
      className="inline-flex items-center gap-1.5 rounded-full bg-surface-elevated border border-surface-border px-2.5 py-0.5 text-xs font-semibold text-text-secondary"
    >
      Pre-Tournament
    </span>
  );
}

export function GolfLiveLeaderboardView({
  data,
  slug,
  showChart = true,
}: {
  data: GolfTournamentDetailResponse;
  slug: string;
  showChart?: boolean;
}) {
  const { tournament } = data;
  const liveState = resolveState(data);
  const currentRound = tournament.current_round ?? null;
  const cutLine = tournament.cut_line ?? null;
  const isRound1Or2 = currentRound === 1 || currentRound === 2;
  const cutLabel = cutLineLabel(cutLine, liveState);
  const dates = formatUtcDateRange(tournament.start_date, tournament.end_date);
  const updatedLabel = formatUpdatedAt(tournament.leaderboard_updated_at);

  const { rows, cutDividerIndex } = orderLeaderboardRows(data.golfers, liveState, cutLine);
  const shouldRenderCutDivider =
    isRound1Or2 && liveState !== "pre_tournament" && cutDividerIndex > 0 && cutLabel != null;

  const winGroup = data.markets.find((m) => m.type === "winner" || m.type === "win");
  const candidateIds = winGroup?.market_ids ?? [];
  const candidateNames = winGroup?.market_names ?? [];
  const winnerMarketPairs: Array<{ id: number; name?: string }> = candidateIds.map(
    (id, idx) => ({ id, name: candidateNames[idx] })
  );
  if (data.evolution_market_id != null) {
    const evoIdx = winnerMarketPairs.findIndex((p) => p.id === data.evolution_market_id);
    if (evoIdx > 0) {
      const [evoPair] = winnerMarketPairs.splice(evoIdx, 1);
      winnerMarketPairs.unshift(evoPair);
    } else if (evoIdx === -1) {
      winnerMarketPairs.unshift({ id: data.evolution_market_id, name: undefined });
    }
  }
  const winnerMarketIds = winnerMarketPairs.map((p) => p.id);
  const winnerMarketNames =
    winnerMarketPairs.length > 0 && winnerMarketPairs.some((p) => p.name != null)
      ? winnerMarketPairs.map((p) => p.name ?? `${tournament.name} — Winner`)
      : undefined;

  const movers1h = data.movers_1h ?? [];
  const hasAny24hMovers = data.biggest_movers && data.biggest_movers.length > 0;
  const showVsPreCol = liveState === "in_play" || liveState === "delayed";
  const preBoard = liveState === "pre_tournament" ? selectPreTournamentBoard(data.golfers) : null;
  const surprises = selectExpectationSurprises(data.golfers, liveState);
  const cutSweat = selectCutSweat(data.golfers, liveState, currentRound, cutLine);
  const topProps = selectTopGolfProps(
    data.related_futures,
    { liveState, currentRound, cutLine, golfers: data.golfers },
    6,
  );

  return (
    <div
      data-testid="golf-live-leaderboard-page"
      className="min-h-screen w-full max-w-full bg-surface-deep text-text-primary overflow-x-hidden"
    >
      <div className="mx-auto w-full max-w-6xl px-3 sm:px-6 py-4 sm:py-6 space-y-4 sm:space-y-5 box-border">
        {/* Breadcrumb + cross-link */}
        <nav className="flex items-center justify-between gap-2 text-xs text-text-muted min-w-0">
          <div className="flex items-center gap-1.5 min-w-0">
            <Link href="/categories/golf" className="hover:text-text-primary hover:underline shrink-0">
              Golf
            </Link>
            <span aria-hidden="true">/</span>
            <span className="truncate text-text-secondary">{tournament.name}</span>
          </div>
          <Link
            href={`/event/golf/${encodeURIComponent(slug)}`}
            className="shrink-0 whitespace-nowrap font-medium text-[#006747] hover:underline"
          >
            Full markets →
          </Link>
        </nav>

        {/* Tournament header */}
        <header className="w-full min-w-0 rounded-xl border border-surface-border bg-surface-card p-3.5 sm:p-5 space-y-3 box-border">
          <div className="flex flex-wrap items-start justify-between gap-3 min-w-0">
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                <StateBadge state={liveState} round={currentRound} />
                {tournament.is_major && (
                  <span className="rounded-full bg-[#006747]/10 border border-[#006747]/20 px-2 py-0.5 text-[11px] font-semibold text-[#006747]">
                    Major
                  </span>
                )}
                {cutLabel && liveState !== "pre_tournament" && (
                  <span
                    data-testid="golf-cut-summary"
                    className="rounded-full bg-surface-elevated border border-surface-border px-2.5 py-0.5 text-[11px] font-medium text-text-secondary"
                  >
                    {cutLabel}
                    {cutLine?.players_making_cut != null && cutLine?.players_missed_cut != null && (
                      <span className="text-text-muted">
                        {" "}
                        ({cutLine.players_making_cut} in / {cutLine.players_missed_cut} out)
                      </span>
                    )}
                  </span>
                )}
              </div>
              <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-text-primary break-words">
                {tournament.name}
              </h1>
              <p className="text-xs sm:text-sm text-text-muted break-words">
                {[tournament.venue, tournament.location, dates].filter(Boolean).join(" · ") ||
                  "Live Leaderboard & Win Odds"}
                {updatedLabel && liveState !== "pre_tournament" && (
                  <span> · Updated {updatedLabel}</span>
                )}
              </p>
            </div>

            {liveState === "settled" && tournament.champion && (
              <div
                data-testid="golf-champion-callout"
                className="rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-right shrink-0"
              >
                <div className="text-[11px] font-semibold uppercase tracking-wider text-emerald-800">
                  Champion
                </div>
                <div className="text-sm sm:text-base font-bold text-emerald-950">
                  {tournament.champion}
                </div>
              </div>
            )}
          </div>

          {liveState === "delayed" && (
            <div
              role="status"
              data-testid="golf-delay-banner"
              className="rounded-lg border border-amber-300 bg-amber-50 px-3 sm:px-3.5 py-2.5 text-xs sm:text-sm text-amber-950 flex flex-wrap items-center gap-x-2 gap-y-0.5 break-words"
            >
              <span className="font-semibold shrink-0">Play delayed</span>
              <span className="text-amber-900 min-w-0">
                {tournament.delay_reason?.trim() || "Play is temporarily suspended."}
              </span>
            </div>
          )}

          {liveState === "settled" && tournament.champion_recap && (
            <HowItWasWonPanel recap={tournament.champion_recap} />
          )}
        </header>

        {/* Pre-tournament Favorites & Sleepers board */}
        {preBoard && (
          <FavoritesAndSleepersBoard
            favorites={preBoard.favorites}
            sleepers={preBoard.sleepers}
          />
        )}

        {/* Rounds 1–2 Friday Cut Sweat / On the Bubble */}
        {cutSweat && (
          <CutSweatModule
            favoritesInDanger={cutSweat.favoritesInDanger}
            bubbleGrinders={cutSweat.bubbleGrinders}
            cutDisplay={cutLine?.cut_line_display}
          />
        )}

        {/* During play: Surprises vs. Pre-Tournament Expectations */}
        {(surprises.risers.length > 0 || surprises.fallers.length > 0) && (
          <SurprisesVsExpectationsCard risers={surprises.risers} fallers={surprises.fallers} />
        )}

        {/* What just moved strip (1h live swings, else 24h movers) */}
        {movers1h.length > 0 ? (
          <WhatJustMovedStrip movers={movers1h} />
        ) : (
          liveState !== "settled" && hasAny24hMovers && <MoversStrip movers={data.biggest_movers} />
        )}

        {/* Unified live leaderboard */}
        <section
          aria-label="Leaderboard"
          className="rounded-xl border border-surface-border bg-surface-card overflow-hidden"
        >
          <div className="flex items-center justify-between gap-2 px-3 sm:px-4 py-3 border-b border-surface-border bg-surface-elevated/40">
            <h2 className="text-sm font-semibold text-text-primary">
              {liveState === "pre_tournament"
                ? "Pre-Tournament Odds"
                : liveState === "settled"
                  ? "Final Results"
                  : "Live Leaderboard"}
            </h2>
            <span className="text-xs text-text-muted tabular-nums">
              {rows.length} {rows.length === 1 ? "golfer" : "golfers"}
            </span>
          </div>

          {rows.length === 0 ? (
            <div className="px-4 py-10 text-center text-sm text-text-muted">
              Leaderboard data is not available yet.
            </div>
          ) : (
            <div className="w-full min-w-0">
              {/* Mobile card-row layout (< md): zero horizontal overflow at 390px */}
              <div className="md:hidden divide-y divide-surface-border/60">
                {rows.map((golfer, idx) => {
                  const posText = formatPosCell(golfer, liveState);
                  const isCutRow = golfer.is_cut === true;
                  const totalText =
                    liveState === "pre_tournament"
                      ? NO_READING
                      : formatScoreCell(golfer.total_score_display, golfer.total_score);
                  const todayText =
                    liveState === "pre_tournament" || liveState === "settled"
                      ? NO_READING
                      : formatScoreCell(golfer.today_score_display, golfer.today_score);
                  const thruText = formatThruCell(golfer.thru, liveState);
                  const winText = formatWinProb(golfer);
                  const top10Text = formatFinishProb(
                    golfer.finish_probabilities?.top_10,
                    golfer.top_10_prob,
                  );
                  const makeCutText = formatFinishProb(
                    golfer.finish_probabilities?.make_cut,
                    golfer.make_cut_prob,
                  );
                  const swingValue = liveState === "settled" ? null : golfer.movement_1h;
                  const insertCutDividerBefore = shouldRenderCutDivider && idx === cutDividerIndex;

                  return (
                    <div key={`m-${golfer.name}-${idx}`}>
                      {insertCutDividerBefore && (
                        <div className="bg-amber-50/70 px-3 py-1.5 border-y border-dashed border-amber-400 text-[11px] font-semibold uppercase tracking-wider text-amber-900">
                          {cutLabel}
                        </div>
                      )}
                      <div
                        data-cut={isCutRow ? "true" : "false"}
                        className={`flex items-center gap-2 px-3 py-2.5 ${
                          isCutRow ? "opacity-65 bg-surface-elevated/15" : ""
                        }`}
                      >
                        <span className="w-7 shrink-0 font-mono text-xs text-text-secondary tabular-nums">
                          {posText}
                        </span>
                        <GolferAvatar golfer={golfer} />
                        <div className="min-w-0 flex-1">
                          <div className="font-medium text-[13px] text-text-primary truncate">
                            {golfer.name}
                          </div>
                          <div className="text-[11px] text-text-muted tabular-nums flex flex-wrap items-center gap-x-2">
                            {todayText !== NO_READING && <span>Today {todayText}</span>}
                            {top10Text !== NO_READING && <span>T10 {top10Text}</span>}
                            {makeCutText !== NO_READING && <span>Cut {makeCutText}</span>}
                            {swingValue != null && swingValue !== 0 && (
                              <span>
                                <SwingCell movement={swingValue} />
                              </span>
                            )}
                            {showVsPreCol &&
                              golfer.vs_expectation_pts != null &&
                              golfer.vs_expectation_pts !== 0 && (
                                <span
                                  className={
                                    golfer.vs_expectation_pts > 0
                                      ? "text-emerald-700 font-medium"
                                      : "text-rose-700 font-medium"
                                  }
                                >
                                  vs Pre {formatSignedPts(golfer.vs_expectation_pts)} pts
                                </span>
                              )}
                          </div>
                        </div>
                        <div className="shrink-0 text-right w-10 font-mono tabular-nums">
                          <div
                            className={`text-xs ${
                              liveState === "pre_tournament"
                                ? "text-text-muted"
                                : scoreToneClass(golfer.total_score, golfer.total_score_display)
                            }`}
                          >
                            {totalText}
                          </div>
                          <div className="text-[10px] text-text-muted">{thruText}</div>
                        </div>
                        <div className="shrink-0 text-right w-10 font-mono text-xs font-semibold text-text-primary tabular-nums">
                          {winText}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Desktop full table (>= md) */}
              <table
                data-testid="golf-live-leaderboard-table"
                className="hidden md:table w-full border-collapse text-sm"
              >
                <thead>
                  <tr className="border-b border-surface-border text-[11px] font-semibold uppercase tracking-wide text-text-muted bg-surface-elevated/25">
                    <th className="w-12 py-2.5 pl-4 pr-1 text-left">Pos</th>
                    <th className="py-2.5 px-1.5 text-left">Golfer</th>
                    <th className="w-16 py-2.5 px-1.5 text-right">Total</th>
                    <th className="w-16 py-2.5 px-1.5 text-right">Today</th>
                    <th className="w-14 py-2.5 px-1.5 text-right">Thru</th>
                    <th className="w-20 py-2.5 px-1.5 text-right">Win</th>
                    <th className="w-20 py-2.5 px-1.5 text-right">Top 10</th>
                    <th className="w-20 py-2.5 px-1.5 text-right">Make Cut</th>
                    {showVsPreCol && (
                      <th className="w-20 py-2.5 px-1.5 text-right whitespace-nowrap">vs Pre</th>
                    )}
                    <th className="w-24 py-2.5 pl-1.5 pr-4 text-right whitespace-nowrap">
                      1h swing
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-surface-border/60">
                  {rows.map((golfer, idx) => {
                    const posText = formatPosCell(golfer, liveState);
                    const isCutRow = golfer.is_cut === true;
                    const totalText =
                      liveState === "pre_tournament"
                        ? NO_READING
                        : formatScoreCell(golfer.total_score_display, golfer.total_score);
                    const todayText =
                      liveState === "pre_tournament" || liveState === "settled"
                        ? NO_READING
                        : formatScoreCell(golfer.today_score_display, golfer.today_score);
                    const thruText = formatThruCell(golfer.thru, liveState);
                    const winText = formatWinProb(golfer);
                    const top10Text = formatFinishProb(
                      golfer.finish_probabilities?.top_10,
                      golfer.top_10_prob,
                    );
                    const makeCutText = formatFinishProb(
                      golfer.finish_probabilities?.make_cut,
                      golfer.make_cut_prob,
                    );
                    const swingValue = liveState === "settled" ? null : golfer.movement_1h;

                    const insertCutDividerBefore = shouldRenderCutDivider && idx === cutDividerIndex;

                    return (
                      <FragmentRow
                        key={`${golfer.name}-${idx}`}
                        showDivider={insertCutDividerBefore}
                        cutLabel={cutLabel}
                        colSpan={showVsPreCol ? 10 : 9}
                      >
                        <tr
                          data-testid="golf-leaderboard-row"
                          data-cut={isCutRow ? "true" : "false"}
                          className={`transition-colors hover:bg-surface-elevated/40 ${
                            isCutRow ? "opacity-65 bg-surface-elevated/15" : ""
                          }`}
                        >
                          <td className="py-2.5 pl-4 pr-1 font-mono text-sm text-text-secondary tabular-nums align-middle">
                            {posText}
                          </td>
                          <td className="py-2.5 px-1.5 min-w-0 align-middle">
                            <div className="flex items-center gap-2.5 min-w-0">
                              <GolferAvatar golfer={golfer} />
                              <div className="font-medium text-text-primary truncate text-sm">
                                {golfer.name}
                              </div>
                            </div>
                          </td>
                          <td
                            className={`py-2.5 px-1.5 text-right font-mono text-sm tabular-nums align-middle ${
                              liveState === "pre_tournament"
                                ? "text-text-muted"
                                : scoreToneClass(golfer.total_score, golfer.total_score_display)
                            }`}
                          >
                            {totalText}
                          </td>
                          <td
                            className={`py-2.5 px-1.5 text-right font-mono text-sm tabular-nums align-middle ${
                              todayText === NO_READING
                                ? "text-text-muted"
                                : scoreToneClass(golfer.today_score, golfer.today_score_display)
                            }`}
                          >
                            {todayText}
                          </td>
                          <td className="py-2.5 px-1.5 text-right font-mono text-sm text-text-secondary tabular-nums align-middle">
                            {thruText}
                          </td>
                          <td className="py-2.5 px-1.5 text-right font-mono text-sm font-semibold text-text-primary tabular-nums align-middle">
                            {winText}
                          </td>
                          <td className="py-2.5 px-1.5 text-right font-mono text-sm text-text-secondary tabular-nums align-middle">
                            {top10Text}
                          </td>
                          <td className="py-2.5 px-1.5 text-right font-mono text-sm text-text-secondary tabular-nums align-middle">
                            {makeCutText}
                          </td>
                          {showVsPreCol && (
                            <td className="py-2.5 px-1.5 text-right font-mono text-xs tabular-nums align-middle whitespace-nowrap">
                              <VsPreCell pts={golfer.vs_expectation_pts} />
                            </td>
                          )}
                          <td className="py-2.5 pl-1.5 pr-4 text-right font-mono text-xs tabular-nums align-middle">
                            <SwingCell movement={swingValue} />
                          </td>
                        </tr>
                      </FragmentRow>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div className="px-3 sm:px-4 py-2 border-t border-surface-border bg-surface-elevated/20 text-[11px] text-text-muted flex flex-wrap items-center justify-between gap-2">
            <span>Probabilities reflect live market &amp; model consensus. Missing fields show —.</span>
            <span>Source: DataGolf &amp; tracked markets</span>
          </div>
        </section>

        {/* Ranked Top Tournament Props */}
        <TopTournamentPropsSection props={topProps} liveState={liveState} />

        {/* Live multi-golfer win-probability race chart */}
        {showChart && winnerMarketIds.length > 0 && (
          <section className="min-w-0" aria-label="Win probability race">
            <EvolutionViewWithFallback
              marketIds={winnerMarketIds}
              marketNames={winnerMarketNames}
              marketName={`${tournament.name} — Win Probability Race`}
              defaultTopN={8}
              hours={liveState === "in_play" || liveState === "delayed" ? 48 : 168}
            />
          </section>
        )}
      </div>
    </div>
  );
}

function FragmentRow({
  showDivider,
  cutLabel,
  colSpan = 9,
  children,
}: {
  showDivider: boolean;
  cutLabel: string | null;
  colSpan?: number;
  children: React.ReactNode;
}) {
  if (!showDivider) return <>{children}</>;
  return (
    <>
      <tr data-testid="golf-cut-line-divider" className="bg-amber-50/70">
        <td
          colSpan={colSpan}
          className="px-3 sm:px-4 py-1.5 border-y border-dashed border-amber-400 text-[11px] font-semibold uppercase tracking-wider text-amber-900"
        >
          {cutLabel}
        </td>
      </tr>
      {children}
    </>
  );
}

export default function GolfLiveLeaderboardClient({ slug }: { slug: string }) {
  const [data, setData] = useState<GolfTournamentDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [retryKey, setRetryKey] = useState(0);

  const loadTournament = useCallback(async (isInitial: boolean) => {
    if (isInitial) setLoading(true);
    try {
      const payload = await fetchGolfTournament(slug);
      setData(payload);
      setError(null);
    } catch (err) {
      if (isInitial) {
        setError(err instanceof Error ? err.message : "Failed to load tournament leaderboard.");
      }
    } finally {
      if (isInitial) setLoading(false);
    }
  }, [slug]);

  useEffect(() => {
    let active = true;
    loadTournament(true);
    return () => {
      active = false;
      void active;
    };
  }, [loadTournament, retryKey]);

  useEffect(() => {
    if (!data) return;
    const state = resolveState(data);
    if (state !== "in_play" && state !== "delayed") return;
    const timer = window.setInterval(() => {
      void loadTournament(false);
    }, LIVE_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [data, loadTournament]);

  if (loading && !data) {
    return (
      <div className="min-h-screen bg-surface-deep px-4 py-6">
        <div className="mx-auto max-w-6xl space-y-4 animate-pulse">
          <div className="h-28 rounded-xl bg-surface-card border border-surface-border" />
          <div className="h-96 rounded-xl bg-surface-card border border-surface-border" />
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="min-h-screen bg-surface-deep px-4 py-10">
        <div className="mx-auto max-w-2xl">
          <FailedReadNotice
            heading="Leaderboard unavailable"
            message={error || "Couldn't load this tournament."}
            onRetry={() => setRetryKey((n) => n + 1)}
          />
          <div className="mt-4 text-center">
            <Link href="/categories/golf" className="text-sm font-medium text-[#006747] hover:underline">
              ← Back to Golf
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return <GolfLiveLeaderboardView data={data} slug={slug} />;
}
