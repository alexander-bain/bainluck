"""#12512: a market Kalshi closed months ago stops being served as open.

A "most viewed series this week?" market closed in spring and read as open eight
months later: past the retention floor no pass selected it. The nightly
sweep now asks the venue about those rows, and withdraws the ones it has no
market for. A withdrawal names no winner.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, text

from app.services.kalshi_api import KalshiAPIService
from app.tasks import kalshi_resolution_sweep as sweep

NOW = datetime(2020, 12, 20, 4, 0, tzinfo=timezone.utc)
CLOSED_LONG_AGO = NOW - timedelta(days=200)
UNSEEN = NOW - timedelta(days=150)

CONTROL = "KXCONTROL-21"


class _Session:
    """Runs every statement on SQLite, dates as ISO text."""

    def __init__(self, engine):
        self._engine = engine

    async def __aenter__(self):
        self._conn = self._engine.connect()
        return self

    async def __aexit__(self, *_exc):
        self._conn.commit()
        self._conn.close()

    async def execute(self, statement, params=None):
        bound = {
            k: v.isoformat() if isinstance(v, datetime) else v
            for k, v in (params or {}).items()
        }
        result = self._conn.execute(statement, bound)
        if not str(statement).lstrip().startswith("SELECT id,"):
            return result
        rows = [
            (r[0], r[1], *(d and datetime.fromisoformat(d) for d in r[2:4]), *r[4:])
            for r in result
        ]
        return SimpleNamespace(all=lambda: rows)

    async def commit(self):
        self._conn.commit()


def _table(**rows):
    """ticker -> column overrides, each a copy of the April specimen."""
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE futures_markets (
                    id INTEGER PRIMARY KEY, external_id TEXT, source TEXT,
                    status TEXT, market_tier INTEGER, event_id INTEGER,
                    commence_time TEXT, resolution_date TEXT, expiration_time TEXT,
                    settled_at TEXT, updated_at TEXT, volume_updated_at TEXT)"""))
        conn.execute(text("""CREATE TABLE futures_outcomes (
                    id INTEGER PRIMARY KEY, market_id INTEGER, is_winner BOOLEAN,
                    resolution_source TEXT)"""))
        rows = {
            CONTROL: {
                "commence_time": NOW + timedelta(days=30),
                "resolution_date": NOW + timedelta(days=30),
                "updated_at": NOW,
                "volume_updated_at": NOW,
            },
            **rows,
        }
        for market_id, (ticker, overrides) in enumerate(rows.items(), start=1):
            row = {
                "source": "kalshi",
                "status": "open",
                "event_id": None,
                "commence_time": CLOSED_LONG_AGO,
                "resolution_date": NOW + timedelta(days=125),
                "updated_at": UNSEEN,
                "volume_updated_at": UNSEEN,
                "is_winner": False,
                **overrides,
            }
            row = {
                k: v.isoformat() if isinstance(v, datetime) else v
                for k, v in row.items()
            }
            conn.execute(
                text("""INSERT INTO futures_markets (id, external_id, source, status,
                        market_tier, event_id, commence_time, resolution_date,
                        updated_at, volume_updated_at)
                    VALUES (:id, :ticker, :source, :status, 3, :event_id,
                        :commence_time, :resolution_date, :updated_at,
                        :volume_updated_at)"""),
                {"id": market_id, "ticker": ticker.replace("_", "-"), **row},
            )
            conn.execute(
                text(
                    "INSERT INTO futures_outcomes "
                    "(market_id, is_winner, resolution_source) "
                    "VALUES (:id, :won, :source)"
                ),
                {
                    "id": market_id,
                    "won": row["is_winner"],
                    "source": row.get("resolution_source"),
                },
            )
    return engine


def _statuses(engine):
    with engine.connect() as conn:
        return dict(
            conn.execute(text("SELECT external_id, status FROM futures_markets")).all()
        )


def _leg(ticker, status):
    return {
        "ticker": f"{ticker}-A",
        "event_ticker": ticker,
        "status": status,
        "result": "yes" if status == "finalized" else "",
        "close_time": (NOW + timedelta(days=9)).isoformat(),
        "expiration_time": (NOW + timedelta(days=9)).isoformat(),
    }


class _Venue:
    """GetEvent: an event with the legs named here, no legs for the rest."""

    def __init__(self, legs=None, answers=None):
        self.legs = {CONTROL: "active", **(legs or {})}
        self.answers = answers or {}
        self.read = []

    def _handle(self, request):
        ticker = request.url.path.rsplit("/", 1)[-1]
        self.read.append(ticker)
        if ticker in self.answers:
            return self.answers[ticker]
        status = self.legs.get(ticker)
        markets = [_leg(ticker, status)] if status else []
        return httpx.Response(
            200, json={"event": {"event_ticker": ticker, "markets": markets}}
        )

    def client(self):
        service = KalshiAPIService(api_key="")
        service.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))
        return service


async def _run(engine, venue):
    return await sweep.run_forgotten_rows(
        session_maker=lambda: _Session(engine), client_factory=venue.client, now=NOW
    )


@pytest.mark.asyncio
class TestTheForgottenMarketIsWithdrawn:
    async def test_a_market_closed_long_ago_that_the_venue_has_no_market_for(self):
        engine = _table(KXTOPSHOW_20JUN02={})
        report = await _run(engine, _Venue())
        assert _statuses(engine)["KXTOPSHOW-20JUN02"] == "withdrawn"
        assert report["withdrawn"] == ["KXTOPSHOW-20JUN02"]
        with engine.connect() as conn:
            settled = conn.execute(text("SELECT settled_at FROM futures_markets"))
            assert {r[0] for r in settled} == {None}, "nobody proved a settlement"

    async def test_an_event_the_venue_does_not_know_at_all(self):
        engine = _table(KXTOPSHOW_20JUN02={})
        venue = _Venue(answers={"KXTOPSHOW-20JUN02": httpx.Response(404)})
        await _run(engine, venue)
        assert _statuses(engine)["KXTOPSHOW-20JUN02"] == "withdrawn"

    async def test_a_row_the_venue_still_answers_for_takes_the_venues_word(self):
        engine = _table(KXSTILLON_20={}, KXDECIDED_20={})
        venue = _Venue(legs={"KXSTILLON-20": "active", "KXDECIDED-20": "finalized"})
        report = await _run(engine, venue)
        assert _statuses(engine)["KXSTILLON-20"] == "open"
        assert _statuses(engine)["KXDECIDED-20"] == "resolved"
        with engine.connect() as conn:
            stamp = dict(
                conn.execute(text("SELECT external_id, updated_at FROM futures_markets"))
                .tuples()
                .all()
            )
        assert stamp["KXSTILLON-20"] == UNSEEN.isoformat(), "nobody looked at its price"
        assert report["withdrawn"] == []

    async def test_a_read_that_failed_changes_nothing(self):
        engine = _table(KXTOPSHOW_20JUN02={})
        venue = _Venue(answers={"KXTOPSHOW-20JUN02": httpx.Response(400)})
        report = await _run(engine, venue)
        assert _statuses(engine)["KXTOPSHOW-20JUN02"] == "open"
        assert report["errors"] == 1

    async def test_a_result_that_lands_during_the_read_is_kept(self):
        """A lost Yes is a result: "no longer offered" would take it away."""
        engine = _table(KXTOPSHOW_20JUN02={})

        class _GradesMeanwhile(_Venue):
            def _handle(self, request):
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "UPDATE futures_outcomes SET resolution_source = "
                            "'api_settlement'"
                        )
                    )
                return super()._handle(request)

        report = await _run(engine, _GradesMeanwhile())
        assert _statuses(engine)["KXTOPSHOW-20JUN02"] == "open"
        assert (report["candidates"], report["withdrawn"]) == (1, [])


@pytest.mark.asyncio
class TestWhatIsNeverAsked:
    @pytest.mark.parametrize(
        "difference",
        [
            {"commence_time": NOW - timedelta(days=80)},
            {"commence_time": None},
            {"updated_at": NOW - timedelta(days=29)},
            {"event_id": 7},
            {"is_winner": True},
            {"resolution_source": "api_settlement"},
            {"source": "polymarket"},
            {"status": "resolved"},
        ],
        ids=lambda d: next(iter(d)),
    )
    async def test_one_difference_keeps_the_row_out(self, difference):
        engine = _table(KXTOPSHOW_20JUN02=difference)
        before = _statuses(engine)
        venue = _Venue()
        report = await _run(engine, venue)
        assert _statuses(engine) == before
        assert report["candidates"] == 0 and venue.read == []


@pytest.mark.asyncio
class TestABlockedVenueWithdrawsNothing:
    """It answers 200 with no markets for everything, offered markets included."""

    async def test_blocked_from_the_start(self):
        engine = _table(KXTOPSHOW_20JUN02={})
        venue = _Venue(legs={CONTROL: None})
        report = await _run(engine, venue)
        assert _statuses(engine)["KXTOPSHOW-20JUN02"] == "open"
        assert report["terminal"] == "partial"
        assert venue.read == [CONTROL], "no point asking about the batch"

    async def test_blocked_part_way_through(self):
        engine = _table(KXTOPSHOW_20JUN02={})
        venue = _Venue()
        answer = venue._handle

        def _then_blocked(request):
            if len(venue.read) == 1:
                venue.legs[CONTROL] = None
            return answer(request)

        venue._handle = _then_blocked
        report = await _run(engine, venue)
        assert venue.read == [CONTROL, "KXTOPSHOW-20JUN02", CONTROL]
        assert _statuses(engine)["KXTOPSHOW-20JUN02"] == "open"
        assert report["terminal"] == "partial"


def test_the_nightly_task_asks_for_it():
    import app.tasks as tasks

    source = inspect.getsource(tasks.sweep_kalshi_resolution_window)
    assert "withdraw_forgotten=True" in source
