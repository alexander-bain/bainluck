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


def test_answers_export_preserves_first_answered_at_on_ordinary_revisions_16314() -> None:
    """Guard for Checker #16314#issuecomment-8003386847: ordinary revisions keep first_answered_at."""
    t0 = datetime(2025, 4, 1, 12, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2025, 4, 1, 12, 1, 0, tzinfo=timezone.utc)
    t2 = datetime(2025, 4, 1, 12, 2, 0, tzinfo=timezone.utc)
    t0_utc = t0.isoformat()
    t1_utc = t1.isoformat()
    t2_utc = t2.isoformat()

    batch = "label-triage-export-test-16314"
    other_batch = "label-triage-other-test-16314"
    maya = "maya-export-16314"
    devon = "devon-export-16314"

    rows = [
        # Maya: ordinary choice revision + retry of same edit at T1
        SimpleNamespace(
            id=1, slate_id=batch, item_key="ord-choice", surface="label_triage",
            grade="shareable", note="initial", graded_at=t0, grader=maya,
        ),
        SimpleNamespace(
            id=2, slate_id=batch, item_key="ord-choice", surface="label_triage",
            grade="neither", note="changed", graded_at=t1, grader=maya,
        ),
        SimpleNamespace(
            id=3, slate_id=batch, item_key="ord-choice", surface="label_triage",
            grade="neither", note="changed", graded_at=t1, grader=maya,
        ),
        # Maya: note-only edit at T1
        SimpleNamespace(
            id=4, slate_id=batch, item_key="ord-note", surface="label_triage",
            grade="interesting", note="first note", graded_at=t0, grader=maya,
        ),
        SimpleNamespace(
            id=5, slate_id=batch, item_key="ord-note", surface="label_triage",
            grade="interesting", note="edited note", graded_at=t1, grader=maya,
        ),
        # Maya: two successive revisions T0 -> T1 -> T2
        SimpleNamespace(
            id=6, slate_id=batch, item_key="ord-multi", surface="label_triage",
            grade="shareable", note="v1", graded_at=t0, grader=maya,
        ),
        SimpleNamespace(
            id=7, slate_id=batch, item_key="ord-multi", surface="label_triage",
            grade="interesting", note="v2", graded_at=t1, grader=maya,
        ),
        SimpleNamespace(
            id=8, slate_id=batch, item_key="ord-multi", surface="label_triage",
            grade="neither", note="v3", graded_at=t2, grader=maya,
        ),
        # Maya: unchanged control
        SimpleNamespace(
            id=9, slate_id=batch, item_key="ord-unchanged", surface="label_triage",
            grade="interesting", note="steady", graded_at=t0, grader=maya,
        ),
        # Maya: check control keeps first answer and first time
        SimpleNamespace(
            id=10, slate_id=batch, item_key="chk-control-1", surface="label_triage",
            grade="shareable", note="chk-first", graded_at=t0, grader=maya,
        ),
        SimpleNamespace(
            id=11, slate_id=batch, item_key="chk-control-1", surface="label_triage",
            grade="neither", note="chk-second", graded_at=t1, grader=maya,
        ),
        # Devon: second grader in same batch + check control
        SimpleNamespace(
            id=12, slate_id=batch, item_key="ord-choice", surface="label_triage",
            grade="interesting", note="devon-init", graded_at=t0, grader=devon,
        ),
        SimpleNamespace(
            id=13, slate_id=batch, item_key="ord-choice", surface="label_triage",
            grade="shareable", note="devon-rev", graded_at=t1, grader=devon,
        ),
        SimpleNamespace(
            id=14, slate_id=batch, item_key="chk-control-1", surface="label_triage",
            grade="neither", note="devon-chk-first", graded_at=t0, grader=devon,
        ),
        SimpleNamespace(
            id=15, slate_id=batch, item_key="chk-control-1", surface="label_triage",
            grade="shareable", note="devon-chk-second", graded_at=t1, grader=devon,
        ),
        # Maya row in another batch to verify batch filtering
        SimpleNamespace(
            id=16, slate_id=other_batch, item_key="ord-choice", surface="label_triage",
            grade="shareable", note="other-init", graded_at=t0, grader=maya,
        ),
        SimpleNamespace(
            id=17, slate_id=other_batch, item_key="ord-choice", surface="label_triage",
            grade="neither", note="other-rev", graded_at=t2, grader=maya,
        ),
    ]

    app = FastAPI()
    app.include_router(admin_ranking_eval.router, prefix="/api")

    @app.middleware("http")
    async def _inject_owner(request, call_next):
        setattr(request.state, ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "owner")
        setattr(request.state, ACCOUNT_ADMIN_STATE_ATTR, "owner@example.com")
        setattr(request.state, ACCOUNT_USER_ID_STATE_ATTR, 1)
        return await call_next(request)

    class _FilterAwareFakeDB:
        async def execute(self, stmt, *_args, **_kwargs):
            compiled = stmt.compile()
            params = compiled.params
            filtered = list(rows)
            for key, value in params.items():
                if key.startswith("lower_"):
                    filtered = [r for r in filtered if r.grader.lower() == str(value).lower()]
                elif key.startswith("slate_id_"):
                    filtered = [r for r in filtered if r.slate_id == value]
            filtered.sort(key=lambda r: (r.graded_at, r.id))
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: filtered)
            )

    async def _override_db():
        yield _FilterAwareFakeDB()

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    filters = [
        ({"grader": maya, "batch_id": batch}, 5),
        ({"grader": maya}, 6),
        ({"batch_id": batch}, 7),
        ({}, 8),
    ]
    for params, expected_count in filters:
        res = client.get("/api/admin/ranking/label/answers-export", params=params)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["count"] == expected_count, f"{params}: {body}"
        by_key = {(r["set"], r["grader"], r["item_key"]): r for r in body["rows"]}

        # Maya's revised choice + retry
        choice = by_key[(batch, maya, "ord-choice")]
        assert choice["answer"] == "drop"
        assert choice["note"] == "changed"
        assert choice["answered_at"] == t1_utc
        assert choice["time"] == t1.isoformat()
        assert choice["first_answered_at"] == t0_utc

        # Maya's note-only edit
        note_row = by_key[(batch, maya, "ord-note")]
        assert note_row["answer"] == "fix"
        assert note_row["note"] == "edited note"
        assert note_row["answered_at"] == t1_utc
        assert note_row["time"] == t1.isoformat()
        assert note_row["first_answered_at"] == t0_utc

        # Maya's two successive revisions
        multi = by_key[(batch, maya, "ord-multi")]
        assert multi["answer"] == "drop"
        assert multi["note"] == "v3"
        assert multi["answered_at"] == t2_utc
        assert multi["time"] == t2.isoformat()
        assert multi["first_answered_at"] == t0_utc

        # Unchanged control
        unchanged = by_key[(batch, maya, "ord-unchanged")]
        assert unchanged["answer"] == "fix"
        assert unchanged["answered_at"] == t0_utc
        assert unchanged["first_answered_at"] == t0_utc

        # Check control preserves first answer and first time
        chk_maya = by_key[(batch, maya, "chk-control-1")]
        assert chk_maya["answer"] == "keep"
        assert chk_maya["note"] == "chk-first"
        assert chk_maya["answered_at"] == t0_utc
        assert chk_maya["first_answered_at"] == t0_utc

        if "batch_id" not in params:
            other = by_key[(other_batch, maya, "ord-choice")]
            assert other["answer"] == "drop"
            assert other["answered_at"] == t2_utc
            assert other["first_answered_at"] == t0_utc

        if "grader" not in params:
            devon_choice = by_key[(batch, devon, "ord-choice")]
            assert devon_choice["answer"] == "keep"
            assert devon_choice["answered_at"] == t1_utc
            assert devon_choice["first_answered_at"] == t0_utc

            devon_chk = by_key[(batch, devon, "chk-control-1")]
            assert devon_chk["answer"] == "drop"
            assert devon_chk["answered_at"] == t0_utc
            assert devon_chk["first_answered_at"] == t0_utc
