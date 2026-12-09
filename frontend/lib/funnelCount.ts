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

export type FunnelDoor = "G" | "S" | "E";
export type WebFunnelDoor = "G" | "E";

export const REMINDER_MAIL_CAMPAIGNS = [
  "ofgame",
  "of1",
  "of2",
  "of3",
] as const;

export type ReminderMailCampaign = (typeof REMINDER_MAIL_CAMPAIGNS)[number];

const ALLOWED_REMINDER_CAMPAIGNS = new Set<string>(REMINDER_MAIL_CAMPAIGNS);

export const FUNNEL_CAMPAIGNS = [
  "family",
  "friends",
  "post1",
  "post2",
  "test",
  "invite",
  ...REMINDER_MAIL_CAMPAIGNS,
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
  "reminder_arrived",
  "reminder_played",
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
const FIRST_OPEN_PREFIX = "bl_608a_first_open_day_pt";
const D1_FACTS_STORE = "bl_608a_d1_facts_G";
const RETURN_BUCKETS_PREFIX = "bl_608a_sent_return_buckets";
const FIRST_FOLLOW_FLAG = "bl_608a_first_follow_sent";
const STEP_SENT_PREFIX = "bl_608a_step_sent";
const SESSION_CAMPAIGN_KEY = "bl_617a_campaign";
const FIRST_CAMPAIGN_KEY = "bl_617a_first_campaign";
const REMINDER_ARRIVED_SESSION_ENTRY = "bl_15245_rem_arrived_v1";
const REMINDER_LAST_TAP_ENTRY = "bl_15245_rem_last_tap_v1";
const REMINDER_PLAYED_PREFIX = "bl_15245_rem_played_v1:";
const ISO_DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const REMINDER_LANDING_RE = /^\/(?:guess(?:\/.*)?|futures\/.+|events\/.+|sport\/.+|sports\/.+|collections\/.+|tournaments\/.+|hub\/.+|playoffs\/.+)$/;

const pendingCounts = new Map<string, FunnelCountPayloadItem>();
const pendingReminderCounts = new Map<string, FunnelCountPayloadItem>();
const recordedStepsInMemory = new Set<string>();
const reminderArrivedInMemory = new Set<string>();
let pendingVisibilityCleanup: (() => void) | null = null;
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
  // Reminder mail slots (`ofgame`, `of1`..`of3`) never overwrite original acquisition campaign (#15245 Child I).
  if (ALLOWED_REMINDER_CAMPAIGNS.has(campaign)) {
    try {
      const sessionCampaign = parseFunnelCampaign(window.sessionStorage?.getItem(SESSION_CAMPAIGN_KEY));
      if (sessionCampaign !== "none") return sessionCampaign;
    } catch {
      // Ignore storage failures.
    }
    try {
      return parseFunnelCampaign(window.localStorage?.getItem(FIRST_CAMPAIGN_KEY));
    } catch {
      return "none";
    }
  }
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

function diffPacificDays(earlierDay: string, currentDay: string): number | null {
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

export async function flushFunnelCounts(): Promise<void> {
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  if ((pendingCounts.size === 0 && pendingReminderCounts.size === 0) || typeof fetch !== "function") return;

  if (pendingCounts.size > 0) {
    const items = Array.from(pendingCounts.values());
    pendingCounts.clear();

    const body =
      items.length === 1
        ? JSON.stringify(items[0])
        : JSON.stringify({ items: items.slice(0, FUNNEL_STEPS.length) });

    try {
      await fetch(`${API_URL}/api/funnel/count`, {
        method: "POST",
        credentials: "omit",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body,
      });
    } catch {
      // Anonymous counter posts fail open and never disturb reader UX.
    }
  }

  if (pendingReminderCounts.size > 0) {
    const reminderItems = Array.from(pendingReminderCounts.values());
    pendingReminderCounts.clear();

    for (const item of reminderItems) {
      try {
        await fetch(`${API_URL}/api/funnel/count`, {
          method: "POST",
          credentials: "omit",
          keepalive: true,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(item),
        });
      } catch {
        // Isolated reminder posts fail open without affecting ordinary funnel counts.
      }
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
  if (recordedStepsInMemory.has(stepFlagKey)) return false;
  try {
    if (window.localStorage?.getItem(stepFlagKey) === "1") {
      recordedStepsInMemory.add(stepFlagKey);
      return false;
    }
    window.localStorage?.setItem(stepFlagKey, "1");
  } catch {
    // Continue using in-memory set when storage is unavailable.
  }
  recordedStepsInMemory.add(stepFlagKey);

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
  if (typeof window === "undefined" || !window.localStorage) return null;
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
  if (typeof window === "undefined" || !window.localStorage || !isWebFunnelDoor(door)) return;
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
    window.localStorage?.setItem(FIRST_FOLLOW_FLAG, "1");
  } catch {
    // Continue even if storage is unavailable; step flag still guards in-memory.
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

export function parseReminderLinkParams(
  search: string,
): { slot: ReminderMailCampaign; day: string } | null {
  const params = new URLSearchParams(search || "");
  const rawCode = params.get("c") ?? params.get("utm_campaign");
  const slot = parseFunnelCampaign(rawCode);
  if (!ALLOWED_REMINDER_CAMPAIGNS.has(slot)) return null;
  const rawDay = (params.get("day") ?? "").trim();
  if (!ISO_DAY_RE.test(rawDay)) return null;
  return { slot: slot as ReminderMailCampaign, day: rawDay };
}

export function isReminderLandingPath(pathname: string): boolean {
  return REMINDER_LANDING_RE.test(pathname || "");
}

function enqueueReminderCount(
  step: "reminder_arrived" | "reminder_played",
  dayPt: string,
  slot: ReminderMailCampaign,
  flushImmediately = true,
): boolean {
  bindLifecycleFlush();
  const key = `G|${step}|${dayPt}|${slot}`;
  if (!pendingReminderCounts.has(key)) {
    pendingReminderCounts.set(key, {
      step,
      door: "G",
      day_pt: dayPt,
      app_version: WEB_APP_VERSION,
      campaign: slot,
      count: 1,
    });
  }
  if (flushImmediately) {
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

function readArrivedTabKeys(): Set<string> {
  if (typeof window === "undefined" || !window.sessionStorage) return new Set();
  try {
    const raw = window.sessionStorage.getItem(REMINDER_ARRIVED_SESSION_ENTRY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    return new Set(Array.isArray(parsed) ? parsed.filter((x) => typeof x === "string") : []);
  } catch {
    return new Set();
  }
}

function saveArrivedTabKey(visitKey: string): void {
  if (typeof window === "undefined" || !window.sessionStorage) return;
  try {
    const next = readArrivedTabKeys();
    next.add(visitKey);
    window.sessionStorage.setItem(REMINDER_ARRIVED_SESSION_ENTRY, JSON.stringify(Array.from(next)));
  } catch {
    // Ignore storage failures.
  }
}

export function recordReminderArrival(opts?: {
  search?: string;
  pathname?: string;
  now?: Date;
  flushImmediately?: boolean;
}): boolean {
  if (typeof window === "undefined") return false;
  const pathname = opts?.pathname ?? window.location?.pathname ?? "";
  const search = opts?.search ?? window.location?.search ?? "";
  if (!isReminderLandingPath(pathname)) return false;
  const parsed = parseReminderLinkParams(search);
  if (!parsed) return false;

  if (typeof document !== "undefined" && document.visibilityState !== "visible") {
    pendingVisibilityCleanup?.();
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        document.removeEventListener("visibilitychange", onVisible);
        pendingVisibilityCleanup = null;
        recordReminderArrival({
          search,
          pathname,
          now: opts?.now ?? new Date(),
          flushImmediately: opts?.flushImmediately,
        });
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    pendingVisibilityCleanup = () => document.removeEventListener("visibilitychange", onVisible);
    return false;
  }

  const todayPt = pacificTodayString(opts?.now);
  try {
    window.sessionStorage?.setItem(
      REMINDER_LAST_TAP_ENTRY,
      JSON.stringify({
        day: parsed.day,
        slot: parsed.slot,
        recordedAtDayPt: todayPt,
      }),
    );
  } catch {
    // Ignore storage failures.
  }

  const visitKey = `${parsed.day}|${parsed.slot}`;
  if (reminderArrivedInMemory.has(visitKey) || readArrivedTabKeys().has(visitKey)) {
    reminderArrivedInMemory.add(visitKey);
    return false;
  }
  reminderArrivedInMemory.add(visitKey);
  saveArrivedTabKey(visitKey);

  return enqueueReminderCount(
    "reminder_arrived",
    parsed.day,
    parsed.slot,
    opts?.flushImmediately ?? true,
  );
}

export function recordReminderPlayed(
  playedDayPt: string,
  opts?: { now?: Date; flushImmediately?: boolean },
): boolean {
  if (typeof window === "undefined" || !ISO_DAY_RE.test(playedDayPt)) return false;
  const todayPt = pacificTodayString(opts?.now);

  let rawTap: string | null = null;
  try {
    rawTap = window.sessionStorage?.getItem(REMINDER_LAST_TAP_ENTRY) ?? null;
  } catch {
    rawTap = null;
  }
  if (!rawTap) return false;

  let tap: { day?: unknown; slot?: unknown; recordedAtDayPt?: unknown } | null = null;
  try {
    tap = JSON.parse(rawTap) as { day?: unknown; slot?: unknown; recordedAtDayPt?: unknown };
  } catch {
    tap = null;
  }
  if (
    !tap ||
    typeof tap.day !== "string" ||
    !ISO_DAY_RE.test(tap.day) ||
    typeof tap.slot !== "string" ||
    !ALLOWED_REMINDER_CAMPAIGNS.has(tap.slot) ||
    typeof tap.recordedAtDayPt !== "string"
  ) {
    try {
      window.sessionStorage?.removeItem(REMINDER_LAST_TAP_ENTRY);
    } catch {
      // ignore
    }
    return false;
  }

  // Expire prior Pacific days cleanly so direct tomorrow visits / stale tabs earn no play.
  if (tap.recordedAtDayPt !== todayPt) {
    try {
      window.sessionStorage?.removeItem(REMINDER_LAST_TAP_ENTRY);
    } catch {
      // ignore
    }
    return false;
  }

  // Playing a different day's edition never earns an unrelated edition a play.
  if (tap.day !== playedDayPt) {
    return false;
  }

  try {
    window.sessionStorage?.removeItem(REMINDER_LAST_TAP_ENTRY);
  } catch {
    // ignore
  }

  const playedKey = `${REMINDER_PLAYED_PREFIX}${tap.day}`;
  try {
    if (window.localStorage?.getItem(playedKey) === "1") {
      return false;
    }
    window.localStorage?.setItem(playedKey, "1");
  } catch {
    // Continue if storage is restricted.
  }

  return enqueueReminderCount(
    "reminder_played",
    tap.day,
    tap.slot as ReminderMailCampaign,
    opts?.flushImmediately ?? true,
  );
}

export function _resetFunnelQueueForTest(): void {
  pendingCounts.clear();
  pendingReminderCounts.clear();
  recordedStepsInMemory.clear();
  reminderArrivedInMemory.clear();
  pendingVisibilityCleanup?.();
  pendingVisibilityCleanup = null;
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
}
