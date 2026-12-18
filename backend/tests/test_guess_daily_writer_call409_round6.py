from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.guess_daily_writer import _text_grounds_target, validate_written_card


def _base_detail(market_id: int, now: datetime, **extra: object) -> dict[str, object]:
    stamp = (now - timedelta(hours=1)).isoformat()
    detail: dict[str, object] = {
        "id": market_id,
        "name": "Finalist Selection",
        "status": "open",
        "representation": "verified_title",
        "category": "Culture",
        "resolution_date": "2027-06-15T23:59:00+00:00",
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


def _side_card(prompt: str, short: str, context: str, *, market_id: int = 980601) -> dict[str, object]:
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


def test_yes_clause_subject_grounds_when_market_name_is_generic():
    now = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    details = {
        980601: _base_detail(
            980601,
            now,
            name="Category A Nominee",
            rules=(
                'This market will resolve to "Yes" if Maya Lin signs a new studio film before June 15, 2027 '
                '(per CineWire). Resolves No if Mira Chen signs instead.'
            ),
        ),
        980605: _base_detail(
            980605,
            now,
            name="Yes",
            rules="Resolves Yes if Maya Lin releases a new album before June 15, 2027.",
        ),
    }
    card = _side_card(
        "Maya Lin joins a new studio project before June 15, 2027",
        "Maya Lin joins a new studio project",
        "Resolves based on studio project filings by June 15, 2027.",
    )
    reasons: list[str] = []
    assert validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-18",
        played_fps=set(),
        reasons_out=reasons,
    ), reasons

    card_yes_only = _side_card(
        "Maya Lin drops a new studio record before June 15, 2027",
        "Maya Lin drops a new album",
        "Resolves before June 15, 2027.",
        market_id=980605,
    )
    reasons_yes: list[str] = []
    assert validate_written_card(
        card_yes_only,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2026-12-18",
        played_fps=set(),
        reasons_out=reasons_yes,
    ), reasons_yes


def test_yes_clause_rejects_counterparty_competition_source_partial_and_multiside():
    now = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    details = {
        980601: _base_detail(
            980601,
            now,
            name="Finalist",
            rules=(
                'This market resolves to Yes if, according to CineWire, Tarn Studio defeats Northgate in the Holm Cup '
                'before June 15, 2027 (per PressBox). Resolves No if Northgate advance.'
            ),
            group_title="Tarn Studio vs Northgate — Holm Cup",
            event_title="Best Debut: Tarn Studio or Northgate",
        ),
        980602: _base_detail(
            980602,
            now,
            name="Finalist",
            rules="Resolves Yes if Tarn Studio or Northgate win the award.",
        ),
        980603: _base_detail(
            980603,
            now,
            name="Finalist",
            rules="Resolves Yes if the Holm Cup is claimed by Northgate.",
        ),
        980604: _base_detail(
            980604,
            now,
            name="Yes",
            rules="Resolves Yes if Tarn Studio outpaces Northgate before June 15, 2027.",
        ),
    }

    bad_prompts = [
        ("Northgate advance before June 15, 2027", "Northgate advance", 980601),
        ("Holm Cup wraps up before June 15, 2027", "Holm Cup finishes", 980601),
        ("CineWire covers the award before June 15, 2027", "CineWire coverage", 980601),
        ("PressBox reports on the award before June 15, 2027", "PressBox report", 980601),
        ("Studio announces a slate before June 15, 2027", "Studio slate", 980601),
        ("Northgate advance before June 15, 2027", "Northgate advance", 980602),
        ("Holm Cup wraps up before June 15, 2027", "Holm Cup finishes", 980603),
        ("Northgate outpaces rivals before June 15, 2027", "Northgate outpaces", 980604),
    ]
    for prompt, short, mid in bad_prompts:
        reasons: list[str] = []
        assert not validate_written_card(
            _side_card(prompt, short, "Market settles by June 15, 2027.", market_id=mid),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2026-12-18",
            played_fps=set(),
            reasons_out=reasons,
        ), (prompt, reasons)
        assert reasons == ["outcome_not_grounded"], (prompt, reasons)

    no_only_detail = {
        "name": "Category A",
        "rules": "Resolves No if Northgate advance.",
    }
    assert not _text_grounds_target(
        "Northgate advance this summer",
        outcome_name="Yes",
        market_name="Category A",
        market_detail=no_only_detail,
    )
    assert _text_grounds_target(
        "Tarn Studio outpaces rivals",
        outcome_name="Yes",
        market_name="Yes",
        market_detail=details[980604],
    )
    assert not _text_grounds_target(
        "Tarn launches a film",
        outcome_name="Yes",
        market_name="Yes",
        market_detail=details[980604],
    )
