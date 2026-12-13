"""Tests for #15015 / Decision 684: A item 6 — weekly Anthropic model-list watch."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services.llm_models import CLAUDE_OPUS_MODEL, CLAUDE_SONNET_MODEL, STRONGEST_MODEL
from app.tasks import check_strongest_model as mod
from app.utils.durable_state import MISSING, OK, UNAVAILABLE, DurableEnvelope, EnvelopeRead

_T0 = datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc)
_T_OLDER = datetime(2025, 5, 1, 0, 0, tzinfo=timezone.utc)
_T_NEWER = datetime(2025, 6, 15, 0, 0, tzinfo=timezone.utc)
_T_NOW = datetime(2025, 6, 20, 12, 0, tzinfo=timezone.utc)


class _FakeModelsClient:
    def __init__(self, pages: list[SimpleNamespace]):
        self._pages = list(pages)
        self.calls: list[dict] = []
        self.models = self

    def list(self, **kwargs):
        self.calls.append(dict(kwargs))
        after_id = kwargs.get("after_id")
        if after_id is None:
            return self._pages[0]
        return self._pages[1]


def _make_memory_store(monkeypatch):
    store: dict[str, DurableEnvelope] = {}

    async def _fake_read(db, identity, *, expected_version=None, max_age_s=0.0, now=None):
        env = store.get(identity)
        if env is None:
            return EnvelopeRead(status=MISSING, tier="durable")
        return EnvelopeRead(status=OK, tier="durable", envelope=env)

    async def _fake_publish(db, envelope):
        prior = store.get(envelope.identity)
        if prior is not None and envelope.generation < prior.generation:
            return {"status": "superseded", "identity": envelope.identity}
        store[envelope.identity] = envelope
        return {"status": "ok", "identity": envelope.identity}

    monkeypatch.setattr(mod, "read_snapshot", _fake_read)
    monkeypatch.setattr(mod, "publish_snapshot", _fake_publish)
    return store


@pytest.mark.asyncio
async def test_newer_unregistered_model_files_once_and_never_repeats(monkeypatch):
    _make_memory_store(monkeypatch)
    created_issues: list[tuple[str, str, list[str]]] = []
    board_nodes: list[str] = []

    def _create(title: str, body: str, labels: list[str]) -> tuple[int, str]:
        created_issues.append((title, body, labels))
        return 15999, "I_node_15999"

    def _add_board(node_id: str) -> None:
        board_nodes.append(node_id)

    client = _FakeModelsClient(
        [
            SimpleNamespace(
                data=[
                    SimpleNamespace(
                        id=STRONGEST_MODEL,
                        created_at=_T0,
                        display_name="Baseline Strongest",
                    ),
                    SimpleNamespace(
                        id=CLAUDE_OPUS_MODEL,
                        created_at=_T_OLDER,
                        display_name="Older Known Opus",
                    ),
                    SimpleNamespace(
                        id="claude-older-unregistered",
                        created_at=_T_OLDER,
                        display_name="Older Unregistered",
                    ),
                    SimpleNamespace(
                        id="claude-newer-preview",
                        created_at=_T_NEWER,
                        display_name="Newer Preview Model",
                    ),
                ],
                has_more=False,
                last_id="claude-newer-preview",
            )
        ]
    )

    first = await mod.run_check_strongest_model_updates_with_session(
        object(),
        client=client,
        github_token="ghp_test_token",
        issue_creator=_create,
        project_adder=_add_board,
        issue_fetcher=lambda _tok: (True, {}, None),
        now_utc=_T_NOW,
    )

    assert first["status"] == "filed"
    assert first["terminal"] == "complete"
    assert first["baseline_model"] == STRONGEST_MODEL
    assert first["candidates"] == ["claude-newer-preview"]
    assert first["filed"] == [{"model_id": "claude-newer-preview", "issue_number": 15999}]
    assert len(created_issues) == 1
    title, body, labels = created_issues[0]
    assert "claude-newer-preview" in title
    assert "No runtime setting changed automatically." in body
    assert mod.model_watch_marker("claude-newer-preview") in body
    assert "llm-model-watch" in labels and "priority:p2" in labels
    assert board_nodes == ["I_node_15999"]

    second = await mod.run_check_strongest_model_updates_with_session(
        object(),
        client=client,
        github_token="ghp_test_token",
        issue_creator=_create,
        project_adder=_add_board,
        issue_fetcher=lambda _tok: (True, {}, None),
        now_utc=_T_NOW,
    )
    assert second["status"] == "already_filed"
    assert second["filed"] == []
    assert second["already_recorded"] == ["claude-newer-preview"]
    assert len(created_issues) == 1


@pytest.mark.asyncio
async def test_existing_closed_github_issue_prevents_refiling_when_snapshot_missing(monkeypatch):
    store = _make_memory_store(monkeypatch)
    created_calls = 0

    def _create(_t: str, _b: str, _l: list[str]) -> tuple[int, str]:
        nonlocal created_calls
        created_calls += 1
        return 16000, "I_node_16000"

    def _http_get(url, headers=None, params=None, timeout=None):
        assert params["state"] == "all"
        assert params["labels"] == mod.MODEL_WATCH_LABEL
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: [
                {
                    "number": 15111,
                    "state": "closed",
                    "title": f"{mod.MODEL_WATCH_TITLE_PREFIX} claude-newer-closed",
                    "body": f"Already evaluated\n{mod.model_watch_marker('claude-newer-closed')}",
                }
            ],
        )

    client = _FakeModelsClient(
        [
            SimpleNamespace(
                data=[
                    SimpleNamespace(id=STRONGEST_MODEL, created_at=_T0, display_name="Base"),
                    SimpleNamespace(
                        id="claude-newer-closed",
                        created_at=_T_NEWER,
                        display_name="Newer Closed",
                    ),
                ],
                has_more=False,
                last_id="claude-newer-closed",
            )
        ]
    )

    monkeypatch.setattr(mod.httpx, "get", _http_get)
    result = await mod.run_check_strongest_model_updates_with_session(
        object(),
        client=client,
        github_token="ghp_test_token",
        issue_creator=_create,
        now_utc=_T_NOW,
    )
    assert result["status"] == "already_filed"
    assert result["filed"] == []
    assert result["backfilled"] == [{"model_id": "claude-newer-closed", "issue_number": 15111}]
    assert created_calls == 0
    assert (
        store[mod.MODEL_WATCH_SNAPSHOT_IDENTITY].payload["models"]["claude-newer-closed"]["issue_number"]
        == 15111
    )


@pytest.mark.asyncio
async def test_up_to_date_paginated_and_fail_closed_paths(monkeypatch):
    _make_memory_store(monkeypatch)

    paginated_client = _FakeModelsClient(
        [
            SimpleNamespace(
                data=[
                    SimpleNamespace(id=STRONGEST_MODEL, created_at=_T0, display_name="Base"),
                ],
                has_more=True,
                last_id=STRONGEST_MODEL,
            ),
            SimpleNamespace(
                data=[
                    SimpleNamespace(id=CLAUDE_SONNET_MODEL, created_at=_T_OLDER, display_name="Sonnet"),
                ],
                has_more=False,
                last_id=CLAUDE_SONNET_MODEL,
            ),
        ]
    )
    up_to_date = await mod.run_check_strongest_model_updates_with_session(
        object(), client=paginated_client, now_utc=_T_NOW
    )
    assert up_to_date["status"] == "up_to_date"
    assert up_to_date["terminal"] == "complete"
    assert up_to_date["checked_models"] == 2
    assert len(paginated_client.calls) == 2
    assert paginated_client.calls[1]["after_id"] == STRONGEST_MODEL

    missing_baseline = _FakeModelsClient(
        [
            SimpleNamespace(
                data=[SimpleNamespace(id="claude-unknown-only", created_at=_T_NEWER, display_name="X")],
                has_more=False,
                last_id="claude-unknown-only",
            )
        ]
    )
    no_base = await mod.run_check_strongest_model_updates_with_session(
        object(), client=missing_baseline, now_utc=_T_NOW
    )
    assert no_base["status"] == "baseline_not_found"
    assert no_base["terminal"] == "failed"

    monkeypatch.delenv("ANTHROPIC_API_KEY_SCOUT", raising=False)
    no_key = await mod.run_check_strongest_model_updates_with_session(object(), now_utc=_T_NOW)
    assert no_key["status"] == "skipped_no_anthropic_key"


@pytest.mark.asyncio
async def test_fail_closed_when_dedup_sources_unreadable(monkeypatch):
    client = _FakeModelsClient(
        [
            SimpleNamespace(
                data=[
                    SimpleNamespace(id=STRONGEST_MODEL, created_at=_T0, display_name="Base"),
                    SimpleNamespace(id="claude-newer-unseen", created_at=_T_NEWER, display_name="N"),
                ],
                has_more=False,
                last_id="claude-newer-unseen",
            )
        ]
    )
    created_calls = 0

    def _create(_t: str, _b: str, _l: list[str]) -> tuple[int, str]:
        nonlocal created_calls
        created_calls += 1
        return 16001, "I_node_16001"

    async def _broken_read(*_args, **_kwargs):
        return EnvelopeRead(status=UNAVAILABLE, tier="durable", error="db down")

    monkeypatch.setattr(mod, "read_snapshot", _broken_read)
    bad_db = await mod.run_check_strongest_model_updates_with_session(
        object(), client=client, github_token="ghp_test", issue_creator=_create, now_utc=_T_NOW
    )
    assert bad_db["status"] == "dedup_unavailable"
    assert created_calls == 0

    _make_memory_store(monkeypatch)
    bad_gh = await mod.run_check_strongest_model_updates_with_session(
        object(),
        client=client,
        github_token="ghp_test",
        issue_creator=_create,
        issue_fetcher=lambda _tok: (False, {}, "503 Service Unavailable"),
        now_utc=_T_NOW,
    )
    assert bad_gh["status"] == "dedup_unknown_no_op"
    assert created_calls == 0


def test_weekly_background_celery_beat_and_routing_wiring():
    from app.tasks import _HEAVY_KEEP_ON_BACKGROUND, celery_app

    entry = celery_app.conf.beat_schedule["check-strongest-model-updates-weekly"]
    assert entry["task"] == "app.tasks.check_strongest_model_updates"
    assert entry["options"]["queue"] == "background"
    assert entry["schedule"].day_of_week == {1}
    assert entry["task"] in _HEAVY_KEEP_ON_BACKGROUND
    assert entry["task"] in celery_app.tasks
