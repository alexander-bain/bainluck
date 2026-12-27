/**
 * #13013 — Group Live Now and Upcoming games on `/sports` by league so a busy
 * slate reads as crisp, scannable league blocks instead of interleaved rows,
 * while never duplicating a league badge inside a single-league block.
 *
 * Uses the canonical league order shared with the day row and iPhone
 * (`sportsLeagueRank` in `lib/sports/dayRow.ts` / `SportsLeagueBands401B.swift`),
 * and preserves the exact served order of items inside each league.
 */

import type { FeedEventData, FeedItem } from "@/lib/types";
import { getSportLabel } from "@/lib/sportCategories";
import { sportsLeagueRank } from "@/lib/sports/dayRow";

export interface SportsBandLeagueGroup {
  key: string;
  title: string;
  rank: number;
  items: FeedItem[];
}

export type SportsBandBlock =
  | { kind: "league"; id: string; group: SportsBandLeagueGroup }
  | { kind: "singletons"; id: string; items: FeedItem[]; showHeading: boolean };

const GROUPED_BAND_KEYS: ReadonlySet<string> = new Set(["live", "upcoming"]);

/**
 * Partition a band's visible items into ordered league blocks and packed
 * singleton runs (matching iOS `#13869` packing so consecutive single-game
 * leagues sit side-by-side at desktop widths without leaving orphan columns).
 */
export function groupSportsBandItems(
  sectionKey: string,
  items: FeedItem[],
): SportsBandBlock[] {
  if (items.length === 0) return [];
  if (!GROUPED_BAND_KEYS.has(sectionKey)) {
    return [{ kind: "singletons", id: "all", items, showHeading: false }];
  }

  const leagueMap = new Map<string, SportsBandLeagueGroup>();
  const nonEvents: FeedItem[] = [];

  for (const item of items) {
    if (item.type !== "event") {
      nonEvents.push(item);
      continue;
    }
    const data = item.data as FeedEventData;
    const sport = (data.sport ?? "").trim().toLowerCase();
    const key = sport || "__other__";
    const existing = leagueMap.get(key);
    if (existing) {
      existing.items.push(item);
    } else {
      const title = getSportLabel(sport, data.sport_name).trim() || "Sports";
      leagueMap.set(key, {
        key,
        title,
        rank: sportsLeagueRank(sport),
        items: [item],
      });
    }
  }

  const orderedGroups = [...leagueMap.values()]
    .map((group, index) => ({ group, index }))
    .sort((a, b) => a.group.rank - b.group.rank || a.index - b.index)
    .map(({ group }) => group);

  const hasMultiGameLeague = orderedGroups.some((group) => group.items.length >= 2);
  if (!hasMultiGameLeague) {
    const combined = [
      ...orderedGroups.flatMap((group) => group.items),
      ...nonEvents,
    ];
    return [
      { kind: "singletons", id: "singletons-all", items: combined, showHeading: false },
    ];
  }

  const blocks: SportsBandBlock[] = [];
  let singletonBuffer: SportsBandLeagueGroup[] = [];

  const flushSingletons = (trailingNonEvents: FeedItem[] = []) => {
    if (singletonBuffer.length === 0 && trailingNonEvents.length === 0) return;
    if (singletonBuffer.length === 1 && trailingNonEvents.length === 0) {
      const only = singletonBuffer[0];
      blocks.push({ kind: "league", id: `league-${only.key}`, group: only });
    } else {
      const firstKey = singletonBuffer[0]?.key ?? "other";
      const packed = [
        ...singletonBuffer.flatMap((group) => group.items),
        ...trailingNonEvents,
      ];
      blocks.push({
        kind: "singletons",
        id: `singletons-${firstKey}`,
        items: packed,
        showHeading: true,
      });
    }
    singletonBuffer = [];
  };

  for (const group of orderedGroups) {
    if (group.items.length >= 2) {
      flushSingletons();
      blocks.push({ kind: "league", id: `league-${group.key}`, group });
    } else {
      singletonBuffer.push(group);
    }
  }
  flushSingletons(nonEvents);

  return blocks;
}
