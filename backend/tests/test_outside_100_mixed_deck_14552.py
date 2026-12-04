"""Tests for #14552 frozen 100-card outside helper set and Decision 638: A mixed deck."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models.models import Base, RankingGrade, User
from app.services import get_db, get_db_rw
from app.utils.outside_test_set import (
    BATCH_OUTSIDE_TEST_100,
    CHOICES_BY_KIND,
    FROZEN_OUTSIDE_TEST_DATA_PATH,
    OUTSIDE_KIND_TO_DB,
    SURFACE_LABEL_OUTSIDE_100,
    decode_outside_grade,
    encode_outside_grade,
)
from app.utils.unified_labeling import (
    build_batch_payload,
    get_mixed_batch_items,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        return self._s.execute(statement, params) if params is not None else self._s.execute(statement)

    def add(self, obj):
        self._s.add(obj)

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()

    async def close(self):
        self._s.close()


def test_frozen_json_contains_no_owner_answers_or_personal_names() -> None:
    raw = FROZEN_OUTSIDE_TEST_DATA_PATH.read_text(encoding="utf-8")
    assert "owner_grade" not in raw
    assert "Alex Bain" not in raw
    parsed = json.loads(raw)
    assert len(parsed["items"]) == 100
    assert len(parsed["grouping_items"]) == 8
    for entry in parsed["items"]:
        assert entry["kind"] == "discover_single"
        assert str(entry["card"].get("date_line") or "").startswith("As it looked ")


def test_outside_100_mixed_deck_counts_kinds_and_identical_sequence() -> None:
    items = get_mixed_batch_items(BATCH_OUTSIDE_TEST_100)
    real_singles = [x for x in items if x["kind"] == "discover_single" and not x.get("check_kind")]
    checks = [x for x in items if x.get("check_kind") in ("planted", "known_clean")]
    mixed_extras = [x for x in items if x["kind"] != "discover_single"]

    assert len(real_singles) == 100
    assert len(checks) == 8
    assert sum(1 for x in checks if x["check_kind"] == "planted") == 4
    assert sum(1 for x in checks if x["check_kind"] == "known_clean") == 4
    # 18 mixed cards <= 24 ceiling (8 grouping_judge + 6 keep_fix_drop + 4 compare_pair)
    assert len(mixed_extras) == 18
    assert len(items) == 126
    assert {x["kind"] for x in items} == {
        "discover_single",
        "grouping_judge",
        "keep_fix_drop",
        "compare_pair",
    }
    assert items[0]["kind"] == "discover_single" and not items[0].get("check_kind")
    # Sequence is 100% deterministic for both outside helpers.
    payload_helper_a = build_batch_payload(BATCH_OUTSIDE_TEST_100)
    payload_helper_b = build_batch_payload(BATCH_OUTSIDE_TEST_100)
    assert [i["item_key"] for i in payload_helper_a["items"]] == [
        i["item_key"] for i in payload_helper_b["items"]
    ]
    for item in payload_helper_a["items"]:
        assert len(item["choices"]) == 3
        assert item["choices"] == list(CHOICES_BY_KIND[item["kind"]])
        assert "check_kind" not in item
        assert "expected_answer" not in item


def test_outside_kind_to_db_mapping_roundtrips_without_migration() -> None:
    valid_db = {"shareable", "interesting", "neither"}
    for kind, mapping in OUTSIDE_KIND_TO_DB.items():
        assert set(mapping.values()) == valid_db
        for answer in mapping:
            encoded = encode_outside_grade(kind, answer)
            assert encoded in valid_db
            assert decode_outside_grade(kind, encoded) == answer
    assert encode_outside_grade("grouping_judge", "keep") is None
    assert encode_outside_grade("keep_fix_drop", "amazing") is None


@pytest.mark.asyncio
async def test_outside_100_e2e_roundtrip_and_owner_agreement_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine, tables=[RankingGrade.__table__, User.__table__])
    SessionLocal = sessionmaker(bind=engine, future=True)
    sync_db = SessionLocal()

    tokens = {"owner-tok": 1, "h1-tok": 2, "h2-tok": 3}
    sync_db.add_all(
        [
            User(id=1, firebase_uid="u-owner", email="owner@example.com", display_name="Owner", access_level="owner"),
            User(id=2, firebase_uid="u-h1", email="one@example.com", display_name="Helper One", access_level="labeler"),
            User(id=3, firebase_uid="u-h2", email="two@example.com", display_name="Helper Two", access_level="labeler"),
        ]
    )

    mixed = get_mixed_batch_items(BATCH_OUTSIDE_TEST_100)
    first_single = next(x for x in mixed if x["kind"] == "discover_single" and not x.get("check_kind"))
    second_single = next(
        x for x in mixed if x["kind"] == "discover_single" and not x.get("check_kind") and x["item_key"] != first_single["item_key"]
    )
    first_grouping = next(x for x in mixed if x["kind"] == "grouping_judge")
    first_triage = next(x for x in mixed if x["kind"] == "keep_fix_drop")
    first_compare = next(x for x in mixed if x["kind"] == "compare_pair")

    # Seed owner's Discover grades in Postgres DB (never in repo JSON).
    sync_db.add_all(
        [
            RankingGrade(
                slate_id="3e614681879f78a3",
                surface="discover",
                grader="Owner",
                expert=True,
                position=1,
                item_key=first_single["item_key"],
                grade="shareable",
            ),
            RankingGrade(
                slate_id="3e614681879f78a3",
                surface="discover",
                grader="Owner",
                expert=True,
                position=2,
                item_key=second_single["item_key"],
                grade="neither",
            ),
        ]
    )
    sync_db.commit()

    async def _override_db():
        yield _AsyncSessionAdapter(sync_db)

    class _SessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            return _AsyncSessionAdapter(sync_db)

        async def __aexit__(self, *args):
            return None

    def _verify(token, *a, **kw):
        return {
            "owner-tok": {"uid": "u-owner", "email": "owner@example.com"},
            "h1-tok": {"uid": "u-h1", "email": "one@example.com"},
            "h2-tok": {"uid": "u-h2", "email": "two@example.com"},
        }.get(token)

    monkeypatch.setenv("ADMIN_TOKEN", "test-machine-secret-14552")
    monkeypatch.setattr("app.services.firebase_auth.verify_id_token", _verify)
    monkeypatch.setattr("app.services.database.async_session_maker", _SessionMaker())
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            h1_headers = {"Authorization": "Bearer h1-tok"}
            h2_headers = {"Authorization": "Bearer h2-tok"}
            owner_headers = {"Authorization": "Bearer owner-tok"}

            # Helper 1 gets full 126-card batch with per-item choices; mismatched answer rejected 422.
            b_resp = await client.get(f"/api/admin/ranking/label/batch/{BATCH_OUTSIDE_TEST_100}", headers=h1_headers)
            assert b_resp.status_code == 200
            assert b_resp.json()["total_items"] == 126

            bad_resp = await client.post(
                "/api/admin/ranking/label/answers",
                headers=h1_headers,
                json={
                    "batch_id": BATCH_OUTSIDE_TEST_100,
                    "position": first_grouping["position"],
                    "item_key": first_grouping["item_key"],
                    "answer": "keep",
                },
            )
            assert bad_resp.status_code == 422

            # Helper 1 answers all 4 card kinds (1 match + 1 pos/neg mismatch with owner).
            for it, ans in (
                (first_single, "shareable"),
                (second_single, "interesting"),
                (first_grouping, "amazing"),
                (first_triage, "fix"),
                (first_compare, "a"),
            ):
                r = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=h1_headers,
                    json={
                        "batch_id": BATCH_OUTSIDE_TEST_100,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "answer": ans,
                    },
                )
                assert r.status_code == 200, r.text

            # Non-owner summary does NOT expose owner_answers or other helpers.
            sum_resp = await client.get(
                f"/api/admin/ranking/label/summary?batch_id={BATCH_OUTSIDE_TEST_100}",
                headers=h2_headers,
            )
            assert sum_resp.status_code == 200
            sum_json = sum_resp.json()
            assert "owner_agreement_rate" not in sum_json
            assert sum_json["labelers"] == []

            # Helper cannot call owner-only /label/results.
            forb = await client.get("/api/admin/ranking/label/results", headers=h1_headers)
            assert forb.status_code == 403

            # Owner /label/results computes exact (1/2 = 0.5) & pos/neg agreement against DB owner grades
            # and decodes grouping_judge/keep_fix_drop/compare_pair losslessly.
            res = await client.get("/api/admin/ranking/label/results", headers=owner_headers)
            assert res.status_code == 200, res.text
            res_json = res.json()
            batch_out = next(b for b in res_json["batches"] if b["batch_id"] == BATCH_OUTSIDE_TEST_100)
            h1_row = batch_out["labelers"][0]
            assert h1_row["grader"] == "user:2"
            assert h1_row["owner_overlap_items"] == 2
            assert h1_row["owner_exact_matched_items"] == 1
            assert h1_row["owner_agreement_rate"] == 0.5
            assert h1_row["owner_binary_matched_items"] == 1
            assert h1_row["owner_binary_agreement_rate"] == 0.5

            by_key = {c["item_key"]: c for c in batch_out["cards"]}
            assert by_key[first_grouping["item_key"]]["answers"][0]["answer"] == "amazing"
            assert by_key[first_triage["item_key"]]["answers"][0]["answer"] == "fix"
            assert by_key[first_compare["item_key"]]["answers"][0]["answer"] == "a"
            assert by_key[first_single["item_key"]]["owner_answer"] == "shareable"
    finally:
        app.dependency_overrides.clear()
        sync_db.close()
        engine.dispose()
