"""Keep all filled positions stable as the mix of open comparisons changes."""

import time
from datetime import UTC, datetime, timedelta

import pytest

from app.routes import discover_comparisons as feed

NOW = datetime(2030, 1, 1, tzinfo=UTC)
CURRENT = dict(
    include_seasons=True, include_football=True, include_college=True, include_awards=True
)


@pytest.fixture(autouse=True)
def freeze_snapshot(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW.timestamp())


def shelf(monkeypatch, sports, *, count=19, **flags):
    # Isolate assembly from the independent pricing and grouping rules.
    def tables(kind, start, size):
        return [
            {
                "kind": kind,
                "source": "kalshi",
                "rows": [{"market_id": str(i), "name": f"Example {i}"}],
                "measure": "revenue" if kind == "shared_ladder" else "wins",
                "period": "q1 2030",
                "event_cutoff": (NOW + timedelta(hours=2)).isoformat(),
            }
            for i in range(start, start + size)
        ]

    def provide(builder, *args):
        monkeypatch.setattr(feed, builder, lambda rows, as_of: tables(*args))

    provide("build_ladder_cards", "shared_ladder", 1, count)
    provide("build_season_totals", "season_total", 21, sports[0])
    provide("build_football_wins", "football_wins", 23, sports[1])
    provide("build_college_wins", "college_wins", 24, sports[2])
    quotes = [
        dict(
            id=i,
            source="kalshi",
            name=f"Example {i}",
            category="test",
            market_type="quantity",
            mutually_exclusive=False,
            status="open",
            resolution_date=NOW + timedelta(days=i),
            expiration_time=None,
            outcome_id=100 + i,
            outcome_name="Example",
            current_probability=0.5,
            current_yes_bid=None,
            current_yes_ask=None,
            is_winner=False,
            resolution_source=None,
            last_updated=NOW,
        )
        for i in range(24, 0, -1)
    ]
    return [
        int(card["rows"][0]["market_id"])
        for card in feed._cards(quotes, NOW, **{**CURRENT, **flags})
    ]


@pytest.mark.parametrize("season", [0, 1, 2])
@pytest.mark.parametrize("football", [0, 1])
@pytest.mark.parametrize("college", [0, 1])
def test_only_vacancies_append_more_tables(monkeypatch, season, football, college):
    mix = (season, football, college)
    expected = list(range(1, 13))
    expected[9:9] = [24][:college]
    expected[6:6] = [23][:football]
    expected[3:3] = [21, 22][:season]
    assert shelf(monkeypatch, mix, count=12) == expected
    assert shelf(monkeypatch, mix) == expected + list(range(13, 17 - sum(mix)))


@pytest.mark.parametrize("missing", CURRENT)
def test_keep_older_client_limits(monkeypatch, missing):
    assert shelf(monkeypatch, (0, 0, 0), **{missing: False}) == list(range(1, 13))


def test_never_fill_from_a_truncated_query():
    assert feed._cards([{}] * (feed._MAX_QUOTES + 1), NOW, **CURRENT) == []
