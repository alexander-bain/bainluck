"""Tests for held game/final deadline dates on Discover futures cards (Call 314)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils import held_final_dates as hfd
from app.utils.feed_reasons import (
    generate_futures_context_summary,
    generate_futures_headline,
    generate_futures_reason,
)
from app.utils.futures_highlights import compute_futures_highlight

NOW = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _reset_held_final_dates_cache():
    hfd.clear_held_final_dates_cache()
    yield
    hfd.clear_held_final_dates_cache()


def test_effective_copy_resolution_date_prefers_earlier_upcoming_held_date():
    venue_dt = NOW + timedelta(days=20)
    final_dt = NOW + timedelta(days=2)
    later_dt = NOW + timedelta(days=25)
    past_dt = NOW - timedelta(hours=2)

    assert hfd.effective_copy_resolution_date(venue_dt, final_dt, now=NOW) == final_dt
    assert hfd.effective_copy_resolution_date(venue_dt, later_dt, now=NOW) == venue_dt
    assert hfd.effective_copy_resolution_date(None, final_dt, now=NOW) == final_dt
    assert hfd.effective_copy_resolution_date(venue_dt, None, now=NOW) == venue_dt
    # Past held date stays past so copy emits nothing rather than falling back to padded venue_dt.
    assert hfd.effective_copy_resolution_date(venue_dt, past_dt, now=NOW) == past_dt
    assert hfd.effective_copy_resolution_date(None, past_dt, now=NOW) == past_dt


def test_past_held_date_suppresses_resolving_soon_codes_instead_of_falling_back_to_venue():
    venue_dt = NOW + timedelta(days=20)
    past_dt = NOW - timedelta(hours=2)
    copy_dt = hfd.effective_copy_resolution_date(venue_dt, past_dt, now=NOW)
    assert copy_dt == past_dt

    outcomes = [
        {"name": "Team A", "probability": 0.60, "probability_change_24h": None},
        {"name": "Team B", "probability": 0.40, "probability_change_24h": None},
    ]
    hl = compute_futures_highlight(
        market_tier=1,
        sport_category="basketball",
        resolution_date=venue_dt,
        copy_resolution_date=copy_dt,
        outcomes=outcomes,
        source_count=1,
        now=NOW,
        market_name="NBA: Tournament Winner",
    )
    assert not any(r.startswith("resolving_soon_") for r in hl.reasons)
    assert hfd.resolving_soon_code_changed(
        hl.reasons, venue_dt, NOW, outcomes=outcomes, market_name="NBA: Tournament Winner"
    )
    reason = generate_futures_reason(
        highlight_reasons=hl.reasons,
        market_name="NBA: Tournament Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
        now=NOW,
    )
    headline = generate_futures_headline(
        highlight_reasons=hl.reasons,
        market_name="NBA: Tournament Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
    )
    ctx = generate_futures_context_summary(
        headline=headline,
        highlight_reasons=hl.reasons,
        market_name="NBA: Tournament Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
    )
    assert "within a month" not in reason.lower()
    assert "within a month" not in ctx.lower()
    assert "resolving within" not in reason.lower()
    assert "resolves within" not in ctx.lower()


def test_two_days_before_final_uses_two_days_copy_without_changing_score_or_flags():
    venue_dt = NOW + timedelta(days=20)
    final_dt = NOW + timedelta(days=1, hours=18)
    effective = hfd.effective_copy_resolution_date(venue_dt, final_dt, now=NOW)

    outcomes = [
        {"name": "Team A", "probability": 0.60, "probability_change_24h": None},
        {"name": "Team B", "probability": 0.40, "probability_change_24h": None},
    ]
    hl_baseline = compute_futures_highlight(
        market_tier=1,
        sport_category="basketball",
        resolution_date=venue_dt,
        outcomes=outcomes,
        source_count=1,
        now=NOW,
        market_name="NBA: 2026 NBA Cup Winner",
    )
    hl_with_final = compute_futures_highlight(
        market_tier=1,
        sport_category="basketball",
        resolution_date=venue_dt,
        copy_resolution_date=effective,
        outcomes=outcomes,
        source_count=1,
        now=NOW,
        market_name="NBA: 2026 NBA Cup Winner",
    )
    assert hl_with_final.score == hl_baseline.score
    assert hl_with_final.raw_score == hl_baseline.raw_score
    assert hl_with_final.flags.is_resolving_soon is hl_baseline.flags.is_resolving_soon
    assert "micro_bet" not in hl_with_final.reasons
    assert "resolving_soon_2d" in hl_with_final.reasons
    assert "resolving_soon_30d" not in hl_with_final.reasons

    reason_with_final = generate_futures_reason(
        highlight_reasons=hl_with_final.reasons,
        market_name="NBA: 2026 NBA Cup Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
        now=NOW,
    )
    headline_with_final = generate_futures_headline(
        highlight_reasons=hl_with_final.reasons,
        market_name="NBA: 2026 NBA Cup Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
    )
    context_with_final = generate_futures_context_summary(
        headline=headline_with_final,
        highlight_reasons=hl_with_final.reasons,
        market_name="NBA: 2026 NBA Cup Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
    )
    assert "resolving within two days" in reason_with_final.lower()
    assert "resolves within two days" in context_with_final.lower()
    assert "within a month" not in reason_with_final.lower()
    assert "within a month" not in context_with_final.lower()


@pytest.mark.asyncio
async def test_load_held_final_dates_resolves_direct_container_and_anchor_via_in_clause():
    final_dt = datetime(2025, 1, 17, 1, 0, tzinfo=timezone.utc)
    direct_dt = datetime(2025, 1, 16, 20, 0, tzinfo=timezone.utc)
    anchor_dt = datetime(2025, 1, 17, 2, 0, tzinfo=timezone.utc)
    anchor_sqls: list[str] = []

    class _FakeDB:
        async def execute(self, stmt):
            sql = str(stmt)
            assert "FROM events JOIN sports" not in sql
            if "FROM events" in sql:
                return SimpleNamespace(all=lambda: [(701, direct_dt)])
            if "FROM event_edges" in sql:
                return SimpleNamespace(all=lambda: [(2, final_dt)])
            if "FROM container_provider_anchors" in sql:
                anchor_sqls.append(sql)
                # Return requested pair plus an unrequested cross-provider collision row to verify Python pair filter.
                return SimpleNamespace(
                    all=lambda: [
                        ("polymarket", "877683", anchor_dt),
                        ("kalshi", "877683", datetime(2025, 1, 15, 0, 0, tzinfo=timezone.utc)),
                    ]
                )
            return SimpleNamespace(all=lambda: [])

    markets = [
        SimpleNamespace(
            id=1,
            name="Player assists",
            source="kalshi",
            external_id="KX-1",
            event_id=701,
            market_tier=5,
            market_type="player_prop",
            market_metadata=None,
        ),
        SimpleNamespace(
            id=2,
            name="Tournament Winner",
            source="polymarket",
            external_id="poly-2",
            event_id=None,
            market_metadata=None,
        ),
        SimpleNamespace(
            id=59249431,
            name="Tournament Final Winner",
            source="polymarket",
            external_id="877683",
            event_id=None,
            market_metadata=None,
        ),
    ]

    dates = await hfd.load_held_final_dates(_FakeDB(), markets)
    assert dates == {1: direct_dt, 2: final_dt, 59249431: anchor_dt}
    assert dates.source_counts == {"game": 1, "container": 1, "anchor": 1}
    assert len(anchor_sqls) == 1
    assert " IN " in anchor_sqls[0]
    assert " OR " not in anchor_sqls[0]


@pytest.mark.asyncio
async def test_load_held_final_dates_tolerates_non_sql_db_double():
    class _FailingDB:
        async def execute(self, _stmt):
            raise RuntimeError("non-sql test double")

    markets = [
        SimpleNamespace(id=10, name="Some future", source="polymarket", external_id="10", event_id=99)
    ]
    assert await hfd.load_held_final_dates(_FailingDB(), markets) == {}


@pytest.mark.asyncio
async def test_score_futures_uses_held_final_date_for_deadline_copy(caplog):
    import logging
    from unittest.mock import AsyncMock, patch

    from app.routes import feed as feed_mod
    from app.utils import container_member_rendered_percent as cmrp
    from app.utils.personalization import PersonalizationContext

    now = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)
    venue_dt = now + timedelta(days=20)
    final_dt = now + timedelta(days=1, hours=18)

    def _outcome(oid: int, name: str, prob: float):
        return SimpleNamespace(
            id=oid,
            market_id=59249431,
            external_id=f"OUT-{oid}",
            name=name,
            current_probability=prob,
            opening_probability=prob,
            probability_change_24h=0.01,
            current_yes_bid=max(0.0, prob - 0.01),
            current_yes_ask=min(1.0, prob + 0.01),
            rank=oid,
            rank_change_24h=0,
            last_updated=now,
            price_changed_at=now,
            price_observed_epoch=int(now.timestamp()),
            is_winner=None,
            resolution_source=None,
            team_id=None,
            winning_outcome=None,
            is_withheld=False,
        )

    market = SimpleNamespace(
        id=59249431,
        name="NBA: 2026 NBA Cup Winner",
        source="polymarket",
        external_id="877683",
        sport_id=1,
        event_id=None,
        category="championship",
        llm_sport_category="basketball",
        market_tier=1,
        market_type="field",
        mutually_exclusive=True,
        commence_time=None,
        resolution_date=venue_dt,
        expiration_time=venue_dt,
        status="open",
        volume_24h=5000.0,
        liquidity=2000.0,
        open_interest=1000.0,
        group_id="g-cup",
        group_type=None,
        canonical_market_key="NBA:cup:winner",
        story_key=None,
        updated_at=now,
        created_at=now - timedelta(days=5),
        market_metadata={
            "discover_llm": {
                "schema_version": 1,
                "topic": "Sports",
                "subtopic": "basketball",
                "archetype": "title_winner",
                "audience_scope": "broad",
                "salience_score": 4,
                "entities": ["Team A"],
                "junk_flags": [],
            }
        },
        category_tags=[],
        market_tags=[],
        hook_description=None,
        hook_generated_at=None,
        hook_leader_at_generation=None,
        image_url=None,
        outcomes=[
            _outcome(1, "Denver Nuggets", 0.45),
            _outcome(2, "Boston Celtics", 0.35),
            _outcome(3, "Oklahoma City Thunder", 0.20),
        ],
        sport=SimpleNamespace(id=1, key="basketball_nba", name="NBA"),
    )

    class _FakeDB:
        async def execute(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []))

        async def scalars(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: [])

    held_map = hfd.HeldFinalDatesMap({59249431: final_dt}, source_counts={"game": 0, "container": 0, "anchor": 1})
    timings: list[dict[str, float | str]] = []
    with (
        caplog.at_level(logging.INFO, logger=feed_mod.__name__),
        patch.object(feed_mod, "withheld_price_outcome_ids_for_markets", AsyncMock(return_value={})),
        patch.object(feed_mod, "_query_canonical_source_counts", AsyncMock(return_value=({}, {}))),
        patch.object(feed_mod, "_team_names_by_id", AsyncMock(return_value={})),
        patch.object(feed_mod, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(feed_mod, "graded_out_leg_ids_by_market", AsyncMock(return_value={})),
        patch.object(cmrp, "load_board_member_rendered_percents", AsyncMock(return_value={})),
        patch.object(hfd, "load_held_final_dates", AsyncMock(return_value=held_map)),
    ):
        scored = await feed_mod._score_futures(
            _FakeDB(),
            now,
            None,
            PersonalizationContext(),
            preloaded_base={"markets": [market], "curator_ids": set()},
            price_refresh=False,
            timing_records=timings,
            timing_started_at=1.0,
        )

    assert len(scored) == 1
    card = scored[0]
    ctx = (card.get("context_summary") or card["data"].get("context_summary") or "").lower()
    reason = (card.get("reason") or "").lower()
    assert "resolves within two days" in ctx
    assert "resolving within two days" in reason
    assert "within a month" not in ctx
    assert "within a month" not in reason
    assert any(entry.get("stage") == "futures.held_final_dates" for entry in timings)
    assert "held_final_dates_summary path=discover markets_asked=1 held_found=1 game=0 container=0 anchor=1 deadline_lines_changed=1" in caplog.text


@pytest.mark.asyncio
async def test_safe_query_all_uses_savepoint_and_recovers_on_sql_error():
    events: list[str] = []

    class _Nested:
        async def __aenter__(self):
            events.append("enter")
            return self

        async def __aexit__(self, exc_type, _exc, _tb):
            events.append("rollback" if exc_type else "commit")
            return False

    class _SavepointDB:
        def begin_nested(self):
            return _Nested()

        async def execute(self, _stmt):
            raise RuntimeError("undefined_table")

    markets = [
        SimpleNamespace(id=10, name="Some future", source="polymarket", external_id="10", event_id=99)
    ]
    assert await hfd.load_held_final_dates(_SavepointDB(), markets) == {}
    assert events == ["enter", "rollback", "enter", "rollback", "enter", "rollback"]


@pytest.mark.asyncio
async def test_load_held_final_dates_skips_deferred_orm_columns_without_lazy_load():
    """Slim load_only FuturesMarket rows (without event_id loaded) never fire sync IO."""

    class _DeferredAttrDescriptor:
        def __init__(self, col_name: str):
            self.col_name = col_name

        def __get__(self, instance, owner=None):
            if instance is None:
                return self
            d = instance.__dict__
            if self.col_name in d:
                return d[self.col_name]
            raise AssertionError(f"Unexpected lazy load on deferred column {self.col_name!r}")

    class _SlimOrmMarket:
        id = _DeferredAttrDescriptor("id")
        event_id = _DeferredAttrDescriptor("event_id")
        source = _DeferredAttrDescriptor("source")
        external_id = _DeferredAttrDescriptor("external_id")
        market_metadata = _DeferredAttrDescriptor("market_metadata")
        name = _DeferredAttrDescriptor("name")

        def __init__(self):
            self.__dict__["_sa_instance_state"] = object()
            self.__dict__["id"] = 42
            self.__dict__["source"] = "polymarket"
            self.__dict__["name"] = "Champion"

    class _EmptyDB:
        async def execute(self, _stmt):
            return SimpleNamespace(all=lambda: [])

    assert await hfd.load_held_final_dates(_EmptyDB(), [_SlimOrmMarket()]) == {}


@pytest.mark.asyncio
async def test_load_held_final_dates_skips_direct_event_for_tier1_field_future():
    """Season-long / championship futures with an accidental event_id must not use Event.commence_time."""
    direct_dt = datetime(2025, 1, 16, 20, 0, tzinfo=timezone.utc)
    seen_event_queries: list[str] = []

    class _RecordingDB:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM events JOIN sports" in sql:
                return SimpleNamespace(all=lambda: [])
            if "FROM events" in sql:
                seen_event_queries.append(sql)
                return SimpleNamespace(all=lambda: [(701, direct_dt), (702, direct_dt)])
            return SimpleNamespace(all=lambda: [])

    season_market = SimpleNamespace(
        id=10,
        name="NBA Championship Winner",
        source="polymarket",
        external_id="poly-10",
        event_id=701,
        market_tier=1,
        market_type="field",
        market_metadata=None,
    )
    prop_market = SimpleNamespace(
        id=11,
        name="Player assists",
        source="kalshi",
        external_id="KX-11",
        event_id=702,
        market_tier=5,
        market_type="player_prop",
        market_metadata=None,
    )
    dates = await hfd.load_held_final_dates(_RecordingDB(), [season_market, prop_market])
    assert 10 not in dates
    assert dates[11] == direct_dt


@pytest.mark.asyncio
async def test_load_held_final_dates_caches_hits_and_none_held_for_five_minutes(monkeypatch):
    """Per-market 5-minute process cache serves both held dates and misses with 0 DB statements."""
    hfd.clear_held_final_dates_cache()
    anchor_dt = datetime(2025, 1, 17, 20, 0, tzinfo=timezone.utc)
    now_mono = [1000.0]
    monkeypatch.setattr(hfd.time, "monotonic", lambda: now_mono[0])

    execute_calls = 0

    class _CountingDB:
        async def execute(self, stmt):
            nonlocal execute_calls
            execute_calls += 1
            sql = str(stmt)
            if "container_provider_anchors" in sql:
                return SimpleNamespace(all=lambda: [("polymarket", "ev-1", anchor_dt)])
            return SimpleNamespace(all=lambda: [])

    db = _CountingDB()
    held_m = SimpleNamespace(
        id=91,
        name="Held Future",
        source="polymarket",
        external_id="m-91",
        event_id=None,
        market_tier=1,
        market_type="championship",
        market_metadata={"polymarket_event_id": "ev-1"},
    )
    none_m = SimpleNamespace(
        id=92,
        name="No Held Future",
        source="polymarket",
        external_id="m-92",
        event_id=None,
        market_tier=1,
        market_type="championship",
        market_metadata=None,
    )

    first = await hfd.load_held_final_dates(db, [held_m, none_m])
    assert first == {91: anchor_dt}
    assert first.source_counts == {"game": 0, "container": 0, "anchor": 1}
    assert execute_calls == 2  # container edge + anchor (no event_ids)

    # Inside 5-minute TTL: 0 DB queries, same held date, source_counts, and cached miss for 92.
    now_mono[0] += 299.0
    second = await hfd.load_held_final_dates(db, [held_m, none_m])
    assert second == {91: anchor_dt}
    assert second.source_counts == {"game": 0, "container": 0, "anchor": 1}
    assert execute_calls == 2

    # Past 5-minute TTL: refreshes from DB.
    now_mono[0] += 2.0
    third = await hfd.load_held_final_dates(db, [held_m, none_m])
    assert third == {91: anchor_dt}
    assert execute_calls == 4

    # Savepoint failure must not cache "none held".
    hfd.clear_held_final_dates_cache()
    failing_calls = 0

    class _FlakyDB:
        def begin_nested(self):
            class _Ctx:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_args):
                    return False

            return _Ctx()

        async def execute(self, stmt):
            nonlocal failing_calls
            failing_calls += 1
            if failing_calls <= 2:
                raise RuntimeError("transient_db_err")
            if "container_provider_anchors" in str(stmt):
                return SimpleNamespace(all=lambda: [("polymarket", "ev-1", anchor_dt)])
            return SimpleNamespace(all=lambda: [])

    flaky = _FlakyDB()
    assert await hfd.load_held_final_dates(flaky, [held_m]) == {}
    assert await hfd.load_held_final_dates(flaky, [held_m]) == {91: anchor_dt}


@pytest.mark.asyncio
async def test_score_futures_price_refresh_skips_summary_log_and_reuses_held_cache(caplog):
    """Price refresh skips held_final_dates_summary and hits the process cache across polls."""
    import logging
    from unittest.mock import AsyncMock, patch
    from app.routes import feed as feed_mod
    from app.utils import container_member_rendered_percent as cmrp
    from app.utils.personalization import PersonalizationContext

    hfd.clear_held_final_dates_cache()
    now = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)
    final_dt = now + timedelta(days=2)

    def _outcome(oid: int, name: str, prob: float):
        return SimpleNamespace(
            id=oid,
            market_id=59249499,
            external_id=f"o-{oid}",
            name=name,
            current_probability=prob,
            opening_probability=prob,
            probability_change_24h=0.01,
            current_yes_bid=max(0.0, prob - 0.01),
            current_yes_ask=min(1.0, prob + 0.01),
            rank=oid,
            rank_change_24h=0,
            last_updated=now - timedelta(minutes=1),
            price_changed_at=now - timedelta(minutes=1),
            price_observed_epoch=int((now - timedelta(minutes=1)).timestamp()),
            is_winner=None,
            resolution_source=None,
            team_id=None,
            winning_outcome=None,
            is_withheld=False,
        )

    market = SimpleNamespace(
        id=59249499,
        name="Tournament Champion",
        source="polymarket",
        external_id="m-59249499",
        sport_id=1,
        event_id=None,
        category="championship",
        llm_sport_category="basketball",
        market_tier=1,
        market_type="field",
        mutually_exclusive=True,
        commence_time=None,
        resolution_date=now + timedelta(days=20),
        expiration_time=now + timedelta(days=20),
        status="open",
        volume_24h=5000.0,
        liquidity=2000.0,
        open_interest=1000.0,
        group_id="g-59249499",
        group_type=None,
        canonical_market_key="tournament:champ",
        story_key=None,
        updated_at=now,
        created_at=now - timedelta(days=5),
        market_metadata={
            "polymarket_event_id": "poly-ev-59249499",
            "discover_llm": {
                "schema_version": 1,
                "topic": "Sports",
                "subtopic": "basketball",
                "archetype": "title_winner",
                "audience_scope": "broad",
                "salience_score": 4,
                "entities": ["Team A"],
                "junk_flags": [],
            },
        },
        category_tags=[],
        market_tags=[],
        hook_description=None,
        hook_generated_at=None,
        hook_leader_at_generation=None,
        image_url=None,
        outcomes=[
            _outcome(1, "Denver Nuggets", 0.45),
            _outcome(2, "Boston Celtics", 0.35),
            _outcome(3, "Oklahoma City Thunder", 0.20),
        ],
        sport=SimpleNamespace(id=1, key="basketball_nba", name="NBA"),
    )

    db_executes = 0

    class _CountingDB:
        async def execute(self, stmt):
            nonlocal db_executes
            db_executes += 1
            if "container_provider_anchors" in str(stmt):
                return SimpleNamespace(all=lambda: [("polymarket", "poly-ev-59249499", final_dt)])
            return SimpleNamespace(all=lambda: [])

        async def scalars(self, *_a, **_kw):
            return SimpleNamespace(all=lambda: [])

    db = _CountingDB()
    with (
        caplog.at_level(logging.INFO, logger=feed_mod.__name__),
        patch.object(feed_mod, "withheld_price_outcome_ids_for_markets", AsyncMock(return_value={})),
        patch.object(feed_mod, "_query_canonical_source_counts", AsyncMock(return_value=({}, {}))),
        patch.object(feed_mod, "_team_names_by_id", AsyncMock(return_value={})),
        patch.object(feed_mod, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(feed_mod, "graded_out_leg_ids_by_market", AsyncMock(return_value={})),
        patch.object(cmrp, "load_board_member_rendered_percents", AsyncMock(return_value={})),
    ):
        await feed_mod._score_futures(
            db,
            now,
            None,
            PersonalizationContext(),
            preloaded_base={"markets": [market], "curator_ids": set()},
            price_refresh=True,
        )
        first_execs = db_executes
        await feed_mod._score_futures(
            db,
            now,
            None,
            PersonalizationContext(),
            preloaded_base={"markets": [market], "curator_ids": set()},
            price_refresh=True,
        )

    assert first_execs == 2
    assert db_executes == first_execs  # 2nd poll made 0 held_final_dates DB calls
    assert "held_final_dates_summary" not in caplog.text
