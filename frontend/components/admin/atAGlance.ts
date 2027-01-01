/**
 * The four answers at the top of the Health page (#16556): is the site up, is the
 * daily game ready, is the odds budget holding, are the workers running.
 *
 * Plain functions over what the server already reports. Each one says when it has
 * no reading, so a missing number is never dressed up as good news.
 */

import { readBudget, readWorkers, workersDown, type QuotaSection, type WorkerSection } from "@/lib/adminDashboardReport";

/** `wait` is "not due yet" or "no reading", never a problem on its own. */
export type Tone = "good" | "warn" | "bad" | "wait";

export interface Glance {
  tone: Tone;
  headline: string;
  detail: string;
}

export interface ReadyReport {
  status?: string;
  uptime_seconds?: number;
  checks?: { database?: string; redis?: string };
}

function duration(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return "under a minute";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? `${hours}h ${minutes % 60}m` : `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

/** `uptime_seconds` counts from the last restart, and a release restarts it, so the words say so. */
export function siteGlance(ready: ReadyReport | undefined, failed: boolean): Glance {
  if (!ready) {
    return failed
      ? { tone: "bad", headline: "Not answering", detail: "The server did not answer its health check." }
      : { tone: "wait", headline: "…", detail: "Checking" };
  }
  const broken = [
    ready.checks?.database !== "ok" && "the database",
    ready.checks?.redis !== "ok" && "the cache",
  ].filter(Boolean);
  if (ready.status !== "ready" || broken.length > 0) {
    return {
      tone: "bad",
      headline: "In trouble",
      detail: broken.length > 0 ? `Cannot reach ${broken.join(" or ")}.` : "The server says it is not ready.",
    };
  }
  return {
    tone: "good",
    headline: ready.uptime_seconds == null ? "Up" : `Up ${duration(ready.uptime_seconds)}`,
    detail: "Since the last restart. Database and cache are fine.",
  };
}

const count = (n: number) =>
  n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1_000 ? `${Math.round(n / 1_000)}K` : String(Math.round(n));

export function budgetGlance(quota: QuotaSection | null | undefined): Glance {
  const { pctUsed: used, surplus: spare } = readBudget(quota);
  if (used === null || spare === null) {
    return { tone: "wait", headline: "No reading", detail: "The odds budget was not reported." };
  }
  if (spare < 0) {
    return { tone: "bad", headline: `${used}% used`, detail: `On pace to run out: ${count(-spare)} over by month end.` };
  }
  return {
    tone: used > 85 ? "warn" : "good",
    headline: `${used}% used`,
    detail: `On pace to finish the month with ${count(spare)} to spare.`,
  };
}

/** Jobs as sentences, never as code names. `most` keeps a small tile short. */
export function jobList(words: string[] | undefined, names: string[], most = names.length): string {
  const said = words ?? names.map((name) => `${name.replace(/_/g, " ")} needs a look`);
  const more = said.length - most;
  return said.slice(0, most).join(". ") + (more > 0 ? `. And ${more} more` : "");
}

export const WORKERS_DOWN = "The background workers are not answering, so prices and scores may have stopped updating.";
export const CHECK_IN_UNREAD = "The workers' last check-in could not be read, so whether they are running is not known.";

export function workersGlance(worker: WorkerSection | null | undefined): Glance {
  const { status, overall, critical, degraded, criticalWords, degradedWords, unread } = readWorkers(worker);
  if (!status) return { tone: "wait", headline: "No reading", detail: "The workers were not reported." };
  if (workersDown(status)) return { tone: "bad", headline: "Not running", detail: WORKERS_DOWN };
  if (critical.length > 0) return { tone: "bad", headline: `${critical.length} failing`, detail: `${jobList(criticalWords, critical, 2)}.` };
  if (degraded.length > 0) return { tone: "warn", headline: `${degraded.length} struggling`, detail: `${jobList(degradedWords, degraded, 2)}.` };
  if (status === "error") return { tone: "wait", headline: "No reading", detail: CHECK_IN_UNREAD };
  if (unread) return { tone: "wait", headline: "No reading", detail: unread };
  if (overall === "no_data") return { tone: "wait", headline: "No reading", detail: "No job has reported yet." };
  if (overall !== "healthy") {
    return { tone: "warn", headline: "Needs a look", detail: `Reported as ${overall}.` };
  }
  return { tone: "good", headline: "Running", detail: "Every job is reporting on time." };
}

export interface GameDayRow {
  day: string;
  /** `draft` until it is locked in, then `frozen`. `missing`: people played, but no set was saved. */
  status: string;
  /** Who made it: `writer`, `scheduled`, `bank_fallback` (stock cards) or `missing`. */
  source_kind: string;
  layer1?: { fallback_reason?: string | null };
}

export interface GameReport {
  /** Today, in Pacific time. */
  end_day: string;
  rows: GameDayRow[];
}

export interface GameDayState {
  label: "Today" | "Tomorrow";
  tone: Tone;
  text: string;
}

// From the schedule in `backend/app/tasks/__init__.py`, in UTC, on the date of the
// day the set is FOR: 03:07 is 7:07 PM the evening before (8:07 in summer).
const WRITER_STARTS = "03:07:00Z";
const WRITER_TIME_LIMIT_MS = 61 * 60_000;
const LOCKS_AT = "08:05:00Z";
const LOCK_GRACE_MS = 10 * 60_000;

const instant = (day: string, time: string) => Date.parse(`${day}T${time}`);

const pacificTime = (ms: number) =>
  `${new Intl.DateTimeFormat("en-US", { timeZone: "America/Los_Angeles", hour: "numeric", minute: "2-digit" }).format(ms)} PT`;

function dayAfter(day: string): string {
  return new Date(instant(day, "12:00:00Z") + 24 * 60 * 60_000).toISOString().slice(0, 10);
}

/** Why a day is on stock cards, in words. */
export function stockCardsReason(reason: string | null | undefined): string | null {
  if (!reason) return null;
  if (reason === "no_written_draft") return "nothing had been written";
  const [kind, ...rest] = reason.split(":");
  const words: Record<string, string> = {
    writer_failed: "the writer failed",
    draft_freeze_failed: "the written cards could not be locked in",
  };
  if (!words[kind]) return reason;
  const detail = rest.join(":").trim();
  return detail ? `${words[kind]} (${detail})` : words[kind];
}

function savedState(row: GameDayRow, label: GameDayState["label"]): GameDayState {
  const reason = stockCardsReason(row.layer1?.fallback_reason);
  const because = reason ? `: ${reason}` : "";
  if (row.status === "frozen") {
    return row.source_kind === "bank_fallback"
      ? { label, tone: "warn", text: `Live on stock cards${because}` }
      : { label, tone: "good", text: row.source_kind === "writer" ? "Live, with freshly written cards" : "Live" };
  }
  if (row.source_kind !== "writer") return { label, tone: "warn", text: `Will run on stock cards${because}` };
  return {
    label,
    tone: "good",
    text: label === "Today" ? "Written, and goes live with the first player" : "Written and ready",
  };
}

/** Is there a daily game today, and will there be one tomorrow? */
export function dailyGameDays(report: GameReport, now: number): GameDayState[] {
  const today = report.end_day;
  const tomorrow = dayAfter(today);
  const saved = (day: string) => report.rows.find((row) => row.day === day && row.status !== "missing");

  const todayRow = saved(today);
  const todayState: GameDayState = todayRow
    ? savedState(todayRow, "Today")
    : now < instant(today, LOCKS_AT) + LOCK_GRACE_MS
      ? { label: "Today", tone: "wait", text: `Locks in at ${pacificTime(instant(today, LOCKS_AT))}` }
      : { label: "Today", tone: "bad", text: "No game is saved for today" };

  const tomorrowRow = saved(tomorrow);
  if (tomorrowRow) return [todayState, savedState(tomorrowRow, "Tomorrow")];
  const starts = instant(tomorrow, WRITER_STARTS);
  const tomorrowState: GameDayState =
    now < starts
      ? { label: "Tomorrow", tone: "wait", text: `Gets written tonight at ${pacificTime(starts)}` }
      : now < starts + WRITER_TIME_LIMIT_MS
        ? { label: "Tomorrow", tone: "wait", text: "Being written now" }
        : { label: "Tomorrow", tone: "warn", text: "Nothing was written. It will run on stock cards unless that changes" };
  return [todayState, tomorrowState];
}
