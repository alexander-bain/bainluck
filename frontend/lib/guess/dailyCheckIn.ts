// Rotating post-result check-in for `/guess` (471: A, #12619 Item 2).
// One tap per day, always skippable, counted in analytics with the day and
// remembered only in this browser (no new server storage).

export type DailyCheckInTopic = "length" | "difficulty" | "reminder";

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
    topic: "reminder",
    prompt: "Would a reminder for tomorrow’s set be useful?",
    options: [
      { value: "yes", label: "Yes" },
      { value: "no", label: "No" },
    ],
  },
];

const CHECK_IN_SLOT_PREFIX = "bainluck_guess_checkin_v1:";
const DAY_ID_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

function dayRotationIndex(packId: string): number {
  const m = DAY_ID_RE.exec(packId.trim());
  if (m) {
    const epochDay = Math.floor(
      Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 86_400_000,
    );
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
  } catch {
    // Browser storage is best-effort; never block the results view.
  }
}
