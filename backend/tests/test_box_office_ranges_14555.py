"""Tests for #14555 Drawing 1 backend: full box-office range columns, lowest-first ordering, and Ruling 603 truth kicker."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils.field_leaders import (
    OPENING_WEEKEND_PRODUCER,
    _box_office_range_sort_key,
    _format_box_office_weekend_dates,
    _parse_box_office_weekend_info,
    _short_film_pill_title,
    opening_weekend,
)
from app.utils.roundup_containers import compose_roundup_feed_item


def test_parse_box_office_weekend_info_enforces_ruling_603_truth_kicker():
    assert _parse_box_office_weekend_info("Violent Night 2 opening weekend?") == (
        1,
        "Opening weekend",
        "Opening weekend",
    )
    assert _parse_box_office_weekend_info(
        "The Hunger Games 3rd weekend box office gross?"
    ) == (3, "3rd weekend", "Weekend box office")
    assert _parse_box_office_weekend_info(
        "Wicked second weekend box office total?"
    ) == (2, "2nd weekend", "Weekend box office")
    assert _parse_box_office_weekend_info("Avatar weekend box office gross?") == (
        2,
        "Weekend box office",
        "Weekend box office",
    )


def test_short_film_pill_title_avoids_midword_truncation():
    assert _short_film_pill_title("Violent Night 2") == "Violent Night 2"
    assert (
        _short_film_pill_title("The Hunger Games: Sunrise on the Reaping")
        == "The Hunger Games"
    )
    pill = _short_film_pill_title("The Fantastic Four: First Steps")
    assert pill == "Fantastic Four"
    assert "..." not in pill and "…" not in pill
    long_pill = _short_film_pill_title(
        "Extremely Long Adventure Sequel Subtitle Beyond Budget"
    )
    assert len(long_pill) <= 18
    assert long_pill == "Extremely Long"


def test_box_office_range_sort_key_orders_lowest_gross_first():
    labels = ["$40M+", "$10M–$15M", "Under $10M", "$25M–$40M", "$15M–$25M"]
    ordered = sorted(labels, key=_box_office_range_sort_key)
    assert ordered == ["Under $10M", "$10M–$15M", "$15M–$25M", "$25M–$40M", "$40M+"]


def test_format_box_office_weekend_dates_formats_fri_sun_window():
    # Sun Nov 30, 2025 -> Fri Nov 28 – Sun Nov 30
    assert _format_box_office_weekend_dates("2025-11-30T23:59:00+00:00") == "Nov 28–30"
    # Mon Dec 1, 2025 (early morning UTC Monday after weekend) -> Nov 28–30
    assert _format_box_office_weekend_dates("2025-12-01T05:00:00+00:00") == "Nov 28–30"


@pytest.mark.asyncio
async def test_opening_weekend_emits_full_ranges_lowest_first_and_survives_compose():
    now = datetime(2025, 11, 20, 12, 0, tzinfo=timezone.utc)
    obs = "2025-11-20T11:30:00+00:00"
    res_dt = "2025-11-23T23:59:00+00:00"

    fixtures = [
        {
            "id": 9101,
            "name": "The Hunger Games: Mockingjay Returns 3rd weekend box office gross?",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "status": "open",
            "source": "kalshi",
            "resolution_date": res_dt,
            "outcomes": [
                {"id": 1, "name": "$20M+", "probability": 0.12, "observed_at": obs},
                {"id": 2, "name": "$15M–$20M", "probability": 0.25, "observed_at": obs},
                {"id": 3, "name": "$10M–$15M", "probability": 0.40, "observed_at": obs},
                {"id": 4, "name": "Under $10M", "probability": 0.23, "observed_at": obs},
            ],
        },
        {
            "id": 9102,
            "name": "Violent Night 2 opening weekend?",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "status": "open",
            "source": "kalshi",
            "resolution_date": res_dt,
            "outcomes": [
                {"id": 11, "name": "$35M+", "probability": 0.18, "observed_at": obs},
                {"id": 12, "name": "$25M–$35M", "probability": 0.44, "observed_at": obs},
                {"id": 13, "name": "$15M–$25M", "probability": 0.26, "observed_at": obs},
                {"id": 14, "name": "Under $15M", "probability": 0.12, "observed_at": obs},
            ],
        },
        {
            "id": 9103,
            "name": "Wicked For Good 2nd weekend domestic box office?",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "status": "open",
            "source": "polymarket",
            "resolution_date": res_dt,
            "outcomes": [
                {"id": 21, "name": "$45M+", "probability": 0.50, "observed_at": obs},
                {"id": 22, "name": "$30M–$45M", "probability": 0.32, "observed_at": obs},
                {"id": 23, "name": "Under $30M", "probability": 0.18, "observed_at": obs},
            ],
        },
    ]

    members = await opening_weekend(fixtures, now=now)
    assert len(members.rows) == 3

    composed = compose_roundup_feed_item(OPENING_WEEKEND_PRODUCER, members)
    assert composed is not None
    roundup_rows = composed["data"]["roundup"]["rows"]
    assert len(roundup_rows) == 3

    by_id = {r["market_id"]: r["box_office_card"] for r in roundup_rows}
    # Expected box office descending puts Wicked For Good ($45M+ heavy) first, then Violent Night 2, then Hunger Games.
    assert [r["market_id"] for r in roundup_rows] == [9103, 9102, 9101]

    hg = by_id[9101]
    assert hg["film_title"] == "The Hunger Games: Mockingjay Returns 3rd weekend"
    assert hg["short_pill_title"] == "The Hunger Games"
    assert hg["weekend_number"] == 3
    assert hg["weekend_label"] == "3rd weekend"
    assert hg["kicker"] == "Weekend box office"
    assert hg["weekend_dates"] == "Nov 21–23"
    assert hg["region_subtitle"] == "Domestic"
    assert hg["most_likely_range_label"] == "$10M–$15M"
    assert hg["most_likely_percent"] == 40
    assert [r["label"] for r in hg["ranges"]] == [
        "Under $10M",
        "$10M–$15M",
        "$15M–$20M",
        "$20M+",
    ]
    assert [r["rendered_percent"] for r in hg["ranges"]] == [23, 40, 25, 12]
    assert [r["is_leader"] for r in hg["ranges"]] == [False, True, False, False]

    vn = by_id[9102]
    assert vn["weekend_number"] == 1
    assert vn["weekend_label"] == "Opening weekend"
    assert vn["kicker"] == "Opening weekend"
    assert [r["label"] for r in vn["ranges"]] == [
        "Under $15M",
        "$15M–$25M",
        "$25M–$35M",
        "$35M+",
    ]
