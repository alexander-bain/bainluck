"""``window_date`` is the date or season a title states (#16673).

On Dec 25 2026 none of 15,609 stored profiles had one. The model answers in the form
``2026-12-31`` and mostly with the settlement date printed in its prompt, and the check
accepted only text copied out of the title, so every answer was thrown away.

Markets are compared by this window, so it is the period the title states, exactly, or
nothing: a coarser one puts different periods in one table.
"""

from __future__ import annotations

import ast
import copy
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.tasks import enrich_markets
from app.tasks.enrich_markets import enrich_cu_v2_profiles
from app.utils.cu_frame import sanitize_cu_frame
from tests.test_cu_frame_grounding import (
    _install_writer_fakes,
    _llm_payload,
    _written_profile,
)

SEASON = "Will Ada Vale record 40+ goals in the 2026-27 regular season?"
QUALIFY = "Will Cedar Cove qualify for the 2027-28 Bay Lake League?"
ANNOUNCED = "Will the deal announced on March 3, 2026 close?"
EITHER = "Will Cedar Cove win in December 2026 or in 2026?"
NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    """The writer reads the clock. Nothing else here does, and no date below is compared to it."""

    class Meta(type(datetime)):
        def __instancecheck__(cls, value):
            return isinstance(value, datetime)

    class Fixed(datetime, metaclass=Meta):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(enrich_markets, "datetime", Fixed)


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
    "title, settles, window",
    [
        ("Cedar Cove rent growth in December 2026", "2027-01-31", "2026-12"),
        ("Cedar Cove output growth in 2026", "2027-01-28", "2026"),
        ("Will Ada Vale announce a run before 2028?", "2027-12-31", "2028"),
        ("Will Cedar Cove close by the 31st December 2026?", "2027-01-01", "2026-12-31"),
        ("Cedar Cove wins in the month ending 5 March 2032", "2032-03-05", "2032-03-05"),
        ("Cedar Cove wins in the month ending March 19, 2032", "2032-03-19", "2032-03-19"),
        ("Cedar Cove ship transits week of December 21?", "2026-12-28", "--12-21"),
        ("Will it snow in Cedar Cove on February 29?", "2028-03-01", "--02-29"),
        (SEASON, "2027-01-12", "2026-27"),
        ("2026-2027 Cedar Cove Player of the Year", "2027-04-10", "2026-27"),
        ("Cedar Cove seats for 2027–28?", "2027-09-01", "2027-28"),
        ("Cedar Cove wins in the 2032/33 season", "2033-05-20", "2032-33"),
        ("Cedar Cove wins in the 2032/2033 season", "2033-05-20", "2032-33"),
        ("Cedar Cove snow in winter 2026-27", "2027-03-31", "2026-27"),
        ("Cedar Cove 2027 Season Winner", "2027-11-02", "2027"),
        ("Will Cedar Cove fail by end of 2026?", "2026-12-31", "2026"),
        # 40 cannot be a day, so it is a count and the month stands.
        ("Will Cedar Cove sell 40 March 2027 tickets?", "2027-04-01", "2027-03"),
        # One of two is the window: the market settles around that one only.
        ("Will Ada Vale (2004) record 40+ goals in 2026-27?", "2027-04-19", "2026-27"),
        ("Cedar Cove 2028 odds dip to 55% by March 31?", "2027-04-19", "--03-31"),
        # A number that only looks like the window: the market settles elsewhere.
        ("Cedar Cove 1911 vs. Bay Lake", "2026-12-27", None),
        ("Will the Cedar Cove index close above 2100?", "2026-12-31", None),
        (QUALIFY, "2027-06-01", None),
        (ANNOUNCED, "2026-12-31", None),
        # Nothing stated, or nothing readable.
        ("Will Ada Vale record 100+ goals?", "2027-04-19", None),
        ("Will Cedar Cove raise $2027 million?", "2027-04-19", None),
        ("Will Cedar Cove win by February 31, 2027?", "2027-03-01", None),
        ("Will Cedar Cove win in 2026 or by February 31, 2027?", "2026-12-15", None),
        ("Cedar Cove seats for 2026-28?", "2027-09-01", None),
        ("Cedar Cove seats for 2032/35?", "2033-09-01", None),
        ("Cedar Cove plan 2026-2030", "2027-09-01", None),
    ],
)
@pytest.mark.parametrize("answer", [None, "the settlement date", "0001-01-01", "2026", 20270331])
def test_the_title_and_the_settlement_date_supply_the_window(title, settles, window, answer):
    """Whatever the model answered: its usual echo of the settlement date, or nonsense."""
    answer = settles if answer == "the settlement date" else answer
    frame, drops = written(title, answer, settles)
    assert frame["window_date"] == window
    assert drops == ({"window_date": "invalid_window_date"} if answer and not window else {})


@pytest.mark.parametrize(
    "title, settles",
    [
        # A part of a year or of a month is not that year or that month.
        ("Cedar Cove sales in Q4 2026", "2027-02-20"),
        ("Cedar Cove sales in 2026 Q4", "2027-02-20"),
        ("Cedar Cove sales in the fourth quarter of 2026", "2027-02-20"),
        ("Cedar Cove sales in H2 2027", "2028-01-20"),
        ("Cedar Cove sales in the second half of 2027", "2028-01-20"),
        ("Cedar Cove headcount in fiscal 2027", "2027-09-30"),
        ("Cedar Cove headcount in FY 2027", "2027-09-30"),
        ("Cedar Cove applicant count in Fall 2027", "2027-12-01"),
        ("Will Cedar Cove open in early 2027?", "2027-04-01"),
        ("Will Cedar Cove open by mid-March 2027?", "2027-03-20"),
        ("Will Cedar Cove open in late March 2027?", "2027-03-31"),
        # A span is not its last day, month or year.
        ("Cedar Cove rain in May–June 2027", "2027-07-02"),
        ("Cedar Cove rain between March and June 2027", "2027-07-02"),
        ("Cedar Cove visits during 1-30 March 2032?", "2032-03-30"),
        ("Cedar Cove visits during 2-31 March 2032?", "2032-03-31"),
        ("Cedar Cove visits during 2–31 March 2032?", "2032-03-31"),
        ("Cedar Cove visits during 2—31 March 2032?", "2032-03-31"),
        ("Cedar Cove visits from 2 to 31 March 2032?", "2032-03-31"),
        ("Cedar Cove visits during March 1-30, 2032?", "2032-03-30"),
        ("Cedar Cove visits during March 2–31, 2032?", "2032-03-31"),
        ("Cedar Cove visits December 18 - December 25, 2026?", "2026-12-26"),
        ("Cedar Cove visits from March 5 to March 19, 2032?", "2032-03-19"),
        ("Will Cedar Cove shrink between 2025 and 2035?", "2035-12-31"),
        ("Cedar Cove wins in 2032 – 33", "2033-05-20"),
        ("Cedar Cove wins in 2032 - 2033", "2033-05-20"),
        ("Cedar Cove close on 2026/12/31", "2026-12-31"),
        ("Cedar Cove rent growth in 12/2027", "2028-01-10"),
        # A number before a month may be its day or a count, and nothing says which.
        ("Will Cedar Cove be in the top 10 December 2026 songs?", "2026-12-31"),
        ("Will Cedar Cove win 10 March 2027 games?", "2027-04-01"),
    ],
)
@pytest.mark.parametrize("answer", [None, "the settlement date", "the title's year"])
def test_a_period_with_no_stored_form_is_left_out_not_made_coarser(title, settles, answer):
    answer = {"the settlement date": settles, "the title's year": settles[:4]}.get(answer)
    assert written(title, answer, settles)[0]["window_date"] is None


DIFFERENT_PERIODS = [
    (
        ("in the month ending 5 March 2032", "2032-03-05"),
        ("in the month ending 19 March 2032", "2032-03-19"),
    ),
    (
        ("in the month ending March 5, 2032", "2032-03-05"),
        ("in the month ending March 19, 2032", "2032-03-19"),
    ),
    (("by 5 March 2032", "2032-03-05"), ("in March 2032", "2032-03-31")),
    (("in 2032", "2032-12-20"), ("in the 2032/33 season", "2033-05-20")),
    (("in 2032", "2032-12-20"), ("in the 2032–33 season", "2033-05-20")),
    (("in 2032", "2032-12-20"), ("in the 2032 – 33 season", "2033-05-20")),
    (("in Q1 2027", "2027-04-20"), ("in Q2 2027", "2027-07-20")),
    (("in Q4 2027", "2028-01-20"), ("in 2027", "2028-01-20")),
    (("in fiscal 2027", "2027-09-30"), ("in 2027", "2027-12-31")),
    (("in H1 2027", "2027-07-20"), ("in H2 2027", "2028-01-20")),
    (("in May–June 2027", "2027-07-02"), ("in June 2027", "2027-07-02")),
    (("in early March 2027", "2027-03-12"), ("in March 2027", "2027-03-31")),
    (
        ("from March 5 to March 19, 2032", "2032-03-19"),
        ("from March 12 to March 19, 2032", "2032-03-19"),
    ),
    (("during 1-30 March 2032", "2032-03-30"), ("during March 2032", "2032-03-31")),
    (("during 2-31 March 2032", "2032-03-31"), ("during March 2032", "2032-03-31")),
    (("during 1-30 March 2032", "2032-03-30"), ("during 2-31 March 2032", "2032-03-31")),
    (("during 2–31 March 2032", "2032-03-31"), ("during March 2032", "2032-03-31")),
]


@pytest.mark.parametrize("one, other", DIFFERENT_PERIODS)
@pytest.mark.parametrize("answer", [None, "the settlement date", "the other's settlement date"])
def test_two_different_periods_never_get_the_same_window(one, other, answer):
    """Found in review: a reader builds one table out of markets that share a window."""
    windows = []
    for (period, settles), (_, others) in ((one, other), (other, one)):
        given = {"the settlement date": settles, "the other's settlement date": others}.get(answer)
        title = f"Will Cedar Cove win 10+ games {period}?"
        windows.append(written(title, given, settles)[0]["window_date"])
    assert windows[0] != windows[1] or windows == [None, None]


@pytest.mark.parametrize(
    "answer, window",
    [
        ("2026-06-15", "2026"),
        ("2026", "2026"),
        ("December 2026", "2026-12"),
        ("2026-12", "2026-12"),
        # In both, in neither, or no answer at all.
        ("2026-12-15", None),
        ("2027-01-31", None),
        ("0001-01-01", None),
        (None, None),
        (20261215, None),
    ],
)
def test_when_the_market_settles_around_several_the_answer_says_which(answer, window):
    frame, drops = written(EITHER, answer, settles="2027-01-10")
    assert frame["window_date"] == window
    assert drops == ({"window_date": "invalid_window_date"} if answer and not window else {})


@pytest.mark.parametrize(
    "title, settles, answer, window",
    [
        # Settles before the season starts: it asks about getting in, not about the season.
        (QUALIFY, "2027-06-01", "2027-28", None),
        (QUALIFY, "2027-06-01", "2027–28", None),
        (QUALIFY, "2027-06-01", "2027-2028", None),
        # Settles many months after the only date in the title.
        (ANNOUNCED, "2026-12-31", "2026-03-03", None),
        (ANNOUNCED, "2026-12-31", "March 3, 2026", None),
        (ANNOUNCED, "2027-09-30", "2026-03-03", None),
        # The model names the month. The market settles around the year only, or neither.
        (EITHER, "2027-04-19", "December 2026", "2026"),
        (EITHER, "2028-04-19", "December 2026", None),
        (EITHER, "2028-04-19", "2026", None),
        # Two of three fit and the model names the third.
        (EITHER[:-1] + " or in 2024?", "2027-01-10", "2024", None),
    ],
)
def test_a_window_the_settlement_date_refuses_does_not_come_back(title, settles, answer, window):
    """Found in review: the model's own answer used to be written when the title's was refused."""
    read = sanitize_cu_frame({"measure": "goals", "window_date": answer}, title=title)[0]
    assert read["window_date"] not in (None, window), "a reader takes this answer: the case is live"
    for horizon in (None, "annual"):
        frame, drops = written(title, answer, settles, horizon)
        assert frame["window_date"] == window
        assert frame["horizon_kind"] == horizon, "and no horizon is made up for it"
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
        ("Cedar Cove wins in the 2032/33 season", "2032", None),
        ("Cedar Cove wins in the 2032/33 season", "2032-33", "2032-33"),
        # Neither end of a span is the window.
        ("Cedar Cove visits December 18 - December 25, 2026?", "2026-12-25", None),
        ("Cedar Cove visits December 18 - December 25, 2026?", "--12-18", None),
        ("Will Ada Vale record 100+ goals?", "2027-04-19", None),
    ],
)
def test_a_reader_keeps_a_stored_window_or_refuses_it_and_never_changes_it(title, stored, window):
    frame, drops = written(title, stored)
    assert frame["window_date"] == window
    assert drops == ({} if window else {"window_date": "invalid_window_date"})


@pytest.mark.parametrize(
    "title, model, horizon",
    [
        (SEASON, None, "annual"),
        (SEASON, "open_ended", "open_ended"),
        ("Will Cedar Cove sign before the 2026-27 season?", None, None),
        ("Cedar Cove sales in Q4 2026", None, None),
        ("Cedar Cove sales in Q4 2026", "quarterly", "quarterly"),
        ("Cedar Cove output growth in 2026", None, None),
        ("Will Cedar Cove win by December 31, 2026?", None, None),
        ("Will it rain in Cedar Cove on December 31?", None, None),
        ("Cedar Cove rent growth in December 2026", None, None),
    ],
)
def test_a_season_the_title_plays_through_is_annual(title, model, horizon):
    """A blank horizon would leave the season out of every group. The model's own is kept."""
    assert written(title, settles="2027-01-12", horizon=model)[0]["horizon_kind"] == horizon


@pytest.mark.parametrize(
    "title, settles",
    [
        ("Will Cedar Cove reach $5B by December 5, 2026?", "2026-12-05"),
        ("Will Cedar Cove close before 1 July 2027?", "2027-07-01"),
        ("Cedar Cove wins in the month ending 5 March 2032", "2032-03-05"),
        ("Will it rain in Cedar Cove on December 24?", "2026-12-24"),
        ("Cedar Cove rent growth in Dec. 2026", "2027-01-31"),
        ("Cedar Cove output growth in 2026", "2027-01-28"),
        ("2026-2027 Cedar Cove Player of the Year", "2027-04-10"),
        ("Cedar Cove wins in the 2032/33 season", "2033-05-20"),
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


async def written_by_the_writer(monkeypatch, title, settles, answer, horizon=None):
    frame = {"measure": "goals", "comparator": "gte", "value": "40", "unit": "goals"}
    session = _install_writer_fakes(
        monkeypatch,
        payload=_llm_payload(frame={**frame, "horizon_kind": horizon, "window_date": answer}),
        market_name=title,
        resolution_date=datetime.fromisoformat(settles).replace(hour=15, tzinfo=UTC),
    )
    stats = await enrich_cu_v2_profiles(limit=1)
    return _written_profile(session), stats


async def test_the_writer_stores_the_season_when_the_model_echoes_the_settlement(monkeypatch):
    profile, stats = await written_by_the_writer(monkeypatch, SEASON, "2027-01-12", "2027-01-12")
    assert profile["frame"]["window_date"] == "2026-27"
    assert profile["frame"]["horizon_kind"] == "annual"
    assert profile["frame_slot_drops"] == {}
    assert (stats["frames_written"], stats["frames_with_window"]) == (1, 1)


async def test_the_writer_leaves_out_a_season_the_market_settles_before(monkeypatch):
    title = "Will Ada Vale record 40+ goals to reach the 2027-28 Bay Lake League?"
    profile, stats = await written_by_the_writer(monkeypatch, title, "2027-06-01", "2027-28")
    assert profile["frame"]["window_date"] is None and profile["frame"]["horizon_kind"] is None
    assert profile["frame_slot_drops"] == {"window_date": "invalid_window_date"}
    assert (stats["frames_written"], stats["frames_with_window"]) == (1, 0)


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


@pytest.mark.parametrize(
    "period, settles, expected_window",
    [
        ("1-30 March 2032", "2032-03-30", None),
        ("2-31 March 2032", "2032-03-31", None),
        ("2–31 March 2032", "2032-03-31", None),
        ("the first two weeks of March 2032", "2032-03-14", None),
        ("the last two weeks of March 2032", "2032-03-31", None),
        ("the first 14 days of March 2032", "2032-03-14", None),
        ("the first two weeks in March 2032", "2032-03-14", None),
        ("the last two weeks in March 2032", "2032-03-31", None),
        ("the first 14 days in March 2032", "2032-03-14", None),
        ("March 2032", "2032-03-31", "2032-03"),
    ],
)
@pytest.mark.parametrize("answer_kind", ["none", "literal", "iso"])
async def test_compact_partial_month_ranges_across_all_three_writers_reread_and_reader(
    monkeypatch, period, settles, expected_window, answer_kind
):
    """#16739: hyphen and en-dash partial-month ranges are withheld across all writers and reader."""
    import json
    from contextlib import asynccontextmanager
    from datetime import timedelta
    from unittest.mock import AsyncMock

    from app.utils import discover_cu_machinery as machinery
    from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
    from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY
    from scripts import run_cu_repeatability_13899 as repeatability
    from scripts.cu_coverage import worker as coverage_worker

    title = f"Will Lakehaven record 10+ wins during {period}?"
    answer = {"none": None, "literal": period, "iso": settles}[answer_kind]
    raw_frame = {
        "measure": "wins",
        "comparator": "gte",
        "value": "10",
        "unit": "wins",
        "horizon_kind": "monthly",
        "window_date": answer,
    }
    res_dt = datetime.fromisoformat(settles).replace(hour=15, tzinfo=UTC)

    # 1. Scheduled writer
    sched_session = _install_writer_fakes(
        monkeypatch,
        payload=_llm_payload(frame=raw_frame),
        market_name=title,
        resolution_date=res_dt,
    )
    await enrich_cu_v2_profiles(limit=1)
    sched_profile = _written_profile(sched_session)

    # 2. Coverage writer
    class _FakeDbBegin:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    class _FakeCovDb:
        async def execute(self, *_a, **_kw):
            return None

        def begin(self):
            return _FakeDbBegin()

    @asynccontextmanager
    async def _fake_cov_session(engine=None):
        yield _FakeCovDb()

    monkeypatch.setattr(coverage_worker, "get_task_session", _fake_cov_session)
    monkeypatch.setattr(coverage_worker.writer, "_resolve_entity_refs", AsyncMock(return_value={}))
    monkeypatch.setattr(
        coverage_worker,
        "fixture_leagues",
        lambda _row: {"linked_league": None, "home_team_league": None, "away_team_league": None},
    )
    cov_content = json.dumps(_llm_payload(frame=raw_frame))
    cov_profile = await coverage_worker.build_profile(
        engine=object(),
        row={
            "name": title,
            "resolution_date": res_dt,
            "status": "open",
            "outcomes": [{"name": "Yes"}, {"name": "No"}],
        },
        content=cov_content,
        probabilities=[0.5, 0.5],
        model="test-model",
        source={"option_names": ["Yes", "No"]},
        event_facts={},
    )

    # 3. Repeatability writer
    rep_profile = repeatability.apply_writer_postprocess(
        {
            "title": title,
            "status": "open",
            "resolution_date": res_dt.isoformat(),
            "outcomes": [{"name": "Yes", "prob": 0.5}, {"name": "No", "prob": 0.5}],
        },
        _llm_payload(frame=raw_frame),
        model_name="test-model",
    )

    for label, profile in (
        ("scheduled", sched_profile),
        ("coverage", cov_profile),
        ("repeatability", rep_profile),
    ):
        assert profile["frame"]["window_date"] == expected_window, label
        drops: dict[str, str] = {}
        reread, reason = sanitize_cu_frame(profile["frame"], title=title, slot_drops=drops)
        assert reason is None, label
        assert reread["window_date"] == expected_window, label
        assert drops == {}, label

    # Tampered/stale stored full-month window must be refused on partial-month ranges.
    tampered_drops: dict[str, str] = {}
    tampered_frame, _ = sanitize_cu_frame(
        {**raw_frame, "window_date": "2032-03"}, title=title, slot_drops=tampered_drops
    )
    assert tampered_frame["window_date"] == expected_window
    assert tampered_drops == ({} if expected_window else {"window_date": "invalid_window_date"})
    assert machinery._printed_window_matches("2032-03", title) is (expected_window == "2032-03")

    # 4. Discover comparison reader (5 invented teams x 3 thresholds, both input orders)
    team_names = ("Lakehaven", "Juniper Bay", "Eastmere", "Port Marlow", "Aster Vale")
    entities = {
        i: dict(
            id=i,
            canonical_name=name,
            kind="team",
            source_team_id=i + 100,
            sport_key="fiction",
            slug=None,
            external_ref=None,
        )
        for i, name in enumerate(team_names, 1)
    }
    as_of = datetime(2032, 2, 15, 12, tzinfo=UTC)
    markets = []
    for i, probs in enumerate(
        (
            (0.68, 0.44, 0.23),
            (0.77, 0.41, 0.15),
            (0.56, 0.48, 0.22),
            (0.64, 0.39, 0.27),
            (0.59, 0.43, 0.18),
        ),
        1,
    ):
        for j, (level, p) in enumerate(zip(("10", "12", "14"), probs)):
            mid = i * 10 + j
            m_title = f"Will {team_names[i - 1]} record {level}+ wins during {period}?"
            m_profile = repeatability.apply_writer_postprocess(
                {
                    "title": m_title,
                    "status": "open",
                    "resolution_date": res_dt.isoformat(),
                    "outcomes": [{"name": "Yes", "prob": p}, {"name": "No", "prob": 1 - p}],
                },
                _llm_payload(
                    frame={
                        "measure": "wins",
                        "comparator": "gte",
                        "value": level,
                        "unit": "wins",
                        "horizon_kind": "monthly",
                        "window_date": answer,
                    }
                ),
                model_name="test-model",
            )
            markets.append(
                dict(
                    id=mid,
                    name=m_title,
                    group_id="fiction-wins",
                    source="kalshi",
                    market_type="claim",
                    status="open",
                    category="sports",
                    resolution_date=res_dt,
                    mutually_exclusive=False,
                    external_id=f"arb-{mid}",
                    market_metadata={
                        DISCOVER_LLM_METADATA_KEY: m_profile,
                        ENTITY_LINKS_METADATA_KEY: dict(title=[i], options=[], batch="example"),
                    },
                    outcomes=[
                        dict(
                            id=mid * 100 + i,
                            external_id=f"x-{mid}-{i}",
                            market_id=mid,
                            name=team_names[i - 1],
                            current_probability=p,
                            current_yes_bid=p - 0.02,
                            current_yes_ask=p + 0.02,
                            last_updated=as_of - timedelta(minutes=5),
                        )
                    ],
                )
            )
    for ordered in (markets, list(reversed(markets))):
        report = machinery.build_cu_comparisons(
            ordered, entities, {}, as_of=as_of, reserved_market_ids=set()
        )
        if expected_window is None:
            assert report.cards == []
        else:
            assert len(report.cards) == 1
            assert len(report.cards[0]["market_ids"]) == 15
            assert report.cards[0]["title"] == "Wins · 2032-03"

    # Tampered/stale stored "2032-03" fed straight into the reader must also be withheld
    # on partial-month ranges.
    if expected_window is None:
        tampered_markets = copy.deepcopy(markets)
        for m in tampered_markets:
            m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]["window_date"] = "2032-03"
        for ordered in (tampered_markets, list(reversed(tampered_markets))):
            tampered_report = machinery.build_cu_comparisons(
                ordered, entities, {}, as_of=as_of, reserved_market_ids=set()
            )
            assert tampered_report.cards == []
