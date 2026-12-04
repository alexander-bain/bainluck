"""#14671 Group 4 guard: reader-facing clocks end with 'PT' across covered files."""

from __future__ import annotations

import ast
import re
from datetime import datetime, timezone
from pathlib import Path

from app.routes.tournaments import REGISTERED_TOURNAMENTS
from app.tasks.daily_digest import _format_digest_pt
from app.utils.grouping_captions import format_observed_at_label

REPO_ROOT = Path(__file__).resolve().parents[2]

COVERED_CLOCK_FILES: tuple[str, ...] = (
    "backend/app/routes/tournaments.py",
    "backend/app/tasks/daily_digest.py",
    "backend/app/utils/grouping_captions.py",
)

NON_PT_ZONE_RE = re.compile(r"\b(?:ET|EST|EDT|UTC|GMT|CT|CST|CDT|MT|MST|MDT)\b")


def test_tournaments_draw_release_labels_end_with_pt():
    for slug, cfg in REGISTERED_TOURNAMENTS.items():
        label = cfg.get("draw_release_label")
        if label:
            assert label.endswith(" PT"), f"{slug} draw_release_label must end with ' PT': {label!r}"
            assert not NON_PT_ZONE_RE.search(label), f"{slug} draw_release_label leaks non-PT zone: {label!r}"


def test_format_observed_at_label_uses_pacific_time_with_pt_suffix():
    assert format_observed_at_label("2026-11-09T20:25:00Z") == "as of Nov 09, 12:25 PM PT"
    assert format_observed_at_label("2026-08-27T16:00:00Z") == "as of Aug 27, 9:00 AM PT"


def test_daily_digest_resolves_formatter_uses_pacific_time_with_pt_suffix():
    assert _format_digest_pt(datetime(2026, 11, 9, 20, 25, tzinfo=timezone.utc)) == "Nov 09, 12:25 PM PT"
    assert _format_digest_pt(datetime(2026, 8, 27, 16, 0)) == "Aug 27, 9:00 AM PT"
    assert _format_digest_pt(None) == "soon"


def test_covered_files_have_no_reader_facing_non_pt_zone_literals():
    hits: list[str] = []
    for repo_rel in COVERED_CLOCK_FILES:
        source = (REPO_ROOT / repo_rel).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=repo_rel)
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                setattr(child, "_parent", parent)
                if isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    setattr(child, "_scope_parent", parent)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            parent = getattr(node, "_parent", None)
            if (
                isinstance(parent, ast.Expr)
                and isinstance(getattr(parent, "_scope_parent", None), (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and getattr(parent._scope_parent, "body", [None])[0] is parent
            ):
                continue
            val = node.value
            if val in {"UTC", "+00:00", "timezone.utc"} or "%H:%M UTC" not in val and val.endswith("Z"):
                continue
            if NON_PT_ZONE_RE.search(val):
                hits.append(f"{repo_rel}:{node.lineno}: {val!r}")
    assert not hits, "Non-PT zone strings remain in Group 4 files:\n" + "\n".join(hits)
