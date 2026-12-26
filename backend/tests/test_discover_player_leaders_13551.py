"""Discover must show the right player even after a cached card changes leaders."""

import json
from pathlib import Path

import pytest

from app.utils.discover_image_policy import sanitize_discover_feed_item

_SPORTS = {"football": "nfl", "basketball": "nba", "hockey": "nhl"}
_PLAYERS = [
    ("football", "Bryce Young", 4685720),
    ("football", "Patrick Mahomes", 3139477),
    ("football", "Jaxon Smith-Njigba", 4430878),
    ("football", "Jahmyr Gibbs", 4429795),
    ("football", "Ja'Marr Chase", 4362628),
    ("football", "CeeDee Lamb", 4241389),
    ("football", "Dak Prescott", 2577417),
    ("football", "Amon-Ra St. Brown", 4374302),
    ("football", "Christian McCaffrey", 3117251),
    ("football", "James Cook III", 4379399),
    ("football", "James Cook", 4379399),
    ("basketball", "Trae Young", 4277905),
    ("basketball", "Davion Mitchell", 4278053),
    ("basketball", "Jrue Holiday", 3995),
    ("hockey", "Connor McDavid", 3895074),
    ("hockey", "Leon Draisaitl", 3114727),
    ("football", "Jeremiah Smith", 5079720),
    ("football", "CJ Carr", 5079369),
    ("football", "Trevor Lawrence", 4360310),
    ("football", "Jordan Love", 4036378),
    ("football", "Lamar Jackson", 3916387),
    ("football", "Jared Goff", 3046779),
    ("football", "Caleb Williams", 4431611),
    ("football", "Justin Herbert", 4038941),
    ("hockey", "Nathan MacKinnon", 3041969),
    ("hockey", "Macklin Celebrini", 5206628),
    ("hockey", "Jack Eichel", 3648002),
    ("basketball", "Giannis Antetokounmpo", 3032977),
    ("basketball", "Nikola Jokic", 3112335),
    ("basketball", "Nikola Jokić", 3112335),
    ("basketball", "Anthony Edwards", 4594268),
    ("basketball", "Zion Williamson", 4395628),
    ("basketball", "Tyrese Haliburton", 4396993),
    ("basketball", "Cade Cunningham", 4432166),
    ("basketball", "Ausar Thompson", 4684742),
    ("football", "Darian Mensah", 5121169),
    ("hockey", "David Pastrnak", 3114778),
    ("hockey", "David Pastrňák", 3114778),
    ("hockey", "Cale Makar", 4233563),
]


def _league(sport, name):
    if name in ("Jeremiah Smith", "CJ Carr", "Darian Mensah"):
        return "college-football"
    return _SPORTS[sport]


def _card(sport, leader, *, title="Player of the year", previous=None):
    data = {
        **(previous or {}),
        "name": title,
        "llm_sport_category": sport,
        "category": "championship",
        "top_outcomes": [{"name": leader}, {"name": "Other"}],
    }
    fresh = sanitize_discover_feed_item({"type": "futures", "data": data})
    replay = sanitize_discover_feed_item(json.loads(json.dumps(fresh)))
    if fresh["data"]["image_presentation"] == "portrait":
        assert replay == fresh
    else:
        assert replay["data"]["image_url"] == fresh["data"]["image_url"]
        assert replay["data"].get("image_source_page") == fresh["data"].get(
            "image_source_page"
        )
    return fresh["data"]


def test_each_player_already_has_the_same_verified_row_portrait():
    path = Path(__file__).parents[1] / "data/groupings/machinery_subject_art.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["subjects"]
    for sport, name, player_id in _PLAYERS:
        (row,) = [r for r in rows if name in r["aliases"] and r["kind"] == "person"]
        assert row["url"] == (
            f"https://a.espncdn.com/i/headshots/{_league(sport, name)}/players/full/{player_id}.png"
        )


@pytest.mark.parametrize(("sport", "name", "player_id"), _PLAYERS)
def test_full_player_and_sport_required_even_after_cache(sport, name, player_id):
    league = _league(sport, name)
    credit = "College Football" if league == "college-football" else league.upper()
    url = f"https://a.espncdn.com/i/headshots/{league}/players/full/{player_id}.png"
    source = f"https://www.espn.com/{league}/player/_/id/{player_id}"
    original = _card(sport, name)
    for exact in (
        original,
        _card(sport, "Yes", title=f"Will {name} win the award?"),
        _card(
            sport,
            name,
            previous={**original, "image_credit": "Old", "image_author": "Old"},
        ),
    ):
        assert exact["image_url"] == url
        assert exact["image_credit"] == f"ESPN {credit}"
        assert exact["image_source_page"] == source
        assert exact["image_presentation"] == "portrait"
        assert "image_author" not in exact
    for previous in (None, original):
        for other in (
            "Other",
            name.split()[-1],
            name + " Jr.",
            "Lee " + name,
            name + " - Remix",
        ):
            wrong = _card(sport, other, previous=previous)
            assert wrong["image_url"] != url
            assert wrong.get("image_source_page") != source
        for other_sport in ("", "music", *_SPORTS):
            if other_sport != sport:
                wrong = _card(other_sport, name, previous=previous)
                assert wrong["image_url"] != url
                assert wrong.get("image_source_page") != source
        for title in (
            f"Will Lee {name} win the award?",
            f"Will {name}-Lee win the award?",
        ):
            assert (
                _card(sport, "Yes", title=title, previous=previous)["image_url"] != url
            )


@pytest.mark.parametrize("leader", ["Jahmyr Gibbs", "CJ Carr"])
def test_changes_between_verified_players_replace_both_picture_and_credit(leader):
    first = _card("football", leader)
    second = _card("football", "Jaxon Smith-Njigba", previous=first)
    assert second == _card("football", "Jaxon Smith-Njigba")
    assert second["image_source_page"] != first["image_source_page"]
    if leader == "CJ Carr":
        assert second["image_credit"] != first["image_credit"]


def test_nba_namesake_never_lends_a_portrait_to_an_actor_or_a_sale():
    player = _card("basketball", "Anthony Edwards")
    assert player["image_credit"] == "ESPN NBA"
    for title in (
        "Will Anthony Edwards be nominated for Best Actor?",
        "Will Anthony Edwards memorabilia sell?",
    ):
        result = _card("entertainment", "Yes", title=title, previous=player)
        assert result.get("image_url") != player["image_url"]
        assert result.get("image_source_page") != player["image_source_page"]
