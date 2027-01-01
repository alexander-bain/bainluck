"""The admin page names a failing job in words, never by its function name."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.utils import owner_words as words

APP = Path(__file__).resolve().parents[1] / "app"


def _tracked_labels() -> set[str]:
    """Every literal label handed to ``_tracked_run``: what the worker tile can receive."""
    found: set[str] = set()
    for path in (APP / "tasks").rglob("*.py"):
        source = path.read_text()
        if "_tracked_run(" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            first = node.args[0] if node.args else None
            if name == "_tracked_run" and isinstance(first, ast.Constant):
                found.add(first.value)
    return found


def test_the_labels_are_really_being_read():
    labels = _tracked_labels()
    assert len(labels) > 150
    assert {"poll_kalshi", "poll_odds", "precompute_calibration_main"} <= labels


def test_no_job_reads_as_code():
    for label in _tracked_labels():
        said = words.job_words(label)
        assert said and said[0].isupper(), label
        assert "_" not in said and ":" not in said, label


def test_the_jobs_readers_feel_first_have_words_of_their_own():
    for label in (
        "poll_odds",
        "poll_kalshi",
        "poll_polymarket",
        "espn_sync",
        "statpal_livescores",
        "prediction_market_match",
        "transition_statuses",
        "precompute_calibration_main",
    ):
        assert not words.job_words(label).startswith("A background job ("), label


def test_every_data_check_and_page_test_has_words():
    import importlib

    flow = importlib.import_module("app.tasks.flow_sentinel")
    flows = {
        node.args[0].value
        for node in ast.walk(ast.parse(Path(flow.__file__).read_text()))
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", None) == "FlowResult"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    for name in flows | set(words.FLOW_WORDS):
        assert "_" not in words.flow_words(name)
    for name in words.CHECK_WORDS:
        assert "_" not in words.check_words(name)


@pytest.mark.parametrize("make", [words.job_words, words.check_words, words.flow_words])
@pytest.mark.parametrize("name", ["brand_new_thing", "a:b_c", "", None])
def test_a_name_nobody_has_described_yet_still_has_no_code_in_it(make, name):
    said = make(name)
    assert said and "_" not in said and ":" not in said and "None" not in said


@pytest.mark.parametrize(
    "count, said",
    [
        (None, "has failed"),
        (0, "has failed"),
        (-2, "has failed"),
        (1, "has failed once"),
        (5, "has failed 5 times in a row"),
    ],
)
def test_times_in_a_row(count, said):
    assert words.times_in_a_row(count) == said


@pytest.mark.parametrize(
    "job, said",
    [
        (
            {"consecutive_failures": "7", "incompletes_24h": 3},
            "has failed 7 times in a row",
        ),
        ({"consecutive_failures": 1}, "has failed once"),
        # The latest run was cut off. One failure before it is not the news.
        (
            {
                "consecutive_failures": 1,
                "incompletes_24h": 1,
                "last_verdict": "partial",
            },
            "stopped before it was done last time",
        ),
        (
            {"consecutive_failures": 3, "last_verdict": "partial"},
            "stopped before it was done last time, after failing 3 times",
        ),
        # The latest run failed. A cut-off run before it is not the news.
        (
            {"consecutive_failures": 1, "incompletes_24h": 4, "last_verdict": "failed"},
            "has failed once",
        ),
        (
            {
                "consecutive_failures": 2,
                "last_verdict": "thrown",
                "last_incomplete_at": "2026-01-05T12:00:00+00:00",
            },
            "has failed 2 times since its last good run",
        ),
        # No verdict was saved, and the times still say which came last.
        (
            {
                "consecutive_failures": 1,
                "incompletes_24h": 1,
                "last_failure_at": "2026-01-05T12:00:00+00:00",
                "last_incomplete_at": "2026-01-05T11:00:00+00:00",
            },
            "has failed once",
        ),
        # Cut off often enough to be flagged, and the latest run was good.
        (
            {"incompletes_24h": 6, "last_verdict": "complete"},
            "stopped before it was done 6 times in the last day",
        ),
        (
            {"consecutive_failures": 0, "incompletes_24h": 4},
            "stopped before it was done 4 times in the last day",
        ),
        ({"last_verdict": "partial"}, "stopped before it was done last time"),
        (
            {"last_verdict": "unknown"},
            "ran last time without showing that its work was done",
        ),
        (
            {"health": "critical", "starts_24h": 1},
            "started once in the last day and never finished",
        ),
        (
            {"health": "critical", "starts_24h": 9},
            "started 9 times in the last day and never finished",
        ),
        (
            {"health": "critical", "starts_24h": 9, "incompletes_24h": 9},
            "stopped before it was done 9 times in the last day",
        ),
        ({"health": "critical"}, "keeps failing"),
        ({"health": "degraded"}, "needs a look"),
        ({}, "needs a look"),
        ({"consecutive_failures": "n/a", "incompletes_24h": None}, "needs a look"),
    ],
)
def test_only_a_job_that_failed_is_said_to_fail(job, said):
    assert words.trouble_words(job) == said


@pytest.mark.parametrize(
    "jobs, said",
    [
        ([], None),
        ([{"task": "poll_odds", "health": "healthy"}], None),
        ([{"status": "error"}], "The job records could not be read."),
        ([{"task": "", "status": "error"}], "The job records could not be read."),
        (
            [
                {"task": "poll_odds", "status": "error"},
                {"task": "b", "health": "healthy"},
            ],
            "The record for one job could not be read (Reading sportsbook prices).",
        ),
        (
            [{"task": "a", "status": "error"}, {"task": "b", "status": "error"}],
            "The records for 2 jobs could not be read.",
        ),
    ],
)
def test_records_nobody_could_read_are_counted_in_words(jobs, said):
    assert words.unread_words(jobs) == said
