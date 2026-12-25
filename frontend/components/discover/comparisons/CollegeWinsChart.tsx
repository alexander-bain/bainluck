import Image from "next/image";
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

// Exact school labels from discover_college_wins. Check the complete ESPN
// paths against the men's tournament capture in the test, including Duke's
// separate GUID path. Never infer a college logo from a city or pro team.
const crests = new Map([
  ["Arizona", "/i/teamlogos/ncaa/500/12.png"],
  ["Arkansas", "/i/teamlogos/ncaa/500/8.png"],
  ["Duke", "/guid/c2fd06bd-1300-3f36-83e0-797e6dbba11f/logos/default.png"],
  ["Gonzaga", "/i/teamlogos/ncaa/500/2250.png"],
  ["Illinois", "/i/teamlogos/ncaa/500/356.png"],
  ["Kansas", "/i/teamlogos/ncaa/500/2305.png"],
  ["Louisville", "/i/teamlogos/ncaa/500/97.png"],
  ["UCLA", "/i/teamlogos/ncaa/500/26.png"],
  ["Virginia", "/i/teamlogos/ncaa/500/258.png"],
]);

function School({ name }: { name: string }) {
  const path = crests.get(name);
  return (
    <span className={styles.school}>
      {path && (
        <Image
          key={path}
          unoptimized
          src={"https://a.espncdn.com" + path}
          width={28}
          height={28}
          alt=""
          onError={event => { event.currentTarget.hidden = true; }}
        />
      )}
      {name} <ArrowUpRight size={14} aria-hidden />
    </span>
  );
}

export function CollegeWinsChart({ card }: { card: CollegeWins }) {
  return (
    <ul className={styles.schools} aria-label="Chance of reaching each win total">
      {card.rows.map(row => (
        <li key={row.market_id}>
          <Link prefetch={false} href={`/futures/${row.market_id}`}>
            <School name={row.name} />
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
