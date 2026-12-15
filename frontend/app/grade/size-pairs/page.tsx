"use client";

/**
 * #11937 — /grade/size-pairs: 100 frozen blind size comparisons
 * ("Which of these two is bigger?") across games, teams, and markets.
 */

import { useEffect, useMemo, useState } from "react";
import GradeUsedForNotice from "@/components/ranking/GradeUsedForNotice";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { handleGradeDeckReadError, normalizeGraderName, saveWithOneRetry } from "@/lib/ranking/gradeSession";
import {
  filterUsableDeckItems,
  formatHeldBackNoWordsNotice,
  isPlaceholderCardText,
  sizePairLacksWords,
} from "@/lib/ranking/noWordsRule";
import {
  SIZE_PAIR_CHOICES,
  SIZE_PAIR_CHOICE_LABELS,
  nextUngradedPairIndex,
  sizePairKindLabel,
  sizePairsInit,
  sizePairsPath,
  sizePairsPicksPath,
  sizePairsSlateFromSearch,
  type SizePairChoice,
  type SizePairSide,
  type SizePairsDeck,
  type SizePairsResultsResponse,
} from "@/lib/ranking/sizePairSession";

const GRADER_KEY = "bainluck_grader_name";

export default function SizePairsPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });
  return (
    <AdminAuthProvider>
      <SizePairsSession />
    </AdminAuthProvider>
  );
}

function SideCard({ label, side }: { label: "Left" | "Right"; side: SizePairSide }) {
  return (
    <div className="flex flex-col justify-between rounded-xl border border-surface-border bg-surface-card p-3.5 shadow-sm md:p-5">
      <div>
        <span className="inline-block rounded-full border border-surface-border bg-surface-elevated px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-text-muted">
          {label}
        </span>
        <h2 className="mt-2.5 text-sm font-semibold leading-snug text-text-primary md:text-base">
          {side.title}
        </h2>
      </div>
      {side.subtitle ? (
        <p className="mt-2 text-xs text-text-secondary md:text-sm">{side.subtitle}</p>
      ) : null}
    </div>
  );
}

function SizePairsSession() {
  const { secret, clearSecret } = useAdminAuth();
  const [slateParam, setSlateParam] = useState<string | null | undefined>(undefined);
  const [deck, setDeck] = useState<SizePairsDeck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [graderInput, setGraderInput] = useState("");
  const [activeGrader, setActiveGrader] = useState("");
  const [editingGrader, setEditingGrader] = useState(false);
  const [completedIds, setCompletedIds] = useState<Set<string>>(() => new Set());
  const [lastPickedId, setLastPickedId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [results, setResults] = useState<SizePairsResultsResponse | null>(null);
  const [resultsLoading, setResultsLoading] = useState(false);
  const [resultsError, setResultsError] = useState<string | null>(null);

  useEffect(() => {
    setSlateParam(sizePairsSlateFromSearch(window.location.search));
    try {
      const savedName = normalizeGraderName(localStorage.getItem(GRADER_KEY) || "");
      if (savedName) {
        setGraderInput(savedName);
        setActiveGrader(savedName);
      } else {
        setEditingGrader(true);
      }
    } catch {
      setEditingGrader(true);
    }
  }, []);

  useEffect(() => {
    if (slateParam === undefined) return;
    let cancelled = false;
    adminFetchJSON<SizePairsDeck>(sizePairsPath(slateParam), secret, sizePairsInit(activeGrader))
      .then((d) => {
        if (cancelled) return;
        setDeck(d);
        setCompletedIds(new Set(d.graded_ids ?? []));
        setLastPickedId(d.last_graded_id ?? null);
        setResults(null);
        setError(null);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        handleGradeDeckReadError(e, "Could not load the size-comparison deck", {
          clearSecret,
          setError,
        });
      });
    return () => {
      cancelled = true;
    };
  }, [slateParam, secret, activeGrader, clearSecret]);

  const { usable: usablePairs, heldBackCount } = useMemo(
    () => filterUsableDeckItems(deck?.pairs ?? [], sizePairLacksWords),
    [deck],
  );

  const currentIdx = useMemo(() => {
    if (!deck) return 0;
    return nextUngradedPairIndex(usablePairs, completedIds);
  }, [deck, usablePairs, completedIds]);

  const currentPair = deck && currentIdx < usablePairs.length ? usablePairs[currentIdx] : null;
  const completedCount = usablePairs.filter((p) => completedIds.has(p.id)).length;
  const allDone = Boolean(deck && usablePairs.length > 0 && completedCount >= usablePairs.length);

  useEffect(() => {
    const cleanGrader = normalizeGraderName(activeGrader);
    if (!deck || !allDone || !cleanGrader) return;
    let cancelled = false;
    setResultsLoading(true);
    setResultsError(null);
    adminFetchJSON<SizePairsResultsResponse>(sizePairsPicksPath(deck.slate_id, cleanGrader), secret)
      .then((res) => {
        if (cancelled) return;
        setResults(res);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setResultsError(e instanceof Error ? e.message : "Could not load your final score.");
      })
      .finally(() => {
        if (!cancelled) setResultsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [deck, allDone, activeGrader, secret]);

  const confirmGraderName = () => {
    const clean = normalizeGraderName(graderInput);
    if (!clean) return;
    try {
      localStorage.setItem(GRADER_KEY, clean);
    } catch {
      // ignore storage failure
    }
    setGraderInput(clean);
    setActiveGrader(clean);
    setEditingGrader(false);
    setError(null);
  };

  const pick = async (choice: SizePairChoice) => {
    const cleanGrader = normalizeGraderName(activeGrader || graderInput);
    if (!deck || !currentPair || !cleanGrader || saving) return;
    if (
      isPlaceholderCardText(currentPair.left?.title) ||
      isPlaceholderCardText(currentPair.right?.title)
    ) {
      return;
    }
    setSaving(true);
    setError(null);
    setStatusMessage(null);
    try {
      try {
        localStorage.setItem(GRADER_KEY, cleanGrader);
      } catch {
        // ignore storage failure
      }
      if (!activeGrader) setActiveGrader(cleanGrader);

      const body = JSON.stringify({
        slate_id: deck.slate_id,
        pair_id: currentPair.id,
        grader: cleanGrader,
        choice,
      });
      const res = await saveWithOneRetry(
        () =>
          adminFetch("/api/admin/ranking/size-pairs-picks", secret, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body,
          }),
        (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
      );
      if (res.status === 409) {
        setCompletedIds((prev) => new Set(prev).add(currentPair.id));
        setLastPickedId(currentPair.id);
        setStatusMessage("Already recorded earlier — moved to the next pair.");
        return;
      }
      if (!res.ok) {
        setError(`Not saved (${res.status}): ${(await res.text()).slice(0, 200)}`);
        return;
      }
      setCompletedIds((prev) => new Set(prev).add(currentPair.id));
      setLastPickedId(currentPair.id);
    } catch {
      setError("Not saved: the network dropped. Try again.");
    } finally {
      setSaving(false);
    }
  };

  const undoLast = async () => {
    const cleanGrader = normalizeGraderName(activeGrader || graderInput);
    if (!deck || !lastPickedId || !cleanGrader || saving) return;
    const targetId = lastPickedId;
    setSaving(true);
    setError(null);
    setStatusMessage(null);
    try {
      const res = await adminFetch("/api/admin/ranking/size-pairs-picks/undo", secret, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          slate_id: deck.slate_id,
          pair_id: targetId,
          grader: cleanGrader,
        }),
      });
      if (!res.ok) {
        setError(`Could not undo (${res.status}): ${(await res.text()).slice(0, 200)}`);
        return;
      }
      const undonePair = deck.pairs.find((p) => p.id === targetId);
      setCompletedIds((prev) => {
        const next = new Set(prev);
        next.delete(targetId);
        return next;
      });
      setLastPickedId(null);
      setResults(null);
      setStatusMessage(
        undonePair ? `Undid Pair ${undonePair.index} — choose again.` : "Undid last pick — choose again.",
      );
    } catch {
      setError("Could not undo: the network dropped. Try again.");
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.repeat) return;
      if (
        saving ||
        !currentPair ||
        editingGrader ||
        !normalizeGraderName(activeGrader) ||
        isPlaceholderCardText(currentPair.left?.title) ||
        isPlaceholderCardText(currentPair.right?.title)
      ) {
        return;
      }
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
      if (e.key === "1" || e.key === "ArrowLeft") {
        e.preventDefault();
        void pick("left");
      } else if (e.key === "2" || e.key === "ArrowRight") {
        e.preventDefault();
        void pick("right");
      } else if (e.key === "3" || e.key.toLowerCase() === "s") {
        e.preventDefault();
        void pick("same");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  if (error && !deck) {
    return (
      <Shell>
        <p className="text-sm text-text-secondary">{error}</p>
      </Shell>
    );
  }
  if (!deck) {
    return (
      <Shell>
        <p className="text-sm text-text-muted animate-pulse">Loading 100 size comparisons…</p>
      </Shell>
    );
  }

  const totalPairs = usablePairs.length;
  const heldBackNotice = formatHeldBackNoWordsNotice(heldBackCount, "pair");
  const pct = totalPairs > 0 ? Math.round((completedCount / totalPairs) * 100) : 0;
  const pairLacksWords = Boolean(
    currentPair &&
      (isPlaceholderCardText(currentPair.left?.title) ||
        isPlaceholderCardText(currentPair.right?.title)),
  );
  const readyToPick =
    Boolean(normalizeGraderName(activeGrader)) && !editingGrader && !saving && !pairLacksWords;

  return (
    <Shell>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-semibold uppercase tracking-wide text-accent-brand">
          How big is this? · {completedCount} of {totalPairs} done
        </p>
        {activeGrader && !editingGrader ? (
          <button
            type="button"
            className="text-xs text-text-muted underline-offset-2 hover:text-text-primary hover:underline"
            onClick={() => setEditingGrader(true)}
          >
            Grading as {activeGrader} · Change
          </button>
        ) : null}
      </div>

      <h1 className="mt-1 text-lg font-semibold text-text-primary">
        Which of these two is bigger?
      </h1>
      <p className="mt-1 text-sm text-text-secondary">
        Blind size check across {totalPairs} pairs (games, teams, and markets). Go with your gut — press 1 (Left), 2 (Right), or 3 (Same).
      </p>
      {heldBackNotice ? (
        <p data-testid="size-pairs-held-back-notice" className="mt-2 text-xs font-medium text-text-secondary">
          {heldBackNotice}
        </p>
      ) : null}

      <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
        <div
          className="h-full rounded-full bg-accent-brand transition-all duration-200"
          style={{ width: `${pct}%` }}
        />
      </div>

      {editingGrader || !normalizeGraderName(activeGrader) ? (
        <form
          className="mt-4 flex flex-wrap items-center gap-2 rounded-xl border border-surface-border bg-surface-card p-3"
          onSubmit={(e) => {
            e.preventDefault();
            confirmGraderName();
          }}
        >
          <input
            aria-label="Your name"
            className="min-w-[180px] flex-1 rounded-lg border border-surface-border bg-surface-deep px-3 py-2 text-sm text-text-primary"
            placeholder="Your name (e.g. Alex)"
            value={graderInput}
            maxLength={40}
            onChange={(e) => setGraderInput(e.target.value)}
          />
          <button
            type="submit"
            disabled={!normalizeGraderName(graderInput)}
            className="rounded-lg bg-accent-brand px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
          >
            Start grading
          </button>
        </form>
      ) : null}

      {currentPair ? (
        <div className="mt-5">
          <div className="flex items-center justify-between text-xs text-text-muted">
            <span className="font-semibold text-text-primary">
              Pair {currentIdx + 1} of {totalPairs}
            </span>
            <span className="rounded-full border border-surface-border bg-surface-card px-2.5 py-0.5 font-medium text-text-secondary">
              {sizePairKindLabel(currentPair.kind)}
            </span>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2.5 md:gap-4">
            <SideCard label="Left" side={currentPair.left} />
            <SideCard label="Right" side={currentPair.right} />
          </div>

          <div className="sticky bottom-[64px] z-40 mt-4 bg-surface-deep py-2 md:bottom-0">
            {pairLacksWords && (
              <p className="mb-2 text-xs font-medium text-accent-danger">
                One side has no usable words and this pair cannot be graded.
              </p>
            )}
            <div className="grid grid-cols-3 gap-2 md:gap-3">
              {SIZE_PAIR_CHOICES.map((c, idx) => (
                <button
                  key={c}
                  type="button"
                  disabled={!readyToPick}
                  className="rounded-lg border border-surface-border bg-surface-elevated px-2 py-3 text-xs font-semibold text-text-primary transition hover:border-accent-brand disabled:opacity-50 md:px-4 md:text-sm"
                  onClick={() => void pick(c)}
                >
                  <span className="mr-1 text-text-muted">{idx + 1}. </span>
                  {SIZE_PAIR_CHOICE_LABELS[c]}
                </button>
              ))}
            </div>
            {lastPickedId ? (
              <div className="mt-2 flex justify-end">
                <button
                  type="button"
                  disabled={saving}
                  className="rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-text-secondary transition hover:border-accent-brand hover:text-text-primary disabled:opacity-50"
                  onClick={() => void undoLast()}
                >
                  Undo last pick
                </button>
              </div>
            ) : null}
          </div>
        </div>
      ) : totalPairs === 0 ? (
        <div className="mt-6 rounded-xl border border-surface-border bg-surface-card p-5 text-sm text-text-secondary">
          No pairs with usable words remain in this deck.
        </div>
      ) : (
        <div className="mt-6 space-y-4">
          <div className="rounded-xl border border-surface-border bg-surface-card p-5">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p className="text-base font-semibold text-text-primary">
                  All {totalPairs} pairs graded{activeGrader ? ` · ${activeGrader}` : ""}
                </p>
                {results ? (
                  <p className="mt-1 text-sm text-text-secondary">
                    <span
                      className={
                        results.summary.passes
                          ? "font-semibold text-accent-brand"
                          : "font-semibold text-accent-danger"
                      }
                    >
                      {results.summary.passes ? "PASS" : "BELOW BAR"}
                    </span>{" "}
                    · Agreed on {results.summary.agree_count} of {results.summary.graded_count} ({results.summary.agreement_pct}% · pass line {results.pass_threshold})
                  </p>
                ) : resultsLoading ? (
                  <p className="mt-1 text-sm text-text-muted animate-pulse">Calculating results…</p>
                ) : resultsError ? (
                  <p className="mt-1 text-sm text-text-secondary">{resultsError}</p>
                ) : null}
              </div>
              {lastPickedId ? (
                <button
                  type="button"
                  disabled={saving}
                  className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-secondary transition hover:border-accent-brand hover:text-text-primary disabled:opacity-50"
                  onClick={() => void undoLast()}
                >
                  Undo last pick
                </button>
              ) : null}
            </div>

            {results ? (
              <div className="mt-4 grid grid-cols-3 gap-2 text-center">
                <div className="rounded-lg border border-surface-border bg-surface-elevated p-2.5">
                  <div className="text-lg font-semibold text-accent-brand">
                    {results.summary.agree_count}
                  </div>
                  <div className="text-xs text-text-secondary">Agreed</div>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-elevated p-2.5">
                  <div className="text-lg font-semibold text-accent-danger">
                    {results.summary.disagree_count}
                  </div>
                  <div className="text-xs text-text-secondary">Differed</div>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-elevated p-2.5">
                  <div className="text-lg font-semibold text-text-primary">
                    {results.summary.same_count}
                  </div>
                  <div className="text-xs text-text-secondary">About the same</div>
                </div>
              </div>
            ) : null}

            <GradeUsedForNotice surface="size_pairs" className="mt-4" />
          </div>

          {results ? (
            <div className="rounded-xl border border-surface-border bg-surface-card p-5">
              <h2 className="text-sm font-semibold text-text-primary">
                Where you and the score differed ({results.disagreements.length})
              </h2>
              {results.disagreements.length === 0 ? (
                <p className="mt-2 text-sm text-text-secondary">Zero disagreements.</p>
              ) : (
                <ul className="mt-3 divide-y divide-surface-border">
                  {results.disagreements.map((d) => (
                    <li key={d.pair_id} className="py-3 first:pt-0 last:pb-0">
                      <div className="flex flex-wrap items-center justify-between gap-1 text-xs text-text-muted">
                        <span className="font-semibold text-text-primary">
                          Pair {d.index} · {sizePairKindLabel(d.kind)}
                        </span>
                        <span>Gap {d.score_gap.toFixed(1)} points</span>
                      </div>
                      <p className="mt-1 text-sm text-text-primary">
                        {d.a_title} ({d.a_score.toFixed(1)}) vs {d.b_title} ({d.b_score.toFixed(1)})
                      </p>
                      <p className="mt-1 text-xs text-text-secondary">
                        You picked: <span className="font-semibold text-text-primary">{d.picked_title}</span> · Score picked:{" "}
                        <span className="font-semibold text-text-primary">{d.expected_title}</span>
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : null}
        </div>
      )}

      {statusMessage ? (
        <p className="mt-2 text-xs text-text-secondary" role="status">
          {statusMessage}
        </p>
      ) : null}
      {error ? (
        <p className="mt-2 text-xs text-text-secondary" role="alert">
          {error}
        </p>
      ) : null}
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-surface-deep px-3 py-5">
      <div className="mx-auto max-w-[820px]">{children}</div>
    </div>
  );
}
