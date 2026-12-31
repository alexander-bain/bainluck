// The offer on an ad visitor's five-card score to send one card to a friend, in three versions
// shown at the same time to find out which one gets sent (#15273). They differ in what is offered,
// not only in the words:
//
//   a  one card to talk about: its name, why it was picked, and "Ask a friend that one"
//   b  a text message, already written: the message itself in a bubble, and a tap opens Messages
//   c  a challenge: "You 3, Friend ?", and the score goes with the card
//
// Every version sends one card on the same kind of link, so the friend's side is the same.

import { FIVE_CARD_SURPRISE_TAG, questionInWords, questionShareText } from "./oneQuestion";
import type { CardToSend } from "./surprise";
import type { PackCard } from "./types";

/** The name these versions are counted under (`versions.ts`). A new set takes the next number. */
export const INVITE_TEST = "share_1";
export const INVITE_VERSIONS = ["a", "b", "c"] as const;
/** On a link sent from the score behind the bar, so its friends aren't counted for version a. */
export const FIVE_CARD_BAR_TAG = `${FIVE_CARD_SURPRISE_TAG}_bar`;
/** On a link sent by a visit that isn't in the test, such as the score opened again in a new tab. */
export const FIVE_CARD_OTHER_TAG = `${FIVE_CARD_SURPRISE_TAG}_other`;
export type InviteVersion = (typeof INVITE_VERSIONS)[number];

export interface Invite {
  look: "card" | "text" | "challenge";
  /** Above the button. It always names the card that will be sent. */
  line: string;
  /** After `line`, left off on a short phone. */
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
  const tag = version === "a" ? FIVE_CARD_SURPRISE_TAG : `${FIVE_CARD_SURPRISE_TAG}_${version}`;
  const message = questionShareText(card, pick);

  if (version === "b") {
    return { look: "text", line: message, extra: "", button: "Send it to a friend", message, tag };
  }
  if (version === "c" && scoreKeepsTheSecret(right, cards)) {
    return {
      look: "challenge",
      line: `They start with: ${named(card)}.`,
      extra: "",
      button: "Challenge a friend",
      message: `I got ${right} of ${cards} on Oddly Fun ${scoreSquares(right, cards)} Can you beat me? Start with this one. ${questionInWords(card)}`,
      tag,
    };
  }
  return {
    look: "card",
    line: `${index === offered.index ? WHY[offered.why] : `Card ${index + 1}`}: ${named(card)}.`,
    extra: "Would a friend get it?",
    button: "Ask a friend that one",
    message,
    tag,
  };
}
