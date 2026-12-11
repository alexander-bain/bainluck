"use client";

import Link from "next/link";

import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";

import SignInGate from "../../../SignInGate";
import ShowdownLinkRound from "./ShowdownLinkRound";

export default function ShowdownRoundLinkPage({
  params,
}: {
  params: { roundCode: string };
}) {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun Showdown" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  return (
    <div className="px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-8">
      <div className="mx-auto max-w-md space-y-4">
        <div className="pt-4 text-center">
          <h1 className="text-3xl font-black text-text-primary">Oddly Fun Showdown</h1>
          <p className="mt-1 text-base text-text-secondary">Ten sliders. Same ten cards by link. No clock.</p>
          <p className="mt-1 text-base text-text-primary">Nothing to bet, nothing to buy. Just a fun quiz.</p>
        </div>

        <SignInGate game="showdown">
          <ShowdownLinkRound initialRoundCode={params.roundCode} />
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
