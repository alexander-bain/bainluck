"use client";

import { useCallback, useMemo, useState } from "react";

import {
  CARD_DOWN_REASONS,
  loadCardDownReason,
  loadCardVote,
  saveCardDownReason,
  saveCardVote,
  submitCardRating,
  type CardDownReason,
  type CardVote,
} from "@/lib/guess/api";

export default function CardRatingBar({
  day,
  cardId,
  skipNetwork = false,
}: {
  day: string;
  cardId: string;
  skipNetwork?: boolean;
}) {
  const [votes, setVotes] = useState<Record<string, CardVote>>({});
  const [reasons, setReasons] = useState<Record<string, CardDownReason>>({});

  const key = `${day}:${cardId}`;

  const currentVote = useMemo<CardVote | null>(() => {
    const local = votes[key];
    if (local) return local;
    const stored = loadCardVote(day, cardId, "card");
    return stored === "up" || stored === "down" ? stored : null;
  }, [cardId, day, key, votes]);

  const currentReason = useMemo<CardDownReason | null>(() => {
    return reasons[key] ?? loadCardDownReason(day, cardId);
  }, [cardId, day, key, reasons]);

  const handleVote = useCallback(
    (vote: CardVote) => {
      if (currentVote !== null) return;
      saveCardVote(day, cardId, "card", vote);
      setVotes((prev) => ({ ...prev, [key]: vote }));
      if (!skipNetwork) {
        void submitCardRating({ day, cardId, target: "card", vote }).catch(() => {});
      }
    },
    [cardId, currentVote, day, key, skipNetwork],
  );

  const handleReason = useCallback(
    (reason: CardDownReason) => {
      if (currentVote !== "down" || currentReason !== null) return;
      saveCardDownReason(day, cardId, reason);
      setReasons((prev) => ({ ...prev, [key]: reason }));
      if (!skipNetwork) {
        void submitCardRating({ day, cardId, target: "card", vote: "down", reason }).catch(() => {});
      }
    },
    [cardId, currentReason, currentVote, day, key, skipNetwork],
  );

  if (currentVote === "down" && currentReason !== null) {
    return (
      <div
        className="flex min-h-[34px] items-center justify-between gap-2 rounded-xl border border-surface-border bg-surface-elevated px-3 py-1.5"
        data-testid="card-rating-bar"
      >
        <span className="text-xs font-bold text-text-secondary" data-testid="card-down-thanks">
          Thanks.
        </span>
      </div>
    );
  }

  if (currentVote === "down") {
    return (
      <div
        className="flex flex-col gap-2 rounded-xl border border-surface-border bg-surface-elevated px-3 py-2"
        data-testid="card-rating-bar"
      >
        <span className="text-xs font-bold text-text-primary">Was this a good card?</span>
        <div className="flex flex-wrap gap-1.5" data-testid="card-down-reasons">
          {CARD_DOWN_REASONS.map((r) => (
            <button
              key={r.code}
              type="button"
              data-testid={`rate-card-down-reason-${r.code}`}
              onClick={() => handleReason(r.code)}
              className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-xs font-bold text-text-primary transition active:scale-95"
            >
              {r.label}
            </button>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div
      className="flex items-center justify-between gap-2 rounded-xl border border-surface-border bg-surface-elevated px-3 py-1.5"
      data-testid="card-rating-bar"
    >
      <span className="text-xs font-bold text-text-primary">Was this a good card?</span>
      <div className="flex items-center gap-1.5">
        {(["up", "down"] as const).map((vote) => {
          const selected = currentVote === vote;
          const locked = currentVote !== null;
          return (
            <button
              key={vote}
              type="button"
              disabled={locked}
              aria-pressed={selected}
              aria-label={vote === "up" ? "Thumbs up card" : "Thumbs down card"}
              data-testid={`rate-card-${vote}`}
              onClick={() => handleVote(vote)}
              className={`min-h-[34px] rounded-lg border px-2.5 text-xs font-bold transition ${
                selected
                  ? "border-accent-brand bg-accent-brand/10 text-accent-brand"
                  : "border-surface-border bg-surface-card text-text-primary disabled:opacity-50"
              }`}
            >
              {vote === "up" ? "👍" : "👎"}
            </button>
          );
        })}
      </div>
    </div>
  );
}
