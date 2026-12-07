"use client";

// THE SIGN-IN ASK FOR THE RODEO AND SHOWDOWN (Decision 674: A, ruled Sun Dec 6).
//
// A new visitor is offered the Daily and nothing else. The Rodeo and Showdown
// appear after a finished Daily and ask for sign-in: one door at first, and a
// reason to sign in that a person can say back.
//
// WHAT THE ASK MAY SAY. Only what is true today: it is free, and it opens two
// more ways to play. The runs and the handicap are kept on the device, so the
// ask does not promise that they follow a person anywhere.
//
// WHEN THE GATE STANDS OPEN. Where sign-in cannot be offered at all (no
// provider on the page, or sign-in not set up for this build) the game is
// shown: a gate nobody can pass would be a dead end, and errors must not look
// like an empty page.

import Link from "next/link";
import { useEffect, useRef, type ReactNode } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { trackGuessSignInGateShown, trackGuessSignInGateTap } from "@/lib/guess/analytics";

const PRIMARY =
  "min-h-[52px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white transition-transform active:scale-95";
const QUIET =
  "min-h-[52px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-5 text-base font-black text-text-primary transition-transform active:scale-95";
const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";

export type SignInGateState = "open" | "checking" | "ask";
export type SignInGateGame = "rodeo" | "showdown";

/** One reading of the visitor's sign-in state, shared by the gate and the start page's rows. */
export function useSignInGateState(): SignInGateState {
  const auth = useOptionalAuthContext();
  if (auth === null || !auth.isAuthAvailable) return "open";
  if (auth.isLoading) return "checking";
  return auth.isAuthenticated ? "open" : "ask";
}

export default function SignInGate({ game, children }: { game: SignInGateGame; children: ReactNode }) {
  const auth = useOptionalAuthContext();
  const state = useSignInGateState();
  const shownTrackedRef = useRef(false);

  useEffect(() => {
    if (state === "ask") {
      if (!shownTrackedRef.current) {
        shownTrackedRef.current = true;
        trackGuessSignInGateShown({ game });
      }
    } else {
      shownTrackedRef.current = false;
    }
  }, [game, state]);

  if (state === "open") return <>{children}</>;

  if (state === "checking" || auth === null) {
    return (
      <p className="text-center text-base text-text-primary" data-testid="guess-gate-checking" role="status">
        Opening.
      </p>
    );
  }

  return (
    <div className={`${PANEL} space-y-3`} data-testid="guess-gate-ask">
      <h2 className="text-xl font-black text-text-primary">Sign in to play the Rodeo and Showdown</h2>
      <p className="text-base text-text-primary">Free. Two more ways to play.</p>
      <button
        type="button"
        className={PRIMARY}
        onClick={() => {
          trackGuessSignInGateTap({ game, action: "apple" });
          void auth.signInWithApple();
        }}
        data-testid="guess-gate-apple"
      >
        Continue with Apple
      </button>
      <button
        type="button"
        className={QUIET}
        onClick={() => {
          trackGuessSignInGateTap({ game, action: "google" });
          void auth.signInWithGoogle();
        }}
        data-testid="guess-gate-google"
      >
        Continue with Google
      </button>
      {auth.authError ? (
        <p className="text-base font-bold text-accent-danger" data-testid="guess-gate-error" role="alert">
          That did not work. Try again.
        </p>
      ) : null}
      <p className="text-center">
        <Link
          href="/guess"
          className="text-base font-bold text-text-primary underline"
          onClick={() => trackGuessSignInGateTap({ game, action: "daily" })}
          data-testid="guess-gate-daily"
        >
          Play today&apos;s Daily game, no account needed
        </Link>
      </p>
    </div>
  );
}
