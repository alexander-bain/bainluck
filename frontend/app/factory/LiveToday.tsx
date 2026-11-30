import { time } from "./activity";
import type { FactoryNames } from "./builderNames";
import styles from "./factory.module.css";
import type { Change } from "./types";

const repo = "https://github.com/alexander-bain/bainluck";
const visibleCount = 6;

export default function LiveToday({ shipped, names }: {
  shipped: Change[];
  names: FactoryNames;
}) {
  const newest = [...shipped].sort((a, b) => Date.parse(b.live_at!) - Date.parse(a.live_at!));
  const seen = new Set<number>();
  const rows = newest.flatMap(change => {
    const copy = change.live_today;
    if (seen.has(change.number) || typeof copy?.text !== "string" || !copy.text.trim() || copy.text.length > 140) {
      return [];
    }
    seen.add(change.number);
    return [{ change, copy }];
  });
  const first = rows.slice(0, visibleCount);
  const earlier = rows.slice(visibleCount);

  function row({change, copy}: (typeof rows)[number]) {
    const result = copy.result;
    const source = result && Number.isSafeInteger(result.issue) && result.issue > 0 &&
      Number.isSafeInteger(result.comment) && result.comment > 0
      ? repo + "/issues/" + result.issue + "#issuecomment-" + result.comment
      : undefined;
    return (
      <li key={change.number}>
        <span className={styles.liveTodayByline}>
          <time dateTime={change.live_at!}>{time(change.live_at!)} PT</time>
          <strong>{names[change.builder]}</strong>
        </span>
        <p>
          {source ? <a className={styles.liveTodayResult} href={source}>{copy.text}</a> : copy.text}{" "}
          <a href={repo + "/pull/" + change.number}>#{change.number}</a>
        </p>
      </li>
    );
  }
  return (
    <section className={styles.panel} aria-labelledby="live-today-heading">
      <h2 id="live-today-heading" className={styles.liveTodayHeading}>Live today</h2>
      {first.length > 0 ? (
        <ol className={styles.liveTodayList}>
          {first.map(row)}
        </ol>
      ) : <p className={styles.liveTodayEmpty}>No reader-facing changes recorded live today.</p>}
      {earlier.length > 0 && (
        <details className={styles.liveTodayMore}>
          <summary>Earlier live changes ({earlier.length})</summary>
          <ol className={styles.liveTodayList} start={visibleCount + 1}>
            {earlier.map(row)}
          </ol>
        </details>
      )}
    </section>
  );
}
