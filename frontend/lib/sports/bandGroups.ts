/**
 * #13013 — Group Live Now and Upcoming games on `/sports` by league so a busy
 * slate reads as crisp, scannable league blocks instead of interleaved rows,
 * while never duplicating a league badge inside a single-league block.
 *
 * Uses the canonical league order shared with the day row and iPhone
 * (`sportsLeagueRank` in `lib/sports/dayRow.ts` / `SportsLeagueBands401B.swift`),
 * stays headline-aware (`headlineBand` / `isHeadlineCard` in
 * `lib/sports/headline.ts`) so a headline in a lower-ranked league is never
 * buried below non-headline games in a higher-ranked league, and preserves the
 * exact served order of items inside each league.
 */

import type { FeedEventData, FeedItem } from "@/lib/types";
import { getSportLabel } from "@/lib/sportCategories";
import { sportsLeagueRank } from "@/lib/sports/dayRow";
import { headlineBand, isHeadlineCard } from "@/lib/sports/headline";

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

function buildTierBlocks(
  tierItems: FeedItem[],
  idPrefix: string,
  precededByLeagueHeading: boolean,
): SportsBandBlock[] {
  if (tierItems.length === 0) return [];

  const leagueMap = new Map<
    string,
    { group: SportsBandLeagueGroup; bestBand: number }
  >();
  const nonEvents: FeedItem[] = [];

  for (const item of tierItems) {
    if (item.type !== "event") {
      nonEvents.push(item);
      continue;
    }
    const data = item.data as FeedEventData;
    const sport = (data.sport ?? "").trim().toLowerCase();
    const key = sport || "__other__";
    const band = headlineBand(item);
    const existing = leagueMap.get(key);
    if (existing) {
      existing.group.items.push(item);
      if (band < existing.bestBand) existing.bestBand = band;
    } else {
      const title = getSportLabel(sport, data.sport_name).trim() || "Sports";
      leagueMap.set(key, {
        group: {
          key,
          title,
          rank: sportsLeagueRank(sport),
          items: [item],
        },
        bestBand: band,
      });
    }
  }

  const orderedGroups = [...leagueMap.values()]
    .map((entry, index) => ({ ...entry, index }))
    .sort(
      (a, b) =>
        a.bestBand - b.bestBand ||
        a.group.rank - b.group.rank ||
        a.index - b.index,
    )
    .map(({ group }) => group);

  const hasMultiGameLeague = orderedGroups.some(
    (group) => group.items.length >= 2,
  );
  if (!hasMultiGameLeague) {
    const combined = [
      ...orderedGroups.flatMap((group) => group.items),
      ...nonEvents,
    ];
    return [
      {
        kind: "singletons",
        id: `${idPrefix}singletons-all`,
        items: combined,
        showHeading: precededByLeagueHeading,
      },
    ];
  }

  const blocks: SportsBandBlock[] = [];
  let singletonBuffer: SportsBandLeagueGroup[] = [];

  const flushSingletons = (trailingNonEvents: FeedItem[] = []) => {
    if (singletonBuffer.length === 0 && trailingNonEvents.length === 0) return;
    if (singletonBuffer.length === 1 && trailingNonEvents.length === 0) {
      const only = singletonBuffer[0];
      blocks.push({
        kind: "league",
        id: `${idPrefix}league-${only.key}`,
        group: only,
      });
    } else {
      const firstKey = singletonBuffer[0]?.key ?? "other";
      const packed = [
        ...singletonBuffer.flatMap((group) => group.items),
        ...trailingNonEvents,
      ];
      blocks.push({
        kind: "singletons",
        id: `${idPrefix}singletons-${firstKey}`,
        items: packed,
        showHeading: true,
      });
    }
    singletonBuffer = [];
  };

  for (const group of orderedGroups) {
    if (group.items.length >= 2) {
      flushSingletons();
      blocks.push({
        kind: "league",
        id: `${idPrefix}league-${group.key}`,
        group,
      });
    } else {
      singletonBuffer.push(group);
    }
  }
  flushSingletons(nonEvents);

  return blocks;
}

/**
 * Partition a band's visible items into ordered league blocks and packed
 * singleton runs (matching iOS `#13869` packing so consecutive single-game
 * leagues sit side-by-side at desktop widths without leaving orphan columns).
 *
 * Headline cards always stay ahead of non-headline cards so a headline game
 * in a lower-ranked league is never pushed beneath non-headline games in a
 * higher-ranked league.
 */
export function groupSportsBandItems(
  sectionKey: string,
  items: FeedItem[],
): SportsBandBlock[] {
  if (items.length === 0) return [];
  if (!GROUPED_BAND_KEYS.has(sectionKey)) {
    return [{ kind: "singletons", id: "all", items, showHeading: false }];
  }

  const headlines = items.filter(isHeadlineCard);
  const nonHeadlines = items.filter((item) => !isHeadlineCard(item));

  if (headlines.length === 0 || nonHeadlines.length === 0) {
    return buildTierBlocks(items, "", false);
  }

  const headlineBlocks = buildTierBlocks(headlines, "headline-", false);
  const hasPrecedingLeagueHeading = headlineBlocks.some(
    (block) => block.kind === "league" || block.showHeading,
  );
  const otherBlocks = buildTierBlocks(
    nonHeadlines,
    "other-",
    hasPrecedingLeagueHeading,
  );

  return [...headlineBlocks, ...otherBlocks];
}
