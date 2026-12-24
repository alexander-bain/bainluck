import { trackEvent } from "@/lib/analytics/core";
import { recordFunnelStep, type FunnelStep } from "@/lib/funnelCount";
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

// #15588 (779): `trackEvent` drops an event unless the person said yes to
// analytics, so a tap that a decision waits on is counted here as well, for
// everyone: one more on that step's daily total, once per browser, with no id
// and nothing about the person.

type GuessDoor = GuessStartDoorTapParams["door"];

/** Where a door to another game was tapped: the start page, or "More to play" on the results. */
export type GuessDoorSurface = "start" | "more_ways";

const DOOR_STEPS: Record<GuessDoorSurface, Partial<Record<GuessDoor, FunnelStep>>> = {
  start: {
    today: "start_door_today",
    // "Today's game, together" opens today's game too.
    together: "start_door_today",
    rodeo: "start_door_rodeo",
    showdown: "start_door_showdown",
  },
  more_ways: {
    rodeo: "more_ways_door_rodeo",
    showdown: "more_ways_door_showdown",
  },
};

/** The two one-tap check-ins, by topic and answer. "Too short" is `shorter`, "Too easy" is `easier`. */
const CHECK_IN_STEPS: Partial<Record<GuessDailyPromptParams["prompt_topic"], Record<string, FunnelStep>>> = {
  length: {
    too_short: "check_in_length_shorter",
    about_right: "check_in_length_right",
    too_long: "check_in_length_longer",
  },
  difficulty: {
    too_easy: "check_in_difficulty_easier",
    about_right: "check_in_difficulty_right",
    too_hard: "check_in_difficulty_harder",
  },
};

function countForEveryone(step: FunnelStep | undefined): void {
  if (step) recordFunnelStep("G", step);
}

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
  countForEveryone("board_open");
}

export function trackGuessLinkShare(params: GuessLinkShareParams): void {
  trackEvent("guess_link_share", params);
}

export function trackGuessDailyPrompt(params: GuessDailyPromptParams): void {
  trackEvent("guess_daily_prompt", params);
  countForEveryone(CHECK_IN_STEPS[params.prompt_topic]?.[params.prompt_answer]);
}

export function trackGuessGetAppTap(params: GuessGetAppTapParams): void {
  trackEvent("guess_get_app_tap", params);
}

export function trackGuessResultsTap(params: GuessResultsTapParams): void {
  trackEvent("guess_results_tap", params);
}

export function trackGuessStartDoorTap(params: GuessStartDoorTapParams, surface: GuessDoorSurface = "start"): void {
  trackEvent("guess_start_door_tap", params);
  countForEveryone(DOOR_STEPS[surface][params.door]);
}

export function trackGuessSignInGateShown(params: GuessSignInGateShownParams): void {
  trackEvent("guess_sign_in_gate_shown", params);
}

export function trackGuessSignInGateTap(params: GuessSignInGateTapParams): void {
  trackEvent("guess_sign_in_gate_tap", params);
  if (params.action === "apple") countForEveryone("sign_in_gate_apple");
  if (params.action === "google") countForEveryone("sign_in_gate_google");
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
  countForEveryone("showdown_start");
}

export function trackGuessShowdownFinish(params: GuessShowdownFinishParams): void {
  trackEvent("guess_showdown_finish", params);
  countForEveryone("showdown_finish");
}
