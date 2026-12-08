from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.tasks.bug_notifications import (
    BUG_FIXED_EMAIL_CUTOFF_UTC,
    BUG_FIXED_EMAIL_SUBJECT,
    MAX_BUG_FIXED_EMAILS_PER_RUN,
    _build_gmail_message,
    build_bug_fixed_email_prompt_body,
    build_bug_fixed_email_prompt_input,
    format_bug_fixed_email_html,
    send_bug_fixed_email,
    sync_resolved_bug_reports_and_notify,
)


class _Result:
    def __init__(self, report):
        self.report = report

    def scalar_one_or_none(self):
        return self.report


class _Session:
    def __init__(self, report):
        self.report = report

    async def execute(self, _statement):
        return _Result(self.report)


def _report(**overrides):
    defaults = {
        "id": 123,
        "user_email": "jane.doe@example.com",
        "notification_sent_at": None,
        "status": "fixed",
        "description": "The Discover card was blank.",
        "resolution_summary": "We fixed the image fallback.",
        "app_state": {"user_name": "Jane Doe"},
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_build_prompt_input_prefers_app_state_name():
    prompt_input = build_bug_fixed_email_prompt_input(_report())

    assert prompt_input.first_name == "Jane"
    assert prompt_input.description == "The Discover card was blank."
    assert prompt_input.resolution_summary == "We fixed the image fallback."


def test_build_prompt_body_contains_report_context():
    prompt_input = build_bug_fixed_email_prompt_input(_report())
    prompt_body = build_bug_fixed_email_prompt_body(prompt_input)

    assert "Write a short email to Jane" in prompt_body
    assert 'Bug they reported: "The Discover card was blank."' in prompt_body
    assert 'What we fixed: "We fixed the image fallback."' in prompt_body


def test_build_gmail_message_includes_plain_text_and_html_parts():
    body_html = format_bug_fixed_email_html(
        "Jane",
        "Thanks for the report.\nWe fixed <the> image fallback.",
    )

    message = _build_gmail_message(
        "jane.doe@example.com",
        BUG_FIXED_EMAIL_SUBJECT,
        body_html,
    )

    assert message["To"] == "jane.doe@example.com"
    assert message["From"] == "Bain Luck <bugs@bainluck.com>"
    assert message["Subject"] == BUG_FIXED_EMAIL_SUBJECT
    assert message["Auto-Submitted"] == "auto-generated"
    assert message["Precedence"] == "bulk"
    assert message["X-Auto-Response-Suppress"] == "All"
    assert "List-Unsubscribe" not in message
    assert "List-Unsubscribe-Post" not in message
    assert message.is_multipart()

    plain_body = message.get_body(preferencelist=("plain",)).get_content()
    html_body = message.get_body(preferencelist=("html",)).get_content()
    assert "Hi Jane," in plain_body
    assert "We fixed <the> image fallback." in plain_body
    assert "<div" not in plain_body
    assert "We fixed &lt;the&gt; image fallback." in html_body


def test_build_gmail_message_rejects_invalid_headers():
    body_html = format_bug_fixed_email_html("Jane", "Fixed.")

    with pytest.raises(ValueError):
        _build_gmail_message(
            "jane.doe@example.com",
            "Your bug report was fixed\nBcc: attacker@example.com",
            body_html,
        )

    with pytest.raises(ValueError):
        _build_gmail_message(
            "jane.doe@example.com\nBcc: attacker@example.com",
            BUG_FIXED_EMAIL_SUBJECT,
            body_html,
        )


@pytest.mark.asyncio
async def test_send_bug_fixed_email_skips_missing_email():
    calls = []

    async def send_email(**kwargs):
        calls.append(kwargs)
        return True

    sent = await send_bug_fixed_email(
        123,
        _Session(_report(user_email=None)),
        send_email=send_email,
    )

    assert sent is False
    assert calls == []


@pytest.mark.asyncio
async def test_send_bug_fixed_email_skips_invalid_email():
    calls = []

    async def send_email(**kwargs):
        calls.append(kwargs)
        return True

    sent = await send_bug_fixed_email(
        123,
        _Session(_report(user_email="not-an-email")),
        send_email=send_email,
    )

    assert sent is False
    assert calls == []


@pytest.mark.asyncio
async def test_send_bug_fixed_email_skips_already_notified():
    calls = []

    async def send_email(**kwargs):
        calls.append(kwargs)
        return True

    sent = await send_bug_fixed_email(
        123,
        _Session(_report(notification_sent_at=datetime.now(timezone.utc))),
        send_email=send_email,
    )

    assert sent is False
    assert calls == []


@pytest.mark.asyncio
async def test_send_bug_fixed_email_skips_unresolved_report():
    calls = []

    async def send_email(**kwargs):
        calls.append(kwargs)
        return True

    sent = await send_bug_fixed_email(
        123,
        _Session(_report(status="reviewed")),
        send_email=send_email,
    )

    assert sent is False
    assert calls == []


@pytest.mark.asyncio
async def test_send_bug_fixed_email_skips_missing_resolution_summary():
    calls = []

    async def send_email(**kwargs):
        calls.append(kwargs)
        return True

    sent = await send_bug_fixed_email(
        123,
        _Session(_report(resolution_summary=" ")),
        send_email=send_email,
    )

    assert sent is False
    assert calls == []


@pytest.mark.asyncio
async def test_send_bug_fixed_email_uses_injected_seams_and_marks_sent():
    generated_inputs = []
    sent_messages = []
    marked = []
    sent_at = datetime(2026, 5, 18, 12, 0, tzinfo=timezone.utc)

    async def generate_body(prompt_input):
        generated_inputs.append(prompt_input)
        return "Thanks for the report. We fixed the image fallback."

    async def send_email(**kwargs):
        sent_messages.append(kwargs)
        return True

    async def mark_notification_sent(db, report_id, timestamp):
        marked.append((db, report_id, timestamp))

    session = _Session(_report())
    sent = await send_bug_fixed_email(
        123,
        session,
        generate_body=generate_body,
        send_email=send_email,
        mark_notification_sent=mark_notification_sent,
        now_fn=lambda: sent_at,
    )

    assert sent is True
    assert generated_inputs[0].first_name == "Jane"
    assert sent_messages == [
        {
            "to_email": "jane.doe@example.com",
            "subject": BUG_FIXED_EMAIL_SUBJECT,
            "body_html": sent_messages[0]["body_html"],
        }
    ]
    assert "Hi Jane" in sent_messages[0]["body_html"]
    assert "We fixed the image fallback" in sent_messages[0]["body_html"]
    assert marked == [(session, 123, sent_at)]


@pytest.mark.asyncio
async def test_send_bug_fixed_email_does_not_mark_when_send_fails():
    marked = []

    async def send_email(**kwargs):
        return False

    async def mark_notification_sent(db, report_id, timestamp):
        marked.append((db, report_id, timestamp))

    sent = await send_bug_fixed_email(
        123,
        _Session(_report()),
        send_email=send_email,
        mark_notification_sent=mark_notification_sent,
    )

    assert sent is False
    assert marked == []


def test_celery_task_is_registered():
    from app.tasks import celery_app

    assert "app.tasks.send_bug_fixed_email" in celery_app.tasks
    assert "app.tasks.sync_resolved_bug_reports_and_notify" in celery_app.tasks
    beat_entry = celery_app.conf.beat_schedule["sync-resolved-bug-reports-and-notify"]
    assert beat_entry["task"] == "app.tasks.sync_resolved_bug_reports_and_notify"
    assert beat_entry["options"]["queue"] == "background"


class _ScalarsResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _SyncSession:
    def __init__(self, select_batches):
        self._batches = list(select_batches)
        self.updates = []
        self.commit_count = 0

    async def execute(self, statement):
        if getattr(statement, "is_select", False):
            rows = self._batches.pop(0) if self._batches else []
            return _ScalarsResult(rows)
        self.updates.append(statement)
        return SimpleNamespace(rowcount=1)

    async def commit(self):
        self.commit_count += 1


@pytest.mark.asyncio
async def test_sync_resolved_bug_reports_marks_completed_post_cutoff_and_emails():
    r_completed = _report(
        id=401,
        status="new",
        backlog_ref="#15080",
        resolution_summary=None,
    )
    r_not_planned = _report(
        id=402,
        status="new",
        backlog_ref="#15081",
        resolution_summary=None,
    )
    r_old_closed = _report(
        id=403,
        status="new",
        backlog_ref="#14000",
        resolution_summary=None,
    )
    session = _SyncSession([[r_completed, r_not_planned, r_old_closed], []])
    emailed_ids = []

    after_cutoff = (BUG_FIXED_EMAIL_CUTOFF_UTC + timedelta(minutes=90)).isoformat()
    before_cutoff = (BUG_FIXED_EMAIL_CUTOFF_UTC - timedelta(minutes=1)).isoformat()
    issues = {
        15080: {
            "state": "closed",
            "state_reason": "completed",
            "closed_at": after_cutoff,
        },
        15081: {
            "state": "closed",
            "state_reason": "not_planned",
            "closed_at": after_cutoff,
        },
        14000: {
            "state": "closed",
            "state_reason": "completed",
            "closed_at": before_cutoff,
        },
    }

    async def send_email_fn(report_id, _db):
        emailed_ids.append(report_id)
        return True

    summary = await sync_resolved_bug_reports_and_notify(
        session,
        fetch_issue=lambda num: issues[num],
        send_report_email=send_email_fn,
        now_fn=lambda: BUG_FIXED_EMAIL_CUTOFF_UTC,
    )

    assert summary == {"checked_github": 3, "marked_fixed": 1, "emailed": 1}
    assert emailed_ids == [401]
    assert r_completed.status == "fixed"
    assert "#15080" in (r_completed.resolution_summary or "")
    assert r_not_planned.status == "new"
    assert r_old_closed.status == "new"
    assert session.commit_count == 1


@pytest.mark.asyncio
async def test_sync_resolved_bug_reports_sweeps_already_fixed_and_caps_per_run():
    fixed_reports = [
        _report(
            id=500 + i,
            status="fixed",
            backlog_ref=None,
            resolution_summary="Shipped fix.",
        )
        for i in range(MAX_BUG_FIXED_EMAILS_PER_RUN + 3)
    ]
    session = _SyncSession([[], fixed_reports])
    emailed_ids = []

    async def send_email_fn(report_id, _db):
        emailed_ids.append(report_id)
        return True

    summary = await sync_resolved_bug_reports_and_notify(
        session,
        fetch_issue=lambda _num: None,
        send_report_email=send_email_fn,
        now_fn=lambda: BUG_FIXED_EMAIL_CUTOFF_UTC,
    )

    assert summary == {
        "checked_github": 0,
        "marked_fixed": 0,
        "emailed": MAX_BUG_FIXED_EMAILS_PER_RUN,
    }
    assert len(emailed_ids) == MAX_BUG_FIXED_EMAILS_PER_RUN
