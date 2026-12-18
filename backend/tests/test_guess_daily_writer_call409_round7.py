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
