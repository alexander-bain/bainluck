"""Tests for kickoff Live Activity push-to-start (#13052 / 254-A / 178-B)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest

from app.services.activitykit_apns import APNsResult
from app.services.activitykit_start_dispatch import (
    DEDUP_TTL_SECONDS,
    build_kickoff_event_ids_query,
    build_tip_off_event_ids_query,
    dispatch_kickoff_starts,
)
from app.services.push_audience import KickoffPlan, StartTarget
from app.tasks import celery_app
from app.tasks.activitykit_start import run_activitykit_start_dispatch
from app.utils.activitykit_payload import ActivityKitPayloadError, GameActivitySnapshot
from app.utils.activitykit_start_payload import (
    GAME_ACTIVITY_ATTRIBUTES_TYPE,
    START_STALE_WINDOW,
    build_activitykit_start,
    build_activitykit_start_alert,
)

# Fixed historical clock (well outside wall-clock fixture checks).
_T0 = datetime(2001, 10, 15, 23, 0, 0, tzinfo=timezone.utc)


def _live_snapshot(
    *,
    home_pct: int | None = 62,
    prob_age_seconds: int | None = 30,
    score_age_seconds: int | None = 20,
    lifecycle: str = "live",
) -> GameActivitySnapshot:
    return GameActivitySnapshot(
        event_id=4201,
        home_team="Boston Celtics",
        away_team="New York Knicks",
        lifecycle=lifecycle,
        home_score=2 if lifecycle == "live" else 110,
        away_score=0 if lifecycle == "live" else 104,
        home_rendered_percent=home_pct if lifecycle in {"scheduled", "live"} else None,
        score_observed_at=(
            _T0 - timedelta(seconds=score_age_seconds)
            if score_age_seconds is not None
            else None
        ),
        probability_observed_at=(
            _T0 - timedelta(seconds=prob_age_seconds)
            if prob_age_seconds is not None and home_pct is not None and lifecycle in {"scheduled", "live"}
            else None
        ),
    )


class _MemoryDedup:
    def __init__(self) -> None:
        self.claimed: set[tuple[int, UUID]] = set()
        self.released: list[tuple[int, UUID]] = []

    async def claim(self, event_id: int, device_id: UUID, ttl_seconds: int) -> bool:
        assert ttl_seconds == DEDUP_TTL_SECONDS
        key = (event_id, device_id)
        if key in self.claimed:
            return False
        self.claimed.add(key)
        return True

    async def release(self, event_id: int, device_id: UUID) -> None:
        key = (event_id, device_id)
        self.claimed.discard(key)
        self.released.append(key)


class _FakeTransport:
    def __init__(self, env: str, outcomes: list[APNsResult]) -> None:
        self.env = env
        self.outcomes = list(outcomes)
        self.calls: list[dict] = []

    async def send(self, command, *, activity_token: str, provider_token: str) -> APNsResult:
        self.calls.append(
            {
                "env": self.env,
                "command_id": command.command_id,
                "body": json.loads(command.push.body.decode("utf-8")),
                "headers": dict(command.push.headers),
                "token": activity_token,
                "jwt": provider_token,
            }
        )
        return self.outcomes.pop(0) if self.outcomes else APNsResult("accepted", "apns_accepted")


class _FakeTransportPool:
    def __init__(self, outcomes_by_env: dict[str, list[APNsResult]] | None = None) -> None:
        outcomes_by_env = outcomes_by_env or {}
        self.by_env = {
            "production": _FakeTransport("production", outcomes_by_env.get("production", [])),
            "sandbox": _FakeTransport("sandbox", outcomes_by_env.get("sandbox", [])),
        }

    def for_env(self, apns_env: str):
        return self.by_env["sandbox" if apns_env == "sandbox" else "production"]

    async def aclose(self) -> None:
        pass


class _DummyDB:
    def __init__(self) -> None:
        self.committed = 0

    async def commit(self) -> None:
        self.committed += 1


def _dummy_sessions(db: _DummyDB):
    @asynccontextmanager
    async def _ctx():
        yield db

    return _ctx


# --- Payload contract tests ---


def test_start_payload_shape_ios18_with_input_push_token():
    snap = _live_snapshot(home_pct=62, prob_age_seconds=30)
    push = build_activitykit_start(
        snap, sent_at=_T0, input_push_token=True, locations=("New York", "Boston")
    )

    assert push.priority == "10"
    assert push.headers == {
        "apns-push-type": "liveactivity",
        "apns-priority": "10",
        "apns-expiration": "0",
    }
    parsed = json.loads(push.body.decode("utf-8"))
    aps = parsed["aps"]
    assert aps["event"] == "start"
    assert aps["attributes-type"] == GAME_ACTIVITY_ATTRIBUTES_TYPE
    assert aps["attributes"] == {"eventID": 4201}
    assert aps["input-push-token"] == 1
    assert aps["timestamp"] == int(_T0.timestamp())
    assert aps["stale-date"] == int((_T0 + START_STALE_WINDOW).timestamp())
    assert aps["content-state"] == snap.content_state()
    assert aps["alert"] == {
        "title": "New York at Boston",
        "body": "Starting now · Boston Celtics 62%",
    }


def test_start_payload_omits_input_push_token_on_ios17():
    snap = _live_snapshot(home_pct=35, prob_age_seconds=10)
    push = build_activitykit_start(snap, sent_at=_T0, input_push_token=False)
    aps = json.loads(push.body.decode("utf-8"))["aps"]
    assert "input-push-token" not in aps
    assert aps["alert"]["body"] == "Starting now · New York Knicks 65%"


def test_start_alert_omits_number_when_probability_is_old_or_missing():
    old_snap = _live_snapshot(home_pct=62, prob_age_seconds=600)
    assert build_activitykit_start_alert(
        old_snap, sent_at=_T0, locations=("New York", "Boston")
    ) == {
        "title": "New York at Boston",
        "body": "Starting now",
    }
    no_prob_snap = _live_snapshot(home_pct=None, prob_age_seconds=None)
    assert build_activitykit_start_alert(
        no_prob_snap, sent_at=_T0, locations=("New York", "Boston")
    ) == {
        "title": "New York at Boston",
        "body": "Starting now",
    }


def test_start_alert_never_prints_zero_or_hundred_percent():
    snap_zero = _live_snapshot(home_pct=0, prob_age_seconds=10)
    assert build_activitykit_start_alert(snap_zero, sent_at=_T0)["body"] == (
        "Starting now · New York Knicks >99%"
    )
    snap_hundred = _live_snapshot(home_pct=100, prob_age_seconds=10)
    assert build_activitykit_start_alert(snap_hundred, sent_at=_T0)["body"] == (
        "Starting now · Boston Celtics >99%"
    )
    snap_sub_one = GameActivitySnapshot(
        event_id=4201,
        home_team="Boston Celtics",
        away_team="New York Knicks",
        lifecycle="live",
        home_score=2,
        away_score=0,
        home_rendered_percent=1,
        away_rendered_percent=99,
        home_sub_one=True,
        away_above_ninety_nine=True,
        score_observed_at=_T0 - timedelta(seconds=10),
        probability_observed_at=_T0 - timedelta(seconds=10),
    )
    assert build_activitykit_start_alert(snap_sub_one, sent_at=_T0)["body"] == (
        "Starting now · New York Knicks >99%"
    )
    snap_above_99 = GameActivitySnapshot(
        event_id=4201,
        home_team="Boston Celtics",
        away_team="New York Knicks",
        lifecycle="live",
        home_score=2,
        away_score=0,
        home_rendered_percent=99,
        away_rendered_percent=1,
        home_above_ninety_nine=True,
        away_sub_one=True,
        score_observed_at=_T0 - timedelta(seconds=10),
        probability_observed_at=_T0 - timedelta(seconds=10),
    )
    assert build_activitykit_start_alert(snap_above_99, sent_at=_T0)["body"] == (
        "Starting now · Boston Celtics >99%"
    )


def test_start_payload_rejects_non_live_lifecycles():
    for lifecycle in ("scheduled", "final", "closed", "suspended", "unknown"):
        snap = _live_snapshot(lifecycle=lifecycle)
        with pytest.raises(ActivityKitPayloadError):
            build_activitykit_start(snap, sent_at=_T0)


# --- Dispatcher orchestration tests ---


@pytest.mark.asyncio
async def test_dispatch_routes_prod_and_sandbox_dedups_and_handles_410_and_retry():
    dev_prod = uuid4()
    dev_sandbox = uuid4()
    dev_active = uuid4()
    dev_410 = uuid4()
    dev_retry = uuid4()

    targets = [
        StartTarget(dev_prod, "production", True, "1.0.8", "aa" * 32),
        StartTarget(dev_sandbox, "sandbox", False, "1.0.8", "bb" * 32),
        StartTarget(dev_active, "production", True, "1.0.8", "cc" * 32),
        StartTarget(dev_410, "production", True, "1.0.8", "dd" * 32),
        StartTarget(dev_retry, "sandbox", True, "1.0.8", "ee" * 32),
    ]

    pool = _FakeTransportPool(
        outcomes_by_env={
            "production": [
                APNsResult("accepted", "apns_accepted"),
                APNsResult("unavailable", "token_unregistered"),
            ],
            "sandbox": [
                APNsResult("accepted", "apns_accepted"),
                APNsResult("retry", "apns_transient"),
            ],
        }
    )
    dedup = _MemoryDedup()
    db = _DummyDB()

    live_detail = {
        "id": 4201,
        "home_team": "Boston Celtics",
        "away_team": "New York Knicks",
        "status": "live",
        "home_score": 4,
        "away_score": 2,
        "score_observed_at": (_T0 - timedelta(seconds=10)).isoformat(),
        "hero_probability": 0.62,
        "hero_probability_observed_at": (_T0 - timedelta(seconds=15)).isoformat(),
    }

    async def _fake_finder(_db, _ts):
        return [4201]

    async def _fake_reader(_db, event_id: int):
        assert event_id == 4201
        return live_detail

    async def _fake_jwt():
        return "hdr.pay.sig"

    with (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(return_value=KickoffPlan(start=targets, alert=[], next_after=None)),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value={dev_active}),
        ),
        patch(
            "app.services.activitykit_start_dispatch.forget_token",
            new=AsyncMock(return_value=1),
        ) as mock_forget,
    ):
        summary = await dispatch_kickoff_starts(
            _dummy_sessions(db),
            pool,
            _fake_jwt,
            dedup,
            now=_T0,
            detail_reader=_fake_reader,
            candidate_finder=_fake_finder,
        )

    assert summary.events_scanned == 1
    assert summary.attempted == 4
    assert summary.accepted == 2
    assert summary.skipped_active == 1
    assert summary.skipped_dedup == 0
    assert summary.token_forgotten == 1
    assert summary.retryable == 1
    assert summary.rejected == 0

    # Production received dev_prod (iOS 18 -> input-push-token) and dev_410.
    assert len(pool.by_env["production"].calls) == 2
    assert pool.by_env["production"].calls[0]["body"]["aps"]["input-push-token"] == 1
    # Sandbox received dev_sandbox (iOS 17 -> no input-push-token) and dev_retry.
    assert len(pool.by_env["sandbox"].calls) == 2
    assert "input-push-token" not in pool.by_env["sandbox"].calls[0]["body"]["aps"]

    # APNs 410 forgot the dead token and committed.
    mock_forget.assert_awaited_once_with(db, "la_start_token", "dd" * 32)
    assert db.committed == 1

    # Transient retry released its dedup key; accepted/410 keys stayed claimed.
    assert (4201, dev_retry) in dedup.released
    assert (4201, dev_retry) not in dedup.claimed
    assert (4201, dev_prod) in dedup.claimed
    assert (4201, dev_sandbox) in dedup.claimed

    # Second beat immediately after skips already-claimed phones and retries only dev_retry.
    pool2 = _FakeTransportPool(
        outcomes_by_env={"sandbox": [APNsResult("accepted", "apns_accepted")]}
    )
    with (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(return_value=KickoffPlan(start=targets, alert=[], next_after=None)),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value={dev_active}),
        ),
    ):
        summary2 = await dispatch_kickoff_starts(
            _dummy_sessions(db),
            pool2,
            _fake_jwt,
            dedup,
            now=_T0 + timedelta(seconds=30),
            detail_reader=_fake_reader,
            candidate_finder=_fake_finder,
        )

    assert summary2.attempted == 1
    assert summary2.accepted == 1
    assert summary2.skipped_dedup == 3
    assert summary2.skipped_active == 1


@pytest.mark.asyncio
async def test_dispatch_counts_only_card_starts_with_unfitted_titles():
    target = StartTarget(uuid4(), "production", True, "1.0.8", "aa" * 32)
    details = {
        4201: {
            "id": 4201,
            "status": "live",
            "away_team": "Cultural Leonesa",
            "home_team": "Club Deportivo Castellón",
        },
        4202: {
            "id": 4202,
            "status": "live",
            "away_team": "Aston Villa",
            "home_team": "Everton",
        },
    }
    pool = _FakeTransportPool()
    with (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(return_value=KickoffPlan(start=[target], alert=[], next_after=None)),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value=set()),
        ),
    ):
        summary = await dispatch_kickoff_starts(
            _dummy_sessions(_DummyDB()),
            pool,
            AsyncMock(return_value="hdr.pay.sig"),
            _MemoryDedup(),
            now=_T0,
            detail_reader=AsyncMock(side_effect=lambda _db, event_id: details[event_id]),
            candidate_finder=AsyncMock(return_value=list(details)),
        )

    assert summary.attempted == summary.accepted == 2
    assert summary.as_dict()["title_not_fitted"] == 1
    titles = [
        call["body"]["aps"]["alert"]["title"] for call in pool.by_env["production"].calls
    ]
    assert titles == [
        "Cultural Leonesa at Club Deportivo Castellón",
        "Aston Villa at Everton",
    ]


@pytest.mark.asyncio
async def test_task_is_default_off_and_scheduled():
    with patch.dict("os.environ", {}, clear=True):
        result = await run_activitykit_start_dispatch()
    assert result == {"status": "disabled", "terminal": "skipped"}

    assert "app.tasks.deliver_activitykit_starts" in celery_app.tasks
    schedule = celery_app.conf.beat_schedule["activitykit-start-push"]
    assert schedule["task"] == "app.tasks.deliver_activitykit_starts"
    assert schedule["schedule"] == 30.0
    assert schedule["options"]["queue"] == "realtime"


def test_kickoff_query_compiles_pg_array_contains_for_gin_index():
    from sqlalchemy.dialects import postgresql

    sql = str(
        build_kickoff_event_ids_query(now=_T0).compile(dialect=postgresql.dialect())
    )
    normalized = " ".join(sql.split())
    assert "push_devices.pinned_event_ids @> ARRAY[events.id]" in sql
    assert "push_devices.la_start_token IS NOT NULL" in sql
    assert "push_devices.platform !=" in sql
    assert "FROM user_pins, events" not in normalized
    assert "JOIN user_pins ON user_pins.user_id = push_devices.user_id" in normalized
    assert "ORDER BY events.commence_time DESC, events.id DESC" in normalized


# --- #14347: a pinned game's card starts with the game, not one to three minutes later ---


def test_tip_off_query_asks_only_about_pinned_games_around_their_scheduled_start():
    from sqlalchemy.dialects import postgresql

    query = build_tip_off_event_ids_query(now=_T0).compile(dialect=postgresql.dialect())
    kickoff = build_kickoff_event_ids_query(now=_T0).compile(
        dialect=postgresql.dialect()
    )
    # The same phones and pins as the pass that starts the cards.
    assert str(query) == str(kickoff)
    assert "scheduled" in query.params.values()
    times = {v for v in query.params.values() if isinstance(v, datetime)}
    assert times == {_T0 - timedelta(minutes=15), _T0 + timedelta(minutes=2)}


class _TipOffNight:
    """One pinned game: the score source already has it live, our row still says scheduled."""

    def __init__(self, near_tip_off: tuple[int, ...] = (4201,)) -> None:
        self.near_tip_off = near_tip_off
        self.live: set[int] = set()
        self.asked: list[list[int]] = []

    async def execute(self, _query):
        rows = [(event_id,) for event_id in self.near_tip_off]
        return type("Rows", (), {"all": lambda _self: rows})()

    async def refresh(self, event_ids: list[int]) -> dict:
        self.asked.append(event_ids)
        self.live.update(event_ids)
        return {"refreshed": len(event_ids)}

    async def find_live(self, _db, _now) -> list[int]:
        return sorted(self.live)

    async def one_pass(self, score_refresher) -> tuple[_FakeTransportPool, object]:
        pool = _FakeTransportPool()
        target = StartTarget(uuid4(), "production", True, "1.0.8", "aa" * 32)
        plan = KickoffPlan(start=[target], alert=[])

        with (
            patch(
                "app.services.activitykit_start_dispatch.kickoff_plan",
                AsyncMock(return_value=plan),
            ),
            patch(
                "app.services.activitykit_start_dispatch._active_device_ids_for_event",
                AsyncMock(return_value=set()),
            ),
            patch(
                "app.services.activitykit_start_dispatch.project_activitykit_snapshot",
                return_value=_live_snapshot(),
            ),
        ):
            summary = await dispatch_kickoff_starts(
                _dummy_sessions(self),
                pool,
                AsyncMock(return_value="jwt"),
                _MemoryDedup(),
                now=_T0,
                detail_reader=AsyncMock(return_value={}),
                candidate_finder=self.find_live,
                score_refresher=score_refresher,
            )
        return pool, summary


@pytest.mark.asyncio
async def test_a_pinned_game_that_just_started_gets_its_card_in_the_same_pass():
    night = _TipOffNight()
    pool, summary = await night.one_pass(night.refresh)
    assert night.asked == [[4201]]
    assert summary.accepted == 1
    (sent,) = pool.for_env("production").calls
    assert sent["body"]["aps"]["event"] == "start"

    # Without the question the same pass finds no live game and starts nothing.
    late = _TipOffNight()
    pool, summary = await late.one_pass(None)
    assert (summary.accepted, pool.for_env("production").calls) == (0, [])


@pytest.mark.asyncio
async def test_no_question_is_asked_when_no_pinned_game_is_near_its_start():
    night = _TipOffNight(near_tip_off=())
    _pool, summary = await night.one_pass(night.refresh)
    assert night.asked == []
    assert summary.events_matched == 0


@pytest.mark.asyncio
async def test_a_failed_score_read_leaves_the_pass_as_it_was(caplog):
    night = _TipOffNight()
    night.live.add(4201)

    async def breaks(_event_ids):
        raise RuntimeError("invented failure with a secret in it")

    _pool, summary = await night.one_pass(breaks)
    assert summary.accepted == 1
    assert "activitykit_tip_off_refresh_failed RuntimeError" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("switch", "asks"), [(None, True), ("true", True), ("false", False)])
async def test_the_fast_score_switch_also_turns_this_question_off(monkeypatch, switch, asks):
    from app.tasks import activitykit_start as task

    seen = {}

    async def dispatch(*_args, **kwargs):
        seen.update(kwargs)
        raise RuntimeError("the pass itself is not under test")

    monkeypatch.setenv("ACTIVITYKIT_START_PUSH_ENABLED", "true")
    monkeypatch.delenv("ACTIVITYKIT_FAST_SCORE_REFRESH_ENABLED", raising=False)
    if switch is not None:
        monkeypatch.setenv("ACTIVITYKIT_FAST_SCORE_REFRESH_ENABLED", switch)
    engine = AsyncMock()
    config = type("Config", (), {"bundle_id": "test.app", "provider_token": None})()
    monkeypatch.setattr(
        task.ProviderConfiguration, "from_environment", lambda _env: config
    )
    monkeypatch.setattr(task, "_get_task_engine", lambda **_k: engine)
    monkeypatch.setattr(task, "async_sessionmaker", lambda *_a, **_k: "sessions")
    monkeypatch.setattr(task, "dispatch_kickoff_starts", dispatch)
    asked = AsyncMock()
    monkeypatch.setattr(task, "refresh_active_live_activity_scores", asked)

    await task.run_activitykit_start_dispatch()
    assert (seen["score_refresher"] is not None) is asks
    if asks:
        await seen["score_refresher"]([4201])
        asked.assert_awaited_once_with("sessions", [4201])


@pytest.mark.asyncio
async def test_dispatch_logs_token_free_line_per_start_and_marks_truncation_partial(caplog):
    import logging

    dev_ok = uuid4()
    dev_err = uuid4()
    token_ok = "12" * 32
    token_err = "34" * 32
    jwt_secret = "header.payload.signature-secret"
    targets = [
        StartTarget(dev_ok, "production", True, "1.0.8", token_ok),
        StartTarget(dev_err, "sandbox", False, "1.0.8", token_err),
    ]

    class _ExplodingTransportPool(_FakeTransportPool):
        def for_env(self, apns_env: str):
            if apns_env == "sandbox":
                class _Boom:
                    async def send(self, command, *, activity_token: str, provider_token: str):
                        raise RuntimeError(f"boom {activity_token} {provider_token}")

                return _Boom()
            return super().for_env(apns_env)

    live_detail = {
        "id": 9901,
        "home_team": "Boston Celtics",
        "away_team": "New York Knicks",
        "status": "live",
        "home_score": 4,
        "away_score": 2,
        "score_observed_at": (_T0 - timedelta(seconds=10)).isoformat(),
        "hero_probability": 0.62,
        "hero_probability_observed_at": (_T0 - timedelta(seconds=15)).isoformat(),
    }

    async def _truncated_finder(_db, _ts):
        return [9901], 55

    async def _reader(_db, event_id: int):
        return {**live_detail, "id": event_id}

    async def _jwt():
        return jwt_secret

    caplog.set_level(logging.INFO, logger="app.services.activitykit_start_dispatch")
    pool = _ExplodingTransportPool(
        outcomes_by_env={"production": [APNsResult("accepted", "apns_accepted")]}
    )
    with (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(return_value=KickoffPlan(start=targets, alert=[], next_after=None)),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value=set()),
        ),
    ):
        summary = await dispatch_kickoff_starts(
            _dummy_sessions(_DummyDB()),
            pool,
            _jwt,
            _MemoryDedup(),
            now=_T0,
            detail_reader=_reader,
            candidate_finder=_truncated_finder,
        )

    assert summary.events_scanned == 1
    assert summary.events_matched == 55
    assert summary.events_truncated == 54
    as_dict = summary.as_dict()
    assert as_dict["status"] == "partial"
    assert as_dict["terminal"] == "partial"
    assert as_dict["events_matched"] == 55
    assert as_dict["events_truncated"] == 54

    sent_lines = [
        rec.getMessage()
        for rec in caplog.records
        if "activitykit_start_sent" in rec.getMessage()
    ]
    assert len(sent_lines) == 2
    assert "event_id=9901" in sent_lines[0] and "outcome=accepted" in sent_lines[0]
    assert "event_id=9901" in sent_lines[1] and "outcome=retry_exception" in sent_lines[1]
    assert "truncated live candidates: scanned=1 matched=55 truncated=54" in caplog.text
    for forbidden in (token_ok, token_err, jwt_secret):
        assert forbidden not in caplog.text


def test_deliver_activitykit_starts_raises_on_truncation_verdict_and_allows_skipped():
    from app.services.activitykit_start_dispatch import StartDispatchSummary
    from app.tasks import deliver_activitykit_starts

    # Spoofed terminal='ok' with events_scanned < events_matched still fails Celery task verdict.
    spoofed = StartDispatchSummary(events_scanned=50, events_matched=55).as_dict() | {
        "status": "ok",
        "terminal": "ok",
    }
    with (
        patch(
            "app.tasks.activitykit_start.run_activitykit_start_dispatch",
            new=AsyncMock(return_value=spoofed),
        ),
        pytest.raises(RuntimeError, match="units:events_scanned=50/55"),
    ):
        deliver_activitykit_starts()

    # Disabled runs return skipped/UNKNOWN cleanly without raising.
    with patch(
        "app.tasks.activitykit_start.run_activitykit_start_dispatch",
        new=AsyncMock(return_value={"status": "disabled", "terminal": "skipped"}),
    ):
        assert deliver_activitykit_starts() == {"status": "disabled", "terminal": "skipped"}

    # Refused starts cannot report ok even when spoofed (#14332).
    spoofed_rejected = StartDispatchSummary(
        events_scanned=1, events_matched=1, accepted=0, rejected=2
    ).as_dict() | {"status": "ok", "terminal": "ok"}
    with (
        patch(
            "app.tasks.activitykit_start.run_activitykit_start_dispatch",
            new=AsyncMock(return_value=spoofed_rejected),
        ),
        pytest.raises(RuntimeError, match="rejected=2"),
    ):
        deliver_activitykit_starts()


@pytest.mark.asyncio
async def test_observation_stamped_during_read_uses_post_read_send_clock():
    """Repro #14332: observation stamped after pass start must not refuse start."""
    dev_id = uuid4()
    targets = [StartTarget(dev_id, "production", True, "1.0.8", "11" * 32)]
    clock_ticks = iter(
        [
            _T0,  # initial pass clock at start
            _T0 + timedelta(seconds=2),  # post-read send_at clock
        ]
    )

    async def _finder(_db, _ts):
        return [9901], 1

    async def _reader(_db, event_id: int):
        return {
            "id": event_id,
            "home_team": "Boston Celtics",
            "away_team": "New York Knicks",
            "status": "live",
            "home_score": 4,
            "away_score": 2,
            "score_source": "espn",
            "score_observed_at": (_T0 + timedelta(seconds=1)).isoformat(),
            "hero_probability": 0.62,
            "hero_probability_observed_at": (_T0 + timedelta(seconds=1)).isoformat(),
        }

    async def _jwt():
        return "hdr.pay.sig"

    pool = _FakeTransportPool(
        outcomes_by_env={"production": [APNsResult("accepted", "apns_accepted")]}
    )
    dedup = _MemoryDedup()
    with (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(return_value=KickoffPlan(start=targets, alert=[], next_after=None)),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value=set()),
        ),
    ):
        summary = await dispatch_kickoff_starts(
            _dummy_sessions(_DummyDB()),
            pool,
            _jwt,
            dedup,
            clock_fn=lambda: next(clock_ticks),
            detail_reader=_reader,
            candidate_finder=_finder,
        )

    assert summary.rejected == 0
    assert summary.attempted == 1
    assert summary.accepted == 1
    assert summary.as_dict()["terminal"] == "ok"


@pytest.mark.asyncio
async def test_refused_start_releases_no_phantom_claim_and_logs_without_device_or_token(caplog):
    """#14332: build runs before claim; refused start leaves zero claim and logs safely."""
    import logging

    dev_a = uuid4()
    dev_b = uuid4()
    tok_a = "aa" * 32
    tok_b = "bb" * 32
    targets = [
        StartTarget(dev_a, "production", True, "1.0.8", tok_a),
        StartTarget(dev_b, "production", True, "1.0.8", tok_b),
    ]
    dedup = _MemoryDedup()

    async def _finder(_db, _ts):
        return [9902], 1

    async def _reader_future_obs(_db, event_id: int):
        return {
            "id": event_id,
            "home_team": "Boston Celtics",
            "away_team": "New York Knicks",
            "status": "live",
            "home_score": 4,
            "away_score": 2,
            "score_source": "espn",
            "score_observed_at": (_T0 + timedelta(seconds=5)).isoformat(),
            "hero_probability": 0.62,
            "hero_probability_observed_at": (_T0 + timedelta(seconds=5)).isoformat(),
        }

    async def _jwt():
        return "hdr.pay.sig"

    caplog.set_level(logging.INFO, logger="app.services.activitykit_start_dispatch")
    pool1 = _FakeTransportPool(outcomes_by_env={})
    with (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(return_value=KickoffPlan(start=targets, alert=[], next_after=None)),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value=set()),
        ),
    ):
        summary1 = await dispatch_kickoff_starts(
            _dummy_sessions(_DummyDB()),
            pool1,
            _jwt,
            dedup,
            now=_T0,
            detail_reader=_reader_future_obs,
            candidate_finder=_finder,
        )

    assert summary1.rejected == 2
    assert summary1.attempted == 0
    assert summary1.accepted == 0
    assert summary1.as_dict()["terminal"] == "failed"
    assert summary1.as_dict()["status"] == "failed"
    assert dedup.claimed == set()

    refused_lines = [
        rec.getMessage()
        for rec in caplog.records
        if "activitykit_start_refused" in rec.getMessage()
    ]
    assert len(refused_lines) == 2
    assert "event_id=9902" in refused_lines[0]
    assert "A producer observation cannot be later than send time" in refused_lines[0]
    for forbidden in (str(dev_a), str(dev_b), tok_a, tok_b):
        assert forbidden not in caplog.text

    # Next beat retries cleanly because pass 1 held no claim.
    pool2 = _FakeTransportPool(
        outcomes_by_env={
            "production": [
                APNsResult("accepted", "apns_accepted"),
                APNsResult("accepted", "apns_accepted"),
            ]
        }
    )
    with (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(return_value=KickoffPlan(start=targets, alert=[], next_after=None)),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value=set()),
        ),
    ):
        summary2 = await dispatch_kickoff_starts(
            _dummy_sessions(_DummyDB()),
            pool2,
            _jwt,
            dedup,
            now=_T0 + timedelta(seconds=30),
            detail_reader=_reader_future_obs,
            candidate_finder=_finder,
        )

    assert summary2.rejected == 0
    assert summary2.skipped_dedup == 0
    assert summary2.attempted == 2
    assert summary2.accepted == 2
    assert summary2.as_dict()["terminal"] == "ok"


