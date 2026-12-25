"use client";

import { useEffect, useSyncExternalStore, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { useOptionalAuthContext } from "@/components/AuthProvider";
import { resolvePrincipal } from "@/lib/clientPrincipal";
import {
  forgetUnsavedChoices,
  readUnsavedChoices,
  retryAccountSaves,
  setAccountSaveOwner,
  subscribeUnsavedChoices,
} from "@/lib/accountSaveNotice";
import { cn } from "@/lib/utils";

function useUnsavedChoices() {
  return useSyncExternalStore(subscribeUnsavedChoices, readUnsavedChoices, readUnsavedChoices);
}

function NotSavedLine({
  sending,
  className,
  children,
}: {
  sending: boolean;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <div role="status" className={cn("flex items-center text-text-primary", className)}>
      Not saved to your account.
      <button
        type="button"
        onClick={() => void retryAccountSaves()}
        disabled={sending}
        className="min-h-[44px] px-2 font-semibold text-accent-danger underline underline-offset-2 disabled:text-text-secondary disabled:no-underline"
      >
        {sending ? "Trying…" : "Try again"}
      </button>
      {children}
    </div>
  );
}

/** The line beside a page's own Interests heading (#15268, child E3). */
export function InterestSaveNotice() {
  const { interest, sending } = useUnsavedChoices();
  return interest ? <NotSavedLine sending={sending} className="-my-3 text-xs" /> : null;
}

/**
 * The line for a page that has no place of its own for it. A pin can be tapped on
 * any card, far down a feed, so this one stays in view above the tab bar.
 * Preferences draws its own line for interests.
 */
export default function AccountSaveNotice() {
  const auth = useOptionalAuthContext();
  const pathname = usePathname();
  const { pin, interest, sending } = useUnsavedChoices();
  const principal = resolvePrincipal({
    isLoading: auth?.isLoading ?? true,
    isAuthenticated: auth?.isAuthenticated ?? false,
    uid: auth?.user?.uid ?? null,
  });

  useEffect(() => setAccountSaveOwner(principal), [principal]);

  if (!pin && (!interest || pathname === "/preferences")) return null;
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-20 z-[60] flex justify-center px-4 md:bottom-4">
      <NotSavedLine
        sending={sending}
        className="pointer-events-auto rounded-card border border-surface-border bg-surface-card pl-4 text-sm shadow-lg"
      >
        <button
          type="button"
          aria-label="Close"
          onClick={forgetUnsavedChoices}
          className="min-h-[44px] min-w-[44px] text-lg text-text-secondary hover:text-text-primary"
        >
          ×
        </button>
      </NotSavedLine>
    </div>
  );
}
