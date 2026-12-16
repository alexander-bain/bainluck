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
