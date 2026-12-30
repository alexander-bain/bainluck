"""#13772: one film's chance at one award show beside its chance at the Oscars.

A reader asked how a film's Best Picture chance at the Oscars compares with its
chance at the Golden Globes or the Critics Choice Awards. The two sets in the
register hold market ids and labels and name no film. The films come from the set
they point at, and each is looked up in the other show's own markets.

Every film, title and number here is made up.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.routes import paired_metrics
from app.services import paired_metric_register
from app.services.paired_metric_register import (
    PAIRED_METRIC_REGISTER_PATH,
    collect_paired_register_market_ids,
    find_paired_set_id_for_market,
    load_live_paired_metric_sets,
    read_paired_metric_register,
)

GLOBES = "award-shows-2027-best-picture-globes"
CRITICS = "award-shows-2027-best-picture-critics"
OSCARS = "oscars-2027-best-picture"
OSCARS_ID, NOMINEES_ID = 6173044, 5165726
DRAMA_ID, COMEDY_ID, CRITICS_ID = 70160308, 70160312, 65536307
OBSERVED = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()

LIGHTS, MILL, COMPASS = "Harbor Lights", "The Quiet Mill", "The Velvet Compass"
LADDERS, UMBRELLA = "Nine Blue Ladders", "The Tin Umbrella"
#: The same film under its first title, as one venue lists it.
COMPASS_ABROAD = "La Brújula de Terciopelo"


def _film(number, name, other_name=None):
    """One film as the older set holds it, with what belongs to its nominee column."""
    return {
        "subject_key": f"film:made-up-{number}",
        "subject": name,
        "detail": f"Director {number}",
        "credit_source": f"tmdb:movie:{number}",
        "art": None,
        "stage_1_market_id": NOMINEES_ID,
        "stage_1_outcome": name,
        "stage_1_polymarket_market_id": 27988771,
        "stage_1_polymarket_outcome": other_name or name,
        "stage_1_probability": 0.99,
        "stage_2_market_id": OSCARS_ID,
        "stage_2_outcome": name,
        "stage_2_probability": 0.99,
    }


@pytest.fixture(autouse=True)
def register(tmp_path, monkeypatch):
    """The two real sets, pointing at a Best Picture set of made-up films."""
    real = json.loads(PAIRED_METRIC_REGISTER_PATH.read_text("utf-8"))["sets"]
    films = [
        _film(1, LIGHTS),
        _film(2, MILL),
        _film(3, COMPASS, COMPASS_ABROAD),
        _film(4, LADDERS),
        _film(5, UMBRELLA),
    ]
    sets = {
        OSCARS: {**real[OSCARS], "title": "Best Picture", "entries": films},
        GLOBES: real[GLOBES],
        CRITICS: real[CRITICS],
    }
    path = tmp_path / "register.json"
    path.write_text(json.dumps({"sets": sets}), "utf-8")
    monkeypatch.setattr(paired_metric_register, "PAIRED_METRIC_REGISTER_PATH", path)


def _market(mid, prices, *, status="open", winner=None):
    return {
        "id": mid,
        "name": f"market {mid}",
        "status": status,
        "source": "kalshi",
        "mutually_exclusive": True,
        "outcomes": [
            {
                "id": mid * 100 + i,
                "name": name,
                "probability": p,
                "observed_at": OBSERVED,
                # An open market says False of a film that is out, and at times of one
                # that is not: only its number tells.
                "is_winner": (name == winner) if winner or not p else None,
            }
            for i, (name, p) in enumerate(prices.items())
        ],
    }


def _over(mid, winner, *losers, price=1.0):
    prices = {winner: price, **{name: 0.0 for name in losers}}
    return _market(mid, prices, status="resolved", winner=winner)


def _world(**changed):
    """The four markets on an ordinary evening before the shows."""
    world = {
        OSCARS_ID: _market(
            OSCARS_ID,
            {LIGHTS: 0.52, MILL: 0.31, COMPASS: 0.08, LADDERS: 0.03, UMBRELLA: None},
        ),
        # Nine Blue Ladders is in the comedy race and stays listed here, at 0.
        DRAMA_ID: _market(DRAMA_ID, {LIGHTS: 0.47, COMPASS_ABROAD: 0.41, LADDERS: 0.0}),
        COMEDY_ID: _market(COMEDY_ID, {LADDERS: 0.55, UMBRELLA: 0.3}),
        CRITICS_ID: _market(CRITICS_ID, {MILL: 0.61, LIGHTS: 0.36, LADDERS: None}),
    }
    names = {"oscars": OSCARS_ID, "drama": DRAMA_ID, "comedy": COMEDY_ID}
    for key, market in changed.items():
        world[names.get(key, CRITICS_ID)] = market
    return world


async def _set(set_id, **changed):
    return (
        await load_live_paired_metric_sets(_world(**changed), set_ids=[set_id])
    ).get(set_id)


def _rows(pset):
    return [
        (e["subject"], e["stage_1_probability"], e["stage_2_probability"])
        for e in pset["entries"]
    ]


# --- the register file itself ----------------------------------------------


@pytest.mark.parametrize(
    "set_id,markets",
    [(GLOBES, {OSCARS_ID, DRAMA_ID, COMEDY_ID}), (CRITICS, {OSCARS_ID, CRITICS_ID})],
)
def test_the_set_holds_ids_and_labels_and_no_film(set_id, markets):
    sets = json.loads(PAIRED_METRIC_REGISTER_PATH.read_text("utf-8"))["sets"]
    pset, lender = sets[set_id], sets[sets[set_id]["entries_from"]]
    assert "entries" not in pset
    written = json.dumps(pset, ensure_ascii=False)
    for film in lender["entries"]:
        for key in (
            "subject",
            "stage_1_outcome",
            "stage_2_outcome",
            "stage_1_polymarket_outcome",
        ):
            assert not film.get(key) or film[key] not in written
    assert lender["stage_2_market"]["id"] == pset["stage_2_market"]["id"] == OSCARS_ID
    assert collect_paired_register_market_ids({set_id: pset}) == markets
    assert pset["stage_1_market"]["id"] in markets - {OSCARS_ID}


@pytest.mark.parametrize("set_id", [GLOBES, CRITICS])
def test_it_takes_every_film_with_all_its_names_and_its_number(set_id):
    sets = read_paired_metric_register(PAIRED_METRIC_REGISTER_PATH)["sets"]
    lent, taken = sets[OSCARS]["entries"], sets[set_id]["entries"]
    assert len(taken) == len(lent) >= 10
    for film, row in zip(lent, taken):
        assert (
            row["credit_source"] == film["credit_source"] and row["art"] == film["art"]
        )
        assert {film["subject"], film["stage_1_outcome"]} <= set(row["names"])
        assert film["stage_1_polymarket_outcome"] in (None, *row["names"])
        # Its chance to be nominated belongs to the other card and stays there.
        assert not [
            key for key in row if key.startswith("stage_1") or "probability" in key
        ]


# --- before the shows ------------------------------------------------------


async def test_the_golden_globes_column_reads_each_film_in_its_own_race():
    pset = await _set(GLOBES)
    assert _rows(pset) == [
        (LIGHTS, 0.47, 0.52),
        (COMPASS, 0.41, 0.08),
        (LADDERS, 0.55, 0.03),
    ]
    assert [e["detail"] for e in pset["entries"]] == [
        "Golden Globes: Drama",
        "Golden Globes: Drama",
        "Golden Globes: Musical or Comedy",
    ]
    assert [e["stage_1_market_id"] for e in pset["entries"]] == [
        DRAMA_ID,
        DRAMA_ID,
        COMEDY_ID,
    ]
    # The nominee market of the older set has no part in this column.
    assert not [e for e in pset["entries"] if e.get("stage_1_polymarket_market_id")]
    assert not [e for e in pset["entries"] if "names" in e]


async def test_a_film_with_two_titles_is_one_film():
    """One show lists it under its first title, the Oscars under the English one."""
    row = next(e for e in (await _set(GLOBES))["entries"] if e["subject"] == COMPASS)
    assert (
        row["stage_1_outcome"] == COMPASS_ABROAD and row["stage_2_outcome"] == COMPASS
    )
    assert row["credit_source"] == "tmdb:movie:3"


async def test_the_title_says_who_leads_at_each_show():
    pset = await _set(CRITICS)
    assert _rows(pset) == [(LIGHTS, 0.36, 0.52), (MILL, 0.61, 0.31)]
    assert [e["detail"] for e in pset["entries"]] == ["Director 1", "Director 2"]
    assert pset["title"] == (
        "The Quiet Mill leads at the Critics Choice Awards, Harbor Lights at the Oscars"
    )
    pset = await _set(CRITICS, critics=_market(CRITICS_ID, {MILL: 0.3, LIGHTS: 0.6}))
    assert pset["title"] == (
        "Harbor Lights leads at both the Critics Choice Awards and the Oscars"
    )


@pytest.mark.parametrize(
    "critics",
    [
        {MILL: 0.451, LIGHTS: 0.449},  # 45% and 45% on the card
        {MILL: 0.3, LIGHTS: 0.2, "A Film The Older Set Does Not Hold": 0.5},
    ],
)
async def test_no_leader_is_claimed_on_a_tie_or_for_a_film_that_is_not_listed(critics):
    pset = await _set(CRITICS, critics=_market(CRITICS_ID, critics))
    assert pset["title"] == "Best Picture: the Critics Choice Awards beside the Oscars"
    assert [e["subject"] for e in pset["entries"]] == [LIGHTS, MILL]


@pytest.mark.parametrize("comedy", [{LADDERS: 0.55}, {LADDERS: 0.0}])
async def test_nobody_leads_at_the_golden_globes_which_have_two_races(comedy):
    """Also when every film on the card is from one of them."""
    pset = await _set(GLOBES, comedy=_market(COMEDY_ID, comedy))
    assert pset["title"] == "Best Picture: the Golden Globes beside the Oscars"
    assert "nominat" not in json.dumps(pset).replace("nominee", "").lower()


async def test_a_film_that_is_out_at_the_first_show_is_not_a_film_at_zero():
    """Not nominated is a leg at 0 that stays in the open market: no row, no "0%"."""
    critics = _market(CRITICS_ID, {MILL: 0.61, LIGHTS: 0.36, COMPASS: 0.0})
    assert COMPASS not in {
        e["subject"] for e in (await _set(CRITICS, critics=critics))["entries"]
    }


async def test_a_film_with_a_chance_in_both_races_is_left_out():
    """Nobody can say which race is meant, so the card does not pick one."""
    drama = _market(DRAMA_ID, {LIGHTS: 0.47, COMPASS: 0.41, LADDERS: 0.02})
    assert [e["subject"] for e in (await _set(GLOBES, drama=drama))["entries"]] == [
        LIGHTS,
        COMPASS,
    ]


@pytest.mark.parametrize("theirs_first", [True, False])
@pytest.mark.parametrize("show", ["drama", "oscars"])
async def test_two_films_with_one_title_in_one_race_are_left_out(show, theirs_first):
    """The other "Harbor Lights" is a second film. Which number is ours? Nobody can say."""
    world = _world()
    market = world[{"drama": DRAMA_ID, "oscars": OSCARS_ID}[show]]
    second = {**market["outcomes"][0], "id": 99, "probability": 0.02}
    market["outcomes"].insert(0 if theirs_first else len(market["outcomes"]), second)
    sets = await load_live_paired_metric_sets(world, set_ids=[GLOBES])
    assert [e["subject"] for e in sets[GLOBES]["entries"]] == [COMPASS, LADDERS]


async def test_one_number_is_no_comparison():
    """The Tin Umbrella has a Globes chance and no Oscars chance: not on the card."""
    assert UMBRELLA not in {e["subject"] for e in (await _set(GLOBES))["entries"]}
    # One film left: no card at all, not a card with one row.
    lonely = _world(oscars=_market(OSCARS_ID, {LIGHTS: 0.52, MILL: None}))
    assert await load_live_paired_metric_sets(lonely, set_ids=[GLOBES, CRITICS]) == {}


@pytest.mark.parametrize("gone", [OSCARS_ID, CRITICS_ID])
async def test_a_missing_or_withdrawn_market_means_no_card(gone):
    world = _world()
    market = world.pop(gone)
    assert await load_live_paired_metric_sets(world, set_ids=[CRITICS]) == {}
    world[gone] = {**market, "status": "withdrawn"}
    assert await load_live_paired_metric_sets(world, set_ids=[CRITICS]) == {}


# --- after a show ----------------------------------------------------------


async def test_losing_the_first_show_is_not_being_out_of_the_oscars():
    """Every client draws ``stage_1_settled_state: "no"`` as "Eliminated"."""
    pset = await _set(CRITICS, critics=_over(CRITICS_ID, MILL, LIGHTS))
    lost, won = pset["entries"]
    assert (lost["subject"], won["subject"]) == (LIGHTS, MILL)
    assert (
        pset["stage_1_settled"] is True and pset["stage_1_settled_yes_label"] == "Won"
    )
    assert won["stage_1_settled_state"] == "yes" and won["stage_2_probability"] == 0.31
    assert (
        lost.get("stage_1_settled_state") is None
        and lost["stage_1_probability"] is None
    )
    assert lost["missing_stage_1_reason"] == "Did not win"
    assert lost["stage_2_probability"] == 0.52
    assert pset["title"] == "Best Picture: the Critics Choice Awards beside the Oscars"


async def test_the_golden_globes_are_over_when_both_races_are():
    halfway = await _set(GLOBES, drama=_over(DRAMA_ID, COMPASS_ABROAD, LIGHTS, LADDERS))
    assert halfway["stage_1_settled"] is False
    assert _rows(halfway) == [(COMPASS, 1.0, 0.08), (LADDERS, 0.55, 0.03)]


@pytest.mark.parametrize("price", [1.0, None])  # a result can come without a number
async def test_after_the_golden_globes_each_winner_has_its_race_and_no_loser_does(
    price,
):
    over = await _set(
        GLOBES,
        drama=_over(DRAMA_ID, COMPASS_ABROAD, LIGHTS, LADDERS, price=price),
        comedy=_over(COMEDY_ID, LADDERS, UMBRELLA, price=price),
    )
    assert over["stage_1_settled"] is True
    said = {
        e["subject"]: (
            e.get("stage_1_settled_state"),
            e.get("missing_stage_1_reason"),
            e["detail"],
        )
        for e in over["entries"]
    }
    assert said == {
        # At 0 in every race that lists it: nothing says which one it was in.
        LIGHTS: (None, "Did not win", "Director 1"),
        COMPASS: ("yes", None, "Golden Globes: Drama"),
        # Listed in both races, and the winner of one.
        LADDERS: ("yes", None, "Golden Globes: Musical or Comedy"),
    }


async def test_the_title_names_the_oscars_winner_and_nothing_else():
    pset = await _set(CRITICS, oscars=_over(OSCARS_ID, LIGHTS, MILL))
    assert pset["title"] == "Harbor Lights wins Best Picture at the Oscars"


# --- where a reader finds them ---------------------------------------------


def test_the_other_shows_pages_open_the_comparison_and_the_oscars_page_keeps_its_own():
    for market_id, set_id in (
        (DRAMA_ID, GLOBES),
        (COMEDY_ID, GLOBES),
        (CRITICS_ID, CRITICS),
        (OSCARS_ID, OSCARS),
        (NOMINEES_ID, OSCARS),
    ):
        assert (
            find_paired_set_id_for_market(market_id, PAIRED_METRIC_REGISTER_PATH)
            == set_id
        )


async def test_the_oscars_answer_keeps_them_out_of_nominated_and_wins():
    nominees = _market(NOMINEES_ID, {LIGHTS: 0.9, MILL: 0.8, COMPASS: 0.7})
    answer = await paired_metrics.list_paired_metrics(
        ceremony="oscars", set_id=None, db={**_world(), NOMINEES_ID: nominees}
    )
    assert [s["set_id"] for s in answer["sets"]] == [OSCARS] and answer["count"] == 1
    assert [s["set_id"] for s in answer["across_shows"]] == [GLOBES, CRITICS]


async def test_a_set_that_is_not_about_two_shows_is_unchanged():
    """The same loss in a nominee market is still "Not nominated", crossed out."""
    nominees = _market(
        NOMINEES_ID,
        {LIGHTS: 1.0, MILL: 1.0, COMPASS: 0.0},
        status="resolved",
        winner=LIGHTS,
    )
    world = {**_world(), NOMINEES_ID: nominees}
    pset = (await load_live_paired_metric_sets(world, set_ids=[OSCARS]))[OSCARS]
    states = {e["subject"]: e.get("stage_1_settled_state") for e in pset["entries"]}
    assert states[LIGHTS] == "yes" and states[COMPASS] == "no"
    assert "missing_stage_1_reason" not in pset["entries"][0]
    assert pset["title"] == "Harbor Lights leads Best Picture"
