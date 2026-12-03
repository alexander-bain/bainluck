"""Tests for Alex's six-topic served Discover mix audit (#14083 Skill 3)."""

from __future__ import annotations

from app.utils.served_six_topic_mix import (
    ALEX_SIX_TOPIC_TARGET_PER_10,
    ALEX_SIX_TOPICS,
    classify_served_card_six_topic,
    served_six_topic_mix,
)


def test_classify_served_card_six_topic_covers_all_six_and_special_cases() -> None:
    # 1. tournament -> sports
    assert (
        classify_served_card_six_topic(
            {"type": "tournament", "data": {"id": "hero-world-challenge", "title": "Hero World Challenge"}}
        )
        == "sports"
    )
    # 2. event -> sports
    assert (
        classify_served_card_six_topic(
            {"type": "event", "data": {"id": 123, "home_team": "Celtics", "away_team": "Knicks"}}
        )
        == "sports"
    )
    # 3. olympics futures -> sports (non-conflict)
    assert (
        classify_served_card_six_topic(
            {
                "type": "futures",
                "data": {"id": 8, "name": "LA28 Olympics run as scheduled?", "llm_sport_category": "olympics"},
            }
        )
        == "sports"
    )
    # 4. Trump Super Bowl futures -> politics_world (conflict/political figure takes precedence)
    assert (
        classify_served_card_six_topic(
            {
                "type": "futures",
                "data": {
                    "id": 9,
                    "name": "Will Donald Trump attend Super Bowl LXI?",
                    "llm_sport_category": "football",
                },
            }
        )
        == "politics_world"
    )
    # 5. economics futures -> money
    assert (
        classify_served_card_six_topic(
            {
                "type": "futures",
                "data": {"id": 7, "name": "Largest Company end of 2032?", "llm_sport_category": "economics"},
            }
        )
        == "money"
    )
    # 6. theme:polymarket entertainment bundle (majority member fallback) -> entertainment
    assert (
        classify_served_card_six_topic(
            {
                "type": "bundle",
                "data": {
                    "id": "theme:polymarket:528018:27467306-27467322",
                    "title": "Time person of the year 2032",
                    "items": [
                        {
                            "type": "futures",
                            "data": {"id": 27467306, "name": "TIME Person of the Year 2032", "llm_sport_category": "entertainment"},
                        },
                        {
                            "type": "futures",
                            "data": {"id": 27467322, "name": "TIME Person of the Year 2032 runner-up", "llm_sport_category": "entertainment"},
                        },
                    ],
                },
            }
        )
        == "entertainment"
    )
    # 7. Same-deadline geopolitics bundle -> politics_world (year in slug doesn't affect classification)
    assert (
        classify_served_card_six_topic(
            {
                "type": "bundle",
                "data": {
                    "id": "roundup:by-june-15-2020",
                    "title": "By June 15, 2020",
                    "roundup": {"kicker": "Same deadline"},
                    "items": [
                        {
                            "type": "futures",
                            "data": {
                                "id": 72441499,
                                "name": "Will at least 5 ships transit the Strait of Hormuz by June 15, 2020?",
                                "llm_sport_category": "geopolitics",
                            },
                        }
                    ],
                },
            }
        )
        == "politics_world"
    )
    # 8. odd & tech_business examples
    assert (
        classify_served_card_six_topic(
            {
                "type": "bundle",
                "data": {"id": "roundup:machinery-long-shots", "title": "U.S. confirming aliens", "roundup": {"kicker": "Odd"}},
            }
        )
        == "odd"
    )
    assert (
        classify_served_card_six_topic(
            {"type": "bundle", "data": {"id": "theme:story:ai:1-2", "title": "AI"}}
        )
        == "tech_business"
    )


def test_served_six_topic_mix_exact_target_and_deltas_on_20_cards() -> None:
    assert ALEX_SIX_TOPICS == (
        "odd",
        "entertainment",
        "sports",
        "tech_business",
        "politics_world",
        "money",
    )
    assert sum(ALEX_SIX_TOPIC_TARGET_PER_10.values()) == 10.0

    # Exact target counts on 20 cards: 6 odd, 5 ent, 4 sports, 3 tech_business, 1 politics_world, 1 money.
    cards = (
        [
            {
                "type": "bundle",
                "data": {
                    "id": "roundup:machinery-long-shots",
                    "title": f"Odd long shot {i}",
                    "roundup": {"kicker": "Odd · Long shots"},
                },
            }
            for i in range(6)
        ]
        + [{"type": "futures", "data": {"id": 100 + i, "name": f"Best Picture {i}", "llm_sport_category": "entertainment"}} for i in range(5)]
        + [{"type": "event", "data": {"id": 200 + i, "home_team": f"H{i}", "away_team": f"A{i}"}} for i in range(4)]
        + [{"type": "futures", "data": {"id": 300 + i, "name": f"AI frontier {i}", "llm_sport_category": "tech"}} for i in range(3)]
        + [{"type": "futures", "data": {"id": 401, "name": "Next Prime Minister", "llm_sport_category": "politics"}}]
        + [{"type": "futures", "data": {"id": 501, "name": "US GDP growth Q4", "llm_sport_category": "economics"}}]
    )
    mix = served_six_topic_mix(cards, top_n=20)
    assert mix["slots"] == 20
    assert mix["counts"] == {
        "odd": 6,
        "entertainment": 5,
        "sports": 4,
        "tech_business": 3,
        "politics_world": 1,
        "money": 1,
    }
    assert mix["target_counts"] == {
        "odd": 6.0,
        "entertainment": 5.0,
        "sports": 4.0,
        "tech_business": 3.0,
        "politics_world": 1.0,
        "money": 1.0,
    }
    assert all(delta == 0.0 for delta in mix["deltas"].values())
    assert mix["l1_distance"] == 0.0
    assert mix["pwm_total"] == 2
