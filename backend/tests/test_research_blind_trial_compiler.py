"""Invented trials. No serialized assignments or graded records."""

import itertools
import random
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest

from . import test_research_blind_trial as six

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.research_loop import blind_trial as trial
from tools.research_loop import wave_integrity as audit
from tools.research_loop.schema import sha256_json


def seven():
    data = six.fixture()
    atoms = {a["key"]: a for a in data["market_atoms"]}
    for i in range(150, 175):
        r = {
            **data["forecasts"][i - 150],
            "key": f"slot{i}",
            "members": [f"m{10 + 2 * i}", f"m{11 + 2 * i}"],
            "panel": 6,
        }
        r["display_hash"] = sha256_json(trial.face(r, atoms))
        data["forecasts"].append(r)
    for i, r in enumerate(data["forecasts"]):
        j = i % 5
        r.update(
            draw_commitment=sha256_json([472, six.stamp(2), 7]),
            topic="Culture" if j < 4 else "Sports",
            bridge_family=str(j // 2),
        )
    return data


def compile_seven(data):
    pytest.importorskip("scipy.optimize")
    return trial.compile_trial(
        data, audit.commitment(data), seed=472, stamp=six.stamp(2), panels=7
    )


def test_real_compiler_path():
    data = seven()
    blind, m, pin = compile_seven(data)
    assert len(blind) == 90 and len(m["forecast"]) == 175 and m["audit"]["cards"] == 175
    assert m["common_probability"] == [4, 21] and m["power"] == pytest.approx(
        six.reference(35)
    )
    assert m["tickets"] == {"panel_tickets": 7, "two": 105, "three": 455}
    assert sorted(len(x["draw"]) for x in m["panels"]) == [2] + [3] * 6
    assert Counter(tuple(x["conditional_weight"]) for x in m["panels"]) == {
        (15, 2): 1,
        (5, 1): 6,
    }
    for rows in data.values():
        rows.reverse()
    assert compile_seven(data) == (blind, m, pin)
    saves = six.answers(blind, m)
    report = trial.score(blind, m, pin, saves, first_saves=six.receipts(pin, saves))
    assert report["delta_great20"] == 5 and report["ht_per20"][0]["keep"] == 20
    assert report["matched_p"] == 2 / 2**35
    assert report["cluster_p"] == 2 / 2**21
    assert report["whole_margin_p"] == 2 / 2**7
    assert report["across_panel_cluster_p"] == 2 / 2**3
    m["panels"][0]["draw"] = ()
    with pytest.raises(ValueError, match="changed trial"):
        trial.score(blind, m, pin, saves, first_saves=six.receipts(pin, saves))


@pytest.mark.parametrize(
    "field", ["topic", "bridge_family", "control", "draw_commitment", "verified"]
)
def test_repin_cannot_waive_facts(field):
    data = seven()
    r = data["forecasts"][15]
    r[field] = not r[field] if isinstance(r[field], bool) else "changed"
    with pytest.raises(ValueError):
        compile_seven(data)


def test_recovery_and_exact_law():
    for k, tickets in trial._COMMON.items():
        for j in range(15):
            assert Fraction(sum(j in t for t in tickets), len(tickets)) == Fraction(
                k, 15
            )
    assert Fraction(2 + 6 * 3, 7 * 15) == Fraction(4, 21)
    assert (
        trial.readiness([12] + [13] * 6, trial.VERSIONS, panels=7)["missing_union"]
        == 85
    )
    rng = random.Random(472)
    panels = [
        {
            "shared": list(range(i, i + 15)),
            "changes": [(i + j, i + j + 5) for j in range(15, 20)],
        }
        for i in range(0, 175, 25)
    ]
    hits = {i for i in range(175) if rng.random() < 0.37}
    expected = sum(
        int(b in hits) - int(a in hits) for cell in panels for a, b in cell["changes"]
    )
    short = Counter()
    for _ in range(10000):
        _, chosen = trial._sample(panels, rng)
        assert len(set(chosen)) == len(chosen) == 90
        observed = hits.intersection(chosen)
        totals = [0, 0]
        for i, cell in enumerate(panels):
            w, d = cell["conditional_weight"]
            if d == 2:
                short[i] += 1
            common = sum(k in observed for k in cell["draw"]) * w / d
            for arm in (0, 1):
                totals[arm] += common + sum(
                    pair[arm] in observed for pair in cell["changes"]
                )
        assert totals[1] - totals[0] == expected
    assert len(short) == 7 and sum(short.values()) == 10000


def test_flip_against_enumeration():
    margins = [0, 2, 1, -3, 5, 2, 1]
    total = sum(margins)
    p = (
        sum(
            abs(sum(a * b for a, b in zip(margins, z, strict=True))) >= abs(total)
            for z in itertools.product((-1, 1), repeat=7)
        )
        / 2**7
    )
    assert trial._flip_p(margins) == p


def rejection(sizes, mix):
    """Exact synthetic panel mixture. Rates are integer twentieths.

    Convolve integer mass on (unit margins, double margins, net wins).
    For blocks of size one this is the primary, for 2+2+1 the diagnostic.
    Return positive rejection under an alternative, doubled under symmetric null.
    """
    assert sum(sizes) == 5 and max(sizes) <= 2
    cell = Counter()
    for low, high in mix:
        probabilities = (
            low * high + (20 - low) * (20 - high),
            high * (20 - low),
            low * (20 - high),
        )
        for vals in itertools.product((-1, 0, 1), repeat=5):
            mass = 1
            for i in vals:
                mass *= probabilities[i]
            start = 0
            groups = []
            for n in sizes:
                groups.append(abs(sum(vals[start : start + n])))
                start += n
            cell[groups.count(1), groups.count(2), sum(vals)] += mass
    assert sum(cell.values()) == len(mix) * 20**10
    state = Counter({(0, 0, 0): 1})
    for _ in range(7):
        nxt = Counter()
        for (i, j, k), n in state.items():
            for (x, y, z), p in cell.items():
                nxt[i + x, j + y, k + z] += n * p
        state = nxt
    return sum(
        n
        for (a, b, d), n in state.items()
        if d > 0 and trial.power._positive_rejection((1,) * a + (2,) * b, d, 0.05)
    ) / sum(state.values())


def test_monitor_dependence_without_changing_primary():
    null = list(itertools.product((2, 8), repeat=2))
    alt = [(5, 7), (5, 19)]
    assert 2 * rejection([1] * 5, null) == pytest.approx(0.0669828)
    assert 2 * rejection([2, 2, 1], null) == pytest.approx(0.052508, abs=2e-6)
    assert rejection([1] * 5, alt) == pytest.approx(0.824132)
    assert rejection([2, 2, 1], alt) == pytest.approx(0.762515)
    assert rejection([2, 2, 1], [(5, 13)]) > 0.8


def shadow(n):
    pytest.importorskip("scipy.optimize")
    from tools.research_loop.real_wave_adapter import Archive, Card, Closure

    a = Archive.__new__(Archive)
    a.groups = Closure()
    a.atoms = {}
    for i in range(n):
        k = f"m{i}"
        r = {
            "atom_id": k,
            "atom_kind": "binary_market",
            "book_valid": True,
            "taste_valid": True,
            "event_linked": False,
            "p_market": 0.3 if i % 2 else 0.5,
            "volume_24h": 1,
            "is_crypto": False,
            "story_cluster_id": "s" + k,
            "alias_subject_id": "a" + k,
            "sem__macro_domain": "d",
            "sem__predicate_family": "family",
            "parent_group_id": "p" + k,
            "twin_equivalence_id": "t" + k,
            "entailment_group_id": "e" + k,
        }
        a.atoms[k] = r
        a.groups.add(r)
    a.cards = [
        Card(w, "singles", {"atom_id": "m0" if w != "w7" else "m1"}, {}, None)
        for w in trial.VERSIONS - {"w10"}
    ]
    a.bank = [{"atom_id": "m2"}]
    a.seen = a.roots(["m0", "m1", "m2"])
    a.reserved = a.roots(["m3"])
    return a


def test_shadow_excludes_unanswered_and_never_certifies():
    a = shadow(8)
    report = trial.snapshot_pressure(a)
    assert report["certified"] is False and report["disjoint_up_to_175"] == 2
    a.atoms["m4"]["active_game"] = True
    assert trial.snapshot_pressure(a)["disjoint_up_to_175"] == 1
    a.seen = a.roots(["m0", "m2"])
    with pytest.raises(ValueError, match="exclusions"):
        trial.snapshot_pressure(a)


@pytest.mark.parametrize("alias", [False, True])
def test_shadow_invariant_to_side_order_and_choice(monkeypatch, alias):
    import json

    from tools.research_loop import multi_index_retrieval as retrieval
    from tools.research_loop.real_wave_adapter import warehouse

    a = shadow(9)
    if alias:
        a.groups.add({"atom_id": "m8", "alias_subject_id": "am5"})
    # Capture the actual membership and graph, not just equal-sized totals.
    graphs = []
    original = retrieval.retrieve

    def capture(pop, **kw):
        edges = original(pop, **kw)
        graphs.append((set(pop.markets), set(edges)))
        return edges

    monkeypatch.setattr(retrieval, "retrieve", capture)
    for grade, (left, right) in itertools.product(
        ("left", "right", "both", "neither"), ((4, 5), (5, 4))
    ):
        row = {
            "judgment_uid": "row",
            "grader_id": "one",
            "surface": "label_fun_choice",
            "judgment_type": "pairwise_pref",
            "is_sealed_eval": 0,
            "raw_grade": grade,
            "canonical_grade": grade,
            "shown_text_json": json.dumps({"grade_encoding": "canonical"}),
            "atom_ids_json": json.dumps([f"m{left}"]),
            "right_atom_ids_json": json.dumps([f"m{right}"]),
        }
        _, seen, _ = warehouse([row])
        a.seen = a.roots({"m0", "m1", "m2"} | seen)
        report = trial.snapshot_pressure(a)
        assert report["disjoint_up_to_175"] == 1
        assert report["predicate_edges"] == 2 - int(alias)
        assert not report["certified"] and not report["offers_created"]
    expected = {"m6", "m7"} if alias else {"m6", "m7", "m8"}
    assert (
        len(graphs) == 8
        and graphs[0][0] == expected
        and all(g == graphs[0] for g in graphs)
    )


@pytest.mark.parametrize("group", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_partial_catalog_pressure(group, reverse):
    import json

    from tools.research_loop.real_wave_adapter import warehouse

    a = shadow(8)
    for k, m in a.atoms.items():
        m.update(source="venue", external_id=k)
    left = ["fun:venue:m4"]
    right = ["fun:venue:absent"]
    if group:
        right += ["fun:venue:m4", "fun:venue:m5"]
    if reverse:
        left, right = right, left
    row = {
        "judgment_uid": "row",
        "grader_id": "one",
        "surface": "label_fun_choice",
        "judgment_type": "group_vs_single" if group else "pairwise_pref",
        "is_sealed_eval": 0,
        "raw_grade": "both",
        "canonical_grade": "both",
        "atom_ids_json": "[]",
        "right_atom_ids_json": "[]",
        "shown_text_json": json.dumps(
            {"grade_encoding": "canonical", "left_keys": left, "right_keys": right}
        ),
    }
    a.warehouse, seen, _ = warehouse([row], atoms=a.atoms)
    a.seen = a.seen | a.roots(seen)
    r = trial.snapshot_pressure(a)
    assert r["comparison_history"]["unresolved_bindings"] == 1
    assert not r["comparison_history"]["complete"] and not r["unseen_certified"]
    assert r["funnel"]["outside_known_exclusions"] == 3 - int(group)
    assert r["predicate_edges"] == 2 - int(group)
    assert r["disjoint_up_to_175"] == 1
