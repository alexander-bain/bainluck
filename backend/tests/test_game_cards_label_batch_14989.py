"""Tests for #14989 Game cards keep_fix_drop batch in unified labeling.

Uses strictly made-up fictional cards and fictional names ("Maya Lin", "Devon Brooks").
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

import app.utils.game_cards_label_batch as gcl
from app.main import app
from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
    RankingGrade,
    User,
)
from app.services import get_db, get_db_rw
from app.utils.game_cards_label_batch import (
    BATCH_GAME_CARDS_TRIAGE,
    load_game_cards_triage_spec,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


MACHINE_TOKEN = "-".join(["machine", "token", "14989"])


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        fixed = datetime(2025, 11, 15, 18, 0, tzinfo=timezone.utc)
        return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    monkeypatch.setattr(gcl, "datetime", _FrozenDateTime)


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    async def scalar(self, statement, params=None):
        if params is not None:
            return self._s.scalar(statement, params)
        return self._s.scalar(statement)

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


def _ended_daily_pack(day_iso: str) -> dict:
    return {
        "id": day_iso,
        "code": "END41",
        "asOf": "Yesterday 4:00 AM PT",
        "perRound": 5,
        "steps": [
            {"name": "Warm-up", "how": "Higher or lower"},
            {"name": "Compare", "how": "Pick the leader"},
            {"name": "Final", "how": "Lock the odds"},
        ],
        "coinTaps": [],
        "topics": ["Sports", "Tech", "Weather"],
        "cards": [
            {
                "id": "e1",
                "kind": "side",
                "topic": "Sports",
                "prompt": "Metro Tigers win the fictional Bay Cup",
                "sub": "Seasonal championship check",
                "answer": 64,
                "extras": [
                    "Long extra fact one about Metro Tigers playoff seeding across ten fictional divisions and regional tiebreakers that must never be cut off at eighty characters END_OF_LONG_EXTRAS_LINE",
                    "Field 36%",
                ],
                "context": "Bay Cup market closed at 64 percent after the full nine-round regional bracket settled late last night with every tally verified END_OF_LONG_CONTEXT.",
            },
            {
                "id": "e2",
                "kind": "versus",
                "topic": "Tech",
                "prompt": "Which orbital rocket launches first?",
                "sub": "Fictional launch window matchup",
                "options": [
                    {"label": "Comet One", "percent": 58},
                    {"label": "Falcon Arc", "percent": 42},
                ],
                "context": "Comet One led by 16 points.",
            },
            {
                "id": "m1",
                "kind": "four",
                "topic": "Weather",
                "prompt": "Chance of rain in Harbor City this Sunday",
                "sub": "Four-choice slider estimate",
                "options": [12, 34, 56, 78],
                "answer": 34,
                "context": "Gauge forecasts held steady at 34 percent.",
            },
            {
                "id": "h1",
                "kind": "leader",
                "topic": "Culture",
                "prompt": "Lead contender for Fictional Film Prize",
                "sub": "Four contenders compared",
                "options": [
                    {"label": "Northern Lights", "percent": 45},
                    {"label": "Paper Moon", "percent": 25},
                    {"label": "Silver Harbor", "percent": 18},
                    {"label": "Glass River", "percent": 12},
                ],
                "context": "Northern Lights led all week at 45 percent.",
            },
            {
                "id": "h5",
                "kind": "chance",
                "topic": "Economics",
                "prompt": "Harbor Central cuts rates in fictional November meeting",
                "sub": "Slider probability with roast lines",
                "answer": 72,
                "roastHigh": "{n} think{s} it {is} locked in at {g}% and {has} pushed the slider way above every desk desk-note we can fit on one short box END_OF_LONG_HIGH_LINE.",
                "roastLow": "{n} {is} skeptical at {g}% and {has} barely left any odds on the board even though this long sentence keeps going past ninety chars END_OF_LONG_LOW_LINE.",
                "context": "Desk contracts closed at 72 percent.",
            },
        ],
    }


def _secret_unended_pack(day_iso: str, *, marker: str) -> dict:
    return {
        "id": day_iso,
        "code": "LIVE9",
        "asOf": "Today 4:00 AM PT",
        "perRound": 1,
        "steps": [],
        "coinTaps": [],
        "topics": ["Sports"],
        "cards": [
            {
                "id": f"unended-{marker}",
                "kind": "side",
                "topic": "Sports",
                "prompt": f"SPOILER {marker} do not show before midnight",
                "sub": "Unended day spoiler check",
                "answer": 61,
                "extras": ["Yes 61%", "No 39%"],
                "context": "Should never appear.",
            }
        ],
    }


@pytest.fixture
def game_cards_env(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", MACHINE_TOKEN)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base_tables = [
        User.__table__,
        RankingGrade.__table__,
        Event.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        GuessDailyEdition.__table__,
        GuessRodeoCard.__table__,
    ]
    for tbl in Base_tables:
        tbl.create(engine, checkfirst=True)

    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionLocal() as seed:
        seed.add_all(
            [
                User(
                    id=101,
                    firebase_uid="uid-owner",
                    email="owner@example.com",
                    display_name="Owner",
                    access_level="owner",
                ),
                User(
                    id=102,
                    firebase_uid="uid-admin",
                    email="admin@example.com",
                    display_name="Maya Lin",
                    access_level="admin",
                ),
                User(
                    id=103,
                    firebase_uid="uid-labeler",
                    email="devon.brooks@example.com",
                    display_name="Devon Brooks",
                    access_level="labeler",
                ),
                User(
                    id=104,
                    firebase_uid="uid-reader",
                    email="reader@example.com",
                    display_name="Reader Demo",
                    access_level="reader",
                ),
                FuturesMarket(
                    id=8001,
                    source="kalshi",
                    external_id="KX-TEST-8001",
                    name="Fictional Metro Cup Winner",
                    category="sports",
                    status="open",
                ),
                FuturesOutcome(
                    id=9001,
                    market_id=8001,
                    external_id="yes",
                    name="Harbor Falcons",
                    current_probability=0.63,
                ),
                FuturesOutcome(
                    id=9003,
                    market_id=8001,
                    external_id="no",
                    name="Metro Riveters",
                    current_probability=0.37,
                ),
                FuturesOutcome(
                    id=9004,
                    market_id=8001,
                    external_id="alt-skip",
                    name="Cedar Hawks",
                    current_probability=0.22,
                ),
                FuturesOutcome(
                    id=9005,
                    market_id=8001,
                    external_id="alt-stock",
                    name="Harbor Comets",
                    current_probability=0.41,
                ),
                FuturesMarket(
                    id=8002,
                    source="kalshi",
                    external_id="KX-TEST-8002",
                    name="Today Daily Secret Market",
                    category="sports",
                    status="open",
                ),
                FuturesOutcome(
                    id=9002,
                    market_id=8002,
                    external_id="yes",
                    name="Secret Spoiler",
                    current_probability=0.55,
                ),
                # Ended frozen Daily edition (2025-11-14 < today_pt 2025-11-15) with an unserved kept spare draft
                GuessDailyEdition(
                    day_pt=date(2025, 11, 14),
                    edition_code="END41",
                    frozen_at=datetime(2025, 11, 14, 12, 0, tzinfo=timezone.utc),
                    pack_json=_ended_daily_pack("2025-11-14"),
                    source_snapshot=[
                        {
                            "_writer_meta": True,
                            "status": "frozen",
                            "kept_draft_day_entry": {
                                "step_cards": {},
                                "spares": {
                                    "easy": [
                                        {
                                            "id": "sp1",
                                            "kind": "side",
                                            "topic": "Weather",
                                            "prompt": "Unserved Harbor snow draft spare",
                                            "sub": "Spare kept out of the served 15",
                                            "context": "Draft spare never played live.",
                                        }
                                    ]
                                },
                            },
                        }
                    ],
                ),
                # Ended draft-only edition (2025-11-13 < today_pt) with a w_ machine card
                GuessDailyEdition(
                    day_pt=date(2025, 11, 13),
                    edition_code="DRF13",
                    frozen_at=datetime(2025, 11, 13, 12, 0, tzinfo=timezone.utc),
                    pack_json={
                        "status": "draft",
                        "draft_day_entry": {
                            "step_cards": {
                                "easy": [
                                    {
                                        "id": "w_ed1",
                                        "kind": "chance",
                                        "topic": "Tech",
                                        "prompt": "Unserved Fictional Chip Factory draft",
                                        "sub": "",
                                        "context": "From unplayed 2025-11-13 draft.",
                                    }
                                ]
                            },
                            "spares": {},
                        },
                    },
                    source_snapshot=[],
                ),
                # Older ended edition (2025-11-12) with both a w_ machine card and a hand-written card
                GuessDailyEdition(
                    day_pt=date(2025, 11, 12),
                    edition_code="OLD12",
                    frozen_at=datetime(2025, 11, 12, 12, 0, tzinfo=timezone.utc),
                    pack_json={
                        "id": "2025-11-12",
                        "code": "OLD12",
                        "asOf": "2025-11-12",
                        "perRound": 2,
                        "steps": [],
                        "coinTaps": [],
                        "topics": ["Tech"],
                        "cards": [
                            {
                                "id": "w_c1",
                                "kind": "side",
                                "topic": "Tech",
                                "prompt": "Machine-written Fictional Battery milestone",
                                "sub": "Machine candidate from older day.",
                                "answer": 58,
                                "extras": ["Yes 58%", "No 42%"],
                                "context": "Closed at 58 percent.",
                            },
                            {
                                "id": "c2",
                                "kind": "side",
                                "topic": "Tech",
                                "prompt": "Hand-written Fictional Solar milestone",
                                "sub": "Older hand-written day.",
                                "answer": 41,
                                "extras": ["Yes 41%", "No 59%"],
                                "context": "Closed at 41 percent.",
                            },
                        ],
                    },
                    source_snapshot=[],
                ),
                # Active TODAY edition (2025-11-15 == today_pt) -> MUST NEVER APPEAR
                GuessDailyEdition(
                    day_pt=date(2025, 11, 15),
                    edition_code="TOD15",
                    frozen_at=datetime(2025, 11, 15, 12, 0, tzinfo=timezone.utc),
                    pack_json=_secret_unended_pack("2025-11-15", marker="TODAY_2025_11_15"),
                    source_snapshot=[{"market_id": 8002, "card_id": "unended-TODAY_2025_11_15"}],
                ),
                # Future edition (2025-11-16 > today_pt) -> MUST NEVER APPEAR
                GuessDailyEdition(
                    day_pt=date(2025, 11, 16),
                    edition_code="FUT16",
                    frozen_at=datetime(2025, 11, 15, 13, 0, tzinfo=timezone.utc),
                    pack_json={
                        "status": "draft",
                        "draft_day_entry": {
                            "step_cards": {
                                "easy": [
                                    {
                                        "id": "fut1",
                                        "kind": "side",
                                        "topic": "Sports",
                                        "prompt": "SPOILER FUTURE_2025_11_16 draft do not leak",
                                        "sub": "Tomorrow draft",
                                    }
                                ]
                            },
                            "spares": {},
                        },
                    },
                    source_snapshot=[],
                ),
                # Unserved Rodeo machine candidates (active eligible + inactive rejected_faults)
                GuessRodeoCard(
                    id=501,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9001,
                    card_key="rodeo:501",
                    prompt="Harbor Falcons win the Metro Cup",
                    sub="Based on fictional league odds.",
                    topic="Sports",
                    tags={"source": "machine", "proposer_version": 1},
                    active=True,
                ),
                GuessRodeoCard(
                    id=506,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9006,
                    card_key="rodeo:506",
                    prompt="Metro Owls finish top four",
                    sub="Inactive candidate with clean wording.",
                    topic="Sports",
                    tags={"source": "machine", "proposer_version": 1},
                    active=False,
                ),
                GuessRodeoCard(
                    id=502,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9003,
                    card_key="rodeo:502",
                    prompt="Harbor Falcons miss the finals",
                    sub="Candidate turned away at the door.",
                    topic="Sports",
                    tags={"source": "machine", "rejected_faults": ["weak_sub"]},
                    active=False,
                ),
                # Skipped sentinel -> excluded
                GuessRodeoCard(
                    id=503,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9004,
                    card_key="rodeo:503",
                    prompt="<skipped>",
                    sub="obscure_subject",
                    topic="Tech",
                    tags={"source": "machine", "skip_reason": "obscure_subject"},
                    active=False,
                ),
                # Rodeo card matching TODAY's Daily market -> blocked as spoiler
                GuessRodeoCard(
                    id=504,
                    card_kind="single_outcome",
                    market_id=8002,
                    outcome_id=9002,
                    card_key="rodeo:504",
                    prompt="SPOILER RODEO_TODAY_MARKET do not leak",
                    sub="Matches today's Daily market.",
                    topic="Sports",
                    tags={"source": "machine"},
                    active=True,
                ),
                # Rodeo daily_stock stamped with today's day_pt -> blocked as spoiler
                GuessRodeoCard(
                    id=505,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9005,
                    card_key="rodeo:505",
                    prompt="SPOILER RODEO_TODAY_DAY_PT do not leak",
                    sub="Tagged with unended day.",
                    topic="Sports",
                    tags={"source": "daily_stock", "day_pt": "2025-11-15"},
                    active=True,
                ),
            ]
        )
        seed.commit()

    def _verify(token, *a, **kw):
        return {
            "tok-owner": {"uid": "uid-owner", "email": "owner@example.com"},
            "tok-admin": {"uid": "uid-admin", "email": "admin@example.com"},
            "tok-labeler": {"uid": "uid-labeler", "email": "devon.brooks@example.com"},
            "tok-reader": {"uid": "uid-reader", "email": "reader@example.com"},
        }.get(token)

    monkeypatch.setattr("app.services.firebase_auth.verify_id_token", _verify)

    class _SessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            self._s = SessionLocal()
            return _AsyncSessionAdapter(self._s)

        async def __aexit__(self, *args):
            self._s.close()

    monkeypatch.setattr("app.services.database.async_session_maker", _SessionMaker())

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


@pytest.mark.asyncio
async def test_game_cards_batch_never_includes_unended_days_and_draws_cards_whole(game_cards_env):
    SessionLocal = game_cards_env
    with SessionLocal() as sync_s:
        spec = await load_game_cards_triage_spec(
            _AsyncSessionAdapter(sync_s),
            now_utc=datetime(2025, 11, 15, 18, 0, tzinfo=timezone.utc),
            machine_cards_cleared=False,
        )

    assert spec["batch_id"] == BATCH_GAME_CARDS_TRIAGE
    assert spec["surface"] == "label_triage"
    assert spec["question_kind"] == "keep_fix_drop"

    items = spec["real_items"]
    by_key = {it["item_key"]: it for it in items}
    blob = str(items)

    # Guard: NO card from an unended PT day (today 2025-11-15 or future 2025-11-16) or skipped sentinel.
    assert "TODAY_2025_11_15" not in blob
    assert "FUTURE_2025_11_16" not in blob
    assert "RODEO_TODAY_MARKET" not in blob
    assert "RODEO_TODAY_DAY_PT" not in blob
    assert "<skipped>" not in blob
    assert not any("2025-11-15" in k or "2025-11-16" in k for k in by_key)
    assert "rodeo:srv-502" not in by_key
    assert "rodeo:srv-503" not in by_key
    assert "rodeo:srv-504" not in by_key
    assert "rodeo:srv-505" not in by_key

    # Ended Daily 5 kinds + unserved kept spare + ended draft + older day + active & clean inactive Rodeo candidates included.
    expected_keys = {
        "daily:2025-11-14:e1",
        "daily:2025-11-14:e2",
        "daily:2025-11-14:m1",
        "daily:2025-11-14:h1",
        "daily:2025-11-14:h5",
        "daily-draft:2025-11-14:sp1",
        "daily-draft:2025-11-13:w_ed1",
        "daily:2025-11-12:w_c1",
        "daily:2025-11-12:c2",
        "rodeo:srv-501",
        "rodeo:srv-506",
    }
    assert set(by_key.keys()) == expected_keys

    # Item 4: machine-written cards (w_ Daily newest-first + Rodeo machine candidates newest-first)
    # come strictly BEFORE all hand-written Daily cards (newest-first).
    keys_in_order = [it["item_key"] for it in items]
    assert keys_in_order == [
        "daily-draft:2025-11-13:w_ed1",
        "daily:2025-11-12:w_c1",
        "rodeo:srv-506",
        "rodeo:srv-501",
        "daily:2025-11-14:e1",
        "daily:2025-11-14:e2",
        "daily:2025-11-14:m1",
        "daily:2025-11-14:h1",
        "daily:2025-11-14:h5",
        "daily-draft:2025-11-14:sp1",
        "daily:2025-11-12:c2",
    ]

    # Item 1 & Item 3: whole lines with zero cutoff and plain row/copy labels.
    assert "stale" not in spec["intro"].lower()
    assert "stale" not in str(spec["instructions"]).lower()
    assert spec["intro"] == (
        "Cards from days that have ended, and stored cards nobody has been dealt. "
        "Your answers are what the card writers learn from."
    )
    assert [c["hint"] for c in spec["choices"]] == [
        "One of the best. A card you would show a friend.",
        "Good as it is.",
        "Good subject, wrong words. Say what to change in the note.",
        "Nothing wrong with it, but not interesting.",
        "Wrong or broken. Not worth fixing.",
    ]

    side_card = by_key["daily:2025-11-14:e1"]["card"]
    assert side_card["headline"] == "Metro Tigers win the fictional Bay Cup"
    assert side_card["title"] == "Seasonal championship check"
    assert [r["label"] for r in side_card["preview_rows"]] == [
        "What the player does",
        "The answer",
    ]
    assert side_card["preview_rows"][1]["percent"] == 64
    assert "At the reveal:" in side_card["footer_note"]
    assert "END_OF_LONG_CONTEXT" in side_card["footer_note"]
    assert "END_OF_LONG_EXTRAS_LINE" in side_card["footer_note"]
    assert side_card["what_to_check"] == [
        "Would you want to guess this? Is it clear on one read? Is the reveal line fair and fun?"
    ]

    # Item 1 & Item 2: whole roastHigh/roastLow lines filled with Maya / 80 / 20 and verb tokens, zero braces left.
    chance_card = by_key["daily:2025-11-14:h5"]["card"]
    chance_note = chance_card["footer_note"]
    assert "{" not in chance_note and "}" not in chance_note
    assert "If the guess was too high: Maya thinks it is locked in at 80% and has" in chance_note
    assert "END_OF_LONG_HIGH_LINE" in chance_note
    assert "If the guess was too low: Maya is skeptical at 20% and has" in chance_note
    assert "END_OF_LONG_LOW_LINE" in chance_note

    draft_no_sub = by_key["daily-draft:2025-11-13:w_ed1"]["card"]
    assert draft_no_sub["headline"] is None
    assert draft_no_sub["title"] == "Unserved Fictional Chip Factory draft"

    rodeo_card = by_key["rodeo:srv-501"]["card"]
    assert rodeo_card["headline"] == "Harbor Falcons win the Metro Cup"
    assert any(r["percent"] == 63 for r in rodeo_card["preview_rows"])
    assert "srv-501" in rodeo_card["footer_note"]

    # Limit stops from the prioritized front (machine items survive small limits).
    with SessionLocal() as sync_s:
        limited_spec = await load_game_cards_triage_spec(
            _AsyncSessionAdapter(sync_s),
            now_utc=datetime(2025, 11, 15, 18, 0, tzinfo=timezone.utc),
            limit=3,
            machine_cards_cleared=False,
        )
    assert [it["item_key"] for it in limited_spec["real_items"]] == [
        "daily-draft:2025-11-13:w_ed1",
        "daily:2025-11-12:w_c1",
        "rodeo:srv-506",
    ]


@pytest.mark.asyncio
async def test_game_cards_batch_labeler_access_reader_refusal_and_rater_attribution(game_cards_env):
    SessionLocal = game_cards_env
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 697: A — Reader cannot see or open the Game cards batch (403 on all four).
        for method, path, kwargs in (
            ("get", "/api/admin/ranking/label/batches", {}),
            ("get", f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}", {}),
            (
                "post",
                "/api/admin/ranking/label/answers",
                {
                    "json": {
                        "batch_id": BATCH_GAME_CARDS_TRIAGE,
                        "position": 1,
                        "item_key": "daily:2025-11-14:e1",
                        "answer": "keep",
                    }
                },
            ),
            (
                "get",
                "/api/admin/ranking/label/summary",
                {"params": {"batch_id": BATCH_GAME_CARDS_TRIAGE}},
            ),
        ):
            r_reader = await getattr(client, method)(
                path, headers={"Authorization": "Bearer tok-reader"}, **kwargs
            )
            assert r_reader.status_code == 403

        # 697: A — Labeler sees the batch, opens it, submits an answer (under user:103),
        # and opens its summary.
        r_lbl_list = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-labeler"},
        )
        assert r_lbl_list.status_code == 200
        assert BATCH_GAME_CARDS_TRIAGE in [b["batch_id"] for b in r_lbl_list.json()["batches"]]

        r_lbl_detail = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-labeler"},
        )
        assert r_lbl_detail.status_code == 200, r_lbl_detail.text
        lbl_detail = r_lbl_detail.json()
        assert lbl_detail["total_items"] == 10
        assert "rodeo:srv-501" not in {it["item_key"] for it in lbl_detail["items"]}
        lbl_item = next(it for it in lbl_detail["items"] if it["item_key"] == "daily:2025-11-14:e1")

        r_lbl_post = await client.post(
            "/api/admin/ranking/label/answers",
            headers={"Authorization": "Bearer tok-labeler"},
            json={
                "batch_id": BATCH_GAME_CARDS_TRIAGE,
                "position": lbl_item["position"],
                "item_key": lbl_item["item_key"],
                "answer": "keep",
                "grader": "spoofed-other-rater",
            },
        )
        assert r_lbl_post.status_code == 200, r_lbl_post.text
        assert r_lbl_post.json()["grader"] == "user:103"
        assert r_lbl_post.json()["expert"] is False

        r_lbl_summary = await client.get(
            "/api/admin/ranking/label/summary",
            params={"batch_id": BATCH_GAME_CARDS_TRIAGE},
            headers={"Authorization": "Bearer tok-labeler"},
        )
        assert r_lbl_summary.status_code == 200, r_lbl_summary.text
        lbl_sum = r_lbl_summary.json()
        assert lbl_sum["batch_id"] == BATCH_GAME_CARDS_TRIAGE
        assert lbl_sum["total_items"] == 10
        assert lbl_sum["grader"] == "user:103"
        assert lbl_sum["grader_expert"] is False
        assert lbl_sum["done_count"] == 1
        assert [row["grader"] for row in lbl_sum["labelers"]] == ["user:103"]

        # Admin sees the batch in the batch picker.
        r_admin_list = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-admin"},
        )
        assert r_admin_list.status_code == 200
        assert BATCH_GAME_CARDS_TRIAGE in [b["batch_id"] for b in r_admin_list.json()["batches"]]

        # Owner sees only their own completion count (0) despite labeler answering above,
        # loads cards, and submits keep/fix/drop + free-text note under user:101.
        r_owner_list = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_owner_list.status_code == 200
        gc_option = next(
            b for b in r_owner_list.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE
        )
        # iOS UnifiedBatchSummaryOption14562 required keys
        for key in (
            "batch_id",
            "surface",
            "question_kind",
            "title",
            "short_label",
            "intro",
            "example_count",
            "total_items",
            "completed_count",
        ):
            assert key in gc_option
        assert gc_option["title"] == "Game cards"
        assert gc_option["question_kind"] == "keep_fix_drop"
        assert gc_option["total_items"] == 10
        assert gc_option["completed_count"] == 0

        r_detail = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_detail.status_code == 200, r_detail.text
        detail = r_detail.json()
        assert detail["question_kind"] == "keep_fix_drop"
        assert detail["total_items"] == 10
        assert len(detail["items"]) == 10

        rodeo_item = next(it for it in detail["items"] if it["item_key"] == "rodeo:srv-506")
        r_post = await client.post(
            "/api/admin/ranking/label/answers",
            headers={"Authorization": "Bearer tok-owner"},
            json={
                "batch_id": BATCH_GAME_CARDS_TRIAGE,
                "position": rodeo_item["position"],
                "item_key": rodeo_item["item_key"],
                "answer": "fix",
                "note": "Tighten the subtitle wording.",
            },
        )
        assert r_post.status_code == 200, r_post.text
        assert r_post.json()["answer"] == "fix"
        assert r_post.json()["grader"] == "user:101"
        assert r_post.json()["expert"] is True

        # Labeler's completed count remains scoped to labeler's own answer (1).
        r_lbl_list_after = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-labeler"},
        )
        lbl_opt_after = next(
            b for b in r_lbl_list_after.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE
        )
        assert lbl_opt_after["completed_count"] == 1

        r_results = await client.get(
            "/api/admin/ranking/label/results",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_results.status_code == 200, r_results.text
        gc_res = next(
            b for b in r_results.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE
        )
        lbl_answered = next(c for c in gc_res["cards"] if c["item_key"] == "daily:2025-11-14:e1")
        assert len(lbl_answered["answers"]) == 1
        assert lbl_answered["answers"][0]["grader"] == "user:103"
        assert lbl_answered["answers"][0]["answer"] == "keep"

        answered = next(c for c in gc_res["cards"] if c["item_key"] == "rodeo:srv-506")
        assert len(answered["answers"]) == 1
        assert answered["answers"][0]["grader"] == "user:101"
        assert answered["answers"][0]["answer"] == "fix"
        assert answered["answers"][0]["note"] == "Tighten the subtitle wording."

    with SessionLocal() as check_s:
        rows = (
            check_s.query(RankingGrade)
            .filter_by(slate_id=BATCH_GAME_CARDS_TRIAGE)
            .order_by(RankingGrade.id.asc())
            .all()
        )
        assert len(rows) == 2
        by_grader = {r.grader: r for r in rows}
        assert set(by_grader) == {"user:103", "user:101"}
        lbl_row = by_grader["user:103"]
        assert lbl_row.surface == "label_triage"
        assert lbl_row.item_key == "daily:2025-11-14:e1"
        assert lbl_row.grade == "shareable"
        assert lbl_row.expert is False

        row = by_grader["user:101"]
        assert row.surface == "label_triage"
        assert row.item_key == "rodeo:srv-506"
        assert row.grade == "interesting"
        assert row.note == "Tighten the subtitle wording."
        assert row.expert is True


@pytest.mark.asyncio
async def test_call372_excludes_rejected_and_placeholder_cards_and_ignores_their_answers(game_cards_env):
    """Call 372: rejected, <empty>, and <...> cards never enter and prior stored grades are ignored but kept."""
    SessionLocal = game_cards_env
    with SessionLocal() as seed:
        seed.add_all(
            [
                GuessRodeoCard(
                    id=507,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9007,
                    card_key="rodeo:507",
                    prompt="<empty>",
                    sub="",
                    topic="Sports",
                    tags={"source": "machine", "rejected_faults": ["empty_prompt"]},
                    active=False,
                ),
                GuessRodeoCard(
                    id=508,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9008,
                    card_key="rodeo:508",
                    prompt="<placeholder-note>",
                    sub="Fallback subtitle alone does not rescue an empty prompt",
                    topic="Sports",
                    tags={"source": "machine", "proposer_version": 2},
                    active=False,
                ),
                GuessRodeoCard(
                    id=509,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9009,
                    card_key="rodeo:509",
                    prompt="   ",
                    sub="",
                    topic="Sports",
                    tags={"source": "machine"},
                    active=False,
                ),
                # Prior owner answers recorded on rejected (502) and <empty> (507) rows stay stored,
                # must NOT be counted or surfaced in summary/results/batches.
                RankingGrade(
                    slate_id=BATCH_GAME_CARDS_TRIAGE,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=1,
                    item_key="rodeo:srv-502",
                    grade="neither",
                    note="Legacy answer on rejected row",
                ),
                RankingGrade(
                    slate_id=BATCH_GAME_CARDS_TRIAGE,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=2,
                    item_key="rodeo:srv-507",
                    grade="neither",
                    note="Legacy answer on <empty> row",
                ),
            ]
        )
        seed.commit()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_detail = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_detail.status_code == 200
        item_keys = {it["item_key"] for it in r_detail.json()["items"]}
        for excluded_key in ("rodeo:srv-502", "rodeo:srv-503", "rodeo:srv-507", "rodeo:srv-508", "rodeo:srv-509"):
            assert excluded_key not in item_keys

        r_batches = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batches.status_code == 200
        gc_opt = next(b for b in r_batches.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        assert gc_opt["completed_count"] == 0

        r_sum = await client.get(
            "/api/admin/ranking/label/summary",
            params={"batch_id": BATCH_GAME_CARDS_TRIAGE},
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_sum.status_code == 200
        assert r_sum.json()["done_count"] == 0

        r_res = await client.get(
            "/api/admin/ranking/label/results",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_res.status_code == 200
        gc_res = next(b for b in r_res.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        assert all(c["answers"] == [] for c in gc_res["cards"])
        assert not any(
            c["item_key"] in {"rodeo:srv-502", "rodeo:srv-507", "rodeo:srv-508", "rodeo:srv-509"}
            for c in gc_res["cards"]
        )

    # Prior answers in ranking_grades are preserved untouched (not deleted).
    with SessionLocal() as check_s:
        stored = (
            check_s.query(RankingGrade)
            .filter_by(slate_id=BATCH_GAME_CARDS_TRIAGE, grader="user:101")
            .all()
        )
        assert {r.item_key for r in stored} == {"rodeo:srv-502", "rodeo:srv-507"}


@pytest.mark.asyncio
async def test_call372_in_place_rodeo_rewrite_is_never_masked_by_prior_grade(game_cards_env):
    """512 test (#15824): an answer under a prior version (bare or explicit :vN) never masks a rewrite."""
    from datetime import timedelta

    from app.utils.guess_rodeo_bank import _upsert_proposed_card

    SessionLocal = game_cards_env
    rewrite_at = datetime(2025, 2, 1, 18, 0, tzinfo=timezone.utc)
    prior_grade_at = rewrite_at - timedelta(days=5)
    with SessionLocal() as seed:
        for row in seed.query(GuessRodeoCard).all():
            if row.id in (501, 506):
                row.active = True
                row.tags = {"source": "machine"}
        seed.add_all(
            [
                GuessRodeoCard(
                    id=512,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9012,
                    card_key="rodeo:512",
                    prompt="<empty>",
                    sub="",
                    topic="Sports",
                    tags={"source": "machine"},
                    active=False,
                    version=1,
                    created_at=prior_grade_at - timedelta(days=1),
                    updated_at=prior_grade_at - timedelta(days=1),
                ),
                RankingGrade(
                    slate_id=BATCH_GAME_CARDS_TRIAGE,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=1,
                    item_key="rodeo:srv-512",
                    grade="neither",
                    note="Legacy answer before rewrite",
                    graded_at=prior_grade_at,
                ),
            ]
        )
        seed.commit()

        # Run in-place replacement (bumps version=2 and updated_at=rewrite_at > prior_grade_at),
        # then set inactive to re-enter labeling.
        unreached: dict[int, str] = {512: "Sports"}
        async_s = _AsyncSessionAdapter(seed)
        await _upsert_proposed_card(
            async_s,
            existing_id=512,
            unreached_kept_topics=unreached,
            market_id=8001,
            outcome_id=9012,
            prompt="Fictional Metro Rail reaches Airport before 2027",
            sub="Clean rewritten subtitle",
            topic="Sports",
            tags={"source": "machine"},
            active=False,
            now=rewrite_at,
        )
        # Re-bump version to 3 with a stale explicit :v2 grade (even with graded_at >= updated_at):
        # older explicit :vN answers NEVER count.
        row_512 = seed.get(GuessRodeoCard, 512)
        assert row_512 is not None and int(row_512.version) == 2
        seed.add(
            RankingGrade(
                slate_id=BATCH_GAME_CARDS_TRIAGE,
                surface="label_triage",
                grader="user:101",
                expert=True,
                position=2,
                item_key="rodeo:srv-512:v2",
                grade="interesting",
                note="Older v2 answer before v3 rewrite",
                graded_at=rewrite_at + timedelta(days=1),
            )
        )
        row_512.version = 3
        row_512.updated_at = rewrite_at + timedelta(hours=12)
        seed.commit()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_detail = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_detail.status_code == 200
        detail = r_detail.json()
        item_keys = [it["item_key"] for it in detail["items"]]
        assert "rodeo:srv-512:v3" in item_keys
        assert "rodeo:srv-512" not in item_keys
        assert "rodeo:srv-512:v2" not in item_keys
        assert detail["already_completed"] == 0

        r_sum = await client.get(
            "/api/admin/ranking/label/summary",
            params={"batch_id": BATCH_GAME_CARDS_TRIAGE},
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_sum.status_code == 200
        assert r_sum.json()["done_count"] == 0

        r_batches = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batches.status_code == 200
        gc_opt = next(b for b in r_batches.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        assert gc_opt["completed_count"] == 0

        r_res = await client.get(
            "/api/admin/ranking/label/results",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_res.status_code == 200
        gc_res = next(b for b in r_res.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        rewritten = next(c for c in gc_res["cards"] if c["item_key"] == "rodeo:srv-512:v3")
        assert rewritten["answers"] == []


@pytest.mark.asyncio
async def test_call372_owner_answer_after_rewrite_on_bare_key_stays_completed(game_cards_env):
    """613 test (#15824): a legacy bare-key grade >= updated_at on v2 counts for :v2 and is not re-asked."""
    SessionLocal = game_cards_env
    rewritten_at = datetime(2025, 1, 20, 12, 0, tzinfo=timezone.utc)
    graded_at = datetime(2025, 1, 30, 12, 0, tzinfo=timezone.utc)
    with SessionLocal() as seed:
        for row in seed.query(GuessRodeoCard).all():
            if row.id in (501, 506):
                row.active = True
                row.tags = {"source": "machine"}
        seed.add_all(
            [
                GuessRodeoCard(
                    id=613,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9013,
                    card_key="rodeo:613",
                    prompt="Fictional Harbor Ferry runs all night in 2027",
                    sub="Clean v2 text graded after rewrite",
                    topic="Sports",
                    tags={"source": "machine"},
                    active=False,
                    version=2,
                    created_at=datetime(2025, 1, 10, 12, 0, tzinfo=timezone.utc),
                    updated_at=rewritten_at,
                ),
                RankingGrade(
                    slate_id=BATCH_GAME_CARDS_TRIAGE,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=1,
                    item_key="rodeo:srv-613",
                    grade="shareable",
                    note="Owner Keep after v2 rewrite",
                    graded_at=graded_at,
                ),
            ]
        )
        seed.commit()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_detail = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_detail.status_code == 200
        detail = r_detail.json()
        assert "rodeo:srv-613:v2" not in {it["item_key"] for it in detail["items"]}
        assert "rodeo:srv-613" not in {it["item_key"] for it in detail["items"]}
        assert detail["already_completed"] == 1

        r_batches = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batches.status_code == 200
        gc_opt = next(b for b in r_batches.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        assert gc_opt["completed_count"] == 1

        r_sum = await client.get(
            "/api/admin/ranking/label/summary",
            params={"batch_id": BATCH_GAME_CARDS_TRIAGE},
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_sum.status_code == 200
        sum_body = r_sum.json()
        assert sum_body["done_count"] == 1
        assert sum_body["expert_labeler_count"] == 1

        r_res = await client.get(
            "/api/admin/ranking/label/results",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_res.status_code == 200
        gc_res = next(b for b in r_res.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        card = next(c for c in gc_res["cards"] if c["item_key"] == "rodeo:srv-613:v2")
        assert len(card["answers"]) == 1
        assert card["answers"][0]["answer"] == "keep"


@pytest.mark.asyncio
async def test_call372_current_version_key_survives_sweep_updated_at_move_714(game_cards_env):
    """714 test (#15824): an answer on the current key (v1 bare or v2 :v2) stays done even if updated_at moves."""
    from datetime import timedelta

    SessionLocal = game_cards_env
    graded_at = datetime(2025, 1, 20, 12, 0, tzinfo=timezone.utc)
    swept_at = graded_at + timedelta(days=1)
    with SessionLocal() as seed:
        for row in seed.query(GuessRodeoCard).all():
            if row.id in (501, 506):
                row.active = True
                row.tags = {"source": "machine"}
        seed.add_all(
            [
                GuessRodeoCard(
                    id=714,
                    card_kind="single_outcome",
                    market_id=8001,
                    outcome_id=9014,
                    card_key="rodeo:714",
                    prompt="Fictional Alpine Tram opens before 2028",
                    sub="Unchanged v1 text later deactivated by sweep",
                    topic="Sports",
                    tags={"source": "machine"},
                    active=False,
                    version=1,
                    created_at=graded_at - timedelta(days=2),
                    updated_at=swept_at,
                ),
                GuessRodeoCard(
                    id=715,
                    card_kind="single_outcome",
                    market_id=8003,
                    outcome_id=9015,
                    card_key="rodeo:715",
                    prompt="Fictional Coastal Bridge tolls drop before 2028",
                    sub="Versioned v2 text later deactivated by sweep",
                    topic="Sports",
                    tags={"source": "machine"},
                    active=False,
                    version=2,
                    created_at=graded_at - timedelta(days=2),
                    updated_at=swept_at,
                ),
                RankingGrade(
                    slate_id=BATCH_GAME_CARDS_TRIAGE,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=1,
                    item_key="rodeo:srv-714",
                    grade="neither",
                    note="Owner Drop on v1 before sweep deactivated row",
                    graded_at=graded_at,
                ),
                RankingGrade(
                    slate_id=BATCH_GAME_CARDS_TRIAGE,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=2,
                    item_key="rodeo:srv-715:v2",
                    grade="shareable",
                    note="Owner Keep on v2 before sweep updated_at moved",
                    graded_at=graded_at,
                ),
            ]
        )
        seed.commit()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_detail = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_detail.status_code == 200
        detail = r_detail.json()
        detail_keys = {it["item_key"] for it in detail["items"]}
        assert "rodeo:srv-714" not in detail_keys
        assert "rodeo:srv-715:v2" not in detail_keys
        assert detail["already_completed"] == 2

        r_batches = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batches.status_code == 200
        gc_opt = next(b for b in r_batches.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        assert gc_opt["completed_count"] == 2

        r_sum = await client.get(
            "/api/admin/ranking/label/summary",
            params={"batch_id": BATCH_GAME_CARDS_TRIAGE},
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_sum.status_code == 200
        assert r_sum.json()["done_count"] == 2


@pytest.mark.asyncio
async def test_load_excluded_game_card_item_keys_reads_only_id_prompt_and_tags(game_cards_env):
    """Call 372 follow-up: load_excluded_game_card_item_keys projects only id, prompt, and tags."""
    SessionLocal = game_cards_env
    seen_sql: list[str] = []

    class _RecordingSession(_AsyncSessionAdapter):
        async def execute(self, statement, params=None):
            seen_sql.append(str(statement.compile()))
            return await super().execute(statement, params)

    with SessionLocal() as sync_s:
        excluded = await gcl.load_excluded_game_card_item_keys(_RecordingSession(sync_s))

    assert excluded == {"rodeo:srv-502", "rodeo:srv-503"}
    assert len(seen_sql) == 1
    select_head = seen_sql[0].split("FROM", 1)[0]
    assert "guess_rodeo_cards.id" in select_head
    assert "guess_rodeo_cards.prompt" in select_head
    assert "guess_rodeo_cards.tags" in select_head
    for omitted in ("guess_rodeo_cards.sub", "guess_rodeo_cards.card_key", "guess_rodeo_cards.topic"):
        assert omitted not in select_head


@pytest.mark.asyncio
async def test_owner_kept_triage_cards_limits_window_to_discover_triage_batches(tmp_path):
    """Call 372 follow-up: non-Discover Keep rows (Game cards, Rodeo pair) do not crowd 120 window."""
    from datetime import timedelta

    from app.models.models import RankingSlateSnapshot
    from app.routes.admin_ranking_eval import _load_owner_kept_triage_cards

    db_path = tmp_path / "kept_window.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    RankingGrade.__table__.create(engine, checkfirst=True)
    RankingSlateSnapshot.__table__.create(engine, checkfirst=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    now = datetime(2025, 2, 1, 18, 0, tzinfo=timezone.utc)
    try:
        with SessionLocal() as seed:
            seed.add(
                RankingSlateSnapshot(
                    id="discover-slate-2025-02-01",
                    slate_id="discover-slate-2025-02-01",
                    surface="discover",
                    captured_at=now - timedelta(hours=12),
                    ranker_version="v1",
                    served_order=[],
                    summary={},
                    candidates=[
                        {
                            "item_key": "futures:99901",
                            "type": "futures",
                            "data": {
                                "id": 99901,
                                "name": "Fictional Metro Rail opens on time",
                                "llm_sport_category": "politics",
                                "top_outcomes": [
                                    {"name": "Yes", "probability": 0.61},
                                    {"name": "No", "probability": 0.39},
                                ],
                            },
                        }
                    ],
                )
            )
            seed.add(
                RankingGrade(
                    slate_id="label-triage-daily-2025-02-01",
                    surface="label_triage",
                    grader="owner",
                    expert=True,
                    position=1,
                    item_key="futures:99901",
                    grade="shareable",
                    graded_at=now - timedelta(hours=10),
                )
            )
            # Newer Keep grades from Rodeo pair and Game cards sets (>120) must not push out Discover Keep.
            for idx in range(125):
                batch = "label-rodeo-pair-v1" if idx % 2 == 0 else BATCH_GAME_CARDS_TRIAGE
                seed.add(
                    RankingGrade(
                        slate_id=batch,
                        surface="label_triage",
                        grader="owner",
                        expert=True,
                        position=idx + 1,
                        item_key=f"non-discover-{idx}",
                        grade="shareable",
                        graded_at=now - timedelta(minutes=idx + 1),
                    )
                )
            seed.commit()

        with SessionLocal() as read_s:
            kept = await _load_owner_kept_triage_cards(_AsyncSessionAdapter(read_s))
    finally:
        engine.dispose()

    assert [c["item_key"] for c in kept] == ["futures:99901"]


def test_game_cards_30_card_15_market_payload_never_repeats_within_12_cards():
    """Call 371 item 5 review: Game cards batch enforces 12-card spacing and strips _market_keys."""
    from app.utils.label_batch_mixing import find_market_repeat_conflicts
    from app.utils.unified_labeling import build_batch_payload

    items = []
    for m_idx in range(15):
        mid = 910000 + m_idx
        for copy_idx in range(2):
            items.append(
                gcl._game_card_triage_item(
                    item_key=f"rodeo:srv-{100 + m_idx * 2 + copy_idx}",
                    category="Rodeo · Sports",
                    date_line="srv · machine candidate",
                    prompt_text=f"Metro league match {m_idx} copy {copy_idx}",
                    sub_text="",
                    preview_rows=[{"label": "The answer", "percent": 55}],
                    footer_note=f"Card srv-{100 + m_idx * 2 + copy_idx} (machine candidate)",
                    source="guess_rodeo:machine",
                    issue_context=f"rodeo_id=srv-{100 + m_idx * 2 + copy_idx}",
                    market_ids=[mid],
                )
            )
    spec = gcl.build_game_cards_triage_spec(items)
    assert spec["used_for"].startswith("Your ")
    assert "automated" not in spec["used_for"].lower()

    payload = build_batch_payload(BATCH_GAME_CARDS_TRIAGE, spec_override=spec)
    assert len(payload["items"]) >= 26
    assert all("_market_keys" not in it for it in payload["items"])
    assert find_market_repeat_conflicts(payload["items"]) == []


@pytest.mark.asyncio
async def test_live_load_game_cards_triage_spec_drops_or_spaces_shared_markets(tmp_path):
    """Live DB Game cards load drops un-spaceable shared-market cards in build_batch_payload."""
    from app.utils.label_batch_mixing import find_market_repeat_conflicts
    from app.utils.unified_labeling import build_batch_payload

    db_path = tmp_path / "live_spacing.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    for tbl in (
        Event.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        GuessDailyEdition.__table__,
        GuessRodeoCard.__table__,
    ):
        tbl.create(engine, checkfirst=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    try:
        with SessionLocal() as seed:
            for idx in range(4):
                mid = 700 + idx
                seed.add(
                    FuturesMarket(
                        id=mid,
                        source="kalshi",
                        external_id=f"KX-SPACE-{mid}",
                        name=f"Fictional Harbor Cup {idx}",
                        category="sports",
                        status="open",
                    )
                )
                seed.add(
                    GuessRodeoCard(
                        id=10 + idx,
                        card_key=f"rodeo-shared-{idx}",
                        market_id=mid,
                        topic="Sports",
                        card_kind="chance",
                        prompt=f"Fictional Harbor Cup {idx} finishes early (Rodeo phrasing)",
                        active=False,
                        tags={"source": "machine"},
                    )
                )
            seed.add(
                GuessDailyEdition(
                    day_pt=date(2025, 11, 14),
                    edition_code="SPC14",
                    frozen_at=datetime(2025, 11, 14, 12, 0, tzinfo=timezone.utc),
                    pack_json={
                        "cards": [
                            {
                                "id": f"w_c{idx}",
                                "kind": "side",
                                "topic": "Sports",
                                "prompt": f"Fictional Harbor Cup {idx} finishes early (Daily phrasing)",
                            }
                            for idx in range(4)
                        ]
                    },
                    source_snapshot=[{"card_id": f"w_c{idx}", "market_id": 700 + idx} for idx in range(4)],
                )
            )
            seed.commit()

        with SessionLocal() as read_s:
            spec = await load_game_cards_triage_spec(_AsyncSessionAdapter(read_s))
        assert len(spec["real_items"]) == 8
        payload = build_batch_payload(BATCH_GAME_CARDS_TRIAGE, spec_override=spec)
        assert len(payload["items"]) == 4
        assert all("_market_keys" not in it for it in payload["items"])
        assert find_market_repeat_conflicts(payload["items"]) == []
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_short_resume_http_finish_and_reopen_consistency(game_cards_env):
    """Checker 4:06 PM (#14562): HTTP /label/batches and /label/batch agree on short resume & reopen."""
    from datetime import timedelta

    SessionLocal = game_cards_env
    t0 = datetime(2025, 2, 1, 12, 0, tzinfo=timezone.utc)
    with SessionLocal() as seed:
        seed.query(GuessRodeoCard).delete()
        seed.query(GuessDailyEdition).delete()
        for i in range(1, 5):
            mid = 8800 + i
            oid = 9800 + i
            seed.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"KX-SHORT-{mid}",
                    name=f"Fictional River Cup {i}",
                    category="sports",
                    status="open",
                )
            )
            seed.add(
                FuturesOutcome(
                    id=oid,
                    market_id=mid,
                    external_id=f"yes-{i}",
                    name=f"River Club {i}",
                    current_probability=0.55,
                )
            )
            seed.add(
                GuessRodeoCard(
                    id=800 + i,
                    card_kind="single_outcome",
                    market_id=mid,
                    outcome_id=oid,
                    card_key=f"rodeo:short:{i}",
                    prompt=f"Fictional River Cup {i} finishes early",
                    sub="Measured across made-up fixtures.",
                    topic="Sports",
                    tags={"source": "machine", "proposer_version": 1},
                    active=False,
                    created_at=t0,
                    updated_at=t0,
                )
            )
        # Add two Rodeo cards sharing market 8810 (so at most one can appear within <13 slots).
        seed.add(
            FuturesMarket(
                id=8810,
                source="kalshi",
                external_id="KX-SHORT-8810",
                name="Fictional Twin Harbor Trophy",
                category="sports",
                status="open",
            )
        )
        for idx, cid in enumerate((811, 812), start=1):
            oid = 9810 + idx
            seed.add(
                FuturesOutcome(
                    id=oid,
                    market_id=8810,
                    external_id=f"twin-{idx}",
                    name=f"Twin Harbor Side {idx}",
                    current_probability=0.45,
                )
            )
            seed.add(
                GuessRodeoCard(
                    id=cid,
                    card_kind="single_outcome",
                    market_id=8810,
                    outcome_id=oid,
                    card_key=f"rodeo:twin:{cid}",
                    prompt=f"Fictional Twin Harbor Trophy phrasing {idx}",
                    sub="Measured across made-up fixtures.",
                    topic="Sports",
                    tags={"source": "machine", "proposer_version": 1},
                    active=False,
                    created_at=t0,
                    updated_at=t0,
                )
            )
        # Mark the 4 distinct cards (801..804) already answered at t0.
        for pos, cid in enumerate((801, 802, 803, 804), start=1):
            seed.add(
                RankingGrade(
                    slate_id=BATCH_GAME_CARDS_TRIAGE,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=pos,
                    item_key=f"rodeo:srv-{cid}",
                    grade="shareable",
                    note="Earlier session answer",
                    graded_at=t0 + timedelta(minutes=pos),
                )
            )
        seed.commit()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_detail1 = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_detail1.status_code == 200
        d1 = r_detail1.json()
        assert len(d1["items"]) == 1
        assert d1["already_completed"] == 4
        assert d1["total_items"] == 5

        r_batches1 = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batches1.status_code == 200
        gc1 = next(b for b in r_batches1.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        assert gc1["completed_count"] == 4
        assert gc1["total_items"] == 5

        # Answer the single offered card (811 or 812); on reopen the other sibling must not appear.
        offered = d1["items"][0]
        r_post = await client.post(
            "/api/admin/ranking/label/answers",
            headers={"Authorization": "Bearer tok-owner"},
            json={
                "batch_id": BATCH_GAME_CARDS_TRIAGE,
                "item_key": offered["item_key"],
                "position": offered["position"],
                "answer": "keep",
            },
        )
        assert r_post.status_code == 200

        r_detail2 = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_GAME_CARDS_TRIAGE}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_detail2.status_code == 200
        d2 = r_detail2.json()
        assert d2["items"] == []
        assert d2["already_completed"] == 5
        assert d2["total_items"] == 5

        r_batches2 = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batches2.status_code == 200
        gc2 = next(b for b in r_batches2.json()["batches"] if b["batch_id"] == BATCH_GAME_CARDS_TRIAGE)
        assert gc2["completed_count"] == 5
        assert gc2["total_items"] == 5


@pytest.mark.asyncio
async def test_owner_extra_room_only_adds_ended_played_daily(game_cards_env, monkeypatch):
    from app.utils import game_cards_label_batch as cards

    monkeypatch.setattr(cards, "GAME_CARDS_MAX_ITEMS", 3)
    kwargs = dict(
        now_utc=datetime(2025, 11, 15, 18, 0, tzinfo=timezone.utc),
        machine_cards_cleared=False,
    )
    with game_cards_env() as session:
        db = _AsyncSessionAdapter(session)
        ordinary = await load_game_cards_triage_spec(db, limit=3, **kwargs)
        more = await load_game_cards_triage_spec(db, limit=cards.OWNER_GAME_CARDS_MAX_ITEMS, **kwargs)
        bounded = await load_game_cards_triage_spec(db, limit=5, **kwargs)
    rows = more["real_items"]
    assert rows[:3] == ordinary["real_items"]
    assert rows[:5] == bounded["real_items"]
    assert [r["item_key"] for r in rows[3:]] == [
        "daily:2025-11-14:e1", "daily:2025-11-14:e2", "daily:2025-11-14:m1",
        "daily:2025-11-14:h1", "daily:2025-11-14:h5", "daily:2025-11-12:c2",
    ]
