"""#15245 Child A — Guard tests for Oddly Fun email opt-in & immediate signed-out stop."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.routes.unsubscribe import unsubscribe_get, unsubscribe_post
from app.routes.user import (
    EmailPreferencesResponse,
    UpdateEmailPreferencesRequest,
    get_preferences,
    update_email_preferences,
)
from app.utils.email_compliance import (
    EMAIL_PREF_KEYS,
    generate_unsubscribe_headers,
    generate_unsubscribe_token,
    get_default_email_preferences,
)
from app.utils.oddly_fun_email_prefs import (
    ODDLY_FUN_OPT_IN_DAY_KEY,
    ODDLY_FUN_PREF_KEY,
    ODDLY_FUN_STOP_CONFIRMATION,
    ODDLY_FUN_SUPPRESSED_KEY,
    apply_explicit_oddly_fun_preference,
    apply_service_suppression_mirror,
    can_send_oddly_fun_reminder,
    get_oddly_fun_list_adapter,
    is_usable_account_email,
    set_oddly_fun_list_adapter,
)


class _RecordingListAdapter:
    def __init__(self) -> None:
        self.opt_ins: list[tuple[int, str | None, str]] = []
        self.stops: list[tuple[int, str | None]] = []
        self.suppressed_users: set[int] = set()

    def sync_opt_in(self, *, user_id: int, email: str | None, opt_in_day_pt: str) -> None:
        self.opt_ins.append((user_id, email, opt_in_day_pt))

    def sync_stop(self, *, user_id: int, email: str | None) -> None:
        self.stops.append((user_id, email))
        self.suppressed_users.add(user_id)

    def is_suppressed(self, *, user_id: int | None, email: str | None) -> bool:
        return user_id is not None and user_id in self.suppressed_users


class _FakeExecuteResult:
    def __init__(self, row=None) -> None:
        self._row = row

    def scalar_one_or_none(self):
        return self._row

    def all(self):
        return []


class _FakeSession:
    def __init__(self, user=None) -> None:
        self.user = user
        self.writes: list[dict] = []
        self.commits = 0

    async def execute(self, stmt, *args, **kwargs):
        if self.user is not None and hasattr(stmt, "_values"):
            # SQLAlchemy Core Update stores values in stmt._values
            new_vals = {}
            for col, bind in stmt._values.items():
                col_name = getattr(col, "key", str(col))
                val = getattr(bind, "value", bind)
                new_vals[col_name] = val
                setattr(self.user, col_name, val)
            self.writes.append(new_vals)
            return _FakeExecuteResult()
        if hasattr(stmt, "_values"):
            return _FakeExecuteResult()
        return _FakeExecuteResult(self.user)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1


@pytest.fixture
def _recording_adapter():
    prev = get_oddly_fun_list_adapter()
    rec = _RecordingListAdapter()
    set_oddly_fun_list_adapter(rec)
    try:
        yield rec
    finally:
        set_oddly_fun_list_adapter(prev)


@pytest.mark.asyncio
async def test_default_oddly_fun_is_false_for_new_and_legacy_accounts() -> None:
    defaults = get_default_email_preferences()
    assert defaults[ODDLY_FUN_PREF_KEY] is False
    assert ODDLY_FUN_PREF_KEY in EMAIL_PREF_KEYS
    assert EmailPreferencesResponse().oddly_fun is False

    # Existing legacy user whose JSONB omits oddly_fun reads False on GET /me/preferences
    legacy_user = SimpleNamespace(
        id=9101,
        email="maya@example.com",
        email_preferences={"digest": True, "bug_updates": False},
        push_preferences={},
        unsubscribe_token=None,
    )
    res = await get_preferences(user=legacy_user, db=_FakeSession())
    assert res.email_preferences.oddly_fun is False
    assert res.email_preferences.digest is True


@pytest.mark.asyncio
async def test_explicit_opt_in_records_pacific_day_allows_relay_and_no_ops_without_flag(
    monkeypatch: pytest.MonkeyPatch,
    _recording_adapter: _RecordingListAdapter,
) -> None:
    monkeypatch.setenv("EMAIL_HMAC_SECRET", "child-a-test-secret")
    user = SimpleNamespace(
        id=9102,
        email="relay99@privaterelay.appleid.com",
        email_preferences={"digest": False, "bug_updates": False, "market_alerts": False},
        unsubscribe_token=None,
    )
    db = _FakeSession(user)

    # An empty PATCH leaves oddly_fun off
    noop = await update_email_preferences(UpdateEmailPreferencesRequest(), user=user, db=db)
    assert noop == {"status": "no_changes"}
    assert user.email_preferences.get("oddly_fun", False) is False

    # Updating another email preference does NOT opt into oddly_fun
    other = await update_email_preferences(
        UpdateEmailPreferencesRequest(digest=True), user=user, db=db
    )
    assert other["email_preferences"]["digest"] is True
    assert other["email_preferences"]["oddly_fun"] is False
    assert len(_recording_adapter.opt_ins) == 0

    # Explicit oddly_fun=True opts in, preserves digest=True, records Pacific day, and syncs list once
    assert is_usable_account_email(user.email) is True
    enabled = await update_email_preferences(
        UpdateEmailPreferencesRequest(oddly_fun=True), user=user, db=db
    )
    assert enabled["email_preferences"]["oddly_fun"] is True
    assert enabled["email_preferences"]["digest"] is True
    assert user.unsubscribe_token is not None
    opt_in_day = date.fromisoformat(user.email_preferences[ODDLY_FUN_OPT_IN_DAY_KEY])
    assert len(_recording_adapter.opt_ins) == 1

    # Repeating opt-in is idempotent and does not duplicate list sync
    await update_email_preferences(
        UpdateEmailPreferencesRequest(oddly_fun=True), user=user, db=db
    )
    assert len(_recording_adapter.opt_ins) == 1

    # Earliest send is tomorrow in Pacific time (never opt-in day itself)
    same_day_ok, reason_same = can_send_oddly_fun_reminder(
        user.email, user.email_preferences, send_day_pt=opt_in_day
    )
    assert not same_day_ok and reason_same == "opt_in_same_or_future_day"

    next_day_ok, reason_next = can_send_oddly_fun_reminder(
        user.email,
        user.email_preferences,
        send_day_pt=opt_in_day + timedelta(days=1),
        list_adapter=_recording_adapter,
        user_id=user.id,
    )
    assert next_day_ok and reason_next == "ok"


@pytest.mark.asyncio
async def test_signed_out_get_and_post_stop_only_oddly_fun_idempotently_and_block_retries(
    monkeypatch: pytest.MonkeyPatch,
    _recording_adapter: _RecordingListAdapter,
) -> None:
    monkeypatch.setenv("EMAIL_HMAC_SECRET", "child-a-test-secret")
    user = SimpleNamespace(
        id=9103,
        email="jordan@example.com",
        email_preferences={
            "digest": True,
            "bug_updates": False,
            "market_alerts": False,
            "oddly_fun": True,
            ODDLY_FUN_OPT_IN_DAY_KEY: "2024-06-14",
        },
        unsubscribe_token=None,
    )
    token = generate_unsubscribe_token(user.id)
    headers = generate_unsubscribe_headers(token, pref="oddly_fun")
    assert headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "&pref=oddly_fun" in headers["List-Unsubscribe"]

    db = _FakeSession(user)

    # 1. Signed-out GET stops ONLY oddly_fun and keeps digest=True
    resp_get = await unsubscribe_get(token=token, pref="oddly_fun", db=db)
    assert resp_get.status_code == 200
    assert ODDLY_FUN_STOP_CONFIRMATION in resp_get.body.decode("utf-8")
    assert user.email_preferences["oddly_fun"] is False
    assert user.email_preferences["digest"] is True
    assert len(_recording_adapter.stops) == 1
    assert db.commits == 1

    # 2. Repeat GET adds zero extra stops or DB writes and never re-enables consent
    resp_repeat = await unsubscribe_get(token=token, pref="oddly_fun", db=db)
    assert resp_repeat.status_code == 200
    assert len(_recording_adapter.stops) == 1
    assert db.commits == 1
    assert user.email_preferences["oddly_fun"] is False

    # 3. Queued retry after stop sends zero
    can_send, reason = can_send_oddly_fun_reminder(
        user.email,
        user.email_preferences,
        send_day_pt=date(2024, 6, 15),
        list_adapter=_recording_adapter,
        user_id=user.id,
    )
    assert not can_send and reason == "not_opted_in"

    # 4. Re-opt-in explicitly, then stop via signed-out List-Unsubscribe-Post (POST), then replay POST
    user.email_preferences, _ = apply_explicit_oddly_fun_preference(
        user.email_preferences,
        enabled=True,
        now=datetime(2024, 6, 15, 16, 0, tzinfo=timezone.utc),
    )
    _recording_adapter.suppressed_users.discard(user.id)
    resp_post = await unsubscribe_post(token=token, pref="oddly_fun", db=db)
    assert resp_post.status_code == 200
    assert ODDLY_FUN_STOP_CONFIRMATION in resp_post.body.decode("utf-8")
    assert user.email_preferences["oddly_fun"] is False
    assert user.email_preferences["digest"] is True
    assert len(_recording_adapter.stops) == 2

    # Replay POST is idempotent
    resp_post_again = await unsubscribe_post(token=token, pref="oddly_fun", db=db)
    assert resp_post_again.status_code == 200
    assert len(_recording_adapter.stops) == 2


@pytest.mark.asyncio
async def test_bad_token_wrong_user_and_unknown_scope_reject_without_touching_preferences(
    monkeypatch: pytest.MonkeyPatch,
    _recording_adapter: _RecordingListAdapter,
) -> None:
    monkeypatch.setenv("EMAIL_HMAC_SECRET", "child-a-test-secret")
    user = SimpleNamespace(
        id=9104,
        email="sam@example.com",
        email_preferences={"digest": True, "oddly_fun": True},
    )
    valid_token = generate_unsubscribe_token(user.id)
    other_user_token = generate_unsubscribe_token(9999)
    db = _FakeSession(user)

    # Unknown or empty scope never falls into all-mail unsubscribe
    for bad_scope in ("unknown_scope", ""):
        res = await unsubscribe_get(token=valid_token, pref=bad_scope, db=db)
        assert res.status_code == 400
        assert user.email_preferences == {"digest": True, "oddly_fun": True}
        assert db.commits == 0
        assert _recording_adapter.stops == []

    # Bad token cannot alter user
    res_bad = await unsubscribe_get(token="9104:deadbeef", pref="oddly_fun", db=db)
    assert res_bad.status_code == 400
    assert user.email_preferences == {"digest": True, "oddly_fun": True}

    # Token signed for another user cannot alter user 9104
    db_other = _FakeSession(None)
    res_other = await unsubscribe_get(token=other_user_token, pref="oddly_fun", db=db_other)
    assert res_other.status_code == 400
    assert user.email_preferences == {"digest": True, "oddly_fun": True}


def test_service_suppression_mirror_and_lagging_local_update_protection() -> None:
    opted_time = datetime(2024, 6, 14, 15, 0, tzinfo=timezone.utc)
    prefs, changed = apply_explicit_oddly_fun_preference(
        {"digest": True},
        enabled=True,
        now=opted_time,
    )
    assert changed is True
    assert prefs["oddly_fun"] is True

    # Provider suppression arrives at 15:10 UTC
    suppressed_time = datetime(2024, 6, 14, 15, 10, tzinfo=timezone.utc)
    prefs, changed = apply_service_suppression_mirror(
        prefs,
        reason="bounce",
        event_at=suppressed_time,
    )
    assert changed is True
    assert prefs["oddly_fun"] is False
    assert prefs[ODDLY_FUN_SUPPRESSED_KEY] is True
    assert prefs["digest"] is True

    # Repeated suppression event is a no-op
    prefs, changed_again = apply_service_suppression_mirror(
        prefs,
        reason="bounce",
        event_at=suppressed_time + timedelta(minutes=5),
    )
    assert changed_again is False

    # Lagging local opt-in from before suppression NEVER overrides suppression
    prefs, lag_changed = apply_explicit_oddly_fun_preference(
        prefs,
        enabled=True,
        now=suppressed_time + timedelta(minutes=2),
        event_at=datetime(2024, 6, 14, 15, 5, tzinfo=timezone.utc),
    )
    assert lag_changed is False
    assert prefs["oddly_fun"] is False
    assert prefs[ODDLY_FUN_SUPPRESSED_KEY] is True

    # Send gate refuses suppressed state
    ok, reason = can_send_oddly_fun_reminder(
        "player@example.com", prefs, send_day_pt=date(2024, 6, 15)
    )
    assert not ok and reason in {"not_opted_in", "suppressed"}

    # Only a fresh explicit opt-in after suppression clears suppression and resumes
    fresh_time = datetime(2024, 6, 15, 16, 0, tzinfo=timezone.utc)
    prefs, resumed = apply_explicit_oddly_fun_preference(
        prefs,
        enabled=True,
        now=fresh_time,
        event_at=fresh_time,
    )
    assert resumed is True
    assert prefs["oddly_fun"] is True
    assert ODDLY_FUN_SUPPRESSED_KEY not in prefs
