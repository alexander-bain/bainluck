import type {
  FuturesMarket,
  SearchCardNumberMeta,
  SearchNumberIntentMeta,
  SearchNumberSearchKind,
} from "./types";

/**
 * Constants matching `backend/app/utils/number_search.py` (#15578, Decision 775: A).
 */
export const NUMBER_SEARCH_CLOSE_MAX_GAP_PCT = 5;
export const NUMBER_SEARCH_BIG_LEAD_MIN_GAP_PCT = 30;
export const NUMBER_SEARCH_LONG_SHOT_MAX_PCT = 10;
export const NUMBER_SEARCH_AROUND_RADIUS_PCT = 3;
export const NUMBER_SEARCH_DEFAULT_TARGET_PCT = 40;
export const NUMBER_SEARCH_AROUND_PRESETS = [25, 40, 50, 75] as const;

export interface NumberSearchShortcutSpec {
  kind: SearchNumberSearchKind;
  label: string;
  query: string;
  rangeNote: string;
}

export const NUMBER_SEARCH_SHORTCUTS: readonly NumberSearchShortcutSpec[] = [
  {
    kind: "close_races",
    label: "Close races",
    query: "close races",
    rangeNote: `Top two within ${NUMBER_SEARCH_CLOSE_MAX_GAP_PCT} pts`,
  },
  {
    kind: "around_chance",
    label: `Around ${NUMBER_SEARCH_DEFAULT_TARGET_PCT}%`,
    query: `around ${NUMBER_SEARCH_DEFAULT_TARGET_PCT}%`,
    rangeNote: `${NUMBER_SEARCH_DEFAULT_TARGET_PCT - NUMBER_SEARCH_AROUND_RADIUS_PCT}% to ${NUMBER_SEARCH_DEFAULT_TARGET_PCT + NUMBER_SEARCH_AROUND_RADIUS_PCT}%`,
  },
  {
    kind: "big_leads",
    label: "Big leads",
    query: "big leads",
    rangeNote: `Top two ${NUMBER_SEARCH_BIG_LEAD_MIN_GAP_PCT}+ pts apart`,
  },
  {
    kind: "long_shots",
    label: "Long shots",
    query: "long shots",
    rangeNote: `Yes/no at ${NUMBER_SEARCH_LONG_SHOT_MAX_PCT}% or under`,
  },
];

export function clampAroundPercent(raw: number): number {
  if (!Number.isFinite(raw)) return NUMBER_SEARCH_DEFAULT_TARGET_PCT;
  return Math.max(0, Math.min(100, Math.round(raw)));
}

export function buildAroundChanceQuery(targetPct: number): string {
  return `around ${clampAroundPercent(targetPct)}%`;
}

export function aroundRangeLabel(targetPct: number): string {
  const target = clampAroundPercent(targetPct);
  const low = Math.max(0, target - NUMBER_SEARCH_AROUND_RADIUS_PCT);
  const high = Math.min(100, target + NUMBER_SEARCH_AROUND_RADIUS_PCT);
  return `${low}% to ${high}%`;
}

export function searchShortcutHref(query: string): string {
  return `/search?q=${encodeURIComponent(query)}`;
}

export function describeNumberSearchRule(meta: SearchNumberIntentMeta): {
  title: string;
  rule: string;
} {
  const cleanCategory = meta.category?.trim();
  const scopeSuffix = cleanCategory ? ` in ${cleanCategory}` : "";
  switch (meta.kind) {
    case "close_races":
      return {
        title: `Close races${scopeSuffix}`,
        rule: `Top two outcomes within ${NUMBER_SEARCH_CLOSE_MAX_GAP_PCT} points, closest first.`,
      };
    case "around_chance": {
      const target = clampAroundPercent(meta.target_pct ?? NUMBER_SEARCH_DEFAULT_TARGET_PCT);
      return {
        title: `Around ${target}%${scopeSuffix}`,
        rule: `${aroundRangeLabel(target)}, nearest to ${target}% first.`,
      };
    }
    case "big_leads":
      return {
        title: `Big leads${scopeSuffix}`,
        rule: `Top two outcomes at least ${NUMBER_SEARCH_BIG_LEAD_MIN_GAP_PCT} points apart, largest gap first.`,
      };
    case "long_shots":
      return {
        title: `Long shots${scopeSuffix}`,
        rule: `Open yes or no markets at ${NUMBER_SEARCH_LONG_SHOT_MAX_PCT}% or under, smallest first.`,
      };
  }
}

export function formatNumberSearchCardBadge(
  market: Pick<FuturesMarket, "number_search">,
  fallbackMeta?: SearchCardNumberMeta | null,
): string | null {
  const meta = market.number_search ?? fallbackMeta;
  if (!meta) return null;
  if (meta.kind === "close_races" || meta.kind === "big_leads") {
    if (typeof meta.gap_pct !== "number" || !Number.isFinite(meta.gap_pct)) return null;
    const gap = Math.max(0, Math.round(meta.gap_pct));
    return `Gap: ${gap} ${gap === 1 ? "pt" : "pts"}`;
  }
  if (typeof meta.chance_pct !== "number" || !Number.isFinite(meta.chance_pct)) return null;
  const pct = clampAroundPercent(meta.chance_pct);
  return `Chance: ${pct}%`;
}
