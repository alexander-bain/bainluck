"use client";

/**
 * #15675 (Calls 363, 367, 368) — /grade/search: phone-first owner-only screen
 * for the 200-search grading set.
 *
 * Uses existing `AdminAuthProvider` with `minLevel="owner"` and
 * `allowSecretFallback={false}` so only the owner's signed-in account can open
 * or grade the set. Keeps Discover learning closed while mounted, locks score
 * totals until all 200 searches are answered, leaves held-back excluded by
 * default, and supports "Back one" via newest-row-wins grading.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import SearchEvalWorkspace, {
  type SearchEvalTab,
} from "@/components/admin/SearchEvalWorkspace";
import { adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import {
  buildGradePayload,
  filterPlayableSearchEvalCards,
  keyToSearchEvalAction,
  sanitizeSearchEvalItems,
  type SearchEvalAnswer,
  type SearchEvalBatchResponse,
  type SearchEvalItem,
  type SearchEvalScoresResponse,
} from "@/lib/searchEval";

export default function GradeSearchPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  return (
    <AdminAuthProvider minLevel="owner" allowSecretFallback={false}>
      <SearchEvalSession />
    </AdminAuthProvider>
  );
}

function SearchEvalSession() {
  const { secret } = useAdminAuth();

  const [tab, setTab] = useState<SearchEvalTab>("grade");
  const [loading, setLoading] = useState(true);
  const [ownerForbidden, setOwnerForbidden] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [total, setTotal] = useState(0);
  const [gradedCount, setGradedCount] = useState(0);
  const [passDay, setPassDay] = useState<string | null>(null);
  const [items, setItems] = useState<SearchEvalItem[]>([]);
  const [refusedQueryCount, setRefusedQueryCount] = useState(0);
  const [skippedWithheldKeys, setSkippedWithheldKeys] = useState<string[]>([]);
  const [idx, setIdx] = useState(0);
  const answeredKeysRef = useRef<Set<string>>(new Set());

  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const submittingRef = useRef(false);

  const [scores, setScores] = useState<SearchEvalScoresResponse | null>(null);
  const [scoresLoading, setScoresLoading] = useState(false);
  const [scoresError, setScoresError] = useState<string | null>(null);
  const [includeHeldBack, setIncludeHeldBack] = useState(false);

  const loadBatch = useCallback(async () => {
    if (!secret) return;
    setLoading(true);
    setLoadError(null);
    setRefusedQueryCount(0);
    setSkippedWithheldKeys([]);
    setOwnerForbidden(false);
    try {
      const res = await adminFetchJSON<SearchEvalBatchResponse>(
        "/api/admin/ranking/search-eval",
        secret
      );
      const sanitized = sanitizeSearchEvalItems(res.items);
      const graded = res.graded || 0;
      setTotal(res.total || 0);
      setGradedCount(graded);
      setPassDay(res.pass_day_pt ?? res.pass_day ?? res.as_of_day ?? res.captured_at ?? null);
      setItems(sanitized.items);
      setRefusedQueryCount(sanitized.refusedQueryCount);
      setIdx(0);
      answeredKeysRef.current = new Set();
    } catch (err) {
      if (isAdminAuthError(err)) {
        setOwnerForbidden(true);
      } else {
        setLoadError(err instanceof Error ? err.message : "Failed to load search eval set");
      }
    } finally {
      setLoading(false);
    }
  }, [secret]);

  const withheldCount = refusedQueryCount + skippedWithheldKeys.length;
  const effectiveTotal = Math.max(gradedCount, total - withheldCount);
  const refusedQueryNotice =
    refusedQueryCount > 0
      ? `${refusedQueryCount} ${
          refusedQueryCount === 1 ? "search was" : "searches were"
        } withheld because the query had no usable words.`
      : null;
  const allComplete = effectiveTotal > 0 && gradedCount >= effectiveTotal;

  const loadScores = useCallback(
    async (heldBack: boolean) => {
      if (!secret || !allComplete) return;
      setScoresLoading(true);
      setScoresError(null);
      try {
        const res = await adminFetchJSON<SearchEvalScoresResponse>(
          `/api/admin/ranking/search-eval/scores?include_held_back=${heldBack ? "true" : "false"}`,
          secret
        );
        setScores(res);
      } catch (err) {
        if (isAdminAuthError(err)) {
          setOwnerForbidden(true);
        } else {
          setScoresError(err instanceof Error ? err.message : "Failed to load scores");
        }
      } finally {
        setScoresLoading(false);
      }
    },
    [secret, allComplete]
  );

  useEffect(() => {
    void loadBatch();
  }, [loadBatch]);

  useEffect(() => {
    if (tab === "totals" && !ownerForbidden && allComplete) {
      void loadScores(includeHeldBack);
    }
  }, [tab, includeHeldBack, ownerForbidden, allComplete, loadScores]);

  const currentItem = idx < items.length ? items[idx] : null;
  const canGoBack = idx > 0;

  const handleBackOne = useCallback(() => {
    if (submittingRef.current || idx <= 0) return;
    setSubmitError(null);
    const prevItem = items[idx - 1];
    if (prevItem) {
      setSkippedWithheldKeys((prev) => prev.filter((k) => k !== prevItem.item_key));
    }
    setIdx((i) => Math.max(0, i - 1));
  }, [idx, items]);

  const handleSkipRefusedItem = useCallback(() => {
    if (submittingRef.current || !currentItem) return;
    setSubmitError(null);
    setSkippedWithheldKeys((prev) =>
      prev.includes(currentItem.item_key) ? prev : [...prev, currentItem.item_key]
    );
    setIdx((i) => i + 1);
  }, [currentItem]);

  const submitAnswer = useCallback(
    async (answer: SearchEvalAnswer, chosenCardId?: string | null, note?: string | null) => {
      if (!secret || !currentItem || submittingRef.current) return;
      submittingRef.current = true;
      setSubmitting(true);
      setSubmitError(null);
      try {
        const itemKey = currentItem.item_key;
        const payload = buildGradePayload(itemKey, answer, chosenCardId, note);
        await adminFetchJSON("/api/admin/ranking/search-eval/grade", secret, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (!answeredKeysRef.current.has(itemKey)) {
          answeredKeysRef.current.add(itemKey);
          setGradedCount((g) => g + 1);
        }
        setIdx((i) => i + 1);
      } catch (err) {
        if (isAdminAuthError(err)) {
          setOwnerForbidden(true);
        } else {
          setSubmitError(err instanceof Error ? err.message : "Failed to save answer");
        }
      } finally {
        submittingRef.current = false;
        setSubmitting(false);
      }
    },
    [secret, currentItem]
  );

  useEffect(() => {
    if (tab !== "grade" || ownerForbidden || !currentItem) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (document.querySelector('[data-testid="search-eval-something-fit-panel"]')) {
        return;
      }
      const playableCards = filterPlayableSearchEvalCards(currentItem.cards);
      if (
        playableCards.length === 0 &&
        (currentItem.cards.length > 0 || (currentItem.refusedCardCount ?? 0) > 0)
      ) {
        return;
      }
      const action = keyToSearchEvalAction(e.key, playableCards.length);
      if (!action) return;
      e.preventDefault();
      if (action.answer === "pick") {
        const chosen = playableCards[action.cardIndex];
        if (chosen) void submitAnswer("pick", chosen.card_id);
      } else {
        void submitAnswer(action.answer);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tab, ownerForbidden, currentItem, submitAnswer]);

  return (
    <SearchEvalWorkspace
      tab={tab}
      onTabChange={setTab}
      loading={loading}
      ownerForbidden={ownerForbidden}
      loadError={loadError}
      refusedQueryNotice={refusedQueryNotice}
      withheldCount={withheldCount}
      onRetryLoad={() => void loadBatch()}
      total={effectiveTotal}
      gradedCount={gradedCount}
      passDay={passDay}
      currentItem={currentItem}
      canGoBack={canGoBack}
      onBackOne={handleBackOne}
      onSkipRefusedItem={handleSkipRefusedItem}
      submitting={submitting}
      submitError={submitError}
      onSubmitAnswer={(answer, chosen, note) => void submitAnswer(answer, chosen, note)}
      scores={scores}
      scoresLoading={scoresLoading}
      scoresError={scoresError}
      includeHeldBack={includeHeldBack}
      onToggleHeldBack={setIncludeHeldBack}
      onRefreshScores={() => void loadScores(includeHeldBack)}
    />
  );
}
