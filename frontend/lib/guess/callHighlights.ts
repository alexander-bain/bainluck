// Pure, deterministic "Your Call Sheet" highlights across all 15 Daily cards (#15273).
//
// Extends `surprise.ts` beyond the 5-card tap-only checkpoint to cover Round 2/3
// probability slider cards (`chance`, `count`, `duo`) alongside tap cards (`side`,
// `versus`, `four`, `leader`). Zero DOM, zero storage, zero re-rounding of served
// probabilities, and zero "question" wording in player-facing strings.

import {
  fullGuess,
  fullPoints,
  guessLabel,
  isTap,
  isValidGuess,
  missFor,
  pointsFor,
} from "./engine";
import { questionInWords } from "./oneQuestion";
import { tapGap } from "./surprise";
import type { GamePack, PackCard } from "./types";

export type CallMark = "hit" | "close" | "miss";

export interface CallHighlight {
  index: number;
  card: PackCard;
  pick: number;
  points: number;
  maxPoints: number;
  /** Tap margin (points out of 100) for taps, or miss in card units for sliders. */
  gap: number;
  yourCallLabel: string;
  worldLabel: string;
  kind: "sharpest" | "twist";
  summaryLine: string;
}

export interface CallSheetSummary {
  sharpestCall: CallHighlight | null;
  biggestTwist: CallHighlight | null;
  marks: CallMark[];
  /** Best single-card highlight that supports a direct 1-card friend share link. */
  shareableCard: CallHighlight | null;
}

/** True when a card can be sent via single-card friend link (`/guess?day=...&card=...&ask=...`). */
export function isSingleCardShareable(card: PackCard): boolean {
  return isTap(card) || card.kind === "chance";
}

/** Visual mark per card for the spoiler-free 3x5 summary strip. */
export function callMarkFor(card: PackCard, pick: number | null): CallMark {
  if (!isValidGuess(card, pick)) return "miss";
  if (isTap(card)) {
    return pick === fullGuess(card) ? "hit" : "miss";
  }
  const pts = pointsFor(card, pick);
  if (pts >= 12) return "hit";
  if (pts >= 8) return "close";
  return "miss";
}

function buildSummaryLine(card: PackCard, pick: number, kind: "sharpest" | "twist"): string {
  const right = fullGuess(card);
  if (isTap(card)) {
    if (pick === right) {
      return kind === "sharpest" ? "Nailed it" : "Tough close call";
    }
    return "Plot twist";
  }
  const miss = missFor(card, pick);
  if (miss === 0) return "Dead on";
  return `Off by ${miss}`;
}

function toHighlight(
  card: PackCard,
  index: number,
  pick: number,
  kind: "sharpest" | "twist",
): CallHighlight {
  const right = fullGuess(card);
  const gap = isTap(card) ? tapGap(card, pick) : missFor(card, pick);
  return {
    index,
    card,
    pick,
    points: pointsFor(card, pick),
    maxPoints: fullPoints(card),
    gap,
    yourCallLabel: guessLabel(card, pick),
    worldLabel: guessLabel(card, right),
    kind,
    summaryLine: buildSummaryLine(card, pick, kind),
  };
}

/**
 * The message with one card. It does not say what the player picked: the card offered first is one
 * they missed, so on a card with two answers their pick would give the right one away.
 */
export function highlightShareText(card: PackCard): string {
  return `${questionInWords(card)} I made my call. What's yours?`;
}

interface Candidate {
  index: number;
  card: PackCard;
  pick: number;
  points: number;
  maxPoints: number;
  ratio: number;
  isMissed: boolean;
  gap: number;
}

/**
 * Compute `sharpestCall`, `biggestTwist`, the spoiler-free `marks` strip, and
 * the default `shareableCard` across all cards in `pack`.
 */
export function buildCallSheet(
  pack: GamePack,
  guesses: readonly (number | null)[],
): CallSheetSummary {
  const marks: CallMark[] = [];
  const candidates: Candidate[] = [];

  for (let index = 0; index < pack.cards.length; index += 1) {
    const card = pack.cards[index];
    const pick = guesses[index] ?? null;
    marks.push(callMarkFor(card, pick));
    if (!card || !isValidGuess(card, pick)) continue;

    const maxPoints = Math.max(1, fullPoints(card));
    const points = pointsFor(card, pick);
    const right = fullGuess(card);
    const isMissed = isTap(card) ? pick !== right : missFor(card, pick) > 0;
    const gap = isTap(card) ? tapGap(card, pick) : missFor(card, pick);
    candidates.push({
      index,
      card,
      pick,
      points,
      maxPoints,
      ratio: points / maxPoints,
      isMissed,
      gap,
    });
  }

  if (candidates.length === 0) {
    return {
      sharpestCall: null,
      biggestTwist: null,
      marks,
      shareableCard: null,
    };
  }

  // Sharpest call: highest ratio, then highest raw points (rewards nailed 15-pt slider/late cards),
  // then smallest margin/gap (harder call beats an obvious coin flip), then earliest index.
  let bestSharp = candidates[0];
  for (const c of candidates.slice(1)) {
    const better =
      c.ratio > bestSharp.ratio ||
      (c.ratio === bestSharp.ratio && c.points > bestSharp.points) ||
      (c.ratio === bestSharp.ratio && c.points === bestSharp.points && c.gap < bestSharp.gap);
    if (better) bestSharp = c;
  }
  const sharpestCall = toHighlight(bestSharp.card, bestSharp.index, bestSharp.pick, "sharpest");

  // Biggest twist: prefer a different card when >= 2 cards exist.
  const twistPool =
    candidates.length > 1
      ? candidates.filter((c) => c.index !== bestSharp.index)
      : candidates;
  const missedPool = twistPool.filter((c) => c.isMissed);

  let bestTwist: Candidate | null = null;
  if (missedPool.length > 0) {
    bestTwist = missedPool[0];
    for (const c of missedPool.slice(1)) {
      if (c.gap > bestTwist.gap) bestTwist = c;
    }
  } else if (twistPool.length > 0) {
    // Perfect-game fallback: toughest close call (smallest positive margin/gap).
    const tapCalls = twistPool.filter((c) => isTap(c.card) && c.gap > 0);
    const fallbackPool = tapCalls.length > 0 ? tapCalls : twistPool;
    bestTwist = fallbackPool[0];
    for (const c of fallbackPool.slice(1)) {
      if (c.gap < bestTwist.gap) bestTwist = c;
    }
  }

  const biggestTwist =
    bestTwist && (candidates.length === 1 ? false : true)
      ? toHighlight(bestTwist.card, bestTwist.index, bestTwist.pick, "twist")
      : null;

  let shareableCard: CallHighlight | null = null;
  if (biggestTwist && isSingleCardShareable(biggestTwist.card)) {
    shareableCard = biggestTwist;
  } else if (isSingleCardShareable(sharpestCall.card)) {
    shareableCard = sharpestCall;
  } else {
    const fallback = candidates.find((c) => isSingleCardShareable(c.card));
    if (fallback) {
      shareableCard = toHighlight(fallback.card, fallback.index, fallback.pick, "twist");
    }
  }

  return {
    sharpestCall,
    biggestTwist,
    marks,
    shareableCard,
  };
}
