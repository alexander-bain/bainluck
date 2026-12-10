export interface KnownForChoice {
  id: string;
  title: string;
  year: string;
  poster: string;
}

export interface KnownForPerson {
  id: number;
  name: string;
  portrait: string;
  top: string;
  choices: readonly KnownForChoice[];
}

export interface KnownForDeck {
  captured: string;
  people: readonly KnownForPerson[];
}

export interface KnownForDeckChunkRef {
  file: string;
  count: number;
  personIds?: readonly number[];
}

export interface KnownForDeckIndex {
  version?: number;
  captured: string;
  totalPeople: number;
  chunkSize: number;
  chunks: readonly KnownForDeckChunkRef[];
}

export interface KnownForDeckChunk {
  captured?: string;
  people: readonly KnownForPerson[];
}

export interface KnownForCard {
  personId: number;
  choiceIds: string[];
  answerId: string;
  shownAt: string;
  answer: { pickedId: string; answerId: string; at: string } | null;
}

export interface KnownForRide {
  cards: KnownForCard[];
  finishedAt: string | null;
}

export interface KnownForHistory {
  rides: KnownForRide[];
}

interface CardPosition {
  rideNumber: number;
  cardNumber: number;
}

export const KNOWN_FOR_REVEAL_MS = 1450;
export const KNOWN_FOR_DECK_PUBLIC_BASE = "/data/known-for-rodeo";

export { tmdbKnownForImageUrl as knownForImageUrl } from "../tmdb";

const CHUNK_FILE_NAME = /^[a-z0-9._-]+\.json$/i;

export function isValidKnownForChunkFile(file: string): boolean {
  return CHUNK_FILE_NAME.test(file) && !file.includes("..");
}

export function mergeKnownForDecks(base: KnownForDeck, chunk: KnownForDeckChunk): KnownForDeck {
  const byId = new Map<number, KnownForPerson>();
  for (const person of base.people) byId.set(person.id, person);
  for (const person of chunk.people) {
    if (!byId.has(person.id)) byId.set(person.id, person);
  }
  return {
    captured: base.captured || chunk.captured || "",
    people: Array.from(byId.values()),
  };
}

function shuffled<T>(items: readonly T[], random: () => number): T[] {
  const copy = [...items];
  for (let i = copy.length - 1; i > 0; i--) {
    const draw = Math.floor(random() * (i + 1));
    [copy[i], copy[draw]] = [copy[draw], copy[i]];
  }
  return copy;
}

function deal(
  history: KnownForHistory,
  deck: KnownForDeck,
  at: string,
  random: () => number,
): KnownForCard {
  const lastRide = history.rides.at(-1);
  const usedOnRide = new Set(lastRide?.cards.map(card => card.personId));
  const lastSeen = new Map<number, { card: KnownForCard; order: number }>();
  let order = 0;
  for (const ride of history.rides) {
    for (const card of ride.cards) lastSeen.set(card.personId, { card, order: order++ });
  }

  const unusedOnRide = deck.people.filter(person => !usedOnRide.has(person.id));
  // Start somewhere outside the previous ride when there is a person left there.
  const pool = lastRide?.finishedAt && unusedOnRide.length === 0 ? deck.people : unusedOnRide;
  const unseen = pool.filter(person => !lastSeen.has(person.id));
  const person = unseen.length
    ? unseen[Math.floor(random() * unseen.length)]
    : [...pool].sort((a, b) => lastSeen.get(a.id)!.order - lastSeen.get(b.id)!.order)[0];
  if (!person) throw new Error("There is no card to deal.");

  const previousChoices = new Set(lastSeen.get(person.id)?.card.choiceIds);
  const alternatives = shuffled(person.choices.filter(choice => choice.id !== person.top), random)
    .sort((a, b) => Number(previousChoices.has(a.id)) - Number(previousChoices.has(b.id)))
    .slice(0, 3);
  return {
    personId: person.id,
    choiceIds: shuffled([person.top, ...alternatives.map(choice => choice.id)], random),
    answerId: person.top,
    shownAt: at,
    answer: null,
  };
}

export function currentKnownForDeal(history: KnownForHistory) {
  const ride = history.rides.at(-1);
  const card = ride?.cards.at(-1);
  return ride && card ? {
    ride, card, rideNumber: history.rides.length, cardNumber: ride.cards.length,
  } : null;
}

export function startKnownForRide(history: KnownForHistory, deck: KnownForDeck, at: string, random = Math.random) {
  const current = currentKnownForDeal(history);
  if (current && !current.ride.finishedAt) return history;
  const card = deal(history, deck, at, random);
  return { rides: [...history.rides, { cards: [card], finishedAt: null }] };
}

export function answerKnownForCard(
  history: KnownForHistory,
  position: CardPosition,
  pickedId: string,
  deckSize: number,
  at: string,
): KnownForHistory {
  const current = currentKnownForDeal(history);
  if (!current || current.ride.finishedAt || current.card.answer ||
      current.rideNumber !== position.rideNumber || current.cardNumber !== position.cardNumber ||
      !current.card.choiceIds.includes(pickedId)) return history;

  const card = { ...current.card, answer: { pickedId, answerId: current.card.answerId, at } };
  const finished = pickedId !== card.answerId || current.cardNumber >= deckSize;
  const ride = { cards: [...current.ride.cards.slice(0, -1), card], finishedAt: finished ? at : null };
  return { rides: [...history.rides.slice(0, -1), ride] };
}

export function advanceKnownForRide(
  history: KnownForHistory,
  position: CardPosition,
  deck: KnownForDeck,
  at: string,
  random = Math.random,
): KnownForHistory {
  const current = currentKnownForDeal(history);
  if (!current || current.ride.finishedAt || current.card.answer?.pickedId !== current.card.answerId ||
      current.rideNumber !== position.rideNumber || current.cardNumber !== position.cardNumber) return history;

  const next = deal(history, deck, at, random);
  const ride = { ...current.ride, cards: [...current.ride.cards, next] };
  return { rides: [...history.rides.slice(0, -1), ride] };
}

export function knownForScore(ride: KnownForRide): number {
  return ride.cards.filter(card => card.answer?.pickedId === card.answerId).length;
}

export function knownForStats(history: KnownForHistory) {
  const scores = history.rides.filter(ride => ride.finishedAt).map(knownForScore).sort((a, b) => a - b);
  return {
    finished: scores.length,
    best: scores.at(-1) ?? 0,
    handicap: scores.length < 5 ? null : scores[Math.ceil(0.8 * scores.length) - 1],
  };
}
