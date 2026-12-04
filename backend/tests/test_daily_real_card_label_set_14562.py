"""Tests for #14562 (604: A) Item 1: daily real-card label set, no-repeat, hidden checks, and category limits."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, defer, sessionmaker

from app.main import app
from app.models.models import RankingGrade, RankingSlateSnapshot, User
from app.routes import admin_utils
from app.services import get_db, get_db_rw
from app.utils import daily_label_set


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session, *, defer_missing_categories_col: bool = False):
        self._s = sync_session
        self._defer_missing_categories_col = defer_missing_categories_col

    async def execute(self, statement, params=None):
        if (
            self._defer_missing_categories_col
            and hasattr(statement, "column_descriptions")
            and any(desc.get("entity") is User for desc in statement.column_descriptions)
        ):
            statement = statement.options(defer(User.label_allowed_categories))
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    def add(self, obj):
        self._s.add(obj)

    async def commit(self):
        self._s.commit()

    async def refresh(self, obj):
        self._s.refresh(obj)


def _make_futures_cand(idx: int, *, cat: str, title: str | None = None) -> dict:
    item_key = f"futures:{1000 + idx}"
    return {
        "item_key": item_key,
        "type": "futures",
        "title": title or f"Market {idx} ({cat})",
        "category": cat,
        "score": float(100 - idx),
        "card": {
            "type": "futures",
            "headline": f"Leader at {55 + (idx % 10)}%",
            "data": {
                "id": 1000 + idx,
                "name": title or f"Market {idx} ({cat})",
                "llm_sport_category": cat,
                "sport_name": cat.title(),
                "sources": ["kalshi"],
                "resolution_date": "2027-06-30",
                "top_outcomes": [
                    {"name": "Yes", "probability": 0.62, "rendered_percent": 62},
                    {"name": "No", "probability": 0.38, "rendered_percent": 38},
                ],
            },
        },
    }


def _make_discover_slate(day_iso: str, *, cats: list[str] | None = None) -> RankingSlateSnapshot:
    cats_cycle = cats or ["sports", "politics", "economics", "entertainment", "tech", "culture", "weather"]
    cands = [
        _make_futures_cand(i, cat=cats_cycle[(i - 1) % len(cats_cycle)])
        for i in range(1, 31)
    ]
    return RankingSlateSnapshot(
        id=f"slate-row-{day_iso}",
        surface="discover",
        slate_id=f"slate-{day_iso}",
        captured_at=datetime.strptime(day_iso, "%Y-%m-%d").replace(hour=15, tzinfo=timezone.utc),
        ranker_version="v1",
        served_order=[c["item_key"] for c in cands],
        candidates=cands,
        summary={"served_count": len(cands), "candidate_count": len(cands)},
    )


def _setup_db(*, add_categories_column: bool = True):
    engine = create_engine("sqlite:///:memory:")
    for tbl in (User.__table__, RankingSlateSnapshot.__table__, RankingGrade.__table__):
        tbl.create(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = SessionLocal()

    owner = User(
        id=1,
        firebase_uid="uid-owner",
        email="owner@example.com",
        display_name="Owner Account",
        access_level="owner",
    )
    helper_a = User(
        id=501,
        firebase_uid="uid-helper-a",
        email="casey@example.com",
        display_name="Casey Rivera",
        access_level="labeler",
    )
    helper_b = User(
        id=502,
        firebase_uid="uid-helper-b",
        email="taylor@example.com",
        display_name="Taylor Brooks",
        access_level="labeler",
    )
    sync_db.add_all([owner, helper_a, helper_b])
    sync_db.commit()

    with engine.begin() as conn:
        cols = {str(r[1]) for r in conn.exec_driver_sql("PRAGMA table_info(users)").fetchall()}
        has_col = "label_allowed_categories" in cols
        if add_categories_column and not has_col:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN label_allowed_categories TEXT")
        elif not add_categories_column and has_col:
            conn.exec_driver_sql("ALTER TABLE users DROP COLUMN label_allowed_categories")

    return sync_db, owner, helper_a, helper_b


def _install_auth_and_db(
    monkeypatch,
    sync_db: Session,
    users_by_tok: dict[str, User],
    *,
    defer_missing_categories_col: bool = False,
):
    async def _override_db():
        yield _AsyncSessionAdapter(
            sync_db, defer_missing_categories_col=defer_missing_categories_col
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    async def _fake_resolve(request, db=None):
        auth = request.headers.get("Authorization") or ""
        tok = auth.split(" ", 1)[1].strip() if auth.lower().startswith("bearer ") else ""
        user = users_by_tok.get(tok)
        if user is None:
            return None
        return int(user.id), user.email, user.access_level, user.display_name or ""

    monkeypatch.setattr(admin_utils, "_resolve_account_identity", _fake_resolve)


def _freeze_clock(monkeypatch, now_dt: datetime):
    day_str = now_dt.strftime("%Y-%m-%d")
    monkeypatch.setattr(daily_label_set, "utc_now", lambda: now_dt)
    monkeypatch.setattr(daily_label_set, "today_daily_date_str", lambda now=None: day_str)
    monkeypatch.setattr("app.routes.admin_ranking_eval.today_daily_date_str", lambda now=None: day_str)


@pytest.mark.asyncio
async def test_daily_set_cut_no_repeat_and_hidden_checks(monkeypatch) -> None:
    sync_db, owner, helper_a, helper_b = _setup_db(add_categories_column=True)
    sync_db.add(_make_discover_slate("2025-01-14"))
    sync_db.add(_make_discover_slate("2025-01-15"))
    sync_db.commit()

    _freeze_clock(monkeypatch, datetime(2025, 1, 15, 16, 0, tzinfo=timezone.utc))

    _install_auth_and_db(
        monkeypatch,
        sync_db,
        {"tok-owner": owner, "tok-a": helper_a, "tok-b": helper_b},
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. Batches list puts today's daily Discover set first (15 real + 4 hidden checks = 19)
            r_list = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_list.status_code == 200
            batches = r_list.json()["batches"]
            assert batches[0]["batch_id"] == "label-triage-daily-2025-01-15"
            assert batches[0]["total_items"] == 19
            assert batches[0]["example_count"] == 5

            # 2. Fetch batch payload: checks never revealed early!
            r_batch = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-15",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_batch.status_code == 200
            payload = r_batch.json()
            assert payload["total_items"] == 19
            assert len(payload["items"]) == 19
            # First card is always real (#14562 + mix_batch_items invariant)
            assert str(payload["items"][0]["item_key"]).startswith("futures:")
            forbidden = {
                "check_kind",
                "expected_answer",
                "accepted_catch_answers",
                "false_alarm_answers",
                "check_explanation",
            }
            for row in payload["items"]:
                assert not (forbidden & set(row.keys()))
            raw_json = json.dumps(payload["items"]).lower()
            assert "planted" not in raw_json
            assert "known_clean" not in raw_json

            # Helper A answers 2 real cards + 1 check card on 2025-01-14 slate earlier
            first_real = payload["items"][0]
            r_batch_day1 = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-14",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_batch_day1.status_code == 200
            day1_items = r_batch_day1.json()["items"]
            day1_target = next(i for i in day1_items if i["item_key"] == first_real["item_key"])
            day1_check = next(i for i in day1_items if str(i["item_key"]).startswith("triage:"))

            for card, ans, note in (
                (day1_target, "fix", "Headline needs dates"),
                (day1_check, "drop", "Not for feed"),
            ):
                r_post = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer tok-a"},
                    json={
                        "batch_id": "label-triage-daily-2025-01-14",
                        "position": card["position"],
                        "item_key": card["item_key"],
                        "answer": ans,
                        "note": note,
                    },
                )
                assert r_post.status_code == 200
                # Helper rows stay strictly separate from owner gold
                assert r_post.json()["expert"] is False

            # 3. No repeat cards: on 2025-01-15 helper A never sees day1_target or day1_check again,
            #    while helper B still receives both!
            r_a_day2 = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-15",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_a_day2.status_code == 200
            a_keys = {row["item_key"] for row in r_a_day2.json()["items"]}
            assert day1_target["item_key"] not in a_keys
            assert day1_check["item_key"] not in a_keys
            # Still pulls the next fresh real card further down the slate to keep ~15 real cards!
            assert sum(1 for k in a_keys if k.startswith("futures:")) == 15

            r_b_day2 = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-15",
                headers={"Authorization": "Bearer tok-b"},
            )
            assert r_b_day2.status_code == 200
            b_keys = {row["item_key"] for row in r_b_day2.json()["items"]}
            assert day1_target["item_key"] in b_keys

            # 4. Owner results include daily batch & helper A's Drop/Fix answers apart from owner gold
            r_results = await client.get(
                "/api/admin/ranking/label/results",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_results.status_code == 200
            daily_res = next(
                b for b in r_results.json()["batches"] if b["batch_id"] == "label-triage-daily-2025-01-14"
            )
            answered_cards = {c["item_key"]: c for c in daily_res["cards"] if c["answers"]}
            assert day1_target["item_key"] in answered_cards
            assert answered_cards[day1_target["item_key"]]["answers"][0]["expert"] is False
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


@pytest.mark.asyncio
async def test_owner_category_limit_enforced_across_daily_and_static_batches(
    monkeypatch, caplog
) -> None:
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    sync_db.add(_make_discover_slate("2025-01-15"))
    sync_db.commit()

    _freeze_clock(monkeypatch, datetime(2025, 1, 15, 16, 0, tzinfo=timezone.utc))
    _install_auth_and_db(monkeypatch, sync_db, {"tok-owner": owner, "tok-a": helper_a})

    caplog.set_level(logging.INFO)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # Non-owner cannot set categories
            r_forbid = await client.put(
                f"/api/admin/access-levels/{helper_a.id}",
                headers={"Authorization": "Bearer tok-a"},
                json={"label_allowed_categories": ["sports"]},
            )
            assert r_forbid.status_code == 403

            # Unknown category fails 422
            r_bad = await client.put(
                f"/api/admin/access-levels/{helper_a.id}",
                headers={"Authorization": "Bearer tok-owner"},
                json={"label_allowed_categories": ["cryptozoology"]},
            )
            assert r_bad.status_code == 422

            # Owner sets helper A strictly to ["sports", "entertainment"]
            r_set = await client.put(
                f"/api/admin/access-levels/{helper_a.id}",
                headers={"Authorization": "Bearer tok-owner"},
                json={"label_allowed_categories": ["Sports", "entertainment"]},
            )
            assert r_set.status_code == 200
            assert r_set.json()["label_allowed_categories"] == ["sports", "entertainment"]
            assert any("label_categories_change" in rec.message for rec in caplog.records)

            # Owner GET /access-levels shows the category limit
            r_access = await client.get(
                "/api/admin/access-levels",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_access.status_code == 200
            row_a = next(a for a in r_access.json()["accounts"] if a["id"] == helper_a.id)
            assert row_a["label_allowed_categories"] == ["sports", "entertainment"]

            # Limited helper A NEVER receives a real or check card outside sports/entertainment
            r_daily = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-15",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_daily.status_code == 200
            daily_data = r_daily.json()
            assert daily_data["allowed_categories"] == ["sports", "entertainment"]
            assert len(daily_data["items"]) >= 6  # matching real cards + 4 matching checks
            for item in daily_data["items"]:
                cats = daily_label_set.extract_item_categories(item)
                assert cats and all(c in {"sports", "entertainment"} for c in cats)

            # Static batches also honor the helper's category limit
            r_static = await client.get(
                "/api/admin/ranking/label/batch/label-triage-v1",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_static.status_code == 200
            for item in r_static.json()["items"]:
                cats = daily_label_set.extract_item_categories(item)
                assert cats and all(c in {"sports", "entertainment"} for c in cats)

            # Clearing category limit (null) restores full unrestricted mix
            r_clear = await client.put(
                f"/api/admin/access-levels/{helper_a.id}",
                headers={"Authorization": "Bearer tok-owner"},
                json={"label_allowed_categories": None},
            )
            assert r_clear.status_code == 200
            assert r_clear.json()["label_allowed_categories"] is None

            r_unrestricted = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-15",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_unrestricted.status_code == 200
            all_cats = {
                c
                for item in r_unrestricted.json()["items"]
                for c in daily_label_set.extract_item_categories(item)
            }
            assert len(all_cats) > 2
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


@pytest.mark.asyncio
async def test_access_levels_graceful_before_migration_column_exists(monkeypatch) -> None:
    """Before PR #14574 migration merges, reads succeed cleanly (None) and writes fail loudly with 409."""
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=False)
    _install_auth_and_db(
        monkeypatch,
        sync_db,
        {"tok-owner": owner, "tok-a": helper_a},
        defer_missing_categories_col=True,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_list = await client.get(
                "/api/admin/access-levels",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_list.status_code == 200
            assert all(a["label_allowed_categories"] is None for a in r_list.json()["accounts"])

            # Role-only updates still succeed before migration
            r_role = await client.put(
                f"/api/admin/access-levels/{helper_a.id}",
                headers={"Authorization": "Bearer tok-owner"},
                json={"access_level": "labeler"},
            )
            assert r_role.status_code == 200

            # Category update fails cleanly with 409 until column exists
            r_cat = await client.put(
                f"/api/admin/access-levels/{helper_a.id}",
                headers={"Authorization": "Bearer tok-owner"},
                json={"label_allowed_categories": ["sports"]},
            )
            assert r_cat.status_code == 409
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


@pytest.mark.asyncio
async def test_stale_slate_titled_by_own_day_refused_over_48h_and_db_errors_503(
    monkeypatch,
) -> None:
    """Fable #14592 fixes: fallback keeps slate's own day, >48h refuses cleanly, DB error -> 503."""
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    # 1. Yesterday's slate (~25h old on 2025-01-15 16:00Z): no capture on 2025-01-15 yet
    sync_db.add(_make_discover_slate("2025-01-14"))
    sync_db.commit()

    _freeze_clock(monkeypatch, datetime(2025, 1, 15, 16, 0, tzinfo=timezone.utc))
    _install_auth_and_db(monkeypatch, sync_db, {"tok-owner": owner, "tok-a": helper_a})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_list = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_list.status_code == 200
            daily_meta = r_list.json()["batches"][0]
            assert daily_meta["batch_id"] == "label-triage-daily-2025-01-14"
            assert daily_meta["title"] == "Discover cards (2025-01-14)"
            assert "Today's Discover cards" not in daily_meta["title"]
            assert r_list.json()["daily_status_message"] is None

            # Direct request for 2025-01-15 returns 404 (truly no slate captured for 2025-01-15)
            r_none = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-15",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_none.status_code == 404

            # 2. Jump clock > 48h past 2025-01-14 15:00Z -> 2025-01-17 10:00Z (~67h old)
            _freeze_clock(monkeypatch, datetime(2025, 1, 17, 10, 0, tzinfo=timezone.utc))
            r_stale_list = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_stale_list.status_code == 200
            stale_data = r_stale_list.json()
            assert stale_data["daily_status_message"] == "No fresh cards to check yet"
            assert not any(
                b["batch_id"].startswith("label-triage-daily-") for b in stale_data["batches"]
            )

            r_stale_batch = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-14",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_stale_batch.status_code == 404
            assert r_stale_batch.json()["detail"] == "No fresh cards to check yet"

        # 3. Database error answers 503, never 404 "no slate"
        class _FailingDb:
            async def execute(self, statement, params=None):
                sql = str(statement)
                if "ranking_slate_snapshots" in sql:
                    raise OperationalError("SELECT 1", {}, Exception("connection reset"))
                return _AsyncSessionAdapter(sync_db)._s.execute(statement, params or {})

        async def _override_failing_db():
            yield _FailingDb()

        app.dependency_overrides[get_db] = _override_failing_db
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_err_list = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_err_list.status_code == 503
            r_err_batch = await client.get(
                "/api/admin/ranking/label/batch/label-triage-daily-2025-01-14",
                headers={"Authorization": "Bearer tok-a"},
            )
            assert r_err_batch.status_code == 503
    finally:
        app.dependency_overrides.clear()
        sync_db.close()
