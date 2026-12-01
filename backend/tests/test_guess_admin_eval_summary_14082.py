"""Tests for read-only /api/guess/admin/eval-summary aggregate counts (#14082, #12619)."""

from __future__ import annotations

import inspect
import json
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.routes import guess as guess_routes
from app.routes.admin_utils import ACCOUNT_ADMIN_STATE_ATTR, admin_account_identity
from app.services.database import get_db
from app.utils.guess_daily import DUO_BASE, summarize_guess_eval_window


class _SyncSessionAdapter:
    def __init__(self, session):
        self._session = session

    async def scalars(self, statement):
        return self._session.scalars(statement)

    async def scalar(self, statement):
        return self._session.scalar(statement)


def _chance_pack(answers: list[int]) -> dict:
    return {
        "id": "fixture",
        "code": "p001",
        "perRound": 5,
        "steps": [{"name": "Easy"}, {"name": "Medium"}, {"name": "Hard"}],
        "cards": [
            {"id": f"c{idx}", "kind": "chance", "answer": ans}
            for idx, ans in enumerate(answers)
        ],
    }


def _contains_forbidden_keys_or_values(obj, forbidden_values: set[str]) -> list[str]:
    forbidden_keys = {
        "nickname",
        "nickname_lower",
        "group_code",
        "answers",
        "points",
        "score",
        "step_points",
    }
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k) in forbidden_keys:
                hits.append(f"key:{k}")
            hits.extend(_contains_forbidden_keys_or_values(v, forbidden_values))
    elif isinstance(obj, list):
        for item in obj:
            hits.extend(_contains_forbidden_keys_or_values(item, forbidden_values))
    elif isinstance(obj, str):
        low = obj.lower()
        for val in forbidden_values:
            if val.lower() in low:
                hits.append(f"val:{val}")
    return hits


@pytest.fixture
async def guess_summary_env(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine)
    db_session = SessionLocal()

    monkeypatch.setenv("ADMIN_TOKEN", "test")
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: date(2026, 11, 30))

    async def _override_db():
        yield _SyncSessionAdapter(db_session)

    app.dependency_overrides[get_db] = _override_db

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, db_session

    app.dependency_overrides.clear()
    db_session.close()
    engine.dispose()


def test_summarize_window_exact_boundaries_and_missing_answers():
    end_day = date(2026, 11, 30)
    # Day 29 has chance answer=60 and duo answer=(30, 70); Day 28 has no edition.
    editions = {
        date(2026, 11, 29): {
            "cards": [
                {"id": "c1", "kind": "chance", "answer": 60},
                {
                    "id": "d1",
                    "kind": "duo",
                    "parts": [{"answer": 30}, {"answer": 70}],
                },
                {"id": "s1", "kind": "side", "answer": 80},
            ]
        }
    }
    entries = [
        # Inside window (Nov 29), board alpha, nick=alex -> exact 10pt diff on chance (50 vs 60)
        # and exact 10pt + 11pt diff on duo (40 vs 30 hits; 81 vs 70 misses)
        {
            "day_pt": date(2026, 11, 29),
            "group_code": "boardalpha",
            "nickname_lower": "nickalpha99",
            "answers": [50, 40 * DUO_BASE + 81, 1],
            "step_times": [10, 20, 30],
            "hidden_at": None,
        },
        # Same day, same board alpha, nick=nickbravo99 -> board alpha reaches 2+!
        {
            "day_pt": date(2026, 11, 29),
            "group_code": "boardalpha",
            "nickname_lower": "nickbravo99",
            "answers": [71, 20 * DUO_BASE + 70, 0],
            "step_times": [20, 30, 40],
            "hidden_at": None,
        },
        # Hidden row must not count
        {
            "day_pt": date(2026, 11, 29),
            "group_code": "boardhidden",
            "nickname_lower": "nickalpha99",
            "answers": [60, 30 * DUO_BASE + 70, 1],
            "step_times": [5, 5, 5],
            "hidden_at": datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
        },
        # Next day (Nov 30): nickalpha99 returns on SAME board -> counts; nickbravo99 moves to DIFFERENT board -> no
        {
            "day_pt": date(2026, 11, 30),
            "group_code": "boardalpha",
            "nickname_lower": "nickalpha99",
            "answers": [10, 10, 1],
            "step_times": [15, 25, 35],
            "hidden_at": None,
        },
        {
            "day_pt": date(2026, 11, 30),
            "group_code": "boardother",
            "nickname_lower": "nickbravo99",
            "answers": [10, 10, 1],
            "step_times": [30, 40, 50],
            "hidden_at": None,
        },
        # 2-day gap only (Nov 27 -> Nov 29) for "nickcharlie99" must NOT count as next-day
        {
            "day_pt": date(2026, 11, 27),
            "group_code": "boardgap1",
            "nickname_lower": "nickcharlie99",
            "answers": [10, 10, 1],
            "step_times": [12, 12, 12],
            "hidden_at": None,
        },
        {
            "day_pt": date(2026, 11, 29),
            "group_code": "boardgap1",
            "nickname_lower": "nickcharlie99",
            "answers": [60, 30 * DUO_BASE + 70, 1],
            "step_times": [14, 14, 14],
            "hidden_at": None,
        },
    ]

    out = summarize_guess_eval_window(editions, entries, end_day=end_day, days=7)
    assert out["window_days"] == 7
    assert len(out["per_day"]) == 7
    assert out["finished_games_in_window"] == 6
    assert out["boards_with_two_or_more_in_window"] == 1
    assert out["yesterday"]["day"] == "2026-11-29"

    # When days=14, window summary covers 14 days cleanly
    out_14 = summarize_guess_eval_window(editions, entries, end_day=end_day, days=14)
    assert out_14["window_days"] == 14
    assert len(out_14["per_day"]) == 14
    assert out_14["finished_games_in_window"] == 6
    assert out_14["boards_with_two_or_more_in_window"] == 1
    assert out_14["total_boards_in_window"] == 5
    assert out["yesterday"]["finished_games_joined_board"] == 3
    assert out["yesterday"]["boards_with_two_or_more"] == 1
    assert out["today"]["day"] == "2026-11-30"
    assert out["today"]["finished_games_joined_board"] == 2
    assert out["today"]["boards_with_two_or_more"] == 0

    # Evaluable slider guesses on Nov 29 (3 entries * (1 chance + 2 duo parts) = 9 guesses):
    # - alex: chance 50 vs 60 (hit), duo 40 vs 30 (hit), duo 81 vs 70 (miss) -> 2/3
    # - sam: chance 71 vs 60 (miss), duo 20 vs 30 (hit), duo 70 vs 70 (hit) -> 2/3
    # - mia: chance 60 vs 60 (hit), duo 30 vs 30 (hit), duo 70 vs 70 (hit) -> 3/3
    # Total = 7 / 9
    w10 = out["within_10_points"]
    assert w10["frozen_set_carries_answers"] is True
    assert w10["within_10_count"] == 7
    assert w10["evaluable_guesses"] == 9
    assert w10["share"] == pytest.approx(round(7 / 9, 4))

    # Consecutive-day same-nickname check: only (boardalpha, alex) on Nov 29 -> Nov 30
    # Prior-day pairs across Nov 24..Nov 29: Nov 27 (1: mia), Nov 29 (3: alex, sam, mia) = 4
    snd = out["same_nickname_next_day"]
    assert snd["label"] == "same nickname, next day"
    assert snd["count"] == 1
    assert snd["prior_day_pairs"] == 4
    assert snd["share"] == pytest.approx(0.25)

    # Privacy check: zero nicknames/group_codes in output
    assert (
        _contains_forbidden_keys_or_values(
            out,
            {
                "nickalpha99",
                "nickbravo99",
                "nickcharlie99",
                "boardalpha",
                "boardhidden",
                "boardother",
                "boardgap1",
            },
        )
        == []
    )


def test_summarize_window_when_frozen_set_lacks_slider_answers():
    end_day = date(2026, 11, 30)
    editions = {
        date(2026, 11, 30): {
            "cards": [
                {"id": "c1", "kind": "chance"},  # missing answer
                {"id": "s1", "kind": "side", "answer": 75},
            ]
        }
    }
    entries = [
        {
            "day_pt": date(2026, 11, 30),
            "group_code": "boardxyz1",
            "nickname_lower": "jordan",
            "answers": [60, 1],
            "step_times": [10, 10, 10],
            "hidden_at": None,
        }
    ]
    out = summarize_guess_eval_window(editions, entries, end_day=end_day, days=7)
    assert out["within_10_points"]["frozen_set_carries_answers"] is False
    assert out["within_10_points"]["share"] is None
    assert "does not carry answers" in out["within_10_points"]["note"]


@pytest.mark.asyncio
async def test_guess_admin_eval_summary_route_auth_and_payload(guess_summary_env):
    client, db_session = guess_summary_env

    # Auth failures: missing token, query secret rejected (alone, with bearer, OR with valid admin account), rejected identity
    assert "secret" not in inspect.signature(guess_routes.get_guess_admin_eval_summary).parameters

    res_no_auth = await client.get("/api/guess/admin/eval-summary")
    assert res_no_auth.status_code in (401, 403)

    res_query_secret = await client.get("/api/guess/admin/eval-summary?secret=test")
    assert res_query_secret.status_code in (401, 403)

    res_bearer_plus_query = await client.get(
        "/api/guess/admin/eval-summary?secret=test",
        headers={"Authorization": "Bearer test"},
    )
    assert res_bearer_plus_query.status_code == 403

    async def _allow_account_admin(request: Request):
        setattr(request.state, ACCOUNT_ADMIN_STATE_ATTR, "admin@example.com")

    app.dependency_overrides[admin_account_identity] = _allow_account_admin
    res_account_query_secret = await client.get("/api/guess/admin/eval-summary?secret=test")
    assert res_account_query_secret.status_code == 403
    res_account_ok = await client.get("/api/guess/admin/eval-summary")
    assert res_account_ok.status_code == 200
    app.dependency_overrides.pop(admin_account_identity, None)

    async def _deny_identity():
        raise HTTPException(status_code=403, detail="Not an admin account.")

    app.dependency_overrides[admin_account_identity] = _deny_identity
    res_bad_identity = await client.get(
        "/api/guess/admin/eval-summary",
        headers={"Authorization": "Bearer test"},
    )
    assert res_bad_identity.status_code == 403
    app.dependency_overrides.pop(admin_account_identity, None)

    # Seed 2 days of editions + 3 entries (plus 1 hidden row)
    db_session.add(
        GuessDailyEdition(
            day_pt=date(2026, 11, 29),
            edition_code="p010",
            frozen_at=datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc),
            pack_json=_chance_pack([55]),
            source_snapshot=[],
        )
    )
    db_session.add(
        GuessDailyEdition(
            day_pt=date(2026, 11, 30),
            edition_code="p011",
            frozen_at=datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc),
            pack_json=_chance_pack([70]),
            source_snapshot=[],
        )
    )
    db_session.add_all(
        [
            GuessGroupEntry(
                day_pt=date(2026, 11, 29),
                group_code="famboard1",
                nickname="SecretNickA",
                nickname_lower="secretnicka",
                answers=[50],
                step_times=[12, 18, 24],
                hidden_at=None,
            ),
            GuessGroupEntry(
                day_pt=date(2026, 11, 29),
                group_code="famboard1",
                nickname="SecretNickB",
                nickname_lower="secretnickb",
                answers=[80],
                step_times=[10, 20, 30],
                hidden_at=None,
            ),
            GuessGroupEntry(
                day_pt=date(2026, 11, 30),
                group_code="famboard1",
                nickname="SecretNickA",
                nickname_lower="secretnicka",
                answers=[75],
                step_times=[14, 16, 20],
                hidden_at=None,
            ),
            GuessGroupEntry(
                day_pt=date(2026, 11, 30),
                group_code="famboard2",
                nickname="HiddenNick",
                nickname_lower="hiddennick",
                answers=[70],
                step_times=[5, 5, 5],
                hidden_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    db_session.commit()

    res = await client.get(
        "/api/guess/admin/eval-summary",
        headers={"Authorization": "Bearer test"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["authorized"] is True
    assert body["finished_games_in_window"] == 3
    assert body["boards_with_two_or_more_in_window"] == 1
    assert body["within_10_points"]["within_10_count"] == 2
    assert body["within_10_points"]["evaluable_guesses"] == 3
    assert body["same_nickname_next_day"]["count"] == 1
    assert body["same_nickname_next_day"]["label"] == "same nickname, next day"
    assert body["step_times"]["median_total_seconds"] == 54.0

    # Strict serialized JSON privacy guard
    raw_json = json.dumps(body)
    for secret_str in ("SecretNickA", "SecretNickB", "HiddenNick", "famboard1", "famboard2"):
        assert secret_str.lower() not in raw_json.lower()
    assert (
        _contains_forbidden_keys_or_values(
            body,
            {"secretnicka", "secretnickb", "hiddennick", "famboard1", "famboard2"},
        )
        == []
    )
