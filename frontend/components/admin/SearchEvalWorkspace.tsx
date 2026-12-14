"use client";

import {
  NOTHING_FITS_LABEL,
  UNCLEAR_LABEL,
  formatHeadlineShare,
  groupLabel,
  orderedGroupEntries,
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
  onRetryLoad: () => void;
  total: number;
  gradedCount: number;
  currentItem: SearchEvalItem | null;
  submitting: boolean;
  submitError: string | null;
  onSubmitAnswer: (answer: SearchEvalAnswer, chosenCardId?: string | null) => void;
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
  onRetryLoad,
  total,
  gradedCount,
  currentItem,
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
  const pctDone = safeTotal > 0 ? Math.min(100, Math.round((safeGraded / safeTotal) * 100)) : 0;

  return (
    <div className="min-h-screen bg-surface-deep px-4 pt-5 pb-24">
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
                <div className="flex items-center justify-between text-xs text-text-secondary">
                  <span data-testid="search-eval-progress">
                    {safeGraded} of {safeTotal} graded
                  </span>
                  <span className="font-medium text-text-primary">{pctDone}%</span>
                </div>
                <div className="w-full h-1.5 rounded-full bg-surface-elevated overflow-hidden">
                  <div
                    className="h-full bg-accent-brand transition-all"
                    style={{ width: `${pctDone}%` }}
                  />
                </div>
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
            ) : total === 0 ? (
              <div className="bg-surface-card border border-surface-border rounded-xl p-6 space-y-1.5">
                <h2 className="text-sm font-semibold text-text-primary">No search batch loaded yet</h2>
                <p className="text-sm text-text-secondary">
                  The 200-search batch has not been loaded yet.
                </p>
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
                <button
                  type="button"
                  onClick={() => onTabChange("totals")}
                  className="min-h-[44px] px-4 rounded-lg bg-accent-brand text-text-inverse text-sm font-medium"
                >
                  View totals
                </button>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="bg-surface-card border border-surface-border rounded-xl p-4 space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-text-muted">
                    Search as typed
                  </div>
                  <div
                    className="text-lg font-semibold text-text-primary break-words"
                    data-testid="search-eval-query"
                  >
                    {currentItem.query}
                  </div>
                </div>

                {submitError && (
                  <div
                    role="alert"
                    className="bg-accent-danger/10 border border-accent-danger/30 rounded-xl px-4 py-3 text-sm text-accent-danger"
                  >
                    {submitError}
                  </div>
                )}

                {currentItem.cards.length > 0 ? (
                  <div className="space-y-2" data-testid="search-eval-cards">
                    {currentItem.cards.map((card, idx) => {
                      const meta = [card.category, card.subtitle].filter(Boolean).join(" · ");
                      const outcomes = (card.outcomes || []).slice(0, 4);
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
                            <div className="text-sm font-medium text-text-primary break-words">
                              {card.title}
                            </div>
                            {meta && (
                              <div className="text-xs text-text-muted break-words">{meta}</div>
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
                  </div>
                ) : (
                  <div
                    className="bg-surface-card border border-surface-border rounded-xl p-4 text-sm text-text-muted"
                    data-testid="search-eval-empty-cards"
                  >
                    No candidate cards matched offline.
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => onSubmitAnswer("nothing_fits")}
                    data-testid="search-eval-nothing-fits"
                    className="min-h-[48px] px-4 rounded-xl border border-surface-border bg-surface-card hover:bg-surface-elevated text-sm font-medium text-text-primary transition-colors disabled:opacity-60 flex items-center justify-between gap-2"
                  >
                    <span>{NOTHING_FITS_LABEL}</span>
                    <span className="text-xs text-text-muted border border-surface-border rounded px-1.5 py-0.5">
                      N
                    </span>
                  </button>
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => onSubmitAnswer("unclear")}
                    data-testid="search-eval-unclear"
                    className="min-h-[48px] px-4 rounded-xl border border-surface-border bg-surface-card hover:bg-surface-elevated text-sm font-medium text-text-primary transition-colors disabled:opacity-60 flex items-center justify-between gap-2"
                  >
                    <span>{UNCLEAR_LABEL}</span>
                    <span className="text-xs text-text-muted border border-surface-border rounded px-1.5 py-0.5">
                      C
                    </span>
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function TotalsPanel({
  scores,
  loading,
  error,
  includeHeldBack,
  onToggleHeldBack,
  onRefresh,
}: {
  scores: SearchEvalScoresResponse | null;
  loading: boolean;
  error: string | null;
  includeHeldBack: boolean;
  onToggleHeldBack: (next: boolean) => void;
  onRefresh: () => void;
}) {
  const headline = scores?.weighted_headline || {};
  const totalWeight = Number(headline.total_weight || 0);
  const rightFirst = Number(headline.right_first || 0);
  const wrongFirst = Number(headline.wrong_first || 0);
  const nothingShown = Number(headline.nothing_shown || 0);
  const unclear = Number(headline.unclear || 0);
  const groupRows = orderedGroupEntries(scores?.per_group || {});

  return (
    <div className="space-y-4" data-testid="search-eval-totals">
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
              <StatTile label="Right first" value={formatHeadlineShare(rightFirst, totalWeight)} count={rightFirst} />
              <StatTile label="Wrong first" value={formatHeadlineShare(wrongFirst, totalWeight)} count={wrongFirst} />
              <StatTile label="Nothing shown" value={formatHeadlineShare(nothingShown, totalWeight)} count={nothingShown} />
              <StatTile label="Unclear" value={formatHeadlineShare(unclear, totalWeight)} count={unclear} />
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
                {groupRows.map(([key, row]) => (
                  <div
                    key={key}
                    className="px-4 py-3 space-y-1 text-xs"
                  >
                    <div className="font-medium text-text-primary">{groupLabel(key)}</div>
                    <div className="flex flex-wrap items-center gap-3 text-text-secondary">
                      <span>Graded {row.graded}</span>
                      <span>Right {row.right_first}</span>
                      <span>Wrong {row.wrong_first}</span>
                      <span>Nothing {row.nothing_shown}</span>
                      <span>Unclear {row.unclear}</span>
                    </div>
                  </div>
                ))}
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
