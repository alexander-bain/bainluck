import { pacificCalendarDate } from "@/lib/evals/truth";
import record from "@/lib/evals/fun852.json";
import { calendarDay, count, exactFields } from "@/lib/ranking/funTotals";

// The first three targets refer to a completed set of twenty recommendations.
// The last is a rate across all judgments, including those outside the top picks.
export const FUN_TARGETS = {
  as_of: "2026-12-17",
  great_20: 6,
  great_or_keep_20: 18,
  subjects_20: 16,
  great: 30,
  judgments: 100,
} as const;

export interface FunTotals {
  as_of: string;
  great_20: number;
  great_or_keep_20: number;
  subjects_20: number;
  great: number;
  judgments: number;
}

const MINIMUM_JUDGMENTS = 100;

export interface ShortReview {
  as_of: string;
  judgments: number;
  minimum: number;
}

export interface FunBoard {
  unscored?: ShortReview;
  baseline: FunTotals | null;
  current: FunTotals | null;
}

// The first twenty belong to the same blind batch as the overall count.
function validTotals(row: unknown): row is FunTotals {
  return exactFields(row, Object.keys(FUN_TARGETS)) && calendarDay(row.as_of) &&
    count(row.judgments) && row.judgments >= MINIMUM_JUDGMENTS && count(row.great, row.judgments) &&
    count(row.great_or_keep_20, 20) && count(row.great_20, row.great_or_keep_20) &&
    row.great_20 <= row.great && row.great - row.great_20 <= row.judgments - 20 &&
    count(row.subjects_20, 20);
}

/** Null slots mean waiting. A corrupt record is a different state. */
export function loadFunBoard(value: unknown = record): FunBoard | null {
  // A finished review below the minimum can only show the size of the batch.
  if (exactFields(value, ["baseline", "current", "unscored"])) {
    const { unscored, baseline, current } = value;
    if (baseline !== null || current !== null ||
        !exactFields(unscored, ["as_of", "judgments", "minimum"]) ||
        !calendarDay(unscored.as_of) || unscored.as_of > pacificCalendarDate(new Date()) ||
        unscored.minimum !== MINIMUM_JUDGMENTS ||
        !count(unscored.judgments, MINIMUM_JUDGMENTS - 1) || unscored.judgments === 0) return null;
    const { as_of, judgments, minimum } = unscored;
    return { baseline, current, unscored: { as_of, judgments, minimum } };
  }
  if (!exactFields(value, ["baseline", "current"])) return null;
  const { baseline, current } = value;
  if (baseline === null && current === null) return { baseline, current };
  if (!validTotals(baseline)) return null;
  if (current !== null && (!validTotals(current) || current.as_of < baseline.as_of)) return null;
  // The latest completed review bounds both dates because they are ordered.
  if ((current ?? baseline).as_of > pacificCalendarDate(new Date())) return null;
  return { baseline, current };
}

export function funMeasures(row: FunTotals) {
  const rate = (100 * row.great / row.judgments).toLocaleString("en-US", { maximumFractionDigits: 1 });
  return [
    { label: "Great", value: `${row.great_20} of 20` },
    { label: "Great or Keep", value: `${row.great_or_keep_20} of 20` },
    { label: "Different subjects", value: `${row.subjects_20} of 20` },
    { label: "Great across eligible grades", value: `${rate} per 100` },
  ];
}
