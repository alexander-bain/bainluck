import type { FigureTruth } from "@/lib/evals/truth";

export interface SpeedReadGroup {
  key: "discover" | "search" | "relatedMarkets";
  overTwoSec: number;
  reads: number;
  sharePct: number | null;
}

export interface SpeedDayRow {
  label: string;
  date: string;
  overTwoSec: number;
  reads: number;
  sharePct: number;
}

/**
 * Production HTTP log read from #14074 (Decision 512: A).
 * Seven-day window: Dec 16, 5:48 AM PT to Dec 23, 5:48 AM PT.
 * Twenty-four-hour route breakdown through Dec 23, 5:48 AM PT (`2026-12-23T13:48:00Z`).
 */
export const SPEED_LOG_SAMPLE = {
  sevenDay: {
    windowStart: "2026-12-16T13:48:00Z",
    windowEnd: "2026-12-23T13:48:00Z",
    overTwoSec: 7233,
    reads: 202521,
    sharePct: 3.6,
    maxDaySharePct: 4.7,
    firstStepBarPct: 5,
    nextStepBarPct: 1,
    clearedFirstStep: true,
    relatedMarketsMissesBar: true,
    coverageNote:
      "Includes tests, admin and health reads, leaves out streams, and includes reads a person gave up on.",
    days: [
      { label: "Dec 16, from 5:48 AM PT", date: "2026-12-16", overTwoSec: 638, reads: 28396, sharePct: 2.2 },
      { label: "Dec 17", date: "2026-12-17", overTwoSec: 803, reads: 24268, sharePct: 3.3 },
      { label: "Dec 18", date: "2026-12-18", overTwoSec: 936, reads: 27851, sharePct: 3.4 },
      { label: "Dec 19", date: "2026-12-19", overTwoSec: 852, reads: 25399, sharePct: 3.4 },
      { label: "Dec 20", date: "2026-12-20", overTwoSec: 921, reads: 26647, sharePct: 3.5 },
      { label: "Dec 21", date: "2026-12-21", overTwoSec: 1606, reads: 34792, sharePct: 4.6 },
      { label: "Dec 22", date: "2026-12-22", overTwoSec: 1183, reads: 28876, sharePct: 4.1 },
      { label: "Dec 23, to 5:48 AM PT", date: "2026-12-23", overTwoSec: 294, reads: 6292, sharePct: 4.7 },
    ] satisfies readonly SpeedDayRow[],
  },
  discover: {
    key: "discover",
    overTwoSec: 96,
    reads: 3072,
    sharePct: 3.1,
  } satisfies SpeedReadGroup,
  search: {
    key: "search",
    overTwoSec: 6,
    reads: 877,
    sharePct: 0.7,
  } satisfies SpeedReadGroup,
  relatedMarkets: {
    key: "relatedMarkets",
    overTwoSec: 182,
    reads: 807,
    sharePct: 22.6,
  } satisfies SpeedReadGroup,
  truth: {
    kind: "last_run",
    asOf: "2026-12-23T13:48:00Z",
    source: {
      label: "Production log · seven-day and twenty-four-hour reads",
      href: "https://github.com/alexander-bain/bainluck/issues/14074#issuecomment-7996165510",
    },
  } satisfies FigureTruth,
} as const;
