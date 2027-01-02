// What someone back for today's game got yesterday, in one line for the top of card 1 (#15273).
//
// It is read from the games this browser already keeps (470: A). The answers are scored on
// yesterday's cards, which are asked for as anyone can. Nothing about the player is sent or stored,
// and a browser with no finished five cards from yesterday asks for nothing.
//
// Also which earlier day this browser last answered cards on, for what has happened to them since.

import { fetchTodayPack } from "./api";
import { stepScore, totalPoints } from "./engine";
import { loadGame, loadGuessLastSignedIn, savedAloneWithFirst, savedCardNumbers } from "./storage";

const DAY = /^\d{4}-\d{2}-\d{2}$/;
/** Five cards are a day's game (570: A). */
const A_GAME = 5;
const LONGEST_STREAK = 400;
/** Older cards are mostly over, and nobody remembers what they said. */
const LOOK_BACK_DAYS = 14;

export const dayBefore = (day: string) => new Date(Date.parse(`${day}T00:00:00Z`) - 86_400_000).toISOString().slice(0, 10);

/** Days in a row up to `day` with five cards played on this browser. */
export function daysInARow(day: string): number {
  let count = 0;
  for (let at = day; count < LONGEST_STREAK && savedAloneWithFirst(at, A_GAME); at = dayBefore(at)) count += 1;
  return count;
}

/** The last day before `today` with a card answered in this browser, and which cards those were. */
export function lastDayAnswered(today: string): { day: string; cardNumbers: number[] } | null {
  if (!DAY.test(today)) return null;
  let day = today;
  for (let back = 0; back < LOOK_BACK_DAYS; back += 1) {
    day = dayBefore(day);
    const cardNumbers = savedCardNumbers(day);
    if (cardNumbers.length > 0) return { day, cardNumbers };
  }
  return null;
}

const asked = new Map<string, Promise<string | null>>();

/** Forget everything, as a fresh page does. */
export function resetGreetingForTests(): void {
  asked.clear();
}

/** The line for the day before `gameDay`. Null, never an error, when there is nothing to say. */
export function yesterdayLine(gameDay: string): Promise<string | null> {
  const before = asked.get(gameDay);
  if (before) return before;
  const line = readLine(gameDay).catch(() => null);
  asked.set(gameDay, line);
  return line;
}

async function readLine(gameDay: string): Promise<string | null> {
  if (!DAY.test(gameDay)) return null;
  const yesterday = dayBefore(gameDay);
  const inARow = daysInARow(yesterday);
  if (inARow === 0) return null;

  const { pack, pack_version: version } = await fetchTodayPack(yesterday);
  const game = pack.id === yesterday ? loadGame(pack) : null;
  // The day's cards changed after they were answered, so the score would be on other cards.
  if (!game || game.packChanged || (game.packVersion && version && game.packVersion !== version)) return null;

  // An account counts days from every device, which this browser can't see.
  const today = loadGuessLastSignedIn() ? "" : ` Day ${inARow + 1}!`;
  const me = game.here[0];
  if (game.phase === "results") return `You scored ${totalPoints(pack, me)} yesterday.${today}`;
  const { right, cards } = stepScore(pack, me, 0);
  return right === 0 ? `Welcome back!${today}` : `You got ${right} of ${cards} yesterday.${today}`;
}
