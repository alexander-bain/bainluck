/**
 * #14515 (rulings 584: B and 593) — THE ROW OF DAYS ON THE SPORTS PAGE.
 *
 * Yesterday, Today, Tomorrow, then the days through Sunday. The days, the order
 * of the leagues and every word here are the iPhone's (`SportsDayRow14515.swift`
 * and `SportsLeagueBands401B.swift`), so the two show the same days and end a
 * day with the same line. Change them together.
 *
 * Nothing here reads the clock: the caller passes `now`.
 */

import type { FeedEventData, FeedItem } from "@/lib/types";
import { getSportLabel } from "@/lib/sportCategories";

export interface SportsDayPill {
  /** Days from today: -1 is yesterday. */
  offset: number;
  /** The reader's own calendar date, "2020-02-14": what the server and the address are given. */
  day: string;
  kind: "past" | "today" | "future";
  /** The word on the pill: "Yesterday", "Sat". */
  label: string;
  /** What a screen reader says: "Saturday, Feb 15". */
  spokenLabel: string;
  /** The day's name in the closing line: "Yesterday", "Saturday". */
  name: string;
}

const NAMED_DAYS: Record<number, string> = { [-1]: "Yesterday", 0: "Today", 1: "Tomorrow" };

/** A week ahead is as far as it goes: on a Sunday the row runs to the next one. */
const LAST_OFFSET = 7;

/** Yesterday, Today, Tomorrow and the days after it through the first Sunday that is not today. */
export function sportsDayPills(now: Date): SportsDayPill[] {
  const pills: SportsDayPill[] = [];
  for (let offset = -1; offset <= LAST_OFFSET; offset++) {
    // Noon, so a clock change in the night cannot move a day.
    const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset, 12);
    const words = (options: Intl.DateTimeFormatOptions) => date.toLocaleDateString("en-US", options);
    const named = NAMED_DAYS[offset];
    const spoken = words({ weekday: "long", month: "short", day: "numeric" });
    pills.push({
      offset,
      day: [
        String(date.getFullYear()).padStart(4, "0"),
        String(date.getMonth() + 1).padStart(2, "0"),
        String(date.getDate()).padStart(2, "0"),
      ].join("-"),
      kind: offset < 0 ? "past" : offset === 0 ? "today" : "future",
      label: named ?? words({ weekday: "short" }),
      spokenLabel: named ? `${named}, ${spoken}` : spoken,
      name: named ?? words({ weekday: "long" }),
    });
    if (offset >= 1 && date.getDay() === 0) break;
  }
  return pills;
}

/** 593, word for word. */
export const SPORTS_DAY_SEARCH_ROW = "Search any team or game";

/**
 * 593: "That's all for Yesterday · 18 finals", "That's all for Sunday · 24 games".
 * Nothing when the server cut the day's list short, because then it is not all.
 */
export function sportsDayClosingLine(
  pill: SportsDayPill,
  count: number,
  truncated = false,
): string | null {
  if (truncated) return null;
  const noun = pill.kind === "past" ? "final" : "game";
  return `That's all for ${pill.name} · ${count} ${noun}${count === 1 ? "" : "s"}`;
}

/** 401: B — the big leagues first, in this order. */
const BIG_LEAGUES = [
  "americanfootball_nfl",
  "basketball_nba",
  "baseball_mlb",
  "icehockey_nhl",
  "americanfootball_ncaaf",
  "basketball_ncaab",
  "basketball_wncaab",
  "basketball_wnba",
  "soccer_epl",
  "soccer_uefa_champs_league",
  "soccer_spain_la_liga",
  "soccer_italy_serie_a",
  "soccer_germany_bundesliga",
  "soccer_france_ligue_one",
  "soccer_usa_mls",
];

/** Then these sports, by the start of the key. Every other league comes after them. */
const THEN_SPORTS = ["soccer", "tennis_atp", "tennis_wta", "tennis", "golf", "mma", "boxing"];

export function sportsLeagueRank(sport: string): number {
  const big = BIG_LEAGUES.indexOf(sport);
  if (big >= 0) return big;
  const family = THEN_SPORTS.findIndex((prefix) => sport.startsWith(prefix));
  return BIG_LEAGUES.length + (family >= 0 ? family : THEN_SPORTS.length);
}

function leagueRank(sport: string): number {
  return sportsLeagueRank(sport);
}

export interface SportsDayLeague {
  key: string;
  /** The name its cards print, so the heading and the cards under it agree. */
  title: string;
  rank: number;
  games: FeedItem[];
}

/** 544: with nothing else to go on, the first five leagues are open and the rest are one line. */
export const SPORTS_DAY_OPEN_LEAGUES = 5;

/**
 * One day's games by league: big leagues first, the biggest game first inside
 * each (481: A). Every game the server sent is in here once, and nothing else is.
 */
export function sportsDayLeagues(items: FeedItem[]): SportsDayLeague[] {
  const seen = new Set<number>();
  const leagues = new Map<string, SportsDayLeague>();
  for (const item of items) {
    if (item.type !== "event") continue;
    const game = item.data as FeedEventData;
    if (seen.has(game.id)) continue;
    seen.add(game.id);
    const sport = (game.sport ?? "").trim().toLowerCase();
    const title = getSportLabel(sport, game.sport_name).trim() || "Sports";
    const rank = leagueRank(sport);
    // The rank is in the key because golf and tennis each have a "US Open".
    const key = `${rank}-${title}`;
    const league = leagues.get(key);
    if (league) league.games.push(item);
    else leagues.set(key, { key, title, rank, games: [item] });
  }
  const size = (item: FeedItem) => item.base_score ?? item.score;
  for (const league of leagues.values()) league.games.sort((a, b) => size(b) - size(a));
  return [...leagues.values()].sort(
    (a, b) => a.rank - b.rank || a.title.localeCompare(b.title, "en", { sensitivity: "base" }),
  );
}
