"""Plain-English names for the machinery the owner sees on ``/admin``.

The health tiles used to print raw labels: ``poll_kalshi ×5``,
``calibration_publish_age``, ``winner_field_coherence``. The one person who reads that
page needs to know what stopped, not what the function is called.

Every phrase reads after "has failed 5 times in a row", so each one names the work
("Reading Kalshi prices"). A label that is not listed still comes out as words, never as
the raw label, so a new job needs no entry here to be readable.

Pure: no database, no Redis, no app imports.
"""

from __future__ import annotations

JOB_WORDS: dict[str, str] = {
    # Prices and scores: what a reader notices first.
    "poll_odds": "Reading sportsbook prices",
    "poll_futures": "Reading sportsbook futures prices",
    "poll_kalshi": "Reading Kalshi prices",
    "poll_polymarket": "Reading Polymarket prices",
    "poll_datagolf": "Reading golf chances",
    "poll_mlb_pregame": "Reading baseball chances before games",
    "prediction_market_live": "Updating live prices during games",
    "prediction_market_match": "Linking markets to their games",
    "venue_poll_30s": "Reading the busiest markets every 30 seconds",
    "venue_poll_tail": "Reading the quieter markets",
    "shown_futures_refresh": "Updating the futures prices people are looking at",
    "futures_price_refresh": "Updating futures prices",
    "tournament_price_refresh": "Updating tournament prices",
    "refresh_open_futures_outcomes": "Updating open futures markets",
    "refresh_linked_game_books": "Updating prices on linked games",
    "refresh_linked_polymarket_books": "Updating Polymarket prices on linked games",
    "espn_sync": "Reading ESPN scores",
    "mlb_sync": "Reading baseball scores",
    "statpal_livescores": "Reading live scores",
    "statpal_schedules": "Reading game schedules",
    "statpal_injuries": "Reading injury reports",
    "statpal_standings": "Reading standings",
    "sync_espn_standings_records": "Updating team records",
    "tennis_espn_sync": "Reading tennis results",
    "datagolf_live": "Reading live golf chances",
    "datagolf_inplay": "Reading live golf chances during rounds",
    "golf_leaderboard_snapshot": "Saving the golf leaderboard",
    "discover_events": "Finding new games",
    "transition_statuses": "Marking games as live or finished",
    "suspend_venue_ended_events": "Closing games that have ended",
    # Results and grading.
    "resolve_winners": "Recording who won",
    "backfill_winners": "Filling in missing winners",
    "kalshi_settled": "Reading Kalshi results",
    "kalshi_settled_feed": "Reading the Kalshi results feed",
    "kalshi_recent_finals": "Reading recent Kalshi results",
    "kalshi_fresh_grades": "Grading new Kalshi results",
    "polymarket_resolved_sync": "Reading Polymarket results",
    "polymarket_winners": "Recording Polymarket winners",
    "settlement_sweep": "Checking for finished markets still shown as open",
    "precompute_calibration_main": "Rebuilding the calibration page",
    "calibration_prices": "Filling in calibration prices",
    "compute_time_horizon_calibration": "Measuring how accurate we were days ahead",
    "bookmaker_calibration": "Measuring how accurate each source was",
    "compute_fair_fight_comparison": "Comparing the sources on the same games",
    "prewarm_calibration_examples": "Getting calibration examples ready",
    "calibration_published_twin": "Saving a copy of the calibration page",
    # Discover.
    "enrich_cu_v2": "Working out what each market is about",
    "enrich_taxonomy_llm": "Sorting markets into topics",
    "enrich_discover_llm": "Choosing markets for Discover",
    "enrich_hooks": "Writing the line under each market",
    "enrich_images": "Finding pictures for markets",
    "enrich_tmdb": "Finding film and TV pictures",
    "enrich_snippet_angles": "Writing short explanations",
    "backfill_image_dims": "Measuring pictures",
    "discover_candidate_snapshot": "Saving Discover's list of candidates",
    "precompute_discover_candidate_base": "Getting Discover's candidates ready",
    "discover_comparisons": "Finding pairs of markets to compare",
    "discover_llm_eval": "Scoring Discover's cards",
    "discover_label_eval_snapshot": "Scoring Discover against your grades",
    "discover_gt_diagnostics": "Checking Discover against known good cards",
    "ground_truth_health": "Checking the list of known good cards",
    "external_curator_gt_import": "Reading outside editors' picks",
    "discover_fun_scout": "Looking for fun markets",
    "discover_fun_scout_watchdog": "Checking that the fun market search ran",
    "precompute_interestingness": "Scoring how interesting each market is",
    "update_max_movement": "Measuring which markets moved most",
    "ranking_slate_snapshot": "Saving the day's Discover order",
    "recategorize_other": "Sorting markets that had no topic",
    "both_winner_guess_flip": "Fixing markets that showed two winners",
    "impossible_both_sides_null": "Removing impossible pairs of prices",
    "poly_under_signflip": "Fixing Polymarket prices read the wrong way round",
    "refresh_event_concept": "Updating event groups",
    "warm_event_concepts": "Getting event groups ready",
    "assemble_containers": "Building Collections",
    "propose_uncovered_containers": "Suggesting new Collections",
    "assemble_theme_collections": "Building themed Collections",
    "rebuild_theme_snapshot": "Saving themed Collections",
    "warm_container_hubs": "Getting Collections pages ready",
    "awards_occasions": "Reading awards shows",
    "refresh_hub": "Updating hub pages",
    "refresh_league": "Updating league pages",
    "refresh_playoff_grid": "Updating the playoff grids",
    "mm_bracket_sync": "Updating the March Madness bracket",
    "score_fun_night": "Picking the most fun games tonight",
    # The games.
    "guess_daily_maintenance": "Looking after the Daily",
    "write_guess_daily_cards": "Writing the Daily's cards",
    "precheck_tomorrow_guess_daily": "Checking tomorrow's Daily",
    "refresh_guess_rodeo_cards": "Updating the Rodeo's cards",
    "refresh_guess_bet_check_yes_pct": "Updating the numbers behind the games",
    "play_guess_bots": "Playing the house players' turns",
    "compute_guess_return_forecast": "Forecasting who comes back to the Daily",
    "grade_guess_return_forecast": "Grading the forecast of who comes back",
    # Messages to people.
    "morning_digest": "Sending the morning email",
    "feature_request_digest": "Sending the list of ideas people sent in",
    "big_move_alerts": "Sending big-move alerts",
    "daily_challenge_push": "Sending the old daily challenge alert",
    "deliver_activitykit_starts": "Starting scores on the Lock Screen",
    "refresh_onboarding_team_membership": "Updating the teams new people can follow",
    "retry_provider_account_deletions": "Finishing account deletions",
    # Search.
    "rebuild_typeahead_index": "Rebuilding search",
    "warm_typeahead": "Getting search suggestions ready",
    "warm_typeahead_gold_set": "Getting the search test ready",
    "warm_search_head": "Getting common searches ready",
    "flush_search_gin_pending_lists": "Keeping search fast",
    "flush_events_gin_pending_lists": "Keeping game search fast",
    "enforce_search_log_retention": "Deleting old search records",
    # Charts and history.
    "collapse_snapshots": "Shrinking old price history",
    "turbo_collapse_odds": "Shrinking old game price history",
    "turbo_collapse_futures": "Shrinking old futures price history",
    "event_chart_backfill": "Filling in game charts",
    "futures_chart_series": "Building futures charts",
    "maintain_futures_chart_cache": "Keeping futures charts ready",
    "fill_futures_chart_cache_scope": "Filling in futures charts",
    "materialize_finished_event_charts": "Saving finished games' charts",
    "thin_event_charts": "Finding games with thin charts",
    "thirty_day_chart_drain": "Filling in 30-day charts",
    "venue_history_backfill": "Filling gaps in price history",
    "kalshi_history": "Reading older Kalshi prices",
    "kalshi_candlestick": "Reading Kalshi price history",
    "kalshi_trades": "Reading Kalshi trades",
    "kalshi_volume": "Reading how busy Kalshi markets are",
    "polymarket_history": "Reading older Polymarket prices",
    "backfill_combat_wps": "Filling in fight charts",
    "backfill_box_scores": "Filling in box scores",
    "espn_win_prob_backfill": "Filling in ESPN's win chances",
    "game_moments": "Finding each game's big moments",
    # Checks that watch the rest.
    "freshness_watchdog": "Checking that prices are recent",
    "data_quality_watchdog": "Checking the data for mistakes",
    "check_data_quality": "Checking how markets are sorted",
    "check_snapshot_sparsity": "Checking for gaps in price history",
    "flow_sentinel": "Testing the main pages",
    "grid_sentinel": "Checking the playoff grids",
    "board_sentinel": "Checking the league boards",
    "schedule_sentinel": "Checking for missing games",
    "grouping_sentinel": "Checking grouped cards",
    "calibration_sentinel": "Checking the calibration page",
    "settled_concept_sentinel": "Checking finished event groups",
    "sentry_snapshot": "Saving the error count",
    "check_strongest_model_updates": "Looking for newer AI models",
    "coverage_metrics": "Counting how many games have prices",
    "aggregation_quality": "Checking how well prices are blended",
    "precompute_admin_audit_all": "Getting this page's grid check ready",
    "precompute_admin_link_rate": "Getting this page's link count ready",
    "precompute_admin_matured_linkage": "Getting this page's link check ready",
}

CHECK_WORDS: dict[str, str] = {
    "kalshi_freshness": "Kalshi prices have stopped updating",
    "kalshi_ingestion": "New Kalshi markets have stopped arriving",
    "polymarket_freshness": "Polymarket prices have stopped updating",
    "odds_api_freshness": "Sportsbook prices have stopped updating",
    "kalshi_winner_coverage": "Finished Kalshi markets are missing their winners",
    "polymarket_winner_coverage": "Finished Polymarket markets are missing their winners",
    "espn_freshness": "ESPN scores have stopped updating",
    "statpal_freshness": "Live scores have stopped updating",
    "score_snapshot_freshness": "Saved scores have stopped updating",
    "datagolf_freshness": "Golf chances have stopped updating",
    "mlb_win_prob_freshness": "Baseball win chances have stopped updating",
    "odds_api_sparsity": "Sportsbook prices are arriving with gaps",
    "espn_capture_gap": "Some games are missing ESPN's win chances",
    "calibration_publish_age": "The calibration page has not been rebuilt for two days",
    "watchdog_self_error": "The data check could not finish",
}

FLOW_WORDS: dict[str, str] = {
    "search_gold_set": "Search is missing results it should find",
    "search_gold_top1": "Search is not putting the right result first",
    "search_gold_dropdown": "Search suggestions are missing results they should show",
    "search_gold_family": "Search is not grouping related results",
    "duplicate_events": "The same game is showing twice",
    "event_completeness": "Some game pages are missing parts",
    "sports_feed_events": "Games are missing from Sports",
    "discover_first_page": "Discover's first page has a problem",
    "resolved_state": "Finished markets are not showing their result",
    "chart_density": "Some charts have too few points",
    "category_discover": "A topic page has a problem",
    "participation_family": "Some grouped markets are split apart",
    "matured_linkage": "Upcoming games are missing a linked market",
    "unlinked_held": "Markets are waiting to be linked to a game",
    "season_aggregate_linkage": "Season markets are not linked to their team",
    "frozen_final_scores": "A final score has stopped short",
    "espn_id_linkage_drift": "Some games point at the wrong ESPN game",
    "winner_field_coherence": "Some winner markets do not add up",
    "team_identity_dupes": "The same team is stored twice",
}


def _spaced(label: str) -> str:
    """Words from a label nobody has named yet: no underscores, no colons."""
    return " ".join(str(label or "").replace("_", " ").replace(":", " ").split())


def job_words(label: str) -> str:
    """What a background job does, as a phrase that can start a sentence."""
    label = str(label or "")
    if label in JOB_WORDS:
        return JOB_WORDS[label]
    # `collapse_snapshots:odds_snapshots` and friends: the part before the colon names it.
    head = label.split(":", 1)[0]
    if head in JOB_WORDS:
        return JOB_WORDS[head]
    if head.startswith("category_section_"):
        return f"Updating the {_spaced(head[len('category_section_'):])} page"
    if head.startswith("stamp_") and head.endswith("_statpal_fixtures"):
        return "Matching games to their live scores"
    if head.endswith("_sweep"):
        return "Clearing out duplicate games"
    words = _spaced(label)
    return f"A background job ({words})" if words else "A background job"


def check_words(name: str) -> str:
    """What a failing data check means."""
    return CHECK_WORDS.get(str(name or "")) or f"A data check failed ({_spaced(name)})"


def flow_words(name: str) -> str:
    """What a failing page test means."""
    return FLOW_WORDS.get(str(name or "")) or f"A page test failed ({_spaced(name)})"


def times_in_a_row(count: int | None) -> str:
    """``5`` becomes "has failed 5 times in a row"; an unknown count says less."""
    if not count or count < 1:
        return "has failed"
    return "has failed once" if count == 1 else f"has failed {count} times in a row"


def _whole(value: object) -> int:
    try:
        return max(0, int(value))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 0


def unread(job: dict) -> bool:
    """True when this job's record could not be read, so nothing is known about it."""
    return job.get("status") == "error"


def _last_run(job: dict) -> str | None:
    """How the latest finished run ended: ``good``, ``failed``, ``partial`` or ``unknown``.

    The counts can't say. Each lives for a day from its own first run, so a cut-off run from
    yesterday is still counted while the run after it failed."""
    verdict = job.get("last_verdict")
    if verdict:
        return {
            "partial": "partial",
            "unknown": "unknown",
            "failed": "failed",
            "thrown": "failed",
        }.get(verdict, "good")
    ended = {
        "good": job.get("last_success_at"),
        "failed": job.get("last_failure_at"),
        "partial": job.get("last_incomplete_at"),
    }
    known = {how: at for how, at in ended.items() if at}
    return max(known, key=lambda how: str(known[how])) if known else None


def trouble_words(job: dict) -> str:
    """Why a ``get_task_metrics`` row is not healthy, to follow ``job_words``.

    It tells of the latest run, whatever came before it. Only a job that failed is said to
    fail: ``degraded`` also covers runs that were cut off or did part of their work.

    ==============================  ==================================================
    the record                      the words
    ==============================  ==================================================
    started, and nothing ended      started N times in the last day and never finished
    failed last, 2 or more          has failed N times in a row (or "since its last good
                                    run", when a run in between was cut off)
    failed last, once               has failed once
    cut off last                    stopped before it was done last time, or N times in
                                    the last day, and "after failing N times"
    no proof of work last           ran last time without showing that its work was done
    good last, and still flagged    stopped before it was done N times in the last day
    ==============================  ==================================================
    """
    failed = _whole(job.get("consecutive_failures"))
    cut_off = _whole(job.get("incompletes_24h"))
    ended = _whole(job.get("successes_24h")) + _whole(job.get("failures_24h")) + cut_off
    started = _whole(job.get("starts_24h"))
    last = _last_run(job)
    if job.get("health") == "critical" and started and not ended:
        return (
            "started once in the last day and never finished"
            if started == 1
            else f"started {started} times in the last day and never finished"
        )
    if last is None:  # a record with counts and nothing else
        last = "failed" if failed else "partial" if cut_off else None
    if last == "failed":
        between = str(job.get("last_incomplete_at") or "") > str(
            job.get("last_success_at") or ""
        )
        if failed > 1 and between:
            return f"has failed {failed} times since its last good run"
        return times_in_a_row(failed)
    after = f", after failing {failed} times" if failed > 1 else ""
    if last == "unknown":
        return f"ran last time without showing that its work was done{after}"
    if last == "partial" or cut_off:
        often = f"{cut_off} times in the last day" if cut_off > 1 else "last time"
        if last == "good" and cut_off == 1:
            often = "once in the last day"
        return f"stopped before it was done {often}{after}"
    return "keeps failing" if job.get("health") == "critical" else "needs a look"


def unread_words(jobs: list[dict]) -> str | None:
    """How many job records could not be read, as a sentence. None when all were."""
    missing = [job for job in jobs if unread(job)]
    if not missing:
        return None
    if any(not job.get("task") for job in missing):  # the list of jobs itself
        return "The job records could not be read."
    if len(missing) == 1:
        return f"The record for one job could not be read ({job_words(missing[0]['task'])})."
    return f"The records for {len(missing)} jobs could not be read."
