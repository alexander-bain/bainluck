"""Guard tests for tools/admin/growth_read.py (#14563)."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "tools" / "admin" / "growth_read.py"


def _load_growth_read():
    spec = importlib.util.spec_from_file_location("growth_read_mod", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["growth_read_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_default_growth_read_has_shares_only_and_no_bare_counts(tmp_path: Path, monkeypatch):
    mod = _load_growth_read()

    # Use distinctive prime counts so any leaked bare count is caught unmistakably.
    funnel = {
        "window_days": 30,
        "start_day": "2026-05-01",
        "end_day": "2026-05-30",
        "doors": [
            {
                "door": "G",
                "totals": {
                    "arrived": 1039,
                    "first_card_answered": 541,
                    "easy_finished": 317,
                    "all_fifteen_finished": 179,
                    "opened_next_day": 89,
                    "opened_within_week": 131,
                    "invite_sent": 67,
                },
            }
        ],
        "campaigns": [
            {
                "campaign": "invite",
                "totals": {
                    "arrived": 41,
                    "first_card_answered": 37,
                    "easy_finished": 37,
                    "all_fifteen_finished": 29,
                    "opened_next_day": 17,
                    "opened_within_week": 23,
                    "invite_sent": 19,
                },
            }
        ],
    }
    ret = {"start_day": "2025-05-31", "end_day": "2026-05-30", "days": 365, "total_count": 353, "rows": []}
    anon = {
        "rows": [
            {"event": "first_open", "count": 197},
            {"event": "first_run_finished", "count": 109},
            {"event": "previous_session_crashed", "count": 43},
        ]
    }

    src = tmp_path / "src"
    src.mkdir()
    (src / "admin-funnel-summary.json").write_text(json.dumps(funnel), encoding="utf-8")
    (src / "guess-admin-return-counts.json").write_text(json.dumps(ret), encoding="utf-8")
    (src / "telemetry-anonymous-counts-summary.json").write_text(json.dumps(anon), encoding="utf-8")

    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["growth_read.py", "--from-dir", str(src), "--out-dir", str(out)])
    assert mod.main() == 0

    default_md = (out / "growth-read.md").read_text(encoding="utf-8")
    assert default_md.splitlines()[0].startswith("Shares-only growth read")
    assert not (out / "growth-read-full.md").exists()

    for leaked_count in (1039, 541, 317, 179, 89, 131, 67, 41, 37, 29, 17, 23, 19, 353, 197, 109, 43):
        assert not re.search(rf"(?<![.\d-]){leaked_count}(?![.\d%-])", default_md), f"Leaked count {leaked_count}"

    assert "over 200" in default_md
    assert "under 50" in default_md
    assert "50 to 200" in default_md
    assert "too few to say" in default_md
    # Campaign `invite` has base 41 (< 50), so its shares must be suppressed as "too few to say".
    invite_line = next(ln for ln in default_md.splitlines() if ln.startswith("| **invite** |"))
    assert "%" not in invite_line
    assert "too few to say" in invite_line

    # With --full, the private full-count file is also written.
    monkeypatch.setattr(
        sys, "argv", ["growth_read.py", "--from-dir", str(src), "--out-dir", str(out), "--full"]
    )
    assert mod.main() == 0
    full_md = (out / "growth-read-full.md").read_text(encoding="utf-8")
    assert "PRIVATE" in full_md.splitlines()[0]
    assert "1039" in full_md


# --- #15588: `--steps` answers one question about named steps -----------------

_STEPS = ["arrived", "tell_app", "tell_email", "tell_none", "board_open"]


def _funnel_with_answers() -> dict:
    # Primes again, so a leaked count cannot hide inside a share.
    web_days = [
        {"day": "2020-05-02", "counts": {"arrived": 211, "tell_app": 53, "tell_email": 29, "tell_none": 7}},
        {"day": "2020-05-01", "counts": {"arrived": 31, "tell_app": 59, "tell_email": 23, "tell_none": 0}},
        {"day": "2020-04-30", "counts": {"arrived": 797}},
    ]
    return {
        "available": True,
        "start_day": "2020-04-03",
        "end_day": "2020-05-02",
        "steps": _STEPS,
        "doors": [
            {
                "door": "G",
                "totals": {"arrived": 1039, "tell_app": 112, "tell_email": 52, "tell_none": 7},
                "per_day": web_days,
            },
            # The app does not send these steps, so its arrivals are not their base.
            {
                "door": "S",
                "totals": {"arrived": 5003, "tell_app": 0},
                "per_day": [{"day": "2020-05-02", "counts": {"arrived": 5003}}],
            },
        ],
        "campaigns": [],
    }


def _run_steps(mod, tmp_path: Path, monkeypatch, funnel: dict, *extra: str) -> tuple[int, Path]:
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    (src / "admin-funnel-summary.json").write_text(json.dumps(funnel), encoding="utf-8")
    out = tmp_path / "out"
    argv = ["growth_read.py", "--from-dir", str(src), "--out-dir", str(out), *extra]
    monkeypatch.setattr(sys, "argv", argv)
    return mod.main(), out


def test_steps_prints_shares_by_day_and_yes_or_no_and_no_bare_count(tmp_path, monkeypatch, capsys):
    mod = _load_growth_read()
    code, out = _run_steps(
        mod, tmp_path, monkeypatch, _funnel_with_answers(),
        "--steps", "tell_app,tell_email,tell_none", "--at-least", "100",
    )
    assert code == 0
    report = (out / "growth-read-steps.md").read_text(encoding="utf-8")
    assert report in capsys.readouterr().out
    lines = report.splitlines()
    assert "| Step | Share of arrived | Share of these steps | At least 100 |" in lines
    # 112, 52 and 7 of 1,039 people who arrived on the website, and of 171 answers.
    assert "| `tell_app` | 10.8% | 65.5% | yes |" in lines
    assert "| `tell_email` | 5.0% | 30.4% | no |" in lines
    assert "| `tell_none` | 0.7% | 4.1% | no |" in lines
    assert "| All of these together | 16.5% | | yes |" in lines
    # Newest first; a day with few newcomers says so; a day with no answer is not listed.
    assert "| 2020-05-02 | over 200 | 25.1% | 13.7% | 3.3% |" in lines
    assert "| 2020-05-01 | under 50 | too few to say | too few to say | too few to say |" in lines
    assert "2020-04-30" not in report
    for leaked in (1039, 5003, 797, 211, 171, 112, 59, 53, 52, 31, 29, 23):
        assert not re.search(rf"(?<![.\d-]){leaked}(?![.\d%-])", report), f"Leaked count {leaked}"
    # The ordinary report is a different question and is not written.
    assert not (out / "growth-read.md").exists()


def test_steps_reads_only_the_funnel_summary(tmp_path, monkeypatch):
    mod = _load_growth_read()
    asked: list[str] = []

    def fake_read(_lane, _issue, path, out_path):
        asked.append(path)
        out_path.write_text(json.dumps(_funnel_with_answers()), encoding="utf-8")

    monkeypatch.setattr(mod, "_run_readonly", fake_read)
    monkeypatch.setattr(sys, "argv", ["growth_read.py", "--out-dir", str(tmp_path), "--steps", "tell_app"])
    assert mod.main() == 0
    assert asked == ["/api/admin/funnel-summary?days=30"]


def test_a_known_step_nobody_tapped_is_a_plain_no(tmp_path, monkeypatch):
    mod = _load_growth_read()
    _, out = _run_steps(mod, tmp_path, monkeypatch, _funnel_with_answers(), "--steps", "board_open")
    report = (out / "growth-read-steps.md").read_text(encoding="utf-8")
    assert "| `board_open` | 0.0% | too few to say | no |" in report
    assert "None of these steps was counted on any day in this window." in report


def test_an_unknown_step_or_an_unread_funnel_never_prints_as_zero(tmp_path, monkeypatch, capsys):
    mod = _load_growth_read()
    with pytest.raises(SystemExit) as misspelled:
        _run_steps(mod, tmp_path, monkeypatch, _funnel_with_answers(), "--steps", "tell_app,tel_email")
    assert misspelled.value.code == 2
    assert "not known: tel_email" in capsys.readouterr().err

    unread = {**_funnel_with_answers(), "available": False, "error": "table_missing"}
    with pytest.raises(SystemExit, match="could not be read \\(table_missing\\)"):
        _run_steps(mod, tmp_path, monkeypatch, unread, "--steps", "tell_app")
    assert not (tmp_path / "out" / "growth-read-steps.md").exists()


def _row(report: str, first: str) -> list[str]:
    """The cells of the table row whose first cell is `first`."""
    line = next(ln for ln in report.splitlines() if ln.startswith(f"| {first} |"))
    return [cell.strip() for cell in line[1:-1].split("|")]


def _one_day(arrived: int, answered: int, by_another_door: int = 5003) -> dict:
    """A window of one day, so the day's row and the window's row have the same input."""

    def door(name: str, counts: dict) -> dict:
        return {"door": name, "totals": counts, "per_day": [{"day": "2020-05-02", "counts": counts}]}

    return {
        "available": True,
        "start_day": "2020-05-02",
        "end_day": "2020-05-02",
        "steps": [*_STEPS, "first_card_answered"],
        "doors": [
            door("G", {"arrived": arrived, "first_card_answered": answered}),
            # This door never sends the step, so its arrivals are not the step's base.
            door("S", {"arrived": by_another_door}),
        ],
        "campaigns": [],
    }


def _render(mod, funnel: dict, steps: list[str], at_least: int = 100) -> str:
    return mod.render_step_shares(funnel=funnel, steps=steps, at_least=at_least, report_day="2020-05-03")


@pytest.mark.parametrize(
    "asked",
    [
        ["first_card_answered"],
        ["arrived", "first_card_answered"],
        ["first_card_answered", "arrived"],
        ["arrived", "first_card_answered", "arrived", "first_card_answered"],
    ],
)
def test_a_day_and_the_window_agree_with_arrived_asked_for_or_not(asked):
    report = _render(_load_growth_read(), _one_day(1038, 519), asked)
    day = dict(zip(_row(report, "Day"), _row(report, "2020-05-02")))
    expected = {"arrived": "100.0%", "first_card_answered": "50.0%"}
    for step in asked:
        assert _row(report, f"`{step}`")[1] == expected[step]
        assert day[f"`{step}`"] == expected[step]
    # Arrivals are the base and not an answer, so one step was asked about.
    assert _row(report, "`first_card_answered`")[2] == "100.0%"
    assert "All of these together" not in report


def test_asking_for_arrived_too_changes_no_other_number():
    mod = _load_growth_read()
    answers = ["tell_app", "tell_email", "tell_none"]
    plain = _render(mod, _funnel_with_answers(), answers)
    with_base = _render(mod, _funnel_with_answers(), ["arrived", *answers])
    assert _row(with_base, "`arrived`") == ["`arrived`", "100.0%", "", "yes"]
    for first in (*(f"`{step}`" for step in answers), "All of these together"):
        assert _row(with_base, first) == _row(plain, first)
    for day in ("2020-05-02", "2020-05-01"):
        cells = _row(with_base, day)
        assert cells[:2] + cells[3:] == _row(plain, day)
    assert "2020-04-30" not in with_base


@pytest.mark.parametrize(
    ("arrived", "answered", "share", "enough"),
    [
        (1038, 99, "9.5%", "no"),
        (1038, 100, "9.6%", "yes"),
        (1038, 101, "9.7%", "yes"),
        (50, 25, "50.0%", "no"),
        (49, 25, "too few to say", "no"),
        (1038, 0, "0.0%", "no"),
        (0, 0, "too few to say", "no"),
    ],
)
def test_the_edges_of_the_threshold_and_of_the_base(arrived, answered, share, enough):
    report = _render(_load_growth_read(), _one_day(arrived, answered, by_another_door=0), ["first_card_answered"])
    row = _row(report, "`first_card_answered`")
    assert (row[1], row[3]) == (share, enough)
    if answered:
        assert _row(report, "2020-05-02")[2] == share
    else:
        assert "None of these steps was counted on any day in this window." in report
    if not arrived:
        assert "base size: **none**" in report


def test_a_threshold_under_one_is_refused_before_anything_is_read(tmp_path, monkeypatch, capsys):
    mod = _load_growth_read()
    monkeypatch.setattr(mod, "_run_readonly", lambda *_args: pytest.fail("read before the threshold was checked"))
    argv = ["growth_read.py", "--out-dir", str(tmp_path / "out"), "--steps", "tell_app", "--at-least", "0"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as refused:
        mod.main()
    assert refused.value.code == 2
    assert "--at-least needs a whole number of 1 or more" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
