"""Invented college win quotes. Check the two displayed lines and both tails."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import permutations
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import discover_comparisons as feed
from app.utils.discover_college_wins import build_college_wins

NOW = datetime(2030, 12, 15, tzinfo=UTC)
END = datetime(2031, 3, 21, tzinfo=UTC)


def markets():
    rows = []
    for i, (code, school, p24, p27) in enumerate(
        [
            ("ARK", "Arkansas", 0.48, 0.14),
            ("ARIZ", "Arizona", 0.58, 0.16),
            ("UVA", "Virginia", 0.58, 0.28),
        ],
        1,
    ):
        ticker = "KXNCAAMBWINS-30" + code
        legs = []
        for n, p in zip(
            (15, 18, 21, 24, 27), (0.96, 0.85, 0.71, p24, p27), strict=True
        ):
            legs.append(
                {
                    "name": f"{n}+ wins",
                    "id": 100 * i + n,
                    "external_id": f"{ticker}-{n}",
                    "current_probability": p,
                    "current_yes_bid": p - 0.02,
                    "current_yes_ask": p + 0.02,
                    "last_updated": NOW - timedelta(minutes=i),
                }
            )
        rows.append(
            {
                "name": f"College Basketball (M): {school} Regular Season Wins",
                "id": i,
                "external_id": ticker,
                "category": "championship",
                "market_type": "field",
                "source": "kalshi",
                "status": "open",
                "mutually_exclusive": False,
                "expiration_time": None,
                "resolution_date": END,
                "outcomes": legs,
            }
        )
    return rows


def test_preserves_both_prices_and_identities_under_reordering():
    rows = markets()
    for row in rows:
        row["outcomes"].reverse()
    original = deepcopy(rows)
    for order in permutations(rows):
        (card,) = build_college_wins(order, as_of=NOW)
        assert card["thresholds"] == [24, 27]
        assert card["year"] == 2030
        assert [
            (r["name"], r["market_id"], r["outcome_ids"], r["probabilities"])
            for r in card["rows"]
        ] == [
            ("Virginia", "3", ["324", "327"], [0.58, 0.28]),
            ("Arizona", "2", ["224", "227"], [0.58, 0.16]),
            ("Arkansas", "1", ["124", "127"], [0.48, 0.14]),
        ]
    assert rows == original


@pytest.mark.parametrize(
    "change",
    [
        {"status": "closed"},
        {"settled_at": NOW},
        {"expiration_time": NOW},
        {"category": "entertainment"},
        {"resolution_date": END + timedelta(seconds=1)},
        {"region": "US"},
        {"mutually_exclusive": True},
        {"source": "polymarket"},
        {"market_type": "quantity"},
        {"external_id": "KXNCAAMBWINS-31ARK"},
        {"external_id": "KXNCAAMBWINS-30ARIZ"},
        {"external_id": "KXNCAAWBWINS-30ARK"},
        {"name": "College Basketball (M): Arkansas State Regular Season Wins"},
        {"name": "College Basketball (W): Arkansas Regular Season Wins"},
        {"id": 2},
    ],
)
def test_never_substitute_another_school_or_season(change):
    rows = markets()
    rows[0].update(change)
    assert not build_college_wins(rows, as_of=NOW)


@pytest.mark.parametrize(
    "change",
    [
        {"current_probability": float("nan")},
        {"current_probability": 0.61},
        {"current_yes_bid": 0.49},
        {"current_yes_ask": None},
        {"current_yes_bid": 0.36},
        {"last_updated": NOW - timedelta(days=1)},
        {"last_updated": NOW + timedelta(seconds=1)},
        {"is_winner": False},
        {"resolution_source": "recorded"},
        {"expired": True},
        {"external_id": "KXNCAAMBWINS-30ARIZ-24"},
        {"id": 224},
        {"id": 115},
        {"name": "24 wins"},
    ],
)
def test_no_repaired_or_imputed_prices(change):
    rows = markets()
    rows[0]["outcomes"][3].update(change)
    assert not build_college_wins(rows, as_of=NOW)


def test_check_hidden_lines_and_distinct_subjects():
    rows = markets()
    legs = rows[0]["outcomes"]
    legs.append(
        dict(
            legs[-1],
            name="30+ wins",
            id=130,
            external_id="KXNCAAMBWINS-30ARK-30",
            current_probability=0.08,
            current_yes_bid=0.07,
            current_yes_ask=0.09,
        )
    )
    assert build_college_wins(rows, as_of=NOW)
    legs[-1].update(
        current_probability=0.15, current_yes_bid=0.14, current_yes_ask=0.16
    )
    assert not build_college_wins(rows, as_of=NOW)
    legs.pop()
    legs[0]["current_probability"] = 0.8
    assert not build_college_wins(rows, as_of=NOW)
    legs.pop(0)
    assert not build_college_wins(rows, as_of=NOW)
    rows = markets()
    assert not build_college_wins([*rows, dict(rows[0], id=10)], as_of=NOW)
    rows[0]["subject_id"] = rows[1]["subject_id"] = 4
    assert not build_college_wins(rows, as_of=NOW)


def test_end_of_freshness_and_season():
    rows = markets()
    (card,) = build_college_wins(rows, as_of=NOW)
    expires = NOW + timedelta(days=1, minutes=-3)
    assert card["event_cutoff"] == expires.isoformat()
    assert not build_college_wins(rows, as_of=expires)
    march = datetime(2031, 3, 1, tzinfo=UTC)
    for row in rows:
        for leg in row["outcomes"]:
            leg["last_updated"] = march - timedelta(minutes=1)
    (card,) = build_college_wins(rows, as_of=march - timedelta(seconds=1))
    assert card["event_cutoff"] == march.isoformat()
    assert not build_college_wins(rows, as_of=march)


def test_only_requested_on_capable_shelves_and_first_close_wins(monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(feed, "datetime", Frozen)
    rows = markets()
    close = NOW + timedelta(seconds=17)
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
        path = "/comparisons?kit=1&extended=1&seasons=1&college=1"
        assert client.get(path).status_code == 403
        db.execute.assert_not_awaited()
        monkeypatch.setenv("NEXT_PUBLIC_DISCOVER_COMPARISONS", "1")
        for flag in ("kit", "extended", "seasons", "college"):
            assert client.get(path.replace(flag + "=1", flag + "=0")).json() == {
                "cards": []
            }
        response = client.get(path)
        (card,) = response.json()["cards"]
        assert card["kind"] == "college_wins"
        assert card["expires_at"] == close.isoformat()
        assert response.headers["cache-control"].endswith("s-maxage=17")
        quotes[-1]["resolution_source"] = "settled"
        assert client.get(path).json() == {"cards": []}
