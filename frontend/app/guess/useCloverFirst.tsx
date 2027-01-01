"use client";

// The clover picks first (#15273, ruling 915). Nearly half of the ad visitors are gone within eight
// seconds of card 1 coming up, before the nudge can reach them, and no look of the card has changed
// that. So for half of them something happens at once: the clover they came to beat makes its pick
// beside the two answers and asks for theirs. The pick is the one that Pure Luck's score has always
// counted on this card. It is drawn at random, so it gives nothing away.
//
// Easy to undo: take the `drawVersion` call out of `GuessPageClient.tsx`.

import { useEffect, useState } from "react";

import { coinGuess, guessLabel, hasTwoAnswers } from "@/lib/guess/engine";
import type { SideCard, VersusCard } from "@/lib/guess/types";
import { cloverFirst } from "@/lib/guess/versions";

import PureLuckFace from "./PureLuckFace";
import type { Daily } from "./useDailyGame";

/** Long enough to be seen picking, and over well before the question is read. */
export const CLOVER_PICKS_AFTER_MS = 1_200;

export interface CloverPick {
  /** What stands for its pick on the answer itself. Null while it is picking. */
  mark: string | null;
  /** The same in words, for someone who listens to the page. */
  said: string | null;
}

/** The sign on the answer it picked. Two answers with one sign are told apart by their place. */
export function cloverMark(card: SideCard | VersusCard, guess: number): string {
  if (card.kind === "side") return guess === 1 ? "⬆️" : "⬇️";
  const [top, bottom] = card.options;
  if (top.emoji !== bottom.emoji) return card.options[guess].emoji;
  return guess === 0 ? "the top one" : "the bottom one";
}

/** The clover's pick on an ad visitor's own card 1, while it waits for their answer. Null for everyone else. */
export function useCloverFirst(daily: Daily): CloverPick | null {
  const { adGame, answersInOneTap, card, coinOn, friendPick, game, pack, pickedInAd } = daily;
  const up =
    adGame && friendPick === null && !pickedInAd && coinOn && game.phase === "play" && game.index === 0 &&
    answersInOneTap && hasTwoAnswers(card) && cloverFirst(pack.id) === "b";
  const [picked, setPicked] = useState(false);
  useEffect(() => {
    if (!up) return;
    const timer = setTimeout(() => setPicked(true), CLOVER_PICKS_AFTER_MS);
    return () => {
      clearTimeout(timer);
      setPicked(false);
    };
  }, [up, pack.id]);
  if (!up || !hasTwoAnswers(card)) return null;
  const guess = coinGuess(pack, 0);
  return picked
    ? { mark: cloverMark(card, guess), said: `Pure Luck picked: ${guessLabel(card, guess)}. Your turn.` }
    : { mark: null, said: null };
}

/** The clover and its words, in the place between the answers. */
export function CloverPicks({ pick }: { pick: CloverPick }) {
  return (
    <>
      <PureLuckFace pose={pick.mark === null ? "picking" : "idle"} size={22} className={pick.mark === null ? "clover-picks" : ""} />
      <span data-testid="clover-words">{pick.mark === null ? "Picking…" : `I picked ${pick.mark}. You?`}</span>
    </>
  );
}
