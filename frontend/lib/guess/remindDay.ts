// Apart from `remindTomorrow.ts`, which the server's calendar file uses too: this needs the game's own clock.

import { isDay, REMIND_HOUR } from "./remindTomorrow";
import { pacificTodayPackId } from "./storage";

/**
 * The day of the reminder: today or tomorrow on the phone's own clock, whichever is first to have
 * the next game out at 9 AM. Null where neither does. The game changes at midnight Pacific, so more
 * than nine hours ahead of that (Athens), tomorrow at 9 AM can still be the game they just played.
 *
 * `offsetAt` is the phone's minutes ahead of UTC at a moment: its clock can change overnight.
 */
export function remindDay(
  gameDay: string,
  now: Date = new Date(),
  offsetAt: (at: Date) => number = (at) => -at.getTimezoneOffset(),
): string | null {
  const played = isDay(gameDay) ? gameDay : pacificTodayPackId(now);
  const offset = offsetAt(now);
  const local = new Date(now.getTime() + offset * 60_000);
  for (const ahead of [0, 1]) {
    const nine = new Date(Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate() + ahead, REMIND_HOUR));
    // Clocks change in the small hours, so the offset near 9 AM is the one at 9 AM.
    const at = new Date(nine.getTime() - offsetAt(new Date(nine.getTime() - offset * 60_000)) * 60_000);
    if (at.getTime() > now.getTime() && pacificTodayPackId(at) > played) return nine.toISOString().slice(0, 10);
  }
  return null;
}

/** Past midnight on the East Coast the game is still yesterday's, and the next one is this morning's. */
export function nextGameWhen(day: string, now: Date = new Date()): "this morning" | "tomorrow" {
  const [year, month, date] = day.split("-").map(Number);
  const today = now.getFullYear() === year && now.getMonth() + 1 === month && now.getDate() === date;
  return today ? "this morning" : "tomorrow";
}

export const remindLabel = (day: string, now: Date = new Date()): string => `Remind me ${nextGameWhen(day, now)}`;
