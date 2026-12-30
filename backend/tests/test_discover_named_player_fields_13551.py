"""Discover player fields use the named athlete, regardless of which team or total leads."""

from copy import deepcopy

import pytest

from app.utils import discover_image_policy as policy


def field(
    title="Jalen Hurts Next Team", rows=("Philadelphia", "Arizona"), sport="football", **overrides
):
    data = dict(
        source="kalshi",
        source_count=1,
        sources=["kalshi"],
        status="open",
        market_type="field",
        category="championship",
        llm_sport_category=sport,
        mutually_exclusive=title.endswith(" Next Team"),
        name=title,
        top_outcomes=[{"name": label} for label in rows],
    )
    data.update(overrides)
    return data


def resolve(data):
    return policy.sanitize_discover_feed_item({"type": "futures", "data": data})["data"]


@pytest.mark.parametrize(
    "title,rows,sport,league,athlete",
    [
        ("Zion Williamson Next Team", ("New Orleans", "New York"), "basketball", "nba", 4395628),
        ("Karl-Anthony Towns Next Team", ("Brooklyn", "Miami"), "basketball", "nba", 3136195),
        ("Jrue Holiday Next Team", ("Portland", "Boston"), "basketball", "nba", 3995),
        ("Giannis Antetokounmpo Next Team", ("Miami",), "basketball", "nba", 3032977),
        ("Nikola Jokic Next Team", ("Denver", "Golden State"), "basketball", "nba", 3112335),
        ("Justin Herbert Next Team", ("Los Angeles C", "Arizona"), "football", "nfl", 4038941),
        ("Lamar Jackson Next Team", ("Miami", "Baltimore"), "football", "nfl", 3916387),
        (
            "Jalen Hurts Next Team",
            ("Retires / No Team", "Philadelphia"),
            "football",
            "nfl",
            4040715,
        ),
        (
            "Patrick Mahomes Career Regular Season Passing Yards",
            ("40,000+ passing yards", "50,000+ passing yards"),
            "football",
            "nfl",
            3139477,
        ),
        (
            "Connor McDavid: Regular Season Points",
            ("100+ Points", "110+ Points"),
            "hockey",
            "nhl",
            3895074,
        ),
        (
            "Macklin Celebrini: Regular Season Goals",
            ("30+ goals", "20+ goals"),
            "hockey",
            "nhl",
            5206628,
        ),
    ],
)
def test_exact_portrait_survives_price_order_and_cache(title, rows, sport, league, athlete):
    register = policy._load_verified_register()
    backdrop = register[policy._fold_ascii(policy._DISCOVER_DOMAIN_FALLBACK_ALIASES[sport])]["url"]
    for labels in (rows, rows[::-1]):
        raw = field(title, labels, sport)
        pristine = deepcopy(raw)
        result = resolve(raw)
        assert raw == pristine
        assert result["top_outcomes"] == raw["top_outcomes"]
        assert result["image_presentation"] == "portrait"
        assert (
            result["image_url"]
            == f"https://a.espncdn.com/i/headshots/{league}/players/full/{athlete}.png"
        )
        assert result["image_credit"] == "ESPN " + league.upper()
        assert result["image_source_page"] == f"https://www.espn.com/{league}/player/_/id/{athlete}"
        assert resolve(result) == result
        for presentation in ("photo", "backdrop"):
            assert resolve(dict(raw, image_url=backdrop, image_presentation=presentation)) == result


def test_next_team_accepts_the_feeds_expanded_la_names_for_basketball_only():
    labels = ("Los Angeles Clippers", "Los Angeles Lakers")
    for rows in (labels, labels[::-1]):
        view = field("Zion Williamson Next Team", rows, "basketball")
        assert resolve(view)["image_source_page"].endswith("/4395628")
        assert resolve(field(rows=rows))["image_presentation"] != "portrait"
    mixed = field("Zion Williamson Next Team", ("Miami", "Los Angeles Rams"), "basketball")
    assert resolve(mixed)["image_presentation"] != "portrait"


@pytest.mark.parametrize(
    "patch",
    [
        dict(name="Jalen Hurts Jr. Next Team"),
        dict(name="Alex Jalen Hurts Next Team"),
        dict(name="Jalen Hurtsx Next Team"),
        dict(name="Jalen-Hurts Next Team"),
        dict(name="Hurts Next Team"),
        dict(name="Jalen Hurts and Lamar Jackson Next Team"),
        dict(source="polymarket"),
        dict(source_count=2),
        dict(source_count=True),
        dict(sources=["polymarket", "kalshi"]),
        dict(sources=["polymarket"]),
        dict(sources=None),
        dict(source_count=None),
        dict(market_type="quantity"),
        dict(mutually_exclusive=False),
        dict(status="closed"),
        dict(resolved=True),
        dict(winner="Philadelphia"),
        dict(llm_sport_category="basketball"),
        dict(top_outcomes=[]),
        dict(top_outcomes=[{"name": "Philadelphia"}, {"name": "Brooklyn"}]),
        dict(top_outcomes=[{"name": "Philadelphia"}, {"name": "Yes"}]),
    ],
)
def test_unknown_subject_or_mixed_field_cannot_inherit_the_portrait(patch):
    prior = resolve(field())
    for data in (field(), prior):
        result = resolve(dict(data, **patch))
        assert result.get("image_url") != prior["image_url"]
        assert result.get("image_source_page") != prior["image_source_page"]


@pytest.mark.parametrize(
    "title,rows,sport",
    [
        ("Macklin Celebrini: Regular Season Goals", ["25+ goals", "30+ Points"], "hockey"),
        ("Connor McDavid: Regular Season Points", ["20+ goals"], "hockey"),
        ("Patrick Mahomes Career Regular Season Passing Yards", ["10+ passing TDs"], "football"),
        ("Connor McDavid Jr.: Regular Season Points", ["120+ Points"], "hockey"),
    ],
)
def test_crossed_unit_or_namesake_has_no_player_art(title, rows, sport):
    assert resolve(field(title, rows, sport))["image_presentation"] != "portrait"


@pytest.mark.parametrize(
    "patch",
    [
        dict(credit="ESPN NBA"),
        dict(player_sport="basketball"),
        dict(verified_subject="Jalen Hurts Jr., NFL player"),
        dict(source_page="https://www.espn.com/nfl/player/_/id/3916387"),
        dict(source_page=None),
        dict(url="https://a.espncdn.com/i/headshots/nba/players/full/4040715.png"),
    ],
)
def test_alias_alone_is_not_evidence(monkeypatch, patch):
    reg = deepcopy(policy._load_verified_register())
    reg["jalen hurts"].update(patch)
    monkeypatch.setattr(policy, "_load_verified_register", lambda: reg)
    assert resolve(field())["image_presentation"] != "portrait"


def test_preserve_existing_art_and_reselect_a_stale_player():
    first = resolve(field())
    second = resolve(dict(first, name="Lamar Jackson Next Team"))
    assert second["image_source_page"].endswith("/3916387")
    assert second["image_url"] != first["image_url"]
    photo = "https://images.example.org/team-photo.jpg"
    assert resolve(field(image_url=photo))["image_url"] == photo
    reg = policy._load_verified_register()
    backdrop = reg[policy._fold_ascii(policy._DISCOVER_DOMAIN_FALLBACK_ALIASES["football"])]["url"]
    assert (
        resolve(field(image_url=backdrop, image_presentation="photo", image_credit="Explicit"))[
            "image_url"
        ]
        == backdrop
    )
