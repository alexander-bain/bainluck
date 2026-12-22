"""Synthetic structural probes and product compiler contracts."""

import random
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import structural_foils as sf
from tools.research_loop.multi_index_retrieval import Market, population


def fixture(i):
    tag = str(i)
    a, b = (
        Market(
            s + tag,
            s + tag,
            s + tag,
            "milestone",
            s,
            price,
            vector=v,
            event="event" + s + tag,
            proposition="result" + s + tag,
            deadline_family="limit" + s + tag,
        )
        for s, price, v in [
            ("a", 0.275, (1.0, -1.0, 1e-10, 2.0)),
            ("b", 0.085, (-1.0, 1.0, 1e-11, 3.0)),
        ]
    )
    if i % 4 == 0:
        a = replace(a, predicate="engagement")
        b = replace(b, predicate="championship_winner", entity=a.entity)
    elif i % 4 == 1:
        a = replace(a, predicate="album_release")
        b = replace(b, predicate="rare_event")
    elif i % 4 == 2:
        a = replace(a, geo=tag, window="same")
        b = replace(b, geo=tag, window="same")
    else:
        a = replace(a, predicate="household_bill")
        b = replace(b, predicate="macro_policy")
    return a, b


def fact(m):
    return sf.Evidence(
        {"is_arbitrary_line": False, "volume_24h": 10, "category": "Culture"},
        {
            "entity_cluster": m.entity,
            "asset": "none",
            "sport": "none",
            "weather": "none",
            "politics": "none",
            "salience_0_4": 4,
        },
        "Outcome " + m.key,
        0,
        True,
    )


def args(ms):
    return {
        "markets": ms,
        "membership": [],
        "verified_aliases": [],
        "excluded": [],
        "offers": {w: [] for w in [*(f"w{i}" for i in range(1, 11)), "w7b"]},
    }


def proposal(ms):
    data = args(ms)
    pop = population(**data)
    evidence = {m.key: fact(m) for m in ms}
    approvals = {
        sf.proposal(pop, keys, f, evidence): True
        for keys, (families, _) in sf.scout(pop, valence={}).items()
        for f in families
    }
    return {**data, "evidence": evidence, "approvals": approvals}


def test_coordinates_and_compilers():
    rng = random.Random(472)
    markets = [m for i in range(12) for m in fixture(i)]
    data = proposal(markets)
    expected = sf.compile_pairs(**data)
    assert {v["family"] for v in expected.values()} == set(sf.GENERATORS)
    for card in expected.values():
        face = card["draft"]["card"]
        assert (
            len(face["preview_rows"]) == 2
            and not face["sub_text"]
            and not face["footer_note"]
        )
        assert all(row["percent"] is None for row in face["preview_rows"])
        assert [r["label"] for r in face["preview_rows"]] == [
            m["label"] for m in card["bundle"]["members"]
        ]
    for _ in range(100):
        order = rng.sample(range(4), 4)
        rng.shuffle(markets)
        data["markets"] = [
            replace(m, vector=tuple(m.vector[i] for i in order)) for m in markets
        ]
        assert sf.compile_pairs(**data) == expected


def test_history_approval_and_alias_closure():
    a, b = fixture(2)
    data = proposal([a, b])
    assert sf.compile_pairs(**data)
    for key in list(data["offers"]):
        with pytest.raises(ValueError, match="history"):
            sf.compile_pairs(
                **{**data, "offers": {w: [] for w in data["offers"] if w != key}}
            )
    data["membership"] = [("old", ["alias"]), ("retired", ["alias", "bridge"])]
    data["verified_aliases"] = [("bridge", a.entity)]
    data["offers"]["w7b"] = ["old"]
    assert not sf.compile_pairs(**data)
    data = proposal([a, b])
    data["evidence"][a.key] = replace(fact(a), label="Changed copy")
    assert not sf.compile_pairs(**data)
    for flag in (1, "true", False):
        assert not sf.compile_pairs(
            **{**proposal([a, b]), "approvals": {k: flag for k in data["approvals"]}}
        )


def stress(n):
    bad = clean = 0
    for i in range(n):
        a, b = fixture(i)
        family = tuple(sf.GENERATORS)[i % 4]

        def admitted(x, y, proof, family=family):
            pop = population(**args([x, y]))
            return (
                sf._cleared(x, fact(x))
                and sf._cleared(y, proof)
                and family in sf.scout(pop, valence={}).get((x.key, y.key), ((),))[0]
            )

        clean += admitted(a, b, fact(b))
        traps = [
            {"deadline_family": a.deadline_family},
            {"event": a.event, "side": "other"},
            {"proposition": a.proposition},
            {"implies": (a.proposition,)},
            {"reserved": True},
            {"event": a.event},
        ]
        j = i // 4 % 14
        if j < len(traps):
            b = replace(b, **traps[j])
            e = fact(b)
        elif j == 6:
            e = replace(fact(b), resolved=False)
        else:
            category = (
                "soccer",
                "esports",
                "foreign_politics",
                "state_city_politics",
                "crypto",
                "stock_price",
                "commodity_strike",
            )[j - 7]
            e = replace(fact(b), source={**fact(b).source, "category": category})
        bad += not admitted(a, b, e)
    return bad, clean


def test_traps():
    assert stress(10000) == (10000, 10000)


def test_typed_boundaries():
    a, b = fixture(1)
    for m in (
        replace(b, entity=a.entity),
        replace(b, price=0.16),
        replace(b, predicate="sports_line"),
        replace(b, deadline_family=""),
        replace(b, price=0.20),
    ):
        assert not sf.compile_pairs(**proposal([a, m]))
    a, b = fixture(0)
    assert not sf.compile_pairs(**proposal([a, replace(b, predicate=a.predicate)]))


def test_secondary_retired_and_unresolved_block_clean_link():
    a, b = fixture(3)
    data = proposal([a, b])
    old = replace(
        a, key="connector", story="gone", entity="retired", secondary=(b.entity,)
    )
    data["markets"].append(old)
    data["offers"]["w1"].append(old.story)
    assert not sf.compile_pairs(**data)
    data["offers"]["w1"].clear()
    data["evidence"][old.key] = replace(fact(old), resolved=False)
    assert not sf.compile_pairs(**data)


def test_cumulative_and_same_event_without_opposite_tags():
    a, b = fixture(2)
    for other in [
        replace(b, event=a.event),
        replace(b, deadline_family=a.deadline_family),
        replace(b, implies=(a.proposition,)),
        replace(b, proposition=a.proposition),
    ]:
        data = proposal([a, other])
        pop = population(**args([a, other]))
        data["approvals"] = {
            sf.proposal(
                pop, (a.key, b.key), "place_time_collision", data["evidence"]
            ): True
        }
        assert not sf.compile_pairs(**data)


def test_half_point_and_no_study_labels(monkeypatch):
    from app.utils import graded_card

    data = proposal(fixture(3))
    assert sf.compile_pairs(**data)
    monkeypatch.setattr(graded_card, "rendered_percent", lambda p: 0)
    with pytest.raises(ValueError, match="display"):
        sf.compile_pairs(**data)


@pytest.mark.parametrize("i", range(4))
def test_condition_cannot_be_removed_even_with_reapproval(i):
    a, b = fixture(i)
    data = proposal([a, b])
    pop = population(**args([a, b]))
    for end in ("June", "July"):
        for prefix in (
            "The quartet plays by ",
            "The brass quartet performs its first outdoor concert of the festival season before the end of ",
        ):
            label = prefix + end
            data["evidence"][a.key] = replace(fact(a), label=label)
            review = sf.proposal(
                pop, (a.key, b.key), tuple(sf.GENERATORS)[i], data["evidence"]
            )
            data["approvals"] = {review: True}
            result = sf.compile_pairs(**data)
            if len(label) > 90:
                assert not result
            else:
                output = result[a.key, b.key]
                assert output["bundle"]["members"][0]["label"] == label
                assert output["draft"]["card"]["preview_rows"][0]["label"] == label


def test_approved_pairs_are_not_limited_by_scout_budget():
    ms = []
    for i in range(20):
        a, b = fixture(4 * i + 3)
        ms.extend(
            [replace(a, price=(280 + i) / 1000), replace(b, price=(35 + i) / 1000)]
        )
    data = args(ms)
    pop = population(**data)
    evidence = {m.key: fact(m) for m in ms}
    assert len(sf.scout(pop, valence={})) == 320
    assert len(sf.scout(pop, valence={}, probes=32)) == 400
    wanted = {(a.key, b.key) for a, b in zip(ms[::2], ms[1::2], strict=True)}
    approvals = {
        sf.proposal(pop, keys, "wallet_vs_world", evidence): True for keys in wanted
    }
    assert (
        set(sf.compile_pairs(**data, evidence=evidence, approvals=approvals)) == wanted
    )
    # Wrong family approval cannot confer a structural relation.
    other = {
        sf.proposal(pop, keys, "probability_foil", evidence): True for keys in wanted
    }
    assert not sf.compile_pairs(**data, evidence=evidence, approvals=other)
