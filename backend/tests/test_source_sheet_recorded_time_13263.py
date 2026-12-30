"""#13263: every source row on the sheet says when its price is from.

A row whose read time we never kept serves `recorded_at`, the time we stored that
exact number, and still says its read time is unknown.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.aggregation import (
    source_price_read_time,
    source_price_recorded_time,
    stamp_source_reading,
)
from app.utils.source_mark import blended_source_marks, three_way_side_source_mark
from tests.test_source_read_observation_12581 import actual_detail  # noqa: F401

WRITTEN = datetime(2020, 3, 1, 13, 48, tzinfo=timezone.utc)
SEEN = WRITTEN - timedelta(minutes=5)
LATER = WRITTEN + timedelta(minutes=2)


def _z(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _venue(value=0.61, *, sources=None, seen=SEEN, written=WRITTEN, **sides):
    """A venue price worked out from two stored rows, the older last seen at `seen`."""
    rows = {"42": (seen + timedelta(minutes=1)).timestamp(), "43": seen.timestamp()}
    return stamp_source_reading(
        sources, "kalshi", value, now=written, observed_basis=rows, **sides
    )


def _times(mark):
    return {
        row["key"]: (row["observed_at"], row.get("recorded_at"))
        for row in mark["sources"]
    }


def test_each_row_says_when_its_price_is_from_on_both_sides():
    sources = stamp_source_reading(_venue(), "espn", 0.64, now=WRITTEN)
    sources = stamp_source_reading(
        sources, "betting", 0.63, now=WRITTEN, price_read_at=SEEN
    )
    home, away = blended_source_marks(
        SimpleNamespace(win_probability_sources=sources),
        [("kalshi", 0.61), ("espn", 0.64), ("betting", 0.63)],
    )
    for mark in (home, away):
        assert _times(mark) == {
            "kalshi": (None, _z(SEEN)),  # the oldest row behind it, not the write
            "espn": (None, _z(WRITTEN)),
            "betting": (_z(SEEN), None),  # a known read time needs no second one
        }
        assert [row.get("reason") for row in mark["sources"]] == [
            "observation_unknown",
            None,
            "observation_unknown",
        ]


def test_one_source_alone_says_it_too():
    home, _ = blended_source_marks(
        SimpleNamespace(win_probability_sources=_venue()), [("kalshi", 0.61)]
    )
    assert home["state"] == "single"
    assert _times(home) == {"kalshi": (None, _z(SEEN))}


def test_working_the_number_out_again_does_not_make_it_look_newer():
    again = _venue(sources=_venue(), written=WRITTEN + timedelta(hours=6))
    now = WRITTEN + timedelta(days=1)
    assert source_price_recorded_time(again, "kalshi", 0.61, now=now) == SEEN
    assert source_price_read_time(again, "kalshi", 0.61, now=now) is None


@pytest.mark.parametrize(
    "sources,shown,now",
    [
        pytest.param(_venue(), 0.62, LATER, id="the number has changed since"),
        pytest.param(
            _venue(), 0.61, SEEN - timedelta(hours=1), id="a time still to come"
        ),
        pytest.param({"kalshi": 0.61}, 0.61, LATER, id="a bare number"),
        pytest.param({}, 0.61, LATER, id="no entry"),
        pytest.param(None, 0.61, LATER, id="no sources"),
        pytest.param(
            stamp_source_reading({}, "kalshi", 0.61, now=WRITTEN),
            0.61,
            LATER,
            id="a venue price that does not say when its rows were seen",
        ),
        pytest.param(
            {"espn": {"value": 0.61, "updated_at": "not a time"}},
            0.61,
            LATER,
            id="an unreadable time",
        ),
    ],
)
def test_no_time_is_served_that_the_record_does_not_hold(sources, shown, now):
    source = "espn" if sources and "espn" in sources else "kalshi"
    assert source_price_recorded_time(sources, source, shown, now=now) is None


def test_a_time_the_caller_brings_is_never_topped_up_from_the_live_record():
    home, away = blended_source_marks(
        SimpleNamespace(win_probability_sources=_venue()),
        [("kalshi", 0.61)],
        observations={},
    )
    assert _times(home) == _times(away) == {"kalshi": (None, None)}


def test_a_side_price_shares_the_time_only_when_it_was_stored_with_it():
    held = SimpleNamespace(
        win_probability_sources=_venue(0.5, away_value=0.3, draw_value=0.2)
    )
    alone = SimpleNamespace(win_probability_sources=_venue(0.5))
    for side, price in (("away", 0.3), ("draw", 0.2)):
        [row] = three_way_side_source_mark(held, [("kalshi", 0.5)], side=side)[
            "sources"
        ]
        assert (row["probability"], row["recorded_at"]) == (price, _z(SEEN))
        [row] = three_way_side_source_mark(alone, [("kalshi", 0.5)], side=side)[
            "sources"
        ]
        assert row["probability"] is None
        assert "recorded_at" not in row


def test_the_game_page_serves_it(actual_detail):  # noqa: F811
    now = datetime.now(timezone.utc)
    seen = now - timedelta(minutes=4)

    def price(source, value):
        return stamp_source_reading(
            {}, source, value, now=now, observed_basis={"42": seen.timestamp()}
        )

    session = actual_detail.session(
        now, sources=price("polymarket", 0.61), twin_sources=price("kalshi", 0.59)
    )
    session.event.status = "live"
    session.event.commence_time = now - timedelta(hours=1)
    session.event.commence_time_source = "espn"
    body = actual_detail.detail(session)
    for field in ("source_mark", "away_source_mark"):
        assert _times(body[field]) == {
            "kalshi": (None, _z(seen)),
            "polymarket": (None, _z(seen)),
        }
