"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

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
import {
  clearFailedCardRating,
  enqueueFailedCardRating,
  flushPendingCardRatings,
} from "@/lib/guess/ratingRetry";
import { scrollExpandedChoicesIntoView } from "@/lib/guess/revealIntoView";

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
  const [quietDismissed, setQuietDismissed] = useState<Record<string, boolean>>({});
  const barRef = useRef<HTMLDivElement | null>(null);
  const pendingScrollRef = useRef(false);

  const key = `${day}:${cardId}`;

  useEffect(() => {
    if (skipNetwork) return;
    void flushPendingCardRatings(day);
  }, [cardId, day, skipNetwork]);

  const currentVote = useMemo<CardVote | null>(() => {
    const local = votes[key];
    if (local) return local;
    const stored = loadCardVote(day, cardId, "card");
    return stored === "up" || stored === "down" ? stored : null;
  }, [cardId, day, key, votes]);

  const currentReason = useMemo<CardDownReason | null>(() => {
    return reasons[key] ?? loadCardDownReason(day, cardId);
  }, [cardId, day, key, reasons]);

  const isQuietDismissed = Boolean(quietDismissed[key]);

  const handleVote = useCallback(
    (vote: CardVote) => {
      if (currentVote !== null) return;
      if (vote === "down") {
        pendingScrollRef.current = true;
      }
      setVotes((prev) => ({ ...prev, [key]: vote }));
      if (skipNetwork) {
        saveCardVote(day, cardId, "card", vote);
        return;
      }
      void submitCardRating({ day, cardId, target: "card", vote })
        .then(() => {
          saveCardVote(day, cardId, "card", vote);
          clearFailedCardRating(day, cardId, "card");
        })
        .catch(() => {
          enqueueFailedCardRating({ day, cardId, target: "card", vote });
        });
    },
    [cardId, currentVote, day, key, skipNetwork],
  );

  const handleReason = useCallback(
    (reason: CardDownReason) => {
      if (currentVote !== "down" || currentReason !== null || isQuietDismissed) return;
      if (skipNetwork) {
        saveCardVote(day, cardId, "card", "down");
        saveCardDownReason(day, cardId, reason);
        setReasons((prev) => ({ ...prev, [key]: reason }));
        return;
      }
      void submitCardRating({ day, cardId, target: "card", vote: "down", reason })
        .then(() => {
          saveCardVote(day, cardId, "card", "down");
          saveCardDownReason(day, cardId, reason);
          clearFailedCardRating(day, cardId, "card");
          setReasons((prev) => ({ ...prev, [key]: reason }));
        })
        .catch(() => {
          enqueueFailedCardRating({ day, cardId, target: "card", vote: "down", reason });
          setQuietDismissed((prev) => ({ ...prev, [key]: true }));
        });
    },
    [cardId, currentReason, currentVote, day, isQuietDismissed, key, skipNetwork],
  );

  useEffect(() => {
    if (!pendingScrollRef.current || currentVote !== "down" || currentReason !== null || isQuietDismissed) return;
    pendingScrollRef.current = false;
    const node = barRef.current;
    if (!node) return;
    if (typeof requestAnimationFrame === "function") {
      const rafId = requestAnimationFrame(() => {
        scrollExpandedChoicesIntoView(node);
      });
      return () => cancelAnimationFrame(rafId);
    }
    scrollExpandedChoicesIntoView(node);
    return undefined;
  }, [currentReason, currentVote, isQuietDismissed]);

  if (currentVote === "down" && currentReason !== null) {
    return (
      <div
        ref={barRef}
        className="flex min-h-[44px] items-center justify-between gap-2 rounded-xl border border-surface-border bg-surface-elevated px-3 py-1.5"
        data-testid="card-rating-bar"
      >
        <span className="text-xs font-bold text-text-secondary" data-testid="card-down-thanks">
          Thanks.
        </span>
      </div>
    );
  }

  if (currentVote === "down" && !isQuietDismissed) {
    return (
      <div
        ref={barRef}
        className="flex flex-col gap-2 rounded-xl border border-surface-border bg-surface-elevated px-3 py-2"
        data-testid="card-rating-bar"
      >
        <span className="text-xs font-bold text-text-primary">Was this a good card?</span>
        <div className="grid grid-cols-2 gap-1.5" data-testid="card-down-reasons">
          {CARD_DOWN_REASONS.map((r) => (
            <button
              key={r.code}
              type="button"
              data-testid={`rate-card-down-reason-${r.code}`}
              onClick={() => handleReason(r.code)}
              className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-2.5 py-2 text-center text-xs font-bold leading-tight text-text-primary transition active:scale-95"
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
      ref={barRef}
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
              className={`min-h-[44px] min-w-[44px] rounded-lg border px-2.5 text-sm font-bold transition ${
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
