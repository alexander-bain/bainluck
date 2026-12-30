"""A refused comparison, staged for review without the contenders whose own quotes failed.

#16673: one stale quote among a group's contenders refused the whole group. Staging
forms the rest into a review card. These tests hold the two halves of that promise:
the rest still passes every check a complete group passes, and no reader's card,
count or order changes. Invented books only. No clock or network dependency.
"""

import inspect
import random
from copy import deepcopy
from datetime import timedelta
from itertools import permutations

import pytest

from app.routes import discover_comparisons as route
from app.utils import discover_cu_catalog as catalog
from app.utils import discover_cu_machinery as machinery
from app.utils.discover_cu_machinery import MAX_AGE, build_cu_comparisons
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import MARKET_SHAPE_METADATA_KEY
from tests.fixtures.visual_comparisons_16554.cu_machinery_replay import staged_report
from tests.test_discover_cu_machinery_16673 import (
    ENTITIES,
    NAMES,
    NOW,
    TEAMS,
    build,
    leg,
    market,
    sample,
)


def stage(rows, reserved=()):
    return build_cu_comparisons(
        rows, ENTITIES, TEAMS, as_of=NOW, reserved_market_ids=reserved, stage_partial=True
    )


def ladder():
    """Five contenders, three rungs each. Market ``10 * contender + rung``."""
    return sample()[:15]


def podium():
    """Three venue fields, first to third, the same five contenders in each."""
    return sample()[15:18]


def of(rows, contender):
    return [m for m in rows if m["id"] // 10 == contender]


def age(m, hours, option=0):
    m["outcomes"][option]["last_updated"] = NOW - timedelta(hours=hours)


def option_of(m, contender):
    return next(o for o in m["outcomes"] if o["name"] == NAMES[contender - 1])


def named(rows):
    """Titles that print their contender's exact name, as the venues' titles do."""
    for m in rows:
        m["name"] = f"{NAMES[m['id'] // 10 - 1]} " + m["name"]
    return rows


def shown(card):
    return {row["entity_id"] for row in card["rows"]}


# ---------------------------------------------------------------- off unless asked


@pytest.mark.parametrize("contender", [1, 3, 5])
@pytest.mark.parametrize("rung", [0, 1, 2])
def test_nothing_is_staged_unless_asked_and_no_card_or_count_changes(contender, rung):
    rows = sample()
    age(of(rows, contender)[rung], 13)
    plain, asked = build(rows), stage(rows)
    assert plain.staged == [] and not plain.staged_rejections
    assert asked.cards == plain.cards
    assert [c["cu"] for c in plain.cards] == ["field", "podium"]
    assert asked.group_rejections == plain.group_rejections == {"quote_age": 1}
    assert asked.market_rejections == plain.market_rejections
    assert asked.candidates == plain.candidates == 3
    assert asked.artwork == plain.artwork and asked.displayed == plain.displayed


def test_a_complete_group_is_a_card_and_is_never_staged():
    rows = sample()
    result = stage(rows)
    assert result.cards == build(rows).cards and len(result.cards) == 3
    assert result.staged == [] and not result.staged_rejections


def test_the_readers_route_never_asks_for_staging():
    # Live auto-surfacing stays off: neither the route nor its catalog reader can stage.
    for module in (route, catalog):
        assert "stage_partial" not in inspect.getsource(module)
        assert "staged" not in inspect.getsource(module)
    rows = ladder()
    age(rows[0], 13)
    assert catalog.cu_additions((rows, ENTITIES, TEAMS, ()), [], NOW) == []


# ------------------------------------------------------- one contender's own fault


def test_one_stale_quote_withholds_its_contender_whole_and_stages_the_rest():
    rows = ladder()
    age(rows[1], 13)  # the middle rung of the first contender
    before = deepcopy(rows)
    result = stage(rows)
    assert rows == before
    assert not result.cards and result.group_rejections == {"quote_age": 1}
    (card,) = result.staged
    assert card["cu"] == "threshold" and len(card["columns"]) == 3
    assert shown(card) == {2, 3, 4, 5}
    # Every rung of the withheld contender is gone, the fresh ones too.
    assert not {"10", "11", "12"} & set(card["market_ids"])
    assert len(card["market_ids"]) == 12
    assert card["review"] == {
        "state": "staged",
        "blocked_by": "quote_age",
        "compared": 4,
        "compared_entity_ids": [2, 3, 4, 5],
        "compared_market_ids": [str(i * 10 + j) for i in range(2, 6) for j in range(3)],
        "withheld": [
            {
                "entity_id": 1,
                "name": "Lakehaven",
                "reason": "stale_quote",
                "unsent_quotes": [],
                "market_ids": ["10", "11", "12"],
                "outcome_ids": ["1001", "1101", "1201"],
            }
        ],
    }
    # What is shown is each market's own stored number, in its own row.
    cells = {str(o["id"]): o for m in rows for o in m["outcomes"]}
    for row in card["rows"]:
        for mid, oid, p in zip(
            row["cell_markets"], row["outcome_ids"], row["probabilities"], strict=True
        ):
            assert str(cells[oid]["market_id"]) == mid
            assert cells[oid]["name"] == row["name"]
            assert cells[oid]["current_probability"] == p
    assert stage(rows[::-1]).staged == result.staged


def test_a_staged_card_names_no_leader():
    # The withheld contender has no usable price and may lead any column.
    rows = ladder()
    complete = build(rows).cards[0]
    assert all(high is not None for high in complete["field_highs"])
    age(rows[0], 13)
    (card,) = stage(rows).staged
    assert card["field_highs"] == [None, None, None]


@pytest.mark.parametrize(
    "patch",
    [
        {"current_probability": None},
        {"current_yes_bid": None},
        {"current_yes_ask": None},
        {"current_probability": None, "current_yes_bid": None, "current_yes_ask": None},
    ],
)
def test_a_missing_price_withholds_its_contender(patch):
    rows = ladder()
    rows[4]["outcomes"][0].update(patch)  # the second contender
    result = stage(rows)
    assert not result.cards and result.group_rejections == {"missing_quote": 1}
    (card,) = result.staged
    assert shown(card) == {1, 3, 4, 5}
    (left_out,) = card["review"]["withheld"]
    assert (left_out["entity_id"], left_out["reason"]) == (2, "missing_probability")
    assert card["review"]["blocked_by"] == "missing_quote"


def two_sided(rows):
    """Each claim as a venue's Yes and No, the No side priced as the rest."""
    for m in rows:
        yes = m["outcomes"][0]
        yes["name"] = "Yes"
        p = 1 - yes["current_probability"]
        m["outcomes"].append(
            {
                **yes,
                "id": yes["id"] + 50,
                "external_id": yes["external_id"] + "-no",
                "name": "No",
                "current_probability": p,
                "current_yes_bid": p - 0.02,
                "current_yes_ask": p + 0.02,
            }
        )
    return rows


def test_a_two_sided_claim_missing_one_side_withholds_its_contender():
    rows = two_sided(ladder())
    assert len(build(rows).cards) == 1
    rows[6]["outcomes"][1]["last_updated"] = NOW - timedelta(hours=40)  # the No side
    (card,) = stage(rows).staged
    assert shown(card) == {1, 2, 4, 5}
    (left_out,) = card["review"]["withheld"]
    assert left_out["reason"] == "stale_quote"
    assert len(left_out["outcome_ids"]) == 6 and left_out["market_ids"] == ["30", "31", "32"]


def test_the_twelve_hour_line_is_where_it_was():
    rows = ladder()
    rows[0]["outcomes"][0]["last_updated"] = NOW - MAX_AGE + timedelta(seconds=1)
    result = stage(rows)
    assert len(result.cards) == 1 and not result.staged
    rows[0]["outcomes"][0]["last_updated"] = NOW - MAX_AGE
    result = stage(rows)
    assert not result.cards
    assert result.staged[0]["review"]["withheld"][0]["reason"] == "stale_quote"
    # Nothing staged carries a quote the line refuses.
    assert result.staged[0]["oldest_quote"] == NOW.isoformat()


def test_several_faults_are_each_named_once():
    rows = ladder() + of(_sixth_and_seventh(), 6) + of(_sixth_and_seventh(), 7)
    entities = _seven()
    age(of(rows, 1)[0], 13)
    age(of(rows, 1)[2], 30)
    of(rows, 4)[1]["outcomes"][0]["current_probability"] = None
    result = build_cu_comparisons(
        rows, entities, TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
    )
    (card,) = result.staged
    assert card["review"]["compared"] == 5
    assert [(w["entity_id"], w["reason"]) for w in card["review"]["withheld"]] == [
        (1, "stale_quote"),
        (4, "missing_probability"),
    ]
    assert shown(card) == {2, 3, 5, 6, 7}


def _seven():
    extra = {
        i: dict(
            id=i,
            canonical_name=name,
            kind="team",
            source_team_id=i + 100,
            sport_key="fiction",
            slug=None,
            external_ref=None,
        )
        for i, name in ((6, "Corran Flats"), (7, "Wend Harbor"))
    }
    return {**ENTITIES, **extra}


def _sixth_and_seventh():
    rows = []
    for i, name, curve in (
        (6, "Corran Flats", (0.61, 0.37, 0.21)),
        (7, "Wend Harbor", (0.52, 0.35, 0.12)),
    ):
        for j, p in enumerate(curve):
            m = market(i * 10 + j, 10 + j * 2)
            leg(m, 1, p)
            m["outcomes"][0]["name"] = name
            rows.append(m)
    return rows


def _eight():
    return {
        **_seven(),
        8: dict(
            id=8,
            canonical_name="Harrow Point",
            kind="team",
            source_team_id=108,
            sport_key="fiction",
            slug=None,
            external_ref=None,
        ),
    }


def _eighth(curve=(0.50, 0.30, 0.10)):
    rows = []
    for j, p in enumerate(curve):
        m = market(80 + j, 10 + j * 2)
        leg(m, 1, p)
        m["outcomes"][0]["name"] = "Harrow Point"
        rows.append(m)
    return rows


def eight_with_the_eighth_stale(seventh_first=0.52):
    """Eight contenders, the eighth stale: seven are compared and the table draws six.

    The seventh's first rung is ``seventh_first``. At 0.52 it is the row left undrawn;
    at 0.58 it has passed the third contender (0.56), which is left undrawn instead.
    """
    rows = [*ladder(), *_sixth_and_seventh(), *_eighth()]
    first = of(rows, 7)[0]["outcomes"][0]
    first.update(
        current_probability=seventh_first,
        current_yes_bid=seventh_first - 0.02,
        current_yes_ask=seventh_first + 0.02,
    )
    age(of(rows, 8)[1], 13)
    result = build_cu_comparisons(
        rows, _eight(), TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
    )
    (card,) = result.staged
    return card


def test_a_staged_card_records_the_whole_comparison_and_not_only_the_rows_it_draws():
    """The Checker's case on #16973. The table has room for six rows, and which six
    moves with the prices. What is compared does not: the record of it is the same
    before and after a contender passes another into the rows."""
    before, crossed = eight_with_the_eighth_stale(), eight_with_the_eighth_stale(0.58)
    assert shown(before) == {1, 2, 3, 4, 5, 6} and shown(crossed) == {1, 2, 4, 5, 6, 7}
    assert before["market_ids"] != crossed["market_ids"]
    for card in (before, crossed):
        review = card["review"]
        assert review["compared"] == 7 and len(card["rows"]) == 6
        assert review["compared_entity_ids"] == [1, 2, 3, 4, 5, 6, 7]
        assert review["compared_market_ids"] == [
            str(i * 10 + j) for i in range(1, 8) for j in range(3)
        ]
        assert set(card["market_ids"]) < set(review["compared_market_ids"])
        assert [w["entity_id"] for w in review["withheld"]] == [8]
        assert not {"80", "81", "82"} & set(review["compared_market_ids"])
    assert before["review"] == crossed["review"]


def test_a_podiums_whole_comparison_is_its_fields_and_the_contenders_kept():
    rows = podium()
    age(rows[1], 13, option=2)
    (card,) = stage(rows).staged
    review = card["review"]
    assert review["compared_market_ids"] == sorted(card["market_ids"], key=int)
    assert review["compared_entity_ids"] == sorted(shown(card)) and review["compared"] == 4


@pytest.mark.parametrize(
    "blank, unsent",
    [
        (("current_yes_bid",), ["current_yes_bid"]),
        (("current_yes_ask",), ["current_yes_ask"]),
        (("current_probability",), ["current_probability"]),
        (("current_yes_bid", "current_probability"), ["current_yes_bid", "current_probability"]),
    ],
)
def test_a_card_says_which_quotes_the_venue_did_not_send(blank, unsent):
    """A blank bid beside a probability is an incomplete quote. The reason staging gives
    is the same one ("missing_probability"), so the record says which quotes are blank."""
    rows = ladder()
    for quote in blank:
        of(rows, 5)[1]["outcomes"][0][quote] = None
    (card,) = stage(rows).staged
    (left_out,) = card["review"]["withheld"]
    assert left_out["reason"] == "missing_probability"
    assert left_out["unsent_quotes"] == unsent


def test_the_unsent_quotes_are_each_contenders_own():
    rows = [*ladder(), *_sixth_and_seventh()]
    age(of(rows, 4)[0], 13)
    of(rows, 5)[2]["outcomes"][0]["current_yes_ask"] = None
    (card,) = build_cu_comparisons(
        rows, _seven(), TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
    ).staged
    assert [
        (w["entity_id"], w["reason"], w["unsent_quotes"]) for w in card["review"]["withheld"]
    ] == [(4, "stale_quote", []), (5, "missing_probability", ["current_yes_ask"])]


# ------------------------------------------------------------------ the exact name


@pytest.mark.parametrize("titles", [1, 3])
def test_a_title_without_its_exact_name_withholds_that_contender_only(titles):
    rows = named(ladder())
    assert len(build(rows).cards) == 1
    for m in of(rows, 5)[:titles]:
        m["name"] = m["name"].replace("Aster Vale ", "")
    result = stage(rows)
    assert not result.cards and sum(result.group_rejections.values()) == 1
    (card,) = result.staged
    assert shown(card) == {1, 2, 3, 4}
    (left_out,) = card["review"]["withheld"]
    assert (left_out["entity_id"], left_out["reason"]) == (5, "inexact_name")
    assert left_out["market_ids"] == ["50", "51", "52"]
    assert not {"50", "51", "52"} & set(card["market_ids"])


def test_a_stale_quote_is_named_before_an_inexact_title():
    rows = named(ladder())
    for m in of(rows, 5):
        m["name"] = m["name"].replace("Aster Vale ", "")
    age(of(rows, 5)[2], 13)
    for order in (rows, rows[::-1]):
        (card,) = stage(order).staged
        assert [w["reason"] for w in card["review"]["withheld"]] == ["stale_quote"]
        # The whole group's veto is what blocked it, in whatever order the rows came.
        assert card["review"]["blocked_by"] == "mixed_wording"


@pytest.mark.parametrize(
    "old,new", [("wins", "home wins"), ("Juniper Bay", "Juniper Bay Reserves")]
)
def test_a_different_wording_that_prints_the_name_still_stops_the_group(old, new):
    rows = named(ladder())
    for m in of(rows, 2):
        m["name"] = m["name"].replace(old, new)
    age(rows[0], 13)
    result = stage(rows)
    assert not result.cards and not result.staged
    assert sum(result.staged_rejections.values()) == 1
    assert "mostly_withheld" not in result.staged_rejections


def test_titles_that_name_nobody_are_judged_by_their_shared_wording_as_before():
    rows = ladder()
    assert not any(name in m["name"] for m in rows for name in NAMES)
    age(rows[0], 13)
    (card,) = stage(rows).staged
    assert [w["reason"] for w in card["review"]["withheld"]] == ["stale_quote"]


# ------------------------------------------------- everything else stops the group


@pytest.mark.parametrize(
    "patch,reason",
    [
        ({"current_yes_bid": 0.50, "current_yes_ask": 0.75}, "wide_spread"),
        ({"current_yes_bid": 0.70}, "bad_book"),
        ({"current_probability": float("nan")}, "bad_quote"),
        ({"is_winner": True}, "settled"),
        ({"resolution_source": "api_settlement"}, "settled"),
        ({"market_id": 300}, "wrong_outcome"),
        ({"status": "closed"}, "settled"),
    ],
)
def test_any_other_fault_still_refuses_the_whole_group(patch, reason):
    rows = ladder()
    rows[0]["outcomes"][0].update(patch)
    age(rows[4], 13)  # a second contender is plainly stale as well
    result = stage(rows)
    assert not result.cards and not result.staged
    assert result.staged_rejections == {reason: 1}


def test_a_market_that_is_not_live_still_refuses_the_whole_group():
    rows = ladder()
    rows[0]["resolution_date"] = NOW - timedelta(minutes=1)
    age(rows[4], 13)
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"closed": 1}


def test_the_rest_must_still_be_a_falling_curve():
    rows = ladder()
    age(rows[0], 13)
    # The second contender's middle rung is priced above its lowest one.
    rows[4]["outcomes"][0].update(
        current_probability=0.80, current_yes_bid=0.78, current_yes_ask=0.82
    )
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"non_monotone": 1}


def test_the_rest_must_still_hold_every_rung():
    rows = ladder()
    age(rows[0], 13)
    del rows[4]
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"missing_rung": 1}


@pytest.mark.parametrize("contender,name", [(1, "Lakehaven"), (4, "Port Marlow")])
def test_an_unbound_sibling_of_any_contender_still_vetoes_the_group(contender, name):
    # The first contender is the stale one. Its own unbound rung stops the rest as well.
    rows = named(ladder())
    age(rows[0], 13)
    assert len(stage(rows).staged) == 1
    stray = market(contender * 10 + 3, 16)
    stray["name"] = f"{name} wins 16 2032"
    stray["market_metadata"] = {}
    result = stage(rows + [stray])
    assert result.group_rejections == {"unbound_sibling": 1}
    assert not result.staged and result.staged_rejections == {"unbound_sibling": 1}


@pytest.mark.parametrize("split", [1, 5])
def test_a_curve_split_across_link_batches_is_not_staged_in_parts(split):
    # One rung was linked by another batch: the stale contender's own, or a fresh one's.
    rows = ladder()
    age(rows[0], 13)
    of(rows, split)[2]["market_metadata"]["cu_entity_links"]["batch"] = "another"
    result = stage(rows)
    assert not result.cards and not result.staged
    assert result.group_rejections == {"split_curve": 2}
    assert result.staged_rejections == {"split_curve": 2}


def test_a_nameless_contenders_unbound_sibling_or_split_curve_still_stops_the_group():
    # The fifth contender's titles do not print its name, so it would be withheld.
    def nameless():
        rows = named(ladder())
        for m in of(rows, 5):
            m["name"] = m["name"].replace("Aster Vale ", "")
        return rows

    assert len(stage(nameless()).staged) == 1
    rows = nameless()
    stray = market(53, 16)
    stray["name"] = "wins 16 2032"
    stray["market_metadata"] = {}
    result = stage(rows + [stray])
    assert result.group_rejections == {"unbound_sibling": 1}
    assert not result.staged and result.staged_rejections == {"unbound_sibling": 1}
    rows = nameless()
    of(rows, 5)[2]["market_metadata"]["cu_entity_links"]["batch"] = "another"
    result = stage(rows)
    assert result.group_rejections == {"split_curve": 2}
    assert not result.staged and result.staged_rejections == {"split_curve": 2}


def monthly(rows):
    """The same ladder over one month. No table reads the titles of such a period:
    only the wording check does."""
    for m in rows:
        frame = m["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]
        frame.update(horizon_kind="monthly", window_date="2032-03")
        m["name"] = m["name"].replace("2032", "in March 2032")
    return rows


def test_a_stale_contenders_title_is_still_read_where_no_table_reads_titles():
    rows = monthly(named(ladder()))
    assert build(rows).cards[0]["title"] == "Wins · 2032-03"
    for m in of(rows, 1):
        m["name"] = m["name"].replace("wins", "home wins")
    age(of(rows, 1)[1], 13)
    for order in _orders(rows, of(rows, 1)):
        result = stage(order)
        assert not result.cards and not result.staged
        assert result.staged_rejections == {"mixed_wording": 1}
    # Worded as the rest are, the same stale contender is withheld and the rest staged.
    rows = monthly(named(ladder()))
    age(of(rows, 1)[1], 13)
    assert shown(stage(rows).staged[0]) == {2, 3, 4, 5}


def test_a_stale_contenders_title_is_still_read_with_the_rest():
    # Stale, and worded differently: staleness does not excuse it from the wording.
    for old, new in (("wins", "home wins"), ("division", "league")):
        rows = named(ladder())
        for m in rows:
            m["name"] = m["name"].replace("wins", "division 3 wins")
        assert len(build(rows).cards) == 1
        for m in of(rows, 1):
            m["name"] = m["name"].replace(old, new)
        age(of(rows, 1)[1], 13)
        for order in _orders(rows, of(rows, 1)):
            result = stage(order)
            assert not result.cards and not result.staged
            assert sum(result.staged_rejections.values()) == 1
            assert "mostly_withheld" not in result.staged_rejections


def test_a_stale_contender_on_another_rung_is_a_rung_missing_from_the_group():
    # Every kept title holds 14 twice. The stale contender's only rung is a 10.
    rows = [m for m in named(ladder()) if m["id"] % 10 == 2]
    for m in rows:
        m["name"] = m["name"].replace("wins", "division 14 wins")
    assert build(rows).group_rejections == {"ambiguous_rung": 1}
    mine = market(10, 10)
    leg(mine, 1, 0.68)
    mine["name"] = "Lakehaven division 14 wins 10 2032"
    rows[0] = mine
    age(mine, 13)
    result = stage(rows)
    assert not result.cards and not result.staged
    assert result.staged_rejections == {"missing_rung": 1}


def test_a_group_with_no_contender_at_fault_is_refused_for_its_first_reason():
    rows = named(ladder())
    stray = market(13, 16)
    stray["name"] = "Lakehaven wins 16 2032"
    stray["market_metadata"] = {}
    result = stage(rows + [stray])
    assert result.group_rejections == {"unbound_sibling": 1}
    assert not result.staged and result.staged_rejections == {"unbound_sibling": 1}


def test_a_card_that_withholds_nobody_is_never_staged():
    # Handed a complete, healthy group, staging refuses it for the reason it was given.
    rows = ladder()
    groups = {}
    for m in rows:
        key, level, subjects = machinery._bind(m, ENTITIES)
        groups.setdefault(key, []).append((m, level, subjects))
    ((key, entries),) = groups.items()
    assert machinery._table(key, entries, ENTITIES, NOW, set())["cu"] == "threshold"
    with pytest.raises(machinery.Rejected, match="^reserved$"):
        machinery._stage(key, entries, groups, [], ENTITIES, NOW, set(), "reserved", None)


def test_a_card_that_withholds_only_a_nameless_title_keeps_the_reason_it_was_given():
    rows = named(ladder())
    for m in of(rows, 1):
        m["name"] = m["name"].removeprefix("Lakehaven ")
    groups = {}
    for m in rows:
        key, level, subjects = machinery._bind(m, ENTITIES)
        groups.setdefault(key, []).append((m, level, subjects))
    ((key, entries),) = groups.items()
    card = machinery._stage(key, entries, groups, [], ENTITIES, NOW, set(), "reserved", None)
    assert shown(card) == {2, 3, 4, 5}
    assert card["review"]["blocked_by"] == "reserved"
    assert [w["reason"] for w in card["review"]["withheld"]] == ["inexact_name"]


# ------------------------------------------- the order things come in decides nothing

_SECOND_FAULTS = {
    "bad_book": {"current_yes_bid": 0.99},
    "wide_spread": {"current_yes_bid": 0.01, "current_yes_ask": 0.99},
    "settled": {"is_winner": True},
}


def _orders(rows, moved):
    """Every order of the ``moved`` rows among themselves, the others left in place."""
    places = [rows.index(m) for m in moved]
    for order in permutations(moved):
        out = list(rows)
        for place, m in zip(places, order, strict=True):
            out[place] = m
        yield out
        yield out[::-1]


@pytest.mark.parametrize("contender", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("reason", ["bad_book", "wide_spread", "settled", "closed"])
def test_a_second_fault_on_a_stale_contender_refuses_the_group_in_every_order(contender, reason):
    for stale_at, other_at in permutations(range(3), 2):
        rows = ladder()
        mine = of(rows, contender)
        age(mine[stale_at], 13)
        if reason == "closed":
            mine[other_at]["resolution_date"] = NOW - timedelta(minutes=1)
        else:
            mine[other_at]["outcomes"][0].update(_SECOND_FAULTS[reason])
        for order in _orders(rows, mine):
            result = stage(order)
            assert not result.cards and not result.staged
            assert result.staged_rejections == {reason: 1}


@pytest.mark.parametrize("contender", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("reason", ["bad_book", "wide_spread", "settled"])
def test_a_second_fault_in_a_stale_contenders_other_rank_refuses_the_podium(contender, reason):
    for stale_at, other_at in permutations(range(3), 2):
        rows = podium()
        option_of(rows[stale_at], contender)["last_updated"] = NOW - timedelta(hours=13)
        option_of(rows[other_at], contender).update(_SECOND_FAULTS[reason])
        for order in _orders(rows, rows):
            for options in (False, True):
                if options:
                    order = [{**m, "outcomes": m["outcomes"][::-1]} for m in order]
                result = stage(order)
                assert not result.cards and not result.staged
                assert result.staged_rejections == {reason: 1}


def test_a_closed_rank_refuses_the_podium_wherever_the_stale_option_is():
    for stale_at, closed_at in permutations(range(3), 2):
        rows = podium()
        option_of(rows[stale_at], 2)["last_updated"] = NOW - timedelta(hours=13)
        rows[closed_at]["resolution_date"] = NOW - timedelta(minutes=1)
        for order in _orders(rows, rows):
            result = stage(order)
            assert not result.staged and result.staged_rejections == {"closed": 1}


@pytest.mark.parametrize("contender", [1, 3, 5])
def test_a_stale_quote_and_a_missing_price_give_one_reason_in_every_order(contender):
    seen = set()
    for stale_at, unpriced_at in permutations(range(3), 2):
        rows = ladder()
        mine = of(rows, contender)
        age(mine[stale_at], 13)
        mine[unpriced_at]["outcomes"][0]["current_probability"] = None
        for order in _orders(rows, mine):
            (card,) = stage(order).staged
            (left_out,) = card["review"]["withheld"]
            assert (left_out["entity_id"], left_out["reason"]) == (contender, "stale_quote")
            assert card["review"]["blocked_by"] == "quote_age"
            seen.add(repr(card))
    assert len(seen) == 1
    rows = podium()
    option_of(rows[2], contender)["current_yes_ask"] = None
    option_of(rows[0], contender)["last_updated"] = NOW - timedelta(hours=13)
    cards = {repr(stage(order).staged) for order in _orders(rows, rows)}
    assert len(cards) == 1 and "'reason': 'stale_quote'" in cards.pop()


@pytest.mark.parametrize("stale", ["Yes", "No"])
@pytest.mark.parametrize("reason", ["bad_book", "wide_spread", "settled"])
def test_the_other_side_of_a_stale_pair_is_still_read(stale, reason):
    # One market, two sides: one is stale, the other has a fault that refuses the group.
    for flipped in (False, True):
        rows = two_sided(ladder())
        yes, no = rows[6]["outcomes"]
        old, other = (yes, no) if stale == "Yes" else (no, yes)
        old["last_updated"] = NOW - timedelta(hours=13)
        other.update(_SECOND_FAULTS[reason])
        if flipped:
            rows[6]["outcomes"].reverse()
        result = stage(rows)
        assert not result.staged and result.staged_rejections == {reason: 1}


def test_stale_only_stages_the_same_card_in_every_order():
    for contender in range(1, 6):
        for rung in range(3):
            rows = ladder()
            mine = of(rows, contender)
            age(mine[rung], 13)
            cards = {repr(stage(order).staged) for order in _orders(rows, mine)}
            assert len(cards) == 1 and cards != {"[]"}
            rows = podium()
            option_of(rows[rung], contender)["last_updated"] = NOW - timedelta(hours=13)
            cards = {repr(stage(order).staged) for order in _orders(rows, rows)}
            assert len(cards) == 1 and cards != {"[]"}


# ------------------------------------ a fault of its own excuses that one check only


def two_sided_on(source):
    """``two_sided(ladder())`` as that venue stores a pair: Polymarket mirrors the book."""
    rows = two_sided(ladder())
    for m in rows:
        m["source"] = source
        if source == "polymarket":
            yes, no = m["outcomes"]
            no.update(
                current_probability=1 - yes["current_probability"],
                current_yes_bid=1 - yes["current_yes_ask"],
                current_yes_ask=1 - yes["current_yes_bid"],
            )
    return rows


def disagree(m, source):
    """The No side quoted so the two sides cannot both be right. Each book is still valid."""
    no = m["outcomes"][1]
    shift = 0.06 if source == "kalshi" else 0.03
    for quote in ("current_yes_bid", "current_probability", "current_yes_ask"):
        no[quote] = round(no[quote] + shift, 4)


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
def test_each_venues_pair_rule_is_met_by_the_invented_pairs(source):
    rows = two_sided_on(source)
    assert len(build(rows).cards) == 1
    disagree(rows[1], source)
    assert build(rows).group_rejections == {"inconsistent_pair": 1}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("contender", [1, 2, 3, 4, 5])
def test_a_fresh_pair_that_disagrees_refuses_the_group_though_another_rung_is_stale(
    source, contender
):
    for stale_at, other_at in permutations(range(3), 2):
        for side in (0, 1):
            rows = two_sided_on(source)
            mine = of(rows, contender)
            age(mine[stale_at], 13, option=side)
            disagree(mine[other_at], source)
            for order in _orders(rows, mine):
                result = stage(order)
                assert not result.cards and not result.staged
                assert result.staged_rejections == {"inconsistent_pair": 1}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
def test_a_stale_pair_that_disagrees_refuses_the_group(source):
    # The same market: one side stale, and the two sides do not agree.
    for side in (0, 1):
        rows = two_sided_on(source)
        disagree(rows[4], source)
        age(rows[4], 13, option=side)
        for order in (rows, rows[::-1]):
            result = stage(order)
            assert not result.staged and result.staged_rejections == {"inconsistent_pair": 1}


def _spoil(option, reason, also):
    """Six points either side of the probability is too wide. A bid above the ask is crossed."""
    chance = option["current_probability"]
    low, high = (-0.06, 0.06) if reason == "wide_spread" else (0.01, -0.01)
    option.update(current_yes_bid=round(chance + low, 4), current_yes_ask=round(chance + high, 4))
    option.update(also)


@pytest.mark.parametrize("reason", ["wide_spread", "bad_book"])
@pytest.mark.parametrize(
    "also",
    [
        {},
        {"last_updated": NOW - timedelta(hours=13)},
        {"current_probability": None},
        {"last_updated": NOW - timedelta(hours=13), "current_probability": None},
    ],
    ids=["fresh", "stale", "unpriced", "stale and unpriced"],
)
def test_a_stale_stamp_or_a_missing_probability_hides_no_wide_or_crossed_book(reason, also):
    for contender in range(1, 6):
        for rung in range(3):
            rows = ladder()
            _spoil(of(rows, contender)[rung]["outcomes"][0], reason, also)
            for order in (rows, rows[::-1]):
                result = stage(order)
                assert not result.cards and not result.staged
                assert result.staged_rejections == {reason: 1}
            rows = podium()
            _spoil(option_of(rows[rung], contender), reason, also)
            for order in (rows, rows[::-1]):
                result = stage(order)
                assert not result.staged and result.staged_rejections == {reason: 1}


def test_the_checkers_two_quotes():
    # The first quote of the ladder is 0.66 / 0.68 / 0.70.
    for book, reason in (
        ({"current_yes_bid": 0.60, "current_yes_ask": 0.72}, "wide_spread"),
        ({"current_yes_bid": 0.78, "current_yes_ask": 0.70}, "bad_book"),
    ):
        for also in ({"last_updated": NOW - timedelta(hours=13)}, {"current_probability": None}):
            rows = ladder()
            rows[0]["outcomes"][0].update({**book, **also})
            result = stage(rows)
            assert not result.staged and result.staged_rejections == {reason: 1}


_UNSENT = [
    ("current_yes_bid",),
    ("current_probability",),
    ("current_yes_ask",),
    ("current_yes_bid", "current_probability"),
    ("current_probability", "current_yes_ask"),
    ("current_yes_bid", "current_yes_ask"),
    ("current_yes_bid", "current_probability", "current_yes_ask"),
]


@pytest.mark.parametrize("unsent", _UNSENT, ids=["+".join(q[8:] for q in u) for u in _UNSENT])
@pytest.mark.parametrize("stale", [False, True])
def test_quotes_a_venue_did_not_send_withhold_their_contender_and_nothing_more(unsent, stale):
    # Whatever is missing, alone or behind a stale stamp, the rest is still staged.
    for source in ("kalshi", "polymarket"):
        for side in (0, 1, None):
            rows = ladder() if side is None else two_sided_on(source)
            option = rows[7]["outcomes"][side or 0]
            option.update(dict.fromkeys(unsent))
            if stale:
                option["last_updated"] = NOW - timedelta(hours=40)
            (card,) = stage(rows).staged
            (left_out,) = card["review"]["withheld"]
            assert left_out["entity_id"] == 3
            assert left_out["reason"] == ("stale_quote" if stale else "missing_probability")
            assert shown(card) == {1, 2, 4, 5}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("stale", [False, True])
def test_the_quotes_that_were_sent_must_still_agree_across_the_pair(source, stale):
    # No probability on either side. The bids and asks that were sent do not add up.
    for at in (0, 7, 14):
        rows = two_sided_on(source)
        disagree(rows[at], source)
        for option in rows[at]["outcomes"]:
            option["current_probability"] = None
            if stale:
                option["last_updated"] = NOW - timedelta(hours=40)
        result = stage(rows)
        assert not result.staged and result.staged_rejections == {"inconsistent_pair": 1}


def test_a_stale_contenders_curve_must_still_fall():
    rows = ladder()
    mine = of(rows, 2)
    # Its middle rung is stale, and priced above its lowest one.
    mine[1]["outcomes"][0].update(
        current_probability=0.80, current_yes_bid=0.78, current_yes_ask=0.82
    )
    age(mine[1], 13)
    for order in _orders(rows, mine):
        result = stage(order)
        assert not result.staged and result.staged_rejections == {"non_monotone": 1}
    # An unsent ask on that rung changes nothing: the bid and the probability it did
    # send still do not fall.
    mine[1]["outcomes"][0]["current_yes_ask"] = None
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"non_monotone": 1}


@pytest.mark.parametrize("unsent", _UNSENT, ids=["+".join(q[8:] for q in u) for u in _UNSENT])
@pytest.mark.parametrize("contender", [1, 3, 5])
def test_an_unsent_quote_on_one_rung_hides_no_curve_between_the_others(unsent, contender):
    # The first and last rungs are whole, and the last is priced above the first.
    for missing_at, a, b in ((1, 0, 2), (0, 1, 2), (2, 0, 1)):
        rows = ladder()
        mine = of(rows, contender)
        high, low = mine[a]["outcomes"][0], mine[b]["outcomes"][0]
        for quote in ("current_yes_bid", "current_probability", "current_yes_ask"):
            high[quote], low[quote] = low[quote], high[quote]
        assert build(rows).group_rejections == {"non_monotone": 1}
        mine[missing_at]["outcomes"][0].update(dict.fromkeys(unsent))
        for order in _orders(rows, mine):
            result = stage(order)
            assert not result.cards and not result.staged
            assert result.staged_rejections == {"non_monotone": 1}


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
def test_an_unpriced_contenders_curve_is_read_on_the_side_the_table_prints(source):
    # Its No side comes first, and rises from rung to rung as its Yes side falls.
    rows = two_sided_on(source)
    mine = of(rows, 3)
    for m in mine:
        m["outcomes"].reverse()
    mine[1]["outcomes"][0]["current_probability"] = None
    (card,) = stage(rows).staged
    assert shown(card) == {1, 2, 4, 5}
    # And a Yes side that does not fall is still refused, wherever it sits in the pair.
    high, low = mine[0]["outcomes"], mine[2]["outcomes"]
    mine[0]["outcomes"], mine[2]["outcomes"] = low, high
    for o in (*high, *low):
        o["market_id"] = mine[2]["id"] if o in high else mine[0]["id"]
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"non_monotone": 1}


def test_a_quote_sent_on_the_unpriced_rung_must_fall_with_the_rest():
    # No probability on the middle rung, and its bid is above the first rung's bid.
    rows = ladder()
    mine = of(rows, 4)
    mine[1]["outcomes"][0].update(
        current_probability=None, current_yes_bid=0.70, current_yes_ask=0.72
    )
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"non_monotone": 1}
    # Sent where it should be, the same contender is withheld and the rest staged.
    mine[1]["outcomes"][0].update(current_yes_bid=0.37, current_yes_ask=0.41)
    (card,) = stage(rows).staged
    assert shown(card) == {1, 2, 3, 5}


@pytest.mark.parametrize("fault", ["unpriced", "nameless"])
def test_a_contender_with_an_unsent_quote_or_a_nameless_title_must_still_hold_every_rung(fault):
    def spoiled():
        rows = named(ladder())
        mine = of(rows, 5)
        if fault == "unpriced":
            mine[0]["outcomes"][0]["current_probability"] = None
        else:
            for m in mine:
                m["name"] = m["name"].replace("Aster Vale ", "")
        return rows, mine

    rows, mine = spoiled()
    assert shown(stage(rows).staged[0]) == {1, 2, 3, 4}
    rows.remove(mine[2])
    for order in (rows, rows[::-1]):
        result = stage(order)
        assert not result.staged and result.staged_rejections == {"missing_rung": 1}
    rows, mine = spoiled()
    twin = deepcopy(mine[1])
    twin.update(id=59, external_id="arbitrary-59")
    twin["outcomes"][0].update(id=5901, market_id=59, external_id="x-59-5")
    for order in (rows + [twin], [twin] + rows):
        result = stage(order)
        assert not result.staged
        assert set(result.staged_rejections) <= {"duplicate_rung", "unbound_sibling", "split_curve"}
        assert sum(result.staged_rejections.values()) == 1


def test_a_nameless_contenders_curve_must_still_fall():
    rows = named(ladder())
    mine = of(rows, 5)
    for m in mine:
        m["name"] = m["name"].replace("Aster Vale ", "")
    high, low = mine[0]["outcomes"][0], mine[2]["outcomes"][0]
    for quote in ("current_yes_bid", "current_probability", "current_yes_ask"):
        high[quote], low[quote] = low[quote], high[quote]
    for order in _orders(rows, mine):
        result = stage(order)
        assert not result.staged and result.staged_rejections == {"non_monotone": 1}


@pytest.mark.parametrize("contender", [1, 2, 3, 4, 5])
@pytest.mark.parametrize(
    "elsewhere",
    [
        {"current_probability": None},
        {"current_yes_bid": None},
        {"current_yes_bid": None, "current_probability": None, "current_yes_ask": None},
        {"last_updated": NOW - timedelta(hours=13)},
        {"last_updated": NOW - timedelta(hours=13), "current_probability": None},
    ],
    ids=["no probability", "no bid", "no quote", "stale", "stale and no probability"],
)
def test_a_ranks_sent_bids_still_take_their_room_when_another_rank_is_unpriced(
    contender, elsewhere
):
    # One rank's five bids add up to more than one. Every one of them was sent.
    for full_at, other_at in permutations(range(3), 2):
        rows = podium()
        option = option_of(rows[full_at], contender)
        for quote in ("current_yes_bid", "current_probability", "current_yes_ask"):
            option[quote] = round(option[quote] + 0.14, 4)
        assert build(rows).group_rejections == {"impossible_podium": 1}
        option_of(rows[other_at], contender).update(elsewhere)
        for order in _orders(rows, rows):
            result = stage(order)
            assert not result.cards and not result.staged
            assert result.staged_rejections == {"impossible_podium": 1}


def test_the_checkers_rank_of_one_point_oh_four():
    rows = podium()
    option_of(rows[0], 1).update(
        current_yes_bid=0.48, current_probability=0.50, current_yes_ask=0.52
    )
    assert build(rows).group_rejections == {"impossible_podium": 1}
    option_of(rows[1], 1)["current_probability"] = None
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"impossible_podium": 1}


def test_a_contenders_sent_bids_across_the_ranks_still_cannot_pass_certainty():
    # 0.45 + 0.35 + 0.30 across the three ranks, and the middle one has no probability.
    rows = podium()
    for m, p in zip(rows, (0.45, 0.35, 0.30), strict=True):
        option_of(m, 1).update(current_probability=p, current_yes_bid=p - 0.02, current_yes_ask=p)
    option_of(rows[1], 1)["current_probability"] = None
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"impossible_podium": 1}


def test_an_unsent_bid_takes_no_room():
    # The same podium with nothing out of place: an unsent bid is not counted as one.
    for unsent in ({"current_yes_bid": None}, {"current_probability": None}):
        for rank in range(3):
            rows = podium()
            option_of(rows[rank], 1).update(unsent)
            (card,) = stage(rows).staged
            assert shown(card) == {2, 3, 4, 5}
            assert card["review"]["withheld"][0]["reason"] == "missing_probability"


def test_a_stale_contender_must_still_hold_every_rung():
    rows = ladder()
    age(rows[0], 13)
    del rows[2]
    for order in (rows, rows[::-1]):
        result = stage(order)
        assert not result.staged and result.staged_rejections == {"missing_rung": 1}


def test_a_stale_contender_still_takes_its_room_on_the_podium():
    rows = podium()
    # One contender is bid above certainty across the three ranks, and one rank is stale.
    for m, p in zip(rows, (0.45, 0.35, 0.30), strict=True):
        option_of(m, 1).update(current_probability=p, current_yes_bid=p - 0.02, current_yes_ask=p)
    assert build(rows).group_rejections == {"impossible_podium": 1}
    option_of(rows[1], 1)["last_updated"] = NOW - timedelta(hours=13)
    for order in _orders(rows, rows):
        result = stage(order)
        assert not result.staged and result.staged_rejections == {"impossible_podium": 1}


def test_nothing_healed_is_ever_shown():
    # The stamp and the filled quotes exist only to ask the book. No card carries them.
    rows = two_sided_on("polymarket")
    rows[7]["outcomes"][0].update(current_probability=None, last_updated=NOW - timedelta(hours=40))
    age(rows[0], 20)
    age(rows[4], 3)  # a kept contender's quote, three hours old and fresh
    before = deepcopy(rows)
    (card,) = stage(rows).staged
    assert rows == before
    assert shown(card) == {2, 4, 5}
    assert card["oldest_quote"] == (NOW - timedelta(hours=3)).isoformat()
    assert card["expires_at"] == (NOW + timedelta(hours=9)).isoformat()
    cells = {str(o["id"]): o for m in rows for o in m["outcomes"]}
    for row in card["rows"]:
        for oid, p in zip(row["outcome_ids"], row["probabilities"], strict=True):
            assert cells[oid]["current_probability"] == p
    # The podium too: a stale option restamped to ask about it is not on the card.
    rows = podium()
    option_of(rows[0], 4)["last_updated"] = NOW - timedelta(hours=30)
    option_of(rows[2], 1)["last_updated"] = NOW - timedelta(hours=2)
    (card,) = stage(rows).staged
    assert shown(card) == {1, 2, 3, 5}
    assert card["oldest_quote"] == (NOW - timedelta(hours=2)).isoformat()


# ------------------------------------------------ the whole group, before anyone is left out


def ladder_of_fields():
    """The same five contenders and three rungs as three venue fields, one per rung."""
    rows = []
    for j, level in enumerate((10, 12, 14)):
        m = market(80 + j, level, "wins", "gte", True)
        for i, curve in enumerate(
            (
                (0.68, 0.44, 0.23),
                (0.77, 0.41, 0.15),
                (0.56, 0.48, 0.22),
                (0.64, 0.39, 0.27),
                (0.59, 0.43, 0.18),
            ),
            1,
        ):
            leg(m, i, curve[j])
        rows.append(m)
    return rows


def without_contender(m, contender):
    """A field that does not list this contender at all: no option and no link."""
    m["outcomes"] = [o for o in m["outcomes"] if o["name"] != NAMES[contender - 1]]
    links = m["market_metadata"]["cu_entity_links"]
    links["options"] = [i for i in links["options"] if i != contender]


_ELSEWHERE = {
    "stale": {"last_updated": NOW - timedelta(hours=13)},
    "unpriced": {"current_probability": None},
    "no quote": {"current_yes_bid": None, "current_probability": None, "current_yes_ask": None},
}


def test_the_field_ladder_is_a_card_and_stages_without_a_stale_contender():
    rows = ladder_of_fields()
    (card,) = build(rows).cards
    assert card["cu"] == "field" and len(card["columns"]) == 3
    option_of(rows[1], 2)["last_updated"] = NOW - timedelta(hours=13)
    (card,) = stage(rows).staged
    assert shown(card) == {1, 3, 4, 5}


@pytest.mark.parametrize("contender", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("fault", list(_ELSEWHERE))
@pytest.mark.parametrize("shape", [podium, ladder_of_fields])
def test_a_contender_missing_from_one_field_is_a_rank_missing_from_the_group(
    shape, fault, contender
):
    for missing_at, other_at in permutations(range(3), 2):
        rows = shape()
        without_contender(rows[missing_at], contender)
        assert build(rows).group_rejections == {"missing_rung": 1}
        option_of(rows[other_at], contender).update(_ELSEWHERE[fault])
        for order in _orders(rows, rows):
            result = stage(order)
            assert not result.cards and not result.staged
            assert result.staged_rejections == {"missing_rung": 1}


@pytest.mark.parametrize("contender", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("fault", list(_ELSEWHERE))
def test_a_field_ladders_curve_must_fall_for_the_contender_about_to_be_left_out(fault, contender):
    # Its last rung is priced above its first, and its middle quote is the faulty one.
    rows = ladder_of_fields()
    first, last = option_of(rows[0], contender), option_of(rows[2], contender)
    for quote in ("current_yes_bid", "current_probability", "current_yes_ask"):
        last[quote] = round(first[quote] + 0.02, 4)
    assert build(rows).group_rejections == {"non_monotone": 1}
    option_of(rows[1], contender).update(_ELSEWHERE[fault])
    for order in _orders(rows, rows):
        result = stage(order)
        assert not result.cards and not result.staged
        assert result.staged_rejections == {"non_monotone": 1}


@pytest.mark.parametrize("fault", ["clean", *_ELSEWHERE])
@pytest.mark.parametrize("contender", [1, 2, 3, 4, 5])
def test_a_rung_only_one_contender_holds_is_missing_for_the_rest(fault, contender):
    # The third rung is kept for one contender and left out for the other four.
    rows = [m for m in ladder() if m["id"] % 10 != 2 or m["id"] // 10 == contender]
    mine = of(rows, contender)
    assert len(mine) == 3 and len(rows) == 11
    if fault != "clean":
        mine[1]["outcomes"][0].update(_ELSEWHERE[fault])
    for order in (rows, rows[::-1], *_orders(rows, mine)):
        result = stage(order)
        assert not result.cards and not result.staged
        assert result.staged_rejections == {"missing_rung": 1}


def test_two_fields_on_one_rung_are_a_rung_held_twice():
    rows = ladder_of_fields()
    twin = deepcopy(rows[1])
    twin.update(id=89, external_id="arbitrary-89")
    for o in twin["outcomes"]:
        o.update(id=o["id"] + 700, market_id=89, external_id=o["external_id"] + "-twin")
    option_of(rows[0], 3)["last_updated"] = NOW - timedelta(hours=13)
    result = stage(rows + [twin])
    assert not result.staged and result.staged_rejections == {"duplicate_rung": 1}


@pytest.mark.parametrize("fault", list(_ELSEWHERE))
@pytest.mark.parametrize("shape", [ladder, podium, ladder_of_fields])
def test_an_option_filed_under_two_markets_refuses_the_group_though_its_contender_is_left_out(
    shape, fault
):
    rows = shape()
    option = rows[1]["outcomes"][0]
    option.update(_ELSEWHERE[fault])
    assert len(stage(rows).staged) == 1
    # A market of no group at all holds an option with the same number.
    stray = market(990, 3)
    stray.update(name="Elsewhere entirely", group_id="elsewhere", market_metadata={})
    leg(stray, 1, 0.5)
    stray["outcomes"][0]["id"] = option["id"]
    for order in (rows + [stray], [stray] + rows):
        result = stage(order)
        assert not result.cards and not result.staged
        assert result.staged_rejections == {"duplicate_leg": 1}


@pytest.mark.parametrize("fault", list(_ELSEWHERE))
def test_two_contenders_of_one_name_refuse_the_group_though_one_is_left_out(fault):
    entities = deepcopy(ENTITIES)
    entities[5]["canonical_name"] = entities[4]["canonical_name"]
    rows = ladder()
    for m in of(rows, 5):
        m["outcomes"][0]["name"] = entities[5]["canonical_name"]

    def run(order):
        return build_cu_comparisons(
            order, entities, TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
        )

    assert run(rows).group_rejections == {"ambiguous_name": 1}
    of(rows, 5)[1]["outcomes"][0].update(_ELSEWHERE[fault])
    for order in (rows, rows[::-1]):
        result = run(order)
        assert not result.cards and not result.staged
        assert result.staged_rejections == {"ambiguous_name": 1}


# ---------------------------------------------------------- how much may be withheld


@pytest.mark.parametrize("stale,staged", [((1,), 1), ((1, 2), 1), ((1, 2, 3), 0)])
def test_more_contenders_are_compared_than_withheld(stale, staged):
    rows = ladder()
    for contender in stale:
        age(of(rows, contender)[0], 13)
    result = stage(rows)
    assert len(result.staged) == staged
    if not staged:
        assert result.staged_rejections == {"mostly_withheld": 1}
    else:
        assert result.staged[0]["review"]["compared"] == 5 - len(stale)


def test_half_withheld_is_too_many():
    rows = ladder() + of(_sixth_and_seventh(), 6)
    for contender in (1, 2, 6):
        age(of(rows, contender)[1], 13)
    result = build_cu_comparisons(
        rows, _seven(), TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
    )
    assert not result.staged and result.staged_rejections == {"mostly_withheld": 1}


def test_three_contenders_are_still_the_fewest_a_comparison_has():
    rows = [m for m in ladder() if m["id"] // 10 <= 4]
    age(rows[0], 13)
    assert len(stage(rows).staged) == 1
    rows = [m for m in ladder() if m["id"] // 10 <= 3]
    age(rows[0], 13)
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"too_few_entities": 1}


# --------------------------------------------------------- it takes nothing from a card


def test_a_staged_card_never_uses_a_reserved_market():
    rows = ladder()
    age(rows[0], 13)
    result = stage(rows, reserved=["31"])
    assert not result.staged
    assert result.market_rejections == {"reserved": 1}
    # The third contender's reserved rung is an unbound sibling of the rest.
    assert sum(result.staged_rejections.values()) == 1


def test_complete_cards_come_first_and_keep_their_markets():
    rows = sample()
    age(rows[0], 13)
    result = stage(rows)
    assert [c["cu"] for c in result.cards] == ["field", "podium"]
    (card,) = result.staged
    served = {mid for c in result.cards for mid in c["market_ids"]}
    assert served.isdisjoint(card["market_ids"])
    assert "review" not in result.cards[0] and "review" not in result.cards[1]
    # Its rows carry artwork like any other table's.
    assert all("entity_art" in row for row in card["rows"])
    assert result.artwork == build(rows).artwork


# ------------------------------------------------------------------- venue fields


def test_a_podium_without_one_stale_contender_is_staged_in_every_rank():
    rows = podium()
    age(rows[1], 13, option=rows[1]["outcomes"].index(option_of(rows[1], 4)))
    before = deepcopy(rows)
    result = stage(rows)
    assert rows == before
    assert not result.cards and result.group_rejections == {"quote_age": 1}
    (card,) = result.staged
    assert card["cu"] == "podium" and card["columns"] == ["#1", "#2", "#3"]
    assert shown(card) == {1, 2, 3, 5}
    assert card["market_ids"] == ["61", "62", "63"]
    assert card["field_highs"] == [None, None, None]
    (left_out,) = card["review"]["withheld"]
    assert (left_out["name"], left_out["reason"]) == ("Port Marlow", "stale_quote")
    # No market is withheld whole: its option is, in each of the three fields.
    assert left_out["market_ids"] == []
    assert left_out["outcome_ids"] == ["6104", "6204", "6304"]
    withheld_options = set(left_out["outcome_ids"])
    for row in card["rows"]:
        assert withheld_options.isdisjoint(row["outcome_ids"])
    assert stage(rows[::-1]).staged == result.staged


def test_a_plain_field_without_one_unpriced_option_is_staged():
    (field,) = sample()[18:]
    option_of(field, 2)["current_probability"] = None
    result = stage([field])
    assert result.group_rejections == {"missing_quote": 1}
    (card,) = result.staged
    assert card["cu"] == "field" and shown(card) == {1, 3, 4, 5}
    assert card["review"]["withheld"][0]["reason"] == "missing_probability"


def test_the_staged_ranks_must_still_share_each_contenders_room():
    rows = podium()
    age(rows[0], 13, option=rows[0]["outcomes"].index(option_of(rows[0], 5)))
    # One contender is bid above certainty across the three ranks.
    for m, p in zip(rows, (0.45, 0.35, 0.30), strict=True):
        option_of(m, 1).update(current_probability=p, current_yes_bid=p - 0.02, current_yes_ask=p)
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"impossible_podium": 1}


def test_a_field_the_venue_proved_exhaustive_is_one_book_and_is_never_split():
    (field,) = sample()[18:]
    field["market_metadata"][MARKET_SHAPE_METADATA_KEY] = dict(
        exhaustive=True, expected_winners=1, outcome_relation="competitors", outcome_count=5
    )
    for option, cents in zip(field["outcomes"], (33, 26, 18, 14, 9), strict=True):
        option.update(
            current_yes_bid=(cents - 1) / 100,
            current_probability=cents / 100,
            current_yes_ask=(cents + 1) / 100,
        )
    assert len(build([field]).cards) == 1
    option_of(field, 2)["last_updated"] = NOW - timedelta(hours=13)
    result = stage([field])
    assert not result.cards and not result.staged
    assert result.staged_rejections == {"proved_field_is_one_book": 1}


def test_an_option_that_matches_no_linked_contender_still_stops_the_field():
    rows = podium()
    age(rows[0], 13)
    option_of(rows[2], 3)["name"] += " Jr"
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"option_identity": 1}


@pytest.mark.parametrize("twin", [3, 5])
@pytest.mark.parametrize(
    "fault", [{"last_updated": NOW - timedelta(hours=13)}, {"current_probability": None}]
)
def test_a_repeated_option_still_stops_the_field(twin, fault):
    # Whether its twin is a kept option or the withheld one, stale or unpriced.
    rows = podium()
    option_of(rows[1], 5).update(fault)
    assert len(stage(rows).staged) == 1
    option_of(rows[1], 2)["external_id"] = option_of(rows[1], twin)["external_id"]
    result = stage(rows)
    assert not result.staged and result.staged_rejections == {"wrong_outcome": 1}


_NOT_OPTIONS = {
    "one None": lambda legs: [None],
    "None": lambda legs: None,
    "none at all": lambda legs: [],
    "an empty option": lambda legs: [{}],
    "a number": lambda legs: [1],
    "text": lambda legs: "abc",
    "zero": lambda legs: 0,
    "a mapping": lambda legs: {"a": 1},
    "a list inside": lambda legs: [[]],
    "an option with no number": lambda legs: [{"id": None}],
    "None before the options": lambda legs: [None, *legs],
    "None after the options": lambda legs: [*legs, None],
    "options with no quotes": lambda legs: [{"id": o["id"], "name": o["name"]} for o in legs],
}
_SHAPES = {
    "sample": lambda: sample(),
    "ladder": lambda: ladder(),
    "pairs": lambda: two_sided(ladder()),
    "podium": lambda: podium(),
    "field ladder": lambda: ladder_of_fields(),
}


@pytest.mark.parametrize("broken", list(_NOT_OPTIONS))
@pytest.mark.parametrize("shape", list(_SHAPES))
def test_a_market_whose_options_are_not_options_is_refused_and_never_stops_the_pass(
    shape, broken
):
    """The Checker's input check on 3e14de566b, and its neighbours. Staging read a
    market's options before its book did, so `outcomes = [None]` raised where the
    readers' pass records `missing_legs`. Every shape here, on the first, middle and
    last market of every kind of group: nothing raises, nothing is staged, and the
    readers' cards and counts are the ones the pass without staging gives."""
    count = len(_SHAPES[shape]())
    for at in sorted({0, count // 2, count - 1}):
        rows = _SHAPES[shape]()
        rows[at]["outcomes"] = _NOT_OPTIONS[broken](rows[at]["outcomes"])
        plain = build(deepcopy(rows))
        result = stage(rows)
        assert result.cards == plain.cards
        assert result.group_rejections == plain.group_rejections
        assert result.market_rejections == plain.market_rejections
        assert not result.staged


def test_a_market_with_no_options_key_at_all_is_refused_too():
    for make in _SHAPES.values():
        rows = make()
        del rows[-1]["outcomes"]
        plain = build(deepcopy(rows))
        result = stage(rows)
        assert (result.cards, result.group_rejections) == (plain.cards, plain.group_rejections)
        assert not result.staged


def test_the_checkers_own_case_keeps_two_cards_and_records_missing_legs():
    rows = sample()
    rows[0]["outcomes"] = [None]
    result = stage(rows)
    assert len(result.cards) == 2 and not result.staged
    assert result.group_rejections == {"missing_legs": 1}
    assert result.staged_rejections == {"missing_legs": 1}


# ------------------------------------ a fault of its own never rescues a refused group

_BASES = {
    "ladder": ladder,
    "named": lambda: named(ladder()),
    "monthly": lambda: monthly(named(ladder())),
    "pairs": lambda: two_sided(ladder()),
    "kalshi pairs": lambda: two_sided_on("kalshi"),
    "polymarket pairs": lambda: two_sided_on("polymarket"),
    "podium": podium,
    "field ladder": ladder_of_fields,
}
_QUOTED = ("current_yes_bid", "current_probability", "current_yes_ask")
_OWN_FAULTS = {
    "stale": {"last_updated": NOW - timedelta(hours=13)},
    "unpriced": {"current_probability": None},
    "no bid": {"current_yes_bid": None},
    "no ask": {"current_yes_ask": None},
    "no quote": dict.fromkeys(_QUOTED),
}


def _contender(m, option):
    return m["id"] // 10 if m["market_type"] == "claim" else NAMES.index(option["name"]) + 1


def _refuse(rng, rows):
    """One thing that refuses the whole group, wherever it is put. Returns the options
    whose quotes are now the evidence of it: clearing one of those is a different book,
    not a hidden one. ``None`` when the thing does not fit these rows."""
    fields = rows[0]["market_type"] != "claim"
    m = rng.choice(rows)
    option = rng.choice(m["outcomes"])
    here = {o["id"] for o in m["outcomes"]}
    everywhere = {o["id"] for row in rows for o in row["outcomes"]}
    kinds = "rung contender crossed wide settled closed not_live rising full identity filed twice"
    kind = rng.choice(kinds.split())
    if kind == "rung" and not fields:
        # One contender alone keeps this rung: it is missing for all the others.
        rows[:] = [row for row in rows if row["id"] % 10 != m["id"] % 10 or row is m]
        return set()
    if kind == "contender":
        if fields:
            without_contender(m, _contender(m, option))
        else:
            rows.remove(m)
        return set()
    if kind in ("crossed", "wide"):
        _spoil(option, "bad_book" if kind == "crossed" else "wide_spread", {})
        return here
    if kind == "settled":
        option["is_winner"] = True
        return here
    if kind == "closed":
        m["resolution_date"] = NOW - timedelta(minutes=1)
        return here
    if kind == "not_live":
        m["status"] = "closed"
        return here
    if kind == "rising" and "ranking" not in m["name"]:
        mine = sorted(
            (
                (row["id"], o)
                for row in rows
                for o in (row["outcomes"] if fields else row["outcomes"][:1])
                if _contender(row, o) == _contender(m, option)
            ),
            key=lambda found: found[0],
        )
        chance = round(mine[0][1]["current_probability"] + 0.03, 4)
        mine[-1][1].update(
            current_probability=chance, current_yes_bid=chance - 0.02, current_yes_ask=chance + 0.02
        )
        return everywhere
    if kind == "full" and "ranking" in m["name"]:
        for quote in _QUOTED:
            option[quote] = round(option[quote] + 0.14, 4)
        return everywhere
    if kind == "identity" and len(m["outcomes"]) > 1:
        m["outcomes"][1]["external_id"] = m["outcomes"][0]["external_id"]
        return here
    if kind == "filed" and len(rows) > 1:
        other = rng.choice([row for row in rows if row is not m])
        rng.choice(other["outcomes"])["id"] = option["id"]
        return everywhere
    if kind == "twice" and len(m["outcomes"]) == 2 and m["outcomes"][0]["name"] == "Yes":
        disagree(m, m["source"])
        return everywhere
    return None


@pytest.mark.parametrize("seed", range(8))
def test_a_fault_of_its_own_never_turns_a_refused_group_into_a_staged_one(seed):
    """The rule behind every review finding on #16673, asked of invented groups at random.

    A group refused for something that is the whole group's (a missing rung, a crossed
    book, a curve that rises, a rank with no room) stays refused when a contender's
    quote is also aged, or was also not sent. In whatever order the rows come.
    """
    rng = random.Random(seed)
    checked = 0
    for _ in range(90):
        rows = rng.choice(list(_BASES.values()))()
        evidence = _refuse(rng, rows)
        if evidence is None:
            continue
        clean = stage(deepcopy(rows))
        assert clean.cards == build(deepcopy(rows)).cards
        if clean.cards or clean.staged:
            # Not refused after all: a podium keeps its room without one contender.
            continue
        refused = dict(clean.staged_rejections)
        said = []
        for _ in range(rng.choice((1, 1, 2, 3))):
            option = rng.choice(rng.choice(rows)["outcomes"])
            fault = rng.choice(list(_OWN_FAULTS))
            if option["id"] in evidence:
                fault = "stale"
            option.update(_OWN_FAULTS[fault])
            said.append((option["id"], fault))
        rng.shuffle(rows)
        for order in (rows, [{**m, "outcomes": m["outcomes"][::-1]} for m in rows[::-1]]):
            result = stage(deepcopy(order))
            assert not result.cards and not result.staged, (refused, said)
            assert result.staged_rejections == refused, said
        checked += 1
    assert checked > 60


# --------------------------------------------------------------- the offline replay


def test_the_replay_counts_what_was_staged_without_a_title_or_a_name():
    rows = sample()
    age(rows[0], 13)
    result = stage(rows)
    reserved = ["900", "901"]
    report = staged_report(result, reserved, NOW)
    assert report["staged_cards"] == 1 and report["staged_markets"] == 12
    (entry,) = report["staged"]
    assert entry == {
        "shape": "threshold",
        "columns": 3,
        "blocked_by": "quote_age",
        "compared": 4,
        "rows_shown": 4,
        "leaders_named": 0,
        "withheld": {"stale_quote": 1},
        "withheld_markets": [10, 11, 12],
        "withheld_options": 3,
        "oldest_quote_hours": 0.0,
    }
    assert not any(name in str(report) for name in NAMES)
    result.staged[0]["field_highs"] = [0.77, None, 0.27]
    assert staged_report(result, reserved, NOW)["staged"][0]["leaders_named"] == 2
    with pytest.raises(ValueError):
        staged_report(result, [result.staged[0]["market_ids"][0]], NOW)
