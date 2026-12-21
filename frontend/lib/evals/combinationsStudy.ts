/**
 * AGGREGATE COUNTS FOR THE "FINDING AND COMBINING GREAT MARKETS" STUDY.
 *
 * Strictly validated so corrupt or partial data drops the picture and section
 * rather than showing a misleading number. Holds aggregate counts and an ISO
 * calendar date only — never market titles, IDs, tickers, queries, or grades.
 */

import COMBINATIONS_RAW from "@/lib/evals/data/combinations-study-2026-12-21.json";
import { sourceLink } from "@/lib/evals/sources";
import type { FigureTruth } from "@/lib/evals/truth";
import { calendarDay, count, exactFields } from "@/lib/ranking/funTotals";

export const COMBINATION_ROUND_ORDER = ["first_try", "round_one", "round_two"] as const;
export type CombinationRoundId = (typeof COMBINATION_ROUND_ORDER)[number];

export const SINGLES_ROUND_ORDER = ["round_one", "round_two"] as const;
export type SinglesRoundId = (typeof SINGLES_ROUND_ORDER)[number];

export interface BaseCombinationRound {
  total: number;
  great: number;
  keep: number;
  fix: number;
  dull: number;
  drop: number;
}

export interface UnreservedCombinationRound extends BaseCombinationRound {
  unreserved_total: number;
  unreserved_great: number;
  unreserved_keep: number;
}

export interface ComponentCheckCounts {
  checked_combinations: number;
  great_combinations: number;
  great_without_great_part: number;
  great_from_all_dull_parts: number;
  beat_best_part: number;
  matched_or_beat_best_part: number;
}

export interface SinglesRoundCounts {
  total: number;
  great: number;
  keep: number;
  dull: number;
}

export interface CombinationsStudy {
  as_of: string;
  rounds: {
    first_try: BaseCombinationRound;
    round_one: UnreservedCombinationRound;
    round_two: UnreservedCombinationRound;
  };
  component_check: ComponentCheckCounts;
  singles_rounds: {
    round_one: SinglesRoundCounts;
    round_two: SinglesRoundCounts;
  };
}

const BASE_ROUND_KEYS = ["total", "great", "keep", "fix", "dull", "drop"];
const UNRESERVED_ROUND_KEYS = [
  ...BASE_ROUND_KEYS,
  "unreserved_total",
  "unreserved_great",
  "unreserved_keep",
];
const COMPONENT_CHECK_KEYS = [
  "checked_combinations",
  "great_combinations",
  "great_without_great_part",
  "great_from_all_dull_parts",
  "beat_best_part",
  "matched_or_beat_best_part",
];
const SINGLES_ROUND_KEYS = ["total", "great", "keep", "dull"];

function isValidBaseCounts(row: Record<string, unknown>): boolean {
  if (!count(row.total) || row.total === 0) return false;
  if (
    !count(row.great, row.total) ||
    !count(row.keep, row.total) ||
    !count(row.fix, row.total) ||
    !count(row.dull, row.total) ||
    !count(row.drop, row.total)
  ) {
    return false;
  }
  return row.great + row.keep + row.fix + row.dull + row.drop === row.total;
}

function isBaseRound(row: unknown): row is BaseCombinationRound {
  return exactFields(row, BASE_ROUND_KEYS) && isValidBaseCounts(row);
}

function isUnreservedRound(row: unknown): row is UnreservedCombinationRound {
  if (!exactFields(row, UNRESERVED_ROUND_KEYS) || !isValidBaseCounts(row)) return false;
  const total = row.total as number;
  const great = row.great as number;
  const keep = row.keep as number;
  if (!count(row.unreserved_total, total)) return false;
  if (!count(row.unreserved_great, Math.min(great, row.unreserved_total))) return false;
  if (!count(row.unreserved_keep, Math.min(keep, row.unreserved_total))) return false;
  if (row.unreserved_great + row.unreserved_keep > row.unreserved_total) return false;
  const reservedTotal = total - row.unreserved_total;
  if (great - row.unreserved_great > reservedTotal) return false;
  if (keep - row.unreserved_keep > reservedTotal) return false;
  if (great + keep - (row.unreserved_great + row.unreserved_keep) > reservedTotal) return false;
  return true;
}

function isComponentCheck(row: unknown): row is ComponentCheckCounts {
  if (!exactFields(row, COMPONENT_CHECK_KEYS)) return false;
  if (!count(row.checked_combinations) || row.checked_combinations === 0) return false;
  if (!count(row.great_combinations, row.checked_combinations)) return false;
  if (!count(row.great_without_great_part, row.great_combinations)) return false;
  if (!count(row.great_from_all_dull_parts, row.great_without_great_part)) return false;
  if (!count(row.matched_or_beat_best_part, row.checked_combinations)) return false;
  if (!count(row.beat_best_part, row.matched_or_beat_best_part)) return false;
  // Every Great whole with zero Great parts must strictly beat its best part.
  if (row.beat_best_part < row.great_without_great_part) return false;
  // Every Great whole must match or beat its best part (no part can exceed Great).
  if (row.matched_or_beat_best_part < row.great_combinations) return false;
  // Great wholes that had a Great part account for at least that many ties or beats.
  if (row.matched_or_beat_best_part - row.beat_best_part < row.great_combinations - row.great_without_great_part) {
    return false;
  }
  return true;
}

function isSinglesRound(row: unknown): row is SinglesRoundCounts {
  if (!exactFields(row, SINGLES_ROUND_KEYS)) return false;
  if (!count(row.total) || row.total === 0) return false;
  if (
    !count(row.great, row.total) ||
    !count(row.keep, row.total) ||
    !count(row.dull, row.total)
  ) {
    return false;
  }
  return row.great + row.keep + row.dull === row.total;
}

/** Validate and load the committed combinations study record. Returns null if corrupt or incomplete. */
export function loadCombinationsStudy(raw: unknown = COMBINATIONS_RAW): CombinationsStudy | null {
  if (!exactFields(raw, ["as_of", "rounds", "component_check", "singles_rounds"])) return null;
  if (!calendarDay(raw.as_of)) return null;

  const { rounds, component_check, singles_rounds } = raw;
  if (!exactFields(rounds, ["first_try", "round_one", "round_two"])) return null;
  if (!isBaseRound(rounds.first_try)) return null;
  if (!isUnreservedRound(rounds.round_one)) return null;
  if (!isUnreservedRound(rounds.round_two)) return null;

  if (!isComponentCheck(component_check)) return null;

  if (!exactFields(singles_rounds, ["round_one", "round_two"])) return null;
  if (!isSinglesRound(singles_rounds.round_one)) return null;
  if (!isSinglesRound(singles_rounds.round_two)) return null;

  return {
    as_of: raw.as_of,
    rounds: {
      first_try: { ...rounds.first_try },
      round_one: { ...rounds.round_one },
      round_two: { ...rounds.round_two },
    },
    component_check: { ...component_check },
    singles_rounds: {
      round_one: { ...singles_rounds.round_one },
      round_two: { ...singles_rounds.round_two },
    },
  };
}

export function combinationsStudyTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("combinations-study-receipt"),
  };
}

export function singlesStudyTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("singles-study-receipt"),
  };
}

export function greatOrKeepCount(round: BaseCombinationRound): number {
  return round.great + round.keep;
}

export function otherCount(round: BaseCombinationRound): number {
  return round.fix + round.dull + round.drop;
}
