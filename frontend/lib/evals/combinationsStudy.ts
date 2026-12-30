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

export const WAVE_THREE_DISCOVER_GROUP_ORDER = [
  "top_ranked",
  "overlooked",
  "live_top",
  "random_control",
] as const;
export type WaveThreeDiscoverGroupId = (typeof WAVE_THREE_DISCOVER_GROUP_ORDER)[number];

export const WAVE_THREE_COMBO_GROUP_ORDER = [
  "verified_model",
  "matched_control",
] as const;
export type WaveThreeComboGroupId = (typeof WAVE_THREE_COMBO_GROUP_ORDER)[number];

export const WAVE_THREE_FAMILY_ORDER = [
  "civic_collisions",
  "longshot_comparisons",
  "open_ended_scout",
  "parallel_families",
  "single_subject_crossroads",
] as const;
export type WaveThreeFamilyId = (typeof WAVE_THREE_FAMILY_ORDER)[number];

export const WAVE_FOUR_DISCOVER_GROUP_ORDER = [
  "top_ranked",
  "overlooked",
  "live_top",
  "random_control",
] as const;
export type WaveFourDiscoverGroupId = (typeof WAVE_FOUR_DISCOVER_GROUP_ORDER)[number];

export const WAVE_FOUR_LAYOUT_ORDER = ["two_choice", "multi_row"] as const;
export type WaveFourLayoutId = (typeof WAVE_FOUR_LAYOUT_ORDER)[number];

export const WAVE_FOUR_COMBO_GROUP_ORDER = [
  "ordinary_parts",
  "model_top",
  "matched_control",
] as const;
export type WaveFourComboGroupId = (typeof WAVE_FOUR_COMBO_GROUP_ORDER)[number];

export const WAVE_FOUR_FAMILY_ORDER = [
  "open_ended_scout",
  "longshot_comparisons",
  "civic_collisions",
] as const;
export type WaveFourFamilyId = (typeof WAVE_FOUR_FAMILY_ORDER)[number];

export const WAVE_FIVE_DISCOVER_GROUP_ORDER = [
  "overlooked",
  "top_ranked",
  "live_top",
  "random_control",
] as const;
export type WaveFiveDiscoverGroupId = (typeof WAVE_FIVE_DISCOVER_GROUP_ORDER)[number];

export const WAVE_FIVE_COMBO_GROUP_ORDER = [
  "ordinary_parts",
  "matched_control",
] as const;
export type WaveFiveComboGroupId = (typeof WAVE_FIVE_COMBO_GROUP_ORDER)[number];

export const WAVE_FIVE_FAMILY_ORDER = [
  "open_ended_scout",
  "longshot_comparisons",
] as const;
export type WaveFiveFamilyId = (typeof WAVE_FIVE_FAMILY_ORDER)[number];

export const WAVE_SIX_DISCOVER_GROUP_ORDER = [
  "fresh_post_archive",
  "top_ranked",
  "overlooked",
  "random_control",
] as const;
export type WaveSixDiscoverGroupId = (typeof WAVE_SIX_DISCOVER_GROUP_ORDER)[number];

export const WAVE_SIX_COMBO_GROUP_ORDER = [
  "model_candidates",
  "matched_control",
] as const;
export type WaveSixComboGroupId = (typeof WAVE_SIX_COMBO_GROUP_ORDER)[number];

export const WAVE_SIX_STRATA_ORDER = ["pairs", "trios", "four_way"] as const;
export type WaveSixStrataId = (typeof WAVE_SIX_STRATA_ORDER)[number];

export const WAVE_SEVEN_B_DISCOVER_GROUP_ORDER = [
  "fresh_binary",
  "older_mainstream",
  "random_control",
] as const;
export type WaveSevenBDiscoverGroupId = (typeof WAVE_SEVEN_B_DISCOVER_GROUP_ORDER)[number];

export const WAVE_SEVEN_B_COMBO_GROUP_ORDER = [
  "model_pairs",
  "model_trio",
  "matched_control",
] as const;
export type WaveSevenBComboGroupId = (typeof WAVE_SEVEN_B_COMBO_GROUP_ORDER)[number];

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

export interface WaveThreeFamilyCounts {
  total: number;
  great: number;
  playable: number;
}

export interface WaveThreeDiscoverProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveThreeDiscoverGroupId, SinglesRoundCounts>;
  fisher_p: {
    top_vs_live_great: number;
    top_vs_live_playable: number;
    overlooked_vs_random_playable: number;
  };
  ranking: {
    auc_great: number;
    auc_playable: number;
    auc_great_vs_keep: number;
    brier_great: number;
    exact_correct: number;
    exact_total: number;
    top_twenty: SinglesRoundCounts;
    great_outside_old_screen: number;
    old_screen_size: number;
  };
  minutes_before_card_update: number;
}

export interface WaveThreeComboProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveThreeComboGroupId, SinglesRoundCounts>;
  fisher_p: {
    model_vs_control_great: number;
    model_vs_control_playable: number;
  };
  ranking: {
    auc_great_all: number;
    auc_great_model: number;
    auc_playable_all: number;
    exact_correct: number;
    exact_total: number;
  };
  families: Record<WaveThreeFamilyId, WaveThreeFamilyCounts>;
}

export interface WaveThreeProspective {
  cumulative_cards: number;
  discover: WaveThreeDiscoverProspective;
  combinations: WaveThreeComboProspective;
}

export interface WaveFourDiscoverProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveFourDiscoverGroupId, SinglesRoundCounts>;
  layouts: Record<WaveFourLayoutId, SinglesRoundCounts>;
  fisher_p: {
    top_vs_random_playable: number;
    top_vs_random_great: number;
    overlooked_vs_random_playable: number;
  };
  ranking: {
    auc_great_model: number;
    auc_playable_model: number;
    auc_great_all: number;
    auc_playable_all: number;
    brier_great: number;
    exact_correct: number;
    exact_total: number;
    top_twenty: SinglesRoundCounts;
    great_outside_old_screen: number;
    old_screen_size: number;
  };
}

export interface WaveFourComboProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveFourComboGroupId, BaseCombinationRound>;
  great_from_low_standalone_parts: number;
  fisher_p: {
    model_vs_control_playable: number;
    model_vs_control_great: number;
    ordinary_vs_control_playable: number;
  };
  ranking: {
    rubric_auc_great_model: number;
    rubric_auc_playable_model: number;
    rubric_auc_great_top30: number;
    rubric_auc_great_all: number;
    rubric_auc_playable_all: number;
    linear_auc_great_model: number;
    linear_auc_playable_model: number;
    linear_auc_great_top30: number;
    linear_auc_great_all: number;
    linear_auc_playable_all: number;
  };
  families: Record<WaveFourFamilyId, WaveThreeFamilyCounts>;
}

export interface WaveFourProspective {
  cumulative_cards: number;
  discover: WaveFourDiscoverProspective;
  combinations: WaveFourComboProspective;
}

export interface WaveFiveDiscoverProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveFiveDiscoverGroupId, BaseCombinationRound>;
  layouts: Record<WaveFourLayoutId, BaseCombinationRound>;
  ranking: {
    auc_great_model: number;
    auc_playable_model: number;
    brier_great_model: number;
    auc_great_all: number;
    auc_playable_all: number;
    brier_great_all: number;
    exact_correct: number;
    exact_total: number;
    great_outside_old_screen: number;
    old_screen_size: number;
  };
}

export interface WaveFiveComboProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveFiveComboGroupId, SinglesRoundCounts>;
  fisher_p: {
    ordinary_vs_control_playable: number;
  };
  ranking: {
    rubric_auc_great_model: number;
    rubric_auc_playable_model: number;
    synergy_auc_great_model: number;
    synergy_auc_playable_model: number;
    synergy_brier_great_model: number;
    combined_auc_great_model: number;
    combined_auc_playable_model: number;
    rubric_auc_great_all: number;
    rubric_auc_playable_all: number;
    synergy_auc_great_all: number;
    synergy_auc_playable_all: number;
    combined_auc_great_all: number;
    combined_auc_playable_all: number;
    exact_correct: number;
    exact_total: number;
  };
  families: Record<WaveFiveFamilyId, WaveThreeFamilyCounts>;
}

export interface WaveFiveProspective {
  cumulative_cards: number;
  discover: WaveFiveDiscoverProspective;
  combinations: WaveFiveComboProspective;
}

export interface WaveSixOptionStratum {
  model: SinglesRoundCounts;
  control: SinglesRoundCounts;
}

export interface WaveSixDiscoverProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveSixDiscoverGroupId, SinglesRoundCounts>;
  layouts: Record<WaveFourLayoutId, SinglesRoundCounts>;
  fresh_vs_archived: {
    fresh: SinglesRoundCounts;
    archived: SinglesRoundCounts;
  };
  fisher_p: {
    fresh_vs_random_great: number;
    fresh_vs_random_playable: number;
    top_vs_random_playable: number;
  };
  ranking: {
    auc_great_model: number;
    auc_playable_model: number;
    brier_great_model: number;
    auc_great_all: number;
    auc_playable_all: number;
    brier_great_all: number;
    exact_correct: number;
    exact_total: number;
  };
}

export interface WaveSixComboProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveSixComboGroupId, SinglesRoundCounts>;
  option_strata: Record<WaveSixStrataId, WaveSixOptionStratum>;
  fresh_vs_archived_model: {
    fresh: SinglesRoundCounts;
    archived: SinglesRoundCounts;
  };
  fresh_vs_archived_control: {
    fresh: number;
    archived: number;
  };
  fisher_p: {
    model_vs_control_playable: number;
    pairs_model_vs_control_playable: number;
  };
  ranking: {
    rubric_auc_great_model: number;
    rubric_auc_playable_model: number;
    model_auc_great_model: number;
    model_auc_playable_model: number;
    rubric_auc_great_all: number;
    rubric_auc_playable_all: number;
    model_auc_great_all: number;
    model_auc_playable_all: number;
    exact_correct: number;
    exact_total: number;
  };
}

export interface WaveSixProspective {
  cumulative_cards: number;
  discover: WaveSixDiscoverProspective;
  combinations: WaveSixComboProspective;
  topic_diagnostic: {
    low_interest: SinglesRoundCounts;
    mainstream: SinglesRoundCounts;
  };
}

export interface WaveSevenBDiscoverProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveSevenBDiscoverGroupId, SinglesRoundCounts>;
  fresh_vs_archived: {
    fresh: SinglesRoundCounts;
    archived: SinglesRoundCounts;
  };
  fisher_p: {
    fresh_vs_random_playable: number;
    fresh_vs_random_great: number;
  };
  ranking: {
    auc_great_model: number;
    auc_playable_model: number;
    brier_great_model: number;
    auc_great_all: number;
    auc_playable_all: number;
    brier_great_all: number;
    exact_correct: number;
    exact_total: number;
  };
}

export interface WaveSevenBComboProspective {
  overall: BaseCombinationRound;
  groups: Record<WaveSevenBComboGroupId, SinglesRoundCounts>;
  fresh_vs_archived_model: {
    fresh: SinglesRoundCounts;
    archived: SinglesRoundCounts;
  };
  fresh_vs_archived_control: {
    fresh: SinglesRoundCounts;
    archived: SinglesRoundCounts;
  };
  ranking: {
    rubric_auc_great_model: number;
    rubric_auc_playable_model: number;
    rubric_auc_great_all: number;
    rubric_auc_playable_all: number;
    brier_great_model: number;
    brier_great_all: number;
    exact_correct: number;
    exact_total: number;
  };
}

export interface WaveSevenBProspective {
  cumulative_cards: number;
  discover: WaveSevenBDiscoverProspective;
  combinations: WaveSevenBComboProspective;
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
  wave_three_prospective: WaveThreeProspective;
  wave_four_prospective: WaveFourProspective;
  wave_five_prospective: WaveFiveProspective;
  wave_six_prospective: WaveSixProspective;
  wave_seven_b_prospective: WaveSevenBProspective;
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
const FAMILY_COUNT_KEYS = ["total", "great", "playable"];

function isUnitFloat(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;
}

function isPositiveUnitFloat(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0 && value <= 1;
}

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

function isFamilyCount(row: unknown): row is WaveThreeFamilyCounts {
  if (!exactFields(row, FAMILY_COUNT_KEYS)) return false;
  if (!count(row.total) || row.total === 0) return false;
  if (!count(row.great, row.total)) return false;
  if (!count(row.playable, row.total)) return false;
  return row.great <= row.playable;
}

function sumGroupField(groups: SinglesRoundCounts[], field: keyof SinglesRoundCounts): number {
  return groups.reduce((acc, row) => acc + row[field], 0);
}

function sumBaseField(groups: BaseCombinationRound[], field: keyof BaseCombinationRound): number {
  return groups.reduce((acc, row) => acc + row[field], 0);
}

function isWaveThreeDiscover(row: unknown): row is WaveThreeDiscoverProspective {
  if (
    !exactFields(row, ["overall", "groups", "fisher_p", "ranking", "minutes_before_card_update"])
  ) {
    return false;
  }
  if (!isBaseRound(row.overall)) return false;
  if (row.overall.fix !== 0 || row.overall.drop !== 0) return false;
  if (!exactFields(row.groups, [...WAVE_THREE_DISCOVER_GROUP_ORDER])) return false;
  const groups = WAVE_THREE_DISCOVER_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isSinglesRound)) return false;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (
    !exactFields(row.fisher_p, [
      "top_vs_live_great",
      "top_vs_live_playable",
      "overlooked_vs_random_playable",
    ])
  ) {
    return false;
  }
  if (
    !isPositiveUnitFloat(row.fisher_p.top_vs_live_great) ||
    !isPositiveUnitFloat(row.fisher_p.top_vs_live_playable) ||
    !isPositiveUnitFloat(row.fisher_p.overlooked_vs_random_playable)
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "auc_great",
      "auc_playable",
      "auc_great_vs_keep",
      "brier_great",
      "exact_correct",
      "exact_total",
      "top_twenty",
      "great_outside_old_screen",
      "old_screen_size",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.auc_great) ||
    !isUnitFloat(row.ranking.auc_playable) ||
    !isUnitFloat(row.ranking.auc_great_vs_keep) ||
    !isUnitFloat(row.ranking.brier_great)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  if (!count(row.ranking.exact_correct, row.ranking.exact_total)) return false;
  if (!isSinglesRound(row.ranking.top_twenty) || row.ranking.top_twenty.total !== 20) return false;
  if (
    row.ranking.top_twenty.total > row.overall.total ||
    row.ranking.top_twenty.great > row.overall.great ||
    row.ranking.top_twenty.keep > row.overall.keep ||
    row.ranking.top_twenty.dull > row.overall.dull
  ) {
    return false;
  }
  if (!count(row.ranking.great_outside_old_screen, row.overall.great)) return false;
  if (!count(row.ranking.old_screen_size) || row.ranking.old_screen_size === 0) return false;
  if (!count(row.minutes_before_card_update)) return false;
  return true;
}

function isWaveThreeCombos(row: unknown): row is WaveThreeComboProspective {
  if (!exactFields(row, ["overall", "groups", "fisher_p", "ranking", "families"])) return false;
  if (!isBaseRound(row.overall)) return false;
  if (row.overall.fix !== 0 || row.overall.drop !== 0) return false;
  if (!exactFields(row.groups, [...WAVE_THREE_COMBO_GROUP_ORDER])) return false;
  const groups = WAVE_THREE_COMBO_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isSinglesRound)) return false;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (!exactFields(row.fisher_p, ["model_vs_control_great", "model_vs_control_playable"])) {
    return false;
  }
  if (
    !isPositiveUnitFloat(row.fisher_p.model_vs_control_great) ||
    !isPositiveUnitFloat(row.fisher_p.model_vs_control_playable)
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "auc_great_all",
      "auc_great_model",
      "auc_playable_all",
      "exact_correct",
      "exact_total",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.auc_great_all) ||
    !isUnitFloat(row.ranking.auc_great_model) ||
    !isUnitFloat(row.ranking.auc_playable_all)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  if (!count(row.ranking.exact_correct, row.ranking.exact_total)) return false;

  if (!exactFields(row.families, [...WAVE_THREE_FAMILY_ORDER])) return false;
  const familyRows = WAVE_THREE_FAMILY_ORDER.map((id) => (row.families as Record<string, unknown>)[id]);
  if (!familyRows.every(isFamilyCount)) return false;
  const typedFamilies = familyRows as WaveThreeFamilyCounts[];
  const verified = (row.groups as Record<WaveThreeComboGroupId, SinglesRoundCounts>).verified_model;
  if (
    typedFamilies.reduce((a, f) => a + f.total, 0) !== verified.total ||
    typedFamilies.reduce((a, f) => a + f.great, 0) !== verified.great ||
    typedFamilies.reduce((a, f) => a + f.playable, 0) !== verified.great + verified.keep
  ) {
    return false;
  }
  return true;
}

function isWaveThreeProspective(row: unknown): row is WaveThreeProspective {
  if (!exactFields(row, ["cumulative_cards", "discover", "combinations"])) return false;
  if (!count(row.cumulative_cards) || row.cumulative_cards === 0) return false;
  if (!isWaveThreeDiscover(row.discover)) return false;
  if (!isWaveThreeCombos(row.combinations)) return false;
  return row.cumulative_cards >= row.discover.overall.total + row.combinations.overall.total;
}

function isWaveFourDiscover(row: unknown): row is WaveFourDiscoverProspective {
  if (!exactFields(row, ["overall", "groups", "layouts", "fisher_p", "ranking"])) return false;
  if (!isBaseRound(row.overall)) return false;
  if (row.overall.fix !== 0 || row.overall.drop !== 0) return false;

  if (!exactFields(row.groups, [...WAVE_FOUR_DISCOVER_GROUP_ORDER])) return false;
  const groups = WAVE_FOUR_DISCOVER_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isSinglesRound)) return false;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (!exactFields(row.layouts, [...WAVE_FOUR_LAYOUT_ORDER])) return false;
  const layouts = WAVE_FOUR_LAYOUT_ORDER.map((id) => (row.layouts as Record<string, unknown>)[id]);
  if (!layouts.every(isSinglesRound)) return false;
  const typedLayouts = layouts as SinglesRoundCounts[];
  if (
    sumGroupField(typedLayouts, "total") !== row.overall.total ||
    sumGroupField(typedLayouts, "great") !== row.overall.great ||
    sumGroupField(typedLayouts, "keep") !== row.overall.keep ||
    sumGroupField(typedLayouts, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (
    !exactFields(row.fisher_p, [
      "top_vs_random_playable",
      "top_vs_random_great",
      "overlooked_vs_random_playable",
    ])
  ) {
    return false;
  }
  if (
    !isPositiveUnitFloat(row.fisher_p.top_vs_random_playable) ||
    !isPositiveUnitFloat(row.fisher_p.top_vs_random_great) ||
    !isPositiveUnitFloat(row.fisher_p.overlooked_vs_random_playable)
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "auc_great_model",
      "auc_playable_model",
      "auc_great_all",
      "auc_playable_all",
      "brier_great",
      "exact_correct",
      "exact_total",
      "top_twenty",
      "great_outside_old_screen",
      "old_screen_size",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.auc_great_model) ||
    !isUnitFloat(row.ranking.auc_playable_model) ||
    !isUnitFloat(row.ranking.auc_great_all) ||
    !isUnitFloat(row.ranking.auc_playable_all) ||
    !isUnitFloat(row.ranking.brier_great)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  if (!count(row.ranking.exact_correct, row.ranking.exact_total)) return false;
  if (!isSinglesRound(row.ranking.top_twenty) || row.ranking.top_twenty.total !== 20) return false;
  if (
    row.ranking.top_twenty.total > row.overall.total ||
    row.ranking.top_twenty.great > row.overall.great ||
    row.ranking.top_twenty.keep > row.overall.keep ||
    row.ranking.top_twenty.dull > row.overall.dull
  ) {
    return false;
  }
  if (!count(row.ranking.great_outside_old_screen, row.overall.great)) return false;
  if (!count(row.ranking.old_screen_size) || row.ranking.old_screen_size === 0) return false;
  return true;
}

function isWaveFourCombos(row: unknown): row is WaveFourComboProspective {
  if (
    !exactFields(row, [
      "overall",
      "groups",
      "great_from_low_standalone_parts",
      "fisher_p",
      "ranking",
      "families",
    ])
  ) {
    return false;
  }
  if (!isBaseRound(row.overall)) return false;

  if (!exactFields(row.groups, [...WAVE_FOUR_COMBO_GROUP_ORDER])) return false;
  const groups = WAVE_FOUR_COMBO_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isBaseRound)) return false;
  const typedGroups = groups as BaseCombinationRound[];
  if (
    sumBaseField(typedGroups, "total") !== row.overall.total ||
    sumBaseField(typedGroups, "great") !== row.overall.great ||
    sumBaseField(typedGroups, "keep") !== row.overall.keep ||
    sumBaseField(typedGroups, "fix") !== row.overall.fix ||
    sumBaseField(typedGroups, "dull") !== row.overall.dull ||
    sumBaseField(typedGroups, "drop") !== row.overall.drop
  ) {
    return false;
  }

  if (!count(row.great_from_low_standalone_parts, row.overall.great)) return false;

  if (
    !exactFields(row.fisher_p, [
      "model_vs_control_playable",
      "model_vs_control_great",
      "ordinary_vs_control_playable",
    ])
  ) {
    return false;
  }
  if (
    !isPositiveUnitFloat(row.fisher_p.model_vs_control_playable) ||
    !isPositiveUnitFloat(row.fisher_p.model_vs_control_great) ||
    !isPositiveUnitFloat(row.fisher_p.ordinary_vs_control_playable)
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "rubric_auc_great_model",
      "rubric_auc_playable_model",
      "rubric_auc_great_top30",
      "rubric_auc_great_all",
      "rubric_auc_playable_all",
      "linear_auc_great_model",
      "linear_auc_playable_model",
      "linear_auc_great_top30",
      "linear_auc_great_all",
      "linear_auc_playable_all",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.rubric_auc_great_model) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_model) ||
    !isUnitFloat(row.ranking.rubric_auc_great_top30) ||
    !isUnitFloat(row.ranking.rubric_auc_great_all) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_all) ||
    !isUnitFloat(row.ranking.linear_auc_great_model) ||
    !isUnitFloat(row.ranking.linear_auc_playable_model) ||
    !isUnitFloat(row.ranking.linear_auc_great_top30) ||
    !isUnitFloat(row.ranking.linear_auc_great_all) ||
    !isUnitFloat(row.ranking.linear_auc_playable_all)
  ) {
    return false;
  }

  if (!exactFields(row.families, [...WAVE_FOUR_FAMILY_ORDER])) return false;
  const familyRows = WAVE_FOUR_FAMILY_ORDER.map((id) => (row.families as Record<string, unknown>)[id]);
  if (!familyRows.every(isFamilyCount)) return false;
  const typedFamilies = familyRows as WaveThreeFamilyCounts[];
  const g = row.groups as Record<WaveFourComboGroupId, BaseCombinationRound>;
  const modelTotal = g.ordinary_parts.total + g.model_top.total;
  const modelGreat = g.ordinary_parts.great + g.model_top.great;
  const modelPlayable =
    g.ordinary_parts.great + g.ordinary_parts.keep + g.model_top.great + g.model_top.keep;
  if (
    typedFamilies.reduce((a, f) => a + f.total, 0) !== modelTotal ||
    typedFamilies.reduce((a, f) => a + f.great, 0) !== modelGreat ||
    typedFamilies.reduce((a, f) => a + f.playable, 0) !== modelPlayable
  ) {
    return false;
  }
  return true;
}

function isWaveFourProspective(row: unknown): row is WaveFourProspective {
  if (!exactFields(row, ["cumulative_cards", "discover", "combinations"])) return false;
  if (!count(row.cumulative_cards) || row.cumulative_cards === 0) return false;
  if (!isWaveFourDiscover(row.discover)) return false;
  if (!isWaveFourCombos(row.combinations)) return false;
  return row.cumulative_cards >= row.discover.overall.total + row.combinations.overall.total;
}

function isWaveFiveDiscover(row: unknown): row is WaveFiveDiscoverProspective {
  if (!exactFields(row, ["overall", "groups", "layouts", "ranking"])) return false;
  if (!isBaseRound(row.overall)) return false;

  if (!exactFields(row.groups, [...WAVE_FIVE_DISCOVER_GROUP_ORDER])) return false;
  const groups = WAVE_FIVE_DISCOVER_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isBaseRound)) return false;
  const typedGroups = groups as BaseCombinationRound[];
  if (
    sumBaseField(typedGroups, "total") !== row.overall.total ||
    sumBaseField(typedGroups, "great") !== row.overall.great ||
    sumBaseField(typedGroups, "keep") !== row.overall.keep ||
    sumBaseField(typedGroups, "fix") !== row.overall.fix ||
    sumBaseField(typedGroups, "dull") !== row.overall.dull ||
    sumBaseField(typedGroups, "drop") !== row.overall.drop
  ) {
    return false;
  }

  if (!exactFields(row.layouts, [...WAVE_FOUR_LAYOUT_ORDER])) return false;
  const layouts = WAVE_FOUR_LAYOUT_ORDER.map((id) => (row.layouts as Record<string, unknown>)[id]);
  if (!layouts.every(isBaseRound)) return false;
  const typedLayouts = layouts as BaseCombinationRound[];
  if (
    sumBaseField(typedLayouts, "total") !== row.overall.total ||
    sumBaseField(typedLayouts, "great") !== row.overall.great ||
    sumBaseField(typedLayouts, "keep") !== row.overall.keep ||
    sumBaseField(typedLayouts, "fix") !== row.overall.fix ||
    sumBaseField(typedLayouts, "dull") !== row.overall.dull ||
    sumBaseField(typedLayouts, "drop") !== row.overall.drop
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "auc_great_model",
      "auc_playable_model",
      "brier_great_model",
      "auc_great_all",
      "auc_playable_all",
      "brier_great_all",
      "exact_correct",
      "exact_total",
      "great_outside_old_screen",
      "old_screen_size",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.auc_great_model) ||
    !isUnitFloat(row.ranking.auc_playable_model) ||
    !isUnitFloat(row.ranking.brier_great_model) ||
    !isUnitFloat(row.ranking.auc_great_all) ||
    !isUnitFloat(row.ranking.auc_playable_all) ||
    !isUnitFloat(row.ranking.brier_great_all)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  if (!count(row.ranking.exact_correct, row.ranking.exact_total)) return false;
  if (!count(row.ranking.great_outside_old_screen, row.overall.great)) return false;
  if (!count(row.ranking.old_screen_size) || row.ranking.old_screen_size === 0) return false;
  return true;
}

function isWaveFiveCombos(row: unknown): row is WaveFiveComboProspective {
  if (!exactFields(row, ["overall", "groups", "fisher_p", "ranking", "families"])) return false;
  if (!isBaseRound(row.overall)) return false;
  if (row.overall.fix !== 0 || row.overall.drop !== 0) return false;

  if (!exactFields(row.groups, [...WAVE_FIVE_COMBO_GROUP_ORDER])) return false;
  const groups = WAVE_FIVE_COMBO_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isSinglesRound)) return false;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (!exactFields(row.fisher_p, ["ordinary_vs_control_playable"])) return false;
  if (!isPositiveUnitFloat(row.fisher_p.ordinary_vs_control_playable)) return false;

  if (
    !exactFields(row.ranking, [
      "rubric_auc_great_model",
      "rubric_auc_playable_model",
      "synergy_auc_great_model",
      "synergy_auc_playable_model",
      "synergy_brier_great_model",
      "combined_auc_great_model",
      "combined_auc_playable_model",
      "rubric_auc_great_all",
      "rubric_auc_playable_all",
      "synergy_auc_great_all",
      "synergy_auc_playable_all",
      "combined_auc_great_all",
      "combined_auc_playable_all",
      "exact_correct",
      "exact_total",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.rubric_auc_great_model) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_model) ||
    !isUnitFloat(row.ranking.synergy_auc_great_model) ||
    !isUnitFloat(row.ranking.synergy_auc_playable_model) ||
    !isUnitFloat(row.ranking.synergy_brier_great_model) ||
    !isUnitFloat(row.ranking.combined_auc_great_model) ||
    !isUnitFloat(row.ranking.combined_auc_playable_model) ||
    !isUnitFloat(row.ranking.rubric_auc_great_all) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_all) ||
    !isUnitFloat(row.ranking.synergy_auc_great_all) ||
    !isUnitFloat(row.ranking.synergy_auc_playable_all) ||
    !isUnitFloat(row.ranking.combined_auc_great_all) ||
    !isUnitFloat(row.ranking.combined_auc_playable_all)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  if (!count(row.ranking.exact_correct, row.ranking.exact_total)) return false;

  if (!exactFields(row.families, [...WAVE_FIVE_FAMILY_ORDER])) return false;
  const familyRows = WAVE_FIVE_FAMILY_ORDER.map((id) => (row.families as Record<string, unknown>)[id]);
  if (!familyRows.every(isFamilyCount)) return false;
  const typedFamilies = familyRows as WaveThreeFamilyCounts[];
  const ordinary = (row.groups as Record<WaveFiveComboGroupId, SinglesRoundCounts>).ordinary_parts;
  if (
    typedFamilies.reduce((a, f) => a + f.total, 0) !== ordinary.total ||
    typedFamilies.reduce((a, f) => a + f.great, 0) !== ordinary.great ||
    typedFamilies.reduce((a, f) => a + f.playable, 0) !== ordinary.great + ordinary.keep
  ) {
    return false;
  }
  return true;
}

function isWaveFiveProspective(row: unknown): row is WaveFiveProspective {
  if (!exactFields(row, ["cumulative_cards", "discover", "combinations"])) return false;
  if (!count(row.cumulative_cards) || row.cumulative_cards === 0) return false;
  if (!isWaveFiveDiscover(row.discover)) return false;
  if (!isWaveFiveCombos(row.combinations)) return false;
  return row.cumulative_cards >= row.discover.overall.total + row.combinations.overall.total;
}

function isWaveSixDiscover(row: unknown): row is WaveSixDiscoverProspective {
  if (
    !exactFields(row, [
      "overall",
      "groups",
      "layouts",
      "fresh_vs_archived",
      "fisher_p",
      "ranking",
    ])
  ) {
    return false;
  }
  if (!isBaseRound(row.overall)) return false;
  if (row.overall.fix !== 0 || row.overall.drop !== 0) return false;

  if (!exactFields(row.groups, [...WAVE_SIX_DISCOVER_GROUP_ORDER])) return false;
  const groups = WAVE_SIX_DISCOVER_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isSinglesRound)) return false;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (!exactFields(row.layouts, [...WAVE_FOUR_LAYOUT_ORDER])) return false;
  const layouts = WAVE_FOUR_LAYOUT_ORDER.map((id) => (row.layouts as Record<string, unknown>)[id]);
  if (!layouts.every(isSinglesRound)) return false;
  const typedLayouts = layouts as SinglesRoundCounts[];
  if (
    sumGroupField(typedLayouts, "total") !== row.overall.total ||
    sumGroupField(typedLayouts, "great") !== row.overall.great ||
    sumGroupField(typedLayouts, "keep") !== row.overall.keep ||
    sumGroupField(typedLayouts, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (!exactFields(row.fresh_vs_archived, ["fresh", "archived"])) return false;
  if (!isSinglesRound(row.fresh_vs_archived.fresh) || !isSinglesRound(row.fresh_vs_archived.archived)) {
    return false;
  }
  const dg = row.groups as Record<WaveSixDiscoverGroupId, SinglesRoundCounts>;
  const freshArm = dg.fresh_post_archive;
  const archivedArms = [dg.top_ranked, dg.overlooked, dg.random_control];
  if (
    row.fresh_vs_archived.fresh.total !== freshArm.total ||
    row.fresh_vs_archived.fresh.great !== freshArm.great ||
    row.fresh_vs_archived.fresh.keep !== freshArm.keep ||
    row.fresh_vs_archived.fresh.dull !== freshArm.dull ||
    row.fresh_vs_archived.archived.total !== sumGroupField(archivedArms, "total") ||
    row.fresh_vs_archived.archived.great !== sumGroupField(archivedArms, "great") ||
    row.fresh_vs_archived.archived.keep !== sumGroupField(archivedArms, "keep") ||
    row.fresh_vs_archived.archived.dull !== sumGroupField(archivedArms, "dull")
  ) {
    return false;
  }

  if (
    !exactFields(row.fisher_p, [
      "fresh_vs_random_great",
      "fresh_vs_random_playable",
      "top_vs_random_playable",
    ])
  ) {
    return false;
  }
  if (
    !isPositiveUnitFloat(row.fisher_p.fresh_vs_random_great) ||
    !isPositiveUnitFloat(row.fisher_p.fresh_vs_random_playable) ||
    !isPositiveUnitFloat(row.fisher_p.top_vs_random_playable)
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "auc_great_model",
      "auc_playable_model",
      "brier_great_model",
      "auc_great_all",
      "auc_playable_all",
      "brier_great_all",
      "exact_correct",
      "exact_total",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.auc_great_model) ||
    !isUnitFloat(row.ranking.auc_playable_model) ||
    !isUnitFloat(row.ranking.brier_great_model) ||
    !isUnitFloat(row.ranking.auc_great_all) ||
    !isUnitFloat(row.ranking.auc_playable_all) ||
    !isUnitFloat(row.ranking.brier_great_all)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  return count(row.ranking.exact_correct, row.ranking.exact_total);
}

function isWaveSixCombos(row: unknown): row is WaveSixComboProspective {
  if (
    !exactFields(row, [
      "overall",
      "groups",
      "option_strata",
      "fresh_vs_archived_model",
      "fresh_vs_archived_control",
      "fisher_p",
      "ranking",
    ])
  ) {
    return false;
  }
  if (!isBaseRound(row.overall)) return false;
  if (row.overall.fix !== 0 || row.overall.drop !== 0) return false;

  if (!exactFields(row.groups, [...WAVE_SIX_COMBO_GROUP_ORDER])) return false;
  const groups = WAVE_SIX_COMBO_GROUP_ORDER.map((id) => (row.groups as Record<string, unknown>)[id]);
  if (!groups.every(isSinglesRound)) return false;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  const g = row.groups as Record<WaveSixComboGroupId, SinglesRoundCounts>;

  if (!exactFields(row.option_strata, [...WAVE_SIX_STRATA_ORDER])) return false;
  const strataRows = WAVE_SIX_STRATA_ORDER.map((id) => (row.option_strata as Record<string, unknown>)[id]);
  for (const s of strataRows) {
    if (!exactFields(s, ["model", "control"])) return false;
    if (!isSinglesRound(s.model) || !isSinglesRound(s.control)) return false;
    // Exact 4:1 model-to-control match inside every stratum.
    if (s.model.total !== s.control.total * 4) return false;
  }
  const typedStrata = strataRows as WaveSixOptionStratum[];
  const strataModel = typedStrata.map((s) => s.model);
  const strataControl = typedStrata.map((s) => s.control);
  if (
    sumGroupField(strataModel, "total") !== g.model_candidates.total ||
    sumGroupField(strataModel, "great") !== g.model_candidates.great ||
    sumGroupField(strataModel, "keep") !== g.model_candidates.keep ||
    sumGroupField(strataModel, "dull") !== g.model_candidates.dull ||
    sumGroupField(strataControl, "total") !== g.matched_control.total ||
    sumGroupField(strataControl, "great") !== g.matched_control.great ||
    sumGroupField(strataControl, "keep") !== g.matched_control.keep ||
    sumGroupField(strataControl, "dull") !== g.matched_control.dull
  ) {
    return false;
  }

  if (!exactFields(row.fresh_vs_archived_model, ["fresh", "archived"])) return false;
  if (
    !isSinglesRound(row.fresh_vs_archived_model.fresh) ||
    !isSinglesRound(row.fresh_vs_archived_model.archived)
  ) {
    return false;
  }
  const fva = [row.fresh_vs_archived_model.fresh, row.fresh_vs_archived_model.archived];
  if (
    sumGroupField(fva, "total") !== g.model_candidates.total ||
    sumGroupField(fva, "great") !== g.model_candidates.great ||
    sumGroupField(fva, "keep") !== g.model_candidates.keep ||
    sumGroupField(fva, "dull") !== g.model_candidates.dull
  ) {
    return false;
  }
  // Bind the loader to the exact reported Wave 6 model freshness readback
  // (#14083#issuecomment-7927740810 + addendum #14083#issuecomment-7928311647)
  // so shifting a Dull between cohorts or swapping a fresh Keep for an archived Dull fails.
  const freshModel = row.fresh_vs_archived_model.fresh;
  const archivedModel = row.fresh_vs_archived_model.archived;
  if (
    freshModel.total !== 30 ||
    freshModel.great !== 4 ||
    freshModel.keep !== 11 ||
    freshModel.dull !== 15 ||
    archivedModel.total !== 10 ||
    archivedModel.great !== 0 ||
    archivedModel.keep !== 2 ||
    archivedModel.dull !== 8 ||
    freshModel.great !== g.model_candidates.great ||
    archivedModel.great !== 0
  ) {
    return false;
  }

  if (!exactFields(row.fresh_vs_archived_control, ["fresh", "archived"])) return false;
  if (
    row.fresh_vs_archived_control.fresh !== 0 ||
    row.fresh_vs_archived_control.archived !== g.matched_control.total
  ) {
    return false;
  }

  if (
    !exactFields(row.fisher_p, ["model_vs_control_playable", "pairs_model_vs_control_playable"])
  ) {
    return false;
  }
  if (
    !isPositiveUnitFloat(row.fisher_p.model_vs_control_playable) ||
    !isPositiveUnitFloat(row.fisher_p.pairs_model_vs_control_playable)
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "rubric_auc_great_model",
      "rubric_auc_playable_model",
      "model_auc_great_model",
      "model_auc_playable_model",
      "rubric_auc_great_all",
      "rubric_auc_playable_all",
      "model_auc_great_all",
      "model_auc_playable_all",
      "exact_correct",
      "exact_total",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.rubric_auc_great_model) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_model) ||
    !isUnitFloat(row.ranking.model_auc_great_model) ||
    !isUnitFloat(row.ranking.model_auc_playable_model) ||
    !isUnitFloat(row.ranking.rubric_auc_great_all) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_all) ||
    !isUnitFloat(row.ranking.model_auc_great_all) ||
    !isUnitFloat(row.ranking.model_auc_playable_all)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  return count(row.ranking.exact_correct, row.ranking.exact_total);
}

function isWaveSixProspective(row: unknown): row is WaveSixProspective {
  if (!exactFields(row, ["cumulative_cards", "discover", "combinations", "topic_diagnostic"])) {
    return false;
  }
  if (!count(row.cumulative_cards) || row.cumulative_cards === 0) return false;
  if (!isWaveSixDiscover(row.discover)) return false;
  if (!isWaveSixCombos(row.combinations)) return false;
  if (!exactFields(row.topic_diagnostic, ["low_interest", "mainstream"])) return false;
  if (
    !isSinglesRound(row.topic_diagnostic.low_interest) ||
    !isSinglesRound(row.topic_diagnostic.mainstream)
  ) {
    return false;
  }
  const topics = [row.topic_diagnostic.low_interest, row.topic_diagnostic.mainstream];
  if (
    sumGroupField(topics, "total") !== row.discover.overall.total + row.combinations.overall.total ||
    sumGroupField(topics, "great") !== row.discover.overall.great + row.combinations.overall.great ||
    sumGroupField(topics, "keep") !== row.discover.overall.keep + row.combinations.overall.keep ||
    sumGroupField(topics, "dull") !== row.discover.overall.dull + row.combinations.overall.dull
  ) {
    return false;
  }
  return row.cumulative_cards >= row.discover.overall.total + row.combinations.overall.total;
}

function sameSingles(a: SinglesRoundCounts, expected: SinglesRoundCounts): boolean {
  return (
    a.total === expected.total &&
    a.great === expected.great &&
    a.keep === expected.keep &&
    a.dull === expected.dull
  );
}

function isWaveSevenBDiscover(row: unknown): row is WaveSevenBDiscoverProspective {
  if (!exactFields(row, ["overall", "groups", "fresh_vs_archived", "fisher_p", "ranking"])) {
    return false;
  }
  if (!isBaseRound(row.overall) || row.overall.fix !== 0 || row.overall.drop !== 0) return false;

  if (!exactFields(row.groups, [...WAVE_SEVEN_B_DISCOVER_GROUP_ORDER])) return false;
  const groups = WAVE_SEVEN_B_DISCOVER_GROUP_ORDER.map(
    (id) => (row.groups as Record<string, unknown>)[id]
  );
  if (!groups.every(isSinglesRound)) return false;
  const g = row.groups as Record<WaveSevenBDiscoverGroupId, SinglesRoundCounts>;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (!exactFields(row.fresh_vs_archived, ["fresh", "archived"])) return false;
  if (!isSinglesRound(row.fresh_vs_archived.fresh) || !isSinglesRound(row.fresh_vs_archived.archived)) {
    return false;
  }
  const archivedArms = [g.older_mainstream, g.random_control];
  if (
    !sameSingles(row.fresh_vs_archived.fresh, g.fresh_binary) ||
    row.fresh_vs_archived.archived.total !== sumGroupField(archivedArms, "total") ||
    row.fresh_vs_archived.archived.great !== sumGroupField(archivedArms, "great") ||
    row.fresh_vs_archived.archived.keep !== sumGroupField(archivedArms, "keep") ||
    row.fresh_vs_archived.archived.dull !== sumGroupField(archivedArms, "dull")
  ) {
    return false;
  }
  // Bind to exact Wave 7B Discover readback (#14083#issuecomment-7932730929).
  if (
    !sameSingles(g.fresh_binary, { total: 38, great: 8, keep: 7, dull: 23 }) ||
    !sameSingles(g.older_mainstream, { total: 6, great: 0, keep: 1, dull: 5 }) ||
    !sameSingles(g.random_control, { total: 6, great: 0, keep: 0, dull: 6 })
  ) {
    return false;
  }

  if (!exactFields(row.fisher_p, ["fresh_vs_random_playable", "fresh_vs_random_great"])) {
    return false;
  }
  if (
    !isPositiveUnitFloat(row.fisher_p.fresh_vs_random_playable) ||
    !isPositiveUnitFloat(row.fisher_p.fresh_vs_random_great)
  ) {
    return false;
  }
  // Bind exact Fisher p-values to verified Wave 7B Discover readback (#14083#issuecomment-7932730929).
  if (
    row.fisher_p.fresh_vs_random_playable !== 0.067 ||
    row.fisher_p.fresh_vs_random_great !== 0.276
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "auc_great_model",
      "auc_playable_model",
      "brier_great_model",
      "auc_great_all",
      "auc_playable_all",
      "brier_great_all",
      "exact_correct",
      "exact_total",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.auc_great_model) ||
    !isUnitFloat(row.ranking.auc_playable_model) ||
    !isUnitFloat(row.ranking.brier_great_model) ||
    !isUnitFloat(row.ranking.auc_great_all) ||
    !isUnitFloat(row.ranking.auc_playable_all) ||
    !isUnitFloat(row.ranking.brier_great_all)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  if (!count(row.ranking.exact_correct, row.ranking.exact_total)) return false;
  // Bind ranking statistics and exact-match count to verified Wave 7B Discover readback (#14083#issuecomment-7932730929).
  return (
    row.ranking.auc_great_model === 0.705 &&
    row.ranking.auc_playable_model === 0.747 &&
    row.ranking.brier_great_model === 0.491 &&
    row.ranking.auc_great_all === 0.747 &&
    row.ranking.auc_playable_all === 0.791 &&
    row.ranking.brier_great_all === 0.437 &&
    row.ranking.exact_correct === 12
  );
}

function isWaveSevenBCombos(row: unknown): row is WaveSevenBComboProspective {
  if (
    !exactFields(row, [
      "overall",
      "groups",
      "fresh_vs_archived_model",
      "fresh_vs_archived_control",
      "ranking",
    ])
  ) {
    return false;
  }
  if (!isBaseRound(row.overall) || row.overall.fix !== 0 || row.overall.drop !== 0) return false;

  if (!exactFields(row.groups, [...WAVE_SEVEN_B_COMBO_GROUP_ORDER])) return false;
  const groups = WAVE_SEVEN_B_COMBO_GROUP_ORDER.map(
    (id) => (row.groups as Record<string, unknown>)[id]
  );
  if (!groups.every(isSinglesRound)) return false;
  const g = row.groups as Record<WaveSevenBComboGroupId, SinglesRoundCounts>;
  const typedGroups = groups as SinglesRoundCounts[];
  if (
    sumGroupField(typedGroups, "total") !== row.overall.total ||
    sumGroupField(typedGroups, "great") !== row.overall.great ||
    sumGroupField(typedGroups, "keep") !== row.overall.keep ||
    sumGroupField(typedGroups, "dull") !== row.overall.dull
  ) {
    return false;
  }

  if (!exactFields(row.fresh_vs_archived_model, ["fresh", "archived"])) return false;
  if (
    !isSinglesRound(row.fresh_vs_archived_model.fresh) ||
    !isSinglesRound(row.fresh_vs_archived_model.archived)
  ) {
    return false;
  }
  if (!exactFields(row.fresh_vs_archived_control, ["fresh", "archived"])) return false;
  if (
    !isSinglesRound(row.fresh_vs_archived_control.fresh) ||
    !isSinglesRound(row.fresh_vs_archived_control.archived)
  ) {
    return false;
  }

  const modelTotal = [g.model_pairs, g.model_trio];
  const fvaModel = [row.fresh_vs_archived_model.fresh, row.fresh_vs_archived_model.archived];
  if (
    sumGroupField(fvaModel, "total") !== sumGroupField(modelTotal, "total") ||
    sumGroupField(fvaModel, "great") !== sumGroupField(modelTotal, "great") ||
    sumGroupField(fvaModel, "keep") !== sumGroupField(modelTotal, "keep") ||
    sumGroupField(fvaModel, "dull") !== sumGroupField(modelTotal, "dull")
  ) {
    return false;
  }
  const fvaCtrl = [row.fresh_vs_archived_control.fresh, row.fresh_vs_archived_control.archived];
  if (
    sumGroupField(fvaCtrl, "total") !== g.matched_control.total ||
    sumGroupField(fvaCtrl, "great") !== g.matched_control.great ||
    sumGroupField(fvaCtrl, "keep") !== g.matched_control.keep ||
    sumGroupField(fvaCtrl, "dull") !== g.matched_control.dull
  ) {
    return false;
  }

  // Bind to exact Wave 7B Combos arms and freshness split (#14083#issuecomment-7932730929).
  if (
    !sameSingles(g.model_trio, { total: 1, great: 0, keep: 0, dull: 1 }) ||
    !sameSingles(row.fresh_vs_archived_model.fresh, { total: 23, great: 0, keep: 3, dull: 20 }) ||
    !sameSingles(row.fresh_vs_archived_model.archived, { total: 17, great: 1, keep: 2, dull: 14 }) ||
    !sameSingles(row.fresh_vs_archived_control.fresh, { total: 6, great: 1, keep: 0, dull: 5 }) ||
    !sameSingles(row.fresh_vs_archived_control.archived, { total: 4, great: 0, keep: 0, dull: 4 })
  ) {
    return false;
  }

  if (
    !exactFields(row.ranking, [
      "rubric_auc_great_model",
      "rubric_auc_playable_model",
      "rubric_auc_great_all",
      "rubric_auc_playable_all",
      "brier_great_model",
      "brier_great_all",
      "exact_correct",
      "exact_total",
    ])
  ) {
    return false;
  }
  if (
    !isUnitFloat(row.ranking.rubric_auc_great_model) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_model) ||
    !isUnitFloat(row.ranking.rubric_auc_great_all) ||
    !isUnitFloat(row.ranking.rubric_auc_playable_all) ||
    !isUnitFloat(row.ranking.brier_great_model) ||
    !isUnitFloat(row.ranking.brier_great_all)
  ) {
    return false;
  }
  if (row.ranking.exact_total !== row.overall.total) return false;
  if (!count(row.ranking.exact_correct, row.ranking.exact_total)) return false;
  // Bind ranking statistics (#14083#issuecomment-7932730929) and exact-match count (#14083#issuecomment-7933749571).
  return (
    row.ranking.rubric_auc_great_model === 0.936 &&
    row.ranking.rubric_auc_playable_model === 0.583 &&
    row.ranking.rubric_auc_great_all === 0.521 &&
    row.ranking.rubric_auc_playable_all === 0.59 &&
    row.ranking.brier_great_model === 0.55 &&
    row.ranking.brier_great_all === 0.46 &&
    row.ranking.exact_correct === 6
  );
}

function isWaveSevenBProspective(row: unknown): row is WaveSevenBProspective {
  if (!exactFields(row, ["cumulative_cards", "discover", "combinations"])) return false;
  if (!count(row.cumulative_cards) || row.cumulative_cards !== 750) return false;
  if (!isWaveSevenBDiscover(row.discover)) return false;
  if (!isWaveSevenBCombos(row.combinations)) return false;
  return row.cumulative_cards >= row.discover.overall.total + row.combinations.overall.total;
}

/** Validate and load the committed combinations study record. Returns null if corrupt or incomplete. */
export function loadCombinationsStudy(raw: unknown = COMBINATIONS_RAW): CombinationsStudy | null {
  if (
    !exactFields(raw, [
      "as_of",
      "rounds",
      "component_check",
      "singles_rounds",
      "wave_three_prospective",
      "wave_four_prospective",
      "wave_five_prospective",
      "wave_six_prospective",
      "wave_seven_b_prospective",
    ])
  ) {
    return null;
  }
  if (!calendarDay(raw.as_of)) return null;

  const {
    rounds,
    component_check,
    singles_rounds,
    wave_three_prospective,
    wave_four_prospective,
    wave_five_prospective,
    wave_six_prospective,
    wave_seven_b_prospective,
  } = raw;
  if (!exactFields(rounds, ["first_try", "round_one", "round_two"])) return null;
  if (!isBaseRound(rounds.first_try)) return null;
  if (!isUnreservedRound(rounds.round_one)) return null;
  if (!isUnreservedRound(rounds.round_two)) return null;

  if (!isComponentCheck(component_check)) return null;

  if (!exactFields(singles_rounds, ["round_one", "round_two"])) return null;
  if (!isSinglesRound(singles_rounds.round_one)) return null;
  if (!isSinglesRound(singles_rounds.round_two)) return null;

  if (!isWaveThreeProspective(wave_three_prospective)) return null;
  if (!isWaveFourProspective(wave_four_prospective)) return null;
  if (!isWaveFiveProspective(wave_five_prospective)) return null;
  if (!isWaveSixProspective(wave_six_prospective)) return null;
  if (!isWaveSevenBProspective(wave_seven_b_prospective)) return null;
  if (
    wave_four_prospective.cumulative_cards <
    wave_three_prospective.cumulative_cards +
      wave_four_prospective.discover.overall.total +
      wave_four_prospective.combinations.overall.total
  ) {
    return null;
  }
  if (
    wave_five_prospective.cumulative_cards <
    wave_four_prospective.cumulative_cards +
      wave_five_prospective.discover.overall.total +
      wave_five_prospective.combinations.overall.total
  ) {
    return null;
  }
  if (
    wave_six_prospective.cumulative_cards <
    wave_five_prospective.cumulative_cards +
      wave_six_prospective.discover.overall.total +
      wave_six_prospective.combinations.overall.total
  ) {
    return null;
  }
  if (
    wave_seven_b_prospective.cumulative_cards <
    wave_six_prospective.cumulative_cards +
      wave_seven_b_prospective.discover.overall.total +
      wave_seven_b_prospective.combinations.overall.total
  ) {
    return null;
  }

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
    wave_three_prospective: {
      cumulative_cards: wave_three_prospective.cumulative_cards,
      discover: {
        overall: { ...wave_three_prospective.discover.overall },
        groups: {
          top_ranked: { ...wave_three_prospective.discover.groups.top_ranked },
          overlooked: { ...wave_three_prospective.discover.groups.overlooked },
          live_top: { ...wave_three_prospective.discover.groups.live_top },
          random_control: { ...wave_three_prospective.discover.groups.random_control },
        },
        fisher_p: { ...wave_three_prospective.discover.fisher_p },
        ranking: {
          ...wave_three_prospective.discover.ranking,
          top_twenty: { ...wave_three_prospective.discover.ranking.top_twenty },
        },
        minutes_before_card_update: wave_three_prospective.discover.minutes_before_card_update,
      },
      combinations: {
        overall: { ...wave_three_prospective.combinations.overall },
        groups: {
          verified_model: { ...wave_three_prospective.combinations.groups.verified_model },
          matched_control: { ...wave_three_prospective.combinations.groups.matched_control },
        },
        fisher_p: { ...wave_three_prospective.combinations.fisher_p },
        ranking: { ...wave_three_prospective.combinations.ranking },
        families: {
          civic_collisions: { ...wave_three_prospective.combinations.families.civic_collisions },
          longshot_comparisons: { ...wave_three_prospective.combinations.families.longshot_comparisons },
          open_ended_scout: { ...wave_three_prospective.combinations.families.open_ended_scout },
          parallel_families: { ...wave_three_prospective.combinations.families.parallel_families },
          single_subject_crossroads: { ...wave_three_prospective.combinations.families.single_subject_crossroads },
        },
      },
    },
    wave_four_prospective: {
      cumulative_cards: wave_four_prospective.cumulative_cards,
      discover: {
        overall: { ...wave_four_prospective.discover.overall },
        groups: {
          top_ranked: { ...wave_four_prospective.discover.groups.top_ranked },
          overlooked: { ...wave_four_prospective.discover.groups.overlooked },
          live_top: { ...wave_four_prospective.discover.groups.live_top },
          random_control: { ...wave_four_prospective.discover.groups.random_control },
        },
        layouts: {
          two_choice: { ...wave_four_prospective.discover.layouts.two_choice },
          multi_row: { ...wave_four_prospective.discover.layouts.multi_row },
        },
        fisher_p: { ...wave_four_prospective.discover.fisher_p },
        ranking: {
          ...wave_four_prospective.discover.ranking,
          top_twenty: { ...wave_four_prospective.discover.ranking.top_twenty },
        },
      },
      combinations: {
        overall: { ...wave_four_prospective.combinations.overall },
        groups: {
          ordinary_parts: { ...wave_four_prospective.combinations.groups.ordinary_parts },
          model_top: { ...wave_four_prospective.combinations.groups.model_top },
          matched_control: { ...wave_four_prospective.combinations.groups.matched_control },
        },
        great_from_low_standalone_parts: wave_four_prospective.combinations.great_from_low_standalone_parts,
        fisher_p: { ...wave_four_prospective.combinations.fisher_p },
        ranking: { ...wave_four_prospective.combinations.ranking },
        families: {
          open_ended_scout: { ...wave_four_prospective.combinations.families.open_ended_scout },
          longshot_comparisons: { ...wave_four_prospective.combinations.families.longshot_comparisons },
          civic_collisions: { ...wave_four_prospective.combinations.families.civic_collisions },
        },
      },
    },
    wave_five_prospective: {
      cumulative_cards: wave_five_prospective.cumulative_cards,
      discover: {
        overall: { ...wave_five_prospective.discover.overall },
        groups: {
          overlooked: { ...wave_five_prospective.discover.groups.overlooked },
          top_ranked: { ...wave_five_prospective.discover.groups.top_ranked },
          live_top: { ...wave_five_prospective.discover.groups.live_top },
          random_control: { ...wave_five_prospective.discover.groups.random_control },
        },
        layouts: {
          two_choice: { ...wave_five_prospective.discover.layouts.two_choice },
          multi_row: { ...wave_five_prospective.discover.layouts.multi_row },
        },
        ranking: { ...wave_five_prospective.discover.ranking },
      },
      combinations: {
        overall: { ...wave_five_prospective.combinations.overall },
        groups: {
          ordinary_parts: { ...wave_five_prospective.combinations.groups.ordinary_parts },
          matched_control: { ...wave_five_prospective.combinations.groups.matched_control },
        },
        fisher_p: { ...wave_five_prospective.combinations.fisher_p },
        ranking: { ...wave_five_prospective.combinations.ranking },
        families: {
          open_ended_scout: { ...wave_five_prospective.combinations.families.open_ended_scout },
          longshot_comparisons: { ...wave_five_prospective.combinations.families.longshot_comparisons },
        },
      },
    },
    wave_six_prospective: {
      cumulative_cards: wave_six_prospective.cumulative_cards,
      discover: {
        overall: { ...wave_six_prospective.discover.overall },
        groups: {
          fresh_post_archive: { ...wave_six_prospective.discover.groups.fresh_post_archive },
          top_ranked: { ...wave_six_prospective.discover.groups.top_ranked },
          overlooked: { ...wave_six_prospective.discover.groups.overlooked },
          random_control: { ...wave_six_prospective.discover.groups.random_control },
        },
        layouts: {
          two_choice: { ...wave_six_prospective.discover.layouts.two_choice },
          multi_row: { ...wave_six_prospective.discover.layouts.multi_row },
        },
        fresh_vs_archived: {
          fresh: { ...wave_six_prospective.discover.fresh_vs_archived.fresh },
          archived: { ...wave_six_prospective.discover.fresh_vs_archived.archived },
        },
        fisher_p: { ...wave_six_prospective.discover.fisher_p },
        ranking: { ...wave_six_prospective.discover.ranking },
      },
      combinations: {
        overall: { ...wave_six_prospective.combinations.overall },
        groups: {
          model_candidates: { ...wave_six_prospective.combinations.groups.model_candidates },
          matched_control: { ...wave_six_prospective.combinations.groups.matched_control },
        },
        option_strata: {
          pairs: {
            model: { ...wave_six_prospective.combinations.option_strata.pairs.model },
            control: { ...wave_six_prospective.combinations.option_strata.pairs.control },
          },
          trios: {
            model: { ...wave_six_prospective.combinations.option_strata.trios.model },
            control: { ...wave_six_prospective.combinations.option_strata.trios.control },
          },
          four_way: {
            model: { ...wave_six_prospective.combinations.option_strata.four_way.model },
            control: { ...wave_six_prospective.combinations.option_strata.four_way.control },
          },
        },
        fresh_vs_archived_model: {
          fresh: { ...wave_six_prospective.combinations.fresh_vs_archived_model.fresh },
          archived: { ...wave_six_prospective.combinations.fresh_vs_archived_model.archived },
        },
        fresh_vs_archived_control: {
          ...wave_six_prospective.combinations.fresh_vs_archived_control,
        },
        fisher_p: { ...wave_six_prospective.combinations.fisher_p },
        ranking: { ...wave_six_prospective.combinations.ranking },
      },
      topic_diagnostic: {
        low_interest: { ...wave_six_prospective.topic_diagnostic.low_interest },
        mainstream: { ...wave_six_prospective.topic_diagnostic.mainstream },
      },
    },
    wave_seven_b_prospective: {
      cumulative_cards: wave_seven_b_prospective.cumulative_cards,
      discover: {
        overall: { ...wave_seven_b_prospective.discover.overall },
        groups: {
          fresh_binary: { ...wave_seven_b_prospective.discover.groups.fresh_binary },
          older_mainstream: { ...wave_seven_b_prospective.discover.groups.older_mainstream },
          random_control: { ...wave_seven_b_prospective.discover.groups.random_control },
        },
        fresh_vs_archived: {
          fresh: { ...wave_seven_b_prospective.discover.fresh_vs_archived.fresh },
          archived: { ...wave_seven_b_prospective.discover.fresh_vs_archived.archived },
        },
        fisher_p: { ...wave_seven_b_prospective.discover.fisher_p },
        ranking: { ...wave_seven_b_prospective.discover.ranking },
      },
      combinations: {
        overall: { ...wave_seven_b_prospective.combinations.overall },
        groups: {
          model_pairs: { ...wave_seven_b_prospective.combinations.groups.model_pairs },
          model_trio: { ...wave_seven_b_prospective.combinations.groups.model_trio },
          matched_control: { ...wave_seven_b_prospective.combinations.groups.matched_control },
        },
        fresh_vs_archived_model: {
          fresh: { ...wave_seven_b_prospective.combinations.fresh_vs_archived_model.fresh },
          archived: { ...wave_seven_b_prospective.combinations.fresh_vs_archived_model.archived },
        },
        fresh_vs_archived_control: {
          fresh: { ...wave_seven_b_prospective.combinations.fresh_vs_archived_control.fresh },
          archived: { ...wave_seven_b_prospective.combinations.fresh_vs_archived_control.archived },
        },
        ranking: { ...wave_seven_b_prospective.combinations.ranking },
      },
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

export function waveThreeStudyTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("wave-three-prospective-receipt"),
  };
}

export function waveFourStudyTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("wave-four-prospective-receipt"),
  };
}

export function waveFiveStudyTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("wave-five-prospective-receipt"),
  };
}

export function waveSixStudyTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("wave-six-prospective-receipt"),
  };
}

export function waveSixFreshnessTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("wave-six-freshness-receipt"),
  };
}

export function waveSevenBStudyTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("wave-seven-b-prospective-receipt"),
  };
}

export function waveSevenBExactTruth(study: CombinationsStudy): FigureTruth {
  return {
    kind: "last_run",
    asOf: study.as_of,
    source: sourceLink("wave-seven-b-exact-addendum"),
  };
}

export function greatOrKeepCount(round: { great: number; keep: number }): number {
  return round.great + round.keep;
}

export function otherCount(round: BaseCombinationRound): number {
  return round.fix + round.dull + round.drop;
}

export function formatPercent(numerator: number, denominator: number): string {
  if (denominator <= 0) return "0.0%";
  return `${((100 * numerator) / denominator).toFixed(1)}%`;
}

export function formatWholePercent(numerator: number, denominator: number): string {
  if (denominator <= 0) return "0%";
  return `${Math.round((100 * numerator) / denominator)}%`;
}

export function formatPValue(p: number): string {
  if (p < 0.0001) return p.toFixed(6).replace(/0+$/, "");
  if (p < 0.001) return p.toFixed(5).replace(/0+$/, "");
  if (p < 0.01) return p.toFixed(4);
  return p.toFixed(3);
}
