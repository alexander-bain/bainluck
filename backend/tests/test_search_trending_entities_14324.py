"""#14324 — Search Trending resolves strictly to held indexed entities.

Regression coverage for Call 87 (#14324) + Fable CHANGES review:
- Live symptom: `GET /api/events/search/trending` returned raw typed strings
  such as `"los angeles fc`"` alongside duplicate `"lafc"`, exposing typing
  typos, stray punctuation, duplicate aliases, and arbitrary unresolved strings.
- Contract:
  1. Trending resolves strictly against held leagues, teams, and
     `entities` / `entity_aliases` (no `futures_markets`/`futures_outcomes` reads),
     under canonical proper names, one row each; unresolved text never appears.
  2. The resolved five are cached in Redis for 10 minutes (`EX=600`), resolved at
     most once per window under concurrency.
  3. On any DB or resolver error after a good list existed, the route logs a
     warning and serves the last-good list rather than returning `[]`.
"""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Base, Entity, EntityAlias, Sport, Team
from app.routes import events as events_route
from app.routes.events import get_trending_searches
from app.utils import search_trending as st
from app.utils import search_trending_resolver as resolver_mod
from app.utils.search_trending_resolver import resolve_trending_rows

T0 = 1_780_000_000.0
HOUR = 3600.0


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


class FakeRedis:
    """In-memory Redis test double supporting rolling buckets, 10-min cache, lock, and last-good."""

    def __init__(self, initial_counts: dict[str, int] | None = None):
        self._buckets: dict[str, dict[str, float]] = {}
        self._aggs: dict[str, dict[str, float]] = {}
        self._kv: dict[str, bytes | str] = {}
        self.ttls: dict[str, int] = {}
        if initial_counts:
            key = st.bucket_key(T0)
            self._buckets[key] = {k: float(v) for k, v in initial_counts.items()}

    def zincrby(self, key: str, amount: float, member: str) -> float:
        bucket = self._buckets.setdefault(key, {})
        bucket[member] = bucket.get(member, 0.0) + float(amount)
        return bucket[member]

    def expire(self, key: str, seconds: int) -> bool:
        self.ttls[key] = seconds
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

    def get(self, key: str):
        val = self._kv.get(key)
        if isinstance(val, str):
            return val.encode()
        return val

    def setex(self, key: str, seconds: int, value: str | bytes) -> bool:
        self._kv[key] = value
        self.ttls[key] = seconds
        return True

    def set(
        self,
        key: str,
        value: str | bytes,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> bool:
        if nx and key in self._kv:
            return False
        self._kv[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    def delete(self, key: str) -> int:
        return 1 if self._kv.pop(key, None) is not None else 0


class _SyncAsyncSession:
    """AsyncSession test adapter backed by an in-memory SQLAlchemy Session."""

    def __init__(self, session: Session):
        self._session = session
        self.execute_count = 0

    def add(self, obj):
        self._session.add(obj)

    def add_all(self, objs):
        self._session.add_all(objs)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    async def execute(self, stmt, *args, **kwargs):
        self.execute_count += 1
        return self._session.execute(stmt, *args, **kwargs)


@pytest.fixture(autouse=True)
def _reset_route_locks():
    events_route._TRENDING_REFRESH_LOCKS.clear()
    yield
    events_route._TRENDING_REFRESH_LOCKS.clear()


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

    lafc_entity = Entity(
        kind="team",
        canonical_name="LAFC",
        sport_key="soccer_usa_mls",
        source_team_id=lafc.id,
        confidence=1.0,
    )
    alcaraz = Entity(kind="person", canonical_name="Carlos Alcaraz", confidence=1.0)
    ohtani = Entity(kind="person", canonical_name="Shohei Ohtani", confidence=1.0)
    masters = Entity(
        kind="event_concept", canonical_name="The Masters", confidence=1.0
    )
    premier_league = Entity(
        kind="competition", canonical_name="Premier League", confidence=1.0
    )
    db.add_all([lafc_entity, alcaraz, ohtani, masters, premier_league])
    await db.flush()

    db.add_all(
        [
            EntityAlias(
                entity_id=lafc_entity.id,
                alias="LAFC",
                alias_norm="lafc",
                alias_type="canonical",
                source="seed_teams",
            ),
            EntityAlias(
                entity_id=lafc_entity.id,
                alias="Los Angeles FC",
                alias_norm="los angeles fc",
                alias_type="common_name",
                source="seed_teams",
            ),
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
                entity_id=ohtani.id,
                alias="Shohei Ohtani",
                alias_norm="shohei ohtani",
                alias_type="canonical",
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
    resolves to `"St. Louis City SC"`, and `"patriots"` resolves to NFL
    `"New England Patriots"`.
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
    """When the held marquee team's canonical name is `"Los Angeles FC"`, both
    `"los angeles fc`"` and `"lafc"` collapse onto `"Los Angeles FC"`.
    """
    mls = Sport(key="soccer_usa_mls", name="MLS", group="Soccer", active=True)
    db_session.add(mls)
    await db_session.flush()
    team = Team(
        sport_id=mls.id,
        name="Los Angeles FC",
        abbreviation="LAFC",
        alternate_names=["LAFC"],
    )
    db_session.add(team)
    await db_session.flush()
    ent = Entity(
        kind="team",
        canonical_name="Los Angeles FC",
        sport_key="soccer_usa_mls",
        source_team_id=team.id,
        confidence=1.0,
    )
    db_session.add(ent)
    await db_session.flush()
    db_session.add(
        EntityAlias(
            entity_id=ent.id,
            alias="LAFC",
            alias_norm="lafc",
            alias_type="abbreviation",
            source="seed_teams",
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
            "bos": 15,  # ambiguous abbreviation shared by Celtics & Bruins
            "`\"boston celtics\"?": 3,
            "boston   celtics!": 2,
        }
    )

    served = await _call_endpoint(rc, db_session)
    assert served == [{"query": "Boston Celtics", "count": 5}]


@pytest.mark.asyncio
async def test_held_indexed_entity_kinds_resolve_to_proper_names(
    db_session,
) -> None:
    """Leagues, teams, and `entities` (`person`, `event_concept`, `competition`)
    resolve strictly to canonical proper names with no `futures_*` reads.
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
async def test_ten_minute_cache_hits_avoid_repeat_db_queries(
    db_session,
) -> None:
    """Second request within the 10-minute TTL reads Redis cache with 0 DB calls."""
    await _seed_entities(db_session)
    rc = FakeRedis({"los angeles fc`": 9, "lafc": 1, "boston celtics": 4})

    first = await _call_endpoint(rc, db_session)
    assert first == [
        {"query": "LAFC", "count": 10},
        {"query": "Boston Celtics", "count": 4},
    ]
    assert rc.ttls[st.TRENDING_RESOLVED_CACHE_KEY] == st.TRENDING_RESOLVED_CACHE_TTL_SECONDS == 600

    db_session.execute_count = 0
    second = await _call_endpoint(rc, db_session)
    assert second == first
    assert db_session.execute_count == 0


@pytest.mark.asyncio
async def test_concurrent_misses_resolve_once_per_window(
    db_session,
) -> None:
    """Concurrent requests on a cold cache resolve at most once per window."""
    await _seed_entities(db_session)
    rc = FakeRedis({"boston celtics": 5, "lafc": 3})

    calls = 0
    orig_resolve = resolver_mod.resolve_trending_rows

    async def _counting_resolve(db, rows, *, limit=5):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        return await orig_resolve(db, rows, limit=limit)

    with patch("app.tasks.redis_state.get_redis_client", lambda *a, **kw: rc), patch.object(
        st, "_now", lambda: T0
    ), patch.object(resolver_mod, "resolve_trending_rows", _counting_resolve):
        r1, r2, r3 = await asyncio.gather(
            get_trending_searches(db=db_session),
            get_trending_searches(db=db_session),
            get_trending_searches(db=db_session),
        )

    assert calls == 1
    assert r1 == r2 == r3
    assert r1["trending"] == [
        {"query": "Boston Celtics", "count": 5},
        {"query": "LAFC", "count": 3},
    ]


@pytest.mark.asyncio
async def test_db_error_serves_last_good_list_and_logs_warning(
    db_session,
    caplog,
) -> None:
    """When a DB error occurs after a good cache existed, serve the last-good
    list (NOT `[]`) and emit one warning log line.
    """
    await _seed_entities(db_session)
    rc = FakeRedis({"los angeles fc`": 9, "lafc": 1, "boston celtics": 2})

    warm = await _call_endpoint(rc, db_session)
    assert warm == [
        {"query": "LAFC", "count": 10},
        {"query": "Boston Celtics", "count": 2},
    ]

    # Simulate 10-minute cache expiry while last_good stays stored in Redis.
    rc.delete(st.TRENDING_RESOLVED_CACHE_KEY)

    class BrokenSession:
        async def execute(self, *args, **kwargs):
            raise RuntimeError("db unavailable")

    with caplog.at_level(logging.WARNING, logger="app.routes.events"):
        fallback = await _call_endpoint(rc, BrokenSession())

    assert fallback == warm
    assert len(caplog.records) == 1
    assert "last good" in caplog.records[0].getMessage().lower()


def test_read_window_for_warmer_remains_uncollapsed() -> None:
    """`typeahead_warmer.resolve_head` still reads uncollapsed raw window rows."""
    rc = FakeRedis({"sta": 2, "stanford": 2, "lafc": 5})
    with patch.object(st, "_now", lambda: T0):
        raw_window = st.read_window(rc, 40)
    assert raw_window[0] == ("lafc", 5.0)
    assert {q for q, _ in raw_window} == {"lafc", "sta", "stanford"}


@pytest.mark.asyncio
async def test_empty_window_preserves_last_good_list(
    db_session,
) -> None:
    """Fault 6: after a good list is stored, a window where nothing resolves
    leaves `TRENDING_RESOLVED_LAST_GOOD_KEY` untouched rather than overwriting it.
    """
    await _seed_entities(db_session)
    rc = FakeRedis({"boston celtics": 4, "lafc": 2})

    warm = await _call_endpoint(rc, db_session)
    assert warm == [
        {"query": "Boston Celtics", "count": 4},
        {"query": "LAFC", "count": 2},
    ]

    # Expire the 10-minute fresh cache and clear buckets so the next window resolves to [].
    rc.delete(st.TRENDING_RESOLVED_CACHE_KEY)
    rc._buckets.clear()

    empty_now = await _call_endpoint(rc, db_session)
    assert empty_now == []
    assert st.read_last_good_trending(rc) == warm


@pytest.mark.asyncio
async def test_held_redis_lock_serves_last_good_without_calling_resolver(
    db_session,
) -> None:
    """Fault 8: if a second process already holds the Redis refresh lock,
    the endpoint serves the last-good list without calling the resolver.
    """
    await _seed_entities(db_session)
    shared_kv: dict[str, str | bytes] = {}
    rc_proc1 = FakeRedis({"boston celtics": 4, "lafc": 2})
    rc_proc1._kv = shared_kv
    warm = await _call_endpoint(rc_proc1, db_session)

    # Cache expired; process 1 acquires and holds the distributed lock.
    rc_proc1.delete(st.TRENDING_RESOLVED_CACHE_KEY)
    rc_proc2 = FakeRedis({"boston celtics": 4, "lafc": 2})
    rc_proc2._kv = shared_kv
    assert st.try_acquire_trending_refresh_lock(rc_proc1) is True

    resolver_calls = 0

    async def _fail_if_called(*args, **kwargs):
        nonlocal resolver_calls
        resolver_calls += 1
        raise AssertionError("resolver must not run while another process holds the lock")

    with patch("app.tasks.redis_state.get_redis_client", lambda *a, **kw: rc_proc2), patch.object(
        st, "_now", lambda: T0
    ), patch.object(resolver_mod, "resolve_trending_rows", _fail_if_called):
        payload = await get_trending_searches(db=db_session)

    assert resolver_calls == 0
    assert payload == {"trending": warm}


@pytest.mark.asyncio
async def test_cache_write_failure_logs_one_warning_line(
    db_session,
    caplog,
) -> None:
    """When Redis fails while storing the resolved cache, log one warning line
    and still return the freshly resolved five.
    """
    await _seed_entities(db_session)

    class WriteFailingRedis(FakeRedis):
        def setex(self, key: str, seconds: int, value: str | bytes) -> bool:
            raise RuntimeError("redis write timeout")

    rc = WriteFailingRedis({"boston celtics": 4, "lafc": 2})
    with caplog.at_level(logging.WARNING, logger="app.utils.search_trending"):
        served = await _call_endpoint(rc, db_session)

    assert served == [
        {"query": "Boston Celtics", "count": 4},
        {"query": "LAFC", "count": 2},
    ]
    assert len(caplog.records) == 1
    assert "write" in caplog.records[0].getMessage().lower()
