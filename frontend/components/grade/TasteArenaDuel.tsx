"use client";

import { Fragment, useEffect, useState } from "react";
import { Undo2 } from "lucide-react";
import {
  BINARY_GUESS_CHIPS,
  ISSUE_TAG_LABELS,
  type DuelCard,
  type DuelVerdict,
  type IssueTag,
  type RevealedOption,
  type TurnResponse,
} from "@/lib/tasteArena/types";

const VERDICT_OPTIONS: { value: DuelVerdict; keyHint: string; label: string }[] = [
  { value: "a_better", keyHint: "1", label: "Card A was more fun" },
  { value: "b_better", keyHint: "2", label: "Card B was more fun" },
  { value: "both_great", keyHint: "3", label: "Both were great" },
  { value: "both_dull", keyHint: "4", label: "Skip both / dull" },
];

const ISSUE_TAG_ORDER: IssueTag[] = [
  "confusing_wording",
  "too_niche",
  "too_obvious",
  "forced_pairing",
  "stale_odds",
];

function categoryEmoji(category: string): string {
  const c = category.toLowerCase();
  if (c.includes("nba") || c.includes("basket")) return "🏀";
  if (c.includes("nfl") || c.includes("foot")) return "🏈";
  if (c.includes("mlb") || c.includes("base")) return "⚾";
  if (c.includes("nhl") || c.includes("hock")) return "🏒";
  if (c.includes("golf") || c.includes("masters")) return "⛳";
  if (c.includes("soccer") || c.includes("epl") || c.includes("cup")) return "⚽";
  if (c.includes("mma") || c.includes("ufc") || c.includes("box")) return "🥊";
  if (c.includes("tennis")) return "🎾";
  if (c.includes("politic") || c.includes("elect")) return "🏛️";
  if (c.includes("econ") || c.includes("fed") || c.includes("rate")) return "📈";
  if (c.includes("entertain") || c.includes("oscar") || c.includes("film") || c.includes("tv")) return "🎬";
  if (c.includes("weather") || c.includes("temp")) return "🌤️";
  if (c.includes("tech") || c.includes("ai")) return "⚡";
  return "🍀";
}

function categoryTopBorder(category: string): string {
  const c = category.toLowerCase();
  if (c.includes("politic") || c.includes("elect")) return "border-t-accent-futures";
  if (c.includes("entertain") || c.includes("oscar") || c.includes("film")) return "border-t-accent-warning";
  if (c.includes("econ") || c.includes("fed") || c.includes("rate")) return "border-t-accent-brand";
  if (c.includes("weather")) return "border-t-accent-live";
  return "border-t-accent-futures";
}

function ResultCircleMark({ isHit }: { isHit: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-text-inverse ${
        isHit ? "bg-accent-brand" : "bg-accent-danger"
      }`}
    >
      {isHit ? (
        <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3.5 8.5l3 3 6-7" />
        </svg>
      ) : (
        <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round">
          <path d="M4 4l8 8M12 4l-8 8" />
        </svg>
      )}
    </span>
  );
}

interface DuelCardViewProps {
  duelId: string;
  side: "A" | "B";
  card: DuelCard;
  guess: number | string | null;
  onSelectGuess: (value: number | string) => void;
  revealedOptions?: RevealedOption[];
  actualPct?: number;
  revealLine?: string;
  accuracyPts?: number | null;
  disabled?: boolean;
}

function DuelCardView({
  duelId,
  side,
  card,
  guess,
  onSelectGuess,
  revealedOptions,
  actualPct,
  revealLine,
  accuracyPts,
  disabled,
}: DuelCardViewProps) {
  const isRevealed = Boolean(revealedOptions && revealedOptions.length > 0);
  const emoji = categoryEmoji(card.category);
  const topBorder = categoryTopBorder(card.category);
  const isHit = accuracyPts !== null && accuracyPts !== undefined && accuracyPts <= 10;
  const deltaBadgeClass = isHit
    ? "bg-accent-live/15 text-accent-live"
    : accuracyPts !== undefined && accuracyPts !== null && accuracyPts <= 20
      ? "bg-accent-brand/15 text-accent-brand"
      : "bg-accent-warning/15 text-accent-warning";

  const isVersus = card.kind !== "binary" && card.options.length === 2;
  const isFourGrid = card.kind !== "binary" && card.options.length >= 3;

  const leaderPct = revealedOptions
    ? Math.max(...revealedOptions.map((r) => Number(r.pct) || 0))
    : 0;

  // On reveal, render server-returned options directly so reordered or replaced
  // leaders across workers never duplicate rows or sum above 100%.
  const revealRows = revealedOptions ?? [];

  return (
    <article
      data-testid={`duel-card-${side.toLowerCase()}`}
      className={`flex flex-col justify-between rounded-card border border-t-2 border-surface-border ${topBorder} bg-surface-card p-4 shadow-card`}
    >
      <div>
        {/* Discover/FuturesCard header grammar */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <span className="inline-flex max-w-full items-center gap-1 rounded-md bg-surface-elevated px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-text-primary">
              <span aria-hidden="true" className="shrink-0">
                {emoji}
              </span>
              <span className="break-words">{card.category}</span>
            </span>
            <span className="shrink-0 rounded-md bg-surface-elevated px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-text-secondary">
              Card {side}
            </span>
          </div>
          <span className="min-w-0 break-words text-[11px] font-medium text-text-muted">
            {card.date_line}
          </span>
        </div>

        {/* Crisp bold card headline */}
        <h2 className="mt-3 break-words text-base font-bold leading-snug tracking-tight text-text-primary">
          {card.title}
        </h2>
        {card.subtitle ? (
          <p
            data-testid={`duel-card-${side.toLowerCase()}-subtitle`}
            className="mt-1.5 break-words text-sm leading-snug text-text-secondary"
          >
            {card.subtitle}
          </p>
        ) : null}

        {card.kind === "binary" ? (
          <div className="mt-4">
            {!isRevealed ? (
              <>
                <p className="text-[11px] font-semibold uppercase tracking-wide text-text-muted">
                  Tap your call for Yes
                </p>
                <div className="mt-2 grid grid-cols-5 gap-1.5">
                  {BINARY_GUESS_CHIPS.map((pct) => {
                    const active = guess === pct;
                    return (
                      <button
                        key={`${duelId}:${side}:bin:${pct}`}
                        type="button"
                        aria-pressed={active}
                        disabled={disabled}
                        onClick={() => onSelectGuess(pct)}
                        data-testid={`guess-${side.toLowerCase()}-${pct}`}
                        className={`min-h-[44px] rounded-full border-2 font-mono text-xs font-bold tabular-nums transition-all active:scale-95 ${
                          active
                            ? "border-text-primary bg-text-primary text-text-inverse"
                            : "border-surface-border bg-surface-card text-text-primary hover:border-text-primary/40"
                        } disabled:cursor-default disabled:opacity-60`}
                      >
                        {pct}%
                      </button>
                    );
                  })}
                </div>
                <div className="mt-3 flex items-center gap-2.5">
                  <label
                    htmlFor={`${duelId}-${side}-slider`}
                    className="shrink-0 text-[10px] font-semibold uppercase tracking-wide text-text-muted"
                  >
                    Fine-tune
                  </label>
                  <input
                    id={`${duelId}-${side}-slider`}
                    data-testid={`guess-slider-${side.toLowerCase()}`}
                    type="range"
                    min={1}
                    max={99}
                    step={1}
                    disabled={disabled}
                    value={typeof guess === "number" ? Math.max(1, Math.min(99, guess)) : 50}
                    onChange={(event) => onSelectGuess(Number(event.target.value))}
                    className="h-1.5 flex-1 cursor-pointer accent-accent-brand disabled:cursor-default disabled:opacity-60"
                  />
                  <span
                    data-testid={`guess-readout-${side.toLowerCase()}`}
                    className="w-9 shrink-0 text-right font-mono text-xs font-bold text-text-primary tabular-nums"
                  >
                    {typeof guess === "number" ? `${guess}%` : "—"}
                  </span>
                </div>
              </>
            ) : (
              typeof actualPct === "number" && (
                <div className="mt-1 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <ResultCircleMark isHit={isHit} />
                      <span className="font-mono text-3xl font-bold tracking-tight text-text-primary tabular-nums">
                        {actualPct}%
                      </span>
                      <span className="text-xs font-semibold text-text-secondary">
                        chance Yes
                      </span>
                    </div>
                    {accuracyPts !== null && accuracyPts !== undefined && (
                      <span
                        data-testid={`delta-${side.toLowerCase()}`}
                        className={`rounded-full px-2.5 py-0.5 font-mono text-[11px] font-semibold tabular-nums ${deltaBadgeClass}`}
                      >
                        {isHit ? "Spot on" : accuracyPts <= 20 ? "Close" : "Plot twist"} · {accuracyPts} pts off
                      </span>
                    )}
                  </div>

                  {/* Clean Yes / No probability fill bar */}
                  <div className="space-y-1">
                    <div className="flex items-center justify-between font-mono text-[11px] font-semibold tabular-nums">
                      <span className="text-accent-brand">Yes {actualPct}%</span>
                      <span className="text-text-secondary">No {Math.max(0, 100 - actualPct)}%</span>
                    </div>
                    <div className="flex h-2.5 w-full gap-0.5 overflow-hidden rounded-full bg-surface-elevated">
                      <div
                        className="h-full rounded-l-full bg-accent-brand transition-all ease-out"
                        style={{
                          width: `${Math.max(2, Math.min(98, actualPct))}%`,
                          transitionDuration: "400ms",
                        }}
                      />
                      <div
                        className="h-full rounded-r-full bg-text-muted/35 transition-all ease-out"
                        style={{
                          width: `${Math.max(2, Math.min(98, 100 - actualPct))}%`,
                          transitionDuration: "400ms",
                        }}
                      />
                    </div>
                  </div>

                  {revealLine ? (
                    <p className="text-xs leading-relaxed text-text-secondary">{revealLine}</p>
                  ) : null}
                </div>
              )
            )}
          </div>
        ) : (
          <div className="mt-4">
            {!isRevealed ? (
              <>
                <p className="text-[11px] font-semibold uppercase tracking-wide text-text-muted">
                  {isVersus ? "Tap the more likely outcome" : "Tap the favorite"}
                </p>
                <div
                  className={
                    isFourGrid
                      ? "mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2"
                      : "mt-2 space-y-1.5"
                  }
                >
                  {card.options.map((opt, idx) => {
                    const pickValue = opt.id ?? (typeof opt.index === "number" ? opt.index : opt.label);
                    const active =
                      guess === pickValue ||
                      (opt.id !== undefined && guess === opt.id) ||
                      (opt.id === undefined && typeof opt.index === "number" && guess === opt.index) ||
                      (opt.id === undefined && guess === opt.label);
                    return (
                      <Fragment key={`${duelId}:${side}:${idx}`}>
                        {isVersus && idx === 1 && (
                          <div
                            className="py-0.5 text-center text-xs font-black uppercase tracking-widest text-text-muted"
                            aria-hidden="true"
                          >
                            or
                          </div>
                        )}
                        <button
                          type="button"
                          aria-pressed={active}
                          disabled={disabled}
                          data-testid={`opt-${side.toLowerCase()}-${idx}`}
                          onClick={() => onSelectGuess(pickValue)}
                          className={`min-h-[64px] w-full rounded-3xl border-2 px-4 py-3 text-left transition-all active:scale-95 ${
                            active
                              ? "border-text-primary bg-text-primary text-text-inverse"
                              : "border-surface-border bg-surface-card text-text-primary hover:border-text-primary/40"
                          } disabled:cursor-default disabled:opacity-60`}
                        >
                          <span className="flex items-center gap-2.5">
                            <span
                              className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full font-mono text-xs font-bold tabular-nums ${
                                active
                                  ? "bg-surface-card/20 text-text-inverse"
                                  : "bg-surface-elevated text-text-secondary"
                              }`}
                            >
                              {idx + 1}
                            </span>
                            <span className="min-w-0 flex-1 text-sm font-bold leading-snug">
                              {opt.label}
                            </span>
                          </span>
                        </button>
                      </Fragment>
                    );
                  })}
                </div>
              </>
            ) : (
              <div className="space-y-2">
                {revealRows.map((revealed, idx) => {
                  const pct = revealed.pct ?? 0;
                  const isLeader = pct === leaderPct && leaderPct > 0;
                  const hasIdMatch =
                    typeof guess === "string" &&
                    Boolean(revealedOptions?.some((r) => r.id !== undefined && r.id === guess));
                  const pickedThis =
                    guess !== null &&
                    (hasIdMatch
                      ? revealed.id === guess
                      : (typeof guess === "number" &&
                          typeof revealed.index === "number" &&
                          revealed.index === guess) ||
                        (typeof guess === "string" && revealed.label === guess));
                  return (
                    <div
                      key={`${duelId}:${side}:rev:${revealed.id ?? idx}`}
                      className={`relative overflow-hidden rounded-2xl border px-3.5 py-2.5 ${
                        isLeader
                          ? "border-accent-brand/40 bg-accent-brand/5"
                          : "border-surface-border bg-surface-elevated/60"
                      }`}
                    >
                      <span
                        className={`absolute inset-y-0 left-0 transition-all ease-out ${
                          isLeader ? "bg-accent-brand/20" : "bg-text-muted/15"
                        }`}
                        style={{
                          width: `${Math.max(4, Math.min(100, pct))}%`,
                          transitionDuration: "400ms",
                        }}
                      />
                      <div className="relative flex items-start justify-between gap-2">
                        <div className="flex min-w-0 items-start gap-2">
                          {pickedThis ? <ResultCircleMark isHit={isLeader} /> : null}
                          <span className="break-words text-sm font-semibold leading-snug text-text-primary">
                            {revealed.label}
                          </span>
                        </div>
                        <span className="shrink-0 font-mono text-sm font-bold text-text-primary tabular-nums">
                          {pct}%
                        </span>
                      </div>
                    </div>
                  );
                })}
                {revealLine ? (
                  <p className="pt-1 text-xs leading-relaxed text-text-secondary">{revealLine}</p>
                ) : null}
              </div>
            )}
          </div>
        )}
      </div>
    </article>
  );
}

interface TasteArenaDuelProps {
  duelId: string;
  cardA: DuelCard;
  cardB: DuelCard;
  guessA: number | string | null;
  guessB: number | string | null;
  selectedTags: IssueTag[];
  result: TurnResponse | null;
  submitting: boolean;
  loadingNext?: boolean;
  undoing?: boolean;
  nextLoadFailed?: boolean;
  hotkeysDisabled?: boolean;
  canGoBack?: boolean;
  isRevising?: boolean;
  priorVerdict?: DuelVerdict | null;
  onGuessA: (value: number | string) => void;
  onGuessB: (value: number | string) => void;
  onToggleTag: (tag: IssueTag) => void;
  onSubmitVerdict: (verdict: DuelVerdict) => void;
  onNextDuel: () => void;
  onBack?: () => void;
}

export default function TasteArenaDuel({
  duelId,
  cardA,
  cardB,
  guessA,
  guessB,
  selectedTags,
  result,
  submitting,
  loadingNext = false,
  undoing = false,
  nextLoadFailed = false,
  hotkeysDisabled = false,
  canGoBack = false,
  isRevising = false,
  priorVerdict = null,
  onGuessA,
  onGuessB,
  onToggleTag,
  onSubmitVerdict,
  onNextDuel,
  onBack,
}: TasteArenaDuelProps) {
  const [selectedVerdict, setSelectedVerdict] = useState<DuelVerdict | null>(priorVerdict);
  const inputsDisabled = submitting || loadingNext || undoing;
  const backDisabled = submitting || undoing;
  const verdictLocked = Boolean(result) && !isRevising;

  useEffect(() => {
    setSelectedVerdict(priorVerdict);
  }, [duelId, priorVerdict, isRevising]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (hotkeysDisabled || submitting || undoing) return;
      if (typeof document !== "undefined" && document.querySelector('[role="dialog"][aria-modal="true"]')) {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if ((event.key === "z" || event.key === "Z" || event.key === "Backspace") && canGoBack && onBack) {
        event.preventDefault();
        onBack();
        return;
      }
      if (verdictLocked || loadingNext) return;
      const keyMap: Record<string, DuelVerdict> = {
        "1": "a_better",
        "2": "b_better",
        "3": "both_great",
        "4": "both_dull",
      };
      const mapped = keyMap[event.key];
      if (mapped) {
        event.preventDefault();
        setSelectedVerdict(mapped);
        onSubmitVerdict(mapped);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [canGoBack, hotkeysDisabled, loadingNext, onBack, onSubmitVerdict, submitting, undoing, verdictLocked]);

  const bothGuessed = guessA !== null && guessB !== null;

  return (
    <div data-testid="taste-arena-duel" className="space-y-4">
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <DuelCardView
          duelId={duelId}
          side="A"
          card={cardA}
          guess={guessA}
          onSelectGuess={onGuessA}
          revealedOptions={result?.options_a}
          actualPct={result?.actual_a}
          revealLine={result?.reveal_line_a}
          accuracyPts={result?.accuracy_a_pts}
          disabled={inputsDisabled}
        />
        <DuelCardView
          duelId={duelId}
          side="B"
          card={cardB}
          guess={guessB}
          onSelectGuess={onGuessB}
          revealedOptions={result?.options_b}
          actualPct={result?.actual_b}
          revealLine={result?.reveal_line_b}
          accuracyPts={result?.accuracy_b_pts}
          disabled={inputsDisabled}
        />
      </div>

      {/* Verdict & micro-tags panel */}
      <section className="rounded-card border border-surface-border bg-surface-card p-4 shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {canGoBack && onBack ? (
              <button
                type="button"
                disabled={backDisabled}
                data-testid="back-duel-btn"
                onClick={onBack}
                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-full border border-surface-border bg-surface-elevated px-3 py-1 text-xs font-semibold text-text-primary transition-colors hover:border-accent-brand disabled:opacity-50"
              >
                <Undo2 className="h-3.5 w-3.5" />
                <span>Back</span>
                <span className="rounded bg-surface-card px-1 font-mono text-[10px] text-text-secondary">
                  Z
                </span>
              </button>
            ) : null}
            <p className="text-sm font-semibold text-text-primary">
              {isRevising
                ? "Changed your mind? Pick a new verdict (1 click)"
                : result
                  ? result.revised
                    ? "Verdict updated"
                    : "Round saved & revealed"
                  : bothGuessed
                    ? "Guesses locked — which card was better?"
                    : cardA.date_line === "versus" && cardB.date_line === "versus"
                      ? "Which card is more fun to play? (Keys 1–4)"
                      : "Which card belongs higher on Discover? (Keys 1–4)"}
            </p>
          </div>
          {result && !isRevising ? (
            <span
              data-testid="round-reward-badge"
              className="rounded-full bg-accent-live/15 px-2.5 py-0.5 font-mono text-xs font-semibold text-accent-live tabular-nums"
            >
              {result.revised
                ? result.xp_gained !== 0
                  ? `Updated · ${result.xp_gained > 0 ? "+" : ""}${result.xp_gained} XP · no extra charge`
                  : "Updated · no extra charge"
                : `+${result.xp_gained} XP${result.earned_cents > 0 ? ` · +$${(result.earned_cents / 100).toFixed(2)}` : ""}`}
            </span>
          ) : null}
        </div>

        <div className="mt-3 grid grid-cols-2 gap-2 md:grid-cols-4">
          {VERDICT_OPTIONS.map((opt) => {
            const active = selectedVerdict === opt.value;
            const isPrior = isRevising && priorVerdict === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                disabled={inputsDisabled || verdictLocked}
                data-testid={`verdict-${opt.value}`}
                data-prior={isPrior ? "true" : undefined}
                onClick={() => {
                  setSelectedVerdict(opt.value);
                  onSubmitVerdict(opt.value);
                }}
                className={`flex min-h-[44px] items-center gap-2 rounded-lg border px-3 py-2 text-left text-xs font-semibold transition-colors ${
                  active
                    ? isRevising
                      ? "border-accent-brand bg-accent-brand/15 text-text-primary ring-2 ring-accent-brand/40"
                      : "border-accent-brand bg-accent-brand text-text-inverse"
                    : "border-surface-border bg-surface-elevated text-text-primary hover:border-accent-brand"
                } disabled:cursor-default disabled:opacity-65`}
              >
                <span
                  className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded font-mono text-[11px] tabular-nums ${
                    active && !isRevising
                      ? "bg-surface-card/20 text-text-inverse"
                      : "bg-surface-card text-text-secondary"
                  }`}
                >
                  {opt.keyHint}
                </span>
                <span className="flex-1">{opt.label}</span>
                {isPrior ? (
                  <span className="rounded bg-accent-brand px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-text-inverse">
                    Prior
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>

        {/* Optional 1-tap micro-tags */}
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[11px] font-medium text-text-muted">Quick flags:</span>
          {ISSUE_TAG_ORDER.map((tag) => {
            const active = selectedTags.includes(tag);
            return (
              <button
                key={tag}
                type="button"
                disabled={inputsDisabled || verdictLocked}
                data-testid={`tag-${tag}`}
                onClick={() => onToggleTag(tag)}
                className={`rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  active
                    ? "border-accent-warning bg-accent-warning/15 text-text-primary"
                    : "border-surface-border bg-surface-card text-text-secondary hover:border-text-muted"
                } disabled:cursor-default disabled:opacity-60`}
              >
                {ISSUE_TAG_LABELS[tag]}
              </button>
            );
          })}
        </div>

        {result && (
          <div className="mt-4 flex items-center justify-end gap-2">
            {isRevising && (
              <span className="text-xs text-text-muted">
                Or keep your prior pick:
              </span>
            )}
            <button
              type="button"
              disabled={inputsDisabled}
              data-testid="next-duel-btn"
              onClick={onNextDuel}
              className="min-h-[42px] rounded-lg bg-accent-brand px-5 py-2 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {nextLoadFailed ? "Retry next duel →" : "Next duel →"}
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
