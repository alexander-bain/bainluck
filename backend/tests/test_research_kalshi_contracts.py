"""Synthetic structural keys only."""

import sqlite3
from datetime import UTC

import pytest

from tools.research_loop.contract_keys import contract_keys, shown_keys
from tools.research_loop.exposure import _resolved_choices, choice_identity
from tools.research_loop.real_wave_adapter import Closure, Exclusions
from tools.research_loop.split_guard import excluded_stories


def atom(key, external, venue="kalshi", kind="field_outcome_leg"):
    return {"atom_id": key, "atom_kind": kind, "source": venue, "external_id": external}


@pytest.mark.parametrize("reverse", [False, True])
def test_warehouse_and_bare_ticker_share_one_component_in_both_orders(reverse):
    rows = [
        atom("a", "E:M"),
        atom("b", "M", kind="binary_market"),
        atom("c", "E:N"),
        atom("d", "E"),
        atom("e", "M", "polymarket"),
    ]
    graph = Closure()
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE market_atoms(story_cluster_id, is_sealed_eval, source, external_id)"
    )
    for row in reversed(rows) if reverse else rows:
        graph.add(row)
        held = row["atom_id"] == ("b" if reverse else "a")
        db.execute(
            "INSERT INTO market_atoms VALUES (?, ?, ?, ?)",
            (row["atom_id"], held, row["source"], row["external_id"]),
        )
    root = graph.find(("atom", "a"))
    assert {k for k in "abcde" if graph.find(("atom", k)) == root} == {"a", "b"}
    assert excluded_stories(db) == {"a", "b"}


def test_opaque_prior_choice_finds_leg_even_if_binary_disappeared():
    prior = choice_identity("fun:kalshi:M")
    blocked = Exclusions({prior})
    assert blocked.resolve([atom("a", "E:N")]) == {prior}
    assert not blocked.resolve([atom("b", "E:M")])
    assert not blocked.resolve([atom("c", "M", kind="binary_market")])
    assert blocked == {"b", "c"}
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE market_atoms(source, external_id, atom_kind, story_cluster_id)"
    )
    db.executemany(
        "INSERT INTO market_atoms VALUES (?, ?, 'field_outcome_leg', ?)",
        [("kalshi", "E:M", "b"), ("kalshi", "E:N", "a"), ("polymarket", "E:M", "c")],
    )
    assert set(_resolved_choices(db, {("scope", prior)})) == {("scope", "b")}


def test_exact_composite_binding_and_bare_counterpart_survive():
    assert shown_keys("fun:kalshi:E:M") == {"fun:kalshi:E:M", "fun:kalshi:M"}
    assert shown_keys("fun:polymarket:E:M") == {"fun:polymarket:E:M"}
    bound = Exclusions({choice_identity("fun:kalshi:E:M")})
    assert not bound.resolve([atom("a", "E:M")])
    assert bound == {"a"}


@pytest.mark.parametrize("other", [":M", "E:", "E:X:M", "E:N", "E: "])
def test_no_empty_or_ambiguous_tail(other):
    assert not set(contract_keys("kalshi", other)) & set(contract_keys("kalshi", "M"))


def test_registry_preserves_original_digest_and_adds_only_the_ticker():
    from tools.research_loop.atomize import _identity_digests
    from tools.research_loop.schema import sha256_json

    def digest(key):
        return bytes.fromhex(sha256_json(["venue", ["kalshi", key]]))

    row = atom("a", "E:M")
    row.update(
        alias_subject_id=None,
        parent_group_id=None,
        twin_equivalence_id=None,
        entailment_group_id=None,
        canonical_proposition="sample",
    )
    saved = set(_identity_digests(row))
    assert {digest("E:M"), digest("M")} <= saved
    assert digest("E") not in saved


@pytest.mark.parametrize("tampered", [False, True])
def test_predecessor_requires_exact_registry_binding_before_deriving_ticker(
    tmp_path, tampered
):
    import json
    from datetime import datetime

    from tools.research_loop.atomize import (
        _inherit_splits,
        _registry_digest,
        _UnionFind,
    )
    from tools.research_loop.checkpoints import StageError
    from tools.research_loop.schema import sha256_json

    path = tmp_path / "previous.sqlite"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE catalog_snapshots(snapshot_id, exported_at);
        INSERT INTO catalog_snapshots VALUES ('snap','2001-01-01T00:00:00Z');
        CREATE TABLE run_metadata(key,value_json);
        CREATE TABLE market_atoms(snapshot_id,atom_id,story_cluster_id,cv_fold,
            is_sealed_eval,source,external_id,atom_kind,alias_subject_id);
        INSERT INTO market_atoms VALUES ('snap','a','prior',0,1,'kalshi','E:M','field_outcome_leg',NULL);
        CREATE TABLE atom_semantics(atom_id,primary_entity,secondary_entity);
        CREATE TABLE story_membership(identity_digest,story_cluster_id,cv_fold,is_sealed_eval);
        CREATE TABLE unified_judgments(grader_id,atom_ids_json,right_atom_ids_json,shown_text_json,surface);
    """)

    def digest(key):
        return bytes.fromhex(sha256_json(["venue", ["kalshi", key]]))

    db.execute(
        "INSERT INTO story_membership VALUES (?, 'prior', 0, 1)", (digest("E:M"),)
    )
    db.execute(
        "INSERT INTO run_metadata VALUES ('story_membership_v1',?)",
        (json.dumps(_registry_digest(db)),),
    )
    if tampered:
        db.execute("UPDATE market_atoms SET external_id='E:N'")
    db.commit()
    db.close()
    positions = {}
    args = (path, _UnionFind(0), positions, datetime(2002, 1, 1, tzinfo=UTC))
    if tampered:
        with pytest.raises(StageError, match="Unbound predecessor"):
            _inherit_splits(*args)
    else:
        _inherit_splits(*args)
        assert positions[digest("M")] == positions[digest("E:M")]
        assert digest("E") not in positions


def test_raw_offer_excludes_a_bare_revision_without_exposing_sibling():
    import json

    from tools.research_loop.real_wave_adapter import _shown_bindings

    left, right = _shown_bindings(
        {
            "shown_text_json": json.dumps(
                {
                    "left_keys": ["fun:kalshi:E:M"],
                    "right_keys": ["fun:kalshi:F:R"],
                }
            )
        }
    )
    offered = Exclusions(left | right)
    offered.resolve(
        [
            atom("a", "M", kind="binary_market"),
            atom("b", "R", kind="binary_market"),
            atom("c", "N", kind="binary_market"),
        ]
    )
    assert offered == {"a", "b"}
