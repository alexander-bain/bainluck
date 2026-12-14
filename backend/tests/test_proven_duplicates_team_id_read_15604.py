"""#15604 / Call 316 — read-side tagged duplicate orientation uses team IDs before names."""

from types import SimpleNamespace

import pytest

from app.utils.proven_duplicates import (
    DUPLICATE_TAG_PREFIX,
    folded_probability_sources_batch,
    folded_probability_sources_with_revision,
    folded_series_event_ids,
    read_orientation_agrees,
)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, stmt):
        return _Result(self._rows)


class TestReadOrientationAgrees:
    @pytest.mark.parametrize(
        "c_home,c_away,o_home,o_away",
        [
            ("Mount St. Mary's Mountaineers", "Opponent A", "Mt. St. Mary's Mountaineers", "Opponent A"),
            ("App State Mountaineers", "Virginia Tech Hokies", "Appalachian St Mountaineers", "Virginia Tech Hokies"),
            ("Massachusetts-Lowell River Hawks", "Opponent B", "UMass Lowell River Hawks", "Opponent B"),
            ("Internazionale", "Opponent C", "Inter Milan", "Opponent C"),
            ("Kansas St Wildcats", "Villanova Wildcats", "Kansas State Wildcats", "Villanova Wildcats"),
        ],
    )
    def test_matching_team_ids_accept_divergent_spellings(self, c_home, c_away, o_home, o_away):
        assert read_orientation_agrees(
            c_home,
            c_away,
            o_home,
            o_away,
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=101,
            other_away_id=202,
        ) is True

    def test_swapped_team_ids_refuse_even_when_names_match(self):
        assert read_orientation_agrees(
            "Team A",
            "Team B",
            "Team A",
            "Team B",
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=202,
            other_away_id=101,
        ) is False

    def test_mismatched_team_id_refuses_even_when_names_match(self):
        assert read_orientation_agrees(
            "Team A",
            "Team B",
            "Team A",
            "Team B",
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=101,
            other_away_id=999,
        ) is False

    def test_missing_any_team_id_falls_back_to_names(self):
        assert read_orientation_agrees(
            "App State",
            "Virginia Tech",
            "Appalachian St",
            "Virginia Tech",
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=None,
            other_away_id=202,
        ) is False
        assert read_orientation_agrees(
            "Virginia Tech Hokies",
            "Duke Blue Devils",
            "Virginia Tech",
            "Duke",
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=None,
            other_away_id=None,
        ) is True


class TestReadSideFoldsUseTeamIds:
    @pytest.mark.asyncio
    async def test_folded_series_event_ids_accepts_matching_team_ids_and_refuses_swapped(self):
        rows = [
            (10, "Mount St. Mary's", "Rival U", 1, 2),
            (20, "Mt. St. Mary's", "Rival U", 1, 2),
            (30, "Mount St. Mary's", "Rival U", 2, 1),
        ]
        ids = await folded_series_event_ids(_Session(rows), 10)
        assert ids == [10, 20]

    @pytest.mark.asyncio
    async def test_folded_probability_sources_with_revision_uses_team_ids(self):
        canonical = SimpleNamespace(
            id=10,
            home_team_name="App State",
            away_team_name="Virginia Tech",
            home_team_id=11,
            away_team_id=22,
            win_probability_sources={"polymarket": {"value": 0.4}},
            status="completed",
        )
        rows = [
            (10, "App State", "Virginia Tech", {"polymarket": {"value": 0.4}}, 1, False, 11, 22),
            (20, "Appalachian St", "Virginia Tech", {"betting": {"value": 0.42}}, 3, True, 11, 22),
            (30, "App State", "Virginia Tech", {"espn": {"value": 0.5}}, 4, True, 22, 11),
        ]
        merged, rev = await folded_probability_sources_with_revision(_Session(rows), canonical)
        assert "polymarket" in merged
        assert "betting" in merged
        assert "espn" not in merged
        assert rev == {"10": 1, "20": 3}

    @pytest.mark.asyncio
    async def test_folded_probability_sources_batch_uses_team_ids(self):
        canonical = SimpleNamespace(
            id=10,
            home_team_name="Internazionale",
            away_team_name="Napoli",
            home_team_id=77,
            away_team_id=88,
            win_probability_sources={"polymarket": {"value": 0.6}},
            opening_home_probability=0.58,
            opening_away_probability=0.42,
            status="completed",
        )
        rows = [
            (20, "Inter Milan", "Napoli", {"betting": {"value": 0.62}}, [f"{DUPLICATE_TAG_PREFIX}10"], 0.6, 0.4, 77, 88),
            (30, "Internazionale", "Napoli", {"espn": {"value": 0.5}}, [f"{DUPLICATE_TAG_PREFIX}10"], 0.5, 0.5, 88, 77),
        ]
        out = await folded_probability_sources_batch(_Session(rows), [canonical])
        assert "polymarket" in out[10]
        assert "betting" in out[10]
        assert "espn" not in out[10]
