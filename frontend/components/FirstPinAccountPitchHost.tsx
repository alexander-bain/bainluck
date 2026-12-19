"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import AccountPitchCard from "@/components/AccountPitchCard";
import { useOptionalAuthContext } from "@/components/AuthProvider";
import {
  ACCOUNT_PITCH_FIRST_PIN_EVENT,
  dismissMoment,
  isMomentDismissed,
} from "@/lib/accountPitchMoments";
import { FIRST_PIN_NOTE } from "@/lib/firstTapNote13774";

/**
 * #14536 Moment 1: non-blocking prompt after an anonymous reader's first pin in
 * this browser. Recorded as shown immediately on open so a tap outside,
 * navigation away, or "Not now" never re-opens it on later pins.
 */
export default function FirstPinAccountPitchHost() {
  const auth = useOptionalAuthContext();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const openedPathRef = useRef<string | null>(null);

  const isAuthenticated = auth?.isAuthenticated ?? false;
  const authLoading = auth?.isLoading ?? false;

  useEffect(() => {
    if (isAuthenticated) {
      setOpen(false);
    }
  }, [isAuthenticated]);

  useEffect(() => {
    if (open && pathname !== openedPathRef.current) {
      setOpen(false);
    }
  }, [open, pathname]);

  useEffect(() => {
    const onFirstPin = () => {
      if (isAuthenticated || authLoading) return;
      if (isMomentDismissed("first_pin")) return;
      dismissMoment("first_pin");
      openedPathRef.current = pathname;
      setOpen(true);
    };
    window.addEventListener(ACCOUNT_PITCH_FIRST_PIN_EVENT, onFirstPin);
    return () => {
      window.removeEventListener(ACCOUNT_PITCH_FIRST_PIN_EVENT, onFirstPin);
    };
  }, [isAuthenticated, authLoading, pathname]);

  if (!open || isAuthenticated || authLoading || !auth) {
    return null;
  }

  return (
    <div
      data-testid="first-pin-backdrop"
      onClick={() => setOpen(false)}
      className="fixed inset-0 z-[95] flex items-end justify-center px-4 pb-20 md:pb-4 md:justify-end"
    >
      <div
        data-testid="first-pin-account-pitch"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-sm shadow-2xl rounded-2xl"
      >
        <AccountPitchCard
          moment="first_pin"
          confirmationText={FIRST_PIN_NOTE}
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
