"""A card's general picture shows its subject, not only its section (#14080).

On Dec 23, in one answer of Discover, a landing on Mars had the back of a server
rack, snow in Philadelphia had lightning over Dallas, and the headliners of a
country festival had the Oscar statuette. The right pictures were in the verified
register all along; the rule looked at the section only. Three more cards had the
logo of a name that was not leading.
"""

import copy
from unittest.mock import AsyncMock

import pytest

from app.routes import feed, feed_prices
from app.utils import discover_image_policy as policy
from tests import test_feed_price_cards_9515 as price_cards

SPACE = "Earthrise"
SNOW = "Snow_mountain"
OIL = "Oil_pumpjack"
CROWD = "Concert_crowd"
SEATS = "Movie_theater_seats"
KEYBOARD = "Keyboard_"
STUDIO = "Stand_In_"
RACK = "NERSC"
LIGHTNING = "Lightning_in_Dallas"
EXCHANGE = "New_York_Stock_Exchange"
OSCARS = "AvydGD3Y03ad7QLxQ3tAZ3VVkng"
GRAMMYS = "11QwqK3hUCWkLJclPUPzd6tgtxL"


def served(title: str, section: str | None, first: str = "Yes") -> dict:
    """The card as Discover sends it."""
    item = {
        "type": "futures",
        "data": {
            "id": 7,
            "name": title,
            "llm_sport_category": section,
            "top_outcomes": [{"name": first, "probability": 0.4}],
        },
    }
    return policy.sanitize_discover_feed_item(item)["data"]


@pytest.mark.parametrize(
    "title, section, picture",
    [
        ("Will Example Aerospace land anything on Mars before 2090?", "tech", SPACE),
        ("Will a private lander reach the moon first?", "science", SPACE),
        ("Will Artemis IX launch before 2097?", "tech", SPACE),
        ("Will it snow in Harbor City on Christmas 2097?", "weather", SNOW),
        ("Harbor City snowfall in January?", None, SNOW),
        ("Will North Example crude oil production rise YoY?", "economics", OIL),
        ("Prairie Fest 2097: Headliner(s)", "entertainment", CROWD),
        ("Night Harbor 3: Cast", "entertainment", SEATS),
        ("Will the talk show move to Fridays?", "entertainment", STUDIO),
        ("Harbor Masters 2097 Winner", "esports", KEYBOARD),
        ("Will a new Nintendo console be announced?", "tech", KEYBOARD),
        ("When will Elder Scrolls XII be released?", "entertainment", KEYBOARD),
        ("What genre will the next album be?", "entertainment", CROWD),
        ("College Baseball Champion", "basketball", "Baseball_Stadium"),
    ],
)
def test_the_subject_chooses_the_picture(title, section, picture):
    card = served(title, section)
    assert picture in card["image_url"], card["image_url"]
    assert card["image_presentation"] == "backdrop"
    assert (
        "image_credit" not in card
    ), "a general picture claims no credit for the market"


@pytest.mark.parametrize(
    "title, section, picture",
    [
        # The same words in another section change nothing there.
        (
            "Will Rocket Moon Mining (RMM) hit (HIGH) $62 this week?",
            "economics",
            EXCHANGE,
        ),
        (
            "Will the moon festival parade permit be denied by the mayor?",
            "politics",
            "United_States_Capitol",
        ),
        # Part of a word is not the word.
        ("Will Moonshine Labs ship a data center chip?", "tech", RACK),
        # No better picture is verified: the section's stays.
        ("Will it rain in Harbor City on Friday?", "weather", LIGHTNING),
        ("U.S. Q4 GDP growth above 2.5%?", "economics", EXCHANGE),
        # A trophy stands for its award, whatever else the title says.
        ("Oscars 2097: Best Casting for a concert film", "entertainment", OSCARS),
        ("Grammys 2097: Best Concert Film", "entertainment", GRAMMYS),
    ],
)
def test_what_had_the_right_picture_keeps_it(title, section, picture):
    assert picture in served(title, section)["image_url"]


def test_a_european_central_bank_card_shows_the_flag_whole():
    card = served("European Central Bank rate decision in February", "economics")
    assert card["image_url"] == "https://flagcdn.com/w160/eu.png"
    assert card["image_presentation"] == "logo"


@pytest.mark.parametrize("section", ["politics", "entertainment", "tech"])
def test_a_person_never_gets_a_general_picture(section):
    card = served("Will Robin Example resign before December?", section)
    assert card["image_url"] is None
    assert card["image_monogram"]["initials"] == "RE"


def with_names(title: str, section: str, *names: str) -> dict:
    outcomes = [
        {"name": name, "probability": 0.4 - n / 10} for n, name in enumerate(names)
    ]
    data = {
        "id": 7,
        "name": title,
        "llm_sport_category": section,
        "top_outcomes": outcomes,
    }
    return policy.sanitize_discover_feed_item({"type": "futures", "data": data})["data"]


def test_only_the_leader_lends_its_picture():
    """The big number is the leader's, so the logo beside it is the leader's or nobody's."""
    second = with_names(
        "Which AI companies default before 2098?",
        "tech",
        "Example Compute",
        "CoreWeave",
        "Lambda",
    )
    assert "CoreWeave" not in second["image_url"]
    first = with_names(
        "Which AI companies default before 2098?",
        "tech",
        "CoreWeave",
        "Example Compute",
    )
    assert "CoreWeave" in first["image_url"]

    # "Other" has the big number, so nobody's logo stands beside it.
    other = with_names(
        "Which AI companies default before 2098?", "tech", "Other", "CoreWeave"
    )
    assert "CoreWeave" not in other["image_url"]

    college = "College Football National Championship Winner"
    crest = "https://a.espncdn.com/i/teamlogos/ncaa/500/61.png"
    assert (
        with_names(college, "football", "Georgia", "Harbor State")["image_url"] == crest
    )
    assert (
        with_names(college, "football", "Harbor State", "Georgia")["image_url"] != crest
    )


async def test_new_prices_bring_the_picture_of_the_name_that_leads_now(monkeypatch):
    """An open page asks for new prices only. It got no picture with them, so the
    first leader's logo stayed beside the next one's number."""
    for name in ("_query_canonical_source_counts", "_team_names_by_id"):
        empty = ({}, {}) if name.startswith("_query") else {}
        monkeypatch.setattr(feed, name, AsyncMock(return_value=empty))
    monkeypatch.setattr(
        feed, "withheld_price_outcome_ids_for_markets", AsyncMock(return_value={})
    )
    market = price_cards.market()
    market.name = "Which AI company defaults first?"
    market.llm_sport_category = "tech"
    market.outcomes[0].name, market.outcomes[1].name = "CoreWeave", "Example Compute"
    db = AsyncMock()
    db.execute.return_value = price_cards.result([market])

    before, _ = await feed_prices._market_cards(db, [1], price_cards.NOW)
    market.outcomes[0].current_probability = 0.3
    market.outcomes[1].current_probability = 0.7
    after, _ = await feed_prices._market_cards(db, [1], price_cards.NOW)

    assert before[0]["data"]["top_outcomes"][0]["name"] == "CoreWeave"
    assert "CoreWeave" in before[0]["data"]["image_url"]
    assert after[0]["data"]["top_outcomes"][0]["name"] == "Example Compute"
    assert "CoreWeave" not in (after[0]["data"]["image_url"] or "")


@pytest.mark.parametrize("leader", ["Georgia beats Notre Dame", "Georgia defeats Notre Dame"])
def test_an_outcome_shows_the_side_that_wins_it(leader):
    card = with_names(
        "CFP National Championship Outcome",
        "football",
        leader,
        "Notre Dame beats Georgia",
    )
    assert card["image_url"] == "https://a.espncdn.com/i/teamlogos/ncaa/500/61.png"


def test_a_pairing_that_names_no_winner_shows_neither_side():
    """ "A vs B" is as much B's as A's, so the first name's crest was a coin toss."""
    card = with_names(
        "CFP National Championship Outcome", "football", "Georgia vs Notre Dame", "Texas vs Oregon"
    )
    assert card["image_url"]
    assert "teamlogos" not in card["image_url"]


def test_only_awards_get_a_trophy():
    """The class: whatever an entertainment title says, a statuette needs an award in it."""
    trophies = {OSCARS, GRAMMYS}
    for title in (
        "Prairie Fest 2097: Headliner(s)", "Night Harbor 3: Cast", "Who hosts the late show next?",
        "Will the reunion tour add a date?", "Next streaming service to raise its fee?",
    ):  # fmt: skip
        url = served(title, "entertainment")["image_url"] or ""
        assert not any(trophy in url for trophy in trophies), (title, url)


def test_every_named_picture_is_in_the_verified_register():
    register = policy._load_verified_register()
    for section, rules in policy._SUBJECT_BACKDROPS.items():
        assert policy._fold_ascii(section) in register
        for _, entity_key in rules:
            assert f"key:{entity_key}" in register, entity_key


def test_a_picture_that_left_the_register_leaves_the_sections_own(monkeypatch):
    without = {
        k: v
        for k, v in policy._load_verified_register().items()
        if k != "key:batch2-space-race"
    }
    monkeypatch.setattr(policy, "_REGISTER_CACHE", [without])
    assert (
        RACK
        in served("Will an AI-flown private lander reach the moon first?", "tech")["image_url"]
    )


def test_a_card_sent_through_twice_keeps_its_picture():
    once = served("Will it snow in Harbor City on Christmas 2097?", "weather")
    twice = policy.sanitize_discover_feed_item(
        {"type": "futures", "data": copy.deepcopy(once)}
    )["data"]
    assert twice["image_url"] == once["image_url"]
