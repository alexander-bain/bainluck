"""Kickoff Live Activity push-to-start dispatcher (#13052 / 254-A / 178-B).

Queries live games pinned by at least one phone carrying `la_start_token`
(`push_devices`), builds APNs `event: "start"` pushes from the canonical event
detail projection, enforces once-per-(device, event) dedup, routes each device
to its `apns_env` (`production` or `sandbox`), and clears dead tokens on APNs 410.

No token or secret is ever logged or included in returned counters.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Awaitable, Callable, Protocol
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.activitykit import ActivityKitRegistration
from app.models.models import Event
from app.models.push_device import PushDevice
from app.services.activitykit_apns import APNsResult, ActivityKitAPNsTransport
from app.services.push_audience import (
    StartTarget,
    event_has_pinned_device,
    forget_token,
    kickoff_plan,
)
from app.utils.activitykit_delivery_state import DeliveryCommand
from app.utils.activitykit_payload import ActivityKitPayloadError
from app.utils.activitykit_projection import project_activitykit_snapshot
from app.utils.game_alert_title import alert_team_locations
from app.utils.activitykit_start_payload import build_activitykit_start

logger = logging.getLogger(__name__)

_DEVICES = PushDevice.__table__
_REG = ActivityKitRegistration.__table__

#: Only consider live games whose scheduled start is within this window so an
#: old stuck-live row never fires phantom kickoff pushes days later.
KICKOFF_LOOKBACK = timedelta(hours=6)
#: Allow slight early-live transitions where a game goes live a few minutes before scheduled tip.
KICKOFF_LEAD = timedelta(minutes=15)
#: A pinned game that has not started is asked about at its score source from this
#: long before its scheduled start until this long after it (#14347). A later start
#: is found by the ordinary score pass.
TIP_OFF_LEAD = timedelta(minutes=2)
TIP_OFF_WAIT = timedelta(minutes=15)
#: Once-per-(device, event) dedup TTL in Redis.
DEDUP_TTL_SECONDS = 24 * 3600
#: Maximum live candidate events scanned per 30 s beat.
MAX_EVENTS_PER_BEAT = 50


class StartDedupStore(Protocol):
    """Atomic once-per-(device, event) claim; releases only on transient APNs retry."""

    async def claim(self, event_id: int, device_id: UUID, ttl_seconds: int) -> bool: ...
    async def release(self, event_id: int, device_id: UUID) -> None: ...


class RedisStartDedupStore:
    """Bounded Redis NX+EX dedup backed by the shared process pool."""

    def __init__(self, client_factory=None) -> None:
        self._client_factory = client_factory

    def _client(self):
        if self._client_factory is not None:
            return self._client_factory()
        from app.tasks.redis_state import get_redis_client

        return get_redis_client()

    @staticmethod
    def key(event_id: int, device_id: UUID) -> str:
        return f"ak:start:{event_id}:{device_id}"

    async def claim(self, event_id: int, device_id: UUID, ttl_seconds: int) -> bool:
        k = self.key(event_id, device_id)

        def _set():
            return bool(self._client().set(k, "1", nx=True, ex=ttl_seconds))

        return await asyncio.to_thread(_set)

    async def release(self, event_id: int, device_id: UUID) -> None:
        k = self.key(event_id, device_id)

        def _del():
            self._client().delete(k)

        await asyncio.to_thread(_del)


class StartTransportFactory(Protocol):
    def for_env(self, apns_env: str) -> ActivityKitAPNsTransport: ...
    async def aclose(self) -> None: ...


class EnvAPNsTransportPool:
    """Lazily holds up to two HTTP/2 APNs transports: production and sandbox."""

    def __init__(self, bundle_id: str, timeout_seconds: float = 10.0) -> None:
        self._bundle_id = bundle_id
        self._timeout = timeout_seconds
        self._transports: dict[str, ActivityKitAPNsTransport] = {}

    def for_env(self, apns_env: str) -> ActivityKitAPNsTransport:
        env = "sandbox" if apns_env == "sandbox" else "production"
        transport = self._transports.get(env)
        if transport is None:
            transport = ActivityKitAPNsTransport(
                bundle_id=self._bundle_id,
                environment=env,
                timeout_seconds=self._timeout,
            )
            self._transports[env] = transport
        return transport

    async def aclose(self) -> None:
        for transport in self._transports.values():
            await transport.aclose()
        self._transports.clear()


@dataclass(frozen=True)
class StartDispatchSummary:
    events_scanned: int = 0
    events_matched: int = 0
    attempted: int = 0
    accepted: int = 0
    skipped_dedup: int = 0
    skipped_active: int = 0
    token_forgotten: int = 0
    retryable: int = 0
    rejected: int = 0
    title_not_fitted: int = 0

    @property
    def events_truncated(self) -> int:
        return max(0, self.events_matched - self.events_scanned)

    def as_dict(self) -> dict[str, int | str]:
        if self.rejected > 0 and self.accepted == 0:
            terminal = "failed"
        elif self.events_truncated > 0 or self.rejected > 0:
            terminal = "partial"
        else:
            terminal = "ok"
        return {
            "status": terminal,
            "terminal": terminal,
            "events_scanned": self.events_scanned,
            "events_matched": self.events_matched,
            "events_truncated": self.events_truncated,
            "attempted": self.attempted,
            "accepted": self.accepted,
            "skipped_dedup": self.skipped_dedup,
            "skipped_active": self.skipped_active,
            "token_forgotten": self.token_forgotten,
            "retryable": self.retryable,
            "rejected": self.rejected,
            "title_not_fitted": self.title_not_fitted,
        }


async def _canonical_detail_reader(db: AsyncSession, event_id: int) -> dict:
    from app.routes.events import build_event_detail_uncoalesced

    return await build_event_detail_uncoalesced(db, event_id, include_alert_locations=True)


def build_kickoff_event_ids_query(*, now: datetime, limit: int = MAX_EVENTS_PER_BEAT):
    """Build the bounded query for live events pinned by any push-to-start device.

    Ordered newest-live first (``commence_time DESC, id DESC``) so when more
    than ``limit`` live games are truly pinned, a start push goes to the game
    that went live most recently rather than queuing behind hours-old slates.
    """
    return _pinned_event_ids_query(
        "live", now - KICKOFF_LOOKBACK, now + KICKOFF_LEAD, limit
    )


def build_tip_off_event_ids_query(*, now: datetime, limit: int = MAX_EVENTS_PER_BEAT):
    """The same pinned games around their scheduled start, still marked scheduled."""
    return _pinned_event_ids_query(
        "scheduled", now - TIP_OFF_WAIT, now + TIP_OFF_LEAD, limit
    )


def _pinned_event_ids_query(
    status: str, window_start: datetime, window_end: datetime, limit: int
):
    has_device_start_pin = event_has_pinned_device(
        _DEVICES.c.la_start_token.is_not(None),
        _DEVICES.c.platform != "appclip",
    )
    return (
        select(Event.id)
        .where(
            Event.status == status,
            Event.commence_time.is_not(None),
            Event.commence_time >= window_start,
            Event.commence_time <= window_end,
            has_device_start_pin,
        )
        .order_by(Event.commence_time.desc(), Event.id.desc())
        .limit(limit)
    )


async def refresh_games_at_tip_off(
    sessions: async_sessionmaker[AsyncSession],
    score_refresher: Callable[[list[int]], Awaitable[dict]],
    *,
    now: datetime,
) -> int:
    """Ask the score source now whether a pinned game has started (#14347).

    A card starts only for a game marked live, and the ordinary score pass marks it
    one to three minutes after the first play. Nothing is asked when no pinned game
    is near its start, and a failed answer leaves the pass as it was.
    """
    try:
        async with sessions() as db:
            rows = await db.execute(build_tip_off_event_ids_query(now=now))
            event_ids = [row[0] for row in rows.all()]
        if event_ids:
            await score_refresher(event_ids)
        return len(event_ids)
    except Exception as exc:
        logger.warning("activitykit_tip_off_refresh_failed %s", type(exc).__name__)
        return 0


async def find_kickoff_event_candidates(
    db: AsyncSession, *, now: datetime, limit: int = MAX_EVENTS_PER_BEAT
) -> tuple[list[int], int]:
    """Return ``(event_ids, total_matched_before_limit)`` for live pinned games."""
    query = build_kickoff_event_ids_query(now=now, limit=limit).add_columns(
        func.count().over().label("total_matched")
    )
    rows = (await db.execute(query)).all()
    if not rows:
        return [], 0
    return [row[0] for row in rows], int(rows[0][1])


async def find_kickoff_event_ids(
    db: AsyncSession, *, now: datetime, limit: int = MAX_EVENTS_PER_BEAT
) -> list[int]:
    """Return live event IDs within the kickoff window that at least one phone with
    `la_start_token` has pinned (directly on `push_devices` or via signed-in `user_pins`).
    """
    event_ids, _matched = await find_kickoff_event_candidates(
        db, now=now, limit=limit
    )
    return event_ids


async def _active_device_ids_for_event(
    db: AsyncSession, event_id: int, device_ids: list[UUID], *, now: datetime
) -> set[UUID]:
    """Devices that already hold an active Live Activity registration for this event."""
    if not device_ids:
        return set()
    rows = await db.execute(
        select(_REG.c.device_id).where(
            _REG.c.event_id == event_id,
            _REG.c.device_id.in_(device_ids),
            _REG.c.is_active.is_(True),
            _REG.c.expires_at > now,
        )
    )
    return {d for d in rows.scalars().all() if d is not None}


def _aware_utc_clock(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("An aware clock is required")
    return value.astimezone(timezone.utc)


async def dispatch_kickoff_starts(
    sessions: async_sessionmaker[AsyncSession],
    transports: StartTransportFactory,
    provider_token: Callable[[], Awaitable[str]],
    dedup: StartDedupStore,
    *,
    now: datetime | None = None,
    clock_fn: Callable[[], datetime] | None = None,
    min_app_version: str | None = "1.0.8",
    detail_reader: Callable[[AsyncSession, int], Awaitable[dict]] | None = None,
    candidate_finder: (
        Callable[[AsyncSession, datetime], Awaitable[list[int] | tuple[list[int], int]]]
        | None
    ) = None,
    score_refresher: Callable[[list[int]], Awaitable[dict]] | None = None,
) -> StartDispatchSummary:
    """One bounded sweep of live pinned games that should auto-start Live Activities."""
    if now is not None:
        clock = _aware_utc_clock(now)
    elif clock_fn is not None:
        clock = _aware_utc_clock(clock_fn())
    else:
        clock = datetime.now(timezone.utc)

    reader = detail_reader or _canonical_detail_reader

    if score_refresher is not None:
        await refresh_games_at_tip_off(sessions, score_refresher, now=clock)

    async with sessions() as db:
        if candidate_finder is not None:
            found = await candidate_finder(db, clock)
            if isinstance(found, tuple):
                event_ids, events_matched = found
            else:
                event_ids = list(found)
                events_matched = len(event_ids)
        else:
            event_ids, events_matched = await find_kickoff_event_candidates(
                db, now=clock
            )

    if events_matched > len(event_ids):
        logger.warning(
            "activitykit_start_dispatch truncated live candidates: scanned=%d matched=%d truncated=%d",
            len(event_ids),
            events_matched,
            events_matched - len(event_ids),
        )

    if not event_ids:
        return StartDispatchSummary(events_scanned=0, events_matched=events_matched)

    attempted = accepted = skipped_dedup = skipped_active = 0
    token_forgotten = retryable = rejected = title_not_fitted = 0

    for event_id in event_ids:
        async with sessions() as db:
            # Page through every eligible StartTarget for this event.
            targets: list[StartTarget] = []
            cursor: UUID | None = None
            while True:
                plan = await kickoff_plan(
                    db,
                    event_id,
                    now=clock,
                    min_app_version=min_app_version,
                    after=cursor,
                )
                targets.extend(plan.start)
                if plan.next_after is None:
                    break
                cursor = plan.next_after

            if not targets:
                continue

            active_devices = await _active_device_ids_for_event(
                db, event_id, [t.device_id for t in targets], now=clock
            )
            detail = await reader(db, event_id)
            snapshot = project_activitykit_snapshot(detail)
            locations = alert_team_locations(detail)
            if snapshot.lifecycle != "live":
                continue

        if clock_fn is not None:
            send_at = _aware_utc_clock(clock_fn())
        elif now is None:
            send_at = max(clock, datetime.now(timezone.utc))
        else:
            send_at = clock

        # Send APNs start pushes outside the DB read transaction.
        jwt_token = await provider_token()
        for target in targets:
            if target.device_id in active_devices:
                skipped_active += 1
                continue
            try:
                push = build_activitykit_start(
                    snapshot,
                    sent_at=send_at,
                    input_push_token=target.input_push_token,
                    priority="10",
                    locations=locations,
                )
            except ActivityKitPayloadError as exc:
                logger.warning(
                    "activitykit_start_refused event_id=%s reason=%s",
                    event_id,
                    str(exc),
                )
                rejected += 1
                continue

            claimed = await dedup.claim(event_id, target.device_id, DEDUP_TTL_SECONDS)
            if not claimed:
                skipped_dedup += 1
                continue

            command = DeliveryCommand(
                command_id=f"start:{event_id}:{target.device_id}",
                # DeliveryCommand.kind only distinguishes non-terminal vs terminal/stop;
                # APNs reads `"event": "start"` from `push.body`.
                kind="update",
                push=push,
            )
            attempted += 1
            title_not_fitted += int(push.title_not_fitted)
            try:
                result: APNsResult = await transports.for_env(target.apns_env).send(
                    command,
                    activity_token=target.token,
                    provider_token=jwt_token,
                )
            except Exception as exc:
                # Gotcha #42: isolate per-device transport failures and release the dedup
                # claim so later targets still dispatch and this device retries on next beat.
                logger.info(
                    "activitykit_start_sent event_id=%s device_id=%s env=%s outcome=retry_exception reason=%s",
                    event_id,
                    target.device_id,
                    target.apns_env,
                    type(exc).__name__,
                )
                retryable += 1
                await dedup.release(event_id, target.device_id)
                continue
            logger.info(
                "activitykit_start_sent event_id=%s device_id=%s env=%s outcome=%s reason=%s",
                event_id,
                target.device_id,
                target.apns_env,
                result.outcome,
                result.reason,
            )
            if result.outcome == "accepted":
                accepted += 1
            elif result.outcome == "unavailable":
                # APNs 410: token no longer registered on this phone.
                async with sessions() as db:
                    changed = await forget_token(db, "la_start_token", target.token)
                    await db.commit()
                    if changed:
                        token_forgotten += changed
            elif result.outcome == "retry":
                retryable += 1
                # Release dedup so the next 30 s beat retries this device cleanly.
                await dedup.release(event_id, target.device_id)
            else:
                rejected += 1

    return StartDispatchSummary(
        events_scanned=len(event_ids),
        events_matched=events_matched,
        attempted=attempted,
        accepted=accepted,
        skipped_dedup=skipped_dedup,
        skipped_active=skipped_active,
        token_forgotten=token_forgotten,
        retryable=retryable,
        rejected=rejected,
        title_not_fitted=title_not_fitted,
    )
