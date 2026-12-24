"use client";

import Link from "next/link";
import { useState } from "react";
import {
  ABOVE_NINETY_NINE_PERCENT,
  BELOW_ONE_PERCENT,
  formatServedPercent,
  servedPercentParts,
} from "@/lib/probabilityDisplay";
import { parseNumericalScaleKey } from "@/lib/numericalScaleOrder";

export function formatFedHeatmapCell(prob: number, resolved?: boolean): string {
  if (!Number.isFinite(prob) || prob <= 0) return "";
  if (prob < 0.5) return BELOW_ONE_PERCENT;
  if (prob >= 99.5 && !resolved) return ABOVE_NINETY_NINE_PERCENT;
  return `${Math.round(prob)}%`;
}

const LADDER_ABOVE_PREFIX_RE =
  /^\s*(?:above|over|at least|more than|greater than|exceeds?|reaches?|hits?)\b/i;
const LADDER_BELOW_PREFIX_RE =
  /^\s*(?:below|under|at most|less than|fewer than|no more than)\b/i;

export function filterMonotoneLadderRows(
  rows: [number, string][],
  reachedSet: ReadonlySet<string>,
): [number, string][] {
  if (rows.length < 2) return rows;
  const allAbove = rows.every(([, label]) => LADDER_ABOVE_PREFIX_RE.test(label));
  const allBelow = !allAbove && rows.every(([, label]) => LADDER_BELOW_PREFIX_RE.test(label));
  if (!allAbove && !allBelow) return rows;

  const kept: [number, string][] = [];
  let prevLiveProb: number | null = null;
  for (const [prob, label] of rows) {
    if (reachedSet.has(label.trim())) {
      kept.push([prob, label]);
      continue;
    }
    if (prevLiveProb !== null) {
      if (allAbove && prob > prevLiveProb) continue;
      if (allBelow && prob < prevLiveProb) continue;
    }
    prevLiveProb = prob;
    kept.push([prob, label]);
  }
  return kept;
}

export function probColor(p: number): string {
  if (p >= 65) return "#10B981";
  if (p >= 35) return "#F59E0B";
  return "#94A3B8";
}

export function deltaColor(d: number): string {
  if (d > 0) return "#22C55E";
  if (d < 0) return "#EF4444";
  return "#9CA3AF";
}

export function SectionHeader({ kicker, title, meta, count }: {
  kicker: string; title: string; meta?: string; count?: number;
}) {
  return (
    <div className="mb-5 flex items-end justify-between gap-4 flex-wrap">
      <div>
        <span className="text-[11px] font-bold tracking-[0.12em] uppercase" style={{ color: "#059669" }}>
          {kicker}
        </span>
        <h2 className="text-[28px] font-semibold text-text-primary leading-tight mt-1 tracking-tight">
          {title}
        </h2>
        {meta && <div className="font-mono text-xs text-text-muted mt-1.5">{meta}</div>}
      </div>
      {count != null && (
        <span className="text-[11px] font-semibold text-text-secondary bg-surface-secondary px-2.5 py-1 rounded-full">
          {count} active
        </span>
      )}
    </div>
  );
}

export function Card({ children, className = "", style }: { children: React.ReactNode; className?: string; style?: React.CSSProperties }) {
  return (
    <div className={`bg-surface-card border border-surface-border rounded-2xl p-5 ${className}`} style={style}>
      {children}
    </div>
  );
}

export function Delta({ v, unit = "pp" }: { v: number | null | undefined; unit?: string }) {
  if (v === 0 || v == null) return <span className="font-mono text-[10.5px] text-text-muted">—</span>;
  const col = deltaColor(v);
  const arrow = v > 0 ? "▲" : "▼";
  return (
    <span className="font-mono text-[10.5px] font-semibold" style={{ color: col }}>
      {arrow} {Math.abs(v)}{unit}
    </span>
  );
}

export function ProbBar({ value, height = 6, color }: { value: number; height?: number; color?: string }) {
  const c = color || probColor(value);
  const w = Math.max(1, value);
  return (
    <div className="flex-1 bg-surface-secondary rounded-full overflow-hidden" style={{ height }}>
      <div className="h-full rounded-full transition-all duration-500" style={{ width: `${w}%`, background: c }} />
    </div>
  );
}

/**
 * The leading word every bracket label in one histogram restates, or "".
 *
 * #2564 clause 3: the September blocks on /economics render eight rows reading
 * `Exactly …`, `Exactly …`, `Exactly …` — eight different questions, eight
 * different probabilities, and nothing on screen telling them apart. The labels
 * are `Exactly 3.5%`, `Exactly 3.6%`, `Exactly 2.1%`: the value is present and
 * correct in the payload, and the shared word is what eats the column, so the
 * distinguishing suffix is the part that gets truncated away.
 *
 * The idiom is `sharedFamilyPrefix`'s (#2662/#5191, `lib/propFamily.ts`) and
 * the three guards are lifted from it — but not the code: that one retreats to
 * the last `": "` boundary, which a bracket label does not have, so it returns
 * "" on every specimen here. Same rule, different boundary.
 *
 *  1. two or more DISTINCT labels — sharedness across one row is not evidence
 *     of anything;
 *  2. the prefix is a whole leading word, shared by every label;
 *  3. it never strips a label to nothing, and never makes two labels that
 *     differed read the same. A histogram whose rows are told apart only by
 *     the prefix must keep it;
 *  4. IT NEVER STRIPS A BOUND. `Exactly 3.5%` is a bucket and the word is
 *     restated by the seven rows around it; `At least 370` is a cumulative
 *     threshold and the word is the meaning — `least 370` and `370` are both
 *     worse than what they replace. The vocabulary is `economics.py`'s own
 *     `_CUMULATIVE_PREFIXES`, mirrored rather than re-derived, so a rung this
 *     page already knows to keep raw is a rung this label rule keeps whole.
 */
const BOUND_WORDS = [
  "above", "at", "least", "more", "over", "greater", "below", "before",
  "under", "less", "than",
];

export function sharedBucketPrefix(labels: string[]): string {
  const distinct = Array.from(new Set(labels));
  if (distinct.length < 2) return "";

  const lead = /^(\S+\s+)/.exec(distinct[0]);
  if (!lead) return "";
  const prefix = lead[1];
  if (!distinct.every(l => l.startsWith(prefix))) return "";
  if (BOUND_WORDS.includes(prefix.trim().toLowerCase())) return "";

  const stripped = distinct.map(l => l.slice(prefix.length).trim());
  if (stripped.some(s => !s)) return "";
  if (new Set(stripped).size !== distinct.length) return "";
  return prefix;
}

/**
 * The longest label the side column holds whole: 88px of 10px mono is ~14
 * characters. `1.9 to 2.1%` (11) and `0.0% or Below` (13) fit; a combo leg
 * does not.
 */
const SIDE_LABEL_MAX_CHARS = 14;

const BUCKET_UNIT_MULT: Record<string, number> = {
  k: 1e3,
  thousand: 1e3,
  m: 1e6,
  million: 1e6,
  b: 1e9,
  billion: 1e9,
  t: 1e12,
  trillion: 1e12,
};

const BUCKET_NUM_PATTERN = "[-+]?\\d+(?:,\\d{3})*(?:\\.\\d+)?";
const BUCKET_UNIT_PATTERN = "(?:%|\\s*(?:thousand|million|billion|trillion|[kmbtKMBT])\\b|\\s*(?:st|nd|rd|th)\\b|\\s*bps\\b)?";
const BUCKET_RANGE_RE = new RegExp(
  `^(?:rank\\s+)?\\$?(${BUCKET_NUM_PATTERN})(${BUCKET_UNIT_PATTERN})\\s*(?:to|[–—-])\\s*\\$?(${BUCKET_NUM_PATTERN})(${BUCKET_UNIT_PATTERN})$`,
  "i"
);
const BUCKET_LOWER_PREFIX_RE = new RegExp(
  `^(?:<|≤|<=|below\\s+|under\\s+|less\\s+than\\s+|at\\s+most\\s+)\\$?(${BUCKET_NUM_PATTERN})(${BUCKET_UNIT_PATTERN})$`,
  "i"
);
const BUCKET_LOWER_SUFFIX_RE = new RegExp(
  `^\\$?(${BUCKET_NUM_PATTERN})(${BUCKET_UNIT_PATTERN})\\s+(?:or\\s+(?:below|less|lower|under)|and\\s+(?:below|under))$`,
  "i"
);
const BUCKET_ORDINAL_HIGHER_RE = /^(\d+)\s*(?:st|nd|rd|th)\s+or\s+higher$/i;
const BUCKET_ORDINAL_BELOW_RE = /^below\s+(\d+)\s*(?:st|nd|rd|th)$/i;
const BUCKET_UPPER_PREFIX_RE = new RegExp(
  `^(?:>|≥|>=|above\\s+|at\\s+least\\s+|over\\s+|more\\s+than\\s+|greater\\s+than\\s+)\\$?(${BUCKET_NUM_PATTERN})(${BUCKET_UNIT_PATTERN})$`,
  "i"
);
const BUCKET_UPPER_SUFFIX_RE = new RegExp(
  `^\\$?(${BUCKET_NUM_PATTERN})(${BUCKET_UNIT_PATTERN})(?:\\+|\\s+or\\s+(?:above|more|higher)|\\s+and\\s+(?:above|more|higher))$`,
  "i"
);
const BUCKET_EXACT_RE = new RegExp(
  `^(?:exactly\\s+)?\\$?(${BUCKET_NUM_PATTERN})(${BUCKET_UNIT_PATTERN})$`,
  "i"
);

function bucketUnitMult(unit?: string): number {
  if (!unit) return 1;
  return BUCKET_UNIT_MULT[unit.trim().toLowerCase()] ?? 1;
}

export function parseNumericBucketSortKey(label: string): [number, number, number] | null {
  const s = (label || "").trim();
  if (!s || (s.includes(",") && s.includes(":"))) return null;
  let m = BUCKET_ORDINAL_HIGHER_RE.exec(s);
  if (m) {
    const v = parseFloat(m[1]);
    return [v, -1, v];
  }
  m = BUCKET_ORDINAL_BELOW_RE.exec(s);
  if (m) {
    const v = parseFloat(m[1]);
    return [v, 2, v];
  }
  m = BUCKET_RANGE_RE.exec(s);
  if (m) {
    const v1 = parseFloat(m[1].replace(/,/g, ""));
    const v2 = parseFloat(m[3].replace(/,/g, ""));
    const u1 = (m[2] || "").trim() || (m[4] || "").trim();
    const u2 = (m[4] || "").trim() || u1;
    return [v1 * bucketUnitMult(u1), 0, v2 * bucketUnitMult(u2)];
  }
  for (const rx of [BUCKET_LOWER_PREFIX_RE, BUCKET_LOWER_SUFFIX_RE]) {
    m = rx.exec(s);
    if (m) {
      const v = parseFloat(m[1].replace(/,/g, "")) * bucketUnitMult(m[2]);
      return [v, -1, v];
    }
  }
  for (const rx of [BUCKET_UPPER_PREFIX_RE, BUCKET_UPPER_SUFFIX_RE]) {
    m = rx.exec(s);
    if (m) {
      const v = parseFloat(m[1].replace(/,/g, "")) * bucketUnitMult(m[2]);
      return [v, 1, v];
    }
  }
  m = BUCKET_EXACT_RE.exec(s);
  if (m) {
    const v = parseFloat(m[1].replace(/,/g, "")) * bucketUnitMult(m[2]);
    return [v, 0, v];
  }
  const fallbackScale = parseNumericalScaleKey(s);
  if (fallbackScale) {
    return [fallbackScale.primary, fallbackScale.boundRank, fallbackScale.secondary];
  }
  return null;
}

export function orderNumericBuckets(buckets: [number, string][]): [number, string][] {
  if (buckets.length < 2) return buckets;
  const keyed: { key: [number, number, number]; idx: number; item: [number, string] }[] = [];
  for (let i = 0; i < buckets.length; i++) {
    const key = parseNumericBucketSortKey(buckets[i][1]);
    if (!key) return buckets;
    keyed.push({ key, idx: i, item: buckets[i] });
  }
  return keyed
    .sort(
      (a, b) =>
        a.key[0] - b.key[0] ||
        a.key[1] - b.key[1] ||
        a.key[2] - b.key[2] ||
        a.idx - b.idx
    )
    .map((entry) => entry.item);
}

export function Histogram({ buckets, color }: {
  buckets: [number, string][]; color: string; height?: number;
}) {
  const shared = sharedBucketPrefix(buckets.map(b => b[1]));
  const label = (raw: string) => (shared && raw.startsWith(shared) ? raw.slice(shared.length).trim() : raw);
  // A combo market's buckets are two legs each — `Headline: 0.5% or above,
  // Core: 0.3% or above`. No side column holds that: at 88px the September
  // combo printed three identical `0.5% or above…` rows and three `Exactly
  // 0.4%,…` rows, so 37.5% and 37% could not be told apart. When any label
  // outgrows the column, every row puts its label on its own full-width line
  // above the bar, unstripped (the leading `Headline:` names a leg; it is not
  // boilerplate) and wrapping rather than truncating.
  const stacked = buckets.some(b => label(b[1]).length > SIDE_LABEL_MAX_CHARS);
  // Direction 228 (#12885): numeric/count/rate buckets order numerically even
  // when stacked; combo legs with `,` and `:` return null in parseNumericBucketSortKey
  // so `orderNumericBuckets` leaves combo markets untouched.
  const ordered = orderNumericBuckets(buckets);
  const max = Math.max(...ordered.map(b => b[0]));
  const peak = ordered.reduce((best, b, i) => (b[0] > ordered[best][0] ? i : best), 0);
  if (stacked) {
    return (
      <div className="flex flex-col gap-1.5">
        {ordered.map((b, i) => {
          const w = max > 0 ? (b[0] / max) * 100 : 0;
          const isPeak = i === peak;
          return (
            <div key={i} className="flex flex-col gap-0.5" data-histogram-row="stacked">
              <span className={`font-mono text-[10px] leading-snug break-words ${isPeak ? "text-text-primary font-semibold" : "text-text-secondary"}`}>{b[1]}</span>
              <div className="flex items-center gap-1.5">
                <div className="flex-1 h-[10px] bg-surface-secondary rounded-sm overflow-hidden">
                  <div className="h-full rounded-sm" style={{
                    width: `${Math.max(w, 1.5)}%`,
                    background: color,
                    opacity: isPeak ? 1 : 0.35 + (b[0] / max) * 0.45,
                  }} />
                </div>
                <span className="font-mono text-[10px] font-semibold w-[32px] text-right shrink-0" style={{ color: isPeak ? "var(--text-primary)" : "var(--text-muted)" }}>
                  {formatServedPercent(b[0])}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-px">
      {ordered.map((b, i) => {
        const w = max > 0 ? (b[0] / max) * 100 : 0;
        const isPeak = i === peak;
        return (
          <div key={i} className="flex items-center gap-1.5 h-[22px]">
            {/* Sized to its content between a floor and a ceiling, not pinned
                at 56px. A range label ("1.9 to 2.1%") needs ~72px at this size
                and was ellipsised to `1.9 to 2…` — the reader could not tell
                2.0% from 2.1% on the modal outcome of the next CPI print. The
                bar track beside it is `flex-1` and had the room to spare. The
                ceiling keeps a long label from starving the bar, and `truncate`
                stays as the last resort rather than the first. */}
            <span className="font-mono text-[10px] text-text-secondary min-w-[56px] max-w-[88px] text-right shrink-0 truncate">{label(b[1])}</span>
            <div className="flex-1 h-[16px] bg-surface-secondary rounded-sm overflow-hidden">
              <div className="h-full rounded-sm" style={{
                width: `${Math.max(w, 1.5)}%`,
                background: color,
                opacity: isPeak ? 1 : 0.35 + (b[0] / max) * 0.45,
              }} />
            </div>
            <span className="font-mono text-[10px] font-semibold w-[32px] text-right shrink-0" style={{ color: isPeak ? "var(--text-primary)" : "var(--text-muted)" }}>
              {formatServedPercent(b[0])}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export function MarketRow({ q, prob, src, delta, leader, marketId }: {
  q: string; prob: number; src: string; delta?: number | null; leader?: string | null;
  /** The market this row prices. Present ⇒ the row opens `/futures/{id}`, the
   *  same destination the identical card has on /politics and /entertainment
   *  (#8039: all 346 /economics rows were inert). Absent ⇒ the row stays a
   *  plain row — some payload rows (index "today" moves, WTI brackets) carry
   *  no market id, and a link to `/futures/undefined` is worse than none. */
  marketId?: number | null;
}) {
  const col = probColor(prob);
  const body = (
    <>
      <div className="flex items-center justify-between gap-2">
        <div className="flex-1 text-[13px] text-text-secondary leading-snug min-w-0">{q}</div>
        <div className="flex items-center gap-2 shrink-0">
          <div className="w-[80px] h-[4px] bg-surface-secondary rounded-full overflow-hidden">
            <div className="h-full rounded-full" style={{ width: `${Math.max(prob, 3)}%`, background: col }} />
          </div>
          <span className="font-mono text-[18px] font-semibold min-w-[54px] whitespace-nowrap text-right" style={{ color: col }}>
            {formatServedPercent(prob)}
          </span>
        </div>
      </div>
      {/* Wraps rather than truncates. The leader is the longest thing on this
          line ("Above 5.6 million barrels/day") and the one a truncation
          destroys: weather measured 8/8 leaders cut at 390px when the same
          content was laid out as a nowrap row (ux/1083, #3147). Each piece
          stays whole and takes the next line when it must. */}
      {leader ? (
        <div className="flex items-center flex-wrap gap-1.5 mt-1">
          <span
            data-testid="econ-market-leader"
            className="text-[11px] font-semibold text-text-secondary"
          >
            {leader}
          </span>
        </div>
      ) : null}
    </>
  );
  const rowClass = "block py-2.5 border-t border-surface-secondary";
  return marketId != null ? (
    <Link
      href={`/futures/${marketId}`}
      data-testid="econ-market-row-link"
      className={`${rowClass} hover:bg-surface-secondary/60 transition-colors`}
    >
      {body}
    </Link>
  ) : (
    <div className={rowClass}>{body}</div>
  );
}

export function FooterNote({ left, right }: { left: string; right?: string }) {
  return (
    <div className="mt-3.5 pt-2.5 border-t border-dashed border-surface-border flex justify-between items-center text-[11px] text-text-muted">
      <span>{left}</span>
      {right && <span className="font-mono">{right}</span>}
    </div>
  );
}

export function ProbNum({ value, size = 36, color, suffix = "%" }: {
  value: number | string; size?: number; color?: string; suffix?: string;
}) {
  const c = color || (typeof value === "number" ? probColor(value) : "#10B981");
  // `suffix=""` prints a price in this slot ("3.10"), which is no percent.
  const parts = typeof value === "number" && suffix === "%" ? servedPercentParts(value) : null;
  return (
    <span className="font-mono font-semibold tracking-tight leading-none" style={{ fontSize: size, color: c }}>
      {parts ? `${parts.marker ?? ""}${parts.digits}` : typeof value === "number" ? Math.round(value) : value}
      {suffix && <span style={{ fontSize: size * 0.42, opacity: 0.7 }}>{suffix}</span>}
    </span>
  );
}
