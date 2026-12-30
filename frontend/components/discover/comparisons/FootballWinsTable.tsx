import Image from "next/image";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { ESPN_TEAM_IDS, espnTeamLogoUrl } from "@/lib/images";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import styles from "./footballWins.module.css";

export type FootballWins = {
  kind: "football_wins";
  source: "kalshi";
  year: number;
  thresholds: [9, 10, 11];
  oldest_quote: string;
  expires_at: string;
  rows: {
    name: string;
    city: string;
    market_id: string;
    outcome_ids: [string, string, string];
    probabilities: [number, number, number];
  }[];
};

export function FootballWinsTable({ card }: { card: FootballWins }) {
  return (
    <table className={styles.wins} aria-label="Chance of reaching each win total">
      <thead>
        <tr>
          <th scope="col">Team</th>
          {card.thresholds.map(n => <th key={n} scope="col">{n}+</th>)}
        </tr>
      </thead>
      <tbody>
        {card.rows.map(row => {
          const fullName = row.city + " " + row.name;
          const team = ESPN_TEAM_IDS[fullName.toLowerCase()];
          return (
            <tr key={row.market_id}>
              <th scope="row">
                <Link prefetch={false} href={`/futures/${row.market_id}`} aria-label={fullName}>
                  {team?.sport === "nfl" && (
                    <Image
                      unoptimized
                      key={team.id}
                      src={espnTeamLogoUrl(team.id, "nfl")}
                      width={27}
                      height={27}
                      alt=""
                      onError={event => { event.currentTarget.hidden = true; }}
                    />
                  )}
                  <span>{row.name} <ArrowUpRight aria-hidden size={12} /></span>
                </Link>
              </th>
              {row.probabilities.map((p, i) => (
                <td key={row.outcome_ids[i]}>
                  <span>{formatProbabilityPercent(p)}</span>
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
