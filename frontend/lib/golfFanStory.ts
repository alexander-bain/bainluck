/**
 * Pure fan-story selectors for /golf/[slug] Wave 2 (#16771).
 *
 * Keeps pre-tournament Favorites & Sleepers, during-play Surprises vs.
 * Expectations, and Rounds 1–2 Cut Sweat logic pure and unit-testable with zero
 * fabricated baselines (missing fields always stay `null`).
 */

import type { GolfCutLine, GolfGolfer, GolfLiveState } from "@/lib/types";

export interface PreTournamentBoard {
  favorites: GolfGolfer[];
  sleepers: GolfGolfer[];
}

export interface ExpectationSurprises {
  risers: GolfGolfer[];
  fallers: GolfGolfer[];
}

export interface CutSweatCandidate {
  golfer: GolfGolfer;
  makeCutProb: number; // fraction in [0, 1]
}

export interface CutSweatBoard {
  favoritesInDanger: CutSweatCandidate[];
  bubbleGrinders: CutSweatCandidate[];
}

function preWinPct(golfer: GolfGolfer): number | null {
  if (golfer.pre_tournament_win_prob != null && Number.isFinite(golfer.pre_tournament_win_prob)) {
    return golfer.pre_tournament_win_prob;
  }
  const prob = golfer.probability as number | null | undefined;
  if (prob != null && Number.isFinite(prob)) {
    return Math.round(prob * 1000) / 10;
  }
  return null;
}

function makeCutFraction(golfer: GolfGolfer): number | null {
  const raw = golfer.finish_probabilities?.make_cut;
  if (raw != null && Number.isFinite(raw) && raw >= 0 && raw <= 1) {
    return raw;
  }
  const pct = golfer.make_cut_prob;
  if (pct != null && Number.isFinite(pct) && pct >= 0 && pct <= 100) {
    return pct / 100;
  }
  return null;
}

export function selectPreTournamentBoard(
  golfers: ReadonlyArray<GolfGolfer>,
): PreTournamentBoard {
  const priced = golfers
    .map((golfer) => ({ golfer, pct: preWinPct(golfer) }))
    .filter((item): item is { golfer: GolfGolfer; pct: number } => item.pct != null && item.pct > 0)
    .sort((a, b) => b.pct - a.pct || a.golfer.name.localeCompare(b.golfer.name));

  const favorites = priced.slice(0, 4).map((item) => item.golfer);
  const favNames = new Set(favorites.map((g) => g.name));
  const sleepers = priced
    .slice(4)
    .filter((item) => !favNames.has(item.golfer.name) && item.pct >= 0.5 && item.pct <= 8.0)
    .slice(0, 4)
    .map((item) => item.golfer);

  return { favorites, sleepers };
}

export function selectExpectationSurprises(
  golfers: ReadonlyArray<GolfGolfer>,
  liveState: GolfLiveState,
  minAbsPts = 3.0,
): ExpectationSurprises {
  if (liveState !== "in_play" && liveState !== "delayed") {
    return { risers: [], fallers: [] };
  }
  const withDelta = golfers.filter(
    (g) => g.vs_expectation_pts != null && Number.isFinite(g.vs_expectation_pts),
  );
  const risers = withDelta
    .filter((g) => (g.vs_expectation_pts as number) >= minAbsPts)
    .sort(
      (a, b) =>
        (b.vs_expectation_pts as number) - (a.vs_expectation_pts as number) ||
        a.name.localeCompare(b.name),
    )
    .slice(0, 3);
  const fallers = withDelta
    .filter((g) => (g.vs_expectation_pts as number) <= -minAbsPts)
    .sort(
      (a, b) =>
        (a.vs_expectation_pts as number) - (b.vs_expectation_pts as number) ||
        a.name.localeCompare(b.name),
    )
    .slice(0, 3);

  return { risers, fallers };
}

export function selectCutSweat(
  golfers: ReadonlyArray<GolfGolfer>,
  liveState: GolfLiveState,
  currentRound: number | null | undefined,
  cutLine: GolfCutLine | null | undefined,
): CutSweatBoard | null {
  if (liveState !== "in_play" && liveState !== "delayed") return null;
  if (currentRound !== 1 && currentRound !== 2) return null;
  if (cutLine?.cut_line_status === "final") return null;

  const dangerPool: CutSweatCandidate[] = [];
  const bubblePool: CutSweatCandidate[] = [];

  for (const golfer of golfers) {
    if (golfer.is_cut === true) continue;
    const mc = makeCutFraction(golfer);
    if (mc == null) continue;
    const isStar =
      (golfer.pre_tournament_win_prob != null && golfer.pre_tournament_win_prob >= 2.5) ||
      (golfer.pre_tournament_rank != null && golfer.pre_tournament_rank <= 15);
    if (isStar && mc < 0.65) {
      dangerPool.push({ golfer, makeCutProb: mc });
    } else if (mc >= 0.25 && mc <= 0.75) {
      bubblePool.push({ golfer, makeCutProb: mc });
    }
  }

  dangerPool.sort((a, b) => {
    if (a.makeCutProb !== b.makeCutProb) return a.makeCutProb - b.makeCutProb;
    const aPre = a.golfer.pre_tournament_win_prob ?? -1;
    const bPre = b.golfer.pre_tournament_win_prob ?? -1;
    if (bPre !== aPre) return bPre - aPre;
    return a.golfer.name.localeCompare(b.golfer.name);
  });

  bubblePool.sort((a, b) => {
    const aDist = Math.abs(a.makeCutProb - 0.5);
    const bDist = Math.abs(b.makeCutProb - 0.5);
    if (aDist !== bDist) return aDist - bDist;
    const aPre = a.golfer.pre_tournament_win_prob ?? -1;
    const bPre = b.golfer.pre_tournament_win_prob ?? -1;
    if (bPre !== aPre) return bPre - aPre;
    return a.golfer.name.localeCompare(b.golfer.name);
  });

  const favoritesInDanger = dangerPool.slice(0, 4);
  const bubbleGrinders = bubblePool.slice(0, 4);

  if (favoritesInDanger.length === 0 && bubbleGrinders.length === 0) {
    return null;
  }
  return { favoritesInDanger, bubbleGrinders };
}
