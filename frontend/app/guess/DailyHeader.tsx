"use client";

// The line at the top of the Daily, and what it says about an earlier day's cards.

import BainLuckMark from "@/components/BainLuckMark";
import type { GamePack } from "@/lib/guess/types";

import { PANEL } from "./playStyles";

export function Header({ pack, right }: { pack: GamePack; right: string }) {
  return (
    <header className="mb-1 flex items-center justify-between">
      <div className="flex items-center gap-2">
        <BainLuckMark size={26} />
        <span className="whitespace-nowrap text-sm font-black text-text-primary">Oddly Fun</span>
      </div>
      <span className="min-w-0 text-right text-xs font-bold text-text-secondary" data-testid="progress">
        {right || `as of ${pack.asOf}`}
      </span>
    </header>
  );
}

export function EditionNotices({
  earlierDayNotice,
  expiredDayNotice,
}: {
  earlierDayNotice: string | null;
  expiredDayNotice: string | null;
}) {
  if (!earlierDayNotice && !expiredDayNotice) return null;
  return (
    <>
      {earlierDayNotice && (
        <div className={PANEL} data-testid="earlier-day-banner">
          <p className="text-sm font-semibold text-text-primary">{earlierDayNotice}</p>
          <a href="/guess?from=start" className="mt-1 inline-block text-sm font-black text-text-primary underline" data-testid="today-link">
            Play today&apos;s cards
          </a>
        </div>
      )}
      {expiredDayNotice && (
        <div className={PANEL} data-testid="expired-day-banner">
          <p className="text-sm font-semibold text-text-primary">{expiredDayNotice}</p>
        </div>
      )}
    </>
  );
}
