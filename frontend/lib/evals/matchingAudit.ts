import RECEIPT from "@/lib/evals/data/matching-audit-2026-12-23.json";
import type { FigureTruth } from "@/lib/evals/truth";

/**
 * The full check of how markets are matched to games (#12516), read from the
 * receipt `backend/scripts/audit_event_matching.py --self-check --json` printed
 * on Dec 23, 6:49 AM PT: one public read of the Sports page and eighteen of game
 * pages. The committed file is that output, untouched.
 *
 * Two limits, kept beside the numbers. The last three parts look at a handful of
 * NBA and NHL games, not at every game. And no such game was being played, so the
 * last part looked at the next ones to start: a market can be missing there
 * because the source has not opened it yet, which this check does not ask.
 */
const games = RECEIPT.layer1_event_existence;
const links = RECEIPT.layer2_market_linkage;
const season = RECEIPT.layer3_futures_surfacing;
const kinds = RECEIPT.layer4_market_completeness;

export const MATCHING_AUDIT = {
  /** Every game on the Sports page, by how many independent sources give it a number. */
  games: games.events,
  twoOrMoreSources: games.full_coverage,
  oneSource: games.by_source_count["1"],
  noSource: games.by_source_count["0"],
  /** Of these games, how many had Kalshi's markets linked to the right game. */
  linkChecked: links.sampled,
  linkedRight: links.linked,
  /** Of these games, how many showed every season market we look for, for both teams. */
  seasonChecked: season.sampled,
  seasonComplete: season.complete,
  /** Of the next games to start, how many showed every kind of game market we look for. */
  kindsChecked: kinds.sampled,
  kindsComplete: kinds.complete,
  truth: {
    kind: "last_run",
    asOf: RECEIPT.measured_at,
    source: {
      label: "Full matching check, as the script printed it",
      href: "https://github.com/alexander-bain/bainluck/blob/master/frontend/lib/evals/data/matching-audit-2026-12-23.json",
    },
  } satisfies FigureTruth,
} as const;
