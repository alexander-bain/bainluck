"use client";

// The card tomorrow's game opens on, under an ad visitor's five-card score (#15273): a reason to
// come back, right above the way to be reminded. Half of them see it (`tomorrow_1` in
// `lib/guess/versions.ts`), and nobody does unless the server says that it is settled.

import { useEffect, useState } from "react";

import { nextGameWhen, remindDay } from "@/lib/guess/remindDay";
import { pacificTodayPackId } from "@/lib/guess/storage";
import { askTomorrowFirst, tomorrowFirst } from "@/lib/guess/tomorrowFirst";
import { TOMORROW_TEST, TOMORROW_VERSIONS, versionOf } from "@/lib/guess/versions";

export function FiveCardTomorrow({ roundKey, isToday }: { roundKey: string; isToday: boolean }) {
  const on = isToday && versionOf(TOMORROW_TEST, TOMORROW_VERSIONS, roundKey) === "b";
  const [short, setShort] = useState(() => tomorrowFirst(roundKey));

  // It is here already on the way from card 5. A reload has to ask again.
  useEffect(() => {
    if (!on || short) return;
    let left = false;
    void askTomorrowFirst(roundKey).then((line) => {
      if (!left) setShort(line);
    });
    return () => {
      left = true;
    };
  }, [on, short, roundKey]);

  const day = remindDay(roundKey);
  // A page left open past midnight Pacific: that game is out.
  if (!on || !short || day === null || pacificTodayPackId() !== roundKey) return null;
  return (
    <p className="text-center text-sm leading-snug text-text-primary" data-testid="five-card-tomorrow">
      <span className="font-semibold">First up {nextGameWhen(day)}:</span> {short}
    </p>
  );
}
