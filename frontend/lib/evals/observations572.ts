import type { FigureTruth } from "@/lib/evals/truth";

export interface DiscoverMixTopicRow {
  key: string;
  label: string;
  count: number;
  target: number;
}

/**
 * Single signed-out Discover mix snapshot (#14075#issuecomment-7996168263).
 * Kept strictly separate from blind grading: `blindEvidenceMeasured` is false.
 */
export const DISCOVER_MIX_OBSERVATION = {
  edition: "d5c7d9be214a2233",
  cardsChecked: 10,
  distinctTopics: 6,
  pastEndDate: 0,
  settled: 0,
  politicsAndWorldCount: 5,
  politicsAndWorldTarget: 0.5,
  blindEvidenceMeasured: false,
  note: "Single reading at one moment; separate from blind grading. Counting world affairs with politics is this reading's choice.",
  topics: [
    { key: "odd", label: "Odd and surprising", count: 0, target: 3 },
    { key: "entertainment", label: "Entertainment and culture", count: 3, target: 2.5 },
    { key: "sports", label: "Sports", count: 0, target: 2 },
    { key: "tech", label: "Technology and business", count: 1, target: 1.5 },
    { key: "politics", label: "Politics and world affairs", count: 5, target: 0.5 },
    { key: "money", label: "Money", count: 1, target: 0.5 },
  ] satisfies readonly DiscoverMixTopicRow[],
  truth: {
    kind: "last_run",
    asOf: "2026-12-23T13:44:00Z",
    source: {
      label: "Signed-out Discover snapshot",
      href: "https://github.com/alexander-bain/bainluck/issues/14075#issuecomment-7996168263",
    },
  } satisfies FigureTruth,
} as const;

/**
 * Stored-age snapshot on public reads (#14076#issuecomment-7996170938).
 * Age is measured from our own stored timestamp, separate from source-clock lag.
 */
export const STORED_AGE_OBSERVATION = {
  liveGamesChecked: 20,
  liveMaxMinutes: 2,
  kalshiLiveMedianSec: 27,
  kalshiLiveOldestSec: 60,
  polymarketLiveMedianSec: 24,
  polymarketLiveOldestSec: 71,
  polymarketUpcomingMedianHours: 2.0,
  polymarketUpcomingOldestDays: 6.8,
  discoverOverOneDayCount: 4,
  discoverMarketsApprox: 190,
  sourceLagMeasured: false,
  note: "Measured from the time we stored each number, not from the source's own clock.",
  truth: {
    kind: "last_run",
    asOf: "2026-12-23T13:44:00Z",
    source: {
      label: "Public reads stored-age snapshot",
      href: "https://github.com/alexander-bain/bainluck/issues/14076#issuecomment-7996170938",
    },
  } satisfies FigureTruth,
} as const;
