"""Automated snapshot sparsity detection and historical backfill.

Runs daily. Finds completed events from the last 48 hours with fewer
than the expected number of snapshots and triggers historical API
backfills to fill the gaps.
"""

import logging
from datetime import datetime, timezone, timedelta

from sqlalchemy import text

from app.tasks.base import get_task_session, run_async

logger = logging.getLogger(__name__)


def _is_numeric_price(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _extract_h2h_home_away(
    outcomes: list[dict],
    home_team: str | None,
    away_team: str | None,
    *,
    fuzzy: bool = False,
) -> tuple[int | float | None, int | float | None, float | None, float | None]:
    """Return ``(home_moneyline, away_moneyline, home_prob, away_prob)`` matched by team name (#16503).

    Exact case-insensitive stripped matches always run before optional fuzzy matching,
    so teams sharing opening words are never swapped. De-vigs over the FULL outcome
    board via ``h2h_pair_on_the_full_board`` so three-way draws retain their mass.
    """
    from app.utils.odds_math import h2h_pair_on_the_full_board

    home_key = (home_team or "").strip().casefold()
    away_key = (away_team or "").strip().casefold()
    home_idx: int | None = None
    away_idx: int | None = None

    # Pass 1: exact full-name match (case-insensitive, stripped).
    for i, o in enumerate(outcomes):
        name_key = (o.get("name") or "").strip().casefold()
        if not name_key:
            continue
        if home_idx is None and home_key and name_key == home_key:
            home_idx = i
        elif away_idx is None and away_key and name_key == away_key:
            away_idx = i

    # Pass 2: fuzzy fallback ONLY for unmatched sides, and only when unambiguous.
    if fuzzy and (home_idx is None or away_idx is None):
        from app.utils.name_normalization import names_match

        for i, o in enumerate(outcomes):
            if i == home_idx or i == away_idx:
                continue
            name = o.get("name") or ""
            if not name:
                continue
            matches_home = bool(home_team) and names_match(home_team, name)
            matches_away = bool(away_team) and names_match(away_team, name)
            if matches_home and not matches_away and home_idx is None:
                home_idx = i
            elif matches_away and not matches_home and away_idx is None:
                away_idx = i

    home_odds = outcomes[home_idx].get("price") if home_idx is not None else None
    away_odds = outcomes[away_idx].get("price") if away_idx is not None else None
    other_odds = [
        o.get("price")
        for i, o in enumerate(outcomes)
        if i != home_idx and i != away_idx and _is_numeric_price(o.get("price"))
    ]

    home_prob = away_prob = None
    if _is_numeric_price(home_odds) and _is_numeric_price(away_odds):
        pair = h2h_pair_on_the_full_board(home_odds, away_odds, other_odds)
        if pair is not None:
            home_prob, away_prob = pair
    return home_odds, away_odds, home_prob, away_prob

TIER1_SPORTS = {
    "basketball_nba", "icehockey_nhl", "baseball_mlb",
    "americanfootball_nfl", "basketball_ncaab",
}
TIER2_SPORTS = {
    "basketball_wnba", "soccer_epl", "soccer_usa_mls",
    "soccer_uefa_champs_league", "mma_mixed_martial_arts",
}

SNAPSHOT_THRESHOLD = 20
MAX_BACKFILL_PER_RUN = 10


async def _check_and_backfill():
    """Find sparse events and backfill from historical API."""
    from app.services.odds_api import OddsAPIService
    from app.models.models import OddsSnapshot
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from app.tasks.redis_state import get_redis_client

    all_sports = TIER1_SPORTS | TIER2_SPORTS
    sports_filter = ", ".join(f"'{s}'" for s in all_sports)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=48)

    async with get_task_session() as session:
        q = await session.execute(text(f"""
            SELECT
                e.id,
                s.key AS sport_key,
                e.home_team_name,
                e.away_team_name,
                e.commence_time,
                e.external_id,
                COUNT(os.id) AS snapshot_count
            FROM events e
            JOIN sports s ON e.sport_id = s.id
            LEFT JOIN odds_snapshots os ON os.event_id = e.id
            WHERE e.status IN ('completed', 'closed')
              AND e.commence_time >= :cutoff
              AND e.external_id IS NOT NULL
              AND s.key IN ({sports_filter})
            GROUP BY e.id, s.key, e.home_team_name, e.away_team_name, e.commence_time, e.external_id
            HAVING COUNT(os.id) < :threshold
            ORDER BY e.commence_time
            LIMIT :max_events
        """), {
            "cutoff": cutoff,
            "threshold": SNAPSHOT_THRESHOLD,
            "max_events": MAX_BACKFILL_PER_RUN,
        })

        sparse_events = q.all()

        if not sparse_events:
            logger.info("snapshot_sparsity: no sparse events in last 48h")
            return {"sparse_events": 0, "backfilled": 0}

        logger.warning(
            "snapshot_sparsity: found %d sparse events in last 48h, backfilling",
            len(sparse_events),
        )

        # Record alert in Redis for admin dashboard
        r = get_redis_client()
        if r:
            r.set(
                "bainluck:sparsity_alert",
                f"{len(sparse_events)} sparse events detected at {now.isoformat()}",
                ex=86400,
            )

        service = OddsAPIService()
        total_backfilled = 0
        try:
            for event in sparse_events:
                event_id = event.id
                sport_key = event.sport_key
                external_id = event.external_id
                commence_time = event.commence_time

                if commence_time.tzinfo is None:
                    commence_time = commence_time.replace(tzinfo=timezone.utc)

                game_duration_hours = 4.0
                start = commence_time - timedelta(hours=1)
                end = commence_time + timedelta(hours=game_duration_hours)

                snapshots_added = 0
                current = start

                while current <= end:
                    date_param = current.strftime("%Y-%m-%dT%H:%M:%SZ")
                    try:
                        url = f"{service.BASE_URL}/historical/sports/{sport_key}/odds"
                        response = await service.client.get(url, params={
                            "apiKey": service.api_key,
                            "regions": "us",
                            "markets": "h2h",
                            "oddsFormat": "american",
                            "date": date_param,
                        })
                        service._capture_quota(response)

                        if response.status_code != 200:
                            current += timedelta(minutes=5)
                            continue

                        data = response.json()
                        for ev in data.get("data", []):
                            if ev.get("id") != external_id:
                                continue

                            for bm in ev.get("bookmakers", []):
                                for mkt in bm.get("markets", []):
                                    if mkt["key"] != "h2h":
                                        continue

                                    outcomes = mkt.get("outcomes", [])
                                    if len(outcomes) < 2:
                                        continue

                                    home_odds, away_odds, home_prob, away_prob = (
                                        _extract_h2h_home_away(
                                            outcomes,
                                            event.home_team_name,
                                            event.away_team_name,
                                            fuzzy=True,
                                        )
                                    )
                                    if home_odds is None and away_odds is None:
                                        continue

                                    ts = data.get("timestamp", date_param)
                                    captured_at = datetime.fromisoformat(ts.replace("Z", "+00:00"))

                                    stmt = pg_insert(OddsSnapshot).values(
                                        event_id=event_id,
                                        bookmaker=bm["key"],
                                        home_moneyline=home_odds,
                                        away_moneyline=away_odds,
                                        home_win_probability=home_prob,
                                        away_win_probability=away_prob,
                                        captured_at=captured_at,
                                    ).on_conflict_do_nothing()
                                    await session.execute(stmt)
                                    snapshots_added += 1

                        next_ts = data.get("next_timestamp")
                        if next_ts:
                            current = datetime.fromisoformat(next_ts.replace("Z", "+00:00"))
                        else:
                            current += timedelta(minutes=5)

                    except Exception as e:
                        logger.warning("Backfill error for event %d at %s: %s", event_id, date_param, e)
                        current += timedelta(minutes=5)

                if snapshots_added > 0:
                    from app.services.finished_event_history import invalidate_finished_event_history

                    await invalidate_finished_event_history(session, [event_id])
                await session.commit()
                total_backfilled += snapshots_added
                logger.info(
                    "Backfilled %d snapshots for %s %s @ %s (event %d, was %d)",
                    snapshots_added, event.away_team_name, event.home_team_name,
                    str(commence_time)[:16], event_id, event.snapshot_count,
                )
        finally:
            await service.close()

        return {
            "sparse_events": len(sparse_events),
            "backfilled": total_backfilled,
            "quota_remaining": service.last_requests_remaining,
        }


def check_and_backfill_sparse_snapshots():
    """Celery task entry point."""
    return run_async(_check_and_backfill())


async def _backfill_historical_for_sport(sport: str, days_back: int = 30, max_events: int = 500):
    """Backfill sparse events from The Odds API historical endpoint."""
    from datetime import datetime, timezone, timedelta
    from sqlalchemy import text
    from app.services.odds_api import OddsAPIService
    from app.models.models import OddsSnapshot
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)

    async with get_task_session() as session:
        sparse_q = await session.execute(text("""
            SELECT
                e.id, e.home_team_name, e.away_team_name, e.commence_time,
                e.external_id, e.status,
                COUNT(os.id) AS snap_count
            FROM events e
            JOIN sports s ON e.sport_id = s.id
            LEFT JOIN odds_snapshots os ON os.event_id = e.id
            WHERE e.commence_time >= :cutoff
              AND s.key = :sport
              AND e.external_id IS NOT NULL
              AND e.status IN ('completed', 'closed', 'live', 'scheduled')
            GROUP BY e.id, e.home_team_name, e.away_team_name, e.commence_time, e.external_id, e.status
            HAVING COUNT(os.id) < 20
            ORDER BY COUNT(os.id) ASC
            LIMIT :max_events
        """), {"cutoff": cutoff, "sport": sport, "max_events": max_events})

        sparse_events = sparse_q.all()
        logger.info("backfill_historical: %d sparse %s events to backfill", len(sparse_events), sport)

        if not sparse_events:
            return {"sport": sport, "events_processed": 0, "total_new_snapshots": 0}

        service = OddsAPIService()
        results = []
        total_snapshots = 0
        try:
            for event in sparse_events:
                commence = event.commence_time
                if commence.tzinfo is None:
                    commence = commence.replace(tzinfo=timezone.utc)

                start = commence - timedelta(hours=1)
                end = commence + timedelta(hours=4)
                current = start
                event_snapshots = 0

                while current <= end:
                    date_param = current.strftime("%Y-%m-%dT%H:%M:%SZ")
                    try:
                        url = f"{service.BASE_URL}/historical/sports/{sport}/odds"
                        response = await service.client.get(url, params={
                            "apiKey": service.api_key,
                            "regions": "us",
                            "markets": "h2h",
                            "oddsFormat": "american",
                            "date": date_param,
                        })
                        service._capture_quota(response)

                        if response.status_code != 200:
                            current += timedelta(minutes=10)
                            continue

                        data = response.json()

                        for ev_data in data.get("data", []):
                            if ev_data.get("id") != event.external_id:
                                continue

                            for bm in ev_data.get("bookmakers", []):
                                for mkt in bm.get("markets", []):
                                    if mkt["key"] != "h2h":
                                        continue
                                    outcomes = mkt.get("outcomes", [])
                                    if len(outcomes) < 2:
                                        continue

                                    home_odds, away_odds, home_prob, away_prob = (
                                        _extract_h2h_home_away(
                                            outcomes,
                                            event.home_team_name,
                                            event.away_team_name,
                                            fuzzy=True,
                                        )
                                    )
                                    if home_odds is None and away_odds is None:
                                        continue

                                    ts = data.get("timestamp", date_param)
                                    captured_at = datetime.fromisoformat(ts.replace("Z", "+00:00"))

                                    stmt = pg_insert(OddsSnapshot).values(
                                        event_id=event.id,
                                        bookmaker=bm["key"],
                                        home_moneyline=home_odds,
                                        away_moneyline=away_odds,
                                        home_win_probability=home_prob,
                                        away_win_probability=away_prob,
                                        captured_at=captured_at,
                                    ).on_conflict_do_nothing()
                                    await session.execute(stmt)
                                    event_snapshots += 1

                        next_ts = data.get("next_timestamp")
                        if next_ts:
                            current = datetime.fromisoformat(next_ts.replace("Z", "+00:00"))
                        else:
                            current += timedelta(minutes=10)

                    except Exception as e:
                        logger.warning("Backfill error event %d at %s: %s", event.id, date_param, e)
                        current += timedelta(minutes=10)

                if event_snapshots > 0:
                    from app.services.finished_event_history import invalidate_finished_event_history

                    await invalidate_finished_event_history(session, [event.id])
                await session.commit()
                total_snapshots += event_snapshots
                logger.info(
                    "Backfilled %d snaps for %s @ %s (event %d, was %d)",
                    event_snapshots, event.away_team_name, event.home_team_name,
                    event.id, event.snap_count,
                )

                results.append({
                    "event_id": event.id,
                    "teams": f"{event.away_team_name} @ {event.home_team_name}",
                    "existing": event.snap_count,
                    "new": event_snapshots,
                })
        finally:
            await service.close()

        return {
            "sport": sport,
            "events_processed": len(results),
            "total_new_snapshots": total_snapshots,
            "quota_remaining": service.last_requests_remaining,
            "events": results,
        }



_LOOKUP_MAX_UNCORROBORATED_DELTA_SECONDS = 3600


async def _lookup_and_backfill_missing_extids(sport: str, days_back: int = 30, max_events: int = 50):
    """Find events without external_id, look them up in historical API, link and backfill.

    For events that were created by ESPN/StatPal but never matched to the Odds API,
    query the historical API at game time to find the matching Odds API event ID,
    then backfill snapshots.
    """
    from datetime import datetime, timezone, timedelta
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from app.services.odds_api import OddsAPIService
    from app.models.models import OddsSnapshot
    from app.utils.name_normalization import names_match
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)

    async with get_task_session() as session:
        # Find completed events WITHOUT external_id
        q = await session.execute(text("""
            SELECT e.id, e.home_team_name, e.away_team_name, e.commence_time,
                   e.external_id, e.status,
                   COUNT(os.id) AS snap_count
            FROM events e
            JOIN sports s ON e.sport_id = s.id
            LEFT JOIN odds_snapshots os ON os.event_id = e.id
            WHERE e.commence_time >= :cutoff
              AND s.key = :sport
              AND e.external_id IS NULL
              AND e.status IN ('completed', 'closed')
            GROUP BY e.id, e.home_team_name, e.away_team_name, e.commence_time,
                     e.external_id, e.status
            HAVING COUNT(os.id) < 20
            ORDER BY e.commence_time DESC
            LIMIT :max_events
        """), {"cutoff": cutoff, "sport": sport, "max_events": max_events})

        events = q.all()
        if not events:
            return {"sport": sport, "events_checked": 0, "linked": 0, "backfilled": 0}

        logger.info("lookup_extids: %d %s events without external_id", len(events), sport)

        service = OddsAPIService()
        linked = 0
        backfilled_snaps = 0
        claimed_ext_ids: set[str] = set()
        results = []
        try:
            for event in events:
                commence = event.commence_time
                if commence.tzinfo is None:
                    commence = commence.replace(tzinfo=timezone.utc)

                # Query historical API at game time to find the Odds API event
                date_param = commence.strftime("%Y-%m-%dT%H:%M:%SZ")
                found_ext_id = None

                try:
                    url = f"{service.BASE_URL}/historical/sports/{sport}/odds"
                    response = await service.client.get(url, params={
                        "apiKey": service.api_key,
                        "regions": "us",
                        "markets": "h2h",
                        "oddsFormat": "american",
                        "date": date_param,
                    })
                    service._capture_quota(response)

                    if response.status_code == 200:
                        data = response.json()
                        home_key = (event.home_team_name or "").strip().casefold()
                        away_key = (event.away_team_name or "").strip().casefold()
                        candidates: list[tuple[float, int, str]] = []
                        for ev_data in data.get("data", []):
                            api_home = ev_data.get("home_team", "")
                            api_away = ev_data.get("away_team", "")
                            api_time = datetime.fromisoformat(
                                ev_data["commence_time"].replace("Z", "+00:00")
                            )

                            delta_s = abs((api_time - commence).total_seconds())
                            # Withhold lone distant matches without corroboration
                            # (e.g. a later doubleheader game listed without the opener).
                            if delta_s > _LOOKUP_MAX_UNCORROBORATED_DELTA_SECONDS:
                                continue

                            api_home_key = api_home.strip().casefold()
                            api_away_key = api_away.strip().casefold()
                            direct_exact = (
                                bool(home_key)
                                and bool(away_key)
                                and api_home_key == home_key
                                and api_away_key == away_key
                            )
                            swapped_exact = (
                                bool(home_key)
                                and bool(away_key)
                                and api_home_key == away_key
                                and api_away_key == home_key
                            )
                            if direct_exact:
                                orientation_rank = 0
                            elif swapped_exact:
                                orientation_rank = 1
                            else:
                                direct_fuzzy = (
                                    names_match(event.home_team_name, api_home)
                                    and names_match(event.away_team_name, api_away)
                                )
                                swapped_fuzzy = (
                                    names_match(event.home_team_name, api_away)
                                    and names_match(event.away_team_name, api_home)
                                )
                                if direct_fuzzy and not swapped_fuzzy:
                                    orientation_rank = 0
                                elif swapped_fuzzy and not direct_fuzzy:
                                    orientation_rank = 1
                                else:
                                    continue

                            candidates.append((delta_s, orientation_rank, ev_data["id"]))

                        if candidates:
                            candidates.sort(key=lambda c: (c[0], c[1], c[2]))
                            min_delta = candidates[0][0]
                            best = [c for c in candidates if c[0] == min_delta]
                            if len(best) == 1:
                                if (
                                    min_delta > 0
                                    and len(candidates) > 1
                                    and (candidates[1][0] - min_delta) <= 60
                                ):
                                    found_ext_id = None
                                else:
                                    found_ext_id = best[0][2]
                            else:
                                same_side = [c for c in best if c[1] == 0]
                                found_ext_id = same_side[0][2] if len(same_side) == 1 else None

                except Exception as e:
                    logger.warning("Historical lookup failed for event %d: %s", event.id, e)

                if found_ext_id:
                    if found_ext_id in claimed_ext_ids:
                        logger.warning(
                            "lookup_extids: skipping event %d — external_id=%s already claimed in this batch",
                            event.id,
                            found_ext_id,
                        )
                        found_ext_id = None
                    else:
                        owner_q = await session.execute(
                            text(
                                "SELECT id FROM events WHERE external_id = :ext_id AND id != :event_id LIMIT 1"
                            ),
                            {"ext_id": found_ext_id, "event_id": event.id},
                        )
                        owner_rows = owner_q.all()
                        if owner_rows:
                            logger.warning(
                                "lookup_extids: skipping event %d — external_id=%s already owned by event %s",
                                event.id,
                                found_ext_id,
                                getattr(owner_rows[0], "id", owner_rows[0]),
                            )
                            found_ext_id = None

                if found_ext_id:
                    # Link the external_id without letting a concurrent uniqueness error abort the batch.
                    try:
                        await session.execute(text("""
                            UPDATE events SET external_id = :ext_id WHERE id = :event_id
                        """), {"ext_id": found_ext_id, "event_id": event.id})
                        await session.commit()
                        claimed_ext_ids.add(found_ext_id)
                        linked += 1
                    except IntegrityError as exc:
                        logger.warning(
                            "lookup_extids: uniqueness conflict linking event %d to external_id=%s: %s",
                            event.id,
                            found_ext_id,
                            exc,
                        )
                        await session.rollback()
                        found_ext_id = None

                if found_ext_id:
                    # Now backfill snapshots using the found external_id
                    start = commence - timedelta(hours=1)
                    end = commence + timedelta(hours=4)
                    current = start
                    event_snaps = 0

                    while current <= end:
                        dp = current.strftime("%Y-%m-%dT%H:%M:%SZ")
                        try:
                            resp = await service.client.get(
                                f"{service.BASE_URL}/historical/sports/{sport}/odds",
                                params={
                                    "apiKey": service.api_key,
                                    "regions": "us",
                                    "markets": "h2h",
                                    "oddsFormat": "american",
                                    "date": dp,
                                }
                            )
                            service._capture_quota(resp)

                            if resp.status_code == 200:
                                hist = resp.json()
                                for ed in hist.get("data", []):
                                    if ed.get("id") != found_ext_id:
                                        continue
                                    for bm in ed.get("bookmakers", []):
                                        for mkt in bm.get("markets", []):
                                            if mkt["key"] != "h2h":
                                                continue
                                            outcomes = mkt.get("outcomes", [])
                                            if len(outcomes) < 2:
                                                continue
                                            home_odds, away_odds, home_prob, away_prob = (
                                                _extract_h2h_home_away(
                                                    outcomes,
                                                    event.home_team_name,
                                                    event.away_team_name,
                                                    fuzzy=True,
                                                )
                                            )
                                            if home_odds is None and away_odds is None:
                                                continue
                                            ts = hist.get("timestamp", dp)
                                            cap_at = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                                            stmt = pg_insert(OddsSnapshot).values(
                                                event_id=event.id,
                                                bookmaker=bm["key"],
                                                home_moneyline=home_odds,
                                                away_moneyline=away_odds,
                                                home_win_probability=home_prob,
                                                away_win_probability=away_prob,
                                                captured_at=cap_at,
                                            ).on_conflict_do_nothing()
                                            await session.execute(stmt)
                                            event_snaps += 1

                                next_ts = hist.get("next_timestamp")
                                if next_ts:
                                    current = datetime.fromisoformat(next_ts.replace("Z", "+00:00"))
                                else:
                                    current += timedelta(minutes=10)
                            else:
                                current += timedelta(minutes=10)
                        except Exception:
                            current += timedelta(minutes=10)

                    if event_snaps > 0:
                        from app.services.finished_event_history import invalidate_finished_event_history

                        await invalidate_finished_event_history(session, [event.id])
                    await session.commit()
                    backfilled_snaps += event_snaps

                    results.append({
                        "event_id": event.id,
                        "teams": f"{event.away_team_name} @ {event.home_team_name}",
                        "found_ext_id": found_ext_id,
                        "new_snaps": event_snaps,
                    })
                    logger.info("Linked+backfilled event %d: %s @ %s → ext=%s, %d snaps",
                               event.id, event.away_team_name, event.home_team_name,
                               found_ext_id[:12], event_snaps)
                else:
                    results.append({
                        "event_id": event.id,
                        "teams": f"{event.away_team_name} @ {event.home_team_name}",
                        "found_ext_id": None,
                        "new_snaps": 0,
                    })
        finally:
            await service.close()

        return {
            "sport": sport,
            "events_checked": len(events),
            "linked": linked,
            "backfilled_snaps": backfilled_snaps,
            "quota_remaining": service.last_requests_remaining,
            "results": results,
        }
