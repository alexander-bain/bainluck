"""Guard test for 833: B: /api/admin/ranking/label/batch/{batch_id} on read-only allowlist."""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path

import pytest


def _load_readonly_read():
    path = Path(__file__).resolve().parents[2] / "tools" / "admin" / "readonly_read.py"
    spec = importlib.util.spec_from_file_location("readonly_read", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_readonly_allowlist_permits_label_batch_get_only() -> None:
    rr = _load_readonly_read()
    address = "/api/admin/ranking/label/batch/label-rodeo-in-play-v1"
    path, query = rr.validate_request(address)
    assert path == address
    assert query == ""
    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.validate_request(address, method="POST")


def test_get_unified_label_batch_uses_readonly_get_db() -> None:
    from app.routes.admin_ranking_eval import get_unified_label_batch
    from app.services import get_db

    sig = inspect.signature(get_unified_label_batch)
    assert sig.parameters["db"].default.dependency is get_db
