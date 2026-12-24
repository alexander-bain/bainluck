"""#14644: one cut-off or broken set must not cost the nightly scout its whole reply.

Eight of nine nights staged nothing because the reply was not one whole JSON object. Each
complete set is now read by itself, and the nightly report says why the reply ended and
how many sets were kept and skipped. Every set, town and number here is made up.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.tasks.discover_fun_scout import (
    build_scout_nightly_artifact,
    format_scout_nightly_comment_markdown,
)
from app.utils import discover_fun_scout as scout

NOW = datetime(2020, 1, 15, 9, 0, tzinfo=timezone.utc)


def _set(n: int, **extra) -> dict:
    return {
        "slug": f"harbor-set-{n}",
        "name": f"Harbor Set {n}",
        "kicker": "",
        "member_ids": [n * 10 + 1, n * 10 + 2, n * 10 + 3],
        **extra,
    }


SETS = [_set(1), _set(2, row_answers={"21": "by spring"}), _set(3)]
WHOLE = json.dumps({"sets": SETS})
#: The length limit falls inside the third set.
CUT_OFF = WHOLE[: WHOLE.index("Harbor Set 3") + 6]
#: The second set holds a stray quote mark.
ONE_BAD = WHOLE.replace('"Harbor Set 2"', '"Harbor "Set" 2"')


@pytest.mark.parametrize(
    "reply,slugs,whole,broken",
    [
        (WHOLE, [1, 2, 3], True, 0),
        (f"```json\n{WHOLE}\n```", [1, 2, 3], True, 0),
        ('{"sets": []}', [], True, 0),
        (CUT_OFF, [1, 2], False, 1),
        (f"```json\n{CUT_OFF}", [1, 2], False, 1),
        (ONE_BAD, [1, 3], False, 1),
        (json.dumps(SETS), [1, 2, 3], False, 0),
        ("Here are the sets.", [], False, 0),
        ("", [], False, 0),
        ('{"sets": null}', [], False, 0),
    ],
)
def test_every_complete_set_in_a_reply_is_read(reply, slugs, whole, broken):
    sets, was_whole, skipped = scout._read_proposed_sets(reply)
    assert [s["slug"] for s in sets] == [f"harbor-set-{n}" for n in slugs]
    assert (was_whole, skipped) == (whole, broken)


def _write_sets(monkeypatch, reply: str, stop_reason: str):
    monkeypatch.setattr(
        scout,
        "complete_chat_detailed",
        lambda *_a, **_k: SimpleNamespace(
            response=SimpleNamespace(
                content=[SimpleNamespace(type="text", text=reply)],
                stop_reason=stop_reason,
            ),
            model="made-up-model",
            cost_usd=0.0,
        ),
    )
    status: dict = {}
    proposals, _model, _cost = scout.run_scout_set_writing_pass(
        [],
        {},
        [],
        anthropic_client=object(),
        approved_examples=[],
        parse_status=status,
        now=NOW,
    )
    return proposals, status


def test_a_cut_off_reply_still_proposes_its_complete_sets(monkeypatch):
    proposals, status = _write_sets(monkeypatch, CUT_OFF, "max_tokens")
    assert [p.slug for p in proposals] == ["harbor-set-1", "harbor-set-2"]
    assert proposals[1].member_ids == (21, 22, 23)
    assert status == {
        "parse_failed": True,
        "stop_reason": "max_tokens",
        "raw_chars": len(CUT_OFF),
        "broken_sets": 1,
        "content_block_types": ["text"],
        "thinking_chars": 0,
        "input_tokens": None,
        "output_tokens": None,
    }


def test_a_thinking_only_reply_reports_shape_without_leaking_text(monkeypatch):
    secret_thinking = "private reasoning text that must never leave the parser"
    monkeypatch.setattr(
        scout,
        "complete_chat_detailed",
        lambda *_a, **_k: SimpleNamespace(
            response=SimpleNamespace(
                content=[
                    SimpleNamespace(type="thinking", thinking=secret_thinking),
                    SimpleNamespace(type="redacted_thinking"),
                ],
                stop_reason="max_tokens",
                usage=SimpleNamespace(input_tokens=12345, output_tokens=16000),
            ),
            model="made-up-model",
            cost_usd=0.0,
        ),
    )
    status: dict = {}
    proposals, _model, _cost = scout.run_scout_set_writing_pass(
        [],
        {},
        [],
        anthropic_client=object(),
        approved_examples=[],
        parse_status=status,
        now=NOW,
    )
    assert proposals == []
    assert status == {
        "parse_failed": True,
        "stop_reason": "max_tokens",
        "raw_chars": 0,
        "broken_sets": 0,
        "content_block_types": ["thinking", "redacted_thinking"],
        "thinking_chars": len(secret_thinking),
        "input_tokens": 12345,
        "output_tokens": 16000,
    }
    line = _sets_line(
        proposed_set_count=0,
        set_writing_parse_failed=True,
        set_writing_stop_reason=status["stop_reason"],
        set_writing_raw_chars=status["raw_chars"],
        set_writing_broken_sets=status["broken_sets"],
        set_writing_content_block_types=status["content_block_types"],
        set_writing_thinking_chars=status["thinking_chars"],
        set_writing_input_tokens=status["input_tokens"],
        set_writing_output_tokens=status["output_tokens"],
    )
    assert secret_thinking not in line
    assert line == (
        "- **Sets:** answer empty (no output text) · passed `0` · refused `0` · staged `0` · "
        "stop reason `max_tokens` (cut off at the length limit) · reply length `0` characters · "
        "blocks `thinking, redacted_thinking` · thinking length "
        f"`{len(secret_thinking)}` characters · tokens `12345` in / `16000` out"
    )


def test_empty_and_partial_and_non_empty_unreadable_are_distinct():
    # Empty reply with zero characters is labeled empty, not merely unreadable.
    assert _sets_line(
        proposed_set_count=0,
        set_writing_parse_failed=True,
        set_writing_stop_reason="end_turn",
        set_writing_raw_chars=0,
        set_writing_content_block_types=["text"],
        set_writing_thinking_chars=0,
    ) == (
        "- **Sets:** answer empty (no output text) · passed `0` · refused `0` · staged `0` · "
        "stop reason `end_turn` · reply length `0` characters · blocks `text` · "
        "thinking length `0` characters"
    )
    # Cut off inside the first set (0 complete, 1 broken) still reads as partly unreadable.
    assert _sets_line(
        proposed_set_count=0,
        set_writing_parse_failed=True,
        set_writing_stop_reason="max_tokens",
        set_writing_raw_chars=44,
        set_writing_broken_sets=1,
    ) == (
        "- **Sets:** answer partly unreadable · read `0` complete sets · skipped `1` broken · "
        "passed `0` · refused `0` · staged `0` · stop reason `max_tokens` "
        "(cut off at the length limit) · reply length `44` characters"
    )
    # Non-empty reply with zero complete and zero broken sets stays answer unreadable.
    assert _sets_line(
        proposed_set_count=0,
        set_writing_parse_failed=True,
        set_writing_stop_reason="end_turn",
        set_writing_raw_chars=14,
        set_writing_broken_sets=0,
    ) == (
        "- **Sets:** answer unreadable (parse failed) · passed `0` · refused `0` · staged `0` · "
        "stop reason `end_turn` · reply length `14` characters"
    )
    # Untrusted block type strings are normalized away before entering the report.
    assert _sets_line(
        proposed_set_count=0,
        set_writing_parse_failed=True,
        set_writing_raw_chars=0,
        set_writing_content_block_types=["@bad", "thinking"],
    ) == (
        "- **Sets:** answer empty (no output text) · passed `0` · refused `0` · staged `0` · "
        "reply length `0` characters · blocks `thinking`"
    )


def test_dict_block_and_bool_usage_diagnostics_are_handled_safely():
    diag = scout._summarize_response_diagnostics(
        SimpleNamespace(
            content=[
                {"type": "thinking", "thinking": "abc"},
                {"type": "123-bad", "text": "ignored"},
            ],
            usage={"input_tokens": True, "output_tokens": 42},
        )
    )
    assert diag == {
        "content_block_types": ["thinking", "other"],
        "thinking_chars": 3,
        "input_tokens": None,
        "output_tokens": 42,
    }


def _sets_line(**fields) -> str:
    artifact = build_scout_nightly_artifact(
        {
            "validated_sets": [],
            "rejected_sets": [],
            "verified_singles": [],
            "licence_state": scout.ScoutLicenceState().to_dict(),
            **fields,
        },
        run_now=NOW,
    )
    report = format_scout_nightly_comment_markdown(artifact)
    (line,) = [row for row in report.splitlines() if row.startswith("- **Sets:**")]
    return line


def test_the_report_says_why_the_reply_ended_and_what_was_kept():
    assert _sets_line(
        proposed_set_count=17,
        set_writing_parse_failed=True,
        set_writing_stop_reason="max_tokens",
        set_writing_raw_chars=41200,
        set_writing_broken_sets=1,
    ) == (
        "- **Sets:** answer partly unreadable · read `17` complete sets · skipped `1` broken · "
        "passed `0` · refused `0` · staged `0` · stop reason `max_tokens` "
        "(cut off at the length limit) · reply length `41200` characters"
    )
    assert _sets_line(
        proposed_set_count=0,
        set_writing_parse_failed=True,
        set_writing_stop_reason="end_turn",
        set_writing_raw_chars=0,
    ) == (
        "- **Sets:** answer empty (no output text) · passed `0` · refused `0` · staged `0` · "
        "stop reason `end_turn` · reply length `0` characters"
    )
    assert _sets_line(proposed_set_count=22, set_writing_stop_reason="end_turn") == (
        "- **Sets:** proposed `22` · passed `0` · refused `0` · staged `0` · "
        "stop reason `end_turn`"
    )
