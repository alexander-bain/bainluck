"""Invented, clock-pinned Discover comparisons. No catalog or app server required."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import permutations, product

import pytest
from app.utils.discover_ladders import build_ladder_cards
from app.utils.discover_podium import build_podium_cards

NOW = datetime(2019, 4, 3, tzinfo=UTC)
END = (NOW + timedelta(days=7)).isoformat()


def field(i, label, quotes, *, ladder=False):
    return {
        "id": i,
        "name": label,
        "source": "mock",
        "status": "open",
        "category": "culture",
        "resolution_date": END,
        "market_type": "quantity" if ladder else "field",
        "mutually_exclusive": not ladder,
        "outcomes": [
            {"id": i * 100 + j, "name": name, "current_probability": price}
            for j, (name, price) in enumerate(quotes)
        ],
    }


def podium(title="Spotify US weekly song #{n}"):
    return [
        field(
            i,
            title.format(n=i),
            zip(
                ["Alta", "Bluff", "Cedar", "Dawn", "Elk"],
                chance,
            ),
        )
        for i, chance in enumerate(
            [
                [0.4, 0.2, 0.2, 0.1, 0.1],
                [0.2, 0.15, 0.35, 0.15, 0.15],
                [0.1, 0.3, 0.15, 0.225, 0.225],
            ],
            1,
        )
    ]


def matrix(rows):
    return build_podium_cards(rows, as_of=NOW)["cards"]


@pytest.mark.parametrize(
    "title",
    [
        "Netflix Top 10 · #{n} movie this week",
        "Billboard Hot 100 #{n} song",
        "AI model leaderboard · #{n} in March",
        "Division finish #{n} in 2019",
        "North Conference #{n} seed",
        "Playoffs: AFC #{n} seed",
        "Box office #{n} for opening weekend",
    ],
)
def test_exact_siblings_and_raw_quotes(title):
    source = podium(title)
    assert matrix(source)[0]["columns"] == [1, 2, 3]
    assert matrix(source)[0]["market_ids"] == ["1", "2", "3"]


def test_identity_order_and_art():
    rows = podium()
    rows[1]["outcomes"][2]["name"] = "  CEDAR "
    rows[0]["outcomes"][1]["image_url"] = "unverified"
    original = deepcopy(rows)
    art = {("mock", "1", "100"): "checked-logo", ("mock", "2", "101"): "wrong"}
    result = build_podium_cards(rows, as_of=NOW, verified_art=art)
    assert original == rows
    contenders = result["cards"][0]["rows"]
    assert [c["name"] for c in contenders] == ["Alta", "Cedar", "Bluff", "Dawn", "Elk"]
    assert contenders[0]["art_key"] == "checked-logo"
    assert contenders[2]["art_key"] is None and "image_url" not in contenders[2]
    assert contenders[1]["probabilities"] == [0.2, 0.35, 0.15]
    assert contenders[1]["expected_rank_given_podium"] == pytest.approx(1.35 / 0.7)
    for row in rows:
        row["outcomes"].reverse()
    assert result == build_podium_cards(reversed(rows), as_of=NOW, verified_art=art)


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Spotify UK weekly song #2"},
        {"name": "Spotify US weekly album #2"},
        {"name": "Spotify US monthly song #2"},
        {"name": "Spotify US weekly song #2 or better"},
        {"name": "Spotify US weekly song #2 and #3"},
        {"source": "other"},
        {"category": "other"},
        {"resolution_date": (NOW + timedelta(days=8)).isoformat()},
        {"entity_type": "album"},
        {"list_id": "another"},
        {"window": "May"},
        {"region": "GB"},
        {"status": "settled"},
        {"settled_at": END},
        {"expiration_time": NOW.isoformat()},
        {"resolution_date": "bad"},
        {"resolution_date": "2019-04-10"},
        {"mutually_exclusive": False},
    ],
)
def test_never_complete_a_matrix_with_an_unrelated_or_closed_field(change):
    rows = podium()
    rows[1].update(change)
    assert not matrix(rows)


def test_only_first_place_can_fall_back_and_ambiguous_slots_never_win():
    rows = podium()
    fallback = [{"source": "mock", "market_id": "1"}]
    for choice in [rows[:1], rows[:2], [*rows, dict(rows[1], id=9)]]:
        assert build_podium_cards(choice, as_of=NOW) == {
            "cards": [],
            "ranked_fallbacks": fallback,
        }
    assert build_podium_cards(rows[1:], as_of=NOW) == {
        "cards": [],
        "ranked_fallbacks": [],
    }
    assert not matrix([*rows, rows[2]])
    rows[1]["outcomes"][0]["name"] = "  cedar "
    assert not matrix(rows)


def test_complete_contenders_only_no_imputation():
    rows = podium()
    rows[2]["outcomes"][4]["status"] = "settled"
    assert len(matrix(rows)[0]["rows"]) == 4
    rows[0]["outcomes"][1]["current_probability"] = None
    assert not matrix(rows)
    rows = podium()
    rows[2]["outcomes"][4]["current_probability"] = 0.99
    assert len(matrix(rows)[0]["rows"]) == 4
    rows[0]["outcomes"][1]["expiration_time"] = NOW.isoformat()
    assert not matrix(rows)


def ladders(
    metric="opening weekend box office",
    names=("Above $10M", "Above $20M", "Above $40M"),
    count=3,
):
    return [
        field(i, f"Subject {i} · {metric}", zip(names, [0.9, 0.6, 0.1]), ladder=True)
        for i in range(1, count + 1)
    ]


def cards(rows):
    return build_ladder_cards(rows, as_of=NOW)


def test_shared_money_axis_bracketed_inverse_and_no_extrapolation():
    rows = ladders()
    rows[2]["outcomes"][1]["name"] = "Above $0.02 billion"
    rows[2]["outcomes"][2]["name"] = "Above $60 million"
    result = cards(rows)
    assert result[0]["unit"] == "USD M"
    assert result[0]["axis"] == pytest.approx([15, 48])
    top = result[0]["rows"][0]
    assert top["median"] == pytest.approx(28)
    assert top["name"] == "Subject 3"
    for row in rows:
        row["outcomes"].reverse()
    assert result == cards(reversed(rows))


@pytest.mark.parametrize(
    "change",
    [
        {"current_probability": 0.91},
        {"current_probability": None},
        {"current_probability": float("nan")},
        {"current_probability": False},
        {"current_probability": -1},
        {"current_probability": 11},
        {"name": "Above $10 million"},
        {"name": "Above 20M"},
        {"name": "$20M+"},
        {"name": "$10M–$20M"},
        {"name": "Below $20M"},
        {"name": "Above 20%"},
        {"status": "resolved"},
        {"expiration_time": "invalid"},
        {"expiration_time": NOW.isoformat()},
        {"is_settled": True},
    ],
)
def test_one_bad_middle_rung_refuses_whole_subject(change):
    rows = ladders()
    rows[0]["outcomes"][1].update(change)
    assert not cards(rows)


@pytest.mark.parametrize(
    "change",
    [
        {"resolution_date": (NOW + timedelta(days=40)).isoformat()},
        {"name": "Subject 3 · domestic opening weekend box office"},
        {"name": "Subject 1 · opening weekend box office"},
        {"region": "CA"},
        {"window": "other week"},
        {"source": "elsewhere"},
        {"mutually_exclusive": True},
        {"status": "closed"},
        {"resolution_date": None},
    ],
)
def test_scope_and_subject_fences(change):
    rows = ladders()
    rows[2].update(change)
    assert not cards(rows)


def test_plateaus_and_missing_support():
    rows = ladders()
    rows[0]["outcomes"][1]["current_probability"] = 0.9
    assert cards(rows)
    rows[0]["outcomes"][2]["current_probability"] = 0.3
    assert not cards(rows)


@pytest.mark.parametrize(
    "measure, suffix",
    [
        ("Netflix views", "M"),
        ("Netflix hours", "M"),
        ("YouTube views", "M"),
        ("Spotify streams", "M"),
        ("album sales", "k"),
        ("win total", " wins"),
        ("temperature", "°F"),
        ("temperature (°C)", "°C"),
    ],
)
def test_one_scale_and_period(measure, suffix):
    names = [f"Above {t}{suffix}" for t in (10, 15, 20)]
    rows = ladders(measure + " in Q3 2019", names)
    assert cards(rows)
    rows[0]["name"] = rows[0]["name"].replace("Q3", "Q4")
    assert not cards(rows)


def test_different_platforms_and_semantic_windows_do_not_pool():
    rows = ladders("Netflix views this week", ["10M+", "12M+", "14M+"])
    assert not cards(rows)
    for row in rows:
        row["name"] = row["name"].replace("this week", "in May 2019")
    rows[0]["name"] = rows[0]["name"].replace("Netflix", "YouTube")
    assert not cards(rows)
    rows[0]["name"] = rows[0]["name"].replace("YouTube", "US Netflix")
    assert not cards(rows)


def test_bounded_peak_bin_is_inclusive_and_unrounded_quotes_do_not_cross():
    rows = ladders("Rotten Tomatoes score", ["Above 59", "70 or higher", "80+"])
    result = cards(rows)[0]
    assert result["axis"] == [0, 100]
    assert result["method"] == "peak_quoted_bin"
    assert result["rows"][0] == {
        "name": "Subject 1",
        "market_id": "1",
        "low": 70,
        "high": 79,
        "band_probability": 0.5,
    }
    rows[0]["outcomes"][1]["current_probability"] = 0.9000001
    assert not cards(rows)
    rows[0]["outcomes"][1].update(name="60+", current_probability=0.8)
    assert not cards(rows)
    rows[0]["outcomes"][1]["name"] = "105+"
    assert not cards(rows)


def test_partition_and_clock():
    groups = cards(ladders(count=13))
    assert all(3 <= len(card["rows"]) <= 6 for card in groups)
    assert len({s["market_id"] for c in groups for s in c["rows"]}) == 13
    with pytest.raises(ValueError):
        build_ladder_cards([], as_of=NOW.replace(tzinfo=None))


@pytest.mark.parametrize(
    "change",
    [
        {"last_updated": (NOW + timedelta(seconds=1)).isoformat()},
        {"current_yes_ask": 0.4, "current_yes_bid": 0.5},
        {"current_yes_ask": float("inf")},
        {"region": "unrelated"},
    ],
)
def test_crossed_book_future_quote_and_inconsistent_leg_scope(change):
    rows = ladders()
    rows[0]["outcomes"][0].update(change)
    assert not cards(rows)


def test_conflicting_identity_metadata_cannot_join_by_label():
    rows = podium()
    rows[0]["outcomes"][0]["artist"] = "Duo"
    rows[1]["outcomes"][1]["entity_id"] = "a-different-entity"
    assert not matrix(rows)
    rows = ladders()
    for row in rows:
        row["subject_id"] = "one-film"
    assert not cards(rows)


def test_explicit_measurement_windows_and_ordinal_time_trap():
    rows = podium()
    for row in rows:
        row.update(window_start=NOW.isoformat(), window_end=END)
    assert matrix(rows)
    rows[1]["window_end"] = (NOW + timedelta(days=1)).isoformat()
    assert not matrix(rows)
    rows = podium()
    for row, ordinal in zip(rows, ["1st", "2nd", "3rd"]):
        row["name"] = f"Spotify {ordinal} week chart"
    assert not matrix(rows)


def test_superlative_slots_are_exact_including_qualifiers():
    rows = podium()
    for row, prefix in zip(rows, ["Best", "Second-best", "Third-best"]):
        row["name"] = f"{prefix} AI lab end of July (test benchmark)"
    assert matrix(rows)
    rows[1]["name"] += " with tools"
    assert not matrix(rows)
    for row, prefix in zip(rows, ["", "2nd ", "3rd "]):
        row["name"] = f"{prefix}largest company end of April"
    assert matrix(rows)


@pytest.mark.parametrize(
    "settlement",
    [{"is_winner": False}, {"is_winner": True}, {"resolution_source": "venue"}],
)
def test_settled_outcome_overrides_open_parent(settlement):
    rows = podium()
    rows[1]["outcomes"][4].update(settlement)
    assert len(matrix(rows)[0]["rows"]) == 4
    rows = ladders()
    rows[1]["outcomes"][0].update(settlement)
    assert not cards(rows)


@pytest.mark.parametrize(
    "title",
    [
        "Which song will top the Spotify US chart in week #{n} of May?",
        "Spotify US song for day #{n} in May",
        "Spotify US chart in round #{n}",
        "Spotify US chart on May {ordinal}",
        "Spotify US chart on the {ordinal} of May",
        "Netflix Top 10 movie for the {ordinal} week",
        "Spotify US week #{n} ranked song",
        "Spotify chart on May {ordinal} ranked track",
        "Netflix day #{n} position in the chart",
        "Division round #{n} finish",
        "Who will finish #{n} or above in the West Division?",
        "Who will finish #{n} or below in the West Division?",
        "Which team will finish #{n}+ in the West Division?",
        "Which team will finish #{n}–5 in the West Division?",
    ],
)
def test_only_exact_finish_positions_share_a_table(title):
    rows = podium()
    for i, row in enumerate(rows):
        row["name"] = title.format(n=i + 1, ordinal=("1st", "2nd", "3rd")[i])
    for order in permutations(rows):
        for directions in product((1, -1), repeat=3):
            trial = [
                dict(row, outcomes=row["outcomes"][::step])
                for row, step in zip(order, directions)
            ]
            assert build_podium_cards(trial, as_of=NOW) == {
                "cards": [],
                "ranked_fallbacks": [],
            }


@pytest.mark.parametrize(
    "measure, suffix",
    [
        ("win total", " wins"),
        ("Spotify streams", " streams"),
        ("YouTube views", " views"),
        ("album sales", " copies"),
    ],
)
def test_integer_thresholds_match_inclusive_and_half_step_prices(measure, suffix):
    rows = ladders(measure + " in 2019", [f"Above {n}{suffix}" for n in (8, 9, 10)])
    for n, leg in enumerate(rows[1]["outcomes"], 9):
        leg["name"] = f"{n}{suffix} or higher"
    for n, leg in enumerate(rows[2]["outcomes"], 8):
        leg["name"] = f"Above {n}.5{suffix}"
    for subject in cards(rows)[0]["rows"]:
        assert [subject[k] for k in ("low", "median", "high")] == pytest.approx(
            [9.5, 10.2, 10.7]
        )
    rows[0]["outcomes"][1]["name"] = f"9{suffix} or higher"
    assert not cards(rows)


def test_an_unparsed_territory_cannot_become_part_of_a_subject():
    rows = ladders("Netflix views in May 2019", ["10M+", "12M+", "14M+"])
    for country, row in zip(("France", "Germany", "Spain"), rows):
        row["name"] = row["name"].replace("Netflix", country + " Netflix")
    assert not cards(rows)
    for row in rows:
        row["name"] = row["name"].replace(" · ", " ")
    assert not cards(rows)


def test_position_first_and_finish_ordinal_still_render():
    assert matrix(podium("#{n} Spotify song in the US this week?"))
    rows = podium()
    for row, place in zip(rows, ["1st", "2nd", "3rd"]):
        row["name"] = f"Who will finish {place} in the North Division?"
    assert matrix(rows)


def test_quoted_multiword_subjects_keep_their_boundary():
    rows = ladders("Netflix views in May 2019", ["10M+", "12M+", "14M+"])
    for i, row in enumerate(rows):
        row["name"] = f'"Sample Movie {i}" Netflix views in May 2019'
    assert cards(rows)
    rows[0]["name"] = rows[0]["name"].replace("Netflix", "France Netflix")
    assert not cards(rows)


def test_same_relative_label_cannot_join_unrelated_deadlines():
    rows = ladders("Netflix views", ["10M+", "12M+", "14M+"])
    for row in rows:
        row["window"] = "this week"
    assert cards(rows)
    for i, row in enumerate(rows):
        row["resolution_date"] = (NOW + timedelta(days=7 + 7 * i)).isoformat()
    assert not cards(rows)


def test_explicit_child_deadlines_must_agree_with_the_parent_in_utc():
    rows = ladders()
    same = END.replace("+00:00", "Z")
    later = (NOW + timedelta(days=8)).isoformat()
    rows[0]["outcomes"][0]["resolution_date"] = same
    assert cards(rows)
    rows[0]["outcomes"][0]["resolution_date"] = later
    assert not cards(rows)
    fields = podium()
    fields[1]["outcomes"][4]["resolution_date"] = later
    assert len(matrix(fields)[0]["rows"]) == 4
    fields[1]["outcomes"][1]["resolution_date"] = later
    assert not matrix(fields)


def test_a_shared_identity_cannot_occupy_two_rank_rows():
    fields = podium()
    for row in fields:
        row["outcomes"][0]["entity_id"] = "shared"
        row["outcomes"][1]["entity_id"] = "shared"
    assert not matrix(fields)


def test_overfull_favorite_never_promotes_runner_up():
    fields = podium()
    for row, quotes in zip(
        fields,
        [
            [0.55, 0.22, 0.11, 0.11, 0.11],
            [0.30, 0.20, 0.20, 0.20, 0.10],
            [0.18, 0.20, 0.22, 0.20, 0.20],
        ],
    ):
        for leg, price in zip(row["outcomes"], quotes):
            leg["current_probability"] = price
    original = deepcopy(fields)
    for order in permutations(fields):
        for signs in product((1, -1), repeat=3):
            sample = [
                dict(r, outcomes=r["outcomes"][::step]) for r, step in zip(order, signs)
            ]
            assert build_podium_cards(sample, as_of=NOW) == {
                "cards": [],
                "ranked_fallbacks": [{"source": "mock", "market_id": "1"}],
            }
            # Control with a complete, coherent first-place field.
            control = deepcopy(sample)
            first = next(r for r in control if r["id"] == 1)
            for leg in first["outcomes"]:
                leg["current_probability"] = [0.50, 0.20, 0.10, 0.10, 0.10][
                    leg["id"] - 100
                ]
            result = matrix(control)[0]["rows"]
            assert len(result) == 5
            assert result[0]["outcome_ids"] == ["100", "200", "300"]
            assert result[0]["probabilities"] == [0.50, 0.30, 0.18]
    assert fields == original


@pytest.mark.parametrize(
    "change",
    [
        {"status": "settled"},
        {"current_probability": None},
        {"is_winner": False},
        {"artist": "unrelated"},
        {"expiration_time": NOW.isoformat()},
        {"resolution_date": (NOW + timedelta(days=8)).isoformat()},
    ],
)
def test_missing_favorite_sibling_returns_standard_first_place(change):
    fields = podium()
    fields[2]["outcomes"][0].update(change)
    assert build_podium_cards(fields, as_of=NOW) == {
        "cards": [],
        "ranked_fallbacks": [{"source": "mock", "market_id": "1"}],
    }


def test_missing_tied_favorite_is_not_a_tiebreak():
    fields = podium()
    for leg, price in zip(fields[0]["outcomes"], [0.3, 0.3, 0.2, 0.1, 0.1]):
        leg["current_probability"] = price
    assert len(matrix(fields)[0]["rows"]) == 5
    fields[1]["outcomes"].pop(0)
    assert not matrix(fields)


def test_stop_at_gap_in_first_place_order_or_fall_back():
    fields = podium()
    for row in fields:
        row["outcomes"].append(
            {"id": row["id"] * 100 + 5, "name": "Firth", "current_probability": 0.02}
        )
    for leg, price in zip(fields[0]["outcomes"], [0.35, 0.25, 0.18, 0.12, 0.08, 0.02]):
        leg["current_probability"] = price
    assert len(matrix(fields)[0]["rows"]) == 6
    fields[1]["outcomes"][4]["status"] = "settled"
    assert [r["probabilities"][0] for r in matrix(fields)[0]["rows"]] == [
        0.35,
        0.25,
        0.18,
        0.12,
    ]
    fields[1]["outcomes"][4]["status"] = "open"
    fields[1]["outcomes"].pop(3)
    assert not matrix(fields)


def test_an_unshowable_field_leader_cannot_be_skipped():
    fields = podium()
    for row in fields:
        row["outcomes"][0]["name"] = "Other"
    assert not matrix(fields)
    fields[0]["outcomes"][0]["status"] = "settled"
    assert len(matrix(fields)[0]["rows"]) == 4


def test_relative_opening_gross_cannot_pool_three_different_weeks():
    rows = ladders("opening weekend box office in the next week")
    assert cards(rows)
    for i, row in enumerate(rows):
        row["resolution_date"] = (NOW + timedelta(days=7 + 7 * i)).isoformat()
    assert not cards(rows)
