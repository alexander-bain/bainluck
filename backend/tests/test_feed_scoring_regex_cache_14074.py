"""Regression & cache-hit guards for pure feed scoring helpers (#14074)."""

from __future__ import annotations

from datetime import datetime, timezone

from app.utils import (
    discover_card_archetypes as archetypes,
    feed_reasons,
    market_staleness,
    plain_rate_outcome,
)


def test_plain_rate_outcome_caching_and_whitespace_parity():
    plain_rate_outcome._plain_rate_outcome_label_cached.cache_clear()
    plain_rate_outcome._parse_plain_rate_threshold_cached.cache_clear()

    assert (
        plain_rate_outcome.plain_rate_outcome_label(
            "  25   bps\t decrease  ",
            market_name="Fed rate cuts in 2025?",
        )
        == "Quarter-point cut"
    )
    assert (
        plain_rate_outcome.plain_rate_outcome_label(
            "  25   bps\t decrease  ",
            market_name="Fed rate cuts in 2025?",
        )
        == "Quarter-point cut"
    )
    assert plain_rate_outcome._plain_rate_outcome_label_cached.cache_info().hits == 1
    assert plain_rate_outcome.plain_rate_outcome_label("Candidate Alpha") is None

    parsed = plain_rate_outcome.parse_plain_rate_threshold("  Half-point  or\tlarger cut ")
    assert parsed == (50.0, "bps", "above")
    assert plain_rate_outcome.parse_plain_rate_threshold("  Half-point  or\tlarger cut ") == parsed
    assert plain_rate_outcome._parse_plain_rate_threshold_cached.cache_info().hits == 1


def test_named_deadline_and_threshold_caches_preserve_outputs():
    market_staleness._named_deadline_for_year.cache_clear()
    archetypes._outcome_threshold_value.cache_clear()

    now_2024 = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    now_2025 = datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc)

    first = market_staleness._named_deadline("Before July", now_2024)
    second = market_staleness._named_deadline("Before July", now_2024)
    third = market_staleness._named_deadline("Before July", now_2025)
    assert first == second == (datetime(2024, 6, 30, 23, 59, 59, tzinfo=timezone.utc), False)
    assert third == (datetime(2025, 6, 30, 23, 59, 59, tzinfo=timezone.utc), False)
    assert market_staleness._named_deadline_for_year.cache_info().hits == 1

    val = archetypes._outcome_threshold_value("Above $100")
    assert val == (100.0, "$", "exact")
    assert archetypes._outcome_threshold_value("Above $100") == val
    assert archetypes._outcome_threshold_value("Candidate Alpha") is None
    assert archetypes._outcome_threshold_value.cache_info().hits == 1

    assert feed_reasons._weak_outcome_label("12 (Option A)") is True
    assert feed_reasons._weak_outcome_label("Yes") is False
    assert feed_reasons._normalized_copy_tokens("Alpha vs. Beta 2025") == [
        "alpha",
        "vs",
        "beta",
        "2025",
    ]
