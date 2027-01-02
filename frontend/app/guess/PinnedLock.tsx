"use client";

// The button that locks an answer in, pinned above the tab bar and the privacy notice. A slider answers
// only through it, so on a short phone it has to be on screen together with the slider.

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { pinnedButtonIsAheadOfSlider } from "@/lib/guess/keepInView";

import { GAME_STICKY_CTA_CLASS } from "./playStyles";

const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

/** `waits`: it stays in its own place under the answers, for now. */
export function PinnedLock({ children, waits = false }: { children: ReactNode; waits?: boolean }) {
  return (
    <div className={waits ? "mt-3" : GAME_STICKY_CTA_CLASS} data-testid="lock-button-sticky">
      {children}
    </div>
  );
}

/** Pinned only once the slider beside it is on screen, and under the card until then. */
export function PinnedLockWithSlider({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [ahead, setAhead] = useState(false);

  useBeforePaint(() => {
    const measure = () => setAhead(pinnedButtonIsAheadOfSlider(ref.current));
    measure();
    window.addEventListener("scroll", measure, { passive: true });
    window.addEventListener("resize", measure);
    // The notice comes and goes, and opens its details.
    const notice = typeof MutationObserver === "function" ? new MutationObserver(measure) : null;
    notice?.observe(document.documentElement, { attributes: true, attributeFilter: ["style"] });
    // Late fonts change how many lines the words over the slider take.
    const words = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    if (ref.current?.parentElement) words?.observe(ref.current.parentElement);
    return () => {
      window.removeEventListener("scroll", measure);
      window.removeEventListener("resize", measure);
      notice?.disconnect();
      words?.disconnect();
    };
  }, []);

  return (
    <div ref={ref} className={`${GAME_STICKY_CTA_CLASS}${ahead ? " !static" : ""}`} data-testid="lock-button-sticky">
      {children}
    </div>
  );
}
