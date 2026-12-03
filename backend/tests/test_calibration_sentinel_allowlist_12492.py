"""Tests for Ruling 247: A allowlist entry GET /api/admin/calibration-sentinel/last (#12492)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_ADMIN = REPO_ROOT / "tools" / "admin"

SENTINEL_LAST = "/api/admin/calibration-sentinel/last"
SENTINEL_RUN = "/api/admin/calibration-sentinel/run"


def _load_readonly_read():
    spec = importlib.util.spec_from_file_location(
        "bainluck_readonly_read_12492", TOOLS_ADMIN / "readonly_read.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_readonly_allowlist_permits_calibration_sentinel_last_get() -> None:
    rr = _load_readonly_read()
    path, query = rr.validate_request(SENTINEL_LAST)
    assert path == SENTINEL_LAST
    assert query == ""

    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.validate_request(SENTINEL_LAST, method="POST")

    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.validate_request(SENTINEL_RUN)
