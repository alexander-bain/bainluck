"use client";

import { useEffect, type RefObject } from "react";

import {
  dailyFunnelStepCounted,
  recordDailyFunnelStep,
  type DailyFunnelStep,
} from "@/lib/guess/dailyFunnelAttribution";
import { isInClearView } from "@/lib/guess/keepInView";

/**
 * Counts `step` the first time `target` shows clear of the bars at the bottom of the five-card score.
 *
 * On a short phone a line down there starts under the privacy banner or the tab bar. So look now,
 * and again whenever the page or the banner moves, until it shows.
 */
export function useSeenClear(
  target: RefObject<HTMLElement>,
  step: DailyFunnelStep,
  { on, roundKey }: { on: boolean; roundKey: string },
): void {
  useEffect(() => {
    const el = target.current;
    if (!on || !el) return;
    // A reload brings the score back without counting it again, so the line is not counted again either.
    if (!dailyFunnelStepCounted("five_card_result", roundKey)) return;
    let banner: MutationObserver | null = null;
    const stop = () => {
      window.removeEventListener("scroll", look);
      window.removeEventListener("resize", look);
      banner?.disconnect();
    };
    function look() {
      if (!el || !isInClearView(el, window.innerHeight)) return;
      stop();
      recordDailyFunnelStep(step, { roundKey });
    }
    window.addEventListener("scroll", look, { passive: true });
    window.addEventListener("resize", look);
    // The banner writes its height on the root element, and 0 when it goes.
    if (typeof MutationObserver !== "undefined") {
      banner = new MutationObserver(look);
      banner.observe(document.documentElement, { attributes: true, attributeFilter: ["style"] });
    }
    look();
    return stop;
  }, [target, step, on, roundKey]);
}
