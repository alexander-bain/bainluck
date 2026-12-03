"""#14183 row 6: assemble_theme_collections shared budget, soft-limit recovery, and verdict."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from app.tasks import theme_assembly as ta
from app.utils.task_verdict import (
    COMPLETE,
    FAILED,
    PARTIAL,
    UNKNOWN,
    verdict_for,
)
from app.utils.theme_definitions import Decision, ThemeDefinition

NOW = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)


def _dummy_defn(slug: str) -> ThemeDefinition:
    return ThemeDefinition(
        subject=slug,
        scope="continuing",
        retention_days=14,
        rule_version=f"{slug}@1",
        container_kind="theme",
        category="tech",
        display_name=slug,
        decider=lambda defn, m, *, now: Decision(
            "excluded", "not_this_subject", defn.rule_version, None, {}
        ),
        population=lambda *a, **k: {},
    )


class _DummySession:
    def __init__(self):
        self.rollbacks = 0

    async def rollback(self):
        self.rollbacks += 1


class _SessionCtx:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_shared_task_budget_skips_later_containers_cleanly(monkeypatch):
    monkeypatch.setenv(ta.THEME_ASSEMBLY_ENABLED_ENV, "1")
    session = _DummySession()
    ticks = iter([0.0, 200.0])  # after container 0 finishes, <15s of 180s budget remains
    monkeypatch.setattr(ta, "_monotonic", lambda: next(ticks))

    defns = {"first": _dummy_defn("first"), "second": _dummy_defn("second")}
    seen: list[tuple[str, float | None]] = []

    async def _fake_assemble(sess, defn, *, apply, now, deadline=None):
        seen.append((defn.slug(), deadline))
        return {"slug": defn.slug(), "terminal": "complete", "reason": None}

    with (
        patch.object(ta, "REGISTRY", defns),
        patch("app.utils.busy_db_defer.should_defer", return_value=False),
        patch("app.tasks.base.get_task_session", return_value=_SessionCtx(session)),
        patch.object(ta, "_schema_gate", new=AsyncMock(return_value=None)),
        patch.object(ta, "_assemble_one", side_effect=_fake_assemble),
    ):
        result = await ta._run_assemble_theme_collections(apply=True, now=NOW)

    assert seen == [("first", float(ta.PASS_BUDGET_S))]
    assert result["terminal"] == "partial"
    assert result["reason"] == "some_container_incomplete"
    assert result["containers"] == [
        {"slug": "first", "terminal": "complete", "reason": None},
        {"slug": "second", "terminal": "partial", "reason": "budget_exhausted"},
    ]


@pytest.mark.asyncio
async def test_soft_time_limit_rolls_back_and_returns_partial(monkeypatch):
    monkeypatch.setenv(ta.THEME_ASSEMBLY_ENABLED_ENV, "1")
    session = _DummySession()
    monkeypatch.setattr(ta, "_monotonic", lambda: 0.0)

    defns = {"first": _dummy_defn("first"), "second": _dummy_defn("second")}

    async def _raise_soft(sess, defn, *, apply, now, deadline=None):
        raise SoftTimeLimitExceeded()

    with (
        patch.object(ta, "REGISTRY", defns),
        patch("app.utils.busy_db_defer.should_defer", return_value=False),
        patch("app.tasks.base.get_task_session", return_value=_SessionCtx(session)),
        patch.object(ta, "_schema_gate", new=AsyncMock(return_value=None)),
        patch.object(ta, "_assemble_one", side_effect=_raise_soft),
    ):
        result = await ta._run_assemble_theme_collections(apply=True, now=NOW)

    assert session.rollbacks == 1
    assert result["terminal"] == "partial"
    assert result["containers"] == [
        {"slug": "first", "terminal": "partial", "reason": "soft_time_limit"}
    ]


@pytest.mark.asyncio
async def test_settle_revision_reuses_preloaded_rows_without_requerying():
    row1 = ta.MemberRow(
        id=101,
        name="Market 101",
        source="polymarket",
        external_id="pm-101",
        status="open",
        llm_sport_category="tech",
        settled_at=None,
        market_metadata=None,
        outcomes=(ta.OutcomeRow("Yes", None, None, 0.5, 1),),
    )
    row2 = ta.MemberRow(
        id=202,
        name="Market 202",
        source="polymarket",
        external_id="pm-202",
        status="open",
        llm_sport_category="tech",
        settled_at=None,
        market_metadata=None,
        outcomes=(ta.OutcomeRow("Yes", None, None, 0.4, 2),),
    )

    with (
        patch.object(ta, "_load_markets", new=AsyncMock(return_value={202: row2})) as mock_load,
        patch.object(ta, "_read_stored", return_value=None),
        patch.object(ta, "bump_revision", new=AsyncMock(return_value=2)),
        patch.object(
            ta,
            "build_snapshot",
            return_value=SimpleNamespace(revision=1, payload=lambda: b"{}"),
        ),
        patch.object(ta, "choose_revision", return_value=(False, "identical")),
    ):
        snap, reason, bumped = await ta._settle_revision(
            session=None,
            container={"id": 10, "slug": "ai", "name": "AI"},
            revision=1,
            members={101: "title", 202: "side_question"},
            membership_changed=False,
            inventory_complete=True,
            redis_client=None,
            preloaded_rows={101: row1},
        )

    assert (reason, bumped, snap.revision) == ("identical", False, 1)
    mock_load.assert_awaited_once_with(None, [202])


def test_task_verdict_enforces_assemble_theme_collections():
    ok = verdict_for("assemble_theme_collections", {"terminal": "complete"})
    partial = verdict_for("assemble_theme_collections", {"terminal": "partial"})
    failed = verdict_for("assemble_theme_collections", {"terminal": "failed"})
    skipped = verdict_for("assemble_theme_collections", {"terminal": "skipped"})

    assert ok.verdict == COMPLETE and ok.blocks_success is False
    assert partial.verdict == PARTIAL and partial.blocks_success is True
    assert failed.verdict == FAILED and failed.blocks_success is True
    assert skipped.verdict == UNKNOWN and skipped.authoritative is True and skipped.blocks_success is True
