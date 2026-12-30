// The card tomorrow's game opens on, in one line, for an ad visitor's five-card score (#15273).
//
// The server says it only when it is settled (`guess_tomorrow.py`). Any other answer, a slow one
// included, means that the score says nothing about tomorrow. Nothing about the player is sent.

import { isDay } from "./remindTomorrow";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const LONGEST = 120;

const asked = new Map<string, Promise<string | null>>();
const known = new Map<string, string>();

/** Forget everything, as a fresh page does. */
export function resetTomorrowFirstForTests(): void {
  asked.clear();
  known.clear();
}

const dayAfter = (day: string) => new Date(Date.parse(`${day}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10);

/** The line for the day after `gameDay`, if it has arrived. */
export const tomorrowFirst = (gameDay: string): string | null => known.get(gameDay) ?? null;

/** Asks once a page load. Null, never an error, when there is nothing to name. */
export function askTomorrowFirst(gameDay: string): Promise<string | null> {
  const before = asked.get(gameDay);
  if (before) return before;
  const answer = (async () => {
    try {
      if (!isDay(gameDay)) return null;
      const res = await fetch(`${API_URL}/api/guess/tomorrow`, { credentials: "omit" });
      if (!res.ok) return null;
      const { day, short } = (await res.json()) as { day?: unknown; short?: unknown };
      // Past midnight Pacific, the server's tomorrow is not the day after this game.
      if (day !== dayAfter(gameDay) || typeof short !== "string" || !short || short.length > LONGEST) return null;
      known.set(gameDay, short);
      return short;
    } catch {
      return null;
    }
  })();
  asked.set(gameDay, answer);
  return answer;
}
