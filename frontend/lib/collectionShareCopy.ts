import type { CollectionHub, CollectionMember } from "@/lib/collections";
import { renderedLeaderPercent } from "@/lib/renderedPercent";
import { endShareSentence, formatOpenShareProbability } from "@/lib/share";
import type { FeedFuturesData } from "@/lib/types";

/**
 * True when a published collection holds any game (`type === "event"`) card.
 * Market-only sets (`oscars-2027`, etc.) never advertise "games" in share copy.
 */
export function collectionHasGames(hub: CollectionHub): boolean {
  return (
    hub.members.some((m) => m.type === "event") ||
    hub.sections.some((s) => s.members.some((m) => m.type === "event"))
  );
}

function marketCountFor(hub: CollectionHub): number {
  if (hub.theme && typeof hub.theme.totalCount === "number" && hub.theme.totalCount >= 0) {
    return hub.theme.totalCount;
  }
  const seen = new Set<number>();
  for (const m of hub.members) {
    if (m.type === "market") seen.add(m.id);
  }
  for (const s of hub.sections) {
    for (const m of s.members) {
      if (m.type === "market") seen.add(m.id);
    }
  }
  return seen.size;
}

function findLeadingMarketSummary(
  hub: CollectionHub,
): { leaderName: string; percent: string; marketName: string } | null {
  const orderedMembers: CollectionMember[] = [
    ...hub.sections.flatMap((s) => s.members),
    ...hub.members,
  ];
  const seen = new Set<string>();
  const marketMembers: CollectionMember[] = [];
  for (const m of orderedMembers) {
    if (m.type !== "market" || seen.has(m.key)) continue;
    seen.add(m.key);
    marketMembers.push(m);
  }

  for (const m of marketMembers) {
    const card = m.item.data as FeedFuturesData | undefined;
    if (!card || !card.name) continue;
    if (card.status === "resolved") continue;
    const topOutcomes = [...(card.top_outcomes ?? [])].sort(
      (a, b) => (b.probability ?? -1) - (a.probability ?? -1),
    );
    const leader = topOutcomes[0];
    if (!leader?.name?.trim()) continue;
    const percent = formatOpenShareProbability(leader.probability, {
      rendered: renderedLeaderPercent(card.top_outcomes, leader),
    });
    if (!percent) continue;
    return {
      leaderName: leader.name.trim(),
      percent,
      marketName: card.name.trim(),
    };
  }

  return null;
}

/**
 * Build the preview description / OG card verdict for a collection.
 *
 * Sets with games keep today's sentence. Market-only sets (`oscars-2027`) name
 * the set without the middle dot, lead with their top market's leader and
 * percentage, and state the market count.
 */
export function buildCollectionShareDescription(
  hub: CollectionHub,
  opts: { unavailableFallback: string; gameDefaultSuffix: string; isCardImage?: boolean },
): string {
  if (hub.state !== "published") {
    return hub.note ?? opts.unavailableFallback;
  }

  if (collectionHasGames(hub)) {
    if (opts.isCardImage) {
      return hub.note ?? opts.gameDefaultSuffix;
    }
    return (
      hub.subtitle ??
      `${hub.edition}. ${hub.note ? `${hub.note} ` : ""}${opts.gameDefaultSuffix}`
    );
  }

  if (!opts.isCardImage && hub.subtitle) {
    return hub.subtitle;
  }

  const rawSetName = (hub.title ?? hub.edition ?? "Collection").trim();
  const setName = rawSetName.replace(/\s*·\s*/g, " ").replace(/\s+/g, " ").trim();
  const count = marketCountFor(hub);
  const countPhrase =
    count > 0
      ? `${count} ${count === 1 ? "market" : "markets"}, each one clear percentage.`
      : "";
  // #13103: a picture prints a chance only beside the time it was read, so its
  // sentence, which is drawn when there are no dated rows, never carries one.
  const leading = opts.isCardImage ? null : findLeadingMarketSummary(hub);

  const parts = [endShareSentence(setName)];
  if (leading) {
    parts.push(
      endShareSentence(`${leading.leaderName} ${leading.percent} for ${leading.marketName}`),
    );
  }
  if (countPhrase) {
    parts.push(countPhrase);
  }
  return parts.join(" ");
}
