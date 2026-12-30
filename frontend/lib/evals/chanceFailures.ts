import type { FigureTruth } from "@/lib/evals/truth";

/**
 * How often a main-branch test run had a check fail and then pass on the same
 * code (#12518). Seven days to Dec 22, 6:47 AM PT, counted with
 * `backend/scripts/measure_ci_flake_rate.py` and checked a second time by hand.
 * It counts what was seen; it cannot name a cause, and a retry inside one check
 * does not show.
 */
export const CHANCE_FAILURES = {
  /** Finished test runs on the main branch in the window. */
  runs: 424,
  /** Runs where a check failed and later passed on the same code. */
  failedThenPassed: 15,
  failedThenPassedPct: 3.5,
  /** The likely range for that share (95% Wilson), in percent. */
  likelyLowPct: 2.2,
  likelyHighPct: 5.8,
  /** Runs that were run again at least once, for any reason. */
  runAgain: 29,
  runAgainPct: 6.8,
  truth: {
    kind: "last_run",
    asOf: "2026-12-22T14:47:00Z",
    source: {
      label: "Count of main-branch test runs, seven days",
      href: "https://github.com/alexander-bain/bainluck/pull/16339#issuecomment-7956651422",
    },
  } satisfies FigureTruth,
} as const;
