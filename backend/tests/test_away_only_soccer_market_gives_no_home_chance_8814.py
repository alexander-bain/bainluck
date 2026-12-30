"""#8814: a soccer market that holds only the away team says nothing about the home team.

On the issue's own numbers (AD Ceuta FC v Real Sociedad B, 0-0, away team at
27.5%) the blend answered 72.5% for the home team: one minus the away team, with
the whole draw counted as a home win. A market that lists the draw was already
refused; one that lists the away team alone was not.
"""

from types import SimpleNamespace

import pytest

from app.tasks import prediction_market_matching as pmm
from app.tasks.event_chart_backfill import resolve_orientation
from app.tasks.live_blend_refresh import PREPARED_MARKET_FIELDS
from app.utils.live_blend import (
    MarketOutcomes,
    away_leg_complement_is_not_home,
    compute_source_home_probability,
    market_prices_a_draw,
)

HOME, AWAY = "Harbor City FC", "Pine Ridge Rovers"
DRAW = f"Draw ({HOME} vs. {AWAY})"


def group(legs, *, category="soccer", name=f"{HOME} vs. {AWAY}", market_id=1):
    return MarketOutcomes(
        market=SimpleNamespace(
            id=market_id,
            source="polymarket",
            external_id=str(9000 + market_id),
            name=name,
            llm_sport_category=category,
        ),
        outcomes=[
            SimpleNamespace(id=i, name=leg, current_probability=price, rank=i)
            for i, (leg, price) in enumerate(legs, 1)
        ],
    )


def home_chance(*entries, home=HOME, away=AWAY):
    reading = compute_source_home_probability(list(entries), home, away)
    return None if reading is None else reading.home_probability


@pytest.mark.parametrize(
    "legs",
    [
        [(AWAY, 0.275)],
        [(AWAY, 0.275), (DRAW, 0.305)],
        [(AWAY, 0.275), ("Tie", 0.305)],
    ],
)
def test_the_away_team_without_the_home_team_gives_no_home_chance(legs):
    entry = group(legs)
    assert home_chance(entry) is None
    # The chart refuses what the headline number refuses.
    assert resolve_orientation([entry], HOME, AWAY) is None


@pytest.mark.parametrize(
    "legs",
    [
        [(AWAY, 0.275), (HOME, 0.42)],
        [(AWAY, 0.275), (DRAW, 0.305), (HOME, 0.42)],
    ],
)
def test_a_market_with_the_home_team_gives_the_home_teams_own_number(legs):
    entry = group(legs)
    assert home_chance(entry) == 0.42
    market, outcome, yes_is_home = resolve_orientation([entry], HOME, AWAY)
    assert (outcome.name, yes_is_home) == (HOME, True)


def test_a_two_way_soccer_market_with_an_unpriced_home_team_keeps_its_reading():
    """Both teams listed and no draw: a team advances or it does not."""
    assert home_chance(group([(AWAY, 0.275), (HOME, None)])) == pytest.approx(0.725)


@pytest.mark.parametrize("leg", ["Yes", f"{AWAY} vs. {HOME}"])
def test_a_title_that_names_the_away_team_first_is_no_home_chance_either(leg):
    entry = group([(leg, 0.275)], name=f"{AWAY} vs. {HOME}")
    assert home_chance(entry) is None


def test_the_away_teams_own_market_is_not_averaged_into_the_home_teams():
    """One market per team: the home market speaks alone, whichever comes first."""
    away_only = group([(AWAY, 0.275)], market_id=1)
    home_only = group([(HOME, 0.42)], market_id=2)
    assert home_chance(away_only, home_only) == 0.42


def test_a_tennis_market_with_one_player_still_gives_one_minus_that_player():
    entry = group(
        [("Rosa Lind", 0.3)], category="tennis", name="Ana Berg vs. Rosa Lind"
    )
    assert home_chance(entry, home="Ana Berg", away="Rosa Lind") == pytest.approx(0.7)
    assert resolve_orientation([entry], "Ana Berg", "Rosa Lind")[2] is False


@pytest.mark.parametrize(
    "category, answer",
    [
        ("soccer", True),
        ("Soccer", True),
        ("cricket", True),
        ("tennis", False),
        ("basketball", False),
        ("other", False),
        (None, False),
    ],
)
def test_which_sports_can_end_in_a_draw(category, answer):
    assert market_prices_a_draw(SimpleNamespace(llm_sport_category=category)) is answer


def test_a_market_that_carries_no_sport_keeps_the_old_answer():
    bare = SimpleNamespace(id=1)
    assert market_prices_a_draw(bare) is False
    away = SimpleNamespace(name=AWAY, current_probability=0.275)
    assert not away_leg_complement_is_not_home([away], away, False, HOME, AWAY)


def test_every_writer_of_the_live_number_reads_the_markets_sport():
    """The rule is silent on a copy without the column, so each copy carries it."""
    assert "llm_sport_category" in PREPARED_MARKET_FIELDS
    assert "llm_sport_category" in pmm._LinkedMarketRef.__dataclass_fields__
    ref = pmm._LinkedMarketRef(
        market_id=1,
        source="polymarket",
        external_id="9001",
        name=f"{HOME} vs. {AWAY}",
        event_id=5,
        event_commence_time=None,
        home_team_name=HOME,
        away_team_name=AWAY,
        llm_sport_category="soccer",
    )
    away = SimpleNamespace(id=1, name=AWAY, current_probability=0.275, rank=1)
    assert home_chance(*pmm._blend_group_for_refs([ref], {1: [away]})) is None


def test_no_copy_of_a_linked_market_leaves_the_sport_behind():
    import inspect

    source = inspect.getsource(pmm)
    assert source.count("_LinkedMarketRef(\n") == source.count(
        "llm_sport_category=getattr(market"
    ) + source.count("llm_sport_category=row.llm_sport_category")
