"use client";

import { useState, useCallback } from "react";
import useSWR from "swr";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetch, AdminApiError } from "@/lib/adminFetch";
import { adminErrorStatus, adminErrorSummary, saveFailure } from "@/lib/adminHealthStatus";
import PageHeader from "@/components/admin/PageHeader";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface CohortRow {
  source: string;
  league_category: string;
  market_type: string;
  probability_band?: string | null;
  band_idx?: number | null;
  week?: string | null;
  n: number;
  independent_questions: number;
  graded_share?: number | null;
  ece: number;
  signed_error: number;
  verdict: string;
}

interface CohortPayload {
  rows: number;
  cohorts: number;
  sufficient: number;
  by_ece: CohortRow[];
  by_band?: CohortRow[];
  by_band_worst?: CohortRow[];
  weekly_by_cohort?: Record<string, CohortRow[]>;
  weekly?: CohortRow[];
  generated_at?: number;
  status?: string;
  message?: string;
}

function verdictClass(v: string) {
  if (v.startsWith("GREEN")) return "bg-accent-brand/10 text-kit-accent border-accent-brand/30";
  if (v.startsWith("RED")) return "bg-accent-danger/10 text-accent-danger border-accent-danger/30";
  return "bg-accent-warning/10 text-kit-warn border-accent-warning/30";
}

const STALE_HOURS = 6;

const BUTTON =
  "min-h-[40px] rounded-lg border border-surface-border bg-surface-card px-4 text-sm font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-50";

export default function GroupAccuracyView() {
  const { secret } = useAdminAuth();
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [rebuilding, setRebuilding] = useState(false);
  const [rebuildMsg, setRebuildMsg] = useState<string | null>(null);

  const fetcher = useCallback(async (url: string) => {
    const res = await adminFetch(url, secret);
    // #6024: throw the typed error so a 403 is distinguishable from a fault.
    if (!res.ok) throw new AdminApiError(res.status, await res.text());
    return res.json() as Promise<CohortPayload>;
  }, [secret]);

  const { data, error, isLoading, mutate } = useSWR<CohortPayload>(
    secret ? "/api/admin/cohort-market-type" : null,
    fetcher,
    { refreshInterval: autoRefresh ? 60000 : 0, revalidateOnFocus: false }
  );

  const rows: CohortRow[] = (data?.by_band_worst || data?.by_band || data?.by_ece || []).slice(0, 100);
  const weekly = data?.weekly_by_cohort || {};
  const ageHours = data?.generated_at ? (Date.now() / 1000 - data.generated_at) / 3600 : null;
  const isStale = ageHours !== null && ageHours > STALE_HOURS;
  const eceLabel = (data as unknown as { ece_label?: string })?.ece_label;

  const handleRebuild = useCallback(async () => {
    setRebuilding(true);
    setRebuildMsg(null);
    try {
      const res = await adminFetch("/api/admin/cohort-market-type/build", secret, { method: "POST" });
      if (!res.ok) throw new AdminApiError(res.status, await res.text());
      const j = await res.json();
      setRebuildMsg(`Started (${j.status || j.task || "ok"}). Press Refresh in about 90 seconds.`);
    } catch (e) {
      setRebuildMsg(saveFailure("Not started.", e));
    } finally {
      setRebuilding(false);
    }
  }, [secret]);

  // A red row is a real miss, so the header may not call the page healthy over it.
  const redCount = rows.filter((c) => c.verdict.startsWith("RED")).length;
  const failed = Boolean(error) && !data;

  return (
    <div className="space-y-6">
      <PageHeader
        as="h2"
        question="Is every group of markets well calibrated?"
        status={
          // #6024: a rejected credential is not a verdict on the groups.
          failed ? adminErrorStatus(error) : isLoading ? "loading" : redCount > 0 || isStale || rows.length === 0 ? "warning" : "good"
        }
        summary={
          failed
            ? adminErrorSummary(error)
            : isLoading
              ? "Loading… the first build takes about 90 seconds."
              : rows.length === 0
                ? "Nothing built yet. Press Rebuild cohorts."
                : redCount > 0
                  ? `${redCount} of the ${rows.length} worst groups miss by more than 5 points`
                  : `None of the ${rows.length} worst groups miss by more than 5 points`
        }
        ideal="Every group within 5 points, or marked as not provable with a plan."
        subtitle="Calibration error by source, league, type and probability band, worst first. Below half graded counts as not provable."
      />

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => void handleRebuild()} disabled={rebuilding} className={BUTTON}>
          {rebuilding ? "Starting…" : "Rebuild cohorts"}
        </button>
        <button type="button" onClick={() => void mutate()} className={BUTTON}>
          Refresh
        </button>
        <label className="flex min-h-[40px] items-center gap-2 px-2 text-sm text-text-secondary-strong">
          <input type="checkbox" checked={autoRefresh} onChange={(e) => setAutoRefresh(e.target.checked)} />
          Refresh every minute
        </label>
        <a
          href={`${API_URL}/api/admin/cohort-views`}
          target="_blank"
          rel="noreferrer"
          className="text-sm font-medium text-kit-accent hover:underline"
        >
          Open the server&apos;s own table
        </a>
      </div>
      {rebuildMsg && (
        <p role="status" className="text-sm text-text-secondary-strong">
          {rebuildMsg}
        </p>
      )}
      {data?.generated_at && (
        <p className="text-xs text-text-secondary">
          Built {new Date(data.generated_at * 1000).toLocaleString("en-US", { timeZone: "America/Los_Angeles", dateStyle: "medium", timeStyle: "short" })} PT
          {isStale && (
            <span className="ml-2 font-semibold text-kit-warn">
              {ageHours!.toFixed(1)} hours old, and it should be under {STALE_HOURS}
            </span>
          )}
          {eceLabel && ` · ${eceLabel}`}
        </p>
      )}

      {rows.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-surface-border bg-surface-card">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="bg-surface-elevated text-text-secondary-strong">
              <tr>
                {["#", "Source", "League", "Type", "Band"].map((h) => (
                  <th key={h} className="p-2 font-medium">{h}</th>
                ))}
                {["Readings", "Markets", "Graded", "Error (points)", "Gap (points)"].map((h) => (
                  <th key={h} className="p-2 text-right font-medium">{h}</th>
                ))}
                <th className="p-2 font-medium">Verdict</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-surface-border text-text-primary">
              {rows.map((c, i) => (
                <tr key={`${c.source}|${c.league_category}|${c.market_type}|${c.band_idx}-${i}`}>
                  <td className="p-2 text-text-muted">{i + 1}</td>
                  <td className="p-2">{c.source}</td>
                  <td className="p-2">{c.league_category}</td>
                  <td className="p-2">{c.market_type}</td>
                  <td className="p-2">{c.probability_band || (c.band_idx != null ? `${c.band_idx * 10}-${(c.band_idx + 1) * 10}%` : "—")}</td>
                  <td className="p-2 text-right tabular-nums">{c.n}</td>
                  <td className="p-2 text-right tabular-nums">{c.independent_questions}</td>
                  <td className="p-2 text-right tabular-nums">{c.graded_share != null ? `${(c.graded_share * 100).toFixed(1)}%` : "—"}</td>
                  <td className="p-2 text-right font-semibold tabular-nums">{(c.ece * 100).toFixed(2)}</td>
                  <td className="p-2 text-right tabular-nums">{(c.signed_error * 100).toFixed(2)}</td>
                  <td className="p-2">
                    <span className={`whitespace-nowrap rounded border px-2 py-0.5 text-[10px] ${verdictClass(c.verdict)}`}>{c.verdict}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-text-primary">Is it improving? The last six weeks</h3>
          {Object.keys(weekly).length === 0 ? (
            <p className="text-sm text-text-secondary">No weekly numbers yet. They come with the next rebuild.</p>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-surface-border bg-surface-card">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="bg-surface-elevated text-text-secondary-strong">
                  <tr>
                    <th className="p-2 font-medium">Group</th>
                    <th className="p-2 font-medium">Error by week (points)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-surface-border text-text-primary">
                  {Object.entries(weekly).slice(0, 20).map(([k, series]) => (
                    <tr key={k}>
                      <td className="p-2 font-mono">{k}</td>
                      <td className="p-2">{(series as CohortRow[]).map((s) => `${s.week}: ${(s.ece * 100).toFixed(1)}`).join(" → ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
