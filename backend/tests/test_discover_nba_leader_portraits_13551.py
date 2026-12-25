"""The first player supplies the headshot and its source, including on replay."""

import pytest

from app.utils.discover_image_policy import sanitize_discover_feed_item


def card(leader, second="Other", title="Pro Basketball Finals MVP Winner"):
    return {
        "type": "futures",
        "data": {
            "name": title,
            "category": "championship",
            "top_outcomes": [
                {"name": leader, "probability": 0.6},
                {"name": second, "probability": 0.3},
            ],
        },
    }


@pytest.mark.parametrize(
    ("player", "player_id"),
    [
        ("Victor Wembanyama", 5104157),
        ("Luka Doncic", 3945274),
        ("Luka Dončić", 3945274),
        ("Shai Gilgeous-Alexander", 4278073),
        ("Jayson Tatum", 4065648),
        ("Dyson Daniels", 4869342),
        ("Karl-Anthony Towns", 3136195),
    ],
)
def test_headshot_and_credit_follow_only_the_exact_player(player, player_id):
    url = f"https://a.espncdn.com/i/headshots/nba/players/full/{player_id}.png"
    source = f"https://www.espn.com/nba/player/_/id/{player_id}"
    cached = {
        "image_url": url,
        "image_credit": "Old",
        "image_author": "Old",
        "image_license": "Old",
        "image_source_page": "https://example.test/old",
    }
    for item in (card(player), card("Yes", "No", f"Will {player} win an award?")):
        for prior in ({}, cached):
            item["data"].update(prior)
            result = sanitize_discover_feed_item(item)
            assert sanitize_discover_feed_item(result) == result
            data = result["data"]
            assert data["image_url"] == url
            assert data["image_presentation"] == "portrait"
            assert data["image_credit"] == "ESPN NBA"
            assert data["image_source_page"] == source
            assert not data.get("image_author") and not data.get("image_license")

    for other in (
        player.split()[-1],
        f"Morgan {player}",
        f"{player} Jr.",
        f"{player} jr.",
        f"{player}-Lane",
        f"{player} West",
        f"{player} - Ross",
    ):
        for item in (card(other, player), card("Yes", "No", f"{other} for MVP?")):
            for prior in ({}, cached):
                item["data"].update(prior)
                result = sanitize_discover_feed_item(item)
                assert sanitize_discover_feed_item(result) == result
                assert not any(result["data"].get(k) for k in cached)


def test_switching_leaders_changes_both_the_portrait_and_credit():
    item = sanitize_discover_feed_item(card("Victor Wembanyama", "Jayson Tatum"))
    assert item["data"]["image_url"].endswith("/5104157.png")
    item["data"]["top_outcomes"] = card("Jayson Tatum", "Victor Wembanyama")["data"][
        "top_outcomes"
    ]
    result = sanitize_discover_feed_item(item)["data"]
    assert result["image_url"].endswith("/4065648.png")
    assert result["image_source_page"].endswith("/4065648")
