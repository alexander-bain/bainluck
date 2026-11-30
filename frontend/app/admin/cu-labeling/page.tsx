"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";
import {
  buildSubmissionPayload,
  COUNTRY_OPTIONS,
  draftFromLabel,
  emptyCuDraft,
  formatEventStartSentence,
  formatPayoutDateSentence,
  formatPeerEventDate,
  formatRemainingProgress,
  normalizeRaterName,
  RATER_STORAGE_KEY,
  type CuAgreementResponse,
  type CuFactLabelDraft,
  type CuLabelSubmitResponse,
  type CuPracticeFeedback,
  type CuPracticeStatus,
  type CuQueueItem,
  type CuQueueResponse,
  type CuRole,
  type CuScope,
  type CuSplit,
} from "@/lib/cuLabeling";
import {
  applyPendingOutboxToQueue,
  clearPendingSubmissionRejection,
  createCuOutboxFlusher,
  formatPendingCountLabel,
  formatSyncCompleteMessage,
  getBrowserOnlineStatus,
  getPendingSubmissionsForRater,
  loadLastSelection,
  loadQueueWithOfflineFallback,
  removeMarketFromQueue,
  removePendingSubmissionByKey,
  saveDeviceQueue,
  saveLastSelection,
  submitOrQueueLabel,
  type CuFlushProgress,
  type CuPendingSubmission,
} from "@/lib/cuLabelingOffline";

const WHERE_CHOICES: ReadonlyArray<{
  preset: "local" | "us" | "country" | "global";
  label: string;
  rule: string;
  moreRule: string;
}> = [
  {
    preset: "local",
    label: "Local",
    rule: "One city, county, or US state.",
    moreRule:
      "One city or town anywhere in the world (Denver, Tokyo), one metro area, one US state (California governor), or a US state legislative district (Vermont House Orleans-3).",
  },
  {
    preset: "us",
    label: "US",
    rule: "NHL, NBA, MLB, NFL and college games, even when a Canadian team plays; a US company.",
    moreRule:
      "Any team or game in a US national league (use the league's country even when a Canadian team plays), US federal politics, US macro releases, Fed decisions, and US companies.",
  },
  {
    preset: "country",
    label: "One country",
    rule: "a company or league based in one other country.",
    moreRule:
      "National politics, economy, a firm or domestic sports league based in one single country outside the US (e.g. Argentina Liga Profesional -> AR, China -> CN, Premier League -> GB).",
  },
  {
    preset: "global",
    label: "Global",
    rule: "two countries or national teams against each other; a worldwide total.",
    moreRule:
      "Two or more countries or national teams against each other (even on neutral ground), international tournaments (World Cup, Champions League), and worldwide totals even for one company (Ferrari worldwide shipments).",
  },
];

const AGREEMENT_FIELD_LABELS: Record<string, string> = {
  subjects: "Names",
  event_date: "The event's own day",
  geography: "Where",
  stakes: "How much this matters",
  breadth: "How many people care",
};

const ROLE_LABELS: Record<CuRole, string> = {
  helper: "Helper (Shared 100)",
  primary: "Owner review (Alex's 100)",
  second: "Second rater (dev)",
  tiebreak: "Tie-breaker",
};

const SPLIT_LABELS: Record<CuSplit, string> = {
  practice: "Practice round (10 cards)",
  sealed: "Shared 100",
  dev: "Development set",
};

function formatSourceLabel(rawSource: string | null | undefined): string {
  const s = (rawSource || "").trim().toLowerCase();
  if (s === "polymarket") return "Polymarket";
  if (s === "kalshi") return "Kalshi";
  if (s === "odds_api") return "Odds API";
  if (s === "datagolf") return "DataGolf";
  return rawSource || "Unknown source";
}

function summarizeSubjects(
  subj: { selection_kind: string; selected: string[] } | null | undefined
): string {
  if (!subj) return "blank";
  if (subj.selection_kind === "none_of_these") return "None of these";
  if (subj.selection_kind === "not_sure") return "Not sure";
  return (subj.selected || []).join(", ") || "blank";
}

export default function CuFactLabelingPage() {
  usePageTracking({ pageType: "admin_grade", pageTitle: "Market Fact Check" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  const { secret } = useAdminAuth();

  const [raterInput, setRaterInput] = useState("");
  const [activeRater, setActiveRater] = useState("");
  const [split, setSplit] = useState<CuSplit>("practice");
  const [role, setRole] = useState<CuRole>("helper");
  const [scope, setScope] = useState<CuScope>("shared_100");
  const [index, setIndex] = useState(0);

  const [queue, setQueue] = useState<CuQueueResponse | null>(null);
  const [practiceStatus, setPracticeStatus] = useState<CuPracticeStatus | null>(null);
  const [practiceFeedback, setPracticeFeedback] = useState<CuPracticeFeedback | null>(null);
  const [agreement, setAgreement] = useState<CuAgreementResponse | null>(null);
  const [showAgreement, setShowAgreement] = useState(false);
  const [showOrganizerOptions, setShowOrganizerOptions] = useState(false);

  // Finished cards second-look drawer (#13900 Item 5)
  const [showFinishedDrawer, setShowFinishedDrawer] = useState(false);
  const [finishedFilter, setFinishedFilter] = useState<"all" | "unsure">("all");
  const [finishedItems, setFinishedItems] = useState<CuQueueItem[]>([]);
  const [loadingFinished, setLoadingFinished] = useState(false);
  const [editingItem, setEditingItem] = useState<CuQueueItem | null>(null);

  const [draft, setDraft] = useState<CuFactLabelDraft>(emptyCuDraft);
  const [geoPreset, setGeoPreset] = useState<string>("");
  const [countryInput, setCountryInput] = useState("");
  const [showAddNameBox, setShowAddNameBox] = useState(false);
  const [addNameInput, setAddNameInput] = useState("");
  const [showDayPicker, setShowDayPicker] = useState(false);
  const [showWhereMore, setShowWhereMore] = useState(false);
  const [showExamples, setShowExamples] = useState(false);

  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [isOffline, setIsOffline] = useState(false);
  const [usingDeviceCache, setUsingDeviceCache] = useState(false);
  const [pendingItems, setPendingItems] = useState<CuPendingSubmission[]>([]);
  const [syncing, setSyncing] = useState(false);
  const [syncProgress, setSyncProgress] = useState<CuFlushProgress | null>(null);
  const [syncCompleteMsg, setSyncCompleteMsg] = useState<string | null>(null);

  // Rolling pace estimate for "Card X of 100 · about M minutes left" (shown only after pace is measured)
  const cardStartAtRef = useRef<number>(Date.now());
  const durationsSecRef = useRef<number[]>([]);
  const [secondsPerCard, setSecondsPerCard] = useState<number | null>(null);
  const raterInputRef = useRef<HTMLInputElement | null>(null);
  const [checkingRater, setCheckingRater] = useState(false);
  const [pendingRaterConfirm, setPendingRaterConfirm] = useState<{
    rater: string;
    sealedFinished: number;
    practiceCompleted: number;
    unlockedSealed: boolean;
  } | null>(null);

  const secretRef = useRef(secret);
  secretRef.current = secret;
  const activeRaterRef = useRef(activeRater);
  activeRaterRef.current = activeRater;
  const splitRef = useRef(split);
  splitRef.current = split;
  const roleRef = useRef(role);
  roleRef.current = role;
  const retryTimerRef = useRef<number | null>(null);

  const restoreRaterSelection = useCallback((raterName: string) => {
    const savedSel = loadLastSelection(raterName);
    if (savedSel) {
      // Ruling 484: A keeps the held 200 sealed cards off the helper workbench.
      setSplit(savedSel.split === "dev" ? "practice" : savedSel.split);
      setRole(savedSel.role);
      setScope("shared_100");
    } else {
      setSplit("practice");
      setRole("helper");
      setScope("shared_100");
    }
  }, []);

  useEffect(() => {
    setIsOffline(!getBrowserOnlineStatus());
    try {
      const saved = window.localStorage.getItem(RATER_STORAGE_KEY);
      if (saved) {
        const norm = normalizeRaterName(saved);
        setRaterInput(norm);
        if (norm) {
          setActiveRater(norm);
          restoreRaterSelection(norm);
        }
      }
    } catch {
      // Ignore storage access errors cleanly.
    }
  }, [restoreRaterSelection]);

  useEffect(() => {
    return () => {
      if (retryTimerRef.current !== null && typeof window !== "undefined") {
        window.clearTimeout(retryTimerRef.current);
      }
    };
  }, []);

  const flusher = useMemo(
    () =>
      createCuOutboxFlusher({
        sendLabel: (payload) => {
          const currentSecret = secretRef.current;
          if (!currentSecret) {
            return Promise.reject(new Error("Missing admin session"));
          }
          return adminFetchJSON<CuLabelSubmitResponse>("/api/admin/cu-labeling/label", currentSecret, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        },
      }),
    []
  );

  const flushWaitingAnswers = useCallback(async () => {
    const currentRater = activeRaterRef.current;
    const currentSecret = secretRef.current;
    if (!currentRater || !currentSecret) return;
    if (!getBrowserOnlineStatus()) {
      setIsOffline(true);
      setPendingItems(getPendingSubmissionsForRater(currentRater));
      return;
    }

    if (retryTimerRef.current !== null && typeof window !== "undefined") {
      window.clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }

    const beforePending = getPendingSubmissionsForRater(currentRater);
    if (beforePending.length === 0) return;

    setSyncing(true);
    setSyncProgress(null);
    setSyncCompleteMsg(null);
    try {
      const res = await flusher.flush({
        rater: currentRater,
        onProgress: (p) => setSyncProgress(p),
      });
      const afterPending = getPendingSubmissionsForRater(currentRater);
      setPendingItems(afterPending);

      if (res.latestPracticeStatus) {
        setPracticeStatus(res.latestPracticeStatus);
      }
      if (res.sentCount > 0) {
        setErrorMsg(null);
        setQueue((prev) => {
          if (!prev) return prev;
          const sentSet = new Set(res.sentMarketIds);
          const nextItems = (prev.items || []).filter((it) => !sentSet.has(it.market_id));
          const updated: CuQueueResponse = {
            ...prev,
            completed_by_rater: prev.completed_by_rater + res.sentCount,
            ...(prev.own_revision_summary
              ? {
                  own_revision_summary: {
                    ...prev.own_revision_summary,
                    total_finished: prev.own_revision_summary.total_finished + res.sentCount,
                  },
                }
              : {}),
            items: nextItems,
            remaining: nextItems.length,
            practice_status: res.latestPracticeStatus ?? prev.practice_status,
          };
          saveDeviceQueue(updated);
          return updated;
        });
      }

      if (res.stoppedReason === "completed" && afterPending.length === 0) {
        setIsOffline(false);
        setSyncCompleteMsg(formatSyncCompleteMessage(res.sentCount));
        if (res.sentCount > 0) {
          setStatusMsg(null);
          if (splitRef.current === "practice" && res.latestPracticeFeedback) {
            setPracticeFeedback(res.latestPracticeFeedback);
          }
        }
      } else if (res.stoppedReason === "rate_limited") {
        setIsOffline(false);
        const waitSec = res.retryAfterSeconds ?? 3;
        setStatusMsg(`Sending... waiting ${waitSec}s before retrying cleanly.`);
        if (typeof window !== "undefined") {
          retryTimerRef.current = window.setTimeout(() => {
            void flushWaitingAnswers();
          }, waitSec * 1000);
        }
      } else if (res.stoppedReason === "offline") {
        setIsOffline(true);
      } else if (res.stoppedReason === "auth_required") {
        setErrorMsg(res.errorMessage);
      }
    } finally {
      setSyncing(false);
      setSyncProgress(null);
    }
  }, [flusher]);

  useEffect(() => {
    const handleOffline = () => {
      setIsOffline(true);
      setSyncCompleteMsg(null);
    };
    const handleOnline = () => {
      setIsOffline(false);
      void flushWaitingAnswers();
    };
    window.addEventListener("offline", handleOffline);
    window.addEventListener("online", handleOnline);
    return () => {
      window.removeEventListener("offline", handleOffline);
      window.removeEventListener("online", handleOnline);
    };
  }, [flushWaitingAnswers]);

  const loadFinishedCards = useCallback(
    async (opts?: { openDrawer?: boolean }) => {
      if (!secret || !activeRater) return;
      if (opts?.openDrawer) setShowFinishedDrawer(true);
      setLoadingFinished(true);
      try {
        const effectiveRole: CuRole = split === "practice" ? "helper" : role;
        const res = await adminFetchJSON<CuQueueResponse>(
          `/api/admin/cu-labeling/queue?split=${split}&role=${effectiveRole}&scope=${scope}&rater=${encodeURIComponent(activeRater)}&include_completed=true`,
          secret
        );
        const doneOnly = (res.items || []).filter((it) => it.own_label !== null);
        setFinishedItems(doneOnly);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Could not load finished cards");
      } finally {
        setLoadingFinished(false);
      }
    },
    [secret, activeRater, split, role, scope]
  );

  const loadData = useCallback(async () => {
    if (!secret || !activeRater) return;
    setLoading(true);
    setErrorMsg(null);
    setPracticeFeedback(null);
    setEditingItem(null);
    try {
      const effectiveRole: CuRole = split === "practice" ? "helper" : role;
      if (getBrowserOnlineStatus() && getPendingSubmissionsForRater(activeRater).length > 0) {
        await flushWaitingAnswers();
      }
      const loadRes = await loadQueueWithOfflineFallback({
        rater: activeRater,
        split,
        role: effectiveRole,
        scope,
        isOnline: getBrowserOnlineStatus(),
        fetchQueue: () =>
          adminFetchJSON<CuQueueResponse>(
            `/api/admin/cu-labeling/queue?split=${split}&role=${effectiveRole}&scope=${scope}&rater=${encodeURIComponent(activeRater)}`,
            secret
          ),
      });

      setQueue(loadRes.queue);
      setUsingDeviceCache(loadRes.fromDeviceCache);
      setIsOffline(loadRes.offline);
      setPendingItems(getPendingSubmissionsForRater(activeRater));
      if (loadRes.queue?.practice_status) {
        setPracticeStatus(loadRes.queue.practice_status);
      }
      setIndex(0);
      setDraft(emptyCuDraft());
      setGeoPreset("");
      setCountryInput("");
      setShowAddNameBox(false);
      setAddNameInput("");
      setShowDayPicker(false);
      cardStartAtRef.current = Date.now();

      if (loadRes.queue && !loadRes.offline) {
        saveLastSelection({ rater: activeRater, split, role: effectiveRole, scope });
      }

      if (!loadRes.queue && loadRes.offline) {
        setAgreement(null);
        setErrorMsg(
          "No connection and this set is not saved on your device yet. Reconnect once to load its cards."
        );
      } else if (split !== "practice" && !loadRes.offline) {
        try {
          const ag = await adminFetchJSON<CuAgreementResponse>(
            `/api/admin/cu-labeling/agreement?split=${split}`,
            secret
          );
          setAgreement(ag);
        } catch {
          // Agreement report is advisory; never block card labeling.
        }
      } else {
        setAgreement(null);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load queue");
    } finally {
      setLoading(false);
    }
  }, [secret, activeRater, split, role, scope, flushWaitingAnswers]);

  useEffect(() => {
    if (secret && activeRater) {
      void loadData();
    }
  }, [secret, activeRater, loadData]);

  const items = queue?.items || [];
  const activeCard = editingItem || items[index] || null;
  const activePrStatus = practiceStatus ?? queue?.practice_status ?? null;
  const unlockedSealed = Boolean(activePrStatus?.unlocked_sealed);
  const practiceDone = activePrStatus?.completed ?? 0;
  const practiceCorrect = activePrStatus?.correct ?? 0;
  const practiceRequired = activePrStatus?.required ?? 10;
  const practicePassThreshold = activePrStatus?.pass_threshold ?? 8;
  const practiceNeedsRetry = Boolean(activePrStatus?.needs_retry);

  const practiceCardNumber = useMemo(() => {
    if (!activeCard) return index + 1;
    const ids = activePrStatus?.practice_card_ids || [];
    const pos = ids.indexOf(activeCard.market_id);
    return pos >= 0 ? pos + 1 : index + 1;
  }, [activeCard, activePrStatus?.practice_card_ids, index]);

  const progressLine = useMemo(() => {
    if (editingItem) {
      return `Second look · Market ${editingItem.market_id}`;
    }
    if (split === "practice") {
      return `Practice card ${practiceCardNumber} of ${practiceRequired} · ${practiceCorrect} right (need ${practicePassThreshold})`;
    }
    if (!queue) return "";
    return formatRemainingProgress({
      completedCount: queue.completed_by_rater,
      totalInScope: queue.total_in_scope,
      remainingCount: Math.max(1, items.length - index),
      secondsPerCard,
    });
  }, [
    editingItem,
    split,
    practiceCardNumber,
    practiceRequired,
    practiceCorrect,
    practicePassThreshold,
    queue,
    items.length,
    index,
    secondsPerCard,
  ]);

  const payoutDateSentence = useMemo(
    () => formatPayoutDateSentence(activeCard?.resolution_date, activeCard?.source),
    [activeCard?.resolution_date, activeCard?.source]
  );
  const eventStartSentence = useMemo(
    () => formatEventStartSentence(activeCard?.linked_start),
    [activeCard?.linked_start]
  );

  const currentGeography = useMemo(() => {
    if (geoPreset === "country") {
      return countryInput.trim();
    }
    return geoPreset;
  }, [geoPreset, countryInput]);

  useEffect(() => {
    setDraft((d) => ({ ...d, geography: currentGeography }));
  }, [currentGeography]);

  const resetFormState = () => {
    setDraft(emptyCuDraft());
    setGeoPreset("");
    setCountryInput("");
    setShowAddNameBox(false);
    setAddNameInput("");
    setShowDayPicker(false);
    cardStartAtRef.current = Date.now();
  };

  const activateRater = (norm: string, nextSplitOverride?: CuSplit) => {
    setPendingRaterConfirm(null);
    setErrorMsg(null);
    setStatusMsg(null);
    setSyncCompleteMsg(null);
    durationsSecRef.current = [];
    setSecondsPerCard(null);
    setActiveRater(norm);
    if (nextSplitOverride) {
      setSplit(nextSplitOverride);
      setScope("shared_100");
    } else if (!showOrganizerOptions && role === "helper") {
      restoreRaterSelection(norm);
    }
    try {
      window.localStorage.setItem(RATER_STORAGE_KEY, norm);
    } catch {
      // Non-fatal.
    }
  };

  const applyTypedName = async (e: React.FormEvent) => {
    e.preventDefault();
    const norm = normalizeRaterName(raterInput);
    if (!norm || norm.length > 64) {
      setErrorMsg("Enter your name (1-64 characters).");
      return;
    }
    setErrorMsg(null);
    setPendingRaterConfirm(null);
    if (!secret || !getBrowserOnlineStatus() || showOrganizerOptions || role !== "helper") {
      activateRater(norm);
      return;
    }

    setCheckingRater(true);
    try {
      const probe = await adminFetchJSON<CuQueueResponse>(
        `/api/admin/cu-labeling/queue?split=sealed&role=helper&scope=shared_100&rater=${encodeURIComponent(norm)}&limit=1`,
        secret
      );
      const sealedFinished = probe.completed_by_rater || 0;
      const practiceCompleted = probe.practice_status?.completed || 0;
      if (sealedFinished > 0 || practiceCompleted > 0) {
        setPendingRaterConfirm({
          rater: norm,
          sealedFinished,
          practiceCompleted,
          unlockedSealed: Boolean(probe.practice_status?.unlocked_sealed),
        });
        return;
      }
      activateRater(norm, probe.practice_status?.unlocked_sealed ? "sealed" : "practice");
    } catch {
      activateRater(norm);
    } finally {
      setCheckingRater(false);
    }
  };

  const handleSelectSplit = (nextSplit: CuSplit) => {
    if (nextSplit === "sealed" && activeRater && !unlockedSealed && role === "helper") {
      setErrorMsg(
        `Pass the practice round first (${practiceCorrect}/${practiceRequired} right — need ${practicePassThreshold}) to open Shared 100.`
      );
      return;
    }
    setErrorMsg(null);
    setStatusMsg(null);
    setPracticeFeedback(null);
    setEditingItem(null);
    setSplit(nextSplit);
  };

  // Item 1: tapping a chip keeps typed custom names intact!
  const toggleCandidate = (candidate: string) => {
    setDraft((prev) => {
      const exists = prev.selectedCandidates.includes(candidate);
      const next = exists
        ? prev.selectedCandidates.filter((c) => c !== candidate)
        : [...prev.selectedCandidates, candidate];
      return { ...prev, subjectMode: "candidate", selectedCandidates: next };
    });
  };

  // Item 1: adding a typed name keeps all picked chips intact!
  const handleAddCustomName = () => {
    const clean = addNameInput.trim().replace(/\s+/g, " ");
    if (!clean) return;
    setDraft((prev) => {
      const exists = prev.customSubjects.some(
        (item) => item.toLowerCase() === clean.toLowerCase()
      );
      const nextCustom = exists ? prev.customSubjects : [...prev.customSubjects, clean];
      return {
        ...prev,
        subjectMode: "candidate",
        customSubjects: nextCustom,
      };
    });
    setAddNameInput("");
  };

  const removeCustomName = (name: string) => {
    setDraft((prev) => ({
      ...prev,
      customSubjects: prev.customSubjects.filter((item) => item !== name),
    }));
  };

  const handleOpenFinishedForEdit = (item: CuQueueItem) => {
    const restored = draftFromLabel(item.own_label, item.subject_candidates);
    setDraft(restored.draft);
    setGeoPreset(restored.geoPreset);
    setCountryInput(restored.countryInput);
    setShowAddNameBox(restored.draft.customSubjects.length > 0);
    setAddNameInput("");
    setShowDayPicker(
      restored.draft.eventDateMode === "date" &&
        !(item.date_candidates || []).some((d) => d.date === restored.draft.eventDate)
    );
    setEditingItem(item);
    setPracticeFeedback(null);
    setErrorMsg(null);
    setShowFinishedDrawer(false);
  };

  const advanceQueueAfterSubmit = (
    marketId: number,
    opts: { incrementCompletedOnServer: boolean; updatedPracticeStatus?: CuPracticeStatus | null }
  ) => {
    if (!queue) return;
    const baseQueue: CuQueueResponse = opts.updatedPracticeStatus
      ? { ...queue, practice_status: opts.updatedPracticeStatus }
      : queue;
    const updated = removeMarketFromQueue(baseQueue, marketId, {
      incrementCompletedOnServer: opts.incrementCompletedOnServer,
    });
    const nextWithPending = applyPendingOutboxToQueue(
      updated,
      getPendingSubmissionsForRater(activeRater)
    );
    saveDeviceQueue(nextWithPending);
    setQueue(nextWithPending);
    setIndex((prev) => Math.min(prev, Math.max(0, nextWithPending.items.length - 1)));
  };

  const recordCardPace = () => {
    const elapsedSec = Math.max(5, Math.min(240, (Date.now() - cardStartAtRef.current) / 1000));
    durationsSecRef.current = [...durationsSecRef.current.slice(-19), elapsedSec];
    if (durationsSecRef.current.length < 2) {
      return;
    }
    const sorted = [...durationsSecRef.current].sort((a, b) => a - b);
    const mid = sorted[Math.floor(sorted.length / 2)];
    setSecondsPerCard(Math.round(mid));
  };

  const handleSubmit = async () => {
    if (!activeCard || !secret || !activeRater) return;
    setErrorMsg(null);
    setStatusMsg(null);
    setSyncCompleteMsg(null);

    // If the user typed a name into the "Add a name" box without pressing Add, include it cleanly.
    let draftToSubmit = draft;
    const pendingCustom = addNameInput.trim().replace(/\s+/g, " ");
    if (pendingCustom && draft.subjectMode !== "none_of_these" && draft.subjectMode !== "not_sure") {
      const exists = draft.customSubjects.some(
        (item) => item.toLowerCase() === pendingCustom.toLowerCase()
      );
      draftToSubmit = {
        ...draft,
        subjectMode: "candidate",
        customSubjects: exists ? draft.customSubjects : [...draft.customSubjects, pendingCustom],
      };
    }

    const effectiveRole: CuRole = split === "practice" ? "helper" : role;
    const built = buildSubmissionPayload({
      split,
      role: effectiveRole,
      rater: activeRater,
      marketId: activeCard.market_id,
      draft: draftToSubmit,
    });
    if (!built.ok) {
      setErrorMsg(built.error);
      return;
    }

    setSubmitting(true);
    try {
      const res = await submitOrQueueLabel({
        split,
        role: effectiveRole,
        rater: activeRater,
        marketId: activeCard.market_id,
        title: activeCard.title,
        payload: built.payload,
        isOnline: getBrowserOnlineStatus(),
        flusher,
        sendLabel: (payload) =>
          adminFetchJSON<CuLabelSubmitResponse>("/api/admin/cu-labeling/label", secret, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          }),
      });

      const raterPending = getPendingSubmissionsForRater(activeRater);
      setPendingItems(raterPending);

      if (res.outcome === "storage_refused") {
        setErrorMsg(res.errorMessage);
        return;
      }

      if (res.outcome === "sent") {
        setIsOffline(false);
        recordCardPace();
        if (res.response.practice_status) {
          setPracticeStatus(res.response.practice_status);
        }
        if (editingItem) {
          const revCount = res.response.label?.revision_count ?? 0;
          const changed = res.response.label?.changed_fields ?? [];
          setEditingItem(null);
          resetFormState();
          setStatusMsg(
            changed.length > 0
              ? `Updated card ${activeCard.market_id} (${changed.length} ${changed.length === 1 ? "answer" : "answers"} changed from first pass; first answers kept).`
              : `Saved second look for card ${activeCard.market_id} (revisions recorded: ${revCount}).`
          );
          if (showFinishedDrawer) {
            void loadFinishedCards();
          }
          return;
        }

        advanceQueueAfterSubmit(activeCard.market_id, {
          incrementCompletedOnServer: true,
          updatedPracticeStatus: res.response.practice_status,
        });
        resetFormState();
        if (split === "practice" && res.response.practice_feedback) {
          setPracticeFeedback(res.response.practice_feedback);
          const prSt = res.response.practice_status;
          setStatusMsg(
            `Saved (${prSt?.correct ?? practiceCorrect} right of ${prSt?.completed ?? practiceDone + 1}; pass at ${practicePassThreshold}).`
          );
        } else {
          setStatusMsg(null);
        }
      } else if (res.outcome === "queued_offline") {
        recordCardPace();
        if (editingItem) {
          setEditingItem(null);
        } else {
          advanceQueueAfterSubmit(activeCard.market_id, {
            incrementCompletedOnServer: false,
          });
        }
        resetFormState();
        if (res.rateLimited) {
          setIsOffline(false);
          const waitSec = res.retryAfterSeconds ?? 3;
          setStatusMsg(`Sending... saved safely and retrying in ${waitSec}s.`);
          if (typeof window !== "undefined") {
            retryTimerRef.current = window.setTimeout(() => {
              void flushWaitingAnswers();
            }, waitSec * 1000);
          }
        } else {
          setIsOffline(true);
          setPracticeFeedback(null);
          setStatusMsg(
            `Saved on device (${formatPendingCountLabel(raterPending.length)}).`
          );
        }
      } else {
        if (editingItem) {
          setEditingItem(null);
        } else {
          advanceQueueAfterSubmit(activeCard.market_id, {
            incrementCompletedOnServer: false,
          });
        }
        resetFormState();
        setStatusMsg(`Already saved for market ${activeCard.market_id} — moved to the next card.`);
      }
    } catch (err) {
      if (isAdminAuthError(err)) {
        setErrorMsg(
          "Your admin session expired — sign in again to send answers. Your filled card is still here."
        );
      } else {
        setErrorMsg("That did not save — your answers are still here, tap Save again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleRetrySinglePending = async (entry: CuPendingSubmission) => {
    clearPendingSubmissionRejection(entry.key);
    setPendingItems(getPendingSubmissionsForRater(activeRater));
    await flushWaitingAnswers();
  };

  const handleSetAsidePending = (entry: CuPendingSubmission) => {
    removePendingSubmissionByKey(entry.key);
    setPendingItems(getPendingSubmissionsForRater(activeRater));
  };

  const handleAdvanceAfterPracticeFeedback = async () => {
    setPracticeFeedback(null);
    setStatusMsg(null);
    if (unlockedSealed) {
      setSplit("sealed");
    } else if (items.length === 0) {
      await loadData();
    }
  };

  const filteredFinishedItems = useMemo(() => {
    if (finishedFilter === "unsure") {
      return finishedItems.filter((it) => Boolean(it.own_label?.flagged_unsure));
    }
    return finishedItems;
  }, [finishedItems, finishedFilter]);

  const totalRejectedPending = pendingItems.filter((p) => Boolean(p.rejectedError)).length;
  const waitingToSendCount = pendingItems.length - totalRejectedPending;

  return (
    <div className="w-full max-w-4xl mx-auto px-4 sm:px-6 pb-12 space-y-5 text-text-primary">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-text-primary">Market Fact Check</h1>
          <p className="text-sm font-medium text-text-primary">
            Type your name, pass the 10-card practice (8/10), then label the Shared 100.
          </p>
        </div>
        {activeRater && (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => {
                if (showFinishedDrawer) {
                  setShowFinishedDrawer(false);
                } else {
                  void loadFinishedCards({ openDrawer: true });
                }
              }}
              className="min-h-[44px] px-3.5 py-2 text-sm font-semibold rounded-lg border border-surface-border bg-surface-card text-text-primary hover:border-accent-brand"
            >
              {showFinishedDrawer
                ? "Hide finished"
                : `My finished (${queue?.own_revision_summary?.total_finished ?? queue?.completed_by_rater ?? 0})`}
            </button>
            {split !== "practice" && (
              <button
                type="button"
                onClick={() => setShowAgreement((v) => !v)}
                className="min-h-[44px] px-3.5 py-2 text-sm font-semibold rounded-lg border border-surface-border bg-surface-card text-text-primary hover:border-accent-brand"
              >
                {showAgreement ? "Hide agreement" : "Agreement report"}
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowOrganizerOptions((v) => !v)}
              className="min-h-[44px] px-3.5 py-2 text-sm font-medium rounded-lg border border-surface-border bg-surface-elevated text-text-primary"
            >
              {showOrganizerOptions ? "Hide options" : "Organizer options"}
            </button>
          </div>
        )}
      </div>

      {/* Simple rater identity entry (helper-first) */}
      <div className="bg-surface-card border border-surface-border rounded-xl p-4 space-y-3">
        <form onSubmit={(e) => void applyTypedName(e)} className="flex flex-wrap items-end gap-3">
          <div className="flex-1 min-w-[220px]">
            <label className="block text-sm font-semibold text-text-primary mb-1">
              Your name
            </label>
            <input
              ref={raterInputRef}
              type="text"
              value={raterInput}
              onChange={(e) => {
                setRaterInput(e.target.value);
                if (pendingRaterConfirm) setPendingRaterConfirm(null);
              }}
              placeholder="Type your name"
              maxLength={64}
              className="w-full min-h-[48px] px-3.5 py-2 text-base bg-surface-deep border border-surface-border rounded-lg text-text-primary focus:outline-none focus:ring-2 focus:ring-accent-brand"
            />
          </div>
          <button
            type="submit"
            disabled={checkingRater}
            className="min-h-[48px] px-5 py-2.5 text-base font-semibold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90 disabled:opacity-60 transition-opacity"
          >
            {checkingRater ? "Checking..." : "Start"}
          </button>
        </form>

        {pendingRaterConfirm && (
          <div
            data-testid="cu-rater-continue-confirm"
            className="p-3.5 rounded-lg border border-accent-warning bg-surface-elevated space-y-2.5"
          >
            <div className="text-base font-bold text-text-primary">
              {pendingRaterConfirm.sealedFinished > 0
                ? `Continue as ${pendingRaterConfirm.rater} (${pendingRaterConfirm.sealedFinished} finished)?`
                : `Continue as ${pendingRaterConfirm.rater} (${pendingRaterConfirm.practiceCompleted} practice cards finished)?`}
            </div>
            <p className="text-sm text-text-primary">
              Another person with the same name would step on these answers. Pick continue only if those cards are yours.
            </p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() =>
                  activateRater(
                    pendingRaterConfirm.rater,
                    pendingRaterConfirm.unlockedSealed ? "sealed" : "practice"
                  )
                }
                className="min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90"
              >
                Continue as {pendingRaterConfirm.rater}
              </button>
              <button
                type="button"
                onClick={() => {
                  setPendingRaterConfirm(null);
                  setRaterInput("");
                  window.setTimeout(() => raterInputRef.current?.focus(), 0);
                }}
                className="min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border border-surface-border bg-surface-card text-text-primary hover:border-accent-brand"
              >
                Use a different name
              </button>
            </div>
          </div>
        )}

        {/* Visible simple set switcher: Practice vs Shared 100 */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => handleSelectSplit("practice")}
            className={`min-h-[44px] px-4 py-2 text-sm font-semibold rounded-lg border ${
              split === "practice"
                ? "bg-accent-brand text-text-inverse border-accent-brand"
                : "bg-surface-deep text-text-primary border-surface-border"
            }`}
          >
            Practice ({practiceCorrect}/{practiceRequired} right)
          </button>
          <button
            type="button"
            onClick={() => handleSelectSplit("sealed")}
            aria-disabled={Boolean(activeRater && !unlockedSealed && role === "helper")}
            className={`min-h-[44px] px-4 py-2 text-sm font-semibold rounded-lg border ${
              split === "sealed"
                ? "bg-accent-brand text-text-inverse border-accent-brand"
                : activeRater && !unlockedSealed && role === "helper"
                  ? "bg-surface-elevated text-text-secondary border-surface-border opacity-75"
                  : "bg-surface-deep text-text-primary border-surface-border"
            }`}
          >
            {activeRater && !unlockedSealed && role === "helper"
              ? `Shared 100 (pass ${practicePassThreshold}/10 practice first)`
              : "Shared 100"}
          </button>
          {progressLine && (
            <span className="sm:ml-auto text-sm font-semibold text-text-primary">
              {progressLine}
            </span>
          )}
        </div>

        {/* Organizer options tucked behind disclosure so helpers only type name and start */}
        {showOrganizerOptions && (
          <div className="pt-3 border-t border-surface-border flex flex-wrap items-center gap-3 text-sm">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-semibold text-text-primary">Role:</span>
              {(["helper", "tiebreak", "primary"] as const).map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => setRole(opt)}
                  className={`min-h-[40px] px-3 py-1.5 rounded-lg border ${
                    role === opt
                      ? "bg-accent-brand text-text-inverse border-accent-brand font-semibold"
                      : "bg-surface-deep text-text-primary border-surface-border"
                  }`}
                >
                  {ROLE_LABELS[opt]}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Second-look drawer: reopen own finished cards (Item 5) */}
      {showFinishedDrawer && (
        <div
          data-testid="cu-finished-drawer"
          className="bg-surface-card border border-surface-border rounded-xl p-4 space-y-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-bold text-text-primary">
              My finished cards ({finishedItems.length})
            </h2>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setFinishedFilter("all")}
                className={`min-h-[38px] px-3 py-1 text-sm font-semibold rounded-lg border ${
                  finishedFilter === "all"
                    ? "bg-accent-brand text-text-inverse border-accent-brand"
                    : "bg-surface-deep text-text-primary border-surface-border"
                }`}
              >
                All ({finishedItems.length})
              </button>
              <button
                type="button"
                onClick={() => setFinishedFilter("unsure")}
                className={`min-h-[38px] px-3 py-1 text-sm font-semibold rounded-lg border ${
                  finishedFilter === "unsure"
                    ? "bg-accent-brand text-text-inverse border-accent-brand"
                    : "bg-surface-deep text-text-primary border-surface-border"
                }`}
              >
                Flagged not sure ({finishedItems.filter((it) => it.own_label?.flagged_unsure).length})
              </button>
            </div>
          </div>
          {loadingFinished ? (
            <div className="text-sm text-text-primary">Loading finished cards...</div>
          ) : filteredFinishedItems.length === 0 ? (
            <div className="text-sm text-text-primary">No matching finished cards yet.</div>
          ) : (
            <div className="max-h-72 overflow-y-auto divide-y divide-surface-border border border-surface-border rounded-lg">
              {filteredFinishedItems.map((it) => {
                const changed = it.own_label?.changed_fields || [];
                const flagged = Boolean(it.own_label?.flagged_unsure);
                return (
                  <button
                    key={it.market_id}
                    type="button"
                    onClick={() => handleOpenFinishedForEdit(it)}
                    className="w-full text-left px-3.5 py-3 bg-surface-deep hover:bg-surface-elevated flex flex-wrap items-center justify-between gap-2"
                  >
                    <span className="text-sm font-medium text-text-primary">
                      #{it.market_id} — {it.title}
                    </span>
                    <span className="flex items-center gap-2 text-xs font-semibold">
                      {flagged && (
                        <span className="px-2 py-0.5 rounded-full border border-accent-warning text-accent-warning bg-surface-card">
                          Not sure
                        </span>
                      )}
                      {changed.length > 0 && (
                        <span className="px-2 py-0.5 rounded-full border border-accent-brand text-accent-brand bg-surface-card">
                          {changed.length} changed
                        </span>
                      )}
                      <span className="text-accent-brand">Reopen →</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Agreement report (486: B — 2 helpers on facts, owner taste key + revision summary) */}
      {showAgreement && agreement && (
        <div
          data-testid="cu-agreement-report"
          className="bg-surface-card border border-surface-border rounded-xl p-4 sm:p-5 space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-bold text-text-primary">
              Agreement report ({SPLIT_LABELS[split]})
            </h2>
            <span className="text-sm font-medium text-text-primary">
              Paired by helpers: {agreement.paired_markets} · Waiting for tie-break:{" "}
              {agreement.needs_tiebreak} · Resolved: {agreement.resolved_tiebreaks}
            </span>
          </div>

          <div className="overflow-x-auto max-w-full">
            <table className="w-full text-sm border-collapse">
              <thead>
                <tr className="border-b border-surface-border text-text-primary text-left">
                  <th className="py-2 pr-3">Question</th>
                  <th className="py-2 pr-3">Agreed</th>
                  <th className="py-2 pr-3">Paired</th>
                  <th className="py-2 pr-3">Rate</th>
                  <th className="py-2">Key rule</th>
                </tr>
              </thead>
              <tbody>
                {agreement.fields.map((f) => (
                  <tr key={f.field} className="border-b border-surface-border">
                    <td className="py-2 pr-3 font-semibold text-text-primary">
                      {AGREEMENT_FIELD_LABELS[f.field] || f.field}
                    </td>
                    <td className="py-2 pr-3">{f.agreed}</td>
                    <td className="py-2 pr-3">{f.total}</td>
                    <td className="py-2 pr-3 font-semibold">
                      {f.agreement_rate === null ? "—" : `${(f.agreement_rate * 100).toFixed(1)}%`}
                    </td>
                    <td className="py-2 text-text-primary">
                      {f.taste_key_source === "owner"
                        ? "Owner's 100 stands as key"
                        : f.below_80_pct
                          ? "Below 80% — held back"
                          : f.tiebreak_allowed
                            ? "Two helpers + tie-break"
                            : "Within 1 step"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {agreement.taste_comparison && (
            <div className="space-y-2 pt-2 border-t border-surface-border">
              <div className="text-sm font-bold text-text-primary">
                Taste ratings: owner&apos;s key beside helpers ({agreement.taste_comparison.owner_taste_cards} owner cards)
              </div>
              <div className="flex flex-wrap gap-4 text-sm text-text-primary">
                {agreement.taste_comparison.fields.map((tf) => (
                  <span key={tf.field}>
                    <strong>{AGREEMENT_FIELD_LABELS[tf.field]}:</strong>{" "}
                    {tf.within_1_rate === null
                      ? `${tf.owner_answered} owner cards`
                      : `${tf.within_1_of_owner}/${tf.helper_comparisons} helper ratings within 1 of owner (${(tf.within_1_rate * 100).toFixed(0)}%)`}
                  </span>
                ))}
              </div>
              {agreement.taste_comparison.samples.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs border-collapse">
                    <thead>
                      <tr className="border-b border-surface-border text-left text-text-primary">
                        <th className="py-1.5 pr-3">Market</th>
                        <th className="py-1.5 pr-3">Owner key</th>
                        <th className="py-1.5">Helpers beside owner</th>
                      </tr>
                    </thead>
                    <tbody>
                      {agreement.taste_comparison.samples.slice(0, 8).map((s) => (
                        <tr key={s.market_id} className="border-b border-surface-border">
                          <td className="py-1.5 pr-3 font-medium text-text-primary">
                            #{s.market_id} {s.title ? `· ${s.title}` : ""}
                          </td>
                          <td className="py-1.5 pr-3 font-semibold text-text-primary">
                            matters {s.owner.stakes ?? "—"} / audience {s.owner.breadth ?? "—"}
                          </td>
                          <td className="py-1.5 text-text-primary">
                            {s.helpers
                              .map(
                                (h) =>
                                  `${h.rater || "Helper"}: ${h.stakes ?? "—"}/${h.breadth ?? "—"}`
                              )
                              .join(" · ")}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {agreement.revision_summary && (
            <div className="pt-2 border-t border-surface-border text-sm text-text-primary flex flex-wrap gap-4">
              <span>
                <strong>Second look revisions:</strong> {agreement.revision_summary.cards_revised} cards revised ·{" "}
                {agreement.revision_summary.answers_changed} answers changed
              </span>
              <span>
                <strong>Flagged not sure:</strong> {agreement.revision_summary.flagged_unsure_count}
              </span>
            </div>
          )}

          {(agreement.event_date_disagreements_total ?? 0) > 0 && (
            <div
              data-testid="cu-date-unknown-disagreements"
              className="text-sm text-text-primary"
            >
              <strong>Day disagreements:</strong> {agreement.event_date_unknown_disagreements ?? 0} of{" "}
              {agreement.event_date_disagreements_total} are one helper giving an answer vs &quot;It has a date, I don&apos;t know it&quot;.
            </div>
          )}

          {agreement.extra_helper_markets && agreement.extra_helper_markets.length > 0 && (
            <div
              data-testid="cu-extra-helper-markets"
              className="pt-3 border-t border-surface-border space-y-2"
            >
              <div className="text-sm font-bold text-accent-warning">
                Markets with more than two helper names ({agreement.extra_helper_markets.length})
              </div>
              <ul className="space-y-1 text-xs text-text-primary">
                {agreement.extra_helper_markets.map((m) => (
                  <li key={m.market_id}>
                    <strong>Market #{m.market_id}</strong>
                    {m.title ? ` (${m.title})` : ""}: paired {m.paired_helpers.join(" & ")}; extra helper:{" "}
                    {m.extra_helpers.join(", ")}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {/* Offline / waiting / 429 sending banner */}
      {(isOffline || usingDeviceCache || waitingToSendCount > 0 || syncing) && (
        <div
          data-testid="cu-pending-sync-banner"
          className="px-4 py-3 rounded-lg border border-accent-warning bg-surface-card text-text-primary text-sm flex flex-wrap items-center justify-between gap-3"
        >
          <div className="space-y-1">
            <div className="font-semibold">
              {syncing
                ? syncProgress
                  ? `Sending (${syncProgress.index} of ${syncProgress.total})...`
                  : "Sending..."
                : isOffline
                  ? "No connection — keeping answers on this device"
                  : formatPendingCountLabel(waitingToSendCount)}
            </div>
            <div className="text-sm text-text-primary">
              Keep this tab open while offline — your answers stay saved on this device, but this page cannot reload without a connection.
            </div>
          </div>
          {!isOffline && !syncing && waitingToSendCount > 0 && (
            <button
              type="button"
              onClick={() => void flushWaitingAnswers()}
              className="min-h-[44px] px-4 py-2 text-sm font-semibold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90"
            >
              Send now
            </button>
          )}
        </div>
      )}

      {/* Named permanently rejected answers kept aside without blocking anything behind them */}
      {totalRejectedPending > 0 && (
        <div
          data-testid="cu-rejected-pending-banner"
          className="px-4 py-3 rounded-lg border border-accent-danger bg-surface-card text-text-primary text-sm space-y-2"
        >
          <div className="font-bold text-accent-danger">
            {totalRejectedPending === 1
              ? "1 saved answer was refused by the server"
              : `${totalRejectedPending} saved answers were refused by the server`}
          </div>
          <div className="space-y-2">
            {pendingItems
              .filter((item) => Boolean(item.rejectedError))
              .map((item) => (
                <div
                  key={item.key}
                  className="p-3 rounded-lg border border-surface-border bg-surface-deep flex flex-wrap items-center justify-between gap-2"
                >
                  <div>
                    <div className="font-semibold">
                      Market #{item.marketId} — {item.title}
                    </div>
                    <div className="text-sm text-accent-danger">{item.rejectedError}</div>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => void handleRetrySinglePending(item)}
                      className="min-h-[40px] px-3 py-1.5 text-sm font-semibold rounded-lg bg-accent-brand text-text-inverse"
                    >
                      Retry
                    </button>
                    <button
                      type="button"
                      onClick={() => handleSetAsidePending(item)}
                      className="min-h-[40px] px-3 py-1.5 text-sm font-semibold rounded-lg border border-surface-border bg-surface-card text-text-primary"
                    >
                      Set aside
                    </button>
                  </div>
                </div>
              ))}
          </div>
        </div>
      )}

      {syncCompleteMsg && pendingItems.length === 0 && (
        <div
          data-testid="cu-sync-complete-banner"
          className="px-4 py-2.5 rounded-lg border border-accent-brand bg-surface-card text-text-primary text-sm font-medium"
        >
          {syncCompleteMsg}
        </div>
      )}

      {errorMsg && (
        <div className="px-4 py-3 rounded-lg border border-accent-danger bg-surface-card text-accent-danger text-sm font-medium">
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div className="px-4 py-3 rounded-lg border border-accent-brand bg-surface-card text-text-primary text-sm font-medium">
          {statusMsg}
        </div>
      )}

      {!activeRater ? (
        <div className="bg-surface-card border border-surface-border rounded-xl p-6 text-base text-text-primary">
          Type your name above and tap <strong>Start</strong> to begin the 10-card practice round.
        </div>
      ) : loading ? (
        <div className="bg-surface-card border border-surface-border rounded-xl p-6 text-base text-text-primary animate-pulse">
          Loading cards...
        </div>
      ) : queue && !queue.dataset_file_present ? (
        <div
          data-testid="cu-labeling-missing-dataset"
          className="bg-surface-card border border-accent-warning rounded-xl p-6 space-y-2 text-sm"
        >
          <div className="font-bold text-text-primary">Market file not loaded yet</div>
          <p className="text-text-primary">
            {queue.dataset_file_missing_message ||
              "The frozen market list for this set is not loaded on this server yet."}
          </p>
        </div>
      ) : queue && queue.sealed_locked ? (
        <div
          data-testid="cu-labeling-sealed-locked"
          className="bg-surface-card border border-accent-warning rounded-xl p-6 space-y-3 text-base"
        >
          <div className="font-bold text-text-primary">
            Pass the practice round first ({practicePassThreshold} right out of {practiceRequired})
          </div>
          <p className="text-text-primary">
            You have <strong>{practiceCorrect} right</strong> across {practiceDone} of {practiceRequired} practice cards.
            Once you have {practicePassThreshold} right, Shared 100 opens automatically.
          </p>
          <button
            type="button"
            onClick={() => setSplit("practice")}
            className="min-h-[48px] px-5 py-2.5 text-base font-semibold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90"
          >
            Go to Practice round
          </button>
        </div>
      ) : practiceFeedback ? (
        <div
          data-testid="cu-practice-feedback"
          className="bg-surface-card border border-accent-brand rounded-xl p-5 space-y-4"
        >
          <div className="space-y-1.5">
            <div className="text-sm font-bold uppercase tracking-wide text-accent-brand">
              Practice check · {practiceCorrect} right of {practiceRequired} (pass at {practicePassThreshold})
            </div>
            <h2 className="text-xl font-bold text-text-primary">
              {practiceFeedback.all_facts_matched
                ? "Right — all three facts match."
                : practiceFeedback.rule_sentence || practiceFeedback.explanation}
            </h2>
            {!practiceFeedback.all_facts_matched && (
              <p className="text-sm text-text-primary">{practiceFeedback.explanation}</p>
            )}
          </div>

          <div className="space-y-2">
            {practiceFeedback.fields.map((f) => (
              <div
                key={f.field}
                className="p-3.5 rounded-lg border border-surface-border bg-surface-deep flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-sm"
              >
                <div className="space-y-0.5 min-w-0">
                  <div className="font-bold text-text-primary">{f.label}</div>
                  <div className="text-sm text-text-primary">
                    Yours: <strong>{f.your_answer}</strong> · Key: <strong>{f.right_answer}</strong>
                  </div>
                </div>
                <span
                  className={`self-start sm:self-center px-3 py-1 text-xs font-bold rounded-full border ${
                    f.matched
                      ? "border-accent-brand text-accent-brand bg-surface-card"
                      : "border-accent-warning text-accent-warning bg-surface-card"
                  }`}
                >
                  {f.matched ? "Right" : "Missed"}
                </span>
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-end gap-3 pt-1">
            {unlockedSealed ? (
              <button
                type="button"
                onClick={() => handleSelectSplit("sealed")}
                className="min-h-[48px] px-6 py-2.5 text-base font-semibold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90"
              >
                Practice passed ({practiceCorrect}/10) — Start Shared 100 →
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void handleAdvanceAfterPracticeFeedback()}
                className="min-h-[48px] px-6 py-2.5 text-base font-semibold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90"
              >
                {practiceNeedsRetry && items.length === 0
                  ? "Retry missed cards →"
                  : "Next practice card →"}
              </button>
            )}
          </div>
        </div>
      ) : !activeCard ? (
        <div className="bg-surface-card border border-surface-border rounded-xl p-6 space-y-3 text-base text-text-primary">
          <div>
            {split === "practice" && practiceNeedsRetry
              ? `You got ${practiceCorrect} of ${practiceRequired}. Missed cards are coming back around now.`
              : `No remaining cards in ${SPLIT_LABELS[split]}.`}
          </div>
          {split === "practice" && practiceNeedsRetry && (
            <button
              type="button"
              onClick={() => void loadData()}
              className="min-h-[48px] px-5 py-2.5 text-base font-semibold rounded-lg bg-accent-brand text-text-inverse"
            >
              Load missed practice cards →
            </button>
          )}
          {split === "practice" && unlockedSealed && (
            <button
              type="button"
              onClick={() => handleSelectSplit("sealed")}
              className="min-h-[48px] px-5 py-2.5 text-base font-semibold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90"
            >
              Start Shared 100 →
            </button>
          )}
        </div>
      ) : (
        <div
          data-testid="cu-labeling-card"
          data-market-id={activeCard.market_id}
          className="bg-surface-card border border-surface-border rounded-xl p-4 sm:p-6 space-y-5 min-w-0"
        >
          {/* Second-look notice if reopening a finished card */}
          {editingItem && (
            <div className="p-3.5 rounded-lg border border-accent-brand bg-surface-elevated flex flex-wrap items-center justify-between gap-2 text-sm">
              <span className="font-semibold text-text-primary">
                Second look — your first answers stay on record and we count what changed.
              </span>
              <button
                type="button"
                onClick={() => {
                  setEditingItem(null);
                  resetFormState();
                }}
                className="min-h-[38px] px-3 py-1 rounded-lg border border-surface-border bg-surface-card font-semibold text-text-primary"
              >
                Back to queue
              </button>
            </div>
          )}

          {/* Retry badge in practice */}
          {split === "practice" && activeCard.is_retry && (
            <div className="p-3 rounded-lg border border-accent-warning bg-surface-elevated text-sm font-semibold text-text-primary">
              Missed earlier — answer this one again to hit {practicePassThreshold} right out of {practiceRequired}.
            </div>
          )}

          {/* Market card header */}
          <div className="border-b border-surface-border pb-4 space-y-3 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-text-primary">
              <span className="font-medium">
                Market {activeCard.market_id} · {formatSourceLabel(activeCard.source)} ·{" "}
                {activeCard.category || "general"}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowExamples((v) => !v)}
                  className="min-h-[38px] px-3 py-1 text-sm font-semibold rounded-lg border border-surface-border bg-surface-elevated text-text-primary"
                >
                  {showExamples ? "Hide examples" : "Examples"}
                </button>
              </div>
            </div>

            <h2 className="text-xl font-bold text-text-primary break-words">{activeCard.title}</h2>

            {eventStartSentence && (
              <div className="text-sm font-semibold text-text-primary">{eventStartSentence}</div>
            )}
            {payoutDateSentence && (
              <div className="text-sm font-medium text-text-primary">{payoutDateSentence}</div>
            )}

            {activeCard.outcomes.length > 0 && (
              <p className="text-sm text-text-primary break-words">
                <span className="font-semibold">Answer options:</span>{" "}
                {activeCard.outcomes
                  .slice(0, 14)
                  .map((o) => o.name)
                  .join(" · ")}
                {activeCard.outcomes.length > 14
                  ? ` (+${activeCard.outcomes.length - 14} more)`
                  : ""}
              </p>
            )}

            {activeCard.rules_text && (
              <p className="text-sm text-text-primary bg-surface-deep p-3.5 rounded-lg border border-surface-border whitespace-pre-wrap break-words">
                {activeCard.rules_text}
              </p>
            )}

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <a
                href={activeCard.venue_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 min-h-[44px] px-4 py-2 text-sm font-semibold rounded-lg border border-surface-border bg-surface-elevated text-text-primary hover:border-accent-brand transition-colors"
              >
                {activeCard.venue_link_label} ↗
              </a>
            </div>
          </div>

          {/* Tie-break peer answers + Owner third opinion (shown ONLY at tie-break, 486: B) */}
          {role === "tiebreak" && split !== "practice" && (
            <div className="bg-surface-elevated border border-surface-border rounded-xl p-4 space-y-3 text-sm">
              <div className="font-bold text-text-primary">
                Disagreeing fact fields:{" "}
                {activeCard.disagreeing_fact_fields
                  .map((f) => AGREEMENT_FIELD_LABELS[f] || f)
                  .join(", ")}
              </div>
              <div className="grid sm:grid-cols-2 gap-3">
                {activeCard.peer_labels.map((peer) => (
                  <div
                    key={`${peer.rater}-${peer.role}`}
                    className="bg-surface-card border border-surface-border rounded-lg p-3 space-y-1"
                  >
                    <div className="font-bold text-text-primary">
                      {peer.rater} ({ROLE_LABELS[peer.role] || peer.role})
                    </div>
                    <div>Names: {summarizeSubjects(peer.subjects_answer)}</div>
                    <div>Day: {formatPeerEventDate(peer.event_date_answer, peer.no_single_day)}</div>
                    <div>Where: {peer.geography_answer || "blank"}</div>
                  </div>
                ))}
              </div>
              {activeCard.third_opinion && (
                <div
                  data-testid="cu-tiebreak-third-opinion"
                  className="bg-surface-card border border-accent-brand rounded-lg p-3 space-y-1"
                >
                  <div className="font-bold text-text-primary">
                    Third opinion ({activeCard.third_opinion.rater} · earlier pass, not counted in helper agreement)
                  </div>
                  <div>Names: {summarizeSubjects(activeCard.third_opinion.subjects_answer)}</div>
                  <div>
                    Day:{" "}
                    {formatPeerEventDate(
                      activeCard.third_opinion.event_date_answer,
                      activeCard.third_opinion.no_single_day
                    )}
                  </div>
                  <div>Where: {activeCard.third_opinion.geography_answer || "blank"}</div>
                </div>
              )}
            </div>
          )}

          {/* Question 1: Names (chips stay selected while adding a missing name) */}
          <div className="space-y-3">
            <div className="space-y-1">
              <div className="text-base font-bold text-text-primary">1. Names</div>
              <p className="text-sm text-text-primary">
                Pick every named person, team, company, bill, tournament, or country in the title — skip a country that only says where a league or team is based (Where), and skip the answer options.
              </p>
              {showExamples && (
                <p className="text-sm text-text-primary bg-surface-deep p-2.5 rounded-lg border border-surface-border">
                  <strong>Examples:</strong> &quot;Cowboys vs Commanders&quot; → Cowboys + Add a name Commanders · &quot;Boca Juniors in Liga Profesional Argentina&quot; → Boca Juniors only (Argentina goes under Where) · &quot;Best Actor at the Oscars?&quot; or &quot;Denver weather&quot; → None of these.
                </p>
              )}
            </div>

            <div className="flex flex-wrap gap-2">
              {activeCard.subject_candidates.map((cand) => {
                const active =
                  draft.subjectMode !== "none_of_these" &&
                  draft.subjectMode !== "not_sure" &&
                  draft.selectedCandidates.includes(cand);
                return (
                  <button
                    key={cand}
                    type="button"
                    onClick={() => toggleCandidate(cand)}
                    className={`min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border transition-colors ${
                      active
                        ? "bg-accent-brand text-text-inverse border-accent-brand"
                        : "bg-surface-deep text-text-primary border-surface-border"
                    }`}
                  >
                    {cand}
                  </button>
                );
              })}
              {draft.customSubjects.map((custom) => (
                <button
                  key={`custom-${custom}`}
                  type="button"
                  onClick={() => removeCustomName(custom)}
                  className="min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border bg-accent-brand text-text-inverse border-accent-brand"
                  title="Tap to remove"
                >
                  {custom} ×
                </button>
              ))}
              <button
                type="button"
                onClick={() => setShowAddNameBox((v) => !v)}
                className={`min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border transition-colors ${
                  showAddNameBox
                    ? "bg-surface-elevated text-text-primary border-accent-brand"
                    : "bg-surface-elevated text-text-primary border-surface-border"
                }`}
              >
                Add a name
              </button>
              {(["none_of_these", "not_sure"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => {
                    setShowAddNameBox(false);
                    setAddNameInput("");
                    setDraft((d) => ({
                      ...d,
                      subjectMode: mode,
                      selectedCandidates: [],
                      customSubjects: [],
                      customSubject: "",
                    }));
                  }}
                  className={`min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border transition-colors ${
                    draft.subjectMode === mode
                      ? "bg-accent-brand text-text-inverse border-accent-brand"
                      : "bg-surface-elevated text-text-primary border-surface-border"
                  }`}
                >
                  {mode === "none_of_these" ? "None of these" : "Not sure"}
                </button>
              ))}
            </div>

            {showAddNameBox && (
              <div className="flex flex-wrap gap-2">
                <input
                  type="text"
                  value={addNameInput}
                  onChange={(e) => setAddNameInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      handleAddCustomName();
                    }
                  }}
                  placeholder="Type missing name from the title"
                  className="flex-1 min-w-[200px] min-h-[48px] px-3.5 py-2 text-base bg-surface-deep border border-surface-border rounded-lg text-text-primary"
                />
                <button
                  type="button"
                  onClick={handleAddCustomName}
                  className="min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg bg-accent-brand text-text-inverse"
                >
                  Add
                </button>
              </div>
            )}
          </div>

          {/* Question 2: The event's own day (one-tap date candidates + 485: A options) */}
          <div className="space-y-3 pt-3 border-t border-surface-border">
            <div className="space-y-1">
              <div className="text-base font-bold text-text-primary">2. The event&apos;s own day</div>
              <p className="text-sm font-medium text-text-primary">
                Do not look it up. Use the card, the venue link, or a date you are sure of.
              </p>
              {showExamples && (
                <p className="text-sm text-text-primary bg-surface-deep p-2.5 rounded-lg border border-surface-border">
                  <strong>Examples:</strong> Election day Nov 7, 2028 settling in May 2029 → pick Nov 7, 2028 · &quot;By Dec 31, 2027&quot; → No single day · Oscars with no date on card → It has a date, I don&apos;t know it.
                </p>
              )}
            </div>

            <div className="grid sm:grid-cols-2 gap-2.5">
              {(activeCard.date_candidates || []).map((dc) => {
                const selected = draft.eventDateMode === "date" && draft.eventDate === dc.date && !showDayPicker;
                return (
                  <button
                    key={dc.date}
                    type="button"
                    onClick={() => {
                      setShowDayPicker(false);
                      setDraft((d) => ({ ...d, eventDateMode: "date", eventDate: dc.date }));
                    }}
                    className={`min-h-[56px] px-4 py-3 text-left rounded-lg border transition-colors ${
                      selected
                        ? "bg-accent-brand text-text-inverse border-accent-brand"
                        : "bg-surface-deep text-text-primary border-surface-border"
                    }`}
                  >
                    <div className="text-base font-bold">{dc.label}</div>
                    <div className="text-sm opacity-90">{dc.source}</div>
                  </button>
                );
              })}

              <button
                type="button"
                onClick={() => {
                  setShowDayPicker(true);
                  setDraft((d) => ({ ...d, eventDateMode: "date" }));
                }}
                className={`min-h-[56px] px-4 py-3 text-left rounded-lg border transition-colors ${
                  showDayPicker && draft.eventDateMode === "date"
                    ? "bg-accent-brand text-text-inverse border-accent-brand"
                    : "bg-surface-elevated text-text-primary border-surface-border"
                }`}
              >
                <div className="text-base font-bold">Another day</div>
                <div className="text-sm opacity-90">A fixed public day you are sure of</div>
              </button>

              <button
                type="button"
                onClick={() => {
                  setShowDayPicker(false);
                  setDraft((d) => ({ ...d, eventDateMode: "no_single_day", eventDate: "" }));
                }}
                className={`min-h-[56px] px-4 py-3 text-left rounded-lg border transition-colors ${
                  draft.eventDateMode === "no_single_day"
                    ? "bg-accent-brand text-text-inverse border-accent-brand"
                    : "bg-surface-elevated text-text-primary border-surface-border"
                }`}
              >
                <div className="text-base font-bold">No single day</div>
                <div className="text-sm opacity-90">A month, season, or &quot;by / before&quot; deadline</div>
              </button>

              <button
                type="button"
                onClick={() => {
                  setShowDayPicker(false);
                  setDraft((d) => ({ ...d, eventDateMode: "cannot_tell", eventDate: "" }));
                }}
                className={`min-h-[56px] px-4 py-3 text-left rounded-lg border transition-colors ${
                  draft.eventDateMode === "cannot_tell"
                    ? "bg-accent-brand text-text-inverse border-accent-brand"
                    : "bg-surface-elevated text-text-primary border-surface-border"
                }`}
              >
                <div className="text-base font-bold">Cannot tell</div>
                <div className="text-sm opacity-90">No date has been set yet</div>
              </button>

              <button
                type="button"
                onClick={() => {
                  setShowDayPicker(false);
                  setDraft((d) => ({ ...d, eventDateMode: "date_unknown", eventDate: "" }));
                }}
                className={`min-h-[56px] px-4 py-3 text-left rounded-lg border transition-colors ${
                  draft.eventDateMode === "date_unknown"
                    ? "bg-accent-brand text-text-inverse border-accent-brand"
                    : "bg-surface-elevated text-text-primary border-surface-border"
                }`}
              >
                <div className="text-base font-bold">It has a date, I don&apos;t know it</div>
                <div className="text-sm opacity-90">One real day, not shown here</div>
              </button>
            </div>

            {showDayPicker && draft.eventDateMode === "date" && (
              <div className="pt-1 flex flex-wrap items-center gap-3">
                <label className="text-sm font-semibold text-text-primary">Calendar day:</label>
                <input
                  type="date"
                  value={draft.eventDate}
                  onChange={(e) =>
                    setDraft((d) => ({ ...d, eventDateMode: "date", eventDate: e.target.value }))
                  }
                  className="min-h-[48px] px-3.5 py-2 text-base bg-surface-deep border border-surface-border rounded-lg text-text-primary"
                />
              </div>
            )}
          </div>

          {/* Question 3: Where (exact plain rules on buttons + "More" tap) */}
          <div className="space-y-3 pt-3 border-t border-surface-border">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-base font-bold text-text-primary">3. Where</div>
                <p className="text-sm text-text-primary">Pick the smallest region where it happens.</p>
              </div>
              <button
                type="button"
                onClick={() => setShowWhereMore((v) => !v)}
                className="min-h-[40px] px-3 py-1.5 text-sm font-semibold rounded-lg border border-surface-border bg-surface-elevated text-text-primary"
              >
                {showWhereMore ? "Less" : "More"}
              </button>
            </div>

            <div className="grid sm:grid-cols-2 gap-2.5">
              {WHERE_CHOICES.map((opt) => {
                const selected = geoPreset === opt.preset;
                return (
                  <button
                    key={opt.preset}
                    type="button"
                    onClick={() => setGeoPreset(opt.preset)}
                    className={`min-h-[64px] p-4 text-left rounded-lg border transition-colors ${
                      selected
                        ? "bg-accent-brand text-text-inverse border-accent-brand"
                        : "bg-surface-deep text-text-primary border-surface-border"
                    }`}
                  >
                    <div className="text-base font-bold">{opt.label}</div>
                    <p className="mt-1 text-sm">{opt.rule}</p>
                    {showWhereMore && (
                      <p className="mt-2 text-sm border-t border-surface-border pt-2">{opt.moreRule}</p>
                    )}
                  </button>
                );
              })}
            </div>

            {geoPreset === "country" && (
              <div className="pt-1">
                <select
                  aria-label="Country"
                  value={countryInput}
                  onChange={(e) => setCountryInput(e.target.value)}
                  className="w-full sm:w-auto min-h-[48px] px-3.5 py-2 text-base bg-surface-deep border border-surface-border rounded-lg text-text-primary"
                >
                  <option value="">Choose a country outside the US...</option>
                  {COUNTRY_OPTIONS.map((c) => (
                    <option key={c.code} value={`country:${c.code}`}>
                      {c.name} ({c.code})
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Questions 4 & 5: Big tap targets */}
          {role !== "tiebreak" || split === "practice" ? (
            <div className="grid lg:grid-cols-2 gap-5 pt-3 border-t border-surface-border">
              <div className="space-y-2.5" data-testid="cu-taste-stakes">
                <div className="text-base font-bold text-text-primary">4. How much this matters</div>
                <p className="text-sm text-text-primary">1 = tiny daily stat · 5 = historic global shift.</p>
                <div className="grid grid-cols-5 gap-2 max-w-[270px]">
                  {[1, 2, 3, 4, 5].map((score) => (
                    <button
                      key={score}
                      type="button"
                      onClick={() => setDraft((d) => ({ ...d, stakes: score }))}
                      className={`h-12 text-base font-bold rounded-lg border transition-colors ${
                        draft.stakes === score
                          ? "bg-accent-brand text-text-inverse border-accent-brand"
                          : "bg-surface-deep text-text-primary border-surface-border"
                      }`}
                    >
                      {score}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-2.5" data-testid="cu-taste-breadth">
                <div className="text-base font-bold text-text-primary">5. How many people care</div>
                <p className="text-sm text-text-primary">1 = a few locals · 5 = household story worldwide.</p>
                <div className="grid grid-cols-5 gap-2 max-w-[270px]">
                  {[1, 2, 3, 4, 5].map((score) => (
                    <button
                      key={score}
                      type="button"
                      onClick={() => setDraft((d) => ({ ...d, breadth: score }))}
                      className={`h-12 text-base font-bold rounded-lg border transition-colors ${
                        draft.breadth === score
                          ? "bg-accent-brand text-text-inverse border-accent-brand"
                          : "bg-surface-deep text-text-primary border-surface-border"
                      }`}
                    >
                      {score}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-2 pt-3 border-t border-surface-border">
              <div className="text-base font-bold text-text-primary">
                4. Written evidence note (tie-break)
              </div>
              <p className="text-sm text-text-primary">Quote the phrase or rule that settles the facts.</p>
              <textarea
                rows={3}
                value={draft.evidenceNote}
                onChange={(e) => setDraft((d) => ({ ...d, evidenceNote: e.target.value }))}
                placeholder="Quote the phrase from the card or venue link"
                className="w-full px-3.5 py-2.5 text-base bg-surface-deep border border-surface-border rounded-lg text-text-primary"
              />
            </div>
          )}

          {/* Actions: Not sure flag + 1-tap Save & next */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-surface-border">
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setDraft((d) => ({ ...d, flaggedUnsure: !d.flaggedUnsure }))}
                className={`min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border transition-colors ${
                  draft.flaggedUnsure
                    ? "bg-accent-warning text-text-inverse border-accent-warning"
                    : "bg-surface-elevated text-text-primary border-surface-border"
                }`}
              >
                {draft.flaggedUnsure ? "Flagged: Not sure about this card ✓" : "Not sure about this card"}
              </button>
              {!editingItem && items.length > 1 && (
                <>
                  <button
                    type="button"
                    disabled={index <= 0}
                    onClick={() => setIndex((i) => Math.max(0, i - 1))}
                    className="min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border border-surface-border bg-surface-elevated text-text-primary disabled:opacity-40"
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    disabled={index >= items.length - 1}
                    onClick={() => setIndex((i) => Math.min(items.length - 1, i + 1))}
                    className="min-h-[48px] px-4 py-2 text-sm font-semibold rounded-lg border border-surface-border bg-surface-elevated text-text-primary disabled:opacity-40"
                  >
                    Skip
                  </button>
                </>
              )}
            </div>

            <button
              type="button"
              disabled={submitting}
              onClick={handleSubmit}
              className="min-h-[52px] w-full sm:w-auto px-6 py-3 text-base font-bold rounded-lg bg-accent-brand text-text-inverse hover:opacity-90 disabled:opacity-50"
            >
              {submitting
                ? "Saving..."
                : editingItem
                  ? "Save changes"
                  : split === "practice"
                    ? "Save & check practice card"
                    : role === "tiebreak"
                      ? "Save tie-break"
                      : "Save & next card"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
