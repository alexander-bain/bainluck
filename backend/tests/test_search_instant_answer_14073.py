"""#14073: the instant answer of a results page.

"stanford march madness" names a thing and what about it. Each board the search reached
states Stanford's number on its own card; the instant answer sets the first few of those
numbers side by side above the cards. It is read off the cards and nothing else.
"""

import inspect

import pytest

from app.routes import search as route
from app.utils import search_instant_answer as rules
from app.utils.futures_liveness import SETTLEMENT_SOURCE
from app.utils.search_instant_answer import instant_answer

WORDS = ["marlow", "march", "madness"]


def card(market_id, title, option="Marlow", probability=0.014, *, lead=None, **more):
    """A futures card as the page serves it, leading with the option the search names."""
    top = {
        "id": market_id * 10,
        "name": option,
        "probability": probability,
        "query_match": True,
        "matched_rank": 31,
        "is_winner": False,
        "resolution_source": None,
        **(lead or {}),
    }
    return {
        "id": market_id,
        "name": title,
        "status": "open",
        "top_outcomes": [top, {"id": 1, "name": "Lakeside", "probability": 0.27}],
        "matched_outcome": {
            "id": top["id"],
            "name": option,
            "probability": probability,
            "rank": 31,
            "entity_id": None,
        },
        **more,
    }


CHAMPION = card(1, "Men's 2030 College Basketball Champion", probability=0.014)
FOUR = card(2, "NCAA Tournament 2030: teams to reach the Final Four", probability=0.06)
SEED = card(3, "Men's College Basketball Tournament: Top 4 Seeds", probability=0.02)
FIELD = card(4, "Men's College Basketball Tournament: Top 2 Seeds", probability=0.01)


def yes_no(market_id, title, yes=0.41, **more):
    """A yes-or-no market as the page serves it: no option of it is the search's."""
    return {
        "id": market_id,
        "name": title,
        "status": "open",
        "outcome_count": 2,
        "top_outcomes": [
            {"id": market_id * 10 + 1, "name": "No", "probability": round(1 - yes, 4)},
            {"id": market_id * 10, "name": "Yes", "probability": yes, "is_winner": False},
        ],
        "matched_outcome": None,
        **more,
    }


MAKES_IT = yes_no(7, "Will Marlow make the NCAA Tournament?")
WOMENS = card(5, "Women's 2030 College Basketball Champion", probability=0.03)


# --- the answer ---------------------------------------------------------------------------------------


def test_the_first_cards_numbers_side_by_side_in_the_pages_order():
    assert instant_answer([CHAMPION, FOUR, SEED], WORDS) == {
        "label": "Marlow",
        "entity_id": None,
        "rows": [
            {"market_id": 1, "outcome_id": 10, "label": CHAMPION["name"], "probability": 0.014},
            {"market_id": 2, "outcome_id": 20, "label": FOUR["name"], "probability": 0.06},
            {"market_id": 3, "outcome_id": 30, "label": SEED["name"], "probability": 0.02},
        ],
    }


def test_a_probability_and_nothing_else():
    priced = card(1, CHAMPION["name"], lead={"american_odds": 7000})
    answer = instant_answer([priced, FOUR], WORDS)
    assert all(
        set(row) == {"market_id", "outcome_id", "label", "probability"} for row in answer["rows"]
    )
    assert "7000" not in repr(answer) and "odds" not in repr(answer)
    assert set(answer) == {"label", "entity_id", "rows"}


def test_at_most_four_rows_and_at_least_two():
    assert rules.FEWEST_ROWS == 2 and rules.MOST_ROWS == 4
    five = [CHAMPION, FOUR, SEED, FIELD, WOMENS, MAKES_IT]
    assert [row["market_id"] for row in instant_answer(five, WORDS)["rows"]] == [1, 2, 3, 4]
    assert instant_answer([CHAMPION], WORDS) is None
    assert instant_answer([], WORDS) is None and instant_answer(None, WORDS) is None


def test_the_same_title_at_a_second_venue_is_one_row():
    twin = card(9, CHAMPION["name"].upper(), probability=0.015)
    assert [r["market_id"] for r in instant_answer([CHAMPION, twin, FOUR], WORDS)["rows"]] == [1, 2]
    assert (
        instant_answer([CHAMPION, twin], WORDS) is None
    ), "one title is one row, and one row is no answer"


def test_the_registrys_thing_is_carried_when_the_cards_know_it():
    tied = [
        {**CHAMPION, "matched_outcome": {**CHAMPION["matched_outcome"], "entity_id": 77}},
        FOUR,  # found by its words: the registry was not asked for this card
    ]
    assert instant_answer(tied, WORDS)["entity_id"] == 77


# --- a yes-or-no market about the same option ---------------------------------------------------------


def test_a_yes_or_no_market_that_names_the_option_adds_its_yes_in_page_order():
    answer = instant_answer([MAKES_IT, CHAMPION, FOUR], WORDS)
    assert answer["label"] == "Marlow"
    assert answer["rows"][0] == {
        "market_id": 7,
        "outcome_id": 70,
        "label": "Will Marlow make the NCAA Tournament?",
        "probability": 0.41,
    }, "the Yes, whichever leg the card lists first"
    assert [row["market_id"] for row in answer["rows"]] == [7, 1, 2]


def test_one_board_and_one_yes_or_no_market_are_an_answer():
    assert [r["market_id"] for r in instant_answer([CHAMPION, MAKES_IT], WORDS)["rows"]] == [1, 7]


def test_yes_or_no_markets_alone_begin_no_answer():
    """They do not say which option the search names; a board does."""
    other = yes_no(8, "Will Marlow reach the NCAA Tournament Final Four?")
    assert instant_answer([MAKES_IT, other], WORDS) is None


@pytest.mark.parametrize(
    "not_it",
    [
        yes_no(7, "Will Lakeside make the NCAA Tournament?"),  # another school
        yes_no(7, "Will Marlowe make the NCAA Tournament?"),  # a whole word, not part of one
        yes_no(7, "Will Marlow win the ACC regular season?"),  # not what was asked about
        yes_no(7, MAKES_IT["name"], status="resolved"),
        yes_no(7, MAKES_IT["name"], no_recent_probability=True),
        yes_no(7, MAKES_IT["name"], outcome_count=3),
        yes_no(7, MAKES_IT["name"], yes=0),
        {**MAKES_IT, "top_outcomes": [{"id": 70, "name": "Yes", "probability": 0.4}]},
        {
            **MAKES_IT,
            "top_outcomes": [
                {"id": 70, "name": "Over", "probability": 0.4},
                {"id": 71, "name": "Under", "probability": 0.6},
            ],
        },
        {
            **MAKES_IT,
            "top_outcomes": [
                {"id": 70, "name": "Yes", "probability": 0.99, "is_winner": True},
                {"id": 71, "name": "No", "probability": 0.01},
            ],
        },
    ],
)
def test_a_yes_or_no_market_that_is_not_about_the_option_adds_nothing(not_it):
    assert [r["market_id"] for r in instant_answer([CHAMPION, not_it, FOUR], WORDS)["rows"]] == [
        1,
        2,
    ]
    assert instant_answer([CHAMPION, not_it], WORDS) is None


def test_an_option_of_two_words_needs_both_in_the_title():
    words = ["dara", "vane", "masters"]
    board = card(1, "2030 The Masters Champion", option="Dara Vane")
    cut = yes_no(7, "Will Dara Vane make the cut at the Masters?")
    namesake = yes_no(8, "Will Cy Vane make the cut at the Masters?")
    assert [r["market_id"] for r in instant_answer([board, cut, namesake], words)["rows"]] == [1, 7]


# --- when there is none ---------------------------------------------------------------------------------


def test_a_bare_name_has_no_instant_answer():
    """Its page is already that thing's markets. No title answers a typed word."""
    assert instant_answer([CHAMPION, FOUR, SEED], ["marlow"]) is None
    # "marlow basketball" names what about it: the title answers "basketball".
    assert instant_answer([CHAMPION, WOMENS], ["marlow", "basketball"]) is not None


def test_a_title_answers_a_nickname_in_the_venues_wording_or_a_word_as_typed():
    assert rules._title_answers_a_word(CHAMPION["name"], WORDS), "march madness: College Basketball"
    assert rules._title_answers_a_word("2030 The Masters Champion", ["dara", "vane", "masters"])
    assert not rules._title_answers_a_word("ACC Regular Season Champion", WORDS)
    assert not rules._title_answers_a_word(CHAMPION["name"], [])
    assert not rules._title_answers_a_word(None, WORDS)
    acc = card(6, "ACC Regular Season Champion")
    assert (
        instant_answer([CHAMPION, acc], WORDS) is None
    ), "a card that is not about what was asked is no row"


def test_two_cards_that_lead_with_different_options_are_two_answers():
    other = card(2, FOUR["name"], option="Marlow State")
    assert instant_answer([CHAMPION, other, SEED], WORDS) is None
    spelled = card(2, FOUR["name"], option="MARLOW")
    same = instant_answer([CHAMPION, spelled], WORDS)
    assert same is not None, "the same name, as the registry reads names"
    assert same["label"] == "Marlow", "as the first card prints it"
    assert instant_answer([spelled, CHAMPION], WORDS)["label"] == "MARLOW"


def test_two_different_things_behind_one_printed_name_are_two_answers():
    def tied(c, entity_id):
        return {**c, "matched_outcome": {**c["matched_outcome"], "entity_id": entity_id}}

    assert instant_answer([tied(CHAMPION, 77), tied(WOMENS, 78)], WORDS) is None
    assert instant_answer([tied(CHAMPION, 77), tied(WOMENS, 77)], WORDS)["entity_id"] == 77


@pytest.mark.parametrize(
    "broken",
    [
        {**FOUR, "status": "resolved"},
        {**FOUR, "status": None},
        {**FOUR, "no_recent_probability": True},
        {**FOUR, "related_game_listing": {"event_id": 5}},
        {**FOUR, "top_outcomes": []},
        {**FOUR, "top_outcomes": None},
        {**FOUR, "id": None},
        {**FOUR, "name": ""},
        card(2, FOUR["name"], lead={"query_match": False}),
        card(2, FOUR["name"], lead={"query_match": None}),
        card(2, FOUR["name"], lead={"probability": None}),
        card(2, FOUR["name"], lead={"probability": 0}),
        card(2, FOUR["name"], lead={"probability": 1.4}),
        card(2, FOUR["name"], lead={"probability": True}),
        card(2, FOUR["name"], lead={"probability": "0.2"}),
        card(2, FOUR["name"], lead={"is_winner": True}),
        card(2, FOUR["name"], lead={"resolution_source": SETTLEMENT_SOURCE}),
        card(2, FOUR["name"], lead={"name": ""}),
        card(2, FOUR["name"], lead={"id": None}),
        "not a card",
        None,
    ],
)
def test_a_card_that_cannot_state_the_number_is_no_row(broken):
    assert instant_answer([CHAMPION, broken], WORDS) is None
    assert [r["market_id"] for r in instant_answer([CHAMPION, broken, SEED], WORDS)["rows"]] == [
        1,
        3,
    ]


def test_a_loss_the_venue_never_declared_is_not_a_result():
    """The retraction badge (#7387) is on a leg that still trades. Its card keeps its row."""
    retracted = card(2, FOUR["name"], lead={"resolution_source": "ungradeable_result"})
    assert [r["market_id"] for r in instant_answer([CHAMPION, retracted], WORDS)["rows"]] == [1, 2]


def test_the_cards_are_left_as_they_were():
    cards = [CHAMPION, FOUR]
    before = repr(cards)
    answer = instant_answer(cards, WORDS)
    assert repr(cards) == before
    answer["rows"][0]["label"] = "changed"
    assert CHAMPION["name"] != "changed"


# --- where the route sets it ----------------------------------------------------------------------------


def test_the_route_sets_it_on_page_one_of_a_plain_search_and_omits_it_otherwise():
    src = inspect.getsource(route.search_events)
    at = src.index("# #14073: the instant answer.")
    block = src[at : src.index("# #14073/#1206: an empty page", at)]
    assert "if page == 1 and not sport and not tags and _number_intent is None:" in block
    assert "instant_answer(\n            formatted_futures,\n            [t for t, _e in expanded]," in block
    # And which unmarked leaders the search names, asked of the page's own markets and cards.
    assert "leads=_search_named_leaders(" in block
    assert (
        "futures_markets, formatted_futures, expanded, _withheld_by_market, _named_entities"
        in block
    )
    assert (
        'if _instant_answer is not None:\n            _payload["instant_answer"] = _instant_answer'
        in block
    )
    assert src.index('"futures": formatted_futures,') < at, "after the cards are built"
    assert at < src.index("await cache_set_json(") if "await cache_set_json(" in src else True


def test_it_reads_no_database_and_calls_no_model():
    src = inspect.getsource(rules)
    for word in ("await ", "async def", "session", "execute(", "httpx", "anthropic", "openai"):
        assert word not in src.split('"""', 2)[2], word


# --- another thing whose name holds the option's name -------------------------------------------------
#
# Checker's replay. A board lists Marlow and, separately, Marlow State: two schools. A
# yes-or-no market about Marlow State holds every word of "Marlow", and its Yes was set
# under Marlow's name. The title has to name the option ITSELF: the run of its words, not
# part of a longer name.

SPORT = ["marlow", "basketball"]


def board(market_id, title, named, others, *, entity_id=None):
    """A board as Search serves it: the named option first, then the other options."""
    top = [
        {
            "id": market_id * 10,
            "name": named,
            "probability": 0.2,
            "query_match": True,
            "matched_rank": 2,
            "is_winner": False,
            "resolution_source": None,
        },
        *(
            {"id": market_id * 10 + at + 1, "name": name, "probability": price}
            for at, (name, price) in enumerate(others)
        ),
    ]
    return {
        "id": market_id,
        "name": title,
        "status": "open",
        "top_outcomes": top,
        "matched_outcome": {
            "id": top[0]["id"],
            "name": named,
            "probability": 0.2,
            "rank": 2,
            "entity_id": entity_id,
        },
    }


def _rows(cards, words):
    answer = instant_answer(cards, words)
    return None if answer is None else [row["market_id"] for row in answer["rows"]]


@pytest.mark.parametrize("named", ["Marlow", "Port Marlow"])
@pytest.mark.parametrize("suffix", ["State", "Tech"])
@pytest.mark.parametrize("sport", ["basketball", "football"])
@pytest.mark.parametrize("entity_id", [None, 77])
@pytest.mark.parametrize("yes_first", [False, True])
def test_another_schools_yes_is_not_set_under_this_school(
    named, suffix, sport, entity_id, yes_first
):
    words = [*named.lower().split(), sport]
    other = f"{named} {suffix}"
    champion = board(
        1,
        f"Men's 2030 College {sport.title()} Champion",
        named,
        [("Lakeside", 0.3), (other, 0.15)],
        entity_id=entity_id,
    )
    women = board(
        2,
        f"Women's 2030 College {sport.title()} Champion",
        named,
        [("Lakeside", 0.3)],
        entity_id=entity_id,
    )
    theirs = yes_no(7, f"Will {other} reach the {sport} semifinals?")
    ours = yes_no(8, f"Will {named} reach the {sport} semifinals?")
    unrelated = yes_no(9, f"Will Lakeside reach the {sport} semifinals?")
    elsewhere = yes_no(10, f"Will {named} reach the hockey semifinals?")

    def page(*binaries):
        return (
            [*binaries, champion, women] if yes_first else [champion, women, *binaries]
        )

    # The other school's market is never a row; this school's own is.
    assert _rows(page(theirs), words) == [1, 2]
    assert sorted(_rows(page(theirs, ours), words)) == [1, 2, 8]
    assert sorted(_rows(page(ours), words)) == [1, 2, 8]
    # And the controls that were already right stay right.
    assert _rows(page(unrelated), words) == [1, 2]
    assert _rows(page(elsewhere), words) == [1, 2]


@pytest.mark.parametrize(
    "title",
    [
        "Will Marlow State make the NCAA Tournament?",  # a longer name, after
        "Will North Marlow make the NCAA Tournament?",  # a longer name, before
        "Will Marlow (W) make the NCAA Tournament?",  # the women's side, as the venues mark it
        "Will Marlow A&M make the NCAA Tournament?",
        "Marlow State: make the NCAA Tournament?",
        "North Marlow to make the NCAA Tournament?",  # the longer name opens the title
        "Will Marlow-Reed make the NCAA Tournament?",  # one written word, a longer name
        "Will Reed-Marlow make the NCAA Tournament?",
        "Marlow Tech To Make The NCAA Tournament",  # Title Case: still a longer name
        "NCAA Tournament: will Marlow State make it?",
    ],
)
def test_a_title_that_names_a_longer_name_is_not_about_the_option(title):
    """No board lists the other name here: the title alone has to say so."""
    assert _rows([CHAMPION, yes_no(7, title), FOUR], WORDS) == [1, 2]


@pytest.mark.parametrize(
    "title",
    [
        "Will Marlow make the NCAA Tournament?",
        "Will Marlow's men make the NCAA Tournament?",
        "NCAA Tournament: will Marlow make it?",
        "NCAA Tournament: Will Marlow make it?",
        "NCAA Tournament - Will Marlow make it?",
        "NCAA Tournament \u2014 Will Marlow make it?",
        "Marlow to make the NCAA Tournament?",
        "Marlow: NCAA Tournament bid?",
        "Will the NCAA Tournament include Marlow?",
        "Will Marlow, a twelve seed, make the NCAA Tournament?",
        "Marlow To Make The NCAA Tournament",  # Title Case: a verb is no part of a name
        "Will Marlow Win A Game In The NCAA Tournament?",
        "NCAA Tournament, Marlow to make it?",
        "Will (Marlow) make the NCAA Tournament?",
    ],
)
def test_a_title_that_names_the_option_itself_is_a_row(title):
    assert _rows([CHAMPION, yes_no(7, title), FOUR], WORDS) == [1, 7, 2]


def test_a_word_the_reader_typed_after_the_name_is_the_topic_not_a_longer_name():
    """`marlow final four`: "Marlow Final Four appearance?" is Marlow, and what was asked."""
    words = ["marlow", "final", "four"]
    appearance = yes_no(7, "Marlow Final Four appearance?")
    assert _rows([FOUR, appearance, CHAMPION], words) == [2, 7, 1]
    # A capital after the name that the reader did not type is read as part of a name.
    assert _rows(
        [FOUR, yes_no(7, "Marlow Tech Final Four appearance?"), CHAMPION], words
    ) == [2, 1]


def test_a_longer_name_any_card_of_the_page_lists_is_known_even_in_a_title_that_does_not_show_it():
    """A title in one case gives no sign of where a name ends. The page's own options do."""
    lower = yes_no(7, "will marlow state make the ncaa tournament?")
    assert _rows([CHAMPION, lower, FOUR], WORDS) == [
        1,
        7,
        2,
    ], "nothing on the page lists Marlow State"
    lists_it = board(
        3, "Big Harbor 2030 regular season winner", "Lakeside", [("Marlow State", 0.2)]
    )
    lists_it["top_outcomes"][0]["query_match"] = False
    assert _rows([CHAMPION, lower, FOUR, lists_it], WORDS) == [1, 2]
    # An option that merely shares a word is not a longer name of this one.
    shares = board(
        3, "Big Harbor 2030 regular season winner", "Lakeside", [("Marlowe State", 0.2)]
    )
    shares["top_outcomes"][0]["query_match"] = False
    assert _rows([CHAMPION, lower, FOUR, shares], WORDS) == [1, 7, 2]


def test_an_option_of_two_words_is_named_by_the_two_together():
    words = ["dara", "vane", "masters"]
    champion = card(1, "2030 The Masters Champion", option="Dara Vane")
    apart = yes_no(7, "Will Vane beat Dara at the Masters?")
    junior = yes_no(8, "Will Dara Vane Jr. make the cut at the Masters?")
    cut = yes_no(9, "Will Dara Vane make the cut at the Masters?")
    assert _rows([champion, apart, junior, cut], words) == [1, 9]


# --- a board the option already leads -----------------------------------------------------------
#
# Checker's replay. A card marks the option the search names (`query_match`) only when it
# had to MOVE it to the head: an option that leads on price is left unmarked, because the
# card needs no change. The answer counted marked boards only, so the moment the searched
# school took first place on one of two boards, that board stopped counting and the whole
# answer went. The route now says which unmarked leaders the search names (`leads`).


def led(market_id, title, option="Marlow", probability=0.4, **more):
    """A board the searched option leads on price: no mark, no `matched_outcome`."""
    return {
        "id": market_id,
        "name": title,
        "status": "open",
        "top_outcomes": [
            {
                "id": market_id * 10,
                "name": option,
                "probability": probability,
                "is_winner": False,
            },
            {"id": 1, "name": "Lakeside", "probability": 0.39},
            {"id": 2, "name": "Hillside", "probability": 0.21},
        ],
        "matched_outcome": None,
        **more,
    }


def _lead(card, entity_id=None):
    return {
        card["id"]: {
            "outcome_id": card["top_outcomes"][0]["id"],
            "entity_id": entity_id,
        }
    }


LED = led(11, "Men's 2030 College Basketball Champion")
LED_TOO = led(
    12, "NCAA Tournament 2030: teams to reach the Final Four", probability=0.55
)


def test_a_board_the_option_leads_counts_once_the_route_says_the_search_names_it():
    assert (
        instant_answer([FOUR, LED], WORDS) is None
    ), "unsaid, a leader is only a favourite"
    answer = instant_answer([FOUR, LED], WORDS, leads=_lead(LED))
    assert answer["label"] == "Marlow"
    assert answer["rows"] == [
        {"market_id": 2, "outcome_id": 20, "label": FOUR["name"], "probability": 0.06},
        {"market_id": 11, "outcome_id": 110, "label": LED["name"], "probability": 0.4},
    ]


def test_every_board_led_by_the_option_is_still_an_answer():
    answer = instant_answer(
        [LED, LED_TOO], WORDS, leads={**_lead(LED), **_lead(LED_TOO)}
    )
    assert [row["market_id"] for row in answer["rows"]] == [11, 12]
    assert [row["probability"] for row in answer["rows"]] == [0.4, 0.55]


@pytest.mark.parametrize("count", [2, 3, 4])
@pytest.mark.parametrize("reverse", [False, True])
def test_the_answer_is_the_same_whichever_boards_the_option_leads(count, reverse):
    """Two to four boards; every split between moved-to-the-head and led-on-price."""
    titles = [
        "Men's 2030 College Basketball Champion",
        "NCAA Tournament 2030: teams to reach the Final Four",
        "Men's College Basketball Tournament: Top 4 Seeds",
        "Men's College Basketball Tournament: Top 2 Seeds",
    ][:count]
    for mask in range(2**count):
        cards, leads = [], {}
        for at, title in enumerate(titles):
            if mask >> at & 1:
                board = led(at + 1, title)
                leads.update(_lead(board))
            else:
                board = card(at + 1, title, probability=0.4)
            cards.append(board)
        if reverse:
            cards.reverse()
        answer = instant_answer(cards, WORDS, leads=leads)
        assert answer is not None, mask
        assert [row["market_id"] for row in answer["rows"]] == [
            c["id"] for c in cards
        ], mask
        assert {row["probability"] for row in answer["rows"]} == {0.4}, mask


def test_a_leader_the_search_does_not_name_is_no_row():
    other = led(11, "Men's 2030 College Basketball Champion", option="Lakeside")
    assert instant_answer([FOUR, other], WORDS, leads={}) is None
    # Said to be named, but the row at the head is another option: not taken on trust.
    stale = {11: {"outcome_id": 999, "entity_id": None}}
    assert instant_answer([FOUR, other], WORDS, leads=stale) is None


def test_a_leader_that_names_another_option_is_another_answer():
    """Two boards that lead with different options are two answers, marked or not."""
    lakeside = led(11, "Men's 2030 College Basketball Champion", option="Lakeside")
    assert instant_answer([FOUR, lakeside], WORDS, leads=_lead(lakeside)) is None


def test_a_led_board_is_held_to_every_other_rule_of_a_row():
    for broken in (
        led(11, LED["name"], status="resolved"),
        led(11, LED["name"], no_recent_probability=True),
        led(11, LED["name"], probability=None),
        led(11, "ACC regular season winner"),  # its title answers no word of the search
    ):
        assert (
            instant_answer([FOUR, broken], WORDS, leads=_lead(broken)) is None
        ), broken
    graded = led(11, LED["name"])
    graded["top_outcomes"][0].update(
        is_winner=True, resolution_source=SETTLEMENT_SOURCE
    )
    assert instant_answer([FOUR, graded], WORDS, leads=_lead(graded)) is None


def test_the_registrys_thing_is_carried_from_a_led_board_and_two_things_are_two_answers():
    same = card(2, FOUR["name"], probability=0.06)
    same["matched_outcome"]["entity_id"] = 77
    assert instant_answer([same, LED], WORDS, leads=_lead(LED, 77))["entity_id"] == 77
    assert instant_answer([FOUR, LED], WORDS, leads=_lead(LED, 77))["entity_id"] == 77
    assert instant_answer([same, LED], WORDS, leads=_lead(LED, 78)) is None


def test_a_yes_or_no_market_joins_an_answer_a_led_board_began():
    answer = instant_answer([LED, MAKES_IT], WORDS, leads=_lead(LED))
    assert [row["market_id"] for row in answer["rows"]] == [11, 7]


def test_the_led_boards_and_the_cards_are_left_as_they_were():
    import copy

    cards, leads = [copy.deepcopy(LED), copy.deepcopy(FOUR)], _lead(LED)
    before = copy.deepcopy((cards, leads))
    instant_answer(cards, WORDS, leads=leads)
    assert (cards, leads) == before


# --- which unmarked leaders the search names: the route's side ------------------------------------


class _Leg:
    def __init__(self, oid, name, prob):
        self.id = oid
        self.name = name
        self.current_probability = prob
        self.current_yes_bid = None if prob is None else max(prob - 0.01, 0.0)
        self.current_yes_ask = None if prob is None else min(prob + 0.01, 1.0)
        self.current_american_odds = None
        self.rank = None
        self.probability_change_24h = None
        self.last_updated = None
        self.external_id = f"ext-{oid}"
        self.is_winner = None
        self.resolution_source = None


class _Board:
    def __init__(self, mid, title, legs, tied=()):
        self.id = mid
        self.name = title
        self.outcomes = [
            _Leg(mid * 10 + at, name, prob) for at, (name, prob) in enumerate(legs)
        ]
        self.sport = None
        self.category = "sports"
        self.llm_sport_category = "basketball_ncaab"
        self.market_tier = 1
        self.market_type = None
        self.status = "open"
        self.source = "kalshi"
        self.resolution_date = None
        self.updated_at = None
        self.mutually_exclusive = True
        self.external_id = None
        self.market_metadata = {
            "cu_entity_links": {"batch": "t", "title": [], "options": list(tied)}
        }


def _typed(text):
    return [(word, None) for word in text.split()]


def _served(market, text, named_entities=()):
    from app.routes.events import _build_search_top_outcomes

    rows = _build_search_top_outcomes(
        market,
        limit=5,
        lean=False,
        withheld=None,
        query_terms=_typed(text),
        named_entities=named_entities,
    )
    return {
        "id": market.id,
        "name": market.name,
        "status": "open",
        "top_outcomes": rows,
    }


def _leaders(markets, text, withheld=None, named_entities=()):
    cards = [_served(market, text, named_entities) for market in markets]
    return cards, route._search_named_leaders(
        markets, cards, _typed(text), withheld or {}, named_entities
    )


HOOPS = "Men's 2030 College Basketball Champion"


def test_a_leader_the_search_names_is_said_and_a_moved_option_is_not():
    leads = _Board(1, HOOPS, [("Marlow", 0.40), ("Lakeside", 0.39), ("Hillside", 0.21)])
    trails = _Board(
        2,
        "NCAA Tournament 2030: top seeds",
        [("Marlow", 0.40), ("Lakeside", 0.41), ("Hillside", 0.19)],
    )
    cards, said = _leaders([leads, trails], "marlow march madness")
    assert (
        cards[0]["top_outcomes"][0].get("query_match") is None
    ), "a leader is left unmarked"
    assert (
        cards[1]["top_outcomes"][0]["query_match"] is True
    ), "a moved option is marked"
    assert said == {1: {"outcome_id": 10, "entity_id": None}}
    # Checker's replay end to end: the answer has both boards, each with the school's number.
    answer = instant_answer(cards, ["marlow", "march", "madness"], leads=said)
    assert [(row["market_id"], row["probability"]) for row in answer["rows"]] == [
        (1, 0.4),
        (2, 0.4),
    ]
    assert (
        instant_answer(cards, ["marlow", "march", "madness"]) is None
    ), "the fault, unsaid"


def test_a_favourite_the_search_does_not_name_is_not_said():
    board = _Board(1, HOOPS, [("Lakeside", 0.5), ("Hillside", 0.3), ("Eastmere", 0.2)])
    assert _leaders([board], "marlow march madness")[1] == {}
    # Nor when the title answers every word typed: no option is asked for.
    assert _leaders([board], "college basketball")[1] == {}


def test_a_longer_name_at_the_head_is_not_said_for_the_name_typed():
    """#16865's rule is the one asked: the head is "Marlow State", the search is Marlow."""
    both = _Board(1, HOOPS, [("Marlow State", 0.5), ("Lakeside", 0.3), ("Marlow", 0.2)])
    cards, said = _leaders([both], "marlow march madness")
    assert (
        cards[0]["top_outcomes"][0]["name"] == "Marlow" and said == {}
    ), "moved and marked"
    no_number = _Board(
        1, HOOPS, [("Marlow State", 0.5), ("Lakeside", 0.3), ("Marlow", None)]
    )
    cards, said = _leaders([no_number], "marlow march madness")
    assert cards[0]["top_outcomes"][0]["name"] == "Marlow State" and said == {}
    # With no "Marlow" on the board the longer name is the only match, as it always was.
    only = _Board(1, HOOPS, [("Marlow State", 0.5), ("Lakeside", 0.3)])
    assert _leaders([only], "marlow march madness")[1] == {
        1: {"outcome_id": 10, "entity_id": None}
    }


def test_a_leader_whose_price_is_withheld_is_not_said():
    board = _Board(1, HOOPS, [("Marlow", 0.40), ("Lakeside", 0.39)])
    cards = [_served(board, "marlow march madness")]
    said = route._search_named_leaders(
        [board], cards, _typed("marlow march madness"), {1: {10}}, ()
    )
    assert said == {}


def test_a_leader_named_through_the_registry_carries_the_registrys_thing():
    from app.utils.cu_entity_search import NamedEntity

    reds = NamedEntity(9, "the reds", frozenset({"marlow", "marlow reds", "the reds"}))
    board = _Board(1, HOOPS, [("Marlow", 0.40), ("Lakeside", 0.39)], tied=[9])
    _cards, said = _leaders([board], "reds march madness", named_entities=(reds,))
    assert said == {1: {"outcome_id": 10, "entity_id": 9}}
    _cards, said = _leaders([board], "marlow march madness", named_entities=(reds,))
    assert said == {
        1: {"outcome_id": 10, "entity_id": 9}
    }, "by its words, and the thing is known"


def test_cards_and_markets_are_paired_by_id_and_a_card_with_no_market_is_skipped():
    one = _Board(1, HOOPS, [("Marlow", 0.40), ("Lakeside", 0.39)])
    two = _Board(
        2, "NCAA Tournament 2030: top seeds", [("Marlow", 0.6), ("Lakeside", 0.2)]
    )
    cards = [_served(two, "marlow march madness"), _served(one, "marlow march madness")]
    stray = {
        "id": 99,
        "name": "x",
        "top_outcomes": [{"id": 990, "name": "Marlow", "probability": 0.5}],
    }
    said = route._search_named_leaders(
        [one, two], [*cards, stray, {"id": 1}], _typed("marlow march madness"), {}, ()
    )
    assert said == {
        1: {"outcome_id": 10, "entity_id": None},
        2: {"outcome_id": 20, "entity_id": None},
    }
