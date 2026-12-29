"""The dated readings behind five /evals rows: each judgement, on made-up answers.

#14071 card against page · #14072 finished games · #14076 our number against the
source's · #14078 player lines · #14081 where a market's line begins.
"""

import gzip
import json

import pytest

from app.routes import events
from scripts import audit_served_surfaces as sr
from tests.test_nba_prop_line_blend_14088 import frozen_clock  # noqa: F401
from tests.test_nba_prop_line_blend_14088 import page as nba_page  # noqa: F401

SEEN = "2097-03-01T10:00:00+00:00"
EARLIER, AFTER = "2097-03-01T09:00:00+00:00", "2097-03-01T10:05:00+00:00"


def row(n, chance, changed=EARLIER, **more):
    return {
        "id": n,
        "name": f"Choice {n}",
        "probability": chance,
        "price_changed_at": changed,
        **more,
    }


def card(*rows):
    return {"price_observed_at": SEEN, "top_outcomes": list(rows)}


@pytest.mark.parametrize(
    "on_card, on_page, verdict",
    [
        (
            [row(1, 0.60), row(2, 0.30)],
            [row(1, 0.60), row(2, 0.30), row(3, 0.10)],
            "same",
        ),
        ([row(1, 0.60)], [row(1, 0.6004)], "same"),
        ([row(1, 0.60), row(2, 0.30)], [row(1, 0.62, AFTER), row(2, 0.30)], "moved"),
        (
            [row(1, 0.60), row(2, 0.30)],
            [row(1, 0.62, EARLIER), row(2, 0.30)],
            "differs",
        ),
        # One factor for every row is a scale, even when a price moved as well.
        (
            [row(1, 0.95), row(2, 0.05)],
            [row(1, 0.9358, AFTER), row(2, 0.04925, AFTER)],
            "differs",
        ),
        ([row(1, 0.94)], [row(1, None, AFTER)], "differs"),
        ([row(1, 0.94)], [row(2, 0.94)], "differs"),
        ([row(1, 0.60, None)], [row(1, 0.50, None)], "differs"),
    ],
)
def test_a_card_against_its_page(on_card, on_page, verdict):
    assert sr.judge_card(card(*on_card), {"outcomes": on_page}) == verdict


def test_two_venues_of_one_market_are_matched_by_name():
    page = {"outcomes": [{**row(1, 0.30), "id": 901}]}
    assert sr.judge_card(card(row(1, 0.30)), page) == "same"


def line(first, last=0.5, **more):
    history = [
        {"timestamp": first, "probability": 0.2},
        {"timestamp": SEEN, "probability": last},
    ]
    return {
        "outcomes": [
            {"outcome_id": 1, "history": history},
            {"outcome_id": 2, "history": []},
        ],
        **more,
    }


@pytest.mark.parametrize(
    "answer, venue_start, whole, from_the_start",
    [
        (line("2097-01-02T08:00:00Z"), "2097-01-01T09:00:00Z", True, True),
        (line("2097-01-03T08:00:00Z"), "2097-01-01T09:00:00Z", True, False),
        (line("2096-12-01T00:00:00Z"), "2097-01-01T09:00:00Z", True, True),
        (
            line("2097-02-22T00:00:00Z", preparing=True),
            "2097-01-01T09:00:00Z",
            False,
            False,
        ),
        (line("2097-01-02T08:00:00Z"), None, True, None),
        ({"outcomes": []}, "2097-01-01T09:00:00Z", False, None),
        (
            {"outcomes": [{"outcome_id": 1, "history": []}]},
            "2097-01-01T09:00:00Z",
            False,
            None,
        ),
    ],
)
def test_where_a_line_begins(answer, venue_start, whole, from_the_start):
    assert sr.judge_line(answer, sr.when(venue_start)) == {
        "whole": whole,
        "from_the_start": from_the_start,
    }


def test_a_line_ends_at_the_number_above_it():
    page = {"outcomes": [row(1, 0.50), row(2, 0.10)]}
    assert sr.line_ends_at_the_number(line(EARLIER, 0.503), page) is True
    assert sr.line_ends_at_the_number(line(EARLIER, 0.53), page) is False
    assert (
        sr.line_ends_at_the_number(line(EARLIER), {"outcomes": [row(2, 0.50)]}) is False
    ), "the leader has no line"
    assert (
        sr.line_ends_at_the_number(line(EARLIER), {"outcomes": [row(1, None)]}) is None
    ), "the page has no number"


def finished(**more):
    return {
        "id": 7,
        "home_team": "Harbor City Gulls",
        "home_score": 98,
        "away_score": 108,
        "status": "completed",
        "completed_at": "2097-03-01T03:27:00Z",
        "hero_probability": 0.0,
        "hero_probability_source": "settled",
        "hero_settled_result": "away",
        "source_mark": {"state": "settled"},
        **more,
    }


HOME_LOST = {
    "result": "no",
    "expiration_value": "98-108",
    "close_time": "2097-03-01T03:28:00Z",
    "yes_sub_title": "Harbor City",
}


def test_a_finished_game_against_the_venues_record():
    assert sr.judge_game(finished(), HOME_LOST) == {
        "score": True,
        "winner": True,
        "closed": True,
        "minutes_after_venue": -1.0,
    }
    assert not sr.judge_game(finished(home_score=99), HOME_LOST)["score"]
    assert not sr.judge_game(finished(hero_settled_result="home"), HOME_LOST)["winner"]
    for open_part in (
        {"status": "live"},
        {"hero_probability": 0.01},
        {"hero_probability_source": "blend"},
        {"source_mark": {"state": "single"}},
    ):
        assert not sr.judge_game(finished(**open_part), HOME_LOST)["closed"], open_part


def in_play(**more):
    """Two real teams, for the venue's name of the game; everything else is made up."""
    return {
        "id": 9,
        "sport": "basketball_nba",
        "away_team": "Los Angeles Lakers",
        "home_team": "Los Angeles Clippers",
        "commence_time": "2097-03-02T03:30:00Z",
        "win_probability_sources": {"kalshi": {"value": 0.61, "updated_at": SEEN}},
        **more,
    }


GAME = "KXNBAGAME-97MAR01LALLAC"
AWAY_SIDE = {"ticker": f"{GAME}-LAL", "yes_bid_dollars": "0.38", "result": "yes"}
HOME_SIDE = {
    "ticker": f"{GAME}-LAC",
    "yes_bid_dollars": "0.6000",
    "yes_ask_dollars": "0.6400",
}


def test_the_venues_name_of_a_game():
    assert sr.venue_game(in_play()) == GAME, "evening of Mar 1 in New York"
    assert sr.venue_game(in_play(commence_time="2097-03-02T18:00:00Z")) != GAME
    assert sr.venue_game(in_play(home_team="Harbor City Gulls")) is None
    assert len(set(sr.NBA.values())) == len(sr.NBA) == 30


def test_the_home_side_of_the_venues_answer():
    sides = [AWAY_SIDE, HOME_SIDE]
    assert sr.home_side({"event": {"markets": sides}}, GAME) is HOME_SIDE
    assert sr.home_side({"event": {}, "markets": sides}, GAME) is HOME_SIDE
    assert sr.home_side({"markets": [AWAY_SIDE]}, GAME) is None
    assert sr.home_side(None, GAME) is None


def test_a_live_number_beside_the_sources_own():
    asked = sr.when(SEEN) + 20
    check = {"game": 9, "ours": 0.61, "venue": 0.62, "age": 20.0}
    assert sr.live_check(in_play(), HOME_SIDE, asked) == check
    nothing_to_compare = [
        (in_play(win_probability_sources=None), HOME_SIDE),
        (in_play(), None),
        (in_play(), {**HOME_SIDE, "yes_bid_dollars": ""}),
        (in_play(), {**HOME_SIDE, "yes_ask_dollars": None}),
    ]
    for game, side in nothing_to_compare:
        assert sr.live_check(game, side, asked) is None


BOX = {
    "Renée Ápple-Smith": {
        "points": 25.0,
        "rebounds": 9.0,
        "three pointers": 4.0,
        "steals": 2.0,
    }
}


def prop(
    name,
    limit,
    said,
    *,
    stat="points",
    player="Renee Apple Smith",
    kind="count_at_least",
    **more,
):
    return {
        "outcome_name": name,
        "threshold": limit,
        "hit": said,
        "is_winner": None,
        "player": {"name": player},
        "stat": {"key": stat},
        "line": {"kind": kind},
        "_market_id": 5,
        **more,
    }


@pytest.mark.parametrize(
    "line_row, verdict",
    [
        (prop("Renee Apple Smith: 25+", 25, True), "right"),
        (prop("Renee Apple Smith: 26+", 26, True), "wrong"),
        (prop("Over", 24.5, True), "right"),
        (prop("Under", 24.5, True), "wrong"),
        (prop("Under", 25.5, True), "right"),
        (prop("Over", 25, True, kind=None), "wrong"),
        (prop("Over", 24.5, None, is_winner=True), "right"),
        (prop("Over", 24.5, None), "left open"),
        (prop("Over", 4.5, None, stat="three_pointers_made"), "left open"),
        (prop("Over", 24.5, None, player="Sat Out"), "not checked"),
        (prop("Over", 24.5, True, player="Renee Apple Smith Jr."), "right"),
        (prop("Over", 24.5, True, player="Somebody Else"), "not checked"),
        (prop("Over", 24.5, True, stat="double doubles"), "not checked"),
        ({"outcome_name": "Over", "threshold": None, "hit": True}, "not checked"),
        # Some lines name the player and the count only in the market's own name.
        (
            {
                "market_name": "Renee Apple-Smith: Steals O/U 1.5",
                "outcome_name": "Over",
                "threshold": 1.5,
                "hit": True,
            },
            "right",
        ),
        (
            {
                "market_name": "Renee Apple-Smith: Steals O/U 1.5",
                "outcome_name": "Under",
                "threshold": 1.5,
                "hit": True,
            },
            "wrong",
        ),
        (
            {
                "market_name": "Renee Apple-Smith: Charges Drawn O/U 1.5",
                "outcome_name": "Under",
                "threshold": 1.5,
                "hit": True,
            },
            "not checked",
        ),
    ],
)
def test_a_player_line_against_the_box_score(line_row, verdict):
    assert sr.judge_prop(line_row, BOX) == verdict


@pytest.mark.parametrize(
    "limit, kind, yes_wins",
    [
        (24, "count_at_least", True),
        (25, "count_at_least", True),  # exactly the number: "25+" is reached
        (26, "count_at_least", False),
        (24, None, True),
        (25, None, False),  # exactly the number: "more than 25" is not
        (26, None, False),
    ],
)
def test_no_is_judged_as_the_opposite_of_yes(limit, kind, yes_wins):
    """#14078: a right No was called wrong at, above and below the number."""
    for said, answer in (
        ("Yes", yes_wins),
        ("No", not yes_wins),
        (" no ", not yes_wins),
    ):
        assert sr.judge_prop(prop(said, limit, answer, kind=kind), BOX) == "right"
        assert sr.judge_prop(prop(said, limit, not answer, kind=kind), BOX) == "wrong"
    assert sr.judge_prop(prop("No", limit, None, kind=kind), BOX) == "left open"


def test_an_under_does_not_win_on_the_number_itself():
    assert sr.judge_prop(prop("Under", 25, False, kind=None), BOX) == "right"
    assert sr.judge_prop(prop("Over", 25, False, kind=None), BOX) == "right"


@pytest.mark.parametrize("name", ["Noah Vale: 25+", "Underwood: 25+", "Nolan Reyes"])
def test_a_player_whose_name_begins_like_a_side_is_not_one(name):
    assert sr.judge_prop(prop(name, 25, True), BOX) == "right"


def judged(
    verdict, *, game=1, market=1, behind=(), player="a", count="points", reaches=5
):
    row = {
        "game": game,
        "market": market,
        "contributing_markets": [market, *behind],
        "player": player,
        "count": count,
        "reaches": reaches,
    }
    return row, verdict


@pytest.mark.parametrize("verdict", ["left open", "right", "wrong"])
@pytest.mark.parametrize("with_both_sides, sides", [(0, 35), (16, 51), (35, 70)])
def test_the_second_side_of_a_market_is_not_a_second_line(
    verdict, with_both_sides, sides
):
    """Five games of seven three-pointer lines: Over alone, then Under for some, then for all."""
    overs = [judged(verdict, game=n // 7, market=n, player=f"p{n}") for n in range(35)]
    counted = sr.count_props(overs + overs[:with_both_sides])
    key = verdict.replace(" ", "_")
    assert counted["sides"][key] == sides
    assert counted["primary_markets"][key] == counted["lines"][key] == 35
    assert counted["contributing_markets"] == 35
    assert len(counted["wrong_sides"]) == (sides if verdict == "wrong" else 0)
    assert len(counted["left_open_sides"]) == (sides if verdict == "left open" else 0)


def test_a_board_is_one_market_and_two_sources_can_share_a_line():
    board = [
        judged("right", market=1, player=who, reaches=n)
        for who in "ab"
        for n in (5, 10)
    ]
    other_source = [judged("right", market=2, player="a", reaches=5)]
    another_game = [judged("right", game=2, market=3, player="a", reaches=5)]
    counted = sr.count_props(board + other_source + another_game)
    assert (counted["sides"]["right"], counted["lines"]["right"]) == (6, 5)
    assert counted["primary_markets"]["right"] == counted["contributing_markets"] == 3


@pytest.mark.parametrize(
    "limit, kind, reaches",
    [
        (5, "count_at_least", 5),
        (4.5, "count_at_least", 5),
        (4.5, None, 5),
        (5, None, 6),
        (None, None, None),
    ],
)
def test_five_or_more_and_over_four_and_a_half_reach_the_same_number(
    limit, kind, reaches
):
    assert sr._reaches(prop("Over", limit, True, kind=kind)) == reaches


def test_a_line_that_names_nobody_is_told_apart_by_its_market():
    unnamed = [
        judged("not checked", market=n, player="", count=None) for n in (1, 1, 2)
    ]
    assert sr.count_props(unnamed)["lines"]["not_checked"] == 2


def test_a_line_is_counted_once_under_its_worst_side():
    order = ["wrong", "left open", "right", "not checked"]
    for worst in range(4):
        for rows in (order[worst:], order[worst:][::-1]):
            counted = sr.count_props([judged(verdict) for verdict in rows])
            for unit in ("primary_markets", "lines"):
                assert counted[unit] == {
                    verdict.replace(" ", "_"): int(verdict == order[worst])
                    for verdict in order
                }


@pytest.mark.parametrize(
    "row",
    [
        {"_market_id": 1, "_market_ids": [2, 1]},
        {"_market_id": 1, "_market_ids": [2, 2, 1]},
        {"_market_id": 3, "_market_ids": [1, 2]},
        {"_market_id": 7},
        {"_market_id": 7, "_market_ids": []},
        {"_market_id": 7, "_market_ids": None},
        {"_market_id": None},
        {"market_name": "no provenance"},
    ],
)
def test_the_markets_behind_a_row_are_the_ones_the_page_counts(row):
    contributors = sr._contributors(row)
    assert set(contributors) == events._row_market_ids(row)
    assert contributors == sorted(set(contributors))


def judge_as_served(rows, box, folder):
    """The page's own rows, saved and read back the way a reading is."""
    answer = {
        "at": sr.when(SEEN),
        "page": finished(box_score_data={"players": box}),
        "venue_home": None,
        "props": rows,
    }
    saved = gzip.compress(json.dumps(answer, default=str).encode())
    (folder / "game_7.json.gz").write_bytes(saved)
    return sr.judge(folder)["player_lines"]


@pytest.mark.parametrize("over_hit, assists", [(True, 7.0), (False, 4.0)])
async def test_two_sources_joined_in_one_row_are_two_markets_and_one_verdict(
    nba_page, tmp_path, over_hit, assists  # noqa: F811
):
    """Kalshi's 6+ and Polymarket's O/U 5.5 on one finished game, through the real page.

    Only Polymarket has settled, so its market carries the verdict. Kalshi's stands
    behind the row and gets none.
    """
    payload, _ = await nba_page(finished=True, over_hit=over_hit)
    (row,) = payload["player_props"]
    assert (row["_market_id"], row["_market_ids"]) == (52, [51, 52])
    assert row["hit"] is over_hit
    box = {"Jordan Taylor": {"assists": assists}}
    for said, verdict in ((over_hit, "right"), (not over_hit, "wrong")):
        counted = judge_as_served([{**row, "hit": said}], box, tmp_path)
        one = {"wrong": 0, "left_open": 0, "right": 0, "not_checked": 0, verdict: 1}
        assert counted["sides"] == counted["lines"] == counted["primary_markets"] == one
        assert counted["contributing_markets"] == 2
        for side in counted["wrong_sides"]:
            assert (side["market"], side["contributing_markets"]) == (52, [51, 52])


@pytest.mark.parametrize("verdict", ["right", "wrong", "left open"])
@pytest.mark.parametrize("board_is_primary, primary", [(True, 1), (False, 2)])
def test_a_shared_board_and_two_markets_joined_to_it_are_three(
    verdict, board_is_primary, primary
):
    """Two players on one board, each joined with an Over/Under market of his own."""
    board, key = 51, verdict.replace(" ", "_")
    rows = [
        (
            judged(verdict, market=board, behind=[own], player=who)
            if board_is_primary
            else judged(verdict, market=own, behind=[board], player=who)
        )
        for who, own in (("a", 52), ("b", 53))
    ]
    counted = sr.count_props(rows)
    assert counted["contributing_markets"] == 3
    assert counted["primary_markets"][key] == primary
    assert counted["sides"][key] == counted["lines"][key] == 2


def test_a_joined_result_says_nothing_about_the_other_market():
    joined = judged("right", market=52, behind=[51])
    its_own = judged("left open", market=51, player="b")
    counted = sr.count_props([joined, its_own])
    assert (
        counted["primary_markets"]["right"],
        counted["primary_markets"]["left_open"],
    ) == (1, 1)
    assert counted["contributing_markets"] == 2


def test_the_same_market_number_in_two_games_is_two_markets():
    counted = sr.count_props([judged("right", game=game) for game in (1, 2)])
    assert counted["primary_markets"]["right"] == counted["contributing_markets"] == 2


def test_a_row_without_a_market_adds_none():
    row, verdict = judged("right")
    unstamped = {**row, "market": None, "contributing_markets": []}
    counted = sr.count_props([(unstamped, verdict)])
    assert sum(counted["primary_markets"].values()) == 0
    assert (counted["contributing_markets"], counted["lines"]["right"]) == (0, 1)


def test_the_whole_reading_counts_what_was_saved(tmp_path):
    def save(name, record, at=SEEN):
        record = {"at": sr.when(at), **record}
        (tmp_path / f"{name}.json.gz").write_bytes(
            gzip.compress(json.dumps(record).encode())
        )

    same = {"id": 11, "outcomes": [row(1, 0.50)], "created_at": SEEN}
    save(
        "market_11",
        {
            "card": card(row(1, 0.50)),
            "page": same,
            "week": line(EARLIER),
            "line": line(EARLIER),
            "venue_start": sr.when(EARLIER),
        },
    )
    save(
        "market_12",
        {
            "card": card(row(1, 0.60)),
            "page": {**same, "id": 12},
            "week": line(EARLIER, 0.9),
            "line": line(EARLIER, preparing=True),
            "venue_start": None,
        },
    )
    # Met on its first day, and its line begins three days later. Then one that we met three days late.
    late = {"line": line("2097-03-04T10:00:00Z", 0.5), "venue_start": sr.when(SEEN)}
    save("market_13", {"card": card(row(1, 0.50)), "page": {**same, "id": 13}, **late})
    save(
        "market_14",
        {
            "card": card(row(1, 0.50)),
            "page": {**same, "id": 14, "created_at": "2097-03-04T09:00:00Z"},
            **late,
        },
    )
    save(
        "game_7",
        {
            "page": finished(box_score_data={"players": BOX}),
            "venue_home": HOME_LOST,
            "props": [prop("Over", 24.5, False), prop("Over", 24.5, None)],
        },
    )
    save(
        "game_8",
        {"page": finished(id=8, home_score=97), "venue_home": HOME_LOST, "props": None},
    )
    save("game_9", {"page": finished(id=9), "venue_home": None, "props": None})
    save(
        "live_0",
        {
            "checks": [
                {"game": 7, "ours": 0.50, "venue": 0.505, "age": 10},
                {"game": 7, "ours": 0.50, "venue": 0.53, "age": 40},
            ]
        },
        at=AFTER,
    )

    reading = sr.judge(tmp_path)
    assert reading["read_from"] == "2097-03-01T10:00:00Z"
    assert reading["read_to"] == "2097-03-01T10:05:00Z"
    assert reading["cards"] == {
        "read": 4,
        "same": 3,
        "price_had_just_moved": [],
        "differs": [12],
    }
    assert reading["line_ends"] == {"read": 2, "at_the_number": 1, "elsewhere": [12]}
    assert reading["whole_lines"] == {
        "asked": 4,
        "came_at_once": 3,
        "dated": 3,
        "from_the_start": 1,
        "late_start": [13, 14],
        "met_at_the_start": 2,
        "met_at_the_start_and_late": [13],
    }
    assert reading["finished_games"] == {
        "read": 2,
        "right": 1,
        "wrong": [8],
        "not_judged": [9],
        "minutes_after_the_venue": {"middle": -1.0, "worst": -1.0},
    }
    over = {
        "game": 7,
        "market": 5,
        "contributing_markets": [5],
        "player": "renee apple smith",
        "count": "points",
        "reaches": 25,
        "side": "Over",
    }
    one_line = {"wrong": 1, "left_open": 0, "right": 0, "not_checked": 0}
    assert reading["player_lines"] == {
        "games": 1,
        "sides": {**one_line, "left_open": 1},
        "primary_markets": one_line,
        "contributing_markets": 1,
        "lines": one_line,
        "wrong_sides": [over],
        "left_open_sides": [over],
    }
    assert reading["live"] == {
        "checks": 2,
        "games": 1,
        "within_one_point": 1,
        "points_off": {"middle": 1.75, "worst": 3.0},
        "seconds_old": {"middle": 25, "worst": 40},
    }


def test_an_empty_folder_is_an_empty_reading(tmp_path):
    reading = sr.judge(tmp_path)
    assert reading["read_from"] is None and reading["cards"]["read"] == 0
    assert reading["live"]["points_off"] == {}


def made_up_site(asked, live_answers):
    """Answers like the site's and the venue's, by address. `asked` keeps every address."""
    page = {"id": 21, "created_at": SEEN, "group_id": "kalshi:KXMADE-97"}
    page["outcomes"] = [row(1, 0.50), row(2, 0.20)]
    cards = [
        {"type": "game", "data": {"id": 1}},
        {"type": "futures", "data": {"id": 21, **card(row(1, 0.50))}},
        {"type": "futures", "data": {"id": 22, **card(row(1, 0.90))}},
        {"type": "futures", "data": {"id": 23, **card(row(1, 0.90))}},
    ]
    done = finished(**in_play(id=31), box_score_data={"players": BOX})
    still_open = {**HOME_LOST, "ticker": HOME_SIDE["ticker"], "result": ""}
    settled = {**HOME_LOST, "ticker": "KXNBAGAME-97FEB28LALLAC-LAC"}
    answers = {
        sr.DISCOVER.removeprefix(sr.SITE): {"items": cards},
        "/api/futures/21?representation=verified_title": page,
        "/api/futures/21/history?hours=168": line(EARLIER),
        "/api/futures/21/history?hours=720&range=full": line(EARLIER),
        "/api/futures/22?representation=verified_title": None,
        "/events/KXMADE-97?with_nested_markets=true": {
            "event": {"markets": [{"open_time": SEEN}, {"open_time": AFTER}]}
        },
        "/api/events?sport=basketball_nba&status=completed&past_days=1&days=1&limit=50": {
            "events": [{"id": 31}, {"id": 32}, {"id": 33}]
        },
        "/api/events/31": {**done, "commence_time": "2097-03-01T03:30:00Z"},
        "/events/KXNBAGAME-97FEB28LALLAC?with_nested_markets=true": {
            "markets": [settled]
        },
        "/api/events/31/game-markets": {"player_props": [prop("Over", 24.5, True)]},
        "/api/events/32": {**done, "id": 32, "completed_at": None},
        "/api/events/33": {**done, "id": 33},
        "/api/events/33/game-markets": None,
    }

    def read(url, at_once=False, text=False):
        path = url.removeprefix(sr.SITE).removeprefix(sr.KALSHI)
        asked.append(path)
        if text:
            return "<title>Choice 1 50% - Which one? | Bain Luck</title>"
        if path == "/api/events/live":
            return {"events": live_answers.pop(0)}
        if path == f"/events/{GAME}?with_nested_markets=true":
            # In play when asked at once, beside our own number; afterwards, not settled yet.
            return {"markets": [AWAY_SIDE, HOME_SIDE if at_once else still_open]}
        return answers[path]

    return read


def test_what_is_collected_can_be_judged(tmp_path):
    asked = []
    other_sport = in_play(sport="icehockey_nhl")
    unknown = in_play(id=10, home_team="Harbor City Gulls")
    live = [[in_play(), other_sport, unknown], [in_play()], []]
    sr.collect(tmp_path, made_up_site(asked, live), cards=2, whole_lines=1)
    reading = sr.judge(tmp_path)

    assert reading["cards"]["read"] == reading["cards"]["same"] == 1
    assert reading["whole_lines"]["from_the_start"] == 1
    assert reading["finished_games"]["read"] == reading["finished_games"]["right"] == 1
    player_lines = reading["player_lines"]
    assert player_lines["games"] == player_lines["lines"]["right"] == 1
    assert (reading["live"]["checks"], reading["live"]["games"]) == (2, 1)
    assert not any("/futures/23" in path for path in asked), "only the first two cards"


def test_reads_are_spaced_out(monkeypatch):
    """A read made at once is paid for by a longer wait before the next one."""
    now, slept = [1000.0], []

    def sleep(seconds):
        slept.append(round(seconds, 1))
        now[0] += seconds

    monkeypatch.setattr(sr.time, "time", lambda: now[0])
    monkeypatch.setattr(sr.time, "sleep", sleep)

    def no_answer(*_args, **_kwargs):
        raise OSError

    monkeypatch.setattr(sr.urllib.request, "urlopen", no_answer)
    read = sr.Reader(pause=7.5)
    for at_once in (False, False, True, False):
        assert read("https://api.example.com/x", at_once=at_once) is None
    assert slept == [0.0, 7.5, 15.0]


def test_a_read_of_our_own_site_says_that_a_machine_made_it(monkeypatch):
    sent = []

    def answer(request, **_kwargs):
        sent.append(dict(request.header_items()).get("X-bainluck-origin"))
        raise OSError

    monkeypatch.setenv("BL_AGENT", "surface-check")
    monkeypatch.setattr(sr.urllib.request, "urlopen", answer)
    read = sr.Reader(pause=0)
    read(f"{sr.SITE}/api/feed")
    read(f"{sr.KALSHI}/events/KXMADE-97")
    assert sent[0] and sent[1] is None, "the venue is not told"


def test_a_refusal_ends_the_reading(monkeypatch):
    """403 and 429 mean stop. A missing page is only a missing page."""

    def answer(code):
        def refuse(*_args, **_kwargs):
            raise sr.urllib.error.HTTPError(
                "https://api.example.com/x", code, "no", {}, None
            )

        return refuse

    read = sr.Reader(pause=0)
    monkeypatch.setattr(sr.urllib.request, "urlopen", answer(404))
    assert read("https://api.example.com/x") is None
    monkeypatch.setattr(sr.urllib.request, "urlopen", answer(429))
    with pytest.raises(SystemExit):
        read("https://api.example.com/x")
