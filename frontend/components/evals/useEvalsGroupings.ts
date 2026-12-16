"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchEvalsGroupings, type EvalsGroupingsSummary } from "@/lib/api";
import { useEvalsSingleFlightRetry } from "./useEvalsRetry";

export type EvalsGroupingsState =
  | { status: "loading" }
  | { status: "unavailable"; reason?: "error" | "incomplete"; onRetry?: () => void }
  | {
      status: "ready";
      data: EvalsGroupingsSummary;
      refreshError?: string | null;
      onRetry?: () => void;
    };

/**
 * Live owner Keep/Kill totals for proposed groupings on `/evals` (#14083, #14353).
 * Fails closed to `"unavailable"` on error or empty payload, and preserves
 * previously loaded totals with an explicit stale/retry notice if a later
 * refresh fails (#15847).
 */
export function useEvalsGroupings(): EvalsGroupingsState {
  const { data, error, isValidating, mutate } = useSWR("evals-groupings", fetchEvalsGroupings, {
    revalidateOnFocus: false,
  });
  const onRetry = useEvalsSingleFlightRetry(isValidating, mutate);
  return useMemo(() => {
    if (data) {
      const complete =
        Boolean(data.as_of) &&
        typeof data.total === "number" &&
        data.total > 0 &&
        typeof data.keep === "number" &&
        typeof data.kill === "number";
      if (complete) {
        return {
          status: "ready",
          data,
          refreshError: error ? "Could not refresh Keep/Kill totals. Showing last saved record." : null,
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
