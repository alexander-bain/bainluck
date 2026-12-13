"use client";

import { useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { preloadFirebaseAuth } from "@/lib/firebase";
import {
  trackGuessSignInGateShown,
  trackGuessSignInGateTap,
  trackGuessStartDoorTap,
} from "@/lib/guess/analytics";

import SignInProviderButtons from "./SignInProviderButtons";
import { RODEO_WAY, SHOWDOWN_WAY } from "./waysCopy";

const PRIMARY =
  "min-h-[48px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white transition-transform active:scale-95";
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

export default function ResultsMoreWaysPanel({
  onBeforeSignIn,
  hideSignInAsk = false,
  dayPossessive = "today's",
}: {
  onBeforeSignIn?: () => void;
  hideSignInAsk?: boolean;
  dayPossessive?: string;
}) {
  const auth = useOptionalAuthContext();
  const [choicesOpen, setChoicesOpen] = useState(false);

  const showAsk = Boolean(!hideSignInAsk && auth && auth.isAuthAvailable && !auth.isLoading && !auth.isAuthenticated);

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
            onClick={() => trackGuessStartDoorTap({ door: way.door, played_today: true })}
          >
            <span className="block text-sm font-black text-text-primary">{way.title}</span>
            <span className="mt-1 block text-xs leading-snug text-text-primary">{way.line}</span>
          </a>
        ))}
      </div>

      {showAsk && auth && (
        <div className="space-y-2 border-t border-surface-border pt-3" data-testid="results-sign-in-ask">
          <p className="text-sm font-bold text-text-primary" data-testid="results-sign-in-profile-line">
            Add {dayPossessive} answers to your profile. Free.
          </p>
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
            <SignInProviderButtons
              testIdPrefix="results-sign-in"
              errorText={auth.authError}
              onApple={() => {
                onBeforeSignIn?.();
                trackGuessSignInGateTap({ game: "rodeo", action: "apple" });
                void auth.signInWithApple();
              }}
              onGoogle={() => {
                onBeforeSignIn?.();
                trackGuessSignInGateTap({ game: "rodeo", action: "google" });
                void auth.signInWithGoogle();
              }}
            />
          )}
        </div>
      )}
    </section>
  );
}
