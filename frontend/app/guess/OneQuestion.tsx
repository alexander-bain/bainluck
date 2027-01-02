"use client";

// One question, sent to a friend and answered by them (#15273).

import { useEffect, useState, type ReactNode } from "react";

import { recordFunnelStep } from "@/lib/funnelCount";
import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep, recordSurpriseForVersions } from "@/lib/guess/dailyFunnelAttribution";
import { cardAnswerLabel, fullGuess, guessLabel, isTap } from "@/lib/guess/engine";
import {
  comparePicks,
  dareShareText,
  ONE_QUESTION_TAG,
  pickInWords,
  questionInWords,
  winnerLine,
  type FriendQuestion,
} from "@/lib/guess/oneQuestion";
import { joinRivalBoard, myRivalCode, noteRivalSent } from "@/lib/guess/rivalBoard";
import type { GamePack, PackCard } from "@/lib/guess/types";
import { buildOutgoingShareUrl, shareContent } from "@/lib/share";

import { ManualChallengeLink } from "./BackTomorrowChecklist";
import { FirstMomentShield } from "./FirstMomentShield";
import { PinnedNext } from "./PinnedNext";
import { PRIMARY, QUIET } from "./playStyles";

/**
 * The link holds the day, the answer tapped and, past card 1, which card it was. Nothing else about
 * the sender. `tag` says which screen it was sent from, and `rival` the board the two can share.
 */
export function questionShareUrl(
  pack: GamePack,
  pick: number,
  tag: string = ONE_QUESTION_TAG,
  index = 0,
  rival: string | null = null,
): string {
  return buildOutgoingShareUrl({
    path: "/guess",
    surface: "game",
    contentType: "game",
    itemId: pack.id,
    params: {
      c: "invite",
      day: pack.id,
      ask: String(pick),
      ...(index > 0 ? { card: String(index + 1) } : {}),
      ...(rival ? { rival } : {}),
      utm_content: tag,
    },
  });
}

interface Sending {
  text: string;
  url: string;
  onSent: (method: "native_share" | "copy") => void;
}

/** The words on every button that dares a friend with one card. */
export const DARE_LABEL = "Stump a friend on this one";

/**
 * A dare: one card, the player's own pick, and for today's cards the board the two can end up on. An
 * earlier day's link has no board to offer, since the friend goes on to today's game from it.
 */
export function dareSending(pack: GamePack, { index, pick }: FriendQuestion, tag: string, isToday: boolean): Sending {
  const rival = isToday ? myRivalCode(pack.id) : null;
  return {
    text: dareShareText(pack.cards[index], pick),
    url: questionShareUrl(pack, pick, tag, index, rival),
    onSent: (method) => {
      if (rival) noteRivalSent(pack.id);
      recordFunnelStep("G", "invite_sent", { flushImmediately: true });
      recordDailyFunnelStep("question_share", { roundKey: pack.id, versionStep: null });
      trackGuessLinkShare({
        guess_day: pack.id,
        share_method: method,
        share_surface: "one_question",
        has_group: false,
        is_legacy_pack: false,
      });
    },
  };
}

/** One tap opens the share sheet. Where there is none, it copies the message and the link. */
function useSendToFriend({ text, url, onSent }: Sending) {
  const [state, setState] = useState<"" | "sent" | "copied" | "failed">("");
  const send = async () => {
    setState("");
    try {
      const method = await shareContent({ title: "Oddly Fun", text, url, clipboardText: `${text}\n${url}` }, navigator);
      if (method === null) {
        setState("failed");
        return;
      }
      setState(method === "native" ? "sent" : "copied");
      onSent(method === "native" ? "native_share" : "copy");
    } catch (error) {
      // Closing the share sheet is not a share and not a failure.
      if (!(error instanceof Error && error.name === "AbortError")) setState("failed");
    }
  };
  return { state, send };
}

function SharingBlocked({ url }: { url: string }) {
  return (
    <>
      <p className="mt-1 text-sm text-text-primary">Sharing is blocked here.</p>
      <ManualChallengeLink url={url} />
    </>
  );
}

export function AskAFriend({ label = "Ask a friend this one", ...sending }: Sending & { label?: string }) {
  const { state, send } = useSendToFriend(sending);
  return (
    <div data-testid="ask-a-friend">
      <button type="button" className={`${QUIET} w-full text-base`} onClick={send} data-testid="ask-a-friend-send">
        {state === "copied" ? "Copied. Now paste it to a friend" : label}
      </button>
      <div role="status">
        {state === "sent" && <p className="mt-1 text-center text-sm font-semibold text-accent-success">Sent.</p>}
        {state === "failed" && <SharingBlocked url={sending.url} />}
      </div>
    </div>
  );
}

/**
 * The same send, right after an answer that surprised the player, or after an ad's own question. It
 * shares the pinned row with the button that goes on, so it adds no height and moves nothing on the
 * way to card 5. A longer label is as wide as its words on two lines, on any phone, so neither
 * button grows past the other.
 */
export function SendRow({
  next,
  label = "Ask a friend",
  twoLines = false,
  ...sending
}: Sending & { next: ReactNode; label?: string; twoLines?: boolean }) {
  const { state, send } = useSendToFriend(sending);
  return (
    <>
      <PinnedNext className="flex gap-2" testId="next-button-sticky">
        {/* It comes up where an answer was just tapped, so a double tap must not press it. */}
        <FirstMomentShield className={`flex ${twoLines ? "w-32" : "w-[38%]"} shrink-0`}>
          <button
            type="button"
            className={`${QUIET} min-h-[52px] w-full ${twoLines ? "!px-2" : "px-2"} text-sm leading-tight shadow-lg`}
            onClick={send}
            data-testid="send-row-button"
          >
            {state === "sent" ? "Sent" : state === "copied" ? "Copied. Paste it" : label}
          </button>
        </FirstMomentShield>
        <div className="min-w-0 flex-1">{next}</div>
      </PinnedNext>
      <div role="status" data-testid="send-row-status">
        {state === "failed" && <SharingBlocked url={sending.url} />}
      </div>
    </>
  );
}

/** Counts that an answer surprised this ad visitor, in both versions, so each has the same base. */
export function CountSurprise({ round }: { round: string }) {
  useEffect(() => recordSurpriseForVersions(round), [round]);
  return null;
}

/** Above the card a friend was sent: who said what, and what this is. */
export function FriendAsk({ card, pick }: { card: PackCard; pick: number }) {
  return (
    <div className="text-center" data-testid="friend-ask">
      <p className="text-lg font-black leading-tight text-text-primary">
        Your friend said {pickInWords(card, pick)} What do you think?
      </p>
      <p className="mt-0.5 text-sm leading-tight text-text-primary">
        {isTap(card) ? "Tap your answer." : "Pick your chance."} It&apos;s a free daily guessing game.
      </p>
    </div>
  );
}

/**
 * How the two did on the card one of them sent: who won it, and the three answers side by side. The
 * site's own percentage keeps a line to itself, so a long name can never cut it off.
 */
export function FriendCompare({ card, mine, theirs }: { card: PackCard; mine: number; theirs: number }) {
  const named = card.kind === "versus" || card.kind === "leader" ? card.options[fullGuess(card)] : null;
  return (
    <div className="space-y-2">
      <p className="text-center text-lg font-black leading-tight text-text-primary" data-testid="friend-compare">
        {winnerLine(card, mine, theirs)}
      </p>
      <dl className="grid grid-cols-3 gap-1.5 text-center" data-testid="friend-strip">
        {[
          { who: "You", said: guessLabel(card, mine) },
          { who: "Your friend", said: guessLabel(card, theirs) },
        ].map(({ who, said }) => (
          <div key={who} className="min-w-0 rounded-xl bg-surface-elevated px-1.5 py-1.5">
            <dt className="text-xs font-semibold leading-tight text-text-secondary">{who}</dt>
            <dd className="line-clamp-2 break-words text-sm font-black leading-tight text-text-primary">{said}</dd>
          </div>
        ))}
        <div className="min-w-0 rounded-xl bg-text-primary px-1.5 py-1.5 text-white">
          <dt className="text-xs font-semibold leading-tight">Bain Luck</dt>
          <dd className="text-sm font-black leading-tight">
            {named && <span className="block truncate">{named.short}</span>}
            <span className="block tabular-nums">{named ? `${named.percent}%` : cardAnswerLabel(card)}</span>
          </dd>
        </div>
      </dl>
    </div>
  );
}

/** Cards left in the five a friend goes on to. The one they were sent counts when it is one of them. */
function cardsToGo(pack: GamePack, index: number): number {
  return index < pack.perRound ? pack.perRound - 1 : pack.perRound;
}

/**
 * Goes on to the game with the score kept between the two. It comes up where an answer was just
 * tapped, and it joins a board, so a double tap must not press it.
 */
export function KeepScoreButton({
  pack,
  index,
  onGo,
  testId,
}: {
  pack: GamePack;
  index: number;
  onGo: () => void;
  testId: string;
}) {
  return (
    <FirstMomentShield>
      <button
        type="button"
        className={`${PRIMARY} shadow-lg`}
        onClick={() => {
          joinRivalBoard(pack.id);
          onGo();
        }}
        data-testid={testId}
        data-keeps-score="yes"
      >
        Keep score across {cardsToGo(pack, index)} more cards
      </button>
    </FirstMomentShield>
  );
}

/** Under that button: what keeping score leads to. */
export function KeepScoreNote({ pack }: { pack: GamePack }) {
  return (
    <p className="-mt-1 text-center text-sm leading-tight text-text-secondary" data-testid="keep-score-note">
      Finish all {pack.cards.length} and you both land on one board.
    </p>
  );
}

/**
 * For a friend who had already answered this question before they opened the link. Their game stays
 * where they left it, and this sits above it.
 */
export function AlreadyAnswered({ card, mine, theirs }: { card: PackCard; mine: number; theirs: number }) {
  return (
    <div
      className="mx-auto mb-4 max-w-md rounded-3xl border-2 border-surface-border bg-surface-card p-4 text-center"
      role="status"
      data-testid="friend-already-answered"
    >
      <p className="text-sm font-semibold text-text-primary">{questionInWords(card)}</p>
      <p className="mt-1 text-sm text-text-primary">
        Your friend said {pickInWords(card, theirs)} You said {pickInWords(card, mine)}
      </p>
      <p className="mt-1 text-base font-black text-text-primary">{comparePicks(mine, theirs, fullGuess(card), card)}</p>
    </div>
  );
}
