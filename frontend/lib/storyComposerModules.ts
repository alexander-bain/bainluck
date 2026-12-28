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
