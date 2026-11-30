/**
 * #11937 — pure state/API helpers for `/grade/size-pairs`, the 100 frozen blind
 * "Which of these two is bigger?" comparisons across games, teams, and markets.
 */

export const SIZE_PAIR_CHOICES = ["left", "right", "same"] as const;
export type SizePairChoice = (typeof SIZE_PAIR_CHOICES)[number];

export const SIZE_PAIR_CHOICE_LABELS: Record<SizePairChoice, string> = {
  left: "Left is bigger",
  right: "Right is bigger",
  same: "About the same",
};

export const SIZE_PAIR_KIND_LABELS: Record<string, string> = {
  game: "Game",
  team: "Team",
  market: "Market",
};

export interface SizePairSide {
  title: string;
  subtitle: string;
}

export interface SizePairEntry {
  id: string;
  index: number;
  kind: string;
  left: SizePairSide;
  right: SizePairSide;
}

export interface SizePairsDeck {
  slate_id: string;
  surface: string;
  pass_threshold: number;
  total_pairs: number;
  graded_ids?: string[];
  last_graded_id?: string | null;
  pairs: SizePairEntry[];
}

export interface SizePairPickResult {
  pair_id: string;
  index: number;
  kind: string;
  grader: string;
  pick: string;
  expected: string;
  picked_title: string;
  expected_title: string;
  agrees: boolean;
  a_title: string;
  b_title: string;
  a_score: number;
  b_score: number;
  score_gap: number;
}

export interface SizePairsResultsSummary {
  graded_count: number;
  agree_count: number;
  disagree_count: number;
  same_count: number;
  agreement_pct: number;
  passes: boolean;
}

export interface SizePairsResultsResponse {
  slate_id: string;
  total_pairs: number;
  pass_threshold: number;
  same_tolerance?: number;
  disagreements: SizePairPickResult[];
  summary: SizePairsResultsSummary;
}

const SLATE_REF = /^[A-Za-z0-9-]{1,64}$/;

export function sizePairsSlateFromSearch(search: string): string | null {
  const raw = new URLSearchParams(search).get("slate");
  return raw && SLATE_REF.test(raw) ? raw : null;
}

export function sizePairsPath(slate: string | null = null): string {
  if (!slate) return "/api/admin/ranking/size-pairs";
  return `/api/admin/ranking/size-pairs?${new URLSearchParams({ slate }).toString()}`;
}

export function sizePairsPicksPath(slateId: string, grader: string): string {
  const params = new URLSearchParams({ slate_id: slateId, grader });
  return `/api/admin/ranking/size-pairs-picks?${params.toString()}`;
}

export function sizePairsInit(grader: string | null): RequestInit | undefined {
  const trimmed = grader ? grader.trim() : "";
  return trimmed ? { headers: { "X-Grader-Name": encodeURIComponent(trimmed) } } : undefined;
}

/** Index of the first pair not yet graded by this grader, or `pairs.length` when complete. */
export function nextUngradedPairIndex(
  pairs: readonly SizePairEntry[],
  gradedIds: ReadonlySet<string> | readonly string[],
): number {
  const done = gradedIds instanceof Set ? gradedIds : new Set(gradedIds);
  const idx = pairs.findIndex((p) => !done.has(p.id));
  return idx === -1 ? pairs.length : idx;
}

export function sizePairKindLabel(kind: string): string {
  return SIZE_PAIR_KIND_LABELS[kind] ?? kind;
}
