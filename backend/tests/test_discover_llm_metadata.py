from datetime import datetime, timedelta, timezone

import pytest

from app.tasks.enrich_markets import (
    DISCOVER_LLM_METADATA_KEY,
    DISCOVER_LLM_SCHEMA_VERSION,
    _discover_llm_feature_tokens,
    _discover_llm_score_adjustment,
    enrich_discover_llm_metadata,
    _get_discover_llm_metadata,
    _json_from_llm_response,
    _metadata_needs_discover_llm_refresh,
    _sanitize_discover_llm_metadata,
)


def test_json_from_llm_response_handles_fenced_json():
    parsed = _json_from_llm_response('```json\n{"topic":"music"}\n```')
    assert parsed == {"topic": "music"}


def test_sanitize_discover_llm_metadata_bounds_and_cleans_values():
    now = datetime(2026, 5, 17, tzinfo=timezone.utc)
    metadata = _sanitize_discover_llm_metadata(
        {
            "topic": "Music Charts!",
            "subtopic": "Spotify Top 10",
            "archetype": "Culture Moment",
            "audience_scope": "very global",
            "salience_score": 9,
            "entities": ["Noah Kahan", "Noah Kahan", "!!!"],
            "junk_flags": ["Local Election"],
            "comparison_axes": ["sports vs music"],
            "why_interesting": "x" * 500,
        },
        now=now,
    )

    assert metadata["schema_version"] == DISCOVER_LLM_SCHEMA_VERSION
    assert metadata["topic"] == "music_charts"
    assert metadata["subtopic"] == "spotify_top_10"
    assert metadata["archetype"] == "culture_moment"
    assert metadata["audience_scope"] == "broad"
    assert metadata["salience_score"] == 5
    assert metadata["entities"] == ["noah kahan"]
    assert metadata["junk_flags"] == ["local election"]
    assert metadata["comparison_axes"] == ["sports vs music"]
    assert len(metadata["why_interesting"]) == 240


def test_discover_llm_score_adjustment_boosts_salient_named_cards():
    adjustment = _discover_llm_score_adjustment(
        {
            "salience_score": 5,
            "audience_scope": "mainstream",
            "entities": ["noah kahan"],
            "junk_flags": [],
        }
    )
    assert adjustment == 8


def test_discover_llm_score_adjustment_penalizes_junk_local_cards():
    adjustment = _discover_llm_score_adjustment(
        {
            "salience_score": 2,
            "audience_scope": "local",
            "entities": [],
            "junk_flags": ["local_election", "thin_liquidity"],
        }
    )
    assert adjustment == -30


def test_discover_llm_score_adjustment_penalizes_specific_junk_flags():
    adjustment = _discover_llm_score_adjustment(
        {
            "salience_score": 3,
            "audience_scope": "mainstream",
            "entities": [],
            "junk_flags": ["minor_soccer", "procedural_politics", "commodity_ladder"],
        }
    )
    assert adjustment == -30


def test_discover_llm_score_adjustment_stronger_for_niche_scope():
    adjustment = _discover_llm_score_adjustment(
        {
            "salience_score": 3,
            "audience_scope": "niche",
            "entities": [],
            "junk_flags": [],
        }
    )
    assert adjustment == -15


def test_discover_llm_feature_tokens_include_entities_and_axes():
    tokens = _discover_llm_feature_tokens(
        {
            "topic": "music",
            "subtopic": "spotify",
            "archetype": "culture_moment",
            "audience_scope": "mainstream",
            "entities": ["Noah Kahan"],
            "comparison_axes": ["sports vs music"],
        }
    )

    assert "llm_topic:music" in tokens
    assert "llm_archetype:culture_moment" in tokens
    assert "llm_entity:noah_kahan" in tokens
    assert "llm_axis:sports_vs_music" in tokens


def test_get_discover_llm_metadata_requires_current_schema():
    current = {
        DISCOVER_LLM_METADATA_KEY: {
            "schema_version": DISCOVER_LLM_SCHEMA_VERSION,
            "topic": "tech",
        }
    }
    stale = {
        DISCOVER_LLM_METADATA_KEY: {
            "schema_version": DISCOVER_LLM_SCHEMA_VERSION - 1,
            "topic": "tech",
        }
    }

    assert _get_discover_llm_metadata(current)["topic"] == "tech"
    assert _get_discover_llm_metadata(stale) is None


def test_cached_discover_llm_metadata_helpers_tolerate_partial_values():
    cached = {
        DISCOVER_LLM_METADATA_KEY: {
            "schema_version": DISCOVER_LLM_SCHEMA_VERSION,
            "topic": None,
            "subtopic": "ai",
            "archetype": "",
            "audience_scope": "mainstream",
            "salience_score": "not-a-number",
            "entities": [None, "OpenAI", ""],
            "junk_flags": [],
            "comparison_axes": ["AI vs markets", 123],
        }
    }

    metadata = _get_discover_llm_metadata(cached)

    assert metadata is not None
    assert _discover_llm_score_adjustment(metadata) == 2
    assert _discover_llm_feature_tokens(metadata) == [
        "llm_subtopic:ai",
        "llm_audience_scope:mainstream",
        "llm_entity:openai",
        "llm_axis:ai_vs_markets",
    ]


def test_metadata_needs_refresh_after_max_age():
    now = datetime(2026, 5, 17, tzinfo=timezone.utc)
    fresh = {
        DISCOVER_LLM_METADATA_KEY: {
            "schema_version": DISCOVER_LLM_SCHEMA_VERSION,
            "generated_at": (now - timedelta(days=3)).isoformat(),
        }
    }
    old = {
        DISCOVER_LLM_METADATA_KEY: {
            "schema_version": DISCOVER_LLM_SCHEMA_VERSION,
            "generated_at": (now - timedelta(days=45)).isoformat(),
        }
    }

    assert not _metadata_needs_discover_llm_refresh(fresh, now=now)
    assert _metadata_needs_discover_llm_refresh(old, now=now)


@pytest.mark.asyncio
async def test_enrich_discover_llm_metadata_skips_without_llm_client(monkeypatch):
    from app.services import llm

    monkeypatch.setattr(llm, "_get_client", lambda: None)

    def fail_if_session_is_opened():
        raise AssertionError("metadata enrichment should not open a DB session without an LLM client")

    monkeypatch.setattr("app.tasks.enrich_markets.get_task_session", fail_if_session_is_opened)

    assert await enrich_discover_llm_metadata(limit=1) == {"skipped": True}


def test_enrich_discover_llm_metadata_uses_scalar_snapshot_not_orm_attrs():
    """#963 regression: the loop must iterate a scalar snapshot (cand_rows), NOT
    live ORM objects. A per-item rollback expires ORM objects (gotcha #6), and a
    subsequent ORM attribute access lazy-loads on the async greenlet path ->
    'greenlet_spawn ... await_only()' which killed the task ~3s in. Guard against
    re-introducing ORM attribute access inside the loop.
    """
    import inspect
    from app.tasks import enrich_markets

    src = inspect.getsource(enrich_markets.enrich_discover_llm_metadata)
    # the loop variable is a dict snapshot
    assert "cand_rows" in src
    assert "for market in cand_rows" in src
    # no live ORM attribute access on the loop var (would lazy-load post-rollback)
    for attr in ("market.market_metadata", "market.name", "market.id", "market.llm_sport_category"):
        assert attr not in src, f"ORM attr access {attr} reintroduces the #963 greenlet bug"


@pytest.mark.asyncio
async def test_enrich_discover_llm_metadata_prioritizes_discover_served_markets(monkeypatch):
    """#14875 guard: a market served on Discover lacking a fresh profile is enriched
    ahead of an unserved high-volume market (and NULL categories are not dropped).
    """
    import json
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from app.services import llm
    from app.tasks import enrich_markets

    served_low_vol = SimpleNamespace(
        id=202,
        market_metadata=None,
        name="Served first-page market",
        llm_sport_category=None,
        category="entertainment",
        source="kalshi",
        volume_24h=1_200,
        resolution_date=None,
        updated_at=datetime(2026, 5, 17, tzinfo=timezone.utc),
        market_tier=2,
        status="open",
    )
    unserved_high_vol = SimpleNamespace(
        id=101,
        market_metadata=None,
        name="Unserved high-volume market",
        llm_sport_category="politics",
        category="politics",
        source="polymarket",
        volume_24h=9_000_000,
        resolution_date=None,
        updated_at=datetime(2026, 5, 17, tzinfo=timezone.utc),
        market_tier=1,
        status="open",
    )
    served_fresh = SimpleNamespace(
        id=303,
        market_metadata={
            DISCOVER_LLM_METADATA_KEY: {
                "schema_version": DISCOVER_LLM_SCHEMA_VERSION,
                "generated_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            }
        },
        name="Already fresh served market",
        llm_sport_category="politics",
        category="politics",
        source="kalshi",
        volume_24h=5_000_000,
        resolution_date=None,
        updated_at=datetime(2026, 5, 17, tzinfo=timezone.utc),
        market_tier=1,
        status="open",
    )

    executed_stmts: list = []
    updated_market_ids: list[int] = []

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return SimpleNamespace(all=lambda: list(self._rows))

        def all(self):
            return list(self._rows)

    class _FakeSession:
        def __init__(self):
            self._select_step = 0

        async def execute(self, stmt):
            sql_text = str(stmt)
            if "ranking_grades" in sql_text:
                return _Result([])
            executed_stmts.append(stmt)
            if sql_text.lstrip().upper().startswith("UPDATE"):
                params = stmt.compile().params
                for k, v in params.items():
                    if k.startswith("id"):
                        updated_market_ids.append(int(v))
                return _Result([])
            self._select_step += 1
            if self._select_step == 1:
                # Served query returns fresh-rank-1 + unprofiled-rank-2 out of score order;
                # enrich_discover_llm_metadata must re-order by _score_futures rank.
                return _Result([served_low_vol, served_fresh])
            if self._select_step == 2:
                # Backlog query has unserved_high_vol first.
                return _Result([unserved_high_vol])
            return _Result([])

        async def commit(self):
            return None

        async def rollback(self):
            return None

    @asynccontextmanager
    async def _fake_session_ctx():
        yield _FakeSession()

    async def _fake_score_futures(_db, _now, **_kwargs):
        return [
            {"type": "futures", "score": 95, "data": {"id": served_fresh.id}},
            {"type": "futures", "score": 90, "data": {"id": served_low_vol.id}},
        ]

    llm_prompts: list[str] = []

    def _fake_complete_chat_detailed(_kind, _client, **kwargs):
        llm_prompts.append(kwargs["messages"][0]["content"])
        return SimpleNamespace(
            model="gpt-test",
            response=SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "topic": "entertainment",
                                    "subtopic": "awards",
                                    "entities": ["Oscars"],
                                    "archetype": "event_tied",
                                    "audience_scope": "broad",
                                    "salience_score": 4,
                                    "junk_flags": [],
                                    "comparison_axes": ["culture"],
                                    "why_interesting": "Major entertainment race.",
                                }
                            )
                        )
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
            ),
        )

    monkeypatch.setattr(llm, "_get_client", lambda: object())
    monkeypatch.setattr(enrich_markets, "get_task_session", _fake_session_ctx)
    monkeypatch.setattr("app.routes.feed._score_futures", _fake_score_futures)
    monkeypatch.setattr(enrich_markets, "complete_chat_detailed", _fake_complete_chat_detailed)

    stats = await enrich_discover_llm_metadata(limit=1)

    assert stats["generated"] == 1
    assert stats["skipped_fresh"] == 1
    assert stats["terminal"] == "complete"
    assert updated_market_ids == [served_low_vol.id]
    assert len(llm_prompts) == 1
    assert served_low_vol.name in llm_prompts[0]
    assert unserved_high_vol.name not in llm_prompts[0]
    served_sql = str(executed_stmts[0])
    assert "llm_sport_category IS NULL" in served_sql
