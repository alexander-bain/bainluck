"use client";

// One of the five cards for a friend, picked for the player so that sending it is one tap (#15273).
// The other four wait behind a small button.

import { useState } from "react";

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { FIVE_CARD_SURPRISE_TAG, questionShareText } from "@/lib/guess/oneQuestion";
import { cardToSend } from "@/lib/guess/surprise";
import type { GamePack } from "@/lib/guess/types";
import { recordFunnelStep } from "@/lib/funnelCount";

import { AskAFriend, questionShareUrl } from "./OneQuestion";
import { QUIET } from "./playStyles";

const LEAD_IN = { miss: "Your biggest miss", close: "The closest call" } as const;

export function FiveCardShare({
  pack,
  guesses,
  isToday,
  isLegacyPack,
}: {
  pack: GamePack;
  guesses: readonly (number | null)[];
  isToday: boolean;
  isLegacyPack: boolean;
}) {
  const [picked, setPicked] = useState<number | null>(null);
  const [choosing, setChoosing] = useState(false);
  const offered = cardToSend(pack, guesses);
  if (offered === null) return null;

  const index = picked ?? offered.index;
  const card = pack.cards[index];
  const pick = guesses[index] ?? null;
  if (pick === null) return null;
  const leadIn = index === offered.index ? LEAD_IN[offered.why] : `Card ${index + 1}`;

  return (
    <div className="space-y-1.5" data-testid="five-card-ask">
      {/* Two lines at most on a short phone, whatever the card's name: a third puts the button under the privacy banner. */}
      <p
        className="text-center text-sm font-semibold leading-snug text-text-primary [@media(max-height:599px)]:line-clamp-2"
        data-testid="five-card-ask-line"
      >
        {leadIn}: {card.short.trim().replace(/[.?!]+$/, "")}.
        <span className="[@media(max-height:599px)]:hidden"> Would a friend get it?</span>
      </p>
      <AskAFriend
        key={card.id}
        label="Ask a friend that one"
        text={questionShareText(card, pick)}
        url={questionShareUrl(pack, pick, FIVE_CARD_SURPRISE_TAG, index)}
        onSent={(method) => {
          recordFunnelStep("G", "invite_sent", { flushImmediately: true });
          if (isToday) recordDailyFunnelStep("five_card_share", { roundKey: pack.id });
          trackGuessLinkShare({
            guess_day: pack.id,
            share_method: method,
            share_surface: "step_end",
            has_group: false,
            is_legacy_pack: isLegacyPack,
          });
        }}
      />
      <button
        type="button"
        className="mx-auto flex min-h-11 items-center px-3 text-sm font-semibold text-text-primary underline"
        aria-expanded={choosing}
        onClick={() => setChoosing((open) => !open)}
        data-testid="five-card-other"
      >
        Pick a different card
      </button>
      {choosing && (
        <ul className="space-y-1.5" data-testid="five-card-others">
          {pack.cards.slice(0, pack.perRound).map((other, i) =>
            i === index || (guesses[i] ?? null) === null ? null : (
              <li key={other.id}>
                <button
                  type="button"
                  className={`${QUIET} w-full py-2 text-left`}
                  onClick={() => {
                    setPicked(i);
                    setChoosing(false);
                  }}
                  data-testid={`five-card-other-${i + 1}`}
                >
                  {i + 1}. {other.short}
                </button>
              </li>
            ),
          )}
        </ul>
      )}
    </div>
  );
}
