"use client";

import { useEffect, useRef, useState } from "react";
import GradeUsedForNotice from "@/components/ranking/GradeUsedForNotice";

import {
  EMPTY_SEARCH_RIGHT_NOTHING_LABEL,
  EMPTY_SEARCH_SOMETHING_FIT_ANSWER,
  EMPTY_SEARCH_SOMETHING_FIT_LABEL,
  EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT,
  NOTHING_FITS_LABEL,
  NO_CARDS_FOUND_COPY,
  REFUSED_CARDS_COPY,
  UNCLEAR_LABEL,
  cardKindLabel,
  extractOutcomeCounts,
  filterPlayableSearchEvalCards,
  formatCardMetaLine,
  formatHeadlineShare,
  formatPartialWithheldCardsCopy,
  formatPassDay,
  groupLabel,
  orderedGroupEntries,
  visibleCardOutcomes,
  type SearchEvalAnswer,
  type SearchEvalItem,
  type SearchEvalScoresResponse,
} from "@/lib/searchEval";

export type SearchEvalTab = "grade" | "totals";

export interface SearchEvalWorkspaceProps {
  tab: SearchEvalTab;
  onTabChange: (tab: SearchEvalTab) => void;
  loading: boolean;
  ownerForbidden: boolean;
  loadError: string | null;
  refusedQueryNotice?: string | null;
  withheldCount?: number;
  onRetryLoad: () => void;
  total: number;
  gradedCount: number;
  passDay?: string | null;
  currentItem: SearchEvalItem | null;
  canGoBack: boolean;
  onBackOne: () => void;
  onSkipRefusedItem?: () => void;
  submitting: boolean;
  submitError: string | null;
  onSubmitAnswer: (
    answer: SearchEvalAnswer,
    chosenCardId?: string | null,
    note?: string | null,
  ) => void;
  scores: SearchEvalScoresResponse | null;
  scoresLoading: boolean;
  scoresError: string | null;
  includeHeldBack: boolean;
  onToggleHeldBack: (next: boolean) => void;
  onRefreshScores: () => void;
}

export default function SearchEvalWorkspace({
  tab,
  onTabChange,
  loading,
  ownerForbidden,
  loadError,
  refusedQueryNotice = null,
  withheldCount = 0,
  onRetryLoad,
  total,
  gradedCount,
  passDay,
  currentItem,
  canGoBack,
  onBackOne,
  onSkipRefusedItem,
  submitting,
  submitError,
  onSubmitAnswer,
  scores,
  scoresLoading,
  scoresError,
  includeHeldBack,
  onToggleHeldBack,
  onRefreshScores,
}: SearchEvalWorkspaceProps) {
  const safeTotal = Math.max(total, 0);
  const safeGraded = Math.min(Math.max(gradedCount, 0), safeTotal || gradedCount);
  const rawPct = safeTotal > 0 ? Math.round((safeGraded / safeTotal) * 100) : 0;
  const pctDone =
    safeTotal <= 0 ? 0 : safeGraded >= safeTotal ? 100 : Math.min(99, rawPct);
  const allComplete = safeTotal > 0 && safeGraded >= safeTotal;
  const passDayLabel = formatPassDay(passDay);

  const playableCards = currentItem ? filterPlayableSearchEvalCards(currentItem.cards) : [];
  const withheldCardCount = currentItem
    ? currentItem.refusedCardCount ?? Math.max(0, currentItem.cards.length - playableCards.length)
    : 0;
  const partialWithheldCopy =
    playableCards.length > 0 ? formatPartialWithheldCardsCopy(withheldCardCount) : null;
  const cardsWereRefused = Boolean(
    currentItem &&
      playableCards.length === 0 &&
      (currentItem.cards.length > 0 || withheldCardCount > 0)
  );
  const isEmptySearch = Boolean(currentItem && playableCards.length === 0 && !cardsWereRefused);
  const [pendingSomethingFit, setPendingSomethingFit] = useState(false);
  const [missingNote, setMissingNote] = useState("");
  const missingNoteInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setPendingSomethingFit(false);
    setMissingNote("");
  }, [currentItem?.item_key]);

  useEffect(() => {
    if (!pendingSomethingFit) return;
    missingNoteInputRef.current?.focus();
  }, [pendingSomethingFit]);

  useEffect(() => {
    if (tab !== "grade" || ownerForbidden || !isEmptySearch || pendingSomethingFit || submitting) {
      return;
    }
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
      if (e.key === "s" || e.key === "S") {
        e.preventDefault();
        setPendingSomethingFit(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tab, ownerForbidden, isEmptySearch, pendingSomethingFit, submitting]);

  return (
    <div className="min-h-screen bg-surface-deep px-4 pt-5 pb-36">
      <div className="mx-auto max-w-md space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold text-text-primary">Search Eval</h1>
            <p className="text-xs text-text-muted mt-0.5">
              Tap the card that should be first for the search as typed, or choose a bottom answer.
            </p>
          </div>

          <div className="flex shrink-0 items-center gap-1 rounded-lg border border-surface-border bg-surface-card p-1">
            <button
              type="button"
              onClick={() => onTabChange("grade")}
              className={`min-h-[44px] px-3 rounded-md text-xs font-medium transition-colors ${
                tab === "grade"
                  ? "bg-accent-brand text-text-inverse"
                  : "text-text-secondary hover:bg-surface-elevated"
              }`}
            >
              Grade
            </button>
            <button
              type="button"
              onClick={() => onTabChange("totals")}
              className={`min-h-[44px] px-3 rounded-md text-xs font-medium transition-colors ${
                tab === "totals"
                  ? "bg-accent-brand text-text-inverse"
                  : "text-text-secondary hover:bg-surface-elevated"
              }`}
            >
              Totals
            </button>
          </div>
        </div>

        {ownerForbidden ? (
          <div
            className="bg-surface-card border border-surface-border rounded-xl p-5 space-y-2"
            data-testid="search-eval-owner-only"
          >
            <h2 className="text-sm font-semibold text-text-primary">Owner access required</h2>
            <p className="text-sm text-text-secondary">
              This 200-search grading set is restricted to the owner&apos;s signed-in account.
            </p>
          </div>
        ) : tab === "totals" ? (
          <TotalsPanel
            allComplete={allComplete}
            gradedCount={safeGraded}
            total={safeTotal}
            withheldCount={withheldCount}
            scores={scores}
            loading={scoresLoading}
            error={scoresError}
            includeHeldBack={includeHeldBack}
            onToggleHeldBack={onToggleHeldBack}
            onRefresh={onRefreshScores}
          />
        ) : (
          <div className="space-y-4">
            {safeTotal > 0 && (
              <div className="bg-surface-card border border-surface-border rounded-xl p-3 space-y-2">
                <div className="flex items-center justify-between gap-2 text-xs text-text-secondary">
                  <span data-testid="search-eval-progress">
                    {safeGraded} of {safeTotal} answered
                  </span>
                  <div className="flex items-center gap-2">
                    {canGoBack && (
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={onBackOne}
                        data-testid="search-eval-back-one"
                        className="min-h-[36px] px-2.5 rounded-md border border-surface-border bg-surface-elevated text-xs font-medium text-text-primary hover:bg-surface-hover disabled:opacity-50"
                      >
                        Back one
                      </button>
                    )}
                    <span className="font-medium text-text-primary">{pctDone}%</span>
                  </div>
                </div>
                <div className="w-full h-1.5 rounded-full bg-surface-elevated overflow-hidden">
                  <div
                    className="h-full bg-accent-brand transition-all"
                    style={{ width: `${pctDone}%` }}
                  />
                </div>
              </div>
            )}

            {refusedQueryNotice && (
              <div
                role="status"
                data-testid="search-eval-refused-queries"
                className="bg-surface-card border border-accent-warning/50 rounded-xl px-4 py-3 text-xs text-text-secondary"
              >
                {refusedQueryNotice}
              </div>
            )}

            {loading ? (
              <div className="bg-surface-card border border-surface-border rounded-xl p-6 text-sm text-text-muted">
                Loading searches...
              </div>
            ) : loadError ? (
              <div className="bg-surface-card border border-accent-danger/30 rounded-xl p-5 space-y-3">
                <p className="text-sm text-accent-danger">{loadError}</p>
                <button
                  type="button"
                  onClick={onRetryLoad}
                  className="min-h-[44px] px-4 rounded-lg border border-surface-border bg-surface-elevated text-sm font-medium text-text-primary"
                >
                  Retry
                </button>
              </div>
            ) : total === 0 && withheldCount === 0 ? (
              <div className="bg-surface-card border border-surface-border rounded-xl p-6 space-y-1.5">
                <h2 className="text-sm font-semibold text-text-primary">No search batch loaded yet</h2>
                <p className="text-sm text-text-secondary">
                  The 200-search batch has not been loaded yet.
                </p>
              </div>
            ) : !currentItem && withheldCount > 0 ? (
              <div
                className="bg-surface-card border border-accent-warning/50 rounded-xl p-6 space-y-3"
                data-testid="search-eval-withheld-complete"
              >
                <h2 className="text-base font-semibold text-text-primary">
                  Graded searches complete ({withheldCount} withheld)
                </h2>
                <p className="text-sm text-text-secondary">
                  {safeGraded > 0 ? (
                    <>
                      {withheldCount} {withheldCount === 1 ? "search" : "searches"} could not be
                      graded because the query or returned cards had no usable words. Totals cover
                      only the {safeGraded} graded {safeGraded === 1 ? "search" : "searches"}.
                    </>
                  ) : (
                    <>
                      All {withheldCount} {withheldCount === 1 ? "search" : "searches"} could not be
                      graded because the query or returned cards had no usable words, so there are no
                      graded searches to score.
                    </>
                  )}
                </p>
                <GradeUsedForNotice surface="search" />
                <div className="flex flex-wrap gap-2">
                  {safeGraded > 0 && (
                    <button
                      type="button"
                      onClick={() => onTabChange("totals")}
                      className="min-h-[44px] px-4 rounded-lg bg-accent-brand text-text-inverse text-sm font-medium"
                    >
                      View totals
                    </button>
                  )}
                  {canGoBack && (
                    <button
                      type="button"
                      onClick={onBackOne}
                      data-testid="search-eval-back-one-done"
                      className="min-h-[44px] px-4 rounded-lg border border-surface-border bg-surface-elevated text-sm font-medium text-text-primary"
                    >
                      Back one
                    </button>
                  )}
                </div>
              </div>
            ) : !currentItem ? (
              <div
                className="bg-surface-card border border-surface-border rounded-xl p-6 space-y-3"
                data-testid="search-eval-complete"
              >
                <h2 className="text-base font-semibold text-text-primary">All caught up</h2>
                <p className="text-sm text-text-secondary">
                  Every search in this 200-search set has an answer saved.
                </p>
                <GradeUsedForNotice surface="search" />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => onTabChange("totals")}
                    className="min-h-[44px] px-4 rounded-lg bg-accent-brand text-text-inverse text-sm font-medium"
                  >
                    View totals
                  </button>
                  {canGoBack && (
                    <button
                      type="button"
                      onClick={onBackOne}
                      data-testid="search-eval-back-one-done"
                      className="min-h-[44px] px-4 rounded-lg border border-surface-border bg-surface-elevated text-sm font-medium text-text-primary"
                    >
                      Back one
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="bg-surface-card border border-surface-border rounded-xl p-4 space-y-1">
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-text-muted">
                    Search as typed
                  </div>
                  <div
                    className="text-lg font-semibold text-text-primary break-words"
                    data-testid="search-eval-query"
                  >
                    {currentItem.query}
                  </div>
                  {passDayLabel && (
                    <div
                      className="text-xs text-text-secondary pt-0.5"
                      data-testid="search-eval-results-as-of"
                    >
                      Results as of {passDayLabel}
                    </div>
                  )}
                </div>

                {submitError && (
                  <div
                    role="alert"
                    className="bg-accent-danger/10 border border-accent-danger/30 rounded-xl px-4 py-3 text-sm text-accent-danger"
                  >
                    {submitError}
                  </div>
                )}

                {playableCards.length > 0 ? (
                  <div className="space-y-2 pb-2" data-testid="search-eval-cards">
                    {playableCards.map((card, idx) => {
                      const kindText = cardKindLabel(card);
                      const meta = formatCardMetaLine(card);
                      const outcomes = visibleCardOutcomes(card);
                      return (
                        <button
                          key={card.card_id}
                          type="button"
                          disabled={submitting}
                          onClick={() => onSubmitAnswer("pick", card.card_id)}
                          data-testid={`search-eval-card-${idx}`}
                          className="w-full min-h-[56px] text-left bg-surface-card border border-surface-border rounded-xl p-3.5 hover:border-accent-brand hover:bg-surface-elevated transition-colors disabled:opacity-60 flex items-start gap-3"
                        >
                          <span className="shrink-0 w-6 h-6 rounded-md bg-surface-elevated border border-surface-border text-xs font-semibold text-text-secondary flex items-center justify-center mt-0.5">
                            {idx + 1}
                          </span>
                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span
                                className="inline-flex items-center rounded bg-surface-elevated border border-surface-border px-1.5 py-0.5 text-[11px] font-medium text-text-secondary"
                                data-testid={`search-eval-card-kind-${idx}`}
                              >
                                {kindText}
                              </span>
                            </div>
                            <div className="text-sm font-medium text-text-primary break-words">
                              {card.title}
                            </div>
                            {meta && (
                              <div
                                className="text-xs text-text-muted break-words"
                                data-testid={`search-eval-card-meta-${idx}`}
                              >
                                {meta}
                              </div>
                            )}
                            {outcomes.length > 0 && (
                              <div className="flex flex-wrap gap-1.5 pt-0.5">
                                {outcomes.map((outcome, oi) => (
                                  <span
                                    key={`${card.card_id}-o-${oi}`}
                                    className="text-xs px-2 py-0.5 rounded bg-surface-elevated border border-surface-border text-text-secondary"
                                  >
                                    {outcome}
                                  </span>
                                ))}
                              </div>
                            )}
                          </div>
                        </button>
                      );
                    })}
                    {partialWithheldCopy && (
                      <p
                        data-testid="search-eval-partial-withheld"
                        className="text-xs text-text-secondary px-1 pt-0.5"
                      >
                        {partialWithheldCopy}
                      </p>
                    )}
                  </div>
                ) : cardsWereRefused ? (
                  <div
                    role="alert"
                    className="bg-surface-card border border-accent-warning/50 rounded-xl p-4 space-y-3"
                    data-testid="search-eval-refused-cards"
                  >
                    <p className="text-sm text-text-primary">{REFUSED_CARDS_COPY}</p>
                    {onSkipRefusedItem && (
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={onSkipRefusedItem}
                        data-testid="search-eval-skip-refused"
                        className="min-h-[44px] px-4 rounded-lg border border-surface-border bg-surface-elevated hover:bg-surface-hover text-sm font-medium text-text-primary"
                      >
                        Next search
                      </button>
                    )}
                  </div>
                ) : (
                  <div
                    className="bg-surface-card border border-surface-border rounded-xl p-4 text-sm text-text-muted"
                    data-testid="search-eval-empty-cards"
                  >
                    {NO_CARDS_FOUND_COPY}
                  </div>
                )}

                {!cardsWereRefused && (
                  <div
                    className="sticky bottom-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+8px)] z-40 mt-3 md:bottom-4 rounded-2xl border border-surface-border bg-surface-card p-2 shadow-sm"
                    data-testid="search-eval-pinned-answers"
                  >
                    {isEmptySearch && pendingSomethingFit ? (
                      <div data-testid="search-eval-something-fit-panel" className="space-y-2 p-1">
                        <label
                          htmlFor="search-eval-missing-note"
                          className="block text-xs font-medium text-text-primary"
                        >
                          {EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT}
                        </label>
                        <input
                          id="search-eval-missing-note"
                          ref={missingNoteInputRef}
                          type="text"
                          value={missingNote}
                          readOnly={submitting}
                          maxLength={160}
                          placeholder={EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT}
                          onChange={(e) => {
                            if (!submitting) setMissingNote(e.target.value);
                          }}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && !submitting) {
                              e.preventDefault();
                              onSubmitAnswer(EMPTY_SEARCH_SOMETHING_FIT_ANSWER, null, missingNote);
                            } else if (e.key === "Escape" && !submitting) {
                              e.preventDefault();
                              setPendingSomethingFit(false);
                            }
                          }}
                          className="w-full min-h-[44px] rounded-lg border border-surface-border bg-surface-deep px-3 py-2 text-sm text-text-primary read-only:opacity-60"
                        />
                        <div className="grid grid-cols-2 gap-2">
                          <button
                            type="button"
                            disabled={submitting}
                            onClick={() =>
                              onSubmitAnswer(EMPTY_SEARCH_SOMETHING_FIT_ANSWER, null, missingNote)
                            }
                            data-testid="search-eval-something-fit-save"
                            className="min-h-[44px] rounded-xl bg-accent-brand px-3.5 text-sm font-semibold text-text-inverse disabled:opacity-60"
                          >
                            Save
                          </button>
                          <button
                            type="button"
                            disabled={submitting}
                            onClick={() => setPendingSomethingFit(false)}
                            data-testid="search-eval-something-fit-back"
                            className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-3.5 text-sm font-medium text-text-primary hover:bg-surface-hover disabled:opacity-60"
                          >
                            Back
                          </button>
                        </div>
                      </div>
                    ) : isEmptySearch ? (
                      <div className="grid grid-cols-1 gap-2">
                        <button
                          type="button"
                          disabled={submitting}
                          onClick={() => onSubmitAnswer("nothing_fits")}
                          data-testid="search-eval-nothing-fits"
                          className="min-h-[44px] px-3.5 rounded-xl border border-surface-border bg-surface-elevated hover:bg-surface-hover text-sm font-medium text-text-primary transition-colors disabled:opacity-60 flex items-center justify-between gap-2"
                        >
                          <span>{EMPTY_SEARCH_RIGHT_NOTHING_LABEL}</span>
                          <span className="text-xs text-text-muted border border-surface-border bg-surface-card rounded px-1.5 py-0.5">
                            N
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={submitting}
                          onClick={() => setPendingSomethingFit(true)}
                          data-testid="search-eval-something-fit"
                          className="min-h-[44px] px-3.5 rounded-xl border border-surface-border bg-surface-elevated hover:bg-surface-hover text-sm font-medium text-text-primary transition-colors disabled:opacity-60 flex items-center justify-between gap-2"
                        >
                          <span>{EMPTY_SEARCH_SOMETHING_FIT_LABEL}</span>
                          <span className="text-xs text-text-muted border border-surface-border bg-surface-card rounded px-1.5 py-0.5">
                            S
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={submitting}
                          onClick={() => onSubmitAnswer("unclear")}
                          data-testid="search-eval-unclear"
                          className="min-h-[44px] px-3.5 rounded-xl border border-surface-border bg-surface-elevated hover:bg-surface-hover text-sm font-medium text-text-primary transition-colors disabled:opacity-60 flex items-center justify-between gap-2"
                        >
                          <span>{UNCLEAR_LABEL}</span>
                          <span className="text-xs text-text-muted border border-surface-border bg-surface-card rounded px-1.5 py-0.5">
                            C
                          </span>
                        </button>
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        <button
                          type="button"
                          disabled={submitting}
                          onClick={() => onSubmitAnswer("nothing_fits")}
                          data-testid="search-eval-nothing-fits"
                          className="min-h-[44px] px-3.5 rounded-xl border border-surface-border bg-surface-elevated hover:bg-surface-hover text-sm font-medium text-text-primary transition-colors disabled:opacity-60 flex items-center justify-between gap-2"
                        >
                          <span>{NOTHING_FITS_LABEL}</span>
                          <span className="text-xs text-text-muted border border-surface-border bg-surface-card rounded px-1.5 py-0.5">
                            N
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={submitting}
                          onClick={() => onSubmitAnswer("unclear")}
                          data-testid="search-eval-unclear"
                          className="min-h-[44px] px-3.5 rounded-xl border border-surface-border bg-surface-elevated hover:bg-surface-hover text-sm font-medium text-text-primary transition-colors disabled:opacity-60 flex items-center justify-between gap-2"
                        >
                          <span>{UNCLEAR_LABEL}</span>
                          <span className="text-xs text-text-muted border border-surface-border bg-surface-card rounded px-1.5 py-0.5">
                            C
                          </span>
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function TotalsPanel({
  allComplete,
  gradedCount,
  total,
  withheldCount = 0,
  scores,
  loading,
  error,
  includeHeldBack,
  onToggleHeldBack,
  onRefresh,
}: {
  allComplete: boolean;
  gradedCount: number;
  total: number;
  withheldCount?: number;
  scores: SearchEvalScoresResponse | null;
  loading: boolean;
  error: string | null;
  includeHeldBack: boolean;
  onToggleHeldBack: (next: boolean) => void;
  onRefresh: () => void;
}) {
  if (!allComplete) {
    return (
      <div
        className="bg-surface-card border border-surface-border rounded-xl p-5 space-y-2"
        data-testid="search-eval-totals-locked"
      >
        <h2 className="text-sm font-semibold text-text-primary">
          {total > 0 ? `${gradedCount} of ${total} answered` : "No search batch loaded yet"}
        </h2>
        <p className="text-sm text-text-secondary">
          {total > 0
            ? `Score totals stay closed until all ${total} searches are answered.`
            : "Totals appear once the 200-search batch is loaded and answered."}
        </p>
      </div>
    );
  }

  const headline = scores?.weighted_headline || {};
  const totalWeight = Number(headline.total_weight || 0);
  const headlineCounts = extractOutcomeCounts(headline);
  const groupRows = orderedGroupEntries(scores?.per_group || {});

  return (
    <div className="space-y-4" data-testid="search-eval-totals">
      {withheldCount > 0 && (
        <div
          role="status"
          data-testid="search-eval-totals-withheld-note"
          className="bg-surface-card border border-accent-warning/50 rounded-xl px-4 py-3 text-xs text-text-secondary"
        >
          Totals cover {gradedCount} graded {gradedCount === 1 ? "search" : "searches"} (
          {withheldCount} withheld with no usable words).
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="inline-flex items-center gap-2 text-xs text-text-secondary cursor-pointer min-h-[44px]">
          <input
            type="checkbox"
            checked={includeHeldBack}
            onChange={(e) => onToggleHeldBack(e.target.checked)}
            className="rounded border-surface-border"
          />
          Include held-back searches
        </label>
        <button
          type="button"
          onClick={onRefresh}
          className="min-h-[44px] px-3 rounded-lg border border-surface-border bg-surface-card hover:bg-surface-elevated text-xs font-medium text-text-primary"
        >
          Refresh totals
        </button>
      </div>

      {loading ? (
        <div className="bg-surface-card border border-surface-border rounded-xl p-5 text-sm text-text-muted">
          Loading totals...
        </div>
      ) : error ? (
        <div className="bg-surface-card border border-accent-danger/30 rounded-xl p-5 text-sm text-accent-danger">
          {error}
        </div>
      ) : (
        <>
          <div className="bg-surface-card border border-surface-border rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-text-primary">
                Weighted headline
              </h2>
              <span className="text-xs text-text-muted">
                Weight: {totalWeight}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <StatTile label="Right first" value={formatHeadlineShare(headlineCounts.rightFirst, totalWeight)} count={headlineCounts.rightFirst} />
              <StatTile label="Wrong first" value={formatHeadlineShare(headlineCounts.wrongFirst, totalWeight)} count={headlineCounts.wrongFirst} />
              <StatTile label="Nothing shown, something fit" value={formatHeadlineShare(headlineCounts.nothingShownSomethingFit, totalWeight)} count={headlineCounts.nothingShownSomethingFit} />
              <StatTile label="Nothing shown, nothing fit" value={formatHeadlineShare(headlineCounts.nothingShownNothingFit, totalWeight)} count={headlineCounts.nothingShownNothingFit} />
              <StatTile label="Unclear" value={formatHeadlineShare(headlineCounts.unclear, totalWeight)} count={headlineCounts.unclear} />
              {headlineCounts.notJudged > 0 && (
                <StatTile label="Not judged" value={formatHeadlineShare(headlineCounts.notJudged, totalWeight)} count={headlineCounts.notJudged} />
              )}
            </div>
          </div>

          <div className="bg-surface-card border border-surface-border rounded-xl overflow-hidden">
            <div className="px-4 py-3 border-b border-surface-border">
              <h2 className="text-sm font-semibold text-text-primary">Per group</h2>
            </div>
            {groupRows.length === 0 ? (
              <div className="p-4 text-sm text-text-muted">No graded searches yet.</div>
            ) : (
              <div className="divide-y divide-surface-border">
                {groupRows.map(([key, row]) => {
                  const counts = extractOutcomeCounts(row);
                  return (
                    <div
                      key={key}
                      className="px-4 py-3 space-y-1 text-xs"
                    >
                      <div className="font-medium text-text-primary">{groupLabel(key)}</div>
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-text-secondary">
                        <span>Answered {row.graded}</span>
                        <span>Right {counts.rightFirst}</span>
                        <span>Wrong {counts.wrongFirst}</span>
                        <span>Nothing shown, fit {counts.nothingShownSomethingFit}</span>
                        <span>Nothing shown, none {counts.nothingShownNothingFit}</span>
                        <span>Unclear {counts.unclear}</span>
                        {counts.notJudged > 0 && <span>Not judged {counts.notJudged}</span>}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function StatTile({
  label,
  value,
  count,
}: {
  label: string;
  value: string;
  count: number;
}) {
  return (
    <div className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-0.5">
      <div className="text-[11px] text-text-muted">{label}</div>
      <div className="text-base font-bold text-text-primary">{value}</div>
      <div className="text-[11px] text-text-secondary">Weight {count}</div>
    </div>
  );
}
