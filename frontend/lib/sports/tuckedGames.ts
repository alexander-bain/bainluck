/**
 * #14727 (rulings 267: A, 268: A and 645) — THE GAMES THE SPORTS PAGE FOLDS AWAY.
 *
 * The server marks a game from a league few people follow
 * (`sports_all_tucked`, `backend/app/utils/sports_all_order.py`) and leaves the
 * mark off when the reader follows a side or pinned the game. This page never
 * read the mark, so at 5:40 AM PT on Dec 23 every one of the first 22 seats was
 * a marked game, drawn like any other.
 *
 * No game is dropped (Call 266). The marked ones sit behind one row at the end
 * of Live Now and of Upcoming, and a tap draws them in place. The words are the
 * ones approved with pictures on #13013 (268: A):
 *
 *   6 more live games                   all one sport: that sport's own word
 *   6 more live                         a mix: no noun, a tennis match is not a game
 *   Challenger tennis, Brasileirão, AHL     up to three leagues, most games first
 *   Challenger tennis, AHL, and 2 more      four or more: two names, then a count
 */

import type { FeedEventData, FeedItem } from "@/lib/types";
import { getSportLabel } from "@/lib/sportCategories";

/** Did the server fold this card away? Only games carry the mark. */
export function isTuckedGame(item: FeedItem): boolean {
  return item.type === "event" && (item.data as FeedEventData).sports_all_tucked === true;
}

/**
 * The sections that fold: the two the owner approved. Their keys are also the
 * words the row says ("6 more live", "8 more upcoming").
 */
const FOLDING_SECTIONS: ReadonlySet<string> = new Set(["live", "upcoming"]);

/** A section's cards, split into the ones drawn and the ones behind the row. */
export function splitTuckedGames(
  sectionKey: string,
  items: FeedItem[],
): { main: FeedItem[]; tucked: FeedItem[] } {
  const tucked = FOLDING_SECTIONS.has(sectionKey) ? items.filter(isTuckedGame) : [];
  if (tucked.length === 0) return { main: items, tucked };
  return { main: items.filter((item) => !isTuckedGame(item)), tucked };
}

/**
 * What one contest is called, by the first part of the sport key. A sport that
 * is not listed gets no noun: "6 more live" is true of anything.
 */
const CONTEST_WORDS: Record<string, readonly [one: string, many: string]> = {
  tennis: ["match", "matches"],
  soccer: ["match", "matches"],
  cricket: ["match", "matches"],
  rugby: ["match", "matches"],
  rugbyleague: ["match", "matches"],
  rugbyunion: ["match", "matches"],
  handball: ["match", "matches"],
  icehockey: ["game", "games"],
  basketball: ["game", "games"],
  americanfootball: ["game", "games"],
  baseball: ["game", "games"],
  aussierules: ["game", "games"],
  lacrosse: ["game", "games"],
  boxing: ["fight", "fights"],
  mma: ["fight", "fights"],
};

/** How many leagues the second line names before it counts the rest (268: A). */
const MAX_LEAGUES_NAMED = 3;

export interface TuckedGamesLabel {
  /** "6 more live games", or "6 more live" for a mix of sports. */
  headline: string;
  /** "AHL, SHL", or "" when no card names its league. */
  leagues: string;
}

/** The two lines of the row, from the cards behind it. */
export function tuckedGamesLabel(sectionKey: string, tucked: FeedItem[]): TuckedGamesLabel {
  const sports = new Set<string>();
  const gamesByLeague = new Map<string, number>();
  for (const item of tucked) {
    const { sport, sport_name } = item.data as FeedEventData;
    sports.add((sport ?? "").split("_")[0]);
    // The card's own label (`EventCard183A`), so the row and the cards behind
    // it can never call one league two things.
    const league = getSportLabel(sport ?? "", sport_name).trim();
    if (league) gamesByLeague.set(league, (gamesByLeague.get(league) ?? 0) + 1);
  }

  const words = sports.size === 1 ? CONTEST_WORDS[[...sports][0]] : undefined;
  const count = `${tucked.length} more ${sectionKey}`;
  const headline = words ? `${count} ${words[tucked.length === 1 ? 0 : 1]}` : count;

  // A stable sort: leagues with as many games keep the served order.
  const names = [...gamesByLeague.entries()].sort((a, b) => b[1] - a[1]).map(([name]) => name);
  const leagues =
    names.length <= MAX_LEAGUES_NAMED
      ? names.join(", ")
      : `${names.slice(0, MAX_LEAGUES_NAMED - 1).join(", ")}, and ${names.length - MAX_LEAGUES_NAMED + 1} more`;

  return { headline, leagues };
}
