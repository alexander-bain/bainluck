"use client";

import { useEffect, useState } from "react";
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

interface DuelCardViewProps {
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
  const deltaBadgeClass =
    accuracyPts !== undefined && accuracyPts !== null && accuracyPts <= 8
      ? "bg-accent-live/15 text-accent-live"
      : accuracyPts !== undefined && accuracyPts !== null && accuracyPts <= 20
        ? "bg-accent-brand/15 text-accent-brand"
        : "bg-accent-warning/15 text-accent-warning";

  return (
    <article
      data-testid={`duel-card-${side.toLowerCase()}`}
      className="flex flex-col justify-between rounded-card border border-surface-border bg-surface-card p-4 shadow-card"
    >
      <div>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-md bg-surface-elevated px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-text-secondary">
            Card {side}
          </span>
          <span className="truncate text-[11px] font-medium text-text-muted">
            {card.category} · {card.date_line}
          </span>
        </div>

        <h2 className="mt-2.5 text-base font-semibold leading-snug text-text-primary">
          {card.title}
        </h2>

        {card.kind === "binary" ? (
          <div className="mt-4">
            <p className="text-[11px] font-medium uppercase tracking-wide text-text-muted">
              {isRevealed ? "Your guess vs market" : "Guess the probability for Yes"}
            </p>
            <div className="mt-2 grid grid-cols-5 gap-1.5">
              {BINARY_GUESS_CHIPS.map((pct) => {
                const active = guess === pct;
                return (
                  <button
                    key={pct}
                    type="button"
                    disabled={disabled || isRevealed}
                    onClick={() => onSelectGuess(pct)}
                    data-testid={`guess-${side.toLowerCase()}-${pct}`}
                    className={`min-h-[40px] rounded-md border font-mono text-xs font-semibold tabular-nums transition-colors ${
                      active
                        ? "border-accent-brand bg-accent-brand text-text-inverse"
                        : "border-surface-border bg-surface-elevated text-text-primary hover:border-accent-brand/60"
                    } disabled:cursor-default disabled:opacity-75`}
                  >
                    {pct}%
                  </button>
                );
              })}
            </div>

            {isRevealed && typeof actualPct === "number" && (
              <div className="mt-4 space-y-1.5">
                <div className="flex items-baseline justify-between">
                  <span className="font-mono text-2xl font-bold tracking-tight text-text-primary tabular-nums">
                    {actualPct}%
                  </span>
                  {accuracyPts !== null && accuracyPts !== undefined && (
                    <span
                      data-testid={`delta-${side.toLowerCase()}`}
                      className={`rounded-md px-2 py-0.5 font-mono text-[11px] font-semibold tabular-nums ${deltaBadgeClass}`}
                    >
                      {accuracyPts <= 8 ? "Spot on" : accuracyPts <= 20 ? "Close" : "Plot twist"} · {accuracyPts} pts off
                    </span>
                  )}
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-surface-elevated">
                  <div
                    className="h-full rounded-full bg-accent-brand transition-all ease-out"
                    style={{
                      width: `${Math.max(2, Math.min(100, actualPct))}%`,
                      transitionDuration: "400ms",
                    }}
                  />
                </div>
                {revealLine ? (
                  <p className="text-xs text-text-secondary">{revealLine}</p>
                ) : null}
              </div>
            )}
          </div>
        ) : (
          <div className="mt-4">
            <p className="text-[11px] font-medium uppercase tracking-wide text-text-muted">
              {isRevealed ? "Leading contenders revealed" : "Tap the leading contender"}
            </p>
            <div className="mt-2 space-y-1.5">
              {card.options.map((opt) => {
                const active = guess === opt.label;
                const revealed = revealedOptions?.find((r) => r.label === opt.label);
                const pct = revealed?.pct;
                return (
                  <button
                    key={opt.label}
                    type="button"
                    disabled={disabled || isRevealed}
                    onClick={() => onSelectGuess(opt.label)}
                    className={`relative w-full overflow-hidden rounded-lg border px-3 py-2 text-left transition-colors ${
                      active
                        ? "border-accent-brand bg-accent-brand/10"
                        : "border-surface-border bg-surface-elevated hover:border-accent-brand/50"
                    } disabled:cursor-default`}
                  >
                    {isRevealed && typeof pct === "number" && (
                      <span
                        className="absolute inset-y-0 left-0 bg-accent-brand/15 transition-all ease-out"
                        style={{
                          width: `${Math.max(3, Math.min(100, pct))}%`,
                          transitionDuration: "400ms",
                        }}
                      />
                    )}
                    <span className="relative flex items-center justify-between gap-2 text-sm">
                      <span className="truncate font-medium text-text-primary">{opt.label}</span>
                      {isRevealed && typeof pct === "number" ? (
                        <span className="font-mono text-xs font-semibold text-text-primary tabular-nums">
                          {pct}%
                        </span>
                      ) : active ? (
                        <span className="text-[11px] font-semibold text-accent-brand">Picked</span>
                      ) : null}
                    </span>
                  </button>
                );
              })}
            </div>
            {isRevealed && revealLine ? (
              <p className="mt-2.5 text-xs text-text-secondary">{revealLine}</p>
            ) : null}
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
