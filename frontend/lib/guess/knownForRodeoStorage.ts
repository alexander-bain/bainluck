import type { KnownForCard, KnownForDeck, KnownForHistory } from "./knownForRodeo";

export const KNOWN_FOR_STORAGE_KEY = "bainluck:guess:known-for-rodeo:v1";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isTime(value: unknown): value is string {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}

function isStoredCard(value: unknown, deck: KnownForDeck): value is KnownForCard {
  if (!isRecord(value)) return false;
  if (typeof value.personId !== "number" || !Number.isSafeInteger(value.personId)) return false;
  if (!isTime(value.shownAt) || !Array.isArray(value.choiceIds)) return false;
  const choices = value.choiceIds;
  if (
    choices.length !== 4 ||
    new Set(choices).size !== 4 ||
    !choices.every(id => typeof id === "string" && id.length > 0) ||
    typeof value.answerId !== "string" ||
    !choices.includes(value.answerId)
  ) {
    return false;
  }

  // Validate choices against loaded person records when present, while keeping cards
  // whose person lives in an as-yet-unloaded deck chunk.
  const person = deck.people.find(entry => entry.id === value.personId);
  if (person && !choices.every(id => person.choices.some(choice => choice.id === id))) {
    return false;
  }

  const answer = value.answer;
  return answer === null || (isRecord(answer) && answer.answerId === value.answerId &&
    typeof answer.pickedId === "string" && choices.includes(answer.pickedId) && isTime(answer.at));
}

export function readKnownForHistory(deck: KnownForDeck, totalPeople = deck.people.length): KnownForHistory {
  const raw = window.localStorage.getItem(KNOWN_FOR_STORAGE_KEY);
  if (raw === null) return { rides: [] };
  const value: unknown = JSON.parse(raw);
  const maxPeople = Math.max(deck.people.length, totalPeople);
  if (!isRecord(value) || !Array.isArray(value.rides) || !value.rides.every((ride, index, rides) => {
    if (!isRecord(ride) || !Array.isArray(ride.cards) || ride.cards.length === 0 ||
        ride.cards.length > maxPeople || !ride.cards.every(card => isStoredCard(card, deck))) return false;
    const cards = ride.cards as KnownForCard[];
    if (new Set(cards.map(card => card.personId)).size !== cards.length ||
        !cards.slice(0, -1).every(card => card.answer?.pickedId === card.answerId)) return false;
    const last = cards[cards.length - 1];
    const finished = last.answer !== null &&
      (last.answer.pickedId !== last.answerId || cards.length >= maxPeople);
    return finished ? isTime(ride.finishedAt) : ride.finishedAt === null && index === rides.length - 1;
  })) throw new Error("The saved rides could not be read.");
  return value as unknown as KnownForHistory;
}

export function saveKnownForChange(
  deck: KnownForDeck,
  change: (history: KnownForHistory) => KnownForHistory,
  totalPeople = deck.people.length,
): Promise<KnownForHistory> {
  const save = () => {
    const previous = readKnownForHistory(deck, totalPeople);
    const next = change(previous);
    if (next !== previous) window.localStorage.setItem(KNOWN_FOR_STORAGE_KEY, JSON.stringify(next));
    return next;
  };

  // Serialize the whole read and write when two tabs are playing the same ride.
  return navigator.locks ? navigator.locks.request(KNOWN_FOR_STORAGE_KEY, save) : Promise.resolve().then(save);
}
