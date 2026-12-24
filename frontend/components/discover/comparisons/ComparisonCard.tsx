import Link from "next/link";
import { ArrowUpRight, ChartColumn, Clapperboard, ListOrdered } from "lucide-react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import styles from "./comparisons.module.css";

type Base = {
  source: "kalshi" | "polymarket";
  expires_at: string;
  oldest_quote: string | null;
};
type Podium = Base & {
  kind: "podium";
  title: string;
  market_ids: string[];
  rows: { name: string; outcome_ids: string[]; probabilities: number[] }[];
};
type Subject = { name: string; market_id: string; low: number; high: number };
type Ladder = Base & {
  kind: "shared_ladder";
  period: string;
  axis: [number, number];
} & (
  | { measure: "rotten tomatoes score"; method: "peak_quoted_bin"; rows: (Subject & { band_probability: number })[] }
  | { measure: "revenue"; method: "linear_quartiles"; rows: (Subject & { median: number })[] }
);
export type Comparison = Podium | Ladder;

export function comparisonId(card: Comparison) {
  const ids = card.kind === "podium" ? card.market_ids : card.rows.map(row => row.market_id);
  return [card.source, ...ids].join("/");
}

const month = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
const stamp = new Intl.DateTimeFormat("en-US", {
  month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: "UTC", hourCycle: "h23",
});

function RankTable({ card }: { card: Podium }) {
  const best = card.market_ids.map((_, col) => Math.max(...card.rows.map(row => row.probabilities[col])));
  return (
    <table className={styles.table} aria-label="Chance of finishing in each position">
      <thead>
        <tr>
          <th scope="col">Contender</th>
          {card.market_ids.map((id, index) => (
            <th scope="col" key={id}>
              <Link prefetch={false} href={`/futures/${id}`} aria-label={`Open market for rank ${index + 1}`}>
                #{index + 1} <ArrowUpRight size={13} aria-hidden />
              </Link>
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {card.rows.map(row => (
          <tr key={row.outcome_ids.join("/")}>
            <th scope="row">{row.name}</th>
            {row.probabilities.map((p, index) => (
              <td key={row.outcome_ids[index]}>
                <Link
                  href={`/futures/${card.market_ids[index]}`}
                  prefetch={false}
                  aria-label={`${row.name}, rank ${index + 1}, ${formatProbabilityPercent(p)}`}
                  className={p > 0 && p === best[index] ? styles.leader : undefined}
                >
                  {formatProbabilityPercent(p)}
                </Link>
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// Values from the server are in millions of USD. Keep each chart on one unit.
function dollars(value: number) {
  // Drop interpolation noise before rounding a $5M midpoint to $10M.
  // Keep the original unrounded values for positioning on the axis.
  const billions = Number((value / 1000).toPrecision(14));
  return "$" + billions.toLocaleString("en-US", { maximumFractionDigits: 2 }) + "B";
}

function LadderChart({ card }: { card: Ladder }) {
  const scores = card.method === "peak_quoted_bin";
  const [min, max] = card.axis;
  const pos = (x: number) => ((x - min) / (max - min)) * 100;
  return (
    <>
      <div className={styles.labels}>
        <span>{scores ? "Most likely quoted score" : "Middle 50% range"}</span>
        <span>{scores ? "Chance" : "Median"}</span>
      </div>
      <ul className={styles.rows}>
        {card.rows.map(row => {
          const score = "band_probability" in row;
          const range = score
            ? (row.low === row.high ? `${row.low}%` : `${row.low}–${row.high}%`)
            : `${dollars(row.low)} – ${dollars(row.high)}`;
          return (
            <li key={row.market_id}>
              <Link prefetch={false} href={`/futures/${row.market_id}`}>
                <span className={styles.subject}>{row.name} <ArrowUpRight size={13} aria-hidden /></span>
                <span className={styles.range}>{range}</span>
                <strong>{score ? formatProbabilityPercent(row.band_probability) : dollars(row.median)}</strong>
                <span className={styles.track} aria-hidden>
                  <span className={styles.band} style={{ left: pos(row.low) + "%", right: 100 - pos(row.high) + "%" }} />
                  {!score && <span className={styles.dot} style={{ left: pos(row.median) + "%" }} />}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
      <div className={styles.axis} aria-hidden>
        {[min, (min + max) / 2, max].map(n => <span key={n}>{scores ? n + "%" : dollars(n)}</span>)}
      </div>
    </>
  );
}

export function ComparisonCard({ card }: { card: Comparison }) {
  const podium = card.kind === "podium";
  const scores = !podium && card.method === "peak_quoted_bin";
  const Icon = podium ? ListOrdered : scores ? Clapperboard : ChartColumn;
  const title = podium ? card.title : scores ? "Rotten Tomatoes scores" : "Quarterly revenue";
  return (
    <article className={styles.card} aria-label={title}>
      <div className={styles.caption}>
        <span><Icon size={16} aria-hidden />{podium ? "Podium" : scores ? "Movies" : "Earnings"}</span>
        {card.source === "kalshi" ? "Kalshi" : "Polymarket"}
      </div>
      <h3>{title}</h3>
      <p className={styles.detail}>
        {podium ? "Chance of finishing first, second or third."
          : scores ? `Settles in ${month.format(new Date(card.period + "-01T00:00:00Z"))}`
          : `${card.period.toUpperCase()} · Estimated in US dollars`}
      </p>
      {podium ? <RankTable card={card} /> : <LadderChart card={card} />}
      <footer>
        {card.oldest_quote ? `Earliest price check · ${stamp.format(new Date(card.oldest_quote))} UTC` : "Quote times unavailable"}
      </footer>
    </article>
  );
}
