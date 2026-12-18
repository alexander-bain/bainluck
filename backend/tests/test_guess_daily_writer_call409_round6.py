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
        "resolution_date": "2025-06-15T23:59:00+00:00",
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
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        980601: _base_detail(
            980601,
            now,
            name="Category A Nominee",
            rules=(
                'This market will resolve to "Yes" if Maya Lin signs a new studio film before June 15, 2025 '
                '(per CineWire). Resolves No if Mira Chen signs instead.'
            ),
        ),
        980605: _base_detail(
            980605,
            now,
            name="Yes",
            rules="Resolves Yes if Maya Lin releases a new album before June 15, 2025.",
        ),
        980606: _base_detail(
            980606,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne is eliminated before June 15, 2025.",
        ),
    }
    card = _side_card(
        "Maya Lin signs onto a new studio project before June 15, 2025",
        "Maya Lin signs a new studio project",
        "Resolves based on studio project filings by June 15, 2025.",
    )
    reasons: list[str] = []
    assert validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-15",
        played_fps=set(),
        reasons_out=reasons,
    ), reasons

    card_yes_only = _side_card(
        "Maya Lin releases a new studio record before June 15, 2025",
        "Maya Lin releases a new album",
        "Resolves before June 15, 2025.",
        market_id=980605,
    )
    reasons_yes: list[str] = []
    assert validate_written_card(
        card_yes_only,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-15",
        played_fps=set(),
        reasons_out=reasons_yes,
    ), reasons_yes

    card_eliminated = _side_card(
        "Kessa Dyne is eliminated early before June 15, 2025",
        "Kessa Dyne is eliminated early",
        "Market settles by June 15, 2025.",
        market_id=980606,
    )
    reasons_elim: list[str] = []
    assert validate_written_card(
        card_eliminated,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-15",
        played_fps=set(),
        reasons_out=reasons_elim,
    ), reasons_elim


def test_yes_clause_rejects_counterparty_competition_source_partial_and_multiside():
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        980601: _base_detail(
            980601,
            now,
            name="Finalist",
            rules=(
                'This market resolves to Yes if, according to CineWire, Tarn Studio defeats Northgate in the Holm Cup '
                'before June 15, 2025 (per PressBox). Resolves No if Northgate advance.'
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
            rules="Resolves Yes if Tarn Studio outpaces Northgate before June 15, 2025.",
        ),
    }

    bad_prompts = [
        ("Northgate advance before June 15, 2025", "Northgate advance", 980601),
        ("Holm Cup wraps up before June 15, 2025", "Holm Cup finishes", 980601),
        ("CineWire covers the award before June 15, 2025", "CineWire coverage", 980601),
        ("PressBox reports on the award before June 15, 2025", "PressBox report", 980601),
        ("Studio announces a slate before June 15, 2025", "Studio slate", 980601),
        ("Northgate advance before June 15, 2025", "Northgate advance", 980602),
        ("Holm Cup wraps up before June 15, 2025", "Holm Cup finishes", 980603),
        ("Northgate outpaces rivals before June 15, 2025", "Northgate outpaces", 980604),
    ]
    for prompt, short, mid in bad_prompts:
        reasons: list[str] = []
        assert not validate_written_card(
            _side_card(prompt, short, "Market settles by June 15, 2025.", market_id=mid),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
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


def test_yes_clause_rejects_negated_excluding_possessive_role_joint_and_inverted_verbs():
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        980610: _base_detail(
            980610,
            now,
            name="Category Winner",
            rules="Resolves Yes if neither Maya Lin nor Mira Chen wins before June 15, 2025.",
        ),
        980611: _base_detail(
            980611,
            now,
            name="Category Winner",
            rules="Resolves Yes if anyone other than Maya Lin claims the honor before June 15, 2025.",
        ),
        980612: _base_detail(
            980612,
            now,
            name="Category Winner",
            rules="Resolves Yes if Maya Lin does not sign a contract before June 15, 2025.",
        ),
        980613: _base_detail(
            980613,
            now,
            name="Category Winner",
            rules="Resolves Yes if Maya Lin loses to Mira Chen before June 15, 2025.",
        ),
        980614: _base_detail(
            980614,
            now,
            name="Category Winner",
            rules="Resolves Yes if Tarn Studio's opponent forfeits before June 15, 2025.",
        ),
        980615: _base_detail(
            980615,
            now,
            name="Category Winner",
            rules="Resolves Yes if Maya Lin and Mira Chen both reach No. 1 before June 15, 2025.",
        ),
        980616: _base_detail(
            980616,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne is eliminated before June 15, 2025.",
        ),
        980617: _base_detail(
            980617,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne finishes last before June 15, 2025.",
        ),
        980618: _base_detail(
            980618,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne drops out of the race before June 15, 2025.",
        ),
        980619: _base_detail(
            980619,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne concedes the race before June 15, 2025.",
        ),
        980620: _base_detail(
            980620,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Tarn Rovers are relegated before June 15, 2025.",
        ),
        980621: _base_detail(
            980621,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne finishes second before June 15, 2025.",
        ),
    }

    refused_cases = [
        ("Maya Lin wins the prize before June 15, 2025", "Maya Lin wins", 980610),
        ("Maya Lin wins the honor before June 15, 2025", "Maya Lin claims", 980611),
        ("Maya Lin signs a contract before June 15, 2025", "Maya Lin signs", 980612),
        ("Maya Lin beats rivals before June 15, 2025", "Maya Lin wins", 980613),
        ("Tarn Studio forfeits before June 15, 2025", "Tarn Studio forfeits", 980614),
        ("Mira Chen hits No. 1 before June 15, 2025", "Mira Chen hits No. 1", 980615),
        ("Kessa Dyne wins the title before June 15, 2025", "Kessa Dyne wins title", 980616),
        ("Kessa Dyne wins it all before June 15, 2025", "Kessa Dyne wins all", 980617),
        ("Kessa Dyne finishes first before June 15, 2025", "Kessa Dyne finishes first", 980617),
        ("Kessa Dyne wins the race before June 15, 2025", "Kessa Dyne wins race", 980618),
        ("Kessa Dyne takes the race before June 15, 2025", "Kessa Dyne takes race", 980619),
        ("Tarn Rovers stay up before June 15, 2025", "Tarn Rovers stay up", 980620),
        ("Kessa Dyne finishes first before June 15, 2025", "Kessa Dyne finishes first", 980621),
    ]
    for prompt, short, mid in refused_cases:
        reasons: list[str] = []
        assert not validate_written_card(
            _side_card(prompt, short, "Market settles by June 15, 2025.", market_id=mid),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=reasons,
        ), (prompt, reasons)
        assert reasons == ["outcome_not_grounded"], (prompt, reasons)

    # Joint subject passes when BOTH subjects and clause predicate+number match.
    reasons_joint: list[str] = []
    assert validate_written_card(
        _side_card(
            "Maya Lin and Mira Chen both reach No. 1 before June 15, 2025",
            "Maya Lin and Mira Chen reach No. 1",
            "Market settles by June 15, 2025.",
            market_id=980615,
        ),
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-15",
        played_fps=set(),
        reasons_out=reasons_joint,
    ), reasons_joint
