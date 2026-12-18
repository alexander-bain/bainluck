"""Offline loader tests using invented entities and market links."""

import pytest

from scripts.load_cu_entity_seed import input_hashes, plan_load


def _link(
    market_id,
    item_id,
    label,
    kind="person",
    category="football",
    status="sure",
):
    return {
        "market_id": market_id,
        "wikidata_id": item_id,
        "label": label,
        "kind": kind,
        "category": category,
        "status": status,
        "surfaces": [label, f"{label} Jr."],
    }


def _entity(entity_id, name, kind="person", sport="americanfootball_nfl", aliases=()):
    return {
        "id": entity_id,
        "kind": kind,
        "sport": sport,
        "name": name,
        "aliases": list(aliases),
    }


def test_same_inputs_give_same_receipt_and_match_only_the_right_kind_and_sport():
    seed = [
        _link(10, "Q101", "Mára Quill"),
        _link(11, "Q101", "Mára Quill", status="unsure"),
        _link(12, "Q102", "Port City 88ers", kind="team"),
    ]
    registry = [
        _entity(1, "Mara Quill", kind="team"),
        _entity(2, "Mara Quill", kind="place", sport=None),
        _entity(3, "Mara Quill", sport="basketball_nba"),
        _entity(4, "Marabel Quill", aliases=["Mara Quill"]),
    ]
    pins = input_hashes(seed, registry)
    report = plan_load(seed, registry, pins)

    assert plan_load(seed, registry, pins) == report
    assert report["input_sha256"] == pins
    assert report["counts"] == {"matched": 1, "new": 1, "ambiguous": 0, "linked": 2}


def test_reordered_seed_rows_registry_rows_and_aliases_keep_the_same_receipt():
    seed = [
        _link(10, "Q101", "Mara Quill"),
        _link(11, "Q101", "Mara Quill"),
        _link(12, "Q102", "Lake Bluff Pines", kind="team"),
    ]
    registry = [
        _entity(5, "Mara Quill", aliases=["M. Quill", "Quill"]),
        _entity(7, "Mara Quill", aliases=["Marabel Quill", "M. Quill"]),
    ]
    pins = input_hashes(seed, registry)
    shuffled_links = [
        {**row, "surfaces": list(reversed(row["surfaces"]))} for row in reversed(seed)
    ]
    shuffled_registry = [
        {**row, "aliases": list(reversed(row["aliases"]))} for row in reversed(registry)
    ]

    assert plan_load(shuffled_links, shuffled_registry, pins) == plan_load(
        seed, registry, pins
    )


def test_ambiguous_match_never_links_any_of_its_markets():
    seed = [
        _link(11, "Q101", "Mara Quill"),
        _link(10, "Q101", "Mara Quill"),
    ]
    registry = [
        _entity(8, "Mara Quill"),
        _entity(6, "Marabel Quill", aliases=["Mara Quill"]),
    ]
    report = plan_load(seed, registry, input_hashes(seed, registry))

    assert report["counts"] == {"matched": 0, "new": 0, "ambiguous": 1, "linked": 0}
    assert report["ambiguous"] == [
        {
            "wikidata_id": "Q101",
            "reason": "multiple_registry_matches",
            "candidate_ids": [6, 8],
        }
    ]


def test_two_wikidata_items_claiming_one_registry_id_are_both_held():
    seed = [
        _link(10, "Q101", "Mara Quill"),
        _link(11, "Q102", "Mara Quill"),
    ]
    registry = [_entity(5, "Mara Quill")]
    report = plan_load(seed, registry, input_hashes(seed, registry))

    assert report["counts"] == {"matched": 0, "new": 0, "ambiguous": 2, "linked": 0}
    assert report["ambiguous"] == [
        {
            "wikidata_id": item,
            "reason": "registry_id_claimed_by_multiple_items",
            "candidate_ids": [5],
        }
        for item in ("Q101", "Q102")
    ]


def test_unsure_links_and_unsupported_kinds_are_held_for_review():
    seed = [
        _link(10, "Q101", "Mara Quill", status="unsure"),
        _link(11, "Q102", "Port City", kind="place"),
    ]
    registry = [_entity(5, "Port City", kind="place", sport=None)]
    report = plan_load(seed, registry, input_hashes(seed, registry))

    assert report["counts"] == {"matched": 0, "new": 0, "ambiguous": 2, "linked": 0}
    assert [row["reason"] for row in report["ambiguous"]] == [
        "no_sure_link",
        "kind_requires_review",
    ]


@pytest.mark.parametrize("changed_input", ["screened_seed", "registry_snapshot"])
def test_changed_input_hash_fails_before_a_receipt(changed_input):
    seed = [_link(10, "Q101", "Mara Quill")]
    registry = [_entity(5, "Mara Quill")]
    pins = input_hashes(seed, registry)
    if changed_input == "screened_seed":
        seed[0]["status"] = "unsure"
    else:
        registry[0]["aliases"] = ["Marabel Quill"]

    with pytest.raises(ValueError, match=changed_input):
        plan_load(seed, registry, pins)
