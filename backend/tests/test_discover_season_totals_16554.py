"""Invented odds. Each threshold identifies its own venue contract."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from app.utils import discover_season_totals
from app.utils.discover_season_totals import build_season_totals

NOW = datetime(2030, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def season_clock(monkeypatch):
    """Keep the module clock inside the invented season, even after it ends."""

    class SeasonClock(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return NOW.replace(tzinfo=None)
            return NOW.astimezone(tz)

    monkeypatch.setattr(discover_season_totals, "datetime", SeasonClock)


def teams(hockey=False):
    names = (
        (("BOS", "Bruins"), ("DAL", "Stars"), ("TOR", "Maple Leafs"))
        if hockey
        else (("BOS", "Boston"), ("DAL", "Dallas"), ("TOR", "Toronto"))
    )
    rows = []
    for i, (code, name) in enumerate(names):
        ticker = ("KXNHLSEASONPTS" if hockey else "KXNBAWINS") + "-30" + code
        unit = "points" if hockey else "wins"
        title = (
            f"NHL: {code} {name} Total Points"
            if hockey
            else f"Pro Basketball: {name} Total Wins"
        )
        start = 90 if hockey else 40
        rows.append(
            {
                "id": ticker,
                "external_id": ticker,
                "name": title,
                "source": "kalshi",
                "market_type": "field",
                "category": "championship",
                "mutually_exclusive": False,
                "status": "open",
                "resolution_date": "2030-05-08T14:00:00Z",
                "outcomes": [
                    {
                        "id": f"{ticker}/{n}",
                        "external_id": f"{ticker}-{n}",
                        "name": f"{n}+ {unit}",
                        "current_probability": p,
                        "last_updated": NOW,
                    }
                    for n, p in zip(
                        range(start, start + 20, 5),
                        (0.95, 0.8, [0.37, 0.62, 0.41][i], 0.1),
                        strict=True,
                    )
                ],
            }
        )
    return rows


def test_separate_sports_exact_integer_bands_direct_threshold_and_stable_order():
    rows = teams() + teams(True)
    before = deepcopy(rows)
    original = build_season_totals(rows, as_of=NOW)
    basketball, hockey = sorted(original, key=lambda c: c["measure"])
    assert rows == before
    for r in rows:
        r["outcomes"].reverse()
    assert original == build_season_totals(reversed(rows), as_of=NOW)
    assert basketball["measure"] == "nba_wins"
    assert hockey["measure"] == "nhl_points"
    for card, offset in [(basketball, 0), (hockey, 50)]:
        assert card["axis"] == [40 + offset, 60 + offset]
        assert card["threshold"] == 50 + offset
        assert [r["probability"] for r in card["rows"]] == [0.62, 0.41, 0.37]
        first, _, last = card["rows"]
        assert first["low"] == 50 + offset
        assert first["band_probability"] == 0.52
        assert (last["low"], last["high"]) == (45 + offset, 49 + offset)
        assert last["band_probability"] == 0.43
        assert last["outcome_id"] == last["band_outcome_ids"][1]
    assert basketball["rows"][2]["band_outcome_ids"] == [
        "KXNBAWINS-30BOS/45",
        "KXNBAWINS-30BOS/50",
    ]
    assert hockey["rows"][0]["name"] == "Stars"
    assert not build_season_totals(rows, as_of=datetime(2030, 4, 1, tzinfo=UTC))


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Pro Basketball: Dallas Total Wins"},
        {"source": "polymarket"},
        {"external_id": "KXNBAWINS-30DAL"},
        {"external_id": "KXNBAWINS-29BOS"},
        {"external_id": "OTHER-30BOS"},
        {"status": "closed"},
        {"region": "east"},
        {"resolution_date": "2030-05-08T14:00:01Z"},
        {"market_type": "quantity"},
        {"expiration_time": NOW},
        {"category": "another"},
        {"mutually_exclusive": True},
    ],
)
def test_no_mixed_fields_or_seasons(change):
    rows = teams()
    rows[0].update(change)
    assert not build_season_totals(rows, as_of=NOW)


@pytest.mark.parametrize(
    "change",
    [
        {"name": "45+ wins"},
        {"name": "90+ wins"},
        {"name": "Above 90"},
        {"external_id": "KXNHLSEASONPTS-30DAL-90"},
        {"external_id": None},
        {"resolution_source": "venue"},
        {"expiration_time": NOW},
        {"current_yes_bid": 0.7, "current_yes_ask": 0.5},
        {"current_probability": None},
        {"current_probability": 0.79},
        {"current_probability": True},
        {"current_probability": float("nan")},
    ],
)
def test_reject_bad_leg_even_outside_peak(change):
    rows = teams(True)
    rows[0]["outcomes"][0].update(change)
    assert not build_season_totals(rows, as_of=NOW)


@pytest.mark.parametrize(
    "prices",
    [
        (0.95, 0.65, 0.35, 0.05),  # Equal peaks, even if binary floats differ.
        (0.6, 0.46, 0.35, 0.06),  # Unobserved lower tail.
        (0.95, 0.81, 0.6, 0.37),  # Unobserved upper tail.
    ],
)
def test_no_single_proven_peak(prices):
    rows = teams()
    for leg, p in zip(rows[0]["outcomes"], prices, strict=True):
        leg["current_probability"] = p
    assert not build_season_totals(rows, as_of=NOW)


def test_no_duplicates_or_gaps():
    rows = teams()
    assert not build_season_totals(rows + [dict(rows[0], id="duplicate")], as_of=NOW)
    legs = rows[0]["outcomes"]
    legs.append(dict(legs[0], id="duplicate"))
    assert not build_season_totals(rows, as_of=NOW)
    legs.pop()
    legs.pop(1)
    assert not build_season_totals(rows, as_of=NOW)
    rows = teams()
    rows[0]["outcomes"] = rows[0]["outcomes"][:2]
    assert not build_season_totals(rows, as_of=NOW)


def test_expire_at_oldest_used_quote_and_never_price_through_a_stale_boundary():
    rows = teams()
    legs = rows[0]["outcomes"]
    legs[1]["last_updated"] = NOW - timedelta(hours=23)
    (card,) = build_season_totals(rows, as_of=NOW)
    assert card["event_cutoff"] == (NOW + timedelta(hours=1)).isoformat()
    assert not build_season_totals(rows, as_of=NOW + timedelta(hours=1))
    legs[1]["last_updated"] = NOW
    legs[2]["last_updated"] = NOW - timedelta(days=1)
    assert not build_season_totals(rows, as_of=NOW)
    legs[2]["last_updated"] = None
    assert not build_season_totals(rows, as_of=NOW)


def test_unused_tail_can_only_be_ignored_when_bounded_below_peak():
    rows = teams()
    legs = rows[0]["outcomes"]
    legs[-1]["last_updated"] = NOW - timedelta(days=10)
    (card,) = build_season_totals(rows, as_of=NOW)
    assert card["oldest_quote"] == NOW.isoformat()
    assert card["rows"][-1]["band_probability"] == 0.43
    legs[2]["current_probability"] = 0.48
    assert not build_season_totals(rows, as_of=NOW)


def test_retire_before_late_settlement_even_on_recent_prices():
    rows = teams(True)
    cutoff = datetime(2030, 4, 1, tzinfo=UTC)
    for row in rows:
        for leg in row["outcomes"]:
            leg["last_updated"] = cutoff - timedelta(minutes=15)
    (card,) = build_season_totals(rows, as_of=cutoff - timedelta(seconds=1))
    assert card["event_cutoff"] == cutoff.isoformat()
    assert not build_season_totals(rows, as_of=cutoff)
