from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.routes import events, futures, title_feed_projection
from app.routes.events import _dedup_verified_title_markets
from app.routes.feed import _dedupe_futures_by_canonical
from app.tasks import base
from app.utils.futures_verified_title import BoardRow
from app.utils.registered_futures_pairs import (
    PRESIDENTIAL_RACE_2028,
    compose_registered_futures_pair,
    merge_registered_pair_history,
)

PAIR = PRESIDENTIAL_RACE_2028
NOW = datetime(2026, 12, 3, 20, tzinfo=timezone.utc)
VANCE = (1625920, 1591723)
OSSOFF = (1625929, 1591729)


@pytest.fixture(autouse=True)
def freeze_futures_clock(monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return NOW.replace(tzinfo=None)
            return NOW.astimezone(tz)

    monkeypatch.setattr(futures, "datetime", FrozenDateTime)


def _board_row(oid, name, chance, *, won=False, grade=None):
    return BoardRow(oid, name, str(oid), chance, NOW, won if grade else None, grade)


def _compose(canonical, alias, **states):
    return compose_registered_futures_pair(
        PAIR,
        canonical,
        alias,
        {
            row.outcome_id: {"id": row.outcome_id, "name": row.name}
            for row in [*canonical, *alias]
        },
        NOW,
        **states,
    )


def test_only_reviewed_outcome_ids_blend_and_one_source_keeps_its_credit():
    verdict = _compose(
        [_board_row(VANCE[0], "J.D. Vance", 0.24), _board_row(42, "Same name", 0.11)],
        [_board_row(VANCE[1], "JD Vance", 0.26), _board_row(43, "Same name", 0.12)],
    )
    assert set(verdict.overlay) == {VANCE[0], 42, 43}
    assert set(verdict.overlay[VANCE[0]].contributing_sources) == {
        "kalshi",
        "polymarket",
    }
    assert 0.24 < verdict.overlay[VANCE[0]].probability < 0.26
    assert verdict.overlay[42].contributing_sources == ["polymarket"]
    assert verdict.overlay[43].contributing_sources == ["kalshi"]


def test_one_early_settlement_keeps_only_the_live_quote_and_no_winner():
    verdict = _compose(
        [_board_row(VANCE[0], "Vance", 1, won=True, grade="clob_authoritative")],
        [_board_row(VANCE[1], "Vance", 0.24)],
        canonical_status="resolved",
    )
    assert verdict.canonical_card_fields["status"] == "open"
    assert verdict.registered_outcomes[0]["is_winner"] is None
    assert verdict.overlay[VANCE[0]].probability == 0.24
    assert verdict.overlay[VANCE[0]].contributing_sources == ["kalshi"]


@pytest.mark.parametrize("agrees", [True, False])
def test_both_terminal_results_have_one_winner_only_when_the_ids_agree(agrees):
    alias_id, name = (VANCE[1], "Vance") if agrees else (OSSOFF[1], "Ossoff")
    verdict = _compose(
        [_board_row(VANCE[0], "Vance", 1, won=True, grade="clob_authoritative")],
        [_board_row(alias_id, name, 1, won=True, grade="api_settlement")],
        canonical_status="resolved",
        alias_status="resolved",
    )
    assert verdict.canonical_card_fields["status"] == "resolved"
    assert not verdict.contributing_sources
    assert bool(verdict.registered_outcomes[0]["is_winner"]) is agrees
    assert ("Ossoff" in verdict.settlement_note) is not agrees


def test_history_combines_available_quotes_without_erasing_any_change():
    histories = {
        "polymarket": [
            {
                "outcome_id": VANCE[0],
                "history": [
                    {"timestamp": "2026-12-03T19:01:00Z", "probability": 0.18},
                    {"timestamp": "2026-12-03T19:04:00Z", "probability": 0.24},
                    {
                        "timestamp": "2026-12-03T19:10:00Z",
                        "probability": 1,
                        "bookmaker": "settlement",
                    },
                ],
            }
        ],
        "kalshi": [
            {
                "outcome_id": VANCE[1],
                "history": [
                    {"timestamp": "2026-12-03T19:03:00Z", "probability": 0.26},
                    {
                        "timestamp": "2026-12-03T19:10:00Z",
                        "probability": 0.09,
                        "provenance": "observed_span",
                    },
                ],
            }
        ],
    }
    [line] = merge_registered_pair_history(
        PAIR,
        histories,
        [{"id": VANCE[0], "name": "Vance"}],
    )
    first, second, third = line["history"]
    assert first["timestamp"] == "2026-12-03T19:01:00+00:00"
    assert first["probability"] == 0.18
    assert first["contributing_sources"] == ["polymarket"]
    assert second["timestamp"] == "2026-12-03T19:03:00+00:00"
    assert third["timestamp"] == "2026-12-03T19:04:00+00:00"
    assert set(third["contributing_sources"]) == {"kalshi", "polymarket"}
    assert 0.24 < third["probability"] < 0.26


@pytest.mark.asyncio
async def test_combined_history_asks_both_boards_for_the_same_candidate(monkeypatch):
    verdict = _compose(
        [_board_row(VANCE[0], "Vance", 0.24)],
        [_board_row(VANCE[1], "Vance", 0.26)],
    )
    result = SimpleNamespace(
        unique=lambda: SimpleNamespace(scalar_one_or_none=lambda: object())
    )
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    monkeypatch.setattr(
        futures, "_resolve_verified_title", AsyncMock(return_value=verdict)
    )
    reads = []

    async def read(**params):
        reads.append((params["market_id"], params["selected_outcome_ids"]))
        chance = 0.24 if params["market_id"] == PAIR.canonical.market_id else 0.26
        oid = next(iter(params["selected_outcome_ids"]))
        return {
            "outcomes": [
                {
                    "outcome_id": oid,
                    "history": [{"timestamp": NOW.isoformat(), "probability": chance}],
                },
            ],
        }

    monkeypatch.setattr(futures, "get_futures_history", read)
    response = await futures._registered_history_response(
        db, PAIR, VANCE[1], 168, 10, None
    )
    assert reads == [
        (PAIR.canonical.market_id, {VANCE[0]}),
        (PAIR.alias.market_id, {VANCE[1]}),
    ]
    assert response["history_basis"]["kind"] == "combined"
    assert response["total_data_points"] == 1
    assert response["observation_times"] == 1


def test_the_pair_folds_before_cached_prices_and_another_board_survives():
    rows = [
        SimpleNamespace(id=i.market_id, source=i.source, external_id=i.external_id)
        for i in (PAIR.alias, PAIR.canonical)
    ]
    separate = SimpleNamespace(id=109520, source="kalshi", external_id="another-market")
    assert _dedup_verified_title_markets([rows[0], separate, rows[1]], {}) == [
        rows[1],
        separate,
    ]
    assert _dedup_verified_title_markets(rows[:1], {}) == rows[:1]
    items = [
        {"data": {"id": row.id, "source": row.source}}
        for row in [rows[0], separate, rows[1]]
    ]
    assert _dedupe_futures_by_canonical(items) == items[1:]


def _race_preview_fixture():
    verdict = _compose(
        [
            _board_row(OSSOFF[0], "Jon Ossoff", 0.1715),
            _board_row(VANCE[0], "J.D. Vance", 0.14),
            _board_row(1625921, "Gavin Newsom", 0.12),
            _board_row(1625924, "Kamala Harris", 0.10),
        ],
        [_board_row(OSSOFF[1], "Jon Ossoff", 0.155), _board_row(VANCE[1], "JD Vance", 0.16)],
    )
    card = {
        "type": "futures",
        "data": {
            "id": PAIR.canonical.market_id,
            "source": PAIR.canonical.source,
            "top_outcomes": [{"id": OSSOFF[0], "name": "Jon Ossoff", "probability": 0.1715}],
        },
    }
    return verdict, card


@pytest.mark.asyncio
async def test_discover_and_detail_print_the_same_registered_leader(monkeypatch):
    verdict, card = _race_preview_fixture()
    unrelated = {
        "type": "futures",
        "data": {"id": 109520, "source": "polymarket", "top_outcomes": [{"probability": 0.19}]},
    }
    monkeypatch.setattr(futures, "_held_verified_title", lambda _: verdict)
    detail = {"outcome_prices_are_independent": True, "lead_outcome_id": VANCE[0]}
    futures._apply_verified_title_to_detail(
        detail, verdict, SimpleNamespace(source=PAIR.canonical.source, outcomes=[])
    )
    projected, unchanged = await title_feed_projection.project_registered_futures_cards(
        [card, unrelated]
    )
    on_card = projected["data"]["top_outcomes"][0]
    on_page = next(row for row in detail["outcomes"] if row["id"] == detail["lead_outcome_id"])
    assert len(detail["outcomes"]) == 4
    assert len(projected["data"]["top_outcomes"]) == 3
    assert "preview_outcome_limit" not in projected["data"]
    assert on_card["id"] == on_page["id"] == OSSOFF[0]
    assert on_card["probability"] == on_page["probability"] == 0.16325
    assert f'{on_card["probability"]:.0%}' == f'{on_page["probability"]:.0%}' == "16%"
    assert detail["outcome_prices_are_independent"] is False
    assert unchanged is unrelated


@pytest.mark.asyncio
async def test_feed_reads_the_registered_board_warmed_without_a_feed_page(monkeypatch):
    verdict, card = _race_preview_fixture()
    db = object()
    saved = {}

    class Redis:
        def get(self, key):
            return saved.get(key)

        def set(self, key, value, *, ex, nx):
            assert ex == 60 and nx
            saved[key] = value

    redis = Redis()
    request_redis = SimpleNamespace(get=AsyncMock(side_effect=redis.get))

    @asynccontextmanager
    async def task_session(*, statement_timeout_ms):
        assert statement_timeout_ms == 5000
        yield db

    monkeypatch.setattr(futures, "_held_verified_title", lambda _: None)
    monkeypatch.setattr(futures, "_verified_title_cache_seconds", lambda: 60)
    monkeypatch.setattr(base, "get_task_session", task_session)
    monkeypatch.setattr(
        title_feed_projection.request_cache, "get_shared_async_redis", AsyncMock(return_value=request_redis)
    )
    market = object()
    read_row = AsyncMock(return_value=market)
    resolve = AsyncMock(return_value=verdict)
    monkeypatch.setattr(events, "_verified_title_row", read_row)
    monkeypatch.setattr(futures, "_compose_verified_title", resolve)

    assert await title_feed_projection.project_registered_futures_cards([card]) == []
    read_row.assert_not_called()
    resolve.assert_not_called()
    await title_feed_projection.warm_registered_futures_projections(redis, 5.0)
    await title_feed_projection.warm_registered_futures_projections(redis, 5.0)
    [warmed] = await title_feed_projection.project_registered_futures_cards([card])
    assert warmed["data"]["top_outcomes"][0]["probability"] == 0.16325
    assert len(warmed["data"]["top_outcomes"]) == 3
    read_row.assert_awaited_once_with(db, PAIR.canonical.market_id)
    resolve.assert_awaited_once_with(db, market)


@pytest.mark.asyncio
async def test_price_refresh_keeps_both_requested_ids_and_uses_only_verified_prices(monkeypatch):
    verdict, canonical = _race_preview_fixture()
    canonical["data"].update(
        display_scale=1.0,
        outcome_revision_at={str(OSSOFF[0]): "new source-row revision"},
        resolved=True,
        winner="One venue's result",
    )
    alias = {"type": "futures", "data": {
        **canonical["data"], "id": PAIR.alias.market_id, "source": PAIR.alias.source,
    }}
    monkeypatch.setattr(futures, "_held_verified_title", lambda _: verdict)

    assert len(await title_feed_projection.project_registered_futures_cards([canonical, alias])) == 1
    updated = await title_feed_projection.project_registered_futures_cards(
        [canonical, alias], deduplicate=False
    )
    assert [card["data"]["id"] for card in updated] == [
        PAIR.canonical.market_id, PAIR.alias.market_id,
    ]
    for card in updated:
        data = card["data"]
        assert data["top_outcomes"][0]["probability"] == 0.16325
        assert data["display_scale"] is None
        assert "outcome_revision_at" not in data
        assert "price_revision_at" not in data["top_outcomes"][0]
        assert data["status"] == "open"
        assert "resolved" not in data
        assert "winner" not in data


@pytest.mark.asyncio
async def test_discover_distribution_outcomes_match_blended_top_outcomes_15605(monkeypatch):
    """#15605: one outcome shows one blended number across top_outcomes and discover_card.distribution_outcomes."""
    verdict, card = _race_preview_fixture()
    card["data"]["outcome_count"] = 10
    card["data"]["discover_card"] = {
        "suggested_format": "outcome_distribution",
        "bundle_candidate": False,
        "comparison_theme": None,
        "threshold_points": [],
        "ladder_treatment_refused": False,
        "field_is_a_race": True,
        "distribution_outcomes": [
            {
                "label": "Jon Ossoff",
                "source_mark": {"state": "single", "sources": [{"key": "polymarket", "probability": 0.1715}]},
                "probability": 0.1715,
                "movement": None,
                "rendered_percent": 17,
            },
            {
                "label": "J.D. Vance",
                "source_mark": {"state": "single", "sources": [{"key": "polymarket", "probability": 0.14}]},
                "probability": 0.14,
                "movement": None,
                "rendered_percent": 14,
            },
        ],
        "distribution_order": "probability",
        "remaining_outcome_count": 2,
    }
    monkeypatch.setattr(futures, "_held_verified_title", lambda _: verdict)

    [projected] = await title_feed_projection.project_registered_futures_cards([card])
    top_first = projected["data"]["top_outcomes"][0]
    dist_first = projected["data"]["discover_card"]["distribution_outcomes"][0]
    assert top_first["name"] == dist_first["label"] == "Jon Ossoff"
    assert top_first["probability"] == dist_first["probability"] == 0.16325
    assert dist_first["rendered_percent"] == 16
    assert top_first["source_mark"] == dist_first["source_mark"]
    assert dist_first["source_mark"]["state"] == "blend"
    assert projected["data"]["outcome_count"] == 4
    assert len(projected["data"]["discover_card"]["distribution_outcomes"]) == 4
    assert projected["data"]["discover_card"]["remaining_outcome_count"] == 0
