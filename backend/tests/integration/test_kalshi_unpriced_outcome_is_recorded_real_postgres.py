"""A Kalshi leg the venue lists is never left with zero outcome rows (#3518).

## the defect

`_poll_kalshi_markets` computes a probability per venue market and, when
`_kalshi_yes_probability` returns None — wide/one-sided book, no trade — used to
`continue` before writing anything at all. No row, not even an unpriced one.

That is only survivable if something comes back later. Nothing does, and this is
measured rather than assumed (2026-09-06, `/api/admin/kalshi/scan-report`):

* the main scan reaches **no existing event on any beat** — verdict `frozen` on
  24 of the last 24 runs, `unreached_existing == events_existing` (12,396 of
  12,396 on the latest), `wraps: 0`, and the loop deadline fires while still
  inside the NEW events (2,768 processed of 6,934 new). `_partition_new_events_
  first` + `_LOOP_DEADLINE_S` behaving exactly as `kalshi.py` predicts in prose;
* `futures_price_refresh` (#2199) — built for that very freeze — states in its
  own docstring that it "deliberately does NOT create markets, **create
  outcomes**, categorise, re-tier, group, or touch `event_id`";
* `_poll_live_prediction_market_prices` looks up `outcome_lookup[(market.id,
  ticker)]` and can only UPDATE a row that already exists.

So the skip is permanent. Production held **240 open, correctly-linked Kalshi
markets with zero outcome rows**, 81 of them across 63 FUTURE events, rendering
"No price yet" while the venue traded them — 57,000 contracts on one FCS
football game whose row had not been touched since 2026-08-19.

## what changed, and the claim these arms make

Recording that an outcome EXISTS is not the same claim as fabricating its price,
and the file already treats "outcome row with `current_probability = NULL`" as a
legitimate state — the null-out block writes exactly that whenever a
previously-priced market goes quiet. The poll now writes that state at BIRTH as
well as on the way down.

## why a real server, and why these particular arms

A statement-shape assertion reads back the values the caller passed and so
agrees with the caller by construction. Only a round trip distinguishes "the
poll built a dict" from "the row is in the table".

Three things can each silently undo this while a naive "a row appeared" test
stays green, so each has its own arm:

* **`is_winner` defaults to an affirmative LOSS.** The column is `boolean NULL
  DEFAULT false`, so an INSERT that merely OMITS it stores False — CAL-P1004R,
  the defect the *priced* insert in this same loop was already repaired for. A
  placeholder is the least-graded row in the system and must be born UNKNOWN.
  `test_the_placeholder_is_born_ungraded` is that arm, and it fails on an
  omission, not just on an explicit `False`.
* **The name could be computed independently.** `_kalshi_outcome_name` was
  hoisted out of the first pass so the unpriced branch could reach it. An arm
  patches it to return a string no fixture carries and requires that string back
  out of the server, so the claim is "whatever the helper returns is what the
  row gets" rather than "some plausible name appeared".
* **It must only ever ADD.** `on_conflict_do_nothing`, not `do_update`: an
  existing row's price is the null-out block's business, which protects settled
  and graded rows (gotcha #21). The re-poll arms drive the same event twice.

There is no local Postgres in the agent sandbox (`initdb` fails on `shmget`), so
**CI is the environment that runs this** — the `search-recall` job, reusing the
three-seam rig of `test_kalshi_game_commence_wiring_real_postgres.py`.

Every fixture is FOOTBALL on purpose: the post-loop golf/hockey/tennis fix-ups
run inside the same task and are scoped by `llm_sport_category` in SQL, so a
fixture in one of those sports could have its row rewritten under the assertion.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

from app.services.kalshi_api import KalshiEvent, KalshiMarket
from app.tasks.kalshi import _kalshi_yes_probability

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres unpriced-"
            "outcome round trip (CI job `search-recall` provides one)"
        ),
    ),
]

KICKOFF = datetime(2026, 9, 13, 17, 0, tzinfo=timezone.utc)
CLOSE = KICKOFF + timedelta(days=3)

#: A name nothing in any fixture carries, so a row holding it can only have got
#: it from `_kalshi_outcome_name`'s return value.
NAME_SENTINEL = "Zzyzx Sentinel 2031"


def _unpriced_market(event_ticker, suffix, name):
    """A leg the venue LISTS but whose book cannot be read this pass.

    All three price inputs are absent, which is the state Kalshi returns for a
    market listed before its book opens. The premise is asserted below rather
    than assumed: if a later edit to `_kalshi_yes_probability` starts returning a
    number here, every arm in this file would be testing the priced path while
    still claiming to test the unpriced one.
    """
    return KalshiMarket(
        ticker=f"{event_ticker}-{suffix}",
        event_ticker=event_ticker,
        title=name,
        yes_sub_title=name,
        status="active",
        close_time=CLOSE,
        occurrence_datetime=KICKOFF,
        yes_bid=None,
        yes_ask=None,
        last_price=None,
        volume=0,
    )


def _priced_market(event_ticker, suffix, name, price):
    """A leg with a tight two-sided book — `_kalshi_yes_probability` takes the midpoint."""
    return KalshiMarket(
        ticker=f"{event_ticker}-{suffix}",
        event_ticker=event_ticker,
        title=name,
        yes_sub_title=name,
        status="active",
        close_time=CLOSE,
        occurrence_datetime=KICKOFF,
        yes_bid=price - 0.01,
        yes_ask=price + 0.01,
        last_price=price,
        volume=1500,
    )


# The fixture premises, asserted where they are stated (gotcha: a guard whose
# fixture drifts stops discriminating while staying green).
assert (
    _kalshi_yes_probability(None, None, None) is None
), "an all-absent book must be UNPRICED, or this file tests the priced path"
assert (
    _kalshi_yes_probability(0.61, 0.63, 0.62) is not None
), "the control leg must be PRICED, or the no-regression arm proves nothing"


def _event(event_ticker, markets, title="Bills at Jets"):
    return KalshiEvent(
        event_ticker=event_ticker,
        title=title,
        category="Football",
        mutually_exclusive=True,
        markets=markets,
    )


def _all_unpriced_event(event_ticker="KXNFLGAME-26SEP13BUFNYJ"):
    """Both legs unreadable — the #3518 population exactly (`market_count: 2`, zero rows)."""
    return _event(
        event_ticker,
        [
            _unpriced_market(event_ticker, "BUF", "Bills"),
            _unpriced_market(event_ticker, "NYJ", "Jets"),
        ],
    )


def _mixed_event(event_ticker="KXNFLGAME-26SEP13KCDEN"):
    """One readable leg, one not — the half-ingested shape behind the 153 one-outcome rows."""
    return _event(
        event_ticker,
        [
            _priced_market(event_ticker, "KC", "Chiefs", 0.62),
            _unpriced_market(event_ticker, "DEN", "Broncos"),
        ],
        title="Chiefs at Broncos",
    )


async def _run_poll(session, events, *, name_patch=None, left_out=0):
    """Run the REAL `_poll_kalshi_markets` against this Postgres session.

    Three seams, all of them the task's own boundaries — see
    `test_kalshi_game_commence_wiring_real_postgres.py`, whose rig this reuses:
    the network (`KalshiAPIService`), the connection (`get_task_session`, which
    yields OUR session and does not close it), and Redis (raised, so every phase
    marker / cursor / discovery-cache branch takes its no-op path and the golf
    fix-up stays a dry run).
    """
    service = MagicMock()
    service.get_all_events = AsyncMock(return_value=events)
    service.close = AsyncMock()

    @asynccontextmanager
    async def _session_cm(**_budget):
        # #4482: the per-job statement/lock budget is a kwarg on
        # `get_task_session` now, not a `SET` executed on the session.
        yield session

    stack = [
        patch("app.services.kalshi_api.KalshiAPIService", return_value=service),
        patch("app.tasks.kalshi.get_task_session", _session_cm),
        patch(
            "app.tasks.redis_state.get_redis_client",
            side_effect=RuntimeError("no Redis in this gate — take the None branch"),
        ),
        patch.dict(os.environ, {"KALSHI_API_KEY": "test-key"}),
    ]
    if name_patch is not None:
        stack.append(patch("app.tasks.kalshi._kalshi_outcome_name", name_patch))

    from contextlib import ExitStack

    with ExitStack() as es:
        for cm in stack:
            es.enter_context(cm)
        from app.tasks.kalshi import _poll_kalshi_markets

        stats = await _poll_kalshi_markets()

    # The poll swallows per-event and top-level failures into `stats["errors"]`
    # (it must: one bad event may not wipe a whole ingest). Unasserted, a gate
    # driving it would read a silently-skipped event as a passing round trip.
    assert stats["errors"] == [], f"the poll reported errors: {stats['errors']}"
    assert stats["events_processed"] == len(events) - left_out, (
        f"the poll processed {stats['events_processed']}/{len(events)} events — "
        f"the fixture never reached the upsert loop. stats: {stats}"
    )
    await session.commit()
    return stats


async def _outcomes(session, event_ticker):
    """Read the rows back out of the SERVER, keyed by ticker."""
    rows = await session.execute(
        text(
            "SELECT o.external_id, o.name, o.current_probability, o.is_winner, o.rank "
            "FROM futures_outcomes o JOIN futures_markets m ON m.id = o.market_id "
            "WHERE m.source = 'kalshi' AND m.external_id = :t ORDER BY o.rank"
        ),
        {"t": event_ticker},
    )
    return {
        r[0]: {"name": r[1], "prob": r[2], "is_winner": r[3], "rank": r[4]}
        for r in rows.fetchall()
    }


@pytest.fixture
async def pg_session():
    """Real Postgres with the real schema.

    Function-scoped: `pytest.ini` leaves `asyncio_default_fixture_loop_scope`
    unset, so a module-scoped async fixture would outlive the loop that created
    its engine.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        yield session

    await engine.dispose()


class TestTheVenuesLegIsRecorded:
    """The ship: a leg the venue lists is never left with zero rows."""

    async def test_an_all_unpriced_event_still_gets_a_row_per_leg(self, pg_session):
        ev = _all_unpriced_event()
        stats = await _run_poll(pg_session, [ev])

        got = await _outcomes(pg_session, ev.event_ticker)
        assert set(got) == {f"{ev.event_ticker}-BUF", f"{ev.event_ticker}-NYJ"}, (
            "the venue listed two legs and the market must not hold zero outcome "
            f"rows — this is #3518's exact population. got: {got}"
        )
        assert stats["unpriced_outcomes_recorded"] == 2, (
            "the dedicated counter must report the write; a zero here with rows "
            "present would mean some other path created them"
        )

    async def test_the_recorded_row_carries_no_fabricated_price(self, pg_session):
        ev = _all_unpriced_event()
        await _run_poll(pg_session, [ev])

        for ticker, row in (await _outcomes(pg_session, ev.event_ticker)).items():
            assert row["prob"] is None, (
                f"{ticker} holds {row['prob']} — recording that an outcome EXISTS "
                "must never fabricate its PRICE, which is the whole reason the "
                "original `continue` was defensible"
            )

    async def test_the_placeholder_is_born_ungraded(self, pg_session):
        """CAL-P1004R's trap, on the new write site.

        `is_winner` is `boolean NULL DEFAULT false`. An INSERT that omits the
        column stores False — an affirmative graded LOSS on a leg the venue has
        not called — and that False then sits on a row `resolution_authority`
        protects from correction. NULL is UNKNOWN; False is a claim.
        """
        ev = _all_unpriced_event()
        await _run_poll(pg_session, [ev])

        for ticker, row in (await _outcomes(pg_session, ev.event_ticker)).items():
            assert row["is_winner"] is None, (
                f"{ticker} was born is_winner={row['is_winner']!r}. The placeholder "
                "must pass is_winner=None EXPLICITLY — omitting it lets the "
                "server_default write an affirmative loss (CAL-P1004R)."
            )

    async def test_the_name_is_the_helpers_return_value(self, pg_session):
        """The wiring claim, stated directly.

        A name that merely looks right could have been computed at the call site,
        which is how the hoist could be silently unwired. Patch the helper to
        return a string no fixture carries and require it back out of the server.

        The sentinel is per-TICKER since #4316. It used to be one constant for
        every leg, which now means the two legs of this event collide — and
        `kalshi_outcome_names` exists precisely to refuse a name that cannot tell
        two rows apart, so it re-derived them from the venue's own sub-titles and
        this assertion read the wiring as broken when it was not. Keeping the
        sentinel distinct per leg preserves exactly what the test was written to
        prove (the branch returns whatever the helper returned) and additionally
        pins that the collision pass leaves a distinct name alone.
        """
        ev = _all_unpriced_event()
        await _run_poll(
            pg_session,
            [ev],
            name_patch=lambda event_title, market, count: (
                f"{NAME_SENTINEL} {market.ticker}"
            ),
        )

        got = await _outcomes(pg_session, ev.event_ticker)
        assert got, "no rows written, so the sentinel proves nothing"
        for ticker, row in got.items():
            assert row["name"] == f"{NAME_SENTINEL} {ticker}", (
                f"{ticker} stored name={row['name']!r}, not the helper's return "
                "value — the unpriced branch is not wired to `_kalshi_outcome_name`"
            )


class TestTheHealthyPathIsUntouched:
    """The controls. 1,059 markets price correctly today and must keep doing so."""

    async def test_a_priced_leg_keeps_its_price(self, pg_session):
        ev = _mixed_event()
        await _run_poll(pg_session, [ev])

        got = await _outcomes(pg_session, ev.event_ticker)
        priced = got[f"{ev.event_ticker}-KC"]
        assert priced["prob"] is not None and 0.61 < float(priced["prob"]) < 0.63, (
            f"the readable leg lost its price: {priced}"
        )

    async def test_both_legs_are_present_and_the_priced_one_outranks(self, pg_session):
        """The 153 one-outcome markets are this shape, and the missing side is
        what let the live poller's count-based fallback write one side's price
        onto the other. Both sides present is what kills that for this class."""
        ev = _mixed_event()
        await _run_poll(pg_session, [ev])

        got = await _outcomes(pg_session, ev.event_ticker)
        assert set(got) == {f"{ev.event_ticker}-KC", f"{ev.event_ticker}-DEN"}, got
        assert got[f"{ev.event_ticker}-DEN"]["prob"] is None
        assert (
            got[f"{ev.event_ticker}-KC"]["rank"] < got[f"{ev.event_ticker}-DEN"]["rank"]
        ), "an unpriced leg must never outrank a priced one on a rank-sorted page"

    async def test_a_fully_priced_event_records_no_placeholders(self, pg_session):
        """The counter must not fire on the steady state, or it cannot testify."""
        t = "KXNFLGAME-26SEP13SEASF"
        ev = _event(
            t,
            [_priced_market(t, "SEA", "Seahawks", 0.55),
             _priced_market(t, "SF", "49ers", 0.45)],
            title="Seahawks at 49ers",
        )
        stats = await _run_poll(pg_session, [ev])
        assert stats["unpriced_outcomes_recorded"] == 0, (
            "no leg was unreadable, so the placeholder write had nothing to do"
        )


class TestTheWriteOnlyEverAdds:
    """`on_conflict_do_nothing`: an existing row belongs to the null-out block."""

    async def test_a_second_poll_does_not_duplicate_or_error(self, pg_session):
        ev = _all_unpriced_event()
        await _run_poll(pg_session, [ev])
        await _run_poll(pg_session, [ev])

        got = await _outcomes(pg_session, ev.event_ticker)
        assert len(got) == 2, (
            f"re-polling the same event duplicated rows: {got}. The unique index "
            "on (market_id, external_id) plus do_nothing must make this idempotent."
        )

    async def test_a_price_that_arrives_later_is_not_clobbered_back_to_null(
        self, pg_session
    ):
        """The healing direction — the entire point of writing the row.

        Poll once with the book shut, then again with it open. The placeholder
        must accept the real price, which is the round trip proving these rows
        are reachable rather than merely present.
        """
        t = "KXNFLGAME-26SEP13BUFNYJ"
        await _run_poll(pg_session, [_event(t, [_unpriced_market(t, "BUF", "Bills")])])
        assert (await _outcomes(pg_session, t))[f"{t}-BUF"]["prob"] is None

        await _run_poll(
            pg_session, [_event(t, [_priced_market(t, "BUF", "Bills", 0.62)])]
        )
        row = (await _outcomes(pg_session, t))[f"{t}-BUF"]
        assert row["prob"] is not None and 0.61 < float(row["prob"]) < 0.63, (
            f"the placeholder did not accept the price that arrived later: {row}"
        )


def _numbered_field_market(event_ticker, n, event_title):
    """One leg of a Kalshi "how many" field event, exactly as the venue serves it.

    Read from `api.elections.kalshi.com/trade-api/v2/markets?series_ticker=
    KXTRUMPAGCOUNT` on 2026-09-09 (notice 26): the leg's `title` EQUALS the
    event title and `yes_sub_title` is a bare count. Both halves matter — the
    equal title is what skips the ladder's step 4, and the bare count is what
    `_is_generic_outcome_name` rejects on the way past.
    """
    return KalshiMarket(
        ticker=f"{event_ticker}-{n}",
        event_ticker=event_ticker,
        title=event_title,
        yes_sub_title=str(n),
        status="active",
        close_time=CLOSE,
        occurrence_datetime=KICKOFF,
        yes_bid=0.20,
        yes_ask=0.22,
        last_price=0.21,
        volume=1500,
    )


class TestTheLegsOfOneEventGetDistinctNames:
    """#4316, proved through the REAL poll rather than the pure function.

    `kalshi_outcome_names` is unit-tested in
    `tests/test_kalshi_outcome_names_must_distinguish_siblings_4316.py`, but a
    pure function proves nothing about its call site's reach. This runs the
    actual `_poll_kalshi_markets` against real Postgres and reads the stored
    rows back, which is the claim that matters: production wrote five outcomes
    all reading "Kxtrumpagcount" on an open tier-2 market.
    """

    async def test_a_numbered_field_event_does_not_store_one_name_five_times(
        self, pg_session
    ):
        title = "How many Attorneys General will Trump have?"
        t = "KXTRUMPAGCOUNT-29"
        ev = _event(
            t, [_numbered_field_market(t, n, title) for n in (2, 3, 4, 5)], title
        )

        await _run_poll(pg_session, [ev])

        got = await _outcomes(pg_session, t)
        assert len(got) == 4, f"expected a row per leg, got {got}"
        names = [row["name"] for row in got.values()]
        assert len(set(names)) == 4, (
            f"the legs of one event share a name: {names}. This is the #4316 "
            "collapse — five rows, five prices, one string — and it is the "
            "reader-visible failure, not an internal tidiness point."
        )
        assert sorted(names) == ["2", "3", "4", "5"], (
            f"expected the venue's own answers, got {sorted(names)}"
        )
        assert not any("Kxtrumpagcount" in n for n in names), (
            "a leg is still carrying the parsed SERIES ticker, which every leg "
            "shares — `_parse_kalshi_ticker_name` walks past numeric segments"
        )


MIFE_EVENT = "Will mail-order mifepristone access be restricted nationwide?"
MIFE_TICKER = "KXMIFEPRISTONEMAIL-26"


def _mife_leg(suffix, status, *, subtitle, price):
    """One leg of the #9173 specimen, from the venue's own event read (2026-09-27 16:25Z)."""
    return KalshiMarket(
        ticker=f"{MIFE_TICKER}-{suffix}",
        event_ticker=MIFE_TICKER,
        title=(
            "Will it be reported by any of the Source Agencies that nationwide "
            "restrictions on mail-order mifepristone take effect before Jan 1, 2027?"
        ),
        subtitle=subtitle,
        yes_sub_title="Before 2027",
        status=status,
        close_time=CLOSE,
        yes_bid=None if price is None else price - 0.01,
        yes_ask=None if price is None else price + 0.01,
        last_price=price,
        volume=0 if price is None else 1500,
    )


def _mife_event(withdrawn_price=None):
    return KalshiEvent(
        event_ticker=MIFE_TICKER,
        title=MIFE_EVENT,
        category="Politics",
        mutually_exclusive=False,
        markets=[
            _mife_leg("27", "inactive", subtitle="Before 2027", price=withdrawn_price),
            _mife_leg("27JAN", "active", subtitle=None, price=0.12),
        ],
    )


class TestAWithdrawnLegIsNotAnOutcome:
    """#9173 — #4356's rule on the main poll, where it had never been applied.

    `status="open"` filters EVENTS; the nested legs arrive whatever their own
    status, so the withdrawn `-27` reached the first pass beside its re-listing.
    It was born as a placeholder named `27`, and its presence made #4316's
    namer rename the live leg `27JAN` — the string the hero printed.
    """

    async def test_the_live_leg_is_stored_under_the_venues_label(self, pg_session):
        await _run_poll(pg_session, [_mife_event()])

        got = await _outcomes(pg_session, MIFE_TICKER)
        live = got[f"{MIFE_TICKER}-27JAN"]
        assert live["name"] == "Before 2027", (
            f"the live leg stored {live['name']!r}; a withdrawn duplicate must not "
            "push it onto #4316's ticker rung"
        )
        assert live["prob"] is not None and 0.11 < float(live["prob"]) < 0.13

    async def test_the_withdrawn_leg_is_not_created(self, pg_session):
        stats = await _run_poll(pg_session, [_mife_event()])

        got = await _outcomes(pg_session, MIFE_TICKER)
        assert set(got) == {f"{MIFE_TICKER}-27JAN"}, (
            f"the venue withdrew -27; it must not be born as an outcome row: {got}"
        )
        assert stats["withdrawn_legs_skipped"] == 1
        assert stats["unpriced_outcomes_recorded"] == 0, (
            "a withdrawal is not an unreadable book — the #3518 counter must not "
            "count it"
        )

    async def test_a_withdrawn_leg_with_a_last_trade_is_never_priced(self, pg_session):
        """#4356's 39% "No Touchdown": a withdrawn leg can carry a readable last book."""
        await _run_poll(pg_session, [_mife_event(withdrawn_price=0.39)])

        got = await _outcomes(pg_session, MIFE_TICKER)
        assert f"{MIFE_TICKER}-27" not in got, got

    async def test_a_price_we_already_hold_for_it_is_cleared(self, pg_session):
        """Held before the withdrawal: the null-out block owns it, and clears it."""
        before = KalshiEvent(
            event_ticker=MIFE_TICKER,
            title=MIFE_EVENT,
            category="Politics",
            mutually_exclusive=False,
            markets=[
                _mife_leg("27", "active", subtitle="Before 2027", price=0.15),
                _mife_leg("27JAN", "active", subtitle=None, price=0.12),
            ],
        )
        await _run_poll(pg_session, [before])
        assert (await _outcomes(pg_session, MIFE_TICKER))[f"{MIFE_TICKER}-27"]["prob"]

        await _run_poll(pg_session, [_mife_event(withdrawn_price=0.15)])
        got = await _outcomes(pg_session, MIFE_TICKER)
        assert got[f"{MIFE_TICKER}-27"]["prob"] is None, (
            f"the withdrawn leg kept its stale price: {got[f'{MIFE_TICKER}-27']}"
        )
        assert got[f"{MIFE_TICKER}-27JAN"]["name"] == "Before 2027", (
            "and the live leg is renamed by the poll's own upsert on the next pass"
        )


class TestAnEventThatOffersNothing13916:
    """Every leg listed and none offered: no option, so no market yet."""

    TICKER = "KXNFLFIRSTTD-26SEP13BUFNYJ"

    def _listed(self, status):
        legs = [_unpriced_market(self.TICKER, s, s) for s in ("AAA", "BBB")]
        for leg in legs:
            leg.status = status
        return _event(self.TICKER, legs, title="First touchdown scorer")

    async def _status(self, session):
        return (
            await session.execute(
                text("SELECT status FROM futures_markets WHERE external_id = :t"),
                {"t": self.TICKER},
            )
        ).scalar_one_or_none()

    async def test_it_is_not_created_until_a_leg_is_offered(self, pg_session):
        stats = await _run_poll(
            pg_session, [self._listed("inactive"), _mixed_event()], left_out=1
        )
        assert stats["events_with_nothing_offered_skipped"] == 1
        assert await self._status(pg_session) is None

        await _run_poll(pg_session, [self._listed("active")])
        assert await self._status(pg_session) == "open"
        assert len(await _outcomes(pg_session, self.TICKER)) == 2

    async def test_a_market_we_already_withdrew_is_not_reopened_by_it(self, pg_session):
        await _run_poll(pg_session, [self._listed("active")])
        await pg_session.execute(
            text("UPDATE futures_markets SET status = 'withdrawn' WHERE external_id = :t"),
            {"t": self.TICKER},
        )
        await pg_session.commit()

        await _run_poll(pg_session, [self._listed("inactive")])
        assert await self._status(pg_session) == "withdrawn"

        await _run_poll(pg_session, [self._listed("active")])
        assert await self._status(pg_session) == "open", "an offered leg reopens it"


class TestAddedOptionSync15343:
    """#15343: second read with one more option creates 1 row and changes no other."""

    async def test_second_read_creates_one_new_row_and_leaves_existing_untouched(
        self, pg_session
    ):
        from app.tasks.kalshi import _sync_added_options_for_event

        ticker = "KXHEISMANTEST-27"
        initial = _event(
            ticker,
            [
                _priced_market(ticker, "JSMIT", "Jeremiah Smith", 0.62),
                _priced_market(ticker, "DMENS", "Darian Mensah", 0.11),
            ],
            title="Heisman Trophy Winner",
        )
        await _run_poll(pg_session, [initial])

        snap_q = text(
            "SELECT o.id, o.external_id, o.name, o.current_probability, o.rank, "
            "o.is_winner, o.last_updated, o.price_changed_at, m.id "
            "FROM futures_outcomes o "
            "JOIN futures_markets m ON m.id = o.market_id "
            "WHERE m.source = 'kalshi' AND m.external_id = :t ORDER BY o.id"
        )
        before_rows = (await pg_session.execute(snap_q, {"t": ticker})).fetchall()
        assert len(before_rows) == 2
        market_id = before_rows[0][8]
        before_by_ext = {r[1]: tuple(r[:8]) for r in before_rows}

        glop_leg = KalshiMarket(
            ticker=f"{ticker}-GLOP",
            event_ticker=ticker,
            title="Gio Lopez",
            yes_sub_title="Gio Lopez",
            status="active",
            close_time=CLOSE,
            occurrence_datetime=KICKOFF,
            yes_bid=0.0,
            yes_ask=0.01,
            last_price=0.01,
            volume=1500,
        )
        res = await _sync_added_options_for_event(
            pg_session,
            market_id,
            "Heisman Trophy Winner",
            [*initial.markets, glop_leg],
        )
        await pg_session.commit()
        assert res["created"] == 1
        assert res["existing_unchanged"] == 2

        after_rows = (await pg_session.execute(snap_q, {"t": ticker})).fetchall()
        assert len(after_rows) == 3
        after_by_ext = {r[1]: tuple(r[:8]) for r in after_rows}
        for ext_id, orig in before_by_ext.items():
            assert after_by_ext[ext_id] == orig, (
                f"existing option {ext_id} changed on additive sync: "
                f"before={orig} after={after_by_ext[ext_id]}"
            )
        added = after_by_ext[f"{ticker}-GLOP"]
        assert added[2] == "Gio Lopez"
        assert added[5] is None
