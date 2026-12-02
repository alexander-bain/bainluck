import { hours, injuryHours } from "./signs";
import type { Injury, InjuryClock } from "./types";
import styles from "./factory.module.css";

export default function InjurySign({
  reading,
  through,
}: {
  reading?: InjuryClock;
  through: string;
}) {
  const clock = injuryHours(reading, through);
  const end = Date.parse(through);
  const latestReport = reading?.events.reduce<Injury | undefined>((latest, event) => {
    const at = Date.parse(event.at);
    return event.kind === "wrong-number" && at <= end && (!latest || at > Date.parse(latest.at))
      ? event : latest;
  }, undefined);
  const open = reading?.available ? reading.open_reports : undefined;
  return (
    <aside className={styles.injurySign} aria-label="Wrong numbers on the live site">
      <span>Wrong numbers on the live site</span>
      {open !== undefined ? (
        <>
          <strong>{open} open {open === 1 ? "report" : "reports"}</strong>
          {latestReport ? (
            <small>
              {hours(Math.floor((end - Date.parse(latestReport.at)) / 3_600_000))} since the{" "}
              <a href={`https://github.com/alexander-bain/bainluck/issues/${latestReport.number}`}>
                newest report was marked
              </a>
            </small>
          ) : <small>No marked reports yet.</small>}
          {clock?.last?.kind === "switched-off" && (
            <small>{hours(clock.current)} since a feature was switched off</small>
          )}
        </>
      ) : <small>Wrong-number reports are missing from this read.</small>}
    </aside>
  );
}
