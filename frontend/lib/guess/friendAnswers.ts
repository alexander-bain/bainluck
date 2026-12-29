// Answers to cards 2 to 5 that came from friends' links (#15273), kept on this phone from the moment
// they are tapped. The result is on screen from then on, so the first answer is the one that counts:
// opening the link again, or leaving before the game starts, never asks for another.

import { isValidGuess } from "./engine";
import type { FriendQuestion } from "./oneQuestion";
import type { GamePack } from "./types";

const slotFor = (packId: string) => `bainluck_guess_friend_answers:${packId}`;

/** The answers waiting for this day's game. One given to a card that has since changed is left out. */
export function loadFriendAnswers(pack: GamePack): FriendQuestion[] {
  if (typeof window === "undefined") return [];
  try {
    const raw: unknown = JSON.parse(window.localStorage.getItem(slotFor(pack.id)) ?? "[]");
    return (Array.isArray(raw) ? raw : []).flatMap((entry) => {
      const { index, pick, cardId } = (entry ?? {}) as Record<string, unknown>;
      if (typeof index !== "number" || typeof pick !== "number") return [];
      const card = pack.cards[index];
      return card && card.id === cardId && isValidGuess(card, pick) ? [{ index, pick }] : [];
    });
  } catch {
    return [];
  }
}

/** `known` with any answer added that this phone has stored since, perhaps from another tab. */
export function withStoredAnswers(pack: GamePack, known: FriendQuestion[]): FriendQuestion[] {
  const added = loadFriendAnswers(pack).filter((stored) => !known.some((old) => old.index === stored.index));
  return added.length > 0 ? [...known, ...added] : known;
}

/** Keeps an answer, unless that card already has one. Returns the pick that stands. */
export function saveFriendAnswer(pack: GamePack, answer: FriendQuestion): number {
  const kept = loadFriendAnswers(pack);
  const first = kept.find((old) => old.index === answer.index);
  if (first) return first.pick;
  try {
    const entries = [...kept, answer].map((entry) => ({ ...entry, cardId: pack.cards[entry.index].id }));
    window.localStorage.setItem(slotFor(pack.id), JSON.stringify(entries));
  } catch {
    // A browser that refuses storage still plays. The page hands the answer to the game itself.
  }
  return answer.pick;
}

export function clearFriendAnswers(packId: string): void {
  try {
    window.localStorage.removeItem(slotFor(packId));
  } catch {
    // Nothing was kept.
  }
}
