/** The "Other markets" side card on /politics.
 *
 *  Lifted out of `app/politics/page.tsx` by #3700, following the UX-P187
 *  precedent and for the same reason: a Next.js route file may only export the
 *  reserved names, so nothing declared inside one can be driven by a test.
 *  Exporting it in place fails `npm run typecheck` at
 *  `.next/types/app/politics/page.ts`.
 *
 *  Moved verbatim apart from the label, which is the fix.
 */
import Link from "next/link";
import type { PoliticsMarketRow } from "@/lib/api";
import { twoOutcomePair } from "@/lib/twoOutcomeDisplay";
import { formatOpenPercent } from "@/lib/probabilityDisplay";
import s from "@/app/politics/politics.module.css";

export function SideMarketCard({ market }: { market: PoliticsMarketRow }) {
  const leader = market.top_outcomes?.[0];

  // #3700 — the label names the outcome the NUMBER beside it belongs to, and
  // it comes from the payload rather than from a threshold.
  const label = leader?.name || "—";
  // Decision 659 — when a side market has two outcomes, print both percentages
  // each beside its outcome (PoliticsMarketRow stores probabilities on 0–100).
  const pair =
    market.top_outcomes?.length === 2
      ? twoOutcomePair(
          market.top_outcomes.map((o) => ({
            name: o.name,
            probability: o.prob != null ? o.prob / 100 : null,
            rendered_percent: o.rendered_percent,
          })),
          null,
          {
            outcomeCount: market.outcome_count,
            mutuallyExclusive: market.mutually_exclusive,
            open: true,
          },
        )
      : null;

  return (
    <Link href={`/futures/${market.market_id}`}>
      <div className={s.sideCard}>
        <div className={s.sideQ}>{market.q}</div>
        {pair ? (
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "baseline", gap: "4px 12px" }}>
            <span style={{ fontSize: 13, fontWeight: 500, color: "var(--text-primary)" }}>
              {pair[0].name}{" "}
              <span className={s.probNum} style={{ fontSize: 15, color: "var(--text-primary)" }}>
                {pair[0].percentText}
              </span>
            </span>
            <span style={{ fontSize: 13, fontWeight: 500, color: "var(--text-primary)" }}>
              {pair[1].name}{" "}
              <span className={s.probNum} style={{ fontSize: 15, color: "var(--text-primary)" }}>
                {pair[1].percentText}
              </span>
            </span>
          </div>
        ) : (
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8 }}>
            <span style={{ fontSize: 13, fontWeight: 500, color: "var(--text-secondary)" }}>
              {label}
            </span>
            <span className={s.probNum} style={{ fontSize: 16, color: "var(--text-primary)" }}>
              {formatOpenPercent(market.prob)}
            </span>
          </div>
        )}
      </div>
    </Link>
  );
}
