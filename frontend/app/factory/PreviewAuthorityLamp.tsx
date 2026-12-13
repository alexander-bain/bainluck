"use client";

import useSWR from "swr";
import { pacificDay, time } from "./activity";
import styles from "./previewAuthorityLamp.module.css";

const healthUrl = "https://api.bainluck.com/api/health";
const refreshInterval = 60_000;
const timezone = "America/Los_Angeles";
const date = new Intl.DateTimeFormat("en-US", { timeZone: timezone, month: "short", day: "numeric" });

type SourceHealth = { bound?: unknown; authority_state?: unknown };
type PublicHealth = {
  preview_authority?: { sources?: Partial<Record<"kalshi" | "polymarket", SourceHealth>> } | null;
};

export async function readPreviewLamp(url: string) {
  const response = await fetch(url, {
    cache: "no-store", credentials: "omit", signal: AbortSignal.timeout(4_000),
  });
  if (!response.ok) throw new Error("The preview health read failed");
  const health: PublicHealth = await response.json();
  if (!health || typeof health !== "object" || Array.isArray(health)) {
    throw new Error("The preview health read was invalid");
  }
  const sources = health.preview_authority?.sources;
  const readings = [sources?.kalshi, sources?.polymarket];
  let state: "on" | "off" | "stopped" | "not known";
  if (readings.some(source => typeof source?.bound !== "boolean")) {
    state = "not known";
  } else if (readings.every(source => source?.bound === true)) {
    state = "on";
  } else if (readings.some(source => source?.bound === false && source.authority_state === "stopped")) {
    state = "stopped";
  } else {
    state = "off";
  }
  return { state, at: new Date().toISOString() };
}

export default function PreviewAuthorityLamp({ now }: { now: string }) {
  // The site’s SWR provider keeps the last successful read and recovers
  // errored polls at their normal interval.
  const { data, error } = useSWR(healthUrl, readPreviewLamp, { refreshInterval });
  const previousDay = data && pacificDay(data.at) !== pacificDay(now);
  return (
    <div className={styles.lamp} role="status" data-preview-lamp={data?.state ?? "unread"}>
      <span className={styles.label}>
        <i aria-hidden="true" />
        <strong>DNPL</strong> {data?.state ?? "not read yet"}
      </span>
      {data && (
        <span>
          {error ? "not read since " : "read at "}
          <time dateTime={data.at}>{time(data.at)} PT</time>
          {previousDay && ` on ${date.format(new Date(data.at))}`}
        </span>
      )}
    </div>
  );
}
