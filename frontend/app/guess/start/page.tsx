"use client";

// /guess/start — THE FRONT DOOR (#14919). An unlisted prototype.
//
// ONE DOOR. A person who has never played sees one thing to do: play today's
// game. Three games offered at once is what overwhelms, so the other two wait:
// they appear by themselves once this device has finished today's game, and
// before that they sit behind one quiet control.
//
// NOT A BETTING SITE. The ruled sentence (646) stands directly under the name,
// above the button, where it is read before anything is tapped.

import Link from "next/link";
import { useEffect, useState } from "react";

import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { trackGuessStartDoorTap, trackGuessStartMoreWaysOpen } from "@/lib/guess/analytics";
import { hasPlayedTodayGame } from "@/lib/guess/storage";

const PRIMARY =
  "flex min-h-[56px] w-full items-center justify-center rounded-2xl bg-text-primary px-5 text-lg font-black text-white transition-transform active:scale-95";
const QUIET =
  "min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary active:scale-95";
const ROW =
  "block rounded-3xl border-2 border-surface-border bg-surface-card p-4 transition-transform active:scale-95";

interface Way {
  door: "rodeo" | "showdown" | "together";
  href: string;
  title: string;
  line: string;
  testId: string;
}

const MORE_WAYS: Way[] = [
  {
    door: "rodeo",
    href: "/guess/rodeo",
    title: "Keep going: the Rodeo",
    line: "Sliders, one after another. Stay within 20 points of the world's number and the run goes on. Your handicap is your average miss: lower is better.",
    testId: "start-way-rodeo",
  },
  {
    door: "showdown",
    href: "/guess/showdown",
    title: "Play it with someone: Showdown",
    line: "Ten sliders, one phone, no clock. The lowest average miss wins.",
    testId: "start-way-showdown",
  },
  {
    door: "together",
    href: "/guess",
    title: "Today's game, together",
    line: "The same cards as everyone else today. Add each name when the game asks who is playing.",
    testId: "start-way-together",
  },
];

export default function StartPage() {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  const [playedToday, setPlayedToday] = useState(false);
  const [opened, setOpened] = useState(false);

  // Read after the first paint, so the server's page and the browser's first
  // page are the same page.
  useEffect(() => {
    setPlayedToday(hasPlayedTodayGame());
  }, []);

  const showMore = playedToday || opened;

  return (
    <div className="px-1 pb-8">
      <div className="mx-auto max-w-md space-y-5">
        <div className="pt-6 text-center">
          <h1 className="text-4xl font-black text-text-primary">Oddly Fun</h1>
          <p className="mt-2 text-lg text-text-primary">Guess what the world thinks will happen.</p>
          <p className="mt-1 text-base font-bold text-text-primary" data-testid="start-not-betting">
            Nothing to bet, nothing to buy. Just a fun quiz.
          </p>
        </div>

        <Link
          href="/guess"
          className={PRIMARY}
          onClick={() => trackGuessStartDoorTap({ door: "today", played_today: playedToday })}
          data-testid="start-today"
        >
          {playedToday ? "See today's game" : "Play today's game"}
        </Link>
        <p className="text-center text-base text-text-secondary">Free. No account. A new set every day.</p>

        {showMore ? (
          <div className="space-y-3" data-testid="start-more-ways">
            <h2 className="text-sm font-black uppercase tracking-wide text-text-secondary">More ways to play</h2>
            {MORE_WAYS.map((way) => (
              <Link
                key={way.testId}
                href={way.href}
                className={ROW}
                onClick={() => trackGuessStartDoorTap({ door: way.door, played_today: playedToday })}
                data-testid={way.testId}
              >
                <span className="block text-lg font-black text-text-primary">{way.title}</span>
                <span className="mt-1 block text-base text-text-secondary">{way.line}</span>
              </Link>
            ))}
          </div>
        ) : (
          <p className="text-center">
            <button
              type="button"
              className={QUIET}
              onClick={() => {
                setOpened(true);
                trackGuessStartMoreWaysOpen({ played_today: playedToday });
              }}
              data-testid="start-open-more"
            >
              Other ways to play
            </button>
          </p>
        )}
      </div>
    </div>
  );
}
