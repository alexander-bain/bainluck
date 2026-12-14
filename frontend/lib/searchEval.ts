/**
 * Owner-only 200-search grading set (#15675, Call 363).
 *
 * Pure state helpers, request payload builders, keyboard bindings, and
 * totals formatting so unit tests can verify every rule in Node.
 */

export type SearchEvalAnswer = "pick" | "nothing_fits" | "unclear";

export interface SearchEvalCard {
  card_id: string;
  kind: string;
  id: string | number;
  title: string;
  subtitle?: string;
  category?: string;
  outcomes?: string[];
}

export interface SearchEvalItem {
  item_key: string;
  draw_index?: number;
  group?: string;
  count_band?: string;
  query: string;
  cards: SearchEvalCard[];
}

export interface SearchEvalBatchResponse {
  slate_id: string;
  total: number;
  graded: number;
  items: SearchEvalItem[];
}

export interface SearchEvalGradeRequest {
  item_key: string;
  answer: SearchEvalAnswer;
  chosen_card_id: string | null;
}

export interface SearchEvalGroupTotals {
  graded: number;
  right_first: number;
  wrong_first: number;
  nothing_shown: number;
  unclear: number;
}

export interface SearchEvalWeightedHeadline {
  right_first: number;
  wrong_first: number;
  nothing_shown: number;
  unclear: number;
  total_weight: number;
}

export interface SearchEvalScoresResponse {
  slate_id: string;
  include_held_back?: boolean;
  per_group: Record<string, SearchEvalGroupTotals>;
  weighted_headline: Partial<SearchEvalWeightedHeadline>;
}

export type SearchEvalAction =
  | { answer: "pick"; cardIndex: number }
  | { answer: "nothing_fits" }
  | { answer: "unclear" };

export const NOTHING_FITS_LABEL = "Nothing here fits";
export const UNCLEAR_LABEL = "Can't tell what they wanted";

export const SEARCH_EVAL_GROUP_LABELS: Record<string, string> = {
  top_20: "Top 20 searches",
  repeated_hit: "Repeated hits",
  single_hit: "One-time hits",
  zero_result_repeated: "Repeated empty searches",
  zero_result_single: "One-time empty searches",
};

export function groupLabel(groupKey: string): string {
  return SEARCH_EVAL_GROUP_LABELS[groupKey] || groupKey.replace(/_/g, " ");
}

/** Build the exact POST /api/admin/ranking/search-eval/grade request payload. */
export function buildGradePayload(
  itemKey: string,
  answer: SearchEvalAnswer,
  chosenCardId?: string | null
): SearchEvalGradeRequest {
  if (answer === "pick") {
    if (!chosenCardId) {
      throw new Error("chosenCardId is required when answer is pick");
    }
    return {
      item_key: itemKey,
      answer,
      chosen_card_id: chosenCardId,
    };
  }
  return {
    item_key: itemKey,
    answer,
    chosen_card_id: null,
  };
}

/** Map a key press while grading to a candidate pick (1-6) or non-pick answer. */
export function keyToSearchEvalAction(
  key: string,
  cardCount: number
): SearchEvalAction | null {
  if (/^[1-6]$/.test(key)) {
    const idx = Number(key) - 1;
    if (idx < cardCount) {
      return { answer: "pick", cardIndex: idx };
    }
    return null;
  }
  if (key === "n" || key === "N") {
    return { answer: "nothing_fits" };
  }
  if (key === "c" || key === "C" || key === "u" || key === "U") {
    return { answer: "unclear" };
  }
  return null;
}

export function formatHeadlineShare(part: number, totalWeight: number): string {
  if (!totalWeight || totalWeight <= 0) return "0%";
  const pct = Math.round((part / totalWeight) * 100);
  return `${pct}%`;
}

export function orderedGroupEntries(
  perGroup: Record<string, SearchEvalGroupTotals>
): Array<[string, SearchEvalGroupTotals]> {
  const canonicalOrder = Object.keys(SEARCH_EVAL_GROUP_LABELS);
  const rank = (key: string) => {
    const idx = canonicalOrder.indexOf(key);
    return idx === -1 ? canonicalOrder.length : idx;
  };
  return Object.entries(perGroup).sort(([a], [b]) => {
    const diff = rank(a) - rank(b);
    return diff !== 0 ? diff : a.localeCompare(b);
  });
}
