"""A second pass over a Discover card must keep the same verified portrait crop."""

import json

import pytest

from app.utils.discover_image_policy import (
    sanitize_discover_feed_item,
    sanitize_feed_response_images,
)
from app.utils.feed_cache import dumps_feed_cache


def card(name):
    return {
        "type": "futures",
        "data": {
            "id": 101,
            "name": f"Will {name} become a judge?",
            "category": "entertainment",
            "market_type": "binary",
            "top_outcomes": [{"name": "Yes"}, {"name": "No"}],
        },
    }


def read_cache(item):
    cached = json.loads(dumps_feed_cache({"items": [item]}))
    return sanitize_feed_response_images(cached)["items"][0]


@pytest.mark.parametrize(
    "name",
    [
        "Penélope Cruz",
        "Penelope Cruz",
        "Sam Rockwell",
        "John Leguizamo",
        "Samantha Morton",
    ],
)
def test_web_portrait_keeps_crop_and_credit_on_cache_reads(name):
    published = sanitize_discover_feed_item(card(name))
    assert published["data"]["image_presentation"] == "portrait"
    assert published["data"]["image_source_page"].startswith(
        "https://www.themoviedb.org/person/"
    )
    cached = read_cache(published)
    assert cached == published
    assert read_cache(cached) == published


def test_cache_hit_does_not_promote_a_different_subject_or_trust_a_cached_hint():
    published = sanitize_discover_feed_item(card("Sam Rockwell"))
    stale = published["data"].copy()
    stale["name"] = "Will Sam Rockwell-Lee become a judge?"
    result = read_cache({"type": "futures", "data": stale})["data"]
    assert result["image_url"] != stale["image_url"]
    assert "image_source_page" not in result

    stale.update(
        image_url="https://image.tmdb.org/t/p/w185/not-registered.jpg",
        image_presentation="portrait",
    )
    assert (
        read_cache({"type": "futures", "data": stale})["data"]["image_presentation"]
        != "portrait"
    )


def test_cache_keeps_existing_image_dimensions():
    published = sanitize_discover_feed_item(card("Penelope Cruz"))
    published["data"].update(image_width=370, image_height=554)
    assert read_cache(published) == published


def test_a_new_subject_gets_their_own_picture_and_credit():
    old = sanitize_discover_feed_item(card("Sam Rockwell"))
    new = card("Samantha Morton")
    expected = sanitize_discover_feed_item(new)
    old["data"]["name"] = new["data"]["name"]
    assert old["data"]["image_url"] != expected["data"]["image_url"]
    assert read_cache(old) == expected
