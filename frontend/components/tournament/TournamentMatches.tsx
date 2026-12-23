"use client";

import React from "react";

import EventCardShell from "@/components/EventCardShell";
import LiquidityMark from "@/components/LiquidityMark";
import { FreshnessDot } from "@/components/FreshnessDot";
import { formatLinescore } from "@/lib/linescore";
import PlayerAvatar from "./PlayerAvatar";
import ShowMore, { COLLAPSED_LIST_COUNT } from "./ShowMore";
import {
  defaultMatchRound,
  liveMatchLabel,
  matchEventHref,
  matchRoundPills,
  matchesInRound,
  showsDisagreement,
  titleChipDescription,
  titleChipLabel,
  type MatchListEntry,
  type MatchListSide,
  type MatchRoundKey,
} from "@/lib/matchList";
import { BOOKS_SOURCE } from "@/lib/prematchReading";
import { renderedDuelMovePoints, renderedDuelPercents } from "@/lib/renderedPercent";
import { matchupEventHref, type MatchupEventIds } from "@/lib/tournamentEventLink";
import {
  dayHeading,
  formatMovePoints,
  localDayKey,
  placeholderDayKey,
  slateEmptyState,
  type SlateEmptyState,
  type SlateNotice,
} from "@/lib/slate";
import { formatOpenPercent } from "@/lib/probabilityDisplay";

/**
 * THE MATCH LIST — the Tournament tab's spine (UX-P138, Alex's ruling 4).
 *
 * Supersedes `TournamentSlate`. Same job, one level up: the slate was "today's
 * matches", this is **the tournament's matches**, organised by round, with the
 * qualifying feed and the main draw in one list because they were always one
 * list. See `lib/matchList.ts` for the join and for why the two tabs stopped
 * each having their own.
 *
 * FOUR RULINGS LAND ON THIS COMPONENT, and they pull against each other, which
 * is the interesting part:
 *
 * 1. **MATCH ODDS EVERYWHERE A MATCH SHOWS** — standing rule. And the
 *    nothing-played view carries BOTH the match number and the title number.
 *    That is two numbers per player, four per card, on a 390px phone.
 *
 * 6. **KILL THE REDUNDANCY** — "probability + movement delta + a sentence
 *    restating both is three renderings of one fact."
 *
 * Ruling 1 adds density and ruling 6 removes it, and Alex named the tension
 * himself: "the density problem is yours to solve ... without it being too
 * busy". The resolution this component commits to, so it can be argued with:
 *
 *   - **One number is big.** The match probability, 17px, tabular, right-
 *     aligned. It is the answer to the question the row is about.
 *   - **The title chance is a chip, and the chip says what it is.** `22%
 *     title`, 10px, muted, inline after the name. Self-labelling is not
 *     decoration here: UX-P137's whole ruling 2 was Alex unable to tell what a
 *     bare percentage on this page meant, and the answer was the title
 *     probability printed beside the opponent a player was about to play. A
 *     chip reading `22%` would rebuild that confusion in a smaller font.
 *   - **The delta stays, the sentence goes.** `−4` beside the number is the
 *     movement; the sentence that used to restate both is deleted at the
 *     source (see `lib/slate.ts`).
 *   - **The row gets one line of metadata, not three.** Time, draw, age.
 *
 * 7. **Where to watch moves to the DETAIL view** — Alex's clarification,
 *    overruling UX-P137's per-row placement. UX-P154 kept the ruling and moved
 *    the view: the detail view is the EVENT PAGE now, so the channel renders in
 *    `TournamentExtensions` and this list carries no broadcast at all. It did
 *    not come back onto the row; the row got shorter, not busier.
 *
 * ═══ AND THE STRUCTURE ITSELF (UX-P154, Alex's item 2) ═══
 *
 * *"it kinda feels like we're reinventing the event card inside the tournament
 * product"*. The accordion, the link row and the bespoke bordered container are
 * gone; each row is `EventCardShell` — the same component `EventCard` renders —
 * and the whole card routes to `/events/{id}`. See `MatchRow` for what moved
 * where, and `EventCardShell` for why this is the shell rather than `EventCard`
 * itself.
 *
 * 2. **A decided match shows the SCORE with the outcome.** The seam is here
 *    and rendered. It is empty on real data and will be until a result feed
 *    exists — see `SlateMatch.score`, which says so at length rather than
 *    letting the blank be discovered.
 */

/** The column header. Every number on this page names its own question. */
export const MATCH_COLUMN_LABEL = "To win this match";

function TitleChip({ side }: { side: MatchListSide }) {
  const label = titleChipLabel(side.titleChance);
  if (label === null) return null;
  return (
    <span
      className="ml-1.5 shrink-0 rounded bg-surface-border/50 px-1 py-px text-[10px] font-semibold tabular-nums text-text-muted"
      data-testid="match-title-chip"
      data-entity={side.entityKey ?? undefined}
      title={titleChipDescription(side.displayName, side.titleChance as number)}
    >
      <span className="sr-only">
        {titleChipDescription(side.displayName, side.titleChance as number)}.{" "}
      </span>
      <span aria-hidden="true">{label}</span>
    </span>
  );
}

/** Won / Out — a font weight is not a result (UX-P137, ruling 3). */
function OutcomeChip({ won }: { won: boolean }) {
  return (
    <span
      className={`shrink-0 rounded px-1.5 py-px text-[10px] font-bold uppercase tracking-[0.04em] ${
        won ? "bg-accent-live/15 text-accent-live" : "bg-surface-border/60 text-text-muted"
      }`}
      data-testid="match-outcome"
      data-outcome={won ? "won" : "out"}
    >
      {won ? "Won" : "Out"}
    </span>
  );
}

/**
 * ═══ THE TWO NUMBERS ON A MATCH CARD ARE ONE ANSWER (#2452) ═══
 *
 * Alex, adding up two numbers on the live page: `Berrettini 78% + Wawrinka 23%`
 * = **101**, on a page whose whole promise is honest probability. Four cards on
 * his screen, two of them wrong, and nothing about the page explained which.
 *
 * It is the exact defect #2060 and UX-P114 already fixed twice elsewhere. A
 * tennis match quote is a complement pair by construction — the two sides sum
 * to 1.0 to six places in the served payload — and rounding each side
 * independently with half-up sends BOTH up whenever `p * 100` lands on `.5`.
 * It never prints 99; it prints 101 or it prints right.
 *
 * MEASURED against the live `/api/tournaments/us-open` payload on 2026-09-01,
 * before this change: **12 of the 30 match cards in the list printed 101** —
 * `0.275/0.725`, `0.075/0.925`, `0.505/0.495`, `0.965/0.035` and eight more,
 * every one of them an exact-1.0 pair on a half-cent grid. Two fifths of the
 * list. Not an edge case; the common case.
 *
 * The fix is not new arithmetic. `renderedDuelPercents` is the product's
 * standing answer to this question — contract-backed across web, server and
 * Swift (`contracts/rendered_percent.json`), used by the Discover card, the
 * event hero, the feed card and the results list. This list was simply the one
 * surface still calling a bare per-side `Math.round`. It rounds the FAVOURITE
 * once and derives the underdog as `100 −` that, so the pair cannot sum to
 * anything but 100, and a pair that is genuinely NOT complementary (outside
 * [0.99, 1.01]) is left alone rather than normalized into a fiction.
 *
 * The percents are therefore computed once per ROW, in `MatchRow`, and handed
 * down. They cannot be computed in `SideLine`: a side alone does not know its
 * opponent, and that missing knowledge is the entire bug.
 */
function SideLine({
  side,
  entry,
  favourite,
  percent,
  movePoints,
}: {
  side: MatchListSide;
  entry: MatchListEntry;
  favourite: boolean;
  /** This side's whole percent, rounded WITH its opponent. `null` when unpriced. */
  percent: number | null;
  /**
   * This side's move IN PRINTED POINTS — `percent` minus the same side's
   * printed opening (#2951). Computed in `MatchRow` for the same reason
   * `percent` is: a side alone knows neither its opponent nor, therefore, what
   * either end of its own move rounds to.
   */
  movePoints: number | null;
}) {
  if (side.placeholder !== "none") {
    // NEVER a bare em-dash (UX-P137, ruling 3). A round-one hole is a register
    // gap and a later hole is an unplayed feeder; they are different facts and
    // they get different sentences.
    return (
      <div
        className="flex items-center py-1 text-[13px] italic text-text-muted"
        data-testid="match-side-empty"
        data-placeholder={side.placeholder}
      >
        {side.displayName}
      </div>
    );
  }

  // THE BADGE IS THE DIFFERENCE OF THE TWO PRINTED LEVELS (#2951), not a third
  // rounding of the raw delta. `formatMove(side.move)` printed `+1` between two
  // numbers that both read 63%. A sub-point move now shows no badge rather than
  // a badge the row's own arithmetic contradicts.
  const move = movePoints === null || movePoints === 0 ? "" : formatMovePoints(movePoints);
  // THE COLOUR FOLLOWS THE SIGN THAT IS PRINTED, not the raw move. Reading
  // `moveDirection(side.move)` here would let a row draw `+1` in the red used
  // for a fall: the raw delta can sit inside that function's 0.3pt dead band
  // while the two printed levels still differ by a whole point, and "flat" is
  // not "up", so the ternary below would take its else branch.
  const direction = (movePoints ?? 0) > 0 ? "up" : "down";

  return (
    <div
      className={`flex items-baseline justify-between gap-2 py-0.5 ${
        entry.decided && !side.isWinner ? "text-text-muted" : ""
      }`}
      data-testid="match-side"
      data-entity={side.entityKey ?? undefined}
      data-favourite={favourite ? "true" : "false"}
      data-won={side.isWinner ? "true" : "false"}
    >
      <span className="flex min-w-0 items-baseline">
        {/* RULING 8. `self-center` because the row is a baseline flex — a
            26px circle on a text baseline sits a third of its height below
            the line and reads as a bullet, not a portrait. */}
        <PlayerAvatar
          name={side.displayName}
          image={side.image}
          size={26}
          dim={entry.decided && !side.isWinner}
        />
        <span
          className={`ml-2 min-w-0 self-center truncate text-[15px] ${
            favourite || side.isWinner
              ? "font-semibold text-text-primary"
              : "font-normal text-text-secondary"
          }`}
        >
          {side.displayName}
        </span>
        {side.seed !== null && (
          <span className="ml-1.5 shrink-0 text-xs font-normal text-text-muted">
            [{side.seed}]
          </span>
        )}
        {/* RULING 1's secondary. Muted, small, and it says the word "title". */}
        <TitleChip side={side} />
      </span>

      <span className="flex shrink-0 items-baseline gap-2">
        {entry.decided && <OutcomeChip won={side.isWinner} />}
        {/* NO EM-DASH ON AN UNPRICED ROW (UX-P142). Two "—" in the number
            column, once per side, on 96 rows, is the em-dash UX-P137's ruling
            3 deleted: it says "we have nothing" where the truth is "nobody has
            opened a book on a match four days out". The row's own metadata
            line already says `No market yet`, once, in words. */}
        {move !== "" && !entry.decided && (
          <span
            className={`text-[11px] tabular-nums ${
              !entry.isLive
                ? "text-text-muted"
                : direction === "up"
                  ? "text-accent-live"
                  : "text-accent-danger"
            }`}
            data-testid="match-move"
          >
            {move}
          </span>
        )}
        {/* UX-P157. Before the number and inside the same baseline run, so it
            qualifies THIS side rather than the row: on a match the two sides
            are two venue rows and the underdog's is routinely the thin one.
            Decorative — the whole match card is a link (Alex's UX-P154 item 2)
            and a focusable control inside it would put a second tab stop in
            front of every fixture. The `title` still answers a mouse, and the
            row's own detail note carries the sentence for everyone else. */}
        {entry.priced && (
          <LiquidityMark
            facts={{
              liquidity: side.liquidity,
              liquidity_reasons: side.liquidity_reasons,
            }}
            observedAt={side.observedAt}
            size="sm"
            decorative
          />
        )}
        {entry.priced && (
          <span
            className={`text-[17px] font-bold tabular-nums tracking-tight ${
              entry.isLive && !entry.decided ? "text-text-primary" : "text-text-secondary"
            }`}
            data-testid="match-probability"
            data-percent={percent ?? undefined}
            /* The rung, for anyone measuring — see the block below. `undefined`
               and not `null` on a prediction-market row, so the attribute is
               absent rather than present-and-empty: a census counting
               `[data-price-source]` must count the books rows only. */
            data-price-source={entry.priceMarker ? BOOKS_SOURCE : undefined}
          >
            {percent === null ? "—" : entry.decided ? `${percent}%` : formatOpenPercent(percent, percent)}
          </span>
        )}
        {/* WHERE THIS NUMBER CAME FROM (#3729), NOW SAID THE WAY THE REST OF
            THE SITE SAYS IT — #4125 item 2.

            This used to print `entry.priceMarker` — the literal word
            `sportsbooks`, 9px uppercase — beside the percentage, deliberately
            matching the finished list's marker one section down so that "one
            page may not caveat it in two vocabularies". That reasoning is
            still right, which is exactly why this moves with it: the finished
            list dropped its visible marker under Alex's *"Keep the design
            consistent with event cards elsewhere"*, so leaving this one would
            re-create the two-vocabulary page the old comment warned about,
            pointing the other way.

            #3729's concern was a screen reader getting the number with no
            caveat, and the old comment was right that this card — unlike the
            results row — speaks no clause of its own, which is why its marker
            was deliberately NOT `aria-hidden`. So the honest answer is parity,
            not a replacement sentence: every reader of this card now gets the
            same thing, the number, and no one is told a venue. Adding an
            sr-only clause instead would have handed one class of reader a
            caveat the page has decided not to make.

            ⚠️ AND `PREMATCH_SAID` WOULD HAVE BEEN THE WRONG SENTENCE TO ADD.
            It reads "Pre-match probability:", which is what the FINISHED row's
            number is. This card's number is the CURRENT price on a fixture
            that has not been played — live on an in-progress match. Borrowing
            the results row's clause because the two markers looked alike would
            have put a pre-match claim on a live figure.

            The rung is not lost, it stops being *prose*: `data-price-source`
            carries it for every guard and census that reads this list, the
            same attribute and the same `books` rung id the results row has
            used since CERT-812. */}
      </span>
    </div>
  );
}

/**
 * ═══ THE WHOLE CARD IS THE TARGET (UX-P154, Alex's item 2) ═══
 *
 * Alex, reviewing the UX-P152 artifact's panel 4 (2026-08-28, relayed through
 * the UX-P154 runner directive):
 *
 *   *"it kinda feels like we're reinventing the event card inside the
 *   tournament product"* — and the instruction: **no "See more on this match"
 *   link row; the whole match card is clickable, exactly like every other card
 *   in the product; the tournament list uses THE standard event-card
 *   component.**
 *
 * So three things went, and they went together because they were one mistake:
 *
 *   - **the link row.** `See more on this match` was a link INSIDE a card, in a
 *     product where a card IS a link. A reader who taps the card and gets an
 *     accordion has learned that this list works differently from every other
 *     list on the site, which is a cost paid on every row for a fact worth one.
 *   - **the accordion.** The expand/collapse existed to hold the link and two
 *     lines. With the whole card routing to `/events/{id}`, the tap is the
 *     navigation and there is nothing left to expand.
 *   - **the bespoke shell.** The row drew its own bordered container. It now
 *     renders `EventCardShell` — the same component `EventCard` renders — so
 *     `data-testid="event-card"` is true of this list, which is the DOM-level
 *     claim ruling 047 is written against.
 *
 * WHERE THE DRAWER'S CONTENTS WENT, since a deleted surface has to say:
 *
 *   - **where to watch** → the event page's tournament extensions. Alex's
 *     ruling 7 put it "in the DETAIL view" rather than on every row, and the
 *     detail view is now the event page. It did not come back onto the row.
 *   - **the one sentence** (`detailNote`, ruling 6) → onto the card. It only
 *     fires when it adds something the numbers cannot say — an upset, a
 *     disagreement, an unquoted fixture — and it was behind the tap only
 *     because the drawer happened to exist.
 *
 * A FIXTURE WITH NO EVENT GETS NO LINK, and the card says so by not being one.
 * `entry.eventId` is resolved server-side by id (the register's pinned
 * match-winner `market_id` dereferenced through `futures_markets.event_id`) and
 * is `null` rather than guessed. 28 of the register's fixtures are qualifying
 * matches whose draw was never ingested as events; a link to the wrong match is
 * worse than no link.
 */
function MatchRow({
  entry,
  matchHref,
}: {
  entry: MatchListEntry;
  /** `/events/{id}` — the STANDARD event page — or `null` when the fixture
   *  has no `events` row to route to. Never a tournament-private URL. */
  matchHref: string | null;
}) {
  /* #2550. A match being played does not get to advertise a start time. The
     badge REPLACES the clock rather than sitting beside it — "LIVE · 4:05 PM"
     is the same wrong fact with a correct one stapled to it. */
  const liveLabel = liveMatchLabel(entry);
  const time =
    liveLabel === null && entry.scheduledDate
      ? formatMatchTime(entry.scheduledDate, new Date(), entry.startIsTbd)
      : null;
  /* #3243 item 3. THE CARD'S LIVE CHROME IS A CLAIM ABOUT THE MATCH, NOT ABOUT
     THE NUMBER, and until now it read `entry.isLive` — which is
     `probability_is_live`, the server's verdict that the PROBABILITY is a fresh
     reading. Those are different facts and they disagree in the ordinary case:
     measured on production at 18:42Z on 2026-09-05, 14 of 22 slate rows were
     `live_state: "upcoming"` with a fresh price, so 17 of 22 cards wore the
     live rail and 3 of them were being played. On a phone during the women's
     final that is the same harm as #3243 item 1 arriving from the other side —
     the one card that matters is indistinguishable from fourteen that are not
     on court yet.

     So the chrome is derived from the BADGE, which was already right:
     `liveMatchLabel` returns non-null exactly when `liveState` is
     `in_progress` and the match is not decided. One predicate means the rail
     and the badge cannot drift apart — a card can no longer print a 2:50 PM
     start time inside a live rail.

     `data-live` below is deliberately left alone. It is the page-wide contract
     for "this row presents a live NUMBER" (`rowIsPresentedAsLive`,
     `propIsPresentedAsLive`, the playoff grid), the honesty certs are written
     against that meaning, and the two number treatments in `MatchSide` are
     freshness treatments that stay correct. The play-state claim gets its own
     attribute rather than overloading that one. */
  const inPlay = liveLabel !== null;
  const names = entry.sides.map((side) => side.displayName).join(" v ");
  /* `entry.linescore` is already pointed at `entry.sides` by `matchList` — the
     orientation is done where the sort that broke it happens, not here. */
  const line = formatLinescore(entry.linescore);

  /* #2452: ONE rounding for the pair, here, where both sides are in scope. */
  const [firstPercent, secondPercent] = renderedDuelPercents(
    entry.sides[0].matchProbability,
    entry.sides[1].matchProbability
  );
  /* #2951: and ONE rounding for the movement, from the same two levels the row
     is about to print — so `shown − badge = opened` holds on screen. */
  const [firstMovePoints, secondMovePoints] = renderedDuelMovePoints(
    [entry.sides[0].matchProbability, entry.sides[1].matchProbability],
    [entry.sides[0].openingProbability, entry.sides[1].openingProbability]
  );

  return (
    <li
      data-testid="match-row"
      data-match={entry.id}
      data-round={entry.round}
      data-live={entry.isLive ? "true" : "false"}
      data-in-play={inPlay ? "true" : "false"}
      data-decided={entry.decided ? "true" : "false"}
      data-coherent={entry.coherent ? "true" : "false"}
    >
      <EventCardShell
        href={matchHref}
        live={inPlay}
        finished={entry.decided}
        ariaLabel={`${names}${entry.decided ? " - Final" : ""}`}
        /* `cn` is tailwind-merge, so this REPLACES the shell's `p-3 sm:p-4`
           rather than fighting it — no `!important` needed, and the shell's
           default stays the default for every other caller. */
        className="p-3.5 sm:p-3.5"
        dataAttrs={{ "data-match-card": entry.id }}
      >
        {/* `flex-wrap` because a five-set line is 23 characters and this row
            has four other things in it (live/063). Measured at 390px: without
            it the flex items SHRINK and their text wraps inside them, so
            "6-4, 4-6, 7-6, 6-7, 6-6" broke after "6-" and put a lone "6" on the
            next line — a set score split down the middle. Nothing clipped, so
            an overflow check called it a fit; only the picture showed it.

            A no-op for every row that already fitted, which is all of them: a
            flex container only wraps once its content exceeds the line. */}
        <div className="mb-1 flex flex-wrap items-center gap-2 text-[10.5px] uppercase tracking-[0.06em] text-text-muted">
          {liveLabel !== null && (
            <span
              className="inline-flex items-center gap-1 rounded bg-accent-live/15 px-1.5 py-0.5 font-semibold text-accent-live"
              data-testid="match-live"
            >
              <span
                aria-hidden="true"
                className="h-1.5 w-1.5 rounded-full bg-accent-live motion-safe:animate-pulse"
              />
              {liveLabel}
            </span>
          )}
          {/* THE SET LINE, BESIDE THE BADGE THAT SAYS WHICH SET (live/063,
              #2746).

              It sits here, in the meta row, rather than under the names,
              because "1ST SET" and "6-4, 2-1" are two halves of one sentence
              about the same moment and a reader should not have to look in two
              places for them.

              Renders NOTHING when there is no line: `line` is empty for every
              row `orientLinescore` refused and for every match that has not
              started, so an upcoming row is byte-for-byte the row it was
              before this shipped. That is the second direction of the guard —
              the live row gains the score AND the quiet row stays quiet
              (gotcha #43). */}
          {line !== "" && (
            <span
              className="whitespace-nowrap tabular-nums normal-case tracking-normal text-text-secondary"
              data-testid="match-linescore"
            >
              {line}
            </span>
          )}
          {time && <span className="tabular-nums">{time}</span>}
          {(liveLabel !== null || time) && entry.drawLabel && (
            <span aria-hidden="true">·</span>
          )}
          {entry.drawLabel && <span>{entry.drawLabel}</span>}
          {/* #4283 / notice 34: an AGE is a method note about our pipeline and
              goes to the mark's tooltip and its `sr-only` label; an ANSWER
              ("No probability yet", "no reading yet") is a reply to the
              question the reader arrived with and stays in the body, or
              ruling 027's honest-empty becomes a silent-empty. The split is
              `slateRowFreshness().kind`, never a phrase match here. */}
          {entry.freshness !== null && entry.freshness.kind === "answer" && (
            <span
              className="normal-case tracking-normal text-accent-warning"
              data-testid="match-age"
            >
              {entry.freshness.label}
            </span>
          )}
          {entry.freshness !== null && entry.freshness.kind === "age" && (
            <FreshnessDot
              label={entry.freshness.label}
              ageHours={entry.freshness.ageHours}
              testId="match-age"
              className="normal-case tracking-normal"
            />
          )}
        </div>

        {/* UNPRICED IS NOT INCOHERENT (UX-P142).

            `!entry.coherent` used to be one branch, and it collapsed the row
            to a single "A vs B" line. That is the right treatment for two
            quotes that disagree: there is a split and we are refusing to show
            it, so the two names and a sentence are all the row may say.

            It is the WRONG treatment for the released main draw. Alex's
            finding was "the page shows none of the draw", and this line is how
            it would have stayed shown: 96 fixtures rendered as bare text — no
            faces, no seeds, no title chip, no structure — because a price rule
            wrote the layout. Nothing is being withheld on these rows; there is
            simply no match market yet, and everything else about the fixture
            is known and worth printing.

            So an unpriced row renders as a full row with no match number. The
            `SideLine` prints `—` for a null probability, which is what it has
            always done. */}
        {/* UX-1089: this selector moved into `showsDisagreement`, and the
            count below the list now asks the same function. It used to ask
            `!entry.coherent` alone, so an unpriced fixture drew this honest
            card AND a line claiming its numbers disagreed. */}
        {showsDisagreement(entry) ? (
          <div data-testid="match-incoherent">
            <div className="text-[15px] font-semibold text-text-primary">
              {entry.sides.map((side) => side.displayName).join(" vs ")}
            </div>
          </div>
        ) : (
          <>
            <SideLine
              side={entry.sides[0]}
              entry={entry}
              percent={firstPercent}
              movePoints={firstMovePoints}
              favourite={
                !entry.decided &&
                (entry.sides[0].matchProbability ?? 0) >=
                  (entry.sides[1].matchProbability ?? 0)
              }
            />
            <SideLine
              side={entry.sides[1]}
              entry={entry}
              percent={secondPercent}
              movePoints={secondMovePoints}
              favourite={
                !entry.decided &&
                (entry.sides[1].matchProbability ?? 0) >
                  (entry.sides[0].matchProbability ?? 0)
              }
            />
          </>
        )}

        {/* RULING 2. The score rides WITH the outcome, on the card, not behind
            the tap: "6-1, 6-4" is the result, and a result is not a detail. */}
        {entry.decided && entry.score !== null && (
          <div
            className="mt-1 text-[12px] font-semibold tabular-nums text-text-secondary"
            data-testid="match-score"
          >
            {entry.score}
          </div>
        )}

        {/* RULING 6: the ONE sentence, and only when it adds something. On the
            card since UX-P154 deleted the drawer it used to sit in. */}
        {entry.detailNote && (
          <div
            className="mt-1.5 text-[11.5px] leading-snug text-text-secondary"
            data-testid="match-detail-note"
          >
            {entry.detailNote}
          </div>
        )}
      </EventCardShell>
    </li>
  );
}

/**
 * When the match is, in the READER's timezone — "10:35 AM", or "Tomorrow 10:35 AM".
 *
 * The day rides the row rather than a heading. `TournamentSlate` grouped by
 * calendar day, which was right when the list was "today's matches"; ruling 4
 * groups by ROUND instead, and a round spans days. Two nested groupings on one
 * list is a structure the reader has to learn, so the day becomes a token on
 * the row and only when it is not today — a list where every row says "Today"
 * has taught the reader to stop reading the first token.
 *
 * `startIsTbd` PRINTS THE DAY AND REFUSES THE CLOCK (Q463). A fixture with no
 * published order of play carries midnight-local as its timestamp, and running
 * that through the formatter yields a confident "12:00 AM" for a match that
 * will be played in the afternoon. The day is real and worth saying; the hour
 * is a placeholder and saying it is the small version of the same mistake that
 * emptied this card for a day.
 *
 * AND THE DAY HAS TO BE READ IN THE PLACEHOLDER'S OWN FRAME (#4344). Q463
 * stopped printing the placeholder's hour and kept localising its date, which
 * is the half that was actually wrong: midnight is the one moment of the day
 * that changes date when you carry it west. On 2026-09-09 both US Open
 * semi-finals were listed a day early to a Pacific reader — the men's said
 * "Tomorrow" for a Friday match while the match's own page said Sep 11, and
 * the women's resolved to the reader's today, so the branch below dropped the
 * day token and it read a bare "Time TBD" for a match a day away. A real
 * published start still localises, because for a real start that is the right
 * answer; see `placeholderDayKey` for why a placeholder is not.
 */
function formatMatchTime(
  scheduled: string,
  now: Date = new Date(),
  startIsTbd = false
): string {
  const at = new Date(scheduled);
  if (Number.isNaN(at.getTime())) return scheduled;
  const day = dayHeading(
    startIsTbd ? placeholderDayKey(scheduled) : localDayKey(scheduled),
    now
  );
  if (startIsTbd) return day === "Today" ? "Time TBD" : `${day} · TBD`;
  const clock = at.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return day === "Today" ? clock : `${day} ${clock}`;
}

export default function TournamentMatches({
  entries,
  eventIds,
  initialRound,
  initialExpanded = false,
  empty,
  notice,
}: {
  entries: MatchListEntry[];
  /**
   * `event_links.by_matchup` — the payload's own id-anchored map of matchup key
   * to `events.id` (ux/1002).
   *
   * The FINISHED list has read this since #2568 and this one did not, which is
   * how the hub came to hold two different answers to "where does a match link
   * to". Optional: a caller that omits it gets exactly the old behaviour, since
   * a slate row already carries its own `eventId` — and ux/1008 measured that
   * "exactly the old behaviour" is also exactly the NEW behaviour on every real
   * row, which is why omitting it is the control arm in the guard.
   */
  eventIds?: MatchupEventIds;
  /* UX-P152: the `slug` prop is gone. It existed to build a tournament-private
     match URL; a row now routes to `/events/{id}`, which needs no tournament
     context at all. Callers that still pass it are harmless — TS just ignores
     an extra prop on a spread — but none do. */
  /** Capture seam and deep-link seam: which round pill is active. */
  initialRound?: MatchRoundKey;
  /** Capture seam: render the round already expanded. */
  initialExpanded?: boolean;
  /* UX-P154: `initialOpenMatchId` is gone with the drawer it opened. There is
     no per-row expanded state left to seed — the tap navigates. */
  /**
   * What to say when this draw has no matches at all (#2707).
   *
   * Was `emptyHint?: string`, a DETAIL line under a hard-coded "No matches
   * scheduled" headline. The headline was the lie, so the headline had to
   * become the caller's to own too — and it is computed by `slateEmptyState`
   * rather than written at the call site, so that the rule about what an empty
   * list may claim lives in one pure function a guard can reach (ruling 005).
   */
  empty?: SlateEmptyState;
  /**
   * The feed-wide honesty banner (`slateNotice`). Kept verbatim from
   * `TournamentSlate`: it is the ONLY thing that says "these are the last
   * prices we saw, not live prices" about the list as a whole, and the
   * per-row age labels do not add up to that sentence.
   */
  notice?: SlateNotice | null;
}) {
  const pills = matchRoundPills(entries);
  const fallback = initialRound ?? defaultMatchRound(entries) ?? undefined;
  const [round, setRound] = React.useState<MatchRoundKey | undefined>(fallback);
  const [expanded, setExpanded] = React.useState(initialExpanded);

  if (entries.length === 0) {
    // #2707: the fallback is the HEDGED state, not the confident one. A caller
    // that passes nothing has told this component nothing about why the list is
    // empty, and "No matches scheduled" was this component answering that
    // question anyway — on 2026-09-03, over five live matches.
    const state =
      empty ?? slateEmptyState({ drawReleased: true, orderOfPlayListed: 0 });
    return (
      <section
        className="mt-6 rounded-2xl border border-surface-border bg-surface-card px-4 py-6 text-center"
        data-testid="matches-empty"
        data-empty-cause={state.cause}
      >
        <div className="text-[15px] font-semibold text-text-primary">{state.headline}</div>
        <p className="mt-1 text-[13px] text-text-secondary">
          {/* Ruling 142: "Matches appear here as they are scheduled" described
              what the section would hold. The schedule is the fact. */}
          {state.detail}
        </p>
      </section>
    );
  }

  const active = round && pills.some((pill) => pill.round === round) ? round : pills[0].round;
  const inRound = matchesInRound(entries, active);
  const visible = expanded ? inRound : inRound.slice(0, COLLAPSED_LIST_COUNT);
  const activePill = pills.find((pill) => pill.round === active);
  // UX-1089. THE SAME PREDICATE THE CARD USES. Asking `!entry.coherent` here
  // counted every unpriced fixture as a disagreement, which is how the US Open
  // women's R16 came to say "2 matches have numbers that do not agree yet"
  // directly under two cards that each said they had no probability at all.
  const incoherent = inRound.filter(showsDisagreement).length;

  return (
    <section data-testid="tournament-matches" data-round={active}>
      {notice && (
        <div
          className="mt-6 flex items-start gap-2 rounded-2xl border border-surface-border bg-accent-warning/10 px-3.5 py-2.5 text-[11.5px] text-text-secondary"
          data-testid="matches-notice"
          data-tone={notice.tone}
          role="status"
        >
          <span aria-hidden="true" className="text-accent-warning">
            &#9888;
          </span>
          <span>
            <b className="font-bold text-text-primary">{notice.headline}.</b> {notice.detail}
          </span>
        </div>
      )}

      {/* THE ROUND PILLS (ruling 4). Only rounds that HAVE matches get a pill:
          a pill onto a wall is the empty-tab failure with a smaller footprint.
          Suppressed entirely at one round, because a strip of one is a label
          pretending to be a control. */}
      {pills.length > 1 && (
        <div
          className={`-mx-4 overflow-x-auto px-4 ${notice ? "mt-3" : "mt-6"}`}
          data-testid="match-round-strip"
          role="group"
          aria-label="Round"
        >
          <div className="flex gap-1.5 pb-1">
            {pills.map((pill) => {
              const on = pill.round === active;
              return (
                <button
                  key={pill.round}
                  type="button"
                  aria-pressed={on}
                  onClick={() => {
                    setRound(pill.round);
                    setExpanded(false);
                  }}
                  data-testid="match-round-pill"
                  data-round={pill.round}
                  data-selected={on ? "true" : "false"}
                  className={`shrink-0 rounded-full px-3 py-1.5 text-[12.5px] font-semibold transition-colors ${
                    on
                      ? "bg-text-primary text-surface-card"
                      : "bg-surface-border/50 text-text-secondary"
                  }`}
                >
                  {pill.shortLabel}
                  <span className="ml-1 text-[10.5px] font-normal tabular-nums opacity-70">
                    {pill.decided > 0 ? `${pill.decided}/${pill.total}` : pill.total}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <h2
        className={`mb-2 text-xs font-bold uppercase tracking-[0.07em] text-text-muted ${
          pills.length > 1 ? "mt-3" : "mt-6"
        }`}
        data-testid="match-round-heading"
      >
        {activePill?.label ?? ""}
        <span className="ml-1.5 font-normal normal-case tracking-normal">
          · {inRound.length} {inRound.length === 1 ? "match" : "matches"}
        </span>
      </h2>

      {/* NOTICE 34 (#4278) REMOVED THE RECONCILIATION SENTENCE THAT USED TO SIT
          HERE: `This round is 4 matches. Finished ones move to Finished,
          below.` It was #2450's answer to a real arithmetic — `ROUND OF 128 ·
          25 matches` beside `FINISHED · 71` is a sum a 128-draw cannot produce
          — but the answer was a method note explaining our own grouping to the
          reader, which is precisely the shape notice 34 bans from the page
          body, on precisely the page Alex was looking at when he ruled.

          #2450's finding is NOT dismissed, it is relocated: the round pill
          directly above already prints the count of what is in this list (`QF
          2`), the `FINISHED` section below prints its own, and a reader who
          wants to know why they differ gets it from the structure rather than
          from a sentence. `matchRoundReconciliation` stays exported and tested
          in `lib/matchList.ts` — it is the honest phrasing if the fact ever
          needs a tooltip, which is where notice 34 says it may live. */}
      {/* Every number says what it means (UX-P137, ruling 2). */}
      <div
        className="mb-1.5 flex items-center justify-between gap-2 px-3.5 text-[9.5px] font-bold uppercase tracking-[0.06em] text-text-muted"
        data-testid="match-column-header"
      >
        <span>Match</span>
        <span data-testid="match-column-label">{MATCH_COLUMN_LABEL}</span>
      </div>

      {/* A STACK OF CARDS, NOT A TABLE WITH DIVIDERS (UX-P154). The single
          bordered container with hairline rows was the bespoke shell Alex
          named; the product's other event lists are a gapped stack of cards
          and this one now is too. */}
      <ol className="space-y-2">
        {visible.map((entry) => (
          <MatchRow
            key={entry.id}
            entry={entry}
            /* ux/1002, corrected by ux/1008. `matchEventHref` prefers the
               row's own id and falls back to the same published map the
               FINISHED list reads — ONE rule for both lists, which is the
               whole value here. It is not a source of new links: on real rows
               the fallback is provably inert, because the server stamps
               `event_id` from that same map. See `matchEventHref`. */
            matchHref={matchEventHref(entry, eventIds)}
          />
        ))}
      </ol>
      {inRound.length > COLLAPSED_LIST_COUNT && (
        <div className="mt-2 overflow-hidden rounded-2xl border border-surface-border bg-surface-card">
          <ShowMore
            expanded={expanded}
            total={inRound.length}
            onToggle={() => setExpanded((value) => !value)}
          />
        </div>
      )}

      {incoherent > 0 && (
        <p className="mt-2 text-[11px] text-text-muted" data-testid="match-incoherent-count">
          {/* UX-P146: was "prices that do not agree". Alex's product-wide
              ruling on the noun; "numbers" is what they are to a reader. */}
          {incoherent} {incoherent === 1 ? "match has" : "matches have"} numbers that do not agree
          yet.
        </p>
      )}
    </section>
  );
}
