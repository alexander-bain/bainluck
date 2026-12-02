import { trackEvent } from "@/lib/analytics/core";
import type {
  GuessBoardOpenParams,
  GuessDailyPromptParams,
  GuessGameFinishParams,
  GuessGameStartParams,
  GuessLinkShareParams,
  GuessStepCardAnswerParams,
} from "@/lib/analytics/types";

export function trackGuessGameStart(params: GuessGameStartParams): void {
  trackEvent("guess_game_start", params);
}

export function trackGuessStepCardAnswer(params: GuessStepCardAnswerParams): void {
  trackEvent("guess_card_answer", params);
}

export function trackGuessGameFinish(params: GuessGameFinishParams): void {
  trackEvent("guess_game_finish", params);
}

export function trackGuessBoardOpen(params: GuessBoardOpenParams): void {
  trackEvent("guess_board_open", params);
}

export function trackGuessLinkShare(params: GuessLinkShareParams): void {
  trackEvent("guess_link_share", params);
}

export function trackGuessDailyPrompt(params: GuessDailyPromptParams): void {
  trackEvent("guess_daily_prompt", params);
}
