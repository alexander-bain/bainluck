"use client";

// A nudge for an ad visitor who is still looking at their first card (#15273, ruling 915). Half of
// them get it: after a wait with no tap, the two answers swell a little in turn and "Tap your guess"
// shows. The other half keep the card as it is. Both are counted when the wait is over, so the two
// can also be compared among the people who were still there: how many `nudge_due` then answered
// (`card_1_waited`, in `lib/guess/versions.ts`).
//
// Easy to undo: take the `drawVersion` call out of `GuessPageClient.tsx`.

import { useEffect, useState } from "react";

import { hasTwoAnswers } from "@/lib/guess/engine";
import { recordNudgeDueForVersions } from "@/lib/guess/dailyFunnelAttribution";
import { cardOneNudge } from "@/lib/guess/versions";

import type { Daily } from "./useDailyGame";

/**
 * Long enough to read the question first. Of the ad visitors who answered card 1 (December 29), half
 * took more than 12.6 seconds and three in four more than 9.
 */
export const NUDGE_AFTER_MS = 8_000;

/** Whether to nudge now. `waiting` is true while this visitor's first card is up with no answer. */
export function useNudge(round: string, waiting: boolean): boolean {
  const version = waiting ? cardOneNudge(round) : null;
  const [due, setDue] = useState(false);
  useEffect(() => {
    if (version === null) return;
    const over = () => {
      // Someone who has left for another app is nudged when they are back.
      if (document.visibilityState === "hidden") {
        document.addEventListener("visibilitychange", over, { once: true });
        return;
      }
      recordNudgeDueForVersions(round);
      setDue(true);
    };
    const timer = setTimeout(over, NUDGE_AFTER_MS);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", over);
      setDue(false);
    };
  }, [round, version]);
  return due && version === "b";
}

/** The same for the day's own card 1, where a tap is the answer. */
export function useCardOneNudge(daily: Daily): boolean {
  const { adGame, answersInOneTap, card, friendPick, game, pack } = daily;
  const waiting = adGame && friendPick === null && game.phase === "play" && game.index === 0 && answersInOneTap && hasTwoAnswers(card);
  return useNudge(pack.id, waiting);
}

/** The class that moves the first or the second answer. It does nothing where less motion is asked for. */
export const nudgeClass = (nudged: boolean, second: boolean): string =>
  nudged ? ` answer-nudge${second ? " answer-nudge-second" : ""}` : "";
