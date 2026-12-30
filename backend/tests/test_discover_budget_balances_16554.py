"""Invented Kalshi contracts. No connection to a venue or production database."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.routes import discover_comparisons as feed
from app.utils.discover_budget_balances import build_budget_balances

NOW = datetime(2029, 12, 26, tzinfo=UTC)


def balances():
    rows = []
    for mid, (code, title) in enumerate(
        [("JP", "Japan’s"), ("GB", "United Kingdom’s"), ("", "US")], 1
    ):
        ticker = "KXGOVBAL-30APR20" + code
        outcomes = []
        for i, p in enumerate((0.95, 0.85, 0.75, 0.5, 0.25, 0.15, 0.05)):
            threshold = f"{-mid-3+i/2:.1f}"
            outcomes.append(
                dict(
                    id=mid * 10 + i,
                    market_id=mid,
                    name=f"Above {threshold}% of GDP",
                    external_id=f"{ticker}-T{threshold}",
                    current_probability=p,
                    current_yes_bid=p - 0.01,
                    current_yes_ask=p + 0.01,
                    last_updated=NOW - timedelta(hours=mid),
                )
            )
        rows.append(
            dict(
                id=mid,
                name=f"{title} government budget balance in 2029",
                source="kalshi",
                category="economics",
                market_type="quantity",
                status="open",
                mutually_exclusive=False,
                external_id=ticker,
                resolution_date=datetime(2030, 4, 20, 12, 59, tzinfo=UTC),
                outcomes=outcomes,
            )
        )
    return rows


def build(rows):
    return build_budget_balances(rows, as_of=NOW)


def test_signed_axis_country_identity_and_expiry():
    items = balances()
    (card,) = build(items)
    assert card["period"] == "2029" and card["unit"] == "% of GDP"
    assert card["axis"] == [-6, 0]
    assert card["expires_at"] == (NOW + timedelta(hours=21)).isoformat()
    assert card["rows"] == [
        dict(name="Japan", market_id="1", low=-3, median=-2.5, high=-2),
        dict(name="United Kingdom", market_id="2", low=-4, median=-3.5, high=-3),
        dict(name="US", market_id="3", low=-5, median=-4.5, high=-4),
    ]
    for m in items:
        m["outcomes"].reverse()
    assert build(reversed(items)) == [card]
    items[-1]["outcomes"][0]["close_time"] = NOW + timedelta(minutes=3)
    assert build(items)[0]["expires_at"] == (NOW + timedelta(minutes=3)).isoformat()
    items[-1]["outcomes"].pop()
    assert not build(items)


@pytest.mark.parametrize(
    "change",
    [
        dict(source="polymarket"),
        dict(category="other"),
        dict(market_type="field"),
        dict(resolution_date=datetime(2030, 4, 20, 13, tzinfo=UTC)),
        dict(name="US government budget balance in 2028"),
        dict(name="Canada’s government budget balance in 2029"),
        dict(external_id="KXGOVBAL-30APR20JP"),
        dict(region="EU"),
        dict(status="settled"),
        dict(mutually_exclusive=True),
        dict(expiration_time=NOW),
    ],
)
def test_reject_scope_date_and_country_swaps(change):
    rows = balances()
    rows[-1].update(change)
    assert not build(rows)


@pytest.mark.parametrize(
    "change",
    [
        dict(name="Above 4.0% of GDP"),
        dict(name="Above -4.0% of revenue"),
        dict(external_id="KXGOVBAL-30APR20GB-T-4.0"),
        dict(name="Above -4.5% of GDP", external_id="KXGOVBAL-30APR20JP-T-4.5"),
        dict(market_id=3),
        dict(id=22),
        dict(is_winner=True),
        dict(resolution_source="settled"),
        dict(last_updated=NOW - timedelta(days=1)),
        dict(last_updated=NOW + timedelta(seconds=1)),
        dict(current_yes_bid=None),
        dict(current_yes_bid=0.8),
        dict(current_yes_ask=0.9),
        dict(current_yes_bid=0.96, current_yes_ask=0.94),
    ],
)
def test_bad_tail_drops_subject_instead_of_interpolating_across_it(change):
    rows = balances()
    rows[0]["outcomes"][0].update(change)
    assert not build(rows)


@pytest.mark.parametrize(
    "price,bid,ask", [(0.86, 0.84, 0.87), (0.85, 0.85, 0.86), (0.85, 0.84, 0.87)]
)
def test_reject_any_increasing_price_bid_or_ask(price, bid, ask):
    rows = balances()
    rows[0]["outcomes"][2].update(
        current_probability=price, current_yes_bid=bid, current_yes_ask=ask
    )
    assert not build(rows)


def test_do_not_extrapolate_an_unquoted_quartile():
    rows = balances()
    for o in rows[0]["outcomes"]:
        o.update(current_probability=0.6, current_yes_bid=0.59, current_yes_ask=0.61)
    assert not build(rows)


def test_route_combines_bounded_scans_only_for_capable_shelf(monkeypatch):
    with create_engine("sqlite://").connect() as conn:
        conn.exec_driver_sql(
            """CREATE TABLE futures_markets (
            id, name, market_type, source, category, status, mutually_exclusive,
            resolution_date, expiration_time, market_metadata, settled_at, event_id, external_id)"""
        )
        conn.exec_driver_sql("""CREATE TABLE futures_outcomes (
            market_id, id, name, current_probability, current_yes_bid, current_yes_ask,
            last_updated, is_winner, resolution_source, external_id)""")
        for m in balances():
            conn.exec_driver_sql(
                """INSERT INTO futures_markets VALUES
                (?,?, 'quantity','kalshi','economics','open',0,?,NULL,NULL,NULL,NULL,?)""",
                (
                    m["id"],
                    m["name"],
                    m["resolution_date"].isoformat(),
                    m["external_id"],
                ),
            )
            for o in m["outcomes"]:
                conn.exec_driver_sql(
                    """INSERT INTO futures_outcomes VALUES
                    (?,?,?,?,?,?,?,0,NULL,?)""",
                    (
                        m["id"],
                        o["id"],
                        o["name"],
                        o["current_probability"],
                        o["current_yes_bid"],
                        o["current_yes_ask"],
                        o["last_updated"].isoformat(" "),
                        o["external_id"],
                    ),
                )

        quotes = conn.execute(feed._quotes(NOW, balances_only=True)).mappings().all()
        assert len(quotes) == 21
        assert not feed._cards([], NOW, balance_quotes=[{}] * (feed._MAX_BALANCES + 1))
        assert not feed._cards(
            [],
            NOW,
            balance_quotes=[
                *quotes[:-1],
                dict(quotes[-1], resolution_source="settled"),
            ],
        )
        monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
        clock = Mock(spec=datetime)
        clock.now.return_value = NOW
        monkeypatch.setattr(feed, "datetime", clock)
        app = FastAPI()
        app.include_router(feed.router)
        plain = Mock()
        plain.mappings.return_value.all.return_value = []
        db = Mock(execute=AsyncMock(return_value=plain))
        app.dependency_overrides[feed.get_db] = lambda: db
        path = "/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1&ranks=1&milestones=1&fields=1"
        with TestClient(app) as client:
            assert client.get(path).json() == {"cards": []}
            assert db.execute.await_count == 4
            assert "UNION ALL" not in str(db.execute.await_args.args[0])
            client.get(path + "&balances=1")
            union = db.execute.await_args.args[0]
            assert "UNION ALL" in str(union)
            result = conn.execute(union).mappings().all()
            assert len(result) == 21
            joint = Mock()
            joint.mappings.return_value.all.return_value = result
            db.execute.side_effect = [plain, plain, plain, joint]
            assert client.get(path + "&balances=1").json() == {
                "cards": build(balances())
            }
            assert db.execute.await_count == 12
