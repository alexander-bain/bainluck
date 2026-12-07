"""Tests for Decision 687: A — isolated card-writer safety-stop daily budget pool (Call 193)."""

from __future__ import annotations

from datetime import date
import json
from types import SimpleNamespace

import pytest

from app.services import llm_request
from app.services.llm_models import STRONGEST_MODEL
from app.services.llm_request import (
    CARD_WRITER_BUDGET_ENV,
    CARD_WRITER_BUDGET_TASKS,
    DEFAULT_CARD_WRITER_DAILY_BUDGET_USD,
    LLMBudgetExceeded,
    LLMBudgetUnavailable,
    MemoryBudgetLedger,
    RedisBudgetLedger,
    budget_pool_for_task,
    card_writer_daily_budget_micros,
    complete_chat_detailed,
    set_ledger,
)


@pytest.fixture(autouse=True)
def _clean_budget_env(monkeypatch):
    monkeypatch.delenv(llm_request.DAILY_BUDGET_ENV, raising=False)
    monkeypatch.delenv(CARD_WRITER_BUDGET_ENV, raising=False)
    monkeypatch.setattr(llm_request, "_slots", None)
    ledger = MemoryBudgetLedger()
    set_ledger(ledger)
    yield ledger
    set_ledger(None)


class _FakeOpenAIClient:
    def __init__(self, content: str = "sports"):
        self.calls: list[dict] = []
        outer = self

        class _Completions:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                return SimpleNamespace(
                    usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                )

        self.chat = SimpleNamespace(completions=_Completions())


class _FakeAnthropicWriterClient:
    def __init__(self):
        self.requests: list[dict] = []
        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.requests.append(kwargs)
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[SimpleNamespace(type="text", text=json.dumps({"duplicate_pairs": []}))],
                    usage=SimpleNamespace(input_tokens=400, output_tokens=30),
                )

        self.messages = _Messages()


def test_card_writer_budget_pool_routing_and_defaults_687a():
    assert CARD_WRITER_BUDGET_TASKS == frozenset(
        {"guess_daily_writer", "guess_daily_second_look", "guess_rodeo_writer"}
    )
    for task in CARD_WRITER_BUDGET_TASKS:
        assert budget_pool_for_task(task) == "card_writers"
    for shared_task in ("classify", "hooks", "cu_v2", "fun_scout_sets", "fun_scout_tag"):
        assert budget_pool_for_task(shared_task) == "shared"
    assert DEFAULT_CARD_WRITER_DAILY_BUDGET_USD == 25.0
    assert card_writer_daily_budget_micros() == 25_000_000


def test_exhausting_shared_budget_does_not_block_card_writers_687a(_clean_budget_env, monkeypatch):
    ledger = _clean_budget_env
    day = date(2025, 6, 15)
    monkeypatch.setenv(llm_request.DAILY_BUDGET_ENV, "0")
    shared_client = _FakeOpenAIClient()
    with pytest.raises(LLMBudgetExceeded, match="shared daily budget exhausted"):
        complete_chat_detailed(
            "classify",
            shared_client,
            messages=[{"role": "user", "content": "Chiefs at Bills"}],
            max_output_tokens=50,
            temperature=0.0,
            today=day,
        )
    assert shared_client.calls == []

    writer_client = _FakeAnthropicWriterClient()
    res = complete_chat_detailed(
        "guess_daily_writer",
        writer_client,
        messages=[
            {"role": "system", "content": "duplicate_pairs"},
            {"role": "user", "content": "pool"},
        ],
        max_output_tokens=100,
        temperature=0.4,
        today=day,
    )
    assert res.model == STRONGEST_MODEL
    assert res.cost_usd is not None and res.cost_usd > 0
    assert ledger.totals == {}
    assert ledger.card_writer_totals[day.isoformat()] > 0
    assert ledger.pool_totals[("card_writers", day.isoformat())] == ledger.card_writer_totals[day.isoformat()]


def test_card_writer_safety_stop_isolates_from_shared_tasks_and_validates_env_687a(
    _clean_budget_env, monkeypatch
):
    day = date(2025, 6, 15)
    monkeypatch.setenv(CARD_WRITER_BUDGET_ENV, "0")
    writer_client = _FakeAnthropicWriterClient()
    with pytest.raises(LLMBudgetExceeded, match="card-writers daily budget exhausted"):
        complete_chat_detailed(
            "guess_daily_writer",
            writer_client,
            messages=[{"role": "user", "content": "pool"}],
            max_output_tokens=100,
            temperature=0.4,
            today=day,
        )
    assert writer_client.requests == []

    shared_client = _FakeOpenAIClient()
    res = complete_chat_detailed(
        "hooks",
        shared_client,
        messages=[{"role": "user", "content": "title"}],
        max_output_tokens=40,
        temperature=0.0,
        today=day,
    )
    assert res.response.choices[0].message.content == "sports"

    monkeypatch.setenv(CARD_WRITER_BUDGET_ENV, "not-a-number")
    with pytest.raises(LLMBudgetUnavailable, match=CARD_WRITER_BUDGET_ENV):
        card_writer_daily_budget_micros()


def test_redis_budget_ledger_partitions_card_writers_key_687a(tmp_path, monkeypatch):
    day = "2025-06-15"
    assert RedisBudgetLedger._day_key(day, "hooks") == f"bainluck:llm_budget:{day}"
    assert RedisBudgetLedger._day_key(day, "guess_daily_writer") == f"bainluck:llm_budget:card_writers:{day}"
    assert RedisBudgetLedger._day_key(day, "guess_daily_second_look") == f"bainluck:llm_budget:card_writers:{day}"
    assert RedisBudgetLedger._day_key(day, "guess_rodeo_writer") == f"bainluck:llm_budget:card_writers:{day}"

    redislite = pytest.importorskip("redislite")
    server = redislite.Redis(str(tmp_path / "card_writer_ledger.rdb"))
    try:
        led = RedisBudgetLedger()
        monkeypatch.setattr(led, "_client", lambda: server)
        assert led.reserve(day, "hooks", 900, 1000) is True
        assert led.reserve(day, "guess_daily_writer", 2000, 5000) is True
        assert int(server.get(f"bainluck:llm_budget:{day}")) == 900
        assert int(server.get(f"bainluck:llm_budget:card_writers:{day}")) == 2000
    finally:
        server.shutdown()
