"""Guards for #15165: board rows backed by a container_member carry the
member's rendered_percent (e.g. 0.795 -> 79 rather than 80) across the
board page, search results, and feed/related-rail cards.
"""

from datetime import datetime, timezone
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routes import events as events_routes
from app.routes import feed as feed_routes
from app.routes.feed import _apply_card_percents, _score_futures
from app.routes.futures import get_futures_market
import app.utils.container_member_rendered_percent as cmrp
from app.utils.personalization import PersonalizationContext


def _outcome(
    outcome_id: int,
    name: str,
    probability: float | None,
    *,
    external_id: str | None = None,
) -> SimpleNamespace:
    now = datetime(2025, 11, 15, tzinfo=timezone.utc)
    return SimpleNamespace(
        id=outcome_id,
        name=name,
        external_id=external_id,
        current_probability=probability,
        current_american_odds=None,
        opening_probability=probability,
        opening_american_odds=None,
        probability_change_24h=None,
        price_changed_at=now,
        rank=None,
        rank_change_24h=None,
        team_id=None,
        volume_24h=1000.0,
        volume_24h_at=now,
        last_updated=now,
        opening_captured_at=now,
        calibration_probability=None,
        current_yes_bid=None,
        current_yes_ask=None,
        is_winner=None,
        resolution_source=None,
        contract_label=None,
        contract_type=None,
        market_subtitle=None,
        threshold_value=None,
        threshold_unit=None,
    )


def _board_market(
    market_id: int = 999101,
    *,
    market_type: str = "field",
    group_id: str | None = "polymarket:999001",
    outcomes: list[SimpleNamespace] | None = None,
) -> SimpleNamespace:
    now = datetime(2025, 11, 15, tzinfo=timezone.utc)
    return SimpleNamespace(
        id=market_id,
        name="Sample milestone by...?",
        source="polymarket",
        external_id="999001",
        market_type=market_type,
        group_id=group_id,
        group_type=None,
        status="open",
        category="Entertainment",
        description=None,
        category_tags=[],
        llm_sport_category="entertainment",
        market_tier=3,
        canonical_market_key=None,
        mutually_exclusive=False,
        sport_id=None,
        sport=None,
        event_id=None,
        curation_score_adj=0.0,
        image_url=None,
        image_width=None,
        image_height=None,
        hook_description=None,
        hook_generated_at=None,
        hook_leader_at_generation=None,
        market_metadata=None,
        volume_24h=5000.0,
        open_interest=5000.0,
        updated_at=now,
        commence_time=None,
        resolution_date=None,
        created_at=now,
        resolved_at=None,
        llm_league=None,
        llm_gender=None,
        llm_level=None,
        outcomes=outcomes or [],
    )


class TestContainerMemberRenderedPercent15165:
    def test_member_yes_rendered_percent_allocates_half_point_consistently(self):
        assert cmrp.member_yes_rendered_percent(0.795, 0.205) == 79
        assert cmrp.member_yes_rendered_percent(0.205, 0.795) == 20
        assert cmrp.member_yes_rendered_percent(None, 0.5) is None
        assert cmrp.member_yes_rendered_percent(0.0, 1.0) is None

    @pytest.mark.asyncio
    async def test_loads_matching_member_rendered_percent_for_field_board(self):
        matched = _outcome(101, "Milestone Alpha", 0.795, external_id="0xabc123")
        matched_suffix = _outcome(
            102, "Milestone Beta", 0.765, external_id="0xdef456_yes"
        )
        unmatched = _outcome(103, "Milestone Gamma", 0.295, external_id="0x999")
        stale = _outcome(104, "Milestone Delta", 0.505, external_id="0xstale")
        board = _board_market(
            outcomes=[matched, matched_suffix, unmatched, stale]
        )

        db_rows = [
            ("polymarket:999001", 801, "0xabc123", "Yes", 0.795),
            ("polymarket:999001", 801, "0xabc123", "No", 0.205),
            ("polymarket:999001", 802, "0xdef456", "Yes", 0.765),
            ("polymarket:999001", 802, "0xdef456", "No", 0.235),
            # Member moved away from board price — must NOT stamp stale allocation.
            ("polymarket:999001", 804, "0xstale", "Yes", 0.65),
            ("polymarket:999001", 804, "0xstale", "No", 0.35),
        ]
        db = SimpleNamespace(
            execute=AsyncMock(return_value=SimpleNamespace(all=lambda: db_rows))
        )

        rps_by_market = await cmrp.load_board_member_rendered_percents(db, [board])
        assert rps_by_market == {999101: {101: 79, 102: 76}}

        rows = [
            {"id": 101, "name": "Milestone Alpha", "probability": 0.795},
            {"id": 102, "name": "Milestone Beta", "probability": 0.765},
            {"id": 103, "name": "Milestone Gamma", "probability": 0.295},
            {"id": 104, "name": "Milestone Delta", "probability": 0.505},
            # Pre-populated mutually-exclusive row must not be overwritten.
            {"id": 101, "name": "Pre-allocated", "probability": 0.795, "rendered_percent": 80},
        ]
        cmrp.apply_board_member_rendered_percents(rows, rps_by_market[999101])
        assert rows[0]["rendered_percent"] == 79
        assert rows[1]["rendered_percent"] == 76
        assert "rendered_percent" not in rows[2]
        assert "rendered_percent" not in rows[3]
        assert rows[4]["rendered_percent"] == 80

    @pytest.mark.asyncio
    async def test_skips_db_query_when_no_field_boards_have_external_ids(self):
        db = SimpleNamespace(execute=AsyncMock())
        binary_market = _board_market(
            market_type="binary",
            outcomes=[_outcome(1, "Yes", 0.795, external_id="0xabc123")],
        )
        no_ext_board = _board_market(
            market_type="field",
            outcomes=[_outcome(2, "Option A", 0.795, external_id=None)],
        )
        exclusive_board = _board_market(
            market_type="field",
            outcomes=[_outcome(3, "Option B", 0.795, external_id="0xabc123")],
        )
        exclusive_board.mutually_exclusive = True

        assert (
            await cmrp.load_board_member_rendered_percents(
                db, [binary_market, no_ext_board, exclusive_board]
            )
            == {}
        )
        db.execute.assert_not_awaited()

    def test_apply_card_percents_preserves_member_rendered_percent(self):
        top_outcomes_data = [
            {"id": 101, "name": "Milestone Alpha", "probability": 0.795},
            {"id": 102, "name": "Milestone Gamma", "probability": 0.295},
            {"id": 103, "name": "Milestone Epsilon", "probability": 0.105},
        ]
        cmrp.apply_board_member_rendered_percents(top_outcomes_data, {101: 79})
        _apply_card_percents(
            top_outcomes_data,
            mutually_exclusive=False,
            question="Sample milestone by...?",
        )
        assert top_outcomes_data[0]["rendered_percent"] == 79
        assert top_outcomes_data[1]["rendered_percent"] == 30
        assert top_outcomes_data[2]["rendered_percent"] == 11

    @pytest.mark.asyncio
    async def test_get_futures_market_preserves_independence_and_attaches_member_percent(self):
        matched = _outcome(101, "Milestone Alpha", 0.795, external_id="0xabc123")
        other = _outcome(102, "Milestone Gamma", 0.295, external_id="0xdef456")
        board = _board_market(market_id=999101, outcomes=[matched, other])

        first_call = SimpleNamespace(scalar_one_or_none=lambda: board)
        member_rows = SimpleNamespace(
            all=lambda: [
                ("polymarket:999001", 801, "0xabc123", "Yes", 0.795),
                ("polymarket:999001", 801, "0xabc123", "No", 0.205),
            ]
        )
        db = SimpleNamespace(execute=AsyncMock(side_effect=[first_call, member_rows]))

        with (
            patch("app.routes.futures.grammy_nominee_fields", AsyncMock(return_value={})),
            patch("app.routes.futures.grammy_pre_nomination_board", AsyncMock(return_value=None)),
            patch("app.routes.futures._load_market_sources", AsyncMock(return_value=(["polymarket"], []))),
            patch("app.routes.futures._withheld_price_outcome_ids", AsyncMock(return_value=set())),
            patch("app.routes.futures._game_container_leg_sides", AsyncMock(return_value=None)),
            patch("app.routes.futures.load_unsupported_opening_ids", AsyncMock(return_value=set())),
            patch("app.routes.futures._fleet_newest_observation", AsyncMock(return_value=None)),
            patch("app.routes.futures._game_container_lead_leg", AsyncMock(return_value=None)),
            patch("app.routes.futures.out_legs_by_market", AsyncMock(return_value={})),
            patch("app.routes.futures._game_container_of_event_id", AsyncMock(return_value=None)),
            patch("app.routes.futures._container_member_parent_ladder", AsyncMock(return_value=None)),
        ):
            detail = await get_futures_market(market_id=999101, db=db)

        assert detail["outcome_prices_are_independent"] is True
        by_id = {o["id"]: o for o in detail["outcomes"]}
        assert by_id[101]["rendered_percent"] == 79
        assert "rendered_percent" not in by_id[102]

    @pytest.mark.asyncio
    async def test_chunks_group_ids_across_selects(self, monkeypatch):
        b1 = _board_market(market_id=999101, group_id="g:1", outcomes=[_outcome(101, "A", 0.795, external_id="0x1")])
        b2 = _board_market(market_id=999102, group_id="g:2", outcomes=[_outcome(102, "B", 0.795, external_id="0x2")])
        b3 = _board_market(market_id=999103, group_id="g:3", outcomes=[_outcome(103, "C", 0.795, external_id="0x3")])

        chunk_1_rows = SimpleNamespace(
            all=lambda: [("g:1", 801, "0x1", "Yes", 0.795), ("g:1", 801, "0x1", "No", 0.205), ("g:2", 802, "0x2", "Yes", 0.795), ("g:2", 802, "0x2", "No", 0.205)]
        )
        chunk_2_rows = SimpleNamespace(
            all=lambda: [("g:3", 803, "0x3", "Yes", 0.795), ("g:3", 803, "0x3", "No", 0.205)]
        )
        db = SimpleNamespace(execute=AsyncMock(side_effect=[chunk_1_rows, chunk_2_rows]))
        monkeypatch.setattr(cmrp, "CHUNK", 2)

        rps = await cmrp.load_board_member_rendered_percents(db, [b1, b2, b3])
        assert db.execute.await_count == 2
        assert rps == {999101: {101: 79}, 999102: {102: 79}, 999103: {103: 79}}

    @pytest.mark.asyncio
    async def test_get_futures_market_fails_open_when_member_read_raises(self, caplog):
        matched = _outcome(101, "Milestone Alpha", 0.795, external_id="0xabc123")
        other = _outcome(102, "Milestone Gamma", 0.295, external_id="0xdef456")
        board = _board_market(market_id=999101, outcomes=[matched, other])

        first_call = SimpleNamespace(scalar_one_or_none=lambda: board)
        db = SimpleNamespace(
            execute=AsyncMock(side_effect=[first_call, RuntimeError("member read failed")])
        )

        with (
            caplog.at_level(logging.WARNING, logger="app.utils.container_member_rendered_percent"),
            patch("app.routes.futures.grammy_nominee_fields", AsyncMock(return_value={})),
            patch("app.routes.futures.grammy_pre_nomination_board", AsyncMock(return_value=None)),
            patch("app.routes.futures._load_market_sources", AsyncMock(return_value=(["polymarket"], []))),
            patch("app.routes.futures._withheld_price_outcome_ids", AsyncMock(return_value=set())),
            patch("app.routes.futures._game_container_leg_sides", AsyncMock(return_value=None)),
            patch("app.routes.futures.load_unsupported_opening_ids", AsyncMock(return_value=set())),
            patch("app.routes.futures._fleet_newest_observation", AsyncMock(return_value=None)),
            patch("app.routes.futures._game_container_lead_leg", AsyncMock(return_value=None)),
            patch("app.routes.futures.out_legs_by_market", AsyncMock(return_value={})),
            patch("app.routes.futures._game_container_of_event_id", AsyncMock(return_value=None)),
            patch("app.routes.futures._container_member_parent_ladder", AsyncMock(return_value=None)),
        ):
            detail = await get_futures_market(market_id=999101, db=db)

        assert detail["outcome_prices_are_independent"] is True
        by_id = {o["id"]: o for o in detail["outcomes"]}
        assert "rendered_percent" not in by_id[101]
        assert any("member" in r.getMessage().lower() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_score_futures_fails_open_and_records_timing_mark_when_member_read_raises(
        self, monkeypatch, caplog
    ):
        now = datetime(2025, 11, 15, tzinfo=timezone.utc)
        board = _board_market(
            market_id=999101,
            outcomes=[
                _outcome(101, "Milestone Alpha", 0.795, external_id="0xabc123"),
                _outcome(102, "Milestone Gamma", 0.295, external_id="0xdef456"),
                _outcome(103, "Milestone Epsilon", 0.105, external_id="0xghi789"),
            ],
        )
        db = SimpleNamespace(
            execute=AsyncMock(side_effect=RuntimeError("member read failed"))
        )
        timing_records: list[dict[str, float | str]] = []

        monkeypatch.setattr(feed_routes, "_query_canonical_source_counts", AsyncMock(return_value=({}, {})))
        monkeypatch.setattr(feed_routes, "_team_names_by_id", AsyncMock(return_value={}))
        monkeypatch.setattr(feed_routes, "withheld_price_outcome_ids_for_markets", AsyncMock(return_value={}))
        monkeypatch.setattr(feed_routes, "out_legs_by_market", AsyncMock(return_value={}))
        monkeypatch.setattr(feed_routes, "graded_out_leg_ids_by_market", AsyncMock(return_value={}))
        monkeypatch.setattr(feed_routes, "market_not_trading", lambda *a, **k: False)

        with caplog.at_level(logging.WARNING, logger="app.utils.container_member_rendered_percent"):
            items = await _score_futures(
                db,
                now,
                None,
                PersonalizationContext(),
                preloaded_base={"markets": [board], "curator_ids": set()},
                price_refresh=True,
                timing_records=timing_records,
                timing_started_at=0.0,
            )

        assert len(items) == 1
        top = items[0]["data"]["top_outcomes"]
        assert top[0]["id"] == 101
        assert top[0]["rendered_percent"] == 80
        assert any(r["stage"] == "futures.member_rendered_percents" for r in timing_records)
        assert any("member" in r.getMessage().lower() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_search_events_fails_open_when_member_read_raises(self, monkeypatch, caplog):
        board = _board_market(
            market_id=999101,
            outcomes=[
                _outcome(101, "Milestone Alpha", 0.795, external_id="0xabc123"),
                _outcome(102, "Milestone Gamma", 0.295, external_id="0xdef456"),
                _outcome(103, "Milestone Epsilon", 0.105, external_id="0xghi789"),
            ],
        )

        def _make_result(rows=(), *, scalars=None):
            r = MagicMock()
            r.scalars.return_value.all.return_value = list(scalars or rows)
            r.scalars.return_value.unique.return_value.all.return_value = list(scalars or rows)
            r.scalars.return_value.first.return_value = None
            r.fetchall.return_value = []
            r.all.return_value = []
            r.scalar.return_value = 0
            r.scalar_one_or_none.return_value = None
            r.first.return_value = None
            r.mappings.return_value.all.return_value = []
            return r

        async def _execute(stmt, *a, **k):
            try:
                low = str(stmt).lower()
            except Exception:
                return _make_result()
            if low.lstrip().startswith("select futures_markets.group_id,"):
                raise RuntimeError("member read failed")
            if "futures_markets" in low and low.lstrip().startswith("select futures_markets.id,"):
                return _make_result(scalars=[board])
            return _make_result()

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=_execute)
        db.begin_nested = AsyncMock(return_value=AsyncMock())
        rc = MagicMock()
        rc.get.return_value = None

        with (
            caplog.at_level(logging.WARNING, logger="app.utils.container_member_rendered_percent"),
            patch("app.tasks.redis_state.get_redis_client", return_value=rc),
            patch("app.routes.events._load_gei_percentiles", AsyncMock(return_value={})),
            patch("app.routes.events._build_team_lookup", AsyncMock(return_value={})),
            patch("app.routes.events.folded_probability_sources_batch", AsyncMock(return_value={})),
            patch("app.routes.events._record_trending", MagicMock()),
        ):
            payload = await events_routes.search_events(
                request=MagicMock(),
                response=MagicMock(),
                q="sample milestone",
                db=db,
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=False,
                current_user=None,
            )

        served = payload.get("futures") or []
        assert any(f["id"] == 999101 for f in served)
        board_payload = next(f for f in served if f["id"] == 999101)
        by_id = {o["id"]: o for o in board_payload["top_outcomes"]}
        assert "rendered_percent" not in by_id[101]
        assert any("member" in r.getMessage().lower() for r in caplog.records)
