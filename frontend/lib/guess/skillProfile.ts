// How a signed-in player has done so far, for playing out the rest of a Daily or a
// Showdown on their real record (#16674): the live chance of winning on the board.
//
// Their own chance on one card is not worked out here. The server does that and words
// it, for the website and the iPhone app alike (`playChances.ts`).
//
// Pure TypeScript: zero React, zero network, zero database.
//
// CRITICAL ANTI-LEAK CONTRACT:
//   `drawShrunkDailyPoints` and `drawShrunkShowdownMiss` are told ONLY the sort and the
//   topic of a card still to come — never `answer`, `options[*].percent`, or any
//   direction/magnitude of the market probability. A player can therefore never
//   reverse-engineer an upcoming card's answer from the live win-odds meter.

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

// Empirical-Bayes shrinkage pseudo-counts (smoothly pull small samples to crowd).
const K_SORT = 12;
const K_TOPIC = 10;
const K_SUBTOPIC = 10;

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
