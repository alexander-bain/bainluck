"use client";

import { useState } from "react";
import { useOptionalAuthContext } from "@/components/AuthProvider";

/**
 * Issue 14552 — Onboarding and access gate for `/grade/label`.
 *
 * Replaces the admin-secret password box on helper labeling routes with two
 * calm newcomer states:
 *   1. Signed out -> one plain sentence + website Google / Apple sign-in.
 *   2. Signed in as `reader` (waiting for owner invite) -> one plain sentence
 *      that the owner needs to add this account, with nothing to type.
 */
export default function LabelAccessGate({
  signedIn,
  email = null,
  authError = null,
  onSignInGoogle,
  onSignInApple,
  onRecheck,
  onSignOut,
}: {
  signedIn: boolean;
  email?: string | null;
  authError?: string | null;
  onSignInGoogle?: () => Promise<void> | void;
  onSignInApple?: () => Promise<void> | void;
  onRecheck?: () => void;
  onSignOut?: () => Promise<void> | void;
}) {
  const authCtx = useOptionalAuthContext();
  const [busyProvider, setBusyProvider] = useState<"google" | "apple" | "signout" | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  const effectiveError = authError ?? authCtx?.authError ?? localError;
  const effectiveEmail = email ?? authCtx?.user?.email ?? null;

  const handleGoogle = async () => {
    setLocalError(null);
    setBusyProvider("google");
    try {
      const fn = onSignInGoogle ?? authCtx?.signInWithGoogle;
      if (fn) await fn();
    } catch (e) {
      setLocalError(e instanceof Error ? e.message : "Could not start Google sign-in.");
    } finally {
      setBusyProvider(null);
    }
  };

  const handleApple = async () => {
    setLocalError(null);
    setBusyProvider("apple");
    try {
      const fn = onSignInApple ?? authCtx?.signInWithApple;
      if (fn) await fn();
    } catch (e) {
      setLocalError(e instanceof Error ? e.message : "Could not start Apple sign-in.");
    } finally {
      setBusyProvider(null);
    }
  };

  const handleSignOut = async () => {
    setLocalError(null);
    setBusyProvider("signout");
    try {
      const fn = onSignOut ?? authCtx?.signOut;
      if (fn) await fn();
    } finally {
      setBusyProvider(null);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-surface-deep px-4 py-8">
      <div className="bg-surface-card border border-surface-border rounded-xl p-6 w-full max-w-sm shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong mb-1">
          Card Labeling
        </p>
        {signedIn ? (
          <>
            <h1 className="text-lg font-semibold text-text-primary">
              Waiting for account access
            </h1>
            <p className="mt-2 text-sm leading-relaxed text-text-secondary-strong">
              You are signed in
              {effectiveEmail ? (
                <>
                  {" as "}
                  <strong className="font-semibold text-text-primary">{effectiveEmail}</strong>
                </>
              ) : null}
              , and the owner needs to add this account before labeling opens.
            </p>
            <div className="mt-5 space-y-2.5">
              {onRecheck && (
                <button
                  type="button"
                  onClick={onRecheck}
                  className="w-full min-h-[46px] rounded-xl bg-accent-brand px-4 py-2.5 text-sm font-semibold text-text-inverse"
                >
                  Check access again
                </button>
              )}
              {(onSignOut || authCtx?.signOut) && (
                <button
                  type="button"
                  disabled={busyProvider !== null}
                  onClick={() => void handleSignOut()}
                  className="w-full min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-medium text-text-secondary-strong disabled:opacity-50"
                >
                  Sign out
                </button>
              )}
            </div>
          </>
        ) : (
          <>
            <h1 className="text-lg font-semibold text-text-primary">
              Help check how cards read
            </h1>
            <p className="mt-2 text-sm leading-relaxed text-text-secondary-strong">
              Sign in with Google or Apple to review how prediction-market cards look on your phone.
            </p>
            <div className="mt-5 space-y-2.5">
              <button
                type="button"
                disabled={busyProvider !== null}
                onClick={() => void handleGoogle()}
                className="w-full min-h-[48px] rounded-xl bg-accent-brand px-4 py-2.5 text-sm font-semibold text-text-inverse disabled:opacity-50"
              >
                {busyProvider === "google" ? "Signing in with Google…" : "Continue with Google"}
              </button>
              <button
                type="button"
                disabled={busyProvider !== null}
                onClick={() => void handleApple()}
                className="w-full min-h-[48px] rounded-xl border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-primary disabled:opacity-50"
              >
                {busyProvider === "apple" ? "Signing in with Apple…" : "Continue with Apple"}
              </button>
            </div>
          </>
        )}
        {effectiveError && (
          <p className="mt-3 text-xs text-accent-danger">{effectiveError}</p>
        )}
      </div>
    </div>
  );
}
