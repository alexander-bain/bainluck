"""Synthetic title markets only. No game data or reader history."""

from types import SimpleNamespace

import pytest

from app.utils.guess_story_clusters import story_cluster, story_clusters


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Pro Football: 2003 Champion", "NFL Super Bowl XXXVII Winner"),
        ("Superbowl 37", "Will Team A win the Super Bowl in 2003?"),
        ("Pro Basketball Champion", "2002–03 NBA Finals winner"),
        ("NBA Championship Winner", "Who will win the NBA Finals?"),
        ("2003 Pro Baseball Champion", "MLB World Series Winner"),
        ("2003 Pro Hockey Champion", "Stanley Cup® Finals Winner 2002/03"),
        ("CFP Champion", "College Football Playoff National Championship Winner"),
        ("CFP National Champion", "College Football Playoff National Title"),
        ("College Football National Champion", "CFP title"),
        ("The Masters Tournament Winner", "Who wins the 2003 Masters?"),
        ("Oscars: Best Picture", "Academy Award for Best Picture"),
        ("Best Picture Winner", "Best Picture at the 75th Academy Awards"),
    ],
)
def test_venue_twins_use_the_same_story_in_both_games(a, b):
    left = SimpleNamespace(id=11, name=a, group_id="one")
    right = {"id": 12, "name": b, "event_id": 10}
    key = story_cluster(market=left)
    assert key.startswith("story:")
    assert story_cluster(market=right) == key
    assert story_cluster({"prompt": b, "cluster": "market:12"}) == key
    assert story_cluster({"cluster": key}) == key
    assert story_clusters({"source": {"market_id": 11}}, {11: left}) & story_clusters(
        {"market_id": 12}, {12: right}
    ) == {key}


@pytest.mark.parametrize(
    "name",
    [
        "NFL conference champion",
        "Super Bowl MVP Winner",
        "Super Bowl halftime performance",
        "Who wins the Super Bowl coin toss?",
        "NBA Finals Game 2 Winner",
        "College World Series Winner",
        "World Series of Poker Winner",
        "Make the Stanley Cup Final",
        "CFP Quarterfinal Winner",
        "Paris Masters Winner",
        "The Masters Top 10",
        "Oscars Best Picture Nominees",
        "Golden Globes Best Picture Winner",
        "Academy Award for Best Actor",
    ],
)
def test_other_boards_keep_their_opaque_key(name):
    assert story_cluster(market={"id": 21, "name": name}) == "market:21"


def test_ticker_and_sparse_aliases():
    assert story_clusters({"market_id": 1, "options": 9, "sources": False}) == {"market:1"}
    board = story_cluster(market={"external_id": "KXSB-03-ABC"})
    assert board == story_cluster(market={"q": "Super Bowl Winner"})
    assert board.startswith("story:")
    assert story_cluster(market={"id": 1, "external_id": "KXSBMVP-03"}) == "market:1"
    assert story_cluster({"market_id": 1, "cluster": "opaque"}) == "opaque"
    assert story_cluster({"market_id": 1}, {"group_id": "A"}) == "group:A"
    assert story_cluster({"event_id": 3}, {"group_id": "A"}) == "event:3"
    assert story_cluster(card_id=42) == "card:42"


def test_all_option_and_provenance_ids_count_but_not_other_slots():
    details = {4: {"event_id": 7}, 5: {"group_id": "blue"}}
    options = [{"market_id": "4"}, {"market_id": 5}]
    expected = {"event:7", "market:4", "market:5", "group:blue"}
    assert story_clusters({"kind": "versus", "options": options}, details) == expected
    assert (
        story_clusters({"kind": "leader", "market_id": 4, "options": options}, details)
        == expected
    )
    snapshot = [{"card_id": "e1", **opt} for opt in options] + [
        {"card_id": "h1", "market_id": 6},
        {"_writer_meta": True},
    ]
    assert story_clusters({"id": "e1"}, details, provenance=snapshot) == expected
    assert story_clusters({"id": "e2"}, details, provenance=snapshot) == frozenset()


def test_same_market_survives_different_outcome_sets_and_missing_details():
    fresh = story_clusters(
        {"kind": "four", "source": {"market_id": 4, "outcome_name": "A"}},
        {4: {"group_id": "alpha", "name": "World Series Winner"}},
    )
    assert fresh == {"group:alpha", "market:4", "story:world_series"}
    old = story_clusters(
        {"id": "s2"},
        provenance=[{"card_id": "s2", "market_id": 4, "outcome_name": "B"}],
    )
    assert fresh & old == {"market:4"}


def test_verified_board_preserves_both_ids_and_the_linked_game():
    detail = {"id": 6, "canonical_market_id": "7", "container_of_event_id": 8}
    assert story_clusters({"market_id": 6}, {6: detail}) == {
        "market:6",
        "market:7",
        "event:8",
    }
    assert story_cluster(market=detail) == "event:8"
    assert story_cluster(market={**detail, "event_id": 9}) == "event:9"
    metadata = {"id": 6, "market_metadata": {"canonical_market_id": 7}}
    assert story_cluster(market=metadata, market_id=6) == "market:7"
    assert story_clusters({"market_id": 6}, {6: metadata}) == {"market:6", "market:7"}


@pytest.mark.parametrize("invalid", [False, True, None, "", "none", 0, -1])
def test_missing_links_do_not_pool_otherwise_independent_markets(invalid):
    detail = {"id": 4, "container_of_event_id": invalid, "canonical_market_id": invalid}
    assert story_clusters({"market_id": 4}, {4: detail}) == {"market:4"}
    assert story_cluster(market=detail) == "market:4"


def test_entrant_only_leg_can_use_an_explicit_group_winner_board():
    first = {"id": 1, "name": "Team A", "group_title": "Super Bowl Winner"}
    second = {
        "id": 2,
        "name": "Team B",
        "market_metadata": {"event_title": "Pro Football Champion"},
    }
    assert (
        story_cluster(market=first)
        == story_cluster(market=second)
        == "story:super_bowl"
    )
    prop = {"id": 3, "name": "Coin toss", "group_title": "Super Bowl"}
    assert story_cluster(market=prop) == "market:3"
