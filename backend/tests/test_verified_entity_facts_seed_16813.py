"""Offline fixture replay for #16813. All market titles and entrants are invented."""

from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy

import pytest

from app.utils.entity_verified_facts import make_outcome_fact_resolver
from app.utils.guess_rodeo_card_kinds import compute_group_by_fact
from scripts import stage_derived_cu_candidates as staging


def _entity(sid, name, domain, **facts):
    # Deliberately synthetic IDs and values. No production records or market feed.
    fields = {"country": "country", "alma_mater": "college", "handedness": "playing_hand"}
    return {
        "seed_id": sid,
        "domain": domain,
        "name": name,
        "kind": "person",
        "verified_facts": {
            key: {
                "value": value,
                "source": "official_roster",
                "source_id": f"fixture-{sid}",
                "source_url": "https://github.com/fixture/roster",
                "property_id": fields[key],
                "verified_at": "2000-01-01",
            }
            for key, value in facts.items()
        },
    }


@pytest.fixture
def entities():
    return [
        _entity(1, "Ari Vale", "awards", country="Eastland", handedness="left"),
        _entity(2, "Bea Lake", "awards", country="Eastland", handedness="left"),
        _entity(3, "Cal Finch", "awards", country="Westland", handedness="right"),
        _entity(4, "Dev Bean", "golf", alma_mater="Pine College", handedness="left"),
        _entity(5, "Ena Moss", "golf", alma_mater="Pine College"),
        _entity(6, "Flo Peak", "golf", alma_mater="Oak College"),
    ]


def _load(tmp_path, rows):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"schema_version": 1, "entities": rows}))
    return staging.load_catalog(path)


@pytest.fixture
def catalog(tmp_path, entities):
    return _load(tmp_path, entities)


def _market(mid, domain, name, entries):
    return {
        "id": mid,
        "domain": domain,
        "name": name,
        "status": "open",
        "mutually_exclusive": True,
        "outcomes": [
            {"id": mid * 10 + i, "name": label, "probability": p}
            for i, (label, p) in enumerate(entries)
        ],
    }


@pytest.fixture
def markets():
    return [
        _market(
            1,
            "awards",
            "Laurel Prize",
            [("Ari Vale", 0.20), ("Bea Lake", 0.30), ("Cal Finch", 0.49), ("Gia Fern", 0.01)],
        ),
        _market(
            2, "golf", "Cedar Cup", [("Dev Bean", 0.33), ("Ena Moss", 0.25), ("Flo Peak", 0.42)]
        ),
    ]


def _cards(markets, catalog, kind="group_by_fact"):
    return [c for c in staging.stage(markets, catalog)["cards"] if c["card_kind"] == kind]


def test_reviewed_seed_has_both_tiers_and_real_cross_world_bridges():
    rows = list(staging.load_catalog().values())
    assert len(rows) >= 120
    assert {"awards", "basketball", "football", "golf", "politics"} <= {e["domain"] for e in rows}
    assert {e["kind"] for e in rows} == {"person", "team"}
    assert len({e["name"].casefold() for e in rows}) == len(rows)
    assert {k for e in rows for k in e["verified_facts"]} == {
        "country",
        "birth_metro",
        "alma_mater",
        "home_state",
        "party",
        "handedness",
    }
    for key in ("country", "alma_mater", "handedness"):
        worlds = {}
        for e in rows:
            if key in e["verified_facts"]:
                worlds.setdefault(e["verified_facts"][key]["value"], set()).add(e["domain"])
        assert any(len(domains) > 1 for domains in worlds.values())


@pytest.mark.parametrize(
    "key,bad",
    [
        ("source", "model_inferred"),
        ("source", "name_guess"),
        ("source_id", " "),
        ("source_id", None),
        ("verified_at", "not-a-date"),
        ("verified_at", "9999-01-01"),
        ("value", ""),
        ("source_url", "https://invalid.test"),
        ("source", "espn"),
        ("property_id", "wrong"),
        ("inferred", True),
    ],
)
def test_seed_fails_closed_on_bad_evidence(tmp_path, entities, key, bad):
    entities[0]["verified_facts"]["country"][key] = bad
    with pytest.raises(ValueError):
        _load(tmp_path, entities)


def test_seed_rejects_sensitive_facts_and_colliding_identities(tmp_path, entities):
    duplicate = deepcopy(entities[0])
    duplicate["name"] = "Another Person"
    with pytest.raises(ValueError, match="duplicate_entity"):
        _load(tmp_path, entities + [duplicate])
    duplicate.update(name="  ARI   vale ", seed_id=7)
    with pytest.raises(ValueError, match="duplicate_entity"):
        _load(tmp_path, entities + [duplicate])
    facts = entities[0]["verified_facts"]
    facts["religion"] = facts.pop("country")
    with pytest.raises(ValueError, match="unverified_fact"):
        _load(tmp_path, entities)


def test_replay_verifies_full_groups_and_keeps_sparse_facts_for_duels(markets, catalog):
    groups = _cards(markets, catalog)
    assert [(c["market_id"], c["formula"]["fact_key"], c["answer_rp"]) for c in groups] == [
        (1, "country", 50),
        (2, "alma_mater", 58),
    ]
    assert groups[0]["unknown_mass"] == 0.01
    for card, market in zip(groups, markets, strict=True):
        formula = card["formula"]
        metadata = {int(k): v for k, v in formula["entity_metadata_by_outcome_id"].items()}
        assert len(metadata) == 3
        for row in market["outcomes"]:
            row["rendered_percent"] = round(row["probability"] * 100)
        assert compute_group_by_fact(
            market,
            fact_key=formula["fact_key"],
            target_value=formula["target_value"],
            resolver=make_outcome_fact_resolver(metadata),
        ) == (card["answer_rp"], formula["matched_outcome_ids"], formula["unknown_share"])
    duels = _cards(markets, catalog, "cross_world_duel")
    assert [(c["fact_key"], c["gap_rp"], c["higher_side"]) for c in duels] == [
        ("handedness", 13, "b"),
        ("handedness", 3, "b"),
    ]
    for card in duels:
        assert card["hook"] == "Both play left-handed."
        for side in ("side_a", "side_b"):
            row = card[side]
            assert row["citation"]["source_id"] == f"fixture-{row['seed_id']}"
            assert row["citation"]["verified_at"]
    assert not _cards([markets[0]], catalog, "cross_world_duel")


@pytest.mark.parametrize(
    "known,unknown,allowed",
    [
        (0.49, 0.01, True),
        (0.48999, 0.01001, False),
        (0.49, 0.004, True),
        (0.489, 0.004, False),
        (0.51, 0.01, False),
    ],
)
def test_cap_uses_raw_unmapped_and_unallocated_mass(markets, catalog, known, unknown, allowed):
    rows = markets[0]["outcomes"]
    rows[2]["probability"] = known
    rows[3]["probability"] = unknown
    assert bool(_cards(markets[:1], catalog)) is allowed


def test_many_tiny_unknowns_and_priced_catchall_are_not_hidden(markets, catalog):
    rows = markets[0]["outcomes"]
    rows[-1]["name"] = "Other"
    assert not _cards(markets[:1], catalog)
    rows.pop()
    rows[2]["probability"] = 0.488
    for i, name in enumerate(("Una", "Umi", "Ula")):
        rows.append({"id": 100 + i, "name": name, "probability": 0.004})
    assert not _cards(markets[:1], catalog)
    # Only the matched duel sides need provenance.
    assert _cards(markets, catalog, "cross_world_duel")


@pytest.mark.parametrize(
    "p,expected",
    [(0.2299, False), (0.23, True), (0.45, True), (0.4501, False), (0.2, False), (0.04, False)],
)
def test_raw_and_displayed_duel_gap_and_price_limits(markets, catalog, p, expected):
    markets[1]["outcomes"][0]["probability"] = p
    markets[1]["outcomes"][2]["probability"] = round(0.75 - p, 6)
    duels = _cards(markets, catalog, "cross_world_duel")
    assert any(c["side_a"]["seed_id"] == 1 for c in duels) is expected


def test_duels_require_separate_worlds_and_same_verified_value(markets, catalog):
    other = _market(3, "awards", "Ivy Prize", [("Bea Lake", 0.42), ("Cal Finch", 0.58)])
    assert not _cards([markets[0], other], catalog, "cross_world_duel")
    markets[0]["outcomes"] = [
        {"id": 51, "name": "Cal Finch", "probability": 0.40},
        {"id": 52, "name": "Unlisted", "probability": 0.60},
    ]
    assert not _cards(markets, catalog, "cross_world_duel")


@pytest.mark.parametrize(
    "patch",
    [
        {"status": "closed"},
        {"mutually_exclusive": False},
        {"outcome_prices_are_independent": True},
        {"name": "Reach the finals"},
        {"name": "Award nominees"},
        {"name": "Tonight’s Cedar Cup"},
        {"name": "The odds-on choice"},
        {"name": "An underdog"},
        {"name": "A clear favourite"},
        {"name": "The field leader at 50%"},
        {"name": "Presidential election"},
        {"name": "Kalshi"},
        {"sub": "A sure thing."},
        {"context": "Ari will win."},
        {"domain": "basketball"},
    ],
)
def test_invalid_market_or_spoiler_supplies_neither_group_nor_duel(markets, catalog, patch):
    markets[0].update(patch)
    assert staging.stage(markets, catalog)["cards"] == _cards(markets[1:], catalog)


@pytest.mark.parametrize(
    "patch",
    [
        {"seed_id": 2},
        {"seed_id": True},
        {"verified_facts": {}},
        {"name": "Bea Lake"},
        {"name": "Ari is ahead of Bea"},
        {"probability": float("nan")},
        {"probability": True},
        {"probability": 1.2},
        {"rendered_percent": 21},
        {"kalshi_no_bid": True},
        {"is_winner": True},
        {"resolution_source": "final"},
        {"withheld": True},
        {"id": 11},
    ],
)
def test_invalid_outcome_quarantines_whole_field(markets, catalog, patch):
    markets[0]["outcomes"][0].update(patch)
    assert staging.stage(markets, catalog)["cards"] == _cards(markets[1:], catalog)


def test_faults_checked_after_composition(tmp_path, markets, entities):
    for e in entities[:2]:
        e["verified_facts"]["country"]["value"] = "Leads by 50%"
    catalog = _load(tmp_path, entities)
    assert not _cards(markets[:1], catalog)
    markets[1]["name"] = "A" * 78
    assert not _cards(markets, catalog, "cross_world_duel")


def test_cli_replay_is_deterministic_private_and_exclusive(
    tmp_path, monkeypatch, markets, catalog, capsys
):
    source = tmp_path / "markets.json"
    target = tmp_path / "private.json"
    monkeypatch.setattr(staging, "load_catalog", lambda: catalog)
    source.write_text(json.dumps({"markets": markets}))
    args = [str(source), "--output", str(target)]
    staging.main(args)
    counts = json.loads(capsys.readouterr().out)
    assert counts == {"group_by_fact": 2, "cross_world_duel": 2}
    assert target.stat().st_mode & 0o077 == 0
    artifact = json.loads(target.read_text())
    for m in markets:
        m["outcomes"].reverse()
    assert artifact == staging.stage(markets[::-1], catalog)
    with pytest.raises(SystemExit):
        staging.main(args)
    assert json.loads(target.read_text()) == artifact


def test_standalone_replay_with_real_catalog_and_synthetic_prices(tmp_path):
    # Select by IDs and shared keys at runtime, keeping fixture text out of the seed.
    catalog = staging.load_catalog()
    markets = []
    for mid, domain, p in [(1, "tennis", 0.32), (2, "table_tennis", 0.42)]:
        item = next(
            e
            for e in catalog.values()
            if e["domain"] == domain and e["verified_facts"]["handedness"]["value"] == "left"
        )
        market = _market(mid, domain, "Cedar Cup", [(item["name"], p), ("Unlisted", 1 - p)])
        market["outcomes"][0]["seed_id"] = item["seed_id"]
        markets.append(market)
    source, target = tmp_path / "input.json", tmp_path / "out.json"
    source.write_text(json.dumps({"markets": markets}))
    run = subprocess.run(
        [sys.executable, staging.__file__, str(source), "--output", str(target)],
        cwd=tmp_path,
        check=True,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert json.loads(run.stdout) == {"cross_world_duel": 1}
    assert json.loads(target.read_text())["cards"][0]["gap_rp"] == 10


def test_group_accepts_grounded_event_year_but_no_other_number(markets, catalog):
    markets[0]["name"] = "2001 Laurel Prize"
    assert len(_cards(markets[:1], catalog)) == 1
    markets[0]["name"] += " at 50"
    assert not _cards(markets[:1], catalog)


def test_matching_full_name_and_optional_id_must_agree(markets, catalog):
    entry = markets[0]["outcomes"][0]
    entry.update(name="ARI  Vale", seed_id=1)
    assert len(_cards(markets[:1], catalog)) == 1
    entry["name"] = "Ari"
    assert staging.stage(markets[:1], catalog)["cards"] == []


def test_typographic_identity_preserves_accents_and_rejects_collisions(tmp_path, markets, entities):
    entities[0]["name"] = "Ári O’Vale"
    catalog = _load(tmp_path, entities)
    row = markets[0]["outcomes"][0]
    row.update(name="A\u0301ri O'Vale", seed_id=1)
    assert len(_cards(markets[:1], catalog)) == 1
    row["name"] = "Ari O'Vale"
    assert staging.stage(markets[:1], catalog)["rejected_markets"] == {"ambiguous_entity": 1}
    entities[1]["name"] = "Ári O'Vale"
    with pytest.raises(ValueError, match="duplicate_entity"):
        _load(tmp_path, entities)


def test_complete_display_allocation_reaches_answer_free_review(
    tmp_path, monkeypatch, catalog, capsys
):
    market = _market(
        1,
        "awards",
        "Who will win the 2001 Laurel Prize?",
        [("Ari Vale", 0.334), ("Bea Lake", 0.333), ("Cal Finch", 0.333)],
    )
    for row, percent in zip(market["outcomes"], (34, 33, 33), strict=True):
        row["rendered_percent"] = percent
    original = deepcopy(market)
    assert _cards([market], catalog)[0]["answer_rp"] == 67
    assert market == original
    partial = deepcopy(market)
    del partial["outcomes"][1]["rendered_percent"]
    assert staging.stage([partial], catalog)["rejected_markets"] == {"stale_quote": 1}
    market["outcomes"].reverse()
    assert _cards([market], catalog) == _cards([original], catalog)

    monkeypatch.setattr(staging, "load_catalog", lambda: catalog)
    source, target = tmp_path / "input.json", tmp_path / "batch.json"
    source.write_text(json.dumps({"markets": [market]}))
    args = [str(source), "--review-batch", "--output", str(target)]
    staging.main(args)
    assert json.loads(capsys.readouterr().out) == {"Rodeo": 1}
    (draft,) = json.loads(target.read_text())["drafts"]
    assert set(draft["card"]) == {"category", "source", "prompt_text", "sub_text"}
    assert draft["card"]["prompt_text"].endswith("wins the 2001 Laurel Prize")

    # Still sums to 100, and each difference is only one point, but the point moved.
    market["outcomes"][0]["rendered_percent"] = 34
    market["outcomes"][2]["rendered_percent"] = 33
    assert staging.stage([market], catalog)["rejected_markets"] == {"stale_quote": 1}
    source.write_text(json.dumps({"markets": [market]}))
    refused = tmp_path / "refused.json"
    with pytest.raises(SystemExit) as stopped:
        staging.main([*args[:-1], str(refused)])
    assert stopped.value.code == 2 and not refused.exists()


@pytest.mark.parametrize(
    "patch", [{"kalshi_no_bid": True}, {"withheld": True}, {"is_winner": True}]
)
def test_whole_field_does_not_rescue_forbidden_quotes(markets, catalog, patch):
    rows = markets[1]["outcomes"]
    for row, p, rp in zip(rows, (0.334, 0.333, 0.333), (34, 33, 33), strict=True):
        row.update(probability=p, rendered_percent=rp)
    rows[-1].update(patch)
    result = staging.stage(markets[1:], catalog, include_rodeo=True)
    assert result == {"cards": [], "rejected_markets": {"unsafe_outcome": 1}}


@pytest.mark.parametrize("declared", [True, False])
def test_allocation_cannot_invent_a_favorite(markets, catalog, declared):
    rows = markets[1]["outcomes"]
    for row, p, rp in zip(rows, (0.336, 0.336, 0.328), (34, 33, 33), strict=True):
        row["probability"] = p
        if declared:
            row["rendered_percent"] = rp
    result = staging.stage(markets[1:], catalog, include_rodeo=True)
    kinds = {c["card_kind"] for c in result["cards"]}
    assert "everyone_but_favorite" not in kinds
    assert "group_by_fact" in kinds


def test_short_field_cannot_borrow_display_mass(markets, catalog):
    rows = markets[1]["outcomes"]
    rows[0].update(probability=0.32, rendered_percent=32)
    rows[1]["rendered_percent"] = 25
    rows[2]["rendered_percent"] = 43
    assert staging.stage(markets[1:], catalog)["rejected_markets"] == {"stale_quote": 1}


@pytest.mark.parametrize(
    "title",
    [
        "Who will win the presidential election?",
        "Who will win the favorite contest?",
        "Who will win the Laurel Prize at 50%?",
        "Who will win the award nominations?",
        "Will Ari win the Laurel Prize?",
    ],
)
def test_winner_wrapper_cannot_hide_an_unsafe_market(markets, catalog, title):
    markets[0]["name"] = title
    assert not staging.stage(markets[:1], catalog, include_rodeo=True)["cards"]


def test_review_checks_raw_candidates_before_reserving_markets(
    markets, catalog, monkeypatch, tmp_path
):
    pool = staging.stage(markets, catalog, include_rodeo=True)
    candidates = pool["cards"]
    assert {c["card_kind"] for c in candidates} == set(staging.review.REVIEW_KINDS)
    assert all(not staging.copy_faults(c) for c in candidates)
    duel = next(c for c in candidates if c["card_kind"] == "cross_world_duel")
    titles = {1: "2001 Laurel Prize", 2: "Cedar Cup"}
    duel["side_b"]["prompt"] += " 2001"
    assert "unsafe_copy" in staging.copy_faults(duel, titles=titles)
    duel["side_b"]["prompt"] = "A clear favorite at 42%"
    assert staging.copy_faults(duel)
    group = next(c for c in candidates if c["card_kind"] == "group_by_fact")
    group["sub"] = "An odds-on choice."
    single = next(c for c in candidates if c["card_kind"] == "everyone_but_favorite")
    pool["cards"] = [group, duel, single]
    monkeypatch.setattr(staging, "stage", lambda *args, **kw: pool)
    source, target = tmp_path / "input.json", tmp_path / "batch.json"
    source.write_text(json.dumps({"markets": markets}))
    staging.main([str(source), "--review-batch", "--output", str(target)])
    assert json.loads(target.read_text()) == staging.review.review_batch(
        [single], max_derived_per_run=30, synthetic=False
    )


def test_duplicate_market_id_is_refused_before_pairing(markets, catalog):
    markets[1]["id"] = markets[0]["id"]
    with pytest.raises(ValueError, match="duplicate_market"):
        staging.stage(markets, catalog)


def test_cli_rejects_duplicate_json_keys_without_creating_an_artifact(tmp_path, capsys):
    source = tmp_path / "input.json"
    target = tmp_path / "output.json"
    source.write_text('{"markets": ["private-fixture"], "markets": []}')
    with pytest.raises(SystemExit):
        staging.main([str(source), "--output", str(target)])
    assert not target.exists()
    assert "private-fixture" not in capsys.readouterr().err


def test_source_identity_cannot_be_reused_under_a_new_name(tmp_path, entities):
    entities[1]["verified_facts"]["country"]["source_id"] = "fixture-1"
    with pytest.raises(ValueError, match="duplicate_source_identity"):
        _load(tmp_path, entities)


def test_real_catalog_can_partition_a_field_by_country_and_school():
    catalog = staging.load_catalog()
    for mid, (domain, key) in enumerate([("golf", "country"), ("football", "alma_mater")], 1):
        groups = {}
        for e in catalog.values():
            if e["domain"] == domain and key in e["verified_facts"] and staging._safe(e["name"]):
                groups.setdefault(e["verified_facts"][key]["value"], []).append(e["name"])
        target = next(v for v in groups if len(groups[v]) >= 2)
        other = next(v for v in groups if v != target)
        market = _market(
            mid,
            domain,
            "Cedar Cup",
            [(groups[target][0], 0.31), (groups[target][1], 0.22), (groups[other][0], 0.47)],
        )
        assert any(
            c["formula"]["fact_key"] == key and c["answer_rp"] == 53
            for c in _cards([market], catalog)
        )
