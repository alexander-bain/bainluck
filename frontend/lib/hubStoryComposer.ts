/**
 * Pure types, ruling-138 copy, and defensive parser for Story Composer on
 * Collection / Event Hubs (#16814 & #12288).
 *
 * Strictly disjoint from `storyComposerModules.ts` and `StoryModuleStack.tsx`
 * so this PR never collides with #16869.
 */

import {
  PHASE_BADGE_LABELS,
  type GroundedCommentaryLine,
  type GroundedCommentaryPayload,
  type StoryModuleItem,
  type StoryPhase,
  type StoryRankedModulesPayload,
  type WithheldStoryModule,
} from "@/lib/storyComposerModules";

export { PHASE_BADGE_LABELS };
export type {
  GroundedCommentaryLine,
  GroundedCommentaryPayload,
  StoryModuleItem,
  StoryPhase,
  StoryRankedModulesPayload,
  WithheldStoryModule,
};

const VALID_PHASES = new Set<string>([
  "pre_event",
  "in_play",
  "intermission",
  "delayed",
  "settled",
]);

/**
 * Ruling-138 compliant withheld messages for collection hubs:
 * uses "probability" / "chance", never "price" / "priced" / "stale".
 */
export const HUB_WITHHELD_COPY: Record<string, string> = {
  stale_quote: "Summary withheld — latest verified probability is out of date.",
  pinned_quote: "Summary withheld — live probability has not moved recently.",
  unverified_result: "Summary withheld — final results are not yet verified.",
  missing_timestamp: "Summary withheld — observation time unavailable.",
  missing_probability: "Summary withheld — no current probability reading.",
  missing_subject: "Summary withheld — collection title unavailable.",
  unknown_phase: "Summary withheld — collection status is unrecognized.",
  filtered_causal_language:
    "Summary withheld — no observation-only lines passed safety checks.",
};

function asObject(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asPhase(value: unknown): StoryPhase | null {
  return typeof value === "string" && VALID_PHASES.has(value)
    ? (value as StoryPhase)
    : null;
}

function parseRankedModules(raw: unknown): StoryRankedModulesPayload | null {
  const obj = asObject(raw);
  if (!obj || typeof obj.schema_version !== "number" || !Array.isArray(obj.modules)) {
    return null;
  }
  const modules: StoryModuleItem[] = [];
  for (const entry of obj.modules) {
    const m = asObject(entry);
    if (
      !m ||
      typeof m.kind !== "string" ||
      typeof m.title !== "string" ||
      typeof m.rank !== "number" ||
      typeof m.score !== "number" ||
      typeof m.item_count !== "number"
    ) {
      continue;
    }
    modules.push({
      kind: m.kind,
      title: m.title,
      rank: m.rank,
      score: m.score,
      item_count: m.item_count,
      reason: typeof m.reason === "string" ? m.reason : "",
      ...(typeof m.summary === "string" ? { summary: m.summary } : {}),
    });
  }
  const withheld: WithheldStoryModule[] = [];
  if (Array.isArray(obj.withheld_modules)) {
    for (const entry of obj.withheld_modules) {
      const w = asObject(entry);
      if (w && typeof w.kind === "string" && typeof w.title === "string" && typeof w.reason === "string") {
        withheld.push({ kind: w.kind, title: w.title, reason: w.reason });
      }
    }
  }
  const phase = asPhase(obj.phase);
  return {
    schema_version: obj.schema_version,
    phase,
    phase_label: typeof obj.phase_label === "string" ? obj.phase_label : phase ? PHASE_BADGE_LABELS[phase] : "Unknown",
    modules,
    withheld_modules: withheld,
  };
}

function parseCommentary(raw: unknown): GroundedCommentaryPayload | null {
  const obj = asObject(raw);
  if (
    !obj ||
    typeof obj.schema_version !== "number" ||
    (obj.status !== "ready" && obj.status !== "withheld") ||
    !Array.isArray(obj.lines)
  ) {
    return null;
  }
  const lines: GroundedCommentaryLine[] = [];
  for (const entry of obj.lines) {
    const ln = asObject(entry);
    if (!ln || typeof ln.kind !== "string" || typeof ln.text !== "string") continue;
    lines.push({
      kind: ln.kind,
      text: ln.text,
      ...(asObject(ln.metrics) ? { metrics: ln.metrics as Record<string, string | number> } : {}),
    });
  }
  const phase = asPhase(obj.phase);
  return {
    schema_version: obj.schema_version,
    phase,
    phase_label: typeof obj.phase_label === "string" ? obj.phase_label : phase ? PHASE_BADGE_LABELS[phase] : "Unknown",
    status: obj.status,
    withheld_reason: typeof obj.withheld_reason === "string" ? obj.withheld_reason : null,
    as_of: typeof obj.as_of === "string" ? obj.as_of : null,
    source_label: typeof obj.source_label === "string" ? obj.source_label : null,
    lines,
  };
}

export function parseHubStoryFields(row: Record<string, unknown>): {
  storyRankedModules?: StoryRankedModulesPayload | null;
  storyCommentary?: GroundedCommentaryPayload | null;
} {
  const ranked = parseRankedModules(row.story_ranked_modules);
  const commentary = parseCommentary(row.story_commentary);
  return {
    ...(ranked ? { storyRankedModules: ranked } : {}),
    ...(commentary ? { storyCommentary: commentary } : {}),
  };
}
