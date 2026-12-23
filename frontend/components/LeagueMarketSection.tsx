"use client";

import Link from "next/link";
import type { LeagueMarket } from "@/lib/api";
import { formatProbability } from "@/lib/api";
import SeriesCard from "./SeriesCard";
import AwardCard from "./AwardCard";
import PropGroupCard from "./PropGroupCard";
import QuantityGroup from "./QuantityGroup";
import { probabilityHeat } from "@/lib/probabilityColors";
import { cleanMarketName, partitionLeagueMarkets } from "@/lib/leagueCards";
import { twoOutcomePair } from "@/lib/twoOutcomeDisplay";
import { earnsSectionHeader, earnsCountChip, type EntityTier } from "@/lib/entityPageChrome";

interface LeagueMarketSectionProps {
  sectionKey: string;
  label: string;
  markets: LeagueMarket[];
  /**
   * How many sections the page is rendering in total, and the tier the BACKEND
   * declared. UX-P062 (#1743), register E1: a header over one card labels a pair
   * rather than organizing a group, and a header needs something to be
   * distinguished FROM. Both are count questions, and the count chip is a stat
   * that spec §3 bans at T1 — so the component is told, never left to guess.
   *
   * Optional so the hub and any other caller keep working unchanged; omitted
   * means "render as before".
   */
  sectionCount?: number;
  tier?: EntityTier | null;
  /**
   * UX-1052 item 8 — leave the yes/no markets to the caller.
   *
   * Alex: *"there is a SECOND Yes/No section at the bottom of the page."* There
   * were three, because this component partitioned its OWN markets and drew its
   * own block, so every section holding a binary grew one (55 in props, 9 in
   * more_markets, 1 in awards — a header over a single row). A page that sets
   * this collects the binaries across all its sections and renders ONE
   * `LeagueBinaryBoard`.
   *
   * Defaults to false so the hub and every other caller behave exactly as
   * before — a silent behaviour change on a caller this queue never looked at
   * is not this queue's to make.
   */
  hoistBinaries?: boolean;
}

const SECTION_EMOJI: Record<string, string> = {
  series: "🏆",
  awards: "🏅",
  props: "📊",
  season_stats: "📈",
  more_markets: "🎲",
};

function MarketCardForSection({ market, sectionKey }: { market: LeagueMarket; sectionKey: string }) {
  switch (sectionKey) {
    case "series":
      return <SeriesCard market={market} />;
    case "awards":
      return <AwardCard market={market} />;
    default:
      return <PropGroupCard market={market} />;
  }
}

/**
 * ── #3964: will the card ABOVE actually draw anything? ──
 *
 * `/sport/boxing/boxing` printed `📋 UPCOMING MATCHES (10)` over empty space.
 * Ten of the twelve markets the `matches` section was handed carry
 * `top_outcomes: []`, every one of the three cards opens by returning null on
 * an empty field, and the header and its chip were counting what the section
 * was HANDED. So the page promised the reader ten matches and drew none.
 *
 * This is the CERT-859 rule one door further along — "the header counts what
 * this section DRAWS, not what it was handed" — and the fix has to live here
 * rather than in the cards, because a component that renders nothing cannot
 * tell its parent it rendered nothing.
 *
 * The thresholds MIRROR the switch above, card for card, and that is the only
 * correct way to write them: `SeriesCard` needs two outcomes to have two sides
 * (`top_outcomes.length < 2 -> null`), `AwardCard` and `PropGroupCard` need
 * one. A single shared `> 0` would keep a bare header over a one-outcome
 * series market, which is the same defect with a different count.
 *
 * Applied to the CARDS bucket only, AFTER `partitionLeagueMarkets`. A ladder
 * and a binary have their own renderers and their own contracts, and a filter
 * ahead of the partition would judge them by a card's.
 */
function sectionCardWillDraw(market: LeagueMarket, sectionKey: string): boolean {
  const needed = sectionKey === "series" ? 2 : 1;
  return (market.top_outcomes?.length ?? 0) >= needed;
}

/**
 * ── UX-P074 (#1860), ruling 047, retrofit 3 ──
 *
 * ONE ROW PER BINARY. "A yes/no market is one question with one answer;
 * rendering it as two rows makes the reader do the arithmetic of noticing that
 * the rows are complements, and invites the eye to read them as two independent
 * markets."
 *
 * The row states the YES side by name, never `top_outcomes[0]` by rank — see
 * `binaryAnswer`, and the 15-of-21 measurement behind it.
 */
function BinaryRow({ market, answer }: { market: LeagueMarket; answer: { probability: number | null; movement: number | null } }) {
  const p = answer.probability;
  const heat = probabilityHeat(p);
  const width = p == null ? 0 : Math.max(2, Math.round(p * 100));
  const yesSide = market.top_outcomes.find((o) => o.name.trim().toLowerCase() === "yes") ?? null;
  const pair = p == null ? null : twoOutcomePair(market.top_outcomes, yesSide, { open: !yesSide?.settled });

  return (
    <Link
      href={`/futures/${market.id}`}
      className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 px-2 -mx-2 rounded-lg hover:bg-surface-elevated/60 transition-colors"
    >
      <span className="flex-1 min-w-[min(100%,11rem)] text-sm text-text-primary break-words">
        {cleanMarketName(market.name)}
      </span>
      {/* A null probability draws NO track at all — never a 0%-wide bar inside a
          visible one, which is the same claim with extra steps (register E2). */}
      {p != null && (
        <span className="hidden sm:block w-24 h-[14px] rounded-md bg-surface-elevated overflow-hidden shrink-0">
          <span className={`block h-full rounded-md ${heat.bar}`} style={{ width: `${width}%` }} />
        </span>
      )}
      {answer.movement != null && Math.abs(answer.movement) >= 0.02 && (
        <span
          className={`text-[10px] font-medium shrink-0 ${answer.movement > 0 ? "text-accent-live" : "text-accent-danger"}`}
        >
          {answer.movement > 0 ? "+" : ""}
          {(answer.movement * 100).toFixed(1)}
        </span>
      )}
      {pair ? (
        <span className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 max-w-full font-mono text-sm tabular-nums text-text-primary">
          <span>
            {pair[0].name} <span className="font-bold">{pair[0].percentText}</span>
          </span>
          <span>
            {pair[1].name} <span className="font-bold">{pair[1].percentText}</span>
          </span>
        </span>
      ) : (
        <span className="w-11 shrink-0 text-right font-mono text-sm font-bold tabular-nums text-text-primary">
          {p == null ? "—" : formatProbability(p, { open: !yesSide?.settled })}
        </span>
      )}
    </Link>
  );
}

export default function LeagueMarketSection({
  sectionKey,
  label,
  markets,
  sectionCount,
  tier,
  hoistBinaries = false,
}: LeagueMarketSectionProps) {
  if (markets.length === 0) return null;

  // ── Ruling 047: three shapes, three shared presentations ──
  // Partitioning happens here rather than inside a card because "what IS this
  // market" is a question about the market, and the answer decides which shared
  // component renders it. Order is preserved within each bucket, so the
  // backend's importance sort still governs.
  const partition = partitionLeagueMarkets(markets);
  const { ladders } = partition;
  // #3964: drop the cards that will render nothing, so `rendered` below — and
  // therefore the header and its chip — count what the reader gets.
  const cards = partition.cards.filter((m) => sectionCardWillDraw(m, sectionKey));
  // UX-1052 item 8: when the page owns the board, this section draws none.
  const binaries = hoistBinaries ? [] : partition.binaries;

  // …and a section whose ONLY content was binaries now has nothing to draw. It
  // must render nothing rather than a bare header over an empty grid — the
  // "header over one card" defect (UX-P062 register E1) with zero cards.
  if (cards.length === 0 && ladders.length === 0 && binaries.length === 0) return null;

  const cols = sectionKey === "series"
    ? "grid-cols-1 sm:grid-cols-2"
    : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3";

  /**
   * ── CERT-859 FOLLOW-UP, `UX-1052-HOISTED-SECTION-COUNTS` ──
   *
   * The header counts what this section DRAWS, not what it was handed. With
   * `hoistBinaries` on, `props` is handed 69 markets and draws 14 of them —
   * a chip reading `(69)` over fourteen cards claims a card the renderer
   * declined to draw, which is the #2646 class and the same rule item 2's
   * prop strip follows.
   *
   * It also decides the HEADER, not only the chip: `awards` is handed 24 and
   * draws 23, but a section handed 24 that draws ONE would have kept a header
   * over a single card — UX-P062 register E1 verbatim, arriving through the
   * back door the hoist opened.
   *
   * `partitionLeagueMarkets` is total — every market lands in exactly one of
   * the three buckets — so with `hoistBinaries` off this is `markets.length`
   * by construction, and the hub and every other caller stay byte-identical.
   */
  const rendered = cards.length + ladders.length + binaries.length;

  // When the caller does not declare a page context, behave exactly as before —
  // a silent behaviour change on every other caller is not this queue's to make.
  const chromeAware = sectionCount != null;
  const showHeader = !chromeAware || earnsSectionHeader(rendered, sectionCount);
  const showChip = !chromeAware || earnsCountChip(tier);

  return (
    <section data-section-key={sectionKey}>
      {showHeader && (
        <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4 flex items-center gap-2">
          <span>{SECTION_EMOJI[sectionKey] || "📋"}</span>
          {label}
          {showChip && (
            <span className="text-text-muted font-normal">({rendered})</span>
          )}
        </h2>
      )}

      {cards.length > 0 && (
        <div className={`grid ${cols} gap-3`}>
          {cards.map((m) => (
            <MarketCardForSection key={m.id} market={m} sectionKey={sectionKey} />
          ))}
        </div>
      )}

      {/* Date ladders — the SHARED Quantity kernel, one continuous question in
          date order, whole ladder. `wideLabels` is the "by WHEN" variant L2-119
          built for exactly this shape. */}
      {ladders.length > 0 && (
        <div className={`grid ${cols} gap-3 ${cards.length > 0 ? "mt-3" : ""}`} data-league-block="ladders">
          {ladders.map(({ market, ladder }) => (
            <QuantityGroup
              key={market.id}
              title={cleanMarketName(market.name)}
              rungs={ladder.rungs}
              hint={ladder.hint ?? undefined}
              wideLabels
            />
          ))}
        </div>
      )}

      {binaries.length > 0 && (
        <div
          className={`rounded-2xl border border-surface-border bg-surface-card px-4 py-2 ${cards.length > 0 || ladders.length > 0 ? "mt-3" : ""}`}
          data-league-block="binaries"
        >
          <div className="flex items-center gap-2 pb-2 mb-1 border-b border-surface-elevated">
            <span className="text-xs font-semibold uppercase tracking-wide text-text-muted">
              Yes / no
            </span>
          </div>
          <div className="divide-y divide-surface-border/60">
            {binaries.map(({ market, answer }) => (
              <BinaryRow key={market.id} market={market} answer={answer} />
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
