"""#15399 / Ruling 760: A guards: support reports never publish sender identity or non-admin typed words."""

from __future__ import annotations

import asyncio
import gc
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks

from app.routes.feedback import BugReportSubmission, submit_bug_report
from app.services import testflight_feedback as tf
from app.tasks import base as tasks_base
from app.tasks import (
    bug_report_github as gh,
    create_github_issue_for_bug_report_task,
    digest_external_feature_requests_task,
)
from app.tasks.bug_report_github import (
    CRASH_LOG_WITHHELD_NOTICE,
    PRIVACY_WITHHELD_NOTICE,
    format_digest_body,
    format_issue_body,
    format_issue_title,
    resolve_public_report_screen,
)

MARA_NAME = "Mara Quill"
MARA_ACCOUNT = "482917"
MARA_EMAIL = "mara.quill@example.invalid"
MARA_SENTENCE = f"My name is Mara Quill (acct 482917) and you can reach me at {MARA_EMAIL} when live odds freeze."


@pytest.fixture(scope="module", autouse=True)
def _leave_event_loop_as_found():
    """Clear any thread-local event loop or GC residue after this file's async tests."""
    prior_policy = asyncio.get_event_loop_policy()
    try:
        yield
    finally:
        try:
            loop = prior_policy.get_event_loop()
            if loop is not None and not loop.is_closed():
                loop.close()
        except RuntimeError:
            pass
        asyncio.set_event_loop(None)
        asyncio.set_event_loop_policy(prior_policy)
        gc.collect()


def _assert_no_mara_pii_or_words(text: str) -> None:
    for secret in (MARA_NAME, MARA_ACCOUNT, MARA_EMAIL, MARA_SENTENCE, "live odds freeze"):
        assert secret not in text, f"Unexpectedly leaked {secret!r} into public text"


def test_public_issue_omits_sender_name_and_account_number():
    description = "Chart axis overlaps the header on iPhone"
    app_state = {
        "platform": "iOS",
        "device_model": "iPhone 16",
        "os_version": "18.2",
        "current_page": "/futures/123",
        "app_version": "1.1.0",
        "build_number": "6013",
        "network": "wifi",
        "user_name": MARA_NAME,
        "user_id": int(MARA_ACCOUNT),
        "user_email": MARA_EMAIL,
    }

    title = format_issue_title(description, category="ui", app_state=app_state, report_id=101, is_admin=False)
    body = format_issue_body(
        report_id=101,
        description=description,
        category="ui",
        app_state=app_state,
        has_screenshot=False,
        is_admin=False,
        is_signed_in=True,
    )

    assert "| User | signed in |" in body
    assert "| Build | 1.1.0 (6013) |" in body
    assert "| Page | /futures |" in body
    assert "/futures/123" not in body
    assert "| Report ID | #101 |" in body
    for text in (title, body):
        assert MARA_NAME not in text
        assert MARA_ACCOUNT not in text
        assert MARA_EMAIL not in text
        assert description not in text


def test_public_issue_signed_in_account_number_only_prints_signed_in():
    body = format_issue_body(
        report_id=102,
        description="Button clipped at bottom edge",
        category="ios",
        app_state={
            "platform": "iOS",
            "current_page": "/sports",
            "user_name": "",
            "user_id": int(MARA_ACCOUNT),
        },
        has_screenshot=False,
        is_admin=False,
    )

    assert "| User | signed in |" in body
    assert MARA_ACCOUNT not in body
    assert "Button clipped at bottom edge" not in body


def test_public_issue_anonymous_prints_not_signed_in():
    body = format_issue_body(
        report_id=103,
        description="Broken link in footer",
        category="ui",
        app_state={
            "platform": "web",
            "current_page": "/about",
            "user_name": "anonymous",
            "user_id": None,
        },
        has_screenshot=False,
        is_admin=False,
    )

    assert "| User | not signed in |" in body
    assert "anonymous" not in body
    assert "Broken link in footer" not in body


def test_weekly_digest_omits_sender_name_account_number_email_and_typed_words():
    body = format_digest_body(
        [
            {
                "id": 201,
                "page": "/sports",
                "category": "feature_request",
                "app_state": {"app_version": "1.1.0", "build_number": "6013", "current_page": "/sports"},
                "description": MARA_SENTENCE,
                "user_email": MARA_EMAIL,
                "user_name": MARA_NAME,
                "user_id": int(MARA_ACCOUNT),
                "is_admin": False,
                "is_signed_in": True,
            }
        ],
        week_label="2026-07-01",
    )

    assert "#201" in body
    assert "/sports" in body
    assert "1.1.0 (6013)" in body
    assert "signed in" in body
    _assert_no_mara_pii_or_words(body)


def test_ruling_760a_end_to_end_rage_shake_keeps_private_record_and_redacts_public_issue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-admin rage shake stores full private fields in BugReport while public GitHub issue stays clean."""
    stored: dict[int, object] = {}

    class _FakeRouteDB:
        def add(self, row):
            row.id = 501
            stored[row.id] = row

        async def commit(self):
            return None

        async def refresh(self, _row):
            return None

    route_db = _FakeRouteDB()
    monkeypatch.setattr("app.routes.feedback._enqueue_bug_report_github_issue", lambda _rid: None)
    bg = BackgroundTasks()
    request = SimpleNamespace(headers={"x-session-id": "sess-shake-1"})
    sender_user = SimpleNamespace(id=int(MARA_ACCOUNT), email=MARA_EMAIL, access_level="reader")
    submission = BugReportSubmission(
        description=MARA_SENTENCE,
        screenshot_base64="ZmFrZV9pbWFnZQ==",
        app_state={
            "platform": "iOS",
            "device_model": "iPhone 16",
            "os_version": "18.2",
            "current_page": "/futures/999",
            "app_version": "1.1.0",
            "build_number": "6013",
            "user_name": MARA_NAME,
            "user_id": MARA_ACCOUNT,
        },
    )

    res = asyncio.run(
        submit_bug_report(
            request=request,
            body=submission,
            background_tasks=bg,
            db=route_db,
            user=sender_user,
        )
    )
    assert res["id"] == 501

    private_row = stored[501]
    assert private_row.description == MARA_SENTENCE
    assert private_row.user_id == int(MARA_ACCOUNT)
    assert private_row.user_email == MARA_EMAIL

    class _EmptyScalars:
        def all(self):
            return []

    class _EmptyResult:
        def scalars(self):
            return _EmptyScalars()

    class _TaskDB:
        async def get(self, model, row_id):
            if model.__name__ == "BugReport":
                return stored.get(row_id)
            if model.__name__ == "User" and row_id == int(MARA_ACCOUNT):
                return sender_user
            return None

        async def execute(self, _stmt):
            return _EmptyResult()

    @asynccontextmanager
    async def _fake_session():
        yield _TaskDB()

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "admin@bainluck.com")
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (7701, "I_node_1"),
    )
    monkeypatch.setattr(gh, "add_to_project_board", lambda _nid: None)
    monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", lambda *a, **k: _noop_async())
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    out = create_github_issue_for_bug_report_task.run(501)
    assert out == {"issue_number": 7701, "report_id": 501}
    assert len(filed) == 1
    title, body, _labels = filed[0]

    _assert_no_mara_pii_or_words(title)
    _assert_no_mara_pii_or_words(body)
    assert "rage shake (ios)" in title and "on /futures (" in title and "report #501" in title
    assert "/futures/999" not in title
    assert "| Kind | rage shake (ios) |" in body
    assert "| Page | /futures |" in body
    assert "| Build | 1.1.0 (6013) |" in body
    assert "| User | signed in |" in body
    assert "| Report ID | #501 |" in body

    # Under Call 289, non-admin public issues withhold even safe picture descriptions (admin keeps them).
    non_admin_tf_body = format_issue_body(
        report_id=502,
        description=MARA_SENTENCE,
        category="ios",
        app_state={
            "current_page": "/futures/999",
            "app_version": "1.1.0",
            "build_number": "6013",
        },
        has_screenshot=True,
        screenshot_summary="- Futures market row shows Celtics 58% vs Heat 42%.",
        is_admin=False,
        is_signed_in=False,
        is_testflight=True,
    )
    _assert_no_mara_pii_or_words(non_admin_tf_body)
    assert "Celtics 58% vs Heat 42%." not in non_admin_tf_body
    assert "Screenshot description withheld. Its description is in Admin." in non_admin_tf_body
    assert "Typed report words withheld (Ruling 760: A)" in non_admin_tf_body

    admin_tf_body = format_issue_body(
        report_id=503,
        description="Admin check on /futures/999",
        category="ios",
        app_state={"current_page": "/futures/999"},
        has_screenshot=True,
        screenshot_summary="- Futures market row shows Celtics 58% vs Heat 42%.",
        is_admin=True,
        is_signed_in=True,
        is_testflight=True,
    )
    assert "Celtics 58% vs Heat 42%." in admin_tf_body


def test_ruling_760a_testflight_path_redacts_non_admin_and_preserves_249a_picture_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TestFlight webhook submission for non-admin tester never leaks name, account, sentence, or email."""
    event = tf.FeedbackEvent(tf.CRASH, "tf-crash-99")
    fetched = {
        "attributes": {
            "comment": MARA_SENTENCE,
            "email": MARA_EMAIL,
            "devicePlatform": "iOS",
            "deviceModel": "iPhone17,1",
            "osVersion": "18.2",
            "appVersion": "1.1.0",
            "buildNumber": "6014",
            "connectionType": "WIFI",
        },
        "screenshot_base64": "ZmFrZQ==",
        "crash_log": "Thread 0 Crashed:\n0 Bain Luck 0x1",
    }
    fields = tf.bug_report_fields(event, fetched)
    row = SimpleNamespace(
        id=601,
        session_id=fields["session_id"],
        user_id=None,
        user_email=fields["user_email"],
        description=fields["description"],
        screenshot_base64=fields["screenshot_base64"],
        app_state=fields["app_state"],
        category=fields["category"],
        backlog_ref=None,
    )
    assert MARA_EMAIL in row.description and row.user_email == MARA_EMAIL

    class _EmptyScalars:
        def all(self):
            return []

    class _EmptyResult:
        def scalars(self):
            return _EmptyScalars()

    class _TaskDB:
        async def get(self, model, row_id):
            return row if model.__name__ == "BugReport" and row_id == 601 else None

        async def execute(self, _stmt):
            return _EmptyResult()

    @asynccontextmanager
    async def _fake_session():
        yield _TaskDB()

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@bainluck.com")
    monkeypatch.setattr(
        "app.services.testflight_feedback.summarize_testflight_screenshot",
        lambda *a, **k: "- Feed card header aligns cleanly.",
    )
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (7702, "I_node_2"),
    )
    monkeypatch.setattr(gh, "add_to_project_board", lambda _nid: None)
    monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", lambda *a, **k: _noop_async())
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    out = create_github_issue_for_bug_report_task.run(601)
    assert out == {"issue_number": 7702, "report_id": 601}
    title, body, _labels = filed[0]
    _assert_no_mara_pii_or_words(title)
    _assert_no_mara_pii_or_words(body)
    assert "TestFlight crash" in title and "report #601" in title
    assert "| Build | 1.1.0 (6014) |" in body
    assert "| Page | TestFlight feedback |" in body
    assert "| User | not signed in |" in body
    assert "| Report ID | #601 |" in body
    assert "Thread 0 Crashed:" not in body
    assert "Crash log withheld" in body
    assert "Feed card header aligns cleanly." not in body
    assert "Screenshot description withheld. Its description is in Admin." in body


def test_ruling_760a_board_name_report_stays_private_with_zero_public_issue_or_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Board-name reports never file an individual issue or enter the public digest."""
    row = SimpleNamespace(
        id=651,
        user_id=int(MARA_ACCOUNT),
        user_email=MARA_EMAIL,
        description=MARA_SENTENCE,
        screenshot_base64=None,
        app_state={
            "kind": "guess_board_name_report",
            "day": "2026-07-01",
            "board": "public",
            "entry_id": 88,
            "user_name": MARA_NAME,
            "user_id": MARA_ACCOUNT,
        },
        category="feature_request",
        backlog_ref=None,
    )

    class _TaskDB:
        async def get(self, model, row_id):
            return row if model.__name__ == "BugReport" and row_id == 651 else None

        async def execute(self, _stmt):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [row]))

    @asynccontextmanager
    async def _fake_session():
        yield _TaskDB()

    created = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@bainluck.com")
    monkeypatch.setattr(gh, "create_github_issue", lambda *a, **k: created.append((a, k)) or (9999, "I_node"))
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    res_issue = create_github_issue_for_bug_report_task.run(651)
    res_digest = digest_external_feature_requests_task.run()
    assert res_issue == {"skipped_private_only": True, "report_id": 651, "kind": "guess_board_name_report"}
    assert res_digest == {"digested": 0}
    assert created == []


def test_ruling_760a_weekly_digest_task_redacts_mara_quill_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """digest_external_feature_requests_task excludes name, account number, sentence, and email."""
    ext_row = SimpleNamespace(
        id=701,
        user_id=int(MARA_ACCOUNT),
        user_email=MARA_EMAIL,
        description=MARA_SENTENCE,
        category="feature_request",
        app_state={"current_page": "/sports", "app_version": "1.1.0", "build_number": "6013"},
        backlog_ref=None,
    )

    class _TaskDB:
        async def get(self, model, row_id):
            if model.__name__ == "User" and row_id == int(MARA_ACCOUNT):
                return SimpleNamespace(id=int(MARA_ACCOUNT), email=MARA_EMAIL, access_level="reader")
            return None

        async def execute(self, _stmt):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ext_row]))

    @asynccontextmanager
    async def _fake_session():
        yield _TaskDB()

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@bainluck.com")
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (7703, "I_node_3"),
    )
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    out = digest_external_feature_requests_task.run()
    assert out == {"digested": 1, "issue_number": 7703}
    title, body, _labels = filed[0]
    _assert_no_mara_pii_or_words(title)
    _assert_no_mara_pii_or_words(body)
    assert "#701" in body
    assert "/sports" in body
    assert "1.1.0 (6013)" in body
    assert "signed in" in body


def test_ruling_760a_admin_report_keeps_typed_words_while_spoofed_app_state_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Admin reports (by ADMIN_USER_EMAILS or User.access_level=='admin') retain their typed words."""
    admin_uid = 9001
    admin_user = SimpleNamespace(id=admin_uid, email="staff-admin@bainluck.com", access_level="admin")
    admin_row = SimpleNamespace(
        id=801,
        user_id=admin_uid,
        user_email="staff-admin@bainluck.com",
        description="Admin note: header button overlaps chart axis at 390px.",
        screenshot_base64=None,
        app_state={"platform": "iOS", "current_page": "/futures/44", "app_version": "1.1.0"},
        category="ui",
        backlog_ref=None,
    )
    spoof_row = SimpleNamespace(
        id=802,
        user_id=None,
        user_email=None,
        description=MARA_SENTENCE,
        screenshot_base64=None,
        app_state={"platform": "iOS", "current_page": "/futures/44", "user_id": str(admin_uid), "user_name": "admin"},
        category="ui",
        backlog_ref=None,
    )

    class _TaskDB:
        async def get(self, model, row_id):
            if model.__name__ == "BugReport":
                return {801: admin_row, 802: spoof_row}.get(row_id)
            if model.__name__ == "User" and row_id == admin_uid:
                return admin_user
            return None

        async def execute(self, _stmt):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    @asynccontextmanager
    async def _fake_session():
        yield _TaskDB()

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (7704 + len(filed), "I_node"),
    )
    monkeypatch.setattr(gh, "add_to_project_board", lambda _nid: None)
    monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", lambda *a, **k: _noop_async())
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    create_github_issue_for_bug_report_task.run(801)
    create_github_issue_for_bug_report_task.run(802)

    assert len(filed) == 2
    admin_title, admin_body, admin_labels = filed[0]
    assert "header button overlaps chart axis at 390px" in admin_title
    assert "Admin note: header button overlaps chart axis at 390px." in admin_body
    assert "reporter:owner" in admin_labels

    spoof_title, spoof_body, spoof_labels = filed[1]
    _assert_no_mara_pii_or_words(spoof_title)
    _assert_no_mara_pii_or_words(spoof_body)
    assert "| User | not signed in |" in spoof_body
    assert "reporter:external" in spoof_labels


def test_ruling_760a_challenge_screen_strips_group_code_while_event_screen_keeps_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Challenge (QUILL7) strips the invite code in title/body/digest while Event Detail keeps its id."""
    challenge_state = {
        "platform": "iOS",
        "device_model": "iPhone 16",
        "os_version": "18.2",
        "current_page": "Challenge (QUILL7)",
        "current_tab": "Discover",
        "app_version": "1.1.0",
        "build_number": "6013",
        "user_name": MARA_NAME,
        "user_id": MARA_ACCOUNT,
    }
    event_state = {
        "platform": "iOS",
        "device_model": "iPhone 16",
        "os_version": "18.2",
        "current_page": "Event Detail (id: 42069)",
        "current_tab": "Feed",
        "app_version": "1.1.0",
        "build_number": "6013",
        "user_name": MARA_NAME,
        "user_id": MARA_ACCOUNT,
    }

    title_challenge = format_issue_title(
        MARA_SENTENCE,
        category="ui",
        app_state=challenge_state,
        report_id=77,
        is_admin=False,
    )
    body_challenge = format_issue_body(
        report_id=77,
        description=MARA_SENTENCE,
        category="ui",
        app_state=challenge_state,
        has_screenshot=False,
        is_admin=False,
        is_signed_in=True,
    )
    # Also check admin body Page row & digest direct page field.
    body_admin_challenge = format_issue_body(
        report_id=78,
        description="Admin challenge report.",
        category="ui",
        app_state=challenge_state,
        has_screenshot=False,
        is_admin=True,
        is_signed_in=True,
    )
    digest_body = format_digest_body(
        [
            {
                "id": 77,
                "category": "feature_request",
                "page": "Challenge (QUILL7)",
                "app_state": challenge_state,
                "description": MARA_SENTENCE,
                "is_admin": False,
                "is_signed_in": True,
            },
            {
                "id": 79,
                "category": "feature_request",
                "app_state": event_state,
                "description": MARA_SENTENCE,
                "is_admin": False,
                "is_signed_in": True,
            },
        ],
        week_label="2026-07-01",
    )

    for text in (title_challenge, body_challenge, body_admin_challenge, digest_body):
        assert "QUILL7" not in text
        assert "Challenge (QUILL7)" not in text
    _assert_no_mara_pii_or_words(title_challenge)
    _assert_no_mara_pii_or_words(body_challenge)
    _assert_no_mara_pii_or_words(digest_body)

    assert title_challenge == "[Bug Report] rage shake (ui) on Challenge (report #77)"
    unknown_cat_title = format_issue_title(
        MARA_SENTENCE,
        category="bug",
        app_state=challenge_state,
        report_id=77,
        is_admin=False,
    )
    assert unknown_cat_title == "[Bug Report] other on Challenge (report #77)"
    assert "| Page | Challenge |" in body_challenge
    assert "| Page | Challenge |" in body_admin_challenge
    assert "| #77 | rage shake (feature_request) | Challenge |" in digest_body
    # Without DB verification, Event Detail (id: 42069) simplifies to its kind alone.
    assert "| #79 | rage shake (feature_request) | Event Detail |" in digest_body
    assert "42069" not in digest_body

    assert "on Event Detail (report #79)" in format_issue_title(
        MARA_SENTENCE, category="ui", app_state=event_state, report_id=79, is_admin=False
    )
    assert "| Page | Event Detail |" in format_issue_body(
        79, MARA_SENTENCE, "ui", event_state, False, is_admin=False, is_signed_in=True
    )
    # When server records verify Event 42069 exists, Event Detail keeps its id through title, body, and digest.
    class _VerifiedEventDB:
        async def execute(self, stmt):
            sql = str(stmt).lower()
            if "events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: 42069)
            return SimpleNamespace(scalar_one_or_none=lambda: None)

    verified_event_screen = asyncio.run(
        resolve_public_report_screen(event_state, db=_VerifiedEventDB(), is_admin=False)
    )
    assert verified_event_screen == "Event Detail (id: 42069)"
    assert "Event Detail (id: 42069)" in format_issue_title(
        MARA_SENTENCE,
        category="ui",
        app_state=event_state,
        report_id=79,
        is_admin=False,
        verified_screen=verified_event_screen,
    )
    assert "| Page | Event Detail (id: 42069) |" in format_issue_body(
        79,
        MARA_SENTENCE,
        "ui",
        event_state,
        False,
        is_admin=False,
        is_signed_in=True,
        verified_screen=verified_event_screen,
    )
    assert "Event Detail (id: 42069)" in format_digest_body(
        [{"id": 79, "category": "feature_request", "app_state": event_state, "verified_screen": verified_event_screen}],
        week_label="2026-07-01",
    )

    bug_row = SimpleNamespace(
        id=77,
        user_id=int(MARA_ACCOUNT),
        user_email=MARA_EMAIL,
        description=MARA_SENTENCE,
        screenshot_base64=None,
        app_state=dict(challenge_state),
        category="ui",
        backlog_ref=None,
    )
    fr_row = SimpleNamespace(
        id=177,
        user_id=int(MARA_ACCOUNT),
        user_email=MARA_EMAIL,
        description=MARA_SENTENCE,
        screenshot_base64=None,
        app_state=dict(challenge_state),
        category="feature_request",
        backlog_ref=None,
    )

    class _TaskDB:
        async def get(self, model, row_id):
            if model.__name__ == "BugReport" and row_id == 77:
                return bug_row
            if model.__name__ == "User" and row_id == int(MARA_ACCOUNT):
                return SimpleNamespace(id=int(MARA_ACCOUNT), email=MARA_EMAIL, access_level="reader")
            return None

        async def execute(self, _stmt):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [fr_row]))

    @asynccontextmanager
    async def _fake_session():
        yield _TaskDB()

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@bainluck.com")
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (7800 + len(filed), "I_node"),
    )
    monkeypatch.setattr(gh, "add_to_project_board", lambda _nid: None)
    monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", lambda *a, **k: _noop_async())
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    create_github_issue_for_bug_report_task.run(77)
    digest_external_feature_requests_task.run()
    assert len(filed) == 2

    issue_title, issue_body, _ = filed[0]
    digest_title, digest_task_body, _ = filed[1]
    for text in (issue_title, issue_body, digest_title, digest_task_body):
        assert "QUILL7" not in text
        _assert_no_mara_pii_or_words(text)
    assert "on Challenge (report #77)" in issue_title
    assert "| Page | Challenge |" in issue_body
    assert "| #177 | rage shake (feature_request) | Challenge |" in digest_task_body
    assert bug_row.app_state["current_page"] == "Challenge (QUILL7)"
    assert fr_row.app_state["current_page"] == "Challenge (QUILL7)"


def test_call_289_five_markers_across_all_metadata_fields_crash_log_and_picture_description() -> None:
    """Checker's 5 markers placed in any metadata field, crash_log, or picture description stay out publicly."""
    markers = (MARA_NAME, MARA_ACCOUNT, MARA_SENTENCE, MARA_EMAIL, "QUILL7")

    for marker in markers:
        # 1. Kind, category, and source spoofing
        for state_override in (
            {"kind": marker, "current_page": "Discover"},
            {"source": "testflight", "testflight_kind": marker, "current_page": "Discover"},
        ):
            t = format_issue_title(marker, category=marker, app_state=state_override, report_id=91, is_admin=False)
            b = format_issue_body(91, marker, marker, state_override, False, is_admin=False, is_testflight=False)
            d = format_digest_body(
                [{"id": 91, "kind": marker, "category": marker, "app_state": state_override, "description": marker}],
                week_label="2026-07-01",
            )
            for out in (t, b, d):
                assert marker not in out
                assert "Auto-created from TestFlight" not in b

        # 2. Screen fields (current_page, current_tab, screen, screen_name, page, and invalid bracketed strings)
        for screen_val in (
            marker,
            f"Team Detail ({marker})",
            f"Sport Category ({marker})",
            f"Event Detail (id: {marker})" if marker != MARA_ACCOUNT else marker,
            f"Custom Page ({marker})",
        ):
            st = {"current_page": screen_val}
            t = format_issue_title("broken", category="ui", app_state=st, report_id=92, is_admin=False)
            b = format_issue_body(92, "broken", "ui", st, False, is_admin=False)
            d = format_digest_body(
                [{"id": 92, "category": "feature_request", "screen": screen_val, "page": screen_val, "app_state": st}],
                week_label="2026-07-01",
            )
            for out in (t, b, d):
                assert marker not in out
            assert "other screen" in t
            assert "| Page | other screen |" in b
            assert "| other screen |" in d

        # 3. Dotted version / OS / platform / device_model / network
        bad_context = {
            "current_page": "Discover",
            "app_version": marker,
            "os_version": marker,
            "platform": marker,
            "device_model": marker,
            "network": marker,
            # For text/symbol/code markers, build_number/build must reject too; bare digits-only MARA_ACCOUNT tests dotted app_version.
            **({"build_number": marker} if marker != MARA_ACCOUNT else {}),
        }
        b_ctx = format_issue_body(93, "broken", "ui", bad_context, False, is_admin=False)
        d_ctx = format_digest_body(
            [{"id": 93, "category": "feature_request", "app_state": bad_context, **({"build": marker} if marker != MARA_ACCOUNT else {})}],
            week_label="2026-07-01",
        )
        assert marker not in b_ctx
        assert marker not in d_ctx
        assert "| Platform | unknown unknown, unknown |" in b_ctx
        assert "| Build | unknown |" in b_ctx
        assert "| Network | unknown |" in b_ctx
        assert "| unknown |" in d_ctx

        # 4. Crash log and picture-derived description withheld for non-admin
        tf_state = {
            "source": "testflight",
            "testflight_kind": "crash",
            "current_page": "TestFlight feedback",
            "crash_log": f"Thread 0 Crashed:\n{marker}\n0 Bain Luck 0x1",
        }
        tf_body = format_issue_body(
            94,
            marker,
            "ios",
            tf_state,
            has_screenshot=True,
            screenshot_summary=f"- Search screen shows {marker} at the top.",
            is_admin=False,
            is_testflight=True,
        )
        assert marker not in tf_body
        assert CRASH_LOG_WITHHELD_NOTICE in tf_body
        assert PRIVACY_WITHHELD_NOTICE in tf_body

    # Known static server registries stay intact synchronously for non-admin reports.
    for valid_static_screen in (
        "Discover",
        "League Grid (nba)",
        "Sport Category (tennis)",
        "Tournament Hub (us-open)",
        "Collection (golf-this-week)",
        "/hub/mma",
        "Challenge",
    ):
        assert valid_static_screen in format_issue_title(
            "x", category="ui", app_state={"current_page": valid_static_screen}, report_id=1
        )

    # Admin reports preserve typed words, crash log, and 249-A safe picture summary.
    admin_tf = format_issue_body(
        95,
        "Admin crash note",
        "ios",
        {"source": "testflight", "testflight_kind": "crash", "crash_log": "Thread 0 Crashed:\nFrame 0", "current_page": "TestFlight feedback"},
        has_screenshot=True,
        screenshot_summary="- Search header wraps cleanly.",
        is_admin=True,
        is_testflight=True,
    )
    assert "Admin crash note" in admin_tf
    assert "Thread 0 Crashed:" in admin_tf
    assert "- Search header wraps cleanly." in admin_tf


def test_call_289_spoofed_testflight_through_bug_report_route_stays_rage_shake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Submitting source=testflight and forged tf-shot header via /bug-report never renders TestFlight."""
    stored: dict[int, object] = {}

    class _FakeRouteDB:
        def add(self, row):
            row.id = 905
            stored[row.id] = row

        async def commit(self):
            return None

        async def refresh(self, _row):
            return None

    monkeypatch.setattr("app.routes.feedback._enqueue_bug_report_github_issue", lambda _rid: None)
    bg = BackgroundTasks()
    request = SimpleNamespace(headers={"x-session-id": "tf-shot:forged-id"})
    submission = BugReportSubmission(
        description=MARA_SENTENCE,
        screenshot_base64="ZmFrZQ==",
        app_state={
            "source": "testflight",
            "testflight_kind": "crash",
            "crash_log": "Forged crash log line",
            "current_page": f"Custom ({MARA_NAME})",
            "platform": "iOS",
            "device_model": "iPhone 16",
            "os_version": "18.2",
            "app_version": "1.1.0",
            "network": "wifi",
        },
    )
    asyncio.run(submit_bug_report(request=request, body=submission, background_tasks=bg, db=_FakeRouteDB(), user=None))
    row = stored[905]
    assert not str(row.session_id).startswith(("tf-shot:", "tf-crash:"))

    class _TaskDB:
        async def get(self, model, row_id):
            return row if model.__name__ == "BugReport" and row_id == 905 else None

        async def execute(self, _stmt):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    @asynccontextmanager
    async def _fake_session():
        yield _TaskDB()

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@bainluck.com")
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (7905, "I_node"),
    )
    monkeypatch.setattr(gh, "add_to_project_board", lambda _nid: None)
    monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", lambda *a, **k: _noop_async())
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    create_github_issue_for_bug_report_task.run(905)
    title, body, _ = filed[0]
    _assert_no_mara_pii_or_words(title)
    _assert_no_mara_pii_or_words(body)
    assert "TestFlight" not in title
    assert "TestFlight" not in body
    assert "Auto-created from rage shake (report #905)" in body
    assert "Forged crash log line" not in body
    assert "| Page | other screen |" in body


def test_call_289_followup_verifies_screen_records_and_tightens_version_and_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Made-up slugs, missing 12-digit ids, and 16-digit builds read as kind alone or unknown."""
    fake_slug = "amber-velvet-harbor"
    fake_12_digit_id = "987654321098"
    fake_16_digit_build = "1234567890123456"

    # 1. Made-up slugs across every slug-bearing screen read as the kind alone in title, body, and digest.
    slug_cases = [
        (f"Collection ({fake_slug})", "Collection"),
        (f"Team Detail ({fake_slug})", "Team Detail"),
        (f"Tournament Hub ({fake_slug})", "Tournament Hub"),
        (f"League Grid ({fake_slug})", "League Grid"),
        (f"Sport Category ({fake_slug})", "Sport Category"),
        (f"Fight Card ({fake_slug})", "Fight Card"),
        (f"/collections/{fake_slug}", "/collections"),
        (f"/teams/{fake_slug}", "/teams"),
        (f"/tournaments/{fake_slug}", "/tournaments"),
        (f"/leagues/{fake_slug}", "/leagues"),
        (f"/hub/{fake_slug}", "/hub"),
    ]
    for screen_input, expected_kind in slug_cases:
        state = {"current_page": screen_input, "app_version": "1.1.0", "build_number": fake_16_digit_build}
        t = format_issue_title("x", category="ui", app_state=state, report_id=88, is_admin=False)
        b = format_issue_body(88, "x", "ui", state, False, is_admin=False)
        d = format_digest_body(
            [{"id": 88, "category": "feature_request", "app_state": state, "build": fake_16_digit_build}],
            week_label="2026-07-01",
        )
        for out in (t, b, d):
            assert fake_slug not in out
            assert fake_16_digit_build not in out
        assert f"on {expected_kind} (report #88)" in t
        assert f"| Page | {expected_kind} |" in b
        assert "| Build | 1.1.0 |" in b
        assert f"| {expected_kind} | unknown |" in d

    # 2. Missing 12-digit IDs read as the kind alone across title, body, and digest; pure 16-digit build -> unknown.
    id_cases = [
        (f"Event Detail (id: {fake_12_digit_id})", "Event Detail"),
        (f"Futures Detail (id: {fake_12_digit_id})", "Futures Detail"),
        (f"Event Models ({fake_12_digit_id})", "Event Models"),
        (f"/events/{fake_12_digit_id}", "/events"),
        (f"/futures/{fake_12_digit_id}", "/futures"),
    ]
    for screen_input, expected_kind in id_cases:
        state = {"current_page": screen_input, "build_number": fake_16_digit_build}
        t = format_issue_title("x", category="ui", app_state=state, report_id=89, is_admin=False)
        b = format_issue_body(89, "x", "ui", state, False, is_admin=False)
        d = format_digest_body(
            [{"id": 89, "category": "feature_request", "app_state": state, "build": f"1.1.0 ({fake_16_digit_build})"}],
            week_label="2026-07-01",
        )
        for out in (t, b, d):
            assert fake_12_digit_id not in out
            assert fake_16_digit_build not in out
        assert f"on {expected_kind} (report #89)" in t
        assert f"| Page | {expected_kind} |" in b
        assert "| Build | unknown |" in b
        assert f"| {expected_kind} | unknown |" in d

    # 3. Tight version & build bounds: up to 3 numbers of 1-3 digits + 1-6 digit build allowed; larger rejected.
    for bad_ver, bad_bld in (
        ("1.2.3.4", "1234567"),
        ("1234.1.0", "1234567890123456"),
        ("1.1000.0", "9999999"),
    ):
        b = format_issue_body(
            90, "x", "ui", {"current_page": "Discover", "app_version": bad_ver, "build_number": bad_bld}, False
        )
        d = format_digest_body(
            [{"id": 90, "build": f"{bad_ver} ({bad_bld})", "app_state": {"current_page": "Discover"}}],
            week_label="2026-07-01",
        )
        assert "| Build | unknown |" in b
        assert "| Discover | unknown |" in d

    good_b = format_issue_body(
        91, "x", "ui", {"current_page": "Discover", "app_version": "12.345.6", "build_number": "123456"}, False
    )
    assert "| Build | 12.345.6 (123456) |" in good_b

    # 4. End-to-end tasks verify against DB records: unverified 12-digit ID & made-up slug drop; existing Team/Event keep.
    real_team_slug = "boston-celtics-nba"
    real_event_id = 778899

    class _MixedRecordDB:
        async def get(self, model, row_id):
            if model.__name__ == "BugReport":
                return reports_by_id.get(row_id)
            return None

        async def execute(self, stmt):
            sql = str(stmt).lower()
            params = stmt.compile().params if hasattr(stmt, "compile") else {}
            if "bug_reports" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [missing_fr, verified_fr]))
            if "from events" in sql or "events.id" in sql:
                found = real_event_id if real_event_id in params.values() else None
                return SimpleNamespace(scalar_one_or_none=lambda: found)
            if "from teams" in sql or "teams.slug" in sql:
                found = 44 if real_team_slug in params.values() else None
                return SimpleNamespace(scalar_one_or_none=lambda: found)
            return SimpleNamespace(scalar_one_or_none=lambda: None, scalars=lambda: SimpleNamespace(all=lambda: []))

    missing_bug = SimpleNamespace(
        id=951,
        user_id=None,
        user_email=None,
        session_id="anon-1",
        description=MARA_SENTENCE,
        screenshot_base64=None,
        app_state={
            "current_page": f"Event Detail (id: {fake_12_digit_id})",
            "app_version": "1.1.0",
            "build_number": fake_16_digit_build,
        },
        category="ui",
        backlog_ref=None,
    )
    verified_bug = SimpleNamespace(
        id=952,
        user_id=None,
        user_email=None,
        session_id="anon-2",
        description="Team page spacing",
        screenshot_base64=None,
        app_state={"current_page": f"Team Detail ({real_team_slug})", "app_version": "1.1.0", "build_number": "6014"},
        category="ui",
        backlog_ref=None,
    )
    missing_fr = SimpleNamespace(
        id=953,
        user_id=None,
        user_email=None,
        session_id="anon-3",
        description="Please add widgets",
        screenshot_base64=None,
        app_state={"current_page": f"Collection ({fake_slug})", "app_version": "1.2.3.4", "build_number": fake_16_digit_build},
        category="feature_request",
        backlog_ref=None,
    )
    verified_fr = SimpleNamespace(
        id=954,
        user_id=None,
        user_email=None,
        session_id="anon-4",
        description="Event scroll",
        screenshot_base64=None,
        app_state={"current_page": f"Event Detail (id: {real_event_id})", "app_version": "1.1.0", "build_number": "6014"},
        category="feature_request",
        backlog_ref=None,
    )
    reports_by_id = {951: missing_bug, 952: verified_bug}

    @asynccontextmanager
    async def _fake_session():
        yield _MixedRecordDB()

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@bainluck.com")
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (8100 + len(filed), "I_node"),
    )
    monkeypatch.setattr(gh, "add_to_project_board", lambda _nid: None)
    monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", lambda *a, **k: _noop_async())
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    create_github_issue_for_bug_report_task.run(951)
    create_github_issue_for_bug_report_task.run(952)
    digest_external_feature_requests_task.run()
    assert len(filed) == 3

    t_missing, b_missing, _ = filed[0]
    assert fake_12_digit_id not in t_missing and fake_12_digit_id not in b_missing
    assert fake_16_digit_build not in b_missing
    assert "on Event Detail (report #951)" in t_missing
    assert "| Page | Event Detail |" in b_missing
    assert "| Build | 1.1.0 |" in b_missing

    t_verified, b_verified, _ = filed[1]
    assert f"on Team Detail ({real_team_slug}) (report #952)" in t_verified
    assert f"| Page | Team Detail ({real_team_slug}) |" in b_verified
    assert "| Build | 1.1.0 (6014) |" in b_verified

    _d_title, d_body, _ = filed[2]
    assert fake_slug not in d_body
    assert fake_16_digit_build not in d_body
    assert "| #953 | rage shake (feature_request) | Collection | unknown |" in d_body
    assert f"| #954 | rage shake (feature_request) | Event Detail (id: {real_event_id}) | 1.1.0 (6014) |" in d_body


def test_ruling_760a_testflight_admin_account_email_keeps_words_and_never_leaks_address(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """TestFlight tester matching an admin DB account keeps words & summary with zero address leaks."""
    import logging

    admin_tf_email = "Tess.Admin@Example.com"
    non_admin_tf_email = "Reader.Tester@Example.com"
    admin_phrase = "Live blend hero read 17.9% in the final minute"
    non_admin_phrase = "Private stranger phrase beta-9921"

    admin_event = tf.FeedbackEvent(tf.SCREENSHOT, "tf-admin-shot-1")
    admin_fields = tf.bug_report_fields(
        admin_event,
        {
            "attributes": {
                "comment": admin_phrase,
                "email": f"  {admin_tf_email} ",
                "devicePlatform": "iOS",
                "deviceModel": "iPhone17,1",
                "osVersion": "27.2",
                "appVersion": "1.1.0",
                "buildNumber": "6014",
                "connectionType": "WIFI",
            },
            "screenshot_base64": "ZmFrZQ==",
        },
    )
    reader_event = tf.FeedbackEvent(tf.SCREENSHOT, "tf-reader-shot-2")
    reader_fields = tf.bug_report_fields(
        reader_event,
        {
            "attributes": {
                "comment": non_admin_phrase,
                "email": non_admin_tf_email,
                "devicePlatform": "iOS",
                "deviceModel": "iPhone17,1",
                "osVersion": "27.2",
                "appVersion": "1.1.0",
                "buildNumber": "6014",
                "connectionType": "WIFI",
            },
            "screenshot_base64": "ZmFrZQ==",
        },
    )

    admin_row = SimpleNamespace(
        id=910,
        session_id=admin_fields["session_id"],
        user_id=None,
        user_email=admin_fields["user_email"],
        description=admin_fields["description"],
        screenshot_base64=admin_fields["screenshot_base64"],
        app_state=admin_fields["app_state"],
        category=admin_fields["category"],
        backlog_ref=None,
    )
    reader_row = SimpleNamespace(
        id=911,
        session_id=reader_fields["session_id"],
        user_id=None,
        user_email=reader_fields["user_email"],
        description=reader_fields["description"],
        screenshot_base64=reader_fields["screenshot_base64"],
        app_state=reader_fields["app_state"],
        category=reader_fields["category"],
        backlog_ref=None,
    )
    admin_user = SimpleNamespace(id=777, email=admin_tf_email.lower(), access_level="admin")
    reader_user = SimpleNamespace(id=778, email=non_admin_tf_email.lower(), access_level="reader")
    rows_by_id = {910: admin_row, 911: reader_row}

    class _TaskDB:
        def __init__(self):
            self.active_report_id = 910

        async def get(self, model, row_id):
            if model.__name__ == "BugReport":
                self.active_report_id = row_id
                return rows_by_id.get(row_id)
            return None

        async def execute(self, stmt):
            sql_text = str(stmt)
            if "FROM users" in sql_text:
                user_list = [admin_user] if self.active_report_id == 910 else [reader_user]
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: user_list))
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    db = _TaskDB()

    @asynccontextmanager
    async def _fake_session():
        yield db

    filed: list[tuple[str, str, list[str]]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.setattr(
        "app.services.testflight_feedback.summarize_testflight_screenshot",
        lambda *a, **k: "- Event header reads Bayfront Hawks 17.9% vs Northshore Falcons 82.1%.",
    )
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: filed.append((title, body, labels)) or (8000 + len(filed), f"I_{len(filed)}"),
    )
    monkeypatch.setattr(gh, "add_to_project_board", lambda _nid: None)
    monkeypatch.setattr("app.tasks.bug_report_owner_email.send_owner_bug_report_email", lambda *a, **k: _noop_async())
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    with caplog.at_level(logging.DEBUG):
        assert create_github_issue_for_bug_report_task.run(910) == {"issue_number": 8001, "report_id": 910}
        assert create_github_issue_for_bug_report_task.run(911) == {"issue_number": 8002, "report_id": 911}

    admin_title, admin_body, admin_labels = filed[0]
    assert admin_phrase in admin_title
    assert admin_phrase in admin_body
    assert "Bayfront Hawks 17.9% vs Northshore Falcons 82.1%." in admin_body
    assert "reporter:owner" in admin_labels

    reader_title, reader_body, reader_labels = filed[1]
    assert non_admin_phrase not in reader_title
    assert non_admin_phrase not in reader_body
    assert "Bayfront Hawks 17.9% vs Northshore Falcons 82.1%." not in reader_body
    assert "Typed report words withheld (Ruling 760: A)" in reader_body
    assert "Screenshot description withheld. Its description is in Admin." in reader_body
    assert "reporter:external" in reader_labels

    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for addr in (admin_tf_email, admin_tf_email.lower(), non_admin_tf_email, non_admin_tf_email.lower()):
        for text in (admin_title, admin_body, " ".join(admin_labels), reader_title, reader_body, " ".join(reader_labels), all_logs):
            assert addr not in text


def test_ruling_760a_digest_excludes_admin_testflight_email_and_hides_non_admin_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Weekly digest excludes TestFlight feature requests from admin DB accounts and never emits addresses."""
    from datetime import datetime as _dt, timezone as _tz
    import app.tasks as tasks_mod

    admin_tf_email = "digest-admin@example.com"
    reader_tf_email = "digest-reader@example.com"
    tf_admin_fr = SimpleNamespace(
        id=920,
        session_id="tf-shot:fr-1",
        user_id=None,
        user_email=admin_tf_email,
        description="Admin TestFlight idea",
        category="feature_request",
        app_state={"source": "testflight", "current_page": "TestFlight feedback"},
        backlog_ref=None,
        created_at=_dt.now(_tz.utc),
    )
    tf_reader_fr = SimpleNamespace(
        id=921,
        session_id="tf-shot:fr-2",
        user_id=None,
        user_email=reader_tf_email,
        description="Reader TestFlight secret idea",
        category="feature_request",
        app_state={"source": "testflight", "current_page": "TestFlight feedback"},
        backlog_ref=None,
        created_at=_dt.now(_tz.utc),
    )
    admin_user = SimpleNamespace(id=881, email=admin_tf_email, access_level="owner")

    class _DigestDB:
        def __init__(self):
            self.calls = 0

        async def execute(self, stmt):
            sql_text = str(stmt)
            if "FROM bug_reports" in sql_text:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [tf_admin_fr, tf_reader_fr]))
            if "FROM users" in sql_text:
                self.calls += 1
                rows = [admin_user] if self.calls == 1 else []
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    db = _DigestDB()

    @asynccontextmanager
    async def _fake_session():
        yield db

    digests: list[tuple[str, str]] = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.setattr(
        gh,
        "create_github_issue",
        lambda title, body, labels: digests.append((title, body)) or (8010, "I_digest"),
    )
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)

    out = tasks_mod.digest_external_feature_requests_task.run()
    assert out == {"digested": 1, "issue_number": 8010}
    digest_body = digests[0][1]
    assert "#921" in digest_body
    assert "#920" not in digest_body
    assert admin_tf_email not in digest_body
    assert reader_tf_email not in digest_body
    assert "Reader TestFlight secret idea" not in digest_body


def test_ruling_760a_no_admin_token_or_triage_context_in_workflow_or_routes() -> None:
    """#15534: public triage workflow and admin engagement routes stay free of triage-context/ADMIN_TOKEN."""
    from pathlib import Path
    from app.routes import admin_engagement

    root = Path(__file__).resolve().parents[2]
    wf = (root / ".github" / "workflows" / "bug-report-triage.yml").read_text()
    assert "ADMIN_TOKEN" not in wf
    assert "triage-context" not in wf
    assert "fetch_bug_report_triage_context" not in wf
    assert not (root / "scripts" / "fetch_bug_report_triage_context.py").exists()
    assert not hasattr(admin_engagement, "get_bug_report_triage_context")


def test_held_and_preview_container_slugs_fail_closed_to_kind_only_15399(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Checker re-read 15399: held, disabled, preview, and suspended container slugs render kind alone."""
    held_cases = (
        ("Collection (biggest-movers-today)", "Collection", "biggest-movers-today"),
        ("/collections/biggest-movers-this-week", "/collections", "biggest-movers-this-week"),
        ("Collection (roundup-awards-84th-golden-globe-awards)", "Collection", "roundup-awards-84th-golden-globe-awards"),
        ("Collection (roundup-cfp-selected-field-2026)", "Collection", "roundup-cfp-selected-field-2026"),
        ("Collection (machinery-splits)", "Collection", "machinery-splits"),
        ("/collections/machinery-college-basketball-slate", "/collections", "machinery-college-basketball-slate"),
    )
    for raw_screen, expected_fallback, held_slug in held_cases:
        st = {"current_page": raw_screen, "app_version": "1.1.0", "build_number": "6014"}
        resolved = asyncio.run(resolve_public_report_screen(st, db=None, is_admin=False))
        assert resolved == expected_fallback
        title = format_issue_title("broken", category="ui", app_state=st, report_id=961, is_admin=False)
        body = format_issue_body(
            961,
            "broken",
            "ui",
            st,
            has_screenshot=False,
            is_admin=False,
            verified_screen=resolved,
        )
        digest = format_digest_body(
            [{"id": 961, "category": "feature_request", "app_state": st, "verified_screen": resolved}],
            week_label="2026-07-01",
        )
        assert held_slug not in title
        assert held_slug not in body
        assert held_slug not in digest
        assert f"on {expected_fallback} (report #961)" in title
        assert f"| Page | {expected_fallback} |" in body
        assert f"| #961 | rage shake (feature_request) | {expected_fallback} |" in digest

    # Unheld, public, enabled collection continues to resolve when not suspended.
    ok_state = {"current_page": "Collection (golf-this-week)"}
    assert asyncio.run(resolve_public_report_screen(ok_state, db=None, is_admin=False)) == "Collection (golf-this-week)"

    # Runtime suspension hides a previously served kind immediately (no stale cache).
    from app.utils import grouping_licence_registry as glr

    orig_load = glr.load_grouping_licences
    monkeypatch.setattr(
        glr,
        "load_grouping_licences",
        lambda *a, **k: {
            **(orig_load(*a, **k)),
            "kinds": {
                **((orig_load(*a, **k)).get("kinds") or {}),
                "week_events": {"kind": "week_events", "status": "SUSPENDED"},
            },
        },
    )
    suspended_screen = asyncio.run(resolve_public_report_screen(ok_state, db=None, is_admin=False))
    assert suspended_screen == "Collection"
    assert "golf-this-week" not in format_issue_title("broken", category="ui", app_state=ok_state, report_id=962)


async def _noop_async():
    return None


def test_admin_report_and_crash_log_strip_email_before_truncation_or_digest():
    """Admin typed text, crash logs, and digest rows strip email-shaped tokens before shortening."""
    from app.tasks.bug_report_github import (
        format_digest_body,
        format_issue_body,
        format_issue_title,
    )

    leaked = "admin.guard.sample@example.test"
    # Place address across the 77-char title truncation boundary and inside 100-char digest cut.
    prefix = "Button overlap on team page when scrolling quickly " + ("x" * 20)
    description = f"{prefix} {leaked} after login"
    crash_log = "\n".join(
        [
            "Exception Type: SIGSEGV",
            f"Diagnostic user={leaked} context",
            *[f"frame {i}: AppModule 0x100{i}" for i in range(65)],
        ]
    )
    app_state = {
        "source": "testflight",
        "kind": "TestFlight screenshot",
        "platform": "iOS",
        "os_version": "18.2",
        "device_model": "iPhone16,1",
        "screen": "Events List",
        "crash_log": crash_log,
    }

    title = format_issue_title(
        description,
        category="ui",
        app_state=app_state,
        report_id=971,
        is_admin=True,
        is_testflight=True,
    )
    body = format_issue_body(
        report_id=971,
        description=description,
        category="ui",
        app_state=app_state,
        has_screenshot=True,
        is_admin=True,
        is_signed_in=True,
        is_testflight=True,
    )
    digest = format_digest_body(
        [
            {
                "id": 971,
                "category": "feature_request",
                "app_state": app_state,
                "description": description,
                "is_admin": True,
                "is_signed_in": True,
                "is_testflight": True,
            }
        ],
        "2025-01-15",
    )

    for text in (title, body, digest):
        assert leaked not in text
        assert "admin.guard.sample" not in text
        assert "@example.test" not in text
    assert "[redacted]" in title or "[reda" in title
    assert "[redacted]" in body
    assert "[redacted]" in digest
    short_title = format_issue_title(
        f"Crash after {leaked}",
        category="ui",
        app_state=app_state,
        report_id=971,
        is_admin=True,
        is_testflight=True,
    )
    assert leaked not in short_title and "[redacted]" in short_title
    assert "Button overlap on team page" in title
    assert "Exception Type: SIGSEGV" in body


def test_failed_sender_lookup_hides_params_and_redacts_logs_and_digest(monkeypatch, caplog):
    """Worker engine hides SQL bind parameters and digest failures keep only safe type+message."""
    import logging
    from contextlib import asynccontextmanager
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from sqlalchemy import create_engine as create_sync_engine, func, select
    from sqlalchemy.exc import SQLAlchemyError

    import app.tasks as tasks_mod
    import app.tasks.base as tasks_base
    import app.tasks.bug_report_github as gh
    import app.tasks.redis_state as redis_state
    from app.models.models import User

    secret_email = "mara.quill.lookup@example.test"

    # 1. Production worker engine asks SQLAlchemy for hide_parameters=True; verify
    #    on a separately built disposable sync engine so no shared async engine leaks.
    captured_kwargs = {}

    def _capture_engine(_url, **kwargs):
        captured_kwargs.update(kwargs)
        return object()

    with monkeypatch.context() as mp:
        mp.setattr(tasks_base, "create_async_engine", _capture_engine)
        tasks_base._get_task_engine()
    assert captured_kwargs.get("hide_parameters") is True

    probe_engine = create_sync_engine(
        "sqlite:///:memory:",
        hide_parameters=captured_kwargs["hide_parameters"],
    )
    try:
        with pytest.raises(SQLAlchemyError) as db_exc_info:
            with probe_engine.connect() as conn:
                conn.execute(
                    select(User).where(func.lower(func.trim(User.email)) == secret_email)
                )
        assert secret_email not in str(db_exc_info.value)
    finally:
        probe_engine.dispose()

    # 2. Digest run whose sender lookup fails keeps email out of every log line and digest entry.
    row = SimpleNamespace(
        id=972,
        category="feature_request",
        app_state={"screen": "Settings"},
        description="Feature idea",
        user_id=None,
        user_email=secret_email,
        session_id="tf-feedback-972",
        created_at=datetime.now(timezone.utc),
    )

    class _Scalars:
        def all(self):
            return [row]

    class _ListResult:
        def scalars(self):
            return _Scalars()

    calls = {"n": 0}

    class _FailingLookupDB:
        async def execute(self, _stmt):
            calls["n"] += 1
            if calls["n"] == 1:
                return _ListResult()
            raise RuntimeError(f"lookup query failed for parameter {secret_email}")

    @asynccontextmanager
    async def _fake_session():
        yield _FailingLookupDB()

    recorded = []
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setattr(gh, "is_owner_email", lambda _e: False)
    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)
    monkeypatch.setattr(redis_state, "record_task_started", lambda *_a, **_k: None)
    monkeypatch.setattr(redis_state, "record_task_label", lambda *_a, **_k: None)
    monkeypatch.setattr(redis_state, "touch_worker_liveness", lambda *_a, **_k: None)
    monkeypatch.setattr(
        redis_state,
        "record_task_failure",
        lambda task_name, duration_ms, error, **kw: recorded.append((task_name, error, kw)),
    )

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RuntimeError) as task_exc_info:
            tasks_mod.digest_external_feature_requests_task.run()

    assert secret_email not in str(task_exc_info.value)
    assert "RuntimeError" in str(task_exc_info.value)
    assert secret_email not in caplog.text
    assert len(recorded) == 1
    task_name, recorded_err, recorded_kw = recorded[0]
    assert task_name == "feature_request_digest"
    assert "RuntimeError" in recorded_err
    assert secret_email not in recorded_err
    assert secret_email not in str(recorded_kw)
