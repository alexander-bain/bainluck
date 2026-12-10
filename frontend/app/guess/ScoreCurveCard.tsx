"use client";

import { useId } from "react";

import type { ScoreCurve } from "@/lib/guess/api";

const BUCKET_SIZE = 10;
const SVG_WIDTH = 326;
const SVG_HEIGHT = 118;
const PAD_TOP = 26;
const PAD_BOTTOM = 6;
const PAD_X = 10;

interface ScoreBucket {
  midpoint: number;
  count: number;
}

export interface ScoreCurveSummary {
  headline: string;
  beatPercent: number;
  rangeStart: number;
  rangeMid: number;
  rangeEnd: number;
  buckets: ScoreBucket[];
  source: "random_games" | "players";
}

function parseCounts(raw: Record<string, number> | null | undefined): Array<[number, number]> {
  if (!raw || typeof raw !== "object") return [];
  const entries: Array<[number, number]> = [];
  for (const [scoreStr, count] of Object.entries(raw)) {
    const score = Number(scoreStr);
    if (Number.isFinite(score) && typeof count === "number" && Number.isFinite(count) && count > 0) {
      entries.push([score, count]);
    }
  }
  return entries;
}

export function summarizeScoreCurve(
  scoreCurve: ScoreCurve | null | undefined,
  playerScore: number,
  excludedOwnScore?: number | null,
  dayPossessive = "today's",
): ScoreCurveSummary | null {
  if (!scoreCurve) return null;
  const source: "random_games" | "players" = scoreCurve.source === "players" ? "players" : "random_games";
  const rawCounts = source === "players" ? scoreCurve.player_counts : scoreCurve.random_counts;
  let entries = parseCounts(rawCounts);
  if (source === "players" && excludedOwnScore != null && Number.isFinite(excludedOwnScore)) {
    let removed = false;
    entries = entries
      .map(([score, count]): [number, number] => {
        if (!removed && score === excludedOwnScore && count > 0) {
          removed = true;
          return [score, count - 1];
        }
        return [score, count];
      })
      .filter(([, count]) => count > 0);
  }
  if (entries.length === 0) return null;

  let total = 0;
  let strictlyLower = 0;
  let strictlyHigher = 0;
  let minScore = entries[0][0];
  let maxScore = entries[0][0];

  for (const [score, count] of entries) {
    total += count;
    if (score < playerScore) strictlyLower += count;
    if (score > playerScore) strictlyHigher += count;
    if (score < minScore) minScore = score;
    if (score > maxScore) maxScore = score;
  }
  if (total <= 0) return null;

  // Call 224: exact share strictly lower rounded down; never 100% unless every score is strictly lower.
  const rawPct = Math.floor((strictlyLower / total) * 100);
  const beatPercent = strictlyLower === total ? 100 : Math.min(99, rawPct);

  // Ruling 715: A (#15176): Pure Luck reports beat counts ("strictly higher" only, no tie, no '%' or 'random').
  const headline =
    source === "players"
      ? `You beat ${beatPercent}% of ${dayPossessive} players`
      : (() => {
          const gamesCount = (
            scoreCurve.random_games_count > 0 ? scoreCurve.random_games_count : total
          ).toLocaleString("en-US");
          if (strictlyHigher === 0) {
            return `Pure Luck played ${dayPossessive} game ${gamesCount} times. It never beat your score.`;
          }
          if (strictlyHigher === 1) {
            return `Pure Luck played ${dayPossessive} game ${gamesCount} times. It beat your score once.`;
          }
          return `Pure Luck played ${dayPossessive} game ${gamesCount} times. It beat your score ${strictlyHigher.toLocaleString("en-US")} times.`;
        })();

  const domainMinScore = Math.min(minScore, playerScore);
  const domainMaxScore = Math.max(maxScore, playerScore);
  const rangeStart = Math.floor(domainMinScore / BUCKET_SIZE) * BUCKET_SIZE;
  const lastBucketStart = Math.floor(domainMaxScore / BUCKET_SIZE) * BUCKET_SIZE;
  const rangeEnd = Math.max(rangeStart + BUCKET_SIZE, lastBucketStart + BUCKET_SIZE);
  const rangeMid = Math.round((rangeStart + rangeEnd) / 2);

  const buckets: ScoreBucket[] = [];
  for (let start = rangeStart; start < rangeEnd; start += BUCKET_SIZE) {
    let bucketTotal = 0;
    const isLast = start + BUCKET_SIZE >= rangeEnd;
    for (const [score, count] of entries) {
      if (score >= start && (isLast ? score <= start + BUCKET_SIZE : score < start + BUCKET_SIZE)) {
        bucketTotal += count;
      }
    }
    buckets.push({
      midpoint: start + BUCKET_SIZE / 2,
      count: bucketTotal,
    });
  }

  return {
    headline,
    beatPercent,
    rangeStart,
    rangeMid,
    rangeEnd,
    buckets,
    source,
  };
}

export default function ScoreCurveCard({
  scoreCurve,
  playerScore,
  excludedOwnScore = null,
  dayPossessive = "today's",
}: {
  scoreCurve: ScoreCurve | null | undefined;
  playerScore: number;
  excludedOwnScore?: number | null;
  dayPossessive?: string;
}) {
  const gradId = useId();
  const summary = summarizeScoreCurve(scoreCurve, playerScore, excludedOwnScore, dayPossessive);
  if (!summary) return null;

  const plotW = SVG_WIDTH - PAD_X * 2;
  const plotH = SVG_HEIGHT - PAD_TOP - PAD_BOTTOM;
  const baselineY = PAD_TOP + plotH;
  const maxCount = Math.max(...summary.buckets.map((b) => b.count), 1);

  const mapX = (score: number) => {
    const ratio = (score - summary.rangeStart) / Math.max(1, summary.rangeEnd - summary.rangeStart);
    return PAD_X + Math.max(0, Math.min(1, ratio)) * plotW;
  };
  const mapY = (count: number) => PAD_TOP + plotH - (count / maxCount) * Math.max(1, plotH - 4);

  const pts = summary.buckets.map((bucket) => ({
    x: mapX(bucket.midpoint),
    y: mapY(bucket.count),
  }));
  const polyPoints = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const areaPoints = `${pts[0].x.toFixed(1)},${baselineY} ${polyPoints} ${pts[pts.length - 1].x.toFixed(1)},${baselineY}`;

  const px = mapX(playerScore);
  let py = pts[pts.length - 1].y;
  if (px <= pts[0].x) {
    py = pts[0].y;
  } else {
    for (let i = 0; i < pts.length - 1; i += 1) {
      const a = pts[i];
      const b = pts[i + 1];
      if (px >= a.x && px <= b.x) {
        const t = (px - a.x) / Math.max(0.001, b.x - a.x);
        py = a.y + t * (b.y - a.y);
        break;
      }
    }
  }

  const label = `You · ${playerScore}`;
  const pillW = Math.max(66, label.length * 8 + 18);
  const pillH = 22;
  const minCenter = PAD_X + pillW / 2;
  const maxCenter = SVG_WIDTH - PAD_X - pillW / 2;
  const badgeCenter = Math.max(minCenter, Math.min(maxCenter, px));
  const pillX = badgeCenter - pillW / 2;
  const pillY = Math.max(1, Math.min(baselineY - pillH - 8, py - pillH - 7));

  return (
    <section
      className="rounded-3xl border-2 border-surface-border bg-surface-card p-3.5 sm:p-4"
      data-testid="score-curve-card"
    >
      <p className="mb-1 text-base font-bold leading-snug text-text-primary" data-testid="score-curve-headline">
        {summary.headline}
      </p>
      <svg
        viewBox={`0 0 ${SVG_WIDTH} ${SVG_HEIGHT}`}
        className="block h-auto w-full overflow-visible"
        role="img"
        aria-label={summary.headline}
        data-testid="score-curve-svg"
      >
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--series-1)" stopOpacity="0.22" />
            <stop offset="100%" stopColor="var(--series-1)" stopOpacity="0.02" />
          </linearGradient>
        </defs>
        <line x1={PAD_X} y1={PAD_TOP} x2={PAD_X} y2={baselineY} stroke="var(--surface-border)" strokeWidth="1" />
        <line x1={SVG_WIDTH / 2} y1={PAD_TOP} x2={SVG_WIDTH / 2} y2={baselineY} stroke="var(--surface-border)" strokeWidth="1" />
        <line x1={SVG_WIDTH - PAD_X} y1={PAD_TOP} x2={SVG_WIDTH - PAD_X} y2={baselineY} stroke="var(--surface-border)" strokeWidth="1" />
        <line x1={PAD_X} y1={baselineY} x2={SVG_WIDTH - PAD_X} y2={baselineY} stroke="var(--surface-border)" strokeWidth="1" />
        <polygon points={areaPoints} fill={`url(#${gradId})`} />
        <polyline
          points={polyPoints}
          fill="none"
          stroke="var(--series-1)"
          strokeWidth="2.5"
          strokeLinejoin="round"
          strokeLinecap="round"
          data-testid="score-curve-polyline"
        />
        <line
          x1={px.toFixed(1)}
          y1={py.toFixed(1)}
          x2={px.toFixed(1)}
          y2={baselineY}
          stroke="var(--series-1)"
          strokeWidth="2"
        />
        <circle
          cx={px.toFixed(1)}
          cy={py.toFixed(1)}
          r="4.5"
          fill="var(--series-1)"
          stroke="var(--surface-card)"
          strokeWidth="1.5"
        />
        <rect
          x={pillX.toFixed(1)}
          y={pillY.toFixed(1)}
          width={pillW}
          height={pillH}
          rx={pillH / 2}
          fill="var(--series-1)"
        />
        <text
          x={badgeCenter.toFixed(1)}
          y={(pillY + 15).toFixed(1)}
          textAnchor="middle"
          fill="var(--surface-card)"
          fontSize="12"
          fontWeight="700"
          data-testid="score-curve-you-label"
        >
          {label}
        </text>
      </svg>
      <div
        className="flex justify-between px-2.5 pt-1 text-xs font-bold tabular-nums text-text-primary"
        data-testid="score-curve-axis-ticks"
      >
        <span>{summary.rangeStart}</span>
        <span>{summary.rangeMid}</span>
        <span>{summary.rangeEnd}</span>
      </div>
    </section>
  );
}
