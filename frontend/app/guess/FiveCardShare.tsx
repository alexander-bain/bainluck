"use client";

// One of the five cards for a friend, picked for the player so that sending it is one tap (#15273).
// The other four wait behind a small button.

import { useState } from "react";

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { fiveCardInvite, INVITE_TEST, INVITE_VERSIONS } from "@/lib/guess/fiveCardInvite";
import { cardToSend } from "@/lib/guess/surprise";
import type { GamePack } from "@/lib/guess/types";
import { versionOf } from "@/lib/guess/versions";
import { recordFunnelStep } from "@/lib/funnelCount";

import { AskAFriend, questionShareUrl } from "./OneQuestion";
import { QUIET } from "./playStyles";

export function FiveCardShare({
  pack,
  guesses,
  right,
  isToday,
  isLegacyPack,
}: {
  pack: GamePack;
  guesses: readonly (number | null)[];
  /** How many of the five they got. */
  right: number;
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
  // Three ways to ask run at the same time.
  const version = versionOf(INVITE_TEST, INVITE_VERSIONS, pack.id);
  const invite = fiveCardInvite({ version, card, pick, index, offered, right, cards: pack.perRound });

  return (
    <div className="space-y-1.5" data-testid="five-card-ask">
      <p className="text-center text-sm font-semibold leading-snug text-text-primary" data-testid="five-card-ask-line">
        {invite.line}
        {/* The card's name can take two lines, and a short phone has no room for a third. */}
        <span className="[@media(max-height:599px)]:hidden"> {invite.extra}</span>
      </p>
      <AskAFriend
        key={card.id}
        label={invite.button}
        text={invite.message}
        url={questionShareUrl(pack, pick, invite.tag, index)}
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
