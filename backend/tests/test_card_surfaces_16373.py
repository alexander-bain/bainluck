"""#16373: Discover shows groups that belong together. The games keep every card.

Names and numbers are invented. Nothing here reads a clock, a database or a network.
"""

import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from itertools import permutations
from pathlib import Path

import pytest

from app.utils import card_explore_policy as policy
from app.utils import exceptional_discover_cards as cards_module
from app.utils import roundup_containers as rc
from app.utils.card_surfaces import (
    COMBINATION_MAKERS,
    GAME_CARD_TYPE,
    MAKERS,
    RELATION_BRIDGES,
    ROUNDUP_MAKERS,
    TRUE_BRIDGES,
    Bridge,
    Form,
    Reason,
    Surface,
    card_decision,
    decide,
    decide_relations,
    discover_refusal,
    one_claim_at_two_marks,
)
from app.utils.exceptional_discover_cards import (
    ALLOWED_COMBINATION_GENERATORS,
    GameOnlyCard,
    compile_combination_card,
    compile_discover_combination_bundle,
    compile_playable_card_draft,
    discover_relational_pair_bundles,
    relational_pair_cards,
)
from app.utils.guess_sheet_v3_pairings import (
    validate_rodeo_pair_card,
    validate_sheet_v3_pair_card,
)
from app.utils.machinery_auto_promote import filter_machinery_groupings_by_gate
from app.utils.not_trading import drop_not_trading_roundup_members

BACKEND = Path(__file__).resolve().parents[1]
NOW = datetime(2020, 6, 1, 12, tzinfo=timezone.utc)


# ── The rule ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("maker", "members", "more", "reason"),
    [
        ("G1_parallel_family", 2, {}, Reason.ONE_WORLD),
        ("G1_parallel_family", 5, {}, Reason.ONE_WORLD),
        ("G1_same_entity_fate", 2, {}, Reason.TWO_FATES),
        ("G2_persona_crossroads", 2, {}, Reason.SHARED_CONTEXT),
        ("G2_same_city_state_bridge", 2, {}, Reason.SHARED_CONTEXT),
        (
            "G3_shared_numeric_timeline",
            2,
            {"bridge": "same_moment", "bridge_name": "Launch day"},
            Reason.SHARED_CONTEXT,
        ),
        (
            "G4_cross_arena_marquee",
            2,
            {"bridge": Bridge.SAME_CITY, "bridge_name": "Miami"},
            Reason.SHARED_CONTEXT,
        ),
        (
            "G6_llm_scout",
            2,
            {"bridge": Bridge.SAME_PERSON, "bridge_name": "Ada Marlow"},
            Reason.SHARED_CONTEXT,
        ),
        ("deadline_family", 4, {}, Reason.ONE_WORLD),
        ("swings", 6, {}, Reason.SHARED_CONTEXT),
        ("subject_sequence", 3, {}, Reason.ONE_WORLD),
    ],
)
def test_discover_admits(maker, members, more, reason):
    decision = decide(maker, members, **more)
    assert decision.on_discover
    assert decision.reason is reason
    assert decision.bridge in TRUE_BRIDGES


@pytest.mark.parametrize(
    ("maker", "members", "more", "reason"),
    [
        ("G4_cross_arena_marquee", 2, {}, Reason.ARENA_ONLY),
        ("G5b_longshot_yardstick", 2, {}, Reason.YARDSTICK),
        ("G5_david_vs_goliath_foil", 2, {}, Reason.YARDSTICK),
        ("yardstick_pair", 2, {}, Reason.YARDSTICK),
        ("cross_domain_yardsticks", 4, {}, Reason.YARDSTICK),
        # A yardstick claims no link, so nobody can claim one for it afterwards.
        (
            "G5b_longshot_yardstick",
            2,
            {"bridge": Bridge.SAME_CITY, "bridge_name": "Miami"},
            Reason.YARDSTICK,
        ),
        # These prove no bridge. One without a name cannot be checked.
        ("G3_shared_numeric_timeline", 2, {}, Reason.NO_BRIDGE),
        ("G6_llm_scout", 2, {}, Reason.NO_BRIDGE),
        ("G6_llm_scout", 2, {"bridge": Bridge.SAME_WORLD}, Reason.NO_BRIDGE),
        ("G6_llm_scout", 2, {"bridge": "arena"}, Reason.ARENA_ONLY),
        # What a caller admits about a card counts against it.
        ("G1_parallel_family", 3, {"bridge": "yardstick"}, Reason.YARDSTICK),
        ("G1_same_entity_fate", 2, {"fates_differ": False}, Reason.ONE_FATE),
        ("G1_parallel_family", 1, {}, Reason.TOO_FEW_MEMBERS),
        ("policy_multiway", 3, {}, Reason.PUZZLE),
        ("policy_pair", 2, {}, Reason.NO_BRIDGE),
        ("G9_brand_new", 2, {}, Reason.UNKNOWN_MAKER),
        (
            "G9_brand_new",
            2,
            {"bridge": Bridge.SAME_CITY, "bridge_name": "Miami"},
            Reason.UNKNOWN_MAKER,
        ),
        ("", 2, {}, Reason.UNKNOWN_MAKER),
    ],
)
def test_discover_refuses(maker, members, more, reason):
    decision = decide(maker, members, **more)
    assert decision.surface is Surface.GAME_ONLY
    assert decision.reason is reason


@pytest.mark.parametrize("size", [3, 4])
def test_a_collection_of_three_or_four_is_not_a_puzzle(size):
    family = "G1_parallel_family"
    assert decide(family, size).on_discover
    assert decide(family, size, form=Form.PUZZLE).reason is Reason.PUZZLE
    # A maker of pairs has to say that its longer card is a collection.
    city = "G2_same_city_state_bridge"
    assert decide(city, size).reason is Reason.PUZZLE
    assert decide(city, size, form="collection").on_discover


def test_a_word_the_contract_does_not_know_is_an_error():
    for more in ({"bridge": "same_vibe"}, {"form": "slideshow"}):
        with pytest.raises(ValueError):
            decide("G1_parallel_family", 2, **more)


def test_a_yardstick_stays_one_whatever_is_declared_beside_it():
    assert decide_relations(["same_window", "same_measure"], 4).on_discover
    for relations in (["yardstick"], ["same_window", "yardstick", "sibling"]):
        assert decide_relations(relations, 4).reason is Reason.YARDSTICK
    assert decide_relations([], 4).reason is Reason.NO_BRIDGE
    assert decide_relations(["same_vibe"], 4).reason is Reason.NO_BRIDGE


# ── Nobody can add a maker without an answer ────────────────────────────────


def test_every_generator_kind_and_relation_is_listed():
    assert set(COMBINATION_MAKERS) == ALLOWED_COMBINATION_GENERATORS
    assert set(RELATION_BRIDGES) == rc.CLOSED_GROUPING_RELATIONS
    assert set(rc._KIND_TO_MODULE_BUILDER) <= set(ROUNDUP_MAKERS)


def test_only_the_yardsticks_are_kept_from_discover_among_all_stored_collections():
    refused = set()
    folders = ("containers", "groupings/candidates", "discover/candidates")
    judged = 0
    for folder in folders:
        for path in sorted((BACKEND / "data" / folder).glob("*.json")):
            stored = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(stored, dict) or not isinstance(stored.get("rule"), dict):
                continue
            kind = stored["rule"]["producer"]
            assert (
                kind in ROUNDUP_MAKERS
            ), f"{path.name}: list {kind!r} in card_surfaces"
            judged += 1
            if not decide_relations(stored["relations"], 3, maker=kind).on_discover:
                refused.add(path.stem)
    assert judged > 80
    assert refused == {
        "for-scale-snow-in-buffalo",
        "for-scale-snow-in-dc",
        "for-scale-us-recession-2026",
        "roundup-as-likely-as",
    }


def test_every_registered_collection_is_judged_the_same_way():
    rc.ensure_optional_roundup_candidates()
    for slug, producer in rc.ROUNDUP_PRODUCERS.items():
        kind = str((producer.rule or {}).get("producer") or "")
        decision = decide_relations(producer.relations, 3, maker=kind)
        assert decision.on_discover != slug.startswith("for-scale-"), slug


#: Every place in the server that writes a grouped card, and how many it writes.
#: To add one: list its maker in card_surfaces, prove it below, then add it here.
GROUPED_CARD_WRITERS = {
    "awards_ceremony.py": 1,
    "container_nfl_leaders.py": 1,
    "discover_bundles.py": 6,
    "exceptional_discover_cards.py": 1,
    "feed_collections.py": 1,
    "field_selection.py": 1,
    "machinery_batch_gate.py": 1,  # an admin preview, never served
    "roundup_containers.py": 1,
    "search_collections.py": 1,  # Search
    "theme_collection_ref.py": 1,  # a stand-in used to look up a Search family
}


def test_no_new_place_writes_a_grouped_card_unseen():
    written = re.compile(r"[\"']type[\"']: *[\"'](?:bundle|collection)[\"']")
    found = {}
    for path in (BACKEND / "app").rglob("*.py"):
        count = len(written.findall(path.read_text(encoding="utf-8")))
        if count:
            found[path.name] = count
    assert found == GROUPED_CARD_WRITERS


# ── What Discover shows today stays ─────────────────────────────────────────


def _bundle(kind, **data):
    return {"type": "bundle", "data": {"kind": kind, "member_ids": [1, 2, 3], **data}}


def test_the_bundles_folded_out_of_the_ranked_deck_are_admitted():
    from app.utils import discover_bundles as bundles
    from tests import test_discover_bundles as samples

    themes = [
        samples._futures_item(1, "Larkspur Air IPO Closing Market Cap"),
        samples._futures_item(2, "Marlow Tea IPO Closing Market Cap"),
    ]
    story = [
        samples._geo_item(1, "Will there be an Iran ceasefire?"),
        samples._geo_item(2, "Will Israel and Iran sign a deal?"),
    ]
    race = "polymarket:7"
    awards = [
        samples._award_survivor(
            1,
            "Will Cedar Tide win Best Picture?",
            race,
            [
                samples._award_member(
                    2, "Will Harbor Song win Best Picture?", race, score=80
                )
            ],
        )
    ]
    swings = [
        samples._swing_item(1, "Will Ada Marlow run?", change=0.3),
        samples._swing_item(2, "Will the Larkspur bridge open?", change=-0.25),
    ]
    made = {
        "comparison": bundles.assemble_discover_comparison_bundles(themes),
        "story_theme": bundles.assemble_story_theme_bundles(story),
        "awards_theme": bundles.assemble_awards_theme_bundles(awards),
        "swings": bundles.assemble_swings_theme_bundles(swings),
        "deadline_family": [
            bundles._make_deadline_family_bundle_item(
                {
                    "members": [{"market_id": 1}, {"market_id": 2}],
                    "story_key": "story:larkspur_bridge",
                    "group_id": race,
                    "title": "Larkspur bridge",
                    "shared_question": "When does the bridge open?",
                    "representative_market_id": 1,
                    "representative_outcome_id": 1,
                    "selection_reason": "sample",
                },
                story,
            )
        ],
    }
    for maker, cards in made.items():
        (card,) = [card for card in cards if card["type"] == "bundle"]
        decision = card_decision(card)
        assert (decision.maker, decision.on_discover) == (maker, True)
        assert discover_refusal(card) is None


@pytest.mark.parametrize(
    "card",
    [
        {"type": "futures", "data": {"id": 1}},
        {"type": "event", "data": {"id": 1}},
        {"type": "concept", "data": {"key": "event:sample"}},
        {"type": "collection", "data": {"slug": "sample-week", "item_count": 9}},
        # A round-up of the four closest divisions does not repeat its relations.
        _bundle("roundup", roundup={"rows": [{}, {}]}),
        # One market with several rows is not a card of several markets.
        _bundle("roundup", member_ids=[1], roundup={"relations": ["same_event"]}),
        _bundle("roundup", roundup={"relations": ["same_window", "by_when"]}),
        _bundle("theme", relations=["same_event"], story_key="ceremony:sample"),
        None,
        "not a card",
    ],
)
def test_nothing_else_is_touched(card):
    assert discover_refusal(card) is None


@pytest.mark.parametrize(
    ("card", "reason"),
    [
        (_bundle("roundup", roundup={"relations": ["yardstick"]}), Reason.YARDSTICK),
        (_bundle("evening_mix"), Reason.UNKNOWN_MAKER),
        (_bundle("combination"), Reason.UNKNOWN_MAKER),
        (
            {**_bundle("combination"), "source_generator": "G9_brand_new"},
            Reason.UNKNOWN_MAKER,
        ),
        (
            {
                **_bundle("combination"),
                "source_generator": "G1_parallel_family",
                "bridge": {"kind": "same_vibe", "name": "Fun"},
            },
            Reason.NO_BRIDGE,
        ),
        ({**_bundle("theme"), "surface": "game_only"}, Reason.STAMPED),
        ({**_bundle("theme"), "type": GAME_CARD_TYPE}, Reason.STAMPED),
    ],
)
def test_a_finished_card_that_does_not_belong_is_refused(card, reason):
    assert discover_refusal(card).reason is reason


# ── Door 1: the combination compiler ────────────────────────────────────────


def _combo(generator, size=2, **more):
    return {
        "source_generator": generator,
        "story_key": "sample",
        "headline": "Two things to watch",
        "tier2_verified": True,
        "members": [
            {"label": f"Outcome {name}", "probability": chance, "market_id": number}
            for number, (name, chance) in enumerate(
                [("Ash", 0.2), ("Birch", 0.4), ("Cedar", 0.6), ("Dogwood", 0.8)][:size],
                start=1,
            )
        ],
        **more,
    }


@pytest.mark.parametrize("generator", sorted(ALLOWED_COMBINATION_GENERATORS))
def test_the_compiler_and_the_rule_agree_and_the_games_get_the_card(generator):
    card = compile_combination_card(_combo(generator))
    assert [m["market_id"] for m in card["members"]] == [1, 2]
    assert [m["probability"] for m in card["members"]] == [0.2, 0.4]
    if decide(generator, 2).on_discover:
        assert card["type"] == "bundle"
        assert compile_discover_combination_bundle(_combo(generator)) == card
        assert discover_refusal(card) is None
    else:
        assert card["type"] == GAME_CARD_TYPE
        with pytest.raises(GameOnlyCard) as refused:
            compile_discover_combination_bundle(_combo(generator))
        assert refused.value.decision.reason.value == card["surface_reason"]
        assert discover_refusal(card) is not None
    assert json.loads(json.dumps(card)) == card


def test_an_arena_pair_with_a_true_bridge_is_admitted_for_the_bridge():
    combo = _combo(
        "G4_cross_arena_marquee", bridge={"kind": "same_city", "name": "Miami"}
    )
    card = compile_discover_combination_bundle(combo)
    assert card["bridge"] == {"kind": "same_city", "name": "Miami"}
    assert "arena" not in card["why_now"].lower()
    assert discover_refusal(card) is None


def test_a_card_an_earlier_maker_kept_for_the_games_stays_there():
    combo = _combo("G1_parallel_family")
    assert compile_discover_combination_bundle(combo)["surface"] == "discover"
    kept = {**combo, "surface": "game_only"}
    assert compile_combination_card(kept)["surface_reason"] == "stamped_game_only"
    with pytest.raises(GameOnlyCard):
        compile_discover_combination_bundle(kept)
    # The other way round it changes nothing.
    pushed = _combo("G5b_longshot_yardstick", surface="discover")
    assert compile_combination_card(pushed)["surface"] == "game_only"


def test_a_long_collection_passes_and_the_same_members_as_a_puzzle_do_not():
    for size in (3, 4):
        combo = _combo("G1_parallel_family", size)
        card = compile_discover_combination_bundle(combo)
        assert len(card["members"]) == size
        assert discover_refusal(card) is None
        with pytest.raises(GameOnlyCard, match="puzzle"):
            compile_discover_combination_bundle({**combo, "form": "puzzle"})


# ── Door 2: the pair maker ──────────────────────────────────────────────────


def _market(number, title, chance, category="culture", **more):
    return {
        "market_id": number,
        "title": title,
        "category": category,
        "probability": chance,
        "volume_24h": 5000,
        "status": "open",
        **more,
    }


def _pairs(maker, *markets, **more):
    ids = [str(market["market_id"]) for market in markets]
    verified = {(a, b): True for a, b in permutations(ids, 2)}
    return maker(list(markets), verified_pairs=verified, **more)


HALFTIME = _market(1, "Who headlines the Super Bowl halftime show?", 0.30)
COMETS = _market(2, "Will the Comets reach the Super Bowl?", 0.45, "sports")
HOST = _market(3, "Will Miami host the Super Bowl again?", 0.50, "sports")
METRO = _market(4, "Will the Miami metro line open?", 0.62, "politics")


def test_a_shared_stage_is_for_the_games_only():
    for order in permutations([HALFTIME, COMETS]):
        assert _pairs(discover_relational_pair_bundles, *order) == []
        (card,) = _pairs(relational_pair_cards, *order)
        assert card["source_generator"] == "G4_cross_arena_marquee"
        assert (card["type"], card["surface"]) == (GAME_CARD_TYPE, "game_only")
        assert card["bridge"] == {"kind": "arena", "name": "Super Bowl"}


def test_a_pair_with_a_stage_and_a_city_is_about_the_city():
    parade = _market(5, "Will Miami hold a Super Bowl parade?", 0.35)
    for order in permutations([HOST, parade]):
        (card,) = _pairs(discover_relational_pair_bundles, *order)
        assert card["source_generator"] == "G2_same_city_state_bridge"
        assert card["bridge"] == {"kind": "same_city", "name": "Miami"}
        assert card["headline"].startswith("Miami")


def test_a_stage_pair_does_not_use_up_a_market_that_discover_could_show():
    (card,) = _pairs(
        discover_relational_pair_bundles, HALFTIME, HOST, METRO, max_bundles=1
    )
    assert {m["market_id"] for m in card["members"]} == {3, 4}


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # A piece of a stage's name, or its edition, is not a subject.
        ("Who headlines Super Bowl LIX?", "Will the Comets win Super Bowl LIX?"),
        ("Will a Grammy go to Ada Marlow?", "Who opens the Grammys show?"),
        ("Which film sweeps the Academy Awards?", "Who hosts the Oscars?"),
        ("Who sings at the FIFA World Cup?", "Will the FIFA World Cup add teams?"),
        # A festival that is also a place name does not become one city.
        ("Who headlines Coachella?", "Will Coachella sell out in a day?"),
    ],
)
def test_a_stage_cannot_pass_as_a_subject_or_a_city(first, second):
    markets = _market(1, first, 0.30), _market(2, second, 0.50, "sports")
    assert _pairs(discover_relational_pair_bundles, *markets) == []
    (card,) = _pairs(relational_pair_cards, *markets)
    assert card["bridge"]["kind"] == "arena"


def test_a_country_is_not_a_shared_subject():
    markets = (
        _market(1, "Will the U.S. buy a lighthouse?", 0.30),
        _market(2, "Will the U.S. rename a comet?", 0.50),
    )
    assert _pairs(relational_pair_cards, *markets) == []


def test_two_names_of_one_city_still_join():
    markets = (
        _market(1, "Will NYC add a ferry?", 0.30),
        _market(2, "Will New York City close a bridge?", 0.50),
    )
    (card,) = _pairs(discover_relational_pair_bundles, *markets)
    assert card["bridge"] == {"kind": "same_city", "name": "New York"}


def test_one_subject_needs_two_fates():
    phone = _market(1, "Will Acme launch a phone by March?", 0.30)
    later = _market(2, "Will Acme launch a phone by June?", 0.50)
    chief = _market(3, "Will Acme lose its chief?", 0.55)
    assert _pairs(discover_relational_pair_bundles, phone, later) == []
    (card,) = _pairs(relational_pair_cards, phone, later)
    assert card["surface_reason"] == "one_fate_at_two_marks"
    (card,) = _pairs(discover_relational_pair_bundles, phone, chief)
    assert card["surface_reason"] == "two_fates_of_one_subject"


def test_only_the_date_or_the_amount_may_differ_for_one_claim():
    same = one_claim_at_two_marks
    assert same("Will it snow 3 inches?", "Will it snow 6 inches?")
    assert same("Bridge open by March?", "Bridge open by June 30, 2020?")
    assert same("Will Acme float by Q3?", "Will Acme float by H1?")
    assert same("Will Rocket9 fly?", "Will Rocket10 fly?")
    assert not same("Will it snow 3 inches?", "Will it rain 3 inches?")
    assert not same("Will it snow?", "Will it snow?")
    # A number inside a name is not a date.
    assert not same("Will Rocket9 fly?", "Will Glider4 fly?")


def test_one_pair_that_cannot_be_compiled_does_not_cost_the_others(monkeypatch):
    compiled = compile_combination_card

    def breaks_on_acme(payload):
        if "acme" in payload["story_key"]:
            raise ValueError("cannot compile")
        return compiled(payload)

    monkeypatch.setattr(cards_module, "compile_combination_card", breaks_on_acme)
    acme = (
        _market(1, "Will Acme launch a phone?", 0.30),
        _market(2, "Will Acme lose its chief?", 0.50),
    )
    (card,) = _pairs(discover_relational_pair_bundles, *acme, HOST, METRO)
    assert {m["market_id"] for m in card["members"]} == {3, 4}


# ── Doors 3 and 4: finished round-ups ───────────────────────────────────────


def _roundup(slug, relations, first_id):
    ids = [first_id, first_id + 1, first_id + 2]
    seen = NOW.isoformat()
    return {
        "type": "bundle",
        "score": 60.0,
        "data": {
            "id": f"roundup:{slug}",
            "kind": "roundup",
            "title": "Three things to watch",
            "member_ids": ids,
            "items": [
                {
                    "type": "futures",
                    "data": {
                        "id": number,
                        "name": f"Outcome {number}",
                        "status": "open",
                        "probability": 0.4,
                        "price_observed_at": seen,
                    },
                }
                for number in ids
            ],
            "collection_ref": {"slug": slug},
            "roundup": {
                "relations": relations,
                "machinery_card": {
                    "slug": slug,
                    "title": "Three things to watch",
                    "rows": [{"label": f"Outcome {number}"} for number in ids],
                },
            },
        },
    }


class _Answers:
    async def execute(self, *_):
        return self

    def all(self):
        return []


class _Broken:
    async def execute(self, *_):
        raise RuntimeError("no database")


def _covered(card):
    return set(card["data"]["member_ids"])


@pytest.mark.asyncio
async def test_a_standing_yardstick_takes_no_seat_and_its_neighbors_stay():
    first = _roundup("sample-cup", ["same_event"], 10)
    last = _roundup("sample-week", ["same_window"], 30)
    cards = [first, _roundup("for-scale-sample", ["yardstick"], 20), last]
    kept = await drop_not_trading_roundup_members(_Answers(), cards, NOW, _covered)
    assert kept == [first, last]


@pytest.mark.asyncio
async def test_a_failed_read_or_a_switch_cannot_let_a_yardstick_in(monkeypatch):
    healthy = _roundup("sample-cup", ["same_event"], 10)
    yardstick = _roundup("for-scale-sample", ["yardstick"], 20)
    # The feed keeps the list it handed over when this read fails.
    cards = [yardstick, healthy]
    with pytest.raises(RuntimeError):
        await drop_not_trading_roundup_members(_Broken(), cards, NOW, _covered)
    assert cards == [healthy]
    monkeypatch.setenv("DISCOVER_HIDE_NOT_TRADING", "false")
    cards = [yardstick, healthy]
    kept = await drop_not_trading_roundup_members(_Broken(), cards, NOW, _covered)
    assert kept == [healthy]


def test_the_promotion_gate_never_promotes_strangers():
    healthy = _roundup("machinery-sample-race", ["same_event", "sibling"], 10)
    strangers = _roundup("machinery-sample-scale", ["yardstick"], 20)
    kept, decisions = filter_machinery_groupings_by_gate([strangers, healthy], now=NOW)
    assert [card["data"]["id"] for card in kept] == [healthy["data"]["id"]]
    assert [(d.public, d.reason, d.detail) for d in decisions] == [
        (False, "game_only", "yardstick"),
        (True, None, None),
    ]


def test_every_round_up_passes_one_of_the_two_doors_before_it_is_seated():
    import inspect

    source = inspect.getsource(rc.add_roundup_feed_items)
    seated = source.index("insert_roundup_feed_items(")
    assert source.index("filter_machinery_groupings_by_gate(") < seated
    assert source.index("await drop_not_trading_roundup_members(") < seated


# ── The card policy ─────────────────────────────────────────────────────────


def _leg(name, chance, **more):
    return policy.CardLeg(
        **{
            "market_id": f"m-{name}",
            "title": f"Will {name} headline the festival?",
            "probability": Decimal(chance),
            "volume_24h": Decimal(500),
            "quality": Decimal("0.9"),
            "story_key": f"story {name}",
            "entities": frozenset({f"subject {name}"}),
            "topic": "entertainment",
            "geography": "us",
            **more,
        }
    )


def _policy_card(*legs):
    return policy.CardCandidate(tuple(legs), Decimal("0.5"))


def test_policy_puzzles_and_strangers_go_to_the_games():
    three = _policy_card(_leg("ash", "0.2"), _leg("birch", "0.4"), _leg("cedar", "0.6"))
    four = _policy_card(*three.legs, _leg("dogwood", "0.8"))
    strangers = _policy_card(_leg("elm", "0.2"), _leg("fir", "0.4"))
    acme = {"entities": frozenset({"Acme"})}
    fates = _policy_card(
        _leg("gum", "0.2", title="Will Acme float?", predicate_family="ipo", **acme),
        _leg("hop", "0.4", title="Will Acme fold?", predicate_family="end", **acme),
    )
    expected = {
        three: Reason.PUZZLE,
        four: Reason.PUZZLE,
        strangers: Reason.NO_BRIDGE,
        fates: Reason.TWO_FATES,
    }
    for card, reason in expected.items():
        assert policy.evaluate_card(card).surface.reason is reason
    refused = policy.evaluate_card(
        _policy_card(_leg("ivy", "0.2"), _leg("jay", "0.21"))
    )
    assert refused.arm is None and refused.surface is None

    # A puzzle needs enough plain pairs beside it, or the policy gives it no slot.
    pairs = [
        _policy_card(_leg(f"kay {n}", "0.2"), _leg(f"lea {n}", "0.4")) for n in range(9)
    ]
    slots = policy.allocate_slots(
        [three, strangers, fates, *pairs], 20, prior_slots=0
    ).slots
    assert {slot.card for slot in slots} == {three, strangers, fates, *pairs}
    assert [slot.card for slot in policy.discover_slots(slots)] == [fates]


@pytest.mark.parametrize("size", [3, 4])
def test_a_puzzle_becomes_a_hidden_chance_card_and_never_a_discover_one(size):
    names = ["ash", "birch", "cedar", "dogwood"][:size]
    combo = _combo("G1_parallel_family", size, form="puzzle")
    card = compile_combination_card(combo)
    assert (card["type"], card["surface"]) == (GAME_CARD_TYPE, "game_only")
    draft = compile_playable_card_draft(
        {
            "draft_id": "sample",
            "prompt_text": "Which is most likely?",
            "category": "culture",
            "options": card["members"],
            "surface": card["surface"],
        },
        mode="game_hidden_odds",
    )
    rows = draft["card"]["preview_rows"]
    assert [row["label"].split()[-1].lower() for row in rows] == names
    assert all(row["percent"] is None for row in rows)


# ── The games keep every card ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "check", [validate_sheet_v3_pair_card, validate_rodeo_pair_card]
)
def test_the_daily_and_the_rodeo_take_a_game_only_pair(check):
    combo = {
        **_combo("G4_cross_arena_marquee"),
        "members": [
            {
                "label": "Cedar Tide wins best picture at the Oscars",
                "probability": 0.55,
                "market_id": 1,
            },
            {
                "label": "Harbor Song wins best song at the Oscars",
                "probability": 0.35,
                "market_id": 2,
            },
        ],
    }
    card = compile_combination_card(combo)
    assert card["surface"] == "game_only"
    template = {
        "kind": "versus",
        "prompt": "Which is more likely?",
        "context": "Two prizes from one night.",
        "options": [
            {"market_id": m["market_id"], "outcome_name": "Yes", "label": m["label"]}
            for m in card["members"]
        ],
    }
    details = {
        m["market_id"]: {"id": m["market_id"], "name": m["label"]}
        for m in card["members"]
    }
    stamp = {key: card[key] for key in ("surface", "surface_reason", "form", "bridge")}
    answers = [
        check(shown, market_details=details, approved_pairs={(1, 2)})
        for shown in (template, {**template, **stamp})
    ]
    assert answers[0] == answers[1] == ("G8", [])


def test_the_games_never_ask_the_discover_rule():
    asked = []
    for folder in ("utils", "tasks", "routes", "services"):
        for path in (BACKEND / "app" / folder).glob("*.py"):
            is_game = re.match(r"guess|rodeo|showdown|fun_|taste_arena", path.name)
            if is_game and "card_surfaces" in path.read_text(encoding="utf-8"):
                asked.append(path.name)
    assert asked == []


def test_every_maker_has_one_name():
    names = [name for name in MAKERS]
    assert len(names) == len(set(names)) == len({name.casefold() for name in names})
    for name, maker in MAKERS.items():
        # A games-only maker is a yardstick. Nothing else is shut out for good.
        assert maker.games_only == (maker.proves is Bridge.YARDSTICK), name


def test_the_stamp_says_who_joins_the_members():
    decision = decide("G2_same_city_state_bridge", 2, bridge_name="  Miami ")
    assert decision.stamp() == {
        "surface": "discover",
        "surface_reason": "shared_place_person_or_moment",
        "form": "pair",
        "bridge": {"kind": "same_city", "name": "Miami"},
    }
    assert replace(decision, bridge_name="").stamp()["bridge"]["name"] is None
