"use client";

import Link from "next/link";
import { motion } from "@/components/motion";
import type { FuturesMarket, FuturesOutcome } from "@/lib/types";
import { formatProbability } from "@/lib/api";
import PersonalizedBadge from "./PersonalizedBadge";
import EntityImage from "./EntityImage";
import { isNonSportsCategory, isNumericLadder } from "@/lib/images";
// UX-P276 (#2710). Placed here rather than beside `leaderFirstSlice` at the end
// of the import block on purpose: PR #2836 (#2831, same lane, ungraded) adds its
// own import against that exact anchor, and two new lines sharing one context
// window is a textual conflict that would strand whichever of the two merges
// second. Nothing else about the position matters.
import { marketCategoryLabel } from "@/lib/marketCategoryLabel";
import { cn } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { fadeIn, staggerContainer, staggerItem } from "@/lib/animations";
import { outcomeDisplayNames } from "@/lib/outcomeLabels";
import { answerRung, inThresholdOrder, ladderSlice, leaderFirstSlice } from "@/lib/discover/leaderOrder";
import { renderedOutcomeRowPercents } from "@/lib/renderedPercent";
import { unlistedAhead } from "@/lib/searchMatchedOutcome";
import { renderedPricesAsOf } from "@/lib/futuresCardPriceAge";
import { AsOfStamp } from "@/components/AsOfStamp";
// #5552 — the SAME predicate `components/futures/OutcomeRow` uses, imported rather
// than restated. Its docstring records that restating `isResolved && is_winner === X`
// per branch is exactly how that surface drifted, so this card calls the one function
// instead of growing a private second copy of the rule.
import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";
import { isVoided, VOIDED_LABEL } from "@/lib/settledResultDisplay";
import { PinIcon } from "@/components/PinButton";
import { FirstTapActionNote, useFirstTapNote } from "@/components/FirstTapActionNote";
import { categoryKeyLabel } from "@/lib/sportCategories";
import { gamePropContextLine, spreadSideLabels, type GamePropGameRef } from "@/lib/gamePropCardContext";
import { relatedGameListingText } from "@/lib/relatedGameListing";
import { openFieldLegIsOut } from "@/lib/openFieldLegOut";
import { numericalScaleOrderIndices } from "@/lib/numericalScaleOrder";

interface FuturesCardProps {
  market: FuturesMarket;
  showSport?: boolean;
  isPinned?: boolean;
  onPinToggle?: (futuresId: number) => void;
  pinDisabled?: boolean;
  /** Whether this item was personalized by the feed */
  personalized?: boolean;
  /** Personalization multiplier */
  multiplier?: number;
  /** Personalization reason strings */
  personalizationReasons?: string[];
  /** #10263: games the page already holds (Search's Games list), so a game prop
   *  whose title names one team can print the matchup. Absent ⇒ the card still
   *  dates the prop, and names the matchup only when its own rows do. */
  games?: readonly GamePropGameRef[];
  /** #11493: an open field's venue-graded loser prints Out instead of its last
   *  price (`lib/openFieldLegOut`). Search opts in; absent ⇒ unchanged. */
  readsOpenFieldOuts?: boolean;
}

function formatSportName(sportKey: string | null, sportName: string | null): string {
  if (sportName) return sportName;
  if (!sportKey) return "Sports";
  return sportKey
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

// ---------------------------------------------------------------------------
// Category accent border — top border color based on market category
// ---------------------------------------------------------------------------
const CATEGORY_ACCENT: Record<string, string> = {
  politics: "border-t-blue-500/60",
  entertainment: "border-t-yellow-500/60",
  economics: "border-t-emerald-500/60",
  tech: "border-t-cyan-500/60",
};

function getCategoryAccent(category: string | null): string {
  if (!category) return "border-t-accent-futures/40";
  return CATEGORY_ACCENT[category.toLowerCase()] ?? "border-t-accent-futures/40";
}

// ---------------------------------------------------------------------------
// MovementIndicator — pulse animation on significant movements
// ---------------------------------------------------------------------------
function MovementIndicator({ change }: { change: number | null | undefined }) {
  if (change === null || change === undefined || change === 0 || !Number.isFinite(change)) return null;

  const isPositive = change > 0;
  const absChange = Math.abs(change * 100);
  // #8455 — a drift that prints as "0.0" is no movement to a reader, however
  // it is signed. `/search?q=superbowl` served -5.3e-05 on every Super Bowl
  // row and each drew a red "↓ 0.0%". Decided on the printed string, so the
  // arrow and its number can never disagree about whether anything moved.
  if (absChange.toFixed(1) === "0.0") return null;
  const isSignificant = absChange >= 2;

  return (
    <motion.span
      className={cn(
        "text-[11px] font-medium",
        isPositive ? "text-accent-live" : "text-accent-danger",
      )}
      {...(isSignificant ? {
        animate: { opacity: [1, 0.5, 1] },
        transition: { duration: 2, repeat: Infinity, ease: "easeInOut" },
      } : {})}
    >
      {isPositive ? "↑" : "↓"} {absChange.toFixed(1)}%
    </motion.span>
  );
}

export default function FuturesCard({
  market,
  showSport = true,
  isPinned = false,
  onPinToggle,
  pinDisabled = false,
  personalized,
  multiplier,
  personalizationReasons,
  games,
  readsOpenFieldOuts = false,
}: FuturesCardProps) {
  const pinNote = useFirstTapNote("pin");
  const outcomes = market.top_outcomes || market.outcomes || [];
  const isResolved = market.status === "resolved";
  // #12656 (175: A) — a pinned market the venue voided: the names, and the ruled
  // words once. No number, no bar, and no ✓ from a grader of our own.
  const voided = isResolved && outcomes.length > 0 && outcomes.every(isVoided);
  // #6018: the footer pip's subject. Derived off the same row pick as `outcomes`
  // above, so the age covers exactly what is drawn beneath it.
  const pricesAsOf = renderedPricesAsOf(market);
  // #2662: some markets name every outcome with this market's own full title plus a
  // suffix, so the rows read identically once truncated. Evaluate the all-or-nothing
  // predicate over the WHOLE shipped set, not the sliced five — a market whose first
  // five happen to be prefixed must not be stripped on the strength of a sample.
  // #10263: a two-sided spread labels each row with its own line — `Atlanta Braves
  // +2.5` under `Spread: Los Angeles Dodgers (-2.5)` — so the leader no longer reads
  // as contradicting the title. Any other shape keeps the #2662 labels.
  const outcomeLabels =
    spreadSideLabels(market.name, outcomes.map((o) => o.name)) ??
    outcomeDisplayNames(market.name, outcomes.map((o) => o.name));
  // #10263: which game a game prop is about — matchup and kickoff, or null.
  const gameContext = gamePropContextLine(market, games);
  // #2789: the rows below carry `rank={index + 1}` and a highlighted leader, so the
  // array must be leader-first BEFORE it is truncated — `/api/futures/grouped-feed`
  // shipped an unordered five and this card stamped ranks on it. Pair each outcome
  // with its #2662 label FIRST: `outcomeLabels` is positional over the unsorted
  // array, so sorting without re-pairing hands row i's label to a different entrant.
  const labelled = outcomes.map((outcome, index) => ({
    outcome,
    displayName: outcomeLabels[index],
    probability: outcome.probability,
  }));
  const listed = labelled.filter(({ outcome, probability }) =>
    isResolved || probability != null || (readsOpenFieldOuts && openFieldLegIsOut(market, outcome)),
  );
  // #2831: a market with exactly two outcomes prints BOTH sides of one question,
  // and rounding them independently makes `0.925/0.075` read "93% / 8%". Decide
  // the pair once. Keyed over the WHOLE shipped set rather than the sliced five,
  // for the same reason `outcomeLabels` is: two rows out of a longer field are
  // not a duel, and `slice` must not be able to manufacture one.
  // #14071: a whole percent the server sent wins, as on the market's own page.
  const rowPercents = renderedOutcomeRowPercents(outcomes.map((o) => o.probability));
  const renderedById = new Map(outcomes.map((o, i) => [o.id, o.rendered_percent ?? rowPercents[i] ?? null]));
  // #4416: the rank badge below is swapped for a Wikipedia avatar on the eight
  // non-sports categories, on the premise that a non-sports outcome names an
  // entity. It fails for every threshold ladder — Fed rates, index closes, seat
  // counts, temperatures — where the avatar can only reach its initials fallback
  // and prints the first character of a number. Decided over the WHOLE shipped
  // set for the same reason `outcomeLabels` is: a ladder is only recognisable
  // from its siblings, and the sliced five must not be able to manufacture one.
  const scaleLadder =
    numericalScaleOrderIndices(outcomes, { marketType: market.market_type }) !== null;
  const numericLadder = scaleLadder || isNumericLadder(outcomes.map((o) => o.name));
  // #8834 + Direction 228 (#12885): any numeric ladder, range, count, rate, or
  // signed bps market lists its kept rows in ascending numerical order (keeping
  // the leader via `leaderFirstSlice`, #1526), never by probability.
  const servedLadder = inThresholdOrder(outcomes.map((o) => o.name));
  const leaderCut = leaderFirstSlice(listed, 5);
  const scaleIdx = scaleLadder
    ? numericalScaleOrderIndices(
        leaderCut.map((r) => ({ name: r.outcome.name })),
        { marketType: market.market_type },
      )
    : null;
  const topOutcomes = scaleIdx
    ? scaleIdx.map((i) => leaderCut[i])
    : servedLadder
      ? ladderSlice(listed, 5)
      : leaderCut;
  const highlighted = scaleLadder || servedLadder ? answerRung(topOutcomes) : topOutcomes[0];
  // UX-P276 (#2710). Resolved once here rather than in the chip so the chip's
  // truthiness gate and the text it renders are the same value — a chip that
  // tests `market.category` and prints a derived label can render an empty pill.
  // #5516 — the tier is passed because it is the only field that can contradict
  // `category`; the helper owns the rule, this call site must not re-derive it.
  const categoryLabel = marketCategoryLabel(market.category, market.market_tier);
  // #10298: Polymarket's listing for a game that is on this results page prints
  // what it holds in place of its rows: its team-win leg's price disagreed with
  // the game card beside it. No rows drawn, so no price age either.
  const listing = relatedGameListingText(market.related_game_listing);

  const handlePinClick = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if ((!pinDisabled || isPinned) && onPinToggle) {
      if (!isPinned) pinNote.trigger();
      onPinToggle(market.id);
    }
  };

  return (
    <Link href={`/futures/${market.id}`} className="h-full" aria-label={`${market.name}${isResolved ? " - Resolved" : ""}`}>
      <motion.div
        variants={fadeIn}
        initial="hidden"
        animate="visible"
      >
        <Card
          className={cn(
            "h-full flex flex-col p-3 sm:p-4 transition-all cursor-pointer group/card",
            "bg-surface-card border-surface-border border-t-2",
            "hover:bg-surface-elevated hover:shadow-card-hover hover:scale-[1.005] hover:border-surface-elevated",
            getCategoryAccent(market.llm_sport_category),
            isResolved && "opacity-70 hover:opacity-100 hover:scale-100",
          )}
        >
          {/* Header */}
          <div className="flex justify-between items-start gap-2 mb-2">
            <div className="flex items-center gap-1.5 flex-wrap flex-1 min-w-0">
              {showSport && (
                <span className="text-micro-xs text-text-muted uppercase tracking-widest truncate">
                  {/* #8290 — the key goes through the category map, never raw. */}
                  {categoryKeyLabel(market.llm_sport_category) || formatSportName(market.sport, market.sport_name)}
                </span>
              )}
              {/* UX-P276 (#2710): the chip says "Game Props", never `game_prop`.
                  This printed `FuturesMarket.category` straight through, so the
                  reader got the column value beside the sport name — measured on
                  the live /sports strip, 16 of 20 rendered cards. The helper's
                  title-case fallback is what makes an unknown future category
                  unable to arrive here raw. */}
              {categoryLabel && (
                <span className="text-[10px] bg-accent-futures/15 text-accent-futures px-1.5 py-0.5 rounded">
                  {categoryLabel}
                </span>
              )}
              {market.source_count && market.source_count > 1 && (
                <span className="text-[10px] bg-blue-500/15 text-blue-400 px-1.5 py-0.5 rounded font-medium">
                  {market.source_count} sources
                </span>
              )}
              <PersonalizedBadge
                personalized={personalized}
                multiplier={multiplier}
                personalizationReasons={personalizationReasons}
              />
            </div>

            <div className="flex items-center gap-1.5 flex-shrink-0">
              {isResolved && (
                <span className="text-micro-xs text-text-muted uppercase">Resolved</span>
              )}
              {/* #10263: a two-way question has nothing to count — a bare "2" in the
                  corner of a spread card read as noise, never as information. */}
              {market.outcome_count > 2 && !listing && (
                <span className="text-micro text-text-muted">
                  {market.outcome_count}
                </span>
              )}
              {onPinToggle && (
                <span className="relative inline-flex shrink-0">
                  <button
                    onClick={handlePinClick}
                    disabled={pinDisabled && !isPinned}
                    className={cn(
                      "p-1 rounded transition-all",
                      isPinned
                        ? 'text-accent-warning'
                        : 'text-text-muted/30 hover:text-text-muted group-hover/card:text-text-muted/50',
                      pinDisabled && !isPinned && 'cursor-not-allowed opacity-30',
                    )}
                    title={isPinned ? 'Unpin' : pinDisabled ? 'Max 6 pins' : 'Pin'}
                    aria-label={isPinned ? 'Unpin market' : 'Pin market'}
                  >
                    <PinIcon filled={isPinned} className="w-3.5 h-3.5" />
                  </button>
                  <FirstTapActionNote
                    kind="pin"
                    visible={pinNote.visible}
                    fading={pinNote.fading}
                    placement="below-right"
                  />
                </span>
              )}
            </div>
          </div>

          {/* Market Name */}
          <h3 className={cn("text-sm font-medium text-text-primary line-clamp-2 leading-snug", gameContext ? "mb-0.5" : "mb-3")}>
            {market.name}
          </h3>
          {gameContext && (
            <p className="text-micro text-text-muted mb-3 truncate" data-game-prop-context>
              {gameContext}
            </p>
          )}

          {listing ? (
            <p className="flex items-center justify-between gap-2 flex-grow text-sm text-text-secondary" data-related-listing-link>
              <span className="min-w-0 truncate">{listing}</span>
              <span aria-hidden className="flex-shrink-0">›</span>
            </p>
          ) : voided ? (
            <div className="flex-grow space-y-2" data-testid="futures-card-voided">
              {topOutcomes.map((row) => (
                <p key={row.outcome.id} className="truncate text-sm text-text-secondary">
                  {row.displayName}
                </p>
              ))}
              <p className="text-xs font-medium text-text-primary">{VOIDED_LABEL}</p>
            </div>
          ) : (
          /* Top Outcomes — staggered entrance */
          <motion.div
            className="space-y-2 flex-grow"
            variants={staggerContainer}
            initial="hidden"
            animate="visible"
          >
            {topOutcomes.map((row, index) => (
              <motion.div key={row.outcome.id} variants={staggerItem}>
                <OutcomeRow
                  outcome={row.outcome}
                  rank={boardRank(row.outcome, index, market)}
                  isLeader={row === highlighted}
                  isResolved={isResolved}
                  marketCategory={market.llm_sport_category}
                  displayName={row.displayName}
                  rendered={renderedById.get(row.outcome.id) ?? null}
                  numericLadder={numericLadder}
                  out={readsOpenFieldOuts && openFieldLegIsOut(market, row.outcome)}
                />
              </motion.div>
            ))}

            {outcomes.length === 0 && (
              <div className="text-sm text-text-muted text-center py-4">
                {market.no_recent_probability ? "No recent probability" : "No outcomes available"}
              </div>
            )}
          </motion.div>
          )}

          {/* Footer */}
          <div className="mt-2.5 pt-2 border-t border-surface-border/50 flex justify-between items-center">
            <div className="text-micro text-text-muted">
              {/* D1 (blend-only): show the source-agnostic blend count when we
                  have multiple sources; NEVER the provider name. A single source
                  renders nothing — users see one clean number, not "Kalshi". */}
              {market.source_count && market.source_count > 1 ? (
                <span className="bg-accent-futures/10 text-accent-futures px-1.5 py-0.5 rounded font-medium">
                  {market.source_count} sources
                </span>
              ) : null}
            </div>
            {/* #6018: the age of the PRICES drawn above, never the moment the
                market ROW was touched. `market.updated_at` is what this printed
                until now, and it was measured wrong in both directions on one
                screenshot — see `lib/futuresCardPriceAge`. `null` renders
                nothing: an empty corner claims nothing, the old pip claimed
                something false. */}
            {pricesAsOf && !listing && (
              <AsOfStamp iso={pricesAsOf} className="text-micro text-text-muted" />
            )}
          </div>
        </Card>
      </motion.div>
    </Link>
  );
}

/** The badge digit for a row: its place on the board.
 *
 *  #8863 — the row index IS that place for every row but one. Search pins the
 *  outcome that answered the reader's query into the last row when the price
 *  cut left it out (#8842), so on `?q=ohtani` Ohtani sits in row 5 while being
 *  ninth on the board. `index + 1` badged him "5", which reads as fifth. The
 *  server counts his real place and serves it as `matched_rank`; the row stays
 *  last (it is below the cut by construction, so the leader-first sort cannot
 *  lift it), only the digit changes.
 *
 *  #14073 — and when a live price patch can no longer know that place, it sets
 *  `matched_rank` to null and the row prints no digit at all. Its index is not a
 *  fallback: once its price has moved, the pinned row can sit third in the list
 *  while the row under it is badged "4" from its own index, and the served "4"
 *  left on the pinned row made two fourth places on one card. */
function boardRank(outcome: FuturesOutcome, index: number, market: FuturesMarket): number | null {
  // #14073: an option has moved to a price the live book was not sent (one the
  // card does not list, or a row here still showing the price it left with).
  // It may stand above or below any of these rows, so none of them states a place.
  if (market.live_place_unknown) return null;
  if (outcome.query_match && outcome.matched_rank === null) return null;
  if (outcome.query_match && typeof outcome.matched_rank === "number" && outcome.matched_rank >= 1) {
    return outcome.matched_rank;
  }
  // #14073: a Search card's live price book can hold an option the card does not
  // list. Priced above this row, it is one more option ahead of it: the rows are
  // never swapped for it, so the index alone would badge this row a place too
  // high (and beside the named option's recounted place, the same place twice).
  const price = outcome.probability;
  return index + 1 + (typeof price === "number" ? unlistedAhead(market, price) : 0);
}

function OutcomeRow({
  outcome,
  rank,
  isLeader,
  isResolved,
  marketCategory,
  displayName,
  rendered,
  numericLadder,
  out,
}: {
  outcome: FuturesOutcome;
  /** The row's place on the board, or null to print none (`boardRank`). */
  rank: number | null;
  isLeader: boolean;
  isResolved: boolean;
  marketCategory?: string | null;
  /** The label to render (#2662). Required — the caller owns the strip decision,
   *  because it needs the whole outcome set to make it. Defaulting this would let a
   *  future call site silently render the un-stripped name with every test green. */
  displayName: string;
  /** The card-level integer for this row, or null for "no override" (#2831).
   *  Required for the same reason `displayName` is: the pair decision needs the
   *  whole outcome set, so only the caller can make it. A default of `null` would
   *  compile at the next call site and silently print 101 again with every test
   *  green — which is exactly how this row came to round independently. */
  rendered: number | null;
  /** Whether this market's outcomes are a numeric ladder rather than a field of
   *  entities (#4416). Required for the same reason `displayName` and `rendered`
   *  are: a rung is only recognisable from its siblings, so only the caller — which
   *  holds the whole outcome set — can decide it. A default of `false` would
   *  compile at the next call site and silently print a row of digit-initials
   *  where the rank belongs, with every test green. */
  numericLadder: boolean;
  /** #11493: the caller's `openFieldLegIsOut` answer for this row. Required for
   *  the same reason `rendered` is: only the caller knows the market's shape. */
  out: boolean;
}) {
  const movement = outcome.movement ?? outcome.probability_change_24h;
  const prob = outcome.probability ?? 0;

  // #5552 / #5457 — `is_winner` is `boolean NULL DEFAULT false`, so on a RESOLVED
  // market `is_winner === false` answers two different questions with one bit: "a
  // grader called this a loser" and "nobody has ever been here". Measured on
  // production 2026-09-12: **609,703 legs across 283,030 resolved markets** carry
  // `(is_winner false, resolution_source null)` — every one of them printed a
  // confident `Lost` at 0% width from the four branches below.
  //
  // `outcomeRowVerdict` is the discriminator that already ships on the sibling
  // surface: a row with no `resolution_source` was not graded, whatever `is_winner`
  // says, and it says nothing. Computed ONCE here rather than per branch, so the bar
  // cannot be dimmed as a loss while the cell declines to call it one.
  //
  // Note the `=== null` fence inside it is load-bearing for THIS card specifically.
  // `resolution_source` is serialised by `/api/futures/{id}` and not by the feed or
  // grouped-feed payloads, so:
  //   * `/my-stuff` and `/preferences` (`fetchFuturesByIds` → `fetchFuturesMarket`,
  //     `lib/api.ts:978`) carry the field ⇒ the guard bites, which is precisely the
  //     reachable population #5552 was filed on (a reader pins a market, it later
  //     resolves, nobody grades it);
  //   * `/discover`, `/search`, `/hub` and `DiscoverCard` serve it ABSENT, and absent
  //     means "this payload cannot say" ⇒ unchanged behaviour, not a blackout.
  // That asymmetry is the intended outcome, not a gap.
  //
  // The `✓` chip below is deliberately NOT routed through this: it reads the TRUE
  // arm, and `(is_winner true, resolution_source null)` is **0 rows** site-wide
  // (measured same session), so it tells no lie. Gating it would instead delete the
  // chip from the 3,885 graded legs sitting on markets still `open` — a different
  // question ("may an open market show a winner tick?") that is not this ship's.
  const graded = outcomeRowVerdict(outcome, isResolved);
  // #11493: an open field's knocked-out leg draws like a loss and reads "Out",
  // the championship grid's word for the same club. A verdict always wins.
  const verdict = graded ?? (out ? "out" : null);

  // Determine entity image type
  const isNonSports = isNonSportsCategory(marketCategory ?? null);

  return (
    <div className="flex items-center gap-2">
      {/* Rank or Entity Image */}
      {isNonSports && !numericLadder ? (
        // Deliberately the RAW name, not `displayName` (#2662): this is a Wikipedia
        // entity lookup, not a label, and a stripped suffix like "Set 1 Winner" is not
        // a better query than the full title. Provably a no-op for the strip
        // population anyway — all 375 of those markets carry a sports
        // `llm_sport_category` (372 table_tennis, 2 tennis, 1 cricket), so
        // `isNonSportsCategory` is false and this branch never renders for them.
        //
        // #4416: the category gate alone was the whole membership rule, and it
        // assumed non-sports ⇒ entity. `numericLadder` is the other half — a
        // threshold rung reaches nothing but this component's initials fallback,
        // so it takes the rank instead and the column can count again.
        <EntityImage type="wikipedia" name={outcome.name} size={20} className="flex-shrink-0" />
      ) : (
        <span className={cn(
          "w-5 h-5 flex items-center justify-center text-[10px] rounded flex-shrink-0",
          isLeader
            ? "bg-accent-warning/15 text-accent-warning font-bold"
            : "text-text-muted",
        )}>
          {rank}
        </span>
      )}

      {/* Name + mini bar */}
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2">
          <span
            data-outcome-label
            className={cn(
              "text-sm truncate",
              isLeader ? "font-medium text-text-primary" : "text-text-secondary",
            )}
          >
            {displayName}
          </span>
          {outcome.is_winner && (
            <span className="text-[10px] bg-accent-live/15 text-accent-live px-1 py-0.5 rounded flex-shrink-0">
              ✓
            </span>
          )}
        </div>
        {/* Mini probability bar */}
        {/* #2831: the same integer the digits print, so a screen-reader user and a
            sighted one are never told two different numbers about one row. The bar
            WIDTH deliberately still comes off the raw probability below — only the
            rounding was at fault, and the geometry must not move. */}
        <div className="h-1 rounded-full bg-surface-border mt-1 overflow-hidden" role="progressbar" aria-valuenow={rendered ?? Math.round(prob * 100)} aria-valuemin={0} aria-valuemax={100} aria-label={`${displayName} probability`}>
          <motion.div
            className="h-full rounded-full"
            style={{
              backgroundColor: verdict === "won"
                ? "var(--accent-live, #10b981)"
                : verdict === "lost" || verdict === "out"
                ? "var(--text-muted)"
                : isLeader ? "var(--accent-futures)" : "var(--text-muted)",
              opacity: verdict === "lost" || verdict === "out" ? 0.15
                : isLeader ? 0.7 : 0.3,
            }}
            animate={{
              width: verdict === "won"
                ? "100%"
                : verdict === "lost" || verdict === "out"
                ? "0%"
                : `${Math.min(prob * 100, 100)}%`,
            }}
            transition={{ duration: 0.5, ease: [0.25, 0.1, 0.25, 1] }}
          />
        </div>
      </div>

      {/* Probability + movement */}
      <div className="flex items-center gap-1.5 flex-shrink-0">
        {verdict === "won" ? (
          <span className="font-mono text-sm tabular-nums font-bold text-emerald-600">
            Won
          </span>
        ) : verdict === "lost" ? (
          <span className="font-mono text-sm tabular-nums text-text-muted">
            Lost
          </span>
        ) : verdict === "out" ? (
          <span className="font-mono text-sm tabular-nums text-text-muted" data-open-field-out>
            Out
          </span>
        ) : (
          <>
            <MovementIndicator change={movement} />
            <span className={cn(
              "font-mono text-sm tabular-nums",
              isLeader ? "font-bold text-text-primary" : "text-text-muted",
            )}>
              {formatProbability(outcome.probability, { rendered })}
            </span>
          </>
        )}
      </div>
    </div>
  );
}

/* #7165 — the local `PinIcon` is gone; this card imports the shared one. Its
   unpinned state drew a goblet, not a hollow pushpin, and three byte-identical
   copies of it is why one wrong icon shipped on four surfaces. */
