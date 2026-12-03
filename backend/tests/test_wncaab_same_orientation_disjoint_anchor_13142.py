"""#13142: fold same-orientation WBB twins split across disjoint anchors with kickoff drift."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.utils.event_twin_fold import (
    _SAME_ORIENTATION_DISJOINT_ANCHOR_LEAGUES,
    fold_twin_events,
)


def _event(
    eid: int,
    away: str,
    home: str,
    when: datetime,
    *,
    sport_key: str = "basketball_wncaab",
    sport_id: int = 42,
    status: str = "completed",
    away_score: int | None = None,
    home_score: int | None = None,
    espn_id: str | None = None,
    external_id: str | None = None,
    sources: dict | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=eid,
        sport_id=sport_id,
        sport=SimpleNamespace(key=sport_key),
        away_team_name=away,
        home_team_name=home,
        commence_time=when,
        commence_time_source="espn" if espn_id else "odds_api",
        status=status,
        away_score=away_score,
        home_score=home_score,
        espn_id=espn_id,
        external_id=external_id,
        statpal_fixture_id=None,
        win_probability_sources=sources,
        opening_home_probability=None,
        opening_away_probability=None,
    )


def _base_time() -> datetime:
    return (datetime.now(timezone.utc) - timedelta(days=2)).replace(
        hour=16, minute=0, second=0, microsecond=0
    )


def test_folds_temple_villanova_same_orientation_disjoint_anchors_completed():
    t0 = _base_time()
    espn_row = _event(
        15350239,
        "Villanova Wildcats",
        "Temple Owls",
        t0,
        status="completed",
        away_score=66,
        home_score=72,
        espn_id="401923472",
        sources={"espn": {"value": 1.0}},
    )
    odds_row = _event(
        15356929,
        "Villanova Wildcats",
        "Temple Owls",
        t0 + timedelta(minutes=3),
        status="completed",
        away_score=66,
        home_score=72,
        external_id="228da9b6c11c0190bbdface076531904",
        sources={"polymarket": {"value": 0.9995}, "stat_model": {"value": 0.9841}},
    )
    res = fold_twin_events([odds_row, espn_row])
    assert [e.id for e in res.events] == [15350239]
    assert res.dropped_ids == [15356929]
    assert res.survivor_of == {15356929: 15350239}
    assert set(res.merged_sources[15350239].keys()) == {"espn", "polymarket", "stat_model"}


def test_folds_temple_villanova_live_with_espn_priority_over_lagging_odds_score():
    t0 = _base_time() + timedelta(days=2)
    espn_live = _event(
        15350239,
        "Villanova Wildcats",
        "Temple Owls",
        t0,
        status="live",
        away_score=49,
        home_score=56,
        espn_id="401923472",
        sources={"espn": {"value": 0.78}},
    )
    odds_live = _event(
        15356929,
        "Villanova Wildcats",
        "Temple Owls",
        t0 + timedelta(minutes=3),
        status="live",
        away_score=47,
        home_score=54,
        external_id="228da9b6c11c0190bbdface076531904",
        sources={"polymarket": {"value": 0.80}},
    )
    res = fold_twin_events([odds_live, espn_live])
    assert [e.id for e in res.events] == [15350239]
    assert res.dropped_ids == [15356929]
    assert set(res.merged_sources[15350239].keys()) == {"espn", "polymarket"}


def test_folds_kansas_miami_oh_20m_drift():
    t0 = _base_time() - timedelta(days=3)
    odds_row = _event(
        15355063,
        "Miami (OH) RedHawks",
        "Kansas Jayhawks",
        t0,
        status="completed",
        away_score=63,
        home_score=75,
        external_id="252112c914aeb4e97fe3d1cb1b8eb41f",
        sources={"stat_model": {"value": 0.88}},
    )
    espn_row = _event(
        15348056,
        "Miami (OH) RedHawks",
        "Kansas Jayhawks",
        t0 + timedelta(minutes=20),
        status="completed",
        away_score=63,
        home_score=75,
        espn_id="401903574",
        sources={"polymarket": {"value": 0.85}},
    )
    res = fold_twin_events([odds_row, espn_row])
    assert [e.id for e in res.events] == [15348056]
    assert res.dropped_ids == [15355063]
    assert set(res.merged_sources[15348056].keys()) == {"polymarket", "stat_model"}


def test_refuses_drift_over_30_minutes():
    t0 = _base_time()
    espn_row = _event(1, "Villanova Wildcats", "Temple Owls", t0, espn_id="e1")
    odds_row = _event(
        2,
        "Villanova Wildcats",
        "Temple Owls",
        t0 + timedelta(minutes=31),
        external_id="x1",
    )
    res = fold_twin_events([espn_row, odds_row])
    assert sorted(e.id for e in res.events) == [1, 2]
    assert res.dropped_ids == []


def test_refuses_mismatched_completed_scores():
    t0 = _base_time()
    espn_row = _event(
        1,
        "Villanova Wildcats",
        "Temple Owls",
        t0,
        away_score=66,
        home_score=72,
        espn_id="e1",
    )
    odds_row = _event(
        2,
        "Villanova Wildcats",
        "Temple Owls",
        t0 + timedelta(minutes=3),
        away_score=70,
        home_score=72,
        external_id="x1",
    )
    res = fold_twin_events([espn_row, odds_row])
    assert sorted(e.id for e in res.events) == [1, 2]


def test_refuses_non_wncaab_league():
    t0 = _base_time()
    espn_row = _event(
        1,
        "Boston Celtics",
        "Dallas Mavericks",
        t0,
        sport_key="basketball_nba",
        espn_id="e1",
    )
    odds_row = _event(
        2,
        "Boston Celtics",
        "Dallas Mavericks",
        t0 + timedelta(minutes=3),
        sport_key="basketball_nba",
        external_id="x1",
    )
    res = fold_twin_events([espn_row, odds_row])
    assert sorted(e.id for e in res.events) == [1, 2]


def test_refuses_conflicting_provider_ids_and_non_unique_pairs():
    t0 = _base_time()
    e1 = _event(1, "Villanova Wildcats", "Temple Owls", t0, espn_id="e1")
    x1 = _event(
        2,
        "Villanova Wildcats",
        "Temple Owls",
        t0 + timedelta(minutes=3),
        external_id="x1",
    )
    x2 = _event(
        3,
        "Villanova Wildcats",
        "Temple Owls",
        t0 + timedelta(minutes=5),
        external_id="x2",
    )
    res = fold_twin_events([e1, x1, x2])
    assert sorted(e.id for e in res.events) == [1, 2, 3]


def test_same_orientation_disjoint_anchor_league_set_pinned_to_wncaab():
    assert _SAME_ORIENTATION_DISJOINT_ANCHOR_LEAGUES == frozenset({"basketball_wncaab"})
