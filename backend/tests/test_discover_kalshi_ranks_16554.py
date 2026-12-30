"""Invented Kalshi contracts. No connection to a venue or production database."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.routes import discover_comparisons as feed
from app.utils.discover_kalshi_ranks import build_kalshi_ranks

NOW = datetime(2030, 1, 1, 16, tzinfo=UTC)


def field(mid, ticker, name, price, *, exclusive=False):
    return dict(
        id=mid,
        external_id=ticker,
        name=name,
        source="kalshi",
        category="championship",
        status="open",
        market_type="field",
        mutually_exclusive=exclusive,
        resolution_date=NOW + timedelta(days=18),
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


def poll(day=7):
    return [
        field(
            day * 100 + n,
            f"KXNCAAMBTOPAPRANK-30JAN{day:02}T{n}",
            f"College Basketball (M): Top {n} Ranked Teams on Jan {day} AP Poll",
            p,
        )
        for n, p in ((5, 0.2), (10, 0.25), (25, 0.8))
    ]


def build(rows):
    return build_kalshi_ranks(rows, as_of=NOW)


def test_nearest_eligible_poll_stable_under_reordering_exact_links_and_age():
    first, later = poll(), poll(14)
    first[2]["outcomes"].reverse()
    first[1]["outcomes"][2]["last_updated"] = NOW - timedelta(hours=23)
    cards = build(later + first)
    assert cards == build(reversed(first + later))
    (card,) = cards
    assert card["rank_type"] == "top"
    assert card["columns"] == [5, 10, 25]
    assert card["market_ids"] == ["705", "710", "725"]
    assert card["expires_at"] == (NOW + timedelta(hours=1)).isoformat()
    assert card["rows"][0] == dict(
        name="ASH", probabilities=[0.2, 0.25, 0.8], outcome_ids=["7052", "7102", "7252"]
    )
    first[1]["outcomes"][2]["last_updated"] = NOW - timedelta(days=1)
    assert build(first + later) == build(later)
    assert build(poll()[:2])[0]["columns"] == [5, 10]
    assert build(poll()[::2])[0]["columns"] == [5, 25]


@pytest.mark.parametrize(
    "change",
    [
        dict(current_yes_bid=None),
        dict(current_yes_ask=None),
        dict(current_yes_bid=0.19, current_yes_ask=0.30),  # too wide
        dict(current_yes_bid=0.26, current_yes_ask=0.24),
        dict(current_probability=0.315),
        dict(current_probability=0.17, current_yes_bid=0.16, current_yes_ask=0.18),
        dict(
            current_probability=0.21, current_yes_bid=0.14, current_yes_ask=0.23
        ),  # bid drops
        dict(
            current_probability=0.21, current_yes_bid=0.2, current_yes_ask=0.24
        ),  # ask drops
        dict(last_updated=None),
        dict(last_updated=NOW + timedelta(seconds=1)),
        dict(last_updated=NOW - timedelta(days=1)),
        dict(expiration_time=NOW),
        dict(name="FIRS"),
        dict(entity_id="unconfirmed"),
        dict(name="ASH"),
        dict(id=7050),
        dict(market_id=705),
        dict(id="0"),
        dict(resolution_source="void"),
        dict(external_id="KXNCAAMBTOPAPRANK-30JAN07T5-FIR"),
        dict(external_id="KXNCAAMBTOPAPRANK-30JAN07T10-PINE"),
        dict(external_id="KXNCAAMBTOPAPRANK-30JAN07T10-FIRS"),
    ],
)
def test_incomplete_or_incoherent_row_cannot_supply_fourth_seat(change):
    rows = poll()
    rows[1]["outcomes"][0].update(change)
    assert not build(rows)


@pytest.mark.parametrize(
    "change",
    [
        dict(category="politics"),
        dict(region="other"),
        dict(source="polymarket"),
        dict(mutually_exclusive=True),
        dict(market_type="quantity"),
        dict(status="settled"),
        dict(resolution_date=NOW + timedelta(days=17)),
        dict(expiration_time=NOW),
        dict(name="College Basketball (W): Top 10 Ranked Teams on Jan 7 AP Poll"),
        dict(name="College Basketball (M): Top 10 Ranked Teams on Jan 8 AP Poll"),
        dict(external_id="KXNCAAMBKENPOMTOP-30JAN07T10"),
        dict(external_id="KXNCAAMBTOPAPRANK-30JAN07T25"),
    ],
)
def test_never_mix_two_columns(change):
    rows = poll()[:2]
    rows[1].update(change)
    assert not build(rows)


def test_duplicate_parent_or_poll_already_under_way():
    rows = poll()
    assert not build(rows + [dict(rows[1], id=90)])
    assert not build(poll(1))
    assert not build(poll()[:1])


@pytest.mark.parametrize(
    "pattern,title,mode",
    [
        (
            "KXNFLDRAFTQB-30P{n}",
            "Pro Football {ordinal} Quarterback Drafted in 2030",
            "place",
        ),
        ("KXWNBADRAFTPICK-30P{n}", "Women's Pro Basketball #{n} Overall Pick", "place"),
        (
            "KXCHESSFIDERATING-30JANBLITZR{n}",
            "FIDE Blitz Top Chess Players: #{n} Rated in January 2030",
            "place",
        ),
        (
            "KXNCAAMBAPRANK-30JAN07R{n}",
            "College Basketball (M): #{n} Ranked Team on Jan 7 AP Poll",
            "place",
        ),
        (
            "KXNCAAMBALLAMER-30{upper}",
            "Men’s College Basketball AP All-America {ordinal} Team",
            "team",
        ),
        (
            "KXFRPRES1R{upper}-30-{n}",
            "Next French presidential election: {ordinal} place (1st round)",
            "place",
        ),
    ],
)
def test_ordinal_requires_all_three_and_valid_probability_mass(pattern, title, mode):
    rows = []
    for i, ordinal in enumerate(("1st", "2nd", "3rd"), 1):
        m = field(
            i,
            pattern.format(n=i, upper=ordinal.upper()),
            title.format(n=i, ordinal=ordinal),
            0.25,
            exclusive=mode == "place",
        )
        if pattern.startswith("KXFR"):
            m["category"] = "politics"
        rows.append(m)
    assert build(rows)[0]["rank_type"] == mode
    assert not build(rows[:2])
    rows[1]["outcomes"][0].update(
        current_probability=0.6, current_yes_bid=0.57, current_yes_ask=0.63
    )
    assert not build(rows)


@pytest.mark.parametrize(
    "pattern,title",
    [
        ("KXNBATOPDRAFT-30", "Pro Basketball Players Drafted Top {}"),
        ("KXWNBATOPDRAFT-30", "Women's Pro Basketball Players Drafted Top {}"),
        ("KXNCAAMBKENPOMTOP-30JAN07", "KenPom Ratings on Jan 7: Top {} Teams"),
        (
            "KXNCAAFTOPAPRANK-30FINAL",
            "College Football: Top {} Ranked Teams on Final AP Poll",
        ),
        ("KXNBAJERSEYTOP-2930", "Top {} Players: End-of-Season Jersey Sales"),
        ("KXNBAMERCHTOP-2930", "Top {} Teams: End-of-Season Team Merchandise Sales"),
        ("KXNFLTOPSALES-2930", "Top {} Players: Merchandise Sales 2029"),
        ("KXNFLFFLEADERTOP-30ROOK", "Top {} Fantasy Rookies"),
        (
            "KXCHESSFIDERATINGTOP-30JANWOMEN",
            "FIDE Standard Top Women Chess Players: Top {} Rated in January 2030",
        ),
    ],
)
def test_two_cutoffs_may_tie(pattern, title):
    rows = [field(n, f"{pattern}T{n}", title.format(n), 0.3) for n in (5, 10)]
    assert build(rows)[0]["columns"] == [5, 10]


def test_rank_sql_and_route_opt_in(monkeypatch):
    with create_engine("sqlite://").connect() as conn:
        conn.exec_driver_sql(
            """CREATE TABLE futures_markets (
            id, name, market_type, source, category, status, mutually_exclusive,
            resolution_date, expiration_time, market_metadata, settled_at, event_id, external_id)"""
        )
        conn.exec_driver_sql("""CREATE TABLE futures_outcomes (
            market_id, id, name, current_probability, current_yes_bid, current_yes_ask,
            last_updated, is_winner, resolution_source, external_id)""")
        for m in poll():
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
        statement = feed._quotes(NOW, ranks_only=True)
        quotes = conn.execute(statement).mappings().all()
        assert len(quotes) == 12
        # A stale third field must remain visible to the builder. Removing
        # it in SQL would silently replace this table with a Top 5/10 pair.
        conn.exec_driver_sql(
            "UPDATE futures_outcomes SET last_updated=? WHERE market_id=725",
            ((NOW - timedelta(days=1)).isoformat(" "),),
        )
        stale = conn.execute(statement).mappings().all()
        assert len(stale) == 12
        assert not feed._cards([], NOW, rank_quotes=stale)
        conn.exec_driver_sql(
            "UPDATE futures_outcomes SET last_updated=? WHERE market_id=725",
            (NOW.isoformat(" "),),
        )
        assert feed._cards([], NOW, rank_quotes=conn.execute(statement).mappings().all())
        conn.exec_driver_sql(
            """INSERT INTO futures_outcomes VALUES
            (705,9999,'OUT',NULL,NULL,NULL,NULL,0,'void','KXNCAAMBTOPAPRANK-30JAN07T5-OUT')"""
        )
        assert not feed._cards(
            [], NOW, rank_quotes=conn.execute(statement).mappings().all()
        )
        assert not feed._cards([], NOW, rank_quotes=[{}] * (feed._MAX_QUOTES + 1))

    monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
    clock = Mock(spec=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr(feed, "datetime", clock)
    app = FastAPI()
    app.include_router(feed.router)
    plain, ranked = Mock(), Mock()
    plain.mappings.return_value.all.return_value = []
    ranked.mappings.return_value.all.return_value = quotes
    db = Mock(execute=AsyncMock(side_effect=[plain, plain, ranked]))
    app.dependency_overrides[feed.get_db] = lambda: db
    path = "/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1"
    with TestClient(app) as client:
        assert client.get(path).json() == {"cards": []}
        assert client.get(path + "&ranks=1").json() == {"cards": build(poll())}
        assert db.execute.await_count == 3


def test_leg_expiry_bounds_cache_lifetime_and_exact_place_cannot_hide_a_favorite():
    rows = poll()
    close = NOW + timedelta(minutes=4)
    rows[0]["outcomes"][0]["expiration_time"] = close
    assert build(rows)[0]["expires_at"] == close.isoformat()
    draft = [
        field(
            i,
            f"KXWNBADRAFTPICK-30P{i}",
            f"Women's Pro Basketball #{i} Overall Pick",
            0.15,
            exclusive=True,
        )
        for i in (1, 2, 3)
    ]
    draft[0]["outcomes"].append(
        dict(
            draft[0]["outcomes"][0],
            id=91,
            name="LAKE",
            external_id="KXWNBADRAFTPICK-30P1-LAKE",
            current_probability=0.4,
            current_yes_bid=0.38,
            current_yes_ask=0.42,
        )
    )
    assert not build(draft)


def test_incomplete_favorite_does_not_turn_a_visible_row_into_the_leader():
    rows = poll()
    m = rows[0]
    m["outcomes"].append(
        dict(
            m["outcomes"][0],
            id=99,
            name="LAKE",
            external_id=m["external_id"] + "-LAKE",
            current_probability=0.4,
            current_yes_bid=0.38,
            current_yes_ask=0.42,
        )
    )
    assert build(rows)[0]["field_highs"] == [None, 0.25, 0.8]
