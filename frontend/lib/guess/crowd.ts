/**
 * How everyone does on the first ten cards of the day (#15273).
 *
 * A player who answers card 10 adds one number to the day's totals: how many of the ten they got.
 * Nothing sent says who or which device this is, or what was answered. That it was sent is written
 * down only in this browser, so playing the same day again adds nothing.
 *
 * The average is always from real games. The server says whether it is today's or, while few people
 * have got to card 10, the past week's, and has none when both are too few. Then nothing is shown.
 */

import { API_URL } from "../api";
import { fullPoints, isTap, pointsFor } from "./engine";
import type { GamePack } from "./types";

export const CROWD_CARDS = 10;
export const CROWD_SENT_KEY = "bl_guess_crowd_sent";

export interface Crowd {
  source: "today" | "week";
  average: number;
}

/** How many of the first ten were right. Null until all ten are answered, or if any isn't a tap card. */
export function rightOfFirstTen(pack: GamePack, guesses: readonly (number | null)[]): number | null {
  const cards = pack.cards.slice(0, CROWD_CARDS);
  if (cards.length < CROWD_CARDS || !cards.every((card, i) => isTap(card) && typeof guesses[i] === "number")) return null;
  return cards.filter((card, i) => pointsFor(card, guesses[i] ?? null) === fullPoints(card)).length;
}

/** Adds this game to the day's totals, once a day in this browser. A count that fails is let go. */
export function addToCrowd(day: string, right: number): void {
  try {
    if (window.localStorage.getItem(CROWD_SENT_KEY) === day) return;
    window.localStorage.setItem(CROWD_SENT_KEY, day);
    void Promise.resolve(
      fetch(`${API_URL}/api/guess/crowd`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ day, cards: CROWD_CARDS, right }),
        keepalive: true,
        credentials: "omit",
      }),
    ).catch(() => {});
  } catch {
    // A browser that can't write down that it sent one sends none.
  }
}

/** The average to beat, or null when there is none to show. */
export async function loadCrowd(day: string): Promise<Crowd | null> {
  try {
    const res = await fetch(`${API_URL}/api/guess/crowd?day=${encodeURIComponent(day)}`, { credentials: "omit" });
    if (!res.ok) return null;
    const { source, average } = (await res.json()) as { source?: unknown; average?: unknown };
    if ((source !== "today" && source !== "week") || typeof average !== "number") return null;
    return { source, average };
  } catch {
    return null;
  }
}

export function crowdVerdict(right: number, { average }: Crowd): string {
  if (right > average) return "You beat the crowd!";
  return right < average ? "The crowd is ahead of you." : "You tied the crowd.";
}

export function crowdAverageLine({ source, average }: Crowd): string {
  return source === "today"
    ? `Today, people get ${average} of ${CROWD_CARDS} on average.`
    : `Over the past week, people got ${average} of ${CROWD_CARDS} on average.`;
}
