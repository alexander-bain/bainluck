"""#14727, ruling 645: neither card pool of the game holds an AHL, Liiga or Mestis market.

Both pools (the Rodeo's scan and the Daily writer's candidates) are read over a
real in-memory database. Both directions every time: the small-league market is
gone AND the NHL market beside it, with less volume, is still there.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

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
from app.utils import guess_daily as guess_daily_mod
from app.utils.guess_daily_writer import load_candidate_markets_for_writer
from app.utils.guess_rodeo_bank import scan_rodeo_open_markets

NOW = datetime(2020, 2, 14, 12, 0, tzinfo=timezone.utc)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element, compiler, **kw):
    return "JSON"


class _SyncAsAsyncSession:
    """The two reads the pools make, over a plain SQLite session."""

    def __init__(self, sync_session):
        self._s = sync_session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        return self._s.scalars(stmt, *args, **kwargs)

    def get_bind(self):
        return self._s.get_bind()


LEAGUES = {
    1: "icehockey_nhl",
    2: "icehockey_ahl",
    3: "icehockey_liiga",
    4: "icehockey_mestis",
}
#: id -> (venue id, league id or None when the market is not linked to a game).
#: The NHL one has the least volume, so nothing but the rule can be what is left.
MARKETS = {
    11: ("KXNHLGAME-LAN", 1),
    12: ("KXHOCKEY-A", 2),
    13: ("KXHOCKEY-L", 3),
    14: ("KXHOCKEY-M", 4),
    15: ("KXAHLGAME-KET", None),
}


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[
            model.__table__
            for model in (
                Sport,
                Event,
                FuturesMarket,
                FuturesOutcome,
                GuessDailyEdition,
                GuessRodeoCard,
                RankingGrade,
            )
        ],
    )
    with sessionmaker(bind=engine, future=True)() as session:
        for sport_id, key in LEAGUES.items():
            session.add(Sport(id=sport_id, key=key, name=key))
        for market_id, (external_id, sport_id) in MARKETS.items():
            session.add(
                FuturesMarket(
                    id=market_id,
                    source="kalshi",
                    external_id=external_id,
                    name=f"Made-up hockey market {market_id}",
                    category="sports",
                    llm_sport_category="hockey",
                    sport_id=sport_id,
                    status="open",
                    volume_24h=float(market_id * 1000),
                    resolution_date=NOW + timedelta(days=30),
                )
            )
            for name, chance in (("Yes", 0.55), ("No", 0.45)):
                session.add(
                    FuturesOutcome(
                        market_id=market_id,
                        external_id=f"{external_id}-{name}",
                        name=name,
                        current_probability=chance,
                        opening_probability=0.5,
                        last_updated=NOW,
                    )
                )
        session.commit()
        yield _SyncAsAsyncSession(session)


@pytest.mark.asyncio
async def test_the_rodeo_scan_keeps_the_nhl_market_and_none_of_the_three_leagues(db):
    """15 is the one a check on the stored league alone would miss."""
    assert [int(m.id) for m in await scan_rodeo_open_markets(db)] == [11]


@pytest.mark.asyncio
async def test_the_daily_pool_keeps_the_nhl_market_and_none_of_the_three_leagues(
    db, monkeypatch
):
    async def _site_details(_db, ids, **_kw):
        """The two fields of the market page's own reply that matter here."""
        return {
            int(mid): {
                "id": int(mid),
                "name": f"Made-up hockey market {mid}",
                "source": "kalshi",
                "status": "open",
                "sport": LEAGUES.get(MARKETS[int(mid)][1]),
                "resolution_date": (NOW + timedelta(days=30)).isoformat(),
                "outcomes": [
                    {
                        "id": int(mid) * 10 + i,
                        "name": name,
                        "probability": chance,
                        "rendered_percent": round(chance * 100),
                        "last_updated": NOW.isoformat(),
                    }
                    for i, (name, chance) in enumerate((("Yes", 0.55), ("No", 0.45)))
                ],
            }
            for mid in ids
        }

    monkeypatch.setattr(guess_daily_mod, "load_site_market_details", _site_details)
    pool, _details = await load_candidate_markets_for_writer(db, reference_time=NOW)
    in_pool = {int(item["id"]) for item in pool}
    assert 11 in in_pool
    assert not in_pool & {12, 13, 14}
