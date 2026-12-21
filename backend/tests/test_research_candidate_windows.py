"""Offline retrieval experiments. No human grades or provider requests."""

from __future__ import annotations

import random
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests import test_research_combos as samples
from tests.test_research_combos import atom
from tools.research_loop import combo_engine as engine
from tools.research_loop import retrieval_audit
from tools.research_loop.schema import init_warehouse

warehouse_fixture = samples.db


@pytest.fixture
def templates(warehouse_fixture):
    path = warehouse_fixture
    atom(path, "North opens a theater", "North", p=0.15)
    atom(
        path,
        "South reaches the final",
        "South",
        p=0.20,
        pred="qualify",
        domain="sports",
    )
    with closing(init_warehouse(path)) as conn:
        return engine._load_valid_atoms(conn, require_semantics=True)


def crowded(templates, gen, count):
    """Repeated options have the same price as the one distinct rival."""
    rows = []
    for i in range(count + 2):
        last = i == count + 1
        key = f"slot-{i:05}"
        name = "North" if gen == "G2" or not last else "South"
        if gen == "G3":
            name = f"Studio {i}"
        if gen == "G4":
            title = (
                f"North charges $5 for permit {i}"
                if not last
                else "South fuel exceeds $5 per gallon"
            )
        elif last:
            title = f"{name} reaches the final"
        else:
            title = f"{name} opens theater {i}"
        row = dict(
            templates[int(last)],
            atom_id=key,
            raw_title=title,
            canonical_proposition=title,
            story_cluster_id=key,
            twin_equivalence_id=key,
            entailment_group_id=key,
            exposure_component=key,
            primary_entity=name,
            geo_anchor="Lark" if gen == "G3" else None,
            salient_number=5 if gen == "G4" else None,
            salient_unit="usd_price" if gen == "G4" else None,
            p_market=0.15 if not i else 0.2,
            volume_24h=12,
        )
        row["_number_key"] = engine._number_key(row)
        rows.append(row)
    return rows


@pytest.mark.parametrize("kind", ["G2", "G3", "G4"])
@pytest.mark.parametrize("size", [4, 8, 16, 64])
def test_hidden_rival_is_recovered_before_shortlisting(templates, kind, size):
    rows = crowded(templates, kind, size)

    def find(items, **kw):
        return [
            c
            for c in engine._frame_candidates(items, None, [], **kw)
            if c.generator.startswith(kind)
        ]

    assert not find(rows, refill=False)
    assert not find(rows, hybrid=False)
    [found] = find(rows)
    assert set(found.atom_ids) == {rows[0]["atom_id"], rows[-1]["atom_id"]}
    assert find(rows[::-1]) == [found]
    comparison = retrieval_audit._window_comparison(rows, 1)

    def count(arm):
        return comparison["methods"][arm]["operators"].get(found.generator, 0)

    assert count("previous") == 0
    assert count("refill") == 1
    assert count("fuller") == 1
    # A reserved or event-linked rival cannot enter the shortlist.
    for flag in ("is_sealed_eval", "event_linked"):
        altered = rows[:-1] + [dict(rows[-1], **{flag: 1})]
        assert not any(
            c.generator == found.generator
            for c in engine._rank_atoms(altered, require_semantics=True)
        )


def test_four_valid_neighbors_still_stop_the_search(templates):
    rows = crowded(templates, "G4", 32)
    for i, r in enumerate(rows):
        title = f"Object{i} costs $5"
        r.update(
            raw_title=title,
            canonical_proposition=title,
            primary_entity=str(i),
            p_market=0.13 + i / 500,
        )

    def pairs(items, refill):
        return {
            tuple(sorted(c.atom_ids))
            for c in engine._frame_candidates(items, None, None, refill=refill)
            if c.generator.startswith("G4")
        }

    expected = pairs(rows, False)
    assert expected
    assert expected == pairs(rows[::-1], True)
    assert len(expected) <= 4 * len(rows)


def test_exclusion_alone_is_not_a_positive_identity_link(templates):
    first, second = templates
    first.update(alias_subject_id="ent_will_north_port", primary_entity="North")
    second.update(primary_entity="North Port")
    assert engine.subject_tokens(first) & engine.subject_tokens(second)
    assert not engine._frame_match("G2_persona_crossroads", [first, second])
    first.update(primary_entity="North Port")
    assert engine._frame_match("G2_persona_crossroads", [first, second])


def test_every_added_typed_pair_satisfies_all_existing_screens(templates):
    for seed in range(12):
        rows = crowded(templates, "G4", 18)
        rng = random.Random(seed)
        for i, row in enumerate(rows):
            row.update(
                primary_entity=f"Subject {rng.randrange(5)}",
                predicate_family=rng.choice(["open", "rain", "qualify"]),
                life_domain=rng.choice(["sports", "culture"]),
                geo_anchor="Lark",
                story_cluster_id=str(rng.randrange(7)),
                p_market=rng.randrange(130, 205) / 1000,
            )
        by_id = {r["atom_id"]: r for r in rows}

        def candidates(refill, rows=rows):
            return {
                c.combo_id: c
                for c in engine._frame_candidates(rows, None, [], refill=refill)
                if c.generator.startswith(("G2", "G3", "G4"))
            }

        original = candidates(False)
        latest = candidates(True)
        assert original.keys() <= latest.keys()
        for c in latest.values():
            members = [by_id[k] for k in c.atom_ids]
            assert engine._frame_match(c.generator, members)
            assert engine._all_pairs_valid(members)
        rng.shuffle(rows)
        assert latest == candidates(True)


def test_no_deck_or_verification_is_written(templates, warehouse_fixture, monkeypatch):
    rows = crowded(templates, "G2", 8)
    with closing(init_warehouse(warehouse_fixture)) as conn:
        conn.execute("BEGIN")
        with pytest.raises(ValueError, match="query_only"):
            retrieval_audit.window_supply(conn)
        conn.rollback()
        conn.execute("PRAGMA query_only=1")
        with pytest.raises(ValueError, match="snapshot"):
            retrieval_audit.window_supply(conn)
        conn.execute("BEGIN")
        monkeypatch.setattr(
            retrieval_audit, "_covered_inputs", lambda _: (rows, {"usable": len(rows)})
        )
        from tools.research_loop import exposure

        monkeypatch.setattr(
            exposure,
            "offer_components",
            lambda _: (
                {rows[-1]["story_cluster_id"]},
                {a["story_cluster_id"]: a["exposure_component"] for a in rows},
            ),
        )
        result = retrieval_audit.window_supply(conn)
        assert result["after_exposure"] == len(rows) - 1
        assert "slot-" not in str(result)
        assert not result["refill_only"]


def parallel_options(templates, n):
    for i in range(5):
        for j in range(n):
            key = f"v-{i}-{j}"
            title = f"Act{i} releases record {j}"
            yield dict(
                templates[0],
                atom_id=key,
                primary_entity=f"Act{i}",
                story_cluster_id=f"act{i}",
                entailment_group_id=f"story{i}",
                twin_equivalence_id=key,
                exposure_component=f"act{i}",
                p_market=0.13 + 0.015 * i,
                canonical_proposition=title,
                raw_title=title,
                _vector=[float(i == idx) for idx in range(5)],
                _norm=1.0,
                volume_24h=50,
            )


def test_lineups_reach_five_distinct_options_with_repeated_neighbors(templates):
    rows = list(parallel_options(templates, 10))
    assert (
        max(
            len(c.atom_ids)
            for c in engine._frame_candidates(rows, None, [], refill=False)
        )
        == 2
    )
    found = engine._frame_candidates(rows, None, [])
    actors = {a["atom_id"]: a["primary_entity"] for a in rows}
    assert max(len(c.atom_ids) for c in found) == 5
    for c in found:
        assert len({actors[k] for k in c.atom_ids}) == len(c.atom_ids)


def test_extend_only_ties_without_displacing_another_selection(templates):
    rows = list(parallel_options(templates, 1))
    by_id = {a["atom_id"]: a for a in rows}
    candidates = engine._frame_candidates(rows, None, [])

    def pick(start, stop):
        return next(
            c
            for c in candidates
            if set(c.atom_ids) == {r["atom_id"] for r in rows[start:stop]}
        )

    first = pick(0, 2)
    second = pick(3, 5)
    triple = pick(0, 3)
    entire = pick(0, 5)

    def extend(chosen, choices, minimum=0):
        return list(engine._extend_tied_lineups(chosen, choices, by_id, minimum))

    assert extend([first], [first, triple, entire]) == [entire]
    assert extend([first, second], [entire, triple]) == [triple, second]
    assert extend([first], [triple], 1) == [first]
    assert extend([first], [replace(triple, score=triple.score - 0.001)]) == [first]
    assert extend([first], [replace(triple, w1_score=triple.w1_score - 1)]) == [first]
    assert extend([first], [pick(1, 4)]) == [first]
    rows[2]["exposure_component"] = rows[4]["exposure_component"]
    assert extend([first, second], [triple]) == [first, second]


def test_random_identifier_order_does_not_hide_the_only_rival(templates):
    for kind in ("G2", "G3", "G4"):
        for seed in range(472, 482):
            rng = random.Random(seed)
            rows = crowded(templates, kind, 16)
            names = [str(n).zfill(4) for n in range(len(rows))]
            rng.shuffle(names)
            for row, name in zip(rows, names, strict=True):
                row["atom_id"] = name
            rng.shuffle(rows)
            [candidate] = engine._shortlist_atoms(rows, 1, 0)
            assert candidate.generator.startswith(kind)


def test_final_tie_break_cannot_change_an_existing_match(templates):
    from tools.research_loop.stage_batches import _select_batch_2_combos

    rows = list(parallel_options(templates, 1))
    for i in (5, 6):
        key = f"control-{i}"
        rows.append(
            dict(
                rows[0],
                atom_id=key,
                primary_entity=key,
                story_cluster_id=key,
                exposure_component=key,
                twin_equivalence_id=key,
                entailment_group_id=key,
                raw_title=key,
                canonical_proposition=key,
                p_market=0.13 + 0.015 * (i - 5),
            )
        )

    def make(k, members, kind="G1_parallel_family"):
        c = engine._build_candidate(kind, members)
        return replace(c, combo_id=k, score=1.0, w1_score=4)

    first = make("a", rows[:2])
    triple = make("z", rows[:3])
    other = make("b", rows[3:5])
    control = make("c", rows[5:], "matched_random_control")
    before = [first, other, control]

    def anchor(items):
        selected = _select_batch_2_combos(
            items, [], rows, random.Random(472), require_verified=True
        )
        return next(r["match"]["anchor"] for r in selected if r["match"])

    assert anchor(before) == "a"
    assert anchor([triple, other, control]) == "b"
    assert engine._final_lineups(before, [triple], rows, 1) == before
    assert engine._final_lineups([first, other], [triple], rows, 1) == [triple, other]


def test_tied_quota_cannot_displace_a_selected_pair(templates):
    rows = []
    pairs = []
    for i in range(7):
        members = []
        for a in list(parallel_options(templates, 1))[:3]:
            key = f"group-{i}-{a['atom_id']}"
            members.append(
                dict(
                    a,
                    atom_id=key,
                    story_cluster_id=key,
                    twin_equivalence_id=key,
                    entailment_group_id=key,
                    primary_entity=key,
                    exposure_component=key,
                )
            )
        rows.extend(members)
        pairs.append(
            replace(
                engine._build_candidate("G1_parallel_family", members[:2]),
                combo_id=str(i),
                score=1.0,
                w1_score=4,
            )
        )
    triple = replace(
        engine._build_candidate("G1_parallel_family", rows[:3]),
        combo_id="z",
        score=1.0,
        w1_score=4,
    )
    assert engine._final_lineups(pairs[:6], [triple], rows, 0) == [triple, *pairs[1:6]]
    assert engine._final_lineups(pairs, [triple], rows, 0) == pairs


def test_inclusive_margin_without_extending_the_quoted_band(templates):
    from tools.research_loop.stage_batches import _matches_leg

    for kind, width, start, stop in [
        ("G5a_contested_yardstick", 35, 220, 745),
        ("G5b_longshot_yardstick", 30, 8, 90),
    ]:
        for i in range(start, stop):
            a = dict(templates[0], p_market=i / 1000)
            for delta in (-1, 0, 1):
                b = dict(templates[1], p_market=(i + width + delta) / 1000)
                assert engine._frame_match(kind, [a, b]) == (delta <= 0)
    for i in range(1, 83):
        a = dict(p_market=i / 100, volume_24h=8)
        for delta in (-1, 0, 1):
            b = dict(p_market=(i + 5 + delta) / 100, volume_24h=8)
            assert _matches_leg(a, b, "prob") == (delta <= 0)


def test_missing_volume_is_not_observed_zero():
    from tools.research_loop.single_engine import E1_SingleStack, MarketItem

    model = E1_SingleStack()
    for i in range(100):
        for volume, expected in ((None, 0), (0.0, 1), (1.0, 0)):
            item = MarketItem(
                "a", "title", "title", volume_24h=volume, p_market=(i + 0.5) / 100
            )
            features = model._build_feature_row(item, 0, 0, [])
            assert (
                features[model.feature_names.index("zero_vol24h_sleeper")] == expected
            )
