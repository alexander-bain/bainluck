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


# A league is where a club plays. It is never who the club is.


def _league_labels():
    """League spellings for titles, with no real name written in this file.

    The atomizer's own table supplies the abbreviations it turns into one
    alias for every club that plays there.
    """
    from tools.research_loop.atomize import _ALIAS_PATTERNS

    return [c.upper() for pat, c in _ALIAS_PATTERNS if pat.pattern == rf"\b(?:{c})\b"]


LEAGUES = _league_labels()
# An invented league. The atomizer has no entry for it and makes an alias from
# the phrase, exactly as it would from a club's own two-word name.
PHRASE = "Cobalt League"
ORDERS = [False, True]
PRICES = [(0.32, 0.40), (0.40, 0.32), (0.60, 0.68), (0.68, 0.60)]
CLUBS = "Quillhaven", "Marrowby", "Fernside", "Oxmoor", "Tarnwick", "Bexley", "Dunmere"
PARALLEL = [
    ("Will {a} win the {league} east title?", {"pred": "championship_winner"}),
    ("Will {b} win the {league} west title?", {"pred": "championship_winner"}),
]
CROSSROADS = [
    ("Will {a} reach the {league} playoffs?", {"pred": "playoff_qualification"}),
    (
        "Will the {b} coach leave before the {league} season ends?",
        {"pred": "ceo_or_coach_exit", "polarity": -1},
    ),
]


def market(db, title, name, *, pred, p, polarity=1, kind="team", body=None):
    """Store one market as the pipeline does.

    The alias comes from the title, or for a leg from its parent. The frame
    keeps only what the title states.
    """
    from tools.research_loop.atomize import _make_alias_subject_id
    from tools.research_loop.gemini_adapter import _ground_frame

    frame = _ground_frame(
        title,
        {
            "index": 0,
            "primary_entity": name,
            "primary_entity_type": kind,
            "secondary_entity": body,
            "geo_anchor": None,
            "geo_state": None,
            "life_domain": "sports",
            "predicate_family": pred,
            "polarity": polarity,
            "salient_number": None,
            "salient_unit": None,
        },
    )
    assert (frame["primary_entity"], frame["secondary_entity"]) == (name, body)
    leg, _, parent = title.partition(" — ")
    alias = _make_alias_subject_id(leg) or _make_alias_subject_id(parent)
    key = atom(
        db,
        title,
        name,
        pred=pred,
        domain="sports",
        p=p,
        secondary=body,
        kind="field_outcome_leg" if parent else "binary_market",
    )
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id=? WHERE atom_id=?", (alias, key)
        )
        conn.execute(
            "UPDATE atom_semantics SET primary_entity_type=?,polarity=? WHERE atom_id=?",
            (kind, polarity, key),
        )
    return key


def pair(db, rows, written, names, *, league=None, prices=PRICES[0], flipped=False):
    """Two markets in either input order.

    ``written`` is how each title spells its subject. ``names`` is what each
    frame calls it.
    """
    ids = {}
    for i in (1, 0) if flipped else (0, 1):
        title, frame = rows[i]
        title = title.format(a=written[0], b=written[1], league=league or "")
        ids[i] = market(db, " ".join(title.split()), names[i], p=prices[i], **frame)
    return ids[0], ids[1]


def league_pair(db, rows, league, *, a="Quillhaven", b="Marrowby", prices, flipped):
    """Two named subjects. ``None`` removes only the league word."""
    ids = pair(db, rows, (a, b), (a, b), league=league, prices=prices, flipped=flipped)
    with closing(sqlite3.connect(db)) as conn:
        found = {
            x for (x,) in conn.execute("SELECT alias_subject_id FROM market_atoms")
        }
    # Both rows carry the alias of their league, and none without a league.
    assert len(found) == 1 and (found == {None}) == (league is None)
    return ids


def pool(db):
    with closing(init_warehouse(db)) as conn:
        return _load_valid_atoms(conn, require_semantics=True)


@pytest.mark.parametrize("league", [*LEAGUES, None])
@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize("prices", PRICES)
def test_league_alias_keeps_rival_clubs_in_one_parallel_lineup(
    db, league, flipped, prices
):
    x, y = league_pair(db, PARALLEL, league, prices=prices, flipped=flipped)
    [card] = generate_and_rank_combinations(db)
    assert card.generator == "G1_parallel_family" and set(card.atom_ids) == {x, y}


@pytest.mark.parametrize("league", [*LEAGUES, PHRASE, None])
@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize("prices", PRICES)
def test_league_alias_never_makes_two_clubs_one_subject(db, league, flipped, prices):
    league_pair(db, CROSSROADS, league, prices=prices, flipped=flipped)
    assert len(pool(db)) == 2
    generators = {card.generator for card in generate_and_rank_combinations(db)}
    assert not generators & {"G2_persona_crossroads", "G1b_multi_honor"}


@pytest.mark.parametrize("league", [*LEAGUES, PHRASE, None])
@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize("prices", PRICES)
def test_one_club_keeps_its_own_crossroads_inside_a_league(db, league, flipped, prices):
    x, y = league_pair(
        db, CROSSROADS, league, b="Quillhaven", prices=prices, flipped=flipped
    )
    [card] = generate_and_rank_combinations(db)
    assert card.generator == "G2_persona_crossroads" and set(card.atom_ids) == {x, y}


@pytest.mark.parametrize("leagues", [LEAGUES[:2], LEAGUES[1:3], (PHRASE, "Slate League")])
@pytest.mark.parametrize("name", ["Lanterns", "Harriers", "Wrens"])
@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize("prices", PRICES)
def test_one_nickname_in_two_leagues_is_not_one_club(db, leagues, name, flipped, prices):
    """Two sports can each have a team called the Harriers."""
    rows = [(t.replace("{league}", lg), f) for (t, f), lg in zip(CROSSROADS, leagues)]
    pair(db, rows, (name, name), (name, name), prices=prices, flipped=flipped)
    assert len(pool(db)) == 2
    generators = {card.generator for card in generate_and_rank_combinations(db)}
    assert not generators & {"G2_persona_crossroads", "G1b_multi_honor"}


def test_a_full_club_name_still_joins_across_two_leagues(db):
    rows = [(t.replace("{league}", lg), f) for (t, f), lg in zip(CROSSROADS, LEAGUES)]
    name = "Marrowby Harriers"
    pair(db, rows, (name, name), (name, name))
    generators = {card.generator for card in generate_and_rank_combinations(db)}
    assert "G2_persona_crossroads" in generators


@pytest.mark.parametrize("league", [*LEAGUES, None])
def test_league_alias_inherited_by_legs_keeps_rival_clubs_parallel(db, league):
    rows = [
        ("{a} — Which club wins the {league} east title?", PARALLEL[0][1]),
        ("{b} — Which club wins the {league} west title?", PARALLEL[1][1]),
    ]
    x, y = league_pair(db, rows, league, prices=PRICES[0], flipped=False)
    [card] = generate_and_rank_combinations(db)
    assert card.generator == "G1_parallel_family" and set(card.atom_ids) == {x, y}


@pytest.mark.parametrize(
    "written,names",
    [
        # Punctuation only.
        (("Quill Haven", "Quill-Haven"), ("Quill Haven", "Quill-Haven")),
        # A short name inside the full name that gave both rows their alias.
        (("Quillhaven Otters", "Quillhaven Otters"), ("Quillhaven Otters", "Otters")),
        # Town in one row, nickname in the other. The alias equals neither.
        (("Quillhaven Otters", "Quillhaven Otters"), ("Quillhaven", "Otters")),
    ],
)
@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize("relation", ["crossroads", "parallel"])
def test_one_club_under_two_spellings_stays_one_subject(
    db, written, names, flipped, relation
):
    rows = CROSSROADS if relation == "crossroads" else PARALLEL
    ids = pair(db, rows, written, names, flipped=flipped)
    assert len(pool(db)) == 2
    cards = generate_and_rank_combinations(db)
    if relation == "parallel":
        # One club cannot be its own rival.
        assert not cards
    else:
        [card] = cards
        assert card.generator == "G2_persona_crossroads"
        assert set(card.atom_ids) == set(ids)


# "Elsewhere" is a name the title never writes.
@pytest.mark.parametrize("league", [LEAGUES[0], PHRASE])
@pytest.mark.parametrize("missing", [None, "", "unknown", "Elsewhere"])
@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("rows", [PARALLEL, CROSSROADS], ids=["parallel", "crossroads"])
def test_unresolved_name_neither_separates_nor_joins_league_clubs(
    db, league, missing, side, rows
):
    from tools.research_loop.combo_engine import _frame_candidates

    league_pair(db, rows, league, prices=PRICES[0], flipped=False)
    members = pool(db)
    # Without a name the shared alias is all that is known about the row.
    # It cannot show that the clubs differ, and it cannot show they are one.
    members[side]["primary_entity"] = missing
    assert not _frame_candidates(members, None, None)


@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize("rows", [PARALLEL, CROSSROADS], ids=["parallel", "crossroads"])
def test_alias_the_title_does_not_show_excludes_and_never_joins(db, flipped, rows):
    league_pair(db, rows, None, prices=PRICES[0], flipped=flipped)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET alias_subject_id='shared_tag'")
    assert len(pool(db)) == 2
    # A possible alias keeps two rows out of one lineup. It is not a name, so
    # it cannot say that Quillhaven's coach is Marrowby's.
    assert not generate_and_rank_combinations(db)


@pytest.mark.parametrize("league", [PHRASE, None])
@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize(
    "written",
    [
        # A league the atomizer has no entry for.
        ("Quillhaven", "Marrowby"),
        # One club under two short names, each followed by its full name.
        ("QO, the Quillhaven Otters,", "Reds, the Quillhaven Otters,"),
    ],
)
def test_name_shaped_alias_is_never_taken_for_a_league(db, league, flipped, written):
    names = [text.split(",")[0] for text in written]
    ids = pair(db, PARALLEL, written, names, league=league, flipped=flipped)
    assert len(pool(db)) == 2
    cards = generate_and_rank_combinations(db)
    if league is None and "," not in written[0]:
        # Nothing ties the two clubs together, so they stay rivals.
        [card] = cards
        assert set(card.atom_ids) == set(ids)
    else:
        # A phrase reads the same whether it names a league or the club again.
        # Reading it as a league would pair one club with itself.
        assert not cards


@pytest.mark.parametrize("league", LEAGUES)
@pytest.mark.parametrize("framed", [True, False], ids=["in-name", "beside-name"])
@pytest.mark.parametrize("flipped", ORDERS)
@pytest.mark.parametrize("rows", [PARALLEL, CROSSROADS], ids=["parallel", "crossroads"])
def test_league_written_beside_the_name_proves_nothing(
    db, league, framed, flipped, rows
):
    # The league word sits beside the club word, and the frame may keep it in
    # the name or leave it out. The text cannot say whether it belongs to the
    # name. So the pair keeps its exclusion and gains no join.
    written = (f"{league} Quillhaven", f"{league} Marrowby")
    names = written if framed else ("Quillhaven", "Marrowby")
    pair(db, rows, written, names, flipped=flipped)
    assert len(pool(db)) == 2
    assert not generate_and_rank_combinations(db)


@pytest.fixture
def otters_alias(monkeypatch):
    """Give one invented club the table entry the atomizer keeps for real ones."""
    import re

    from tools.research_loop import atomize, combo_engine

    entry = re.compile(r"\b(?:qo|otters|quillhaven otters)\b", re.IGNORECASE)
    monkeypatch.setattr(
        atomize,
        "_ALIAS_PATTERNS",
        ((entry, "quillhaven_otters"), *atomize._ALIAS_PATTERNS),
    )
    combo_engine._title_alias_role.cache_clear()
    yield
    combo_engine._title_alias_role.cache_clear()


@pytest.mark.parametrize(
    "written,names,relation",
    [
        # Each row names the town, or its initials, beside the listed nickname.
        (("the Quillhaven Otters", "the QH Otters"), ("Quillhaven", "QH"), "parallel"),
        # The name is the alias written as one word, and the nickname follows.
        *(
            (
                ("QuillhavenOtters, in the Otters derby,",) * 2,
                ("QuillhavenOtters",) * 2,
                r,
            )
            for r in ("parallel", "crossroads")
        ),
        # Two listed spellings, each with the other in brackets.
        *(
            (
                ("QO (Quillhaven Otters)", "Quillhaven Otters (QO)"),
                ("QO", "Quillhaven Otters"),
                r,
            )
            for r in ("parallel", "crossroads")
        ),
    ],
)
@pytest.mark.parametrize("flipped", ORDERS)
def test_listed_club_alias_beside_its_name_is_not_a_league(
    db, otters_alias, written, names, relation, flipped
):
    rows = CROSSROADS if relation == "crossroads" else PARALLEL
    ids = pair(db, rows, written, names, flipped=flipped)
    with closing(sqlite3.connect(db)) as conn:
        found = [
            x for (x,) in conn.execute("SELECT alias_subject_id FROM market_atoms")
        ]
    assert found == ["quillhaven_otters"] * 2 and len(pool(db)) == 2
    cards = generate_and_rank_combinations(db)
    if relation == "crossroads":
        # One name, or two spellings the table knows: the club meets its coach.
        [card] = cards
        assert card.generator == "G2_persona_crossroads"
        assert set(card.atom_ids) == set(ids)
    else:
        # One club is never its own rival.
        assert not cards


@pytest.mark.parametrize("league", [*LEAGUES, None])
def test_offline_parallel_family_keeps_every_league_club(db, league):
    from itertools import permutations

    from tools.research_loop.combo_engine import _gen_g1_parallel_family

    ids = [
        market(
            db,
            " ".join(f"Will {name} win the {league or ''} {side} title?".split()),
            name,
            pred="championship_winner",
            p=0.30 + 0.04 * i,
        )
        for i, (name, side) in enumerate(
            [("Quillhaven", "east"), ("Marrowby", "west"), ("Fernside", "north")]
        )
    ]
    for ordered in permutations(pool(db)):
        [card] = _gen_g1_parallel_family(
            {"championship_winner": list(ordered)}, single_scores=None
        )
        assert set(card.atom_ids) == set(ids)


@pytest.mark.parametrize("league", [*LEAGUES, None])
def test_parallel_refill_reaches_a_league_rival_past_tied_prices(db, league):
    from itertools import combinations

    from tools.research_loop.combo_engine import _frame_match, _price_window

    ids = [
        market(
            db,
            " ".join(f"Will {name} win the {league or ''} title?".split()),
            name,
            pred="championship_winner",
            # Five tied prices fill the first window with unusable neighbours.
            p=0.20 if i < 5 else 0.25 + 0.01 * i,
        )
        for i, name in enumerate(CLUBS)
    ]
    met = set()

    def propose(generator, group):
        admitted = _frame_match(generator, group)
        if admitted:
            met.update(combinations(sorted(m["atom_id"] for m in group), 2))
        return admitted

    bucket = sorted(pool(db), key=lambda m: (m["p_market"], m["atom_id"]))
    _price_window("G1_parallel_family", bucket, propose, refill=True)
    assert (ids[0], ids[5]) in met


@pytest.mark.parametrize("league", [*LEAGUES, PHRASE])
def test_league_alias_never_makes_two_people_one_honoree(db, league):
    rows = [
        ("Will {a} win the {league} honor from Lark?", {"body": "Lark"}),
        ("Will {b} take the {league} prize from Dawn?", {"body": "Dawn"}),
    ]
    rows = [(t, dict(f, pred="award_win", kind="person")) for t, f in rows]
    x, y = league_pair(
        db, rows, league, a="Vantress", b="Osric", prices=PRICES[0], flipped=False
    )
    cards = generate_and_rank_combinations(db)
    if league == PHRASE:
        # Unproven either way: no shared honoree, and no lineup yet.
        assert not cards
        return
    [card] = cards
    assert card.generator == "G1_parallel_family" and set(card.atom_ids) == {x, y}


@pytest.mark.parametrize("league", [*LEAGUES, None])
def test_league_alias_still_counts_toward_exposure(db, league):
    rows = [
        (PARALLEL[0][0], "Quillhaven", "championship_winner"),
        (PARALLEL[1][0], "Marrowby", "championship_winner"),
        ("Will {a} reach the {league} playoffs?", "Fernside", "playoff_qualification"),
        ("Will {a} reach the {league} playoffs?", "Oxmoor", "playoff_qualification"),
        (CROSSROADS[1][0], "Tarnwick", "ceo_or_coach_exit"),
        (CROSSROADS[1][0], "Bexley", "ceo_or_coach_exit"),
    ]
    for i, (title, name, pred) in enumerate(rows):
        title = " ".join(title.format(a=name, b=name, league=league or "").split())
        market(db, title, name, pred=pred, p=0.30 + 0.04 * i)
    cards = generate_and_rank_combinations(db)
    assert {card.generator for card in cards} == {"G1_parallel_family"}
    # Three rival pairs exist. A league may still fill only two of the slots.
    assert len(cards) == (3 if league is None else 2)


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
