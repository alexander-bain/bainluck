"""Tests for #14555 Drawing 1 backend: full box-office range columns, lowest-first ordering, and Ruling 603 truth kicker."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils import field_leaders as field_leaders_mod
from app.utils.field_leaders import (
    OPENING_WEEKEND_PRODUCER,
    _box_office_range_sort_key,
    _format_box_office_weekend_dates,
    _parse_box_office_weekend_info,
    _short_film_pill_title,
    opening_weekend,
    select_field_leaders,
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
    assert _parse_box_office_weekend_info('"Behemoth!" Box Office') == (
        None,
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
    # Fri Nov 28 .. Mon Dec 1, 2025 -> Fri Nov 28 – Sun Nov 30
    assert _format_box_office_weekend_dates("2025-11-28T12:00:00+00:00") == "Nov 28–30"
    assert _format_box_office_weekend_dates("2025-11-29T12:00:00+00:00") == "Nov 28–30"
    assert _format_box_office_weekend_dates("2025-11-30T23:59:00+00:00") == "Nov 28–30"
    assert _format_box_office_weekend_dates("2025-12-01T05:00:00+00:00") == "Nov 28–30"
    # Tue/Wed/Thu are ambiguous and return None instead of guessing a weekend
    assert _format_box_office_weekend_dates("2025-12-02T12:00:00+00:00") is None
    assert _format_box_office_weekend_dates("2025-12-03T12:00:00+00:00") is None
    assert _format_box_office_weekend_dates("2025-12-04T12:00:00+00:00") is None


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

    # Opening-weekend container refuses non-opening stages (#15605), while
    # "Weekend box office" preserves 2nd/3rd weekend rows (Ruling 603).
    assert type(await opening_weekend(fixtures, now=now)).__name__ == "RoundupRefusal"
    members = select_field_leaders(
        fixtures,
        domain="box_office_opening_weekend",
        order="expected_box_office_desc",
        section_title="Weekend box office",
        title="Weekend box office",
        kicker="WEEKEND BOX OFFICE",
        footer="Biggest expected weekend gross first.",
        now=now,
    )
    assert len(members.rows) == 3

    composed = compose_roundup_feed_item(OPENING_WEEKEND_PRODUCER, members)
    assert composed is not None
    roundup_rows = composed["data"]["roundup"]["rows"]
    assert len(roundup_rows) == 3

    by_id = {r["market_id"]: r["box_office_card"] for r in roundup_rows}
    # Expected box office descending puts Wicked For Good ($45M+ heavy) first, then Violent Night 2, then Hunger Games.
    assert [r["market_id"] for r in roundup_rows] == [9103, 9102, 9101]

    hg = by_id[9101]
    assert hg["film_title"] == "The Hunger Games: Mockingjay Returns"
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


@pytest.mark.asyncio
async def test_production_box_office_slate_shapes_quotes_lowercase_m_and_dec_weekend_dates(
    monkeypatch,
):
    now = datetime(2026, 12, 4, 6, 49, tzinfo=timezone.utc)

    class _FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(field_leaders_mod, "datetime", _FrozenDT)
    obs = "2026-12-04T06:45:00+00:00"
    res_dt = "2026-12-06T12:00:00+00:00"

    fixtures = [
        {
            "id": 72243291,
            "name": '"The Hunger Games: Sunrise on the Reaping" 3rd Weekend Box Office',
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "status": "open",
            "source": "polymarket",
            "resolution_date": res_dt,
            "outcomes": [
                {"id": 101, "name": "30m+", "probability": 0.14, "observed_at": obs},
                {"id": 102, "name": "22.5m-25m", "probability": 0.34, "observed_at": obs},
                {"id": 103, "name": "<20m", "probability": 0.08, "observed_at": obs},
                {"id": 104, "name": "27.5m-30m", "probability": 0.12, "observed_at": obs},
                {"id": 105, "name": "20m-22.5m", "probability": 0.18, "observed_at": obs},
                {"id": 106, "name": "25m-27.5m", "probability": 0.14, "observed_at": obs},
            ],
        },
        {
            "id": 72243292,
            "name": '"Violent Night 2" Opening Weekend Box Office',
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "status": "open",
            "source": "polymarket",
            "resolution_date": res_dt,
            "outcomes": [
                {"id": 201, "name": "8m-10m", "probability": 0.5880, "observed_at": obs},
                {"id": 202, "name": "6m-8m", "probability": 0.2053, "observed_at": obs},
                {"id": 203, "name": "10m-12m", "probability": 0.1820, "observed_at": obs},
                {"id": 204, "name": "12m-14m", "probability": 0.0126, "observed_at": obs},
                {"id": 205, "name": "<6m", "probability": 0.0061, "observed_at": obs},
                {"id": 206, "name": "14m-16m", "probability": 0.0037, "observed_at": obs},
                {"id": 207, "name": "16m+", "probability": 0.0023, "observed_at": obs},
            ],
        },
        {
            "id": 72243293,
            "name": '"Fackham Hall" Opening Weekend Box Office',
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "mutually_exclusive": True,
            "status": "open",
            "source": "polymarket",
            "resolution_date": res_dt,
            "outcomes": [
                {"id": 301, "name": "4m+", "probability": 0.05, "observed_at": obs},
                {"id": 302, "name": "2m-4m", "probability": 0.30, "observed_at": obs},
                {"id": 303, "name": "<2m", "probability": 0.65, "observed_at": obs},
            ],
        },
    ]

    # Opening-weekend container refuses non-opening stages (#15605), while
    # "Weekend box office" preserves 2nd/3rd weekend rows (Ruling 603).
    assert type(await opening_weekend(fixtures, now=now)).__name__ == "RoundupRefusal"
    members = select_field_leaders(
        fixtures,
        domain="box_office_opening_weekend",
        order="expected_box_office_desc",
        section_title="Weekend box office",
        title="Weekend box office",
        kicker="WEEKEND BOX OFFICE",
        footer="Biggest expected weekend gross first.",
        now=now,
    )
    assert len(members.rows) == 3

    composed = compose_roundup_feed_item(OPENING_WEEKEND_PRODUCER, members)
    assert composed is not None
    by_id = {
        r["market_id"]: r["box_office_card"]
        for r in composed["data"]["roundup"]["rows"]
    }

    hg = by_id[72243291]
    assert hg["film_title"] == "The Hunger Games: Sunrise on the Reaping"
    assert hg["short_pill_title"] == "The Hunger Games"
    assert hg["weekend_number"] == 3
    assert hg["weekend_label"] == "3rd weekend"
    assert hg["kicker"] == "Weekend box office"
    assert hg["weekend_dates"] == "Dec 4–6"
    assert [r["label"] for r in hg["ranges"]] == [
        "<20m",
        "20m-22.5m",
        "22.5m-25m",
        "25m-27.5m",
        "27.5m-30m",
        "30m+",
    ]
    assert [r["display_label"] for r in hg["ranges"]] == [
        "Under $20M",
        "$20M–$22.5M",
        "$22.5M–$25M",
        "$25M–$27.5M",
        "$27.5M–$30M",
        "$30M+",
    ]
    assert hg["most_likely_display_label"] == "$22.5M–$25M"

    vn = by_id[72243292]
    assert vn["film_title"] == "Violent Night 2"
    assert vn["short_pill_title"] == "Violent Night 2"
    assert vn["kicker"] == "Opening weekend"
    assert vn["weekend_dates"] == "Dec 4–6"
    assert [r["label"] for r in vn["ranges"]] == [
        "<6m",
        "6m-8m",
        "8m-10m",
        "10m-12m",
        "12m-14m",
        "14m-16m",
        "16m+",
    ]
    assert [r["display_label"] for r in vn["ranges"]] == [
        "Under $6M",
        "$6M–$8M",
        "$8M–$10M",
        "$10M–$12M",
        "$12M–$14M",
        "$14M–$16M",
        "$16M+",
    ]
    assert vn["most_likely_display_label"] == "$8M–$10M"

    fh = by_id[72243293]
    assert fh["film_title"] == "Fackham Hall"
    assert fh["kicker"] == "Opening weekend"
    assert fh["weekend_dates"] == "Dec 4–6"
    assert [r["label"] for r in fh["ranges"]] == ["<2m", "2m-4m", "4m+"]
    assert [r["display_label"] for r in fh["ranges"]] == [
        "Under $2M",
        "$2M–$4M",
        "$4M+",
    ]
    assert fh["most_likely_display_label"] == "Under $2M"
    assert field_leaders_mod._format_box_office_display_label("4m-5m") == "$4M–$5M"
    assert field_leaders_mod._format_box_office_display_label("7m+") == "$7M+"
