"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminErrorStatus, adminErrorSummary } from "@/lib/adminHealthStatus";
import PageHeader from "@/components/admin/PageHeader";
import PickResults from "@/components/admin/PickResults";

interface LabelBatchRow {
  batch_id: string;
  title?: string;
  total_items?: number;
  completed_count?: number;
  record_only?: boolean;
  unavailable_reason?: string | null;
}

interface LabelBatchesAnswer {
  batches?: LabelBatchRow[];
}

function YourGradingQueue() {
  const { secret } = useAdminAuth();
  const { data, error, isLoading } = useSWR<LabelBatchesAnswer>(
    secret ? ["your-grading-queue", secret] : null,
    () =>
      adminFetchJSON<LabelBatchesAnswer>(
        "/api/admin/ranking/label/batches?cu_inbox=1&fun_compare=1",
        secret,
      ),
  );

  const waiting = (data?.batches ?? []).filter(
    (b) =>
      b &&
      !b.record_only &&
      !b.unavailable_reason &&
      typeof b.total_items === "number" &&
      b.total_items > 0 &&
      (b.completed_count ?? 0) < b.total_items,
  );

  return (
    <section
      aria-label="Your grading queue"
      data-testid="your-grading-queue"
      className="rounded-xl border border-surface-border bg-surface-card p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold text-text-primary">Your grading queue</h2>
        {!isLoading && !error && (
          <span className="text-xs font-medium text-text-secondary">
            {waiting.length === 0
              ? "All caught up"
              : `${waiting.length} ${waiting.length === 1 ? "batch" : "batches"} waiting`}
          </span>
        )}
      </div>

      {isLoading && <p className="text-sm text-text-muted">Checking your assigned batches…</p>}
      {error && !data && (
        <p role="alert" className="text-sm text-accent-danger">
          Could not check your grading queue. {adminErrorSummary(error)}
        </p>
      )}

      {data && waiting.length === 0 && (
        <p className="text-sm text-text-secondary-strong">
          You’re all caught up — no assigned batches waiting on you.
        </p>
      )}

      {waiting.length > 0 && (
        <ul className="divide-y divide-surface-border rounded-lg border border-surface-border bg-surface-elevated">
          {waiting.map((batch) => {
            const total = batch.total_items ?? 0;
            const done = batch.completed_count ?? 0;
            const left = Math.max(0, total - done);
            return (
              <li
                key={batch.batch_id}
                className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5"
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium text-text-primary truncate">
                    {batch.title || batch.batch_id}
                  </p>
                  <p className="text-xs text-text-secondary">
                    {left} left ({done} of {total} done)
                  </p>
                </div>
                <Link
                  href={`/grade/label?batch=${encodeURIComponent(batch.batch_id)}`}
                  className="inline-flex min-h-[36px] shrink-0 items-center rounded-lg bg-accent-brand/10 px-3 text-xs font-semibold text-kit-accent hover:bg-surface-card transition-colors"
                >
                  Grade now
                </Link>
              </li>
            );
          })}
        </ul>
      )}

      <div className="flex flex-wrap gap-2 pt-1">
        <Link
          href="/grade"
          className="inline-flex min-h-[36px] items-center rounded-lg border border-surface-border bg-surface-elevated px-3 text-xs font-medium text-text-primary hover:bg-surface-card transition-colors"
        >
          Play a live pair round
        </Link>
        <Link
          href="/admin/access"
          className="inline-flex min-h-[36px] items-center rounded-lg border border-surface-border bg-surface-elevated px-3 text-xs font-medium text-text-primary hover:bg-surface-card transition-colors"
        >
          Invite Friends &amp; Family
        </Link>
        <Link
          href="/grade/label"
          className="inline-flex min-h-[36px] items-center rounded-lg border border-surface-border px-3 text-xs font-medium text-text-secondary hover:bg-surface-elevated transition-colors"
        >
          Grading inbox
        </Link>
      </div>
    </section>
  );
}

const VERDICT_COLORS: Record<string, string> = {
  love: "bg-accent-live",
  fine: "bg-accent-futures",
  bad: "bg-accent-warning",
  kill: "bg-accent-danger",
  skip: "bg-text-muted",
};

const VERDICT_ORDER = ["love", "fine", "bad", "kill", "skip"];

const WINDOW_OPTIONS = [
  { value: "24h", label: "24h" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
  { value: "all", label: "All time" },
];

// --- Types ---

interface StratumRow {
  stratum: string;
  verdicts: Record<string, number>;
  total: number;
  sufficient: boolean;
}

interface ReviewerRow {
  reviewer_hash: string;
  total: number;
  today: number;
  this_week: number;
}

interface QueueRow {
  stratum: string;
  total_candidates: number;
  reviewed: number;
  unreviewed: number;
  exhausted: boolean;
}

interface CoverageData {
  window: string;
  total_reviewed: number;
  by_stratum: StratumRow[];
  by_verdict: Record<string, number>;
  by_category: Record<string, Record<string, number>>;
  reviewer_progress: ReviewerRow[];
  queue_health: QueueRow[];
  insufficient_strata: string[];
  generated_at: string;
}

// --- Helpers ---

function stratumLabel(s: string): string {
  return s
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function verdictBar(
  verdicts: Record<string, number>,
  total: number
): React.ReactNode {
  if (total === 0) {
    return (
      <div className="h-5 rounded bg-surface-elevated flex items-center justify-center">
        <span className="text-[10px] text-text-muted">no labels</span>
      </div>
    );
  }
  return (
    <div className="h-5 rounded overflow-hidden flex">
      {VERDICT_ORDER.map((v) => {
        const count = verdicts[v] || 0;
        if (count === 0) return null;
        const pct = (count / total) * 100;
        return (
          <div
            key={v}
            className={`${VERDICT_COLORS[v] || "bg-surface-border"} transition-all relative group`}
            style={{ width: `${pct}%`, minWidth: pct > 0 ? 4 : 0 }}
            title={`${v}: ${count} (${Math.round(pct)}%)`}
          >
            {pct >= 12 && (
              <span className="absolute inset-0 flex items-center justify-center text-[9px] font-medium text-text-inverse">
                {count}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

// --- Components ---

function VerdictLegend() {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-text-muted">
      {VERDICT_ORDER.map((v) => (
        <span key={v} className="flex items-center gap-1">
          <span
            className={`inline-block w-2.5 h-2.5 rounded-sm ${VERDICT_COLORS[v]}`}
          />
          {v}
        </span>
      ))}
    </div>
  );
}

function StratumHeatmap({ data }: { data: StratumRow[] }) {
  return (
    <div className="bg-surface-card rounded-xl border border-surface-border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
        <h3 className="text-sm font-semibold text-text-primary">
          Grades by queue
        </h3>
        <VerdictLegend />
      </div>
      <div className="space-y-2">
        {data.map((row) => (
          <div key={row.stratum} className="flex items-center gap-3">
            <span className="w-28 sm:w-40 text-xs text-text-secondary truncate text-right">
              {stratumLabel(row.stratum)}
            </span>
            <div className="flex-1">{verdictBar(row.verdicts, row.total)}</div>
            <span className="w-10 text-right text-xs text-text-muted">
              {row.total}
            </span>
            {!row.sufficient && (
              <span
                className="text-[10px] px-1.5 py-0.5 rounded bg-accent-warning/10 text-kit-warn font-medium"
                title="Fewer than 50 labels"
              >
                &lt;50
              </span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function CategoryHeatmap({
  data,
}: {
  data: Record<string, Record<string, number>>;
}) {
  const rows = useMemo(() => {
    return Object.entries(data)
      .map(([category, verdicts]) => ({
        category,
        verdicts,
        total: Object.values(verdicts).reduce((s, c) => s + c, 0),
      }))
      .sort((a, b) => b.total - a.total);
  }, [data]);

  return (
    <div className="bg-surface-card rounded-xl border border-surface-border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
        <h3 className="text-sm font-semibold text-text-primary">
          Grades by category
        </h3>
        <VerdictLegend />
      </div>
      <div className="space-y-2">
        {rows.map((row) => (
          <div key={row.category} className="flex items-center gap-3">
            <span className="w-28 sm:w-32 text-xs text-text-secondary truncate text-right">
              {row.category}
            </span>
            <div className="flex-1">
              {verdictBar(row.verdicts, row.total)}
            </div>
            <span className="w-10 text-right text-xs text-text-muted">
              {row.total}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function ReviewerProgress({ data }: { data: ReviewerRow[] }) {
  return (
    <div className="bg-surface-card rounded-xl border border-surface-border p-4">
      <h3 className="text-sm font-semibold text-text-primary mb-3">
        Who has graded
      </h3>
      <table className="w-full text-xs">
        <thead>
          <tr className="border-b border-surface-border">
            <th className="text-left py-2 px-1 text-text-muted font-medium">
              Reviewer
            </th>
            <th className="text-right py-2 px-1 text-text-muted font-medium">
              Total
            </th>
            <th className="text-right py-2 px-1 text-text-muted font-medium">
              Today
            </th>
            <th className="text-right py-2 px-1 text-text-muted font-medium">
              This Week
            </th>
          </tr>
        </thead>
        <tbody>
          {data.map((row) => (
            <tr
              key={row.reviewer_hash}
              className="border-b border-surface-border/50"
            >
              <td className="py-1.5 px-1 font-mono text-text-secondary">
                {row.reviewer_hash.slice(0, 8)}
              </td>
              <td className="py-1.5 px-1 text-right text-text-primary font-medium">
                {row.total}
              </td>
              <td className="py-1.5 px-1 text-right">
                {row.today > 0 ? (
                  <span className="text-kit-accent">{row.today}</span>
                ) : (
                  <span className="text-text-muted">0</span>
                )}
              </td>
              <td className="py-1.5 px-1 text-right text-text-secondary">
                {row.this_week}
              </td>
            </tr>
          ))}
          {data.length === 0 && (
            <tr>
              <td
                colSpan={4}
                className="py-4 text-center text-text-muted"
              >
                No labels yet
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

function QueueHealth({ data }: { data: QueueRow[] }) {
  return (
    <div className="bg-surface-card rounded-xl border border-surface-border p-4">
      <h3 className="text-sm font-semibold text-text-primary mb-3">
        What is left to grade
      </h3>
      <p className="text-xs text-text-muted mb-3">
        Cards not graded yet in each queue (from a sample of up to 200)
      </p>
      <div className="space-y-2">
        {data.map((row) => {
          const pct =
            row.total_candidates > 0
              ? Math.round(
                  (row.reviewed / row.total_candidates) * 100
                )
              : 0;
          return (
            <div key={row.stratum} className="flex items-center gap-3">
              <span className="w-28 sm:w-40 text-xs text-text-secondary truncate text-right">
                {stratumLabel(row.stratum)}
              </span>
              <div className="flex-1 h-4 bg-surface-elevated rounded-full overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${
                    row.exhausted
                      ? "bg-accent-live/60"
                      : pct >= 50
                        ? "bg-accent-futures/60"
                        : "bg-surface-border"
                  }`}
                  style={{ width: `${Math.max(pct, 2)}%` }}
                />
              </div>
              <span className="w-20 text-xs text-right">
                {row.exhausted ? (
                  <span className="text-kit-accent font-medium">
                    all graded
                  </span>
                ) : (
                  <span className="text-text-muted">
                    {row.unreviewed} left
                  </span>
                )}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function VerdictSummary({ verdicts }: { verdicts: Record<string, number> }) {
  const total = Object.values(verdicts).reduce((s, c) => s + c, 0);
  return (
    <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
      {VERDICT_ORDER.map((v) => {
        const count = verdicts[v] || 0;
        const pct = total > 0 ? Math.round((count / total) * 100) : 0;
        return (
          <div
            key={v}
            className="bg-surface-card rounded-xl border border-surface-border p-3 text-center"
          >
            <div className="text-micro text-text-muted uppercase tracking-wider">
              {v}
            </div>
            <div className="text-xl font-bold text-text-primary mt-1">
              {count}
            </div>
            <div className="text-xs text-text-muted">{pct}%</div>
          </div>
        );
      })}
    </div>
  );
}

function InsufficientWarning({ strata }: { strata: string[] }) {
  if (strata.length === 0) return null;
  return (
    <div className="rounded-lg border border-accent-warning/30 bg-accent-warning/10 p-3">
      <p className="text-sm text-kit-warn font-medium mb-1">
        Not enough grades to check these automatically
      </p>
      <p className="text-xs text-text-secondary-strong">
        Fewer than 50 grades each:{" "}
        {strata.map((s) => stratumLabel(s)).join(", ")}
      </p>
    </div>
  );
}

// --- Main ---

export default function CoverageView() {
  const { secret } = useAdminAuth();
  const [window, setWindow] = useState("all");

  const { data, error, isLoading } = useSWR<CoverageData>(
    secret ? ["labeling-coverage", secret, window] : null,
    () =>
      adminFetchJSON<CoverageData>(
        `/api/admin/ranking-judgments/coverage?window=${window}`,
        secret
      ),
    { refreshInterval: 120000 }
  );

  const status = isLoading
    ? "loading"
    : error
      ? adminErrorStatus(error)
      : data && data.insufficient_strata.length > 3
        ? "warning"
        : "good";

  return (
    <div className="space-y-6 max-w-5xl">
      <YourGradingQueue />

      <PickResults />

      <details
        data-testid="retired-feed-diagnostics"
        className="rounded-xl border border-surface-border bg-surface-card p-4"
      >
        <summary className="cursor-pointer text-sm font-medium text-text-secondary">
          Archived single-card feed diagnostics (retired tool — no grading needed)
        </summary>
        <div className="mt-4 space-y-6 border-t border-surface-border pt-4">
          <p className="text-xs text-text-secondary-strong">
            These rolling 200-card feed samples belong to the retired single-card labeling tool and
            always show ~200 ungraded cards. Nothing here is assigned to you.{" "}
            <Link
              href="/admin/discover-quality?tab=review"
              className="font-medium text-kit-accent hover:underline"
            >
              Open live Review tab
            </Link>
            .
          </p>

          <div className="flex items-center justify-between flex-wrap gap-2">
            <PageHeader
              as="h2"
              question="Have we graded enough of everything?"
              status={status}
              summary={
                isLoading
                  ? "Loading..."
                  : error
                    ? adminErrorSummary(error)
                    : `${data?.total_reviewed ?? 0} grades`
              }
              ideal="At least 50 grades in every queue, and every queue still has cards to grade."
            />
            <div className="flex items-center gap-1">
              {WINDOW_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  aria-pressed={window === opt.value}
                  onClick={() => setWindow(opt.value)}
                  className={`min-h-[36px] text-xs px-3 rounded-full border transition-colors ${
                    window === opt.value
                      ? "bg-accent-brand/10 border-kit-accent text-kit-accent"
                      : "bg-surface-card border-surface-border text-text-secondary-strong hover:bg-surface-elevated"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {isLoading && (
            <div className="text-sm text-text-muted animate-pulse">
              Loading coverage data...
            </div>
          )}

          {data && (
            <>
              {/* Verdict summary cards */}
              <VerdictSummary verdicts={data.by_verdict} />

              {/* Insufficient strata warning */}
              <InsufficientWarning strata={data.insufficient_strata} />

              {/* Stratum heatmap */}
              <StratumHeatmap data={data.by_stratum} />

              {/* Queue health + reviewer progress side by side */}
              <div className="grid md:grid-cols-2 gap-4">
                <QueueHealth data={data.queue_health} />
                <ReviewerProgress data={data.reviewer_progress} />
              </div>

              {/* Category heatmap */}
              <CategoryHeatmap data={data.by_category} />

              <div className="text-xs text-text-muted text-right">
                Generated{" "}
                {new Date(data.generated_at).toLocaleTimeString()}
              </div>
            </>
          )}
        </div>
      </details>
    </div>
  );
}
