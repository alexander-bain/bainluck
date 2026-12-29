"""#14073: a search that asks who wins opens with the market that says who wins.

"who will win the super bowl" opened with a page of "Will <brand> run an Ad during the
Super Bowl?" markets. The rules are pure and are pinned here; the page itself is pinned on
real PostgreSQL at the end of ``tests/integration/test_search_recall_contract.py``.
"""

import inspect
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.routes import events as events_route
from app.routes import search as search_route
from app.utils import search_instant_page as page_rules
from app.utils import search_winner_first as rules

# --- does the search ask who wins ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "typed",
    [
        "who will win the super bowl",
        "Who Will Win The Stanley Cup?",
        "who wins the masters",
        "who's going to win march madness",
        "whos going to win the oscars",
        "who would win the world series",
        "super bowl winner",
        "world series winners",
        "super bowl champion",
        "nba champs",
        "team to win the nba finals",
    ],
)
def test_the_searches_that_ask_who_wins(typed):
    assert rules.asks_who_wins(typed)


@pytest.mark.parametrize(
    "typed",
    [
        "super bowl",
        "champions league",  # the event's own name
        "champions league final",
        "nfl wins",  # a win total
        "lakers win total",
        "winning division",
        "will the gulls win the super bowl",  # about one team, which has its own cards
        "winnerless",
        "",
        None,
    ],
)
def test_the_searches_that_do_not(typed):
    assert not rules.asks_who_wins(typed)


@pytest.mark.parametrize(
    "typed",
    [
        "super bowl",
        "Super Bowl",
        "the super bowl",
        "super bowl?",
        "superbowl",
        "world series",
        "The World Series",
        "stanley cup",
        "nba finals",
        "march madness",
        "masters",
        "the masters",
    ],
)
def test_the_name_of_a_marquee_championship_alone_asks_for_its_winner(typed):
    """Ruled by the owner: "super bowl" opens with the champion's board, as "who will win
    the super bowl" does, not with the ad and attendance markets that hold its name."""
    assert rules.names_a_marquee_championship(typed)
    assert rules.asks_for_the_winner(typed)
    assert not rules.asks_who_wins(typed), "it asks by being the name, not by a winner word"


@pytest.mark.parametrize(
    "typed",
    [
        "super bowl ads",  # asks about the ads
        "super bowl halftime show",
        "super bowl lxi",  # one game
        "2030 super bowl",
        "chiefs super bowl",  # a team's own cards
        "world series of poker",
        "masters degree",
        "the",
        "super",
        "bowl",
        "nba",
        "finals",
        "final four",  # not on the list
        "champions league",
        "",
        None,
    ],
)
def test_anything_more_or_less_than_the_name_does_not(typed):
    assert not rules.names_a_marquee_championship(typed)
    assert not rules.asks_for_the_winner(typed)


def test_a_winner_question_asks_for_the_winner_whatever_it_names():
    assert rules.asks_for_the_winner("harbor cup winner")
    assert not rules.names_a_marquee_championship("harbor cup winner")
    assert all(name == tuple(word.lower() for word in name) for name in rules.MARQUEE_CHAMPIONSHIPS)
    assert not any(set(name) & rules.WINNER_WORDS for name in rules.MARQUEE_CHAMPIONSHIPS)


# --- is the title a winner board ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "2030 Pro Football Champion",
        "Men's 2030 College Basketball Champion",
        "The Open Winner?",
        "Ligue 1 Champion (2030-31)",
        "Harbor League: 2030-31 Winner",
        "MLB World Series Champion 2030",
        "Pier Cup Champions",
        "Who will win the 2030 Masters?",
        "Who wins the Harbor Derby?",
        "Winner of the Pier Cup",
    ],
)
def test_a_title_that_ends_by_naming_the_winner_or_opens_by_asking(title):
    assert rules.is_winner_board(title)


@pytest.mark.parametrize(
    "title",
    [
        "Will Brand 3 run an Ad during Super Bowl LXV?",
        "Pro Football Championship Halftime Show: Performers",
        "Pro Football Championship MVP?",
        "Pro Football Champion: Winning Division",  # goes on after the word
        "Champions League top scorer",
        "2030 winner x jobs",
        "Winners circle bonus",
        "Will Marlow win the Pier Cup?",
        "",
        None,
    ],
)
def test_a_title_about_something_else(title):
    assert not rules.is_winner_board(title)


def test_the_two_patterns_say_the_same_thing_in_both_dialects():
    """One rule, written once: Python's word edge is ``\\b``, PostgreSQL's ``\\m``/``\\M``."""
    assert rules.WINNER_BOARD_SQL == (
        rf"(\m{rules._ENDS_WITH_THE_WINNER})|({rules._OPENS_BY_ASKING}\M)"
    )
    assert rules._WINNER_BOARD.pattern == (
        rf"(\b{rules._ENDS_WITH_THE_WINNER})|({rules._OPENS_BY_ASKING}\b)"
    )


# --- the event's words, and the words beyond them ---------------------------------------------------

SUPER_BOWL = [("super", "süper"), ("bowl", None)]
THE_OTHER_WORDING = [("pro", None), ("football", None), ("champion", None)]


def test_every_word_of_the_event_is_a_whole_word_of_the_title():
    assert rules.names_every_word("Super Bowl LXV Winner", SUPER_BOWL)
    assert rules.names_every_word("Süper Bowl LXV Winner", SUPER_BOWL), "either spelling"
    assert not rules.names_every_word("Superb owl winner", SUPER_BOWL)
    assert not rules.names_every_word("Super Sunday Winner", SUPER_BOWL)
    assert not rules.names_every_word(
        "Pier Championship League Winner", [("champions", None), ("league", None)]
    ), '"Championship" is not "champions"'
    assert not rules.names_every_word(
        "Pro Football Championship MVP", THE_OTHER_WORDING
    ), '"Championship" is not "champion"'
    assert not rules.names_every_word("anything", [])
    assert rules.names_every_word("Super Bowl", [("superbowl", "super bowl")])


@pytest.mark.parametrize(
    "title, wording, beyond",
    [
        ("2030 Pro Football Champion", THE_OTHER_WORDING, 0),
        ("Super Bowl LXV Winner", SUPER_BOWL, 0),  # an edition is not a word about it
        ("Who will win the 2030 Super Bowl?", SUPER_BOWL, 0),
        ("Pro Football: 2030 NFC Champion", THE_OTHER_WORDING, 1),
        ("Super Bowl LXV Coin Toss Winner", SUPER_BOWL, 2),
        ("Men's 2030 College Basketball Champion", [("college", None), ("basketball", None)], 1),
    ],
)
def test_the_words_a_title_has_beyond_the_event(title, wording, beyond):
    assert rules.other_words(title, wording) == beyond


# --- how the event of a winner question can be worded ------------------------------------------------


def wordings(typed, expanded):
    return events_route._winner_event_wordings(expanded, typed)


def test_the_winner_words_are_set_aside_and_the_nickname_gets_its_other_wording():
    assert wordings(
        "super bowl winner", [("super", None), ("bowl", None), ("winner", "champion")]
    ) == [
        [("super", None), ("bowl", None)],
        THE_OTHER_WORDING,
    ]
    assert wordings(
        "who will win march madness", [("win", None), ("march", None), ("madness", None)]
    ) == [
        [("march", None), ("madness", None)],
        [("college", None), ("basketball", None)],
        [("ncaa", None), ("tournament", None)],
    ]


def test_a_nickname_typed_as_one_word_is_looked_up_by_the_words_it_stands_for():
    assert wordings("superbowl winner", [("superbowl", "super bowl"), ("winner", "champion")]) == [
        [("superbowl", "super bowl")],
        THE_OTHER_WORDING,
    ]


def test_champions_is_the_events_name_and_keeps_no_synonym():
    """With the synonym, "champions league winner" is every "... League ... Winner"."""
    assert wordings(
        "champions league winner",
        [("champions", "winner"), ("league", None), ("winner", "champion")],
    ) == [[("champions", None), ("league", None)]]


def test_the_bare_name_of_a_marquee_championship_is_worded_like_its_winner_question():
    assert wordings("super bowl", [("super", None), ("bowl", None)]) == [
        [("super", None), ("bowl", None)],
        THE_OTHER_WORDING,
    ]
    assert wordings("superbowl", [("superbowl", "super bowl")]) == [
        [("superbowl", "super bowl")],
        THE_OTHER_WORDING,
    ]
    assert wordings("stanley cup", [("stanley", None), ("cup", None)]) == [
        [("stanley", None), ("cup", None)],
        [("pro", None), ("hockey", None), ("champion", None)],
    ]
    assert wordings("nba finals", [("nba", None), ("finals", None)]) == [
        [("nba", None), ("finals", None)],
        [("pro", None), ("basketball", None), ("champion", None)],
    ]


def test_the_article_of_a_bare_name_is_not_one_of_the_events_words():
    """"the masters" is the Masters: a board titled "Masters Tournament Winner" holds no
    "the". A winner question keeps every word the route hands it, as before."""
    assert wordings("the masters", [("the", None), ("masters", None)]) == [[("masters", None)]]
    assert wordings("the super bowl", [("the", None), ("super", None), ("bowl", None)]) == [
        [("super", None), ("bowl", None)],
        THE_OTHER_WORDING,
    ]
    assert wordings("the masters winner", [("the", None), ("masters", None), ("winner", "champion")]) == [
        [("the", None), ("masters", None)]
    ]


def test_a_search_that_does_not_ask_or_names_no_event_has_no_wording():
    assert wordings("super bowl halftime", [("super", None), ("bowl", None), ("halftime", None)]) == []
    assert wordings("super bowl ads", [("super", None), ("bowl", None), ("ads", None)]) == []
    assert wordings("winner", [("winner", "champion")]) == []
    assert wordings(None, [("super", None)]) == []


def test_the_name_alone_gets_no_other_wording_from_the_routes_own_table():
    """The Super Bowl's, the World Series's and the Stanley Cup's boards are reached by a
    search for the winner (a winner question, or the bare name) and by a search that
    also names a team. The route's own phrase table does not hold them, so nothing else
    about such a search's statement changes."""
    for table in (events_route._QUERY_PHRASE_ALIASES, page_rules._QUERY_PHRASE_ALIASES):
        assert not set(rules.CHAMPION_BOARD_WORDINGS) & set(table)
    assert page_rules._QUERY_PHRASE_ALIASES == events_route._QUERY_PHRASE_ALIASES
    assert events_route._phrase_alias_alternatives(["super", "bowl"]) == []
    assert events_route._alias_futures_arms(["super", "bowl", "winner"]) == []


def test_other_wordings_come_from_every_table_given_and_keep_the_rest_of_the_words():
    words = ["a", "Super", "Bowl", "b"]
    assert rules.phrase_alternatives(words, rules.CHAMPION_BOARD_WORDINGS) == [
        ["a", "pro", "football", "champion", "b"]
    ]
    assert rules.phrase_alternatives(words, events_route._QUERY_PHRASE_ALIASES) == []
    for typed in (["march", "madness"], ["2030", "nba", "finals"], ["division", "series"], ["x"]):
        assert rules.phrase_alternatives(
            typed, events_route._QUERY_PHRASE_ALIASES
        ) == events_route._phrase_alias_alternatives(typed)
    assert page_rules._other_wordings(words) == [["a", "pro", "football", "champion", "b"]]


# --- the order ------------------------------------------------------------------------------------------


def market(name, shown=None, decided=False):
    return SimpleNamespace(name=name, shown=shown or name, decided=decided)


def first(markets, wordings_):
    return rules.winner_boards_first(
        markets,
        titles_of=lambda m: (m.name, m.shown),
        wordings=wordings_,
        names_it=rules.names_every_word,
        is_decided=lambda m: m.decided,
    )


AD = market("Will Brand 1 run an Ad during Super Bowl LXV?")
HALF = market("Pro Football Championship Halftime Show: Performers")
TOSS = market("Super Bowl LXV Coin Toss Winner")
NFC = market("Pro Football: 2030 NFC Champion", "NFL: 2030 NFC Champion")
CHAMPION = market("2030 Pro Football Champion", "2030 NFL Champion")
BOTH = [SUPER_BOWL, THE_OTHER_WORDING]


def test_the_board_with_the_fewest_other_words_leads_and_the_rest_keep_their_order():
    assert first([AD, HALF, TOSS, NFC, CHAMPION], BOTH) == [CHAMPION, AD, HALF, TOSS, NFC]


def test_boards_that_tie_all_lead_in_the_order_they_came():
    womens = market("Women's 2030 College Basketball Champion")
    mens = market("Men's 2030 College Basketball Champion")
    wins = market("College Basketball (M): Marlow Regular Season Wins")
    hoops = [[("march", None), ("madness", None)], [("college", None), ("basketball", None)]]
    assert first([wins, womens, mens], hoops) == [womens, mens, wins]


def test_a_board_found_by_its_reader_title_leads_too():
    shown_only = market("KXSB-30", "Super Bowl LXV Winner")
    assert first([AD, shown_only], BOTH) == [shown_only, AD]


def test_a_market_of_the_event_that_does_not_say_who_wins_never_leads():
    mvp = market("Super Bowl LXV MVP")  # one word beyond the event, and not a winner board
    markets = [AD, mvp]
    assert first(markets, BOTH) is markets
    assert rules.fewest_other_words([mvp.name], BOTH) is None
    assert rules.fewest_other_words([CHAMPION.name, CHAMPION.shown], BOTH) == 0
    assert not rules.is_the_events_winner_board([mvp.name], BOTH)
    assert rules.is_the_events_winner_board([CHAMPION.name], BOTH)


def test_a_board_with_nothing_left_to_ask_does_not_lead():
    old = market("2029 Pro Football Champion", decided=True)
    assert first([AD, old, CHAMPION], BOTH) == [CHAMPION, AD, old]
    assert first([AD, old], BOTH) == [AD, old]


def test_when_the_best_board_is_about_something_narrower_nothing_leads():
    narrow = market("Super Bowl LXV First Half Coin Toss Winner")
    markets = [AD, narrow]
    assert rules.other_words(narrow.name, SUPER_BOWL) > rules.MOST_OTHER_WORDS
    assert first(markets, BOTH) is markets


def test_the_same_list_comes_back_when_there_is_nothing_to_move():
    for markets in ([AD, HALF], [CHAMPION, AD], [CHAMPION], []):
        assert first(markets, BOTH) is markets
    assert first([AD, CHAMPION], []) is [AD, CHAMPION] or first([AD, CHAMPION], []) == [
        AD,
        CHAMPION,
    ]


def test_the_routes_pass_moves_nothing_for_a_search_that_does_not_ask(monkeypatch):
    monkeypatch.setattr(events_route, "futures_reader_name", lambda m: m.shown)
    monkeypatch.setattr(events_route, "_search_board_is_decided", lambda m: m.decided)
    plain = [("super", None), ("bowl", None)]
    markets = [AD, CHAMPION]
    more = [*plain, ("halftime", None)]
    assert events_route._winner_boards_first(markets, more, "super bowl halftime") is markets
    assert events_route._winner_boards_first(markets, plain, None) is markets
    # The bare name of a marquee championship asks for the winner too.
    assert events_route._winner_boards_first(markets, plain, "super bowl") == [CHAMPION, AD]
    assert events_route._winner_boards_first(markets, plain, "the super bowl") == [CHAMPION, AD]
    asked = [*plain, ("winner", "champion")]
    assert events_route._winner_boards_first(markets, asked, "super bowl winner") == [CHAMPION, AD]
    # The title a reader is shown counts as well as the stored one.
    shown_only = market("KXSB-30", "Super Bowl LXV Winner")
    assert events_route._winner_boards_first([AD, shown_only], asked, "super bowl winner") == [
        shown_only,
        AD,
    ]


# --- the statement --------------------------------------------------------------------------------------


def compiled(arm) -> str:
    return str(arm.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_one_arm_per_wording_each_a_winner_board_holding_the_events_whole_words():
    arms = events_route._winner_question_futures_arms(
        [("super", None), ("bowl", None), ("winner", "champion")], "super bowl winner"
    )
    assert len(arms) == 2
    typed, other = map(compiled, arms)
    for sql in (typed, other):
        assert rules.WINNER_BOARD_SQL.replace("\\", "\\\\") in sql or rules.WINNER_BOARD_SQL in sql
    assert "%super%" in typed and "%bowl%" in typed and "%winner%" not in typed
    assert "%pro%" in other and "%football%" in other and "%champion%" in other
    assert "(^|[^[:alnum:]])champion([^[:alnum:]]|$)" in other, "a whole word, not Championship"


def test_a_search_that_asks_for_no_winner_adds_nothing_to_the_statement():
    plain = [("super", None), ("bowl", None)]
    more = [*plain, ("halftime", None)]
    assert events_route._winner_question_futures_arms(more, "super bowl halftime") == []
    assert events_route._winner_question_futures_arms([("winner", "champion")], "winner") == []
    # The bare name of a marquee championship compiles the same two arms its winner
    # question does: the typed name, and the nickname's other wording.
    bare = events_route._winner_question_futures_arms(plain, "super bowl")
    asked = events_route._winner_question_futures_arms([*plain, ("winner", "champion")], "super bowl winner")
    assert [compiled(arm) for arm in bare] == [compiled(arm) for arm in asked] and len(bare) == 2


def test_the_arms_have_their_three_wirings_and_the_dropdown_leads_with_the_board_too():
    """Recall alone "sounds like the fix and is not" (LAT-P036): the board has to be
    recalled, be in the tier<=1 window, and lead its tier."""
    src = inspect.getsource(search_route.search_events)
    assert "_futures_winner_arms = _winner_question_futures_arms(expanded, q)" in src
    assert src.count("_futures_where_or.extend(_futures_winner_arms)") == 2
    assert "+ list(_futures_winner_arms)" in src
    assert "_futures_tier_whens.insert(0, (or_(*_futures_winner_arms), -1))" in src
    assert "func.char_length(FuturesMarket.name)" in src
    rerank = inspect.getsource(events_route._rerank_search_futures)
    assert rerank.index("_winner_boards_first(ordered, expanded, raw_query)") < rerank.index(
        "_exact_name_matches_first(ordered, raw_query)"
    ), "a market searched by its own whole name still leads"
    source = inspect.getsource(search_route)
    dropdown = source.split("ta_futures_ranked = _rerank_search_futures(")[1]
    mine = "ta_futures_ranked = _winner_boards_first(ta_futures_ranked, ta_expanded, q)"
    assert dropdown.index(mine) < dropdown.index(
        "ta_futures_ranked = _exact_name_matches_first(ta_futures_ranked, q)"
    )


# --- the dropdown ---------------------------------------------------------------------------------------


def suggestion(kind, text, top=0.3):
    return {"type": kind, "text": text, "top_outcomes": [{"name": "Marlow", "probability": top}]}


TEAM = suggestion("team", "Harbor State Gulls")
HUB = suggestion("event_concept", "Super Bowl LXV")
MVP_ROW = suggestion("futures", "NFL Championship MVP?")
AD_ROW = suggestion("futures", "Will Brand 1 run an Ad during Super Bowl LXV?")
BOARD_ROW = suggestion("futures", "2030 NFL Champion")  # as a reader is shown it
ASKED = [("super", None), ("bowl", None), ("winner", "champion")]


def test_the_winner_board_takes_the_first_market_place_and_no_other_row_moves():
    rows = [TEAM, MVP_ROW, HUB, AD_ROW, BOARD_ROW]
    out = page_rules.winner_board_first_in_the_dropdown(rows, "super bowl winner", ASKED)
    assert out == [TEAM, BOARD_ROW, HUB, MVP_ROW, AD_ROW]
    assert [row["type"] for row in out] == [row["type"] for row in rows]
    assert rows == [TEAM, MVP_ROW, HUB, AD_ROW, BOARD_ROW], "a new list; the one given is as it was"


def test_the_dropdown_is_left_alone_when_there_is_nothing_to_move():
    more = [("super", None), ("bowl", None), ("halftime", None)]
    rows = [TEAM, MVP_ROW, AD_ROW, BOARD_ROW]
    assert page_rules.winner_board_first_in_the_dropdown(rows, "super bowl halftime", more) is rows
    first = [BOARD_ROW, MVP_ROW, AD_ROW]
    assert page_rules.winner_board_first_in_the_dropdown(first, "super bowl winner", ASKED) is first
    none = [TEAM, MVP_ROW, AD_ROW]
    assert page_rules.winner_board_first_in_the_dropdown(none, "super bowl winner", ASKED) is none
    one = [TEAM, BOARD_ROW]
    assert page_rules.winner_board_first_in_the_dropdown(one, "super bowl winner", ASKED) is one


def test_a_board_with_nothing_left_to_ask_or_a_narrower_one_does_not_lead_the_dropdown():
    settled = {**BOARD_ROW, "top_outcomes": [{"name": "Marlow", "probability": 0.99}]}
    rows = [MVP_ROW, settled]
    assert page_rules.winner_board_first_in_the_dropdown(rows, "super bowl winner", ASKED) is rows
    toss = suggestion("futures", "Super Bowl LXV Coin Toss Winner")
    rows = [MVP_ROW, toss]
    assert page_rules.winner_board_first_in_the_dropdown(rows, "super bowl winner", ASKED) is rows
    assert rules.MOST_OTHER_WORDS == 1


def test_a_served_title_is_matched_as_a_reader_is_shown_it():
    wordings_ = [SUPER_BOWL, THE_OTHER_WORDING]
    shown = rules.as_shown(wordings_, lambda text: text.replace("pro football", "NFL"))
    assert shown == [SUPER_BOWL, THE_OTHER_WORDING, [("NFL", None), ("champion", None)]]
    assert rules.as_shown([SUPER_BOWL], str.upper) == [
        SUPER_BOWL
    ], "the typed words are not rewritten"
    assert not rules.is_the_events_winner_board(["2030 NFL Champion"], wordings_)
    assert rules.is_the_events_winner_board(["2030 NFL Champion"], shown)


def test_the_dropdown_has_the_same_three_wirings_and_skips_a_word_still_being_typed():
    src = inspect.getsource(search_route).split("ta_futures_where = [*futures_name_arms]")[1]
    assert "_winner_question_futures_arms(ta_expanded, q)" in src
    assert "_has_extractable_trigram(t)" in src.split("_ta_winner_arms = (")[1][:300]
    assert "ta_futures_where.extend(_ta_winner_arms)" in src
    order = src.split("_ta_futures_order = (")[1][:400]
    assert order.index("*_ta_winner_order,") < order.index("*_ta_topic_order,")
    assert "case((or_(*_ta_winner_arms), 0), else_=1).asc()" in src
    promote = src.index("suggestions = promote_answering_rows(suggestions, _ta_intent)")
    mine = src.index(
        "suggestions = winner_board_first_in_the_dropdown(suggestions, q, ta_expanded)"
    )
    assert promote < mine < src.index("_typeahead_stamp_related_game_listings(suggestions)")


# --- the page-level promotion leaves the winner board where the route put it ------------------------


def test_the_dropdown_of_a_bare_marquee_name_leads_its_markets_with_the_board():
    plain = [("super", None), ("bowl", None)]
    rows = [TEAM, MVP_ROW, HUB, AD_ROW, BOARD_ROW]
    for typed, expanded in (("super bowl", plain), ("the super bowl", [("the", None), *plain])):
        out = page_rules.winner_board_first_in_the_dropdown(rows, typed, expanded)
        assert out == [TEAM, BOARD_ROW, HUB, MVP_ROW, AD_ROW], typed


def card(name):
    return {
        "id": name,
        "name": name,
        "status": "open",
        "top_outcomes": [{"name": "Marlow", "probability": 0.2}],
    }


def test_the_title_promotion_does_not_unseat_the_winner_board():
    """ "superbowl winner": no typed word is in "2030 NFL Champion", which the promotion
    reads as a card that is not about the search, and "... Coin Toss Winner" holds them."""
    cards = [card("2030 NFL Champion"), card("Super Bowl LXV Coin Toss Winner")]
    for typed in (
        "superbowl winner",
        "super bowl winner",
        "who will win the super bowl",
        "superbowl",  # the bare name asks for the winner too (ruled by the owner)
        "super bowl",
    ):
        ctx = page_rules._build_query_context(typed)
        assert page_rules._leads_a_winner_question("2030 NFL Champion", typed, ctx), typed
        out, leader = page_rules._promote_entity_title_over_minor_outcome(cards, typed)
        assert out is cards and leader is None, typed


def test_it_still_promotes_when_the_search_asks_for_no_winner_or_the_top_card_is_not_the_board():
    ctx = page_rules._build_query_context("superbowl halftime")
    assert not page_rules._leads_a_winner_question("2030 NFL Champion", "superbowl halftime", ctx)
    asked = page_rules._build_query_context("superbowl winner")
    assert not page_rules._leads_a_winner_question(
        "Marlow Mayor Election Winner", "superbowl winner", asked
    )
    assert not page_rules._leads_a_winner_question(
        "Pro Football Championship MVP?", "superbowl winner", asked
    )
