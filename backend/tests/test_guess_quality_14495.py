"""Tests for owner-only /api/guess/admin/quality endpoint & aggregation (#14495)."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.routes import guess_quality as gq_routes
from app.services.database import get_db


class _SyncSessionAdapter:
    def __init__(self, session):
        self._session = session

    async def scalars(self, statement):
        return self._session.scalars(statement)

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def rollback(self):
        self._session.rollback()


def _sample_frozen_pack(code: str = "g14495") -> dict:
    return {
        "id": f"pack-{code}",
        "code": code,
        "perRound": 5,
        "steps": [{"name": "Easy"}, {"name": "Medium"}, {"name": "Hard"}],
        "cards": [
            {
                "id": "card_side_1",
                "kind": "side",
                "topic": "Sports",
                "short": "Celtics top two",
                "answer": 70,
            },
            {
                "id": "card_versus_1",
                "kind": "versus",
                "topic": "Stars",
                "short": "Dune vs Wicked",
                "options": [{"label": "Dune", "percent": 65}, {"label": "Wicked", "percent": 35}],
            },
            {
                "id": "card_chance_1",
                "kind": "chance",
                "topic": "Odd stuff",
                "short": "Austin permits pass",
                "answer": 60,
            },
        ],
    }


def _is_iso_datetime(value: str) -> bool:
    if len(value) < 10 or not any(sep in value for sep in ("T", "t", " ", ":")):
        return False
    try:
        datetime.fromisoformat(value)
        return True
    except ValueError:
        return False


def _contains_forbidden_keys_or_values(
    obj,
    forbidden_values: set[str],
    forbidden_ids: set[int] | None = None,
) -> list[str]:
    forbidden_keys = {
        "nickname",
        "nickname_lower",
        "group_code",
        "answers",
        "user_id",
        "email",
        "score",
        "points",
        "step_points",
    }
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k) in forbidden_keys:
                hits.append(f"key:{k}")
            hits.extend(
                _contains_forbidden_keys_or_values(v, forbidden_values, forbidden_ids)
            )
    elif isinstance(obj, list):
        for item in obj:
            hits.extend(
                _contains_forbidden_keys_or_values(
                    item, forbidden_values, forbidden_ids
                )
            )
    elif isinstance(obj, int) and not isinstance(obj, bool):
        if forbidden_ids and obj in forbidden_ids:
            hits.append(f"id:{obj}")
    elif isinstance(obj, str):
        low = obj.lower()
        for val in forbidden_values:
            if val.lower() in low:
                hits.append(f"val:{val}")
        if forbidden_ids and not _is_iso_datetime(obj):
            for fid in forbidden_ids:
                if re.search(rf"(?<!\d){re.escape(str(fid))}(?!\d)", obj):
                    hits.append(f"id_str:{fid}")
    return hits


def test_forbidden_leak_checker_ignores_generated_at_clock_but_catches_ids():
    assert (
        _contains_forbidden_keys_or_values(
            {
                "generated_at": "2026-12-05T16:55:06.402364+00:00",
                "captured_at": "2026-12-05T16:55:06.402364+00:00",
                "note": "ticket 13645",
                "rows": [],
            },
            {"ownerprivate"},
            forbidden_ids={364, 901},
        )
        == []
    )
    assert _contains_forbidden_keys_or_values(
        {"note": "acct 364"},
        set(),
        forbidden_ids={364, 901},
    ) == ["id_str:364"]
    assert _contains_forbidden_keys_or_values(
        {"rows": [{"x": 364}]},
        set(),
        forbidden_ids={364, 901},
    ) == ["id:364"]
    assert _contains_forbidden_keys_or_values(
        {"rows": [{"x": "acct 901"}]},
        set(),
        forbidden_ids={364, 901},
    ) == ["id_str:901"]
    assert _contains_forbidden_keys_or_values(
        {"user_id": 1},
        set(),
        forbidden_ids={364, 901},
    ) == ["key:user_id"]


@pytest.fixture
async def guess_quality_env(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine)
    db_session = SessionLocal()

    monkeypatch.setenv("ADMIN_TOKEN", "owner-secret-tok")
    monkeypatch.setattr(gq_routes, "today_pt", lambda now=None: date(2026, 12, 5))

    async def _override_db():
        yield _SyncSessionAdapter(db_session)

    app.dependency_overrides[get_db] = _override_db

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, db_session, engine

    app.dependency_overrides.clear()
    db_session.close()
    engine.dispose()


@pytest.mark.asyncio
async def test_quality_requires_owner_auth_and_blocks_query_secret(guess_quality_env):
    client, _db, _engine = guess_quality_env

    # Unauthenticated rejected
    r_anon = await client.get("/api/guess/admin/quality")
    assert r_anon.status_code in (401, 403)

    # Query ?secret= rejected explicitly
    r_qs = await client.get("/api/guess/admin/quality?secret=owner-secret-tok")
    assert r_qs.status_code == 403

    # Wrong bearer rejected
    r_bad = await client.get(
        "/api/guess/admin/quality",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r_bad.status_code == 403

    # Owner Bearer succeeds
    r_ok = await client.get(
        "/api/guess/admin/quality",
        headers={"Authorization": "Bearer owner-secret-tok"},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["authorized"] is True
    assert body["rows"] == []


@pytest.mark.asyncio
async def test_quality_pre_migration_layer1_and_layer3_one_row_per_day(guess_quality_env):
    client, db, _engine = guess_quality_env
    now = datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)

    # 2026-12-06 evening draft (with second look metrics)
    db.add(
        GuessDailyEdition(
            day_pt=date(2026, 12, 6),
            edition_code="d1206x",
            frozen_at=now,
            pack_json={
                "status": "draft",
                "day_pt": "2026-12-06",
                "draft_day_entry": {
                    "step_cards": {
                        "easy": [{"id": "w_e_1", "kind": "versus", "topic": "Sports", "prompt": "A vs B"}],
                        "medium": [{"id": "w_m_1", "kind": "four", "topic": "Stars", "prompt": "Which star"}],
                        "hard": [{"id": "w_h_1", "kind": "chance", "topic": "Odd stuff", "prompt": "Rain"}],
                    }
                },
                "writer_metrics": {
                    "cards_written": 15,
                    "spares_written": 6,
                    "our_cards_count": 9,
                    "plain_restatement_share": 0.4,
                    "llm_calls": 4,
                    "second_look_calls": 4,
                    "second_look_refused": 1,
                    "second_look_errors": 0,
                    "rejections": {"second_look_mismatch": 1, "too_old": 2},
                    "estimated_cost_usd": 0.042,
                },
                "cards": [],
            },
            source_snapshot=[{"_writer_meta": True, "status": "draft"}],
        )
    )
    # 2026-12-05 frozen writer set
    db.add(
        GuessDailyEdition(
            day_pt=date(2026, 12, 5),
            edition_code="f1205x",
            frozen_at=now,
            pack_json=_sample_frozen_pack("f1205x"),
            source_snapshot=[
                {
                    "_writer_meta": True,
                    "status": "frozen",
                    "draft_used": True,
                    "fallback_used": False,
                    "writer_metrics": {
                        "cards_written": 15,
                        "spares_written": 5,
                        "our_cards_count": 8,
                        "plain_restatement_share": 0.45,
                        "llm_calls": 4,
                        "second_look_calls": 4,
                        "second_look_refused": 0,
                        "second_look_errors": 0,
                        "estimated_cost_usd": 0.039,
                    },
                }
            ],
        )
    )
    # 2026-12-04 frozen bank fallback set
    db.add(
        GuessDailyEdition(
            day_pt=date(2026, 12, 4),
            edition_code="f1204x",
            frozen_at=now,
            pack_json=_sample_frozen_pack("f1204x"),
            source_snapshot=[
                {
                    "_writer_meta": True,
                    "status": "frozen",
                    "draft_used": False,
                    "fallback_used": True,
                    "fallback_reason": "no_written_draft",
                }
            ],
        )
    )

    # Visible entries on 12-04 and 12-05 (plus 1 hidden row)
    db.add_all(
        [
            GuessGroupEntry(
                day_pt=date(2026, 12, 4),
                group_code="boardsecret01",
                nickname="PlayerSecretA",
                nickname_lower="playersecreta",
                answers=[1, 0, 55],
                step_times=[10, 12, 18],
            ),
            GuessGroupEntry(
                day_pt=date(2026, 12, 5),
                group_code="boardsecret01",
                nickname="PlayerSecretA",
                nickname_lower="playersecreta",
                answers=[1, 0, 62],  # tap: both correct (2/2), slider within 10 (62 vs 60)
                step_times=[8, 12, 20],
            ),
            GuessGroupEntry(
                day_pt=date(2026, 12, 5),
                group_code="boardsecret01",
                nickname="PlayerSecretB",
                nickname_lower="playersecretb",
                answers=[0, 1, 90],  # tap: 0/2 correct, slider outside 10 (90 vs 60)
                step_times=[20, 20, 40],
            ),
            GuessGroupEntry(
                day_pt=date(2026, 12, 5),
                group_code="boardhidden99",
                nickname="HiddenPerson",
                nickname_lower="hiddenperson",
                answers=[1, 0, 60],
                step_times=[5, 5, 5],
                hidden_at=now,
            ),
        ]
    )
    db.commit()

    res = await client.get(
        "/api/guess/admin/quality?days=7",
        headers={"Authorization": "Bearer owner-secret-tok"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ratings_available"] is False
    assert body["ratings_error"] == "table_missing"
    assert body["owner_ratings_available"] is False
    assert body["owner_ratings_error"] == "table_missing"

    assert [r["day"] for r in body["rows"]] == ["2026-12-06", "2026-12-05", "2026-12-04"]
    r_draft, r_today, r_fb = body["rows"]

    assert r_draft["status"] == "draft"
    assert r_draft["source_kind"] == "writer"
    assert r_draft["writer_version"] == "v1-sonnet+second-look"
    assert r_draft["layer1"]["second_look_refused"] == 1
    assert r_draft["layer1"]["rejections_total"] == 3
    assert list(r_draft["layer1"]["rejections"].items()) == [
        ("too_old", 2),
        ("second_look_mismatch", 1),
    ]
    assert r_today["layer1"]["rejections"] == {}
    assert r_fb["layer1"]["rejections"] == {}
    assert body["summary"]["rejections_total"] == 3
    assert list(body["summary"]["rejections"].items()) == [
        ("too_old", 2),
        ("second_look_mismatch", 1),
    ]

    assert r_today["source_kind"] == "writer"
    assert r_today["layer2"]["status"] == "pending_gold_set"
    assert r_today["layer3"]["finished_games"] == 2
    assert r_today["layer3"]["boards_with_two_or_more"] == 1
    assert r_today["layer3"]["avg_correct_share"] == pytest.approx(0.5)
    assert r_today["layer3"]["slider_within_10_share"] == pytest.approx(0.5)
    assert r_today["layer3"]["median_total_seconds"] == pytest.approx(60.0)
    assert len(r_today["layer3"]["per_card"]) == 3

    assert r_fb["source_kind"] == "bank_fallback"
    assert r_fb["layer1"]["fallback_used"] is True
    assert r_fb["layer1"]["fallback_reason"] == "no_written_draft"
    assert r_fb["layer3"]["next_day_return_floor_share"] == pytest.approx(1.0)

    # Zero PII anywhere in JSON
    leaks = _contains_forbidden_keys_or_values(
        body, {"boardsecret01", "boardhidden99", "PlayerSecretA", "PlayerSecretB", "HiddenPerson"}
    )
    assert leaks == []


@pytest.mark.asyncio
async def test_quality_aggregates_ratings_owner_votes_and_zero_pii(guess_quality_env, monkeypatch):
    client, db, engine = guess_quality_env
    now = datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    email VARCHAR(255),
                    access_level VARCHAR(32)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE guess_card_ratings (
                    day_pt DATE NOT NULL,
                    card_id VARCHAR(80) NOT NULL,
                    card_up INTEGER NOT NULL DEFAULT 0,
                    card_down INTEGER NOT NULL DEFAULT 0,
                    roast_no INTEGER NOT NULL DEFAULT 0,
                    roast_okay INTEGER NOT NULL DEFAULT 0,
                    roast_good INTEGER NOT NULL DEFAULT 0,
                    roast_funny INTEGER NOT NULL DEFAULT 0,
                    roast_too_good INTEGER NOT NULL DEFAULT 0,
                    down_unknown_subject INTEGER NOT NULL DEFAULT 0,
                    down_too_hard INTEGER NOT NULL DEFAULT 0,
                    down_too_obvious INTEGER NOT NULL DEFAULT 0,
                    down_confusing INTEGER NOT NULL DEFAULT 0,
                    down_not_interesting INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day_pt, card_id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE guess_card_user_ratings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    day_pt DATE NOT NULL,
                    card_id VARCHAR(80) NOT NULL,
                    target VARCHAR(16) NOT NULL,
                    vote VARCHAR(16) NOT NULL,
                    reason VARCHAR(32)
                )
                """
            )
        )

    db.add(
        GuessDailyEdition(
            day_pt=date(2026, 12, 5),
            edition_code="q1205x",
            frozen_at=now,
            pack_json=_sample_frozen_pack("q1205x"),
            source_snapshot=[{"_writer_meta": True, "status": "frozen", "draft_used": True}],
        )
    )
    db.commit()

    db.execute(
        text(
            """
            INSERT INTO users (id, email, access_level)
            VALUES
              (364, 'ownerprivate@example.com', 'owner'),
              (901, 'helperprivate@example.com', 'helper')
            """
        )
    )

    db.execute(
        text(
            """
            INSERT INTO guess_card_ratings (day_pt, card_id, card_up, card_down, roast_no, roast_okay, roast_good, roast_funny, roast_too_good, down_unknown_subject, down_too_hard, down_too_obvious, down_confusing, down_not_interesting)
            VALUES
              ('2026-12-05', 'card_side_1', 10, 2, 0, 0, 0, 0, 0, 1, 2, 0, 1, 0),
              ('2026-12-05', 'card_chance_1', 2, 1, 1, 0, 2, 3, 2, 0, 0, 1, 0, 0)
            """
        )
    )
    db.execute(
        text(
            """
            INSERT INTO guess_card_user_ratings (user_id, day_pt, card_id, target, vote)
            VALUES
              (364, '2026-12-05', 'card_side_1', 'card', 'up'),
              (364, '2026-12-05', 'card_chance_1', 'roast', 'too_good'),
              (901, '2026-12-05', 'card_side_1', 'card', 'up')
            """
        )
    )
    db.commit()
    monkeypatch.setattr(gq_routes, "_admin_user_ids", lambda: {364})
    monkeypatch.setattr(gq_routes, "_admin_user_emails", lambda: {"ownerprivate@example.com"})

    res = await client.get(
        "/api/guess/admin/quality?days=7",
        headers={"Authorization": "Bearer owner-secret-tok"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ratings_available"] is True
    assert body["ratings_error"] is None
    assert body["owner_ratings_available"] is True
    assert body["owner_ratings_error"] is None
    assert len(body["rows"]) == 1
    l3 = body["rows"][0]["layer3"]
    assert l3["card_up"] == 12
    assert l3["card_down"] == 3
    assert l3["card_up_share"] == pytest.approx(0.8)
    assert l3["down_unknown_subject"] == 1
    assert l3["down_too_hard"] == 2
    assert l3["down_too_obvious"] == 1
    assert l3["down_confusing"] == 1
    assert l3["down_not_interesting"] == 0
    assert body["summary"]["down_unknown_subject"] == 1
    assert body["summary"]["down_too_hard"] == 2
    assert body["summary"]["down_too_obvious"] == 1
    assert body["summary"]["down_confusing"] == 1
    assert body["summary"]["down_not_interesting"] == 0
    assert l3["roast_no"] == 1
    assert l3["roast_good"] == 2
    assert l3["roast_funny"] == 3
    assert l3["roast_too_good"] == 2
    assert l3["roast_good_plus"] == 7
    assert l3["roast_total"] == 8
    assert l3["roast_good_plus_share"] == pytest.approx(0.875)
    assert l3["owner_ratings_count"] == 2
    assert body["summary"]["owner_ratings_total"] == 2

    leaks = _contains_forbidden_keys_or_values(
        body,
        {"ownerprivate", "helperprivate", "uid-owner", "uid-helper"},
        forbidden_ids={364, 901},
    )
    assert leaks == []


@pytest.mark.asyncio
async def test_quality_flags_missing_table_and_query_error_and_logs(guess_quality_env, caplog):
    from sqlalchemy.exc import OperationalError, ProgrammingError

    client, db, _engine = guess_quality_env

    class _RaisingDb:
        def __init__(self, exc_to_raise: Exception):
            self._exc = exc_to_raise

        async def scalars(self, statement):
            return db.scalars(statement)

        async def scalar(self, statement):
            return db.scalar(statement)

        async def execute(self, statement, params=None):
            raise self._exc

        async def rollback(self):
            db.rollback()

    # 1. ProgrammingError missing relation -> ratings_available=False, ratings_error="table_missing", warning logged
    async def _override_missing():
        yield _RaisingDb(
            ProgrammingError(
                "SELECT ...",
                {},
                Exception('relation "guess_card_ratings" does not exist'),
            )
        )

    app.dependency_overrides[get_db] = _override_missing
    with caplog.at_level("WARNING", logger="app.routes.guess_quality"):
        res_missing = await client.get(
            "/api/guess/admin/quality?days=7",
            headers={"Authorization": "Bearer owner-secret-tok"},
        )
    assert res_missing.status_code == 200
    body_missing = res_missing.json()
    assert body_missing["ratings_available"] is False
    assert body_missing["ratings_error"] == "table_missing"
    assert body_missing["owner_ratings_available"] is False
    assert body_missing["owner_ratings_error"] == "table_missing"
    assert any("reason=table_missing" in rec.getMessage() for rec in caplog.records)

    # 2. OperationalError query timeout -> ratings_available=False, ratings_error="query_failed", exception logged
    caplog.clear()

    async def _override_timeout():
        yield _RaisingDb(
            OperationalError(
                "SELECT ...",
                {},
                Exception("canceling statement due to statement timeout"),
            )
        )

    app.dependency_overrides[get_db] = _override_timeout
    with caplog.at_level("ERROR", logger="app.routes.guess_quality"):
        res_err = await client.get(
            "/api/guess/admin/quality?days=7",
            headers={"Authorization": "Bearer owner-secret-tok"},
        )
    assert res_err.status_code == 200
    body_err = res_err.json()
    assert body_err["ratings_available"] is False
    assert body_err["ratings_error"] == "query_failed"
    assert body_err["owner_ratings_available"] is False
    assert body_err["owner_ratings_error"] == "query_failed"
    assert any("reason=query_failed" in rec.getMessage() for rec in caplog.records)


def test_quality_emits_writer_refusal_reason_breakdown_14971():
    """#14971 / #12619: /api/guess/admin/quality emits stored per-reason refusal counts."""
    from types import SimpleNamespace

    from app.utils.guess_quality import build_guess_quality_table

    frozen_pack = _sample_frozen_pack("f1210x")
    editions = [
        SimpleNamespace(
            day_pt=date(2026, 12, 10),
            pack_json=frozen_pack,
            source_snapshot=[
                {
                    "_writer_meta": True,
                    "status": "frozen",
                    "draft_used": True,
                    "fallback_used": False,
                    "writer_metrics": {
                        "cards_written": 15,
                        "spares_written": 6,
                        "second_look_calls": 4,
                        "second_look_refused": 3,
                        "rejections": {
                            "prompt_too_long": 5,
                            "second_look_mismatch": 3,
                            "bad_bool": True,
                            "zero_count": 0,
                            "": 4,
                        },
                    },
                }
            ],
        ),
        SimpleNamespace(
            day_pt=date(2026, 12, 11),
            pack_json={
                "status": "draft",
                "day_pt": "2026-12-11",
                "draft_day_entry": None,
                "writer_failure_reason": "insufficient_valid_cards",
                "writer_metrics": {
                    "cards_written": 10,
                    "spares_written": 0,
                    "second_look_calls": 2,
                    "second_look_refused": 1,
                    "rejections": {
                        "duplicate_subject": 4,
                        "second_look_mismatch": 2,
                        "prompt_too_long": 1,
                    },
                },
                "cards": [],
            },
            source_snapshot=[
                {
                    "_writer_meta": True,
                    "status": "draft_failed",
                    "writer_failure_reason": "insufficient_valid_cards",
                }
            ],
        ),
    ]

    table = build_guess_quality_table(
        editions,
        [],
        end_day=date(2026, 12, 11),
        days=7,
    )
    by_day = {r["day"]: r for r in table["rows"]}
    d10 = by_day["2026-12-10"]["layer1"]
    d11 = by_day["2026-12-11"]["layer1"]

    assert d10["rejections"] == {"prompt_too_long": 5, "second_look_mismatch": 3}
    assert d10["rejections_total"] == 8
    assert d11["rejections"] == {
        "duplicate_subject": 4,
        "second_look_mismatch": 2,
        "prompt_too_long": 1,
    }
    assert d11["rejections_total"] == 7

    assert table["summary"]["rejections_total"] == 15
    assert list(table["summary"]["rejections"].items()) == [
        ("prompt_too_long", 6),
        ("second_look_mismatch", 5),
        ("duplicate_subject", 4),
    ]
