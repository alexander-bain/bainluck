"""Tests for #15868 Call 378 item 3: Rodeo cards in play inbox batch & grades act live."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

import app.utils.guess_rodeo_bank as bank_mod
from app.main import app
from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    GuessCardRating,
    GuessDailyEdition,
    GuessRodeoCard,
    RankingGrade,
    Sport,
    Team,
    User,
)
from app.services import get_db, get_db_rw
from app.utils.label_batch_mixing import extract_item_market_keys
from app.utils.rodeo_in_play_label_batch import (
    BATCH_RODEO_IN_PLAY,
    RODEO_IN_PLAY_USED_FOR,
    load_rodeo_in_play_spec,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


TEST_ADMIN_TOKEN = "-".join(["test", "token", "15868"])


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    async def scalar(self, statement):
        return self._s.scalar(statement)

    async def scalars(self, statement):
        return self._s.scalars(statement)

    def add(self, obj):
        self._s.add(obj)

    def in_transaction(self):
        return self._s.in_transaction()

    @asynccontextmanager
    async def begin_nested(self):
        with self._s.begin_nested():
            yield self

    async def commit(self):
        self._s.commit()

    async def refresh(self, obj):
        self._s.refresh(obj)

    async def rollback(self):
        self._s.rollback()

    async def close(self):
        self._s.close()


def _seed_market_and_card(
    seed: Session,
    *,
    card_id: int,
    market_id: int,
    outcome_id: int,
    prompt: str,
    sub: str,
    topic: str = "Sports",
    source: str = "machine",
    now: datetime,
    prob: float = 0.42,
    volume_24h: float = 1000.0,
) -> None:
    if seed.get(FuturesMarket, market_id) is None:
        seed.add(
            FuturesMarket(
                id=market_id,
                source="kalshi",
                external_id=f"KX-TEST-{market_id}",
                name=f"Fictional {prompt}",
                category="sports",
                status="open",
                market_tier=1,
                llm_sport_category=topic,
                resolution_date=now + timedelta(days=45),
                volume_24h=volume_24h,
                mutually_exclusive=True,
                market_metadata={
                    "discover_llm": {
                        "schema_version": 1,
                        "topic": topic,
                        "subtopic": "major",
                        "audience_scope": "broad",
                        "salience_score": 4,
                        "entities": [f"Club {card_id}"],
                        "junk_flags": [],
                    }
                },
            )
        )
        seed.add(
            FuturesOutcome(
                id=outcome_id + 1000,
                market_id=market_id,
                external_id=f"OUT-{outcome_id}-NO",
                name="No",
                current_probability=round(1.0 - prob, 4),
                current_yes_bid=round(1.0 - prob - 0.01, 4),
                current_yes_ask=round(1.0 - prob + 0.01, 4),
                last_updated=now,
            )
        )
    if seed.get(FuturesOutcome, outcome_id) is None:
        seed.add(
            FuturesOutcome(
                id=outcome_id,
                market_id=market_id,
                external_id=f"OUT-{outcome_id}-YES",
                name=f"Contender {card_id}",
                current_probability=prob,
                current_yes_bid=round(prob - 0.01, 4),
                current_yes_ask=round(prob + 0.01, 4),
                last_updated=now,
            )
        )
    seed.add(
        GuessRodeoCard(
            id=card_id,
            card_kind="single_outcome",
            market_id=market_id,
            outcome_id=outcome_id,
            card_key=f"rodeo:{card_id}",
            prompt=prompt,
            sub=sub,
            topic=topic,
            tags={
                "source": source,
                "proposer_version": bank_mod.PROPOSER_VERSION,
            },
            active=True,
            version=1,
            created_at=now,
            updated_at=now,
        )
    )


@pytest.fixture
def rodeo_in_play_env(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", TEST_ADMIN_TOKEN)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)
    monkeypatch.setattr(bank_mod, "RODEO_MACHINE_CARDS_CLEARED", True)
    monkeypatch.setattr(bank_mod, "owner_card_rating_for_statement", lambda *_a, **_kw: None)

    now = datetime.now(timezone.utc).replace(microsecond=0)
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    tables = [
        User.__table__,
        RankingGrade.__table__,
        Sport.__table__,
        Event.__table__,
        Team.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        FuturesOddsSnapshot.__table__,
        GuessDailyEdition.__table__,
        GuessRodeoCard.__table__,
        GuessCardRating.__table__,
    ]
    for tbl in tables:
        tbl.create(engine, checkfirst=True)

    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    topics = bank_mod.RODEO_TOPICS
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
                    firebase_uid="uid-labeler",
                    email="devon.brooks@example.com",
                    display_name="Devon Brooks",
                    access_level="labeler",
                ),
                User(
                    id=103,
                    firebase_uid="uid-reader",
                    email="maya.lin@example.com",
                    display_name="Maya Lin",
                    access_level="reader",
                ),
                User(
                    id=104,
                    firebase_uid="uid-admin",
                    email="jordan.cole@example.com",
                    display_name="Jordan Cole",
                    access_level="admin",
                ),
            ]
        )
        # Seed 16 cards; cards 1 and 2 share market 7001 so 12-card market spacing is verified.
        for idx in range(1, 17):
            mid = 7001 if idx in (1, 2) else 7000 + idx
            _seed_market_and_card(
                seed,
                card_id=idx,
                market_id=mid,
                outcome_id=9000 + idx,
                prompt=f"Harbor Cup contender {idx} wins the regional title",
                sub=f"Fictional bracket line for contender {idx}.",
                topic=topics[(idx - 1) % len(topics)],
                source=bank_mod.DAILY_STOCK_TAG_SOURCE if idx == 16 else "machine",
                now=now,
                prob=0.25 + (idx % 6) * 0.08,
                volume_24h=2000.0 - idx * 25.0,
            )
        seed.commit()

    monkeypatch.setattr(
        bank_mod,
        "withheld_price_outcome_ids_for_markets",
        AsyncMock(return_value={7000 + i: set() for i in range(1, 17)}),
    )

    def _verify(token, *a, **kw):
        return {
            "tok-owner": {"uid": "uid-owner", "email": "owner@example.com"},
            "tok-labeler": {"uid": "uid-labeler", "email": "devon.brooks@example.com"},
            "tok-reader": {"uid": "uid-reader", "email": "maya.lin@example.com"},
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

    async def _override_db():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        yield SessionLocal, now
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_rodeo_in_play_batch_contract_spacing_and_permissions(rodeo_in_play_env):
    SessionLocal, now = rodeo_in_play_env
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_reader = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
            headers={"Authorization": "Bearer tok-reader"},
        )
        assert r_reader.status_code == 403

        r_list = await client.get(
            "/api/admin/ranking/label/batches",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_list.status_code == 200
        batches_by_id = {b["batch_id"]: b for b in r_list.json()["batches"]}
        assert BATCH_RODEO_IN_PLAY in batches_by_id
        batch_opt = batches_by_id[BATCH_RODEO_IN_PLAY]
        assert batch_opt["title"] == "Rodeo cards in play"
        assert batch_opt["short_label"] == "Rodeo in play"
        assert batch_opt["used_for"] == RODEO_IN_PLAY_USED_FOR
        assert batch_opt["example_count"] == 0
        assert batch_opt["total_items"] == 16

        r_batch = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batch.status_code == 200
        payload = r_batch.json()
        assert payload["examples"] == []
        assert payload["used_for"] == RODEO_IN_PLAY_USED_FOR
        assert [c["value"] for c in payload["choices"]] == ["keep", "fix", "dull", "drop"]
        assert [c["label"] for c in payload["choices"]] == ["Keep", "Fix", "Dull", "Drop"]

        items = payload["items"]
        assert len(items) == 16
        assert all(
            "dull" in it["prompt"].lower() and "game card" in it["prompt"].lower()
            for it in items
        )
        # Cards 1 and 2 share market 7001 and must be spaced >= 12 positions apart.
        positions_7001 = [
            it["position"]
            for it in items
            if it["item_key"] in ("rodeo:srv-1", "rodeo:srv-2")
        ]
        assert len(positions_7001) == 2
        assert abs(positions_7001[1] - positions_7001[0]) >= 12
        with SessionLocal() as check_s:
            raw_spec = await load_rodeo_in_play_spec(_AsyncSessionAdapter(check_s), now_utc=now)
            keys_7001 = [
                it["item_key"]
                for it in raw_spec["real_items"]
                if "mid:7001" in extract_item_market_keys(it)
            ]
            assert set(keys_7001) == {"rodeo:srv-1", "rodeo:srv-2"}


@pytest.mark.asyncio
async def test_grades_act_drop_dull_fix_rewrite_and_keep_end_to_end(rodeo_in_play_env):
    SessionLocal, now = rodeo_in_play_env
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_batch = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batch.status_code == 200
        by_key = {it["item_key"]: it for it in r_batch.json()["items"]}

        # Sequential answers submitted from the initially loaded batch must not 422
        # even as earlier Drop/Dull/Fix answers shrink the live list.
        # 1) Drop card 1 (even daily_stock / machine) -> leaves bank at once
        # 2) Dull card 2 -> leaves bank at once
        # 3) Fix card 3 -> hides card 3 until rewritten
        # 4) Keep card 4 -> stays in play
        for item_key, answer in (
            ("rodeo:srv-1", "drop"),
            ("rodeo:srv-2", "dull"),
            ("rodeo:srv-3", "fix"),
            ("rodeo:srv-4", "keep"),
        ):
            item = by_key[item_key]
            r_ans = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-owner"},
                json={
                    "batch_id": BATCH_RODEO_IN_PLAY,
                    "position": item["position"],
                    "item_key": item["item_key"],
                    "answer": answer,
                    "note": "Needs clearer club phrasing" if answer == "fix" else None,
                },
            )
            assert r_ans.status_code == 200, r_ans.text

        # Served route /api/guess/rodeo/cards immediately drops 1, 2, 3 while keeping 4.
        r_rodeo = await client.get("/api/guess/rodeo/cards?limit=100")
        assert r_rodeo.status_code == 200
        served_ids = {int(c["card_id"]) for c in r_rodeo.json()["cards"]}
        assert 1 not in served_ids
        assert 2 not in served_ids
        assert 3 not in served_ids
        assert 4 in served_ids

        # Inbox batch now omits Drop/Dull/Fix cards AND omits Keep card 4 (already done for grader).
        r_after = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_after.status_code == 200
        remaining_keys = {it["item_key"] for it in r_after.json()["items"]}
        assert "rodeo:srv-1" not in remaining_keys
        assert "rodeo:srv-2" not in remaining_keys
        assert "rodeo:srv-3" not in remaining_keys
        assert "rodeo:srv-4" not in remaining_keys
        assert len(remaining_keys) == 12

        # include_completed=True shows card 4 (still in play) but NOT retired cards 1, 2, 3.
        r_inc = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}?include_completed=true",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_inc.status_code == 200
        in_play_keys = {it["item_key"] for it in r_inc.json()["items"]}
        assert in_play_keys & {"rodeo:srv-1", "rodeo:srv-2", "rodeo:srv-3"} == set()
        assert "rodeo:srv-4" in in_play_keys

        # Summary and owner results retain Drop/Dull/Fix/Keep answers via include_grade_retired.
        r_sum = await client.get(
            f"/api/admin/ranking/label/summary?batch_id={BATCH_RODEO_IN_PLAY}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_sum.status_code == 200
        assert r_sum.json()["done_count"] == 4

        r_res = await client.get(
            "/api/admin/ranking/label/results",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_res.status_code == 200
        in_play_res = next(
            b for b in r_res.json()["batches"] if b["batch_id"] == BATCH_RODEO_IN_PLAY
        )
        res_by_key = {c["item_key"]: c for c in in_play_res["cards"]}
        assert res_by_key["rodeo:srv-1"]["answers"][0]["answer"] == "drop"
        assert res_by_key["rodeo:srv-2"]["answers"][0]["answer"] == "dull"
        assert res_by_key["rodeo:srv-3"]["answers"][0]["answer"] == "fix"
        assert res_by_key["rodeo:srv-4"]["answers"][0]["answer"] == "keep"

        # Refresh keeps 1, 2, 3 deactivated without falsely unhiding Fix card 3.
        with SessionLocal() as sync_s:
            async_s = _AsyncSessionAdapter(sync_s)
            ref_res = await bank_mod.refresh_guess_rodeo_cards_bank(
                async_s,
                now_utc=now + timedelta(minutes=5),
                client=None,
                max_per_topic=50,
                market_scan_limit=50,
            )
            assert set(ref_res["cards_deactivated_by_reason"].keys()) == {
                "fault",
                "group_or_key_taken",
                "not_scanned",
                "no_dealable_outcome",
                "live_or_settling_soon",
                "topic_full",
                "market_not_open",
                "thumbs_down_outnumber_up",
            }
            for cid in (1, 2, 3):
                assert sync_s.get(GuessRodeoCard, cid).active is False
            assert sync_s.get(GuessRodeoCard, 4).active is True

            # Verify diagnostic include_all=True still exposes retired rows.
            all_served = await bank_mod.load_served_rodeo_cards(
                async_s, now_utc=now, limit=100, include_all=True
            )
            assert {int(c["card_id"]) for c in all_served["cards"]} >= {4}

            # Rewrite Fix card 3 via _upsert_proposed_card -> bumps version to 2 -> back in play!
            c3 = sync_s.get(GuessRodeoCard, 3)
            await bank_mod._upsert_proposed_card(
                async_s,
                existing_id=3,
                unreached_kept_topics={},
                market_id=int(c3.market_id),
                outcome_id=int(c3.outcome_id),
                prompt="Metro Lions clinch the regional bracket outright",
                sub="Rewritten club wording for contender 3.",
                topic=c3.topic,
                tags=dict(c3.tags or {}),
                active=True,
                now=now + timedelta(minutes=10),
            )
            # Even if Dull card 2 bumps version, Dull stays retired permanently.
            c2 = sync_s.get(GuessRodeoCard, 2)
            await bank_mod._upsert_proposed_card(
                async_s,
                existing_id=2,
                unreached_kept_topics={},
                market_id=int(c2.market_id),
                outcome_id=int(c2.outcome_id),
                prompt="Harbor Cup contender 2 reworded after dull",
                sub="Reworded dull card should stay retired.",
                topic=c2.topic,
                tags=dict(c2.tags or {}),
                active=True,
                now=now + timedelta(minutes=10),
            )
            sync_s.commit()

        # Card 3 is back on Rodeo route; Dull card 2 remains out; Fix returns as :v2 in batch.
        r_rodeo_rewritten = await client.get("/api/guess/rodeo/cards?limit=100")
        assert r_rodeo_rewritten.status_code == 200
        served_after_rewrite = {int(c["card_id"]) for c in r_rodeo_rewritten.json()["cards"]}
        assert 3 in served_after_rewrite
        assert 2 not in served_after_rewrite
        assert 1 not in served_after_rewrite

        r_batch_v2 = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batch_v2.status_code == 200
        v2_keys = {it["item_key"]: it for it in r_batch_v2.json()["items"]}
        assert "rodeo:srv-3:v2" in v2_keys
        assert v2_keys["rodeo:srv-3:v2"]["card"]["headline"] == (
            "Metro Lions clinch the regional bracket outright"
        )
        assert "rodeo:srv-2:v2" not in v2_keys

        # Grading :v2 as Fix hides it again until v3.
        v2_item = v2_keys["rodeo:srv-3:v2"]
        r_fix_v2 = await client.post(
            "/api/admin/ranking/label/answers",
            headers={"Authorization": "Bearer tok-owner"},
            json={
                "batch_id": BATCH_RODEO_IN_PLAY,
                "position": v2_item["position"],
                "item_key": "rodeo:srv-3:v2",
                "answer": "fix",
                "note": "Trim trailing detail",
            },
        )
        assert r_fix_v2.status_code == 200
        r_rodeo_v2_hidden = await client.get("/api/guess/rodeo/cards?limit=100")
        assert 3 not in {int(c["card_id"]) for c in r_rodeo_v2_hidden.json()["cards"]}


@pytest.mark.asyncio
async def test_game_cards_batch_grades_and_expert_precedence_also_act(rodeo_in_play_env):
    SessionLocal, now = rodeo_in_play_env
    with SessionLocal() as sync_s:
        # Daily_stock card 16 graded Drop via label-game-cards-v1 acts immediately.
        sync_s.add(
            RankingGrade(
                slate_id="label-game-cards-v1",
                surface="label_triage",
                grader="user:101",
                expert=True,
                position=1,
                item_key="rodeo:srv-16",
                grade="neither",
                graded_at=now + timedelta(minutes=1),
            )
        )
        # Helper drops card 5, then owner (expert=True) keeps card 5 -> owner wins!
        # Plus Call 378 item 3 addendum cases:
        # - card 6: single helper Drop with NO owner answer -> stays in play
        # - card 7: two helpers Keep then Drop with NO owner answer -> stays in play
        # - card 8: non-owner admin Drop (expert=True on admin User) -> stays in play
        sync_s.add_all(
            [
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:102",
                    expert=False,
                    position=5,
                    item_key="rodeo:srv-5",
                    grade="neither",
                    graded_at=now + timedelta(minutes=2),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=5,
                    item_key="rodeo:srv-5",
                    grade="shareable",
                    graded_at=now + timedelta(minutes=1),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:102",
                    expert=False,
                    position=6,
                    item_key="rodeo:srv-6",
                    grade="neither",
                    graded_at=now + timedelta(minutes=1),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:102",
                    expert=False,
                    position=7,
                    item_key="rodeo:srv-7",
                    grade="shareable",
                    graded_at=now + timedelta(minutes=1),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="helper-two",
                    expert=False,
                    position=7,
                    item_key="rodeo:srv-7",
                    grade="neither",
                    graded_at=now + timedelta(minutes=2),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:104",
                    expert=True,
                    position=8,
                    item_key="rodeo:srv-8",
                    grade="neither",
                    graded_at=now + timedelta(minutes=1),
                ),
            ]
        )
        sync_s.commit()

        async_s = _AsyncSessionAdapter(sync_s)
        served = await bank_mod.load_served_rodeo_cards(async_s, now_utc=now, limit=100)
        served_ids = {int(c["card_id"]) for c in served["cards"]}
        assert 16 not in served_ids
        assert {5, 6, 7, 8} <= served_ids

        spec = await load_rodeo_in_play_spec(async_s, now_utc=now)
        spec_keys = {it["item_key"] for it in spec["real_items"]}
        assert "rodeo:srv-16" not in spec_keys
        assert {"rodeo:srv-5", "rodeo:srv-6", "rodeo:srv-7", "rodeo:srv-8"} <= spec_keys
