"use client";

// One question, sent to a friend and answered by them (#15273).

import { useState } from "react";

import { fullGuess, isTap } from "@/lib/guess/engine";
import { comparePicks, ONE_QUESTION_TAG, pickInWords, questionInWords } from "@/lib/guess/oneQuestion";
import type { GamePack, PackCard } from "@/lib/guess/types";
import { buildOutgoingShareUrl, shareContent } from "@/lib/share";

import { ManualChallengeLink } from "./BackTomorrowChecklist";
import { QUIET } from "./playStyles";

/**
 * The link holds the day, the answer tapped and, past card 1, which card it was. Nothing else about
 * the sender. `tag` says which screen it was sent from.
 */
export function questionShareUrl(pack: GamePack, pick: number, tag: string = ONE_QUESTION_TAG, index = 0): string {
  return buildOutgoingShareUrl({
    path: "/guess",
    surface: "game",
    contentType: "game",
    itemId: pack.id,
    params: { c: "invite", day: pack.id, ask: String(pick), ...(index > 0 ? { card: String(index + 1) } : {}), utm_content: tag },
  });
}

/** One tap opens the share sheet. Where there is none, it copies the message and the link. */
export function AskAFriend({
  text,
  url,
  label = "Ask a friend this one",
  onSent,
}: {
  text: string;
  url: string;
  label?: string;
  onSent: (method: "native_share" | "copy") => void;
}) {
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
  return (
    <div data-testid="ask-a-friend">
      <button type="button" className={`${QUIET} w-full text-base`} onClick={send} data-testid="ask-a-friend-send">
        {state === "copied" ? "Copied. Now paste it to a friend" : label}
      </button>
      <div role="status">
        {state === "sent" && <p className="mt-1 text-center text-sm font-semibold text-accent-success">Sent.</p>}
        {state === "failed" && (
          <>
            <p className="mt-1 text-sm text-text-primary">Sharing is blocked here.</p>
            <ManualChallengeLink url={url} />
          </>
        )}
      </div>
    </div>
  );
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
