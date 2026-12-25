import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import type { ScoreLine } from "./ScoreLines";
import styles from "./scoreLadders.module.css";

// ScoreLines orders every column by the same market IDs and checks the steps.
// Only the chosen cutoff moves. Keep each movie in its own row while scrubbing.
export function ScoreLadders({ rows, columns, minimum, onChange }: {
  rows: { market_id: string; name: string }[];
  columns: ScoreLine[];
  minimum: number;
  onChange: (minimum: number) => void;
}) {
  const first = columns[0].minimum;
  const last = columns[columns.length - 1].minimum;
  const selected = columns.find(c => c.minimum === minimum)!;
  const halfColumn = 50 / columns.length + "%";
  return (
    <div className={styles.ladders}>
      <label className={styles.control}>
        <span>Chance of scoring <strong>{minimum}% or higher</strong></span>
        <span className={styles.stops} aria-hidden>
          {columns.map(c => <span key={c.minimum} />)}
        </span>
        <input type="range" min={first} max={last} step={columns[1].minimum - first}
          value={minimum} onChange={event => onChange(event.currentTarget.valueAsNumber)}
          aria-label="Rotten Tomatoes score cutoff" aria-valuetext={minimum + "% or higher"}
          style={{ marginInline: `calc(${halfColumn} - 10px)` }} />
      </label>
      <div className={styles.axis} aria-hidden style={{ marginInline: halfColumn }}>
        <span>{first}%</span><span>{last}%</span>
      </div>
      <ul aria-label={`Chance of scoring ${minimum}% or higher`}>
        {rows.map((row, i) => {
          const chance = formatProbabilityPercent(selected.prices[i].probability);
          return (
            <li key={row.market_id}>
              <Link prefetch={false} href={`/futures/${row.market_id}`}
                aria-label={`${row.name}, score of ${minimum}% or higher, ${chance}`}>
                <span className={styles.name}>
                  <span>{row.name} <ArrowUpRight size={13} aria-hidden /></span>
                  <strong>{chance}</strong>
                </span>
                <span className={styles.chart} aria-hidden>
                  {columns.map(column => {
                    const price = column.prices[i];
                    return (
                      <span key={price.outcome_id} data-selected={column === selected}>
                        <span style={{ height: price.probability * 100 + "%" }} />
                      </span>
                    );
                  })}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
      <p>Move the slider to compare scores. Bar heights show chances from 0% to 100%.</p>
    </div>
  );
}
