"""Tests for Call 195 (`agreement` & `levels` eval modes) and Call 188 (`advisor_20260301`)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from app.services.llm_models import (
    CLAUDE_OPUS_MODEL,
    CLAUDE_SONNET_MODEL,
    STRONGEST_MODEL,
    cost_upper_bound_usd,
    estimate_cost_usd,
)
from app.services.llm_request import (
    JobBudget,
    LLMCallRefused,
    MemoryBudgetLedger,
    complete_chat_detailed,
    set_ledger,
)
from app.utils.guess_card_quality import uses_fan_count
from app.utils.guess_daily_writer import write_guess_daily_day
from tests.test_guess_daily_writer_14482 import (
    _market_details_for_sample,
    _plan_from_cards,
    _sample_written_cards,
)
from tests.test_guess_daily_writer_683a import _past_now

RUNNER_DIR = Path(__file__).resolve().parents[2] / "backend" / "scripts" / "evals"
if str(RUNNER_DIR) not in sys.path:
    sys.path.insert(0, str(RUNNER_DIR))
import guess_daily_eval_runner as runner  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_ledger():
    set_ledger(MemoryBudgetLedger())
    yield
    set_ledger(None)


@pytest.fixture
def binary_agreement(monkeypatch):
    rubric = runner.load_judge_rubric()
    binary = replace(
        rubric,
        version="guess-card-quality/v3",
        questions={
            key: {field: value for field, value in question.items() if field != "answer_type"}
            for key, question in rubric.questions.items()
        },
    )
    monkeypatch.setattr(runner, "load_judge_rubric", lambda: binary)


async def test_call188_advisor_iterations_cost_and_tool_result_captured():
    # Base sonnet usage: 1,000 in ($0.002) + 500 out ($0.005) = $0.007.
    # Advisor usage in usage.iterations[]: 2,000 in ($0.016) + 1,000 out ($0.040) = $0.056 at STRONGEST_MODEL.
    usage = SimpleNamespace(
        input_tokens=1_000,
        output_tokens=500,
        iterations=[
            {"type": "message", "input_tokens": 1_000, "output_tokens": 500},
            {"type": "advisor_message", "input_tokens": 2_000, "output_tokens": 1_000},
        ],
    )
    total_cost = estimate_cost_usd(CLAUDE_SONNET_MODEL, usage, advisor_model=STRONGEST_MODEL)
    assert total_cost == pytest.approx(0.063, abs=1e-6)

    now = _past_now()
    target_day = date(2025, 6, 17)
    details = _market_details_for_sample(now)
    sample = _sample_written_cards()
    cands = [
        {
            "id": mid,
            "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"),
            "q": d["name"],
            "end": None,
            "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]],
        }
        for idx, (mid, d) in enumerate(sorted(details.items()))
    ]
    plan = _plan_from_cards(sample, cands)
    seen_requests: list[dict] = []

    def _msg_create(**kwargs):
        seen_requests.append(dict(kwargs))
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[
                    SimpleNamespace(
                        type="advisor_tool_result",
                        content=[SimpleNamespace(type="text", text="Choose advice: avoid overlapping NBA futures.")],
                    ),
                    SimpleNamespace(type="text", text=json.dumps({"plan": plan})),
                ],
                usage=SimpleNamespace(
                    input_tokens=1_000,
                    output_tokens=300,
                    iterations=[{"type": "advisor_message", "input_tokens": 400, "output_tokens": 100}],
                ),
            )
        step = up["step"]
        batch = sample[:5] if step == "easy" else (sample[5:10] if step == "medium" else sample[10:15])
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[
                SimpleNamespace(type="advisor_tool_result", content=f"Write advice for {step}: name the edition."),
                SimpleNamespace(type="text", text=json.dumps({"cards": batch})),
            ],
            usage=SimpleNamespace(
                input_tokens=500,
                output_tokens=400,
                iterations=[{"type": "advisor_message", "input_tokens": 200, "output_tokens": 50}],
            ),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_msg_create))
    direct_res = complete_chat_detailed(
        "guess_daily_writer",
        client,
        messages=[{"role": "user", "content": json.dumps({"stage": "choose"})}],
        max_output_tokens=1000,
        temperature=0.4,
        today=date(2025, 6, 15),
        model_override=CLAUDE_SONNET_MODEL,
        effort_override=None,
        tools=[{"type": "advisor_20260301", "name": "advisor", "model": STRONGEST_MODEL, "max_uses": 2, "max_tokens": 2048}],
        extra_headers={"anthropic-beta": "advisor-tool-2026-03-01"},
    )
    assert direct_res.model == CLAUDE_SONNET_MODEL
    assert direct_res.cost_usd == pytest.approx(0.0122, abs=1e-6)

    seen_requests.clear()
    entry, metrics = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_enabled=False,
        today=date(2025, 6, 15),
        model_override=CLAUDE_SONNET_MODEL,
        effort_override=None,
        advisor_config={"model": STRONGEST_MODEL, "max_uses": 2, "max_tokens": 2048},
    )
    assert entry is not None
    assert len(seen_requests) == 4
    for req in seen_requests:
        assert req["model"] == CLAUDE_SONNET_MODEL
        assert "output_config" not in req
        assert req["extra_headers"] == {"anthropic-beta": "advisor-tool-2026-03-01"}
        assert req["tools"] == [
            {
                "type": "advisor_20260301",
                "name": "advisor",
                "model": STRONGEST_MODEL,
                "max_uses": 2,
                "max_tokens": 2048,
            }
        ]
    assert metrics["advisor_input_tokens"] == 400 + 3 * 200
    assert metrics["advisor_output_tokens"] == 100 + 3 * 50
    notes_txt = [n["text"] for n in metrics["advisor_notes"]]
    assert "Choose advice: avoid overlapping NBA futures." in notes_txt
    assert "Write advice for easy: name the edition." in notes_txt


def test_agreement_mode_splits_0_9_tuning_a_f_held_out_and_fails_closed(tmp_path, monkeypatch, binary_agreement):
    monkeypatch.delenv(runner.EVALS_ANTHROPIC_API_KEY_ENV, raising=False)
    rc_missing, _, _ = runner.run_agreement_mode()
    assert rc_missing == 1

    card_tune_ok = {
        "kind": "side",
        "prompt": "Chicago gets more than 4 inches of snow in December 2025",
        "short": "Chicago snow over 4 in",
        "context": "Snowfall is measured at O'Hare during December 2025.",
    }
    card_tune_fail = {
        "kind": "side",
        "prompt": "Zdeno Chara wins the obscure challenger open",
        "short": "Chara obscure open",
        "context": "An exhibition event held on grass.",
    }
    card_held_fail = {
        "kind": "side",
        "prompt": "A niche esports gamer takes map 1",
        "short": "Niche gamer map 1",
        "context": "Best of three series.",
    }

    ratings_file = tmp_path / "ratings.json"
    ratings_file.write_text(
        json.dumps(
            {
                "rows": [
                    {"h": "0123456789abcdef", "v": "good", "why": [], "card": card_tune_ok, "day": "2025-06-10"},
                    {"h": "9876543210fedcba", "v": "meh", "why": ["subject", "hard"], "card": card_tune_fail, "day": "2025-06-10"},
                    {"h": "abcdef0123456789", "v": "bad", "why": ["subject", "boring", "confusing"], "card": card_held_fail, "day": "2025-06-10"},
                ]
            }
        ),
        encoding="utf-8",
    )
    gold_fixture = {
        "writer_review": {
            "cases": [
                {
                    "id": "w1",
                    "day": "2025-06-10",
                    "card": card_tune_ok,
                    "expected": {"familiar_subject": True, "keeps_the_guess": True},
                },
                {
                    "id": "w2",
                    "day": "2025-06-10",
                    "card": card_held_fail,
                    "expected": {"familiar_subject": False, "keeps_the_guess": True},
                },
            ]
        }
    }

    def _judge_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        prompt_txt = up["card"]["prompt"]
        qs = up["questions"]
        if "obscure" in prompt_txt or "esports" in prompt_txt:
            ans = {
                q: (
                    {"yes": "not_judged", "reason": "No market evidence"}
                    if q == "can_be_reasoned" and "obscure" in prompt_txt
                    else {"yes": False, "reason": "Fails check"}
                )
                for q in qs
            }
        else:
            ans = {q: {"yes": True, "reason": "Looks good"} for q in qs}
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(ans))],
            usage=SimpleNamespace(input_tokens=300, output_tokens=80),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_judge_create))
    rc, report, output = runner.run_agreement_mode(
        client=client,
        call_day=date(2025, 6, 15),
        ratings_path=ratings_file,
        gold=gold_fixture,
    )
    assert rc == 0
    assert "$" not in output and "cost" not in output.lower()
    assert "$" not in json.dumps(report) and "cost" not in json.dumps(report).lower()
    assert report["owner_cards_judged"] == 3
    assert report["checker_cards_judged"] == 2
    assert report["owner_tuning"]["familiar_subject"]["agreed_fail"] == 1
    assert report["owner_tuning"]["familiar_subject"]["agreed_pass"] == 1
    # 1 of 2 tuning rows returned not_judged on can_be_reasoned -> 50% judged < 80% threshold -> suppressed.
    assert report["owner_tuning"]["can_be_reasoned"]["judged_share"] == pytest.approx(0.5)
    assert report["owner_tuning"]["can_be_reasoned"]["fail_recall"] is None
    assert report["owner_tuning"]["can_be_reasoned"]["gold_pass"] == 1
    assert report["owner_tuning"]["worth_guessing"]["gold_fail"] == 0
    assert report["owner_tuning"]["worth_guessing"]["gold_pass"] == 1
    assert report["judge_effort"] == "high"
    assert report["rodeo_archive_commit"].startswith("39812bdd18")
    assert "suppressed" in output
    assert report["owner_held_out"]["familiar_subject"]["agreed_fail"] == 1
    assert report["checker"]["familiar_subject"]["agreed_fail"] == 1
    assert report["checker"]["familiar_subject"]["agreed_pass"] == 1


def test_agreement_mode_builder_b_inputs_good_vs_meh_checker_labels_and_pinned_rodeo(tmp_path, binary_agreement):
    archived, by_day_id = runner._load_archived_card_indexes({})
    # Pinned commit 39812bdd18 rodeoBank.ts cards are indexed without needing working-tree rodeoPath.
    assert any(rec.get("day") == "rodeo" for rec in archived.values())
    hw_day_id = next(k for k in by_day_id if not k.startswith("rodeo/"))

    sample_rec = next(rec for rec in archived.values() if rec.get("day") == "rodeo")
    sample_h = sample_rec["h"]
    assert runner._owner_row_expected_labels({"v": "good", "why": []}, ["familiar_subject", "can_be_reasoned"]) == {
        "familiar_subject": True,
        "can_be_reasoned": True,
    }
    # Meh/Bad taps count ONLY the tapped reason as No; untouched reasons remain unlabelled.
    assert runner._owner_row_expected_labels(
        {"v": "meh", "why": ["subject"]},
        ["familiar_subject", "can_be_reasoned", "worth_guessing", "clear_on_one_read"],
    ) == {"familiar_subject": False}

    ratings_file = tmp_path / "owner_ratings.json"
    ratings_file.write_text(
        json.dumps({"rows": [{"h": sample_h, "v": "meh", "why": ["boring"]}]}),
        encoding="utf-8",
    )
    gold_with_checker = {
        "writer_review": {
            "cases": [
                {
                    "id": "w_e_case1",
                    "day": "2025-06-05",
                    "card": {
                        "kind": "side",
                        "prompt": "Chicago gets more than 4 inches of snow in December 2025",
                        "short": "Chicago snow over 4 in",
                        "context": "Snowfall is measured at O'Hare during December 2025.",
                    },
                    "markets": [{"market_id": 1001, "name": "Chicago snow over 4 in"}],
                    "expected": {"familiar_subject": False},  # overridden by checker_review.labels
                }
            ]
        },
        "checker_review": {
            "labels": {
                "2025-06-05/w_e_case1": {
                    "familiar_subject": True,
                    "can_be_reasoned": True,
                },
                hw_day_id: {
                    "familiar_subject": True,
                    "can_be_reasoned": True,
                },
                sample_h: {
                    "familiar_subject": True,
                    "can_be_reasoned": True,
                },
            }
        },
    }

    seen_checker_markets: list[object] = []

    def _judge_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("day") == "2025-06-05":
            seen_checker_markets.append(up.get("markets"))
        ans = {
            q: {"yes": (q != "worth_guessing"), "reason": "Checked"}
            for q in up["questions"]
        }
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(ans))],
            usage=SimpleNamespace(input_tokens=200, output_tokens=50),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_judge_create))
    rc, report, output = runner.run_agreement_mode(
        client=client,
        call_day=date(2025, 6, 15),
        ratings_path=ratings_file,
        gold=gold_with_checker,
    )
    assert rc == 0
    assert "$" not in output and "cost" not in output.lower()
    assert report["owner_cards_judged"] == 1
    assert report["checker_cards_judged"] == 3
    assert seen_checker_markets == [[{"market_id": 1001, "name": "Chicago snow over 4 in"}]]
    owner_slice = report["owner_tuning"] if sample_h[0] in "0123456789" else report["owner_held_out"]
    assert owner_slice["worth_guessing"]["agreed_fail"] == 1
    assert owner_slice["familiar_subject"]["total"] == 0
    assert report["checker"]["familiar_subject"]["agreed_pass"] == 3
    assert report["checker"]["can_be_reasoned"]["agreed_pass"] == 3


def test_levels_mode_runs_five_levels_without_db_or_cost(monkeypatch):
    monkeypatch.delenv(runner.EVALS_ANTHROPIC_API_KEY_ENV, raising=False)
    rc_missing, _, _ = runner.run_levels_mode({"candidates": []})
    assert rc_missing == 1

    now = _past_now()
    details = _market_details_for_sample(now)
    sample = _sample_written_cards()
    pool = {
        "target_day": (now.date() + timedelta(days=1)).isoformat(),
        "candidates": [
            {
                "id": mid,
                "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"),
                "cat": "basketball" if idx % 3 == 0 else ("entertainment" if idx % 3 == 1 else "weather"),
                "q": d["name"],
                "desc": d.get("description", ""),
                "rules": d.get("rules", ""),
                "market_metadata": d.get("market_metadata"),
                "end": (now.date() + timedelta(days=30)).isoformat(),
                "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]],
            }
            for idx, (mid, d) in enumerate(sorted(details.items()))
        ],
    }
    plan = _plan_from_cards(sample, pool["candidates"])
    models_seen: list[tuple[str, object, bool]] = []

    def _create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        sys_txt = str(kwargs.get("system") or "")
        effort = (kwargs.get("output_config") or {}).get("effort")
        has_tools = bool(kwargs.get("tools"))
        models_seen.append((kwargs["model"], effort, has_tools))
        if "duplicate_pairs" in sys_txt:
            payload = {"duplicate_pairs": []}
            blocks = [SimpleNamespace(type="text", text=json.dumps(payload))]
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
                for i in range(len(up.get("cards") or []))
            ]
            blocks = [SimpleNamespace(type="text", text=json.dumps({"verdicts": verdicts}))]
        elif "questions" in up:
            ans = {
                q: ({"fan_count": 100} if uses_fan_count(question) else {"yes": True})
                | {"reason": "Clean card"}
                for q, question in up["questions"].items()
            }
            blocks = [SimpleNamespace(type="text", text=json.dumps(ans))]
        elif up.get("stage") == "choose":
            blocks = []
            if has_tools:
                blocks.append(SimpleNamespace(type="advisor_tool_result", content="Advisor: vary topics."))
            blocks.append(SimpleNamespace(type="text", text=json.dumps({"plan": plan})))
        else:
            step = up["step"]
            batch = sample[:5] if step == "easy" else (sample[5:10] if step == "medium" else sample[10:15])
            blocks = [SimpleNamespace(type="text", text=json.dumps({"cards": batch}))]
        usage_kwargs = {"input_tokens": 400, "output_tokens": 200}
        if has_tools:
            usage_kwargs["iterations"] = [{"type": "advisor_message", "input_tokens": 150, "output_tokens": 75}]
        return SimpleNamespace(stop_reason="end_turn", content=blocks, usage=SimpleNamespace(**usage_kwargs))

    client = SimpleNamespace(messages=SimpleNamespace(create=_create))
    rc, report, output = runner.run_levels_mode(pool, client=client, call_day=date(2025, 6, 15))
    assert rc == 0
    assert "$" not in output and "cost" not in output.lower()
    assert "$" not in json.dumps(report) and "cost" not in json.dumps(report).lower()
    assert [r["level"] for r in report["rows"]] == [
        f"{STRONGEST_MODEL}:max",
        f"{STRONGEST_MODEL}:high",
        CLAUDE_OPUS_MODEL,
        CLAUDE_SONNET_MODEL,
        f"{CLAUDE_SONNET_MODEL}+advisor",
    ]
    assert all(r["complete"] and r["cards_written"] == 15 for r in report["rows"])
    adv_row = report["rows"][-1]
    assert adv_row["writer_input_tokens"] > 0 and adv_row["writer_output_tokens"] > 0
    assert adv_row["second_look_input_tokens"] > 0 and adv_row["second_look_output_tokens"] > 0
    assert adv_row["advisor_input_tokens"] > 0 and adv_row["advisor_output_tokens"] > 0
    assert adv_row["judge_input_tokens"] > 0 and adv_row["judge_output_tokens"] > 0
    for tok in ("writer_in=", "second_look_in=", "advisor_in=", "judge_in="):
        assert tok in output
    assert any("Advisor: vary topics." in n["text"] for n in adv_row["advisor_notes"])


def test_advisor_pre_call_hold_refuses_when_budget_covers_executor_only():
    msgs = [{"role": "user", "content": "Evaluate one card concisely."}]
    exec_bound = cost_upper_bound_usd(CLAUDE_SONNET_MODEL, msgs, 1000)
    called: list[int] = []

    def _create(**kwargs):
        called.append(1)
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text='{"ok": true}')],
            usage=SimpleNamespace(input_tokens=50, output_tokens=20),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_create))
    # Fits executor cleanly when no advisor tool is attached.
    res = complete_chat_detailed(
        "guess_daily_writer",
        client,
        messages=msgs,
        max_output_tokens=1000,
        temperature=0.0,
        job_budget=JobBudget(exec_bound + 0.001),
        today=date(2025, 6, 15),
        model_override=CLAUDE_SONNET_MODEL,
        effort_override=None,
    )
    assert res.response is not None and len(called) == 1

    called.clear()
    # Refuses BEFORE calling the provider when advisor_20260301 pushes total hold over JobBudget.
    with pytest.raises(LLMCallRefused):
        complete_chat_detailed(
            "guess_daily_writer",
            client,
            messages=msgs,
            max_output_tokens=1000,
            temperature=0.0,
            job_budget=JobBudget(exec_bound + 0.001),
            today=date(2025, 6, 15),
            model_override=CLAUDE_SONNET_MODEL,
            effort_override=None,
            tools=[{"type": "advisor_20260301", "name": "advisor", "model": STRONGEST_MODEL, "max_uses": 2, "max_tokens": 2048}],
            extra_headers={"anthropic-beta": "advisor-tool-2026-03-01"},
        )
    assert called == []


def test_agreement_mode_counts_judge_errors_apart_and_fails_over_ten_percent(tmp_path, binary_agreement):
    ratings_file = tmp_path / "r.json"
    ratings_file.write_text(
        json.dumps(
            {
                "rows": [
                    {
                        "h": "0123456789abcdef",
                        "v": "good",
                        "why": [],
                        "card": {"kind": "side", "prompt": "Card one 2025", "short": "One", "context": "Two teams play in 2025."},
                    },
                    {
                        "h": "1123456789abcdef",
                        "v": "good",
                        "why": [],
                        "card": {"kind": "side", "prompt": "Card two 2025", "short": "Two", "context": "Two teams play in 2025."},
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    attempts = {"n": 0}

    def _flaky_create(**kwargs):
        attempts["n"] += 1
        if attempts["n"] == 2:
            raise RuntimeError("transient_provider_500")
        up = json.loads(kwargs["messages"][-1]["content"])
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({q: {"yes": True, "reason": "ok"} for q in up["questions"]}))],
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_flaky_create))
    rc, report, output = runner.run_agreement_mode(
        client=client,
        call_day=date(2025, 6, 15),
        ratings_path=ratings_file,
        gold={},
    )
    assert rc == 1
    assert report["cards_attempted"] == 2
    assert report["owner_cards_judged"] == 1
    assert report["judge_errors"] == 1
    assert report["owner_tuning"]["familiar_subject"]["total"] == 1
    assert report["owner_tuning"]["familiar_subject"]["not_judged"] == 0
    assert "judge_errors=1" in output


def test_levels_mode_notes_encrypted_advisor_when_no_plaintext_blocks(monkeypatch):
    now = _past_now()
    details = _market_details_for_sample(now)
    sample = _sample_written_cards()
    pool = {
        "target_day": (now.date() + timedelta(days=1)).isoformat(),
        "candidates": [
            {
                "id": mid,
                "t": "Sports" if idx % 3 == 0 else ("Stars" if idx % 3 == 1 else "Odd stuff"),
                "cat": "basketball" if idx % 3 == 0 else ("entertainment" if idx % 3 == 1 else "weather"),
                "q": d["name"],
                "desc": d.get("description", ""),
                "rules": d.get("rules", ""),
                "market_metadata": d.get("market_metadata"),
                "end": (now.date() + timedelta(days=30)).isoformat(),
                "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]],
            }
            for idx, (mid, d) in enumerate(sorted(details.items()))
        ],
    }
    plan = _plan_from_cards(sample, pool["candidates"])

    def _create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        sys_txt = str(kwargs.get("system") or "")
        has_tools = bool(kwargs.get("tools"))
        if "duplicate_pairs" in sys_txt:
            blocks = [SimpleNamespace(type="text", text=json.dumps({"duplicate_pairs": []}))]
        elif "verdicts" in sys_txt:
            verdicts = [{"idx": i, "ok": True, "context_leans": False, "casual_fan_knows": True, "roast_specific": True, "reason": "ok"} for i in range(len(up.get("cards") or []))]
            blocks = [SimpleNamespace(type="text", text=json.dumps({"verdicts": verdicts}))]
        elif "questions" in up:
            blocks = [SimpleNamespace(type="text", text=json.dumps({q: {"yes": True, "reason": "ok"} for q in up["questions"]}))]
        elif up.get("stage") == "choose":
            # Encrypted server-side advisor block returns encrypted_content, no plaintext text.
            blocks = (
                [SimpleNamespace(type="advisor_tool_result", content=[{"type": "advisor_encrypted_result", "encrypted_content": "abc"}])]
                if has_tools
                else []
            ) + [SimpleNamespace(type="text", text=json.dumps({"plan": plan}))]
        else:
            step = up["step"]
            batch = sample[:5] if step == "easy" else (sample[5:10] if step == "medium" else sample[10:15])
            blocks = [SimpleNamespace(type="text", text=json.dumps({"cards": batch}))]
        usage_kwargs = {"input_tokens": 400, "output_tokens": 200}
        if has_tools:
            usage_kwargs["iterations"] = [{"type": "advisor_message", "input_tokens": 120, "output_tokens": 60}]
        return SimpleNamespace(stop_reason="end_turn", content=blocks, usage=SimpleNamespace(**usage_kwargs))

    adv_only_level = (runner.default_call195_levels()[-1],)
    client = SimpleNamespace(messages=SimpleNamespace(create=_create))
    rc, report, output = runner.run_levels_mode(
        pool, client=client, levels=adv_only_level, call_day=date(2025, 6, 15)
    )
    assert rc == 0
    assert runner.SMOKE_RUN_STOP == 8.0
    assert runner.AGREEMENT_RUN_STOP == 30.0
    assert runner.LEVELS_RUN_STOP == 50.0
    assert report["rows"][0]["advisor_notes"] == []
    assert "encrypted" in str(report["rows"][0]["advisor_notes_note"])
    assert "advisor_notes=encrypted" in output
    assert "stopped_reason=" in output


def test_advisor_hold_bounds_executor_full_output_and_settles_under_hold():
    from app.services.llm_models import MODELS, prompt_tokens_upper_bound
    from app.services.llm_request import _call_upper_bound_usd

    msgs = [{"role": "user", "content": "X" * 3000}]
    max_out = 64_000
    adv_max_tok = 2_048
    max_uses = 2
    tools = [
        {
            "type": "advisor_20260301",
            "name": "advisor",
            "model": STRONGEST_MODEL,
            "max_uses": max_uses,
            "max_tokens": adv_max_tok,
        }
    ]
    extra = {"tools": tools, "extra_headers": {"anthropic-beta": "advisor-tool-2026-03-01"}}
    hold = _call_upper_bound_usd(CLAUDE_SONNET_MODEL, msgs, max_out, extra)

    p_bound = prompt_tokens_upper_bound(msgs)
    adv_spec = MODELS[STRONGEST_MODEL]
    exec_spec = MODELS[CLAUDE_SONNET_MODEL]
    # Exact stand-in settlement where each advisor call reads prompt + full 64k executor output and writes full adv_max_tok.
    worst_settled = (
        (p_bound * exec_spec.input_per_m + max_out * exec_spec.output_per_m) / 1_000_000
        + max_uses * (((p_bound + max_out) * adv_spec.input_per_m + adv_max_tok * adv_spec.output_per_m) / 1_000_000)
    )
    assert hold >= worst_settled - 1e-12

    budget = JobBudget(hold + 1e-6)
    def _create(**kwargs):
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text='{"plan": {"easy": [], "medium": [], "hard": []}}')],
            usage=SimpleNamespace(
                input_tokens=p_bound,
                output_tokens=max_out,
                iterations=[
                    {"type": "advisor_message", "input_tokens": p_bound + max_out, "output_tokens": adv_max_tok}
                    for _ in range(max_uses)
                ],
            ),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_create))
    res = complete_chat_detailed(
        "guess_daily_writer",
        client,
        messages=msgs,
        max_output_tokens=max_out,
        temperature=0.0,
        job_budget=budget,
        today=date(2025, 6, 15),
        model_override=CLAUDE_SONNET_MODEL,
        effort_override=None,
        **extra,
    )
    assert res.cost_usd is not None and res.cost_usd <= hold + 1e-9


def test_eval_run_ledger_overrides_ambient_env_stops_and_restores(monkeypatch):
    import os
    from app.services import llm_request

    monkeypatch.setenv(llm_request.DAILY_BUDGET_ENV, "9999.0")
    monkeypatch.setenv(llm_request.CARD_WRITER_BUDGET_ENV, "9999.0")

    state = runner._enter_eval_run_ledger(runner.AGREEMENT_RUN_STOP)
    try:
        assert os.environ[llm_request.DAILY_BUDGET_ENV] == str(runner.AGREEMENT_RUN_STOP)
        assert os.environ[llm_request.CARD_WRITER_BUDGET_ENV] == str(runner.AGREEMENT_RUN_STOP)
        assert llm_request.daily_budget_micros_for_task("guess_daily_second_look") == int(round(runner.AGREEMENT_RUN_STOP * 1_000_000))
        assert llm_request.daily_budget_micros_for_task("guess_daily_writer") == int(round(runner.AGREEMENT_RUN_STOP * 1_000_000))
    finally:
        runner._exit_eval_run_ledger(state)

    assert os.environ[llm_request.DAILY_BUDGET_ENV] == "9999.0"
    assert os.environ[llm_request.CARD_WRITER_BUDGET_ENV] == "9999.0"


def test_agreement_dynamic_sizing_stops_fail_closed_and_preflight_checks(tmp_path, binary_agreement):
    ratings_file = tmp_path / "r2.json"
    rows_data = [
        {
            "h": f"{idx}123456789abcdef"[:16],
            "v": "good",
            "why": [],
            "card": {"kind": "side", "prompt": f"Event {idx} in 2025", "short": f"E{idx}", "context": "Fact 2025."},
        }
        for idx in range(3)
    ]
    ratings_file.write_text(json.dumps({"rows": rows_data}), encoding="utf-8")

    # 1) Unparseable / truncated first judge answer fails preflight in 1 call and exits 1.
    calls_preflight = {"n": 0}

    def _trunc_create(**kwargs):
        calls_preflight["n"] += 1
        return SimpleNamespace(
            stop_reason="max_tokens",
            content=[SimpleNamespace(type="text", text="{broken")],
            usage=SimpleNamespace(input_tokens=111, output_tokens=2048),
        )

    rc_pf, rep_pf, out_pf = runner.run_agreement_mode(
        client=SimpleNamespace(messages=SimpleNamespace(create=_trunc_create)),
        call_day=date(2025, 6, 15),
        ratings_path=ratings_file,
        gold={},
    )
    assert rc_pf == 1
    assert calls_preflight["n"] == 1
    assert rep_pf["preflight_failed"] is True
    assert "eval_judge_preflight_failed" in out_pf
    assert "input_tokens=111" in out_pf and "output_tokens=2048" in out_pf

    # 2) Dynamic sizing prints max_calls & max_tokens; stopping early on call_cap prints stopped=... and exits 1.
    def _ok_create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({q: {"yes": True, "reason": "ok"} for q in up["questions"]}))],
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
        )

    rc_cap, rep_cap, out_cap = runner.run_agreement_mode(
        client=SimpleNamespace(messages=SimpleNamespace(create=_ok_create)),
        call_day=date(2025, 6, 15),
        ratings_path=ratings_file,
        gold={},
        max_calls=2,
    )
    assert rc_cap == 1
    assert rep_cap["stopped"] == "call_cap"
    assert "max_calls=2" in out_cap and "max_tokens=" in out_cap
    assert "stopped=call_cap judged=2 of 3" in out_cap

    # 3) Zero rows reaching 80% judged exits 1 (even if not stopped by cap).
    def _not_judged_except_first(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if "Event 0" in up["card"]["prompt"]:
            ans = {q: {"yes": True, "reason": "ok"} for q in up["questions"]}
        else:
            ans = {q: {"yes": "not_judged", "reason": "unknown"} for q in up["questions"]}
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(ans))],
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
        )

    rc_low, _, out_low = runner.run_agreement_mode(
        client=SimpleNamespace(messages=SimpleNamespace(create=_not_judged_except_first)),
        call_day=date(2025, 6, 15),
        ratings_path=ratings_file,
        gold={},
    )
    assert rc_low == 1
    assert "eval_agreement_no_row_reached_80_percent" in out_low

    # 4) Levels mode preflight judge fails before level 1 starts.
    lvl_calls = {"n": 0}

    def _lvl_trunc_judge(**kwargs):
        lvl_calls["n"] += 1
        return SimpleNamespace(
            stop_reason="max_tokens",
            content=[SimpleNamespace(type="text", text="")],
            usage=SimpleNamespace(input_tokens=90, output_tokens=2048),
        )

    mini_pool = {
        "target_day": "2025-06-16",
        "candidates": [
            {"id": 1, "t": "Sports", "cat": "basketball", "q": "Team A wins 2025 title?", "end": "2025-07-15", "o": [["Yes", 60], ["No", 40]]}
        ],
    }
    rc_lpf, rep_lpf, out_lpf = runner.run_levels_mode(
        mini_pool,
        client=SimpleNamespace(messages=SimpleNamespace(create=_lvl_trunc_judge)),
        call_day=date(2025, 6, 15),
    )
    assert rc_lpf == 1
    assert lvl_calls["n"] == 1
    assert rep_lpf["preflight_failed"] is True
    assert "eval_judge_preflight_failed mode=levels" in out_lpf


def test_call205_default_writer_high_to_medium_and_levels_keeps_five():
    specs = runner.default_call195_levels()
    assert len(specs) == 5
    assert [s["effort"] for s in specs[:2]] == ["max", "high"]
    assert [s["model"] for s in specs[2:]] == [
        CLAUDE_OPUS_MODEL,
        CLAUDE_SONNET_MODEL,
        CLAUDE_SONNET_MODEL,
    ]
    assert specs[-1]["advisor_config"] is not None

    # Smoke without cutoff tries choose(high) -> write(high) and never sends max;
    # with cutoff on choose(high), falls back to choose(medium) -> write(medium) and never sends max.
    for force_cutoff in (False, True):
        recorded: list[tuple[str, object]] = []

        def _mk_create(should_cut: bool, rec: list[tuple[str, object]]):
            def _create(**kwargs):
                up = json.loads(kwargs["messages"][-1]["content"])
                eff = (kwargs.get("output_config") or {}).get("effort")
                stg = up.get("stage", "write")
                rec.append((stg, eff))
                if stg == "choose" and should_cut and eff == "high":
                    return SimpleNamespace(
                        stop_reason="max_tokens",
                        content=[],
                        usage=SimpleNamespace(input_tokens=200, output_tokens=1000),
                    )
                if stg == "choose":
                    return SimpleNamespace(
                        stop_reason="end_turn",
                        content=[
                            SimpleNamespace(
                                type="text",
                                text=json.dumps(
                                    {"plan": {"easy": [{"kind": "side", "market_id": 1, "outcome_name": "Yes", "reason": "a"}], "medium": [], "hard": []}}
                                ),
                            )
                        ],
                        usage=SimpleNamespace(input_tokens=200, output_tokens=100),
                    )
                if stg == "advisor_smoke":
                    return SimpleNamespace(
                        stop_reason="end_turn",
                        content=[
                            SimpleNamespace(type="server_tool_use", name="advisor", id="srvu_1"),
                            SimpleNamespace(type="advisor_tool_result", content="Focus on clarity."),
                            SimpleNamespace(type="text", text=json.dumps({"cards": [{"kind": "side"}]})),
                        ],
                        usage=SimpleNamespace(
                            input_tokens=200,
                            output_tokens=100,
                            iterations=[{"type": "advisor_message", "input_tokens": 50, "output_tokens": 30}],
                        ),
                    )
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[SimpleNamespace(type="text", text=json.dumps({"cards": [{"kind": "side"}]}))],
                    usage=SimpleNamespace(input_tokens=200, output_tokens=100),
                )

            return _create

        create_fn = _mk_create(force_cutoff, recorded)

        def _stream_fn(**kwargs):
            msg = create_fn(**kwargs)

            class _S:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def get_final_message(self):
                    return msg

            return _S()

        pool = {
            "target_day": "2025-06-16",
            "candidates": [{"id": 1, "t": "Sports", "cat": "basketball", "q": "Team A wins 2025 title?", "end": "2025-07-15", "o": [["Yes", 60], ["No", 40]]}],
        }
        rc, _, _ = runner.run_smoke_mode(
            pool,
            step="easy",
            client=SimpleNamespace(messages=SimpleNamespace(create=create_fn, stream=_stream_fn)),
            call_day=date(2025, 6, 15),
        )
        assert rc == 0
        expected = (
            [("choose", "high"), ("choose", "medium"), ("write", "medium"), ("advisor_smoke", None)]
            if force_cutoff
            else [("choose", "high"), ("write", "high"), ("advisor_smoke", None)]
        )
        assert recorded == expected
        assert all(eff != "max" for _, eff in recorded)

    # Levels exits 1 when no level writes a whole day (all choose calls cut off).
    now = _past_now()
    details = _market_details_for_sample(now)
    lvl_pool = {
        "target_day": (now.date() + timedelta(days=1)).isoformat(),
        "candidates": [
            {
                "id": mid,
                "t": "Sports",
                "cat": "basketball",
                "q": d["name"],
                "desc": d.get("description", ""),
                "rules": d.get("rules", ""),
                "market_metadata": d.get("market_metadata"),
                "end": (now.date() + timedelta(days=30)).isoformat(),
                "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]],
            }
            for mid, d in sorted(details.items())
        ],
    }
    levels_efforts_seen: list[tuple[str, object]] = []

    def _levels_all_cutoff(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if "questions" in up:
            ans = {q: {"yes": True, "reason": "ok"} for q in up["questions"]}
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps(ans))],
                usage=SimpleNamespace(input_tokens=100, output_tokens=50),
            )
        levels_efforts_seen.append(
            (str(kwargs.get("model")), (kwargs.get("output_config") or {}).get("effort"))
        )
        return SimpleNamespace(
            stop_reason="max_tokens",
            content=[],
            usage=SimpleNamespace(input_tokens=500, output_tokens=2000),
        )

    rc_none, rep_none, out_none = runner.run_levels_mode(
        lvl_pool,
        client=SimpleNamespace(messages=SimpleNamespace(create=_levels_all_cutoff)),
        call_day=date(2025, 6, 15),
    )
    assert rc_none == 1
    assert rep_none["completed_levels"] == 0
    assert len(rep_none["rows"]) == 5
    assert all(not r["complete"] for r in rep_none["rows"])
    assert out_none.count("complete=no") == 5
    assert "eval_levels_none_completed completed=0 of 5" in out_none
    assert (STRONGEST_MODEL, "max") in levels_efforts_seen
    assert (STRONGEST_MODEL, "high") in levels_efforts_seen


def test_call209_stream_preserves_message_delta_advisor_usage_and_settle(monkeypatch, caplog):
    import anthropic
    from app.services.llm_models import MODELS, extract_advisor_iteration_tokens
    from app.utils.guess_daily_writer import _anthropic_http_lib

    def _sse_payload(body_json: str, *, include_advisor_blocks: bool = False) -> bytes:
        events: list[str] = [
            f"event: message_start\ndata: {json.dumps({'type': 'message_start', 'message': {'id': 'msg_call209', 'type': 'message', 'role': 'assistant', 'model': CLAUDE_SONNET_MODEL, 'content': [], 'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 100, 'output_tokens': 0}}})}\n\n",
        ]
        idx = 0
        if include_advisor_blocks:
            events.append(
                f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': idx, 'content_block': {'type': 'server_tool_use', 'id': 'srvtoolu_1', 'name': 'advisor', 'input': {}}})}\n\n"
            )
            events.append(
                f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n"
            )
            idx += 1
            events.append(
                f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': idx, 'content_block': {'type': 'advisor_tool_result', 'tool_use_id': 'srvtoolu_1', 'content': {'type': 'advisor_result', 'text': 'Focus on clarity.'}}})}\n\n"
            )
            events.append(
                f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n"
            )
            idx += 1
        events.extend(
            [
                f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': idx, 'content_block': {'type': 'text', 'text': ''}})}\n\n",
                f"event: content_block_delta\ndata: {json.dumps({'type': 'content_block_delta', 'index': idx, 'delta': {'type': 'text_delta', 'text': body_json}})}\n\n",
                f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n",
                f"event: message_delta\ndata: {json.dumps({'type': 'message_delta', 'delta': {'stop_reason': 'end_turn', 'stop_sequence': None}, 'usage': {'input_tokens': 1000, 'output_tokens': 250, 'server_tool_use': {'advisor_requests': 1 if include_advisor_blocks else 0, 'web_fetch_requests': 0, 'web_search_requests': 0}, 'iterations': [{'type': 'advisor_message', 'input_tokens': 220, 'output_tokens': 90, 'model': STRONGEST_MODEL}]}})}\n\n",
                "event: message_stop\ndata: {\"type\": \"message_stop\"}\n\n",
            ]
        )
        return "".join(events).encode("utf-8")

    plan_json = json.dumps(
        {
            "plan": {
                "easy": [{"kind": "side", "market_id": 1, "outcome_name": "Yes", "reason": "a"}],
                "medium": [],
                "hard": [],
            }
        }
    )
    cards_json = json.dumps({"cards": [{"kind": "side", "market_id": 1}]})
    http_lib = _anthropic_http_lib()

    def _transport(request):
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][-1]["content"])
        stage = user_payload.get("stage", "write")
        if stage == "choose":
            raw = _sse_payload(plan_json, include_advisor_blocks=False)
        else:
            raw = _sse_payload(cards_json, include_advisor_blocks=bool(body.get("tools")))
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=raw,
        )

    sdk_client = anthropic.Anthropic(
        api_key="sk-test-call209",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_transport)),
        max_retries=0,
    )

    # 1) Direct stream call returns usage.iterations and settles advisor cost into ledger + JobBudget.
    ledger = MemoryBudgetLedger()
    set_ledger(ledger)
    jb = JobBudget(5.0)
    res = complete_chat_detailed(
        "guess_daily_writer",
        sdk_client,
        messages=[
            {"role": "system", "content": "Brief"},
            {"role": "user", "content": json.dumps({"stage": "advisor_smoke"})},
        ],
        max_output_tokens=1024,
        temperature=0.0,
        job_budget=jb,
        today=date(2025, 6, 15),
        stream=True,
        model_override=CLAUDE_SONNET_MODEL,
        effort_override=None,
        tools=[
            {
                "type": "advisor_20260301",
                "name": "advisor",
                "model": STRONGEST_MODEL,
                "max_uses": 1,
                "max_tokens": 1024,
            }
        ],
        extra_headers={"anthropic-beta": "advisor-tool-2026-03-01"},
        response_format={"type": "json_object"},
    )
    assert extract_advisor_iteration_tokens(res.response.usage) == (220, 90)
    exec_spec = MODELS[CLAUDE_SONNET_MODEL]
    adv_spec = MODELS[STRONGEST_MODEL]
    exec_only_cost = (1000 * exec_spec.input_per_m + 250 * exec_spec.output_per_m) / 1_000_000
    adv_cost = (220 * adv_spec.input_per_m + 90 * adv_spec.output_per_m) / 1_000_000
    expected_total = exec_only_cost + adv_cost
    assert res.cost_usd == pytest.approx(expected_total)
    assert res.cost_usd > exec_only_cost
    assert jb.spent_usd == pytest.approx(expected_total)

    # 2) Smoke runner prints advisor_in=220 advisor_out=90 from the real SDK stream response.
    monkeypatch.setenv(runner.EVALS_ANTHROPIC_API_KEY_ENV, "sk-test-call209")
    pool = {
        "target_day": "2025-06-16",
        "candidates": [
            {
                "id": 1,
                "t": "Sports",
                "cat": "basketball",
                "q": "Team A wins 2025 title?",
                "end": "2025-07-15",
                "o": [["Yes", 60], ["No", 40]],
            }
        ],
    }
    rc, rows, out = runner.run_smoke_mode(
        pool,
        step="easy",
        client=sdk_client,
        call_day=date(2025, 6, 15),
    )
    assert rc == 0
    adv_rows = [r for r in rows if r.get("stage") == "advisor_smoke"]
    assert len(adv_rows) == 1
    assert adv_rows[0]["advisor_input_tokens"] == 220
    assert adv_rows[0]["advisor_output_tokens"] == 90
    assert "advisor_in=220 advisor_out=90" in out

    # 3) If setting usage or an extra key fails, emit explicit warning instead of silently dropping it.
    from app.services.llm_request import _merge_stream_delta_usage

    class _FrozenUsage:
        iterations = None

        def __setattr__(self, name: str, value: object) -> None:
            raise AttributeError("immutable usage")

    class _FrozenResponse:
        usage = None

        def __setattr__(self, name: str, value: object) -> None:
            raise AttributeError("immutable response")

    delta_usage = {"iterations": [{"type": "advisor_message", "input_tokens": 220, "output_tokens": 90}]}
    with caplog.at_level("WARNING", logger="app.services.llm_request"):
        _merge_stream_delta_usage(SimpleNamespace(usage=_FrozenUsage()), delta_usage)
        _merge_stream_delta_usage(_FrozenResponse(), delta_usage)

    warnings = [r.getMessage() for r in caplog.records if "llm_stream_usage_carry_failed" in r.getMessage()]
    assert any("key=iterations err=AttributeError" in w for w in warnings)
    assert any("key=usage err=AttributeError" in w for w in warnings)
