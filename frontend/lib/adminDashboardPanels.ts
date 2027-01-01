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

/** A count older than this is no longer called healthy. They are made every 15 minutes. */
const CURRENT_MS = 60 * 60_000;

export interface PanelsAge {
  /** `good` only when every one of them was counted in the last hour and nothing failed since. */
  status: "good" | "loading" | "warning";
  text: string | null;
}

/**
 * Several panels in a few words, for the places that show while the panels are folded away:
 * how old the oldest of them is, and whether counting one has failed since.
 */
export function panelsAge(
  report: PanelsReport | undefined,
  names: string[],
  now: Date = new Date()
): PanelsAge {
  if (!report) return { status: "good", text: null }; // an older server, which does not say
  if (report.status === "unavailable") return { status: "warning", text: "The saved counts could not be read." };
  const infos = names.map((name) => report.items[name]);
  const counted = infos.flatMap((info) => {
    const at = info?.state === "ready" && info.as_of ? Date.parse(info.as_of) : NaN;
    return Number.isNaN(at) ? [] : [at];
  });
  const failed = infos.filter((info) => info?.state === "failed").length;
  const waiting = infos.filter((info) => !info || info.state === "waiting").length;
  const laterFailed = infos.some((info) => info?.state === "ready" && info.note);
  const oldest = counted.length > 0 ? Math.min(...counted) : null;
  const old = oldest !== null && now.getTime() - oldest > CURRENT_MS;

  const said: string[] = [];
  if (oldest !== null) {
    said.push(`${names.length > 1 ? "Oldest count" : "Counted at"} ${adminClock(new Date(oldest).toISOString(), now)}.`);
  }
  if (laterFailed) said.push("A later count failed.");
  if (failed > 0) said.push(failed === 1 ? "One count failed." : `${failed} counts failed.`);
  if (waiting > 0) said.push(report.refreshing ? "Still counting." : "Not all counted yet.");
  else if (old && report.refreshing) said.push("Being counted again now.");

  const status =
    failed > 0 || laterFailed || (old && !report.refreshing)
      ? "warning"
      : waiting > 0 || old || oldest === null
        ? "loading"
        : "good";
  return { status, text: said.join(" ") || null };
}
