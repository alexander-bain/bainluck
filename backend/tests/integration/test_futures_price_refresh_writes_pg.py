"""#2199 — the futures price refresher WRITES, proved against real Postgres.

## Why this file exists, stated as the defect it catches

`b19708f0` / v3899 shipped the refresher with 19,906 tests green, and its first
live run returned a `failed` terminal having written **zero** snapshots — not
partially, not transiently, but *by construction and permanently*. The writer
resolved its writable outcomes with

    WHERE market_id = :mid AND is_winner IS NULL

against a column declared `Mapped[bool] = mapped_column(Boolean, default=False)`.
No production row is ever NULL; unsettled is stored as `FALSE`. Measured across
every eligible tier-1 open market: **0 NULL, 10,762 FALSE, 42 TRUE**. So
`existing` came back empty for every market, every priced item took the
`outcome_id is None` branch, and the task incremented `unknown_outcomes` and
moved on.

**The only test covering the property asserted the module's source text**
(`assert "is_winner IS NULL" in _MODULE_SRC`). That is a grep of the
implementation: it passes iff the bug is present, and it cannot fail when the
predicate matches no rows. A source assertion can pin an intent. It can never
observe a write.

So the gate here is data-level, and it is deliberately the *cheapest possible*
shape: seed an outcome exactly the way production seeds it — `is_winner=False`,
the model default, never `None` — then run the real `_write_prices` against a
real database and assert a `futures_odds_snapshots` row lands. A fixture that
sets `is_winner=None` reproduces the false green, which is why
`test_null_is_unreachable_even_when_you_ask_for_it` exists: it demonstrates the
trap rather than describing it.

Real Postgres, not SQLite and not a recording double, for two reasons that both
bite here. `_write_prices` builds its INSERT with the postgresql dialect's
`pg_insert`, which does not compile elsewhere. And a mock session answers
whatever the test told it to — the entire failure above is a *writer/data*
contract split, and every instrument that does not touch real rows agreed the
feature worked.

Opt-in on `SEARCH_TEST_DATABASE_URL`, following
`test_provenance_enum_real_postgres.py`: there is no local Postgres in the agent
sandbox (initdb fails on shmget), so **CI is the environment that runs this**,
in the `search-recall` job, whose skip-detector refuses to let an unrun gate
read as a passing one.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres futures "
            "price-writer gate (CI job: search-recall)"
        ),
    ),
]

_BOOKMAKER = "kalshi"


@pytest.fixture
async def db():
    """A real Postgres carrying the real schema."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401  — registers every table on Base
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session

    await engine.dispose()


async def _seed_market(session, *, is_winner, external_id="ALC"):
    """One tier-1 open market with one outcome, seeded as production seeds.

    `is_winner` is passed explicitly rather than defaulted so the callers read as
    the two halves of the tri-state the predicate has to survive.
    """
    from app.models.models import FuturesMarket, FuturesOutcome

    market = FuturesMarket(
        source=_BOOKMAKER,
        external_id=f"KXTEST-{external_id}",
        name="Test Championship Winner",
        category="futures",
        market_tier=1,
        status="open",
        resolution_date=datetime.now(timezone.utc) + timedelta(days=30),
    )
    session.add(market)
    await session.flush()

    outcome = FuturesOutcome(
        market_id=market.id,
        external_id=external_id,
        name=external_id,
        is_winner=is_winner,
    )
    session.add(outcome)
    await session.flush()
    return market, outcome


async def _snapshot_count(session, outcome_id: int) -> int:
    from sqlalchemy import text

    return (
        await session.execute(
            text(
                "SELECT COUNT(*) FROM futures_odds_snapshots WHERE outcome_id = :oid"
            ),
            {"oid": outcome_id},
        )
    ).scalar()


def _priced(external_id="ALC", probability=0.305):
    return [
        {
            "external_id": external_id,
            "probability": probability,
            "yes_bid": 0.30,
            "yes_ask": 0.31,
            "last_price": 0.305,
        }
    ]


def _stats():
    return {"unknown_outcomes": 0}


class TestTheWriterActuallyWrites:
    async def test_a_zero_bid_updates_the_ceiling_without_a_price_snapshot(self, db):
        from decimal import Decimal

        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_market(db, is_winner=False)
        old_observation = datetime.now(timezone.utc) - timedelta(hours=1)
        outcome.current_probability = Decimal("0.05")
        outcome.current_yes_bid = Decimal("0.04")
        outcome.current_yes_ask = Decimal("0.06")
        outcome.last_updated = old_observation
        await db.commit()

        written = await _write_prices(db, market.id, _BOOKMAKER, [{
            "external_id": outcome.external_id,
            "probability": None,
            "venue_quotes_no_price": True,
            "yes_bid": 0,
            "yes_ask": 0.05,
        }], _stats())
        await db.commit()
        await db.refresh(outcome)

        assert written == await _snapshot_count(db, outcome.id) == 0
        assert outcome.current_probability is None
        assert outcome.current_yes_bid == 0
        assert outcome.current_yes_ask == Decimal("0.05")
        assert outcome.last_updated > old_observation

    async def test_an_unsettled_outcome_gets_a_snapshot(self, db):
        """THE founding case. `is_winner=False` is what production stores.

        If this fails, the task is inert in production no matter what its
        terminal, its beat wiring, or its source text say.
        """
        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_market(db, is_winner=False)
        stats = _stats()

        written = await _write_prices(db, market.id, _BOOKMAKER, _priced(), stats)
        await db.commit()

        assert written == 1, "the unsettled outcome was not written"
        assert stats["unknown_outcomes"] == 0, (
            "the outcome was seeded and priced, so treating it as unknown means "
            "the resolving predicate missed a row it owns"
        )
        assert await _snapshot_count(db, outcome.id) == 1

    async def test_the_price_columns_move_too(self, db):
        """A snapshot without the current_* update leaves the board reading July.

        #2199's user-visible symptom was `futures_outcomes.current_probability`
        holding a month-old value while the board rendered it as today's, so the
        snapshot alone is not the ship.
        """
        from sqlalchemy import text
        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_market(db, is_winner=False)

        await _write_prices(db, market.id, _BOOKMAKER, _priced(probability=0.305), _stats())
        await db.commit()

        row = (
            await db.execute(
                text(
                    "SELECT current_probability, last_updated FROM futures_outcomes "
                    "WHERE id = :oid"
                ),
                {"oid": outcome.id},
            )
        ).first()
        assert float(row[0]) == pytest.approx(0.305, abs=1e-6)
        assert row[1] is not None


class TestTheSettledRefusalStillHolds:
    """Fixing the predicate must not cost the refusal it was protecting.

    Gotcha #21: a settled book stops quoting, and re-pricing it can only corrupt
    resolved state. `IS NOT TRUE` is the narrowest change that keeps this.
    """

    async def test_a_settled_outcome_is_refused(self, db):
        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_market(db, is_winner=True)
        stats = _stats()

        written = await _write_prices(db, market.id, _BOOKMAKER, _priced(), stats)
        await db.commit()

        assert written == 0, "a settled outcome must never be re-priced"
        assert await _snapshot_count(db, outcome.id) == 0
        assert stats["unknown_outcomes"] == 1, (
            "the refusal must be COUNTED, not silent — an invisible refusal is "
            "indistinguishable from the inert writer this file exists to catch"
        )

    async def test_settled_and_unsettled_siblings_are_separated(self, db):
        """The real shape: one market, a decided winner, the rest still live.

        A predicate that is merely non-empty could still admit everything. This
        is the case that distinguishes `IS NOT TRUE` from `TRUE OR FALSE`.
        """
        from app.models.models import FuturesOutcome
        from app.tasks.futures_price_refresh import _write_prices

        market, live = await _seed_market(db, is_winner=False, external_id="ALC")
        settled = FuturesOutcome(
            market_id=market.id, external_id="SIN", name="SIN", is_winner=True
        )
        db.add(settled)
        await db.flush()

        written = await _write_prices(
            db,
            market.id,
            _BOOKMAKER,
            _priced("ALC") + _priced("SIN", 0.9),
            _stats(),
        )
        await db.commit()

        assert written == 1
        assert await _snapshot_count(db, live.id) == 1
        assert await _snapshot_count(db, settled.id) == 0


class TestTheFalseGreenIsReproducible:
    async def test_null_is_unreachable_even_when_you_ask_for_it(self, db):
        """You cannot seed the row shape the old predicate looked for. At all.

        This test was originally written the obvious way — seed `is_winner=None`,
        assert the stored value is NULL, and show that `IS NULL` matches it — on
        the assumption that a NULL fixture is the trap a future author would fall
        into. **CI disproved that on the first run** (`assert False is None`), and
        the real answer is stronger than the one being asserted:

        SQLAlchemy's ``default=False`` fires whenever the value is None at INSERT
        time, including when None was passed *explicitly*. So passing
        ``is_winner=None`` does not produce a NULL row — it produces `False`,
        exactly like every production writer. The trap is not that a NULL fixture
        would mislead; it is that **NULL is not reachable through the ORM at
        all**, so no amount of fixture-writing through the normal path could ever
        have exercised the `IS NULL` branch.

        That is why `assert "is_winner IS NULL" in _MODULE_SRC` was the only test
        anyone wrote: it is the only assertion about this predicate that a
        model-shaped test *can* make. The predicate described a population the
        ORM cannot construct, so the only reachable statement about it was a
        statement about the source text.
        """
        from sqlalchemy import text

        _, outcome = await _seed_market(db, is_winner=None)
        await db.commit()

        stored = (
            await db.execute(
                text("SELECT is_winner FROM futures_outcomes WHERE id = :oid"),
                {"oid": outcome.id},
            )
        ).scalar()
        assert stored is False, (
            "explicit None must be coerced to False by the column default — if "
            "this ever returns None the column has become genuinely nullable and "
            "the writer's predicate needs re-deciding"
        )

    async def test_the_old_predicate_matched_nothing_and_the_new_one_matches_the_work(
        self, db
    ):
        """The production census (0 NULL / 10,762 FALSE / 42 TRUE), reproduced in CI.

        This is the assertion that would have caught #2199 before deploy, and it
        is worth stating as a comparison rather than two separate counts: on the
        very same rows, the old predicate selects **nothing** and the new one
        selects **exactly the unsettled work**. No mocking, no source text — two
        queries against real rows written the way production writes them.
        """
        from sqlalchemy import text
        from app.models.models import FuturesOutcome

        market, _ = await _seed_market(db, is_winner=False, external_id="ALC")
        db.add(
            FuturesOutcome(
                market_id=market.id, external_id="SIN", name="SIN", is_winner=True
            )
        )
        await db.commit()

        async def _count(predicate: str) -> int:
            return (
                await db.execute(
                    text(
                        "SELECT COUNT(*) FROM futures_outcomes "
                        f"WHERE market_id = :mid AND {predicate}"
                    ),
                    {"mid": market.id},
                )
            ).scalar()

        assert await _count("is_winner IS NULL") == 0, (
            "the shipped predicate — it matches nothing, which is the defect"
        )
        assert await _count("is_winner IS NOT TRUE") == 1, (
            "the fix — exactly the one unsettled outcome, settled sibling excluded"
        )

    async def test_is_not_true_loses_nothing_the_old_predicate_would_have_found(
        self, db
    ):
        """`IS NOT TRUE` must be a strict superset of `IS NULL`, not a swap.

        Production's `futures_outcomes.is_winner` is `is_nullable = YES` with a
        column default of `false` (checked against the live schema), so a genuine
        NULL is *physically* storable even though no writer produces one. If one
        ever appears — a raw backfill, a migration, a future writer — it means
        "not settled", and the refresher must still price it. A fix that merely
        moved the blind spot from FALSE to NULL would not be a fix.

        Asserted as a truth table rather than by inserting a NULL row, because
        when this was written the two schemas disagreed about whether that row
        could exist: production is built by Alembic and permits NULL, while this
        test database is built by `Base.metadata.create_all`, which rendered the
        column NOT NULL from a non-Optional `Mapped[bool]`. A test that inserted
        NULL would have passed or errored depending on which schema it met, which
        is not a property worth asserting.

        🔴 **THAT REASON EXPIRED, and the truth table is kept for a different
        one.** CAL-P156/CAL-P157 closed the drift: the model is now
        `Mapped[Optional[bool]]` with `server_default=text("false")`, so a
        metadata-built database has production's exact column and a NULL row IS
        reachable — `tests/integration/test_futures_outcome_grade_schema_parity_pg.py`
        inserts one and reads it back. What survives is that the three-valued
        semantics, not any one fixture, are what the predicate rests on.
        """
        from sqlalchemy import text

        row = (
            await db.execute(
                text(
                    "SELECT (NULL::boolean IS NOT TRUE),  (NULL::boolean IS NULL), "
                    "       (false IS NOT TRUE),          (false IS NULL), "
                    "       (true IS NOT TRUE),           (true IS NULL)"
                )
            )
        ).first()
        null_not_true, null_is_null, false_not_true, false_is_null, true_not_true, _ = row

        # The superset: everything `IS NULL` admits, `IS NOT TRUE` also admits.
        assert null_is_null is True and null_not_true is True

        # The rows production actually has — admitted by the fix, invisible to the
        # shipped predicate. This single line is the whole of #2199.
        assert false_is_null is False and false_not_true is True

        # And the refusal that must survive the widening (gotcha #21).
        assert true_not_true is False

    async def test_the_model_default_is_false_not_null(self, db):
        """The fact the whole defect rests on, pinned where a schema change trips it.

        The column IS genuinely nullable now (CAL-P156/CAL-P157 aligned the model
        with production), and this still holds — SQLAlchemy's client-side
        `default=False` fires on the ORM path whether or not NULL is legal, which
        is why the widening moved no writer. What would trip this is the default
        going away; then ordinary ingest starts storing unknown truth and the
        writer's predicate needs re-deciding.
        """
        from sqlalchemy import text
        from app.models.models import FuturesMarket, FuturesOutcome

        market = FuturesMarket(
            source=_BOOKMAKER,
            external_id="KXTEST-DEFAULT",
            name="Default Probe",
            category="futures",
            market_tier=1,
            status="open",
        )
        db.add(market)
        await db.flush()
        # No `is_winner` argument at all — the path every ingest writer takes.
        outcome = FuturesOutcome(market_id=market.id, external_id="X", name="X")
        db.add(outcome)
        await db.commit()

        stored = (
            await db.execute(
                text("SELECT is_winner FROM futures_outcomes WHERE id = :oid"),
                {"oid": outcome.id},
            )
        ).scalar()
        assert stored is False, (
            "unsettled is stored as FALSE — a writer predicated on NULL is inert"
        )


# --- #3315: the selector reaches the front page ------------------------------
#
# The class below is the named regression for "a served page-one outcome whose
# venue price differs by >=3 points for more than an hour must be caught by the
# job". It is here, against real Postgres, rather than in the source-text suite
# for the reason this whole file exists: the pre-#3315 predicate was *readable*
# and *shipped* and *green*, and the only instrument that could have contradicted
# it is one that runs the real SELECT against real rows.
#
# THE SPECIMEN IS REAL AND IT IS SEEDED FROM ITS PRODUCTION VALUES. Market 112996,
# "Brazil Presidential Election", Polymarket Gamma event 45915, `market_tier = 2`,
# `volume = 114,137,967`, outcomes last written 1,109 hours before 2026-09-05.
# On that day the card rendered Flávio Bolsonaro at 26.2% while Gamma quoted
# 39.9% — 13.7 points, on Discover page one.


_BRAZIL_VOLUME = 114_137_967
_BRAZIL_EVENT_ID = "45915"


async def _seed_brazil(session, *, market_tier=2, volume=_BRAZIL_VOLUME):
    """The Brazil Presidential Election row, at its production shape."""
    from app.models.models import FuturesMarket, FuturesOutcome

    market = FuturesMarket(
        source="polymarket",
        external_id="0xbrazil",
        name="Brazil Presidential Election",
        category="futures",
        market_tier=market_tier,
        volume=volume,
        status="open",
        group_id=f"polymarket:{_BRAZIL_EVENT_ID}",
        market_metadata={"polymarket_event_id": _BRAZIL_EVENT_ID},
        resolution_date=datetime.now(timezone.utc) + timedelta(days=380),
    )
    session.add(market)
    await session.flush()
    # Priced 46 days ago and never since — the row the card renders.
    session.add(
        FuturesOutcome(
            market_id=market.id,
            external_id="0xbolsonaro",
            name="Flávio Bolsonaro",
            is_winner=False,
            current_probability=0.262,
        )
    )
    await session.flush()
    return market


#: The predicate as it stood before #3315, kept verbatim so the regression can
#: prove its own necessity in one run instead of asking a reader to trust that
#: the old code would have failed. Memory of this codebase: a new mechanism that
#: never pins the incumbent's inadequacy cannot be shown to have been needed.
_PRE_3315_VALUE_SQL = "fm.market_tier = 1 AND fm.volume >= :volume_floor"


class TestTheSweepReachesTheFrontPage:
    async def test_the_brazil_card_is_selected_and_the_old_predicate_refused_it(
        self, db
    ):
        """THE #3315 regression. Both halves in one test, on purpose.

        The assertion that matters is the second one: the widened predicate
        selects Brazil. The first is the control — the *same row*, the *same
        database*, the pre-#3315 predicate — because "the new selector works" is
        compatible with "the old one did too", and that reading would make this
        whole change decoration.
        """
        from sqlalchemy import text
        from app.tasks.futures_price_refresh import (
            HIGH_VALUE_SQL,
            HIGH_VALUE_VOLUME_FLOOR,
            _scan_candidates,
            pool_bind_params,
        )

        market = await _seed_brazil(db)
        await db.commit()

        def _count(value_sql):
            return text(
                f"SELECT COUNT(*) FROM futures_markets fm "
                f"WHERE fm.id = :mid AND ({value_sql})"
            )

        # #5781: taken WHOLE, never listed. This site is the one no local test
        # could reach — it is PG-only, so it does not run without a database —
        # and its hand-built params dict went stale the moment a third value arm
        # added a third bind. A missing bind does not degrade here: SQLAlchemy
        # refuses the statement outright. Extra keys are harmless to `text()`.
        params = {"mid": market.id, **pool_bind_params()}
        before = (await db.execute(_count(_PRE_3315_VALUE_SQL), params)).scalar()
        after = (await db.execute(_count(HIGH_VALUE_SQL), params)).scalar()

        assert before == 0, (
            "the pre-#3315 predicate would have selected Brazil, so this "
            "regression proves nothing — check the control, not the fix"
        )
        assert after == 1, "the widened value test still refuses a tier-2 card"

        # ...and end to end, through the selector the beat actually calls.
        selected = await _scan_candidates(
            db, volume_floor=HIGH_VALUE_VOLUME_FLOOR, stale_hours=6
        )
        assert market.id in {m["id"] for m in selected}
        row = next(m for m in selected if m["id"] == market.id)
        assert row["poly_event_id"] == _BRAZIL_EVENT_ID, (
            "selected but not addressable: /events?id=0x… does not resolve a "
            "condition id, so the fetch would 422 and the card would stay wrong"
        )

    async def test_a_fresh_card_is_not_reselected(self, db):
        """The staleness bound still bounds. Widening the value test must not

        turn the sweep into "re-price everything every hour" — that is a cost
        change dressed as a correctness one, and it would put the whole tier-2
        population on an hourly third-party fetch.
        """
        from app.models.models import FuturesOddsSnapshot, FuturesOutcome
        from sqlalchemy import select
        from app.tasks.futures_price_refresh import (
            HIGH_VALUE_VOLUME_FLOOR,
            _scan_candidates,
        )

        market = await _seed_brazil(db)
        outcome = (
            await db.execute(
                select(FuturesOutcome).where(FuturesOutcome.market_id == market.id)
            )
        ).scalars().first()
        db.add(
            FuturesOddsSnapshot(
                outcome_id=outcome.id,
                bookmaker="polymarket",
                probability=0.399,
                captured_at=datetime.now(timezone.utc),
            )
        )
        await db.commit()

        selected = await _scan_candidates(
            db, volume_floor=HIGH_VALUE_VOLUME_FLOOR, stale_hours=6
        )
        assert market.id not in {m["id"] for m in selected}

    async def test_a_page_one_card_with_no_volume_at_all_is_reached_by_the_served_arm(
        self, db
    ):
        """The arm that does not care what the market is worth.

        Seeded at tier 5 with NULL volume — outside every value test there is,
        including the widened one — and selected anyway, because page one is
        rendering it. This is the property the value predicate structurally
        cannot express, and the reason #3315 needed two changes rather than one.
        """
        from app.tasks.futures_price_refresh import (
            HIGH_VALUE_VOLUME_FLOOR,
            _scan_candidates,
            _scan_served_candidates,
        )

        market = await _seed_brazil(db, market_tier=5, volume=None)
        await db.commit()

        by_value = await _scan_candidates(
            db, volume_floor=HIGH_VALUE_VOLUME_FLOOR, stale_hours=6
        )
        assert market.id not in {m["id"] for m in by_value}, (
            "seeded outside every value test, or the control below proves nothing"
        )

        served = await _scan_served_candidates(
            db, market_ids=[market.id], stale_minutes=45
        )
        assert [m["id"] for m in served] == [market.id]
        assert served[0]["priority"] is True and served[0]["served"] is True


# --- #5771 / CERT-2772: withdrawing the LEG is not withdrawing the NUMBER ------
#
# CERT-2772 BLOCKed #5771's first presentation on exactly the split this file
# exists to catch. The task's new refusal and its `futures_outcomes` withdrawal
# both worked and were both green — against a recording session. The page did
# not move: the event hero and the chart read `Event.win_probability_sources`,
# which the 15-minute matcher stamps from those outcome rows and does not
# re-derive when one goes quiet. Graded reproduction on the exact sha:
# `before=0.99:blend after=0.99:blend`.
#
# So the gate is the SERVED number, resolved and formatted the way the route
# resolves and formats it — `compute_aggregate_probability`, then
# `rendered_duel_percents`, which is the pair the event page prints — over rows
# a real Postgres holds after the REAL task has run. A recording double cannot
# fail this test, which is the point of putting it here.
#
# THE SPECIMEN, at its production values (read 2026-09-12/13):
#   event 15298125, `scheduled`, kicks off 2026-09-13 19:00Z
#   win_probability_sources = {'kalshi': {'value': 0.99, 'eligibility':
#       {'market_id': 60482102, 'source_market_id': 'KXLALIGAGAME-26SEP13SEVVCF',
#        ...}}, 'betting_book_count': 2}
#   opening_home_probability = 0.5856
#   one linked Kalshi market, three legs, all three priced (0.99 / 0.01 / 0.01)

_SEVILLA_TICKER = "KXLALIGAGAME-26SEP13SEVVCF"
_SEVILLA_HERO = 0.99
_SEVILLA_OPENING = 0.5856


async def _seed_sport(session):
    from sqlalchemy import select

    from app.models.models import Sport

    existing = (
        await session.execute(select(Sport).where(Sport.key == "soccer_spain_la_liga"))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    sport = Sport(key="soccer_spain_la_liga", name="La Liga", group="Soccer")
    session.add(sport)
    await session.flush()
    return sport


def _kalshi_entry(value, market_id):
    """The stored blend entry at its production shape, attribution included.

    `eligibility.market_id` is what makes "is this the speaker we just silenced?"
    a fact on the row rather than an inference, so the fixture carries it rather
    than a bare value.
    """
    return {
        "value": value,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "eligibility": {
            "v": 1,
            "rule": "live_blend.admissible_as_blend_speaker@5031",
            "scope": "full_event_winner",
            "status": "verified",
            "market_id": market_id,
            "source_market_id": _SEVILLA_TICKER,
        },
    }


async def _seed_pre_kickoff_event(session, *, external_id="sevvcf"):
    from app.models.models import Event

    sport = await _seed_sport(session)
    event = Event(
        sport_id=sport.id,
        external_id=f"test-{external_id}",
        home_team_name="Sevilla",
        away_team_name="Valencia",
        commence_time=datetime.now(timezone.utc) + timedelta(hours=18),
        status="scheduled",
        opening_home_probability=_SEVILLA_OPENING,
    )
    session.add(event)
    await session.flush()
    return event


async def _seed_kalshi_market(session, event, *, ticker, probabilities, tier=1):
    """A linked Kalshi market the sweep's value arm selects, with priced legs."""
    from app.models.models import FuturesMarket, FuturesOutcome

    market = FuturesMarket(
        source="kalshi",
        external_id=ticker,
        name="Sevilla vs Valencia: Winner",
        category="sports",
        market_tier=tier,
        volume=250_000,
        status="open",
        event_id=event.id,
        resolution_date=datetime.now(timezone.utc) + timedelta(days=2),
    )
    session.add(market)
    await session.flush()
    for name, prob in probabilities.items():
        session.add(
            FuturesOutcome(
                market_id=market.id,
                external_id=f"{ticker}-{name}",
                name=name,
                is_winner=False,
                current_probability=prob,
            )
        )
    await session.flush()
    return market


def _served_hero(event):
    """The number the event page prints, through the route's own two steps."""
    from app.utils.aggregation import compute_aggregate_probability
    from app.utils.graded_card import rendered_duel_percents

    prob = compute_aggregate_probability(event, event.status)
    if prob is None:
        return None, None
    # `opening_home_probability` is `Numeric`, so the tier-3 fallback hands back
    # a `Decimal` and `1.0 - Decimal` raises. The route reaches the same value
    # through a float payload; coerce here rather than assert around it.
    prob = float(prob)
    _away_pct, home_pct = rendered_duel_percents(round(1.0 - prob, 6), prob)
    return prob, home_pct


async def _drive_the_real_task(monkeypatch, session, verdicts, *, fetch=None):
    """Run `_refresh_stale_futures_prices` for real against `session`.

    Only the VENUE is faked — `verdicts` maps a ticker to what Kalshi answers —
    so the selector, both withdrawal statements, the transaction boundary and
    the stats all belong to the task. Everything patched below is I/O this test
    has no business reaching (Redis attempt-skips, the served-signal cache, the
    Polymarket client, the tournament register).
    """
    import contextlib

    from app.tasks import futures_price_refresh as fpr
    from app.utils.feed_served_markets import SERVED_UNAVAILABLE, ServedSignal

    @contextlib.asynccontextmanager
    async def _fake_session(**_kw):
        yield session

    class _Svc:
        async def close(self):
            return None

    monkeypatch.setenv("KALSHI_API_KEY", "test-key")
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(
        "app.utils.tournament_register.registered_market_ids", lambda: set()
    )
    monkeypatch.setattr(
        "app.utils.feed_served_markets.served_signal",
        lambda: ServedSignal(state=SERVED_UNAVAILABLE, ids=[]),
    )
    monkeypatch.setattr(
        "app.utils.feed_served_markets.note_served_signal_healthy", lambda *a, **k: None
    )
    monkeypatch.setattr(fpr, "_load_attempt_skips", lambda ids: set())
    monkeypatch.setattr(fpr, "_mark_attempted", lambda ids, ttl_seconds: None)
    monkeypatch.setattr(fpr, "_load_label_attempt_skips", lambda ids: set())  # #9543
    monkeypatch.setattr(fpr, "_mark_label_attempted", lambda ids: None)
    monkeypatch.setattr(
        "app.services.polymarket_api.PolymarketAPIService", lambda: _Svc()
    )
    monkeypatch.setattr("app.services.kalshi_api.KalshiAPIService", lambda: _Svc())

    async def _fetch(_service, external_id, **_kw):
        return verdicts.get(external_id)

    monkeypatch.setattr(fpr, "_fetch_kalshi_prices", fetch or _fetch)
    return await fpr._refresh_stale_futures_prices()


class TestTheVenueAnsweredAndThePageHasToStopSayingNinetyNine:
    async def test_venue_answered_pre_kickoff_clears_the_served_hero_5771(
        self, db, monkeypatch
    ):
        """CERT-2772's required test. The number a reader sees, before and after.

        The BEFORE assertion is not decoration: it is the whole reason the
        repair exists. If the seeded row does not serve 99% through the real
        resolver, this test cannot observe the defect and its AFTER would pass
        on the broken code.
        """
        from sqlalchemy import select, text

        from app.models.models import Event

        event = await _seed_pre_kickoff_event(db)
        market = await _seed_kalshi_market(
            db,
            event,
            ticker=_SEVILLA_TICKER,
            probabilities={"Sevilla": _SEVILLA_HERO, "Draw": 0.01, "Valencia": 0.01},
        )
        event.win_probability_sources = {
            "kalshi": _kalshi_entry(_SEVILLA_HERO, market.id),
            "betting_book_count": 2,
        }
        await db.commit()

        # Ids are read BEFORE the run: `db.expire_all()` below expires every
        # loaded instance, and touching `event.id` after that fires a SYNC lazy
        # load inside an async session (`MissingGreenlet`) — the attribute read
        # looks free and is a query.
        event_id, market_id = event.id, market.id

        before_prob, before_pct = _served_hero(event)
        assert before_pct == 99, (
            f"the seed does not reproduce the defect (served {before_pct}%), so "
            "the assertion after the run would pass on the broken code"
        )

        from app.tasks import futures_price_refresh as fpr

        stats = await _drive_the_real_task(
            monkeypatch, db, {_SEVILLA_TICKER: fpr.VENUE_SETTLED}
        )

        db.expire_all()
        after = (
            await db.execute(select(Event).where(Event.id == event_id))
        ).scalar_one()
        after_prob, after_pct = _served_hero(after)

        assert "kalshi" not in (after.win_probability_sources or {}), (
            "the settled speaker is still in the blend, so the hero is still "
            "quoting a contest that has not kicked off — CERT-2772 exactly"
        )
        assert after_pct != 99, f"the page still prints {after_pct}%"
        assert after_prob is None, (
            "#12824: no current source remains after the venue withdraws; "
            f"the historical opening must not replace it (served {after_prob})"
        )
        assert float(after.opening_home_probability) == pytest.approx(_SEVILLA_OPENING)
        # The other keys are not collateral. `betting_book_count` is metadata the
        # card prints beside the number and has nothing to do with Kalshi.
        assert (after.win_probability_sources or {}).get("betting_book_count") == 2

        # ...and the first half still holds on the same rows.
        priced = (
            await db.execute(
                text(
                    "SELECT COUNT(*) FROM futures_outcomes "
                    "WHERE market_id = :mid AND current_probability IS NOT NULL"
                ),
                {"mid": market_id},
            )
        ).scalar()
        assert priced == 0
        assert stats["pre_kickoff_quotes_withdrawn"] == 3
        assert stats["pre_kickoff_heroes_cleared"] == 1

    async def test_a_different_valid_kalshi_speaker_is_preserved_5771(
        self, db, monkeypatch
    ):
        """The control the required repair names, and it is the risk here.

        One event, two linked Kalshi markets: the one the venue answered, and a
        second still quoting. The blend entry names the second. Silencing the
        first must not take the second's number off the page — a repair that
        blanks the key whenever any Kalshi market settles would empty the hero
        on every multi-market event.
        """
        from sqlalchemy import select

        from app.models.models import Event
        from app.tasks import futures_price_refresh as fpr

        event = await _seed_pre_kickoff_event(db, external_id="two-speakers")
        settled = await _seed_kalshi_market(
            db,
            event,
            ticker=_SEVILLA_TICKER,
            probabilities={"Sevilla": _SEVILLA_HERO, "Valencia": 0.01},
        )
        live = await _seed_kalshi_market(
            db,
            event,
            ticker=f"{_SEVILLA_TICKER}-ALT",
            probabilities={"Sevilla": 0.44, "Valencia": 0.56},
        )
        event.win_probability_sources = {"kalshi": _kalshi_entry(0.44, live.id)}
        await db.commit()
        event_id, settled_id, live_id = event.id, settled.id, live.id

        stats = await _drive_the_real_task(
            monkeypatch,
            db,
            {
                _SEVILLA_TICKER: fpr.VENUE_SETTLED,
                f"{_SEVILLA_TICKER}-ALT": [
                    {
                        "external_id": f"{_SEVILLA_TICKER}-ALT-Sevilla",
                        "probability": 0.44,
                        "yes_bid": 0.43,
                        "yes_ask": 0.45,
                        "last_price": 0.44,
                    }
                ],
            },
        )

        db.expire_all()
        after = (
            await db.execute(select(Event).where(Event.id == event_id))
        ).scalar_one()
        wps = after.win_probability_sources or {}
        assert "kalshi" in wps, (
            "the live market's own reading was deleted because a DIFFERENT "
            "market on the same event settled"
        )
        assert wps["kalshi"]["value"] == 0.44
        assert stats["pre_kickoff_heroes_cleared"] == 0
        # The settled market's legs are still withdrawn — the control is about
        # the blend key, not about pricing a settled book.
        assert stats["pre_kickoff_quotes_withdrawn"] == 2
        assert settled_id != live_id

    async def test_a_finished_contest_keeps_its_terminal_number_5771(
        self, db, monkeypatch
    ):
        """Settled means settled, and this is the half that could do harm.

        A contest that HAS happened should carry its terminal Kalshi number —
        that is the result the hero and the card are built to show. The scope is
        the event's own clock, so this must be inert on a completed event even
        though the venue says exactly the same thing about the market.
        """
        from sqlalchemy import select

        from app.models.models import Event
        from app.tasks import futures_price_refresh as fpr

        event = await _seed_pre_kickoff_event(db, external_id="already-played")
        market = await _seed_kalshi_market(
            db,
            event,
            ticker=f"{_SEVILLA_TICKER}-DONE",
            probabilities={"Sevilla": _SEVILLA_HERO, "Valencia": 0.01},
        )
        event.status = "completed"
        event.commence_time = datetime.now(timezone.utc) - timedelta(hours=4)
        event.win_probability_sources = {
            "kalshi": _kalshi_entry(_SEVILLA_HERO, market.id)
        }
        await db.commit()
        event_id = event.id

        stats = await _drive_the_real_task(
            monkeypatch, db, {f"{_SEVILLA_TICKER}-DONE": fpr.VENUE_SETTLED}
        )

        db.expire_all()
        after = (
            await db.execute(select(Event).where(Event.id == event_id))
        ).scalar_one()
        assert (after.win_probability_sources or {}).get("kalshi", {}).get(
            "value"
        ) == _SEVILLA_HERO, "a finished game lost the result it is meant to show"
        assert stats["pre_kickoff_heroes_cleared"] == 0
        assert stats["pre_kickoff_quotes_withdrawn"] == 0

    async def test_the_pre_attribution_shape_is_cleared_by_the_survivor_arm_5771(
        self, db, monkeypatch
    ):
        """The entries written before attribution existed have no `market_id`.

        Arm 1 cannot read them, so they reach arm 2 — and arm 2's question is
        the only safe one available: does ANY Kalshi market on this event still
        hold a readable price? Here none does, so the key goes. Without this
        test the survivor arm could be deleted and every legacy entry would stay
        frozen on the page.
        """
        from sqlalchemy import select

        from app.models.models import Event
        from app.tasks import futures_price_refresh as fpr

        event = await _seed_pre_kickoff_event(db, external_id="legacy-entry")
        await _seed_kalshi_market(
            db,
            event,
            ticker=f"{_SEVILLA_TICKER}-LEGACY",
            probabilities={"Sevilla": _SEVILLA_HERO, "Valencia": 0.01},
        )
        # The pre-#5031 shape: a bare value, no eligibility block at all.
        event.win_probability_sources = {
            "kalshi": {
                "value": _SEVILLA_HERO,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        }
        await db.commit()
        event_id = event.id

        stats = await _drive_the_real_task(
            monkeypatch, db, {f"{_SEVILLA_TICKER}-LEGACY": fpr.VENUE_SETTLED}
        )

        db.expire_all()
        after = (
            await db.execute(select(Event).where(Event.id == event_id))
        ).scalar_one()
        assert "kalshi" not in (after.win_probability_sources or {})
        assert stats["pre_kickoff_heroes_cleared"] == 1


# ---------------------------------------------------------------------------
# #6536 — the delta this writer invalidates is cleared in the same UPDATE.
# ---------------------------------------------------------------------------


async def _seed_outcome_with_delta(
    session,
    *,
    external_id,
    current_probability,
    probability_change_24h,
):
    """One open market + one outcome carrying a stored price AND a stored delta.

    Separate from `_seed_market` on purpose: every other case in this file is
    indifferent to `probability_change_24h`, and the whole subject here is the
    relationship between that column and the price written over it.
    """
    from app.models.models import FuturesMarket, FuturesOutcome

    market = FuturesMarket(
        source=_BOOKMAKER,
        external_id=f"KXDELTA-{external_id}",
        name=f"Delta case {external_id}",
        category="futures",
        market_tier=1,
        status="open",
        resolution_date=datetime.now(timezone.utc) + timedelta(days=30),
    )
    session.add(market)
    await session.flush()

    outcome = FuturesOutcome(
        market_id=market.id,
        external_id=external_id,
        name=external_id,
        is_winner=False,
        current_probability=current_probability,
        probability_change_24h=probability_change_24h,
    )
    session.add(outcome)
    await session.flush()
    return market, outcome


async def _read_delta(session, outcome_id):
    from sqlalchemy import text

    value = (
        await session.execute(
            text(
                "SELECT probability_change_24h FROM futures_outcomes WHERE id = :oid"
            ),
            {"oid": outcome_id},
        )
    ).scalar()
    return None if value is None else float(value)


class TestTheWriterClearsTheDeltaItInvalidates:
    """#6536 — this task writes the price and used to leave the delta standing.

    `probability_change_24h` is `new - previous`, so `current_probability -
    probability_change_24h` is the previous price. When this writer moves the
    price and the delta stays, that subtraction stops naming a price any venue
    quoted, and the reader meets it as a movement chip: measured on production
    2026-09-16, an outcome sitting at 8% on Discover page one wearing a green
    "up 80 points".

    Real Postgres because the guard is a SQL `CASE` evaluated against the row's
    own stored columns. A recording double reports the expression it was handed,
    which is the assertion restated, not the behaviour.
    """

    async def test_the_impossible_pair_is_never_stored(self, db):
        """THE ship. New price 0.08 against a stored +0.80 implies a prior of -0.72.

        This is the production specimen's exact arithmetic (outcome 227786168,
        "Vinted", #1 Free App in the US App Store).
        """
        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_outcome_with_delta(
            db,
            external_id="VINTED",
            current_probability=0.88,
            probability_change_24h=0.80,
        )

        written = await _write_prices(
            db,
            market.id,
            _BOOKMAKER,
            _priced(external_id="VINTED", probability=0.08),
            _stats(),
        )
        await db.commit()

        assert written == 1, "the row was not written at all, so nothing is proved"
        assert await _read_delta(db, outcome.id) is None, (
            "the price moved to 0.08 under a +0.80 delta, which implies a "
            "previous price of -0.72 — the pair refutes itself and the delta "
            "must not survive the write"
        )

    async def test_the_price_still_lands_when_the_delta_is_cleared(self, db):
        """The guard clears a delta; it must never cost the price write.

        Without this, a `CASE` that raised or mis-compiled could satisfy the
        test above by failing the whole UPDATE — the delta would read NULL
        because nothing was written, and the ship would be a regression.
        """
        from sqlalchemy import text
        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_outcome_with_delta(
            db,
            external_id="PRICELANDS",
            current_probability=0.88,
            probability_change_24h=0.80,
        )

        await _write_prices(
            db,
            market.id,
            _BOOKMAKER,
            _priced(external_id="PRICELANDS", probability=0.08),
            _stats(),
        )
        await db.commit()

        row = (
            await db.execute(
                text(
                    "SELECT current_probability, last_updated FROM futures_outcomes "
                    "WHERE id = :oid"
                ),
                {"oid": outcome.id},
            )
        ).first()
        assert float(row[0]) == pytest.approx(0.08, abs=1e-6)
        assert row[1] is not None
        assert await _snapshot_count(db, outcome.id) == 1

    async def test_a_healthy_delta_survives_byte_for_byte(self, db):
        """THE CONTROL, and the one that decides the blast radius.

        0.30 written over a +0.05 delta implies a previous price of 0.25 — an
        ordinary move, and the chip is true. A guard that cleared this would be
        deleting real movement from the strip, which is the failure mode the
        issue explicitly refused ("no blanket removal of all movement").
        """
        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_outcome_with_delta(
            db,
            external_id="HEALTHY",
            current_probability=0.25,
            probability_change_24h=0.05,
        )

        await _write_prices(
            db,
            market.id,
            _BOOKMAKER,
            _priced(external_id="HEALTHY", probability=0.30),
            _stats(),
        )
        await db.commit()

        assert await _read_delta(db, outcome.id) == pytest.approx(0.05, abs=1e-9), (
            "a delta whose implied prior is a real probability describes real "
            "movement and must be left exactly as it was"
        )

    async def test_the_boundaries_are_kept_not_cleared(self, db):
        """Exactly 0 and exactly 1 are PRICES, so the invariant is inclusive.

        The predicate is `< 0 or > 1`. Written as `<= 0 or >= 1` it would clear
        a delta describing a move off a 0% or 100% quote — both of which venues
        publish — so the two boundary rows are seeded as the negative control
        that tells those two predicates apart.
        """
        from app.tasks.futures_price_refresh import _write_prices

        # prior exactly 0.0: 0.20 written over a +0.20 delta.
        market_lo, outcome_lo = await _seed_outcome_with_delta(
            db,
            external_id="PRIORZERO",
            current_probability=0.10,
            probability_change_24h=0.20,
        )
        # prior exactly 1.0: 0.40 written over a -0.60 delta.
        market_hi, outcome_hi = await _seed_outcome_with_delta(
            db,
            external_id="PRIORONE",
            current_probability=0.50,
            probability_change_24h=-0.60,
        )

        await _write_prices(
            db,
            market_lo.id,
            _BOOKMAKER,
            _priced(external_id="PRIORZERO", probability=0.20),
            _stats(),
        )
        await _write_prices(
            db,
            market_hi.id,
            _BOOKMAKER,
            _priced(external_id="PRIORONE", probability=0.40),
            _stats(),
        )
        await db.commit()

        assert await _read_delta(db, outcome_lo.id) == pytest.approx(0.20, abs=1e-9), (
            "an implied prior of exactly 0.0 is a price, not an impossibility"
        )
        assert await _read_delta(db, outcome_hi.id) == pytest.approx(-0.60, abs=1e-9), (
            "an implied prior of exactly 1.0 is a price, not an impossibility"
        )

    async def test_a_null_delta_stays_null(self, db):
        """`NULL - x` is NULL, so the CASE must fall through rather than fabricate.

        The `else_` arm re-selects the column, so a row with no delta keeps
        having no delta. An `else_` of `0` would invent a "no movement" claim on
        every row this task touches.
        """
        from app.tasks.futures_price_refresh import _write_prices

        market, outcome = await _seed_outcome_with_delta(
            db,
            external_id="NODELTA",
            current_probability=0.40,
            probability_change_24h=None,
        )

        await _write_prices(
            db,
            market.id,
            _BOOKMAKER,
            _priced(external_id="NODELTA", probability=0.45),
            _stats(),
        )
        await db.commit()

        assert await _read_delta(db, outcome.id) is None


# --- CERT-3515: the in-play arm keeps a market past its stored date ----------


async def _seed_in_play(
    session,
    *,
    ticker,
    resolved_hours_ago,
    status="open",
    winner=False,
    venue_settled=False,
):
    """A tier-1 Kalshi outright, stale (no snapshot), resolving relative to NOW.

    Relative seeding IS the frozen clock here: Postgres reads NOW() for real, so
    "Sunday 23:00Z against a stored 14:00Z" is `resolved_hours_ago=9`.
    """
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.utils.futures_liveness import VENUE_SETTLED_KEY

    now = datetime.now(timezone.utc)
    metadata = {}
    if venue_settled:
        # An UNCONFIRMED stamp (1h old, inside the 48h confirm window): the
        # shared contract still calls this row live, the grace must not.
        metadata[VENUE_SETTLED_KEY] = (now - timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M:%S"
        )
    market = FuturesMarket(
        source=_BOOKMAKER,
        external_id=ticker,
        name=f"{ticker} winner",
        category="championship",
        market_tier=1,
        status=status,
        resolution_date=now - timedelta(hours=resolved_hours_ago),
        market_metadata=metadata,
    )
    session.add(market)
    await session.flush()
    for leg, won in (("USA", winner), ("WORLD", False)):
        session.add(
            FuturesOutcome(
                market_id=market.id,
                external_id=f"{ticker}-{leg}",
                name=leg,
                is_winner=won,
            )
        )
    await session.flush()
    return market.id


class TestTheInPlayArmOutlivesAnExpectedExpirationDate:
    """CERT-3515. `KXPRESCUP-26` stores 2026-09-27 14:00Z — Kalshi's EXPECTED
    expiration; `close_time` is 2026-10-11 — and Sunday's singles run past it.
    The arm must still select it after 14:00Z, and must not resurrect a market
    that is settled, closed, or beyond the grace.
    """

    async def test_after_the_stored_date_it_is_still_selected_and_the_controls_are_not(
        self, db
    ):
        from app.tasks import futures_price_refresh as fpr

        ids = {
            "sunday_2300z": await _seed_in_play(
                db, ticker="KXPRESCUP-26", resolved_hours_ago=9
            ),
            "saturday_future": await _seed_in_play(
                db, ticker="KXFUTURE-26", resolved_hours_ago=-20
            ),
            "has_winner": await _seed_in_play(
                db, ticker="KXWON-26", resolved_hours_ago=9, winner=True
            ),
            "venue_settled": await _seed_in_play(
                db, ticker="KXSTAMP-26", resolved_hours_ago=9, venue_settled=True
            ),
            "beyond_grace": await _seed_in_play(
                db,
                ticker="KXOLD-26",
                resolved_hours_ago=fpr.IN_PLAY_GRACE_HOURS + 4,
            ),
            "resolved_status": await _seed_in_play(
                db, ticker="KXDONE-26", resolved_hours_ago=9, status="resolved"
            ),
        }
        await db.commit()

        out = await fpr._scan_in_play_candidates(
            db, stale_minutes=fpr.IN_PLAY_REFRESH_MINUTES
        )
        selected = {m["id"] for m in out}

        assert ids["sunday_2300z"] in selected, (
            "the Presidents Cup falls out of the in-play arm the moment its stored "
            "expected-expiration passes — CERT-3515's block"
        )
        assert ids["saturday_future"] in selected, "the pre-date arm regressed"
        for control in ("has_winner", "venue_settled", "beyond_grace", "resolved_status"):
            assert ids[control] not in selected, f"the grace resurrected {control}"
        assert all(m["arm"] == fpr._ARM_IN_PLAY for m in out)


class TestTheWindowWriteOnPostgres8871:
    """#8871 — `_KALSHI_WINDOW_WRITE_SQL` on real Postgres through asyncpg.

    The SQLite arm in `test_futures_price_refresh_carries_window_8871.py` proves
    the fences on rows; this one proves the statement itself binds here — a
    `timestamptz` bound twice (SET and `IS DISTINCT FROM`) and once inside a
    `COALESCE` — which only the real driver can answer.
    """

    async def test_the_backstop_row_moves_and_nothing_else_does(self, db):
        from sqlalchemy import text

        from app.models.models import FuturesMarket
        from app.tasks import futures_price_refresh as fpr

        backstop = datetime(2027, 11, 3, 15, tzinfo=timezone.utc)
        expected = datetime(2027, 1, 4, 15, tzinfo=timezone.utc)
        real_close = datetime(2027, 2, 1, tzinfo=timezone.utc)

        def _m(ext, status, rd):
            return FuturesMarket(
                source=_BOOKMAKER,
                external_id=ext,
                name=ext,
                category="futures",
                market_tier=1,
                status=status,
                resolution_date=rd,
                expiration_time=backstop,
            )

        specimen = _m("SENATEME-26", "open", backstop)
        closed = _m("KXREALCLOSE-27", "open", real_close)
        resolved = _m("SENATEOLD-26", "resolved", backstop)
        db.add_all([specimen, closed, resolved])
        await db.flush()

        async def _write(mid, exp=backstop):
            return (
                await db.execute(
                    fpr._KALSHI_WINDOW_WRITE_SQL,
                    {"mid": mid, "resolution_date": expected, "expiration_time": exp},
                )
            ).rowcount

        assert await _write(specimen.id) == 1
        assert await _write(specimen.id) == 0  # already there: zero writes
        assert await _write(closed.id) == 0
        assert await _write(resolved.id) == 0
        await db.commit()

        rows = dict(
            (
                await db.execute(
                    text(
                        "SELECT external_id, resolution_date FROM futures_markets"
                    )
                )
            ).fetchall()
        )
        assert rows == {
            "SENATEME-26": expected,
            "KXREALCLOSE-27": real_close,
            "SENATEOLD-26": backstop,
        }

    async def test_a_missing_expiration_keeps_the_backstop(self, db):
        from sqlalchemy import text

        from app.models.models import FuturesMarket
        from app.tasks import futures_price_refresh as fpr

        backstop = datetime(2027, 11, 3, 15, tzinfo=timezone.utc)
        m = FuturesMarket(
            source=_BOOKMAKER,
            external_id="SENATETX-26",
            name="Texas Senate winner?",
            category="futures",
            market_tier=1,
            status="open",
            resolution_date=backstop,
            expiration_time=backstop,
        )
        db.add(m)
        await db.flush()
        n = (
            await db.execute(
                fpr._KALSHI_WINDOW_WRITE_SQL,
                {
                    "mid": m.id,
                    "resolution_date": datetime(2027, 1, 4, 15, tzinfo=timezone.utc),
                    "expiration_time": None,
                },
            )
        ).rowcount
        assert n == 1
        exp = (
            await db.execute(
                text("SELECT expiration_time FROM futures_markets WHERE id = :i"),
                {"i": m.id},
            )
        ).scalar()
        assert exp == backstop


# ── #4983 — A CONDITION PRICED ON ONE ROW IS PRICED ON EVERY ROW THAT CARRIES IT ──
#
# Reader-visible 2026-09-27 03:30Z, `/search?q=dodgers`: one venue question
# printed twice on the same page — the parent ladder's Dodgers leg (bare
# condition `0x298b…`, written by this task's :50 beat) at 71%, the standalone
# sub-market row for the SAME condition (`<cid>_yes` / `<cid>_no`) at 49.5% from
# the day before. `_write_prices` is market-scoped, so the addressed row moved and
# its twin did not. Seeded here exactly as `_process_event_batch` stores a Gamma
# event: one parent keyed on the event id, one sub-market keyed on the condition.

_TWIN_EVENT = "425048"
_CID_DODGERS = "0x" + "298b" * 16
_CID_YANKEES = "0x" + "a1a1" * 16


async def _seed_gamma_event_twins(session, *, twin_status="open", twin_graded=False):
    from app.models.models import FuturesMarket, FuturesOutcome

    future = datetime.now(timezone.utc) + timedelta(days=30)
    stale = datetime.now(timezone.utc) - timedelta(hours=18)
    parent = FuturesMarket(
        source="polymarket",
        external_id=_TWIN_EVENT,
        name="MLB: Team to win 100+ games",
        category="futures",
        status="open",
        resolution_date=future,
        group_id=f"polymarket:{_TWIN_EVENT}",
        market_metadata={"polymarket_event_id": _TWIN_EVENT},
    )
    twin = FuturesMarket(
        source="polymarket",
        external_id=_CID_DODGERS,
        name="Will the Los Angeles Dodgers win 100 or more games?",
        category="futures",
        status=twin_status,
        resolution_date=future,
        group_id=f"polymarket:{_TWIN_EVENT}",
        market_metadata={"polymarket_event_id": _TWIN_EVENT},
    )
    unrelated = FuturesMarket(
        source="polymarket",
        external_id="0x" + "dead" * 16,
        name="Will the Dodgers win the World Series?",
        category="futures",
        status="open",
        resolution_date=future,
    )
    session.add_all([parent, twin, unrelated])
    await session.flush()

    def _leg(market, ext, name, p):
        return FuturesOutcome(
            market_id=market.id,
            external_id=ext,
            name=name,
            is_winner=False,
            current_probability=p,
            last_updated=stale,
        )

    legs = {
        "parent_dodgers": _leg(parent, _CID_DODGERS, "Los Angeles Dodgers", 0.52),
        "parent_yankees": _leg(parent, _CID_YANKEES, "New York Yankees", 0.10),
        "twin_yes": _leg(twin, f"{_CID_DODGERS}_yes", "Yes", 0.495),
        "twin_no": _leg(twin, f"{_CID_DODGERS}_no", "No", 0.505),
        "unrelated_yes": _leg(unrelated, "0x" + "dead" * 16 + "_yes", "Yes", 0.20),
    }
    if twin_graded:
        legs["twin_yes"].resolution_source = "api_settlement"
        legs["twin_no"].resolution_source = "api_settlement"
    session.add_all(legs.values())
    await session.flush()
    return parent, twin, unrelated, legs


def _event_priced():
    """The two items `_fetch_polymarket_prices` builds for the Gamma event."""

    def _item(cid, p, bid, ask):
        return {
            "external_id": cid,
            "probability": p,
            "yes_bid": bid,
            "yes_ask": ask,
            "last_price": p,
            "no": {
                "probability": 1.0 - p,
                "yes_bid": 1.0 - ask,
                "yes_ask": 1.0 - bid,
                "last_price": 1.0 - p,
            },
        }

    return [_item(_CID_DODGERS, 0.71, 0.69, 0.73), _item(_CID_YANKEES, 0.12, 0.11, 0.13)]


async def _prob(session, outcome_id):
    from sqlalchemy import text

    return float(
        (
            await session.execute(
                text("SELECT current_probability FROM futures_outcomes WHERE id = :i"),
                {"i": outcome_id},
            )
        ).scalar()
    )


class TestAConditionTwinIsPricedWithItsSibling:
    async def test_the_addressed_write_alone_leaves_the_twin_stale(self, db):
        """THE STRAWMAN — the defect as production had it. Without this the
        assertions below would also pass on a writer that already reached twins."""
        from app.tasks.futures_price_refresh import _write_prices

        parent, _twin, _u, legs = await _seed_gamma_event_twins(db)
        stats = {"unknown_outcomes": 0}
        await _write_prices(db, parent.id, "polymarket", _event_priced(), stats)
        await db.commit()

        assert await _prob(db, legs["parent_dodgers"].id) == pytest.approx(0.71)
        assert await _prob(db, legs["twin_yes"].id) == pytest.approx(0.495)

    async def test_the_twin_reads_the_same_number_as_its_sibling(self, db):
        from app.tasks.futures_price_refresh import (
            _write_condition_twins,
            _write_prices,
        )

        parent, twin, _u, legs = await _seed_gamma_event_twins(db)
        stats = {"unknown_outcomes": 0, "errors": []}
        priced = _event_priced()
        await _write_prices(db, parent.id, "polymarket", priced, stats)
        await db.commit()
        await _write_condition_twins(db, priced, [parent.id], stats)

        assert stats["errors"] == []
        assert await _prob(db, legs["twin_yes"].id) == pytest.approx(0.71)
        assert await _prob(db, legs["twin_no"].id) == pytest.approx(0.29)
        assert await _snapshot_count(db, legs["twin_yes"].id) == 1
        assert await _snapshot_count(db, legs["twin_no"].id) == 1
        assert stats["twin_markets_priced"] == 1
        assert stats["twin_snapshots_written"] == 2
        # Handed only its own condition: the Yankees item is not billed as an
        # outcome the twin failed to place.
        assert stats["unknown_outcomes"] == 0

    async def test_the_addressed_row_is_not_written_twice(self, db):
        from app.tasks.futures_price_refresh import (
            _write_condition_twins,
            _write_prices,
        )

        parent, _twin, _u, legs = await _seed_gamma_event_twins(db)
        stats = {"unknown_outcomes": 0, "errors": []}
        priced = _event_priced()
        await _write_prices(db, parent.id, "polymarket", priced, stats)
        await db.commit()
        await _write_condition_twins(db, priced, [parent.id], stats)

        assert await _snapshot_count(db, legs["parent_dodgers"].id) == 1
        assert await _snapshot_count(db, legs["parent_yankees"].id) == 1

    async def test_a_row_carrying_no_priced_condition_is_untouched(self, db):
        from app.tasks.futures_price_refresh import _write_condition_twins

        parent, _twin, _u, legs = await _seed_gamma_event_twins(db)
        stats = {"unknown_outcomes": 0, "errors": []}
        await _write_condition_twins(db, _event_priced(), [parent.id], stats)

        assert await _prob(db, legs["unrelated_yes"].id) == pytest.approx(0.20)
        assert await _snapshot_count(db, legs["unrelated_yes"].id) == 0

    async def test_a_settled_twin_market_is_not_repriced(self, db):
        from app.tasks.futures_price_refresh import _write_condition_twins

        parent, _twin, _u, legs = await _seed_gamma_event_twins(db, twin_status="resolved")
        stats = {"unknown_outcomes": 0, "errors": []}
        await _write_condition_twins(db, _event_priced(), [parent.id], stats)

        assert await _prob(db, legs["twin_yes"].id) == pytest.approx(0.495)
        assert stats.get("twin_markets_priced", 0) == 0

    async def test_a_graded_twin_leg_is_not_repriced(self, db):
        from app.tasks.futures_price_refresh import _write_condition_twins

        parent, _twin, _u, legs = await _seed_gamma_event_twins(db, twin_graded=True)
        stats = {"unknown_outcomes": 0, "errors": []}
        await _write_condition_twins(db, _event_priced(), [parent.id], stats)

        assert await _prob(db, legs["twin_yes"].id) == pytest.approx(0.495)
        assert await _snapshot_count(db, legs["twin_yes"].id) == 0

    async def test_the_reach_is_symmetric_a_sub_market_write_reaches_the_ladder(self, db):
        """The same lookup from the other side: when the addressed row is the
        sub-market, the parent ladder's bare leg is the twin."""
        from app.tasks.futures_price_refresh import (
            _write_condition_twins,
            _write_prices,
        )

        _parent, twin, _u, legs = await _seed_gamma_event_twins(db)
        stats = {"unknown_outcomes": 0, "errors": []}
        priced = _event_priced()
        await _write_prices(db, twin.id, "polymarket", priced, stats)
        await db.commit()
        await _write_condition_twins(db, priced, [twin.id], stats)

        assert await _prob(db, legs["parent_dodgers"].id) == pytest.approx(0.71)
        assert await _prob(db, legs["parent_yankees"].id) == pytest.approx(0.12)


# ── #9543 — THE THRESHOLD LABEL, MERGED INTO JSONB ON REAL POSTGRES ──────────


class TestTheThresholdLabelWriteOnPostgres9543:
    """#9543 — `_KALSHI_THRESHOLD_LABEL_WRITE_SQL` on real Postgres via asyncpg.

    The unit file pins the statement's shape; only Postgres can answer the
    JSONB half: `||` keeps every other key, `COALESCE` turns a NULL into the one
    key, the text bind survives twice, and a same-label rerun is zero writes.
    """

    async def test_the_label_merges_and_every_other_key_survives(self, db):
        from sqlalchemy import text

        from app.models.models import FuturesMarket
        from app.tasks import futures_price_refresh as fpr

        def _m(ext, meta, source=_BOOKMAKER):
            return FuturesMarket(
                source=source,
                external_id=ext,
                name=ext,
                category="futures",
                market_tier=2,
                status="open",
                market_metadata=meta,
            )

        poll_meta = {
            "kalshi_event_ticker": "KXCOWAGE-2027",
            "event_title": "Colombia minimum wage growth minus inflation in 2027",
        }
        specimen = _m("KXCOWAGE-2027", dict(poll_meta))
        null_meta = _m("KXPOKEMON-26SEPCELULTPR", None)  # ORM stores JSON null
        stale = _m("KXSTALE-27", {"threshold_label": "Above 3.00 pp", "x": 1})
        other = _m("0xpoly", {"a": 1}, source="polymarket")
        db.add_all([specimen, null_meta, stale, other])
        await db.flush()

        async def _write(mid, label):
            return (
                await db.execute(
                    fpr._KALSHI_THRESHOLD_LABEL_WRITE_SQL,
                    {"mid": mid, "label": label},
                )
            ).rowcount

        assert await _write(specimen.id, "Above 4.00 pp") == 1
        assert await _write(specimen.id, "Above 4.00 pp") == 0  # idempotent
        assert await _write(null_meta.id, "Above $1237.81") == 1
        assert await _write(stale.id, "Above 4.00 pp") == 1  # corrected
        assert await _write(other.id, "Above 4.00 pp") == 0  # Kalshi only
        await db.commit()

        rows = dict(
            (
                await db.execute(
                    text("SELECT external_id, market_metadata FROM futures_markets")
                )
            ).fetchall()
        )
        assert rows["KXCOWAGE-2027"] == {**poll_meta, "threshold_label": "Above 4.00 pp"}
        assert rows["KXPOKEMON-26SEPCELULTPR"] == {"threshold_label": "Above $1237.81"}
        assert rows["KXSTALE-27"] == {"threshold_label": "Above 4.00 pp", "x": 1}
        assert rows["0xpoly"] == {"a": 1}

        # SQL NULL, the other non-object shape, gains the one key too.
        await db.execute(
            text("UPDATE futures_markets SET market_metadata = NULL WHERE id = :i"),
            {"i": null_meta.id},
        )
        assert await _write(null_meta.id, "Above $1237.81") == 1
        got = (
            await db.execute(
                text("SELECT market_metadata FROM futures_markets WHERE id = :i"),
                {"i": null_meta.id},
            )
        ).scalar()
        assert got == {"threshold_label": "Above $1237.81"}


# ── #9543 / CERT-3817 — THE LABEL ARM, SELECTOR TO WRITE, ON REAL POSTGRES ────


async def _seed_one_yes(
    session,
    ticker,
    *,
    tier=2,
    volume=None,
    meta=None,
    status="open",
    source=_BOOKMAKER,
    extra_outcome=None,
):
    """A market stored the way the Kalshi poll stores a one-market event: one
    outcome named ``Yes`` (``_kalshi_outcome_name`` rule 1), no snapshot."""
    from app.models.models import FuturesMarket, FuturesOutcome

    market = FuturesMarket(
        source=source,
        external_id=ticker,
        name=ticker,
        category="futures",
        market_tier=tier,
        volume=volume,
        status=status,
        resolution_date=datetime.now(timezone.utc) + timedelta(days=30),
        market_metadata=meta,
    )
    session.add(market)
    await session.flush()
    for name in ["Yes"] + ([extra_outcome] if extra_outcome else []):
        session.add(
            FuturesOutcome(
                market_id=market.id,
                external_id=f"{ticker}-{name}",
                name=name,
                is_winner=False,
            )
        )
    await session.flush()
    return market.id


class TestTheLabelArmReachesTheBoardTheValueArmsCannot9543:
    """CERT-3817's required regression. `/futures/60481264` is tier 2 at volume
    5,170 — under the floor, off the register, off page one, not in play, not a
    series family — so before this arm the task never read it and it printed
    "Yes". Seeded as production stores it; only the venue is faked.
    """

    async def _seed(self, db):
        ids = {
            # the two #9543 specimens
            "pokemon": await _seed_one_yes(
                db, "KXPOKEMON-26SEPCELULTPR", volume=5_170, meta=None
            ),
            "cowage": await _seed_one_yes(
                db,
                "KXCOWAGE-2027",
                volume=4_000,
                meta={"kalshi_event_ticker": "KXCOWAGE-2027"},
            ),
            # selected, but the venue refuses: a plain binary and a failed read
            "plain": await _seed_one_yes(db, "KXINDUS-27JAN01", volume=900, meta={}),
            "unreadable": await _seed_one_yes(db, "KXGONE-27", volume=50, meta={}),
            # never selected
            "labelled": await _seed_one_yes(
                db, "KXDONE-27", meta={"threshold_label": "Above 3.00 pp"}
            ),
            "multi": await _seed_one_yes(db, "KXTWO-27", extra_outcome="No"),
            "resolved": await _seed_one_yes(db, "KXOVER-27", status="resolved"),
            "polymarket": await _seed_one_yes(db, "0xpolyyes", source="polymarket"),
        }
        await db.commit()
        return ids

    async def test_the_selector_admits_both_specimens_and_refuses_the_controls(
        self, db
    ):
        from app.tasks import futures_price_refresh as fpr

        ids = await self._seed(db)
        out = await fpr._scan_threshold_label_candidates(db)
        selected = [m["id"] for m in out]

        assert selected == sorted(
            [ids["pokemon"], ids["cowage"], ids["plain"], ids["unreadable"]]
        )
        assert all(m["arm"] == fpr._ARM_THRESHOLD_LABEL and m["priority"] for m in out)

    async def test_the_real_task_writes_both_labels_and_nothing_else(
        self, db, monkeypatch
    ):
        from sqlalchemy import text

        ids = await self._seed(db)
        labels_by_ticker = {
            "KXPOKEMON-26SEPCELULTPR": "Above $1237.81",
            "KXCOWAGE-2027": "Above 4.00 pp",
        }
        fetched: list[str] = []

        async def _venue(_service, external_id, *, windows=None, labels=None, **_kw):
            fetched.append(external_id)
            if external_id == "KXGONE-27":
                return None
            if labels is not None and external_id in labels_by_ticker:
                labels[external_id] = labels_by_ticker[external_id]
            return _priced(external_id=f"{external_id}-Yes", probability=0.41)

        before = dict(
            (
                await db.execute(text("SELECT id, market_metadata FROM futures_markets"))
            ).fetchall()
        )
        stats = await _drive_the_real_task(monkeypatch, db, {}, fetch=_venue)

        assert sorted(fetched) == sorted(
            ["KXPOKEMON-26SEPCELULTPR", "KXCOWAGE-2027", "KXINDUS-27JAN01", "KXGONE-27"]
        )
        assert stats["threshold_label_candidates"] == 4
        assert stats["threshold_labels_written"] == 2

        after = dict(
            (
                await db.execute(text("SELECT id, market_metadata FROM futures_markets"))
            ).fetchall()
        )
        assert after[ids["pokemon"]] == {"threshold_label": "Above $1237.81"}
        assert after[ids["cowage"]] == {
            "kalshi_event_ticker": "KXCOWAGE-2027",
            "threshold_label": "Above 4.00 pp",
        }
        for control in ("plain", "unreadable", "labelled", "multi", "resolved", "polymarket"):
            assert after[ids[control]] == before[ids[control]], control

        # And the next beat has nothing left to label on either specimen.
        from app.tasks import futures_price_refresh as fpr

        again = {m["id"] for m in await fpr._scan_threshold_label_candidates(db)}
        assert ids["pokemon"] not in again and ids["cowage"] not in again


# ══ #10090: the 30-second venue poll's population and write ═══════════════════
#
# Folded here from its own file (lane1 R1 on PR #11789): this file's
# search-recall step already runs under the all-skipped detector, and ci.yml has
# no room for another step. Two contracts no mock can observe:
#
# * WHO is polled — the population SQL renders the sockets' own predicates
#   (`kalshi_ws._kalshi_slate_event_window`, `polymarket_ws._slate_event_window`,
#   `kalshi_open_contract_stmt`) and the hand-off band, so only a real planner
#   running the real text says which rows it admits.
# * WHAT is written — `_write_prices` with a `PollWrite`: a changed leg moves and
#   gains a point, an unchanged one writes nothing, a row a newer writer touched
#   is left alone with no point, a move inside the history interval moves the row
#   and gains its point on a later pass, and a settled leg is never written.


@pytest.fixture
async def poll_db(monkeypatch):
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.services.database import Base

    # Only the tables this gate touches, with their foreign-key closure: the
    # whole schema carries indexes a local PG14 cannot build, and nothing here
    # reads them.
    wanted = {"sports", "events", "futures_markets", "futures_outcomes", "futures_odds_snapshots"}
    tables, frontier = set(), set(wanted)
    while frontier:
        name = frontier.pop()
        tables.add(name)
        for fk in Base.metadata.tables[name].foreign_keys:
            if fk.column.table.name not in tables:
                frontier.add(fk.column.table.name)
    subset = [t for t in Base.metadata.sorted_tables if t.name in tables]

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        # Drop the WHOLE schema first: the full-schema `db` fixture above leaves
        # tables that reference this subset, and a subset drop would refuse.
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=subset))
    maker = async_sessionmaker(engine, expire_on_commit=False)

    # #10090: the poll's extra writer sessions (`_write_jobs`) open through
    # `get_task_session`, which in production is this same database.
    @asynccontextmanager
    async def task_session(**_kw):
        async with maker() as extra:
            yield extra

    from app.tasks import base as tasks_base

    monkeypatch.setattr(tasks_base, "get_task_session", task_session)
    async with maker() as session:
        yield session
    await engine.dispose()


def _vp_now():
    """Read at each use: a module-level anchor is stale by however long the run
    has taken, and the hand-off band is only 660 s wide (a 12-minute run put
    the 5 h 55 m event outside it)."""
    return datetime.now(timezone.utc)


async def _vp_event(session, *, status="scheduled", starts_in=timedelta(days=2)):
    from sqlalchemy import text

    from app.models.models import Event, Sport

    sport = (
        await session.execute(text("SELECT id FROM sports WHERE key = 'nfl_test'"))
    ).scalar()
    if sport is None:
        row = Sport(key="nfl_test", name="NFL", group="American Football")
        session.add(row)
        await session.flush()
        sport = row.id
    event = Event(
        sport_id=sport,
        home_team_name="Home",
        away_team_name="Away",
        commence_time=_vp_now() + starts_in,
        status=status,
    )
    session.add(event)
    await session.flush()
    return event.id


async def _vp_market(
    session,
    *,
    source,
    ext,
    legs,
    event_id=None,
    tier=1,
    metadata=None,
    status="open",
):
    """``legs``: [(external_id, is_winner, resolution_source)]."""
    from sqlalchemy import text

    from app.models.models import FuturesMarket, FuturesOutcome

    market = FuturesMarket(
        source=source,
        external_id=ext,
        name=f"{ext} market",
        category="futures",
        market_tier=tier,
        status=status,
        event_id=event_id,
        resolution_date=_vp_now() + timedelta(days=30),
        market_metadata=metadata or {},
    )
    session.add(market)
    await session.flush()
    ids = {}
    for leg_ext, is_winner, source_of_grade in legs:
        outcome = FuturesOutcome(
            market_id=market.id,
            external_id=leg_ext,
            name=leg_ext,
            is_winner=is_winner,
            resolution_source=source_of_grade,
            current_probability=0.40,
            current_yes_bid=0.39,
            current_yes_ask=0.41,
        )
        session.add(outcome)
        await session.flush()
        if is_winner is None:
            # The column's server default is FALSE, so the ORM's None does not
            # reach the row; the open arm's NULL leg is written as a raw
            # INSERT writes it.
            await session.execute(
                text("UPDATE futures_outcomes SET is_winner = NULL WHERE id = :o"),
                {"o": outcome.id},
            )
        ids[leg_ext] = outcome.id
    return market.id, ids


async def _vp_population(session, venue, *, open_arm):
    from sqlalchemy import text

    from app.tasks import venue_poll_30s as v

    sql = v.kalshi_population_sql(open_arm) if venue == "kalshi" else v.polymarket_population_sql(open_arm)
    rows = (
        await session.execute(
            text(sql),
            v.population_binds([]),
        )
    ).fetchall()
    return {
        external_id for unit in v.build_units(venue, rows)
        for legs in unit.legs.values() for _, external_id in legs
    }


async def test_kalshi_population_is_shown_minus_both_socket_arms(poll_db):
    db = poll_db
    await _vp_market(
        db, source="kalshi", ext="KXFUT-1",
        legs=[("KXFUT-1-A", False, None), ("KXFUT-1-B", None, None),
              ("KXFUT-1-C", True, "api_settlement"), ("KXFUT-1-D", False, "api_settlement")],
    )
    await _vp_market(db, source="kalshi", ext="KXLOW-1", tier=4, legs=[("KXLOW-1-A", False, None)])
    in_window = await _vp_event(db, starts_in=timedelta(hours=2))
    in_band = await _vp_event(db, starts_in=timedelta(hours=5, minutes=55))
    far = await _vp_event(db, starts_in=timedelta(hours=30))
    live = await _vp_event(db, status="live", starts_in=timedelta(hours=-1))
    for eid, tag in ((in_window, "WIN"), (in_band, "BAND"), (far, "FAR"), (live, "LIVE")):
        await _vp_market(db, source="kalshi", ext=f"KXGAME-{tag}", event_id=eid, tier=5,
                      legs=[(f"KXGAME-{tag}-H", False, None)])
    await db.commit()

    polled = await _vp_population(db, "kalshi", open_arm=True)
    # The open arm streams the NULL leg; settled legs and low-value unlinked
    # markets are not polled; the game socket keeps its window but not the band.
    assert polled == {"KXFUT-1-A", "KXGAME-BAND-H", "KXGAME-FAR-H"}

    polled_arm_off = await _vp_population(db, "kalshi", open_arm=False)
    assert "KXFUT-1-B" in polled_arm_off
    assert "KXGAME-WIN-H" not in polled_arm_off and "KXGAME-LIVE-H" not in polled_arm_off


async def test_population_excludes_old_suspended_props_and_retires_settled_single_winner_markets_413a(poll_db, monkeypatch):
    """#13673 / 413:A: old suspended props excluded, recent suspended & live props polled,
    settled expected_winners=1 market excluded even when winner is api_settlement, and
    multi-winner (expected_winners=2) keeps unsettled siblings."""
    monkeypatch.setenv("PM_WS_PROPS_TO_POLL", "1")
    db = poll_db
    old_susp = await _vp_event(db, status="suspended", starts_in=timedelta(hours=-48))
    rec_susp = await _vp_event(db, status="suspended", starts_in=timedelta(hours=-4))
    live_ev = await _vp_event(db, status="live", starts_in=timedelta(hours=-1))

    prop_cu = {"v": 1, "semantic_type": "player_prop", "venue_type": "prop"}
    moneyline_cu = {"v": 1, "semantic_type": "winner", "venue_type": "moneyline"}

    await _vp_market(db, source="polymarket", ext="PM-OLD-SUSP", event_id=old_susp, tier=5,
                     legs=[("0x-old-susp", False, None)],
                     metadata={"polymarket_event_id": "old", "content_understanding_v1": prop_cu})
    await _vp_market(db, source="polymarket", ext="PM-REC-SUSP", event_id=rec_susp, tier=5,
                     legs=[("0x-rec-susp", False, None)],
                     metadata={"polymarket_event_id": "rec", "content_understanding_v1": prop_cu})
    await _vp_market(db, source="polymarket", ext="PM-LIVE-PROP", event_id=live_ev, tier=5,
                     legs=[("0x-live-prop", False, None)],
                     metadata={"polymarket_event_id": "live", "content_understanding_v1": prop_cu})
    await _vp_market(db, source="polymarket", ext="PM-LIVE-ML", event_id=live_ev, tier=5,
                     legs=[("0x-live-ml", False, None)],
                     metadata={"polymarket_event_id": "ml", "content_understanding_v1": moneyline_cu})
    await _vp_market(db, source="polymarket", ext="PM-ONE-WIN",
                     legs=[("0x-one-win-y", True, "api_settlement"), ("0x-one-win-n", False, None)],
                     metadata={"polymarket_event_id": "onewin", "shape": {"expected_winners": "1"}})
    await _vp_market(db, source="polymarket", ext="PM-TWO-WIN",
                     legs=[("0x-two-win-y", True, None), ("0x-two-win-n", False, None)],
                     metadata={"polymarket_event_id": "twowin", "shape": {"expected_winners": "2"}})
    await db.commit()

    polled = await _vp_population(db, "polymarket", open_arm=False)
    assert "0x-rec-susp" in polled
    assert "0x-live-prop" in polled
    assert "0x-two-win-n" in polled
    assert "0x-old-susp" not in polled
    assert "0x-live-ml" not in polled
    assert "0x-one-win-n" not in polled


async def test_polymarket_population_drops_tokened_markets_only_while_the_open_arm_is_on(poll_db):
    db = poll_db
    await _vp_market(db, source="polymarket", ext="9001", legs=[("0xaaa", False, None)],
                  metadata={"polymarket_event_id": "9001"})
    await _vp_market(db, source="polymarket", ext="9002", legs=[("0xbbb", False, None)],
                  metadata={"polymarket_event_id": "9002", "clob_token_ids": '["1","2"]'})
    await _vp_market(db, source="polymarket", ext="9003", status="resolved",
                  legs=[("0xccc", False, None)], metadata={"polymarket_event_id": "9003"})
    await db.commit()

    assert await _vp_population(db, "polymarket", open_arm=True) == {"0xaaa"}
    assert await _vp_population(db, "polymarket", open_arm=False) == {"0xaaa", "0xbbb"}


async def _vp_poll(db, outcome_ids, *, fetched_at=None):
    from app.tasks.venue_poll_30s import PollWrite, load_state

    stored = await load_state(db, list(outcome_ids))
    return PollWrite(
        fetched_at=fetched_at or datetime.now(timezone.utc),
        now=datetime.now(timezone.utc),
        stored=stored,
        allowed=frozenset(outcome_ids),
    )


@pytest.fixture
def vp_deferred(monkeypatch):
    """The deferred-point set on an in-memory Redis; ``read`` like each pass does."""
    from app.tasks import venue_poll_30s as v
    from tests.test_venue_poll_30s_10090 import _FakeRedis

    fake = _FakeRedis()
    monkeypatch.setattr(v, "_redis", lambda: fake)
    _VP_PENDING.clear()
    return fake


async def _vp_row(db, outcome_id):
    from sqlalchemy import text

    return (
        await db.execute(
            text("SELECT current_probability, (SELECT count(*) FROM futures_odds_snapshots "
                 "WHERE outcome_id = :o) FROM futures_outcomes WHERE id = :o"),
            {"o": outcome_id},
        )
    ).one()


def _vp_points(ids=None):
    """What a pass reads of the deferred set before it writes, then saves after."""
    from app.tasks.venue_poll_30s import DeferredPoints

    points = DeferredPoints.read(ids or _VP_ALL_IDS)
    _VP_PENDING.append(points)
    return points


#: every outcome id a test may write; the fake set answers only for these
_VP_ALL_IDS = list(range(1, 2000))
_VP_PENDING: list = []


def _vp_save_points():
    while _VP_PENDING:
        _VP_PENDING.pop().save()


def _vp_item(ext, prob, bid, ask):
    return {"external_id": ext, "probability": prob, "yes_bid": bid, "yes_ask": ask,
            "last_price": prob}


async def test_a_changed_leg_moves_and_gains_a_point_an_unchanged_one_writes_nothing(poll_db, vp_deferred):
    db = poll_db
    from app.tasks.venue_poll_30s import write_market

    mid, ids = await _vp_market(db, source="kalshi", ext="KXW",
                             legs=[("KXW-A", False, None), ("KXW-B", False, None)])
    await db.commit()
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, ids.values(), fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5))
    await write_market(db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
                       priced=[_vp_item("KXW-A", 0.55, 0.54, 0.56), _vp_item("KXW-B", 0.40, 0.39, 0.41)])
    assert float((await _vp_row(db, ids["KXW-A"]))[0]) == pytest.approx(0.55)
    assert (await _vp_row(db, ids["KXW-A"]))[1] == 1
    assert (await _vp_row(db, ids["KXW-B"]))[1] == 0
    assert stats["rows_updated"] == 1 and stats["legs_unchanged"] == 1


async def test_a_row_a_newer_writer_touched_is_left_alone_with_no_point(poll_db, vp_deferred):
    db = poll_db
    from app.tasks.venue_poll_30s import write_market

    mid, ids = await _vp_market(db, source="kalshi", ext="KXN", legs=[("KXN-A", False, None)])
    await db.commit()
    stats = {"unknown_outcomes": 0}
    # The venue read was sent an hour ago; the row was written since.
    poll = await _vp_poll(db, ids.values(), fetched_at=datetime.now(timezone.utc) - timedelta(hours=1))
    await write_market(db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
                       priced=[_vp_item("KXN-A", 0.70, 0.69, 0.71)])
    prob, points = await _vp_row(db, ids["KXN-A"])
    assert float(prob) == pytest.approx(0.40) and points == 0
    assert stats["legs_newer_writer"] == 1


async def test_the_30_second_poll_clears_a_price_above_the_new_lone_ask(poll_db, vp_deferred):
    from sqlalchemy import select

    from app.models.models import FuturesOutcome
    from app.services.kalshi_api import KalshiAPIService
    from app.tasks.venue_poll_30s import _items_for_market, kalshi_items, write_market
    from tests.test_venue_poll_30s_10090 import _raw

    db = poll_db
    ticker = "KXCEILING-A"
    market_id, ids = await _vp_market(
        db, source="kalshi", ext="KXCEILING", legs=[(ticker, False, None)]
    )
    await db.commit()
    outcome_id = ids[ticker]
    stats = {"unknown_outcomes": 0}
    service = KalshiAPIService(api_key="fixture")
    for bid, ask in (("0.0500", "0.0700"), ("0.0000", "0.0300")):
        found = kalshi_items(service, [_raw(ticker, bid=bid, ask=ask, last="0.0600")], stats)
        poll = await _vp_poll(
            db, ids.values(), fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5)
        )
        await write_market(
            db, venue="kalshi", market_id=market_id,
            priced=_items_for_market("kalshi", [(outcome_id, ticker)], found),
            poll=poll, stats=stats, deferred=_vp_points(),
        )
    row = (await db.execute(
        select(
            FuturesOutcome.current_probability,
            FuturesOutcome.current_yes_bid,
            FuturesOutcome.current_yes_ask,
        ).where(FuturesOutcome.id == outcome_id)
    )).one()
    assert row[0] is None
    assert tuple(float(value) for value in row[1:]) == pytest.approx((0.0, 0.03))
    assert (await _vp_row(db, outcome_id))[1] == 1


async def test_a_move_inside_the_interval_moves_the_row_and_gains_its_point_later(poll_db, vp_deferred):
    db = poll_db
    from app.models.models import FuturesOddsSnapshot
    from app.tasks.venue_poll_30s import HISTORY_MIN_INTERVAL_S, write_market

    mid, ids = await _vp_market(db, source="kalshi", ext="KXH", legs=[("KXH-A", False, None)])
    oid = ids["KXH-A"]
    db.add(FuturesOddsSnapshot(
        outcome_id=oid, bookmaker="kalshi", probability=0.40,
        captured_at=datetime.now(timezone.utc) - timedelta(seconds=10),
    ))
    await db.commit()
    future = datetime.now(timezone.utc) + timedelta(seconds=5)
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, [oid], fetched_at=future)
    await write_market(db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
                       priced=[_vp_item("KXH-A", 0.41, 0.40, 0.42)])
    prob, points = await _vp_row(db, oid)
    assert float(prob) == pytest.approx(0.41) and points == 1  # row moved, no new point
    assert stats["history_deferred"] == 1
    _vp_save_points()

    # The next pass after the interval reads the same price: a trailing point.
    later = await _vp_poll(db, [oid], fetched_at=future + timedelta(seconds=5))
    later.now = later.now + timedelta(seconds=HISTORY_MIN_INTERVAL_S + 1)
    await write_market(db, venue="kalshi", market_id=mid, poll=later, stats=stats, deferred=_vp_points(),
                       priced=[_vp_item("KXH-A", 0.41, 0.40, 0.42)])
    assert (await _vp_row(db, oid))[1] == 2
    assert stats["history_trailing_points"] == 1


async def test_a_settled_leg_is_never_written(poll_db, vp_deferred):
    db = poll_db
    from app.tasks.venue_poll_30s import write_market

    mid, ids = await _vp_market(db, source="kalshi", ext="KXS",
                             legs=[("KXS-A", True, "api_settlement"), ("KXS-B", False, "api_settlement")])
    await db.commit()
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, ids.values(), fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5))
    await write_market(db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
                       priced=[_vp_item("KXS-A", 0.55, 0.54, 0.56), _vp_item("KXS-B", 0.55, 0.54, 0.56)])
    for oid in ids.values():
        prob, points = await _vp_row(db, oid)
        assert float(prob) == pytest.approx(0.40) and points == 0
    assert stats["unknown_outcomes"] == 2


# ── #10090 lane1 R1/R2 on #11793: the poll never waits on a held row, and never
#    restores a price a socket withdrew after the poll's read was sent ─────────


async def _vp_hold(engine, outcome_id):
    """An open transaction holding one leg, the way a socket save does."""
    from sqlalchemy import text

    holder = await engine.connect()
    await holder.begin()
    await holder.execute(
        text("UPDATE futures_outcomes SET current_probability = 0.45 WHERE id = :o"),
        {"o": outcome_id},
    )
    return holder


async def _vp_timed(coro):
    import time

    t0 = time.monotonic()
    out = await coro
    return out, time.monotonic() - t0


async def test_the_poll_skips_a_held_leg_and_never_holds_its_siblings_waiting(poll_db, vp_deferred):
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.tasks.venue_poll_30s import write_market

    db = poll_db
    mid, ids = await _vp_market(db, source="kalshi", ext="KXL",
                                legs=[("KXL-A", False, None), ("KXL-B", False, None)])
    await db.commit()
    engine = create_async_engine(DB_URL)
    holder = await _vp_hold(engine, ids["KXL-B"])
    third = await engine.connect()
    # get_task_session's bound: a poll that waits shows as ~2 s and an error.
    await db.execute(text("SET lock_timeout = '2s'"))
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, ids.values(), fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5))

    async def third_writer_of_a():
        await asyncio.sleep(0.5)  # after the poll has written A
        await third.begin()
        await third.execute(text("SET LOCAL lock_timeout = '1s'"))
        out, waited = await _vp_timed(third.execute(
            text("UPDATE futures_outcomes SET current_probability = 0.50 WHERE id = :o"),
            {"o": ids["KXL-A"]},
        ))
        await third.rollback()
        return waited

    try:
        (_, poll_s), third_s = await asyncio.gather(
            _vp_timed(write_market(db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
                                   priced=[_vp_item("KXL-A", 0.55, 0.54, 0.56),
                                           _vp_item("KXL-B", 0.60, 0.59, 0.61)])),
            third_writer_of_a(),
        )
    finally:
        await holder.rollback()
        await holder.close()
        await third.close()
        await engine.dispose()
    assert poll_s < 1.0 and third_s < 0.5
    assert stats["rows_updated"] == 1 and stats["legs_held"] == 1
    assert "legs_newer_writer" not in stats
    assert float((await _vp_row(db, ids["KXL-A"]))[0]) == pytest.approx(0.55)
    assert float((await _vp_row(db, ids["KXL-B"]))[0]) == pytest.approx(0.40)
    rank = dict((await db.execute(
        text("SELECT id, rank FROM futures_outcomes WHERE market_id = :m"), {"m": mid}
    )).fetchall())
    # A is re-ranked; the held B keeps its rank for the next pass.
    assert rank[ids["KXL-A"]] == 1 and rank[ids["KXL-B"]] is None


async def test_the_rerank_skips_a_held_leg_the_price_write_never_touched(poll_db, vp_deferred):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.tasks.venue_poll_30s import write_market

    db = poll_db
    mid, ids = await _vp_market(db, source="kalshi", ext="KXR",
                                legs=[("KXR-A", False, None), ("KXR-B", False, None)])
    await db.commit()
    engine = create_async_engine(DB_URL)
    # B is held and not in this read: only the rerank would reach it.
    holder = await _vp_hold(engine, ids["KXR-B"])
    await db.execute(text("SET lock_timeout = '2s'"))
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, [ids["KXR-A"]], fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5))
    try:
        _, poll_s = await _vp_timed(write_market(
            db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
            priced=[_vp_item("KXR-A", 0.55, 0.54, 0.56)],
        ))
    finally:
        await holder.rollback()
        await holder.close()
        await engine.dispose()
    assert poll_s < 1.0 and stats["rows_updated"] == 1
    assert float((await _vp_row(db, ids["KXR-A"]))[0]) == pytest.approx(0.55)


async def test_the_poll_never_restores_a_price_the_socket_withdrew_after_its_read(poll_db, vp_deferred):
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.tasks.polymarket_ws import withdraw_book_refuted_prices
    from app.tasks.venue_poll_30s import write_market

    db = poll_db
    mid, ids = await _vp_market(db, source="polymarket", ext="9100", legs=[("0xabc", False, None)])
    oid = ids["0xabc"]
    await db.execute(text("UPDATE futures_outcomes SET last_updated = now() - interval '1 hour', "
                          "price_changed_at = now() - interval '1 hour' WHERE id = :o"), {"o": oid})
    await db.commit()
    # The poll's read is sent (a tight book at 0.42) ...
    fetched_at = (await db.execute(text("SELECT clock_timestamp()"))).scalar_one()
    await db.commit()
    await asyncio.sleep(0.05)
    # ... then the socket sees the book go wide and withdraws the held 0.40
    # (#9934: price NULL, `price_changed_at` moves, `last_updated` does not) ...
    engine = create_async_engine(DB_URL)
    async with async_sessionmaker(engine)() as sock:
        withdrawn = await withdraw_book_refuted_prices(sock, {oid: (0.60, 0.99)})
        await sock.commit()
    await engine.dispose()
    assert [r[0] for r in withdrawn] == [oid]
    await db.commit()
    # ... then the poll's write of its earlier read lands, and yields.
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, [oid], fetched_at=fetched_at)
    await write_market(db, venue="polymarket", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
                       priced=[_vp_item("0xabc", 0.42, 0.41, 0.43)])
    prob, points = await _vp_row(db, oid)
    assert prob is None and points == 0
    assert stats["legs_newer_writer"] == 1 and "legs_held" not in stats


# ── #10090 lane1 G1 on #11793: both poll lock sites take FOR NO KEY UPDATE, so a
#    pending snapshot INSERT (its FK check holds FOR KEY SHARE on the leg) is
#    neither skipped as `legs_held` nor waited on. FOR UPDATE would be both ─────


async def _vp_pending_snapshot(engine, outcome_id):
    """An open transaction with a snapshot INSERT pending on one leg; returns it
    and its relation lock modes on futures_outcomes (the FK's KEY SHARE)."""
    from sqlalchemy import func, insert, text

    from app.models.models import FuturesOddsSnapshot

    holder = await engine.connect()
    await holder.begin()
    await holder.execute(insert(FuturesOddsSnapshot).values(
        outcome_id=outcome_id, bookmaker="kalshi", probability=0.4, captured_at=func.now(), reading_count=1,
    ))
    mode = (await holder.execute(text(
        "SELECT string_agg(l.mode, ',') FROM pg_locks l WHERE l.pid = pg_backend_pid() "
        "AND l.locktype = 'relation' AND l.relation = 'futures_outcomes'::regclass"
    ))).scalar_one()
    return holder, mode


async def test_the_poll_writes_a_leg_with_a_pending_snapshot_insert_without_skipping_or_waiting(
    poll_db, vp_deferred
):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.tasks.venue_poll_30s import write_market

    db = poll_db
    mid, ids = await _vp_market(db, source="kalshi", ext="KXK",
                                legs=[("KXK-A", False, None), ("KXK-B", False, None)])
    await db.commit()
    engine = create_async_engine(DB_URL)
    holder, mode = await _vp_pending_snapshot(engine, ids["KXK-B"])
    await db.execute(text("SET lock_timeout = '2s'"))
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, ids.values(), fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5))
    try:
        _, poll_s = await _vp_timed(write_market(
            db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
            priced=[_vp_item("KXK-A", 0.55, 0.54, 0.56), _vp_item("KXK-B", 0.60, 0.59, 0.61)],
        ))
    finally:
        await holder.rollback()
        await holder.close()
        await engine.dispose()
    assert "RowShareLock" in (mode or "")  # the case is real: the FK check holds KEY SHARE
    assert poll_s < 1.0
    assert stats["rows_updated"] == 2
    assert "legs_held" not in stats and "legs_newer_writer" not in stats
    assert float((await _vp_row(db, ids["KXK-B"]))[0]) == pytest.approx(0.60)


async def test_the_rerank_reaches_a_leg_with_a_pending_snapshot_insert_without_skipping_or_waiting(
    poll_db, vp_deferred
):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.tasks.venue_poll_30s import write_market

    db = poll_db
    mid, ids = await _vp_market(db, source="kalshi", ext="KXQ",
                                legs=[("KXQ-A", False, None), ("KXQ-B", False, None)])
    await db.commit()
    engine = create_async_engine(DB_URL)
    # B has a snapshot INSERT pending and is not in this read: only the rerank reaches it.
    holder, mode = await _vp_pending_snapshot(engine, ids["KXQ-B"])
    await db.execute(text("SET lock_timeout = '2s'"))
    stats = {"unknown_outcomes": 0}
    poll = await _vp_poll(db, [ids["KXQ-A"]], fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5))
    try:
        _, poll_s = await _vp_timed(write_market(
            db, venue="kalshi", market_id=mid, poll=poll, stats=stats, deferred=_vp_points(),
            priced=[_vp_item("KXQ-A", 0.55, 0.54, 0.56)],
        ))
    finally:
        await holder.rollback()
        await holder.close()
        await engine.dispose()
    rank = dict((await db.execute(
        text("SELECT id, rank FROM futures_outcomes WHERE market_id = :m"), {"m": mid}
    )).fetchall())
    assert "RowShareLock" in (mode or "")
    assert poll_s < 1.0
    assert rank[ids["KXQ-A"]] == 1 and rank[ids["KXQ-B"]] == 2


async def test_clob_items_write_every_leg_convention_then_skip_unchanged_markets(poll_db, vp_deferred):
    """The CLOB path's items through the first build's writer: a field's bare
    legs, a ``_yes``/``_no`` pair and a bare + ``_side1`` pair each take the
    side ``_write_prices`` gives them; a second identical pass writes nothing and
    skips each market before the writer's own read."""
    db = poll_db
    from app.tasks import venue_poll_pm_clob as clob
    from app.tasks.venue_poll_30s import Unit, _write_group

    field_id, field = await _vp_market(db, source="polymarket", ext="7001",
                                       legs=[("0xa", False, None), ("0xb", False, None)])
    pair_id, pair = await _vp_market(db, source="polymarket", ext="7002",
                                     legs=[("0xd_yes", False, None), ("0xd_no", False, None)])
    side_id, side = await _vp_market(db, source="polymarket", ext="7003",
                                     legs=[("0xe", False, None), ("0xe_side1", False, None)])
    await db.commit()
    units = [Unit("7001", {field_id: [(field["0xa"], "0xa"), (field["0xb"], "0xb")]}),
             Unit("7002", {pair_id: [(pair["0xd_yes"], "0xd_yes"), (pair["0xd_no"], "0xd_no")]}),
             Unit("7003", {side_id: [(side["0xe"], "0xe"), (side["0xe_side1"], "0xe_side1")]})]
    token_of = {"0xa": "ta", "0xb": "tb", "0xd": "td", "0xe": "te"}
    tops = {"ta": (0.42, 0.50), "tb": (None, 0.03), "td": (0.60, 0.62), "te": (0.20, 0.24)}

    async def one_pass():
        stats = {"errors": [], "unknown_outcomes": 0}
        priced: set = set()
        found = clob._price_group(units, token_of, tops, priced, stats)
        await _write_group(db, "polymarket", units, found,
                           datetime.now(timezone.utc) + timedelta(seconds=5), stats)
        return stats

    stats = await one_pass()
    expect = {field["0xa"]: 0.46, field["0xb"]: 0.40,  # 0xb: no bid → untouched
              pair["0xd_yes"]: 0.61, pair["0xd_no"]: 0.39,
              side["0xe"]: 0.22, side["0xe_side1"]: 0.78}
    for oid, prob in expect.items():
        assert float((await _vp_row(db, oid))[0]) == pytest.approx(prob), oid
    assert stats["rows_updated"] == 5 and stats["history_points"] == 5
    assert stats["clob_refused_no_book"] == 1 and stats["errors"] == []

    again = await one_pass()
    assert again.get("rows_updated", 0) == 0 and again["markets_unchanged"] == 3
    for oid in expect:
        assert (await _vp_row(db, oid))[1] == (0 if oid == field["0xb"] else 1)


async def test_unchanged_aged_legs_restamp_last_updated_and_volume_without_snapshots_or_moved(
    poll_db, vp_deferred, monkeypatch
):
    """Unchanged healthy legs older than 12h get ``last_updated`` (#2024) and
    #8265 ``volume_24h`` + ``volume_24h_at`` touched on the DB row, while
    leaving prices, deltas, snapshots, ``rerank``, and ``pm_hot_props`` alone."""
    from sqlalchemy import text

    from app.tasks import pm_hot_props
    from app.tasks.venue_poll_30s import Unit, _write_group, write_market

    db = poll_db
    # 1) Kalshi: one aged unchanged leg (13h) and one fresh unchanged leg (1h).
    mid, ids = await _vp_market(
        db,
        source="kalshi",
        ext="KXRST",
        legs=[("KXRST-OLD", False, None), ("KXRST-NEW", False, None)],
    )
    old_id, new_id = ids["KXRST-OLD"], ids["KXRST-NEW"]
    await db.execute(
        text(
            "UPDATE futures_outcomes "
            "   SET last_updated = now() - interval '25 hours', "
            "       price_changed_at = now() - interval '25 hours', "
            "       probability_change_24h = 0.05 "
            " WHERE id = :o"
        ),
        {"o": old_id},
    )
    await db.execute(
        text(
            "UPDATE futures_outcomes "
            "   SET last_updated = now() - interval '1 hour', "
            "       price_changed_at = now() - interval '1 hour' "
            " WHERE id = :o"
        ),
        {"o": new_id},
    )
    await db.commit()

    before = {
        row[0]: row
        for row in (
            await db.execute(
                text(
                    "SELECT id, last_updated, price_changed_at FROM futures_outcomes "
                    " WHERE id IN (:a, :b)"
                ),
                {"a": old_id, "b": new_id},
            )
        ).fetchall()
    }
    stats = {"unknown_outcomes": 0, "errors": []}
    poll = await _vp_poll(
        db, ids.values(), fetched_at=datetime.now(timezone.utc) + timedelta(seconds=5)
    )
    await write_market(
        db,
        venue="kalshi",
        market_id=mid,
        poll=poll,
        stats=stats,
        deferred=_vp_points(),
        priced=[
            {**_vp_item("KXRST-OLD", 0.40, 0.39, 0.41), "volume_24h": 512.0},
            {**_vp_item("KXRST-NEW", 0.40, 0.39, 0.41), "volume_24h": 512.0},
        ],
    )
    assert stats.get("legs_restamped") == 1
    assert "markets_moved" not in stats and "rows_updated" not in stats
    assert poll.moved == []

    old_row = (
        await db.execute(
            text(
                "SELECT current_probability, last_updated, price_changed_at, "
                "       probability_change_24h, volume_24h, volume_24h_at "
                "  FROM futures_outcomes WHERE id = :o"
            ),
            {"o": old_id},
        )
    ).one()
    assert float(old_row[0]) == pytest.approx(0.40)
    assert old_row[1] > before[old_id][1]
    assert old_row[2] == before[old_id][2]  # price_changed_at untouched
    assert float(old_row[3]) == pytest.approx(0.05)  # 24h delta untouched
    assert float(old_row[4]) == pytest.approx(512.0)
    assert old_row[5] == old_row[1]  # #8265 exact transaction func.now()
    assert (await _vp_row(db, old_id))[1] == 0  # no snapshot written

    new_lu = (
        await db.execute(
            text("SELECT last_updated FROM futures_outcomes WHERE id = :o"),
            {"o": new_id},
        )
    ).scalar_one()
    assert new_lu == before[new_id][1]

    # 2) Polymarket via `_write_group`: aged unchanged market queues restamp
    #    and never calls pm_hot_props.record_moved.
    pm_mid, pm_ids = await _vp_market(
        db, source="polymarket", ext="7099", legs=[("0xr_yes", False, None)]
    )
    pm_oid = pm_ids["0xr_yes"]
    await db.execute(
        text(
            "UPDATE futures_outcomes "
            "   SET last_updated = now() - interval '25 hours', "
            "       price_changed_at = now() - interval '25 hours' "
            " WHERE id = :o"
        ),
        {"o": pm_oid},
    )
    await db.commit()
    recorded: list[int] = []
    monkeypatch.setattr(pm_hot_props, "record_moved", lambda ids: recorded.extend(ids))
    pm_stats = {"unknown_outcomes": 0, "errors": []}
    await _write_group(
        db,
        "polymarket",
        [Unit("7099", {pm_mid: [(pm_oid, "0xr_yes")]})],
        {"7099": [_vp_item("0xr", 0.40, 0.39, 0.41)]},
        datetime.now(timezone.utc) + timedelta(seconds=5),
        pm_stats,
    )
    assert pm_stats.get("legs_restamped") == 1
    assert recorded == []
    assert (await _vp_row(db, pm_oid))[1] == 0


# ══ #10090: the 3-minute Polymarket tail rotation (`venue_poll_pm_tail`) ══════
#
# Folded here for the same reason as the 30-second poll's cases above: this
# file's step already runs under the all-skipped detector, and ci.yml has no
# room for another step. What only a real database can say:
#
# * WHO is priced — the candidate read renders the game socket's window and the
#   30-second poll's shown pool, and the metadata chunk applies the poll writer's
#   liveness and the persisted-token predicate; the pairing is the socket's.
# * WHAT a pass writes — through the 30-second poll's writer: a moved leg moves
#   and gains a point, an unchanged one writes nothing, a refused book leaves the
#   row, a held row is skipped without a wait, a row written after the book read
#   is left alone, the history bound is 900 s / 0.03, and shadow writes nothing.


class _TailService:
    """The CLOB's ``POST /prices``, answering ``tops``."""

    def __init__(self, tops):
        self.tops = tops
        self.reads: list[list[str]] = []

    async def get_book_tops(self, tokens):
        self.reads.append(list(tokens))
        return {t: self.tops[t] for t in tokens if t in self.tops}


@pytest.fixture
def tail_wired(monkeypatch, vp_deferred):
    """The tail module with its cursor/back-off in memory and no served signal."""
    from app.tasks import venue_poll_pm_tail as tail

    monkeypatch.setattr(tail, "_POPULATION", {})
    monkeypatch.setattr(tail, "shown_market_ids", lambda: [])
    monkeypatch.setattr(tail, "read_cursor", lambda _name: None)
    monkeypatch.setattr(tail, "write_cursor", lambda _name, _key: None)
    monkeypatch.setattr(tail, "clear_backoff", lambda _name: None)
    return tail


def _tok(cond):
    return [f"{cond}-t0", f"{cond}-t1"]


def text_(sql):
    from sqlalchemy import text

    return text(sql)


async def _tail_population(db, tail, *, exclude_shown=False):
    import time

    tail._POPULATION.clear()
    return await tail.load_tail_population(db, exclude_shown=exclude_shown, now_mono=time.monotonic())


async def test_tail_population_is_the_tokened_markets_the_game_socket_window_does_not_hold(
    poll_db, tail_wired, monkeypatch
):
    import json

    from app.tasks import polymarket_ws

    # This geometry is the 6 h game-socket window (WIN inside it, BAND in its
    # hand-off band, FAR past it); production's `PM_WS_UPCOMING_HOURS` is 1 h
    # since the settings freeze, so pin the window this test is drawn for.
    monkeypatch.setattr(polymarket_ws, "PM_WS_UPCOMING_HOURS", 6)
    db, tail = poll_db, tail_wired
    t4 = {"tier": 4}
    await _vp_market(db, source="polymarket", ext="T-U1", legs=[("0xu1_yes", False, None), ("0xu1_no", False, None)],
                     metadata={"clob_token_ids": _tok("0xu1")}, **t4)
    await _vp_market(db, source="polymarket", ext="T-U2", legs=[("0xu2", False, None)], **t4)  # no token key
    await _vp_market(db, source="polymarket", ext="T-U3", status="resolved",
                     legs=[("0xu3", False, None)], metadata={"clob_token_ids": ["x"]}, **t4)
    await _vp_market(db, source="polymarket", ext="T-FIELD",
                     legs=[("0xf1", False, None), ("0xf2", False, None), ("0xf3", True, "api_settlement")],
                     metadata={"clob_yes_token_by_outcome": {}}, **t4)
    field_id = (await db.execute(text_("SELECT id FROM futures_markets WHERE external_id = 'T-FIELD'"))).scalar()
    oids = dict((await db.execute(text_(
        "SELECT external_id, id FROM futures_outcomes WHERE market_id = :m"), {"m": field_id})).fetchall())
    await db.execute(text_(
        "UPDATE futures_markets SET market_metadata = CAST(:md AS jsonb) WHERE id = :m"),
        {"m": field_id, "md": json.dumps({"clob_yes_token_by_outcome": {
            str(oids["0xf1"]): "f1-yes", str(oids["0xf2"]): "f2-yes", str(oids["0xf3"]): "f3-yes"}})})
    await _vp_market(db, source="polymarket", ext="T-SHOWN", tier=1,
                     legs=[("0xs", False, None)], metadata={"clob_yes_token_by_outcome": {}})
    shown_id = (await db.execute(text_("SELECT id FROM futures_markets WHERE external_id = 'T-SHOWN'"))).scalar()
    shown_leg = (await db.execute(text_("SELECT id FROM futures_outcomes WHERE market_id = :m"), {"m": shown_id})).scalar()
    await db.execute(text_("UPDATE futures_markets SET market_metadata = CAST(:md AS jsonb) WHERE id = :m"),
                     {"m": shown_id, "md": json.dumps({"clob_yes_token_by_outcome": {str(shown_leg): "s-yes"}})})
    for tag, kw in (("WIN", {"starts_in": timedelta(hours=2)}),
                    ("BAND", {"starts_in": timedelta(hours=5, minutes=55)}),
                    ("FAR", {"starts_in": timedelta(hours=30)}),
                    ("LIVE", {"status": "live", "starts_in": timedelta(hours=-1)})):
        eid = await _vp_event(db, **kw)
        cond = f"0xg{tag.lower()}"
        await _vp_market(db, source="polymarket", ext=f"T-G-{tag}", event_id=eid, tier=5,
                         legs=[(f"{cond}_yes", False, None), (f"{cond}_no", False, None)],
                         metadata={"clob_token_ids": _tok(cond)})
    await db.commit()

    units, token_of, counts = await _tail_population(db, tail)
    by_market = {u.key: sorted(ext for legs in u.legs.values() for _o, ext in legs) for u in units}
    names = dict((await db.execute(text_("SELECT id::text, external_id FROM futures_markets"))).fetchall())
    assert {names[k]: legs for k, legs in by_market.items()} == {
        "T-U1": ["0xu1_no", "0xu1_yes"],
        "T-FIELD": ["0xf1", "0xf2"],          # the graded leg is never priced
        "T-SHOWN": ["0xs"],
        "T-G-BAND": ["0xgband_no", "0xgband_yes"],  # the socket may not have it yet
        "T-G-FAR": ["0xgfar_no", "0xgfar_yes"],
    }
    assert token_of["0xu1"] == "0xu1-t0" and token_of["0xf1"] == "f1-yes" and token_of["0xgfar"] == "0xgfar-t0"
    assert counts["legs_graded"] == 1

    # With the 30-second poll running Polymarket, its shown pool is its own:
    # the high-value unlinked market and the linked games inside its horizon.
    units, _t, _c = await _tail_population(db, tail, exclude_shown=True)
    assert {names[u.key] for u in units} == {"T-U1", "T-FIELD"}


async def _tail_market(db, ext, legs, *, conds=None):
    """An unlinked tier-4 tokened market: ``legs`` external ids, tokens by condition."""
    import json

    mid, ids = await _vp_market(db, source="polymarket", ext=ext, tier=4,
                                legs=[(e, False, None) for e in legs])
    yes = {str(ids[e]): f"{e.split('_')[0]}-t0" for e in legs if not e.endswith(("_no", "_side1"))}
    await db.execute(text_("UPDATE futures_markets SET market_metadata = CAST(:md AS jsonb) WHERE id = :m"),
                     {"m": mid, "md": json.dumps({"clob_yes_token_by_outcome": yes} if conds is None
                                                 else {"clob_token_ids": conds})})
    return mid, ids


async def _tail_pass(db, tail, tops, *, mode="write", offset=0.0):
    import time

    units, token_of, _counts = await _tail_population(db, tail)
    stats = {"errors": [], "unknown_outcomes": 0}
    service = _TailService(tops)
    t0 = time.monotonic()
    await tail.rotate_tail(db, service, units, token_of, mode=mode,
                           deadline=time.monotonic() + 30, offset=offset, stats=stats)
    stats["_elapsed"] = time.monotonic() - t0
    return stats, service


async def test_tail_pass_writes_moves_skips_unchanged_refused_and_held_rows_without_waiting(
    poll_db, tail_wired
):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    db, tail = poll_db, tail_wired
    _m1, pair = await _tail_market(db, "T-PAIR", ["0xp_yes", "0xp_no"], conds=["0xp-t0", "0xp-t1"])
    _m2, same = await _tail_market(db, "T-SAME", ["0xq"])
    _m3, refused = await _tail_market(db, "T-REFUSED", ["0xr"])
    _m4, held = await _tail_market(db, "T-HELD", ["0xh"])
    _m5, mixed = await _tail_market(db, "T-MIXED", ["0xm1", "0xm2"])
    await db.commit()
    engine = create_async_engine(DB_URL)
    holder = await _vp_hold(engine, held["0xh"])
    await db.execute(text("SET lock_timeout = '2s'"))
    try:
        stats, service = await _tail_pass(db, tail, {
            "0xp-t0": (0.60, 0.62),   # moved: Yes 0.61, its No leg 0.39
            "0xq-t0": (0.39, 0.41),   # equals the row
            "0xr-t0": (None, 0.03),   # D1: no bid → counted, row left
            "0xh-t0": (0.70, 0.72),   # moved, but another transaction holds the row
            "0xm1-t0": (0.39, 0.41),  # a field: this leg equals its row...
            "0xm2-t0": (0.20, 0.22),  # ...and its sibling moved
        })
    finally:
        await holder.rollback()
        await holder.close()
        await engine.dispose()

    assert len(service.reads) == 1 and sorted(service.reads[0]) == [
        "0xh-t0", "0xm1-t0", "0xm2-t0", "0xp-t0", "0xq-t0", "0xr-t0"]
    assert float((await _vp_row(db, pair["0xp_yes"]))[0]) == pytest.approx(0.61)
    assert float((await _vp_row(db, pair["0xp_no"]))[0]) == pytest.approx(0.39)
    assert [(await _vp_row(db, pair[e]))[1] for e in ("0xp_yes", "0xp_no")] == [1, 1]
    for oid in (same["0xq"], refused["0xr"], held["0xh"], mixed["0xm1"]):
        prob, points = await _vp_row(db, oid)
        assert float(prob) == pytest.approx(0.40) and points == 0, oid
    assert [float(x) for x in await _vp_row(db, mixed["0xm2"])] == [pytest.approx(0.21), 1]
    assert stats["rows_updated"] == 3 and stats["history_points"] == 3
    assert stats["markets_unchanged"] == 1 and stats["legs_unchanged"] == 1
    assert stats["tail_book_refused"] == 1 and stats["tail_book_refused_no_book"] == 1
    assert stats["legs_held"] == 1
    assert stats["_elapsed"] < 1.5  # never waited on the held row's 2 s lock_timeout
    assert stats["stopped"] == "done" and stats["errors"] == []


async def test_tail_pass_leaves_a_row_written_after_its_book_read(poll_db, tail_wired):
    db, tail = poll_db, tail_wired
    _mid, ids = await _tail_market(db, "T-NEWER", ["0xn"])
    await db.commit()
    # The book read was sent an hour before the row's last write (a socket save).
    stats, _service = await _tail_pass(db, tail, {"0xn-t0": (0.70, 0.72)}, offset=3600.0)
    prob, points = await _vp_row(db, ids["0xn"])
    assert float(prob) == pytest.approx(0.40) and points == 0
    assert stats["legs_newer_writer"] == 1


async def test_tail_history_bound_is_900_s_or_a_three_point_move(poll_db, tail_wired):
    from app.models.models import FuturesOddsSnapshot

    db, tail = poll_db, tail_wired
    _mid, ids = await _tail_market(db, "T-HIST", ["0xk"])
    oid = ids["0xk"]
    db.add(FuturesOddsSnapshot(outcome_id=oid, bookmaker="polymarket", probability=0.40,
                               captured_at=datetime.now(timezone.utc) - timedelta(minutes=5)))
    await db.commit()

    # 2 points, 5 minutes after the last point: the row moves, the point waits.
    # (The 30-second poll's 120 s bound would write it now.)
    stats, _s = await _tail_pass(db, tail, {"0xk-t0": (0.41, 0.43)}, offset=-5.0)
    prob, points = await _vp_row(db, oid)
    assert float(prob) == pytest.approx(0.42) and points == 1
    assert stats["history_deferred"] == 1
    _vp_save_points()

    # 5 points from the last point: a big move writes at once.
    stats, _s = await _tail_pass(db, tail, {"0xk-t0": (0.44, 0.46)}, offset=-5.0)
    prob, points = await _vp_row(db, oid)
    assert float(prob) == pytest.approx(0.45) and points == 2
    assert stats["history_points"] == 1


async def test_tail_shadow_pass_writes_nothing_and_grades_against_the_fresh_row(poll_db, tail_wired):
    db, tail = poll_db, tail_wired
    _mid, ids = await _tail_market(db, "T-SHADOW", ["0xw_yes", "0xw_no"], conds=["0xw-t0", "0xw-t1"])
    await db.commit()
    stats, service = await _tail_pass(db, tail, {"0xw-t0": (0.60, 0.62)}, mode="shadow")
    for ext in ("0xw_yes", "0xw_no"):
        prob, points = await _vp_row(db, ids[ext])
        assert float(prob) == pytest.approx(0.40) and points == 0
    assert service.reads == [["0xw-t0"]]
    # Both rows were written just now (the seed): Yes 0.61 vs 0.40 disagrees,
    # No 0.39 vs 0.40 agrees inside 0.01.
    assert stats["tail_disagree"] == 1 and stats["tail_agree"] == 1
    assert stats["tail_would_write"] == 2 and "rows_updated" not in stats


async def test_polymarket_population_takes_the_socket_games_props_only_when_switched(
        poll_db, monkeypatch):
    """#10090 `PM_WS_PROPS_TO_POLL` (Alex 2026-11-01): a live game's
    venue-labelled prop joins the population; its moneyline, an unlabelled
    market and an old-version label stay with the socket."""
    db = poll_db
    live = await _vp_event(db, status="live", starts_in=timedelta(hours=-1))

    def label(venue_type, v=1):
        return {"content_understanding_v1": {"v": v, "semantic_type": venue_type,
                                             "venue_type": venue_type},
                "polymarket_event_id": "7001"}

    await _vp_market(db, source="polymarket", ext="0xp01", event_id=live,
                     legs=[("0xp01", False, None)], metadata=label("total"))
    await _vp_market(db, source="polymarket", ext="0xm01", event_id=live,
                     legs=[("0xm01", False, None)], metadata=label("moneyline"))
    await _vp_market(db, source="polymarket", ext="0xu01", event_id=live,
                     legs=[("0xu01", False, None)], metadata={"polymarket_event_id": "7001"})
    await _vp_market(db, source="polymarket", ext="0xf01", event_id=live,
                     legs=[("0xf01", False, None)], metadata=label("total", v=999))
    await db.commit()

    # Off is an explicit "0": the switch is on by default since the settings
    # freeze (production since 2026-11-01, docs/live-settings.md).
    monkeypatch.setenv("PM_WS_PROPS_TO_POLL", "0")
    assert await _vp_population(db, "polymarket", open_arm=False) == set()
    monkeypatch.setenv("PM_WS_PROPS_TO_POLL", "1")
    assert await _vp_population(db, "polymarket", open_arm=False) == {"0xp01"}
    monkeypatch.delenv("PM_WS_PROPS_TO_POLL", raising=False)
    assert await _vp_population(db, "polymarket", open_arm=False) == {"0xp01"}


async def test_polymarket_player_lines_keep_polling_then_withdraw_only_confirmed_empty_books(
    poll_db, vp_deferred, monkeypatch
):
    from sqlalchemy import select, text, update

    from app.models.models import Event, FuturesMarket, FuturesOutcome
    from app.services.polymarket_api import PolymarketEvent, PolymarketMarket
    from app.tasks import venue_poll_30s as v

    db = poll_db
    monkeypatch.setenv("PM_WS_PROPS_TO_POLL", "1")
    event_id = await _vp_event(db, status="live", starts_in=timedelta(hours=-2))
    tip = (await db.execute(select(Event.commence_time).where(Event.id == event_id))).scalar_one()
    label = {"polymarket_event_id": "7001", "content_understanding_v1": {
        "v": 1, "semantic_type": "total", "venue_type": "total",
    }}

    async def seed(condition, name, chance):
        market_id, legs = await _vp_market(
            db, source="polymarket", ext=condition, event_id=event_id,
            legs=[(condition + "_yes", False, None)], metadata=label,
        )
        await db.execute(update(FuturesMarket).where(FuturesMarket.id == market_id).values(
            name=name, category="game_prop", resolution_date=tip,
        ))
        outcome_id = legs[condition + "_yes"]
        await db.execute(update(FuturesOutcome).where(FuturesOutcome.id == outcome_id).values(
            current_probability=chance, price_changed_at=tip - timedelta(minutes=2),
            last_updated=tip - timedelta(minutes=2),
        ))
        return market_id, outcome_id

    henderson_name = "Scoot Henderson: Points O/U 19.5"
    clingan_name = "Donovan Clingan: Rebounds O/U 15.5"
    henderson, henderson_leg = await seed("0x101", henderson_name, 0.09)
    clingan, clingan_leg = await seed("0x102", clingan_name, 0.11)
    await db.execute(update(FuturesOutcome).where(FuturesOutcome.id == clingan_leg).values(rank=1))
    clingan_sibling = FuturesOutcome(
        market_id=clingan, external_id="0x105_yes", name="Alternate line",
        current_probability=0.09, rank=2,
    )
    db.add(clingan_sibling)
    unknown, unknown_leg = await seed("0x103", "Ace Bailey: Assists O/U 3.5", 0.27)
    await seed("0x104", "Jazz vs. Trail Blazers: Total Points O/U 217.5", 0.52)
    await db.commit()

    sql = text(v.polymarket_population_sql(open_arm=False))
    units = v.build_units("polymarket", (await db.execute(sql, v.population_binds([]))).all())
    assert len(units) == 1
    assert units[0].kickoff_player_props == set(units[0].legs) == {henderson, clingan, unknown}

    class Gamma:
        async def get_events_by_ids(self, event_ids):
            assert event_ids == ["7001"]
            return [PolymarketEvent(id="7001", title="Jazz vs. Trail Blazers", markets=[
                PolymarketMarket(condition_id="0x101", question=henderson_name,
                                 outcome_prices=[0.995, 0.005], best_bid=0.99, best_ask=1, volume=1400),
                PolymarketMarket(condition_id="0x102", question=clingan_name,
                                 best_bid=0, best_ask=1, volume=0),
                PolymarketMarket(condition_id="0x103", question="Ace Bailey: Assists O/U 3.5",
                                 best_bid=0, best_ask=1, volume=None),
            ])]

        @staticmethod
        def _parse_event(event):
            return event

    stats = {"errors": [], "unknown_outcomes": 0}
    fetched_at = await v.db_clock(db)
    found = await v._fetch_group("polymarket", Gamma(), [["7001"]], stats, timeout=3)
    await v._write_group(db, "polymarket", units, found, fetched_at, stats)
    probability, points = await _vp_row(db, henderson_leg)
    assert float(probability) == pytest.approx(0.995) and points == 1
    assert await _vp_row(db, clingan_leg) == (None, 0)
    ranks = await db.execute(
        select(FuturesOutcome.id, FuturesOutcome.rank)
        .where(FuturesOutcome.market_id == clingan)
        .order_by(FuturesOutcome.rank)
    )
    assert ranks.all() == [(clingan_sibling.id, 1), (clingan_leg, 2)]
    assert float((await _vp_row(db, unknown_leg))[0]) == pytest.approx(0.27)
    assert stats["pregame_prop_quotes_withdrawn"] == 1 and stats["errors"] == []

    await db.execute(update(Event).where(Event.id == event_id).values(status="completed"))
    assert await _vp_population(db, "polymarket", open_arm=False) == set()


async def test_the_props_arm_statements_run_on_postgres_and_agree(poll_db, monkeypatch):
    """#10090: the open arm's slate seed (switch on) and the hot-props filter
    are the same window and refusal, compiled by a real engine."""
    from app.tasks import pm_hot_props
    from app.tasks.polymarket_open_contracts import open_contract_scope_markets_stmt

    db = poll_db
    live = await _vp_event(db, status="live", starts_in=timedelta(hours=-1))
    label = {"content_understanding_v1": {"v": 1, "semantic_type": "total",
                                          "venue_type": "total"}}
    win = {"content_understanding_v1": {"v": 1, "semantic_type": "moneyline",
                                        "venue_type": "moneyline"}}
    prop, _ = await _vp_market(db, source="polymarket", ext="0xq01", event_id=live,
                               legs=[("0xq01", False, None)], metadata=label)
    ml, _ = await _vp_market(db, source="polymarket", ext="0xq02", event_id=live,
                             legs=[("0xq02", False, None)], metadata=win)
    await db.commit()

    monkeypatch.setenv("PM_WS_PROPS_TO_POLL", "1")
    seeds = {r[0] for r in (await db.execute(open_contract_scope_markets_stmt())).all()}
    owned = {r[0] for r in (await db.execute(pm_hot_props.props_arm_stmt([prop, ml]))).all()}
    assert prop not in seeds and ml in seeds
    assert owned == {prop}


async def _quiet_governor_field_12633(db, *, series=False):
    """The saved 24-leg field with old quote clocks and real keepalive points."""
    import json
    from pathlib import Path

    from app.models.models import FuturesMarket, FuturesOutcome
    from app.utils.stream_history_points import keepalive_insert_statement

    frozen = json.loads(
        (Path(__file__).parents[1] / "fixtures/governor_quote_12633.json").read_text()
    )
    now = datetime.now(timezone.utc)
    market = FuturesMarket(
        source="kalshi",
        external_id="KXMLB-26" if series else frozen["event"]["event_ticker"],
        name="Closest Governor race in 2026?",
        category="politics",
        market_type="field",
        market_tier=1,
        mutually_exclusive=True,
        volume=20_000,
        status="open",
        resolution_date=now + timedelta(days=2),
    )
    db.add(market)
    await db.flush()
    ids = []
    for saved in frozen["stored"]:
        values = {key: value for key, value in saved.items()
                  if key not in {"id", "last_updated", "price_changed_at"}}
        leg = FuturesOutcome(
            **values, market_id=market.id,
            last_updated=now - timedelta(hours=8),
            price_changed_at=now - timedelta(days=2),
        )
        db.add(leg)
        await db.flush()
        ids.append(leg.id)
    await db.commit()
    points = (await db.execute(
        keepalive_insert_statement("kalshi"), {"keepalive_outcome_ids": ids},
    )).all()
    assert len(points) == 24
    await db.commit()
    return market.id, frozen


@pytest.mark.parametrize("arm", ["class", "registered", "served", "category", "in_play", "series"])
@pytest.mark.parametrize("observation", ["old", "fresh"])
async def test_keepalive_cannot_suppress_price_refresh_12633(poll_db, arm, observation):
    from sqlalchemy import text

    from app.tasks import futures_price_refresh as fpr

    mid, _ = await _quiet_governor_field_12633(poll_db, series=arm == "series")
    if observation == "fresh":
        await poll_db.execute(text(
            "UPDATE futures_outcomes SET last_updated = :observed WHERE market_id = :mid"
        ), {"mid": mid, "observed": datetime.now(timezone.utc)})
        await poll_db.commit()
    if arm == "class":
        selected = await fpr._scan_candidates(
            poll_db, volume_floor=fpr.HIGH_VALUE_VOLUME_FLOOR, stale_hours=6,
        )
    elif arm == "in_play":
        selected = await fpr._scan_in_play_candidates(poll_db, stale_minutes=45)
    elif arm == "series":
        selected = await fpr._scan_series_card_candidates(poll_db, stale_minutes=45)
    else:
        scan = {"registered": fpr._scan_registered_candidates,
                "served": fpr._scan_served_candidates,
                "category": fpr._scan_category_page_candidates}[arm]
        selected = await scan(poll_db, market_ids=[mid], stale_minutes=45)
    assert (mid in {row["id"] for row in selected}) == (observation != "fresh")


@pytest.mark.parametrize("arm", ["class", "registered"])
@pytest.mark.parametrize("observation", ["old", "fresh"])
async def test_freshness_guard_sees_keepalive_without_price_read_12633(
    poll_db, arm, observation,
):
    from sqlalchemy import text

    from app.routes import admin_source_health as health
    from app.tasks import futures_price_refresh as fpr

    mid, _ = await _quiet_governor_field_12633(poll_db)
    if observation == "fresh":
        await poll_db.execute(text(
            "UPDATE futures_outcomes SET last_updated = :observed WHERE market_id = :mid"
        ), {"mid": mid, "observed": datetime.now(timezone.utc)})
        await poll_db.commit()
    sql = health._PRICE_DARK_SQL if arm == "class" else health._REGISTERED_SQL
    result = (await poll_db.execute(text(sql), {
        **fpr.pool_bind_params(),
        "max_age_hours": 6,
        "market_ids": [mid],
    })).mappings().all()
    assert len(result) == 1
    assert result[0]["is_dark"] == (observation != "fresh")


@pytest.mark.parametrize("changed", [False, True])
async def test_real_governor_read_dates_the_quote_without_inventing_movement_12633(
    poll_db, changed,
):
    from copy import deepcopy
    from sqlalchemy import text

    from app.services.kalshi_api import KalshiAPIService
    from app.tasks import futures_price_refresh as fpr

    db = poll_db
    mid, frozen = await _quiet_governor_field_12633(db)
    raw = deepcopy(frozen["event"])
    if changed:
        kansas = next(row for row in raw["markets"] if row["ticker"].endswith("-KS"))
        kansas["yes_bid_dollars"], kansas["yes_ask_dollars"] = "0.9000", "0.9400"

    class Venue(KalshiAPIService):
        def __init__(self):
            pass  # parser only; never creates an HTTP client

        async def get_event(self, ticker, *, with_nested_markets):
            assert ticker == raw["event_ticker"] and with_nested_markets
            return raw

    async def rows():
        stored_quotes = await db.execute(text(
            "SELECT external_id, current_probability, last_updated, price_changed_at, "
            "is_winner, resolution_source FROM futures_outcomes WHERE market_id = :mid"
        ), {"mid": mid})
        return {r[0]: tuple(r[1:]) for r in stored_quotes.all()}

    before = await rows()
    quotes = await fpr._fetch_kalshi_prices(Venue(), raw["event_ticker"])
    assert len(quotes) == 24
    assert await fpr._write_prices(db, mid, "kalshi", quotes, _stats()) == 24
    await db.commit()
    after = await rows()
    for key, previous in before.items():
        current = after[key]
        assert current[1] > previous[1]  # a real read advances observation
        assert current[3:] == previous[3:]  # no grade rewrite
        if changed and key.endswith("-KS"):
            assert float(current[0]) == pytest.approx(0.92)
            assert current[2] > previous[2]
        else:
            assert current[0] == previous[0]
            assert current[2] == previous[2]
    # The unchanged field is genuinely fresh now; the next pass stays bounded.
    selected = await fpr._scan_registered_candidates(db, market_ids=[mid], stale_minutes=45)
    assert selected == []


@pytest.mark.parametrize("source", ["polymarket", "kalshi"])
async def test_12658_hourly_quote_writer_clears_only_unsupported_polymarket_moves(db, source):
    from decimal import Decimal
    from sqlalchemy import select
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.tasks import futures_price_refresh as fpr

    market = FuturesMarket(source=source, external_id="12658-hourly",
                           name="Colts wins", category="futures", status="open")
    db.add(market)
    await db.flush()
    market_id = market.id
    cases = [
        ("tight old trade", "0.71", "0.13", "0.17", None),
        ("wide old trade", "0.71", "0.10", "0.78", None),
        ("supported quote", "0.15", "0.13", "0.17", Decimal("0.01")),
        ("unchanged quote", "0.16", "0.15", "0.17", Decimal("0")),
    ]
    for name, price, bid, ask, _ in cases:
        db.add(FuturesOutcome(market_id=market.id, external_id=name, name=name,
                              current_probability=Decimal(price),
                              current_yes_bid=Decimal(bid), current_yes_ask=Decimal(ask),
                              probability_change_24h=Decimal("0.10"), is_winner=False))
    await db.commit()
    quotes = [{"external_id": name, "probability": 0.16,
               "yes_bid": 0.14, "yes_ask": 0.18, "last_price": 0.71}
              for name, *_ in cases]
    assert await fpr._write_prices(db, market_id, source, quotes, _stats()) == 4
    await db.commit()
    db.expire_all()
    stored = (await db.execute(select(FuturesOutcome).where(
        FuturesOutcome.market_id == market_id))).scalars().all()
    assert {row.current_probability for row in stored} == {Decimal("0.16")}
    assert {row.name: row.probability_change_24h for row in stored} == {
        name: expected if source == "polymarket" else Decimal("0.10")
        for name, _, _, _, expected in cases
    }


async def test_12658_sql_move_does_not_compare_an_old_trade_with_a_quote(db):
    from decimal import Decimal
    from sqlalchemy import select, update
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.utils.polymarket_quote import quoted_price_change

    market = FuturesMarket(source="polymarket", external_id="12658-moves",
                           name="Quote movements", category="futures", status="open")
    db.add(market)
    await db.flush()
    cases = [
        ("tight old trade", "0.71", "0.13", "0.17", None),
        ("wide old trade", "0.71", "0.10", "0.78", None),
        ("supported quote", "0.15", "0.13", "0.17", Decimal("0.01")),
        ("unchanged quote", "0.16", "0.15", "0.17", Decimal("0")),
        ("empty bid quote", "0.0005", None, "0.001", Decimal("0.1595")),
        ("empty ask quote", "0.999", "0.998", None, Decimal("-0.839")),
        ("old trade at empty bid", "0.71", None, "0.001", None),
        ("empty book", "0.71", None, None, None),
    ]
    for name, probability, bid, ask, _ in cases:
        db.add(FuturesOutcome(market_id=market.id, external_id=name, name=name,
                              current_probability=Decimal(probability),
                              current_yes_bid=None if bid is None else Decimal(bid),
                              current_yes_ask=None if ask is None else Decimal(ask), is_winner=False))
    await db.commit()
    await db.execute(update(FuturesOutcome).where(FuturesOutcome.market_id == market.id).values(
        current_probability=Decimal("0.16"), current_yes_bid=Decimal("0.14"),
        current_yes_ask=Decimal("0.18"), probability_change_24h=quoted_price_change(Decimal("0.16")),
    ).execution_options(synchronize_session=False))
    await db.commit()
    db.expire_all()
    result = (await db.execute(select(FuturesOutcome))).scalars().all()
    changes = {row.name: row.probability_change_24h for row in result}
    assert changes == {name: expected for name, _, _, _, expected in cases}


async def _mixed_age_governor_field_12633(db, *, series=False, old_leg="quoted"):
    """Fresh siblings beside Kansas's older real price, as on build 5708."""
    from sqlalchemy import text

    mid, _ = await _quiet_governor_field_12633(db, series=series)
    now = datetime.now(timezone.utc)
    await db.execute(text(
        "UPDATE futures_outcomes SET last_updated = :observed WHERE market_id = :mid"
    ), {"mid": mid, "observed": now})
    values = {"last_updated": now - timedelta(hours=8)}
    if old_leg == "graded_loss":
        values.update(is_winner=False, resolution_source="api_settlement")
    elif old_leg == "graded_winner":
        values["is_winner"] = True
    elif old_leg == "retracted_grade":
        values["resolution_source"] = "ungradeable_result"
    elif old_leg in {"absent_price", "zero_price", "one_price"}:
        values["current_probability"] = {
            "absent_price": None, "zero_price": 0, "one_price": 1,
        }[old_leg]
    elif old_leg == "all_fresh":
        values["last_updated"] = now
    elif old_leg == "no_capture":
        values["last_updated"] = now
        await db.execute(text(
            "DELETE FROM futures_odds_snapshots WHERE outcome_id IN "
            "(SELECT id FROM futures_outcomes WHERE market_id = :mid)"
        ), {"mid": mid})
    # Only fixture-owned column names are composed; every value remains bound.
    await db.execute(text(
        "UPDATE futures_outcomes SET "
        + ", ".join(f"{column} = :{column}" for column in values)
        + " WHERE market_id = :mid AND name = 'Kansas'"
    ), {**values, "mid": mid})
    await db.commit()
    return mid


@pytest.mark.parametrize("arm", ["class", "registered", "served", "category", "in_play", "series"])
async def test_fresh_siblings_do_not_hide_an_old_quote_12633(poll_db, arm):
    from app.tasks import futures_price_refresh as fpr

    mid = await _mixed_age_governor_field_12633(poll_db, series=arm == "series")
    if arm == "class":
        selected = await fpr._scan_candidates(
            poll_db, volume_floor=fpr.HIGH_VALUE_VOLUME_FLOOR, stale_hours=6,
        )
    elif arm == "in_play":
        selected = await fpr._scan_in_play_candidates(poll_db, stale_minutes=45)
    elif arm == "series":
        selected = await fpr._scan_series_card_candidates(poll_db, stale_minutes=45)
    else:
        scan = {"registered": fpr._scan_registered_candidates,
                "served": fpr._scan_served_candidates,
                "category": fpr._scan_category_page_candidates}[arm]
        selected = await scan(poll_db, market_ids=[mid], stale_minutes=45)
    assert mid in {row["id"] for row in selected}


@pytest.mark.parametrize("arm", ["class", "registered"])
async def test_freshness_guard_reports_an_old_quote_beside_fresh_siblings_12633(
    poll_db, arm,
):
    from sqlalchemy import text

    from app.routes import admin_source_health as health
    from app.tasks import futures_price_refresh as fpr

    mid = await _mixed_age_governor_field_12633(poll_db)
    sql = health._PRICE_DARK_SQL if arm == "class" else health._REGISTERED_SQL
    result = (await poll_db.execute(text(sql), {
        **fpr.pool_bind_params(), "max_age_hours": 6, "market_ids": [mid],
    })).mappings().all()
    assert len(result) == 1
    assert result[0]["is_dark"] is True


@pytest.mark.parametrize("old_leg, due", [
    ("retracted_grade", True), ("no_capture", True),
    ("graded_loss", False), ("graded_winner", False),
    ("absent_price", False), ("zero_price", False), ("one_price", False),
    ("all_fresh", False),
])
async def test_mixed_field_keeps_settlement_and_capture_boundaries_12633(
    poll_db, old_leg, due,
):
    from app.tasks import futures_price_refresh as fpr

    mid = await _mixed_age_governor_field_12633(poll_db, old_leg=old_leg)
    selected = await fpr._scan_registered_candidates(
        poll_db, market_ids=[mid], stale_minutes=45,
    )
    assert (mid in {row["id"] for row in selected}) is due


# --- Call 393 (#15843): game markets 6h arm on real Postgres -------------------


@pytest.fixture
async def game_markets_pg_db(monkeypatch):
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.services.database import Base

    wanted = {
        "sports",
        "events",
        "futures_markets",
        "futures_outcomes",
        "futures_odds_snapshots",
        "guess_daily_editions",
        "guess_rodeo_cards",
    }
    tables, frontier = set(), set(wanted)
    while frontier:
        name = frontier.pop()
        tables.add(name)
        for fk in Base.metadata.tables[name].foreign_keys:
            if fk.column.table.name not in tables:
                frontier.add(fk.column.table.name)
    subset = [t for t in Base.metadata.sorted_tables if t.name in tables]

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=subset))
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def task_session(**_kw):
        async with maker() as extra:
            yield extra

    from app.tasks import base as tasks_base

    monkeypatch.setattr(tasks_base, "get_task_session", task_session)
    try:
        async with maker() as session:
            yield session
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.drop_all(c, tables=subset))
        await engine.dispose()


async def _seed_tierless_market_pg(
    session,
    *,
    external_id: str,
    outcome_ext_id: str,
    age_hours: float,
    source: str = "kalshi",
) -> tuple[int, int]:
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

    now = datetime.now(timezone.utc)
    stale_ts = now - timedelta(hours=age_hours)
    market = FuturesMarket(
        source=source,
        external_id=external_id,
        name=f"Call 393 {external_id}",
        category="championship",
        status="open",
        market_tier=None,
        volume=None,
        liquidity=None,
        resolution_date=now + timedelta(days=30),
    )
    session.add(market)
    await session.flush()

    outcome = FuturesOutcome(
        market_id=market.id,
        name="Yes",
        external_id=outcome_ext_id,
        current_probability=0.45,
        last_updated=stale_ts,
        is_winner=False,
    )
    session.add(outcome)
    await session.flush()

    session.add(
        FuturesOddsSnapshot(
            outcome_id=outcome.id,
            bookmaker=source,
            probability=0.45,
            captured_at=stale_ts,
        )
    )
    await session.commit()
    return market.id, outcome.id


async def test_call393_tomorrow_tierless_market_refreshed_and_non_game_left_alone_pg(
    game_markets_pg_db, monkeypatch
):
    from sqlalchemy import select
    from app.models.models import FuturesOddsSnapshot, GuessDailyEdition
    from app.tasks import futures_price_refresh as fpr
    from app.utils import guess_daily
    from app.utils.feed_served_markets import ServedSignal

    now = datetime.now(timezone.utc)
    today_pt = now.astimezone(fpr._PT_TZ).date()
    tomorrow_pt = today_pt + timedelta(days=1)

    game_mid, game_oid = await _seed_tierless_market_pg(
        game_markets_pg_db,
        external_id="KXGMTOM-1",
        outcome_ext_id="KXGMTOM-1-YES",
        age_hours=13.0,
    )
    non_game_mid, non_game_oid = await _seed_tierless_market_pg(
        game_markets_pg_db,
        external_id="KXNOGM-2",
        outcome_ext_id="KXNOGM-2-YES",
        age_hours=13.0,
    )

    game_markets_pg_db.add(
        GuessDailyEdition(
            day_pt=tomorrow_pt,
            edition_code="393TMP",
            frozen_at=now,
            pack_json={
                "status": "draft",
                "day_pt": tomorrow_pt.isoformat(),
                "draft_day_entry": {
                    "step_cards": {"easy": [{"id": "e1", "source": {"market_id": game_mid}}]},
                    "spares": {},
                },
            },
            source_snapshot=[],
        )
    )
    await game_markets_pg_db.commit()

    monkeypatch.setattr(guess_daily, "load_daily_schedule", lambda path=None: {"days": {}})
    monkeypatch.setattr("app.utils.tournament_register.registered_market_ids", lambda: set())
    monkeypatch.setattr(
        "app.utils.feed_served_markets.served_signal",
        lambda: ServedSignal(state="empty", ids=[]),
    )
    monkeypatch.setattr(fpr, "_load_attempt_skips", lambda ids: set())
    monkeypatch.setattr(fpr, "_mark_attempted", lambda ids, ttl_seconds: None)
    monkeypatch.setenv("KALSHI_API_KEY", "test-key")
    import app.services.kalshi_api as kapi

    monkeypatch.setattr(kapi, "KalshiAPIService", lambda: object())

    async def _fake_kalshi(service, external_id, *, windows=None, labels=None):
        if external_id == "KXGMTOM-1":
            return [
                {
                    "external_id": "KXGMTOM-1-YES",
                    "probability": 0.52,
                    "yes_bid": 0.51,
                    "yes_ask": 0.53,
                    "last_price": 0.52,
                    "volume": 25.0,
                }
            ]
        raise AssertionError(f"non-game market unexpectedly fetched: {external_id}")

    monkeypatch.setattr(fpr, "_fetch_kalshi_prices", _fake_kalshi)
    async def _no_frozen(*_a, **_kw):
        return {}
    monkeypatch.setattr(fpr, "_scan_kalshi_frozen_certain", _no_frozen)

    stats = await fpr._refresh_stale_futures_prices(
        kalshi_budget=0,
        polymarket_budget=0,
        threshold_label_per_run=0,
    )
    assert stats["game_market_known"] == 1
    assert stats["game_market_candidates"] == 1
    assert stats["game_market_priced"] == 1
    assert stats["game_market_stale_over_12h"] == 0
    assert stats["terminal"] == "complete"

    game_snaps = (
        await game_markets_pg_db.scalars(
            select(FuturesOddsSnapshot).where(FuturesOddsSnapshot.outcome_id == game_oid)
        )
    ).all()
    non_game_snaps = (
        await game_markets_pg_db.scalars(
            select(FuturesOddsSnapshot).where(FuturesOddsSnapshot.outcome_id == non_game_oid)
        )
    ).all()
    assert len(game_snaps) == 2
    assert len(non_game_snaps) == 1


async def test_call393_rodeo_stalest_first_bound_and_error_isolation_pg(
    game_markets_pg_db, monkeypatch
):
    from app.models.models import GuessRodeoCard
    from app.tasks import futures_price_refresh as fpr
    from app.utils import guess_daily
    from app.utils.feed_served_markets import ServedSignal

    ages = [("KXRD-20", 20.0), ("KXRD-15", 15.0), ("KXRD-08", 8.0), ("KXRD-01", 1.0)]
    mids: dict[str, int] = {}
    for ext, age in ages:
        mid, oid = await _seed_tierless_market_pg(
            game_markets_pg_db,
            external_id=ext,
            outcome_ext_id=f"{ext}-YES",
            age_hours=age,
        )
        mids[ext] = mid
        game_markets_pg_db.add(
            GuessRodeoCard(
                market_id=mid,
                outcome_id=oid,
                card_kind="single_outcome",
                formula={},
                prompt=f"Will {ext} happen?",
                topic="Sports",
                tags={},
                active=True,
            )
        )
    await game_markets_pg_db.commit()

    monkeypatch.setattr(guess_daily, "load_daily_schedule", lambda path=None: {"days": {}})
    monkeypatch.setattr("app.utils.tournament_register.registered_market_ids", lambda: set())
    monkeypatch.setattr(
        "app.utils.feed_served_markets.served_signal",
        lambda: ServedSignal(state="empty", ids=[]),
    )
    monkeypatch.setattr(fpr, "_load_attempt_skips", lambda ids: set())
    monkeypatch.setattr(fpr, "_mark_attempted", lambda ids, ttl_seconds: None)
    monkeypatch.setenv("KALSHI_API_KEY", "test-key")
    import app.services.kalshi_api as kapi

    monkeypatch.setattr(kapi, "KalshiAPIService", lambda: object())

    fetched: list[str] = []

    async def _fake_kalshi(service, external_id, *, windows=None, labels=None):
        fetched.append(external_id)
        if external_id == "KXRD-20":
            raise RuntimeError("transient venue error")
        return [
            {
                "external_id": f"{external_id}-YES",
                "probability": 0.41,
                "yes_bid": 0.40,
                "yes_ask": 0.42,
                "last_price": 0.41,
                "volume": 10.0,
            }
        ]

    monkeypatch.setattr(fpr, "_fetch_kalshi_prices", _fake_kalshi)
    async def _no_frozen(*_a, **_kw):
        return {}
    monkeypatch.setattr(fpr, "_scan_kalshi_frozen_certain", _no_frozen)

    stats = await fpr._refresh_stale_futures_prices(
        kalshi_budget=0,
        polymarket_budget=0,
        threshold_label_per_run=0,
        game_market_limit=2,
    )
    # Only the 2 stalest (20h, 15h) were selected; 1h was fresh and 8h was deferred.
    assert fetched == ["KXRD-20", "KXRD-15"]
    assert stats["game_market_pool"] == 3
    assert stats["game_market_pool_capped"] is True
    assert stats["game_market_overflow"] == 1
    assert stats["game_market_errors"] == 1
    assert stats["game_market_priced"] == 1  # KXRD-15 succeeded even though KXRD-20 raised
    assert stats["game_market_stale_over_12h"] == 1  # only raising KXRD-20 remains >12h
    assert stats["terminal"] == "partial"


async def test_call393_census_and_pool_exclude_snapshotless_fresh_winner_only_and_other_sources_pg(
    game_markets_pg_db,
):
    from app.models.models import FuturesMarket, FuturesOutcome, GuessRodeoCard
    from app.tasks import futures_price_refresh as fpr

    now = datetime.now(timezone.utc)

    async def _seed_no_snapshot(
        *,
        source: str,
        external_id: str,
        outcomes: list[tuple[str, float, timedelta, bool]],
    ) -> int:
        market = FuturesMarket(
            source=source,
            external_id=external_id,
            name=f"Call 393 {external_id}",
            category="championship",
            status="open",
            market_tier=None,
            volume=None,
            liquidity=None,
            resolution_date=now + timedelta(days=30),
        )
        game_markets_pg_db.add(market)
        await game_markets_pg_db.flush()
        first_oid = None
        for idx, (label, prob, age, is_winner) in enumerate(outcomes):
            row = FuturesOutcome(
                market_id=market.id,
                name=label,
                external_id=f"{external_id}-{idx}",
                current_probability=prob,
                last_updated=now - age,
                is_winner=is_winner,
            )
            game_markets_pg_db.add(row)
            await game_markets_pg_db.flush()
            if first_oid is None:
                first_oid = row.id
        game_markets_pg_db.add(
            GuessRodeoCard(
                market_id=market.id,
                outcome_id=first_oid,
                card_kind="single_outcome",
                formula={},
                prompt=f"Will {external_id} happen?",
                topic="Sports",
                tags={},
                active=True,
            )
        )
        return market.id

    # (a) Fresh non-winner outcome (30m ago) with NO snapshot rows -> NOT stale > 12h.
    fresh_no_snap_mid = await _seed_no_snapshot(
        source="kalshi",
        external_id="KXFRESHNOSNAP-1",
        outcomes=[("Yes", 0.55, timedelta(minutes=30), False)],
    )
    # (b) Winner-only outcomes on an open parent -> NOT in pool and NOT stale > 12h.
    winner_only_mid = await _seed_no_snapshot(
        source="kalshi",
        external_id="KXWINNERONLY-2",
        outcomes=[("Winner", 0.99, timedelta(hours=20), True)],
    )
    # (c) Unsupported source ('odds_api') -> NOT in pool and NOT stale > 12h.
    odds_api_mid = await _seed_no_snapshot(
        source="odds_api",
        external_id="ODDSAPI-3",
        outcomes=[("Yes", 0.50, timedelta(hours=20), False)],
    )
    # (d) Mixed: winner 10m ago + non-winner priced leg 13h ago -> counts as stale > 12h.
    stale_non_winner_mid = await _seed_no_snapshot(
        source="kalshi",
        external_id="KXMIZEDSTALE-4",
        outcomes=[
            ("Settled Winner", 0.99, timedelta(minutes=10), True),
            ("Live Contender", 0.45, timedelta(hours=13), False),
        ],
    )
    # (e) Polymarket mixed ages: newest non-winner price 30m ago -> NOT stale > 12h.
    poly_newest_fresh_mid = await _seed_no_snapshot(
        source="polymarket",
        external_id="0xpolyfresh",
        outcomes=[
            ("Old Leg", 0.25, timedelta(hours=15), False),
            ("Fresh Leg", 0.65, timedelta(minutes=30), False),
        ],
    )
    await game_markets_pg_db.commit()

    all_ids = [
        fresh_no_snap_mid,
        winner_only_mid,
        odds_api_mid,
        stale_non_winner_mid,
        poly_newest_fresh_mid,
    ]
    pool_rows = await fpr._scan_game_market_candidates(
        game_markets_pg_db,
        market_ids=all_ids,
        stale_minutes=fpr.GAME_MARKET_REFRESH_MINUTES,
    )
    pool_ids = {r["id"] for r in pool_rows}
    assert winner_only_mid not in pool_ids
    assert odds_api_mid not in pool_ids
    assert stale_non_winner_mid in pool_ids

    stale_over_12h = await fpr._count_game_markets_stale_over(
        game_markets_pg_db, market_ids=all_ids, stale_hours=12
    )
    assert stale_over_12h == 1
