"use client";

import { useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { preloadFirebaseAuth } from "@/lib/firebase";
import {
  trackGuessSignInGateShown,
  trackGuessSignInGateTap,
  trackGuessStartDoorTap,
} from "@/lib/guess/analytics";

import { RODEO_WAY, SHOWDOWN_WAY } from "./waysCopy";

const PRIMARY =
  "min-h-[48px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white transition-transform active:scale-95";
const QUIET =
  "min-h-[48px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-5 text-base font-black text-text-primary transition-transform active:scale-95";
const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";
const WAY_CARD = "block rounded-2xl border border-surface-border bg-surface-elevated p-3";
const WAY_LINK = `${WAY_CARD} transition-transform active:scale-95`;

const TWO_WAYS = [
  {
    ...RODEO_WAY,
    line: "Sliders, one after another. Stay within 20 points and the run goes on.",
  },
  SHOWDOWN_WAY,
] as const;

export default function ResultsMoreWaysPanel({
  onBeforeSignIn,
}: {
  onBeforeSignIn?: () => void;
}) {
  const auth = useOptionalAuthContext();
  const [choicesOpen, setChoicesOpen] = useState(false);

  const authAvailable = Boolean(auth && auth.isAuthAvailable);
  const signedIn = Boolean(auth && auth.isAuthenticated);
  const showAsk = Boolean(auth && auth.isAuthAvailable && !auth.isLoading && !auth.isAuthenticated);
  const rowsOpenGames = signedIn || !authAvailable;

  return (
    <section className={`${PANEL} space-y-3`} data-testid="results-more-ways">
      <h2 className="text-base font-black text-text-primary">Two more ways to play</h2>
      <div className="space-y-2">
        {TWO_WAYS.map((way) =>
          rowsOpenGames ? (
            <a
              key={way.door}
              href={way.href}
              className={WAY_LINK}
              data-testid={`results-way-${way.door}`}
              onClick={() => trackGuessStartDoorTap({ door: way.door, played_today: true })}
            >
              <span className="block text-sm font-black text-text-primary">{way.title}</span>
              <span className="mt-0.5 block text-sm text-text-primary">{way.line}</span>
            </a>
          ) : (
            <div key={way.door} className={WAY_CARD} data-testid={`results-way-${way.door}`}>
              <span className="block text-sm font-black text-text-primary">{way.title}</span>
              <span className="mt-0.5 block text-sm text-text-primary">{way.line}</span>
            </div>
          ),
        )}
      </div>

      {showAsk && auth && (
        <div className="space-y-2 border-t border-surface-border pt-3" data-testid="results-sign-in-ask">
          <p className="text-sm font-bold text-text-primary">Add today&apos;s answers to your profile.</p>
          {!choicesOpen ? (
            <button
              type="button"
              className={PRIMARY}
              data-testid="results-sign-in-button"
              onClick={() => {
                void preloadFirebaseAuth().catch(() => {});
                setChoicesOpen(true);
                trackGuessSignInGateShown({ game: "rodeo" });
              }}
            >
              Sign in
            </button>
          ) : (
            <div className="space-y-2" data-testid="results-sign-in-choices">
              <button
                type="button"
                className={PRIMARY}
                data-testid="results-sign-in-apple"
                onClick={() => {
                  onBeforeSignIn?.();
                  trackGuessSignInGateTap({ game: "rodeo", action: "apple" });
                  void auth.signInWithApple();
                }}
              >
                Continue with Apple
              </button>
              <button
                type="button"
                className={QUIET}
                data-testid="results-sign-in-google"
                onClick={() => {
                  onBeforeSignIn?.();
                  trackGuessSignInGateTap({ game: "rodeo", action: "google" });
                  void auth.signInWithGoogle();
                }}
              >
                Continue with Google
              </button>
              {auth.authError ? (
                <p className="text-sm font-bold text-accent-danger" data-testid="results-sign-in-error" role="alert">
                  That did not work. Try again.
                </p>
              ) : null}
            </div>
          )}
          <p className="text-center text-sm text-text-secondary">Free.</p>
        </div>
      )}
    </section>
  );
}
