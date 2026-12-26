"""``window_date`` is the date or season a title states (#16673).

On Dec 25 2026 none of 15,609 stored profiles had one. The model answers in the form
``2026-12-31`` and mostly with the settlement date printed in its prompt, and the check
accepted only text copied out of the title, so every answer was thrown away.
"""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.tasks.enrich_markets import enrich_cu_v2_profiles
from app.utils.cu_frame import sanitize_cu_frame
from tests.test_cu_frame_grounding import (
    _install_writer_fakes,
    _llm_payload,
    _written_profile,
)

SEASON = "Will Ada Vale record 40+ goals in the 2026-27 regular season?"


def written(title, answer=None, settles=None, horizon=None):
    """The frame a writer stores, and what it recorded as refused."""
    drops: dict[str, str] = {}
    frame, reason = sanitize_cu_frame(
        {"measure": "goals", "window_date": answer, "horizon_kind": horizon},
        title=title,
        slot_drops=drops,
        settles_on=date.fromisoformat(settles) if settles else None,
    )
    assert reason is None
    return frame, drops


@pytest.mark.parametrize(
    "title, answer, window",
    [
        ("Will Ada Vale (2004) record 40+ goals in 2026-27?", "2027-04-19", "2026-27"),
        ("Cedar Cove 2028 odds dip to 55% by March 31?", "2027-03-31", "--03-31"),
        ("Cedar Cove visits December 18 - December 25, 2026?", "2026-12-25", "2026-12-25"),
        ("Will Cedar Cove win in December 2026 or in 2026?", "2026-12-15", None),
        ("Will Cedar Cove win in December 2026 or in 2026?", "2027-01-31", None),
        ("Will Cedar Cove win in 2026 or by February 31, 2027?", "2026-12-15", None),
        ("Cedar Cove 2028 odds dip to 55% by March 31?", "0001-01-01", None),
        ("Cedar Cove 2028 odds dip to 55% by March 31?", "9999-12-31", None),
        ("Cedar Cove 2028 odds dip to 55% by March 31?", 20270331, None),
    ],
)
def test_when_a_title_states_several_the_answer_says_which_is_meant(title, answer, window):
    frame, drops = written(title, answer, settles="2027-04-19")
    assert frame["window_date"] == window
    assert drops == ({} if window else {"window_date": "invalid_window_date"})


@pytest.mark.parametrize(
    "title, stored, window",
    [
        ("Will Cedar Cove win by December 5, 2026?", "2026-12-05", "2026-12-05"),
        ("Will Cedar Cove win by December 5, 2026?", "2026-12-06", None),
        ("Will Cedar Cove win by December 5, 2026?", "December 5, 2026", "2026-12-05"),
        ("Will Cedar Cove win by December 31?", "0001-01-01", None),
        ("Will Cedar Cove win by December 31?", "9999-12-31", None),
        # Finer than the title is invented. The title's own words may be coarser.
        ("Cedar Cove rent growth in December 2026", "2026-12-31", None),
        ("Cedar Cove rent growth in December 2026", "2026", "2026"),
        (SEASON, "2027-04-19", None),
        (SEASON, "2026", None),
        ("Will Ada Vale record 100+ goals?", "2027-04-19", None),
    ],
)
def test_a_reader_keeps_a_stored_window_or_refuses_it_and_never_changes_it(title, stored, window):
    frame, drops = written(title, stored)
    assert frame["window_date"] == window
    assert drops == ({} if window else {"window_date": "invalid_window_date"})


@pytest.mark.parametrize(
    "title, settles, window",
    [
        ("Cedar Cove rent growth in December 2026", "2027-01-31", "2026-12"),
        ("Cedar Cove output growth in 2026", "2027-01-28", "2026"),
        ("Will Ada Vale announce a run before 2028?", "2027-12-31", "2028"),
        ("Cedar Cove sales in Q4 2026", "2027-02-20", "2026"),
        ("Will Cedar Cove be in the top 10 December 2026 songs?", "2026-12-31", "2026-12"),
        ("Will Cedar Cove win 10 March 2027 games?", "2027-04-01", "2027-03"),
        ("Will Cedar Cove close by the 31st December 2026?", "2027-01-01", "2026-12-31"),
        ("Cedar Cove ship transits week of December 21?", "2026-12-28", "--12-21"),
        ("Will it snow in Cedar Cove on February 29?", "2028-03-01", "--02-29"),
        (SEASON, "2027-01-12", "2026-27"),
        ("2026-2027 Cedar Cove Player of the Year", "2027-04-10", "2026-27"),
        ("Cedar Cove seats for 2027–28?", "2027-09-01", "2027-28"),
        # A number that only looks like the window: the market settles elsewhere.
        ("Cedar Cove 1911 vs. Bay Lake", "2026-12-27", None),
        ("Will the Cedar Cove index close above 2100?", "2026-12-31", None),
        ("Will Cedar Cove qualify for the 2027-28 Bay Lake League?", "2027-06-01", None),
        ("Will the deal announced on March 3, 2026 close?", "2026-12-31", None),
        # Nothing readable, nothing stated, or more than one and no answer to choose by.
        ("Will Cedar Cove win by February 31, 2027?", "2027-03-01", None),
        ("Will Ada Vale record 100+ goals?", "2027-04-19", None),
        ("Will Cedar Cove raise $2027 million?", "2027-04-19", None),
        ("Cedar Cove seats for 2026-28?", "2027-09-01", None),
        ("Cedar Cove plan 2026-2030", "2027-09-01", None),
        ("Cedar Cove visits December 18 - December 25, 2026?", "2026-12-26", None),
        ("Cedar Cove 2028 odds dip to 55% by March 31?", "2027-03-31", None),
    ],
)
def test_a_title_that_states_one_date_supplies_the_window_itself(title, settles, window):
    assert written(title, settles=settles)[0]["window_date"] == window
    # The settlement date the model echoes changes nothing: the title decides.
    chosen = written(title, answer=settles, settles=settles)[0]["window_date"]
    assert chosen == (window or ("--03-31" if "2028 odds" in title else None))


@pytest.mark.parametrize(
    "title, model, horizon",
    [
        (SEASON, None, "annual"),
        (SEASON, "open_ended", "open_ended"),
        ("Will Cedar Cove sign before the 2026-27 season?", None, None),
        ("Cedar Cove sales in Q4 2026", None, "quarterly"),
        ("Cedar Cove sales in Q4 2026", "annual", "quarterly"),
        ("Will Cedar Cove list by Q4 2026?", "open_ended", "open_ended"),
        ("Cedar Cove output growth in 2026", None, None),
        ("Will Cedar Cove win by December 31, 2026?", None, None),
        ("Will it rain in Cedar Cove on December 31?", None, None),
        ("Cedar Cove rent growth in December 2026", None, None),
    ],
)
def test_the_titles_own_words_settle_the_horizon(title, model, horizon):
    """A blank season would leave it out of every group; an annual Q4 would join full years."""
    assert written(title, settles="2027-01-12", horizon=model)[0]["horizon_kind"] == horizon


@pytest.mark.parametrize(
    "title, settles",
    [
        ("Will Cedar Cove reach $5B by December 5, 2026?", "2026-12-05"),
        ("Will Cedar Cove close before 1 July 2027?", "2027-07-01"),
        ("Will it rain in Cedar Cove on December 24?", "2026-12-24"),
        ("Cedar Cove rent growth in Dec. 2026", "2027-01-31"),
        ("Cedar Cove sales in Q4 2026", "2027-02-20"),
        ("Cedar Cove output growth in 2026", "2027-01-28"),
        ("2026-2027 Cedar Cove Player of the Year", "2027-04-10"),
        (SEASON, "2027-01-12"),
    ],
)
def test_a_stored_frame_reads_back_as_it_was_stored(title, settles):
    """Readers check a stored frame again and have no settlement date to give."""
    frame, _ = written(title, answer=settles, settles=settles)
    assert frame["window_date"]
    drops: dict[str, str] = {}
    assert sanitize_cu_frame(frame, title=title, slot_drops=drops) == (frame, None)
    assert drops == {}


def test_a_frame_stored_before_this_rule_is_not_filled_in_by_a_reader():
    old, _ = written(SEASON)
    assert old["window_date"] is None and old["horizon_kind"] is None


def test_the_title_outranks_a_coarser_answer_taken_from_it():
    title = "Cedar Cove rent growth in December 2026"
    assert written(title, answer="2026", settles="2027-01-31")[0]["window_date"] == "2026-12"


async def test_the_writer_stores_the_season_when_the_model_echoes_the_settlement(monkeypatch):
    session = _install_writer_fakes(
        monkeypatch,
        payload=_llm_payload(
            frame={
                "measure": "goals",
                "comparator": "gte",
                "value": "40",
                "unit": "goals",
                "horizon_kind": None,
                "window_date": "2027-01-12",
            }
        ),
        market_name=SEASON,
        resolution_date=datetime(2027, 1, 12, 15, tzinfo=UTC),
    )
    stats = await enrich_cu_v2_profiles(limit=1)
    profile = _written_profile(session)
    assert profile["frame"]["window_date"] == "2026-27"
    assert profile["frame"]["horizon_kind"] == "annual"
    assert profile["frame_slot_drops"] == {}
    assert (stats["frames_written"], stats["frames_with_window"]) == (1, 1)


@pytest.mark.parametrize(
    "path",
    [
        "app/tasks/enrich_markets.py",
        "scripts/cu_coverage/worker.py",
        "scripts/run_cu_repeatability_13899.py",
    ],
)
def test_every_writer_of_a_profile_gives_the_settlement_date(path):
    """Without it a writer falls back to the model's answer, which was never usable."""
    tree = ast.parse((Path(__file__).parents[1] / path).read_text())
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", None)) == "sanitize_cu_frame"
    ]
    assert calls
    assert all("settles_on" in {k.arg for k in call.keywords} for call in calls)
