"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchEvalsLadderGrades, type EvalsLadderGradesResponse } from "@/lib/api";

export type EvalsLadderGradesState =
  | { status: "loading" }
  | { status: "unavailable" }
  | { status: "ready"; data: EvalsLadderGradesResponse };

/**
 * Live count + newest grade date for Daily cards, Rodeo cards, and Groupings (#14083).
 * Fails closed to `"unavailable"` on error — never falls back to hand-typed numbers or zeros.
 */
export function useEvalsLadderGrades(): EvalsLadderGradesState {
  const { data, error } = useSWR("evals-ladder-grades", fetchEvalsLadderGrades, {
    revalidateOnFocus: false,
  });
  return useMemo(() => {
    if (error) return { status: "unavailable" };
    if (!data) return { status: "loading" };
    if (!data.daily_cards || !data.rodeo_cards || !data.groupings) {
      return { status: "unavailable" };
    }
    return { status: "ready", data };
  }, [data, error]);
}
