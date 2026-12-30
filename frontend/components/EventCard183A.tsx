"use client";

import React from "react";
import Link from "next/link";
import type { Event, EventHistoryResponse, FeedEventData, FeedItem } from "@/lib/types";
import type { TeamGameBrief } from "@/lib/api";
import { getSportLabel } from "@/lib/sportCategories";
import { espnTeamLogoByName } from "@/lib/images";
import { isStoredOpeningChance, shouldWithholdProbability } from "@/lib/probabilityEvidence";
import { ATLAS_STATE_COPY } from "@/components/atlas/atlasStateCopy";
import { isHeldFieldCoverageNotice } from "@/lib/discover/priceRefresh";
import { awayIsTheComplement, sportPricesADraw } from "@/lib/drawPricedWinner";
import { extractThreeWaySample, SOCCER_DRAW_LINE_HEX } from "@/lib/chartScaleRule201";
import { ABOVE_NINETY_NINE_PERCENT, BELOW_ONE_PERCENT } from "@/lib/probabilityDisplay";
import { probabilityBarPair } from "@/lib/probabilityBarPair";
import { HEADLINE_STYLE_199, type HeadlineRowRole199 } from "@/lib/headlineModel199";
import {
  darkenTeamColorForCardText,
  lookupTeamColors,
  resolveMatchupTeamColors,
  SLATE_TEAM_FALLBACK,
  teamTextColor,
} from "@/lib/teamColors";
import { prematchReading } from "@/lib/prematchReading";
import { servedDuelPercents } from "@/lib/servedDuelPercents";
import { renderedThreeWayPercents } from "@/lib/renderedPercent";
import {
  admittedLiveProjection,
  cardProjectedFinal,
  hasSportsbookPricingForMissingProj,
  isPreGameProjectedFinalConflict,
  liveCardProjectedFinal,
  projectedFinalFormat,
  projectedPairConflictsWithChance,
  showsMissingPreGameProjDash,
  sportsbookProjectedPair,
  type ProjectedChancePair,
  type SportsbookProjectionFields,
} from "@/lib/projectedFinalPair";
import type { WinProbabilitySources } from "@/lib/probabilityEvidence";
import {
  PREGAME_BASIS_CONSENSUS_SPREAD_TOTAL,
  PREGAME_KIND_LAST_BEFORE_SCHEDULED_START,
  type PregameProjection,
} from "@/lib/finalForecastComparison";
import {
  authoritySourceStoppageLabel,
  authorityStoppageLabel,
  formatFinishedGameLabel,
  formatLiveClockLabel,
  formatTbdStartLabel,
} from "@/lib/gameTimeLabel";
import {
  isFinishedStatus,
  isSilentGameWithinLiveWindow,
  isSuspendedStatus,
  suspendedSummary,
  venueSettledSummary,
} from "@/lib/eventState";
import { shippableCrestBadge, teamShortNames } from "@/lib/teamShortName";
import { cleanDiscoverGameReason } from "@/lib/gameCard183AFlag";
import { withReaderZone } from "@/lib/readerClock";
import { PinIcon, pinTitle } from "@/components/PinButton";
import { FirstTapActionNote, useFirstTapNote } from "@/components/FirstTapActionNote";

export interface ChartPoint183A {
  /** Normalized horizontal position in [0, 1] from pregame (0) to current/final (1). */
  t: number;
  /** Home win probability in [0, 1]. */
  p: number;
  /** Ruling 211-A: optional Draw probability in [0, 1] for 3-way soccer. */
  draw?: number;
  /** Ruling 211-A: optional Away win probability in [0, 1] for 3-way soccer. */
  away?: number;
}

export interface TennisSetScore183A {
  away: number;
  home: number;
  tiebreak_away?: number | null;
  tiebreak_home?: number | null;
  current?: boolean;
}

export interface UnifiedGameCardData {
  id: number;
  sport: string | null;
  sport_name?: string | null;
  home_team: string;
  away_team: string;
  commence_time: string;
  start_is_tbd?: boolean | null;
  completed_at?: string | null;
  status: string;
  home_score: number | null;
  away_score: number | null;
  score_source_unavailable?: boolean;
  home_color: string;
  away_color: string;
  away_secondary_color?: string | null;
  home_logo?: string | null;
  away_logo?: string | null;
  home_abbrev?: string | null;
  away_abbrev?: string | null;
  home_prob: number | null;
  away_prob: number | null;
  draw_prob?: number | null;
  served_home_pct?: number | null;
  served_away_pct?: number | null;
  served_draw_pct?: number | null;
  pregame_home_pct: number | null;
  pregame_away_pct: number | null;
  pregame_draw_pct?: number | null;
  pregame_projected_home?: string | null;
  pregame_projected_away?: string | null;
  projected_home: number | string | null;
  projected_away: number | string | null;
  projected_suppressed_by_conflict?: boolean;
  has_sportsbook_pricing?: boolean;
  win_probability_sources?: WinProbabilitySources;
  live_clock_label: string | null;
  stoppage_label?: string | null;
  source_stoppage_label?: string | null;
  started_without_result?: boolean | null;
  venue_settled?: boolean | null;
  venue_settled_result?: string | null;
  venue_closed_no_winner?: boolean | null;
  reason_line?: string | null;
  chart_points?: ChartPoint183A[];
  tennis_sets?: TennisSetScore183A[];
  tennis_game_points?: { away: string; home: string } | null;
  serving?: "away" | "home" | null;
}

export interface EventCard183AProps {
  card: UnifiedGameCardData;
  surface: "standard" | "discover";
  isPinned?: boolean;
  pinDisabled?: boolean;
  onPinToggle?: () => void;
  onCardClick?: () => void;
  hideSportLabel?: boolean;
}

/**
 * Extracts normalized `[0, 1]` chart points for a Discover game card from
 * `EventHistoryResponse`, requiring `>= 3` distinct chronological readings so a
 * card with two or fewer readings draws NO chart (Decision 207 Fix 5).
 */
export function extractDiscoverChartPointsFromHistory(
  res: EventHistoryResponse | null | undefined,
  sportKey?: string | null,
): ChartPoint183A[] | undefined {
  if (!res || typeof res !== "object") return undefined;

  type ParsedPt = { ms: number; p: number; draw?: number; away?: number };

  const parseSeries = (
    raw:
      | Array<{
          timestamp?: string | null;
          prob?: number | null;
          draw?: number | null;
          away?: number | null;
        }>
      | null
      | undefined,
  ): ParsedPt[] => {
    if (!Array.isArray(raw) || raw.length < 3) return [];
    const parsed: ParsedPt[] = [];
    for (const item of raw) {
      if (!item || typeof item.timestamp !== "string") continue;
      const ms = Date.parse(item.timestamp);
      const p = item.prob;
      if (!Number.isFinite(ms) || typeof p !== "number" || !Number.isFinite(p)) continue;
      const pt: ParsedPt = { ms, p: Math.min(1, Math.max(0, p)) };
      if (typeof item.draw === "number" && Number.isFinite(item.draw)) {
        pt.draw = Math.min(1, Math.max(0, item.draw));
      }
      if (typeof item.away === "number" && Number.isFinite(item.away)) {
        pt.away = Math.min(1, Math.max(0, item.away));
      }
      parsed.push(pt);
    }
    if (parsed.length < 3) return [];
    parsed.sort((a, b) => a.ms - b.ms);
    const deduped: ParsedPt[] = [];
    for (const pt of parsed) {
      if (deduped.length > 0 && deduped[deduped.length - 1].ms === pt.ms) {
        deduped[deduped.length - 1] = pt;
      } else {
        deduped.push(pt);
      }
    }
    return deduped.length >= 3 ? deduped : [];
  };

  let chosen: ParsedPt[] = [];

  const aggRaw = (
    res as EventHistoryResponse & {
      aggregate_line?: Array<{ timestamp: string; home_probability: number }> | null;
    }
  ).aggregate_line;

  // Always anchor Home (`p`) on the authoritative blend (`aggregate_line` -> `history` ->
  // `win_prob_history`) so a Discover card never diverges from the blended headline or
  // from `/events/[id]` ("the blend is the product").
  chosen = parseSeries(
    Array.isArray(aggRaw)
      ? aggRaw.map((pt) => ({ timestamp: pt.timestamp, prob: pt.home_probability }))
      : null,
  );

  if (chosen.length < 3 && Array.isArray(res.history)) {
    chosen = parseSeries(
      res.history.map((pt) => ({ timestamp: pt.timestamp, prob: pt.home_probability })),
    );
  }

  if (chosen.length < 3 && res.win_prob_history && typeof res.win_prob_history === "object") {
    let best: ParsedPt[] = [];
    for (const arr of Object.values(res.win_prob_history)) {
      if (!Array.isArray(arr)) continue;
      const cand = parseSeries(
        arr.map((pt) => ({
          timestamp: pt.timestamp,
          prob:
            pt.home_probability ??
            (pt as { home_win_prob?: number | null }).home_win_prob ??
            null,
        })),
      );
      if (cand.length > best.length) best = cand;
    }
    chosen = best;
  }

  // Ruling 211-A: on draw-priced soccer, attach Draw and Away to the blended Home series
  // ONLY when genuine 3-way readings exist and agree coherently with the blended Home
  // (`|srcHome - pt.p| <= 0.12`), partitioning `1 - pt.p` between Draw and Away so Home
  // stays 100% equal to the blend and `home + draw + away === 1`. Otherwise fall back to
  // the single blended Home line.
  if (sportPricesADraw(sportKey) && chosen.length >= 3) {
    type WeightedThreeWaySeries = {
      weight: number;
      pts: Array<{ ms: number; home: number; draw: number; away: number }>;
    };
    const threeWaySeries: WeightedThreeWaySeries[] = [];

    if (Array.isArray(res.history)) {
      const sbPts: Array<{ ms: number; home: number; draw: number; away: number }> = [];
      for (const raw of res.history) {
        if (!raw || typeof raw.timestamp !== "string") continue;
        const ms = Date.parse(raw.timestamp);
        const s = extractThreeWaySample(raw, sportKey);
        if (Number.isFinite(ms) && s) {
          sbPts.push({ ms, home: s.home, draw: s.draw, away: s.away });
        }
      }
      sbPts.sort((a, b) => a.ms - b.ms);
      if (sbPts.length > 0) threeWaySeries.push({ weight: 3.0, pts: sbPts });
    }

    if (res.win_prob_history && typeof res.win_prob_history === "object") {
      for (const [srcKey, arr] of Object.entries(res.win_prob_history)) {
        if (!Array.isArray(arr)) continue;
        const srcPts: Array<{ ms: number; home: number; draw: number; away: number }> = [];
        for (const raw of arr) {
          if (!raw || typeof raw.timestamp !== "string") continue;
          const ms = Date.parse(raw.timestamp);
          const s = extractThreeWaySample(raw, sportKey);
          if (Number.isFinite(ms) && s) {
            srcPts.push({ ms, home: s.home, draw: s.draw, away: s.away });
          }
        }
        srcPts.sort((a, b) => a.ms - b.ms);
        if (srcPts.length > 0) {
          const w = srcKey === "espn" ? 1.5 : srcKey === "stat_model" ? 1.0 : 0.8;
          threeWaySeries.push({ weight: w, pts: srcPts });
        }
      }
    }

    if (threeWaySeries.length > 0) {
      const MAX_GAP_MS = 30 * 60_000;
      const MAX_HOME_DRIFT = 0.12;
      const findNearest = (
        pts: Array<{ ms: number; home: number; draw: number; away: number }>,
        targetMs: number,
      ) => {
        let bestPt: { ms: number; home: number; draw: number; away: number } | null = null;
        let bestDiff = Infinity;
        for (const p of pts) {
          const diff = Math.abs(p.ms - targetMs);
          if (diff < bestDiff) {
            bestDiff = diff;
            bestPt = p;
          }
        }
        return bestPt && bestDiff <= MAX_GAP_MS ? bestPt : null;
      };

      const enriched: Array<{ draw: number; away: number }> = [];
      let coherentAll = true;
      for (const pt of chosen) {
        let wSum = 0;
        let hSum = 0;
        let dSum = 0;
        let aSum = 0;
        for (const series of threeWaySeries) {
          const near = findNearest(series.pts, pt.ms);
          if (!near) continue;
          wSum += series.weight;
          hSum += series.weight * near.home;
          dSum += series.weight * near.draw;
          aSum += series.weight * near.away;
        }
        if (wSum <= 0) {
          coherentAll = false;
          break;
        }
        const meanHome = hSum / wSum;
        const meanDraw = dSum / wSum;
        const meanAway = aSum / wSum;
        const daSum = meanDraw + meanAway;
        if (Math.abs(meanHome - pt.p) > MAX_HOME_DRIFT || daSum <= 0) {
          coherentAll = false;
          break;
        }
        const rem = Math.max(0, 1 - pt.p);
        const draw = (meanDraw / daSum) * rem;
        const away = Math.max(0, rem - draw);
        enriched.push({ draw, away });
      }

      if (coherentAll && enriched.length === chosen.length) {
        chosen = chosen.map((pt, i) => ({
          ...pt,
          draw: enriched[i].draw,
          away: enriched[i].away,
        }));
      }
    }
  }

  if (chosen.length < 3) return undefined;
  const minMs = chosen[0].ms;
  const maxMs = chosen[chosen.length - 1].ms;
  if (maxMs <= minMs) return undefined;

  // Downsample long histories while preserving endpoints and global extrema
  const MAX_POINTS = 64;
  let sampled = chosen;
  if (chosen.length > MAX_POINTS) {
    let minIdx = 0;
    let maxIdx = 0;
    for (let i = 1; i < chosen.length; i++) {
      if (chosen[i].p < chosen[minIdx].p) minIdx = i;
      if (chosen[i].p > chosen[maxIdx].p) maxIdx = i;
    }
    const keep = new Set<number>([0, minIdx, maxIdx, chosen.length - 1]);
    for (let k = 1; k < MAX_POINTS - 1; k++) {
      keep.add(Math.round((k / (MAX_POINTS - 1)) * (chosen.length - 1)));
    }
    sampled = Array.from(keep)
      .sort((a, b) => a - b)
      .map((idx) => chosen[idx]);
  }

  const span = maxMs - minMs;
  return sampled.map((pt) => ({
    t: (pt.ms - minMs) / span,
    p: pt.p,
    ...(pt.draw !== undefined ? { draw: pt.draw } : {}),
    ...(pt.away !== undefined ? { away: pt.away } : {}),
  }));
}

function isTennisSport(sport: string | null | undefined): boolean {
  return typeof sport === "string" && sport.toLowerCase().startsWith("tennis_");
}

function parseInstantMs(value: unknown): number | null {
  if (typeof value !== "string" || value === "") return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

/**
 * Formats a projected score on a game card:
 * - Football (`americanfootball_*`) and basketball (`basketball_*`): whole numbers (`24`, `28`).
 * - Soccer (`soccer_*`), baseball (`baseball_*`), and hockey (`icehockey_*`): one decimal (`1.6`, `0.9`).
 */
export function formatGameCardProjection(
  value: number | string | null | undefined,
  sportKey: string | null | undefined,
): string {
  if (value == null || value === "") return "";
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return String(value);
  const key = (sportKey ?? "").toLowerCase();
  if (
    key.startsWith("soccer_") ||
    key.startsWith("baseball_") ||
    key.startsWith("icehockey_")
  ) {
    return num.toFixed(1);
  }
  return String(Math.round(num));
}

function escapeRegExp(literal: string): string {
  return literal.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Before a game, keeps the stakes/move sentence on Discover (`direction 199`)
 * and names each team the same way the card row does (`"Lions"`, not `"Detroit"`).
 */
export function alignPregameReasonTeamNames(
  reason: string,
  homeTeam: string,
  homeShort: string,
  awayTeam: string,
  awayShort: string,
): string {
  let out = reason;
  const pairs: Array<[string, string]> = [
    [homeTeam, homeShort],
    [awayTeam, awayShort],
  ];
  for (const [full, short] of pairs) {
    if (!full || !short) continue;
    if (full !== short) {
      out = out.replace(new RegExp(`\\b${escapeRegExp(full)}\\b`, "g"), short);
      const suffix = ` ${short}`;
      if (full.endsWith(suffix)) {
        const cityPrefix = full.slice(0, full.length - suffix.length).trim();
        if (cityPrefix.length >= 3 && cityPrefix !== short) {
          out = out.replace(
            new RegExp(`\\b${escapeRegExp(cityPrefix)}\\b(?!\\s+${escapeRegExp(short)})`, "g"),
            short,
          );
        }
      }
    }
    if (short.endsWith("s") && !short.endsWith("ss")) {
      out = out
        .replace(new RegExp(`\\b${escapeRegExp(short)}\\s+is\\b`, "g"), `${short} are`)
        .replace(new RegExp(`\\b${escapeRegExp(short)}\\s+has\\b`, "g"), `${short} have`)
        .replace(new RegExp(`\\b${escapeRegExp(short)}\\s+was\\b`, "g"), `${short} were`)
        .replace(new RegExp(`\\b${escapeRegExp(short)}\\s+enters\\b`, "g"), `${short} enter`)
        .replace(new RegExp(`\\b${escapeRegExp(short)}\\s+leads\\b`, "g"), `${short} lead`)
        .replace(new RegExp(`\\b${escapeRegExp(short)}\\s+trails\\b`, "g"), `${short} trail`);
    }
  }
  return out;
}

/**
 * Extracts a validated pregame projected final pair (`{ home, away }`) from
 * `PregameProjection` for Ruling 200-B's single quiet grey line during a live
 * game (`"Pregame  Lions 58% · projected 27–24"`).
 */
export function extractPregameProjectedPair(
  projection: PregameProjection | null | undefined,
  sportKey: string | null | undefined,
  chance?: ProjectedChancePair | null,
): { home: string; away: string } | null {
  if (!projection || typeof projection !== "object" || isTennisSport(sportKey)) return null;
  if (projection.kind !== PREGAME_KIND_LAST_BEFORE_SCHEDULED_START) return null;
  if (projection.boundary !== "scheduled_start") return null;
  if (projection.source !== "sportsbooks") return null;
  if (projection.basis !== PREGAME_BASIS_CONSENSUS_SPREAD_TOTAL) return null;
  const format = projectedFinalFormat(sportKey);
  if (!format || projection.unit !== format.unit) return null;
  if (!Number.isInteger(projection.bookmaker_count) || projection.bookmaker_count < 1) return null;
  const earliest = parseInstantMs(projection.earliest_captured_at);
  const latest = parseInstantMs(projection.latest_captured_at);
  const boundary = parseInstantMs(projection.boundary_at);
  if (earliest == null || latest == null || boundary == null) return null;
  if (earliest > latest || latest >= boundary) return null;
  if (
    typeof projection.projected_home_score !== "number" ||
    !Number.isFinite(projection.projected_home_score) ||
    projection.projected_home_score < 0 ||
    typeof projection.projected_away_score !== "number" ||
    !Number.isFinite(projection.projected_away_score) ||
    projection.projected_away_score < 0
  ) {
    return null;
  }
  if (format.unit === "goals") {
    if (projection.projected_home_score <= 0 && projection.projected_away_score <= 0) {
      return null;
    }
    const printedGoals = {
      home: Math.round(projection.projected_home_score * 10) / 10,
      away: Math.round(projection.projected_away_score * 10) / 10,
    };
    if (projectedPairConflictsWithChance(printedGoals, chance, sportKey)) return null;
    return {
      home: formatGameCardProjection(projection.projected_home_score, sportKey),
      away: formatGameCardProjection(projection.projected_away_score, sportKey),
    };
  }
  const pair = cardProjectedFinal(projection, sportKey, chance);
  return pair
    ? {
        home: formatGameCardProjection(pair.home, sportKey),
        away: formatGameCardProjection(pair.away, sportKey),
      }
    : null;
}

export interface LivePregameSummary199 {
  body: string;
  fullText: string;
  namedText: string | null;
  namedSide: HeadlineRowRole199 | null;
  firstProjText: string | null;
  firstProjSide: "home" | "away" | null;
  secondProjText: string | null;
  secondProjSide: "home" | "away" | null;
}

/**
 * Resolves readable per-team text ink for Ruling 214-A1's grey pregame line:
 * when Ruling 197 assigned the slate fallback (`#64748B`), upgrades text to
 * `#475569` (`slateTeamTextInk`) so it stands clearly apart from the quiet
 * neutral label ink (`#8B98A9`) on grey-fallback pairs (e.g. Gonzaga @ Duke).
 */
export function resolveLiveSummarySideInk(hex: string | null | undefined): string {
  const norm = (hex ?? "").trim().toLowerCase();
  if (
    !norm ||
    norm === SLATE_TEAM_FALLBACK.toLowerCase() ||
    norm === HEADLINE_STYLE_199.slateTeamTextInk.toLowerCase()
  ) {
    return HEADLINE_STYLE_199.slateTeamTextInk;
  }
  return teamTextColor(hex) ?? darkenTeamColorForCardText(hex, 4.5);
}

/**
 * Rulings 199, 200-B, 213-A & 214-A1 single quiet grey line under the live
 * probability bar on BOTH the game page and live game cards:
 * `"Pregame  Lions 58% · projected 27–24"` (favourite's pregame chance in its
 * team colour, then pregame projected score with the named team's number first
 * in its colour and the opponent's second in the opponent's colour).
 *
 * - One line, never wraps, nothing else is ever added to it.
 * - If one pregame value is missing, that half is left out; if both are missing,
 *   returns `null` so the line is omitted completely.
 */
export function formatLivePregameSummary(
  card: Pick<
    UnifiedGameCardData,
    | "sport"
    | "pregame_home_pct"
    | "pregame_away_pct"
    | "pregame_projected_home"
    | "pregame_projected_away"
  >,
  awayShort: string,
  homeShort: string,
): LivePregameSummary199 | null {
  const preHome =
    card.pregame_home_pct != null && Number.isFinite(card.pregame_home_pct)
      ? Math.round(card.pregame_home_pct)
      : null;
  const preAway =
    card.pregame_away_pct != null && Number.isFinite(card.pregame_away_pct)
      ? Math.round(card.pregame_away_pct)
      : null;

  const hasPreProj =
    !isTennisSport(card.sport) &&
    card.pregame_projected_home != null &&
    card.pregame_projected_home !== "" &&
    card.pregame_projected_away != null &&
    card.pregame_projected_away !== "";
  const preProjHomeStr = hasPreProj
    ? formatGameCardProjection(card.pregame_projected_home, card.sport)
    : null;
  const preProjAwayStr = hasPreProj
    ? formatGameCardProjection(card.pregame_projected_away, card.sport)
    : null;
  const preProjHomeNum = preProjHomeStr != null ? Number(preProjHomeStr) : NaN;
  const preProjAwayNum = preProjAwayStr != null ? Number(preProjAwayStr) : NaN;

  let favSide: "home" | "away" | null = null;
  let chanceHalf: string | null = null;

  if (preHome != null && preAway != null) {
    if (preHome > preAway) {
      favSide = "home";
      chanceHalf = `${homeShort} ${preHome}%`;
    } else if (preAway > preHome) {
      favSide = "away";
      chanceHalf = `${awayShort} ${preAway}%`;
    } else {
      favSide =
        Number.isFinite(preProjAwayNum) &&
        Number.isFinite(preProjHomeNum) &&
        preProjAwayNum > preProjHomeNum
          ? "away"
          : "home";
      chanceHalf = `${favSide === "away" ? awayShort : homeShort} ${preHome}%`;
    }
  } else if (preHome != null) {
    favSide = "home";
    chanceHalf = `${homeShort} ${preHome}%`;
  } else if (preAway != null) {
    favSide = "away";
    chanceHalf = `${awayShort} ${preAway}%`;
  }

  let projHalf: string | null = null;
  let firstProjText: string | null = null;
  let firstProjSide: "home" | "away" | null = null;
  let secondProjText: string | null = null;
  let secondProjSide: "home" | "away" | null = null;

  if (preProjHomeStr != null && preProjAwayStr != null) {
    const awayFirst =
      favSide === "away" ||
      (favSide === null &&
        Number.isFinite(preProjAwayNum) &&
        Number.isFinite(preProjHomeNum) &&
        preProjAwayNum > preProjHomeNum);
    if (awayFirst) {
      firstProjText = preProjAwayStr;
      firstProjSide = "away";
      secondProjText = preProjHomeStr;
      secondProjSide = "home";
      projHalf = `projected ${preProjAwayStr}–${preProjHomeStr}`;
    } else {
      firstProjText = preProjHomeStr;
      firstProjSide = "home";
      secondProjText = preProjAwayStr;
      secondProjSide = "away";
      projHalf = `projected ${preProjHomeStr}–${preProjAwayStr}`;
    }
  }

  if (chanceHalf == null && projHalf == null) return null;
  const body =
    chanceHalf != null && projHalf != null
      ? `${chanceHalf} · ${projHalf}`
      : (chanceHalf ?? projHalf!);
  return {
    body,
    fullText: `Pregame  ${body}`,
    namedText: chanceHalf,
    namedSide: favSide,
    firstProjText,
    firstProjSide,
    secondProjText,
    secondProjSide,
  };
}

/**
 * Ruling 201 vertical chart scale:
 * - Two teams / two players with no draw (`fitScale === true`): fits the game's
 *   movement rather than forcing `0%` to `100%`.
 * - Soccer / anything with a draw (`fitScale === false`): `0%` to `100%`.
 */
export function resolveDiscoverChartDomain(
  points: ChartPoint183A[],
  fitScale: boolean,
): { min: number; max: number; ticks: number[] } {
  if (!fitScale || points.length === 0) {
    return { min: 0, max: 1, ticks: [1, 0.75, 0.5, 0.25, 0] };
  }
  let rawMin = 1;
  let rawMax = 0;
  for (const pt of points) {
    const p = Math.min(1, Math.max(0, pt.p));
    if (p < rawMin) rawMin = p;
    if (p > rawMax) rawMax = p;
  }
  // Pad by 8 points, snap to clean 10% boundaries, and always bracket 50% so
  // both live and finished 2-way charts carry the exact three labels: top, 50%, bottom.
  let low = Math.min(0.4, Math.max(0, Math.floor((rawMin - 0.08 + 1e-9) * 10) / 10));
  let high = Math.max(0.6, Math.min(1, Math.ceil((rawMax + 0.08 - 1e-9) * 10) / 10));
  if (high - low < 0.4) {
    const mid = (low + high) / 2;
    low = Math.min(0.4, Math.max(0, Math.round((mid - 0.2) * 10) / 10));
    high = Math.max(0.6, Math.min(1, low + 0.4));
    low = Math.min(0.4, Math.max(0, high - 0.4));
  }
  return { min: low, max: high, ticks: [high, 0.5, low] };
}

/**
 * Formats a single live probability to tenths (`"64.2%"`), matching iOS
 * `CompactGameCard12616.formatSingleLiveTenths`: never prints `0%`/`0.0%` or
 * `100%`/`100.0%` while live (delegates boundary clamps to `probabilityDisplay`).
 */
export function formatSingleLiveTenths(value: number | null | undefined): string | null {
  if (value == null || !Number.isFinite(value)) return null;
  const pct = value * 100;
  if (pct < 1) return BELOW_ONE_PERCENT;
  if (pct > 99) return ABOVE_NINETY_NINE_PERCENT;
  const tenths = Math.min(990, Math.max(10, Math.round((value * 10000) / 10)));
  return `${(tenths / 10).toFixed(1)}%`;
}

/**
 * Shared fitting font size for both competitor rows on a game card so longer
 * college school names ("Michigan State", "Mississippi State") shrink together
 * to fit at 390 px before ever hitting truncation.
 */
export function sharedGameCardTeamFontClass(
  awayLabel: string,
  homeLabel: string,
  hasThreeColumns: boolean,
): string {
  const maxLen = Math.max(awayLabel.length, homeLabel.length);
  if (hasThreeColumns) {
    if (maxLen <= 11) return "text-[15px]";
    if (maxLen <= 14) return "text-[13.5px]";
    if (maxLen <= 18) return "text-[12.5px]";
    return "text-[11.5px]";
  }
  if (maxLen <= 14) return "text-[15px]";
  if (maxLen <= 18) return "text-[13.5px]";
  return "text-[12.5px]";
}

/**
 * Formats a two-sided live duel to tenths (`[away, home]`), matching iOS
 * `CompactGameCard12616.liveTenthsStrings` so complement pairs in `[1%, 99%]`
 * sum to `100.0%` (`1000` tenths).
 */
export function formatLiveTenthsPair(
  away: number | null | undefined,
  home: number | null | undefined,
  awayWithheld: boolean,
): { away: string | null; home: string | null } {
  if (awayWithheld) {
    return { away: null, home: formatSingleLiveTenths(home) };
  }
  if (away == null || home == null || !Number.isFinite(away) || !Number.isFinite(home)) {
    return {
      away: formatSingleLiveTenths(away),
      home: formatSingleLiveTenths(home),
    };
  }
  const awayPct = away * 100;
  const homePct = home * 100;
  if (awayPct < 1 || awayPct > 99 || homePct < 1 || homePct > 99) {
    return {
      away: formatSingleLiveTenths(away),
      home: formatSingleLiveTenths(home),
    };
  }
  const total = away + home;
  if (Math.abs(total - 1) > 0.03) {
    return {
      away: formatSingleLiveTenths(away),
      home: formatSingleLiveTenths(home),
    };
  }
  if (away >= home) {
    const favTenths = Math.min(990, Math.max(10, Math.round(((away / total) * 10000) / 10)));
    const dogTenths = 1000 - favTenths;
    return {
      away: `${(favTenths / 10).toFixed(1)}%`,
      home: `${(dogTenths / 10).toFixed(1)}%`,
    };
  }
  const favTenths = Math.min(990, Math.max(10, Math.round(((home / total) * 10000) / 10)));
  const dogTenths = 1000 - favTenths;
  return {
    away: `${(dogTenths / 10).toFixed(1)}%`,
    home: `${(favTenths / 10).toFixed(1)}%`,
  };
}

function FeedPulseIcon({ active }: { active: boolean }) {
  return (
    <svg
      viewBox="0 0 22 12"
      className={active ? "h-3 w-5 text-accent-danger" : "h-3 w-5 text-text-muted"}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      data-testid="ekg-feed-pulse"
    >
      <path d="M1 6h4.2l2.1-4 3.1 8 2.4-5.5 1.7 1.5H21" />
    </svg>
  );
}

/**
 * Formats a whole-percent chance without rounding an interior probability onto
 * 0% ("impossible") or 100% ("certain"). When `rawProb` is omitted (e.g. a
 * pregame percent whose producer already rejected <= 0 and >= 1), 0 and 100
 * clamp to `<1%` and `>99%`.
 */
export function formatBoundedWholePct(
  pct: number | null | undefined,
  rawProb?: number | null,
): string {
  if (pct == null || !Number.isFinite(pct)) return "—";
  if (pct <= 0 && (rawProb === undefined || (rawProb != null && rawProb > 0))) {
    return BELOW_ONE_PERCENT;
  }
  if (pct >= 100 && (rawProb === undefined || (rawProb != null && rawProb < 1))) {
    return ABOVE_NINETY_NINE_PERCENT;
  }
  return `${pct}%`;
}

/**
 * Upcoming game start label:
 * - Same local calendar day: `"Today 5:15 PM"`
 * - Next six local calendar days (`1..6`): `"Sun 10:00 AM"`
 * - Beyond six days (or past scheduled start): `"Sun Dec 6, 10:00 AM"`
 */
export function formatPregameKickoff(
  commenceTime: string,
  startIsTbd?: boolean | null,
  nowMs: number = Date.now(),
): string {
  if (startIsTbd === true) {
    return formatTbdStartLabel(commenceTime, nowMs);
  }
  const dt = new Date(commenceTime);
  if (Number.isNaN(dt.getTime())) return "";
  const nowDate = new Date(nowMs);
  const startDay = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate()).getTime();
  const todayDay = new Date(
    nowDate.getFullYear(),
    nowDate.getMonth(),
    nowDate.getDate(),
  ).getTime();
  const dayDiff = Math.round((startDay - todayDay) / 86_400_000);
  const timeStr = withReaderZone(dt.toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
  }), dt);
  if (dayDiff === 0) {
    return `Today ${timeStr}`;
  }
  const weekday = dt.toLocaleDateString("en-US", { weekday: "short" });
  if (dayDiff >= 1 && dayDiff <= 6) {
    return `${weekday} ${timeStr}`;
  }
  const monthDay = dt.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    ...(Math.abs(dayDiff) > 300 ? { year: "numeric" } : {}),
  });
  return `${weekday} ${monthDay}, ${timeStr}`;
}

function stringOrNull(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function resolveLiveClock(
  source: unknown,
  sport: string | null | undefined,
): string | null {
  if (!source || typeof source !== "object") return null;
  const rec = source as {
    score_source_unavailable?: unknown;
    espn?: { period?: unknown; game_clock?: unknown } | null;
    espn_data?: { period?: unknown; game_clock?: unknown } | null;
    live_clock?: unknown;
  };
  if (rec.score_source_unavailable === true) return null;
  const fromEspn = formatLiveClockLabel(
    stringOrNull(rec.espn?.period),
    stringOrNull(rec.espn?.game_clock),
    " ",
    sport,
  );
  if (fromEspn) return fromEspn;
  const fromEspnData = formatLiveClockLabel(
    stringOrNull(rec.espn_data?.period),
    stringOrNull(rec.espn_data?.game_clock),
    " ",
    sport,
  );
  if (fromEspnData) return fromEspnData;
  if (typeof rec.live_clock === "string" && rec.live_clock.trim() !== "") {
    const fromLiveClock = formatLiveClockLabel(rec.live_clock, null, " ", sport);
    if (fromLiveClock) return fromLiveClock;
  }
  return null;
}

function CrestBadge({
  teamName,
  sport,
  abbreviation,
  logoUrl,
  color,
}: {
  teamName: string;
  sport?: string | null;
  abbreviation?: string | null;
  logoUrl?: string | null;
  color: string;
}) {
  if (logoUrl) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={logoUrl}
        alt=""
        className="h-6 w-6 shrink-0 rounded-full object-contain bg-surface-elevated p-0.5"
      />
    );
  }
  const initials = shippableCrestBadge(teamName, sport, abbreviation);
  return (
    <span
      className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full font-bold leading-none text-white ${
        initials.length >= 4
          ? "text-[7px] tracking-tighter"
          : initials.length === 3
            ? "text-[9px] tracking-tight"
            : "text-[10px]"
      }`}
      style={{ backgroundColor: color }}
      aria-hidden="true"
    >
      {initials}
    </span>
  );
}

/**
 * 191-A Discover chart panel: unsmoothed connected win-chance path from Pregame
 * to Now (live) or Final (settled), bold 50% dashed reference line, y-axis ticks,
 * and end labels.
 */
function DiscoverWinChancePanel({
  points,
  strokeColor,
  awayStrokeColor = "#64748B",
  teamLabel,
  pregamePct,
  endPctLabel,
  endHeader,
  fitScale,
  cardId,
}: {
  points: ChartPoint183A[];
  strokeColor: string;
  awayStrokeColor?: string;
  teamLabel: string;
  pregamePct: number;
  endPctLabel: string;
  endHeader: "Now" | "Final";
  fitScale: boolean;
  cardId: number;
}) {
  const width = 326;
  const height = 118;
  const padLeft = 32;
  const padRight = 10;
  const padTop = 8;
  const padBottom = 8;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const domain = resolveDiscoverChartDomain(points, fitScale);
  const span = Math.max(0.01, domain.max - domain.min);
  const toY = (prob: number) => {
    const clampedP = Math.min(domain.max, Math.max(domain.min, prob));
    return padTop + (1 - (clampedP - domain.min) / span) * plotH;
  };

  const hasThreeWayLines =
    !fitScale &&
    points.length >= 2 &&
    points.every((pt) => typeof pt.draw === "number" && typeof pt.away === "number");

  const clamped = points.map((pt) => ({
    x: padLeft + Math.min(1, Math.max(0, pt.t)) * plotW,
    y: toY(Math.min(1, Math.max(0, pt.p))),
  }));
  const drawClamped = hasThreeWayLines
    ? points.map((pt) => ({
        x: padLeft + Math.min(1, Math.max(0, pt.t)) * plotW,
        y: toY(Math.min(1, Math.max(0, pt.draw!))),
      }))
    : [];
  const awayClamped = hasThreeWayLines
    ? points.map((pt) => ({
        x: padLeft + Math.min(1, Math.max(0, pt.t)) * plotW,
        y: toY(Math.min(1, Math.max(0, pt.away!))),
      }))
    : [];
  const toPathD = (pts: Array<{ x: number; y: number }>) =>
    pts.map((pt, idx) => `${idx === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" ");
  const polyD = toPathD(clamped);
  const drawPolyD = toPathD(drawClamped);
  const awayPolyD = toPathD(awayClamped);
  const firstPt = clamped[0];
  const lastPt = clamped[clamped.length - 1];
  const areaD =
    !hasThreeWayLines && firstPt && lastPt
      ? `${polyD} L${lastPt.x.toFixed(1)},${(padTop + plotH).toFixed(1)} L${firstPt.x.toFixed(1)},${(padTop + plotH).toFixed(1)} Z`
      : "";
  const gradId = `chart191a-grad-${cardId}`;

  return (
    <div
      className="mt-2.5 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2"
      data-testid="discover-191a-chart-panel"
      data-chart-domain={`${Math.round(domain.min * 100)}-${Math.round(domain.max * 100)}`}
    >
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-[118px] w-full overflow-visible"
        role="img"
        aria-label={`${teamLabel} win probability from pregame ${pregamePct}% to ${endHeader.toLowerCase()} ${endPctLabel}`}
      >
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={strokeColor} stopOpacity={0.16} />
            <stop offset="100%" stopColor={strokeColor} stopOpacity={0.01} />
          </linearGradient>
        </defs>
        {domain.ticks.map((val) => {
          const y = toY(val);
          const isMid = Math.abs(val - 0.5) < 0.001;
          const label = `${Math.round(val * 100)}%`;
          return (
            <g key={label}>
              <text
                x={0}
                y={y + 3}
                className={`fill-current text-[9px] tabular-nums ${
                  isMid ? "font-semibold text-text-secondary" : "text-text-muted"
                }`}
              >
                {label}
              </text>
              <line
                x1={padLeft}
                y1={y}
                x2={width - padRight}
                y2={y}
                stroke="currentColor"
                className={isMid ? "text-text-muted" : "text-surface-border"}
                strokeWidth={isMid ? 1.25 : 0.75}
                strokeDasharray={isMid ? "4 3" : undefined}
              />
            </g>
          );
        })}
        {areaD && <path d={areaD} fill={`url(#${gradId})`} />}
        {hasThreeWayLines && (
          <>
            <path
              d={drawPolyD}
              fill="none"
              stroke={SOCCER_DRAW_LINE_HEX}
              strokeWidth={1.75}
              strokeLinejoin="miter"
              strokeLinecap="round"
              data-testid="discover-soccer-line-draw"
            />
            {drawClamped[0] && (
              <circle
                cx={drawClamped[0].x}
                cy={drawClamped[0].y}
                r={2.25}
                className="fill-surface-card"
                stroke={SOCCER_DRAW_LINE_HEX}
                strokeWidth={1.5}
              />
            )}
            {drawClamped[drawClamped.length - 1] && (
              <circle
                cx={drawClamped[drawClamped.length - 1].x}
                cy={drawClamped[drawClamped.length - 1].y}
                r={3}
                fill={SOCCER_DRAW_LINE_HEX}
              />
            )}
            <path
              d={awayPolyD}
              fill="none"
              stroke={awayStrokeColor}
              strokeWidth={2.25}
              strokeLinejoin="miter"
              strokeLinecap="round"
              data-testid="discover-soccer-line-away"
            />
            {awayClamped[0] && (
              <circle
                cx={awayClamped[0].x}
                cy={awayClamped[0].y}
                r={2.5}
                className="fill-surface-card"
                stroke={awayStrokeColor}
                strokeWidth={1.75}
              />
            )}
            {awayClamped[awayClamped.length - 1] && (
              <circle
                cx={awayClamped[awayClamped.length - 1].x}
                cy={awayClamped[awayClamped.length - 1].y}
                r={3.25}
                fill={awayStrokeColor}
              />
            )}
          </>
        )}
        <path
          d={polyD}
          fill="none"
          stroke={strokeColor}
          strokeWidth={2.25}
          strokeLinejoin="miter"
          strokeLinecap="round"
          data-testid={hasThreeWayLines ? "discover-soccer-line-home" : undefined}
        />
        {firstPt && (
          <circle
            cx={firstPt.x}
            cy={firstPt.y}
            r={2.75}
            className="fill-surface-card"
            stroke={strokeColor}
            strokeWidth={1.75}
          />
        )}
        {lastPt && <circle cx={lastPt.x} cy={lastPt.y} r={3.5} fill={strokeColor} />}
      </svg>
    </div>
  );
}

function extractTennisSets(espn: unknown): {
  sets?: TennisSetScore183A[];
  gamePoints?: { away: string; home: string } | null;
  serving?: "away" | "home" | null;
} {
  if (!espn || typeof espn !== "object") return {};
  const rec = espn as Record<string, unknown>;
  const rawSets = rec.tennis_sets ?? rec.set_scores;
  let sets: TennisSetScore183A[] | undefined;
  if (Array.isArray(rawSets) && rawSets.length > 0) {
    const parsed = rawSets
      .map((s) => {
        if (!s || typeof s !== "object") return null;
        const sr = s as Record<string, unknown>;
        if (typeof sr.away === "number" && typeof sr.home === "number") {
          return {
            away: sr.away,
            home: sr.home,
            tiebreak_away: typeof sr.tiebreak_away === "number" ? sr.tiebreak_away : null,
            tiebreak_home: typeof sr.tiebreak_home === "number" ? sr.tiebreak_home : null,
            current: sr.current === true,
          } as TennisSetScore183A;
        }
        return null;
      })
      .filter((x): x is TennisSetScore183A => x !== null);
    if (parsed.length > 0) sets = parsed;
  }
  const gp = rec.game_points as Record<string, unknown> | undefined;
  const gamePoints =
    gp && typeof gp.away === "string" && typeof gp.home === "string"
      ? { away: gp.away, home: gp.home }
      : null;
  const serving =
    rec.serving === "away" || rec.serving === "home" ? (rec.serving as "away" | "home") : null;
  return { sets, gamePoints, serving };
}

export function buildUnifiedCardFromEvent(event: Event): UnifiedGameCardData {
  const isLive = event.status === "live";
  const isDone = isFinishedStatus(event.status);
  const probWithheld = isStoredOpeningChance(event) || shouldWithholdProbability(event);

  const rawHome = probWithheld
    ? null
    : (event.hero_probability ?? event.current_odds?.home_probability ?? null);
  const rawAway = probWithheld
    ? null
    : (event.hero_probability_away ?? event.current_odds?.away_probability ?? null);
  const rawDraw = probWithheld
    ? null
    : (event.hero_probability_draw ?? event.current_odds?.draw_probability ?? null);
  const heroAlignedWithOdds =
    (event.hero_probability == null ||
      (event.current_odds?.home_probability != null &&
        Math.abs(event.hero_probability - event.current_odds.home_probability) < 1e-6)) &&
    (event.hero_probability_away == null ||
      (event.current_odds?.away_probability != null &&
        Math.abs(event.hero_probability_away - event.current_odds.away_probability) < 1e-6)) &&
    (event.hero_probability_draw == null ||
      (event.current_odds?.draw_probability != null &&
        Math.abs(event.hero_probability_draw - event.current_odds.draw_probability) < 1e-6));

  const eventPrematch = (event as Event & { prematch_odds?: FeedEventData["prematch_odds"] })
    .prematch_odds;
  // Ruling 199 & #12801 review: never fill "Pregame" from `opening_odds` (in any state,
  // including finished search/list cards). Where no `prematch_odds` cutoff reading is sent,
  // finished cards print Final alone until the endpoint supplies `prematch_odds`.
  const pre = prematchReading({
    prematch_odds: eventPrematch,
  });
  const openAway = pre?.awayPercent ?? null;
  const openHome = pre?.homePercent ?? null;

  const rawOpenDraw = (
    eventPrematch as { draw_probability?: number | null } | null | undefined
  )?.draw_probability;
  const openDrawPct =
    rawOpenDraw != null && Number.isFinite(rawOpenDraw) && rawOpenDraw > 0 && rawOpenDraw < 1
      ? Math.round(rawOpenDraw * 100)
      : null;

  const tennis = isTennisSport(event.sport);
  const cardChance: ProjectedChancePair = { home: rawHome, away: rawAway };
  const proj = (() => {
    if (tennis || isDone || (isLive && event.score_source_unavailable === true)) return null;
    if ((event.sport ?? "").toLowerCase().startsWith("soccer_")) {
      if (isLive) {
        if (event.home_score == null || event.away_score == null) return null;
        const raw = admittedLiveProjection(
          event.current_odds as SportsbookProjectionFields | undefined,
          event.sport,
          event.commence_time,
        );
        if (!raw || raw.home < event.home_score || raw.away < event.away_score) return null;
        const printedLive = {
          home: Math.round(raw.home * 10) / 10,
          away: Math.round(raw.away * 10) / 10,
        };
        if (projectedPairConflictsWithChance(printedLive, cardChance, event.sport)) return null;
        return {
          home: formatGameCardProjection(raw.home, event.sport),
          away: formatGameCardProjection(raw.away, event.sport),
        };
      }
      const preSoccer = sportsbookProjectedPair(
        event.current_odds as SportsbookProjectionFields | undefined,
        event.sport,
      );
      if (!preSoccer || (preSoccer.home <= 0 && preSoccer.away <= 0)) return null;
      const printedPre = {
        home: Math.round(preSoccer.home * 10) / 10,
        away: Math.round(preSoccer.away * 10) / 10,
      };
      if (projectedPairConflictsWithChance(printedPre, cardChance, event.sport)) return null;
      return {
        home: formatGameCardProjection(preSoccer.home, event.sport),
        away: formatGameCardProjection(preSoccer.away, event.sport),
      };
    }
    return isLive
      ? liveCardProjectedFinal(
          event.current_odds as SportsbookProjectionFields | undefined,
          event.sport,
          event.commence_time,
          { home: event.home_score, away: event.away_score },
          cardChance,
        )
      : cardProjectedFinal(
          event.current_odds as SportsbookProjectionFields | undefined,
          event.sport,
          cardChance,
        );
  })();

  const clockLabel = isLive ? resolveLiveClock(event, event.sport) : null;

  const tennisExtra = tennis ? extractTennisSets(event.espn) : {};

  const preProj = extractPregameProjectedPair(
    event.pregame_projection,
    event.sport,
    pre ? { home: pre.homeProbability, away: pre.awayProbability } : null,
  );

  return {
    id: event.id,
    sport: event.sport,
    sport_name: event.sport_name,
    home_team: event.home_team,
    away_team: event.away_team,
    commence_time: event.commence_time,
    start_is_tbd: event.start_is_tbd,
    completed_at: event.completed_at,
    status: event.status,
    home_score: event.home_score,
    away_score: event.away_score,
    score_source_unavailable: event.score_source_unavailable === true ? true : undefined,
    ...(() => {
      const homeKnown = lookupTeamColors(event.home_team);
      const awayKnown = lookupTeamColors(event.away_team);
      const awaySec = event.away_team_data?.secondary_color ?? awayKnown?.secondary ?? null;
      const pair = resolveMatchupTeamColors({
        homePrimary: event.home_team_data?.primary_color ?? homeKnown?.primary,
        awayPrimary: event.away_team_data?.primary_color ?? awayKnown?.primary,
        homeSecondary: event.home_team_data?.secondary_color ?? homeKnown?.secondary,
        awaySecondary: awaySec,
      });
      return {
        home_color: pair.home || "#1d4ed8",
        away_color: pair.away || "#475569",
        away_secondary_color: awaySec,
      };
    })(),
    home_logo:
      event.home_team_data?.logo_small ??
      event.home_team_data?.logo_large ??
      event.home_image_url ??
      null,
    away_logo:
      event.away_team_data?.logo_small ??
      event.away_team_data?.logo_large ??
      event.away_image_url ??
      null,
    home_abbrev: event.home_team_data?.abbreviation ?? null,
    away_abbrev: event.away_team_data?.abbreviation ?? null,
    home_prob: rawHome,
    away_prob: rawAway,
    draw_prob: rawDraw,
    served_home_pct:
      probWithheld || !heroAlignedWithOdds
        ? null
        : event.current_odds?.home_rendered_percent,
    served_away_pct:
      probWithheld || !heroAlignedWithOdds
        ? null
        : event.current_odds?.away_rendered_percent,
    served_draw_pct:
      probWithheld || !heroAlignedWithOdds
        ? null
        : event.current_odds?.draw_rendered_percent,
    pregame_home_pct: openHome,
    pregame_away_pct: openAway,
    pregame_draw_pct: openDrawPct,
    pregame_projected_home: preProj?.home ?? null,
    pregame_projected_away: preProj?.away ?? null,
    projected_home: proj?.home ?? null,
    projected_away: proj?.away ?? null,
    projected_suppressed_by_conflict:
      !isLive &&
      event.status !== "completed" &&
      proj == null &&
      isPreGameProjectedFinalConflict(
        event.current_odds as SportsbookProjectionFields | undefined,
        event.sport,
        cardChance,
      ),
    has_sportsbook_pricing: hasSportsbookPricingForMissingProj(
      event.win_probability_sources,
    ),
    live_clock_label: clockLabel,
    stoppage_label: authorityStoppageLabel(event.espn?.period),
    source_stoppage_label: authoritySourceStoppageLabel(event.espn?.period),
    started_without_result: event.started_without_result ?? null,
    venue_settled: event.venue_settled ?? null,
    venue_settled_result: event.venue_settled_result ?? null,
    venue_closed_no_winner: event.venue_closed_no_winner ?? null,
    reason_line: event.highlight?.label ?? null,
    tennis_sets: tennisExtra.sets,
    tennis_game_points: tennisExtra.gamePoints ?? null,
    serving: tennisExtra.serving ?? null,
  };
}

export function buildUnifiedCardFromFeed(
  item: FeedItem,
  data: FeedEventData,
): UnifiedGameCardData {
  const isLive = data.status === "live";
  const isDone = isFinishedStatus(data.status);
  const probWithheld = isStoredOpeningChance(data) || shouldWithholdProbability(data);

  const rawHome = probWithheld ? null : (data.current_odds?.home_probability ?? null);
  const rawAway = probWithheld ? null : (data.current_odds?.away_probability ?? null);
  const rawDraw = probWithheld
    ? null
    : ((data.current_odds as { draw_probability?: number | null } | undefined)?.draw_probability ??
        null);

  const pre = prematchReading({
    prematch_odds: data.prematch_odds,
  });
  const rawOpenDraw = (
    data.prematch_odds as { draw_probability?: number | null } | null | undefined
  )?.draw_probability;
  const openDrawPct =
    rawOpenDraw != null && Number.isFinite(rawOpenDraw) && rawOpenDraw > 0 && rawOpenDraw < 1
      ? Math.round(rawOpenDraw * 100)
      : null;

  const tennis = isTennisSport(data.sport);
  const cardChance: ProjectedChancePair = { home: rawHome, away: rawAway };
  const proj = (() => {
    if (tennis || isDone || (isLive && data.score_source_unavailable === true)) return null;
    if ((data.sport ?? "").toLowerCase().startsWith("soccer_")) {
      if (isLive) {
        if (data.home_score == null || data.away_score == null) return null;
        const raw = admittedLiveProjection(
          data.current_odds as SportsbookProjectionFields | undefined,
          data.sport,
          data.commence_time,
        );
        if (!raw || raw.home < data.home_score || raw.away < data.away_score) return null;
        const printedLive = {
          home: Math.round(raw.home * 10) / 10,
          away: Math.round(raw.away * 10) / 10,
        };
        if (projectedPairConflictsWithChance(printedLive, cardChance, data.sport)) return null;
        return {
          home: formatGameCardProjection(raw.home, data.sport),
          away: formatGameCardProjection(raw.away, data.sport),
        };
      }
      const preSoccer = sportsbookProjectedPair(
        data.current_odds as SportsbookProjectionFields | undefined,
        data.sport,
      );
      if (!preSoccer || (preSoccer.home <= 0 && preSoccer.away <= 0)) return null;
      const printedPre = {
        home: Math.round(preSoccer.home * 10) / 10,
        away: Math.round(preSoccer.away * 10) / 10,
      };
      if (projectedPairConflictsWithChance(printedPre, cardChance, data.sport)) return null;
      return {
        home: formatGameCardProjection(preSoccer.home, data.sport),
        away: formatGameCardProjection(preSoccer.away, data.sport),
      };
    }
    return isLive
      ? liveCardProjectedFinal(
          data.current_odds as SportsbookProjectionFields | undefined,
          data.sport,
          data.commence_time,
          { home: data.home_score, away: data.away_score },
          cardChance,
        )
      : cardProjectedFinal(
          data.current_odds as SportsbookProjectionFields | undefined,
          data.sport,
          cardChance,
        );
  })();

  const clockLabel = isLive ? resolveLiveClock(data, data.sport) : null;

  const tennisExtra = tennis ? extractTennisSets(data.espn) : {};

  const preProj = extractPregameProjectedPair(
    data.pregame_projection,
    data.sport,
    pre ? { home: pre.homeProbability, away: pre.awayProbability } : null,
  );

  return {
    id: data.id,
    sport: data.sport,
    sport_name: data.sport_name,
    home_team: data.home_team,
    away_team: data.away_team,
    commence_time: data.commence_time,
    start_is_tbd: data.start_is_tbd,
    completed_at: data.ended_at ?? null,
    status: data.status,
    home_score: data.home_score,
    away_score: data.away_score,
    score_source_unavailable: data.score_source_unavailable === true ? true : undefined,
    ...(() => {
      const homeKnown = lookupTeamColors(data.home_team);
      const awayKnown = lookupTeamColors(data.away_team);
      const awaySec = data.away_team_data?.secondary_color ?? awayKnown?.secondary ?? null;
      const pair = resolveMatchupTeamColors({
        homePrimary: data.home_team_data?.primary_color ?? homeKnown?.primary,
        awayPrimary: data.away_team_data?.primary_color ?? awayKnown?.primary,
        homeSecondary: data.home_team_data?.secondary_color ?? homeKnown?.secondary,
        awaySecondary: awaySec,
      });
      return {
        home_color: pair.home || "#1d4ed8",
        away_color: pair.away || "#475569",
        away_secondary_color: awaySec,
      };
    })(),
    home_logo:
      data.home_team_data?.logo_small ??
      data.home_team_data?.logo_large ??
      data.home_image_url ??
      espnTeamLogoByName(data.home_team, data.sport) ??
      null,
    away_logo:
      data.away_team_data?.logo_small ??
      data.away_team_data?.logo_large ??
      data.away_image_url ??
      espnTeamLogoByName(data.away_team, data.sport) ??
      null,
    home_abbrev: data.home_team_data?.abbreviation ?? null,
    away_abbrev: data.away_team_data?.abbreviation ?? null,
    home_prob: rawHome,
    away_prob: rawAway,
    draw_prob: rawDraw,
    served_home_pct: probWithheld ? null : data.current_odds?.home_rendered_percent,
    served_away_pct: probWithheld ? null : data.current_odds?.away_rendered_percent,
    served_draw_pct: probWithheld ? null : data.current_odds?.draw_rendered_percent,
    pregame_home_pct: pre?.homePercent ?? null,
    pregame_away_pct: pre?.awayPercent ?? null,
    pregame_draw_pct: openDrawPct,
    pregame_projected_home: preProj?.home ?? null,
    pregame_projected_away: preProj?.away ?? null,
    projected_home: proj?.home ?? null,
    projected_away: proj?.away ?? null,
    projected_suppressed_by_conflict:
      !isLive &&
      data.status !== "completed" &&
      proj == null &&
      isPreGameProjectedFinalConflict(
        data.current_odds as SportsbookProjectionFields | undefined,
        data.sport,
        cardChance,
      ),
    has_sportsbook_pricing: hasSportsbookPricingForMissingProj(
      data.win_probability_sources,
    ),
    live_clock_label: clockLabel,
    stoppage_label: authorityStoppageLabel(data.espn?.period),
    source_stoppage_label: authoritySourceStoppageLabel(data.espn?.period),
    venue_settled: data.venue_settled ?? null,
    venue_settled_result: data.venue_settled_result ?? null,
    venue_closed_no_winner: data.venue_closed_no_winner ?? null,
    reason_line: isHeldFieldCoverageNotice(item)
      ? ATLAS_STATE_COPY.noRecentPrice
      : (item.reason ?? data.highlight?.label ?? null),
    tennis_sets: tennisExtra.sets,
    tennis_game_points: tennisExtra.gamePoints ?? null,
    serving: tennisExtra.serving ?? null,
  };
}

export interface TeamGameColorOptions {
  teamColor?: string | null;
  teamSecondaryColor?: string | null;
  opponentColor?: string | null;
  opponentSecondaryColor?: string | null;
  teamLogo?: string | null;
  opponentLogo?: string | null;
  teamAbbrev?: string | null;
  opponentAbbrev?: string | null;
}

export function buildUnifiedCardFromTeamGame(
  game: TeamGameBrief,
  colorOrOptions?: string | null | TeamGameColorOptions,
): UnifiedGameCardData {
  const opts: TeamGameColorOptions =
    typeof colorOrOptions === "string" || colorOrOptions == null
      ? { teamColor: colorOrOptions ?? null }
      : colorOrOptions;

  const isDone = isFinishedStatus(game.status);
  const drawSport = sportPricesADraw(game.sport_key);
  const wp =
    !isDone && game.win_probability != null && Number.isFinite(game.win_probability)
      ? game.win_probability
      : null;

  const homeProb = game.is_home
    ? wp
    : wp != null && !drawSport
      ? 1 - wp
      : null;
  const awayProb = !game.is_home
    ? wp
    : wp != null && !drawSport
      ? 1 - wp
      : null;

  const rawPre =
    game.pregame_win_probability != null &&
    Number.isFinite(game.pregame_win_probability) &&
    game.pregame_win_probability > 0 &&
    game.pregame_win_probability < 1
      ? game.pregame_win_probability
      : null;
  const [preAwayPct, preHomePct] = (() => {
    if (rawPre == null) return [null, null] as const;
    if (drawSport) {
      const single = Math.round(rawPre * 100);
      return game.is_home ? ([null, single] as const) : ([single, null] as const);
    }
    const homePre = game.is_home ? rawPre : 1 - rawPre;
    const awayPre = game.is_home ? 1 - rawPre : rawPre;
    const [aPct, hPct] = servedDuelPercents(awayPre, homePre, null, null);
    return [aPct, hPct] as const;
  })();

  const gameWithTeamData = game as TeamGameBrief & {
    home_team_data?: Event["home_team_data"];
    away_team_data?: Event["away_team_data"];
  };
  const homeKnown = lookupTeamColors(game.home_team);
  const awayKnown = lookupTeamColors(game.away_team);

  const homePrimary =
    gameWithTeamData.home_team_data?.primary_color ??
    (game.is_home ? opts.teamColor : opts.opponentColor) ??
    homeKnown?.primary ??
    null;
  const awayPrimary =
    gameWithTeamData.away_team_data?.primary_color ??
    (!game.is_home ? opts.teamColor : opts.opponentColor) ??
    awayKnown?.primary ??
    null;
  const homeSecondary =
    gameWithTeamData.home_team_data?.secondary_color ??
    (game.is_home ? opts.teamSecondaryColor : opts.opponentSecondaryColor) ??
    homeKnown?.secondary ??
    null;
  const awaySecondary =
    gameWithTeamData.away_team_data?.secondary_color ??
    (!game.is_home ? opts.teamSecondaryColor : opts.opponentSecondaryColor) ??
    awayKnown?.secondary ??
    null;

  const pair = resolveMatchupTeamColors({
    homePrimary,
    awayPrimary,
    homeSecondary,
    awaySecondary,
  });

  const homeLogo =
    gameWithTeamData.home_team_data?.logo_small ??
    gameWithTeamData.home_team_data?.logo_large ??
    (game.is_home ? opts.teamLogo : opts.opponentLogo) ??
    espnTeamLogoByName(game.home_team, game.sport_key) ??
    null;
  const awayLogo =
    gameWithTeamData.away_team_data?.logo_small ??
    gameWithTeamData.away_team_data?.logo_large ??
    (!game.is_home ? opts.teamLogo : opts.opponentLogo) ??
    espnTeamLogoByName(game.away_team, game.sport_key) ??
    null;

  return {
    id: game.id,
    sport: game.sport_key,
    home_team: game.home_team,
    away_team: game.away_team,
    commence_time: game.commence_time ?? "",
    start_is_tbd: game.start_is_tbd ?? null,
    completed_at: game.completed_at ?? null,
    status: game.status,
    home_score: game.home_score,
    away_score: game.away_score,
    score_source_unavailable: game.score_source_unavailable === true ? true : undefined,
    home_color: pair.home || "#1d4ed8",
    away_color: pair.away || "#475569",
    away_secondary_color: awaySecondary,
    home_logo: homeLogo,
    away_logo: awayLogo,
    home_abbrev:
      gameWithTeamData.home_team_data?.abbreviation ??
      (game.is_home ? opts.teamAbbrev : opts.opponentAbbrev) ??
      null,
    away_abbrev:
      gameWithTeamData.away_team_data?.abbreviation ??
      (!game.is_home ? opts.teamAbbrev : opts.opponentAbbrev) ??
      null,
    home_prob: homeProb,
    away_prob: awayProb,
    draw_prob: null,
    pregame_home_pct: preHomePct,
    pregame_away_pct: preAwayPct,
    pregame_draw_pct: null,
    pregame_projected_home: null,
    pregame_projected_away: null,
    projected_home: null,
    projected_away: null,
    has_sportsbook_pricing: hasSportsbookPricingForMissingProj(
      (game as { win_probability_sources?: WinProbabilitySources })
        .win_probability_sources,
    ),
    live_clock_label: game.status === "live" ? resolveLiveClock(game, game.sport_key) : null,
    stoppage_label: authorityStoppageLabel(game.stoppage),
    source_stoppage_label: authoritySourceStoppageLabel(game.stoppage),
    reason_line: null,
  };
}

export default function EventCard183A({
  card,
  surface,
  isPinned = false,
  pinDisabled = false,
  onPinToggle,
  onCardClick,
  hideSportLabel = false,
}: EventCard183AProps) {
  const pinNote = useFirstTapNote("pin");
  const rawSuspended =
    isSuspendedStatus(card.status) || card.started_without_result === true;
  const silentWithinLive =
    rawSuspended &&
    isSilentGameWithinLiveWindow(
      card.status,
      card.commence_time,
      card.sport,
      undefined,
      {
        servedStartedWithoutResult: card.started_without_result,
        stoppage: card.stoppage_label,
        sourceStoppage: card.source_stoppage_label,
        venueSettled: card.venue_settled,
        venueSettledResult: card.venue_settled_result,
        venueClosedNoWinner: card.venue_closed_no_winner,
        awayScore: card.away_score,
        homeScore: card.home_score,
      },
    );
  const isLive = card.status === "live" || silentWithinLive;
  const isDone = isFinishedStatus(card.status);
  const isSuspended = !silentWithinLive && rawSuspended;
  const venueSettledSentence = isSuspended
    ? venueSettledSummary(
        card.venue_settled,
        card.venue_settled_result,
        card.venue_closed_no_winner,
      )
    : null;
  const tennis = isTennisSport(card.sport);
  const drawSport = sportPricesADraw(card.sport);

  const { home: homeShort, away: awayShort } = teamShortNames(
    { name: card.home_team },
    { name: card.away_team },
    card.sport,
  );
  const sportLabel = getSportLabel(card.sport ?? "", card.sport_name);
  const { away: awayInk, home: homeInk } = probabilityBarPair(
    card.away_color,
    card.home_color,
    1,
    card.away_secondary_color,
  );

  // Explicit 3-way reading when `draw_prob` is provided or `away + home` leaves >= 2% draw share
  const inferredDraw =
    card.draw_prob != null && Number.isFinite(card.draw_prob) && card.draw_prob > 0
      ? card.draw_prob
      : card.home_prob != null &&
          card.away_prob != null &&
          1 - card.home_prob - card.away_prob >= 0.02
        ? 1 - card.home_prob - card.away_prob
        : null;
  const hasExplicitThreeWayCurrent = inferredDraw != null;

  const awayWithheld =
    !hasExplicitThreeWayCurrent && awayIsTheComplement(card.away_prob, card.home_prob, card.sport);
  let awayWholePct: number | null;
  let homeWholePct: number | null;
  let drawWholePct: number | null;
  if (
    hasExplicitThreeWayCurrent &&
    card.home_prob != null &&
    card.away_prob != null &&
    inferredDraw != null
  ) {
    if (
      typeof card.served_home_pct === "number" &&
      typeof card.served_draw_pct === "number" &&
      typeof card.served_away_pct === "number" &&
      Number.isInteger(card.served_home_pct) &&
      Number.isInteger(card.served_draw_pct) &&
      Number.isInteger(card.served_away_pct) &&
      card.served_home_pct + card.served_draw_pct + card.served_away_pct === 100
    ) {
      homeWholePct = card.served_home_pct;
      drawWholePct = card.served_draw_pct;
      awayWholePct = card.served_away_pct;
    } else {
      [homeWholePct, drawWholePct, awayWholePct] = renderedThreeWayPercents(
        card.home_prob,
        inferredDraw,
        card.away_prob,
      );
    }
  } else {
    [awayWholePct, homeWholePct] = servedDuelPercents(
      card.away_prob,
      card.home_prob,
      card.served_away_pct,
      card.served_home_pct,
    );
    drawWholePct = inferredDraw != null ? Math.round(inferredDraw * 100) : null;
  }

  const liveTenths = isLive
    ? formatLiveTenthsPair(card.away_prob, card.home_prob, awayWithheld)
    : { away: null, home: null };
  const liveDrawTenths =
    isLive && inferredDraw != null ? formatSingleLiveTenths(inferredDraw) : null;

  const scoreUnavailable =
    silentWithinLive || (isLive && card.score_source_unavailable === true);
  const hasTennisSetBoxes =
    !scoreUnavailable &&
    tennis &&
    (isLive || isDone) &&
    Array.isArray(card.tennis_sets) &&
    card.tennis_sets.length > 0;
  const showTennisPointsBox =
    hasTennisSetBoxes && isLive && card.tennis_game_points != null;

  const hasScore =
    !scoreUnavailable &&
    !hasTennisSetBoxes &&
    isLive &&
    card.home_score != null &&
    card.away_score != null;

  const awayScoreCompare = hasTennisSetBoxes
    ? card.tennis_sets!.filter((s) => !s.current && s.away > s.home).length
    : card.away_score;
  const homeScoreCompare = hasTennisSetBoxes
    ? card.tennis_sets!.filter((s) => !s.current && s.home > s.away).length
    : card.home_score;

  const hasDecisiveComparison =
    awayScoreCompare != null && homeScoreCompare != null;
  const awayWon =
    isDone && hasDecisiveComparison && (awayScoreCompare as number) > (homeScoreCompare as number);
  const homeWon =
    isDone && hasDecisiveComparison && (homeScoreCompare as number) > (awayScoreCompare as number);
  const finishedLevelDraw =
    isDone &&
    drawSport &&
    hasDecisiveComparison &&
    awayScoreCompare === homeScoreCompare;

  // 187-A middle Draw row on soccer/draw-priced sports when explicit 3-way odds exist or match finished level
  const showsMiddleDrawRow =
    !isSuspended &&
    (hasExplicitThreeWayCurrent ||
      (isDone && (card.pregame_draw_pct != null || finishedLevelDraw)));

  // Rulings 199, 200-B & 204-C:
  // - Before a game: Proj. · Chance
  // - During a game: Score · Proj. · Now (NO Pregame column and NO grey line on cards; the bar tick carries the pregame chance)
  // - After a game:  Pregame · Final (NO bar)
  const showPregameCol =
    isDone &&
    (card.pregame_away_pct != null ||
      card.pregame_home_pct != null ||
      card.pregame_draw_pct != null);
  const hasProjectedScore =
    !tennis &&
    !isDone &&
    !isSuspended &&
    card.projected_away != null &&
    card.projected_home != null &&
    card.projected_away !== "" &&
    card.projected_home !== "";
  const showMissingPregameProjDash =
    !hasProjectedScore &&
    !card.projected_suppressed_by_conflict &&
    !isLive &&
    !isDone &&
    !isSuspended &&
    showsMissingPreGameProjDash(card.sport, {
      hasSportsbookPricing: card.has_sportsbook_pricing,
      winProbabilitySources: card.win_probability_sources,
      commenceTime: card.commence_time,
      status: card.status,
    });
  const showProjCol = hasProjectedScore || showMissingPregameProjDash;

  const livePregameLine =
    isLive && !isSuspended
      ? formatLivePregameSummary(card, awayShort, homeShort)
      : null;
  const liveSummaryBasePx =
    livePregameLine == null
      ? 12
      : livePregameLine.fullText.length <= 38
        ? 12
        : livePregameLine.fullText.length <= 46
          ? 11
          : 10;
  const liveSummaryBaseRem = `${Number((liveSummaryBasePx / 16).toFixed(4))}rem`;
  const liveSummaryRef = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => {
    const el = liveSummaryRef.current;
    if (!el) return;
    const fit = () => {
      const target = liveSummaryRef.current;
      if (!target || target.clientWidth <= 0) return;
      target.style.fontSize = liveSummaryBaseRem;
      let px =
        (typeof window !== "undefined"
          ? parseFloat(window.getComputedStyle(target).fontSize)
          : NaN) || liveSummaryBasePx;
      while (px > 7.5 && target.scrollWidth > target.clientWidth + 1) {
        px = Math.max(7.5, Number((px - 0.5).toFixed(1)));
        target.style.fontSize = `${px}px`;
      }
    };
    fit();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(fit) : null;
    if (ro) ro.observe(el);
    window.addEventListener("resize", fit);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", fit);
    };
  }, [liveSummaryBasePx, liveSummaryBaseRem, livePregameLine?.fullText]);

  const awaySummaryInk = resolveLiveSummarySideInk(awayInk);
  const homeSummaryInk = resolveLiveSummarySideInk(homeInk);
  const awayChanceInk = darkenTeamColorForCardText(awaySummaryInk, 4.5);
  const homeChanceInk = darkenTeamColorForCardText(homeSummaryInk, 4.5);
  const sideSummaryInk = (side: HeadlineRowRole199 | null | undefined): string =>
    side === "away"
      ? awaySummaryInk
      : side === "home"
        ? homeSummaryInk
        : HEADLINE_STYLE_199.slateTeamTextInk;

  // Direction 199: during and after a game, print no sentence that repeats the card.
  // Before a game, keep the sentence when informative and name each team as its row does.
  const discoverReason = (() => {
    if (
      surface === "discover" &&
      !isDone &&
      !isSuspended &&
      card.reason_line === ATLAS_STATE_COPY.noRecentPrice
    ) {
      return ATLAS_STATE_COPY.noRecentPrice;
    }
    if (surface !== "discover" || isLive || isDone || isSuspended) return null;
    const cleaned = cleanDiscoverGameReason(card.reason_line, card.home_team, card.away_team);
    if (!cleaned) return null;
    return alignPregameReasonTeamNames(
      cleaned,
      card.home_team,
      homeShort,
      card.away_team,
      awayShort,
    );
  })();

  // During a 2-way game, the bar tick marks the away team's pregame chance (no tick before the game or when unheld).
  const livePregameAwayTickPct = (() => {
    if (!isLive) return null;
    if (card.pregame_away_pct != null && Number.isFinite(card.pregame_away_pct)) {
      return Math.min(98, Math.max(2, card.pregame_away_pct));
    }
    if (card.pregame_home_pct != null && Number.isFinite(card.pregame_home_pct)) {
      return Math.min(98, Math.max(2, 100 - card.pregame_home_pct));
    }
    return null;
  })();

  // Decision 207 Fix 5: never synthesize a 2-point straight-line chart; require >= 3 real readings.
  const canRenderChartPanel =
    surface === "discover" &&
    !isSuspended &&
    (isLive || isDone) &&
    card.pregame_home_pct != null &&
    Array.isArray(card.chart_points) &&
    card.chart_points.length >= 3 &&
    (isDone ? homeWon || awayWon || finishedLevelDraw : homeWholePct != null);

  const chartEndLabel = isDone
    ? homeWon
      ? "Won"
      : finishedLevelDraw
        ? "Draw"
        : "0%"
    : (liveTenths.home ?? `${homeWholePct ?? 50}%`);

  const chartPoints: ChartPoint183A[] = canRenderChartPanel ? card.chart_points! : [];

  const homeOnlyWithheld =
    !hasExplicitThreeWayCurrent &&
    drawSport &&
    card.away_prob != null &&
    card.home_prob == null;
  const singleAwayPct =
    homeOnlyWithheld && card.away_prob != null && Number.isFinite(card.away_prob)
      ? Math.round(card.away_prob * 100)
      : null;
  const singleAwayLiveTenths =
    isLive && homeOnlyWithheld && card.away_prob != null
      ? formatSingleLiveTenths(card.away_prob)
      : null;

  // Segmented probability bar before & during a game; NEVER rendered after a game (Ruling 200-B)
  const showSegmentedBar =
    !isDone &&
    !isSuspended &&
    ((card.home_prob != null && Number.isFinite(card.home_prob)) ||
      (homeOnlyWithheld && card.away_prob != null && Number.isFinite(card.away_prob)));

  const barShares = (() => {
    if (!showSegmentedBar) return null;
    if (homeOnlyWithheld && card.away_prob != null) {
      return {
        away: card.away_prob * 100,
        draw: null as number | null,
        home: 0,
        awayWithheld: false,
        homeWithheld: true,
      };
    }
    if (card.home_prob == null) return null;
    if (hasExplicitThreeWayCurrent && card.away_prob != null && inferredDraw != null) {
      const total = card.away_prob + inferredDraw + card.home_prob;
      if (total > 0) {
        return {
          away: (card.away_prob / total) * 100,
          draw: (inferredDraw / total) * 100,
          home: (card.home_prob / total) * 100,
          awayWithheld: false,
          homeWithheld: false,
        };
      }
    }
    const rawA = awayWithheld || card.away_prob == null ? 1 - card.home_prob : card.away_prob;
    const total = rawA + card.home_prob;
    if (total <= 0) return null;
    return {
      away: (rawA / total) * 100,
      draw: null as number | null,
      home: (card.home_prob / total) * 100,
      awayWithheld,
      homeWithheld: false,
    };
  })();

  const handlePin = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if ((!pinDisabled || isPinned) && onPinToggle) {
      if (!isPinned) pinNote.trigger();
      onPinToggle();
    }
  };

  const awayPrimaryDisplay = isDone
    ? awayScoreCompare != null
      ? String(awayScoreCompare)
      : awayWon
        ? "Won"
        : "—"
    : isLive
      ? homeOnlyWithheld
        ? singleAwayLiveTenths ?? "—"
        : awayWithheld || liveTenths.away == null
          ? "—"
          : liveTenths.away
      : homeOnlyWithheld
        ? formatBoundedWholePct(singleAwayPct, card.away_prob)
        : awayWithheld || awayWholePct == null
          ? "—"
          : formatBoundedWholePct(awayWholePct, card.away_prob);

  const homePrimaryDisplay = isDone
    ? homeScoreCompare != null
      ? String(homeScoreCompare)
      : homeWon
        ? "Won"
        : "—"
    : isLive
      ? liveTenths.home ?? "—"
      : formatBoundedWholePct(homeWholePct, card.home_prob);

  const drawPrimaryDisplay = isDone
    ? "—"
    : isLive
      ? liveDrawTenths ?? formatBoundedWholePct(drawWholePct, inferredDraw)
      : formatBoundedWholePct(drawWholePct, inferredDraw);

  const hasScoreOrSets = hasScore || hasTennisSetBoxes;
  const denseTennisSets = hasTennisSetBoxes && card.tennis_sets!.length >= 3;
  const primaryColWidthClass = isLive
    ? denseTennisSets
      ? "min-w-[60px]"
      : "min-w-[70px]"
    : "min-w-[58px]";
  const liveNowFontClass = denseTennisSets ? "text-[18.5px]" : "text-[22px]";
  const teamFontClass = sharedGameCardTeamFontClass(awayShort, homeShort, hasScoreOrSets);

  return (
    <Link
      href={`/events/${card.id}`}
      onClick={onCardClick}
      data-testid={`event-card-183a-${surface}`}
      data-live-card={isLive && !isSuspended ? "true" : undefined}
      className={`block rounded-xl border bg-surface-card p-4 transition-shadow hover:shadow-sm ${
        isLive && !isSuspended
          ? "border-accent-danger/35 border-l-[3px] border-l-accent-danger"
          : "border-surface-border"
      }`}
    >
      {/* Top header: League · State / Clock · EKG feed pulse · Shared Bookmark pin */}
      <div className="mb-2.5 flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2 text-xs">
          {!hideSportLabel && (
            <span
              data-testid="event-card-sport-label"
              className="font-semibold uppercase tracking-wide text-text-secondary"
            >
              {sportLabel}
            </span>
          )}
          {isLive ? (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-accent-danger/10 px-2 py-0.5 font-semibold text-accent-danger">
              <span className="h-1.5 w-1.5 rounded-full bg-accent-danger" />
              {silentWithinLive
                ? "LIVE"
                : card.source_stoppage_label ||
                  (card.score_source_unavailable ? null : card.live_clock_label) ||
                  "LIVE"}
            </span>
          ) : isSuspended ? (
            <span className="font-medium text-text-muted">
              {venueSettledSentence ??
                suspendedSummary(
                  card.away_score,
                  card.home_score,
                  "away-home",
                  card.stoppage_label ?? card.source_stoppage_label,
                )}
            </span>
          ) : isDone ? (
            <span className="font-medium text-text-muted">
              {formatFinishedGameLabel(card.commence_time).replace(/^([A-Za-z]+),\s+/, "$1 ")}
            </span>
          ) : (
            <span className="text-text-muted">
              {formatPregameKickoff(card.commence_time, card.start_is_tbd)}
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {isLive && <FeedPulseIcon active />}
          {onPinToggle && (
            <span className="relative inline-flex shrink-0">
              <button
                type="button"
                onClick={handlePin}
                disabled={pinDisabled && !isPinned}
                title={pinTitle(isPinned, pinDisabled && !isPinned)}
                aria-label={isPinned ? "Unpin game" : "Pin game"}
                className="rounded-md p-1 text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary disabled:opacity-40"
              >
                <span data-testid="bookmark-pin-icon" className="inline-flex">
                  <PinIcon filled={isPinned} className="h-4 w-4" />
                </span>
              </button>
              <FirstTapActionNote
                kind="pin"
                visible={pinNote.visible}
                fading={pinNote.fading}
                placement="below-right"
              />
            </span>
          )}
        </div>
      </div>

      {/* Column headers: Score · Proj. · Now during a game; Proj. · Chance before; Pregame · Final after */}
      <div className="mb-1.5 flex items-end justify-between border-b border-surface-border/60 pb-1 text-[11px] font-medium text-text-muted">
        <span className="sr-only">Teams</span>
        <span aria-hidden="true" />
        <div className="flex items-center tabular-nums">
          {hasTennisSetBoxes && (
            <div className="flex items-center gap-1" data-testid="tennis-score-strip">
              {card.tennis_sets!.map((_, idx) => (
                <span key={idx} className="min-w-[22px] text-center whitespace-nowrap">
                  S{idx + 1}
                </span>
              ))}
              {showTennisPointsBox && <span className="ml-0.5 min-w-[28px] text-right whitespace-nowrap">Pts</span>}
            </div>
          )}
          {hasScore && (
            <span className="min-w-[38px] text-right whitespace-nowrap" data-testid="col-header-score">
              {tennis ? "Sets" : "Score"}
            </span>
          )}
          {showProjCol && (
            <span
              className={`min-w-[48px] text-right whitespace-nowrap ${hasScoreOrSets ? "ml-[12px]" : ""}`}
              data-testid="col-header-proj"
            >
              Proj.
            </span>
          )}
          {showPregameCol && (
            <span
              className={`min-w-[48px] text-right whitespace-nowrap ${hasScoreOrSets ? "ml-[14px]" : ""}`}
              data-testid="col-header-pregame"
            >
              Pregame
            </span>
          )}
          <span
            className={`ml-[14px] ${primaryColWidthClass} text-right whitespace-nowrap text-text-secondary`}
            data-testid="col-header-now"
          >
            {isLive ? "Now" : isDone ? "Final" : "Chance"}
          </span>
        </div>
      </div>

      {/* Competitor rows (+ 187-A middle Draw row on 3-way soccer) */}
      <div className="space-y-2">
        {/* Away row */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <CrestBadge
              teamName={card.away_team}
              sport={card.sport}
              abbreviation={card.away_abbrev}
              logoUrl={card.away_logo}
              color={awayInk}
            />
            <span
              className={`truncate ${teamFontClass} ${
                isDone && !awayWon && !finishedLevelDraw
                  ? "font-medium text-text-secondary"
                  : isDone && awayWon
                    ? "font-bold text-text-primary"
                    : "font-semibold text-text-primary"
              }`}
            >
              {awayShort}
            </span>
            {awayWon && (
              <span
                className="shrink-0 text-[13px] font-extrabold text-accent-brand"
                aria-label="Won"
                data-testid="winner-tick-away"
              >
                ✓
              </span>
            )}
            {tennis && isLive && !scoreUnavailable && card.serving === "away" && (
              <span
                className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-accent-brand"
                aria-label="Serving"
                data-testid="tennis-serving-away"
              />
            )}
          </div>

          <div className="flex shrink-0 items-baseline tabular-nums">
            {hasTennisSetBoxes && (
              <div className="flex items-baseline gap-1">
                {card.tennis_sets!.map((s, idx) => {
                  const wonSet = !s.current && s.away > s.home;
                  return (
                    <span
                      key={idx}
                      className={`min-w-[22px] text-center whitespace-nowrap text-[15px] ${
                        s.current
                          ? "rounded bg-surface-elevated font-bold text-text-primary"
                          : wonSet
                            ? "font-semibold text-text-primary"
                            : "font-normal text-text-muted"
                      }`}
                    >
                      {s.away}
                      {s.tiebreak_away != null && (
                        <sup className="text-[9px] text-text-muted">{s.tiebreak_away}</sup>
                      )}
                    </span>
                  );
                })}
                {showTennisPointsBox && (
                  <span className="ml-0.5 min-w-[28px] text-right whitespace-nowrap text-xs font-semibold text-text-secondary">
                    {card.tennis_game_points!.away}
                  </span>
                )}
              </div>
            )}
            {hasScore && (
              <span className="min-w-[38px] text-right whitespace-nowrap text-[16.5px] font-semibold text-text-primary">
                {card.away_score}
              </span>
            )}
            {showProjCol && (
              <span
                className={`min-w-[48px] text-right whitespace-nowrap ${
                  isLive
                    ? "ml-[12px] text-[16.5px] font-semibold text-text-primary"
                    : showMissingPregameProjDash
                      ? "text-[16px] font-semibold text-text-muted"
                      : "text-[16px] font-semibold text-text-secondary"
                }`}
                data-testid="proj-score-away"
              >
                {showMissingPregameProjDash
                  ? "—"
                  : formatGameCardProjection(card.projected_away, card.sport)}
              </span>
            )}
            {showPregameCol && (
              <span
                className={`min-w-[48px] text-right whitespace-nowrap text-[14px] font-normal text-text-muted ${
                  hasScoreOrSets ? "ml-[14px]" : ""
                }`}
              >
                {formatBoundedWholePct(card.pregame_away_pct)}
              </span>
            )}
            <span
              className={`ml-[14px] ${primaryColWidthClass} text-right whitespace-nowrap ${
                isDone
                  ? awayWon
                    ? "text-[18px] font-extrabold text-text-primary"
                    : finishedLevelDraw
                      ? "text-[18px] font-bold text-text-primary"
                      : "text-[18px] font-medium text-text-muted"
                  : isLive
                    ? `${liveNowFontClass} font-extrabold leading-none`
                    : "text-[18px] font-bold"
              }`}
              style={{
                color:
                  !isDone &&
                  !awayWithheld &&
                  (isLive ? liveTenths.away != null : awayWholePct != null)
                    ? awayChanceInk
                    : undefined,
              }}
              data-testid="primary-chance-away"
            >
              {awayPrimaryDisplay}
            </span>
          </div>
        </div>

        {/* 187-A middle Draw row aligned to the exact same columns */}
        {showsMiddleDrawRow && (
          <div
            className="flex items-center justify-between gap-2 py-0.5"
            data-testid="soccer-187a-centered-draw"
          >
            <div className="flex min-w-0 items-center gap-2">
              <span
                className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-surface-elevated text-[11px] font-bold text-text-muted"
                aria-hidden="true"
              >
                =
              </span>
              <span
                className={`truncate text-[13.5px] ${
                  finishedLevelDraw
                    ? "font-bold text-text-primary"
                    : "font-medium text-text-secondary"
                }`}
              >
                Draw
              </span>
              {finishedLevelDraw && (
                <span
                  className="shrink-0 text-[13px] font-extrabold text-accent-brand"
                  aria-label="Drawn result"
                  data-testid="winner-tick-draw"
                >
                  ✓
                </span>
              )}
            </div>
            <div className="flex shrink-0 items-baseline tabular-nums">
              {hasScore && <span className="min-w-[38px] text-right whitespace-nowrap text-xs text-text-muted">—</span>}
              {showProjCol && (
                <span
                  className={`min-w-[48px] text-right whitespace-nowrap text-xs text-text-muted ${
                    hasScoreOrSets ? "ml-[12px]" : ""
                  }`}
                >
                  —
                </span>
              )}
              {showPregameCol && (
                <span
                  className={`min-w-[48px] text-right whitespace-nowrap text-[14px] font-normal text-text-muted ${
                    hasScoreOrSets ? "ml-[14px]" : ""
                  }`}
                >
                  {formatBoundedWholePct(card.pregame_draw_pct)}
                </span>
              )}
              <span
                className={`ml-[14px] ${primaryColWidthClass} text-right whitespace-nowrap ${
                  isDone
                    ? "text-[15px] font-normal text-text-muted"
                    : isLive
                      ? "text-[17px] font-bold text-text-secondary"
                      : "text-[16px] font-bold text-text-secondary"
                }`}
              >
                {drawPrimaryDisplay}
              </span>
            </div>
          </div>
        )}

        {/* Home row */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <CrestBadge
              teamName={card.home_team}
              sport={card.sport}
              abbreviation={card.home_abbrev}
              logoUrl={card.home_logo}
              color={homeInk}
            />
            <span
              className={`truncate ${teamFontClass} ${
                isDone && !homeWon && !finishedLevelDraw
                  ? "font-medium text-text-secondary"
                  : isDone && homeWon
                    ? "font-bold text-text-primary"
                    : "font-semibold text-text-primary"
              }`}
            >
              {homeShort}
            </span>
            {homeWon && (
              <span
                className="shrink-0 text-[13px] font-extrabold text-accent-brand"
                aria-label="Won"
                data-testid="winner-tick-home"
              >
                ✓
              </span>
            )}
            {tennis && isLive && !scoreUnavailable && card.serving === "home" && (
              <span
                className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-accent-brand"
                aria-label="Serving"
                data-testid="tennis-serving-home"
              />
            )}
          </div>

          <div className="flex shrink-0 items-baseline tabular-nums">
            {hasTennisSetBoxes && (
              <div className="flex items-baseline gap-1">
                {card.tennis_sets!.map((s, idx) => {
                  const wonSet = !s.current && s.home > s.away;
                  return (
                    <span
                      key={idx}
                      className={`min-w-[22px] text-center whitespace-nowrap text-[15px] ${
                        s.current
                          ? "rounded bg-surface-elevated font-bold text-text-primary"
                          : wonSet
                            ? "font-semibold text-text-primary"
                            : "font-normal text-text-muted"
                      }`}
                    >
                      {s.home}
                      {s.tiebreak_home != null && (
                        <sup className="text-[9px] text-text-muted">{s.tiebreak_home}</sup>
                      )}
                    </span>
                  );
                })}
                {showTennisPointsBox && (
                  <span className="ml-0.5 min-w-[28px] text-right whitespace-nowrap text-xs font-semibold text-text-secondary">
                    {card.tennis_game_points!.home}
                  </span>
                )}
              </div>
            )}
            {hasScore && (
              <span className="min-w-[38px] text-right whitespace-nowrap text-[16.5px] font-semibold text-text-primary">
                {card.home_score}
              </span>
            )}
            {showProjCol && (
              <span
                className={`min-w-[48px] text-right whitespace-nowrap ${
                  isLive
                    ? "ml-[12px] text-[16.5px] font-semibold text-text-primary"
                    : showMissingPregameProjDash
                      ? "text-[16px] font-semibold text-text-muted"
                      : "text-[16px] font-semibold text-text-secondary"
                }`}
                data-testid="proj-score-home"
              >
                {showMissingPregameProjDash
                  ? "—"
                  : formatGameCardProjection(card.projected_home, card.sport)}
              </span>
            )}
            {showPregameCol && (
              <span
                className={`min-w-[48px] text-right whitespace-nowrap text-[14px] font-normal text-text-muted ${
                  hasScoreOrSets ? "ml-[14px]" : ""
                }`}
              >
                {formatBoundedWholePct(card.pregame_home_pct)}
              </span>
            )}
            <span
              className={`ml-[14px] ${primaryColWidthClass} text-right whitespace-nowrap ${
                isDone
                  ? homeWon
                    ? "text-[18px] font-extrabold text-text-primary"
                    : finishedLevelDraw
                      ? "text-[18px] font-bold text-text-primary"
                      : "text-[18px] font-medium text-text-muted"
                  : isLive
                    ? `${liveNowFontClass} font-extrabold leading-none`
                    : "text-[18px] font-bold"
              }`}
              style={{
                color:
                  !isDone && (isLive ? liveTenths.home != null : homeWholePct != null)
                    ? homeChanceInk
                    : undefined,
              }}
              data-testid="primary-chance-home"
            >
              {homePrimaryDisplay}
            </span>
          </div>
        </div>
      </div>

      {/* Segmented probability bar before & during a game; NEVER rendered after a game (Ruling 200-B & 204-C: bar tick carries pregame chance, no grey line on cards) */}
      {barShares && (
        <div className="relative mt-2.5" data-testid="compact-probability-bar">
          <div
            className={`flex h-1.5 overflow-hidden rounded-full ${
              barShares.awayWithheld
                ? "justify-end bg-surface-border/40"
                : barShares.homeWithheld
                  ? "justify-start bg-surface-border/40"
                  : "gap-[2px]"
            }`}
          >
            {!barShares.awayWithheld && (
              <div
                className="h-full rounded-l-full"
                style={{ width: `${barShares.away}%`, backgroundColor: awayInk }}
              />
            )}
            {barShares.draw != null && (
              <div
                className="h-full bg-text-muted/45"
                style={{ width: `${barShares.draw}%` }}
              />
            )}
            {!barShares.homeWithheld && (
              <div
                className="h-full rounded-r-full"
                style={{ width: `${barShares.home}%`, backgroundColor: homeInk }}
              />
            )}
          </div>
          {livePregameAwayTickPct != null &&
            !barShares.awayWithheld &&
            !barShares.homeWithheld &&
            barShares.draw == null && (
              <span
                aria-hidden="true"
                data-testid="pregame-bar-tick"
                style={{ left: `${livePregameAwayTickPct}%` }}
                className="pointer-events-none absolute top-1/2 h-2.5 w-[1.5px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-text-primary/70"
              />
            )}
        </div>
      )}

      {/* Rulings 199, 200-B, 213-A & 214-A1: single non-wrapping quiet grey line under the bar during a game, with each team's numbers in its team colour */}
      {livePregameLine && (
        <div
          ref={liveSummaryRef}
          className="mt-1.5 overflow-hidden whitespace-nowrap leading-tight tabular-nums"
          style={{
            fontSize: liveSummaryBaseRem,
            color: HEADLINE_STYLE_199.liveSummaryQuietInk,
          }}
          data-testid="live-pregame-summary-line"
        >
          <span className="font-medium">Pregame</span>
          {"  "}
          {livePregameLine.namedText != null && (
            <span
              className="font-semibold"
              style={{ color: sideSummaryInk(livePregameLine.namedSide) }}
              data-testid="live-pregame-named"
            >
              {livePregameLine.namedText}
            </span>
          )}
          {livePregameLine.firstProjText != null &&
            livePregameLine.secondProjText != null && (
              <>
                <span>
                  {livePregameLine.namedText != null ? " · projected " : "projected "}
                </span>
                <span
                  className="font-semibold"
                  style={{ color: sideSummaryInk(livePregameLine.firstProjSide) }}
                  data-testid="live-pregame-proj-first"
                >
                  {livePregameLine.firstProjText}
                </span>
                <span>–</span>
                <span
                  className="font-semibold"
                  style={{ color: sideSummaryInk(livePregameLine.secondProjSide) }}
                  data-testid="live-pregame-proj-second"
                >
                  {livePregameLine.secondProjText}
                </span>
              </>
            )}
        </div>
      )}

      {/* 191-A Discover chart panel during & after a game (Ruling 201 fitted vertical scale on 2-way games) */}
      {canRenderChartPanel && (
        <DiscoverWinChancePanel
          cardId={card.id}
          points={chartPoints}
          strokeColor={homeInk}
          awayStrokeColor={awayInk}
          teamLabel={homeShort}
          pregamePct={card.pregame_home_pct as number}
          endPctLabel={chartEndLabel}
          endHeader={isDone ? "Final" : "Now"}
          fitScale={!drawSport}
        />
      )}

      {/* 190-C Discover single-game reason line (omitted completely if filler) */}
      {discoverReason && (
        <p
          className="mt-2.5 border-t border-surface-border pt-2 text-xs leading-relaxed text-text-secondary"
          data-testid="discover-game-reason-line"
        >
          {discoverReason}
        </p>
      )}
    </Link>
  );
}
