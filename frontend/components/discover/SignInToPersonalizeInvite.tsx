"use client";

import { useCallback, useEffect } from "react";
import AccountPitchCard from "@/components/AccountPitchCard";
import { dismissMoment } from "@/lib/accountPitchMoments";
import { runDiscoverInviteSignIn } from "@/lib/discoverFeedbackGate";

/**
 * #9643 / #14536 Moment 3 — what a signed-out reader sees on Discover when
 * they tap Like (Call 133). Renders the unified `Make Bain Luck yours` card
 * with the Discover bullet leading.
 */
export interface SignInToPersonalizeInviteProps {
  open: boolean;
  onClose: () => void;
  onSignInGoogle: () => Promise<void>;
  onSignInApple: () => Promise<void>;
}

export default function SignInToPersonalizeInvite({
  open,
  onClose,
  onSignInGoogle,
  onSignInApple,
}: SignInToPersonalizeInviteProps) {
  const handleDismiss = useCallback(() => {
    dismissMoment("discover_like");
    onClose();
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") handleDismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, handleDismiss]);

  if (!open) return null;

  return (
    // z-[110]: above BottomNav (`z-50`, which swallowed "Not now" at 390px) AND
    // above the first-visit ConsentBanner (`z-[100]`, mounted later in the layout,
    // which won the tie and covered Google/Apple — #9767).
    <div
      className="fixed inset-0 z-[110] bg-black/55 backdrop-blur-sm flex items-end sm:items-center justify-center p-4"
      onClick={handleDismiss}
      data-testid="discover-sign-in-invite"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="discover-sign-in-invite-title"
        className="w-full max-w-sm shadow-2xl rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <AccountPitchCard
          moment="discover_like"
          headingId="discover-sign-in-invite-title"
          onSignInGoogle={() => runDiscoverInviteSignIn(onSignInGoogle, onClose)}
          onSignInApple={() => runDiscoverInviteSignIn(onSignInApple, onClose)}
          onDismiss={handleDismiss}
        />
      </div>
    </div>
  );
}
