from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.guess_daily_writer import validate_written_card


def _detail(market_id: int, now: datetime, **extra: object) -> dict[str, object]:
    stamp = (now - timedelta(hours=1)).isoformat()
    detail: dict[str, object] = {
        "id": market_id,
        "name": "Orion Crown Winner 2025",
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


def _four_card(context: str, *, market_id: int) -> dict[str, object]:
    return {
        "id": "m1",
        "kind": "four",
        "topic": "Stars",
        "emoji": "🎬",
        "extras": ["🌟", "🏆"],
        "prompt": "Northfield wins the 2025 Orion Crown",
        "short": "Northfield wins the 2025 Orion Crown",
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Northfield"},
        "options": ["Northfield", "Crestline", "Harborview", "Bramble"],
    }


def _versus_card(context: str, *, market_a: int, market_b: int) -> dict[str, object]:
    return {
        "id": "e1",
        "kind": "versus",
        "topic": "Stars",
        "emoji": "🎬",
        "extras": ["🌟", "🏆"],
        "prompt": "Which is more likely?",
        "short": "Northfield wins the Orion Crown or Crestline wins the Vela Title",
        "context": context,
        "options": [
            {
                "market_id": market_a,
                "outcome_name": "Yes",
                "label": "Northfield wins the 2025 Orion Crown",
                "short": "Northfield wins the Orion Crown",
                "emoji": "🌟",
            },
            {
                "market_id": market_b,
                "outcome_name": "Yes",
                "label": "Crestline wins the 2025 Vela Title",
                "short": "Crestline wins the Vela Title",
                "emoji": "🏆",
            },
        ],
    }


def test_contraction_suffix_and_gerund_negated_sufficiency_pass_while_result_claims_fail():
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat()
    details = {
        981001: _detail(
            981001,
            now,
            name="2025 Orion Crown Winner",
            description="Northfield enters as a film nominee for the 2025 Orion Crown.",
            rules="Resolves Yes for the studio taking the 2025 Orion Crown. Decided by December 31, 2025.",
            outcomes=[
                {"id": 98100101, "name": "Northfield", "probability": 0.4, "rendered_percent": 40, "last_updated": stamp},
                {"id": 98100102, "name": "Crestline", "probability": 0.3, "rendered_percent": 30, "last_updated": stamp},
                {"id": 98100103, "name": "Harborview", "probability": 0.2, "rendered_percent": 20, "last_updated": stamp},
                {"id": 98100104, "name": "Bramble", "probability": 0.1, "rendered_percent": 10, "last_updated": stamp},
            ],
        ),
        981002: _detail(
            981002,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield claims the 2025 Orion Crown.",
            rules="Both the Orion Crown jury selection and final title announcement are required. Decided by December 31, 2025.",
        ),
        981003: _detail(
            981003,
            now,
            name="Crestline 2025 Vela Title",
            description="Resolves Yes if Crestline claims the 2025 Vela Title.",
            rules="A crown or title jury short list alone is not enough. Decided by December 31, 2025.",
            outcomes=[
                {"id": 98100301, "name": "Yes", "probability": 0.25, "rendered_percent": 25, "last_updated": stamp},
                {"id": 98100302, "name": "No", "probability": 0.75, "rendered_percent": 75, "last_updated": stamp},
            ],
        ),
    }

    # Copula contraction suffix ('s / ’s) on four card must not trigger outcome_verb_hit.
    for good_ctx in (
        "Northfield’s a film nominee for the 2025 Orion Crown.",
        "Northfield's the studio for the 2025 Orion Crown.",
        "Whoever is the title holder enters.",
        "The studio decides whether Northfield is the title holder.",
    ):
        reasons: list[str] = []
        assert validate_written_card(
            _four_card(good_ctx, market_id=981001),
            expected_step="medium",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            enforce_pairing_groups=True,
            reasons_out=reasons,
        ) is True, (good_ctx, reasons)

    # Real completed claim and copula + result-role claims on four/side cards must fail.
    details[981004] = _detail(
        981004,
        now,
        name="Maya Lin Nomination 2025",
        description="Maya Lin enters for the 2025 Orion Crown.",
        rules="Resolves Yes if Maya Lin wins the 2025 Orion Crown.",
    )
    for bad_four_ctx in (
        "Northfield took the 2025 Orion Crown earlier.",
        "Bramble's the title holder.",
        "Harborview's the cup winner already.",
        "Harborview is the reigning cup winner.",
        "When asked, Bramble's the cup winner.",
        "If you ask fans, Bramble's the title holder.",
        "Not surprisingly, Bramble is the title holder.",
        "Bramble, never shy, is the title holder.",
        "Until Friday, Harborview is the cup winner.",
    ):
        bad_four_reasons: list[str] = []
        assert validate_written_card(
            _four_card(bad_four_ctx, market_id=981001),
            expected_step="medium",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            enforce_pairing_groups=True,
            reasons_out=bad_four_reasons,
        ) is False, bad_four_ctx
        assert "context_ungrounded_fact" in bad_four_reasons

    for bad_side_ctx in (
        "Maya Lin's the title holder.",
        "Maya Lin's the reigning title holder.",
    ):
        bad_side_reasons: list[str] = []
        side_card = {
            "id": "e2",
            "kind": "side",
            "topic": "Stars",
            "emoji": "🎬",
            "extras": ["🌟", "🏆"],
            "prompt": "Maya Lin wins the 2025 Orion Crown",
            "short": "Maya Lin wins the 2025 Orion Crown",
            "context": bad_side_ctx,
            "source": {"market_id": 981004, "outcome_name": "Yes"},
        }
        assert validate_written_card(
            side_card,
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            enforce_pairing_groups=True,
            reasons_out=bad_side_reasons,
        ) is False, bad_side_ctx
        assert "context_ungrounded_fact" in bad_side_reasons

    # Clause-start gerund + negated sufficiency predicate passes on versus card.
    for good_versus_ctx in (
        "Winning the crown is not enough for Crestline to win the Vela Title.",
        "Taking the title alone does not settle Northfield for the Orion Crown.",
    ):
        reasons = []
        assert validate_written_card(
            _versus_card(good_versus_ctx, market_a=981002, market_b=981003),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            enforce_pairing_groups=True,
            reasons_out=reasons,
        ) is True, (good_versus_ctx, reasons)

    # Past-tense or affirmative gerund outcome clauses remain refused.
    for bad_versus_ctx in (
        "Winning the crown settled the Vela Title.",
        "Taking the title did not count for Northfield.",
        "Northfield captured the crown while Crestline watched the Vela Title.",
    ):
        bad_reasons: list[str] = []
        assert validate_written_card(
            _versus_card(bad_versus_ctx, market_a=981002, market_b=981003),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            enforce_pairing_groups=True,
            reasons_out=bad_reasons,
        ) is False, bad_versus_ctx
        assert "context_ungrounded_fact" in bad_reasons
