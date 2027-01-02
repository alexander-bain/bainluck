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
  /** Nothing could be sent or copied, so the link is on screen to copy by hand. */
  onLinkShown?: () => void;
}

/** The words on every button that dares a friend with one card. */
export const DARE_LABEL = "Stump a friend on this one";

/**
 * A dare: one card, the player's own pick, and for today's cards the board the two can end up on. An
 * earlier day's link has no board to offer, since the friend goes on to today's game from it.
 */
export function dareSending(pack: GamePack, { index, pick }: FriendQuestion, tag: string, isToday: boolean): Sending {
  const rival = isToday ? myRivalCode(pack.id) : null;
  const boardLeft = () => {
    if (rival) noteRivalSent(pack.id);
  };
  return {
    text: dareShareText(pack.cards[index], pick),
    url: questionShareUrl(pack, pick, tag, index, rival),
    onLinkShown: boardLeft,
    onSent: (method) => {
      boardLeft();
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
function useSendToFriend({ text, url, onSent, onLinkShown }: Sending) {
  const [state, setState] = useState<"" | "sent" | "copied" | "failed">("");
  const showLink = () => {
    setState("failed");
    onLinkShown?.();
  };
  const send = async () => {
    setState("");
    try {
      const method = await shareContent({ title: "Oddly Fun", text, url, clipboardText: `${text}\n${url}` }, navigator);
      if (method === null) {
        showLink();
        return;
      }
      setState(method === "native" ? "sent" : "copied");
      onSent(method === "native" ? "native_share" : "copy");
    } catch (error) {
      // Closing the share sheet is not a share and not a failure.
      if (!(error instanceof Error && error.name === "AbortError")) showLink();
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
 * How the two did on the card one of them sent: this player's own mark and who won it on one row, and
 * the three answers side by side. The site's own percentage sits on the line with its name, so a long
 * answer under it can never cut it off.
 */
export function FriendCompare({ card, mine, theirs, verdict }: { card: PackCard; mine: number; theirs: number; verdict: ReactNode }) {
  const named = card.kind === "versus" || card.kind === "leader" ? card.options[fullGuess(card)] : null;
  const ours = named ? named.short : cardAnswerLabel(card);
  const said = [guessLabel(card, mine), guessLabel(card, theirs)];
  // Two lines hold the names a day has, the longer ones in the smaller size.
  const answer = `line-clamp-2 break-words font-black leading-tight ${[...said, ours].some((name) => name.length > 18) ? "text-xs" : "text-sm"}`;
  return (
    <div className="space-y-2">
      {/* Beside a slider's longer mark there is no room for the sentence, and it gets the line under it. */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <div className="shrink-0">{verdict}</div>
        <p className="min-w-[9rem] flex-1 text-base font-black leading-tight text-text-primary" data-testid="friend-compare">
          {winnerLine(card, mine, theirs)}
        </p>
      </div>
      <dl className="grid grid-cols-[1fr_1fr_1.15fr] gap-1.5 text-center" data-testid="friend-strip">
        {["You", "Your friend"].map((who, i) => (
          <div key={who} className="min-w-0 rounded-xl bg-surface-elevated px-1 py-1.5">
            <dt className="text-xs font-semibold leading-tight text-text-secondary">{who}</dt>
            <dd className={`${answer} text-text-primary`}>{said[i]}</dd>
          </div>
        ))}
        <div className="min-w-0 rounded-xl bg-text-primary px-1 py-1.5 text-white">
          <dt className="text-xs font-semibold leading-tight">
            <span className="whitespace-nowrap">Bain Luck</span>
            {named && <span className="whitespace-nowrap font-black tabular-nums"> {named.percent}%</span>}
          </dt>
          <dd className={answer}>{ours}</dd>
        </div>
      </dl>
    </div>
  );
}

/** How many of the first five this player has still to answer, from their game and what they answered on friends' links. */
export function cardsToGo(pack: GamePack, guesses: readonly (number | null)[], kept: readonly FriendQuestion[]): number {
  return pack.cards
    .slice(0, pack.perRound)
    .filter((_, i) => typeof guesses[i] !== "number" && !kept.some((answer) => answer.index === i)).length;
}

/**
 * Goes on to the game with the score kept between the two. It comes up where an answer was just
 * tapped, and it joins a board, so a double tap must not press it.
 */
export function KeepScoreButton({
  pack,
  left,
  onGo,
  testId,
}: {
  pack: GamePack;
  /** `cardsToGo`. None when they are past the first five, where there is nothing to count down to. */
  left: number;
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
        {left === 0 ? "Keep score with your friend" : `Keep score across ${left} more ${left === 1 ? "card" : "cards"}`}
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
