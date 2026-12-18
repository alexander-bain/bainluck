import { calendarDay, count, exactFields } from "@/lib/ranking/funTotals";

export const TRAITS = {
  familiarity: "Familiar subjects",
  surprise: "Unexpected outcomes",
  conversation: "Good conversation starters",
  intuition: "Easy to guess by instinct",
  stakes: "A lot at stake",
  novelty: "Unusual subjects",
  curiosity: "Makes you curious",
  specificity: "Specific outcomes",
} as const;

interface Lesson {
  field: keyof typeof TRAITS;
  great: number;
  judgments: number;
  other_great: number;
  other_judgments: number;
}

interface Comparison {
  previous_great_20: number;
  current_great_20: number;
}

export interface FunProgress {
  version: 1;
  week_start: string;
  as_of: string;
  great: number;
  judgments: number;
  lessons: Lesson[];
  comparison: Comparison | null;
}

function validLesson(value: unknown): value is Lesson {
  return exactFields(value, ["field", "great", "judgments", "other_great", "other_judgments"]) &&
    typeof value.field === "string" && Object.prototype.hasOwnProperty.call(TRAITS, value.field) &&
    count(value.judgments) && value.judgments > 0 && count(value.great, value.judgments) &&
    count(value.other_judgments) && value.other_judgments > 0 && count(value.other_great, value.other_judgments);
}

function comparison(value: unknown): value is Comparison {
  return exactFields(value, ["previous_great_20", "current_great_20"]) &&
    count(value.previous_great_20, 20) && count(value.current_great_20, 20);
}

// The local report only contains dated counts. Never render strings from an
// arbitrary file, including its name, errors, market words or individual grades.
export function parseFunProgress(value: unknown): FunProgress | null {
  if (!exactFields(value, ["version", "week_start", "as_of", "great", "judgments", "lessons", "comparison"]) ||
      value.version !== 1 || !calendarDay(value.week_start) || !calendarDay(value.as_of) ||
      value.week_start > value.as_of || Date.parse(value.as_of) - Date.parse(value.week_start) >= 7 * 86400000 ||
      !count(value.judgments) || !count(value.great, value.judgments) ||
      !Array.isArray(value.lessons) || !value.lessons.every(validLesson) ||
      new Set(value.lessons.map(l => l.field)).size !== value.lessons.length ||
      (value.comparison !== null && !comparison(value.comparison))) return null;
  return {
    version: 1, week_start: value.week_start, as_of: value.as_of, great: value.great,
    judgments: value.judgments, lessons: value.lessons, comparison: value.comparison,
  };
}
