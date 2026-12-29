/**
 * Deterministic fan-drama ranker for golf tournament props (#16771).
 *
 * Pure module: no I/O, no clock, no hardcoded tournament names. Orders
 * `related_futures` by competitive closeness (demoting >95% / <5% foregone
 * conclusions and unpriced rows), phase relevance across the four tournament
 * stages, recent probability movement, and top-contender salience.
 */

import { RELATED_FALLBACK, RELATED_SECTIONS } from "@/lib/golfRelatedSections";
import type {
  GolfCutLine,
  GolfGolfer,
  GolfLiveState,
  GolfRelatedFutureMarket,
} from "@/lib/types";

export interface RankedGolfProp {
  market: GolfRelatedFutureMarket;
  sectionId: string;
  sectionLabel: string;
  leadOutcomeName: string;
  leadProb: number;
  maxAbsMove: number;
  isBinary: boolean;
  isForegone: boolean;
  isResolved: boolean;
  score: number;
}

export interface RankGolfPropsOptions {
  liveState: GolfLiveState;
  currentRound?: number | null;
  cutLine?: GolfCutLine | null;
  golfers?: ReadonlyArray<GolfGolfer>;
}

const MATCHUP_RE = /\b(?:vs\.?|head[\s-]?to[\s-]?head|h2h|matchup)\b/i;
const ROUND_NUM_RE = /\b(?:round\s*([1-4])|r([1-4])\b|(first|second|third|fourth|final)\s+round)\b/i;
const WORD_TO_ROUND: Record<string, number> = {
  first: 1,
  second: 2,
  third: 3,
  fourth: 4,
  final: 4,
};
const MAKE_CUT_RE = /\b(?:make|miss(?:ed)?)\s+(?:the\s+)?cut\b/i;
const PLAYOFF_RE = /\b(?:playoff|sudden\s+death)\b/i;
const WINNING_SCORE_RE = /\b(?:winning\s+score|margin\s+of\s+victory|wire[\s-]?to[\s-]?wire)\b/i;
const LOW_ROUND_RE = /\b(?:best\s+round|lowest\s+round|low(?:est)?\s+score)\b/i;
const LEADER_RE = /\bleader\b/i;

const SECTION_LABELS: Record<string, string> = {
  matchups: "Matchup",
  round_leaders: "Round Leader",
  finish: "Finish",
  scoring: "Scoring",
  specials: "Special",
  field: "Field",
  other: "Prop",
};

function validProb(value: number | null | undefined): value is number {
  return value != null && Number.isFinite(value) && value >= 0 && value <= 1;
}

function classifyProp(marketName: string): { sectionId: string; sectionLabel: string } {
  if (MATCHUP_RE.test(marketName)) {
    return { sectionId: "matchups", sectionLabel: SECTION_LABELS.matchups };
  }
  if (ROUND_NUM_RE.test(marketName) && LEADER_RE.test(marketName)) {
    return { sectionId: "round_leaders", sectionLabel: SECTION_LABELS.round_leaders };
  }
  const matched = RELATED_SECTIONS.find((s) => s.test.test(marketName));
  const id = matched?.id ?? RELATED_FALLBACK.id;
  return { sectionId: id, sectionLabel: SECTION_LABELS[id] ?? "Prop" };
}

function mentionedRound(marketName: string): number | null {
  const m = ROUND_NUM_RE.exec(marketName);
  if (!m) return null;
  if (m[1]) return Number(m[1]);
  if (m[2]) return Number(m[2]);
  if (m[3]) return WORD_TO_ROUND[m[3].toLowerCase()] ?? null;
  return null;
}

function isBinaryMarket(outcomes: GolfRelatedFutureMarket["outcomes"]): boolean {
  if (outcomes.length !== 2) return false;
  const names = new Set(outcomes.map((o) => o.name.trim().toLowerCase()));
  return names.has("yes") && names.has("no");
}

function buildSalientNames(golfers?: ReadonlyArray<GolfGolfer>): Set<string> {
  const salient = new Set<string>();
  if (!golfers || golfers.length === 0) return salient;
  for (const g of golfers) {
    const isTopPre = g.pre_tournament_rank != null && g.pre_tournament_rank <= 10;
    const isTopCurrent = g.rank != null && g.rank <= 10;
    if (isTopPre || isTopCurrent) {
      const clean = g.name.trim().toLowerCase();
      if (clean.length >= 4) salient.add(clean);
    }
  }
  return salient;
}

function mentionsSalientGolfer(
  market: GolfRelatedFutureMarket,
  topOutcomes: GolfRelatedFutureMarket["outcomes"],
  salientNames: Set<string>,
): boolean {
  if (salientNames.size === 0) return false;
  const marketText = market.market_name.toLowerCase();
  const outcomeTexts = topOutcomes.slice(0, 2).map((o) => o.name.trim().toLowerCase());
  for (const name of Array.from(salientNames)) {
    if (marketText.includes(name)) return true;
    for (const oText of outcomeTexts) {
      if (oText === name || oText.includes(name)) return true;
    }
  }
  return false;
}

function phaseScore(
  marketName: string,
  sectionId: string,
  liveState: GolfLiveState,
  currentRound: number | null | undefined,
): number {
  const propRound = mentionedRound(marketName);
  const isCut = MAKE_CUT_RE.test(marketName);
  const isPlayoff = PLAYOFF_RE.test(marketName);
  const isWinningScore = WINNING_SCORE_RE.test(marketName);
  const isLowRound = LOW_ROUND_RE.test(marketName);
  const isLeader = LEADER_RE.test(marketName);

  if (liveState === "pre_tournament") {
    if (propRound === 1 && isLeader) return 22;
    if (isCut) return 18;
    if (sectionId === "matchups") return 16;
    if (sectionId === "specials") return 14;
    if (sectionId === "finish") return 12;
    if (isWinningScore) return 10;
    return 4;
  }

  if (liveState === "settled") {
    if (isPlayoff || isWinningScore) return 8;
    if (sectionId === "specials") return 6;
    return 2;
  }

  // Live or delayed play
  const rd = currentRound ?? 1;
  if (rd <= 2) {
    if (propRound != null && propRound < rd) return -15;
    if (propRound === rd && isLeader) return 22;
    if (isCut) return 22;
    if (sectionId === "matchups") return 16;
    if (sectionId === "specials") return 14;
    if (sectionId === "scoring" || isLowRound) return 12;
    if (sectionId === "finish") return 10;
    return 4;
  }

  // Rounds 3–4 (moving day & final-round drama)
  if (propRound != null && propRound <= 2) return -20;
  if (isCut) return -20;
  if (isPlayoff) return 24;
  if (isWinningScore) return 22;
  if (isLeader && (propRound === rd || propRound === 4)) return 20;
  if (isLowRound) return 18;
  if (sectionId === "matchups") return 15;
  if (sectionId === "specials") return 12;
  if (sectionId === "finish") return 10;
  return 4;
}

function isExplicitlyResolvedProp(
  market: GolfRelatedFutureMarket,
  priced: GolfRelatedFutureMarket["outcomes"],
): boolean {
  if (priced.length < 2) return false;
  const allOutcomes = market.outcomes ?? [];
  if (allOutcomes.length < 2) return false;
  // Require actual graded settlement flags on every outcome — prices alone
  // (even 0.999/0.001 or 1.0/0.0) never prove a market is settled.
  if (!allOutcomes.every((o) => typeof o.is_winner === "boolean")) {
    return false;
  }
  const winners = allOutcomes.filter((o) => o.is_winner === true);
  return winners.length === 1;
}

function isExpiredOrInactiveProp(
  market: GolfRelatedFutureMarket,
  marketName: string,
  priced: GolfRelatedFutureMarket["outcomes"],
  options: RankGolfPropsOptions,
): boolean {
  const { liveState, currentRound, cutLine } = options;

  // On a settled tournament, never display unresolved mid-tournament open props
  // as active live percentages (only confirmed graded outcomes pass).
  if (liveState === "settled") {
    return !isExplicitlyResolvedProp(market, priced);
  }

  if (liveState === "in_play" || liveState === "delayed") {
    const propRound = mentionedRound(marketName);
    // Filter out past-round props once play has moved to a later round.
    if (currentRound != null && propRound != null && propRound < currentRound) {
      return true;
    }
    // Filter out Make/Miss Cut props once the cut is official or in Rounds 3–4.
    if (
      MAKE_CUT_RE.test(marketName) &&
      ((currentRound != null && currentRound >= 3) || cutLine?.cut_line_status === "final")
    ) {
      return true;
    }
  }

  return false;
}

export function rankGolfProps(
  markets: ReadonlyArray<GolfRelatedFutureMarket> | null | undefined,
  options: RankGolfPropsOptions,
): RankedGolfProp[] {
  if (!markets || markets.length === 0) return [];
  const salientNames = buildSalientNames(options.golfers);
  const ranked: RankedGolfProp[] = [];

  for (const market of markets) {
    const priced = (market.outcomes ?? []).filter((o) => validProb(o.probability));
    if (priced.length === 0) continue;
    if (isExpiredOrInactiveProp(market, market.market_name || "", priced, options)) {
      continue;
    }

    const binary = isBinaryMarket(priced);
    const resolved = isExplicitlyResolvedProp(market, priced);
    const sorted = [...priced].sort((a, b) => (b.probability as number) - (a.probability as number));
    const winningOutcome = resolved
      ? priced.find((o) => o.is_winner === true)
      : undefined;
    const leadOutcome = winningOutcome
      ? winningOutcome
      : binary
        ? (priced.find((o) => o.name.trim().toLowerCase() === "yes") ?? sorted[0])
        : sorted[0];
    const leadProb = leadOutcome.probability as number;

    let competitiveness = 0;
    let isForegone = false;
    if (options.liveState === "settled" && resolved) {
      competitiveness = 35;
      isForegone = false;
    } else if (binary) {
      isForegone = leadProb >= 0.95 || leadProb <= 0.05;
      competitiveness = 50 * (1 - Math.abs(leadProb - 0.5) * 2);
    } else {
      isForegone = leadProb >= 0.95;
      const runnerProb = sorted.length > 1 ? (sorted[1].probability as number) : 0;
      const gap = Math.max(0, leadProb - runnerProb);
      if (leadProb >= 0.12 && leadProb <= 0.7) {
        competitiveness = 50 - gap * 35;
      } else if (leadProb < 0.12) {
        competitiveness = 28 + leadProb * 100 - gap * 20;
      } else {
        competitiveness = Math.max(0, 50 * (1 - (leadProb - 0.5) * 2));
      }
    }
    competitiveness = Math.max(0, Math.min(50, competitiveness));
    if (isForegone) {
      competitiveness -= 40;
    }

    const { sectionId, sectionLabel } = classifyProp(market.market_name || "");
    const phase = phaseScore(
      market.market_name || "",
      sectionId,
      options.liveState,
      options.currentRound,
    );

    let maxAbsMove = 0;
    for (const o of priced) {
      if (o.probability_change_24h != null && Number.isFinite(o.probability_change_24h)) {
        maxAbsMove = Math.max(maxAbsMove, Math.abs(o.probability_change_24h));
      }
    }
    const moveScore = Math.min(15, maxAbsMove * 150);
    const salienceScore = mentionsSalientGolfer(market, sorted, salientNames) ? 10 : 0;
    const totalScore = Math.round((competitiveness + phase + moveScore + salienceScore) * 100) / 100;

    ranked.push({
      market,
      sectionId,
      sectionLabel,
      leadOutcomeName: leadOutcome.name,
      leadProb,
      maxAbsMove,
      isBinary: binary,
      isForegone,
      isResolved: resolved,
      score: totalScore,
    });
  }

  ranked.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    if (b.maxAbsMove !== a.maxAbsMove) return b.maxAbsMove - a.maxAbsMove;
    const nameCmp = a.market.market_name.localeCompare(b.market.market_name);
    if (nameCmp !== 0) return nameCmp;
    return a.market.market_id - b.market.market_id;
  });

  return ranked;
}

export function selectTopGolfProps(
  markets: ReadonlyArray<GolfRelatedFutureMarket> | null | undefined,
  options: RankGolfPropsOptions,
  limit = 6,
): RankedGolfProp[] {
  const ranked = rankGolfProps(markets, options);
  const competitive = ranked.filter((item) => !item.isForegone);
  const pool = competitive.length > 0 ? competitive : ranked;
  return pool.slice(0, Math.max(0, limit));
}
