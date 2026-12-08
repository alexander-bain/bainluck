"""Tests for Decision 690: A + lesson 524 off-production evals workflow & runner."""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from app.utils import guess_daily_writer as gw

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "evals.yml"
RUNNER_PATH = REPO_ROOT / "backend" / "scripts" / "evals" / "guess_daily_eval_runner.py"

sys.path.insert(0, str(RUNNER_PATH.parent))
import guess_daily_eval_runner as runner  # noqa: E402


def test_workflow_yaml_contract_and_gotcha9_safety():
    wf = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    on_block = wf.get("on") or wf.get(True)
    assert "workflow_dispatch" in on_block
    assert "pull_request" not in on_block
    inputs = on_block["workflow_dispatch"]["inputs"]
    assert set(inputs.keys()) == {"mode", "ref", "day"}
    assert inputs["mode"]["default"] == "smoke"
    assert inputs["mode"]["options"] == ["smoke", "agreement", "levels"]

    # 522: A — never cancel a paid run in progress.
    assert wf["concurrency"]["cancel-in-progress"] is False
    # No levels pass or GitHub issue writes yet.
    assert wf["permissions"] == {"contents": "read"}

    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.strip().startswith("if:"):
            assert "secrets." not in line, f"Gotcha 9 violation in {line!r}"
    for forbidden in (
        "DATABASE_URL",
        "ADMIN_TOKEN",
        "HEROKU_API_KEY",
        "ANTHROPIC_API_KEY_SCOUT",
        "Cost USD",
        "cost_usd",
    ):
        assert forbidden not in text

    jobs = wf["jobs"]
    assert list(jobs.keys()) == ["build-pool", "stage-smoke", "eval-mode"]
    assert jobs["stage-smoke"]["needs"] == "build-pool"
    assert jobs["eval-mode"]["needs"] == "build-pool"
    assert jobs["stage-smoke"]["timeout-minutes"] >= 45
    assert jobs["eval-mode"]["timeout-minutes"] >= 45
    assert "-r backend/requirements.txt" in text
    assert "EVALS_ANTHROPIC_API_KEY" in text


def test_public_pool_builder_paces_at_least_9s_and_refuses_admin_routes():
    with pytest.raises(ValueError, match="non-public"):
        runner.validate_public_api_url("https://api.bainluck.com/api/admin/db-query")

    fetched_urls: list[str] = []
    sleeps: list[float] = []

    def _http_get(url, params=None, timeout=None):
        fetched_urls.append(url)
        cat = (params or {}).get("category") or "sports"
        mid = 1000 + len(fetched_urls)
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "items": [
                    {
                        "id": mid,
                        "name": f"Historic {cat} market {mid}",
                        "llm_sport_category": cat,
                        "resolution_date": "2025-07-01T00:00:00+00:00",
                        "top_outcomes": [
                            {"id": mid * 10 + 1, "name": "Yes", "probability": 0.62},
                        ],
                    }
                ]
            },
        )

    pool = runner.build_public_pool(
        categories=(None, "entertainment", "politics"),
        target_day=date(2025, 6, 15),
        min_interval_seconds=5.0,
        http_get=_http_get,
        sleep_fn=sleeps.append,
    )
    assert len(fetched_urls) == 3
    assert all("/api/admin" not in u for u in fetched_urls)
    assert sleeps == [9.0, 9.0]
    assert pool["target_day"] == "2025-06-15"
    assert pool["candidate_count"] == 3
    assert pool["candidates"][0]["o"] == [["Yes", 62], ["No", 38]]


def test_smoke_uses_real_writer_choose_and_single_step_write_with_retries_and_no_cost(
    tmp_path, monkeypatch
):
    pool = {
        "target_day": "2025-06-15",
        "candidates": [
            {"id": 1, "t": "Sports", "cat": "basketball", "q": "Team A wins?", "end": "2025-06-20", "o": [["Yes", 60], ["No", 40]]},
            {"id": 2, "t": "Stars", "cat": "entertainment", "q": "Movie X hits #1?", "end": "2025-06-21", "o": [["Yes", 45], ["No", 55]]},
            {"id": 3, "t": "Odd stuff", "cat": "economics", "q": "CPI above 3%?", "end": "2025-06-22", "o": [["Yes", 30], ["No", 70]]},
            {"id": 4, "t": "Odd stuff", "cat": "weather", "q": "Chicago snow over 4 in?", "end": "2025-06-22", "o": [["Yes", 25], ["No", 75]]},
        ],
    }

    monkeypatch.delenv(runner.EVALS_ANTHROPIC_API_KEY_ENV, raising=False)
    rc_missing, rows_missing, msg_missing = runner.run_smoke_mode(pool, call_day=date(2025, 6, 15))
    assert rc_missing == 1
    assert rows_missing == []
    assert "\n" not in msg_missing
    assert runner.EVALS_ANTHROPIC_API_KEY_ENV in msg_missing

    # Stand-in SDK: first choose call at high cuts off empty -> retry at medium picks ONLY markets 1,2 -> single step write at medium (never sends max).
    recorded: list[dict] = []

    def _msg_create(**kwargs):
        recorded.append(dict(kwargs))
        user_payload = json.loads(kwargs["messages"][-1]["content"])
        effort = (kwargs.get("output_config") or {}).get("effort")
        if user_payload.get("stage") == "choose":
            if effort == "high":
                return SimpleNamespace(
                    stop_reason="max_tokens",
                    content=[SimpleNamespace(type="thinking", thinking="thinking hard")],
                    usage=SimpleNamespace(input_tokens=1000, output_tokens=4_000),
                )
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[
                    SimpleNamespace(
                        type="text",
                        text=json.dumps(
                            {
                                "plan": {
                                    "easy": [
                                        {"kind": "side", "market_id": 1, "outcome_name": "Yes", "reason": "a"},
                                        {"kind": "side", "market_id": 2, "outcome_name": "Yes", "reason": "b"},
                                    ],
                                    "medium": [],
                                    "hard": [],
                                }
                            }
                        ),
                    )
                ],
                usage=SimpleNamespace(input_tokens=1000, output_tokens=400),
            )
        if user_payload.get("stage") == "advisor_smoke":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[
                    SimpleNamespace(type="server_tool_use", name="advisor", id="srvtoolu_1"),
                    SimpleNamespace(type="advisor_tool_result", content="Focus on headline market clarity."),
                    SimpleNamespace(type="text", text=json.dumps({"cards": [{"kind": "side"}]})),
                ],
                usage=SimpleNamespace(
                    input_tokens=600,
                    output_tokens=250,
                    iterations=[{"type": "advisor_message", "input_tokens": 220, "output_tokens": 90}],
                ),
            )
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": [{"kind": "side"}]}))],
            usage=SimpleNamespace(input_tokens=500, output_tokens=300),
        )

    def _msg_stream(**kwargs):
        msg = _msg_create(**kwargs)

        class _MockStream:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get_final_message(self):
                return msg

        return _MockStream()

    client = SimpleNamespace(messages=SimpleNamespace(create=_msg_create, stream=_msg_stream))
    rc_ok, rows_ok, out_ok = runner.run_smoke_mode(pool, step="easy", client=client, call_day=date(2025, 6, 15))
    assert rc_ok == 0
    assert len(recorded) == 4
    assert recorded[0]["max_tokens"] == gw.CHOOSE_MAX_OUTPUT_TOKENS
    assert recorded[0]["output_config"] == {"effort": "high"}
    assert len(json.loads(recorded[0]["messages"][-1]["content"])["candidates"]) == 4
    assert recorded[1]["max_tokens"] == gw.CHOOSE_MAX_OUTPUT_TOKENS
    assert recorded[1]["output_config"] == {"effort": "medium"}
    assert recorded[2]["max_tokens"] == gw.WRITER_STEP_MAX_OUTPUT_TOKENS["easy"]
    assert recorded[2]["output_config"] == {"effort": "medium"}
    assert all((r.get("output_config") or {}).get("effort") != "max" for r in recorded)
    # Step write sees ONLY the chosen planned markets (1 and 2) and writer brief system prompt.
    write_payload = json.loads(recorded[2]["messages"][-1]["content"])
    assert [c["id"] for c in write_payload["candidates"]] == [1, 2]
    assert "One day of Oddly Fun" in recorded[0]["system"]
    assert recorded[3]["extra_headers"] == {"anthropic-beta": "advisor-tool-2026-03-01"}
    assert recorded[3]["tools"][0]["type"] == "advisor_20260301"

    # Output lines match guess_daily_writer_call with NO cost/dollar values.
    assert "$" not in out_ok and "cost" not in out_ok.lower()
    for line in out_ok.splitlines():
        assert line.startswith("guess_daily_writer_call ")
        for token in (
            "stage=",
            "step=",
            "model=",
            "effort=",
            "pool_candidates=4",
            "input_tokens=",
            "output_tokens=",
            "thinking_chars=",
            "answer_chars=",
            "seconds=",
            "stop_reason=",
        ):
            assert token in line
    assert len(rows_ok) == 4
    adv_row = rows_ok[3]
    assert adv_row["stage"] == "advisor_smoke"
    assert adv_row["server_tool_use"] == 1
    assert adv_row["advisor_tool_result"] == 1
    assert adv_row["advisor_input_tokens"] == 220
    assert adv_row["advisor_output_tokens"] == 90
    assert "server_tool_use=1" in out_ok and "advisor_tool_result=1" in out_ok

    # Decision 700: A (SMOKE_RUN_STOP=8.0): choose(high) cutoff allows choose(medium) retry,
    # and once cumulative usage leaves too little room, the next stage trips LLMBudgetExceeded.
    assert runner.SMOKE_RUN_STOP == 8.0
    monkeypatch.setenv(runner.EVALS_ANTHROPIC_API_KEY_ENV, "sk-test-dummy")
    heavy_calls = {"n": 0}

    def _heavy_smoke_create(**kw):
        heavy_calls["n"] += 1
        up = json.loads(kw["messages"][-1]["content"])
        eff = (kw.get("output_config") or {}).get("effort")
        if up.get("stage") == "choose" and eff == "high":
            return SimpleNamespace(
                stop_reason="max_tokens",
                content=[SimpleNamespace(type="thinking", thinking="x")],
                usage=SimpleNamespace(input_tokens=200_000, output_tokens=64_000),
            )
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[
                SimpleNamespace(
                    type="text",
                    text=json.dumps(
                        {
                            "plan": {
                                "easy": [{"kind": "side", "market_id": 1, "outcome_name": "Yes", "reason": "a"}],
                                "medium": [],
                                "hard": [],
                            }
                        }
                    ),
                )
            ],
            usage=SimpleNamespace(input_tokens=200_000, output_tokens=64_000),
        )

    def _heavy_stream(**kw):
        msg = _heavy_smoke_create(**kw)

        class _HeavyStream:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get_final_message(self):
                return msg

        return _HeavyStream()

    heavy_client = SimpleNamespace(
        messages=SimpleNamespace(create=_heavy_smoke_create, stream=_heavy_stream)
    )
    rc_stop, _, out_stop = runner.run_smoke_mode(
        pool, step="easy", client=heavy_client, call_day=date(2025, 6, 15)
    )
    assert heavy_calls["n"] == 2
    assert rc_stop == 1
    assert "LLMBudgetExceeded" in out_stop

    # Missing-key CLI check fails closed with non-zero exit (gotcha 53).
    pool_file = tmp_path / "pool.json"
    pool_file.write_text(json.dumps(pool), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != runner.EVALS_ANTHROPIC_API_KEY_ENV}
    proc = subprocess.run(
        [sys.executable, str(RUNNER_PATH), "--mode", "smoke", "--pool", str(pool_file)],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 1, proc.stderr
    assert runner.EVALS_ANTHROPIC_API_KEY_ENV in proc.stdout
