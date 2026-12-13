"use client";

import { useState } from "react";

import {
  CARD_DOWN_REASONS,
  loadCardDownReason,
  loadCardVote,
  type CardDownReason,
  type CardRatingVote,
} from "@/lib/guess/api";
import { trackGuessResultsTap } from "@/lib/guess/analytics";
import {
  cardAnswerLabel,
  guessLabel,
  pointsFor,
  resolveCardMarketId,
} from "@/lib/guess/engine";
import type { GamePack, PlayerEntry } from "@/lib/guess/types";

const INITIAL_VISIBLE_CARDS = 3;

export interface YourCardsPanelProps {
  pack: GamePack;
  me: PlayerEntry | undefined;
  cardVotes: Record<string, CardRatingVote>;
  cardDownReasons: Record<string, CardDownReason>;
  dismissedDownCards: Record<string, boolean>;
  hasGroup: boolean;
  isLegacyPack: boolean;
  onRateCard: (cardId: string, cardIndex: number, vote: "up" | "down") => void;
  onRateDownReason: (cardId: string, cardIndex: number, reason: CardDownReason) => void;
  footer?: React.ReactNode;
}

/**
 * #15642 Slice 2 ("Your 15 cards"): one row per card on the Daily results screen
 * with statement, player's guess, real world number, integer points, thumbs up/down
 * (with four one-tap reasons on down), and link through to `/futures/<id>`.
 */
export default function YourCardsPanel({
  pack,
  me,
  cardVotes,
  cardDownReasons,
  dismissedDownCards,
  hasGroup,
  isLegacyPack,
  onRateCard,
  onRateDownReason,
  footer,
}: YourCardsPanelProps) {
  const [expanded, setExpanded] = useState(false);

  const totalCards = pack.cards.length;
  const visibleCount = expanded ? totalCards : Math.min(INITIAL_VISIBLE_CARDS, totalCards);
  const visibleCards = pack.cards.slice(0, visibleCount);
  const canToggle = totalCards > INITIAL_VISIBLE_CARDS;

  return (
    <section
      className="rounded-3xl border-2 border-surface-border bg-surface-card p-4 space-y-3"
      data-testid="your-cards-panel"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-base font-black text-text-primary" data-testid="your-cards-heading">
          Your {totalCards} {totalCards === 1 ? "card" : "cards"}
        </h2>
        <span className="text-xs font-bold tabular-nums text-text-secondary">
          {expanded ? `${totalCards} of ${totalCards}` : `${visibleCards.length} of ${totalCards}`}
        </span>
      </div>

      <ul className="divide-y divide-surface-border" data-testid="your-cards-list">
        {visibleCards.map((c, idx) => {
          const guess = me?.guesses[idx] ?? null;
          const myGuessText = guessLabel(c, guess) || "--";
          const worldText = cardAnswerLabel(c);
          const pts = Math.round(pointsFor(c, guess));
          const marketId = resolveCardMarketId(c);

          const key = `${pack.id}:${c.id}:card`;
          const storedVote = cardVotes[key] ?? loadCardVote(pack.id, c.id, "card");
          const isUp = storedVote === "up" || (storedVote === null && me?.good[idx] === true);
          const isDown = storedVote === "down";
          const locked = isUp || isDown;
          const savedReason = cardDownReasons[key] ?? loadCardDownReason(pack.id, c.id);
          const showReasons = isDown && savedReason === null && !dismissedDownCards[key];
          const showThanks = isDown && savedReason !== null;

          return (
            <li
              key={c.id}
              data-testid={`your-card-row-${c.id}`}
              className="py-3 first:pt-1 last:pb-1 space-y-2"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="text-sm font-bold leading-snug text-text-primary">
                    {c.prompt}
                  </p>
                  <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs tabular-nums text-text-secondary">
                    <span>
                      You <strong className="font-bold text-text-primary">{myGuessText}</strong>
                    </span>
                    <span className="inline-flex items-center gap-x-2 whitespace-nowrap">
                      <span aria-hidden="true">·</span>
                      <span>
                        World <strong className="font-bold text-text-primary">{worldText}</strong>
                      </span>
                    </span>
                    <span className="inline-flex items-center gap-x-2 whitespace-nowrap">
                      <span aria-hidden="true">·</span>
                      <strong className="font-black text-text-primary">{pts} pts</strong>
                    </span>
                  </p>
                </div>

                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    aria-pressed={isUp}
                    disabled={locked}
                    aria-label={`Thumbs up ${c.short}`}
                    data-testid={`good-card-${c.id}`}
                    onClick={() => {
                      if (locked) return;
                      onRateCard(c.id, idx, "up");
                      trackGuessResultsTap({
                        guess_day: pack.id,
                        tap_target: "card_thumb_up",
                        card_index: idx,
                        ...(marketId !== null ? { market_id: marketId } : {}),
                        has_group: hasGroup,
                        is_legacy_pack: isLegacyPack,
                      });
                    }}
                    className={`inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border text-sm font-bold transition active:scale-95 ${
                      isUp
                        ? "border-accent-brand bg-accent-brand/10 text-accent-brand"
                        : "border-surface-border bg-surface-elevated text-text-primary disabled:opacity-50"
                    }`}
                  >
                    👍
                  </button>
                  <button
                    type="button"
                    aria-pressed={isDown}
                    disabled={locked}
                    aria-label={`Thumbs down ${c.short}`}
                    data-testid={`down-card-${c.id}`}
                    onClick={() => {
                      if (locked) return;
                      onRateCard(c.id, idx, "down");
                      trackGuessResultsTap({
                        guess_day: pack.id,
                        tap_target: "card_thumb_down",
                        card_index: idx,
                        ...(marketId !== null ? { market_id: marketId } : {}),
                        has_group: hasGroup,
                        is_legacy_pack: isLegacyPack,
                      });
                    }}
                    className={`inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border text-sm font-bold transition active:scale-95 ${
                      isDown
                        ? "border-accent-brand bg-accent-brand/10 text-accent-brand"
                        : "border-surface-border bg-surface-elevated text-text-primary disabled:opacity-50"
                    }`}
                  >
                    👎
                  </button>
                </div>
              </div>

              {marketId !== null && (
                <div>
                  <a
                    href={`/futures/${marketId}`}
                    data-testid={`your-card-market-${c.id}`}
                    aria-label={`Open market for ${c.short}`}
                    onClick={() =>
                      trackGuessResultsTap({
                        guess_day: pack.id,
                        tap_target: "open_market",
                        card_index: idx,
                        market_id: marketId,
                        has_group: hasGroup,
                        is_legacy_pack: isLegacyPack,
                      })
                    }
                    className="inline-flex min-h-[44px] items-center text-xs font-bold text-text-primary underline underline-offset-4 active:opacity-70"
                  >
                    Open market →
                  </a>
                </div>
              )}

              {showReasons && (
                <div className="grid grid-cols-2 gap-1.5 pt-1" data-testid={`your-card-reasons-${c.id}`}>
                  {CARD_DOWN_REASONS.map((r) => (
                    <button
                      key={r.code}
                      type="button"
                      data-testid={`your-card-reason-${c.id}-${r.code}`}
                      onClick={() => {
                        onRateDownReason(c.id, idx, r.code);
                        trackGuessResultsTap({
                          guess_day: pack.id,
                          tap_target: "card_down_reason",
                          card_index: idx,
                          ...(marketId !== null ? { market_id: marketId } : {}),
                          has_group: hasGroup,
                          is_legacy_pack: isLegacyPack,
                        });
                      }}
                      className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-2.5 py-2 text-center text-xs font-bold leading-tight text-text-primary transition active:scale-95"
                    >
                      {r.label}
                    </button>
                  ))}
                </div>
              )}

              {showThanks && (
                <p className="text-xs font-bold text-text-secondary" data-testid={`your-card-thanks-${c.id}`}>
                  Thanks.
                </p>
              )}
            </li>
          );
        })}
      </ul>

      {canToggle && (
        <button
          type="button"
          data-testid="your-cards-toggle"
          onClick={() => {
            const nextExpanded = !expanded;
            setExpanded(nextExpanded);
            trackGuessResultsTap({
              guess_day: pack.id,
              tap_target: nextExpanded ? "show_all_cards" : "show_fewer_cards",
              has_group: hasGroup,
              is_legacy_pack: isLegacyPack,
            });
          }}
          className="min-h-[44px] w-full rounded-2xl border-2 border-surface-border bg-surface-elevated px-4 text-sm font-black text-text-primary transition-transform active:scale-95"
        >
          {expanded ? "Show first 3" : `Show all ${totalCards}`}
        </button>
      )}

      {footer}
    </section>
  );
}
