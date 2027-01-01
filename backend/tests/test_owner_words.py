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
        (None, "keeps failing"),
        (0, "keeps failing"),
        (-2, "keeps failing"),
        (1, "has failed once"),
        (5, "has failed 5 times in a row"),
    ],
)
def test_times_in_a_row(count, said):
    assert words.times_in_a_row(count) == said
