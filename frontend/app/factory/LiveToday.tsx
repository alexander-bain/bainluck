import { time } from "./activity";
import type { FactoryNames } from "./builderNames";
import styles from "./factory.module.css";
import type { Change } from "./types";

function withoutPullReferences(text: string) {
  return text
    .replace(/(?:\bPR\s+#?|#)[0-9]+\b/gi, "")
    .replace(/\(\s*\)/g, "")
    .replace(/\s+([.,:!?])/g, "$1")
    .replace(/^\s*[:—-]\s*/, "")
    .replace(/\s+/g, " ")
    .trim();
}

export default function LiveToday({ shipped, names }: {
  shipped: Change[];
  names: FactoryNames;
}) {
  const newest = [...shipped].sort((a, b) => Date.parse(b.live_at!) - Date.parse(a.live_at!));
  const seen = new Set<number>();
  const changes = newest.filter(change => {
    if (seen.has(change.number)) return false;
    seen.add(change.number);
    return true;
  });
  return (
    <section className={styles.panel} aria-labelledby="live-today-heading">
      <h2 id="live-today-heading" className={styles.liveTodayHeading}>Live today</h2>
      {changes.length > 0 ? (
        <ol className={styles.liveTodayList}>
          {changes.map(change => {
            const words = typeof change.ship_summary === "string"
              ? withoutPullReferences(change.ship_summary) : "";
            return (
              <li key={change.number}>
                <span className={styles.liveTodayByline}>
                  <time dateTime={change.live_at!}>{time(change.live_at!)} PT</time>
                  <strong>{names[change.builder]}</strong>
                </span>
                <p>
                  {words || withoutPullReferences(change.title) || "Change is live."}{" "}
                  <a href={"https://github.com/alexander-bain/bainluck/pull/" + change.number}>
                    #{change.number}
                  </a>
                </p>
              </li>
            );
          })}
        </ol>
      ) : <p className={styles.liveTodayEmpty}>No changes recorded live today.</p>}
    </section>
  );
}
