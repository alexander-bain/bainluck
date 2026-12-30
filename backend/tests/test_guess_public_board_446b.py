"""Tests for #12619 (446: B) public /guess board, nickname rules, admin hiding, 60s cache, and parity."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.routes import guess as guess_routes
from app.services.database import get_db_rw
from app.utils import guess_daily as gd_mod
from app.utils.guess_daily import (
    GuessEditionUnavailableError,
    GuessEditionUnscheduledError,
    build_daily_pack,
    full_guess,
    full_points,
    is_allowed_nickname_chars,
    is_valid_guess,
    points_for,
    score_step_labels,
    today_pt,
    validate_nickname,
)

PARITY_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "guess" / "scoring_parity_cases.json"
)
NICKNAME_PARITY_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "guess" / "nickname_parity_cases.json"
)


def _detail(market_id: int, outcomes: list[tuple[str, float]], *, stamp: str = "2026-11-27T15:00:00+00:00") -> dict:
    return {
        "id": market_id,
        "name": f"Market {market_id}",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": None,
        "llm_sport_category": None,
        "outcomes": [
            {
                "id": market_id * 100 + i,
                "name": name,
                "probability": prob,
                "status": "open",
                "is_winner": False,
                "is_out": False,
                "kalshi_no_bid": False,
                "rendered_percent": None,
                "source_mark": {"state": "verified"},
                "last_updated": stamp,
            }
            for i, (name, prob) in enumerate(outcomes)
        ],
    }


def _fixture_schedule_446() -> dict:
    return {
        "version": 1,
        "days": {
            "2026-11-28": {
                "steps": [
                    {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
                    {"name": "Medium", "how": "Pick one of four."},
                    {"name": "Hard", "how": "Slide to the number. Closest wins."},
                ],
                "topics": ["Sports", "Money & Tech", "World & Culture"],
                "step_cards": {
                    "easy": [
                        {"id": "e1", "kind": "side", "topic": "Sports", "emoji": "🏆", "extras": ["A", "B"], "prompt": "E1?", "short": "E1", "context": "c", "source": {"market_id": 1001, "outcome_name": "Yes"}},
                        {"id": "e2", "kind": "versus", "topic": "Money & Tech", "emoji": "💡", "prompt": "Which is more likely?", "short": "E2", "context": "c", "options": [{"label": "Opt A", "short": "Opt A", "emoji": "💡", "market_id": 1002, "outcome_name": "Yes"}, {"label": "Opt B", "short": "Opt B", "emoji": "⚡", "market_id": 1003, "outcome_name": "Yes"}]},
                        {"id": "e3", "kind": "side", "topic": "World & Culture", "emoji": "🎬", "extras": ["A", "B"], "prompt": "E3?", "short": "E3", "context": "c", "source": {"market_id": 1004, "outcome_name": "Yes"}},
                        {"id": "e4", "kind": "versus", "topic": "Sports", "emoji": "⚽", "prompt": "Which is more likely?", "short": "E4", "context": "c", "options": [{"label": "Team X", "short": "Team X", "emoji": "⚽", "market_id": 1005, "outcome_name": "Yes"}, {"label": "Team Y", "short": "Team Y", "emoji": "🥅", "market_id": 1006, "outcome_name": "Yes"}]},
                        {"id": "e5", "kind": "side", "topic": "Money & Tech", "emoji": "🔋", "extras": ["A", "B"], "prompt": "E5?", "short": "E5", "context": "c", "source": {"market_id": 1007, "outcome_name": "Yes"}},
                    ],
                    "medium": [
                        {"id": "m1", "kind": "four", "topic": "Sports", "emoji": "🏀", "extras": ["A", "B"], "prompt": "M1?", "short": "M1", "context": "c", "source": {"market_id": 1008, "outcome_name": "Yes"}, "answer_slot": 0},
                        {"id": "m2", "kind": "leader", "topic": "World & Culture", "emoji": "🎭", "independent": False, "market_id": 1009, "prompt": "Which option is most likely for M2?", "short": "M2", "context": "c", "options": [{"label": "C1", "short": "C1", "emoji": "🎭", "outcome_name": "C1"}, {"label": "C2", "short": "C2", "emoji": "🎨", "outcome_name": "C2"}, {"label": "C3", "short": "C3", "emoji": "🎬", "outcome_name": "C3"}, {"label": "C4", "short": "C4", "emoji": "🎵", "outcome_name": "C4"}]},
                        {"id": "m3", "kind": "four", "topic": "Money & Tech", "emoji": "🚀", "extras": ["A", "B"], "prompt": "M3?", "short": "M3", "context": "c", "source": {"market_id": 1010, "outcome_name": "Yes"}, "answer_slot": 1},
                        {"id": "m4", "kind": "leader", "topic": "Sports", "emoji": "🏈", "independent": False, "market_id": 1011, "prompt": "Which team is most likely for M4?", "short": "M4", "context": "c", "options": [{"label": "T1", "short": "T1", "emoji": "🏈", "outcome_name": "T1"}, {"label": "T2", "short": "T2", "emoji": "⚽", "outcome_name": "T2"}, {"label": "T3", "short": "T3", "emoji": "🏀", "outcome_name": "T3"}, {"label": "T4", "short": "T4", "emoji": "⚾", "outcome_name": "T4"}]},
                        {"id": "m5", "kind": "four", "topic": "World & Culture", "emoji": "🌦️", "extras": ["A", "B"], "prompt": "M5?", "short": "M5", "context": "c", "source": {"market_id": 1012, "outcome_name": "Yes"}, "answer_slot": 2},
                    ],
                    "hard": [
                        {"id": "h1", "kind": "chance", "topic": "Sports", "emoji": "🥇", "extras": ["A", "B"], "prompt": "H1?", "short": "H1", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 1013, "outcome_name": "Yes"}},
                        {"id": "h2", "kind": "chance", "topic": "World & Culture", "emoji": "🎵", "extras": ["A", "B"], "prompt": "H2?", "short": "H2", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 1014, "outcome_name": "Yes"}},
                        {"id": "h3", "kind": "chance", "topic": "Money & Tech", "emoji": "🏛️", "extras": ["A", "B"], "prompt": "H3?", "short": "H3", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 1015, "outcome_name": "Yes"}},
                        {"id": "h4", "kind": "chance", "topic": "World & Culture", "emoji": "🌍", "extras": ["A", "B"], "prompt": "H4?", "short": "H4", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 1016, "outcome_name": "Yes"}},
                        {"id": "h5", "kind": "chance", "topic": "Sports", "emoji": "🎾", "extras": ["A", "B"], "prompt": "H5?", "short": "H5", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 1017, "outcome_name": "Yes"}},
                    ],
                },
                "spares": {
                    "easy": [
                        {"id": "se1", "kind": "side", "topic": "Sports", "emoji": "🏟️", "extras": ["A", "B"], "prompt": "SE1?", "short": "SE1", "context": "c", "source": {"market_id": 1020, "outcome_name": "Yes"}},
                        {"id": "se2", "kind": "side", "topic": "World & Culture", "emoji": "📖", "extras": ["A", "B"], "prompt": "SE2?", "short": "SE2", "context": "c", "source": {"market_id": 1021, "outcome_name": "Yes"}},
                    ],
                    "medium": [],
                    "hard": [],
                },
            }
        },
    }


def _baseline_details_446() -> dict[int, dict]:
    return {
        1001: _detail(1001, [("Yes", 0.31)]),
        1002: _detail(1002, [("Yes", 0.22)]),
        1003: _detail(1003, [("Yes", 0.61)]),
        1004: _detail(1004, [("Yes", 0.72)]),
        1005: _detail(1005, [("Yes", 0.64)]),
        1006: _detail(1006, [("Yes", 0.29)]),
        1007: _detail(1007, [("Yes", 0.33)]),
        1008: _detail(1008, [("Yes", 0.18)]),
        1009: _detail(1009, [("C1", 0.45), ("C2", 0.25), ("C3", 0.18), ("C4", 0.12)]),
        1010: _detail(1010, [("Yes", 0.41)]),
        1011: _detail(1011, [("T1", 0.12), ("T2", 0.20), ("T3", 0.46), ("T4", 0.22)]),
        1012: _detail(1012, [("Yes", 0.67)]),
        1013: _detail(1013, [("Yes", 0.34)]),
        1014: _detail(1014, [("Yes", 0.12)]),
        1015: _detail(1015, [("Yes", 0.88)]),
        1016: _detail(1016, [("Yes", 0.62)]),
        1017: _detail(1017, [("Yes", 0.41)]),
        # Spare 1: low side (Sports)
        1020: _detail(1020, [("Yes", 0.24)]),
        # Spare 2: high side (World & Culture)
        1021: _detail(1021, [("Yes", 0.78)]),
    }


class _CountingSyncAsyncSession:
    def __init__(self, session):
        self._session = session
        self.read_queries = 0

    def get_bind(self):
        return self._session.get_bind()

    def add(self, instance):
        self._session.add(instance)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    @contextlib.asynccontextmanager
    async def begin_nested(self):
        nested = self._session.begin_nested()
        try:
            yield nested
            nested.commit()
        except Exception:
            nested.rollback()
            raise

    async def execute(self, statement, params=None):
        self.read_queries += 1
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        self.read_queries += 1
        return self._session.scalar(statement)

    async def scalars(self, statement):
        self.read_queries += 1
        return self._session.scalars(statement)


def _contains_forbidden_group_code(obj, forbidden_codes: set[str]) -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "group_code":
                hits.append("key:group_code")
            if isinstance(v, str) and v in forbidden_codes:
                hits.append(f"val:{v}")
            hits.extend(_contains_forbidden_group_code(v, forbidden_codes))
    elif isinstance(obj, list):
        for item in obj:
            hits.extend(_contains_forbidden_group_code(item, forbidden_codes))
    return hits


@pytest.fixture
async def public_board_env(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine)
    db_session = SessionLocal()
    counter = _CountingSyncAsyncSession(db_session)
    details_store = _baseline_details_446()
    sched_store = _fixture_schedule_446()
    guess_routes._reset_rate_limits_for_tests()

    clock = {"now": datetime(2026, 11, 28, 16, 30, tzinfo=timezone.utc)}
    orig_freeze = gd_mod.get_or_freeze_daily_edition

    async def _frozen_now_get(db, requested_day=None, *, now_utc=None, schedule=None, market_details=None):
        return await orig_freeze(
            db,
            requested_day,
            now_utc=now_utc or clock["now"],
            schedule=schedule or sched_store,
            market_details=market_details if market_details is not None else details_store,
        )

    monkeypatch.setattr(guess_routes, "get_or_freeze_daily_edition", _frozen_now_get)
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: today_pt(now or clock["now"]))
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-secret-446b")

    async def _override_rw():
        yield counter

    app.dependency_overrides[get_db_rw] = _override_rw

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, db_session, counter, details_store, sched_store, clock

    app.dependency_overrides.clear()
    guess_routes._reset_rate_limits_for_tests()
    db_session.close()
    engine.dispose()


def test_shared_scoring_parity_fixture():
    data = json.loads(PARITY_PATH.read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) >= 12
    for case in cases:
        card = case["card"]
        guess = case["guess"]
        assert is_valid_guess(card, guess) is case["valid"], case["name"]
        assert full_guess(card) == case["full_guess"], case["name"]
        assert full_points(card) == case["full_points"], case["name"]
        assert points_for(card, guess) == case["points"], case["name"]


@pytest.mark.parametrize(
    ("raw", "allowed"),
    [
        ("Casey", True),
        ("Ann 2", True),
        ("José", True),
        ("Zoë", True),
        ("Søren", True),
        ("Daphné", True),
        ("Casey Q.", True),
        ("Matt Watson", True),
        ("Scott Watts", True),
        ("Christopher", True),
        ("O'Brien", True),
        ("Mary-Kate", True),
        ("Jean-Luc", True),
        ("Cass", True),
        ("Essex", True),
        ("Nigel", True),
        ("O'Connor", True),
        ("O’Connor", True),
        ("Mary-Jane", True),
        ("Sam 99", True),
        ("Cassie", True),
        ("Dickinson", True),
        ("Titus", True),
        ("Cummins", True),
        ("Łukasz", True),
        ("Þór", True),
        ("Straße", True),
        ("Nguyễn", True),
        ("J.R.", True),
        ("Yıldız", True),
        ("İbrahim", True),
        ("Casey!", False),
        ("bad_name", False),
        ("---", False),
        ("...", False),
        ("🔥Casey", False),
        ("ƒuck", False),
        ("ƒ", False),
        ("ꜰᴜᴄᴋ", False),
        ("fᴜck", False),
        ("ɐɓɔ", False),
        ("shıt", False),
        ("dıck", False),
        ("bıtch", False),
        ("Fuck", False),
        ("f u c k", False),
        ("fu ck", False),
        ("f.u.c.k", False),
        ("fück", False),
        ("sh1t", False),
        ("5 h 1 7", False),
        ("shît", False),
        ("asshole", False),
        ("Dick", False),
        ("dick", False),
        ("The Coin", False),
    ],
)
def test_validate_nickname_rules_and_no_scunthorpe(raw, allowed):
    clean, err = validate_nickname(raw)
    if allowed:
        assert clean and err is None
    else:
        assert clean == "" and isinstance(err, str) and err


def test_shared_nickname_parity_fixture():
    data = json.loads(NICKNAME_PARITY_PATH.read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) >= 45
    for case in cases:
        raw = case["raw"]
        assert is_allowed_nickname_chars(raw) is case["chars_allowed"], raw
        clean, err = validate_nickname(raw)
        if case["server_allowed"]:
            assert clean and err is None, raw
        else:
            assert clean == "" and isinstance(err, str) and err, raw
            reason = case["reason"]
            if reason == "chars":
                assert ("letters, numbers" in err) or ("valid nickname" in err), (raw, err)
            elif reason == "rude":
                assert "another nickname for the board" in err, (raw, err)
            elif reason == "reserved":
                assert "taken by the house" in err, (raw, err)


@pytest.mark.asyncio
async def test_refused_nickname_returns_422_with_reader_reason(public_board_env):
    client, *_ = public_board_env
    today_res = await client.get("/api/guess/today")
    assert today_res.status_code == 200
    pack = today_res.json()["pack"]
    answers = [full_guess(c) for c in pack["cards"]]

    for bad_name in ("Casey!", "bad_name", "f u c k", "sh1t"):
        res = await client.post(
            "/api/guess/groups/famcode0001/entries",
            json={
                "day": "2026-11-28",
                "nickname": bad_name,
                "answers": answers,
                "step_times": [10, 12, 15],
            },
        )
        assert res.status_code == 422
        body = res.json()
        assert body["reason"] == "nickname_refused"
        assert "another" in body["detail"].lower()


@pytest.mark.asyncio
async def test_public_board_paging_order_privacy_cache_and_admin_hide(public_board_env):
    client, db_session, counter, _, _, _ = public_board_env
    today_res = await client.get("/api/guess/today")
    pack = today_res.json()["pack"]
    best = [full_guess(c) for c in pack["cards"]]

    # Seed 14 entries across multiple groups (using distinct IP headers + groups so rate limit allows all)
    group_codes = {"alpha1111", "beta22222", "gamma3333"}
    created_ids: dict[str, int] = {}
    for idx in range(14):
        code = ("alpha1111", "beta22222", "gamma3333")[idx % 3]
        nick = "Rowdy" if idx == 5 else f"Player {idx + 1}"
        # Give distinct scores by slightly perturbing hard slider answers
        answers = list(best)
        for j in range(10, 15):
            answers[j] = max(0, min(100, best[j] + idx))
        res = await client.post(
            f"/api/guess/groups/{code}/entries",
            headers={"x-forwarded-for": f"10.0.0.{idx + 10}"},
            json={
                "day": "2026-11-28",
                "nickname": nick,
                "answers": answers,
                "step_times": [10 + idx, 12 + idx, 15 + idx],
            },
        )
        assert res.status_code == 201, res.text
        group_entries = res.json()["entries"]
        me_in_group = next(e for e in group_entries if e["nickname"] == nick)
        created_ids[nick] = me_in_group["entry_id"]

    # Page 1 (10 rows of 14), no group_code leaked, best-first order, step_labels present
    counter.read_queries = 0
    p1 = await client.get("/api/guess/board?day=2026-11-28&page=1&page_size=10")
    assert p1.status_code == 200
    assert counter.read_queries > 0
    b1 = p1.json()
    assert b1["total_count"] == 14
    assert b1["total_pages"] == 2
    assert b1["page"] == 1
    assert len(b1["entries"]) == 10
    assert b1["entries"][0]["rank"] == 1
    assert b1["entries"][0]["step_labels"] == score_step_labels(pack, best, [50, 75, 100])
    assert _contains_forbidden_group_code(b1, group_codes) == []

    # Repeat read for page 2 WITH entry_id on page 2 -> served from 60s cache with ZERO DB queries!
    counter.read_queries = 0
    p2 = await client.get(
        f"/api/guess/board?day=2026-11-28&page=2&page_size=10&entry_id={created_ids['Player 13']}"
    )
    assert p2.status_code == 200
    assert counter.read_queries == 0
    b2 = p2.json()
    assert len(b2["entries"]) == 4
    assert b2["me"]["entry_id"] == created_ids["Player 13"]
    assert b2["me"]["nickname"] != "Player 13"
    assert any(
        e["entry_id"] == created_ids["Player 13"] and e["nickname"] == b2["me"]["nickname"]
        for e in b2["entries"]
    )
    assert "Player 13" not in json.dumps(b2)
    assert _contains_forbidden_group_code(b2, group_codes) == []

    # Admin hide requires header bearer auth (not missing, not ?secret=)
    rowdy_id = created_ids["Rowdy"]
    unauth = await client.post(f"/api/guess/admin/entries/{rowdy_id}/hide?secret=test-admin-secret-446b")
    assert unauth.status_code in (401, 403)

    hide_res = await client.post(
        f"/api/guess/admin/entries/{rowdy_id}/hide",
        headers={"Authorization": "Bearer test-admin-secret-446b"},
    )
    assert hide_res.status_code == 200
    assert hide_res.json()["status"] == "hidden"

    # Row stays in DB with hidden_at set (never deleted)
    db_row = db_session.scalar(select(GuessGroupEntry).where(GuessGroupEntry.id == rowdy_id))
    assert db_row is not None and db_row.hidden_at is not None

    # Hidden entry is gone from BOTH boards (and cache was invalidated!)
    grp_after = await client.get("/api/guess/groups/gamma3333?day=2026-11-28")
    assert grp_after.status_code == 200
    assert all(e["entry_id"] != rowdy_id for e in grp_after.json()["entries"])

    pub_after_1 = await client.get(
        f"/api/guess/board?day=2026-11-28&page=1&page_size=25&entry_id={rowdy_id}"
    )
    assert pub_after_1.status_code == 200
    pub_json = pub_after_1.json()
    assert pub_json["total_count"] == 13
    assert pub_json["me"] is None
    assert all(e["entry_id"] != rowdy_id for e in pub_json["entries"])

    # Admin hidden list rejects unauthenticated callers and lists Rowdy cleanly for admin (zero group_code)
    unauth_hidden = await client.get("/api/guess/admin/hidden?day=2026-11-28")
    assert unauth_hidden.status_code in (401, 403)

    hidden_list = await client.get(
        "/api/guess/admin/hidden?day=2026-11-28&group_code=gamma3333",
        headers={"Authorization": "Bearer test-admin-secret-446b"},
    )
    assert hidden_list.status_code == 200
    hidden_json = hidden_list.json()
    assert hidden_json["authorized"] is True
    assert [e["entry_id"] for e in hidden_json["entries"]] == [rowdy_id]
    assert hidden_json["entries"][0]["in_group"] is True
    assert _contains_forbidden_group_code(hidden_json, group_codes) == []

    # Admin unhide ("Put back") clears hidden_at and restores Rowdy on BOTH boards
    unauth_unhide = await client.post(f"/api/guess/admin/entries/{rowdy_id}/unhide")
    assert unauth_unhide.status_code in (401, 403)

    unhide_res = await client.post(
        f"/api/guess/admin/entries/{rowdy_id}/unhide",
        headers={"Authorization": "Bearer test-admin-secret-446b"},
    )
    assert unhide_res.status_code == 200
    assert unhide_res.json()["status"] == "visible"

    db_session.expire_all()
    restored_row = db_session.scalar(select(GuessGroupEntry).where(GuessGroupEntry.id == rowdy_id))
    assert restored_row is not None and restored_row.hidden_at is None

    grp_restored = await client.get("/api/guess/groups/gamma3333?day=2026-11-28")
    assert grp_restored.status_code == 200
    assert any(e["entry_id"] == rowdy_id for e in grp_restored.json()["entries"])

    pub_restored = await client.get(
        f"/api/guess/board?day=2026-11-28&page=1&page_size=25&entry_id={rowdy_id}"
    )
    assert pub_restored.status_code == 200
    assert pub_restored.json()["total_count"] == 14
    assert pub_restored.json()["me"]["entry_id"] == rowdy_id


@pytest.mark.asyncio
async def test_past_day_board_404_is_short_cached(public_board_env):
    client, _, counter, _, _, _ = public_board_env
    counter.read_queries = 0
    first = await client.get("/api/guess/board?day=2026-11-26")
    assert first.status_code == 404
    assert counter.read_queries > 0

    counter.read_queries = 0
    second = await client.get("/api/guess/board?day=2026-11-26")
    assert second.status_code == 404
    assert counter.read_queries == 0


@pytest.mark.asyncio
async def test_unscheduled_day_returns_503_with_unscheduled_reason(public_board_env):
    assert issubclass(GuessEditionUnscheduledError, GuessEditionUnavailableError)
    client, _, _, _, _, clock = public_board_env
    clock["now"] = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)
    res = await client.get("/api/guess/today")
    assert res.status_code == 503
    body = res.json()
    assert body["reason"] == "unscheduled"
    assert body["detail"] == "No new cards today. Here is the latest set."


def test_build_daily_pack_tries_next_spare_when_first_spare_breaks_whole_day_invariants():
    sched = copy.deepcopy(_fixture_schedule_446()["days"]["2026-11-28"])
    details = copy.deepcopy(_baseline_details_446())
    # Drop primary e3 (high >50% World & Culture), making all 4 remaining Easy cards have:
    # e1 (<50, Sports), e2 (versus, Money), e4 (versus, Sports), e5 (<50, Money).
    # Topic counts at primaries-minus-e3: Sports=5, Money=5, World & Culture=4 -> wait force World & Culture to 2 if swapped wrong!
    # Also note remaining sides e1 (<50) and e5 (<50) are BOTH <50%!
    # So replacing e3 with se1 (ALSO <50%) breaks the whole-day Easy step invariant (both <50 and >50 sides required),
    # while se2 (>50% side, World & Culture) satisfies _validate_pack_invariants!
    details[1004]["outcomes"][0]["probability"] = 0.0
    details[1004]["outcomes"][0]["status"] = "settled"

    pack, provenance = build_daily_pack(
        date(2026, 11, 28),
        sched,
        details,
        datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc),
    )
    easy_ids = [c["id"] for c in pack["cards"][:5]]
    assert "se2" in easy_ids
    assert "se1" not in easy_ids
    assert len(pack["cards"]) == 15
    assert any(p.get("card_id") == "se2" and p.get("swapped_from_slot") == "e3" for p in provenance)


def _walk_keys(obj: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k))
            keys |= _walk_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            keys |= _walk_keys(item)
    return keys


@pytest.mark.asyncio
async def test_public_board_before_playing_has_no_entry_id_cards_or_answers_467a(public_board_env):
    client, _, _, _, _, _ = public_board_env
    today_res = await client.get("/api/guess/today")
    pack = today_res.json()["pack"]
    best = [full_guess(c) for c in pack["cards"]]

    for idx, nick in enumerate(("Daphné", "Casey Q.")):
        answers = list(best)
        answers[14] = max(0, min(100, best[14] - idx * 5))
        res = await client.post(
            "/api/guess/groups/preplay11/entries",
            headers={"x-forwarded-for": f"10.1.0.{idx + 1}"},
            json={
                "day": "2026-11-28",
                "nickname": nick,
                "answers": answers,
                "step_times": [10, 12, 14],
            },
        )
        assert res.status_code == 201, res.text

    res = await client.get("/api/guess/board?day=2026-11-28&page=1&page_size=20")
    assert res.status_code == 200
    assert res.headers.get("cache-control") == "public, max-age=60"
    payload = res.json()
    assert payload["me"] is None
    assert payload["total_count"] == 2
    assert len(payload["entries"]) == 2
    assert [e["nickname"] for e in payload["entries"]] != ["Daphné", "Casey Q."]
    assert "Daphné" not in json.dumps(payload)
    assert "Casey Q." not in json.dumps(payload)

    expected_entry_keys = {
        "rank",
        "entry_id",
        "nickname",
        "points",
        "step_points",
        "step_labels",
        "total_time_seconds",
        "is_signed_in",
    }
    for entry in payload["entries"]:
        assert set(entry.keys()) == expected_entry_keys

    all_keys = _walk_keys(payload)
    assert all_keys.isdisjoint({"answers", "group_code", "cards", "prompt"})
    assert _contains_forbidden_group_code(payload, {"preplay11"}) == []
    dumped = json.dumps(payload)
    for card in pack["cards"]:
        assert card["prompt"] not in dumped


@pytest.mark.asyncio
async def test_public_board_dedups_same_name_and_answers_while_preserving_distinct_players(public_board_env):
    client, db_session, _, _, _, _ = public_board_env
    today_res = await client.get("/api/guess/today")
    pack = today_res.json()["pack"]
    best = [full_guess(c) for c in pack["cards"]]
    alt = list(best)
    alt[14] = max(0, min(100, best[14] - 5 if best[14] >= 5 else best[14] + 5))

    # Same player name (different case) and identical 15 answers posted to two groups -> one public row.
    res1 = await client.post(
        "/api/guess/groups/dedup1111/entries",
        headers={"x-forwarded-for": "10.2.0.1"},
        json={"day": "2026-11-28", "nickname": "Casey", "answers": best, "step_times": [10, 12, 14]},
    )
    assert res1.status_code == 201, res1.text
    id1 = res1.json()["entry_id"]

    res2 = await client.post(
        "/api/guess/groups/dedup2222/entries",
        headers={"x-forwarded-for": "10.2.0.2"},
        json={"day": "2026-11-28", "nickname": "casey", "answers": best, "step_times": [10, 12, 14]},
    )
    assert res2.status_code == 201, res2.text
    id2 = res2.json()["entry_id"]
    assert id2 != id1

    # Same answers/step_times under a different name ("Sam") now dedups to one game (#15561);
    # a distinct step_times vector with the same answers/score stays a separate row.
    res3 = await client.post(
        "/api/guess/groups/dedup3333/entries",
        headers={"x-forwarded-for": "10.2.0.3"},
        json={"day": "2026-11-28", "nickname": "Sam", "answers": best, "step_times": [10, 12, 15]},
    )
    assert res3.status_code == 201, res3.text

    # Same name with a DIFFERENT 15-answer game stays a separate row.
    res4 = await client.post(
        "/api/guess/groups/dedup4444/entries",
        headers={"x-forwarded-for": "10.2.0.4"},
        json={"day": "2026-11-28", "nickname": "Casey", "answers": alt, "step_times": [11, 13, 15]},
    )
    assert res4.status_code == 201, res4.text

    board_res = await client.get(f"/api/guess/board?day=2026-11-28&entry_id={id2}")
    assert board_res.status_code == 200
    board = board_res.json()
    assert board["total_count"] == 3
    assert [e["entry_id"] for e in board["entries"]] == [
        id1,
        res3.json()["entry_id"],
        res4.json()["entry_id"],
    ]
    assert len({e["nickname"] for e in board["entries"]}) == 3
    assert "Casey" not in json.dumps(board)
    assert "Sam" not in json.dumps(board)
    assert board["me"]["entry_id"] == id1


@pytest.mark.asyncio
async def test_public_board_carries_pure_luck_row_with_slider_and_legacy_50_fallback(public_board_env):
    client, db_session, _, _, _, _ = public_board_env
    today_res = await client.get("/api/guess/today")
    pack = today_res.json()["pack"]
    sliders = pack.get("coinSliders")
    assert sliders is not None and sliders[:10] == [None] * 10
    assert all(isinstance(v, int) and 0 <= v <= 100 for v in sliders[10:])

    # Highest possible human game sits above Pure Luck; zero-point game sits below Pure Luck.
    best = [full_guess(c) for c in pack["cards"]]
    worst = [
        ((full_guess(c) + 1) % gd_mod.option_count(c))
        if gd_mod.is_tap(c)
        else (0 if int(c["answer"]) > 50 else 100)
        for c in pack["cards"]
    ]
    r_top = await client.post(
        "/api/guess/groups/plrank11/entries",
        headers={"x-forwarded-for": "10.3.0.1"},
        json={"day": "2026-11-28", "nickname": "Topper", "answers": best, "step_times": [10, 10, 10]},
    )
    assert r_top.status_code == 201, r_top.text
    r_trail = await client.post(
        "/api/guess/groups/plrank22/entries",
        headers={"x-forwarded-for": "10.3.0.2"},
        json={"day": "2026-11-28", "nickname": "Trailing", "answers": worst, "step_times": [10, 10, 10]},
    )
    assert r_trail.status_code == 201, r_trail.text

    board = (await client.get("/api/guess/board?day=2026-11-28")).json()
    assert board["total_count"] == 2
    pl = board["pure_luck"]
    assert pl["nickname"] == "Pure Luck"
    assert pl["is_pure_luck"] is True
    assert pl["points"] == sum(pl["step_points"])
    assert pl["rank"] == 2  # Behind Topper (rank 1), ahead of Trailing
    assert [e["entry_id"] for e in board["entries"]] == [
        r_top.json()["entry_id"],
        r_trail.json()["entry_id"],
    ]
    assert "Topper" not in json.dumps(board)
    assert "Trailing" not in json.dumps(board)

    # Expected Pure Luck score matches pack coinTaps + coinSliders exactly.
    expected_answers = [
        pack["coinTaps"][i] if i < 10 else sliders[i]
        for i in range(15)
    ]
    expected_scored = gd_mod.score_answers(pack, expected_answers, [0, 0, 0])
    assert pl["points"] == expected_scored["points"]
    assert pl["step_points"] == expected_scored["step_points"]
    assert pl["step_labels"] == expected_scored["step_labels"]

    # A set stored without coinSliders falls back to 50 (middle of each slider).
    edition = db_session.scalar(select(GuessDailyEdition).where(GuessDailyEdition.day_pt == date(2026, 11, 28)))
    assert edition is not None
    legacy_pack = copy.deepcopy(edition.pack_json)
    legacy_pack.pop("coinSliders", None)
    legacy_row = gd_mod.build_pure_luck_board_row(legacy_pack, [])
    assert legacy_row is not None
    legacy_answers = [
        legacy_pack["coinTaps"][i] if i < 10 else 50
        for i in range(15)
    ]
    legacy_scored = gd_mod.score_answers(legacy_pack, legacy_answers, [0, 0, 0])
    assert legacy_row["points"] == legacy_scored["points"]
    assert legacy_row["step_points"] == legacy_scored["step_points"]


@pytest.mark.asyncio
async def test_public_board_score_curve_704a_random_below_30_and_players_at_30(public_board_env):
    client, db_session, _, _, _, _ = public_board_env
    today_res = await client.get("/api/guess/today")
    pack = today_res.json()["pack"]

    random_counts = pack.get("randomScoreCounts")
    assert isinstance(random_counts, dict) and sum(random_counts.values()) == 10_000
    assert all(int(k) >= 0 and isinstance(v, int) and v > 0 for k, v in random_counts.items())

    # Legacy pack without stored randomScoreCounts computes the exact same deterministic curve.
    edition = db_session.scalar(select(GuessDailyEdition).where(GuessDailyEdition.day_pt == date(2026, 11, 28)))
    assert edition is not None
    legacy_pack = copy.deepcopy(edition.pack_json)
    legacy_pack.pop("randomScoreCounts", None)
    assert gd_mod.random_score_counts_for_pack(legacy_pack) == random_counts

    # With < 30 real players (including 1 submitted game), board uses 10,000 random games.
    sample_answers = [full_guess(c) for c in pack["cards"]]
    res_one = await client.post(
        "/api/guess/groups/curve001/entries",
        headers={"x-forwarded-for": "10.4.0.1"},
        json={"day": "2026-11-28", "nickname": "First", "answers": sample_answers, "step_times": [5, 5, 5]},
    )
    assert res_one.status_code == 201, res_one.text

    b1 = (await client.get("/api/guess/board?day=2026-11-28")).json()
    assert b1["player_count"] == 1
    curve1 = b1["score_curve"]
    assert curve1["source"] == "random_games"
    assert curve1["sample_count"] == 10_000
    assert curve1["player_count"] == 1
    assert curve1["player_threshold"] == 30
    assert curve1["random_games_count"] == 10_000
    assert curve1["random_counts"] == random_counts
    assert sum(curve1["player_counts"].values()) == 1

    # Add 29 more distinct real players (total 30) -> curve switches to real players.
    for i in range(2, 31):
        res_n = await client.post(
            f"/api/guess/groups/curv{i:04d}/entries",
            headers={"x-forwarded-for": f"10.5.0.{i}"},
            json={"day": "2026-11-28", "nickname": f"Player{i}", "answers": sample_answers, "step_times": [5, 5, 5 + i]},
        )
        assert res_n.status_code == 201, res_n.text

    b30 = (await client.get("/api/guess/board?day=2026-11-28")).json()
    assert b30["player_count"] == 30
    assert b30["total_count"] == 30  # Pure Luck is never counted as a real player
    curve30 = b30["score_curve"]
    assert curve30["source"] == "players"
    assert curve30["sample_count"] == 30
    assert curve30["player_count"] == 30
    assert sum(curve30["player_counts"].values()) == 30
    assert curve30["random_games_count"] == 10_000


@pytest.mark.asyncio
async def test_board_keeps_a_confirmed_finish_when_an_older_read_fills_the_cache(
    public_board_env, monkeypatch
):
    client, _, _, _, _, _ = public_board_env
    today = await client.get("/api/guess/today")
    day = today.json()["day"]
    answers = [full_guess(card) for card in today.json()["pack"]["cards"]]
    captured = asyncio.Event()
    release = asyncio.Event()
    build = guess_routes.build_public_board_snapshot

    async def pause_first_read(db, edition):
        result = await build(db, edition)
        if not captured.is_set():
            captured.set()
            await release.wait()
        return result

    monkeypatch.setattr(guess_routes, "build_public_board_snapshot", pause_first_read)
    slow_read = asyncio.create_task(client.get(f"/api/guess/board?day={day}"))
    try:
        await asyncio.wait_for(captured.wait(), timeout=5)
        saved = await client.post(
            "/api/guess/groups/crew123456/entries",
            json={
                "day": day,
                "nickname": "Player",
                "answers": answers,
                "step_times": [1, 2, 3],
            },
        )
        assert saved.status_code == 201
    finally:
        release.set()
        await slow_read

    entry_id = saved.json()["entry_id"]
    board = await client.get(f"/api/guess/board?day={day}&entry_id={entry_id}")
    assert board.status_code == 200
    assert board.json()["me"] is not None
    assert board.json()["me"]["entry_id"] == entry_id


@pytest.mark.asyncio
async def test_public_board_dedups_same_game_across_names_keeping_earliest_15561(
    public_board_env,
):
    client, db_sess, _, _, _, _ = public_board_env
    today = await client.get("/api/guess/today")
    day = today.json()["day"]
    answers = [full_guess(card) for card in today.json()["pack"]["cards"]]
    r1 = await client.post(
        "/api/guess/groups/crew111111/entries",
        headers={"x-forwarded-for": "10.6.0.1"},
        json={"day": day, "nickname": "FirstName", "answers": answers, "step_times": [4, 5, 6]},
    )
    assert r1.status_code == 201
    r2 = await client.post(
        "/api/guess/groups/crew222222/entries",
        headers={"x-forwarded-for": "10.6.0.2"},
        json={"day": day, "nickname": "SecondName", "answers": answers, "step_times": [4, 5, 6]},
    )
    assert r2.status_code == 201

    id1 = r1.json()["entry_id"]
    id2 = r2.json()["entry_id"]
    assert id2 > id1

    board = await client.get(f"/api/guess/board?day={day}&entry_id={id2}")
    assert board.status_code == 200
    body = board.json()
    assert len(body["entries"]) == 1
    assert body["entries"][0]["entry_id"] == id1
    assert body["me"] is not None
    assert body["me"]["entry_id"] == id1
    assert db_sess.query(GuessGroupEntry).filter(GuessGroupEntry.day_pt == date.fromisoformat(day)).count() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("alias_first", [True, False], ids=["alias-first", "canonical-first"])
async def test_typed_public_board_shared_rank_keeps_names_request_local_16138(
    public_board_env, monkeypatch, alias_first,
):
    client, _, _, _, _, _ = public_board_env
    today = (await client.get("/api/guess/today")).json()
    day = today["day"]
    monkeypatch.setattr(gd_mod, "TYPED_NAMES_SWITCH_DAY", date.fromisoformat(day))
    answers = [full_guess(card) for card in today["pack"]["cards"]]

    async def submit(group, name, seconds):
        response = await client.post(
            f"/api/guess/groups/{group}/entries",
            json={"day": day, "nickname": name, "answers": answers, "step_times": [4, 5, seconds]},
        )
        assert response.status_code == 201
        return response.json()["entry_id"]

    first = await submit("crew111111", "FirstName", 6)
    alias = await submit("crew222222", "SecondName", 6)
    other = await submit("crew333333", "GameThree", 7)

    async def board(entry_id=None, **options):
        params = {"day": day, "typed_names": True, **options}
        if entry_id is not None:
            params["entry_id"] = entry_id
        response = await client.get("/api/guess/board", params=params)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert "_typed_nickname" not in response.text
        assert "_entry_id_aliases" not in response.text
        return response.json()

    # Both request orders must be safe on a cold snapshot and on the same cached page.
    order = (alias, first) if alias_first else (first, alias)
    neutral = f"Player {first % 10000:04d}"
    for requested in (*order, *order):
        body = await board(requested)
        assert body["player_count"] == body["total_count"] == 2
        shared, distinct = body["entries"]
        assert body["me"] == shared
        assert shared["entry_id"] == first
        assert shared["rank"] == distinct["rank"] == 1
        assert shared["nickname"] == (neutral if requested == alias else "FirstName")
        assert (distinct["entry_id"], distinct["nickname"]) == (other, "GameThree")

    off_page = await board(alias, page=2, page_size=1)
    assert off_page["entries"] == [distinct]
    assert off_page["me"] == {**shared, "nickname": neutral}
    assert (await board(other))["me"] == distinct
    assert (await board())["entries"][0]["nickname"] == "FirstName"
    assert (await board(other + 1000))["me"] is None
    assigned = await board(alias, typed_names=False)
    assert assigned["me"] == (await board(first, typed_names=False))["me"]
    assert assigned["me"]["nickname"] not in {neutral, "FirstName", "SecondName"}


@pytest.mark.asyncio
async def test_public_board_keeps_two_different_games_with_same_points_15561(
    public_board_env,
):
    client, _, _, _, _, _ = public_board_env
    today = await client.get("/api/guess/today")
    day = today.json()["day"]
    base = [full_guess(card) for card in today.json()["pack"]["cards"]]
    r1 = await client.post(
        "/api/guess/groups/crew111111/entries",
        headers={"x-forwarded-for": "10.7.0.1"},
        json={"day": day, "nickname": "GameOne", "answers": base, "step_times": [4, 5, 6]},
    )
    assert r1.status_code == 201
    # Same points via swapped guesses on two cards (or shifted +/-1):
    alt = list(base)
    alt[0] = max(0, min(100, base[0] - 1 if base[0] >= 1 else base[0] + 1))
    alt[1] = max(0, min(100, base[1] + 1 if base[1] <= 99 else base[1] - 1))
    r2 = await client.post(
        "/api/guess/groups/crew222222/entries",
        headers={"x-forwarded-for": "10.7.0.2"},
        json={"day": day, "nickname": "GameTwo", "answers": alt, "step_times": [4, 5, 6]},
    )
    assert r2.status_code == 201
    # Same answers with different step_times is also a distinct game:
    r3 = await client.post(
        "/api/guess/groups/crew333333/entries",
        headers={"x-forwarded-for": "10.7.0.3"},
        json={"day": day, "nickname": "GameThree", "answers": base, "step_times": [4, 5, 7]},
    )
    assert r3.status_code == 201

    board = await client.get(f"/api/guess/board?day={day}")
    assert board.status_code == 200
    assert len(board.json()["entries"]) == 3


@pytest.mark.asyncio
async def test_save_same_game_under_second_name_in_same_group_returns_existing_without_key_15561(
    public_board_env, monkeypatch
):
    client, db_sess, _, _, _, _ = public_board_env
    monkeypatch.setenv("GUESS_ENTRY_RENAME_SECRET", "test-rename-secret-15561")
    today = await client.get("/api/guess/today")
    day = today.json()["day"]
    answers = [full_guess(card) for card in today.json()["pack"]["cards"]]

    r1 = await client.post(
        "/api/guess/groups/crew123456/entries",
        headers={"x-forwarded-for": "10.8.0.1"},
        json={"day": day, "nickname": "Alpha", "answers": answers, "step_times": [2, 3, 4]},
    )
    assert r1.status_code == 201
    d1 = r1.json()
    assert d1.get("entry_key")

    # Same game under a new name in the same group returns 200 with existing entry_id and NO entry_key, no new row.
    r2 = await client.post(
        "/api/guess/groups/crew123456/entries",
        headers={"x-forwarded-for": "10.8.0.1"},
        json={"day": day, "nickname": "Beta", "answers": answers, "step_times": [2, 3, 4]},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["entry_id"] == d1["entry_id"]
    assert "entry_key" not in d2
    assert len(d2["entries"]) == 1
    assert db_sess.query(GuessGroupEntry).filter(GuessGroupEntry.day_pt == date.fromisoformat(day)).count() == 1

    # Same-nickname replay also returns NO entry_key.
    r3 = await client.post(
        "/api/guess/groups/crew123456/entries",
        headers={"x-forwarded-for": "10.8.0.1"},
        json={"day": day, "nickname": "Alpha", "answers": answers, "step_times": [2, 3, 4]},
    )
    assert r3.status_code == 200
    assert r3.json()["entry_id"] == d1["entry_id"]
    assert "entry_key" not in r3.json()


@pytest.mark.asyncio
async def test_public_board_marks_signed_in_when_folded_entry_has_account_15562(
    public_board_env,
    monkeypatch,
):
    client, _, _, _, _, _ = public_board_env
    today = await client.get("/api/guess/today")
    day = today.json()["day"]
    answers = [full_guess(card) for card in today.json()["pack"]["cards"]]

    # Earliest entry is signed out; second folded entry (same answers+step_times) has an account.
    r1 = await client.post(
        "/api/guess/groups/alpha12345/entries",
        headers={"x-forwarded-for": "10.9.0.1"},
        json={"day": day, "nickname": "Anon", "answers": answers, "step_times": [2, 3, 4]},
    )
    r2 = await client.post(
        "/api/guess/groups/bravo12345/entries",
        headers={"x-forwarded-for": "10.9.0.2"},
        json={"day": day, "nickname": "SignedIn", "answers": answers, "step_times": [2, 3, 4]},
    )
    assert r1.status_code == 201 and r2.status_code == 201
    folded_id = r2.json()["entry_id"]

    async def _fake_signed_in_ids(_db, _day_pt):
        return {folded_id}

    monkeypatch.setattr(
        "app.utils.guess_daily._signed_in_entry_ids_for_day",
        _fake_signed_in_ids,
    )

    board = await client.get(f"/api/guess/board?day={day}")
    assert board.status_code == 200
    entries = board.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["entry_id"] == r1.json()["entry_id"]
    assert entries[0]["is_signed_in"] is True

