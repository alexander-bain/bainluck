"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { FUN_CHOICE, FUN_SURFACE } from "@/components/admin/FunChoice";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminErrorStatus, adminErrorSummary } from "@/lib/adminHealthStatus";
import {
  OTHER_GRADING_PROBE_TIMEOUT_MS,
  loadWaitingAdminGradingRows,
  type OtherGradingRow,
} from "@/lib/ranking/otherGradingInbox373";
import {
  GRADER_NAME_STORAGE_KEY,
  batchesPath,
  type InboxSlot,
} from "@/lib/ranking/unifiedLabelSession";
import { resolveWhoIsGrading } from "@/lib/ranking/whoIsGrading";
import { sanitizeSearchEvalItems, type SearchEvalBatchResponse } from "@/lib/searchEval";
import PageHeader from "@/components/admin/PageHeader";
import PickResults from "@/components/admin/PickResults";

const KNOWN_LINK_META: Record<string, { title: string; href: string }> = {
  morning: { title: "Morning card grade", href: "/grade?morning=1" },
  pair: { title: "Side-by-side pairs", href: "/grade/pair" },
  groupings: { title: "Groupings", href: "/grade/groupings" },
  scout: { title: "Scout", href: "/grade/scout" },
  "sets-v2": { title: "Sets blind 40", href: "/grade/sets-v2" },
  "size-pairs": { title: "Size pairs", href: "/grade/size-pairs" },
  searches: { title: "Searches", href: "/grade/search" },
};

interface LabelBatchRow {
  batch_id: string;
  title?: string;
  total_items?: number;
  completed_count?: number;
  record_only?: boolean;
  start_here?: boolean;
  surface?: string | null;
  unavailable_reason?: string | null;
}

interface LabelBatchesAnswer {
  batches?: LabelBatchRow[];
  inbox_order?: InboxSlot[];
}

function YourGradingQueue() {
  const { secret, mode, accessLevel, email, displayName } = useAdminAuth();
  const isOwner = accessLevel === "owner";
  const isAdminOrOwner = accessLevel === "admin" || isOwner;
  const isAccountLabeler = mode === "account";
  const canCompare = isAccountLabeler && isOwner;
  const canReviewDiscover = isAccountLabeler && isOwner && Boolean(secret);

  const [searchEvalCounts, setSearchEvalCounts] = useState<{
    total: number;
    graded: number;
    held: number;
  } | null>(null);
  const [searchEvalSettled, setSearchEvalSettled] = useState(
    () => !(isOwner && Boolean(secret)),
  );
  const [searchEvalFailed, setSearchEvalFailed] = useState(false);

  const [otherGradingRows, setOtherGradingRows] = useState<OtherGradingRow[]>([]);
  const [otherGradingSettled, setOtherGradingSettled] = useState(
    () => !(isAdminOrOwner && Boolean(secret)),
  );
  const [otherGradingFailedCount, setOtherGradingFailedCount] = useState(0);

  useEffect(() => {
    if (!isOwner || !secret) {
      setSearchEvalCounts(null);
      setSearchEvalFailed(false);
      setSearchEvalSettled(true);
      return;
    }
    let cancelled = false;
    let settled = false;
    setSearchEvalSettled(false);
    setSearchEvalFailed(false);
    const timer = setTimeout(() => {
      if (cancelled || settled) return;
      settled = true;
      setSearchEvalFailed(true);
      setSearchEvalSettled(true);
    }, OTHER_GRADING_PROBE_TIMEOUT_MS);

    adminFetchJSON<SearchEvalBatchResponse>("/api/admin/ranking/search-eval", secret)
      .then((res) => {
        if (cancelled || settled) return;
        settled = true;
        clearTimeout(timer);
        if (
          Number.isSafeInteger(res?.total) &&
          res.total > 0 &&
          Number.isSafeInteger(res.graded) &&
          res.graded >= 0 &&
          res.graded <= res.total
        ) {
          const { items, refusedQueryCount } = sanitizeSearchEvalItems(res.items);
          const held =
            refusedQueryCount +
            items.filter((item) => !item.cards.length && (item.refusedCardCount ?? 0) > 0).length;
          setSearchEvalCounts({ total: res.total, graded: res.graded, held });
        } else {
          setSearchEvalCounts(null);
        }
        setSearchEvalSettled(true);
      })
      .catch(() => {
        if (cancelled || settled) return;
        settled = true;
        clearTimeout(timer);
        setSearchEvalCounts(null);
        setSearchEvalFailed(true);
        setSearchEvalSettled(true);
      });
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [isOwner, secret]);

  useEffect(() => {
    if (!isAdminOrOwner || !secret) {
      setOtherGradingRows([]);
      setOtherGradingFailedCount(0);
      setOtherGradingSettled(true);
      return;
    }
    let cancelled = false;
    setOtherGradingSettled(false);
    setOtherGradingFailedCount(0);
    let storedName = "";
    try {
      storedName = localStorage.getItem(GRADER_NAME_STORAGE_KEY) || "";
    } catch {
      storedName = "";
    }
    const probeName = resolveWhoIsGrading({
      mode,
      displayName,
      email,
      storedName,
      fallbackName: "Helper",
    });
    void loadWaitingAdminGradingRows(secret, accessLevel, probeName, undefined, {
      mode,
      accessLevel,
      email,
    }).then((res) => {
      if (cancelled) return;
      setOtherGradingRows(res.rows);
      setOtherGradingFailedCount(res.failedCount);
      setOtherGradingSettled(true);
    });
    return () => {
      cancelled = true;
    };
  }, [isAdminOrOwner, accessLevel, secret, mode, displayName, email]);

  const searchHeld = isOwner ? searchEvalCounts?.held ?? 0 : 0;
  const searchRemaining =
    isOwner && searchEvalCounts
      ? Math.max(0, searchEvalCounts.total - searchEvalCounts.graded - searchHeld)
      : null;
  const links = otherGradingRows.map(({ id, remaining }) => ({ id, remaining }));
  if (searchRemaining !== null && (searchRemaining > 0 || searchHeld === 0)) {
    links.push({ id: "searches", remaining: searchRemaining });
  }
  const query = new URLSearchParams();
  const waitingLinks = links.filter((row) => row.remaining !== 0).map((row) => row.id);
  const finishedLinks = links.filter((row) => row.remaining === 0).map((row) => row.id);
  if (canCompare) query.set("fun_compare", "1");
  if (waitingLinks.length) query.set("waiting_links", waitingLinks.join(","));
  if (finishedLinks.length) query.set("finished_links", finishedLinks.join(","));
  const listPath =
    batchesPath(isAccountLabeler) + (isAccountLabeler && query.size ? `&${query}` : "");
  const linksReady = otherGradingSettled && searchEvalSettled;

  const { data, error, isLoading } = useSWR<LabelBatchesAnswer>(
    secret && linksReady ? ["your-grading-queue", secret, listPath] : null,
    () => adminFetchJSON<LabelBatchesAnswer>(listPath, secret),
  );

  const listedBatches = (data?.batches ?? []).filter(
    (b) =>
      b &&
      typeof b.batch_id === "string" &&
      typeof b.total_items === "number" &&
      (b.total_items > 0 || (b.batch_id === FUN_CHOICE && Boolean(b.unavailable_reason))) &&
      (b.batch_id === FUN_CHOICE ? canCompare && b.surface === FUN_SURFACE : b.surface !== FUN_SURFACE),
  );
  const heldComparison = listedBatches.find(
    (b) => b.batch_id === FUN_CHOICE && Boolean(b.unavailable_reason),
  );
  const batches = listedBatches.filter((b) => b !== heldComparison && !b.unavailable_reason);
  const inboxOrder = Array.isArray(data?.inbox_order) ? data.inbox_order : undefined;
  const isSecondary = (id: string) =>
    canCompare &&
    Boolean(inboxOrder) &&
    (id === "label-game-cards-v1" ||
      id === "label-outside-test-100-v1" ||
      id.startsWith("label-triage-daily-"));

  const byId = new Map(batches.map((b) => [b.batch_id, b]));
  const otherById = new Map(otherGradingRows.map((row) => [row.id, row]));
  const remaining = new Map<string, number>();
  for (const row of links) {
    if (typeof row.remaining === "number") {
      remaining.set(row.id, Math.max(0, row.remaining));
    }
  }
  for (const b of batches) {
    remaining.set(b.batch_id, Math.max(0, (b.total_items ?? 0) - (b.completed_count ?? 0)));
  }
  const discoverSlot = canReviewDiscover
    ? inboxOrder?.find((slot) => slot.id === "discover")
    : undefined;
  if (discoverSlot?.title && typeof discoverSlot.finished === "boolean") {
    remaining.set("discover", discoverSlot.finished ? 0 : 1);
  }
  for (const slot of inboxOrder ?? []) {
    if (
      !byId.has(slot.id) &&
      slot.id !== "discover" &&
      !slot.record_only &&
      KNOWN_LINK_META[slot.id] &&
      !remaining.has(slot.id) &&
      (slot.start_here || slot.finished === false)
    ) {
      remaining.set(slot.id, 1);
    }
  }
  const order: Array<Pick<InboxSlot, "id" | "title" | "finished"> & { record_only?: boolean; start_here?: boolean }> =
    inboxOrder ?? [
      ...batches.map((b) => ({
        id: b.batch_id,
        record_only: b.record_only,
        start_here: b.start_here,
      })),
      ...links.map((row) => ({
        id: row.id,
        record_only: false,
        start_here: false,
      })),
    ];
  const visible = order.filter((slot) => remaining.has(slot.id));
  const unfinished = visible.filter(
    (slot) => !slot.record_only && (remaining.get(slot.id) ?? 0) !== 0,
  );
  const waitingRows = unfinished.filter((slot) => !isSecondary(slot.id));
  const optionalRows = unfinished.filter((slot) => isSecondary(slot.id));
  const probeFailures = otherGradingFailedCount + (searchEvalFailed ? 1 : 0);
  const queueChecking = !linksReady || isLoading;

  const statusText =
    waitingRows.length > 0
      ? waitingRows.length === 1
        ? byId.has(waitingRows[0].id)
          ? "1 batch waiting"
          : "1 review waiting"
        : waitingRows.every((slot) => byId.has(slot.id))
          ? `${waitingRows.length} batches waiting`
          : `${waitingRows.length} reviews waiting`
      : heldComparison
        ? "Comparison set unavailable"
        : probeFailures > 0
          ? "Check grading inbox"
          : "All caught up";

  return (
    <section
      aria-label="Your grading queue"
      data-testid="your-grading-queue"
      className="rounded-xl border border-surface-border bg-surface-card p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold text-text-primary">Your grading queue</h2>
        {!queueChecking && !error && (
          <span className="text-xs font-medium text-text-secondary">
            {statusText}
          </span>
        )}
      </div>

      {queueChecking && <p className="text-sm text-text-muted">Checking your assigned batches…</p>}
      {error && !data && (
        <p role="alert" className="text-sm text-accent-danger">
          Could not check your grading queue. {adminErrorSummary(error)}
        </p>
      )}

      {!queueChecking && data && waitingRows.length === 0 && (
        <p className="text-sm text-text-secondary-strong">
          {heldComparison
            ? "We couldn’t restore today’s comparisons. Open the grading inbox to try again."
            : probeFailures > 0
              ? `Assigned batches are caught up. Couldn’t check ${probeFailures} other review ${probeFailures === 1 ? "screen" : "screens"} — open the grading inbox to verify.`
              : optionalRows.length > 0
                ? "You’re caught up. Extra grading is optional."
                : "You’re all caught up — no assigned batches or reviews waiting on you."}
        </p>
      )}

      {!queueChecking && waitingRows.length > 0 && (
        <ul className="divide-y divide-surface-border rounded-lg border border-surface-border bg-surface-elevated">
          {waitingRows.map((slot) => {
            if (slot.id === "discover") {
              if (!discoverSlot?.title) return null;
              return (
                <li
                  key="discover"
                  className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-text-primary truncate">
                      {discoverSlot.title}
                    </p>
                    <p className="text-xs text-text-secondary">
                      Open in grading inbox
                    </p>
                  </div>
                  <Link
                    href="/grade/label"
                    className="inline-flex min-h-[36px] shrink-0 items-center rounded-lg bg-accent-brand/10 px-3 text-xs font-semibold text-kit-accent hover:bg-surface-card transition-colors"
                  >
                    Grade now
                  </Link>
                </li>
              );
            }
            const batch = byId.get(slot.id);
            if (batch) {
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
            }
            const otherRow = otherById.get(slot.id);
            const fallbackMeta = KNOWN_LINK_META[slot.id];
            const title = otherRow?.title ?? fallbackMeta?.title ?? slot.id;
            const href = otherRow?.href ?? fallbackMeta?.href ?? "/grade/label";
            const sub =
              slot.id === "searches" && searchRemaining !== null
                ? `${searchRemaining} left`
                : otherRow?.badge ?? "Waiting in grading";
            return (
              <li
                key={slot.id}
                className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5"
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium text-text-primary truncate">
                    {title}
                  </p>
                  <p className="text-xs text-text-secondary">
                    {sub}
                  </p>
                </div>
                <Link
                  href={href}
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
        {isOwner && (
          <Link
            href="/admin/access"
            className="inline-flex min-h-[36px] items-center rounded-lg border border-surface-border bg-surface-elevated px-3 text-xs font-medium text-text-primary hover:bg-surface-card transition-colors"
          >
            Invite Friends &amp; Family
          </Link>
        )}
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
