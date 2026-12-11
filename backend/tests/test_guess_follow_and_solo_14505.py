"""Tests for #14505 Pieces 1 (568: A follow targets) and 2 (570: A solo 5-card finish)."""

from __future__ import annotations

import contextlib
import copy
import time
from datetime import datetime, timezone
from types import SimpleNamespace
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
    full_guess,
    is_tap,
    points_for,
    today_pt,
)


def _detail(market_id: int, outcomes: list[tuple[str, float]]) -> dict:
    stamp = "2026-11-27T15:00:00+00:00"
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


def _schedule_fixture() -> dict:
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
                        {"id": "e1", "kind": "side", "topic": "Sports", "emoji": "🏆", "extras": ["A", "B"], "prompt": "E1?", "short": "E1", "context": "c", "source": {"market_id": 2001, "outcome_name": "Yes"}},
                        {"id": "e2", "kind": "versus", "topic": "Money & Tech", "emoji": "💡", "prompt": "Which is more likely?", "short": "E2", "context": "c", "options": [{"label": "AlphaCo", "short": "AlphaCo", "emoji": "💡", "market_id": 2002, "outcome_name": "Yes"}, {"label": "BetaCo", "short": "BetaCo", "emoji": "⚡", "market_id": 2003, "outcome_name": "Yes"}]},
                        {"id": "e3", "kind": "side", "topic": "World & Culture", "emoji": "🎬", "extras": ["A", "B"], "prompt": "E3?", "short": "E3", "context": "c", "source": {"market_id": 2004, "outcome_name": "Yes"}},
                        {"id": "e4", "kind": "versus", "topic": "Sports", "emoji": "⚽", "prompt": "Which is more likely?", "short": "E4", "context": "c", "options": [{"label": "Team X", "short": "Team X", "emoji": "⚽", "market_id": 2005, "outcome_name": "Yes"}, {"label": "Team Y", "short": "Team Y", "emoji": "🥅", "market_id": 2006, "outcome_name": "Yes"}]},
                        {"id": "e5", "kind": "side", "topic": "Money & Tech", "emoji": "🔋", "extras": ["A", "B"], "prompt": "E5?", "short": "E5", "context": "c", "source": {"market_id": 2007, "outcome_name": "Yes"}},
                    ],
                    "medium": [
                        {"id": "m1", "kind": "four", "topic": "Sports", "emoji": "🏀", "extras": ["A", "B"], "prompt": "M1?", "short": "M1", "context": "c", "source": {"market_id": 2008, "outcome_name": "Yes"}, "answer_slot": 0},
                        {"id": "m2", "kind": "leader", "topic": "World & Culture", "emoji": "🎭", "independent": False, "market_id": 2009, "prompt": "Which option is most likely for M2?", "short": "M2", "context": "c", "options": [{"label": "C1", "short": "C1", "emoji": "🎭", "outcome_name": "C1"}, {"label": "C2", "short": "C2", "emoji": "🎨", "outcome_name": "C2"}, {"label": "C3", "short": "C3", "emoji": "🎬", "outcome_name": "C3"}, {"label": "C4", "short": "C4", "emoji": "🎵", "outcome_name": "C4"}]},
                        {"id": "m3", "kind": "four", "topic": "Money & Tech", "emoji": "🚀", "extras": ["A", "B"], "prompt": "M3?", "short": "M3", "context": "c", "source": {"market_id": 2010, "outcome_name": "Yes"}, "answer_slot": 1},
                        {"id": "m4", "kind": "leader", "topic": "Sports", "emoji": "🏈", "independent": False, "market_id": 2011, "prompt": "Which team is most likely for M4?", "short": "M4", "context": "c", "options": [{"label": "T1", "short": "T1", "emoji": "🏈", "outcome_name": "T1"}, {"label": "T2", "short": "T2", "emoji": "⚽", "outcome_name": "T2"}, {"label": "T3", "short": "T3", "emoji": "🏀", "outcome_name": "T3"}, {"label": "T4", "short": "T4", "emoji": "⚾", "outcome_name": "T4"}]},
                        {"id": "m5", "kind": "four", "topic": "World & Culture", "emoji": "🌦️", "extras": ["A", "B"], "prompt": "M5?", "short": "M5", "context": "c", "source": {"market_id": 2012, "outcome_name": "Yes"}, "answer_slot": 2},
                    ],
                    "hard": [
                        {"id": "h1", "kind": "chance", "topic": "Sports", "emoji": "🥇", "extras": ["A", "B"], "prompt": "H1?", "short": "H1", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 2013, "outcome_name": "Yes"}},
                        {"id": "h2", "kind": "chance", "topic": "World & Culture", "emoji": "🎵", "extras": ["A", "B"], "prompt": "H2?", "short": "H2", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 2014, "outcome_name": "Yes"}},
                        {"id": "h3", "kind": "chance", "topic": "Money & Tech", "emoji": "🏛️", "extras": ["A", "B"], "prompt": "H3?", "short": "H3", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 2015, "outcome_name": "Yes"}},
                        {"id": "h4", "kind": "chance", "topic": "World & Culture", "emoji": "🌍", "extras": ["A", "B"], "prompt": "H4?", "short": "H4", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 2016, "outcome_name": "Yes"}},
                        {"id": "h5", "kind": "chance", "topic": "Sports", "emoji": "🎾", "extras": ["A", "B"], "prompt": "H5?", "short": "H5", "context": "c", "roastHigh": "{n} high {g} vs {w}.", "roastLow": "{n} low {g} vs {w}.", "source": {"market_id": 2017, "outcome_name": "Yes"}},
                    ],
                },
                "spares": {"easy": [], "medium": [], "hard": []},
            }
        },
    }


def _baseline_details() -> dict[int, dict]:
    return {
        2001: _detail(2001, [("Yes", 0.31)]),
        2002: _detail(2002, [("Yes", 0.22)]),
        2003: _detail(2003, [("Yes", 0.61)]),
        2004: _detail(2004, [("Yes", 0.72)]),
        2005: _detail(2005, [("Yes", 0.64)]),
        2006: _detail(2006, [("Yes", 0.29)]),
        2007: _detail(2007, [("Yes", 0.33)]),
        2008: _detail(2008, [("Yes", 0.18)]),
        2009: _detail(2009, [("C1", 0.45), ("C2", 0.25), ("C3", 0.18), ("C4", 0.12)]),
        2010: _detail(2010, [("Yes", 0.41)]),
        2011: _detail(2011, [("T1", 0.12), ("T2", 0.20), ("T3", 0.46), ("T4", 0.22)]),
        2012: _detail(2012, [("Yes", 0.67)]),
        2013: _detail(2013, [("Yes", 0.34)]),
        2014: _detail(2014, [("Yes", 0.12)]),
        2015: _detail(2015, [("Yes", 0.88)]),
        2016: _detail(2016, [("Yes", 0.62)]),
        2017: _detail(2017, [("Yes", 0.41)]),
    }


def _flipped_details() -> dict[int, dict]:
    return {
        2001: _detail(2001, [("Yes", 0.77)]),
        2002: _detail(2002, [("Yes", 0.74)]),
        2003: _detail(2003, [("Yes", 0.21)]),
        2004: _detail(2004, [("Yes", 0.24)]),
        2005: _detail(2005, [("Yes", 0.28)]),
        2006: _detail(2006, [("Yes", 0.75)]),
        2007: _detail(2007, [("Yes", 0.71)]),
        2008: _detail(2008, [("Yes", 0.11)]),
        2009: _detail(2009, [("C1", 0.12), ("C2", 0.48), ("C3", 0.22), ("C4", 0.18)]),
        2010: _detail(2010, [("Yes", 0.33)]),
        2011: _detail(2011, [("T1", 0.51), ("T2", 0.14), ("T3", 0.19), ("T4", 0.16)]),
        2012: _detail(2012, [("Yes", 0.58)]),
        2013: _detail(2013, [("Yes", 0.71)]),
        2014: _detail(2014, [("Yes", 0.69)]),
        2015: _detail(2015, [("Yes", 0.21)]),
        2016: _detail(2016, [("Yes", 0.29)]),
        2017: _detail(2017, [("Yes", 0.74)]),
    }


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def get_bind(self):
        return self._session.get_bind()

    def add(self, instance):
        self._session.add(instance)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    @contextlib.asynccontextmanager
    async def begin_nested(self):
        nested = self._session.begin_nested()
        try:
            yield
            nested.commit()
        except Exception:
            nested.rollback()
            raise

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


@pytest.fixture
async def guess_env(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine)
    db_session = SessionLocal()
    details_store = _baseline_details()
    sched_store = _schedule_fixture()
    guess_routes._reset_rate_limits_for_tests()

    now_utc = datetime(2026, 11, 28, 16, 30, tzinfo=timezone.utc)
    orig_freeze = gd_mod.get_or_freeze_daily_edition

    async def _frozen_get(db, requested_day=None, *, now_utc_arg=None, schedule=None, market_details=None):
        return await orig_freeze(
            db,
            requested_day,
            now_utc=now_utc_arg or now_utc,
            schedule=schedule or sched_store,
            market_details=market_details if market_details is not None else details_store,
        )

    monkeypatch.setattr(guess_routes, "get_or_freeze_daily_edition", _frozen_get)
    monkeypatch.setattr(guess_routes, "today_pt", lambda now=None: today_pt(now or now_utc))
    monkeypatch.setattr(
        guess_routes,
        "time",
        SimpleNamespace(time=lambda: now_utc.timestamp(), monotonic=time.monotonic),
    )
    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: None)

    async def _override_rw():
        yield _SyncAsyncSession(db_session)

    app.dependency_overrides[get_db_rw] = _override_rw
    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, db_session, sched_store, now_utc

    app.dependency_overrides.clear()
    guess_routes._reset_rate_limits_for_tests()
    db_session.close()
    engine.dispose()


@pytest.mark.anyio
async def test_today_pack_attaches_answer_free_follow_targets(guess_env):
    client, db_session, sched_store, now_utc = guess_env

    # Append _writer_meta row to source_snapshot after first freeze to verify it is skipped safely.
    resp = await client.get("/api/guess/today")
    assert resp.status_code == 200
    pack = resp.json()["pack"]
    cards = pack["cards"]
    assert len(cards) == 15

    # Freeze stored pack_json must stay unmutated by response enrichment.
    stored = db_session.scalar(select(GuessDailyEdition))
    assert stored is not None
    assert all("follow_targets" not in c for c in stored.pack_json["cards"])

    forbidden_keys = {
        "percent",
        "probability",
        "answer",
        "outcome_id",
        "outcome_name",
        "roastHigh",
        "roastLow",
    }
    expected_mids = {
        "e1": [2001],
        "e2": [2002, 2003],
        "e3": [2004],
        "e4": [2005, 2006],
        "e5": [2007],
        "m1": [2008],
        "m2": [2009],
        "m3": [2010],
        "m4": [2011],
        "m5": [2012],
        "h1": [2013],
        "h2": [2014],
        "h3": [2015],
        "h4": [2016],
        "h5": [2017],
    }

    versus_short_to_mid = {
        "e2": {"AlphaCo": 2002, "BetaCo": 2003},
        "e4": {"Team X": 2005, "Team Y": 2006},
    }

    for card in cards:
        targets = card["follow_targets"]
        if card["kind"] == "versus":
            short_map = versus_short_to_mid[card["id"]]
            option_shorts = [opt["short"] for opt in card["options"]]
            assert [t["short"] for t in targets] == option_shorts
            assert [t["market_id"] for t in targets] == [short_map[s] for s in option_shorts]
            assert {t["market_id"] for t in targets} == set(expected_mids[card["id"]])
        else:
            assert [t["market_id"] for t in targets] == expected_mids[card["id"]]
        for target in targets:
            assert set(target.keys()) == {"market_id", "short", "topic"}
            assert forbidden_keys.isdisjoint(target.keys())
            assert target["topic"] == card["topic"]
            assert isinstance(target["short"], str) and target["short"]

    # Prove the answer cannot be worked out from follow_targets: flipping every card's
    # market percentages produces the exact same follow_targets across non-versus cards,
    # and keeps versus follow_targets aligned to the server-placed displayed options.
    day_obj = sched_store["days"]["2026-11-28"]
    pack_b, prov_b = gd_mod.build_daily_pack(
        now_utc.date(),
        copy.deepcopy(day_obj),
        _flipped_details(),
        now_utc,
    )
    enriched_b = gd_mod.attach_follow_targets_to_pack(
        pack_b,
        [*prov_b, {"_writer_meta": True, "status": "frozen"}],
    )
    by_id_a = {c["id"]: c for c in cards}
    by_id_b = {c["id"]: c for c in enriched_b["cards"]}
    for cid, card_a in by_id_a.items():
        card_b = by_id_b[cid]
        if card_a["kind"] == "versus":
            assert [t["short"] for t in card_b["follow_targets"]] == [
                opt["short"] for opt in card_b["options"]
            ]
        else:
            assert card_a["follow_targets"] == card_b["follow_targets"]
    assert [full_guess(c) for c in cards] != [full_guess(c) for c in enriched_b["cards"]]


def test_versus_written_winner_first_placed_second_follows_placed_order():
    now_utc = datetime(2026, 11, 27, 16, 0, tzinfo=timezone.utc)
    details = {
        3001: _detail(3001, [("Yes", 0.74)]),
        3002: _detail(3002, [("Yes", 0.24)]),
    }
    tmpl = {
        "id": "v_winner_first",
        "kind": "versus",
        "topic": "Sports",
        "emoji": "🏀",
        "prompt": "Which is more likely?",
        "short": "Matchup",
        "context": "Winner written first, placed second by server.",
        "options": [
            {"market_id": 3001, "outcome_name": "Yes", "label": "FavSide", "short": "FavSide", "emoji": "🔥"},
            {"market_id": 3002, "outcome_name": "Yes", "label": "DogSide", "short": "DogSide", "emoji": "🧊"},
        ],
    }
    resolved = gd_mod.resolve_card_from_markets(
        tmpl,
        details,
        now_utc,
        day_seed="2026-11-27",
        answer_slot_override=1,
    )
    assert resolved is not None
    card, provenance = resolved
    assert [o["short"] for o in card["options"]] == ["DogSide", "FavSide"]
    assert gd_mod.full_guess(card) == 1
    out_pack = gd_mod.attach_follow_targets_to_pack({"cards": [card]}, provenance)
    targets = out_pack["cards"][0]["follow_targets"]
    assert [t["market_id"] for t in targets] == [3002, 3001]
    assert [t["short"] for t in targets] == ["DogSide", "FavSide"]


@pytest.mark.anyio
async def test_solo_step1_five_cards_accepted_scored_and_leaves_boards_unchanged(guess_env):
    client, db_session, _, _ = guess_env
    pack = (await client.get("/api/guess/today")).json()["pack"]
    cards = pack["cards"]
    easy_cards = cards[:5]
    assert all(is_tap(c) for c in easy_cards)

    # Flip one Easy card answer away from full_guess so step_labels tests partial score.
    step1_answers = [full_guess(c) for c in easy_cards]
    step1_answers[0] = 1 - step1_answers[0]
    expected_card_pts = [points_for(c, a) for c, a in zip(easy_cards, step1_answers, strict=True)]

    solo_resp = await client.post(
        "/api/guess/solo/entries",
        json={"answers": step1_answers, "step_times": [18]},
    )
    assert solo_resp.status_code == 200
    body = solo_resp.json()
    assert body["day"] == "2026-11-28"
    assert body["edition_code"] == pack["code"]
    assert body["played_today"] is True
    assert body["completed_steps"] == 1
    assert body["cards_scored"] == 5
    assert body["answers"] == step1_answers
    assert body["step_times"] == [18]
    assert body["card_points"] == expected_card_pts
    assert body["step_points"] == [sum(expected_card_pts)]
    assert body["step_labels"] == ["4 of 5"]
    assert body["points"] == sum(expected_card_pts)
    assert body["total_time_seconds"] == 18

    # Zero stored rows added; public board still empty.
    assert db_session.scalar(select(GuessGroupEntry)) is None
    board = (await client.get("/api/guess/board")).json()
    assert board["entries"] == []

    # Full 15-card solo submission also scores cleanly.
    all_answers = [full_guess(c) for c in cards]
    solo_full = await client.post(
        "/api/guess/solo/entries",
        json={"answers": all_answers, "step_times": [15, 22, 31]},
    )
    assert solo_full.status_code == 200
    full_body = solo_full.json()
    assert full_body["completed_steps"] == 3
    assert full_body["cards_scored"] == 15
    assert full_body["played_today"] is True

    # Invalid counts, mismatched step_times, and identity/score extra fields are rejected.
    for bad_payload in (
        {"answers": step1_answers[:4], "step_times": [10]},
        {"answers": all_answers[:6], "step_times": [10]},
        {"answers": all_answers[:10], "step_times": [10, 10]},
        {"answers": all_answers[:14], "step_times": [10, 10, 10]},
        {"answers": step1_answers, "step_times": [18, 0, 0]},
        {"answers": step1_answers, "step_times": [18], "nickname": "Alex"},
        {"answers": step1_answers, "step_times": [18], "group_code": "familygroup1"},
        {"answers": step1_answers, "step_times": [18], "points": 999},
    ):
        bad_resp = await client.post("/api/guess/solo/entries", json=bad_payload)
        assert bad_resp.status_code == 422

    # Existing group 5-answer submission still rejected; 15-answer entry still works identically.
    grp_short = await client.post(
        "/api/guess/groups/family01test/entries",
        json={"nickname": "Alex", "answers": step1_answers, "step_times": [18]},
    )
    assert grp_short.status_code == 422

    grp_ok = await client.post(
        "/api/guess/groups/family01test/entries",
        json={"nickname": "Alex", "answers": all_answers, "step_times": [15, 22, 31]},
    )
    assert grp_ok.status_code == 201
    assert len(grp_ok.json()["entries"]) == 1

    board_after = (await client.get("/api/guess/board")).json()
    assert len(board_after["entries"]) == 1
    assert board_after["entries"][0]["entry_id"] == grp_ok.json()["entry_id"]
    assert board_after["entries"][0]["nickname"] != "Alex"
