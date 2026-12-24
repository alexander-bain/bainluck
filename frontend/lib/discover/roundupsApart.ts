/**
 * #12562 — a round-up never stands beside another grouped card (Decision 123-A):
 * not beside a second round-up, a bundle or a week's collection.
 *
 * The server gives a round-up a place where this page's order keeps it apart. But
 * cards move after that: the opening mix, the day's rotation, a reader's interests,
 * a card that was put away, and every page that arrives orders the whole list again.
 * So the page has the last word.
 *
 * A round-up that would touch another grouped card lets the next cards go first and
 * takes the first gap. If the list ends before one comes, it takes the last gap that is
 * left. Every other card keeps its order and no card is lost.
 */
import { isCollectionItem } from "@/lib/discover/collectionFeed";
import type { FeedBundleData, FeedItem } from "@/lib/types";

/** The first ten are the server's: grouped cards stand together there on purpose (329: A). */
export const OPENING_PLACES = 10;

const isRoundup = (card: FeedItem | undefined): boolean =>
  card?.type === "bundle" && (card.data as FeedBundleData).kind === "roundup";

const isGrouped = (card: FeedItem | undefined): boolean =>
  card !== undefined && (card.type === "bundle" || isCollectionItem(card));

export function roundupsTouch(a: FeedItem | undefined, b: FeedItem | undefined): boolean {
  return isGrouped(a) && isGrouped(b) && (isRoundup(a) || isRoundup(b));
}

export function keepRoundupsApart<T>(
  shown: readonly T[],
  cardOf: (entry: T) => FeedItem | undefined,
  opening: number = OPENING_PLACES,
): T[] {
  const result = shown.slice(0, opening);
  const coming = shown.slice(opening);
  const waiting: T[] = [];
  const touch = (a: T | undefined, b: T | undefined) =>
    a !== undefined && b !== undefined && roundupsTouch(cardOf(a), cardOf(b));
  const fits = (entry: T, before: T | undefined, after: T | undefined) =>
    !touch(before, entry) && !touch(entry, after);

  coming.forEach((entry, i) => {
    while (waiting.length > 0 && fits(waiting[0], result[result.length - 1], entry)) {
      result.push(waiting.shift()!);
    }
    const stays = waiting.length === 0 && fits(entry, result[result.length - 1], coming[i + 1]);
    if (isRoundup(cardOf(entry)) && !stays) waiting.push(entry);
    else result.push(entry);
  });
  for (const entry of waiting) {
    let place = result.length;
    while (place > opening && !fits(entry, result[place - 1], result[place])) place -= 1;
    if (fits(entry, result[place - 1], result[place])) result.splice(place, 0, entry);
    else result.push(entry);
  }
  return result;
}
