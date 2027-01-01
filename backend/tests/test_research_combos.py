"""Offline invariants on invented fixtures. No secrets or provider calls."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from itertools import combinations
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


_CLUBS = ("Maple Harbor Falcons", "Valley Owls")
_PRICES = ((0.32, 0.40), (0.40, 0.32), (0.60, 0.68), (0.68, 0.60))
_WINS = ("championship_winner", 1)
_PLAYOFFS = ("playoff_qualification", 1)
_COACH = ("ceo_or_coach_exit", -1)


def _club_atoms(db, rows, *, reverse=False, prices=(0.32, 0.40, 0.48), kind="team", domains=("sports",) * 3, option=()):
    """Rows are (title, primary, (predicate, polarity)), read as Tier 1 reads them.

    A title in `option` is a field's option, "Option — the field's title", as the atomizer writes it.
    """
    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.gemini_adapter import _ground_frame

    kinds = kind if isinstance(kind, tuple) else (kind,) * 3
    priced = list(zip(rows, prices, domains, kinds))
    for (title, primary, (pred, polarity)), p, domain, kind in priced[::-1] if reverse else priced:
        frame = _ground_frame(
            title,
            {
                "index": 0,
                "primary_entity": primary,
                "primary_entity_type": kind,
                "secondary_entity": None,
                "geo_anchor": None,
                "geo_state": None,
                "life_domain": domain,
                "predicate_family": pred,
                "polarity": polarity,
                "salient_number": None,
                "salient_unit": None,
            },
        )
        assert frame["primary_entity"] == primary
        key = atom(
            db,
            title,
            primary,
            pred=frame["predicate_family"],
            domain=frame["life_domain"],
            p=p,
            kind="field_outcome_leg" if title in option else "binary_market",
        )
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "UPDATE market_atoms SET alias_subject_id=? WHERE atom_id=?",
                (_make_alias_subject_id(title.split(" — ")[-1]), key),
            )
            conn.execute(
                "UPDATE atom_semantics SET primary_entity_type=?, polarity=? WHERE atom_id=?",
                (frame["primary_entity_type"], frame["polarity"], key),
            )
    with closing(sqlite3.connect(db)) as conn:
        return {a for (a,) in conn.execute("SELECT alias_subject_id FROM market_atoms")}


def _assign_real_stories(db):
    """Group the rows into stories as the atomizer does, not one story a row."""
    from datetime import UTC, datetime

    from tools.research_loop import atomize

    with closing(sqlite3.connect(db)) as conn, conn:
        conn.row_factory = sqlite3.Row
        atoms = [dict(r) for r in conn.execute("SELECT * FROM market_atoms ORDER BY atom_id")]
        for n, a in enumerate(atoms):
            a["market_id"] = n
            a["twin_equivalence_id"] = atomize._make_twin_equivalence_id(a["raw_title"])
            a["entailment_group_id"] = atomize._make_entailment_group_id(a["raw_title"], None)
        atomize._assign_stories(atoms, list(range(len(atoms))), atomize._UnionFind(len(atoms)), None, datetime.now(UTC))
        for a in atoms:
            conn.execute(
                "UPDATE market_atoms SET twin_equivalence_id=?,entailment_group_id=?,story_cluster_id=?,"
                "cv_fold=1,is_sealed_eval=0 WHERE atom_id=?",
                (a["twin_equivalence_id"], a["entailment_group_id"], a["story_cluster_id"], a["atom_id"]),
            )
    return [a["story_cluster_id"] for a in atoms]


def _pairs(db, generator):
    # No require_semantics: Tier 1 must be picked up from the published frames.
    return [
        set(c.atom_ids)
        for c in generate_and_rank_combinations(db)
        if c.generator == generator
    ]


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("league", ["NFL", "NBA", "MLB", "NHL"])
def test_league_alias_neither_drops_nor_joins_two_clubs(db, league, reverse, prices):
    rows = [
        (f"Will the {club} win the {league} {side} division?", club, _WINS)
        for club, side in zip(_CLUBS, ("East", "West"))
    ]
    assert _club_atoms(db, rows, reverse=reverse, prices=prices) == {league.lower()}
    assert _pairs(db, "G1_parallel_family") == [{"0", "1"}]
    # The atomizer puts one league in one story. Two clubs are still two stories on a card.
    first, second = _assign_real_stories(db)
    assert first == second
    assert _pairs(db, "G1_parallel_family") == [{"0", "1"}]


def test_the_dense_and_sorted_searches_use_the_same_story_rule():
    from tools.research_loop.combo_engine import _conflict_runs, _dense_neighbors

    def row(n, primary, alias="nba"):
        return {"atom_id": str(n), "story_cluster_id": "c", "primary_entity": primary, "alias_subject_id": alias,
                "predicate_family": str(n), "p_market": 0.3 + n / 100, "raw_title": f"t{n}",
                "canonical_proposition": f"t{n}", "_vector": [1.0, n / 10], "_norm": (1 + n * n / 100) ** 0.5}

    rows = [row(0, "Pell Owls"), row(1, "Tarn Foxes"), row(2, "Pell Owls"), row(3, "Ash Crows", "river_cup")]
    near = {(a["atom_id"], b["atom_id"]) for a, b in _dense_neighbors(rows)}
    assert ("0", "1") in near and ("0", "2") not in near and ("1", "3") in near
    stories, stops = _conflict_runs("G1_parallel_family", rows[:2] + rows[3:])[0]
    assert len(set(stories)) == 3 and stops == [1, 2, 3]


def test_one_club_in_a_league_story_is_still_one_story(db):
    from tools.research_loop.combo_engine import _story, forbidden_pair

    rows = [(f"Will the {_CLUBS[0]} reach the NBA playoffs?", _CLUBS[0], _PLAYOFFS),
            (f"Will the {_CLUBS[0]} change NBA coaches?", _CLUBS[0], _COACH)]
    _club_atoms(db, rows)
    first, second = _assign_real_stories(db)
    assert first == second and not _pairs(db, "G2_persona_crossroads")

    def row(primary, alias="nba", cluster="c", **extra):
        return {"atom_id": primary, "primary_entity": primary, "alias_subject_id": alias, "story_cluster_id": cluster, **extra}

    assert forbidden_pair(row("Pell Owls"), row("Pell  owls", atom_id="x")) == (True, "same_story_cluster")
    for one, two in [("Pell Owls", "Unknown"), ("Pell Owls", "NBA"), ("other", "none")]:
        assert _story(row(two)) == "c" and one
    # An opponent, a city or a person as the shared alias still means one story.
    assert forbidden_pair(row("Pell Owls", "buffalo_bills"), row("Tarn Foxes", "buffalo_bills"))[0]
    # The other grounds are untouched.
    for key in ("twin_equivalence_id", "entailment_group_id", "parent_group_id"):
        assert forbidden_pair(row("Pell Owls", **{key: "t"}), row("Tarn Foxes", **{key: "t"}))[0]


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("nickname", ["Comets", "Lanterns", "Otters", "the Comets", "The Lanterns", "the Otters",
                                      "New Pell", "Maple Harbor", "West Valley", "Cedar Falls"])
def test_one_nickname_in_two_leagues_is_two_clubs(db, nickname, reverse, prices):
    rows = [
        (f"Will {'' if ' ' in nickname else 'the '}{nickname} reach the NBA playoffs?", nickname, _PLAYOFFS),
        (f"Will {'' if ' ' in nickname else 'the '}{nickname} change NHL coaches?", nickname, _COACH),
    ]
    assert _club_atoms(db, rows, reverse=reverse, prices=prices) == {"nba", "nhl"}
    assert not _pairs(db, "G2_persona_crossroads")
    _assign_real_stories(db)
    from tools.research_loop.combo_engine import semantic_shortlist

    assert not _pairs(db, "G2_persona_crossroads") and not semantic_shortlist(db)


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("league", ["NFL", "NBA", "MLB", "NHL"])
@pytest.mark.parametrize("pair", [("St. Mary Foxes", "Saint Mary Foxes"), ("Mt Pell Owls", "Mount Pell Owls"),
                                  ("Pell City Foxes", "Pell Foxes"), ("New Pell", "N.P. Foxes"), ("New Pell", "Pell Foxes"),
                                  ("New Pell Timberwolves", "NP Wolves"), ("New Pell Mavericks", "NP Mavs"),
                                  ("New Pell 76ers", "NP Sixers"), ("New Pell Canadiens", "NP Habs"),
                                  ("New Pell Capitals", "NP Caps"), ("New Pell Jaguars", "NP Jags"),
                                  ("New Pell Athletics", "NP A's"), ("New Pell Timberwolves", "New Pell Wolves")])
def test_one_club_spelled_two_ways_is_not_two_contenders(db, league, reverse, prices, pair):
    """The Checker's case: the league's story split on the spelling of the place."""
    from tools.research_loop.combo_engine import semantic_shortlist

    rows = [(f"Will the {pair[0]} reach the {league} playoffs?", pair[0], _PLAYOFFS),
            (f"Can the {pair[1]} qualify for the {league} postseason?", pair[1], _PLAYOFFS)]
    _club_atoms(db, rows, reverse=reverse, prices=prices)
    first, second = _assign_real_stories(db)
    assert first == second
    assert not _pairs(db, "G1_parallel_family") and not semantic_shortlist(db)


@pytest.mark.parametrize(
    ("one", "two", "kinds", "distinct"),
    [
        ("New Pell", "Foxes", ("team", "team"), False),  # a place and a nickname: one club or two
        ("NP", "Foxes", ("team", "team"), False),
        ("NP", "New Pell Foxes", ("team", "team"), False),
        ("NP", "Tarn Valley Foxes", ("team", "team"), True),
        ("NPF", "New Pell Foxes", ("team", "team"), False),  # the nickname is in the code
        ("NPF", "New Pell", ("team", "team"), False),
        ("NPF", "NP Foxes", ("team", "team"), False),
        ("NPF", "NP", ("team", "team"), False),
        ("NPF", "Foxes", ("team", "team"), False),
        ("CDR", "Cedar Owls", ("team", "team"), True),  # on no list, and no letters are guessed
        ("CO", "Cedar Owls", ("team", "team"), False),
        ("NAP", "Napa", ("team", "team"), False),
        ("NAP", "Napa Owls", ("team", "team"), False),  # a word cut short, as Mavs is
        ("LA", "Las Cruces Owls", ("team", "team"), True),
        ("DEN", "Dortmund", ("team", "team"), True),
        ("PHX", "Phoenix Mercury", ("team", "team"), False),  # a club of that city on no list
        ("NPF", "Tarn Valley Foxes", ("team", "team"), True),
        ("NPF", "New Tarn Owls", ("team", "team"), True),
        ("NPF", "TVO", ("team", "team"), True),
        ("WAS", "WSH", ("team", "team"), False),
        ("AI", "Ada Ito", (None, None), True),
        ("New Pell", "Foxes", (None, "team"), True),
        ("NPO", "Napa Owls", ("team", "team"), True),
        ("PHX", "Philadelphia 76ers", ("team", "team"), True),  # listed, so its letters are not tried
        ("PHX", "Phoenix", ("team", "team"), False),
        ("PHX", "Suns", ("team", "team"), False),
        ("PHX", "the Lakers", ("team", "team"), True),
        ("G.S.W.", "Golden State Warriors", ("team", "team"), False),
        ("PHI", "Philadelphia Eagles", ("team", "team"), False),  # no league named: any of its clubs
        ("PHI", "Philadelphia Flyers", ("team", "team"), False),
        ("PHI", "Pittsburgh Steelers", ("team", "team"), True),
        ("WAS", "Boston Celtics", ("team", "team"), True),
        ("PHI", "the Flyers", ("team", "team"), False),
        ("LA", "Los Angeles Dodgers", ("team", "team"), False),  # on two lists, neither of them baseball's
        ("LA", "the Dodgers", ("team", "team"), False),
        ("LA", "LAD", ("team", "team"), False),
        ("LAR", "Los Angeles Dodgers", ("team", "team"), True),
        ("LAR", "Saints", ("team", "team"), True),  # not "Saint" Louis, where the Rams played
        ("LAD", "Angels", ("team", "team"), True),  # not Los "Angeles"
        ("Phila. Eagles", "PHI", ("team", "team"), False),
        ("Phila. Eagles", "PIT", ("team", "team"), True),
        ("Okla. City Thunder", "OKC", ("team", "team"), False),
        ("Minn. Wild", "MIN", ("team", "team"), False),
        ("Minn. Wild", "Minnesota Vikings", ("team", "team"), True),
        ("SD", "Los Angeles Dodgers", ("team", "team"), True),
        ("CHI", "Chicago Cubs", ("team", "team"), False),
        ("DC", "Washington Wizards", ("team", "team"), False),
        ("DC", "Boston Celtics", ("team", "team"), True),
        ("NY Foxes", "New York", ("team", "team"), False),
        ("NY Foxes", "New Pell", ("team", "team"), True),
        ("Cincy", "Cincinnati Reds", ("team", "team"), False),
        ("SAC", "Athletics", ("team", "team"), False),
        ("POR", "Portugal", ("team", "team"), False),  # the letters still count beside a name on no list
        ("PHX", "Phoebe Tarn", ("team", None), True),
        ("DEN", "Denzel Stone", ("team", "actor"), True),
        ("DEN", "Denim Works", ("team", "company"), True),
        ("CHI", "Chile", ("country", "country"), False),
        ("CHI", "Chile", ("team", "team"), False),
        ("Miami", "the Hurricanes", ("team", "team"), False),  # a college club is on no list
        ("San Diego Chargers", "LAC", ("team", "team"), False),
        ("AZ", "AZ Systems", ("company", "company"), False),  # a company is not two baseball clubs
        ("AZ", "AZ Systems", ("company", "organization"), False),
        ("AZ", "AZ Systems", ("organization", "company"), False),
        ("AZ", "AZ Systems", (None, None), False),
        ("AZ", "Tarn Systems", ("company", "company"), True),
        ("AZ", "Arizona Foods", ("company", "company"), True),
        ("AZ", "Arizona Cardinals", ("company", "team"), True),  # the company is not the club its letters spell
        ("ATL", "Atlanta Labs", ("team", "company"), True),
        ("Suns", "Phoenix", ("company", "company"), True),
        ("Suns", "Phoenix", ("team", "team"), False),
        ("LAL", "LA Clippers", ("team", "team"), True),
        ("LAC", "LA Clippers", ("team", "team"), False),
        ("CHI", "White Sox", ("team", "team"), False),
        ("BOS", "White Sox", ("team", "team"), True),
        ("PHX", "Philadelphia", ("team", "team"), True),
        ("CHI", "Chicago Eagles", ("team", "team"), False),  # no such club on the list, but the place is the same
        ("MIN", "Min Tarn", ("person", "person"), False),
        ("CHI", "Hawks", ("team", "team"), False),  # the hockey club, not only the first with that code
        ("NPF", "NPX", ("team", "team"), True),
        ("NP", "NPF", ("team", "team"), False),  # on no list: one begins the other
        ("POW", "Napa Owls", ("team", "team"), True),
        ("OAK", "Sacramento Athletics", ("team", "team"), False),  # the club moved and kept its name
        ("TWS", "Tarn White Sox", ("team", "team"), False),
        ("NPF", "New Pell Foxes", ("sports_team", "basketball team"), False),
        ("New Pell Foxes", "NP Foxes", ("franchise", "city"), False),
        ("Tessa J. Brooks", "Milo Brooks", ("politician", "elected politician"), True),
        ("Tessa J. Brooks", "Milo Brooks", ("person", "person"), True),
        ("Tessa J. Brooks", "Milo Brooks", (None, None), False),  # nobody said they are people
        ("Tessa J. Brooks", "Milo Brooks", ("person", None), True),
        ("NP Rockets", "New Pell Rockets", ("company", "company"), True),
        ("Ada Tarn", "Foxes", ("person", "team"), True),
        ("AI", "Ada Ito", ("topic", "person"), True),
        ("New Pell", "Tarn Valley", ("team", "team"), True),
    ],
)
def test_half_a_name_is_compared_with_the_half_that_is_there(one, two, kinds, distinct):
    from tools.research_loop.combo_engine import _distinct_subjects

    rows = [{"primary_entity": n, "primary_entity_type": k} for n, k in zip((one, two), kinds)]
    assert _distinct_subjects(rows) is distinct and _distinct_subjects(rows[::-1]) is distinct


def _atomize(tmp_path, titles):
    """Two independent markets through the real atomizer: its aliases, stories and folds."""
    from tools.research_loop.atomize import atomize_catalog

    catalog, out = tmp_path / "catalog.sqlite", tmp_path / "atoms.sqlite"
    for path in (catalog, out):
        path.unlink(missing_ok=True)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        conn.execute(
            "CREATE TABLE markets (market_id INTEGER, source TEXT, market_external_id TEXT, market_title TEXT, category TEXT,"
            " llm_sport_category TEXT, market_type TEXT, group_id TEXT, mutually_exclusive INTEGER, event_linked INTEGER,"
            " status TEXT, resolution_date TEXT, volume_24h REAL)")
        conn.execute(
            "CREATE TABLE outcomes (market_id INTEGER, outcome_external_id TEXT, outcome_title TEXT, raw_probability REAL)")
        for n, title in enumerate(titles):
            conn.execute("INSERT INTO markets VALUES (?,'fixture',?,?,'sports','sports','binary',NULL,0,0,'open',NULL,100)",
                         (n, f"m{n}", title))
            for name, p in (("Yes", 0.4), ("No", 0.6)):
                conn.execute("INSERT INTO outcomes VALUES (?,?,?,?)", (n, f"o{n}{name}", name, p))
    atomize_catalog(catalog, out)
    with closing(sqlite3.connect(out)) as conn:
        return conn.execute(
            "SELECT alias_subject_id,story_cluster_id,twin_equivalence_id,entailment_group_id FROM market_atoms ORDER BY external_id"
        ).fetchall()


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
def test_a_club_and_its_code_are_one_club(db, reverse, prices):
    """The Checker's case: the full name has the club's alias and the code has the league's."""
    from tools.research_loop.combo_engine import semantic_shortlist

    clubs = {"GSW": "Golden State Warriors", "NYK": "New York Knicks", "LAL": "Los Angeles Lakers", "SAS": "San Antonio Spurs"}
    for n, (code, full) in enumerate(clubs.items()):
        for m, other in enumerate(clubs.values()):
            path = db.with_name(f"{n}{m}.sqlite")
            with closing(init_warehouse(path)) as conn, conn:
                conn.execute("INSERT INTO catalog_snapshots VALUES ('s','t','x',0,0,NULL)")
            rows = [(f"Will the {other} reach the NBA playoffs?", other, _PLAYOFFS),
                    (f"Can {code} qualify for the NBA postseason?", code, _PLAYOFFS)]
            assert "nba" in _club_atoms(path, rows, reverse=reverse, prices=prices)
            assert bool(_pairs(path, "G1_parallel_family")) is (other != full), (code, other)
            assert bool(semantic_shortlist(path)) is (other != full), (code, other)


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("league,code,own,other", [
    ("NBA", "PHX", "Phoenix Suns", "Philadelphia 76ers"),
    ("NBA", "LAL", "Los Angeles Lakers", "Los Angeles Clippers"),
    ("NFL", "BAL", "Baltimore Ravens", "Buffalo Bills"),
    ("NFL", "NO", "New Orleans Saints", "New England Patriots"),
    ("NFL", "LAR", "Los Angeles Rams", "Los Angeles Chargers"),
])
def test_a_code_whose_letters_fit_another_club_still_faces_it(db, league, code, own, other, prices, reverse):
    """Both ways round: out beside its own club, in beside the club its letters also run through."""
    from tools.research_loop.club_codes import CLUB_CODES
    from tools.research_loop.combo_engine import semantic_shortlist

    theirs = next(c for c, name in CLUB_CODES[league.lower()].items() if name == other)
    for club in (own, other, theirs):
        path = db.with_name(f"{club}.sqlite")
        with closing(init_warehouse(path)) as conn, conn:
            conn.execute("INSERT INTO catalog_snapshots VALUES ('s','t','x',0,0,NULL)")
        rows = [(f"Will {club} reach the {league} playoffs?", club, _PLAYOFFS),
                (f"Can {code} qualify for the {league} postseason?", code, _PLAYOFFS)]
        assert league.lower() in _club_atoms(path, rows, reverse=reverse, prices=prices)
        assert bool(_pairs(path, "G1_parallel_family")) is (club != own)
        assert bool(semantic_shortlist(path)) is (club != own)


@pytest.mark.parametrize("aliases", ["both", "first", "second"])
@pytest.mark.parametrize("league", ["nba", "nfl", "mlb", "nhl"])
def test_every_way_to_name_a_club_faces_every_club_but_its_own(league, aliases):
    """The whole of each league by code, by code and nickname, in full, by nickname and by place.

    Two names may face each other when, and only when, no club answers to both.
    """
    from tools.research_loop.club_codes import CLUB_CODES, halves
    from tools.research_loop.combo_engine import _distinct_subjects, forbidden_pair

    codes = CLUB_CODES[league]
    clubs = sorted(set(codes.values()))
    assert len(clubs) == {"nba": 30, "nfl": 32, "mlb": 30, "nhl": 32}[league]
    means = {}
    for code, club in codes.items():
        means[code], means[f"{code} {halves(club)[1]}"] = {club}, {club}
    for club in clubs:
        place, nickname = halves(club)
        means[club] = means[nickname] = {club}
        if place:
            means[place] = {other for other in clubs if halves(other)[0] == place}
    if league == "nfl":
        means["LA"] = means["Los Angeles"]  # the Rams' code is also the Chargers' city

    def row(name, n, alias):
        return {"atom_id": n, "primary_entity": name, "primary_entity_type": "team", "alias_subject_id": alias,
                "story_cluster_id": "league" if alias else f"own {n}"}

    wrong = []
    for one, two in combinations(means, 2):
        a = row(one, 1, None if aliases == "second" else league)
        b = row(two, 2, None if aliases == "first" else league)
        for pair in ([a, b], [b, a]):
            if (_distinct_subjects(pair) and not forbidden_pair(*pair)[0]) is bool(means[one] & means[two]):
                wrong.append((one, two))
    assert not wrong, (len(wrong), wrong[:10])


@pytest.mark.parametrize("league", ["nba", "nfl", "mlb", "nhl"])
def test_codes_and_full_names_need_no_league(league):
    from tools.research_loop.club_codes import CLUB_CODES
    from tools.research_loop.combo_engine import _distinct_subjects

    codes = CLUB_CODES[league]
    names = [*codes.items(), *((club, club) for club in sorted(set(codes.values())))]
    # LA can be the Chargers, and beside ANA it can be the Angels.
    unsure = {frozenset(("LA", "LAC")), frozenset(("LA", "Los Angeles Chargers")), frozenset(("LA", "ANA"))}
    for (one, club), (two, other) in combinations(names, 2):
        rows = [{"primary_entity": n, "primary_entity_type": "team"} for n in (one, two)]
        distinct = club != other and frozenset((one, two)) not in unsure
        assert _distinct_subjects(rows) is distinct and _distinct_subjects(rows[::-1]) is distinct, (one, two)


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("league, short, code, other", [
    ("NFL", "San Fran 49ers", "SFO", "LAC"), ("NFL", "Phila. Eagles", "PHI", "LAC"), ("NBA", "Okla. City Thunder", "OKC", "LAL"),
    ("NFL", "San Fran 49ers", "SF", "LAC"), ("NBA", "Philly 76ers", "PHI", "LAL"), ("NHL", "Vegas Golden Knights", "VGK", "LAK"),
])
def test_a_club_with_its_place_cut_short_does_not_face_its_own_code(db, league, short, code, other, prices, reverse):
    """The Checker's case: "San Fran 49ers" and SFO were shown as two clubs."""
    from tools.research_loop.combo_engine import semantic_shortlist

    for second in (code, other):
        path = db.with_name(f"{second}.sqlite")
        with closing(init_warehouse(path)) as conn, conn:
            conn.execute("INSERT INTO catalog_snapshots VALUES ('s','t','x',0,0,NULL)")
        rows = [(f"Will {short} reach the {league} playoffs?", short, _PLAYOFFS),
                (f"Can {second} qualify for the {league} postseason?", second, _PLAYOFFS)]
        _club_atoms(path, rows, reverse=reverse, prices=prices)
        assert bool(_pairs(path, "G1_parallel_family")) is (second == other)
        assert bool(semantic_shortlist(path)) is (second == other)


@pytest.mark.parametrize("league", ["nba", "nfl", "mlb", "nhl"])
def test_every_place_cut_short_is_still_its_club_and_no_other(league):
    """Each word of a club's place cut to four letters, with and without a stop."""
    from tools.research_loop.club_codes import CLUB_CODES, PLACE_CODES, halves
    from tools.research_loop.combo_engine import _distinct_subjects

    codes = CLUB_CODES[league]
    seen = 0
    for club in sorted(set(codes.values())):
        place, nickname = halves(club)
        cut = [w[:4] for w in place.split()]
        if not place or cut == place.split():
            continue
        for short in (f"{' '.join(cut)} {nickname}", f"{'. '.join(cut)}. {nickname}"):
            for code, theirs in codes.items():
                for alias in (league, None):
                    rows = [{"primary_entity": short, "primary_entity_type": "team", "alias_subject_id": alias},
                            {"primary_entity": code, "primary_entity_type": "team", "alias_subject_id": league}]
                    # A code that is also the club's city, as LA is the Chargers', faces neither.
                    distinct = theirs != club and place not in PLACE_CODES.get(code, ())
                    assert _distinct_subjects(rows) is distinct and _distinct_subjects(rows[::-1]) is distinct, (short, code)
                    seen += 1
    assert seen > 1000


@pytest.mark.parametrize("which", range(4))
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("team, company, distinct", [
    ("ATL", "Atlanta Labs", True), ("Atlanta Hawks", "Atlanta Labs", True), ("ATL", "Atlantis Labs", True),
    ("ATL", "ATL Labs", False),
])
def test_a_team_code_is_not_its_city_in_a_companys_name(db, team, company, distinct, which, reverse):
    """The Checker's case: ATL was read as Atlanta, and "Atlanta Labs" was dropped as the same subject."""
    from tools.research_loop.combo_engine import semantic_shortlist

    prices = ((0.32, 0.34), (0.34, 0.32), (0.62, 0.64), (0.64, 0.62))[which]
    rows = [(f"Will {team} win the league title?", team, _WINS), (f"Will {company} go public?", company, ("ipo_listing", 1))]
    _club_atoms(db, rows, reverse=reverse, prices=prices, kind=("team", "company"), domains=("sports", "tech_ai"))
    assert bool(_pairs(db, "G5a_contested_yardstick")) is distinct
    assert bool(semantic_shortlist(db)) is distinct


def _team(name, title=None, *, kind="team", alias=None):
    return {"primary_entity": name, "primary_entity_type": kind, "alias_subject_id": alias, "story_cluster_id": "c",
            "raw_title": title if title is not None else f"Will {name} reach the playoffs?"}


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("league, club, code, other", [
    ("NFL", "San Francisco 49ers", "SFO", "LAC"), ("NFL", "San Fran 49ers", "SFO", "LAC"), ("NBA", "Oklahoma City Thunder", "OKC", "LAL"),
    ("NBA", "Okla. City Thunder", "OKC", "LAL"), ("NBA", "Golden State Warriors", "GSW", "LAL"), ("NFL", "Phila. Eagles", "PHI", "LAC"),
    ("NFL", "New Orleans Saints", "NO", "NE"), ("NHL", "Los Angeles Kings", "LA", "SJ"),
    ("NBA", "Oklahoma City Thunder", "OKC Thunder", "LA Lakers"), ("NBA", "Thunder", "OKC Thunder", "GS Warriors"),
])
def test_a_code_the_frame_put_in_small_letters_is_still_its_club(db, league, club, code, other, prices, reverse):
    """The Checker's case: the title says SFO, the frame says "sfo", and the 49ers faced themselves."""
    from tools.research_loop.combo_engine import semantic_shortlist

    for second in (code, other):
        path = db.with_name(f"{second}.sqlite")
        with closing(init_warehouse(path)) as conn, conn:
            conn.execute("INSERT INTO catalog_snapshots VALUES ('s','t','x',0,0,NULL)")
        rows = [(f"Will {club} reach the {league} playoffs?", club, _PLAYOFFS),
                (f"Can {second} qualify for the {league} postseason?", second.lower(), _PLAYOFFS)]
        _club_atoms(path, rows, reverse=reverse, prices=prices)
        for stories in ("one a row", "as the atomizer groups them"):
            assert bool(_pairs(path, "G1_parallel_family")) is (second == other), stories
            assert bool(semantic_shortlist(path)) is (second == other), stories
            _assign_real_stories(path)


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("club", ["San Fran 49ers", "San Francisco 49ers"])
@pytest.mark.parametrize("code, frame, apart", [("SFO", "sfo", False), ("SFO", "SFO", False), ("LAC", "lac", True), ("LAC", "LAC", True)])
def test_a_code_in_the_title_of_a_field_is_read_for_each_of_its_options(db, club, code, frame, apart, prices, reverse):
    """The Checker's case: an option's own title is the option alone. Its code is in the field's title,

    which is the wording Tier 1 was given, and a frame may have it in small letters there too.
    """
    from tools.research_loop.combo_engine import semantic_shortlist

    field = f"How will {code} qualify for the NFL playoffs?"
    options = [f"{name} — {field}" for name in ("Division winner", "Wild card berth", "Miss the playoffs")]
    rows = [(f"Will {club} reach the NFL playoffs?", club, _PLAYOFFS), *((title, frame, _PLAYOFFS) for title in options)]
    rest = round((1 - prices[1]) / 2, 2)
    _club_atoms(db, rows, reverse=reverse, prices=(prices[0], prices[1], rest, rest), kind=("team",) * 4, domains=("sports",) * 4, option=options)
    with closing(sqlite3.connect(db)) as conn:
        binary = conn.execute("SELECT atom_id FROM market_atoms WHERE atom_kind='binary_market'").fetchone()[0]
        assert conn.execute("SELECT DISTINCT raw_title FROM market_atoms WHERE atom_kind='field_outcome_leg' ORDER BY 1").fetchall() == [
            ("Division winner",), ("Miss the playoffs",), ("Wild card berth",)]
    assert any(binary in pair for pair in _pairs(db, "G1b_cross_format")) is apart
    assert any(binary in c.atom_ids for c in semantic_shortlist(db)) is apart


@pytest.mark.parametrize("league", ["nba", "nfl", "mlb", "nhl"])
def test_every_code_in_small_letters_is_read_as_its_title_has_it(league):
    """Each code as a frame may give it, beside every name, cut-short name and code of its league.

    The answer is the one the code gets in capitals, both ways round, and a club never faces itself.
    """
    from tools.research_loop.club_codes import CLUB_CODES, halves
    from tools.research_loop.combo_engine import _distinct_subjects, _link_keys, _name, _story

    codes = CLUB_CODES[league]
    clubs = sorted(set(codes.values()))
    cut = {club: " ".join([*(w[:4] for w in halves(club)[0].split()), halves(club)[1]]) for club in clubs}
    nicknames = [halves(c)[1] for c in clubs]
    # Clubs on no list that play in the same places.
    unlisted = sorted({f"{halves(c)[0]} Foxes" for c in clubs if halves(c)[0]})
    named = [(o, league) for o in (*clubs, *cut.values(), *nicknames, *codes)]
    unnamed = [(o, None) for o in (*clubs, *nicknames, *unlisted)]
    seen = own = differ = 0
    for code, club in codes.items():
        nickname = halves(club)[1]
        assert _name(_team(code.capitalize(), f"Can {code} qualify?")) == code
        for title_has, beside in ((code, named + unnamed), (f"{code} {nickname}", named + unnamed), (f"{code} Foxes", unnamed)):
            title = f"Can {title_has} qualify for the postseason?"
            for alias in (league, None):
                said, exact = _team(title_has.lower(), title, alias=alias), _team(title_has, title, alias=alias)
                as_frame = {**said, "raw_title": None}
                assert _story(said) == _story(exact) and _link_keys(said) == _link_keys(exact), title_has
                for other, theirs in beside:
                    row = _team(other, alias=theirs)
                    want = _distinct_subjects([exact, row])
                    assert _distinct_subjects([said, row]) is want and _distinct_subjects([row, said]) is want, (title_has, other)
                    differ += _distinct_subjects([as_frame, row]) is not want
                    seen += 1
                if beside is not unnamed:
                    for mine in (club, cut[club], nickname, code):
                        assert not _distinct_subjects([said, _team(mine, alias=league)]), (title_has, mine)
                        own += 1
    # The title is what made the difference, in many pairs and not in all of them.
    assert seen > 30000 and own > 500 and seen // 20 < differ < seen


@pytest.mark.parametrize("word", ["no", "in", "or", "la", "me", "ne"])
@pytest.mark.parametrize("kind", ["team", None])
@pytest.mark.parametrize("title", ["Will there be {} strike before the NFL season?", "{} NFL strike before the season?"])
def test_a_word_its_title_writes_small_is_never_a_code(word, kind, title):
    """An ordinary word is no club, even typed as a team: its title does not have it in capitals."""
    from tools.research_loop.combo_engine import _distinct_subjects, _listed_clubs, _name

    member = _team(word, title.format(word), kind=kind, alias="nfl")
    started = _team(word, title.format(word.capitalize()), kind=kind, alias="nfl")  # "No NFL strike ..."
    for row in (member, started):
        assert _name(row) == word and not _listed_clubs(row)
        for club in ("New Orleans Saints", "Los Angeles Rams", "New England Patriots", "Indianapolis Colts"):
            pair = [row, _team(club, alias="nfl")]
            assert _distinct_subjects(pair) and _distinct_subjects(pair[::-1]), (word, club)


@pytest.mark.parametrize("kind", [
    None, "person", "politician", "actor", "company", "brand", "topic", "league", "team owner", "club executive", "film franchise", "company team",
])
def test_a_small_code_is_put_back_only_for_a_team_or_club(kind):
    """The title has the code in capitals, and the span is not a team's: nothing is changed."""
    from tools.research_loop.combo_engine import _distinct_subjects, _name, _story

    for code, club in (("NO", "New Orleans Saints"), ("LA", "Los Angeles Rams"), ("NE", "New England Patriots"),
                       ("DEN", "Denver Broncos"), ("ATL", "Atlanta Falcons"), ("SFO", "San Francisco 49ers")):
        title = f"Can {code} qualify for the NFL postseason?"
        member = _team(code.lower(), title, kind=kind, alias="nfl")
        untitled = {**member, "raw_title": None}
        assert _name(member) == code.lower() and _story(member) == _story(untitled)
        for other in (club, code, "Seattle Seahawks"):
            for pair in ([member, _team(other, alias="nfl")], [_team(other, alias="nfl"), member]):
                assert _distinct_subjects(pair) is _distinct_subjects([{**m, "raw_title": None} for m in pair]), (kind, code, other)
    for said in ("team", "sports_team", "NFL team", "club", "football club", "franchise"):
        assert _name(_team("sfo", "Can SFO qualify?", kind=said)) == "SFO"


def test_only_what_the_title_has_in_capitals_is_put_back():
    from tools.research_loop.combo_engine import _distinct_subjects, _name

    as_read = {
        ("sfo", "Can SFO qualify?"): "SFO", ("Sfo", "Can SFO qualify?"): "SFO", ("s.f.", "Can S.F. qualify?"): "S.F.",
        ("okc thunder", "Can OKC Thunder qualify?"): "OKC thunder", ("the la kings", "Will the LA Kings win?"): "the LA kings",
        ("no", "NO NFL STRIKE IN 2031?"): "NO",  # what a frame that says NO is read as today
        # The title has a name or a word, not a code.
        ("cal", "Will Cal win the Big Game?"): "cal", ("utah", "Will Utah win the title?"): "utah", ("den", "Will Den win?"): "den",
        ("sfo", "can sfo qualify?"): "sfo", ("SFO", "can sfo qualify?"): "SFO", ("sfo", "Can SFO or sfo qualify?"): "sfo",
        ("sfo", "Can Sfo or SFO qualify?"): "SFO", ("okc thunder", "Can Okc Thunder, the OKC THUNDER, qualify?"): "OKC thunder",
        # Not a whole word of the title, or not in it.
        ("sfo", "Can SFOX qualify?"): "sfo", ("sfo", "Can XSFO qualify?"): "sfo", ("sfo", "Can the 49ers qualify?"): "sfo",
        ("sfo", ""): "sfo", ("", "Can SFO qualify?"): "", ("npf", "Can NPF qualify?"): "npf",
        ("golden state warriors", "Will the Golden State Warriors win?"): "golden state warriors",
    }
    assert {key: _name(_team(*key)) for key in as_read} == as_read
    assert _name({"primary_entity": "sfo", "primary_entity_type": "team"}) == "sfo"
    # A field's option: the wording Tier 1 was given has the field's title, and its own title has not.
    option = {"primary_entity": "sfo", "primary_entity_type": "team", "raw_title": "Division winner"}
    assert _name({**option, "canonical_proposition": "Division winner — How will SFO qualify?"}) == "SFO"
    assert _name({**option, "canonical_proposition": "Division winner — How will sfo qualify?"}) == "sfo"
    assert _name({**option, "raw_title": "SFO", "canonical_proposition": "SFO — Which club will sfo be?"}) == "sfo"
    assert _name({**option, "raw_title": "SFO", "canonical_proposition": ""}) == "SFO"
    # "Cal" and "the Bears" may be one college. A code is a pro club's, and the title has no code here.
    pair = [_team("cal", "Will Cal win the Big Game?"), _team("Bears", "Will the Bears win the Big Game?")]
    assert not _distinct_subjects(pair) and not _distinct_subjects(pair[::-1])


@pytest.mark.parametrize("which", range(4))
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("kinds, domains, frame, rows, distinct", [
    (("team", "actor"), ("sports", "entertainment"), "G5a_contested_yardstick",
     [("Will DEN win the NBA title?", "den", _WINS), ("Will Denzel Stone win an Oscar?", "Denzel Stone", ("award_win", 1))], True),
    (("team", "actor"), ("sports", "entertainment"), "G5a_contested_yardstick",
     [("Will DEN win the NBA title?", "den", _WINS), ("Will Denzel Stone win an Oscar?", "denzel stone", ("award_win", 1))], True),
    (("team", "company"), ("sports", "tech_ai"), "G5a_contested_yardstick",
     [("Will ATL win the league title?", "atl", _WINS), ("Will Atlanta Labs go public?", "Atlanta Labs", ("ipo_listing", 1))], True),
    (("team", "company"), ("sports", "tech_ai"), "G5a_contested_yardstick",
     [("Will ATL win the league title?", "atl", _WINS), ("Will Atlanta Labs go public?", "atlanta labs", ("ipo_listing", 1))], True),
    (("team", "company"), ("sports", "tech_ai"), "G5a_contested_yardstick",
     [("Will ATL win the league title?", "atl", _WINS), ("Will ATL Labs go public?", "atl labs", ("ipo_listing", 1))], False),
    (("person", "person"), ("politics", "culture"), "G5a_contested_yardstick",
     [("Will North Pell senator Tessa J. Brooks launch a presidential campaign?", "tessa j. brooks", ("presidential_campaign_launch", 1)),
      ("Will Tarn City mayor Milo Brooks publish a memoir?", "milo brooks", ("book_release", 1))], True),
    (("person", "person"), ("politics", "politics"), "G1_parallel_family",
     [("Will North Pell senator Tessa J. Brooks launch a presidential campaign?", "tessa j. brooks", ("presidential_campaign_launch", 1)),
      ("Will Tarn City mayor Milo Brooks announce a run for president?", "milo brooks", ("presidential_campaign_launch", 1))], True),
])
def test_small_letters_change_nothing_for_a_person_or_a_company(db, kinds, domains, frame, rows, distinct, which, reverse):
    """The earlier Checker cases, with the frames in small letters: DEN and an actor, ATL and a company, two people."""
    from tools.research_loop.combo_engine import semantic_shortlist

    near = ((0.32, 0.34), (0.34, 0.32), (0.62, 0.64), (0.64, 0.62))
    prices = (near if frame.startswith("G5a") else _PRICES)[which]
    _club_atoms(db, rows, reverse=reverse, prices=prices, kind=kinds, domains=domains)
    assert bool(_pairs(db, frame)) is distinct
    assert bool(semantic_shortlist(db)) is distinct


@pytest.mark.parametrize("league, distinct", [("nba", True), (None, False)])
def test_a_code_in_a_title_that_names_its_league_is_only_that_leagues_club(league, distinct):
    """CHI in an NBA title is the Bulls. With no league it may be Chile, or a club on no list."""
    from tools.research_loop.combo_engine import _distinct_subjects

    for other in ("Chile", "Chicago Eagles"):
        rows = [{"primary_entity": "CHI", "primary_entity_type": "team", "alias_subject_id": league},
                {"primary_entity": other, "primary_entity_type": "team"}]
        assert _distinct_subjects(rows) is distinct and _distinct_subjects(rows[::-1]) is distinct


def test_the_code_list_agrees_with_the_shirts():
    from app.utils.kit_v1_set_builder import _SHORT_CODES
    from tools.research_loop.club_codes import CLUB_CODES, PLACE_CODES, code_of
    from tools.research_loop.combo_engine import _clubs_meant

    listed = {(name, code) for table in CLUB_CODES.values() for code, name in table.items()}
    assert {(n, c) for n, c in _SHORT_CODES.items()} <= listed
    assert code_of("P.H.X.") == "PHX" and not code_of("phx") and not code_of("NPF")
    assert PLACE_CODES["LA"] == {"Los Angeles"} and not {"LAD", "CHC", "NYK", "SJS"} & set(PLACE_CODES)
    meant = {
        ("PHX", "nba"): {"Phoenix Suns"}, ("CHI", "mlb"): {"Chicago Cubs", "Chicago White Sox"},
        ("CAR", "nfl"): {"Carolina Panthers"}, ("Kings", ""): {"Sacramento Kings", "Los Angeles Kings"},
        ("Hawks", "nhl"): {"Chicago Blackhawks"}, ("the Sox", "mlb"): {"Boston Red Sox", "Chicago White Sox"},
        ("Oakland A's", "mlb"): {"Athletics"}, ("St Louis Rams", "nfl"): {"Los Angeles Rams"}, ("L.A. Rams", ""): {"Los Angeles Rams"},
        ("Philly", "nfl"): {"Philadelphia Eagles"}, ("Chicago Eagles", "nfl"): set(), ("LA Galaxy", ""): set(), ("", ""): set(),
    }
    assert {key: set(_clubs_meant(*key)) for key in meant} == meant


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("which", range(4))
@pytest.mark.parametrize("kind,domains,frame,rows,distinct", [
    ("team", ("sports", "sports"), "G1_parallel_family",
     [("Will the Los Angeles Dodgers win their division?", "Los Angeles Dodgers", _WINS), ("Will LA win the NL West?", "LA", _WINS)], False),
    ("team", ("sports", "sports"), "G1_parallel_family",
     [("Will the Los Angeles Dodgers win their division?", "Los Angeles Dodgers", _WINS), ("Will SD win the NL West?", "SD", _WINS)], True),
    *[("team", ("sports", "sports"), "G1_parallel_family",
       [(f"Will {code} reach the MLB playoffs?", code, _PLAYOFFS), (f"Can {other} qualify for the MLB postseason?", other, _PLAYOFFS)], apart)
      for code, other, apart in [("ATH", "SF", True), ("OAK", "SF", True), ("SAC", "SF", True), ("ATH", "OAK", False), ("SF", "SFG", False)]],
    *[("team", ("sports", "sports"), "G1_parallel_family",
       [("Will the LA Chargers win their division?", "LA Chargers", _WINS), (f"Will {other} win the AFC West?", other, _WINS)], apart)
      for other, apart in [("LV", True), ("LV Raiders", True), ("LAC", False)]],
    *[(("team", kind), ("sports", "entertainment"), "G5a_contested_yardstick",
       [("Will DEN win the NBA title?", "DEN", _WINS), (f"Will {actor} win an Oscar?", actor, ("award_win", 1))], True)
      for actor, kind in [("Denzel Stone", "actor"), ("Ken Stone", "actor"), ("Denzel Stone", None)]],
    ("company", ("tech_ai", "tech_ai"), "G1_parallel_family",
     [("Will software company AZ go public?", "AZ", ("ipo_listing", 1)), ("Will AZ Systems complete an IPO?", "AZ Systems", ("ipo_listing", 1))], False),
    ("company", ("tech_ai", "tech_ai"), "G1_parallel_family",
     [("Will software company AZ go public?", "AZ", ("ipo_listing", 1)), ("Will Tarn Systems complete an IPO?", "Tarn Systems", ("ipo_listing", 1))], True),
    ("company", ("tech_ai", "economy"), "G5a_contested_yardstick",
     [("Will software company AZ go public?", "AZ", ("ipo_listing", 1)), ("Will AZ Systems buy a smaller company?", "AZ Systems", ("company_acquisition", 1))], False),
    ("company", ("tech_ai", "economy"), "G5a_contested_yardstick",
     [("Will software company AZ go public?", "AZ", ("ipo_listing", 1)), ("Will Tarn Systems buy a smaller company?", "Tarn Systems", ("company_acquisition", 1))], True),
])
def test_a_code_may_be_the_place_and_is_never_a_companys_club(db, kind, domains, frame, rows, distinct, which, reverse):
    """The Checker's two cases, each beside a control that differs only in who the other side is."""
    from tools.research_loop.combo_engine import semantic_shortlist

    near = ((0.32, 0.34), (0.34, 0.32), (0.62, 0.64), (0.64, 0.62))
    prices = (near if frame.startswith("G5a") else _PRICES)[which]
    _club_atoms(db, rows, reverse=reverse, prices=prices, kind=kind, domains=domains)
    assert bool(_pairs(db, frame)) is distinct
    assert bool(semantic_shortlist(db)) is distinct


def test_a_place_code_with_no_league_faces_no_club_of_that_place():
    """Whichever league's list has the code: CHI is on three lists and the Cubs are on the fourth."""
    from tools.research_loop.club_codes import CLUB_CODES, PLACE_CODES, homes
    from tools.research_loop.combo_engine import _distinct_subjects

    clubs = sorted({club for table in CLUB_CODES.values() for club in table.values()})
    seen = 0
    for code, places in PLACE_CODES.items():
        for club in clubs:
            if places & {homes(club)[0]}:
                pair = [{"primary_entity": n, "primary_entity_type": "team"} for n in (code, club)]
                assert not _distinct_subjects(pair) and not _distinct_subjects(pair[::-1]), (code, club)
                seen += 1
    assert seen > 150


@pytest.mark.parametrize("prices", [(0.32, 0.34), (0.34, 0.32), (0.62, 0.64), (0.64, 0.62)])
@pytest.mark.parametrize("middle", ["J. ", ""])
@pytest.mark.parametrize("frame, second", [
    ("G1_parallel_family", ("Will Tarn City mayor Milo Brooks announce a run for president?", "presidential_campaign_launch", "politics")),
    ("G5a_contested_yardstick", ("Will Tarn City mayor Milo Brooks publish a memoir?", "book_release", "culture")),
])
def test_a_middle_initial_is_not_a_place_code(db, prices, middle, frame, second):
    """The Checker's case: two people with one surname were read as a club and its code."""
    from tools.research_loop.combo_engine import semantic_shortlist

    first = (f"Will North Pell senator Tessa {middle}Brooks launch a presidential campaign?", "presidential_campaign_launch", "politics")
    for (title, pred, domain), name, p in ((first, f"Tessa {middle}Brooks", prices[0]), (second, "Milo Brooks", prices[1])):
        key = atom(db, title, name, pred=pred, domain=domain, p=p)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE atom_semantics SET primary_entity_type='person', polarity=1 WHERE atom_id=?", (key,))
    assert _pairs(db, frame) == [{"0", "1"}] and semantic_shortlist(db)


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("full, short", [("Athletics", "A's"), ("Mariners", "M's"), ("Orioles", "O's"), ("Diamondbacks", "D-backs")])
def test_a_bare_short_name_in_another_story_is_the_same_club(db, tmp_path, full, short, reverse, prices):
    """The Checker's case: the second title names no league, so the two are in two stories."""
    from tools.research_loop.combo_engine import semantic_shortlist

    def rows(second):
        return [(f"Will the New Pell {full} reach the MLB playoffs?", f"New Pell {full}", _PLAYOFFS),
                (f"Can the {second} qualify for baseball's postseason?", second, _PLAYOFFS)]

    stories = _atomize(tmp_path, [r[0] for r in rows(short)])
    assert [s[0] for s in stories] == ["mlb", None] and stories[0][1] != stories[1][1]
    _club_atoms(db, rows(short), reverse=reverse, prices=prices)
    assert not _pairs(db, "G1_parallel_family") and not semantic_shortlist(db)
    other = db.with_name("other.sqlite")
    with closing(init_warehouse(other)) as conn, conn:
        conn.execute("INSERT INTO catalog_snapshots VALUES ('s','t','x',0,0,NULL)")
    _club_atoms(other, rows("Valley Owls"), reverse=reverse, prices=prices)
    assert _pairs(other, "G1_parallel_family") == [{"0", "1"}] and semantic_shortlist(other)


@pytest.mark.parametrize("league", ["NFL", "NBA", "MLB", "NHL"])
def test_two_clubs_reach_the_shortlist_from_the_real_story(db, league):
    from tools.research_loop.combo_engine import semantic_shortlist

    _club_atoms(db, [(f"Will the {c} win the {league} {s} division?", c, _WINS) for c, s in zip(_CLUBS, ("East", "West"))])
    _assign_real_stories(db)
    assert [set(c.atom_ids) for c in semantic_shortlist(db) if c.generator == "G1_parallel_family"] == [{"0", "1"}]


@pytest.mark.parametrize(
    ("one", "two", "same"),
    [
        ("Pell Owls", "Tarn Foxes", False),
        ("Pell Red Sox", "Tarn White Sox", False),
        ("Pell Red Sox", "Tarn Reds", False),
        ("Pell Sox", "Tarn White Sox", True),  # either club
        ("New Pell Sox", "Tarn White Sox", True),
        ("Pell Vikings", "Tarn Vikes", True),
        ("Pell Red Sox", "Tarn Red Sox", True),
        ("Pell Foxes", "The Pell Foxes", True),
        ("Pell", "Tarn Foxes", True),  # only a place
        ("New Pell", "Foxes", True),  # a place and a nickname may be one club
        ("NP Foxes", "New Pell", True),
        ("N.P. Foxes", "New Pell", True),
        ("New Pell", "Pell Foxes", True),
        ("Cedar Falls", "Tarn Foxes", True),  # a place that ends like a nickname
        ("Pell Heat", "Tarn Magic", False),
        ("Pell A's", "Tarn Owls", False),
        ("Athletics", "Tarn Owls", False),  # one word is that club's whole name
        ("the A's", "Tarn Owls", False),
        ("New York", "Knicks", True),
        ("LA", "Clippers", True),
        ("LA", "Lakers", True),
        ("LA", "Knicks", False),
        ("Athletics", "Tarn Athletics", True),
        ("Pell A\u2019s", "Tarn Athletics", True),
        ("New Pell Diamondbacks", "Tarn D-backs", True),
        ("Pell Nets", "Tarn Hornets", False),
        ("Pell Canucks", "Tarn Nucks", True),
        ("Pell Bolts", "Tarn Foxes", True),  # slang that names more than one club
        ("NP Foxes", "Tarn Owls", True),  # initials are not a full name
        ("New Pell", "New Pell Foxes", True),
        ("Tarn Foxes", "foxes", True),
        ("Pell Foxes", "Tarn Fox", True),
        ("Unknown", "Tarn Foxes", True),
    ],
)
def test_only_two_full_names_split_a_leagues_story(one, two, same):
    from tools.research_loop.combo_engine import forbidden_pair

    league = "mlb" if one in ("Athletics", "the A's") else "nba"
    a, b = ({"atom_id": n, "primary_entity": p, "alias_subject_id": league, "story_cluster_id": "c"}
            for n, p in enumerate((one, two), 1))
    assert forbidden_pair(a, b)[0] is same and forbidden_pair(b, a)[0] is same


def test_a_nickname_links_inside_one_league_and_never_without_one(db):
    from tools.research_loop.combo_engine import _link_keys

    def keys(alias, kind="team"):
        return _link_keys({"primary_entity": "Comets", "alias_subject_id": alias, "primary_entity_type": kind})

    assert keys("nba") & keys("nba")
    assert not _link_keys({"primary_entity": "the Giants", "alias_subject_id": None})
    assert not keys("nba") & keys("nhl") and not keys("nba") & keys(None) and not keys(None)
    def place(alias, kind="team"):
        return _link_keys({"primary_entity": "New Pell", "alias_subject_id": alias, "primary_entity_type": kind})

    assert place("nba") & place("nba") and not place("nba") & place("nhl") and not place(None)
    assert not place("ent_new_pell") and place("ent_new_pell", "city")
    listed = {"primary_entity": "Real Madrid", "alias_subject_id": "real_madrid", "primary_entity_type": "team"}
    assert _link_keys(listed)
    # A person in a league's title is that person anywhere. So is a club by its full name.
    assert place("nba", "person") & place(None, "person")
    full = [{"primary_entity": "New Pell Foxes", "alias_subject_id": x, "primary_entity_type": "team"} for x in ("nba", None)]
    assert _link_keys(full[0]) & _link_keys(full[1])
    assert not keys("ent_river_cup") & keys("ent_cedar_cup")
    # A company's alias is often its topic. One word is its whole name.
    assert keys(None, "company") & keys("artificial_intelligence", "company")
    assert keys("nba", None) and not keys("nba", None) & keys("nhl", None)


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("league", ["NFL", "NBA", "MLB", "NHL"])
def test_league_alias_is_not_a_shared_subject(db, league, reverse, prices):
    rows = [
        (f"Will the {_CLUBS[0]} reach the {league} playoffs?", _CLUBS[0], _PLAYOFFS),
        (f"Will the {_CLUBS[1]} change {league} coaches?", _CLUBS[1], _COACH),
    ]
    assert _club_atoms(db, rows, reverse=reverse, prices=prices) == {league.lower()}
    assert not _pairs(db, "G2_persona_crossroads")


@pytest.mark.parametrize("prices", _PRICES)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("league", ["NFL", "NBA", "MLB", "NHL", "league"])
def test_one_club_still_faces_two_outcomes(db, league, reverse, prices):
    club = _CLUBS[0]
    rows = [
        (f"Will the {club} reach the {league} playoffs this season?", club, _PLAYOFFS),
        (f"Will the {club} change {league} head coaches early?", club, _COACH),
    ]
    _club_atoms(db, rows, reverse=reverse, prices=prices)
    assert _pairs(db, "G2_persona_crossroads") == [{"0", "1"}]


@pytest.mark.parametrize(
    ("alias", "clubs", "ending"),
    [
        ("buffalo_bills", _CLUBS, "{} the cup by beating the Buffalo Bills"),
        ("philadelphia", ("Philadelphia Lanterns", "Philadelphia Otters"), "{} the cup"),
        ("philadelphia", _CLUBS, "{} the cup in Philadelphia"),
        ("united_states", _CLUBS, "{} the cup in the United States"),
        ("united_states", ("United States Rowers", "United States Divers"), "{} the cup"),
        ("artificial_intelligence", _CLUBS, "{} the cup using AI"),
        # One-word nicknames are shared by unrelated clubs.
        ("philadelphia_eagles", ("Maple Harbor Eagles", "Valley Eagles"), "{} the cup"),
        ("oklahoma_city_thunder", ("Oklahoma City Otters", "Oklahoma City Foxes"), "{} the cup"),
    ],
    ids=["opponent", "city", "venue", "country", "national", "topic", "nickname", "long-city"],
)
def test_alias_naming_something_else_is_no_identity(db, alias, clubs, ending):
    wins = [(f"Will the {c} {ending.format('win')}?", c, _WINS) for c in clubs]
    assert _club_atoms(db, wins) == {alias}
    assert _pairs(db, "G1_parallel_family") == [{"0", "1"}]
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE atom_semantics SET predicate_family='ceo_or_coach_exit',polarity=-1 "
            "WHERE atom_id='1'"
        )
    assert not _pairs(db, "G2_persona_crossroads")


@pytest.mark.parametrize(
    ("left", "right", "linked"),
    [
        (("Man Utd", "manchester_united"), ("Manchester United", None), True),
        (("Paris Saint-Germain", "paris_saint_germain"), ("PSG", "paris_saint_germain"), False),
        (("U.S.", "united_states"), ("United States", "united_states"), True),
        (("Fed", "federal_reserve"), ("Federal Reserve", "federal_reserve"), False),
        # Shortened or extended names keep excluding but never prove a link.
        (("Lakers", "los_angeles_lakers"), ("Los Angeles Lakers", None), False),
        (("Donald J. Trump", "donald_trump"), ("Donald Trump", None), False),
        (("Real Madrid CF", "real_madrid"), ("Real Madrid", None), False),
        (("North", "ent_will_north_port"), ("North Port", None), False),
        (("LC", "opaque"), ("Lark Company", "opaque"), False),
    ],
)
def test_own_nickname_is_still_the_same_subject(left, right, linked):
    from tools.research_loop.combo_engine import (
        _distinct_subjects,
        _link_keys,
        _subject,
        subject_tokens,
    )

    a, b = ({"primary_entity": p, "alias_subject_id": x} for p, x in (left, right))
    assert not _distinct_subjects([a, b])
    assert bool(_link_keys(a) & _link_keys(b)) == linked
    # Price runs and the offline pool compare this single key.
    assert all(_subject(m) in subject_tokens(m) for m in (a, b))


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (("SWIFT", "taylor_swift"), ("Taylor Swift", "taylor_swift")),
        (("Chiefs", "kansas_city_chiefs"), ("Kansas City Chiefs", "kansas_city_chiefs")),
        (("Oklahoma City", "oklahoma_city_thunder"), ("Oklahoma City Thunder", "oklahoma_city_thunder")),
        (("N/A", None), ("N/A", None)),
        (("null", "nfl"), ("null", "nfl")),
        (("various", None), ("Various", None)),
        (("Giants", None), ("Giants", None)),
        (("C++", None), ("C#", None)),
        (("$TARN", None), ("Tarn", None)),
        (("Wei\u00df", None), ("Weiss", None)),
        (("company", None), ("Company", None)),
        (("President", None), ("president", None)),
        (("Chiefs", "kansas_city_chiefs"), ("Chiefs", "kansas_city_chiefs")),
        (("C", None), ("C", None)),
        (("Tarn+", None), ("Tarn", None)),
    ],
)
def test_a_name_two_subjects_carry_never_links_them(left, right):
    from tools.research_loop.combo_engine import _link_keys

    a, b = ({"primary_entity": p, "alias_subject_id": x} for p, x in (left, right))
    assert not _link_keys(a) & _link_keys(b)


@pytest.mark.parametrize(
    ("left", "right", "distinct"),
    [
        ("Mavericks", "Dallas Mavericks", False),
        ("Pell Oilers", "Oilers", False),
        ("Tarn", "Ada Tarn", False),
        ("Mavs", "Dallas Mavericks", False),
        ("NP Wolves", "New Pell Timberwolves", False),
        ("N.P. Mavs", "New Pell Mavericks", False),
        ("Pell Wolves", "New Pell Timberwolves", False),
        ("Pell Nucks", "New Pell Canucks", False),
        ("NP Wolves", "Tarn Valley Timberwolves", False),  # a code cannot say which place
        ("NP Wolves", "Tarn Valley Owls", True),
        ("A's", "New Pell Athletics", False),
        ("the M's", "New Pell Mariners", False),
        ("O's", "New Pell Orioles", False),
        ("D-backs", "New Pell Diamondbacks", False),
        ("Nucks", "New Pell Canucks", False),
        ("Bolts", "New Pell Lightning", False),
        ("Bolts", "New Pell Owls", True),
        ("Sox", "New Pell Red Sox", False),
        ("A's", "Valley Owls", True),
        ("Maple Harbor Eagles", "Valley Eagles", True),
        ("Sixers", "Philadelphia 76ers", False),
        ("Steph Tarn", "Stephen Tarn", False),
        ("St. Mary Foxes", "Saint Mary Foxes", False),
        ("Ft Pell Owls", "Fort Pell Owls", False),
        ("José Tarn", "Jose Tarn", False),
        ("Maple Harbor Falcons", "Valley Owls", True),
        ("Maple Harbor Falcons", "Maple Harbor Owls", True),
        ("Studio 7 Block 7", "Studio 7 Block 0", True),
        ("Unknown", "Dallas Mavericks", True),
    ],
)
@pytest.mark.parametrize("league", ["nfl", "nba", None])
def test_a_short_form_is_not_a_second_contender(left, right, distinct, league):
    from tools.research_loop.combo_engine import _distinct_subjects

    rows = [{"primary_entity": name, "alias_subject_id": league} for name in (left, right)]
    if left == "Unknown" and league:
        distinct = True
    assert _distinct_subjects(rows) is distinct
    assert _distinct_subjects(rows[::-1]) is distinct


def test_fallback_phrase_excludes_but_never_links(db):
    """A capitalized city or cup may be a nickname: lose the card, never claim a link."""
    clubs = ("Dynamo Maple Harbor", "Sporting Maple Harbor")
    rows = [
        (f"Playing in Maple Harbor, will {club} {end}?", club, slot)
        for club, end, slot in zip(
            clubs, ("reach the playoffs", "change coaches"), (_PLAYOFFS, _COACH)
        )
    ]
    assert _club_atoms(db, rows) == {"ent_maple_harbor"}
    assert not _pairs(db, "G2_persona_crossroads")
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE atom_semantics SET predicate_family='launch',polarity=1")
    assert not _pairs(db, "G1_parallel_family")


@pytest.mark.parametrize("primary", [None, "", "unknown", "Unknown", "other", "none"])
@pytest.mark.parametrize("alias", ["nfl", "artificial_intelligence", "buffalo_bills"])
def test_missing_primary_excludes_but_never_links(db, primary, alias):
    from tools.research_loop.combo_engine import (
        _distinct_subjects,
        _frame_match,
        _legacy_candidates,
    )

    atom(db, "Falcons win an Oscar", "x", pred="award_win", secondary="Lark")
    atom(db, "Owls win a Golden Globe", "y", pred="award_win", secondary="Dawn", p=0.4)
    atom(db, "Owls change coaches", "z", pred="exit", domain="sports", p=0.45)
    with closing(init_warehouse(db)) as conn:
        members = _load_valid_atoms(conn, require_semantics=True)
    for m in members:
        m.update(primary_entity=primary, alias_subject_id=alias)
    assert not _distinct_subjects(members[:2])
    assert not _frame_match("G1b_multi_honor", members[:2])
    assert not _frame_match("G2_persona_crossroads", members[1:])
    for m in members:
        m["model_version"] = "legacy"
    cards = _legacy_candidates(members, {m["atom_id"]: m for m in members}, None, None)
    assert not [c for c in cards if c.generator in ("G1b_multi_honor", "G2_persona_crossroads")]


@pytest.mark.parametrize("league", ["NFL", "NBA", "MLB", "NHL"])
def test_legacy_generators_use_the_same_identity(db, league):
    clubs = (*_CLUBS, "River Foxes")
    rows = [(f"Will the {c} win the {league} cup?", c, _WINS) for c in clubs]
    assert _club_atoms(db, rows) == {league.lower()}

    def legacy(generator):
        cards = generate_and_rank_combinations(db, require_semantics=False)
        return [set(c.atom_ids) for c in cards if c.generator == generator]

    assert legacy("G1_parallel_family") == [{"0", "1", "2"}]
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE atom_semantics SET predicate_family='ceo_or_coach_exit',polarity=-1 "
            "WHERE atom_id='1'"
        )
    assert not legacy("G2_persona_crossroads")
    # Two spellings of one club are one subject on this path too.
    with closing(sqlite3.connect(db)) as conn, conn:
        for key, title, name in (
            ("0", "Man Utd wins the cup", "Man Utd"),
            ("1", "Manchester United changes coaches", "Manchester United"),
        ):
            conn.execute(
                "UPDATE market_atoms SET raw_title=?,canonical_proposition=?,"
                "alias_subject_id='manchester_united' WHERE atom_id=?",
                (title, title, key),
            )
            conn.execute(
                "UPDATE atom_semantics SET primary_entity=? WHERE atom_id=?", (name, key)
            )
    assert legacy("G2_persona_crossroads") == [{"0", "1"}]


def test_exposure_cap_counts_clubs_not_their_league():
    from tools.research_loop.combo_engine import _dense_conflicts, _retain_parallel

    names = ("Falcons", "Owls", "Foxes", "Otters")
    a, b, c, d = ({"primary_entity": n, "alias_subject_id": "nfl"} for n in names)
    pool = {("a", "b"): (3, 1, [a, b]), ("b", "a"): (2, 1, [b, a]), ("c", "d"): (1, 1, [c, d])}
    assert list(_retain_parallel(pool, 2)) == [("a", "b"), ("c", "d")]
    assert not set(_dense_conflicts(a)) & set(_dense_conflicts(b))


def test_every_atomizer_spelling_names_its_own_alias():
    """Guards the plain-alternatives reading of the atomizer's alias table."""
    import re

    from tools.research_loop.atomize import _ALIAS_PATTERNS
    from tools.research_loop.combo_engine import (
        _alias_role,
        _is_ambiguous,
        _link_keys,
        _subject_name,
    )

    for pattern, canon in _ALIAS_PATTERNS:
        body = re.fullmatch(r"\\b\(\?:([a-z0-9 |-]+)\)\\b", pattern.pattern.replace("\\.", ""))
        assert body, f"{canon} is no longer a plain list of spellings"
        for name in (canon.replace("_", " "), *body[1].split("|")):
            member = {"primary_entity": name, "alias_subject_id": canon}
            # A bare city or a nickname two leagues use excludes. It never links.
            shared = _is_ambiguous(name, _subject_name(canon))
            assert _alias_role(member) == ("clue" if shared else "same")
            assert (_subject_name(canon) in _link_keys(member)) is not (
                shared and _subject_name(name) != _subject_name(canon)
            )
        assert _alias_role({"primary_entity": "Valley Owls", "alias_subject_id": canon}) is None
