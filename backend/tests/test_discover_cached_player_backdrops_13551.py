"""A cached fallback may yield to the same verified player as a fresh projection."""

import json

import pytest

from app.utils.discover_image_policy import sanitize_discover_feed_item


def _read(data):
    item = {"type": "futures", "data": data}
    return sanitize_discover_feed_item(item)["data"]


def _backdrop(sport="football"):
    data = _read({"name": "Player of the year", "llm_sport_category": sport})
    assert data["image_presentation"] == "backdrop"
    assert data["image_url"]
    return data


@pytest.mark.parametrize(
    ("sport", "name"),
    [
        ("football", "CJ Carr"),
        ("football", "Jordan Love"),
        ("hockey", "Jack Eichel"),
        ("basketball", "Trae Young"),
    ],
)
def test_cached_backdrop_tracks_the_player_and_credit(sport, name):
    cached = _backdrop(sport)
    for details in (
        {"top_outcomes": [{"name": name}, {"name": "Other"}]},
        {"name": f"Will {name} win the award?", "top_outcomes": [{"name": "Yes"}]},
    ):
        fresh = _read(
            {"name": "Player of the year", "llm_sport_category": sport, **details}
        )
        assert fresh["image_presentation"] == "portrait"
        assert fresh["image_source_page"]
        for prior in (cached, _read(cached)):
            card = {**prior, **details, "image_width": 640, "image_height": 480}
            original = json.dumps(card)
            result = _read(card)
            assert json.dumps(card) == original
            assert result == fresh
            assert _read(json.loads(json.dumps(result))) == fresh


@pytest.mark.parametrize(
    "leader",
    ["Other", "Carr", "CJ Carr-Lee", "CJ Carr Jr.", "Lee CJ Carr", "Jack Eichel"],
)
def test_only_the_exact_leader_in_the_right_sport_qualifies(leader):
    cached = _backdrop()
    card = {**cached, "top_outcomes": [{"name": leader}, {"name": "CJ Carr"}]}
    for _ in range(2):
        card = _read(card)
        assert card["image_url"] == cached["image_url"]
        assert not card.get("image_source_page")


def test_preserves_specific_art_and_does_not_trust_the_presentation_label_alone():
    cached = _backdrop()
    url = cached["image_url"]
    card = {**cached, "top_outcomes": [{"name": "CJ Carr"}]}
    for change in (
        {"image_credit": "Original credit"},
        {"image_source_page": "https://example.org/source"},
        {"image_license": "Original licence"},
        {"image_author": "Original author"},
        {"image_url": url + "?other"},
        {"image_url": _backdrop("hockey")["image_url"]},
        {"image_presentation": None},
        {"image_presentation": "logo"},
    ):
        before = {**card, **change}
        result = _read(before)
        assert result["image_url"] == before["image_url"]
        for key in (
            "image_credit",
            "image_license",
            "image_author",
            "image_source_page",
        ):
            assert result.get(key) == before.get(key)
