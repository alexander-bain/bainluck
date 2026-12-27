"""Exercises the same profile refresh and sibling veto used by the opt-in reader."""

from copy import deepcopy
from datetime import timedelta

import pytest

from app.routes import discover_comparisons as route
from app.utils import discover_cu_catalog as catalog
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY as PROFILE
from tests.test_discover_cu_machinery_16673 import ENTITIES, NOW, TEAMS, build, sample


def legacy_curve():
    markets = sample()[:15]
    for m in markets:
        m["resolution_date"] = NOW + timedelta(days=460)
        m["name"] = m["name"].replace("2032", "in the 2032-33 season")
        p = m["market_metadata"][PROFILE]
        p["frame"].update(window_date=None, horizon_kind=None)
        p["frame_slot_drops"] = {"window_date": "invalid_window_date"}
    return markets


@pytest.mark.parametrize("prior_drop", [True, False])
def test_derive_only_from_the_title_without_mutating_the_export(prior_drop):
    markets = legacy_curve()
    if not prior_drop:
        for m in markets:
            m["market_metadata"][PROFILE]["frame_slot_drops"] = {}
    before = deepcopy(markets)
    assert not build(markets).cards
    parents = [catalog.refresh_cu_window(m) for m in markets]
    assert markets == before
    assert all(catalog.refresh_cu_window(m) is m for m in parents)
    cards = route.cu_additions((parents, ENTITIES, TEAMS, []), [], NOW)
    assert len(cards) == 1
    assert cards[0]["title"].endswith("2032-33")
    assert set(cards[0]["market_ids"]) == {str(m["id"]) for m in markets}
    assert all(len(row["outcome_ids"]) == 3 for row in cards[0]["rows"])
    assert not route.cu_additions((parents, ENTITIES, TEAMS, []), cards, NOW)


@pytest.mark.parametrize("problem", ["stale", "split", "excluded", "unlinked"])
def test_full_curve_veto_still_includes_an_unavailable_middle_price(problem):
    parents = [catalog.refresh_cu_window(m) for m in legacy_curve()]
    mid = parents[1]
    excluded = []
    if problem == "stale":
        mid["outcomes"][0]["last_updated"] = NOW - timedelta(hours=12)
    elif problem == "split":
        mid["market_metadata"][PROFILE]["frame"]["unit"] = "goals"
    elif problem == "excluded":
        excluded = [
            {
                "source": mid["source"],
                "status": "open",
                "name": mid["name"].replace("12", "16"),
            }
        ]
    else:
        mid["market_metadata"] = {}
    for ordered in (parents, parents[::-1]):
        assert not route.cu_additions((ordered, ENTITIES, TEAMS, excluded), [], NOW)


@pytest.mark.parametrize(
    "issue", ["missing", "stored", "rejected", "partial", "threshold", "other"]
)
def test_never_rewrite_a_conflict_or_guess_a_date(issue):
    market = legacy_curve()[0]
    profile = market["market_metadata"][PROFILE]
    frame = profile["frame"]
    if issue == "missing":
        del frame["window_date"]
    elif issue == "stored":
        frame["window_date"] = "2031"
    elif issue == "rejected":
        profile["frame_drop_reason"] = "invalid_frame"
    elif issue == "partial":
        # Even the exact settlement month and day cannot supply the year.
        market["name"] = f"wins 10 by {market['resolution_date']:%B %d}"
    elif issue == "threshold":
        market["name"] = "wins in the 2032 - 33 season"
        frame["value"] = "33"
    else:
        profile["frame_slot_drops"]["unit"] = "invalid_unit"
    assert catalog.refresh_cu_window(market) is market


@pytest.mark.parametrize("horizon", ["monthly", "quarterly"])
def test_an_annual_season_is_not_a_calendar_month(horizon):
    markets = legacy_curve()
    for m in markets:
        profile = m["market_metadata"][PROFILE]
        profile["frame"].update(window_date="2032-33", horizon_kind=horizon)
        profile["frame_slot_drops"] = {}
    assert build(markets).market_rejections == {"ambiguous_window": 15}


async def test_title_recovery_activates_the_sibling_query_before_publication():
    class Response:
        def __init__(self, rows):
            self.rows = rows

        def mappings(self):
            return self

        def all(self):
            return self.rows

        def __iter__(self):
            return iter(self.rows)

    class Offline:
        def __init__(self, excluded):
            rows = legacy_curve()
            legs = [leg for m in rows for leg in m.pop("outcomes")]
            for row in rows:
                meta = row.pop("market_metadata")
                row.update(
                    links=meta["cu_entity_links"],
                    profile=meta[PROFILE],
                    alternate=None,
                    **{"shape_" + name: None for name in catalog._FIELD_SHAPE},
                )
            entities = [{**entity, "team_id": None} for entity in ENTITIES.values()]
            self.responses = [rows, legs, entities, excluded]

        async def execute(self, _statement):
            return Response(self.responses.pop(0))

    sibling = {
        "name": "wins 16 in the 2032-33 season",
        "status": "open",
        "source": "kalshi",
    }
    for excluded in ([], [sibling]):
        db = Offline(excluded)
        batch = await route.read_cu_catalog(db, NOW)
        assert not db.responses
        assert len(route.cu_additions(batch, [], NOW)) == (0 if excluded else 1)
