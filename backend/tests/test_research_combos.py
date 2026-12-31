"""Offline invariants on invented fixtures. No secrets or provider calls."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.research_loop.combo_engine import (
    _build_candidate,
    _load_valid_atoms,
    generate_and_rank_combinations,
    semantic_shortlist,
)
from tools.research_loop.combo_verification import (
    verified_bindings,
    verified_combinations,
    verified_display_sha,
    verify_combinations,
)
from tools.research_loop.gemini_adapter import SpendCapExceeded, pack_embedding_f32
from tools.research_loop.schema import init_warehouse, sha256_json


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "warehouse.sqlite"
    with closing(init_warehouse(path)) as conn, conn:
        conn.execute("INSERT INTO catalog_snapshots VALUES ('s','t','x',0,0,NULL)")
    return path


def atom(
    db,
    title,
    subject,
    *,
    pred="launch",
    domain="culture",
    p=0.35,
    stakes=2,
    geo=None,
    number=None,
    unit=None,
    horizon="month",
    vector=(1, 1, 0),
    secondary=None,
    cluster=None,
    sealed=0,
    kind="binary_market",
):
    with closing(sqlite3.connect(db)) as conn, conn:
        key = str(conn.execute("SELECT COUNT(*) FROM market_atoms").fetchone()[0])
        conn.execute(
            """INSERT INTO market_atoms
              (atom_id,snapshot_id,source,external_id,atom_kind,raw_title,
               canonical_proposition,p_market,book_valid,taste_valid,
               twin_equivalence_id,entailment_group_id,story_cluster_id,cv_fold,is_sealed_eval)
               VALUES (?,'s','fixture',?,?,?,?,?,1,1,?,?,?,?,?)""",
            (
                key,
                key,
                kind,
                title.split(" — ")[0],
                title,
                p,
                key,
                key,
                cluster or key,
                None if sealed else 1,
                sealed,
            ),
        )
        conn.execute(
            """INSERT INTO atom_semantics
              (atom_id,model_version,primary_entity,predicate_family,life_domain,
               horizon_bucket,geo_anchor,salient_number,salient_unit,secondary_entity,
               familiarity_score,stakes_score,extra_json,embedding_f32)
               VALUES (?,'tier1:fixture',?,?,?,?,?,?,?,?,3,?,?,?)""",
            (
                key,
                subject,
                pred,
                domain,
                horizon,
                geo,
                number,
                unit,
                secondary,
                stakes,
                json.dumps(
                    {"tier1_admitted_fields": ["familiarity_0_4", "stakes_0_4"]}
                ),
                pack_embedding_f32(vector),
            ),
        )
    return key


def ranked(db, **kwargs):
    return generate_and_rank_combinations(db, require_semantics=True, **kwargs)


@pytest.mark.parametrize(
    "generator",
    ["G1_", "G1b_cross", "G1b_multi", "G2_", "G3_", "G4_", "G5a_", "G5b_", "G6_"],
)
def test_typed_retrieval(db, generator):
    if generator in {"G1_", "G1b_cross"}:
        if generator == "G1b_cross":
            atom(db, "North — Which vessels launch?", "North", kind="field_outcome_leg")
        else:
            atom(db, "North launches", "North")
        atom(db, "South launches", "South", p=0.37)
        if generator == "G1_":
            atom(db, "West launches", "West", p=0.39)
    elif generator == "G1b_multi":
        atom(db, "Quartz honored at Lark", "Quartz", pred="award_win", secondary="Lark")
        atom(
            db,
            "Quartz wins the Dawn trophy",
            "Quartz",
            pred="award_win",
            secondary="Dawn",
            p=0.42,
        )
    elif generator == "G2_":
        atom(db, "North opens a theater", "North")
        atom(
            db,
            "North reaches the final",
            "North",
            p=0.4,
            pred="qualify",
            domain="sports",
        )
    elif generator == "G3_":
        atom(db, "North premieres in Lark", "North", geo="Lark")
        atom(
            db, "Rain in Lark", "Rain", p=0.4, pred="rain", domain="weather", geo="Lark"
        )
    elif generator == "G4_":
        atom(db, "North costs $5 per day", "North", number=5, unit="usd_per_unit")
        atom(
            db,
            "South exceeds $5.00",
            "South",
            number=5,
            unit="usd_price",
            p=0.4,
            pred="threshold",
        )
    elif generator.startswith("G5"):
        p = 0.06 if generator == "G5b_" else 0.36
        atom(db, "North opens", "North", p=p)
        atom(db, "Sky wins", "Sky", p=p + 0.01, pred="qualify", domain="sports")
    elif generator == "G6_":
        atom(db, "North opens", "North", stakes=1)
        atom(db, "Sky leaves", "Sky", p=0.46, pred="exit", stakes=4)

    cards = ranked(db)
    assert cards and cards[0].generator.startswith(generator)
    assert cards == ranked(db)
    assert "%" not in cards[0].prompt
    if generator == "G6_":
        assert cards[0].feature_dict["group_cohesion"] == 1
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "UPDATE atom_semantics SET embedding_f32=? WHERE atom_id='0'",
                (pack_embedding_f32([-1, -1, 0]),),
            )
        assert not ranked(db)


def test_no_wrong_threshold_or_untrusted_bridge(db):
    x = atom(db, "North costs $5.001 per day", "North", number=5.001, unit="usd")
    y = atom(
        db, "South exceeds $5", "South", number=5, unit="usd", pred="threshold", p=0.4
    )
    assert not ranked(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE atom_semantics SET salient_number=5 WHERE atom_id=?", (x,))
    assert not ranked(db)
    assert not ranked(db, g6_proposals=[{"atom_ids": [x, y], "reason": "made up"}])


def test_no_sealed_cluster_invalid_embeddings_or_legacy_fallback(db):
    atom(db, "Nor launches", "Nor", cluster="reserved")
    atom(db, "Hidden", "Hidden", cluster="reserved", sealed=1)
    atom(db, "South sails", "South", p=0.39)
    atom(db, "East sails", "East", p=0.40, vector=(0, 0, 0))
    atom(db, "Other", "Other", p=0.4, horizon="year")
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE atom_semantics SET model_version='legacy' WHERE atom_id='4'"
        )
    assert not ranked(db)


class Adapter:
    def __init__(self, status="verified", failure=None):
        self.calls = []
        self.status = status
        self.failure = failure

    async def verify_shortlist_combinations(self, combos, *, model):
        [combo] = combos
        self.calls.append(combo)
        if self.failure:
            raise self.failure
        assert len(combo["titles"]) == len(combo["evidence"])
        assert "atom_ids" not in combo and "probabilities" not in combo
        return [
            {"combo_id": combo["combo_id"], "status": self.status, "truth_valid": True}
        ]


def check(db, cards, adapter, **kwargs):
    return asyncio.run(verify_combinations(db, cards, adapter=adapter, **kwargs))


def test_binding_is_exact_and_cached(db):
    atom(db, "North launches", "North")
    atom(db, "South launches", "South", p=0.39)
    [card] = semantic_shortlist(db)
    adapter = Adapter()
    bad = replace(card, bridge_reason="a forged numerical claim")
    result = check(db, [bad, card], adapter)
    assert result["verified"] == result["excluded"] == 1
    assert check(db, [card], adapter, resume=True)["cached"] == 1
    assert len(adapter.calls) == 1
    assert verified_combinations(db, [bad]) == []
    assert verified_combinations(db, [card]) == [card]
    key = card.combo_id, card.atom_ids
    assert verified_bindings(db) == {key: "verified"}
    assert verified_display_sha(db) == {
        key: sha256_json({"prompt": card.prompt, "member_titles": list(card.titles)})
    }
    assert verified_bindings(db, model="different") == {}
    with closing(sqlite3.connect(db)) as conn, conn:
        for aid, title, p in zip(card.atom_ids, card.titles, card.probabilities):
            assert (title, p) == conn.execute(
                "SELECT raw_title,p_market FROM market_atoms WHERE atom_id=?", (aid,)
            ).fetchone()
        conn.execute("UPDATE market_atoms SET p_market=p_market+0.000001")
    assert not verified_bindings(db)


@pytest.mark.parametrize("status", ["abstain", "rejected", "coincidence", "unknown"])
def test_do_not_promote_invalid_factual_verdict(db, status):
    atom(db, "North launches", "North")
    atom(db, "South launches", "South", p=0.39)
    check(db, ranked(db), Adapter(status))
    assert not verified_bindings(db)


def test_coincidence_and_controls_make_no_requests(db):
    atom(db, "North opens", "North")
    atom(db, "Sky wins", "Sky", p=0.37, pred="qualify", domain="sports")
    [coincidence] = ranked(db)
    atom(db, "Cloud jumps", "Cloud", p=0.5, pred="jump", domain="sports")
    with closing(init_warehouse(db)) as conn:
        atoms = _load_valid_atoms(conn, require_semantics=True)
    control = _build_candidate("matched_random_control", [atoms[0], atoms[2]])
    adapter = Adapter()
    result = check(db, [coincidence, control], adapter)
    assert result["coincidence"] == result["control"] == 1
    assert not adapter.calls


def test_resume_after_cap_but_never_repeat_uncertain_request(db):
    atom(db, "North launches", "North")
    atom(db, "South launches", "South", p=0.39)
    cards = ranked(db)
    with pytest.raises(SpendCapExceeded):
        check(db, cards, Adapter(failure=SpendCapExceeded()))
    with pytest.raises(TimeoutError):
        check(db, cards, Adapter(failure=TimeoutError()), resume=True)
    adapter = Adapter()
    assert check(db, cards, adapter, resume=True)["pending"] == 1
    assert not adapter.calls and not verified_bindings(db)
    with pytest.raises(ValueError):
        check(db, cards, adapter, limit=301)


def test_parallel_subject_identity_all_six_orders(db):
    from itertools import permutations

    from tools.research_loop.combo_engine import (
        _frame_candidates,
        _gen_g1_parallel_family,
        forbidden_pair,
    )

    for i, name in enumerate(("Lark Co.", "Lark-Co", "Cobalt")):
        atom(db, f"{name} launches", name, p=0.3 + 0.02 * i)
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id=CASE WHEN atom_id='2' THEN 'a' ELSE 'b' END"
        )
        members = _load_valid_atoms(conn, require_semantics=True)
    assert forbidden_pair(*members[:2], allow_parallel_same_predicate=True)[0]
    for ordered in permutations(members):
        legacy = _gen_g1_parallel_family({"launch": list(ordered)}, single_scores=None)
        semantic = _frame_candidates(list(ordered), None, None)
        assert semantic
        for card in legacy + semantic:
            assert not {"0", "1"}.issubset(card.atom_ids)
            assert len(card.atom_ids) == 2


@pytest.mark.parametrize("semantics", [False, True])
@pytest.mark.parametrize(
    "names",
    [
        ("Lark Co", "Lark Co", "Lark Co"),
        ("Lark Co.", "Lark-Co", "LarkCo"),
        ("Lark Company", "Company Lark", "LC"),
    ],
)
def test_alias_exposure_cap_all_24_proposal_orders(db, monkeypatch, names, semantics):
    from itertools import permutations

    from tools.research_loop import combo_engine

    for i, name in enumerate((*names, "Fourth")):
        atom(db, f"{name} launches {i}", name, pred=f"launch{i}", p=0.25 + i * 0.01)
        atom(db, f"Partner {i} wins", f"Partner {i}", pred="trophy", p=0.45, stakes=4)
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='shared' WHERE atom_id IN ('0','2','4')"
        )
        members = _load_valid_atoms(conn, require_semantics=semantics)
    cards = [
        replace(_build_candidate("G6_llm_scout", members[i : i + 2]), score=1 - i / 10)
        for i in range(0, 8, 2)
    ]
    for ordered in permutations(cards):
        monkeypatch.setattr(
            combo_engine,
            "_frame_candidates" if semantics else "_legacy_candidates",
            lambda *args, result=ordered, **kwargs: result,
        )
        ranked_cards = generate_and_rank_combinations(
            db, require_semantics=semantics, top_k=3
        )
        assert len(ranked_cards) == 3 and cards[3] in ranked_cards
        assert (
            len(
                generate_and_rank_combinations(db, require_semantics=semantics, top_k=4)
            )
            == 3
        )


def test_alias_quarantine_precedes_verification_and_audit(db):
    from tools.research_loop.combo_engine import audit_historical_combos_redundancy

    x = atom(db, "North opens", "North")
    y = atom(db, "South opens", "South", p=0.37)
    [card] = ranked(db)
    atom(db, "Reserved", "Northern", sealed=1)
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='quarantined' WHERE atom_id IN ('0','2')"
        )
        result = audit_historical_combos_redundancy(conn, [{"atom_ids": [x, y]}])
    assert result["ineligible_or_missing"] == 1
    assert result["measurable_combos"] == result["redundant_combos"] == 0
    assert result["redundancy_rate"] is None
    assert not result["sample_vetoed"]
    adapter = Adapter()
    assert not ranked(db)
    assert check(db, [card], adapter)["shortlisted"] == 0 and not adapter.calls


def test_resume_never_expands_shortlist(db):
    atom(db, "North opens", "North")
    atom(db, "South opens", "South", p=0.39)
    atom(db, "Blue sails", "Blue", pred="sail", p=0.2)
    atom(db, "Red sails", "Red", pred="sail", p=0.19)
    cards = ranked(db)
    assert len(cards) == 2
    adapter = Adapter()
    assert check(db, cards, adapter, limit=1)["checked"] == 1
    with pytest.raises(ValueError, match="shortlist changed"):
        check(db, cards, adapter, resume=True)
    assert len(adapter.calls) == 1


def test_panel_receipts_are_isolated_and_share_snapshot_limit(db, monkeypatch):
    from tools.research_loop import semantics
    from tools.research_loop.combo_engine import _available_slots

    atom(db, "North opens", "North")
    atom(db, "South opens", "South", p=0.39)
    atom(db, "Sky exits", "Sky", pred="exit", domain="sports", p=0.7)
    with closing(init_warehouse(db)) as conn:
        panel = _load_valid_atoms(conn)
        for row in panel:
            row.update(
                model_version="tier1:development-512-v1",
                book_valid=1,
                taste_valid=1,
                embedding_f32=pack_embedding_f32([1, 1, 0]),
            )

    def fake_rows(conn, size):
        assert size == 512
        return panel

    monkeypatch.setattr(semantics, "development_rows", fake_rows)
    [card] = semantic_shortlist(db, development_panel=512)
    from tools.research_loop.combo_engine import _frame_pool

    framed = _frame_pool(panel)
    control = _build_candidate("matched_random_control", [framed[0], framed[2]])
    adapter = Adapter(status="abstain")
    result = check(db, [card, control], adapter, development_panel=512)
    assert result["abstain"] == result["control"] == 1
    assert (
        check(db, [card, control], adapter, resume=True, development_panel=512)[
            "cached"
        ]
        == 2
    )
    assert len(adapter.calls) == 1
    with closing(init_warehouse(db)) as conn, conn:
        assert _available_slots(conn, "s", 0) == 298
        assert (
            conn.execute("SELECT count(*) FROM tier2_development_verdicts").fetchone()[
                0
            ]
            == 2
        )
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='tier2_verdicts'"
        ).fetchone()
        assert (
            conn.execute(
                "SELECT count(*) FROM atom_semantics WHERE model_version='tier1:fixture'"
            ).fetchone()[0]
            == 3
        )
        # Model a near-full reservation. Refuse before calls, including on retry.
        conn.execute("UPDATE tier2_development_shortlists SET size=299")
    assert not verified_bindings(db) and not verified_combinations(db, [card, control])
    assert len(semantic_shortlist(db)) <= 1
    with pytest.raises(ValueError, match="Shared Tier 2"):
        check(db, [card, control], adapter)
    assert len(adapter.calls) == 1


def test_verified_panel_is_never_assignment_evidence(db, monkeypatch):
    from tools.research_loop import semantics

    atom(db, "North opens", "North")
    atom(db, "South opens", "South", p=0.39)
    with closing(init_warehouse(db)) as conn:
        panel = _load_valid_atoms(conn)
    for row in panel:
        row.update(
            model_version="tier1:development-512-v1",
            book_valid=1,
            taste_valid=1,
            embedding_f32=pack_embedding_f32([1, 1, 0]),
        )
    monkeypatch.setattr(semantics, "development_rows", lambda conn, size: panel)
    cards = semantic_shortlist(db, development_panel=512)
    assert check(db, cards, Adapter(), development_panel=512)["verified"] == 1
    assert not verified_bindings(db)
    assert not verified_display_sha(db)
    assert not verified_combinations(db, cards)


def test_scout_recovers_nearest_cross_predicate_outside_local_price_window():
    from tools.research_loop.combo_engine import _dense_neighbors

    rows = [
        {
            "atom_id": str(i),
            "story_cluster_id": str(i),
            "predicate_family": str(i),
            "_vector": [1.0, float(i)],
            "_norm": (1.0 + i * i) ** 0.5,
        }
        for i in range(50)
    ]
    rows[1]["predicate_family"] = "0"
    rows[2]["story_cluster_id"] = "0"
    rows[-1].update(_vector=[1.0, 0.1], _norm=1.01**0.5)

    def neighbors(items):
        return [b["atom_id"] for a, b in _dense_neighbors(items) if a["atom_id"] == "0"]

    expected = ["49", *map(str, range(3, 11))]
    assert neighbors(rows) == neighbors(rows[::-1]) == expected


def test_parallel_neighbors_reorder_only_the_nearest_five():
    from tools.research_loop.parallel_neighbors import parallel_neighbors

    # The exact member text outside the shortlist must not displace an in-pool candidate.
    bucket = [
        {
            "atom_id": str(i),
            "canonical_proposition": "event type"
            if i in (0, 2, 6)
            else f"unrelated {i}",
            "_vector": [1.0, i * 0.1],
        }
        for i in range(7)
    ]

    def lookup(rows):
        return {
            a["atom_id"]: [b["atom_id"] for b in rest]
            for a, rest in parallel_neighbors(rows)
        }

    result = lookup(bucket)
    assert result == lookup(list(reversed(bucket)))
    assert result["0"][0] == "2"
    assert sorted(result["0"]) == list("12345")
    assert all(
        a not in others and len(set(others)) == 5 for a, others in result.items()
    )


def test_retain_best_parallel_candidate_per_new_subject():
    from tools.research_loop.combo_engine import _retain_parallel

    def entry(priority, *subjects):
        return priority, 0.8, [{"primary_entity": s} for s in subjects]

    pool = {
        ("a", "b"): entry(3, "X", "Y"),
        ("c", "d"): entry(2, "Y", "x."),
        ("e", "f"): entry(1, "Z", "W"),
    }
    assert list(_retain_parallel(pool, 2)) == [("a", "b"), ("e", "f")]


@pytest.mark.parametrize("gen", ["G5", "G6"])
@pytest.mark.parametrize("position", [0, 1])
@pytest.mark.parametrize("identity", ["venue", "market", "alias", "primary"])
def test_replacement_cannot_restore_reserved_identity(db, gen, position, identity):
    x = atom(db, "North opens", "North", p=0.36, stakes=1)
    y = atom(
        db,
        "Sky wins",
        "Sky",
        p=0.37 if gen == "G5" else 0.46,
        pred="qualify",
        domain="sports" if gen == "G5" else "entertainment",
        stakes=4,
    )
    if gen == "G6":
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE atom_semantics SET life_domain='weather'")
    assert ranked(db)[0].generator.startswith(gen)
    hidden = atom(db, "Separate event", "Unaffiliated", sealed=1)
    alias = ["NORTH", "sky"][position]
    with closing(sqlite3.connect(db)) as conn, conn:
        key = (x, y)[position]
        if identity == "venue":
            conn.execute(
                "UPDATE market_atoms SET external_id=? WHERE atom_id=?", (key, hidden)
            )
        elif identity == "market":
            conn.execute(
                "UPDATE market_atoms SET market_id=100 WHERE atom_id IN (?,?)",
                (key, hidden),
            )
        elif identity == "alias":
            conn.execute(
                "UPDATE market_atoms SET alias_subject_id=? WHERE atom_id=?",
                (alias, hidden),
            )
            conn.execute(
                "UPDATE market_atoms SET alias_subject_id='other' WHERE atom_id=?",
                (key,),
            )
        else:
            conn.execute(
                "UPDATE atom_semantics SET primary_entity=? WHERE atom_id=?",
                (alias, hidden),
            )
    assert not ranked(db, g6_proposals=[{"atom_ids": [x, y]}])
    assert not generate_and_rank_combinations(
        db, require_semantics=False, g6_proposals=[{"atom_ids": [x, y]}]
    )


def test_rare_ingredients_and_renderability_before_paid_shortlist(db):
    from tools.research_loop.combo_engine import _study_priority

    atom(db, "North opens a theater", "North")
    atom(db, "North reaches the final", "North", pred="qualify", domain="sports", p=0.4)
    atom(db, "South opens a theater", "South", p=0.37)
    with closing(init_warehouse(db)) as conn:
        rows = _load_valid_atoms(conn, require_semantics=True)
    by_id = {row["atom_id"]: row for row in rows}
    north, final, south = [by_id[str(i)] for i in range(3)]
    shared = _build_candidate("G1_parallel_family", [north, south])
    rare = _build_candidate("G2_persona_crossroads", [north, final])
    clipped = replace(shared, titles=("Too long…", "Another title"))
    ranked = [clipped, shared, rare]
    assert _study_priority(ranked, rows) == [rare, shared]
    assert ranked == [clipped, shared, rare]
    [only] = semantic_shortlist(db)
    assert only.combo_id == rare.combo_id


def test_ordinary_bonus_changes_only_final_rank_score(db):
    atom(db, "North launches", "North")
    atom(db, "South launches", "South", p=0.47)
    with closing(init_warehouse(db)) as conn:
        members = _load_valid_atoms(conn, require_semantics=True)
    left, right = [m["atom_id"] for m in members]

    def score(scores):
        return _build_candidate("G1_parallel_family", members, single_scores=scores)

    strong = score({left: 0.99, right: 0.99})
    assert strong.ordinary_ingredients == 0
    for scores in ({left: 0.31, right: 0.31}, {left: 0.29, right: 0.30}):
        assert score(scores).score == strong.score
        assert score(scores).synergy_score == strong.synergy_score

    ordinary = score({left: 0.29, right: 0.29})
    assert ordinary.ordinary_ingredients == 1
    assert ordinary.synergy_score == strong.synergy_score
    assert ordinary.score == pytest.approx(strong.score + 0.04)
    # Missing values can also earn this bonus. It cannot stand in for a grade.
    assert score({left: 0.29}).ordinary_ingredients == 1
    full = {f"extra-{i}": 0.60 for i in range(150)}
    assert score({**full, left: 0.59, right: 0.59}).ordinary_ingredients == 1
    assert score({**full, left: 0.60, right: 0.59}).ordinary_ingredients == 0


@pytest.mark.parametrize("case", ["bridge", "full", "nickname", "distinct"])
def test_club_components_survive_top_k_and_parallel_generation(db, case):
    """Two competitions, with the only bridge below the cutoff and outside the horizon."""
    from itertools import permutations, product

    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.combo_engine import _frame_pool, _rank_atoms
    from tools.research_loop.eval_harness import _compute_slice_metrics
    from tools.research_loop.single_engine import (
        B1_Discover_Incumbent,
        fetch_catalog_atoms,
        select_diverse_topk,
    )

    full, short = "Maple Harbor Falcons", "Harbor Falcons"
    left = short if case == "nickname" else full
    right = {"full": full, "distinct": "Valley Owls"}.get(case, short)
    titles = [
        f"Will {left} win the Coast Cup?",
        f"Will {right} take the Lake League title?",
        f"Will {short} ({full}) win the River Shield?",
    ]
    for i, (title, club) in enumerate(zip(titles, (left, right, full))):
        atom(
            db,
            title,
            club,
            pred="sports_title",
            domain="sports",
            horizon="year" if i == 2 else "month",
            cluster="B" if i == 1 else "A",
        )
    for i in range(22):
        atom(
            db, f"Exhibit {i} opens", f"Exhibit {i}", pred="general", cluster=f"art{i}"
        )

    with closing(init_warehouse(db)) as conn, conn:
        for i, title in enumerate(titles):
            conn.execute(
                "UPDATE market_atoms SET alias_subject_id=? WHERE atom_id=?",
                (_make_alias_subject_id(title), str(i)),
            )
        items = fetch_catalog_atoms(conn)
        assert len(items) == 25
        by_id = {it.atom_id: it for it in items}
        assert (by_id["0"].split_component_id == by_id["1"].split_component_id) == (
            case != "distinct"
        )
        rows = conn.execute(
            "SELECT m.*,s.* FROM market_atoms m JOIN atom_semantics s USING(atom_id) "
            "WHERE m.atom_id IN ('0','1','2') ORDER BY m.atom_id"
        ).fetchall()
    for it in items:
        it.canonical_grade, it.ordinal_target = "keep", 1
    for rank, bridge, reverse in product(range(1, 20), range(20, 25), (False, True)):
        order = [str(i) for i in range(3, 25)]
        order.insert(0, "0")
        order.insert(rank, "1")
        order.insert(bridge, "2")
        for pos, aid in enumerate(order):
            by_id[aid].discover_incumbent_score = 25 - pos
        pool = items[::-1] if reverse else items
        scores = B1_Discover_Incumbent().predict(pool)
        top = select_diverse_topk(scores, domain_penalty=0)
        expected = 20 if case == "distinct" else 19
        assert len(top) == 20
        assert ("1" in {s.atom_id for s in top}) == (case == "distinct")
        stats = _compute_slice_metrics(pool, scores)
        assert stats["unique_subjects_at_20"] == expected
        assert stats["diverse_unique_subjects_at_20"] == 20

    for order, prices in product(
        permutations(rows), [(0.32, 0.4), (0.4, 0.32), (0.6, 0.68), (0.68, 0.6)]
    ):
        pool = _frame_pool(order)
        assert len(pool) == 3
        for row in pool:
            if row["atom_id"] in ("0", "1"):
                row["p_market"] = prices[int(row["atom_id"])]
        cards = _rank_atoms(pool, require_semantics=True)
        assert any(
            c.generator == "G1_parallel_family" and set(c.atom_ids) == {"0", "1"}
            for c in cards
        ) == (case == "distinct")


def test_missing_book_bridge_can_only_exclude_never_supply_a_candidate(db):
    from tools.research_loop.combo_engine import _frame_candidates
    from tools.research_loop.single_engine import (
        B0_Random,
        B1_Discover_Incumbent,
        fetch_catalog_atoms,
        select_diverse_topk,
    )

    for name in (
        "Maple Harbor Falcons",
        "Harbor Falcons",
        "Maple Harbor Falcons",
        "Valley Owls",
    ):
        atom(db, f"{name} wins trophy", name, p=0.31 + 0.02 * len(name))
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='ent_harbor_falcons',book_valid=0 WHERE atom_id='2'"
        )
        items = fetch_catalog_atoms(conn)
        frames = _load_valid_atoms(conn, require_semantics=True)
    assert (
        {x.atom_id for x in items} == {m["atom_id"] for m in frames} == {"0", "1", "3"}
    )
    for model in (B0_Random(), B1_Discover_Incumbent()):
        selected = select_diverse_topk(model.predict(items))
        assert len(selected) == 2 and "3" in {s.atom_id for s in selected}
    cards = _frame_candidates(frames, None, None)
    assert cards and all("3" in c.atom_ids and len(c.atom_ids) == 2 for c in cards)


@pytest.mark.parametrize("book_valid", [True, False])
def test_shared_opponent_blocks_exposure_without_merging_the_primary_clubs(
    db, book_valid
):
    """The opponent occurs on the eligible fixtures or only on unpriced siblings."""
    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.combo_engine import subject_tokens
    from tools.research_loop.single_engine import (
        fetch_atoms_by_ids,
        fetch_catalog_atoms,
        ranking_subjects,
    )
    from tools.research_loop.split_guard import story_components

    clubs = ("Maple Harbor Falcons", "Valley Owls")
    opponent = "River Foxes"
    for club in clubs:
        atom(
            db,
            f"Will {club} win the cup?",
            club,
            secondary=opponent if book_valid else None,
        )
    for i in range(23):
        atom(db, f"Exhibit {i} opens", f"Exhibit {i}", pred="general")
    if not book_valid:
        for club in clubs:
            atom(db, f"Will {club} win the shield?", club, secondary=opponent)
    with closing(init_warehouse(db)) as conn, conn:
        for aid, title in conn.execute(
            "SELECT atom_id,raw_title FROM market_atoms"
        ).fetchall():
            conn.execute(
                "UPDATE market_atoms SET market_id=?, alias_subject_id=?,book_valid=? WHERE atom_id=?",
                (
                    int(aid) + 1,
                    _make_alias_subject_id(title) if int(aid) < 2 else None,
                    int(aid) < 25,
                    aid,
                ),
            )
        items = fetch_catalog_atoms(conn)
        assert len(items) == 25
        by_id = fetch_atoms_by_ids(conn, ["0", "1"])
        assert by_id["0"].split_component_id == by_id["1"].split_component_id
        frames = _load_valid_atoms(conn, require_semantics=True)
        # Quarantine still propagates via the shared opponent, including unpriced rows.
        conn.execute("UPDATE market_atoms SET is_sealed_eval=1 WHERE atom_id='1'")
        assert {"0", "1"} <= story_components(conn)[0]
        assert not fetch_atoms_by_ids(conn, ["0", "1"])

    _assert_club_orders(items)
    assert len(set(ranking_subjects(list(by_id.values())).values())) == 2
    first, second = [a for a in frames if a["atom_id"] in ("0", "1")]
    assert subject_tokens(first).isdisjoint(subject_tokens(second))


@pytest.mark.parametrize("competition_first", [True, False], ids=["passive", "active"])
def test_competition_title_cannot_merge_distinct_clubs(db, competition_first):
    """Only the wording of rows 24 and 25 changes in Checker's control."""
    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.single_engine import fetch_catalog_atoms, ranking_subjects
    from tools.research_loop.split_guard import story_components

    clubs = ("Maple Harbor Falcons", "Valley Owls")
    for club in clubs:
        atom(db, f"Will {club} win the Lake League?", club, pred="sports_title")
    for i in range(21):
        atom(db, f"Exhibit {i} opens", f"Exhibit {i}", pred="general")
    for club in clubs:
        title = (
            f"Will the River Cup go to {club}?"
            if competition_first
            else f"Will {club} win the River Cup?"
        )
        atom(db, title, club, pred="sports_title")
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET market_id=CAST(atom_id AS INTEGER)+1")
        for aid, title in conn.execute(
            "SELECT atom_id, raw_title FROM market_atoms WHERE atom_id IN ('0','1','23','24')"
        ).fetchall():
            conn.execute(
                "UPDATE market_atoms SET alias_subject_id=? WHERE atom_id=?",
                (_make_alias_subject_id(title), aid),
            )
        items = fetch_catalog_atoms(conn)
        catalog = {it.atom_id: it for it in items}
        cup_alias = catalog["23"].alias_subject_id
        assert (cup_alias == catalog["24"].alias_subject_id) == competition_first
        if competition_first:
            assert cup_alias == "ent_river_cup"
            conn.execute("UPDATE market_atoms SET is_sealed_eval=1 WHERE atom_id='0'")
            assert {"0", "1", "23", "24"} <= story_components(conn)[0]

    _assert_club_orders(items)
    for pool in (items, [replace(it, primary_component_id="") for it in items]):
        subjects = ranking_subjects(pool)
        assert subjects["0"] == subjects["23"]
        assert subjects["1"] == subjects["24"]
        assert subjects["0"] != subjects["1"]


def _assert_club_orders(items, *, same_club=False):
    from itertools import product

    from tools.research_loop.eval_harness import _compute_slice_metrics
    from tools.research_loop.single_engine import B1_Discover_Incumbent, select_diverse_topk

    assert len(items) == 25
    catalog = {it.atom_id: it for it in items}
    for item in items:
        item.canonical_grade, item.ordinal_target = "keep", 1
    results = []
    for rank, reverse in product(range(1, 20), (False, True)):
        order = ["0", *(str(i) for i in range(2, 25))]
        order.insert(rank, "1")
        for pos, aid in enumerate(order):
            catalog[aid].discover_incumbent_score = 25 - pos
        pool = items[::-1] if reverse else items
        scores = B1_Discover_Incumbent().predict(pool)
        selected = select_diverse_topk(scores, domain_penalty=0)
        metrics = _compute_slice_metrics(pool, scores)
        assert len(selected) == 20
        assert metrics["raw_known_subject_slots"] == metrics["diverse_known_subject_slots"] == 20
        assert metrics["diverse_unique_subjects_at_20"] == 20
        kept = {s.atom_id for s in selected}
        assert "0" in kept
        results.append((metrics["unique_subjects_at_20"], "1" in kept))
    expected = (19, False) if same_club else (20, True)
    assert results.count(expected) == 38


def test_competition_exposure_cannot_swallow_a_nickname_bridge():
    from tools.research_loop.split_guard import subject_components

    rows = [
        ("full", "ent_will_river_cup", "Maple Harbor Falcons", None),
        ("bridge", "ent_will_harbor_falcons", "Maple Harbor Falcons", None),
        ("short", None, "Harbor Falcons", None),
        ("other", "ent_river_cup", "Valley Owls", None),
        ("cup", None, "River Cup", None),
        ("partial", "ent_harbor_falcons", "Farharbor Falcons", None),
    ]
    for ordered in (rows, rows[::-1]):
        subjects = subject_components(ordered)
        assert subjects["full"] == subjects["bridge"] == subjects["short"]
        assert len({subjects[key] for key in ("full", "other", "cup", "partial")}) == 4


@pytest.mark.parametrize("league", ["NBA", "NFL", "MLB", "NHL"])
def test_recognized_league_does_not_alias_the_competing_clubs(league):
    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.split_guard import subject_components

    clubs = ("Maple Harbor Falcons", "Valley Owls")
    rows = [
        (club, _make_alias_subject_id(f"Will {club} win the {league} title?"), club, None)
        for club in clubs
    ]
    assert all(row[1] == league.lower() for row in rows)
    for ordered in (rows, rows[::-1]):
        assert len(set(subject_components(ordered).values())) == 2


def test_recognized_club_alias_still_joins_primary_names():
    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.split_guard import subject_components

    alias = _make_alias_subject_id("Will Man Utd win the River Cup?")
    assert alias == "manchester_united"
    subjects = subject_components([
        ("full", None, "Manchester United", None),
        ("short", alias, "Man Utd", None),
        ("rival", alias, "Valley Owls", None),
    ])
    assert subjects["full"] == subjects["short"] != subjects["rival"]


@pytest.mark.parametrize(
    "clubs",
    [
        ("Maple Harbor Falcons", "Maple Harbor Owls"),
        ("Dynamo Maple Harbor", "Sporting Maple Harbor"),
    ],
    ids=["prefix", "suffix"],
)
@pytest.mark.parametrize("priced", [True, False], ids=["priced", "unpriced"])
@pytest.mark.parametrize("city_first", [True, False], ids=["lead-in", "trailing"])
@pytest.mark.parametrize("reader", ["catalog", "ids", "pairs"])
def test_shared_city_cannot_merge_distinct_clubs(db, clubs, priced, city_first, reader):
    """The city is a split clue even when it occurs only below the ranking cutoff."""
    titles = [
        f"Playing in Maple Harbor, will {club} win the River Cup?"
        if city_first
        else f"Will {club} win the River Cup playing in Maple Harbor?"
        for club in clubs
    ]
    aliases = _check_club_bridge(
        db, clubs, titles, priced, reader, same_club=False, shared_exposure=city_first
    )
    assert list(aliases.values()).count("ent_maple_harbor") == (2 if city_first else 0)


@pytest.mark.parametrize("adjective", ["Unbeaten", "unbeaten"])
@pytest.mark.parametrize("priced", [True, False], ids=["priced", "unpriced"])
@pytest.mark.parametrize("reader", ["catalog", "ids", "pairs"])
def test_adjective_cannot_break_a_nickname_bridge(db, adjective, priced, reader):
    """A title-only adjective must not compete with the one actual full club name."""
    full, short = "Maple Harbor Falcons", "Harbor Falcons"
    titles = [
        f"Will {short} ({full}) win the River Cup?",
        f"Will {adjective} {short} win the River Cup?",
    ]
    aliases = _check_club_bridge(
        db, (full, short), titles, priced, reader, same_club=True, shared_exposure=True
    )
    assert ("ent_unbeaten_harbor_falcons" in aliases.values()) == (adjective == "Unbeaten")


def _check_club_bridge(db, clubs, titles, priced, reader, *, same_club, shared_exposure):
    """Two monthly candidates and two annual clues, outside the raw top twenty."""
    from itertools import permutations, product

    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.combo_engine import _rank_atoms
    from tools.research_loop.single_engine import fetch_atoms_by_ids, fetch_catalog_atoms
    from tools.research_loop.split_guard import story_components

    for club in clubs:
        atom(db, f"Will {club} win the Lake League?", club, pred="sports_title", domain="sports")
    if reader != "pairs":
        for i in range(21 if priced else 23):
            atom(db, f"Exhibit {i} opens", f"Exhibit {i}", pred="general")
    connectors = [
        atom(db, title, club, pred="sports_title", domain="sports", horizon="year")
        for title, club in zip(titles, clubs, strict=True)
    ]
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET market_id=CAST(atom_id AS INTEGER)+1")
        if not priced:
            conn.executemany(
                "UPDATE market_atoms SET book_valid=0, p_market=NULL WHERE atom_id=?",
                [(aid,) for aid in connectors],
            )
        aliases = {
            aid: _make_alias_subject_id(title)
            for aid, title in conn.execute(
                "SELECT atom_id, raw_title FROM market_atoms WHERE atom_id IN ('0','1',?,?)",
                connectors,
            )
        }
        conn.executemany(
            "UPDATE market_atoms SET alias_subject_id=? WHERE atom_id=?",
            [(alias, aid) for aid, alias in aliases.items()],
        )
        assert len(aliases) == 4
        if reader == "pairs":
            frames = _load_valid_atoms(conn, require_semantics=True)
        elif reader == "ids":
            items = list(fetch_atoms_by_ids(conn, [str(i) for i in range(25)]).values())
        else:
            items = fetch_catalog_atoms(conn)
        if shared_exposure:
            conn.execute("UPDATE market_atoms SET is_sealed_eval=1 WHERE atom_id='0'")
            assert set(aliases) <= story_components(conn)[0]

    if reader != "pairs":
        _assert_club_orders(items, same_club=same_club)
        return aliases

    assert {row["atom_id"] for row in frames} == (set(aliases) if priced else {"0", "1"})
    pairs = 0
    for order, prices in product(
        permutations(frames), [(0.32, 0.4), (0.4, 0.32), (0.6, 0.68), (0.68, 0.6)]
    ):
        pool = [dict(row) for row in order]
        for row in pool:
            if row["atom_id"] in ("0", "1"):
                row["p_market"] = prices[int(row["atom_id"])]
        cards = _rank_atoms(pool, require_semantics=True)
        parallel = [card for card in cards if card.generator == "G1_parallel_family"]
        if same_club:
            pairs += bool(parallel)
        else:
            pairs += any(set(card.atom_ids) == {"0", "1"} for card in parallel)
    arrangements = 96 if priced else 8
    assert pairs == (0 if same_club else arrangements)
    return aliases


def test_city_as_a_primary_cannot_certify_two_club_nicknames():
    from tools.research_loop.split_guard import subject_components

    rows = [
        ("city", None, "Maple Harbor", None),
        ("dynamo", "ent_maple_harbor", "Dynamo Maple Harbor", None),
        ("sporting", "ent_maple_harbor", "Sporting Maple Harbor", None),
    ]
    for order in (rows, rows[::-1]):
        subjects = subject_components(order)
        assert len(set(subjects.values())) == 3
        # Filtering out a club cannot turn a place into a unique nickname.
        subset = [(aid, alias, primary, subjects[aid]) for aid, alias, primary, _ in rows[:2]]
        assert len(set(subject_components(subset).values())) == 2
