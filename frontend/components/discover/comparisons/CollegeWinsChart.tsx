import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import styles from "./collegeWins.module.css";

export type CollegeWins = {
  kind: "college_wins";
  source: "kalshi";
  year: number;
  thresholds: [24, 27];
  oldest_quote: string;
  expires_at: string;
  rows: {
    name: string;
    market_id: string;
    outcome_ids: [string, string];
    probabilities: [number, number];
  }[];
};

export function CollegeWinsChart({ card }: { card: CollegeWins }) {
  return (
    <ul className={styles.schools} aria-label="Chance of reaching each win total">
      {card.rows.map(row => (
        <li key={row.market_id}>
          <Link prefetch={false} href={`/futures/${row.market_id}`}>
            <span className={styles.school}>{row.name} <ArrowUpRight size={14} aria-hidden /></span>
            {card.thresholds.map((target, i) => (
              <span className={styles.winLine} key={row.outcome_ids[i]}>
                <span>{target}+<span className="sr-only"> wins, </span></span>
                <span aria-hidden className={styles.winTrack}>
                  <span style={{ width: row.probabilities[i] * 100 + "%" }} />
                </span>
                <strong>{formatProbabilityPercent(row.probabilities[i])}</strong>
              </span>
            ))}
          </Link>
        </li>
      ))}
    </ul>
  );
}
