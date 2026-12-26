"""Invented score markets. Exercise the feed after its normal ladder checks."""

import time
from datetime import UTC, datetime, timedelta
from itertools import permutations

import pytest

from app.routes.discover_comparisons import _cards


@pytest.fixture
def now(monkeypatch):
    stamp = datetime(2030, 1, 1, tzinfo=UTC).timestamp()
    monkeypatch.setattr(time, "time", lambda: stamp)
    return datetime.fromtimestamp(time.time(), UTC)


def quotes(now):
    for i, title in enumerate(("New Bay", "Old City", "Harbour Road"), 1):
        ticker = "KXRT-DEMO" + str(i)
        for n, price in [(59, 0.91), (79, 0.72), (89, 0.21)]:
            yield dict(
                id=i,
                external_id=ticker,
                name=title + " · Rotten Tomatoes score",
                source="kalshi",
                category="entertainment",
                market_type="quantity",
                mutually_exclusive=False,
                status="open",
                resolution_date=now + timedelta(days=2),
                expiration_time=None,
                outcome_id=i * 100 + n,
                outcome_name=f"Above {n}",
                outcome_external_id=ticker + f"-{n}",
                current_probability=price - i * 0.02,
                current_yes_bid=price - i * 0.02 - 0.01,
                current_yes_ask=price - i * 0.02 + 0.01,
                is_winner=False,
                resolution_source=None,
                last_updated=now - timedelta(hours=i),
            )


def test_exact_prices_follow_market_links_in_every_order(now):
    rows = list(quotes(now))
    rows[0]["last_updated"] = now - timedelta(hours=7)
    (card,) = _cards(rows, now)
    assert card["oldest_quote"] == rows[0]["last_updated"].isoformat()
    lines = card["score_lines"]
    assert [line["minimum"] for line in lines] == [60, 80, 90]
    for line in lines:
        oldest = now - timedelta(hours=7 if line["minimum"] == 60 else 3)
        assert line["oldest_quote"] == oldest.isoformat()
        assert line["expires_at"] == (oldest + timedelta(days=1)).isoformat()
        for subject, p in zip(card["rows"], line["prices"], strict=True):
            src = next(r for r in rows if str(r["outcome_id"]) == p["outcome_id"])
            assert p["market_id"] == subject["market_id"] == str(src["id"])
            assert p["probability"] == src["current_probability"]
            assert src["outcome_name"] == f'Above {line["minimum"]-1}'
    for order in permutations([rows[:3], rows[3:6], rows[6:]]):
        assert _cards([r for group in order for r in reversed(group)], now) == [card]


@pytest.mark.parametrize(
    "bad",
    [
        {"current_yes_bid": None},
        {"current_yes_ask": None},
        {"current_yes_bid": 0.71},
        {"current_yes_ask": 0.89},
        {"last_updated": None},
    ],
)
def test_unusable_quote_removes_only_its_cutoff(now, bad):
    rows = list(quotes(now))
    rows[1].update(bad)
    (card,) = _cards(rows, now)
    assert [x["minimum"] for x in card["score_lines"]] == [60, 90]
    assert len(card["rows"]) == 3


def test_exact_age_close_and_missing_rung(now):
    rows = list(quotes(now))
    rows[1]["last_updated"] = now - timedelta(days=1)
    rows[0]["expiration_time"] = now + timedelta(minutes=4)
    (card,) = _cards(rows, now)
    assert [x["minimum"] for x in card["score_lines"]] == [60, 90]
    assert all(
        x["expires_at"] == rows[0]["expiration_time"].isoformat()
        for x in card["score_lines"]
    )
    rows[1].update(
        outcome_name="Above 75", outcome_external_id="KXRT-DEMO1-75", last_updated=now
    )
    (card,) = _cards(rows, now)
    assert [x["minimum"] for x in card["score_lines"]] == [60, 90]


@pytest.mark.parametrize(
    "bad",
    [
        {"outcome_external_id": "KXRT-DEMO2-79"},
        {"outcome_external_id": "KXRT-DEMO1-80"},
        {"outcome_external_id": None},
        {"outcome_id": 279},
    ],
)
def test_bad_binding_preserves_original_range_only(now, bad):
    rows = list(quotes(now))
    (original,) = _cards(rows, now)
    del original["score_lines"]
    rows[1].update(bad)
    assert _cards(rows, now) == [original]


@pytest.mark.parametrize(
    "bad",
    [
        {"is_winner": True},
        {"resolution_source": "official"},
        {"current_probability": 0.95, "current_yes_ask": 0.96, "current_yes_bid": 0.94},
    ],
)
def test_ineligible_ladder_never_becomes_a_shorter_card(now, bad):
    rows = list(quotes(now))
    rows[1].update(bad)
    assert not _cards(rows, now)
