"use client";

// /guess/rodeo. The game itself is `RodeoGame.tsx`, one folder up.

import Link from "next/link";

import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { RODEO_WINDOW } from "@/lib/guess/rodeo";

import { RodeoTable } from "../RodeoGame";
import SignInGate from "../SignInGate";

export default function RodeoPage() {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun Rodeo" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  return (
    <div className="px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-8">
      <div className="mx-auto max-w-md space-y-1.5 sm:space-y-4">
        <div className="pt-0.5 sm:pt-3 text-center" data-testid="rodeo-header">
          <h1 className="text-xl sm:text-3xl font-black leading-tight text-text-primary">Oddly Fun Rodeo</h1>
          <p className="mt-0.5 text-xs sm:text-base leading-tight text-text-secondary">
            One slider after another. Stay within {RODEO_WINDOW} points of what the world thinks and the run goes on.
          </p>
          <p className="mt-0.5 text-xs sm:text-base font-medium leading-tight text-text-primary">
            Nothing to bet, nothing to buy. Just a fun quiz.
          </p>
        </div>

        <SignInGate game="rodeo">
          <RodeoTable />
        </SignInGate>
        <p className="text-center">
          <Link href="/guess/start" className="text-base font-bold text-text-primary underline">
            Back to Oddly Fun
          </Link>
        </p>
      </div>
    </div>
  );
}
