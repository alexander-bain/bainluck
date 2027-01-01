/**
 * What a closed futures market may say about its result.
 *
 * `status: "resolved"` covers two different things: a market somebody won, and a
 * market that was closed with nobody graded. The page printed "Final Results" over
 * both. `result_state` (`market_result_state` in the server's `settlement_display.py`)
 * tells them apart, and everything on the page, in a link to it and in its share
 * picture that says "final" or names a winner asks here first.
 *
 * The website and the server do not deploy at the same moment, so an answer without the
 * field is worked out here by the same rule. `contracts/futures_result_state.json` holds
 * the cases both sides are tested on.
 */
import { effectiveSettlement } from "@/lib/settledResultDisplay";
import type { FuturesMarket, FuturesOutcome, FuturesResultState } from "@/lib/types";

const STATES: ReadonlySet<string> = new Set<FuturesResultState>([
  "winner_confirmed",
  "none_won",
  "voided",
  "unconfirmed",
]);

/** A grade that was taken back. It says nothing, whatever else the row carries. */
const TAKEN_BACK = "ungradeable_result";

type Row = Pick<FuturesOutcome, "is_winner" | "resolution_source" | "settlement_display">;
type Market = Pick<
  FuturesMarket,
  "status" | "result_state" | "source" | "mutually_exclusive" | "outcomes" | "top_outcomes"
>;

/**
 * `won`, `lost`, `void`, or null for one row of a closed market: what the row itself
 * prints (`outcomeRowVerdict`, which lives in a browser-only file), so the heading can
 * never disagree with the rows under it. A missing source is an older answer and its
 * grade counts; a null source means nobody graded the row.
 */
export function settledRowVerdict(row: Row): "won" | "lost" | "void" | null {
  const verdict = row.settlement_display?.verdict;
  if (verdict === "void") return "void";
  if (row.resolution_source === TAKEN_BACK) return null;
  if (verdict) return verdict === "won" || verdict === "lost" ? verdict : null;
  if (row.resolution_source === null || row.is_winner == null) return null;
  return row.is_winner ? "won" : "lost";
}

/**
 * The state of a closed market, or null when it is not closed (open, or withdrawn by
 * the venue). Two winners where only one can win, and two sides that both lost, are
 * contradictions: nothing here can say which grade is wrong, so no winner is confirmed.
 */
export function futuresResultState(
  market: Market | null | undefined,
): FuturesResultState | null {
  if (!market || market.status !== "resolved") return null;
  if (market.result_state && STATES.has(market.result_state)) return market.result_state;

  const verdicts = (market.outcomes ?? market.top_outcomes ?? []).map((row) =>
    settledRowVerdict({ ...row, settlement_display: effectiveSettlement(row, market) }),
  );
  const every = (verdict: "lost" | "void") =>
    verdicts.length > 0 && verdicts.every((v) => v === verdict);
  const won = verdicts.filter((v) => v === "won").length;
  if (won === 1 || (won > 1 && market.mutually_exclusive !== true)) return "winner_confirmed";
  if (every("void")) return "voided";
  if (every("lost") && verdicts.length !== 2) return "none_won";
  return "unconfirmed";
}

/** The title over the options. "Final Results" needs somebody to have won. */
export function futuresOptionsTitle(state: FuturesResultState | null): string {
  return state === "winner_confirmed" ? "Final Results" : "All Outcomes";
}
