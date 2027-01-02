"use client";

// /guess/start — THE FRONT DOOR (#14919). An unlisted prototype.
//
// ALL THREE DOORS (Decision 819, #15868 item 10, ruled Tue Dec 15).
// Everyone sees the promoted Daily button plus Rodeo and Showdown directly
// below it at 390x664 without scrolling. Replaced Decision 674: A.
//
// NOT A BETTING SITE. The ruled sentence (646) stands directly under the name,
// above the button, where it is read before anything is tapped.

import Link from "next/link";
import { useEffect, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { usePlayChances } from "@/hooks/usePlayChances";
import { preloadFirebaseAuth } from "@/lib/firebase";
import { resolveWebFunnelCampaign } from "@/lib/funnelCount";
import { trackGuessStartDoorTap } from "@/lib/guess/analytics";
import { captureDailyFunnelAttribution, recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { type GuessFirstScreenExample } from "@/lib/guess/examples";
import { askAboutDay } from "@/lib/guess/playChances";
import { hasEverFinishedAnyDaily, hasPlayedTodayGame, pacificTodayPackId } from "@/lib/guess/storage";
import { fetchMyGuessGames } from "@/lib/guess/sync";

import FirstScreenHero, { FIRST_SCREEN_STICKY_CTA_CLASS } from "../FirstScreenHero";
import SinceYouPlayed from "../SinceYouPlayed";
import YourCallsRecapStrip from "../YourCallsRecapStrip";
import KnownForRodeoEntrance from "./KnownForRodeoEntrance";

import usePacificDay from "@/hooks/usePacificGuessDay";
import { RODEO_WAY, SHOWDOWN_WAY } from "../waysCopy";

const PRIMARY =
  "flex min-h-[56px] w-full items-center justify-center rounded-2xl bg-text-primary px-5 text-lg font-black text-white";
const DOOR_CARD =
  "flex min-h-[48px] items-center gap-1.5 rounded-2xl border-2 border-surface-border bg-surface-card px-2 py-2 text-left";
const SIGN_IN_PRIMARY =
  "min-h-[48px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white disabled:opacity-60";
const SIGN_IN_QUIET =
  "min-h-[48px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-5 text-base font-black text-text-primary disabled:opacity-60";
const ROW =
  "block rounded-3xl border-2 border-surface-border bg-surface-card p-4";

const COMPACT_DOORS = [
  { ...RODEO_WAY, testId: "start-way-rodeo" },
  { ...SHOWDOWN_WAY, testId: "start-way-showdown" },
] as const;

const TOGETHER_WAY = {
  door: "together" as const,
  href: "/guess?mode=together",
  title: "Today's game, together",
  line: "The same cards as everyone else today. Add each name when the game asks who is playing.",
  testId: "start-way-together",
};

export default function StartPageClient({
  examples = [],
  knownForAvailable = false,
}: {
  examples?: GuessFirstScreenExample[];
  knownForAvailable?: boolean;
}) {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  const [playedToday, setPlayedToday] = useState(false);
  const [hasFinishedAny, setHasFinishedAny] = useState(false);
  const [showSignInOptions, setShowSignInOptions] = useState(false);
  const [signingIn, setSigningIn] = useState(false);
  const auth = useOptionalAuthContext();
  const day = usePacificDay();
  // Asked for here so the Daily's first card already has the player's own chance on it.
  usePlayChances(day && !playedToday && !hasPlayedTodayGame() ? askAboutDay(day) : null);

  // No step is counted on this page, and the game's address carries no `?c=`. Read the
  // campaign link here, or the game counts everyone it brought under "none" (#15273).
  useEffect(() => {
    resolveWebFunnelCampaign();
    captureDailyFunnelAttribution();
    recordDailyFunnelStep("landing", { roundKey: pacificTodayPackId() });
  }, []);

  // Read after the first paint, so the server's page and the browser's first
  // page are the same page.
  useEffect(() => {
    if (!day) return;
    const localPlayed = hasPlayedTodayGame();
    setPlayedToday(localPlayed);
    setHasFinishedAny(hasEverFinishedAnyDaily());
    if (localPlayed || !auth || auth.isLoading || !auth.isAuthenticated) return;
    let cancelled = false;
    void fetchMyGuessGames(pacificTodayPackId(), {
      includeAnswers: false,
      getToken: auth.getToken,
    })
      .then((resp) => {
        if (!cancelled && resp?.daily_played) {
          setPlayedToday(true);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [auth, day]);

  const showTogether = playedToday || Boolean(!auth?.isLoading && auth?.isAuthenticated);

  const content = (
    <div className="mx-auto max-w-md space-y-2 sm:space-y-4">
      <FirstScreenHero
        examples={examples}
        taglineTestId="start-tagline"
        notBettingTestId="start-not-betting"
      />

      {/* Play's own scroller already ends above the tab bar and consent banner when active. */}
      <div
        className={knownForAvailable ? `${FIRST_SCREEN_STICKY_CTA_CLASS} max-md:bottom-0 max-md:py-1` : `${FIRST_SCREEN_STICKY_CTA_CLASS} max-md:py-1`}
        data-testid="start-today-sticky"
      >
        <Link
          href={playedToday ? "/guess?view=today" : "/guess?from=start"}
          className={PRIMARY}
          onClick={() => trackGuessStartDoorTap({ door: "today", played_today: playedToday })}
          data-testid="start-today"
        >
          {playedToday ? "See today's game" : "Play today's game"}
        </Link>
      </div>

      <div className="grid grid-cols-2 gap-2" data-testid="start-more-ways">
        {COMPACT_DOORS.map((way) => (
          <Link
            key={way.testId}
            href={way.href}
            className={DOOR_CARD}
            onClick={() => trackGuessStartDoorTap({ door: way.door, played_today: playedToday })}
            data-testid={way.testId}
          >
            <span aria-hidden="true" className="shrink-0 text-lg leading-none">
              {way.emoji}
            </span>
            <span className="min-w-0">
              <span className="block text-sm font-black leading-tight text-text-primary">{way.shortTitle}</span>
              <span className="block text-xs leading-tight tracking-[-0.01em] text-text-secondary">{way.shortLine}</span>
            </span>
          </Link>
        ))}
      </div>

      <p className="text-center text-sm text-text-secondary sm:text-base" data-testid="start-free-note">
        Free. No account. A new set every day.
      </p>

      {auth !== null && auth.isAuthAvailable && !auth.isLoading && !auth.isAuthenticated && hasFinishedAny ? (
          <div className="space-y-3 text-center" data-testid="start-existing-account">
            <button
              type="button"
              className="text-sm text-text-secondary transition-colors hover:text-text-primary"
              aria-expanded={showSignInOptions}
              onClick={() => {
                setShowSignInOptions((open) => !open);
                void preloadFirebaseAuth();
              }}
              data-testid="start-existing-account-sign-in"
            >
              Already have an account?{" "}
              <span className="font-bold text-text-primary underline">Sign in.</span>
            </button>
            {showSignInOptions ? (
              <div className="space-y-2 rounded-3xl border-2 border-surface-border bg-surface-card p-4 text-left" data-testid="start-sign-in-options">
                <button
                  type="button"
                  disabled={signingIn}
                  className={SIGN_IN_PRIMARY}
                  onClick={async () => {
                    setSigningIn(true);
                    try {
                      await auth.signInWithApple();
                    } finally {
                      setSigningIn(false);
                    }
                  }}
                  data-testid="start-sign-in-apple"
                >
                  Continue with Apple
                </button>
                <button
                  type="button"
                  disabled={signingIn}
                  className={SIGN_IN_QUIET}
                  onClick={async () => {
                    setSigningIn(true);
                    try {
                      await auth.signInWithGoogle();
                    } finally {
                      setSigningIn(false);
                    }
                  }}
                  data-testid="start-sign-in-google"
                >
                  Continue with Google
                </button>
                {auth.authError ? (
                  <p className="text-sm font-bold text-accent-danger" data-testid="start-sign-in-error" role="alert">
                    That did not work. Try again.
                  </p>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}

      {showTogether ? (
        <Link
          href={TOGETHER_WAY.href}
          className={ROW}
          onClick={() => trackGuessStartDoorTap({ door: TOGETHER_WAY.door, played_today: playedToday })}
          data-testid={TOGETHER_WAY.testId}
        >
          <span className="block text-lg font-black text-text-primary">{TOGETHER_WAY.title}</span>
          <span className="mt-1 block text-base text-text-secondary">{TOGETHER_WAY.line}</span>
        </Link>
      ) : null}

      <YourCallsRecapStrip playedToday={playedToday} />

      {/* Last, because it comes up after the page does: nothing already on the screen may move. */}
      {!auth?.isLoading && <SinceYouPlayed callOnly={Boolean(auth?.isAuthenticated)} />}
    </div>
  );

  return knownForAvailable ? (
    <KnownForRodeoEntrance>{content}</KnownForRodeoEntrance>
  ) : (
    <div className="px-1 pb-8">{content}</div>
  );
}
