"use client";

// The way back tomorrow for an ad visitor who is not offered the app (#15273): Android, which has
// none, and Instagram's browser on an iPhone, where App Store links are reported dead. It takes the
// place of `FiveCardAppLink` there, so nobody sees both. No sign-up, and nothing is kept about them.
//
// A tap opens a calendar with the note filled in. Saving it is up to them, and we are not told: a
// visit from the note itself is what shows that it was (`remindedGameUrl`).

import { useRef } from "react";

import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { remindDay, remindLabel } from "@/lib/guess/remindDay";
import { remindHref, remindWay } from "@/lib/guess/remindTomorrow";

import { useSeenClear } from "./useSeenClear";

export function FiveCardRemindMe({ roundKey, isToday }: { roundKey: string; isToday: boolean }) {
  const link = useRef<HTMLAnchorElement>(null);
  const way = remindWay();
  const day = remindDay(roundKey);
  useSeenClear(link, "five_card_remind_seen", { on: way !== null && day !== null && isToday, roundKey });

  // No day: at 9 AM tomorrow, on this phone's clock, the game they just played would still be the one out.
  if (way === null || day === null) return null;
  return (
    <p className="text-center text-sm text-text-secondary" data-testid="five-card-remind">
      <a
        ref={link}
        href={remindHref(way, day)}
        onClick={() => {
          if (!isToday) return;
          // The words can be read and tapped before all of the link is clear, so a tap is a sighting too.
          recordDailyFunnelStep("five_card_remind_seen", { roundKey });
          recordDailyFunnelStep("five_card_remind_tap", { roundKey });
        }}
        className="inline-flex min-h-[44px] items-center px-1 font-semibold underline underline-offset-2"
        data-testid="five-card-remind-link"
      >
        {remindLabel(day)}
      </a>
      . Puts a 9 AM note in your calendar.
    </p>
  );
}
