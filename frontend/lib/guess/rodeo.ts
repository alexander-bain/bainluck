// The Rodeo (#14919): a run of sliders, for as long as a person lasts.
// Pure functions, no React, no network, no storage.
//
// THE RULES, as the owner set them on Sun Dec 6:
//   • One slider card after another. A card is safe when the guess lands within
//     20 of the world's number. The first card outside 20 ends the run.
//   • The cards do NOT get harder. Staying within 20 many times in a row is hard
//     enough. The window never tightens.
//   • The score is the length of the run. The best run is kept.
//   • The handicap is the average miss over the last 20 cards. Lower is better,
//     as in golf. It is read by topic too, so it says what to study.
//   • No clock. The handicap is personal: it is not on any board.
//
// WHY 20. A slider in the daily game pays 20 points less one for every point
// off (`engine.ts`), so it pays nothing past 20. "Safe" here is "would have
// scored in the daily game": one idea, two games.

import { isPlaceholderCardText } from "../text/noWordsRule";
import { COIN_NAME, seeded } from "./engine";

/** True when a card's title (`prompt`) holds real words under the Call 378 rule. */
export function hasRodeoCardWords(card: Pick<RodeoCard, "prompt"> | null | undefined): boolean {
  return Boolean(card && !isPlaceholderCardText(card.prompt));
}

/** Blank a card's second line when it fails the no-words rule; preserve clean text otherwise. */
export function cleanRodeoCardSub(sub: unknown): string {
  const text = typeof sub === "string" ? sub.trim() : "";
  return isPlaceholderCardText(text) ? "" : text;
}

/** Keep unique cards whose title passes the no-words rule, blanking invalid second lines. */
export function sanitizeRodeoBank(cards: readonly RodeoCard[]): RodeoCard[] {
  const seen = new Set<string>();
  const valid: RodeoCard[] = [];
  for (const card of cards) {
    if (!card || !card.id || seen.has(card.id) || !hasRodeoCardWords(card)) continue;
    seen.add(card.id);
    const cleanedSub = cleanRodeoCardSub(card.sub);
    valid.push(cleanedSub === card.sub ? card : { ...card, sub: cleanedSub });
  }
  return valid;
}

/** How far off a guess may be and still keep the run going. Never tightens. */
export const RODEO_WINDOW = 20;
/** How many of the most recent cards the handicap reads. */
export const HANDICAP_CARDS = 20;
/** How many plays are kept on the device. Older ones fall off the front. */
export const RODEO_KEPT_PLAYS = 300;
/** A topic or a range needs this many cards before a line is said about it. */
export const MIN_CARDS_FOR_A_LINE = 3;
/** The lean line needs this many cards, and this many points, before it is said. */
export const MIN_CARDS_FOR_A_LEAN = 5;
export const LEAN_POINTS = 4;

export type RodeoTopic = "Sports" | "Screen and music" | "Space and tech" | "World and money";

export const RODEO_TOPICS: RodeoTopic[] = ["Sports", "Screen and music", "Space and tech", "World and money"];

/** What a topic is called on the screen when that is not its stored name (#15557). */
const TOPIC_LABELS: Record<string, string> = {
  "Screen and music": "Movies, TV and music",
};

/**
 * The name a person reads for a topic. The stored and served name does not
 * change, so plays already on a device or an account keep their topic.
 */
export function topicLabel(topic: string): string {
  return TOPIC_LABELS[topic] ?? topic;
}

/** One slider card: one market, one outcome, the world's percent. */
export interface RodeoCard {
  id: string;
  topic: RodeoTopic;
  /** The outcome, written as a plain statement. */
  prompt: string;
  /** The market it comes from, in a few words. */
  sub: string;
  /** The world's percent, 1 to 99. */
  answer: number;
  /** Opaque server grouping key so consecutive cards avoid the same event/group/market (Call 384). */
  cluster?: string;
  /** Optional market identifier used as fallback cluster key when `cluster` is absent. */
  marketId?: string | number;
  market_id?: string | number;
}

/** One card a person has played. This is all that is kept. */
export interface RodeoPlay {
  cardId: string;
  topic: RodeoTopic;
  answer: number;
  guess: number;
  /**
   * The market the card was about, as the server sent it with the card (#16675). A
   * served card's id holds the CARD's number, never the market's, so this is the only
   * place the market is kept. Absent on the page's own cards and on older plays.
   */
  marketId?: string | number;
}

export function missOf(play: Pick<RodeoPlay, "answer" | "guess">): number {
  return Math.abs(play.guess - play.answer);
}

/** Safe is within the window, the edge included: off by 20 keeps the run. */
export function isSafe(miss: number): boolean {
  return miss <= RODEO_WINDOW;
}

function mean(values: number[]): number | null {
  if (values.length === 0) return null;
  return values.reduce((sum, v) => sum + v, 0) / values.length;
}

/** One decimal, the way a golf handicap is said. */
export function oneDecimal(value: number): string {
  return (Math.round(value * 10) / 10).toFixed(1);
}

/** The average miss over the last `HANDICAP_CARDS` cards, or null before the first card. */
export function handicap(plays: RodeoPlay[]): number | null {
  return mean(plays.slice(-HANDICAP_CARDS).map(missOf));
}

/**
 * What Pure Luck says on a card: one whole number from 0 to 100, picked at
 * random, as in the Daily and in Showdown (Call 212, #15557). The card's id
 * fixes the pick, so a reload, a replay and the iPhone app all show the same
 * one, and nothing new is stored.
 */
export function luckGuessFor(cardId: string): number {
  return Math.floor(seeded(`rodeo-luck:${cardId}`)() * 101);
}

/**
 * What Pure Luck missed by, on average, over the same cards the handicap reads.
 * Null before the first card. It is the yardstick: a handicap alone told a
 * first-time player nothing about how they were doing (#14963).
 */
export function luckHandicap(plays: RodeoPlay[]): number | null {
  return mean(plays.slice(-HANDICAP_CARDS).map((p) => Math.abs(luckGuessFor(p.cardId) - p.answer)));
}

/**
 * One plain sentence that sets the handicap beside Pure Luck's on the same
 * cards, or null before the first card. Both numbers are compared as they are
 * printed, to one decimal, so the words never disagree with the figures.
 */
export function yardstickLine(plays: RodeoPlay[]): string | null {
  const mine = handicap(plays);
  const luck = luckHandicap(plays);
  if (mine === null || luck === null) return null;
  const counted = Math.min(HANDICAP_CARDS, plays.length);
  const cards = counted === 1 ? "the same card" : "the same cards";
  const average = counted === 1 ? "" : " on average";
  const gap = Number(oneDecimal(luck)) - Number(oneDecimal(mine));
  const verdict =
    Math.abs(gap) < 0.05
      ? "You are level."
      : gap > 0
        ? `You are ahead by ${oneDecimal(gap)}.`
        : `You are behind by ${oneDecimal(Math.abs(gap))}.`;
  return `${COIN_NAME}, picking at random, missed ${cards} by ${oneDecimal(luck)}${average}. ${verdict}`;
}

export interface TopicLine {
  topic: RodeoTopic;
  cards: number;
  averageMiss: number;
}

/** Every topic played, the one costing the most first. Ties keep the bank's topic order. */
export function byTopic(plays: RodeoPlay[]): TopicLine[] {
  const lines: TopicLine[] = [];
  for (const topic of RODEO_TOPICS) {
    const misses = plays.filter((p) => p.topic === topic).map(missOf);
    const average = mean(misses);
    if (average !== null) lines.push({ topic, cards: misses.length, averageMiss: average });
  }
  return lines.sort((a, b) => b.averageMiss - a.averageMiss);
}

export type Lean = "high" | "low";

export interface LeanLine {
  lean: Lean;
  /** Points over or under, on average, as a positive number. */
  by: number;
  cards: number;
}

/**
 * Which way a person misses. Guessing 60 when the world says 40 is high by 20.
 * Said only with enough cards and enough of a lean to be worth a sentence.
 */
export function leanOf(plays: RodeoPlay[]): LeanLine | null {
  const recent = plays.slice(-HANDICAP_CARDS);
  if (recent.length < MIN_CARDS_FOR_A_LEAN) return null;
  const signed = mean(recent.map((p) => p.guess - p.answer));
  if (signed === null || Math.abs(signed) < LEAN_POINTS) return null;
  return { lean: signed > 0 ? "high" : "low", by: Math.abs(signed), cards: recent.length };
}

export type RangeName = "long shots" | "toss-ups" | "favorites";

export interface RangeLine {
  range: RangeName;
  cards: number;
  averageMiss: number;
  /** Positive when the guesses ran over the world's number in this range. */
  signed: number;
}

/** A long shot is 20% or less. A favorite is 80% or more. The rest are toss-ups. */
export function rangeOf(answer: number): RangeName {
  if (answer <= 20) return "long shots";
  if (answer >= 80) return "favorites";
  return "toss-ups";
}

export function byRange(plays: RodeoPlay[]): RangeLine[] {
  const names: RangeName[] = ["long shots", "toss-ups", "favorites"];
  const lines: RangeLine[] = [];
  for (const range of names) {
    const inRange = plays.filter((p) => rangeOf(p.answer) === range);
    const average = mean(inRange.map(missOf));
    const signed = mean(inRange.map((p) => p.guess - p.answer));
    if (average !== null && signed !== null) lines.push({ range, cards: inRange.length, averageMiss: average, signed });
  }
  return lines;
}

/**
 * What the card says back, in plain sentences, most useful first. Each sentence
 * needs enough cards behind it; with too few, the list is short or empty and the
 * page says how many more it takes.
 */
export function insightLines(plays: RodeoPlay[]): string[] {
  const lines: string[] = [];
  const topics = byTopic(plays).filter((t) => t.cards >= MIN_CARDS_FOR_A_LINE);
  if (topics.length >= 2) {
    const worst = topics[0];
    const best = topics[topics.length - 1];
    if (worst.averageMiss - best.averageMiss >= 1) {
      lines.push(`Your best topic is ${topicLabel(best.topic)}: off by ${oneDecimal(best.averageMiss)} on average over ${best.cards} cards.`);
      lines.push(`${topicLabel(worst.topic)} costs you the most: off by ${oneDecimal(worst.averageMiss)} on average over ${worst.cards} cards.`);
    }
  }
  const lean = leanOf(plays);
  if (lean) {
    lines.push(
      lean.lean === "high"
        ? `You guess high: ${oneDecimal(lean.by)} points over the world on average. Try sliding a little lower.`
        : `You guess low: ${oneDecimal(lean.by)} points under the world on average. Try sliding a little higher.`,
    );
  }
  const longShots = byRange(plays).find((r) => r.range === "long shots");
  if (longShots && longShots.cards >= MIN_CARDS_FOR_A_LINE && longShots.signed >= RODEO_WINDOW / 2) {
    lines.push(
      `You overrate unlikely things: when the world gives 20% or less, you guess ${oneDecimal(longShots.signed)} points too high.`,
    );
  }
  const favorites = byRange(plays).find((r) => r.range === "favorites");
  if (favorites && favorites.cards >= MIN_CARDS_FOR_A_LINE && favorites.signed <= -RODEO_WINDOW / 2) {
    lines.push(
      `You underrate likely things: when the world gives 80% or more, you guess ${oneDecimal(Math.abs(favorites.signed))} points too low.`,
    );
  }
  return lines;
}

/** The length of the run that ends the list: safe cards counted back from the last play. */
export function currentRun(plays: readonly RodeoPlay[]): number {
  let run = 0;
  for (let i = plays.length - 1; i >= 0; i -= 1) {
    if (!isSafe(missOf(plays[i]))) break;
    run += 1;
  }
  return run;
}

/**
 * The safe plays belonging to the active run at the tail of `plays` (#16679).
 * Never reaches past a miss into an earlier finished run, and never returns
 * more plays than `activeRun`.
 */
export function currentRunPlays(plays: readonly RodeoPlay[], activeRun: number): RodeoPlay[] {
  const bounded = Number.isFinite(activeRun) ? Math.max(0, Math.floor(activeRun)) : 0;
  const count = Math.min(bounded, currentRun(plays));
  return count > 0 ? plays.slice(-count) : [];
}

/**
 * An order to deal the bank in: every card once before any card twice.
 * `random` is injected so a test can fix it.
 */
export function dealOrder(count: number, random: () => number = Math.random): number[] {
  const order = Array.from({ length: count }, (_, i) => i);
  for (let i = count - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [order[i], order[j]] = [order[j], order[i]];
  }
  return order;
}

export const SPREAD_DEAL_BLOCK = 10;
export const SPREAD_DEAL_TOPIC_CAP = 3;
export const SPREAD_DEAL_NEAR = 5;
/** A deal leaves out the cards a person voted down only while this many cards are left (#16312). */
export const MIN_DEAL_WITHOUT_VOTED_DOWN = 10;

export interface SpreadDealCard {
  id: string;
  cluster?: string | null;
  marketId?: string | number | null;
  market_id?: string | number | null;
  topic?: string | null;
}

/** Opaque cluster key for Call 384 dealing: `cluster`, else market id, else card id (preserved untrimmed to match server & app). */
export function cardClusterKey(card: SpreadDealCard): string {
  const explicit = typeof card.cluster === "string" && card.cluster.trim() ? card.cluster : "";
  if (explicit) return explicit;
  const camelMid =
    card.marketId !== undefined && card.marketId !== null && String(card.marketId).trim()
      ? String(card.marketId)
      : "";
  if (camelMid) return camelMid;
  const snakeMid =
    card.market_id !== undefined && card.market_id !== null && String(card.market_id).trim()
      ? String(card.market_id)
      : "";
  if (snakeMid) return snakeMid;
  return card.id;
}

function spreadTake<T extends SpreadDealCard>(
  pool: T[],
  chosen: T[],
  seen: Set<string>,
  topics: Map<string, number>,
  recent: Set<string>,
  size: number,
): void {
  for (const level of [1, 2, 3, 4] as const) {
    let i = 0;
    while (chosen.length < size && i < pool.length) {
      const card = pool[i];
      const clu = cardClusterKey(card);
      const topic = String(card.topic ?? "");
      let ok = false;
      if (level === 1) {
        ok = !seen.has(clu) && !recent.has(clu) && (topics.get(topic) ?? 0) < SPREAD_DEAL_TOPIC_CAP;
      } else if (level === 2) {
        ok = !seen.has(clu) && (topics.get(topic) ?? 0) < SPREAD_DEAL_TOPIC_CAP;
      } else if (level === 3) {
        ok = !seen.has(clu);
      } else {
        ok = true;
      }
      if (ok) {
        pool.splice(i, 1);
        chosen.push(card);
        seen.add(clu);
        topics.set(topic, (topics.get(topic) ?? 0) + 1);
      } else {
        i += 1;
      }
    }
    if (chosen.length === size || pool.length === 0) return;
  }
}

/** Randomize peers without letting a tail card jump ahead of a better band. */
function shuffleRankedBands<T>(cards: readonly T[], random: () => number): T[] {
  const shuffled: T[] = [];
  for (let start = 0; start < cards.length; start += SPREAD_DEAL_BLOCK) {
    const count = Math.min(SPREAD_DEAL_BLOCK, cards.length - start);
    for (const offset of dealOrder(count, random)) shuffled.push(cards[start + offset]);
  }
  return shuffled;
}

/**
 * Partition the ranked `bank` into unplayed (`first`) and already-seen (`rest`),
 * preserving an `id -> card` lookup for cross-round cluster history. A card
 * the person voted down counts as seen, and is left out of `rest` unless the
 * deal would fall under `MIN_DEAL_WITHOUT_VOTED_DOWN` cards.
 */
function partitionUnplayedCards(
  bank: readonly (string | SpreadDealCard)[],
  playedIds: readonly string[],
  random: () => number = Math.random,
  votedDownIds: readonly string[] = [],
): {
  first: (SpreadDealCard & { bankIdx: number })[];
  rest: (SpreadDealCard & { bankIdx: number })[];
  byId: Map<string, SpreadDealCard>;
} {
  const votedDown = new Set(votedDownIds);
  const played = new Set([...playedIds, ...votedDownIds]);
  // Short, ID-only decks use the original seeded order shared with the app.
  // Served cards carry metadata and always take the ranked path.
  const unranked = bank.length < 2 * SPREAD_DEAL_BLOCK && bank.every((card) => typeof card === "string");
  const indices = unranked ? dealOrder(bank.length, random) : bank.keys();
  const first: (SpreadDealCard & { bankIdx: number })[] = [];
  const rest: (SpreadDealCard & { bankIdx: number })[] = [];
  const byId = new Map<string, SpreadDealCard>();
  for (const idx of indices) {
    const raw = bank[idx];
    const card: SpreadDealCard & { bankIdx: number } =
      typeof raw === "string" ? { id: raw, bankIdx: idx } : { ...raw, bankIdx: idx };
    byId.set(card.id, card);
    if (played.has(card.id)) {
      rest.push(card);
    } else {
      first.push(card);
    }
  }
  const kept = rest.filter((card) => !votedDown.has(card.id));
  const enough = first.length + kept.length >= MIN_DEAL_WITHOUT_VOTED_DOWN;
  const returning = enough ? kept : rest;
  if (unranked) return { first, rest: returning, byId };
  // Form bands after filtering so history and downvotes never leave holes.
  // Keep the pools whole for spreadDeal to find the next eligible cluster/topic.
  return {
    first: shuffleRankedBands(first, random),
    rest: shuffleRankedBands(returning, random),
    byId,
  };
}

/**
 * Call 384 (#15868): deal `first` before `rest` in blocks of 10 with no repeated
 * cluster and at most 3 cards per topic inside a ten, and no cluster from the
 * previous five cards repeated in the next ten; relax join -> topic -> cluster.
 */
export function spreadDeal<T extends SpreadDealCard>(
  first: readonly T[],
  rest: readonly T[] = [],
  recentCards: readonly SpreadDealCard[] = [],
): T[] {
  const a = [...first];
  const b = [...rest];
  const out: T[] = [];
  const lastRecentCluster =
    recentCards.length > 0 ? cardClusterKey(recentCards[recentCards.length - 1]) : null;
  while (a.length > 0 || b.length > 0) {
    const chosen: T[] = [];
    const seen = new Set<string>();
    const topics = new Map<string, number>();
    const tail: readonly SpreadDealCard[] =
      out.length > 0 ? out.slice(-SPREAD_DEAL_NEAR) : recentCards.slice(-SPREAD_DEAL_NEAR);
    const recent = new Set(tail.map(cardClusterKey));
    const size = Math.min(SPREAD_DEAL_BLOCK, a.length + b.length);
    spreadTake(a, chosen, seen, topics, recent, size);
    if (chosen.length < size) {
      spreadTake(b, chosen, seen, topics, recent, size);
    }
    if (
      out.length === 0 &&
      lastRecentCluster !== null &&
      chosen.length > 1 &&
      cardClusterKey(chosen[0]) === lastRecentCluster
    ) {
      const alt = chosen.findIndex((c) => cardClusterKey(c) !== lastRecentCluster);
      if (alt > 0) [chosen[0], chosen[alt]] = [chosen[alt], chosen[0]];
    }
    out.push(...chosen);
  }
  return out;
}

/**
 * The order to deal in for someone who has played before: the cards they have
 * not seen yet first, then the ones they have. Each half is shuffled in bands and
 * passed through `spreadDeal` (Call 384), and every card still comes once
 * before any card comes twice. The order holds positions in `bank`; with
 * `votedDownIds` (solo Rodeo only, #16312) it can be shorter than the bank.
 */
export function dealUnplayedFirst(
  bank: readonly (string | SpreadDealCard)[],
  playedIds: string[],
  random: () => number = Math.random,
  avoidingFirst?: string | null,
  recentIds: readonly string[] = [],
  votedDownIds: readonly string[] = [],
): number[] {
  const { first, rest, byId } = partitionUnplayedCards(bank, playedIds, random, votedDownIds);
  if (avoidingFirst) {
    if (first.length > 0 && first[0].id === avoidingFirst) {
      const alt = first.findIndex((c) => c.id !== avoidingFirst);
      if (alt > 0) [first[0], first[alt]] = [first[alt], first[0]];
    } else if (first.length === 0 && rest.length > 0 && rest[0].id === avoidingFirst) {
      const alt = rest.findIndex((c) => c.id !== avoidingFirst);
      if (alt > 0) [rest[0], rest[alt]] = [rest[alt], rest[0]];
    }
  }
  const recentCards = recentIds
    .map((id) => byId.get(id))
    .filter((card): card is SpreadDealCard => card !== undefined)
    .slice(-SPREAD_DEAL_NEAR);
  return spreadDeal(first, rest, recentCards).map((entry) => entry.bankIdx);
}

export interface RodeoResume {
  /** The run a person was on when they left: a reload must not end it. */
  run: number;
  best: number;
  order: number[];
}

/**
 * What the page picks back up from what the device remembers. A reload in the
 * middle of a run keeps the run, and the next card is one not yet played here
 * or dealt by Showdown on this device.
 */
export function resumeRodeo(
  plays: RodeoPlay[],
  savedBest: number,
  bank: readonly (string | SpreadDealCard)[],
  random: () => number = Math.random,
  alsoSeenIds: string[] = [],
  savedRun?: number,
  votedDownIds: readonly string[] = [],
): RodeoResume {
  const run = savedRun ?? currentRun(plays);
  return {
    run,
    best: Math.max(savedBest, run),
    // `alsoSeenIds`: cards Showdown has dealt on this device. A person who
    // plays one game and then the other meets new cards first (#14964).
    order: dealUnplayedFirst(
      bank,
      [...plays.map((p) => p.cardId), ...alsoSeenIds],
      random,
      undefined,
      [],
      votedDownIds,
    ),
  };
}
