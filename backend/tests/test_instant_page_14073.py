"""Both reader paths, including the cached full-page exit."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from app.utils import search_collections
from app.utils.name_normalization import expand_search_terms
from app.utils.search_instant_page import headline, promote_market
from app.utils.search_match_class import Evidence, rank_with_keys


def market(index, tier=1, **kwargs):
    return dict(
        id=index, market_tier=tier, name="Patrick Mahomes MVP", status="open", **kwargs
    )


@pytest.mark.asyncio
async def test_cached_first_page_and_family_are_consistent_without_mutating_the_cache(
    monkeypatch,
):
    monkeypatch.setattr(search_collections, "search_collections_enabled", lambda: False)
    ladder = market(1, 5)
    main = market(2)
    data = {
        "query": "mahommes",
        "futures": [ladder, main],
        "futures_families": [
            {"headline": ladder, "members": [main], "member_count": 2, "more_count": 0}
        ],
        "pagination": {"page": 1, "per_page": 2},
        "results": [{}],
    }
    old = deepcopy(data)
    out = await search_collections.attach_search_collections(None, data)
    assert data == old and out.keys() == data.keys()
    assert out["futures"] == [main, ladder]
    assert out["futures_families"] == [
        {**data["futures_families"][0], "headline": main, "members": [ladder]}
    ]
    assert out["pagination"] is data["pagination"] and out["results"] is data["results"]
    assert promote_market(out) is out
    data["pagination"]["page"] = 2
    assert promote_market(data) is data


@pytest.mark.parametrize(
    "defect",
    [
        {"status": "settled"},
        {"status": None},
        {"resolution_date": "bad"},
        {"resolution_date": datetime.now(UTC).replace(tzinfo=None).isoformat()},
        {"resolution_date": (datetime.now(UTC) - timedelta(seconds=3)).isoformat()},
        {"no_recent_probability": True},
        {"name": "Mahomespell"},
        {"related_game_listing": {"id": 1}},
    ],
)
def test_refuse_invalid_leader(defect):
    active = market(2)
    bad = {**market(1), **defect}
    assert headline("mahommes", [bad, active]) is active
    assert headline("mahommes", [bad]) is None


def test_real_evidence_only_and_no_promotion_on_unrelated_search():
    row = market(1)
    data = {"query": "MVP", "futures": [row]}
    assert promote_market(data) is data
    assert expand_search_terms(["GTA", "6"]) == [
        ("GTA", "grand theft auto"),
        ("6", "vi"),
    ]
    assert expand_search_terms(["wolves", "habitat"])[0][1] != "timberwolves"
    assert headline("wolves", [{**row, "name": "Wolf restoration"}]) is None
    assert (
        headline("mahommes", [row, market(2, contributing_sources=["one", "two"])])[
            "id"
        ]
        == 2
    )


def test_dropdown_promotion_retains_raw_evidence_and_member_count():
    prop = {
        "type": "futures",
        "text": "Mahommes prop",
        "market_id": 10,
        "market_tier": 5,
    }
    target = {
        "type": "futures",
        "text": "Patrick Mahomes MVP",
        "market_id": 20,
        "market_tier": 1,
    }
    rows = [(Evidence(name=r["text"], kind="futures"), r) for r in [prop, target]]
    ranked = rank_with_keys("mahommes", rows)
    assert [r for _, r in ranked] == [target, prop]
    assert ranked[0][0] == rank_with_keys("mahommes", rows[1:])[0][0]


def test_awards_keep_the_singular_but_never_promote_a_person():
    person = {**market(1), "name": "Oscar Alvarez"}
    award = {**market(2), "name": "Academy Awards best picture"}
    assert headline("oscars", [person, award]) is award
    assert headline("oscars", [person]) is None
