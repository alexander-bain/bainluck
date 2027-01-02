// One question sent to a friend with the sender's own pick (#15273).
//
// Most often it is card 1, the day's lead question, so the friend answers it as the first card of
// the real game and carries on from there. From an ad visitor's five-card score it can be any of the
// five (`card`), and the friend answers that one before the game (`FriendCard.tsx`). The link says
// which day it was, which card, and which answer the sender tapped (`ask`): no name, no score, none of
// their other answers.
//
// A dare's link can also hold the code of a board (`rival`, see `rivalBoard.ts`). Once the sender has
// finished all fifteen, their board name, answers and score are on that board, and anyone with the code
// can read them. So wherever a link with a code is sent from, the page says so right under the button.

import { buildOutgoingShareUrl } from "../share";
import { fullGuess, guessLabel, isTap, isValidGuess, pointsFor } from "./engine";
import type { GamePack, PackCard } from "./types";

/** Goes on the link, so friends who arrive from it are counted on a row of their own. */
export const ONE_QUESTION_TAG = "one_question";
/** One of the first five from an ad visitor, sent from the answer that had just surprised them. */
export const CARD_SURPRISE_TAG = "card_surprise";
/** The same, for a friend who opened an earlier day's question and went on to today's game. */
export const ONE_QUESTION_NEXT_TAG = "one_question_next";

/** The same, for a friend who had already answered that question here before they opened the link. */
export const ONE_QUESTION_BACK_TAG = "one_question_back";

/** The same, for someone sent the question by a friend who had been sent it too. */
export const ONE_QUESTION_PASSED_ON_TAG = "one_question_passed_on";

/** The same, for someone sent a single highlight card from the 15-card results screen. */
export const RESULTS_HIGHLIGHT_TAG = "results_highlight";

/** The same, for someone dared with a card right where its answer shocked the player, or they nailed it. */
export const DARE_TAG = "dare";

/** The same, sent by somebody from an ad, on one of cards 6 to 15. */
export const DARE_AD_TAG = "dare_ad";

/** The same, for someone dared with the hardest of the first five, from the screen after them. */
export const DARE_FIVE_TAG = "dare_five";

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/** The words with an end to them, unless they have one already. */
function finished(words: string): string {
  const text = words.trim();
  return /[?.!]$/.test(text) ? text : `${text}.`;
}

/** Words that end in a shortened one, like "the U.S.", "Jr." or "Dec.", keep its full stop. */
const ENDS_SHORTENED = /(?:\.\p{L}|\b(?:Jr|Sr|Inc|Ltd|Co|Corp|Bros|St|etc|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec))\.$/u;

/** The words with what is asked about them in place of their own end. */
function asked(words: string, ask: string): string {
  const said = words.replace(/[?!:]+$/, "");
  return `${ENDS_SHORTENED.test(said) ? said : said.replace(/[?!:.]+$/, "")}${ask}`;
}

/**
 * The question in words that make sense in a text message, with no number that gives it away. Most cards
 * are worded as if the thing had happened. By itself in a message that reads as news, so it always asks.
 */
export function questionInWords(card: PackCard): string {
  const prompt = card.prompt.trim();
  switch (card.kind) {
    case "versus": {
      // A pair's own short line is written to be read: "The 49ers win the Super Bowl, or the U.S.
      // confirms aliens exist". Without one, the two buttons' short names stand in.
      const pair = card.short.includes(", or ") ? card.short : card.options.map((option) => option.short).join(", or ");
      return `${asked(prompt, "?")} ${finished(pair)}`;
    }
    case "side":
      return asked(prompt, ": above or below a 50% chance?");
    case "chance":
      if (prompt.endsWith("?")) return prompt;
      return asked(prompt, ": what's the chance?");
    case "four":
      return asked(prompt, ": what's the chance?");
    default:
      return asked(prompt, "?");
  }
}

/**
 * A pick the way a person would say it, with its full stop. The two things on a pair are named in
 * headline words ("U.S. confirms aliens"), so they are quoted.
 */
export function pickInWords(card: PackCard, pick: number): string {
  const label = guessLabel(card, pick);
  if (card.kind === "versus") return `“${finished(label)}”`;
  return finished(card.kind === "side" ? label.toLowerCase() : label);
}

/** What the player sends. It holds their pick and never says whether it was right. */
export function questionShareText(card: PackCard, pick: number): string {
  return `${questionInWords(card)} I said ${pickInWords(card, pick)} What do you think?`;
}

/**
 * What a dare says. Most dares are offered after a miss, so the pick would give the answer away: of two
 * things, it is the other one. The friend sees it once they have answered.
 */
export function dareShareText(card: PackCard): string {
  return `${questionInWords(card)} I made my call. What's yours?`;
}

/**
 * Where a friend goes on to when the question they were sent was from an earlier day. It carries
 * the tags of any link we hand out, and stays on the site they are already on.
 */
export function todaysGameAfterQuestion(): string {
  const { pathname, search } = new URL(
    buildOutgoingShareUrl({
      path: "/guess",
      surface: "game",
      contentType: "game",
      itemId: "today",
      params: { from: "start", c: "invite", utm_content: ONE_QUESTION_NEXT_TAG },
    }),
  );
  return `${pathname}${search}`;
}

/** `ask` as a link carries it: a whole number 0 to 100 (no leading zero), or null for anything else. */
export function readAsk(raw: string | null | undefined): number | null {
  return typeof raw === "string" && /^(?:100|[1-9]?\d)$/.test(raw) ? Number(raw) : null;
}

/** `card` as a link carries it: 1 to 15. A link without one sends card 1. Null for anything else. */
export function readCardNumber(raw: string | null | undefined): number | null {
  if (raw === null || raw === undefined || raw === "") return 1;
  return /^(?:[1-9]|1[0-5])$/.test(raw) ? Number(raw) : null;
}

/** One card of a day's fifteen, by its place from 0, and the answer tapped or dialed on it. */
export interface FriendQuestion {
  index: number;
  pick: number;
}

/**
 * The card and answer a friend sent, or null when this link did not send one. A link is data from
 * a stranger, so the pick has to be a real answer to that card of that day.
 */
export function friendQuestionFrom(params: URLSearchParams, pack: GamePack): FriendQuestion | null {
  if (!ISO_DAY.test(params.get("day") ?? "") || params.get("day") !== pack.id) return null;
  const number = readCardNumber(params.get("card"));
  if (number === null) return null;
  const card = pack.cards?.[number - 1];
  const pick = readAsk(params.get("ask"));
  return card && (isTap(card) || card.kind === "chance") && isValidGuess(card, pick)
    ? { index: number - 1, pick }
    : null;
}

/** The link's own tags, moved to the row for friends who had already answered. */
export function alreadyAnsweredSearch(search: string): string {
  const params = new URLSearchParams(search);
  params.set("utm_content", ONE_QUESTION_BACK_TAG);
  return `?${params}`;
}

/** How the two answers compare, once the friend has given theirs. */
export function comparePicks(
  mine: number,
  theirs: number,
  right: number,
  card?: PackCard,
): string {
  if (card && !isTap(card)) {
    const myMiss = Math.abs(mine - right);
    const theirMiss = Math.abs(theirs - right);
    if (myMiss === theirMiss) return "You and your friend were tied.";
    return myMiss < theirMiss ? "You were closer." : "Your friend was closer.";
  }
  if (mine === theirs) return mine === right ? "You and your friend both got it." : "You and your friend both missed it.";
  if (mine === right) return "You got it. Your friend didn't.";
  if (theirs === right) return "Your friend got this one.";
  return "Neither of you got it.";
}

/** Who won this card and by how much. Level on points, the two answers are compared in words. */
export function winnerLine(card: PackCard, mine: number, theirs: number): string {
  const ahead = pointsFor(card, mine) - pointsFor(card, theirs);
  if (ahead === 0) return comparePicks(mine, theirs, fullGuess(card), card);
  const points = Math.abs(ahead) === 1 ? "1 point" : `${Math.abs(ahead)} points`;
  return ahead > 0 ? `You won by ${points}.` : `Your friend won by ${points}.`;
}
