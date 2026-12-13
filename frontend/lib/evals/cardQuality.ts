import type { FigureTruth } from "@/lib/evals/truth";

export interface CardQualitySlice {
  /** Number of thumbs-up ratings in the slice. */
  thumbsUp: number;
  /** Total thumbs-up plus thumbs-down ratings in the slice. */
  ratings: number;
  /** Share of thumbs up as a percentage rounded to one decimal place. */
  thumbsUpPct: number;
}

function sharePct(thumbsUp: number, ratings: number): number {
  return ratings > 0 ? Math.round((thumbsUp / ratings) * 1000) / 10 : 0;
}

const WRITER_UP = 53;
const WRITER_RATINGS = 54;
const SCHEDULED_UP = 69;
const SCHEDULED_RATINGS = 70;

/**
 * Fourteen-night player card-rating read from Speed's #12619 report.
 * Holds rating shares and counts only — never a card's wording, topic or answer.
 */
export const CARD_QUALITY_14_NIGHTS = {
  nights: 14,
  writer: {
    thumbsUp: WRITER_UP,
    ratings: WRITER_RATINGS,
    thumbsUpPct: sharePct(WRITER_UP, WRITER_RATINGS),
  } satisfies CardQualitySlice,
  scheduled: {
    thumbsUp: SCHEDULED_UP,
    ratings: SCHEDULED_RATINGS,
    thumbsUpPct: sharePct(SCHEDULED_UP, SCHEDULED_RATINGS),
  } satisfies CardQualitySlice,
  truth: {
    kind: "last_run",
    asOf: "2026-12-12T19:21:40Z",
    source: {
      label: "Speed · fourteen-night read",
      href: "https://github.com/alexander-bain/bainluck/issues/12619#issuecomment-7663966972",
    },
  } satisfies FigureTruth,
} as const;
