import { duration, time } from "./activity";
import type { FactoryNames } from "./builderNames";
import styles from "./factory.module.css";
import type { ServerDockSignal } from "./types";

function ChangeLink({ number }: { number: number }) {
  return <a href={`https://github.com/alexander-bain/bainluck/pull/${number}`}>#{number}</a>;
}

export default function ServerDock({ dock, names, now, lastRead }: {
  dock: ServerDockSignal;
  names: FactoryNames;
  now: string;
  lastRead?: string;
}) {
  const [turn, next] = dock.turns;
  const elapsed = turn?.merging_at
    ? duration((Date.parse(now) - Date.parse(turn.merging_at)) / 1000)
    : undefined;
  return (
    <div className={styles.dockTurns}>
      {lastRead && <p>At the {time(lastRead)} PT read</p>}
      {turn ? (
        <>
          <p>
            <strong>{names[turn.builder]}</strong>{" "}
            {turn.merged_at ? "is shipping" : turn.merging_at ? "is merging" : "has the next turn with"}{" "}
            <ChangeLink number={turn.number} />.
          </p>
          {elapsed && <p>Release running for {elapsed}.</p>}
          {!elapsed && turn.merged_at && <p>Merge reported at {time(turn.merged_at)} PT.</p>}
          {next && <p>After that, {names[next.builder]} with <ChangeLink number={next.number} />.</p>}
        </>
      ) : <p>The server dock is clear.</p>}
    </div>
  );
}
