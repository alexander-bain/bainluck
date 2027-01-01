"""Guard tests for 832: owner's Great grade in 'Fun or not' skips volume_rank and queues write-up."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element, compiler, **kw):
    return "JSON"

from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
    RankingGrade,
    Sport,
)
from app.utils.fun_flag import load_fun_flagged_market_ids
from app.utils.guess_daily_writer import load_candidate_markets_for_writer
from app.utils.guess_rodeo_bank import scan_rodeo_open_markets
from app.utils.guess_why_not_card import diagnose_market_why_not_card


class _SyncAsAsyncSession:
    """Minimal AsyncSession adapter over in-memory SQLite for real SQL guard tests."""

    def __init__(self, sync_session):
        self._s = sync_session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        return self._s.scalars(stmt, *args, **kwargs)

    def get_bind(self):
        return self._s.get_bind()


@pytest.mark.asyncio
async def test_fun_flag_loads_latest_owner_great_grade_and_skips_rodeo_daily_volume_cuts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A low-volume market graded Great in 'Fun or not' skips volume_rank in Daily, Rodeo, and why-not-card."""
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[
            Sport.__table__,
            Event.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            GuessDailyEdition.__table__,
            GuessRodeoCard.__table__,
            RankingGrade.__table__,
        ],
    )
    Session = sessionmaker(bind=engine, future=True)
    now = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        # 2 high-volume sports markets + 1 low-volume Great-flagged market (id=3) + 1 low-volume unflagged (id=4)
        for idx, (ext, vol, tier) in enumerate(
            [
                ("SYNTH-HIGH-1", 50000.0, 1),
                ("SYNTH-HIGH-2", 40000.0, 1),
                ("SYNTH-FUN-LOW", 10.0, 5),
                ("SYNTH-PLAIN-LOW", 5.0, 5),
            ],
            start=1,
        ):
            m = FuturesMarket(
                id=idx,
                source="kalshi",
                external_id=ext,
                name=f"Synthetic Market {ext}",
                category="entertainment",
                llm_sport_category="entertainment",
                market_tier=tier,
                status="open",
                volume_24h=vol,
                resolution_date=now + timedelta(days=30),
                market_metadata={
                    "discover_llm": {
                        "schema_version": 1,
                        "topic": "Sports",
                        "audience_scope": "broad",
                        "breadth": 5,
                        "junk_flags": [],
                        "summary": "Synthetic summary.",
                    }
                },
            )
            s.add(m)
            s.add(
                FuturesOutcome(
                    market_id=idx,
                    external_id=f"{ext}-yes",
                    name="Yes",
                    current_probability=0.55,
                    opening_probability=0.50,
                    last_updated=now,
                )
            )
            s.add(
                FuturesOutcome(
                    market_id=idx,
                    external_id=f"{ext}-no",
                    name="No",
                    current_probability=0.45,
                    opening_probability=0.50,
                    last_updated=now,
                )
            )

        # Owner grades SYNTH-FUN-LOW as Great, and SYNTH-PLAIN-LOW as Great then Dull (latest wins -> not flagged)
        s.add(
            RankingGrade(
                id=1,
                slate_id="label-fun-or-not-v1",
                surface="label_triage",
                grader="owner:alex",
                expert=True,
                position=1,
                item_key="fun:kalshi:SYNTH-FUN-LOW",
                grade="great",
                graded_at=now - timedelta(minutes=10),
            )
        )
        s.add(
            RankingGrade(
                id=2,
                slate_id="label-fun-or-not-v1",
                surface="label_triage",
                grader="owner:alex",
                expert=True,
                position=2,
                item_key="fun:kalshi:SYNTH-PLAIN-LOW",
                grade="great",
                graded_at=now - timedelta(minutes=10),
            )
        )
        s.add(
            RankingGrade(
                id=3,
                slate_id="label-fun-or-not-v1",
                surface="label_triage",
                grader="owner:alex",
                expert=True,
                position=2,
                item_key="fun:kalshi:SYNTH-PLAIN-LOW",
                grade="dull",
                graded_at=now - timedelta(minutes=5),
            )
        )
        s.commit()

        adb: AsyncSession = _SyncAsAsyncSession(s)  # type: ignore[assignment]

        # 1. load_fun_flagged_market_ids returns only {3}
        flagged = await load_fun_flagged_market_ids(adb)
        assert flagged == {3}

        # 2. scan_rodeo_open_markets with market_scan_limit=2 still includes id=3 (and excludes id=4)
        rodeo_markets = await scan_rodeo_open_markets(adb, market_scan_limit=2)
        rodeo_ids = [int(m.id) for m in rodeo_markets]
        assert 3 in rodeo_ids
        assert 4 not in rodeo_ids

        # 3. load_candidate_markets_for_writer with per_kind_limit=2 still pulls id=3 (and excludes id=4)
        from app.utils import guess_daily as guess_daily_mod

        async def _fake_site_details(_db, ids, **_kw):
            return {
                int(mid): {
                    "id": int(mid),
                    "name": f"Synthetic Market {mid}",
                    "source": "kalshi",
                    "status": "open",
                    "resolution_date": (now + timedelta(days=30)).isoformat(),
                    "outcomes": [
                        {"id": int(mid) * 10 + 1, "name": "Yes", "probability": 0.55, "rendered_percent": 55, "last_updated": now.isoformat()},
                        {"id": int(mid) * 10 + 2, "name": "No", "probability": 0.45, "rendered_percent": 45, "last_updated": now.isoformat()},
                    ],
                }
                for mid in ids
            }

        monkeypatch.setattr(guess_daily_mod, "load_site_market_details", _fake_site_details)
        pool, _ = await load_candidate_markets_for_writer(
            adb,
            reference_time=now,
            per_kind_limit=2,
            limit=10,
        )
        pool_ids = {int(item["id"]) for item in pool}
        assert 3 in pool_ids
        assert 4 not in pool_ids

        # 3b. Even when in-cut rows completely fill `limit=2` (simulating DAILY_WRITER_POOL_LIMIT), id=3 still comes through.
        full_pool, _ = await load_candidate_markets_for_writer(
            adb,
            reference_time=now,
            per_kind_limit=2,
            limit=2,
        )
        assert 3 in {int(item["id"]) for item in full_pool}

        # 4. why-not-card reports skipped_cut_fun_flag for id=3 and below_volume_cut for id=4
        diag_fun = await diagnose_market_why_not_card(
            adb,
            3,
            now_utc=now,
            daily_per_kind_limit=2,
            rodeo_scan_limit=2,
        )
        assert diag_fun["daily"]["steps"]["volume_rank"]["status"] == "passed"
        assert diag_fun["daily"]["steps"]["volume_rank"]["reason"] == "skipped_cut_fun_flag"
        assert diag_fun["rodeo"]["steps"]["volume_rank"]["status"] == "passed"
        assert diag_fun["rodeo"]["steps"]["volume_rank"]["reason"] == "skipped_cut_fun_flag"

        diag_plain = await diagnose_market_why_not_card(
            adb,
            4,
            now_utc=now,
            daily_per_kind_limit=2,
            rodeo_scan_limit=2,
        )
        assert diag_plain["daily"]["steps"]["volume_rank"]["status"] == "dropped"
        assert diag_plain["daily"]["steps"]["volume_rank"]["reason"] == "below_volume_cut"
        assert diag_plain["rodeo"]["steps"]["volume_rank"]["status"] == "dropped"
        assert diag_plain["rodeo"]["steps"]["volume_rank"]["reason"] == "below_volume_cut"


@pytest.mark.asyncio
async def test_fun_flagged_low_volume_market_enters_enrich_backlog_ahead_of_405_bigger_markets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reviewer ask (#16013): a Great-flagged market (vol 10) behind >400 bigger markets is in the next enrich batch."""
    from contextlib import asynccontextmanager

    from app.services import llm
    from app.tasks import enrich_markets

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[
            Sport.__table__,
            Event.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            RankingGrade.__table__,
        ],
    )
    Session = sessionmaker(bind=engine, future=True)
    now = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        for idx in range(1, 406):
            s.add(
                FuturesMarket(
                    id=idx,
                    source="kalshi",
                    external_id=f"SYNTH-BIG-{idx}",
                    name=f"Synthetic Big Market {idx}",
                    category="sports",
                    llm_sport_category="basketball",
                    market_tier=1,
                    status="open",
                    volume_24h=10000.0 + idx,
                    resolution_date=now + timedelta(days=30),
                )
            )
        s.add(
            FuturesMarket(
                id=999,
                source="kalshi",
                external_id="SYNTH-FUN-TINY",
                name="Synthetic Tiny Fun Market",
                category="other",
                llm_sport_category="other",
                market_tier=5,
                status="open",
                volume_24h=10.0,
                resolution_date=now + timedelta(days=30),
            )
        )
        s.add(
            RankingGrade(
                id=1,
                slate_id="label-fun-or-not-v1",
                surface="label_triage",
                grader="owner:alex",
                expert=True,
                position=1,
                item_key="fun:kalshi:SYNTH-FUN-TINY",
                grade="great",
                graded_at=now - timedelta(minutes=5),
            )
        )
        s.commit()

        class _CompatSession(_SyncAsAsyncSession):
            async def commit(self):
                self._s.commit()

            async def rollback(self):
                self._s.rollback()

        @asynccontextmanager
        async def _fake_session_ctx():
            yield _CompatSession(s)

        async def _fake_score_futures(*_a, **_kw):
            return []

        seen_market_names: list[str] = []
        # The notes are merged in Postgres' own jsonb (#11727); this test is about which
        # market is asked first, and SQLite cannot run that merge.
        monkeypatch.setattr(
            enrich_markets, "_metadata_with", lambda owned, without=None: owned
        )

        def _fake_chat(_kind, _client, **kwargs):
            seen_market_names.append(kwargs["messages"][0]["content"])
            return SimpleNamespace(
                model="gpt-test",
                response=SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content=json.dumps(
                                    {
                                        "topic": "other",
                                        "subtopic": "novelty",
                                        "entities": ["Synthetic"],
                                        "archetype": "event_tied",
                                        "audience_scope": "broad",
                                        "salience_score": 4,
                                        "junk_flags": [],
                                        "comparison_axes": ["novelty"],
                                        "why_interesting": "Synthetic fun.",
                                    }
                                )
                            )
                        )
                    ],
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                ),
            )

        monkeypatch.setattr(llm, "_get_client", lambda: object())
        monkeypatch.setattr(enrich_markets, "get_task_session", _fake_session_ctx)
        monkeypatch.setattr("app.routes.feed._score_futures", _fake_score_futures)
        monkeypatch.setattr(enrich_markets, "complete_chat_detailed", _fake_chat)

        stats = await enrich_markets.enrich_discover_llm_metadata(limit=1)
        assert stats["generated"] == 1
        assert any("Synthetic Tiny Fun Market" in msg for msg in seen_market_names)


@pytest.mark.asyncio
async def test_call399_rodeo_scan_puts_fun_flagged_ahead_of_unflagged(monkeypatch):
    """Call 399: in Rodeo, fun-flagged markets go ahead of unflagged markets regardless of volume."""
    from datetime import datetime, timezone
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.models import Base, FuturesMarket, FuturesOutcome, GuessRodeoCard, RankingGrade, Sport
    from app.utils import guess_rodeo_bank

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[Sport.__table__, FuturesMarket.__table__, FuturesOutcome.__table__, RankingGrade.__table__],
    )
    Session = sessionmaker(bind=engine)
    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        s.add_all(
            [
                FuturesMarket(
                    id=101,
                    source="kalshi",
                    external_id="KX-BIG",
                    name="Big Volume Unflagged",
                    status="open",
                    volume_24h=900000.0,
                    llm_sport_category="sports",
                ),
                FuturesMarket(
                    id=102,
                    source="kalshi",
                    external_id="KX-IN-CUT-FUN",
                    name="In-Cut Flagged",
                    status="open",
                    volume_24h=100000.0,
                    llm_sport_category="sports",
                ),
                FuturesMarket(
                    id=103,
                    source="kalshi",
                    external_id="KX-OUT-CUT-FUN",
                    name="Out-of-Cut Flagged",
                    status="open",
                    volume_24h=10.0,
                    llm_sport_category="sports",
                ),
                RankingGrade(
                    id=1,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner",
                    expert=True,
                    position=1,
                    item_key="fun:kalshi:KX-IN-CUT-FUN",
                    grade="great",
                    graded_at=now,
                ),
                RankingGrade(
                    id=2,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner",
                    expert=True,
                    position=2,
                    item_key="fun:kalshi:KX-OUT-CUT-FUN",
                    grade="great",
                    graded_at=now,
                ),
            ]
        )
        s.commit()

        class _AsyncSessionShim:
            async def scalars(self, stmt):
                return s.scalars(stmt)

            async def execute(self, stmt):
                return s.execute(stmt)

        scanned = await guess_rodeo_bank.scan_rodeo_open_markets(
            _AsyncSessionShim(),
            market_scan_limit=2,
        )
        scanned_ids = [int(m.id) for m in scanned]
        assert scanned_ids == [102, 103, 101]


@pytest.fixture(params=[False, True], ids=["volume", "default-on"])
def daily_taste_enabled(monkeypatch, request):
    if request.param:
        monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
    else:
        monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "0")
    return request.param


def _sports_salience(name, *, flagged):
    from app.utils.guess_daily_writer import score_daily_candidate_salience

    return score_daily_candidate_salience(
        name, [{"outcome_name": "Yes", "pct": 45}], topic="Sports", is_fun_flagged=flagged,
    )


@pytest.mark.asyncio
async def test_call399_daily_pool_puts_fun_ahead_and_caps_1_per_topic_3_total(monkeypatch, daily_taste_enabled):
    """Call 399: in Daily, fun-flagged markets lead their topic's slots, capped at 1 per topic and 3 total."""
    from datetime import date, datetime, timedelta, timezone
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.models import Base, FuturesMarket, FuturesOutcome, GuessRodeoCard, RankingGrade, Sport
    from app.utils import guess_daily, guess_daily_writer

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[Sport.__table__, FuturesMarket.__table__, FuturesOutcome.__table__, RankingGrade.__table__],
    )
    Session = sessionmaker(bind=engine)
    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    res_dt = now + timedelta(days=30)

    # Five flags across four source categories map to three Daily topics.
    markets_spec = [
        (201, "KX-UNFLAGGED-SPORTS", "Big Sports Unflagged", "sports", 900000.0, False),
        (202, "KX-FUN-SPORTS-1", "Fun Sports One", "sports", 500.0, True),
        (203, "KX-FUN-SPORTS-2", "Fun Sports Two", "sports", 400.0, True),
        (204, "KX-FUN-TECH-1", "Fun Tech One", "tech", 500.0, True),
        (205, "KX-FUN-CULTURE-1", "Fun Culture One", "entertainment", 500.0, True),
        (206, "KX-FUN-MONEY-1", "Fun Money One", "economics", 500.0, True),
    ]

    with Session() as s:
        for mid, ext, name, cat, vol, is_fun in markets_spec:
            s.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=ext,
                    name=name,
                    status="open",
                    volume_24h=vol,
                    llm_sport_category=cat,
                    category=cat,
                    market_type="binary",
                    resolution_date=res_dt,
                )
            )
            s.add(
                FuturesOutcome(
                    market_id=mid,
                    external_id=f"{ext}-yes",
                    name="Yes",
                    current_probability=0.45,
                    last_updated=now,
                )
            )
            if is_fun:
                s.add(
                    RankingGrade(
                        id=mid,
                        slate_id="label-fun-or-not-v1",
                        surface="label_triage",
                        grader="owner",
                        expert=True,
                        position=mid,
                        item_key=f"fun:kalshi:{ext}",
                        grade="great",
                        graded_at=now,
                    )
                )
        s.commit()

        class _AsyncSessionShim:
            def get_bind(self):
                return engine

            async def execute(self, stmt):
                return s.execute(stmt)

        loaded_detail_ids: list[int] = []

        async def _fake_details(db, mids, **_kw):
            loaded_detail_ids.extend(int(m) for m in mids)
            return {
                int(mid): {
                    "id": int(mid),
                    "name": f"Market {mid}",
                    "status": "open",
                    "outcomes": [{"id": mid * 10, "name": "Yes", "current_probability": 0.45}],
                }
                for mid in mids
            }

        monkeypatch.setattr(guess_daily, "load_site_market_details", _fake_details)
        monkeypatch.setattr(
            guess_daily_writer,
            "filter_candidate_pool_for_day",
            lambda cands, **_kw: list(cands),
        )

        cands, _details = await guess_daily_writer.load_candidate_markets_for_writer(
            _AsyncSessionShim(),
            reference_time=now,
            target_day=date(2024, 6, 11),
        )
        fun_ids = {mid for mid, *_, flagged in markets_spec if flagged}
        selected = [c for c in cands if int(c["id"]) in fun_ids]
        assert len(selected) == 3
        assert len({c["t"] for c in selected}) == 3
        sports = [int(c["id"]) for c in cands if c["t"] == "Sports"]
        expected = 202  # Volume breaks the tie when taste is disabled.
        if daily_taste_enabled:
            expected = max((202, 203), key=lambda mid: _sports_salience(s.get(FuturesMarket, mid).name, flagged=True))
        assert sports == [expected, 201]


@pytest.mark.asyncio
async def test_call399_why_not_card_matches_writer_pool_on_kind_interleave_and_stale_price(monkeypatch):
    from datetime import date, timedelta
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models.models import (
        Base,
        FuturesMarket,
        FuturesOutcome,
        GuessDailyEdition,
        GuessRodeoCard,
        RankingGrade,
    )
    from app.utils import guess_daily, guess_daily_writer, guess_why_not_card

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    res_dt = datetime(2024, 6, 20, 12, 0, tzinfo=timezone.utc)
    stale_dt = now - timedelta(hours=72)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            GuessDailyEdition.__table__,
            GuessRodeoCard.__table__,
            RankingGrade.__table__,
        ],
    )
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as s:
        # Case 1: Two flagged Sports markets of different kinds:
        #   601 (golf, vol 50,000) vs 602 (basketball, vol 1,000).
        #   Because kinds interleave alphabetically (basketball < golf), the writer keeps 602 and drops 601.
        # Case 2: Two flagged basketball markets where higher-volume 701 has a stale (>48h) price,
        #   so writer drops 701 for stale price and keeps 702.
        # Case 3: Two flagged basketball markets where higher-volume 801 was played in a past Daily,
        #   so writer skips 801 via played_fps and keeps 802.
        rows = [
            (601, "KX-GOLF-601", "Golfer wins the tournament", "golf", 50000.0, now),
            (602, "KX-BASK-602", "Basketball team wins the finals", "basketball", 1000.0, now),
            (701, "KX-BASK-701", "Stale basketball team wins series", "basketball", 90000.0, stale_dt),
            (702, "KX-BASK-702", "Fresh basketball team wins series", "basketball", 500.0, now),
            (801, "KX-BASK-801", "Played basketball team wins series", "basketball", 60000.0, now),
            (802, "KX-BASK-802", "Unplayed basketball team wins series", "basketball", 400.0, now),
        ]
        for mid, ext, name, cat, vol, price_dt in rows:
            s.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=ext,
                    name=name,
                    status="open",
                    volume_24h=vol,
                    llm_sport_category=cat,
                    category=cat,
                    market_type="binary",
                    resolution_date=res_dt,
                )
            )
            s.add(
                FuturesOutcome(
                    market_id=mid,
                    external_id=f"{ext}-yes",
                    name="Yes",
                    current_probability=0.45,
                    last_updated=price_dt,
                )
            )
            s.add(
                RankingGrade(
                    id=mid,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner",
                    expert=True,
                    position=mid,
                    item_key=f"fun:kalshi:{ext}",
                    grade="great",
                    graded_at=now,
                )
            )
        s.add(
            GuessDailyEdition(
                day_pt=date(2024, 6, 9),
                edition_code="ED0609",
                frozen_at=now - timedelta(days=1),
                pack_json={
                    "cards": [
                        {
                            "id": "card_801",
                            "source": {"market_id": 801, "outcome_name": "Yes"},
                        }
                    ]
                },
                source_snapshot=[],
            )
        )
        s.commit()

        class _AsyncSessionShim:
            def get_bind(self):
                return engine

            async def execute(self, stmt):
                return s.execute(stmt)

            async def scalars(self, stmt):
                return s.scalars(stmt)

        loaded_detail_ids: list[int] = []

        async def _fake_details(db, mids, **_kw):
            loaded_detail_ids.extend(int(m) for m in mids)
            return {
                int(mid): {
                    "id": int(mid),
                    "name": f"Market {mid}",
                    "status": "open",
                    "outcomes": [{"id": mid * 10, "name": "Yes", "current_probability": 0.45}],
                }
                for mid in mids
            }

        monkeypatch.setattr(guess_daily, "load_site_market_details", _fake_details)
        monkeypatch.setattr(
            guess_daily_writer,
            "filter_candidate_pool_for_day",
            lambda cands, **_kw: list(cands),
        )

        # Case 1: 601 & 602 only
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([701, 702, 801, 802])).update({"status": "closed"})
        s.commit()
        cands1, _ = await guess_daily_writer.load_candidate_markets_for_writer(
            _AsyncSessionShim(), reference_time=now, target_day=date(2024, 6, 11)
        )
        kept1 = {int(c["id"]) for c in cands1}
        assert kept1 == {602}
        r601 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 601, now_utc=now)
        r602 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 602, now_utc=now)
        assert r601["daily"]["steps"]["volume_rank"]["status"] == "dropped"
        assert r601["daily"]["steps"]["volume_rank"]["reason"] == "fun_flag_per_topic_cap"
        assert r601["daily"]["steps"]["already_a_card"]["status"] == "not_reached"
        assert r602["daily"]["steps"]["volume_rank"]["status"] == "passed"
        assert r602["daily"]["steps"]["already_a_card"]["status"] == "passed"

        # Case 2: 701 (stale) & 702 (fresh) only
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([601, 602])).update({"status": "closed"})
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([701, 702])).update({"status": "open"})
        s.commit()
        cands2, _ = await guess_daily_writer.load_candidate_markets_for_writer(
            _AsyncSessionShim(), reference_time=now, target_day=date(2024, 6, 11)
        )
        kept2 = {int(c["id"]) for c in cands2}
        assert kept2 == {702}
        r701 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 701, now_utc=now)
        r702 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 702, now_utc=now)
        assert r701["daily"]["steps"]["band_and_horizon"]["status"] == "dropped"
        assert r701["daily"]["steps"]["band_and_horizon"]["reason"] == "no_fresh_bounded_outcomes"
        assert r702["daily"]["steps"]["volume_rank"]["status"] == "passed"
        assert r702["daily"]["steps"]["already_a_card"]["status"] == "passed"

        # Case 3: 801 (played in past Daily) & 802 (unplayed) only
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([701, 702])).update({"status": "closed"})
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([801, 802])).update({"status": "open"})
        s.commit()
        played_fps = await guess_daily_writer.collect_all_played_fingerprints(
            _AsyncSessionShim(), date(2024, 6, 11)
        )
        cands3, _ = await guess_daily_writer.load_candidate_markets_for_writer(
            _AsyncSessionShim(),
            reference_time=now,
            target_day=date(2024, 6, 11),
            played_fps=played_fps,
        )
        kept3 = {int(c["id"]) for c in cands3}
        assert kept3 == {802}
        r801 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 801, now_utc=now)
        r802 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 802, now_utc=now)
        assert r801["daily"]["steps"]["already_a_card"]["status"] == "dropped"
        assert r801["daily"]["steps"]["already_a_card"]["reason"] == "played_in_past_daily"
        assert r802["daily"]["steps"]["volume_rank"]["status"] == "passed"
        assert r802["daily"]["steps"]["already_a_card"]["status"] == "passed"

        # Case 4: Unflagged open market 901 is NOT loaded when why-not-card evaluates fun cap
        s.add(
            FuturesMarket(
                id=901,
                source="kalshi",
                external_id="KX-BASK-901",
                name="Unflagged basketball market",
                status="open",
                volume_24h=99999.0,
                llm_sport_category="basketball",
                category="basketball",
                market_type="binary",
                resolution_date=res_dt,
            )
        )
        s.add(
            FuturesOutcome(
                market_id=901,
                external_id="KX-BASK-901-yes",
                name="Yes",
                current_probability=0.45,
                last_updated=now,
            )
        )
        s.commit()
        loaded_detail_ids.clear()
        r802_scoped = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 802, now_utc=now)
        assert r802_scoped["daily"]["steps"]["volume_rank"]["status"] == "passed"
        assert 901 not in loaded_detail_ids


@pytest.mark.asyncio
async def test_call399_why_not_card_matches_writer_pool_on_late_and_limit_cutoffs(monkeypatch, daily_taste_enabled):
    from datetime import date, timedelta
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models.models import (
        Base,
        FuturesMarket,
        FuturesOutcome,
        GuessDailyEdition,
        GuessRodeoCard,
        RankingGrade,
    )
    from app.utils import guess_daily, guess_daily_writer, guess_why_not_card

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    res_dt = datetime(2024, 6, 20, 12, 0, tzinfo=timezone.utc)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            GuessDailyEdition.__table__,
            GuessRodeoCard.__table__,
            RankingGrade.__table__,
        ],
    )
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as s:
        # 41 unflagged basketball markets (ids 1001..1041, volumes 40,000..39,960)
        for idx in range(41):
            mid = 1001 + idx
            s.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"KX-BASK-{mid}",
                    name=f"Unflagged basketball team {mid}",
                    status="open",
                    volume_24h=40000.0 - idx,
                    llm_sport_category="basketball",
                    category="basketball",
                    market_type="binary",
                    resolution_date=res_dt,
                )
            )
            s.add(
                FuturesOutcome(
                    market_id=mid,
                    external_id=f"KX-BASK-{mid}-yes",
                    name="Yes",
                    current_probability=0.45,
                    last_updated=now,
                )
            )

        flagged_specs = [
            (901, "KX-BASK-901", "Top volume flagged basketball", "basketball", 90000.0),
            (960, "KX-BASK-960", "Late flagged basketball 960", "basketball", 100.0),
            (970, "KX-BASK-970", "Late flagged basketball 970", "basketball", 50.0),
            (971, "KX-BASK-971", "Late flagged basketball 971", "basketball", 200.0),
        ]
        for mid, ext, name, cat, vol in flagged_specs:
            s.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=ext,
                    name=name,
                    status="open",
                    volume_24h=vol,
                    llm_sport_category=cat,
                    category=cat,
                    market_type="binary",
                    resolution_date=res_dt,
                )
            )
            s.add(
                FuturesOutcome(
                    market_id=mid,
                    external_id=f"{ext}-yes",
                    name="Yes",
                    current_probability=0.45,
                    last_updated=now,
                )
            )
            s.add(
                RankingGrade(
                    id=mid,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner",
                    expert=True,
                    position=mid,
                    item_key=f"fun:kalshi:{ext}",
                    grade="great",
                    graded_at=now,
                )
            )
        s.commit()

        class _AsyncSessionShim:
            def get_bind(self):
                return engine

            async def execute(self, stmt):
                return s.execute(stmt)

            async def scalars(self, stmt):
                return s.scalars(stmt)

        loaded_detail_ids: list[int] = []

        async def _fake_details(db, mids, **_kw):
            loaded_detail_ids.extend(int(m) for m in mids)
            return {
                int(mid): {
                    "id": int(mid),
                    "name": f"Market {mid}",
                    "status": "open",
                    "outcomes": [{"id": mid * 10, "name": "Yes", "current_probability": 0.45}],
                }
                for mid in mids
            }

        monkeypatch.setattr(guess_daily, "load_site_market_details", _fake_details)
        monkeypatch.setattr(
            guess_daily_writer,
            "filter_candidate_pool_for_day",
            lambda cands, **_kw: list(cands),
        )

        # The diagnostic uses the real writer, including its played-history
        # check. Keep that history empty for this synthetic catalog.
        monkeypatch.setattr(guess_daily_writer, "load_daily_schedule", lambda: {"days": {}})

        async def check_pair(late, other, *, kind_cut=40, pool_cut=1500):
            # A rescued flag comes first on a tie. Taste may override that
            # order, but the diagnostic must agree on both sides of the cap.
            pool, _ = await guess_daily_writer.load_candidate_markets_for_writer(
                _AsyncSessionShim(), reference_time=now, target_day=date(2024, 6, 11),
                per_kind_limit=kind_cut, limit=pool_cut,
            )
            ids = [int(c["id"]) for c in pool]
            winner = late
            if daily_taste_enabled:
                winner = max(
                    (late, other),
                    key=lambda mid: _sports_salience(s.get(FuturesMarket, mid).name, flagged=True),
                )
            assert [mid for mid in ids if mid in (late, other)] == [winner]
            assert ids[0] == winner
            loaded_detail_ids.clear()
            ranks = {}
            for mid in (late, other):
                result = await guess_why_not_card.diagnose_market_why_not_card(
                    _AsyncSessionShim(), mid, now_utc=now,
                    daily_per_kind_limit=kind_cut, daily_pool_limit=pool_cut,
                )
                steps = result["daily"]["steps"]
                assert result["daily"]["eligible"] == (mid in ids)
                rank = steps["volume_rank"]
                ranks[mid] = rank
                if mid == winner:
                    assert rank["status"] == "passed"
                    assert steps["already_a_card"]["status"] == "passed"
                    bypass = mid == late or rank["place"] > kind_cut
                    assert rank.get("reason") == ("skipped_cut_fun_flag" if bypass else None)
                else:
                    assert rank["status"] == "dropped"
                    assert rank["reason"] == "fun_flag_per_topic_cap"
                    assert steps["already_a_card"]["status"] == "not_reached"
            assert set(loaded_detail_ids) == {late, other}
            return ids, ranks

        # 901 is first by volume. Flagged 960 at place 43 bypasses the kind cut.
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([970, 971])).update({"status": "closed"})
        s.commit()
        ids, ranks = await check_pair(960, 901)
        assert (ranks[901]["place"], ranks[960]["place"]) == (1, 43)
        unflagged = list(range(1001, 1040))
        if daily_taste_enabled:
            unflagged.sort(
                key=lambda mid: _sports_salience(f"Unflagged basketball team {mid}", flagged=False),
                reverse=True,
            )
        assert ids[1:] == unflagged
        # Taste orders admitted rows without moving the per-kind volume cut.
        for mid, place in ((1039, 40), (1040, 41)):
            result = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), mid, now_utc=now)
            assert result["daily"]["eligible"] == (mid in ids)
            rank = result["daily"]["steps"]["volume_rank"]
            assert (rank["place"], rank["cut"]) == (place, 40)
            assert rank.get("reason") == (None if mid in ids else "below_volume_cut")

        # When both flags miss the cut, a tie favors the lower ID.
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([901, 960])).update({"status": "closed"})
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([970, 971])).update({"status": "open"})
        s.commit()
        _, ranks = await check_pair(970, 971)
        assert (ranks[970]["place"], ranks[971]["place"]) == (43, 42)

        # Force a score tie in both modes. Only the global limit displaces
        # 970. Replaying the default limit would incorrectly keep 971.
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([970, 971])).update({"name": "Tied basketball flag"})
        s.commit()
        _, ranks = await check_pair(970, 971, kind_cut=43, pool_cut=42)
        assert ranks[970]["global_place"] == 43
        assert ranks[970]["global_cut"] == 42

        # Case 7: 1,500-row limit cutoff: 40 kinds x 39 unflagged rows (1,560 total, all _rn <= 39).
        # Flagged 901 is updated to golf at _rn=1 (within 1,500); flagged 980 is in golf at _rn=40 (<= 40, but past 1,500).
        s.query(FuturesMarket).filter(FuturesMarket.id.in_([970, 971])).update({"status": "closed"})
        s.query(FuturesMarket).filter(FuturesMarket.id == 901).update(
            {"status": "open", "llm_sport_category": "golf", "category": "golf"}
        )
        next_mid = 2000
        for kind_idx in range(40):
            kind_name = f"zz_sport_{kind_idx:02d}"
            for row_idx in range(39):
                next_mid += 1
                s.add(
                    FuturesMarket(
                        id=next_mid,
                        source="kalshi",
                        external_id=f"KX-ZZ-{next_mid}",
                        name=f"Filler sports {next_mid}",
                        status="open",
                        volume_24h=30000.0 - row_idx,
                        llm_sport_category=kind_name,
                        category=kind_name,
                        market_type="binary",
                        resolution_date=res_dt,
                    )
                )
        s.add(
            FuturesMarket(
                id=980,
                source="kalshi",
                external_id="KX-GOLF-980",
                name="Golf flagged past 1500 limit",
                status="open",
                volume_24h=100.0,
                llm_sport_category="golf",
                category="golf",
                market_type="binary",
                resolution_date=res_dt,
            )
        )
        s.add(
            FuturesOutcome(
                market_id=980,
                external_id="KX-GOLF-980-yes",
                name="Yes",
                current_probability=0.45,
                last_updated=now,
            )
        )
        s.add(
            RankingGrade(
                id=980,
                slate_id="label-fun-or-not-v1",
                surface="label_triage",
                grader="owner",
                expert=True,
                position=980,
                item_key="fun:kalshi:KX-GOLF-980",
                grade="great",
                graded_at=now,
            )
        )
        # Put 38 unflagged golf markets ahead of 980 (plus flagged 901 at rank 1 = 39 ahead),
        # so 980 is place 40 (<= cut 40, past 1,500-row limit)
        for g_idx in range(38):
            next_mid += 1
            s.add(
                FuturesMarket(
                    id=next_mid,
                    source="kalshi",
                    external_id=f"KX-GOLF-{next_mid}",
                    name=f"Unflagged golf {next_mid}",
                    status="open",
                    volume_24h=35000.0 - g_idx,
                    llm_sport_category="golf",
                    category="golf",
                    market_type="binary",
                    resolution_date=res_dt,
                )
            )
        s.commit()

        _, ranks = await check_pair(980, 901)
        assert ranks[980]["place"] == 40

        # Unflagged market past the per-kind cut is not returned when scoped via only_market_ids
        s.add(
            FuturesMarket(
                id=910,
                source="kalshi",
                external_id="KX-BASK-910",
                name="Unflagged late basketball 910",
                status="open",
                volume_24h=1.0,
                llm_sport_category="basketball",
                category="basketball",
                market_type="binary",
                resolution_date=res_dt,
            )
        )
        s.add(
            FuturesOutcome(
                market_id=910,
                external_id="KX-BASK-910-yes",
                name="Yes",
                current_probability=0.45,
                last_updated=now,
            )
        )
        s.commit()
        unflagged_late_cands, _ = await guess_daily_writer.load_candidate_markets_for_writer(
            _AsyncSessionShim(),
            reference_time=now,
            target_day=date(2024, 6, 11),
            only_market_ids={910},
        )
        assert unflagged_late_cands == []


@pytest.mark.asyncio
async def test_849a_owner_great_skips_category_label_only(monkeypatch) -> None:
    """849: A — owner Great skips only category-label check; market word checks & ungraded stay enforced."""
    from datetime import date
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models.models import (
        Base,
        FuturesMarket,
        FuturesOutcome,
        GuessDailyEdition,
        GuessRodeoCard,
        RankingGrade,
    )
    from app.utils import guess_daily, guess_daily_writer, guess_why_not_card

    # 1. Direct unit check on is_disallowed_daily_subject
    assert guess_daily_writer.is_disallowed_daily_subject(
        "Will the city council approve the bridge budget?",
        category="politics",
        skip_category_label=True,
    ) is False
    assert guess_daily_writer.is_disallowed_daily_subject(
        "Will the primary election turnout exceed 60%?",
        category="politics",
        skip_category_label=True,
    ) is True
    assert guess_daily_writer.is_disallowed_daily_subject(
        "Will the city council approve the bridge budget?",
        category="politics",
        skip_category_label=False,
    ) is True

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            GuessDailyEdition.__table__,
            GuessRodeoCard.__table__,
            RankingGrade.__table__,
        ],
    )
    Session = sessionmaker(bind=engine)
    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    res_dt = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        markets = [
            FuturesMarket(
                id=1201,
                source="kalshi",
                external_id="KX-POL-1201",
                name="Will the city council approve the bridge budget?",
                status="open",
                volume_24h=900.0,
                llm_sport_category="economics",
                category="politics",
                market_type="binary",
                resolution_date=res_dt,
            ),
            FuturesMarket(
                id=1202,
                source="kalshi",
                external_id="KX-POL-1202",
                name="Will the primary election turnout exceed 60%?",
                status="open",
                volume_24h=950.0,
                llm_sport_category="economics",
                category="politics",
                market_type="binary",
                resolution_date=res_dt,
            ),
            FuturesMarket(
                id=1203,
                source="kalshi",
                external_id="KX-POL-1203",
                name="Will the city council approve the park budget?",
                status="open",
                volume_24h=980.0,
                llm_sport_category="economics",
                category="politics",
                market_type="binary",
                resolution_date=res_dt,
            ),
        ]
        for m in markets:
            s.add(m)
            s.add(
                FuturesOutcome(
                    market_id=m.id,
                    external_id=f"{m.external_id}-yes",
                    name="Yes",
                    current_probability=0.52,
                    last_updated=now,
                )
            )
            s.add(
                FuturesOutcome(
                    market_id=m.id,
                    external_id=f"{m.external_id}-no",
                    name="No",
                    current_probability=0.48,
                    last_updated=now,
                )
            )
        for mid, ext in ((1201, "KX-POL-1201"), (1202, "KX-POL-1202")):
            s.add(
                RankingGrade(
                    id=mid,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner",
                    expert=True,
                    position=mid,
                    item_key=f"fun:kalshi:{ext}",
                    grade="great",
                    graded_at=now,
                )
            )
        s.commit()

        class _AsyncSessionShim:
            def get_bind(self):
                return engine

            async def execute(self, stmt):
                return s.execute(stmt)

            async def scalars(self, stmt):
                return s.scalars(stmt)

        async def _fake_details(_db, mids):
            return {
                int(mid): {
                    "id": int(mid),
                    "name": next(m.name for m in markets if m.id == int(mid)),
                    "status": "open",
                    "category": "politics",
                    "llm_sport_category": "economics",
                    "resolution_date": res_dt.isoformat(),
                    "outcomes": [
                        {
                            "id": int(mid) * 10 + 1,
                            "name": "Yes",
                            "probability": 0.52,
                            "current_probability": 0.52,
                            "last_updated": now.isoformat(),
                        },
                        {
                            "id": int(mid) * 10 + 2,
                            "name": "No",
                            "probability": 0.48,
                            "current_probability": 0.48,
                            "last_updated": now.isoformat(),
                        },
                    ],
                }
                for mid in mids
            }

        monkeypatch.setattr(guess_daily, "load_site_market_details", _fake_details)

        cands, _ = await guess_daily_writer.load_candidate_markets_for_writer(
            _AsyncSessionShim(), reference_time=now, target_day=date(2024, 6, 11)
        )
        kept_ids = {int(c["id"]) for c in cands}
        assert 1201 in kept_ids
        assert 1202 not in kept_ids
        assert 1203 not in kept_ids

        r1201 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 1201, now_utc=now)
        r1202 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 1202, now_utc=now)
        r1203 = await guess_why_not_card.diagnose_market_why_not_card(_AsyncSessionShim(), 1203, now_utc=now)
        assert r1201["daily"]["eligible"] is True
        assert r1201["daily"]["steps"]["content_rules"]["status"] == "passed"
        assert r1202["daily"]["eligible"] is False
        assert r1202["daily"]["steps"]["content_rules"]["reason"] == "disallowed_daily_subject"
        assert r1203["daily"]["eligible"] is False
        assert r1203["daily"]["steps"]["content_rules"]["reason"] == "disallowed_daily_subject"


def test_849a_validate_written_card_subject_step() -> None:
    """849: A — validate_written_card skips category label only for owner-Great, never copy/ungraded."""
    from app.utils.guess_daily_writer import validate_written_card

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    res_iso = datetime(2024, 6, 20, 12, 0, tzinfo=timezone.utc).isoformat()
    base_detail = {
        "id": 1201,
        "name": "Will the city council approve the bridge budget?",
        "status": "open",
        "category": "politics",
        "llm_sport_category": "economics",
        "resolution_date": res_iso,
        "outcomes": [
            {"id": 12011, "name": "Yes", "probability": 0.55, "current_probability": 0.55, "last_updated": now.isoformat()},
            {"id": 12012, "name": "No", "probability": 0.45, "current_probability": 0.45, "last_updated": now.isoformat()},
        ],
    }

    def _card(prompt: str) -> dict:
        return {
            "kind": "chance",
            "topic": "Odd stuff",
            "emoji": "🏛️",
            "prompt": prompt,
            "short": "Bridge budget",
            "context": "Council members review the capital spending plan this month.",
            "roastHigh": "{n} saw {g}% for {o}.",
            "roastLow": "{n} saw {g}% for {o}.",
            "source": {"market_id": 1201, "outcome_name": "Yes"},
        }

    # 1. Great politics-category market with plain words gets past the subject step
    reasons_great: list[str] = []
    validate_written_card(
        _card("City council approves the bridge budget."),
        expected_step="hard",
        market_details={1201: {**base_detail, "owner_great": True}},
        reference_time=now,
        day_seed="2024-06-11",
        played_fps=set(),
        reasons_out=reasons_great,
    )
    assert "disallowed_subject" not in reasons_great

    # 2. Same Great politics-category market with an election word in card text -> refused disallowed_subject
    reasons_election: list[str] = []
    ok_election = validate_written_card(
        _card("Primary election turnout exceeds expectations."),
        expected_step="hard",
        market_details={1201: {**base_detail, "owner_great": True}},
        reference_time=now,
        day_seed="2024-06-11",
        played_fps=set(),
        reasons_out=reasons_election,
    )
    assert ok_election is False
    assert reasons_election == ["disallowed_subject"]

    # 3. Ungraded politics-category market with plain words -> refused disallowed_subject
    reasons_ungraded: list[str] = []
    ok_ungraded = validate_written_card(
        _card("City council approves the bridge budget."),
        expected_step="hard",
        market_details={1201: dict(base_detail)},
        reference_time=now,
        day_seed="2024-06-11",
        played_fps=set(),
        reasons_out=reasons_ungraded,
    )
    assert ok_ungraded is False
    assert reasons_ungraded == ["disallowed_subject"]

    # 4. Two-market card: Great politics market + ungraded sports market -> passes subject step
    sports_detail = {
        **base_detail,
        "id": 1202,
        "name": "Will the local team win on Sunday?",
        "category": "sports",
        "llm_sport_category": "basketball",
        "outcomes": [
            {"id": 2201, "name": "Yes", "probability": 0.45},
            {"id": 2202, "name": "No", "probability": 0.55},
        ],
    }
    pair_card = {
        "kind": "versus",
        "topic": "Odd stuff",
        "emoji": "🏛️",
        "prompt": "Which is more likely?",
        "short": "Budget vs game",
        "context": "Both items close later this month.",
        "roastHigh": "{n} saw {g}% for {o}.",
        "roastLow": "{n} saw {g}% for {o}.",
        "options": [
            {"market_id": 1201, "outcome_name": "Yes", "label": "Bridge budget", "short": "Bridge budget", "emoji": "🏛️"},
            {"market_id": 1202, "outcome_name": "Yes", "label": "Sunday win", "short": "Sunday win", "emoji": "🏀"},
        ],
    }
    reasons_pair_ok: list[str] = []
    validate_written_card(
        pair_card,
        expected_step="easy",
        market_details={1201: {**base_detail, "owner_great": True}, 1202: sports_detail},
        reference_time=now,
        day_seed="2024-06-11",
        played_fps=set(),
        reasons_out=reasons_pair_ok,
    )
    assert "disallowed_subject" not in reasons_pair_ok
    assert "wrong_step_kind" not in reasons_pair_ok
    assert "versus_prompt_wrong_form" not in reasons_pair_ok

    # 5. Two-market card: Great politics market + ungraded politics market -> ungraded still refused
    ungraded_pol_detail = {**base_detail, "id": 1203, "name": "Will the mayor sign the ordinance?"}
    pair_card_pol = {
        **pair_card,
        "options": [
            {"market_id": 1201, "outcome_name": "Yes", "label": "Bridge budget", "short": "Bridge budget", "emoji": "🏛️"},
            {"market_id": 1203, "outcome_name": "Yes", "label": "Ordinance", "short": "Ordinance", "emoji": "🏛️"},
        ],
    }
    reasons_pair_pol: list[str] = []
    ok_pair_pol = validate_written_card(
        pair_card_pol,
        expected_step="easy",
        market_details={1201: {**base_detail, "owner_great": True}, 1203: ungraded_pol_detail},
        reference_time=now,
        day_seed="2024-06-11",
        played_fps=set(),
        reasons_out=reasons_pair_pol,
    )
    assert ok_pair_pol is False
    assert reasons_pair_pol == ["disallowed_subject"]

    # 6. Reviewer 1 Ask (5:25 PM): Great sports markets preserve category for team-name exceptions
    senators_detail = {
        **base_detail,
        "id": 1204,
        "name": "Will the Senators win tonight?",
        "category": "sports",
        "llm_sport_category": "hockey",
    }
    senators_card = {
        **_card("Senators win tonight."),
        "short": "Senators win",
        "context": "Hockey game faces off tonight.",
        "source": {"market_id": 1204, "outcome_name": "Yes"},
    }
    for is_great in (False, True):
        reasons_sen: list[str] = []
        validate_written_card(
            senators_card,
            expected_step="hard",
            market_details={1204: {**senators_detail, "owner_great": is_great}},
            reference_time=now,
            day_seed="2024-06-11",
            played_fps=set(),
            reasons_out=reasons_sen,
        )
        assert "disallowed_subject" not in reasons_sen

    hurricanes_detail = {
        **base_detail,
        "id": 1205,
        "name": "Will the Hurricanes beat the Rangers?",
        "category": "nhl",
        "llm_sport_category": "hockey",
    }
    hurricanes_card = {
        **_card("Hurricanes beat the Rangers tonight."),
        "short": "Hurricanes win",
        "context": "NHL teams meet tonight.",
        "source": {"market_id": 1205, "outcome_name": "Yes"},
    }
    for is_great in (False, True):
        reasons_hur: list[str] = []
        validate_written_card(
            hurricanes_card,
            expected_step="hard",
            market_details={1205: {**hurricanes_detail, "owner_great": is_great}},
            reference_time=now,
            day_seed="2024-06-11",
            played_fps=set(),
            reasons_out=reasons_hur,
        )
        assert "disallowed_subject" not in reasons_hur

    # 7. Fable 6:36 PM guard: Great flag never relaxes context_ungrounded_fact
    ungrounded_card = {
        **_card("City council approves the bridge budget."),
        "context": "Tickets sold out in twelve minutes after the engineer resigned yesterday.",
    }
    for is_great in (False, True):
        reasons_ground: list[str] = []
        ok_ground = validate_written_card(
            ungrounded_card,
            expected_step="hard",
            market_details={
                1201: {
                    **base_detail,
                    "category": "economics" if not is_great else "politics",
                    "owner_great": is_great,
                }
            },
            reference_time=now,
            day_seed="2024-06-11",
            played_fps=set(),
            reasons_out=reasons_ground,
        )
        assert ok_ground is False
        assert "context_ungrounded_fact" in reasons_ground


