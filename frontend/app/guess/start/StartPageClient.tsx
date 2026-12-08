"use client";

// /guess/start — THE FRONT DOOR (#14919). An unlisted prototype.
//
// ONE DOOR (Decision 674: A, ruled Sun Dec 6). A person who has not finished
// today's game sees one thing to do: play it. Nothing else is offered and
// nothing is tucked behind a control. Once this device has finished today's
// game the other two appear, and they ask for sign-in: less to take in at
// first, and a reason to sign in that a person can say back.
//
// NOT A BETTING SITE. The ruled sentence (646) stands directly under the name,
// above the button, where it is read before anything is tapped.

import Link from "next/link";
import { useEffect, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { preloadFirebaseAuth } from "@/lib/firebase";
import { trackGuessStartDoorTap } from "@/lib/guess/analytics";
import {
  formatFirstScreenExamplesSentence,
  type GuessFirstScreenExample,
} from "@/lib/guess/examples";
import { hasPlayedTodayGame, pacificTodayPackId } from "@/lib/guess/storage";
import { fetchMyGuessGames } from "@/lib/guess/sync";

import { useSignInGateState } from "../SignInGate";
import { RODEO_WAY, SHOWDOWN_WAY } from "../waysCopy";

const PRIMARY =
  "flex min-h-[56px] w-full items-center justify-center rounded-2xl bg-text-primary px-5 text-lg font-black text-white transition-transform active:scale-95";
const SIGN_IN_PRIMARY =
  "min-h-[48px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white transition-transform active:scale-95 disabled:opacity-60";
const SIGN_IN_QUIET =
  "min-h-[48px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-5 text-base font-black text-text-primary transition-transform active:scale-95 disabled:opacity-60";
const CHIP =
  "shrink-0 rounded-full border-2 border-surface-border bg-surface-elevated px-3 py-0.5 text-sm font-bold text-text-primary";
const ROW =
  "block rounded-3xl border-2 border-surface-border bg-surface-card p-4 transition-transform active:scale-95";

interface Way {
  door: "rodeo" | "showdown" | "together";
  href: string;
  title: string;
  line: string;
  testId: string;
  /** The Rodeo and Showdown ask for sign-in (674: A). Today's game never does. */
  asksSignIn: boolean;
}

const MORE_WAYS: Way[] = [
  {
    ...RODEO_WAY,
    testId: "start-way-rodeo",
    asksSignIn: true,
  },
  {
    ...SHOWDOWN_WAY,
    testId: "start-way-showdown",
    asksSignIn: true,
  },
  {
    door: "together",
    href: "/guess",
    title: "Today's game, together",
    line: "The same cards as everyone else today. Add each name when the game asks who is playing.",
    testId: "start-way-together",
    asksSignIn: false,
  },
];

export default function StartPageClient({
  examples = [],
}: {
  examples?: GuessFirstScreenExample[];
}) {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  const [playedToday, setPlayedToday] = useState(false);
  const [showSignInOptions, setShowSignInOptions] = useState(false);
  const [signingIn, setSigningIn] = useState(false);
  const auth = useOptionalAuthContext();
  const gate = useSignInGateState();

  // Read after the first paint, so the server's page and the browser's first
  // page are the same page.
  useEffect(() => {
    const localPlayed = hasPlayedTodayGame();
    setPlayedToday(localPlayed);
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
  }, [auth]);

  const showMore = playedToday || Boolean(!auth?.isLoading && auth?.isAuthenticated);
  const examplesSentence = formatFirstScreenExamplesSentence(examples);

  return (
    <div className="px-1 pb-8">
      <div className="mx-auto max-w-md space-y-5">
        <div className="pt-6 text-center">
          <h1 className="text-4xl font-black text-text-primary">Oddly Fun</h1>
          <p className="mt-2 text-lg text-text-primary" data-testid="start-tagline">
            <strong className="font-black">Just for fun</strong>: guess what the world thinks will happen. Beat Pure Luck, then beat the people you know.
          </p>
          {examplesSentence ? (
            <p className="mt-2 text-base font-normal text-text-primary" data-testid="start-examples">
              {examplesSentence}
            </p>
          ) : null}
          <p className="mt-1 text-base font-bold text-text-primary" data-testid="start-not-betting">
            Nothing to bet, nothing to buy.
          </p>
        </div>

        <Link
          href={playedToday ? "/guess" : "/guess?from=start"}
          className={PRIMARY}
          onClick={() => trackGuessStartDoorTap({ door: "today", played_today: playedToday })}
          data-testid="start-today"
        >
          {playedToday ? "See today's game" : "Play today's game"}
        </Link>
        <p className="text-center text-base text-text-secondary">Free. No account. A new set every day.</p>

        {gate === "ask" && auth !== null ? (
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
                <span className="flex items-start justify-between gap-3">
                  <span className="block text-lg font-black text-text-primary">{way.title}</span>
                  {way.asksSignIn && gate === "ask" ? (
                    <span className={CHIP} data-testid={`${way.testId}-sign-in`}>
                      Sign in
                    </span>
                  ) : null}
                </span>
                <span className="mt-1 block text-base text-text-secondary">{way.line}</span>
              </Link>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}
