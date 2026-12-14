"""Regression tests for /api/feed latency reductions (#14074)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import feed as feed_route
from app.utils import outcome_display
from app.utils import principal_independent_cache as pic
from app.utils import roundup_containers

NOW = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)


def test_assert_plain_data_and_codec_preserve_exact_types_and_error_paths():
    payload = {
        "rows": [
            [[1, "~tilde", Decimal("0.425"), NOW, date(2025, 1, 15), True, None], [2.5, (10, "a")]],
        ],
        42: "int-key",
    }
    count = pic.assert_plain_data(payload)
    assert count > 10

    encoded = pic.encode_shared_payload(payload)
    decoded = pic.decode_shared_payload(encoded)
    assert decoded == payload
    assert isinstance(decoded["rows"][0][0][2], Decimal)
    assert isinstance(decoded["rows"][0][0][3], datetime)
    assert isinstance(decoded["rows"][0][0][4], date)
    assert isinstance(decoded["rows"][0][1][1], tuple)

    bad = {"rows": [{"inner": SimpleNamespace(x=1)}]}
    with pytest.raises(pic.NotPlainData) as exc_info:
        pic.assert_plain_data(bad)
    assert "value['rows'][0]['inner']" in str(exc_info.value)


def test_prepared_display_context_matches_unprepared_and_runs_divisor_once(monkeypatch):
    outcomes = [
        SimpleNamespace(
            id=i + 1,
            external_id=f"EXT-{i}",
            name=f"Contender {i}",
            current_probability=Decimal(str(prob)),
            probability_change_24h=Decimal("0.01"),
            opening_probability=Decimal("0.15"),
            calibration_probability=Decimal("0.15"),
            current_yes_bid=Decimal(str(round(prob - 0.01, 2))),
            current_yes_ask=Decimal(str(round(prob + 0.01, 2))),
        )
        for i, prob in enumerate([0.45, 0.35, 0.25, 0.15])
    ]
    market = SimpleNamespace(source="polymarket", name="Winner of the championship?", market_metadata={})

    # Baseline without _prepared
    baseline_scale = feed_route._feed_display_scale(
        outcomes, market.name, mutually_exclusive=True, field_complete=True, market=market
    )
    baseline_top = feed_route._normalize_feed_probabilities(
        [
            {"id": o.id, "name": feed_route._card_outcome_name(o), "probability": float(o.current_probability)}
            for o in outcomes[:3]
        ],
        outcomes,
        market.name,
        mutually_exclusive=True,
        field_complete=True,
        market=market,
    )
    baseline_card = {
        "distribution_outcomes": [
            {"label": feed_route._card_outcome_name(o), "probability": float(o.current_probability)}
            for o in outcomes
        ]
    }
    feed_route._annotate_distribution_allocations(
        baseline_card,
        outcomes,
        market.name,
        mutually_exclusive=True,
        field_complete=True,
        market=market,
    )

    calls = 0
    real_divisor = outcome_display.display_probability_divisor

    def _counting_divisor(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_divisor(*args, **kwargs)

    monkeypatch.setattr(outcome_display, "display_probability_divisor", _counting_divisor)

    ctx = feed_route._prepare_feed_display_context(
        outcomes, market.name, mutually_exclusive=True, field_complete=True, market=market
    )
    assert calls == 1
    assert ctx["scale"] == baseline_scale

    prepared_top = feed_route._normalize_feed_probabilities(
        [
            {"id": o.id, "name": feed_route._card_outcome_name(o), "probability": float(o.current_probability)}
            for o in outcomes[:3]
        ],
        outcomes,
        market.name,
        mutually_exclusive=True,
        field_complete=True,
        market=market,
        _prepared=ctx,
    )
    prepared_card = {
        "distribution_outcomes": [
            {"label": feed_route._card_outcome_name(o), "probability": float(o.current_probability)}
            for o in outcomes
        ]
    }
    feed_route._annotate_distribution_allocations(
        prepared_card,
        outcomes,
        market.name,
        mutually_exclusive=True,
        field_complete=True,
        market=market,
        _prepared=ctx,
        _card_names={id(o): feed_route._card_outcome_name(o) for o in outcomes},
    )

    assert calls == 1
    assert prepared_top == baseline_top
    assert prepared_card == baseline_card


@pytest.mark.asyncio
async def test_filter_available_read_time_roundups_skips_container_deepcopy_and_batches(monkeypatch):
    p1 = roundup_containers.RoundupProducer(
        slug="mach-readtime-one-test",
        name="One",
        kind="curated_slate",
        category="sports",
        section_title="One",
        footer="",
        produce=lambda db: None,
        rule={"availability": "read_time"},
    )
    p2 = roundup_containers.RoundupProducer(
        slug="mach-readtime-two-test",
        name="Two",
        kind="curated_slate",
        category="sports",
        section_title="Two",
        footer="",
        produce=lambda db: None,
        rule={"availability": "read_time"},
    )

    class _SentinelPayload:
        def __deepcopy__(self, memo):
            raise AssertionError("container_payload should not be deepcopied on feed page checks")

    now_ts = NOW.timestamp()
    roundup_containers._roundup_local_cache[(p1.slug, "live")] = (
        now_ts,
        {"type": "bundle", "data": {"title": "Updated One"}},
        _SentinelPayload(),
    )
    roundup_containers._roundup_local_cache[(p2.slug, "live")] = (
        now_ts,
        {"type": "bundle", "data": {"title": "Updated Two"}},
        _SentinelPayload(),
    )
    try:
        monkeypatch.setattr(roundup_containers, "_roundup_producer_index", lambda: {p1.slug: p1, p2.slug: p2})
        monkeypatch.setattr(roundup_containers, "is_read_time_roundup_producer", lambda p: True)
        monkeypatch.setattr(
            roundup_containers,
            "_match_roundup_producer_for_card",
            lambda item, idx: idx.get(item.get("slug")),
        )

        items = [
            {"type": "bundle", "slug": p1.slug, "data": {"title": "Stale One"}},
            {"type": "bundle", "slug": p2.slug, "data": {"title": "Updated Two"}},
        ]
        filtered = await roundup_containers.filter_available_read_time_roundups(
            items, AsyncMock(spec=AsyncSession), now=now_ts + 1.0
        )
        assert [row["data"]["title"] for row in filtered] == ["Updated One", "Updated Two"]
    finally:
        roundup_containers._roundup_local_cache.pop((p1.slug, "live"), None)
        roundup_containers._roundup_local_cache.pop((p2.slug, "live"), None)
