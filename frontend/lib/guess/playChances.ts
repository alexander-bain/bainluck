// A player's own chance on a card, and of beating the person who sent them a Showdown.
//
// The server works both out and words them (`GET /api/radar/chances`, #16674), so the
// website and the iPhone app say the same thing. Nothing here works a chance out: it
// says which game to ask about, and picks the one number a screen needs from the answer.

import { isServedRodeoCardId } from "./api";

export interface CardChance {
  card_id: string;
  /** Whole percent, 5 to 95. Null until there are enough past guesses of this sort of card. */
  player_hit_chance: number | null;
  label: string | null;
  confidence_basis: {
    level: "none" | "overall" | "topic" | "entity";
    topic: string | null;
    guesses: number;
    /** Ready to show, like "Based on your past Sports calls". */
    text: string | null;
  };
}

export interface PlayChances {
  schema_version: "play-chances/v1";
  /** In the order the cards are dealt. */
  cards: CardChance[];
  /** Whole percent. Null unless one other person has played this Showdown and both have played enough. */
  win_probability_vs_opponent: number | null;
  win_basis: string | null;
}

/** One chance, ready to draw. */
export interface ShownChance {
  percent: number;
  label: string;
  basis: string | null;
}

// ── Which game to ask about ─────────────────────────────────────────────────

/** A Daily, by its day. A built-in set is not a day's own, so there is nothing to ask. */
export function askAboutDay(day: string): string | null {
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? `day=${day}` : null;
}

/** A Showdown somebody sent, by its code. The only one with a chance of winning, since both players are known. */
export function askAboutRound(roundCode: string): string {
  return `showdown=${encodeURIComponent(roundCode)}`;
}

/** The cards of a Showdown on one phone. The starter cards are not the server's, so it is not asked about them. */
export function askAboutCards(cardIds: readonly string[]): string | null {
  const served = cardIds.filter(isServedRodeoCardId);
  return served.length > 0 ? `cards=${served.join(",")}` : null;
}

// ── What it said ────────────────────────────────────────────────────────────

/** The server's answer, or null when it is anything else. */
export function readPlayChances(raw: unknown): PlayChances | null {
  if (!raw || typeof raw !== "object") return null;
  const answer = raw as Partial<PlayChances>;
  return answer.schema_version === "play-chances/v1" && Array.isArray(answer.cards) ? (answer as PlayChances) : null;
}

const isPercent = (value: unknown): value is number =>
  typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= 100;

/** The player's own chance on one card, or null when the server gave none. */
export function chanceOnCard(chances: PlayChances | null, cardId: string): ShownChance | null {
  const card = chances?.cards.find((each) => each?.card_id === cardId);
  if (!card || !isPercent(card.player_hit_chance) || !card.label) return null;
  return { percent: card.player_hit_chance, label: card.label, basis: card.confidence_basis?.text ?? null };
}

/** The player's chance of beating the one person who sent them this Showdown. */
export function chanceOfBeating(chances: PlayChances | null, name: string): ShownChance | null {
  if (!chances || !isPercent(chances.win_probability_vs_opponent)) return null;
  return {
    percent: chances.win_probability_vs_opponent,
    label: `Your chance of beating ${name}`,
    basis: chances.win_basis ?? null,
  };
}
