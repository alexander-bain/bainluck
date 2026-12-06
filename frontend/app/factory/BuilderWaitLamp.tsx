import { pacificDay } from "./activity";
import { defaultNames, type NamedBuilder } from "./builderNames";
import styles from "./factory.module.css";
import ReadingTime from "./ReadingTime";
import type { WaitLamp } from "./waitLamps";

const pacificDate = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/Los_Angeles", month: "short", day: "numeric",
});

export default function BuilderWaitLamp({ builder, lamp, now, readAt }: {
  builder: NamedBuilder;
  lamp: WaitLamp;
  now: string;
  readAt: string;
}) {
  const minutes = Math.max(0, Math.floor((Date.parse(now) - Date.parse(lamp.at)) / 60_000));
  const oldRead = Date.parse(now) - Date.parse(readAt) > 120_000;
  const readDate = oldRead && pacificDay(readAt) !== pacificDay(now)
    ? ` on ${pacificDate.format(new Date(readAt))}`
    : "";
  return (
    <div className={styles.builderWaitLamp} data-waiting-on={lamp.on}>
      <span className={styles.builderWaitLabel}>
        <i aria-hidden="true" />
        <strong>{lamp.on === "owner" ? "Waiting on the owner" : "Waiting on the coordinator"}</strong>
      </span>
      <span>{defaultNames[builder]} · <time dateTime={lamp.at}>{minutes} {minutes === 1 ? "minute" : "minutes"}</time></span>
      <span>{lamp.reason}</span>
      {oldRead && <small>Last read at <ReadingTime at={readAt} />{readDate}</small>}
    </div>
  );
}
