"""Invented football quotes. No live season or venue dependency."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import discover_comparisons as feed
from app.utils.discover_football_wins import build_football_wins

NOW = datetime(2030, 12, 20, tzinfo=UTC)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(feed, "datetime", Frozen)


def teams():
    result = []
    for i, (code, city) in enumerate(
        [
            ("LAC", "Los Angeles C"),
            ("LAR", "Los Angeles R"),
            ("NYJ", "New York J"),
            ("NYG", "New York G"),
            ("CAR", "Carolina"),
            ("DAL", "Dallas"),
            ("GB", "Green Bay"),
        ],
        1,
    ):
        ticker = "KXNFLWINS-31" + code
        legs = []
        for n in range(1, 18):
            p = min(1, max(0, 0.4 + 0.05 * i + 0.2 * (10 - n)))
            legs.append(
                {
                    "id": 100 * i + n,
                    "external_id": f"{ticker}-{n}",
                    "name": f"{n}+ wins" if n < 17 else "17 wins",
                    "current_probability": p,
                    "current_yes_bid": max(0, p - 0.01),
                    "current_yes_ask": min(1, p + 0.01),
                    "last_updated": NOW - timedelta(minutes=n),
                }
            )
        result.append(
            {
                "id": i,
                "external_id": ticker,
                "name": f"Pro Football: {city} Total Wins",
                "source": "kalshi",
                "category": "championship",
                "status": "open",
                "market_type": "field",
                "mutually_exclusive": False,
                "expiration_time": None,
                "resolution_date": datetime(2031, 1, 18, tzinfo=UTC),
                "outcomes": legs,
            }
        )
    return result


def test_select_by_ten_and_keep_the_three_real_lines_in_order():
    rows = teams()
    (card,) = build_football_wins(rows, as_of=NOW)
    assert card["thresholds"] == [9, 10, 11]
    assert card["year"] == 2030
    assert [t["market_id"] for t in card["rows"]] == ["7", "6", "5", "4", "3", "2"]
    assert card["oldest_quote"] == (NOW - timedelta(minutes=11)).isoformat()
    for t in card["rows"]:
        legs = rows[int(t["market_id"]) - 1]["outcomes"][8:11]
        assert t["outcome_ids"] == [str(o["id"]) for o in legs]
        assert t["probabilities"] == [o["current_probability"] for o in legs]
    for row in rows:
        row["outcomes"].reverse()
    assert build_football_wins(reversed(rows), as_of=NOW) == [card]
    (four,) = build_football_wins(rows[:4], as_of=NOW)
    assert [(t["city"], t["name"]) for t in four["rows"]] == [
        ("New York", "Giants"),
        ("New York", "Jets"),
        ("Los Angeles", "Rams"),
        ("Los Angeles", "Chargers"),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"external_id": "KXNFLWINS-31LAR"},
        {"name": "Pro Football: Los Angeles Total Wins"},
        {"status": "closed"},
        {"expiration_time": NOW},
        {"settled_at": NOW},
        {"resolution_date": datetime(2031, 1, 19, tzinfo=UTC)},
        {"source": "polymarket"},
        {"external_id": "KXNFLWINS-32LAC"},
        {"mutually_exclusive": True},
        {"category": "awards"},
        {"market_type": "quantity"},
        {"id": 2},
    ],
)
def test_no_mixed_scope_or_duplicate_team(change):
    rows = teams()[:3]
    rows[0].update(change)
    assert not build_football_wins(rows, as_of=NOW)


@pytest.mark.parametrize(
    "change",
    [
        {"current_probability": float("nan")},
        {"current_probability": 0.8},
        {"name": "10 wins"},
        {"external_id": "KXNFLWINS-31LAR-10"},
        {"current_yes_bid": 0.47},
        {"current_yes_ask": 0.4},
        {"current_yes_bid": None},
        {"current_yes_ask": 0.65},
        {"last_updated": NOW - timedelta(days=1)},
        {"last_updated": NOW + timedelta(seconds=1)},
        {"is_winner": False},
        {"expired": True},
        {"resolution_source": "venue"},
        {"id": 109},
        {"id": 210},
    ],
)
def test_do_not_fill_a_bad_or_stale_cell(change):
    rows = teams()[:3]
    rows[0]["outcomes"][9].update(change)
    assert not build_football_wins(rows, as_of=NOW)


def test_whole_ladder_and_uniqueness_even_outside_the_displayed_lines():
    rows = teams()[:3]
    duplicate = deepcopy(rows[0])
    duplicate["id"] = 12
    assert not build_football_wins([duplicate, *rows], as_of=NOW)
    assert not build_football_wins(rows, as_of=datetime(2031, 1, 1, tzinfo=UTC))
    rows[0]["outcomes"][-1]["current_probability"] = 0.02
    assert not build_football_wins(rows, as_of=NOW)
    rows[0]["outcomes"].pop()
    assert not build_football_wins(rows, as_of=NOW)


def test_route_keeps_legacy_shelves_and_expires_at_first_close(monkeypatch):
    rows = teams()[:3]
    close = NOW + timedelta(seconds=13)
    rows[0]["expiration_time"] = close
    quotes = []
    for row in rows:
        for leg in row.pop("outcomes"):
            quotes.append(
                {
                    **row,
                    **{
                        ("outcome_" + k if k in {"id", "name", "external_id"} else k): v
                        for k, v in leg.items()
                    },
                    "is_winner": False,
                    "resolution_source": None,
                }
            )
    result = Mock()
    result.mappings.return_value.all.return_value = quotes
    db = Mock(execute=AsyncMock(return_value=result))
    app = FastAPI()
    app.include_router(feed.router)
    app.dependency_overrides[feed.get_db] = lambda: db
    monkeypatch.delenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", raising=False)
    monkeypatch.setattr(
        "app.routes.admin_utils._check_admin_auth", AsyncMock(return_value=False)
    )
    with TestClient(app) as client:
        path = "/comparisons?kit=1&extended=1&seasons=1&football=1"
        assert client.get(path).status_code == 403
        db.execute.assert_not_awaited()
        monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
        for switch in ("extended", "seasons", "football"):
            assert client.get(path.replace(f"&{switch}=1", "")).json() == {"cards": []}
        response = client.get(path)
        (card,) = response.json()["cards"]
        assert card["kind"] == "football_wins"
        assert card["expires_at"] == close.isoformat()
        assert response.headers["cache-control"].endswith("s-maxage=13")
    quotes[-1]["resolution_source"] = "venue"
    assert not feed._cards(quotes, NOW, include_seasons=True, include_football=True)


def test_quote_deadline_and_new_year_retirement():
    rows = teams()[:3]
    (card,) = build_football_wins(rows, as_of=NOW)
    deadline = NOW + timedelta(days=1, minutes=-11)
    assert card["event_cutoff"] == deadline.isoformat()
    assert not build_football_wins(rows, as_of=deadline)
    jan = datetime(2031, 1, 1, tzinfo=UTC)
    for r in rows:
        for o in r["outcomes"]:
            o["last_updated"] = jan - timedelta(minutes=5)
    (card,) = build_football_wins(rows, as_of=jan - timedelta(seconds=1))
    assert card["event_cutoff"] == jan.isoformat()
    assert not build_football_wins(rows, as_of=jan)


def test_scope_and_subject_must_be_distinct_where_supplied():
    rows = teams()[:3]
    for i, row in enumerate(rows):
        row.update(region="US", subject_id=i + 1)
    assert build_football_wins(rows, as_of=NOW)
    rows[0]["region"] = "CA"
    assert not build_football_wins(rows, as_of=NOW)
    rows[0].update(region="US", subject_id=2)
    assert not build_football_wins(rows, as_of=NOW)
