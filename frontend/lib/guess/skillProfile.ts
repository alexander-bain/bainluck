// Hierarchical player skill estimator for live card hit-chance and
// skill-weighted Daily / Showdown win odds (#16674).
//
// Pure TypeScript: zero React, zero network, zero database.
//
// CRITICAL ANTI-LEAK CONTRACT:
//   `estimatePreAnswerReadout`, `estimateSortProbability`,
//   `buildShrunkDailyPointsPool`, and `buildShrunkShowdownMissPool` accept ONLY
//   `kind` and `topic` for unplayed cards — never `answer`, `options[*].percent`,
//   or any direction/magnitude of the market probability. A player can therefore
//   never reverse-engineer an upcoming card's answer from this readout or from
//   the live win-odds meter.

export type SkillSort = "two" | "four" | "slider";

export interface SkillTapStats {
  picks: number;
  hits: number;
}

export interface SkillSliderStats {
  picks: number;
  within_10: number;
  misses: number[];
}

export interface SkillBucket {
  two: SkillTapStats;
  four: SkillTapStats;
  slider: SkillSliderStats;
}

export interface SkillTopicBucket extends SkillBucket {
  label: string;
}

export interface SkillSubtopicBucket extends SkillBucket {
  label: string;
  broad_key: string;
}

export interface GuessSkillProfile {
  schema_version: string;
  min_picks: number;
  total_picks: number;
  overall: SkillBucket;
  topics: Record<string, SkillTopicBucket>;
  subtopics: Record<string, SkillSubtopicBucket>;
}

/** Canonical five Probability Radar broad topic labels (mirrors probability_radar.py). */
export const BROAD_TOPIC_LABELS: Record<string, string> = {
  sports: "Sports",
  screen: "Movies, TV and music",
  tech: "Space and tech",
  world: "World and money",
  odd: "Odd stuff",
};

/** Mirrors `_TOPIC_KEYS` in `backend/app/utils/probability_radar.py` verbatim. */
export const RADAR_TOPIC_KEYS: Record<string, string> = {
  sports: "sports",
  stars: "screen",
  screen_and_music: "screen",
  entertainment: "screen",
  culture: "screen",
  music: "screen",
  film: "screen",
  tv: "screen",
  movies: "screen",
  space_and_tech: "tech",
  tech: "tech",
  technology: "tech",
  science: "tech",
  space: "tech",
  ai: "tech",
  world_and_money: "world",
  politics: "world",
  geopolitics: "world",
  economics: "world",
  economy: "world",
  business: "world",
  finance: "world",
  markets: "world",
  world: "world",
  weather: "world",
  crypto: "world",
  odd_stuff: "odd",
};

/** Mirrors `SUBTOPIC_KEYS` in `backend/app/utils/guess_skill_profile.py`. */
export const RADAR_SUBTOPIC_KEYS: Record<string, string> = {
  politics: "politics",
  geopolitics: "politics",
  economics: "economics",
  economy: "economics",
  business: "economics",
  finance: "economics",
  markets: "economics",
  crypto: "economics",
  weather: "weather",
  entertainment: "entertainment",
  film: "entertainment",
  tv: "entertainment",
  movies: "entertainment",
  music: "entertainment",
  screen_and_music: "entertainment",
  stars: "entertainment",
  culture: "culture",
  ai: "ai",
  space: "space",
  science: "space",
};

const SUBTOPIC_LABELS: Record<string, string> = {
  politics: "Politics",
  economics: "Economics",
  weather: "Weather",
  entertainment: "Entertainment",
  culture: "Culture",
  ai: "AI",
  space: "Space and science",
};

// Empirical-Bayes shrinkage pseudo-counts (smoothly pull small samples to crowd).
export const K_SORT = 12;
export const K_TOPIC = 10;
export const K_SUBTOPIC = 10;

// Crowd priors aligned with `winChance.ts` `SEED`.
export const PRIOR_TWO = 0.6; // 3/5
export const PRIOR_FOUR = 0.4; // 2/5
// SEED.slider = [0, 0, 0, 3, 8, 9, 10, 12, 13, 15, 17, 18, 20, 20]: 8 of 14 are >= 10 (within 10 pts of 20).
export const PRIOR_SLIDER_WITHIN_10 = 8 / 14;

const PRIOR_BY_SORT: Record<SkillSort, number> = {
  two: PRIOR_TWO,
  four: PRIOR_FOUR,
  slider: PRIOR_SLIDER_WITHIN_10,
};

const MIN_PERCENT = 5;
const MAX_PERCENT = 95;
const MIN_SUBTOPIC_LABEL_PICKS = 5;
const DAILY_POOL_SLOTS = 20;

function normalizeTopic(raw: string | null | undefined): string {
  return String(raw ?? "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

export function radarTopicKey(raw: string | null | undefined): string {
  return RADAR_TOPIC_KEYS[normalizeTopic(raw)] ?? "odd";
}

export function radarSubtopicKey(raw: string | null | undefined): string | null {
  const norm = normalizeTopic(raw);
  if (!norm) return null;
  return RADAR_SUBTOPIC_KEYS[norm] ?? null;
}

function isFiniteNonNegInt(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v >= 0;
}

function isValidTapStats(raw: unknown): raw is SkillTapStats {
  if (!raw || typeof raw !== "object") return false;
  const r = raw as Record<string, unknown>;
  return isFiniteNonNegInt(r.picks) && isFiniteNonNegInt(r.hits) && r.hits <= r.picks;
}

function isValidSliderStats(raw: unknown): raw is SkillSliderStats {
  if (!raw || typeof raw !== "object") return false;
  const r = raw as Record<string, unknown>;
  if (!isFiniteNonNegInt(r.picks) || !isFiniteNonNegInt(r.within_10) || r.within_10 > r.picks) {
    return false;
  }
  if (!Array.isArray(r.misses)) return false;
  return r.misses.every((m) => typeof m === "number" && Number.isFinite(m) && m >= 0 && m <= 100);
}

function isValidBucket(raw: unknown): raw is SkillBucket {
  if (!raw || typeof raw !== "object") return false;
  const r = raw as Record<string, unknown>;
  return isValidTapStats(r.two) && isValidTapStats(r.four) && isValidSliderStats(r.slider);
}

export function isValidGuessSkillProfile(raw: unknown): raw is GuessSkillProfile {
  if (!raw || typeof raw !== "object") return false;
  const r = raw as Record<string, unknown>;
  if (r.schema_version !== "guess-skill/v1") return false;
  if (!isFiniteNonNegInt(r.min_picks) || !isFiniteNonNegInt(r.total_picks)) return false;
  if (!isValidBucket(r.overall)) return false;
  if (!r.topics || typeof r.topics !== "object" || Array.isArray(r.topics)) return false;
  if (!r.subtopics || typeof r.subtopics !== "object" || Array.isArray(r.subtopics)) return false;
  for (const val of Object.values(r.topics as Record<string, unknown>)) {
    if (!val || typeof val !== "object" || typeof (val as Record<string, unknown>).label !== "string") {
      return false;
    }
    if (!isValidBucket(val)) return false;
  }
  for (const val of Object.values(r.subtopics as Record<string, unknown>)) {
    if (
      !val ||
      typeof val !== "object" ||
      typeof (val as Record<string, unknown>).label !== "string" ||
      typeof (val as Record<string, unknown>).broad_key !== "string"
    ) {
      return false;
    }
    if (!isValidBucket(val)) return false;
  }
  return true;
}

function sortCounts(bucket: SkillBucket | undefined, sort: SkillSort): { picks: number; hits: number } {
  if (!bucket) return { picks: 0, hits: 0 };
  if (sort === "slider") return { picks: bucket.slider.picks, hits: bucket.slider.within_10 };
  return bucket[sort];
}

export interface SortProbabilityEstimate {
  percent: number;
  rawProbability: number;
  topicLabel: string;
  effectivePicks: number;
}

/**
 * Hierarchical Empirical-Bayes estimate for a player's probability of hitting a
 * card of ``sort`` in ``rawTopic`` (shrinks subtopic -> broad topic -> overall -> crowd).
 */
export function estimateSortProbability(
  profile: GuessSkillProfile,
  sort: SkillSort,
  rawTopic: string,
): SortProbabilityEstimate {
  const broadKey = radarTopicKey(rawTopic);
  const subKey = radarSubtopicKey(rawTopic);
  const prior = PRIOR_BY_SORT[sort];

  const overall = sortCounts(profile.overall, sort);
  const broadBucket = profile.topics[broadKey];
  const broad = sortCounts(broadBucket, sort);
  const subBucket = subKey ? profile.subtopics[subKey] : undefined;
  const sub = sortCounts(subBucket, sort);

  const pOverall = (K_SORT * prior + overall.hits) / (K_SORT + overall.picks);
  const pBroad = (K_TOPIC * pOverall + broad.hits) / (K_TOPIC + broad.picks);
  const pFinal = sub.picks > 0 ? (K_SUBTOPIC * pBroad + sub.hits) / (K_SUBTOPIC + sub.picks) : pBroad;

  const percent = Math.max(MIN_PERCENT, Math.min(MAX_PERCENT, Math.round(pFinal * 100)));
  const useSubLabel = subKey !== null && subBucket !== undefined && sub.picks >= MIN_SUBTOPIC_LABEL_PICKS;
  const topicLabel = useSubLabel
    ? (subBucket?.label ?? SUBTOPIC_LABELS[subKey] ?? BROAD_TOPIC_LABELS[broadKey] ?? "Odd stuff")
    : (broadBucket?.label ?? BROAD_TOPIC_LABELS[broadKey] ?? "Odd stuff");

  return {
    percent,
    rawProbability: pFinal,
    topicLabel,
    effectivePicks: sub.picks > 0 ? sub.picks : broad.picks,
  };
}

export interface PreAnswerCardDescriptor {
  kind: string;
  topic: string;
}

export interface PreAnswerReadout {
  kind: "tap" | "slider";
  topicLabel: string;
  percent: number;
  line: string;
}

/**
 * Compute the subtle pre-answer personal readout for an unplayed card.
 * Accepts ONLY ``{ kind, topic }`` so answers / probabilities can never enter.
 */
export function estimatePreAnswerReadout(
  card: PreAnswerCardDescriptor,
  profile: GuessSkillProfile | null,
): PreAnswerReadout | null {
  if (!profile || profile.total_picks < profile.min_picks) return null;

  let sort: SkillSort | null = null;
  if (card.kind === "side" || card.kind === "versus") sort = "two";
  else if (card.kind === "four" || card.kind === "leader") sort = "four";
  else if (card.kind === "chance") sort = "slider";
  if (sort === null) return null;

  // Never claim personal history for a card sort with zero matching attempts.
  const overallCount = sortCounts(profile.overall, sort).picks;
  if (overallCount <= 0) return null;

  const est = estimateSortProbability(profile, sort, card.topic);
  const broadKey = radarTopicKey(card.topic);
  const broadLabel = profile.topics[broadKey]?.label ?? BROAD_TOPIC_LABELS[broadKey] ?? "Odd stuff";
  const hasTopicHistory = est.effectivePicks > 0;

  if (sort === "slider") {
    return {
      kind: "slider",
      topicLabel: hasTopicHistory ? est.topicLabel : "Overall",
      percent: est.percent,
      line: hasTopicHistory
        ? `Your historical accuracy in ${est.topicLabel}: ~${est.percent}% within 10 pts`
        : `Your overall accuracy (no ${broadLabel} picks yet): ~${est.percent}% within 10 pts`,
    };
  }
  return {
    kind: "tap",
    topicLabel: hasTopicHistory ? est.topicLabel : "Overall",
    percent: est.percent,
    line: hasTopicHistory
      ? `Your historical hit chance in ${est.topicLabel}: ~${est.percent}%`
      : `Your overall hit chance (no ${broadLabel} picks yet): ~${est.percent}%`,
  };
}

/** Repeat ``items`` up to ``times`` copies to implement integer Bayesian weights. */
function repeatSlice(items: readonly number[], maxLen: number, copies: number): number[] {
  const capped = items.slice(0, maxLen);
  const out: number[] = [];
  for (let c = 0; c < copies; c += 1) {
    for (let i = 0; i < capped.length; i += 1) out.push(capped[i]);
  }
  return out;
}

/**
 * Exact 4-level hierarchical Empirical-Bayes mixture weights across
 * `(table/seed, overall, broad topic, subtopic)`.
 * Guarantees `wTable + wOverall + wBroad + wSub === 1`, with `wTable === 1`
 * whenever the player has zero picks of that sort/topic.
 */
function mixtureWeights(nOverall: number, nBroad: number, nSub: number): {
  wTable: number;
  wOverall: number;
  wBroad: number;
  wSub: number;
} {
  const a1 = nOverall > 0 ? nOverall / (nOverall + K_SORT) : 0;
  const a2 = nBroad > 0 ? nBroad / (nBroad + K_TOPIC) : 0;
  const a3 = nSub > 0 ? nSub / (nSub + K_SUBTOPIC) : 0;
  const wSub = a3;
  const wBroad = (1 - a3) * a2;
  const wOverall = (1 - a3) * (1 - a2) * a1;
  const wTable = Math.max(0, 1 - wSub - wBroad - wOverall);
  return { wTable, wOverall, wBroad, wSub };
}

function clampUnit(u: number): number {
  if (!Number.isFinite(u) || u <= 0) return 0;
  if (u >= 1) return 1 - Number.EPSILON;
  return u;
}

function pickUniform(arr: readonly number[], v: number): number {
  return arr[Math.min(arr.length - 1, Math.floor(clampUnit(v) * arr.length))];
}

/**
 * Draw one remaining Daily card score from the continuous 4-way Empirical-Bayes
 * mixture over `(fallbackTable, overall, broad topic, subtopic)` using a single
 * uniform random value `u` in `[0, 1)`. Zero `.slice` truncation and zero
 * discretization noise: when the player has zero picks in `sort`, this returns
 * the exact same `fallbackTable[Math.floor(u * fallbackTable.length)]` draw as
 * the baseline simulator.
 */
export function drawShrunkDailyPoints(
  profile: GuessSkillProfile,
  sort: SkillSort,
  rawTopic: string,
  fallbackTable: readonly number[],
  u: number,
): number {
  const base = fallbackTable.length > 0 ? fallbackTable : [0];
  const r = clampUnit(u);
  const broadKey = radarTopicKey(rawTopic);
  const subKey = radarSubtopicKey(rawTopic);

  if (sort === "two" || sort === "four") {
    const hitPts = sort === "two" ? 10 : 15;
    const ov = sortCounts(profile.overall, sort);
    const br = sortCounts(profile.topics[broadKey], sort);
    const sb = subKey ? sortCounts(profile.subtopics[subKey], sort) : { picks: 0, hits: 0 };
    if (ov.picks <= 0 && br.picks <= 0 && sb.picks <= 0) {
      return pickUniform(base, r);
    }
    const { wTable, wOverall, wBroad, wSub } = mixtureWeights(ov.picks, br.picks, sb.picks);
    if (r < wTable) {
      return pickUniform(base, wTable > 0 ? r / wTable : 0);
    }
    if (r < wTable + wOverall && ov.picks > 0 && wOverall > 0) {
      return (r - wTable) / wOverall < ov.hits / ov.picks ? hitPts : 0;
    }
    if (r < wTable + wOverall + wBroad && br.picks > 0 && wBroad > 0) {
      return (r - wTable - wOverall) / wBroad < br.hits / br.picks ? hitPts : 0;
    }
    if (sb.picks > 0 && wSub > 0) {
      return (r - wTable - wOverall - wBroad) / wSub < sb.hits / sb.picks ? hitPts : 0;
    }
    return pickUniform(base, r);
  }

  // Slider: continuous draw over full fallbackTable + weighted historical slider scores.
  const ovScores = profile.overall.slider.misses.map((m) => Math.max(0, 20 - m));
  const brScores = (profile.topics[broadKey]?.slider.misses ?? []).map((m) => Math.max(0, 20 - m));
  const sbScores = subKey ? (profile.subtopics[subKey]?.slider.misses ?? []).map((m) => Math.max(0, 20 - m)) : [];
  if (ovScores.length === 0 && brScores.length === 0 && sbScores.length === 0) {
    return pickUniform(base, r);
  }
  const { wTable, wOverall, wBroad, wSub } = mixtureWeights(ovScores.length, brScores.length, sbScores.length);
  if (r < wTable) {
    return pickUniform(base, wTable > 0 ? r / wTable : 0);
  }
  if (r < wTable + wOverall && ovScores.length > 0 && wOverall > 0) {
    return pickUniform(ovScores, (r - wTable) / wOverall);
  }
  if (r < wTable + wOverall + wBroad && brScores.length > 0 && wBroad > 0) {
    return pickUniform(brScores, (r - wTable - wOverall) / wBroad);
  }
  if (sbScores.length > 0 && wSub > 0) {
    return pickUniform(sbScores, (r - wTable - wOverall - wBroad) / wSub);
  }
  return pickUniform(base, r);
}

/**
 * Draw one remaining Showdown miss from the continuous 4-way Empirical-Bayes
 * mixture over `(startingMisses, overall, broad topic, subtopic)` using `u`.
 */
export function drawShrunkShowdownMiss(
  profile: GuessSkillProfile,
  rawTopic: string,
  startingMisses: readonly number[],
  u: number,
): number {
  const base = startingMisses.length > 0 ? startingMisses : [12, 15, 20];
  const r = clampUnit(u);
  const broadKey = radarTopicKey(rawTopic);
  const subKey = radarSubtopicKey(rawTopic);
  const ovMisses = profile.overall.slider.misses;
  const brMisses = profile.topics[broadKey]?.slider.misses ?? [];
  const sbMisses = subKey ? (profile.subtopics[subKey]?.slider.misses ?? []) : [];
  if (ovMisses.length === 0 && brMisses.length === 0 && sbMisses.length === 0) {
    return pickUniform(base, r);
  }
  const { wTable, wOverall, wBroad, wSub } = mixtureWeights(ovMisses.length, brMisses.length, sbMisses.length);
  if (r < wTable) {
    return pickUniform(base, wTable > 0 ? r / wTable : 0);
  }
  if (r < wTable + wOverall && ovMisses.length > 0 && wOverall > 0) {
    return pickUniform(ovMisses, (r - wTable) / wOverall);
  }
  if (r < wTable + wOverall + wBroad && brMisses.length > 0 && wBroad > 0) {
    return pickUniform(brMisses, (r - wTable - wOverall) / wBroad);
  }
  if (sbMisses.length > 0 && wSub > 0) {
    return pickUniform(sbMisses, (r - wTable - wOverall - wBroad) / wSub);
  }
  return pickUniform(base, r);
}

/**
 * Build a deterministic integer points pool for Daily `winChances` on one
 * remaining card of `(sort, rawTopic)`. Blends `fallbackTable` (prior weight)
 * with the player's shrunk sort/topic accuracy (`two` -> 10/0, `four` -> 15/0,
 * `slider` -> `max(0, 20 - miss)`).
 */
export function buildShrunkDailyPointsPool(
  profile: GuessSkillProfile,
  sort: SkillSort,
  rawTopic: string,
  fallbackTable: readonly number[],
): number[] {
  const broadKey = radarTopicKey(rawTopic);
  const subKey = radarSubtopicKey(rawTopic);
  const overallPicks = sortCounts(profile.overall, sort).picks;
  const broadPicks = sortCounts(profile.topics[broadKey], sort).picks;
  const subPicks = subKey ? sortCounts(profile.subtopics[subKey], sort).picks : 0;

  // Preserve the exact live/seed distribution when the player has zero picks of this sort.
  if (overallPicks <= 0 && broadPicks <= 0 && subPicks <= 0) {
    return [...fallbackTable];
  }

  if (sort === "two" || sort === "four") {
    const est = estimateSortProbability(profile, sort, rawTopic);
    const hitPts = sort === "two" ? 10 : 15;
    const hitsCount = Math.max(0, Math.min(DAILY_POOL_SLOTS, Math.round(est.rawProbability * DAILY_POOL_SLOTS)));
    const pool: number[] = [];
    for (let i = 0; i < hitsCount; i += 1) pool.push(hitPts);
    for (let i = hitsCount; i < DAILY_POOL_SLOTS; i += 1) pool.push(0);
    // Preserve the full fallback distribution so top and bottom scores are never truncated.
    return pool.concat(fallbackTable);
  }

  // Slider: preserve the FULL fallback distribution (including both 20s!) and blend weighted scores.
  const overallScores = profile.overall.slider.misses.map((m) => Math.max(0, 20 - m));
  const broadScores = (profile.topics[broadKey]?.slider.misses ?? []).map((m) => Math.max(0, 20 - m));
  const subScores = subKey ? (profile.subtopics[subKey]?.slider.misses ?? []).map((m) => Math.max(0, 20 - m)) : [];

  const base = fallbackTable.length > 0 ? fallbackTable : [10, 12, 14];
  const pool = [
    ...base,
    ...repeatSlice(overallScores, 20, 1),
    ...repeatSlice(broadScores, 20, 2),
    ...repeatSlice(subScores, 20, 3),
  ];
  return pool.length > 0 ? pool : [...base];
}

/**
 * Build a deterministic miss pool for Showdown `placeChancesByCards` on one
 * remaining card of `rawTopic`, preserving the full `startingMisses` fallback
 * and blending overall / broad-topic / subtopic slider misses weighted 1 : 2 : 3.
 */
export function buildShrunkShowdownMissPool(
  profile: GuessSkillProfile,
  rawTopic: string,
  startingMisses: readonly number[],
): number[] {
  const broadKey = radarTopicKey(rawTopic);
  const subKey = radarSubtopicKey(rawTopic);
  const overallMisses = profile.overall.slider.misses;
  const broadMisses = profile.topics[broadKey]?.slider.misses ?? [];
  const subMisses = subKey ? (profile.subtopics[subKey]?.slider.misses ?? []) : [];
  if (overallMisses.length === 0 && broadMisses.length === 0 && subMisses.length === 0) {
    return [...startingMisses];
  }
  const base = startingMisses.length > 0 ? startingMisses : [12, 15, 20];
  const pool = [
    ...base,
    ...repeatSlice(overallMisses, 20, 1),
    ...repeatSlice(broadMisses, 20, 2),
    ...repeatSlice(subMisses, 20, 3),
  ];
  return pool.length > 0 ? pool : [...base];
}
