"""Guard tests for tools/admin/growth_read.py (#14563)."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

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
