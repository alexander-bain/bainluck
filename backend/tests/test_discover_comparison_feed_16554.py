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
            group_id, canonical_market_key, external_id)""")
        db.exec_driver_sql("""CREATE TABLE futures_outcomes (
            market_id, id, name, current_probability, current_yes_bid, current_yes_ask,
            last_updated, is_winner, resolution_source, external_id)""")
        inserted = set()
        for q in (
            podium()
            + list(globe_quotes())
            + season_quotes()
            + [
                dict(q, id=q["id"] + 10, outcome_id=q["outcome_id"] + 100)
                for q in daily_views()
            ]
        ):
            if q["id"] not in inserted:
                db.exec_driver_sql(
                    """INSERT INTO futures_markets VALUES
                    (?, ?, ?, 'kalshi', ?, 'open', ?, ?,
                     NULL,NULL,NULL,NULL,7,'shared',?)""",
                    (
                        q["id"],
                        q["name"],
                        q["market_type"],
                        q["category"],
                        q["mutually_exclusive"],
                        q["resolution_date"].isoformat(),
                        q.get("external_id"),
                    ),
                )
                inserted.add(q["id"])
            db.exec_driver_sql(
                """INSERT INTO futures_outcomes VALUES
                (?, ?, ?, ?,NULL,NULL,'2029-12-31T23:59:00Z',0,NULL,?)""",
                (
                    q["id"],
                    q["outcome_id"],
                    q["outcome_name"],
                    float(q["current_probability"]),
                    q.get("outcome_external_id"),
                ),
            )

        preview = feed._cards(
            db.execute(feed._quotes(NOW, extended=True)).mappings().all(), NOW
        )
        assert len(preview) == 2
        expanded = feed._cards(
            db.execute(feed._quotes(NOW, extended=True, awards=True)).mappings().all(),
            NOW,
            include_awards=True,
        )
        assert expanded[:2] == preview
        assert expanded[2]["measure"] == "golden_globe_wins"
        assert [r["market_id"] for r in expanded[2]["rows"]] == ["21", "22", "23"]
        assert preview[1]["measure"] == "peak daily youtube views"

        latest = feed._cards(
            db.execute(feed._quotes(NOW, extended=True, awards=True, seasons=True))
            .mappings()
            .all(),
            NOW,
            include_awards=True,
            include_seasons=True,
        )
        assert latest[:-1] == expanded
        assert latest[-1]["measure"] == "nba_wins"
        assert latest[-1]["expires_at"] == "2030-01-01T23:59:00+00:00"

        def read():
            return feed._cards(db.execute(feed._quotes(NOW)).mappings().all(), NOW)

        assert read() == preview[:1]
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


def agents():
    return [
        dict(q, category="tech")
        for i, title in enumerate(
            (
                "Which company has the best AI Agent",
                "Second-best AI Agent Lab",
                "Third-best AI Agent Lab",
            ),
            1,
        )
        for q in quotes(i, title + " end of January?", field=True, source="polymarket")
    ]


def daily_views():
    return [
        dict(
            q,
            category="entertainment",
            external_id=f"KXYTVIEWSHIGH-ART{i}",
            outcome_name=f"Above {n} million",
        )
        for i in range(1, 4)
        for n, q in enumerate(
            quotes(i, f"Artist {i}: Highest daily view count (January 2030)"), 1
        )
    ]


def opening_weekends():
    rows = []
    for i, name in enumerate(("Valley", "Moon"), 1):
        start = i * 10
        labels = (
            [f"<{start}m"]
            + [f"{a}m-{a+10}m" for a in range(start, start + 30, 10)]
            + [f"{start+30}m+"]
        )
        for n, label in enumerate(labels):
            q = quotes(i, f'"{name}" Opening Weekend Box Office', source="polymarket")[
                0
            ]
            rows.append(
                dict(
                    q,
                    category="entertainment",
                    mutually_exclusive=True,
                    resolution_date=NOW + timedelta(days=i * 7),
                    outcome_name=label,
                    outcome_id=10 * i + n,
                    current_probability=[0.1, 0.15, 0.46, 0.25, 0.08][n],
                )
            )
    return rows


def test_exact_agent_siblings_only():
    rows = agents()
    (card,) = feed._cards(rows, NOW)
    assert card["market_ids"] == ["1", "2", "3"]
    assert card["rows"][0]["outcome_ids"] == ["13", "23", "33"]
    assert card["title"] == "Who leads in AI agents at the end of January?"
    for wrong in (
        "Third-best AI Lab end of January?",
        "Third-best AI Agent Lab end of June?",
        "Third-best AI Agent Lab end of January? (Style Control)",
    ):
        assert not feed._cards(
            [dict(q, name=wrong) if q["id"] == 3 else q for q in rows], NOW
        )
    rows[-1]["outcome_name"] = "Another lab"
    assert not feed._cards(rows, NOW)


def test_youtube_unit_and_calendar():
    rows = daily_views()
    (card,) = feed._cards(rows, NOW)
    assert card["period"] == "january 2030"
    assert card["measure"] == "peak daily youtube views"
    assert card["rows"][0]["median"] == 2_000_001
    for change in (
        {"external_id": "OTHER-ART1"},
        {"source": "polymarket"},
        {"category": "sports"},
        {"name": "Artist 1: Highest daily view count (January 2031)"},
        {"name": "Artist 1: Highest daily view count (January)"},
    ):
        assert not feed._cards(
            [dict(q, **change) if q["id"] == 1 else q for q in rows], NOW
        )
    rows[1]["current_probability"] = 0.99
    assert not feed._cards(rows, NOW)


def test_box_office_direct_quotes_and_matching_bins():
    rows = opening_weekends()
    (card,) = feed._cards(rows, NOW)
    assert card["kind"] == "opening_weekend"
    assert card["market_ids"] == ["2", "1"]
    assert card["films"] == ["Moon", "Valley"]
    assert card["rows"] == [
        {
            "low": 20,
            "high": 30,
            "probabilities": [0.15, 0.46],
            "outcome_ids": ["21", "12"],
        },
        {
            "low": 30,
            "high": 40,
            "probabilities": [0.46, 0.25],
            "outcome_ids": ["22", "13"],
        },
    ]
    assert feed._cards(list(reversed(rows)), NOW) == [card]
    for change in (
        {"source": "kalshi"},
        {"resolution_date": NOW + timedelta(days=45)},
        {"name": '"Moon" Opening Weekend Box Office'},
        {"mutually_exclusive": False},
        {"name": '"Valley" Worldwide Opening Weekend Box Office'},
    ):
        assert not feed._cards(
            [dict(q, **change) if q["id"] == 1 else q for q in rows], NOW
        )


@pytest.mark.parametrize(
    "change",
    [
        {"outcome_name": "10m-30m"},
        {"outcome_name": "<1m"},
        {"outcome_name": "10m-19m"},
        {"outcome_name": "10k-20k"},
        {"outcome_name": "20m-30m"},
        {"outcome_name": "20m-10m"},
        {"current_probability": 0.8},  # The most likely range would be hidden.
        {"current_yes_bid": 0.3, "current_yes_ask": 0.1},
        {"resolution_source": "settled"},
        {"current_probability": None},
    ],
)
def test_bad_or_unmatched_bin_refuses_whole_comparison(change):
    rows = opening_weekends()
    rows[1].update(change)
    assert not feed._cards(rows, NOW)


@pytest.mark.parametrize("family", [agents, opening_weekends, daily_views])
def test_expired_or_partially_settled_family(family):
    rows = family()
    rows[0]["expiration_time"] = NOW
    assert not feed._cards(rows, NOW)
    rows = family()
    rows[-1]["resolution_source"] = "settled"
    assert not feed._cards(rows, NOW)


def globe_quotes():
    for mid in (21, 22, 23):
        name = f"How many awards will Film {mid} win at the 87th Golden Globe Awards?"
        for n, q in enumerate(quotes(mid, name), 1):
            yield dict(
                q,
                external_id=f"KXGGCOUNT-02JAN30F{mid}",
                category="entertainment",
                outcome_name=f"At least {n}",
            )


def test_awards_require_client_support_and_end_before_late_settlement(monkeypatch):
    app = FastAPI()
    app.include_router(feed.router)
    monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
    result = Mock()
    result.mappings.return_value.all.return_value = list(globe_quotes())
    db = Mock(execute=AsyncMock(return_value=result))
    app.dependency_overrides[feed.get_db] = lambda: db
    clock = Mock(spec=datetime)
    cutoff = NOW + timedelta(days=1)
    clock.now.return_value = cutoff - timedelta(seconds=15)
    monkeypatch.setattr(feed, "datetime", clock)
    with TestClient(app) as client:
        path = "/comparisons?kit=1"
        for suffix in ("", "&extended=1", "&awards=1"):
            assert client.get(path + suffix).json() == {"cards": []}
        path += "&extended=1&awards=1"
        response = client.get(path)
        (card,) = response.json()["cards"]
        assert card["measure"] == "golden_globe_wins"
        assert card["expires_at"] == cutoff.isoformat()
        assert response.headers["Cache-Control"].endswith("s-maxage=15")
        clock.now.return_value = cutoff
        assert client.get(path).json() == {"cards": []}


def season_quotes():
    return [
        dict(
            q,
            external_id=f"KXNBAWINS-30{code}",
            category="championship",
            market_type="field",
            resolution_date=datetime(2030, 5, 8, tzinfo=UTC),
            outcome_external_id=f"KXNBAWINS-30{code}-{n}",
            outcome_name=f"{n}+ wins",
            current_probability=p,
        )
        for mid, (code, team) in enumerate(
            [("BOS", "Boston"), ("DAL", "Dallas"), ("DEN", "Denver")], 31
        )
        for n, p, q in zip(
            (45, 50, 55),
            (0.93, 0.52, 0.16),
            quotes(mid, f"Pro Basketball: {team} Total Wins"),
            strict=True,
        )
    ]


def test_season_totals_require_capability_and_respect_earliest_expiry(monkeypatch):
    app = FastAPI()
    app.include_router(feed.router)
    monkeypatch.delenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", raising=False)
    owner = AsyncMock(return_value=False)
    monkeypatch.setattr("app.routes.admin_utils._check_admin_auth", owner)
    rows = season_quotes()
    close = NOW + timedelta(seconds=11)
    rows[0]["expiration_time"] = close
    stamp = NOW - timedelta(minutes=10)
    rows[-1]["last_updated"] = stamp
    result = Mock()
    result.mappings.return_value.all.return_value = rows
    db = Mock(execute=AsyncMock(return_value=result))
    app.dependency_overrides[feed.get_db] = lambda: db
    clock = Mock(spec=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr(feed, "datetime", clock)
    with TestClient(app) as client:
        path = "/comparisons?kit=1&extended=1&seasons=1"
        assert client.get(path).status_code == 403
        db.execute.assert_not_awaited()
        owner.return_value = True
        for suffix in ("&extended=1&awards=1", "&seasons=1"):
            assert client.get("/comparisons?kit=1" + suffix).json() == {"cards": []}
        response = client.get(path)
        assert response.headers["Cache-Control"] == "private, no-store"
        (card,) = response.json()["cards"]
        assert card["oldest_quote"] == stamp.isoformat()
        assert card["expires_at"] == close.isoformat()
        clock.now.return_value = close
        assert client.get(path).json() == {"cards": []}
    rows[0]["resolution_source"] = "venue"
    assert not feed._cards(rows, NOW, include_seasons=True)
