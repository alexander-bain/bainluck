"""
Main odds polling tasks: poll_all_odds, poll_sport_odds, and snapshot helpers.
"""

import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy import select, func, case, or_, and_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import selectinload
from sqlalchemy.exc import DBAPIError

from app.models import Sport, Event, OddsSnapshot, ScoreSnapshot
from app.services.event_registry import ODDS_LISTING_IS_NOT_A_DEREFERENCE
from app.services.odds_api import OddsAPIService
from app.utils.event_completion import (
    statpal_end_time,
    venue_live_write_is_a_resurrection,
)
from app.utils.game_pairing import (
    IdCurrency,
    clockless_write_defers_to_authority,
    clockless_write_repoisons_a_settled_final,
    external_id_currency,
    live_write_is_premature,
)
from app.utils.odds_math import (
    favorite_from_pair,
    h2h_pair_on_the_full_board,
    project_scores,
    sportsbook_spread_is_a_margin,
)
from app.utils.book_consensus import BETTING_BOOK_FLOOR, median_invents_its_answer
from app.utils.odds_filtering import LIVE_LINE_CURRENT_SECONDS, live_line_is_current
from app.utils.name_normalization import names_match_one_team, normalize_name
from app.utils.polling_config import compute_effective_interval
from app.utils.score_observation import (
    SCORE_SOURCE_ODDS,
    score_write_stamp_values_at_row,
)
from app.tasks.base import get_task_session, run_async
from app.tasks.config import (
    LIVE_POLL_INTERVAL,
    SOON_POLL_INTERVAL,
    LATER_POLL_INTERVAL,
    ODDS_STALE_MINUTES,
    MIN_HOURS_BEFORE_STALENESS_CHECK,
    MULTIDAY_SPORT_MAX_DURATIONS,
    SPORT_MAX_DURATIONS,
    SPORT_POLLING_TIERS,
    SPORT_POLLING_DEFAULT_TIER,
    SPORT_TIER_MULTIPLIERS,
    SPORT_REGION_OVERRIDES,
)
from app.tasks.redis_state import (
    get_redis_client,
    compute_odds_hash,
    should_poll_now,
    update_poll_state,
    check_quota_guard,
    POLL_STATE_KEY,
    QUOTA_GUARD_LIVE_ONLY,
    QUOTA_GUARD_PRIORITY_SPORTS,
)

logger = logging.getLogger(__name__)

#: How far back the Odds API scores fetch below reaches (#6347).
#:
#: This was a bare ``3`` at the ``get_scores`` call site and nothing else could
#: read it. It is the ENFORCED bound on the one door out of ``suspended`` that
#: is keyed on ``external_id`` rather than on a provider id we hold: the scores
#: pass selects ``Event.external_id.in_(...)`` over whatever the fetch returned,
#: so a row older than this can never appear in that list again.
#:
#: Named because ``espn_sync``'s unreachable-suspended arm derives its retirement
#: floor from it. Retiring a row while this door is open would take the row away
#: from the pass that was about to settle it, and a floor that merely EQUALS the
#: window has no margin at all — which is what the 72h floor sized off
#: ``SUSPENDED_RESUME_WINDOW`` alone happened to be.
ODDS_SCORES_LOOKBACK = timedelta(days=3)


def tier_adjusted_interval(base_interval: float, tier: str, sport_key: str) -> float:
    """Apply the sport-tier multiplier — to PRE-GAME traffic only (LAT-P159).

    🔴 THE MULTIPLIER IS A PRE-GAME ECONOMY AND IT USED TO APPLY TO `live` TOO,
    which made a live game's refresh rate a function of its league's POPULARITY:
    60 s for the NBA, 120 s for NCAAF, 180 s for anything unlisted. Alex reported
    a live Stanford game whose probability lagged the action — Stanford is
    `americanfootball_ncaaf`, Tier 2 — so its odds were two minutes old by
    construction. Betting carries weight 3.0 in `utils/aggregation.py`; it IS the
    number on the card.

    The file already said as much and then did the opposite: the adaptive
    slowdown thirty lines down is guarded `tier != "live"` under the comment
    *"live games always poll fast"*. Tiering exists to conserve quota on sports
    nobody is watching YET. Once a game is live somebody is watching it, whatever
    the league.

    Extracted as a function rather than left inline because it is the rule a
    guard has to be able to call. Re-implementing the rule under test in the test
    is how this lane published a corruption count that moved four times
    (LAT-P156); a guard must exercise the shipped code, not a copy that agrees
    with it today.
    """
    if tier == "live":
        return base_interval
    sport_tier = SPORT_POLLING_TIERS.get(sport_key, SPORT_POLLING_DEFAULT_TIER)
    return base_interval * SPORT_TIER_MULTIPLIERS.get(sport_tier, 4)


def get_statpal_end_time(event) -> Optional[datetime]:
    """
    Extract StatPal end time from event — checks dedicated column first,
    falls back to JSONB win_probability_sources storage.

    Returns a timezone-aware datetime if found, else None.

    ONE definition, in ``event_completion`` beside the rest of "when did this
    game end" (D109). This name is kept because it is the one the staleness net
    below and the tests call; it is an alias, not a second reading.
    """
    return statpal_end_time(event)


def get_max_duration_for_sport(sport_key: str) -> float:
    """
    Get the maximum expected duration (in hours) for a sport.

    Used for staleness detection - we only mark events as "closed"
    if they've been live longer than this duration AND odds are stale.

    🔴 THIS DOCSTRING DESCRIBED A GUARD THAT NOTHING CALLED (queue 067).
    ``detect_and_close_stale_events`` — the one function this exists for — gated
    on ``MIN_HOURS_BEFORE_STALENESS_CHECK`` alone and never consulted this table,
    so every sport was eligible to be auto-closed at **90 minutes**. Seven of the
    nineteen priced impossible ties measured on production had closed 88-91
    minutes after first pitch; a 90-minute-old MLB game is in the fifth inning.
    The suite has fourteen tests of this function and every one of them passed
    throughout, because they prove the lookup returns 5.0 for ``baseball_mlb``
    and nothing proved anyone asked. A guard is not wired by being correct.
    """
    # Check multi-day formats first, then single-day sport prefixes
    for table in (MULTIDAY_SPORT_MAX_DURATIONS, SPORT_MAX_DURATIONS):
        for sport_prefix, duration in table.items():
            if sport_prefix == "default":
                continue
            if sport_key.startswith(sport_prefix):
                return duration

    return SPORT_MAX_DURATIONS["default"]


async def _last_post_commence_snapshot(session, event_id):
    """Last real snapshot at/after this event's start, or None.

    Per-event rather than batched: only events that are actually about to close
    pay for it, and a staleness close is rare by construction.
    """
    from sqlalchemy import text as _sql_text

    from app.utils.event_completion import LAST_POST_COMMENCE_SNAPSHOT_SQL

    row = (await session.execute(
        _sql_text(LAST_POST_COMMENCE_SNAPSHOT_SQL), {"event_ids": [event_id]}
    )).first()
    return row.last_snap if row else None


async def detect_and_close_stale_events(session) -> dict:
    """
    Detect live events whose odds have gone stale and take them off the board.

    Returns ``{"closed": int, "suspended": int}`` — two outcomes, because since
    live/048 only ONE of the two arms below is entitled to end a match, and a
    single number would have hidden which arm fired.

    This provides a fallback when the Scores API doesn't report completion,
    which can happen with tennis and other sports.

    An event is marked "closed" — FINAL, terminal, graded by every reader —
    only when StatPal reported an end time. StatPal watches the match, so its
    end time is a positive statement on rung 3 of the state ladder
    (EVENT-GRAPH-DOCTRINE §R).

    An event is marked ``suspended`` — non-terminal, asserts no outcome — when
    the books that were pricing it have all gone quiet. That is the ladder's
    bottom rung reporting its own ABSENCE, and it never had standing to write
    Final: books go quiet at the final whistle, and equally at a rain delay, at
    a limit, and when a trader logs off. live/042 stopped a venue tick HOLDING a
    row live; this stops venue silence SETTLING one, which is the same rule read
    from the other side (CERT-752).

    The suspending arm requires ALL of:
    1. It's currently "live" status
    2. ALL of:
       a. It has been live longer than ``wall_clock_bound_hours`` — its sport's
          own maximum duration (``get_max_duration_for_sport`` — 5.0h for
          baseball, 3.5h for basketball, 6.0h for tennis), narrowed to
          ``UNOBSERVED_MAX_HOURS`` for a row nothing has ever reported on
          (#3946), AND
       b. Bookmakers were pricing it and every one of them has now been quiet
          for ODDS_STALE_MINUTES, AND
       c. No source anywhere has captured a post-commence snapshot inside
          ``STILL_ACTIVE_MINUTES`` (``game_may_still_be_running``)

    🔴 QUEUE 067 — THIS FUNCTION USED TO CLOSE ANY LIVE EVENT AT 90 MINUTES.
    Conditions (a) and (c) are new; before them the only elapsed-time gate was
    ``MIN_HOURS_BEFORE_STALENESS_CHECK`` = 1.5h, applied identically to a tennis
    five-setter and a baseball game. Measured on production, seven of nineteen
    priced impossible ties had been closed 88-91 minutes after first pitch, and
    it fired on real rows as readily as on orphans: event 14877917 (BOS@NYY, 36
    markets, 463 outcomes) was stamped FINAL 0-0 ninety minutes in.

    The per-sport table and the still-running guard both already existed, were
    both already tested, and neither was called from here. ``espn_sync``'s
    ``_transition_event_statuses_impl`` — the sibling net closing the same
    population every 60s — has consulted both since CAL-P002. This net is the
    unfixed half of that repair, and the two now agree on when a game is over.

    ``MIN_HOURS_BEFORE_STALENESS_CHECK`` survives as the query floor only. It
    bounds which rows we fetch and it is what the StatPal arm rides on; it is
    never the check that closes an event on elapsed time, because the shortest
    per-sport maximum (3.0h) is twice it.
    """
    from app.utils.event_completion import (
        EVENT_SUSPENDED,
        event_has_never_been_observed,
        game_may_still_be_running,
        wall_clock_bound_hours,
    )

    now = datetime.now(timezone.utc)
    closed_count = 0
    suspended_count = 0
    # Ruling: a bound that drops work silently reads as "there was none". Each
    # arm that declines to close keeps its own number and they are logged
    # together below, so "closed 0" and "held 40" can never look alike.
    held_within_max_duration = 0
    held_still_running = 0
    held_no_price_evidence = 0

    # Find all live events that started more than MIN_HOURS ago
    min_start_time = now - timedelta(hours=MIN_HOURS_BEFORE_STALENESS_CHECK)

    result = await session.execute(
        select(Event)
        .join(Sport)
        .where(
            Event.status == "live",
            Event.commence_time <= min_start_time,
        )
        .options(selectinload(Event.sport))
    )
    live_events = result.scalars().all()

    for event in live_events:
        try:
            hours_since_start = (now - event.commence_time).total_seconds() / 3600

            # Check StatPal end time first — definitive close signal
            statpal_end = get_statpal_end_time(event)
            if statpal_end and statpal_end <= now:
                close_vals = {"status": "closed"}
                if not event.completed_at:
                    close_vals["completed_at"] = statpal_end
                await session.execute(
                    Event.__table__.update()
                    .where(Event.id == event.id)
                    .values(**close_vals)
                )
                closed_count += 1
                logger.info(
                    f"Marked event {event.id} ({event.home_team_name} vs {event.away_team_name}) "
                    f"as closed: statpal_end_time, {hours_since_start:.1f}h since start"
                )
                continue

            # --- THE PER-SPORT GATE (queue 067) ---
            # Everything below this line reasons from a wall clock, and a wall
            # clock only becomes evidence once the sport's own maximum duration
            # has elapsed. Before that, elapsed time says nothing: extra
            # innings, overtime and rain delays are ordinary, and a quiet
            # bookmaker at 90 minutes is a quiet bookmaker, not a final whistle.
            sport_key = event.sport.key if event.sport else ""
            max_hours = get_max_duration_for_sport(sport_key)

            # #3946: the same narrowing espn_sync's net applies, from the same
            # helper, so the two nets cannot drift on when a row stops being
            # entitled to claim it is live. The maximum is sized by a sport's
            # longest format; a row nothing has ever reported on is not that
            # match. The specimen this arm owns is a Eredivisie fixture found
            # 3.2h past kick-off with 43 bookmaker snapshots, the last of them
            # 147 minutes old, and no score, period, anchor or play snapshot
            # ever — held live purely by soccer's 4.0h default.
            # The cheap half of the predicate first, by passing NO snapshot:
            # that asks "is every COLUMN silent?", and a False needs no query at
            # all because a source has already spoken. Only a row that clears
            # the column half — and only while the narrower bound could still
            # change the outcome — pays for the snapshot lookup.
            last_snap = None
            last_snap_loaded = False
            never_observed = event_has_never_been_observed(
                event.home_score,
                event.away_score,
                event.period,
                event.espn_id,
                event.statpal_fixture_id,
                None,
                sport_key,
            )
            if never_observed and hours_since_start <= max_hours:
                last_snap = await _last_post_commence_snapshot(session, event.id)
                last_snap_loaded = True
                never_observed = event_has_never_been_observed(
                    event.home_score,
                    event.away_score,
                    event.period,
                    event.espn_id,
                    event.statpal_fixture_id,
                    last_snap,
                    sport_key,
                )
            bound_hours = wall_clock_bound_hours(sport_key, max_hours, never_observed)
            if hours_since_start <= bound_hours:
                held_within_max_duration += 1
                continue

            # Check if ANY bookmaker has provided odds recently
            # We need to find the most recently updated snapshot across all bookmakers
            # valid_until is updated when we see the same odds again; captured_at is when odds changed
            stale_threshold = now - timedelta(minutes=ODDS_STALE_MINUTES)

            # Count snapshots that have been updated recently
            recent_snapshot_count = await session.execute(
                select(func.count())
                .select_from(OddsSnapshot)
                .where(
                    OddsSnapshot.event_id == event.id,
                    or_(
                        OddsSnapshot.valid_until >= stale_threshold,
                        and_(
                            OddsSnapshot.valid_until == None,
                            OddsSnapshot.captured_at >= stale_threshold
                        )
                    )
                )
            )
            recent_count = recent_snapshot_count.scalar()

            should_close = False
            close_reason = ""

            if recent_count == 0:
                # No bookmaker has updated odds recently - check if we ever had odds
                any_snapshot = await session.execute(
                    select(func.count())
                    .select_from(OddsSnapshot)
                    .where(OddsSnapshot.event_id == event.id)
                )
                total_snapshots = any_snapshot.scalar()

                if total_snapshots == 0:
                    # 🔴 `no_odds_data` NO LONGER CLOSES ANYTHING (queue 067).
                    #
                    # This whole function's authority is odds: the books were
                    # pricing a game and went quiet, and books go quiet when a
                    # game ends. An event with zero snapshots ever hands it no
                    # odds signal at all — and it used to treat that absence as
                    # the STRONGEST close signal in the file, closing
                    # unconditionally with no evidence required. Gotcha #53
                    # names the error exactly: zero rows reads the same for
                    # "never existed" and "nothing to report", and one of those
                    # two is not a finished game.
                    #
                    # It is also the arm that made this bug loud. An orphaned
                    # event has no external_id, so it never receives odds, so it
                    # took this branch on its first pass past the gate, every
                    # time, forever.
                    #
                    # Declining costs nothing, because a strictly better-informed
                    # net already owns this population:
                    # `espn_sync._transition_event_statuses_impl` runs every 60s
                    # (beat `transition-event-statuses`), selects every live
                    # event past the shortest sport maximum with no odds or
                    # espn_id requirement, applies the same per-sport duration
                    # and the same still-running guard, and derives completed_at
                    # the same way. Nothing is stranded live; the ruling simply
                    # moves to the net that has an instrument for it.
                    held_no_price_evidence += 1
                    continue

                # Had odds but all bookmakers stopped updating. THIS is the
                # signal this function was built to read, and the only one it
                # is now allowed to close on.
                should_close = True
                close_reason = "all_bookmakers_stale"

            if should_close:
                # One query answers both "is it still being played?" and "when
                # did it end?" — the shared basis that keeps this net and
                # espn_sync's from disagreeing about either. Reused if the
                # unobserved test above already paid for it on this row.
                if not last_snap_loaded:
                    last_snap = await _last_post_commence_snapshot(session, event.id)

                if game_may_still_be_running(last_snap, now):
                    # Some source captured this event within the last
                    # STILL_ACTIVE_MINUTES. Quiet bookmakers plus a live feed is
                    # a game running long, not a game over — and closing here is
                    # the CAL-P002 producer: it freezes whatever mid-game score
                    # the last poll wrote and grades the blend off it. Leave it
                    # live; the next pass re-checks and a real source almost
                    # always settles it first.
                    held_still_running += 1
                    continue

                # SUSPENDED, NOT CLOSED (live/048, EVENT-GRAPH-DOCTRINE §R).
                #
                # `close_reason` here is only ever `all_bookmakers_stale`, and
                # that is the bottom rung of the state ladder reporting its own
                # absence: books go quiet when a game ends, and they also go
                # quiet at a suspension, at a limit, and when a trader logs off.
                # A price says nothing about play, so the ABSENCE of one says
                # nothing about play either — this arm never had standing to
                # write Final, and the fix that stopped venue ticks HOLDING a
                # row live has to stop venue silence SETTLING one in the same
                # breath, or the defect just changes sign.
                #
                # `completed_at` is deliberately not stamped: a game-end time
                # for a game nothing has said ended. Leaving it NULL is also
                # what keeps `venue_live_write_is_a_resurrection` reading the
                # row as un-settled, so the scores feed may promote it straight
                # back to live when play resumes.
                #
                # The StatPal arm above still CLOSES, and it is the contrast
                # that makes this rule legible: StatPal reports a real end time
                # from a source that watches the match. That is a positive
                # statement on rung 3, not an inference from silence.
                await session.execute(
                    Event.__table__.update()
                    .where(Event.id == event.id)
                    .values(status=EVENT_SUSPENDED)
                )
                suspended_count += 1
                logger.info(
                    "live/048 suspended event %s (%s vs %s): %s, %.1fh since "
                    "start (bound %.1fh, sport max %.1fh, unobserved=%s). Not "
                    "closed — a quiet book is not a final whistle.",
                    event.id, event.home_team_name, event.away_team_name,
                    close_reason, hours_since_start, bound_hours, max_hours,
                    never_observed,
                )

        except Exception as e:
            logger.warning(f"Error checking staleness for event {event.id}: {e}")
            continue

    if live_events:
        # A hold that is not counted is a hold nobody finds, and "closed 0"
        # would otherwise be indistinguishable from "there was nothing to do".
        logger.info(
            "Staleness pass: %d live candidates, %d closed (statpal end time), "
            "%d suspended (books quiet), held %d within sport max duration / "
            "%d still running / %d never priced",
            len(live_events), closed_count, suspended_count,
            held_within_max_duration, held_still_running, held_no_price_evidence,
        )

    return {"closed": closed_count, "suspended": suspended_count}


def _snapshots_are_equal(existing: OddsSnapshot, new_values: dict) -> bool:
    """Check if the key odds values are the same."""
    # Compare the fields that matter for deduplication
    # Using rough equality for decimals
    def eq(a, b):
        if a is None and b is None:
            return True
        if a is None or b is None:
            return False
        # For numeric types, compare values
        return float(a) == float(b) if isinstance(a, (int, float)) or hasattr(a, '__float__') else a == b

    return (
        eq(existing.home_moneyline, new_values.get("home_moneyline")) and
        eq(existing.away_moneyline, new_values.get("away_moneyline")) and
        eq(existing.home_spread, new_values.get("home_spread")) and
        eq(existing.over_under, new_values.get("over_under")) and
        eq(existing.home_win_probability, new_values.get("home_win_probability")) and
        # The projected pair is a function of spread + total everywhere except
        # where #8617 refuses it, so it adds no rows elsewhere; without it a
        # baseball book with unmoved prices keeps its run-line projection.
        eq(existing.projected_home_score, new_values.get("projected_home_score")) and
        eq(existing.projected_away_score, new_values.get("projected_away_score"))
    )


def _orient_feed_to_row(
    event_data: dict, row_home: Optional[str], row_away: Optional[str]
) -> dict:
    """Return ``event_data`` with its home/away NAMES in the row's orientation.

    #8530 — the registry matches an Odds API listing to a row in EITHER
    orientation (`_structured_matches`, and the exact odds_api id needs no names
    at all), but `_parse_snapshot_values` keys every price on the FEED's
    `home_team`. When the two disagree, each book's price for one side is stored
    as the other side's. Measured on UFC Fight Night 2026-09-26: rows created by
    odds_api on 09-17, the feed's home/away flipped since, and all six fights
    served the underdog as favourite (15314293 Vieira 41% while DraftKings had
    Vieira -162). MMA has no home side, so nothing holds the feed still.

    The outcome lookup is by NAME, so swapping the two names is the whole fix —
    the prices then land under the fighter or team they belong to. Exact
    normalized equality decides first. The fuzzy fallback refuses same-city rivals
    ("LA Lakers" is not the row's "Los Angeles Clippers", #2046), and it swaps only
    when the row's own orientation does NOT match.
    Anything else is left exactly as it was.
    """
    feed_home = event_data.get("home_team")
    feed_away = event_data.get("away_team")
    if not (feed_home and feed_away and row_home and row_away):
        return event_data

    fh, fa = normalize_name(feed_home), normalize_name(feed_away)
    rh, ra = normalize_name(row_home), normalize_name(row_away)
    if (fh, fa) == (rh, ra):
        return event_data
    swapped = (fh, fa) == (ra, rh)
    if not swapped:
        direct_ok = names_match_one_team(feed_home, row_home) and names_match_one_team(
            feed_away, row_away
        )
        swapped_ok = names_match_one_team(feed_home, row_away) and names_match_one_team(
            feed_away, row_home
        )
        swapped = swapped_ok and not direct_ok
    if not swapped:
        return event_data

    return {**event_data, "home_team": feed_away, "away_team": feed_home}


def _parse_snapshot_values(bookmaker: dict, event_data: dict) -> dict:
    """Parse bookmaker data into snapshot field values."""
    values = {
        "home_moneyline": None,
        "away_moneyline": None,
        "home_spread": None,
        "home_spread_odds": None,
        "away_spread_odds": None,
        "over_under": None,
        "over_odds": None,
        "under_odds": None,
        "home_win_probability": None,
        "away_win_probability": None,
        "projected_home_score": None,
        "projected_away_score": None,
    }

    home_team = event_data["home_team"]
    away_team = event_data["away_team"]

    for market in bookmaker.get("markets", []):
        market_key = market["key"]
        outcomes = {o["name"]: o for o in market["outcomes"]}

        if market_key == "h2h":
            home_outcome = outcomes.get(home_team, {})
            away_outcome = outcomes.get(away_team, {})
            values["home_moneyline"] = home_outcome.get("price")
            values["away_moneyline"] = away_outcome.get("price")

            if values["home_moneyline"] and values["away_moneyline"]:
                # #1011 — DE-VIG OVER THE WHOLE BOARD, NOT THE NAMED PAIR.
                #
                # This read the two named sides and normalized them against each
                # other, which silently asserts they are the entire market. On a
                # soccer game winner they are not: the book quotes a draw, we
                # never looked at it, and dividing it out inflated both sides.
                #
                # Measured from THIS table, 2 days (2026-09-16): raw implied
                # home+away averages 0.743-0.808 across 25 soccer leagues, while
                # all 17 non-soccer sports sit at 1.043-1.110. A market a book
                # really offers sums ABOVE 1 — the excess is the vig — so ~0.79
                # is not a thin market, it is a quarter of the mass sitting in an
                # outcome we declined to read. Downstream, `betting` carries
                # weight 3.0 against 0.8, so that put the blended hero ~8pp onto
                # the home team on every soccer match with a sportsbook line.
                #
                # The draw is NOT named here and no sport is consulted; every
                # outcome that is not one of the two matched teams is passed
                # through as residual mass. `outcomes` is keyed by name, so the
                # leftovers are whatever else this book priced.
                other_prices = [
                    outcome.get("price")
                    for name, outcome in outcomes.items()
                    if name not in (home_team, away_team)
                ]
                pair = h2h_pair_on_the_full_board(
                    values["home_moneyline"],
                    values["away_moneyline"],
                    other_prices,
                )
                # None is a REFUSAL, and the fields stay None with it. A board
                # that does not sum to a market is one we cannot read, so this
                # book contributes nothing to the consensus rather than
                # contributing a fragment rescaled to 1.0 — which is the defect
                # above, re-created one book at a time.
                if pair is not None:
                    home_prob, away_prob = pair
                    values["home_win_probability"] = round(home_prob, 4)
                    values["away_win_probability"] = round(away_prob, 4)

        elif market_key == "spreads":
            home_outcome = outcomes.get(home_team, {})
            away_outcome = outcomes.get(away_team, {})
            values["home_spread"] = home_outcome.get("point")
            values["home_spread_odds"] = home_outcome.get("price")
            values["away_spread_odds"] = away_outcome.get("price")

        elif market_key == "totals":
            over_outcome = outcomes.get("Over", {})
            under_outcome = outcomes.get("Under", {})
            values["over_under"] = over_outcome.get("point")
            values["over_odds"] = over_outcome.get("price")
            values["under_odds"] = under_outcome.get("price")

    # Calculate projected scores. A baseball run line is a fixed ±1.5
    # handicap, not a margin, so it projects nothing (#8617).
    if (
        values["home_spread"] is not None
        and values["over_under"]
        and sportsbook_spread_is_a_margin(event_data.get("sport_key"))
    ):
        home_score, away_score = project_scores(
            float(values["home_spread"]),
            float(values["over_under"]),
        )
        values["projected_home_score"] = home_score
        values["projected_away_score"] = away_score

    return values


async def _maybe_set_opening_odds(
    session,
    event_id: int,
    home_prob: float | None,
    away_prob: float | None,
    home_spread: float | None,
    over_under: float | None,
    commence_time: datetime | None = None,
    lines_fetched: bool = True,
):
    """
    Update opening odds for a scheduled event.

    ``lines_fetched=False`` (#11286 review): the fetch asked for the moneyline
    only, so its spread and total are absent, not withdrawn. The moneyline,
    probabilities and favourite update as always; the opening spread and total
    keep the last value a lines-carrying fetch wrote instead of going to NULL.

    Opening odds represent the last pregame consensus — they keep updating
    on every poll while the game is still scheduled. Once the game starts,
    they freeze, capturing what the market thought right before kickoff.

    If commence_time is not provided, falls back to checking the event status.
    """
    if home_prob is None:
        return

    now = datetime.now(timezone.utc)

    # Only update if the game hasn't started yet
    if commence_time is not None and commence_time <= now:
        return

    # Also check event status as a fallback
    result = await session.execute(
        select(Event.status)
        .where(Event.id == event_id)
    )
    status = result.scalar_one_or_none()
    if status and status != "scheduled":
        return

    # Determine opening favorite from BOTH legs (#7055). The old form banded
    # `home_prob` alone against 0.48/0.52, which assumes the away leg is
    # `1 - home` — true on a two-way board and false on the draw-priced boards
    # `h2h_pair_on_the_full_board` deliberately leaves summing to ~0.74. It is
    # the same answer wherever the pair sums to 1, so no two-way sport moves.
    opening_favorite = favorite_from_pair(home_prob, away_prob)

    # Update opening odds (keeps updating until game starts)
    values = {
        "opening_home_probability": home_prob,
        "opening_away_probability": away_prob,
        "opening_favorite": opening_favorite,
    }
    if lines_fetched:
        values["opening_home_spread"] = home_spread
        values["opening_over_under"] = over_under
    await session.execute(
        Event.__table__.update()
        .where(Event.id == event_id)
        .values(**values)
    )


async def _rollback_quietly(session) -> None:
    """#837: end a per-sport transaction that failed, so the next sport starts clean.

    A rollback that itself fails (the connection is gone) is logged, not raised:
    the caller is already on its error path and is about to `continue`.

    🪤 A rollback EXPIRES every ORM object in the session, `expire_on_commit=False`
    or not (gotcha #6). A caller must not read a row loaded before the rollback
    afterwards — which is why `_discover_events` iterates plain (id, key) pairs.
    """
    try:
        await session.rollback()
    except Exception as exc:  # noqa: BLE001 — already on the error path
        logger.warning("per-sport rollback failed: %s", exc)


async def _create_or_update_snapshot(
    session,
    event_id: int,
    bookmaker: dict,
    event_data: dict,
    snapshot_cache: dict = None,
) -> tuple[OddsSnapshot, bool]:
    """
    Create a new snapshot or update existing if values unchanged.

    Returns (snapshot, is_new) tuple.
    - If values changed: creates new snapshot, returns (new_snapshot, True)
    - If values same: updates existing snapshot's reading_count/valid_until, returns (existing, False)
    """
    now = datetime.now(timezone.utc)
    bookmaker_key = bookmaker["key"]

    # Parse the new values
    new_values = _parse_snapshot_values(bookmaker, event_data)

    # Find the most recent snapshot for this event+bookmaker
    cache_key = (event_id, bookmaker_key)
    existing = snapshot_cache.get(cache_key) if snapshot_cache is not None else None
    if existing is None:
        result = await session.execute(
            select(OddsSnapshot)
            .where(
                OddsSnapshot.event_id == event_id,
                OddsSnapshot.bookmaker == bookmaker_key
            )
            .order_by(OddsSnapshot.captured_at.desc())
            .limit(1)
        )
        existing = result.scalar_one_or_none()

    # If no existing snapshot or values changed, create new one
    if existing is None or not _snapshots_are_equal(existing, new_values):
        # If there was an existing one, set its valid_until
        if existing is not None:
            existing.valid_until = now

        # Create new snapshot
        snapshot = OddsSnapshot(
            event_id=event_id,
            bookmaker=bookmaker_key,
            captured_at=now,
            reading_count=1,
            **new_values
        )
        if snapshot_cache is not None:
            snapshot_cache[cache_key] = snapshot
        from app.tasks.snapshots import _identity_map_event_finished, _invalidate_finished_if_applicable

        if _identity_map_event_finished(session, event_id):
            await _invalidate_finished_if_applicable(session, event_id, is_completed=True)
        return snapshot, True
    else:
        # Values are the same - just update the existing snapshot
        existing.reading_count += 1
        existing.valid_until = now
        from app.tasks.snapshots import _identity_map_event_finished, _invalidate_finished_if_applicable

        if _identity_map_event_finished(session, event_id):
            await _invalidate_finished_if_applicable(session, event_id, is_completed=True)
        return existing, False


# _create_or_update_win_prob_snapshot moved to tasks/snapshots.py
from app.tasks.snapshots import (  # noqa: F401
    STAT_MODEL_LIVE_HEARTBEAT_S,
    _create_or_update_win_prob_snapshot,
)


async def _create_snapshot(
    event_id: int,
    bookmaker: dict,
    event_data: dict
) -> OddsSnapshot:
    """Create an OddsSnapshot from API data. (Legacy - used by poll_sport_odds)"""
    values = _parse_snapshot_values(bookmaker, event_data)
    snapshot = OddsSnapshot(
        event_id=event_id,
        bookmaker=bookmaker["key"],
        captured_at=datetime.now(timezone.utc),
        reading_count=1,
        **values
    )
    return snapshot


def _is_live_game(event, commence_time: Optional[datetime]) -> bool:
    """Started and not finished: the window ruling 233: A's live rule covers."""
    if commence_time is None:
        return False
    if commence_time.tzinfo is None:
        commence_time = commence_time.replace(tzinfo=timezone.utc)
    if commence_time > datetime.now(timezone.utc):
        return False
    return getattr(event, "status", None) not in ("completed", "closed")


async def _game_state_changed_at(
    session, event_id: int, commence_time: Optional[datetime]
) -> Optional[datetime]:
    """The game's last score change, or its start when none is recorded (#12938).

    `score_snapshots` gets a row when a writer sees the score change, so its
    newest row is the last change we know of. A change recorded before the
    start (a stale pregame row) does not count: the start is later.
    """
    from app.utils.live_line_clock import game_state_clock

    last_score = (
        await session.execute(
            select(func.max(ScoreSnapshot.captured_at)).where(
                ScoreSnapshot.event_id == event_id
            )
        )
    ).scalar()
    return game_state_clock(last_score, commence_time)


async def _ingest_event_odds(
    session,
    event,
    event_data: dict,
    commence_time: datetime,
    snapshot_cache: dict,
    *,
    update_opening: bool = True,
    drop_below_floor: bool = True,
    received_at: Optional[float] = None,
    lines_fetched: bool = True,
) -> int:
    """Create odds snapshots for every bookmaker of one event, then update the
    event's opening-odds consensus and win_probability_sources['betting'].

    Extracted from the _poll_all_odds inner loop so the MLB pre-game polling
    task (_poll_mlb_pregame, issue #892) reuses identical snapshot/consensus
    logic and the two paths cannot drift. Returns the number of bookmaker
    snapshots processed.

    The two flags exist for ONE caller — `_discover_events` (#5426), which polls
    with `regions="us", markets="h2h"` to save 5/6 of the quota. Both defaults
    preserve the full-coverage behaviour exactly for `_poll_all_odds` and
    `_poll_mlb_pregame`; a partial-coverage caller must say so explicitly:

    `update_opening=False`
        `_maybe_set_opening_odds` writes the spread and total UNCONDITIONALLY
        once it has a home probability. An h2h-only fetch has neither, so
        calling it from discovery would NULL an opening spread/total some
        earlier full-markets poll had captured. The paired fields must not be
        wiped by a caller that never asked for them.

    `drop_below_floor=False`
        Ruling 051 drops `betting` under BETTING_BOOK_FLOOR because books PULL
        the moneyline when a game goes out of reach — few books is EVIDENCE.
        That inference does not transfer to a narrow fetch: discovery asking one
        region for one market sees few books because of what it ASKED FOR, not
        because the market thinned. Dropping on that would delete a consensus a
        full poll had legitimately written. So a partial caller under the floor
        leaves the existing entry untouched instead of removing it.

    `received_at` (#10090) is when our server received this listing (epoch
    seconds): the `betting` write's delivery receipt starts its clock there.
    Receipt only; None when the caller did not time its fetch.
    """
    event_id = event.id
    # #8530: price each side under the name the ROW gives it, not the feed's
    # current home/away — see `_orient_feed_to_row`. A caller holding no row
    # names gets the feed as-is, which is exactly what it got before.
    event_data = _orient_feed_to_row(
        event_data,
        getattr(event, "home_team_name", None),
        getattr(event, "away_team_name", None),
    )

    # Collect all bookmaker values for opening-odds consensus.
    all_home_probs: list[float] = []
    all_away_probs: list[float] = []
    all_spreads: list[float] = []
    all_ous: list[float] = []
    # #4971: the exact population behind the consensus, book by book, kept
    # only in the publication record (never re-derived from history later).
    book_population: list[dict] = []
    quotes: list[dict] = []
    snapshots_processed = 0
    # #10090: per-book version witnesses for a traced event only (None otherwise).
    from app.utils.nonvenue_trace import nonvenue_trace

    _trace_books = (
        {"select_start": nonvenue_trace().clock(), "books": []}
        if nonvenue_trace() is not None and event_id in nonvenue_trace().events else None
    )

    for bookmaker in event_data.get("bookmakers", []):
        snapshot, is_new = await _create_or_update_snapshot(
            session,
            event_id,
            bookmaker,
            event_data,
            snapshot_cache=snapshot_cache,
        )
        if is_new:
            session.add(snapshot)
        # Collect values from ALL bookmakers (new or existing) for consensus.
        # #12938: in a live game they are filtered to the current lines below.
        if snapshot.home_win_probability:
            quotes.append({
                "book": bookmaker.get("key"),
                "home": float(snapshot.home_win_probability),
                "away": (float(snapshot.away_win_probability)
                         if snapshot.away_win_probability else None),
                "spread": (float(snapshot.home_spread)
                           if snapshot.home_spread is not None else None),
                "ou": (float(snapshot.over_under)
                       if snapshot.over_under is not None else None),
                "changed_at": getattr(snapshot, "captured_at", None),
            })
            if _trace_books is not None:
                _trace_books["books"].append({
                    "book": bookmaker.get("key"),
                    "home_probability": float(snapshot.home_win_probability),
                    "snapshot_id": getattr(snapshot, "id", None),
                    "captured_at": getattr(snapshot, "captured_at", None),
                    "reading_count": getattr(snapshot, "reading_count", None),
                    "new_snapshot": bool(is_new),
                    "bookmaker_last_update": bookmaker.get("last_update"),
                })
        snapshots_processed += 1

    if snapshots_processed and getattr(event, "status", None) in ("completed", "closed"):
        from app.services.finished_event_history import invalidate_finished_event_history

        await invalidate_finished_event_history(session, [event_id])

    # ── #12938 / ruling 233: A: IN A LIVE GAME, ONLY CURRENT LINES COUNT ─────
    # A book that stops updating its in-game line stays in The Odds API's
    # response at its last price, so it used to stay in the median: UC Irvine at
    # Stanford (15350027) served Sportsbooks 81% from eight lines last moved by
    # 9:07 PM while Polymarket read 99.5% at 9:15. `live_line_is_current` is the
    # rule; below the floor the existing ruling-051 drop takes Sportsbooks out
    # of Now. Pregame is unchanged: a resting pregame line is still the book's
    # opinion.
    live_rule: Optional[dict] = None
    if quotes and _is_live_game(event, commence_time):
        now = datetime.now(timezone.utc)
        state_changed_at = await _game_state_changed_at(session, event_id, commence_time)
        quoting = len(quotes)
        quotes = [
            q for q in quotes
            if live_line_is_current(
                q["changed_at"], now=now, state_changed_at=state_changed_at
            )
        ]
        live_rule = {
            "rule": "live_current_lines",
            "window_seconds": LIVE_LINE_CURRENT_SECONDS,
            "state_changed_at": (
                state_changed_at.isoformat() if state_changed_at else None
            ),
            "quoting": quoting,
            "current": len(quotes),
        }
    for q in quotes:
        all_home_probs.append(q["home"])
        book_population.append({"book": q["book"], "home_probability": q["home"]})
        if q["away"] is not None:
            all_away_probs.append(q["away"])
        if q["spread"] is not None:
            all_spreads.append(q["spread"])
        if q["ou"] is not None:
            all_ous.append(q["ou"])
    # The page and cards build the projected final from the same current lines,
    # reading this clock from the bag instead of reading the scores again
    # (#12938, Fable option A: the card pair's read stays one statement).
    live_clock_metadata: dict = {}
    if live_rule is not None and live_rule["state_changed_at"] is not None:
        from app.utils.live_line_clock import LIVE_STATE_CLOCK_KEY
        live_clock_metadata = {LIVE_STATE_CLOCK_KEY: live_rule["state_changed_at"]}
    # The Sportsbooks number is as old as its oldest counted line (#12938):
    # dated by the poll it would claim to be fresh while built from lines that
    # stopped moving minutes ago. Pregame keeps the receipt clock.
    lines_read_at = (
        min(q["changed_at"] for q in quotes) if live_rule is not None and quotes else None
    )

    if live_rule is not None and not quotes and drop_below_floor:
        # Every quoting book has gone quiet: the same absence as ruling 051's
        # floor, reached with zero current lines. Without this the branch
        # below never runs and the last consensus stays in place, frozen.
        from app.utils.nonvenue_live_push import write_nonvenue_probability
        logger.info(
            "event %s: betting DROPPED — %d book(s) quote a moneyline, none "
            "current in a live game (#12938 / ruling 233: A)",
            event_id, live_rule["quoting"],
        )
        await write_nonvenue_probability(
            session, event, "betting", None,
            publication_writer="odds_poll",
            metadata={"betting_book_count": 0, **live_clock_metadata},
            received_at=received_at,
            evidence={
                "rule": "median",
                "floor": BETTING_BOOK_FLOOR,
                "decision": "below_floor",
                "median": None,
                "split_pair": None,
                "population": [],
                "live": live_rule,
            },
        )

    # Update opening odds with consensus across all bookmakers
    # (keeps updating on every poll while the game is scheduled).
    if all_home_probs:
        # #1841: MEDIAN, not mean. Books PULL the moneyline when a game goes out
        # of reach, and they drop out one at a time. Under a mean, the
        # "consensus" silently narrows as `len()` shrinks until it is a single
        # book — measured on event 15192596 (Red Sox @ Blue Jays, 2026-08-13):
        # 12 books at 20:55 UTC, then 3 at 21:05 (fanduel 0.0140, betmgm 0.0288,
        # rebet 0.1347), then ONE. `win_probability_sources['betting']` was left
        # at 0.1347 — one minor book's last quote, stored as the sportsbook
        # consensus, while the two sharper books still pricing it at 1-3% had
        # already dropped out. That number rendered 87-13 for a team trailing
        # 5-0 in the 9th.
        #
        # A median cannot be carried by one book among three. It is NOT a
        # complete fix on its own: with a single book left, median == that book.
        # The minimum-book-count refusal that closes the rest WAS the open policy
        # call, and Alex ruled it on 2026-08-14 — see BETTING_BOOK_FLOOR and
        # ruling 051 below. Median and floor are complements: the floor decides
        # whether we have a consensus at all, the median decides what it says.
        #
        # Same integrity question as #1844, one step upstream: that one is about
        # how a consensus is COMPARED, this one about what the consensus IS when
        # sources drop out.
        from statistics import median as _median

        avg_home = _median(all_home_probs)
        avg_away = _median(all_away_probs) if all_away_probs else (1 - avg_home)
        avg_spread = _median(all_spreads) if all_spreads else None
        avg_ou = _median(all_ous) if all_ous else None
        if update_opening:
            await _maybe_set_opening_odds(
                session, event_id,
                avg_home, avg_away,
                avg_spread, avg_ou,
                commence_time=commence_time,
                lines_fetched=lines_fetched,
            )

        # Write betting consensus to win_probability_sources so the multi-source
        # aggregation system sees it. Reuse the loaded event object (N+1 fix).
        # #1829: stamp the write time alongside the value. `betting` is the
        # source this matters most for, and for a reason visible right here —
        # `all_home_probs` is only non-empty while at least one book still
        # quotes a moneyline. Books PULL the line when a game is out of reach,
        # so this branch simply stops running and the key freezes at whatever
        # it last said, with nothing in the JSONB to admit it. That frozen
        # number is what rendered "87 - 13" for a team trailing 5-0 in the 9th.
        betting_val = round(avg_home, 4)
        _book_count = len(all_home_probs)

        # #7523: with an EVEN book count the median interpolates its two middle
        # readings, so a market caught mid-move publishes the empty space
        # between the books that have repriced and the books that have not.
        # Event 15305946 (Auxerre leading 2-1 at 85') served `betting 0.5005`
        # over six books quoting 0.164-0.934 — the midpoint of the gap, quoted
        # by none of them, rendered "50%" on the top card of Discover, and the
        # 50/50 is what fired `signal:very_close` and ranked it there.
        _split_books = median_invents_its_answer(all_home_probs)

        # #5426: a partial-coverage caller under the floor is NOT ruling 051's
        # case. Ruling 051 reads a thin book count as evidence the market
        # thinned; for a caller that asked one region for one market it is
        # evidence of nothing but the request. Leave the existing entry alone —
        # skipping the write here is the honest thing precisely because this
        # caller has not measured what ruling 051's drop would be asserting.
        _partial_under_floor = (
            _book_count < BETTING_BOOK_FLOOR and not drop_below_floor
        )

        if _partial_under_floor:
            logger.info(
                "event %s: betting LEFT AS-IS — partial-coverage caller saw "
                "%d book(s) < %d (would have written %.4f). Not ruling 051's "
                "drop: a narrow fetch's book count is not market evidence "
                "(#5426).",
                event_id, _book_count, BETTING_BOOK_FLOOR, betting_val,
            )
        elif _book_count >= BETTING_BOOK_FLOOR and _split_books is None:
            # PUBLISH ONLY WHEN BOTH REFUSALS DECLINE. The conjunction is the
            # whole branch: enough books to be a consensus (ruling 051) AND a
            # consensus they actually reached (#7523). The shared atomic writer
            # below stamps the admitted value and its clock together.
            _betting_value = betting_val
        elif _split_books is not None:
            # ── #7523: A SPLIT MARKET IS NOT A CONSENSUS EITHER ──────────────
            # Ruling 051's sentence, one case over: nothing downstream can tell
            # "the books say 50%" from "the books say 20% and 80% and we split
            # the difference". Publishing the midpoint is worse than publishing
            # nothing, because the midpoint of ANY wide split reads as an even
            # game — the single most misleading thing a live card can say, and
            # it arrives on the goal, which is the minute a reader is watching.
            #
            # So the key goes, down the same path the floor drop uses, and the
            # blend re-weights over whatever is still speaking. On the specimen
            # that is Kalshi's verified live reading and the card prints 84%.
            # `betting_book_count` is still written below, so the drop is
            # visible to a human rather than silent (ruling 051's own clause).
            #
            # The rejected cheaper fix is in `book_consensus`'s docstring:
            # `median_low` always returns a price some book quoted, and on this
            # 3/3 split it returns the STALE cluster — 20% for a team leading
            # 2-1. A real-but-superseded number is not the answer either.
            _betting_value = None
            logger.info(
                "event %s: betting DROPPED as a split market — %d books, the "
                "middle pair %.4f/%.4f disagree by %.1f points (would have "
                "written the midpoint %.4f, which no book quoted); blend "
                "re-weights over remaining sources (#7523)",
                event_id, _book_count, _split_books[0], _split_books[1],
                (_split_books[1] - _split_books[0]) * 100, betting_val,
            )
        else:
            # ── RULING 051: below its evidence floor a source is ABSENT ──────
            # Alex's ruled policy for #1841. Under the floor the sportsbook
            # consensus is DROPPED — not written, not frozen, not down-weighted.
            # The blend then re-weights over whichever sources are still fresh.
            #
            # The argument (ruling 051, and gotcha #53's best formulation):
            # nothing downstream can tell "the books say 13%" from "the books
            # SAID 13% before they stopped saying anything". Those are different
            # facts and they must not render identically. A stale value left in
            # place is indistinguishable from a live one, so the only honest
            # representation of "we no longer know" is the key's ABSENCE.
            #
            # Removal — not merely skipping the write — is the load-bearing part:
            # `betting` is very likely ALREADY in the JSONB from an earlier poll
            # when there were still enough books. Skipping would leave exactly
            # the frozen 0.1347 that rendered 87-13 for a team trailing 5-0.
            _betting_value = None
            logger.info(
                "event %s: betting DROPPED below floor — %d book(s) < %d "
                "(would have written %.4f); blend re-weights over remaining "
                "fresh sources (ruling 051 / #1841)",
                event_id, _book_count, BETTING_BOOK_FLOOR, betting_val,
            )
        # #1841: record HOW MANY books stand behind that number. A consensus of
        # one is not a consensus, and today nothing downstream can tell the
        # difference. `compute_aggregate_probability` skips keys absent from
        # SOURCE_WEIGHTS, so this is inert for the blend and readable by humans
        # and by any future weighting rule.
        #
        # INT-067 conflict resolution: #1829's `stamp_source_reading` (which
        # nests `betting` as {value, updated_at} and is the ONLY thing making
        # the hero's recency decay work) landed on master via ux-59 while this
        # branch waited. Both halves are kept — the stamp writes the reading,
        # this line adds the book count as a TOP-LEVEL sibling. Deliberately
        # not nested inside the `betting` entry: the count describes the
        # measurement, not the reading, and every reader added since #1829
        # expects that entry to hold value/updated_at.
        #
        # Ruling 051: the count is written in BOTH directions — including when
        # `betting` was just dropped. It describes the MEASUREMENT, not the
        # reading, so "0 books stand behind a value that is no longer here" is a
        # meaningful, readable statement, and it is what makes the drop visible
        # to a human rather than silent.
        #
        # #5426: the count travels WITH the value it describes. A partial caller
        # that left the value alone must not stamp its own narrower count over
        # the one standing behind the stored reading — that would make the count
        # describe a measurement the value never came from.
        if not _partial_under_floor:
            from app.utils.nonvenue_live_push import write_nonvenue_probability
            _betting_away_val = None
            _betting_draw_val = None
            if (
                _betting_value is not None
                and all_away_probs
                and 0.0 < avg_away < 1.0
                and (_betting_value + avg_away) < 0.99
            ):
                _betting_away_val = round(avg_away, 4)
                _betting_draw_val = round(1.0 - _betting_value - avg_away, 4)
            await write_nonvenue_probability(
                session, event, "betting",
                _betting_value,
                publication_writer="odds_poll",
                metadata={"betting_book_count": _book_count} | live_clock_metadata,
                received_at=received_at,
                evidence={
                    "rule": "median",
                    "floor": BETTING_BOOK_FLOOR,
                    "decision": (
                        "admitted" if _betting_value is not None
                        else "split" if _split_books is not None
                        else "below_floor"
                    ),
                    "median": avg_home,
                    "split_pair": (
                        list(_split_books) if _split_books is not None else None
                    ),
                    "population": book_population,
                    **({"live": live_rule} if live_rule is not None else {}),
                },
                # Only when the live rule dated it: every other write is unchanged.
                **({"price_read_at": lines_read_at} if lines_read_at is not None else {}),
                **(
                    {
                        "away_value": _betting_away_val,
                        "draw_value": _betting_draw_val,
                    }
                    if _betting_away_val is not None and _betting_draw_val is not None
                    else {}
                ),
                trace_inputs=None if _trace_books is None else (
                    lambda: {**_trace_books, "select_end": nonvenue_trace().clock(),
                             "upstream_clock_domain": "ODDS_API_BOOKMAKER_LAST_UPDATE"}),
            )
    elif snapshots_processed:
        # gotcha #53, in the odds pipeline: "no book quotes a moneyline" (a FACT
        # — the market has closed) and "we did not poll" (an absence) are the
        # same silence today, because both simply skip the write and leave a
        # stale `betting` in place. Naming the first one is the prerequisite for
        # ever treating them differently.
        # #12938: books that quote but are not current were handled above.
        if live_rule is not None:
            return snapshots_processed
        logger.info(
            "event %s: %d bookmaker snapshot(s) processed but NO moneyline "
            "quoted by any book — market closed, not a polling gap (#1841). "
            "The prior betting consensus is left in place and is now stale.",
            event_id, snapshots_processed,
        )

    return snapshots_processed


# MLB pre-game polling tier (issue #892) — config.
# The main _poll_all_odds loop only selects sports with a game within 6h and
# drops to h2h-only beyond 2h out, so MLB's pitcher/lineup/weather-driven line
# moves 12-48h before first pitch (on ~64% of games per the #892 eval) get
# recorded as coarse multi-hour steps. This tier densely samples that dark
# window. Hard-scoped to MLB, us region, full game markets, 30-min cadence
# (~2.48%/mo per the #892 cost sizing — do NOT add us2).
MLB_PREGAME_SPORT_KEY = "baseball_mlb"
MLB_PREGAME_WINDOW_START_H = 2    # T-2h: hand off to the "soon" tier (no overlap)
MLB_PREGAME_WINDOW_END_H = 48     # T-48h: far edge of the pre-game window
MLB_PREGAME_MIN_INTERVAL = 1740   # ~29 min floor (beat fires every 30 min)
MLB_PREGAME_REGIONS = "us"        # us ONLY — adding us2 would double the cost (#892)
MLB_PREGAME_MARKETS = "h2h,spreads,totals"  # full game markets


async def _poll_mlb_pregame():
    """Densely poll MLB game odds in the T-48h..T-2h pre-game window (issue #892).

    MLB only, full game markets (h2h+spreads+totals), us region only, every
    30 min. The window ends at T-2h precisely so it never double-polls the
    "soon" tier (0-2h, full markets, every 5 min) which takes over at T-2h.

    Double-poll guard: the main _poll_all_odds loop polls MLB (full slate, all
    upcoming games in one call) whenever an MLB game sits inside its ±6h
    lookahead. When that's true it already covers the pre-game window, so this
    task skips. It only fires when the main loop is dormant for MLB — i.e. the
    dark window where pre-game sampling is otherwise sparse. This also keeps the
    tier strictly at-or-under the sized 2.48%/mo cost.
    """
    # Quota guard: pre-game enrichment is non-essential. Skip under any
    # conservation/live-only/full-stop pressure — live polling has priority.
    guard_ok, guard_reason = check_quota_guard(
        "poll_odds", sport_key=MLB_PREGAME_SPORT_KEY
    )
    if not guard_ok or "live_only" in guard_reason or "conservation" in guard_reason:
        return {"skipped": True, "reason": f"quota_guard:{guard_reason}"}

    try:
        r = get_redis_client()
    except Exception:
        r = None

    now = datetime.now(timezone.utc)

    # Per-sport interval gate (belt-and-suspenders with the 30-min beat).
    if r:
        try:
            last_key = f"bainluck:last_pregame_poll:{MLB_PREGAME_SPORT_KEY}"
            last = r.get(last_key)
            if last and (now.timestamp() - float(last.decode())) < MLB_PREGAME_MIN_INTERVAL:
                return {"skipped": True, "reason": "interval"}
        except Exception:
            pass

    window_start = now + timedelta(hours=MLB_PREGAME_WINDOW_START_H)
    window_end = now + timedelta(hours=MLB_PREGAME_WINDOW_END_H)

    service = OddsAPIService()
    total_events = 0
    total_snapshots = 0

    async with get_task_session() as session:
        # Double-poll guard: if the main loop is active for MLB (any MLB game in
        # [-6h, +6h]), it already polls the full slate — skip to avoid redundant
        # billing and double-writes.
        main_loop_active = await session.execute(
            select(func.count(Event.id))
            .join(Sport)
            .where(
                Sport.key == MLB_PREGAME_SPORT_KEY,
                Event.status.in_(["scheduled", "live"]),
                Event.commence_time <= now + timedelta(hours=6),
                Event.commence_time >= now - timedelta(hours=6),
            )
        )
        if (main_loop_active.scalar() or 0) > 0:
            return {"skipped": True, "reason": "main_loop_active"}

        # Only spend quota when MLB actually has games in the pre-game window.
        pregame_count = await session.execute(
            select(func.count(Event.id))
            .join(Sport)
            .where(
                Sport.key == MLB_PREGAME_SPORT_KEY,
                Event.status == "scheduled",
                Event.commence_time >= window_start,
                Event.commence_time <= window_end,
            )
        )
        if (pregame_count.scalar() or 0) == 0:
            return {"skipped": True, "reason": "no_pregame_games"}

        # Full game markets, us region only (per #892 cost sizing — no us2).
        try:
            pre_used = service.last_requests_used
            events_data = await service.get_odds(
                MLB_PREGAME_SPORT_KEY,
                regions=MLB_PREGAME_REGIONS,
                markets=MLB_PREGAME_MARKETS,
            )
            received_at = datetime.now(timezone.utc).timestamp()
        except Exception as e:
            logger.warning("MLB pre-game poll failed: %s", e)
            return {"skipped": True, "reason": "api_error", "error": str(e)}

        # Record quota from response headers.
        if service.last_requests_remaining is not None:
            from app.tasks.redis_state import record_odds_api_quota
            record_odds_api_quota(
                service.last_requests_remaining,
                service.last_requests_used or 0,
                "poll_odds_pregame",
                pre_call_used=pre_used,
                sport_key=MLB_PREGAME_SPORT_KEY,
            )

        if r:
            try:
                r.set(
                    f"bainluck:last_pregame_poll:{MLB_PREGAME_SPORT_KEY}",
                    str(now.timestamp()), ex=7200,
                )
            except Exception:
                pass

        from app.services.event_registry import (
            find_or_create_event, EventIdentity, EventClaim,
        )
        snapshot_cache: dict = {}
        for event_data in events_data:
            commence_time = datetime.fromisoformat(
                event_data["commence_time"].replace("Z", "+00:00")
            )
            # The API returns the full MLB slate; only ingest games inside the
            # pre-game window so we never touch live/soon games owned by the
            # main loop (no double-write).
            if not (window_start <= commence_time <= window_end):
                continue

            identity = EventIdentity(
                sport_key=MLB_PREGAME_SPORT_KEY,
                home_team_name=event_data["home_team"],
                away_team_name=event_data["away_team"],
                commence_time=commence_time,
                # Ruling 048: NOT arm B — the Odds listing is not a dereference.
                claim=EventClaim(
                    "odds_api", event_data["id"],
                    schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE,
                ),
                commence_time_source="odds_api",
                status="scheduled",
            )
            event, was_created = await find_or_create_event(session, identity)
            if was_created:
                total_events += 1
            total_snapshots += await _ingest_event_odds(
                session, event, event_data, commence_time, snapshot_cache,
                received_at=received_at,
            )
            # #10090: the game is the transaction unit, as in `_poll_all_odds`.
            # One commit after the slate held each game's row from its
            # `betting` stamp through every later game's snapshot bookkeeping.
            # A failure now loses only the game in hand: earlier games stay.
            await session.commit()
            from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
            await publish_committed_nonvenue_frames(session)

        await session.commit()
        from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
        await publish_committed_nonvenue_frames(session)

    logger.info(
        "MLB pre-game poll: %d new events, %d snapshots in T-%dh..T-%dh window",
        total_events, total_snapshots,
        MLB_PREGAME_WINDOW_END_H, MLB_PREGAME_WINDOW_START_H,
    )
    return {
        "events": total_events,
        "snapshots": total_snapshots,
        "window_hours": [MLB_PREGAME_WINDOW_START_H, MLB_PREGAME_WINDOW_END_H],
    }


async def _poll_all_odds():
    """
    Async implementation of poll_all_odds with tiered per-sport polling.

    Tiered polling based on game proximity:
    - Live games (in progress): Poll every 60 seconds
    - Starting soon (0-2 hours): Poll every 5 minutes
    - Starting later (2-6 hours): Poll every 15 minutes
    - No games in 6 hours: Don't poll that sport

    Uses per-sport last poll times stored in Redis.
    Also fetches scores for live/completed games.
    """
    from app.tasks.excitement_index import update_live_ei as update_live_gei

    # Emergency quota guard: check overall quota level
    guard_ok, guard_reason = check_quota_guard("poll_odds")
    if not guard_ok:
        # Full stop — but priority sports may still be allowed (checked per-sport below)
        if "full_stop" in guard_reason:
            logger.info("poll_all_odds in FULL STOP — only priority sports allowed")
        else:
            logger.warning("poll_all_odds SKIPPED by quota guard: %s", guard_reason)
            return {"skipped": True, "reason": f"quota_guard:{guard_reason}"}

    # Check if we're in live-only mode (quota < QUOTA_GUARD_LIVE_ONLY)
    quota_live_only = "live_only" in guard_reason
    quota_full_stop = "full_stop" in guard_reason
    quota_conservation = quota_full_stop or "conservation" in guard_reason

    service = OddsAPIService()

    try:
        total_events = 0
        total_snapshots = 0
        all_events_data = []
        has_live_games = False
        sports_polled = 0
        sports_skipped = 0
        scores_updated = 0
        stat_model_from_poll = 0
        stat_model_priorless_deferred = 0
        stat_model_priorless_retired = 0
        # #1981: every score write refused because the row's own commence says the
        # provider id on it names a DIFFERENT game. Counted, never silent — a guard
        # whose refusals are invisible is indistinguishable from a guard that is off.
        scores_refused_stale_id = 0
        scores_refused_unverifiable = 0
        scores_unbound_id = 0
        scores_refused_resurrection = 0
        # #6056: live score writes this clockless feed stood down on because an
        # authority feed owns the running game. Same rule as the counters above —
        # an invisible refusal reads as "there was nothing to refuse" — and this
        # one doubles as the measurement of how often the two feeds were fighting.
        scores_deferred_to_authority = 0
        # #2772 / CERT-2958: FINAL tennis scores this feed refused to write
        # because no completed tennis match could have ended on them. Same rule
        # as the counters above — an invisible refusal reads as "there was
        # nothing to refuse", and this one is the only way to tell the guard
        # holding from tennis simply being out of season. It is expected to sit
        # at 0 for long stretches: the measured standing population is 26 rows
        # and none has arrived since 2026-09-01, so a NON-zero reading is the
        # interesting one and it names the writer that would have lied.
        scores_refused_illegal_tennis_final = 0
        # #7147: settled authoritative finals this pass declined to overwrite.
        # Same rule as its neighbours — a guard whose refusals are invisible
        # cannot be told from a guard that is off. Unlike the tennis counter,
        # this one is expected to be non-zero routinely: the measured
        # disagreement rate on completed ESPN-anchored rows rises with lag
        # (1.5% under a minute, 27.7% at 12-24h), so a long run of zeros on
        # evenings with finished games is the reading to distrust.
        scores_refused_settled_repoison = 0
        # #2368: score fetches the quota breaker refused. Same rule as the
        # `scores_refused_*` counters above — a guard whose refusals are
        # invisible is indistinguishable from a guard that is off, and this
        # one's whole verification is "scores contribute zero under FULL_STOP".
        scores_skipped_quota = 0

        # Get Redis client for per-sport poll tracking
        try:
            r = get_redis_client()
        except Exception:
            r = None

        # Per-game commits publish immediately through one pass-owned client.
        async with get_task_session(reuse_publication_client=True) as session:
            now = datetime.now(timezone.utc)

            # Get all sports with upcoming/live games in the next 6 hours
            lookahead_6h = now + timedelta(hours=6)

            # Query to get sports with their soonest game time
            result = await session.execute(
                select(
                    Sport.key,
                    func.min(Event.commence_time).label("soonest_game"),
                    func.bool_or(Event.status == "live").label("has_live")
                )
                .join(Event)
                .where(
                    Sport.active == True,
                    Event.status.in_(["scheduled", "live"]),
                    Event.commence_time <= lookahead_6h,
                    Event.commence_time >= now - timedelta(hours=6)
                )
                .group_by(Sport.key)
            )
            sport_data = result.all()

            # Even if no sports need odds polling, we should still check for stale events
            # and update scores for recently started games
            if not sport_data:
                # Still run staleness detection for any live events that may have ended
                stale_outcome = await detect_and_close_stale_events(session)
                await session.commit()
                from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
                await publish_committed_nonvenue_frames(session)
                return {
                    "events": 0,
                    "snapshots": 0,
                    "sports": 0,
                    "sports_skipped": 0,
                    "events_closed": stale_outcome["closed"],
                    # live/048 — the arm that used to produce nearly all of
                    # `events_closed` now suspends instead, and a count that
                    # vanished from the stats would read as an arm that stopped
                    # firing rather than one that stopped over-claiming.
                    "events_suspended": stale_outcome["suspended"],
                    "message": "No sports with games in the next 6 hours.",
                    "skipped": True,
                }

            # Set when the per-sport quota re-read reports the absolute stop
            # mid-pass. `absolute_stop` means "no exceptions, no priority sports,
            # nothing" (redis_state.check_quota_guard), so it has to halt the
            # SCORES fetch too — that block runs off its own independent query and
            # consults no quota guard at all, so breaking the odds loop alone would
            # keep spending on `get_scores` while the breaker says stop.
            absolute_stop_hit = False

            for row in sport_data:
                sport_key = row[0]
                soonest_game = row[1]
                is_live = row[2]

                # 🔴 CERT-535: THE RE-READ RUNS IN EVERY QUOTA MODE, AND IT RUNS
                # FIRST. It used to live inside `if quota_full_stop:`, so the
                # value was computed correctly and the *guard around the guard*
                # was wrong: a pass that began at `live_only_501` — or at plain
                # `ok_*` — never re-read at all, so `absolute_stop_hit` could
                # not be SET on that path. Quota can begin a pass just above the
                # 500-unit absolute stop, spend the rest on its first sport,
                # cross the line, and keep polling every remaining sport and
                # every score because only passes ALREADY classified FULL_STOP
                # bothered to look again. The faster live cadence this queue
                # shipped makes that crossing more likely, not less.
                #
                # It is also ABOVE the 404 skip on purpose: if every sport in
                # the pass is 404-cached, a re-read placed below the `continue`
                # is unreachable and the scores block spends under the breaker.
                # Ask it of the branch, not only of the value — can this even be
                # reached from the states the task actually starts in?
                #
                # `quiet=True` because this is now a per-sport read in every
                # mode, and the guard's own FULL_STOP line is CRITICAL: a dozen
                # sports at a 30 s beat would be ~50,000 CRITICAL lines a day
                # restating a state the pass already announced once at line
                # 847. This task announces what it DOES — the outer state once
                # per pass, and its own CRITICAL on the mid-pass absolute stop
                # immediately below. The return value is unaffected.
                sport_ok, sport_reason = check_quota_guard(
                    "poll_odds", sport_key=sport_key, quiet=True,
                )
                if "absolute_stop" in sport_reason:
                    # No exceptions — abandon the whole pass, not just this sport.
                    logger.critical(
                        "poll_all_odds ABSOLUTE STOP mid-pass (%s) — halting all polling",
                        sport_reason,
                    )
                    sports_skipped += 1
                    absolute_stop_hit = True
                    break
                # 🔴 THE LATCH RUNS BEFORE EVERY EARLY EXIT BELOW THE BREAK
                # (CERT-540). It used to sit under the `not sport_ok` continue,
                # which meant the ONE reading that most certainly proves the
                # breaker has tripped — a DENY — was the one reading discarded
                # without recording it. A non-priority sport reading
                # `full_stop_9000` skipped itself and told the pass nothing, so
                # the next sport's `ok_*` (quota refilled) or fail-open
                # `redis_error` re-widened a pass that had already SEEN full
                # stop, and spent the constrained API.
                #
                # Same family as CERT-523 (a floor applied below its only gate),
                # CERT-518/521 (counters that never reached the verdict) and
                # CERT-535 (a recheck behind an unreachable condition): the code
                # knew, and the thing that acts on it did not. **State is
                # recorded before control flow leaves, always** — a `continue`
                # is an exit, and an exit above an assignment deletes it.
                #
                # Monotonic — within one pass a re-read may only ADD constraint,
                # never remove it (CERT-528's rule, applied to the MODE and not
                # only to the conservation floor). `conservation_*` is returned
                # only when remaining is at or below QUOTA_GUARD_FULL_STOP
                # (redis_state.check_quota_guard), so it is a full-stop-band
                # reading like `full_stop_*` — the priority sport is simply the
                # one allowed through it.
                if "conservation" in sport_reason or "full_stop" in sport_reason:
                    quota_full_stop = True
                    quota_conservation = True
                if "live_only" in sport_reason:
                    quota_live_only = True

                if not sport_ok:
                    # A deny is a deny in every mode. Under FULL_STOP the
                    # priority filter below would also catch this; above it,
                    # nothing else would. The mode it implies is already latched.
                    sports_skipped += 1
                    continue

                # Skip sports that returned 404 (cached for 24h)
                if r:
                    try:
                        if r.get(f"bainluck:sport_404:{sport_key}"):
                            sports_skipped += 1
                            continue
                    except Exception:
                        pass

                # Determine poll interval for this sport
                if is_live or (soonest_game and soonest_game <= now):
                    # Live game - poll every 32 seconds
                    poll_interval = LIVE_POLL_INTERVAL
                    tier = "live"
                    has_live_games = True
                elif soonest_game and soonest_game <= now + timedelta(hours=2):
                    # Starting soon (0-2 hours) - poll every 5 minutes
                    poll_interval = SOON_POLL_INTERVAL
                    tier = "soon"
                else:
                    # Starting later (2-6 hours) - poll every 1 hour
                    poll_interval = LATER_POLL_INTERVAL
                    tier = "later"

                # Sport-tier multiplier: Tier 2 polls 2x slower, Tier 3 polls 4x slower.
                # Core sports (Tier 1) keep default intervals; long-tail sports poll less.
                sport_tier = SPORT_POLLING_TIERS.get(sport_key, SPORT_POLLING_DEFAULT_TIER)
                poll_interval = tier_adjusted_interval(poll_interval, tier, sport_key)

                # Quota guard: in full-stop mode, only priority sports allowed.
                #
                # 🔴 CERT-528: the per-sport re-read that used to live HERE was
                # `_, guard_reason` plus `quota_conservation = "conservation" in
                # guard_reason`. Both halves were fail-open, and the casualty
                # was the outer FULL_STOP result — the thing the task already
                # knew: the allow/deny boolean was DISCARDED, and a transient
                # Redis failure returning (True, "redis_error") ERASED the
                # conservation floor and dropped a known-constrained live sport
                # to the flat live cadence. The re-read, its deny handling and
                # its monotonic latch are all above now (CERT-535) so that a
                # pass which does NOT start in FULL_STOP still performs them.
                # What is left here is the part that is genuinely conditional on
                # the mode: who gets through it.
                if quota_full_stop:
                    if sport_key not in QUOTA_GUARD_PRIORITY_SPORTS:
                        sports_skipped += 1
                        continue
                    # In full-stop conservation, only poll live games
                    if tier != "live":
                        sports_skipped += 1
                        continue

                # Quota guard: in live-only mode, skip non-live sports entirely
                if quota_live_only and not quota_full_stop and tier != "live":
                    sports_skipped += 1
                    continue

                # 🔴 EVERY FLOOR IS APPLIED BEFORE THE ONE GATE THAT READS IT
                # (CERT-523). There is exactly one `elapsed < poll_interval`
                # check in this task, and `SPORT_MIN_POLL_INTERVALS` and
                # `QUOTA_GUARD_CONSERVATION_INTERVAL` used to be applied AFTER
                # it — so both were dead. Nothing downstream reads
                # `poll_interval`; the only thing it can affect is the skip
                # decision, and it was raised past the point where the decision
                # was taken. Live AFL gated at its tier interval and never at its
                # declared 600 s minimum, and FULL_STOP conservation never
                # slowed a live sport at all.
                #
                # That hole predates LAT-P159 and the queue's own cadence change
                # would have made it MATERIAL — a 10 s gate against a 600 s
                # declared floor, at exactly the moment quota is most
                # constrained. **Widening a rate must enumerate what the
                # widening newly admits** (LAT-P156's lesson, missed here first
                # time round and caught by CERT-523).
                #
                # `compute_effective_interval` is used rather than reimplemented:
                # it already applied the sport minimum, the conservation floor
                # and the adaptive slowdown in one place, and it was reachable
                # ONLY from its own tests — ~30 of them guarding a helper
                # production never called. Wiring it in is what makes those tests
                # mean something, and it is the remedy already written in the
                # repo (this lane's standing "grep for the problem, not the
                # remedy" rule).
                unchanged_count = 0
                if r:
                    try:
                        unchanged_raw = r.get(f"bainluck:unchanged_count:{sport_key}")
                        unchanged_count = int(unchanged_raw.decode()) if unchanged_raw else 0
                    except Exception:
                        unchanged_count = 0
                poll_interval = compute_effective_interval(
                    base_interval=poll_interval,
                    sport_key=sport_key,
                    tier=tier,
                    unchanged_count=unchanged_count,
                    quota_conservation=quota_conservation,
                )

                # Check if enough time has elapsed since last poll for this sport
                should_poll_sport = True
                if r:
                    try:
                        last_poll_key = f"bainluck:last_poll:{sport_key}"
                        last_poll = r.get(last_poll_key)
                        if last_poll:
                            last_poll_time = float(last_poll.decode())
                            elapsed = now.timestamp() - last_poll_time
                            if elapsed < poll_interval:
                                # Not enough time elapsed, skip this sport
                                should_poll_sport = False
                                sports_skipped += 1
                    except Exception:
                        pass  # If Redis fails, just poll

                if not should_poll_sport:
                    continue

                # Quota optimization: use lighter API params for non-live tiers.
                # - "later" tier: h2h only (saves 2/3 of billed requests per event)
                # - "soon"/"later" tiers: primary US bookmakers only (saves 1/2)
                # - "live" tier: full params for maximum coverage
                # - Conservation mode: always h2h + us only (even live)
                #
                # The per-sport minimum and the conservation floor USED to be
                # applied here, below the gate that is the only thing that reads
                # them (CERT-523). They now live above it, in
                # `compute_effective_interval`.
                if quota_conservation:
                    api_markets = "h2h"
                    api_regions = "us"
                elif tier == "live":
                    api_markets = "h2h,spreads,totals"
                    # Tier 1 sports get us+us2 for full bookmaker coverage;
                    # Tier 2-3 use us only to save quota.
                    api_regions = "us,us2" if sport_tier == 1 else "us"
                elif tier == "soon":
                    api_markets = "h2h,spreads,totals"
                    api_regions = "us,us2" if sport_tier == 1 else "us"
                else:  # "later" — h2h only, primary US only (saves ~83% vs live)
                    # #11286 (138: A): NFL and NBA also get spreads and totals,
                    # once an hour per league, sharing discovery's stamp.
                    from app.utils.scheduled_full_markets import scheduled_markets

                    api_markets = scheduled_markets(sport_key, r, now.timestamp())
                    api_regions = "us"

                # Per-sport region override (e.g., MLB -> us only for quota savings)
                region_override = SPORT_REGION_OVERRIDES.get(sport_key)
                if region_override and not quota_conservation:
                    api_regions = region_override

                try:
                    pre_used = service.last_requests_used
                    events_data = await service.get_odds(
                        sport_key,
                        regions=api_regions,
                        markets=api_markets,
                    )
                    received_at = datetime.now(timezone.utc).timestamp()
                    if tier == "later" and not quota_conservation:
                        from app.utils.scheduled_full_markets import (
                            SCHEDULED_FULL_MARKETS,
                            record_full_fetch,
                        )

                        if api_markets == SCHEDULED_FULL_MARKETS:
                            record_full_fetch(sport_key, r, received_at)
                    all_events_data.extend(events_data)
                    sports_polled += 1

                    # Record quota from response headers
                    if service.last_requests_remaining is not None:
                        from app.tasks.redis_state import record_odds_api_quota
                        record_odds_api_quota(
                            service.last_requests_remaining,
                            service.last_requests_used or 0,
                            "poll_odds" if tier == "live" else f"poll_odds_{tier}",
                            pre_call_used=pre_used,
                            sport_key=sport_key,
                        )

                    # Update last poll time and per-sport adaptive state in Redis
                    if r:
                        try:
                            last_poll_key = f"bainluck:last_poll:{sport_key}"
                            r.set(last_poll_key, str(now.timestamp()), ex=3600)

                            # Per-sport adaptive slowdown: track unchanged polls.
                            # Hash only the odds for this sport to detect per-sport changes.
                            sport_hash = compute_odds_hash(events_data)
                            prev_sport_hash_key = f"bainluck:odds_hash:{sport_key}"
                            unchanged_key = f"bainluck:unchanged_count:{sport_key}"
                            prev_sport_hash = r.get(prev_sport_hash_key)
                            prev_sport_hash = prev_sport_hash.decode() if prev_sport_hash else None

                            if prev_sport_hash and prev_sport_hash == sport_hash:
                                # Odds unchanged — increment counter
                                r.incr(unchanged_key)
                            else:
                                # Odds changed — reset counter
                                r.set(unchanged_key, "0", ex=7200)

                            r.set(prev_sport_hash_key, sport_hash, ex=7200)
                            r.expire(unchanged_key, 7200)
                        except Exception:
                            pass

                    # Snapshot cache to avoid N+1 queries in _create_or_update_snapshot.
                    # Accumulates across events within this sport batch.
                    snapshot_cache = {}

                    for event_data in events_data:
                        commence_time = datetime.fromisoformat(
                            event_data["commence_time"].replace("Z", "+00:00")
                        )

                        # ── Unified event matching via Event Registry ──
                        event_status = "scheduled" if commence_time > now else "live"
                        from app.services.event_registry import (
                            find_or_create_event, EventIdentity, EventClaim,
                        )
                        identity = EventIdentity(
                            sport_key=sport_key,
                            home_team_name=event_data["home_team"],
                            away_team_name=event_data["away_team"],
                            commence_time=commence_time,
                            # Ruling 048: NOT arm B — the Odds listing is not a
                            # dereference.
                            claim=EventClaim(
                                "odds_api", event_data["id"],
                                schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE,
                            ),
                            commence_time_source="odds_api",
                            status=event_status,
                        )
                        event, was_created = await find_or_create_event(
                            session, identity,
                        )
                        if was_created:
                            total_events += 1

                        # Create snapshots + opening-odds/betting consensus.
                        # Shared with the MLB pre-game tier via _ingest_event_odds
                        # so the two polling paths stay identical (issue #892).
                        total_snapshots += await _ingest_event_odds(
                            session, event, event_data, commence_time, snapshot_cache,
                            received_at=received_at,
                            # #11286 review (bot): a fetch that didn't ask for
                            # lines still writes the opening moneyline, but must
                            # not write the opening spread and total to NULL.
                            lines_fetched="spreads" in api_markets,
                        )
                        # #10090: commit AND publish this game before the next
                        # game's registry lookup and snapshot bookkeeping. The
                        # `betting` stamp is the last write `_ingest_event_odds`
                        # makes. With one commit per sport, this game's row lock
                        # and its betting frame both waited on every later game's
                        # snapshot reads and `reading_count` updates. In the
                        # real-PG gate, game B's bookkeeping blocks on a held
                        # snapshot row; on the per-sport commit, game A's venue
                        # stamp gives up at its 500 ms bound, and A's frame is
                        # not published until B finishes. Production at 03:38:29Z
                        # on 2026-10-12 recorded a venue `UPDATE events` waiting
                        # behind an odds pass that was idle in transaction after
                        # `UPDATE odds_snapshots`. That statement's event id was a
                        # bound parameter, so which game it was is not known.
                        # The game is now the transaction unit. The error unit is
                        # still the sport: a failed game rolls back only its own
                        # writes, and the `except` below ends that sport. Publish
                        # pops what `after_commit` confirmed, so each frame is
                        # sent once and a rolled-back frame is never sent.
                        await session.commit()
                        from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
                        await publish_committed_nonvenue_frames(session)

                    # #837: release this sport's rows BEFORE the next sport's
                    # network call. `_ingest_event_odds` has just updated every
                    # one of its games' `events` rows, and one commit at the end
                    # of the pass held those locks through every later Odds API
                    # and scores call. The live stamp gives up after 500 ms and
                    # re-queues, so the pass's whole network time turned into
                    # price delay on each live game (live/583's after-check).
                    # Nothing later in the pass needs these writes uncommitted.
                    await session.commit()
                    from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
                    await publish_committed_nonvenue_frames(session)

                except Exception as e:
                    # #837 — a failed statement (the 40P01 be29398d lost at
                    # 03:05:27Z) leaves the transaction aborted, and `continue`
                    # carried it into every later sport: each logged
                    # PendingRollbackError and the pass died at the scores
                    # query. Sports and games committed above are kept.
                    await _rollback_quietly(session)
                    # Cache 404 sports to avoid retrying for 24h
                    if hasattr(e, "response") and getattr(e.response, "status_code", 0) == 404:
                        logger.info("Sport %s returned 404, skipping for 24h", sport_key)
                        if r:
                            try:
                                r.set(f"bainluck:sport_404:{sport_key}", "1", ex=86400)
                            except Exception:
                                pass
                    else:
                        logger.warning("Error polling %s: %s", sport_key, e)
                    continue

            # 🔴 THE BOUNDARY RE-READ (CERT-541). `absolute_stop_hit` could only
            # ever be set by a guard read taken BEFORE an odds call — so if the
            # LAST (or only) odds response is the one whose recorded
            # `remaining` crosses the 500-unit absolute stop, there is no next
            # sport left to observe it, and the scores loop spends again after
            # the system has recorded "no exceptions, no priority sports,
            # nothing". A one-sport pass leaks every time.
            #
            # The guard has to be on the CONSUMING path, not merely upstream of
            # it. `record_odds_api_quota` has already written every response's
            # reading by the time the loop exits, so one read here sees the
            # whole pass — including its own last call.
            #
            # `quiet=True`: this task announces what it DOES, immediately below.
            if not absolute_stop_hit:
                _boundary_ok, boundary_reason = check_quota_guard(
                    "poll_odds", quiet=True,
                )
                if "absolute_stop" in boundary_reason:
                    logger.critical(
                        "poll_all_odds ABSOLUTE STOP reached by the pass's own last "
                        "odds call (%s) — skipping the scores fetch",
                        boundary_reason,
                    )
                    absolute_stop_hit = True

            # Fetch scores for sports with events that have started.
            # Rate-limited per-sport: ESPN-matched sports already get scores every
            # 60s from ESPN sync, so we only need the Odds API scores as a backup
            # for non-ESPN sports and for status transitions (completed detection).
            # 5-minute interval keeps scores fresh without burning quota every 30s.
            SCORE_FETCH_INTERVAL = 300  # 5 minutes per sport
            sports_needing_scores = await session.execute(
                select(Sport.key)
                .join(Event)
                .where(
                    Sport.active == True,
                    Event.commence_time <= now,
                    Event.commence_time >= now - timedelta(days=3),
                    Event.status.in_(["scheduled", "live", "completed", "closed"]),
                )
                .distinct()
            )
            sports_for_scores = [row[0] for row in sports_needing_scores.all()]

            if absolute_stop_hit:
                # The breaker said stop with no exceptions; scores are Odds API
                # calls like any other.
                sports_for_scores = []

            from app.utils.sport_keys import ESPN_SPORT_MAPPING

            # Skip score fetching for ESPN-mapped sports where ALL recent
            # events have espn_event_id (ESPN already provides scores faster).
            #
            # 🔴 #3285 — THIS SKIP-SET COST 24 SECONDS OF EVERY PASS TO DECIDE A
            # SKIP. It used to be a `for` loop issuing one COUNT per ESPN-mapped
            # sport, eagerly, before any sport had passed its cadence gate.
            # Measured on production 2026-09-05 (EXPLAIN ANALYZE): 11 ESPN-mapped
            # sports were in `sports_for_scores`, and each COUNT took ~2.2 s and
            # touched ~190,000 shared blocks to return a count of 2. The planner
            # cannot push `sports.key` into the index — the plan applies it as a
            # nested-loop Join Filter — so every call re-scanned the WHOLE 3-day
            # scheduled/live event population and threw away the other sports.
            # 11 x 2.2 s = ~24 s per pass, which is most of the gap between the
            # 15.1 s pass measured on 08-31 and the 71 s mean measured on 09-05.
            # It also explains the *shape* of the regression: the cost is
            # O(espn_sports x all_events_3d), so it grew super-linearly when the
            # US Open and the NFL season landed inside the window.
            #
            # Two changes, both of which have to hold or the cost comes back:
            #   1. ONE grouped query for every candidate sport instead of N.
            #      Same 190k-block scan, paid once (~2.3 s measured) not 11 times.
            #   2. Computed LAZILY, below the cadence gate. Scores are on a 300 s
            #      per-sport cadence against a 30 s beat, so on ~9 passes in 10 no
            #      sport is due and this now costs exactly nothing.
            # Never restore an eager per-sport COUNT here: the skip is cheaper than
            # the question, and the question was being asked of every sport whether
            # or not it could possibly act on the answer.
            espn_covered_sports: set[str] | None = None

            async def _get_espn_covered_sports() -> set[str]:
                """The ESPN-mapped sports whose recent events ALL carry an espn_id.

                Computed at most once per pass, on first demand. One grouped query
                over every candidate, not one per sport.
                """
                nonlocal espn_covered_sports
                if espn_covered_sports is not None:
                    return espn_covered_sports

                candidates = [
                    key for key in sports_for_scores if key in ESPN_SPORT_MAPPING
                ]
                if not candidates:
                    espn_covered_sports = set()
                    return espn_covered_sports

                unmatched_rows = await session.execute(
                    select(Sport.key, func.count(Event.id))
                    .join(Event, Event.sport_id == Sport.id)
                    .where(
                        Sport.key.in_(candidates),
                        Event.commence_time <= now,
                        Event.commence_time >= now - timedelta(days=3),
                        Event.status.in_(["scheduled", "live"]),
                        Event.espn_id.is_(None),
                    )
                    .group_by(Sport.key)
                )
                # 🔴 The zero is STRUCTURAL: a sport with no unmatched events
                # produces no row at all, and "covered" is exactly that case. So
                # the covered set is derived by subtraction from the CANDIDATE
                # list — never by reading `== 0` off the returned rows, which can
                # never contain a zero and would make the set permanently empty.
                has_unmatched = {
                    key for key, count in unmatched_rows.all() if (count or 0) > 0
                }
                espn_covered_sports = set(candidates) - has_unmatched
                return espn_covered_sports

            for sport_key in sports_for_scores:
                # 🔴 THE SAME CLASS, ONE LEVEL DOWN — and it is closed here
                # rather than waited for. The boundary read above sees the odds
                # loop's last call, but `get_scores` calls are Odds API calls
                # too and they also record quota, so a scores response can be
                # the one that crosses the absolute stop and every remaining
                # score in the same pass would spend past it. Nine blocks on
                # this branch have all been "the guard is upstream of the
                # consuming path instead of ON it"; a re-read placed only at the
                # boundary is upstream of THIS loop.
                #
                # It is FIRST in the body for the same reason the odds loop's
                # is: below the ESPN-covered or 404 `continue`, it is
                # unreachable for exactly the passes that take them.
                # `quiet=True` — the task announces what it does, immediately.
                score_ok, score_reason = check_quota_guard(
                    "poll_odds", sport_key=sport_key, quiet=True,
                )
                if "absolute_stop" in score_reason:
                    logger.critical(
                        "poll_all_odds ABSOLUTE STOP mid-scores (%s) — halting the "
                        "remaining score fetches",
                        score_reason,
                    )
                    absolute_stop_hit = True
                    break

                # 🔴 THE OTHER TWO BANDS (#2368). This read was already the whole
                # guard, and only `absolute_stop` was acted on — the allow/deny
                # boolean was `_score_ok`, DISCARDED. So FULL_STOP, the state that
                # skips every non-priority sport in the odds loop above, reached
                # this loop and did nothing: scores kept fetching for every sport
                # with a recent event, at the exact moment quota is scarcest. The
                # breaker was half a breaker. It is the same casualty the comment
                # at the odds loop's re-read describes (CERT-528) — "the code knew,
                # and the thing that acts on it did not" — one loop further down.
                #
                # The tiering is NOT a new policy invented here. `check_quota_guard`
                # already computes it for `poll_odds`: under FULL_STOP it returns
                # (False, "full_stop_*") for a non-priority sport and
                # (True, "conservation_*") for a priority one, and under LIVE_ONLY
                # it allows. The decision was already made upstream and thrown away,
                # so honouring the boolean IS the fix.
                #
                # Monotonic, exactly as the odds loop latches it above: within one
                # pass a re-read may only ADD constraint, never remove it. Without
                # the latch a transient (True, "no_redis") here would erase a
                # FULL_STOP the odds loop had already established and spend on
                # every sport — CERT-528's defect, reachable through this loop.
                if "conservation" in score_reason or "full_stop" in score_reason:
                    quota_full_stop = True

                if not score_ok:
                    scores_skipped_quota += 1
                    continue

                # The latched mode outlives a fail-open re-read.
                #
                # Scores are deliberately NOT also gated on a live tier the way the
                # odds loop gates its priority sports (`tier != "live"`). A score
                # fetch is what turns a `live` event into `completed`; withholding
                # it from a priority sport strands the event mid-flight, which is a
                # settled-means-settled regression that costs the user more than the
                # quota it saves. LIVE_ONLY allows scores for the same reason — they
                # are the cheap half and they are the completion signal.
                if quota_full_stop and sport_key not in QUOTA_GUARD_PRIORITY_SPORTS:
                    scores_skipped_quota += 1
                    continue

                # Skip sports that returned 404 (cached for 24h)
                if r:
                    try:
                        if r.get(f"bainluck:sport_404:{sport_key}"):
                            continue
                    except Exception:
                        pass

                # Per-sport rate limiting for score fetches
                if r:
                    try:
                        last_score_key = f"bainluck:last_score_fetch:{sport_key}"
                        last_score = r.get(last_score_key)
                        if last_score:
                            elapsed = now.timestamp() - float(last_score.decode())
                            if elapsed < SCORE_FETCH_INTERVAL:
                                continue
                    except Exception:
                        pass

                # #3285 — ORDER IS THE WHOLE POINT. This check used to sit ABOVE
                # the two Redis skips; it is below them now so that the ~2.3 s
                # query behind it is only ever paid by a pass that has at least
                # one sport genuinely due for a score fetch. Every predicate
                # between the quota guard and here is a side-effect-free
                # `continue`, so reordering them changes which passes pay, never
                # which sports fetch. The quota guard stays FIRST in the body —
                # that ordering is load-bearing (CERT-528/535/541) and did not
                # move.
                if sport_key in await _get_espn_covered_sports():
                    continue

                try:
                    pre_used = service.last_requests_used
                    scores_data = await service.get_scores(
                        sport_key, days_from=ODDS_SCORES_LOOKBACK.days
                    )
                    # #4571: when THIS sport's scores were read — the clock
                    # every score below is stamped with.
                    _scores_read_at = datetime.now(timezone.utc)

                    # Track score API quota usage
                    if service.last_requests_remaining is not None:
                        from app.tasks.redis_state import record_odds_api_quota
                        record_odds_api_quota(
                            service.last_requests_remaining,
                            service.last_requests_used or 0,
                            "score_fetch",
                            pre_call_used=pre_used,
                            sport_key=sport_key,
                        )

                    # Record last fetch time for rate limiting
                    if r:
                        try:
                            r.set(f"bainluck:last_score_fetch:{sport_key}", str(now.timestamp()), ex=3600)
                        except Exception:
                            pass

                    # Pre-load events for score updates to avoid N+1
                    _score_ext_ids = [s.get("id") for s in scores_data if s.get("id")]
                    _score_events_by_ext = {}
                    if _score_ext_ids:
                        _score_result = await session.execute(
                            select(Event).where(Event.external_id.in_(_score_ext_ids))
                        )
                        for _se in _score_result.scalars().all():
                            _score_events_by_ext[_se.external_id] = _se

                    for score_index, score_event in enumerate(scores_data):
                        # Release the previous game's score/model writes before
                        # another game's database work can hold them (#10090).
                        # The task session keeps rows on commit. Commit failures
                        # escape to the sport rollback below, before an expired
                        # batch-loaded sibling can be read.
                        if score_index:
                            await session.commit()
                            from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
                            await publish_committed_nonvenue_frames(session)
                        try:
                            external_id = score_event.get("id")
                            is_completed = score_event.get("completed", False)

                            # Parse scores from the API response
                            event_scores = score_event.get("scores")
                            # #12379: the scores feed flips home/away the way the
                            # odds feed does (#8530), and each score is read off
                            # the FEED's home_team, so a flip put every score on
                            # the other club: San Diego St 66, Colorado 77 for a
                            # game San Diego State won 77-66 (15343426 flipped
                            # mid-game, 32-14 to 17-33). The scores are listed by
                            # NAME, so orienting the two names to the row is the
                            # whole fix, exactly as it is for the prices.
                            _score_row = _score_events_by_ext.get(external_id)
                            if _score_row is not None:
                                score_event = _orient_feed_to_row(
                                    score_event,
                                    _score_row.home_team_name,
                                    _score_row.away_team_name,
                                )
                            home_team = score_event.get("home_team")
                            away_team = score_event.get("away_team")

                            # Find scores for home and away teams
                            home_score = None
                            away_score = None

                            if event_scores is not None and len(event_scores) > 0:
                                for team_score in event_scores:
                                    score_str = team_score.get("score")
                                    # Safely parse score - handles empty strings, None, non-numeric
                                    # Note: score of 0 is valid and should be stored
                                    try:
                                        if score_str is not None and score_str != "":
                                            score_val = int(score_str)
                                        else:
                                            score_val = None
                                    except (ValueError, TypeError):
                                        score_val = None

                                    team_name = team_score.get("name")
                                    if team_name == home_team:
                                        home_score = score_val
                                    elif team_name == away_team:
                                        away_score = score_val

                            # Determine status from scores API response.
                            # CRITICAL: Only set "live" if the event has actually started.
                            # The Scores API returns upcoming events with completed=False,
                            # which would incorrectly set scheduled games to "live".
                            score_commence_str = score_event.get("commence_time")
                            if score_commence_str:
                                try:
                                    score_commence = datetime.fromisoformat(
                                        score_commence_str.replace("Z", "+00:00")
                                    )
                                except (ValueError, TypeError):
                                    score_commence = None
                            else:
                                score_commence = None

                            # #1981 — THE GUARD. Everything below this point writes to a
                            # row we found BY `external_id`, so `external_id` cannot also
                            # be the evidence that the row is the right one; that is
                            # circular, and it is exactly how this site stamped the
                            # previous night's final onto the next night's game every
                            # SCORE_FETCH_INTERVAL seconds. The row's OWN commence_time is
                            # the independent signal, so ask it: is the id on this row
                            # still current?
                            #
                            # Ruling (b)(2), queue 371: the writer owns `external_id`
                            # currency — it re-verifies, re-binds, or nulls a stale id; it
                            # never compares against one. This site takes the RE-VERIFY
                            # arm and refuses. It deliberately does NOT re-bind or null
                            # here: `events.external_id` is UNIQUE, so nulling a stale id
                            # with no replacement makes the next discovery pass create a
                            # duplicate of a game that is on tonight's slate, and re-binding
                            # is an attended repair with a reviewed population and an Alex
                            # MC (#1981 cleanup, queue 371 item 5) — not something a 300s
                            # poller does to production rows unwatched.
                            event_obj = _score_events_by_ext.get(external_id)
                            currency = external_id_currency(
                                event_obj.commence_time if event_obj else None,
                                score_commence,
                                row_found=event_obj is not None,
                            )
                            if currency is not IdCurrency.CURRENT:
                                if currency is IdCurrency.STALE:
                                    scores_refused_stale_id += 1
                                    logger.warning(
                                        "#1981 refused score write: external_id %s is STALE on "
                                        "event %s (row commence %s) — provider record is %s @ %s, "
                                        "start %s. No write made; the stale binding needs the "
                                        "attended repair.",
                                        external_id,
                                        event_obj.id,
                                        event_obj.commence_time,
                                        away_team,
                                        home_team,
                                        score_commence,
                                    )
                                elif currency is IdCurrency.UNVERIFIABLE:
                                    scores_refused_unverifiable += 1
                                    logger.warning(
                                        "#1981 refused score write: cannot verify external_id %s "
                                        "on event %s — row commence %s, provider start %s. A check "
                                        "that could not run is not a check that passed.",
                                        external_id,
                                        event_obj.id,
                                        event_obj.commence_time,
                                        score_commence,
                                    )
                                else:  # UNBOUND — no row of ours holds this provider id
                                    scores_unbound_id += 1
                                continue

                            if is_completed and (not score_commence or score_commence <= now):
                                event_status = "completed"
                            elif is_completed and score_commence and score_commence > now:
                                event_status = None
                            elif score_commence and score_commence <= now:
                                event_status = "live"
                            elif home_score is not None and away_score is not None:
                                event_status = "live"
                            else:
                                event_status = None

                            # live/042: a venue's "still quoting it" is not a
                            # state signal. `completed: false` on a row that is
                            # ALREADY settled is the resurrection half of the
                            # stuck-live loop — it re-opens the row and leaves
                            # `completed_at` behind, so the reader gets a match
                            # that is live and finished at once. Production ran
                            # the experiment: event 15293808's ticks stopped at
                            # 12:21, the net closed it at 13:37, and this writer
                            # flipped it back to `live` by 14:55 with the
                            # fabricated completion still on the row.
                            #
                            # A `suspended` row is deliberately NOT refused
                            # (live/048): it is not settled and carries no
                            # completion, so the scores feed — rung 3 of the
                            # ladder — may promote it straight back to live when
                            # play resumes. The score write below is untouched
                            # either way, and #1201's authority un-settle (which
                            # clears `completed_at` in the same write) still
                            # reopens a genuine replay.
                            if event_status == "live" and venue_live_write_is_a_resurrection(
                                event_obj.status, event_obj.completed_at
                            ):
                                scores_refused_resurrection += 1
                                logger.warning(
                                    "live/042 refused venue resurrection: event %s (%s vs %s) "
                                    "is %s with completed_at=%s, and the Odds scores feed "
                                    "reports completed=false. Status left settled; only the "
                                    "authority feed un-settles (#1201).",
                                    event_obj.id, event_obj.home_team_name,
                                    event_obj.away_team_name, event_obj.status,
                                    event_obj.completed_at,
                                )
                                event_status = None

                            update_values = {}
                            if event_status is not None:
                                update_values["status"] = event_status
                            if event_status == "completed" and not event_obj.completed_at:
                                update_values["completed_at"] = now

                            # ── #6056: THE CLOCKLESS FEED DOES NOT OVERWRITE A
                            # RUNNING GAME ────────────────────────────────────
                            #
                            # The block ~40 lines below already refuses to run
                            # the stat model on a row with an `espn_id`, and
                            # says why in as many words: "Running both paths
                            # causes oscillation: ESPN sync writes from ESPN
                            # scores, odds_polling writes from Odds API scores
                            # with stale ESPN clock data, and they fight." That
                            # judgement was never applied to the SCORE write
                            # three lines up, so the two feeds have gone on
                            # fighting over `home_score` itself — measured on
                            # production 2026-09-14 (#6056), a reader watching
                            # the Giants–Cowboys page saw a point un-score
                            # itself and a touchdown vanish for a minute.
                            #
                            # The sibling guard in `game_state.py` orders the
                            # two feeds that DO carry a clock (ESPN, StatPal) by
                            # position in game time and refuses the one that is
                            # behind. This feed carries no clock and no period,
                            # so it cannot be placed on that scale at all —
                            # there is no observation to compare, only a number.
                            # Hence a precedence rule rather than an ordering:
                            # while a game is running and an authority feed is
                            # attached to the row, the clockless feed does not
                            # get to move the score.
                            #
                            # SCOPED AS TIGHTLY AS THE DEFECT. It holds only
                            # while `event_status == "live"` and only on rows
                            # that HAVE an `espn_id`. A row ESPN does not cover
                            # (most college football, handball, the smaller
                            # soccer leagues — where this feed is the only score
                            # writer there is) is untouched, and so is the write
                            # that lands a FINAL score, which is the one case
                            # where this feed being the only one to notice
                            # matters more than the flicker.
                            _clockless_write_would_fight = (
                                clockless_write_defers_to_authority(
                                    event_status, event_obj.espn_id
                                )
                            )
                            if _clockless_write_would_fight and (
                                home_score is not None or away_score is not None
                            ):
                                scores_deferred_to_authority += 1

                            # #2772 / CERT-2958: and this feed does not get to
                            # state a FINAL tennis score no tennis match could
                            # end on.
                            #
                            # `espn_sync` withdraws those scores once every 60
                            # seconds, but this writer sets `status='completed'`
                            # and the score in the SAME update (see the
                            # `event_status` block above), every five minutes,
                            # and the deferral immediately above it is
                            # `status == "live" and bool(espn_id)` — which is
                            # False for a completed row with or without an
                            # anchor, and tennis rows have no anchor at all
                            # (30,199 rows, zero `espn_id`). A cleanup racing an
                            # unrefused writer is a race the READER loses: the
                            # withdrawal only ever arrives second, so `0 - 0` on
                            # a finished match is visible for up to a minute out
                            # of every five. Refusing here is what makes the
                            # withdrawal's guarantee hold continuously instead
                            # of on average.
                            #
                            # THE EFFECTIVE STATUS, NOT THE COMPUTED ONE.
                            # `event_status` is None whenever this pass is not
                            # changing the status, and a row that is ALREADY
                            # completed is exactly the row most at risk — it
                            # would slip through a check that read the computed
                            # value alone.
                            #
                            # AND THE EFFECTIVE SCORE PAIR, NOT THE PAYLOAD
                            # (CERT-2963). The two writes below are INDEPENDENT
                            # statements, so a payload carrying one side lands
                            # on top of whatever the row already holds: stored
                            # `2-0` plus an incoming `home=1` stores `1-0`,
                            # which is impossible, while the payload alone reads
                            # as "one side missing, not a claim". The stored
                            # halves are handed over so the judgment is about
                            # the pair the row will HOLD. `event_obj` is the
                            # pre-write row — this task writes through Core, so
                            # nothing has refreshed it.
                            #
                            # THE SCORE IS REFUSED AND THE STATUS IS NOT, the
                            # same trade the withdrawal arm makes: a match that
                            # finished, finished, and the honest rendering of a
                            # score we cannot support is no score.
                            #
                            # Imported in-function, like every other reach into
                            # the tennis anchor rail from a task module: the
                            # rail pulls `app.services.espn_tennis` in behind
                            # it.
                            from app.utils.espn_tennis_anchor import (
                                tennis_final_score_write_is_refused,
                            )

                            _illegal_tennis_final = (
                                tennis_final_score_write_is_refused(
                                    sport_key=sport_key,
                                    event_status=(
                                        event_status
                                        if event_status is not None
                                        else event_obj.status
                                    ),
                                    home_score=home_score,
                                    away_score=away_score,
                                    stored_home_score=event_obj.home_score,
                                    stored_away_score=event_obj.away_score,
                                )
                            )
                            if _illegal_tennis_final:
                                scores_refused_illegal_tennis_final += 1
                                logger.info(
                                    "#2772 refusing an illegal tennis FINAL "
                                    "score at the writer: event %s (%s vs %s) "
                                    "would be %s holding %s-%s, which no "
                                    "completed tennis match could end on "
                                    "(payload %s-%s over stored %s-%s). "
                                    "Score declined; status left alone.",
                                    event_obj.id,
                                    event_obj.home_team_name,
                                    event_obj.away_team_name,
                                    event_status or event_obj.status,
                                    (
                                        home_score
                                        if home_score is not None
                                        else event_obj.home_score
                                    ),
                                    (
                                        away_score
                                        if away_score is not None
                                        else event_obj.away_score
                                    ),
                                    home_score,
                                    away_score,
                                    event_obj.home_score,
                                    event_obj.away_score,
                                )

                            # ── #7147 / CERT-3145: AND IT DOES NOT WRITE A
                            # SETTLED FINAL BACK OVER AN AUTHORITY'S ─────────
                            #
                            # The #6056 deferral two blocks up holds only while
                            # `status == "live"`, and says why `completed` is
                            # excluded: the write that LANDS a final must never
                            # be withheld. True — but landing a final on a row
                            # that holds none and OVERWRITING one an
                            # ESPN-anchored row already holds are two different
                            # writes, and the single word `completed` was
                            # letting both through.
                            #
                            # Measured 2026-09-19: event 15313146 was repaired
                            # to ESPN's 7-3 at 22:37Z and was serving 7-2 again
                            # by 23:15:07Z with a fresh `score_history` row. The
                            # #7147 cleanup deletes the residue; without this
                            # the writer just puts it back, so the repair is a
                            # sweep and not a fix.
                            #
                            # Effective status and effective PAIR, for the two
                            # reasons the tennis arm above already states:
                            # `event_status` is None on a pass that is not
                            # changing the status — and a row that is ALREADY
                            # completed is exactly the row at risk — while the
                            # two score writes below are independent, so a
                            # one-sided payload lands on the stored other half.
                            _repoisons_settled_final = (
                                clockless_write_repoisons_a_settled_final(
                                    event_status=(
                                        event_status
                                        if event_status is not None
                                        else event_obj.status
                                    ),
                                    espn_id=event_obj.espn_id,
                                    home_score=home_score,
                                    away_score=away_score,
                                    stored_home_score=event_obj.home_score,
                                    stored_away_score=event_obj.away_score,
                                )
                            )
                            if _repoisons_settled_final:
                                scores_refused_settled_repoison += 1
                                logger.info(
                                    "#7147 refusing to overwrite a settled "
                                    "authoritative final: event %s (%s vs %s) "
                                    "holds %s-%s with espn_id %s; payload "
                                    "%s-%s would make it %s-%s. Score "
                                    "declined; status left alone.",
                                    event_obj.id,
                                    event_obj.home_team_name,
                                    event_obj.away_team_name,
                                    event_obj.home_score,
                                    event_obj.away_score,
                                    event_obj.espn_id,
                                    home_score,
                                    away_score,
                                    (
                                        home_score
                                        if home_score is not None
                                        else event_obj.home_score
                                    ),
                                    (
                                        away_score
                                        if away_score is not None
                                        else event_obj.away_score
                                    ),
                                )

                            _skip_score_write = (
                                _clockless_write_would_fight
                                or _illegal_tennis_final
                                or _repoisons_settled_final
                            )
                            if home_score is not None and not _skip_score_write:
                                update_values["home_score"] = home_score
                            if away_score is not None and not _skip_score_write:
                                update_values["away_score"] = away_score

                            # #4571 — THIS WRITER STATED A SCORE, SO IT SIGNS IT.
                            #
                            # Merged into the SAME `update_values` as the score
                            # itself, so the stamp and the number it describes
                            # land in one UPDATE: no window where the row holds
                            # an Odds API score under another writer's stamp.
                            # Stamped on CONFIRMATION (an unchanged score is
                            # still a read), but only for the pair this pass
                            # actually stores — a score any guard above declined
                            # is not one this writer may date. The clock is this
                            # sport's scores READ, never the pass-entry `now`.
                            #
                            # The two sides land independently, so a one-sided
                            # payload can move the tuple without confirming it:
                            # the helper clears the stamp in that UPDATE rather
                            # than leave another reading's age on the new pair.
                            #
                            # AGAINST THE ROW AT THE WRITE, NOT `event_obj`. The
                            # UPDATE below is by primary key only — it does not
                            # re-assert the loaded score — so another writer can
                            # commit a different whole score in between. Judged
                            # against the loaded pair, "unchanged" would keep
                            # that writer's stamp on the score this one puts
                            # back (Sol a552 review). The `_at_row` helper asks
                            # the row itself, inside the same statement.
                            update_values.update(
                                score_write_stamp_values_at_row(
                                    source=SCORE_SOURCE_ODDS,
                                    observed_at=_scores_read_at,
                                    writes=update_values,
                                    reading=(home_score, away_score),
                                    may_confirm=not _skip_score_write,
                                )
                            )

                            # Record score snapshot if scores changed.
                            #
                            # #6056: and only if we actually wrote it. A snapshot
                            # of a score this pass declined to store would put a
                            # number in the Score Differential chart that the
                            # event row never held — and `score_snapshots` is the
                            # table the reversion was DIAGNOSED from, so a
                            # deferred write leaving a row here would poison the
                            # only record of who writes what.
                            #
                            # #2772 reads the same sentence: a REFUSED illegal
                            # tennis final is a score this pass declined to
                            # store, so it is declined here too. Both reasons
                            # are carried by `_skip_score_write` rather than
                            # re-listing them, so a third reason to decline
                            # cannot reach the chart by being forgotten on this
                            # line.
                            if (
                                home_score is not None
                                and away_score is not None
                                and not _skip_score_write
                            ):
                                old_home = event_obj.home_score
                                old_away = event_obj.away_score
                                if old_home != home_score or old_away != away_score:
                                    # Score changed - record a snapshot
                                    score_snap = ScoreSnapshot(
                                        event_id=event_obj.id,
                                        home_score=home_score,
                                        away_score=away_score,
                                    )
                                    session.add(score_snap)

                            if update_values:
                                # Write to the row we VERIFIED, by primary key. Addressing
                                # the UPDATE by `external_id` again would re-open the gap
                                # the guard just closed: the row checked and the row written
                                # would be joined by nothing but the id under suspicion.
                                await session.execute(
                                    Event.__table__.update()
                                    .where(Event.id == event_obj.id)
                                    .values(**update_values)
                                )
                            scores_updated += 1

                            # Compute stat model for live events WITHOUT an ESPN link.
                            # Events with espn_id get stat_model from ESPN sync
                            # (which has authoritative clock/period data). Running
                            # both paths causes oscillation: ESPN sync writes from
                            # ESPN scores, odds_polling writes from Odds API scores
                            # with stale ESPN clock data, and they fight.
                            if (
                                event_obj
                                and event_status == "live"
                                and not event_obj.espn_id
                                and home_score is not None
                                and away_score is not None
                                and (event_obj.game_clock or event_obj.period or event_obj.commence_time)
                                and not live_write_is_premature(
                                    getattr(event_obj, "commence_time", None),
                                    now,
                                    grace=timedelta(0),
                                )
                            ):
                                try:
                                    from app.utils.win_probability import (
                                        compute_statistical_win_prob,
                                        model_pregame_spread,
                                        priorless_model_defers_to_market,
                                    )

                                    # Not baseball's run line (#8613).
                                    pregame_spread = model_pregame_spread(
                                        sport_key, event_obj.opening_home_spread
                                    )

                                    # #8522: no prior and a market on the row —
                                    # leave the headline to the market.
                                    if priorless_model_defers_to_market(
                                        pregame_spread,
                                        event_obj.opening_home_probability,
                                        event_obj.win_probability_sources,
                                    ):
                                        stat_model_priorless_deferred += 1
                                        # ...and drop the reading written before
                                        # the market arrived, or it stays frozen
                                        # on the headline.
                                        from app.utils.espn_helpers import (
                                            retire_priorless_stat_model,
                                        )

                                        if await retire_priorless_stat_model(
                                            session, event_obj, mirror_orm=False
                                        ):
                                            stat_model_priorless_retired += 1
                                        continue

                                    stat_wp = compute_statistical_win_prob(
                                        home_score=home_score,
                                        away_score=away_score,
                                        clock=event_obj.game_clock,
                                        period=event_obj.period,
                                        sport_key=sport_key,
                                        pregame_spread=pregame_spread,
                                        commence_time=event_obj.commence_time,
                                        # The ESPN writer's prior too (#8613:
                                        # baseball's only prior is the price).
                                        opening_home_probability=(
                                            float(event_obj.opening_home_probability)
                                            if event_obj.opening_home_probability is not None
                                            else None
                                        ),
                                    )
                                    if stat_wp is not None:
                                        from app.utils.nonvenue_live_push import write_nonvenue_probability
                                        await write_nonvenue_probability(
                                            session, event_obj, "stat_model", round(stat_wp, 4),
                                            publication_writer="odds_poll",
                                            trace_inputs=lambda: {
                                                "model_inputs": "odds_poll",
                                                "home_score": home_score,
                                                "away_score": away_score,
                                                "clock": event_obj.game_clock,
                                                "period": event_obj.period,
                                                "pregame_spread": pregame_spread,
                                            },
                                        )

                                        stat_snap, is_new = await _create_or_update_win_prob_snapshot(
                                            session,
                                            event_id=event_obj.id,
                                            source="stat_model",
                                            home_win_probability=round(stat_wp, 4),
                                            away_win_probability=round(1.0 - stat_wp, 4),
                                            game_state={
                                                "clock": event_obj.game_clock,
                                                "period": event_obj.period,
                                                "home_score": home_score,
                                                "away_score": away_score,
                                                "pregame_spread": pregame_spread,
                                                "source": "odds_poll",
                                                "time_source": "espn" if event_obj.game_clock else "wall_clock",
                                            },
                                            is_completed=(
                                                getattr(event_obj, "status", None) in ("completed", "closed")
                                            ),
                                            commence_time=getattr(event_obj, "commence_time", None),
                                            # #10673: live-only arm (gated on
                                            # `event_status == "live"` above).
                                            max_gap_seconds=STAT_MODEL_LIVE_HEARTBEAT_S,
                                        )
                                        if is_new:
                                            session.add(stat_snap)
                                        stat_model_from_poll += 1
                                except Exception as e:
                                    logger.warning(f"stat_model in odds poll failed for event {event_obj.id}: {e}")
                                    if isinstance(e, DBAPIError):
                                        raise

                        except Exception as e:
                            logger.warning("Error updating score for event %s: %s", score_event.get('id'), e)
                            # PostgreSQL can answer COMMIT on an aborted
                            # transaction with ROLLBACK without a driver error.
                            # Do not let after_commit publish its queued model.
                            # Roll back at the sport boundary before reading
                            # any batch-loaded ORM sibling (gotcha #6).
                            if isinstance(e, DBAPIError):
                                raise
                            continue

                    # Release the last game before the next sport's HTTP call.
                    # Earlier games were committed before each successor began.
                    # Rollback remains outside the batch-loaded game loop.
                    await session.commit()
                    from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
                    await publish_committed_nonvenue_frames(session)

                except Exception as e:
                    await _rollback_quietly(session)  # #837, as in the odds loop
                    if hasattr(e, "response") and getattr(e.response, "status_code", 0) == 404:
                        logger.info("Scores for %s returned 404, skipping for 24h", sport_key)
                        if r:
                            try:
                                r.set(f"bainluck:sport_404:{sport_key}", "1", ex=86400)
                            except Exception:
                                pass
                    else:
                        logger.warning("Error fetching scores for %s: %s", sport_key, e)
                    continue

            # Take stale events off the live board. This catches matches the
            # Scores API didn't report as completed — StatPal's end time closes
            # one, quiet books only SUSPEND one (live/048).
            stale_outcome = await detect_and_close_stale_events(session)
            events_closed = stale_outcome["closed"]
            events_suspended = stale_outcome["suspended"]

            # #10090: release the closed/suspended rows before EI reads every
            # live game's snapshots and computes in Python.
            await session.commit()
            from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
            await publish_committed_nonvenue_frames(session)

            # Update GEI for all live events (real-time excitement scores).
            # It commits its own write and skips rows another writer holds.
            live_gei_updated = 0
            if has_live_games:
                live_gei_updated = await update_live_gei(session)

        # Compute hash and check for changes
        new_hash = compute_odds_hash(all_events_data)

        # Get previous hash to detect changes
        try:
            r = get_redis_client()
            prev_hash = r.hget(POLL_STATE_KEY, "last_hash")
            prev_hash = prev_hash.decode() if prev_hash else None
        except Exception:
            prev_hash = None

        data_changed = prev_hash is None or prev_hash != new_hash

        # Update adaptive polling state
        update_poll_state(data_changed, has_live_games, new_hash)

        return {
            "events": total_events,
            "snapshots": total_snapshots,
            "sports_polled": sports_polled,
            "sports_skipped": sports_skipped,
            "scores_updated": scores_updated,
            # #1981 — the guard's refusals ride out with the run so a spike is legible
            # from `task-metrics` without reading logs. A non-zero `stale_id` count is a
            # standing population for the attended `external_id` repair, not noise.
            "scores_refused_stale_id": scores_refused_stale_id,
            "scores_refused_unverifiable": scores_refused_unverifiable,
            "scores_unbound_id": scores_unbound_id,
            # live/042 — the same reason as the counters above: a refusal that
            # reports nothing reads as "there was nothing to refuse". This one
            # should trend to zero once the settled rows stop being re-quoted.
            "scores_refused_resurrection": scores_refused_resurrection,
            # #6056 — expected NON-zero on any evening with live ESPN-covered
            # games; zero on a night of college football means the guard is off,
            # not that the feeds agreed.
            "scores_deferred_to_authority": scores_deferred_to_authority,
            "scores_refused_illegal_tennis_final": (
                scores_refused_illegal_tennis_final
            ),
            "scores_refused_settled_repoison": scores_refused_settled_repoison,
            "scores_skipped_quota": scores_skipped_quota,
            "stat_model_from_poll": stat_model_from_poll,
            "stat_model_priorless_deferred": stat_model_priorless_deferred,
            "stat_model_priorless_retired": stat_model_priorless_retired,
            "events_closed": events_closed,
            "events_suspended": events_suspended,
            "live_gei_updated": live_gei_updated,
            "data_changed": data_changed,
            "has_live_games": has_live_games,
        }
    finally:
        await service.close()


async def _poll_sport_odds(sport_key: str):
    """Async implementation of poll_sport_odds."""
    service = OddsAPIService()

    try:
        events_data = await service.get_odds(sport_key)

        async with get_task_session() as session:
            # Get or create sport
            result = await session.execute(
                select(Sport).where(Sport.key == sport_key)
            )
            sport = result.scalar_one_or_none()

            if not sport:
                sport = Sport(
                    key=sport_key,
                    name=sport_key.replace("_", " ").title(),
                    active=True,
                )
                session.add(sport)
                await session.flush()

            total_snapshots = 0

            for event_data in events_data:
                commence_time = datetime.fromisoformat(
                    event_data["commence_time"].replace("Z", "+00:00")
                )

                event_status = "scheduled" if commence_time > datetime.now(timezone.utc) else "live"

                # ── Unified event matching via Event Registry ──
                from app.services.event_registry import (
                    find_or_create_event, EventIdentity, EventClaim,
                )
                identity = EventIdentity(
                    sport_key=sport_key,
                    home_team_name=event_data["home_team"],
                    away_team_name=event_data["away_team"],
                    commence_time=commence_time,
                    # Ruling 048: NOT arm B — the Odds listing is not a dereference.
                    claim=EventClaim(
                        "odds_api", event_data["id"],
                        schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE,
                    ),
                    commence_time_source="odds_api",
                    status=event_status,
                )
                event, was_created = await find_or_create_event(
                    session, identity,
                )
                event_id = event.id
                event_data = _orient_feed_to_row(
                    event_data, event.home_team_name, event.away_team_name
                )

                for bookmaker in event_data.get("bookmakers", []):
                    snapshot = await _create_snapshot(event_id, bookmaker, event_data)
                    session.add(snapshot)
                    total_snapshots += 1
                if (
                    event_data.get("bookmakers")
                    and getattr(event, "status", None) in ("completed", "closed")
                ):
                    from app.services.finished_event_history import (
                        invalidate_finished_event_history,
                    )

                    await invalidate_finished_event_history(session, [event_id])

            await session.commit()
            from app.utils.nonvenue_live_push import publish_committed_nonvenue_frames
            await publish_committed_nonvenue_frames(session)

        return {
            "sport": sport_key,
            "events": len(events_data),
            "snapshots": total_snapshots,
        }
    finally:
        await service.close()
