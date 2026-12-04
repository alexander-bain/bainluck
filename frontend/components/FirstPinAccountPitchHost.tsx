"use client";

import { useEffect, useState } from "react";
import AccountPitchCard from "@/components/AccountPitchCard";
import { useOptionalAuthContext } from "@/components/AuthProvider";
import {
  ACCOUNT_PITCH_FIRST_PIN_EVENT,
  dismissMoment,
  isMomentDismissed,
} from "@/lib/accountPitchMoments";

/**
 * #14536 Moment 1: non-blocking prompt after an anonymous reader pins an event
 * or market for the first time in this browser.
 */
export default function FirstPinAccountPitchHost() {
  const auth = useOptionalAuthContext();
  const [open, setOpen] = useState(false);

  const isAuthenticated = auth?.isAuthenticated ?? false;
  const authLoading = auth?.isLoading ?? false;

  useEffect(() => {
    if (isAuthenticated) {
      setOpen(false);
    }
  }, [isAuthenticated]);

  useEffect(() => {
    const onFirstPin = () => {
      if (isAuthenticated || authLoading) return;
      if (isMomentDismissed("first_pin")) return;
      setOpen(true);
    };
    window.addEventListener(ACCOUNT_PITCH_FIRST_PIN_EVENT, onFirstPin);
    return () => {
      window.removeEventListener(ACCOUNT_PITCH_FIRST_PIN_EVENT, onFirstPin);
    };
  }, [isAuthenticated, authLoading]);

  if (!open || isAuthenticated || authLoading || !auth) {
    return null;
  }

  return (
    <div
      data-testid="first-pin-account-pitch"
      className="fixed bottom-20 md:bottom-4 inset-x-4 md:inset-x-auto md:right-4 z-[95] flex justify-center pointer-events-none"
    >
      <div className="w-full max-w-sm pointer-events-auto shadow-2xl rounded-2xl">
        <AccountPitchCard
          moment="first_pin"
          confirmationText="Saved in this browser."
          onSignInGoogle={auth.signInWithGoogle}
          onSignInApple={auth.signInWithApple}
          onDismiss={() => {
            dismissMoment("first_pin");
            setOpen(false);
          }}
        />
      </div>
    </div>
  );
}
