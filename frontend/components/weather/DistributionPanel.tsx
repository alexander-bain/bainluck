"use client";

import Link from "next/link";
import {
  type CityData,
  type TempBucket,
  tempColorC,
  toC,
  SOURCES,
  isoDayLabel,
  weatherProbability,
} from "./data";
import { SourceBadge, CrossSourceBadge } from "./SourceBadge";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";

interface DistributionPanelProps {
  city: CityData;
}

/** The percent this bucket prints — UX-P046 on the raw value, the server's
 *  integer on the digits (#6616). */
function bucketPercent(bucket: TempBucket): string {
  return formatProbabilityPercent(weatherProbability(bucket), {
    rendered: bucket.prob,
    open: true,
  });
}

/**
 * Does the venue quote this bucket at all?
 *
 * #6616 — THIS WAS `bucket.prob > 0`, AND THAT IS A ROUNDING, NOT A PRICE. 96
 * buckets across 42 cities serve `prob: 0` over live quotes; Los Angeles prices
 * both "63°F or below" and "64-65°F" at 0.000500. Under the old test each of
 * them lost its bar's minimum height, its hover tooltip and its pointer cursor
 * — so the panel told a reader the outcome was impossible by saying nothing
 * about it at all, which is the same claim the `0%` makes out loud on the cards
 * above. A priced bucket is a bucket the reader may interrogate, however small.
 */
function isPriced(bucket: TempBucket): boolean {
  return weatherProbability(bucket) > 0;
}

export default function DistributionPanel({ city }: DistributionPanelProps) {
  const tempC = toC(city);
  const color = tempColorC(tempC);
  const dist = city.high.dist;
  const peakIdx = dist.reduce(
    (best, b, i) => (b.prob > dist[best].prob ? i : best),
    0,
  );
  const peak = dist[peakIdx];
  const isCrossSource = city.srcs.length > 1 && !!city.kalshiHigh;

  const unit = city.high.unit === "C" ? "C" : "F";
  const dayLabel = isoDayLabel(city.iso);
  // Badge the venue whose ladder this is (#9260); a payload that cannot say,
  // over a city two venues quote, gets no badge rather than a guess.
  const badgeSrc = city.src ?? (city.srcs.length === 1 ? city.srcs[0] : undefined);
  const modeDisplay = Math.round(city.high.mode);

  const kalshiDist = city.kalshiHigh?.dist;

  const allProbs = [
    ...dist.map(b => b.prob),
    ...(kalshiDist ? kalshiDist.map(b => b.prob) : []),
  ];
  const maxProb = Math.max(...allProbs);

  return (
    <div
      className="bg-surface-card flex flex-col border border-surface-border"
      style={{ borderRadius: 16, padding: 22, minHeight: 460 }}
    >
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <div
            className="font-mono"
            style={{ fontSize: 11, color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 4 }}
          >
            {city.region}
          </div>
          <div style={{ fontSize: 24, fontWeight: 600, color: "var(--text-primary)" }}>
            {city.name}
          </div>
        </div>
        {isCrossSource ? <CrossSourceBadge /> : badgeSrc ? <SourceBadge src={badgeSrc} /> : null}
      </div>

      <div className="font-mono" style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 8 }}>
        High temperature{dayLabel ? <> &middot; {dayLabel}</> : null}
      </div>

      {/* Peak display */}
      <div className="flex items-baseline" style={{ marginTop: 20, gap: 4 }}>
        <span className="font-mono" style={{ fontSize: 64, fontWeight: 700, color, lineHeight: 1 }}>
          {modeDisplay}
        </span>
        <span style={{ fontSize: 28, fontWeight: 500, color, lineHeight: 1 }}>&deg;{unit}</span>
      </div>

      <div className="flex items-baseline" style={{ marginTop: 8, gap: 8 }}>
        <span className="font-mono" style={{ fontSize: 20, fontWeight: 600, color: "var(--text-secondary)" }}>
          {bucketPercent(peak)}
        </span>
        <span style={{ fontSize: 12, color: "var(--text-muted)" }}>most likely bucket</span>
      </div>

      <div style={{ fontSize: 13, color: "var(--text-secondary)", marginTop: 6, marginBottom: 16 }}>
        {peak.label} is the modal outcome
      </div>

      {/* Histogram */}
      <div className="flex-1 flex flex-col justify-end">
        {isCrossSource && kalshiDist ? (
          <GroupedBarHistogram polyDist={dist} kalshiDist={kalshiDist} maxProb={maxProb} />
        ) : (
          <SingleSourceHistogram dist={dist} maxProb={maxProb} peakIdx={peakIdx} color={color} />
        )}
      </div>

      {/* Legend */}
      {isCrossSource && (
        <div className="flex items-center justify-center gap-5" style={{ marginTop: 12, fontSize: 11, color: "var(--text-secondary)" }}>
          <span className="flex items-center gap-1.5">
            <span style={{ width: 12, height: 12, borderRadius: 3, backgroundColor: SOURCES.polymarket.color }} />
            Polymarket
          </span>
          <span className="flex items-center gap-1.5">
            <span style={{ width: 12, height: 12, borderRadius: 3, backgroundColor: SOURCES.kalshi.color }} />
            Kalshi
          </span>
        </div>
      )}

      <div
        className="font-mono"
        style={{ fontSize: 11, color: "var(--text-muted)", marginTop: isCrossSource ? 6 : 16, textAlign: "center" }}
      >
        {city.marketId ? (
          <Link
            href={`/futures/${city.marketId}`}
            className="inline-flex items-center gap-1 text-accent-brand hover:underline"
            style={{ fontSize: 11 }}
          >
            View probability timeline
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="inline">
              <path d="M6 4l4 4-4 4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </Link>
        ) : (
          <>
            Click any pin on the map &middot; {dist.length} outcome buckets
            {badgeSrc ? ` (${SOURCES[badgeSrc].label})` : null}
          </>
        )}
      </div>
    </div>
  );
}

/* ── Single-source histogram ─────────────────────────────────────────── */

/**
 * #9249 — room for the peak's "38%" label, taken off EVERY column's scale.
 *
 * Each column is a fixed-height `flex-col justify-end`, and the peak column
 * also holds its label (11px type + 4px margin). A peak bar at `height: 100%`
 * was flex-shrunk by the label's height, so on New York (70-71°F 36%, 72-73°F
 * 38%) the 36% bar drew TALLER than the bar the panel calls most likely. Every
 * bar now measures against the same `100% - reserve`, the peak's label fits in
 * the reserve, and `flexShrink: 0` means a bar is never squeezed to fit.
 */
export const PEAK_LABEL_RESERVE_PX = 22;

function SingleSourceHistogram({
  dist,
  maxProb,
  peakIdx,
  color,
}: {
  dist: TempBucket[];
  maxProb: number;
  peakIdx: number;
  color: string;
}) {
  return (
    <>
      <div className="flex items-end" style={{ height: 140, gap: 2 }}>
        {dist.map((bucket, i) => {
          const isPeak = i === peakIdx;
          const barHeight = maxProb > 0 ? (bucket.prob / maxProb) * 100 : 0;
          const priced = isPriced(bucket);
          return (
            <div
              key={i}
              className="flex-1 flex flex-col items-center justify-end group relative"
              style={{ height: "100%", cursor: priced ? "pointer" : "default" }}
            >
              {/* Tooltip on hover */}
              {priced && (
                <div
                  className="absolute -top-6 left-1/2 -translate-x-1/2 hidden group-hover:block font-mono px-1.5 py-0.5 rounded bg-gray-800 text-white whitespace-nowrap z-10"
                  style={{ fontSize: 10, fontWeight: 600 }}
                >
                  {bucketPercent(bucket)}
                </div>
              )}
              {/* Always-visible label on peak */}
              {isPeak && (
                <div className="font-mono" style={{ fontSize: 11, fontWeight: 600, color: "var(--text-secondary)", marginBottom: 4 }}>
                  {bucketPercent(bucket)}
                </div>
              )}
              <div
                style={{
                  width: "100%",
                  height: `calc(${barHeight / 100} * (100% - ${PEAK_LABEL_RESERVE_PX}px))`,
                  minHeight: priced ? 3 : 0,
                  flexShrink: 0,
                  backgroundColor: color,
                  opacity: isPeak ? 1 : 0.35 + (bucket.prob / maxProb) * 0.45,
                  borderRadius: "3px 3px 0 0",
                  transition: "height 300ms ease, opacity 150ms ease",
                }}
              />
            </div>
          );
        })}
      </div>
      <div className="flex" style={{ gap: 2, marginTop: 4 }}>
        {dist.map((bucket, i) => (
          <div key={i} className="flex-1 text-center font-mono" style={{ fontSize: 9, color: "var(--text-muted)" }}>
            {bucket.label}
          </div>
        ))}
      </div>
    </>
  );
}

/* ── Grouped bar histogram (cross-source) ────────────────────────────── */

function GroupedBarHistogram({
  polyDist,
  kalshiDist,
  maxProb,
}: {
  polyDist: TempBucket[];
  kalshiDist: TempBucket[];
  maxProb: number;
}) {
  const polyColor = SOURCES.polymarket.color;
  const kalshiColor = SOURCES.kalshi.color;

  const polyPeakIdx = polyDist.reduce((best, b, i) => (b.prob > polyDist[best].prob ? i : best), 0);
  const kalshiPeakIdx = kalshiDist.reduce((best, b, i) => (b.prob > kalshiDist[best].prob ? i : best), 0);

  // Map each Kalshi bucket to Polymarket bucket indices.
  // Kalshi has 6 buckets spanning the same temp range as Poly's 11.
  // We distribute each Kalshi bucket across ~2 Poly slots.
  const kalshiPerSlot = polyDist.length / kalshiDist.length;
  const kalshiByPolyIdx = polyDist.map((_, pi) => {
    const ki = Math.min(Math.floor(pi / kalshiPerSlot), kalshiDist.length - 1);
    // The whole bucket travels, not just its integer: the percent this slot
    // prints and the "is it priced" test both need the raw value (#6616).
    return { bucket: kalshiDist[ki], isPeak: ki === kalshiPeakIdx, ki };
  });

  return (
    <>
      <div className="flex items-end" style={{ height: 140, gap: 1 }}>
        {polyDist.map((bucket, i) => {
          const polyH = maxProb > 0 ? (bucket.prob / maxProb) * 100 : 0;
          const kalshi = kalshiByPolyIdx[i];
          const kalshiH = maxProb > 0 ? (kalshi.bucket.prob / maxProb) * 100 : 0;
          const polyIsPeak = i === polyPeakIdx;

          const containerH = Math.max(polyH, kalshiH);
          return (
            <div key={i} className="flex-1 flex flex-col items-center justify-end group relative" style={{ height: "100%", cursor: "pointer" }}>
              {/* Tooltip on hover — shows both values */}
              <div
                className="absolute -top-7 left-1/2 -translate-x-1/2 hidden group-hover:flex items-center gap-1.5 font-mono px-2 py-1 rounded bg-gray-800 text-white whitespace-nowrap z-10"
                style={{ fontSize: 10, fontWeight: 600 }}
              >
                <span style={{ color: "#93C5FD" }}>{bucketPercent(bucket)}</span>
                <span style={{ color: "var(--text-secondary)" }}>/</span>
                <span style={{ color: "#86EFAC" }}>{bucketPercent(kalshi.bucket)}</span>
              </div>

              {/* Peak labels */}
              {(polyIsPeak || kalshi.isPeak) && (
                <div className="flex gap-0.5 mb-1" style={{ fontSize: 9, fontWeight: 600 }}>
                  {polyIsPeak && <span style={{ color: SOURCES.polymarket.fg }}>{bucketPercent(bucket)}</span>}
                  {kalshi.isPeak && i === polyDist.findIndex((_, j) => kalshiByPolyIdx[j].ki === kalshiPeakIdx) && (
                    <span style={{ color: SOURCES.kalshi.fg }}>{bucketPercent(kalshi.bucket)}</span>
                  )}
                </div>
              )}

              {/* Paired bars */}
              <div className="flex items-end gap-px w-full" style={{ height: containerH > 0 ? `${containerH}%` : 0 }}>
                <div
                  style={{
                    flex: 1,
                    height: polyH > 0 && containerH > 0 ? `${(polyH / containerH) * 100}%` : 0,
                    minHeight: isPriced(bucket) ? 3 : 0,
                    backgroundColor: polyColor,
                    opacity: 0.4 + (bucket.prob / maxProb) * 0.5,
                    borderRadius: "2px 0 0 0",
                  }}
                />
                <div
                  style={{
                    flex: 1,
                    height: kalshiH > 0 && containerH > 0 ? `${(kalshiH / containerH) * 100}%` : 0,
                    minHeight: isPriced(kalshi.bucket) ? 3 : 0,
                    backgroundColor: kalshiColor,
                    opacity: 0.35 + (kalshi.bucket.prob / maxProb) * 0.5,
                    borderRadius: "0 2px 0 0",
                  }}
                />
              </div>
            </div>
          );
        })}
      </div>

      {/* X-axis labels — show every other to reduce clutter */}
      <div className="flex" style={{ gap: 1, marginTop: 4 }}>
        {polyDist.map((bucket, i) => (
          <div key={i} className="flex-1 text-center font-mono" style={{ fontSize: 8, color: "var(--text-muted)" }}>
            {i % 2 === 0 || i === polyDist.length - 1 ? bucket.label : ""}
          </div>
        ))}
      </div>
    </>
  );
}
