"use client";

import { useCallback, useEffect, useRef } from "react";

/** Count visible, focused time on this item only. The server verifies the upper bound. */
export function useVisibleLabelTime(activeKey: string | null) {
  const duration = useRef<(() => number) | null>(null);
  const waiting = useRef<((pending: boolean) => void) | null>(null);
  useEffect(() => {
    if (!activeKey) return;
    let started: number | null = null;
    let elapsed = 0;
    let pending = false;
    const pause = () => {
      if (started !== null) elapsed += performance.now() - started;
      started = null;
    };
    const update = () => {
      if (pending || document.hidden || !document.hasFocus()) pause();
      else started ??= performance.now();
    };
    waiting.current = (value) => {
      pending = value;
      update();
    };
    duration.current = () => {
      const ms = elapsed + (started === null ? 0 : performance.now() - started);
      return Math.max(1, Math.min(60_000, Math.floor(ms)));
    };
    update();
    window.addEventListener("blur", pause);
    window.addEventListener("focus", update);
    document.addEventListener("visibilitychange", update);
    return () => {
      duration.current = null;
      waiting.current = null;
      window.removeEventListener("blur", pause);
      window.removeEventListener("focus", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, [activeKey]);
  const elapsed = useCallback(() => duration.current?.(), []);
  const waitForResult = useCallback((pending: boolean) => waiting.current?.(pending), []);
  return { elapsed, waitForResult };
}
