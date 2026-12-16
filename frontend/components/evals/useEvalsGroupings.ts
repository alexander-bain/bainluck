"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchEvalsGroupings, type EvalsGroupingsSummary } from "@/lib/api";

export type EvalsGroupingsState =
  | { status: "loading" }
  | { status: "unavailable" }
  | { status: "ready"; data: EvalsGroupingsSummary };

/**
 * Live owner Keep/Kill totals for proposed groupings on `/evals` (#14083, #14353).
 * Fails closed to `"unavailable"` on error or empty payload — never shows zeros.
 */
export function useEvalsGroupings(): EvalsGroupingsState {
  const { data, error } = useSWR("evals-groupings", fetchEvalsGroupings, {
    revalidateOnFocus: false,
  });
  return useMemo(() => {
    if (error) return { status: "unavailable" };
    if (!data) return { status: "loading" };
    if (
      !data.as_of ||
      typeof data.total !== "number" ||
      data.total <= 0 ||
      typeof data.keep !== "number" ||
      typeof data.kill !== "number"
    ) {
      return { status: "unavailable" };
    }
    return { status: "ready", data };
  }, [data, error]);
}
