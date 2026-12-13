"""Tests for 706: A — owner intake email on arriving bug reports."""

from __future__ import annotations

import asyncio
import base64
import logging
from contextlib import asynccontextmanager
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from app.tasks import bug_report_owner_email as owner_mail


_TINY_PNG_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
).decode()
_TINY_JPEG_DATA_URI = "data:image/jpeg;base64," + base64.b64encode(
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
).decode()


class _RecordingDB:
    def __init__(self, reports=None):
        self.reports = dict(reports or {})
        self.updates = []

    async def get(self, _model, report_id):
        return self.reports.get(report_id)

    async def execute(self, stmt):
        self.updates.append(stmt)
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))


def test_report_with_picture_sends_one_mail_with_one_attachment_and_details(monkeypatch, caplog):
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@example.test")
    monkeypatch.setenv("GMAIL_SENDER_EMAIL", "bugs@bainluck.com")

    report = SimpleNamespace(
        id=412,
        description="Daily card title clips on\nfirst screen",
        category="ui",
        backlog_ref=None,
        screenshot_base64=_TINY_PNG_B64,
        app_state={
            "source": "rage_shake",
            "platform": "iOS",
            "os_version": "18.2",
            "device_model": "iPhone 16 Pro",
            "current_page": "/guess",
            "network": "wifi",
            "app_version": "2.4.1 (6004)",
        },
    )
    db = _RecordingDB({412: report})
    sent_messages: list[tuple[EmailMessage, int]] = []

    def _fake_sender(msg: EmailMessage, rid: int) -> bool:
        sent_messages.append((msg, rid))
        return True

    with caplog.at_level(logging.INFO, logger="app.tasks.bug_report_owner_email"):
        sent = asyncio.run(
            owner_mail.send_owner_bug_report_email(
                db, report, issue_number=15100, sender=_fake_sender
            )
        )

    assert sent is True
    assert len(sent_messages) == 1
    msg, rid = sent_messages[0]
    assert rid == 412
    assert msg["To"] == "owner@example.test"
    assert "bugs@bainluck.com" in msg["From"]
    assert msg["Subject"] == "Bain Luck report #412 — Daily card title clips on first screen"

    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "Daily card title clips on" in body
    assert "Platform: iOS 18.2" in body
    assert "Device: iPhone 16 Pro" in body
    assert "Page: /guess" in body
    assert "App build: 2.4.1 (6004)" in body
    assert "https://github.com/alexander-bain/bainluck/issues/15100" in body

    attachments = list(msg.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_content_type() == "image/png"
    assert attachments[0].get_filename() == "report-412.png"
    assert attachments[0].get_payload(decode=True).startswith(b"\x89PNG\r\n\x1a\n")

    assert owner_mail.OWNER_INTAKE_EMAIL_SENT_KEY in report.app_state
    assert len(db.updates) == 1
    for rec in caplog.records:
        assert "owner@example.test" not in rec.getMessage()


def test_data_uri_jpeg_screenshot_keeps_jpeg_subtype(monkeypatch):
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@example.test")
    monkeypatch.setenv("GMAIL_SENDER_EMAIL", "bugs@bainluck.com")

    report = SimpleNamespace(
        id=413,
        description="TestFlight screenshot check",
        category="ios",
        backlog_ref="#15101",
        screenshot_base64=_TINY_JPEG_DATA_URI,
        app_state={"source": "testflight", "platform": "IOS (TestFlight)", "device_model": "iPhone17,1"},
    )
    db = _RecordingDB({413: report})
    sent_messages: list[EmailMessage] = []

    sent = asyncio.run(
        owner_mail.send_owner_bug_report_email(
            db, report, sender=lambda m, _rid: sent_messages.append(m) or True
        )
    )

    assert sent is True
    attachments = list(sent_messages[0].iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_content_type() == "image/jpeg"
    assert attachments[0].get_filename() == "report-413.jpg"
    body = sent_messages[0].get_body(preferencelist=("plain",)).get_content()
    assert "https://github.com/alexander-bain/bainluck/issues/15101" in body


def test_report_without_picture_sends_one_mail_with_zero_attachments(monkeypatch):
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@example.test")
    monkeypatch.setenv("GMAIL_SENDER_EMAIL", "bugs@bainluck.com")

    report = SimpleNamespace(
        id=414,
        description="Cannot tap signal bars",
        category="ui",
        backlog_ref=None,
        screenshot_base64=None,
        app_state={"platform": "Web", "current_page": "/discover"},
    )
    db = _RecordingDB({414: report})
    sent_messages: list[EmailMessage] = []

    sent = asyncio.run(
        owner_mail.send_owner_bug_report_email(
            db, report, issue_number=None, sender=lambda m, _rid: sent_messages.append(m) or True
        )
    )

    assert sent is True
    assert len(sent_messages) == 1
    assert list(sent_messages[0].iter_attachments()) == []
    body = sent_messages[0].get_body(preferencelist=("plain",)).get_content()
    assert "Cannot tap signal bars" in body
    assert "Platform: Web" in body
    assert "https://github.com/" not in body


def test_second_pass_over_same_report_sends_nothing(monkeypatch):
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@example.test")
    monkeypatch.setenv("GMAIL_SENDER_EMAIL", "bugs@bainluck.com")

    report = SimpleNamespace(
        id=415,
        description="Duplicate pass check",
        category="other",
        backlog_ref="#15102",
        screenshot_base64=_TINY_PNG_B64,
        app_state={"platform": "iOS"},
    )
    db = _RecordingDB({415: report})
    calls: list[int] = []

    def _sender(_msg: EmailMessage, rid: int) -> bool:
        calls.append(rid)
        return True

    first = asyncio.run(
        owner_mail.send_owner_bug_report_email(db, report, issue_number=15102, sender=_sender)
    )
    second = asyncio.run(
        owner_mail.send_owner_bug_report_email(db, report, issue_number=15102, sender=_sender)
    )

    assert first is True
    assert second is False
    assert calls == [415]


def test_failed_send_logs_once_without_owner_address_and_never_raises(monkeypatch, caplog):
    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@example.test")
    monkeypatch.setenv("GMAIL_SENDER_EMAIL", "bugs@bainluck.com")
    monkeypatch.setenv("GMAIL_CLIENT_ID", "cid")
    monkeypatch.setenv("GMAIL_CLIENT_SECRET", "csec")
    monkeypatch.setenv("GMAIL_REFRESH_TOKEN", "rtok")

    import requests

    def _boom(*_args, **_kwargs):
        raise requests.HTTPError("400 failed delivering to owner@example.test")

    monkeypatch.setattr(requests, "post", _boom)

    report = SimpleNamespace(
        id=416,
        description="Failing Gmail request",
        category="ui",
        backlog_ref=None,
        screenshot_base64=None,
        app_state={"platform": "iOS"},
    )
    db = _RecordingDB({416: report})

    with caplog.at_level(logging.INFO, logger="app.tasks.bug_report_owner_email"):
        first = asyncio.run(owner_mail.send_owner_bug_report_email(db, report))
        second = asyncio.run(owner_mail.send_owner_bug_report_email(db, report))

    assert first is False
    assert second is False
    records = [r for r in caplog.records if r.name == "app.tasks.bug_report_owner_email"]
    assert len(records) == 1
    assert "owner@example.test" not in records[0].getMessage()
    assert "#416" in records[0].getMessage()
    assert owner_mail.OWNER_INTAKE_EMAIL_SENT_KEY not in report.app_state
    assert owner_mail.OWNER_INTAKE_EMAIL_FAILED_KEY in report.app_state


@pytest.mark.parametrize(
    ("app_state", "desc", "expected_source"),
    [
        ({"source": "testflight", "platform": "IOS (TestFlight)", "device_model": "iPhone16,2"}, "TestFlight tap bug", "testflight"),
        ({"platform": "iOS", "device_model": "iPhone 15", "current_page": "/sports"}, "Rage shake bug", "rage_shake"),
    ],
)
def test_bug_report_task_wires_owner_email_for_rage_shake_and_testflight(
    monkeypatch, app_state, desc, expected_source
):
    import app.tasks as tasks_mod
    from app.services import testflight_feedback as tf
    from app.tasks import base as tasks_base
    from app.tasks import bug_report_github as gh

    monkeypatch.setenv("ADMIN_USER_EMAILS", "owner@example.test")
    monkeypatch.setenv("GMAIL_SENDER_EMAIL", "bugs@bainluck.com")

    report = SimpleNamespace(
        id=501,
        description=desc,
        category="ios",
        user_email=None,
        backlog_ref=None,
        screenshot_base64=_TINY_PNG_B64,
        app_state=dict(app_state),
    )
    db = _RecordingDB({501: report})

    @asynccontextmanager
    async def _fake_session():
        yield db

    monkeypatch.setattr(tasks_base, "get_task_session", _fake_session)
    monkeypatch.setattr(gh, "GITHUB_TOKEN", "test-token")
    monkeypatch.setattr(gh, "create_github_issue", lambda *_a, **_k: (15999, "I_node_501"))
    monkeypatch.setattr(gh, "add_to_project_board", lambda _node: None)
    monkeypatch.setattr(tf, "summarize_testflight_screenshot", lambda *_a, **_k: "- Screen control summary")

    delivered: list[EmailMessage] = []
    monkeypatch.setattr(
        owner_mail,
        "_send_owner_gmail_message",
        lambda msg, _rid, quiet=False: delivered.append(msg) or True,
    )

    result = tasks_mod.create_github_issue_for_bug_report_task.run(501)

    assert result == {"issue_number": 15999, "report_id": 501}
    assert len(delivered) == 1
    msg = delivered[0]
    assert msg["Subject"].startswith("Bain Luck report #501 — ")
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert f"Source: {expected_source}" in body
    assert "https://github.com/alexander-bain/bainluck/issues/15999" in body
    assert len(list(msg.iter_attachments())) == 1
