from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.utils.guess_daily_writer import validate_written_card


def _base_detail(market_id: int, now: datetime, **extra: object) -> dict[str, object]:
    stamp = (now - timedelta(hours=1)).isoformat()
    detail: dict[str, object] = {
        "id": market_id,
        "name": "Maya Lin Timing 2025",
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


def _four_card(context: str, *, market_id: int) -> dict[str, object]:
    return {
        "id": "m1",
        "kind": "four",
        "topic": "Stars",
        "emoji": "🎬",
        "extras": ["🌟", "🏆"],
        "prompt": "Northfield wins the 2025 Orion Award",
        "short": "Northfield wins the 2025 Orion Award",
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Northfield"},
        "options": ["Northfield", "Crestline", "Harborview", "Bramble"],
    }


def test_demonstrative_unit_anaphors_and_prior_negated_result_clauses_pass_while_real_claims_fail():
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        980801: _base_detail(
            980801,
            now,
            name="Maya Lin Nomination 2025",
            category="Culture",
            rules="Resolves Yes if Maya Lin wins the award in 2025.",
        ),
        980802: _base_detail(
            980802,
            now,
            name="2025 Orion Award Winner",
            category="Culture",
            description=(
                "Northfield has never won the Orion Award. "
                "Crestline previously won the Orion Award earlier. "
                "Bramble awaits the title."
            ),
            rules="Resolves Yes for the studio winning the 2025 Orion Award title. The official jury settles the title cleanly.",
            outcomes=[
                {"id": 98080201, "name": "Northfield", "probability": 0.4, "rendered_percent": 40, "last_updated": (now - timedelta(hours=1)).isoformat()},
                {"id": 98080202, "name": "Crestline", "probability": 0.3, "rendered_percent": 30, "last_updated": (now - timedelta(hours=1)).isoformat()},
                {"id": 98080203, "name": "Harborview", "probability": 0.2, "rendered_percent": 20, "last_updated": (now - timedelta(hours=1)).isoformat()},
                {"id": 98080204, "name": "Bramble", "probability": 0.1, "rendered_percent": 10, "last_updated": (now - timedelta(hours=1)).isoformat()},
            ],
        ),
        980803: _base_detail(
            980803,
            now,
            name="Maya Lin Ceremony 2025",
            category="Culture",
            rules="Resolves Yes if Maya Lin wins on June 10, 2025.",
        ),
    }

    # Demonstrative period anaphor ("that week") passes ONLY with a grounded calendar/unit antecedent
    # earlier in the same context or in the corpus.
    r_ok: list[str] = []
    assert validate_written_card(
        _side_card(
            "Maya Lin wins on June 10, 2025",
            "Maya Lin wins on June 10, 2025",
            "Events open on June 10, 2025 and voting closes that week.",
            market_id=980803,
        ),
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-15",
        played_fps=set(),
        reasons_out=r_ok,
    ), r_ok

    # Unanchored "this/that/the same <unit>" claims with no antecedent must stay refused.
    for unanchored_ctx in (
        "The ceremony is held this week.",
        "Voting closes this hour.",
        "Results land this decade.",
        "The winner is decided this century.",
        "Maya Lin holds the same seat.",
        "The ceremony runs that week under standard voting.",
        "The ceremony runs 4 weeks after nominations close.",
        "Voting ends that week and results follow 1 week later.",
    ):
        r_bad_unit: list[str] = []
        assert not validate_written_card(
            _side_card(
                "Maya Lin wins the award in 2025",
                "Maya Lin wins in 2025",
                unanchored_ctx,
                market_id=980801,
            ),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=r_bad_unit,
        ), (unanchored_ctx, r_bad_unit)
        assert r_bad_unit == ["context_ungrounded_fact"], (unanchored_ctx, r_bad_unit)

    # Negated / prior-instance clauses and framing verbs ("settles", "awaits") pass cleanly.
    for good_ctx in (
        "Northfield has never won the Orion Award.",
        "Crestline previously won the Orion Award earlier.",
        "The official jury settles the title cleanly.",
        "Bramble awaits the title.",
    ):
        r_four_ok: list[str] = []
        assert validate_written_card(
            _four_card(good_ctx, market_id=980802),
            expected_step="medium",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=r_four_ok,
        ), (good_ctx, r_four_ok)

    # Spoiling a second win in the same clause after a prior/negated phrase, or using
    # timeline-relation verbs ("follows", "covers"), must stay refused.
    for spoiler_ctx in (
        "Northfield won the Orion Award outright.",
        "Crestline previously won the Orion Award and won the title again.",
        "Northfield never won before, yet Northfield won the Orion Award title.",
        "Northfield follows its Orion Award title.",
        "Crestline covers the title after winning it.",
        "Northfield's run follows the title win.",
    ):
        r_four_spoiler: list[str] = []
        assert not validate_written_card(
            _four_card(spoiler_ctx, market_id=980802),
            expected_step="medium",
            market_details=details,
            reference_time=now,
            day_seed="2025-01-15",
            played_fps=set(),
            reasons_out=r_four_spoiler,
        ), (spoiler_ctx, r_four_spoiler)
        assert r_four_spoiler == ["context_ungrounded_fact"], (spoiler_ctx, r_four_spoiler)
