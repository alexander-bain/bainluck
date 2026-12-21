export interface DailyRankingSide {
  great_20: number;
  great_or_keep_20: number;
  subjects_20: number;
}

export type DailyRankingDecision =
  | "baseline"
  | "incomplete"
  | "invalid"
  | "hold"
  | "promote";

export interface DailyRankingDay {
  area: "fun";
  day: string;
  decision: DailyRankingDecision;
  graded: number;
  eligible: number;
  champion: DailyRankingSide | null;
  challenger: DailyRankingSide | null;
}

export interface DailyRankingResponse {
  days: DailyRankingDay[];
}

export const DAILY_RANKING_VERDICTS: Record<DailyRankingDecision, string> = {
  baseline: "First complete review. The current ranking stays.",
  hold: "The challenger did not clear every check. The current ranking stays.",
  promote: "The challenger earned the next turn.",
  incomplete: "Partial review. The current ranking stays.",
  invalid: "We could not verify this review. The current ranking stays.",
};

export const DAILY_RANKING_MEASURES = [
  ["great_20", "Great"],
  ["great_or_keep_20", "Great or Keep"],
  ["subjects_20", "Distinct subjects"],
] as const;

export const DAILY_RANKING_COPY = {
  heading: "Daily ranking",
  caption: "Results among each ranking's top twenty",
  columnLabel: "Best twenty",
  championLabel: "Champion",
  challengerLabel: "Challenger",
  unscoredLabel: "Unscored",
  earlierDaysLabel: "Earlier days",
  emptyLabel: "No blind comparisons have closed yet.",
  unavailableLabel: "Daily rankings are unavailable.",
  loadingLabel: "Loading daily rankings…",
  gradedSuffix: "eligible markets graded.",
  sourceLabel: "Daily ranking totals",
  footnote:
    "The champion picks today's markets. Both rankings share a blind review. Each market counts once. A majority of its graders must agree for it to count as Great.",
} as const;

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isValidIsoDate(day: unknown): day is string {
  if (typeof day !== "string" || !/^\d{4}-\d\d-\d\d$/.test(day)) {
    return false;
  }
  const parsed = Date.parse(day);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 10) === day;
}

export const DAILY_RANKING_TOP = 20;
export const PROMOTE_GREAT_MARGIN = 2;
export const PROMOTE_MIN_SUBJECTS = 16;

export function meetsPromoteTotals(
  champion: DailyRankingSide,
  challenger: DailyRankingSide,
): boolean {
  return (
    challenger.great_20 >= champion.great_20 + PROMOTE_GREAT_MARGIN &&
    challenger.great_or_keep_20 >= champion.great_or_keep_20 &&
    challenger.subjects_20 >= Math.max(PROMOTE_MIN_SUBJECTS, champion.subjects_20)
  );
}

export function fitsSharedPool(
  graded: number,
  champion: DailyRankingSide,
  challenger: DailyRankingSide,
): boolean {
  const extra = graded - DAILY_RANKING_TOP;
  if (extra < 0) {
    return false;
  }
  const champKeepOnly = champion.great_or_keep_20 - champion.great_20;
  const chalKeepOnly = challenger.great_or_keep_20 - challenger.great_20;
  const champRest = DAILY_RANKING_TOP - champion.great_or_keep_20;
  const chalRest = DAILY_RANKING_TOP - challenger.great_or_keep_20;
  const requiredSubstitutions =
    Math.max(0, challenger.great_20 - champion.great_20) +
    Math.max(0, chalKeepOnly - champKeepOnly) +
    Math.max(0, chalRest - champRest);
  const subjectDiff = Math.abs(challenger.subjects_20 - champion.subjects_20);
  return requiredSubstitutions <= extra && subjectDiff <= extra;
}

export function isValidDailyRankingSide(side: unknown): side is DailyRankingSide | null {
  if (side === null) {
    return true;
  }
  if (!isPlainRecord(side)) {
    return false;
  }
  const great = side.great_20;
  const greatOrKeep = side.great_or_keep_20;
  const subjects = side.subjects_20;
  if (
    typeof great !== "number" ||
    typeof greatOrKeep !== "number" ||
    typeof subjects !== "number"
  ) {
    return false;
  }
  const counts = [great, greatOrKeep, subjects];
  return (
    counts.every((n) => Number.isInteger(n) && n >= 0 && n <= 20) &&
    great <= greatOrKeep
  );
}

export function readDailyRankingDays(data: unknown): DailyRankingDay[] | null {
  if (!isPlainRecord(data)) {
    return null;
  }
  const days = data.days;
  if (!Array.isArray(days) || days.length > 7) {
    return null;
  }

  for (let i = 0; i < days.length; i += 1) {
    const d = days[i];
    if (!isPlainRecord(d)) {
      return null;
    }
    if (d.area !== "fun" || !isValidIsoDate(d.day)) {
      return null;
    }
    if (i > 0 && d.day >= (days[i - 1] as DailyRankingDay).day) {
      return null;
    }
    if (
      typeof d.decision !== "string" ||
      !Object.prototype.hasOwnProperty.call(DAILY_RANKING_VERDICTS, d.decision)
    ) {
      return null;
    }
    const graded = d.graded;
    const eligible = d.eligible;
    if (
      typeof graded !== "number" ||
      typeof eligible !== "number" ||
      !Number.isInteger(graded) ||
      !Number.isInteger(eligible) ||
      eligible < 100 ||
      eligible > 500 ||
      graded < 0 ||
      graded > eligible
    ) {
      return null;
    }
    if (!isValidDailyRankingSide(d.champion) || !isValidDailyRankingSide(d.challenger)) {
      return null;
    }
    const decision = d.decision as DailyRankingDecision;
    const champion = d.champion;
    const challenger = d.challenger;
    // A side needs at least 20 answered markets to carry top-20 totals.
    if (graded < DAILY_RANKING_TOP && (champion !== null || challenger !== null)) {
      return null;
    }
    // Two scored twenties draw from one shared pool of graded markets.
    if (champion !== null && challenger !== null && !fitsSharedPool(graded, champion, challenger)) {
      return null;
    }
    if (decision === "invalid") {
      if (champion !== null || challenger !== null) {
        return null;
      }
    } else if (decision === "incomplete") {
      if (graded >= eligible) {
        return null;
      }
    } else if (decision === "baseline") {
      if (graded !== eligible || champion === null) {
        return null;
      }
    } else if (graded !== eligible || champion === null || challenger === null) {
      // hold and promote require full grading and both sides scored.
      return null;
    } else if (decision === "promote" && !meetsPromoteTotals(champion, challenger)) {
      // Reject visibly contradictory promote verdicts; statistical tail stays server-side.
      return null;
    }
  }

  return days as DailyRankingDay[];
}

export function isDailyRankingWin(row: DailyRankingDay): boolean {
  return (
    row.decision === "promote" &&
    row.graded === row.eligible &&
    row.champion !== null &&
    row.challenger !== null &&
    meetsPromoteTotals(row.champion, row.challenger)
  );
}
