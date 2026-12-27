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
  /** Null while the count has more answers than its set does, so it cannot be trusted. */
  graded: number | null;
  /** With no number to give: how many are left in the set. */
  left?: number;
  /** A set where everything left is of this kind. */
  next: OpenSet | "searches" | null;
  note?: string;
}

export const toGo = (graded: number) => Math.max(0, GRADES_NEEDED - graded);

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

/** What the inbox itself knows about the set of searches: how many have an answer that still stands. */
export interface SearchSet {
  graded: number;
  left: number;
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
  if (!toGo(graded)) {
    notes.push(`${heldBack} of them are held back${heldBack < HELD_BACK_NEEDED ? `, and a judge needs ${HELD_BACK_NEEDED}` : ""}.`);
  }
  return notes.join(" ") || undefined;
}

export function areasToward(
  counts: { daily: number; rodeo: number } | null,
  searches: { count: SearchCounts; set: SearchSet } | null,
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
    const { count, set } = searches;
    // The count keeps an answer after the set asks for it again, and does not say which ones.
    const stands = count.graded + count.unscored <= set.graded;
    areas.push({
      key: "searches", name: "Searches", short: toGo(count.graded) === 1 ? "search" : "searches",
      graded: stands ? count.graded : null, left: set.left, next: set.left > 0 ? "searches" : null,
      note: stands ? searchNote(count) : undefined,
    });
  }
  return areas;
}

/**
 * "For automatic checks: 36 more Daily, 142 Rodeo, 128 searches". It gives every unfinished one, so
 * it recommends none. Null unless all three are here with a number. /evals has more areas than
 * these, so it never says "every area".
 */
export function remainingLine(areas: Area[]): string | null {
  const counted = areas.flatMap((area) => (area.graded === null ? [] : [{ ...area, left: toGo(area.graded) }]));
  if (counted.length < 3) return null;
  const short = counted.filter(({ left }) => left > 0);
  if (!short.length) return `Daily, Rodeo and searches all have ${GRADES_NEEDED} grades`;
  // On its own there is room for all of its name.
  const called = (area: Area) => (short.length === 1 && area.key !== "searches" ? area.name : area.short);
  return `For automatic checks: ${short
    .map((area, i) => `${area.left.toLocaleString("en-US")} ${i ? "" : "more "}${called(area)}`)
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
