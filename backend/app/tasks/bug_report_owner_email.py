"""Owner intake email notifications for arriving bug reports (706: A)."""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any, Callable, Optional

from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import BugReport
from app.tasks import bug_notifications
from app.tasks.bug_report_github import REPO as GITHUB_REPO

logger = logging.getLogger(__name__)

OWNER_INTAKE_EMAIL_SENT_KEY = "owner_intake_email_sent_at"
OWNER_INTAKE_EMAIL_FAILED_KEY = "owner_intake_email_failed_at"
MAX_SUBJECT_SNIPPET_CHARS = 72
_WHITESPACE_RE = re.compile(r"\s+")
_HEADER_CONTROL_RE = re.compile(r"[\r\n]+")
_DATA_URI_RE = re.compile(r"^data:image/([a-zA-Z0-9.+-]+);base64,", re.IGNORECASE)

OwnerEmailSender = Callable[[EmailMessage, int], bool]


def get_owner_report_email() -> Optional[str]:
    """Return the first valid owner email from the existing ``ADMIN_USER_EMAILS`` setting."""
    raw = os.environ.get("ADMIN_USER_EMAILS", "")
    for candidate in raw.split(","):
        cleaned = candidate.strip()
        if cleaned and bug_notifications._valid_user_email(cleaned):
            return cleaned
    return None


def _get_sender_email() -> str:
    """Return the configured sender address shared with fixed-report emails."""
    configured = (
        os.environ.get("GMAIL_SENDER_EMAIL")
        or bug_notifications.GMAIL_SENDER_EMAIL
        or "bugs@bainluck.com"
    )
    return configured.strip()


def format_owner_report_subject(report_id: int, description: Optional[str]) -> str:
    """Format ``Bain Luck report #<id>`` followed by the report's first words."""
    prefix = f"Bain Luck report #{report_id}"
    if not description:
        return prefix
    collapsed = _WHITESPACE_RE.sub(" ", _HEADER_CONTROL_RE.sub(" ", description)).strip()
    if not collapsed:
        return prefix
    if len(collapsed) > MAX_SUBJECT_SNIPPET_CHARS:
        collapsed = collapsed[: MAX_SUBJECT_SNIPPET_CHARS - 3].rstrip() + "..."
    return f"{prefix} — {collapsed}"


def _detect_image_subtype(raw_bytes: bytes, declared_hint: Optional[str] = None) -> tuple[str, str]:
    """Detect ``(mime_subtype, file_extension)`` from magic bytes or optional data-URI hint."""
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "jpeg", "jpg"
    if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "gif", "gif"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "webp", "webp"

    hint = (declared_hint or "").lower().strip()
    if hint in ("jpeg", "jpg"):
        return "jpeg", "jpg"
    if hint == "gif":
        return "gif", "gif"
    if hint == "webp":
        return "webp", "webp"
    return "png", "png"


def decode_screenshot_attachment(
    screenshot_base64: Optional[str],
    report_id: int,
) -> Optional[tuple[bytes, str, str]]:
    """Decode base64 screenshot data into ``(raw_bytes, subtype, filename)`` if valid."""
    if not screenshot_base64 or not isinstance(screenshot_base64, str):
        return None
    payload = screenshot_base64.strip()
    if not payload:
        return None

    declared_hint: Optional[str] = None
    match = _DATA_URI_RE.match(payload)
    if match:
        declared_hint = match.group(1)
        payload = payload[match.end() :].strip()

    if not payload:
        return None

    try:
        raw_bytes = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        # Tolerate unpadded / whitespace-wrapped base64 payloads.
        try:
            compact = _WHITESPACE_RE.sub("", payload)
            padding = (-len(compact)) % 4
            raw_bytes = base64.b64decode(compact + ("=" * padding), validate=True)
        except (binascii.Error, ValueError):
            return None

    if not raw_bytes:
        return None

    subtype, ext = _detect_image_subtype(raw_bytes, declared_hint=declared_hint)
    return raw_bytes, subtype, f"report-{report_id}.{ext}"


def _parse_issue_number(
    issue_number: Optional[int],
    backlog_ref: Optional[str],
) -> Optional[int]:
    if issue_number is not None and issue_number > 0:
        return issue_number
    if backlog_ref:
        cleaned = str(backlog_ref).strip().lstrip("#")
        if cleaned.isdigit():
            return int(cleaned)
    return None


def _format_device_lines(app_state: Optional[dict[str, Any]], category: Optional[str]) -> list[str]:
    state = app_state if isinstance(app_state, dict) else {}
    source = state.get("source") or "rage_shake"
    platform = state.get("platform") or "unknown"
    os_version = state.get("os_version") or "?"
    device = state.get("device_model") or "?"
    page = state.get("current_page") or state.get("current_tab") or "?"
    network = state.get("network") or "?"

    lines = [
        f"Source: {source}",
        f"Platform: {platform} {os_version}",
        f"Device: {device}",
        f"Page: {page}",
        f"Network: {network}",
    ]
    app_version = state.get("app_version") or state.get("build_number")
    if app_version:
        lines.append(f"App build: {app_version}")
    if category:
        lines.append(f"Category: {category}")
    return lines


def format_owner_report_body(
    report_id: int,
    description: Optional[str],
    category: Optional[str],
    app_state: Optional[dict[str, Any]],
    issue_number: Optional[int],
) -> str:
    """Build the plain-text owner email body."""
    words = (description or "").strip() or "(no description)"
    lines = [
        f"Report #{report_id}",
        "",
        words,
        "",
        "Device:",
        *_format_device_lines(app_state, category),
    ]
    if issue_number is not None:
        lines.extend(
            [
                "",
                f"Public issue: https://github.com/{GITHUB_REPO}/issues/{issue_number}",
            ]
        )
    return "\n".join(lines)


def build_owner_report_message(
    to_email: str,
    sender_email: str,
    report_id: int,
    description: Optional[str],
    category: Optional[str],
    app_state: Optional[dict[str, Any]],
    screenshot_base64: Optional[str],
    issue_number: Optional[int],
) -> EmailMessage:
    """Build the MIME email to the owner with optional screenshot attachment."""
    recipient = to_email.strip()
    sender = sender_email.strip()
    if not bug_notifications._valid_user_email(recipient):
        raise ValueError("owner recipient email is invalid")
    if not bug_notifications._valid_user_email(sender):
        raise ValueError("sender email is invalid")

    message = EmailMessage()
    message["To"] = recipient
    message["From"] = formataddr(("Bain Luck", sender))
    message["Subject"] = bug_notifications._safe_header_value(
        format_owner_report_subject(report_id, description),
        "subject",
    )
    message["Auto-Submitted"] = "auto-generated"
    message["Precedence"] = "bulk"
    message["X-Auto-Response-Suppress"] = "All"

    body = format_owner_report_body(
        report_id=report_id,
        description=description,
        category=category,
        app_state=app_state,
        issue_number=issue_number,
    )
    message.set_content(body)

    attachment = decode_screenshot_attachment(screenshot_base64, report_id)
    if attachment is not None:
        raw_bytes, subtype, filename = attachment
        message.add_attachment(
            raw_bytes,
            maintype="image",
            subtype=subtype,
            filename=filename,
        )

    return message


def _send_owner_gmail_message(
    message: EmailMessage,
    report_id: int,
    *,
    quiet: bool = False,
) -> bool:
    """Send a prepared owner intake email via Gmail OAuth without logging any email address."""
    client_id = os.environ.get("GMAIL_CLIENT_ID") or bug_notifications.GMAIL_CLIENT_ID
    client_secret = os.environ.get("GMAIL_CLIENT_SECRET") or bug_notifications.GMAIL_CLIENT_SECRET
    refresh_token = os.environ.get("GMAIL_REFRESH_TOKEN") or bug_notifications.GMAIL_REFRESH_TOKEN
    sender_email = _get_sender_email()

    if not all([client_id, client_secret, refresh_token]):
        if not quiet:
            logger.warning(
                "Owner report email not sent for report #%d (gmail_oauth_unconfigured)",
                report_id,
            )
        return False

    try:
        import requests

        resp_tok = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=10,
        )
        resp_tok.raise_for_status()
        access_token = resp_tok.json()["access_token"]

        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        resp = requests.post(
            f"https://gmail.googleapis.com/gmail/v1/users/{sender_email}/messages/send",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"raw": raw},
            timeout=10,
        )
        resp.raise_for_status()
        logger.info("Owner report email sent for report #%d", report_id)
        return True
    except Exception as exc:
        # Never log exc text or recipient headers, which may contain the owner's address.
        if not quiet:
            logger.warning(
                "Owner report email send failed for report #%d (%s)",
                report_id,
                type(exc).__name__,
            )
        return False


async def _persist_app_state_marker(
    db: AsyncSession,
    report: BugReport,
    key: str,
    value: str,
) -> None:
    updated_state = dict(report.app_state or {})
    updated_state[key] = value
    report.app_state = updated_state
    if hasattr(db, "execute"):
        await db.execute(
            sa_update(BugReport)
            .where(BugReport.id == report.id)
            .values(app_state=updated_state)
        )


async def send_owner_bug_report_email(
    db: AsyncSession,
    report: BugReport,
    *,
    issue_number: Optional[int] = None,
    sender: Optional[OwnerEmailSender] = None,
) -> bool:
    """Send at most one owner intake email per bug report without blocking report intake."""
    state = report.app_state if isinstance(report.app_state, dict) else {}
    if state.get(OWNER_INTAKE_EMAIL_SENT_KEY):
        return False

    to_email = get_owner_report_email()
    if not to_email:
        if not state.get(OWNER_INTAKE_EMAIL_FAILED_KEY):
            logger.warning(
                "Owner report email skipped for report #%d (owner_email_unconfigured)",
                report.id,
            )
            await _persist_app_state_marker(
                db,
                report,
                OWNER_INTAKE_EMAIL_FAILED_KEY,
                datetime.now(timezone.utc).isoformat(),
            )
        return False

    sender_email = _get_sender_email()
    resolved_issue = _parse_issue_number(issue_number, getattr(report, "backlog_ref", None))

    try:
        message = build_owner_report_message(
            to_email=to_email,
            sender_email=sender_email,
            report_id=report.id,
            description=report.description,
            category=report.category,
            app_state=state,
            screenshot_base64=report.screenshot_base64,
            issue_number=resolved_issue,
        )
    except Exception as exc:
        if not state.get(OWNER_INTAKE_EMAIL_FAILED_KEY):
            logger.warning(
                "Owner report email build failed for report #%d (%s)",
                report.id,
                type(exc).__name__,
            )
            await _persist_app_state_marker(
                db,
                report,
                OWNER_INTAKE_EMAIL_FAILED_KEY,
                datetime.now(timezone.utc).isoformat(),
            )
        return False

    already_logged_failure = bool(state.get(OWNER_INTAKE_EMAIL_FAILED_KEY))
    try:
        if sender is not None:
            sent = bool(sender(message, report.id))
        else:
            sent = bool(_send_owner_gmail_message(message, report.id, quiet=already_logged_failure))
    except Exception as exc:
        sent = False
        if not already_logged_failure:
            logger.warning(
                "Owner report email send raised for report #%d (%s)",
                report.id,
                type(exc).__name__,
            )

    now_iso = datetime.now(timezone.utc).isoformat()
    if sent:
        await _persist_app_state_marker(db, report, OWNER_INTAKE_EMAIL_SENT_KEY, now_iso)
        return True

    if not already_logged_failure:
        await _persist_app_state_marker(db, report, OWNER_INTAKE_EMAIL_FAILED_KEY, now_iso)
    return False
