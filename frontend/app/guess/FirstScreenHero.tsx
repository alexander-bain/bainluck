"use client";

import { useEffect, useState } from "react";

import {
  allFirstScreenExamplesHaveEmoji,
  normalizeFirstScreenExamples,
  type GuessFirstScreenExample,
} from "@/lib/guess/examples";
import { yesterdayLine } from "@/lib/guess/yesterday";

/**
 * Call 229: keep the first screen's primary CTA button pinned directly above the
 * mobile tab bar (57px) and any visible privacy banner (`--consent-banner-height`)
 * whenever its natural place sits below the browser viewport, then un-stick cleanly
 * in its own spot once scrolled into view. Uses light-mode surface tokens only.
 */
export const FIRST_SCREEN_STICKY_CTA_CLASS =
  "sticky bottom-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px))] z-40 -mx-1 bg-surface-deep/95 px-1 py-2 backdrop-blur-sm md:static md:mx-0 md:bg-transparent md:p-0 md:backdrop-blur-none";

interface FirstScreenHeroProps {
  examples?: readonly GuessFirstScreenExample[] | null;
  taglineTestId: string;
  notBettingTestId: string;
}

/**
 * Call 247 (#15230): draw a solid danger-color line at least 3pt tall (scaling with
 * text size) across ordinary-ink words, wrapping cleanly across lines at 200% text.
 */
function CrossedOutWords({ text, className = "text-lg" }: { text: string; className?: string }) {
  const words = text.split(" ");
  return (
    <span
      aria-hidden="true"
      data-testid="identity-word"
      className={`inline-flex flex-wrap font-medium text-text-primary ${className}`}
    >
      {words.map((word, idx) => (
        <span key={`${word}-${idx}`} className="relative inline-block whitespace-pre">
          {word}
          {idx < words.length - 1 ? " " : ""}
          <span
            aria-hidden="true"
            data-testid="identity-strike-line"
            className="pointer-events-none absolute inset-x-0 top-1/2 h-[max(3px,0.16em)] -translate-y-1/2 bg-accent-danger"
          />
        </span>
      ))}
    </span>
  );
}

const MARK_CLASS = "inline-flex h-[1.15em] w-[1.15em] shrink-0 items-center justify-center rounded-full text-white";

function CrossMark({ className }: { className: string }) {
  return (
    <span aria-hidden="true" data-testid="identity-mark" className={`${MARK_CLASS} bg-accent-danger ${className}`}>
      <svg
        viewBox="0 0 16 16"
        className="h-[0.62em] w-[0.62em]"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
        aria-hidden="true"
      >
        <path d="M4 4l8 8M12 4l-8 8" />
      </svg>
    </span>
  );
}

function TickMark({ className }: { className: string }) {
  return (
    <span aria-hidden="true" data-testid="identity-mark" className={`${MARK_CLASS} bg-accent-brand ${className}`}>
      <svg
        viewBox="0 0 16 16"
        className="h-[0.65em] w-[0.65em]"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M3.5 8.5l3 3 6-7" />
      </svg>
    </span>
  );
}

/**
 * The first screen's message, short enough to stand above an ad visitor's first card (#15273).
 * They land on the card and never see the hero below. Where a score comes after the first few
 * cards, it says how short that is, in place of the two lines on what the game is. Otherwise a
 * short phone drops the last line, so both answers still show. With `clover`, the ad's clover is on
 * the card below, and the line is the ad's own dare. `answered` is how many of those cards the
 * visitor has answered already, by tapping a side of the ad.
 *
 * An ad visitor who played yesterday gets yesterday's score in the same line instead, so nothing
 * moves. A friend sent one question shares this line, and gets it with no `gameDay` and no look back.
 */
export function AdVisitorIdentity({
  gameDay,
  scoreAfter,
  clover = false,
  answered = 0,
}: {
  gameDay: string | null;
  scoreAfter: number | null;
  clover?: boolean;
  answered?: number;
}) {
  const [yesterday, setYesterday] = useState<string | null>(null);
  useEffect(() => {
    if (gameDay === null) {
      setYesterday(null);
      return;
    }
    let left = false;
    void yesterdayLine(gameDay).then((line) => {
      if (!left) setYesterday(line);
    });
    return () => {
      left = true;
    };
  }, [gameDay]);
  return (
    <div className="text-center" data-testid="ad-visitor-identity">
      <ul className="flex flex-wrap items-center justify-center gap-x-4 gap-y-1">
        <li className="flex items-center gap-1.5" data-testid="identity-row-not-gambling">
          <CrossMark className="text-sm" />
          <CrossedOutWords text="Gambling" className="text-sm" />
          <span className="sr-only">Not gambling</span>
        </li>
        <li className="flex items-center gap-1.5" data-testid="identity-row-not-market">
          <CrossMark className="text-sm" />
          <CrossedOutWords text="A prediction market" className="text-sm" />
          <span className="sr-only">Not a prediction market</span>
        </li>
        <li className="flex basis-full items-center justify-center gap-2" data-testid="identity-row-guessing-game">
          <TickMark className="text-base" />
          <span data-testid="identity-word" className="text-lg font-black leading-tight text-text-primary">
            {yesterday ??
              (scoreAfter === null
                ? "A free daily guessing game"
                : clover
                  ? `Beat this clover in ${scoreAfter} guesses`
                  : `${scoreAfter - answered}${answered > 0 ? " more" : ""} quick guesses, then your score`)}
          </span>
        </li>
      </ul>
      {scoreAfter === null && (
        <p
          className="mt-0.5 text-sm leading-tight text-text-primary [@media(max-height:599px)]:hidden"
          data-testid="ad-visitor-tagline"
        >
          Guess what the world thinks will happen.
        </p>
      )}
    </div>
  );
}

/**
 * Shared first-screen hero for `/guess/start` and `/guess` home (`709: D and B`).
 * Keeps one source of truth across both start surfaces using light-mode tokens only.
 */
export default function FirstScreenHero({
  examples,
  taglineTestId,
  notBettingTestId,
}: FirstScreenHeroProps) {
  const validExamples = normalizeFirstScreenExamples(examples);
  const showSymbols = allFirstScreenExamplesHaveEmoji(validExamples);

  return (
    <div className="pt-0 text-center sm:pt-3 lg:pt-5">
      <h1 className="text-3xl font-black leading-none tracking-tight text-text-primary sm:text-4xl">Oddly Fun</h1>

      <ul
        className="mx-auto mt-1.5 inline-flex flex-col items-start gap-1 text-left sm:mt-3.5 sm:gap-1.5"
        data-testid="first-screen-identity"
      >
        <li className="flex items-start gap-2.5" data-testid="identity-row-not-gambling">
          <CrossMark className="mt-[0.15em] text-lg" />
          <CrossedOutWords text="Gambling" />
          <span className="sr-only">Not gambling</span>
        </li>

        <li className="flex items-start gap-2.5" data-testid="identity-row-not-market">
          <CrossMark className="mt-[0.15em] text-lg" />
          <CrossedOutWords text="A prediction market" />
          <span className="sr-only">Not a prediction market</span>
        </li>

        <li className="flex items-start gap-2.5" data-testid="identity-row-guessing-game">
          <TickMark className="mt-[0.2em] text-lg" />
          <span data-testid="identity-word" className="text-xl font-black leading-tight text-text-primary sm:leading-normal">
            A free daily guessing game
          </span>
        </li>
      </ul>

      <p
        className="mx-auto mt-1.5 max-w-[22rem] text-lg font-normal leading-tight text-text-primary text-balance sm:mt-3.5 sm:max-w-[19rem] sm:leading-snug"
        data-testid={taglineTestId}
      >
        Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.
      </p>

      {validExamples.length === 3 ? (
        <div
          className="mx-auto mt-1.5 max-w-md rounded-3xl border-2 border-surface-border bg-surface-card px-3 py-1.5 text-left sm:mt-4 sm:p-4"
          data-testid="start-examples"
        >
          <p className="text-sm font-black leading-tight text-text-primary sm:text-base">The world thinks there&apos;s…</p>
          <ul className="mt-1 space-y-1 sm:mt-2.5 sm:space-y-2.5">
            {validExamples.map((example, idx) => (
              <li
                key={`${example.percent}-${idx}`}
                className={`flex items-center gap-2 sm:gap-3${idx === 2 ? " [@media(max-height:599px)]:hidden sm:flex" : ""}`}
                data-testid={`start-example-row-${idx}`}
              >
                {showSymbols ? (
                  <span
                    className="w-6 shrink-0 text-center text-xl leading-none sm:w-7 sm:text-2xl"
                    aria-hidden="true"
                    data-testid={`start-example-symbol-${idx}`}
                  >
                    {example.emoji}
                  </span>
                ) : null}
                <span
                  className="w-11 shrink-0 text-xl font-black tabular-nums leading-none text-text-primary sm:w-12 sm:text-2xl"
                  data-testid={`start-example-percent-${idx}`}
                >
                  {example.percent}%
                </span>
                <span className="min-w-0 flex-1 text-base font-normal leading-tight text-text-primary sm:leading-snug">
                  chance that {example.clause}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <p className="mt-1.5 text-sm font-bold leading-tight text-text-primary sm:mt-4 sm:text-base" data-testid={notBettingTestId}>
        Nothing to bet, nothing to buy.
      </p>
    </div>
  );
}
