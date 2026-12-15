"use client";

/**
 * #11996 (506: A) — /grade/label: one simple phone-first labeling page for every
 * kind of labeling (`True / False / Can't tell`, `Card A / Tie / Card B`, `Keep / Fix / Drop`).
 * Reuses existing `ranking_grades` storage (no new table, no auth changes).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import UnifiedLabelCard, { formatLabelCardEyebrowDate } from "@/components/admin/UnifiedLabelCard";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import { handleGradeDeckReadError, saveWithOneRetry } from "@/lib/ranking/gradeSession";
import {
  FIX_REASON_OPTIONS,
  MAX_FIX_NOTE_INPUT_LENGTH,
  MAX_OPTIONAL_NOTE_INPUT_LENGTH,
  formatFixReasonNote,
} from "@/lib/ranking/fixReasons";
import {
  OTHER_GRADING_PROBE_TIMEOUT_MS,
  RECORD_ONLY_OTHER_GRADING_IDS,
  loadWaitingAdminGradingRows,
  type OtherGradingRow,
} from "@/lib/ranking/otherGradingInbox373";
import {
  GRADER_NAME_STORAGE_KEY,
  batchDetailPath,
  batchFromSearch,
  batchSummaryPath,
  batchesPath,
  formatPeerMatchLine,
  formatPlainCheckResultLines,
  guideSeenStorageKey,
  labelRequestInit,
  markExamplesCompleted,
  markGuideSeen,
  normalizeLabelerName,
  readCompletedExamplesMap,
  readSeenGuideMap,
  type AnswerCheckFeedback,
  type CheckScoreSummary,
  type LabelChoiceSpec,
  type UnifiedBatchDetailResponse,
  type UnifiedBatchListResponse,
  type UnifiedBatchSummaryOption,
  type UnifiedLabelAnswerResponse,
  type UnifiedLabelExample,
  type UnifiedLabelSummaryResponse,
} from "@/lib/ranking/unifiedLabelSession";
import { useRetryNotice } from "@/lib/ranking/useRetryNotice";
import { resolveWhoIsGrading } from "@/lib/ranking/whoIsGrading";

type Stage = "intro" | "guide" | "examples" | "batch" | "summary";

const CHOICE_KEY_HINTS = ["1", "2", "3", "4"];

export default function UnifiedLabelPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  return (
    <AdminAuthProvider minLevel="labeler" allowSecretFallback={false}>
      <UnifiedLabelSession />
    </AdminAuthProvider>
  );
}

function UnifiedLabelSession() {
  const { secret, mode, email, displayName, accessLevel, clearSecret } = useAdminAuth();
  const isAccountLabeler = mode === "account";
  const accountDisplayName = resolveWhoIsGrading({
    mode: "account",
    displayName,
    email,
    fallbackName: "Helper",
  });
  const [batches, setBatches] = useState<UnifiedBatchSummaryOption[]>([]);
  const [selectedBatchId, setSelectedBatchId] = useState<string>("label-claim-v1");
  const [batchDetail, setBatchDetail] = useState<UnifiedBatchDetailResponse | null>(null);
  const [summary, setSummary] = useState<UnifiedLabelSummaryResponse | null>(null);
  const [nameInput, setNameInput] = useState("");
  const [expert, setExpert] = useState(false);
  const effectiveExpert = isAccountLabeler
    ? accessLevel === "admin" || accessLevel === "owner"
    : expert;
  const [grader, setGrader] = useState<string | null>(null);
  const [stage, setStage] = useState<Stage>("intro");
  const [exampleIdx, setExampleIdx] = useState(0);
  const [examplePick, setExamplePick] = useState<string | null>(null);
  const [examplesDoneMap, setExamplesDoneMap] = useState<Record<string, boolean>>({});
  const [guideSeenMap, setGuideSeenMap] = useState<Record<string, boolean>>({});
  const [guideNextStage, setGuideNextStage] = useState<"examples" | "batch">("batch");
  const [guideFromCard, setGuideFromCard] = useState(false);
  const [itemIdx, setItemIdx] = useState(0);
  const [note, setNote] = useState("");
  const [fixNote, setFixNote] = useState("");
  const [noteOpen, setNoteOpen] = useState(false);
  const [pendingFix, setPendingFix] = useState(false);
  const fixNoteInputRef = useRef<HTMLInputElement | null>(null);
  const [sessionSaved, setSessionSaved] = useState(0);
  const [dailyStatusMessage, setDailyStatusMessage] = useState<string | null>(null);
  const [dailyStreak, setDailyStreak] = useState<number>(0);
  const [flaggedResolvedMessage, setFlaggedResolvedMessage] = useState<string | null>(null);
  const [checkScore, setCheckScore] = useState<CheckScoreSummary | null>(null);
  const [lastCheckFeedback, setLastCheckFeedback] = useState<AnswerCheckFeedback | null>(null);
  const [loading, setLoading] = useState(true);
  const [initialBatchesLoaded, setInitialBatchesLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searchEvalCounts, setSearchEvalCounts] = useState<{
    total: number;
    graded: number;
  } | null>(null);
  const [searchEvalSettled, setSearchEvalSettled] = useState(
    () => !(accessLevel === "owner" && Boolean(secret)),
  );
  const [searchEvalFailed, setSearchEvalFailed] = useState(false);
  const [otherGradingRows, setOtherGradingRows] = useState<OtherGradingRow[]>([]);
  const [otherGradingSettled, setOtherGradingSettled] = useState(
    () => !((accessLevel === "admin" || accessLevel === "owner") && Boolean(secret)),
  );
  const [otherGradingFailedCount, setOtherGradingFailedCount] = useState(0);
  const { notice, startWait, clearNotice } = useRetryNotice();

  useEffect(() => {
    try {
      setNameInput(localStorage.getItem(GRADER_NAME_STORAGE_KEY) || "");
      setExamplesDoneMap(readCompletedExamplesMap());
      setGuideSeenMap(readSeenGuideMap());
    } catch {
      // storage unavailable
    }
    const fromUrl = batchFromSearch(window.location.search);
    if (fromUrl) setSelectedBatchId(fromUrl);
  }, []);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [stage, exampleIdx, itemIdx]);

  const loadBatches = useCallback(
    async (graderName: string | null) => {
      setLoading(true);
      try {
        const res = await adminFetchJSON<UnifiedBatchListResponse>(
          batchesPath(),
          secret,
          labelRequestInit(isAccountLabeler ? null : graderName),
        );
        setBatches(res.batches);
        setDailyStatusMessage(res.daily_status_message ?? null);
        if (typeof res.daily_streak === "number") {
          setDailyStreak(res.daily_streak);
        }
        if (res.flagged_resolved_message !== undefined) {
          setFlaggedResolvedMessage(res.flagged_resolved_message ?? null);
        }
        const playableBatches = res.batches.filter((b) => b.total_items > 0);
        if (playableBatches.length === 0) {
          setSelectedBatchId("");
        } else if (!playableBatches.some((b) => b.batch_id === selectedBatchId)) {
          const firstWaiting = playableBatches.find(
            (b) => b.total_items - b.completed_count > 0,
          );
          setSelectedBatchId((firstWaiting ?? playableBatches[0]).batch_id);
        }
        setError(null);
      } catch (e: unknown) {
        handleGradeDeckReadError(e, "Could not load labeling batches", {
          clearSecret,
          setError,
        });
      } finally {
        setLoading(false);
        setInitialBatchesLoaded(true);
      }
    },
    [secret, clearSecret, selectedBatchId, isAccountLabeler],
  );

  useEffect(() => {
    void loadBatches(grader);
  }, [grader, loadBatches]);

  useEffect(() => {
    if (accessLevel !== "owner" || !secret) {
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

    adminFetchJSON<{ total: number; graded: number }>(
      "/api/admin/ranking/search-eval",
      secret,
    )
      .then((res) => {
        if (cancelled || settled) return;
        settled = true;
        clearTimeout(timer);
        if (
          typeof res?.total === "number" &&
          res.total > 0 &&
          typeof res?.graded === "number"
        ) {
          setSearchEvalCounts({ total: res.total, graded: res.graded });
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
  }, [accessLevel, secret]);

  useEffect(() => {
    if ((accessLevel !== "admin" && accessLevel !== "owner") || !secret) {
      setOtherGradingRows([]);
      setOtherGradingFailedCount(0);
      setOtherGradingSettled(true);
      return;
    }
    let cancelled = false;
    setOtherGradingSettled(false);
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
    void loadWaitingAdminGradingRows(secret, accessLevel, probeName).then((res) => {
      if (cancelled) return;
      setOtherGradingRows(res.rows);
      setOtherGradingFailedCount(res.failedCount);
      setOtherGradingSettled(true);
    });
    return () => {
      cancelled = true;
    };
  }, [accessLevel, secret, mode, displayName, email]);

  const loadSummary = useCallback(
    async (batchId: string, graderName: string) => {
      try {
        const res = await adminFetchJSON<UnifiedLabelSummaryResponse>(
          batchSummaryPath(batchId),
          secret,
          labelRequestInit(isAccountLabeler ? null : graderName),
        );
        setSummary(res);
        if (res.check_score) {
          setCheckScore(res.check_score);
        }
        if (typeof res.daily_streak === "number") {
          setDailyStreak(res.daily_streak);
        }
        if (res.flagged_resolved_message !== undefined) {
          setFlaggedResolvedMessage(res.flagged_resolved_message ?? null);
        }
      } catch (e: unknown) {
        handleGradeDeckReadError(e, "Could not load batch summary", {
          clearSecret,
          setError,
        });
      }
    },
    [secret, clearSecret, isAccountLabeler],
  );

  const startBatch = useCallback(
    async (targetStage: "examples" | "batch", overrideBatchId?: string) => {
      const cleanName = isAccountLabeler
        ? accountDisplayName
        : normalizeLabelerName(nameInput);
      if (!cleanName) return;
      const targetBatchId = overrideBatchId ?? selectedBatchId;
      if (overrideBatchId) {
        setSelectedBatchId(overrideBatchId);
      }
      if (!isAccountLabeler) {
        try {
          localStorage.setItem(GRADER_NAME_STORAGE_KEY, cleanName);
        } catch {
          // storage unavailable
        }
      }
      setError(null);
      setLoading(true);
      setGrader(cleanName);
      setSessionSaved(0);
      setLastCheckFeedback(null);
      setNote("");
      try {
        const detail = await adminFetchJSON<UnifiedBatchDetailResponse>(
          batchDetailPath(targetBatchId),
          secret,
          labelRequestInit(isAccountLabeler ? null : cleanName),
        );
        setBatchDetail(detail);
        setSummary(null);
        setCheckScore(detail.check_score ?? null);
        if (typeof detail.daily_streak === "number") {
          setDailyStreak(detail.daily_streak);
        }
        if (detail.flagged_resolved_message !== undefined) {
          setFlaggedResolvedMessage(detail.flagged_resolved_message ?? null);
        }
        setExampleIdx(0);
        setExamplePick(null);
        setItemIdx(0);
        setNote("");
        setFixNote("");
        setNoteOpen(false);
        setPendingFix(false);
        setGuideFromCard(false);
        const guideKey = guideSeenStorageKey(detail.batch_id, cleanName);
        const alreadySawGuide = Boolean(guideSeenMap[guideKey] || readSeenGuideMap()[guideKey]);
        const hasPracticeExamples = Boolean(detail.examples && detail.examples.length > 0);
        if (detail.total_items <= 0) {
          setStage("intro");
          setError("This set has no cards ready right now.");
          return;
        }
        if (targetStage === "batch" && detail.items.length === 0) {
          setStage("summary");
          await loadSummary(detail.batch_id, cleanName);
        } else if (targetStage === "examples" && !hasPracticeExamples) {
          if (detail.items.length === 0) {
            setStage("summary");
            await loadSummary(detail.batch_id, cleanName);
          } else if (!alreadySawGuide) {
            setGuideNextStage("batch");
            setStage("guide");
          } else {
            setStage("batch");
          }
        } else if (targetStage === "examples") {
          if (!alreadySawGuide) {
            setGuideNextStage("examples");
            setStage("guide");
          } else {
            setStage("examples");
          }
        } else if (!alreadySawGuide) {
          setGuideNextStage("batch");
          setStage("guide");
        } else {
          setStage("batch");
        }
      } catch (e: unknown) {
        handleGradeDeckReadError(e, "Could not load this batch", {
          clearSecret,
          setError,
        });
      } finally {
        setLoading(false);
        setInitialBatchesLoaded(true);
      }
    },
    [
      isAccountLabeler,
      accountDisplayName,
      nameInput,
      selectedBatchId,
      secret,
      guideSeenMap,
      clearSecret,
      loadSummary,
    ],
  );

  const finishExamples = () => {
    if (!batchDetail || !grader) return;
    markExamplesCompleted(batchDetail.batch_id);
    setExamplesDoneMap((prev) => ({ ...prev, [batchDetail.batch_id]: true }));
    if (batchDetail.items.length === 0) {
      setStage("summary");
      void loadSummary(batchDetail.batch_id, grader);
    } else {
      setItemIdx(0);
      setStage("batch");
    }
  };

  const submitAnswer = useCallback(
    async (answer: string, noteOverride?: string) => {
      if (!batchDetail || !grader || saving) return;
      const item = batchDetail.items[itemIdx];
      if (!item) return;

      setSaving(true);
      setError(null);
      const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
      try {
        const outgoingNote =
          noteOverride !== undefined
            ? noteOverride.trim()
            : answer === "fix"
              ? formatFixReasonNote(null, fixNote, note)
              : note.trim();
        const payloadBody: Record<string, unknown> = {
          batch_id: batchDetail.batch_id,
          expert: effectiveExpert,
          position: item.position,
          item_key: item.item_key,
          answer,
          note: outgoingNote || null,
        };
        if (!isAccountLabeler) {
          payloadBody.grader = grader;
        }
        const res = await saveWithOneRetry(
          () =>
            adminFetch("/api/admin/ranking/label/answers", secret, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payloadBody),
            }),
          sleep,
          startWait,
        );
        clearNotice();
        if (!res.ok) {
          const text = await res.text().catch(() => "");
          if (res.status === 401 || res.status === 403) {
            clearSecret({ rejected: true });
            return;
          }
          setError(text || `Could not save (${res.status})`);
          return;
        }
        const answerPayload = (await res.json().catch(() => null)) as UnifiedLabelAnswerResponse | null;
        if (answerPayload?.check_feedback?.is_check && answerPayload.check_feedback.line) {
          setLastCheckFeedback(answerPayload.check_feedback);
        } else {
          setLastCheckFeedback(null);
        }
        if (answerPayload?.check_score) {
          setCheckScore(answerPayload.check_score);
        }
        if (typeof answerPayload?.daily_streak === "number") {
          setDailyStreak(answerPayload.daily_streak);
        }
        setNote("");
        setFixNote("");
        setNoteOpen(false);
        setPendingFix(false);
        setSessionSaved((s) => s + 1);
        const nextIdx = itemIdx + 1;
        if (nextIdx >= batchDetail.items.length) {
          setBatches((prev) =>
            prev.map((b) =>
              b.batch_id === batchDetail.batch_id
                ? { ...b, completed_count: b.total_items }
                : b,
            ),
          );
          setStage("summary");
          await loadSummary(batchDetail.batch_id, grader);
        } else {
          setItemIdx(nextIdx);
        }
      } catch (e: unknown) {
        clearNotice();
        setError(e instanceof Error ? e.message : "Could not save answer");
      } finally {
        setSaving(false);
      }
    },
    [batchDetail, grader, isAccountLabeler, saving, itemIdx, effectiveExpert, fixNote, note, secret, startWait, clearNotice, clearSecret, loadSummary],
  );

  const handleChoiceTrigger = useCallback(
    (choiceValue: string) => {
      // Every labeling batch that offers Fix uses choice value "fix".
      if (choiceValue === "fix") {
        setPendingFix(true);
        return;
      }
      void submitAnswer(choiceValue);
    },
    [submitAnswer],
  );

  useEffect(() => {
    if (!pendingFix) return;
    fixNoteInputRef.current?.focus();
  }, [pendingFix]);

  useEffect(() => {
    if (stage !== "batch" || !batchDetail) return;
    const activeChoices = batchDetail.items[itemIdx]?.choices ?? batchDetail.choices;
    const onKeyDown = (e: KeyboardEvent) => {
      if (pendingFix) return;
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
      const idx = CHOICE_KEY_HINTS.indexOf(e.key);
      if (idx >= 0 && idx < activeChoices.length) {
        e.preventDefault();
        handleChoiceTrigger(activeChoices[idx].value);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [stage, batchDetail, itemIdx, pendingFix, handleChoiceTrigger]);

  const cleanName = isAccountLabeler
    ? accountDisplayName
    : normalizeLabelerName(nameInput);
  const showOwnerResultsLink = accessLevel === "owner";
  const playableBatches = batches.filter((b) => b.total_items > 0);
  const selectedBatchMeta =
    playableBatches.find((b) => b.batch_id === selectedBatchId) || playableBatches[0] || null;
  const alreadyDidExamples = Boolean(
    selectedBatchMeta && examplesDoneMap[selectedBatchMeta.batch_id],
  );

  const batchHasPractice = Boolean(selectedBatchMeta && selectedBatchMeta.example_count > 0);

  if (
    stage === "intro" &&
    (!initialBatchesLoaded || !otherGradingSettled || !searchEvalSettled)
  ) {
    return (
      <Shell showOwnerResultsLink={showOwnerResultsLink}>
        <p className="text-sm text-text-secondary-strong">Loading labeling set…</p>
      </Shell>
    );
  }

  if (stage === "intro") {
    const waitingBatches = playableBatches.filter(
      (b) => b.total_items - b.completed_count > 0,
    );
    const finishedBatches = playableBatches.filter(
      (b) => b.total_items - b.completed_count <= 0,
    );
    const activeOtherRows = otherGradingRows.filter(
      (row) => !row.recordOnly && !RECORD_ONLY_OTHER_GRADING_IDS.has(row.id),
    );
    const recordOnlyOtherRows = otherGradingRows.filter(
      (row) => row.recordOnly || RECORD_ONLY_OTHER_GRADING_IDS.has(row.id),
    );
    const waitingOtherRows = activeOtherRows.filter(
      (row) => row.remaining === null || row.remaining > 0,
    );
    const finishedOtherRows = activeOtherRows.filter(
      (row) => row.remaining !== null && row.remaining <= 0,
    );
    const searchRemaining =
      accessLevel === "owner" && searchEvalCounts !== null && searchEvalCounts.total > 0
        ? Math.max(0, searchEvalCounts.total - searchEvalCounts.graded)
        : null;
    const hasWaitingSearches = searchRemaining !== null && searchRemaining > 0;
    const hasFinishedSearches = searchRemaining !== null && searchRemaining === 0;
    const hasAnyWaiting =
      waitingBatches.length > 0 || hasWaitingSearches || waitingOtherRows.length > 0;
    const hasAnyFinished =
      finishedBatches.length > 0 || hasFinishedSearches || finishedOtherRows.length > 0;

    const renderBatchButton = (b: UnifiedBatchSummaryOption) => {
      const active = b.batch_id === (selectedBatchMeta?.batch_id || selectedBatchId);
      const remaining = Math.max(0, b.total_items - b.completed_count);
      const progressBadge =
        b.total_items > 0 && remaining === 0 ? "Done" : `${remaining} left`;
      return (
        <button
          key={b.batch_id}
          type="button"
          onClick={() => setSelectedBatchId(b.batch_id)}
          className={`w-full rounded-lg border p-3 text-left transition-colors ${
            active
              ? "border-accent-brand bg-accent-brand/5"
              : "border-surface-border bg-surface-deep hover:bg-surface-elevated"
          }`}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-sm font-semibold text-text-primary">
              {formatLabelCardEyebrowDate(b.title)}
            </span>
            <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
              {progressBadge}
            </span>
          </div>
          <p className="mt-1 text-xs text-text-secondary-strong">{b.short_label}</p>
        </button>
      );
    };

    const renderOtherGradingRow = (row: OtherGradingRow) => (
      <Link
        key={row.id}
        href={row.href}
        data-testid={`label-inbox-other-${row.id}`}
        className="block w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left transition-colors hover:bg-surface-elevated"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-semibold text-text-primary">{row.title}</span>
          <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
            {row.badge}
          </span>
        </div>
        <p className="mt-1 text-xs text-text-secondary-strong">{row.description}</p>
      </Link>
    );

    const renderSearchesRow = () => (
      <Link
        key="searches-eval"
        href="/grade/search"
        data-testid="label-inbox-searches-row"
        className="block w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left transition-colors hover:bg-surface-elevated"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-semibold text-text-primary">Searches</span>
          <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
            {searchRemaining === 0 ? "Done" : `${searchRemaining} left`}
          </span>
        </div>
        <p className="mt-1 text-xs text-text-secondary-strong">
          First result for real searches
        </p>
      </Link>
    );

    return (
      <Shell showOwnerResultsLink={showOwnerResultsLink}>
        <div className="rounded-xl border border-surface-border bg-surface-card p-4 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            Labeling
          </p>
          <h1 className="mt-1 text-xl font-semibold text-text-primary">
            {batchHasPractice
              ? `One card at a time. ${selectedBatchMeta!.example_count === 5 ? "Five" : selectedBatchMeta!.example_count} examples first.`
              : "One card at a time."}
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-text-secondary-strong">
            {batchHasPractice
              ? `Everything you need is right on each card — no outside searching required. Start with ${selectedBatchMeta!.example_count} quick practice examples that explain the rules as you tap.`
              : "Everything you need is right on each card — no outside searching required."}
          </p>

          {isAccountLabeler ? (
            <div className="mt-4 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2.5 text-xs text-text-secondary-strong">
              Signed in as{" "}
              <strong className="font-semibold text-text-primary">{accountDisplayName}</strong>
              {" "}— your answers are recorded to your account automatically.
            </div>
          ) : (
            <>
              <label className="mt-4 block text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                Your name
              </label>
              <input
                aria-label="Your name"
                className="mt-1.5 w-full rounded-lg border border-surface-border bg-surface-deep px-3 py-2.5 text-base text-text-primary"
                placeholder="First name or handle"
                value={nameInput}
                maxLength={40}
                onChange={(e) => setNameInput(e.target.value)}
              />

              <label className="mt-3 flex items-start gap-2.5 rounded-lg border border-surface-border bg-surface-elevated p-2.5 text-xs text-text-secondary-strong">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={expert}
                  onChange={(e) => setExpert(e.target.checked)}
                />
                <span>
                  <strong className="font-semibold text-text-primary">Owner / gold reviewer</strong>
                  {" "}— leave unchecked for helper runs so your answers stay in their own helper pool.
                </span>
              </label>
            </>
          )}

          {dailyStatusMessage && (
            <div
              role="status"
              className="mt-4 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-medium text-text-secondary-strong"
            >
              {dailyStatusMessage}
            </div>
          )}

          {dailyStreak > 0 && (
            <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep px-3 py-2 text-xs text-text-primary">
              Daily streak:{" "}
              <strong className="font-semibold">
                {dailyStreak} {dailyStreak === 1 ? "day" : "days"} in a row
              </strong>
            </div>
          )}

          {flaggedResolvedMessage && (
            <div
              data-testid="flagged-resolved-banner"
              className="mt-3 rounded-lg border border-accent-success/40 bg-accent-success/10 px-3 py-2 text-xs font-medium text-text-primary"
            >
              {flaggedResolvedMessage}
            </div>
          )}

          <p className="mt-4 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            Waiting for you
          </p>
          <div className="mt-2 space-y-2" data-testid="label-inbox-waiting">
            {waitingBatches.map(renderBatchButton)}
            {hasWaitingSearches && renderSearchesRow()}
            {waitingOtherRows.map(renderOtherGradingRow)}
            {(() => {
              const totalProbeFailures = otherGradingFailedCount + (searchEvalFailed ? 1 : 0);
              return (
                <>
                  {totalProbeFailures > 0 && (
                    <p
                      role="status"
                      data-testid="label-inbox-probe-error"
                      className="rounded-lg border border-accent-warning bg-accent-warning/10 p-3 text-xs text-text-primary"
                    >
                      Couldn&apos;t check {totalProbeFailures} other grading{" "}
                      {totalProbeFailures === 1 ? "screen" : "screens"} right now.
                    </p>
                  )}
                  {!hasAnyWaiting && totalProbeFailures === 0 && (
                    <p className="rounded-lg border border-surface-border bg-surface-deep p-3 text-xs text-text-secondary-strong">
                      Nothing waiting right now.
                    </p>
                  )}
                </>
              );
            })()}
          </div>

          {hasAnyFinished && (
            <>
              <p className="mt-5 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                Finished
              </p>
              <div className="mt-2 space-y-2" data-testid="label-inbox-finished">
                {finishedBatches.map(renderBatchButton)}
                {hasFinishedSearches && renderSearchesRow()}
                {finishedOtherRows.map(renderOtherGradingRow)}
              </div>
            </>
          )}

          {recordOnlyOtherRows.length > 0 && (
            <>
              <p className="mt-5 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                Record only: nothing reads these yet
              </p>
              <div className="mt-2 space-y-2" data-testid="label-inbox-record-only">
                {recordOnlyOtherRows.map(renderOtherGradingRow)}
              </div>
            </>
          )}

          {selectedBatchMeta && (() => {
            const remainingCount = selectedBatchMeta
              ? Math.max(0, selectedBatchMeta.total_items - selectedBatchMeta.completed_count)
              : 0;
            const batchIsDone = Boolean(
              selectedBatchMeta && selectedBatchMeta.total_items > 0 && remainingCount === 0,
            );
            const skipExamplesFirst = Boolean(
              !batchHasPractice ||
                alreadyDidExamples ||
                (selectedBatchMeta && selectedBatchMeta.completed_count > 0),
            );
            if (skipExamplesFirst) {
              const primaryLabel = batchIsDone
                ? "View summary"
                : selectedBatchMeta && selectedBatchMeta.completed_count > 0
                  ? `Continue (${remainingCount} left)`
                  : batchHasPractice
                    ? "Start real cards"
                    : "Start cards";
              return (
                <>
                  <button
                    type="button"
                    disabled={!cleanName || loading}
                    onClick={() => void startBatch("batch")}
                    className="mt-5 w-full min-h-[52px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse disabled:opacity-50"
                  >
                    {primaryLabel}
                  </button>
                  {batchHasPractice && (
                    <button
                      type="button"
                      disabled={!cleanName || loading}
                      onClick={() => void startBatch("examples")}
                      className="mt-2.5 w-full rounded-lg border border-surface-border bg-surface-elevated px-4 py-2.5 text-xs font-semibold text-text-secondary-strong disabled:opacity-50"
                    >
                      Review {selectedBatchMeta?.example_count ?? 5} practice examples
                    </button>
                  )}
                </>
              );
            }
            return (
              <button
                type="button"
                disabled={!cleanName || loading}
                onClick={() => void startBatch("examples")}
                className="mt-5 w-full min-h-[52px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse disabled:opacity-50"
              >
                Start {selectedBatchMeta?.example_count ?? 5} practice examples
              </button>
            );
          })()}

          {error && <p className="mt-3 text-sm text-accent-danger">{error}</p>}
        </div>
      </Shell>
    );
  }

  if (stage === "guide" && batchDetail) {
    const activeGrader = grader || cleanName;
    const guideKey = activeGrader ? guideSeenStorageKey(batchDetail.batch_id, activeGrader) : "";
    const activeGuideItem = batchDetail.items[itemIdx] ?? batchDetail.items[0] ?? null;
    const guideChoices = activeGuideItem?.choices ?? batchDetail.choices;
    const remainingCount =
      batchDetail.items.length > 0
        ? Math.max(0, batchDetail.items.length - itemIdx)
        : batchDetail.total_items;
    const answeredCount = batchDetail.already_completed + itemIdx;

    return (
      <Shell>
        <div
          data-testid="label-pre-card-guide"
          className="rounded-xl border border-surface-border bg-surface-card p-5 shadow-sm"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            How to answer
          </p>
          <h1 className="mt-1 text-xl font-semibold text-text-primary">
            {formatLabelCardEyebrowDate(batchDetail.title)}
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-text-primary">
            {formatLabelCardEyebrowDate(batchDetail.intro)}
          </p>
          <p
            data-testid="label-guide-card-count"
            className="mt-2 text-xs font-medium text-text-secondary-strong"
          >
            {remainingCount} {remainingCount === 1 ? "card" : "cards"}
            {answeredCount > 0
              ? ` left (${batchDetail.total_items} total)`
              : " in this set"}
          </p>

          <div className="mt-4 space-y-2" data-testid="label-guide-choices">
            {guideChoices.map((c) => (
              <div
                key={c.value}
                className="rounded-lg border border-surface-border bg-surface-deep px-3 py-2.5"
              >
                <div className="text-sm font-semibold text-text-primary">{c.label}</div>
                <div className="mt-0.5 text-xs text-text-secondary-strong">{c.hint}</div>
              </div>
            ))}
          </div>

          {batchDetail.instructions && batchDetail.instructions.length > 0 && (
            <ul className="mt-4 space-y-1 text-xs text-text-secondary-strong">
              {batchDetail.instructions.map((line) => (
                <li key={line}>• {line}</li>
              ))}
            </ul>
          )}

          <div className="mt-5 space-y-2.5">
            {guideFromCard ? (
              <button
                type="button"
                onClick={() => {
                  setGuideFromCard(false);
                  setStage("batch");
                }}
                className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
              >
                Back to card
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => {
                    if (activeGrader) {
                      markGuideSeen(batchDetail.batch_id, activeGrader);
                      if (guideKey) {
                        setGuideSeenMap((prev) => ({ ...prev, [guideKey]: true }));
                      }
                    }
                    setStage(guideNextStage);
                  }}
                  className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
                >
                  {guideNextStage === "examples"
                    ? "Start practice"
                    : batchDetail.already_completed > 0
                      ? "Continue"
                      : "Start cards"}
                </button>
                <button
                  type="button"
                  onClick={() => setStage("intro")}
                  className="w-full rounded-lg border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-secondary-strong"
                >
                  Back to Labeling
                </button>
              </>
            )}
          </div>
        </div>
      </Shell>
    );
  }

  if (stage === "examples" && batchDetail && batchDetail.examples.length > 0) {
    const ex: UnifiedLabelExample | undefined = batchDetail.examples[exampleIdx];
    if (!ex) {
      finishExamples();
      return null;
    }
    const answered = examplePick !== null;
    const isRight = examplePick === ex.correct_answer;
    const isLastExample = exampleIdx + 1 >= batchDetail.examples.length;
    const exChoices = ex.choices ?? batchDetail.choices;
    const correctChoice = exChoices.find((c) => c.value === ex.correct_answer);

    return (
      <Shell>
        <div className="mb-3 flex items-center justify-between text-xs text-text-secondary-strong">
          <span>
            Practice {exampleIdx + 1} of {batchDetail.examples.length}
          </span>
          <button
            type="button"
            className="font-semibold text-text-secondary-strong hover:underline"
            onClick={() => setStage("intro")}
          >
            Back
          </button>
        </div>

        <div className="mb-3 rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-xs text-text-secondary-strong">
          <span className="font-semibold text-text-primary">
            {formatLabelCardEyebrowDate(batchDetail.title)}:
          </span>{" "}
          {formatLabelCardEyebrowDate(batchDetail.intro)}
        </div>

        <UnifiedLabelCard kind={ex.kind} prompt={ex.prompt} card={ex.card} />

        {!answered ? (
          <div className="mt-4 space-y-2.5">
            {exChoices.map((c) => (
              <ChoiceButton
                key={c.value}
                choice={c}
                onClick={() => setExamplePick(c.value)}
              />
            ))}
          </div>
        ) : (
          <div
            className={`mt-4 rounded-xl border p-4 ${
              isRight
                ? "border-accent-live bg-accent-live/10"
                : "border-accent-warning bg-accent-warning/10"
            }`}
          >
            <p className="text-sm font-semibold text-text-primary">
              {isRight
                ? `Right — ${correctChoice?.label ?? ex.correct_answer}`
                : `Expected: ${correctChoice?.label ?? ex.correct_answer}`}
            </p>
            <p className="mt-1.5 text-sm leading-relaxed text-text-primary">
              {ex.explanation}
            </p>
            <p className="mt-2 rounded bg-surface-card px-2.5 py-1.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
              Rule: {ex.rule_tip}
            </p>
            <button
              type="button"
              onClick={() => {
                if (isLastExample) {
                  finishExamples();
                } else {
                  setExampleIdx((i) => i + 1);
                  setExamplePick(null);
                }
              }}
              className="mt-3 w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
            >
              {isLastExample ? "Start real cards" : "Next example"}
            </button>
          </div>
        )}
      </Shell>
    );
  }

  if (stage === "batch" && batchDetail) {
    const item = batchDetail.items[itemIdx];
    if (!item) {
      return (
        <Shell>
          <p className="text-sm text-text-secondary-strong">Loading summary…</p>
        </Shell>
      );
    }

    const total = batchDetail.items.length;
    const progressPct = Math.round(((itemIdx + 1) / Math.max(1, total)) * 100);
    const activeChoices = item.choices ?? batchDetail.choices;
    const useTwoByTwo = activeChoices.length >= 4;

    return (
      <Shell>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-text-secondary-strong">
          <span>
            {grader} · Card {itemIdx + 1} of {total}
          </span>
          <span className="text-right">
            {checkScore && checkScore.checks_total > 0
              ? `Hidden test cards: ${checkScore.checks_correct} of ${checkScore.checks_total} right`
              : isAccountLabeler
                ? `${sessionSaved} saved`
                : `${sessionSaved} saved${effectiveExpert ? " · gold" : " · helper"}`}
            {dailyStreak > 0
              ? ` · ${dailyStreak} ${dailyStreak === 1 ? "day" : "days"} in a row`
              : ""}
          </span>
        </div>

        <div className="mb-2 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
          <div
            className="h-full rounded-full bg-accent-brand transition-all"
            style={{ width: `${progressPct}%` }}
          />
        </div>

        <div className="mb-3 flex justify-end">
          <button
            type="button"
            data-testid="label-how-to-answer-link"
            onClick={() => {
              setGuideFromCard(true);
              setStage("guide");
            }}
            className="text-xs font-medium text-accent-brand hover:underline"
          >
            How to answer
          </button>
        </div>

        {lastCheckFeedback?.is_check && lastCheckFeedback.line && (
          <div
            role="status"
            className={`mb-3 rounded-lg border px-3 py-2 text-xs font-medium text-text-primary ${
              lastCheckFeedback.caught
                ? "border-accent-live bg-accent-live/10"
                : "border-accent-warning bg-accent-warning/10"
            }`}
          >
            Last card: {lastCheckFeedback.line}
          </div>
        )}

        <UnifiedLabelCard kind={item.kind} prompt={item.prompt} card={item.card} />

        {!pendingFix && (
          <div className="mt-2.5">
            {!noteOpen ? (
              <button
                type="button"
                data-testid="label-add-note-link"
                onClick={() => setNoteOpen(true)}
                className="text-xs font-medium text-accent-brand hover:underline"
              >
                Add a note
              </button>
            ) : (
              <input
                aria-label="Optional note"
                className="w-full rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-sm text-text-primary"
                placeholder="Optional note (why, or what looks wrong)"
                value={note}
                maxLength={MAX_OPTIONAL_NOTE_INPUT_LENGTH}
                onChange={(e) => setNote(e.target.value)}
              />
            )}
          </div>
        )}

        <div
          data-testid="label-choices-container"
          className={`sticky bottom-16 md:bottom-0 z-10 mt-4 -mx-1 border-t border-surface-border bg-surface-card/95 px-1 pt-3 pb-2 ${
            pendingFix ? "space-y-2.5" : useTwoByTwo ? "grid grid-cols-2 gap-2" : "space-y-2.5"
          }`}
        >
          {pendingFix ? (
            <div data-testid="label-fix-note-panel">
              <p className="text-xs font-medium text-text-primary">
                Tap a reason to save, or write your own.
              </p>
              <div className="mt-2 flex flex-wrap gap-1.5" data-testid="label-fix-reasons">
                {FIX_REASON_OPTIONS.map((reason) => (
                  <button
                    key={reason.id}
                    type="button"
                    data-testid={`label-fix-reason-${reason.id}`}
                    disabled={saving}
                    onClick={() =>
                      void submitAnswer(
                        "fix",
                        formatFixReasonNote(reason.tag, fixNote, note),
                      )
                    }
                    className="min-h-[44px] flex-auto rounded-xl border border-surface-border bg-surface-elevated px-3 py-2 text-center text-xs font-semibold leading-snug text-text-primary transition hover:border-accent-brand disabled:opacity-50"
                  >
                    {reason.label}
                  </button>
                ))}
              </div>
              <input
                ref={fixNoteInputRef}
                aria-label="What should change? A few words is enough."
                placeholder='e.g., name the team instead of "both sides"'
                className="mt-2 w-full rounded-lg border border-surface-border bg-surface-base px-3 py-2 text-sm text-text-primary"
                value={fixNote}
                maxLength={MAX_FIX_NOTE_INPUT_LENGTH}
                onChange={(e) => setFixNote(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !saving) {
                    e.preventDefault();
                    void submitAnswer("fix");
                  } else if (e.key === "Escape" && !saving) {
                    e.preventDefault();
                    setPendingFix(false);
                  }
                }}
              />
              <div className="mt-2.5 grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void submitAnswer("fix")}
                  className="min-h-[44px] rounded-xl bg-accent-brand px-4 py-2.5 text-sm font-semibold text-text-inverse disabled:opacity-50"
                >
                  Save Fix
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => setPendingFix(false)}
                  className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-primary disabled:opacity-50"
                >
                  Back
                </button>
              </div>
            </div>
          ) : (
            activeChoices.map((c, idx) => (
              <ChoiceButton
                key={c.value}
                choice={c}
                shortcut={CHOICE_KEY_HINTS[idx]}
                compact={useTwoByTwo}
                disabled={saving}
                onClick={() => handleChoiceTrigger(c.value)}
              />
            ))
          )}
        </div>

        {notice && (
          <p className="mt-2.5 text-sm text-text-secondary-strong" role="status">
            {notice}
          </p>
        )}
        {error && <p className="mt-2.5 text-sm text-accent-danger">{error}</p>}
      </Shell>
    );
  }

  const finishedBatchId = summary?.batch_id ?? batchDetail?.batch_id ?? selectedBatchId;
  const nextWaitingBatch =
    batches.find(
      (b) =>
        b.batch_id !== finishedBatchId &&
        (b.total_items === 0 || b.total_items - b.completed_count > 0),
    ) ?? null;
  const usedForText =
    (summary?.used_for || batchDetail?.used_for || selectedBatchMeta?.used_for || "").trim() ||
    "What this set is used for is not listed yet; your answers are saved with this set.";

  return (
    <Shell>
      <div className="rounded-xl border border-surface-border bg-surface-card p-5 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
          Finished
        </p>
        <h1 className="mt-1 text-xl font-semibold text-text-primary">
          {summary
            ? `${summary.done_count} of ${summary.total_items} cards finished, ${grader}.`
            : `All saved, ${grader}.`}
        </h1>

        {summary && ((checkScore && checkScore.checks_total > 0) || dailyStreak > 0) ? (
          <div className="mt-4 rounded-lg border border-surface-border bg-surface-deep p-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
              Hidden test cards &amp; streak
            </p>
            <div className="mt-1 flex flex-wrap gap-3 text-sm font-medium text-text-primary">
              {checkScore && checkScore.checks_total > 0 && (
                <span>
                  Hidden test cards: {checkScore.checks_correct} of {checkScore.checks_total} right
                </span>
              )}
              {dailyStreak > 0 && (
                <span>
                  {dailyStreak} {dailyStreak === 1 ? "day" : "days"} in a row
                </span>
              )}
            </div>
          </div>
        ) : null}

        {lastCheckFeedback?.is_check && lastCheckFeedback.line && (
          <div
            role="status"
            className={`mt-3 rounded-lg border px-3 py-2 text-xs font-medium text-text-primary ${
              lastCheckFeedback.caught
                ? "border-accent-live bg-accent-live/10"
                : "border-accent-warning bg-accent-warning/10"
            }`}
          >
            Last card: {lastCheckFeedback.line}
          </div>
        )}

        {summary && (() => {
          const checkLines = formatPlainCheckResultLines(summary.check_performance);
          if (checkLines.length === 0) return null;
          return (
            <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep p-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                Your result
              </p>
              <div className="mt-1 space-y-1">
                {checkLines.map((line) => (
                  <p key={line} className="text-sm font-medium text-text-primary">
                    {line}
                  </p>
                ))}
              </div>
            </div>
          );
        })()}

        {flaggedResolvedMessage && (
          <div
            data-testid="flagged-resolved-banner"
            className="mt-3 rounded-lg border border-accent-success/40 bg-accent-success/10 px-3 py-2 text-xs font-medium text-text-primary"
          >
            {flaggedResolvedMessage}
          </div>
        )}

        {summary && (
          <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep p-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
              How your answers compare
            </p>
            <p className="mt-1 text-sm text-text-primary">
              {formatPeerMatchLine(summary)}
            </p>
          </div>
        )}

        <div
          data-testid="label-summary-used-for"
          className="mt-3 rounded-lg border border-surface-border bg-surface-deep p-3"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            What this set is used for
          </p>
          <p className="mt-1 text-sm text-text-primary">{usedForText}</p>
        </div>

        <p
          data-testid="label-summary-saved"
          className="mt-3 text-xs leading-relaxed text-text-secondary-strong"
        >
          Saved.
        </p>

        <div className="mt-5 space-y-2.5">
          {nextWaitingBatch ? (
            <>
              <button
                type="button"
                data-testid="label-summary-next-waiting"
                onClick={() => {
                  const needsPractice =
                    nextWaitingBatch.example_count > 0 &&
                    !examplesDoneMap[nextWaitingBatch.batch_id] &&
                    nextWaitingBatch.completed_count === 0;
                  void startBatch(needsPractice ? "examples" : "batch", nextWaitingBatch.batch_id);
                }}
                className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
              >
                Next set: {formatLabelCardEyebrowDate(nextWaitingBatch.title)}
              </button>
              <button
                type="button"
                onClick={() => {
                  setStage("intro");
                  void loadBatches(grader);
                }}
                className="w-full rounded-lg border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-secondary-strong"
              >
                Back to Labeling
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={() => {
                setStage("intro");
                void loadBatches(grader);
              }}
              className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
            >
              Back to Labeling
            </button>
          )}
          {!isAccountLabeler && (
            <button
              type="button"
              onClick={() => {
                setGrader(null);
                setStage("intro");
              }}
              className="w-full rounded-lg border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-secondary-strong"
            >
              Switch labeler
            </button>
          )}
        </div>
        {error && <p className="mt-3 text-sm text-accent-danger">{error}</p>}
      </div>
    </Shell>
  );
}

function ChoiceButton({
  choice,
  shortcut,
  compact = false,
  disabled,
  onClick,
}: {
  choice: LabelChoiceSpec;
  shortcut?: string;
  compact?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={false}
      disabled={disabled}
      onClick={onClick}
      className={`flex w-full min-w-0 justify-between rounded-xl border border-surface-border bg-surface-card text-left shadow-sm transition-colors [@media(hover:hover)]:hover:bg-surface-elevated active:bg-surface-elevated disabled:opacity-50 ${
        compact
          ? "h-full min-h-[56px] items-start gap-2 px-3 py-2.5"
          : "min-h-[56px] items-center gap-3 px-4 py-3"
      }`}
    >
      <div className="min-w-0 flex-1">
        <div
          className={`font-semibold text-text-primary ${
            compact ? "text-sm leading-tight" : "text-base"
          }`}
        >
          {choice.label}
        </div>
        <div
          className={`text-xs text-text-secondary-strong ${
            compact ? "mt-0.5 leading-snug" : ""
          }`}
        >
          {choice.hint}
        </div>
      </div>
      {shortcut && (
        <span className="hidden sm:inline-flex h-6 w-6 shrink-0 items-center justify-center rounded border border-surface-border bg-surface-elevated text-xs font-mono text-text-secondary-strong">
          {shortcut}
        </span>
      )}
    </button>
  );
}

function Shell({
  children,
  showOwnerResultsLink = false,
}: {
  children: React.ReactNode;
  showOwnerResultsLink?: boolean;
}) {
  return (
    <div className="min-h-screen bg-surface-deep px-4 pt-5 pb-24">
      <div className="mx-auto max-w-md">
        {showOwnerResultsLink && (
          <div className="mb-3 flex justify-end">
            <Link
              href="/grade/label/results"
              className="text-xs font-medium text-accent-brand hover:underline"
            >
              Helper results
            </Link>
          </div>
        )}
        {children}
      </div>
    </div>
  );
}
