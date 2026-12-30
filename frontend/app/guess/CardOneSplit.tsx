"use client";

// Card 1 as the ad's own picture (#15273): two bright halves with OR between them, filling the
// screen down to the tab bar. Every part of a half is its answer. With `clover`, the clover from the ad
// stands between them with its eyes shut and leans to one half, then the other.

import { useRef } from "react";

import type { SideCard, VersusCard } from "@/lib/guess/types";

import PureLuckFace from "./PureLuckFace";

const HALVES = ["bg-blue-700", "bg-fuchsia-800"];

/** A second tap on the ad can land here as the page comes up. It is not an answer. */
const FIRST_MOMENT_MS = 400;

// What is left of a phone's screen under the site header and the card's first lines, and above the
// tab bar and the privacy banner, in two.
const HALF_HEIGHT =
  "min-h-[clamp(8rem,calc((100svh-57px-env(safe-area-inset-bottom)-var(--consent-banner-height,0px)-13rem)/2),15rem)]";
// A card with one question says it all above the halves, in up to four lines.
const HALF_HEIGHT_UNDER_A_QUESTION =
  "min-h-[clamp(8rem,calc((100svh-57px-env(safe-area-inset-bottom)-var(--consent-banner-height,0px)-14.5rem)/2),15rem)]";

interface Half {
  /** The guess a tap here makes. */
  place: number;
  name: string;
  emoji: string;
  words: string;
  small?: string;
}

function halvesOf(card: SideCard | VersusCard, short: boolean): Half[] {
  if (card.kind === "versus") {
    return card.options.map((option, place) =>
      short
        ? { place, name: `${option.short}. ${option.label}`, emoji: option.emoji, words: option.short, small: option.label }
        : { place, name: option.label, emoji: option.emoji, words: option.label },
    );
  }
  // Above stands above Below. The guess each one makes is the card's own.
  return [
    { place: 1, name: "More likely than not, above 50 percent", emoji: "⬆️", words: "More likely than not", small: "Above 50%" },
    { place: 0, name: "Less likely than not, below 50 percent", emoji: "⬇️", words: "Less likely than not", small: "Below 50%" },
  ];
}

export default function CardOneSplit({
  card,
  onAnswer,
  clover = false,
  short = false,
}: {
  card: SideCard | VersusCard;
  onAnswer: (place: number) => void;
  clover?: boolean;
  /** Each of two answers by its short name, with its full words small under it. */
  short?: boolean;
}) {
  const [topRoom, bottomRoom] = clover ? ["pb-10 pt-2", "pb-2 pt-10"] : ["pb-7 pt-3", "pb-3 pt-7"];
  // A short name with its full words under it is taller. On a short phone the emoji gives up the room,
  // so the last of those words still shows above the privacy banner.
  const fullWordsUnder = short && card.kind === "versus";
  const upSince = useRef(Date.now());
  return (
    <div className="relative grid overflow-hidden rounded-3xl" data-testid="card-one-split">
      {halvesOf(card, short).map((half, i) => (
        <button
          key={half.name}
          type="button"
          aria-label={half.name}
          onClick={() => {
            if (Math.abs(Date.now() - upSince.current) >= FIRST_MOMENT_MS) onAnswer(half.place);
          }}
          data-testid={`tap-${half.place}`}
          className={`flex w-full flex-col items-center justify-center gap-1 ${fullWordsUnder ? "[@media(max-height:599px)]:gap-0.5 " : ""}px-5 text-center text-white active:brightness-90 ${
            i === 0 ? topRoom : bottomRoom
          } ${card.kind === "side" ? HALF_HEIGHT_UNDER_A_QUESTION : HALF_HEIGHT} ${HALVES[i % HALVES.length]}`}
        >
          <span
            className={`leading-none ${clover || half.small ? "text-4xl" : "text-5xl"}${fullWordsUnder ? " [@media(max-height:599px)]:text-[1.5rem]" : ""}`}
            aria-hidden="true"
          >
            {half.emoji}
          </span>
          <span className="text-xl font-black leading-tight text-balance">{half.words}</span>
          {half.small && <span className="text-sm font-bold leading-tight text-balance">{half.small}</span>}
        </button>
      ))}
      <span
        className={`pointer-events-none absolute left-1/2 top-1/2 flex ${clover ? "h-14 w-14" : "h-11 w-11"} -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-surface-card text-sm font-black text-text-primary`}
        aria-hidden="true"
        data-testid="between-halves"
      >
        {clover ? <PureLuckFace pose="picking" size={42} className="clover-picks" /> : "OR"}
      </span>
    </div>
  );
}
