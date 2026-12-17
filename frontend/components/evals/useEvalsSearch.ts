"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchEvalsSearch, type EvalsSearchSummary } from "@/lib/api";
import { useEvalsSingleFlightRetry } from "./useEvalsRetry";

export type EvalsSearchState =
  | { status: "loading" }
  | { status: "unavailable"; reason?: "error" | "incomplete"; onRetry?: () => void }
  | {
      status: "ready";
      data: EvalsSearchSummary;
      refreshError?: string | null;
      onRetry?: () => void;
    };

/**
 * Live owner Search-eval totals for `/evals` (#14083, Call 395).
 * Fails closed to `"unavailable"` on error or incomplete payload, and preserves
 * previously loaded totals with an explicit stale/retry notice if a later
 * refresh fails (#15847).
 */
export function useEvalsSearch(): EvalsSearchState {
  const { data, error, isValidating, mutate } = useSWR("evals-search", fetchEvalsSearch, {
    revalidateOnFocus: false,
  });
  const onRetry = useEvalsSingleFlightRetry(isValidating, mutate);
  return useMemo(() => {
    if (data) {
      const complete =
        Boolean(data.as_of) &&
        Boolean(data.practice) &&
        data.practice.searches > 0 &&
        data.practice.graded > 0 &&
        data.practice.total_weight > 0;
      if (complete) {
        return {
          status: "ready",
          data,
          refreshError: error ? "Could not refresh Search grades. Showing last saved record." : null,
          onRetry,
        };
      }
      if (!error) return { status: "unavailable", reason: "incomplete" };
    }
    if (error) {
      return {
        status: "unavailable",
        reason: "error",
        onRetry,
      };
    }
    return { status: "loading" };
  }, [data, error, onRetry]);
}
