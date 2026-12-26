import { ScoreLadders } from "./ScoreLadders";
import Link from "next/link";
import { ArrowUpRight, ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import { useState, type ReactNode } from "react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import styles from "./comparisons.module.css";
import podium from "./podium.module.css";
import controls from "./scoreLines.module.css";

export type ScoreLine = {
  minimum: number;
  expires_at: string;
  oldest_quote: string;
  prices: { market_id: string; outcome_id: string; probability: number }[];
};

type Film = { name: string; market_id: string };

// Compare only complete direct quotes for the same films. A higher cutoff
// cannot be more likely. Equal prices are valid, including ties across films.
function scoreColumns(rows: Film[], lines: ScoreLine[]) {
  if (lines.length < 3) return [];
  const outcomes = new Set<string>();
  const columns = [...lines].sort((a, b) => a.minimum - b.minimum).map(line => {
    const prices = rows.map(r => line.prices.find(p => p.market_id === r.market_id)!);
    return { ...line, prices, highest: Math.max(...prices.map(p => p.probability)) };
  });
  for (const [index, column] of columns.entries()) {
    const previous = columns[index - 1];
    if (!Number.isFinite(Date.parse(column.oldest_quote))) return [];
    for (const [i, price] of column.prices.entries()) {
      if (!price.outcome_id?.trim() || outcomes.has(price.outcome_id) ||
        (previous && price.probability > previous.prices[i].probability)) return [];
      outcomes.add(price.outcome_id);
    }
  }
  return columns;
}

function scoreWindows(columns: ReturnType<typeof scoreColumns>) {
  return columns.slice(2).map((_, index) => {
    const group = columns.slice(index, index + 3);
    // Remember all three cutoffs so expiry never silently substitutes another.
    return { value: group.map(c => c.minimum).join("/"), group };
  });
}

function ScoreTable({ rows, columns }: {
  rows: Film[];
  columns: (ScoreLine & { highest: number })[];
}) {
  return (
    <table className={styles.table + " " + podium.ranks} aria-label="Chance of reaching each score">
      <thead>
        <tr>
          <th scope="col">Movie</th>
          {columns.map(c => <th scope="col" key={c.minimum}>{c.minimum}%+</th>)}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={row.market_id}>
            <th scope="row">{row.name}</th>
            {columns.map(c => {
              const price = c.prices[i];
              const chance = formatProbabilityPercent(price.probability);
              const leader = price.probability === c.highest;
              return (
                <td key={price.outcome_id}>
                  <Link prefetch={false} href={`/futures/${row.market_id}`}
                    className={leader ? styles.leader : undefined}
                    aria-label={`${row.name}, score of ${c.minimum}% or higher, ${chance}` +
                      (leader ? ", highest shown" : "")}>
                    {chance}
                    <span aria-hidden className={podium.scale}>
                      <span style={{ width: price.probability * 100 + "%" }} />
                    </span>
                  </Link>
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ScoreLines({ rows, lines, renderFooter, children }: {
  rows: Film[];
  lines: ScoreLine[];
  renderFooter: (stamp: string) => ReactNode;
  children: ReactNode;
}) {
  const [choice, setChoice] = useState("");
  const now = Date.now();
  if (rows.length < 3 || rows.some(r => !r.market_id?.trim()) ||
    new Set(rows.map(r => r.market_id)).size !== rows.length) return <>{children}</>;
  // Only compare complete sets. Bind each price by market even on refresh.
  const available = lines.filter(line =>
    Date.parse(line.expires_at) > now &&
    Number.isInteger(line.minimum) && line.minimum > 0 && line.minimum <= 100 &&
    line.prices.length === rows.length &&
    new Set(line.prices.map(p => p.outcome_id)).size === rows.length &&
    rows.every(row => line.prices.some(p => p.market_id === row.market_id &&
      Number.isFinite(p.probability) && p.probability > 0 && p.probability < 1))
  );
  if (!available.length || new Set(available.map(l => l.minimum)).size !== available.length) {
    return <>{children}</>;
  }
  const columns = scoreColumns(rows, available);
  const windows = scoreWindows(columns);
  // A linear slider must land on an actual shared quote at every stop.
  // Keep the ordinary picker for sparse, partial or crowded ladders.
  const canExplore = rows.length <= 6 && columns.length >= 4 && columns.length <= 12 &&
    columns.length === lines.length &&
    columns.every(({ minimum }, i) =>
      minimum === columns[0].minimum + i * (columns[1].minimum - columns[0].minimum));
  const active = canExplore && columns.find(c => choice === `all-${c.minimum}`);
  const explore = canExplore && (active || columns[Math.floor(columns.length / 2)]);
  const index = windows.findIndex(w => w.value === choice);
  const shown = windows[index];
  const selected = available.find(line => String(line.minimum) === choice);
  return (
    <>
      <label className={controls.picker}>
        <span className="sr-only">Compare Rotten Tomatoes scores</span>
        <select value={selected || shown || active ? choice : ""} onChange={event => setChoice(event.target.value)}>
          <option value="">Most likely score ranges</option>
          {windows.length > 0 && (
            <option value={(shown ?? windows[0]).value}>Compare three scores</option>
          )}
          {explore && <option value={`all-${explore.minimum}`}>Explore all cutoffs</option>}
          {available.map(line => (
            <option key={line.minimum} value={line.minimum}>Score of {line.minimum}% or higher</option>
          ))}
        </select>
        <ChevronDown aria-hidden size={17} />
      </label>
      {active ? (
        <>
          <ScoreLadders rows={rows} columns={columns} minimum={active.minimum}
            onChange={minimum => setChoice(`all-${minimum}`)} />
          {renderFooter(columns.reduce((a, b) =>
            Date.parse(a.oldest_quote) < Date.parse(b.oldest_quote) ? a : b).oldest_quote)}
        </>
      ) : shown ? (
        <>
          <div className={controls.steps}>
            <span aria-live="polite">
              Chance of reaching each score
              <span className="sr-only">{shown.group.map(c => ` ${c.minimum}% or higher`).join(",")}</span>
            </span>
            <button type="button" aria-label="Show lower scores" disabled={index === 0}
              onClick={() => setChoice(windows[index - 1].value)}>
              <ChevronLeft size={18} aria-hidden />
            </button>
            <button type="button" aria-label="Show higher scores" disabled={index === windows.length - 1}
              onClick={() => setChoice(windows[index + 1].value)}>
              <ChevronRight size={18} aria-hidden />
            </button>
          </div>
          <ScoreTable rows={rows} columns={shown.group} />
          {renderFooter(shown.group.reduce((a, b) =>
            Date.parse(a.oldest_quote) < Date.parse(b.oldest_quote) ? a : b).oldest_quote)}
        </>
      ) : !selected ? children : (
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
