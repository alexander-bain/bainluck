"""Tests for Decision 687: A (isolated card-writer daily safety-stop budget) and #14971 multi-level non-serving pass."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services import llm_request
from app.services.llm_models import (
    CLAUDE_OPUS_MODEL,
    CLAUDE_SONNET_MODEL,
    STRONGEST_MODEL,
    UnsupportedModelError,
    chat_request_kwargs,
    cost_upper_bound_usd,
)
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
from app.tasks import guess_daily as guess_daily_task
from app.utils.guess_daily_writer import SECOND_LOOK_EFFORT
from tests.test_guess_daily_writer_14482 import _detail_for, _plan_from_cards, _sample_written_cards
from tests.test_guess_daily_writer_683a import _past_details, _past_now


@pytest.fixture(autouse=True)
def _clean_budget_env(monkeypatch):
    monkeypatch.delenv(llm_request.DAILY_BUDGET_ENV, raising=False)
    monkeypatch.delenv(CARD_WRITER_BUDGET_ENV, raising=False)
    monkeypatch.setattr(llm_request, "_slots", None)
    ledger = MemoryBudgetLedger()
    set_ledger(ledger)
    return ledger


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


class _FakeAnthropicStream:
    def __init__(self, msg):
        self._msg = msg

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get_final_message(self):
        return self._msg


class _FakeAnthropicWriterAndJudgeClient:
    """Fake streaming Anthropic client recording payloads and answering writer + second look."""

    def __init__(self, cards_by_step: dict[str, list[dict]]):
        self.cards_by_step = cards_by_step
        self.requests: list[dict] = []
        outer = self

        class _Messages:
            def stream(self, **kwargs):
                outer.requests.append(kwargs)
                sys_text = str(kwargs.get("system") or "")
                user_text = str((kwargs.get("messages") or [{}])[0].get("content") or "")
                if "duplicate_pairs" in sys_text:
                    payload = json.dumps({"duplicate_pairs": []})
                    in_tok, out_tok = 400, 30
                elif "verdicts" in sys_text:
                    parsed = json.loads(user_text)
                    cards = parsed.get("cards") or []
                    payload = json.dumps(
                        {
                            "verdicts": [
                                {
                                    "idx": c["idx"],
                                    "ok": True,
                                    "context_leans": False,
                                    "casual_fan_knows": True,
                                    "roast_specific": True,
                                    "reason": "ok",
                                }
                                for c in cards
                            ]
                        }
                    )
                    in_tok, out_tok = 800, 120
                else:
                    user_payload = json.loads(user_text or "{}")
                    if user_payload.get("stage") == "choose":
                        all_cards = [
                            c
                            for s in ("easy", "medium", "hard")
                            for c in (outer.cards_by_step.get(s) or ())
                        ]
                        payload = json.dumps(
                            {
                                "plan": _plan_from_cards(
                                    all_cards, user_payload.get("candidates") or ()
                                )
                            }
                        )
                    else:
                        step = "easy"
                        for s in ("medium", "hard", "easy"):
                            if f'"step":"{s}"' in user_text or f'"step": "{s}"' in user_text:
                                step = s
                                break
                        payload = json.dumps({"cards": outer.cards_by_step[step]})
                    in_tok, out_tok = 2500, 900
                msg = SimpleNamespace(
                    content=[SimpleNamespace(type="text", text=payload)],
                    stop_reason="end_turn",
                    usage=SimpleNamespace(input_tokens=in_tok, output_tokens=out_tok),
                )
                return _FakeAnthropicStream(msg)

            def create(self, **kwargs):
                return self.stream(**kwargs).get_final_message()

        self.messages = _Messages()


def _install_fake_pool_and_staging(monkeypatch, *, target_day: date):
    details = _past_details(900000)
    now = _past_now()
    stamp = (now - timedelta(hours=1)).isoformat()
    sample_cards = _sample_written_cards()
    cards_by_step = {
        "easy": sample_cards[:7],
        "medium": sample_cards[7:14],
        "hard": sample_cards[14:21],
    }
    # Add extra candidate details referenced by _sample_written_cards if any before building pool
    for cards in cards_by_step.values():
        for card in cards:
            src = card.get("source")
            if isinstance(src, dict) and src["market_id"] not in details:
                mid = src["market_id"]
                details[mid] = _detail_for(
                    mid,
                    [(src["outcome_name"], 0.65), ("Other", 0.35)],
                    stamp=stamp,
                    name=card["prompt"],
                )
            for opt in card.get("options") or ():
                mid = opt.get("market_id")
                if mid and mid not in details:
                    details[mid] = _detail_for(
                        mid,
                        [(opt["outcome_name"], 0.4), ("Other", 0.6)],
                        stamp=stamp,
                        name=f"{opt['label']} candidate",
                    )

    candidates = [
        {
            "id": mid,
            "t": (
                "Sports"
                if idx % 3 == 0
                else ("Stars" if idx % 3 == 1 else "Odd stuff")
            ),
            "n": details[mid]["name"],
            "o": [
                [o["name"], o.get("rendered_percent", round(o["probability"] * 100))]
                for o in details[mid]["outcomes"]
            ],
            "end": (details[mid].get("resolution_date") or "")[:10],
        }
        for idx, mid in enumerate(sorted(details))
    ]

    counts = {"load_calls": 0, "stage_draft_calls": 0, "stage_failure_calls": 0}

    @asynccontextmanager
    async def fake_session():
        yield object()

    async def fake_played_fps(db, day):
        return set()

    async def fake_load_candidates(db, *, reference_time, target_day, played_fps):
        counts["load_calls"] += 1
        return list(candidates), dict(details)

    async def fake_stage_draft(*args, **kwargs):
        counts["stage_draft_calls"] += 1

    async def fake_stage_failure(*args, **kwargs):
        counts["stage_failure_calls"] += 1

    monkeypatch.setattr(guess_daily_task, "get_task_session", fake_session)
    monkeypatch.setattr(guess_daily_task, "collect_all_played_fingerprints", fake_played_fps)
    monkeypatch.setattr(guess_daily_task, "load_candidate_markets_for_writer", fake_load_candidates)
    monkeypatch.setattr(guess_daily_task, "stage_written_daily_draft", fake_stage_draft)
    monkeypatch.setattr(guess_daily_task, "stage_written_daily_failure", fake_stage_failure)
    return cards_by_step, counts


# --------------------------------------------------------------------------
# Decision 687: A — isolated card-writer safety-stop daily budget
# --------------------------------------------------------------------------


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

    writer_client = _FakeAnthropicWriterAndJudgeClient({})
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
    writer_client = _FakeAnthropicWriterAndJudgeClient({})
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


# --------------------------------------------------------------------------
# #14971 — (model, effort) overrides, non-serving mode, and multi-level pass
# --------------------------------------------------------------------------


def test_chat_request_kwargs_and_complete_chat_support_model_and_effort_overrides_14971(_clean_budget_env):
    day = date(2025, 6, 15)
    req_high = chat_request_kwargs(
        "guess_daily_writer",
        max_output_tokens=2000,
        temperature=0.4,
        today=day,
        model_override=STRONGEST_MODEL,
        effort_override="high",
    )
    assert req_high["model"] == STRONGEST_MODEL
    assert req_high["output_config"] == {"effort": "high"}

    req_opus = chat_request_kwargs(
        "guess_daily_writer",
        max_output_tokens=2000,
        temperature=0.4,
        today=day,
        model_override=CLAUDE_OPUS_MODEL,
        effort_override=None,
    )
    assert req_opus["model"] == CLAUDE_OPUS_MODEL
    assert "output_config" not in req_opus

    with pytest.raises(UnsupportedModelError):
        chat_request_kwargs(
            "guess_daily_writer",
            max_output_tokens=2000,
            temperature=0.4,
            today=day,
            model_override="claude-unrecorded-smallest",
        )
    with pytest.raises(UnsupportedModelError):
        chat_request_kwargs(
            "guess_daily_writer",
            max_output_tokens=2000,
            temperature=0.4,
            today=day,
            model_override=STRONGEST_MODEL,
            effort_override="ultra",
        )

    client = _FakeAnthropicWriterAndJudgeClient({})
    messages = [{"role": "system", "content": "duplicate_pairs"}, {"role": "user", "content": "hi"}]
    upper = cost_upper_bound_usd(CLAUDE_SONNET_MODEL, messages, 200)
    assert upper < cost_upper_bound_usd(STRONGEST_MODEL, messages, 200)
    res = complete_chat_detailed(
        "guess_daily_writer",
        client,
        messages=messages,
        max_output_tokens=200,
        temperature=0.4,
        today=day,
        model_override=CLAUDE_SONNET_MODEL,
        effort_override=None,
    )
    assert res.model == CLAUDE_SONNET_MODEL
    assert client.requests[-1]["model"] == CLAUDE_SONNET_MODEL
    assert "output_config" not in client.requests[-1]


async def test_run_write_guess_daily_cards_stage_false_and_override_skips_all_db_writes_14971(monkeypatch):
    now = _past_now()
    day = date(2025, 6, 15)
    cards_by_step, counts = _install_fake_pool_and_staging(monkeypatch, target_day=day)
    writer_client = _FakeAnthropicWriterAndJudgeClient(cards_by_step)
    judge_client = _FakeAnthropicWriterAndJudgeClient(cards_by_step)

    out = await guess_daily_task.run_write_guess_daily_cards(
        now_utc=now,
        target_day=day,
        client=writer_client,
        second_look_client=judge_client,
        model_override=STRONGEST_MODEL,
        effort_override="high",
        stage=False,
    )
    assert out["terminal"] == "complete"
    assert out["reason"] == "not_staged"
    assert out["staged"] is False
    assert out["writer_model"] == STRONGEST_MODEL
    assert out["writer_effort"] == "high"
    assert out["cards_written"] == 15
    assert out["day_entry"] is not None
    assert counts["load_calls"] == 1
    assert counts["stage_draft_calls"] == 0
    assert counts["stage_failure_calls"] == 0
    assert all(req["model"] == STRONGEST_MODEL and req["output_config"] == {"effort": "high"} for req in writer_client.requests)
    assert all(req["model"] == STRONGEST_MODEL and req["output_config"] == {"effort": SECOND_LOOK_EFFORT} for req in judge_client.requests)

    # Non-serving failure path skips stage_written_daily_failure too
    fail_out = await guess_daily_task.run_write_guess_daily_cards(
        now_utc=now,
        target_day=day,
        client=None,
        model_override=CLAUDE_OPUS_MODEL,
        effort_override=None,
        stage=False,
    )
    assert fail_out["terminal"] in ("failed", "complete")
    assert counts["stage_draft_calls"] == 0
    assert counts["stage_failure_calls"] == 0


async def test_run_write_guess_daily_levels_runs_shared_pool_and_refuses_unrecorded_model_14971(monkeypatch):
    now = _past_now()
    day = date(2025, 6, 15)
    cards_by_step, counts = _install_fake_pool_and_staging(monkeypatch, target_day=day)
    writer_client = _FakeAnthropicWriterAndJudgeClient(cards_by_step)
    judge_client = _FakeAnthropicWriterAndJudgeClient(cards_by_step)

    # An unrecorded smallest model refuses upfront before loading candidates or sending any request.
    with pytest.raises(UnsupportedModelError):
        await guess_daily_task.run_write_guess_daily_levels(
            [
                (STRONGEST_MODEL, "max"),
                (CLAUDE_OPUS_MODEL, None),
                ("claude-unrecorded-smallest", None),
            ],
            now_utc=now,
            target_day=day,
            client=writer_client,
            second_look_client=judge_client,
        )
    assert counts["load_calls"] == 0
    assert writer_client.requests == []

    levels = [
        (STRONGEST_MODEL, "max"),
        (STRONGEST_MODEL, "high"),
        (CLAUDE_OPUS_MODEL, None),
        (CLAUDE_SONNET_MODEL, None),
    ]
    scored_levels: list[str] = []

    def _fake_scorer(*, day_entry, level, **kwargs):
        scored_levels.append(level.label)
        return {"clean_cards": 15, "out_of": 15, "level": level.label}

    sweep = await guess_daily_task.run_write_guess_daily_levels(
        levels,
        now_utc=now,
        target_day=day,
        client=writer_client,
        second_look_client=judge_client,
        scorer=_fake_scorer,
    )
    assert sweep["staged"] is False
    assert counts["load_calls"] == 1
    assert counts["stage_draft_calls"] == 0
    assert counts["stage_failure_calls"] == 0
    assert len(sweep["rows"]) == 4
    expected = [
        (STRONGEST_MODEL, "max"),
        (STRONGEST_MODEL, "high"),
        (CLAUDE_OPUS_MODEL, None),
        (CLAUDE_SONNET_MODEL, None),
    ]
    for row, (exp_model, exp_effort) in zip(sweep["rows"], expected):
        assert row["model"] == exp_model
        assert row["effort"] == exp_effort
        assert row["terminal"] == "complete"
        assert row["staged"] is False
        assert row["cards_written"] == 15
        assert row["day_entry"] is not None
        assert row["writer_cost_usd"] is not None and row["writer_cost_usd"] > 0
        assert row["estimated_cost_usd"] is not None and row["estimated_cost_usd"] > 0
        assert isinstance(row["elapsed_seconds"], float)
        assert row["score"]["clean_cards"] == 15
    assert len(scored_levels) == 4
    # Cost monotonically decreases down the model ladder for identical token counts
    assert sweep["rows"][0]["writer_cost_usd"] > sweep["rows"][2]["writer_cost_usd"] > sweep["rows"][3]["writer_cost_usd"]


async def test_levels_sweep_persists_all_four_sets_in_unserved_row_and_serves_only_first_level_687a(
    caplog, monkeypatch
):
    from contextlib import asynccontextmanager

    import anthropic
    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker

    from app.models.models import (
        Base,
        DurableStateSnapshot,
        FuturesMarket,
        FuturesOutcome,
        GuessDailyEdition,
        GuessGroupEntry,
    )
    from app.utils.guess_daily import (
        get_or_freeze_daily_edition,
        load_guess_daily_levels_snapshot,
    )
    from app.utils.guess_daily_writer import (
        DEFAULT_WRITER_COMPARISON_LEVELS,
        _anthropic_http_lib,
    )
    from tests.test_guess_daily_writer_14482 import _SyncAsyncSession
    from tests.test_guess_daily_writer_683a import _anthropic_sse_bytes

    @compiles(JSONB, "sqlite")
    def _compile_jsonb_sqlite(_type, _compiler, **_kw):
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _compile_array_sqlite(_type, _compiler, **_kw):
        return "TEXT"

    now = _past_now()
    target_day = now.date() + timedelta(days=1)
    future_res = now + timedelta(days=90)
    stamp = (now - timedelta(hours=1)).isoformat()

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            GuessDailyEdition.__table__,
            DurableStateSnapshot.__table__,
            GuessGroupEntry.__table__,
        ],
    )
    sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(sess)

    sample_cards = _sample_written_cards()
    details = _past_details(900000)
    for card in sample_cards:
        src = card.get("source")
        if isinstance(src, dict) and src["market_id"] not in details:
            mid = src["market_id"]
            details[mid] = _detail_for(
                mid,
                [(src["outcome_name"], 0.65), ("Other", 0.35)],
                stamp=stamp,
                name=card["prompt"],
                resolution_date=future_res.isoformat(),
            )
        for opt in card.get("options") or ():
            mid = opt.get("market_id")
            if mid and mid not in details:
                details[mid] = _detail_for(
                    mid,
                    [(opt["outcome_name"], 0.4), ("Other", 0.6)],
                    stamp=stamp,
                    name=f"{opt['label']} candidate",
                    resolution_date=future_res.isoformat(),
                )

    for idx, mid in enumerate(sorted(details)):
        det = details[mid]
        topic = "basketball_nba" if idx % 3 == 0 else ("oscars" if idx % 3 == 1 else "weather")
        cat = "championship" if idx % 3 == 0 else ("entertainment" if idx % 3 == 1 else "weather")
        sess.add(
            FuturesMarket(
                id=mid,
                external_id=f"real-sess-{mid}",
                name=det["name"],
                source="kalshi",
                status="open",
                category=cat,
                llm_sport_category=topic,
                market_type="binary",
                volume_24h=5000.0 - idx,
                resolution_date=future_res,
            )
        )
        for o_idx, out in enumerate(det["outcomes"]):
            sess.add(
                FuturesOutcome(
                    market_id=mid,
                    external_id=f"real-out-{mid}-{o_idx}",
                    name=out["name"],
                    current_probability=out["probability"],
                    last_updated=now,
                )
            )
    sess.commit()

    async def _fake_load_site_details(_db, mids):
        return {mid: details[mid] for mid in mids if mid in details}

    @asynccontextmanager
    async def _real_async_session():
        yield async_db

    monkeypatch.setattr("app.utils.guess_daily.load_site_market_details", _fake_load_site_details)
    monkeypatch.setattr(guess_daily_task, "get_task_session", _real_async_session)

    # Tag each level's returned `short` subtly (keeping prompt grounding intact) so we can prove ONLY level 1 is served.
    def _tag_card(card: dict, tag: str) -> dict:
        cloned = json.loads(json.dumps(card))
        if cloned["kind"] == "side":
            cloned["short"] = f"{cloned['short']} [{tag}]"[:60]
        return cloned

    tag_by_model_effort = {
        (STRONGEST_MODEL, "max"): "L1-max",
        (STRONGEST_MODEL, "high"): "L2-high",
        (CLAUDE_OPUS_MODEL, None): "L3-opus",
        (CLAUDE_SONNET_MODEL, None): "L4-sonnet",
    }

    def _transport(request):
        body = json.loads(request.content.decode("utf-8"))
        sys_txt = str(body.get("system") or "")
        user_payload = json.loads(body["messages"][-1]["content"])
        if "duplicate_pairs" in sys_txt:
            reply = json.dumps({"duplicate_pairs": []})
        elif "verdicts" in sys_txt:
            verdicts = [
                {
                    "idx": i,
                    "ok": True,
                    "context_leans": False,
                    "casual_fan_knows": True,
                    "roast_specific": True,
                    "reason": "ok",
                }
                for i in range(len(user_payload.get("cards") or []))
            ]
            reply = json.dumps({"verdicts": verdicts})
        elif user_payload.get("stage") == "choose":
            reply = json.dumps(
                {
                    "plan": _plan_from_cards(
                        sample_cards, user_payload.get("candidates") or ()
                    )
                }
            )
        else:
            step = user_payload.get("step")
            effort = (body.get("output_config") or {}).get("effort")
            tag = tag_by_model_effort[(body["model"], effort)]
            raw_batch = (
                sample_cards[:7]
                if step == "easy"
                else (sample_cards[7:14] if step == "medium" else sample_cards[14:21])
            )
            reply = json.dumps({"cards": [_tag_card(c, tag) for c in raw_batch]})
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=_anthropic_sse_bytes(reply),
        )

    http_lib = _anthropic_http_lib()
    sdk_client = anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_transport)),
        max_retries=0,
    )

    with caplog.at_level("INFO"):
        out = await guess_daily_task.run_write_guess_daily_cards(
            now_utc=now,
            target_day=target_day,
            client=sdk_client,
            second_look_client=sdk_client,
            levels=DEFAULT_WRITER_COMPARISON_LEVELS,
            stage=True,
        )

    assert out["terminal"] == "complete"
    assert out["staged"] is True
    assert out["levels_persisted"] is True
    assert len(out["rows"]) == 4

    # 1. Pool loaded ONCE across all 4 levels
    pool_logs = [r.getMessage() for r in caplog.records if "guess_daily_writer_pool" in r.getMessage()]
    assert len(pool_logs) == 1

    # 2. Every level's card lines and token/cost/seconds lines include `set=`
    expected_set_names = [lvl.label for lvl in DEFAULT_WRITER_COMPARISON_LEVELS]
    card_logs = [r.getMessage() for r in caplog.records if "guess_daily_writer_card" in r.getMessage()]
    token_logs = [r.getMessage() for r in caplog.records if "guess_daily_writer_tokens" in r.getMessage()]
    level_logs = [r.getMessage() for r in caplog.records if "guess_daily_levels_set" in r.getMessage()]
    for sname in expected_set_names:
        assert any(f"set={sname} " in msg for msg in card_logs)
        assert any(f"set={sname} " in msg and "elapsed_seconds=" in msg for msg in token_logs)
        assert any(f"set={sname} " in msg and "cost_usd=" in msg and "seconds=" in msg for msg in level_logs)

    # 3. Unserved durable row holds all 4 levels' full sets & metrics
    snap_payload = await load_guess_daily_levels_snapshot(async_db, target_day=target_day)
    assert snap_payload is not None
    assert snap_payload["served_level"] == expected_set_names[0]
    assert [r["set_name"] for r in snap_payload["rows"]] == expected_set_names
    assert all(r["day_entry"] is not None and r["cards_written"] == 15 for r in snap_payload["rows"])

    # 4. GuessDailyEdition holds ONLY level 1's draft and freezes ONLY level 1 on read
    staged_row = sess.query(GuessDailyEdition).filter(GuessDailyEdition.day_pt == target_day).one()
    first_shorts = [c["short"] for c in staged_row.pack_json["draft_day_entry"]["step_cards"]["easy"]]
    assert any("[L1-max]" in s for s in first_shorts)
    assert not any(tag in s for s in first_shorts for tag in ("[L2-high]", "[L3-opus]", "[L4-sonnet]"))

    morning_now = now + timedelta(days=1, hours=6)
    frozen = await get_or_freeze_daily_edition(
        async_db,
        target_day,
        now_utc=morning_now,
        schedule={"days": {}},
        market_details=details,
    )
    assert frozen.pack_json.get("status") != "draft"
    assert len(frozen.pack_json["cards"]) == 15
    assert any("[L1-max]" in c["short"] for c in frozen.pack_json["cards"])
    assert not any(tag in c["short"] for c in frozen.pack_json["cards"] for tag in ("[L2-high]", "[L3-opus]", "[L4-sonnet]"))

    # Verify the Postgres ON CONFLICT statement used in prod compiles against postgresql dialect.
    from sqlalchemy.dialects import postgresql

    dialect = postgresql.dialect()
    stmt = postgresql.insert(DurableStateSnapshot).values(
        identity=f"guess_daily_levels:{target_day.isoformat()}",
        schema_version="guess_daily_levels.v1",
        generation=1,
        generated_at=now,
        payload={"ok": True},
        checksum="abc",
        complete=True,
        source="test",
    ).on_conflict_do_update(index_elements=["identity"], set_={"generation": 1})
    assert "ON CONFLICT (identity) DO UPDATE" in str(stmt.compile(dialect=dialect))

    # Unserved durable row survives morning freeze untouched
    after_freeze = await load_guess_daily_levels_snapshot(async_db, target_day=target_day)
    assert after_freeze is not None and len(after_freeze["rows"]) == 4

    # 5. If level 1 fails, level 2 is kept in durable row/logs and NEVER staged to GuessDailyEdition
    sess.query(GuessDailyEdition).delete()
    sess.commit()
    target_day_fail = target_day + timedelta(days=1)

    def _transport_l1_fails(request):
        body = json.loads(request.content.decode("utf-8"))
        sys_txt = str(body.get("system") or "")
        is_judge = "duplicate_pairs" in sys_txt or "verdicts" in sys_txt
        if (not is_judge) and body["model"] == STRONGEST_MODEL and (body.get("output_config") or {}).get("effort") == "max":
            return http_lib.Response(200, headers={"content-type": "text/event-stream; charset=utf-8"}, content=_anthropic_sse_bytes('{"cards":[]}'))
        return _transport(request)

    fail_client = anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_transport_l1_fails)),
        max_retries=0,
    )
    fail_out = await guess_daily_task.run_write_guess_daily_cards(
        now_utc=now,
        target_day=target_day_fail,
        client=fail_client,
        second_look_client=fail_client,
        levels=[(STRONGEST_MODEL, "max"), (STRONGEST_MODEL, "high")],
        stage=True,
    )
    assert fail_out["terminal"] == "failed"
    assert fail_out["staged"] is False
    fail_edition = sess.query(GuessDailyEdition).filter(GuessDailyEdition.day_pt == target_day_fail).one()
    assert fail_edition.pack_json["draft_day_entry"] is None
    fail_snap = await load_guess_daily_levels_snapshot(async_db, target_day=target_day_fail)
    assert fail_snap is not None and fail_snap["rows"][0]["day_entry"] is None and fail_snap["rows"][1]["day_entry"] is not None
