// Showdown, the ten-slider version (#14919). Pure functions: no React, no
// network, no storage.
//
// THE RULES, as proposed in the design session of Sun Dec 6 and to be played
// side by side with today's game before the owner chooses one:
//   • Ten sliders, one phone, read aloud. No clock.
//   • Every miss (the distance from the world's number) goes into a player's
//     average. The lowest average wins, as in golf.
//   • Pure Luck plays too, drawing a plain random integer from 0 to 100 on each
//     slider card without reading the card's answer (Ruling 742 / #15315 Step 4).
//   • After every card: everyone's average, Pure Luck's, and each seat's chance
//     to win. Those four things are what the owner ruled the group game keeps.
//
// THE CHANCE TO WIN HERE IS A PROTOTYPE'S ESTIMATE. It plays the remaining cards
// many times over, drawing each player's coming misses from the misses they
// have made so far (blended with a plain starting guess while they have made
// few) and Pure Luck's from a plain 0–100 draw against coming card answers. The daily
// game's `winChance.ts` is the considered one; if this version of Showdown is
// the one kept, it moves onto that.

import { COIN_NAME } from "./engine";
import { dealUnplayedFirst } from "./rodeo";

export const SHOWDOWN_CARDS = 10;
/** The same name the daily game gives its coin, so the two never drift. */
export const PURE_LUCK = COIN_NAME;
export const PURE_LUCK_GUESS = 50;
export const MAX_PLAYERS = 6;
export const MAX_NAME_LENGTH = 12;

/** What a person with no record yet is assumed to miss by, card to card. */
const STARTING_MISSES = [4, 7, 9, 11, 13, 16, 19, 23, 28, 34];
/** How many cards of a player's own it takes to outweigh the starting guess. */
const STARTING_WEIGHT = 3;

export interface Seat {
  name: string;
  /** One miss per card played so far. */
  misses: number[];
  isLuck: boolean;
}

export function averageMiss(misses: number[]): number | null {
  if (misses.length === 0) return null;
  return misses.reduce((sum, m) => sum + m, 0) / misses.length;
}

export interface Standing {
  seat: number;
  name: string;
  isLuck: boolean;
  average: number | null;
  last: number | null;
}

/** Lowest average first. Seats with no cards yet, and ties, keep the order they sat down in. */
export function standingsByAverage(seats: Seat[]): Standing[] {
  return seats
    .map((s, seat) => ({
      seat,
      name: s.name,
      isLuck: s.isLuck,
      average: averageMiss(s.misses),
      last: s.misses.length > 0 ? s.misses[s.misses.length - 1] : null,
    }))
    .sort((a, b) => {
      if (a.average === null || b.average === null) return a.seat - b.seat;
      return a.average - b.average || a.seat - b.seat;
    });
}

/** Everyone holding the lowest average once the cards are done. More than one name is a tie. */
export function winners(seats: Seat[]): string[] {
  const averages = seats.map((s) => averageMiss(s.misses));
  const played = averages.filter((a): a is number => a !== null);
  if (played.length === 0) return [];
  const best = Math.min(...played);
  return seats.filter((_, i) => averages[i] !== null && Math.abs((averages[i] as number) - best) < 1e-9).map((s) => s.name);
}

/**
 * The cards for one round: the ones this table has not been dealt come first,
 * so "ten new cards" is true for as long as the bank has ten it has not shown.
 * `random` is injected so a test can fix it.
 */
export function dealRound(bankIds: string[], seenIds: string[], random: () => number = Math.random): number[] {
  return dealUnplayedFirst(bankIds, seenIds, random).slice(0, SHOWDOWN_CARDS);
}

/** How many cards of the bank this table has not been dealt yet. */
export function unseenCount(bankIds: string[], seenIds: string[]): number {
  const seen = new Set(seenIds);
  return bankIds.filter((id) => !seen.has(id)).length;
}

/** What saying 50% costs on each card of a bank (retained for cross-client #14919 parity fixture). */
export function luckPool(answers: number[]): number[] {
  return answers.map((a) => Math.abs(PURE_LUCK_GUESS - a));
}

/** Ruling 742 plain draw: one integer in [0, 100], never reading any card's answer. */
export function drawPureLuckGuess(random: () => number = Math.random): number {
  return Math.max(0, Math.min(100, Math.floor(random() * 101)));
}

/** Draw Pure Luck's guesses for a full round up front without reading card answers. */
export function drawPureLuckRound(count = SHOWDOWN_CARDS, random: () => number = Math.random): number[] {
  return Array.from({ length: count }, () => drawPureLuckGuess(random));
}

function simulateWinChances(
  seats: Seat[],
  remaining: number,
  nextLuckMiss: () => number,
  random: () => number,
  rounds: number,
): number[] {
  const wins = seats.map(() => 0);
  const pick = (list: number[]) => list[Math.min(list.length - 1, Math.floor(random() * list.length))];
  const totals = seats.map((s) => s.misses.reduce((sum, m) => sum + m, 0));
  const plays = remaining === 0 ? 1 : rounds;
  for (let round = 0; round < plays; round += 1) {
    let best = Infinity;
    let leaders: number[] = [];
    for (let seat = 0; seat < seats.length; seat += 1) {
      let total = totals[seat];
      const own = seats[seat].misses;
      for (let card = 0; card < remaining; card += 1) {
        if (seats[seat].isLuck) total += nextLuckMiss();
        else if (own.length === 0 || random() < STARTING_WEIGHT / (STARTING_WEIGHT + own.length)) total += pick(STARTING_MISSES);
        else total += pick(own);
      }
      if (total < best - 1e-9) {
        best = total;
        leaders = [seat];
      } else if (Math.abs(total - best) < 1e-9) {
        leaders.push(seat);
      }
    }
    for (const seat of leaders) wins[seat] += 1 / leaders.length;
  }
  return wins.map((w) => (w / plays) * 100);
}

/**
 * Each seat's chance, in percent, of finishing with the lowest total miss
 * using a precomputed Pure Luck miss pool (#14919 parity).
 */
export function winChances(
  seats: Seat[],
  remaining: number,
  pool: number[],
  random: () => number = Math.random,
  rounds = 4000,
): number[] {
  return simulateWinChances(
    seats,
    remaining,
    () => (pool.length > 0 ? pool[Math.min(pool.length - 1, Math.floor(random() * pool.length))] : 25),
    random,
    rounds,
  );
}

/**
 * Each seat's chance, in percent, of finishing with the lowest total miss when
 * Pure Luck's coming cards each take a plain 0–100 draw against `answers`
 * (#15315 Step 4 / Ruling 742).
 */
export function winChancesPlainDraw(
  seats: Seat[],
  remaining: number,
  answers: number[],
  random: () => number = Math.random,
  rounds = 4000,
): number[] {
  return simulateWinChances(
    seats,
    remaining,
    () => {
      const answer =
        answers.length > 0
          ? answers[Math.min(answers.length - 1, Math.floor(random() * answers.length))]
          : PURE_LUCK_GUESS;
      return Math.abs(drawPureLuckGuess(random) - answer);
    },
    random,
    rounds,
  );
}

/** While cards remain nobody is shown 0% or 100%: nothing is settled until it is. */
export function shownChance(percent: number, cardsRemain: boolean): number {
  const rounded = Math.round(percent);
  return cardsRemain ? Math.min(99, Math.max(1, rounded)) : rounded;
}

/** A typed name, trimmed and cut to length, or the seat's plain name when left empty. */
export function seatName(typed: string, seat: number): string {
  const trimmed = typed.trim().slice(0, MAX_NAME_LENGTH).trim();
  return trimmed.length > 0 ? trimmed : `Player ${seat + 1}`;
}
