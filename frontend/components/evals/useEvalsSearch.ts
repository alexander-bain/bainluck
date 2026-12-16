"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchEvalsSearch, type EvalsSearchSummary } from "@/lib/api";

export type EvalsSearchState =
  | { status: "loading" }
  | { status: "unavailable" }
  | { status: "ready"; data: EvalsSearchSummary };

/**
 * Live owner Search-eval totals for `/evals` (#14083, Call 395).
 * Fails closed to `"unavailable"` on error or incomplete payload — never shows zeros.
 */
export function useEvalsSearch(): EvalsSearchState {
  const { data, error } = useSWR("evals-search", fetchEvalsSearch, {
    revalidateOnFocus: false,
  });
  return useMemo(() => {
    if (error) return { status: "unavailable" };
    if (!data) return { status: "loading" };
    if (
      !data.as_of ||
      !data.practice ||
      data.practice.searches <= 0 ||
      data.practice.graded <= 0 ||
      data.practice.total_weight <= 0
    ) {
      return { status: "unavailable" };
    }
    return { status: "ready", data };
  }, [data, error]);
}
