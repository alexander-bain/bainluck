import { ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { onActiveFloor, pacificDay, time } from "./activity";
import { builders, type FactoryNames } from "./builderNames";
import { builderOfDay } from "./signs";
import type { Change, NamedBuilder } from "./types";
import floorStyles from "./factory.module.css";
import styles from "./builderDay.module.css";

const leaderKey = "factory-builder-day-leader-v1";
const repo = "https://github.com/alexander-bain/bainluck";
const unknownChange = "No description has been shared yet.";
const failedRelease = "Live, but it did not fix the problem";
const pacificDate = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/Los_Angeles", month: "short", day: "numeric",
});
const listNames = new Intl.ListFormat("en-US");

type LeaderReading = { at: string; lanes: NamedBuilder[]; count: number };

export function buildBuilderDay(changes: readonly Change[], at: string) {
  const through = Date.parse(at);
  const day = pacificDay(at);
  const shipped = changes.filter(change => change.station === "Live" && change.live_at &&
    Date.parse(change.live_at) <= through && pacificDay(change.live_at) === day)
    .sort((a, b) => Date.parse(b.live_at!) - Date.parse(a.live_at!));
  const benches = changes.filter(change => change.station === "Write" && onActiveFloor(change))
    .sort((a, b) => Date.parse(b.last_activity) - Date.parse(a.last_activity));
  const cards = builders.map(lane => {
    const byNumber = new Map<number, Change>();
    for (const change of shipped) {
      if (change.builder === lane && !byNumber.has(change.number)) byNumber.set(change.number, change);
    }
    return { lane, shipped: Array.from(byNumber.values()), bench: benches.find(change => change.builder === lane) };
  }).sort((a, b) => b.shipped.length - a.shipped.length);
  const best = builderOfDay(shipped);
  const leader: LeaderReading = {
    at, count: best?.count ?? 0, lanes: builders.filter(lane => best?.builders.includes(lane)),
  };
  return { at, cards, leader };
}

export function newestBuilderLeader(a?: LeaderReading, b?: LeaderReading) {
  if (!a || (b && Date.parse(b.at) > Date.parse(a.at))) return b;
  return a;
}

function rememberedLeader(): LeaderReading | undefined {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(leaderKey) ?? "null");
    if (!saved || typeof saved !== "object") return undefined;
    const { at, lanes, count } = saved as Partial<LeaderReading>;
    if (typeof at === "string" && Number.isFinite(Date.parse(at)) &&
      typeof count === "number" && Number.isSafeInteger(count) && count >= 0 &&
      Array.isArray(lanes) && lanes.every(lane => builders.includes(lane)) &&
      (count === 0 ? lanes.length === 0 : lanes.length > 0)) return { at, lanes, count };
  } catch {
    // The current tab can still keep its last reading.
  }
}

export function useLastBuilderLeader(candidate?: LeaderReading) {
  const [remembered, setRemembered] = useState<LeaderReading>();
  useEffect(() => {
    const stored = rememberedLeader();
    const latest = newestBuilderLeader(candidate, stored);
    if (latest && latest !== stored) {
      try {
        localStorage.setItem(leaderKey, JSON.stringify(latest));
      } catch {
        // Only the lane IDs, count, and timestamp need to survive a reload.
      }
    }
    setRemembered(previous => newestBuilderLeader(latest, previous));
  }, [candidate]);
  return newestBuilderLeader(candidate, remembered);
}

function recordTime(at: string) {
  return `${pacificDate.format(new Date(at))} at ${time(at)} PT`;
}

export function builderLeaderLine(leader: LeaderReading, names: FactoryNames, current: boolean) {
  const lanes = listNames.format(leader.lanes.map(lane => names[lane]));
  const count = `${leader.count} ${leader.count === 1 ? "change" : "changes"} live`;
  const result = `${lanes} · ${count}${leader.lanes.length > 1 ? " each" : ""}`;
  return current ? result : `${result} · last known ${recordTime(leader.at)}`;
}

function sentence(change: Change) {
  if (change.station === "Live" && change.live_today?.result && change.live_today.text === failedRelease) {
    return failedRelease;
  }
  const copy = change.reader_summary;
  return typeof copy === "string" && copy.trim() && copy.length <= 140 ? copy : undefined;
}

function BuilderDeliveries({ shipped }: { shipped: readonly Change[] }) {
  if (shipped.length === 0) {
    return <p className={styles.empty}>There were no deliveries in this reading.</p>;
  }

  const described = shipped.flatMap(change => {
    const copy = sentence(change);
    return copy ? [{ change, copy }] : [];
  });
  const missing = shipped.length - described.length;

  if (described.length === 0) {
    const noun = missing === 1 ? "change" : "changes";
    return <p className={styles.empty}>{missing} {noun} with no description yet</p>;
  }

  return (
    <>
      <ol className={styles.dayList}>
        {described.map(({ change, copy }) => (
          <li key={change.number}>
            <time dateTime={change.live_at!}>{time(change.live_at!)} PT</time>{" "}
            <a href={`${repo}/pull/${change.number}`}>{copy}</a>
          </li>
        ))}
      </ol>
      {missing > 0 && <p className={styles.empty}>and {missing} more with no description yet</p>}
    </>
  );
}

export default function BuilderDay({ day, names, current, leader }: {
  day: ReturnType<typeof buildBuilderDay>;
  names: FactoryNames;
  current: boolean;
  leader?: LeaderReading;
}) {
  const showBadge = leader?.at === day.at && leader.count > 0;
  return (
    <section className={`${floorStyles.panel} ${styles.section}`} aria-labelledby="factory-builder-day">
      <h2 id="factory-builder-day">{current ? "Today’s builders" : "Builders at the last read"}</h2>
      {current ? null : <p className={styles.readTime}>{recordTime(day.at)}</p>}
      {leader?.count && !showBadge ? (
        <p className={styles.readTime}>Builder of the day · {builderLeaderLine(leader, names, false)}</p>
      ) : null}
      <p className={styles.scrollHint}>Scroll to see all builders.</p>
      <div className={styles.cards} tabIndex={0} role="region" aria-label="Builder cards">
        {day.cards.map(({ lane, shipped, bench }, index) => (
          <details className={styles.card} key={lane}>
            <summary>
              <span className={styles.cardTop}>
                <strong>{names[lane]}</strong>
                <span className={styles.shipped}>{shipped.length} shipped</span>
                <ChevronRight size={15} aria-hidden="true" />
              </span>
              {index === 0 && showBadge ? (
                <span className={styles.badge}>Builder of the day{leader.lanes.length > 1 ? " · tied" : ""}</span>
              ) : null}
              <span className={styles.answer}>
                <b>Newest live</b>
                <span>{shipped.length ? sentence(shipped[0]) ?? unknownChange : "No changes have gone live."}</span>
              </span>
              <span className={styles.answer}>
                <b>On the bench</b>
                <span>{bench ? sentence(bench) ?? "The work on this bench hasn’t been described yet." : "Nothing on the bench."}</span>
              </span>
            </summary>
            <BuilderDeliveries shipped={shipped} />
          </details>
        ))}
      </div>
    </section>
  );
}
