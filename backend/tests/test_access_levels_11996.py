"""#11996 (Ruling 537: A) — 4-tier account access matrix & owner management tests.

Verifies both directions for every level (`anonymous`, `reader`, `labeler`,
`admin`, `owner`, and machine `ADMIN_TOKEN`) across:
- `/api/admin/ranking/label/*` (all four unified labeling routes + server attribution)
- `/api/admin/access-levels/me` (`labeler+`)
- `/api/admin/whoami` and standard admin routes (`admin+` / machine token)
- `GET` & `PUT /api/admin/access-levels` (`owner` only, with audit logging)
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker


from app.main import app
from app.models.models import Base, FuturesMarket, RankingGrade, User
from app.routes import admin_utils
from app.services import get_db, get_db_rw


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"

MACHINE_TOKEN = "-".join(["machine", "token", "11996"])


class _AsyncSessionAdapter:
    """Minimal AsyncSession wrapper over an in-memory SQLite Session."""

    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    def add(self, obj):
        self._s.add(obj)

    async def commit(self):
        self._s.commit()

    async def refresh(self, obj):
        self._s.refresh(obj)

    async def rollback(self):
        self._s.rollback()

    async def close(self):
        self._s.close()


@pytest.fixture
def env_db(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", MACHINE_TOKEN)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, RankingGrade.__table__, FuturesMarket.__table__]
    )
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionLocal() as seed:
        seed.add_all(
            [
                User(
                    id=364,
                    firebase_uid="uid-owner",
                    email="owner@example.com",
                    display_name="Owner",
                    access_level="owner",
                ),
                User(
                    id=501,
                    firebase_uid="uid-admin",
                    email="admin@example.com",
                    display_name="Admin User",
                    access_level="admin",
                ),
                User(
                    id=502,
                    firebase_uid="uid-labeler",
                    email="labeler@example.com",
                    display_name="Helper One",
                    access_level="labeler",
                ),
                User(
                    id=503,
                    firebase_uid="uid-reader",
                    email="reader@example.com",
                    display_name="Reader",
                    access_level="reader",
                ),
            ]
        )
        seed.commit()

    def _verify(token, *a, **kw):
        mapping = {
            "tok-owner": {"uid": "uid-owner", "email": "owner@example.com"},
            "tok-admin": {"uid": "uid-admin", "email": "admin@example.com"},
            "tok-labeler": {"uid": "uid-labeler", "email": "labeler@example.com"},
            "tok-reader": {"uid": "uid-reader", "email": "reader@example.com"},
        }
        return mapping.get(token)

    monkeypatch.setattr("app.services.firebase_auth.verify_id_token", _verify)

    class _SessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            self._s = SessionLocal()
            return _AsyncSessionAdapter(self._s)

        async def __aexit__(self, *args):
            self._s.close()

    monkeypatch.setattr(
        "app.services.database.async_session_maker", _SessionMaker()
    )

    from tests.test_daily_real_card_label_set_14562 import _install_empty_label_store

    _install_empty_label_store(monkeypatch)

    async def _override_db():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        yield SessionLocal
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _hdr(token: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"} if token else {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token,expected_label,expected_admin,expected_owner",
    [
        (None, 403, 403, 403),
        ("tok-reader", 403, 403, 403),
        ("tok-labeler", 200, 403, 403),
        ("tok-admin", 200, 200, 403),
        ("tok-owner", 200, 200, 200),
        (MACHINE_TOKEN, 200, 200, 403),
    ],
)
async def test_access_level_matrix_both_directions(
    env_db,
    token: str | None,
    expected_label: int,
    expected_admin: int,
    expected_owner: int,
):
    headers = _hdr(token)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. /grade/label four routes + access-levels/me (labeler+)
        assert (
            await client.get("/api/admin/access-levels/me", headers=headers)
        ).status_code == expected_label
        assert (
            await client.get("/api/admin/ranking/label/batches", headers=headers)
        ).status_code == expected_label
        assert (
            await client.get(
                "/api/admin/ranking/label/batch/label-claim-v1", headers=headers
            )
        ).status_code == expected_label
        assert (
            await client.get(
                "/api/admin/ranking/label/summary?batch_id=label-claim-v1",
                headers=headers,
            )
        ).status_code == expected_label

        batch_detail = await client.get(
            "/api/admin/ranking/label/batch/label-claim-v1",
            headers=_hdr(MACHINE_TOKEN),
        )
        first_item = batch_detail.json()["items"][0]
        r_post = await client.post(
            "/api/admin/ranking/label/answers",
            headers=headers,
            json={
                "batch_id": "label-claim-v1",
                "grader": "Spoofed Name",
                "expert": False,
                "position": first_item["position"],
                "item_key": first_item["item_key"],
                "answer": "true",
            },
        )
        assert r_post.status_code == expected_label

        # 2. Admin routes & /whoami (admin+ or machine token)
        assert (
            await client.get("/api/admin/whoami", headers=headers)
        ).status_code == expected_admin
        assert (
            await client.get("/api/admin/access-levels", headers=headers)
        ).status_code == expected_owner
        assert (
            await client.put(
                "/api/admin/access-levels/503",
                headers=headers,
                json={"access_level": "labeler"},
            )
        ).status_code == expected_owner


@pytest.mark.asyncio
async def test_label_answer_records_server_account_and_ignores_spoofed_name(env_db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        detail = (
            await client.get(
                "/api/admin/ranking/label/batch/label-claim-v1",
                headers=_hdr("tok-labeler"),
            )
        ).json()
        item = detail["items"][0]
        res = await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr("tok-labeler"),
            json={
                "batch_id": "label-claim-v1",
                "grader": "not-the-signed-in-person",
                "expert": False,
                "position": item["position"],
                "item_key": item["item_key"],
                "answer": "true",
            },
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["grader"] == "user:502"
        assert payload["expert"] is False

        me = (
            await client.get("/api/admin/access-levels/me", headers=_hdr("tok-labeler"))
        ).json()
        assert me["access_level"] == "labeler"
        assert me["user_id"] == 502
        assert me["display_name"] == "Helper One"

    with env_db() as s:
        row = s.execute(select(RankingGrade)).scalar_one()
        assert row.grader == "user:502"


@pytest.mark.asyncio
async def test_label_answer_server_decides_gold_and_ignores_client_expert_flag(env_db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        items = (
            await client.get(
                "/api/admin/ranking/label/batch/label-claim-v1",
                headers=_hdr("tok-labeler"),
            )
        ).json()["items"]

        # Helper sending expert=True must be forced to expert=False by the server
        r_helper = await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr("tok-labeler"),
            json={
                "batch_id": "label-claim-v1",
                "expert": True,
                "position": items[0]["position"],
                "item_key": items[0]["item_key"],
                "answer": "true",
            },
        )
        assert r_helper.status_code == 200
        assert r_helper.json()["expert"] is False

        # Admin sending expert=False must be recorded as expert=True (gold)
        r_admin = await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr("tok-admin"),
            json={
                "batch_id": "label-claim-v1",
                "expert": False,
                "position": items[1]["position"],
                "item_key": items[1]["item_key"],
                "answer": "false",
            },
        )
        assert r_admin.status_code == 200
        assert r_admin.json()["expert"] is True

        # Owner sending expert=False must be recorded as expert=True (gold)
        r_owner = await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr("tok-owner"),
            json={
                "batch_id": "label-claim-v1",
                "expert": False,
                "position": items[2]["position"],
                "item_key": items[2]["item_key"],
                "answer": "cant_tell",
            },
        )
        assert r_owner.status_code == 200
        assert r_owner.json()["expert"] is True

    with env_db() as s:
        by_grader = {
            r.grader: bool(r.expert) for r in s.execute(select(RankingGrade)).scalars().all()
        }
        assert by_grader == {"user:502": False, "user:501": True, "user:364": True}


@pytest.mark.asyncio
async def test_label_answer_keys_by_user_id_never_email(env_db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        detail = (
            await client.get(
                "/api/admin/ranking/label/batch/label-claim-v1",
                headers=_hdr("tok-labeler"),
            )
        ).json()
        item = detail["items"][0]
        res = await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr("tok-labeler"),
            json={
                "batch_id": "label-claim-v1",
                "grader": "labeler@example.com",
                "expert": False,
                "position": item["position"],
                "item_key": item["item_key"],
                "answer": "true",
            },
        )
        assert res.status_code == 200
        assert res.json()["grader"] == "user:502"
        assert "labeler@example.com" not in res.text

        batches = (
            await client.get(
                "/api/admin/ranking/label/batches",
                headers=_hdr("tok-labeler"),
            )
        ).json()
        assert batches["grader"] == "user:502"
        assert "labeler@example.com" not in str(batches)


@pytest.mark.asyncio
async def test_label_summary_for_labeler_hides_other_labelers_rows(env_db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        items = (
            await client.get(
                "/api/admin/ranking/label/batch/label-claim-v1",
                headers=_hdr("tok-labeler"),
            )
        ).json()["items"]
        await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr("tok-labeler"),
            json={
                "batch_id": "label-claim-v1",
                "expert": False,
                "position": items[0]["position"],
                "item_key": items[0]["item_key"],
                "answer": "true",
            },
        )
        await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr("tok-admin"),
            json={
                "batch_id": "label-claim-v1",
                "expert": True,
                "position": items[0]["position"],
                "item_key": items[0]["item_key"],
                "answer": "true",
            },
        )

        # Seed a legacy email/handle row via machine token too — labeler summary must hide it
        await client.post(
            "/api/admin/ranking/label/answers",
            headers=_hdr(MACHINE_TOKEN),
            json={
                "batch_id": "label-claim-v1",
                "grader": "other-helper@example.com",
                "expert": False,
                "position": items[0]["position"],
                "item_key": items[0]["item_key"],
                "answer": "true",
            },
        )

        helper_summary = (
            await client.get(
                "/api/admin/ranking/label/summary?batch_id=label-claim-v1",
                headers=_hdr("tok-labeler"),
            )
        ).json()
        assert helper_summary["grader"] == "user:502"
        # Call 120 (#14537): other_labeler_count counts signed-in user:<id> peers only,
        # excluding legacy email rows like other-helper@example.com.
        assert helper_summary["other_labeler_count"] == 1
        assert helper_summary["expert_labeler_count"] == 1
        assert helper_summary["helper_labeler_count"] == 2
        assert [row["grader"] for row in helper_summary["labelers"]] == ["user:502"]
        assert "other-helper@example.com" not in str(helper_summary)

        admin_summary = (
            await client.get(
                "/api/admin/ranking/label/summary?batch_id=label-claim-v1",
                headers=_hdr("tok-admin"),
            )
        ).json()
        assert {row["grader"] for row in admin_summary["labelers"]} == {
            "user:502",
            "user:501",
            "other-helper@example.com",
        }


@pytest.mark.asyncio
async def test_access_level_change_audit_log_carries_user_ids_only_no_emails(env_db, caplog):
    caplog.set_level(logging.INFO, logger="app.routes.admin")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        res = await client.put(
            "/api/admin/access-levels/503",
            headers=_hdr("tok-owner"),
            json={"access_level": "labeler"},
        )
        assert res.status_code == 200
        audit_records = [
            rec.message for rec in caplog.records if "access_level_change" in rec.message
        ]
        assert audit_records
        for msg in audit_records:
            assert "actor_user_id=364" in msg
            assert "target_user_id=503" in msg
            assert "owner@example.com" not in msg
            assert "reader@example.com" not in msg
            assert "actor_email" not in msg
            assert "target_email" not in msg


@pytest.mark.asyncio
async def test_owner_changes_level_with_audit_log_and_allowlist_fallback(env_db, caplog):
    caplog.set_level(logging.INFO, logger="app.routes.admin")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Before: reader is refused by /label/batches
        assert (
            await client.get(
                "/api/admin/ranking/label/batches", headers=_hdr("tok-reader")
            )
        ).status_code == 403

        res = await client.put(
            "/api/admin/access-levels/503",
            headers=_hdr("tok-owner"),
            json={"access_level": "labeler"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["from_level"] == "reader"
        assert body["access_level"] == "labeler"
        assert body["changed_by_user_id"] == 364
        assert body["changed_by_email"] == "owner@example.com"

        assert any(
            "access_level_change" in rec.message
            and "actor_user_id=364" in rec.message
            and "target_user_id=503" in rec.message
            and "from_level=reader" in rec.message
            and "to_level=labeler" in rec.message
            for rec in caplog.records
        )

        # After: upgraded account immediately opens /grade/label routes
        assert (
            await client.get(
                "/api/admin/ranking/label/batches", headers=_hdr("tok-reader")
            )
        ).status_code == 200
        # But still cannot enter admin routes
        assert (
            await client.get("/api/admin/whoami", headers=_hdr("tok-reader"))
        ).status_code == 403

    # Allow-list preservation: id=364 resolves as owner even if column says "reader"
    assert (
        admin_utils.effective_access_level(
            SimpleNamespace(id=364, email="owner@example.com", access_level="reader")
        )
        == "owner"
    )
