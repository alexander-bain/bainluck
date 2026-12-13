import type { FigureTruth } from "@/lib/evals/truth";

export interface SpeedReadGroup {
  key: "discover" | "search" | "sports" | "myTeams";
  overTwoSec: number;
  reads: number;
  sharePct: number | null;
}

/**
 * Twenty-four-hour production HTTP log read from #14074 (Decision 512: A).
 * Covers every GET read through Nov 30, 5:54 PM PT (`2026-12-01T01:54:00Z`).
 */
export const SPEED_LOG_SAMPLE = {
  discover: {
    key: "discover",
    overTwoSec: 475,
    reads: 3288,
    sharePct: 14.4,
  } satisfies SpeedReadGroup,
  search: {
    key: "search",
    overTwoSec: 53,
    reads: 731,
    sharePct: 7.3,
  } satisfies SpeedReadGroup,
  sports: {
    key: "sports",
    overTwoSec: 7,
    reads: 309,
    sharePct: 2.3,
  } satisfies SpeedReadGroup,
  myTeams: {
    key: "myTeams",
    overTwoSec: 10,
    reads: 18,
    sharePct: null,
  } satisfies SpeedReadGroup,
  truth: {
    kind: "last_run",
    asOf: "2026-12-01T01:54:00Z",
    source: {
      label: "Production log · twenty-four hours",
      href: "https://github.com/alexander-bain/bainluck/issues/14074#issuecomment-7298036405",
    },
  } satisfies FigureTruth,
} as const;
