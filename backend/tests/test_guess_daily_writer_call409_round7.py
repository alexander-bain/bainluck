from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.guess_daily_writer import validate_written_card


def _base_detail(market_id: int, now: datetime, **extra: object) -> dict[str, object]:
    stamp = (now - timedelta(hours=1)).isoformat()
    detail: dict[str, object] = {
        "id": market_id,
        "name": "Maya Lin Timing",
        "status": "open",
        "representation": "verified_title",
        "category": "Culture",
        "resolution_date": "2025-12-31T23:59:00+00:00",
        "source": "polymarket",
        "volume": 50000,
        "outcomes": [
            {
                "id": market_id * 100 + 1,
                "name": "Yes",
                "probability": 0.42,
                "rendered_percent": 42,
                "last_updated": stamp,
            },
            {
                "id": market_id * 100 + 2,
                "name": "No",
                "probability": 0.58,
                "rendered_percent": 58,
                "last_updated": stamp,
            },
        ],
    }
    detail.update(extra)
    return detail


def _side_card(prompt: str, short: str, context: str, *, market_id: int) -> dict[str, object]:
    return {
        "id": "e1",
        "kind": "side",
        "topic": "Stars",
        "emoji": "🎬",
        "extras": ["🌟", "🏆"],
        "prompt": prompt,
        "short": short,
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Yes"},
    }


def test_deadline_direction_refuses_reversed_bounds_and_strict_before_end_of_year():
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        980701: _base_detail(
            980701,
            now,
            name="Maya Lin Contract",
            resolution_date="2025-06-30T23:59:00+00:00",
            rules="Resolves Yes if Maya Lin signs a contract after June 1, 2025. Resolves No if Maya Lin signs before June 1, 2025.",
        ),
        980702: _base_detail(
            980702,
            now,
            name="Maya Lin Release",
            resolution_date="2025-06-30T23:59:00+00:00",
            rules="Resolves Yes if Maya Lin releases an album on or after June 1, 2025.",
        ),
        980703: _base_detail(
            980703,
            now,
            name="Maya Lin Debut",
            resolution_date="2025-12-31T23:59:00+00:00",
            rules="Resolves Yes if Maya Lin releases a film by the end of 2025.",
        ),
        980704: _base_detail(
            980704,
            now,
            name="Maya Lin Contract",
            resolution_date="2025-06-01T23:59:00+00:00",
            rules="Resolves Yes if Maya Lin signs a contract before June 1, 2025.",
        ),
    }

    bad_cases = [
        ("Maya Lin signs before June 1, 2025", "Maya Lin signs before June 1, 2025", 980701),
        ("Maya Lin releases an album by June 1, 2025", "Maya Lin releases by June 1, 2025", 980702),
        ("Maya Lin releases a film before 2025", "Maya Lin releases before 2025", 980703),
        ("Maya Lin signs after June 1, 2025", "Maya Lin signs after June 1, 2025", 980704),
    ]
    for prompt, short, mid in bad_cases:
        reasons: list[str] = []
        assert not validate_written_card(
            _side_card(prompt, short, "Rules settle per official filings.", market_id=mid),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=reasons,
        ), (prompt, reasons)
        assert reasons == ["deadline_mismatch_end_date"], (prompt, reasons)

    # Matching direction and valid year-end restatement ("before 2026" for "by the end of 2025") pass.
    good_cases = [
        ("Maya Lin signs after June 1, 2025", "Maya Lin signs after June 1, 2025", 980701),
        ("Maya Lin releases an album on or after June 1, 2025", "Maya Lin releases on or after June 1, 2025", 980702),
        ("Maya Lin releases a film by the end of 2025", "Maya Lin releases in 2025", 980703),
        ("Maya Lin releases a film before 2026", "Maya Lin releases before 2026", 980703),
        ("Maya Lin signs before June 1, 2025", "Maya Lin signs by June 1, 2025", 980704),
    ]
    for prompt, short, mid in good_cases:
        reasons = []
        assert validate_written_card(
            _side_card(prompt, short, "Rules settle per official filings.", market_id=mid),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=reasons,
        ), (prompt, reasons)


def test_deadline_direction_does_not_treat_month_first_names_as_dates():
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        980705: _base_detail(
            980705,
            now,
            name="April Lane Album",
            resolution_date="2025-06-15T23:59:00+00:00",
            rules="Resolves Yes if the new album by April Lane reaches No. 1 on the Pop Chart before June 15, 2025.",
        ),
        980706: _base_detail(
            980706,
            now,
            name="June Okafor Deal",
            resolution_date="2025-06-15T23:59:00+00:00",
            rules="Resolves Yes if June Okafor signs with Orme Vale before June 15, 2025.",
        ),
        980707: _base_detail(
            980707,
            now,
            name="May Tran Album",
            resolution_date="2025-06-15T23:59:00+00:00",
            rules="Resolves Yes if the new album by May Tran reaches No. 1 on the Pop Chart before June 15, 2025.",
        ),
        980708: _base_detail(
            980708,
            now,
            name="April de Vries Album",
            resolution_date="2025-06-15T23:59:00+00:00",
            rules="Resolves Yes if the new album by April de Vries reaches No. 1 on the Pop Chart before June 15, 2025.",
        ),
        980709: _base_detail(
            980709,
            now,
            name="June van Dijk Album",
            resolution_date="2025-06-15T23:59:00+00:00",
            rules="Resolves Yes if the new album by June van Dijk reaches No. 1 on the Pop Chart before June 15, 2025.",
        ),
    }

    good_cases = [
        (
            "The new album from April Lane reaches No. 1 on the Pop Chart before June 15, 2025",
            "April Lane hits No. 1 before June 15, 2025",
            980705,
        ),
        (
            "Orme Vale lands a deal with June Okafor before June 15, 2025",
            "A signature from June Okafor for Orme Vale",
            980706,
        ),
        (
            "The new album from May Tran reaches No. 1 on the Pop Chart before June 15, 2025",
            "May Tran hits No. 1 before June 15, 2025",
            980707,
        ),
        (
            "The new album from April de Vries reaches No. 1 on the Pop Chart before June 15, 2025",
            "April de Vries hits No. 1 before June 15, 2025",
            980708,
        ),
        (
            "The new album from June van Dijk reaches No. 1 on the Pop Chart before June 15, 2025",
            "June van Dijk hits No. 1 before June 15, 2025",
            980709,
        ),
    ]
    for prompt, short, mid in good_cases:
        reasons: list[str] = []
        assert validate_written_card(
            _side_card(prompt, short, "Rules settle per official chart data.", market_id=mid),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=reasons,
        ), (prompt, reasons)

    # Actual dated direction reversal ("from June 15, 2025") is still refused even with the name present.
    reasons_bad: list[str] = []
    assert not validate_written_card(
        _side_card(
            "June Okafor signs with Orme Vale from June 15, 2025",
            "June Okafor signs after June 15, 2025",
            "Rules settle per official announcements.",
            market_id=980706,
        ),
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-15",
        played_fps=set(),
        reasons_out=reasons_bad,
    )
    assert reasons_bad == ["deadline_mismatch_end_date"], reasons_bad
