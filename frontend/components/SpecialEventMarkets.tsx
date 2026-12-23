"use client";

import MarketBrowser from "./event/MarketBrowser";
import { useMemo } from "react";
import type { GameMarketsResponse } from "@/lib/api";
import {
  buildMarketSection,
  FALLBACK_CATEGORY,
  MAX_CARDS_PER_CATEGORY,
  MAX_OUTCOMES_PER_CARD,
  type DecidedSetsWinner,
  type MarketCard,
  type TennisSetsWon,
} from "@/lib/otherMarketGroups";
import {
  isPregameStatus,
  isSettledStatus,
  SETTLED_SECTION_NOTE_NO_QUOTES,
  SETTLED_QUOTE_PREFIX,
} from "@/lib/settledQuote";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedOutcomeRowPercents } from "@/lib/renderedPercent";
import { PriceAgeMark } from "@/components/event/PriceAgeMark";
import { oldestSourceStamp, sourceIsStale } from "@/lib/sourceAge";
import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";

interface SpecialEventMarketsProps {
  compact?: boolean;
  data: GameMarketsResponse;
  eventStatus?: string;
  /**
   * #8816: the page's ONE venue-settled answer (`venueSettledSentence !== null`),
   * the same boolean the header pill and the hero already read (#6381, #6438).
   * A `suspended` match the venue has graded is settled for this section too.
   */
  venueSettled?: boolean;
  /**
   * #9798: the venue closed this match with NO winner (`isVenueVoided`). Every
   * leg was paid out at the void price — `is_winner=false` on both sides,
   * probability 0.5 — so it is neither a grade nor a chance. Each card says
   * "Void" once and its rows print their names only: no bar, no %, no verdict.
   * Outranks `venueSettled` and `eventStatus`.
   */
  voided?: boolean;
  /**
   * Sets already played out, for a match still in progress. The event page
   * passes it for tennis only; everything else leaves it undefined and no row
   * changes. See `buildMarketSection`'s `completedSets`.
   */
  completedSets?: number;
  /**
   * Who took those sets, when the score can say — so a decided row can state
   * the result instead of a frozen price. Tennis only; see
   * `decidedSetsWinnerFor`.
   */
  decidedSetsWinner?: DecidedSetsWinner | null;
  /**
   * The per-side set tally, so an exact-match-score row the board has already
   * ruled out stops carrying a price. Tennis only; see `tennisSetsWonFor`.
   */
  setsWon?: TennisSetsWon | null;
}

/**
 * Did the settlement rail grade this row, and what did it say?
 *
 * ═══ #6138 — THE VERDICT WAS ON THE WIRE AND THE CARD PRINTED A PRICE ═══
 *
 * On `/events/14780142` four hours after Chicago beat Carolina 59–37, this
 * section read:
 *
 *     Carolina Panthers vs Chicago Bears
 *       Chicago                                last quote 100%
 *       Carolina                               last quote   0%
 *     Chicago vs Carolina: 1st Half / Fulltime Result
 *       Chicago wins 1H / Chicago wins game    last quote 100%
 *       Tie 1H / Game ends in a tie            last quote   0%
 *
 * Every one of those rows arrived carrying `is_winner` and a
 * `resolution_source`. Alex's standing ruling is that settled means settled —
 * cards show RESULTS — and a card that answers "who won?" with a price is the
 * defect that ruling names. Measured over four settled NFL pages (11:25Z
 * 2026-09-14): 247 of 275 rows graded, all 247 printed as quotes.
 *
 * 🔴 THE SECOND HALF OF THAT `0%` IS WORSE THAN THE FIRST. Those rows carry
 * `probability: null` — no venue quoted them — and `mergeOutcomes`' `?? 0`
 * turns "no price" into a rendered `0%`. 73 of the 275 are in that state and
 * every one is a graded loser, so the invented number was never the best we
 * could say; `Lost` was sitting in the payload beside it.
 *
 * `outcomeRowVerdict` IS THE RULE AND IS NOT RE-DERIVED HERE. Retraction
 * refused first and unconditionally; a served `resolution_source === null`
 * withholds (never `== null`, so an older payload mid-deploy keeps today's
 * behaviour); a null `is_winner` withholds; and on a market that is NOT
 * resolved only a tier-3 authoritative `won` crosses the line, which is what
 * lets a first-quarter market that has already settled state its result during
 * a live game without a defaulted `false` crowning a loser (#4788/#6082).
 * `settled` — `isSettledStatus(eventStatus)`, this section's own predicate —
 * is the `isResolved` argument.
 *
 * ═══ #6595 — AND A VERDICT MAY NOT ANSWER THE HERO'S OWN QUESTION ═══
 *
 * The `!isResolved` arm above is what lets a first-quarter market state its
 * result during a live game, and it checks WHO graded the row (tier 3) without
 * ever checking WHAT the row was asked. On `/events/15313117` at 20:56Z
 * 2026-09-16 that printed `New York Yankees — Won` under a hero reading
 * `Bottom 11th · 3-3 · Twins 38% / Yankees 62%` — a tied game, in extra
 * innings, with a winner declared. The grade was a stale weekly Polymarket
 * container settled at 04:08Z, before the 17:40Z first pitch;
 * `marketIsTheGamesOwnQuestion` has the full mechanism and the reason the
 * redundancy filter upstream could not see it.
 *
 * So the scope test is added HERE and not inside `outcomeRowVerdict`. That
 * function serves the futures surfaces too, where a tier-3 leg standing on an
 * open market is the ORDINARY state of a threshold ladder (#6082) and nothing
 * is being contradicted. What is wrong is narrower than the rule: on a game
 * page, while the game is unfinished, the one question no market may answer is
 * the game's own — because the hero is answering it, differently, on the same
 * screen.
 *
 * WITHHELD, NOT DROPPED, and only the VERDICT. The row keeps its label and its
 * price and falls through to the branches below, so a settled container still
 * shows what the venue is quoting; a card whose only market is this one is
 * still a card (#5540's floor). And `settled` still ends it: once the game is
 * over the question is the game's own AND answerable, and settled means
 * settled — the crown comes back.
 */
function outcomeVerdict(
  outcome: MarketCard["outcomes"][0],
  settled: boolean,
): "won" | "lost" | null {
  if (!settled && outcome.gamesOwnQuestion) return null;
  return outcomeRowVerdict(
    { is_winner: outcome.isWinner, resolution_source: outcome.resolutionSource },
    settled,
  );
}

/**
 * Is this row still carrying a LIVE price?
 *
 * The two early returns in `OutcomeBar` decide this today and #4970 needs the
 * same answer one layer up, in `PropMiniCard`, to know whether a card's age can
 * be stated once for the whole card. Named here rather than re-derived there,
 * because a card that disagrees with its own rows about which of them are live
 * is the failure this whole section keeps re-learning (#2086).
 *
 * #6138 adds the third early return. A row stating `Won` has no live price for
 * an age mark to be ABOUT, and counting it would make a card of eight graded
 * rows plus one live one read as "mixed" — moving the card's stamp to the wrong
 * place, which is the exact failure the denominator note below warns against.
 *
 * #8067 adds the fourth, for the same reason one step further back: a row the
 * venue never quoted has no price at all, so it cannot be a LIVE one. It still
 * carries an `observed_at` — that is when we looked, not when anyone priced it
 * — so leaving it in the denominator would let a row with no price decide
 * whether the card may speak for its rows.
 */
function isLivePriced(
  outcome: MarketCard["outcomes"][0],
  settled: boolean,
): boolean {
  if (outcome.result) return false;
  if (outcomeVerdict(outcome, settled) !== null) return false;
  if (outcome.prob === null) return false;
  return !(settled || outcome.decided === true);
}

function OutcomeBar({
  outcome,
  rank,
  settled,
  /**
   * Draw this row's own age mark. False when the CARD is speaking for all of
   * its rows — see `PropMiniCard`.
   */
  showAge = false,
  voided = false,
  rendered = null,
}: {
  outcome: MarketCard["outcomes"][0];
  rank: number;
  /**
   * #1627 — the integer this row prints when the CARD rounds its two rows
   * together. See `PropMiniCard`. Null keeps the row's own rounding.
   */
  rendered?: number | null;
  /** #2086: the game is over, so this number is a frozen quote, not a chance. */
  settled: boolean;
  showAge?: boolean;
  /** #9798: see `SpecialEventMarketsProps.voided`. The card says "Void". */
  voided?: boolean;
}) {
  // #9798 — ABOVE EVERY OTHER BRANCH. On a voided match the row's grade is the
  // void payout (`Lost` on both players) and its price is the 0.5 refund (a
  // coin-flip that nobody is trading), so every branch below would print a
  // claim the venue never made. The name stays; the card's "Void" says why
  // the slot beside it is empty.
  if (voided) {
    return (
      <div className="flex items-baseline gap-2 text-xs" data-testid="special-markets-voided-row">
        <div className="flex-1 text-text-secondary">{outcome.label}</div>
      </div>
    );
  }

  // #3867's ORIGINAL SURFACE. Alex filed the issue against these rows: on
  // `/events/15306225` the served 0.565 printed 56% and 0.145 printed 14% while
  // 0.585 and 0.615 printed 59% and 62%, one half rounding up and its neighbour
  // down for a reason invisible on screen. Moving the rule into the contract did
  // not reach this line, because this line was a second copy of the rule
  // (CERT-2224). It is the contract's now; the bar's WIDTH below stays raw
  // geometry, which is a picture and not a claim.
  //
  // #5984 — AND THE CONTRACT'S INTEGER IS NOT THE WHOLE ANSWER. `renderedPercent`
  // is the cross-runtime ROUNDING contract and deliberately carries no boundary
  // rule, so it answered 100 for `Set 2 Winner: Zverev vs Shelton` priced 0.999
  // on the US Open men's final (`/api/events/15310688/game-markets`, read 20:11Z
  // 2026-09-13) — a set standing at 6-6 and printed to a reader as decided.
  // `probabilityDisplay` already owns that rule and already says the two compose:
  // "a served 100 over a probability of 0.996 is still `>99%`, because rounding
  // may never move a probability across a boundary it is not on". This line took
  // the integer and skipped the rule. `formatProbabilityPercent` applies both and
  // rounds with `renderedPercent` internally, so the CONTRACT is untouched and
  // every row that is not on a boundary prints exactly what it printed before.
  //
  // The `?? 0` it replaces was dead: `mergeOutcomes` wrote `probability ?? 0`,
  // so `prob` was always a finite number by the time it reached here, and a wire
  // `null` arrived as a genuine 0 that still printed `0%` through both paths.
  //
  // #8067 ENDED THAT UPSTREAM. `prob` is now `number | null` and the absence
  // survives the merge, so this line formats a price only when there is one —
  // and the branch below is what a reader sees when there is not.
  const percentText =
    outcome.prob === null ? null : formatProbabilityPercent(outcome.prob, {
      rendered,
      open: !settled && outcome.decided !== true,
    });
  // A finished GAME settles every row; a finished SET settles only the rows
  // that asked about it. Both end in the same render, because both are the same
  // statement to a reader: this number stopped being a chance.
  const frozen = settled || outcome.decided === true;

  // The strongest state: the question is answered AND this view can say what
  // the answer was. No bar and no number — a percentage beside `Noskova won
  // Set 1` invites the reader to price a set that is already in the books.
  // A struck row is the same shape but the opposite emphasis. `Tiafoe won Set 2`
  // is something that happened and reads bold; `Medvedev 3-0 — no longer
  // possible` is a row being crossed off, and it sits at the bottom of the card
  // precisely so it stops competing for the reader's eye.
  if (outcome.result) {
    return (
      <div className="flex items-baseline gap-2 text-xs" data-testid="special-markets-result">
        <div
          className={`flex-1 ${outcome.unreachable ? "text-text-muted" : "font-semibold"}`}
          data-testid={outcome.unreachable ? "special-markets-unreachable" : undefined}
        >
          {outcome.result}
        </div>
      </div>
    );
  }

  // #6138. The question is answered and the settlement rail says who by. Same
  // shape as the branch above — no bar, no percentage — but the answer is a
  // VERDICT rather than a sentence, so it is said in the vocabulary the sibling
  // card family already uses for exactly this: `Won` in the accent, `Lost`
  // muted, both standing in the slot the price would have occupied
  // (`FuturesCard`'s outcome row). A reader meeting both surfaces meets one
  // word for one state.
  //
  // BELOW `outcome.result`, DELIBERATELY. A tennis decided set states the
  // fuller `Noskova won Set 1` — it names the winner, which `Won` on a row
  // labelled `Set 1 Winner` cannot — and a struck `— no longer possible` row
  // is a third, quieter state. Those rows keep their sentence.
  //
  // ABOVE `frozen`, also deliberately: `frozen` is the fallback for a row we
  // know has stopped moving but cannot say the answer to, and every row that
  // reaches this line is one we CAN.
  const verdict = outcomeVerdict(outcome, settled);
  if (verdict !== null) {
    return (
      <div
        className="flex items-baseline gap-2 text-xs"
        data-testid="special-markets-verdict"
        data-verdict={verdict}
      >
        <div className={`flex-1 ${verdict === "won" ? "font-semibold" : "text-text-secondary"}`}>
          {outcome.label}
        </div>
        <span
          className={
            verdict === "won"
              ? "font-mono tabular-nums font-bold text-emerald-600"
              : "font-mono tabular-nums text-text-muted"
          }
        >
          {verdict === "won" ? "Won" : "Lost"}
        </span>
      </div>
    );
  }

  /* ── #8067: NOBODY QUOTED THIS ROW, SO THE ROW QUOTES NOTHING ──────────────
     On the settled `/events/14780545` 1st Touchdown board (production
     `0896cf4e`, 19:49Z 2026-09-22) three runners read:

         CJ Daniels                            last quote 0%

     The venue had WITHDRAWN their prices — `probability: null` on the wire,
     with no grade beside it — and `mergeOutcomes`' `?? 0` turned "no price"
     into a number. On a *1st Touchdown* board `0%` reads as "this player had no
     chance", which is a claim the market never made about CJ Daniels; it is the
     one number that is worse than saying nothing. #6138 fixed 73 rows of this
     shape by giving them a VERDICT, which is the better answer whenever there
     is one — hence this branch sitting BELOW it — and #8044 then restored the
     withheld legs to the payload, creating the population with no verdict to
     fall back on.

     The row keeps its name and shows nothing. Not a dash, not "no price", not a
     parenthetical: notice 34's remedy for a number we cannot show honestly is
     to leave the space empty rather than explain the emptiness. And no bar —
     the bar is a picture of a quantity, so a zero-width one is the same false
     zero drawn instead of written (#5984 is the proof a reader takes the bar
     in first).

     ABOVE `frozen`, because this is true in both states: a live board can have
     a leg nobody is pricing, and `last quote` would be a second lie on top of
     the first (there was no quote to be last). */
  if (outcome.prob === null) {
    return (
      <div className="flex items-baseline gap-2 text-xs" data-testid="special-markets-no-price">
        <div className={`flex-1 ${rank === 0 ? "font-semibold" : "text-text-secondary"}`}>
          {outcome.label}
        </div>
      </div>
    );
  }

  // A settled row loses the bar, exactly as `PropTravelBar`'s `ResolvedMark`
  // does. A filled bar is a picture of a live distribution; leaving it up and
  // only re-wording the caption keeps the lie in the part of the row a reader
  // actually looks at.
  if (frozen) {
    return (
      <div className="flex items-baseline gap-2 text-xs">
        <div className={`flex-1 ${rank === 0 ? "font-semibold" : "text-text-secondary"}`}>
          {outcome.label}
        </div>
        <span className="font-mono tabular-nums text-text-muted">
          {SETTLED_QUOTE_PREFIX} {percentText}
        </span>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <div className={`text-xs flex-1 ${rank === 0 ? "font-semibold" : "text-text-secondary"}`}>
        {outcome.label}
      </div>
      {/* #4970, the MIXED case only. The card speaks for its rows whenever they
          all agree about being stale, which is every card measured so far
          (23 of 23, 0 mixed) — see `PropMiniCard`. This per-row mark is what
          happens when they DISAGREE: one row quoted four minutes ago beside one
          quoted three days ago cannot be summarised by a single number without
          the summary being false about one of them (CERT-411 round 2).

          Only a LIVE row reaches this line — `result` and `frozen` both
          returned above — so a settled card never draws an age here. */}
      {showAge && <PriceAgeMark observedAt={outcome.observedAt} />}
      {/* #5984, the SECOND defect on that same row: the bar read as EMPTY beside
          a number claiming 100%. IT WAS NOT EMPTY — IT WAS FULL AND INVISIBLE.
          `bg-text-muted/40` composites over this track to #C8CCD3 against
          `--surface-border` #E5E7EB, which is 1.30:1 on a 6px bar: a 99.9%-wide
          fill and a 0%-wide one are the same picture. De-emphasis is right here
          — rank 0 owns the violet — but de-emphasis may not mean "conveys no
          quantity", because the bar is the part of the row a reader takes in
          first, and it was the half that disagreed with the number.

          DROPPING THE /40 IS THE WHOLE FIX, and the alpha is the only thing that
          moves. Measured against the track: muted/40 1.30:1 → muted 2.05:1, with
          the violet leader at 2.20:1. That ordering is the reason this is not
          `text-secondary`, which was the first choice because the LABEL beside it
          is `text-text-secondary`: at 3.90:1 it is darker than the leader's bar,
          so the de-emphasised row would out-shout the emphasised one and the
          card's hierarchy would invert. A fix for invisibility that overshoots
          into prominence is the same bug facing the other way. */}
      <div className="flex-1 h-1.5 rounded-full bg-surface-border overflow-hidden max-w-[140px]">
        <div
          className={`h-full rounded-full transition-all duration-500 ${rank === 0 ? "bg-violet-400" : "bg-text-muted"}`}
          style={{ width: `${outcome.prob * 100}%` }}
        />
      </div>
      <span className="font-mono tabular-nums text-xs font-semibold w-10 text-right">
        {percentText}
      </span>
    </div>
  );
}

function PropMiniCard({
  item,
  settled,
  live,
  voided = false,
}: {
  item: MarketCard;
  settled: boolean;
  /** #4970: only a LIVE event's card can go quiet. See `SpecialEventMarkets`. */
  live: boolean;
  /** #9798: see `SpecialEventMarketsProps.voided`. */
  voided?: boolean;
}) {
  const maxSourceCount = Math.max(...item.outcomes.map((o) => o.sourceCount ?? 1));
  const sourceCount =
    maxSourceCount > 1 ? maxSourceCount : new Set(item.outcomes.map((o) => o.source)).size;

  /* ── #4970 CARD HALF: THE AGE IS SAID ONCE, FOR THE CARD ──────────────────
     The first cut of this put a mark on every stale ROW, and the measurement
     killed it. On the live slate (2026-09-12 01:45Z, `other` rows over 60
     events) EVERY priced row on a live event was past the thirty-minute bar —
     21 of 21 — because these markets are polled on a slower cadence than the
     hero above them. A per-row mark therefore did not mean "one row in five",
     it meant eight identical `41m ago`s stacked down one card, which is the
     grey-text noise notice 34 bans and D102 tempers.

     Said once in the header it is the opposite: one small mark next to the
     card's title, stating the thing that is actually news — the hero is 29
     seconds old and these prices are forty minutes old.

     WHY IT IS SAFE TO SAY IT ONCE, AND WHAT HAPPENS WHEN IT IS NOT.
     Of 23 multi-row cards on that slate, staleness was UNIFORM across the card
     in 23 and mixed in 0 — rows share a poll batch, so one stamp speaks for
     all of them. But "0 of 23 tonight" is not "never", and a single mark over
     a card holding a four-minute-old row and a three-day-old one is false
     about one of them (CERT-411 round 2, which is that exact bug on the
     tournament cards). So the card only speaks when its live rows AGREE: all
     stale ⇒ one card mark; otherwise ⇒ no card mark and the stale rows carry
     their own. Both directions are asserted, per gotcha #43.

     `livePriced` is the denominator and not `item.outcomes`, because a decided
     or answered row has no live price for an age to be about — including it
     would make a card of eight settled set-winners plus one live row read as
     "mixed" and silently move the mark to the wrong place. */
  const livePriced = live ? item.outcomes.filter((o) => isLivePriced(o, settled)) : [];
  const staleLive = livePriced.filter((o) => sourceIsStale(o.observedAt));
  const cardSpeaksForAll = livePriced.length > 0 && staleLive.length === livePriced.length;
  const cardStamp = cardSpeaksForAll
    ? oldestSourceStamp(staleLive.map((o) => o.observedAt))
    : null;

  // K10: cap the bars a single card can stack. Live MLB games put 34–61 props
  // under one heading; the overflow is DISCLOSED, never dropped (gotcha #43).
  // #1627 — A TWO-ROW CARD IS ONE QUESTION, SO IT IS ROUNDED ONCE. Each row
  // used to round on its own, and a venue's half-cent complement rounds both
  // halves up: "Will there be a run scored in the first inning? No 53% · Yes 48%"
  // (Phillies @ Braves, /events/15322407, served 0.525 / 0.475) and "Safety?
  // No 94% · Yes 7%" on the same night's NFL page. The pair contract (#2831)
  // prints 53 / 47, and leaves a pair outside the complement band on exactly
  // the two roundings it printed before. Atomic: both rows or neither.
  const pairPercents =
    item.outcomes.length === 2 ? renderedOutcomeRowPercents(item.outcomes.map((o) => o.prob)) : [];
  const pairRendered = pairPercents.length === 2 && pairPercents.every((p) => p !== null);
  const renderedFor = (index: number): number | null =>
    pairRendered ? pairPercents[index] : null;

  const shown = item.outcomes.slice(0, MAX_OUTCOMES_PER_CARD);
  const rest = item.outcomes.slice(MAX_OUTCOMES_PER_CARD);

  return (
    <div className="border border-surface-border rounded-lg p-3">
      <div className="flex items-center justify-between mb-2">
        <div className="font-medium text-sm">{item.title ?? item.name}</div>
        <div className="flex items-center gap-2">
          <PriceAgeMark observedAt={cardStamp} scope="card" />
          {voided && (
            <span
              className="text-xs font-semibold text-text-muted"
              data-testid="special-markets-void"
            >
              Void
            </span>
          )}
          {!voided && sourceCount > 1 && (
            <span className="text-[10px] font-semibold text-blue-600">{sourceCount}x</span>
          )}
        </div>
      </div>
      <div className="space-y-1.5">
        {shown.map((o, i) => (
          <OutcomeBar
            key={o.label}
            outcome={o}
            rank={i}
            settled={settled}
            showAge={live && !cardSpeaksForAll}
            voided={voided}
            rendered={renderedFor(i)}
          />
        ))}
      </div>
      {rest.length > 0 && (
        <details className="mt-1.5">
          <summary className="cursor-pointer select-none py-1 text-[11px] text-text-muted">
            {rest.length} more
          </summary>
          <div className="space-y-1.5 pt-1.5">
            {rest.map((o) => (
              <OutcomeBar
                key={o.label}
                outcome={o}
                rank={1}
                settled={settled}
                showAge={live && !cardSpeaksForAll}
                voided={voided}
              />
            ))}
          </div>
        </details>
      )}
    </div>
  );
}

export default function SpecialEventMarkets({
  compact = false,
  data,
  eventStatus,
  venueSettled = false,
  voided = false,
  completedSets,
  decidedSetsWinner,
  setsWon,
}: SpecialEventMarketsProps) {
  const section = useMemo(
    () =>
      buildMarketSection(data.other, {
        completedSets,
        decidedSetsWinner,
        setsWon,
        // #5181: our names for the two sides, so a bare venue matchup title
        // (`Vancouver vs Los Angeles G`) is re-titled with the same words the
        // hero uses one screen above it.
        homeTeam: data.home_team,
        awayTeam: data.away_team,
      }),
    [
      data.other,
      data.home_team,
      data.away_team,
      completedSets,
      decidedSetsWinner,
      setsWon,
    ],
  );

  // #2086. `eventStatus` has been DECLARED on this component's props and PASSED
  // by the event page since the section shipped — and destructured by nobody, so
  // every `other` row printed a live-looking chance on a game that had finished.
  // A grep for `eventStatus` here finds the declaration and the call site and
  // reads as handled; an optional prop that is never destructured is invisible
  // to tsc. Measured 2026-08-21: of 158 priced rows on 40 settled events, the
  // MODAL row sits in 0.40–0.60 — a coin-flip on a match that ended a week ago,
  // which reads far more plausibly than the 99% the issue was filed on.
  //
  // The predicate is `isSettledStatus`, not a local `=== "completed"` pair: the
  // page, `MarketMapSection` and `propDivergence` were already carrying three
  // spellings of "settled" between them, and this is the widest owned one.
  //
  // #8816: OR the page's venue-settled answer. `/events/15318588` (Vacherot v
  // Harris) is `suspended`, so `isSettledStatus` is false, while its header read
  // "Settled · Harris wins" over an Exact Match Score card still drawing live
  // bars (59 / 20 / 19 / 2%) from quotes three hours old.
  //
  // #9798: NOT when the venue voided it. A void's legs are all `is_winner=false`
  // at 0.5, and reading them as graded printed "Lost" on both players.
  const settled = !voided && (isSettledStatus(eventStatus) || venueSettled);

  /* #4970: IS THE EVENT LIVE — not merely "not finished".
     `!settled` is the wrong test and the measurement says so. On the slate of
     2026-09-12 the non-settled `other` rows were mostly SCHEDULED games, whose
     prices are legitimately a day old because nobody is trading them yet; every
     one of those cards would have carried a permanent age mark, which is the
     same noise this ship removed at row level arriving one level up.
     The news is a CONTRADICTION: the hero above these cards re-reads every 29
     seconds while the prices in them are forty minutes old. A pregame page's
     hero is not ticking, so there is nothing for a stale price to contradict.
     Expressed with the codebase's own triple — settled / live / pregame
     (`isPregameStatus`'s header) — rather than a fourth status vocabulary; a
     suspended or delayed game counts as live there, and should, because an
     eleven-hour-old price under a rain delay is exactly what a reader wants
     told. An UNKNOWN status lands on pregame and draws nothing, which is the
     safe end for the same reason it is there. */
  const live = !voided && !settled && !isPregameStatus(eventStatus);

  if (section.categories.length === 0) return null;

  if (compact) return <section className="bg-surface-card border border-surface-border rounded-xl p-4">
    <h3 className="text-lg font-semibold mb-3">More markets</h3>
    {settled && <p className="text-sm text-text-secondary mb-3">{SETTLED_SECTION_NOTE_NO_QUOTES}</p>}
    <MarketBrowser label="More markets" items={section.categories.flatMap(category => category.cards.map((item, index) => ({
      key: `${category.title}-${item.name}-${index}`,
      group: category.title,
      search: `${category.title} ${item.name} ${item.outcomes.map(outcome => outcome.label).join(" ")}`,
      content: <PropMiniCard item={item} settled={settled} live={live} voided={voided} />,
    })))} />
  </section>;


  return (
    <div>
      <div className="flex items-end justify-between mb-4">
        <div>
          <h3 className="text-lg font-semibold tracking-tight">Additional Markets</h3>
          {/* ── NOTICE 34 (#4167): THE SUBTITLE WAS THREE DIAGNOSTICS ──────────
              It read, in grey, under the heading:

                58 markets grouped by category · settled — any percentage is a
                last quote · 1 hidden (conflicting duplicate price)

              Alex, 2026-09-08 4:00pm PT, on exactly this class of text: "all the
              grey text is madness, and shouldn't be user-facing at all". The
              ruling names three shapes and bans all three from the page body,
              and this one line held one of each:

                * a COVERAGE COUNT   — "58 markets grouped by category"
                * a METHOD NOTE      — "any percentage is a last quote"
                * a LIMITATION       — "1 hidden (conflicting duplicate price)"

              The count and the limitation are gone. The reader can see how many
              cards there are by looking at them, and "1 hidden" explains an
              absence they cannot see and could not act on — the ruling's own
              remedy is to leave it out, not to narrate it.

              THE STATE WORD SURVIVES, AND IT IS THE ONE JUDGEMENT HERE.
              Notice 34 allows "at most one short caption", and bans method
              NOTES rather than state. `settled` on its own is state: it is what
              the section is, not how we computed it. Dropping it outright is
              the single move that could make a last quote on a finished game
              read as a live price, which is the harm #3752 was filed on — so
              the clause reduces to `SETTLED_SECTION_NOTE_NO_QUOTES`, a constant
              the codebase already models for the case where no row quotes.

              `settledSectionNote(quotedOutcomes)` is therefore no longer called
              from the web render. Both constants stay exported: `lib/settledQuote`
              is mirrored in Swift and `settledQuoteParity.test.ts` pins
              `SETTLED_QUOTE_SECTION_NOTE` against the app's own string. The app
              half of notice 34 is native's to make, not something to force by
              deleting a shared constant out from under it (#4167 records it). */}
          {settled && (
            <p
              className="text-sm text-text-muted mt-0.5"
              data-testid="special-markets-settled-note"
            >
              {SETTLED_SECTION_NOTE_NO_QUOTES}
            </p>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {section.categories.map((cat) => {
          const shownCards = cat.cards.slice(0, MAX_CARDS_PER_CATEGORY);
          const restCards = cat.cards.slice(MAX_CARDS_PER_CATEGORY);
          /* #4286. Compared against the exported constant rather than the
             literal `"Other Markets"`, so renaming the bucket cannot silently
             turn this suppression off and leave the duplication back on the
             page with no test failing. */
          const isLoneFallback =
            section.categories.length === 1 && cat.title === FALLBACK_CATEGORY;
          return (
            <div
              key={cat.title}
              className="bg-surface-card border border-surface-border rounded-xl shadow-sm p-4"
            >
              {/* ── #4286: THREE NAMES FOR ONE IDEA, IN FOUR LINES ──────────
                  A reader on a settled event met, before a single market:

                      Additional Markets      <- the section heading
                      settled
                      Other Markets           <- this card's title
                      additional markets      <- this card's subtitle

                  `Other Markets` is the FALLBACK bucket — "gap K11", the one
                  rows land in when no category pattern claims them — and this
                  module's own header records that on MLB it took 100% of rows
                  on 6 of 6 games. So it is very often the section's ONLY card,
                  and when it is, its title says the heading again and its
                  subtitle says it a third time.

                  Two suppressions, both about information rather than length:

                  * The subtitle is now `""` for the fallback (see
                    `categorizeMarketName`) and an empty subtitle draws nothing.
                    Every real category keeps its own — `scoring & flow`,
                    `statistical milestones` — because those say something the
                    title does not.
                  * The fallback's TITLE is dropped only when it is the
                    section's ONLY card. With a sibling beside it the title is
                    load-bearing — it is the one thing distinguishing the two —
                    so it stays, and the guard asserts that direction too.

                  🔴 NOT A NOTICE-34 CHANGE, and it must not be extended into
                  one. These are HEADINGS, not diagnostic prose: no coverage
                  count, no method note, no limitation. It sits one line under
                  #4167's notice-34 sweep and the temptation to treat it the
                  same way is obvious and wrong. */}
              {(!isLoneFallback || cat.subtitle) && (
                <div className="mb-3">
                  {!isLoneFallback && <div className="font-semibold">{cat.title}</div>}
                  {cat.subtitle && (
                    <div className="text-xs text-text-muted">{cat.subtitle}</div>
                  )}
                </div>
              )}
              <div className="space-y-3">
                {shownCards.map((item) => (
                  <PropMiniCard key={item.name} item={item} settled={settled} live={live} voided={voided} />
                ))}
                {restCards.length > 0 && (
                  <details>
                    <summary className="cursor-pointer select-none text-center text-[10px] text-text-muted py-1">
                      +{restCards.length} more
                    </summary>
                    <div className="space-y-3 pt-3">
                      {restCards.map((item) => (
                        <PropMiniCard key={item.name} item={item} settled={settled} live={live} voided={voided} />
                      ))}
                    </div>
                  </details>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
