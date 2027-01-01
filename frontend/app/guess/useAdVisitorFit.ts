"use client";

// Two things only a visitor from a paid ad gets (#15273, rulings 915 and 916). Each is easy to
// undo: take the call out of `DailyGame.tsx`.
//
//  1. THE ANSWERS ARE ON SCREEN WHEN A CARD COMES UP, from card 2 on. On a short phone the board, the marks and
//     the card's words fill the screen and the answers sit under the bars at the bottom. For an
//     ad visitor a tap is the answer, so the page moves just far enough to show them. The same
//     goes for the slider on the last five cards, and for the button under the five-card
//     score. The card's own words never leave the screen for it, and neither does the box on
//     card 2 that says there is no betting here (ruling 912): where that box and both answers
//     do not fit together, the box stays and the answers show in part. What is above them can
//     go under the board: on a short phone that is the fifteen marks. (`lib/guess/keepInView.ts`)
//
//  2. A RELOAD GOES BACK TO THE CARD. Reloading the ad's link in the middle of a game used to
//     show "Your game is waiting on this phone" and a Carry on button. In-app browsers reload
//     pages on their own, so that screen stood between an ad visitor and their card.

import { useEffect, useLayoutEffect, useRef } from "react";

import { isTap } from "@/lib/guess/engine";
import { scrollToShowOnPage } from "@/lib/guess/keepInView";

import type { Daily } from "./useDailyGame";

const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

const CARD = '[data-testid="card"]';
/** The card's own words. The two small labels over them may go under the board; these never do. */
const PROMPT = `${CARD} [data-testid="prompt"]`;
/**
 * What the page never moves off the screen: the box over card 2 that says there is no betting
 * here (ruling 912), the five-card score in its bar over card 6, and the card's words.
 */
const STAYS = `[data-testid="card1-intro-box"], [data-testid="five-card-bar"], ${PROMPT}`;

/** What has to be reachable on the screen now up, and what must stay above it. Null: leave the page be. */
export function adScreenToFit(daily: Pick<Daily, "adGame" | "adFiveCards" | "game" | "card" | "promisedBots">): {
  key: string;
  targets: string;
  anchor: string;
} | null {
  const { adGame, adFiveCards, game, card, promisedBots } = daily;
  if (!adGame || game.here.length !== 1) return null;
  // Card 1 is left as it arrives: it is the screen the ad opens on, with its own lines above it.
  if (game.phase === "play" && game.index > 0) {
    const targets = isTap(card) ? `${CARD} [data-testid^="tap-"]` : `${CARD} [data-testid="guess-number-slider"]`;
    return { key: `play:${game.index}:${game.turn}`, targets, anchor: STAYS };
  }
  if (game.phase === "round" && adFiveCards) {
    return {
      // The bots an ad promised are named right under the button. Their names can arrive after the score
      // does, and take more lines than what they replace, so the page is measured again with them.
      key: promisedBots.length > 0 ? "five:bots" : "five",
      targets: '[data-testid="round-button"], [data-testid="five-card-bots"]',
      anchor: '[data-testid="five-card-score"]',
    };
  }
  return null;
}

/** Moves the page, before it is painted, so an ad visitor's answers can be tapped. Once per screen, and again when the bots' names arrive. */
export function useAdAnswersInView(daily: Daily): void {
  const fit = adScreenToFit(daily);
  const key = fit?.key ?? null;
  const targets = fit?.targets ?? "";
  const anchor = fit?.anchor ?? "";
  useBeforePaint(() => {
    if (!key || typeof window === "undefined") return;
    const by = scrollToShowOnPage(document, window.innerHeight, targets, anchor);
    if (by > 0) window.scrollBy({ top: by, left: 0, behavior: "instant" as ScrollBehavior });
  }, [key, targets, anchor]);
}

/** True while a reloaded ad link is on its way back to the card it was on. */
export function adGameToCarryOn(
  daily: Pick<Daily, "hydrated" | "game" | "saved" | "packChanged">,
  startedFromAd: boolean,
): boolean {
  const { saved } = daily;
  return Boolean(
    startedFromAd &&
      daily.hydrated &&
      daily.game.phase === "home" &&
      !daily.packChanged &&
      saved &&
      saved.betCheckBeforeCardTwo === true &&
      !saved.packChanged &&
      saved.here.length === 1 &&
      (saved.phase === "play" || saved.phase === "reveal" || saved.phase === "round"),
  );
}

/**
 * Carries an ad visitor's own unfinished game on after a reload of the ad's link, once.
 * Returns true while that is about to happen, so the screen with the Carry on button is never drawn.
 */
export function useAdReloadCarryOn(daily: Daily, startedFromAd: boolean): boolean {
  const due = adGameToCarryOn(daily, startedFromAd);
  const done = useRef(false);
  const { carryOn } = daily;
  useEffect(() => {
    if (!due || done.current) return;
    done.current = true;
    carryOn();
  }, [due, carryOn]);
  return due && !done.current;
}
