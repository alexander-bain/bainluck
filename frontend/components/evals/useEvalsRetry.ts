"use client";

import { useCallback, useRef } from "react";

/**
 * Deduplicate rapid double-taps on `/evals` Retry buttons so two clicks
 * within the same turn or in-flight request never launch concurrent fetches.
 */
export function useEvalsSingleFlightRetry(
  isValidating: boolean,
  mutate: () => Promise<unknown>,
): () => void {
  const inFlightRef = useRef(false);
  const validatingRef = useRef(isValidating);
  validatingRef.current = isValidating;

  return useCallback(() => {
    if (inFlightRef.current || validatingRef.current) return;
    inFlightRef.current = true;
    void Promise.resolve(mutate()).finally(() => {
      inFlightRef.current = false;
    });
  }, [mutate]);
}
