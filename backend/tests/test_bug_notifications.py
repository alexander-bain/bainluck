from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.tasks.bug_notifications import (
    BUG_FIXED_EMAIL_CUTOFF_UTC,
    BUG_FIXED_EMAIL_SUBJECT,
    DEFAULT_AUTO_FIXED_RESOLUTION_SUMMARY,
    MAX_BUG_FIXED_EMAILS_PER_RUN,
    _build_gmail_message,
    _send_gmail,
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

    assert summary == {
        "checked_github": 3,
        "failed_github_lookups": 0,
        "marked_fixed": 1,
        "emailed": 1,
        "failed_reports": 0,
    }
    assert emailed_ids == [401]
    assert r_completed.status == "fixed"
    assert r_completed.resolution_summary == DEFAULT_AUTO_FIXED_RESOLUTION_SUMMARY
    assert "#15080" not in (r_completed.resolution_summary or "")
    assert "shipped" not in (r_completed.resolution_summary or "").lower()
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
        "failed_github_lookups": 0,
        "marked_fixed": 0,
        "emailed": MAX_BUG_FIXED_EMAILS_PER_RUN,
        "failed_reports": 0,
    }
    assert len(emailed_ids) == MAX_BUG_FIXED_EMAILS_PER_RUN


@pytest.mark.asyncio
async def test_call221_notify_on_fix_false_never_mailed_while_true_and_legacy_are_mailed():
    r_opted_out = _report(id=601, status="fixed", app_state={"user_name": "OptOut", "notify_on_fix": False})
    r_opted_in = _report(id=602, status="fixed", app_state={"user_name": "OptIn", "notify_on_fix": True})
    r_omitted = _report(id=603, status="fixed", app_state={"user_name": "Legacy"})

    async def fake_gen(_prompt):
        return "Fixed body."

    sent_to = []

    async def fake_send(**kwargs):
        sent_to.append(kwargs["to_email"])
        return True

    marked = []

    async def fake_mark(_db, report_id, _ts):
        marked.append(report_id)

    assert await send_bug_fixed_email(601, _Session(r_opted_out), generate_body=fake_gen, send_email=fake_send, mark_notification_sent=fake_mark) is False
    assert await send_bug_fixed_email(602, _Session(r_opted_in), generate_body=fake_gen, send_email=fake_send, mark_notification_sent=fake_mark) is True
    assert await send_bug_fixed_email(603, _Session(r_omitted), generate_body=fake_gen, send_email=fake_send, mark_notification_sent=fake_mark) is True
    assert marked == [602, 603]
    assert len(sent_to) == 2

    # sync loop also skips notify_on_fix=False reports before hitting GitHub
    session = _SyncSession([[r_opted_out, r_opted_in, r_omitted], []])
    fetched = []
    emailed = []
    issue_ok = {
        "state": "closed",
        "state_reason": "completed",
        "closed_at": (BUG_FIXED_EMAIL_CUTOFF_UTC + timedelta(minutes=10)).isoformat(),
    }
    r_opted_out.backlog_ref = "#15080"
    r_opted_in.backlog_ref = "#15081"
    r_omitted.backlog_ref = "#15082"
    summary = await sync_resolved_bug_reports_and_notify(
        session,
        fetch_issue=lambda num: fetched.append(num) or issue_ok,
        send_report_email=lambda rid, _db: emailed.append(rid) or True,
        now_fn=lambda: BUG_FIXED_EMAIL_CUTOFF_UTC,
    )
    assert fetched == [15081, 15082]
    assert emailed == [602, 603]
    assert summary["emailed"] == 2


@pytest.mark.asyncio
async def test_failed_send_on_pre_cutoff_issue_report_retries_on_next_run():
    pre_cutoff = BUG_FIXED_EMAIL_CUTOFF_UTC - timedelta(days=5)
    after_cutoff = BUG_FIXED_EMAIL_CUTOFF_UTC + timedelta(minutes=30)
    report = _report(
        id=701,
        status="new",
        backlog_ref="#15080",
        resolution_summary=None,
        created_at=pre_cutoff,
        app_state={"notify_on_fix": True},
    )
    issue_ok = {
        "state": "closed",
        "state_reason": "completed",
        "closed_at": after_cutoff.isoformat(),
    }

    # Pass 1: status flips to fixed, send returns False -> notification_sent_at stays None
    s1 = _SyncSession([[report], []])
    res1 = await sync_resolved_bug_reports_and_notify(
        s1,
        fetch_issue=lambda _num: issue_ok,
        send_report_email=lambda _rid, _db: False,
        now_fn=lambda: BUG_FIXED_EMAIL_CUTOFF_UTC,
    )
    assert res1["marked_fixed"] == 1
    assert res1["emailed"] == 0
    assert report.status == "fixed"

    # Pass 2: report (now status="fixed", pre-cutoff created_at) still enters loop 1 and sends
    s2 = _SyncSession([[report], []])
    sent_ids = []
    res2 = await sync_resolved_bug_reports_and_notify(
        s2,
        fetch_issue=lambda _num: issue_ok,
        send_report_email=lambda rid, _db: sent_ids.append(rid) or True,
        now_fn=lambda: BUG_FIXED_EMAIL_CUTOFF_UTC,
    )
    assert sent_ids == [701]
    assert res2["marked_fixed"] == 0
    assert res2["emailed"] == 1


@pytest.mark.asyncio
async def test_per_report_exception_does_not_abort_run_and_all_lookup_failures_log_error(caplog):
    import logging

    r1 = _report(id=801, status="new", backlog_ref="#15080")
    r2 = _report(id=802, status="new", backlog_ref="#15080")
    after_cutoff = (BUG_FIXED_EMAIL_CUTOFF_UTC + timedelta(minutes=15)).isoformat()
    issue_ok = {"state": "closed", "state_reason": "completed", "closed_at": after_cutoff}

    delivered = []

    async def flaky_send(rid, _db):
        if rid == 801:
            raise RuntimeError("writer exploded")
        delivered.append(rid)
        return True

    with caplog.at_level(logging.ERROR, logger="app.tasks.bug_notifications"):
        res = await sync_resolved_bug_reports_and_notify(
            _SyncSession([[r1, r2], []]),
            fetch_issue=lambda _num: issue_ok,
            send_report_email=flaky_send,
            now_fn=lambda: BUG_FIXED_EMAIL_CUTOFF_UTC,
        )

    assert delivered == [802]
    assert res["failed_reports"] == 1
    assert res["emailed"] == 1

    # When every GitHub lookup fails, log at ERROR and report count
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="app.tasks.bug_notifications"):
        res_bad_gh = await sync_resolved_bug_reports_and_notify(
            _SyncSession([[_report(id=803, status="new", backlog_ref="#15099")], []]),
            fetch_issue=lambda _num: None,
            send_report_email=lambda _rid, _db: True,
            now_fn=lambda: BUG_FIXED_EMAIL_CUTOFF_UTC,
        )
    assert res_bad_gh["checked_github"] == 1
    assert res_bad_gh["failed_github_lookups"] == 1
    assert any(
        r.levelname == "ERROR" and "all 1 github issue lookups failed" in r.getMessage().lower()
        for r in caplog.records
    )


def test_sync_query_scans_oldest_first_and_send_gmail_logs_report_id_not_address(monkeypatch, caplog):
    import inspect
    import logging
    import requests
    from app.tasks import bug_notifications as bn

    src = inspect.getsource(sync_resolved_bug_reports_and_notify)
    assert "created_at.asc()" in src
    assert "created_at.desc()" not in src

    monkeypatch.setattr(bn, "GMAIL_CLIENT_ID", "cid")
    monkeypatch.setattr(bn, "GMAIL_CLIENT_SECRET", "csec")
    monkeypatch.setattr(bn, "GMAIL_REFRESH_TOKEN", "rtok")

    monkeypatch.setattr(bn, "_get_access_token", lambda: "tok")
    monkeypatch.setattr(requests, "post", lambda *_a, **_k: SimpleNamespace(raise_for_status=lambda: None))
    with caplog.at_level(logging.INFO, logger="app.tasks.bug_notifications"):
        ok = _send_gmail("person@example.test", "Subj", "<p>Hi</p>", report_id=911)
    assert ok is True
    assert any("#911" in r.getMessage() for r in caplog.records)
    assert all("person@example.test" not in r.getMessage() for r in caplog.records)

    caplog.clear()
    def _fail(*_a, **_k):
        raise RuntimeError("person@example.test error detail")
    monkeypatch.setattr(requests, "post", _fail)
    with caplog.at_level(logging.INFO, logger="app.tasks.bug_notifications"):
        ok2 = _send_gmail("person@example.test", "Subj", "<p>Hi</p>", report_id=912)
    assert ok2 is False
    assert any("#912" in r.getMessage() for r in caplog.records)
    assert all("person@example.test" not in r.getMessage() for r in caplog.records)
