// A friend who came from one sent card plays the first five, and can send their score back (#15273).
//
// The link holds the day and how many of the five they got (`five`), and nothing else about them. It
// is read beside the game kept in the other person's own browser, so the two scores stand together
// and no score is stored anywhere else.

import { buildOutgoingShareUrl } from "../share";
import { stepIsTaps, stepScore } from "./engine";
import type { GamePack, PlayerEntry } from "./types";

/** Goes on the link, so whoever opens it is counted on a row of their own. */
export const SCORE_BACK_TAG = "score_back";

/** How many of the first five this player got. Null until all five are answered. */
export function fiveCardScore(pack: GamePack, player: PlayerEntry | undefined): number | null {
  if (!player || !stepIsTaps(pack, 0)) return null;
  const { right, answered, cards } = stepScore(pack, player, 0);
  return answered === cards ? right : null;
}

/** `five` as a link carries it: 0 to 5. Null for anything else. */
export function readFive(raw: string | null | undefined): number | null {
  return typeof raw === "string" && /^[0-5]$/.test(raw) ? Number(raw) : null;
}

/** The score a friend sent, when the link is whole and for the day it opened. */
export function friendScoreFrom(params: URLSearchParams, pack: GamePack): number | null {
  if (params.get("c") !== "invite" || params.has("group") || params.has("ask")) return null;
  const five = readFive(params.get("five"));
  return params.get("day") === pack.id && five !== null && five <= pack.perRound && stepIsTaps(pack, 0) ? five : null;
}

export function scoreBackText(score: number, cards: number): string {
  return `I got ${score} of ${cards} on the first ${cards} cards. What did you get?`;
}

export function scoreBackUrl(pack: GamePack, score: number): string {
  return buildOutgoingShareUrl({
    path: "/guess",
    surface: "game",
    contentType: "game",
    itemId: pack.id,
    params: { c: "invite", day: pack.id, five: String(score), utm_content: SCORE_BACK_TAG },
  });
}

/** Who is ahead, in one line. */
export function compareScores(mine: number, theirs: number): string {
  if (mine === theirs) return "A tie.";
  return mine > theirs ? "You win this one." : "Your friend wins this one.";
}
