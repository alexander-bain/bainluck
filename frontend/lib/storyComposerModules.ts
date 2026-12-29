import { formatProbabilityPercent } from "@/lib/probabilityDisplay";

/**
 * Phase-aware hero module ranking and grounded commentary types/helpers
 * (#16814 Slice 2). Pure and standalone so Slice 2 stays strictly disjoint
 * from Slice 1 (#16826)'s files.
 */

export type StoryPhase =
  | "pre_event"
  | "in_play"
  | "intermission"
  | "delayed"
  | "settled";

export interface StoryModuleItem {
  kind: string;
  title: string;
  rank: number;
  score: number;
  item_count: number;
  reason: string;
  summary?: string;
}

export interface WithheldStoryModule {
  kind: string;
  title: string;
  reason: string;
}

export interface StoryRankedModulesPayload {
  schema_version: number;
  phase: StoryPhase | null;
  phase_label: string;
  modules: StoryModuleItem[];
  withheld_modules: WithheldStoryModule[];
}

export interface GroundedCommentaryLine {
  kind: string;
  text: string;
  metrics?: Record<string, string | number>;
}

export interface GroundedCommentaryPayload {
  schema_version: number;
  phase: StoryPhase | null;
  phase_label: string;
  status: "ready" | "withheld";
  withheld_reason: string | null;
  as_of: string | null;
  source_label: string | null;
  lines: GroundedCommentaryLine[];
}

export const PHASE_BADGE_LABELS: Record<StoryPhase, string> = {
  pre_event: "Pre-game",
  in_play: "Live",
  intermission: "Intermission",
  delayed: "Delayed",
  settled: "Final",
};

export const WITHHELD_COPY: Record<string, string> = {
  stale_quote: "Commentary withheld — latest verified quote is out of date.",
  pinned_quote: "Commentary withheld — live probability has not moved recently.",
  unverified_result: "Commentary withheld — final result is not yet verified.",
  live_price_updated: "Commentary withheld — live probability updated; refreshing summary.",
  missing_timestamp: "Commentary withheld — quote timestamp unavailable.",
  missing_probability: "Commentary withheld — no current probability reading.",
  missing_subject: "Commentary withheld — subject unavailable.",
  unknown_phase: "Commentary withheld — event phase is unrecognized.",
  filtered_causal_language:
    "Commentary withheld — no observation-only lines passed safety checks.",
};

const PHASE_PRIORITIES: Record<StoryPhase, Record<string, number>> = {
  pre_event: {
    pre_game_outlook: 95,
    series_picture: 90,
    prop_spotlight: 82,
    cross_event_ripple: 70,
    threshold_sweat: 55,
    live_swing: 0,
    final_recap: 0,
  },
  in_play: {
    live_swing: 96,
    cross_event_ripple: 92,
    threshold_sweat: 88,
    series_picture: 78,
    prop_spotlight: 68,
    pre_game_outlook: 30,
    final_recap: 0,
  },
  intermission: {
    cross_event_ripple: 95,
    series_picture: 90,
    threshold_sweat: 86,
    live_swing: 82,
    prop_spotlight: 74,
    pre_game_outlook: 40,
    final_recap: 0,
  },
  delayed: {
    threshold_sweat: 90,
    cross_event_ripple: 84,
    series_picture: 80,
    live_swing: 65,
    prop_spotlight: 52,
    pre_game_outlook: 35,
    final_recap: 0,
  },
  settled: {
    final_recap: 100,
    series_picture: 86,
    cross_event_ripple: 78,
    pre_game_outlook: 0,
    live_swing: 0,
    threshold_sweat: 0,
    prop_spotlight: 0,
  },
};

export interface StoryModuleInput {
  kind: string;
  title: string;
  item_count: number;
  signal_boost?: number;
  is_fresh?: boolean;
  grounded?: boolean;
  reason?: string;
  summary?: string;
}

/** Deterministic client mirror of `backend/app/utils/story_commentary.py`. */
export function rankHeroModules(
  phase: StoryPhase | string | null | undefined,
  modules: readonly StoryModuleInput[],
  maxModules = 6,
): StoryRankedModulesPayload {
  const priorities =
    typeof phase === "string" && phase in PHASE_PRIORITIES
      ? PHASE_PRIORITIES[phase as StoryPhase]
      : null;
  if (!priorities) {
    const withheld = modules
      .map((m) => ({
        kind: m.kind.trim().toLowerCase(),
        title: m.title.trim(),
        reason: "unknown_phase",
      }))
      .sort((a, b) =>
        a.kind !== b.kind
          ? a.kind.localeCompare(b.kind)
          : a.title.localeCompare(b.title),
      );
    return {
      schema_version: 1,
      phase: null,
      phase_label: "Unknown",
      modules: [],
      withheld_modules: withheld,
    };
  }
  const canonicalPhase = phase as StoryPhase;
  const eligible: Array<Omit<StoryModuleItem, "rank">> = [];
  const withheld: WithheldStoryModule[] = [];

  for (const mod of modules) {
    const kind = mod.kind.trim().toLowerCase();
    const title = mod.title.trim();
    const base = priorities[kind] ?? 0;
    if (base <= 0) {
      withheld.push({ kind, title, reason: "ineligible_for_phase" });
      continue;
    }
    if (mod.is_fresh === false) {
      withheld.push({ kind, title, reason: "stale" });
      continue;
    }
    if (mod.grounded === false) {
      withheld.push({ kind, title, reason: "ungrounded" });
      continue;
    }
    if (!Number.isFinite(mod.item_count) || mod.item_count <= 0) {
      withheld.push({ kind, title, reason: "empty" });
      continue;
    }
    const rawBoost =
      typeof mod.signal_boost === "number" && Number.isFinite(mod.signal_boost)
        ? mod.signal_boost
        : 0;
    const boost = Math.max(-20, Math.min(20, rawBoost));
    eligible.push({
      kind,
      title,
      score: Math.round((base + boost) * 100) / 100,
      item_count: Math.floor(mod.item_count),
      reason: mod.reason ?? `phase_${canonicalPhase}`,
      summary: mod.summary,
    });
  }

  eligible.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    if (a.kind !== b.kind) return a.kind.localeCompare(b.kind);
    return a.title.localeCompare(b.title);
  });

  const cap = Math.max(0, Math.floor(maxModules));
  const ranked: StoryModuleItem[] = eligible.slice(0, cap).map((m, idx) => ({
    ...m,
    rank: idx + 1,
  }));
  for (const dropped of eligible.slice(cap)) {
    withheld.push({
      kind: dropped.kind,
      title: dropped.title,
      reason: "over_display_cap",
    });
  }

  withheld.sort((a, b) => {
    if (a.reason !== b.reason) return a.reason.localeCompare(b.reason);
    if (a.kind !== b.kind) return a.kind.localeCompare(b.kind);
    return a.title.localeCompare(b.title);
  });

  return {
    schema_version: 1,
    phase: canonicalPhase,
    phase_label: PHASE_BADGE_LABELS[canonicalPhase],
    modules: ranked,
    withheld_modules: withheld,
  };
}

const ACTIVE_STORY_PHASES = new Set<StoryPhase>(["in_play", "intermission", "delayed"]);
const CLOSE_FINISH_MIN = 0.35;
const CLOSE_FINISH_MAX = 0.65;
const MIN_MEANINGFUL_DELTA_PTS = 0.5;
const GENERIC_SOURCE_LABELS: Record<string, string> = {
  blend: "Combined probability",
  opening: "Opening line",
  settled: "Final result",
};

function formatSignedPts(deltaPts: number): string {
  const rounded = Math.round(deltaPts * 10) / 10;
  return `${rounded >= 0 ? "+" : ""}${rounded.toFixed(1)} pts`;
}

function isValidUnitProb(val: unknown): val is number {
  return typeof val === "number" && Number.isFinite(val) && val >= 0 && val <= 1;
}

const RECOVERABLE_WITHHELD_REASONS = new Set<string>([
  "stale_quote",
  "missing_timestamp",
  "missing_probability",
  "live_price_updated",
]);

const DEFAULT_COMMENTARY_MAX_AGE_HOURS = 2.0;

function isValidIsoTimestamp(value: string | null | undefined): boolean {
  return typeof value === "string" && value.trim().length > 0 && Number.isFinite(Date.parse(value));
}

function isAgedOrFutureTimestamp(iso: string, nowMs: number): boolean {
  const ageHours = (nowMs - Date.parse(iso)) / 3600000;
  return ageHours > DEFAULT_COMMENTARY_MAX_AGE_HOURS || ageHours < -0.25;
}

export function shouldSyncStoryOnLiveFrame(
  prev: Record<string, unknown>,
  nextProb: number,
  updatedAt: string,
): boolean {
  const prevProb = prev.hero_probability;
  const priceChanged =
    typeof prevProb !== "number" ||
    !Number.isFinite(prevProb) ||
    Math.abs(nextProb - prevProb) > 1e-9;
  if (priceChanged) return true;
  // Recompute whenever the observation timestamp changes (e.g., removing a newer
  // source drops the displayed clock to a 3h-old reading while probability stays flat).
  const prevObs =
    typeof prev.hero_probability_observed_at === "string"
      ? prev.hero_probability_observed_at.trim()
      : "";
  const nextObs = typeof updatedAt === "string" ? updatedAt.trim() : "";
  if (prevObs !== nextObs) return true;
  const prevComm = prev.story_commentary as GroundedCommentaryPayload | null | undefined;
  if (
    prevComm &&
    prevComm.status === "withheld" &&
    prevComm.withheld_reason !== null &&
    RECOVERABLE_WITHHELD_REASONS.has(prevComm.withheld_reason) &&
    isValidIsoTimestamp(updatedAt)
  ) {
    return true;
  }
  return false;
}

/**
 * Keep `story_commentary` and `story_ranked_modules` synchronized when a live
 * probability frame replaces `hero_probability` or changes the observation clock
 * (#16814 Slice 3).
 *
 * Recomputes headline/opening lines, freshness warnings, and module eligibility
 * (including newly eligible `threshold_sweat` and `live_swing`) so an updated open
 * event matches a fresh open of the same event, while preserving pin and
 * verification rules.
 */
export function syncStoryWithLivePrice(
  prev: Record<string, unknown>,
  nextProb: number,
  updatedAt: string,
  nowMs: number = Date.now(),
): {
  story_commentary?: GroundedCommentaryPayload | null;
  story_ranked_modules?: StoryRankedModulesPayload | null;
} {
  const prevComm = prev.story_commentary as GroundedCommentaryPayload | null | undefined;
  const prevRanked = prev.story_ranked_modules as StoryRankedModulesPayload | null | undefined;
  const out: {
    story_commentary?: GroundedCommentaryPayload | null;
    story_ranked_modules?: StoryRankedModulesPayload | null;
  } = {};
  if (!prevComm && !prevRanked) return out;

  const opening = prev.opening_odds as { home_probability?: unknown } | null | undefined;
  const baseP = isValidUnitProb(opening?.home_probability) ? opening.home_probability : null;
  const subject = typeof prev.home_team === "string" ? prev.home_team.trim() : "";
  const opponent = typeof prev.away_team === "string" ? prev.away_team.trim() : "";
  const pinnedBlock = prev.live_probability_pinned as { pinned?: unknown } | null | undefined;
  const isPinned = typeof pinnedBlock === "object" && pinnedBlock !== null && Boolean(pinnedBlock.pinned);
  const hasValidTs = isValidIsoTimestamp(updatedAt);
  const isStaleTs = hasValidTs && isAgedOrFutureTimestamp(updatedAt, nowMs);
  const prevAsOfMs = prevComm && isValidIsoTimestamp(prevComm.as_of) ? Date.parse(prevComm.as_of!) : NaN;
  const nextAsOfMs = hasValidTs ? Date.parse(updatedAt) : NaN;
  const isNewerTs = hasValidTs && (!Number.isFinite(prevAsOfMs) || nextAsOfMs > prevAsOfMs);

  const effectivePhase: StoryPhase | null = prevComm?.phase ?? prevRanked?.phase ?? null;
  const heroSrc =
    typeof prev.hero_probability_source === "string"
      ? prev.hero_probability_source.trim().toLowerCase()
      : "";
  const resolvedSourceLabel =
    heroSrc in GENERIC_SOURCE_LABELS
      ? GENERIC_SOURCE_LABELS[heroSrc]
      : "hero_probability_source" in prev
        ? null
        : (prevComm?.source_label ?? null);

  if (prevComm) {
    const canRecover =
      prevComm.status === "withheld" &&
      prevComm.withheld_reason !== null &&
      RECOVERABLE_WITHHELD_REASONS.has(prevComm.withheld_reason) &&
      !isPinned &&
      hasValidTs &&
      !isStaleTs &&
      (prevComm.withheld_reason !== "stale_quote" || isNewerTs);

    if (prevComm.status === "withheld" && !canRecover) {
      out.story_commentary =
        isStaleTs && prevComm.withheld_reason === "stale_quote"
          ? { ...prevComm, as_of: updatedAt, source_label: resolvedSourceLabel }
          : { ...prevComm, source_label: resolvedSourceLabel };
    } else if (isPinned && effectivePhase && ACTIVE_STORY_PHASES.has(effectivePhase)) {
      out.story_commentary = {
        ...prevComm,
        status: "withheld",
        withheld_reason: "pinned_quote",
        as_of: hasValidTs ? updatedAt : prevComm.as_of,
        source_label: resolvedSourceLabel,
        lines: [],
      };
    } else if (!hasValidTs) {
      out.story_commentary = {
        ...prevComm,
        status: "withheld",
        withheld_reason: "missing_timestamp",
        as_of: null,
        source_label: resolvedSourceLabel,
        lines: [],
      };
    } else if (isStaleTs && effectivePhase && effectivePhase !== "settled") {
      out.story_commentary = {
        ...prevComm,
        status: "withheld",
        withheld_reason: "stale_quote",
        as_of: updatedAt,
        source_label: resolvedSourceLabel,
        lines: [],
      };
    } else if (!effectivePhase || effectivePhase === "settled" || !subject || !isValidUnitProb(nextProb)) {
      out.story_commentary = {
        ...prevComm,
        status: "withheld",
        withheld_reason: "live_price_updated",
        as_of: updatedAt,
        source_label: resolvedSourceLabel,
        lines: [],
      };
    } else {
      const curStr = formatProbabilityPercent(nextProb);
      const nextLines: GroundedCommentaryLine[] = [];
      if (effectivePhase === "pre_event") {
        const matchup = opponent ? `${subject} vs. ${opponent}` : subject;
        nextLines.push({
          kind: "headline_prob",
          text: `Pre-game: ${matchup} stands at ${curStr} for ${subject}.`,
          metrics: { current_prob: Math.round(nextProb * 10000) / 10000, current_pct: curStr },
        });
      } else if (effectivePhase === "in_play") {
        nextLines.push({
          kind: "headline_prob",
          text: `Live: ${subject} stands at ${curStr}.`,
          metrics: { current_prob: Math.round(nextProb * 10000) / 10000, current_pct: curStr },
        });
      } else if (effectivePhase === "intermission") {
        nextLines.push({
          kind: "headline_prob",
          text: `Intermission: ${subject} holds at ${curStr}.`,
          metrics: { current_prob: Math.round(nextProb * 10000) / 10000, current_pct: curStr },
        });
      } else {
        nextLines.push({
          kind: "headline_prob",
          text: `Delayed: last verified reading puts ${subject} at ${curStr}.`,
          metrics: { current_prob: Math.round(nextProb * 10000) / 10000, current_pct: curStr },
        });
      }

      if (baseP !== null) {
        const baseStr = formatProbabilityPercent(baseP);
        const deltaPts = (nextProb - baseP) * 100;
        if (Math.abs(deltaPts) >= MIN_MEANINGFUL_DELTA_PTS || baseStr !== curStr) {
          const signed = formatSignedPts(deltaPts);
          nextLines.push({
            kind: "baseline_delta",
            text: `Compared with opening (${baseStr}), ${subject} moved ${signed}.`,
            metrics: { baseline_pct: baseStr, delta_pts: Math.round(deltaPts * 10) / 10 },
          });
        } else {
          nextLines.push({
            kind: "baseline_delta",
            text: `Unchanged from opening (${baseStr}).`,
            metrics: { baseline_pct: baseStr, delta_pts: 0 },
          });
        }
      }

      out.story_commentary = {
        ...prevComm,
        phase: effectivePhase,
        phase_label: PHASE_BADGE_LABELS[effectivePhase],
        status: "ready",
        withheld_reason: null,
        as_of: updatedAt,
        source_label: resolvedSourceLabel,
        lines: nextLines,
      };
    }
  }

  if (prevRanked) {
    const phase = prevRanked.phase;
    const isActivePhase = phase !== null && ACTIVE_STORY_PHASES.has(phase);
    if (!phase || (!isActivePhase && phase !== "pre_event")) {
      out.story_ranked_modules = prevRanked;
    } else {
      const hadFreshCommentary = out.story_commentary
        ? out.story_commentary.status === "ready"
        : prevComm?.status === "ready";
      const nextInputs: StoryModuleInput[] = [];
      const extraWithheld: WithheldStoryModule[] = [];

      // Keep any non-price modules that were previously active (never resurrect stale/empty ones).
      for (const m of prevRanked.modules) {
        if (m.kind === "pre_game_outlook" || m.kind === "live_swing" || m.kind === "threshold_sweat" || m.kind === "final_recap") {
          continue;
        }
        nextInputs.push({
          kind: m.kind,
          title: m.title,
          item_count: m.item_count,
          summary: m.summary,
          reason: m.reason,
          is_fresh: true,
          grounded: true,
        });
      }

      // Always re-evaluate price-derived modules from `(phase, nextProb, baseP)` so
      // pre_event and active phases match a fresh open of the same event.
      if (isValidUnitProb(nextProb) || baseP !== null) {
        nextInputs.push({
          kind: "pre_game_outlook",
          title: "Matchup Preview",
          item_count: 1,
          is_fresh: hadFreshCommentary,
          grounded: true,
          reason: "opening_and_pregame_line",
        });
      }

      if (isActivePhase) {
        const hadLiveSwing =
          prevRanked.modules.some((m) => m.kind === "live_swing") ||
          prevRanked.withheld_modules.some((w) => w.kind === "live_swing");
        if (baseP !== null && isValidUnitProb(nextProb)) {
          const deltaPts = Math.abs((nextProb - baseP) * 100);
          if (deltaPts >= MIN_MEANINGFUL_DELTA_PTS) {
            nextInputs.push({
              kind: "live_swing",
              title: "Biggest Swing",
              item_count: 1,
              signal_boost: Math.min(20, deltaPts / 2),
              is_fresh: hadFreshCommentary,
              grounded: true,
              reason: "delta_from_opening",
            });
          } else if (hadLiveSwing) {
            extraWithheld.push({ kind: "live_swing", title: "Biggest Swing", reason: "below_threshold" });
          }
        } else if (hadLiveSwing) {
          extraWithheld.push({ kind: "live_swing", title: "Biggest Swing", reason: "live_price_updated" });
        }

        const hadCloseFinish =
          prevRanked.modules.some((m) => m.kind === "threshold_sweat") ||
          prevRanked.withheld_modules.some((w) => w.kind === "threshold_sweat");
        if (isValidUnitProb(nextProb) && nextProb >= CLOSE_FINISH_MIN && nextProb <= CLOSE_FINISH_MAX) {
          nextInputs.push({
            kind: "threshold_sweat",
            title: "Close Finish Watch",
            item_count: 1,
            is_fresh: hadFreshCommentary,
            grounded: true,
            reason: "competitive_win_range",
          });
        } else if (hadCloseFinish) {
          extraWithheld.push({
            kind: "threshold_sweat",
            title: "Close Finish Watch",
            reason: "outside_range",
          });
        }
      }

      const recomputed = rankHeroModules(phase, nextInputs);
      const mergedWithheld = [...recomputed.withheld_modules, ...extraWithheld].sort((a, b) =>
        a.reason !== b.reason
          ? a.reason.localeCompare(b.reason)
          : a.kind !== b.kind
            ? a.kind.localeCompare(b.kind)
            : a.title.localeCompare(b.title),
      );
      out.story_ranked_modules = {
        ...recomputed,
        withheld_modules: mergedWithheld,
      };
    }
  }

  return out;
}
