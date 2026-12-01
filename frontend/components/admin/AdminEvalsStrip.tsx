"use client";

import { useMemo, useState } from "react";
import useSWR from "swr";
import { ChevronDown, ExternalLink } from "lucide-react";

import { useForwardRecord } from "@/components/evals/useForwardRecord";
import { adminFetchJSON } from "@/lib/adminFetch";
import {
  buildAdminEvalRows,
  type AdminDashboardCoverageInput,
  type AdminEvalRowView,
  type AdminLatencyStatsInput,
  type EvalRowStatus,
  type GuessEvalSummaryInput,
} from "@/lib/evals/programRows";
import { loadReviewerResults } from "@/lib/evals/reviewerResults";
import { loadReviewerStudy } from "@/lib/evals/reviewerStudy";
import { loadScoreboard } from "@/lib/evals/scoreboard";
import { loadWatchers } from "@/lib/evals/watchers";

const STATUS_BADGE: Record<EvalRowStatus, string> = {
  met: "bg-green-500/10 text-green-700 border-green-500/20",
  missed: "bg-accent-danger/10 text-red-700 border-accent-danger/30",
  unmeasured: "bg-surface-elevated text-text-secondary border-surface-border",
};

const TONE_DOT: Record<"good" | "warning" | "danger" | "neutral", string> = {
  good: "bg-accent-live",
  warning: "bg-accent-warning",
  danger: "bg-accent-danger",
  neutral: "bg-text-muted",
};

export interface AdminEvalsStripProps {
  dashboardData?: AdminDashboardCoverageInput | null;
  secret: string;
}

export default function AdminEvalsStrip({ dashboardData, secret }: AdminEvalsStripProps) {
  const forward = useForwardRecord();

  const { data: latencyData } = useSWR<AdminLatencyStatsInput | null>(
    ["admin-evals-latency", secret],
    () =>
      adminFetchJSON<AdminLatencyStatsInput>("/api/admin/latency-stats?minutes=60", secret).catch(
        () => null
      ),
    { refreshInterval: 300000, shouldRetryOnError: false }
  );

  const { data: guessData } = useSWR<GuessEvalSummaryInput | null>(
    ["admin-evals-guess-summary", secret],
    () =>
      adminFetchJSON<GuessEvalSummaryInput>("/api/guess/admin/eval-summary?days=7", secret).catch(
        () => null
      ),
    { refreshInterval: 300000, shouldRetryOnError: false }
  );

  const staticRecords = useMemo(() => {
    const scoreboard = loadScoreboard();
    const reviewerStudy = loadReviewerStudy();
    const reviewerResults = loadReviewerResults(reviewerStudy);
    const watchers = loadWatchers();
    return { scoreboard, reviewerStudy, reviewerResults, watchers };
  }, []);

  const rows: AdminEvalRowView[] = useMemo(
    () =>
      buildAdminEvalRows({
        forward:
          forward.status === "ready"
            ? { status: "ready", view: forward.view }
            : { status: forward.status },
        dashboard: dashboardData,
        latency: latencyData,
        guessSummary: guessData,
        scoreboard: staticRecords.scoreboard,
        reviewerResults: staticRecords.reviewerResults,
        reviewerStudy: staticRecords.reviewerStudy,
        watchers: staticRecords.watchers,
      }),
    [forward, dashboardData, latencyData, guessData, staticRecords]
  );

  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);
  const measuredCount = rows.filter((r) => r.status !== "unmeasured").length;
  const metCount = rows.filter((r) => r.status === "met").length;
  const missedCount = rows.filter((r) => r.status === "missed").length;

  return (
    <section
      data-testid="admin-evals-strip"
      aria-labelledby="admin-evals-strip-heading"
      className="bg-surface-card rounded-xl border border-surface-border p-4 space-y-3"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 id="admin-evals-strip-heading" className="text-base font-semibold text-text-primary">
            How We Are Doing (Evals)
          </h2>
          <p className="text-xs text-text-secondary">
            {measuredCount} of {rows.length} rows measured today ({metCount} met, {missedCount} missed).
            Click any measured row to see which group moved it.
          </p>
        </div>
        <a
          href="/evals"
          className="text-xs font-medium text-accent-brand hover:underline inline-flex items-center gap-1"
        >
          Open public /evals
          <ExternalLink className="w-3 h-3" />
        </a>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-xs border-collapse">
          <thead>
            <tr className="border-b border-surface-border text-text-muted">
              <th className="text-left py-2 pr-3 font-medium">Promise</th>
              <th className="text-left py-2 pr-3 font-medium">Bar</th>
              <th className="text-left py-2 pr-3 font-medium">Today</th>
              <th className="text-left py-2 pr-3 font-medium">Status</th>
              <th className="text-left py-2 pr-3 font-medium">Last measured</th>
              <th className="text-left py-2 pr-3 font-medium">Since yesterday</th>
              <th className="text-left py-2 font-medium">Since last week</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const canExpand = row.status !== "unmeasured" && Boolean(row.breakdown);
              const isExpanded = canExpand && expandedRowId === row.id;
              return (
                <RowGroup
                  key={row.id}
                  row={row}
                  canExpand={canExpand}
                  isExpanded={isExpanded}
                  onToggle={() => setExpandedRowId((cur) => (cur === row.id ? null : row.id))}
                />
              );
            })}
          </tbody>
        </table>
      </div>

      <p className="text-[11px] text-text-muted">
        Daily saved-reading history (since yesterday / since last week across all rows) is held for owner approval on #14082.
      </p>
    </section>
  );
}

function RowGroup({
  row,
  canExpand,
  isExpanded,
  onToggle,
}: {
  row: AdminEvalRowView;
  canExpand: boolean;
  isExpanded: boolean;
  onToggle: () => void;
}) {
  return (
    <>
      <tr
        data-eval-row={row.id}
        data-eval-status={row.status}
        className="border-b border-surface-border/60 align-top hover:bg-surface-elevated/30"
      >
        <td className="py-2 pr-3 text-text-primary font-medium min-w-[180px]">
          <div className="flex items-start gap-1.5">
            {canExpand && (
              <button
                type="button"
                aria-expanded={isExpanded}
                aria-label={`Toggle breakdown for ${row.promise}`}
                onClick={onToggle}
                className="mt-0.5 text-text-muted hover:text-text-primary shrink-0"
              >
                <ChevronDown
                  className={`w-3.5 h-3.5 transition-transform ${isExpanded ? "rotate-180" : ""}`}
                />
              </button>
            )}
            <div>
              <span>{row.promise}</span>
              <div className="text-[11px] font-normal text-text-muted mt-0.5 flex flex-wrap items-center gap-2">
                <a
                  href={row.issueUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-accent-brand hover:underline"
                >
                  #{row.issue}
                </a>
                {row.adminSectionHref && (
                  <a href={row.adminSectionHref} className="text-text-secondary hover:underline">
                    Full table below
                  </a>
                )}
              </div>
            </div>
          </div>
        </td>
        <td className="py-2 pr-3 text-text-secondary min-w-[150px]">{row.bar}</td>
        <td className="py-2 pr-3 text-text-primary min-w-[180px]">
          {row.status === "unmeasured" ? (
            <span className="text-text-secondary">
              {row.todayText} ·{" "}
              <a
                href={row.issueUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="text-accent-brand hover:underline"
              >
                #{row.issue}
              </a>{" "}
              · Expected {row.expectedLabel}
            </span>
          ) : (
            <span>{row.todayText}</span>
          )}
        </td>
        <td className="py-2 pr-3 whitespace-nowrap">
          <span
            className={`inline-flex items-center text-[11px] leading-4 font-semibold uppercase tracking-wide px-1.5 py-0.5 rounded border ${STATUS_BADGE[row.status]}`}
          >
            {row.statusLabel}
          </span>
        </td>
        <td className="py-2 pr-3 text-text-secondary whitespace-nowrap">{row.lastMeasured}</td>
        <td className="py-2 pr-3 text-text-secondary whitespace-nowrap">{row.sincePriorDay}</td>
        <td className="py-2 text-text-secondary whitespace-nowrap">{row.sinceLastWeek}</td>
      </tr>
      {isExpanded && row.breakdown && (
        <tr data-eval-breakdown={row.id} className="bg-surface-elevated/40 border-b border-surface-border">
          <td colSpan={7} className="px-4 py-3 space-y-2">
            <div className="text-xs font-medium text-text-primary">{row.breakdown.summary}</div>
            <ul className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {row.breakdown.items.map((item) => (
                <li
                  key={item.label}
                  className="rounded-lg border border-surface-border bg-surface-card px-2.5 py-1.5 flex items-start gap-2"
                >
                  <span
                    className={`w-2 h-2 rounded-full mt-1 shrink-0 ${TONE_DOT[item.tone ?? "neutral"]}`}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-medium text-text-primary">{item.label}</div>
                    <div className="text-[11px] text-text-secondary">{item.value}</div>
                    {item.note && <div className="text-[11px] text-text-muted">{item.note}</div>}
                  </div>
                </li>
              ))}
            </ul>
            {row.breakdown.footnote && (
              <p className="text-[11px] text-text-muted">{row.breakdown.footnote}</p>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
