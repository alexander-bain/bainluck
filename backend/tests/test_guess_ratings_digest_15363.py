"""Guard tests for #15363 Gap 2: /guess card-ratings digest & writer-rule mapping."""

from __future__ import annotations

from datetime import date, timedelta

from app.utils.guess_daily import today_pt
from app.utils.guess_ratings_digest import (
    DOWN_REASON_TO_WRITER_RULES,
    DOWN_REASONS,
    format_digest_markdown,
    summarize_guess_quality_ratings,
)


def _made_up_payload(ref_today: date) -> dict:
    yesterday = (ref_today - timedelta(days=1)).isoformat()
    two_days_ago = (ref_today - timedelta(days=2)).isoformat()
    today_iso = ref_today.isoformat()
    tomorrow = (ref_today + timedelta(days=1)).isoformat()

    return {
        "authorized": True,
        "rows": [
            {
                "day": tomorrow,
                "layer3": {
                    "per_card": [
                        {
                            "card_id": "future1",
                            "step": "easy",
                            "kind": "side",
                            "topic": "Stars",
                            "prompt": "SECRET FUTURE CARD SUBJECT ALPHA",
                            "card_up": 0,
                            "card_down": 19,
                            "down_confusing": 19,
                        }
                    ]
                },
            },
            {
                "day": today_iso,
                "layer3": {
                    "per_card": [
                        {
                            "card_id": "e1",
                            "step": "easy",
                            "kind": "side",
                            "topic": "Sports",
                            "prompt": "SECRET TODAY CARD SUBJECT BETA",
                            "card_up": 2,
                            "card_down": 5,
                            "down_unknown_subject": 5,
                        }
                    ]
                },
            },
            {
                "day": yesterday,
                "layer3": {
                    "per_card": [
                        {
                            "card_id": "m2",
                            "step": "medium",
                            "kind": "leader",
                            "topic": "Odd stuff",
                            "prompt": "Made-up Harbor Clock tower chimes 13 times",
                            "card_up": 18,
                            "card_down": 4,
                            "down_confusing": 3,
                            "down_unknown_subject": 1,
                        },
                        {
                            "card_id": "e4",
                            "step": "easy",
                            "kind": "versus",
                            "topic": "Sports",
                            "prompt": "Made-up Ashport Foxes win coastal cup",
                            "card_up": 9,
                            "card_down": 0,
                        },
                    ]
                },
            },
            {
                "day": two_days_ago,
                "layer3": {
                    "per_card": [
                        {
                            "card_id": "h1",
                            "step": "hard",
                            "kind": "chance",
                            "topic": "Stars",
                            "prompt": "Made-up Silver Lantern wins drama ribbon",
                            "card_up": 3,
                            "card_down": 2,
                            "down_too_obvious": 1,
                            "down_not_interesting": 1,
                        },
                    ]
                },
            },
        ],
    }


def test_digest_excludes_today_and_future_days_and_aggregates_counts():
    ref_today = today_pt()
    payload = _made_up_payload(ref_today)
    digest = summarize_guess_quality_ratings(payload, as_of_day=ref_today)

    yesterday = (ref_today - timedelta(days=1)).isoformat()
    two_days_ago = (ref_today - timedelta(days=2)).isoformat()

    assert digest["completed_days"] == [two_days_ago, yesterday]
    assert digest["excluded_days"] == [ref_today.isoformat(), (ref_today + timedelta(days=1)).isoformat()]

    assert digest["overall"]["up"] == 30
    assert digest["overall"]["down"] == 6
    assert digest["overall"]["total"] == 36
    assert digest["overall"]["down_rate"] == round(6 / 36, 4)

    assert digest["by_reason"] == {
        "down_unknown_subject": 1,
        "down_too_hard": 0,
        "down_too_obvious": 1,
        "down_confusing": 3,
        "down_not_interesting": 1,
    }

    assert digest["by_topic"]["Odd stuff"]["down"] == 4
    assert digest["by_topic"]["Odd stuff"]["total"] == 22
    assert digest["by_topic"]["Odd stuff"]["down_rate"] == round(4 / 22, 4)
    assert digest["by_topic"]["Sports"]["total"] == 9
    assert digest["by_topic"]["Sports"]["down_rate"] is None

    assert digest["by_kind"]["leader"]["total"] == 22
    assert digest["by_kind"]["leader"]["down_rate"] == round(4 / 22, 4)
    assert digest["by_kind"]["chance"]["total"] == 5
    assert digest["by_kind"]["chance"]["down_rate"] is None

    assert digest["by_step"]["medium"]["total"] == 22
    assert digest["by_step"]["hard"]["down_rate"] is None


def test_digest_suppresses_rates_below_20_and_never_prints_prompt_copy():
    ref_today = today_pt()
    payload = _made_up_payload(ref_today)
    digest = summarize_guess_quality_ratings(payload, as_of_day=ref_today)
    rendered = format_digest_markdown(digest)

    yesterday = (ref_today - timedelta(days=1)).isoformat()
    two_days_ago = (ref_today - timedelta(days=2)).isoformat()

    # Completed cards appear by day + id only; today/future cards never appear.
    assert f"`{yesterday} m2`" in rendered
    assert f"`{two_days_ago} h1`" in rendered
    assert "future1" not in rendered
    assert "e1" not in rendered

    # Prompt text from any card (even completed days) must never appear.
    for forbidden in (
        "SECRET FUTURE",
        "SECRET TODAY",
        "Harbor Clock",
        "Ashport Foxes",
        "Silver Lantern",
    ):
        assert forbidden not in rendered

    # Buckets with < 20 ratings print no rate percentage (only rates for n >= 20).
    sports_line = next(line for line in rendered.splitlines() if line.startswith("- `Sports`:"))
    assert "%" not in sports_line
    assert "rate withheld (<20 ratings)" in sports_line

    hard_line = next(line for line in rendered.splitlines() if line.startswith("- `hard`:"))
    assert "%" not in hard_line
    assert "rate withheld (<20 ratings)" in hard_line

    h1_line = next(line for line in rendered.splitlines() if f"`{two_days_ago} h1`" in line)
    assert "%" not in h1_line

    # Card m2 has 22 ratings (>= 20) and Odd stuff has 22 ratings (>= 20).
    m2_line = next(line for line in rendered.splitlines() if f"`{yesterday} m2`" in line)
    assert "18.2% down" in m2_line


def test_every_down_reason_maps_to_writer_brief_rule():
    assert set(DOWN_REASON_TO_WRITER_RULES.keys()) == set(DOWN_REASONS)
    for reason in DOWN_REASONS:
        mapping = DOWN_REASON_TO_WRITER_RULES[reason]
        assert mapping.writer_brief_sections
        assert mapping.writer_brief_faults
        assert mapping.recipe_action
