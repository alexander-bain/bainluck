import type { EvalsLadderGradesResponse, EvalsSearchSummary } from "@/lib/api";

/**
 * The second step for an area on /evals is 200 grades, 50 of them held back. A judge is then
 * tested on those 50 (decision 803: A). What we read here counts grades, every admin's. It
 * does not show that a reserve is in place, or whose grades fill it. So these words say how
 * many grades there are, and never that an area is ready or that anything turns on.
 */
export const GRADES_NEEDED = 200;
export const HELD_BACK_NEEDED = 50;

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
  /** A set where everything left is of this kind. */
  next: OpenSet | "searches" | null;
  note?: string;
}

export const toGo = ({ graded }: { graded: number }) => Math.max(0, GRADES_NEEDED - graded);

const isCount = (n: unknown): n is number => Number.isSafeInteger(n) && (n as number) >= 0;

/** Null unless both counts are real ones. A count that did not arrive is never a zero. */
export function readCounts(data?: EvalsLadderGradesResponse): { daily: number; rodeo: number } | null {
  const daily = data?.daily_cards?.graded;
  const rodeo = data?.rodeo_cards?.graded;
  return isCount(daily) && isCount(rodeo) ? { daily, rodeo } : null;
}

export interface SearchCounts {
  graded: number;
  /** How many of those are held back. */
  heldBack: number;
  /** Graded, but not counted. */
  unscored: number;
}

/**
 * The search grades /evals can score. A finished set can have fewer of them than searches,
 * because a search whose results did not all load is graded but not scored. Null unless
 * both counts are real ones.
 */
export function readSearches(data?: EvalsSearchSummary): SearchCounts | null {
  const practice = data?.practice?.graded;
  const heldBack = data?.held_back?.graded;
  if (!isCount(practice) || !isCount(heldBack)) return null;
  const unscored = data?.practice.excluded;
  return { graded: practice + heldBack, heldBack, unscored: isCount(unscored) ? unscored : 0 };
}

function searchNote({ graded, heldBack, unscored }: SearchCounts): string | undefined {
  const notes = [];
  if (unscored === 1) notes.push("1 graded search can’t be scored, so it doesn’t count.");
  if (unscored > 1) notes.push(`${unscored} graded searches can’t be scored, so they don’t count.`);
  if (!toGo({ graded })) {
    notes.push(`${heldBack} of them are held back${heldBack < HELD_BACK_NEEDED ? `, and a judge needs ${HELD_BACK_NEEDED}` : ""}.`);
  }
  return notes.join(" ") || undefined;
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
      { key: "daily", name: "Daily cards", short: "Daily", graded: counts.daily, next: null },
      { key: "rodeo", name: "Rodeo cards", short: "Rodeo", graded: counts.rodeo, next: rodeoOnly },
    );
  }
  if (searches) {
    areas.push({
      key: "searches", name: "Searches", short: toGo(searches) === 1 ? "search" : "searches", graded: searches.graded,
      next: searches.left > 0 ? "searches" : null, note: searchNote(searches),
    });
  }
  return areas;
}

/** "For automatic checks: 36 more Daily, 142 Rodeo, 128 searches". Every unfinished area, so it recommends none. */
export function remainingLine(areas: Area[]): string {
  const short = areas.filter((area) => toGo(area) > 0);
  if (!short.length) return `Every area has its ${GRADES_NEEDED} grades`;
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
