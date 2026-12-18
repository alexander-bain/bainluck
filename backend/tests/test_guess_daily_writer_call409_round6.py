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
        980607: _base_detail(
            980607,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne finishes in the top 3 before June 15, 2025.",
        ),
    }
    for card in (
        _side_card(
            "Maya Lin signs a new studio film before June 15, 2025",
            "Maya Lin signs a new studio film",
            "Resolves based on studio project filings by June 15, 2025.",
            market_id=980601,
        ),
        _side_card(
            "Maya Lin releases a new album before June 15, 2025",
            "Maya Lin releases a new album",
            "Resolves before June 15, 2025.",
            market_id=980605,
        ),
        _side_card(
            "Kessa Dyne is eliminated before June 15, 2025",
            "Kessa Dyne is eliminated",
            "Market settles by June 15, 2025.",
            market_id=980606,
        ),
        _side_card(
            "Kessa Dyne finishes in the top 3 before June 15, 2025",
            "Kessa Dyne finishes in the top 3",
            "Market settles by June 15, 2025.",
            market_id=980607,
        ),
    ):
        reasons: list[str] = []
        assert validate_written_card(
            card,
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=reasons,
        ), (card["prompt"], reasons)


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
        ("Northgate outpaces Tarn Studio before June 15, 2025", "Northgate outpaces Tarn Studio", 980604),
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
        "Tarn Studio outpaces Northgate before June 15, 2025",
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


def test_yes_clause_rejects_negated_inverted_swapped_negated_card_and_changed_object():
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
        980622: _base_detail(
            980622,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne beats Pell Arden in the final before June 15, 2025.",
        ),
        980623: _base_detail(
            980623,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne wins before June 15, 2025.",
        ),
        980624: _base_detail(
            980624,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne wins the semifinal before June 15, 2025.",
        ),
        980625: _base_detail(
            980625,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne finishes in the top 3 before June 15, 2025.",
        ),
        980626: _base_detail(
            980626,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne wins by more than 5 points before June 15, 2025.",
        ),
        980627: _base_detail(
            980627,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne scores before halftime in the final before June 15, 2025.",
        ),
        980628: _base_detail(
            980628,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne signs before the deadline before June 15, 2025.",
        ),
        980629: _base_detail(
            980629,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne is eliminated early before June 15, 2025.",
        ),
        980630: _base_detail(
            980630,
            now,
            name="Category A Nominee",
            rules="Resolves Yes if Kessa Dyne wins at least 3 races before June 15, 2025.",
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
        # Card-side swaps, negated card verbs, and changed objects:
        ("Pell Arden beats Kessa Dyne in the final before June 15, 2025", "Pell Arden beats Kessa Dyne", 980622),
        ("Kessa Dyne is not eliminated before June 15, 2025", "Kessa Dyne is not eliminated", 980616),
        ("Kessa Dyne avoids getting eliminated before June 15, 2025", "Kessa Dyne avoids getting eliminated", 980616),
        ("Kessa Dyne survives being eliminated before June 15, 2025", "Kessa Dyne survives being eliminated", 980616),
        ("Kessa Dyne never wins before June 15, 2025", "Kessa Dyne never wins", 980623),
        ("Kessa Dyne wins nothing before June 15, 2025", "Kessa Dyne wins nothing", 980623),
        ("Kessa Dyne wins the whole title before June 15, 2025", "Kessa Dyne wins whole title", 980624),
        ("Kessa Dyne finishes outside the top 3 before June 15, 2025", "Kessa Dyne finishes outside top 3", 980625),
        ("Kessa Dyne wins by fewer than 5 points before June 15, 2025", "Kessa Dyne wins by fewer than 5 points", 980626),
        # Timing-word flips ("before/after/early/late") and qualifier-dropping short lines:
        ("Kessa Dyne scores after halftime in the final before June 15, 2025", "Kessa Dyne scores after halftime in the final", 980627),
        ("Kessa Dyne signs after the deadline before June 15, 2025", "Kessa Dyne signs after the deadline", 980628),
        ("Kessa Dyne is eliminated late before June 15, 2025", "Kessa Dyne is eliminated late", 980629),
        ("Kessa Dyne wins by more than 5 points before June 15, 2025", "Kessa Dyne wins by 5 points", 980626),
        ("Kessa Dyne wins at least 3 races before June 15, 2025", "Kessa Dyne wins 3 races", 980630),
        ("Kessa Dyne finishes in the top 3 before June 15, 2025", "Kessa Dyne finishes in the top", 980625),
        ("Kessa Dyne wins the semifinal before June 15, 2025", "Kessa Dyne wins", 980624),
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
