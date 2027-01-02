"use client";

// The button under an answer is pinned above the tab bar and the privacy notice, so it can sit on
// top of whatever the page has there. On a short phone with the notice up that was the big
// percentage itself (#15273). Here it stays pinned only while the percentage and the words that
// explain it clear it at the top of the page. Scrolling only moves them further up, so then it
// never covers them. When they don't clear it, the button takes its own place under the answer, and
// the page moves once, as the answer comes up, to show the answer and, when both fit, the button.

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { pinnedButtonCovers, scrollForAnswerOnPage } from "@/lib/guess/keepInView";

import { GAME_STICKY_CTA_CLASS } from "./playStyles";

const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

export function PinnedNext({ children, className = "", testId }: { children: ReactNode; className?: string; testId?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [covers, setCovers] = useState(false);
  const arrived = useRef(false);

  // After every render: the next card's answer is drawn in the same place.
  useBeforePaint(() => {
    const now = pinnedButtonCovers(ref.current);
    setCovers(now);
    // Wait for the button to be in its place before measuring how far away it is. Never again
    // after that: the page doesn't move under someone who is reading.
    if (arrived.current || now !== covers) return;
    arrived.current = true;
    const by = scrollForAnswerOnPage(ref.current, now);
    if (by !== 0) window.scrollBy({ top: by, left: 0, behavior: "instant" as ScrollBehavior });
  });

  // The notice comes and goes, opens its details, and phones turn or hide their own bars.
  useEffect(() => {
    const measure = () => setCovers(pinnedButtonCovers(ref.current));
    window.addEventListener("resize", measure);
    const viewport = window.visualViewport;
    viewport?.addEventListener("resize", measure);
    const notice = typeof MutationObserver === "function" ? new MutationObserver(measure) : null;
    notice?.observe(document.documentElement, { attributes: true, attributeFilter: ["style"] });
    // Late fonts change how many lines the words take.
    const section = ref.current?.closest?.("section");
    const words = typeof ResizeObserver === "function" && section ? new ResizeObserver(measure) : null;
    if (section) words?.observe(section);
    return () => {
      window.removeEventListener("resize", measure);
      viewport?.removeEventListener("resize", measure);
      notice?.disconnect();
      words?.disconnect();
    };
  }, []);

  return (
    <div
      ref={ref}
      className={[GAME_STICKY_CTA_CLASS, covers && "!static", className].filter(Boolean).join(" ")}
      data-testid={testId}
    >
      {children}
    </div>
  );
}
