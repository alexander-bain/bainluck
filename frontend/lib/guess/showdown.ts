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

import { COIN_NAME, seeded } from "./engine";
import { dealUnplayedFirst, type SpreadDealCard } from "./rodeo";
import { buildShrunkShowdownMissPool, type GuessSkillProfile } from "./skillProfile";

export const SHOWDOWN_CARDS = 10;
/** The same name the daily game gives its coin, so the two never drift. */
export const PURE_LUCK = COIN_NAME;
export const PURE_LUCK_GUESS = 50;
export const MAX_PLAYERS = 6;
export const MAX_NAME_LENGTH = 12;

/** What a person with no record yet is assumed to miss by, card to card. */
export const STARTING_MISSES: readonly number[] = [4, 7, 9, 11, 13, 16, 19, 23, 28, 34];
/** How many cards of a player's own it takes to outweigh the starting guess (Call 275). */
export const STARTING_WEIGHT = 18;

/** Seed string for Showdown win-chance simulations, shared across platforms (Call 284). */
export function showdownChanceSeed(roundKey: string, card: number): string {
  return `showdown:${roundKey}:${card}`;
}

/** Deterministic round identifier built from the round's dealt card IDs with token fallback. */
export function showdownRoundKey(cardIds: readonly string[], fallbackId = "round"): string {
  return cardIds.length > 0 ? cardIds.join(",") : fallbackId;
}

/** Deterministic PRNG for a given Showdown round and card count (Call 284). */
export function seededShowdownChanceRandom(roundKey: string, card: number): () => number {
  return seeded(showdownChanceSeed(roundKey, card));
}

function defaultStateSeed(
  kind: string,
  seats: readonly Seat[],
  remaining: number,
  extra: readonly number[],
): string {
  const seatPart = seats.map((s) => `${s.isLuck ? "L" : "H"}:${s.misses.join(",")}`).join("|");
  return `showdown:${kind}:${remaining}:${extra.join(",")}:${seatPart}`;
}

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
 * `seenIds` carries played cards in order; the tail up to `SPREAD_DEAL_NEAR`
 * seeds `spreadDeal`'s recent cluster history so a new round never opens on
 * or immediately repeats the previous round's closing clusters (#15868).
 * `random` is injected so a test can fix it.
 */
export function dealRound(
  bank: readonly (string | SpreadDealCard)[],
  seenIds: string[],
  random: () => number = Math.random,
): number[] {
  return dealUnplayedFirst(bank, seenIds, random, undefined, seenIds).slice(0, SHOWDOWN_CARDS);
}

/** How many cards of the bank this table has not been dealt yet. */
export function unseenCount(bank: readonly (string | SpreadDealCard)[], seenIds: string[]): number {
  const seen = new Set(seenIds);
  return bank.filter((item) => !seen.has(typeof item === "string" ? item : item.id)).length;
}

/** What saying 50% costs on each card of a bank (retained for cross-client #14919 parity fixture). */
export function luckPool(answers: number[]): number[] {
  return answers.map((a) => Math.abs(PURE_LUCK_GUESS - a));
}

export const SHOWDOWN_CARD_RULE_LINE =
  "Closest guess wins each card. Most cards of ten wins (smaller total miss breaks ties).";

/** Under every board once a card has been played. */
export const SHOWDOWN_MISS_RULE_LINE =
  "Smaller miss is better: closest wins each card (tied closest players each earn a card), and lower total miss breaks ties.";

export const PURE_LUCK_SETUP_LINE =
  `${PURE_LUCK} plays too: a random whole number from 0 to 100 on every card, and it never sees the answer.`;

/** Ruling 742 plain draw: one integer in [0, 100], never reading any card's answer. */
export function drawPureLuckGuess(random: () => number = Math.random): number {
  return Math.max(0, Math.min(100, Math.floor(random() * 101)));
}

/** Draw Pure Luck's guesses for a full round up front without reading card answers. */
export function drawPureLuckRound(count = SHOWDOWN_CARDS, random: () => number = Math.random): number[] {
  return Array.from({ length: count }, () => drawPureLuckGuess(random));
}

export function totalMiss(misses: number[]): number {
  return misses.reduce((sum, m) => sum + m, 0);
}

/** How many cards each seat won (closest guess wins the card; ties on a card award each closest seat 1). */
export function cardsWonBySeat(seats: Seat[]): number[] {
  const wins = seats.map(() => 0);
  if (seats.length === 0) return wins;
  const played = Math.min(...seats.map((s) => s.misses.length));
  for (let card = 0; card < played; card += 1) {
    const best = Math.min(...seats.map((s) => s.misses[card]));
    for (let seat = 0; seat < seats.length; seat += 1) {
      if (Math.abs(seats[seat].misses[card] - best) < 1e-9) {
        wins[seat] += 1;
      }
    }
  }
  return wins;
}

export interface CardStanding {
  seat: number;
  name: string;
  isLuck: boolean;
  cardsWon: number;
  totalMiss: number;
  average: number | null;
  last: number | null;
  wonLast: boolean;
}

/** Most cards first, smaller total miss breaks ties, then table order. */
export function standingsByCards(seats: Seat[]): CardStanding[] {
  const cards = cardsWonBySeat(seats);
  const played = seats.length > 0 ? Math.min(...seats.map((s) => s.misses.length)) : 0;
  const lastBest = played > 0 ? Math.min(...seats.map((s) => s.misses[played - 1])) : Infinity;
  return seats
    .map((s, seat) => {
      const last = s.misses.length > 0 ? s.misses[s.misses.length - 1] : null;
      return {
        seat,
        name: s.name,
        isLuck: s.isLuck,
        cardsWon: cards[seat],
        totalMiss: totalMiss(s.misses),
        average: averageMiss(s.misses),
        last,
        wonLast: played > 0 && Math.abs(seats[seat].misses[played - 1] - lastBest) < 1e-9,
      };
    })
    .sort((a, b) => {
      if (seats[a.seat].misses.length === 0 || seats[b.seat].misses.length === 0) return a.seat - b.seat;
      return b.cardsWon - a.cardsWon || a.totalMiss - b.totalMiss || a.seat - b.seat;
    });
}

function topStandingsByCards(rows: CardStanding[]): CardStanding[] {
  if (rows.length === 0) return [];
  const bestCards = Math.max(...rows.map((r) => r.cardsWon));
  const atBestCards = rows.filter((r) => r.cardsWon === bestCards);
  const bestMiss = Math.min(...atBestCards.map((r) => r.totalMiss));
  return atBestCards.filter((r) => Math.abs(r.totalMiss - bestMiss) < 1e-9);
}

/** Everyone holding the top (cardsWon, smallest totalMiss) once cards have been played. */
export function winnersByCards(seats: Seat[]): CardStanding[] {
  if (seats.length === 0 || seats.every((s) => s.misses.length === 0)) return [];
  return topStandingsByCards(standingsByCards(seats).filter((r) => seats[r.seat].misses.length > 0));
}

/** Best human seat(s) by (cardsWon, smallest totalMiss), used when Pure Luck wins. */
export function bestHumanByCards(seats: Seat[]): CardStanding[] {
  const humans = standingsByCards(seats).filter((r) => !r.isLuck && seats[r.seat].misses.length > 0);
  return topStandingsByCards(humans);
}

// The two notes on a finished round (#16138), word for word the app's
// `finalTiebreakNote` and `sharedCardNote` in ShowdownCopy14973.swift.

/**
 * How a round people tied on cards was won, or null when total miss did not
 * decide it: a clear win, an exact tie, or a win for Pure Luck, which has its
 * own note.
 */
export function finalTiebreakNote(
  standings: readonly CardStanding[],
  winners: readonly CardStanding[],
): string | null {
  const top = winners[0];
  if (!top || winners.some((w) => w.isLuck)) return null;
  const beaten = standings.filter((r) => !r.isLuck && r.cardsWon === top.cardsWon && r.totalMiss > top.totalMiss);
  if (beaten.length === 0) return null;
  const names = (rows: readonly CardStanding[]) => rows.map((r) => r.name).join(" and ");
  if (beaten.every((r) => r.totalMiss === beaten[0].totalMiss)) {
    return `${names(winners)} won the tiebreak on total miss (${top.totalMiss} vs ${beaten[0].totalMiss} for ${names(beaten)}).`;
  }
  return `${names(winners)} won the tiebreak on lower total miss (${top.totalMiss}).`;
}

/** Why the cards won add up to more than were dealt, or null when they do not. */
export function sharedCardNote(standings: readonly CardStanding[]): string | null {
  const awarded = standings.reduce((sum, r) => sum + r.cardsWon, 0);
  if (awarded <= SHOWDOWN_CARDS) return null;
  return `Cards won add up to ${awarded} because tied closest guesses each earn a card.`;
}

function simulateWinChances(
  seats: Seat[],
  remaining: number,
  nextLuckMiss: () => number,
  random: () => number,
  rounds: number,
): number[] {
  const wins = seats.map(() => 0);
  const pick = (list: readonly number[]) => list[Math.min(list.length - 1, Math.floor(random() * list.length))];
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
  // People with the same miss distribution are equally likely to win.
  // Share their simulated wins so sampling noise cannot favor one seat.
  const peers = new Map<string, number[]>();
  seats.forEach((seat, i) => {
    if (seat.isLuck) return;
    const key = [...seat.misses].sort((a, b) => a - b).join(",");
    const group = peers.get(key);
    if (group) group.push(i);
    else peers.set(key, [i]);
  });
  for (const group of peers.values()) {
    const share = group.reduce((sum, i) => sum + wins[i], 0) / group.length;
    for (const i of group) wins[i] = share;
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
  random?: () => number,
  rounds = 4000,
): number[] {
  const rng = random ?? seeded(defaultStateSeed("win", seats, remaining, pool));
  return simulateWinChances(
    seats,
    remaining,
    () => (pool.length > 0 ? pool[Math.min(pool.length - 1, Math.floor(rng() * pool.length))] : 25),
    rng,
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
  random?: () => number,
  rounds = 4000,
): number[] {
  const rng = random ?? seeded(defaultStateSeed("plain", seats, remaining, answers));
  return simulateWinChances(
    seats,
    remaining,
    () => {
      const answer =
        answers.length > 0
          ? answers[Math.min(answers.length - 1, Math.floor(rng() * answers.length))]
          : PURE_LUCK_GUESS;
      return Math.abs(drawPureLuckGuess(rng) - answer);
    },
    rng,
    rounds,
  );
}

export interface PlaceChances {
  first: number[];
  second: number[];
}

export interface ShowdownSkillOptions {
  /** Topics of the remaining unplayed cards (never their answers!). */
  remainingTopics?: readonly string[];
  /** Per-seat historical skill profiles aligned with `seats`. */
  seatSkills?: readonly (GuessSkillProfile | null)[];
}

/**
 * Each seat's chance, in percent, of finishing 1st (most cards, smaller total miss
 * tiebreak) and 2nd under Ruling 743: A, drawing Pure Luck's coming cards as
 * plain 0-100 guesses against `answers`.
 *
 * When `skillOptions` supplies at least one non-empty player skill profile,
 * that seat's prior fallback miss pool blends `STARTING_MISSES` with their
 * shrunk topic/subtopic historical slider misses (#16674). Omitting
 * `skillOptions` (or passing all `null`) preserves bit-identical parity.
 */
export function placeChancesByCards(
  seats: Seat[],
  remaining: number,
  answers: number[],
  random?: () => number,
  rounds = 4000,
  skillOptions?: ShowdownSkillOptions,
): PlaceChances {
  const first = seats.map(() => 0);
  const second = seats.map(() => 0);
  if (seats.length === 0) return { first, second };

  const rng = random ?? seeded(defaultStateSeed("cards", seats, remaining, answers));
  const pick = (list: readonly number[]) => list[Math.min(list.length - 1, Math.floor(rng() * list.length))];
  const baseCards = cardsWonBySeat(seats);
  const baseTotals = seats.map((s) => totalMiss(s.misses));
  const plays = remaining === 0 ? 1 : rounds;

  const n = seats.length;
  const simCards = new Array<number>(n);
  const simTotals = new Array<number>(n);
  const cardMisses = new Array<number>(n);
  const firstGroup: number[] = [];
  const secondGroup: number[] = [];
  const seatOwn = seats.map((s) => s.misses);
  const seatIsLuck = seats.map((s) => s.isLuck);
  const hasSkills = Boolean(
    skillOptions?.seatSkills &&
      skillOptions.seatSkills.some((skill, idx) => skill !== null && skill.total_picks > 0 && !seatIsLuck[idx]),
  );
  const skillPools: (number[] | null)[][] | null = hasSkills
    ? seats.map((_, seatIdx) => {
        const skill = skillOptions?.seatSkills?.[seatIdx] ?? null;
        if (!skill || skill.total_picks <= 0 || seatIsLuck[seatIdx]) {
          return new Array<number[] | null>(remaining).fill(null);
        }
        return Array.from({ length: remaining }, (_, cardIdx) =>
          buildShrunkShowdownMissPool(skill, skillOptions?.remainingTopics?.[cardIdx] ?? "", STARTING_MISSES),
        );
      })
    : null;

  for (let round = 0; round < plays; round += 1) {
    for (let s = 0; s < n; s += 1) {
      simCards[s] = baseCards[s];
      simTotals[s] = baseTotals[s];
    }
    for (let card = 0; card < remaining; card += 1) {
      const answer = answers.length > 0 ? pick(answers) : PURE_LUCK_GUESS;
      let bestCardMiss = Infinity;
      for (let seat = 0; seat < n; seat += 1) {
        const own = seatOwn[seat];
        const priorPool = skillPools?.[seat]?.[card] ?? STARTING_MISSES;
        const miss = seatIsLuck[seat]
          ? Math.abs(drawPureLuckGuess(rng) - answer)
          : own.length === 0 || rng() < STARTING_WEIGHT / (STARTING_WEIGHT + own.length)
            ? pick(priorPool)
            : pick(own);
        cardMisses[seat] = miss;
        simTotals[seat] += miss;
        if (miss < bestCardMiss) bestCardMiss = miss;
      }
      for (let seat = 0; seat < n; seat += 1) {
        if (Math.abs(cardMisses[seat] - bestCardMiss) < 1e-9) simCards[seat] += 1;
      }
    }

    let maxCards = -Infinity;
    for (let i = 0; i < n; i += 1) {
      if (simCards[i] > maxCards) maxCards = simCards[i];
    }
    let bestTopMiss = Infinity;
    for (let i = 0; i < n; i += 1) {
      if (simCards[i] === maxCards && simTotals[i] < bestTopMiss) bestTopMiss = simTotals[i];
    }
    firstGroup.length = 0;
    for (let i = 0; i < n; i += 1) {
      if (simCards[i] === maxCards && Math.abs(simTotals[i] - bestTopMiss) < 1e-9) {
        firstGroup.push(i);
      }
    }
    const firstAdd = 1 / firstGroup.length;
    for (let k = 0; k < firstGroup.length; k += 1) first[firstGroup[k]] += firstAdd;

    if (n >= 2) {
      if (firstGroup.length >= 2) {
        for (let k = 0; k < firstGroup.length; k += 1) second[firstGroup[k]] += firstAdd;
      } else {
        const winner = firstGroup[0];
        let maxRestCards = -Infinity;
        for (let i = 0; i < n; i += 1) {
          if (i !== winner && simCards[i] > maxRestCards) maxRestCards = simCards[i];
        }
        let minRestMiss = Infinity;
        for (let i = 0; i < n; i += 1) {
          if (i !== winner && simCards[i] === maxRestCards && simTotals[i] < minRestMiss) {
            minRestMiss = simTotals[i];
          }
        }
        secondGroup.length = 0;
        for (let i = 0; i < n; i += 1) {
          if (i !== winner && simCards[i] === maxRestCards && Math.abs(simTotals[i] - minRestMiss) < 1e-9) {
            secondGroup.push(i);
          }
        }
        const secondAdd = 1 / secondGroup.length;
        for (let k = 0; k < secondGroup.length; k += 1) second[secondGroup[k]] += secondAdd;
      }
    }
  }

  // Human seats with identical cards won and miss history share the same odds.
  const peers = new Map<string, number[]>();
  seats.forEach((seat, i) => {
    if (seat.isLuck) return;
    const key = `${baseCards[i]}:${[...seat.misses].sort((a, b) => a - b).join(",")}`;
    const group = peers.get(key);
    if (group) group.push(i);
    else peers.set(key, [i]);
  });
  for (const group of peers.values()) {
    const firstShare = group.reduce((sum, i) => sum + first[i], 0) / group.length;
    const secondShare = group.reduce((sum, i) => sum + second[i], 0) / group.length;
    for (const i of group) {
      first[i] = firstShare;
      second[i] = secondShare;
    }
  }

  return {
    first: first.map((w) => (w / plays) * 100),
    second: second.map((w) => (w / plays) * 100),
  };
}

/** While cards remain nobody is shown 0% or 100%: nothing is settled until it is. */
export function shownChance(percent: number, cardsRemain: boolean): number {
  const rounded = Math.round(percent);
  return cardsRemain ? Math.min(99, Math.max(1, rounded)) : rounded;
}

/** Show all seats near a 100-point board while a card is still to play, never splitting tied equal seats (Call 292). */
export function boardChances(chances: number[]): number[] {
  if (chances.length === 0) return [];
  const shown = chances.map((chance) => shownChance(chance, true));
  let left = 100 - shown.reduce((sum, chance) => sum + chance, 0);
  const eps = 1e-9;
  while (left !== 0 && shown.length > 1) {
    const step = Math.sign(left);
    let bestDiff = -Infinity;
    const bestIndices: number[] = [];
    for (let i = 0; i < shown.length; i += 1) {
      const next = shown[i] + step;
      if (next < 1 || next > 99) continue;
      const diff = step * (chances[i] - shown[i]);
      if (diff > bestDiff + eps) {
        bestDiff = diff;
        bestIndices.length = 0;
        bestIndices.push(i);
      } else if (Math.abs(diff - bestDiff) <= eps) {
        bestIndices.push(i);
      }
    }
    if (bestIndices.length === 0) break;
    const sameChanceInBest = bestIndices.filter(
      (i) => Math.abs(chances[i] - chances[bestIndices[0]]) <= eps,
    );
    if (sameChanceInBest.length > 1) {
      if (sameChanceInBest.length > Math.abs(left)) break;
      for (const i of sameChanceInBest) {
        shown[i] += step;
        left -= step;
      }
      continue;
    }
    shown[bestIndices[0]] += step;
    left -= step;
  }
  return shown;
}

/** A typed name, trimmed and cut to length, or the seat's plain name when left empty. */
export function seatName(typed: string, seat: number): string {
  const trimmed = typed.trim().slice(0, MAX_NAME_LENGTH).trim();
  return trimmed.length > 0 ? trimmed : `Player ${seat + 1}`;
}
