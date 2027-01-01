"use client";

/**
 * #11996 (506: A) — /grade/label: one simple phone-first labeling page for every
 * kind of labeling (`True / False / Can't tell`, `Card A / Tie / Card B`, `Keep / Fix / Drop`).
 * Reuses existing `ranking_grades` storage (no new table, no auth changes).
 */

import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useOptionalAuthContext } from "@/components/AuthProvider";
import Link from "next/link";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import FunProgressPanel from "@/components/admin/FunProgressPanel";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import UnifiedLabelCard, { formatLabelCardEyebrowDate } from "@/components/admin/UnifiedLabelCard";
import {
  FunChoice, FUN_CHOICE, FUN_SURFACE, validFunChoiceBatch, choiceConsistency,
} from "@/components/admin/FunChoice";
import DiscoverRound, { DiscoverRow } from "@/components/admin/DiscoverRound";
import PlayedCardTask, { isPlayedCard, pastPlay } from "@/components/admin/PlayedCardTask";
import SearchLabelTask, { type SearchPreview } from "@/components/admin/SearchLabelTask";
import { sanitizeSearchEvalItems, type SearchEvalBatchResponse } from "@/lib/searchEval";
import { EarningsStrip, useCardEarnings, validEarning, type EarningsView } from "@/components/admin/LabelEarnings";
import LabelProgress, { FlagUpdates, LocalLabelProgress } from "@/components/admin/LabelProgress";
import { useVisibleLabelTime } from "@/lib/ranking/useVisibleLabelTime";
import CuFactLabelCard, { useCuFactsSummary } from "./CuFactLabelCard";
import GradeSwitch from "./GradeSwitch";
import TeamClustersCard, { useTeamClustersCount } from "./TeamClustersCard";
import TowardChecks, { RemainingLine } from "./TowardChecks";
import { waitingLine, type OpenSet } from "./towardChecksModel";
import { useAreaCounts } from "./useAreaCounts";
import { useLocalInbox, type LocalInbox } from "@/lib/ranking/localSearchLabel";
import { AdminApiError, adminFetch, adminFetchJSON, isAdminAuthError, isAdminRefusal } from "@/lib/adminFetch";
import { describeLoadFailure } from "@/lib/loadFailure";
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
  loadWaitingAdminGradingRows,
  type OtherGradingRow,
} from "@/lib/ranking/otherGradingInbox373";
import {
  GRADER_NAME_STORAGE_KEY,
  answerBadgeClass,
  assignedBreakdown,
  batchDetailPath,
  batchFromSearch,
  batchSummaryPath,
  batchesPath,
  formatAnswerLabel,
  formatPeerMatchLine,
  formatPlainCheckResultLines,
  guideSeenStorageKey,
  hasCardWords,
  inboxBreakdown,
  labelRequestInit,
  markExamplesCompleted,
  markGuideSeen,
  normalizeLabelerName,
  readCompletedExamplesMap,
  readSeenGuideMap,
  type AnswerCheckFeedback,
  type CheckScoreSummary,
  type FlaggedChange,
  type InboxSlot,
  type LabelChoiceSpec,
  type UnifiedBatchDetailResponse,
  type UnifiedBatchListResponse,
  type UnifiedBatchSummaryOption,
  type UnifiedLabelAnswerResponse,
  type UnifiedLabelExample,
  type UnifiedLabelSummaryResponse,
} from "@/lib/ranking/unifiedLabelSession";
import { useRetryNotice } from "@/lib/ranking/useRetryNotice";
import { itemLacksCardWords } from "@/lib/ranking/noWordsRule";
import { resolveWhoIsGrading } from "@/lib/ranking/whoIsGrading";

type Stage = "intro" | "guide" | "examples" | "batch" | "summary";

const CHOICE_KEY_HINTS = ["1", "2", "3", "4", "5"];

export default function UnifiedLabelPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  const account = useOptionalAuthContext();
  const local = useLocalInbox(account?.user?.uid);

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  if (local === "invalid") return <Shell><p role="alert">Practice isn&apos;t available on this device right now.</p></Shell>;
  if (local) return <UnifiedLabelSession key={local.id} local={local} auth={LOCAL_HELPER} />;

  return <RegularInbox uid={account?.user?.uid} />;
}

function RegularInbox({ uid }: { uid?: string }) {
  // Drop the old account immediately while the provider checks the new session.
  return (
    <Fragment key={uid ?? "signed-out"}>
      <AdminAuthProvider minLevel="labeler" allowSecretFallback={false}>
        <InboxSession />
      </AdminAuthProvider>
    </Fragment>
  );
}

function InboxSession() {
  const auth = useAdminAuth();
  return <UnifiedLabelSession key={`${auth.mode}-${auth.accessLevel}`} auth={auth} />;
}

// The local server authenticates every request. No ordinary token, provider
// probe, automatic progress fetch or account-management action is used in this mode.
const LOCAL_HELPER = {
  secret: "", mode: "account", accessLevel: "labeler", email: null, clearSecret: () => {},
} as const;

function UnifiedLabelSession({ auth, local }: { auth: ReturnType<typeof useAdminAuth>; local?: LocalInbox }) {
  const { secret, mode, email, displayName, accessLevel, clearSecret: clearAccess } = auth;
  // An earlier request may be rejected after the account has renewed access.
  // Only the credential that made the request can be rejected by its response.
  const activeSecret = useRef<string | null>(secret);
  const listRequest = useRef(0);
  useLayoutEffect(() => {
    activeSecret.current = secret;
    return () => {
      activeSecret.current = null;
      listRequest.current += 1;
    };
  }, [secret]);
  const clearSecret = useCallback<typeof clearAccess>((opts) => {
    if (activeSecret.current === secret) clearAccess(opts);
  }, [clearAccess, secret]);
  const read = local ? local.read : adminFetchJSON;
  const isAccountLabeler = mode === "account";
  const canCompare = !local && isAccountLabeler && accessLevel === "owner";
  const showEarnings = !local && isAccountLabeler && accessLevel === "labeler";
  const [earnings, setEarnings] = useState<EarningsView>();
  const accountDisplayName = resolveWhoIsGrading({
    mode: "account",
    displayName,
    email,
    fallbackName: "Helper",
  });
  const [listedBatches, setBatches] = useState<UnifiedBatchSummaryOption[]>([]);
  const heldComparison = listedBatches.find(b => b.batch_id === FUN_CHOICE && b.unavailable_reason);
  const batches = listedBatches.filter(b => b !== heldComparison);
  const [inboxOrder, setInboxOrder] = useState<InboxSlot[]>();
  // The address this list came from. It names the other screens that have work, so when a second
  // try finds more of it, the list in hand is out of date until the next one is here.
  const [listedFrom, setListedFrom] = useState<string>();
  // Server marks standing/backlog owner sets as optional so today's actionable
  // work stays first. Fall back to legacy IDs when talking to an older server.
  const secondary = (slot: { id: string; optional?: boolean }) => {
    if (!canCompare || !inboxOrder) return false;
    if (typeof slot.optional === "boolean") return slot.optional;
    return (
      slot.id === "label-game-cards-v1" ||
      slot.id === "label-outside-test-100-v1" ||
      slot.id.startsWith("label-triage-daily-")
    );
  };
  const [pickedBatch, setPickedBatch] = useState("");
  const explicitSelection = useRef("");
  const primaryAction = useRef<HTMLButtonElement>(null);
  function pickBatch(id: string) {
    explicitSelection.current = id;
    setPickedBatch(id);
    setSelectedBatchId(id);
  }
  const [selectedBatchId, setSelectedBatchId] = useState<string>("");
  const [batchDetail, setBatchDetail] = useState<UnifiedBatchDetailResponse | null>(null);
  const [summary, setSummary] = useState<UnifiedLabelSummaryResponse | null>(null);
  // Returning to the inbox or opening another set invalidates late totals and errors.
  const summaryRequest = useRef(0);
  const batchDetailRequest = useRef(0);
  useEffect(() => () => {
    summaryRequest.current += 1;
    batchDetailRequest.current += 1;
  }, []);
  const [nameInput, setNameInput] = useState("");
  const [expert, setExpert] = useState(false);
  const effectiveExpert = isAccountLabeler
    ? accessLevel === "admin" || accessLevel === "owner"
    : expert;
  const [grader, setGrader] = useState<string | null>(null);
  const [stage, setStage] = useState<Stage>("intro");
  const stageRef = useRef<Stage>("intro");
  stageRef.current = stage;
  const expectedServerGraderRef = useRef<string | null>(null);
  useCardEarnings(showEarnings && stage !== "intro" && stage !== "summary", secret, earnings, setEarnings);
  const [exampleIdx, setExampleIdx] = useState(0);
  const [examplePick, setExamplePick] = useState<string | null>(null);
  const [examplesDoneMap, setExamplesDoneMap] = useState<Record<string, boolean>>({});
  const [guideSeenMap, setGuideSeenMap] = useState<Record<string, boolean>>({});
  const [guideNextStage, setGuideNextStage] = useState<"examples" | "batch">("batch");
  const [guideFromCard, setGuideFromCard] = useState(false);
  const [itemIdx, setItemIdx] = useState(0);
  const [comparisonOmit, setComparisonOmit] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const [fixNote, setFixNote] = useState("");
  const [noteOpen, setNoteOpen] = useState(false);
  const [pendingFix, setPendingFix] = useState(false);
  const [pendingFixTag, setPendingFixTag] = useState<string | null>(null);
  const fixNoteInputRef = useRef<HTMLInputElement | null>(null);
  const comparing = batchDetail?.batch_id === FUN_CHOICE;
  const inInbox = batchDetail?.batch_id.startsWith("label-cu-");
  const visibleItem = stage === "batch" ? batchDetail?.items[itemIdx] : undefined;
  const balance = showEarnings
    ? <EarningsStrip view={earnings} cardKey={visibleItem ? JSON.stringify([batchDetail?.batch_id, visibleItem.item_key]) : undefined} />
    : null;
  const activeItem = inInbox ? visibleItem : undefined;
  const played = isPlayedCard(activeItem);
  const searchTask = activeItem?.choices?.some((choice) => choice.value === "preview");
  const { elapsed, waitForResult } = useVisibleLabelTime(visibleItem ? `${batchDetail?.batch_id}:${visibleItem.item_key}` : null);
  const [sessionSaved, setSessionSaved] = useState(0);
  const [sessionSkipped, setSessionSkipped] = useState(0);
  const [sessionHistory, setSessionHistory] = useState<
    Array<{ itemIdx: number; itemKey: string; answer: string; note: string }>
  >([]);
  const [sessionAnswers, setSessionAnswers] = useState<
    Record<
      string,
      {
        answer: string;
        note: string;
        fixNote: string;
        fixTag: string | null;
        /** The member marked in a group comparison. */
        omit?: number | null;
        lockedCheck?: boolean;
        unconfirmedRevision?: {
          attemptedAnswer: string;
          note: string;
          fixNote: string;
          fixTag: string | null;
          omit?: number | null;
        };
      }
    >
  >({});
  const canUseBack = !inInbox && !searchTask && !played;
  // The pair whose first save got no reply. It may be stored, so the next choice may have to replace it.
  const pairInDoubt = useRef<string | null>(null);
  const sessionTally = `${sessionSaved} saved${sessionSkipped ? ` · ${sessionSkipped} skipped` : ""}`;
  const sessionOwnerKey = isAccountLabeler
    ? `acct:${accessLevel ?? ""}:${email ?? ""}:${displayName ?? ""}`
    : `name:${grader ?? ""}`;
  const sessionOwnerKeyRef = useRef(sessionOwnerKey);
  sessionOwnerKeyRef.current = sessionOwnerKey;

  useEffect(() => {
    setSessionHistory([]);
    setSessionAnswers({});
    setPendingFixTag(null);
    expectedServerGraderRef.current = null;
  }, [sessionOwnerKey]);
  const [dailyStatusMessage, setDailyStatusMessage] = useState<string | null>(null);
  const [dailyStreak, setDailyStreak] = useState<number>(0);
  const [changes, setChanges] = useState<FlaggedChange[]>([]);
  const [flaggedResolvedMessage, setFlaggedResolvedMessage] = useState<string | null>(null);
  const [checkScore, setCheckScore] = useState<CheckScoreSummary | null>(null);
  const [lastCheckFeedback, setLastCheckFeedback] = useState<AnswerCheckFeedback | null>(null);
  const [loading, setLoading] = useState(true);
  const [initialBatchesLoaded, setInitialBatchesLoaded] = useState(false);
  const [discoverOpen, setDiscoverOpen] = useState(false);
  // This component is keyed to the signed-in inbox. Closing its dialog keeps skips local.
  const discoverSkips = useRef(new Set<number>());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [batchesError, setBatchesError] = useState(false);
  const [batchesErrorStatus, setBatchesErrorStatus] = useState<number | null>(null);
  const [probeAttempt, setProbeAttempt] = useState(0);
  const [searchEvalCounts, setSearchEvalCounts] = useState<{
    total: number;
    graded: number;
    held: number;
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
  const canSeeTeamClusters =
    !local && (accessLevel === "admin" || accessLevel === "owner") && Boolean(secret);
  const teamClustersAwaiting = useTeamClustersCount(canSeeTeamClusters, secret);
  const cuFactsRater = canSeeTeamClusters
    ? resolveWhoIsGrading({ mode, displayName, email, fallbackName: "Reviewer" })
    : "";
  const cuFactsSummary = useCuFactsSummary(canSeeTeamClusters, secret, cuFactsRater);
  const [confirmArchiveBatchId, setConfirmArchiveBatchId] = useState<string | null>(null);
  const [archivingBatchId, setArchivingBatchId] = useState<string | null>(null);
  const [archiveError, setArchiveError] = useState<string | null>(null);
  const [archiveNotice, setArchiveNotice] = useState<string | null>(null);
  const archivedBatchIdsRef = useRef<Set<string>>(new Set());
  const { notice, startWait, clearNotice } = useRetryNotice();

  useEffect(() => {
    if (local) return;
    try {
      setNameInput(localStorage.getItem(GRADER_NAME_STORAGE_KEY) || "");
      setExamplesDoneMap(readCompletedExamplesMap());
      setGuideSeenMap(readSeenGuideMap());
    } catch {
      // storage unavailable
    }
    const fromUrl = batchFromSearch(window.location.search);
    if (fromUrl) pickBatch(fromUrl);
  }, [local]);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [stage, exampleIdx, itemIdx]);

  const searchHeld = accessLevel === "owner" ? searchEvalCounts?.held ?? 0 : 0;
  const searchRemaining = accessLevel === "owner" && searchEvalCounts
    ? Math.max(0, searchEvalCounts.total - searchEvalCounts.graded - searchHeld)
    : null;
  // Only send IDs of linked screens we can actually draw, never their content.
  const links = otherGradingRows.map(({ id, remaining }) => ({ id, remaining }));
  if (searchRemaining !== null && (searchRemaining > 0 || searchHeld === 0)) {
    links.push({ id: "searches", remaining: searchRemaining });
  }
  const query = new URLSearchParams();
  const waiting = links.filter(row => row.remaining !== 0).map(row => row.id);
  const finished = links.filter(row => row.remaining === 0).map(row => row.id);
  if (canCompare) query.set("fun_compare", "1");
  if (waiting.length) query.set("waiting_links", waiting.join(","));
  if (finished.length) query.set("finished_links", finished.join(","));
  const listPath = batchesPath(isAccountLabeler) + (isAccountLabeler && query.size ? `&${query}` : "");
  const linksReady = otherGradingSettled && searchEvalSettled;

  const loadBatches = useCallback(
    async (graderName: string | null) => {
      if (activeSecret.current !== secret) return;
      const request = ++listRequest.current;
      setLoading(true);
      try {
        const res = await read<UnifiedBatchListResponse>(
          listPath,
          secret,
          labelRequestInit(isAccountLabeler ? null : graderName),
        );
        if (request !== listRequest.current) return;
        if (
          !res ||
          !Array.isArray(res.batches) ||
          (isAccountLabeler && !local && "grader" in res && (typeof res.grader !== "string" || !res.grader.trim())) ||
          res.batches.some(
            (b) =>
              !b ||
              typeof b !== "object" ||
              typeof b.batch_id !== "string" ||
              typeof b.total_items !== "number",
          )
        ) {
          throw new Error("Unexpected inbox payload");
        }
        const listed = res.batches.filter((b) =>
          !archivedBatchIdsRef.current.has(b.batch_id) &&
          (b.total_items > 0 || (b.batch_id === FUN_CHOICE && b.unavailable_reason)) &&
          (!local || b.batch_id.startsWith("label-cu-")) &&
          (b.batch_id === FUN_CHOICE ? canCompare && b.surface === FUN_SURFACE : b.surface !== FUN_SURFACE),
        );
        setInboxOrder(res.inbox_order);
        setListedFrom(listPath);
        setBatches(listed);
        const available = listed.filter(b => !(b.batch_id === FUN_CHOICE && b.unavailable_reason));
        setChanges(res.flagged_changes ?? []);
        setDailyStatusMessage(res.daily_status_message ?? null);
        if (typeof res.daily_streak === "number") {
          setDailyStreak(res.daily_streak);
        }
        if (res.flagged_resolved_message !== undefined) {
          setFlaggedResolvedMessage(res.flagged_resolved_message ?? null);
        }
        setSelectedBatchId((selected) => {
          if (available.some((b) => b.batch_id === selected) &&
              (!res.inbox_order || selected === explicitSelection.current)) return selected;
          if (res.inbox_order) {
            return available.find(b => b.start_here)?.batch_id
              ?? available.find(b => !b.record_only && b.completed_count < b.total_items)?.batch_id
              ?? available[0]?.batch_id ?? "";
          }
          const assigned = available.find((b) =>
            b.batch_id.startsWith("label-cu-") && b.completed_count < b.total_items,
          );
          const standard = available.find((b) => b.completed_count < b.total_items);
          return assigned?.batch_id ?? standard?.batch_id ?? available[0]?.batch_id ?? "";
        });
        if (typeof res.grader === "string" && res.grader.trim() && !expectedServerGraderRef.current) {
          expectedServerGraderRef.current = res.grader;
        }
        setError((prev) => (prev && stageRef.current === "summary" ? prev : null));
        setBatchesError(false);
        setBatchesErrorStatus(null);
      } catch (e: unknown) {
        if (request !== listRequest.current) return;
        setBatchesError(true);
        if (isAdminAuthError(e)) {
          setBatchesErrorStatus(null);
          clearSecret({ rejected: true });
        } else {
          const status = (e as { status?: number } | null | undefined)?.status;
          setBatchesErrorStatus(typeof status === "number" ? status : null);
          if (status === 404 || status === 410) {
            const desc = describeLoadFailure({ status }, "labeling set");
            setError(`${desc.title}. ${desc.message}`);
          } else {
            setError("Could not load labeling sets right now.");
          }
        }
      } finally {
        if (request === listRequest.current) {
          setLoading(false);
          setInitialBatchesLoaded(true);
        }
      }
    },
    [secret, clearSecret, isAccountLabeler, local, read, listPath, canCompare],
  );

  // Entering a signed-in set changes the display name only. A second list read
  // at that point can race the detail or summary and erase a verification error.
  const listGrader = isAccountLabeler ? null : grader;
  useEffect(() => {
    if (linksReady) void loadBatches(listGrader);
  }, [listGrader, loadBatches, linksReady]);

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
      // The count from before a "Try again" may be done by now.
      setSearchEvalCounts(null);
      setSearchEvalFailed(true);
      setSearchEvalSettled(true);
    }, OTHER_GRADING_PROBE_TIMEOUT_MS);

    adminFetchJSON<SearchEvalBatchResponse>(
      "/api/admin/ranking/search-eval",
      secret,
    )
      .then((res) => {
        if (cancelled || settled) return;
        settled = true;
        clearTimeout(timer);
        if (
          Number.isSafeInteger(res?.total) &&
          res.total > 0 &&
          Number.isSafeInteger(res.graded) &&
          res.graded >= 0 && res.graded <= res.total
        ) {
          // Reuse the Search screen's filter. A real zero-result search is still gradable.
          const { items, refusedQueryCount } = sanitizeSearchEvalItems(res.items);
          const held = refusedQueryCount + items.filter(
            (item) => !item.cards.length && (item.refusedCardCount ?? 0) > 0,
          ).length;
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
  }, [accessLevel, secret, probeAttempt]);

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
  }, [accessLevel, secret, mode, displayName, email, probeAttempt]);

  const loadSummary = useCallback(
    async (detail: UnifiedBatchDetailResponse, graderName: string, knownCompletedOverride?: number) => {
      const request = ++summaryRequest.current;
      const batchId = detail.batch_id;
      setSummary(null);
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const usedSecret = activeSecret.current ?? secret;
        try {
          const res = await read<UnifiedLabelSummaryResponse>(
            batchSummaryPath(batchId),
            usedSecret,
            batchId === FUN_CHOICE ? { cache: "no-store" } : labelRequestInit(isAccountLabeler ? null : graderName),
          );
          if (request !== summaryRequest.current) return;
          const requireStrictSignedIn = isAccountLabeler && !local && batchId !== FUN_CHOICE && !batchId.startsWith("label-cu-");
          const rawSummaryGrader = (res as { grader?: unknown })?.grader;
          const summaryGraderPresent = res !== null && typeof res === "object" && "grader" in res;
          const summaryGraderBad =
            (requireStrictSignedIn || expectedServerGraderRef.current || summaryGraderPresent) &&
            (typeof rawSummaryGrader !== "string" ||
              !rawSummaryGrader.trim() ||
              (requireStrictSignedIn && expectedServerGraderRef.current === null) ||
              (expectedServerGraderRef.current !== null &&
                rawSummaryGrader.toLowerCase() !== expectedServerGraderRef.current.toLowerCase()));
          const summarySurfacePresent = res !== null && typeof res === "object" && "surface" in res;
          const summarySurfaceBad =
            (requireStrictSignedIn || summarySurfacePresent) &&
            Boolean(detail.surface) &&
            (typeof (res as { surface?: unknown }).surface !== "string" ||
              (res as { surface?: unknown }).surface !== detail.surface);
          const summaryTotalPresent = res !== null && typeof res === "object" && "total_items" in res;
          const rawSummaryTotal = (res as { total_items?: unknown })?.total_items;
          const summaryTotalBad =
            (requireStrictSignedIn || summaryTotalPresent) &&
            (typeof rawSummaryTotal !== "number" ||
              !Number.isInteger(rawSummaryTotal) ||
              rawSummaryTotal < detail.total_items);
          const summaryDonePresent = res !== null && typeof res === "object" && "done_count" in res;
          const rawSummaryDone = (res as { done_count?: unknown })?.done_count;
          const baseMinDone = detail.total_items > 0 ? 1 : 0;
          const minSummaryDone = Math.min(
            detail.total_items,
            Math.max(
              baseMinDone,
              detail.already_completed ?? 0,
              knownCompletedOverride ?? 0,
            ),
          );
          const summaryDoneBad =
            (requireStrictSignedIn || summaryDonePresent) &&
            (typeof rawSummaryDone !== "number" ||
              !Number.isInteger(rawSummaryDone) ||
              rawSummaryDone < minSummaryDone ||
              rawSummaryDone > detail.total_items ||
              (typeof rawSummaryTotal === "number" &&
                Number.isInteger(rawSummaryTotal) &&
                rawSummaryDone > rawSummaryTotal));
          const summaryExpertPresent = res !== null && typeof res === "object" && "grader_expert" in res;
          const summaryExpertBad =
            isAccountLabeler &&
            (requireStrictSignedIn || summaryExpertPresent) &&
            (typeof (res as { grader_expert?: unknown }).grader_expert !== "boolean" ||
              (res as { grader_expert?: unknown }).grader_expert !== effectiveExpert);
          if (!res || res.batch_id !== batchId || summaryGraderBad || summarySurfaceBad || summaryTotalBad || summaryDoneBad || summaryExpertBad) {
            setSummary(null);
            setError(
              batchId.startsWith("label-cu-")
                ? "Could not verify the totals. Reopen this set to check your progress."
                : "Could not verify these totals. Reopen this set to check your progress.",
            );
            return;
          }
          if (batchId === FUN_CHOICE) {
            if (res.surface !== FUN_SURFACE ||
                res.total_items !== detail.total_items || res.done_count !== detail.total_items) {
              setSummary(null);
              setError("Could not verify these totals. Reopen this set to check your progress.");
              return;
            }
            setSummary(res);
            return;
          }
          if (batchId.startsWith("label-cu-") && (
              res.total_items !== detail.total_items || res.done_count !== detail.total_items ||
              !assignedBreakdown(res, res.done_count, res.total_items))) {
            setSummary(null);
            setError("Could not verify the totals. Reopen this set to check your progress.");
            return;
          }
          setSummary(res);
          if (res.flagged_changes) setChanges(res.flagged_changes);
          if (res.check_score) {
            setCheckScore(res.check_score);
          }
          if (typeof res.daily_streak === "number") {
            setDailyStreak(res.daily_streak);
          }
          if (res.flagged_resolved_message !== undefined) {
            setFlaggedResolvedMessage(res.flagged_resolved_message ?? null);
          }
          return;
        } catch (e: unknown) {
          if (request !== summaryRequest.current) return;
          const freshSecret = activeSecret.current;
          if (attempt === 0 && isAdminAuthError(e) && freshSecret && freshSecret !== usedSecret) {
            continue;
          }
          setSummary(null);
          if (batchId === FUN_CHOICE && !isAdminAuthError(e)) {
            setError("Could not load your totals. Reopen this set to try again.");
            return;
          }
          handleGradeDeckReadError(e, "Could not load batch summary", {
            clearSecret,
            setError,
          });
          return;
        }
      }
    },
    [secret, clearSecret, isAccountLabeler, local, effectiveExpert, read],
  );

  const startBatch = useCallback(
    async (targetStage: "examples" | "batch", overrideBatchId?: string) => {
      const cleanName = isAccountLabeler
        ? accountDisplayName
        : normalizeLabelerName(nameInput);
      if (!cleanName) return;
      const targetBatchId = overrideBatchId ?? selectedBatchId;
      const isComparison = targetBatchId === FUN_CHOICE;
      if (isComparison && !canCompare) return;
      const request = ++batchDetailRequest.current;
      setError(null);
      setLoading(true);
      try {
        const detail = await read<UnifiedBatchDetailResponse>(
          batchDetailPath(targetBatchId),
          secret,
          isComparison ? { cache: "no-store" } : labelRequestInit(isAccountLabeler ? null : cleanName),
        );
        if (request !== batchDetailRequest.current) return;
        const detailCountsValid =
          typeof detail?.total_items === "number" &&
          Number.isInteger(detail.total_items) &&
          detail.total_items >= 0 &&
          Array.isArray(detail.items) &&
          detail.total_items >= detail.items.length &&
          (detail.already_completed === undefined ||
            (typeof detail.already_completed === "number" &&
              Number.isInteger(detail.already_completed) &&
              detail.already_completed >= 0));
        if (detail?.batch_id !== targetBatchId || !detailCountsValid || (local && !targetBatchId.startsWith("label-cu-")) ||
            (isComparison ? !validFunChoiceBatch(detail) : detail.surface === FUN_SURFACE)) {
          setError("Could not verify this set. Reopen the inbox and try again.");
          return;
        }
        if (detail.total_items <= 0) {
          setError("This set has no cards ready right now.");
          return;
        }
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
        setSaving(false);
        setGrader(cleanName);
        setSessionSaved(0);
        setSessionSkipped(0);
        setSessionHistory([]);
        setSessionAnswers({});
        setPendingFixTag(null);
        setComparisonOmit(null);
        pairInDoubt.current = null;
        summaryRequest.current += 1;
        setSummary(null);
        setLastCheckFeedback(null);
        setNote("");
        setBatchDetail(detail);
        if (detail.flagged_changes) setChanges(detail.flagged_changes);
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
        setFixNote("");
        setNoteOpen(false);
        setPendingFix(false);
        setGuideFromCard(false);
        const guideKey = guideSeenStorageKey(detail.batch_id, cleanName);
        const alreadySawGuide = isComparison || canCompare || Boolean(guideSeenMap[guideKey] || (!local && readSeenGuideMap()[guideKey]));
        const hasPracticeExamples = Boolean(detail.examples && detail.examples.length > 0);
        if (targetStage === "batch" && detail.items.length === 0) {
          setStage("summary");
          await loadSummary(detail, cleanName, Math.max(detail.already_completed ?? 0, detail.total_items));
        } else if (targetStage === "examples" && !hasPracticeExamples) {
          if (detail.items.length === 0) {
            setStage("summary");
            await loadSummary(detail, cleanName, Math.max(detail.already_completed ?? 0, detail.total_items));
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
        if (request !== batchDetailRequest.current) return;
        if (isComparison && !isAdminAuthError(e)) {
          setError("Could not load these comparisons. Reopen this set to try again.");
          return;
        }
        handleGradeDeckReadError(e, "Could not load this set. Try again.", {
          clearSecret,
          setError,
        });
      } finally {
        if (request === batchDetailRequest.current) {
          setLoading(false);
          setInitialBatchesLoaded(true);
        }
      }
    },
    [isAccountLabeler, accountDisplayName, nameInput, selectedBatchId, secret, clearSecret, guideSeenMap, loadSummary, read, local, canCompare],
  );

  /** Straight into a set, by way of its examples the first time (helpers only). */
  const openNow = (set: UnifiedBatchSummaryOption) => {
    const needsPractice = !canCompare && set.example_count > 0 && !examplesDoneMap[set.batch_id] && set.completed_count === 0;
    void startBatch(needsPractice ? "examples" : "batch", set.batch_id);
  };

  const finishExamples = () => {
    if (!batchDetail || !grader) return;
    markExamplesCompleted(batchDetail.batch_id);
    setExamplesDoneMap((prev) => ({ ...prev, [batchDetail.batch_id]: true }));
    if (batchDetail.items.length === 0) {
      setStage("summary");
      void loadSummary(batchDetail, grader, Math.max(batchDetail.already_completed ?? 0, batchDetail.total_items));
    } else {
      setItemIdx(0);
      setStage("batch");
    }
  };

  const submitAnswer = useCallback(
    async (
      answer: string,
      { preview, playedReason, fixTag }: {
        preview?: SearchPreview;
        playedReason?: string;
        fixTag?: string;
      } = {},
    ) => {
      if (!batchDetail || !grader || saving) return;
      const item = batchDetail.items[itemIdx];
      if (!item || !hasCardWords(item) || itemLacksCardWords(item)) return;
      const choices = inInbox ? item.choices ?? [] : item.choices ?? batchDetail.choices;
      if (played && (!local || !pastPlay(item))) return;
      if (answer === "preview" || (inInbox && answer === "typed") || (searchTask && !local)) return;
      if (searchTask && answer !== "skip") {
        if (!isAccountLabeler || !preview || !["fits", "nothing", "miss"].includes(answer)) return;
        if (answer === "fits" && !preview.first_title) return;
      } else if (!choices.some((c) => c.value === answer)) return;
      if (answer === "typed" && (!note.trim() || note.length > 150)) {
        setError("Enter a search of up to 150 characters or skip.");
        return;
      }

      setSaving(true);
      setError(null);
      const submittedOwnerKey = sessionOwnerKey;
      const submittedDetailGen = batchDetailRequest.current;
      const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
      const rawOptionalNote = note.trim();
      const rawFixNote = fixNote.trim();
      const markUnconfirmedRevision = () => {
        if (comparing && !sessionAnswers[item.item_key]) pairInDoubt.current = item.item_key;
        if (!canUseBack || !sessionAnswers[item.item_key] || sessionAnswers[item.item_key]?.lockedCheck) return;
        const attemptedFixNote = answer === "fix" ? rawFixNote : "";
        const attemptedFixTag = answer === "fix" ? (fixTag ?? null) : null;
        if (answer === "fix") {
          setPendingFixTag(attemptedFixTag);
        }
        setSessionAnswers((prev) => {
          const existing = prev[item.item_key];
          if (!existing || existing.lockedCheck) return prev;
          return {
            ...prev,
            [item.item_key]: {
              ...existing,
              unconfirmedRevision: {
                attemptedAnswer: answer,
                note: rawOptionalNote,
                fixNote: attemptedFixNote,
                fixTag: attemptedFixTag,
                omit: comparisonOmit,
              },
            },
          };
        });
      };
      try {
        const outgoingNote =
          answer === "fix" ? formatFixReasonNote(fixTag, rawFixNote, rawOptionalNote) : rawOptionalNote;
        const isRevision = canUseBack && Boolean(sessionAnswers[item.item_key]);
        if (isRevision && sessionAnswers[item.item_key]?.lockedCheck) {
          setError("Check cards cannot be revised. Use Next to continue.");
          return;
        }
        const requireStrictSignedInAnswer = isAccountLabeler && !local && !comparing && !inInbox;
        if (requireStrictSignedInAnswer && !expectedServerGraderRef.current) {
          setError("Could not verify this answer. Reload the inbox and try again.");
          return;
        }
        const payloadBody: Record<string, unknown> = {
          batch_id: batchDetail.batch_id,
          expert: effectiveExpert,
          position: item.position,
          item_key: item.item_key,
          answer,
          note: inInbox || comparing || answer === "skip" ? null : outgoingNote || null,
          ...(isRevision || (comparing && pairInDoubt.current === item.item_key) ? { revise: true } : {}),
          ...(comparing && comparisonOmit !== null ? { comparison_omit: comparisonOmit } : {}),
          ...(comparing && Array.isArray(batchDetail.choices)
            ? { comparison_labels: batchDetail.choices.map((choice) => choice.label) }
            : {}),
          ...(played && playedReason ? { played_reason: playedReason } : {}),
          ...(searchTask && preview && answer !== "skip" ? { preview_receipt: preview.receipt } : {}),
          ...(inInbox || showEarnings ? { elapsed_ms: elapsed() } : {}),
        };
        if (!isAccountLabeler) {
          payloadBody.grader = grader;
        }
        let res: Response;
        if (local) {
          res = await local.post("answers", payloadBody);
        } else {
          const answerPath = comparing
            ? "/api/admin/ranking/label/comparison-answers"
            : "/api/admin/ranking/label/answers";
          res = await saveWithOneRetry(
            () =>
              adminFetch(answerPath, secret, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payloadBody),
              }),
            sleep,
            startWait,
          );
        }
        if (submittedDetailGen !== batchDetailRequest.current || submittedOwnerKey !== sessionOwnerKeyRef.current) {
          return;
        }
        clearNotice();
        if (!res.ok) {
          const text = inInbox || comparing ? "" : await res.text().catch(() => "");
          if (!local && (res.status === 401 || res.status === 403)) {
            clearSecret({ rejected: true });
            return;
          }
          if (preview && (res.status === 409 || res.status === 422)) return "expired" as const;
          if (comparing && (res.status === 409 || res.status === 404)) {
            setError("This pair changed. Return to your inbox and reopen the set.");
            return;
          }
          if (canUseBack && res.status === 422 && /check card/i.test(text)) {
            setSessionAnswers((prev) => {
              const existing = prev[item.item_key];
              return {
                ...prev,
                [item.item_key]: {
                  answer: existing?.answer ?? answer,
                  note: existing?.note ?? rawOptionalNote,
                  fixNote: existing?.fixNote ?? rawFixNote,
                  fixTag: existing?.fixTag ?? fixTag ?? null,
                  lockedCheck: true,
                },
              };
            });
            setPendingFix(false);
            setError("Check cards cannot be revised. Use Next to continue.");
            return;
          }
          if (!isAdminRefusal(new AdminApiError(res.status, ""))) {
            markUnconfirmedRevision();
          }
          setError(text || `Could not save (${res.status})`);
          return;
        }
        const answerPayload = (await res.json().catch(() => null)) as UnifiedLabelAnswerResponse | null;
        const expectedGraderKey = isAccountLabeler ? expectedServerGraderRef.current : grader;
        const answerGraderPresent =
          answerPayload !== null && typeof answerPayload === "object" && "grader" in answerPayload;
        const graderMismatch = Boolean(
          (requireStrictSignedInAnswer || expectedGraderKey || answerGraderPresent) &&
            (typeof answerPayload?.grader !== "string" ||
              !answerPayload.grader.trim() ||
              (requireStrictSignedInAnswer && !expectedGraderKey) ||
              (expectedGraderKey &&
                answerPayload.grader.toLowerCase() !== expectedGraderKey.toLowerCase())),
        );
        const surfacePresent =
          answerPayload !== null && typeof answerPayload === "object" && "surface" in answerPayload;
        const surfaceMismatch = Boolean(
          (requireStrictSignedInAnswer || surfacePresent) &&
            batchDetail.surface &&
            (typeof answerPayload?.surface !== "string" ||
              answerPayload?.surface !== batchDetail.surface),
        );
        const expertPresent =
          answerPayload !== null && typeof answerPayload === "object" && "expert" in answerPayload;
        const expertMismatch = Boolean(
          isAccountLabeler &&
            (requireStrictSignedInAnswer || expertPresent) &&
            (typeof answerPayload?.expert !== "boolean" ||
              answerPayload?.expert !== effectiveExpert),
        );
        if (graderMismatch || surfaceMismatch || expertMismatch) {
          markUnconfirmedRevision();
          setError("Could not verify this answer. Try again or reload the inbox.");
          return;
        }
        if (
          answerPayload?.status === "ok" &&
          answerPayload.batch_id === batchDetail.batch_id &&
          answerPayload.item_key === item.item_key &&
          answerPayload.position === item.position &&
          answerPayload.check_feedback?.is_check === true &&
          typeof answerPayload.answer === "string" &&
          choices.some((c) => c.value === answerPayload.answer) &&
          answerPayload.answer !== answer
        ) {
          const savedLockedNote = answerPayload.note ?? "";
          if (answerPayload.check_feedback?.line) {
            setLastCheckFeedback(answerPayload.check_feedback);
          }
          if (answerPayload.check_score) {
            setCheckScore(answerPayload.check_score);
          }
          if (typeof answerPayload.daily_streak === "number") {
            setDailyStreak(answerPayload.daily_streak);
          }
          setNote(savedLockedNote);
          setNoteOpen(savedLockedNote.length > 0);
          setFixNote("");
          setPendingFixTag(null);
          if (canUseBack) {
            setSessionAnswers((prev) => ({
              ...prev,
              [item.item_key]: {
                answer: answerPayload.answer,
                note: savedLockedNote,
                fixNote: "",
                fixTag: null,
                lockedCheck: true,
              },
            }));
          }
          setPendingFix(false);
          setError("This check card was already locked with your first answer. Use Next to continue.");
          return;
        }
        if (
          answerPayload?.status !== "ok" ||
          answerPayload.batch_id !== batchDetail.batch_id ||
          (comparing &&
            (answerPayload.surface !== FUN_SURFACE ||
              (answerPayload.comparison_omit ?? null) !== comparisonOmit)) ||
          answerPayload.item_key !== item.item_key ||
          answerPayload.position !== item.position ||
          answerPayload.answer !== answer
        ) {
          markUnconfirmedRevision();
          setError("Could not verify this answer. Try again or reload the inbox.");
          return;
        }
        const isLockedCheck = answerPayload?.check_feedback?.is_check === true;
        if (showEarnings && answerPayload?.earning_detail != null) {
          const detail = answerPayload.earning_detail;
          const matches = answerPayload.status === "ok" && answerPayload.batch_id === batchDetail.batch_id &&
            answerPayload.item_key === item.item_key && answerPayload.position === item.position && answerPayload.answer === answer;
          setEarnings(matches && validEarning(detail) ? { detail, amount: detail.since_payment } : null);
        } else if (showEarnings && answer !== "skip") {
          // A receipt without the updated total must not leave a stale estimate on screen.
          setEarnings((current) => current?.detail ? null : current);
        }
        if (answerPayload?.check_feedback?.is_check === true && answerPayload.check_feedback.line) {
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
        const savedNote = isLockedCheck && "note" in answerPayload ? (answerPayload.note ?? "") : rawOptionalNote;
        const savedFixNote = answer === "fix" && (!isLockedCheck || !("note" in answerPayload) || savedNote === rawFixNote) ? rawFixNote : "";
        const savedFixTag = answer === "fix" && (!isLockedCheck || !("note" in answerPayload) || savedNote === rawFixNote) ? (fixTag ?? null) : null;
        const nextAnswers = canUseBack
          ? {
              ...sessionAnswers,
              [item.item_key]: {
                answer,
                note: savedNote,
                fixNote: savedFixNote,
                fixTag: savedFixTag,
                omit: comparisonOmit,
                lockedCheck: isLockedCheck || Boolean(sessionAnswers[item.item_key]?.lockedCheck),
              },
            }
          : sessionAnswers;
        if (canUseBack) {
          setSessionAnswers(nextAnswers);
          setSessionHistory((prev) => {
            const top = prev[prev.length - 1];
            const entry = { itemIdx, itemKey: item.item_key, answer, note: isLockedCheck && "note" in answerPayload ? (answerPayload.note ?? "") : outgoingNote };
            if (top && top.itemKey === item.item_key) {
              return [...prev.slice(0, -1), entry];
            }
            return [...prev, entry];
          });
        }
        setPendingFix(false);
        if (comparing) setComparisonOmit(null);
        if (inInbox && answer === "skip") setSessionSkipped((s) => s + 1);
        else if (!isRevision) setSessionSaved((s) => s + 1);
        const nextIdx = itemIdx + 1;
        const ends = nextIdx >= batchDetail.items.length;
        // The inbox counts what is saved, without waiting for its next list. After a step back
        // this card may have been counted already.
        const savedByNow = (batchDetail.already_completed ?? 0) + nextIdx;
        setBatches((prev) =>
          prev.map((b) =>
            b.batch_id === batchDetail.batch_id
              ? { ...b, completed_count: ends ? b.total_items : Math.min(b.total_items, Math.max(b.completed_count, savedByNow)) }
              : b,
          ),
        );
        if (ends) {
          setNote("");
          setFixNote("");
          setPendingFixTag(null);
          setNoteOpen(false);
          setStage("summary");
          const savedInSet = batchDetail.items.reduce(
            (count, it) => count + (nextAnswers[it.item_key] ? 1 : 0),
            0,
          );
          void loadSummary(
            batchDetail,
            grader,
            Math.min(batchDetail.total_items, (batchDetail.already_completed ?? 0) + savedInSet),
          );
        } else {
          const nextItem = batchDetail.items[nextIdx];
          const savedNext = nextItem ? nextAnswers[nextItem.item_key] : undefined;
          const nextDraft = savedNext?.unconfirmedRevision ?? savedNext;
          const nextNote = nextDraft?.note ?? "";
          setNote(nextNote);
          setNoteOpen(nextNote.length > 0);
          setFixNote(nextDraft?.fixNote ?? "");
          setPendingFixTag(nextDraft?.fixTag ?? null);
          setComparisonOmit(nextDraft?.omit ?? null);
          setItemIdx(nextIdx);
        }
      } catch (e: unknown) {
        if (submittedDetailGen !== batchDetailRequest.current || submittedOwnerKey !== sessionOwnerKeyRef.current) {
          return;
        }
        clearNotice();
        markUnconfirmedRevision();
        setError(!inInbox && !comparing && e instanceof Error ? e.message : "Could not save answer");
      } finally {
        if (submittedDetailGen === batchDetailRequest.current && submittedOwnerKey === sessionOwnerKeyRef.current) {
          setSaving(false);
        }
      }
    },
    [batchDetail, grader, isAccountLabeler, saving, itemIdx, effectiveExpert, fixNote, note, secret, startWait, clearNotice, clearSecret, loadSummary, inInbox, comparing, comparisonOmit, elapsed, searchTask, played, local, showEarnings, canUseBack, sessionAnswers, sessionOwnerKey],
  );

  const canStepBack = canUseBack && !saving && !pendingFix && sessionHistory.length > 0;

  const handleStepBack = useCallback(() => {
    if (!canUseBack || saving || sessionHistory.length === 0) return;
    batchDetailRequest.current += 1;
    setLoading(false);
    const previous = sessionHistory[sessionHistory.length - 1];
    setSessionHistory((prev) => prev.slice(0, -1));
    setItemIdx(previous.itemIdx);
    const saved = sessionAnswers[previous.itemKey];
    const restoredDraft = saved?.unconfirmedRevision ?? saved;
    const restoredNote = restoredDraft?.note ?? "";
    setNote(restoredNote);
    setNoteOpen(restoredNote.length > 0);
    setFixNote(restoredDraft?.fixNote ?? "");
    setPendingFixTag(restoredDraft?.fixTag ?? null);
    setComparisonOmit(restoredDraft?.omit ?? null);
    setPendingFix(false);
    setError(null);
    setLastCheckFeedback(null);
    if (stage === "summary") {
      summaryRequest.current += 1;
      setStage("batch");
    }
  }, [canUseBack, saving, sessionHistory, sessionAnswers, stage]);

  const handleStepForward = useCallback(() => {
    if (!canUseBack || saving || !batchDetail) return;
    const currentItem = batchDetail.items[itemIdx];
    const savedCurrent = currentItem ? sessionAnswers[currentItem.item_key] : undefined;
    if (!currentItem || !savedCurrent) return;
    setSessionHistory((prev) => {
      const top = prev[prev.length - 1];
      const entry = {
        itemIdx,
        itemKey: currentItem.item_key,
        answer: savedCurrent.answer,
        note: savedCurrent.note,
      };
      if (top && top.itemKey === currentItem.item_key) {
        return [...prev.slice(0, -1), entry];
      }
      return [...prev, entry];
    });
    setPendingFix(false);
    setError(null);
    const nextIdx = itemIdx + 1;
    if (nextIdx >= batchDetail.items.length) {
      setNote("");
      setFixNote("");
      setPendingFixTag(null);
      setNoteOpen(false);
      setStage("summary");
      if (grader) {
        const savedInSet = batchDetail.items.reduce(
          (count, it) => count + (sessionAnswers[it.item_key] ? 1 : 0),
          0,
        );
        void loadSummary(
          batchDetail,
          grader,
          Math.min(batchDetail.total_items, (batchDetail.already_completed ?? 0) + savedInSet),
        );
      }
    } else {
      const nextItem = batchDetail.items[nextIdx];
      const savedNext = nextItem ? sessionAnswers[nextItem.item_key] : undefined;
      const nextDraft = savedNext?.unconfirmedRevision ?? savedNext;
      const nextNote = nextDraft?.note ?? "";
      setNote(nextNote);
      setNoteOpen(nextNote.length > 0);
      setFixNote(nextDraft?.fixNote ?? "");
      setPendingFixTag(nextDraft?.fixTag ?? null);
      setComparisonOmit(nextDraft?.omit ?? null);
      setItemIdx(nextIdx);
    }
  }, [canUseBack, saving, batchDetail, itemIdx, sessionAnswers, grader, loadSummary]);

  const handleChoiceTrigger = useCallback(
    (choiceValue: string) => {
      // Assigned tasks reject free text. Only ordinary sets can collect a Fix note.
      if (saving) return;
      if (!inInbox && choiceValue === "fix") {
        setPendingFix(true);
        return;
      }
      void submitAnswer(choiceValue);
    },
    [inInbox, saving, submitAnswer],
  );

  useEffect(() => {
    if (!pendingFix) return;
    fixNoteInputRef.current?.focus();
  }, [pendingFix]);

  useEffect(() => {
    if (stage !== "batch" || !batchDetail || searchTask || played) return;
    const currentItem = batchDetail.items[itemIdx];
    if (!currentItem || itemLacksCardWords(currentItem)) return;
    const activeChoices = inInbox
      ? (currentItem.choices ?? []).filter((c) => c.value !== "typed")
      : batchDetail.items[itemIdx]?.choices ?? batchDetail.choices;
    const onKeyDown = (e: KeyboardEvent) => {
      if (pendingFix) return;
      const target = e.target as HTMLElement | null;
      if (e.repeat || e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) return;
      if ((e.key === "Backspace" || e.key === "z" || e.key === "Z") && canStepBack) {
        e.preventDefault();
        handleStepBack();
        return;
      }
      if (canUseBack && sessionAnswers[currentItem.item_key]?.lockedCheck) {
        return;
      }
      const idx = CHOICE_KEY_HINTS.indexOf(e.key);
      if (idx >= 0 && idx < activeChoices.length) {
        e.preventDefault();
        handleChoiceTrigger(activeChoices[idx].value);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [stage, batchDetail, itemIdx, pendingFix, handleChoiceTrigger, inInbox, searchTask, played, canStepBack, handleStepBack, canUseBack, sessionAnswers]);

  const cleanName = isAccountLabeler
    ? accountDisplayName
    : normalizeLabelerName(nameInput);
  const showOwnerResultsLink = accessLevel === "owner";
  const isOwner = !local && isAccountLabeler && accessLevel === "owner";
  const areaCounts = useAreaCounts(isOwner && stage === "intro", Boolean(searchEvalCounts?.graded));
  const handleArchiveDraftBatch = useCallback(
    async (batchId: string) => {
      if (!isOwner || archivingBatchId) return;
      setArchivingBatchId(batchId);
      setArchiveError(null);
      setArchiveNotice(null);
      try {
        const res = await adminFetchJSON<{
          batch_id: string;
          archived: boolean;
          already_archived?: boolean;
          count: number;
          saved_answers: number;
          forced?: boolean;
        }>(
          `/api/admin/ranking/label/drafts/${encodeURIComponent(batchId)}/archive?force=true`,
          secret,
          { method: "POST", credentials: "include" },
        );
        archivedBatchIdsRef.current.add(batchId);
        setConfirmArchiveBatchId(null);
        const remainingBatches = listedBatches.filter((b) => !archivedBatchIdsRef.current.has(b.batch_id));
        const remainingAvailable = remainingBatches.filter(
          (b) => !(b.batch_id === FUN_CHOICE && b.unavailable_reason),
        );
        const nextAssigned = remainingAvailable.find((b) =>
          b.batch_id.startsWith("label-cu-") && b.completed_count < b.total_items,
        );
        const nextUnfinished = remainingAvailable.find(
          (b) => !b.record_only && b.completed_count < b.total_items,
        );
        const nextSelectedId =
          nextAssigned?.batch_id ?? nextUnfinished?.batch_id ?? remainingAvailable[0]?.batch_id ?? "";
        setBatches((prev) => prev.filter((b) => !archivedBatchIdsRef.current.has(b.batch_id)));
        if (explicitSelection.current === batchId || pickedBatch === batchId) {
          explicitSelection.current = "";
          setPickedBatch("");
        }
        setSelectedBatchId((selected) => (selected === batchId ? nextSelectedId : selected));
        const saved = typeof res?.saved_answers === "number" ? res.saved_answers : 0;
        setArchiveNotice(
          saved > 0
            ? `Archived set. ${saved} saved ${saved === 1 ? "answer stays" : "answers stay"} preserved.`
            : "Archived set. Saved answers stay preserved.",
        );
        await loadBatches(listGrader);
      } catch (e: unknown) {
        if (isAdminAuthError(e)) {
          clearSecret({ rejected: true });
        } else {
          let detail = "Could not archive this set right now.";
          if (e instanceof AdminApiError && e.body) {
            try {
              const parsed = JSON.parse(e.body) as { detail?: unknown };
              if (typeof parsed.detail === "string" && parsed.detail.trim()) {
                detail = parsed.detail.trim();
              }
            } catch {
              // Non-JSON error body; keep plain fallback.
            }
          }
          setArchiveError(detail);
        }
      } finally {
        setArchivingBatchId(null);
      }
    },
    [isOwner, archivingBatchId, secret, listedBatches, pickedBatch, loadBatches, listGrader, clearSecret],
  );
  const currentBatch =
    batches.find((b) => b.batch_id === selectedBatchId) || batches[0] || null;
  const updates = isAccountLabeler && !local && changes.length > 0
    ? <FlagUpdates changes={changes} /> : null;

  // A resumed inbox may have crossed midnight or been answered on another device.
  // The clock only prompts a refresh. The server decides which section to show.
  useEffect(() => {
    if (stage !== "intro" || !linksReady || discoverOpen || local ||
        !isAccountLabeler || accessLevel !== "owner" || !secret) return;
    const clock = new Intl.DateTimeFormat("en-US", { timeZone: "America/Los_Angeles" });
    let day = clock.format();
    function refresh() {
      if (document.visibilityState !== "visible") return;
      day = clock.format();
      void loadBatches(listGrader);
    }
    const timer = window.setInterval(() => {
      if (day !== clock.format()) refresh();
    }, 60_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [stage, linksReady, discoverOpen, local, isAccountLabeler, accessLevel, secret, loadBatches, listGrader]);

  // Keep progress in the same position when the set list reloads mid-edit.
  const progress = local ? <LocalLabelProgress local={local} /> : isAccountLabeler &&
    <LabelProgress onEarnings={showEarnings ? setEarnings : undefined} />;
  // Background set probes can temporarily replace the list on token renewal.
  // Keep the active round outside the list, scoped to this owner session.
  const canReviewDiscover = !local && isAccountLabeler && accessLevel === "owner" && Boolean(secret);
  const discover = canReviewDiscover && discoverOpen && <DiscoverRound skips={discoverSkips} close={(saved) => {
    setDiscoverOpen(false);
    // One saved grade finishes it for the day, so the inbox can say so before its next list is here.
    if (saved) setInboxOrder((order) => order?.map((slot) => slot.id === "discover" ? { ...slot, finished: true } : slot));
    void loadBatches(listGrader);
  }} />;
  // A token refresh briefly replaces the list. Keep these siblings mounted
  // in the same order until the signed-in account or its role changes.
  // The key holds their place while what is above them comes and goes.
  const inboxTools = (
    <Fragment key="tools">
      {progress}
      {!local && isAccountLabeler && accessLevel === "owner" && <FunProgressPanel />}
      {discover}
    </Fragment>
  );
  if (
    stage === "intro" &&
    (!initialBatchesLoaded || !otherGradingSettled || !searchEvalSettled || (listedFrom !== listPath && !batchesError))
  ) {
    return (
      <Shell balance={balance} showOwnerResultsLink={showOwnerResultsLink} showSwitch={isOwner}>
        <p className="mb-4 text-sm text-text-secondary-strong">Loading labeling set…</p>
        {inboxTools}
      </Shell>
    );
  }

  if (stage === "intro") {
    const byId = new Map(batches.map(b => [b.batch_id, b]));
    const otherById = new Map(otherGradingRows.map(row => [row.id, row]));
    const remaining = new Map(links.map(row => [row.id, row.remaining]));
    for (const b of batches) remaining.set(b.batch_id, Math.max(0, b.total_items - b.completed_count));

    const discoverSlot = canReviewDiscover ? inboxOrder?.find(slot => slot.id === "discover") : undefined;
    if (discoverSlot?.title && typeof discoverSlot.finished === "boolean") {
      remaining.set("discover", discoverSlot.finished ? 0 : 1);
    }

    // Keep the server's order across ordinary sets and independently loaded links.
    // An older server has no marks. Keep its existing rows usable during rollout.
    const order = inboxOrder ?? [
      ...batches.map(b => ({ id: b.batch_id, record_only: b.record_only, start_here: b.start_here, optional: b.optional })),
      ...links.map(row => ({ id: row.id, record_only: false, start_here: false, optional: undefined })),
    ];
    const slotById = new Map(order.map(slot => [slot.id, slot]));
    const visible = order.filter(slot => remaining.has(slot.id));
    const unfinished = visible.filter(slot => !slot.record_only && remaining.get(slot.id) !== 0);
    const waitingRows = unfinished.filter(slot => !secondary(slot));
    const optionalRows = unfinished.filter(slot => secondary(slot));
    const hasOwnerTeamCard = isOwner && teamClustersAwaiting !== null && teamClustersAwaiting > 0;
    const hasOwnerCuCard = isOwner && Boolean(cuFactsSummary?.datasetPresent);
    const totalOptionalCount = optionalRows.length + (hasOwnerTeamCard ? 1 : 0) + (hasOwnerCuCard ? 1 : 0);
    const recordRows = visible.filter(slot => slot.record_only);
    const finishedRows = visible.filter(slot => !slot.record_only && remaining.get(slot.id) === 0);
    const first = waitingRows[0];
    // The server may have marked a row now folded into Optional grading.
    // Use the first remaining row in its order for both the mark and the action.
    const startId = (canCompare && inboxOrder) || first?.start_here ? first?.id : undefined;
    const selectedBatchMeta = byId.get(pickedBatch) ?? (startId ? byId.get(startId) : currentBatch);
    const directStart = selectedBatchMeta != null &&
      selectedBatchMeta.batch_id.startsWith("label-cu-") && selectedBatchMeta.example_count === 0;
    const alreadyDidExamples = Boolean(selectedBatchMeta && examplesDoneMap[selectedBatchMeta.batch_id]);
    const batchHasPractice = Boolean(selectedBatchMeta && selectedBatchMeta.example_count > 0);
    const optionalSelection = selectedBatchMeta && secondary(slotById.get(selectedBatchMeta.batch_id) ?? { id: selectedBatchMeta.batch_id })
      && pickedBatch !== selectedBatchMeta.batch_id;
    const linkedStart = startId && !byId.has(startId) && !byId.has(pickedBatch) ? startId : undefined;
    const startMark = (
      <span className="mb-1 block text-xs font-bold text-accent-brand">Start here</span>
    );

    const someUnchecked = batchesError || otherGradingFailedCount > 0 || searchEvalFailed;
    // After a failed read the sets below are the last ones that loaded, so they are not added up.
    const total = batchesError ? null : waitingLine(
      waitingRows.filter(({ id }) => id !== "discover").map(({ id }) => remaining.get(id)),
      { discover: waitingRows.some(({ id }) => id === "discover"), someUnchecked: someUnchecked || Boolean(heldComparison) },
    );
    const toward = {
      counts: areaCounts,
      searches: searchEvalCounts && { ...searchEvalCounts, left: searchRemaining ?? 0 },
      unchecked: someUnchecked,
      sets: batchesError ? [] : [...waitingRows, ...optionalRows].flatMap(({ id }): OpenSet[] => {
        const set = byId.get(id);
        return set ? [{ id, title: formatLabelCardEyebrowDate(set.title), left: remaining.get(id) ?? 0 }] : [];
      }),
    };

    const renderBatchButton = (b: UnifiedBatchSummaryOption) => {
      const active = !linkedStart && !optionalSelection && b.batch_id === (selectedBatchMeta?.batch_id || selectedBatchId);
      const remaining = Math.max(0, b.total_items - b.completed_count);
      const breakdown = inboxBreakdown(b);
      const progressBadge =
        b.total_items > 0 && remaining === 0 ? "Done" : `${remaining} left`;
      const canArchiveDraft =
        isOwner &&
        b.batch_id.startsWith("label-drafts-") &&
        b.total_items === 50 &&
        b.completed_count < 50;
      const isConfirmingArchive = confirmArchiveBatchId === b.batch_id;
      const isArchiving = archivingBatchId === b.batch_id;
      const rowButton = (
        <button
          key={canArchiveDraft ? undefined : b.batch_id}
          type="button"
          onClick={() => {
            pickBatch(b.batch_id);
            if (remaining || !b.total_items) return;
            // The action sits above Past sets. Follow a deliberate selection,
            // including a second tap on the same row, after React commits it.
            requestAnimationFrame(() => {
              const action = primaryAction.current;
              if (!action || action.dataset.summaryFor !== b.batch_id) return;
              action.focus({ preventScroll: true });
              action.scrollIntoView?.({ block: "center" });
            });
          }}
          className={`w-full rounded-lg border p-3 text-left transition-colors ${
            active
              ? "border-accent-brand bg-accent-brand/5"
              : "border-surface-border bg-surface-deep hover:bg-surface-elevated"
          }`}
        >
          {startId === b.batch_id && startMark}
          <div className="flex items-center justify-between gap-2">
            <span className="text-sm font-semibold text-text-primary">
              {formatLabelCardEyebrowDate(b.title)}
            </span>
            <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
              {progressBadge}
            </span>
          </div>
          <p className="mt-1 text-xs text-text-secondary-strong">{b.used_for?.trim() || purposeFor(b.question_kind, b.short_label)}</p>
          {breakdown && <p className="mt-1 text-xs text-text-secondary-strong">{breakdown}</p>}
        </button>
      );
      if (!canArchiveDraft) return rowButton;
      return (
        <div key={b.batch_id} className="space-y-1.5">
          {rowButton}
          {!isConfirmingArchive ? (
            <div className="flex justify-end px-1">
              <button
                type="button"
                data-testid="archive-draft-batch-btn"
                data-batch-id={b.batch_id}
                disabled={Boolean(archivingBatchId)}
                onClick={() => {
                  setArchiveError(null);
                  setArchiveNotice(null);
                  setConfirmArchiveBatchId(b.batch_id);
                }}
                className="rounded-md px-2 py-1 text-xs font-medium text-text-secondary-strong transition-colors hover:bg-surface-elevated hover:text-accent-danger disabled:opacity-50"
              >
                Archive set
              </button>
            </div>
          ) : (
            <div
              role="region"
              aria-label="Confirm archive set"
              data-testid="archive-draft-batch-confirm"
              className="rounded-lg border border-surface-border bg-surface-elevated p-2.5 text-xs text-text-primary"
            >
              <p className="font-medium">
                {b.completed_count === 0
                  ? "Archive this unanswered set?"
                  : `Archive this partly answered set? Your ${b.completed_count} saved ${b.completed_count === 1 ? "answer stays" : "answers stay"} preserved.`}
              </p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-testid="archive-draft-batch-confirm-btn"
                  disabled={isArchiving}
                  onClick={() => void handleArchiveDraftBatch(b.batch_id)}
                  className="min-h-[36px] rounded-lg bg-accent-danger px-3 py-1.5 text-xs font-semibold text-text-inverse disabled:opacity-50"
                >
                  {isArchiving ? "Archiving…" : "Confirm archive"}
                </button>
                <button
                  type="button"
                  data-testid="archive-draft-batch-cancel-btn"
                  disabled={isArchiving}
                  onClick={() => {
                    setConfirmArchiveBatchId(null);
                    setArchiveError(null);
                  }}
                  className="min-h-[36px] rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-semibold text-text-secondary-strong disabled:opacity-50"
                >
                  Cancel
                </button>
              </div>
              {archiveError && (
                <p role="alert" className="mt-1.5 text-xs font-medium text-accent-danger">
                  {archiveError}
                </p>
              )}
            </div>
          )}
        </div>
      );
    };

    const renderOtherGradingRow = (row: OtherGradingRow, recordOnly: boolean) => (
      <Link
        key={row.id}
        href={row.href}
        data-testid={`label-inbox-other-${row.id}`}
        className="block w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left transition-colors hover:bg-surface-elevated"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-semibold text-text-primary">{startId === row.id && startMark}{row.title}</span>
          <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
            {recordOnly ? "Open" : row.badge}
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
          <span className="text-sm font-semibold text-text-primary">{startId === "searches" && startMark}Searches</span>
          <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
            {searchRemaining === 0 ? "Done" : `${searchRemaining} left`}
          </span>
        </div>
        <p className="mt-1 text-xs text-text-secondary-strong">
          First result for real searches
          {searchHeld > 0 && <span className="block">{searchHeld} on hold because wording is missing.</span>}
        </p>
      </Link>
    );

    const renderSlot = (slot: { id: string; record_only?: boolean }) => {
      if (slot.id === "discover") return discoverSlot?.title ? (
        <DiscoverRow key={slot.id} title={discoverSlot.title} start={startId === slot.id && startMark}
          open={() => setDiscoverOpen(true)} />
      ) : null;
      const batch = byId.get(slot.id);
      if (batch) return renderBatchButton(batch);
      if (slot.id === "searches") return renderSearchesRow();
      const row = otherById.get(slot.id);
      return row ? renderOtherGradingRow(row, !!slot.record_only) : null;
    };

    return (
      <Shell balance={balance} showOwnerResultsLink={showOwnerResultsLink} showSwitch={isOwner}>
        <div className="mb-4 rounded-xl border border-surface-border bg-surface-card p-4 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            Labeling
          </p>
          <h1 className="mt-1 text-xl font-semibold text-text-primary">What’s waiting for you</h1>
          {total && <p data-testid="label-inbox-total" className="mt-1 text-sm text-text-secondary-strong">{total}</p>}
          {isOwner && <RemainingLine {...toward} />}
          {isAccountLabeler ? (
            !local && (
              <p className="mt-1.5 text-xs text-text-secondary-strong">
                Signed in as{" "}
                <strong className="font-semibold text-text-primary">{accountDisplayName}</strong>
                . Answers save automatically.
              </p>
            )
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
                  . Leave this unchecked if you’re helping.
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

          {archiveNotice && (
            <p
              role="status"
              data-testid="archive-draft-batch-notice"
              className="mt-2 rounded-lg border border-accent-success/40 bg-accent-success/10 px-3 py-2 text-xs font-medium text-text-primary"
            >
              {archiveNotice}
            </p>
          )}
          <div className="mt-4 space-y-2" data-testid="label-inbox-waiting">
            {isOwner && (
              <p
                data-testid="label-inbox-needs-you-heading"
                className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong"
              >
                Needs you now
              </p>
            )}
            {waitingRows.map(renderSlot)}
            {!isOwner && <TeamClustersCard awaiting={teamClustersAwaiting} />}
            {!isOwner && <CuFactLabelCard summary={cuFactsSummary} />}
            {heldComparison && (
              <div role="status" data-testid="comparison-unavailable"
                className="rounded-lg border border-surface-border bg-surface-deep p-3 text-sm text-text-primary">
                <p className="font-semibold">Which would you guess?</p>
                <p className="mt-1 text-text-secondary-strong">
                  We couldn’t restore today’s comparisons. Your saved answers are safe.
                </p>
                <button type="button" onClick={() => void loadBatches(listGrader)}
                  className="mt-1 min-h-[44px] font-semibold text-accent-brand">
                  Try again
                </button>
              </div>
            )}
            {!heldComparison &&
              !waitingRows.length &&
              (isOwner || !(teamClustersAwaiting && teamClustersAwaiting > 0)) &&
              !batchesError &&
              !error &&
              otherGradingFailedCount === 0 &&
              !searchEvalFailed && (
              <p
                role="status"
                data-testid="label-inbox-empty"
                className="rounded-lg border border-surface-border bg-surface-deep p-3 text-xs text-text-secondary-strong"
              >
                {totalOptionalCount > 0 ? "You’re caught up. Extra grading is optional." : "Nothing waiting right now."}
              </p>
            )}
          </div>
          {totalOptionalCount > 0 && (
            <details className="mt-3" data-testid="label-inbox-optional">
              <summary className="min-h-11 cursor-pointer py-3 text-sm font-semibold text-text-secondary-strong">
                {isOwner ? `Optional (${totalOptionalCount})` : `Optional grading (${totalOptionalCount})`}
              </summary>
              <div className="space-y-2">
                {optionalRows.map(renderSlot)}
                {isOwner && <TeamClustersCard awaiting={teamClustersAwaiting} />}
                {isOwner && <CuFactLabelCard summary={cuFactsSummary} />}
              </div>
            </details>
          )}
          {batchesError && (() => {
            const isMissingOrGone = batchesErrorStatus === 404 || batchesErrorStatus === 410;
            return (
              <div
                role={isMissingOrGone ? "status" : "alert"}
                data-testid="label-inbox-error"
                className={`mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-xs text-text-primary ${
                  isMissingOrGone ? "border-surface-border bg-surface-deep" : "border-status-loss/40 bg-surface-elevated"
                }`}
              >
                <span>{error || "Could not load labeling sets right now."}</span>
                {isMissingOrGone ? (
                  <Link
                    href="/grade"
                    className="inline-flex min-h-[44px] items-center rounded-lg border border-surface-border bg-surface-card px-3 font-semibold text-accent-brand"
                  >
                    Back to grading
                  </Link>
                ) : (
                  <button
                    type="button"
                    onClick={() => void loadBatches(listGrader)}
                    data-testid="label-inbox-retry"
                    className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 font-semibold text-accent-brand"
                  >
                    Try again
                  </button>
                )}
              </div>
            );
          })()}
          {(otherGradingFailedCount > 0 || searchEvalFailed) && (() => {
            const totalProbeFailures = otherGradingFailedCount + (searchEvalFailed ? 1 : 0);
            return (
              <div
                role="alert"
                data-testid="label-inbox-probe-error"
                className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-status-loss/40 bg-surface-elevated p-3 text-xs text-text-primary"
              >
                <span>
                  Couldn&apos;t check {totalProbeFailures} other grading{" "}
                  {totalProbeFailures === 1 ? "screen" : "screens"} right now.
                </span>
                <button
                  type="button"
                  onClick={() => setProbeAttempt((n) => n + 1)}
                  data-testid="label-inbox-probe-retry"
                  className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 font-semibold text-accent-brand"
                >
                  Try again
                </button>
              </div>
            );
          })()}

          {searchRemaining === 0 && searchHeld > 0 && (
            <p role="status" data-testid="label-inbox-searches-row" className="mt-3 text-sm text-text-secondary-strong">
              Searches · {searchHeld} on hold because wording is missing.
            </p>
          )}
          {(() => {
            const remainingCount = selectedBatchMeta
              ? Math.max(0, selectedBatchMeta.total_items - selectedBatchMeta.completed_count)
              : 0;
            const batchIsDone = Boolean(
              selectedBatchMeta && selectedBatchMeta.total_items > 0 && remainingCount === 0,
            );
            const skipExamplesFirst = Boolean(
              isOwner ||
                !batchHasPractice ||
                alreadyDidExamples ||
                (selectedBatchMeta && selectedBatchMeta.completed_count > 0),
            );
            const showPracticeFirstCopy = Boolean(
              !linkedStart &&
                !optionalSelection &&
                selectedBatchMeta &&
                batchHasPractice &&
                !skipExamplesFirst &&
                !directStart,
            );
            const showOptionalPracticeHint = Boolean(
              !linkedStart &&
                !optionalSelection &&
                selectedBatchMeta &&
                batchHasPractice &&
                isOwner &&
                !batchIsDone,
            );
            return (
              <>
                <p className="mt-5 text-sm leading-relaxed text-text-secondary-strong">
                  <strong className="font-semibold text-text-primary">
                    {showPracticeFirstCopy
                      ? `One card at a time. ${selectedBatchMeta!.example_count === 5 ? "Five" : selectedBatchMeta!.example_count} examples first.`
                      : "One card at a time."}
                  </strong>{" "}
                  {linkedStart
                    ? "Open the suggested set or choose another above."
                    : !optionalSelection && directStart
                      ? selectedBatchMeta.intro
                      : showPracticeFirstCopy
                        ? `Each card has everything you need. Start with ${selectedBatchMeta!.example_count} quick practice examples that explain the rules as you tap.`
                        : showOptionalPracticeHint
                          ? "Each card has everything you need. Practice examples are optional below."
                          : "Each card has everything you need."}
                </p>
                <InReach>{(() => {
                  if (linkedStart) {
                    const style = "flex min-h-[52px] w-full items-center justify-center rounded-xl bg-kit-accent px-4 py-3 font-semibold text-text-inverse";
                    if (linkedStart === "discover" && discoverSlot) return (
                      <button type="button" data-testid="label-linked-start" className={style}
                        onClick={() => setDiscoverOpen(true)}>Start {discoverSlot.title}</button>
                    );
                    const linked = linkedStart === "searches"
                      ? { href: "/grade/search", title: "Searches" }
                      : otherById.get(linkedStart);
                    if (linked) return <Link data-testid="label-linked-start" className={style}
                      href={linked.href}>Start {linked.title}</Link>;
                  }
                  if (optionalSelection) return null;
                  if (!selectedBatchMeta) return local ? <p role="status">No local assignments.</p> : null;
                  if (selectedBatchMeta.record_only && pickedBatch !== selectedBatchMeta.batch_id) return null;
                  if (directStart || skipExamplesFirst) {
                    const primaryLabel = batchIsDone
                      ? "View summary"
                      : selectedBatchMeta && selectedBatchMeta.completed_count > 0
                        ? `Continue (${remainingCount} left)`
                        : batchHasPractice
                          ? "Start real cards"
                          : directStart ? "Start labeling" : "Start cards";
                    return (
                      <>
                        <button
                          type="button"
                          disabled={!cleanName || loading}
                          ref={primaryAction}
                          data-summary-for={batchIsDone ? selectedBatchMeta.batch_id : undefined}
                          onClick={() => void startBatch("batch", selectedBatchMeta.batch_id)}
                          className="w-full min-h-[52px] rounded-xl bg-kit-accent px-4 py-2 text-base font-semibold text-text-inverse disabled:opacity-50"
                        >
                          {primaryLabel}
                          <span className="block text-sm font-medium">{formatLabelCardEyebrowDate(selectedBatchMeta.title)}</span>
                        </button>
                        {batchHasPractice && (
                          <button
                            type="button"
                            disabled={!cleanName || loading}
                            onClick={() => void startBatch("examples", selectedBatchMeta.batch_id)}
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
                      onClick={() => void startBatch("examples", selectedBatchMeta.batch_id)}
                      className="w-full min-h-[52px] rounded-xl bg-kit-accent px-4 py-2 text-base font-semibold text-text-inverse disabled:opacity-50"
                    >
                      Start {selectedBatchMeta?.example_count ?? 5} practice examples
                      <span className="block text-sm font-medium">{formatLabelCardEyebrowDate(selectedBatchMeta.title)}</span>
                    </button>
                  );
                })()}</InReach>
              </>
            );
          })()}

          {(recordRows.length > 0 || finishedRows.length > 0) && (
            <details className="mt-4 border-t border-surface-border" data-testid="label-inbox-archive">
              <summary className="cursor-pointer py-3 text-sm font-semibold text-text-secondary-strong">
                Past sets ({recordRows.length + finishedRows.length})
              </summary>
              {recordRows.length > 0 && (
                <>
                  <p className="mt-5 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                    Nothing reads these yet
                  </p>
                  <div className="mt-2 space-y-2" data-testid="label-inbox-record-only">
                    {recordRows.map(renderSlot)}
                  </div>
                </>
              )}

              {finishedRows.length > 0 && (
                <>
                  <p className="mt-5 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                    Finished
                  </p>
                  <div className="mt-2 space-y-2" data-testid="label-inbox-finished">
                    {finishedRows.map(renderSlot)}
                  </div>
                </>
              )}
            </details>
          )}

          {error && !batchesError && <p className="mt-3 text-sm text-accent-danger">{error}</p>}

          {dailyStreak > 0 && (
            <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep px-3 py-2 text-xs text-text-primary">
              Daily streak:{" "}
              <strong className="font-semibold">
                {dailyStreak} {dailyStreak === 1 ? "day" : "days"} in a row
              </strong>
            </div>
          )}

          {updates ?? (flaggedResolvedMessage && (
            <div
              data-testid="flagged-resolved-banner"
              className="mt-3 rounded-lg border border-accent-success/40 bg-accent-success/10 px-3 py-2 text-xs font-medium text-text-primary"
            >
              {flaggedResolvedMessage}
            </div>
          ))}
        </div>
        {isOwner && <TowardChecks {...toward} busy={loading} open={(id) => openNow(byId.get(id)!)} />}
        {inboxTools}
      </Shell>
    );
  }

  if (stage === "guide" && batchDetail) {
    const activeGrader = grader || cleanName;
    const guideKey = activeGrader ? guideSeenStorageKey(batchDetail.batch_id, activeGrader) : "";
    const activeGuideItem = batchDetail.items[itemIdx] ?? batchDetail.items[0] ?? null;
    const guideChoices = inInbox
      ? (activeGuideItem?.choices ?? []).filter((choice) => choice.value !== "typed")
      : activeGuideItem?.choices ?? batchDetail.choices;
    const remainingCount =
      batchDetail.items.length > 0
        ? Math.max(0, batchDetail.items.length - itemIdx)
        : batchDetail.total_items;
    const answeredCount = batchDetail.already_completed + itemIdx;

    return (
      <Shell balance={balance}>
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
                      if (!local) markGuideSeen(batchDetail.batch_id, activeGrader);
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

  const displayed = stage === "batch" ? batchDetail?.items[itemIdx]
    : stage === "examples" ? batchDetail?.examples[exampleIdx] : undefined;
  if (displayed && (!hasCardWords(displayed) || itemLacksCardWords(displayed))) {
    return (
      <Shell balance={balance}>
        <p role="alert" className="text-sm text-text-primary">This card is missing its wording. Reopen the set to try again.</p>
        <button type="button" className="mt-2 min-h-11 text-sm font-semibold" onClick={() => setStage("intro")}>Back to inbox</button>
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
      <Shell balance={balance}>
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
                ? `Right! ${correctChoice?.label ?? ex.correct_answer}`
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
        <Shell balance={balance}>
          <p className="text-sm text-text-secondary-strong">Loading summary…</p>
        </Shell>
      );
    }

    if (comparing) {
      const given = sessionAnswers[item.item_key];
      const remarked = given && !given.unconfirmedRevision && (given.omit ?? null) !== comparisonOmit;
      return (
        <Shell>
          <FunChoice item={item} completed={batchDetail.already_completed + sessionSaved}
            total={batchDetail.total_items} submit={handleChoiceTrigger}
            back={canStepBack ? handleStepBack : undefined}
            // A new mark on a pair that has its answer is saved by going on, too.
            next={given && (remarked ? () => handleChoiceTrigger(given.answer) : handleStepForward)}
            chosen={given && !given.unconfirmedRevision ? given.answer : null}
            unsure={Boolean(given?.unconfirmedRevision)}
            omitted={comparisonOmit} chooseOmission={setComparisonOmit}
            saving={saving} notice={notice} error={error}
            close={() => {
              summaryRequest.current += 1;
              setBatchDetail(null);
              setComparisonOmit(null);
              setStage("intro");
              void loadBatches(listGrader);
            }}
          />
        </Shell>
      );
    }
    const choices = inInbox ? (item.choices ?? []).filter((c) => c.value !== "typed") : item.choices ?? batchDetail.choices;
    if ((played && (!local || !pastPlay(item))) || (inInbox && choices.length === 0) ||
        (searchTask && (!local || !choices.some((c) => c.value === "skip")))) {
      return (
        <Shell balance={balance}>
          <p role="alert" className="text-sm text-text-primary">These choices are unavailable.</p>
          <button type="button" className="mt-2 min-h-11 text-sm font-semibold" onClick={() => setStage("intro")}>Back to inbox</button>
        </Shell>
      );
    }
    const typing = choices.some((c) => c.value === "typed");
    const total = batchDetail.items.length;
    const progressPct = Math.round(((itemIdx + 1) / Math.max(1, total)) * 100);
    const activeChoices = choices;
    const activeItemNoWords = itemLacksCardWords(item);
    const useTwoByTwo = activeChoices.length >= 4;
    const skipIndex = inInbox ? activeChoices.findIndex((opt) => opt.value === "skip") : -1;
    const nonSkipCount = skipIndex >= 0 ? activeChoices.length - 1 : activeChoices.length;
    const oddAnswerFullWidthIdx =
      nonSkipCount % 2 === 1
        ? (skipIndex >= 0 ? skipIndex - 1 : activeChoices.length - 1)
        : -1;
    const priorAnswer = item.prior_answer ?? item.saved_answer ?? item.owner_answer ?? null;
    const savedSessionEntry = canUseBack ? (sessionAnswers[item.item_key] ?? null) : null;
    const revisingAnswer = savedSessionEntry?.answer ?? null;
    const unconfirmedRevision = savedSessionEntry?.unconfirmedRevision ?? null;
    const confirmedRevisingAnswer = unconfirmedRevision ? null : revisingAnswer;
    const isLockedCheckCard = Boolean(savedSessionEntry?.lockedCheck);

    return (
      <Shell balance={balance}>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-text-secondary-strong">
          <span>
            {played ? "Played card" : searchTask ? "Search" : inInbox ? "Search & Discover" : grader} · Card {itemIdx + 1} of {total}
          </span>
          <span className="text-right">
            {inInbox && sessionTally}
            {checkScore && checkScore.checks_total > 0
              ? `${inInbox ? " · " : ""}Hidden test cards: ${checkScore.checks_correct} of ${checkScore.checks_total} right`
              : !inInbox && `${sessionTally}${isAccountLabeler ? "" : effectiveExpert ? " · gold" : " · helper"}`}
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

        <div className="mb-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            {canUseBack && (
              <button
                type="button"
                data-testid="label-back-button"
                disabled={!canStepBack}
                onClick={handleStepBack}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-semibold text-text-primary transition-colors [@media(hover:hover)]:hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-40"
              >
                <span aria-hidden="true">←</span>
                <span>Back</span>
                <span className="hidden sm:inline-flex h-5 w-5 items-center justify-center rounded border border-surface-border bg-surface-elevated text-[11px] font-mono text-text-secondary-strong">
                  Z
                </span>
              </button>
            )}
            {canUseBack && revisingAnswer && (
              <button
                type="button"
                data-testid="label-forward-button"
                disabled={saving}
                onClick={handleStepForward}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-semibold text-text-primary transition-colors [@media(hover:hover)]:hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-40"
              >
                <span>Next</span>
                <span aria-hidden="true">→</span>
              </button>
            )}
          </div>
          <div className="flex items-center gap-3">
            {canCompare && (
              <button
                type="button"
                data-testid="label-back-to-inbox-link"
                disabled={saving}
                aria-busy={saving || undefined}
                onClick={() => {
                  if (saving) return;
                  summaryRequest.current += 1;
                  batchDetailRequest.current += 1;
                  setLoading(false);
                  setStage("intro");
                  void loadBatches(listGrader);
                }}
                className="text-xs font-medium text-text-secondary-strong hover:underline disabled:cursor-not-allowed disabled:opacity-40"
              >
                Back to inbox
              </button>
            )}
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

        {played ? (
          <PlayedCardTask key={item.item_key} saving={saving}
            submit={(choice, playedReason) => void submitAnswer(choice, { playedReason })} />
        ) : searchTask && local ? (
          <SearchLabelTask
            key={`${batchDetail.batch_id}-${item.position}-${item.item_key}`}
            batchId={batchDetail.batch_id}
            item={item}
            saving={saving}
            post={local.post}
            waitForResult={waitForResult}
            submit={(choice, preview) => submitAnswer(choice, { preview })}
          />
        ) : (
          <>
            {!inInbox && !pendingFix && (
              <div className="mt-2.5">
                {!noteOpen && !typing ? (
                  !isLockedCheckCard && (
                    <button
                      type="button"
                      data-testid="label-add-note-link"
                      onClick={() => setNoteOpen(true)}
                      className="text-xs font-medium text-accent-brand hover:underline"
                    >
                      Add a note
                    </button>
                  )
                ) : (
                  <input
                    key={item.item_key}
                    aria-label={typing ? "What would you type in Search?" : "Optional note"}
                    className="mt-1 min-h-11 w-full rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-base font-normal text-text-primary"
                    placeholder={typing ? "Use your own words" : "What looks wrong?"}
                    value={note}
                    readOnly={saving || isLockedCheckCard}
                    disabled={isLockedCheckCard}
                    autoComplete="off"
                    maxLength={typing ? 150 : MAX_OPTIONAL_NOTE_INPUT_LENGTH}
                    onChange={(e) => {
                      if (saving || isLockedCheckCard) return;
                      setNote(e.target.value);
                      setError(null);
                    }}
                  />
                )}
              </div>
            )}

            {unconfirmedRevision && savedSessionEntry && (
              <p
                data-testid="label-unconfirmed-revision-banner"
                role="alert"
                className="mt-2.5 rounded-lg border border-accent-warning bg-accent-warning/10 px-3 py-2 text-xs font-medium text-text-primary"
              >
                Change to {formatAnswerLabel(unconfirmedRevision.attemptedAnswer)} is unconfirmed (earlier grade:{" "}
                {formatAnswerLabel(savedSessionEntry.answer)}). The server may have saved it. Choose your answer again to confirm.
              </p>
            )}

            {revisingAnswer && !unconfirmedRevision && (
              <p
                data-testid={isLockedCheckCard ? "label-locked-check-banner" : "label-revising-banner"}
                role="status"
                className="mt-2.5 flex flex-wrap items-center gap-2 rounded-lg border border-accent-brand/40 bg-accent-brand/10 px-3 py-2 text-xs text-text-primary"
              >
                <span className="font-medium">
                  {isLockedCheckCard
                    ? "Check card locked (already graded):"
                    : "Revising previous grade:"}
                </span>
                <span className={`rounded border px-2 py-0.5 font-semibold ${answerBadgeClass(revisingAnswer)}`}>
                  {formatAnswerLabel(revisingAnswer)}
                </span>
              </p>
            )}

            {priorAnswer && !revisingAnswer && (
              <p
                data-testid="label-prior-answer"
                className="mt-2.5 flex flex-wrap items-center gap-2 text-xs text-text-secondary-strong"
              >
                <span>Saved answer:</span>
                <span className={`rounded border px-2 py-0.5 font-semibold ${answerBadgeClass(priorAnswer)}`}>
                  {formatAnswerLabel(priorAnswer)}
                </span>
              </p>
            )}

            <div
              data-testid="label-choices-container"
              // The inline bottom adds the cookie banner's height to the class offsets (#12593).
              style={{ bottom: "calc(var(--label-bar-base) + var(--consent-banner-height, 0px))" }}
              className={`sticky bottom-16 md:bottom-0 [--label-bar-base:calc(4rem+env(safe-area-inset-bottom))] md:[--label-bar-base:0px] z-10 mt-4 -mx-1 border-t border-surface-border bg-surface-card/95 px-1 pt-3 pb-2 ${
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
                        onClick={() => void submitAnswer("fix", { fixTag: reason.tag })}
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
                    className="mt-2 w-full rounded-lg border border-surface-border bg-surface-base px-3 py-2 text-sm text-text-primary read-only:opacity-60"
                    value={fixNote}
                    readOnly={saving}
                    maxLength={MAX_FIX_NOTE_INPUT_LENGTH}
                    onChange={(e) => {
                      if (!saving) setFixNote(e.target.value);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !saving) {
                        e.preventDefault();
                        void submitAnswer("fix", { fixTag: pendingFixTag ?? undefined });
                      } else if (e.key === "Escape" && !saving) {
                        e.preventDefault();
                        setPendingFix(false);
                      }
                    }}
                  />
                  {note.trim() && (
                    <p
                      data-testid="label-fix-optional-note-preview"
                      className="mt-2 rounded-lg border border-surface-border bg-surface-base px-2.5 py-1.5 text-xs text-text-secondary-strong"
                    >
                      Note kept:{" "}
                      <span className="font-medium text-text-primary">{note.trim()}</span>
                    </p>
                  )}
                  <div className="mt-2.5 grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      disabled={saving}
                      onClick={() => void submitAnswer("fix", { fixTag: pendingFixTag ?? undefined })}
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
                <>
                  {activeItemNoWords && (
                    <p className="col-span-full mb-1 text-xs font-medium text-accent-danger">
                      This card has no usable words and cannot be answered.
                    </p>
                  )}
                  {activeChoices.map((c, idx) => (
                    <ChoiceButton
                      key={c.value}
                      choice={c}
                      shortcut={CHOICE_KEY_HINTS[idx]}
                      compact={useTwoByTwo}
                      selected={confirmedRevisingAnswer === c.value}
                      fullWidth={useTwoByTwo && ((inInbox && c.value === "skip") || idx === oddAnswerFullWidthIdx)}
                      disabled={saving || isLockedCheckCard || activeItemNoWords || (c.value === "typed" && !note.trim())}
                      onClick={() => handleChoiceTrigger(c.value)}
                    />
                  ))}
                </>
              )}
            </div>
          </>
        )}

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
  const finishTotalItems = summary
    ? batchDetail && batchDetail.batch_id === finishedBatchId && batchDetail.total_items > 0
      ? Math.max(summary.done_count, batchDetail.total_items)
      : summary.total_items
    : 0;
  const nextWaitingBatch =
    batches.find(
      (b) =>
        !b.record_only && !b.unavailable_reason &&
        !secondary({ id: b.batch_id, optional: inboxOrder?.find(s => s.id === b.batch_id)?.optional ?? b.optional }) &&
        b.batch_id !== finishedBatchId &&
        b.total_items > b.completed_count,
    ) ?? null;
  const wording = inInbox && (batchDetail?.title ?? currentBatch?.title) === "Search wording";
  const purpose =
    (summary?.used_for || batchDetail?.used_for || currentBatch?.used_for || "").trim() ||
    purposeFor(batchDetail?.question_kind ?? currentBatch?.question_kind, currentBatch?.short_label) +
      " What this set is used for is not listed yet.";
  const usedForText = wording && !summary?.answered_count
    ? "This set tests how people ask for a market." +
      (summary?.answered_count === 0 ? " No wording was submitted." : "")
    : purpose;
  const consistency = comparing && summary ? choiceConsistency(summary) : null;
  const showPeerResults = summary && !inInbox && !comparing;
  const searchesNext = !nextWaitingBatch && secret ? searchRemaining ?? 0 : 0;

  const summaryPending = !summary && !error;
  const summaryUnverified = !summary && Boolean(error);
  const hasAcknowledgedAnswers = sessionSaved > 0 || sessionHistory.length > 0;

  return (
    <Shell balance={balance}>
      <div className="rounded-xl border border-surface-border bg-surface-card p-5 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
          {summaryUnverified ? "Totals unverified" : summaryPending ? "Checking totals" : "Finished"}
        </p>
        <h1 className="mt-1 text-xl font-semibold text-text-primary">
          {summaryUnverified
            ? comparing
              ? "Choices saved. Totals could not be verified."
              : inInbox
              ? "Set needs verification"
              : hasAcknowledgedAnswers
              ? "Answers saved. Totals could not be verified."
              : "Could not verify set totals."
            : summaryPending
            ? comparing
              ? "Choices saved. Checking totals…"
              : hasAcknowledgedAnswers
              ? "Answers saved. Checking totals…"
              : "Checking set totals…"
            : comparing
            ? `${summary!.done_count} choice${summary!.done_count === 1 ? "" : "s"} saved`
            : inInbox && summary!.answered_count !== undefined && summary!.skipped_count !== undefined
            ? `${summary!.answered_count} answered · ${summary!.skipped_count} skipped`
            : `${summary!.done_count} of ${finishTotalItems} cards finished, ${grader}.`}
        </h1>

        {consistency && <p className="mt-3 text-sm text-text-primary">{consistency}</p>}
        {showPeerResults && ((checkScore && checkScore.checks_total > 0) || dailyStreak > 0) ? (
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

        {inInbox && checkScore && checkScore.checks_total > 0 && (
          <p className="mt-3 font-semibold">Fact checks · {checkScore.checks_correct} of {checkScore.checks_total} right</p>
        )}
        {!comparing && lastCheckFeedback?.is_check && lastCheckFeedback.line && (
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

        {showPeerResults && (() => {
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

        {!comparing && (updates ?? (flaggedResolvedMessage && (
          <div
            data-testid="flagged-resolved-banner"
            className="mt-3 rounded-lg border border-accent-success/40 bg-accent-success/10 px-3 py-2 text-xs font-medium text-text-primary"
          >
            {flaggedResolvedMessage}
          </div>
        )))}

        {inInbox && summary?.answered_count === undefined && <p role="status" className="mt-2 text-sm text-text-secondary-strong">
          This session · {sessionTally}.
        </p>}
        {isAccountLabeler && inInbox && <div className="mt-4">{progress}</div>}
        {showPeerResults && (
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
          {summaryUnverified
            ? hasAcknowledgedAnswers
              ? "Your answers were acknowledged, but the set totals could not be verified yet."
              : "Set totals could not be verified yet. Reopen this set to check your progress."
            : summaryPending
            ? hasAcknowledgedAnswers
              ? "Your answers were acknowledged. Waiting for the set summary."
              : "Waiting for the set summary."
            : wording && summary?.answered_count === 0
            ? "Skips saved."
            : "Saved."}
        </p>

        <div className="mt-5 space-y-2.5">
          {canUseBack && sessionHistory.length > 0 && batchDetail && batchDetail.items.length > 0 && (
            <button
              type="button"
              data-testid="label-summary-back-button"
              onClick={handleStepBack}
              className="w-full min-h-[44px] rounded-xl border border-surface-border bg-surface-card px-4 py-2.5 text-sm font-semibold text-text-primary transition-colors [@media(hover:hover)]:hover:bg-surface-elevated"
            >
              {comparing ? "Back to last pair" : "Back to last card"}
            </button>
          )}
          {nextWaitingBatch && (
            <>
              <button
                type="button"
                data-testid="label-summary-next-waiting"
                disabled={loading}
                onClick={() => openNow(nextWaitingBatch)}
                className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse disabled:opacity-60"
              >
                {loading ? "Opening next set…" : `Next set: ${formatLabelCardEyebrowDate(nextWaitingBatch.title)}`}
              </button>
            </>
          )}
          {searchesNext > 0 && (
            <Link
              href="/grade/search"
              className="flex min-h-[50px] w-full items-center justify-center rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
            >
              Next set: Searches ({searchesNext} left)
            </Link>
          )}
          <button
            type="button"
            onClick={() => {
              summaryRequest.current += 1;
              batchDetailRequest.current += 1;
              setLoading(false);
              // A deliberate choice still opens its summary from Past sets.
              // Leaving that summary ends the choice, so the next action
              // follows the new order even when the old row still exists.
              explicitSelection.current = "";
              setPickedBatch("");
              setStage("intro");
              void loadBatches(grader);
            }}
            className={nextWaitingBatch || searchesNext > 0
              ? "w-full min-h-11 rounded-xl border border-surface-border px-4 py-3 text-sm font-semibold text-text-primary"
              : "w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"}
          >
            Back to Labeling
          </button>
          {!isAccountLabeler && (
            <button
              type="button"
              onClick={() => {
                summaryRequest.current += 1;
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

/** The main button, in reach at the bottom of the screen while the list above it scrolls. */
function InReach({ children }: { children: React.ReactNode }) {
  if (!children) return null;
  return (
    <div
      // The inline bottom adds the cookie banner's height to the class offsets (#12593).
      style={{ bottom: "calc(var(--label-bar-base) + var(--consent-banner-height, 0px))" }}
      className="sticky bottom-14 md:bottom-0 [--label-bar-base:calc(3.5rem+env(safe-area-inset-bottom))] md:[--label-bar-base:0px] z-10 -mx-4 mt-3 border-t border-surface-border bg-surface-card px-4 py-3"
    >
      {children}
    </div>
  );
}

function purposeFor(kind?: string, short?: string) {
  if (kind === "claim_truth") return "Your answers help us check which claims match the market.";
  if (kind === "compare_pair") return "Your choices help us see which card is easier to understand.";
  if (kind === "keep_fix_drop") return "Your answers help us decide which cards to show, fix or leave out.";
  return short?.trim() || "We use your answers to review which cards need work.";
}

function ChoiceButton({
  choice,
  shortcut,
  fullWidth,
  compact = false,
  selected = false,
  disabled,
  onClick,
}: {
  choice: LabelChoiceSpec;
  shortcut?: string;
  fullWidth?: boolean;
  compact?: boolean;
  selected?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={Boolean(selected)}
      disabled={disabled}
      onClick={onClick}
      className={`flex w-full min-w-0 justify-between rounded-xl border text-left shadow-sm transition-colors [@media(hover:hover)]:hover:bg-surface-elevated active:bg-surface-elevated disabled:opacity-50 ${
        selected
          ? "border-accent-brand bg-accent-brand/10"
          : "border-surface-border bg-surface-card"
      } ${
        compact
          ? "h-full min-h-[56px] items-start gap-2 px-3 py-2.5"
          : "min-h-[56px] items-center gap-3 px-4 py-3"
      } ${fullWidth ? "col-span-2" : ""}`}
    >
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <div
          className={`flex flex-wrap items-center gap-1.5 whitespace-normal font-semibold text-text-primary [overflow-wrap:anywhere] ${
            compact ? "text-sm leading-tight" : "text-base leading-snug"
          }`}
        >
          <span>{choice.label}</span>
          {selected && (
            <span className="inline-flex items-center rounded border border-accent-brand/40 bg-surface-card px-1.5 py-0.5 text-[11px] font-semibold text-accent-brand">
              Current
            </span>
          )}
        </div>
        <div
          className={`whitespace-normal text-xs text-text-secondary-strong [overflow-wrap:anywhere] ${
            compact ? "mt-0.5 leading-snug" : "mt-0.5 leading-snug"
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
  balance,
  showOwnerResultsLink = false,
  showSwitch = false,
}: {
  children: React.ReactNode;
  balance?: React.ReactNode;
  showOwnerResultsLink?: boolean;
  showSwitch?: boolean;
}) {
  return (
    <div className="min-h-screen bg-surface-deep px-4 pt-5 pb-24">
      <div className="mx-auto max-w-md">
        {balance}
        {showSwitch && <GradeSwitch here="inbox" />}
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
