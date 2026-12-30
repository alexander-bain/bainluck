import Link from "next/link";
import { ArrowUpRight, Award, Film } from "lucide-react";
import { verifiedFilmPosterUrl, type FilmPosterArt } from "@/lib/discover/filmPosterArt";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { readerStamp } from "@/lib/readerClock";
import { FilmPosterThumb } from "../FilmPosterThumb";
import styles from "./comparisons.module.css";
import counts from "./awardCounts.module.css";

export type AwardCount = {
  kind: "award_count";
  source: "kalshi";
  measure: "oscar_nominations" | "golden_globe_wins";
  year: number;
  edition: string;
  expires_at: string;
  oldest_quote: string | null;
  threshold: number;
  axis: [number, number];
  rows: {
    name: string;
    market_id: string;
    outcome_id: string;
    low: number;
    median: number;
    high: number;
    probability: number;
    art?: FilmPosterArt;
  }[];
};

export function AwardCountCard({ card }: { card: AwardCount }) {
  const wins = card.measure === "golden_globe_wins";
  const title = wins ? "Golden Globe wins" : "Oscar nominations";
  const posters = card.rows.map(({ art }) =>
    art?.detail === String(card.year - 1) && verifiedFilmPosterUrl(art) ? art : null
  );
  const illustrated = posters.some(Boolean);
  const [min, max] = card.axis;
  const position = (x: number) => ((x - min) / (max - min)) * 100;
  const oldest = card.oldest_quote ? new Date(card.oldest_quote) : null;
  return (
    <article className={styles.card} aria-label={title}>
      <div className={styles.caption}>
        <span><Award size={16} aria-hidden />Awards</span>
        {illustrated && <div>Posters by TMDB</div>}
        Kalshi
      </div>
      <h3>{title}</h3>
      <p className={styles.detail}>
        {wins ? card.edition + " Golden Globes" : "Academy Awards"} · {card.year}
      </p>
      <div className={styles.labels}>
        <span>Median · Middle 50%</span>
        <span>Chance of {card.threshold}+</span>
      </div>
      <ul className={styles.rows + " " + counts.awards + (illustrated ? " " + counts.illustrated : "")}>
        {card.rows.map((row, i) => (
          <li key={row.market_id}>
            <Link
              prefetch={false}
              href={`/futures/${row.market_id}`}
              aria-label={`${row.name}, median ${row.median}, middle 50% from ${row.low} to ${row.high}, ` +
                `${formatProbabilityPercent(row.probability)} chance of ${card.threshold} or more ${title}`}
            >
              <span className={styles.subject + " " + counts.label}>{row.name} <ArrowUpRight size={13} aria-hidden /></span>
              <span className={styles.range + " " + counts.label}>
                <b>{row.median}</b> · {row.low === row.high ? row.low : row.low + "–" + row.high}
              </span>
              <strong>{formatProbabilityPercent(row.probability)}</strong>
              {illustrated && (
                <span className={counts.poster} aria-hidden>
                  <Film size={15} />
                  <FilmPosterThumb art={posters[i]} />
                </span>
              )}
              <span className={styles.track} aria-hidden>
                {row.low !== row.high && (
                  <span className={styles.band}
                    style={{ left: position(row.low) + "%", right: 100 - position(row.high) + "%" }} />
                )}
                <span className={styles.dot} style={{ left: position(row.median) + "%" }} />
              </span>
            </Link>
          </li>
        ))}
      </ul>
      <div className={styles.axis + " " + counts.ticks} aria-hidden>
        {Array.from({ length: max - min + 1 }, (_, index) => index + min)
          .filter(n => max <= 6 || n === min || n === max || n % Math.ceil(max / 4) === 0)
          .map(n => <span key={n} style={{ left: position(n) + "%" }}>{n}</span>)}
      </div>
      <footer>
        {oldest && Number.isFinite(oldest.getTime())
          ? "Oldest update · " + readerStamp(oldest)
          : "Update time unavailable"}
      </footer>
    </article>
  );
}
