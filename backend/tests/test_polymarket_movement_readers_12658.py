"""A book/trade rule switch is not a mover, an email item or a push alert."""
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY, reader_change_24h


_UNPRICED_FINALISTS = [
    (225945104, "Jared Verse", 0.605),
    (225945105, "Jalen Carter", 0.60),
    (225945106, "Pat Surtain II", 0.595),
]


def _metadata(basis, *, oid=7, hours=18):
    if basis is None:
        return {}
    stamp = datetime.now(timezone.utc) - timedelta(hours=hours)
    return {DATED_BASIS_METADATA_KEY: {str(oid): [basis, stamp.isoformat()]}}


def _outcome(basis=None, *, source="polymarket", stored=-0.56, hours=18, market_id=59567948):
    market = SimpleNamespace(source=source, name="Colts Win Total",
                             market_metadata=_metadata(basis, hours=hours))
    return SimpleNamespace(id=7, name="6.5+ Wins", market_id=market_id, market=market,
                           current_probability=0.15, probability_change_24h=stored,
                           current_american_odds=567, rank=1, rank_change_24h=0)


@pytest.mark.parametrize("basis,hours,expected", [
    (None, 18, None), (0.15, 18, 0), (0.12, 18, 0.03),
    (0.12, 25, None), (0.12, 11, None),
])
def test_raw_minus_56_points_needs_a_dated_quote_basis(basis, hours, expected):
    row = _outcome(basis, hours=hours)
    value = reader_change_24h(row.market, row.id, row.current_probability,
                             row.probability_change_24h)
    assert value == (None if expected is None else pytest.approx(expected))


def test_public_movers_omit_unknown_and_flat_moves_but_keep_dated_moves():
    from app.routes.futures import _movers_payload

    rows = [
        _outcome(),
        _outcome(0.15),
        _outcome(0.12),
        _outcome(source="kalshi", market_id=59567949),
        _outcome(0.10, source="kalshi", market_id=59567950),
    ]
    payload = _movers_payload(rows, 24)
    assert payload["timeframe_hours"] == 24
    # #14183 Call 77: ordered by descending magnitude of the printed dated delta (+0.05 before +0.03).
    assert [r["probability_change_24h"] for r in payload["movers"]] == pytest.approx([0.05, 0.03])


@pytest.mark.parametrize("source", ["kalshi", "polymarket", "odds_api"])
def test_a_withdrawn_current_price_cannot_keep_advertising_its_old_move(source):
    from app.routes.futures import _movers_payload

    # Public /movers on Nov 17 returned these three Kalshi nominees with null
    # current probabilities, while their own detail withheld the moves too.
    rows = []
    for oid, name, change in _UNPRICED_FINALISTS:
        row = _outcome(0.10, source=source, stored=change)
        row.id, row.name, row.market_id = oid, name, 59164990
        row.current_probability = None
        rows.append(row)
    assert _movers_payload(rows, 24) == {"movers": [], "timeframe_hours": 24}


def test_a_real_zero_and_an_adjacent_priced_mover_are_not_withdrawals():
    from app.routes.futures import _movers_payload

    zero = _outcome(0.60, source="kalshi", stored=-0.60, market_id=59567949)
    zero.current_probability = 0.0
    healthy = _outcome(0.12)
    missing = _outcome(0.60, source="kalshi", market_id=59567950)
    missing.current_probability = None
    payload = _movers_payload([zero, missing, healthy], 24)
    assert [row["current_probability"] for row in payload["movers"]] == [0.0, 0.15]
    assert [row["probability_change_24h"] for row in payload["movers"]] == pytest.approx([-0.60, 0.03])


@pytest.mark.parametrize("pooled", [False, True])
def test_unpriced_outcomes_cannot_use_a_ranked_mover_slot(pooled):
    from app.routes.futures import _build_movers_query

    query = str(_build_movers_query(20, pooled=pooled))
    assert "futures_outcomes.current_probability IS NOT NULL" in query


async def test_the_movers_route_filters_an_older_warmed_payload(monkeypatch):
    from app.routes.futures import get_futures_movers, movers_cache_key
    from app.tasks import redis_state

    missing_prices = [
        {
            "outcome_id": oid,
            "name": name,
            "market_id": 59164990,
            "current_probability": None,
            "probability_change_24h": delta,
        }
        for oid, name, delta in _UNPRICED_FINALISTS
    ]
    zero = {
        "outcome_id": 42, "current_probability": 0.0, "probability_change_24h": -0.25,
    }
    priced = {
        "outcome_id": 43, "current_probability": 0.45, "probability_change_24h": 0.18,
    }
    cached = {"movers": [*missing_prices, zero, priced], "timeframe_hours": 24}

    def read(key):
        assert key == movers_cache_key(24, 20)
        return json.dumps(cached)

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: SimpleNamespace(get=read))
    assert await get_futures_movers(hours=24, limit=20, db=None) == {
        "movers": [zero, priced],
        "timeframe_hours": 24,
    }


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _DB:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []

    async def execute(self, statement):
        self.calls.append(statement)
        return _Result(next(self.replies))


async def test_daily_email_uses_dated_moves_without_sending_an_email():
    from app.tasks.daily_digest import build_digest_content

    rows = [_outcome(), _outcome(0.15), _outcome(0.12), _outcome(source="kalshi")]
    digest_rows = [SimpleNamespace(
        name=row.name, current_probability=row.current_probability,
        probability_change_24h=row.probability_change_24h, market_name=row.market.name,
        source=row.market.source, outcome_id=row.id, market_metadata=row.market.market_metadata,
    ) for row in rows]
    db = _DB([digest_rows, []])
    content = await build_digest_content(db)
    assert [r["change"] for r in content["movers"]] == pytest.approx([0.03, -0.56])
    assert len(db.calls) == 2


@pytest.mark.parametrize("basis,source,probability,expected", [
    (None, "polymarket", 0.15, 0), (0.15, "polymarket", 0.15, 0),
    (0.12, "polymarket", 0.15, 0), (0.40, "polymarket", 0.15, 1),
    (None, "kalshi", 0.15, 1),
    (None, "kalshi", None, 0), (0.40, "polymarket", None, 0),
    (None, "odds_api", None, 0), (None, "kalshi", 0.0, 1),
])
async def test_big_move_alert_requires_the_dated_move_to_clear_its_threshold(
    monkeypatch, basis, source, probability, expected,
):
    from app.tasks.push_notifications import _send_big_move_alerts

    row = _outcome(basis, source=source)
    row.current_probability = probability
    nominee = (row.market_id, row.market.name, row.name, row.probability_change_24h,
               row.current_probability, row.id, source, row.market.market_metadata)
    # No pinned user: a valid nominee reaches the pin lookup, without any send.
    db = _DB([[], [nominee], []])

    @asynccontextmanager
    async def fake_session():
        yield db

    monkeypatch.setattr("app.tasks.base.get_task_session", fake_session)
    result = await _send_big_move_alerts()
    assert result["markets_checked"] == expected
    assert result["sent"] == 0
    assert len(db.calls) == 2 + expected
