"""Tests for Decision 690: A + lesson 524 off-production evals workflow & runner."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "evals.yml"
RUNNER_PATH = REPO_ROOT / "backend" / "scripts" / "evals" / "guess_daily_eval_runner.py"

sys.path.insert(0, str(RUNNER_PATH.parent))
import guess_daily_eval_runner as runner  # noqa: E402


def _standin_anthropic_client(recorded: list[dict]):
    def _create(**kwargs):
        recorded.append(dict(kwargs))
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text='{"cards":[]}')],
            usage=SimpleNamespace(input_tokens=120, output_tokens=45),
        )

    return SimpleNamespace(messages=SimpleNamespace(create=_create))


def test_workflow_yaml_contract_and_gotcha9_safety():
    wf = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    on_block = wf.get("on") or wf.get(True)
    assert "workflow_dispatch" in on_block
    inputs = on_block["workflow_dispatch"]["inputs"]
    for required in ("mode", "ref", "day", "levels", "cards", "post_issue"):
        assert required in inputs, f"missing workflow_dispatch input {required}"
    assert inputs["mode"]["default"] == "smoke"

    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    # Gotcha 9: never reference secrets.* in any `if:` expression; read only inside `run`.
    for line in text.splitlines():
        if line.strip().startswith("if:"):
            assert "secrets." not in line, f"Gotcha 9 violation in {line!r}"
    # No prod DB / admin secret references anywhere in off-prod workflow.
    for forbidden in ("DATABASE_URL", "ADMIN_TOKEN", "HEROKU_API_KEY", "ANTHROPIC_API_KEY_SCOUT"):
        assert forbidden not in text

    jobs = wf["jobs"]
    assert list(jobs.keys()) == ["build-pool", "stage-smoke", "levels-eval"]
    assert jobs["stage-smoke"]["needs"] == "build-pool"
    assert jobs["levels-eval"]["needs"] == "stage-smoke"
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
        min_interval_seconds=5.0,  # clamped up to >= 9.0
        http_get=_http_get,
        sleep_fn=sleeps.append,
    )
    assert len(fetched_urls) == 3
    assert all("/api/admin" not in u for u in fetched_urls)
    assert sleeps == [9.0, 9.0]
    assert pool["target_day"] == "2025-06-15"
    assert pool["candidate_count"] == 3
    assert pool["candidates"][0]["o"] == [["Yes", 62], ["No", 38]]


def test_smoke_and_levels_modes_with_missing_key_and_standin_client(tmp_path, monkeypatch):
    pool = {
        "target_day": "2025-06-15",
        "candidates": [
            {"id": 1, "t": "Sports", "cat": "basketball", "q": "Team A wins?", "end": "2025-06-20", "o": [["Yes", 60], ["No", 40]]},
            {"id": 2, "t": "Stars", "cat": "entertainment", "q": "Movie X hits #1?", "end": "2025-06-21", "o": [["Yes", 45], ["No", 55]]},
            {"id": 3, "t": "Odd stuff", "cat": "economics", "q": "CPI above 3%?", "end": "2025-06-22", "o": [["Yes", 30], ["No", 70]]},
        ],
    }

    # Missing key exits cleanly with one clear line (lesson / 690: A requirement).
    monkeypatch.delenv(runner.EVALS_ANTHROPIC_API_KEY_ENV, raising=False)
    rc_missing, rows_missing, msg_missing = runner.run_smoke_mode(pool)
    assert rc_missing == 0
    assert rows_missing == []
    assert "\n" not in msg_missing
    assert runner.EVALS_ANTHROPIC_API_KEY_ENV in msg_missing

    # Stand-in Anthropic client verifies 1 choose call + 1 write call and clean metrics.
    recorded: list[dict] = []
    rc_ok, rows_ok, out_ok = runner.run_smoke_mode(pool, client=_standin_anthropic_client(recorded))
    assert rc_ok == 0
    assert len(recorded) == 2
    assert [r["stage"] for r in rows_ok] == ["choose", "write"]
    for metric_line in out_ok.splitlines():
        for field in ("stop_reason=", "output_tokens=", "answer_chars=", "seconds="):
            assert field in metric_line

    # Levels mode emits Markdown table for requested levels.
    recorded_levels: list[dict] = []
    rc_lvl, rows_lvl, table = runner.run_levels_mode(
        pool,
        levels_csv="level1,level3",
        cards_limit=3,
        client=_standin_anthropic_client(recorded_levels),
    )
    assert rc_lvl == 0
    assert len(rows_lvl) == 2
    assert "| Level | Model | Stop Reason |" in table
    assert "| level1 |" in table and "| level3 |" in table

    # CLI missing-key check with standalone pool file works without DB/env setup.
    pool_file = tmp_path / "pool.json"
    import json

    pool_file.write_text(json.dumps(pool), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(RUNNER_PATH), "--mode", "smoke", "--pool", str(pool_file)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert runner.EVALS_ANTHROPIC_API_KEY_ENV in proc.stdout
