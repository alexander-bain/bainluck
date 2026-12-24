/**
 * Pure value-model types and semantic colour constants for the unified
 * Direction 199 game page headline (`EventPageHeadline199`), mirroring iOS
 * `HeadlineStyleTable199.swift` without pulling prop-grading modules into the
 * headline component's import graph.
 */

import { awayIsTheComplement } from "@/lib/drawPricedWinner";
import { SLATE_TEAM_FALLBACK } from "@/lib/teamColors";

export type HeadlinePhase199 = "before" | "during" | "after";

export type HeadlineColumnRole199 =
  | "setScore"
  | "gamePoints"
  | "score"
  | "projected"
  | "chance"
  | "now"
  | "pregame"
  | "finalResult";

export interface HeadlineColumnSpec199 {
  role: HeadlineColumnRole199;
  header: string;
  setIndex?: number;
}

export type HeadlineRowRole199 = "away" | "home" | "draw";

export interface HeadlineCompetitorRow199 {
  role: HeadlineRowRole199;
  fullName: string;
  opponentFullName: string;
  shortName: string;
  record: string | null;
  cells: string[];
  rawProbability: number | null;
  won: boolean | null;
  emphasizedColumns: number[];
  abbreviation: string | null;
  opponentAbbreviation: string | null;
}

export type HeadlineBottomBar199 =
  | {
      kind: "twoWay";
      awayShare: number;
      homeShare: number;
      pregameAwayMarker: number | null;
    }
  | {
      kind: "threeWay";
      homeShare: number;
      drawShare: number;
      awayShare: number;
    };

export interface HeadlineLivePregameSummary199 {
  leadWord: "Pregame";
  bodyText: string;
  fullText: string;
  namedText?: string | null;
  namedSide?: HeadlineRowRole199 | null;
  firstProjText?: string | null;
  firstProjSide?: "home" | "away" | null;
  secondProjText?: string | null;
  secondProjSide?: "home" | "away" | null;
}

export interface HeadlineModel199 {
  eventId: number;
  sportKey: string;
  phase: HeadlinePhase199;
  leagueLabel: string;
  plainMetaText: string | null;
  startTimeText: string | null;
  broadcastText: string | null;
  liveBadgeText: string | null;
  isStoppedOrNoResult: boolean;
  columns: HeadlineColumnSpec199[];
  hasAnyColumnValue: boolean;
  rows: HeadlineCompetitorRow199[];
  /**
   * #9470 — true when the printed chances are the game's win market's and not the
   * event's own number, whose reading time then says nothing about them.
   */
  chancesFromWinMarket?: boolean;
  bottomBar: HeadlineBottomBar199 | null;
  livePregameSummary: HeadlineLivePregameSummary199 | null;
  scoreUnavailableNotice?: string | null;
  projectedMissingNotice?: string | null;
  colors: {
    away: string;
    home: string;
    drawText: string;
    drawBar: string;
  };
}

/** Semantic colours matching `HeadlineStyleTable199` on iOS. */
export const HEADLINE_STYLE_199 = {
  quietInk: "#526071",
  liveSummaryQuietInk: "#8B98A9", // quiet neutral label ink distinct from #475569 slate team text
  slateTeamTextInk: "#475569", // slate-600 — readable & distinct from liveSummaryQuietInk on grey-fallback pairs
  primaryInk: "#0F172A",
  loserOpacity: 0.65,
  winnerTickInk: "#178F4D",
  drawTextInk: "#94A3B8", // slate-400 — visibly lighter than #64748B slate-500 team fallback
  drawBarInk: "#CBD5E1", // slate-300 — visibly lighter than #64748B slate-500 bar segment
  livePillBg: "#DC2626",
  defaultAwayHex: SLATE_TEAM_FALLBACK, // #64748B
  defaultHomeHex: "#2563EB", // blue-600
} as const;

export const NO_PROBABILITY_YET_250A = "No probability yet";
export const NO_RECENT_PROBABILITY_250A = "No recent probability";
export const NO_PROJECTED_FINAL_YET_815A =
  "No projected final yet. It arrives when a spread and total are posted, usually the day before.";
export const NO_PROJECTED_FINAL_YET_SOCCER_CALL386 =
  "No projected final yet. It arrives when a spread and total are posted.";

export function noProjectedFinalNotice815A(
  sportKey: string | null | undefined,
): string {
  const lower = (sportKey ?? "").trim().toLowerCase();
  if (lower === "soccer" || lower.startsWith("soccer_")) {
    return NO_PROJECTED_FINAL_YET_SOCCER_CALL386;
  }
  return NO_PROJECTED_FINAL_YET_815A;
}

export function isUnavailableProbabilityCellText250A(text: string): boolean {
  return text === NO_PROBABILITY_YET_250A || text === NO_RECENT_PROBABILITY_250A;
}

export interface WithheldAwayEventInput250A {
  sport?: string | null;
  status?: string | null;
  commence_time?: string | null;
  prematch_odds?: {
    away_probability?: number | null;
    home_probability?: number | null;
    draw_probability?: number | null;
  } | null;
  opening_odds?: {
    away_probability?: number | null;
    home_probability?: number | null;
    draw_probability?: number | null;
  } | null;
  history?: Array<{
    away_probability?: number | null;
    home_probability?: number | null;
    draw_probability?: number | null;
  }> | null;
}

function isUsableProb250A(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v) && v > 0 && v < 1;
}

function pairHasNonComplementAway250A(
  away: unknown,
  home: unknown,
  draw: unknown,
  sport: string | null | undefined,
): boolean {
  if (isUsableProb250A(draw)) return true;
  if (!isUsableProb250A(away) || !isUsableProb250A(home)) return false;
  return !awayIsTheComplement(away, home, sport);
}

function hasPriorAwayProbability250A(event: WithheldAwayEventInput250A): boolean {
  const pre = event.prematch_odds;
  if (pre && pairHasNonComplementAway250A(pre.away_probability, pre.home_probability, pre.draw_probability, event.sport)) {
    return true;
  }
  const open = event.opening_odds;
  if (open && pairHasNonComplementAway250A(open.away_probability, open.home_probability, open.draw_probability, event.sport)) {
    return true;
  }
  const hist = event.history;
  if (Array.isArray(hist)) {
    for (const pt of hist) {
      if (pt && pairHasNonComplementAway250A(pt.away_probability, pt.home_probability, pt.draw_probability, event.sport)) {
        return true;
      }
    }
  }
  return false;
}

/**
 * Ruling 250: A — when a draw-priced game prints a real home probability without
 * a draw probability, the away cell may not stay blank: print "No probability yet"
 * before the match has started or held an away reading, and "No recent probability"
 * after.
 */
export function resolveWithheldAwayCellLabel250A(
  event: WithheldAwayEventInput250A,
  phase: HeadlinePhase199,
  nowMs: number,
): string {
  const commenceMs = event.commence_time ? Date.parse(event.commence_time) : Number.NaN;
  const started =
    phase === "during" ||
    event.status === "live" ||
    (Number.isFinite(commenceMs) && commenceMs <= nowMs);
  return started || hasPriorAwayProbability250A(event)
    ? NO_RECENT_PROBABILITY_250A
    : NO_PROBABILITY_YET_250A;
}
