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

    def test_mismatched_team_id_falls_back_to_names(self):
        # Same names, one id differs (not crossed): falls back to names and folds
        assert read_orientation_agrees(
            "Team A",
            "Team B",
            "Team A",
            "Team B",
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=101,
            other_away_id=999,
        ) is True
        # Same names, both ids differ (not crossed): falls back to names and folds
        assert read_orientation_agrees(
            "Team A",
            "Team B",
            "Team A",
            "Team B",
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=888,
            other_away_id=999,
        ) is True
        # Different spelling, one id differs: falls back to names and refuses
        assert read_orientation_agrees(
            "App State",
            "Virginia Tech",
            "Appalachian St",
            "Virginia Tech",
            canonical_home_id=101,
            canonical_away_id=202,
            other_home_id=888,
            other_away_id=202,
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

    @pytest.mark.asyncio
    async def test_tagging_differently_spelled_absorbed_twin_preserves_all_sources(self):
        """Page-level guard (Call 316 item 3): tagging a runtime-absorbed twin
        whose team names differ in spelling but share team IDs keeps every source
        that the page held before the tag."""
        canonical = SimpleNamespace(
            id=15349762,
            home_team_name="Mount St. Mary's Mountaineers",
            away_team_name="Sacred Heart Pioneers",
            home_team_id=501,
            away_team_id=502,
            win_probability_sources={"polymarket": {"value": 0.55}},
            status="completed",
        )
        absorbed_twin = SimpleNamespace(
            id=15356657,
            home_team_name="Mt. St. Mary's Mountaineers",
            away_team_name="Sacred Heart Pioneers",
            home_team_id=501,
            away_team_id=502,
            win_probability_sources={
                "betting": {"value": 0.57},
                "stat_model": {"value": 0.54},
            },
        )
        before_rows = [
            (15349762, "Mount St. Mary's Mountaineers", "Sacred Heart Pioneers", {"polymarket": {"value": 0.55}}, 1, False, 501, 502),
            (15356657, "Mt. St. Mary's Mountaineers", "Sacred Heart Pioneers", absorbed_twin.win_probability_sources, 1, False, 501, 502),
        ]
        before, _ = await folded_probability_sources_with_revision(
            _Session(before_rows), canonical, absorbed=[absorbed_twin]
        )

        # After tagging: runtime fold excludes tagged rows (`absorbed=[]`),
        # so the tagged fold alone must carry everything `before` held.
        after_rows = [
            (15349762, "Mount St. Mary's Mountaineers", "Sacred Heart Pioneers", {"polymarket": {"value": 0.55}}, 1, False, 501, 502),
            (15356657, "Mt. St. Mary's Mountaineers", "Sacred Heart Pioneers", absorbed_twin.win_probability_sources, 1, True, 501, 502),
        ]
        after, _ = await folded_probability_sources_with_revision(
            _Session(after_rows), canonical, absorbed=[]
        )

        assert set(before.keys()) <= set(after.keys())
        assert after == before
