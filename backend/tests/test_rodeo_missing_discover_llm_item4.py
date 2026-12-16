"""Guard tests for Rodeo scan drop breakdown and discover_llm starvation fixes (#15847)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import inspect

import pytest

from app.tasks import enrich_markets
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_rodeo_bank import refresh_guess_rodeo_cards_bank
from tests.test_guess_rodeo_proposer_14919 import _make_session, _seed_market


@pytest.mark.asyncio
async def test_refresh_guess_rodeo_cards_bank_records_scan_drops_by_reason(
    monkeypatch, tmp_path
):
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    db, db_sync = _make_session()

    # 1. Missing discover_llm profile -> missing_discover_llm
    m_missing_llm = _seed_market(
        db_sync,
        market_id=830001,
        name="Harbor City stadium roof opens on time",
        description="Harbor City official schedule.",
        topic="culture",
        last_updated=now - timedelta(minutes=10),
        resolution_date=datetime(2025, 2, 15, 12, 0, tzinfo=timezone.utc),
    )
    m_missing_llm.market_metadata = {}

    # 2. Has discover_llm v1 profile with unknown/unmapped topic -> no_rodeo_topic
    m_no_topic = _seed_market(
        db_sync,
        market_id=830002,
        name="Silverwood festival attendance passes 50,000",
        description="Silverwood festival audit.",
        topic="other",
        last_updated=now - timedelta(minutes=10),
        resolution_date=datetime(2025, 2, 15, 12, 0, tzinfo=timezone.utc),
    )
    m_no_topic.llm_sport_category = None
    m_no_topic.market_metadata = {
        "discover_llm": {
            "schema_version": 1,
            "generated_at": now.isoformat(),
            "topic": "unmapped_topic",
            "audience_scope": "broad",
            "salience_score": 4,
            "entities": [],
            "junk_flags": [],
        }
    }

    # 3. Live / settling soon -> live_or_settling_soon
    _seed_market(
        db_sync,
        market_id=830003,
        name="Maple Ridge snowstorm starts tonight",
        description="Settles within an hour.",
        topic="weather",
        last_updated=now - timedelta(minutes=10),
        resolution_date=now + timedelta(minutes=15),
    )
    db_sync.commit()

    monkeypatch.setattr(bank_mod, "load_owner_card_ratings_rows", lambda *_a, **_kw: {})

    res = await refresh_guess_rodeo_cards_bank(
        db,
        client=None,
        now_utc=now,
        max_new_cards=1,
        max_per_topic=50,
        min_live_cards=1,
        schedule_path=tmp_path / "missing_schedule.json",
        owner_ratings_path=tmp_path / "missing_ratings.json",
    )

    assert res["missing_discover_llm_count"] == 1
    assert res["scan_drops_by_reason"]["missing_discover_llm"] == 1
    assert res["scan_drops_by_reason"]["no_rodeo_topic"] == 1
    assert res["scan_drops_by_reason"]["live_or_settling_soon"] == 1


@pytest.mark.asyncio
async def test_enrich_cu_v2_profiles_filters_fresh_rows_in_sql_and_covers_rodeo_pool(
    monkeypatch,
):
    from app.services import llm

    executed_queries: list[tuple[str, dict]] = []

    class _EmptyMappings:
        def all(self):
            return []

    class _Result:
        def mappings(self):
            return _EmptyMappings()

    class _FakeReadSession:
        async def execute(self, stmt, params=None):
            executed_queries.append((str(stmt), dict(params or {})))
            return _Result()

        async def commit(self):
            return None

        async def rollback(self):
            return None

    @asynccontextmanager
    async def _fake_session_ctx():
        yield _FakeReadSession()

    monkeypatch.setattr(llm, "_get_client", lambda: object())
    monkeypatch.setattr(enrich_markets, "get_task_session", _fake_session_ctx)

    stats = await enrich_markets.enrich_cu_v2_profiles(limit=125)
    assert stats["generated"] == 0
    assert executed_queries, "enrich_cu_v2_profiles should execute candidate query"

    sql_text, params = executed_queries[0]
    # Freshness gate runs in Postgres SQL BEFORE LIMIT :lim so ranks 501..1500 are not starved.
    assert "generated_at')::timestamptz >= :fresh_cutoff" in sql_text
    assert "writer_rev" in sql_text
    assert "LIMIT :rodeo_scan_limit" in sql_text
    assert params["rodeo_scan_limit"] == 1500
    assert params["lim"] == 500


def test_enrich_discover_llm_metadata_excludes_fresh_on_postgres_and_covers_rodeo_pool():
    src = inspect.getsource(enrich_markets.enrich_discover_llm_metadata)
    assert "rodeo_pool_ids_subq" in src
    assert ".limit(1500)" in src
    assert 'dialect", None), "name", "") == "postgresql"' in src
    assert "generated_at')::timestamptz >= :fresh_cutoff" in src
