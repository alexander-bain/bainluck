import type { EvalsLadderGradesResponse } from "@/lib/api";

/**
 * How far each area is from its second step on /evals: 200 graded cards. After that a
 * judge can be tested against the owner's own grades (decision 803: A). Nothing turns on
 * by itself at 200, so no words here may say that it does.
 */
export const GRADES_NEEDED = 200;

/** The sets whose cards `GET /api/evals/ladder-grades` counts, in the order to offer them. */
export const SETS_THAT_COUNT = {
  daily: ["label-game-cards-v1"],
  rodeo: ["label-rodeo-in-play-v1", "label-rodeo-pair-v2", "label-rodeo-pair-v1", "label-game-cards-v1"],
} as const;

/** A set with cards left that opens on this page. */
export interface OpenSet {
  id: string;
  title: string;
}

export interface Area {
  key: "daily" | "rodeo" | "searches";
  /** What is graded here, for one and for more. */
  one: string;
  many: string;
  graded: number;
  needed: number;
  /** What to open to add to this area, if anything is waiting. */
  next: OpenSet | "searches" | null;
}

export const toGo = (area: Area) => Math.max(0, area.needed - area.graded);

const isCount = (n: unknown): n is number => Number.isSafeInteger(n) && (n as number) >= 0;

/** Null unless both counts are real ones. A count that did not arrive is never a zero. */
export function readCounts(data?: EvalsLadderGradesResponse): { daily: number; rodeo: number } | null {
  const daily = data?.daily_cards?.graded;
  const rodeo = data?.rodeo_cards?.graded;
  return isCount(daily) && isCount(rodeo) ? { daily, rodeo } : null;
}

export function areasToward(
  counts: { daily: number; rodeo: number } | null,
  searches: { graded: number; total: number; left: number } | null,
  sets: OpenSet[],
): Area[] {
  const first = (ids: readonly string[]) =>
    ids.map((id) => sets.find((set) => set.id === id)).find(Boolean) ?? null;
  const areas: Area[] = [];
  if (counts) {
    areas.push(
      { key: "daily", one: "Daily card", many: "Daily cards", graded: counts.daily, needed: GRADES_NEEDED, next: first(SETS_THAT_COUNT.daily) },
      { key: "rodeo", one: "Rodeo card", many: "Rodeo cards", graded: counts.rodeo, needed: GRADES_NEEDED, next: first(SETS_THAT_COUNT.rodeo) },
    );
  }
  if (searches) {
    areas.push({
      key: "searches", one: "search", many: "searches", graded: searches.graded, needed: searches.total,
      next: searches.left > 0 ? "searches" : null,
    });
  }
  return areas;
}

/** The unfinished area with the fewest grades to go. */
export function nearest(areas: Area[]): Area | null {
  return areas.filter((area) => toGo(area) > 0).sort((a, b) => toGo(a) - toGo(b))[0] ?? null;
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
