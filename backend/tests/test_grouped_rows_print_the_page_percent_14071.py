"""A row on a grouped card prints the whole percent that its own page prints (#14071).

Each of these cards rounded the chance for itself. A yes-or-no page shares 100 between
its two answers and gives the spare point to No, so a Yes at 79.5% read 80% on the card
and 79% on the page it opens. The middle of a one-cent spread is a half per cent, so
that was an everyday price. A page with a price for Yes alone has nothing to share, and
rounds as usual: 80%.
"""

from datetime import timedelta

import pytest

from app.utils.awards_category_roundup import golden_globes_best_picture
from app.utils.graded_card import rendered_duel_percents, rendered_percent
from app.utils.outcome_display import normalize_display_probs
from app.utils.roundup_containers import RoundupMembers
from app.utils.same_deadline_board import select_same_deadline_board
from app.utils.sibling_family import rt_scores_this_week, snow_first_flakes_2026
from app.utils.subject_sequence import select_subject_sequence
from app.utils.yardstick_pair import (
    FOR_SCALE_SNOW_IN_DC_DEFINITION,
    build_yardstick_pair_producer,
)
from tests import test_field_leaders_11949 as films_test
from tests import test_same_deadline_board as by_date
from tests import test_sibling_family as family
from tests import test_subject_sequence_12232 as sequence
from tests import test_yardstick_pair as yardstick

HALVES = [0.355, 0.385, 0.425, 0.505, 0.565, 0.645, 0.795]


#: What a market can hold for its No: a price, a row without one, or no row at all.
UNPRICED, ABSENT = "a No without a price", "no row for No"


def on_the_page(yes: float, no: float | str) -> tuple[int, ...]:
    """The whole percents of a yes-or-no page, from the page's own functions."""
    rows = [{"id": 1, "name": "Yes", "probability": yes}]
    if no != ABSENT:
        no = None if no == UNPRICED else no
        rows.append({"id": 2, "name": "No", "probability": no})
    normalize_display_probs(rows, mutually_exclusive=True, field_complete=True)
    # An answer without a served percent rounds its own chance on the website.
    return tuple(
        row.get("rendered_percent") or rendered_percent(row["probability"])
        for row in rows
        if row["probability"] is not None
    )


def price(market: dict, yes: float, no: float | str | None = None) -> None:
    no = round(1 - yes, 6) if no is None else no
    if no == ABSENT:
        market["outcomes"] = [o for o in market["outcomes"] if o["name"] == "Yes"]
    for outcome in market["outcomes"]:
        chance = None if no == UNPRICED else no
        outcome["probability"] = yes if outcome["name"] == "Yes" else chance


def by_a_date(yes: float, no: float | str | None = None) -> RoundupMembers:
    markets = by_date._live_december_31_markets()
    for market in markets[:4]:
        price(market, yes, no)
    return select_same_deadline_board(
        markets, deadline=markets[1]["resolution_date"][:10], now=by_date.FIXED_NOW
    )


async def siblings(yes: float, no: float | str | None = None) -> RoundupMembers:
    pool = family._live_snow_pool()
    for market in pool:
        if market["id"] in (
            60087431,
            60087427,
            60087426,
            60087435,
        ):  # the first cities shown
            price(market, yes, no)
    return await snow_first_flakes_2026(pool, now=family.NOW_NOV_3)


async def for_scale(yes: float, no: float | str | None = None) -> RoundupMembers:
    make = yardstick._make_binary_market
    pool = [
        make(60104328, "Will it snow in Washington, DC?", yes, category="weather"),
        make(60880786, "Will Gavin Newsom announce a Presidential run?", yes),
    ]  # fmt: skip
    for market in pool:
        price(market, yes, no)
    producer = build_yardstick_pair_producer(
        FOR_SCALE_SNOW_IN_DC_DEFINITION, now=yardstick.NOW_NOV_4
    )
    return await producer.produce(pool)


@pytest.mark.parametrize("yes", HALVES)
@pytest.mark.parametrize("card", [by_a_date, siblings, for_scale])
async def test_a_yes_on_a_half_per_cent_reads_as_on_its_page(card, yes):
    made = card(yes)
    members = made if isinstance(made, RoundupMembers) else await made
    assert isinstance(members, RoundupMembers), members

    rows = [row for row in members.rows if row["probability"] == yes]
    assert rows, "the card shows the price this test set"
    page = on_the_page(yes, round(1 - yes, 6))
    assert {row["rendered_percent"] for row in rows} == {page[0]}
    behind = [
        member["card"]["top_outcomes"]
        for member in members.members
        if member["card"]["top_outcomes"]
        and member["card"]["top_outcomes"][0]["probability"] == yes
    ]
    assert behind
    for outcomes in behind:
        assert tuple(outcome["rendered_percent"] for outcome in outcomes) == page


@pytest.mark.parametrize("no", [UNPRICED, ABSENT])
@pytest.mark.parametrize("yes", HALVES)
@pytest.mark.parametrize("card", [by_a_date, siblings, for_scale])
async def test_a_yes_that_has_the_only_price_rounds_as_usual(card, yes, no):
    """Its page has no second price to share 100 with, so 79.5% reads 80% there."""
    made = card(yes, no)
    members = made if isinstance(made, RoundupMembers) else await made
    assert isinstance(members, RoundupMembers), members

    [page] = on_the_page(yes, no)
    assert page == rendered_percent(yes) != on_the_page(yes, round(1 - yes, 6))[0]
    rows = [row for row in members.rows if row["probability"] == yes]
    assert rows and {row["rendered_percent"] for row in rows} == {page}
    shown = {row["market_id"] for row in rows}
    behind = [
        member["card"]["top_outcomes"][0]["rendered_percent"]
        for member in members.members
        if member["id"] in shown
    ]
    assert behind and set(behind) == {page}


async def test_a_stored_no_that_does_not_leave_100_scales_the_yes_as_on_its_page():
    page = on_the_page(0.42, 0.6)
    assert page == (41, 59), "42% and 60% are shown as shares of 102"
    members = await for_scale(0.42, 0.6)
    assert [row["rendered_percent"] for row in members.rows] == [41, 41]


async def test_a_rung_that_several_markets_share_rounds_by_itself():
    """It is one of a ladder's many answers, not half of a Yes/No pair."""
    now = films_test.NOW_UTC
    films = [
        {
            "id": 7000 + n,
            "name": f"{film} Rotten Tomatoes score?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "resolution_date": (now + timedelta(days=5)).isoformat(),
            "prices_updated_at": (now - timedelta(hours=1)).isoformat(),
            "outcomes": [
                {"id": 70 + n, "name": "Above 60", "probability": 0.9},
                {"id": 80 + n, "name": "Above 80", "probability": chance},
            ],
        }
        for n, (film, chance) in enumerate(
            {"Harbor Lights": 0.355, "Paper Kites": 0.225, "Low Tide": 0.195}.items()
        )
    ]
    members = await rt_scores_this_week(films, now=now)
    assert isinstance(members, RoundupMembers), members
    assert [row["rendered_percent"] for row in members.rows] == [36, 23, 20]


def test_the_rounded_row_says_what_its_source_gave():
    members = by_a_date(0.795)
    outcomes = next(
        member["card"]["top_outcomes"]
        for member in members.members
        if member["card"]["top_outcomes"][0]["probability"] == 0.795
    )
    yes, no = outcomes
    assert (yes["rendered_percent"], no["rendered_percent"]) == (79, 21)
    why = "The source gave 79.5%. The card rounds it to 79%."
    assert yes["source_mark"]["method"] == why
    assert "method" not in no["source_mark"], "20.5% rounds to 21% by itself"
    row = next(row for row in members.rows if row["probability"] == 0.795)
    assert row["source_mark"]["method"] == why


def test_a_row_that_rounds_as_usual_needs_no_note():
    rows = [row for row in by_a_date(0.794).rows if row["probability"] == 0.794]
    assert rows and {row["rendered_percent"] for row in rows} == {79}
    assert all("method" not in row["source_mark"] for row in rows)


def best_picture(nominated: float, no: float | str | None = None) -> list[dict]:
    """Three films in one race, and a yes-or-no market on each being nominated."""
    seen = "2026-11-05T17:00:00Z"
    of = "Best Motion Picture - Drama"
    films = {"Harbor Lights": 0.42, "Paper Kites": 0.31, "Low Tide": 0.27}
    shared = {
        "status": "open",
        "source": "kalshi",
        "category": "entertainment",
        "prices_updated_at": seen,
    }
    race = shared | {
        "id": 900,
        "name": f"Golden Globes: {of} Winner",
        "mutually_exclusive": True,
        "outcomes": [
            {"id": 9000 + n, "name": film, "probability": chance}
            for n, (film, chance) in enumerate(films.items(), 1)
        ],
    }
    nominations = [
        shared
        | {
            "id": 900 + n,
            "name": f"Will {film} be nominated for {of} at the Golden Globes?",
            "outcomes": [{"id": 0, "name": "Yes"}, {"id": 1, "name": "No"}],
        }
        for n, film in enumerate(films, 1)
    ]
    for market in nominations:
        price(market, nominated, no)
    return [race, *nominations]


@pytest.mark.parametrize("no", [None, UNPRICED, ABSENT])
@pytest.mark.parametrize("yes", [0.505, 0.565, 0.645, 0.795])
async def test_the_second_bar_of_an_award_row_reads_as_on_its_own_page(yes, no):
    """ "Nominated" is a yes-or-no market of its own, and the row says which."""
    members = await golden_globes_best_picture(best_picture(yes, no))
    assert isinstance(members, RoundupMembers), members
    page = on_the_page(yes, round(1 - yes, 6) if no is None else no)[0]
    assert [
        (row["secondary_market_id"], row["secondary_rendered_percent"])
        for row in members.rows
    ] == [(901, page), (902, page), (903, page)]


@pytest.mark.parametrize("team", [0.425, 0.355, 0.575, 0.505, 0.495])
def test_a_team_reads_as_on_the_games_page_whichever_side_it_is(team):
    cards = sequence._make_celtics_fixture_cards()
    for card in cards:
        ours = "away" if card["away_team"] == "Boston Celtics" else "home"
        chances = {ours: team, "home" if ours == "away" else "away": round(1 - team, 3)}
        card["hero_probability"] = chances["home"]
        card["hero_probability_away"] = chances["away"]
    members = select_subject_sequence(
        cards,
        team_slug="boston-celtics",
        team_name="Boston Celtics",
        team_short_name="Celtics",
        now=sequence.NOW_NOV_8,
    )
    assert isinstance(members, RoundupMembers), members
    ours, _ = rendered_duel_percents(team, round(1 - team, 3))
    assert [row["rendered_percent"] for row in members.rows] == [ours] * 3
