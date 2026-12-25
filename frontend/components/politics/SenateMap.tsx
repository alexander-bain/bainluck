"use client";

import { useState } from "react";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import s from "@/app/politics/politics.module.css";

/** The Senate races by state, drawn by both the phone redesign and the older page (#11949). */

const STATE_GRID = [
  ["", "", "", "", "", "", "", "", "", "", "AK"],
  ["", "", "", "", "", "", "", "", "", "", ""],
  ["", "", "", "", "", "", "", "", "", "ME", ""],
  ["WA", "", "MT", "ND", "MN", "WI", "", "MI", "", "VT", "NH"],
  ["OR", "ID", "WY", "SD", "IA", "IL", "IN", "OH", "PA", "NY", "MA"],
  ["CA", "NV", "UT", "CO", "NE", "MO", "KY", "WV", "VA", "NJ", "CT"],
  ["", "AZ", "NM", "KS", "AR", "TN", "NC", "SC", "MD", "DE", "RI"],
  ["HI", "", "", "OK", "LA", "MS", "AL", "GA", "", "", ""],
  ["", "", "", "TX", "", "", "", "FL", "", "", ""],
];

/** The leading party's colour, deeper the further the race is from even. */
function tint(p: number): { backgroundColor: string; opacity: number } {
  return {
    backgroundColor: p >= 50 ? "var(--party-democratic)" : "var(--party-republican)",
    opacity: 0.25 + (Math.abs(p - 50) / 50) * 0.7,
  };
}

function LegendSwatch({ color, opacity, label }: { color: string; opacity: number; label: string }) {
  return (
    <span className="inline-flex items-center gap-1">
      <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: color, opacity }} /> {label}
    </span>
  );
}

export default function SenateMap({
  map,
  className = "",
}: {
  map: Record<string, number> | null | undefined;
  className?: string;
}) {
  const [hover, setHover] = useState<{ st: string; p: number } | null>(null);

  if (!map || Object.keys(map).length === 0) return null;
  const count = Object.keys(map).length;

  return (
    <div
      className={`rounded-2xl border border-surface-border bg-surface-card p-4 ${className}`}
      data-testid="politics-senate-map"
    >
      <div className="mb-2.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h3 className="text-sm font-semibold text-text-primary">Senate races by state</h3>
        <span className="flex items-center gap-2 text-[11px] text-text-muted">
          <LegendSwatch color="var(--party-republican)" opacity={0.85} label="R likely" />
          <LegendSwatch color="var(--party-democratic)" opacity={0.85} label="D likely" />
          <LegendSwatch color="var(--surface-border)" opacity={1} label="No race data" />
        </span>
      </div>
      <div className={s.senateGrid}>
        {STATE_GRID.flatMap((row, r) =>
          row.map((st, c) => {
            if (!st)
              return <div key={`${r}-${c}`} />;
            const p = map[st];
            const empty = p == null;
            return (
              <button
                key={`${r}-${c}`}
                type="button"
                disabled={empty}
                aria-label={empty ? `${st}, no race data` : `${st}, ${formatProbabilityPercent(p / 100)} Democratic probability`}
                className={`relative ${empty ? s.senateCellEmpty : s.senateCell}`}
                onMouseEnter={() => !empty && setHover({ st, p })}
                onMouseLeave={() => setHover(null)}
                onFocus={() => !empty && setHover({ st, p })}
                onBlur={() => setHover(null)}
                onClick={() => setHover({ st, p })}
              >
                {!empty && <span aria-hidden="true" className="absolute inset-0 rounded" style={tint(p)} />}
                <span className="relative">{st}</span>
              </button>
            );
          })
        )}
      </div>
      <div className="mt-2.5 flex flex-wrap justify-between gap-x-3 gap-y-1 text-[11px] text-text-muted">
        <span>{count} {count === 1 ? "state" : "states"} with Senate race data · Select a state for detail</span>
        {hover && (
          <span className="font-mono text-text-primary">
            <b>{hover.st}</b> — Dem prob <b className={s.probNum}>{formatProbabilityPercent(hover.p / 100)}</b>
          </span>
        )}
      </div>
    </div>
  );
}
