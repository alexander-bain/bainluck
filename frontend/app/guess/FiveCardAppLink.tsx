"use client";

// The way back tomorrow for someone who came from a paid ad and played five cards (#15273).
//
// Most of them are inside Facebook's or Instagram's own browser, which has no Home Screen and no
// reminder to offer. The iPhone app has the 9 AM reminder, so the app comes first (778: C). This is
// the third and smallest thing under the five-card score: a line of text, never a button.
//
// It is drawn only where the App Store link is reported to open (not tried on a phone by us). Not on Android, which has no app, and
// not inside Instagram's browser on an iPhone: since July 2026 people report that a tap on an App
// Store link does nothing there. Facebook's opens it. Which browser this is stays on the phone.

import { useEffect, useRef } from "react";

import { APP_STORE_CAMPAIGNS, appStoreCampaignUrl } from "@/lib/brandCopy";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";

import { BACK_TOMORROW_CHECKLIST_COPY, canInstallAppleApp } from "./BackTomorrowChecklist";

/** Whether a tap on an App Store link opens the App Store in this browser. */
export function appStoreLinkOpens(nav?: { userAgent?: string }): boolean {
  const src = nav ?? (typeof navigator !== "undefined" ? navigator : undefined);
  return canInstallAppleApp(src) && !/\binstagram\b/i.test(src?.userAgent ?? "");
}

export function FiveCardAppLink({ roundKey, isToday }: { roundKey: string; isToday: boolean }) {
  const line = useRef<HTMLParagraphElement>(null);
  const shown = appStoreLinkOpens();

  // Seen means on the screen: on a short phone this sits below the two buttons, off the bottom.
  useEffect(() => {
    const el = line.current;
    if (!shown || !isToday || !el) return;
    const seen = () => recordDailyFunnelStep("five_card_app_seen", { roundKey });
    if (typeof IntersectionObserver === "undefined") {
      seen();
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        observer.disconnect();
        seen();
      },
      { threshold: 0.5 },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [shown, isToday, roundKey]);

  if (!shown) return null;
  const { button, line: why } = BACK_TOMORROW_CHECKLIST_COPY.getApp;
  // No new tab: an app's own browser can drop one without a word. Where the App Store does not take
  // over, its page opens here, and Back brings the score back.
  return (
    <p ref={line} className="text-center text-sm text-text-secondary" data-testid="five-card-app">
      <a
        href={appStoreCampaignUrl(APP_STORE_CAMPAIGNS.fiveCardGetTheApp)}
        onClick={() => {
          if (isToday) recordDailyFunnelStep("five_card_app_tap", { roundKey });
        }}
        className="inline-flex min-h-[44px] items-center px-1 font-semibold underline underline-offset-2"
        data-testid="five-card-app-link"
      >
        {button}
      </a>
      . {why}
    </p>
  );
}
