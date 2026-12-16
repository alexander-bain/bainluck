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
        # Seed 64 cards (16 per topic, above the 60/10 floor); cards 1 and 2 share
        # market 7001 so 12-card market spacing is verified.
        for idx in range(1, 65):
            mid = 7001 if idx in (1, 2) else 7000 + idx
            _seed_market_and_card(
                seed,
                card_id=idx,
                market_id=mid,
                outcome_id=9000 + idx,
                prompt=f"Harbor Cup contender {idx} wins the regional title",
                sub=f"Fictional bracket line for contender {idx}.",
                topic=topics[(idx - 1) % len(topics)],
                source=bank_mod.DAILY_STOCK_TAG_SOURCE if idx == 64 else "machine",
                now=now,
                prob=0.52 + (idx % 6) * 0.06,
                volume_24h=2000.0 - idx * 10.0,
            )
        seed.commit()

    monkeypatch.setattr(
        bank_mod,
        "withheld_price_outcome_ids_for_markets",
        AsyncMock(return_value={7000 + i: set() for i in range(1, 65)}),
    )

    def _verify(token, *a, **kw):
        return {
            "tok-owner": {"uid": "uid-owner", "email": "owner@example.com"},
            "tok-labeler": {"uid": "uid-labeler", "email": "devon.brooks@example.com"},
            "tok-reader": {"uid": "uid-reader", "email": "maya.lin@example.com"},
            "tok-admin": {"uid": "uid-admin", "email": "jordan.cole@example.com"},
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

        # Set is owner-only (#15878): helpers and non-owner admins do not see it or open it.
        for tok in ("tok-labeler", "tok-admin"):
            r_hlp_list = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert r_hlp_list.status_code == 200
            assert BATCH_RODEO_IN_PLAY not in {
                b["batch_id"] for b in r_hlp_list.json()["batches"]
            }
            r_hlp_batch = await client.get(
                f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert r_hlp_batch.status_code == 403
            r_hlp_post = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": f"Bearer {tok}"},
                json={
                    "batch_id": BATCH_RODEO_IN_PLAY,
                    "position": 1,
                    "item_key": "rodeo:srv-1",
                    "answer": "drop",
                },
            )
            assert r_hlp_post.status_code == 403
            r_hlp_sum = await client.get(
                f"/api/admin/ranking/label/summary?batch_id={BATCH_RODEO_IN_PLAY}",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert r_hlp_sum.status_code == 403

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
        assert batch_opt["total_items"] == 64

        r_batch = await client.get(
            f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
            headers={"Authorization": "Bearer tok-owner"},
        )
        assert r_batch.status_code == 200
        payload = r_batch.json()
        assert payload["examples"] == []
        assert payload["used_for"] == RODEO_IN_PLAY_USED_FOR
        assert [c["value"] for c in payload["choices"]] == ["great", "keep", "fix", "dull", "drop"]
        assert [c["label"] for c in payload["choices"]] == ["Great", "Keep", "Fix", "Dull", "Drop"]

        items = payload["items"]
        assert len(items) == 64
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
        assert len(remaining_keys) == 60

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
                market_scan_limit=100,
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
        # Daily_stock card 64 graded Drop via label-game-cards-v1 acts immediately;
        # card 9 graded via legacy pre-account owner name also acts.
        sync_s.add_all(
            [
                RankingGrade(
                    slate_id="label-game-cards-v1",
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=1,
                    item_key="rodeo:srv-64",
                    grade="neither",
                    graded_at=now + timedelta(minutes=1),
                ),
                RankingGrade(
                    slate_id="label-game-cards-v1",
                    surface="label_triage",
                    grader="alex",
                    expert=True,
                    position=2,
                    item_key="rodeo:srv-9",
                    grade="neither",
                    graded_at=now + timedelta(minutes=1),
                ),
            ]
        )
        # Helper drops card 5, then owner (expert=True) keeps card 5 -> owner wins!
        # Plus Call 378 item 3 addendum cases:
        # - card 6: single helper Drop with NO owner answer -> stays in play
        # - card 7: two helpers Keep then Drop with NO owner answer -> stays in play
        # - card 8: non-owner admin Drop (expert=True on admin User) -> stays in play
        # - card 10: owner Keep then non-owner admin Drop (expert=True) -> stays in play
        # - card 11: owner Drop then helper Keep -> stays out of play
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
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=10,
                    item_key="rodeo:srv-10",
                    grade="shareable",
                    graded_at=now + timedelta(minutes=1),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:104",
                    expert=True,
                    position=10,
                    item_key="rodeo:srv-10",
                    grade="neither",
                    graded_at=now + timedelta(minutes=2),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=11,
                    item_key="rodeo:srv-11",
                    grade="neither",
                    graded_at=now + timedelta(minutes=1),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:102",
                    expert=False,
                    position=11,
                    item_key="rodeo:srv-11",
                    grade="shareable",
                    graded_at=now + timedelta(minutes=2),
                ),
            ]
        )
        sync_s.commit()

        async_s = _AsyncSessionAdapter(sync_s)
        served = await bank_mod.load_served_rodeo_cards(async_s, now_utc=now, limit=100)
        served_ids = {int(c["card_id"]) for c in served["cards"]}
        assert 64 not in served_ids
        assert 9 not in served_ids
        assert 11 not in served_ids
        assert {5, 6, 7, 8, 10} <= served_ids

        spec = await load_rodeo_in_play_spec(async_s, now_utc=now)
        spec_keys = {it["item_key"] for it in spec["real_items"]}
        assert "rodeo:srv-64" not in spec_keys
        assert "rodeo:srv-9" not in spec_keys
        assert "rodeo:srv-11" not in spec_keys
        assert {"rodeo:srv-5", "rodeo:srv-6", "rodeo:srv-7", "rodeo:srv-8", "rodeo:srv-10"} <= spec_keys


@pytest.mark.asyncio
async def test_rodeo_grade_floor_keeps_60_total_and_10_per_topic(rodeo_in_play_env):
    """Dull and Fix act only above the 60/10 floor; Drop always acts (#15878)."""
    SessionLocal, now = rodeo_in_play_env
    topics = bank_mod.RODEO_TOPICS
    with SessionLocal() as sync_s:
        # Case 1: 64 cards (16 per topic). Two Dull + two Fix leave 60 cards and >= 10 per topic -> all act.
        for idx, cid in enumerate((1, 2, 3, 4)):
            sync_s.add(
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=cid,
                    item_key=f"rodeo:srv-{cid}",
                    grade="dull" if idx < 2 else "interesting",
                    graded_at=now + timedelta(minutes=1 + idx),
                )
            )
        sync_s.commit()
        async_s = _AsyncSessionAdapter(sync_s)
        served_c1 = await bank_mod.load_served_rodeo_cards(async_s, now_utc=now, limit=100)
        assert served_c1["count"] == 60
        assert all(served_c1["by_topic"][t] == 15 for t in topics)
        assert {1, 2, 3, 4}.isdisjoint({int(c["card_id"]) for c in served_c1["cards"]})

        # Case 2: Total floor — a 5th Dull (card 5) would drop total from 60 to 59, so it waits in play.
        sync_s.add(
            RankingGrade(
                slate_id=BATCH_RODEO_IN_PLAY,
                surface="label_triage",
                grader="user:101",
                expert=True,
                position=5,
                item_key="rodeo:srv-5",
                grade="dull",
                graded_at=now + timedelta(minutes=5),
            )
        )
        sync_s.commit()
        served_c2 = await bank_mod.load_served_rodeo_cards(async_s, now_utc=now, limit=100)
        assert served_c2["count"] == 60
        assert 5 in {int(c["card_id"]) for c in served_c2["cards"]}

        # Even refresh_guess_rodeo_cards_bank keeps waiting card 5 active rather than dropping below 60.
        await bank_mod.refresh_guess_rodeo_cards_bank(
            async_s, now_utc=now + timedelta(minutes=6), client=None, max_per_topic=50, market_scan_limit=100
        )
        assert sync_s.get(GuessRodeoCard, 5).active is True

        # _load_grade_block_entries queries only owner ids (`access_level == "owner"`), never all users.
        users_queries: list[str] = []
        orig_execute = async_s.execute
        orig_scalars = async_s.scalars

        async def _spying_execute(statement, params=None):
            sql = str(statement)
            if "FROM users" in sql:
                users_queries.append(sql)
            return await orig_execute(statement, params)

        async def _spying_scalars(statement):
            sql = str(statement)
            if "FROM users" in sql:
                users_queries.append(sql)
            return await orig_scalars(statement)

        async_s.execute = _spying_execute  # type: ignore[method-assign]
        async_s.scalars = _spying_scalars  # type: ignore[method-assign]
        await bank_mod._load_grade_block_entries(async_s, [sync_s.get(GuessRodeoCard, 5)])
        assert users_queries
        assert all("access_level" in q and "firebase_uid" not in q for q in users_queries)


@pytest.mark.asyncio
async def test_rodeo_grade_floor_topic_limit_and_drops_below_floor(rodeo_in_play_env, monkeypatch):
    """Per-topic floor stops Dull/Fix at 10 (never 9) while Drops still act under the floor."""
    SessionLocal, now = rodeo_in_play_env
    topics = bank_mod.RODEO_TOPICS
    with SessionLocal() as sync_s:
        # Remove 5 Sports cards (17, 21, 25, 29, 33) and add 3 cards to the other topics so
        # bank has Sports=11, Screen and music=17, Space and tech=17, World and money=17 (62 total).
        for cid in (17, 21, 25, 29, 33):
            row = sync_s.get(GuessRodeoCard, cid)
            row.active = False
        for extra_idx, topic in enumerate(topics[1:], start=65):
            _seed_market_and_card(
                sync_s,
                card_id=extra_idx,
                market_id=7000 + extra_idx,
                outcome_id=9000 + extra_idx,
                prompt=f"Harbor Cup contender {extra_idx} wins the regional title",
                sub=f"Fictional bracket line for contender {extra_idx}.",
                topic=topic,
                source="machine",
                now=now,
                prob=0.45,
                volume_24h=900.0,
            )
        monkeypatch.setattr(
            bank_mod,
            "withheld_price_outcome_ids_for_markets",
            AsyncMock(return_value={7000 + i: set() for i in range(1, 68)}),
        )
        # Sports has 11 cards (1, 5, 9, 13, ...). Grade card 1 Dull -> leaves Sports=10, total=61 (acts).
        # Grade card 5 Fix -> would take Sports to 9 -> MUST wait and stay in play!
        sync_s.add_all(
            [
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=1,
                    item_key="rodeo:srv-1",
                    grade="dull",
                    graded_at=now + timedelta(minutes=1),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=5,
                    item_key="rodeo:srv-5",
                    grade="interesting",
                    graded_at=now + timedelta(minutes=2),
                ),
            ]
        )
        sync_s.commit()

        async_s = _AsyncSessionAdapter(sync_s)
        served_topic_floor = await bank_mod.load_served_rodeo_cards(async_s, now_utc=now, limit=100)
        assert served_topic_floor["by_topic"]["Sports"] == 10
        assert served_topic_floor["count"] == 61
        served_ids = {int(c["card_id"]) for c in served_topic_floor["cards"]}
        assert 1 not in served_ids
        assert 5 in served_ids

        # Refilling Sports with 1 new card lets waiting Fix card 5 act (leaving Sports=10, total=61).
        _seed_market_and_card(
            sync_s,
            card_id=68,
            market_id=7068,
            outcome_id=9068,
            prompt="Harbor Cup contender 68 wins the regional title",
            sub="Fictional bracket line for contender 68.",
            topic="Sports",
            source="machine",
            now=now,
            prob=0.45,
            volume_24h=900.0,
        )
        monkeypatch.setattr(
            bank_mod,
            "withheld_price_outcome_ids_for_markets",
            AsyncMock(return_value={7000 + i: set() for i in range(1, 69)}),
        )
        sync_s.commit()
        served_after_refill = await bank_mod.load_served_rodeo_cards(async_s, now_utc=now, limit=100)
        assert served_after_refill["by_topic"]["Sports"] == 10
        assert 5 not in {int(c["card_id"]) for c in served_after_refill["cards"]}
        assert 68 in {int(c["card_id"]) for c in served_after_refill["cards"]}

        # Case 3: Drops alone take Sports and total under the floor (Drops still act while Fix waits).
        sync_s.add_all(
            [
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=9,
                    item_key="rodeo:srv-9",
                    grade="neither",
                    graded_at=now + timedelta(minutes=3),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=13,
                    item_key="rodeo:srv-13",
                    grade="neither",
                    graded_at=now + timedelta(minutes=4),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=37,
                    item_key="rodeo:srv-37",
                    grade="neither",
                    graded_at=now + timedelta(minutes=5),
                ),
                RankingGrade(
                    slate_id=BATCH_RODEO_IN_PLAY,
                    surface="label_triage",
                    grader="user:101",
                    expert=True,
                    position=41,
                    item_key="rodeo:srv-41",
                    grade="neither",
                    graded_at=now + timedelta(minutes=6),
                ),
            ]
        )
        sync_s.commit()
        served_after_drops = await bank_mod.load_served_rodeo_cards(async_s, now_utc=now, limit=100)
        assert served_after_drops["by_topic"]["Sports"] == 8
        assert served_after_drops["count"] == 59
        after_drop_ids = {int(c["card_id"]) for c in served_after_drops["cards"]}
        assert {9, 13, 37, 41}.isdisjoint(after_drop_ids)
        # Because Sports is now 8 (< 10) and total is 59 (< 60), card 5 (Fix) and card 1 (Dull) wait in play!
        assert {1, 5} <= after_drop_ids
        assert "waiting_behind_floor" not in served_after_drops

        # Card 1 (Dull) and Card 5 (Fix) say they are waiting behind the 60/10 floor on their cards in the set.
        spec_waiting = await load_rodeo_in_play_spec(async_s, now_utc=now)
        by_key = {it["item_key"]: it for it in spec_waiting["real_items"]}
        status_1 = next(
            r["display_value"] for r in by_key["rodeo:srv-1"]["card"]["preview_rows"] if r["label"] == "Card status"
        )
        status_5 = next(
            r["display_value"] for r in by_key["rodeo:srv-5"]["card"]["preview_rows"] if r["label"] == "Card status"
        )
        status_2 = next(
            r["display_value"] for r in by_key["rodeo:srv-2"]["card"]["preview_rows"] if r["label"] == "Card status"
        )
        assert status_1 == "In play · your Dull is saved"
        assert status_5 == "In play · your Fix is saved"
        assert status_2 == "In play"
        assert (
            by_key["rodeo:srv-1"]["card"]["footer_note"]
            == "Card srv-1 (machine) · Rodeo keeps at least 60 cards in play and 10 in each topic, so this card stays until more are added."
        )
        assert by_key["rodeo:srv-2"]["card"]["footer_note"] == "Card srv-2 (machine)"

        # Route with include_completed=true surfaces that waiting status to the owner too.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.get(
                f"/api/admin/ranking/label/batch/{BATCH_RODEO_IN_PLAY}",
                params={"include_completed": "true"},
                headers={"Authorization": "Bearer tok-owner"},
            )
        assert resp.status_code == 200
        route_items = {it["item_key"]: it for it in resp.json()["items"]}
        route_status_1 = next(
            r["display_value"] for r in route_items["rodeo:srv-1"]["card"]["preview_rows"] if r["label"] == "Card status"
        )
        assert route_status_1 == "In play · your Dull is saved"

        # With include_grade_retired=True, waiting cards keep saved text while retired cards read Out of play.
        spec_all = await load_rodeo_in_play_spec(async_s, now_utc=now, include_grade_retired=True)
        all_by_key = {it["item_key"]: it for it in spec_all["real_items"]}
        all_status_1 = next(
            r["display_value"] for r in all_by_key["rodeo:srv-1"]["card"]["preview_rows"] if r["label"] == "Card status"
        )
        all_status_9 = next(
            r["display_value"] for r in all_by_key["rodeo:srv-9"]["card"]["preview_rows"] if r["label"] == "Card status"
        )
        assert all_status_1 == "In play · your Dull is saved"
        assert all_status_9 == "Out of play · you chose Drop"


def test_rodeo_in_play_status_and_footer_copy_avoid_jargon():
    """Pin all three Card status strings, waiting footer, and choice wording (#15897)."""
    from app.utils.guess_rodeo_bank import RODEO_MIN_LIVE_CARDS, RODEO_MIN_PER_TOPIC
    from app.utils.rodeo_in_play_label_batch import (
        RODEO_IN_PLAY_CHOICES,
        RODEO_IN_PLAY_INSTRUCTIONS,
        RODEO_IN_PLAY_INTRO,
        RODEO_IN_PLAY_USED_FOR,
        _item_from_served_rodeo_card,
    )

    sample = {
        "card_id": 42,
        "id": "srv-42",
        "version": 2,
        "source": "machine",
        "topic": "Sports",
        "prompt": "Will Harbor City win more than 9 games?",
        "sub": "Regular season total.",
        "answer": 55,
    }
    in_play = _item_from_served_rodeo_card(sample)
    waiting_dull = _item_from_served_rodeo_card(sample, waiting_reason="dull")
    waiting_fix = _item_from_served_rodeo_card(sample, waiting_reason="fix")
    retired_dull = _item_from_served_rodeo_card(sample, retired_reason="dull")
    retired_fix = _item_from_served_rodeo_card(sample, retired_reason="fix")
    retired_drop = _item_from_served_rodeo_card(sample, retired_reason="drop")

    def _status(it):
        return next(r["display_value"] for r in it["card"]["preview_rows"] if r["label"] == "Card status")

    assert _status(in_play) == "In play"
    assert _status(waiting_dull) == "In play · your Dull is saved"
    assert _status(waiting_fix) == "In play · your Fix is saved"
    assert _status(retired_dull) == "Out of play · you chose Dull"
    assert _status(retired_fix) == "Out of play · you chose Fix"
    assert _status(retired_drop) == "Out of play · you chose Drop"

    expected_footer_sentence = (
        f"Rodeo keeps at least {RODEO_MIN_LIVE_CARDS} cards in play "
        f"and {RODEO_MIN_PER_TOPIC} in each topic, so this card stays until more are added."
    )
    assert in_play["card"]["footer_note"] == "Card srv-42 v2 (machine)"
    assert retired_drop["card"]["footer_note"] == "Card srv-42 v2 (machine)"
    assert waiting_dull["card"]["footer_note"] == f"Card srv-42 v2 (machine) · {expected_footer_sentence}"
    assert waiting_fix["card"]["footer_note"] == f"Card srv-42 v2 (machine) · {expected_footer_sentence}"

    # Neither internal jargon ("floor", "60/10") nor raw version tokens sneak back into status/copy.
    assert "floor" not in RODEO_IN_PLAY_USED_FOR.lower()
    assert "floor" not in RODEO_IN_PLAY_INTRO.lower()
    for line in RODEO_IN_PLAY_INSTRUCTIONS:
        assert "floor" not in line.lower()
    for ch in RODEO_IN_PLAY_CHOICES:
        assert "floor" not in ch["hint"].lower()
    for it in (in_play, waiting_dull, waiting_fix, retired_dull, retired_fix, retired_drop):
        s_low = _status(it).lower()
        assert "floor" not in s_low and "60/10" not in s_low and "machine" not in s_low and "v2" not in s_low
        assert "floor" not in (it["card"]["footer_note"] or "").lower()
        assert "60/10" not in (it["card"]["footer_note"] or "")

    assert "takes it out of play once Rodeo has enough cards without it" in RODEO_IN_PLAY_USED_FOR or "take a card out of play once Rodeo has enough cards without it" in RODEO_IN_PLAY_USED_FOR
    fix_choice = next(c for c in RODEO_IN_PLAY_CHOICES if c["value"] == "fix")
    dull_choice = next(c for c in RODEO_IN_PLAY_CHOICES if c["value"] == "dull")
    assert "takes it out of play once Rodeo has enough cards without it" in fix_choice["hint"]
    assert "takes it out of play once Rodeo has enough cards without it" in dull_choice["hint"]
