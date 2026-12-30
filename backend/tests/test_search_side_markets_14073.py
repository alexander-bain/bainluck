"""The Super Bowl's ad and halftime markets are found by what a fan types (#14073).

"super bowl ads", "super bowl commercials" and "super bowl halftime" each found nothing on
the catalog copy: the venues title those markets "Will <brand> run an Ad during Super Bowl
LXI?", "Which brands will advertise during the Big Game?" and "Pro Football Championship
Halftime Show: Performers". The table of those wordings and its two rules live in
``app.utils.search_side_markets``; these tests pin the table, the rules, and that both
routes read them. Every name here is invented.
"""

from __future__ import annotations

import inspect

import pytest
from sqlalchemy.dialects import postgresql

from app.routes import events as events_route
from app.routes import search as search_route
from app.utils import search_instant_page as page_rules
from app.utils import search_side_markets as rules

AD_BOARD = ["big", "game", "advertise"]
HALFTIME_BOARD = ["pro", "football", "championship", "halftime"]


def compiled(arm) -> str:
    return str(arm.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


# --- the table ------------------------------------------------------------------------------------------


def test_every_entry_is_a_phrase_a_fan_types_and_the_venues_wordings_for_it():
    assert rules.SIDE_MARKET_ALIASES
    for typed, wordings in rules.SIDE_MARKET_ALIASES.items():
        assert len(typed) >= 2 and all(word == word.lower() for word in typed), typed
        assert typed[0] in ("super", "superbowl"), typed
        assert wordings in (rules.SUPER_BOWL_AD_WORDINGS, rules.SUPER_BOWL_HALFTIME_WORDINGS)
        assert all(wording and all(w == w.lower() for w in wording) for wording in wordings)


@pytest.mark.parametrize("word", ["ads", "ad", "commercial", "commercials"])
@pytest.mark.parametrize("name", [("super", "bowl"), ("superbowl",)])
def test_each_way_of_asking_about_the_ads_has_the_same_wordings(name, word):
    assert rules.SIDE_MARKET_ALIASES[(*name, word)] is rules.SUPER_BOWL_AD_WORDINGS


@pytest.mark.parametrize("name", [("super", "bowl"), ("superbowl",)])
def test_halftime_has_its_own(name):
    assert rules.SIDE_MARKET_ALIASES[(*name, "halftime")] is rules.SUPER_BOWL_HALFTIME_WORDINGS


def test_the_first_wording_is_the_one_that_titles_the_board_of_the_whole_question():
    assert list(rules.SUPER_BOWL_AD_WORDINGS[0]) == AD_BOARD
    assert list(rules.SUPER_BOWL_HALFTIME_WORDINGS[0]) == HALFTIME_BOARD
    assert rules.holds_wording("Which brands will advertise during the Big Game?", AD_BOARD)
    assert rules.holds_wording(
        "Pro Football Championship Halftime Show: Performers", HALFTIME_BOARD
    )
    # ... and not its yes-or-no slices.
    assert not rules.holds_wording("Will Brand 1 run an Ad during Super Bowl LXV?", AD_BOARD)
    assert not rules.holds_wording(
        "Will Song 1 be played at the 2030 Big Game halftime show?", HALFTIME_BOARD
    )


def test_between_them_the_wordings_reach_every_title_the_venues_use():
    ads = [
        "Will Brand 1 run an Ad during Super Bowl LXV?",
        "Which companies will run ads during the 2030 Big Game?",
        "Who will appear in a 2030 Big Game commercial?",
        "Which brands will advertise during the Big Game?",
    ]
    for title in ads:
        assert any(rules.holds_wording(title, list(w)) for w in rules.SUPER_BOWL_AD_WORDINGS), title
    halftime = [
        "Pro Football Championship Halftime Show: Performers",
        "Who will be in the 2030 Big Game halftime show?",
        "First song at 2030 Big Game Halftime Show?",
    ]
    for title in halftime:
        assert any(
            rules.holds_wording(title, list(w)) for w in rules.SUPER_BOWL_HALFTIME_WORDINGS
        ), title


@pytest.mark.parametrize(
    "title",
    [
        "Will Bad Bishop attend Super Bowl LXV?",  # "ad" inside Bad
        "Will Lady Marlow attend Super Bowl LXV?",
        "Will Adam Reed attend Super Bowl LXV?",  # a word that starts with it
        "Big 12 Points Per Game Leader",  # big, game, and "ad" inside Leader
        "Big East: Game 3 Leads at Halftime",  # "ads" inside Leads; halftime of another game
        "Super Bowl LXV Coin Toss Winner",
        "2030 Pro Football Champion",
    ],
)
def test_a_title_that_only_holds_the_letters_is_not_an_ad_market(title):
    assert not any(rules.holds_wording(title, list(w)) for w in rules.SUPER_BOWL_AD_WORDINGS)


def test_ad_and_ads_are_whole_words_and_the_longer_words_are_not():
    assert rules.WHOLE_WORD_TERMS == {"ad", "ads"}
    assert rules.holds_word("run an Ad during", "ad") and rules.holds_word("Ad, then", "ad")
    assert not rules.holds_word("run ads during", "ad") and rules.holds_word(
        "run ads during", "ads"
    )
    assert not rules.holds_word("Bad", "ad") and not rules.holds_word("Leads", "ads")
    assert rules.holds_word("brands will advertise", "advertise")
    assert rules.holds_word("Big Game commercials", "commercial"), "anywhere, like any alias word"
    assert not rules.holds_wording(None, AD_BOARD) and not rules.holds_wording("Ad", [])


# --- which wording leads --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "typed, leads",
    [
        (["super", "bowl", "ads"], [AD_BOARD]),
        (["Super", "Bowl", "Commercials"], [AD_BOARD]),
        (["superbowl", "ad"], [AD_BOARD]),
        (["super", "bowl", "halftime"], [HALFTIME_BOARD]),
        (["super", "bowl", "halftime", "show"], [[*HALFTIME_BOARD, "show"]]),
        (["2030", "super", "bowl", "halftime"], [["2030", *HALFTIME_BOARD]]),
        (["super", "bowl"], []),
        (["super", "bowl", "winner"], []),
        (["halftime"], []),
        (["bowl", "halftime"], []),
        (["bowl", "super", "ads"], []),  # the phrase in its order, like every alias
        (["halftime", "super", "bowl"], []),
        (["march", "madness"], []),
        ([], []),
    ],
)
def test_the_boards_wording_with_the_rest_of_the_search_kept(typed, leads):
    assert rules.lead_wordings(typed) == leads


def row(kind, text):
    return {"type": kind, "text": text}


TEAM = row("team", "Harbor State Gulls")
HUB = row("event_concept", "Riverton Bowl")
SLICE_1 = row("futures", "Will Song 1 be played at the 2030 Big Game halftime show?")
SLICE_2 = row("futures", "Will Song 2 be played at the 2030 Big Game halftime show?")
BOARD = row("futures", "NFL Championship Halftime Show: Performers")  # as a reader is shown it


def first(rows, wordings):
    return rules.lead_rows_first(
        rows, wordings, is_market=lambda r: r["type"] == "futures", title_of=lambda r: r["text"]
    )


def test_the_board_takes_the_first_market_place_and_no_other_row_moves():
    rows = [TEAM, SLICE_1, HUB, SLICE_2, BOARD]
    shown = [["nfl", "championship", "halftime"]]
    assert first(rows, shown) == [TEAM, BOARD, HUB, SLICE_1, SLICE_2]
    assert rows == [TEAM, SLICE_1, HUB, SLICE_2, BOARD], "a new list; the one given is as it was"


def test_the_same_list_comes_back_when_there_is_nothing_to_move():
    shown = [["nfl", "championship", "halftime"]]
    led = [BOARD, SLICE_1, SLICE_2]
    assert first(led, shown) is led
    none = [TEAM, SLICE_1, SLICE_2]
    assert first(none, shown) is none
    assert first([TEAM, SLICE_1, BOARD], []) == [TEAM, SLICE_1, BOARD]
    one = [TEAM, BOARD]
    assert first(one, shown) is one


def test_the_dropdown_asks_for_the_title_as_stored_and_as_a_reader_is_shown_it():
    terms = ["super", "bowl", "halftime"]
    rows = [TEAM, SLICE_1, SLICE_2, BOARD]
    assert page_rules.side_market_board_first_in_the_dropdown(rows, terms) == [
        TEAM,
        BOARD,
        SLICE_1,
        SLICE_2,
    ]
    stored = row("futures", "Pro Football Championship Halftime Show: Performers")
    assert page_rules.side_market_board_first_in_the_dropdown([SLICE_1, stored], terms) == [
        stored,
        SLICE_1,
    ]
    ads = [
        row("futures", "Will Brand 1 run an Ad during Super Bowl LXV?"),
        row("futures", "Which brands will advertise during the Big Game?"),
    ]
    assert (
        page_rules.side_market_board_first_in_the_dropdown(ads, ["super", "bowl", "ads"])
        == ads[::-1]
    )
    for other in (["super", "bowl"], ["super", "bowl", "winner"], ["halftime"]):
        assert page_rules.side_market_board_first_in_the_dropdown(rows, other) is rows


def test_the_results_page_keeps_the_board_first_past_the_typed_word_split():
    """ "super bowl ad" is in every "... run an Ad during Super Bowl LXV?", and the
    reranker hands the lead to the titles that hold the typed words."""
    from types import SimpleNamespace

    slices = [
        SimpleNamespace(name=f"Will Brand {i} run an Ad during Super Bowl LXV?") for i in range(3)
    ]
    board = SimpleNamespace(name="Which brands will advertise during the Big Game?")
    typed = [("super", "süper"), ("bowl", None), ("ad", None)]
    assert events_route._side_market_board_first([*slices, board], typed) == [board, *slices]
    led = [board, *slices]
    assert events_route._side_market_board_first(led, typed) is led
    none = list(slices)
    assert events_route._side_market_board_first(none, typed) is none
    other = [*slices, board]
    assert (
        events_route._side_market_board_first(other, [("super", "süper"), ("bowl", None)]) is other
    )
    half = SimpleNamespace(name="Pro Football Championship Halftime Show: Performers")
    song = SimpleNamespace(name="Will Song 1 be played at the 2030 Big Game halftime show?")
    typed = [("superbowl", "super bowl"), ("halftime", None)]
    assert events_route._side_market_board_first([song, half], typed) == [half, song]
    source = inspect.getsource(events_route._rerank_search_futures)
    assert (
        source.index("_winner_boards_first(ordered, expanded, raw_query)")
        < source.index("_side_market_board_first(ordered, expanded)")
        < source.index("_exact_name_matches_first(ordered, raw_query)")
    )


# --- both routes read the one table ---------------------------------------------------------------------


def test_the_routes_phrase_tables_hold_the_entries_and_agree():
    for table in (events_route._QUERY_PHRASE_ALIASES, page_rules._QUERY_PHRASE_ALIASES):
        for typed, wordings in rules.SIDE_MARKET_ALIASES.items():
            assert table[typed] is wordings
    assert page_rules._QUERY_PHRASE_ALIASES == events_route._QUERY_PHRASE_ALIASES


def test_the_bare_name_has_no_alias_and_keeps_its_own_rule():
    """`super bowl` alone is the champion's board first (`search_winner_first`)."""
    assert ("super", "bowl") not in events_route._QUERY_PHRASE_ALIASES
    assert events_route._phrase_alias_alternatives(["super", "bowl"]) == []
    assert events_route._alias_futures_arms(["super", "bowl"]) == []
    assert events_route._alias_lead_futures_arms(["super", "bowl"]) == []
    assert events_route._alias_lead_futures_arms(["super", "bowl", "winner"]) == []


def test_what_is_typed_becomes_every_wording_but_itself():
    assert events_route._phrase_alias_alternatives(["super", "bowl", "ads"]) == [
        list(w) for w in rules.SUPER_BOWL_AD_WORDINGS
    ]
    assert events_route._phrase_alias_alternatives(["super", "bowl", "ad"]) == [
        list(w) for w in rules.SUPER_BOWL_AD_WORDINGS if w != ("super", "bowl", "ad")
    ]
    assert events_route._phrase_alias_alternatives(["super", "bowl", "halftime", "show"]) == [
        [*w, "show"] for w in rules.SUPER_BOWL_HALFTIME_WORDINGS
    ]


def test_the_statement_asks_for_ad_as_a_whole_word_and_the_longer_words_anywhere():
    arms = [compiled(arm) for arm in events_route._alias_futures_arms(["super", "bowl", "ads"])]
    assert len(arms) == len(rules.SUPER_BOWL_AD_WORDINGS)
    by_word = {w[-1]: arm for w, arm in zip(rules.SUPER_BOWL_AD_WORDINGS, arms)}
    assert "(^|[^[:alnum:]])ad([^[:alnum:]]|$)" in by_word["ad"]
    assert "(^|[^[:alnum:]])ads([^[:alnum:]]|$)" in by_word["ads"]
    assert "%advertise%" in by_word["advertise"] and "[^[:alnum:]]" not in by_word["advertise"]
    assert "%commercial%" in by_word["commercial"] and "[^[:alnum:]]" not in by_word["commercial"]
    # Another alias compiles what it always did.
    hoops = [compiled(arm) for arm in events_route._alias_futures_arms(["march", "madness"])]
    assert hoops and all("[^[:alnum:]]" not in arm for arm in hoops)


def test_the_lead_arm_is_one_of_the_arms_already_recalled():
    for typed in (
        ["super", "bowl", "ads"],
        ["superbowl", "commercials"],
        ["super", "bowl", "halftime"],
    ):
        recalled = [compiled(arm) for arm in events_route._alias_futures_arms(typed)]
        lead = [compiled(arm) for arm in events_route._alias_lead_futures_arms(typed)]
        assert len(lead) == 1 and lead[0] == recalled[0], typed
    assert events_route._alias_lead_futures_arms(["march", "madness"]) == []
    assert events_route._alias_lead_futures_arms(["nba", "finals"]) == []


def test_both_routes_give_the_board_its_place():
    """Recall alone "sounds like the fix and is not": 41 slices stood ahead of the one
    board. The results page gives it a tier of its own; the dropdown puts it first into
    its pool and first among the market rows it lists."""
    page = inspect.getsource(search_route)
    assert "_futures_alias_lead_arms = _alias_lead_futures_arms(terms)" in page
    assert "_futures_tier_whens.insert(0, (or_(*_futures_alias_lead_arms), -1))" in page
    assert "_ta_alias_lead_arms = _alias_lead_futures_arms(terms)" in page
    assert (
        "[case((or_(*_ta_alias_lead_arms), 0), else_=1).asc()] if _ta_alias_lead_arms else []"
        in page
    )
    order = page[page.index("    _ta_futures_order = (") :]
    assert order.index("*_ta_alias_lead_order,") < order.index("FuturesMarket.market_tier.asc()")
    assert "suggestions = side_market_board_first_in_the_dropdown(suggestions, terms)" in page
