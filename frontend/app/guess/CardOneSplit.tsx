"use client";

// Card 1 as the ad's own picture (#15273): two bright halves with OR between them, filling the
// screen down to the tab bar. Every part of a half is its answer.

import { useRef } from "react";

import type { VersusCard } from "@/lib/guess/types";

const HALVES = ["bg-blue-700", "bg-fuchsia-800"];

/** A second tap on the ad can land here as the page comes up. It is not an answer. */
const FIRST_MOMENT_MS = 400;

// What is left of a phone's screen under the site header and the card's first lines, and above the
// tab bar and the privacy banner, in two.
const HALF_HEIGHT =
  "min-h-[clamp(8rem,calc((100svh-57px-env(safe-area-inset-bottom)-var(--consent-banner-height,0px)-13rem)/2),15rem)]";

export default function CardOneSplit({ card, onAnswer }: { card: VersusCard; onAnswer: (place: number) => void }) {
  const upSince = useRef(Date.now());
  return (
    <div className="relative grid overflow-hidden rounded-3xl" data-testid="card-one-split">
      {card.options.map((option, i) => (
        <button
          key={option.label}
          type="button"
          aria-label={option.label}
          onClick={() => {
            if (Math.abs(Date.now() - upSince.current) >= FIRST_MOMENT_MS) onAnswer(i);
          }}
          data-testid={`tap-${i}`}
          className={`flex w-full flex-col items-center justify-center gap-1 px-5 text-center text-white active:brightness-90 ${
            i === 0 ? "pb-7 pt-3" : "pb-3 pt-7"
          } ${HALF_HEIGHT} ${HALVES[i % HALVES.length]}`}
        >
          <span className="text-5xl leading-none" aria-hidden="true">
            {option.emoji}
          </span>
          <span className="text-xl font-black leading-tight text-balance">{option.label}</span>
        </button>
      ))}
      <span
        className="pointer-events-none absolute left-1/2 top-1/2 flex h-11 w-11 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-surface-card text-sm font-black text-text-primary"
        aria-hidden="true"
      >
        OR
      </span>
    </div>
  );
}
