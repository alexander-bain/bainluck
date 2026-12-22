"""Contract fixtures for the offline selection screen, never grading evidence."""

import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests import test_research_combos as fixtures
from tests.test_research_fresh_trial import evidence
from tools.research_loop import combo_engine, competitive as policy
from tools.research_loop.combo_engine import (
    _load_valid_atoms,
    _shortlist_atoms,
    semantic_shortlist,
)
from tools.research_loop.schema import init_warehouse

db = fixtures.db


@pytest.fixture(autouse=True)
def inventory_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = datetime(2026, 12, 22, tzinfo=UTC)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(combo_engine, "datetime", Clock)


def annotation(cluster="main", **changes):
    return dict(
        {
            "asset": "none",
            "sport": "none",
            "politics": "none",
            "weather": "none",
            "entity_cluster": cluster,
            "salience_0_4": 3,
        },
        **changes,
    )


@pytest.mark.parametrize(
    ("scope", "value"),
    [
        ("asset", "crypto_token"),
        ("asset", "fdv"),
        ("asset", "single_stock_strike"),
        ("asset", "commodity_strike"),
        ("sport", "micro_game"),
        ("sport", "obscure_sports"),
        ("politics", "foreign"),
        ("politics", "district"),
        ("politics", "regional"),
        ("weather", "daily_city_temperature"),
        ("weather", None),
        ("salience_0_4", 2.99),
        ("salience_0_4", float("nan")),
        ("entity_cluster", "unknown"),
    ],
)
def test_vetoes_do_not_depend_on_title_or_rubric(scope, value):
    m = {"atom_id": "one", "volume_24h": 42}
    assert policy.screen_member(m, {"one": annotation()}) == "main"
    assert policy.screen_member(m, {"one": annotation(**{scope: value})}) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"volume_24h": 0},
        {"volume_24h": -1},
        {"volume_24h": True},
        {"volume_24h": None},
        {"volume_24h": float("inf")},
        {"is_crypto": 1},
        {"primary_entity_type": "token"},
        {"asset_class": "fdv"},
        {"category": "politics", "geo_anchor": "fr:capital"},
        {"category": "elections", "office_level": "district"},
        {"predicate_family": "daily_city_temperature"},
        {"predicate_family": "stock_price"},
    ],
)
def test_structural_veto_overrules_screen(fields):
    m = dict({"atom_id": "a", "volume_24h": 1}, **fields)
    assert policy.screen_member(m, {"a": annotation()}) is None


def test_freshness_is_never_a_predictor():
    with pytest.raises(ValueError, match="history"):
        policy.selection_input({"through_wave": 7, "screen": {"a": annotation()}})
    for names in ([], None, ["rubric", "is_fresh"], ["cross:is_FRESH"]):
        with pytest.raises(ValueError, match="freshness"):
            policy.check_features(names)


@pytest.mark.parametrize(
    "p, expected",
    [
        (0.27999, False),
        (0.28, True),
        (0.5, True),
        (0.5001, False),
        (float("nan"), False),
        (None, False),
    ],
)
def test_inclusive_unsmoothed_window(p, expected):
    a, b = {"p_market": 0.2}, {"p_market": p}
    assert policy.competitive(a, b) is policy.competitive(b, a) is expected


def test_global_bridges_search_past_an_entire_tied_rank_chunk(db):
    fixtures.atom(db, "North launches", "North", p=0.2)
    for i in range(16):
        fixtures.atom(db, f"Vessel {i} launches", f"Vessel {i}", p=0.21)
    fixtures.atom(db, "South launches", "South", p=0.28)
    fixtures.atom(db, "West launches", "West", p=0.9)
    with closing(init_warehouse(db)) as conn:
        atoms = _load_valid_atoms(conn, require_semantics=True)
    for a in atoms:
        a["exposure_component"] = a["story_cluster_id"]
    for rows in (atoms, list(reversed(atoms))):
        result = _shortlist_atoms(rows, 300, 0, bridges_only=True)
        assert [(c.generator, set(c.atom_ids)) for c in result] == [
            ("G1_parallel_family", {"0", "17"})
        ]


def test_semantic_shortlist_checks_history_and_both_members_before_verification(db):
    fixtures.atom(db, "North launches", "North", p=0.5)
    fixtures.atom(db, "South launches", "South", p=0.2)
    info = evidence(db)
    info.update(
        through_wave=8,
        snapshot_id="s",
        screen={"0": annotation("N"), "1": annotation("S")},
    )
    info["waves"]["8"] = [{"atom_id": "unrelated"}]
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET volume_24h=2")
    assert len(semantic_shortlist(db, evidence=info)) == 1
    info["screen"]["1"] = annotation(" n ")
    assert not semantic_shortlist(db, evidence=info)
    info["screen"]["1"] = annotation("S", asset="crypto_token")
    assert not semantic_shortlist(db, evidence=info)
    info["screen"]["1"] = annotation("S")
    info["waves"]["8"] = [{"atom_id": "different", "entity_cluster": " n "}]
    assert not semantic_shortlist(db, evidence=info)
    info["waves"]["8"] = [{"atom_id": "0"}]
    assert not semantic_shortlist(db, evidence=info)


def test_no_rescue_by_control_or_reuse_across_decks():
    single = {
        "atom_ids": ["a"],
        "acquisition_arm": "exploit_e1",
        "predictions": {"E1_SingleStack": {"p_great": 0.34}},
        "fresh_v1": {"selection": {"clusters": ["a"]}},
    }
    control = dict(
        single,
        acquisition_arm="random_control",
        predictions={"E1_SingleStack": {"p_great": 0.9}},
        atom_ids=["b"],
        fresh_v1={"selection": {"clusters": ["b"]}},
    )
    with pytest.raises(ValueError, match="floor"):
        policy.check_slate([single, control], 1)
    single["predictions"]["E1_SingleStack"]["p_great"] = 0.35
    policy.check_slate([single, control], 1)
    pair = {
        "atom_ids": ["c", "d"],
        "acquisition_arm": "G1",
        "generator": "G1_parallel_family",
        "fresh_v1": {
            "selection": {
                "clusters": ["e", "a"],
                "features": ["snap"],
                "legs": [{"p_market": 0.31}, {"p_market": 0.57}],
                "p_great": 0.35,
            }
        },
    }
    with pytest.raises(ValueError, match="cluster"):
        policy.check_slate([pair], 2, [single, control])


def test_change_to_either_member_blocks_offer(db):
    for i, p in enumerate((0.2, 0.4)):
        fixtures.atom(db, f"Ship {i} launches", f"Ship {i}", p=p)
    cards = [
        {
            "atom_ids": ["0", "1"],
            "fresh_v1": {
                "snapshot_id": "s",
                "selection": {
                    "clusters": ["x", "y"],
                    "screen": [annotation("x"), annotation("y")],
                    "legs": [{"p_market": 0.2}, {"p_market": 0.4}],
                },
            },
        }
    ]
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET volume_24h=2")
        policy.recheck_inventory(conn, cards)
        conn.execute("UPDATE market_atoms SET p_market=.71 WHERE atom_id='1'")
        with pytest.raises(ValueError, match="changed pair odds"):
            policy.recheck_inventory(conn, cards)
        conn.execute("UPDATE market_atoms SET is_crypto=1 WHERE atom_id='0'")
        with pytest.raises(ValueError, match="selection screen"):
            policy.recheck_inventory(conn, cards)


def test_unguarded_convenience_command_cannot_stage_a_fresh_wave(db, monkeypatch):
    from contextlib import contextmanager

    from tools.research_loop import cli

    @contextmanager
    def warehouse(_):
        with closing(init_warehouse(db)) as conn:
            yield db, conn

    monkeypatch.setattr(cli, "prepare", lambda *a, **kw: {})
    monkeypatch.setattr(cli, "writer", warehouse)
    monkeypatch.setattr(cli, "_benchmarks", lambda *a: {"single_cv": {"status": "ok"}})
    monkeypatch.setattr(
        cli, "_propose", lambda *a, **kw: pytest.fail("unscreened proposal")
    )
    result = cli.run_all(db, db.parent)
    assert result["staged_batches"]["status"] == "pending_selection_evidence"


@pytest.mark.parametrize(
    "origin", ["history", "reserved", "sealed", "unanswered", "clean"]
)
@pytest.mark.parametrize("reverse", [False, True])
def test_screen_and_catalog_links_form_one_exposure_partition(db, origin, reverse):
    from tests.test_research_fresh_trial import start

    # Two semantic links joined by a catalog alias. The two middle rows
    # cannot be proposed themselves, but must still carry exclusions.
    names = ["first", "middle", "middle", "last", "independent"]
    clusters = ["X", " x ", "Y", "y", "independent"]
    order = list(range(len(names)))
    if reverse:
        order.reverse()
    ids = {}
    for i in order:
        ids[i] = fixtures.atom(
            db, f"Fixture {i}", names[i], sealed=int(i == 0 and origin == "sealed")
        )
    info = evidence(db)
    info.update(
        through_wave=8,
        snapshot_id="s",
        screen={ids[i]: annotation(clusters[i]) for i in order},
    )
    info["waves"]["8"] = [{"atom_id": "old8"}]
    if origin == "history":
        info["waves"]["8"][0]["entity_cluster"] = " X "
    if origin == "reserved":
        info["reserved"][0]["entity_cluster"] = "x"
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute(
            "UPDATE market_atoms SET book_valid=0 WHERE atom_id IN (?,?)",
            (ids[1], ids[2]),
        )
        if origin == "unanswered":
            from tools.research_loop.prospective import _put

            _put(
                conn,
                "prospective_v1_1",
                {
                    "grader_id": "test-grader",
                    "cards": [{"atom_ids": [], "right_atom_ids": [ids[0]]}],
                },
                "2026-12-21T02:00:00Z",
            )
    trial = start(db, info)
    assert ids[4] in trial.allowed
    assert (ids[3] in trial.allowed) == (origin == "clean")
    assert trial.components[ids[0]] == trial.components[ids[3]]
    assert trial.components[ids[3]] != trial.components[ids[4]]


def test_screen_link_does_not_erase_distinct_outcomes_of_one_protagonist(db):
    fixtures.atom(db, "North opens a theater", "North", p=0.25)
    fixtures.atom(
        db, "North reaches the final", "North", p=0.4, pred="qualify", domain="sports"
    )
    info = evidence(db)
    info.update(
        through_wave=8,
        snapshot_id="s",
        screen={"0": annotation("north"), "1": annotation("NORTH", sport="major_event")},
    )
    info["waves"]["8"] = [{"atom_id": "old8"}]
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET volume_24h=2")
    cards = semantic_shortlist(db, evidence=info)
    assert [(c.generator, set(c.atom_ids)) for c in cards] == [
        ("G2_persona_crossroads", {"0", "1"})
    ]
    info["waves"]["8"][0]["entity_cluster"] = "North"
    assert not semantic_shortlist(db, evidence=info)


def _duplicate_pair(db, *, inactive_first, volume=0, familiarity=3.1):
    from tools.research_loop.atomize import _make_twin_equivalence_id

    copies = [("North launches", 42, 3.0), ("North launches?", volume, familiarity)]
    if inactive_first:
        copies.reverse()
    rows = [*copies, ("South launches", 42, 3.0)]
    for i, (title, _, _) in enumerate(rows):
        fixtures.atom(db, title, title.split()[0], p=0.4 if i == 2 else 0.2)
    info = evidence(db)
    info.update(
        through_wave=8,
        snapshot_id="s",
        screen={str(i): annotation(t.split()[0]) for i, (t, _, _) in enumerate(rows)},
    )
    info["waves"]["8"] = [{"atom_id": "old8"}]
    with closing(init_warehouse(db)) as conn, conn:
        for i, (title, traded, fam) in enumerate(rows):
            conn.execute(
                "UPDATE market_atoms SET source=?, volume_24h=?, twin_equivalence_id=? "
                "WHERE atom_id=?",
                (f"fixture-{i}", traded, _make_twin_equivalence_id(title), str(i)),
            )
            conn.execute(
                "UPDATE atom_semantics SET familiarity_score=? WHERE atom_id=?",
                (fam, str(i)),
            )
    return info


@pytest.mark.parametrize("inactive_first", [True, False])
@pytest.mark.parametrize("volume", [0, None, -1])
def test_fresh_traded_copy_survives_shortlist_verification_and_replay(
    db, inactive_first, volume
):
    info = _duplicate_pair(db, inactive_first=inactive_first, volume=volume)
    traded = "1" if inactive_first else "0"
    [card] = semantic_shortlist(db, evidence=info)
    assert set(card.atom_ids) == {traded, "2"}
    adapter = fixtures.Adapter()
    assert fixtures.check(db, [card], adapter, evidence=info)["verified"] == 1
    assert fixtures.check(db, [card], adapter, evidence=info, resume=True)["cached"] == 1
    assert len(adapter.calls) == 1
    assert fixtures.verified_combinations(db, [card]) == [card]
    key = (card.combo_id, card.atom_ids)
    assert fixtures.verified_bindings(db) == {key: "verified"}
    assert key in fixtures.verified_display_sha(db)
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET volume_24h=0 WHERE atom_id=?", (traded,))
    assert not semantic_shortlist(db, evidence=info)
    assert not fixtures.verified_bindings(db)


@pytest.mark.parametrize("origin", ["reserved", "prior_member", "prior_cluster"])
def test_inactive_copy_still_carries_history(db, origin):
    info = _duplicate_pair(db, inactive_first=True)
    assert len(semantic_shortlist(db, evidence=info)) == 1
    if origin == "reserved":
        info["reserved"] = [{"atom_id": "0"}]
    elif origin == "prior_member":
        info["waves"]["8"] = [{"atom_id": "0"}]
    else:
        info["screen"]["0"] = annotation("earlier name")
        info["waves"]["8"] = [{"atom_id": "old8", "entity_cluster": "earlier name"}]
    assert not semantic_shortlist(db, evidence=info)


def test_existing_unscreened_receipt_keeps_original_copy(db):
    info = _duplicate_pair(db, inactive_first=False)
    [old] = semantic_shortlist(db)
    assert set(old.atom_ids) == {"1", "2"}
    adapter = fixtures.Adapter()
    assert fixtures.check(db, [old], adapter)["verified"] == 1
    assert fixtures.check(db, [old], adapter, resume=True)["cached"] == 1
    assert fixtures.verified_combinations(db, [old]) == [old]
    assert fixtures.check(db, [old], adapter, evidence=info)["shortlisted"] == 0
    assert len(adapter.calls) == 1


def test_inactive_copy_connects_to_reserved_third_story(db):
    info = _duplicate_pair(db, inactive_first=False)
    fixtures.atom(db, "West launches", "West")
    info["screen"]["1"] = annotation("earlier name")
    info["screen"]["3"] = annotation("earlier name")
    assert len(semantic_shortlist(db, evidence=info)) == 1
    info["reserved"] = [{"atom_id": "3"}]
    assert not semantic_shortlist(db, evidence=info)


def test_legacy_receipt_cannot_switch_to_traded_rule_on_replay(db):
    info = _duplicate_pair(db, inactive_first=False, familiarity=2.9)
    [card] = semantic_shortlist(db)
    assert fixtures.check(db, [card], fixtures.Adapter())["verified"] == 1
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE atom_semantics SET familiarity_score=3.1 WHERE atom_id='1'")
    [fresh] = semantic_shortlist(db, evidence=info)
    assert fresh.atom_ids == card.atom_ids
    assert not fixtures.verified_bindings(db)


def test_newly_trading_preferred_copy_invalidates_fresh_receipt(db):
    info = _duplicate_pair(db, inactive_first=False)
    [card] = semantic_shortlist(db, evidence=info)
    assert fixtures.check(db, [card], fixtures.Adapter(), evidence=info)["verified"] == 1
    with closing(init_warehouse(db)) as conn, conn:
        conn.execute("UPDATE market_atoms SET volume_24h=42 WHERE atom_id='1'")
    [fresh] = semantic_shortlist(db, evidence=info)
    assert set(fresh.atom_ids) == {"1", "2"}
    assert not fixtures.verified_bindings(db)
