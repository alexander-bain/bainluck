/**
 * Pure, deterministic phase-aware ranking for Event Detail prop surfaces
 * (`CompactMarketMap`, `EventProps`, `PropsSection`).
 *
 * Strictly reorders already-priced/already-graded props without altering any
 * probabilities, grades, or settlement rules:
 *
 * - Pregame / scheduled: Headline Stat & Star Salience × Competitive Tension
 *   (headline scoring/impact stats, player market breadth, line prominence, and
 *   optional familiarity, damped sharply outside 15%..85% so 99% gimmies and
 *   bench micro-lines sink while star matchups lead).
 * - Live / in-play: Biggest Live Swing vs. Pregame Mark (`|current - pregame|`),
 *   falling back cleanly to pregame star-tension score when `pregame_mark` is
 *   absent.
 * - Final / finished: Settled props strictly lead unsettled props, ordered by
 *   Biggest Story / Upset (lowest pregame probability that HIT, or highest
 *   pregame probability >= 80% that MISSED, weighted by headline stat salience).
 */

export type EventPropPhase = "pregame" | "live" | "final";

export interface RankableEventProp {
  label: string;
  /** Optional probability on caller-specified scale (0..1 default, or 0..100). */
  probability?: number | null;
  /** Current/live probability (0..1 scale by default). */
  current?: number | null;
  /** Pregame mark probability (0..1 scale by default). */
  pregame_mark?: number | null;
  /** Settled grade for final phase ranking. */
  graded_result?: "hit" | "miss" | "push" | null;
  /** Explicit settled flag when no hit/miss verdict string is carried. */
  settled?: boolean | null;
  /** Optional prop_type metadata (e.g., "method", "round", "rounds", "distance"). */
  prop_type?: string | null;
  /** Optional explicit player/subject name for market-breadth derivation. */
  subject?: string | null;
  /** Optional precomputed count of distinct prop markets/lines for this player. */
  player_market_breadth?: number | null;
  /** Optional explicit star/familiarity boost in [0, 1]. */
  familiarity?: number | null;
}

export interface RankEventPropsOptions {
  phase: EventPropPhase;
  /** Probability scale of `probability`, `current`, and `pregame_mark`. Defaults to `"01"`. */
  scale?: "01" | "100";
}

// Headline stat tiers (generic across NFL, NBA, MLB, NHL, Soccer, MMA, Golf).
const HEADLINE_TIER_1_RE =
  /\b(points?|pts|anytime\s+(?:td|touchdown)|first\s+(?:td|touchdown)|touchdowns?|tds?|pass(?:ing)?\s+(?:yards?|yds|tds?|touchdowns?)|rush(?:ing)?\s+(?:yards?|yds|tds?|touchdowns?)|home\s+runs?|hrs?|goals?|method\s+of\s+victory|fight\s+winner|stage\s+winner|round\s+winner)\b/i;

const HEADLINE_TIER_2_RE =
  /\b(receiv(?:ing)?\s+(?:yards?|yds)|rec\s+(?:yards?|yds)|receptions?|three[- ]?pointers?|3[- ]?pointers?|3[- ]?pt|threes|made\s+threes|strikeouts?|ks?\b|total\s+bases|hits|assists?|asts?|saves|shots?\s+on\s+goal|sog|knockdowns?|double[- ]?double|triple[- ]?double)\b/i;

const HEADLINE_TIER_3_RE =
  /\b(rebounds?|rebs?|pra|pts\s*\+\s*rebs?|rbis?|runs\b|stolen\s+bases?|blocks?|steals?|sacks?|interceptions?|field\s+goals?|goes\s+the\s+distance|rounds?\b|top\s*5|top\s*10|make\s+cut|cuts?)\b/i;

const HEADLINE_TIER_4_RE =
  /\b(turnovers?|fouls?|personal\s+fouls?|free\s+throws?|tackles?|extra\s+points?|punts?|first\s+quarter|1q|first\s+half|1h|exact\s+margin|winning\s+margin|penalt(?:y|ies)|corners?|yellow\s+cards?|offsides?)\b/i;

// Non-scoring stats where a tiny threshold (0.5 / 1.5) indicates a low-impact bench/micro line.
// Intentionally excludes goals, home runs, and touchdowns where 0.5 IS the headline line.
const MICRO_THRESHOLD_STAT_RE =
  /\b(rebounds?|rebs?|assists?|asts?|steals?|blocks?|turnovers?|fouls?|hits|total\s+bases|receptions?|tackles?)\b/i;

const MICRO_THRESHOLD_VALUE_RE =
  /(?:over|under|o\/u|more\s+than|at\s+least|\b)(\d+(?:\.\d+)?)\s*\+?/gi;

const SUBJECT_SPLIT_RE =
  /\s*(?::|\s[-–—]\s|\s+(?:over|under|o\/u|anytime|to\s+score|to\s+record|to\s+hit|to\s+throw|to\s+rush|to\s+win|\d+(?:\.\d+)?\+?))/i;

const NUMERIC_PREFIX_RE = /^(?:over|under|yes|no|tie|draw|margin|total)\b/i;

const NEUTRAL_STAT_SALIENCE = 0.4;

/** Normalize a probability onto [0, 1], returning null when absent/non-finite. */
export function normalizeProbability01(
  value: number | null | undefined,
  scale: "01" | "100" = "01",
): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  const scaled = scale === "100" ? value / 100 : value;
  if (scaled < 0) return 0;
  if (scaled > 1) return 1;
  return scaled;
}

/** Map raw event status strings to ranking phase. */
export function eventPhaseFromStatus(status?: string | null): EventPropPhase {
  const s = (status ?? "").trim().toLowerCase();
  if (s === "completed" || s === "closed" || s === "settled" || s === "final" || s === "done") {
    return "final";
  }
  if (s === "live" || s === "in_progress" || s === "inprogress" || s === "delayed") {
    return "live";
  }
  return "pregame";
}

function minNumericThreshold(label: string): number | null {
  let minVal: number | null = null;
  MICRO_THRESHOLD_VALUE_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = MICRO_THRESHOLD_VALUE_RE.exec(label)) !== null) {
    const raw = Number(match[1]);
    if (Number.isFinite(raw) && raw > 0 && raw < 1000) {
      minVal = minVal == null ? raw : Math.min(minVal, raw);
    }
  }
  return minVal;
}

/**
 * Deterministic headline-stat salience in (0, 1].
 * Neutral unlabeled rows (`"Small mover"`, `"Over 28.5"`) return `0.40` so they
 * tie cleanly and let competitive tension / original order decide.
 */
export function headlineStatSalience(label: string, propType?: string | null): number {
  const text = `${propType ?? ""} ${label ?? ""}`.trim();
  if (!text) return NEUTRAL_STAT_SALIENCE;

  let base = NEUTRAL_STAT_SALIENCE;
  if (HEADLINE_TIER_1_RE.test(text)) {
    base = 1.0;
  } else if (HEADLINE_TIER_2_RE.test(text)) {
    base = 0.78;
  } else if (HEADLINE_TIER_3_RE.test(text)) {
    base = 0.55;
  } else if (HEADLINE_TIER_4_RE.test(text)) {
    base = 0.25;
  }

  // Micro-line dampener: bench "Over 1.5 rebounds" / "Over 0.5 assists" sinks behind headline lines.
  if (MICRO_THRESHOLD_STAT_RE.test(text) && !HEADLINE_TIER_1_RE.test(text)) {
    const threshold = minNumericThreshold(label);
    if (threshold != null && threshold <= 1.5) {
      base *= 0.55;
    }
  }
  return base;
}

/**
 * Competitive tension weight peaking at 50% (1.0), staying strong inside
 * [15%, 85%] (0.45..1.0), and sharply damping 99% gimmies / 1% dead shots.
 */
export function competitiveTensionWeight(prob01: number | null | undefined): number {
  if (prob01 == null || !Number.isFinite(prob01)) return 0.05;
  const p = Math.max(0, Math.min(1, prob01));
  if (p >= 0.15 && p <= 0.85) {
    return 0.45 + 0.55 * (1 - Math.abs(p - 0.5) / 0.35);
  }
  const distFromZero = p < 0.15 ? p : 1 - p;
  return Math.max(0.02, 0.45 * Math.pow(distFromZero / 0.15, 1.5));
}

/** Best-effort subject/player key extracted from a prop label for breadth scoring. */
export function extractPropSubject(label: string): string | null {
  const trimmed = (label ?? "").trim();
  if (!trimmed) return null;
  const head = trimmed.split(SUBJECT_SPLIT_RE)[0]?.trim() ?? "";
  if (!head || head.length < 3 || NUMERIC_PREFIX_RE.test(head)) return null;
  const normalized = head.toLowerCase().replace(/\s+/g, " ");
  // Require at least two tokens or a surname-like word so bare "Over"/"Points" aren't subjects.
  if (!normalized.includes(" ") && normalized.length < 5) return null;
  return normalized;
}

function lineProminenceFactor(label: string, salience: number): number {
  if (salience <= 0.3) return 0.9;
  const threshold = minNumericThreshold(label);
  if (threshold == null) return 1.0;
  // Modest boost for headline scoring/yardage thresholds (20+ pts, 200+ pass yds, 60+ rush/rec yds).
  if (/\b(?:pass(?:ing)?\s+(?:yards?|yds))\b/i.test(label) && threshold >= 200) return 1.15;
  if (/\b(?:rush(?:ing)?|receiv(?:ing)?|rec)\s+(?:yards?|yds)\b/i.test(label) && threshold >= 60) {
    return 1.12;
  }
  if (/\b(?:points?|pts)\b/i.test(label) && threshold >= 20) return 1.15;
  if (MICRO_THRESHOLD_STAT_RE.test(label) && !HEADLINE_TIER_1_RE.test(label) && threshold <= 1.5) {
    return 0.78;
  }
  return 1.0;
}

function pregameScore(
  prop: RankableEventProp,
  scale: "01" | "100",
  derivedBreadth: ReadonlyMap<string, number>,
): number {
  const prob01 =
    normalizeProbability01(prop.pregame_mark, scale) ??
    normalizeProbability01(prop.current, scale) ??
    normalizeProbability01(prop.probability, scale);
  const salience = headlineStatSalience(prop.label, prop.prop_type);
  const subject = prop.subject?.trim().toLowerCase() ?? extractPropSubject(prop.label);
  const breadth =
    typeof prop.player_market_breadth === "number" && Number.isFinite(prop.player_market_breadth)
      ? prop.player_market_breadth
      : subject
        ? (derivedBreadth.get(subject) ?? 1)
        : 1;
  const breadthBoost = 1 + Math.min(0.45, Math.max(0, (breadth - 1) * 0.15));
  const familiarity =
    typeof prop.familiarity === "number" && Number.isFinite(prop.familiarity)
      ? Math.max(0, Math.min(1, prop.familiarity))
      : 0;
  const familiarityBoost = 1 + familiarity * 0.4;
  const lineBoost = lineProminenceFactor(prop.label, salience);
  const tension = competitiveTensionWeight(prob01);
  return salience * breadthBoost * lineBoost * familiarityBoost * tension;
}

function liveSwing(prop: RankableEventProp, scale: "01" | "100"): number | null {
  const pre01 = normalizeProbability01(prop.pregame_mark, scale);
  const cur01 =
    normalizeProbability01(prop.current, scale) ??
    normalizeProbability01(prop.probability, scale);
  if (pre01 == null || cur01 == null) return null;
  return Math.abs(cur01 - pre01);
}

function isSettledProp(prop: RankableEventProp): boolean {
  return (
    prop.settled === true ||
    prop.graded_result === "hit" ||
    prop.graded_result === "miss" ||
    prop.graded_result === "push"
  );
}

function finalStoryScore(prop: RankableEventProp, scale: "01" | "100"): number {
  const pre01 = normalizeProbability01(prop.pregame_mark, scale);
  const salience = headlineStatSalience(prop.label, prop.prop_type);
  const salienceWeight = 0.7 + 0.3 * salience;

  if (prop.graded_result === "hit") {
    // Lowest pregame probability that HIT produces the biggest story (e.g. 14% hit -> 0.86).
    const upset = pre01 != null ? 1 - pre01 : 0.35;
    return upset * salienceWeight;
  }
  if (prop.graded_result === "miss") {
    // High-confidence favorites (>= 80%) that MISSED rival major long-shot hits.
    const upset =
      pre01 != null
        ? pre01 >= 0.8
          ? pre01 + 0.15
          : pre01 * 0.65
        : 0.25;
    return upset * salienceWeight;
  }
  if (prop.graded_result === "push") {
    return 0.05 * salienceWeight;
  }
  // Settled without hit/miss verdict (e.g. won chip on stage/round market): use salience.
  return 0.2 * salienceWeight;
}

function buildSubjectBreadthMap(items: ReadonlyArray<RankableEventProp>): Map<string, number> {
  const counts = new Map<string, number>();
  for (const item of items) {
    const subj = item.subject?.trim().toLowerCase() ?? extractPropSubject(item.label);
    if (!subj) continue;
    counts.set(subj, (counts.get(subj) ?? 0) + 1);
  }
  return counts;
}

/**
 * Rank an arbitrary list of prop items deterministically by event phase.
 * Never mutates the input array. Preserves original order on ties.
 */
export function rankEventProps<T>(
  items: ReadonlyArray<T>,
  toRankable: (item: T) => RankableEventProp,
  options: RankEventPropsOptions,
): T[] {
  if (items.length <= 1) return [...items];
  const scale = options.scale ?? "01";
  const mapped = items.map((item, index) => ({
    item,
    index,
    rankable: toRankable(item),
  }));
  const breadth = buildSubjectBreadthMap(mapped.map((m) => m.rankable));

  const enriched = mapped.map((m) => ({
    ...m,
    pre: pregameScore(m.rankable, scale, breadth),
    swing: options.phase === "live" ? liveSwing(m.rankable, scale) : null,
    settled: options.phase === "final" ? isSettledProp(m.rankable) : false,
    story: options.phase === "final" ? finalStoryScore(m.rankable, scale) : 0,
  }));

  enriched.sort((a, b) => {
    if (options.phase === "live") {
      // Movers with a known pregame baseline always lead; fall back to pregame star-tension.
      if (a.swing != null && b.swing == null) return -1;
      if (a.swing == null && b.swing != null) return 1;
      if (a.swing != null && b.swing != null && Math.abs(b.swing - a.swing) > 1e-9) {
        return b.swing - a.swing;
      }
      if (Math.abs(b.pre - a.pre) > 1e-9) return b.pre - a.pre;
      return a.index - b.index;
    }

    if (options.phase === "final") {
      // Settled props strictly lead unsettled props.
      if (a.settled !== b.settled) return a.settled ? -1 : 1;
      if (a.settled) {
        if (Math.abs(b.story - a.story) > 1e-9) return b.story - a.story;
      } else {
        if (Math.abs(b.pre - a.pre) > 1e-9) return b.pre - a.pre;
      }
      return a.index - b.index;
    }

    // Pregame: Headline Stat & Star Salience × Competitive Tension.
    if (Math.abs(b.pre - a.pre) > 1e-9) return b.pre - a.pre;
    return a.index - b.index;
  });

  return enriched.map((e) => e.item);
}

/**
 * Convenience wrapper for `CompactMarketMap` ladder rows (`probability` on 0..100 scale).
 */
export function rankCompactLadderRows<
  T extends {
    label: string;
    probability: number;
    outcome?: "cleared" | "missed";
    pregame_mark?: number | null;
  },
>(rows: ReadonlyArray<T>, status: "pre" | "live" | "done"): T[] {
  const phase: EventPropPhase =
    status === "live" ? "live" : status === "done" ? "final" : "pregame";
  return rankEventProps(
    rows,
    (row) => ({
      label: row.label,
      probability: row.probability,
      current: row.probability,
      pregame_mark: row.pregame_mark ?? null,
      settled: row.outcome != null,
      graded_result:
        row.outcome === "cleared"
          ? "hit"
          : row.outcome === "missed"
            ? "miss"
            : null,
    }),
    { phase, scale: "100" },
  );
}
