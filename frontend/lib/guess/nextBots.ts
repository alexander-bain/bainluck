/**
 * The AI bots as a reason to come back, on an ad visitor's five-card score (#15273).
 *
 * The bots play a day's cards just after midnight Pacific, once those cards are final, which is also
 * when Pure Luck's picks are drawn. Until then nobody has a score on them, so the line says only who plays next, never how they do. It names the
 * bots that played today's cards and nothing about the next ones.
 *
 * Whoever read it has the bots' scores in their results the next day, in any version, so that the line
 * stays true. That day is kept in this browser, beside today's if it was told of that too, and is
 * never sent.
 */

import { nextGameWhen, remindDay } from "./remindDay";
import { isDay } from "./remindTomorrow";
import { pacificTodayPackId } from "./storage";

export const BOTS_NEXT_STORE = "bl_guess_bots_next";

/** The line under the score, or null when there is nothing true to say. */
export function nextBotsLine(gameDay: string, names: readonly string[], cards: number, now: Date = new Date()): string | null {
  const day = remindDay(gameDay, now);
  // A page left open past midnight Pacific: the next game is out.
  if (names.length === 0 || day === null || pacificTodayPackId(now) !== gameDay) return null;
  const who =
    names.length === 1 ? `AI bot ${names[0]}` : `AI bots ${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  return `Pure Luck and ${who} play the next ${cards} cards overnight. Come back ${nextGameWhen(day, now)} and see if you can beat them.`;
}

function daysTold(): string[] {
  const kept: unknown = JSON.parse(window.localStorage.getItem(BOTS_NEXT_STORE) ?? "[]");
  return Array.isArray(kept) ? kept.filter((day): day is string => typeof day === "string") : [];
}

/** This browser was told about the game after this one. What it was told about this one still holds. */
export function keepNextBots(gameDay: string): void {
  try {
    if (!isDay(gameDay)) return;
    const next = new Date(Date.parse(`${gameDay}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10);
    const today = wasToldOfBots(gameDay) ? [gameDay] : [];
    window.localStorage.setItem(BOTS_NEXT_STORE, JSON.stringify([...today, next]));
  } catch {
    // Storage is blocked: the next day's results are the usual ones.
  }
}

/** Whether this browser was told, the day before, that the bots would play this day's cards. */
export function wasToldOfBots(gameDay: string): boolean {
  try {
    return typeof window !== "undefined" && daysTold().includes(gameDay);
  } catch {
    return false;
  }
}
