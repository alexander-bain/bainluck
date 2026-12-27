import type { EvalsLadderGradesResponse, EvalsSearchSummary } from "@/lib/api";

/**
 * How far each area is from its second step on /evals: 200 graded cards. After that a judge
 * can be tested on it (decision 803: A). Nothing turns on by itself at 200, so no words here
 * may say that it does. The counts take in every admin's grades, so they are not "yours".
 */
export const GRADES_NEEDED = 200;

/** Sets that hold one kind of card only, so what is left in them is of that kind. */
export const RODEO_ONLY_SETS = ["label-rodeo-in-play-v1", "label-rodeo-pair-v2", "label-rodeo-pair-v1"] as const;
/** Holds Daily and Rodeo cards. What is left may be either, so it is offered for neither. */
export const MIXED_SET = "label-game-cards-v1";

/** A set with cards left that opens on this page. */
export interface OpenSet {
  id: string;
  title: string;
  left: number;
}

export interface Area {
  key: "daily" | "rodeo" | "searches";
  name: string;
  /** For the line at the top, with the number of grades to go. */
  short: string;
  graded: number;
  needed: number;
  /** A set where everything left is of this kind. */
  next: OpenSet | "searches" | null;
  note?: string;
}

export const toGo = (area: Area) => Math.max(0, area.needed - area.graded);

const isCount = (n: unknown): n is number => Number.isSafeInteger(n) && (n as number) >= 0;

/** Null unless both counts are real ones. A count that did not arrive is never a zero. */
export function readCounts(data?: EvalsLadderGradesResponse): { daily: number; rodeo: number } | null {
  const daily = data?.daily_cards?.graded;
  const rodeo = data?.rodeo_cards?.graded;
  return isCount(daily) && isCount(rodeo) ? { daily, rodeo } : null;
}

export interface SearchCounts {
  graded: number;
  needed: number;
  /** Graded, but not counted. */
  unscored: number;
}

/**
 * The search grades /evals can score, out of all the searches in the set. A finished set
 * can hold fewer than it has searches, because a search whose results did not all load is
 * graded but not scored. Null unless every count is a real one.
 */
export function readSearches(data?: EvalsSearchSummary): SearchCounts | null {
  const { practice, held_back: heldBack } = data ?? {};
  if (![practice?.graded, practice?.searches, heldBack?.graded, heldBack?.searches].every(isCount)) return null;
  const needed = practice!.searches + heldBack!.searches;
  const unscored = isCount(practice!.excluded) ? practice!.excluded : 0;
  return needed ? { graded: practice!.graded + heldBack!.graded, needed, unscored } : null;
}

export function areasToward(
  counts: { daily: number; rodeo: number } | null,
  searches: (SearchCounts & { left: number }) | null,
  sets: OpenSet[],
): Area[] {
  const areas: Area[] = [];
  if (counts) {
    const rodeoOnly = RODEO_ONLY_SETS.map((id) => sets.find((set) => set.id === id)).find(Boolean) ?? null;
    areas.push(
      { key: "daily", name: "Daily cards", short: "Daily", graded: counts.daily, needed: GRADES_NEEDED, next: null },
      { key: "rodeo", name: "Rodeo cards", short: "Rodeo", graded: counts.rodeo, needed: GRADES_NEEDED, next: rodeoOnly },
    );
  }
  if (searches) {
    const { graded, needed, left, unscored } = searches;
    areas.push({
      key: "searches", name: "Searches", short: needed - graded === 1 ? "search" : "searches", graded, needed,
      next: left > 0 ? "searches" : null,
      note: !unscored ? undefined : unscored === 1
        ? "1 graded search can’t be scored, so it doesn’t count."
        : `${unscored} graded searches can’t be scored, so they don’t count.`,
    });
  }
  return areas;
}

/** "For automatic checks: 36 more Daily, 142 Rodeo, 128 searches". Every unfinished area, so it recommends none. */
export function remainingLine(areas: Area[]): string {
  const short = areas.filter((area) => toGo(area) > 0);
  if (!short.length) return "Every area has enough grades to test a judge";
  // On its own there is room for all of its name.
  const called = (area: Area) => (short.length === 1 && area.key !== "searches" ? area.name : area.short);
  return `For automatic checks: ${short
    .map((area, i) => `${toGo(area).toLocaleString("en-US")} ${i ? "" : "more "}${called(area)}`)
    .join(", ")}`;
}

/** "63 to grade in 3 sets, plus a Discover round." Null when the list has nothing to add up. */
export function waitingLine(
  lefts: (number | null | undefined)[],
  { discover, someUnchecked }: { discover: boolean; someUnchecked: boolean },
): string | null {
  if (!lefts.length) return discover ? "A Discover round." : null;
  const total = lefts.reduce<number>((sum, left) => sum + (left ?? 0), 0);
  const atLeast = someUnchecked || lefts.some((left) => left == null) ? "At least " : "";
  const sets = `${lefts.length} ${lefts.length === 1 ? "set" : "sets"}`;
  return `${atLeast}${total.toLocaleString("en-US")} to grade in ${sets}${discover ? ", plus a Discover round" : ""}.`;
}
