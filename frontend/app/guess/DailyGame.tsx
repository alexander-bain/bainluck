"use client";

// GUESS THE CHANCE — the Daily itself. See `page.tsx` for what the page is and
// is not. Every rule (scoring, the line after a card, the chance of winning, the
// link) lives in `lib/guess/` and is tested there.
//
// THREE STEPS, EASIEST FIRST (430: A). Five taps (above or below 50%, which is
// more likely), then five picks out of four, then five sliders. Each step is
// scored on its own as well as in the total, each can be sent on its own, and
// the time a player takes is shown beside the score and never added to it.
//
// Where things are:
//   • what the game knows and does (saving, boards, account) → useDailyGame.ts
//   • a name before the first card, Start and Carry on      → DailyHome.tsx
//   • a card, its answer and the five faces for the line     → DailyCard.tsx
//   • how each step went                                     → DailyStepEnd.tsx
//   • who won, the charts, the group against Pure Luck       → DailyResults.tsx
//   • the board above every card, and the charts             → DailyBoard.tsx
//   • the board of everybody that day                        → PublicBoardPanel.tsx
//   • a line about whoever was farthest or dead on           → lib/guess/roast.ts

import { dailyCard } from "./DailyCard";
import { dailyHome } from "./DailyHome";
import { dailyResults } from "./DailyResults";
import { dailyStepEnd } from "./DailyStepEnd";
import { useCardOneNudge } from "./useCardOneNudge";
import { useCloverFirst } from "./useCloverFirst";
import { useAdAnswersInView, useAdReloadCarryOn } from "./useAdVisitorFit";
import { type DailyGameProps, useDailyGame } from "./useDailyGame";

export default function DailyGame(props: DailyGameProps) {
  const daily = useDailyGame(props);
  const { phase } = daily.game;
  // For a visitor from a paid ad only (#15273): see `useAdVisitorFit.ts`.
  const carryingOn = useAdReloadCarryOn(daily, props.startedFromAd === true);
  useAdAnswersInView(daily);
  const nudged = useCardOneNudge(daily);
  const cloverPick = useCloverFirst(daily);

  if (daily.autoStartFromDoor && !daily.hydrated) {
    return null;
  }
  // A reloaded ad link goes back to its card, not to a screen with a Carry on button.
  if (carryingOn || daily.openingOnAdResult) {
    return null;
  }

  // Each screen is called, not mounted as a component of its own. A card and its answer
  // share a board and fifteen marks, and this way React keeps those on the page between them.
  if (phase === "home") return dailyHome(daily);
  if (phase === "play" || phase === "reveal") return dailyCard(daily, nudged, cloverPick);
  if (phase === "round") return dailyStepEnd(daily);
  return dailyResults(daily);
}
