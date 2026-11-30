"""Smoke tests — verify the app boots without import errors.

These catch the #1 class of production crashes: broken imports in
route files, missing modules, or syntax errors that prevent uvicorn
from starting. Run before every push.
"""


def test_app_imports():
    """The FastAPI app loads and has routes registered."""
    from app.main import app
    assert len(app.routes) > 100, f"Expected >100 routes, got {len(app.routes)}"


def test_all_route_modules_import():
    """Every route module listed in main.py can be imported."""
    from app.routes import (
        events, sports, health, futures, admin, auth, user, feed,
        market_moves, oscars, oscars_pool, golf, march_madness,
        playoffs, weather, economics, league_futures, predictions,
        og_image,
    )


def test_key_task_modules_import():
    """Key task modules load without errors."""
    import app.tasks.espn_sync
    import app.tasks.odds_polling
    import app.tasks.polymarket
    import app.tasks.prediction_market_matching


def test_key_util_modules_import():
    """Key utility modules load without errors."""
    from app.utils.futures_highlights import compute_futures_highlight
    from app.utils.feed_scoring import compute_base_score
    from app.utils.aggregation import compute_aggregate_probability


def test_lifespan_startup_never_waits_on_hanging_or_broken_redis(monkeypatch):
    """Startup warm-up of open_fk_index never blocks lifespan or fails on Redis errors."""
    import asyncio
    import time
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    import app.main as main_mod
    import app.routes.events as events_mod
    import app.services.onboarding_team_aliases as alias_mod
    import app.utils.request_cache as rc_mod
    import app.utils.team_futures_shared_cache as sc_mod

    async def _noop(*args, **kwargs):
        return None

    started_event = asyncio.Event()

    async def _hanging_warm(_engine):
        started_event.set()
        await asyncio.Event().wait()
        return "ok"

    orig_warm = sc_mod.warm_open_fk_index_l1
    monkeypatch.setattr(main_mod, "init_db", _noop)
    monkeypatch.setattr(rc_mod, "get_shared_async_redis", _noop)
    monkeypatch.setattr(rc_mod, "close_shared_async_redis", _noop)
    monkeypatch.setattr(events_mod, "startup_cache_warm_enabled", lambda: False)
    monkeypatch.setattr(alias_mod, "refresh_onboarding_venue_aliases", _noop)
    monkeypatch.setattr(sc_mod, "warm_open_fk_index_l1", _hanging_warm)

    async def _run():
        t0 = time.perf_counter()
        async with main_mod.lifespan(main_mod.app):
            elapsed = time.perf_counter() - t0
            assert elapsed < 0.5
            await asyncio.wait_for(started_event.wait(), timeout=1.0)

    asyncio.run(_run())

    async def _failing_get():
        raise ConnectionError("redis unreachable")

    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(sc_mod, "warm_open_fk_index_l1", orig_warm)
    monkeypatch.setattr(rc_mod, "get_shared_async_redis", _failing_get)
    sc_mod.clear_team_futures_shared_cache()
    res = asyncio.run(sc_mod.warm_open_fk_index_l1(SimpleNamespace(sync_engine=object())))
    assert res == "miss"
