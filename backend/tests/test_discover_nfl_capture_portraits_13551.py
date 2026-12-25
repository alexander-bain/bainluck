"""Discover #13551. Bind each exact football subject to the captured ESPN ID."""

import pytest

from app.utils.discover_image_policy import sanitize_discover_feed_item

# ESPN summary 401872660 and the repository's NFL player prop captures.
PLAYERS = {
    "Bhayshul Tuten": 4882093,
    "Brenton Strange": 4430539,
    "Brian Thomas Jr.": 4432773,
    "C.J. Stroud": 4432577,
    "Cam Little": 4686361,
    "Chris Rodriguez Jr.": 4362619,
    "Dallas Goedert": 3121023,
    "Dalton Kincaid": 4385690,
    "Dalton Schultz": 3117256,
    "David Montgomery": 4035538,
    "Dawson Knox": 3930086,
    "DJ Moore": 3915416,
    "Jake Elliott": 3050478,
    "Jakobi Meyers": 3916433,
    "Jalen Hurts": 4040715,
    "Khalil Shakir": 4373678,
    "Makai Lemon": 4870795,
    "Nico Collins": 4258173,
    "Parker Washington": 4432620,
    "Ray Davis": 4429501,
    "Woody Marks": 4429059,
}


def total(
    player="Jalen Hurts",
    *,
    season="2030-31",
    sport="football",
    outcome="25.5+ passing TDs",
):
    return {
        "type": "futures",
        "data": {
            "name": f"Pro Football: {player} {season} Regular Season Passing Touchdowns",
            "category": "championship",
            "llm_sport_category": sport,
            "market_type": "field",
            "top_outcomes": [{"name": outcome, "probability": 0.6}],
        },
    }


def portrait_id(item):
    data = sanitize_discover_feed_item(item)["data"]
    if data.get("image_presentation") == "portrait":
        return data["image_url"]
    return None


@pytest.mark.parametrize("name, nfl_id", PLAYERS.items())
def test_registered_football_names_and_credits(name, nfl_id):
    item = total()
    item["data"]["name"] = "Top fantasy players"
    item["data"]["top_outcomes"][0]["name"] = name
    result = sanitize_discover_feed_item(item)
    data = result["data"]
    assert (
        data["image_url"]
        == f"https://a.espncdn.com/i/headshots/nfl/players/full/{nfl_id}.png"
    )
    assert data["image_credit"] == "ESPN NFL"
    assert data["image_source_page"] == f"https://www.espn.com/nfl/player/_/id/{nfl_id}"
    assert portrait_id(result) == data["image_url"]
    result["data"]["top_outcomes"][0]["name"] = name + " II"
    assert not portrait_id(result)


@pytest.mark.parametrize(
    "name,stat,rung,espn_id",
    [
        ("Jalen Hurts", "Passing Touchdowns", "25.5+ passing TDs", 4040715),
        ("Brian Thomas Jr.", "Receptions", "50.5+ receptions", 4432773),
        ("Nico Collins", "Receiving Yards", "1,099.5+ receiving yards", 4258173),
        ("Jahmyr Gibbs", "Rushing Touchdowns", "10.5+ rushing TDs", 4429795),
    ],
)
def test_named_totals_keep_the_portrait_through_replay(name, stat, rung, espn_id):
    item = total(name, outcome=rung)
    item["data"]["name"] = f"Pro Football: {name} 2030-31 Regular Season {stat}"
    resolved = sanitize_discover_feed_item(item)
    assert (
        portrait_id(resolved)
        == f"https://a.espncdn.com/i/headshots/nfl/players/full/{espn_id}.png"
    )
    assert resolved["data"]["top_outcomes"] == item["data"]["top_outcomes"]
    resolved["data"]["name"] = resolved["data"]["name"].replace(name, name + " Jr.")
    assert not portrait_id(resolved)


@pytest.mark.parametrize(
    "item",
    [
        total("Jalen Hurt"),
        total("Hurts"),
        total("Jalen Hurts Jr."),
        total("Brian Thomas"),
        total("Chris Rodriguez"),
        total("Jalen Hurts and C.J. Stroud"),
        total("Jalen Hurts", sport="basketball"),
        total("Jalen Hurts", season="2030-32"),
        total("Jalen Hurts", outcome="25.5+ rushing TDs"),
        total("Jalen Hurts", outcome="25.5+ passing yards"),
        total("Jalen Hurts", outcome="Yes"),
        total("Jalen Hurts", outcome="Nico Collins"),
        total("Jalen Hurts Jr.", outcome="Jalen Hurts"),
    ],
)
def test_shared_names_fragments_and_wrong_stat_never_supply_a_portrait(item):
    assert not portrait_id(item)


def test_every_displayed_outcome_must_agree_and_real_art_wins():
    item = total()
    item["data"]["top_outcomes"].append(
        {"name": "3.5+ rushing TDs", "probability": 0.4}
    )
    assert not portrait_id(item)
    item["data"]["top_outcomes"] = []
    assert not portrait_id(item)
    item = total()
    photo = "https://upload.wikimedia.org/example.jpg"
    item["data"].update(
        image_url=photo, image_presentation="photo", image_credit="Existing credit"
    )
    assert sanitize_discover_feed_item(item)["data"]["image_url"] == photo


@pytest.mark.parametrize("name", ["Jaxson Dart", "Josh Allen"])
def test_existing_registered_nfl_portraits_still_work(name):
    assert portrait_id(total(name))
