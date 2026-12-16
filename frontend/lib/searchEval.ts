/**
 * Owner-only 200-search grading set (#15675, Calls 363, 367, 368).
 *
 * Pure state helpers, request payload builders, keyboard bindings, card display
 * formatting (no raw sport keys, no title-duplicating outcome chips), and
 * totals formatting so unit tests can verify every rule in Node.
 */

import { getLeagueDisplay } from "@/lib/sportCategories";
import { isPlaceholderCardText } from "@/lib/text/noWordsRule";

export const EMPTY_SEARCH_SOMETHING_FIT_ANSWER = "something_should_have_come_up" as const;

export type SearchEvalAnswer =
  | "pick"
  | "nothing_fits"
  | typeof EMPTY_SEARCH_SOMETHING_FIT_ANSWER
  | "unclear";

export interface SearchEvalCard {
  card_id: string;
  kind: string;
  id: string | number;
  title: string;
  subtitle?: string;
  category?: string;
  outcomes?: string[];
  card_label?: string;
  league?: string | null;
  league_name?: string | null;
  sport_key?: string | null;
  sport_name?: string | null;
  commence_time?: string | null;
  status?: string | null;
  state?: string | null;
  group_title?: string | null;
  family_label?: string | null;
}

export interface SearchEvalItem {
  item_key: string;
  draw_index?: number;
  group?: string;
  count_band?: string;
  query: string;
  cards: SearchEvalCard[];
  refusedCardCount?: number;
}

export interface SearchEvalBatchResponse {
  slate_id: string;
  total: number;
  graded: number;
  pass_day_pt?: string | null;
  pass_day?: string | null;
  as_of_day?: string | null;
  captured_at?: string | null;
  items: SearchEvalItem[];
}

export interface SearchEvalGradeRequest {
  item_key: string;
  answer: SearchEvalAnswer;
  chosen_card_id: string | null;
  note?: string | null;
}

export interface SearchEvalGroupTotals {
  graded: number;
  right_first: number;
  wrong_first: number;
  nothing_shown?: number;
  nothing_shown_something_fit?: number;
  nothing_shown_fit?: number;
  nothing_shown_nothing_fit?: number;
  nothing_shown_unfit?: number;
  unclear: number;
  not_judged?: number;
}

export interface SearchEvalWeightedHeadline {
  right_first: number;
  wrong_first: number;
  nothing_shown?: number;
  nothing_shown_something_fit?: number;
  nothing_shown_fit?: number;
  nothing_shown_nothing_fit?: number;
  nothing_shown_unfit?: number;
  unclear: number;
  not_judged?: number;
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
  | { answer: typeof EMPTY_SEARCH_SOMETHING_FIT_ANSWER }
  | { answer: "unclear" };

export const NOTHING_FITS_LABEL = "Nothing here fits";
export const EMPTY_SEARCH_RIGHT_NOTHING_LABEL = "Right, nothing should come up";
export const EMPTY_SEARCH_SOMETHING_FIT_LABEL = "Something should have come up";
export const EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT = "What should have come up? (optional)";
export const UNCLEAR_LABEL = "Can't tell what they wanted";
export const NO_CARDS_FOUND_COPY = "No cards were found for this search.";
export const REFUSED_CARDS_COPY =
  "Returned cards had no usable titles and were withheld.";

const ONLY_INVISIBLE_OR_SPACE_RE = /^[\s\p{C}\p{Z}\u2800\u115F\u1160\u3164\uFFA0]*$/u;
const QUERY_PLACEHOLDER_RE = /^<[^<>]+>$/;
const EMBEDDED_QUERY_PLACEHOLDER_RE = /<[^\s<>]{1,32}>/;

/**
 * Call 379 item 2 card-title rule: delegates straight to the shared Call 379 v2
 * no-words / placeholder rule.
 */
export function isBlankOrPlaceholderSearchText(raw?: string | null): boolean {
  return isPlaceholderCardText(raw);
}

/**
 * Call 372 query rule: refuse `<...>` placeholders and strings made solely of
 * characters that draw nothing (whitespace / zero-width / format chars), while
 * keeping punctuation-only queries that a person typed (e.g. `...` or `???`).
 */
export function isBlankOrUnusableSearchQuery(raw?: string | null): boolean {
  const trimmed = (raw || "").trim();
  if (!trimmed) return true;
  if (QUERY_PLACEHOLDER_RE.test(trimmed) || EMBEDDED_QUERY_PLACEHOLDER_RE.test(trimmed)) {
    return true;
  }
  return ONLY_INVISIBLE_OR_SPACE_RE.test(trimmed);
}

export function formatPartialWithheldCardsCopy(withheldCount: number): string | null {
  if (withheldCount <= 0) return null;
  return withheldCount === 1
    ? "1 returned card had no title and is not shown."
    : `${withheldCount} returned cards had no titles and are not shown.`;
}

/** Drop cards with empty or placeholder titles so /grade/search never draws one. */
export function filterPlayableSearchEvalCards(
  cards?: readonly SearchEvalCard[] | null
): SearchEvalCard[] {
  if (!Array.isArray(cards)) return [];
  return cards.filter((c) => c && !isBlankOrPlaceholderSearchText(c.title));
}

export interface SanitizedSearchEvalItems {
  items: SearchEvalItem[];
  refusedQueryCount: number;
}

export function sanitizeSearchEvalItems(
  items?: readonly SearchEvalItem[] | null
): SanitizedSearchEvalItems {
  if (!Array.isArray(items)) return { items: [], refusedQueryCount: 0 };
  const kept: SearchEvalItem[] = [];
  let refusedQueryCount = 0;
  for (const item of items) {
    if (!item || isBlankOrUnusableSearchQuery(item.query)) {
      refusedQueryCount += 1;
      continue;
    }
    const rawCards = Array.isArray(item.cards) ? item.cards : [];
    const playable = filterPlayableSearchEvalCards(rawCards);
    kept.push({
      ...item,
      cards: playable,
      refusedCardCount: Math.max(0, rawCards.length - playable.length),
    });
  }
  return { items: kept, refusedQueryCount };
}

export const CARD_KIND_LABELS: Record<string, string> = {
  team: "Team",
  collection: "Collection",
  event_concept: "Tournament page",
  tournament: "Tournament page",
  event: "Game",
  market: "Market",
  family_headline: "Market",
};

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

export function cardKindLabel(card: Pick<SearchEvalCard, "kind" | "card_label">): string {
  if (card.card_label && card.card_label.trim()) return card.card_label.trim();
  const raw = (card.kind || "").trim().toLowerCase();
  return CARD_KIND_LABELS[raw] || "Market";
}

/** Convert raw sport/league keys (`basketball_nba`) to display names, leaving readable brands alone. */
export function formatLeagueOrCategory(raw?: string | null): string {
  const trimmed = (raw || "").trim();
  if (!trimmed) return "";
  if (/^[a-z0-9]+(?:_[a-z0-9]+)+$/i.test(trimmed)) {
    return getLeagueDisplay(trimmed.toLowerCase());
  }
  return trimmed;
}

export function formatGameWhenPt(iso?: string | null): string {
  const raw = (iso || "").trim();
  if (!raw) return "";
  const dt = new Date(raw);
  if (Number.isNaN(dt.getTime())) return "";
  try {
    const formatted = new Intl.DateTimeFormat("en-US", {
      timeZone: "America/Los_Angeles",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }).format(dt);
    return `${formatted} PT`;
  } catch {
    return "";
  }
}

export function formatPassDay(raw?: string | null): string {
  const trimmed = (raw || "").trim();
  if (!trimmed) return "";
  const dateOnly = trimmed.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (dateOnly) {
    const dt = new Date(Date.UTC(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3])));
    try {
      return new Intl.DateTimeFormat("en-US", {
        timeZone: "UTC",
        month: "short",
        day: "numeric",
      }).format(dt);
    } catch {
      return trimmed;
    }
  }
  const dt = new Date(trimmed);
  if (Number.isNaN(dt.getTime())) return trimmed;
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone: "America/Los_Angeles",
      month: "short",
      day: "numeric",
    }).format(dt);
  } catch {
    return trimmed;
  }
}

export function formatCardStateLabel(status?: string | null): string {
  const clean = (status || "").trim().toLowerCase();
  if (!clean) return "";
  if (clean === "scheduled" || clean === "upcoming" || clean === "pre") return "Scheduled";
  if (clean === "in_progress" || clean === "live") return "Live";
  if (clean === "completed" || clean === "closed" || clean === "final") return "Final";
  if (clean === "open" || clean === "active") return "Open";
  if (clean === "settled" || clean === "resolved") return "Settled";
  return clean.slice(0, 1).toUpperCase() + clean.slice(1);
}

/** Build the reader-facing subline for one card under Call 368 Rule 4 (zero raw sport keys). */
export function formatCardMetaLine(card: SearchEvalCard): string {
  const kind = (card.kind || "").trim().toLowerCase();
  const league = formatLeagueOrCategory(
    card.league_name || card.sport_name || card.league || card.sport_key || card.category
  );
  const subtitle = formatLeagueOrCategory(card.subtitle);
  const stateLabel = formatCardStateLabel(card.status || card.state);

  if (kind === "event") {
    const when = formatGameWhenPt(card.commence_time);
    return dedupeParts([subtitle, when, stateLabel, league]).join(" · ");
  }

  if (kind === "team") {
    return dedupeParts([subtitle, league]).join(" · ");
  }

  if (kind === "collection") {
    const cleanedLeague = league.toLowerCase() === "collection" ? "" : league;
    return dedupeParts([subtitle, cleanedLeague]).join(" · ");
  }

  if (kind === "event_concept" || kind === "tournament") {
    const cleanedLeague = league.toLowerCase() === "event" ? "" : league;
    return dedupeParts([subtitle, cleanedLeague]).join(" · ");
  }

  const groupLine = (card.group_title || card.family_label || "").trim();
  return dedupeParts([groupLine, subtitle, stateLabel, league]).join(" · ");
}

function normalizeMetaSegment(segment: string): string {
  const trimmed = segment.trim();
  if (!trimmed) return "";
  const lower = trimmed.toLowerCase();
  if (
    lower === "scheduled" ||
    lower === "live" ||
    lower === "final" ||
    lower === "open" ||
    lower === "settled"
  ) {
    return formatCardStateLabel(lower);
  }
  return formatLeagueOrCategory(trimmed);
}

function dedupeParts(parts: Array<string | undefined | null>): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of parts) {
    const raw = (part || "").trim();
    if (!raw) continue;
    for (const seg of raw.split(" · ")) {
      const clean = normalizeMetaSegment(seg);
      if (!clean) continue;
      const key = clean.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(clean);
    }
  }
  return out;
}

/** Drop outcome chips that merely repeat words already in the card title. */
export function visibleCardOutcomes(card: Pick<SearchEvalCard, "kind" | "title" | "outcomes">): string[] {
  const outcomes = card.outcomes || [];
  if (outcomes.length === 0) return [];
  const titleNorm = (card.title || "").trim().toLowerCase();
  const kept: string[] = [];
  const seen = new Set<string>();
  for (const o of outcomes) {
    const clean = (o || "").trim();
    if (!clean) continue;
    const norm = clean.toLowerCase();
    if (titleNorm && titleNorm.includes(norm)) continue;
    if (seen.has(norm)) continue;
    seen.add(norm);
    kept.push(clean);
    if (kept.length >= 4) break;
  }
  return kept;
}

/** Extract the five scored Call 368 counts plus `not_judged` cleanly across field aliases. */
export function extractOutcomeCounts(
  row: Partial<SearchEvalGroupTotals & SearchEvalWeightedHeadline>
): {
  rightFirst: number;
  wrongFirst: number;
  nothingShownSomethingFit: number;
  nothingShownNothingFit: number;
  unclear: number;
  notJudged: number;
} {
  const nothingFit =
    row.nothing_shown_something_fit ??
    row.nothing_shown_fit ??
    0;
  const nothingUnfit =
    row.nothing_shown_nothing_fit ??
    row.nothing_shown_unfit ??
    0;
  const fallbackNothing =
    nothingFit === 0 && nothingUnfit === 0 ? Number(row.nothing_shown || 0) : 0;
  return {
    rightFirst: Number(row.right_first || 0),
    wrongFirst: Number(row.wrong_first || 0),
    nothingShownSomethingFit: Number(nothingFit) + fallbackNothing,
    nothingShownNothingFit: Number(nothingUnfit),
    unclear: Number(row.unclear || 0),
    notJudged: Number(row.not_judged || 0),
  };
}

/** Build the exact POST /api/admin/ranking/search-eval/grade request payload. */
export function buildGradePayload(
  itemKey: string,
  answer: SearchEvalAnswer,
  chosenCardId?: string | null,
  note?: string | null,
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
  if (answer === EMPTY_SEARCH_SOMETHING_FIT_ANSWER) {
    const cleanNote = (note || "").trim().slice(0, 160);
    return cleanNote
      ? {
          item_key: itemKey,
          answer,
          chosen_card_id: null,
          note: cleanNote,
        }
      : {
          item_key: itemKey,
          answer,
          chosen_card_id: null,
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
  cardCount: number,
  opts?: { isEmptySearch?: boolean },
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
  if (opts?.isEmptySearch && (key === "s" || key === "S")) {
    return { answer: EMPTY_SEARCH_SOMETHING_FIT_ANSWER };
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
