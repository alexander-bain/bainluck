"""Weekly Anthropic model-list watch for stronger releases (#15015, Decision 684: A item 6).

Reads Anthropic's model catalog on a weekly ``background`` schedule. When the
provider lists an Anthropic model newer than ``STRONGEST_MODEL`` that is not yet
registered in ``app.services.llm_models.MODELS``, opens one GitHub issue naming
that model (never automatically upgrading runtime configuration — any upgrade is
a reviewed change with pricing metadata and an eval run).

Deduplication is two-layer and fail-closed so the same model is never filed
twice even if an issue is later closed or the durable snapshot is empty:
1. Durable snapshot row in Postgres ``durable_state_snapshots``.
2. GitHub issue search (``state=all``, label ``llm-model-watch``) matching the
   deterministic marker ``strongest-model-watch:<model_id>``.
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.durable_snapshots import (
    STATUS_OK,
    STATUS_SUPERSEDED,
    publish_snapshot,
    read_snapshot,
)
from app.services.llm_models import MODELS, STRONGEST_MODEL, ModelSpec
from app.tasks import bug_report_github
from app.tasks.base import get_task_session
from app.utils.discover_fun_scout import FunScoutMissingKeyError, SCOUT_ANTHROPIC_API_KEY_ENV
from app.utils.durable_state import DurableEnvelope

logger = logging.getLogger(__name__)

MODEL_WATCH_SNAPSHOT_IDENTITY = "strongest_model_watch:filed_models"
MODEL_WATCH_SCHEMA_VERSION = "1"
MODEL_WATCH_SOURCE = "check_strongest_model_updates"
MODEL_WATCH_LABEL = "llm-model-watch"
MODEL_WATCH_TITLE_PREFIX = "Newer Anthropic model available:"
MODEL_WATCH_MAX_AGE_S = 100.0 * 365.0 * 86400.0
MODEL_LIST_PAGE_LIMIT = 100
MODEL_LIST_MAX_PAGES = 10
MODEL_WATCH_TIMEOUT_S = 30.0
_ISSUE_FETCH_TIMEOUT_S = 20.0
_MARKER_RE = re.compile(r"(?m)^\s*strongest-model-watch:([^\s`]+)\b")


def model_watch_marker(model_id: str) -> str:
    """Return the canonical marker line embedded in filed model-watch issues."""
    return f"strongest-model-watch:{model_id}"


def build_model_watch_anthropic_client() -> Any:
    """Build an Anthropic SDK client for model discovery from ``ANTHROPIC_API_KEY_SCOUT``."""
    import anthropic

    api_key = (os.getenv(SCOUT_ANTHROPIC_API_KEY_ENV) or "").strip()
    if not api_key:
        raise FunScoutMissingKeyError(
            f"{SCOUT_ANTHROPIC_API_KEY_ENV} is not set in this environment"
        )
    return anthropic.Anthropic(
        api_key=api_key,
        timeout=MODEL_WATCH_TIMEOUT_S,
        max_retries=0,
    )


def _parse_utc_datetime(raw: Any) -> Optional[datetime]:
    """Normalize a datetime or ISO-8601 timestamp string to UTC."""
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _parse_model_entry(item: Any) -> Optional[tuple[str, datetime, str]]:
    """Extract ``(model_id, created_at_utc, display_name)`` from a provider entry."""
    if isinstance(item, Mapping):
        model_id = str(item.get("id") or "").strip()
        created_at = _parse_utc_datetime(item.get("created_at"))
        display_name = str(item.get("display_name") or model_id).strip()
    else:
        model_id = str(getattr(item, "id", "") or "").strip()
        created_at = _parse_utc_datetime(getattr(item, "created_at", None))
        display_name = str(getattr(item, "display_name", "") or model_id).strip()
    if not model_id or created_at is None:
        return None
    return model_id, created_at, display_name


def _fetch_provider_models(client: Any) -> list[tuple[str, datetime, str]]:
    """Read Anthropic's model catalog via bounded ``models.list`` pagination."""
    collected: list[tuple[str, datetime, str]] = []
    seen_ids: set[str] = set()
    after_id: Optional[str] = None

    for _page in range(MODEL_LIST_MAX_PAGES):
        kwargs: dict[str, Any] = {"limit": MODEL_LIST_PAGE_LIMIT}
        if after_id:
            kwargs["after_id"] = after_id
        page = client.models.list(**kwargs)

        raw_items = getattr(page, "data", page)
        if raw_items is None:
            break
        items = list(raw_items)
        for item in items:
            parsed = _parse_model_entry(item)
            if parsed is None or parsed[0] in seen_ids:
                continue
            seen_ids.add(parsed[0])
            collected.append(parsed)

        has_more = bool(getattr(page, "has_more", False))
        next_after = getattr(page, "last_id", None)
        if not has_more or not next_after or next_after == after_id or not items:
            break
        after_id = str(next_after)

    return collected


def find_newer_unregistered_models(
    provider_models: Sequence[tuple[str, datetime, str]],
    *,
    baseline_model: str = STRONGEST_MODEL,
    registered_models: Mapping[str, ModelSpec] = MODELS,
) -> tuple[Optional[datetime], list[tuple[str, datetime, str]]]:
    """Return ``(baseline_created_at, candidates)`` strictly newer than ``baseline_model``."""
    by_id = {model_id: created_at for model_id, created_at, _ in provider_models}
    baseline_created_at = by_id.get(baseline_model)
    if baseline_created_at is None:
        spec = registered_models.get(baseline_model)
        provider_name = spec.provider if spec is not None else "anthropic"
        known_dates = [
            by_id[mid]
            for mid, mspec in registered_models.items()
            if mspec.provider == provider_name and mid in by_id
        ]
        if known_dates:
            baseline_created_at = max(known_dates)
    if baseline_created_at is None:
        return None, []

    candidates = [
        entry
        for entry in provider_models
        if entry[0] not in registered_models and entry[1] > baseline_created_at
    ]
    candidates.sort(key=lambda entry: (entry[1], entry[0]))
    return baseline_created_at, candidates


def _fetch_existing_watch_issues(
    github_token: str,
    http_get: Optional[Callable[..., Any]] = None,
) -> tuple[bool, dict[str, int], Optional[str]]:
    """Fetch open and closed ``llm-model-watch`` issues from GitHub REST."""
    getter = http_get or httpx.get
    existing: dict[str, int] = {}
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    for page in range(1, MODEL_LIST_MAX_PAGES + 1):
        try:
            resp = getter(
                f"https://api.github.com/repos/{bug_report_github.REPO}/issues",
                headers=headers,
                params={
                    "state": "all",
                    "labels": MODEL_WATCH_LABEL,
                    "per_page": MODEL_LIST_PAGE_LIMIT,
                    "page": page,
                },
                timeout=_ISSUE_FETCH_TIMEOUT_S,
            )
            resp.raise_for_status()
            rows = resp.json()
        except Exception as exc:  # noqa: BLE001 — fail closed so duplicates cannot slip through
            return False, {}, f"{exc.__class__.__name__}: {str(exc)[:200]}"

        if not isinstance(rows, list):
            return False, {}, f"Unexpected GitHub issues payload: {type(rows).__name__}"

        for issue in rows:
            if not isinstance(issue, Mapping) or "pull_request" in issue:
                continue
            issue_num = issue.get("number")
            if not isinstance(issue_num, int):
                continue
            body = str(issue.get("body") or "")
            for match in _MARKER_RE.finditer(body):
                model_id = match.group(1).strip()
                if model_id and (model_id not in existing or issue_num < existing[model_id]):
                    existing[model_id] = issue_num
            title = str(issue.get("title") or "").strip()
            if title.startswith(MODEL_WATCH_TITLE_PREFIX):
                titled_model = title[len(MODEL_WATCH_TITLE_PREFIX) :].strip()
                if titled_model and (
                    titled_model not in existing or issue_num < existing[titled_model]
                ):
                    existing[titled_model] = issue_num

        if len(rows) < MODEL_LIST_PAGE_LIMIT:
            break
    else:
        return False, {}, "GitHub model-watch issue list hit pagination cap (truncated)"

    return True, existing, None


def _format_model_issue(
    model_id: str,
    created_at: datetime,
    display_name: str,
    *,
    baseline_model: str,
    baseline_created_at: datetime,
) -> tuple[str, str, list[str]]:
    """Build title, body, and taxonomy labels for a newly discovered Anthropic model."""
    title = f"{MODEL_WATCH_TITLE_PREFIX} {model_id}"
    lines = [
        f"Provider catalog lists Anthropic model `{model_id}` (`{display_name}`), "
        f"published `{created_at.isoformat()}`, which is newer than current "
        f"`STRONGEST_MODEL` (`{baseline_model}`, `{baseline_created_at.isoformat()}`) "
        "and is not registered in `backend/app/services/llm_models.py`.",
        "",
        "**No runtime setting changed automatically.** Per Decision 684: A, an upgrade requires:",
        "1. Adding pricing, capabilities, and sampling/effort rules to `MODELS` in `backend/app/services/llm_models.py`.",
        "2. Running the card eval (#14971) and reviewing results before switching `STRONGEST_MODEL`.",
        "",
        f"{model_watch_marker(model_id)}  (dedupe key — do not edit)",
    ]
    labels = [MODEL_WATCH_LABEL, "needs-agent", "area:backend", "type:chore", "priority:p2"]
    return title, "\n".join(lines), labels


async def _persist_filed_models(
    db: AsyncSession,
    *,
    filed_models: dict[str, Any],
    prior_generation: Optional[int],
    now_utc: datetime,
) -> tuple[bool, int]:
    """Persist the non-repeating model-watch ledger to ``durable_state_snapshots``."""
    generation = int(now_utc.timestamp() * 1000)
    if prior_generation is not None and generation <= prior_generation:
        generation = prior_generation + 1
    envelope = DurableEnvelope.build(
        identity=MODEL_WATCH_SNAPSHOT_IDENTITY,
        schema_version=MODEL_WATCH_SCHEMA_VERSION,
        payload={
            "baseline_model": STRONGEST_MODEL,
            "models": dict(filed_models),
        },
        generated_at=now_utc,
        complete=True,
        source=MODEL_WATCH_SOURCE,
        generation=generation,
    )
    stage = await publish_snapshot(db, envelope)
    return stage.get("status") in (STATUS_OK, STATUS_SUPERSEDED), generation


async def run_check_strongest_model_updates_with_session(
    db: AsyncSession,
    *,
    client: Any = None,
    github_token: Optional[str] = None,
    issue_creator: Optional[Callable[[str, str, list[str]], tuple[int, str]]] = None,
    project_adder: Optional[Callable[[str], None]] = None,
    issue_fetcher: Optional[Callable[[str], tuple[bool, dict[str, int], Optional[str]]]] = None,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Check Anthropic's model list and file at most one GitHub issue per newer unknown model."""
    ref_now = now_utc or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    if client is None:
        try:
            client = build_model_watch_anthropic_client()
        except FunScoutMissingKeyError:
            logger.info("%s not set — skipping weekly model-list check", SCOUT_ANTHROPIC_API_KEY_ENV)
            return {
                "status": "skipped_no_anthropic_key",
                "terminal": "skipped",
                "checked_models": 0,
                "candidates": [],
                "filed": [],
            }

    try:
        provider_models = _fetch_provider_models(client)
    except Exception as exc:  # noqa: BLE001 — fail loudly without leaking credentials
        logger.warning(
            "check_strongest_model_updates: models.list failed (%s): %s",
            exc.__class__.__name__,
            str(exc)[:200],
        )
        return {
            "status": "provider_error",
            "terminal": "failed",
            "error_class": exc.__class__.__name__,
            "checked_models": 0,
            "candidates": [],
            "filed": [],
        }

    baseline_created_at, candidates = find_newer_unregistered_models(provider_models)
    if baseline_created_at is None:
        logger.warning(
            "check_strongest_model_updates: %s missing from provider model list (%d returned)",
            STRONGEST_MODEL,
            len(provider_models),
        )
        return {
            "status": "baseline_not_found",
            "terminal": "failed",
            "baseline_model": STRONGEST_MODEL,
            "checked_models": len(provider_models),
            "candidates": [],
            "filed": [],
        }

    if not candidates:
        return {
            "status": "up_to_date",
            "terminal": "complete",
            "baseline_model": STRONGEST_MODEL,
            "baseline_created_at": baseline_created_at.isoformat(),
            "checked_models": len(provider_models),
            "candidates": [],
            "filed": [],
        }

    snap_read = await read_snapshot(
        db,
        MODEL_WATCH_SNAPSHOT_IDENTITY,
        expected_version=MODEL_WATCH_SCHEMA_VERSION,
        max_age_s=MODEL_WATCH_MAX_AGE_S,
        now=ref_now,
    )
    if snap_read.status not in ("ok", "missing"):
        logger.warning(
            "check_strongest_model_updates: durable dedup unavailable (%s: %s)",
            snap_read.status,
            snap_read.error,
        )
        return {
            "status": "dedup_unavailable",
            "terminal": "failed",
            "reason": f"durable_{snap_read.status}",
            "checked_models": len(provider_models),
            "candidates": [c[0] for c in candidates],
            "filed": [],
        }

    filed_models: dict[str, Any] = {}
    prior_generation: Optional[int] = None
    if snap_read.ok and snap_read.envelope is not None:
        prior_generation = snap_read.envelope.generation
        raw_models = (snap_read.envelope.payload or {}).get("models")
        if isinstance(raw_models, Mapping):
            filed_models = dict(raw_models)

    unrecorded = [entry for entry in candidates if entry[0] not in filed_models]
    if not unrecorded:
        return {
            "status": "already_filed",
            "terminal": "complete",
            "baseline_model": STRONGEST_MODEL,
            "baseline_created_at": baseline_created_at.isoformat(),
            "checked_models": len(provider_models),
            "candidates": [c[0] for c in candidates],
            "already_recorded": [c[0] for c in candidates],
            "filed": [],
        }

    resolved_token = (
        bug_report_github.GITHUB_TOKEN if github_token is None else github_token
    )
    if not resolved_token and (issue_fetcher is None or issue_creator is None):
        logger.warning("GITHUB_TOKEN not set — deferring model-watch filing for %d models", len(unrecorded))
        return {
            "status": "skipped_no_github_token",
            "terminal": "skipped",
            "baseline_model": STRONGEST_MODEL,
            "checked_models": len(provider_models),
            "candidates": [c[0] for c in candidates],
            "filed": [],
        }

    if issue_fetcher is not None:
        gh_ok, existing_gh, gh_err = issue_fetcher(resolved_token)
    else:
        gh_ok, existing_gh, gh_err = _fetch_existing_watch_issues(resolved_token)

    if not gh_ok:
        logger.warning("check_strongest_model_updates: GitHub issue list failed: %s", gh_err)
        return {
            "status": "dedup_unknown_no_op",
            "terminal": "failed",
            "error": gh_err,
            "checked_models": len(provider_models),
            "candidates": [c[0] for c in candidates],
            "filed": [],
        }

    creator = issue_creator or bug_report_github.create_github_issue
    adder = project_adder or bug_report_github.add_to_project_board

    filed: list[dict[str, Any]] = []
    backfilled: list[dict[str, Any]] = []
    durable_ok = True

    for model_id, created_at, display_name in unrecorded:
        existing_num = existing_gh.get(model_id)
        if existing_num is not None:
            filed_models[model_id] = {
                "issue_number": existing_num,
                "created_at": created_at.isoformat(),
                "display_name": display_name,
                "recorded_at": ref_now.isoformat(),
                "source": "github_existing",
            }
            persisted, prior_generation = await _persist_filed_models(
                db,
                filed_models=filed_models,
                prior_generation=prior_generation,
                now_utc=ref_now,
            )
            if not persisted:
                durable_ok = False
            backfilled.append({"model_id": model_id, "issue_number": existing_num})
            continue

        title, body, labels = _format_model_issue(
            model_id,
            created_at,
            display_name,
            baseline_model=STRONGEST_MODEL,
            baseline_created_at=baseline_created_at,
        )
        try:
            issue_number, issue_node_id = creator(title, body, labels)
        except Exception as exc:  # noqa: BLE001 — fail loudly and stop remaining creates
            logger.warning(
                "check_strongest_model_updates: create_github_issue failed for %s: %s",
                model_id,
                exc,
            )
            return {
                "status": "issue_create_failed",
                "terminal": "failed",
                "error_class": exc.__class__.__name__,
                "error": str(exc)[:200],
                "checked_models": len(provider_models),
                "candidates": [c[0] for c in candidates],
                "filed": filed,
                "backfilled": backfilled,
                "durable_ok": durable_ok,
            }

        try:
            adder(issue_node_id)
        except Exception:  # noqa: BLE001 — non-fatal board link failure matches sentinel_filing
            logger.warning(
                "check_strongest_model_updates: add_to_project_board failed for #%s (non-fatal)",
                issue_number,
                exc_info=True,
            )

        filed_models[model_id] = {
            "issue_number": issue_number,
            "created_at": created_at.isoformat(),
            "display_name": display_name,
            "filed_at": ref_now.isoformat(),
            "source": "created",
        }
        persisted, prior_generation = await _persist_filed_models(
            db,
            filed_models=filed_models,
            prior_generation=prior_generation,
            now_utc=ref_now,
        )
        if not persisted:
            durable_ok = False
        filed.append({"model_id": model_id, "issue_number": issue_number})

    return {
        "status": "filed" if filed else "already_filed",
        "terminal": "complete" if durable_ok else "partial",
        "baseline_model": STRONGEST_MODEL,
        "baseline_created_at": baseline_created_at.isoformat(),
        "checked_models": len(provider_models),
        "candidates": [c[0] for c in candidates],
        "filed": filed,
        "backfilled": backfilled,
        "durable_ok": durable_ok,
    }


async def run_check_strongest_model_updates(**kwargs: Any) -> dict[str, Any]:
    """Run the weekly model check inside a Celery task async DB session."""
    async with get_task_session() as db:
        return await run_check_strongest_model_updates_with_session(db, **kwargs)
