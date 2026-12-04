/**
 * Anonymous aggregate new-person funnel counter client (#14566, Ruling 608: A).
 *
 * Intentionally isolated from `@/lib/analytics` and `gtag`:
 * - Sends ONLY closed `{ step, door, day_pt, app_version, count }` increments.
 * - Never sends account IDs, device IDs, session IDs, IP headers, cookies,
 *   card IDs, or guesses (`credentials: "omit"`).
 * - Coalesces in-session increments and flushes at step boundaries and unload.
 * - Computes `opened_next_day` / `opened_within_week` locally from the
 *   first-open Pacific calendar date stored on device (`569: A`).
 */

export type FunnelDoor = "G" | "S" | "E";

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
  "invite_sent",
  "opened_next_day",
  "opened_within_week",
] as const;

export type FunnelStep = (typeof FUNNEL_STEPS)[number];

export interface FunnelCountPayloadItem {
  step: FunnelStep;
  door: FunnelDoor;
  day_pt: string;
  app_version: string;
  count: number;
}

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const WEB_APP_VERSION = "web";
const FIRST_OPEN_PREFIX = "bl_608a_first_open_day_pt";
const RETURN_BUCKETS_PREFIX = "bl_608a_sent_return_buckets";
const FIRST_FOLLOW_FLAG = "bl_608a_first_follow_sent";

const pendingCounts = new Map<string, FunnelCountPayloadItem>();
let flushTimer: ReturnType<typeof setTimeout> | null = null;
let lifecycleBound = false;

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
  if (pendingCounts.size === 0 || typeof fetch !== "function") return;

  const items = Array.from(pendingCounts.values());
  pendingCounts.clear();

  const body =
    items.length === 1
      ? JSON.stringify(items[0])
      : JSON.stringify({ items: items.slice(0, 25) });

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

export function recordFunnelStep(
  door: FunnelDoor,
  step: FunnelStep,
  opts?: { flushImmediately?: boolean; now?: Date },
): void {
  if (typeof window === "undefined") return;
  bindLifecycleFlush();

  const day_pt = pacificTodayString(opts?.now);
  const key = `${day_pt}|${door}|${step}|${WEB_APP_VERSION}`;
  const existing = pendingCounts.get(key);
  if (existing) {
    existing.count = Math.min(50, existing.count + 1);
  } else {
    pendingCounts.set(key, {
      step,
      door,
      day_pt,
      app_version: WEB_APP_VERSION,
      count: 1,
    });
  }

  if (opts?.flushImmediately) {
    void flushFunnelCounts();
    return;
  }

  if (flushTimer === null && !(typeof process !== "undefined" && process.env?.JEST_WORKER_ID)) {
    flushTimer = setTimeout(() => {
      void flushFunnelCounts();
    }, 800);
  }
}

export function checkAndRecordFunnelReturn(door: FunnelDoor, now: Date = new Date()): void {
  if (typeof window === "undefined" || !window.localStorage) return;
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

export function inferWebFunnelDoor(): FunnelDoor {
  if (typeof window === "undefined") return "S";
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
  return "S";
}

export function recordFirstFollowOnce(door?: FunnelDoor): boolean {
  if (typeof window === "undefined") return false;
  const activeDoor = door ?? inferWebFunnelDoor();
  try {
    if (window.localStorage?.getItem(FIRST_FOLLOW_FLAG) === "1") return false;
    window.localStorage?.setItem(FIRST_FOLLOW_FLAG, "1");
  } catch {
    // Continue even if storage is unavailable; worst case counts once for session.
  }
  recordFunnelStep(activeDoor, "first_follow", { flushImmediately: true });
  return true;
}

export function _resetFunnelQueueForTest(): void {
  pendingCounts.clear();
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
}
