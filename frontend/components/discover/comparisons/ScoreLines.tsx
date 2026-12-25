import Link from "next/link";
import { ArrowUpRight, ChevronDown } from "lucide-react";
import { useState, type ReactNode } from "react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import styles from "./comparisons.module.css";
import controls from "./scoreLines.module.css";

export type ScoreLine = {
  minimum: number;
  expires_at: string;
  oldest_quote: string;
  prices: { market_id: string; outcome_id: string; probability: number }[];
};

type Film = { name: string; market_id: string };

export function ScoreLines({ rows, lines, renderFooter, children }: {
  rows: Film[];
  lines: ScoreLine[];
  renderFooter: (stamp: string) => ReactNode;
  children: ReactNode;
}) {
  const [choice, setChoice] = useState("");
  const now = Date.now();
  // Only compare complete sets. Bind each price by market even on refresh.
  const available = lines.filter(line =>
    Date.parse(line.expires_at) > now &&
    Number.isInteger(line.minimum) && line.minimum > 0 && line.minimum <= 100 &&
    line.prices.length === rows.length &&
    new Set(line.prices.map(p => p.outcome_id)).size === rows.length &&
    rows.every(row => line.prices.some(p => p.market_id === row.market_id &&
      Number.isFinite(p.probability) && p.probability > 0 && p.probability < 1))
  );
  if (!available.length) return <>{children}</>;
  const selected = available.find(line => String(line.minimum) === choice);
  return (
    <>
      <label className={controls.picker}>
        <span className="sr-only">Compare Rotten Tomatoes scores</span>
        <select value={selected ? choice : ""} onChange={event => setChoice(event.target.value)}>
          <option value="">Most likely score ranges</option>
          {available.map(line => (
            <option key={line.minimum} value={line.minimum}>Score of {line.minimum}% or higher</option>
          ))}
        </select>
        <ChevronDown aria-hidden size={17} />
      </label>
      {!selected ? children : (
        <>
          <div className={styles.labels}>
            <span>Movie</span><span>Chance</span>
          </div>
          <ul className={styles.rows} aria-label={"Chance of scoring " + selected.minimum + "% or higher"}>
            {rows.map(row => {
              const price = selected.prices.find(p => p.market_id === row.market_id)!;
              return (
                <li key={row.market_id}>
                  <Link prefetch={false} href={`/futures/${row.market_id}`}>
                    <span className={styles.subject}>{row.name} <ArrowUpRight size={13} aria-hidden /></span>
                    <strong>{formatProbabilityPercent(price.probability)}</strong>
                    <span aria-hidden className={styles.track}>
                      <span className={controls.fill} style={{ width: price.probability * 100 + "%" }} />
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
          <div className={styles.axis} aria-hidden><span>0%</span><span>50%</span><span>100%</span></div>
          {renderFooter(selected.oldest_quote)}
        </>
      )}
    </>
  );
}
