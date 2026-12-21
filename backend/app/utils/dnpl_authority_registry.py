"""Namespace-bound producer adapter over the existing reservation ledger.

One instance has one immutable ready authority. No rebinding, seed/reset or
implicit activation. Construct only from a fresh primary sample; pre-sample
observations cannot create preview chains in the recovered domain.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import os
import re
from typing import Any, Optional

from app.services.dnpl_authority import Authority
from app.utils.blend_preview import (
    LedgerRegistry,
    LEDGER_TTL_TOKEN,
    _basis_observation_time,
    _ledger_text,
    carry_selection,
    long_suspended,
    observe_publication,
    recompose_traced,
)
from app.utils.dnpl_authority_transport import encode_preview
from app.utils.dnpl_redis_authority import (
    GUARDED_LEDGER_SCRIPT,
    guard_token,
    namespace_keys,
)


@dataclass(frozen=True)
class AuthorityTicket:
    authority: Authority
    source: str
    owner: int
    barrier: int

    def __str__(self):
        return str(self.barrier)


class AuthorityLedgerRegistry(LedgerRegistry):
    def __init__(
        self,
        *,
        authority: Authority | None = None,
        observed_after: datetime | None = None,
        **kwargs
    ):
        super().__init__(**kwargs)
        self._authority = None
        self._observed_after = None
        self._halted = False
        self._halt_reason: str | None = None
        if authority is not None:
            self._bind(authority, observed_after)
        elif observed_after is not None:
            raise ValueError("observation floor requires authority")

    def _bind(self, authority, observed_after):
        if self._authority is not None:
            raise ValueError("existing registry cannot change authority")
        if (
            authority.state != "ready"
            or not isinstance(observed_after, datetime)
            or observed_after.tzinfo is None
        ):
            raise ValueError(
                "ready primary authority and aware database clock required"
            )
        if authority.policy_fingerprint != self.policy.fingerprint:
            raise ValueError("ready authority reservation policy mismatch")
        self._authority = authority
        self._observed_after = observed_after

    async def bind_primary(self, store):
        # Caller holds the existing shared claim lock. No registry replacement
        # can relabel old operations or pending buffers as a new domain.
        if self._authority is None:
            authority, sampled_at = await store.read_for_producer()
            self._bind(authority, sampled_at)

    @classmethod
    async def from_primary(cls, store, **kwargs):
        authority, sampled_at = await store.read_for_producer()
        return cls(authority=authority, observed_after=sampled_at, **kwargs)

    @property
    def authority(self):
        return self._authority

    @property
    def is_halted(self) -> bool:
        return self._halted

    @property
    def halt_reason(self) -> str | None:
        return self._halt_reason

    def _ticket_matches(self, ticket, source):
        return (
            isinstance(ticket, AuthorityTicket)
            and ticket.authority == self.authority
            and ticket.source == source
            and ticket.owner == self.claims.get(source)
        )

    def _bind_op(self, op):
        if op is None:
            return None
        return {
            **op,
            "_dnpl_authority": self.authority,
            "owner": self.claims.get(op["source"]),
        }

    async def read_ticket(self, call, source, **kwargs):
        ticket, candidates = await super().read_ticket(call, source, **kwargs)
        return (
            None
            if ticket is None
            else AuthorityTicket(self.authority, source, self.claims[source], ticket)
        ), candidates

    async def capacity_ticket(self, call, source, **kwargs):
        ticket, candidates, idle, when = await super().capacity_ticket(
            call, source, **kwargs
        )
        return (
            (
                None
                if ticket is None
                else AuthorityTicket(
                    self.authority, source, self.claims[source], ticket
                )
            ),
            candidates,
            idle,
            when,
        )

    def _ticket_after(self, ticket, acknowledged):
        # Only the barrier counts retirements. Authority, source and owner stay
        # the ticket's own, so the advanced ticket binds the same domain.
        return replace(ticket, barrier=ticket.barrier + acknowledged)

    def _drop(self, source, reason):
        # Counted for the per-minute preview receipt only.
        key = (source, reason)
        self.refusal_counts[key] = self.refusal_counts.get(key, 0) + 1
        return []

    def propose(self, event_id, source, **kwargs):
        if self._halted:
            return self._drop(source, "local_halted")
        if source not in self.claims:
            return self._drop(source, "local_unclaimed")
        if long_suspended(kwargs.get("event")):
            # #10090: retired by the capacity pass (`_preview_retirable_row`);
            # a re-admission would churn the global barrier again.
            return self._drop(source, "local_suspended_old")
        observed = _basis_observation_time(kwargs.get("observed_basis"))
        if observed is None or observed <= self._observed_after:
            return self._drop(source, "local_before_floor")
        ticket = getattr(kwargs["event"], "preview_read_ticket", None)
        if not self._ticket_matches(ticket, source):
            return self._drop(source, "local_ticket")
        return [self._bind_op(op) for op in super().propose(event_id, source, **kwargs)]

    def _settle_op(self, *args, **kwargs):
        return self._bind_op(super()._settle_op(*args, **kwargs))

    def terminal_read(self, event_id, source, rev, ticket):
        if not self._ticket_matches(ticket, source):
            return None
        return self._bind_op(
            {
                "ledger_op": "terminal",
                "event_id": event_id,
                "source": source,
                "ctx_rev": rev,
                "read_ticket": ticket,
            }
        )

    def retire_read(self, event_id, source, rev, ticket, **kwargs):
        if not self._ticket_matches(ticket, source):
            return None
        return self._bind_op(
            super().retire_read(event_id, source, rev, ticket, **kwargs)
        )

    def retire_missing(self, event_id, source, ticket):
        if not self._ticket_matches(ticket, source):
            return None
        return self._bind_op(super().retire_missing(event_id, source, ticket))

    def retire_idle(self, event_id, source, rev, ticket, deadline_ms):
        if not self._ticket_matches(ticket, source):
            return None
        return self._bind_op(
            super().retire_idle(event_id, source, rev, ticket, deadline_ms)
        )

    def classify(self, event_id, source, event, rev, ticket):
        if not self._ticket_matches(ticket, source):
            return None
        return self._bind_op(super().classify(event_id, source, event, rev, ticket))

    async def _guarded_call(self, call, source, owner, *argv):
        if self._halted:
            return ["authority_stopped"]
        if self.authority is None:
            return ["authority_unavailable"]
        keys = namespace_keys(self.authority)
        reply = await call(
            "EVAL",
            GUARDED_LEDGER_SCRIPT,
            len(keys),
            *keys,
            guard_token(self.authority),
            self.authority.redis_run_id,
            self.authority.redis_master_replid,
            source,
            str(owner),
            self.policy.fingerprint,
            *("" if a is None else str(a) for a in argv)
        )
        result = [_ledger_text(item) for item in reply]
        if result[0] in {
            "identity_changed",
            "guard_refused",
            "guard_lost",
            "dirty_result",
            "lost",
            "lost_admission",
            "policy_mismatch",
        }:
            self._halted = True
            self._halt_reason = result[0]
        return result

    async def _eval(self, call, *argv: Any):
        op, source = argv[:2]
        if op == "revoke":
            raise ValueError("v3 revoke requires its originating source")
        owner = "0" if op == "claim" else self.claims.get(source, "0")
        values = list(argv)
        if op == "publish":
            values[8] = encode_preview(self.authority, json.loads(values[8]))
        return await self._guarded_call(call, source, owner, *values)

    async def _mutate(self, op, call, stats, outcome=None):
        if (
            not isinstance(op, dict)
            or op.get("_dnpl_authority") != self.authority
            or op.get("owner") != self.claims.get(op.get("source"))
            or self._halted
        ):
            stats["authority_refused"] = stats.get("authority_refused", 0) + 1
            if outcome is not None:
                outcome.append("authority_refused")
            return []
        frames = await super()._mutate(op, call, stats, outcome)
        return [
            {
                **frame,
                "_dnpl_authority": self.authority,
                "_dnpl_source": op["source"],
                "_dnpl_owner": op["owner"],
            }
            for frame in frames
        ]

    async def _publish(self, frame, call, channel, stats, retries=2, observe=None):
        source = frame.get("_dnpl_source")
        if (
            frame.get("_dnpl_authority") != self.authority
            or source not in self.claims
            or frame.get("_dnpl_owner") != self.claims[source]
            or self._halted
        ):
            stats["authority_refused"] = stats.get("authority_refused", 0) + 1
            if observe is not None:
                observe_publication(
                    observe,
                    {key: value for key, value in frame.items() if not key.startswith("_")},
                    frame.get("_ledger"), ("local_authority_refused",),
                )
            return
        clean = {
            key: value for key, value in frame.items() if not key.startswith("_dnpl_")
        }
        if clean["preview"]["kind"] == "revoke":
            meta = clean.pop("_ledger")
            result = await self._guarded_call(
                call,
                source,
                self.claims[source],
                "revoke",
                channel(clean["event_id"]),
                encode_preview(self.authority, clean),
            )
            observe_publication(observe, clean, meta, result)
            if result[0] == "published":
                stats["revoked"] = stats.get("revoked", 0) + 1
            else:
                stats["authority_refused"] = stats.get("authority_refused", 0) + 1
            return
        meta = clean.pop("_ledger")
        payload = json.dumps(clean)
        if clean.get("source") != source or payload.count(LEDGER_TTL_TOKEN) != 1:
            stats["authority_refused"] = stats.get("authority_refused", 0) + 1
            observe_publication(observe, clean, meta, ("local_authority_refused",))
            return
        argv = [
            source,
            self.claims[source],
            clean["event_id"],
            " ".join(self.sources),
            meta["gen"],
            meta["seq"],
            channel(clean["event_id"]),
            payload,
        ]
        for name, owner, expires in meta["contributors"]:
            argv.extend((name, owner, expires))
        result = await self._eval(call, "publish", *argv)
        observe_publication(observe, clean, meta, result)
        if result[0] == "published":
            stats["published"] = stats.get("published", 0) + 1
        elif result[0] == "contributor" and retries > 0:
            stats["ledger_recomposed"] = stats.get("ledger_recomposed", 0) + 1
            sync = self._bind_op(recompose_traced(meta,
                {
                    "ledger_op": "settle",
                    "mode": "sync",
                    "event_id": clean["event_id"],
                    "source": source,
                    "through": None,
                    "reason": "expired",
                    "base_rev": None,
                    "base": None,
                }
            ))
            for fresh in carry_selection(meta, await self._mutate(sync, call, stats)):
                await self._publish(fresh, call, channel, stats, retries - 1, observe)
        elif result[0] in ("stale", "terminal"):
            stats["ledger_superseded"] = stats.get("ledger_superseded", 0) + 1
        else:
            self._refusal(stats, result[0], "publish", source, clean["event_id"])

    async def prepare(self, items, call, stats):
        # Refused maintenance builders may return None; they authorize no call.
        return await super().prepare(
            [item for item in items if item is not None], call, stats
        )


PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX = "bainluck:preview_authority_stopped:"
PREVIEW_AUTHORITY_HEALTH_TTL_S = 300
PREVIEW_AUTHORITY_LIVE_KEY_PREFIX = "bainluck:preview_authority_live:"
PREVIEW_AUTHORITY_LIVE_TTL_S = 180
PREVIEW_MONITOR_STATE_REDIS_KEY = "bainluck:dnpl_alert_monitor:state"
PREVIEW_AUTHORITY_MAX_FUTURE_SKEW_S = 5.0
PREVIEW_AUTHORITY_MARKER_TIMEOUT_S = 0.5
PREVIEW_AUTHORITY_HEALTH_SOURCES = ("kalshi", "polymarket")
ALLOWED_HALT_REASONS: frozenset[str] = frozenset(
    {
        "identity_changed",
        "guard_refused",
        "guard_lost",
        "dirty_result",
        "lost",
        "lost_admission",
        "policy_mismatch",
        "authority_stopped",
    }
)
ALLOWED_MONITOR_ALERT_CATEGORIES: frozenset[str] = frozenset(
    {
        "active_market_silence",
        "preview_errors",
        "authority_refused",
        "explicit_stop",
        "both_sources_stopped",
        "single_source_stopped",
        "failed_reconnect",
        "committed_only_fallback",
        "conflict_stop_outlasts_live",
        "frozen_counter",
        "silent_worker",
        "missing_receipt",
        "stale_receipt",
        "unavailable_evidence",
        "unconfirmed_recovery",
        "stale_recovery_marker",
    }
)
ALLOWED_MONITOR_ALERT_REASONS: frozenset[str] = ALLOWED_HALT_REASONS | frozenset(
    {
        "active_markets_without_live_blend",
        "recovery_requires_post_outage_live_blend",
        "fresh_receipt_preview_errors",
        "fresh_receipt_authority_refused",
        "committed_without_preview",
        "unseen_receipt_failure",
        "counter_or_marker_stale",
        "no_fresh_live_marker",
        "no_fresh_live_marker_or_receipt",
        "minute_receipt_missing_or_invalid",
        "minute_receipt_stale",
        "missing_source_health",
        "recovery_requires_bound_positive_publish",
        "no_post_outage_evidence",
    }
)


def sanitize_halt_reason(reason: Optional[str]) -> str:
    """Allow-list halt reasons so arbitrary strings can never reach /api/health (#6404)."""
    if isinstance(reason, str) and reason in ALLOWED_HALT_REASONS:
        return reason
    return "authority_stopped"


def build_preview_authority_stopped_marker(
    source: str,
    reason: Optional[str],
    *,
    dyno: Optional[str] = None,
    reported_at: Optional[str] = None,
) -> Optional[tuple[str, str, int]]:
    """Build ``(key, json_payload, ttl_s)`` for an async stopped-preview marker (#14652)."""
    if source not in PREVIEW_AUTHORITY_HEALTH_SOURCES:
        return None
    payload = {
        "stop_reported": True,
        "source": source,
        "reason": sanitize_halt_reason(reason),
        "dyno": dyno if dyno is not None else (os.getenv("DYNO") or None),
        "reported_at": reported_at or datetime.now(timezone.utc).isoformat(),
    }
    return (
        f"{PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX}{source}",
        json.dumps(payload),
        PREVIEW_AUTHORITY_HEALTH_TTL_S,
    )


def build_preview_authority_live_marker(
    source: str,
    incarnation: int,
    frames_published_total: int,
    last_frame_published_at: datetime,
) -> Optional[tuple[str, str, int]]:
    """Build expiring evidence of a ready producer's acknowledged frames."""
    if source not in PREVIEW_AUTHORITY_HEALTH_SOURCES or frames_published_total < 1:
        return None
    return (
        f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{source}",
        json.dumps({
            "bound": True,
            "authority_state": "ready",
            "incarnation": incarnation,
            "frames_published_total": frames_published_total,
            "last_frame_published_at": last_frame_published_at.isoformat(),
            "dyno": _live_marker_dyno(os.getenv("DYNO")),
        }),
        PREVIEW_AUTHORITY_LIVE_TTL_S,
    )


def _live_marker_dyno(value: Any) -> Optional[str]:
    if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,39}\.\d{1,8}", value):
        return value
    return None


def _read_health_marker(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, (str, bytes)):
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _marker_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def _read_monitor_alert_summary(raw_state: Any) -> Optional[dict[str, Any]]:
    """Allow-listed read-only summary of persisted monitor alert state (#6404 / #4196)."""
    doc = _read_health_marker(raw_state)
    if doc is None or not isinstance(doc.get("active_outage"), bool):
        return None
    updated_at = _marker_time(doc.get("state_updated_at"))
    if doc["active_outage"] is False:
        return {
            "active": False,
            "category": None,
            "reason": None,
            "opened_at": None,
            "updated_at": updated_at.isoformat() if updated_at is not None else None,
            "sources": [],
        }
    raw_cat = doc.get("alert_category") if isinstance(doc.get("alert_category"), str) else doc.get("outage_category")
    category = raw_cat if isinstance(raw_cat, str) and raw_cat in ALLOWED_MONITOR_ALERT_CATEGORIES else "alert"
    raw_reason = doc.get("alert_reason") if isinstance(doc.get("alert_reason"), str) else doc.get("outage_reason")
    reason = raw_reason if isinstance(raw_reason, str) and raw_reason in ALLOWED_MONITOR_ALERT_REASONS else None
    opened_at = _marker_time(doc.get("outage_opened_at"))
    alert_sources: list[str] = []
    raw_alert_sources = doc.get("alert_sources")
    if isinstance(raw_alert_sources, list):
        alert_sources = sorted(
            {
                part.strip()
                for part in raw_alert_sources
                if isinstance(part, str) and part.strip() in PREVIEW_AUTHORITY_HEALTH_SOURCES
            }
        )
    else:
        fp = doc.get("outage_fingerprint")
        if isinstance(fp, str) and ":" in fp:
            _, raw_sources = fp.split(":", 1)
            alert_sources = sorted(
                {
                    part.strip()
                    for part in raw_sources.split(",")
                    if part.strip() in PREVIEW_AUTHORITY_HEALTH_SOURCES
                }
            )
    return {
        "active": True,
        "category": category,
        "reason": reason,
        "opened_at": opened_at.isoformat() if opened_at is not None else None,
        "updated_at": updated_at.isoformat() if updated_at is not None else None,
        "sources": alert_sources,
    }


def read_preview_authority_health(
    redis_client,
    *,
    now: Optional[datetime] = None,
    future_live_out: Optional[dict[str, datetime]] = None,
    include_monitor_alert: bool = True,
) -> Optional[dict[str, Any]]:
    """Read stop reports, recent publication evidence, and optional monitor alert state in one MGET."""
    if redis_client is None:
        return None
    keys = [
        f"{prefix}{src}"
        for prefix in (PREVIEW_AUTHORITY_HEALTH_KEY_PREFIX, PREVIEW_AUTHORITY_LIVE_KEY_PREFIX)
        for src in PREVIEW_AUTHORITY_HEALTH_SOURCES
    ]
    if include_monitor_alert:
        keys.append(PREVIEW_MONITOR_STATE_REDIS_KEY)
    try:
        raw_values = redis_client.mget(keys)
    except Exception:
        return None

    now = now or datetime.now(timezone.utc)
    sources = {}
    stop_reported = False
    source_count = len(PREVIEW_AUTHORITY_HEALTH_SOURCES)
    raw_stops = raw_values[:source_count]
    raw_lives = raw_values[source_count : 2 * source_count]
    raw_monitor = (
        raw_values[2 * source_count]
        if include_monitor_alert and len(raw_values) > 2 * source_count
        else None
    )
    for src, raw_stop, raw_live in zip(
        PREVIEW_AUTHORITY_HEALTH_SOURCES, raw_stops, raw_lives,
        strict=True,
    ):
        stop = _read_health_marker(raw_stop)
        live = _read_health_marker(raw_live) or {}
        published_at = _marker_time(live.get("last_frame_published_at"))
        incarnation = live.get("incarnation")
        count = live.get("frames_published_total")
        raw_age_s = (now - published_at).total_seconds() if published_at is not None else None
        age_s = max(0.0, raw_age_s) if raw_age_s is not None else None
        if (
            future_live_out is not None
            and published_at is not None
            and raw_age_s is not None
            and raw_age_s < -PREVIEW_AUTHORITY_MAX_FUTURE_SKEW_S
        ):
            future_live_out[src] = published_at
        recent = (
            live.get("bound") is True and live.get("authority_state") == "ready"
            and type(incarnation) is int and incarnation >= 0
            and type(count) is int and count > 0 and published_at is not None
            and raw_age_s is not None
            and raw_age_s >= -PREVIEW_AUTHORITY_MAX_FUTURE_SKEW_S
            and age_s is not None and age_s <= PREVIEW_AUTHORITY_LIVE_TTL_S
        )
        source = {
            "bound": recent,
            "authority_state": "ready" if recent else "unknown",
            "incarnation": incarnation if recent else None,
            "frames_published_total": count if recent else 0,
            "last_frame_published_at": published_at.isoformat() if recent else None,
            "last_frame_age_s": age_s if recent else None,
            "dyno": _live_marker_dyno(live.get("dyno")) if recent else None,
        }
        if stop is not None:
            stop_reported = True
            stopped_at = _marker_time(stop.get("reported_at"))
            source["reason"] = sanitize_halt_reason(stop.get("reason"))
            source["reported_at"] = stopped_at.isoformat() if stopped_at is not None else None
            if not recent or stopped_at is None or stopped_at >= published_at:
                source["bound"] = False
                source["authority_state"] = "stopped"
                dyno = stop.get("dyno")
                source["dyno"] = dyno if isinstance(dyno, str) else None
        sources[src] = source
    result = {
        "stop_reported": stop_reported,
        "window_s": PREVIEW_AUTHORITY_HEALTH_TTL_S,
        "bound": all(source["bound"] for source in sources.values()),
        "sources": sources,
    }
    if include_monitor_alert:
        result["monitor_alert"] = _read_monitor_alert_summary(raw_monitor)
    return result
