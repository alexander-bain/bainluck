"""Guard tests for Rodeo scan drop breakdown and discover_llm starvation fixes (#15847)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import inspect
import json
from types import SimpleNamespace

import pytest

from app.models.models import GuessCardRating, GuessRodeoCard
from app.tasks import enrich_markets
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_rodeo_bank import (
    RODEO_MARKET_SCAN_LIMIT,
    refresh_guess_rodeo_cards_bank,
)
from tests.test_guess_rodeo_proposer_14919 import _make_session, _seed_market


@pytest.mark.asyncio
async def test_refresh_guess_rodeo_cards_bank_records_scan_drops_by_reason(
    monkeypatch, tmp_path
):
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    db, db_sync = _make_session()
    GuessCardRating.__table__.create(db_sync.get_bind(), checkfirst=True)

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
            # Compile with real bound params so accidental `:0` regex tokens fail locally too.
            compiled = stmt.compile()
            assert set(compiled.params).issubset(set(params or {})), (
                f"Missing SQL bind params: {set(compiled.params) - set(params or {})}"
            )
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
    assert params["rodeo_scan_limit"] == RODEO_MARKET_SCAN_LIMIT == 1500
    assert params["lim"] == 500


def test_enrich_discover_llm_metadata_excludes_fresh_on_postgres_and_covers_rodeo_pool():
    src = inspect.getsource(enrich_markets.enrich_discover_llm_metadata)
    assert "rodeo_pool_ids_subq" in src
    assert ".limit(RODEO_MARKET_SCAN_LIMIT)" in src
    assert 'dialect", None), "name", "") == "postgresql"' in src
    assert "generated_at')::timestamptz >= :fresh_cutoff" in src


@pytest.mark.asyncio
async def test_refresh_guess_rodeo_cards_bank_take_back_clears_feedback_drop_counter(
    monkeypatch, tmp_path
):
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    db, db_sync = _make_session()
    GuessCardRating.__table__.create(db_sync.get_bind(), checkfirst=True)

    # Historical card that triggers the (Sports, curling/niche_prop) feedback skip bucket.
    db_sync.add_all(
        [
            GuessRodeoCard(
                id=901,
                market_id=830101,
                outcome_id=8301011,
                prompt="Mapleton Seed wins title",
                sub="Concludes in March 2025.",
                topic="Sports",
                tags={
                    "source": "machine",
                    "archetype": "niche_prop",
                    "subtopic": "curling",
                    "proposer_version": 1,
                    "rejected_faults": ["bad"],
                },
                active=False,
                version=1,
                created_at=now,
                updated_at=now,
            ),
            GuessCardRating(
                day_pt=date(2025, 1, 14),
                card_id="srv-901",
                card_up=0,
                card_down=4,
                down_not_interesting=4,
            ),
        ]
    )

    m_fb = _seed_market(
        db_sync,
        market_id=830102,
        name="Mapleton Club wins winter curling cup",
        description="Official winter curling championship.",
        topic="curling",
        last_updated=now - timedelta(minutes=10),
        resolution_date=datetime(2025, 2, 15, 12, 0, tzinfo=timezone.utc),
    )
    m_fb.llm_sport_category = "hockey"
    m_fb.market_metadata = {
        "discover_llm": {
            "schema_version": 1,
            "generated_at": now.isoformat(),
            "topic": "sports",
            "subtopic": "curling",
            "archetype": "niche_prop",
            "audience_scope": "broad",
            "salience_score": 4,
            "entities": [],
            "junk_flags": [],
        }
    }
    db_sync.commit()

    monkeypatch.setattr(bank_mod, "load_owner_card_ratings_rows", lambda *_a, **_kw: {})
    monkeypatch.setattr(
        bank_mod,
        "complete_chat_detailed",
        lambda *_a, **_kw: SimpleNamespace(
            response=SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "prompt": "Mapleton Club wins the curling cup",
                                    "sub": "Settles on February 15, 2025.",
                                    "sub_sources": [{"sentence": 1, "input": "resolution_date"}],
                                }
                            )
                        )
                    )
                ]
            )
        ),
    )

    # Sports has 0 kept cards and min_per_topic=1, so the 1 passed-over candidate is taken back.
    res = await refresh_guess_rodeo_cards_bank(
        db,
        client=object(),
        now_utc=now,
        max_new_cards=4,
        max_per_topic=50,
        min_per_topic=1,
        min_live_cards=1,
        schedule_path=tmp_path / "missing_schedule.json",
        owner_ratings_path=tmp_path / "missing_ratings.json",
    )

    assert res["feedback_taken_back_by_topic"]["Sports"] == 1
    assert res["feedback_passed_over_count"] == 0
    assert res["scan_drops_by_reason"].get("feedback_passed_over", 0) == res["feedback_passed_over_count"] == 0
