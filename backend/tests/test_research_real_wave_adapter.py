"""All evidence here is invented. Never open the private warehouse in CI."""

import json
import sys
from hashlib import sha256
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.research_loop import real_wave_adapter as wave


def fixture():
    batch = "batch"
    key = {
        "batch_id": batch,
        "manifest_sha256": "deck",
        "entries": [
            {"draft_id": "d", "combo_id": "c", "atom_ids": ["a", "b"], "arm": "model"}
        ],
    }
    deck = {"batch_id": batch, "drafts": [{"draft_id": "d"}]}
    at = "2001-01-01T00:00:01+00:00"
    pred = {
        "batch_id": batch,
        "manifest_sha256": "deck",
        "target_kind": "combination",
        "target_key": "c",
        "acquisition_arm": "model",
        "meta_json": json.dumps({"draft_id": "d", "atom_ids": ["a", "b"]}),
        "frozen_at": "2001-01-01T00:00:00Z",
    }
    receipt = {
        "hashes": {"w9_test_blind_sha256": "deck", "w9_test_private_key_sha256": "key"},
        "imports": {
            batch: {
                "http_status": 200,
                "receipt": {"batch_id": batch, "count": 1},
                "imported_at_utc": at,
            }
        },
        "readback_checks": {
            batch: {"http_status": 200, "count": 0, "checked_at_utc": at}
        },
    }
    return key, deck, [pred], receipt, "w9_test", "deck", "key"


def test_preimport_only():
    args = fixture()
    assert wave.verify(*args) == ({"d": args[2][0]}, True)
    del args[3]["hashes"]["w9_test_private_key_sha256"]
    assert wave.verify(*args)[1] is False


@pytest.mark.parametrize(
    "mutation",
    [
        lambda k, d, p, r: p.update(frozen_at="2000-12-31T19:00:01-05:00"),
        lambda k, d, p, r: p.update(frozen_at="2001-01-01"),
        lambda k, d, p, r: p.update(target_key="other"),
        lambda k, d, p, r: p.update(manifest_sha256="old"),
        lambda k, d, p, r: p.update(acquisition_arm="other"),
        lambda k, d, p, r: k["entries"][0]["atom_ids"].reverse(),
        lambda k, d, p, r: r["hashes"].update(w9_test_private_key_sha256="old"),
        lambda k, d, p, r: r["readback_checks"]["batch"].update(count=1),
        lambda k, d, p, r: d["drafts"].append(d["drafts"][0]),
        lambda k, d, p, r: r["imports"]["batch"].update(http_status=409),
    ],
)
def test_binding_mutations(mutation):
    args = fixture()
    mutation(args[0], args[1], args[2][0], args[3])
    with pytest.raises(ValueError):
        wave.verify(*args)


def test_identity_and_complete_answers():
    r = {"set": "batch", "item_key": "x", "draft_id": "x", "answer": "great"}
    e = {"batch_id": "batch", "count": 1, "rows": [r]}
    assert wave.answers(e, "batch", {"x": 1}) == {"x": "great"}
    for rows in (
        [],
        [r, r],
        [dict(r, set="other")],
        [dict(r, item_key="b")],
        [dict(r, answer="pass")],
    ):
        with pytest.raises(ValueError):
            wave.answers(dict(e, rows=rows), "batch", {"x": 1})


def test_transitive_seal_and_unanswered():
    a = wave.Archive.__new__(wave.Archive)
    a.groups = g = wave.Closure()
    g.add({"atom_id": "x", "story_cluster_id": "s", "alias_subject_id": "t"})
    g.add({"atom_id": "y", "alias_subject_id": "t", "parent_group_id": "p"})
    g.add({"atom_id": "z", "parent_group_id": "p"})
    c = wave.Card("w8", "combos", {"atom_ids": ["f", "z"]}, {}, "dull")
    a.reserved = a.roots(["x"])
    assert not a.development(c)
    a.reserved = set()
    a.prior = {"w8": a.roots(["y"])}
    assert a.development(c) and not a.novel(c)
    c.answer = None
    assert not a.development(c)


def test_manifest_requires_pin_and_individual_hashes(tmp_path):
    doc = json.dumps({"sha256": {"a": sha256(b"[]").hexdigest()}}).encode()
    (tmp_path / "MANIFEST.json").write_bytes(doc)
    pin = sha256(doc).hexdigest()
    (tmp_path / "a").write_bytes(b"[]")
    assert wave.Files(tmp_path, pin)("a") == []
    with pytest.raises(ValueError):
        wave.Files(tmp_path, "other")
    (tmp_path / "a").write_bytes(b"{}")
    with pytest.raises(ValueError):
        wave.Files(tmp_path, pin)


def test_preferences_and_claims():
    row = {
        "judgment_uid": "a",
        "grader_id": "one",
        "surface": "label_fun_choice",
        "population_regime": "comparisons_861_market",
        "raw_grade": "neither",
        "canonical_grade": "both",
        "judgment_type": "pairwise_pref",
        "is_sealed_eval": 0,
    }
    counts, _, _ = wave.warehouse(
        [row, dict(row, judgment_uid="b", surface="label_claim")]
    )
    assert counts["preferences"] == counts["claims"] == 1
    with pytest.raises(ValueError):
        wave.warehouse([dict(row, canonical_grade="neither")])


@pytest.mark.parametrize(
    "slot,answer",
    [
        ("shareable", "left"),
        ("interesting", "right"),
        ("neither", "both"),
        ("dull", "neither"),
    ],
)
@pytest.mark.parametrize("encoding", ["raw_db", "canonical"])
@pytest.mark.parametrize("reversed_sides", [False, True])
def test_choice_decoded_once_and_whole_exposure(slot, answer, encoding, reversed_sides):
    left, right = ["a", "b"], ["c"]
    if reversed_sides:
        left, right = right, left
    r = {
        "judgment_uid": "row",
        "grader_id": "one",
        "surface": "label_fun_choice",
        "judgment_type": "pairwise_pref",
        "raw_grade": slot if encoding == "raw_db" else answer,
        "canonical_grade": answer,
        "shown_text_json": json.dumps({"grade_encoding": encoding}),
        "is_sealed_eval": 0,
        "atom_ids_json": json.dumps(left),
        "right_atom_ids_json": json.dumps(right),
    }
    counts, seen, held = wave.warehouse([r])
    assert counts["preferences"] == 1 and seen == {"a", "b", "c"} and not held
    counts, seen, held = wave.warehouse([dict(r, is_sealed_eval=1)])
    assert counts["sealed"] == 1 and seen == held == {"a", "b", "c"}
    with pytest.raises(ValueError, match="decoding"):
        wave.warehouse(
            [dict(r, canonical_grade="left" if answer != "left" else "right")]
        )
    with pytest.raises(ValueError, match="encoding"):
        wave.warehouse([dict(r, shown_text_json="{}")])


def _choice_atom(k):
    return {
        "atom_id": k,
        "atom_kind": "binary_market",
        "source": "venue",
        "external_id": k,
    }


@pytest.mark.parametrize("swap", [False, True])
@pytest.mark.parametrize("group", [False, True])
def test_partial_sides_survive_and_resolve_later(swap, group):
    left = ["fun:venue:a"]
    right = ["fun:venue:a", "fun:venue:b", "fun:venue:c"] if group else ["fun:venue:c"]
    if swap:
        left, right = right, left
    doc = {"left_keys": left, "right_keys": right, "grade_encoding": "canonical"}
    r = {
        "judgment_uid": "entry",
        "grader_id": "example",
        "surface": "label_fun_choice",
        "is_sealed_eval": 0,
        "judgment_type": "group_vs_single" if group else "pairwise_pref",
        "raw_grade": "neither",
        "canonical_grade": "neither",
        "atom_ids_json": "[]",
        "right_atom_ids_json": "[]",
        "shown_text_json": json.dumps(doc),
    }
    cat = [_choice_atom("a"), _choice_atom("b")]
    counts, seen, held = wave.warehouse([r], atoms=cat)
    assert seen == ({"a", "b"} if group else {"a"}) and not held
    assert counts["preferences"] == 1 and not counts["comparison_history"]["complete"]
    assert counts["comparison_history"]["unresolved_bindings"] == 1
    _, seen2, held2 = wave.warehouse([dict(r, is_sealed_eval=1)], atoms=cat)
    assert seen == seen2 == held2
    for carry in (seen, seen2, held2):
        assert carry.resolve([_choice_atom("c")]) == set()
        assert carry == ({"a", "b", "c"} if group else {"a", "c"})
    # A damaged display can leave no judgment. The structural indexes still apply.
    counts, blocked, _ = wave.warehouse(
        [],
        atoms=cat,
        comparison_exposure=[{"atom_id": "a"}],
        comparison_keys=[
            {"identity": wave.choice_identity("fun:venue:b")},
            {"identity": wave.choice_identity("fun:venue:c")},
        ],
    )
    assert (
        counts["rows"] == 0
        and blocked == {"a", "b"}
        and not counts["comparison_history"]["complete"]
    )
    assert not blocked.resolve([_choice_atom("c")]) and blocked == {"a", "b", "c"}


def test_equal_membership_keeps_independent_pending_choices():
    def binding(key):
        return wave.choice_identity(f"fun:venue:{key}")

    left = wave.Exclusions([binding("a"), binding("b")])
    right = wave.Exclusions([binding("c")])
    right.add("a")
    assert left.resolve([_choice_atom("a")]) == {binding("b")}
    assert left == right == {"a"} == left
    assert frozenset(left) == right and left != ["a"]
    assert left.resolve([]) == {binding("b")}
    assert right.resolve([_choice_atom("b")]) == {binding("c")}
    assert not left.resolve([_choice_atom("b")])
    assert left != right and right != left
    assert not right.resolve([_choice_atom("c")])
    assert left == {"a", "b"} and right == {"a", "c"}
    assert not left.resolve([]) and not right.resolve([])


@pytest.mark.parametrize("missing", ["atom_kind", "source", "external_id"])
@pytest.mark.parametrize("kind", ["binary_market", "field_market"])
@pytest.mark.parametrize("order", ["sparse_first", "full_first", "both_sparse"])
def test_archive_resolves_whole_records_across_catalogs(
    monkeypatch, missing, kind, order
):
    # The same atom can have more complete identity data in a later catalog.
    # Never fill gaps using fields from another record, or replace scoring data.
    full = dict(_choice_atom("x"), atom_kind=kind)
    sparse = dict(full, story_cluster_id="linked")
    del sparse[missing]
    other = full.copy()
    if order == "both_sparse":
        del other["source" if missing != "source" else "external_id"]
    first, second = (other, sparse) if order == "full_first" else (sparse, other)
    pair = wave.Card(
        "w9",
        "combos",
        {"atom_ids": ["sibling", "peer"]},
        {},
        "keep",
        {"frozen_at": "2001-01-02T00:00:00Z"},
    )
    monkeypatch.setattr(wave, "cards", lambda _: [pair])
    monkeypatch.setattr(wave, "local_bank", lambda _: [])
    monkeypatch.setattr(wave, "arena_rows", lambda _: [])
    sealed = {
        "judgment_uid": "row",
        "grader_id": "fixture",
        "is_sealed_eval": 1,
        "surface": "label_fun_choice",
        "shown_text_json": json.dumps({"left_keys": ["fun:venue:x"]}),
    }

    def files(path):
        if path.endswith("unified_judgments.jsonl"):
            return [sealed]
        if path.endswith(".jsonl"):
            return []
        if path.startswith(wave.BANK):
            return {"members": []}
        if path.startswith(wave.ROOT):
            rows = {
                "w6": [first],
                "w7": [second],
                "w9": [
                    {"atom_id": "sibling", "story_cluster_id": "linked"},
                    dict(_choice_atom("control"), source="elsewhere", external_id="x"),
                ],
            }
            return {
                "created_at_utc": "2001-01-01T00:00:00Z",
                "markets": rows[path.removeprefix(wave.ROOT).split("_", 1)[0]],
            }
        return {"rows": []}

    files.hashes = {}
    a = wave.Archive(files)
    matched = order != "both_sparse"
    assert a.meta["x"] == first
    assert a.extra == ({"x"} if matched else set())
    assert a.reserved == (a.roots(["sibling"]) if matched else set())
    assert a.development(pair) == (not matched)
    assert a.roots(["control"]).isdisjoint(a.seen | a.reserved)


@pytest.mark.parametrize(
    "subject",
    [
        "sem__primary_entity",
        "sem__secondary_entity",
        "primary_entity",
        "secondary_entity",
        "entity_key",
        "normalized_subject_key",
        "alias_subject_id",
        "entity_key_struct",
    ],
)
def test_cross_catalog_subject_quarantine(subject):
    # Only a superseded record links an excluded comparison to the other story.
    graph = wave.Closure()
    graph.add({"atom_id": "shown", subject: "Example Subject"})
    graph.add({"atom_id": "shown", "story_cluster_id": "old"})
    graph.add({"atom_id": "related", "entity_key": "ent_will_example_subject"})
    graph.add({"atom_id": "distinct", "entity_key": "Example Other"})
    graph.entry(
        {"atom_ids": ["part", "peer"], "entity_keys": ["EXAMPLE-SUBJECT", "Other"]}
    )
    blocked = graph.find(("atom", "shown"))
    assert graph.find(("atom", "related")) == graph.find(("atom", "part")) == blocked
    for key in ("distinct", "peer"):
        assert graph.find(("atom", key)) != blocked


def test_subject_quarantine_ignores_missing_and_unknown():
    g = wave.Closure()
    for key in ("a", "b"):
        g.add(
            {"atom_id": key, "secondary_entity": "unknown", "sem__primary_entity": None}
        )
    assert g.find(("atom", "a")) != g.find(("atom", "b"))
