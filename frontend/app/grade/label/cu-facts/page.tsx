"use client";

/**
 * Mobile-first 1-tap Market Understanding two-person fact-labeling round (#13900).
 *
 * Reachable from `/grade/label` via `CuFactLabelCard`. Reuses the existing
 * `/api/admin/cu-labeling/*` endpoints and `cu_fact_labels` table with blind
 * peer isolation, Back/undo revision support, and zero new migrations.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { adminFetchJSON } from "@/lib/adminFetch";
import { resolveWhoIsGrading } from "@/lib/ranking/whoIsGrading";
import {
  buildCuLabelPayload,
  buildInitialDraft,
  draftCompletionMissing,
  emptyDraft,
  plainGeoLabel,
  plainStructureLabel,
  plainVocabLabel,
  type CuFactDraft,
  type CuFactHistoryEntry,
  type CuFactQueueItem,
  type CuFactQueueResponse,
  type CuFactRole,
  type CuFactScope,
  type CuFactSplit,
  type CuFactStructure,
  type CuFactVerdict,
} from "../cuFactsModel";

const DEFAULT_MEASURES = [
  "event_count",
  "result",
  "election_result",
  "asset_price",
  "goals",
  "points",
  "wins",
  "none_of_these",
];
const DEFAULT_COMPARATORS = ["eq", "gt", "gte", "lt", "lte", "ne", "range"];
const DEFAULT_HORIZONS = [
  "annual",
  "daily",
  "intraday",
  "monthly",
  "multi_year",
  "open_ended",
  "quarterly",
  "weekly",
];

const VERDICT_OPTIONS: ReadonlyArray<{ value: CuFactVerdict; label: string }> = [
  { value: "right", label: "Right" },
  { value: "wrong", label: "Wrong" },
  { value: "abstain", label: "Abstain" },
];

const FACT_SLOTS: ReadonlyArray<{
  key: keyof CuFactDraft["factVerdicts"];
  label: string;
}> = [
  { key: "subject", label: "Who / what" },
  { key: "measure", label: "Measure" },
  { key: "window", label: "Window" },
  { key: "threshold", label: "Threshold" },
];

function hasSavedServerLabel(item: CuFactQueueItem): boolean {
  const own = item.own_label;
  return Boolean(
    own && (own.subjects_answer || own.geography_answer || own.stakes != null),
  );
}

function hasAnswerChanged(
  prior: CuFactQueueItem["own_label"],
  nextBody: Record<string, unknown>,
): boolean {
  if (!prior) return false;
  const keys = [
    "subjects_answer",
    "event_date_answer",
    "no_single_day",
    "geography_answer",
    "structure_answer",
    "claim_frame",
    "stakes",
    "breadth",
  ] as const;
  return keys.some(
    (k) => JSON.stringify(prior[k] ?? null) !== JSON.stringify(nextBody[k] ?? null),
  );
}

function Chip({
  active,
  onClick,
  children,
  testId,
  disabled,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
  testId?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      data-testid={testId}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
      className={`min-h-[44px] rounded-lg border px-3 py-2 text-xs font-semibold transition-colors disabled:opacity-50 ${
        active
          ? "border-accent-brand bg-accent-brand/10 text-text-primary"
          : "border-surface-border bg-surface-deep text-text-secondary-strong hover:bg-surface-elevated"
      }`}
    >
      {children}
    </button>
  );
}

export default function CuFactsLabelPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  return (
    <AdminAuthProvider minLevel="admin" allowSecretFallback={false}>
      <CuFactsSession />
    </AdminAuthProvider>
  );
}

function CuFactsSession() {
  const { secret, mode, accessLevel, email, displayName } = useAdminAuth();
  const rater = resolveWhoIsGrading({
    mode,
    displayName,
    email,
    fallbackName: "Reviewer",
  });

  const [split, setSplit] = useState<CuFactSplit>("sealed");
  const [role, setRole] = useState<CuFactRole>("helper");
  const [scope, setScope] = useState<CuFactScope>("shared_100");
  const [queueData, setQueueData] = useState<CuFactQueueResponse | null>(null);
  const [queue, setQueue] = useState<CuFactQueueItem[]>([]);
  const [index, setIndex] = useState(0);
  const [draft, setDraft] = useState<CuFactDraft>(emptyDraft);
  const [history, setHistory] = useState<CuFactHistoryEntry[]>([]);
  const [savedDraftsByMarket, setSavedDraftsByMarket] = useState<Record<number, CuFactDraft>>({});
  const [completedMarketIds, setCompletedMarketIds] = useState<number[]>([]);
  const [priorCompletedCount, setPriorCompletedCount] = useState(0);
  const [unsureMarketIds, setUnsureMarketIds] = useState<number[]>([]);
  const [priorUnsureCount, setPriorUnsureCount] = useState(0);
  const [revisedMarketIds, setRevisedMarketIds] = useState<number[]>([]);
  const [priorRevisedCount, setPriorRevisedCount] = useState(0);
  const [summaryUnavailable, setSummaryUnavailable] = useState(false);
  const [retryingSummary, setRetryingSummary] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [showClaimFields, setShowClaimFields] = useState(false);
  const [includeCompleted, setIncludeCompleted] = useState(false);

  const loadQueue = useCallback(async () => {
    if (!secret || !rater) return;
    setLoading(true);
    setLoadError(null);
    setFormError(null);
    setNotice(null);
    try {
      const params = new URLSearchParams({
        split,
        role,
        scope,
        rater,
      });
      if (includeCompleted) params.set("include_completed", "true");
      const res = await adminFetchJSON<CuFactQueueResponse>(
        `/api/admin/cu-labeling/queue?${params}`,
        secret,
      );
      setQueueData(res);
      const nextItems = Array.isArray(res.items) ? res.items : [];
      const initialCompletedIds =
        (res.completed_by_rater ?? 0) > 0
          ? nextItems
              .filter((it) => hasSavedServerLabel(it) || Boolean(it.is_retry))
              .map((it) => it.market_id)
          : [];
      setCompletedMarketIds(initialCompletedIds);
      setPriorCompletedCount(
        Math.max(0, (res.completed_by_rater ?? 0) - initialCompletedIds.length),
      );
      const initialUnsureIds = nextItems
        .filter((it) => Boolean(it.own_label?.flagged_unsure))
        .map((it) => it.market_id);
      setUnsureMarketIds(initialUnsureIds);
      setPriorUnsureCount(
        Math.max(
          0,
          (res.own_revision_summary?.flagged_unsure_count ?? 0) - initialUnsureIds.length,
        ),
      );
      const initialRevisedIds = nextItems
        .filter((it) => (it.own_label?.revision_count ?? 0) > 0)
        .map((it) => it.market_id);
      setRevisedMarketIds(initialRevisedIds);
      setPriorRevisedCount(
        Math.max(
          0,
          (res.own_revision_summary?.cards_revised ?? 0) - initialRevisedIds.length,
        ),
      );
      setSavedDraftsByMarket({});
      setSummaryUnavailable(false);
      setQueue(nextItems);
      setIndex(0);
      setHistory([]);
      setDraft(nextItems[0] ? buildInitialDraft(nextItems[0]) : emptyDraft());
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Could not load fact-labeling queue.");
    } finally {
      setLoading(false);
    }
  }, [secret, rater, split, role, scope, includeCompleted]);

  useEffect(() => {
    void loadQueue();
  }, [loadQueue]);

  const currentItem = queue[index] ?? null;
  const totalInScope = queueData?.total_in_scope ?? queue.length;
  const completedCount = priorCompletedCount + completedMarketIds.length;
  const unsureCount = priorUnsureCount + unsureMarketIds.length;
  const revisedCount = priorRevisedCount + revisedMarketIds.length;
  const measureChoices =
    queueData?.claim_vocabulary?.measures?.length
      ? queueData.claim_vocabulary.measures
      : DEFAULT_MEASURES;
  const comparatorChoices =
    queueData?.claim_vocabulary?.comparators?.length
      ? queueData.claim_vocabulary.comparators
      : DEFAULT_COMPARATORS;
  const horizonChoices =
    queueData?.claim_vocabulary?.horizon_kinds?.length
      ? queueData.claim_vocabulary.horizon_kinds
      : DEFAULT_HORIZONS;

  const toggleSubject = (name: string) => {
    setFormError(null);
    setDraft((prev) => {
      const exists = prev.selectedSubjects.includes(name);
      const nextNames = exists
        ? prev.selectedSubjects.filter((n) => n !== name)
        : [...prev.selectedSubjects, name];
      return {
        ...prev,
        subjectMode: nextNames.length > 0 ? "candidate" : null,
        selectedSubjects: nextNames,
      };
    });
  };

  const reconcileRetrySummary = useCallback(
    async (
      completedIds: number[],
      unsureIds: number[],
      revisedIds: number[],
      queueLength: number,
    ): Promise<boolean> => {
      if (!secret || !rater) return false;
      try {
        const params = new URLSearchParams({ split, role, scope, rater });
        const freshQueue = await adminFetchJSON<CuFactQueueResponse>(
          `/api/admin/cu-labeling/queue?${params}`,
          secret,
        );
        const reconciledCompleted =
          typeof freshQueue?.completed_by_rater === "number"
            ? freshQueue.completed_by_rater
            : priorCompletedCount + completedIds.length;
        const reconciledUnsure =
          freshQueue?.own_revision_summary?.flagged_unsure_count ??
          priorUnsureCount + unsureIds.length;
        const reconciledRevised =
          freshQueue?.own_revision_summary?.cards_revised ??
          priorRevisedCount + revisedIds.length;
        setPriorCompletedCount(Math.max(0, reconciledCompleted - completedIds.length));
        setPriorUnsureCount(Math.max(0, reconciledUnsure - unsureIds.length));
        setPriorRevisedCount(Math.max(0, reconciledRevised - revisedIds.length));
        setQueueData((prev) =>
          prev
            ? {
                ...prev,
                completed_by_rater: reconciledCompleted,
                remaining: Math.max(0, (prev.total_in_scope ?? queueLength) - reconciledCompleted),
                own_revision_summary: {
                  total_finished: reconciledCompleted,
                  flagged_unsure_count: reconciledUnsure,
                  cards_revised: reconciledRevised,
                  answers_changed:
                    freshQueue?.own_revision_summary?.answers_changed ??
                    prev.own_revision_summary?.answers_changed ??
                    0,
                },
              }
            : prev,
        );
        setSummaryUnavailable(false);
        return true;
      } catch {
        setSummaryUnavailable(true);
        return false;
      }
    },
    [secret, rater, split, role, scope, priorCompletedCount, priorUnsureCount, priorRevisedCount],
  );

  const handleRetrySummaryRefresh = async () => {
    if (retryingSummary) return;
    setRetryingSummary(true);
    try {
      await reconcileRetrySummary(
        completedMarketIds,
        unsureMarketIds,
        revisedMarketIds,
        queue.length,
      );
    } finally {
      setRetryingSummary(false);
    }
  };

  const handleReviewCompleted = () => {
    if (includeCompleted) {
      void loadQueue();
    } else {
      setIncludeCompleted(true);
    }
  };

  const handleBack = () => {
    if (saving || history.length === 0) return;
    const prevEntry = history[history.length - 1];
    setHistory((h) => h.slice(0, -1));
    setFormError(null);
    setNotice("Restored previous card — tap Save & next to revise.");
    setQueue((items) => {
      const existingIdx = items.findIndex((it) => it.market_id === prevEntry.marketId);
      if (existingIdx >= 0) {
        setIndex(existingIdx);
        return items;
      }
      setIndex(0);
      return [prevEntry.item, ...items];
    });
    setDraft(savedDraftsByMarket[prevEntry.marketId] ?? prevEntry.draft);
  };

  const handleSaveAndNext = async () => {
    if (!currentItem || !secret || saving) return;
    const missing = draftCompletionMissing(draft);
    if (missing.length > 0) {
      setFormError(`Choose: ${missing.join(", ")}.`);
      return;
    }
    setSaving(true);
    setFormError(null);
    setNotice(null);
    const alreadyCompleted =
      completedMarketIds.includes(currentItem.market_id) ||
      hasSavedServerLabel(currentItem) ||
      Boolean(currentItem.is_retry);
    const body = buildCuLabelPayload({
      split,
      role,
      rater,
      marketId: currentItem.market_id,
      draft,
    });
    try {
      const saveRes = await adminFetchJSON<{
        saved?: boolean;
        label?: CuFactQueueItem["own_label"];
      }>("/api/admin/cu-labeling/label", secret, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const savedLabel = saveRes?.label ?? (body as CuFactQueueItem["own_label"]);
      const updatedItem: CuFactQueueItem = {
        ...currentItem,
        own_label: savedLabel,
      };
      const nextQueue = queue.map((it) =>
        it.market_id === currentItem.market_id ? updatedItem : it,
      );
      const nextSavedDrafts: Record<number, CuFactDraft> = {
        ...savedDraftsByMarket,
        [currentItem.market_id]: draft,
      };
      const nextCompletedIds = alreadyCompleted
        ? completedMarketIds
        : [...completedMarketIds, currentItem.market_id];
      const nextCompletedTotal = priorCompletedCount + nextCompletedIds.length;
      const nextIsUnsure =
        typeof saveRes?.label?.flagged_unsure === "boolean"
          ? saveRes.label.flagged_unsure
          : Boolean(body.flagged_unsure);
      const nextUnsureIds = nextIsUnsure
        ? unsureMarketIds.includes(currentItem.market_id)
          ? unsureMarketIds
          : [...unsureMarketIds, currentItem.market_id]
        : unsureMarketIds.filter((id) => id !== currentItem.market_id);
      const nextUnsureTotal = priorUnsureCount + nextUnsureIds.length;
      const nextIsRevised =
        typeof saveRes?.label?.revision_count === "number"
          ? saveRes.label.revision_count > 0
          : revisedMarketIds.includes(currentItem.market_id) ||
            (alreadyCompleted &&
              (Boolean(currentItem.is_retry) ||
                hasAnswerChanged(currentItem.own_label, body)));
      const nextRevisedIds = nextIsRevised
        ? revisedMarketIds.includes(currentItem.market_id)
          ? revisedMarketIds
          : [...revisedMarketIds, currentItem.market_id]
        : revisedMarketIds.filter((id) => id !== currentItem.market_id);
      const nextRevisedTotal = priorRevisedCount + nextRevisedIds.length;
      let reconciledOk = true;
      if (currentItem.is_retry) {
        reconciledOk = await reconcileRetrySummary(
          nextCompletedIds,
          nextUnsureIds,
          nextRevisedIds,
          nextQueue.length,
        );
      }
      const entry: CuFactHistoryEntry = {
        marketId: currentItem.market_id,
        item: updatedItem,
        draft,
        savedAt: new Date().toISOString(),
        revised: alreadyCompleted,
      };
      setQueue(nextQueue);
      setSavedDraftsByMarket(nextSavedDrafts);
      setCompletedMarketIds(nextCompletedIds);
      setUnsureMarketIds(nextUnsureIds);
      setRevisedMarketIds(nextRevisedIds);
      setHistory((prev) => [...prev, entry]);
      setNotice(alreadyCompleted ? "Revised." : "Saved.");
      const nextIdx = index + 1;
      if (!currentItem.is_retry) {
        setSummaryUnavailable(false);
        setQueueData((prev) =>
          prev
            ? {
                ...prev,
                completed_by_rater: nextCompletedTotal,
                remaining: Math.max(
                  0,
                  (prev.total_in_scope ?? nextQueue.length) - nextCompletedTotal,
                ),
                own_revision_summary: {
                  total_finished: nextCompletedTotal,
                  flagged_unsure_count: nextUnsureTotal,
                  cards_revised: nextRevisedTotal,
                  answers_changed: prev.own_revision_summary?.answers_changed ?? 0,
                },
              }
            : prev,
        );
      } else if (!reconciledOk) {
        setSummaryUnavailable(true);
      }
      if (nextIdx < nextQueue.length) {
        const nextItem = nextQueue[nextIdx];
        setIndex(nextIdx);
        setDraft(nextSavedDrafts[nextItem.market_id] ?? buildInitialDraft(nextItem));
      } else {
        setIndex(nextQueue.length);
        setDraft(emptyDraft());
      }
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : "Could not save your answer right now.",
      );
    } finally {
      setSaving(false);
    }
  };

  if (accessLevel !== "admin" && accessLevel !== "owner") {
    return (
      <PageFrame>
        <p role="alert" className="text-sm text-text-primary">
          Admin or owner access is required for Market Understanding fact labeling.
        </p>
      </PageFrame>
    );
  }

  return (
    <PageFrame>
      <div className="rounded-xl border border-surface-border bg-surface-card p-4 sm:p-5 shadow-sm space-y-4">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <Link
              href="/grade/label"
              className="inline-flex min-h-[36px] items-center text-xs font-semibold text-accent-brand hover:underline"
            >
              ← Back to inbox
            </Link>
            <h1 className="text-xl font-semibold text-text-primary">
              Market understanding facts
            </h1>
            <p className="mt-0.5 text-xs text-text-secondary-strong">
              Signed in as <strong className="font-semibold text-text-primary">{rater}</strong>
              {" · "}
              {summaryUnavailable ? "Totals unavailable" : `${completedCount} of ${totalInScope} done`}
            </p>
          </div>
          <span
            data-testid="cu-blind-badge"
            className="shrink-0 rounded-full border border-surface-border bg-surface-elevated px-2.5 py-1 text-[11px] font-semibold text-text-secondary-strong"
          >
            Blind: peer hidden
          </span>
        </div>

        {/* Compact role & set switchers */}
        <div className="flex flex-wrap gap-2">
          <div className="inline-flex rounded-lg border border-surface-border bg-surface-deep p-0.5">
            {(
              [
                ["helper", "Fact grader"],
                ["primary", "Owner taste"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                data-testid={`cu-role-${val}`}
                onClick={() => setRole(val)}
                className={`min-h-[36px] rounded-md px-2.5 text-xs font-semibold ${
                  role === val
                    ? "bg-surface-card text-text-primary shadow-sm"
                    : "text-text-secondary-strong"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="inline-flex rounded-lg border border-surface-border bg-surface-deep p-0.5">
            {(
              [
                ["sealed", "shared_100", "Sealed 100"],
                ["sealed", "all", "All 300"],
                ["practice", "all", "Practice"],
              ] as const
            ).map(([sVal, scVal, label]) => {
              const active = split === sVal && scope === scVal;
              return (
                <button
                  key={`${sVal}-${scVal}`}
                  type="button"
                  data-testid={`cu-set-${sVal}-${scVal}`}
                  onClick={() => {
                    setIncludeCompleted(false);
                    setSplit(sVal);
                    setScope(scVal);
                  }}
                  className={`min-h-[36px] rounded-md px-2.5 text-xs font-semibold ${
                    active
                      ? "bg-surface-card text-text-primary shadow-sm"
                      : "text-text-secondary-strong"
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        {notice && (
          <p
            role="status"
            data-testid="cu-facts-notice"
            className="rounded-lg border border-accent-brand/40 bg-accent-brand/10 px-3 py-2 text-xs font-medium text-text-primary"
          >
            {notice}
          </p>
        )}

        {loading && (
          <p className="py-6 text-sm text-text-secondary-strong">Loading market cards…</p>
        )}

        {!loading && loadError && (
          <div
            role="alert"
            className="rounded-lg border border-accent-danger/40 bg-surface-elevated p-3 text-xs text-accent-danger space-y-2"
          >
            <p>{loadError}</p>
            <button
              type="button"
              onClick={() => void loadQueue()}
              className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 font-semibold text-accent-brand"
            >
              Try again
            </button>
          </div>
        )}

        {!loading && !loadError && queueData && !queueData.dataset_file_present && (
          <p
            role="status"
            data-testid="cu-dataset-missing"
            className="rounded-lg border border-surface-border bg-surface-deep p-3 text-xs text-text-secondary-strong"
          >
            {queueData.dataset_file_missing_message ||
              "The frozen market file is not loaded on this server yet."}
          </p>
        )}

        {!loading && !loadError && queueData?.sealed_locked && (
          <div
            data-testid="cu-sealed-locked"
            className="rounded-lg border border-surface-border bg-surface-elevated p-4 space-y-2"
          >
            <p className="text-sm font-semibold text-text-primary">
              Pass the 10-card practice round first
            </p>
            <p className="text-xs text-text-secondary-strong">
              Score at least 8 of 10 right on practice to unlock the sealed set.
            </p>
            <button
              type="button"
              data-testid="cu-start-practice-btn"
              onClick={() => {
                setSplit("practice");
                setScope("all");
              }}
              className="min-h-[44px] rounded-lg bg-accent-brand px-4 text-xs font-semibold text-text-inverse"
            >
              Start practice round
            </button>
          </div>
        )}

        {!loading &&
          !loadError &&
          queueData?.dataset_file_present &&
          !queueData.sealed_locked &&
          !currentItem && (
            <div
              data-testid="cu-facts-summary"
              className="rounded-lg border border-surface-border bg-surface-elevated p-4 space-y-3"
            >
              <p className="text-base font-semibold text-text-primary">
                All caught up for this set
              </p>
              <div className="grid grid-cols-3 gap-2 text-center">
                <div className="rounded-lg border border-surface-border bg-surface-card p-2">
                  <div
                    data-testid="cu-summary-finished"
                    className="text-lg font-bold tabular-nums text-text-primary"
                  >
                    {summaryUnavailable ? "—" : completedCount}
                  </div>
                  <div className="text-[11px] text-text-secondary-strong">Finished</div>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2">
                  <div
                    data-testid="cu-summary-unsure"
                    className="text-lg font-bold tabular-nums text-text-primary"
                  >
                    {summaryUnavailable ? "—" : unsureCount}
                  </div>
                  <div className="text-[11px] text-text-secondary-strong">Unsure</div>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2">
                  <div
                    data-testid="cu-summary-revised"
                    className="text-lg font-bold tabular-nums text-text-primary"
                  >
                    {summaryUnavailable ? "—" : revisedCount}
                  </div>
                  <div className="text-[11px] text-text-secondary-strong">Revised</div>
                </div>
              </div>
              {summaryUnavailable && (
                <div
                  role="alert"
                  data-testid="cu-summary-unavailable"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-accent-danger/40 bg-surface-card px-3 py-2 text-xs text-text-primary"
                >
                  <span>Saved. Totals could not refresh yet.</span>
                  <button
                    type="button"
                    data-testid="cu-summary-retry-refresh"
                    disabled={retryingSummary}
                    onClick={() => void handleRetrySummaryRefresh()}
                    className="min-h-[36px] rounded-md border border-surface-border bg-surface-elevated px-2.5 font-semibold text-accent-brand disabled:opacity-50"
                  >
                    {retryingSummary ? "Refreshing…" : "Retry totals"}
                  </button>
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                {history.length > 0 && (
                  <button
                    type="button"
                    data-testid="cu-facts-back-summary"
                    onClick={handleBack}
                    className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-semibold text-text-primary"
                  >
                    ← Back / undo last
                  </button>
                )}
                <button
                  type="button"
                  data-testid="cu-facts-review-completed"
                  onClick={handleReviewCompleted}
                  className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-semibold text-accent-brand"
                >
                  Review completed
                </button>
                <Link
                  href="/grade/label"
                  className="inline-flex min-h-[44px] items-center rounded-lg bg-accent-brand px-4 text-xs font-semibold text-text-inverse"
                >
                  Back to inbox
                </Link>
              </div>
            </div>
          )}

        {!loading && !loadError && !queueData?.sealed_locked && currentItem && (
          <div className="space-y-4" data-testid="cu-facts-card">
            {/* Market Card */}
            <div className="rounded-lg border border-surface-border bg-surface-elevated p-3.5 space-y-2">
              <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-wide text-text-secondary-strong">
                <span>
                  Card {index + 1} of {queue.length}
                </span>
                {currentItem.category && (
                  <span className="rounded border border-surface-border bg-surface-card px-1.5 py-0.5">
                    {currentItem.category}
                  </span>
                )}
                {currentItem.source && (
                  <span className="rounded border border-surface-border bg-surface-card px-1.5 py-0.5">
                    {currentItem.source}
                  </span>
                )}
              </div>
              <h2 className="text-base font-semibold leading-snug text-text-primary">
                {currentItem.title}
              </h2>
              {currentItem.pair_complete && (
                <p
                  data-testid="cu-pair-complete-note"
                  className="text-xs font-medium text-accent-brand"
                >
                  Both graders finished this card.
                </p>
              )}
              {(currentItem.rules_text ||
                (currentItem.outcome_names && currentItem.outcome_names.length > 0)) && (
                <details className="text-xs text-text-secondary-strong">
                  <summary className="min-h-[36px] cursor-pointer py-1.5 font-semibold text-accent-brand">
                    Rules & options
                  </summary>
                  <div className="mt-1 space-y-2">
                    {currentItem.outcome_names && currentItem.outcome_names.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {currentItem.outcome_names.slice(0, 8).map((name) => (
                          <span
                            key={name}
                            className="rounded border border-surface-border bg-surface-card px-2 py-0.5 text-[11px] text-text-primary"
                          >
                            {name}
                          </span>
                        ))}
                      </div>
                    )}
                    {currentItem.rules_text && (
                      <p className="leading-relaxed">{currentItem.rules_text}</p>
                    )}
                  </div>
                </details>
              )}
            </div>

            {/* 1. Who / What */}
            <fieldset className="space-y-2">
              <legend className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                1. Who or what is this about?
              </legend>
              <div className="flex flex-wrap gap-2">
                {currentItem.subject_candidates.map((cand) => (
                  <Chip
                    key={cand}
                    testId={`cu-subject-${cand}`}
                    active={
                      draft.subjectMode === "candidate" &&
                      draft.selectedSubjects.includes(cand)
                    }
                    onClick={() => toggleSubject(cand)}
                  >
                    {cand}
                  </Chip>
                ))}
                <Chip
                  testId="cu-subject-none"
                  active={draft.subjectMode === "none_of_these"}
                  onClick={() => {
                    setFormError(null);
                    setDraft((d) => ({
                      ...d,
                      subjectMode: "none_of_these",
                      selectedSubjects: [],
                    }));
                  }}
                >
                  None of these
                </Chip>
                <Chip
                  testId="cu-subject-not-sure"
                  active={draft.subjectMode === "not_sure"}
                  onClick={() => {
                    setFormError(null);
                    setDraft((d) => ({
                      ...d,
                      subjectMode: "not_sure",
                      selectedSubjects: [],
                    }));
                  }}
                >
                  Not sure
                </Chip>
              </div>
            </fieldset>

            {/* 2. Event Day / Window */}
            <fieldset className="space-y-2">
              <legend className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                2. Event day or window
              </legend>
              <div className="flex flex-wrap gap-2">
                {currentItem.date_candidates.map((day) => (
                  <Chip
                    key={day}
                    testId={`cu-date-${day}`}
                    active={draft.dateMode === "date" && draft.eventDate === day}
                    onClick={() => {
                      setFormError(null);
                      setDraft((d) => ({ ...d, dateMode: "date", eventDate: day }));
                    }}
                  >
                    {day}
                  </Chip>
                ))}
                <Chip
                  testId="cu-date-no-single-day"
                  active={draft.dateMode === "no_single_day"}
                  onClick={() => {
                    setFormError(null);
                    setDraft((d) => ({ ...d, dateMode: "no_single_day", eventDate: "" }));
                  }}
                >
                  No single day
                </Chip>
                <Chip
                  testId="cu-date-cannot-tell"
                  active={draft.dateMode === "cannot_tell"}
                  onClick={() => {
                    setFormError(null);
                    setDraft((d) => ({ ...d, dateMode: "cannot_tell", eventDate: "" }));
                  }}
                >
                  Cannot tell
                </Chip>
              </div>
            </fieldset>

            {/* 3. Region */}
            <fieldset className="space-y-2">
              <legend className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                3. Region
              </legend>
              <div className="flex flex-wrap items-center gap-2">
                {(["us", "global", "local"] as const).map((geo) => (
                  <Chip
                    key={geo}
                    testId={`cu-geo-${geo}`}
                    active={draft.geography === geo}
                    onClick={() => {
                      setFormError(null);
                      setDraft((d) => ({ ...d, geography: geo, countryCode: "" }));
                    }}
                  >
                    {plainGeoLabel(geo)}
                  </Chip>
                ))}
                <input
                  aria-label="Country code"
                  placeholder="Country (e.g. GB)"
                  maxLength={2}
                  value={draft.countryCode}
                  onChange={(e) => {
                    const code = e.target.value.toUpperCase();
                    setDraft((d) => ({
                      ...d,
                      geography: code ? "country" : "",
                      countryCode: code,
                    }));
                  }}
                  className="min-h-[44px] w-32 rounded-lg border border-surface-border bg-surface-deep px-2.5 text-xs text-text-primary"
                />
              </div>
            </fieldset>

            {/* 4. Structure */}
            <fieldset className="space-y-2">
              <legend className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                4. Shape
              </legend>
              <div className="flex flex-wrap gap-2">
                {(["neither", "ladder", "dated_bucket"] as CuFactStructure[]).map((st) => (
                  <Chip
                    key={st}
                    testId={`cu-structure-${st}`}
                    active={draft.structure === st}
                    onClick={() => setDraft((d) => ({ ...d, structure: st }))}
                  >
                    {plainStructureLabel(st)}
                  </Chip>
                ))}
              </div>
            </fieldset>

            {/* 5. Quick Right / Wrong / Abstain fact checks + optional claim fields */}
            <div className="rounded-lg border border-surface-border bg-surface-deep p-3 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                  5. Fact check (right / wrong / abstain)
                </span>
                <button
                  type="button"
                  onClick={() => setShowClaimFields((open) => !open)}
                  className="min-h-[36px] text-xs font-semibold text-accent-brand"
                >
                  {showClaimFields ? "Hide claim fields" : "Edit claim"}
                </button>
              </div>
              <div className="space-y-2">
                {FACT_SLOTS.map((slot) => (
                  <div
                    key={slot.key}
                    className="flex flex-wrap items-center justify-between gap-2"
                  >
                    <span className="text-xs font-medium text-text-primary">
                      {slot.label}
                    </span>
                    <div className="flex gap-1.5">
                      {VERDICT_OPTIONS.map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          data-testid={`cu-verdict-${slot.key}-${opt.value}`}
                          aria-pressed={draft.factVerdicts[slot.key] === opt.value}
                          onClick={() =>
                            setDraft((d) => ({
                              ...d,
                              factVerdicts: {
                                ...d.factVerdicts,
                                [slot.key]:
                                  d.factVerdicts[slot.key] === opt.value
                                    ? null
                                    : opt.value,
                              },
                            }))
                          }
                          className={`min-h-[36px] rounded-md border px-2.5 text-[11px] font-semibold ${
                            draft.factVerdicts[slot.key] === opt.value
                              ? "border-accent-brand bg-accent-brand/10 text-text-primary"
                              : "border-surface-border bg-surface-card text-text-secondary-strong"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>

              {showClaimFields && (
                <div className="space-y-3 border-t border-surface-border pt-3">
                  <div>
                    <div className="mb-1 text-[11px] font-semibold text-text-secondary-strong">
                      Measure
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {measureChoices.slice(0, 8).map((m) => (
                        <Chip
                          key={m}
                          active={draft.measure === m}
                          onClick={() =>
                            setDraft((d) => ({ ...d, measure: d.measure === m ? "" : m }))
                          }
                        >
                          {plainVocabLabel(m)}
                        </Chip>
                      ))}
                    </div>
                  </div>
                  <div>
                    <div className="mb-1 text-[11px] font-semibold text-text-secondary-strong">
                      Comparison
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {comparatorChoices.slice(0, 6).map((c) => (
                        <Chip
                          key={c}
                          active={draft.comparator === c}
                          onClick={() =>
                            setDraft((d) => ({
                              ...d,
                              comparator: d.comparator === c ? "" : c,
                            }))
                          }
                        >
                          {plainVocabLabel(c)}
                        </Chip>
                      ))}
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <input
                      aria-label="Threshold value"
                      placeholder="Threshold (e.g. 25)"
                      value={draft.thresholdValue}
                      onChange={(e) =>
                        setDraft((d) => ({ ...d, thresholdValue: e.target.value }))
                      }
                      className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-2.5 text-xs text-text-primary"
                    />
                    <input
                      aria-label="Unit"
                      placeholder="Unit (e.g. %)"
                      value={draft.thresholdUnit}
                      onChange={(e) =>
                        setDraft((d) => ({ ...d, thresholdUnit: e.target.value }))
                      }
                      className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-2.5 text-xs text-text-primary"
                    />
                  </div>
                  <div>
                    <div className="mb-1 text-[11px] font-semibold text-text-secondary-strong">
                      Window
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {horizonChoices.slice(0, 6).map((h) => (
                        <Chip
                          key={h}
                          active={draft.horizonKind === h}
                          onClick={() =>
                            setDraft((d) => ({
                              ...d,
                              horizonKind: d.horizonKind === h ? "" : h,
                            }))
                          }
                        >
                          {plainVocabLabel(h)}
                        </Chip>
                      ))}
                    </div>
                    <input
                      aria-label="Window date"
                      placeholder="Window date (YYYY-MM-DD)"
                      value={draft.windowDate}
                      onChange={(e) =>
                        setDraft((d) => ({ ...d, windowDate: e.target.value }))
                      }
                      className="mt-2 min-h-[44px] w-full rounded-lg border border-surface-border bg-surface-card px-2.5 text-xs text-text-primary"
                    />
                  </div>
                </div>
              )}
            </div>

            {/* 6. Stakes & Breadth (1-5, asked last) */}
            <div className="grid gap-3 sm:grid-cols-2">
              <fieldset className="space-y-1.5">
                <legend className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                  6. Stakes (1–5)
                </legend>
                <div className="flex gap-1.5">
                  {[1, 2, 3, 4, 5].map((n) => (
                    <Chip
                      key={n}
                      testId={`cu-stakes-${n}`}
                      active={draft.stakes === n}
                      onClick={() => {
                        setFormError(null);
                        setDraft((d) => ({ ...d, stakes: n }));
                      }}
                    >
                      {n}
                    </Chip>
                  ))}
                </div>
              </fieldset>

              <fieldset className="space-y-1.5">
                <legend className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                  7. Breadth (1–5)
                </legend>
                <div className="flex gap-1.5">
                  {[1, 2, 3, 4, 5].map((n) => (
                    <Chip
                      key={n}
                      testId={`cu-breadth-${n}`}
                      active={draft.breadth === n}
                      onClick={() => {
                        setFormError(null);
                        setDraft((d) => ({ ...d, breadth: n }));
                      }}
                    >
                      {n}
                    </Chip>
                  ))}
                </div>
              </fieldset>
            </div>

            <div className="flex items-center justify-between gap-2">
              <Chip
                testId="cu-flag-unsure"
                active={draft.flaggedUnsure}
                onClick={() =>
                  setDraft((d) => ({ ...d, flaggedUnsure: !d.flaggedUnsure }))
                }
              >
                {draft.flaggedUnsure ? "Flagged unsure" : "Flag unsure"}
              </Chip>
            </div>

            {formError && (
              <p
                role="alert"
                data-testid="cu-facts-error"
                className="rounded-lg border border-accent-danger/40 bg-surface-elevated px-3 py-2 text-xs font-medium text-accent-danger"
              >
                {formError}
              </p>
            )}

            {/* Action bar */}
            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                data-testid="cu-facts-back"
                disabled={saving || history.length === 0}
                onClick={handleBack}
                className="min-h-[44px] rounded-lg border border-surface-border bg-surface-elevated px-4 text-xs font-semibold text-text-primary disabled:opacity-40"
              >
                ← Back
              </button>
              <button
                type="button"
                data-testid="cu-facts-save"
                disabled={saving}
                onClick={() => void handleSaveAndNext()}
                className="min-h-[44px] flex-1 rounded-lg bg-accent-brand px-4 text-sm font-semibold text-text-inverse disabled:opacity-60"
              >
                {saving ? "Saving…" : "Save & next"}
              </button>
            </div>
          </div>
        )}
      </div>
    </PageFrame>
  );
}

function PageFrame({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-surface-deep px-4 pt-5 pb-20">
      <div className="mx-auto max-w-2xl">{children}</div>
    </div>
  );
}
