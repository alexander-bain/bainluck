"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchEvalsLiveSummary, type EvalsLiveSummaryResponse } from "@/lib/api";
import type { WatcherList, WatcherVerdict } from "@/lib/evals/watchers";

export type EvalsLiveSummaryState =
  | { status: "live"; data: EvalsLiveSummaryResponse }
  | { status: "fallback" };

const LIVE_SUMMARY_SOURCE = {
  label: "Live operational summary",
  href: "https://api.bainluck.com/api/evals/live-summary",
} as const;

const VALID_VERDICT_STATES = new Set<WatcherVerdict["state"]>([
  "red_reporting",
  "red_stopped",
  "closed_fixed",
]);

/**
 * Reads `GET /api/evals/live-summary` once on mount and falls back gracefully
 * to committed records whenever the endpoint is absent or unreachable.
 */
export function useEvalsLiveSummary(): EvalsLiveSummaryState {
  const { data } = useSWR("evals-live-summary", fetchEvalsLiveSummary, {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });

  return useMemo(() => {
    if (data && typeof data.as_of === "string" && data.as_of.trim().length > 0) {
      return { status: "live", data };
    }
    return { status: "fallback" };
  }, [data]);
}

/**
 * Overlay valid live watcher verdicts from `/api/evals/live-summary` onto the
 * base watcher schedule. Leaves every unmentioned or invalid watcher intact.
 */
export function mergeWatchersWithLiveSummary(
  base: WatcherList | null,
  live: EvalsLiveSummaryResponse | null,
): WatcherList | null {
  if (!base || !live?.watchers?.items?.length) return base;
  const byId = new Map(live.watchers.items.map((item) => [item.id, item]));
  let changed = false;
  const watchers = base.watchers.map((w) => {
    const incoming = byId.get(w.id);
    if (!incoming || !VALID_VERDICT_STATES.has(incoming.state)) return w;
    if (typeof incoming.run_at !== "string" || Number.isNaN(Date.parse(incoming.run_at))) {
      return w;
    }
    const receipt =
      incoming.receipt &&
      typeof incoming.receipt.label === "string" &&
      typeof incoming.receipt.href === "string" &&
      incoming.receipt.href.startsWith("https://")
        ? incoming.receipt
        : w.verdict?.receipt ?? LIVE_SUMMARY_SOURCE;
    changed = true;
    return {
      ...w,
      verdict: {
        state: incoming.state,
        runAt: incoming.run_at,
        receipt,
        issues: Array.isArray(incoming.issues) ? incoming.issues : w.verdict?.issues ?? [],
        closed: Array.isArray(incoming.closed) ? incoming.closed : w.verdict?.closed ?? [],
        fix: w.verdict?.fix ?? null,
        earlier: w.verdict?.earlier ?? null,
      },
    };
  });
  return changed ? { ...base, watchers } : base;
}

export { LIVE_SUMMARY_SOURCE };
