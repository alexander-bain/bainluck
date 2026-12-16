"use client";

import { useMemo } from "react";
import useSWR from "swr";

import { fetchCalibration } from "@/lib/api";
import { forwardRecordView, type ForwardRecordView } from "@/lib/evals/forwardRecord";
import type { MeasuredTruth } from "@/lib/evals/truth";
import { useEvalsSingleFlightRetry } from "./useEvalsRetry";

export type ForwardRecordState =
  | { status: "loading" }
  | { status: "unavailable"; reason?: "error" | "incomplete"; onRetry?: () => void }
  | { status: "ready"; view: ForwardRecordView; truth: MeasuredTruth };

const SOURCE = { label: "The live calibration record", href: "https://api.bainluck.com/api/calibration" };

/**
 * The live record, read once when the page opens.
 *
 * The SWR key is `/calibration`'s own, so a reader arriving from the accuracy
 * page reuses the payload it already holds and the hero tile and the section
 * share one request. A failed initial read shows "Unavailable right now" with
 * a single-flight retry; once a dated record is loaded, a later failed
 * refresh keeps the loaded view on screen rather than discarding it (#15847).
 */
export function useForwardRecord(): ForwardRecordState {
  const { data, error, isValidating, mutate } = useSWR("calibration-data", fetchCalibration, {
    revalidateOnFocus: false,
  });
  const onRetry = useEvalsSingleFlightRetry(isValidating, mutate);
  return useMemo(() => {
    if (data) {
      const view = forwardRecordView(data);
      if (view.generatedAt) {
        return { status: "ready", view, truth: { kind: "live", asOf: view.generatedAt, source: SOURCE } };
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
