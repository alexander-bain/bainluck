/**
 * The AI bots' games on the day's fifteen cards (#15273).
 *
 * Fable, Astra and Gemini each play once at night, with nothing to look things up in. This only reads
 * what they answered. The score is worked out here with the same scoring as a player's. They are on no
 * leaderboard. A bot whose game is missing or can't be read is left out, and with none nothing is shown.
 *
 * A signed-in player's record against them comes with their other stats. A browser where one was asked
 * for or shown gets the bots' scores every day from then on, whatever version or link it opens with.
 * That is one mark in this browser and is never sent. Another holds the last day whose results showed
 * the bots, or the day they were promised by an ad, so that a game reopened in a new tab, which has no
 * version, still shows them.
 */

import { API_URL } from "../api";
import type { GuessBotsRecord } from "./api";
import { emptyEntry, isValidGuess, totalPoints } from "./engine";
import type { GamePack } from "./types";

export interface BotGame {
  key: string;
  name: string;
  points: number;
  answers: number[];
  /** One line on each card, or nothing where the bot gave none that can be shown. */
  reasons: string[];
}

function readBot(pack: GamePack, raw: unknown): BotGame | null {
  const { key, name, answers, reasons } = (raw ?? {}) as Record<string, unknown>;
  const cards = pack.cards.length;
  if (typeof key !== "string" || typeof name !== "string") return null;
  if (!Array.isArray(answers) || !Array.isArray(reasons) || answers.length !== cards || reasons.length !== cards) return null;
  if (!pack.cards.every((card, i) => typeof answers[i] === "number" && isValidGuess(card, answers[i]))) return null;
  return {
    key,
    name,
    points: totalPoints(pack, { ...emptyEntry(pack, name, "house"), guesses: answers }),
    answers,
    reasons: reasons.map((line) => (typeof line === "string" ? line : "")),
  };
}

/** `fresh` asks the server even when this browser holds a reply from the last few minutes. */
export async function loadBots(pack: GamePack, fresh = false): Promise<BotGame[]> {
  try {
    const res = await fetch(`${API_URL}/api/guess/bots?day=${encodeURIComponent(pack.id)}`, {
      credentials: "omit",
      cache: fresh ? "no-cache" : "default",
    });
    if (!res.ok) return [];
    const { bots } = (await res.json()) as { bots?: unknown };
    return Array.isArray(bots) ? bots.map((raw) => readBot(pack, raw)).filter((bot): bot is BotGame => bot !== null) : [];
  } catch {
    return [];
  }
}

export const BOTS_RECORD_STORE = "bl_guess_bots_record";

export function keepBotsRecord(): void {
  try {
    window.localStorage.setItem(BOTS_RECORD_STORE, "1");
  } catch {
    // Storage is blocked: the bots show as they would have.
  }
}

export function keepsBotsRecord(): boolean {
  try {
    return typeof window !== "undefined" && window.localStorage.getItem(BOTS_RECORD_STORE) === "1";
  } catch {
    return false;
  }
}

export const BOTS_MET_STORE = "bl_guess_bots_met";

export function keepBotsMet(day: string): void {
  try {
    window.localStorage.setItem(BOTS_MET_STORE, day);
  } catch {
    // Storage is blocked: only this tab shows them.
  }
}

export function metBotsOn(day: string): boolean {
  try {
    return typeof window !== "undefined" && window.localStorage.getItem(BOTS_MET_STORE) === day;
  } catch {
    return false;
  }
}

/** "AI bots Fable, Astra and Gemini". */
export function aiBots(names: readonly string[]): string {
  if (names.length === 1) return `AI bot ${names[0]}`;
  return `AI bots ${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/**
 * On the five-card score of someone an ad promised the bots to: who they are, and where to see how they
 * did. Never how they did, which nobody is told before the last card. Null with no bot to name.
 */
export function botsPlayedLine(names: readonly string[], cards: number): string | null {
  if (names.length === 0) return null;
  return `${aiBots(names)} played these same cards. Can you beat ${names.length === 1 ? "it" : "them"}? See after card ${cards}.`;
}

export function botsRecordLine({ beat_days: beaten, total_days: days }: GuessBotsRecord): string {
  return `You've beaten every AI bot on ${beaten} of ${days} ${days === 1 ? "day" : "days"} so far.`;
}

/** Only a higher score beats a bot. */
export function botsHeadline(mine: number, bots: readonly BotGame[]): string {
  const beaten = bots.filter((bot) => mine > bot.points);
  if (bots.length === 1) {
    if (beaten.length === 1) return `You beat ${bots[0].name}!`;
    return mine === bots[0].points ? `You tied ${bots[0].name}.` : `${bots[0].name} beat you today.`;
  }
  if (beaten.length === bots.length) return bots.length === 2 ? "You beat both AI bots!" : `You beat all ${bots.length} AI bots!`;
  if (beaten.length > 0) return `You beat ${beaten.map((bot) => bot.name).join(" and ")}.`;
  const tied = bots.filter((bot) => mine === bot.points);
  return tied.length > 0 ? `You tied ${tied.map((bot) => bot.name).join(" and ")}.` : "The AI bots beat you today.";
}
