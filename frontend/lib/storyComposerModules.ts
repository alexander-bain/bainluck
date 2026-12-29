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
  pinned_quote: "Commentary withheld — live price has not moved recently.",
  unverified_result: "Commentary withheld — final result is not yet verified.",
  live_price_updated: "Commentary withheld — live price updated; refreshing summary.",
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

function formatSignedPts(deltaPts: number): string {
  const rounded = Math.round(deltaPts * 10) / 10;
  return `${rounded >= 0 ? "+" : ""}${rounded.toFixed(1)} pts`;
}

function isValidUnitProb(val: unknown): val is number {
  return typeof val === "number" && Number.isFinite(val) && val >= 0 && val <= 1;
}

/**
 * Keep `story_commentary` and `story_ranked_modules` synchronized when a live
 * price frame replaces `hero_probability` (#16814 Slice 3).
 *
 * Rewrites price-sensitive commentary lines and module eligibility (e.g.
 * `threshold_sweat` outside `[0.35, 0.65]`, `live_swing` vs opening) against
 * `nextProb`, or explicitly withholds when subject/phase cannot be confirmed.
 */
export function syncStoryWithLivePrice(
  prev: Record<string, unknown>,
  nextProb: number,
  updatedAt: string,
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

  if (prevComm) {
    if (prevComm.status !== "ready") {
      out.story_commentary = prevComm;
    } else if (!prevComm.phase || prevComm.phase === "settled" || !subject || !isValidUnitProb(nextProb)) {
      out.story_commentary = {
        ...prevComm,
        status: "withheld",
        withheld_reason: "live_price_updated",
        as_of: updatedAt,
        lines: [],
      };
    } else {
      const curStr = formatProbabilityPercent(nextProb);
      const nextLines: GroundedCommentaryLine[] = [];
      if (prevComm.phase === "pre_event") {
        const matchup = opponent ? `${subject} vs. ${opponent}` : subject;
        nextLines.push({
          kind: "headline_prob",
          text: `Pre-game: ${matchup} stands at ${curStr} for ${subject}.`,
          metrics: { current_prob: Math.round(nextProb * 10000) / 10000, current_pct: curStr },
        });
      } else if (prevComm.phase === "in_play") {
        nextLines.push({
          kind: "headline_prob",
          text: `Live: ${subject} is priced at ${curStr}.`,
          metrics: { current_prob: Math.round(nextProb * 10000) / 10000, current_pct: curStr },
        });
      } else if (prevComm.phase === "intermission") {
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
        status: "ready",
        withheld_reason: null,
        as_of: updatedAt,
        lines: nextLines,
      };
    }
  }

  if (prevRanked) {
    const phase = prevRanked.phase;
    if (!phase || !ACTIVE_STORY_PHASES.has(phase)) {
      out.story_ranked_modules = prevRanked;
    } else {
      const existingByKind = new Map<string, StoryModuleInput>();
      for (const m of prevRanked.modules) {
        existingByKind.set(m.kind, {
          kind: m.kind,
          title: m.title,
          item_count: m.item_count,
          summary: m.summary,
          reason: m.reason,
          is_fresh: true,
          grounded: true,
        });
      }
      // Preserve previously withheld candidates that might become eligible at the new price.
      for (const w of prevRanked.withheld_modules) {
        if (!existingByKind.has(w.kind)) {
          existingByKind.set(w.kind, {
            kind: w.kind,
            title: w.title,
            item_count: 1,
            reason: w.reason,
            is_fresh: true,
            grounded: true,
          });
        }
      }

      const nextInputs: StoryModuleInput[] = [];
      const extraWithheld: WithheldStoryModule[] = [];
      const hadFreshCommentary = out.story_commentary
        ? out.story_commentary.status === "ready"
        : prevComm?.status === "ready";

      for (const item of existingByKind.values()) {
        if (item.kind === "threshold_sweat") {
          const inRange =
            isValidUnitProb(nextProb) && nextProb >= CLOSE_FINISH_MIN && nextProb <= CLOSE_FINISH_MAX;
          if (!hadFreshCommentary) {
            nextInputs.push({ ...item, is_fresh: false });
          } else if (inRange) {
            nextInputs.push({ ...item, is_fresh: true, grounded: true, reason: "competitive_win_range" });
          } else {
            extraWithheld.push({ kind: item.kind, title: item.title, reason: "outside_range" });
          }
        } else if (item.kind === "live_swing") {
          if (!hadFreshCommentary) {
            nextInputs.push({ ...item, is_fresh: false });
          } else if (baseP !== null && isValidUnitProb(nextProb)) {
            const deltaPts = Math.abs((nextProb - baseP) * 100);
            if (deltaPts >= MIN_MEANINGFUL_DELTA_PTS) {
              nextInputs.push({
                ...item,
                is_fresh: true,
                grounded: true,
                signal_boost: Math.min(20, deltaPts / 2),
                reason: "delta_from_opening",
              });
            } else {
              extraWithheld.push({ kind: item.kind, title: item.title, reason: "below_threshold" });
            }
          } else {
            extraWithheld.push({ kind: item.kind, title: item.title, reason: "live_price_updated" });
          }
        } else if (item.kind === "pre_game_outlook") {
          nextInputs.push({ ...item, is_fresh: hadFreshCommentary });
        } else if (item.kind === "final_recap") {
          nextInputs.push(item);
        } else {
          // Only keep non-price modules that were previously active (never resurrect stale/empty ones).
          const wasActive = prevRanked.modules.some((m) => m.kind === item.kind);
          if (wasActive) nextInputs.push(item);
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
