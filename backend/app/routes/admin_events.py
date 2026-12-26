"""Admin endpoints for event CRUD, dedup, merging, game state, and scheduling."""

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import select, text, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Event, FuturesMarket
from app.models.models import LineMovementAnalysis
from app.services import get_db, get_db_rw
from app.routes.admin_utils import _check_admin_destructive, _check_admin_secret
from app.tasks.prune_unanchored_duplicates import (
    DEFAULT_MAX_DELETE,
    MAX_DELETE_CEILING,
    PruneRefused,
    prune,
)
from app.utils.event_absorption_guard import assert_absorbable_now
from app.utils.event_merge_invariant import assert_mergeable, shared_provider_id_sql
from app.utils.match_receipts import (
    ACTOR_ADMIN_REPAIR,
    ACTOR_TWIN_CLEANUP,
    PHASE_ADMIN_REPAIR,
    PHASE_TWIN_MERGE,
    link_loss_rows as _market_rows,
    record_link_losses,
)

router = APIRouter()


# =============================================================================
# Event CRUD
# =============================================================================


@router.post("/events/create")
async def create_event_manually(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    home_team: str = Query(..., description="Home team name (e.g., 'USA', 'Canada')"),
    away_team: str = Query(..., description="Away team name"),
    sport_key: str = Query(..., description="Sport key (e.g., 'icehockey_olympics')"),
    sport_name: Optional[str] = Query(
        None, description="Sport display name (auto-generated if omitted)"
    ),
    commence_time: Optional[str] = Query(
        None, description="ISO 8601 timestamp (defaults to now)"
    ),
    status: str = Query(
        "live", description="Event status: scheduled, live, completed, closed"
    ),
    db: AsyncSession = Depends(get_db_rw),
):
    """
    Manually create an Event for sports that The Odds API doesn't cover.

    Useful for Olympics, special events, or any sport where events need to
    exist for prediction market linking.

    After creating, use POST /api/admin/prediction-markets/link to connect
    prediction markets, or trigger the matching task to auto-link.
    """
    _check_admin_secret(secret, request=request)

    from app.models.models import Sport

    # Parse commence_time
    ct = datetime.now(timezone.utc)
    if commence_time:
        try:
            ct = datetime.fromisoformat(commence_time)
            if ct.tzinfo is None:
                ct = ct.replace(tzinfo=timezone.utc)
        except ValueError:
            raise HTTPException(
                status_code=400, detail=f"Invalid commence_time: {commence_time}"
            )

    # Get or create Sport record
    sport_result = await db.execute(select(Sport).where(Sport.key == sport_key))
    sport = sport_result.scalar_one_or_none()
    if not sport:
        display_name = sport_name or sport_key.replace("_", " ").title()
        group = sport_key.split("_")[0].title() if "_" in sport_key else display_name
        sport = Sport(key=sport_key, name=display_name, group=group, active=True)
        db.add(sport)
        await db.flush()

    # Check for duplicate
    existing = await db.execute(
        select(Event)
        .where(
            Event.home_team_name == home_team,
            Event.away_team_name == away_team,
            Event.status.in_(["scheduled", "live"]),
        )
        .limit(1)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=409,
            detail=f"Event already exists for {home_team} vs {away_team}",
        )

    # Create event
    external_id = f"manual_{sport_key}_{home_team}_{away_team}_{int(ct.timestamp())}"
    event = Event(
        sport_id=sport.id,
        external_id=external_id,
        home_team_name=home_team,
        away_team_name=away_team,
        commence_time=ct,
        status=status,
    )
    db.add(event)
    await db.commit()
    await db.refresh(event)

    return {
        "status": "created",
        "event_id": event.id,
        "external_id": event.external_id,
        "home_team": home_team,
        "away_team": away_team,
        "sport_key": sport_key,
        "commence_time": ct.isoformat(),
        "event_status": status,
        "url": f"https://bainluck.com/events/{event.id}",
        "next_step": f"Link prediction markets: POST /api/admin/prediction-markets/link?market_id=XXX&event_id={event.id}, with the same Authorization header",
    }


@router.patch("/events/{event_id}")
async def patch_event(
    request: Request,
    event_id: int,
    secret: str = Query(None, description="Admin secret for authorization"),
    home_team: Optional[str] = Query(None, description="New home team name"),
    away_team: Optional[str] = Query(None, description="New away team name"),
    status: Optional[str] = Query(None, description="New status"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Patch an event's fields (admin only)."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(select(Event).where(Event.id == event_id))
    event = result.scalar_one_or_none()
    if not event:
        raise HTTPException(status_code=404, detail=f"Event {event_id} not found")

    updates = {}
    if home_team is not None:
        event.home_team_name = home_team
        updates["home_team"] = home_team
    if away_team is not None:
        event.away_team_name = away_team
        updates["away_team"] = away_team
    if status is not None:
        event.status = status
        updates["status"] = status

    await db.commit()
    return {"event_id": event_id, "updated": updates}


@router.post("/fix-live-statuses")
async def fix_live_statuses(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    dry_run: bool = Query(False, description="Preview without making changes"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Fix events incorrectly stuck in 'live' status.

    Resets events to 'scheduled' if they are marked 'live' but their
    commence_time is more than 1 hour in the future (clearly haven't started).
    """
    _check_admin_secret(secret, request=request)

    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(hours=1)  # Buffer for clock drift

    # Find events marked live but with future commence_time
    result = await db.execute(
        select(Event).where(
            Event.status == "live",
            Event.commence_time > cutoff,
        )
    )
    bad_events = result.scalars().all()

    if dry_run:
        return {
            "dry_run": True,
            "events_to_fix": len(bad_events),
            "samples": [
                {
                    "id": e.id,
                    "external_id": e.external_id[:60] if e.external_id else None,
                    "home_team": e.home_team_name,
                    "away_team": e.away_team_name,
                    "commence_time": (
                        e.commence_time.isoformat() if e.commence_time else None
                    ),
                    "status": e.status,
                }
                for e in bad_events[:20]
            ],
        }

    # Fix them
    fixed_count = 0
    for event in bad_events:
        event.status = "scheduled"
        fixed_count += 1

    await db.commit()

    return {
        "fixed": fixed_count,
        "message": f"Reset {fixed_count} events from 'live' to 'scheduled'",
    }


# =============================================================================
# Event Backfill
# =============================================================================


@router.post("/events/backfill-game-state")
async def backfill_game_state(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    limit: int = Query(500, description="Max events to process"),
    sport: Optional[str] = Query(
        None, description="Sport key filter (e.g., 'baseball_mlb', 'basketball')"
    ),
):
    """
    Backfill missing game state (period markers) for completed events.

    Finds completed/closed events with no period data in ScoringPlay table
    and reconstructs from ESPNSnapshot period data or score progression.
    Writes markers as WinProbSnapshot records with game_state.period so the
    history endpoint's existing fallback logic picks them up.

    Run with sport=baseball_mlb first (most impactful), then without filter
    for all sports. Safe to run multiple times -- skips events that already
    have data.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks import backfill_game_state as task

    result = task.delay(limit=limit, sport_filter=sport)
    return {
        "status": "queued",
        "task_id": result.id,
        "message": (
            f"Game state backfill queued (limit={limit}, sport={sport or 'all'}). "
            f"Check status at /api/admin/events/task/{{task_id}}"
        ),
    }


@router.get("/events/task/{task_id}")
async def get_event_task_status(
    request: Request,
    task_id: str,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Check the status of an event backfill task."""
    _check_admin_secret(secret, request=request)

    from app.tasks import celery_app

    result = celery_app.AsyncResult(task_id)
    response = {"task_id": task_id, "state": result.state}
    if result.ready():
        if result.successful():
            response["result"] = result.result
        else:
            response["error"] = str(result.result)
    return response


@router.get("/events/creation-lead-time")
async def event_creation_lead_time(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    sport: str = Query("basketball_nba", description="Sport key"),
    days: int = Query(14, description="Look back N days"),
    db: AsyncSession = Depends(get_db),
):
    """How far in advance are Tier 1 events created before their commence_time?"""
    _check_admin_secret(secret, request=request)

    from sqlalchemy import text as _text

    await db.execute(_text("SET LOCAL statement_timeout = '15s'"))

    result = await db.execute(
        _text("""
        SELECT
            e.id,
            e.home_team_name,
            e.away_team_name,
            e.commence_time,
            e.created_at,
            e.status,
            e.external_id,
            e.statpal_fixture_id,
            e.commence_time_source,
            EXTRACT(EPOCH FROM (e.commence_time - e.created_at)) / 3600 AS lead_hours
        FROM events e
        JOIN sports s ON e.sport_id = s.id
        WHERE s.key = :sport
          AND e.commence_time > NOW() - make_interval(days => :days_back)
          AND e.created_at IS NOT NULL
          AND e.commence_time IS NOT NULL
        ORDER BY e.commence_time DESC
        LIMIT 50
    """),
        {"sport": sport, "days_back": days},
    )
    rows = result.all()

    events = []
    for r in rows:
        events.append(
            {
                "id": r.id,
                "matchup": f"{r.away_team_name} vs {r.home_team_name}",
                "commence": (
                    r.commence_time.isoformat()[:16] if r.commence_time else None
                ),
                "created": r.created_at.isoformat()[:16] if r.created_at else None,
                "lead_hours": round(r.lead_hours, 1) if r.lead_hours else None,
                "status": r.status,
                "source": r.commence_time_source,
                "has_odds_api": r.external_id is not None,
                "has_statpal": r.statpal_fixture_id is not None,
            }
        )

    lead_hours = [e["lead_hours"] for e in events if e["lead_hours"] is not None]
    return {
        "sport": sport,
        "events_analyzed": len(events),
        "lead_time_stats": {
            "min_hours": round(min(lead_hours), 1) if lead_hours else None,
            "max_hours": round(max(lead_hours), 1) if lead_hours else None,
            "median_hours": (
                round(sorted(lead_hours)[len(lead_hours) // 2], 1)
                if lead_hours
                else None
            ),
            "avg_hours": (
                round(sum(lead_hours) / len(lead_hours), 1) if lead_hours else None
            ),
            "under_6h": sum(1 for h in lead_hours if h < 6),
            "under_24h": sum(1 for h in lead_hours if h < 24),
            "under_48h": sum(1 for h in lead_hours if h < 48),
        },
        "events": events,
    }


# =============================================================================
# Duplicate Detection and Merging
# =============================================================================


@router.delete("/events/delete-duplicates")
async def delete_duplicate_events(
    request: Request,
    secret: str = Query(None),
    event_ids: str = Query(..., description="Comma-separated event IDs to delete"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Delete specific duplicate events with FK cleanup."""
    _check_admin_destructive(secret, request=request)

    ids = [int(x.strip()) for x in event_ids.split(",") if x.strip().isdigit()]
    if not ids:
        return {"error": "No valid event IDs provided"}

    # Clean up FKs
    fk_tables = [
        "odds_snapshots",
        "odds_aggregated",
        "win_prob_snapshots",
        "espn_snapshots",
        "score_snapshots",
        "scoring_plays",
        "line_movement_analyses",
    ]
    for table in fk_tables:
        await db.execute(
            text(f"DELETE FROM {table} WHERE event_id = ANY(:ids)"), {"ids": ids}
        )

    # Read the markets BEFORE the unlink: the previous event id does not
    # survive the UPDATE, and this endpoint then deletes the event itself, so
    # nothing afterwards can reconstruct which card lost which price
    # (LINKLOSS-03 / CERT-791).
    losing_markets = _market_rows(
        await db.execute(
            text(
                "SELECT id, source, external_id, name, event_id FROM futures_markets "
                "WHERE event_id = ANY(:ids)"
            ),
            {"ids": ids},
        )
    )

    await db.execute(
        text("UPDATE futures_markets SET event_id = NULL WHERE event_id = ANY(:ids)"),
        {"ids": ids},
    )
    await db.execute(
        text(
            "UPDATE user_pins SET target_id = NULL WHERE pin_type = 'event' AND target_id = ANY(:ids)"
        ),
        {"ids": ids},
    )

    from app.services.finished_event_history import invalidate_finished_event_history
    await invalidate_finished_event_history(db, ids)

    result = await db.execute(
        text("DELETE FROM events WHERE id = ANY(:ids)"), {"ids": ids}
    )
    await db.commit()

    # AFTER the commit and on its own session: the receipt is verified against
    # the committed row, and a repair must never fail on its own bookkeeping.
    receipted = await record_link_losses(
        losing_markets,
        actor=ACTOR_ADMIN_REPAIR,
        phase=PHASE_ADMIN_REPAIR,
    )

    return {
        "deleted": result.rowcount,
        "event_ids": ids,
        "markets_unlinked": len(losing_markets),
        "link_change_receipts": receipted,
    }


@router.post("/events/prune-unanchored-duplicates")
async def prune_unanchored_duplicates_endpoint(
    request: Request,
    secret: str = Query(None),
    sport_id: int = Query(..., description="Required. The partition is per-sport."),
    linked_copies: int = Query(
        1,
        ge=0,
        le=99,
        description="Fixtures with exactly this many futures-linked copies. "
        "1 = Tranche A (the only prunable shape).",
    ),
    apply: bool = Query(False, description="DEFAULT FALSE. True deletes."),
    max_delete: int = Query(DEFAULT_MAX_DELETE, ge=1, le=MAX_DELETE_CEILING),
    expected_min: Optional[int] = Query(None, description="Required when apply=true"),
    expected_max: Optional[int] = Query(None, description="Required when apply=true"),
    plan_hash: Optional[str] = Query(
        None,
        description="Required when apply=true. The content address the dry run "
        "returned over its exact ordered id set.",
    ),
    db: AsyncSession = Depends(get_db_rw),
):
    """#2020 — the bounded delete rail for the unanchored-duplicate surplus.

    Dry-run by default and readable with the ordinary admin secret, because a census
    an operator cannot take is a census nobody checks. ``apply`` additionally
    requires the destructive token, an expected band, AND the dry run's ``plan_hash``.

    Queue 382 stopped an authorized 61,000-row delete because this endpoint did not
    exist and the only available rail took a bare id list with no dry-run, no census
    and no cap. This is the shape that authorization actually described.

    **REBUILT queue 386 after ``C-DELETE-RAIL-PRE`` returned BLOCK and Alex voided all
    31 attended applies.** The band was the whole authorization and a band bounds
    CARDINALITY — every one of the six findings was about IDENTITY. ``plan_hash`` is
    the identity half: the dry run publishes a content address over its complete
    ordered id set, apply requires it, and the rail re-derives it inside the locked
    transaction. A count-preserving row swap between review and apply now refuses.
    """
    _check_admin_secret(secret, request=request)
    if apply:
        _check_admin_destructive(request=request)

    try:
        result = await prune(
            db,
            sport_id=sport_id,
            linked_copies=linked_copies,
            apply=apply,
            max_delete=max_delete,
            expected_min=expected_min,
            expected_max=expected_max,
            plan_hash=plan_hash,
        )
    except PruneRefused as exc:
        # A refusal is a 409, not a 500: the rail worked correctly and declined.
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if apply and result.get("terminal") == "complete":
        await db.commit()
    else:
        # Nothing should be pending on a non-apply path; rolling back makes that a
        # guarantee rather than a reading of the code above.
        await db.rollback()

    return result


@router.post("/events/reconcile-unanchored")
async def reconcile_unanchored_events_endpoint(
    request: Request,
    secret: str = Query(None),
    apply: bool = Query(False),
    limit: int = Query(1000, ge=1, le=5000),
    db: AsyncSession = Depends(get_db_rw),
):
    """#1798 / ruling 048 — run the reconciliation drain and return its verdict.

    The scheduled beat is the ongoing rail; this is how a person gets a dated
    reading on demand, which is what a HELD gate written in verdict form needs.
    ``apply`` DELETEs and is therefore gated on the destructive check, not merely
    the read secret.
    """
    _check_admin_secret(secret, request=request)
    if apply:
        _check_admin_destructive(request=request)

    from app.tasks.reconcile_unanchored_events import reconcile, summarize_for_operator

    result = await reconcile(db, apply=apply, limit=limit)
    if apply:
        await db.commit()
    return {**result, "operator_line": summarize_for_operator(result)}


@router.post("/events/reconcile-anchor-schedule")
async def reconcile_anchor_schedule_endpoint(
    request: Request,
    secret: str = Query(None),
    apply: bool = Query(False),
    limit: int = Query(
        None,
        ge=1,
        le=1000,
        description=(
            # The figure an operator sizes `limit` by, so it is the MEASURED
            # one (#2953). It said ~0.2s until 2026-09-04 — wrong by 3x, and
            # the constants had already been re-sized on the real number, which
            # left the only reader who could still act on the stale figure the
            # only one not told.
            "Rows to examine, oldest kickoff first. One ESPN call each "
            "(~0.59s, measured against production), so anything much above the "
            "default risks Heroku's 30s router timeout. Scope with `sport` "
            "instead of raising it."
        ),
    ),
    sport: Optional[str] = Query(None, description="Restrict to one sport key"),
    cursor: Optional[str] = Query(
        None,
        description=(
            "Resume after a previous page: pass back the `next_cursor` it "
            "returned. Loop until `next_cursor` is null to sweep the window "
            "without raising `limit` past what the router will allow."
        ),
    ),
    undo_identity: Optional[str] = Query(
        None,
        description=(
            "Put one earlier apply's clocks BACK. Takes precedence over every "
            "other argument, and is itself a dry run unless `apply` is true."
        ),
    ),
    member: Optional[dict] = Body(
        None,
        description=(
            "#10305: move ONE named row only as stated — "
            '{"event_id", "expect": {every fenced column}, "expect_anchors": '
            '[{event_id, source, source_id, id_kind}], "authority_start"}. The '
            "row is locked and compared with the statement in the transaction "
            "that moves it; its anchors are re-compared inside the move's own "
            "write, and another event holding any of its ids is refused. "
            "Excludes `sport`, `cursor` and `limit`."
        ),
    ),
    db: AsyncSession = Depends(get_db_rw),
):
    """#2693/#2697 — does each anchored row agree with its own anchor's kickoff?

    Dereferences ``events.espn_id`` BY ID (one ``summary?event=`` call per row)
    rather than looking for the row on today's scoreboard, which is the blind
    spot that let two NFL rows sit in Week 1 wearing anchors for Week 6 and
    Week 15. The rule and the argument are ``app/utils/anchor_schedule``.

    ``apply`` moves ``commence_time`` (and stamps its provenance) on rows whose
    teams match the authority exactly and whose clock does not. It writes no
    other column, and it never writes when the teams disagree — that is an
    identity defect for ``authority-id-collisions``, not a clock one. Gated on
    the destructive check because it is a write, not merely a read.

    **The response always reports ``examined`` against ``eligible``, and sets
    ``truncated``.** They differ constantly — the window held 685 rows on
    2026-09-03 — and a reviewer shown only ``examined`` would read the first
    page as the whole population and an all-clear as complete.

    ``next_cursor`` walks the window one router-safe page at a time; feed it
    back as ``cursor`` until it is null. A paged call never terminates
    ``no_work``, because reaching the end of a cursor is not the same discovery
    as finding an empty population.
    """
    _check_admin_secret(secret, request=request)
    if apply:
        _check_admin_destructive(request=request)

    from app.tasks.reconcile_anchor_schedule import (
        DEFAULT_LIMIT,
        reconcile,
        reconcile_member,
        restore,
        summarize_for_operator,
    )

    # An undo is never also a derive: it replays a stored record and asks the
    # authority nothing. Checked before the reconcile arguments are read so a
    # stray `sport` or `cursor` cannot quietly turn a restore into a sweep.
    if undo_identity:
        result = await restore(db, undo_identity, apply=apply)
        return {**result, "operator_line": summarize_for_operator(result)}

    # One named row. Never combined with the sweep's arguments: a member call
    # that also paged or widened would be the sport-wide apply it replaces.
    if member is not None:
        if sport or cursor or limit is not None:
            raise HTTPException(
                status_code=400,
                detail="`member` moves one named row; it takes no sport, cursor or limit",
            )
        try:
            result = await reconcile_member(
                db,
                event_id=int(member["event_id"]),
                expect=dict(member["expect"]),
                expect_anchors=list(member.get("expect_anchors") or []),
                authority_start=member["authority_start"],
                apply=apply,
            )
        except (KeyError, TypeError, ValueError) as bad_member:
            raise HTTPException(status_code=400, detail=f"bad member: {bad_member}") from None
        return {**result, "operator_line": summarize_for_operator(result)}

    # The module owns the bound, and it owns it for a reason a route cannot see
    # (the router-timeout arithmetic is in its docstring). A second copy of the
    # number here is how the two come to disagree.
    try:
        result = await reconcile(
            db,
            apply=apply,
            limit=DEFAULT_LIMIT if limit is None else limit,
            sport=sport,
            cursor=cursor,
        )
    except ValueError as bad_cursor:
        # A bad cursor is the caller's bug and it is told so. Falling back to
        # the first page would let a driver loop forever on page one while
        # every response looked healthy.
        #
        # (`bad_cursor`, not the obvious `exc`: binding a ValueError to `exc` on
        # this line reproduces the M9 replacement literal in
        # `futures_categories_warm_mutations` character for character, which
        # trips the mutation-residue sweep's Pass B in a file that is not that
        # harness's target. Naming the binding for what it holds costs nothing
        # and keeps the residue guard un-allowlisted.)
        raise HTTPException(status_code=400, detail=str(bad_cursor)) from None
    if apply:
        await db.commit()
    return {**result, "operator_line": summarize_for_operator(result)}


@router.get("/events/duplicates")
async def list_duplicate_events(
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Find duplicate events: same sport, same teams, same date."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        WITH dupes AS (
            SELECT a.id AS id_a, b.id AS id_b
            FROM events a
            JOIN events b ON (
                a.sport_id = b.sport_id
                AND a.id < b.id
                AND LOWER(a.home_team_name) = LOWER(b.home_team_name)
                AND LOWER(a.away_team_name) = LOWER(b.away_team_name)
                AND ABS(EXTRACT(EPOCH FROM (a.commence_time - b.commence_time))) < 21600
            )
            WHERE a.commence_time > NOW() - INTERVAL '30 days'
              AND b.commence_time > NOW() - INTERVAL '30 days'
            LIMIT 100
        )
        SELECT
            a.id AS event_a_id, a.external_id AS event_a_external_id,
            EXISTS(SELECT 1 FROM odds_snapshots WHERE event_id = a.id LIMIT 1) AS event_a_has_snaps,
            a.statpal_fixture_id AS event_a_statpal,
            a.commence_time_source AS event_a_source,
            a.status AS event_a_status,
            b.id AS event_b_id, b.external_id AS event_b_external_id,
            EXISTS(SELECT 1 FROM odds_snapshots WHERE event_id = b.id LIMIT 1) AS event_b_has_snaps,
            b.statpal_fixture_id AS event_b_statpal,
            b.commence_time_source AS event_b_source,
            b.status AS event_b_status,
            s.key AS sport_key,
            a.home_team_name, a.away_team_name,
            a.commence_time AS commence_a,
            b.commence_time AS commence_b
        FROM dupes d
        JOIN events a ON a.id = d.id_a
        JOIN events b ON b.id = d.id_b
        JOIN sports s ON s.id = a.sport_id
        ORDER BY a.commence_time DESC
    """))
    rows = result.all()

    duplicates = []
    for row in rows:
        duplicates.append(
            {
                "event_a": {
                    "id": row.event_a_id,
                    "external_id": row.event_a_external_id,
                    "has_snapshots": row.event_a_has_snaps,
                    "statpal_fixture_id": row.event_a_statpal,
                    "commence_time_source": row.event_a_source,
                    "status": row.event_a_status,
                },
                "event_b": {
                    "id": row.event_b_id,
                    "external_id": row.event_b_external_id,
                    "has_snapshots": row.event_b_has_snaps,
                    "statpal_fixture_id": row.event_b_statpal,
                    "commence_time_source": row.event_b_source,
                    "status": row.event_b_status,
                },
                "sport": row.sport_key,
                "home_team": row.home_team_name,
                "away_team": row.away_team_name,
                "commence_a": row.commence_a.isoformat() if row.commence_a else None,
                "commence_b": row.commence_b.isoformat() if row.commence_b else None,
            }
        )

    # ── Ruling 048 provenance meter ────────────────────────────────────
    # 048 declares rising duplicates a BOUNDED cost, bounded because id-keyed
    # reconciliation drains them. A declared cost with no meter is just a
    # regression with a good story, so the boundedness gets measured here:
    # how many rows the id-less path created, and how many of those are still
    # un-reconciled (created unanchored AND still holding no provider id).
    #
    # gotcha #53: an empty read and a broken read must not render identically.
    # `measured` is what separates "nothing to report" from "the meter did not
    # run", so a zero below is only trustworthy when measured is true.
    meter: dict = {"measured": False, "reason": None}
    try:
        m = (await db.execute(text("""
            SELECT
              COUNT(*) FILTER (
                WHERE event_tags @> '["provenance:unanchored"]'::jsonb
              ) AS created_unanchored,
              COUNT(*) FILTER (
                WHERE event_tags @> '["provenance:unanchored"]'::jsonb
                  AND external_id IS NULL
                  AND espn_id IS NULL
                  AND statpal_fixture_id IS NULL
              ) AS unreconciled,
              COUNT(*) FILTER (
                WHERE event_tags @> '["provenance:unanchored"]'::jsonb
                  AND (external_id IS NOT NULL OR espn_id IS NOT NULL
                       OR statpal_fixture_id IS NOT NULL)
              ) AS anchored,
              COUNT(*) AS window_events
            FROM events
            WHERE commence_time > NOW() - INTERVAL '30 days'
        """))).first()
        meter = {
            "measured": True,
            "reason": None,
            "window": "30d",
            # Rows the id-less create path produced (ruling 048's declared cost).
            "created_unanchored": m.created_unanchored or 0,
            # Of those, the ones an id has since reached.
            #
            # ⚠️ THIS FIELD WAS CALLED `reconciled` AND ITS COMMENT SAID "the drain
            # working". Both were wrong, in the way gotcha #145 describes: an id
            # ARRIVING and a duplicate being DRAINED are different events, and this
            # SQL only ever observed the first. It counts rows still present in
            # `events` that happen to hold an id — a drained row is DELETED and can
            # never appear in this count at all, so the field could not have
            # measured drains even in principle. It read **299** while the drain
            # had absorbed **zero** pairs, and 299 was reported as reconciliation
            # succeeding (queue 387, Fable directive 2026-08-21).
            "anchored": m.anchored or 0,
            # Drains are not derivable from this table for the reason above. The
            # honest value is "ask the task", and saying so beats a plausible zero.
            "drained": None,
            "drained_source": (
                "GET /api/admin/task-metrics?task=reconcile_unanchored_events "
                "— its `reconciled` field IS drains"
            ),
            # DEPRECATED ALIAS, retained ONLY so `flow_sentinel`'s
            # `reconciled_delta` keeps reading across the rename. It carries the
            # `anchored` value, which is what it always carried. Delete it once the
            # sentinel reads `anchored`; do not build anything new on it.
            "reconciled": m.anchored or 0,
            "reconciled_deprecated": (
                "alias of `anchored`; it never meant drains — see gotcha #145"
            ),
            # Of those, the ones still anonymous — the OUTSTANDING cost. This is
            # the number that must not grow without bound; if it climbs while
            # `reconciled` stays flat, reconciliation is not draining.
            "unreconciled": m.unreconciled or 0,
            "window_events": m.window_events or 0,
        }
    except Exception as exc:  # pragma: no cover - defensive
        # Never let the meter take the endpoint down, but never let it report a
        # confident zero either — say plainly that it could not measure.
        meter = {"measured": False, "reason": str(exc)[:200]}

    return {
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
        "provenance_meter": meter,
    }


@router.post("/events/merge-duplicates")
async def merge_duplicate_events(
    request: Request,
    secret: str = Query(None),
    dry_run: bool = Query(True, description="Preview without making changes"),
):
    """Queue a Celery task to merge duplicate events.

    Runs in background to avoid Heroku 30s timeout.
    Check status with GET /api/admin/events/merge-task/{task_id}
    """
    _check_admin_secret(secret, request=request)

    from app.tasks import merge_duplicate_events_task

    task = merge_duplicate_events_task.delay(dry_run=dry_run)
    return {
        "status": "queued",
        "task_id": task.id,
        "dry_run": dry_run,
        "message": f"Merge task queued ({'dry run' if dry_run else 'LIVE'}). Check /api/admin/events/merge-task/{task.id}",
    }


@router.post("/events/merge-duplicates-sql")
async def merge_duplicate_events_sql(
    request: Request,
    secret: str = Query(None),
    dry_run: bool = Query(True, description="Preview without making changes"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Merge duplicate events: find orphans, clear FK refs, then delete.

    R6 (#1801, codex ``C-CERT-1801-R5``): this endpoint is the SECOND live rail
    that could absorb an id-less row, and it was the more direct of the two —
    exact team names inside six hours, with **no id requirement at all**. Its
    Case A ("keeper has an external_id, orphan does not") and Case B ("both
    NULL, keep the lowest id") are not identity tests; they are tie-breaks
    applied to a pair whose sameness was never established. Codex's
    doubleheader specimen — game 1 at 13:05 anchored, game 2 at 18:35 id-less —
    is selected by Case A directly, and game 2 is deleted.

    The invariant now comes from ``app/utils/event_merge_invariant.py`` for the
    same reason the drain's does: one definition, used by every rail that can
    destroy a row, re-asserted in Python immediately before the delete.
    """
    _check_admin_destructive(secret, request=request)

    # Step 1: Find keeper-orphan pairs
    result = await db.execute(text(f"""
        SELECT
            keeper.id AS keeper_id, orphan.id AS orphan_id,
            keeper.external_id AS keeper_external_id,
            keeper.espn_id AS keeper_espn_id,
            keeper.statpal_fixture_id AS keeper_statpal_fixture_id,
            orphan.external_id AS orphan_external_id,
            orphan.statpal_fixture_id, orphan.commence_time_source,
            orphan.statpal_end_time, orphan.home_team_id,
            orphan.away_team_id, orphan.espn_id
        FROM events keeper
        JOIN events orphan ON (
            keeper.sport_id = orphan.sport_id
            AND keeper.id != orphan.id
            AND LOWER(keeper.home_team_name) = LOWER(orphan.home_team_name)
            AND LOWER(keeper.away_team_name) = LOWER(orphan.away_team_name)
            AND ABS(EXTRACT(EPOCH FROM (keeper.commence_time - orphan.commence_time))) < 21600
            -- Ruling 048, from the one place it is defined. Everything above is
            -- name + window, which is precisely what does NOT establish identity.
            AND {shared_provider_id_sql("keeper", "orphan")}
        )
        WHERE keeper.commence_time > NOW() - INTERVAL '30 days'
          AND orphan.commence_time > NOW() - INTERVAL '30 days'
          AND NOT EXISTS(SELECT 1 FROM odds_snapshots WHERE event_id = orphan.id LIMIT 1)
          AND keeper.id < orphan.id
    """))
    pairs = result.all()

    # Re-assert on the rows in hand, before anything is destroyed.
    for row in pairs:
        assert_mergeable(
            {
                "external_id": row.keeper_external_id,
                "espn_id": row.keeper_espn_id,
                "statpal_fixture_id": row.keeper_statpal_fixture_id,
                "id": row.keeper_id,
            },
            {
                "external_id": row.orphan_external_id,
                "espn_id": row.espn_id,
                "statpal_fixture_id": row.statpal_fixture_id,
                "id": row.orphan_id,
            },
            context="merge_duplicate_events_sql",
        )

    if dry_run:
        return {"dry_run": True, "would_merge": len(pairs)}

    orphan_ids = [row.orphan_id for row in pairs]
    if not orphan_ids:
        return {"dry_run": False, "merged": 0, "deleted": 0}

    try:
        # #1947: both arms, re-read FOR UPDATE inside this transaction, for every
        # pair, BEFORE the batch delete below. This rail's SELECT also carries a
        # `< 21600` window; that number is now the invariant's, not this query's,
        # and a hand-edit here can no longer remove the protection.
        for row in pairs:
            await assert_absorbable_now(
                db,
                keep_id=row.keeper_id,
                orphan_id=row.orphan_id,
                context="merge_duplicate_events_sql",
            )

        # Step 2: Absorb metadata per keeper
        for row in pairs:
            set_clauses = []
            params = {"kid": row.keeper_id}
            fields = [
                ("statpal_fixture_id", row.statpal_fixture_id),
                ("commence_time_source", row.commence_time_source),
                ("statpal_end_time", row.statpal_end_time),
                ("home_team_id", row.home_team_id),
                ("away_team_id", row.away_team_id),
                ("espn_id", row.espn_id),
            ]
            for i, (field, value) in enumerate(fields):
                if value is not None:
                    set_clauses.append(f"{field} = COALESCE({field}, :v{i})")
                    params[f"v{i}"] = value
            if set_clauses:
                await db.execute(
                    text(f"UPDATE events SET {', '.join(set_clauses)} WHERE id = :kid"),
                    params,
                )

        # Step 3: Clear ALL FK references to orphans before deleting
        fk_tables = [
            "odds_snapshots",
            "odds_aggregated",
            "score_snapshots",
            "line_movement_analyses",
        ]
        for table in fk_tables:
            await db.execute(
                text(f"DELETE FROM {table} WHERE event_id = ANY(:ids)"),
                {"ids": orphan_ids},
            )
        # futures_markets has nullable event_id -- NULL it instead of deleting.
        # THIS RAIL DROPS THE LINK, IT DOES NOT MOVE IT: every market on a
        # loser leaves the merge attached to nothing, and the keeper's card
        # shows no Kalshi/Polymarket price until the matcher re-attaches it on
        # its next pass. That is a real, if temporary, loss of a price from a
        # card, so it is receipted as one — read the rows first, because the
        # event they name is deleted four statements from here.
        losing_markets = _market_rows(
            await db.execute(
                text(
                    "SELECT id, source, external_id, name, event_id FROM futures_markets "
                    "WHERE event_id = ANY(:ids)"
                ),
                {"ids": orphan_ids},
            )
        )
        await db.execute(
            text(
                "UPDATE futures_markets SET event_id = NULL WHERE event_id = ANY(:ids)"
            ),
            {"ids": orphan_ids},
        )

        from app.services.finished_event_history import invalidate_finished_event_history
        await invalidate_finished_event_history(
            db, [row.keeper_id for row in pairs] + orphan_ids
        )

        # Step 4: Now delete orphan events (CASCADE handles espn/win_prob snapshots)
        await db.execute(
            text("DELETE FROM events WHERE id = ANY(:ids)"),
            {"ids": orphan_ids},
        )

        await db.commit()

        # After the commit, on its own session, and never fatal: a merge that
        # has already deleted its losers must not fail because it could not
        # write its own explanation. `twin_cleanup`, not `admin_repair` — the
        # actor answers "what kind of thing did this", and this is a merge that
        # a human happened to trigger, not a hand repair of one market.
        receipted = await record_link_losses(
            losing_markets,
            actor=ACTOR_TWIN_CLEANUP,
            phase=PHASE_TWIN_MERGE,
        )
        return {
            "dry_run": False,
            "merged": len(pairs),
            "deleted": len(orphan_ids),
            "markets_unlinked": len(losing_markets),
            "link_change_receipts": receipted,
        }
    except Exception as e:
        await db.rollback()
        import traceback

        return {
            "error": str(e),
            "error_type": type(e).__name__,
            "traceback": traceback.format_exc()[-2000:],
            "orphan_ids": orphan_ids[:10],
            "pairs_count": len(pairs),
        }


@router.get("/events/merge-task/{task_id}")
async def check_merge_task(
    task_id: str,
    request: Request,
    secret: str = Query(None),
):
    """Check status of a merge-duplicates background task."""
    _check_admin_secret(secret, request=request)

    from celery.result import AsyncResult
    from app.tasks import celery_app

    result = AsyncResult(task_id, app=celery_app)
    response = {
        "task_id": task_id,
        "state": result.state,
    }
    if result.state == "SUCCESS":
        response["result"] = result.result
    elif result.state == "FAILURE":
        response["error"] = str(result.result)
    return response


@router.post("/merge-events")
async def merge_events_admin(
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Manually trigger the duplicate event merger (runs in non-dry-run mode)."""
    _check_admin_secret(secret, request=request)

    from app.tasks.sports import _merge_duplicate_events_impl

    result = await _merge_duplicate_events_impl(dry_run=False)
    return result


# =============================================================================
# Line Movement Cache
# =============================================================================


@router.delete("/line-movement/cache/{event_id}")
async def clear_line_movement_cache(
    request: Request,
    event_id: int,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Delete cached line movement explanations for an event so they regenerate."""
    _check_admin_destructive(secret, request=request)

    result = await db.execute(
        select(LineMovementAnalysis).where(
            LineMovementAnalysis.event_id == event_id,
            LineMovementAnalysis.analysis_type == "line_movement",
        )
    )
    rows = result.scalars().all()
    for row in rows:
        await db.delete(row)
    await db.commit()

    return {"deleted": len(rows), "event_id": event_id}


# =============================================================================
# Market Lookup
# =============================================================================


@router.get("/market-lookup")
async def market_lookup(
    request: Request,
    secret: str = Query(None),
    ticker: str = Query(None),
    name: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Look up futures markets by external_id prefix or name pattern."""
    _check_admin_secret(secret, request=request)

    query = select(
        FuturesMarket.id,
        FuturesMarket.external_id,
        FuturesMarket.name,
        FuturesMarket.status,
        FuturesMarket.source,
        FuturesMarket.market_tier,
        FuturesMarket.llm_sport_category,
    )
    if ticker:
        query = query.where(FuturesMarket.external_id.ilike(f"{ticker}%"))
    elif name:
        query = query.where(FuturesMarket.name.ilike(f"%{name}%"))
    else:
        raise HTTPException(status_code=400, detail="Provide ticker or name")
    query = query.limit(20)
    result = await db.execute(query)
    return [
        {
            "id": r.id,
            "external_id": r.external_id,
            "name": r.name,
            "status": r.status,
            "source": r.source,
            "tier": r.market_tier,
            "category": r.llm_sport_category,
        }
        for r in result.all()
    ]


# =============================================================================
# Schedule Accuracy
# =============================================================================


@router.get("/schedule/accuracy")
async def schedule_accuracy(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    days: int = Query(30, description="Look back period in days"),
    db: AsyncSession = Depends(get_db),
):
    """Per-sport source coverage for the admin Matching page.

    The calculation is ``_compute_schedule_accuracy``; this route runs it on the
    request clock. The Correctness Console reads the saved copy instead
    (``/schedule/accuracy/cached``, #847).
    """
    _check_admin_secret(secret, request=request, allow_readonly=True)
    return await _compute_schedule_accuracy(db, days=days, now=datetime.now(timezone.utc))


async def _compute_schedule_accuracy(db: AsyncSession, *, days: int, now: datetime) -> dict:
    """Per-sport source coverage over events with ``commence_time >= now - days``.

    The window has NO upper bound: every scheduled future event is counted.

    Two distinct dimensions, kept separate on purpose because they used to be
    conflated (which produced fake "0% Odds API" alarms):

    1. ``sources`` — TRUE source LINKAGE: how many events actually carry each
       source's external id (``external_id``=Odds API, ``espn_id``, ``statpal_fixture_id``).
       This is what "is this event linked to Odds API?" really means. An event can
       (and usually does) link to several sources at once, so these counts overlap.

    2. ``commence_time_sources`` — the distribution of ``commence_time_source``,
       i.e. which single highest-priority source won the race to set the event's
       start time (ESPN > StatPal > Odds API > prediction markets). This is a
       data-provenance audit, NOT a linkage measure: any event ESPN touches shows
       ``commence_time_source='espn'`` even when ``external_id`` is also set, which
       is why reading it as "Odds API coverage" wrongly reports ~0% for every
       ESPN-covered league.
    """
    from app.models import Sport

    cutoff = now - timedelta(days=days)

    # --- Dimension 1: TRUE source linkage (id columns NOT NULL) -------------
    linkage_result = await db.execute(
        select(
            Sport.key,
            func.count(Event.id).label("total"),
            func.count(Event.external_id).label("odds_api"),
            func.count(Event.espn_id).label("espn"),
            func.count(Event.statpal_fixture_id).label("statpal"),
        )
        .join(Sport, Event.sport_id == Sport.id)
        .where(Event.commence_time >= cutoff)
        .group_by(Sport.key)
    )

    sports: dict[str, dict] = {}
    for row in linkage_result.all():
        sports[row.key] = {
            "total": row.total,
            # "sources" = linkage counts (what the UI labels "Odds API / ESPN / StatPal")
            "sources": {
                "odds_api": row.odds_api,
                "espn": row.espn,
                "statpal": row.statpal,
            },
            "commence_time_sources": {},
        }

    # --- Dimension 2: commence_time_source provenance (single value/event) ---
    cts_result = await db.execute(
        select(
            Sport.key,
            Event.commence_time_source,
            func.count(Event.id).label("count"),
        )
        .join(Sport, Event.sport_id == Sport.id)
        .where(Event.commence_time >= cutoff)
        .group_by(Sport.key, Event.commence_time_source)
        .order_by(Sport.key, Event.commence_time_source)
    )
    for row in cts_result.all():
        sport_key = row.key
        if sport_key not in sports:
            sports[sport_key] = {
                "total": 0,
                "sources": {"odds_api": 0, "espn": 0, "statpal": 0},
                "commence_time_sources": {},
            }
        sports[sport_key]["commence_time_sources"][
            row.commence_time_source or "null"
        ] = row.count

    # Reliability rating is based on TRUE Odds API linkage (the sportsbook source
    # that drives event pages), not on who set the commence_time.
    for sport_key, data in sports.items():
        total = data["total"]
        odds_api_count = data["sources"].get("odds_api", 0)
        linked_pct = round(odds_api_count / total * 100, 1) if total > 0 else 0

        if linked_pct >= 80:
            rating = "HIGH"
        elif linked_pct >= 40:
            rating = "MEDIUM"
        else:
            rating = "LOW"

        data["odds_api_linked_pct"] = linked_pct
        data["reliability"] = rating

    # Sort by reliability (LOW first to surface genuine problems)
    reliability_order = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
    sorted_sports = dict(
        sorted(
            sports.items(),
            key=lambda item: (
                reliability_order.get(item[1].get("reliability", "LOW"), 3),
                item[0],
            ),
        )
    )

    return {
        "period_days": days,
        "sports": sorted_sports,
        "summary": {
            "total_sports": len(sorted_sports),
            "high_reliability": sum(
                1 for s in sorted_sports.values() if s.get("reliability") == "HIGH"
            ),
            "medium_reliability": sum(
                1 for s in sorted_sports.values() if s.get("reliability") == "MEDIUM"
            ),
            "low_reliability": sum(
                1 for s in sorted_sports.values() if s.get("reliability") == "LOW"
            ),
        },
    }


# ---------------------------------------------------------------------------
# #847 — the Correctness Console's 14-day sport cards, from saved evidence.
#
# The legacy Matching page reads ``/schedule/accuracy?days=14`` and so runs
# both grouped counts on every request. ``/schedule/accuracy/cached`` reads ONE
# fixed key and never computes. Its writer is
# ``_precompute_admin_schedule_accuracy`` in ``app.tasks.precompute_admin_health``,
# which calls ``_compute_schedule_accuracy`` with days=14 UNCHANGED — same population
# (``commence_time >= as_of - 14 days``, no upper bound), same counts, same
# per-sport grouping and denominators — and saves its payload WHOLE beside the
# clock the window was cut from. That producer is INERT: no task, no beat, no
# caller.
#
# The reader goes through ``app.utils.saved_snapshot_read``: one fixed key,
# one total deadline, a byte bound, typed states, no database dependency, no
# window/refresh input and no write. A miss, an unreadable cache, oversized
# bytes and a snapshot that fails the contract below each answer with their
# own state and carry no numbers — none of them becomes a zero card.
#
# FRESHNESS. No policy has been reviewed, so a hit reports its age from the
# saved ``as_of`` and says ``freshness: "unreviewed"``; a clock in the future
# says ``"unknown"``. Nothing here calls a snapshot fresh.
# ---------------------------------------------------------------------------

SCHEDULE_ACCURACY_CACHE_KEY = "bainluck:admin:schedule_accuracy:14d:v1"
SCHEDULE_ACCURACY_DAYS = 14
SCHEDULE_ACCURACY_SNAPSHOT_VERSION = 1
SCHEDULE_ACCURACY_WINDOW_COLUMN = "events.commence_time"
# Both grouped counts must read ONE database snapshot, so the per-sport source
# counts and the commence-time provenance describe the same events.
SCHEDULE_ACCURACY_ISOLATION = "repeatable read"
# The whole read — client lookup, pool wait, connect, PING, GET and its one
# fast-fail retry — the same budget as the other console readers.
SCHEDULE_ACCURACY_READ_DEADLINE_S = 1.0
# One small object per sport; a real payload is a few KB. This only refuses
# absurd bytes, and the producer refuses to publish anything larger.
SCHEDULE_ACCURACY_MAX_BYTES = 256 * 1024
_SCHEDULE_ACCURACY_FRESHNESS_BASIS = "age_from_as_of_the_window_was_cut_from"
_SCHEDULE_ACCURACY_SOURCES = ("odds_api", "espn", "statpal")
_SCHEDULE_ACCURACY_SPORT_KEYS = frozenset(
    {"total", "sources", "commence_time_sources", "odds_api_linked_pct", "reliability"}
)
_SCHEDULE_ACCURACY_RATINGS = ("HIGH", "MEDIUM", "LOW")


def _exact_dict(value, keys, reason: str) -> dict:
    from app.utils.saved_snapshot_read import SavedPayloadInvalid

    if not isinstance(value, dict) or set(value) != set(keys):
        raise SavedPayloadInvalid(reason)
    return value


def check_schedule_accuracy_snapshot(snapshot) -> datetime:
    """Check a saved snapshot against what the producer writes; return ``as_of``.

    The writer runs this same check before it publishes, so a snapshot that
    reaches a reader has passed it twice. Every type is checked before the value
    is used and every count reconciles; nothing is defaulted.
    """
    from app.utils.saved_snapshot_read import (
        SavedPayloadInvalid,
        in_range,
        is_count,
        is_name,
        parse_aware_timestamp,
    )

    _exact_dict(snapshot, {
        "schema_version", "generated_at", "as_of", "observation_finished_at",
        "window", "transaction", "accuracy",
    }, "invalid_payload")
    version = snapshot["schema_version"]
    if type(version) is not int or version != SCHEDULE_ACCURACY_SNAPSHOT_VERSION:
        raise SavedPayloadInvalid("unsupported_schema_version")
    as_of = parse_aware_timestamp(snapshot["as_of"])
    if snapshot["generated_at"] != snapshot["as_of"]:
        raise SavedPayloadInvalid("invalid_generated_at")
    if parse_aware_timestamp(snapshot["observation_finished_at"]) < as_of:
        raise SavedPayloadInvalid("timestamps_out_of_order")

    window = _exact_dict(
        snapshot["window"], {"column", "days", "start", "start_inclusive", "end"}, "invalid_window"
    )
    if window["column"] != SCHEDULE_ACCURACY_WINDOW_COLUMN \
            or type(window["days"]) is not int or window["days"] != SCHEDULE_ACCURACY_DAYS \
            or window["start_inclusive"] is not True or window["end"] is not None:
        raise SavedPayloadInvalid("invalid_window")
    try:
        start = parse_aware_timestamp(window["start"])
        expected_start = as_of - timedelta(days=SCHEDULE_ACCURACY_DAYS)
    except (SavedPayloadInvalid, OverflowError):
        raise SavedPayloadInvalid("invalid_window") from None
    if start != expected_start:
        raise SavedPayloadInvalid("invalid_window")

    tx = _exact_dict(snapshot["transaction"], {"isolation", "read_only"}, "invalid_transaction")
    if tx["isolation"] != SCHEDULE_ACCURACY_ISOLATION or tx["read_only"] is not True:
        raise SavedPayloadInvalid("invalid_transaction")

    accuracy = _exact_dict(snapshot["accuracy"], {"period_days", "sports", "summary"}, "invalid_accuracy")
    if type(accuracy["period_days"]) is not int or accuracy["period_days"] != SCHEDULE_ACCURACY_DAYS:
        raise SavedPayloadInvalid("invalid_window")
    sports = accuracy["sports"]
    if not isinstance(sports, dict):
        raise SavedPayloadInvalid("invalid_accuracy")
    for name, card in sports.items():
        if not is_name(name):
            raise SavedPayloadInvalid("invalid_sport")
        _exact_dict(card, _SCHEDULE_ACCURACY_SPORT_KEYS, "invalid_sport")
        total = card["total"]
        # One snapshot: a sport appears only because it has events, so a
        # zero-denominator card is a defect here, never a measurement.
        if not is_count(total) or total == 0:
            raise SavedPayloadInvalid("invalid_denominator")
        sources = _exact_dict(card["sources"], _SCHEDULE_ACCURACY_SOURCES, "invalid_sources")
        if not all(is_count(v) for v in sources.values()):
            raise SavedPayloadInvalid("invalid_count")
        if any(v > total for v in sources.values()):
            raise SavedPayloadInvalid("count_exceeds_total")
        provenance = card["commence_time_sources"]
        if not isinstance(provenance, dict) or not provenance \
                or not all(is_name(k) and is_count(v) and v > 0 for k, v in provenance.items()):
            raise SavedPayloadInvalid("invalid_commence_time_sources")
        if sum(provenance.values()) != total:
            raise SavedPayloadInvalid("counts_do_not_reconcile")
        if not in_range(card["odds_api_linked_pct"], 0, 100) \
                or card["reliability"] not in _SCHEDULE_ACCURACY_RATINGS:
            raise SavedPayloadInvalid("invalid_rate")

    summary = _exact_dict(accuracy["summary"], {
        "total_sports", "high_reliability", "medium_reliability", "low_reliability",
    }, "invalid_summary")
    ratings = [card["reliability"] for card in sports.values()]
    if summary != {
        "total_sports": len(sports),
        "high_reliability": ratings.count("HIGH"),
        "medium_reliability": ratings.count("MEDIUM"),
        "low_reliability": ratings.count("LOW"),
    } or not all(type(v) is int for v in summary.values()):
        raise SavedPayloadInvalid("counts_do_not_reconcile")
    return as_of


def _schedule_accuracy_reader_now() -> datetime:
    return datetime.now(timezone.utc)


async def read_schedule_accuracy_saved() -> tuple[int, dict]:
    """The whole saved-only read: ``(http_status, body)``. Never computes.

    The request clock only ages the saved snapshot; nothing is written back.
    """
    from app.utils.saved_snapshot_read import (
        SavedPayloadInvalid,
        SavedReadError,
        read_first_saved,
        saved_reader_response,
        strict_loads,
    )

    def respond(status, state, reason, **kw):
        return saved_reader_response(
            status, state, reason,
            freshness_basis=_SCHEDULE_ACCURACY_FRESHNESS_BASIS,
            max_bytes=SCHEDULE_ACCURACY_MAX_BYTES, **kw,
        )

    try:
        found = await read_first_saved(
            (SCHEDULE_ACCURACY_CACHE_KEY,), deadline_s=SCHEDULE_ACCURACY_READ_DEADLINE_S
        )
    except SavedReadError as exc:
        return respond(503, "error", exc.code)
    if found.key is None:
        return respond(202, "miss", "no_saved_snapshot")
    served = {"served_key": found.key, "served_from": "primary", "saved_bytes": found.size}
    if found.size > SCHEDULE_ACCURACY_MAX_BYTES:
        return respond(503, "oversized", "saved_snapshot_exceeds_read_bound", **served)
    try:
        snapshot = strict_loads(found.raw)
        as_of = check_schedule_accuracy_snapshot(snapshot)
    except SavedPayloadInvalid as exc:
        return respond(503, "malformed", exc.reason, **served)

    age = (_schedule_accuracy_reader_now() - as_of).total_seconds()
    if age < 0:
        freshness, reason = "unknown", "generated_at_in_future"
    else:
        freshness, reason = "unreviewed", "saved_snapshot"
    return respond(200, "hit", reason, payload=snapshot, age_seconds=age,
                   freshness=freshness, **served)


@router.get("/schedule/accuracy/cached")
async def schedule_accuracy_cached(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """#847: the 14-day sport cards from the saved snapshot ONLY.

    The full legacy ``/schedule/accuracy?days=14`` payload under ``payload.
    accuracy``, with the window and clock it was computed on. A miss is 202; an
    unreadable cache, oversized bytes or a snapshot that fails the contract is
    503 — each with its own ``cache_state``/``reason``. Deliberately NO
    ``Depends(get_db)``, no ``days``/``refresh`` input and no inline fallback.
    """
    _check_admin_secret(secret, request=request, allow_readonly=True)

    from fastapi.responses import JSONResponse

    status, body = await read_schedule_accuracy_saved()
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})
