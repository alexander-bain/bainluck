// Rotating post-result check-in for `/guess` (471: A, #12619 Item 2, #15585).
// One tap per day, always skippable, counted in analytics with the day and
// remembered only in this browser (no new server storage).

export type DailyCheckInTopic = "length" | "difficulty" | "notify_channel";

export interface DailyCheckInOption {
  value: string;
  label: string;
}

export interface DailyCheckInSpec {
  topic: DailyCheckInTopic;
  prompt: string;
  options: readonly DailyCheckInOption[];
}

export type DailyCheckInState =
  | { status: "open" }
  | { status: "answered"; answer: string }
  | { status: "skipped" };

export type NotifyChannelState =
  | { status: "open" }
  | { status: "answered"; answer: string; day?: string; appCounted?: boolean };

export const DAILY_CHECK_INS: readonly DailyCheckInSpec[] = [
  {
    topic: "length",
    prompt: "How long did today's set feel?",
    options: [
      { value: "too_short", label: "Too short" },
      { value: "about_right", label: "About right" },
      { value: "too_long", label: "Too long" },
    ],
  },
  {
    topic: "difficulty",
    prompt: "How hard was today's set?",
    options: [
      { value: "too_easy", label: "Too easy" },
      { value: "about_right", label: "About right" },
      { value: "too_hard", label: "Too hard" },
    ],
  },
  {
    topic: "notify_channel",
    prompt: "How should we tell you when tomorrow's game is ready?",
    options: [
      { value: "app_notification", label: "App notification" },
      { value: "email", label: "Email" },
      { value: "dont", label: "Don't" },
    ],
  },
];

const CHECK_IN_SLOT_PREFIX = "bainluck_guess_checkin_v1:";
const NOTIFY_CHANNEL_ANSWERED_KEY = "bainluck_guess_notify_channel_answered_v1";
const NOTIFY_CHANNEL_STATE_KEY = "bainluck_guess_notify_channel_state_v1";
export const COME_BACK_NO_THANKS_HIDE_DAYS = 3;
const DAY_ID_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

export const NOTIFY_CHANNEL_SPEC: DailyCheckInSpec = DAILY_CHECK_INS[2];

function parseEpochDay(packId: string): number | null {
  const m = DAY_ID_RE.exec(packId.trim());
  if (!m) return null;
  return Math.floor(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 86_400_000);
}

function dayRotationIndex(packId: string): number {
  const epochDay = parseEpochDay(packId);
  if (epochDay !== null) {
    return ((epochDay % DAILY_CHECK_INS.length) + DAILY_CHECK_INS.length) % DAILY_CHECK_INS.length;
  }
  let sum = 0;
  for (let i = 0; i < packId.length; i += 1) {
    sum += packId.charCodeAt(i);
  }
  return sum % DAILY_CHECK_INS.length;
}

export function dailyCheckInForPack(packId: string): DailyCheckInSpec {
  return DAILY_CHECK_INS[dayRotationIndex(packId)];
}

/**
 * #15642 Slice 3: notification-channel choices moved into the unified
 * "Tomorrow's game, on your phone." ask, so the bottom one-tap slot rotates
 * only over daily set feedback questions (`length` / `difficulty`).
 */
export function dailyQuestionForPack(packId: string): DailyCheckInSpec {
  const epochDay = parseEpochDay(packId);
  if (epochDay !== null) {
    return DAILY_CHECK_INS[((epochDay % 2) + 2) % 2];
  }
  let sum = 0;
  for (let i = 0; i < packId.length; i += 1) {
    sum += packId.charCodeAt(i);
  }
  return DAILY_CHECK_INS[sum % 2];
}

/**
 * Ruling 790 (B): "No thanks" hides the come-back ask for the rest of that
 * day and the next two days; on the third day it shows again as if unanswered.
 */
export function isComeBackAskHiddenForPack(state: NotifyChannelState, packId: string): boolean {
  if (state.status !== "answered" || state.answer !== "dont" || !state.day) {
    return false;
  }
  const dismissedDay = parseEpochDay(state.day);
  const currentDay = parseEpochDay(packId);
  if (dismissedDay !== null && currentDay !== null) {
    const elapsedDays = currentDay - dismissedDay;
    return elapsedDays >= 0 && elapsedDays < COME_BACK_NO_THANKS_HIDE_DAYS;
  }
  return state.day === packId;
}

export function effectiveComeBackAskAnswer(state: NotifyChannelState, packId: string): string | null {
  if (state.status !== "answered") return null;
  if (state.answer === "dont") {
    return isComeBackAskHiddenForPack(state, packId) ? "dont" : null;
  }
  return state.answer;
}

export function loadNotifyChannelState(): NotifyChannelState {
  if (typeof window === "undefined") return { status: "open" };
  try {
    const raw = window.localStorage.getItem(NOTIFY_CHANNEL_STATE_KEY);
    if (!raw) return { status: "open" };
    const parsed = JSON.parse(raw) as { status?: unknown; answer?: unknown; day?: unknown; appCounted?: unknown };
    if (
      parsed.status === "answered" &&
      typeof parsed.answer === "string" &&
      NOTIFY_CHANNEL_SPEC.options.some((o) => o.value === parsed.answer)
    ) {
      const day = typeof parsed.day === "string" && parsed.day.trim() ? parsed.day.trim() : undefined;
      const appCounted = parsed.appCounted === true ? true : undefined;
      return {
        status: "answered",
        answer: parsed.answer,
        ...(day ? { day } : {}),
        ...(appCounted ? { appCounted } : {}),
      };
    }
    return { status: "open" };
  } catch {
    return { status: "open" };
  }
}

export function saveNotifyChannelState(state: {
  status: "answered";
  answer: string;
  day: string;
  appCounted?: boolean;
}): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(NOTIFY_CHANNEL_STATE_KEY, JSON.stringify(state));
    markNotifyChannelCheckInAnswered();
  } catch {
    // Browser storage is best-effort; never block the results view.
  }
}

export function hasAnsweredNotifyChannelCheckIn(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(NOTIFY_CHANNEL_ANSWERED_KEY) === "1";
  } catch {
    return false;
  }
}

export function markNotifyChannelCheckInAnswered(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(NOTIFY_CHANNEL_ANSWERED_KEY, "1");
  } catch {
    // Browser storage is best-effort; never block the results view.
  }
}

/**
 * #15585 / #15589: ask the notification-channel question first for any browser
 * that has not answered or skipped it; keep that same question pinned on reloads
 * of that pack day, then resume the calendar rotation afterward.
 */
export function dailyCheckInForBrowser(packId: string): DailyCheckInSpec {
  const notifySpec = DAILY_CHECK_INS[2];
  if (typeof window !== "undefined") {
    try {
      const raw = window.localStorage.getItem(`${CHECK_IN_SLOT_PREFIX}${packId}`);
      if (raw) {
        const parsed = JSON.parse(raw) as { topic?: unknown };
        if (parsed.topic === notifySpec.topic) {
          return notifySpec;
        }
      }
    } catch {
      // Ignore storage errors and fall through safely.
    }
    if (!hasAnsweredNotifyChannelCheckIn()) {
      return notifySpec;
    }
  }
  return dailyCheckInForPack(packId);
}

export function dailyCheckInPrompt(spec: DailyCheckInSpec, isToday = true): string {
  if (isToday) return spec.prompt;
  if (spec.topic === "length") return "How long did this game feel?";
  if (spec.topic === "difficulty") return "How hard was this game?";
  return spec.prompt;
}

export function loadDailyCheckInState(
  packId: string,
  spec: DailyCheckInSpec = dailyCheckInForPack(packId),
): DailyCheckInState {
  try {
    const raw = window.localStorage.getItem(`${CHECK_IN_SLOT_PREFIX}${packId}`);
    if (!raw) return { status: "open" };
    const parsed = JSON.parse(raw) as { topic?: unknown; status?: unknown; answer?: unknown };
    if (parsed.topic !== spec.topic) return { status: "open" };
    if (parsed.status === "skipped") return { status: "skipped" };
    if (
      parsed.status === "answered" &&
      typeof parsed.answer === "string" &&
      spec.options.some((o) => o.value === parsed.answer)
    ) {
      return { status: "answered", answer: parsed.answer };
    }
    return { status: "open" };
  } catch {
    return { status: "open" };
  }
}

export function saveDailyCheckInState(
  packId: string,
  spec: DailyCheckInSpec,
  state: Exclude<DailyCheckInState, { status: "open" }>,
): void {
  try {
    window.localStorage.setItem(
      `${CHECK_IN_SLOT_PREFIX}${packId}`,
      JSON.stringify({ topic: spec.topic, ...state }),
    );
    if (spec.topic === "notify_channel" && (state.status === "answered" || state.status === "skipped")) {
      markNotifyChannelCheckInAnswered();
    }
  } catch {
    // Browser storage is best-effort; never block the results view.
  }
}
