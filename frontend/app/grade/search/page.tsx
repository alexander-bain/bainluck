"use client";

/**
 * #15675 (Call 363) — /grade/search: phone-first owner-only screen for the
 * 200-search grading set.
 *
 * Uses existing `AdminAuthProvider` with `minLevel="owner"` and
 * `allowSecretFallback={false}` so only the owner's signed-in account can open
 * or grade the set. Keeps Discover learning closed while mounted.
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
  keyToSearchEvalAction,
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
  const [items, setItems] = useState<SearchEvalItem[]>([]);
  const [idx, setIdx] = useState(0);

  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const submittingRef = useRef(false);

  const [scores, setScores] = useState<SearchEvalScoresResponse | null>(null);
  const [scoresLoading, setScoresLoading] = useState(false);
  const [scoresError, setScoresError] = useState<string | null>(null);
  const [includeHeldBack, setIncludeHeldBack] = useState(true);

  const loadBatch = useCallback(async () => {
    if (!secret) return;
    setLoading(true);
    setLoadError(null);
    setOwnerForbidden(false);
    try {
      const res = await adminFetchJSON<SearchEvalBatchResponse>(
        "/api/admin/ranking/search-eval",
        secret
      );
      setTotal(res.total || 0);
      setGradedCount(res.graded || 0);
      setItems(Array.isArray(res.items) ? res.items : []);
      setIdx(0);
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

  const loadScores = useCallback(
    async (heldBack: boolean) => {
      if (!secret) return;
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
    [secret]
  );

  useEffect(() => {
    void loadBatch();
  }, [loadBatch]);

  useEffect(() => {
    if (tab === "totals" && !ownerForbidden) {
      void loadScores(includeHeldBack);
    }
  }, [tab, includeHeldBack, ownerForbidden, loadScores]);

  const currentItem = idx < items.length ? items[idx] : null;

  const submitAnswer = useCallback(
    async (answer: SearchEvalAnswer, chosenCardId?: string | null) => {
      if (!secret || !currentItem || submittingRef.current) return;
      submittingRef.current = true;
      setSubmitting(true);
      setSubmitError(null);
      try {
        const payload = buildGradePayload(currentItem.item_key, answer, chosenCardId);
        await adminFetchJSON("/api/admin/ranking/search-eval/grade", secret, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        setGradedCount((g) => g + 1);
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
      const action = keyToSearchEvalAction(e.key, currentItem.cards.length);
      if (!action) return;
      e.preventDefault();
      if (action.answer === "pick") {
        const chosen = currentItem.cards[action.cardIndex];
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
      onRetryLoad={() => void loadBatch()}
      total={total}
      gradedCount={gradedCount}
      currentItem={currentItem}
      submitting={submitting}
      submitError={submitError}
      onSubmitAnswer={(answer, chosen) => void submitAnswer(answer, chosen)}
      scores={scores}
      scoresLoading={scoresLoading}
      scoresError={scoresError}
      includeHeldBack={includeHeldBack}
      onToggleHeldBack={setIncludeHeldBack}
      onRefreshScores={() => void loadScores(includeHeldBack)}
    />
  );
}
