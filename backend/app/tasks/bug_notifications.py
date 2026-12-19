"""Task helpers for bug report lifecycle notification emails.

This module owns only the task plumbing for "your bug was fixed" emails:
eligibility gates, prompt input construction, and injectable side-effect seams.
"""

from __future__ import annotations

import base64
import html
import inspect
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import BugReport
from app.services.llm_request import complete_chat

logger = logging.getLogger(__name__)

GMAIL_CLIENT_ID = os.environ.get("GMAIL_CLIENT_ID")
GMAIL_CLIENT_SECRET = os.environ.get("GMAIL_CLIENT_SECRET")
GMAIL_REFRESH_TOKEN = os.environ.get("GMAIL_REFRESH_TOKEN")
GMAIL_SENDER_EMAIL = os.environ.get("GMAIL_SENDER_EMAIL", "bugs@bainluck.com")

BUG_FIXED_EMAIL_SUBJECT = "Your bug report was fixed"
BUG_FIXED_EMAIL_STATUSES = frozenset({"fixed", "actioned"})
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HEADER_CONTROL_RE = re.compile(r"[\r\n]")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_END_RE = re.compile(r"</(?:p|div|li|h[1-6])\s*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class BugFixedEmailPromptInput:
    """Structured input for the future LLM-generated notification body."""

    first_name: str
    description: str
    resolution_summary: str


EmailBodyGenerator = Callable[[BugFixedEmailPromptInput], str | Awaitable[str]]
EmailSender = Callable[..., bool | Awaitable[bool]]
NotificationMarker = Callable[[AsyncSession, int, datetime], None | Awaitable[None]]


def _valid_user_email(user_email: Optional[str]) -> bool:
    """Return whether the report has a usable recipient email."""
    if not user_email:
        return False
    cleaned = user_email.strip()
    return not _HEADER_CONTROL_RE.search(cleaned) and bool(_EMAIL_RE.match(cleaned))


def _safe_header_value(value: str, field_name: str) -> str:
    """Reject CR/LF header injection before building a MIME message."""
    if _HEADER_CONTROL_RE.search(value):
        raise ValueError(f"{field_name} contains invalid header characters")
    return value


def _html_to_plain_text(body_html: str) -> str:
    """Convert the simple notification HTML into a readable plain-text part."""
    with_breaks = _BR_RE.sub("\n", body_html)
    with_breaks = _BLOCK_END_RE.sub("\n", with_breaks)
    without_tags = _TAG_RE.sub("", with_breaks)
    unescaped = html.unescape(without_tags)

    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in unescaped.splitlines()]
    collapsed: list[str] = []
    previous_blank = False
    for line in lines:
        is_blank = not line
        if is_blank and previous_blank:
            continue
        collapsed.append(line)
        previous_blank = is_blank
    return "\n".join(collapsed).strip()


def _build_gmail_message(to_email: str, subject: str, body_html: str) -> EmailMessage:
    """Build a multipart Gmail message with validated headers."""
    recipient = to_email.strip()
    sender_email = GMAIL_SENDER_EMAIL.strip()

    if not _valid_user_email(recipient):
        raise ValueError("recipient email is invalid")
    if not _valid_user_email(sender_email):
        raise ValueError("Gmail sender email is invalid")

    message = EmailMessage()
    message["To"] = recipient
    message["From"] = formataddr(("Bain Luck", sender_email))
    message["Subject"] = _safe_header_value(subject, "subject")
    message["Auto-Submitted"] = "auto-generated"
    message["Precedence"] = "bulk"
    message["X-Auto-Response-Suppress"] = "All"
    # Do not add List-Unsubscribe until a real one-click unsubscribe route/token
    # exists. A dead or generic link would be worse than omitting the header.
    message.set_content(_html_to_plain_text(body_html))
    message.add_alternative(body_html, subtype="html")
    return message


def _derive_first_name(user_email: str, app_state: Optional[dict[str, Any]]) -> str:
    """Prefer the app-captured user name, then fall back to the email local part."""
    if app_state:
        raw_name = app_state.get("user_name")
        if isinstance(raw_name, str) and raw_name.strip():
            return raw_name.strip().split()[0]

    local_part = user_email.split("@", 1)[0]
    first_token = re.split(r"[._+-]", local_part)[0]
    return first_token.capitalize() if first_token else "there"


def build_bug_fixed_email_prompt_input(report: BugReport) -> BugFixedEmailPromptInput:
    """Build the stable LLM prompt input from a bug report row."""
    user_email = (report.user_email or "").strip()
    app_state = report.app_state if isinstance(report.app_state, dict) else None
    return BugFixedEmailPromptInput(
        first_name=_derive_first_name(user_email, app_state),
        description=(report.description or "a bug").strip() or "a bug",
        resolution_summary=(
            report.resolution_summary
            or "We looked into it and shipped a fix."
        ).strip(),
    )


def build_bug_fixed_email_prompt_body(
    prompt_input: BugFixedEmailPromptInput,
) -> str:
    """Build the body prompt that will be sent to the LLM integration."""
    return (
        f"Write a short email to {prompt_input.first_name} thanking them for "
        "reporting a bug in Bain Luck.\n\n"
        f"Bug they reported: \"{prompt_input.description}\"\n\n"
        f"What we fixed: \"{prompt_input.resolution_summary}\"\n\n"
        "Tone: personal, grateful, specific, and concise. Do not include jokes, "
        "puns, or quips. End with encouragement to keep reporting bugs. "
        "Just the body text; no subject line, greeting, or sign-off."
    )


def _generate_email_body(
    first_name: str, description: str, resolution_summary: str
) -> str:
    """Generate the notification body, falling back to a deterministic template."""
    prompt_input = BugFixedEmailPromptInput(
        first_name=first_name,
        description=description,
        resolution_summary=resolution_summary,
    )
    try:
        import openai

        client = openai.OpenAI(timeout=30.0, max_retries=0)
        response = complete_chat(
            "bug_fixed_email", client, max_output_tokens=200, temperature=0.7,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You write short, warm emails for Bain Luck, a prediction market discovery app. "
                        "Never reference gambling or betting. Keep it to 4-5 sentences."
                    ),
                },
                {
                    "role": "user",
                    "content": build_bug_fixed_email_prompt_body(prompt_input),
                },
            ],
        )
        return response.choices[0].message.content.strip()
    except Exception as exc:
        logger.warning("OpenAI email generation failed, using template: %s", exc)
        return (
            f"You reported \"{description[:100]}\" and we fixed it. "
            f"{resolution_summary} "
            "Thanks for helping make Bain Luck better. Keep sending reports when something looks off."
        )


def _get_access_token() -> str:
    import requests

    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": GMAIL_CLIENT_ID,
            "client_secret": GMAIL_CLIENT_SECRET,
            "refresh_token": GMAIL_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        },
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def _send_gmail(
    to_email: str,
    subject: str,
    body_html: str,
    *,
    report_id: Optional[int] = None,
) -> bool:
    """Send an email through Gmail OAuth.

    Kept as a small side-effect seam so task tests can inject a fake sender.
    Never logs recipient email addresses.
    """
    report_label = f"#{report_id}" if report_id is not None else "unknown"
    if not all([GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN]):
        logger.warning("Gmail OAuth not configured, skipping email send for report %s", report_label)
        return False

    try:
        import requests

        access_token = _get_access_token()

        message = _build_gmail_message(to_email, subject, body_html)

        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

        resp = requests.post(
            f"https://gmail.googleapis.com/gmail/v1/users/{GMAIL_SENDER_EMAIL}/messages/send",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"raw": raw},
            timeout=10,
        )
        resp.raise_for_status()
        logger.info("Bug fix email sent for report %s", report_label)
        return True
    except Exception as exc:
        logger.error(
            "Failed to send bug fix email for report %s (%s)",
            report_label,
            type(exc).__name__,
        )
        return False


def format_bug_fixed_email_html(first_name: str, body_text: str) -> str:
    """Format the generated notification body as the final email HTML."""
    safe_name = html.escape(first_name)
    safe_body = html.escape(body_text).replace("\n", "<br>")
    return f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; max-width: 480px; margin: 0 auto; color: #1a1a1a;">
        <p style="font-size: 15px; line-height: 1.6;">Hi {safe_name},</p>
        <p style="font-size: 15px; line-height: 1.6;">{safe_body}</p>
        <p style="font-size: 15px; line-height: 1.6;">
            <a href="https://bainluck.com" style="color: #2563eb; text-decoration: none; font-weight: 600;">Open Bain Luck</a>
        </p>
        <p style="font-size: 13px; color: #6b7280; margin-top: 24px;">The Bain Luck team</p>
    </div>
    """


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _mark_notification_sent(
    db: AsyncSession, report_id: int, sent_at: datetime
) -> None:
    await db.execute(
        update(BugReport)
        .where(BugReport.id == report_id)
        .values(notification_sent_at=sent_at)
    )
    await db.commit()


def is_notify_on_fix_opted_out(report: Any) -> bool:
    """Return True when the reporter explicitly switched ``notify_on_fix`` off."""
    app_state = getattr(report, "app_state", None)
    return isinstance(app_state, dict) and app_state.get("notify_on_fix") is False


async def send_bug_fixed_email(
    report_id: int,
    db: AsyncSession,
    *,
    generate_body: Optional[EmailBodyGenerator] = None,
    send_email: Optional[EmailSender] = None,
    mark_notification_sent: Optional[NotificationMarker] = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> bool:
    """Look up a bug report and send a fixed-bug notification if eligible."""
    result = await db.execute(select(BugReport).where(BugReport.id == report_id))
    report = result.scalar_one_or_none()

    if not report:
        logger.warning("Bug report %d not found", report_id)
        return False

    if is_notify_on_fix_opted_out(report):
        logger.info("Bug report %d opted out of fix email, skipping", report_id)
        return False

    if not _valid_user_email(report.user_email):
        logger.info("Bug report %d has no valid user email, skipping", report_id)
        return False

    if report.notification_sent_at:
        logger.info("Bug report %d already notified, skipping", report_id)
        return False

    if getattr(report, "status", None) not in BUG_FIXED_EMAIL_STATUSES:
        logger.info("Bug report %d is not fixed/actioned, skipping", report_id)
        return False

    if not (report.resolution_summary or "").strip():
        logger.info("Bug report %d has no resolution summary, skipping", report_id)
        return False

    prompt_input = build_bug_fixed_email_prompt_input(report)
    generator = generate_body or (
        lambda prompt: _generate_email_body(
            prompt.first_name,
            prompt.description,
            prompt.resolution_summary,
        )
    )
    body_text = await _maybe_await(generator(prompt_input))
    body_html = format_bug_fixed_email_html(prompt_input.first_name, body_text)

    if send_email is not None:
        success = await _maybe_await(
            send_email(
                to_email=report.user_email.strip(),
                subject=BUG_FIXED_EMAIL_SUBJECT,
                body_html=body_html,
            )
        )
    else:
        success = _send_gmail(
            to_email=report.user_email.strip(),
            subject=BUG_FIXED_EMAIL_SUBJECT,
            body_html=body_html,
            report_id=report_id,
        )

    if not success:
        return False

    marker = mark_notification_sent or _mark_notification_sent
    await _maybe_await(marker(db, report_id, now_fn()))
    return True


BUG_FIXED_EMAIL_CUTOFF_UTC = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
MAX_BUG_FIXED_EMAILS_PER_RUN = 10
MAX_BUG_REPORT_SCAN_PER_RUN = 50
DEFAULT_AUTO_FIXED_RESOLUTION_SUMMARY = (
    "We fixed the issue you reported. If it was in the app, the fix arrives with the next update."
)
_GITHUB_ISSUE_REF_RE = re.compile(r"^#(\d+)$")
_SKIP_GITHUB_SYNC_STATUSES = ("wontfix", "dismissed")


def _parse_github_issue_number(backlog_ref: Optional[str]) -> Optional[int]:
    match = _GITHUB_ISSUE_REF_RE.match((backlog_ref or "").strip())
    return int(match.group(1)) if match else None


def _parse_utc_iso(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fetch_github_issue_state(issue_number: int) -> Optional[dict[str, Any]]:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        return None
    repo = os.environ.get("GITHUB_REPO", "alexander-bain/bainluck")
    try:
        import httpx

        resp = httpx.get(
            f"https://api.github.com/repos/{repo}/issues/{issue_number}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning("GitHub issue lookup failed for #%d: %s", issue_number, exc)
        return None


async def sync_resolved_bug_reports_and_notify(
    db: AsyncSession,
    *,
    fetch_issue: Optional[Callable[[int], Optional[dict[str, Any]] | Awaitable[Optional[dict[str, Any]]]]] = None,
    send_report_email: Optional[Callable[[int, AsyncSession], bool | Awaitable[bool]]] = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> dict[str, int]:
    """Sync closed bug-report GitHub issues and email signed-in reporters (#15080)."""
    now = now_fn()
    lookback_cutoff = now - timedelta(days=30)
    result = await db.execute(
        select(BugReport)
        .where(
            BugReport.notification_sent_at.is_(None),
            BugReport.user_email.isnot(None),
            BugReport.backlog_ref.isnot(None),
            BugReport.status.notin_(_SKIP_GITHUB_SYNC_STATUSES),
            BugReport.created_at >= lookback_cutoff,
        )
        .order_by(BugReport.created_at.asc(), BugReport.id.asc())
        .limit(MAX_BUG_REPORT_SCAN_PER_RUN)
    )
    open_reports = list(result.scalars().all())

    issue_fetcher = fetch_issue or _fetch_github_issue_state
    email_sender = send_report_email or send_bug_fixed_email
    issue_cache: dict[int, Optional[dict[str, Any]]] = {}

    checked_github = 0
    failed_github_lookups = 0
    marked_fixed = 0
    emailed = 0
    failed_reports = 0
    attempted_ids: set[int] = set()

    for report in open_reports:
        if is_notify_on_fix_opted_out(report):
            continue
        if not _valid_user_email(report.user_email):
            continue
        issue_number = _parse_github_issue_number(report.backlog_ref)
        if issue_number is None:
            continue
        if issue_number not in issue_cache:
            checked_github += 1
            try:
                fetched_issue = await _maybe_await(issue_fetcher(issue_number))
            except Exception as exc:
                logger.warning(
                    "GitHub issue lookup raised for #%d (%s)",
                    issue_number,
                    type(exc).__name__,
                )
                fetched_issue = None
            if not isinstance(fetched_issue, dict):
                failed_github_lookups += 1
                issue_cache[issue_number] = None
            else:
                issue_cache[issue_number] = fetched_issue
        issue = issue_cache[issue_number]
        if not isinstance(issue, dict):
            continue
        if issue.get("state") != "closed":
            continue
        if issue.get("state_reason") not in (None, "completed"):
            continue
        closed_at = _parse_utc_iso(issue.get("closed_at"))
        if closed_at is None or closed_at < BUG_FIXED_EMAIL_CUTOFF_UTC:
            continue

        attempted_ids.add(report.id)
        try:
            needs_status_update = getattr(report, "status", None) not in BUG_FIXED_EMAIL_STATUSES
            needs_summary = not (report.resolution_summary or "").strip()
            if needs_status_update or needs_summary:
                report.status = "fixed" if needs_status_update else report.status
                if needs_summary:
                    report.resolution_summary = DEFAULT_AUTO_FIXED_RESOLUTION_SUMMARY
                await db.execute(
                    update(BugReport)
                    .where(BugReport.id == report.id)
                    .values(
                        status=report.status,
                        resolution_summary=report.resolution_summary,
                    )
                )
                await db.commit()
                if needs_status_update:
                    marked_fixed += 1

            if emailed < MAX_BUG_FIXED_EMAILS_PER_RUN:
                if await _maybe_await(email_sender(report.id, db)):
                    emailed += 1
        except Exception as exc:
            failed_reports += 1
            logger.error(
                "sync_resolved_bug_reports_and_notify failed processing report #%d (%s)",
                report.id,
                type(exc).__name__,
            )

    if checked_github > 0 and failed_github_lookups == checked_github:
        logger.error(
            "sync_resolved_bug_reports_and_notify: all %d GitHub issue lookups failed",
            checked_github,
        )

    if emailed < MAX_BUG_FIXED_EMAILS_PER_RUN:
        remaining = MAX_BUG_FIXED_EMAILS_PER_RUN - emailed
        sweep_result = await db.execute(
            select(BugReport)
            .where(
                BugReport.notification_sent_at.is_(None),
                BugReport.user_email.isnot(None),
                BugReport.status.in_(tuple(BUG_FIXED_EMAIL_STATUSES)),
                BugReport.resolution_summary.isnot(None),
                BugReport.created_at >= BUG_FIXED_EMAIL_CUTOFF_UTC,
            )
            .order_by(BugReport.created_at.asc(), BugReport.id.asc())
            .limit(remaining + len(attempted_ids))
        )
        for report in sweep_result.scalars().all():
            if emailed >= MAX_BUG_FIXED_EMAILS_PER_RUN:
                break
            if report.id in attempted_ids:
                continue
            if is_notify_on_fix_opted_out(report):
                continue
            if not _valid_user_email(report.user_email):
                continue
            if not (report.resolution_summary or "").strip():
                continue
            try:
                if await _maybe_await(email_sender(report.id, db)):
                    emailed += 1
            except Exception as exc:
                failed_reports += 1
                logger.error(
                    "sync_resolved_bug_reports_and_notify failed sweeping report #%d (%s)",
                    report.id,
                    type(exc).__name__,
                )

    return {
        "checked_github": checked_github,
        "failed_github_lookups": failed_github_lookups,
        "marked_fixed": marked_fixed,
        "emailed": emailed,
        "failed_reports": failed_reports,
    }
