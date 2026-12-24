"use client";

import { useState, useMemo } from "react";
import ErrorBoundary from "@/components/ErrorBoundary";
import useSWR from "swr";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { fetchPolitics } from "@/lib/api";
import type {
  PoliticsCandidate,
  PoliticsThemePresidential,
  PoliticsThemeSimple,
} from "@/lib/api";
import ErrorState from "@/components/ErrorState";
import PoliticsSkeleton from "@/components/skeletons/PoliticsSkeleton";
import Sparkline from "@/components/Sparkline";
import { AsOfStamp } from "@/components/AsOfStamp";
import { manyWayChartCeiling, manyWayChartYTicks } from "@/lib/chartScaleRule201";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { NEVER_A_HOLE_MS, seriesFreshness, seriesWindowLabel } from "@/lib/seriesFreshness";
import s from "./politics.module.css";
import { SideMarketCard } from "@/components/politics/SideMarketCard";
import PartyControlRow from "@/components/politics/PartyControlRow";
import MarketCard from "@/components/politics/MarketCard";
import SenateMap from "@/components/politics/SenateMap";
import DiscoverCollectionCard from "@/components/discover/DiscoverCollectionCard";
import { usePinnedCollection } from "@/hooks/usePinnedCollection";
import PoliticsAtlasView from "@/components/politics/PoliticsAtlasView";
import { useAtlasPageOnPhones } from "@/components/atlas/CategoryAtlasComponents";

// ─────────────────────────────────────────────────────────
// Constants
// ─────────────────────────────────────────────────────────

const THEMES = [
  { key: "presidential", emoji: "🏛", label: "Presidential 2028" },
  { key: "congressional", emoji: "🏤", label: "Congressional" },
  { key: "gubernatorial", emoji: "🗺", label: "Gubernatorial" },
  { key: "policy", emoji: "📜", label: "Policy & Legislation" },
  { key: "scotus", emoji: "⚖", label: "Supreme Court" },
  { key: "international", emoji: "🌍", label: "International" },
  { key: "other", emoji: "📊", label: "Other" },
] as const;

const PARTY_COLOR: Record<string, string> = {
  R: "var(--party-republican)",
  D: "var(--party-democratic)",
  I: "var(--text-muted)",
};

// ─────────────────────────────────────────────────────────
// Sub-theme navigation
// ─────────────────────────────────────────────────────────

function SubNav({
  themes,
  counts,
  active,
  onJump,
}: {
  themes: typeof THEMES;
  counts: Record<string, number>;
  active: string | null;
  onJump: (k: string | null) => void;
}) {
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  return (
    <div className={s.subnav}>
      <div className={s.subnavInner}>
        <button
          className={!active ? s.subnavChipActive : s.subnavChip}
          onClick={() => onJump(null)}
        >
          <span>All</span>
          <span className={s.subnavCount}>{total.toLocaleString()}</span>
        </button>
        {themes.map((t) => (
          <button
            key={t.key}
            className={active === t.key ? s.subnavChipActive : s.subnavChip}
            onClick={() => onJump(t.key)}
          >
            <span style={{ fontSize: 13 }}>{t.emoji}</span>
            <span>{t.label}</span>
            <span className={s.subnavCount}>{counts[t.key] || 0}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────
// CandidateSpark + MoveChip atoms
// ─────────────────────────────────────────────────────────

// CandidateSpark — politics-table single-market spark. Uses the shared Sparkline
// (L2-150 kernel-(c) consolidation); renders a fixed-size placeholder when there
// is not enough real history so the table row layout never shifts.
//
// #2961: THIS SPARK HAS NO TIME AXIS, WHICH IS WHY IT NEEDS A SENTENCE.
//
// `Sparkline` is index-spaced by construction — `x = padX + usableW * i / (n-1)`
// — so it takes `number[]` and drops the timestamps entirely. That is correct
// for a 60x18 cell and it means an 8-hour gap and a nine-day gap are drawn
// identically. Measured on production 2026-09-06: all eleven full-length rows
// carry 51 points on an 8h median cadence with a ≈220h hole, under a column
// headed "7d trend". The line cannot show that, so the row says it.
//
// The note is `title` AND `aria-label` — but the spark also goes muted, because
// #2961's acceptance is that the reader learns this WITHOUT hovering, and a
// tooltip alone would not clear that bar. Colour is the part that reads at a
// glance; the text is there for whoever wants the number.
function CandidateSpark({ history, width = 60, height = 18 }: {
  history?: { t: string; p: number }[];
  width?: number;
  height?: number;
}) {
  const freshness = seriesFreshness((history ?? []).map((h) => h.t), undefined, { gapFloorMs: NEVER_A_HOLE_MS });

  if (!history || history.length < 2) {
    // Already the right call for n=0 (DeSantis and Rubio serve `history: []`):
    // two points is the least a line can be drawn from. Kept as a sized
    // placeholder so the row layout never shifts.
    return (
      <span
        style={{ width, height, display: "inline-block" }}
        title={freshness.note ?? undefined}
      />
    );
  }

  const incomplete = freshness.state !== "current";

  return (
    <span
      style={{ display: "inline-block", opacity: incomplete ? 0.45 : 1 }}
      title={freshness.note ?? undefined}
      aria-label={freshness.note ?? undefined}
    >
      <Sparkline
        data={history.map((h) => h.p)}
        width={width}
        height={height}
        padX={1}
        padTop={1}
        padBottom={1}
      />
    </span>
  );
}

// A move is a number of points, printed whole like the chance beside it.
function MoveChip({ change }: { change: number | null | undefined }) {
  const points = change == null ? 0 : Math.round(Math.abs(change));
  if (change == null || points === 0)
    return <span className={s.moveFlat}>—</span>;
  const cls = change > 0 ? s.moveUp : s.moveDown;
  return (
    <span className={cls}>
      {change > 0 ? "↑" : "↓"}{points} {points === 1 ? "point" : "points"}
    </span>
  );
}

// ─────────────────────────────────────────────────────────
// Presidential hero — bar race + evolution chart
// ─────────────────────────────────────────────────────────

type HeroVariant = "bar-race" | "evolution";

const CANDIDATE_COLORS = [
  "#DC2626", "#2563EB", "#F59E0B", "#10B981", "#8B5CF6", "#EC4899",
  "#0891B2", "#65A30D", "#C026D3", "#EA580C", "#4F46E5", "#059669",
];

/** The one number a candidate has: the server's whole percent (#11949). */
function candidatePercent(c: PoliticsCandidate): string {
  return formatProbabilityPercent(c.merged / 100, { rendered: c.rendered_percent });
}

function PresHero({ data }: { data: PoliticsThemePresidential }) {
  const [variant, setVariant] = useState<HeroVariant>("bar-race");
  const candidates = data.candidates;

  const sorted = useMemo(
    () => (candidates ? [...candidates].sort((a, b) => b.merged - a.merged) : []),
    [candidates]
  );

  const hasHistory = useMemo(
    () => candidates?.some((c) => c.history && c.history.length >= 2) ?? false,
    [candidates]
  );

  if (!candidates || candidates.length === 0) return null;

  return (
    <div className={s.presHero}>
      {/* Header */}
      <div className={s.presHeroHead}>
        <div>
          <h2 className={s.presHeroQ}>{data.headline_q || "Who wins the 2028 presidential election?"}</h2>
          <div className={s.presHeroMeta}>
            {candidates.length} candidates tracked · Market-implied probability
          </div>
        </div>
        <div className={s.presHeroActions}>
          {hasHistory && (
            <div className={s.heroVariantToggle}>
              <button
                className={variant === "bar-race" ? s.heroVariantBtnActive : s.heroVariantBtn}
                onClick={() => setVariant("bar-race")}
              >
                Rankings
              </button>
              <button
                className={variant === "evolution" ? s.heroVariantBtnActive : s.heroVariantBtn}
                onClick={() => setVariant("evolution")}
              >
                Trends
              </button>
            </div>
          )}
        </div>
      </div>

      {variant === "bar-race" && (
        <PresBarRace sorted={sorted} />
      )}
      {variant === "evolution" && (
        <PresEvolution candidates={sorted.slice(0, 6)} />
      )}

      {/* Related markets */}
      {data.side_markets && data.side_markets.length > 0 && (
        <div style={{ marginTop: 18, paddingTop: 14, borderTop: "1px solid #E5E7EB" }}>
          <div style={{ fontSize: 11, fontWeight: 600, color: "var(--text-muted)", letterSpacing: "0.04em", textTransform: "uppercase", marginBottom: 8 }}>
            Related markets
          </div>
          <div className={s.sideGrid}>
            {data.side_markets.slice(0, 6).map((m, i) => (
              <SideMarketCard key={i} market={m} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * One bar per candidate, for the one combined chance printed beside it (#11949).
 * The track is the whole 0 to 100, so a 20% chance fills a fifth of it.
 */
function PresBarRace({ sorted }: { sorted: PoliticsCandidate[] }) {
  /**
   * #2961 — the definition behind the dimmed trend lines, or `null` for silence.
   *
   * Summarised once for the table rather than repeated per row, and it reports
   * the WIDEST hole rather than a count, because the widest one is the claim a
   * reader has to discount: on production 2026-09-06 all eleven full-length
   * rows shared a ≈220h hole, so "11 rows are incomplete" would have been
   * eleven ways of saying the same nine days.
   */
  const trendNote = useMemo(() => {
    const marked = sorted
      .map((c) => seriesFreshness((c.history ?? []).map((h) => h.t), undefined, { gapFloorMs: NEVER_A_HOLE_MS }))
      .filter((f) => f.state === "gapped" || f.state === "stale");
    if (marked.length === 0) return null;

    // #11929 (Alex, Nov 4 12:09 PM): nothing names a hole; only a line that is
    // behind now is dimmed and captioned.
    return `Dimmed trend lines are missing recent numbers.`;
  }, [sorted]);

  /**
   * #3710 — what the spark column is headed, derived from what it draws.
   *
   * It said "7d trend" over a 29-day series. Kept beside `trendNote` because
   * the two describe the same column from opposite ends: this one names the
   * window, that one names the hole inside it.
   */
  const trendWindow = useMemo(
    () => seriesWindowLabel(sorted.map((c) => (c.history ?? []).map((h) => h.t))),
    [sorted],
  );

  return (
    <div>
      {/* Column header */}
      <div className={s.barRaceHeader}>
        <span></span>
        <span></span>
        <span>Candidate</span>
        <span>Probability</span>
        <span className={s.hideOnMobile} style={{ textAlign: "right" }}>
          {trendWindow ? `${trendWindow} trend` : "Trend"}
        </span>
        <span className={s.hideOnMobile} style={{ textAlign: "right" }}>7-day change</span>
        <span style={{ textAlign: "right" }}>Now</span>
      </div>

      {/* Candidate rows */}
      {sorted.map((c, i) => {
        // #7228: an unevidenced party arrives as "" and is drawn as NOTHING —
        // an empty coloured pill is the same false claim in a quieter voice.
        // The cell itself stays (it is one of the seven tracks #3704 pins), it
        // just carries no badge class and no party colour.
        const partyBg = PARTY_COLOR[c.party] || PARTY_COLOR.I;

        return (
          <div key={c.name} className={s.barRaceRow}>
            <span className={s.rank}>{i + 1}</span>
            <span className={c.party ? s.partyBadge : undefined} style={c.party ? { background: partyBg } : undefined}>{c.party}</span>
            <span className={s.candidateName}>{c.name}</span>
            <div className={s.barWrap}>
              <div className={s.barFill} style={{ width: `${Math.min(100, Math.max(c.merged, 1))}%`, background: partyBg, opacity: i === 0 ? 0.7 : 0.45 }} />
            </div>
            <span className={s.hideOnMobile}><CandidateSpark history={c.history} /></span>
            <span className={s.hideOnMobile}><MoveChip change={c.change_7d} /></span>
            <span className={s.pct}>{candidatePercent(c)}</span>
          </div>
        );
      })}

      {/* #2961 — what the dimmed trend lines mean, said once for the table.
          Per-row the cell is 60x18 and has no room for a sentence, so the
          rows carry the DIMMING and this carries the definition. Rendered only
          when at least one row is actually dimmed: a note that is always there
          teaches a reader to stop seeing it, and #2961's acceptance is that a
          complete series is NOT marked.

          #7250 — and only when the lines it defines are on the screen.
          `trendNote` is gated on whether any row IS dimmed; it was never gated
          on whether the dimming can be SEEN. Under 720px the spark cell (377)
          and its heading (346) are `display: none`, so a phone reader met the
          definition of a visual convention absent from their screen, with a
          precise "the longest is 9 days" attached to nothing. The caption
          carries the same gate as its referent — one breakpoint, not two. */}
      {trendNote && (
        <div className={`${s.sourceLegend} ${s.hideOnMobile}`} data-testid="politics-trend-note">
          <span>{trendNote}</span>
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────
// Evolution chart — top 6 candidates over time
// ─────────────────────────────────────────────────────────

function PresEvolution({ candidates }: { candidates: PoliticsCandidate[] }) {
  const [range, setRange] = useState<string>("30d");
  const ranges = ["7d", "30d", "All"] as const;

  const withHistory = candidates.filter((c) => c.history && c.history.length >= 2);
  if (withHistory.length === 0) {
    return <div style={{ padding: 20, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>No historical data available yet</div>;
  }

  const now = Date.now();
  const cutoffMs = range === "7d" ? 7 * 86400000 : range === "30d" ? 30 * 86400000 : Infinity;

  const w = 720, h = 200, padL = 36, padR = 55, padT = 10, padB = 20;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;

  const series = withHistory.map((c, idx) => {
    const filtered = cutoffMs === Infinity
      ? c.history
      : c.history.filter((pt) => now - new Date(pt.t).getTime() < cutoffMs);
    return { ...c, pts: filtered, color: CANDIDATE_COLORS[idx % CANDIDATE_COLORS.length] };
  });

  const allVals = series.flatMap((sr) => sr.pts.map((p) => p.p));
  if (allVals.length === 0) return null;
  const ceiling = manyWayChartCeiling(Math.max(...allVals) / 100);
  const yMax = ceiling * 100;
  const yMin = 0;

  const gridLines = manyWayChartYTicks(ceiling).filter((v) => v > yMin);

  return (
    <div className={s.evoWrap}>
      <svg width="100%" viewBox={`0 0 ${w} ${h}`} style={{ display: "block" }}>
        {gridLines.map((y) => (
          <g key={y}>
            <line x1={padL} x2={w - padR} y1={padT + innerH - (y / yMax) * innerH} y2={padT + innerH - (y / yMax) * innerH} stroke="#E5E7EB" strokeWidth="1" strokeDasharray="2 3" />
            <text x={padL - 4} y={padT + innerH - (y / yMax) * innerH + 3} fontSize="9" fill="#9CA3AF" textAnchor="end" fontFamily="JetBrains Mono, monospace">{y}%</text>
          </g>
        ))}
        {series.map((sr) => {
          if (sr.pts.length < 2) return null;
          const d = sr.pts.map((pt, i) => {
            const x = padL + (i / (sr.pts.length - 1)) * innerW;
            const y = padT + innerH - (pt.p / yMax) * innerH;
            return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
          }).join(" ");
          return <path key={sr.name} d={d} fill="none" stroke={sr.color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" opacity="0.85" />;
        })}
        {series.map((sr) => {
          if (sr.pts.length < 1) return null;
          const last = sr.pts[sr.pts.length - 1].p;
          const x = padL + innerW + 3;
          const y = padT + innerH - (last / yMax) * innerH + 3;
          return <text key={sr.name} x={x} y={y} fontSize="9" fill={sr.color} fontFamily="JetBrains Mono, monospace" fontWeight="600">{candidatePercent(sr)}</text>;
        })}
      </svg>

      <div style={{ display: "flex", alignItems: "center", gap: 14, marginTop: 6, flexWrap: "wrap" }}>
        <div className={s.rangeTabs}>
          {ranges.map((r) => (
            <button key={r} className={range === r ? s.rangeTabActive : s.rangeTab} onClick={() => setRange(r)}>{r}</button>
          ))}
        </div>
        <div className={s.evoLegend}>
          {series.map((sr) => (
            <span key={sr.name} className={s.evoLegendItem}>
              <span className={s.evoSwatch} style={{ background: sr.color }} />
              <span style={{ color: "var(--text-secondary)" }}>{sr.name}</span>
              <span className={s.probNum} style={{ fontSize: 11 }}>{candidatePercent(sr)}</span>
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}


// ─────────────────────────────────────────────────────────
// Market cards — binary and multi-outcome
// ─────────────────────────────────────────────────────────

// ─────────────────────────────────────────────────────────
// Section components
// ─────────────────────────────────────────────────────────

function SectionHead({
  themeKey,
  count,
  totalLabel,
}: {
  themeKey: string;
  count: number;
  totalLabel?: string;
}) {
  const t = THEMES.find((x) => x.key === themeKey);
  return (
    <div className={s.sectionHead}>
      <h2 className={s.sectionTitle}>
        <span className={s.sectionEmoji}>{t?.emoji}</span>
        {t?.label || themeKey}
        <span className={s.sectionCount}>
          {totalLabel || `${count} markets`}
        </span>
      </h2>
    </div>
  );
}

function ThemeSection({
  themeKey,
  data,
}: {
  themeKey: string;
  data: PoliticsThemeSimple | null;
}) {
  if (!data || !data.markets?.length) return null;
  return (
    <section id={`sec-${themeKey}`} className={s.section}>
      <SectionHead
        themeKey={themeKey}
        count={data.count}
        totalLabel={`${data.markets.length} shown · ${data.count} total`}
      />
      <div className={s.grid}>
        {data.markets.map((m, i) => (
          <MarketCard key={i} market={m} theme={themeKey} />
        ))}
      </div>
    </section>
  );
}

// ─────────────────────────────────────────────────────────
// Main page
// ─────────────────────────────────────────────────────────

export default function PoliticsPage() {
  const pinnedCollection = usePinnedCollection();
  usePageTracking({ pageType: "politics", pageTitle: "Politics Dashboard" });
  useScrollDepth({ pageType: "politics" });
  useEngagementTime({ pageType: "politics" });

  const [activeTheme, setActiveTheme] = useState<string | null>(null);
  const { data, error } = useSWR("politics-data", fetchPolitics, {
    refreshInterval: 60000,
  });

  // #11949: phones open on the redesign; wider screens keep this page.
  const atlasEnabled = useAtlasPageOnPhones();

  if (error || (data as { error?: string } | undefined)?.error === "timeout") {
    return (
      <div className={s.page}>
        {pinnedCollection && <div className="mb-4"><DiscoverCollectionCard entry={pinnedCollection} /></div>}
        <ErrorState message="Failed to load politics data" onRetry={() => window.location.reload()} />
      </div>
    );
  }

  if (!data) {
    return (
      <div className={s.page}>
        {pinnedCollection && <div className="mb-4"><DiscoverCollectionCard entry={pinnedCollection} /></div>}
        <PoliticsSkeleton />
      </div>
    );
  }

  if (atlasEnabled) {
    return (
      <ErrorBoundary fallback={<div className="p-8 text-center"><h2>Something went wrong</h2><button onClick={() => window.location.reload()} className="mt-2 text-sm text-accent-brand hover:underline">Reload page</button></div>}>
        <div className={`${s.page} -mx-3 md:-mx-6 -mt-4`}>
          {pinnedCollection && (
            <div style={{ maxWidth: 1200, margin: "0 auto", padding: "24px 20px 0" }}>
              <DiscoverCollectionCard entry={pinnedCollection} />
            </div>
          )}
          <PoliticsAtlasView data={data} />
          <footer className={`${s.footer} px-4`}>
            Bain Luck translates prediction-market prices into probabilities.
            Prediction market data. Not financial advice.
          </footer>
        </div>
      </ErrorBoundary>
    );
  }

  const handleJump = (key: string | null) => {
    setActiveTheme(key);
    if (key) {
      const el = document.getElementById(`sec-${key}`);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    } else {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  };

  const t = data.themes;
  const counts: Record<string, number> = {
    presidential: t.presidential?.count || 0,
    congressional: t.congressional?.count || 0,
    gubernatorial: t.gubernatorial?.count || 0,
    policy: t.policy?.count || 0,
    scotus: t.scotus?.count || 0,
    international: t.international?.count || 0,
    other: t.other?.count || 0,
  };

  return (
    <ErrorBoundary fallback={<div className="p-8 text-center"><h2>Something went wrong</h2><button onClick={() => window.location.reload()} className="mt-2 text-sm text-accent-brand hover:underline">Reload page</button></div>}>
    <div className={`${s.page} -mx-3 md:-mx-6 -mt-4`}>
      {/* Page header */}
      <div style={{ maxWidth: 1200, margin: "0 auto", padding: "32px 20px 20px" }}>
        {pinnedCollection && <div className="mb-4"><DiscoverCollectionCard entry={pinnedCollection} /></div>}
        <div className={s.pageHead}>
          <div>
            <h1 className={s.pageTitle}>Politics</h1>
            <p className={s.pageSub}>
              Probabilities for races, policy, and power across U.S. and global
              politics.
            </p>
          </div>
          <div className={s.pageMeta}>
            <span>
              <b className={s.metaNum}>
                {data.total_markets.toLocaleString()}
              </b>{" "}
              markets
            </span>
            <AsOfStamp
              iso={data.updated_at}
              render={(label) => (
                <span>
                  <b className={s.metaNum}>{label}</b>
                </span>
              )}
            />
          </div>
        </div>
      </div>

      {/* Sub-theme nav */}
      <SubNav
        themes={THEMES}
        counts={counts}
        active={activeTheme}
        onJump={handleJump}
      />

      {/* Content */}
      <div className={s.pageContent}>
        {/* Presidential hero */}
        {t.presidential && t.presidential.candidates?.length > 0 && (
          <section id="sec-presidential" className={s.section} style={{ marginTop: 0 }}>
            <SectionHead
              themeKey="presidential"
              count={t.presidential.count}
              totalLabel={`${t.presidential.candidates.length} candidates · ${t.presidential.count} markets`}
            />
            <PresHero data={t.presidential} />
          </section>
        )}

        {/* Congressional with chamber control */}
        {t.congressional && t.congressional.count > 0 && (
          <section id="sec-congressional" className={s.section}>
            <SectionHead
              themeKey="congressional"
              count={t.congressional.count}
              totalLabel={`${t.congressional.markets?.length || 0} shown · ${t.congressional.count} total`}
            />
            <PartyControlRow
              senate={t.congressional.chamber_control?.senate || null}
              house={t.congressional.chamber_control?.house || null}
            />
            <SenateMap map={t.congressional.senate_map} className="mb-4" />
            {t.congressional.markets && t.congressional.markets.length > 0 && (
              <div className={s.grid}>
                {t.congressional.markets.map((m, i) => (
                  <MarketCard key={i} market={m} theme="congressional" />
                ))}
              </div>
            )}
          </section>
        )}

        {/* Remaining sections */}
        <ThemeSection themeKey="gubernatorial" data={t.gubernatorial} />
        <ThemeSection themeKey="policy" data={t.policy} />
        <ThemeSection themeKey="scotus" data={t.scotus} />
        <ThemeSection themeKey="international" data={t.international} />
        <ThemeSection themeKey="other" data={t.other} />

        {/* Footer */}
        <footer className={s.footer}>
          Bain Luck translates prediction-market prices into probabilities.
          Prediction market data. Not financial advice.
        </footer>
      </div>
    </div>
    </ErrorBoundary>
  );
}
