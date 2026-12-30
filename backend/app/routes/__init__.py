"""API route modules (lazily imported on attribute access; ``main.py`` mounts all routes explicitly)."""

import importlib

__all__ = ["activitykit", "devices", "paired_metrics", "metrickit", "containers", "events", "search", "event_stream", "event_publications", "market_stream", "sports", "health", "futures", "admin", "admin_analytics", "auth", "user", "feed", "feed_prices", "market_moves", "oscars", "oscars_pool", "golf", "hub", "march_madness", "playoffs", "tournaments", "weather", "economics", "politics", "entertainment", "league_futures", "predictions", "teams", "prop_families", "feedback", "calibration", "evals", "evals_ladder", "source_intelligence", "notifications", "challenges", "admin_backfill_linkage", "admin_backfill_odds", "admin_cu_labeling", "admin_judgments", "admin_llm_diagnosis", "admin_source_health", "admin_rate_limit", "admin_speed_switch", "admin_feed_config", "admin_label_pass", "admin_cockpit", "admin_file_issue", "admin_ranking_eval", "admin_trial_manifests", "taste_arena", "unsubscribe", "telemetry", "guess", "guess_quality", "guess_showdown", "probability_radar", "guess_sync", "funnel", "guess_funnel", "guess_first_day", "guess_versions", "guess_crowd", "guess_bots", "guess_ad_openers", "guess_live_pulse"]

_EXPORTED = frozenset(__all__)


def __getattr__(name: str):
    if name in _EXPORTED:
        module = importlib.import_module(f"{__name__}.{name}")
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _EXPORTED)
