"""#14324 — Search Trending resolves strictly to held entities.

Regression coverage for Call 87 (#14324):
- Live symptom: `GET /api/events/search/trending` returned raw typed strings
  such as `"los angeles fc`"` alongside duplicate `"lafc"`, exposing typing
  typos, stray punctuation, duplicate aliases, and arbitrary unresolved strings.
- Contract: Trending returns only held entities (league, team, person,
  event_concept / market), under proper canonical names, one row each;
  unresolved text never appears to another reader.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import (
    Base,
    Entity,
    EntityAlias,
    FuturesMarket,
    FuturesOutcome,
    Sport,
    Team,
)
from app.routes.events import get_trending_searches
from app.utils import search_trending as st
from app.utils.search_trending_resolver import resolve_trending_rows


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_type, _compiler, **_kw):
    return "JSON"

T0 = 1_780_000_000.0
HOUR = 3600.0


class FakeRedis:
    """Minimal ZUNIONSTORE/ZREVRANGE/ZINCRBY test double for trending window reads."""

    def __init__(self, initial_counts: dict[str, int] | None = None):
        self._buckets: dict[str, dict[str, float]] = {}
        self._aggs: dict[str, dict[str, float]] = {}
        if initial_counts:
            key = st.bucket_key(T0)
            self._buckets[key] = {k: float(v) for k, v in initial_counts.items()}

    def zincrby(self, key: str, amount: float, member: str) -> float:
        bucket = self._buckets.setdefault(key, {})
        bucket[member] = bucket.get(member, 0.0) + float(amount)
        return bucket[member]

    def expire(self, key: str, seconds: int) -> bool:
        return True

    def zunionstore(self, dest: str, keys: list[str]) -> int:
        merged: dict[str, float] = {}
        for k in keys:
            for member, score in self._buckets.get(k, {}).items():
                merged[member] = merged.get(member, 0.0) + float(score)
        self._aggs[dest] = merged
        return len(merged)

    def zrevrange(self, key: str, start: int, stop: int, withscores: bool = False):
        scores = self._aggs.get(key, {})
        ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        end = None if stop == -1 else stop + 1
        page = ordered[start:end]
        if withscores:
            return [(m.encode(), s) for m, s in page]
        return [m.encode() for m in page]


class _SyncAsyncSession:
    """AsyncSession test adapter backed by an in-memory SQLAlchemy Session."""

    def __init__(self, session: Session):
        self._session = session

    def add(self, obj):
        self._session.add(obj)

    def add_all(self, objs):
        self._session.add_all(objs)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    async def execute(self, stmt, *args, **kwargs):
        return self._session.execute(stmt, *args, **kwargs)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            Sport.__table__,
            Team.__table__,
            Entity.__table__,
            EntityAlias.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
        ],
    )
    with Session(engine) as session:
        yield _SyncAsyncSession(session)
    engine.dispose()


async def _seed_entities(db: _SyncAsyncSession) -> dict[str, int]:
    mls = Sport(key="soccer_usa_mls", name="MLS", group="Soccer", active=True)
    leagues_cup = Sport(
        key="soccer_concacaf_leagues_cup",
        name="Leagues Cup",
        group="Soccer",
        active=True,
    )
    nfl = Sport(
        key="americanfootball_nfl",
        name="NFL",
        group="American Football",
        active=True,
    )
    nba = Sport(key="basketball_nba", name="NBA", group="Basketball", active=True)
    ncaab = Sport(
        key="basketball_ncaab", name="NCAAB", group="Basketball", active=True
    )
    mlb = Sport(key="baseball_mlb", name="MLB", group="Baseball", active=True)
    nhl = Sport(key="icehockey_nhl", name="NHL", group="Ice Hockey", active=True)
    tennis_atp = Sport(
        key="tennis_atp_us_open", name="ATP US Open", group="Tennis", active=True
    )
    epl = Sport(key="soccer_epl", name="EPL", group="Soccer", active=True)
    db.add_all([mls, leagues_cup, nfl, nba, ncaab, mlb, nhl, tennis_atp, epl])
    await db.flush()

    lafc = Team(
        sport_id=mls.id,
        name="LAFC",
        abbreviation="LAFC",
        alternate_names=["Los Angeles FC", "Los Angeles Football Club"],
    )
    lafc_cup = Team(
        sport_id=leagues_cup.id,
        name="Los Angeles FC",
        abbreviation=None,
        alternate_names=None,
    )
    stl_city = Team(
        sport_id=mls.id,
        name="St. Louis City SC",
        abbreviation="STL",
        alternate_names=["St Louis City SC"],
    )
    ne_patriots = Team(
        sport_id=nfl.id,
        name="New England Patriots",
        abbreviation="NE",
        alternate_names=["Patriots"],
    )
    gm_patriots = Team(
        sport_id=ncaab.id,
        name="George Mason Patriots",
        abbreviation="GMU",
    )
    celtics = Team(
        sport_id=nba.id,
        name="Boston Celtics",
        abbreviation="BOS",
        alternate_names=["Celtics"],
    )
    bruins = Team(
        sport_id=nhl.id,
        name="Boston Bruins",
        abbreviation="BOS",
    )
    lakers = Team(
        sport_id=nba.id,
        name="Los Angeles Lakers",
        abbreviation="LAL",
    )
    chiefs = Team(
        sport_id=nfl.id,
        name="Kansas City Chiefs",
        abbreviation="KC",
    )
    arsenal = Team(
        sport_id=epl.id,
        name="Arsenal",
        abbreviation="ARS",
    )
    db.add_all(
        [
            lafc,
            lafc_cup,
            stl_city,
            ne_patriots,
            gm_patriots,
            celtics,
            bruins,
            lakers,
            chiefs,
            arsenal,
        ]
    )
    await db.flush()

    alcaraz = Entity(kind="person", canonical_name="Carlos Alcaraz", confidence=1.0)
    masters = Entity(
        kind="event_concept", canonical_name="The Masters", confidence=1.0
    )
    premier_league = Entity(
        kind="competition", canonical_name="Premier League", confidence=1.0
    )
    db.add_all([alcaraz, masters, premier_league])
    await db.flush()

    db.add_all(
        [
            EntityAlias(
                entity_id=alcaraz.id,
                alias="Carlos Alcaraz",
                alias_norm="carlos alcaraz",
                alias_type="canonical",
                source="seed",
            ),
            EntityAlias(
                entity_id=alcaraz.id,
                alias="Alcaraz",
                alias_norm="alcaraz",
                alias_type="common_name",
                source="seed",
            ),
            EntityAlias(
                entity_id=masters.id,
                alias="The Masters",
                alias_norm="the masters",
                alias_type="canonical",
                source="seed",
            ),
            EntityAlias(
                entity_id=masters.id,
                alias="Masters",
                alias_norm="masters",
                alias_type="common_name",
                source="seed",
            ),
            EntityAlias(
                entity_id=premier_league.id,
                alias="Premier League",
                alias_norm="premier league",
                alias_type="canonical",
                source="seed",
            ),
        ]
    )

    champ_market = FuturesMarket(
        source="kalshi",
        external_id="KXNBA-27",
        name="NBA Championship Winner?",
        llm_sport_category="basketball",
        status="open",
    )
    mvp_market = FuturesMarket(
        source="kalshi",
        external_id="KXMLBMVP-27",
        name="AL MVP Winner?",
        llm_sport_category="baseball",
        status="open",
    )
    db.add_all([champ_market, mvp_market])
    await db.flush()

    db.add_all(
        [
            FuturesOutcome(
                market_id=mvp_market.id,
                external_id="OHTANI",
                name="Shohei Ohtani",
                team_id=None,
            ),
            FuturesOutcome(
                market_id=mvp_market.id,
                external_id="YES",
                name="Yes",
                team_id=None,
            ),
            FuturesOutcome(
                market_id=mvp_market.id,
                external_id="OTHER",
                name="Other",
                team_id=None,
            ),
        ]
    )
    await db.commit()
    return {"lafc_id": lafc.id}


async def _call_endpoint(rc: FakeRedis, db) -> list[dict]:
    with patch("app.tasks.redis_state.get_redis_client", lambda *a, **kw: rc), patch.object(
        st, "_now", lambda: T0
    ):
        payload = await get_trending_searches(db=db)
    return payload["trending"]


@pytest.mark.asyncio
async def test_duplicate_alias_and_stray_backtick_merge_to_one_canonical_row(
    db_session,
) -> None:
    """Regression specimen for #14324: `"los angeles fc`"` (9) + `"lafc"` (1)
    collapse into one canonical row (`LAFC`, count 10), `"st. louis city"`
    resolves to `"St. Louis City SC"`, and `"patriots"` resolves to the NFL
    `"New England Patriots"` rather than a college namesake.
    """
    await _seed_entities(db_session)
    rc = FakeRedis(
        {
            "los angeles fc`": 9,
            "st. louis city": 1,
            "patriots": 1,
            "lafc": 1,
            "boston celtics": 1,
        }
    )

    served = await _call_endpoint(rc, db_session)
    assert [row["query"] for row in served] == [
        "LAFC",
        "Boston Celtics",
        "New England Patriots",
        "St. Louis City SC",
    ]
    assert served[0] == {"query": "LAFC", "count": 10}
    assert all("`" not in row["query"] for row in served)


@pytest.mark.asyncio
async def test_single_team_named_los_angeles_fc_merges_lafc_alias(
    db_session,
) -> None:
    """When the held team row's proper name is `"Los Angeles FC"`, both
    `"los angeles fc`"` and `"lafc"` collapse onto `"Los Angeles FC"`.
    """
    mls = Sport(key="soccer_usa_mls", name="MLS", group="Soccer", active=True)
    db_session.add(mls)
    await db_session.flush()
    db_session.add(
        Team(
            sport_id=mls.id,
            name="Los Angeles FC",
            abbreviation="LAFC",
            alternate_names=["LAFC"],
        )
    )
    await db_session.commit()

    rc = FakeRedis({"los angeles fc`": 9, "lafc": 2})
    served = await _call_endpoint(rc, db_session)
    assert served == [{"query": "Los Angeles FC", "count": 11}]


@pytest.mark.asyncio
async def test_unresolved_typed_text_and_stray_punctuation_are_excluded(
    db_session,
) -> None:
    """Arbitrary non-entity strings, truncated fragments, and ambiguous city
    tokens never appear to another reader even with high search counts.
    """
    await _seed_entities(db_session)
    rc = FakeRedis(
        {
            "asdf qwerty": 99,
            "stanfo": 45,
            "buy my crypto token!": 30,
            "los angeles": 20,  # ambiguous multi-team city prefix
            "bos": 15,  # ambiguous abbreviation shared by Celtics & Terriers
            "yes": 12,  # generic outcome word, not a person
            "other": 11,
            "`\"boston celtics\"?": 3,
            "boston   celtics!": 2,
        }
    )

    served = await _call_endpoint(rc, db_session)
    assert served == [{"query": "Boston Celtics", "count": 5}]


@pytest.mark.asyncio
async def test_all_four_entity_kinds_resolve_to_proper_names(
    db_session,
) -> None:
    """Held leagues, teams, people, and markets/event concepts each resolve to
    proper canonical names with one row per entity.
    """
    await _seed_entities(db_session)

    rows = [
        ("nba", 10.0),
        ("us open?", 9.0),
        ("premier league", 8.0),
        ("chiefs", 7.0),
        ("carlos alcaraz", 6.0),
        ("alcaraz", 1.0),
        ("shohei ohtani", 5.0),
        ("nba championship winner", 4.0),
        ("masters", 3.0),
        ("totally unknown string", 50.0),
    ]
    resolved = await resolve_trending_rows(db_session, rows, limit=10)
    assert resolved == [
        ("NBA", 10),
        ("US Open", 9),
        ("Premier League", 8),
        ("Kansas City Chiefs", 7),
        ("Carlos Alcaraz", 7),
        ("Shohei Ohtani", 5),
        ("NBA Championship Winner", 4),
        ("The Masters", 3),
    ]


@pytest.mark.asyncio
async def test_top_five_backfills_after_dropping_unresolved_and_merging_dupes(
    db_session,
) -> None:
    """Dropping unresolved text and merging duplicates happens before taking
    top 5, so valid entities fill all 5 slots.
    """
    await _seed_entities(db_session)
    rc = FakeRedis(
        {
            "not a real entity": 100,
            "los angeles fc`": 20,
            "lafc": 5,
            "boston celtics": 15,
            "patriots": 12,
            "nba": 10,
            "arsenal": 8,
            "chiefs": 4,
        }
    )

    served = await _call_endpoint(rc, db_session)
    assert [row["query"] for row in served] == [
        "LAFC",
        "Boston Celtics",
        "New England Patriots",
        "NBA",
        "Arsenal",
    ]
    assert served[0]["count"] == 25


@pytest.mark.asyncio
async def test_db_error_fails_closed_to_empty_trending(
    db_session,
) -> None:
    """If the DB query fails, the endpoint fails closed (`trending: []`) and
    never publishes raw Redis strings.
    """
    rc = FakeRedis({"raw typed text`": 50})

    class BrokenSession:
        async def execute(self, *args, **kwargs):
            raise RuntimeError("db unavailable")

    served = await _call_endpoint(rc, BrokenSession())  # type: ignore[arg-type]
    assert served == []


def test_read_window_for_warmer_remains_uncollapsed() -> None:
    """`typeahead_warmer.resolve_head` still reads uncollapsed raw window rows."""
    rc = FakeRedis({"sta": 2, "stanford": 2, "lafc": 5})
    with patch.object(st, "_now", lambda: T0):
        raw_window = st.read_window(rc, 40)
    assert raw_window[0] == ("lafc", 5.0)
    assert {q for q, _ in raw_window} == {"lafc", "sta", "stanford"}
