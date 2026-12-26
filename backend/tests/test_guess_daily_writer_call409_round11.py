from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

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


def _side_card(context: str, *, market_id: int) -> dict[str, object]:
    return {
        "id": "e1",
        "kind": "side",
        "topic": "Stars",
        "emoji": "🎬",
        "extras": ["🌟", "🏆"],
        "prompt": "Northfield wins the 2025 Orion Crown",
        "short": "Northfield wins the 2025 Orion Crown",
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Yes"},
    }


def _validate_side(
    context: str,
    *,
    market_id: int,
    details: dict[int, dict[str, object]],
    now: datetime,
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    ok = validate_written_card(
        _side_card(context, market_id=market_id),
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-15",
        played_fps=set(),
        enforce_pairing_groups=True,
        reasons_out=reasons,
    )
    return ok, reasons


@pytest.mark.parametrize(
    "context",
    [
        "Tied entrants can share the Orion Crown.",
        "If two contenders tie, co-winners share the award.",
        "Co-winners share the title unless a playoff splits the spot.",
        "Tied finalists share a spot when no tiebreaker splits them.",
    ],
)
def test_non_quantified_share_does_not_fail_unit_grounding(context: str) -> None:
    """Verb and non-quantified uses of 'share' must not fail _CLAIM_UNIT_TOKENS."""
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        981101: _detail(
            981101,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield claims the 2025 Orion Crown award.",
            rules=(
                "Resolves Yes if Northfield wins the 2025 Orion Crown title. "
                "If two contenders or finalists tie without a playoff or tiebreaker that splits the spot, "
                "co-winners stand together."
            ),
        )
    }

    ok, reasons = _validate_side(context, market_id=981101, details=details, now=now)
    assert "context_ungrounded_fact" not in reasons
    assert ok is True, (context, reasons)


@pytest.mark.parametrize(
    "context",
    [
        "Northfield captured a 15% market share last quarter.",
        "Northfield needs a 12.5% share to qualify.",
        "Northfield collects 0.5 share for each point.",
        "Northfield receives one share from the pool.",
        "Northfield earns a bonus per share distributed.",
        "Each share counts toward the Orion Crown tally.",
        "Northfield won half a share in the tally.",
        "Northfield claimed a single share from the panel.",
        "Northfield issued 100 shares in January.",
        "Northfield shared the Orion Crown title in July.",
    ],
)
def test_quantified_share_still_fails_when_ungrounded(context: str) -> None:
    """Quantified unit uses of 'share' and plural 'shares' stay blocked unless grounded."""
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        981102: _detail(
            981102,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield wins the 2025 Orion Crown.",
            rules="Resolves Yes if Northfield wins the 2025 Orion Crown.",
        )
    }

    ok, reasons = _validate_side(context, market_id=981102, details=details, now=now)
    assert ok is False
    assert "context_ungrounded_fact" in reasons


def test_quantified_share_passes_when_share_appears_in_corpus() -> None:
    """Quantified 'share' passes once grounded in the source rules."""
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        981103: _detail(
            981103,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield wins the 2025 Orion Crown.",
            rules=(
                "Resolves Yes if Northfield reaches a 15% market share for the 2025 Orion Crown."
            ),
        )
    }

    ok, reasons = _validate_side(
        "Northfield held a 15% market share in 2025.",
        market_id=981103,
        details=details,
        now=now,
    )
    assert ok is True, reasons
    assert reasons == []


@pytest.mark.parametrize(
    ("rules_phrase", "context"),
    [
        (
            "one common certificate",
            "Northfield receives one common share.",
        ),
        (
            "one preferred certificate",
            "Northfield receives one preferred share.",
        ),
        (
            "15 percent market slice",
            "Northfield reached a 15 percent market share.",
        ),
        (
            "one-quarter slice",
            "Northfield receives one-quarter share.",
        ),
        (
            "a third portion",
            "Northfield receives a third share.",
        ),
        (
            "two-thirds portion",
            "Northfield receives two-thirds share.",
        ),
        (
            "quarter of a slice",
            "Northfield receives a quarter of a share.",
        ),
        (
            "1 preferred seat",
            "Northfield receives 1 preferred share.",
        ),
        (
            "1 common seat",
            "Northfield receives 1 common share.",
        ),
        (
            "0.5 common seat",
            "Northfield receives 0.5 common share.",
        ),
        (
            "15 percent national market increase",
            "Northfield reached a 15 percent national market share.",
        ),
        (
            "15% national market increase",
            "Northfield reached a 15% national market share.",
        ),
        (
            "one Class A seat",
            "Northfield receives one Class A share.",
        ),
        (
            "one new common seat",
            "Northfield receives one new common share.",
        ),
    ],
)
def test_modified_and_fractional_quantified_share_fails_without_share_in_source(
    rules_phrase: str,
    context: str,
) -> None:
    """Source carrying quantity + modifier on another noun must still refuse ungrounded 'share'."""
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        981104: _detail(
            981104,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield wins the 2025 Orion Crown.",
            rules=f"Resolves Yes if Northfield receives {rules_phrase} for the 2025 Orion Crown.",
        )
    }

    ok, reasons = _validate_side(context, market_id=981104, details=details, now=now)
    assert ok is False, (rules_phrase, context, reasons)
    assert "context_ungrounded_fact" in reasons


def test_mixed_share_verb_and_ungrounded_noun_still_fails() -> None:
    """A genuine verb 'share' in the same sentence must not excuse an ungrounded noun 'share'."""
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        981106: _detail(
            981106,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield wins the 2025 Orion Crown.",
            rules=(
                "Resolves Yes if Northfield wins the 2025 Orion Crown title. "
                "If two contenders tie, co-winners stand together and receive 1 preferred seat."
            ),
        )
    }

    ok, reasons = _validate_side(
        "Co-winners share the title and receive 1 preferred share.",
        market_id=981106,
        details=details,
        now=now,
    )
    assert ok is False, reasons
    assert "context_ungrounded_fact" in reasons


@pytest.mark.parametrize(
    ("rules_phrase", "context"),
    [
        (
            "one common share",
            "Northfield receives one common share.",
        ),
        (
            "1 preferred share",
            "Northfield receives 1 preferred share.",
        ),
        (
            "15 percent national market share",
            "Northfield reached a 15 percent national market share.",
        ),
    ],
)
def test_supported_modified_share_passes(rules_phrase: str, context: str) -> None:
    """Modified singular 'share' passes when the source explicitly grounds 'share'."""
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    details = {
        981105: _detail(
            981105,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield wins the 2025 Orion Crown.",
            rules=f"Resolves Yes if Northfield receives {rules_phrase} for the 2025 Orion Crown.",
        )
    }

    ok, reasons = _validate_side(context, market_id=981105, details=details, now=now)
    assert ok is True, reasons
    assert reasons == []


@pytest.mark.parametrize(
    ("rules_suffix", "context", "expected_ok"),
    [
        # Positive source: "Finalists split the title in a tie."
        ("Finalists split the title in a tie.", "Finalists share the title in a tie.", True),
        ("Finalists split the title in a tie.", "Finalists cannot share the title in a tie.", False),
        ("Finalists split the title in a tie.", "Finalists do not share the title in a tie.", False),
        # Negated / playoff source: "Tied finalists cannot split the title. A playoff selects one winner."
        (
            "Tied finalists cannot split the title. A playoff selects one winner.",
            "Tied finalists cannot share the title.",
            True,
        ),
        (
            "Tied finalists cannot split the title. A playoff selects one winner.",
            "Tied finalists can share the title.",
            False,
        ),
        # Sole-winner source.
        (
            "Resolves Yes if Northfield is the sole winner of the 2025 Orion Crown title. A playoff selects one winner if finalists tie.",
            "Tied finalists cannot share the title.",
            True,
        ),
        (
            "Resolves Yes if Northfield is the sole winner of the 2025 Orion Crown title. A playoff selects one winner if finalists tie.",
            "Tied finalists can share the title.",
            False,
        ),
        # Unsupported source (no tie/sharing/sole-winner rule in source).
        ("", "Tied entrants can share the Orion Crown.", False),
        ("", "Tied entrants cannot share the Orion Crown.", False),
        ("", "Finalists share the title in a tie.", False),
        ("", "Finalists cannot share the title in a tie.", False),
        # Existing co-winner fixture negated opposite.
        (
            "If two contenders or finalists tie without a playoff or tiebreaker that splits the spot, co-winners stand together.",
            "Tied entrants cannot share the Orion Crown.",
            False,
        ),
    ],
)
def test_share_verb_preserves_source_support_and_polarity(
    rules_suffix: str,
    context: str,
    expected_ok: bool,
) -> None:
    """Verb 'share' passes only when source rules support sharing with matching polarity."""
    now = datetime(2025, 1, 15, 9, 0, tzinfo=timezone.utc)
    base_rules = "Resolves Yes if Northfield wins the 2025 Orion Crown title."
    rules = f"{base_rules} {rules_suffix}".strip()
    details = {
        981107: _detail(
            981107,
            now,
            name="Northfield 2025 Orion Crown",
            description="Resolves Yes if Northfield wins the 2025 Orion Crown.",
            rules=rules,
        )
    }

    ok, reasons = _validate_side(context, market_id=981107, details=details, now=now)
    if expected_ok:
        assert ok is True, (rules_suffix, context, reasons)
        assert reasons == []
    else:
        assert ok is False, (rules_suffix, context, reasons)
        assert "context_ungrounded_fact" in reasons
