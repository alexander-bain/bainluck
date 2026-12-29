// The words on an ad visitor's five-card score that offer one card to a friend, in three versions
// shown side by side to find out which one gets sent (#15273).
//
//   a  names the card and why it was picked: "Your biggest miss"
//   b  asks who they know, instead of whether "a friend" would get it
//   c  sends the score with the card, as people post a score in a group chat
//
// Every version sends one card and the same link. Only the words and the link's tag differ.

import { FIVE_CARD_SURPRISE_TAG, questionInWords, questionShareText } from "./oneQuestion";
import type { CardToSend } from "./surprise";
import type { PackCard } from "./types";

/** The name these versions are counted under (`versions.ts`). A new set of words takes the next number. */
export const INVITE_TEST = "share_1";
export const INVITE_VERSIONS = ["a", "b", "c"] as const;
export type InviteVersion = (typeof INVITE_VERSIONS)[number];

export interface Invite {
  /** Above the button. `extra` is left off on a short phone. */
  line: string;
  extra: string;
  button: string;
  /** What the friend reads. */
  message: string;
  /** On the link, so the friends each version brings are counted apart. */
  tag: string;
}

const WHY = { miss: "Your biggest miss", close: "The closest call" } as const;

function named(card: PackCard): string {
  return card.short.trim().replace(/[.?!]+$/, "");
}

/**
 * A score of none or all would tell the friend whether the pick beside it is right, so it is never
 * put next to one.
 */
export function scoreKeepsTheSecret(right: number, cards: number): boolean {
  return right > 0 && right < cards;
}

/** The score as a row of squares, right ones first, so it doesn't say which card was missed. */
export function scoreSquares(right: number, cards: number): string {
  return "🟩".repeat(right) + "⬜".repeat(cards - right);
}

export function fiveCardInvite({
  version,
  card,
  pick,
  index,
  offered,
  right,
  cards,
}: {
  version: InviteVersion;
  card: PackCard;
  pick: number;
  index: number;
  offered: CardToSend;
  right: number;
  cards: number;
}): Invite {
  const isOffered = index === offered.index;
  const tag = version === "a" ? FIVE_CARD_SURPRISE_TAG : `${FIVE_CARD_SURPRISE_TAG}_${version}`;
  const message = questionShareText(card, pick);

  if (version === "b") {
    return { line: `${named(card)}.`, extra: "Who do you know who'd get it wrong?", button: "Send it to them", message, tag };
  }
  if (version === "c" && scoreKeepsTheSecret(right, cards)) {
    const start = `They start with: ${named(card)}.`;
    return {
      // A card they chose themselves is named on every phone, so the change shows.
      line: isOffered ? `You got ${right} of ${cards}. Can a friend beat that?` : start,
      extra: isOffered ? start : `Can they beat your ${right} of ${cards}?`,
      button: "Send my score and one card",
      message: `I got ${right} of ${cards} on Oddly Fun ${scoreSquares(right, cards)} Can you beat me? Start with this one. ${questionInWords(card)}`,
      tag,
    };
  }
  return {
    line: `${isOffered ? WHY[offered.why] : `Card ${index + 1}`}: ${named(card)}.`,
    extra: "Would a friend get it?",
    button: "Ask a friend that one",
    message,
    tag,
  };
}
