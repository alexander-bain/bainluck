import { API_URL } from "./api";
import { normalizeContainerHref } from "./collections";

export type ReminderStorySlotCode = "of1" | "of2" | "of3";

export type ReminderAnswerKind = "level" | "leader" | "group" | "game" | "move";

export interface ReminderGroupRow {
  label: string;
  percent?: string | number | null;
  market_id?: number | string | null;
  event_id?: number | string | null;
  outcome_id?: number | string | null;
  observed_at?: string | null;
}

export interface ReminderGameSide {
  name: string;
  percent?: string | number | null;
  score?: number | string | null;
}

export interface ReminderMoveReading {
  date_label: string;
  percent: string | number;
  observed_at?: string | null;
}

export interface ReminderEditionSlot {
  slot: ReminderStorySlotCode;
  kind: ReminderAnswerKind;
  route: string;
  prompt_line?: string | null;
  dated_answer: string;
  observed_label: string;
  observed_at?: string | null;
  rows?: ReminderGroupRow[] | null;
  away?: ReminderGameSide | null;
  home?: ReminderGameSide | null;
  draw_percent?: string | number | null;
  move_from?: ReminderMoveReading | null;
  move_to?: ReminderMoveReading | null;
  move_points?: number | string | null;
  move_direction?: "rose" | "fell" | string | null;
}

export interface ReminderEditionResponse {
  day: string;
  slots: ReminderEditionSlot[] | Partial<Record<ReminderStorySlotCode, ReminderEditionSlot>>;
}

const VALID_STORY_SLOTS = new Set<ReminderStorySlotCode>(["of1", "of2", "of3"]);
const ISO_DAY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Parse `?c=of1|of2|of3&day=YYYY-MM-DD` (with `utm_campaign` fallback for `c`).
 * Rejects `ofgame`, unknown slots, and invalid date strings.
 */
export function parseReminderStoryParams(
  search: string,
): { slot: ReminderStorySlotCode; day: string } | null {
  if (!search || typeof search !== "string") return null;
  const query = search.startsWith("?") ? search.slice(1) : search;
  if (!query) return null;

  let params: URLSearchParams;
  try {
    params = new URLSearchParams(query);
  } catch {
    return null;
  }

  const rawCode = (params.get("c") ?? params.get("utm_campaign") ?? "").trim();
  if (!VALID_STORY_SLOTS.has(rawCode as ReminderStorySlotCode)) {
    return null;
  }

  const rawDay = (params.get("day") ?? "").trim();
  if (!ISO_DAY_PATTERN.test(rawDay)) {
    return null;
  }

  return {
    slot: rawCode as ReminderStorySlotCode,
    day: rawDay,
  };
}

/**
 * Normalize a destination route to a lowercase pathname without origin,
 * query string, hash, or trailing slash (preserving "/").
 */
export function normalizeStoryRoute(route: string): string {
  if (!route || typeof route !== "string") return "";
  const trimmed = route.trim();
  if (!trimmed) return "";

  let pathname = trimmed;
  if (/^https?:\/\//i.test(pathname)) {
    try {
      pathname = new URL(pathname).pathname;
    } catch {
      return "";
    }
  }

  const withoutHash = pathname.split("#")[0] ?? "";
  const withoutQuery = withoutHash.split("?")[0] ?? "";
  const withLeading = withoutQuery.startsWith("/") ? withoutQuery : `/${withoutQuery}`;
  const collapsed = withLeading.replace(/\/+$/, "") || "/";
  return normalizeContainerHref(collapsed.toLowerCase());
}

function findEditionSlot(
  slots: ReminderEditionResponse["slots"] | undefined | null,
  slotCode: ReminderStorySlotCode,
): ReminderEditionSlot | null {
  if (!slots) return null;
  if (Array.isArray(slots)) {
    const match = slots.find((entry) => entry && entry.slot === slotCode);
    return match ?? null;
  }
  if (typeof slots === "object") {
    const candidate = slots[slotCode];
    return candidate && candidate.slot === slotCode ? candidate : null;
  }
  return null;
}

/**
 * Resolve a public reminder edition slot only when day, slot, and exact
 * destination route match and required dated answer text is present.
 */
export function resolveReminderSlotForRoute(
  edition: ReminderEditionResponse | null,
  params: { slot: ReminderStorySlotCode; day: string; pathname: string },
): ReminderEditionSlot | null {
  if (!edition || typeof edition !== "object") return null;
  if (edition.day !== params.day) return null;

  const entry = findEditionSlot(edition.slots, params.slot);
  if (!entry || entry.slot !== params.slot) return null;

  const expectedRoute = normalizeStoryRoute(params.pathname);
  const slotRoute = normalizeStoryRoute(entry.route);
  if (!expectedRoute || !slotRoute || slotRoute !== expectedRoute) {
    return null;
  }

  if (typeof entry.dated_answer !== "string" || entry.dated_answer.trim().length === 0) {
    return null;
  }
  if (typeof entry.observed_label !== "string" || entry.observed_label.trim().length === 0) {
    return null;
  }

  return entry;
}

/**
 * Fetch the public saved reminder edition for a Pacific calendar day.
 * Returns null silently on 404, non-OK responses, aborts, or invalid JSON.
 */
export async function fetchReminderEdition(
  day: string,
  signal?: AbortSignal,
): Promise<ReminderEditionResponse | null> {
  if (!ISO_DAY_PATTERN.test(day)) return null;
  if (typeof fetch !== "function") return null;

  try {
    const response = await fetch(
      `${API_URL}/api/guess/reminder-edition/${encodeURIComponent(day)}`,
      {
        credentials: "omit",
        signal,
      },
    );
    if (!response.ok) return null;
    const payload = (await response.json()) as unknown;
    if (!payload || typeof payload !== "object") return null;
    const candidate = payload as Partial<ReminderEditionResponse>;
    if (typeof candidate.day !== "string" || !candidate.slots) {
      return null;
    }
    return candidate as ReminderEditionResponse;
  } catch {
    return null;
  }
}
