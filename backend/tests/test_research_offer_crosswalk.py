"""Invented, ungraded seven-panel inventory. No warehouse or service calls."""

import io
import json
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import offer_crosswalk as check
from tools.research_loop.exposure import choice_identity
from tools.research_loop.schema import sha256_json


def row(key, **fields):
    return {
        "atom_id": key,
        "source": "example",
        "external_id": key,
        "story_cluster_id": key,
        "twin_equivalence_id": key,
        "entailment_group_id": key,
        "primary_entity": key,
        "secondary_entities": [],
        **fields,
    }


@pytest.fixture
def sample():
    from tests.test_research_mega4_handoff import example

    _, m, _ = example()
    versions = [f"w{i}" for i in range(1, 11)] + ["w7b"]
    history = {
        "manifest_pin": sha256_json(m),
        "current": [row(k) for k in m["member_facts"]],
        "catalog": [
            *(row(v) for v in versions),
            row("other", secondary_entities=["Test Subject"]),
            row("left", market_id=1),
            row("right", market_id=2),
            row("bound"),
            row("exposed"),
        ],
        "sealed": [row("reserved")],
        "offers": [
            {
                "version": v,
                "offer_id": "first",
                "atom_ids": [v, "other"] if v == "w7" else [v],
                "answered": v != "w7",
            }
            for v in versions
        ],
        "arena_duels": [{"duel_id": "sample", "card_a_id": "1", "card_b_id": 2}],
        "comparison_keys": [{"identity": choice_identity("fun:example:bound")}],
        "comparison_exposure": [{"atom_id": "exposed"}],
    }
    return m, history


def audit(m, data):
    return check.audit_union(
        m, data, manifest_pin=sha256_json(m), crosswalk_pin=sha256_json(data)
    )


def member(m, data, visible, position=0):
    drawn = set(m["mapping"].values())
    k = next(
        r["members"][position] for r in m["forecast"] if (r["key"] in drawn) == visible
    )
    return next(r for r in data["current"] if r["atom_id"] == k)


def test_renamed_contract_on_unanswered_second_leg_and_undrawn_pair(sample):
    m, data = sample
    assert not audit(m, data)["flagged_pairs"]
    for drawn, old in ((True, "other"), (False, "w7b")):
        # Only an older revision supplies the source. Neither the atom key
        # nor the latest cluster is shared with the offered record.
        target = member(m, data, drawn, 1)
        data["catalog"].append(row(old, external_id=target["external_id"]))
    expected = audit(m, data)
    assert expected["offered_identity_members"] == 2
    assert expected["flagged_pairs"] == 2 and expected["flagged_drawn"] == 1
    rng = random.Random(472)
    for _ in range(10):
        for field in ("offers", "catalog", "current"):
            rng.shuffle(data[field])
        assert audit(m, data) == expected


@pytest.mark.parametrize(
    "previous", ["w1", "w7", "w7b", "w10", "left", "right", "bound", "exposed"]
)
def test_offer_reaches_indirect_connector_across_revisions(sample, previous):
    m, data = sample
    data["catalog"].extend(
        [
            row(previous, source="original", external_id="contract"),
            row(
                "first",
                source="original",
                external_id="contract",
                twin_equivalence_id="shared",
            ),
            row("last", twin_equivalence_id="shared", entailment_group_id="family"),
        ]
    )
    member(m, data, False)["entailment_group_id"] = "family"
    assert audit(m, data)["offered_identity_members"] == 1


@pytest.mark.parametrize(
    "field",
    [
        "primary_entity",
        "secondary_entity",
        "secondary_entities",
        "alias_subject_id",
        "sem__secondary_entity",
    ],
)
def test_subject_repeat_across_roles(sample, field):
    m, data = sample
    target = member(m, data, True)
    value = "ent_will_test_subject"
    target[field] = ["unused", value] if field == "secondary_entities" else value
    r = audit(m, data)
    assert r["offered_subject_members"] == 1 and r["offered_identity_members"] == 0
    assert r["flagged_drawn"] == 1


@pytest.mark.parametrize(
    "field",
    [
        "atom_id",
        "external_id",
        "story_cluster_id",
        "twin_equivalence_id",
        "entailment_group_id",
    ],
)
def test_holdout_has_exact_closure_but_does_not_ban_unoffered_names(sample, field):
    m, data = sample
    target = member(m, data, False)
    data["sealed"][0]["primary_entity"] = target["primary_entity"]
    data["catalog"].append(row("bank", secondary_entities=[target["primary_entity"]]))
    target.update(source="different", external_id="reserved")
    assert not audit(m, data)["flagged_pairs"]
    target["source"] = "example"
    target["external_id"] = "new"
    data["sealed"][0][field] = target[field]
    r = audit(m, data)
    assert r["holdout_members"] == 1 and r["flagged_drawn"] == 0


def test_union_duplicates_count_both_positions(sample):
    m, data = sample
    a = member(m, data, True)
    b = member(m, data, False)
    a["secondary_entities"] = [b["primary_entity"]]
    r = audit(m, data)
    assert (
        r["duplicate_members"] == 2
        and r["flagged_pairs"] == 2
        and r["flagged_drawn"] == 1
    )


@pytest.mark.parametrize(
    "break_link",
    [
        lambda d: d["current"].pop(),
        lambda d: d["current"][0].pop("secondary_entities"),
        lambda d: d["current"][1].update(secondary_entities="bad"),
        lambda d: d["current"][1].update(secondary_entities=["unknown"]),
        lambda d: d["sealed"][0].pop("twin_equivalence_id"),
        lambda d: d["offers"].pop(),
        lambda d: d["offers"][6]["atom_ids"].append("missing"),
        lambda d: d["arena_duels"][0].update(card_b_id=3),
        lambda d: d["catalog"].pop(),
        lambda d: d["comparison_keys"][0].update(
            identity=choice_identity("fun:example:unmapped")
        ),
        lambda d: d["comparison_exposure"].clear(),
        lambda d: d.update(manifest_pin="0" * 64),
    ],
)
def test_missing_evidence_is_not_an_empty_result(sample, break_link):
    m, data = sample
    break_link(data)
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)


def test_cli_is_aggregate_only_and_fails_closed(sample, monkeypatch, capsys):
    m, data = sample

    def run(text):
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))
        monkeypatch.setattr(sys, "argv", ["check", sha256_json(m), sha256_json(data)])
        status = check.main()
        output = capsys.readouterr()
        assert not output.err and "Test Subject" not in output.out
        return status, json.loads(output.out)

    payload = {"manifest": m, "crosswalk": data}
    assert run(json.dumps(payload))[0] == 2  # too little history for this wave
    monkeypatch.setattr(check, "_check_coverage", lambda *_: None)
    assert run(json.dumps(payload))[0] == 0
    original = json.dumps(payload)
    member(m, data, False)["external_id"] = "other"
    assert run(original)[0] == 2
    status, result = run(json.dumps(payload))
    assert status == 1 and result["flagged_pairs"] == 1
    assert all(type(v) is int for v in result.values())
    assert run('{"Test Subject":1,"Test Subject":2}')[0] == 2


def test_original_and_rewritten_clusters_both_bind_to_the_member(sample):
    m, data = sample
    target = member(m, data, False)
    key = target["atom_id"]
    offered = data["offers"][6]
    assert offered["version"] == "w7"
    offered["story_cluster_ids"] = ["other-cluster", m["member_facts"][key]["story"]]
    target["story_cluster_id"] = "different"
    result = audit(m, data)
    assert result["offered_identity_members"] == 1 and result["flagged_drawn"] == 0
    offered["story_cluster_ids"].pop()
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)


def test_identical_namespaces_are_not_interchangeable(sample):
    m, data = sample
    member(m, data, True).update(twin_equivalence_id="unrelated")
    data["sealed"][0]["entailment_group_id"] = "unrelated"
    assert audit(m, data)["flagged_pairs"] == 0


def test_comparison_needs_historical_subjects_even_if_current_key_matches(sample):
    m, data = sample
    target = member(m, data, True)
    data["comparison_keys"] = [
        {"identity": choice_identity("fun:example:" + target["external_id"])}
    ]
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)


def test_receipt_subject_survives_catalog_rename_without_joining_holdouts(sample):
    m, data = sample
    data["offers"][6]["entity_keys"] = ["receipt-name", "second subject"]
    member(m, data, True)["secondary_entities"] = ["ent_will_second_subject"]
    report = audit(m, data)
    assert report["offered_subject_members"] == report["flagged_pairs"] == 1
    assert not report["offered_identity_members"] and not report["holdout_members"]
    data["offers"][6]["entity_keys"].pop()
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)


def test_unoffered_bank_cannot_fill_a_history_gap(sample):
    m, data = sample
    data["offers"][9]["version"] = "w10_local_bank"
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)
    data["empty_versions"] = ["w10"]
    data["offers"][9]["version"] = "w10"
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)
    del data["offers"][9]
    member(m, data, False)["secondary_entities"] = ["w10"]
    assert audit(m, data)["flagged_pairs"] == 0


@pytest.mark.parametrize("field", ["arena_duels", "offers"])
def test_duplicate_receipt_cannot_pad_history(sample, field):
    m, data = sample
    data[field].append(dict(data[field][0]))
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)


def test_cli_inventory_requires_both_kinds_per_version_and_distinct_references():
    counts = {
        "sealed_atoms": 14534,
        "sealed_contracts": 14534,
        "sealed_clusters": 2297,
        "comparison_keys": 742,
        "comparison_atoms": 89,
        "arena_duels": 49,
    }
    data = {
        "offers": [
            {"version": v, "atom_ids": list(range(n))}
            for v in check.WAVES
            for n in [1, 2]
            for _ in range(50)
        ]
    }
    check._check_coverage(data, counts)
    for field, n in counts.items():
        with pytest.raises(ValueError, match="crosswalk"):
            check._check_coverage(data, {**counts, field: n - 1})
    next(r for r in data["offers"] if r["version"] == "w7")["atom_ids"].append(1)
    with pytest.raises(ValueError, match="crosswalk"):
        check._check_coverage(data, counts)


def test_direct_subject_counts_are_independent_of_repeated_contracts(sample):
    m, data = sample
    member(m, data, True)["external_id"] = "other"
    assert audit(m, data)["offered_subject_members"] == 0
    member(m, data, False)["primary_entity"] = "test subject"
    report = audit(m, data)
    assert report["offered_subject_members"] == report["offered_identity_members"] == 1
    assert report["flagged_pairs"] == 2


def test_prior_subject_on_a_revision_of_the_proposed_contract(sample):
    m, data = sample
    data["catalog"].append(
        row(
            "renamed",
            external_id=member(m, data, False)["external_id"],
            subject="test subject",
        )
    )
    report = audit(m, data)
    assert (
        report["offered_subject_members"] == 1
        and not report["offered_identity_members"]
    )


def test_original_comparison_binding_keeps_venue_case_and_exact_external_id(sample):
    m, data = sample
    data["catalog"].append(row("old", source="Example", external_id="Ref"))
    data["comparison_keys"] = [{"identity": choice_identity("fun:Example:Ref")}]
    member(m, data, False)["external_id"] = "ref"
    assert not audit(m, data)["flagged_pairs"]
    member(m, data, True)["external_id"] = "Ref"
    assert audit(m, data)["flagged_drawn"] == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_retired_alias_chain_catches_unseen_spelling_without_merging_costars(
    sample, reverse
):
    m, data = sample
    data["catalog"].extend(
        [
            row(
                "retired",
                primary_entity="Test Subject",
                alias_subject_id="identity1",
                secondary_entities=["different person"],
            ),
            row("retired", primary_entity="new name", alias_subject_id="identity1"),
            row(
                "later",
                primary_entity="NEW NAME",
                normalized_subject_key="another spelling",
            ),
        ]
    )
    if reverse:
        data["catalog"].reverse()
    member(m, data, True)["primary_entity"] = "different person"
    member(m, data, False)["secondary_entities"] = ["another spelling"]
    result = audit(m, data)
    assert result["offered_subject_members"] == result["flagged_pairs"] == 1
    assert result["offered_identity_members"] == result["flagged_drawn"] == 0


def test_alias_chain_between_unoffered_members_invalidates_both_only(sample):
    m, data = sample
    for visible, label in [(True, "alias a"), (False, "alias b")]:
        member(m, data, visible)["secondary_entities"] = [label]
        data["catalog"].append(row(label, alias_subject_id="linked"))
    result = audit(m, data)
    assert result["duplicate_members"] == result["flagged_pairs"] == 2
    assert result["offered_subject_members"] == result["holdout_members"] == 0


@pytest.mark.parametrize("composite_first", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_kalshi_alias_on_unanswered_offer_and_undrawn_reserve(
    sample, composite_first, reverse
):
    m, data = sample
    # The second leg changed every identifier except its ticker.
    old = next(r for r in data["catalog"] if r["atom_id"] == "other")
    for drawn, prior, ticker in [(True, old, "M"), (False, data["sealed"][0], "N")]:
        current = member(m, data, drawn, 1)
        full, bare = (prior, current) if composite_first else (current, prior)
        full.update(source="Kalshi", external_id=f"E:{ticker}")
        bare.update(source="kalshi", external_id=ticker)
    if reverse:
        data["catalog"].reverse()
        data["current"].reverse()
    result = audit(m, data)
    assert result["offered_identity_members"] == result["holdout_members"] == 1
    assert result["sealed_contracts"] == 1  # Derived keys cannot pad coverage.
    assert result["duplicate_members"] == result["offered_subject_members"] == 0
    assert result["flagged_pairs"] == 2 and result["flagged_drawn"] == 1


@pytest.mark.parametrize(
    "source, external, expected",
    [("kalshi", "M", 2), ("kalshi", "E:N", 0), ("kalshi", "E", 0), ("other", "M", 0)],
)
def test_kalshi_alias_duplicates_across_draw_boundary(
    sample, source, external, expected
):
    m, data = sample
    member(m, data, True, 1).update(source="kalshi", external_id="E:M")
    member(m, data, False, 1).update(source=source, external_id=external)
    result = audit(m, data)
    assert result["duplicate_members"] == result["flagged_pairs"] == expected
    assert result["flagged_drawn"] == expected // 2


def test_kalshi_bare_comparison_requires_a_historical_binding(sample):
    m, data = sample
    data["comparison_keys"] = [{"identity": choice_identity("fun:kalshi:M")}]
    member(m, data, False).update(source="kalshi", external_id="M")
    data["catalog"].append(row("sibling", source="kalshi", external_id="E:N"))
    with pytest.raises(ValueError, match="crosswalk"):
        audit(m, data)
    data["catalog"].append(row("prior", source="kalshi", external_id="E:M"))
    result = audit(m, data)
    assert result["offered_identity_members"] == result["flagged_pairs"] == 1
    assert result["flagged_drawn"] == 0
