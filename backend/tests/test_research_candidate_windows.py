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


def _contrast_rows(templates, relation, seed):
    """One eligible rival behind crowded prices or two dense neighborhoods."""
    rng = random.Random(seed)
    rows = []
    for i in range(26):
        side = int(i >= 13)
        key = str(rng.getrandbits(64))
        name = f"Studio {i}"
        horizon = "month"
        if relation == "G6":
            p = 0.15 if not side else 0.18
            stakes = 1 + 2 * side
            vector = [float(not side), float(side), 1.0]
            predicate = f"type {i}"
            title = (
                f"{name} debuts track {i}" if not side else f"Award {i} goes to act {i}"
            )
        else:
            base = 0.28 if relation == "G5a" else 0.04
            p = base if not i else base + 0.02
            stakes = 2
            vector = [1.0, 1.0, 0.0]
            side = int(i == 25)
            predicate = f"type {i}"
            title = (
                f"{name} opens theater {i}"
                if not side
                else "South qualifies for the finals"
            )
        rows.append(
            dict(
                templates[side],
                atom_id=key,
                story_cluster_id=key,
                primary_entity=name,
                exposure_component=key,
                twin_equivalence_id=key,
                entailment_group_id=key,
                canonical_proposition=title,
                raw_title=title,
                polarity=0,
                predicate_family=predicate,
                horizon_bucket=horizon,
                p_market=p,
                stakes_score=stakes,
                _vector=vector,
                _norm=2**0.5,
                volume_24h=10,
            )
        )
    return rows


@pytest.mark.parametrize("kind", ["G5a", "G5b", "G6"])
def test_contrast_retrieval_only_skips_ineligible_neighbors(templates, kind):
    def pairs(rows, **options):
        return {
            tuple(sorted(c.atom_ids))
            for c in engine._frame_candidates(rows, None, [], **options)
            if c.generator.startswith(kind)
        }

    recovered = 0
    for seed in range(12):
        rows = _contrast_rows(templates, kind, seed)
        by_id = {a["atom_id"]: a for a in rows}
        before = pairs(rows, contrast=False)
        after = pairs(rows)
        assert before <= after and after == pairs(rows[::-1])
        assert before == pairs(rows, hybrid=False)
        assert len(after) <= len(rows) * (9 if kind == "G6" else 4)
        recovered += int(bool(after - before))
        for keys in after:
            members = [by_id[k] for k in keys]
            assert engine._all_pairs_valid(members)
            assert engine._frame_match(
                {
                    "G5a": "G5a_contested_yardstick",
                    "G5b": "G5b_longshot_yardstick",
                    "G6": "G6_llm_scout",
                }[kind],
                members,
            )
        if kind != "G6":
            assert len(after) == 1
            rows[-1]["p_market"] += 0.04
            assert not pairs(rows)
        else:
            assert after and not before
            for a in rows:
                a["stakes_score"] = 2
            assert not pairs(rows)
            rows[0]["polarity"], rows[-1]["polarity"] = -1, 1
            assert len(pairs(rows)) == 1
    assert recovered


def mixed_panel(temp, seed):
    """Repeated subjects and singletons with competing demands for controls."""
    rng = random.Random(seed)
    rows = []
    for kind in ("G2", "G3", "G4"):
        for batch in range(8):
            for i, a in enumerate(crowded(temp, kind, 6)):
                group = f"{kind} block {batch}"
                name = f"{group} {a['primary_entity']}"
                title = group + " " + a["raw_title"].replace("$5", f"${batch+5}")
                a.update(
                    raw_title=title,
                    canonical_proposition=title,
                    primary_entity=name,
                    geo_anchor=group if kind == "G3" else None,
                    salient_number=batch + 5 if kind == "G4" else None,
                )
                a["_number_key"] = engine._number_key(a)
                rows.append(a)
    for i in range(210):
        pred = f"family {i//7}" if i < 105 else f"singleton {i}"
        name = f"Label {i}"
        title = f"{name} begins {pred}"
        rows.append(
            dict(
                temp[i % 2],
                predicate_family=pred,
                primary_entity=name,
                raw_title=title,
                canonical_proposition=title,
                p_market=(
                    0.13 + i % 8 * 0.015 if i < 105 else 0.13 + 0.64 * rng.random()
                ),
            )
        )
    for i, a in enumerate(rows):
        key = str(rng.randrange(10**10))
        a.update(
            atom_id=key,
            story_cluster_id=key,
            twin_equivalence_id=key,
            exposure_component=key,
            entailment_group_id=key,
            volume_24h=12,
            _vector=[0.0, 1.0, 0.0],
            _norm=1.0,
        )
    rng.shuffle(rows)
    return rows


def test_pair_replay_uses_only_existing_same_generator_candidates(templates):
    rows = list(parallel_options(templates, 1))
    pool = engine._frame_candidates(rows, None, [])
    triple = next(c for c in pool if len(c.atom_ids) == 3)
    nested = next(
        c
        for c in pool
        if len(c.atom_ids) == 2 and set(c.atom_ids) < set(triple.atom_ids)
    )
    different = replace(nested, generator="G6_llm_scout")
    outside = next(
        c
        for c in pool
        if len(c.atom_ids) == 2 and set(c.atom_ids).isdisjoint(triple.atom_ids)
    )

    def audit(*choices):
        available = {(c.generator, frozenset(c.atom_ids)): c for c in choices}
        return list(retrieval_audit._nested_pairs([triple, outside], available))

    assert audit(different, outside) == [outside]
    assert audit(different, outside, nested) == [nested, outside]
    assert audit(nested, outside, different) == [nested, outside]


def test_pair_replay_does_not_change_the_full_slate(templates):
    rows = mixed_panel(templates, 5520)
    full = engine._shortlist_atoms(rows, 60, 0)
    available = {}
    assert engine._shortlist_atoms(rows[::-1], 60, 0, audit_pairs=available) == full
    paired = list(retrieval_audit._nested_pairs(full, available))
    assert len(paired) <= len(full)
    assert all(c in paired for c in full if len(c.atom_ids) == 2)
    assert len({k for c in paired for k in c.atom_ids}) == 2 * len(paired)
    result = retrieval_audit._pair_supply(rows, full, available)
    assert result["additional_pairs"] == result["larger_sets"] == 16
    assert result["added"] == 4
    arms = result["by_family"]
    assert sum(a["quota"] for a in arms.values()) == 40
    assert sum(a["selected"] for a in arms.values()) == result["original_picks"]
    assert all(
        a["selected"] <= a["shortlisted"] <= a["before_shortlist"]
        and a["selected_with_nested"] <= min(a["quota"], a["before_shortlist"])
        for a in arms.values()
    )
    assert arms["G1"]["selected_with_nested"] - arms["G1"]["selected"] == 4
    assert result["original_matches"] == 10
    assert not result["displaced"] and not result["matches_displaced"]


def test_protecting_selected_questions_from_the_control_draw(templates):
    from collections import Counter
    from tools.research_loop.stage_batches import _select_batch_2_combos

    rows = mixed_panel(templates, 472)

    def selected(protect):
        shortlist = engine._shortlist_atoms(rows, 300, 0, protect=protect, stable=False)
        ids = [k for c in shortlist for k in c.atom_ids]
        assert len(ids) == len(set(ids)) and len(shortlist) <= 300
        return _select_batch_2_combos(
            shortlist, [], rows, random.Random(472), require_verified=True
        )

    early, protected = selected(False), selected(True)
    before = Counter(s["acquisition_arm"] for s in early)
    after = Counter(s["acquisition_arm"] for s in protected)
    assert after > before
    assert before["matched_random_control"] == after["matched_random_control"] == 6
    assert len({s["match"]["anchor"] for s in protected if s["match"]}) == 6
    assert sum(len(s["candidate"].atom_ids) > 2 for s in early) <= sum(
        len(s["candidate"].atom_ids) > 2 for s in protected
    )


def _buried(templates, kind, seed):
    rows = _contrast_rows(templates, kind, seed)
    a, b = rows[0], rows[-1]
    if kind == "G6":
        a["life_domain"] = b["life_domain"]
        for i, x in enumerate(rows):
            lead = b if i >= 13 else a
            x["life_domain"] = a["life_domain"]
            x["parent_group_id"] = str(int(i >= 13))
            if x not in (a, b):
                x["parent_group_id"] = str(int(i < 13))
                x["stakes_score"] = 2
                x["_vector"] = (a if lead is b else b)["_vector"]
        return rows
    b["atom_id"] = "z"
    for i, x in enumerate(sorted(rows[1:-1], key=lambda a: a["atom_id"])):
        if i % 2:
            x["predicate_family"] = a["predicate_family"]
            x["life_domain"] = b["life_domain"]
    return rows


@pytest.mark.parametrize("kind", ["G5a", "G5b", "G6"])
def test_structural_collisions_are_skipped_before_cutoff(templates, kind):
    from itertools import combinations

    gen = {
        "G5a": "G5a_contested_yardstick",
        "G5b": "G5b_longshot_yardstick",
        "G6": "G6_llm_scout",
    }[kind]
    for seed in range(4):
        rows = _buried(templates, kind, seed)
        expected = {
            frozenset(m["atom_id"] for m in pair)
            for pair in combinations(rows, 2)
            if engine._frame_match(gen, pair) and engine._all_pairs_valid(pair)
        }
        assert len(expected) == 1
        for data in (rows, rows[::-1]):
            assert {
                frozenset(c.atom_ids)
                for c in engine._frame_candidates(data, None, [])
                if c.generator == gen
            } == expected
        assert not any(
            c.generator == gen
            for c in engine._frame_candidates(rows, None, [], stable=False)
        )


def _lexical_crowd(templates, kind, seed):
    rows = _contrast_rows(templates, kind, seed)
    a, b = rows[0], rows[-1]
    b["atom_id"] = "z"
    for i, row in enumerate(rows[1:-1], 1):
        source = a
        if kind == "G6":
            source = a if i >= 13 else b
            row.update(stakes_score=2, _vector=source["_vector"])
        else:
            row["life_domain"] = b["life_domain"]
        text = source["raw_title"] + f" edition {i}"
        row.update(raw_title=text, canonical_proposition=text)
    return rows


@pytest.mark.parametrize("kind", ["G5a", "G5b", "G6"])
def test_paraphrases_cannot_consume_the_neighbor_budget(templates, kind):
    from itertools import combinations

    gen = {
        "G5a": "G5a_contested_yardstick",
        "G5b": "G5b_longshot_yardstick",
        "G6": "G6_llm_scout",
    }[kind]
    for seed in range(4):
        rows = _lexical_crowd(templates, kind, seed)
        expected = {
            frozenset(m["atom_id"] for m in pair)
            for pair in combinations(rows, 2)
            if engine._frame_match(gen, pair) and engine._all_pairs_valid(pair)
        }
        assert len(expected) == 1
        for data in (rows, rows[::-1]):
            assert {
                frozenset(c.atom_ids)
                for c in engine._frame_candidates(data, None, [])
                if c.generator == gen
            } == expected
        assert not any(
            c.generator == gen
            for c in engine._frame_candidates(rows, None, [], lexical=False)
        )


def test_seed_binds_control_and_member_identity(templates):
    for seed in range(6):
        rows = _contrast_rows(templates, "G6", seed)
        before = engine._shortlist_atoms(rows, 50, 0)
        random.Random(seed).shuffle(rows)
        after = engine._shortlist_atoms(rows, 50, 0)
        assert before and before == after


def _overlapping_crowd(templates, kind, seed, count):
    rows = _lexical_crowd(templates, kind, seed)
    a, b = rows[0], rows[-1]
    blockers = []
    for i in range(1, count + 1):
        key = f"x{i:03d}"
        text = a["raw_title"] + f" edition {i}"
        blockers.append(
            dict(
                rows[1 + (i - 1) % (len(rows) - 2)],
                atom_id=key,
                story_cluster_id=key,
                exposure_component=key,
                twin_equivalence_id=key,
                entailment_group_id=key,
                predicate_family=f"type {100 + i}",
                primary_entity=a["primary_entity"] if i % 2 else f"Studio {100 + i}",
                raw_title=text,
                canonical_proposition=text,
            )
        )
    return [a, *blockers, b]


@pytest.mark.parametrize("kind", ["G5a", "G5b"])
@pytest.mark.parametrize("count", [34, 35, 64])
def test_overlapping_vetoes_leave_the_only_eligible_rival(templates, kind, count):
    from itertools import combinations

    gen = "G5a_contested_yardstick" if kind == "G5a" else "G5b_longshot_yardstick"
    rows = _overlapping_crowd(templates, kind, 472, count)
    expected = {
        frozenset(m["atom_id"] for m in pair)
        for pair in combinations(rows, 2)
        if engine._frame_match(gen, pair) and engine._all_pairs_valid(pair)
    }
    assert expected == {frozenset((rows[0]["atom_id"], rows[-1]["atom_id"]))}
    for data in (rows, rows[::-1]):
        assert {
            frozenset(c.atom_ids)
            for c in engine._frame_candidates(data, None, [])
            if c.generator == gen
        } == expected


def test_interval_overlap_skip_agrees_with_exhaustive_search():
    rng = random.Random(472)
    # Include non-power-of-two lengths, empty titles and the exact veto boundary.
    for n in (1, 7, 32, 63):
        words = [set(rng.sample(range(26), rng.randrange(27))) for _ in range(n)]
        words.extend([set(range(12)), set(range(25)), set(range(13))])
        first = engine._word_skip(words)
        for anchor in words:
            for start in range(len(words) + 1):
                assert first(anchor, start) == next(
                    (
                        j
                        for j in range(start, len(words))
                        if engine._set_jaccard(anchor, words[j])
                        <= engine._LEXICAL_LIMIT
                    ),
                    len(words),
                )


@pytest.mark.parametrize("alternating", [False, True])
def test_crowded_interval_preserves_eligible_pairs_without_scanning_every_pair(
    templates, monkeypatch, alternating
):
    calls = 0
    old = engine._yardstick_skip

    def monitor(bucket):
        search = old(bucket)

        def lookup(anchor, start):
            nonlocal calls
            calls += 1
            return search(anchor, start)

        return lookup

    monkeypatch.setattr(engine, "_yardstick_skip", monitor)
    n = 512
    a, *_, b = _contrast_rows(templates, "G5a", 472)
    rows = []
    for i in range(n):
        key = f"row{i:05}"
        left = i < n // 2
        title = (
            f"Redwood theater stages elaborate autumn evening performance number {i}"
            if i < n - 1
            else "Hurdles race winner"
        )
        if alternating and not left and i % 2 and i < n - 1:
            title = f"Supply option changes monthly away {i}"
        name = "Team Birch" if i == 0 or (not left and i % 2 == 0) else "Team Arbor"
        rows.append(
            dict(
                a if left else b,
                atom_id=key,
                story_cluster_id=key,
                exposure_component=key,
                twin_equivalence_id=key,
                entailment_group_id=key,
                predicate_family=key,
                primary_entity=name,
                raw_title=title,
                canonical_proposition=title,
            )
        )
    for data in (rows, rows[::-1]):
        calls = 0
        pairs = [
            set(c.atom_ids)
            for c in engine._frame_candidates(data, None, [])
            if c.generator.startswith("G5")
        ]
        expected = range(n // 2 + 1, n // 2 + 9, 2) if alternating else [-1]
        assert pairs == [{rows[0]["atom_id"], rows[j]["atom_id"]} for j in expected]
        assert 0 < calls < (6 if alternating else 4) * n


def test_repeated_blockers_skip_only_proven_conflicts():
    rng = random.Random(16304)
    for n in (13, 32, 77, 257):
        words = [set(rng.sample(range(15), rng.randrange(16))) for _ in range(n)]
        for i in range(0, n, 3):
            words[i] = {1, 2, 3, i + n}
        unknown = ("", None, "unknown")
        columns = [
            [rng.choice([*unknown, *range(k)]) for _ in words] for k in (2, 19, 75)
        ]
        remaining = engine._common_vetoes(words, [(col, None) for col in columns])
        for i, anchor in enumerate(words):
            mask = remaining(i)
            for j in range(i + 1, n):
                if not mask & (1 << j):
                    assert any(
                        col[i] == col[j] and col[j] not in unknown for col in columns
                    ) or (engine._set_jaccard(anchor, words[j]) > engine._LEXICAL_LIMIT)
    # Twelve of 25 tokens overlap. Equality at the threshold stays eligible.
    words = [set(range(12)), set(range(25)), set(range(25))]
    assert engine._common_vetoes(words, [])(0) & 6 == 6


@pytest.mark.parametrize("kind", ["G5a", "G5b"])
@pytest.mark.parametrize(
    "field",
    [
        "geo_state",
        "geo_anchor",
        "_number_key",
        "alternating",
        "alias",
        "cross",
        "equal_title",
    ],
)
def test_specific_links_cannot_hide_the_only_unrelated_rival(templates, kind, field):
    anchor, *_, other = _contrast_rows(templates, kind, 472)
    candidates = []
    flags = ("geo_state", "geo_anchor", "_number_key")
    for i in range(22):
        key = f"slot-{i:04d}"
        title = "Evening concert ends early" if i == 0 else f"Runner {i} wins"
        row = dict(
            anchor if i == 0 else other,
            atom_id=key,
            primary_entity=f"subject {i}",
            alias_subject_id=None,
            predicate_family=key,
            story_cluster_id=key,
            exposure_component=key,
            twin_equivalence_id=key,
            entailment_group_id=key,
            parent_group_id=None,
            raw_title=title,
            canonical_proposition=title,
            geo_anchor="unknown",
            geo_state="other",
            _number_key=None,
        )
        if field == "equal_title" and i < 21:
            title = "同一の見出し"
            assert not engine._tokens(title)
            row.update(raw_title=title, canonical_proposition=title)
        if field in ("alias", "cross") and i < 21:
            if i == 0:
                row.update(
                    alias_subject_id="ent_Studio_Orchid", primary_entity="Red Bridge"
                )
            elif field == "cross" and i % 2:
                row.update(alias_subject_id="ent_will_Red_Bridge")
            else:
                row.update(alias_subject_id="ent_will_Studio_Orchid")
        for f in flags:
            linked = field == f or (
                field == "alternating" and (not i or flags[i % 3] == f)
            )
            if linked and i < 21:
                row[f] = (
                    ("usd", 5) if f == "_number_key" else (" PLACE " if i else "place")
                )
        candidates.append(row)
    expected = {candidates[0]["atom_id"], candidates[-1]["atom_id"]}
    for data in (candidates, candidates[::-1]):
        pairs = [
            set(c.atom_ids)
            for c in engine._frame_candidates(data, None, [])
            if c.generator.startswith(kind)
        ]
        assert pairs == [expected]
