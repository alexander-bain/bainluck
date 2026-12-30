/**
 * Anonymous aggregate new-person funnel counter client (#14566, Rulings 608: A, 617: A).
 *
 * Intentionally isolated from `@/lib/analytics` and `gtag`:
 * - Sends ONLY closed `{ step, door, day_pt, app_version, campaign, count }` increments.
 * - Never sends account IDs, device IDs, session IDs, IP headers, cookies,
 *   card IDs, or guesses (`credentials: "omit"`).
 * - Parses `?c=<name>` (falling back to `utm_campaign`) against the closed
 *   campaign set (`family`, `friends`, `post1`, `post2`, `test`, `invite`,
 *   `m01`..`m40`, else `"none"`).
 * - Persists the first valid campaign beside the first-open day so later
 *   return visits without a query campaign stay attributed (#15210).
 * - Coalesces in-session increments and flushes at step boundaries and unload.
 * - Computes `opened_next_day` / `opened_within_week` locally from the
 *   first-open Pacific calendar date stored on device (`569: A`).
 */

import type { AccountPitchMoment } from "./accountPitchMoments";

export type FunnelDoor = "G" | "S" | "E";
export type WebFunnelDoor = "G" | "E";

export const FUNNEL_CAMPAIGNS = [
  "family",
  "friends",
  "post1",
  "post2",
  "test",
  "invite",
  "m01", "m02", "m03", "m04", "m05", "m06", "m07", "m08", "m09", "m10",
  "m11", "m12", "m13", "m14", "m15", "m16", "m17", "m18", "m19", "m20",
  "m21", "m22", "m23", "m24", "m25", "m26", "m27", "m28", "m29", "m30",
  "m31", "m32", "m33", "m34", "m35", "m36", "m37", "m38", "m39", "m40",
  "none",
] as const;

export type FunnelCampaign = (typeof FUNNEL_CAMPAIGNS)[number];

const ALLOWED_FUNNEL_CAMPAIGNS = new Set<string>(FUNNEL_CAMPAIGNS);

export const FUNNEL_STEPS = [
  "arrived",
  "first_card_answered",
  "easy_finished",
  "all_fifteen_finished",
  "market_tap_through",
  "first_follow",
  "reminder_yes",
  "reminder_no",
  "account_yes",
  "account_no",
  "bet_check_yes",
  "bet_check_no",
  "get_app_tap",
  "tell_app",
  "tell_email",
  "tell_none",
  "invite_sent",
  "opened_next_day",
  "opened_within_week",
  "d1_easy_finished",
  "d1_all_fifteen_finished",
  "d1_back_yes",
  "d1_back_maybe",
  "d1_back_no",
  "d1_reminder_yes",
  "d1_invite_sent",
  "d1_first_follow",
  "d1_account_yes",
  "back_after_easy_finished",
  "back_after_all_fifteen_finished",
  "back_after_back_yes",
  "back_after_back_maybe",
  "back_after_back_no",
  "back_after_reminder_yes",
  "back_after_invite_sent",
  "back_after_first_follow",
  "back_after_account_yes",
  "start_door_today",
  "start_door_rodeo",
  "start_door_showdown",
  "more_ways_door_rodeo",
  "more_ways_door_showdown",
  "sign_in_gate_apple",
  "sign_in_gate_google",
  "board_open",
  "showdown_start",
  "showdown_finish",
  "check_in_length_shorter",
  "check_in_length_right",
  "check_in_length_longer",
  "check_in_difficulty_easier",
  "check_in_difficulty_right",
  "check_in_difficulty_harder",
  "account_yes_first_pin",
  "account_yes_first_guess_finish",
  "account_yes_discover_like",
  "account_yes_my_stuff",
  "account_no_first_pin",
  "account_no_first_guess_finish",
  "account_no_discover_like",
  "account_no_my_stuff",
] as const;

export type FunnelStep = (typeof FUNNEL_STEPS)[number];

export const FIRST_DAY_FACTS = [
  "easy_finished",
  "all_fifteen_finished",
  "back_yes",
  "back_maybe",
  "back_no",
  "reminder_yes",
  "invite_sent",
  "first_follow",
  "account_yes",
] as const;

export type FirstDayFactKey = (typeof FIRST_DAY_FACTS)[number];

const ALLOWED_FIRST_DAY_FACTS = new Set<string>(FIRST_DAY_FACTS);
const STEP_TO_FIRST_DAY_FACT = new Set<string>([
  "easy_finished",
  "all_fifteen_finished",
  "reminder_yes",
  "invite_sent",
  "first_follow",
  "account_yes",
]);

export interface FunnelCountPayloadItem {
  step: FunnelStep;
  door: WebFunnelDoor;
  day_pt: string;
  app_version: string;
  campaign: FunnelCampaign;
  count: 1;
}

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const WEB_APP_VERSION = "web";
export const FIRST_OPEN_PREFIX = "bl_608a_first_open_day_pt";
const D1_FACTS_STORE = "bl_608a_d1_facts_G";
const RETURN_BUCKETS_PREFIX = "bl_608a_sent_return_buckets";
const FIRST_FOLLOW_FLAG = "bl_608a_first_follow_sent";
const STEP_SENT_PREFIX = "bl_608a_step_sent";
const SESSION_CAMPAIGN_KEY = "bl_617a_campaign";
const FIRST_CAMPAIGN_KEY = "bl_617a_first_campaign";

const pendingCounts = new Map<string, FunnelCountPayloadItem>();
const queuedStepFlags = new Set<string>();
const confirmedStepFlags = new Set<string>();
let flushTimer: ReturnType<typeof setTimeout> | null = null;
let lifecycleBound = false;

function isWebFunnelDoor(door: unknown): door is WebFunnelDoor {
  return door === "G" || door === "E";
}

export function parseFunnelCampaign(raw: string | null | undefined): FunnelCampaign {
  if (typeof raw !== "string") return "none";
  const cleaned = raw.trim().toLowerCase();
  if (ALLOWED_FUNNEL_CAMPAIGNS.has(cleaned)) {
    return cleaned as FunnelCampaign;
  }
  return "none";
}

export function resolveWebFunnelCampaign(override?: string | null): FunnelCampaign {
  if (override !== undefined) {
    return parseFunnelCampaign(override);
  }
  if (typeof window === "undefined") return "none";
  const params = new URLSearchParams(window.location.search || "");
  const explicitCampaign = params.get("c");
  const campaign = parseFunnelCampaign(
    explicitCampaign !== null ? explicitCampaign : params.get("utm_campaign"),
  );
  if (explicitCampaign !== null || campaign !== "none") {
    try {
      if (campaign === "none") {
        window.sessionStorage?.removeItem(SESSION_CAMPAIGN_KEY);
      } else {
        window.sessionStorage?.setItem(SESSION_CAMPAIGN_KEY, campaign);
      }
    } catch {
      // A URL campaign still counts when the browser restricts session storage.
    }
    if (campaign !== "none") {
      try {
        const existingFirst = parseFunnelCampaign(window.localStorage?.getItem(FIRST_CAMPAIGN_KEY));
        if (existingFirst === "none") {
          window.localStorage?.setItem(FIRST_CAMPAIGN_KEY, campaign);
        }
      } catch {
        // Ignore restricted localStorage environments.
      }
    }
    return campaign;
  }
  // Unknown utm_campaign values, such as game, fall back to session or first campaign.
  try {
    const sessionCampaign = parseFunnelCampaign(window.sessionStorage?.getItem(SESSION_CAMPAIGN_KEY));
    if (sessionCampaign !== "none") {
      return sessionCampaign;
    }
  } catch {
    // Fall through to localStorage first campaign when sessionStorage is restricted.
  }
  try {
    return parseFunnelCampaign(window.localStorage?.getItem(FIRST_CAMPAIGN_KEY));
  } catch {
    return "none";
  }
}

export function pacificTodayString(now: Date = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/Los_Angeles",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
    const y = parts.find((p) => p.type === "year")?.value ?? "";
    const m = parts.find((p) => p.type === "month")?.value ?? "";
    const d = parts.find((p) => p.type === "day")?.value ?? "";
    if (/^\d{4}$/.test(y) && /^\d{2}$/.test(m) && /^\d{2}$/.test(d)) {
      return `${y}-${m}-${d}`;
    }
  } catch {
    // Fallback below when Intl fails in stripped environments.
  }
  return now.toISOString().slice(0, 10);
}

export function diffPacificDays(earlierDay: string, currentDay: string): number | null {
  const m1 = /^(\d{4})-(\d{2})-(\d{2})$/.exec(earlierDay);
  const m2 = /^(\d{4})-(\d{2})-(\d{2})$/.exec(currentDay);
  if (!m1 || !m2) return null;
  const t1 = Date.UTC(Number(m1[1]), Number(m1[2]) - 1, Number(m1[3]));
  const t2 = Date.UTC(Number(m2[1]), Number(m2[2]) - 1, Number(m2[3]));
  return Math.round((t2 - t1) / 86_400_000);
}

function bindLifecycleFlush(): void {
  if (lifecycleBound || typeof window === "undefined") return;
  lifecycleBound = true;
  window.addEventListener("pagehide", () => {
    void flushFunnelCounts();
  });
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") {
        void flushFunnelCounts();
      }
    });
  }
}

function extractStepNames(raw: unknown): Set<string> {
  const out = new Set<string>();
  if (!Array.isArray(raw)) return out;
  for (const entry of raw) {
    if (typeof entry === "string" && entry) {
      out.add(entry);
    } else if (entry && typeof entry === "object" && typeof (entry as { step?: unknown }).step === "string") {
      const name = (entry as { step: string }).step;
      if (name) out.add(name);
    }
  }
  return out;
}

function markStepAccepted(item: FunnelCountPayloadItem): void {
  const stepFlagKey = `${STEP_SENT_PREFIX}_${item.door}_${item.step}`;
  confirmedStepFlags.add(stepFlagKey);
  try {
    window.localStorage?.setItem(stepFlagKey, "1");
    if (item.step === "first_follow") {
      window.localStorage?.setItem(FIRST_FOLLOW_FLAG, "1");
    }
  } catch {
    // Continue using confirmed in-memory set when storage is unavailable.
  }
}

export async function flushFunnelCounts(): Promise<void> {
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  if (pendingCounts.size === 0 || typeof fetch !== "function") return;

  const entries = Array.from(pendingCounts.entries()).slice(0, FUNNEL_STEPS.length);
  for (const [key] of entries) {
    pendingCounts.delete(key);
  }
  const items = entries.map(([, item]) => item);

  const body =
    items.length === 1
      ? JSON.stringify(items[0])
      : JSON.stringify({ items });

  try {
    const res = await fetch(`${API_URL}/api/funnel/count`, {
      method: "POST",
      credentials: "omit",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body,
    });
    if (!res || !res.ok) return;

    let payload: Record<string, unknown> | null = null;
    try {
      if (typeof res.json === "function") {
        const parsed = await res.json();
        if (parsed && typeof parsed === "object") {
          payload = parsed as Record<string, unknown>;
        }
      }
    } catch {
      // An empty 200/202 body still means the server accepted the request.
    }

    const refused = new Set<string>([
      ...extractStepNames(payload?.refused),
      ...extractStepNames(payload?.refused_steps),
      ...extractStepNames(payload?.rejected),
    ]);
    const explicitAccepted = Array.isArray(payload?.accepted_steps)
      ? extractStepNames(payload?.accepted_steps)
      : Array.isArray(payload?.accepted)
        ? extractStepNames(payload?.accepted)
        : null;
    if (
      payload &&
      typeof payload.accepted === "number" &&
      payload.accepted === 0 &&
      items.length > 0 &&
      refused.size === 0 &&
      !explicitAccepted
    ) {
      return;
    }

    for (const item of items) {
      if (refused.has(item.step)) continue;
      if (explicitAccepted && !explicitAccepted.has(item.step)) continue;
      markStepAccepted(item);
    }
  } catch {
    // Anonymous counter posts fail open and never disturb reader UX.
  } finally {
    for (const item of items) {
      queuedStepFlags.delete(`${STEP_SENT_PREFIX}_${item.door}_${item.step}`);
    }
  }
}

export function recordFunnelStep(
  door: WebFunnelDoor,
  step: FunnelStep,
  opts?: { flushImmediately?: boolean; now?: Date; campaign?: string | null },
): boolean {
  if (typeof window === "undefined" || !isWebFunnelDoor(door)) return false;

  const stepFlagKey = `${STEP_SENT_PREFIX}_${door}_${step}`;
  if (confirmedStepFlags.has(stepFlagKey)) return false;
  try {
    if (window.localStorage?.getItem(stepFlagKey) === "1") {
      confirmedStepFlags.add(stepFlagKey);
      return false;
    }
  } catch {
    // Continue using in-memory confirmed set when storage is unavailable.
  }
  if (queuedStepFlags.has(stepFlagKey)) return false;
  queuedStepFlags.add(stepFlagKey);

  bindLifecycleFlush();

  const day_pt = pacificTodayString(opts?.now);
  const campaign = resolveWebFunnelCampaign(opts?.campaign);
  const key = `${door}|${step}|${campaign}`;
  if (!pendingCounts.has(key)) {
    pendingCounts.set(key, {
      step,
      door,
      day_pt,
      app_version: WEB_APP_VERSION,
      campaign,
      count: 1,
    });
  }

  if (door === "G" && STEP_TO_FIRST_DAY_FACT.has(step)) {
    recordGuessFirstDayFact(step as FirstDayFactKey, opts);
  }

  if (opts?.flushImmediately) {
    void flushFunnelCounts();
    return true;
  }

  if (flushTimer === null && !(typeof process !== "undefined" && process.env?.JEST_WORKER_ID)) {
    flushTimer = setTimeout(() => {
      void flushFunnelCounts();
    }, 800);
  }
  return true;
}

function readStoredFirstDayFacts(): { dayPt: string; facts: FirstDayFactKey[] } | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(D1_FACTS_STORE);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { dayPt?: unknown; facts?: unknown };
    if (typeof parsed?.dayPt !== "string" || !Array.isArray(parsed.facts)) return null;
    const facts = parsed.facts.filter(
      (f): f is FirstDayFactKey => typeof f === "string" && ALLOWED_FIRST_DAY_FACTS.has(f),
    );
    return { dayPt: parsed.dayPt, facts };
  } catch {
    return null;
  }
}

export function recordGuessFirstDayFact(
  fact: FirstDayFactKey,
  opts?: { flushImmediately?: boolean; now?: Date; campaign?: string | null },
): boolean {
  if (typeof window === "undefined" || !ALLOWED_FIRST_DAY_FACTS.has(fact)) return false;
  const todayPt = pacificTodayString(opts?.now);
  const openStore = `${FIRST_OPEN_PREFIX}_G`;
  let firstOpenDay: string | null = null;
  try {
    firstOpenDay = window.localStorage?.getItem(openStore) ?? null;
    if (!firstOpenDay) {
      firstOpenDay = todayPt;
      window.localStorage?.setItem(openStore, todayPt);
    }
  } catch {
    firstOpenDay = todayPt;
  }
  if (firstOpenDay !== todayPt) {
    return false;
  }
  try {
    const existing = readStoredFirstDayFacts();
    const facts: FirstDayFactKey[] =
      existing && existing.dayPt === todayPt ? [...existing.facts] : [];
    if (!facts.includes(fact)) {
      facts.push(fact);
      window.localStorage?.setItem(
        D1_FACTS_STORE,
        JSON.stringify({ dayPt: todayPt, facts }),
      );
    }
  } catch {
    // Continue emitting d1_* even if storage write is unavailable.
  }
  return recordFunnelStep("G", `d1_${fact}` as FunnelStep, opts);
}

export function checkAndRecordFunnelReturn(door: WebFunnelDoor, now: Date = new Date()): void {
  if (typeof window === "undefined" || !isWebFunnelDoor(door)) return;
  const todayPt = pacificTodayString(now);
  const openStore = `${FIRST_OPEN_PREFIX}_${door}`;
  const bucketsStore = `${RETURN_BUCKETS_PREFIX}_${door}`;

  try {
    const firstOpenDay = window.localStorage.getItem(openStore);
    if (!firstOpenDay) {
      window.localStorage.setItem(openStore, todayPt);
      return;
    }
    const deltaDays = diffPacificDays(firstOpenDay, todayPt);
    if (deltaDays === null || deltaDays < 1) return;

    const rawBuckets = window.localStorage.getItem(bucketsStore);
    const parsed = rawBuckets ? JSON.parse(rawBuckets) : [];
    const sent = new Set<string>(Array.isArray(parsed) ? parsed.filter((x) => typeof x === "string") : []);
    let changed = false;

    if (deltaDays === 1 && !sent.has("opened_next_day")) {
      sent.add("opened_next_day");
      recordFunnelStep(door, "opened_next_day", { now });
      if (door === "G") {
        const storedFacts = readStoredFirstDayFacts();
        if (storedFacts && storedFacts.dayPt === firstOpenDay) {
          for (const fact of storedFacts.facts) {
            recordFunnelStep("G", `back_after_${fact}` as FunnelStep, { now });
          }
        }
      }
      changed = true;
    }
    if (deltaDays >= 1 && deltaDays <= 7 && !sent.has("opened_within_week")) {
      sent.add("opened_within_week");
      recordFunnelStep(door, "opened_within_week", { now });
      changed = true;
    }

    if (changed) {
      window.localStorage.setItem(bucketsStore, JSON.stringify(Array.from(sent)));
    }
  } catch {
    // Ignore storage failures in restricted modes.
  }
}

export function inferWebFunnelDoor(): WebFunnelDoor | null {
  if (typeof window === "undefined") return null;
  const pathname = window.location.pathname || "";
  if (pathname.startsWith("/guess")) return "G";
  if (pathname.startsWith("/events/")) {
    try {
      const params = new URLSearchParams(window.location.search || "");
      if (params.get("utm_source") === "share" || params.get("shared") === "1") {
        return "E";
      }
    } catch {
      // Ignore query parse failures.
    }
  }
  return null;
}

export function recordFirstFollowOnce(
  door?: WebFunnelDoor,
  campaign?: string | null,
): boolean {
  if (typeof window === "undefined") return false;
  const activeDoor = door ?? inferWebFunnelDoor();
  if (!isWebFunnelDoor(activeDoor)) return false;
  try {
    if (window.localStorage?.getItem(FIRST_FOLLOW_FLAG) === "1") return false;
  } catch {
    // Continue even if storage is unavailable; queued/confirmed step flags still guard in-memory.
  }
  const sentFollow = recordFunnelStep(activeDoor, "first_follow", {
    flushImmediately: true,
    campaign,
  });
  try {
    const firstGuessDay = window.localStorage?.getItem(`${FIRST_OPEN_PREFIX}_G`);
    if (firstGuessDay && firstGuessDay === pacificTodayString()) {
      recordGuessFirstDayFact("first_follow", { flushImmediately: true, campaign });
    }
  } catch {
    // Ignore storage read errors.
  }
  return sentFollow;
}

/** The door this device first came in by: the game or a shared game page, else null. */
function firstWebDoor(): WebFunnelDoor | null {
  try {
    const opened = (["G", "E"] as const)
      .map((door) => ({ door, day: window.localStorage?.getItem(`${FIRST_OPEN_PREFIX}_${door}`) }))
      .filter((entry): entry is { door: "G" | "E"; day: string } => Boolean(entry.day))
      .sort((a, b) => a.day.localeCompare(b.day));
    if (opened.length > 0) return opened[0].door;
  } catch {
    // Storage is blocked: go by the page.
  }
  return inferWebFunnelDoor();
}

/**
 * One answer to "Make Bain Luck yours", with the moment that asked (#15210). It
 * counts under the door the person came in by, so a campaign's row can show it. A
 * visitor who came in by neither door has no row in that table and is not counted.
 */
export function recordAccountAnswer(moment: AccountPitchMoment, answer: "yes" | "no"): boolean {
  if (typeof window === "undefined") return false;
  const door = firstWebDoor();
  if (!door) return false;
  recordFunnelStep(door, `account_${answer}`);
  return recordFunnelStep(door, `account_${answer}_${moment}`, { flushImmediately: true });
}

export function _resetFunnelQueueForTest(): void {
  pendingCounts.clear();
  queuedStepFlags.clear();
  confirmedStepFlags.clear();
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
}
