"use client";

import { useEffect } from "react";
import { Button } from "@/components/ui/button";
import { preloadFirebaseAuth } from "@/lib/firebase";
import { signInFromMoment } from "@/lib/accountAnswer";
import type { AccountPitchMoment } from "@/lib/accountPitchMoments";
import { recordAccountAnswer } from "@/lib/funnelCount";

export interface AccountPitchCardProps {
  moment: AccountPitchMoment;
  onSignInGoogle: () => Promise<void> | void;
  onSignInApple: () => Promise<void> | void;
  onDismiss: () => void;
  confirmationText?: string;
  headingId?: string;
  testId?: string;
  className?: string;
}

const STANDARD_BULLETS = [
  "Your teams and markets, one tap away on every device.",
  "A Discover feed that learns from every swipe.",
] as const;

const DISCOVER_FIRST_BULLETS = [
  "A Discover feed that learns from every swipe.",
  "Your teams and markets, one tap away on every device.",
] as const;

export const ACCOUNT_PITCH_COMING_LINE =
  "Coming: how you do by category, and against friends.";

export const ACCOUNT_PITCH_BROWSER_NOTICE =
  "What you set up is saved in this browser only until you sign in.";

export const ACCOUNT_PITCH_NOT_NOW_LABEL = "Not now · keep in this browser";

export default function AccountPitchCard({
  moment,
  onSignInGoogle,
  onSignInApple,
  onDismiss,
  confirmationText,
  headingId,
  testId = "account-pitch-card",
  className = "",
}: AccountPitchCardProps) {
  useEffect(() => {
    preloadFirebaseAuth();
  }, []);

  const leadBullets =
    moment === "discover_like" ? DISCOVER_FIRST_BULLETS : STANDARD_BULLETS;

  return (
    <section
      data-testid={testId}
      data-moment={moment}
      className={`rounded-2xl bg-surface-card border border-surface-border p-5 text-left ${className}`.trim()}
    >
      {confirmationText && (
        <p className="text-xs font-semibold text-accent-brand mb-2">
          {confirmationText}
        </p>
      )}
      <h2
        id={headingId}
        className="text-base font-semibold text-text-primary"
      >
        Make Bain Luck yours
      </h2>
      <ul className="mt-2.5 space-y-1.5 text-sm text-text-primary list-disc pl-4">
        {leadBullets.map((line) => (
          <li key={line}>{line}</li>
        ))}
        <li className="text-text-secondary">{ACCOUNT_PITCH_COMING_LINE}</li>
      </ul>
      <p className="mt-3 text-sm text-text-primary">
        {ACCOUNT_PITCH_BROWSER_NOTICE}
      </p>
      <div className="mt-4 flex flex-col gap-2.5">
        <Button onClick={() => void signInFromMoment(moment, onSignInGoogle)} className="w-full">
          Continue with Google
        </Button>
        <Button onClick={() => void signInFromMoment(moment, onSignInApple)} className="w-full">
          Continue with Apple
        </Button>
        <button
          type="button"
          onClick={() => {
            recordAccountAnswer(moment, "no");
            onDismiss();
          }}
          data-testid="account-pitch-not-now"
          className="min-h-[44px] w-full rounded-lg px-3 py-2 text-sm font-semibold text-accent-brand hover:bg-surface-elevated transition-colors"
        >
          {ACCOUNT_PITCH_NOT_NOW_LABEL}
        </button>
      </div>
    </section>
  );
}
