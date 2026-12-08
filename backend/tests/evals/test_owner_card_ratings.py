"""Made-up cards and ratings for the owner's scoreboard and agreement."""

import hashlib
import json
import subprocess
from datetime import date
from pathlib import Path

from app.utils.guess_card_quality import Answer, CardScore, SetScore
from app.utils.guess_card_quality_reports import (
    read_set_reports,
    score_log_lines,
    statement_hash,
)
from app.utils.owner_card_ratings import OWNER_CARD_RATINGS_PATH
from scripts.evals.guess_card_quality import render_score
from scripts.evals.guess_cards_report import render_dimensions, render_table
from scripts.evals.owner_card_ratings import (
    TASTE_REASONS,
    agreement_with_owner,
    join_owner_cards,
    load_owner_ratings,
    owner_good,
    ratings_by_hash,
    render_owner_agreement,
)


def test_repository_tracks_one_owner_ratings_file():
    repo = Path(__file__).resolve().parents[3]
    tracked = subprocess.check_output(
        ["git", "-C", str(repo), "ls-files", "--", ":(glob)**/owner_card_ratings.json"],
        text=True,
    ).splitlines()

    assert tracked == ["backend/data/guess/owner_card_ratings.json"]
    assert OWNER_CARD_RATINGS_PATH == repo / tracked[0]


def _statement(index):
    return f"River Otters win the fictional cup {index}"


def _rating(statement, *, verdict="good", topic="Sports", reasons=(), src="hand"):
    return {
        "h": statement_hash(statement),
        "src": src,
        "topic": topic,
        "v": verdict,
        "why": list(reasons),
    }


def _set(size):
    return SetScore(
        day=date(2024, 8, 2),
        rubric_version="guess-card-quality/v2",
        counted_questions=(),
        cards=tuple(
            CardScore(
                str(index), "easy", None, {}, None, card={"prompt": _statement(index)}
            )
            for index in range(size)
        ),
        percent=None,
        pass_rates={"unique_subject": {"yes": size, "answered": size, "percent": 100}},
    )


def test_statement_hash_is_exact_and_joins_only_archived_words(tmp_path):
    assert (
        statement_hash("  RIVER—OTTERS?! 67 ")
        == hashlib.sha256(b"river otters 67").hexdigest()[:16]
    )

    known = _rating("River Otters win!", verdict="meh", reasons=["hard"])
    duplicate = {**known, "src": "rodeo_machine", "why": ["subject"]}
    other = _rating("Owls reach the final")
    rows = [known, duplicate, other]
    file = tmp_path / "owner_card_ratings.json"
    file.write_text(json.dumps({"version": "owner-card-ratings/v1", "rows": rows}))
    ratings = load_owner_ratings(file)

    assert len(ratings) == 2
    assert ratings[known["h"]].reasons == {"hard", "subject"}
    assert join_owner_cards(
        ratings, [("fake-1", "RIVER OTTERS WIN"), ("fake-2", "Otters lose")]
    ) == {known["h"]: ["fake-1"]}


def test_owner_good_is_the_scoreboards_first_line_at_ten_cards():
    rows = [
        _rating(
            _statement(index),
            verdict="good" if index < 7 else "meh",
            topic="Sports" if index < 8 else "Screen and music",
        )
        for index in range(10)
    ]
    ratings = ratings_by_hash(rows)
    assert owner_good((row["h"] for row in rows[:-1]), ratings) is None
    score = _set(10)
    nine = _set(9)
    logs = list(score_log_lines("fictitious max", score, brief_revision="made-up"))
    logs.extend(score_log_lines("fictitious high", nine, brief_revision="made-up"))
    reports = read_set_reports(logs)

    assert all("River Otters" not in line for line in logs)
    assert (
        render_score(score, owner_ratings=ratings).splitlines()[0]
        == "owner good 70.0% (7/10 rated good)"
    )
    assert "owner good" not in render_score(nine, owner_ratings=ratings)
    table = render_table(reports, owner_ratings=ratings)
    assert table.splitlines()[4] == "| owner good | — | 70.0% (7/10 rated good) |"
    assert "| owner good · Sports | — | 87.5% (7/8 rated good) |" in table
    assert "| owner good · Screen and music | — | 0.0% (0/2 rated good) |" in table
    breakdown = render_dimensions(reports, owner_ratings=ratings)
    assert "- owner good · 70.0% (7/10 rated good)" in breakdown
    assert "- owner good · Sports · 87.5% (7/8 rated good)" in breakdown


def test_owner_agreement_counts_good_as_yes_and_only_tapped_reasons_as_no():
    rows = [
        _rating(_statement(0)),
        _rating(_statement(1), verdict="meh", reasons=["subject", "hard"]),
        _rating(_statement(2), verdict="bad", reasons=["boring", "confusing"]),
        _rating(_statement(3), verdict="bad", reasons=["obvious"]),
        _rating(_statement(4)),
    ]
    ratings = ratings_by_hash(rows)
    joined = [row["h"] for row in rows[:-1]]
    answers = {
        row["h"]: {
            key: Answer(
                index == 0 or (index == 1 and key == "can_be_reasoned"),
                "Made-up recorded judgment",
            )
            for key in TASTE_REASONS
        }
        for index, row in enumerate(rows)
    }
    report = agreement_with_owner(answers, ratings=ratings, joined=joined)
    assert set(report) == set(TASTE_REASONS)
    assert all(row.consensus_cards == 2 for row in report.values())
    assert report["familiar_subject"].judge_matches == 2
    assert report["can_be_reasoned"].judge_matches == 1
    assert report["worth_guessing"].judge_matches == 2
    assert report["clear_on_one_read"].judge_matches == 2
    assert (
        "| can_be_reasoned | 2 | 0/1 (0.0%) | 1/1 (100.0%) | No |"
        in render_owner_agreement(report)
    )


def test_owner_agreement_trust_requires_twenty_comparisons_and_ninety_percent():
    rows = [_rating(_statement(index)) for index in range(21)]
    ratings = ratings_by_hash(rows)
    key = "worth_guessing"
    answers = {
        row["h"]: {key: Answer(index >= 2, "Made-up recorded judgment")}
        for index, row in enumerate(rows)
    }
    joined = [row["h"] for row in rows[:20]]
    report = agreement_with_owner(answers, ratings=ratings, joined=joined)
    assert report[key].trusted
    assert (
        "| worth_guessing | 20 | 0/0 (no comparison) | 18/20 (90.0%) | Yes |"
        in render_owner_agreement(report)
    )
    assert not agreement_with_owner(answers, ratings=ratings, joined=joined[:-1])[
        key
    ].trusted
    answers[rows[2]["h"]] = {key: Answer(False, "Made-up recorded judgment")}
    assert not agreement_with_owner(answers, ratings=ratings, joined=joined)[
        key
    ].trusted
