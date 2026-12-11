#!/usr/bin/env python3
"""Fetch private non-PII triage context for automatic GitHub bug-report routing (#15399).

Runs in `.github/workflows/bug-report-triage.yml` before the read-only triage model step,
holding `ADMIN_TOKEN` only during this fetch so the model step itself holds zero admin
credentials and never receives reporter addresses, user IDs, session IDs, or images.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from app.utils.agent_origin import tagged  # noqa: E402

DEFAULT_API_BASE = "https://api.bainluck.com"
CONTEXT_FILENAME = ".triage-context.json"
_REPORT_ID_PATTERNS = (
    re.compile(r"\|\s*Report ID\s*\|\s*#(\d+)\s*\|", re.IGNORECASE),
    re.compile(r"/admin/bug-reports\?id=(\d+)\b", re.IGNORECASE),
    re.compile(r"\(report\s*#(\d+)\)", re.IGNORECASE),
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_ALLOWED_KEYS = (
    "report_id",
    "category",
    "description",
    "screenshot_summary",
    "current_page",
    "platform",
    "app_version",
    "build_number",
    "source",
    "testflight_kind",
    "diagnosis",
)


def extract_report_id(issue_body: str | None) -> int | None:
    """Extract numeric BugReport ID from a `[Bug Report]` GitHub issue body."""
    if not issue_body:
        return None
    for pattern in _REPORT_ID_PATTERNS:
        match = pattern.search(issue_body)
        if match:
            try:
                rid = int(match.group(1))
            except ValueError:
                continue
            if rid > 0:
                return rid
    return None


def _scrub_value(value: object) -> object:
    if isinstance(value, str):
        return _EMAIL_RE.sub("[redacted email]", value)
    return value


def sanitize_triage_context(payload: object) -> dict[str, object] | None:
    """Keep only allowed non-PII triage fields with emails scrubbed."""
    if not isinstance(payload, dict):
        return None
    cleaned: dict[str, object] = {}
    for key in _ALLOWED_KEYS:
        val = payload.get(key)
        if val is not None:
            cleaned[key] = _scrub_value(val)
    return cleaned or None


def fetch_triage_context(
    report_id: int,
    admin_token: str,
    *,
    api_base: str = DEFAULT_API_BASE,
    timeout: float = 8.0,
) -> dict[str, object] | None:
    """Fetch `/api/admin/bug-reports/{report_id}/triage-context` using stdlib urllib."""
    base = api_base.rstrip("/")
    url = f"{base}/api/admin/bug-reports/{report_id}/triage-context"
    req = urllib.request.Request(
        url,
        headers=tagged(
            url,
            {
                "Authorization": f"Bearer {admin_token}",
                "Accept": "application/json",
            },
        ),
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return sanitize_triage_context(data)


def main() -> int:
    """Write `.triage-context.json` when available; never fail or print secrets/words."""
    target = Path(os.environ.get("TRIAGE_CONTEXT_PATH", CONTEXT_FILENAME))
    if target.exists():
        try:
            target.unlink()
        except OSError:
            pass

    admin_token = (os.environ.get("ADMIN_TOKEN") or "").strip()
    issue_body = os.environ.get("ISSUE_BODY") or ""
    report_id = extract_report_id(issue_body)
    if not admin_token or report_id is None:
        return 0

    api_base = (os.environ.get("BAINLUCK_API") or DEFAULT_API_BASE).strip() or DEFAULT_API_BASE
    context = fetch_triage_context(report_id, admin_token, api_base=api_base)
    if not context:
        return 0

    target.write_text(json.dumps(context, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
