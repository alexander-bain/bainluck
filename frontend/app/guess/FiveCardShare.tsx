"use client";

// One of the five cards for a friend, picked for the player so that sending it is one tap (#15273).
// The other four wait behind a small button.

import { useState } from "react";

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { dailyFunnelStepCounted, recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { FIVE_CARD_BAR_TAG, FIVE_CARD_OTHER_TAG, fiveCardInvite, INVITE_TEST, INVITE_VERSIONS, type Invite } from "@/lib/guess/fiveCardInvite";
import { cardToSend } from "@/lib/guess/surprise";
import type { GamePack } from "@/lib/guess/types";
import { AFTER_FIVE_TEST, countedVersion, versionOf } from "@/lib/guess/versions";
import { recordFunnelStep } from "@/lib/funnelCount";

import { AskAFriend, questionShareUrl } from "./OneQuestion";
import { QUIET } from "./playStyles";
import { TextAFriend } from "./TextAFriend";

/** The words above the button. A picked card has to show on every phone, so its line does too. */
const LINE: Record<Invite["look"], (offered: boolean) => string> = {
  card: () =>
    "text-center text-sm font-semibold leading-snug text-text-primary [@media(max-height:599px)]:line-clamp-2",
  // The message as it will look in Messages. Its two-line limit is on the words inside: on the
  // bubble itself, the top of a third line shows in the padding.
  text: () =>
    "w-fit max-w-[90%] self-end rounded-2xl rounded-br-sm bg-kit-accent px-3 py-1.5 text-sm leading-snug text-white [@media(max-height:599px)]:py-0",
  challenge: (offered) =>
    `text-center text-sm font-semibold leading-snug text-text-primary line-clamp-1 [@media(max-height:599px)]:line-clamp-2 ${
      offered ? "[@media(max-height:599px)]:hidden" : ""
    }`,
};

export function FiveCardShare({
  pack,
  guesses,
  right,
  isToday,
  isLegacyPack,
  fromBar = false,
}: {
  pack: GamePack;
  guesses: readonly (number | null)[];
  /** How many of the five they got. */
  right: number;
  isToday: boolean;
  isLegacyPack: boolean;
  /** Opened from the bar above card 6. That visit isn't in the test of the three ways to ask. */
  fromBar?: boolean;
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

  // A new tab shows version a without having drawn it, so its friends must not be counted for a.
  // The same goes for the bar, which a link with `?look=b` shows to a visit that isn't counted.
  const inTest = fromBar ? countedVersion(AFTER_FIVE_TEST, pack.id) === "b" : countedVersion(INVITE_TEST, pack.id) !== null;
  const tag = !inTest ? FIVE_CARD_OTHER_TAG : fromBar ? FIVE_CARD_BAR_TAG : invite.tag;
  const url = questionShareUrl(pack, pick, tag, index);
  const sent = (method: "native_share" | "copy" | "text_message") => {
    recordFunnelStep("G", "invite_sent", { flushImmediately: true });
    if (isToday && dailyFunnelStepCounted("five_card_result", pack.id)) {
      recordDailyFunnelStep("five_card_share", { roundKey: pack.id });
    }
    trackGuessLinkShare({
      guess_day: pack.id,
      share_method: method,
      share_surface: "step_end",
      has_group: false,
      is_legacy_pack: isLegacyPack,
    });
  };

  return (
    <div className="flex flex-col gap-1.5" data-testid="five-card-ask">
      {/*
       * On a short phone everything above the button is two lines high at most, whatever the card's
       * name: a third puts the button under the privacy banner.
       */}
      {invite.look === "challenge" && (
        <div
          className={`flex h-9 items-center justify-center gap-4 text-base font-semibold text-text-primary ${
            picked === null ? "" : "[@media(max-height:599px)]:hidden"
          }`}
          data-testid="five-card-challenge"
        >
          <span>
            You <span className="text-2xl font-black">{right}</span>
          </span>
          <span className="text-sm text-text-secondary">vs</span>
          <span>
            Friend <span className="text-2xl font-black">?</span>
          </span>
        </div>
      )}
      <p className={LINE[invite.look](picked === null)} data-testid="five-card-ask-line">
        {invite.look === "text" ? <span className="line-clamp-2">{invite.line}</span> : invite.line}
        {invite.extra && <span className="[@media(max-height:599px)]:hidden"> {invite.extra}</span>}
      </p>
      {invite.look === "text" ? (
        <TextAFriend
          key={card.id}
          otherLabel={invite.button}
          text={invite.message}
          url={url}
          onSent={sent}
        />
      ) : (
        <AskAFriend key={card.id} label={invite.button} text={invite.message} url={url} onSent={sent} />
      )}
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
