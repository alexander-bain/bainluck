import type { FigureTruth } from "@/lib/evals/truth";

export interface SpeedReadGroup {
  key: "discover" | "search" | "sports" | "relatedMarkets";
  overTwoSec: number;
  reads: number;
  sharePct: number | null;
}

/**
 * Twenty-four-hour production HTTP log read from #14074 (Decision 512: A).
 * Covers every GET read through Dec 13, 7:19 AM PT (`2026-12-13T15:19:00Z`).
 */
export const SPEED_LOG_SAMPLE = {
  discover: {
    key: "discover",
    overTwoSec: 222,
    reads: 2526,
    sharePct: 8.8,
  } satisfies SpeedReadGroup,
  search: {
    key: "search",
    overTwoSec: 1,
    reads: 325,
    sharePct: 0.3,
  } satisfies SpeedReadGroup,
  sports: {
    key: "sports",
    overTwoSec: 14,
    reads: 174,
    sharePct: 8.0,
  } satisfies SpeedReadGroup,
  relatedMarkets: {
    key: "relatedMarkets",
    overTwoSec: 226,
    reads: 452,
    sharePct: 50.0,
  } satisfies SpeedReadGroup,
  truth: {
    kind: "last_run",
    asOf: "2026-12-13T15:19:00Z",
    source: {
      label: "Production log · twenty-four hours",
      href: "https://github.com/alexander-bain/bainluck/issues/14074#issuecomment-7674889493",
    },
  } satisfies FigureTruth,
} as const;
