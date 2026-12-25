"""Synthetic books for the three calendar comparisons. No network or grading data."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.routes import discover_comparisons as feed
from app.utils.discover_economic_dates import build_economic_dates

NOW = datetime(2029, 12, 20, tzinfo=UTC)


def markets(family="KXCPI", count=4):
    result = []
    for month in range(1, count + 1):
        cpi = family == "KXCPI"
        fx = family == "KXEURUSDEVENT"
        close = datetime(
            2030, month + cpi, 12, 8, 30 if fx else 29, tzinfo=ZoneInfo("America/New_York")
        )
        date = datetime(2030, month, 12)
        prefix = "EUR/USD" if fx else "US 10Y Treasury yield"
        title = f"CPI in {date:%B}" if cpi else f"{prefix} at 8:30am ET · Jobs"
        suffix = date.strftime("%y%b" if cpi else "%d%b%y0830").upper()
        ticker = f"{family}-{suffix}"
        legs = []
        for i in range(15 if cpi else 13):
            code = f"{(i-5)/10:.1f}" if cpi else str(10100 + i * 25 if fx else 400 + i * 5)
            label = (
                code + "%" if cpi else (f"{int(code)/10000:.4f}" if fx else f"{int(code)/100:.2f}%")
            )
            price = round(0.92 - i * 0.06 - month * 0.005, 4)
            legs.append(
                dict(
                    id=100 * month + i,
                    market_id=month,
                    name="Above " + label,
                    external_id=f"{ticker}-T{code}",
                    current_probability=price,
                    current_yes_bid=price - 0.02,
                    current_yes_ask=price + 0.02,
                    last_updated=NOW - timedelta(minutes=month),
                )
            )
        result.append(
            dict(
                id=month,
                name=title,
                external_id=ticker,
                market_type="quantity",
                source="kalshi",
                category="economics",
                status="open",
                mutually_exclusive=False,
                resolution_date=close.astimezone(UTC),
                expiration_time=None,
                outcomes=legs,
            )
        )
    return result


def build(items):
    return build_economic_dates(items, as_of=NOW)


@pytest.mark.parametrize("family", ["KXCPI", "KX10YRRATEEVENT", "KXEURUSDEVENT"])
def test_exact_links_and_labels_despite_dst_and_reversed_input(family):
    items = markets(family)
    (card,) = build(reversed(items))
    assert card["market_ids"] == ["1", "2", "3", "4"]
    assert card["rows"][0]["name"] == ("Jan 2030" if family == "KXCPI" else "Jan 12, 2030 8:30am")
    for row, market in zip(card["rows"], items, strict=True):
        market["outcomes"].reverse()
        cells = {str(o["id"]): o for o in market["outcomes"]}
        actual = [cells[x] for x in row["outcome_ids"]]
        assert [o["name"] for o in actual] == card["columns"]
        assert [o["current_probability"] for o in actual] == row["probabilities"]
    assert build(items) == [card]


@pytest.mark.parametrize(
    "patch",
    [
        dict(external_id="KXCPI-30FEB"),
        dict(name="CPI YoY in January"),
        dict(resolution_date=datetime(2030, 3, 12, 13, 29, tzinfo=UTC)),
        dict(id=2),
        dict(id="1 "),
        dict(source="polymarket"),
        dict(category="sports"),
        dict(status="closed"),
        dict(event_id=1),
        dict(region="other"),
        dict(mutually_exclusive=True),
        dict(market_type="field"),
    ],
)
def test_no_other_measure_date_scope_or_venue(patch):
    items = markets()
    items[0].update(patch)
    assert not build(items)


@pytest.mark.parametrize(
    "patch",
    [
        dict(id=200),
        dict(id=" 100"),
        dict(market_id=2),
        dict(external_id="KXCPI-30FEB-T-0.5"),
        dict(name="Above -0.5"),
        dict(name="Below -0.5%"),
        dict(is_winner=False),
        dict(last_updated=NOW - timedelta(days=1)),
        dict(last_updated=NOW + timedelta(seconds=1)),
        dict(current_yes_bid=None),
        dict(current_yes_ask=1),
        dict(current_yes_bid=0.79),
        dict(current_yes_bid=0.95),
        dict(current_probability=0.7),
        dict(current_probability=0.83, current_yes_bid=0.82, current_yes_ask=0.84),
    ],
)
def test_unseen_tail_also_needs_a_complete_live_ordered_book(patch):
    items = markets()
    items[0]["outcomes"][0].update(patch)
    assert not build(items)


def test_keep_nearest_six_and_retire_with_the_first_tail():
    items = markets(count=7)
    items[0]["outcomes"][-1]["last_updated"] = NOW - timedelta(hours=23)
    (card,) = build(reversed(items))
    assert card["market_ids"] == list("123456")
    assert card["expires_at"] == (NOW + timedelta(hours=1)).isoformat()
    items[0]["outcomes"].pop()
    assert build(items)[0]["market_ids"] == list("234567")


@pytest.mark.parametrize("family", ["KX10YRRATEEVENT", "KXEURUSDEVENT"])
def test_do_not_cross_times_or_instruments(family):
    items = markets(family)
    items[0]["resolution_date"] += timedelta(minutes=1)
    assert not build(items)
    items = markets(family)
    items[0]["name"] = items[0]["name"].replace("8:30am", "8:30pm")
    assert not build(items)
    items = markets(family)
    items[0]["name"] = "GBP/USD at 8:30am ET · Jobs"
    assert not build(items)


@pytest.mark.parametrize("side", ["current_yes_bid", "current_yes_ask"])
def test_each_side_of_the_book_must_also_be_ordered(side):
    items = markets()
    a, b = items[0]["outcomes"][:2]
    a.update(current_probability=0.90, current_yes_bid=0.88, current_yes_ask=0.92)
    b.update(current_probability=0.89, current_yes_bid=0.87, current_yes_ask=0.91)
    assert build(items)
    b[side] = a[side] + 0.005
    assert not build(items)


def test_no_implied_levels_when_each_book_is_valid_but_only_two_levels_overlap():
    items = markets()
    for i, o in enumerate(items[-1]["outcomes"]):
        code = f"{(i + 8) / 10:.1f}"
        o.update(name=f"Above {code}%", external_id=f"KXCPI-30APR-T{code}")
    assert not build(items)


def test_only_direct_common_levels_and_three_distinct_columns():
    items = markets()
    for o in items[0]["outcomes"]:
        o.update(current_yes_bid=0.49, current_yes_ask=0.51, current_probability=0.50)
    assert build(items)
    for market in items:
        for o in market["outcomes"]:
            o.update(current_yes_bid=0.49, current_yes_ask=0.51, current_probability=0.50)
    assert not build(items)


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
        for m in markets():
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

        quotes = conn.execute(feed._quotes(NOW, dates_only=True)).mappings().all()
        assert len(quotes) == 60
        assert not feed._cards([], NOW, date_quotes=[{}] * (feed._MAX_DATES + 1))
        assert not feed._cards(
            [],
            NOW,
            date_quotes=[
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
            client.get(path + "&balances=1&dates=1")
            union = db.execute.await_args.args[0]
            assert str(union).count("UNION ALL") == 2
            result = conn.execute(union).mappings().all()
            assert len(result) == 60
            joint = Mock()
            joint.mappings.return_value.all.return_value = result
            db.execute.side_effect = [plain, plain, plain, joint]
            assert client.get(path + "&balances=1&dates=1").json() == {"cards": build(markets())}
            assert db.execute.await_count == 12
