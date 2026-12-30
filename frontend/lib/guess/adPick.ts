// An ad with two sides, where tapping a side is the visitor's answer (#15273, rulings 915 and 916).
//
// Each side of the ad has its own link. It names the side that was tapped and the other one, by the
// card's short names:
//
//   /guess?utm_medium=paid&...&pick=celtics-win-the-east&over=tesla-delivers-a-roadster
//
// The game then opens with that answer given and its result on screen. A link is only data, and the
// day's first card can change after an ad is made, so both names have to be the two on the very card
// this visitor would see first. Otherwise nothing is answered for them and card 1 opens as usual.
//
// Their steps are counted under the ad's tag with `_in_ad` at its end, and the answer itself is never
// counted as one made on the page. So an ad's own row holds only people who answered here.
//
// Easy to undo: take `pick=` and `over=` off the ad's links.

import type { PackCard } from "./types";

export const IN_AD_ENDING = "_in_ad";
/** The longest tag the counters take. */
const LONGEST_TAG = 40;
const STORE = "bl_guess_ad_pick";

/** What the ad's answer was given to: the day's card 1, or the ad's own question before it. */
export type AdPickPlace = "card_1" | "opener";

/** "Toy Story 5 song wins" as a link carries it: `toy-story-5-song-wins`. */
export function sideName(short: string): string {
  return short
    .normalize("NFKD")
    .toLowerCase()
    .replace(/[\u0300-\u036f'’]/g, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

export const hasAdPick = (params: URLSearchParams): boolean => params.has("pick");

/** The place of the side tapped in the ad, or null when the link isn't about this card. */
export function adPickFor(params: URLSearchParams, card: PackCard | undefined): number | null {
  if (card?.kind !== "versus") return null;
  const pick = sideName(params.get("pick") ?? "");
  const over = sideName(params.get("over") ?? "");
  const sides = card.options.map((option) => sideName(option.short ?? ""));
  if (!pick || !over || pick === over) return null;
  const place = sides.indexOf(pick);
  return place !== -1 && sides[1 - place] === over ? place : null;
}

/** The link's own tags, moved to the row for people whose first answer was given in the ad. */
export function inAdSearch(search: string): string {
  const params = new URLSearchParams(search);
  const tag = (params.get("utm_content") ?? "").trim().slice(0, LONGEST_TAG - IN_AD_ENDING.length);
  params.set("utm_content", tag ? `${tag}${IN_AD_ENDING}` : IN_AD_ENDING.slice(1));
  return `?${params}`;
}

let marked: { round: string; place: AdPickPlace } | null = null;

/** Remembers it for this tab, so that a reload stays on the same row. */
export function markAdPick(round: string, place: AdPickPlace): void {
  marked = { round, place };
  try {
    window.sessionStorage.setItem(STORE, JSON.stringify(marked));
  } catch {
    // A browser that keeps nothing still has it until the page is reloaded.
  }
}

/** Where this tab's visit was answered in an ad on that day, or null. */
export function adPickMarked(round: string): AdPickPlace | null {
  if (marked === null) {
    try {
      const kept = JSON.parse(window.sessionStorage.getItem(STORE) ?? "null") as Partial<typeof marked> | null;
      if (typeof kept?.round === "string" && (kept.place === "card_1" || kept.place === "opener")) {
        marked = { round: kept.round, place: kept.place };
      }
    } catch {
      // Nothing readable: this tab has no such answer.
    }
  }
  return marked?.round === round ? marked.place : null;
}

/** Forget what this page load knew, as a reload does. What the tab keeps stays. */
export function resetAdPickForTests(): void {
  marked = null;
}

/** The player started over, so card 1 is theirs to answer here. */
export function forgetAdPick(): void {
  marked = null;
  try {
    window.sessionStorage.removeItem(STORE);
  } catch {
    // Nothing was kept.
  }
}
