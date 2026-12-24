import Image from "next/image";
import Link from "next/link";
import { ArrowUpRight, Trophy } from "lucide-react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { readerStamp } from "@/lib/readerClock";
import { seasonClub } from "./seasonClubs";
import styles from "./comparisons.module.css";
import season from "./seasonTotals.module.css";

export type SeasonTotal = {
  kind: "season_total";
  source: "kalshi";
  measure: "nba_wins" | "nhl_points";
  year: number;
  expires_at: string;
  oldest_quote: string | null;
  threshold: number;
  axis: [number, number];
  rows: {
    name: string;
    market_id: string;
    outcome_id: string;
    probability: number;
    low: number;
    high: number;
    band_probability: number;
    band_outcome_ids: [string, string];
  }[];
};

export function SeasonTotalsCard({ card }: { card: SeasonTotal }) {
  const nba = card.measure === "nba_wins";
  const title = nba ? "NBA win totals" : "NHL point totals";
  const unit = nba ? "wins" : "points";
  const [min, max] = card.axis;
  const position = (n: number) => ((n - min) / (max - min)) * 100;
  const oldest = card.oldest_quote ? new Date(card.oldest_quote) : null;
  // Keep the quoted target on the scale even with widely separated teams.
  const step = 5 * Math.ceil((max - min) / 30);
  const ticks = Array.from({ length: (max - min) / 5 + 1 }, (_, i) => min + i * 5)
    .filter(n => (n - card.threshold) % step === 0);
  return (
    <article className={styles.card} aria-label={title}>
      <div className={styles.caption}>
        <span><Trophy size={16} aria-hidden />Sports</span>
        Kalshi
      </div>
      <h3>{title}</h3>
      <p className={styles.detail}>
        {card.year - 1}–{String(card.year).slice(-2)} season · Selected teams
      </p>
      <div className={styles.labels}>
        <span>Most likely {nba ? "5-win" : "5-point"} range</span>
        <span>Chance of {card.threshold}+</span>
      </div>
      <ul className={styles.rows + " " + season.teams}>
        {card.rows.map(row => {
          const club = seasonClub(card.measure, row.name);
          const label = club?.name ?? row.name;
          const band = formatProbabilityPercent(row.band_probability);
          const chance = formatProbabilityPercent(row.probability);
          return (
            <li key={row.market_id}>
              <Link
                className={club ? season.withLogo : undefined}
                prefetch={false}
                href={`/futures/${row.market_id}`}
                aria-label={`${label}, ${band} chance of ${row.low} to ${row.high} ${unit}, ` +
                  `${chance} chance of ${card.threshold} or more ${unit}`}
              >
                <span className={styles.subject + " " + season.label}>{label} <ArrowUpRight size={13} aria-hidden /></span>
                <span className={styles.range + " " + season.label}>{row.low}–{row.high} {unit} · {band}</span>
                <strong>{chance}</strong>
                {club && (
                  <Image
                    unoptimized
                    key={club.logo}
                    className={season.crest}
                    src={club.logo}
                    alt=""
                    loading="lazy"
                    decoding="async"
                    width={30}
                    height={30}
                    onError={event => { event.currentTarget.hidden = true; }}
                  />
                )}
                <span className={styles.track} aria-hidden>
                  <span className={styles.band}
                    style={{ left: position(row.low) + "%", right: 100 - position(row.high + 1) + "%" }} />
                  <span className={styles.dot} style={{ left: position(card.threshold) + "%" }} />
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
      <div className={styles.axis + " " + season.ticks} aria-hidden>
        {ticks.map(n => (
          <span key={n} style={{ left: position(n) + "%" }}>
            {n === card.threshold ? <b>{n}+</b> : n}
          </span>
        ))}
      </div>
      <footer>
        {oldest && Number.isFinite(oldest.getTime())
          ? "Oldest update · " + readerStamp(oldest)
          : "Update time unavailable"}
      </footer>
    </article>
  );
}
