"""Guard tests for #14561 / LIVE 147: drop enumerated 'Leader N' placeholder rows."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app.routes.futures import _format_market_detail
from app.utils.outcome_display import is_placeholder_outcome_name


class _Stub(SimpleNamespace):
    def __getattr__(self, _name: str):
        return None


def test_numbered_and_lettered_leader_placeholders_filtered():
    for idx in range(1, 41):
        assert is_placeholder_outcome_name(f"Leader {idx}") is True
    for letter in ("A", "B", "Z", "AA"):
        assert is_placeholder_outcome_name(f"Leader {letter}") is True

    # Real identities and non-slot phrases containing "Leader" or numbers must stay.
    for real_name in (
        "Delcy Rodríguez",
        "Edmundo González",
        "Maria Corina Machado",
        "Driver 44",
        "Player 7",
        "World Leader",
        "Majority Leader",
    ):
        assert is_placeholder_outcome_name(real_name) is False, real_name


def test_futures_market_detail_drops_forty_leader_placeholders():
    ts = datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc)
    real_rows = [
        _Stub(
            id=1,
            external_id="ven-1",
            name="Delcy Rodríguez",
            current_probability=0.927,
            opening_probability=0.90,
            probability_change_24h=0.02,
            rank=1,
            team_id=None,
            is_winner=None,
            resolution_source=None,
            volume=5000.0,
            current_yes_bid=0.92,
            current_yes_ask=0.93,
            last_updated=ts,
        ),
        _Stub(
            id=2,
            external_id="ven-2",
            name="Edmundo González",
            current_probability=0.068,
            opening_probability=0.07,
            probability_change_24h=0.0,
            rank=2,
            team_id=None,
            is_winner=None,
            resolution_source=None,
            volume=1200.0,
            current_yes_bid=0.06,
            current_yes_ask=0.07,
            last_updated=ts,
        ),
    ]
    leader_placeholders = [
        _Stub(
            id=100 + i,
            external_id=f"ven-leader-{i}",
            name=f"Leader {i}",
            current_probability=None,
            opening_probability=None,
            probability_change_24h=0.0,
            rank=10 + i,
            team_id=None,
            is_winner=None,
            resolution_source=None,
            volume=0.0,
            current_yes_bid=None,
            current_yes_ask=None,
            last_updated=ts,
        )
        for i in range(1, 41)
    ]

    market = _Stub(
        id=114199,
        name="Venezuela leader end of 2026?",
        description="Venezuela leadership market.",
        sport=None,
        category="politics",
        llm_sport_category="politics",
        status="open",
        source="polymarket",
        external_id="venezuela-leader-2026",
        market_type=None,
        mutually_exclusive=True,
        commence_time=None,
        resolution_date=datetime(2025, 7, 1, 0, 0, tzinfo=timezone.utc),
        outcomes=[*real_rows, *leader_placeholders],
        market_tier=2,
        category_tags=["politics"],
        market_metadata=None,
        canonical_market_key="venezuela-leader-2026",
        group_id=None,
        group_type=None,
        volume_24h=6200.0,
        hook_description=None,
        image_url=None,
        updated_at=ts,
    )

    detail = _format_market_detail(market)
    served_names = [o["name"] for o in detail["outcomes"]]
    assert "Delcy Rodríguez" in served_names
    assert "Edmundo González" in served_names
    assert not any(name.startswith("Leader ") for name in served_names)
