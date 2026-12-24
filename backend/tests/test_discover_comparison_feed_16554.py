"""Offline route and venue-identity checks. Every contract is invented."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.routes import discover_comparisons as feed
from app.routes import market_stream

NOW = datetime(2030, 1, 1, tzinfo=UTC)


def quotes(mid, name, *, field=False, source="kalshi"):
    labels = (
        ("Pine", "Fir", "Oak", "Ash")
        if field
        else (
            ("Above $1B", "Above $2B", "Above $3B")
            if "revenue" in name
            else ("Above 45", "Above 70", "Above 90")
        )
    )
    prices = (25, 25, 25, 25) if field else (85, 50, 10)
    return [
        {
            "id": mid,
            "name": name,
            "market_type": "field" if field else "quantity",
            "source": source,
            "category": "test",
            "status": "open",
            "mutually_exclusive": field,
            "resolution_date": NOW + timedelta(days=10),
            "expiration_time": NOW + timedelta(days=2),
            "outcome_id": mid * 10 + i,
            "outcome_name": label,
            "current_probability": Decimal(price) / 100,
            "current_yes_bid": None,
            "current_yes_ask": None,
            "last_updated": NOW,
            "is_winner": False,
            "resolution_source": None,
        }
        for i, (label, price) in enumerate(zip(labels, prices, strict=True))
    ]


def podium():
    return [
        q
        for i, prefix in enumerate(("", "Second-", "Third-"), 1)
        for q in quotes(i, f"{prefix}Best AI Company end of January?", field=True)
    ]


def ladders(metric, n=3):
    return [q for i in range(1, n + 1) for q in quotes(i, f"Example{i} {metric}")]


def test_off_is_free_and_enabled_read_mounts_at_market_prefix(monkeypatch):
    monkeypatch.delenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", raising=False)
    owner = AsyncMock(return_value=False)
    monkeypatch.setattr("app.routes.admin_utils._check_admin_auth", owner)
    app = FastAPI()
    app.include_router(market_stream.router, prefix="/api/markets")
    result = Mock()
    clock = Mock(spec=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr(feed, "datetime", clock)
    rows = podium()
    close = NOW + timedelta(seconds=40)
    for row in rows:
        if row["id"] == 2:
            row["expiration_time"] = close
    result.mappings.return_value.all.return_value = rows
    db = Mock(execute=AsyncMock(return_value=result))
    app.dependency_overrides[feed.get_db] = lambda: db
    with TestClient(app) as client:
        path = "/api/markets/comparisons"
        for suffix in ("", "?kit=0"):
            assert client.get(path + suffix).json() == {"cards": []}
        owner.assert_not_awaited()
        assert client.get(path + "?kit=1").status_code == 403
        db.execute.assert_not_awaited()
        owner.return_value = True
        response = client.get(path + "?kit=1")
        db.execute.assert_awaited_once()
        assert response.json()["cards"][0]["market_ids"] == ["1", "2", "3"]
        assert response.headers["Cache-Control"] == "private, no-store"
        monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
        owner.reset_mock()
        public = client.get(path + "?kit=1")
        assert public.json() == response.json()
        owner.assert_not_awaited()
        assert public.headers["Cache-Control"] == "public, max-age=0, s-maxage=40"

        # A stale database read must not keep the podium alive at #2's close.
        clock.now.return_value = close
        assert client.get(path + "?kit=1").json() == {"cards": []}


def test_sql_preserves_sibling_contracts_and_filters_closed_markets():
    # Use the actual query against a narrow in-memory schema with colliding
    # story and canonical keys, like sibling placements on the same chart.
    with create_engine("sqlite://").connect() as db:
        db.exec_driver_sql("""CREATE TABLE futures_markets (
            id, name, market_type, source, category, status, mutually_exclusive,
            resolution_date, expiration_time, market_metadata, settled_at, event_id,
            group_id, canonical_market_key)""")
        db.exec_driver_sql("""CREATE TABLE futures_outcomes (
            market_id, id, name, current_probability, current_yes_bid, current_yes_ask,
            last_updated, is_winner, resolution_source)""")
        for q in podium():
            if q["outcome_name"] == "Pine":
                db.exec_driver_sql(
                    """INSERT INTO futures_markets VALUES
                    (?, ?, 'field','kalshi','test','open',1,'2030-01-11T00:00:00Z',
                     NULL,NULL,NULL,NULL,7,'shared')""",
                    (q["id"], q["name"]),
                )
            db.exec_driver_sql(
                """INSERT INTO futures_outcomes VALUES
                (?, ?, ?, 0.25,NULL,NULL,NULL,0,NULL)""",
                (q["id"], q["outcome_id"], q["outcome_name"]),
            )

        def read():
            return feed._cards(db.execute(feed._quotes(NOW)).mappings().all(), NOW)

        assert read()[0]["market_ids"] == ["1", "2", "3"]
        for col, value in (
            ("status", "settled"),
            ("settled_at", "2029-12-30"),
            ("event_id", 42),
            ("expiration_time", "2029-12-31"),
            ("market_metadata", '{"price_refresh_venue_settled_since":"2029-12-31"}'),
            ("market_metadata", '{"price_refresh_book_refused_since":"2029-12-31"}'),
        ):
            savepoint = db.begin_nested()
            db.exec_driver_sql(
                f"UPDATE futures_markets SET {col}=? WHERE id=2", (value,)
            )
            assert read() == []
            savepoint.rollback()


def test_partitioned_quarter_and_second_venue_stay_distinct():
    rows = ladders("revenue in Q4 2029", 7)
    # A second venue must get a separate comparison even with identical titles.
    rows.extend(
        dict(q, source="polymarket", id=q["id"] + 10, outcome_id=q["outcome_id"] + 100)
        for q in rows[:9]
    )
    cards = feed._cards(rows, NOW)
    assert cards == feed._cards(rows[::-1], NOW)
    assert [c["source"] for c in cards] == ["kalshi", "kalshi", "polymarket"]
    assert sorted(int(row["market_id"]) for c in cards for row in c["rows"]) == [
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        11,
        12,
        13,
    ]
    assert all(
        c["period"] == "q4 2029" and c["rows"][0]["median"] == 2000 for c in cards
    )
    assert feed._cards(ladders("revenue in 2029"), NOW) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"current_probability": Decimal("0.99")},
        {"current_yes_bid": 0.8, "current_yes_ask": 0.4},
        {"is_winner": True},
        {"resolution_source": "venue"},
        {"last_updated": NOW + timedelta(hours=1)},
    ],
)
def test_never_salvage_partial_curve(bad):
    rows = ladders("Rotten Tomatoes score")
    score = feed._cards(rows, NOW)[0]
    assert score["axis"] == [0, 100]
    assert score["rows"][0]["band_probability"] == 0.4
    assert score["expires_at"] == (NOW + timedelta(days=2)).isoformat()
    rows[1].update(bad)
    assert feed._cards(rows, NOW) == []


def test_no_incomplete_podium_or_truncated_query(monkeypatch):
    rows = podium()
    assert feed._cards(rows, NOW + timedelta(days=2)) == []
    assert feed._cards(rows[:8], NOW) == []
    assert feed._cards(rows, NOW)[0]["oldest_quote"] == NOW.isoformat()
    monkeypatch.setattr(feed, "_MAX_QUOTES", len(rows) - 1)
    assert feed._cards(rows, NOW) == []
