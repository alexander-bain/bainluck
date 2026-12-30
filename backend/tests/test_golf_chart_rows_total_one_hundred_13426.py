"""#13426: every row of the golf chart adds up to 100, and a finished one ends on
the winner alone.

On production 148 of 165 rows of one finished chart totalled more than 120
percent, and one row of another totalled 947: each golfer's price was printed as
it was read, and only the "Field" line was capped.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.golf_blended_timeline import (
    SnapshotReading,
    build_golf_blended_timeline,
    end_on_the_winner,
    rows_that_total_one,
)

TEE_OFF = datetime(2020, 4, 9, 12, 0, tzinfo=timezone.utc)
NAMES = ["Ada Birch", "Ben Cole", "Cal Dunn", "Dov Ellis", "Eli Frost"]


def chart(rows, *, top, now=None, finished=False, current=None):
    """The real builder over made-up readings: one row an hour from tee-off."""
    ids = {name: i for i, name in enumerate(NAMES, 1)}
    readings = [
        SnapshotReading(
            outcome_id=ids[name],
            captured_at=TEE_OFF + timedelta(hours=hour, minutes=5),
            valid_until=TEE_OFF + timedelta(hours=hour, minutes=50),
            probability=chance,
            yes_bid=None,
            yes_ask=None,
        )
        for hour, row in enumerate(rows)
        for name, chance in row.items()
    ]
    by_id = {i: name for name, i in ids.items()}

    def as_read(snaps, _current_normalized):
        pairs = tuple((by_id[oid], quote[0]) for oid, quote in snaps.items())
        return pairs, 0.0, len(pairs)

    current = current or rows[-1]
    golfers = [
        {"name": n, "probability": current.get(n)} for n in NAMES if n in current
    ]
    return build_golf_blended_timeline(
        "harbor_open",
        [SimpleNamespace(id=1)],
        {"name": "Harbor Open", "_all_golfers": golfers, "market_ids": [1]},
        readings,
        evaluate_bucket=as_read,
        match_key_fn=str,
        top=top,
        hours=24,
        commence_time=TEE_OFF,
        is_live=not finished,
        max_reading_age=timedelta(minutes=30),
        now=now or TEE_OFF + timedelta(hours=len(rows), minutes=10),
        rank_by_peak=finished,
        trim_settled_after=TEE_OFF if finished else None,
    )


def every_row(payload):
    rows = [point["outcomes"] for point in payload["timeline"]]
    assert rows
    for row in rows:
        assert sum(row.values()) == pytest.approx(1.0, abs=0.001), row
        assert all(0.0 <= chance <= 1.0 for chance in row.values()), row
    return rows


def test_named_golfers_over_one_hundred_are_divided_by_their_total():
    payload = chart(
        [{"Ada Birch": 0.60, "Ben Cole": 0.60, "Cal Dunn": 0.30, "Dov Ellis": 0.9}],
        top=3,
    )
    for row in every_row(payload):
        assert row == {
            "Ada Birch": 0.4,
            "Ben Cole": 0.4,
            "Cal Dunn": 0.2,
            "Field": 0.0,
        }


def test_named_golfers_under_one_hundred_keep_their_number_and_field_is_the_rest():
    row = {"Ada Birch": 0.32, "Ben Cole": 0.18, "Cal Dunn": 0.10, "Dov Ellis": 0.90}
    payload = chart([row], top=3)
    last = every_row(payload)[-1]
    # The number on the page, not a share of it; the unnamed golfer's stale 90
    # percent is not what is left.
    assert last == {"Ada Birch": 0.32, "Ben Cole": 0.18, "Cal Dunn": 0.1, "Field": 0.4}
    today = {o["name"]: o["current_probability"] for o in payload["outcomes"]}
    assert today == last


def test_a_small_field_with_no_field_line_totals_one_hundred():
    full = {"Ada Birch": 0.55, "Ben Cole": 0.30, "Cal Dunn": 0.15}
    payload = chart([full], top=10)
    assert every_row(payload)[-1] == full
    assert [o["name"] for o in payload["outcomes"]] == list(full)

    over = every_row(chart([{"Ada Birch": 0.66, "Ben Cole": 0.44}], top=10))[-1]
    assert over == {"Ada Birch": 0.6, "Ben Cole": 0.4}

    # Before everybody has a price, nobody is made more likely than they were.
    partly = chart([{"Ada Birch": 0.10}, full], top=10)
    first = every_row(partly)[0]
    assert first == {"Ada Birch": 0.1, "Field": 0.9}


def test_a_finished_chart_ends_on_the_winner_alone():
    payload = chart(
        [
            {"Ada Birch": 0.40, "Ben Cole": 0.45, "Cal Dunn": 0.35, "Dov Ellis": 0.1},
            {"Ada Birch": 0.80, "Ben Cole": 0.45, "Cal Dunn": 0.05, "Dov Ellis": 0.1},
            # Won. The others still hold what they were worth before the finish.
            {"Ada Birch": 0.995, "Ben Cole": 0.47, "Cal Dunn": 0.05, "Dov Ellis": 0.2},
            {"Ada Birch": 0.996, "Ben Cole": 0.47, "Cal Dunn": 0.05, "Dov Ellis": 0.2},
        ],
        top=3,
        finished=True,
        current={"Ada Birch": 1.0, "Ben Cole": 0.0, "Cal Dunn": 0.0, "Dov Ellis": 0.0},
    )
    rows = every_row(payload)
    assert rows[-1] == {
        "Ada Birch": 1.0,
        "Ben Cole": 0.0,
        "Cal Dunn": 0.0,
        "Field": 0.0,
    }
    # One such row: the flat stretch after the win is still cut.
    assert [r["Ada Birch"] for r in rows if r["Ada Birch"] >= 0.99] == [1.0]
    # Before it the rows are divided, not emptied.
    assert rows[0]["Ben Cole"] == pytest.approx(0.375)
    today = {o["name"]: o["current_probability"] for o in payload["outcomes"]}
    assert today["Field"] == 0.0


def test_a_live_winner_keeps_the_number_on_the_page():
    """Still being played: the leader at 99.5% is not divided by stale losers."""
    payload = chart(
        [{"Ada Birch": 0.995, "Ben Cole": 0.30, "Cal Dunn": 0.05, "Dov Ellis": 0.1}],
        top=3,
    )
    last = every_row(payload)[-1]
    assert last["Ada Birch"] == 0.995
    assert last["Ben Cole"] == pytest.approx(0.005 * 0.30 / 0.35, abs=1e-6)


def test_one_odd_reading_in_the_middle_does_not_empty_its_row():
    stamps = itertools.count()
    row = lambda **named: (str(next(stamps)), named, True)
    odd = rows_that_total_one(
        [row(a=0.4, b=0.5), row(a=0.99, b=0.5), row(a=0.4, b=0.5)]
    )
    assert odd[1]["outcomes"]["b"] == pytest.approx(0.5 / 1.49, abs=1e-6)
    assert odd[2]["outcomes"] == {"a": 0.4, "b": 0.5, "Field": 0.1}


def test_a_chart_with_no_winner_is_not_given_one():
    for outcomes in ({"a": 0.6, "b": 0.3, "Field": 0.1}, {"a": 0.0, "Field": 1.0}):
        assert end_on_the_winner([{"timestamp": "t", "outcomes": outcomes}]) == [
            {"timestamp": "t", "outcomes": outcomes}
        ]
    assert end_on_the_winner([]) == [] and rows_that_total_one([]) == []
