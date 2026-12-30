"""#1206 / #14073: the nightly check of what the results page shows for the way a family asks.

``GOLD_FAMILY`` pairs a search with what its page must show: the market that was meant, the
option the search names stated on that market's own card, the team or concept that leads,
and for a search one letter off, the spelling the page says it answered. The matcher is
pure; the runner is driven with canned pages. Invented pages throughout.

#16893: "first:" and "shows" are asked of the page as the website draws it, a miss on
"first:" says what the page opened with, and an option that is named with no price to
state is written down and is not a miss of Search.
"""

import inspect
import re
import sys

import pytest

from app.tasks.flow_sentinel import (
    FAMILY_TIMEOUT_S,
    SEARCH_CONCURRENCY,
    _FLOW_AREA_LABELS,
    _FLOW_TITLES,
    GOLD_FAMILY,
    _run_search_gold_family,
    coverage_phrase,
    family_markers_noted,
    family_markers_unmet,
    flow_outcome,
    severity_for_result,
    _run_flow_sentinel,
)

BOARD = {
    "id": 1,
    "status": "open",
    "name": "Men's 2031 College Basketball Champion",
    "top_outcomes": [{"name": "Lakeside", "probability": 0.27}],
    "matched_outcome": {"name": "Marlow", "probability": 0.014, "rank": 31},
}
PAGE = {
    "futures": [
        BOARD,
        {
            "id": 2,
            "status": "open",
            "name": "Harbor Cup winner",
            "top_outcomes": [{"name": "Avery Stone"}],
        },
    ],
    "futures_families": [
        {
            "headline": {
                "id": 3,
                "status": "open",
                "name": "Pier Open: champion",
                "top_outcomes": [{"name": "Bo Reed"}],
            },
            "members": [
                {
                    "id": 4,
                    "status": "open",
                    "name": "Pier Open: top five",
                    "top_outcomes": [{"name": "Cy Lake"}],
                }
            ],
        }
    ],
    "teams": [
        {"name": "Harbor State Gulls", "sport_key": "basketball_ncaab"},
        {"name": "Marlow Gulls", "sport_key": "basketball_ncaab"},
    ],
    "event_concepts": [{"key": "event:awards:harbor-prize"}, {"key": "event:golf:pier-open"}],
    "did_you_mean": "Marlow March Madness",
}


def unmet(*markers, page=PAGE):
    return family_markers_unmet(page, markers)


# --- one marker at a time ---------------------------------------------------------------------


def test_a_market_is_found_by_every_word_of_its_marker_in_one_title():
    assert unmet("market:college basketball champion") == []
    assert unmet("market:COLLEGE champion") == []
    assert unmet("market:college hockey") == ["market:college hockey"]
    # the words must be one card's, not two cards' between them
    assert unmet("market:harbor champion") == ["market:harbor champion"]


def test_a_market_inside_a_family_counts():
    assert unmet("market:pier open champion") == [] and unmet("market:pier top five") == []


def test_the_first_card_is_the_first_the_page_draws_and_no_other():
    """A "market:" marker takes any card of the page. "first:" is for the searches where
    the order is the point: a winner question opens with the board that says who wins."""
    assert unmet("first:college basketball champion") == []
    assert unmet("first:harbor cup") == ["first:harbor cup"], "the second card"
    assert unmet("first:pier open") == ["first:pier open"], "a family's card, drawn after"
    assert unmet("first:college", page={"futures": []}) == ["first:college"]
    assert unmet("first:", page=PAGE) == ["first:"]


def _card(id_, name, **more):
    return {"id": id_, "status": "open", "name": name, "top_outcomes": [], **more}


def test_a_familys_member_at_the_head_of_the_flat_list_is_not_the_first_card():
    """#16893, the Checker's case. The flat list is A then B, B heads their family, and the
    page draws A inside B's card: the first card a reader sees is B."""
    a, b = _card(1, "Harbor Cup: reaches the final"), _card(2, "Harbor Cup champion")
    page = {"futures": [a, b], "futures_families": [{"headline": b, "members": [a]}]}
    assert unmet("first:harbor cup champion", page=page) == []
    assert unmet("first:reaches the final", page=page) == ["first:reaches the final"]
    # Without the family, or with it the other way round, the flat order is the page's.
    assert unmet("first:reaches the final", page={"futures": [a, b]}) == []
    other = {"futures": [a, b], "futures_families": [{"headline": a, "members": [b]}]}
    assert unmet("first:reaches the final", page=other) == []


def test_a_closed_market_at_the_head_of_the_flat_list_is_drawn_after_the_open_ones():
    old = _card(1, "Harbor Cup champion (last year)", status="closed")
    new = _card(2, "Harbor Cup champion")
    assert unmet("first:last year", page={"futures": [old, new]}) == ["first:last year"]
    assert unmet("first:harbor cup champion", page={"futures": [old, new]}) == []
    assert unmet("first:last year", page={"futures": [old]}) == [], "the only card there is"


def test_a_market_that_is_only_in_a_family_can_be_the_first_card():
    board = _card(7, "Harbor Cup champion")
    page = {"futures": [], "futures_families": [{"headline": board, "members": [_card(8, "x")]}]}
    assert unmet("first:harbor cup champion", page=page) == []


def test_a_miss_on_first_says_which_market_the_page_opened_with():
    assert family_markers_noted(PAGE, ("first:harbor cup",)) == [
        "first:harbor cup: the page opens with \"Men's 2031 College Basketball Champion\""
    ]
    assert family_markers_noted({"futures": []}, ("first:harbor cup",)) == [
        "first:harbor cup: the page draws no market"
    ]
    assert family_markers_noted(PAGE, ("first:college basketball champion",)) == []


def test_first_is_met_by_either_of_two_wordings():
    """#16893. The champion's board is served under the title its prices are blended on
    ("NFL Super Bowl Winner"), or under a venue's own while that board is not current
    ("2027 NFL Champion"). Either is the page opening with the champion's board."""
    marker = "first:harbor champion|harbor bowl winner"
    for title in ("2031 Harbor Champion", "Harbor Bowl Winner", "HARBOR bowl WINNER?"):
        assert unmet(marker, page={"futures": [_card(1, title)]}) == [], title
    for title in ("Harbor Bowl coin toss", "Harbor Bowl", "Bowl Winner", "Champion"):
        assert unmet(marker, page={"futures": [_card(1, title)]}) == [marker], title
    # every word of ONE wording: the two may not be pieced together
    pieced = {"futures": [_card(1, "Harbor Winner")]}
    assert unmet(marker, page=pieced) == [marker]
    assert unmet("first:|", page={"futures": [_card(1, "Harbor Champion")]}) == ["first:|"]
    assert family_markers_noted({"futures": [_card(1, "Harbor Bowl coin toss")]}, (marker,)) == [
        f"{marker}: the page opens with 'Harbor Bowl coin toss'"
    ]


def test_first_reads_a_title_by_its_whole_words():
    """#16893. "WNBA Champion" held "nba champion" letter for letter, so the women's
    board at the head of an "nba finals" page met the men's marker."""
    womens = {"futures": [_card(1, "WHBL Champion")]}
    assert unmet("first:hbl champion", page=womens) == ["first:hbl champion"]
    assert unmet("first:whbl champion", page=womens) == []
    assert unmet("first:hbl champion", page={"futures": [_card(1, "2031 HBL Champion")]}) == []
    # punctuation and case are not part of a word
    assert unmet("first:hbl champion", page={"futures": [_card(1, "HBL: 2031 Champion?")]}) == []
    assert unmet("first:champ", page={"futures": [_card(1, "HBL Champion")]}) == ["first:champ"]


def test_an_exact_wording_is_met_only_by_a_title_that_says_nothing_more():
    """#16893. "HBL: 2031 East Champion" holds "hbl champion" and is a conference's
    board. Written "=", a wording takes a title with no other word but its year."""
    marker = "first:=hbl champion|=hbl harbor bowl winner"
    for title in ("2031 HBL Champion", "HBL: 2031 Champion", "HBL Harbor Bowl Winner", "hbl champion?"):
        assert unmet(marker, page={"futures": [_card(1, title)]}) == [], title
    for title in (
        "HBL: 2031 East Champion",
        "HBL: 2031 West Champion",
        "HBL: East North Champion",
        "HBL: 2031 Champion Winning Conference",
        "Harbor Bowl LXV MVP Winner",
        "HBL Harbor Bowl Coin Toss Winner",
        "WHBL: 2031 Champion",
        "HBL Champion Coach",
        "HBL",
        "2031",
        "",
    ):
        assert unmet(marker, page={"futures": [_card(1, title)]}) == [marker], title
    # one wording exact and one not: each is read its own way
    mixed = "first:=hbl champion|harbor bowl"
    assert unmet(mixed, page={"futures": [_card(1, "Harbor Bowl LXV MVP Winner")]}) == []
    assert unmet(mixed, page={"futures": [_card(1, "HBL: 2031 East Champion")]}) == [mixed]
    # without "=" a wording is read as it always was
    loose = "first:hbl champion"
    assert unmet(loose, page={"futures": [_card(1, "HBL: 2031 East Champion")]}) == []
    assert unmet("first:=", page={"futures": [_card(1, "2031")]}) == ["first:="]
    assert family_markers_noted({"futures": [_card(1, "HBL: 2031 East Champion")]}, (marker,)) == [
        f"{marker}: the page opens with 'HBL: 2031 East Champion'"
    ]


def test_the_three_title_checks_are_not_met_by_a_narrower_board_at_the_head_of_the_page():
    """#16893 (Checker). Every board the title's search can reach that is not the
    champion's, as the page prints it, at the head of the page with the champion's
    board second: none meets a title check. Both of the champion's titles do."""
    from app.utils.market_label_normalization import rewrite_venue_league_vocabulary

    asked = dict(GOLD_FAMILY)
    narrower = [
        *[f"Will Brand {i} run an Ad during Super Bowl LXV?" for i in range(8)],
        *[f"Will Person {i} attend Super Bowl LXV?" for i in range(6)],
        "Super Bowl LXV MVP Winner",
        "Pro Football: 2030 NFC Champion",
        "Pro Football: 2030 AFC Champion",
        "Super Bowl LXV Coin Toss Winner",
        "Pro Football Championship MVP?",
        "Pro Football: AFC North Champion",
        "Pro Football: 2027 Champion Winning Conference",
        "NFL Conference Championship Qualifiers",
    ]
    champions = ["2027 Pro Football Champion", "Pro Football: 2027 Champion", "NFL Super Bowl Winner"]
    printed = [rewrite_venue_league_vocabulary(title) for title in narrower]
    assert "NFL: 2030 NFC Champion" in printed and "NFL: 2030 AFC Champion" in printed
    missed = 0
    for query in ("super bowl", "who will win the super bowl", "super bowl winner"):
        for title in printed:
            page = {"futures": [_card(1, title), _card(2, "NFL Super Bowl Winner")]}
            assert family_markers_unmet(page, asked[query]) == list(asked[query]), (query, title)
            missed += 1
        for title in champions:
            page = {"futures": [_card(1, rewrite_venue_league_vocabulary(title))]}
            assert family_markers_unmet(page, asked[query]) == [], (query, title)
    assert missed == 3 * 22


def _printed(title: str, sport: str | None = None) -> str:
    """A stored title as the results page prints it (`_futures_card`'s own three steps)."""
    from app.utils.market_display_name import rewrite_question_colon_display
    from app.utils.market_label_normalization import rewrite_venue_league_vocabulary
    from app.utils.plain_total_title import plain_total_title

    return plain_total_title(
        rewrite_question_colon_display(rewrite_venue_league_vocabulary(title)), sport
    )


# Every board that is not the title's own, as two venues store it. Conference, division,
# region, MVP, cup, seed and who-reaches-it boards; the women's league beside the men's.
_NOT_THE_TITLE = {
    "nba finals": (
        [
            "Pro Basketball Eastern Conference Champion",
            "Pro Basketball Western Conference Champion",
            "NBA: 2031 Eastern Conference Champion",
            "NBA: 2031 Western Conference Champion",
            "Seed of Pro Basketball Champion",
            "First-Time Pro Basketball Champion this Season?",
            "9th Straight Different Pro Basketball Champion",
            "2030 Pro Basketball Cup Champion",
            "NBA: 2030 NBA Cup Winner",
            "NBA: 2030 NBA Cup MVP",
            "Pro Basketball Atlantic Division Winner",
            "Pro Basketball Pacific Division Winner",
            "Pro Basketball MVP Winner",
            "NBA: 2030-31 MVP",
            "Pro Basketball Finals MVP Winner",
            "Pro Basketball Eastern Conference Finals MVP Winner",
            "Pro Basketball Finals Matchup",
            "Pro Basketball Finals Outcome",
            "Conference to Win Pro Basketball Finals",
            "NBA: 2031 Finals Winning Conference",
            "NBA Playoffs: 2031 Finals Exact Matchup",
            "NBA Playoffs: Team to advance to Eastern Conference Finals",
            "Pro Basketball Playoff Qualifiers",
            "NBA: Team to Make Playoffs",
            "Pro Basketball Regular Season MVP to Win the Championship",
            "Pro Basketball Eastern Conference #1 Seed",
            "Women's Pro Basketball Champion",
            "WNBA: 2031 Champion",
            "Women's Pro Basketball Finals Matchup",
            "Women's Pro Basketball MVP Winner",
            "WNBA Playoffs: Team to advance to 2031 Finals",
            "Basketball Champions League: 2031 Champion",
            "NBA",
        ],
        ["2031 Pro Basketball Champion", "NBA: 2031 Champion", "NBA Championship Winner"],
    ),
    "world series": (
        [
            "Pro Baseball American League Champion",
            "Pro Baseball National League Champion",
            "MLB: 2031 American League Champion",
            "MLB: 2031 National League Champion",
            "Pro Baseball AL East Division Winner",
            "Pro Baseball NL West Division Winner",
            "Pro Baseball World Series MVP Winner",
            "Pro Baseball MVP Winner",
            "MLB: 2031 AL MVP",
            "Pro Baseball World Series Matchup",
            "MLB Playoffs: Team to advance to 2031 World Series",
            "Pro Baseball Playoff Qualifiers",
            "MLB: Team to Make Playoffs",
            "League to Win the World Series",
            "Seed of Pro Baseball Champion",
            "First-Time Pro Baseball Champion this Season?",
            "College World Series Champion",
            "Little League World Series Champion",
            "Switzerland National League Champion",
            "Pro Baseball · Games Played in the 2031 Season",
            "World Series",
        ],
        ["2031 Pro Baseball Champion", "MLB World Series Champion 2031", "World Series Winner"],
    ),
    "march madness": (
        [
            "Conference of the DI Men's College Basketball National Champion",
            "Conference of the DI Women's College Basketball National Champion",
            "College Basketball Men's Big East Championship Game Qualifiers",
            "College Basketball Men's Big East Champion",
            "2031 Men's College Basketball East Region Champion",
            "Men's College Basketball Tournament: East Region Winner",
            "Men's College Basketball Tournament: #1 Seeds",
            "Men's College Basketball Tournament: Top 4 Seeds",
            "Men's NCAA Tournament Most Outstanding Player Winner",
            "NCAA Tournament 2031: Team to advance to the Final Four",
            "NCAA Tournament 2031: Conference With the Most Teams",
            "Which teams will be a #1 seed in the 2031 NCAA Tournament?",
            "Harbor State, Marlow and Pier Tech to make the 2031 men's college basketball tournament",
            "Will Harbor State reach the 2031 NCAA Men's Basketball Final Four?",
            "College Basketball (M): Undefeated Regular Season",
            "College Basketball (M): #1 Ranked Team on Mar 1 AP Poll",
            "NCAA Football: 2031 National Champion",
            "Men's 2031 College Hockey Champion",
            "College Basketball",
        ],
        [
            "2031 Men's College Basketball National Champion",
            "Men's 2031 College Basketball Champion",
            "NCAAB Championship Winner",
            "2031 Women's College Basketball National Champion",
            "Women's 2031 College Basketball Champion",
        ],
    ),
}
_SAME_TITLE = {"world series winner": "world series", "who will win march madness": "march madness"}


@pytest.mark.parametrize("query", [*_NOT_THE_TITLE, *_SAME_TITLE])
def test_the_other_title_checks_are_not_met_by_a_narrower_board_either(query):
    """#16893, the three checks #16946 left loose. Every board the search can reach that
    is not the title's own, as the page prints it, drawn first with the title's board
    second: the check misses and says which title led. Each of the title's own passes."""
    narrower, champions = _NOT_THE_TITLE[_SAME_TITLE.get(query, query)]
    asked = dict(GOLD_FAMILY)[query]
    (title_check,) = [marker for marker in asked if marker.startswith("first:=")]
    right = _card(2, _printed(champions[0]))
    for stored in narrower:
        wrong = _card(1, _printed(stored))
        for page in (
            {"futures": [wrong, right]},
            {"futures": [right, wrong], "futures_families": [{"headline": wrong, "members": [right]}]},
        ):
            # The title's board is on the page and does not lead: that one check, alone.
            assert family_markers_unmet(page, asked) == [title_check], (stored, wrong["name"])
            assert family_markers_noted(page, asked) == [
                f"{title_check}: the page opens with {wrong['name']!r}"
            ]
        # The title's board is nowhere on the page: everything asked is missed, whatever
        # words the cards that are there happen to hold (the Checker's case on #16963).
        for beside in ([], [_card(3, _printed(narrower[0]))], [_card(3, _printed(narrower[-1]))]):
            assert family_markers_unmet({"futures": [wrong, *beside]}, asked) == list(asked), (
                stored,
                [card["name"] for card in beside],
            )
    for stored in champions:
        own = _card(1, _printed(stored))
        for other in (None, *(_card(2, _printed(title)) for title in narrower)):
            pages = [{"futures": [own, other] if other else [own]}]
            if other:
                pages.append(
                    {
                        "futures": [other, own],
                        "futures_families": [{"headline": own, "members": [other]}],
                    }
                )
            for page in pages:
                # Everything asked is met, with or without a second card and whatever it says.
                assert family_markers_unmet(page, asked) == [], (stored, other and other["name"])
                assert family_markers_noted(page, asked) == []


def test_a_market_asked_by_title_is_met_by_that_board_anywhere_on_the_page():
    """A "market:" marker written as "first:" is, with "=" wordings: any card under one of
    them, and no card that only shares its words. The older form still reads letters."""
    by_title = "market:=hbl champion|=hbl finals winner"
    title, east, other = (
        _card(1, "2031 HBL Finals Winner"),
        _card(2, "HBL East Champion"),
        _card(3, "Harbor Cup champion"),
    )
    assert unmet(by_title, page={"futures": [other, east, title]}) == []
    assert unmet(by_title, page={"futures": [east, other]}) == [by_title]
    assert unmet("market:hbl champion", page={"futures": [east]}) == []
    assert unmet(by_title, page={"futures": []}) == [by_title]
    # "names:" is still asked of the cards "market:" found, and of no other.
    named = {**title, "top_outcomes": [{"name": "Lakehaven", "probability": 0.4}]}
    elsewhere = {**east, "top_outcomes": [{"name": "Lakehaven", "probability": 0.4}]}
    assert unmet(by_title, "names:lakehaven", page={"futures": [named, east]}) == []
    assert unmet(by_title, "names:lakehaven", page={"futures": [title, elsewhere]}) == [
        "names:lakehaven"
    ]


def test_a_title_search_asks_its_two_checks_by_the_same_wordings():
    """Where a search asks both, "market:" and "first:" name the same boards."""
    both = {
        query: asked
        for query, asked in GOLD_FAMILY
        if any(m.startswith("first:=") for m in asked) and any(m.startswith("market:") for m in asked)
    }
    assert {"march madness", "nba finals", "world series"} <= set(both)
    for query, asked in both.items():
        (first,) = [m for m in asked if m.startswith("first:")]
        (market,) = [m for m in asked if m.startswith("market:")]
        assert market.removeprefix("market:") == first.removeprefix("first:"), query


def test_the_title_boards_are_printed_under_the_league_and_not_the_venues_word_for_it():
    """What the sweep above rests on: a venue's "Pro Basketball" is printed "NBA"."""
    assert _printed("Pro Basketball Eastern Conference Champion") == "NBA Eastern Conference Champion"
    assert _printed("Women's Pro Basketball Champion") == "WNBA Champion"
    assert _printed("2031 Pro Baseball Champion") == "2031 MLB Champion"
    assert _printed("NBA: Team to Make Playoffs") == "NBA: teams to reach the playoffs"


def test_a_wording_is_read_into_words_the_way_a_title_is():
    """ "men's" in a wording is the two words a title's "Men's" is, straight or curly."""
    marker = "first:=men's hbl champion"
    for title in ("Men's 2031 HBL Champion", "2031 Men\u2019s HBL Champion", "MEN'S HBL CHAMPION"):
        assert unmet(marker, page={"futures": [_card(1, title)]}) == [], title
    for title in ("2031 HBL Champion", "Women's 2031 HBL Champion", "Men's HBL East Champion"):
        assert unmet(marker, page={"futures": [_card(1, title)]}) == [marker], title


def test_the_winner_questions_ask_for_the_winner_board_first():
    asked = dict(GOLD_FAMILY)
    for query in ("who will win the super bowl", "super bowl winner"):
        assert asked[query] == ("first:=nfl champion|=nfl super bowl winner",)
    assert asked["who will win march madness"] == (asked["march madness"][1],)
    assert asked["world series winner"] == (asked["world series"][1],)
    for query in ("who will win march madness", "world series winner"):
        (marker,) = asked[query]
        wordings = marker.removeprefix("first:").split("|")
        assert len(wordings) > 1 and all(w.startswith("=") for w in wordings), marker


def test_the_super_bowls_ad_and_halftime_searches_are_asked():
    """Each found nothing until its venue wordings were mapped (`search_side_markets`).
    "shows" and a word of any halftime market, not the board's own title: which venue
    lists the board changes from season to season, and RED means REAL."""
    asked = dict(GOLD_FAMILY)
    assert asked["super bowl ads"] == ("shows",)
    assert asked["super bowl commercials"] == ("shows",)
    assert asked["super bowl halftime"] == ("market:halftime",)


def test_the_bare_names_of_the_marquee_championships_ask_for_it_first_too():
    """Ruled by the owner: "super bowl" alone opens with the champion's board. Asked nightly
    for the four whose board's title was read on the catalog copy."""
    asked = dict(GOLD_FAMILY)
    assert "first:=nfl champion|=nfl super bowl winner" in asked["super bowl"]
    for query, wording in (
        ("march madness", "=men's college basketball national champion"),
        ("nba finals", "=nba champion"),
        ("world series", "=mlb world series champion"),
    ):
        (title_check,) = [marker for marker in asked[query] if marker.startswith("first:")]
        wordings = title_check.removeprefix("first:").split("|")
        assert wording in wordings
        # Not one of them loose: a loose wording is met by a conference's board.
        assert all(w.startswith("=") for w in wordings), title_check


def test_the_named_option_is_read_off_the_market_that_was_meant():
    assert unmet("market:college basketball", "names:marlow") == []
    # Avery Stone leads another card. That is not this market stating him.
    assert unmet("market:college basketball", "names:avery") == ["names:avery"]
    assert unmet("market:harbor cup", "names:avery stone") == []
    assert unmet("names:marlow") == ["names:marlow"], "with no market before it, nothing is asked"


def test_the_option_the_card_leads_with_is_stated_too():
    assert unmet("market:college basketball", "names:lakeside") == []


def test_an_option_named_with_no_price_is_named_and_written_down():
    """#16893. `stanford march madness` that night: the board was found, Stanford's
    line was on it, and the venue had no price for Stanford. Not a miss of Search."""
    markers = ("market:college", "names:marlow")
    board = {**BOARD, "matched_outcome": {"name": "Marlow", "probability": None}}
    assert family_markers_unmet({"futures": [board]}, markers) == []
    assert family_markers_noted({"futures": [board]}, markers) == [
        "names:marlow: named, with no price to state"
    ]
    assert family_markers_noted(PAGE, markers) == [], "a line with its number needs no note"
    # One card of the market that was meant states the number: nothing to write down.
    assert family_markers_noted({"futures": [board, BOARD]}, markers) == []


def test_an_option_the_card_does_not_name_is_still_a_miss():
    board = {**BOARD, "matched_outcome": None}
    markers = ("market:college", "names:marlow")
    assert family_markers_unmet({"futures": [board]}, markers) == ["names:marlow"]
    assert family_markers_noted({"futures": [board]}, markers) == []


def test_the_first_team_and_the_first_concept_are_the_ones_asked():
    assert unmet("team:harbor state") == [] and unmet("team:marlow") == ["team:marlow"]
    assert unmet("concept:event:awards:") == []
    assert unmet("concept:event:golf:") == ["concept:event:golf:"]


def test_the_spelling_the_page_answered_is_compared_whole():
    assert unmet("meant:marlow march madness") == []
    assert unmet("meant:marlow") == ["meant:marlow"]
    assert unmet("meant:marlow march madness", page={"futures": [BOARD]}) == [
        "meant:marlow march madness"
    ]


COLLECTION = {
    "state": "published",
    "id": 5,
    "revision": 2,
    "name": "Harbor Cup week",
    "slug": "harbor-cup-week",
    "destination": {"kind": "container", "slug": "harbor-cup-week", "web": "/containers/harbor-cup-week"},
    "game_count": 0,
    "question_count": 1,
}


def test_shows_is_anything_the_page_draws():
    assert unmet("shows") == []
    assert unmet("shows", page={"futures": [], "teams": [], "did_you_mean": "x"}) == ["shows"]
    for key in ("results", "futures", "futures_families", "event_concepts"):
        assert unmet("shows", page={key: [{"id": 1}]}) == [], key


def test_a_team_with_no_page_to_link_to_is_not_drawn():
    """#16893, the Checker's case: the page lists a team only with a league to link to."""
    assert unmet("shows", page={"teams": [{"name": "x"}]}) == ["shows"]
    assert unmet("shows", page={"teams": [{"name": "x", "sport_key": "soccer"}]}) == ["shows"]
    assert unmet("shows", page={"teams": [{"name": "x", "sport_key": "soccer_harbor"}]}) == []


def test_a_collection_alone_is_a_page_with_something_on_it():
    """#16893, the Checker's case, and the other way round: a draft or an empty one is not."""
    assert unmet("shows", page={"collections": [COLLECTION]}) == []
    for change in ({"state": "draft"}, {"question_count": 0}, {"destination": None}, {"id": 0}):
        assert unmet("shows", page={"collections": [{**COLLECTION, **change}]}) == ["shows"], change


@pytest.mark.parametrize("page", [None, [], "a page", {}])
def test_a_page_that_is_not_one_or_is_empty_meets_nothing(page):
    markers = ("market:college", "names:marlow", "team:gulls", "concept:event", "meant:x", "shows")
    assert family_markers_unmet(page, markers) == list(markers)


def test_a_marker_nobody_can_meet_is_a_miss_never_a_silent_pass():
    assert unmet("markets:college") == ["markets:college"]
    assert unmet("market:") == ["market:"] and unmet("team:") == ["team:"]
    assert unmet("market:college", "names:") == ["names:"]


def test_every_unmet_marker_is_reported_in_order():
    assert unmet("market:college", "team:marlow", "names:marlow", "meant:x") == [
        "team:marlow",
        "meant:x",
    ]


# --- the set -----------------------------------------------------------------------------------

KINDS = {"market", "first", "names", "team", "concept", "meant", "shows"}


def test_the_set_is_about_fifty_searches_each_asked_once():
    queries = [query for query, _markers in GOLD_FAMILY]
    assert 50 <= len(queries) <= 70 and len(set(queries)) == len(queries)
    assert all(query == query.lower().strip() and markers for query, markers in GOLD_FAMILY)


def test_the_searches_the_task_names_are_in_it():
    queries = {query for query, _markers in GOLD_FAMILY}
    named = {
        "stanford march madness",
        "stanford",
        "duke march madness",
        "rory mcilroy masters",
        "march madness",
        "nba finals",
        "super bowl",
        "oscars",
        "stanfrd",
        "march madnes",
        "wembanyma",
        "mahommes",
    }
    assert named <= queries, named - queries


def test_every_marker_is_one_the_matcher_knows_and_follows_its_market():
    for query, markers in GOLD_FAMILY:
        kinds = [marker.partition(":")[0] for marker in markers]
        assert set(kinds) <= KINDS, (query, markers)
        for at, kind in enumerate(kinds):
            if kind == "names":
                assert "market" in kinds[:at], f"{query}: names: needs a market: before it"
            if kind != "shows":
                assert markers[at].partition(":")[2].strip(), (query, markers[at])


def test_no_marker_is_a_year_a_number_or_a_record_because_markets_end():
    for query, markers in GOLD_FAMILY:
        assert not re.search(r"\d", " ".join(markers)), (query, markers)


def test_a_search_with_a_named_option_asks_for_that_options_own_line():
    asks = {query: markers for query, markers in GOLD_FAMILY}
    assert asks["stanford march madness"] == (
        "market:college basketball champion",
        "names:stanford",
    )
    assert asks["duke march madness"][1] == "names:duke"
    assert asks["rory mcilroy masters"] == ("market:masters", "names:mcilroy")
    assert sum(1 for m in asks.values() if any(x.startswith("names:") for x in m)) >= 10


def test_a_search_one_letter_off_asks_for_the_spelling_that_was_meant():
    asks = {query: markers for query, markers in GOLD_FAMILY}
    assert asks["stanfrd"][0] == "meant:stanford"
    assert asks["march madnes"][0] == "meant:march madness"
    assert asks["wembanyma"][0] == "meant:wembanyama"
    assert sum(1 for m in asks.values() if any(x.startswith("meant:") for x in m)) >= 8


# --- the runner ----------------------------------------------------------------------------------


class _Resp:
    def __init__(self, payload):
        self._p = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._p


class _Client:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def get(self, path, params=None):
        self.asked.append((path, (params or {}).get("q")))
        page = self.answer((params or {}).get("q"))
        if isinstance(page, Exception):
            raise page
        return _Resp(page)


def page_meeting(markers):
    """A page built to meet exactly these markers."""
    page: dict = {"futures": [], "teams": [], "event_concepts": []}

    def card(title: str) -> dict:
        return {
            "id": len(page["futures"]) + 1,
            "status": "open",
            "name": title,
            "top_outcomes": [{"name": "Somebody Else"}],
        }

    for marker in markers:
        kind, _, text = marker.partition(":")
        if kind == "market":
            page["futures"].append(card(text))
        elif kind == "first":
            # the title of its first wording: "=a b|c d" is met by a card titled "a b"
            page["futures"].insert(0, card(text.split("|")[0].removeprefix("=")))
        elif kind == "names":
            page["futures"][-1]["matched_outcome"] = {"name": text, "probability": 0.02}
        elif kind == "team":
            page["teams"].append({"name": text, "sport_key": "basketball_ncaab"})
        elif kind == "concept":
            page["event_concepts"].append({"key": text + "x"})
        elif kind == "meant":
            page["did_you_mean"] = text
        elif kind == "shows" and not any(page[k] for k in ("futures", "teams", "event_concepts")):
            page["teams"].append({"name": "anything", "sport_key": "basketball_ncaab"})
    return page


RIGHT = {query: page_meeting(markers) for query, markers in GOLD_FAMILY}


async def test_every_search_met_is_a_pass_and_each_is_asked_once_of_the_results_page():
    client = _Client(RIGHT.get)
    result = await _run_search_gold_family(client)
    assert result["flow"] == "search_gold_family" and result["passed"] is True
    assert result["checked"] == len(GOLD_FAMILY) and result["failures"] == []
    assert sorted(client.asked) == sorted(("/api/events/search", q) for q, _m in GOLD_FAMILY)
    assert flow_outcome(result) == "pass"
    assert result["evidence"]["ok"] == result["evidence"]["total"] == len(GOLD_FAMILY)


async def test_a_page_that_lost_the_named_options_line_is_a_miss_that_says_which():
    def answer(query):
        page = RIGHT[query]
        if query == "stanford march madness":
            page = {**page, "futures": [{**page["futures"][0], "matched_outcome": None}]}
        return page

    result = await _run_search_gold_family(_Client(answer))
    assert result["passed"] is False and flow_outcome(result) == "fail"
    assert result["failures"] == [
        {
            "query": "stanford march madness",
            "detail": "'stanford march madness' does not show: names:stanford",
        }
    ]
    assert result["evidence"]["misses"] == ["stanford march madness"]


async def test_a_miss_on_the_first_market_names_the_market_that_led():
    """#16893. `super bowl` missed `first:nfl champion` three times that night and the
    ticket could not say what the page had opened with."""

    def answer(query):
        page = RIGHT[query]
        if query == "super bowl":
            lead = {"id": 99, "status": "open", "name": "Harbor Bowl coin toss", "top_outcomes": []}
            page = {**page, "futures": [lead, *page["futures"]]}
        return page

    result = await _run_search_gold_family(_Client(answer))
    assert result["failures"] == [
        {
            "query": "super bowl",
            "detail": "'super bowl' does not show: first:=nfl champion|=nfl super bowl winner "
            "(first:=nfl champion|=nfl super bowl winner: the page opens with 'Harbor Bowl coin toss')",
        }
    ]
    [read] = [r for r in result["evidence"]["per_entity"] if r["query"] == "super bowl"]
    assert read["noted"] == [
        "first:=nfl champion|=nfl super bowl winner: the page opens with 'Harbor Bowl coin toss'"
    ]


async def test_an_option_named_with_no_price_files_nothing_and_is_in_the_evidence():
    def answer(query):
        page = RIGHT[query]
        if query == "stanford march madness":
            unpriced = {"name": "stanford", "probability": None}
            page = {**page, "futures": [{**page["futures"][0], "matched_outcome": unpriced}]}
        return page

    result = await _run_search_gold_family(_Client(answer))
    assert result["passed"] is True and result["failures"] == []
    [read] = [r for r in result["evidence"]["per_entity"] if "noted" in r]
    assert read["query"] == "stanford march madness" and read["ok"] is True
    assert read["noted"] == ["names:stanford: named, with no price to state"]


async def test_the_tickets_line_carries_only_the_notes_of_the_markers_that_missed():
    """One search misses its spelling, and its option is named with no price. The second is
    in the evidence and is not part of what the ticket says is missing."""

    def answer(query):
        page = RIGHT[query]
        if query == "stanfrd march madnes":
            unpriced = {"name": "stanford", "probability": None}
            card = {**page["futures"][-1], "matched_outcome": unpriced}
            page = {**page, "did_you_mean": None, "futures": [*page["futures"][:-1], card]}
        return page

    result = await _run_search_gold_family(_Client(answer))
    assert result["failures"] == [
        {
            "query": "stanfrd march madnes",
            "detail": "'stanfrd march madnes' does not show: meant:stanford march madness",
        }
    ]
    [read] = [r for r in result["evidence"]["per_entity"] if "noted" in r]
    assert read["noted"] == ["names:stanford: named, with no price to state"]


async def test_empty_pages_miss_every_search():
    result = await _run_search_gold_family(_Client(lambda _q: {}))
    assert result["passed"] is False and len(result["failures"]) == len(GOLD_FAMILY)
    assert result["evidence"]["ok"] == 0


async def test_when_search_cannot_be_asked_at_all_the_flow_does_not_know():
    """Search being down is the gold set's ticket. Fifty more lines of it say nothing new,
    and waiting on fifty more silent requests would starve the checks after this one."""
    client = _Client(lambda _q: RuntimeError("503"))
    result = await _run_search_gold_family(client)
    assert result["checked"] == 0 and result["failures"] == [] and result["unknown"] is True
    assert flow_outcome(result) == "unknown"
    assert len(result["evidence"]["unasked"]) == len(GOLD_FAMILY)
    assert len(client.asked) == SEARCH_CONCURRENCY, "only the first few were asked"


async def test_a_request_is_given_up_on_after_its_own_bound(monkeypatch):
    import asyncio

    # ``app.tasks.flow_sentinel`` as an attribute is the Celery task of that name.
    module = sys.modules["app.tasks.flow_sentinel"]

    async def slow(_client, _path, _params=None, headers=None):
        await asyncio.sleep(1)

    monkeypatch.setattr(module, "_get_json", slow)
    monkeypatch.setattr(module, "FAMILY_TIMEOUT_S", 0.01)
    result = await _run_search_gold_family(_Client(RIGHT.get))
    assert (
        result["unknown"] is True and "TimeoutError" in result["evidence"]["per_entity"][0]["error"]
    )
    assert FAMILY_TIMEOUT_S == 15.0


async def test_one_search_that_could_not_be_asked_is_listed_as_unasked_not_as_a_miss():
    def answer(query):
        return RuntimeError("timed out") if query == "oscars" else RIGHT[query]

    result = await _run_search_gold_family(_Client(answer))
    assert result["passed"] is False and result["checked"] == len(GOLD_FAMILY) - 1
    assert result["attempted"] == len(GOLD_FAMILY)
    assert result["failures"] == [], "a request with no answer is not a page that failed"
    assert [u["query"] for u in result["unanswered"]] == ["oscars"]
    assert "no answer" in result["unanswered"][0]["detail"]
    assert result["evidence"]["misses"] == [] and result["evidence"]["unasked"] == ["oscars"]


# --- priority: answered misses and unanswered requests, each over its own population -------------

# Invented searches throughout this section: none is a search a reader made, none is
# from a sealed round, and none is in the nightly set. What a filed issue quotes is
# asserted to come from these and from nowhere else.
INVENTED = tuple((f"harbor state gulls case {n:02d}", ("shows",)) for n in range(58))
INVENTED_RIGHT = {"teams": [{"name": "anything", "sport_key": "basketball_ncaab"}]}


async def _filed(monkeypatch, *, misses: int, timeouts: int):
    """Run the flow over the invented set and file it; return (result, what was filed).

    The first four searches are always answered (the flow stops as unknown when
    none of them is). After those come `misses` answered pages that show nothing,
    then right pages, and the last `timeouts` requests get no answer.
    """
    import app.tasks.sentinel_filing as filing

    module = sys.modules["app.tasks.flow_sentinel"]
    monkeypatch.setattr(module, "GOLD_FAMILY", INVENTED)
    queries = [q for q, _m in INVENTED]
    wrong = set(queries[SEARCH_CONCURRENCY : SEARCH_CONCURRENCY + misses])
    silent = set(queries[len(queries) - timeouts :]) if timeouts else set()
    assert not wrong & silent

    def answer(query):
        if query in silent:
            return TimeoutError("timed out")
        return {} if query in wrong else INVENTED_RIGHT

    result = await _run_search_gold_family(_Client(answer))
    sent: dict = {}

    def reconcile(**kwargs):
        sent.update(kwargs)
        return {"action": "filed", "number": 1}

    monkeypatch.setattr(filing, "reconcile_issue", reconcile)
    filed = module.file_flow_issue(result, open_issues=[])
    return result, sent, filed


@pytest.mark.parametrize(
    "misses,timeouts,priority,phrase",
    [
        # Checker's case: every answered page right, 20 of 58 requests unanswered.
        (0, 20, "p2", "0 failing of 38 answered; 20 of 58 requests got no answer"),
        (0, 19, "p2", "0 failing of 39 answered; 19 of 58 requests got no answer"),
        # Half of the requests made got no answer: the flow is broadly dark.
        (0, 28, "p2", "0 failing of 30 answered; 28 of 58 requests got no answer"),
        (0, 29, "p1", "0 failing of 29 answered; 29 of 58 requests got no answer"),
        # Half of the answered pages miss, whatever else went unanswered.
        (18, 20, "p2", "18 failing of 38 answered; 20 of 58 requests got no answer"),
        (19, 20, "p1", "19 failing of 38 answered; 20 of 58 requests got no answer"),
        # No request unanswered: the wording and the rule every flow has.
        (28, 0, "p2", "28 failing, 58 checked"),
        (29, 0, "p1", "29 failing, 58 checked"),
    ],
)
async def test_priority_reads_each_count_over_the_population_it_came_from(
    monkeypatch, misses, timeouts, priority, phrase
):
    result, sent, filed = await _filed(monkeypatch, misses=misses, timeouts=timeouts)
    assert len(result["failures"]) == misses and len(result.get("unanswered") or []) == timeouts
    assert result["checked"] == 58 - timeouts and result["attempted"] == 58
    assert coverage_phrase(result) == phrase
    assert sent["title"] == f"[Flow Sentinel] {_FLOW_TITLES['search_gold_family']} ({phrase})"
    assert f"priority:{priority}" in sent["labels"] and filed["severity"] == priority.upper()
    assert severity_for_result(result) == priority.upper()
    assert phrase in sent["red_comment"]
    for body in (sent["body"], sent["red_body"]):
        assert f"**Checks run:** {58 - timeouts}  " in body and f"**Failing:** {misses}  " in body
    for text in (sent["body"], sent["red_body"], sent["red_comment"]):
        if timeouts:
            assert f"**Requests with no answer: {timeouts} of 58**" in text
            assert "they are not counted as failing" in text
        else:
            assert "Requests with no answer" not in text


async def test_what_a_filed_issue_quotes_is_the_checks_own_fixed_searches(monkeypatch):
    """Every search an issue names is one of the flow's own listed searches.

    The flow asks a fixed list written into this module and reads no reader's
    search from anywhere, so a title, a body or a comment can quote only that
    list. Here the list is swapped for invented searches: each quoted search is
    one of them, and none of the nightly set's own entries appears.
    """
    result, sent, _filed_result = await _filed(monkeypatch, misses=3, timeouts=2)
    invented = {q for q, _m in INVENTED}
    quoted = {f["query"] for f in result["failures"]} | {u["query"] for u in result["unanswered"]}
    assert len(quoted) == 5 and quoted <= invented
    for text in (sent["title"], sent["body"], sent["red_body"], sent["red_comment"]):
        for query, _markers in GOLD_FAMILY:
            assert f"'{query}'" not in text and f"query={query}`" not in text
    for query in quoted:
        assert query in sent["body"] and query in sent["red_comment"]


async def test_with_no_request_answered_the_flow_is_unknown_and_states_no_ratio(monkeypatch):
    module = sys.modules["app.tasks.flow_sentinel"]
    monkeypatch.setattr(module, "GOLD_FAMILY", INVENTED)
    result = await _run_search_gold_family(_Client(lambda _q: TimeoutError("timed out")))
    assert result["unknown"] is True and result["checked"] == 0 and result["failures"] == []
    assert "unanswered" not in result and flow_outcome(result) == "unknown"


def test_a_flow_with_no_unanswered_list_is_prioritised_exactly_as_before():
    for failed, checked, expected in ((6, 10, "P1"), (1, 10, "P2"), (0, 0, "P2")):
        result = {"flow": "search_gold_set", "failures": [{}] * failed, "checked": checked}
        assert severity_for_result(result) == expected
    assert severity_for_result({"flow": "chart_density", "failures": [{}], "checked": 1}) == "P2"


# --- where it runs -------------------------------------------------------------------------------


def test_the_flow_is_run_with_the_other_search_checks_and_files_under_search():
    src = inspect.getsource(_run_flow_sentinel)
    dropdown = src.index('("search_gold_dropdown", _run_search_gold_dropdown)')
    family = src.index('("search_gold_family", _run_search_gold_family)')
    assert dropdown < family < src.index('("duplicate_events"')
    assert _FLOW_AREA_LABELS["search_gold_family"] == "area:search"
    assert "family-phrased" in _FLOW_TITLES["search_gold_family"]
