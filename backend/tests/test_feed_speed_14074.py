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


def test_try_from_plain_validates_and_rebuilds_in_single_pass():
    from app.utils import futures_market_snapshot as fms

    m_vals = [None] * len(fms.MARKET_ROW_COLUMNS)
    m_vals[0] = 101
    m_vals[1] = "Sample market"
    o_vals = [None] * len(fms.OUTCOME_ROW_COLUMNS)
    o_vals[0] = 1001
    o_vals[1] = "Contender"
    payload = {"v": fms.SNAPSHOT_SCHEMA_VERSION, "rows": [[m_vals, [o_vals], None]]}

    snaps = fms.try_from_plain(payload)
    assert snaps is not None
    assert len(snaps) == 1
    assert snaps[0].id == 101
    assert snaps[0].outcomes[0].id == 1001
    from_plain_snaps = fms.from_plain(payload)
    assert [(s.id, s.name, [o.id for o in s.outcomes]) for s in snaps] == [
        (s.id, s.name, [o.id for o in s.outcomes]) for s in from_plain_snaps
    ]

    assert fms.try_from_plain({"v": fms.SNAPSHOT_SCHEMA_VERSION, "rows": [[m_vals]]}) is None
    assert fms.try_from_plain({"v": "wrong", "rows": []}) is None


def test_normalized_field_comparisons_uses_precomputed_divisor_and_skips_whole_alloc(monkeypatch):
    from app.utils import futures_market_snapshot as fms

    market = SimpleNamespace(
        status="open",
        mutually_exclusive=True,
        name="Winner of the championship?",
        _opening_field_complete=True,
        market_metadata={
            fms.DATED_BASIS_METADATA_KEY: {
                "1": [0.40, "2025-01-14T12:00:00Z"],
                "2": [0.60, "2025-01-14T12:00:00Z"],
            }
        },
        outcomes=[
            SimpleNamespace(id=1, opening_probability=Decimal("0.42"), probability_change_24h=Decimal("0.04"), opening_captured_at=NOW),
            SimpleNamespace(id=2, opening_probability=Decimal("0.58"), probability_change_24h=Decimal("-0.04"), opening_captured_at=NOW),
        ],
    )
    outcomes = [
        {"id": 1, "name": "Alpha", "probability": 0.44, "opening_probability": 0.42, "probability_change_24h": 0.04},
        {"id": 2, "name": "Beta", "probability": 0.66, "opening_probability": 0.58, "probability_change_24h": -0.04},
    ]

    divisor_calls = 0
    orig_divisor = outcome_display.display_probability_divisor
    seen_allocate_whole: list[bool] = []
    orig_normalize = outcome_display.normalize_display_probs

    def _counting_divisor(*args, **kwargs):
        nonlocal divisor_calls
        divisor_calls += 1
        return orig_divisor(*args, **kwargs)

    def _Spy_normalize(*args, **kwargs):
        seen_allocate_whole.append(bool(kwargs.get("allocate_whole", True)))
        return orig_normalize(*args, **kwargs)

    monkeypatch.setattr(outcome_display, "display_probability_divisor", _counting_divisor)
    monkeypatch.setattr(outcome_display, "normalize_display_probs", _Spy_normalize)

    comp = fms.normalized_field_comparisons(market, outcomes, field_complete=True, now=NOW)
    assert comp is not None
    # current + historical + opening = 3 divisor calls (never 6)
    assert divisor_calls == 3
    assert seen_allocate_whole == [False, False, False]
    assert abs(comp[1]["probability"] - 0.4) < 1e-9
    assert abs(comp[2]["probability"] - 0.6) < 1e-9
    assert abs(comp[1]["opening_probability"] - 0.42) < 1e-9
    assert abs(comp[1]["probability_change_24h"] - 0.0) < 1e-9


def test_single_source_mark_and_futures_source_mark_match_multi_path():
    from app.utils.futures_source_mark import futures_outcome_source_mark
    from app.utils.source_mark import quote_source_mark

    # Compare 1-element list fast path vs generator multi-path
    single_list = [{"key": "odds_api", "probability": 0.425, "observed_at": NOW, "count": 4}]
    fast_mark = quote_source_mark(single_list)
    slow_mark = quote_source_mark(iter(single_list))
    assert fast_mark == slow_mark

    market = SimpleNamespace(source="kalshi", status="open")
    outcome = SimpleNamespace(
        is_winner=None,
        resolution_source=None,
        current_probability=Decimal("0.55"),
        dated_trade_observed_at=NOW,
    )
    assert futures_outcome_source_mark(market, outcome, {"probability": 0.55}) == quote_source_mark(
        [{"key": "kalshi", "probability": Decimal("0.55"), "observed_at": NOW}]
    )


def test_get_sport_key_from_ticker_bucketed_matches_linear_scan():
    from app.utils import sport_keys

    for ticker in (
        "KXNBAMVP-27",
        "KXLALIGA2GAME-26",
        "KXPGAAWARDS-27",
        "KXMLBHRDERBY-26",
        "KXSERIEAGAME-26",
        "UNKNOWN-123",
        "",
    ):
        ext_lower = ticker.lower()
        if not ticker or any(ext_lower.startswith(p) for p in sport_keys.KALSHI_TICKER_PREFIXES_NOT_A_SPORT):
            expected = None
        else:
            expected = None
            for mapping in (sport_keys.KALSHI_TICKER_TO_SPORT_KEY, sport_keys.KALSHI_FUTURES_TICKER_TO_SPORT_KEY):
                best = max((p for p in mapping if ext_lower.startswith(p)), key=len, default=None)
                if best is not None:
                    expected = mapping[best]
                    break
        assert sport_keys.get_sport_key_from_ticker(ticker) == expected


def test_decode_shared_payload_bytes_and_fast_decode():
    payload = {
        "v": "t",
        "rows": [[1, "~x", Decimal("0.55"), NOW, date(2025, 1, 15), (7, "k"), {10: "int-key"}]],
    }
    encoded = pic.encode_shared_payload(payload)
    assert pic.decode_shared_payload(encoded.encode("utf-8")) == payload


def test_loads_json_and_shared_payload_preserve_out_of_i64_integers_and_narrow_except(monkeypatch):
    import json

    texts = (
        "18446744073709551616",
        "-9223372036854775809",
        "123456789012345678901234567890",
    )

    class _FakeDecodeError(ValueError):
        pass

    class _FakeOrjsonIntFloatCoercer:
        JSONDecodeError = _FakeDecodeError

        @staticmethod
        def loads(raw):
            # Reproduce orjson's lossy int->float coercion past signed/unsigned 64-bit bounds.
            text = bytes(raw).decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
            def _float_big_int(s: str):
                return float(s)
            return json.loads(text, parse_int=lambda s: _float_big_int(s) if abs(int(s)) > 2**63 - 1 else int(s))

    monkeypatch.setattr(pic, "_orjson", _FakeOrjsonIntFloatCoercer())

    for text in texts:
        expected = int(text)
        for wire in (text, text.encode("utf-8")):
            bare = pic._loads_json(wire)
            assert type(bare) is int and bare == expected

        nested = {"outer": [expected, {"inner": expected}]}
        encoded = pic.encode_shared_payload(nested)
        for wire in (encoded, encoded.encode("utf-8")):
            decoded = pic.decode_shared_payload(wire)
            assert type(decoded["outer"][0]) is int and decoded["outer"][0] == expected
            assert type(decoded["outer"][1]["inner"]) is int and decoded["outer"][1]["inner"] == expected

    # Narrow exception handling: unexpected non-decode errors must propagate instead of falling back.
    class _BrokenOrjson:
        JSONDecodeError = _FakeDecodeError

        @staticmethod
        def loads(_raw):
            raise RuntimeError("unexpected parser bug")

    monkeypatch.setattr(pic, "_orjson", _BrokenOrjson())
    with pytest.raises(RuntimeError, match="unexpected parser bug"):
        pic._loads_json('{"ok": 1}')


@pytest.mark.asyncio
async def test_inflated_non_utf8_envelope_counts_as_undecodable_wire(monkeypatch):
    import zlib
    from app.utils import request_cache as _rc

    pic.clear_shared_builds()
    store: dict[str, object] = {}

    class _FakeRedis:
        async def get(self, key):
            return store.get(key)

        async def set(self, key, value, ex=None):
            store[key] = value
            return True

    async def _get_client():
        return _FakeRedis()

    async def _build_small():
        return {"ok": 1}

    monkeypatch.setattr(_rc, "get_shared_async_redis", _get_client)
    monkeypatch.setenv("FEED_SHARED_CROSS_WORKER_CACHE", "1")
    key = ("utf8-bad", (), 1)
    store[pic.redis_key_for("concepts", key)] = zlib.compress(b'\xff\xfe{"v":1}')
    try:
        res = await pic.get_or_build("concepts", key, _build_small)
        assert res == {"ok": 1}
        reasons = pic.shared_build_stats()["failure_reasons"].get("concepts", {})
        assert reasons.get(pic.FAIL_UNDECODABLE_WIRE, 0) == 1
        assert reasons.get(pic.FAIL_BAD_JSON, 0) == 0
    finally:
        pic.clear_shared_builds()


def test_futures_source_mark_rejects_non_datetime_observed_at_like_master():
    from app.utils.futures_source_mark import futures_outcome_source_mark

    market = SimpleNamespace(source="kalshi", status="open")
    bad_outcome = SimpleNamespace(
        is_winner=None,
        resolution_source=None,
        current_probability=Decimal("0.55"),
        dated_trade_observed_at="2025-01-15T12:00:00Z",
    )
    with pytest.raises(AttributeError):
        futures_outcome_source_mark(market, bad_outcome, {"probability": 0.55})
