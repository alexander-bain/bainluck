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
 * The link holds the day, the answer tapped and, past card 1, which card it was. `tag` says which screen
 * it was sent from. `rival` is the board the two can share, where a finished game shows its name, answers
 * and score, so a screen that puts one on a link says so (`sharesBoard`).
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
  /** The link carries a board's code. The button then has `SharesBoardNote` under it. */
  sharesBoard?: boolean;
}

/** The words on every button that dares a friend with one card. */
export const DARE_LABEL = "Stump a friend on this one";

/** What the sender is told about a link with a board on it, right under the button that sends it. */
function SharesBoardNote() {
  return (
    <p className="mt-1 text-center text-xs leading-tight text-text-secondary" data-testid="shares-board-note">
      Once you finish, they can see your name and score. You&apos;ll see theirs if they keep score.
    </p>
  );
}

/**
 * A dare: one card, and for today's cards the board the two can end up on. An earlier day's link has no
 * board to offer, since the friend goes on to today's game from it. `versionTest` is the test of ad
 * visitors that counts the send, if one does.
 */
export function dareSending(
  pack: GamePack,
  { index, pick }: FriendQuestion,
  tag: string,
  isToday: boolean,
  versionTest?: string,
): Sending {
  const rival = isToday ? myRivalCode(pack.id) : null;
  const boardLeft = () => {
    if (rival) noteRivalSent(pack.id);
  };
  return {
    text: dareShareText(pack.cards[index]),
    url: questionShareUrl(pack, pick, tag, index, rival),
    sharesBoard: rival !== null,
    onLinkShown: boardLeft,
    onSent: (method) => {
      boardLeft();
      recordFunnelStep("G", "invite_sent", { flushImmediately: true });
      recordDailyFunnelStep("question_share", { roundKey: pack.id, ...(versionTest ? { versionTest } : { versionStep: null }) });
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

export function AskAFriend({ label = "Ask a friend this one", sharesBoard, ...sending }: Sending & { label?: string }) {
  const { state, send } = useSendToFriend(sending);
  return (
    <div data-testid="ask-a-friend">
      <button type="button" className={`${QUIET} w-full text-base`} onClick={send} data-testid="ask-a-friend-send">
        {state === "copied" ? "Copied. Now paste it to a friend" : label}
      </button>
      {sharesBoard && <SharesBoardNote />}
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
 * button grows past the other. With the phone's text set large the two no longer fit side by side, and
 * the button that goes on takes a line of its own.
 *
 * `inTest`: an ad's visitors see this row in a test that is running, so for them it stays as it was.
 */
export function SendRow({
  next,
  label = "Ask a friend",
  twoLines = false,
  inTest = false,
  sharesBoard,
  ...sending
}: Sending & { next: ReactNode; label?: string; twoLines?: boolean; inTest?: boolean }) {
  const { state, send } = useSendToFriend(sending);
  const sendWidth = inTest ? "w-[38%] shrink-0" : `grow ${twoLines ? "basis-32" : "basis-[38%]"}`;
  return (
    <>
      <PinnedNext className={`flex gap-2${inTest ? "" : " flex-wrap bg-surface-card"}`} testId="next-button-sticky">
        {/* It comes up where an answer was just tapped, so a double tap must not press it. */}
        <FirstMomentShield className={`flex ${sendWidth}`}>
          <button
            type="button"
            className={`${QUIET} min-h-[52px] w-full ${twoLines ? "!px-2" : "px-2"} text-sm leading-tight shadow-lg`}
            onClick={send}
            data-testid="send-row-button"
          >
            {state === "sent" ? "Sent" : state === "copied" ? "Copied. Paste it" : label}
          </button>
        </FirstMomentShield>
        {/* Nearly all of what the line has left over goes to this one. */}
        <div className={inTest ? "min-w-0 flex-1" : "flex-[999_1_0%]"}>{next}</div>
      </PinnedNext>
      {sharesBoard && <SharesBoardNote />}
      <div role="status" data-testid="send-row-status">
        {state === "failed" && <SharingBlocked url={sending.url} />}
      </div>
    </>
  );
}

/** Counts that an answer surprised this ad visitor, in both versions, so each has the same base. */
export function CountSurprise({ round, test }: { round: string; test?: string }) {
  useEffect(() => recordSurpriseForVersions(round, test), [round, test]);
  return null;
}

/**
 * Above the card a friend was sent: that there is a call to compare with, and what this is. Never which
 * call, on any link. Cards are mostly sent after a miss, so the pick would say what not to tap.
 */
export function FriendAsk({ card }: { card: PackCard }) {
  return (
    <div className="text-center" data-testid="friend-ask">
      <p className="text-lg font-black leading-tight text-text-primary">
        Your friend made a call on this one. What&apos;s yours?
      </p>
      <p className="mt-0.5 text-sm leading-tight text-text-primary">
        {isTap(card) ? "Tap your answer." : "Pick your chance."} It&apos;s a free daily guessing game.
      </p>
    </div>
  );
}

/** Letters of an answer that a cell of the strip has room for: three lines on most phones. The card under it has them all. */
const LONGEST_IN_CELL = 30;

/**
 * How the two did on the card one of them sent: this player's own mark and who won it on one row, and
 * the three answers side by side, or under each other where the phone's text is set large. The site's own
 * percentage follows its name, and takes the line under it where the two don't fit on one, so neither a
 * long answer nor a narrow phone can cut it off.
 */
export function FriendCompare({ card, mine, theirs, verdict }: { card: PackCard; mine: number; theirs: number; verdict: ReactNode }) {
  const named = card.kind === "versus" || card.kind === "leader" ? card.options[fullGuess(card)] : null;
  const ours = named ? named.short : cardAnswerLabel(card);
  const said = [guessLabel(card, mine), guessLabel(card, theirs)];
  // The smaller size when one of them is long or has a long word. All three are cut at the same letter, so
  // the same answer never looks longer in one cell than in another.
  const answer = `break-words font-black leading-tight ${[...said, ours].some((name) => name.length > 18 || /\S{10}/.test(name)) ? "text-xs" : "text-sm"}`;
  const inCell = (name: string) => (name.length > LONGEST_IN_CELL ? `${name.slice(0, LONGEST_IN_CELL).trimEnd()}…` : name);
  // No cell is narrower than its longest word, so the cells go under each other before a word breaks.
  const cell = "min-w-min max-w-full rounded-xl px-1 py-1.5";
  return (
    <div className="space-y-2">
      {/* Beside a slider's longer mark there is no room for the sentence, and it gets the line under it. */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <div className="max-w-full shrink-0">{verdict}</div>
        <p className="min-w-[min(9rem,100%)] flex-1 text-base font-black leading-tight text-text-primary" data-testid="friend-compare">
          {winnerLine(card, mine, theirs)}
        </p>
      </div>
      <dl className="flex flex-wrap gap-1.5 text-center" data-testid="friend-strip">
        {["You", "Your friend"].map((who, i) => (
          <div key={who} className={`${cell} flex-[1_1_4.7rem] bg-surface-elevated`}>
            <dt className="text-xs font-semibold leading-tight text-text-secondary-strong">{who}</dt>
            <dd className={`${answer} text-text-primary`}>{inCell(said[i])}</dd>
          </div>
        ))}
        <div className={`${cell} flex-[1.15_1_5.4rem] bg-text-primary text-white`}>
          <dt className="text-xs font-semibold leading-tight">
            Bain Luck{named && " "}
            {named && <span className="font-black tabular-nums">{named.percent}%</span>}
          </dt>
          <dd className={answer}>{inCell(ours)}</dd>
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
 * tapped, and it joins a board, so a double tap must not press it. The board is the one it came up with,
 * also when another tab opens another friend's link meanwhile.
 */
export function KeepScoreButton({
  board,
  left,
  onGo,
  testId,
}: {
  /** The day, and the code of the board that a tap joins. */
  board: { day: string; code: string };
  /** `cardsToGo`. None when they are past the first five, where there is nothing to count down to. */
  left: number;
  onGo: () => void;
  testId: string;
}) {
  const [{ day, code }] = useState(board);
  return (
    <FirstMomentShield>
      <button
        type="button"
        className={`${PRIMARY} shadow-lg`}
        onClick={() => {
          joinRivalBoard(day, code);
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
    <p className="text-center text-xs leading-tight text-text-secondary" data-testid="keep-score-note">
      You&apos;re on one board once you&apos;ve both finished all {pack.cards.length}.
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
