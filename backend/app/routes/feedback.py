"""Bug report submission API for rage shake feature."""

import logging
import re
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import BaseModel, field_validator as pydantic_field_validator
from sqlalchemy import select, update, desc, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.auth import get_optional_user
from app.models.models import BugReport, User
from app.services import get_db, get_db_rw
from app.utils.bug_report_privacy import is_private_only_bug_report

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


BUG_REPORT_CATEGORIES = {
    "ui",
    "data_quality",
    "performance",
    "feature_request",
    "ios",
    "other",
}

_CATEGORY_PATTERNS = {
    "feature_request": [
        (
            r"\b(feature request|please add|can you add|could you add|"
            r"would like|i wish|support for)\b"
        ),
        (
            r"\b(add|allow|let me|need a way to|want to)\b.*\b("
            r"filter|sort|search|pin|share|export|custom|favorite)\b"
        ),
    ],
    "data_quality": [
        (
            r"\b(wrong|incorrect|inaccurate|bad|stale|outdated|missing|"
            r"duplicate|mismatch|mismatched)\b.*\b(odds|probabilit(?:y|ies)|"
            r"score|team|player|market|data|line|spread|total|game|event)\b"
        ),
        (
            r"\b(odds|probabilit(?:y|ies)|score|team|player|market|data|"
            r"line|spread|total|game|event)\b.*\b(wrong|incorrect|inaccurate|"
            r"bad|stale|outdated|missing|duplicate|mismatch|mismatched)\b"
        ),
        (
            r"\b(not updating|hasn'?t updated|old odds|bad match|wrong team|"
            r"wrong player|wrong score|missing game|missing market)\b"
        ),
    ],
    "performance": [
        (
            r"\b(slow|lag|laggy|freez(?:e|es|ing)|hang(?:s|ing)?|stuck|"
            r"timeout|timed out|loading forever)\b"
        ),
        (
            r"\b(crash(?:es|ed|ing)?|unresponsive|spinning|spinner|"
            r"takes forever|won'?t load|doesn'?t load)\b"
        ),
    ],
    "ios": [
        (
            r"\b(ios|iphone|ipad|testflight|swiftui|apple sign[- ]?in|"
            r"face id|touch id|keychain|push notification|apns)\b"
        ),
        r"\b(native app|mobile app|macos|mac app)\b",
    ],
    "ui": [
        (
            r"\b(layout|button|text|label|font|color|image|card|modal|sheet|"
            r"chart|nav|navigation|tab|screen|view)\b.*\b(broken|blank|"
            r"cut off|overlap|overlapping|hidden|unreadable|misaligned|"
            r"cropped|too small|too large|doesn'?t fit)\b"
        ),
        (
            r"\b(broken|blank|cut off|overlap|overlapping|hidden|unreadable|"
            r"misaligned|cropped|too small|too large|doesn'?t fit)\b.*\b("
            r"layout|button|text|label|font|color|image|card|modal|sheet|"
            r"chart|nav|navigation|tab|screen|view)\b"
        ),
        r"\b(can'?t tap|tap target|visual bug|looks wrong|display issue|render(?:ing)? issue)\b",
    ],
}

_CATEGORY_TIEBREAK = [
    "feature_request",
    "data_quality",
    "performance",
    "ios",
    "ui",
]


def _flatten_app_state_text(value: object, *, depth: int = 0, limit: int = 80) -> list[str]:
    if value is None or depth > 3 or limit <= 0:
        return []
    if isinstance(value, dict):
        parts: list[str] = []
        for key, child in value.items():
            if len(parts) >= limit:
                break
            if isinstance(key, str):
                parts.append(key)
            parts.extend(
                _flatten_app_state_text(
                    child,
                    depth=depth + 1,
                    limit=limit - len(parts),
                )
            )
        return parts[:limit]
    if isinstance(value, (list, tuple)):
        parts = []
        for child in value:
            if len(parts) >= limit:
                break
            parts.extend(
                _flatten_app_state_text(
                    child,
                    depth=depth + 1,
                    limit=limit - len(parts),
                )
            )
        return parts[:limit]
    if isinstance(value, (str, int, float, bool)):
        return [str(value)]
    return []


def categorize_bug_report(
    description: str | None,
    app_state: dict | None = None,
) -> str:
    """Deterministically assign the first-pass admin category for a bug report."""
    parts = [description or ""]
    parts.extend(_flatten_app_state_text(app_state))
    text = " ".join(parts).lower()
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "other"

    scores = {category: 0 for category in BUG_REPORT_CATEGORIES if category != "other"}
    for category, patterns in _CATEGORY_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, text):
                scores[category] += 1

    # Platform context is useful, but should not override a clear report type.
    if re.search(
        r"\b(platform|device|os|system name)\b.{0,40}\b(ios|iphone|ipad|macos)\b",
        text,
    ):
        scores["ios"] += 1

    top_score = max(scores.values(), default=0)
    if top_score <= 0:
        return "other"

    for category in _CATEGORY_TIEBREAK:
        if scores[category] == top_score:
            return category
    return "other"


class BugReportSubmission(BaseModel):
    description: Optional[str] = None
    screenshot_base64: Optional[str] = None
    app_state: Optional[dict] = None
    notify_on_fix: Optional[bool] = None

    @pydantic_field_validator("description")
    @classmethod
    def check_description_length(cls, v):
        if v and len(v) > 5000:
            raise ValueError("Description too long (max 5000 chars)")
        return v

    @pydantic_field_validator("screenshot_base64")
    @classmethod
    def check_screenshot_size(cls, v):
        if v and len(v) > 2_000_000:
            raise ValueError("Screenshot too large (max ~1.5MB)")
        return v

    @pydantic_field_validator("app_state")
    @classmethod
    def check_app_state_size(cls, v):
        if v:
            import json
            if len(json.dumps(v)) > 50_000:
                raise ValueError("App state too large (max 50KB)")
        return v


def _enqueue_bug_report_github_issue(report_id: int) -> None:
    """Best-effort enqueue of the GitHub-issue task for a stored bug report.

    Synchronous by design (#1703): the caller schedules it as a Starlette
    background task, so the blocking kombu publish runs in the threadpool after
    the response has been sent instead of on the event loop in front of it.

    A broker outage must not fail the submission — anonymous reporting keeps
    working (gotcha #29) — but it must not pass silently either. What the log
    can honestly say is bounded by what a raised publish actually proves: kombu
    can fail *after* the message reached the broker, so the failure is
    AMBIGUOUS. The warning therefore says the enqueue was not CONFIRMED; it
    never claims no GitHub issue will be created, because that is a fact this
    frame does not have.
    """
    try:
        from app.tasks import celery_app
        celery_app.send_task(
            "app.tasks.create_github_issue_for_bug_report", args=[report_id]
        )
    except Exception:
        logger.warning(
            "Bug report #%d stored but its GitHub-issue enqueue was not "
            "confirmed; the task may or may not have been queued",
            report_id,
            exc_info=True,
        )


@router.post("/bug-report")
async def submit_bug_report(
    request: Request,
    body: BugReportSubmission,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db_rw),
    user: User | None = Depends(get_optional_user),
):
    raw_session_id = request.headers.get("x-session-id")
    if raw_session_id and raw_session_id.strip().lower().startswith(("tf-shot:", "tf-crash:")):
        session_id = f"shake:{raw_session_id.strip()}"[:100]
    else:
        session_id = raw_session_id
    user_id = user.id if user else None

    user_email = user.email if user else None

    stored_app_state = dict(body.app_state) if isinstance(body.app_state, dict) else body.app_state
    if body.notify_on_fix is not None:
        stored_app_state = dict(stored_app_state) if isinstance(stored_app_state, dict) else {}
        stored_app_state["notify_on_fix"] = bool(body.notify_on_fix)

    report = BugReport(
        user_id=user_id,
        user_email=user_email,
        session_id=session_id,
        description=body.description,
        screenshot_base64=body.screenshot_base64,
        app_state=stored_app_state,
        status="new",
        category=categorize_bug_report(body.description, stored_app_state),
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)
    logger.info(
        "Bug report #%d submitted (user=%s, session=%s, desc=%s)",
        report.id, user_id, session_id,
        (body.description or "")[:50],
    )

    # #1703: `send_task` is a blocking kombu publish (~19s against a dead
    # broker) and used to run inline here, in an `async def`, holding the event
    # loop and the reader's 200 behind it. As a background task it runs after
    # the response is sent, in Starlette's threadpool.
    #
    # What that buys, stated no larger than it is: the submission itself never
    # waits on the broker. It does NOT make concurrent requests immune — the
    # threadpool is shared and finite, so enough simultaneously blocked
    # publishes can still make other threadpool work queue behind them. And it
    # is best-effort, not durable: a background task is process-local and dies
    # with the dyno, which is why the helper logs loudly instead of pretending.
    if not is_private_only_bug_report(report.app_state):
        background_tasks.add_task(_enqueue_bug_report_github_issue, report.id)

    return {"status": "ok", "id": report.id, "category": report.category}


@router.post("/testflight-webhook")
async def testflight_feedback_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db_rw),
):
    """Decision 220-A: App Store Connect's beta-feedback webhook.

    Checks Apple's signature, fetches the screenshot or crash submission with
    the App Store Connect key, stores it as a ``BugReport`` and files it through
    the same task as a shake report. Switched off (404) until its four settings
    exist; see ``app/services/testflight_feedback.py``. A delivery we already
    stored files nothing new, so Apple's retries are safe."""
    import os

    import httpx
    from fastapi import HTTPException

    from app.services import testflight_feedback as tf

    config = tf.config_from_env(os.environ)
    if config is None:
        raise HTTPException(status_code=404, detail="Not Found")

    body = await request.body()
    if len(body) > tf.MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")
    if not tf.verify_signature(config.secret, body, request.headers.get(tf.SIGNATURE_HEADER)):
        logger.warning("TestFlight webhook: signature check failed")
        raise HTTPException(status_code=401, detail="Bad signature")

    import json
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Body is not JSON")
    event = tf.parse_event(payload)
    if event == "ping":
        return {"status": "ping"}
    if event is None:
        return {"status": "ignored"}

    key = tf.session_key(event)
    existing = await db.execute(select(BugReport.id).where(BugReport.session_id == key).limit(1))
    prior = existing.scalar_one_or_none()
    if prior is not None:
        return {"status": "duplicate", "id": prior}

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            fetched = await tf.fetch_submission(config, event, client)
    except Exception as exc:
        # Non-2xx tells Apple to deliver again later.
        logger.warning("TestFlight webhook: fetching %s failed (%s)", key, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not fetch the feedback yet")

    report = BugReport(status="new", **tf.bug_report_fields(event, fetched))
    db.add(report)
    await db.commit()
    await db.refresh(report)
    logger.info("TestFlight %s stored as bug report #%d", key, report.id)
    background_tasks.add_task(_enqueue_bug_report_github_issue, report.id)
    return {"status": "ok", "id": report.id}
