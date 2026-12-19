"""#14875: verdict contract and Celery enforcement for enrich_discover_llm_metadata."""

import inspect

import pytest

from app.utils.task_verdict import (
    COMPLETE,
    ENFORCED_TASKS,
    FAILED,
    PARTIAL,
    UNKNOWN,
    TaskFailedVerdictError,
    raise_if_failed_verdict,
    verdict_for,
)


def test_enrich_discover_llm_is_enrolled():
    assert "enrich_discover_llm" in ENFORCED_TASKS


@pytest.mark.parametrize(
    ("summary", "expected_verdict"),
    [
        (
            {
                "processed": 10,
                "generated": 10,
                "skipped_fresh": 5,
                "errors": 0,
                "terminal": "complete",
            },
            COMPLETE,
        ),
        (
            {
                "processed": 0,
                "generated": 0,
                "skipped_fresh": 25,
                "errors": 0,
                "terminal": "complete",
                "reason": "no_stale_candidates",
            },
            COMPLETE,
        ),
        (
            {
                "processed": 10,
                "generated": 8,
                "skipped_fresh": 0,
                "errors": 2,
                "terminal": "partial",
                "reason": "errors:2/10",
            },
            PARTIAL,
        ),
        (
            {
                "processed": 125,
                "generated": 0,
                "skipped_fresh": 69,
                "errors": 125,
                "terminal": "failed",
                "reason": "zero_generated",
            },
            FAILED,
        ),
        (
            {
                "skipped": True,
                "terminal": "skipped",
                "reason": "openai_unavailable",
            },
            UNKNOWN,
        ),
    ],
)
def test_verdict_classification_for_discover_llm(summary, expected_verdict):
    verdict = verdict_for("enrich_discover_llm", summary)
    assert verdict.verdict == expected_verdict
    assert verdict.authoritative is True


def test_celery_wrapper_raises_on_failed_verdict(monkeypatch):
    import app.tasks as tasks_mod
    from app.tasks import enrich_discover_llm_metadata as celery_task
    from app.tasks import enrich_markets

    async def fake_enrich(limit: int = 100):
        return {
            "processed": 5,
            "generated": 0,
            "skipped_fresh": 0,
            "errors": 5,
            "terminal": "failed",
            "reason": "zero_generated",
        }

    def fake_tracked_run(task_name, coro):
        assert task_name == "enrich_discover_llm"
        coro.close()
        return {
            "processed": 5,
            "generated": 0,
            "skipped_fresh": 0,
            "errors": 5,
            "terminal": "failed",
            "reason": "zero_generated",
        }

    monkeypatch.setattr(enrich_markets, "_enrich_discover_llm_metadata_task_result", fake_enrich)
    monkeypatch.setattr(tasks_mod, "_tracked_run", fake_tracked_run)

    with pytest.raises(TaskFailedVerdictError, match="terminal:failed"):
        celery_task(limit=5)


@pytest.mark.asyncio
async def test_task_result_adapter_translates_skipped_client(monkeypatch):
    from app.services import llm
    from app.tasks.enrich_markets import _enrich_discover_llm_metadata_task_result

    monkeypatch.setattr(llm, "_get_client", lambda: None)
    result = await _enrich_discover_llm_metadata_task_result(limit=1)
    assert result == {"skipped": True, "terminal": "skipped", "reason": "openai_unavailable"}
    assert verdict_for("enrich_discover_llm", result).verdict == UNKNOWN


def test_enrich_discover_llm_metadata_does_not_write_story_key():
    import ast
    import textwrap
    from app.tasks import enrich_markets

    src = textwrap.dedent(inspect.getsource(enrich_markets.enrich_discover_llm_metadata))
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                assert kw.arg != "story_key"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert node.value != "story_key"
