"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { adminFetchJSON } from "@/lib/adminFetch";
import type { CuFactQueueResponse } from "./cuFactsModel";

export const CU_FACTS_HREF = "/grade/label/cu-facts";

export interface CuFactsInboxSummary {
  remaining: number;
  total: number;
  sealedLocked: boolean;
  datasetPresent: boolean;
}

export function cuFactsQueueSummaryPath(rater: string): string {
  return `/api/admin/cu-labeling/queue?split=sealed&role=helper&scope=shared_100&rater=${encodeURIComponent(rater.trim())}`;
}

export function parseCuFactsSummary(payload: unknown): CuFactsInboxSummary | null {
  if (!payload || typeof payload !== "object") return null;
  const r = payload as Partial<CuFactQueueResponse>;
  if (typeof r.dataset_file_present !== "boolean") return null;
  return {
    remaining: typeof r.remaining === "number" && Number.isFinite(r.remaining) ? Math.max(0, r.remaining) : 0,
    total: typeof r.total_in_scope === "number" && Number.isFinite(r.total_in_scope) ? Math.max(0, r.total_in_scope) : 0,
    sealedLocked: Boolean(r.sealed_locked),
    datasetPresent: r.dataset_file_present,
  };
}

/**
 * Non-blocking read of the sealed #13900 Market Understanding fact-labeling queue.
 * Never fires for `labeler` helpers, local practice, or missing secret.
 */
export function useCuFactsSummary(
  enabled: boolean,
  secret: string,
  rater: string,
): CuFactsInboxSummary | null {
  const [summary, setSummary] = useState<CuFactsInboxSummary | null>(null);

  useEffect(() => {
    const cleanRater = rater.trim();
    if (!enabled || !secret || !cleanRater) {
      setSummary(null);
      return;
    }
    let cancelled = false;
    void adminFetchJSON<CuFactQueueResponse>(cuFactsQueueSummaryPath(cleanRater), secret)
      .then((res) => {
        if (cancelled) return;
        setSummary(parseCuFactsSummary(res));
      })
      .catch(() => {
        if (cancelled) return;
        setSummary(null);
      });
    return () => {
      cancelled = true;
    };
  }, [enabled, secret, rater]);

  return summary;
}

export default function CuFactLabelCard({ summary }: { summary: CuFactsInboxSummary | null }) {
  if (!summary || !summary.datasetPresent) return null;

  const badge = summary.sealedLocked
    ? "Practice first"
    : summary.remaining === 0 && summary.total > 0
      ? "Done"
      : `${summary.remaining} left`;

  return (
    <Link
      href={CU_FACTS_HREF}
      data-testid="label-inbox-cu-facts-card"
      className="block min-h-[44px] w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left transition-colors hover:bg-surface-elevated"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-semibold text-text-primary">
          Market understanding facts
        </span>
        <span className="shrink-0 whitespace-nowrap rounded border border-surface-border bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong">
          {badge}
        </span>
      </div>
      <p className="mt-1 text-xs text-text-secondary-strong">
        Two-person blind check for the sealed market-fact set
      </p>
    </Link>
  );
}
