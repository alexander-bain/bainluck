"""API route modules."""
from app.routes import containers, events, event_stream, event_publications, market_stream, sports, health, futures, admin, admin_analytics, admin_backfill_linkage, admin_backfill_odds, admin_cu_labeling, admin_judgments, admin_llm_diagnosis, admin_source_health, admin_rate_limit, admin_speed_switch, admin_feed_config, admin_label_pass, admin_cockpit, admin_file_issue, admin_ranking_eval, auth, user, feed, feed_prices, market_moves, oscars, oscars_pool, golf, event, hub, march_madness, playoffs, tournaments, weather, economics, politics, entertainment, league_futures, predictions, teams, prop_families, feedback, calibration, source_intelligence, notifications, challenges, unsubscribe, telemetry, guess, guess_quality, funnel

from app.routes import activitykit
from app.routes import devices
from app.routes import paired_metrics
from app.routes import metrickit

__all__ = ["activitykit", "devices", "paired_metrics", "metrickit", "containers", "events", "event_stream", "event_publications", "market_stream", "sports", "health", "futures", "admin", "admin_analytics", "auth", "user", "feed", "feed_prices", "market_moves", "oscars", "oscars_pool", "golf", "hub", "march_madness", "playoffs", "tournaments", "weather", "economics", "politics", "entertainment", "league_futures", "predictions", "teams", "prop_families", "feedback", "calibration", "source_intelligence", "notifications", "challenges", "admin_backfill_linkage", "admin_backfill_odds", "admin_cu_labeling", "admin_judgments", "admin_llm_diagnosis", "admin_source_health", "admin_rate_limit", "admin_speed_switch", "admin_feed_config", "admin_label_pass", "admin_cockpit", "admin_file_issue", "admin_ranking_eval", "unsubscribe", "telemetry", "guess", "guess_quality", "funnel"]
