"use client";

import { useSyncExternalStore } from "react";

const DESKTOP_GUESS_QUERY = "(min-width: 1024px)";

function subscribeDesktopGuess(onStoreChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const mq = window.matchMedia(DESKTOP_GUESS_QUERY);
  if (typeof mq.addEventListener === "function") {
    mq.addEventListener("change", onStoreChange);
    return () => mq.removeEventListener("change", onStoreChange);
  }
  if (typeof mq.addListener === "function") {
    mq.addListener(onStoreChange);
    return () => mq.removeListener(onStoreChange);
  }
  return () => {};
}

function getDesktopGuessSnapshot(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia(DESKTOP_GUESS_QUERY).matches;
}

function getDesktopGuessServerSnapshot(): boolean {
  return false;
}

/** True at Tailwind's `lg` breakpoint (`>= 1024px`) so desktop copy/layout render right on the first client frame while SSR stays `false`. */
export function useIsDesktopGuess(): boolean {
  return useSyncExternalStore(
    subscribeDesktopGuess,
    getDesktopGuessSnapshot,
    getDesktopGuessServerSnapshot,
  );
}
