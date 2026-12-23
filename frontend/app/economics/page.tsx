"use client";

import Link from "next/link";
import useSWR from "swr";
import ErrorBoundary from "@/components/ErrorBoundary";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import {
  SectionHeader, Card, MarketRow, FooterNote,
  ProbNum, ProbBar, Histogram, Delta, probColor, orderNumericBuckets,
  formatFedHeatmapCell, filterMonotoneLadderRows,
} from "@/components/economics/atoms";
import ErrorState from "@/components/ErrorState";
import EconomicsSkeleton from "@/components/skeletons/EconomicsSkeleton";
import { fetchEconomics } from "@/lib/api";
import { heatmapMinWidth, ratePathHeading } from "@/lib/fedRatePath";
import { formatServedPercent } from "@/lib/probabilityDisplay";
import type { EconData, EconDistribution } from "@/lib/api";
import EconomicsAtlasView from "@/components/economics/EconomicsAtlasView";
import { useAtlasPageOptIn } from "@/components/atlas/CategoryAtlasComponents";

// ---------------------------------------------------------------------------
// Fed Heatmap Section
// ---------------------------------------------------------------------------

function econMarketHref(marketId: number | null | undefined): string | null {
  return typeof marketId === "number" && Number.isInteger(marketId) && marketId > 0
    ? `/futures/${marketId}`
    : null;
}

function FedHeatmap({ meetings }: { meetings: any[] }) {
  if (!meetings.length) return null;

  const allLabels = new Set<string>();
  meetings.forEach(m => m.dist?.forEach((d: any) => allLabels.add(d[1])));
  const rates = orderNumericBuckets(Array.from(allLabels).map((r) => [0, r] as [number, string]))
    .map(([, r]) => r)
    .reverse();

  const get = (m: any, r: string) => {
    const found = m.dist?.find((d: any) => d[1] === r);
    return found ? found[0] : 0;
  };

  const cellColor = (p: number) => {
    if (p === 0) return "#FAFBFC";
    const intensity = Math.min(1, p / 60);
    return `rgba(16, 185, 129, ${0.08 + intensity * 0.72})`;
  };

  return (
    <div>
      <div className="text-[11px] text-text-secondary mb-2.5 font-mono">
        Probability heatmap · Darker = more likely
      </div>
      <div className="overflow-x-auto">
        <div style={{
          display: "grid",
          gridTemplateColumns: `70px repeat(${meetings.length}, 1fr)`,
          gap: 2,
          // #9856: the floor scales with the column count — see heatmapMinWidth.
          minWidth: heatmapMinWidth(meetings.length),
        }}>
          <div />
          {meetings.map((m: any, i: number) => {
            const href = econMarketHref(m.market_id);
            const headerInner = (
              <>
                <div className="text-[11px] font-semibold text-text-secondary group-hover:underline">{m.mo || m.date}</div>
                <div className="font-mono text-[9px] text-text-muted">{m.date}</div>
              </>
            );
            return href ? (
              <Link
                key={i}
                href={href}
                data-testid="fed-heatmap-meeting-link"
                className="group block text-center pb-1.5 rounded hover:bg-surface-secondary/60 transition-colors"
              >
                {headerInner}
              </Link>
            ) : (
              <div key={i} className="text-center pb-1.5">
                {headerInner}
              </div>
            );
          })}
          {rates.map(r => (
            <div key={r} className="contents">
              <div className="font-mono text-[10px] text-text-secondary text-right pr-2 flex items-center justify-end" style={{ height: 38 }}>
                {r}
              </div>
              {meetings.map((m: any, mi: number) => {
                const prob = get(m, r);
                const modal = m.dist?.reduce((best: number, d: any, i: number) =>
                  d[0] > (m.dist[best]?.[0] || 0) ? i : best, 0) || 0;
                const isModal = m.dist?.[modal]?.[1] === r;
                const href = econMarketHref(m.market_id);
                const cellText = formatFedHeatmapCell(prob, Boolean(m.resolved));
                const cellStyle = {
                  height: 38,
                  background: cellColor(prob),
                  border: isModal ? "1.5px solid var(--accent-brand)" : "1px solid var(--surface-border)",
                  color: prob >= 30 ? "#064E3B" : prob >= 10 ? "var(--text-secondary)" : "var(--text-muted)",
                };
                return href ? (
                  <Link
                    key={mi}
                    href={href}
                    data-testid="fed-heatmap-cell-link"
                    aria-label={`${m.mo || m.date} FOMC ${r}: ${cellText || formatServedPercent(prob)}`}
                    className="flex items-center justify-center rounded font-mono text-[11px] font-semibold hover:opacity-85 transition-opacity"
                    style={cellStyle}
                  >
                    {cellText}
                  </Link>
                ) : (
                  <div
                    key={mi}
                    className="flex items-center justify-center rounded font-mono text-[11px] font-semibold"
                    style={cellStyle}
                  >
                    {cellText}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function RateCutsChart({ cuts }: { cuts: [number, string][] }) {
  if (!cuts.length) return null;
  const orderedCuts = orderNumericBuckets(cuts);
  // Floor the divisor: an all-zero field makes prob/max NaN, which the browser
  // drops from the style declaration silently — no error, no bar.
  const max = Math.max(...orderedCuts.map(c => c[0]), 0.1);
  return (
    <div className="flex flex-col gap-2 mt-2">
      {orderedCuts.map(([prob, label], i) => {
        const w = (prob / max) * 100;
        const col = probColor(prob);
        const isModal = prob === max;
        return (
          <div key={i} className="grid items-center gap-2" style={{ gridTemplateColumns: "60px 1fr 40px" }}>
            <span className={`text-xs ${isModal ? "font-semibold text-text-primary" : "font-medium text-text-secondary"}`}>
              {label}
            </span>
            <div className="h-2 bg-surface-secondary rounded-full overflow-hidden">
              <div className="h-full rounded-full" style={{ width: `${w}%`, background: col }} />
            </div>
            <span className="font-mono text-xs font-semibold text-right" style={{ color: col }}>
              {formatServedPercent(prob)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Wide markets — the ones too multi-outcome for a Market row
// ---------------------------------------------------------------------------

/** Cumulative "at least X" thresholds. Each row is an independent probability
 *  of clearing its own bar, so they legitimately sum past 100% and are scaled
 *  against 100, never against each other. */
function ThresholdLadder({
  rows,
  reachedLabels,
}: {
  rows: [number, string][];
  reachedLabels?: string[];
}) {
  const reachedSet = new Set((reachedLabels ?? []).map((s) => s.trim()));
  const ordered = filterMonotoneLadderRows(orderNumericBuckets(rows), reachedSet);
  const rightColWidth = reachedSet.size > 0 ? "68px" : "44px";
  return (
    <div className="flex flex-col gap-1.5 mt-1">
      {ordered.map(([prob, label], i) => {
        const isReached = reachedSet.has(label.trim());
        const col = isReached ? "#10B981" : probColor(prob);
        const displayPct = isReached
          ? "✓ Reached"
          : formatServedPercent(prob);
        return (
          <div
            key={i}
            className="grid items-center gap-2"
            style={{ gridTemplateColumns: `1fr 82px ${rightColWidth}` }}
          >
            <span className="text-[12px] text-text-secondary leading-snug min-w-0 truncate">{label}</span>
            <div className="h-[5px] bg-surface-secondary rounded-full overflow-hidden">
              <div
                className="h-full rounded-full"
                style={{
                  width: isReached ? "100%" : `${Math.min(100, Math.max(prob, 1.5))}%`,
                  background: col,
                  opacity: isReached ? 0.5 : 1,
                }}
              />
            </div>
            <span
              className="font-mono text-[12px] font-semibold text-right whitespace-nowrap"
              style={{ color: isReached ? "var(--text-secondary)" : col }}
            >
              {displayPct}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function DistributionCard({ dist }: { dist: EconDistribution }) {
  if (!dist.rows.length) return null;
  const isLadder = dist.kind === "ladder";
  const href = econMarketHref(dist.market_id);
  const card = (
    <Card className={href ? "group-hover:border-text-muted/40 transition-colors" : ""}>
      <div className="flex items-start justify-between gap-3 mb-3">
        <div className="text-[13px] font-semibold text-text-primary leading-snug group-hover:underline">{dist.q}</div>
      </div>
      {isLadder
        ? <ThresholdLadder rows={dist.rows} reachedLabels={dist.reached_labels} />
        : <Histogram buckets={dist.rows} color="#10B981" />}
      <FooterNote
        left={isLadder ? "Chance of clearing each threshold" : `${dist.rows.length} brackets`}
        right={isLadder ? "Thresholds overlap" : "Modal bracket highlighted"}
      />
    </Card>
  );
  return href ? (
    <Link href={href} data-testid="econ-distribution-card-link" className="group block">
      {card}
    </Link>
  ) : (
    card
  );
}

// ---------------------------------------------------------------------------
// Main Page
// ---------------------------------------------------------------------------

export default function EconomicsPage() {
  usePageTracking({ pageType: "economics", pageTitle: "Economics Dashboard" });
  useScrollDepth({ pageType: "economics" });
  useEngagementTime({ pageType: "economics" });

  const atlasEnabled = useAtlasPageOptIn();

  const { data, error } = useSWR("economics-data", fetchEconomics, { refreshInterval: 60000 });

  if (error || (data as { error?: string } | undefined)?.error) return (
    <div className="max-w-7xl mx-auto">
      <ErrorState message="Failed to load economics data" onRetry={() => window.location.reload()} />
    </div>
  );

  if (!data) return (
    <div className="max-w-7xl mx-auto">
      <EconomicsSkeleton />
    </div>
  );

  if (atlasEnabled) {
    return (
      <ErrorBoundary fallback={<div className="p-8 text-center"><h2>Something went wrong</h2><button onClick={() => window.location.reload()} className="mt-2 text-sm text-accent-brand hover:underline">Reload page</button></div>}>
        <div className="-mx-3 md:-mx-6 -mt-4 bg-surface-deep">
          <EconomicsAtlasView data={data} />
          <footer className="border-t border-surface-border bg-surface-card">
            <div className="max-w-7xl mx-auto px-4 md:px-6 py-7 flex items-center justify-between flex-wrap gap-3 text-xs text-text-muted">
              <span>Prediction market data · Not financial advice.</span>
              <span className="font-mono">bainluck.com/economics</span>
            </div>
          </footer>
        </div>
      </ErrorBoundary>
    );
  }

  const t = data.themes;

  return (
    <ErrorBoundary fallback={<div className="p-8 text-center"><h2>Something went wrong</h2><button onClick={() => window.location.reload()} className="mt-2 text-sm text-accent-brand hover:underline">Reload page</button></div>}>
    <div className="-mx-3 md:-mx-6 -mt-4 bg-surface-deep">
      {/* Hero */}
      <div className="px-4 md:px-6 pt-10 pb-8" style={{ maxWidth: 1440, margin: "0 auto" }}>
        <div className="flex items-center gap-3 mb-4">
          <span className="inline-flex items-center gap-2 text-xs font-medium px-3 py-1 rounded-full bg-green-50 text-green-700 border border-green-200">
            <span className="w-1.5 h-1.5 rounded-full bg-green-500" />
            Economics markets
          </span>
          <span className="font-mono text-xs text-text-muted">
            {data.total_markets.toLocaleString()} active markets
          </span>
        </div>
        <h1 className="text-[42px] md:text-[56px] font-semibold text-text-primary leading-[1.1] tracking-tight">
          What do markets think about{" "}
          <span className="italic text-accent-brand" style={{ fontFamily: "'Georgia', serif" }}>the economy</span>?
        </h1>
        <p className="text-base text-text-secondary mt-4 max-w-[640px]">
          {data.total_markets.toLocaleString()} economic prediction markets translated into
          plain probabilities. Rates, inflation, jobs, GDP — no odds, just percentages.
        </p>
      </div>

      <div className="px-4 md:px-6 pb-16" style={{ maxWidth: 1440, margin: "0 auto" }}>

        {/* Fed Rates */}
        {t.fed && t.fed.count > 0 && (
          <section className="mb-12">
            <SectionHeader
              kicker="Federal Reserve"
              title="Rate-path dot plot — but from markets, not the Fed"
              meta={`${t.fed.fomc_meetings?.length || 0} FOMC meetings`}
              count={t.fed.count}
            />
            <div className="grid md:grid-cols-[1.6fr_1fr] gap-3.5">
              {/* min-w-0: this card is a GRID ITEM, and a grid item's default
                  `min-width: auto` floors its track at the min-content of its
                  whole subtree — here, FedHeatmap's `minWidth` heatmap (then a
                  fixed 500; #9856 scales it by column). So
                  the track grew to 500px on a phone and took the document with
                  it (#4651: /economics measured 558px wide at a 390px viewport).
                  FedHeatmap's own `overflow-x-auto` scroller cannot save itself
                  — min-width:0 on the scroller measured no change at all. The
                  shrink has to be permitted on the ITEM or it never happens. */}
              <Card className="min-w-0">
                <div className="flex justify-between items-start mb-4">
                  <div>
                    {/* #2870: derived from the columns below, never written by
                        hand — the literal said "2026" over three 2027 meetings
                        for eleven days. */}
                    <h3 className="text-xl font-semibold text-text-primary">
                      {ratePathHeading(t.fed.fomc_meetings)}
                    </h3>
                    <p className="text-[13px] text-text-secondary mt-1">
                      Market-implied probability of each Fed funds bracket
                    </p>
                  </div>
                </div>
                <FedHeatmap meetings={t.fed.fomc_meetings || []} />
                <FooterNote left="Each column = one FOMC meeting" right="Resolves post-FOMC" />
              </Card>
              <div className="flex flex-col gap-3.5">
                {t.fed.rate_cuts && t.fed.rate_cuts.length > 0 && (() => {
                  const cutsHref = econMarketHref(t.fed.rate_cuts_market_id);
                  const cutsCard = (
                    <Card className={cutsHref ? "group-hover:border-text-muted/40 transition-colors" : ""}>
                      <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-1.5 group-hover:underline">
                        How many cuts in 2026?
                      </div>
                      <RateCutsChart cuts={t.fed.rate_cuts as [number, string][]} />
                      <FooterNote left="Modal outcome highlighted" />
                    </Card>
                  );
                  return cutsHref ? (
                    <Link href={cutsHref} data-testid="econ-rate-cuts-card-link" className="group block">
                      {cutsCard}
                    </Link>
                  ) : (
                    cutsCard
                  );
                })()}
                {t.fed.side_markets && t.fed.side_markets.length > 0 && (
                  <Card>
                    <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                      Side markets
                    </div>
                    {t.fed.side_markets.map((m: any, i: number) => (
                      <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                    ))}
                  </Card>
                )}
              </div>
            </div>
          </section>
        )}

        {/* Inflation */}
        {t.inflation && t.inflation.count > 0 && (
          <section className="mb-12">
            {/* Not "CPI releases": the branch feeding this card admits any
                market whose name carries "cpi" OR "inflation", so South
                Africa's August print, euro-area annual inflation and headline
                PCE have always been eligible for it. Ordering the blocks by
                release date (#2564) puts one of them first instead of leaving
                it to row order, which makes a title naming only CPI a claim the
                card's own first row contradicts. Widened to what it draws
                rather than narrowing the pool by country, which no field on the
                market states. */}
            <SectionHeader
              kicker="Inflation & Consumer Prices"
              title="Inflation releases · Market expectations"
              count={t.inflation.count}
            />
            <div className="grid md:grid-cols-[1.6fr_1fr] gap-3.5">
              <Card>
                {t.inflation.cpi_releases?.map((cpi: any, i: number) => (
                  <div key={i} className="py-3 border-b border-surface-secondary last:border-0">
                    <div className="flex items-start justify-between gap-2 mb-2">
                      {/* The question, not the month. Three blocks headed `Dec`
                          were US CPI for 2030, 2034 and 2036, and a block
                          headed `Sep` was Argentina's — #2564. `mo` is the
                          short period hint and stays as the fallback. */}
                      <span className="text-sm font-medium text-text-secondary leading-snug min-w-0">
                        {cpi.q || cpi.mo}
                      </span>
                      {cpi.is_next && (
                        <span className="text-[9px] font-bold tracking-wide bg-green-50 text-green-700 border border-green-200 px-2 py-0.5 rounded-full shrink-0 whitespace-nowrap">
                          NEXT
                        </span>
                      )}
                    </div>
                    {cpi.brackets && (
                      <Histogram buckets={cpi.brackets.slice(0, 8)} color="#10B981" />
                    )}
                  </div>
                ))}
              </Card>
              {t.inflation.side_markets && t.inflation.side_markets.length > 0 && (
                <Card>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                    Related markets
                  </div>
                  {t.inflation.side_markets.map((m: any, i: number) => (
                    <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                  ))}
                </Card>
              )}
            </div>
          </section>
        )}

        {/* Jobs */}
        {t.jobs && t.jobs.count > 0 && (
          <section className="mb-12">
            <SectionHeader
              kicker="Jobs & Employment"
              title="Monthly reports. Weekly claims."
              count={t.jobs.count}
            />
            <Card>
              <div className="grid md:grid-cols-2 gap-x-6">
                {t.jobs.markets?.map((m: any, i: number) => (
                  <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                ))}
              </div>
            </Card>
          </section>
        )}

        {/* GDP & Recession */}
        {t.recession && t.recession.count > 0 && (
          <section className="mb-12">
            <SectionHeader
              kicker="GDP & Recession"
              title="The big macro question"
              count={t.recession.count}
            />
            <div className="grid md:grid-cols-[1fr_1.4fr] gap-3.5">
              <Card>
                {/*
                  The question comes from the market that supplies the number
                  (UX-P273 / #2674). It was a hardcoded "Recession by end of
                  2026" over a number picked by query order, so the card asked
                  one question and answered another. Render both or neither —
                  a number with no question is the same defect with the label
                  missing. Not truncated: clipping a question can change what
                  it asks, which is the one thing this card must not do.
                */}
                {t.recession.main_q && t.recession.main_prob != null && (
                  <>
                    <div
                      className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-3"
                      data-testid="recession-headline-q"
                    >
                      {t.recession.main_q}
                    </div>
                    <div className="mb-4">
                      <ProbNum value={t.recession.main_prob} size={64} />
                    </div>
                  </>
                )}
                {t.recession.side_markets?.map((m: any, i: number) => (
                  <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                ))}
              </Card>
              {t.recession.gdp_quarters && t.recession.gdp_quarters.length > 0 && (
                <Card>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-3">
                    Quarterly GDP growth expectations
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                    {t.recession.gdp_quarters.map((gdp: any, i: number) => (
                      <div key={i} className="border border-surface-border rounded-xl p-3">
                        <div className="text-xs font-semibold text-text-secondary mb-2">{gdp.q}</div>
                        <Histogram buckets={(gdp.dist || []).slice(0, 6)} color="#10B981" />
                      </div>
                    ))}
                  </div>
                </Card>
              )}
            </div>
          </section>
        )}

        {/* Markets & Indices */}
        {t.markets && t.markets.count > 0 && (
          <section className="mb-12">
            <SectionHeader
              kicker="Markets & Indices"
              title="Resolves daily. Highest-velocity section."
              count={t.markets.count}
            />
            <div className="grid md:grid-cols-3 gap-3.5">
              {t.markets.today && t.markets.today.length > 0 && (
                <Card>
                  <div className="flex items-center justify-between mb-3">
                    <span className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase">Today&apos;s close</span>
                  </div>
                  {t.markets.today.map((idx: any, i: number) => (
                    <div key={i} className="flex items-center justify-between py-2 border-t border-surface-secondary">
                      <span className="text-[13px] text-text-secondary">{idx.sym}</span>
                      <span className="font-mono text-[13px] font-semibold" style={{ color: probColor(idx.prob) }}>
                        {formatServedPercent(idx.prob)} {idx.dir}
                      </span>
                    </div>
                  ))}
                </Card>
              )}
              {t.markets.stocks && t.markets.stocks.length > 0 && (
                <Card>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-3">
                    Single stocks — up today?
                  </div>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1">
                    {t.markets.stocks.map((s: any, i: number) => (
                      <div key={i} className="flex items-center justify-between py-1.5 border-b border-surface-secondary">
                        <span className="font-mono text-[11px] text-text-secondary font-medium">{s.sym}</span>
                        <span className="font-mono text-sm font-semibold" style={{ color: probColor(s.prob) }}>
                          {formatServedPercent(s.prob)}
                        </span>
                      </div>
                    ))}
                  </div>
                </Card>
              )}
              {t.markets.side_markets && t.markets.side_markets.length > 0 && (
                <Card>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                    More markets
                  </div>
                  {t.markets.side_markets.slice(0, 5).map((m: any, i: number) => (
                    <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                  ))}
                </Card>
              )}
            </div>
          </section>
        )}

        {/* Energy */}
        {t.energy && t.energy.count > 0 && (
          <section className="mb-12">
            <SectionHeader
              kicker="Energy"
              title="Gas, oil, and the price at the pump"
              count={t.energy.count}
            />
            <div className="grid md:grid-cols-3 gap-3.5">
              {t.energy.gas?.map((g: any, i: number) => (
                <Card key={i}>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                    {g.label?.slice(0, 40) || "Gas price"}
                  </div>
                  <ProbNum value={g.val || "?"} size={32} color="#10B981" suffix="" />
                  <div className="text-xs text-text-secondary mt-1 mb-3">Modal bracket · {formatServedPercent(g.prob)}</div>
                  <Histogram buckets={g.brackets || []} color="#10B981" height={70} />
                  <FooterNote left={`${g.brackets?.length || 0} brackets`} right={g.src} />
                </Card>
              ))}
              {t.energy.oil && t.energy.oil.length > 0 && (
                <Card>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                    Crude oil
                  </div>
                  {t.energy.oil.map((o: any, i: number) => (
                    <MarketRow key={i} q={o.sym ? `${o.sym} ${o.range || ""}` : o.q} prob={o.prob} src={o.src} leader={o.sym ? null : o.leader} marketId={o.market_id} />
                  ))}
                </Card>
              )}
            </div>
          </section>
        )}

        {/* Metals (#7809). Their own section, not a row inside Energy: that
            section's side_markets cap is 8 and crude oil already held 7, so a
            metal folded in there would have been dropped by a cap rather than
            shown. The Energy kicker above narrowed to "Energy" at the same
            time — it promised Commodities and served none. */}
        {t.metals && t.metals.count > 0 && (
          <section className="mb-12">
            <SectionHeader
              kicker="Metals"
              title="Gold, silver, and copper"
              count={t.metals.count}
            />
            <div className="grid md:grid-cols-3 gap-3.5">
              {t.metals.cards?.map((c: any, i: number) => (
                <Card key={i}>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                    {c.label?.slice(0, 40) || "Metal price"}
                  </div>
                  <ProbNum value={c.val || "?"} size={32} color="#10B981" suffix="" />
                  <div className="text-xs text-text-secondary mt-1 mb-3">Modal bracket · {formatServedPercent(c.prob)}</div>
                  <Histogram buckets={c.brackets || []} color="#10B981" height={70} />
                  <FooterNote left={`${c.brackets?.length || 0} brackets`} right={c.src} />
                </Card>
              ))}
              {t.metals.markets && t.metals.markets.length > 0 && (
                <Card>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                    Metals markets
                  </div>
                  {t.metals.markets.map((m: any, i: number) => (
                    <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                  ))}
                </Card>
              )}
            </div>
          </section>
        )}

        {/* Housing */}
        {t.housing && t.housing.count > 0 && (
          <section className="mb-12">
            <SectionHeader kicker="Housing & Mortgages" title="Rates, prices, and the American dream" count={t.housing.count} />
            <div className="grid md:grid-cols-[1.2fr_1fr] gap-3.5">
              {/* The card asks the market's own question and draws its rows in
                  the shape the market has (#6702). It used to be a hardcoded
                  "30-year mortgage rate by end of 2026" over a Histogram, which
                  rescaled a cumulative ladder into a distribution it is not. */}
              {t.housing.mortgage_dist && (
                <DistributionCard dist={t.housing.mortgage_dist} />
              )}
              {t.housing.markets && t.housing.markets.length > 0 && (
                <Card>
                  <div className="text-[11px] font-bold tracking-[0.12em] text-text-muted uppercase mb-2">
                    Housing markets
                  </div>
                  {t.housing.markets.map((m: any, i: number) => (
                    <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                  ))}
                </Card>
              )}
            </div>
          </section>
        )}

        {/* Trade & Tariffs */}
        {t.trade && t.trade.count > 0 && (
          <section className="mb-12">
            <SectionHeader kicker="Trade & Tariffs" title="The economic story of 2026" count={t.trade.count} />
            <Card>
              <div className="grid md:grid-cols-2 gap-x-6">
                {t.trade.markets?.map((m: any, i: number) => (
                  <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                ))}
              </div>
            </Card>
          </section>
        )}

        {/* Government & Fiscal
            Gate on what this section RENDERS, not on the theme's market count.
            `count` counts every government market; the rows below only cover
            the narrow ones. Gating on `count` is how this section came to draw
            a header, a "3 active" badge and an empty card. */}
        {t.government && ((t.government.markets?.length ?? 0) > 0 || (t.government.distributions?.length ?? 0) > 0) && (
          <section className="mb-12">
            <SectionHeader kicker="Government & Fiscal" title="Shutdowns, debt, DOGE" count={t.government.count} />
            {t.government.markets && t.government.markets.length > 0 && (
              <Card>
                <div className="grid md:grid-cols-2 gap-x-6">
                  {t.government.markets.map((m, i) => (
                    <MarketRow key={i} q={m.q} prob={m.prob} src={m.src} leader={m.leader} marketId={m.market_id} />
                  ))}
                </div>
              </Card>
            )}
            {t.government.distributions && t.government.distributions.length > 0 && (
              <div className={`grid md:grid-cols-2 lg:grid-cols-3 gap-3.5 ${t.government.markets?.length ? "mt-3.5" : ""}`}>
                {t.government.distributions.map((d, i) => (
                  <DistributionCard key={i} dist={d} />
                ))}
              </div>
            )}
          </section>
        )}
      </div>

      {/* Footer */}
      <footer className="border-t border-surface-border bg-surface-card">
        <div className="max-w-[1440px] mx-auto px-4 md:px-6 py-7 flex items-center justify-between flex-wrap gap-3 text-xs text-text-muted">
          <span>Prediction market data · Not financial advice.</span>
          <span className="font-mono">
            bainluck.com/economics · {data.total_markets.toLocaleString()} active
          </span>
        </div>
      </footer>
    </div>
    </ErrorBoundary>
  );
}
