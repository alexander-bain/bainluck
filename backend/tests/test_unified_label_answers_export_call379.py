"""Guard tests for Call 379 item 5: owner-only answers export with item keys."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import admin_ranking_eval
from app.routes.admin_utils import (
    ACCOUNT_ACCESS_LEVEL_STATE_ATTR,
    ACCOUNT_ADMIN_STATE_ATTR,
    ACCOUNT_USER_ID_STATE_ATTR,
)
from app.services import get_db


def _build_client(rows, *, access_level: str | None = "owner") -> TestClient:
    app = FastAPI()
    app.include_router(admin_ranking_eval.router, prefix="/api")

    @app.middleware("http")
    async def _inject_access_level(request, call_next):
        if access_level is not None:
            setattr(request.state, ACCOUNT_ACCESS_LEVEL_STATE_ATTR, access_level)
            setattr(
                request.state, ACCOUNT_ADMIN_STATE_ATTR, f"{access_level}@example.com"
            )
            setattr(
                request.state,
                ACCOUNT_USER_ID_STATE_ATTR,
                1 if access_level == "owner" else 42,
            )
        return await call_next(request)

    class _FakeDB:
        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: list(rows))
            )

    async def _override_db():
        yield _FakeDB()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_call379_item5_answers_export_is_owner_only_and_returns_item_keys(
    monkeypatch,
) -> None:
    rows = [
        SimpleNamespace(
            id=1,
            slate_id="label-triage-daily-2025-01-10",
            item_key="daily:2025-01-10:e1",
            surface="label_triage",
            grade="love",
            graded_at=datetime(2025, 1, 10, 15, 0, tzinfo=timezone.utc),
            grader="owner@example.com",
        ),
        SimpleNamespace(
            id=2,
            slate_id="label-game-cards-v1",
            item_key="rodeo:srv-42",
            surface="label_triage",
            grade="bad",
            graded_at=datetime(2025, 1, 10, 15, 5, tzinfo=timezone.utc),
            grader="owner@example.com",
        ),
        SimpleNamespace(
            id=3,
            slate_id="label-triage-v1",
            item_key="futures:777:a",
            surface="label_triage",
            grade="fine",
            note="Clear title",
            graded_at=datetime(2025, 1, 10, 15, 10, tzinfo=timezone.utc),
            grader="owner@example.com",
        ),
        SimpleNamespace(
            id=4,
            slate_id="label-outside-test-100",
            item_key="discover:real-1",
            surface="label_outside_100",
            grade="love",
            note="Great card",
            graded_at=datetime(2025, 1, 10, 15, 12, tzinfo=timezone.utc),
            grader="owner@example.com",
        ),
    ]

    # Non-owner signed-in account is refused (403)
    non_owner = _build_client(rows, access_level="admin")
    assert non_owner.get("/api/admin/ranking/label/answers-export").status_code == 403

    # Owner signed-in account gets all rows with item keys and game-card metadata
    owner = _build_client(rows, access_level="owner")
    res = owner.get("/api/admin/ranking/label/answers-export?grader=owner@example.com")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["count"] == 4
    r_daily, r_rodeo, r_other, r_outside = body["rows"]
    assert r_daily["set"] == "label-triage-daily-2025-01-10"
    assert r_daily["item_key"] == "daily:2025-01-10:e1"
    assert r_daily["game"] == "daily"
    assert r_daily["day"] == "2025-01-10"
    assert r_daily["card_or_roast"] == "card"
    assert r_daily["served_or_draft"] == "served"

    assert r_rodeo["game"] == "rodeo"
    assert r_rodeo["served_or_draft"] == "served"
    assert r_rodeo["answer"] == "bad"

    assert r_other["item_key"] == "futures:777:a"
    assert r_other["note"] == "Clear title"
    assert "game" not in r_other
    assert r_outside["set"] == "label-outside-test-100"
    assert r_outside["note"] == "Great card"
    assert isinstance(r_outside["answer"], str)

    # Read-only admin token fallback (readonly_read.py) is also accepted when no signed-in account
    monkeypatch.setattr(
        admin_ranking_eval, "_check_admin_secret", lambda *_a, **_kw: True
    )
    ro_client = _build_client(rows, access_level=None)
    assert ro_client.get("/api/admin/ranking/label/answers-export").status_code == 200


def test_call379_item5_outside_100_decodes_by_kind() -> None:
    from app.utils.unified_labeling import (
        BATCH_OUTSIDE_TEST_100,
        get_mixed_batch_items,
    )

    items_by_kind: dict[str, list[str]] = {
        "keep_fix_drop": [],
        "compare_pair": [],
        "grouping_judge": [],
    }
    for it in get_mixed_batch_items(BATCH_OUTSIDE_TEST_100):
        kind = str(it.get("kind") or "")
        ikey = str(it.get("item_key") or "")
        if kind in items_by_kind and ikey and ikey not in items_by_kind[kind]:
            if len(items_by_kind[kind]) < 3:
                items_by_kind[kind].append(ikey)
    assert all(len(keys) == 3 for keys in items_by_kind.values())

    now = datetime(2025, 1, 10, 15, 0, tzinfo=timezone.utc)
    rows = []
    idx = 1
    for kind in ("keep_fix_drop", "compare_pair", "grouping_judge"):
        for grade_idx, grade in enumerate(("shareable", "interesting", "neither")):
            rows.append(
                SimpleNamespace(
                    id=idx,
                    slate_id="label-outside-test-100",
                    item_key=items_by_kind[kind][grade_idx],
                    surface="label_outside_100",
                    grade=grade,
                    note=f"note-{idx}",
                    graded_at=now,
                    grader="owner@example.com",
                )
            )
            idx += 1

    owner = _build_client(rows, access_level="owner")
    res = owner.get("/api/admin/ranking/label/answers-export?grader=owner@example.com")
    assert res.status_code == 200, res.text
    exported = res.json()["rows"]
    assert [(r["kind"], r["answer"]) for r in exported] == [
        ("keep_fix_drop", "keep"),
        ("keep_fix_drop", "fix"),
        ("keep_fix_drop", "drop"),
        ("compare_pair", "a"),
        ("compare_pair", "tie"),
        ("compare_pair", "b"),
        ("grouping_judge", "amazing"),
        ("grouping_judge", "fine"),
        ("grouping_judge", "no"),
    ]
