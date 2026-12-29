// Apart from `remindTomorrow.ts`, which the server's calendar file uses too: this needs the game's own clock.

import { isDay, REMIND_HOUR } from "./remindTomorrow";
import { pacificTodayPackId } from "./storage";

/**
 * The day of the reminder: today or tomorrow on the phone's own clock, whichever is first to have
 * the next game out at 9 AM. Null where neither does. The game changes at midnight Pacific, so more
 * than nine hours ahead of that (Athens), tomorrow at 9 AM can still be the game they just played.
 *
 * `offset` is the phone's minutes ahead of UTC.
 */
export function remindDay(gameDay: string, now: Date = new Date(), offset: number = -now.getTimezoneOffset()): string | null {
  const played = isDay(gameDay) ? gameDay : pacificTodayPackId(now);
  const local = new Date(now.getTime() + offset * 60_000);
  for (const ahead of [0, 1]) {
    const nine = new Date(Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate() + ahead, REMIND_HOUR));
    const at = new Date(nine.getTime() - offset * 60_000);
    if (at.getTime() > now.getTime() && pacificTodayPackId(at) > played) return nine.toISOString().slice(0, 10);
  }
  return null;
}
