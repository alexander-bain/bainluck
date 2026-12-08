"""Tests for Call 187 — two-stage Daily writer (`choose` 64k + planned-only `write` + `second_look` high + call logs)."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import anthropic
import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.models import (
    Base,
    FuturesMarket,
    FuturesOutcome,
    GuessDailyEdition,
    GuessGroupEntry,
)
from app.services.llm_models import STRONGEST_MODEL
from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.tasks import guess_daily as guess_tasks
from app.utils.guess_daily import get_or_freeze_daily_edition
from app.utils.guess_daily_writer import (
    CHOOSE_MAX_OUTPUT_TOKENS,
    MAX_WRITER_COST_USD_PER_NIGHT,
    SECOND_LOOK_EFFORT,
    WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS,
    _anthropic_http_lib,
    write_guess_daily_day,
)
from tests.test_guess_daily_writer_14482 import (
    _SyncAsyncSession,
    _detail_for,
    _market_details_for_sample,
    _plan_from_cards,
    _sample_written_cards,
)
from tests.test_guess_daily_writer_683a import _anthropic_sse_bytes, _past_now


@pytest.fixture(autouse=True)
def _clean_ledger():
    set_ledger(MemoryBudgetLedger())
    yield
    set_ledger(None)


def _anthropic_thinking_cutoff_sse(thinking_text: str = "thinking...") -> bytes:
    """Build SSE stream ending with stop_reason='max_tokens' and only a thinking block."""
    msg_start = json.dumps(
        {
            "type": "message_start",
            "message": {
                "id": "msg_cut",
                "type": "message",
                "role": "assistant",
                "content": [],
                "model": STRONGEST_MODEL,
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 2500, "output_tokens": 0},
            },
        }
    )
    blk_start = json.dumps({"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}})
    blk_delta = json.dumps({"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": thinking_text}})
    blk_stop = json.dumps({"type": "content_block_stop", "index": 0})
    msg_delta = json.dumps({"type": "message_delta", "delta": {"stop_reason": "max_tokens", "stop_sequence": None}, "usage": {"output_tokens": 64_000}})
    msg_stop = json.dumps({"type": "message_stop"})
    events = [
        f"event: message_start\ndata: {msg_start}\n\n",
        f"event: content_block_start\ndata: {blk_start}\n\n",
        f"event: content_block_delta\ndata: {blk_delta}\n\n",
        f"event: content_block_stop\ndata: {blk_stop}\n\n",
        f"event: message_delta\ndata: {msg_delta}\n\n",
        f"event: message_stop\ndata: {msg_stop}\n\n",
    ]
    return "".join(events).encode("utf-8")


async def test_two_stage_writer_end_to_end_scopes_write_to_plan_and_logs_calls_call187(
    caplog, monkeypatch
):
    assert CHOOSE_MAX_OUTPUT_TOKENS == 64_000
    assert SECOND_LOOK_EFFORT == "high"
    assert WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS >= 900.0
    assert MAX_WRITER_COST_USD_PER_NIGHT == 12.00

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
            GuessGroupEntry.__table__,
        ],
    )
    sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(sess)

    details = _market_details_for_sample(now)
    # Force all fixture end dates strictly past target_day
    for d in details.values():
        if not d.get("resolution_date"):
            d["resolution_date"] = future_res.isoformat()
    # Add 6 decoy markets in the DB pool that MUST NEVER appear in any Stage-2 write prompt
    decoy_ids = {995001, 995002, 995003, 995004, 995005, 995006}
    for d_idx, mid in enumerate(sorted(decoy_ids)):
        details[mid] = _detail_for(
            mid,
            [("Yes", 0.45), ("No", 0.55)],
            stamp=stamp,
            name=f"Will Decoy Franchise {d_idx} win title?",
            resolution_date=future_res.isoformat(),
        )

    for idx, mid in enumerate(sorted(details)):
        det = details[mid]
        topic = "basketball_nba" if idx % 3 == 0 else ("oscars" if idx % 3 == 1 else "weather")
        cat = "championship" if idx % 3 == 0 else ("entertainment" if idx % 3 == 1 else "weather")
        sess.add(
            FuturesMarket(
                id=mid,
                external_id=f"c187-{mid}",
                name=det["name"],
                source="kalshi",
                status="open",
                category=cat,
                llm_sport_category=topic,
                market_type="binary",
                volume_24h=2000.0 - idx,
                resolution_date=future_res,
            )
        )
        for o_idx, out in enumerate(det["outcomes"]):
            sess.add(
                FuturesOutcome(
                    market_id=mid,
                    external_id=f"c187-out-{mid}-{o_idx}",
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
    monkeypatch.setattr(guess_tasks, "get_task_session", _real_async_session)

    sample = _sample_written_cards()
    plan_by_step = _plan_from_cards(sample)
    expected_mids_by_step = {
        step_k: {
            mid
            for ent in plan_by_step[step_k]
            for mid in (ent.get("market_ids") or [ent.get("market_id")])
            if mid is not None
        }
        for step_k in ("easy", "medium", "hard")
    }
    recorded_http: list[dict] = []
    http_lib = _anthropic_http_lib()

    def _transport(request):
        body = json.loads(request.content.decode("utf-8"))
        sys_txt = str(body.get("system") or "")
        user_payload = json.loads(body["messages"][-1]["content"])
        recorded_http.append({"body": body, "sys": sys_txt, "user": user_payload})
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
            reply = json.dumps({"plan": plan_by_step})
        else:
            step = user_payload["step"]
            batch = sample[:5] if step == "easy" else (sample[5:10] if step == "medium" else sample[10:15])
            reply = json.dumps({"cards": batch})
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=_anthropic_sse_bytes(reply),
        )

    sdk_client = anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_transport)),
        max_retries=0,
    )

    try:
        with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
            out = await guess_tasks.run_write_guess_daily_cards(
                now_utc=now,
                target_day=target_day,
                client=sdk_client,
                second_look_client=sdk_client,
            )

        assert out["terminal"] == "complete", out
        assert out["choose_calls"] == 1
        assert out["write_calls"] == 3
        assert out["cards_written"] == 15

        choose_reqs = [r for r in recorded_http if r["user"].get("stage") == "choose"]
        write_reqs = [r for r in recorded_http if r["user"].get("stage") == "write"]
        sl_reqs = [r for r in recorded_http if "verdicts" in r["sys"] or "duplicate_pairs" in r["sys"]]

        assert len(choose_reqs) == 1
        assert choose_reqs[0]["body"]["max_tokens"] == 64_000
        assert choose_reqs[0]["body"]["output_config"] == {"effort": "high"}
        assert all((r["body"].get("output_config") or {}).get("effort") != "max" for r in [*choose_reqs, *write_reqs])
        choose_pool_ids = {int(c["id"]) for c in choose_reqs[0]["user"]["candidates"]}
        assert decoy_ids <= choose_pool_ids

        # Every write call sees ONLY its step's planned markets (ZERO decoys, ZERO other-step markets)
        assert len(write_reqs) == 3
        for wr in write_reqs:
            step_k = wr["user"]["step"]
            assert wr["body"]["max_tokens"] in (24_000, 28_000)
            sent_ids = {int(c["id"]) for c in wr["user"]["candidates"]}
            assert sent_ids == expected_mids_by_step[step_k]
            assert sent_ids.isdisjoint(decoy_ids)

        # Second look and overlap run at effort="high"
        assert len(sl_reqs) == 4
        assert all(r["body"]["output_config"] == {"effort": "high"} for r in sl_reqs)

        # Every call emits guess_daily_writer_call with output_tokens, thinking_chars, answer_chars, seconds, stop_reason
        call_logs = [rec.getMessage() for rec in caplog.records if "guess_daily_writer_call" in rec.getMessage()]
        assert len(call_logs) == 8  # 1 choose + 3 write + 3 second_look + 1 day_overlap
        for msg in call_logs:
            for field in ("stage=", "step=", "output_tokens=", "thinking_chars=", "answer_chars=", "seconds=", "stop_reason="):
                assert field in msg

        # Morning freeze turns staged draft into 15-card edition
        frozen = await get_or_freeze_daily_edition(
            async_db,
            target_day,
            now_utc=now + timedelta(days=1, hours=6),
            schedule={"days": {}},
            market_details=details,
        )
        assert len(frozen.pack_json["cards"]) == 15
    finally:
        sess.close()
        engine.dispose()


async def test_choose_cutoff_retries_once_at_high_then_ends_cleanly_call187(caplog):
    now = _past_now()
    target_day = date(2025, 6, 16)
    details = _market_details_for_sample(now)
    for d in details.values():
        if not d.get("resolution_date"):
            d["resolution_date"] = (now + timedelta(days=90)).isoformat()
    sample = _sample_written_cards()
    cands = [
        {"id": mid, "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"), "q": d["name"], "end": None, "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]]}
        for idx, (mid, d) in enumerate(sorted(details.items()))
    ]
    plan_by_step = _plan_from_cards(sample, cands)
    http_lib = _anthropic_http_lib()

    # Case 1: high cut off -> retries once at medium -> medium returns plan -> completes! Never sends max.
    choose_efforts_1: list[str] = []

    def _transport_retry_succeeds(request):
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][-1]["content"])
        if user_payload.get("stage") == "choose":
            eff = body["output_config"]["effort"]
            choose_efforts_1.append(eff)
            if eff == "high":
                return http_lib.Response(
                    200,
                    headers={"content-type": "text/event-stream; charset=utf-8"},
                    content=_anthropic_thinking_cutoff_sse("deep thinking loop..."),
                )
            return http_lib.Response(
                200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                content=_anthropic_sse_bytes(json.dumps({"plan": plan_by_step})),
            )
        step = user_payload["step"]
        batch = sample[:5] if step == "easy" else (sample[5:10] if step == "medium" else sample[10:15])
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=_anthropic_sse_bytes(json.dumps({"cards": batch})),
        )

    c1 = anthropic.Anthropic(api_key="k", http_client=http_lib.Client(transport=http_lib.MockTransport(_transport_retry_succeeds)), max_retries=0)
    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        entry1, metrics1 = await write_guess_daily_day(
            target_day=target_day,
            candidates=cands,
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=c1,
            second_look_enabled=False,
            max_cost_usd=12.0,
            today=date(2025, 6, 15),
        )
    assert entry1 is not None
    assert choose_efforts_1 == ["high", "medium"]
    assert metrics1["choose_calls"] == 2
    assert any("thinking_chars=21" in r.getMessage() and "answer_chars=0" in r.getMessage() and "stop_reason=max_tokens" in r.getMessage() for r in caplog.records)

    # Case 2: BOTH high and medium cut off -> stops cleanly after 2 choose calls and 0 write calls.
    choose_efforts_2: list[str] = []

    def _transport_both_cutoff(request):
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][-1]["content"])
        if user_payload.get("stage") == "choose":
            choose_efforts_2.append(body["output_config"]["effort"])
            return http_lib.Response(
                200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                content=_anthropic_thinking_cutoff_sse("still thinking..."),
            )
        raise AssertionError("write stage must never run if choose failed both attempts")

    c2 = anthropic.Anthropic(api_key="k", http_client=http_lib.Client(transport=http_lib.MockTransport(_transport_both_cutoff)), max_retries=0)
    entry2, metrics2 = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=c2,
        second_look_enabled=False,
        max_cost_usd=12.0,
        today=date(2025, 6, 15),
    )
    assert entry2 is None
    assert choose_efforts_2 == ["high", "medium"]
    assert metrics2["choose_calls"] == 2
    assert metrics2["write_calls"] == 0
    assert metrics2["stopped_reason"] == "cut off before any plan was written"


async def test_follow_up_choose_supplies_replacement_markets_when_step_short_call187():
    now = _past_now()
    target_day = date(2025, 6, 16)
    details = _market_details_for_sample(now)
    future_iso = (now + timedelta(days=90)).isoformat()
    stamp = (now - timedelta(hours=1)).isoformat()
    for d in details.values():
        if not d.get("resolution_date"):
            d["resolution_date"] = future_iso
    # Extra replacement market for easy step if cards[4] (market 900007) fails the door
    details[900099] = _detail_for(900099, [("Yes", 0.68), ("No", 0.32)], stamp=stamp, name="Will Miami reach the playoff bracket?", resolution_date=future_iso)

    sample = _sample_written_cards()
    bad_easy_card = dict(sample[4], prompt="Will Taylor Swift announce stadium shows?", short="Taylor stadium shows")
    replacement_card = dict(sample[4], prompt="Miami reaches the playoff bracket", short="Miami reaches playoffs", source={"market_id": 900099, "outcome_name": "Yes"})
    cands = [
        {"id": mid, "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"), "q": d["name"], "end": None, "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]]}
        for idx, (mid, d) in enumerate(sorted(details.items()))
    ]
    initial_plan = _plan_from_cards(sample, cands)
    choose_calls_seen: list[dict] = []

    def _msg_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            choose_calls_seen.append(up)
            if len(choose_calls_seen) == 1:
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[SimpleNamespace(type="text", text=json.dumps({"plan": initial_plan}))],
                    usage=SimpleNamespace(input_tokens=400, output_tokens=300),
                )
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": {"easy": [{"kind": "side", "market_id": 900099, "outcome_name": "Yes", "reason": "replacement"}]}}))],
                usage=SimpleNamespace(input_tokens=300, output_tokens=150),
            )
        step = up["step"]
        sent_ids = {int(c["id"]) for c in up["candidates"]}
        if step == "easy":
            batch = [replacement_card] if 900099 in sent_ids else [*sample[:4], bad_easy_card]
        elif step == "medium":
            batch = sample[5:10]
        else:
            batch = sample[10:15]
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=400, output_tokens=500),
        )

    entry, metrics = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_msg_create)),
        second_look_enabled=False,
        max_cost_usd=12.0,
        today=date(2025, 6, 15),
    )
    assert entry is not None
    assert len(choose_calls_seen) == 2
    assert "easy" in choose_calls_seen[1]["steps_needed"]
    assert 900007 not in {int(c["id"]) for c in choose_calls_seen[1]["candidates"]}
    assert metrics["choose_calls"] == 2
    assert metrics["cards_written"] == 15


async def test_write_stage_steps_down_to_high_on_empty_cutoff_and_keeps_high_for_later_steps_call187():
    from app.tasks import celery_app

    writer_task = celery_app.tasks["app.tasks.write_guess_daily_cards"]
    assert writer_task.soft_time_limit == 3600
    assert writer_task.time_limit == 3660

    now = _past_now()
    target_day = date(2025, 6, 17)
    details = _market_details_for_sample(now)
    sample = _sample_written_cards()
    cands = [
        {"id": mid, "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"), "q": d["name"], "end": None, "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]]}
        for idx, (mid, d) in enumerate(sorted(details.items()))
    ]
    plan = _plan_from_cards(sample, cands)
    seen_requests: list[tuple[str, str, str, int]] = []

    def _msg_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        effort = (kwargs.get("output_config") or {}).get("effort", "")
        max_tok = int(kwargs.get("max_tokens", 0))
        if up.get("stage") == "choose":
            seen_requests.append(("choose", "all", effort, max_tok))
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": plan}))],
                usage=SimpleNamespace(input_tokens=400, output_tokens=300),
            )
        step = up["step"]
        seen_requests.append(("write", step, effort, max_tok))
        if step == "easy" and effort == "high":
            return SimpleNamespace(
                stop_reason="max_tokens",
                content=[],
                usage=SimpleNamespace(input_tokens=400, output_tokens=24_000),
            )
        batch = sample[:5] if step == "easy" else (sample[5:10] if step == "medium" else sample[10:15])
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=400, output_tokens=600),
        )

    entry, metrics = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_msg_create)),
        second_look_enabled=False,
        max_cost_usd=12.0,
        today=date(2025, 6, 15),
    )
    assert entry is not None
    assert metrics["cards_written"] == 15
    assert metrics["write_calls"] == 4
    write_reqs = [(step, eff, tok) for stg, step, eff, tok in seen_requests if stg == "write"]
    assert write_reqs[:2] == [
        ("easy", "high", 24_000),
        ("easy", "medium", 24_000),
    ]
    assert set(write_reqs[2:]) == {
        ("medium", "medium", 28_000),
        ("hard", "medium", 24_000),
    }

    # If the retry at medium also cuts off with no card, end cleanly with its reason.
    def _always_empty_write(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": plan}))],
                usage=SimpleNamespace(input_tokens=300, output_tokens=200),
            )
        return SimpleNamespace(
            stop_reason="max_tokens",
            content=[],
            usage=SimpleNamespace(input_tokens=400, output_tokens=24_000),
        )

    stopped_entry, stopped_metrics = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_always_empty_write)),
        second_look_enabled=False,
        max_cost_usd=12.0,
        today=date(2025, 6, 15),
    )
    assert stopped_entry is None
    assert stopped_metrics["stopped_reason"] == "cut off before any card was written"
    assert stopped_metrics["write_calls"] == 2


async def test_post_15_card_spare_cap_and_twice_refused_market_block_call187():
    now = _past_now()
    target_day = date(2025, 6, 18)
    details = _market_details_for_sample(now)
    future_iso = (now + timedelta(days=90)).isoformat()
    stamp = (now - timedelta(hours=1)).isoformat()
    for d in details.values():
        if not d.get("resolution_date"):
            d["resolution_date"] = future_iso
    details[900091] = _detail_for(900091, [("Yes", 0.54), ("No", 0.46)], stamp=stamp, name="Will Chicago win tonight?", resolution_date=future_iso)
    details[900092] = _detail_for(900092, [("Yes", 0.48), ("No", 0.52)], stamp=stamp, name="Will Boston score first?", resolution_date=future_iso)

    sample = _sample_written_cards()
    cands = [
        {"id": mid, "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"), "q": d["name"], "end": None, "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]]}
        for idx, (mid, d) in enumerate(sorted(details.items()))
    ]
    plan = _plan_from_cards(sample, cands)
    plan["medium"].extend([
        {"kind": "four", "market_id": 900091, "outcome_name": "Yes", "reason": "spare1"},
        {"kind": "four", "market_id": 900092, "outcome_name": "Yes", "reason": "spare2"},
    ])
    bad_spare_1 = {
        "kind": "four",
        "topic": "Sports",
        "prompt": "Will Taylor Swift headline halftime?",
        "short": "Taylor halftime",
        "context": "Grounded fail for market 900091.",
        "emoji": "🏈",
        "extras": ["🔥", "🏆"],
        "source": {"market_id": 900091, "outcome_name": "Yes"},
    }
    bad_spare_2 = dict(
        bad_spare_1,
        prompt="Will Drake release an album?",
        short="Drake album",
        context="Grounded fail for market 900092.",
        source={"market_id": 900092, "outcome_name": "Yes"},
    )

    # Case 1: un-refused spare markets on medium get AT MOST ONE spare write call at effort='medium' after 15 primaries.
    write_reqs_1: list[tuple[str, str, list[int]]] = []

    def _case1_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": plan}))],
                usage=SimpleNamespace(input_tokens=300, output_tokens=200),
            )
        step = up["step"]
        effort = (kwargs.get("output_config") or {}).get("effort", "")
        sent_ids = sorted(int(c["id"]) for c in up["candidates"])
        write_reqs_1.append((step, effort, sent_ids))
        if step == "easy":
            cards = sample[:5]
        elif step == "medium":
            cards = [bad_spare_1, bad_spare_2] if len(write_reqs_1) > 3 else sample[5:10]
        else:
            cards = sample[10:15]
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": cards}))],
            usage=SimpleNamespace(input_tokens=300, output_tokens=300),
        )

    entry1, metrics1 = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_case1_create)),
        second_look_enabled=False,
        max_cost_usd=12.0,
        today=date(2025, 6, 15),
    )
    assert entry1 is not None
    assert metrics1["cards_written"] == 15
    assert metrics1["write_calls"] == 4
    assert write_reqs_1[3][0] == "medium"
    assert write_reqs_1[3][1] == "medium"
    assert write_reqs_1[3][2] == [900091, 900092]

    # Case 2: if those two spare markets were ALREADY refused during medium's initial write, 0 spare calls happen.
    write_reqs_2: list[tuple[str, list[int]]] = []

    def _case2_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": plan}))],
                usage=SimpleNamespace(input_tokens=300, output_tokens=200),
            )
        step = up["step"]
        sent_ids = sorted(int(c["id"]) for c in up["candidates"])
        write_reqs_2.append((step, sent_ids))
        if step == "easy":
            cards = sample[:5]
        elif step == "medium":
            cards = [*sample[5:10], bad_spare_1, bad_spare_2]
        else:
            cards = sample[10:15]
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": cards}))],
            usage=SimpleNamespace(input_tokens=300, output_tokens=300),
        )

    entry2, metrics2 = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_case2_create)),
        second_look_enabled=False,
        max_cost_usd=12.0,
        today=date(2025, 6, 15),
    )
    assert entry2 is not None
    assert metrics2["cards_written"] == 15
    assert metrics2["write_calls"] == 3

    # Case 3: a planned market refused twice during primary-building is never sent in a 3rd write call.
    primary_plan = {
        "easy": [*plan["easy"], {"kind": "side", "market_id": 900091, "outcome_name": "Yes", "reason": "backup"}],
        "medium": list(plan["medium"][:5]),
        "hard": list(plan["hard"]),
    }
    sent_to_easy: list[list[int]] = []

    def _case3_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": primary_plan}))],
                usage=SimpleNamespace(input_tokens=300, output_tokens=200),
            )
        step = up["step"]
        sent_ids = sorted(int(c["id"]) for c in up["candidates"])
        if step == "easy":
            sent_to_easy.append(sent_ids)
            if len(sent_to_easy) == 1:
                cards = [*sample[:4], bad_spare_1]
            elif len(sent_to_easy) == 2:
                cards = [bad_spare_1]
            else:
                cards = [sample[4]]
        elif step == "medium":
            cards = sample[5:10]
        else:
            cards = sample[10:15]
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": cards}))],
            usage=SimpleNamespace(input_tokens=300, output_tokens=300),
        )

    entry3, metrics3 = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_case3_create)),
        second_look_enabled=False,
        fixed_plan=primary_plan,
        max_cost_usd=12.0,
        today=date(2025, 6, 15),
    )
    assert entry3 is not None
    assert metrics3["cards_written"] == 15
    assert 900091 in sent_to_easy[0] and 900091 in sent_to_easy[1]
    assert len(sent_to_easy) >= 3
    assert 900091 not in sent_to_easy[2]


async def test_choose_max_to_high_retry_fits_under_12_dollar_job_budget_call187(monkeypatch):
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "25")

    now = _past_now()
    target_day = date(2025, 6, 17)
    details = _market_details_for_sample(now)
    sample = _sample_written_cards()
    cands = [
        {"id": mid, "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"), "q": d["name"], "end": None, "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]]}
        for idx, (mid, d) in enumerate(sorted(details.items()))
    ]
    plan = _plan_from_cards(sample, cands)

    def _msg_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        effort = (kwargs.get("output_config") or {}).get("effort", "")
        if up.get("stage") == "choose":
            if effort == "high":
                return SimpleNamespace(
                    stop_reason="max_tokens",
                    content=[],
                    usage=SimpleNamespace(input_tokens=23_000, output_tokens=64_000),
                )
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": plan}))],
                usage=SimpleNamespace(input_tokens=23_000, output_tokens=10_000),
            )
        step = up["step"]
        batch = sample[:5] if step == "easy" else (sample[5:10] if step == "medium" else sample[10:15])
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=8_000, output_tokens=6_000),
        )

    entry, metrics = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_msg_create)),
        second_look_enabled=False,
        max_cost_usd=MAX_WRITER_COST_USD_PER_NIGHT,
        today=date(2025, 6, 15),
    )
    assert entry is not None
    assert metrics["cards_written"] == 15
    assert metrics["choose_calls"] == 2
    assert metrics["write_calls"] == 3
    assert metrics["stopped_reason"] is None
