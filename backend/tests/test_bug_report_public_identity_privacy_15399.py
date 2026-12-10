"""#15399 guard: public bug-report GitHub issues and digests never name the sender."""

from __future__ import annotations

from app.tasks.bug_report_github import (
    format_digest_body,
    format_issue_body,
    format_issue_title,
)


def test_public_issue_omits_sender_name_and_account_number():
    description = "Chart axis overlaps the header on iPhone"
    app_state = {
        "platform": "iOS",
        "device_model": "iPhone 16",
        "os_version": "18.2",
        "current_page": "/futures/123",
        "network": "wifi",
        "user_name": "Mara Quill",
        "user_id": 482917,
        "user_email": "mara.quill@example.invalid",
    }

    title = format_issue_title(description)
    body = format_issue_body(
        report_id=101,
        description=description,
        category="ui",
        app_state=app_state,
        has_screenshot=False,
    )

    assert "| User | signed in |" in body
    for text in (title, body):
        assert "Mara Quill" not in text
        assert "482917" not in text
        assert "mara.quill@example.invalid" not in text


def test_public_issue_signed_in_account_number_only_prints_signed_in():
    body = format_issue_body(
        report_id=102,
        description="Button clipped at bottom edge",
        category="ios",
        app_state={
            "platform": "iOS",
            "current_page": "/sports",
            "user_name": "",
            "user_id": 482917,
        },
        has_screenshot=False,
    )

    assert "| User | signed in |" in body
    assert "482917" not in body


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
    )

    assert "| User | not signed in |" in body
    assert "anonymous" not in body


def test_weekly_digest_omits_sender_name_account_number_and_email():
    body = format_digest_body(
        [
            {
                "id": 201,
                "page": "/sports",
                "description": "Add dark mode toggle",
                "user_email": "mara.quill@example.invalid",
                "user_name": "Mara Quill",
                "user_id": 482917,
            }
        ],
        week_label="2026-07-01",
    )

    assert "| #201 | /sports | Add dark mode toggle |" in body
    assert "Mara Quill" not in body
    assert "482917" not in body
    assert "mara.quill@example.invalid" not in body
