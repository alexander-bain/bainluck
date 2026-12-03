import floorStyles from "./factory.module.css";
import styles from "./testWaitHistory.module.css";
import type { TestWaitDay } from "./types";

const dateLabel = new Intl.DateTimeFormat("en-US", {
  timeZone: "UTC",
  month: "short",
  day: "numeric",
});

function displayDay(day: string) {
  return dateLabel.format(new Date(day + "T12:00:00Z"));
}

function displayWait(day: TestWaitDay) {
  if (day.runs === null) return "Couldn’t read";
  if (day.median_minutes === null) return "No tests passed";
  if (day.median_minutes === 0) return "Under a minute";
  return day.median_minutes === 1 ? "1 minute" : day.median_minutes + " minutes";
}

export default function TestWaitHistory({ history, today }: {
  history: TestWaitDay[];
  today: string;
}) {
  const [latest, ...earlier] = history;
  const isToday = latest.day === today;
  const date = displayDay(latest.day);
  const when = isToday ? "Today" : "On " + date;
  const headline = latest.runs === null
    ? "Couldn’t read test times for " + (isToday ? "today." : date + ".")
    : latest.median_minutes === null
      ? (isToday ? "No tests have passed today." : "No tests passed on " + date + ".")
      : when + " a change waited " + displayWait(latest).toLowerCase() + " for its tests.";

  return (
    <section className={floorStyles.panel} aria-labelledby="test-wait-heading">
      <div className={styles.body}>
        <h2 id="test-wait-heading" className={styles.heading}>Time waiting for tests</h2>
        <p className={styles.latest}>
          {latest.last_known && <span>Last recorded. </span>}
          {headline}
        </p>
        <p className={styles.note}>The middle time from when GitHub receives a change until its tests pass. Days use Pacific time.</p>
        <dl className={styles.days} aria-label="The previous seven days">
          {earlier.map(day => (
            <div key={day.day}>
              <dt><time dateTime={day.day}>{displayDay(day.day)}</time></dt>
              <dd>{displayWait(day)}{day.last_known && <small>Last recorded</small>}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}
