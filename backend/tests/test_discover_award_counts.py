"""Golden Globe wins and Oscar nominations use different integer contracts."""

from datetime import UTC, datetime, timedelta
from itertools import permutations

import pytest

from app.utils.discover_award_counts import build_award_counts

NOW = datetime(2020, 1, 1, tzinfo=UTC)


def field(*, wins=False):
    rows = []
    for i, name in enumerate(["A Star", "A Lake", "A Forest"], 1):
        series = "KXGGCOUNT" if wins else "KXOSCARNOMSCOUNT"
        title = (
            f"How many awards will {name} win at the 77th Golden Globe Awards?"
            if wins
            else f"How many Oscar nominations will {name} get?"
        )
        rows.append(
            {
                "id": i,
                "source": "kalshi",
                "category": "entertainment",
                "status": "open",
                "name": title,
                "external_id": f"{series}-20JAN20FILM{i}",
                "resolution_date": NOW + timedelta(days=40),
                "market_type": "quantity",
                "mutually_exclusive": False,
                "outcomes": [
                    {
                        "name": f"At least {n+1}" if wins else f"Above {n+3}",
                        "id": i * 100 + n,
                        "current_probability": p,
                    }
                    for n, p in enumerate((0.85, 0.75, 0.50, 0.25, 0.05))
                ],
            }
        )
    return rows


def build(rows):
    return build_award_counts(rows, as_of=NOW)


def test_nominations_keep_real_quote_and_discrete_quartiles():
    rows = field()
    (card,) = build(rows)
    assert card["threshold"] == 6
    assert card["axis"] == [0, 6]
    assert card["rows"][0] == {
        "name": "A Forest",
        "market_id": "3",
        "outcome_id": "302",
        "probability": 0.50,
        "low": 4,
        "median": 5,
        "high": 6,
    }
    for row in rows:
        row["outcomes"].reverse()
    for shuffled in permutations(rows):
        assert build(shuffled) == [card]


def test_first_win_and_zero_count_are_observable():
    rows = field(wins=True)
    for row in rows:
        for leg in row["outcomes"]:
            leg["current_probability"] = 0.05
    (card,) = build(rows)
    assert card["measure"] == "golden_globe_wins"
    assert card["edition"] == "77th"
    assert card["threshold"] == 1
    assert card["rows"][0]["outcome_id"] == "300"
    assert card["rows"][0]["high"] == card["rows"][0]["median"] == 0
    assert card["axis"] == [0, 1]


@pytest.mark.parametrize(
    "bad",
    [
        {"mutually_exclusive": True},
        {"category": "sports"},
        {"source": "polymarket"},
        {"market_type": "binary"},
        {"external_id": "KXGGCOUNT-20JAN20FILM1"},
        {"external_id": "KXOSCARNOMSCOUNT-21JAN20FILM1"},
        {"external_id": "KXOSCARNOMSCOUNT-31FEB20FILM1"},
        {"external_id": "KXOSCARNOMSCOUNT-20JAN20FILM2"},
        {"region": "Europe"},
        {"resolved": True},
        {"expiration_time": NOW},
        {"resolution_date": NOW + timedelta(days=41)},
        {"name": "How many Oscar nominations will A Lake get?"},
        {"name": "How many Oscar wins will A Star get?"},
    ],
)
def test_parents_must_be_distinct_live_and_comparable(bad):
    rows = field()
    rows[0].update(bad)
    assert build(rows) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "Above 3"},
        {"name": "At least 5"},
        {"name": "Above 4.5"},
        {"name": "Above 22"},
        {"current_probability": 0.90},
        {"current_probability": None},
        {"current_yes_bid": 0.5, "current_yes_ask": 0.4},
        {"is_winner": False},
        {"last_updated": NOW + timedelta(seconds=1)},
        {"expires_at": NOW},
    ],
)
def test_never_repair_an_invalid_rung(bad):
    rows = field()
    rows[0]["outcomes"][1].update(bad)
    assert build(rows) == []


def test_no_unobserved_quartiles_or_cross_ceremony_joins():
    rows = field()
    rows[0]["outcomes"][0]["current_probability"] = 0.75
    assert build(rows) == []
    rows = field(wins=True)
    rows[1]["name"] = rows[1]["name"].replace("77th", "78th")
    assert build(rows) == []
    rows = field(wins=True)
    rows[2]["outcomes"] = rows[2]["outcomes"][:3]
    assert build(rows) == []


def test_broken_fourth_subject_cannot_shift_the_remaining_counts():
    rows = field()
    extra = field()[0]
    extra.update(
        id=7,
        name="How many Oscar nominations will Another get?",
        external_id="KXOSCARNOMSCOUNT-20JAN20ZZZ",
    )
    extra["outcomes"][1]["current_probability"] = 0.95
    assert build(rows + [extra]) == build(rows)


@pytest.mark.parametrize("wins", [True, False])
def test_late_settlement_never_extends_the_event_window(wins):
    rows = field(wins=wins)
    deadline = datetime(2020, 1, 20, tzinfo=UTC)
    (card,) = build_award_counts(rows, as_of=deadline - timedelta(seconds=1))
    assert card["event_cutoff"] == deadline.isoformat()
    assert build_award_counts(rows, as_of=deadline) == []


def test_two_prices_or_a_gap_cannot_stand_in_for_a_full_ladder():
    rows = field(wins=True)
    rows[0]["outcomes"] = rows[0]["outcomes"][:2]
    rows[0]["outcomes"][1]["current_probability"] = 0.1
    assert build(rows) == []
    rows = field(wins=True)
    del rows[0]["outcomes"][2]
    assert build(rows) == []


def test_same_subject_and_nonoverlapping_thresholds_are_refused():
    rows = field()
    for row in rows:
        row["subject_id"] = "duplicate"
    assert build(rows) == []
    rows = field()
    for i, leg in enumerate(rows[1]["outcomes"]):
        leg["name"] = f"Above {i+9}"
    assert build(rows) == []
