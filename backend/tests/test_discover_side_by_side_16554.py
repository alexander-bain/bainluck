"""Invented Kalshi contracts. No connection to a venue or production database."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.routes import discover_comparisons as feed
from app.utils.discover_comparison_marks import add_comparison_marks
from app.utils.discover_joint_fields import build_field_comparisons

NOW = datetime(2029, 12, 25, 16, tzinfo=UTC)


def field(mid, ticker, name, price):
    return dict(
        id=mid,
        external_id=ticker,
        name=name,
        source="kalshi",
        category="championship",
        status="open",
        market_type="field",
        mutually_exclusive=False,
        resolution_date=datetime(2030, 7, 1, tzinfo=UTC),
        outcomes=[
            dict(
                id=mid * 10 + i,
                market_id=mid,
                external_id=f"{ticker}-{club}",
                name=club,
                current_probability=price,
                current_yes_bid=price - 0.05,
                current_yes_ask=price + 0.05,
                last_updated=NOW - timedelta(minutes=3),
            )
            for i, club in enumerate(("FIR", "PINE", "ASH", "ELM"))
        ],
    )


def awards():
    return [
        field(1, "KXNBAAWARDFIN-30MVP", "MVP Finalists", 0.6),
        field(2, "KXNBA1STTEAM-30", "All-Pro Basketball First Team Selections", 0.75),
    ]


def build(items):
    return build_field_comparisons(items, as_of=NOW)


def test_nonexclusive_honors_can_increase_and_sum_above_one():
    items = awards()
    (card,) = build(items)
    assert build(reversed(items)) == [card]
    assert card["columns"] == ["MVP finalist", "All-NBA first team"]
    assert card["market_ids"] == ["1", "2"]
    assert card["rows"][0] == dict(
        name="ASH", outcome_ids=["12", "22"], probabilities=[0.6, 0.75]
    )
    assert card["expires_at"] == (NOW + timedelta(hours=23, minutes=57)).isoformat()
    assert not build(items + [dict(items[0], id=4)])


@pytest.mark.parametrize(
    "change",
    [
        dict(name="MVP Winner"),
        dict(external_id="KXNBAAWARDFIN-30ROY"),
        dict(external_id="KXNBAAWARDFIN-31MVP"),
        dict(status="settled"),
        dict(category="weather"),
        dict(market_type="binary"),
        dict(mutually_exclusive=True),
        dict(source="polymarket"),
        dict(resolution_date=datetime(2030, 7, 2, tzinfo=UTC)),
        dict(expiration_time=NOW),
        dict(region="NY"),
    ],
)
def test_mixed_parent_refused(change):
    items = awards()
    items[0].update(change)
    assert not build(items)


@pytest.mark.parametrize(
    "change",
    [
        dict(name="FIR II"),
        dict(external_id="KXNBA1STTEAM-30-FIR"),
        dict(id=20),
        dict(market_id=2),
        dict(entity_id="mismatch"),
        dict(last_updated=NOW - timedelta(hours=24)),
        dict(last_updated=NOW + timedelta(seconds=1)),
        dict(current_yes_bid=None),
        dict(current_yes_ask=0.57),
        dict(current_yes_ask=0.71),
        dict(current_yes_bid=0.76),
        dict(resolution_source="settled"),
    ],
)
def test_one_bad_leg_leaves_too_few_complete_rows(change):
    items = awards()
    items[0]["outcomes"][0].update(change)
    assert not build(items)


def test_automatic_qualification_requires_monotone_books_and_price():
    rows = [
        field(1, "KXUCLROUND-30RO16", "Champions League Round of 16 Qualifiers", 0.6),
        field(2, "KXUCLTOP8-30", "League Phase Top 8 Finishers", 0.6),
    ]
    for m, month in zip(rows, [3, 1], strict=True):
        m["resolution_date"] = datetime(2030, month, 20, tzinfo=UTC)
    assert build(rows)[0]["columns"] == ["Last 16", "Top 8"]
    for key in ("current_probability", "current_yes_bid", "current_yes_ask"):
        a, b = [m["outcomes"][0] for m in rows]
        old = a[key], b[key]
        if key == "current_yes_ask":
            a[key] -= 0.01
        else:
            b[key] += 0.01
        assert not build(rows)
        a[key], b[key] = old
    stop = datetime(2030, 1, 1, tzinfo=UTC)
    for m in rows:
        for o in m["outcomes"]:
            o["last_updated"] = stop - timedelta(minutes=1)
    assert not build_field_comparisons(rows, as_of=stop)


def test_new_year_requires_matching_holiday_and_close_window():
    rows = [
        field(
            i,
            "KX" + kind.upper() + "NYE-31DEC29",
            f"Where will it {kind} on New Year's Eve?",
            0.5,
        )
        for i, kind in enumerate(("snow", "rain"), 1)
    ]
    for m in rows:
        m.update(
            category="weather", resolution_date=datetime(2030, 1, 1, 6, tzinfo=UTC)
        )
    rows[1]["resolution_date"] += timedelta(hours=2)
    assert build(rows)[0]["title"] == "New Year’s Eve · 2029"
    rows[1]["resolution_date"] += timedelta(hours=2)
    assert not build(rows)


def test_do_not_mix_assignment_columns_or_repeat_a_committee_table():
    t = datetime(2026, 12, 25, tzinfo=UTC)
    rows = []
    for i, (code, name) in enumerate(
        [
            ("ANDREWS", "Annie Andrews"),
            ("COOPER", "Roy Cooper"),
            ("ELSAYED", "Abdul El-Sayed"),
            ("TALARICO", "James Talarico"),
        ],
        1,
    ):
        m = field(
            i,
            f"KX{code}COMMITTEE-27",
            f"Which Senate committees will {name} be assigned to?",
            0.5,
        )
        m.update(category="politics", resolution_date=datetime(2027, 3, 1, tzinfo=UTC))
        for o in m["outcomes"]:
            o["last_updated"] = t
        rows.append(m)
    rows[1]["outcomes"][0]["current_yes_bid"] = None
    (table,) = build_field_comparisons(reversed(rows), as_of=t)
    assert table["market_ids"] == ["1", "3", "4"]
    assert table["columns"] == ["Annie Andrews", "Abdul El-Sayed", "James Talarico"]
    assert all(
        r["outcome_ids"]
        == [
            str(i * 10 + "FIR PINE ASH ELM".split().index(r["name"])) for i in (1, 3, 4)
        ]
        for r in table["rows"]
    )


@pytest.mark.parametrize(
    "name,code,marked",
    [("UConn", "CONN", True), ("UConn", "CT", False), ("UConn II", "CONN", False)],
)
def test_school_crest_requires_both_name_and_code(name, code, marked):
    rows = [
        field(
            1,
            "KXNCAAMBCONF1SEED-30BIGEAST",
            "Big East Conference Tournament: #1 Seed",
            0.4,
        ),
        field(
            2,
            "KXNCAAMBBIGEASTQUAL-30",
            "College Basketball Men's Big East Championship Game Qualifiers",
            0.7,
        ),
    ]
    for i, m in enumerate(rows):
        m.update(resolution_date=datetime(2030, 3, 12 + i, tzinfo=UTC))
        m["outcomes"][0].update(name=name, external_id=m["external_id"] + "-" + code)
    (table,) = build(rows)
    add_comparison_marks(table, {("kalshi", str(m["id"])): m for m in rows}, {})
    assert ("mark" in next(r for r in table["rows"] if r["name"] == name)) is marked
    rows[1]["resolution_date"] += timedelta(days=8)
    assert not build(rows)


def test_joint_fields_sql_and_route_opt_in(monkeypatch):
    with create_engine("sqlite://").connect() as conn:
        conn.exec_driver_sql(
            """CREATE TABLE futures_markets (
            id, name, market_type, source, category, status, mutually_exclusive,
            resolution_date, expiration_time, market_metadata, settled_at, event_id, external_id)"""
        )
        conn.exec_driver_sql("""CREATE TABLE futures_outcomes (
            market_id, id, name, current_probability, current_yes_bid, current_yes_ask,
            last_updated, is_winner, resolution_source, external_id)""")
        for m in awards():
            conn.exec_driver_sql(
                """INSERT INTO futures_markets VALUES
                (?,?, 'field','kalshi','championship','open',0,?,NULL,NULL,NULL,NULL,?)""",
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
        statement = feed._quotes(NOW, fields_only=True)
        quotes = conn.execute(statement).mappings().all()
        assert len(quotes) == 8
        assert not feed._cards([], NOW, field_quotes=[{}] * (feed._MAX_FIELDS + 1))
        assert not feed._cards(
            [],
            NOW,
            field_quotes=[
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
    plain, extra = Mock(), Mock()
    plain.mappings.return_value.all.return_value = []
    extra.mappings.return_value.all.return_value = quotes
    db = Mock(
        execute=AsyncMock(side_effect=[plain, plain, plain, plain, plain, plain, extra])
    )
    app.dependency_overrides[feed.get_db] = lambda: db
    path = "/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1&ranks=1&milestones=1"
    with TestClient(app) as client:
        assert client.get("/comparisons?fields=1").json() == {"cards": []}
        assert client.get(path).json() == {"cards": []}
        assert client.get(path + "&fields=1").json() == {"cards": build(awards())}
        assert db.execute.await_count == 7
