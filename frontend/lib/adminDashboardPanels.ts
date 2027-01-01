/**
 * The database panels on /admin, which the server counts behind the page and saves.
 *
 * A panel therefore has three states that are not "here are the numbers": still being
 * counted, could not be counted, and could not be read. The server marks each with
 * `[{error}]` or `{error}` in the place of the numbers, and `panels` says which and when.
 * The page used to read those places without looking, so one slow count could take the
 * whole page down with it.
 */

import { withReaderZone } from "@/lib/readerClock";

export interface PanelInfo {
  state: "ready" | "waiting" | "failed";
  /** When these numbers were counted. Null when there are none. */
  as_of: string | null;
  /** Why the latest try gave no numbers. Set on a ready panel too, when a later try failed. */
  note: string | null;
}

export interface PanelsReport {
  status: "ready" | "building" | "unavailable";
  refreshing: boolean;
  items: Record<string, PanelInfo>;
}

const WHILE_COUNTING_MS = 5_000;
const USUAL_MS = 60_000;

/** Ask again soon while a first count is running, and once a minute otherwise. */
export function dashboardRefreshMs(report: PanelsReport | undefined): number {
  return report?.status === "building" ? WHILE_COUNTING_MS : USUAL_MS;
}

/** The rows, or null when there are no numbers to show. An empty list is an answer. */
export function panelRows<T extends object>(value: T[] | null | undefined): T[] | null {
  if (!Array.isArray(value)) return null;
  return value.some((row) => !row || "error" in row) ? null : value;
}

/** The object, or null when there are no numbers to show. */
export function panelObject<T extends object>(value: T | null | undefined): T | null {
  return value && !("error" in value && (value as { error?: unknown }).error) ? value : null;
}

/** "9:05 AM PT", or "Jan 3, 9:05 AM PT" when that was not today. */
export function adminClock(iso: string, now: Date = new Date()): string | null {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return null;
  const time = withReaderZone(when.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }), when);
  if (when.toDateString() === now.toDateString()) return time;
  return `${when.toLocaleDateString("en-US", { month: "short", day: "numeric" })}, ${time}`;
}

/** The one sentence under a panel, or in the place of one. Null from an older server. */
export function panelSentence(
  report: PanelsReport | undefined,
  name: string,
  now: Date = new Date()
): string | null {
  if (!report) return null;
  if (report.status === "unavailable") return "The saved numbers could not be read. This page will try again.";
  const info = report.items[name];
  if (!info || info.state === "waiting") {
    return report.refreshing
      ? "Being counted now. This can take a few minutes."
      : "Not counted yet. This page will try again.";
  }
  if (info.state === "failed") return `${info.note ?? "This could not be counted."} It will be tried again soon.`;
  const at = info.as_of ? adminClock(info.as_of, now) : null;
  if (!at) return null;
  return info.note ? `Counted at ${at}. A later try failed, so these may be out of date.` : `Counted at ${at}.`;
}
