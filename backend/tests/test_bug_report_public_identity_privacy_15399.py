"""#15399 / Ruling 760: A guards: support reports never publish sender identity or non-admin typed words."""

from __future__ import annotations

import asyncio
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
)

MARA_NAME = "Mara Quill"
MARA_ACCOUNT = "482917"
MARA_EMAIL = "mara.quill@example.invalid"
MARA_SENTENCE = f"My name is Mara Quill (acct 482917) and you can reach me at {MARA_EMAIL} when live odds freeze."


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
    assert "| Page | /futures/123 |" in body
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
    assert "rage shake (ios)" in title and "/futures/999" in title and "report #501" in title
    assert "| Kind | rage shake (ios) |" in body
    assert "| Page | /futures/999 |" in body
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
    assert "Event Detail (id: 42069)" in digest_body

    # Verify event screen keeps its id through title, body, and end-to-end tasks, and private row keeps QUILL7.
    assert "Event Detail (id: 42069)" in format_issue_title(
        MARA_SENTENCE, category="ui", app_state=event_state, report_id=79, is_admin=False
    )
    assert "| Page | Event Detail (id: 42069) |" in format_issue_body(
        79, MARA_SENTENCE, "ui", event_state, False, is_admin=False, is_signed_in=True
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

    # Check valid dotted/slugged/id screens & standard device metadata remain intact for non-admin.
    for valid_screen in (
        "Discover",
        "Event Detail (id: 42069)",
        "Futures Detail (id: 108239)",
        "League Grid (nba)",
        "Sport Category (tennis)",
        "Team Detail (boston-celtics-nba)",
        "Tournament Hub (world-cup)",
        "Collection (nfl-week-15)",
        "Fight Card (ufc-310)",
        "Event Models (42069)",
        "Challenge",
    ):
        assert valid_screen in format_issue_title("x", category="ui", app_state={"current_page": valid_screen}, report_id=1)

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


async def _noop_async():
    return None
