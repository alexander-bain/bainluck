from datetime import date, timedelta
from pathlib import Path
import json
import pytest
from scripts.cu_nightly_replay import (
    sample,
    read_night,
    evaluate,
    scoreboard,
    adjacent,
    REASONS,
    FACES,
    READS,
    Item,
)


def week():
    return [sample(date(2025, 1, 6) + timedelta(days=i), i) for i in range(7)]


def test_allowlisted_projection():
    allow = json.loads(
        (Path(__file__).parents[2] / "tools/admin/readonly_allowlist.json").read_text()
    )
    assert READS <= {x["name"] for x in allow["addresses"]}
    day = week()[0]
    _, _, audit = read_night(day)
    assert len(REASONS) == len(FACES) == 5
    assert set(audit["roast"]) == set(FACES)
    assert set(audit["down"]) == set(REASONS)
    assert set(audit["door_counts"]) == set("GSE")
    assert audit["return_counts"][1]["day_n"] == 1
    assert set(audit["groupings"]) == {"keep", "kill"}
    assert audit["flagged"]["drop_count"] == 1


def test_later_nights_decide_and_thin_search_abstains():
    report = evaluate(week())
    assert report == evaluate(week())
    assert len(list(scoreboard(report))) == 3
    game = report["scores"]["game"]
    assert game["status"] == "reject" and game["change"] == "Stars"
    assert [(n["higher"], n["lower"]) for n in game["nights"]] == [
        (2, 0),
        (1, 1),
        (2, 0),
    ]
    # A tie on even one later night fails. A consistently helpful proposal passes.
    example = week()
    cards = example[5]["reads"]["guess_admin_quality"]["rows"][0]["layer3"]["per_card"]
    cards[11] = {**cards[14], "card_id": cards[11]["card_id"]}
    assert evaluate(example)["scores"]["game"]["status"] == "keep"
    assert report["scores"]["discover"]["status"] == "reject"
    assert report["scores"]["search"]["status"] == "not enough votes"


def test_no_peeking_at_test_or_pooling_helper_labels():
    records = week()
    scores = evaluate(records)["scores"]
    for day in records:
        day["reads"]["funnel_summary"]["available"] = False
        day["reads"]["ranking_label_flagged"]["selected"]["items"][0]["drop_count"] = (
            50000
        )
        day["reads"]["guess_admin_return_counts"]["rows"][1]["count"] = 50000
    assert evaluate(records)["scores"] == scores
    for g in records[-1]["reads"]["ranking_grades"]["grades"]:
        g["grade"] = "shareable" if g["item_key"].startswith("bundle:") else "neither"
    new = evaluate(records)["scores"]["discover"]
    assert new["change"] == scores["discover"]["change"]
    assert new["status"] == "keep"


def test_sparse_and_missing_are_not_positive_votes():
    data = week()
    for row in data:
        row["reads"]["ranking_grades"]["grades"] = row["reads"]["ranking_grades"][
            "grades"
        ][:2]
        row["reads"]["guess_admin_quality"]["ratings_available"] = False
    assert {v["status"] for v in evaluate(data)["scores"].values()} == {
        "not enough votes"
    }
    data = week()
    data[-1]["reads"]["guess_admin_quality"]["ratings_available"] = False
    assert evaluate(data)["scores"]["game"]["status"] == "not enough votes"


def test_fails_closed_on_duplicates_and_bad_counts():
    records = week()
    with pytest.raises(ValueError):
        evaluate(records[::-1])
    records[5]["reads"]["ranking_grades"]["grades"][0]["item_key"] = records[0][
        "reads"
    ]["ranking_grades"]["grades"][0]["item_key"]
    with pytest.raises(ValueError):
        evaluate(records)
    d = week()[0]
    d["reads"]["guess_admin_quality"]["rows"][0]["layer3"]["per_card"][0][
        "down_too_hard"
    ] = 400
    with pytest.raises(ValueError):
        read_night(d)
    d = week()[0]
    d["reads"]["unapproved"] = {}
    with pytest.raises(ValueError):
        read_night(d)


def test_never_cross_gaps_steps_or_move_twice():
    items = [
        Item(str(i), g, i, t, 1, 0)
        for i, g, t in [
            (1, "A", "a"),
            (3, "A", "b"),
            (4, "A", "a"),
            (5, "B", "b"),
            (6, "B", "a"),
            (7, "B", "b"),
            (8, "B", "b"),
        ]
    ]
    assert [(x.position, y.position) for x, y in adjacent(items, "b")] == [(6, 7)]
