"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchEvalsGroupings, type EvalsGroupingsSummary } from "@/lib/api";
import { useEvalsSingleFlightRetry } from "./useEvalsRetry";

export type EvalsGroupingsState =
  | { status: "loading" }
  | { status: "unavailable"; reason?: "error" | "incomplete"; onRetry?: () => void }
  | { status: "ready"; data: EvalsGroupingsSummary };

/**
 * Live owner Keep/Kill totals for proposed groupings on `/evals` (#14083, #14353).
 * Fails closed to `"unavailable"` on error or empty payload, and preserves
 * previously loaded totals if a subsequent refresh fails (#15847).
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
      if (complete) return { status: "ready", data };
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
