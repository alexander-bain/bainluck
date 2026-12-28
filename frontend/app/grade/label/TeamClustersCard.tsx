"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { adminHref, adminSection } from "@/lib/adminSections";
import { adminFetchJSON } from "@/lib/adminFetch";

export const TEAM_CLUSTERS_SUMMARY_PATH = "/api/admin/team-clusters/pending?summary=true";

/** Mirrors `_AWAITING_ADJUDICATION_ALARM` in `backend/app/tasks/flow_sentinel.py` (alarm fires when `awaiting >= 25`). */
export const TEAM_CLUSTERS_ALERT_THRESHOLD = 25;

export const TEAM_CLUSTERS_HREF = adminHref(adminSection("data"), "team-duplicates");

/** Return a non-negative integer awaiting count from the summary endpoint, or null if malformed. */
export function parseTeamClustersAwaiting(payload: unknown): number | null {
  if (!payload || typeof payload !== "object") return null;
  const raw = (payload as { awaiting?: unknown }).awaiting;
  if (typeof raw !== "number" || !Number.isFinite(raw) || !Number.isInteger(raw) || raw < 0) {
    return null;
  }
  return raw;
}

/**
 * Non-blocking read of pending team-identity clusters awaiting human adjudication.
 * Returns null when disabled, unavailable, or failing so it never blocks `/grade/label`.
 */
export function useTeamClustersCount(enabled: boolean, secret: string): number | null {
  const [awaiting, setAwaiting] = useState<number | null>(null);

  useEffect(() => {
    if (!enabled || !secret) {
      setAwaiting(null);
      return;
    }
    let cancelled = false;
    void adminFetchJSON<{ awaiting?: unknown }>(TEAM_CLUSTERS_SUMMARY_PATH, secret)
      .then((res) => {
        if (cancelled) return;
        setAwaiting(parseTeamClustersAwaiting(res));
      })
      .catch(() => {
        if (cancelled) return;
        setAwaiting(null);
      });
    return () => {
      cancelled = true;
    };
  }, [enabled, secret]);

  return awaiting;
}

export default function TeamClustersCard({ awaiting }: { awaiting: number | null }) {
  if (awaiting === null || awaiting <= 0) return null;

  const overThreshold = awaiting >= TEAM_CLUSTERS_ALERT_THRESHOLD;
  const neededToClear = awaiting - (TEAM_CLUSTERS_ALERT_THRESHOLD - 1);

  return (
    <Link
      href={TEAM_CLUSTERS_HREF}
      data-testid="label-inbox-team-clusters-card"
      className="block min-h-[44px] w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left transition-colors hover:bg-surface-elevated"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-semibold text-text-primary">Team duplicates</span>
        <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
          {awaiting} waiting
        </span>
      </div>
      <p className="mt-1 text-xs text-text-secondary-strong">
        Team pairs waiting for a merge or keep-separate call
      </p>
      {overThreshold && (
        <p
          data-testid="label-inbox-team-clusters-alert"
          className="mt-1 text-xs font-medium text-accent-brand"
        >
          Answer {neededToClear} to clear the Admin Health alert (fires at{" "}
          {TEAM_CLUSTERS_ALERT_THRESHOLD} or more).
        </p>
      )}
    </Link>
  );
}
