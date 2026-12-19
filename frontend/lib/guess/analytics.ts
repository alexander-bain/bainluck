import { trackEvent } from "@/lib/analytics/core";
import type {
  GuessBoardOpenParams,
  GuessDailyPromptParams,
  GuessGameFinishParams,
  GuessGameStartParams,
  GuessGetAppTapParams,
  GuessLinkShareParams,
  GuessResultsTapParams,
  GuessRodeoCardLockParams,
  GuessRodeoRunEndParams,
  GuessRodeoStartOverParams,
  GuessShowdownFinishParams,
  GuessShowdownStartParams,
  GuessSignInGateShownParams,
  GuessSignInGateTapParams,
  GuessStartDoorTapParams,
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

export function trackGuessGetAppTap(params: GuessGetAppTapParams): void {
  trackEvent("guess_get_app_tap", params);
}

export function trackGuessResultsTap(params: GuessResultsTapParams): void {
  trackEvent("guess_results_tap", params);
}

export function trackGuessStartDoorTap(params: GuessStartDoorTapParams): void {
  trackEvent("guess_start_door_tap", params);
}

export function trackGuessSignInGateShown(params: GuessSignInGateShownParams): void {
  trackEvent("guess_sign_in_gate_shown", params);
}

export function trackGuessSignInGateTap(params: GuessSignInGateTapParams): void {
  trackEvent("guess_sign_in_gate_tap", params);
}

export function trackGuessRodeoCardLock(params: GuessRodeoCardLockParams): void {
  trackEvent("guess_rodeo_card_lock", params);
}

export function trackGuessRodeoRunEnd(params: GuessRodeoRunEndParams): void {
  trackEvent("guess_rodeo_run_end", params);
}

export function trackGuessRodeoStartOver(params: GuessRodeoStartOverParams): void {
  trackEvent("guess_rodeo_start_over", params);
}

export function trackGuessShowdownStart(params: GuessShowdownStartParams): void {
  trackEvent("guess_showdown_start", params);
}

export function trackGuessShowdownFinish(params: GuessShowdownFinishParams): void {
  trackEvent("guess_showdown_finish", params);
}
