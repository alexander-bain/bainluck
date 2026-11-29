"""#13426 — Finished golf tournament winner & next-week contamination recovery.

Verifies the read-side reconciliation policy (`app.utils.golf_finished_winner`)
and route integration (`GET /api/golf/tournaments/{slug}` / `GET /api/golf`):

* Post-end overwritten winner market (The Masters `9230484` shape: Rory
  McIlroy `1.0` on April 14 inside the tournament's end window, overwritten by
  Matt Fitzpatrick `1.0` from RBC Heritage on April 19 + RBC-only entrants)
  recovers Rory McIlroy as champion without modifying stored DB rows.
* A cross-season ``pga_schedule`` entry (e.g. 2027 Masters) cannot widen a
  2026 market's window to hide 2026 post-end contamination.
* Legitimate Monday weather finishes (Travelers Championship `41922720` shape:
  `0.5` tie +28h42m, `1.0` settlement +37h22m) are preserved untouched.
* Contaminated markets without an in-window `>= 0.95` winner (Valero /
  Valspar / Danish Golf Championship `TBD` with a pre-start `1.0`) clear the
  false winner instead of crowning the wrong player.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


from app.models.models import (  # noqa: E402
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    Sport,
    Team,
    Venue,
)
from app.routes import golf as golf_route  # noqa: E402
from app.utils.golf_finished_winner import (  # noqa: E402
    build_detached_market_from_readings,
    resolve_finished_winner_window,
    stored_winner_is_post_end_contaminated,
)


class _AsyncShim:
    """Thin async wrapper over a sync SQLAlchemy Session (no aiosqlite in sandbox)."""

    def __init__(self, session: Session):
        self._s = session

    def get_bind(self):
        return self._s.get_bind()

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)


def _sqlite_session() -> Session:
    engine = create_engine("sqlite://")
    tables = [
        Sport.__table__,
        Venue.__table__,
        Event.__table__,
        Team.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        FuturesOddsSnapshot.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    return Session(engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Pure policy unit tests
# ---------------------------------------------------------------------------


def test_resolve_window_bounds_date_only_and_timestamp_and_cross_season_schedule():
    market = SimpleNamespace(
        commence_time=datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc),
    )
    start_floor, end_window = resolve_finished_winner_window(market)
    assert start_floor == datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc)
    # 2026-04-12 00:00Z + 77h = 2026-04-15 05:00Z
    assert end_window == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)

    # Next year's schedule entry must NOT widen the 2026 market's window.
    s_next, e_next = resolve_finished_winner_window(
        market, start_date="2027-04-08", end_date="2027-04-11"
    )
    assert s_next == start_floor
    assert e_next == end_window

    # Timestamp end uses 53h grace.
    ts_market = SimpleNamespace(
        commence_time=datetime(2026, 4, 9, 12, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 4, 12, 23, 0, tzinfo=timezone.utc),
    )
    _, ts_end = resolve_finished_winner_window(ts_market)
    assert ts_end == datetime(2026, 4, 15, 4, 0, tzinfo=timezone.utc)

    # Same-edition schedule end tightens a padded Kalshi resolution_date (+14d).
    kalshi_padded = SimpleNamespace(
        commence_time=datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 4, 26, 0, 0, tzinfo=timezone.utc),
    )
    _, tightened = resolve_finished_winner_window(
        kalshi_padded, start_date="2026-04-09", end_date="2026-04-12"
    )
    assert tightened == datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)


def test_stored_winner_is_post_end_contaminated_cases():
    start_floor = datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc)
    end_window = datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)

    # Clean tournament (winner 1.0 on Sunday, nothing after end_window)
    assert not stored_winner_is_post_end_contaminated(
        {
            1: (
                datetime(2026, 4, 13, 0, 0, tzinfo=timezone.utc),
                1.0,
                datetime(2026, 4, 13, 0, 0, tzinfo=timezone.utc),
                1.0,
            )
        },
        start_floor=start_floor,
        end_window=end_window,
    )

    # Legitimate Monday weather finish (+37h22m after Sunday 00:00Z)
    travelers_end = datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc)
    assert not stored_winner_is_post_end_contaminated(
        {
            2: (
                datetime(2026, 6, 29, 13, 22, tzinfo=timezone.utc),
                1.0,
                datetime(2026, 6, 29, 13, 22, tzinfo=timezone.utc),
                1.0,
            )
        },
        start_floor=datetime(2026, 6, 25, 0, 0, tzinfo=timezone.utc),
        end_window=travelers_end,
    )

    # Masters 9230484 shape: Fitzpatrick 0.0 inside window, 1.0 on April 19
    assert stored_winner_is_post_end_contaminated(
        {
            3: (
                datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc),
                0.0,
                datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
                1.0,
            )
        },
        start_floor=start_floor,
        end_window=end_window,
    )

    # Pre-start false 1.0 + post-end leaderboard overwrite (Danish TBD)
    danish_start = datetime(2026, 4, 23, 0, 0, tzinfo=timezone.utc)
    danish_end = datetime(2026, 4, 29, 5, 0, tzinfo=timezone.utc)
    assert stored_winner_is_post_end_contaminated(
        {
            4: (
                datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc),
                1.0,
                datetime(2026, 7, 14, 19, 47, tzinfo=timezone.utc),
                0.0016,
            )
        },
        start_floor=danish_start,
        end_window=danish_end,
        lb_updated_at=datetime(2026, 7, 14, 19, 44, tzinfo=timezone.utc),
    )


def test_build_detached_market_preserves_input_and_handles_all_subcases():
    start_floor = datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc)
    end_window = datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    rory = SimpleNamespace(
        id=101,
        market_id=9230484,
        external_id="dg_28237",
        name="Rory McIlroy",
        current_probability=0.0,
        opening_probability=0.08,
        calibration_probability=0.0,
        current_american_odds=None,
        is_winner=False,
        resolution_source="leaderboard",
        last_updated=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
        price_changed_at=None,
    )
    fitz = SimpleNamespace(
        id=102,
        market_id=9230484,
        external_id="dg_17646",
        name="Matt Fitzpatrick",
        current_probability=1.0,
        opening_probability=0.03,
        calibration_probability=1.0,
        current_american_odds=None,
        is_winner=True,
        resolution_source="leaderboard",
        last_updated=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
        price_changed_at=None,
    )
    rbc_only = SimpleNamespace(
        id=103,
        market_id=9230484,
        external_id="dg_99999",
        name="Si Woo Kim",
        current_probability=0.0,
        opening_probability=None,
        calibration_probability=0.0,
        current_american_odds=None,
        is_winner=False,
        resolution_source="leaderboard",
        last_updated=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
        price_changed_at=None,
    )
    market = SimpleNamespace(
        id=9230484,
        name="The Masters - Winner",
        source="datagolf",
        external_id="datagolf:pga:14:win",
        status="resolved",
        mutually_exclusive=True,
        market_type=None,
        commence_time=start_floor,
        resolution_date=datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc),
        settled_at=datetime(2026, 4, 20, 0, 0, tzinfo=timezone.utc),
        market_metadata={
            "leaderboard": [{"name": "Matt Fitzpatrick"}],
            "leaderboard_updated_at": "2026-04-19T22:22:00+00:00",
            "datagolf_event_id": "14",
        },
        outcomes=[rory, fitz, rbc_only],
    )

    # Subcase A: unique >=0.95 winner inside [start_floor, end_window]
    pre_readings = {
        101: (datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc), 1.0),
        102: (datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc), 0.0),
    }
    detached = build_detached_market_from_readings(
        market, pre_readings, start_floor=start_floor, end_window=end_window
    )
    assert [o.name for o in detached.outcomes] == ["Rory McIlroy", "Matt Fitzpatrick"]
    assert detached.outcomes[0].is_winner is True
    assert detached.outcomes[0].current_probability == 1.0
    assert detached.outcomes[1].is_winner is False
    assert detached.outcomes[1].current_probability == 0.0
    assert "leaderboard" not in detached.market_metadata
    assert detached.market_metadata["datagolf_event_id"] == "14"
    # Input objects remain completely unmutated.
    assert fitz.is_winner is True
    assert rory.is_winner is False

    # Subcase B: pre-end readings exist without a >=0.95 winner
    detached_b = build_detached_market_from_readings(
        market,
        {
            101: (datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc), 0.06),
            102: (datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc), 0.03),
        },
        start_floor=start_floor,
        end_window=end_window,
    )
    assert all(o.is_winner is None and o.resolution_source is None for o in detached_b.outcomes)
    assert [o.current_probability for o in detached_b.outcomes] == [0.06, 0.03]

    # Subcase C: zero in-window readings -> strip contaminated values completely
    detached_c = build_detached_market_from_readings(
        market, {}, start_floor=start_floor, end_window=end_window
    )
    assert len(detached_c.outcomes) == 3
    assert all(
        o.current_probability is None and o.is_winner is None and o.resolution_source is None
        for o in detached_c.outcomes
    )


# ---------------------------------------------------------------------------
# End-to-end DB route tests
# ---------------------------------------------------------------------------


def _seed_masters_contaminated(session: Session) -> tuple[FuturesMarket, list[FuturesOutcome]]:
    market = FuturesMarket(
        id=9230484,
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        category="golf",
        llm_sport_category="golf",
        status="resolved",
        mutually_exclusive=True,
        commence_time=datetime(2026, 4, 9, 0, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 4, 12, 0, 0, tzinfo=timezone.utc),
        settled_at=datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc),
        market_metadata={
            "tour": "pga",
            "datagolf_event_id": "14",
            "leaderboard_updated_at": "2026-04-19T22:22:00+00:00",
        },
    )
    session.add(market)
    session.flush()

    outcomes: list[FuturesOutcome] = []
    # 22 actual Masters entrants (>=20 to exercise DataGolf field check) + RBC-only entrant
    names = ["Matt Fitzpatrick", "Rory McIlroy", "Scottie Scheffler", "Jon Rahm"] + [
        f"Masters Golfer {i:02d}" for i in range(1, 19)
    ]
    for idx, name in enumerate(names):
        is_fitz = name == "Matt Fitzpatrick"
        o = FuturesOutcome(
            id=2000 + idx,
            market_id=market.id,
            external_id=f"dg_{1000 + idx}",
            name=name,
            current_probability=1.0 if is_fitz else 0.0,
            opening_probability=0.08 if name == "Rory McIlroy" else 0.03,
            calibration_probability=1.0 if is_fitz else 0.0,
            is_winner=True if is_fitz else False,
            resolution_source="leaderboard",
            last_updated=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
        )
        session.add(o)
        outcomes.append(o)

    rbc_only = FuturesOutcome(
        id=2999,
        market_id=market.id,
        external_id="dg_9999",
        name="Si Woo Kim RBC Only",
        current_probability=0.0,
        opening_probability=None,
        calibration_probability=0.0,
        is_winner=False,
        resolution_source="leaderboard",
        last_updated=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
    )
    session.add(rbc_only)
    outcomes.append(rbc_only)
    session.flush()

    for idx, o in enumerate(outcomes):
        if o.id == 2999:
            # Post-end-only entrant from RBC Heritage next week
            session.add(
                FuturesOddsSnapshot(
                    outcome_id=o.id,
                    bookmaker="datagolf_model",
                    probability=0.0,
                    captured_at=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
                )
            )
            continue

        # Pre-tournament + in-play readings inside Masters window
        session.add(
            FuturesOddsSnapshot(
                outcome_id=o.id,
                bookmaker="datagolf_model",
                probability=0.0603 if o.name == "Rory McIlroy" else 0.03,
                captured_at=datetime(2026, 4, 12, 2, 50, tzinfo=timezone.utc),
            )
        )
        # Tuesday April 14 17:26Z DataGolf settlement reading inside +77h window
        session.add(
            FuturesOddsSnapshot(
                outcome_id=o.id,
                bookmaker="datagolf_model",
                probability=1.0 if o.name == "Rory McIlroy" else 0.0,
                captured_at=datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc),
            )
        )
        # Next week's RBC Heritage overwrite on April 19 22:22Z
        session.add(
            FuturesOddsSnapshot(
                outcome_id=o.id,
                bookmaker="datagolf_model",
                probability=1.0 if o.name == "Matt Fitzpatrick" else 0.0,
                captured_at=datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc),
            )
        )

    session.commit()
    return market, outcomes


@pytest.mark.asyncio
async def test_masters_page_recovers_rory_mcilroy_without_mutating_stored_rows():
    session = _sqlite_session()
    market, _outcomes = _seed_masters_contaminated(session)
    shim = _AsyncShim(session)

    golf_data = {
        "tournaments": [],
        "biggest_movers": [],
        "pga_schedule": [
            {
                "key": "masters_tournament",
                "name": "Masters Tournament",
                "tour": "pga",
                "status": "completed",
                "start_date": "2026-04-09",
                "end_date": "2026-04-12",
                "venue": "Augusta National Golf Club",
            }
        ],
    }

    payload = await golf_route.get_golf_tournament(
        slug="the-masters", db=shim, golf_data=golf_data
    )

    assert payload["tournament"]["schedule_status"] == "completed"
    assert payload["tournament"]["champion"] == "Rory McIlroy"
    assert payload["evolution_market_id"] == market.id

    golfers_by_name = {g["name"]: g for g in payload["golfers"]}
    assert payload["golfers"][0]["name"] == "Rory McIlroy"
    assert golfers_by_name["Rory McIlroy"]["probability"] == 1.0
    assert golfers_by_name["Rory McIlroy"]["is_winner"] is True
    assert golfers_by_name["Rory McIlroy"]["source_mark"]["state"] == "settled"
    assert golfers_by_name["Rory McIlroy"]["source_mark"]["settled"]["result"] == "Won"

    assert golfers_by_name["Matt Fitzpatrick"]["probability"] == 0.0
    assert golfers_by_name["Matt Fitzpatrick"]["is_winner"] is False
    assert "Si Woo Kim RBC Only" not in golfers_by_name

    # Zero stored DB mutations: DB rows remain untouched.
    session.expire_all()
    stored_outcomes = session.execute(
        select(FuturesOutcome).where(FuturesOutcome.market_id == market.id)
    ).scalars().all()
    by_name = {o.name: o for o in stored_outcomes}
    assert by_name["Matt Fitzpatrick"].is_winner is True
    assert float(by_name["Matt Fitzpatrick"].current_probability) == 1.0
    assert by_name["Rory McIlroy"].is_winner is False
    assert float(by_name["Rory McIlroy"].current_probability) == 0.0
    assert "Si Woo Kim RBC Only" in by_name


@pytest.mark.asyncio
async def test_masters_recovery_is_unaffected_by_next_season_schedule_entry():
    session = _sqlite_session()
    _seed_masters_contaminated(session)
    shim = _AsyncShim(session)

    # Simulate next year's schedule replacing 2026 Masters dates.
    golf_data = {
        "tournaments": [],
        "biggest_movers": [],
        "pga_schedule": [
            {
                "key": "masters_tournament",
                "name": "Masters Tournament",
                "tour": "pga",
                "status": "upcoming",
                "start_date": "2027-04-08",
                "end_date": "2027-04-11",
                "venue": "Augusta National Golf Club",
            }
        ],
    }

    payload = await golf_route.get_golf_tournament(
        slug="the-masters", db=shim, golf_data=golf_data
    )
    assert payload["tournament"]["champion"] == "Rory McIlroy"
    assert payload["golfers"][0]["name"] == "Rory McIlroy"


@pytest.mark.asyncio
async def test_legitimate_monday_weather_finish_is_preserved():
    session = _sqlite_session()
    market = FuturesMarket(
        id=41922720,
        source="datagolf",
        external_id="datagolf:pga:34:win",
        name="Travelers Championship - Winner",
        category="golf",
        llm_sport_category="golf",
        status="resolved",
        mutually_exclusive=True,
        commence_time=datetime(2026, 6, 25, 0, 0, tzinfo=timezone.utc),
        resolution_date=datetime(2026, 6, 28, 0, 0, tzinfo=timezone.utc),
        settled_at=datetime(2026, 6, 29, 14, 0, tzinfo=timezone.utc),
        market_metadata={"tour": "pga", "datagolf_event_id": "34"},
    )
    session.add(market)
    session.flush()

    hovland = FuturesOutcome(
        id=3001,
        market_id=market.id,
        external_id="dg_18417",
        name="Viktor Hovland",
        current_probability=1.0,
        opening_probability=0.05,
        is_winner=True,
        resolution_source="leaderboard",
    )
    scheffler = FuturesOutcome(
        id=3002,
        market_id=market.id,
        external_id="dg_18418",
        name="Scottie Scheffler",
        current_probability=0.0,
        opening_probability=0.22,
        is_winner=False,
        resolution_source="leaderboard",
    )
    session.add_all([hovland, scheffler])
    session.flush()

    # Monday playoff tie (+28h42m) then Monday victory (+37h22m), inside +77h grace
    session.add_all(
        [
            FuturesOddsSnapshot(
                outcome_id=hovland.id,
                bookmaker="datagolf_model",
                probability=0.5,
                captured_at=datetime(2026, 6, 29, 4, 42, tzinfo=timezone.utc),
            ),
            FuturesOddsSnapshot(
                outcome_id=scheffler.id,
                bookmaker="datagolf_model",
                probability=0.5,
                captured_at=datetime(2026, 6, 29, 4, 42, tzinfo=timezone.utc),
            ),
            FuturesOddsSnapshot(
                outcome_id=hovland.id,
                bookmaker="datagolf_model",
                probability=1.0,
                captured_at=datetime(2026, 6, 29, 13, 22, tzinfo=timezone.utc),
            ),
            FuturesOddsSnapshot(
                outcome_id=scheffler.id,
                bookmaker="datagolf_model",
                probability=0.0,
                captured_at=datetime(2026, 6, 29, 13, 22, tzinfo=timezone.utc),
            ),
        ]
    )
    session.commit()

    payload = await golf_route.get_golf_tournament(
        slug="travelers-championship",
        db=_AsyncShim(session),
        golf_data={
            "tournaments": [],
            "biggest_movers": [],
            "pga_schedule": [
                {
                    "key": "travelers_championship",
                    "name": "Travelers Championship",
                    "tour": "pga",
                    "status": "completed",
                    "start_date": "2026-06-25",
                    "end_date": "2026-06-28",
                }
            ],
        },
    )
    assert payload["tournament"]["champion"] == "Viktor Hovland"
    assert payload["golfers"][0]["name"] == "Viktor Hovland"
    assert payload["golfers"][0]["is_winner"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    ["valero_pre_end_no_winner", "valspar_zero_pre_snaps", "danish_pre_start_100"],
)
async def test_contaminated_markets_without_in_window_winner_suppress_wrong_champion(
    case: str,
):
    session = _sqlite_session()
    if case == "valero_pre_end_no_winner":
        slug = "valero-texas-open"
        mname = "Valero Texas Open - Winner"
        ext = "datagolf:pga:41:win"
        start_dt = datetime(2026, 4, 2, 0, 0, tzinfo=timezone.utc)
        end_dt = datetime(2026, 4, 5, 0, 0, tzinfo=timezone.utc)
        snaps_by_name = {
            "Min Woo Lee": [
                (datetime(2026, 4, 4, 18, 0, tzinfo=timezone.utc), 0.0601),
            ],
            "Matt Fitzpatrick": [
                (datetime(2026, 4, 4, 18, 0, tzinfo=timezone.utc), 0.02),
                (datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc), 1.0),
            ],
        }
        false_winner = "Matt Fitzpatrick"
    elif case == "valspar_zero_pre_snaps":
        slug = "valspar-championship"
        mname = "Valspar Championship - Winner"
        ext = "datagolf:pga:475:win"
        start_dt = datetime(2026, 3, 19, 0, 0, tzinfo=timezone.utc)
        end_dt = datetime(2026, 3, 22, 0, 0, tzinfo=timezone.utc)
        snaps_by_name = {
            "Matt Fitzpatrick": [
                (datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc), 1.0),
            ],
            "Jordan Spieth": [
                (datetime(2026, 4, 19, 22, 22, tzinfo=timezone.utc), 0.0),
            ],
        }
        false_winner = "Matt Fitzpatrick"
    else:
        slug = "danish-golf-championship"
        mname = "Danish Golf Championship - Winner"
        ext = "datagolf:euro:TBD:win"
        start_dt = datetime(2026, 4, 23, 0, 0, tzinfo=timezone.utc)
        end_dt = datetime(2026, 4, 26, 0, 0, tzinfo=timezone.utc)
        snaps_by_name = {
            # Alex Fitzpatrick 1.0 happened 9 days BEFORE Danish Golf Championship started!
            "Alex Fitzpatrick": [
                (datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc), 1.0),
            ],
            "Michael Hollick": [
                (datetime(2026, 7, 14, 19, 47, tzinfo=timezone.utc), 0.0016),
            ],
        }
        false_winner = "Michael Hollick"

    market = FuturesMarket(
        id=8001,
        source="datagolf",
        external_id=ext,
        name=mname,
        category="golf",
        llm_sport_category="golf",
        status="resolved",
        mutually_exclusive=True,
        commence_time=start_dt,
        resolution_date=end_dt,
        settled_at=datetime(2026, 4, 20, 0, 0, tzinfo=timezone.utc),
        market_metadata={"leaderboard_updated_at": "2026-07-14T19:44:00+00:00"},
    )
    session.add(market)
    session.flush()

    for idx, (pname, snaps) in enumerate(snaps_by_name.items()):
        o = FuturesOutcome(
            id=8100 + idx,
            market_id=market.id,
            external_id=f"dg_{8100 + idx}",
            name=pname,
            current_probability=1.0 if pname == false_winner else 0.0,
            is_winner=(pname == false_winner),
            resolution_source="leaderboard",
        )
        session.add(o)
        session.flush()
        for ts, prob in snaps:
            session.add(
                FuturesOddsSnapshot(
                    outcome_id=o.id,
                    bookmaker="datagolf_model",
                    probability=prob,
                    captured_at=ts,
                )
            )
    session.commit()

    payload = await golf_route.get_golf_tournament(
        slug=slug,
        db=_AsyncShim(session),
        golf_data={
            "tournaments": [],
            "biggest_movers": [],
            "pga_schedule": [],
        },
    )
    assert payload["tournament"].get("champion") is None
    assert not any(g.get("is_winner") is True for g in payload["golfers"])
    if case == "valero_pre_end_no_winner":
        probs = {g["name"]: g["probability"] for g in payload["golfers"]}
        assert probs["Min Woo Lee"] == pytest.approx(0.0601)
        assert probs["Matt Fitzpatrick"] == pytest.approx(0.02)
    else:
        assert all(g["probability"] is None for g in payload["golfers"])


@pytest.mark.asyncio
async def test_recent_get_golf_listing_also_reconciles_contaminated_winner(monkeypatch):
    session = _sqlite_session()
    now = datetime.now(timezone.utc)
    end_d = (now - timedelta(days=1)).date()
    start_d = end_d - timedelta(days=3)

    market = FuturesMarket(
        id=9901,
        source="datagolf",
        external_id="datagolf:pga:999:win",
        name="Baycurrent Classic - Winner",
        category="golf",
        llm_sport_category="golf",
        status="resolved",
        mutually_exclusive=True,
        commence_time=datetime(start_d.year, start_d.month, start_d.day, tzinfo=timezone.utc),
        resolution_date=datetime(end_d.year, end_d.month, end_d.day, tzinfo=timezone.utc),
        settled_at=now - timedelta(hours=1),
        market_metadata={"tour": "pga", "datagolf_event_id": "999"},
    )
    session.add(market)
    session.flush()

    real_champ = FuturesOutcome(
        id=9911,
        market_id=market.id,
        external_id="dg_11",
        name="True Winner",
        current_probability=0.0,
        is_winner=False,
        resolution_source="leaderboard",
    )
    wrong_champ = FuturesOutcome(
        id=9912,
        market_id=market.id,
        external_id="dg_12",
        name="Next Week Winner",
        current_probability=1.0,
        is_winner=True,
        resolution_source="leaderboard",
    )
    session.add_all([real_champ, wrong_champ])
    session.flush()

    in_window_ts = datetime(end_d.year, end_d.month, end_d.day, 22, 0, tzinfo=timezone.utc)
    post_end_ts = datetime(end_d.year, end_d.month, end_d.day, tzinfo=timezone.utc) + timedelta(
        hours=96
    )
    session.add_all(
        [
            FuturesOddsSnapshot(
                outcome_id=real_champ.id,
                bookmaker="datagolf_model",
                probability=1.0,
                captured_at=in_window_ts,
            ),
            FuturesOddsSnapshot(
                outcome_id=wrong_champ.id,
                bookmaker="datagolf_model",
                probability=0.0,
                captured_at=in_window_ts,
            ),
            FuturesOddsSnapshot(
                outcome_id=real_champ.id,
                bookmaker="datagolf_model",
                probability=0.0,
                captured_at=post_end_ts,
            ),
            FuturesOddsSnapshot(
                outcome_id=wrong_champ.id,
                bookmaker="datagolf_model",
                probability=1.0,
                captured_at=post_end_ts,
            ),
        ]
    )
    session.commit()

    schedule = [
        {
            "key": "baycurrent_classic",
            "name": "Baycurrent Classic",
            "tour": "pga",
            "status": "completed",
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
        }
    ]
    monkeypatch.setattr(golf_route, "_get_golf_schedule", AsyncMock(return_value=schedule))
    monkeypatch.setattr(golf_route, "_fetch_24h_snapshots", AsyncMock(return_value={}))

    result = await golf_route.get_golf(db=_AsyncShim(session))
    tourn = next(t for t in result["tournaments"] if t["key"] == "baycurrent_classic")
    assert tourn["champion"] == "True Winner"
