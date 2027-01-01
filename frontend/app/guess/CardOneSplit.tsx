"use client";

// Card 1 as the ad's own picture (#15273): two bright halves with OR between them, filling the
// screen down to the tab bar. Every part of a half is its answer. With `clover`, the clover from the ad
// stands between them with its eyes shut and leans to one half, then the other.

import { useRef } from "react";

import type { SideCard, VersusCard } from "@/lib/guess/types";

import PureLuckFace from "./PureLuckFace";
import { nudgeClass } from "./useCardOneNudge";
import { CloverPicks, type CloverPick } from "./useCloverFirst";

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
  nudged = false,
  cloverPick = null,
}: {
  card: SideCard | VersusCard;
  onAnswer: (place: number) => void;
  clover?: boolean;
  /** Each of two answers by its short name, with its full words small under it. */
  short?: boolean;
  /** Nothing tapped for a while: the halves move a little, and the mark between them says what to do. */
  nudged?: boolean;
  /** The clover picked first: its pick stands between the halves until the nudge takes the place. */
  cloverPick?: CloverPick | null;
}) {
  const picks = nudged ? null : cloverPick;
  const inWords = nudged || picks !== null;
  const fullWordsUnder = short && card.kind === "versus";
  // A short name with its full words under it is taller. On a short phone the emoji moves into the name's
  // line and the clover gets less room. Two lines of each are then 122px (32 + 45 + 2 + 35 + 8), under
  // the least height of a half, 128px, so the last full words end above the privacy banner.
  const [topRoom, bottomRoom] = !clover
    ? ["pb-7 pt-3", "pb-3 pt-7"]
    : fullWordsUnder
      ? ["pb-10 pt-2 [@media(max-height:599px)]:pb-8", "pb-2 pt-10 [@media(max-height:599px)]:pt-8"]
      : ["pb-10 pt-2", "pb-2 pt-10"];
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
          className={`flex w-full flex-col items-center justify-center gap-1 text-center text-white active:brightness-90 ${
            fullWordsUnder ? "px-3 [@media(max-height:599px)]:gap-0.5" : "px-5"
          } ${i === 0 ? topRoom : bottomRoom} ${card.kind === "side" ? HALF_HEIGHT_UNDER_A_QUESTION : HALF_HEIGHT} ${
            HALVES[i % HALVES.length]
          }${nudgeClass(nudged, i === 1)}`}
        >
          {!fullWordsUnder && (
            <span className={`leading-none ${clover || half.small ? "text-4xl" : "text-5xl"}`} aria-hidden="true">
              {half.emoji}
            </span>
          )}
          <span className={`text-xl font-black leading-tight text-balance${fullWordsUnder ? " [@media(max-height:599px)]:text-[1.125rem]" : ""}`}>
            {fullWordsUnder && (
              <span
                className="mb-1 block text-4xl leading-none [@media(max-height:599px)]:mb-0 [@media(max-height:599px)]:mr-1.5 [@media(max-height:599px)]:inline [@media(max-height:599px)]:text-[1.125rem]"
                aria-hidden="true"
              >
                {half.emoji}
              </span>
            )}
            {half.words}
          </span>
          {half.small && <span className="text-sm font-bold leading-tight text-balance">{half.small}</span>}
        </button>
      ))}
      <span
        // With words on it, it looks like a button. A tap on it must not answer for whichever half is under it.
        className={`absolute left-1/2 top-1/2 flex ${clover ? "h-14" : "h-11"} ${
          inWords ? `gap-1.5 whitespace-nowrap ${clover && !picks ? "pl-1.5 pr-4" : "px-4"}` : `pointer-events-none ${clover ? "w-14" : "w-11"}`
        } -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-surface-card text-sm font-black text-text-primary`}
        aria-hidden="true"
        data-testid="between-halves"
      >
        {picks ? <CloverPicks pick={picks} /> : clover ? <PureLuckFace pose="picking" size={42} className="clover-picks" /> : nudged ? null : "OR"}
        {nudged && <span className="text-base" data-testid="nudge-words">Tap your guess</span>}
      </span>
    </div>
  );
}
