"use client";

import { trackGuessStartDoorTap } from "@/lib/guess/analytics";

import { RODEO_WAY, SHOWDOWN_WAY } from "./waysCopy";

const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";
const WAY_LINK =
  "flex flex-col justify-between rounded-2xl border border-surface-border bg-surface-elevated p-3 min-h-[84px] transition-transform active:scale-95";

const TWO_WAYS = [
  {
    ...RODEO_WAY,
    title: "The Rodeo",
    line: "Stay within 20 points and keep going.",
  },
  {
    ...SHOWDOWN_WAY,
    title: "Showdown",
    line: "Ten cards, one phone. Closest wins.",
  },
] as const;

export default function ResultsMoreWaysPanel() {
  return (
    <section className={`${PANEL} space-y-3`} data-testid="results-more-ways">
      <h2 className="text-base font-black text-text-primary">More to play</h2>
      <div className="grid grid-cols-2 gap-2">
        {TWO_WAYS.map((way) => (
          <a
            key={way.door}
            href={way.href}
            className={WAY_LINK}
            data-testid={`results-way-${way.door}`}
            onClick={() => trackGuessStartDoorTap({ door: way.door, played_today: true }, "more_ways")}
          >
            <span className="block text-sm font-black text-text-primary">{way.title}</span>
            <span className="mt-1 block text-xs leading-snug text-text-primary">{way.line}</span>
          </a>
        ))}
      </div>
    </section>
  );
}
