import { fetchGolfTournamentProbabilityTimeline } from "@/lib/api";
import type {
  EventConceptCompetitor,
  FuturesHistoryResponse,
  FuturesOutcomeHistory,
  ProbabilityTimelineResponse,
} from "@/lib/types";

/** Maximum age of the latest point before an unfinished tournament timeline hides (#13963). */
export const UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS = 24 * 3_600_000;

/** Normalize a golfer / team name so timeline rows align with concept competitors. */
export function normalizeGolferNameKey(name: string): string {
  return name
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function isSyntheticFieldOutcome(name: string, id: number | null): boolean {
  return id === null && name.trim().toLowerCase() === "field";
}

/** Convert `/api/golf/tournaments/{slug}/probability-timeline` points into FuturesOutcomeHistory[]. */
export function timelineResponseToOutcomeHistory(
  res: ProbabilityTimelineResponse | null | undefined,
  competitors?: EventConceptCompetitor[],
): FuturesOutcomeHistory[] {
  if (!res || !Array.isArray(res.outcomes) || !Array.isArray(res.timeline)) {
    return [];
  }

  const competitorIdByName = new Map<string, number>();
  for (const c of competitors ?? []) {
    if (typeof c.outcome_id === "number" && Number.isFinite(c.outcome_id)) {
      const key = normalizeGolferNameKey(c.name);
      if (key && !competitorIdByName.has(key)) {
        competitorIdByName.set(key, c.outcome_id);
      }
    }
  }

  const usedIds = new Set<number>();
  const bookmaker = res.source || "blend";
  const out: FuturesOutcomeHistory[] = [];

  res.outcomes.forEach((meta, idx) => {
    if (!meta?.name || isSyntheticFieldOutcome(meta.name, meta.id)) return;

    const normKey = normalizeGolferNameKey(meta.name);
    let resolvedId =
      (normKey ? competitorIdByName.get(normKey) : undefined) ??
      (typeof meta.id === "number" && Number.isFinite(meta.id) ? meta.id : undefined);

    if (resolvedId === undefined || usedIds.has(resolvedId)) {
      let fallbackId = -(idx + 1);
      while (usedIds.has(fallbackId)) {
        fallbackId -= 1;
      }
      resolvedId = fallbackId;
    }
    usedIds.add(resolvedId);

    const history = [];
    for (const entry of res.timeline) {
      if (!entry?.timestamp || !entry.outcomes) continue;
      const prob = entry.outcomes[meta.name];
      if (typeof prob !== "number" || !Number.isFinite(prob)) continue;
      history.push({
        timestamp: entry.timestamp,
        probability: prob,
        american_odds: null,
        bookmaker,
      });
    }

    out.push({
      outcome_id: resolvedId,
      name: meta.name,
      history,
    });
  });

  return out;
}

/** Client-side time-range filter matching `competitorsToOutcomeHistory`. */
export function filterOutcomeHistoryByHours(
  outcomes: FuturesOutcomeHistory[],
  hours: number,
  nowMs: number = Date.now(),
): FuturesOutcomeHistory[] {
  if (!hours || hours <= 0) return outcomes;
  const cutoff = nowMs - hours * 3_600_000;
  return outcomes.map((o) => ({
    ...o,
    history: o.history.filter((p) => {
      const t = new Date(p.timestamp).getTime();
      return Number.isNaN(t) || t >= cutoff;
    }),
  }));
}

/** True iff at least one series carries >= 2 finite readings across >= 2 distinct timestamps. */
export function hasDrawableTimelineOutcomes(outcomes: FuturesOutcomeHistory[]): boolean {
  for (const outcome of outcomes) {
    let count = 0;
    const distinctTimes = new Set<number>();
    for (const p of outcome.history) {
      if (typeof p.probability !== "number" || !Number.isFinite(p.probability)) continue;
      const t = new Date(p.timestamp).getTime();
      if (Number.isNaN(t)) continue;
      count += 1;
      distinctTimes.add(t);
    }
    if (count >= 2 && distinctTimes.size >= 2) return true;
  }
  return false;
}

/** Latest finite timestamp (ms) among all plotted points, or null if none. */
export function latestTimelinePointMs(outcomes: FuturesOutcomeHistory[]): number | null {
  let latest: number | null = null;
  for (const outcome of outcomes) {
    for (const p of outcome.history) {
      if (typeof p.probability !== "number" || !Number.isFinite(p.probability)) continue;
      const t = new Date(p.timestamp).getTime();
      if (Number.isNaN(t)) continue;
      if (latest === null || t > latest) latest = t;
    }
  }
  return latest;
}

/** True iff no maxAgeMs gate applies, or the latest finite point is strictly newer than maxAgeMs. */
export function isTimelineFreshEnough(
  outcomes: FuturesOutcomeHistory[],
  maxAgeMs?: number | null,
  nowMs: number = Date.now(),
): boolean {
  if (maxAgeMs == null || maxAgeMs <= 0) return true;
  const latest = latestTimelinePointMs(outcomes);
  return latest !== null && nowMs - latest < maxAgeMs;
}

/** Convert a blended tournament timeline payload to FuturesHistoryResponse, or null when un-drawable or too old. */
export function timelineResponseToFuturesHistory(
  res: ProbabilityTimelineResponse | null | undefined,
  competitors?: EventConceptCompetitor[],
  options?: { maxAgeMs?: number | null; nowMs?: number },
): FuturesHistoryResponse | null {
  if (!res || !Array.isArray(res.timeline) || res.timeline.length === 0) return null;
  const outcomes = timelineResponseToOutcomeHistory(res, competitors);
  if (!hasDrawableTimelineOutcomes(outcomes)) return null;
  if (!isTimelineFreshEnough(outcomes, options?.maxAgeMs, options?.nowMs)) return null;
  return {
    market_id: res.market_id,
    market_name: res.market_name,
    hours: res.hours,
    actual_hours: res.actual_hours,
    outcomes,
    blended_tournament_timeline: true,
  };
}

/** Read the blended tournament timeline first, falling back ONLY on error or empty/stale/un-drawable points. */
export async function fetchGolfTournamentHistoryWithFallback({
  slug,
  top = 20,
  hours = 168,
  range = "full",
  competitors,
  maxAgeMs,
  nowMs,
  onBlendedError,
  fallback,
}: {
  slug: string;
  top?: number;
  hours?: number;
  range?: "full";
  competitors?: EventConceptCompetitor[];
  maxAgeMs?: number | null;
  nowMs?: number;
  onBlendedError?: () => void;
  fallback: () => Promise<FuturesHistoryResponse>;
}): Promise<FuturesHistoryResponse> {
  try {
    const res = await fetchGolfTournamentProbabilityTimeline(slug, { top, hours, range });
    const converted = timelineResponseToFuturesHistory(res, competitors, { maxAgeMs, nowMs });
    if (converted) return converted;
  } catch {
    // Route failed or timed out — fall through to single-market history.
    onBlendedError?.();
  }
  return fallback();
}
