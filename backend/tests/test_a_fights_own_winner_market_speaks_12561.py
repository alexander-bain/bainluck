"""A fight's winner market on Polymarket may speak for the fight (#12561).

Polymarket writes a bout's place on its card behind every fight title:
"UFC 401: A vs. B (Lightweight, Early Prelims)". The comma kept the title from
being read as a matchup, so the one market that says who wins was refused. A
fight that only Polymarket had listed then showed no chance at all.

Every fighter and price below is made up.
"""

from datetime import datetime, timezone
from types import SimpleNamespace as Row

import pytest

from app.tasks.event_chart_backfill import resolve_orientation
from app.utils.game_market_class import (
    classify_game_market_class,
    competition_prefix_tail,
)
from app.utils.game_market_classification import _classify_game_market
from app.utils.live_blend import (
    MarketOutcomes,
    admissible_as_blend_speaker,
    compute_source_home_probability,
)
from app.utils.venue_settlement import settlement_from_graded_rows

HOME, AWAY = "Ravi Mole", "Dan Stone"
MATCHUP = f"{HOME} vs. {AWAY}"
TITLE = f"UFC 401: {MATCHUP} (Lightweight, Early Prelims)"

#: How the venue names its two kinds of row: a market by its condition, the
#: whole fight by the event's number.
MARKET_ID = "0x" + "a" * 64
EVENT_ID = "1487001"

SEEN = datetime(2099, 1, 10, tzinfo=timezone.utc)

WEIGHTS = [
    "Flyweight",
    "Bantamweight",
    "Featherweight",
    "Lightweight",
    "Welterweight",
    "Middleweight",
    "Light Heavyweight",
    "Heavyweight",
    "Catch Weight",
    "Women's Strawweight",
    "Women's Flyweight",
    "Women's Bantamweight",
    "Super Welterweight",
    "Cruiserweight",
]
PLACES = [
    "Main Card",
    "Prelims",
    "Early Prelims",
    "Main",
    "Main Event",
    "Co-Main Event",
]
HEADS = ["UFC 401: ", "UFC Fight Night: ", "Harbour Boxing 11: ", ""]

#: Everything the venue asks about a fight beside who wins it.
SIDE_QUESTIONS = [
    "Fight to Go the Distance?",
    "O/U 1.5 Rounds",
    f"Will {HOME} win by KO or TKO?",
    "Will the fight be won by KO or TKO?",
    "Will the fight be won by submission?",
    "Will the fight be won by decision?",
    "Will the fight end before Round 2?",
    f"Will {HOME} win in Round 2?",
    "Will the fight end in a decision or draw?",
]


def _market(market_id, name, external_id, answers):
    """One stored Polymarket row with its answers, best price first."""
    answers = sorted(answers, key=lambda answer: -answer[1])
    return MarketOutcomes(
        market=Row(
            id=market_id,
            source="polymarket",
            name=name,
            external_id=external_id,
            status="open",
            category="championship",
            event_id=5,
            market_metadata={},
        ),
        outcomes=[
            Row(
                id=market_id * 100 + place,
                name=answer,
                rank=place,
                current_probability=price,
                external_id=leg,
                last_updated=SEEN,
                is_winner=None,
                resolution_source=None,
            )
            for place, (answer, price, leg) in enumerate(answers, start=1)
        ],
    )


def _whole_fight(name=TITLE):
    """The event's own row: the winner's title, every side question an answer."""
    return _market(
        1,
        name,
        EVENT_ID,
        [
            (MATCHUP, 0.62, MARKET_ID),
            ("Fight to Go the Distance?", 0.36, "0xb"),
            ("Mole to win by KO/TKO?", 0.34, "0xc"),
            (f"{HOME} in Round 2", 0.12, "0xd"),
            ("Decision or Draw", 0.35, "0xe"),
            ("O/U 1.5 Rounds", 0.60, "0xf"),
        ],
    )


def _winner(name=TITLE):
    return _market(
        2,
        name,
        MARKET_ID,
        [
            (HOME, 0.62, f"{MARKET_ID}_yes"),
            (AWAY, 0.38, f"{MARKET_ID}_no"),
        ],
    )


def _side_questions():
    return [
        _market(
            3 + i,
            question,
            "0x" + f"{i}" * 64,
            [
                ("Yes", 0.3, f"{i}y"),
                ("No", 0.7, f"{i}n"),
            ],
        )
        for i, question in enumerate(SIDE_QUESTIONS)
    ]


@pytest.mark.parametrize("head", HEADS)
@pytest.mark.parametrize("place", PLACES)
def test_a_fight_with_its_place_on_the_card_is_the_fights_winner(head, place):
    for weight in WEIGHTS:
        title = f"{head}{MATCHUP} ({weight}, {place})"
        assert classify_game_market_class(title, MARKET_ID) == "moneyline", title
        # The event page asks through its own classifier and must agree.
        assert _classify_game_market(title, MARKET_ID) == "moneyline", title
        # What is recognised is what the price reader then parses.
        assert (competition_prefix_tail(title) or MATCHUP) == MATCHUP, title


@pytest.mark.parametrize(
    "title, answer",
    [
        # Read as a matchup before this change, and still.
        ("Miami (OH) at Ball State (IN)", "moneyline"),
        (f"{MATCHUP} (Round 5)", "moneyline"),
        (f"UFC 401: {MATCHUP}", "moneyline"),
        # A bracket with a comma that does not name a part of the card.
        (f"UFC 401: {MATCHUP} (Lightweight, Round 2)", "segment_winner"),
        (f"UFC 401: {MATCHUP} (Lightweight, Postponed)", "other"),
        (f"UFC 401: {MATCHUP} (Main Card, Lightweight)", "other"),
        # The place on the card behind a question that is not who wins.
        (f"UFC 401: {MATCHUP}: Method of Victory (Lightweight, Main Card)", "other"),
        (f"UFC 401: {MATCHUP} - Exact Round (Lightweight, Main Card)", "other"),
        (f"UFC 401: {MATCHUP}: O/U 1.5 Rounds (Lightweight, Main Card)", "total"),
        ("UFC 401: Fight of the Night (Lightweight, Main Card)", "other"),
    ],
)
def test_other_titles_keep_their_answer(title, answer):
    assert classify_game_market_class(title, MARKET_ID) == answer


@pytest.mark.parametrize("question", SIDE_QUESTIONS)
def test_a_side_question_never_speaks_for_the_fight(question):
    entry = _market(9, question, MARKET_ID, [("Yes", 0.3, "y"), ("No", 0.7, "n")])
    assert not admissible_as_blend_speaker(
        entry.market, is_primary=True, outcomes=entry.outcomes
    )


@pytest.mark.parametrize("head", HEADS)
@pytest.mark.parametrize("place", PLACES)
def test_the_row_of_the_whole_fight_is_not_its_winner(head, place):
    title = f"{head}{MATCHUP} (Lightweight, {place})"
    assert classify_game_market_class(title, EVENT_ID) == "other"
    # Two readers ask without showing the answers. The title and the id must
    # be enough for them.
    whole = _whole_fight(title)
    assert not admissible_as_blend_speaker(whole.market, is_primary=True)
    assert not admissible_as_blend_speaker(whole.market, is_primary=False)


@pytest.mark.parametrize(
    "home, away, chance",
    [
        (HOME, AWAY, 0.62),
        (AWAY, HOME, 0.38),
    ],
)
def test_the_fight_gets_its_chance_whoever_is_named_first(home, away, chance):
    group = [_whole_fight(), _winner(), *_side_questions()]

    reading = compute_source_home_probability(group, home, away)

    assert reading is not None
    assert reading.home_probability == pytest.approx(chance)
    assert reading.market.id == 2


def test_without_a_winner_market_the_fight_stays_without_a_chance():
    group = [_whole_fight(), *_side_questions()]
    assert compute_source_home_probability(group, HOME, AWAY) is None


@pytest.mark.parametrize("home, away", [(HOME, AWAY), (AWAY, HOME)])
def test_the_chart_is_drawn_from_the_winner_not_from_a_round(home, away):
    # The row of the whole fight is the older one, so it is asked first, and its
    # "Ravi Mole in Round 2" names a fighter.
    market, outcome, _ = resolve_orientation([_whole_fight(), _winner()], home, away)
    assert market.id == 2
    assert outcome.name in (HOME, AWAY)

    assert resolve_orientation([_whole_fight()], home, away) is None


def test_after_the_fight_the_venues_grade_names_the_winner():
    assert settlement_from_graded_rows([(TITLE, MARKET_ID, AWAY)], HOME, AWAY) == {
        "venue_settled": True,
        "venue_settled_result": f"{AWAY} wins",
    }
    # A graded side answer on the fight's own row names nobody.
    for answer in ("Decision or Draw", f"{HOME} in Round 2", "Over — O/U 1.5 Rounds"):
        assert settlement_from_graded_rows([(TITLE, EVENT_ID, answer)], HOME, AWAY) == {
            "venue_settled": False,
            "venue_settled_result": None,
        }
