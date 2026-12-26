"""#10090: the Discover enrichment tasks never hold a transaction open across an LLM call.

WHAT PRODUCTION RECORDED
------------------------
Speed's read-only lock watch (``artifacts/10090-closure-board-20261028/
holder-watch/watch-20261029T0007Z.out``, polls 1145-1192, 00:54-00:56Z on
2026-10-29) caught pid 2702342 ``idle in transaction`` for 126 s -> 238 s, its
last statement ``UPDATE futures_markets SET story_key = $1 WHERE id = $2``.
Behind it waited ``SELECT events.win_probability_sources FROM events WHERE
events.id = $1 FOR UPDATE`` (a prediction-market JSONB writer), and behind that
an ``UPDATE futures_markets SET market_metadata=...`` whose own transaction aged
85 -> 106 s.

That statement is ``enrich_cu_v2_profiles``'s second UPDATE of a market. The
task wrote every market's profile inside ONE write transaction and committed
once at the end, with a blocking LLM call (up to 125 of them) between writes.

WHY AN UPDATE OF ``story_key`` LOCKS A GAME'S ``events`` ROW
-----------------------------------------------------------
Postgres skips the foreign-key check on an UPDATE that leaves the key unchanged,
EXCEPT when the old row version was written by the current transaction
(``RI_FKey_fk_upd_check_required``). The first UPDATE (``market_metadata``)
wrote that version, so the second UPDATE (``story_key``) runs the FK check on
``futures_markets.event_id`` and takes ``FOR KEY SHARE`` on the referenced
``events`` row until commit. ``FOR KEY SHARE`` conflicts with ``FOR UPDATE``.
``test_a_second_update_of_the_same_market_in_one_transaction_key_shares_its_event``
pins that on the real server, so the fix's single statement is shown to matter
and not merely asserted.

WHAT THIS FILE DRIVES
---------------------
The real ``enrich_cu_v2_profiles`` and ``enrich_discover_llm_metadata`` over real
rows: one live game, two open markets linked to it. The LLM is a stub. Its call
for the SECOND market is the moment production was in (the task between
markets, waiting on the model), and from there it probes the server on a
separate connection:

* ``FOR UPDATE NOWAIT`` on the game's ``events`` row (the prediction-market
  writers' lock),
* ``FOR UPDATE NOWAIT`` on the first market's ``futures_markets`` row,
* whether the first market's write is already visible to another session, and
* whether any session of the task is ``idle in transaction``.

On the parent, CU v2's probe is red: the game row is held by the FK check, the
first market's row is held, its write is invisible, and its sessions are idle in
a transaction. The Discover metadata task's reads stay open across the call.
With the fix every probe is free, and the CU v2 arm then checks both markets
were written in full, so a free row cannot come from a run that wrote less.

The CU v2 failure arm is the one behaviour that moves on purpose: on the
parent, a failed LLM call rolled back the whole batch, discarding every market
already written. The market is now the transaction unit, so the failure rolls
back only its own market.

THE SAME SHAPE IN THE OTHER ENRICH LOOPS
----------------------------------------
At 00:58Z the same watch caught pid 2702791 idle in transaction 171.9 s, last
statement ``UPDATE futures_markets SET image_url=..., image_width=...,
image_height=..., updated_at=now() WHERE futures_markets.id = $4``, blocking a
market writer. ``enrich_market_images`` (a Pexels request per market),
``enrich_market_hooks`` and ``enrich_snippet_angles`` (an LLM call per market)
each wrote every market in one transaction committed at the end, so each row
written stayed locked across every later market's outside call. Their arms
below probe from the second market's call, the same way. These writes do not
touch ``event_id`` and are each the first UPDATE of their row, so the game row
is free on the parent too; the first market's row is the one that was held.
(``evaluate_discover_with_llm`` makes one call, before any write, and commits
once after it: nothing is written across a call, so it is unchanged.)
"""

import contextlib
import json
import os
import random
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres #10090 enrichment "
            "transaction gate (CI job `search-recall` provides one)"
        ),
    ),
]

APP_NAME = "enrich-10090-pg-gate"
SPORT_KEY = "americanfootball_nfl"
SPORT_ID = 1009081
EVENT_ID = 1009082
TEAM_IDS = (1009083, 1009084)
MARKET_IDS = (1009085, 1009086)
SOCCER_SPORT_IDS = (1009087, 1009088, 1009089)
M1, M2 = MARKET_IDS
#: Far above anything another file seeds, so both enrichers pick these two first.
VOLUME = 9.0e15
STORY_KEY = "story:enrich_10090_gate"


@pytest.fixture
async def pg_engine():
    """Real schema with ``checkfirst``; only this file's id block is removed."""
    from sqlalchemy.ext.asyncio import create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.services.database import Base

    tables = [
        Base.metadata.tables[name]
        for name in (
            "sports", "teams", "venues", "events", "futures_markets",
            "futures_outcomes", "entities", "entity_aliases", "team_identity_mapping",
        )
    ]
    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables, checkfirst=True)
        # Production has this column (migration ``c852a0story01``); the ORM model
        # does not map it, so ``create_all`` never makes it. CU v2 writes it with
        # Core SQL, and that write is the statement this file is about.
        await conn.execute(text(
            "ALTER TABLE futures_markets ADD COLUMN IF NOT EXISTS story_key VARCHAR(300)"
        ))
        await _clear(conn)
        await _seed(conn)
    yield engine
    async with engine.begin() as conn:
        await _clear(conn)
    await engine.dispose()


async def _clear(conn):
    ids = list(MARKET_IDS)
    await conn.execute(text("DELETE FROM futures_outcomes WHERE market_id = ANY(:ids)"), {"ids": ids})
    await conn.execute(text("DELETE FROM futures_markets WHERE id = ANY(:ids)"), {"ids": ids})
    await conn.execute(text("DELETE FROM events WHERE id = :i"), {"i": EVENT_ID})
    await conn.execute(text("DELETE FROM teams WHERE id = ANY(:ids)"), {"ids": list(TEAM_IDS)})
    await conn.execute(
        text("DELETE FROM sports WHERE id = ANY(:ids)"),
        {"ids": [SPORT_ID, *SOCCER_SPORT_IDS]},
    )


async def _seed(conn):
    """One live NFL game and two open Polymarket markets linked to it.

    ``sports`` is reused by key when a sibling step already created it (the
    shared CI database keeps other files' rows).
    """
    sport_id = (
        await conn.execute(text("SELECT id FROM sports WHERE key = :k"), {"k": SPORT_KEY})
    ).scalar_one_or_none()
    if sport_id is None:
        await conn.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, :k, :k, true)"),
            {"i": SPORT_ID, "k": SPORT_KEY},
        )
        sport_id = SPORT_ID
    home_id, away_id = TEAM_IDS
    for team_id, name in ((home_id, "Atlanta Falcons 10090e"), (away_id, "Baltimore Ravens 10090e")):
        await conn.execute(
            text("INSERT INTO teams (id, sport_id, name) VALUES (:i, :s, :n)"),
            {"i": team_id, "s": sport_id, "n": name},
        )
    await conn.execute(
        text(
            "INSERT INTO events (id, sport_id, external_id, home_team_id, away_team_id, "
            "home_team_name, away_team_name, commence_time, status) "
            "VALUES (:i, :s, :x, :ht, :at, :h, :a, :c, 'live')"
        ),
        {
            "i": EVENT_ID, "s": sport_id, "x": f"enrich-10090-pg-{EVENT_ID}",
            "ht": home_id, "at": away_id, "h": "Atlanta Falcons 10090e",
            "a": "Baltimore Ravens 10090e",
            "c": datetime.now(timezone.utc) - timedelta(minutes=30),
        },
    )
    for n, market_id in enumerate(MARKET_IDS):
        await conn.execute(
            text(
                "INSERT INTO futures_markets (id, sport_id, event_id, source, external_id, "
                "name, category, llm_sport_category, mutually_exclusive, status, "
                "volume_24h, market_metadata) "
                "VALUES (:i, :s, :e, 'polymarket', :x, :n, 'game', 'football', true, "
                "'open', :v, '{}'::jsonb)"
            ),
            {"i": market_id, "s": sport_id, "e": EVENT_ID, "x": f"pm-enrich-10090-{market_id}",
             "n": f"Falcons vs Ravens 10090e market {n}", "v": VOLUME - n},
        )
        await conn.execute(
            text(
                "INSERT INTO futures_outcomes (market_id, external_id, name, current_probability, rank) "
                "VALUES (:m, :x1, 'Falcons', 0.6, 1), (:m, :x2, 'Ravens', 0.4, 2)"
            ),
            {"m": market_id, "x1": f"{market_id}-falcons", "x2": f"{market_id}-ravens"},
        )


# ---------------------------------------------------------------------------
# The task's sessions: the real AsyncSession shape of ``get_task_session``
# (fresh engine, ``expire_on_commit=False``, commit on exit, dispose always),
# on the test database and tagged so the probe can find them.
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _tagged_task_session():
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    engine = create_async_engine(
        DB_URL, connect_args={"server_settings": {"application_name": APP_NAME}}
    )
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    finally:
        await engine.dispose()


def _probe():
    """What another session sees right now. Synchronous, like the LLM call it runs inside."""
    import psycopg2
    from psycopg2 import errors

    dsn = DB_URL.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = psycopg2.connect(dsn)
    try:
        out = {}
        with conn.cursor() as cur:
            for name, sql, arg in (
                ("event_row", "SELECT win_probability_sources FROM events WHERE id = %s FOR UPDATE NOWAIT", EVENT_ID),
                ("first_market_row", "SELECT 1 FROM futures_markets WHERE id = %s FOR UPDATE NOWAIT", M1),
            ):
                try:
                    cur.execute(sql, (arg,))
                    out[name] = "free"
                except errors.LockNotAvailable:
                    out[name] = "held"
                conn.rollback()
            cur.execute(
                "SELECT market_metadata, image_url, hook_description FROM futures_markets WHERE id = %s",
                (M1,),
            )
            metadata, image_url, hook = cur.fetchone()
            out["first_market_metadata"] = metadata or {}
            out["first_market_image_url"] = image_url
            out["first_market_hook"] = hook
            cur.execute(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE application_name = %s AND state LIKE 'idle in transaction%%'",
                (APP_NAME,),
            )
            out["idle_in_transaction"] = cur.fetchone()[0]
            conn.rollback()
        return out
    finally:
        conn.close()


def _cu_payload():
    return {
        "topic": "sports", "subtopic": "football",
        # A mention, so CU v2's grounding session really reads (and opens a
        # transaction) for the first market.
        "entities": [{"name": "Atlanta Falcons 10090e", "type": "team"}],
        "geography": "us", "story_key": STORY_KEY, "series_key": None,
        "temporal": "event_tied", "event_date": None, "recurrence": "one_off",
        "stakes": 2, "breadth": 3, "oddity": 1, "arc": None, "hook_facts": [],
        "junk_flags": [], "confidence": 0.9, "frame": None,
    }


def _discover_payload():
    return {
        "topic": "sports", "subtopic": "football", "entities": ["Falcons"],
        "archetype": "game", "audience_scope": "mainstream", "salience_score": 4,
        "junk_flags": [], "comparison_axes": ["sports"], "why_interesting": "live game",
    }


class _LLMStub:
    """``complete_chat_detailed`` stand-in. Probes the server during the 2nd call."""

    def __init__(self, payload, *, fail_on_call=None):
        self.payload = payload
        self.fail_on_call = fail_on_call
        self.calls = 0
        self.probe = None

    def __call__(self, _kind, _client, **_kwargs):
        self.calls += 1
        if self.calls == 2:
            self.probe = _probe()
        if self.calls == self.fail_on_call:
            raise RuntimeError("model timed out")
        return SimpleNamespace(
            response=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(self.payload)))],
                usage=SimpleNamespace(prompt_tokens=900, completion_tokens=260),
            ),
            model="gpt-4o-mini",
            cost_usd=0.0004,
        )


def _install(monkeypatch, stub):
    monkeypatch.setattr("app.tasks.enrich_markets.get_task_session", _tagged_task_session)
    monkeypatch.setattr("app.tasks.enrich_markets.complete_chat_detailed", stub)
    monkeypatch.setattr("app.services.llm._get_client", lambda: object())


async def _rows(engine):
    async with engine.connect() as conn:
        rows = (await conn.execute(
            text("SELECT id, story_key, market_metadata FROM futures_markets WHERE id = ANY(:ids) ORDER BY id"),
            {"ids": list(MARKET_IDS)},
        )).mappings().all()
    return {r["id"]: dict(r) for r in rows}


# ---------------------------------------------------------------------------
# The mechanism, on the real server
# ---------------------------------------------------------------------------


async def test_a_second_update_of_the_same_market_in_one_transaction_key_shares_its_event(pg_engine):
    """Two UPDATEs of one market in one transaction lock its game row; one UPDATE does not."""
    async with pg_engine.connect() as conn:
        trans = await conn.begin()
        await conn.execute(
            text("UPDATE futures_markets SET market_metadata = '{\"a\": 1}'::jsonb WHERE id = :i"),
            {"i": M1},
        )
        after_first = _probe()["event_row"]
        await conn.execute(text("UPDATE futures_markets SET story_key = :k WHERE id = :i"), {"k": STORY_KEY, "i": M1})
        after_second = _probe()["event_row"]
        await trans.rollback()

        trans = await conn.begin()
        await conn.execute(
            text(
                "UPDATE futures_markets SET market_metadata = '{\"a\": 1}'::jsonb, story_key = :k "
                "WHERE id = :i"
            ),
            {"k": STORY_KEY, "i": M1},
        )
        after_merged = _probe()["event_row"]
        await trans.rollback()

    assert (after_first, after_second, after_merged) == ("free", "held", "free")


# ---------------------------------------------------------------------------
# enrich_cu_v2_profiles
# ---------------------------------------------------------------------------


async def test_cu_v2_holds_nothing_while_it_waits_on_the_next_markets_llm_call(pg_engine, monkeypatch):
    from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY, enrich_cu_v2_profiles

    stub = _LLMStub(_cu_payload())
    _install(monkeypatch, stub)

    stats = await enrich_cu_v2_profiles(limit=2)

    probe = stub.probe
    assert probe is not None, "the stub never reached the second market"
    assert probe["event_row"] == "free", f"the game's events row was locked across the next LLM call: {probe}"
    assert probe["first_market_row"] == "free", f"the first market's row was locked across the next LLM call: {probe}"
    assert probe["idle_in_transaction"] == 0, f"a task session sat idle in a transaction across the LLM call: {probe}"
    assert probe["first_market_metadata"].get(DISCOVER_LLM_METADATA_KEY, {}).get("story_key") == STORY_KEY, (
        f"the first market's profile was not committed before the next LLM call: {probe}"
    )

    assert (stats["processed"], stats["generated"], stats["errors"]) == (2, 2, 0)
    rows = await _rows(pg_engine)
    for market_id in MARKET_IDS:
        assert rows[market_id]["story_key"] == STORY_KEY
        profile = rows[market_id]["market_metadata"][DISCOVER_LLM_METADATA_KEY]
        assert profile["story_key"] == STORY_KEY and profile["schema_version"] == 2


@pytest.mark.parametrize(
    ("start_source", "expected_linked_day"), [("espn", "2026-11-28"), ("kalshi", None)]
)
@pytest.mark.parametrize("unlinked_category", ["football", "politics"])
async def test_cu_v2_grounds_the_linked_day_and_screens_unlinked_payout_copies(
    pg_engine, monkeypatch, start_source, expected_linked_day, unlinked_category
):
    from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY, enrich_cu_v2_profiles

    start = datetime(2026, 11, 29, 0, 30, tzinfo=timezone.utc)
    settlement = datetime(2026, 11, 28, 4, 59, tzinfo=timezone.utc)
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE events SET commence_time = :start, commence_time_source = :source "
                "WHERE id = :event_id"
            ),
            {"start": start, "source": start_source, "event_id": EVENT_ID},
        )
        await conn.execute(
            text("UPDATE futures_markets SET resolution_date = :date WHERE id = ANY(:ids)"),
            {"date": settlement, "ids": list(MARKET_IDS)},
        )
        await conn.execute(
            text(
                "UPDATE futures_markets SET event_id = NULL, llm_sport_category = :category "
                "WHERE id = :id"
            ),
            {"category": unlinked_category, "id": M2},
        )
    payload = {**_cu_payload(), "geography": "global", "event_date": "2026-11-28"}
    _install(monkeypatch, _LLMStub(payload))

    stats = await enrich_cu_v2_profiles(limit=2)

    assert stats["generated"] == 2
    rows = await _rows(pg_engine)
    linked = rows[M1]["market_metadata"][DISCOVER_LLM_METADATA_KEY]
    unlinked = rows[M2]["market_metadata"][DISCOVER_LLM_METADATA_KEY]
    assert linked["event_date"] == expected_linked_day
    assert linked["geography"] == "us"
    assert unlinked["event_date"] is None
    assert unlinked["geography"] == "global"


@pytest.mark.parametrize(
    ("home_key", "away_key", "model_geography", "expected"),
    [
        ("soccer_france_ligue_one", "soccer_germany_bundesliga", "country:FR", "global"),
        ("soccer_other", "soccer_other", "us", None),
        ("soccer_other", "soccer_other", "country:DE", "country:DE"),
    ],
)
async def test_cu_v2_stores_club_and_election_facts_over_the_model(
    pg_engine, monkeypatch, home_key, away_key, model_geography, expected
):
    from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY, enrich_cu_v2_profiles

    async with pg_engine.begin() as conn:
        league_keys = ("soccer_other", "soccer_france_ligue_one", "soccer_germany_bundesliga")
        await conn.execute(
            text(
                "INSERT INTO sports (id, key, name, active) VALUES (:id, :key, :key, true) "
                "ON CONFLICT (key) DO NOTHING"
            ),
            [{"id": sport_id, "key": key} for sport_id, key in zip(SOCCER_SPORT_IDS, league_keys)],
        )
        await conn.execute(
            text("UPDATE events SET sport_id = (SELECT id FROM sports WHERE key = :key) WHERE id = :id"),
            {"key": league_keys[0], "id": EVENT_ID},
        )
        await conn.execute(
            text("UPDATE teams SET sport_id = (SELECT id FROM sports WHERE key = :key) WHERE id = :id"),
            [{"key": key, "id": team_id} for key, team_id in zip((home_key, away_key), TEAM_IDS)],
        )
        await conn.execute(
            text("UPDATE futures_markets SET name = :name WHERE id = :id"),
            {"name": "Total Corners: Over 10.5", "id": M1},
        )
        await conn.execute(
            text(
                "UPDATE futures_markets SET name = :name, event_id = NULL, "
                "llm_sport_category = 'politics' WHERE id = :id"
            ),
            {"name": "Vermont House Orleans-3 winner? (2028)", "id": M2},
        )
    payload = {**_cu_payload(), "geography": model_geography, "event_date": "2028-11-08"}
    _install(monkeypatch, _LLMStub(payload))

    stats = await enrich_cu_v2_profiles(limit=2)

    assert stats["generated"] == 2
    rows = await _rows(pg_engine)
    linked = rows[M1]["market_metadata"][DISCOVER_LLM_METADATA_KEY]
    district = rows[M2]["market_metadata"][DISCOVER_LLM_METADATA_KEY]
    assert linked["geography"] == expected
    assert linked["event_date"] is None
    assert district["geography"] == "local"
    assert district["event_date"] == "2028-11-07"


async def test_cu_v2_write_still_bumps_updated_at(pg_engine, monkeypatch):
    # The merged write goes through a table clause with no `onupdate`, so the
    # `updated_at=now()` the old ORM UPDATE carried must be written by name.
    # Weather staleness, feed candidate order and the cache watermarks read it.
    from app.tasks.enrich_markets import enrich_cu_v2_profiles

    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE futures_markets SET updated_at = :t WHERE id = ANY(:ids)"),
            {"t": old, "ids": list(MARKET_IDS)},
        )
    stub = _LLMStub(_cu_payload())
    _install(monkeypatch, stub)

    stats = await enrich_cu_v2_profiles(limit=2)

    assert stats["generated"] == 2
    async with pg_engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT id, updated_at FROM futures_markets WHERE id = ANY(:ids) ORDER BY id"),
                {"ids": list(MARKET_IDS)},
            )
        ).all()
    assert all(r[1] > old for r in rows), f"CU v2 wrote the profile but left updated_at at {old}: {rows}"


async def test_cu_v2_visits_an_eligible_null_category_and_skips_crypto(pg_engine, monkeypatch):
    from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY, enrich_cu_v2_profiles

    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE futures_markets SET llm_sport_category = :category, volume_24h = :volume WHERE id = :id"),
            [{"category": None, "volume": VOLUME - 1, "id": M1},
             {"category": "crypto", "volume": VOLUME, "id": M2}],
        )
    stub = _LLMStub(_cu_payload())
    _install(monkeypatch, stub)

    await enrich_cu_v2_profiles(limit=1)

    rows = await _rows(pg_engine)
    assert stub.calls == 1
    assert DISCOVER_LLM_METADATA_KEY in rows[M1]["market_metadata"]
    assert DISCOVER_LLM_METADATA_KEY not in rows[M2]["market_metadata"]


async def test_cu_v2_preserves_metadata_changed_while_classifying(pg_engine, monkeypatch):
    from app.tasks import enrich_markets

    async def write_concurrent_metadata(*args, **kwargs):
        async with pg_engine.begin() as conn:
            await conn.execute(
                text("UPDATE futures_markets SET market_metadata = CAST(:metadata AS jsonb) WHERE id = :id"),
                {"metadata": json.dumps({"provider_identity": {"external_id": "new"}}), "id": M1},
            )
        return {}

    stub = _LLMStub(_cu_payload())
    _install(monkeypatch, stub)
    monkeypatch.setattr(enrich_markets, "_resolve_entity_refs", write_concurrent_metadata)

    stats = await enrich_markets.enrich_cu_v2_profiles(limit=1)

    rows = await _rows(pg_engine)
    assert stats["generated"] == 1
    metadata = rows[M1]["market_metadata"]
    assert metadata["provider_identity"] == {"external_id": "new"}
    assert metadata[enrich_markets.DISCOVER_LLM_METADATA_KEY]["subject_ref"].startswith("unresolved:")


#: (rank, name, chance) in the order the prompt must list them: rank, then id.
#: Ranks 2, 5 and none are shared, and the tie at 5 falls across seats 8 and 9.
#: Inside a tie neither the names nor the chances are sorted, so only id fits.
TIED_OPTIONS = [
    (1, "Option G", 0.30), (2, "Option L", 0.11), (2, "Option B", 0.14),
    (4, "Option E", 0.10), (5, "Option J", 0.04), (5, "Option A", 0.07),
    (5, "Option K", 0.02), (5, "Option D", 0.06), (5, "Option H", 0.08),
    (5, "Option C", 0.03), (None, "Option I", 0.01), (None, "Option F", 0.05),
]
TIED_FIRST_ID = 1009100


async def test_cu_v2_shows_the_model_the_same_eight_options_in_any_arrival_order(
    pg_engine, monkeypatch
):
    """#13917: options that share a rank reach the prompt in option-id order.

    The same rows are written in 100 different orders, so the server meets the
    ties in a different physical order each time. The prompt must not notice.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.tasks.enrich_markets import enrich_cu_v2_profiles

    prompts = []
    reply = _LLMStub(_cu_payload())

    def record(kind, client, **kwargs):
        prompts.append(kwargs["messages"][0]["content"].encode())
        reply.calls = 0  # this test has no use for the second-call lock probe
        return reply(kind, client, **kwargs)

    _install(monkeypatch, record)
    # One shared pool in place of a fresh engine per session, for 100 runs.
    monkeypatch.setattr(
        "app.tasks.enrich_markets.get_task_session",
        async_sessionmaker(pg_engine, expire_on_commit=False),
    )
    options = [
        {
            "id": TIED_FIRST_ID + n, "m": M1, "x": f"{M1}-tied-{n}", "name": name,
            "p": chance, "rank": rank,
        }
        for n, (rank, name, chance) in enumerate(TIED_OPTIONS)
    ]
    rng = random.Random(13917)
    for _ in range(100):
        rng.shuffle(options)
        async with pg_engine.begin() as conn:
            await conn.execute(text("DELETE FROM futures_outcomes WHERE market_id = :m"), {"m": M1})
            await conn.execute(
                text(
                    "INSERT INTO futures_outcomes "
                    "(id, market_id, external_id, name, current_probability, rank) "
                    "VALUES (:id, :m, :x, :name, :p, :rank)"
                ),
                options,
            )
            await conn.execute(
                text("UPDATE futures_markets SET market_metadata = '{}'::jsonb WHERE id = :m"),
                {"m": M1},
            )
        assert (await enrich_cu_v2_profiles(limit=1))["generated"] == 1

    shown = [
        [line[2:10] for line in prompt.decode().splitlines() if line.startswith("- Option ")]
        for prompt in prompts
    ]
    wanted = [name for _, name, _ in TIED_OPTIONS[:8]]
    wrong = [names for names in shown if names != wanted]
    assert len(shown) == 100
    assert not wrong, (
        f"{len(wrong)} of 100 arrival orders changed what the model saw; "
        f"{len({frozenset(names) for names in shown})} different sets of eight, e.g. {wrong[0]}"
    )
    assert len(set(prompts)) == 1, "the same market produced prompts that differ in some byte"


async def test_cu_v2_a_failed_llm_call_rolls_back_only_its_own_market(pg_engine, monkeypatch):
    from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY, enrich_cu_v2_profiles

    stub = _LLMStub(_cu_payload(), fail_on_call=2)
    _install(monkeypatch, stub)

    stats = await enrich_cu_v2_profiles(limit=2)

    assert (stats["processed"], stats["generated"], stats["errors"]) == (2, 1, 1)
    rows = await _rows(pg_engine)
    assert rows[M1]["story_key"] == STORY_KEY
    assert DISCOVER_LLM_METADATA_KEY in rows[M1]["market_metadata"]
    assert rows[M2]["story_key"] is None
    assert rows[M2]["market_metadata"] == {}


# ---------------------------------------------------------------------------
# enrich_discover_llm_metadata
#
# #14875 removed the undeclared ``story_key=`` field from the ORM UPDATE of
# ``FuturesMarket`` and added loud verdict reporting so a 0-generated batch
# fails loudly. The probes keep pinning no transaction held across calls, AND
# the test now asserts that both markets' ``market_metadata[DISCOVER_LLM_METADATA_KEY]``
# writes actually persisted and zero errors occurred.
# ---------------------------------------------------------------------------


async def test_discover_metadata_holds_nothing_while_it_waits_on_the_next_markets_llm_call(pg_engine, monkeypatch):
    from app.tasks import enrich_markets
    from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY, enrich_discover_llm_metadata

    async def _served_test_markets(_session, _now):
        # Shared CI DB contains other integration suites' markets; pin served-first
        # ordering directly to this fixture's M1/M2 so real-PG lock probes target them.
        return [M1, M2]

    stub = _LLMStub(_discover_payload())
    _install(monkeypatch, stub)
    monkeypatch.setattr(enrich_markets, "_discover_served_market_ids", _served_test_markets)

    stats = await enrich_discover_llm_metadata(limit=2)

    probe = stub.probe
    assert probe is not None, "the stub never reached the second market"
    assert probe["idle_in_transaction"] == 0, (
        f"the task session sat idle in a transaction across the LLM call: {probe}"
    )
    assert probe["event_row"] == "free", probe
    assert probe["first_market_row"] == "free", probe
    assert (stub.calls, stats["processed"], stats["generated"], stats["errors"]) == (2, 2, 2, 0)
    assert stats["terminal"] == "complete"
    rows = await _rows(pg_engine)
    assert DISCOVER_LLM_METADATA_KEY in rows[M1]["market_metadata"]
    assert DISCOVER_LLM_METADATA_KEY in rows[M2]["market_metadata"]


async def test_discover_metadata_update_rejects_undeclared_model_column_and_reports_failed_verdict(
    pg_engine, monkeypatch
):
    """#14875: undeclared ORM UPDATE columns raise CompileError, and 0-generated batches fail loudly."""
    from sqlalchemy import update
    from sqlalchemy.exc import CompileError

    from app.models.models import FuturesMarket
    from app.tasks import enrich_markets
    from app.tasks.enrich_markets import enrich_discover_llm_metadata
    from app.utils.task_verdict import (
        FAILED,
        TaskFailedVerdictError,
        raise_if_failed_verdict,
        verdict_for,
    )

    with pytest.raises(CompileError, match="Unconsumed column names: story_key"):
        async with pg_engine.begin() as conn:
            await conn.execute(
                update(FuturesMarket)
                .where(FuturesMarket.id == M1)
                .values(story_key="story:undeclared_test")
            )

    class _AlwaysFailStub:
        def __init__(self):
            self.calls = 0

        def __call__(self, _kind, _client, **_kwargs):
            self.calls += 1
            raise RuntimeError("simulated enrichment failure")

    async def _served_test_markets(_session, _now):
        return [M1, M2]

    stub = _AlwaysFailStub()
    _install(monkeypatch, stub)
    monkeypatch.setattr(enrich_markets, "_discover_served_market_ids", _served_test_markets)

    stats = await enrich_discover_llm_metadata(limit=2)

    assert (stub.calls, stats["processed"], stats["generated"], stats["errors"]) == (2, 2, 0, 2)
    assert stats["terminal"] == "failed"
    assert stats["reason"] == "zero_generated"
    assert verdict_for("enrich_discover_llm", stats).verdict == FAILED
    with pytest.raises(TaskFailedVerdictError):
        raise_if_failed_verdict("enrich_discover_llm", stats)
    rows = await _rows(pg_engine)
    assert rows[M1]["market_metadata"] == {}
    assert rows[M2]["market_metadata"] == {}


# ---------------------------------------------------------------------------
# enrich_market_images, enrich_market_hooks, enrich_snippet_angles
# ---------------------------------------------------------------------------

PEXELS_URL = "https://images.pexels.com/photos/10090/pexels-photo-10090.jpeg"
HOOK = "The Falcons host the Ravens tonight."
SNIPPET = "Falcons lead the Ravens"


def _assert_nothing_held(probe):
    assert probe, "the stub never reached the second market"
    assert probe["first_market_row"] == "free", f"the first market's row was locked across the next outside call: {probe}"
    assert probe["idle_in_transaction"] == 0, f"the task session sat idle in a transaction across the outside call: {probe}"
    assert probe["event_row"] == "free", probe


async def test_images_hold_nothing_while_they_wait_on_the_next_markets_pexels_request(pg_engine, monkeypatch):
    from app.tasks import enrich_markets

    queries, probe = [], {}

    async def _fetch(query, *, market_id=None, exclude_people=False):
        _ = (market_id, exclude_people)
        queries.append(query)
        if len(queries) == 2:
            probe.update(_probe())
        return PEXELS_URL, 1200, 800

    monkeypatch.setattr(enrich_markets, "get_task_session", _tagged_task_session)
    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "pexels-10090-gate")
    monkeypatch.setattr(enrich_markets, "_fetch_pexels_image", _fetch)

    stats = await enrich_markets.enrich_market_images(limit=2)

    _assert_nothing_held(probe)
    assert probe["first_market_image_url"] is not None, (
        f"the first market's picture was not committed before the next request: {probe}"
    )
    assert (len(queries), stats["found"], stats["errors"]) == (2, 2, 0)
    async with pg_engine.connect() as conn:
        urls = (await conn.execute(
            text("SELECT image_url FROM futures_markets WHERE id = ANY(:ids)"), {"ids": list(MARKET_IDS)}
        )).scalars().all()
    assert len(urls) == 2 and all(urls)


async def test_hooks_hold_nothing_while_they_wait_on_the_next_markets_llm_call(pg_engine, monkeypatch):
    from app.tasks import enrich_markets

    # The hook queue only asks about a fixture that has not started, and ranks
    # Discover's feed categories first; both markets are made eligible and first.
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE events SET status = 'scheduled', commence_time = :c WHERE id = :i"),
            {"c": datetime.now(timezone.utc) + timedelta(hours=3), "i": EVENT_ID},
        )
        await conn.execute(
            text("UPDATE futures_markets SET llm_sport_category = 'politics' WHERE id = ANY(:ids)"),
            {"ids": list(MARKET_IDS)},
        )

    calls, probe = [], {}

    def _chat(_kind, _client, **kwargs):
        calls.append(kwargs["messages"][0]["content"])
        if len(calls) == 2:
            probe.update(_probe())
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=HOOK))])

    monkeypatch.setattr(enrich_markets, "get_task_session", _tagged_task_session)
    monkeypatch.setattr(enrich_markets, "complete_chat", _chat)
    monkeypatch.setattr("app.services.llm._get_client", lambda: object())

    stats = await enrich_markets.enrich_market_hooks(limit=2)

    _assert_nothing_held(probe)
    assert probe["first_market_hook"] == HOOK, f"the first market's hook was not committed before the next call: {probe}"
    assert (len(calls), stats["generated"], stats["errors"]) == (2, 2, 0)
    async with pg_engine.connect() as conn:
        hooks = (await conn.execute(
            text("SELECT hook_description FROM futures_markets WHERE id = ANY(:ids)"), {"ids": list(MARKET_IDS)}
        )).scalars().all()
    assert sorted(hooks) == [HOOK, HOOK]


async def test_snippets_hold_nothing_while_they_wait_on_the_next_markets_llm_call(pg_engine, monkeypatch):
    from app.tasks import enrich_markets

    calls, probe = [], {}

    async def _rephrase(market_name, raw_snippet, angle_type):
        calls.append(market_name)
        if len(calls) == 2:
            probe.update(_probe())
        return SNIPPET

    monkeypatch.setattr(enrich_markets, "get_task_session", _tagged_task_session)
    monkeypatch.setattr(enrich_markets, "_llm_rephrase_snippet", _rephrase)
    # An angle for every market, so each one reaches the call.
    monkeypatch.setattr(
        "app.utils.snippet_angles.select_angle",
        lambda ctx: SimpleNamespace(angle_type="leader", template="Falcons are favoured"),
    )

    stats = await enrich_markets.enrich_snippet_angles(limit=2)

    _assert_nothing_held(probe)
    assert probe["first_market_metadata"].get("snippet_v2", {}).get("snippet_text") == SNIPPET, (
        f"the first market's snippet was not committed before the next call: {probe}"
    )
    assert (len(calls), stats["processed"], stats["angles_found"], stats["errors"]) == (2, 2, 2, 0)
    rows = await _rows(pg_engine)
    assert all(rows[m]["market_metadata"]["snippet_v2"]["snippet_text"] == SNIPPET for m in MARKET_IDS)


# ---------------------------------------------------------------------------
# #11727: every job writes its own keys only
#
# Hooks, Discover metadata and snippets replaced the whole column with the copy they
# had read before the LLM call. CU v2 merged already (above), but took an array for
# no notes at all.
# ---------------------------------------------------------------------------


def _another_job_saves_a_key():
    """On its own connection, while the model answers for the first market."""
    import psycopg2

    conn = psycopg2.connect(DB_URL.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE futures_markets SET market_metadata = market_metadata || "
                "'{\"saved_meanwhile\": 1}'::jsonb "
                "WHERE id = %s AND jsonb_typeof(market_metadata) = 'object'",
                (M1,),
            )
    finally:
        conn.close()


async def _run_one_market(job, pg_engine, monkeypatch):
    """The real job over the first market. Returns its stats and its own keys."""
    from app.tasks import enrich_markets
    from app.utils.hook_staleness import HOOK_POLICY_METADATA_KEY, HOOK_PROB_METADATA_KEY

    monkeypatch.setattr(enrich_markets, "get_task_session", _tagged_task_session)
    monkeypatch.setattr("app.services.llm._get_client", lambda: object())
    if job == "hooks":
        async with pg_engine.begin() as conn:
            await conn.execute(
                text("UPDATE events SET status = 'scheduled', commence_time = :c WHERE id = :i"),
                {"c": datetime.now(timezone.utc) + timedelta(hours=3), "i": EVENT_ID},
            )
            await conn.execute(
                text("UPDATE futures_markets SET llm_sport_category = 'politics' WHERE id = :i"),
                {"i": M1},
            )

        def _chat(*_args, **_kwargs):
            _another_job_saves_a_key()
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=HOOK))])

        monkeypatch.setattr(enrich_markets, "complete_chat", _chat)
        stats = await enrich_markets.enrich_market_hooks(limit=1)
        return stats, {HOOK_POLICY_METADATA_KEY, HOOK_PROB_METADATA_KEY}
    if job in ("discover", "profiles"):
        reply = _LLMStub(_discover_payload() if job == "discover" else _cu_payload())

        def _detailed(*args, **kwargs):
            _another_job_saves_a_key()
            return reply(*args, **kwargs)

        async def _served(_session, _now):
            return [M1]

        monkeypatch.setattr(enrich_markets, "complete_chat_detailed", _detailed)
        monkeypatch.setattr(enrich_markets, "_discover_served_market_ids", _served)
        if job == "discover":
            stats = await enrich_markets.enrich_discover_llm_metadata(limit=1)
        else:
            profiled = await enrich_markets.enrich_cu_v2_profiles(limit=1)
            stats = {"processed": profiled["generated"], "errors": profiled["errors"]}
        return stats, {enrich_markets.DISCOVER_LLM_METADATA_KEY}

    async def _rephrase(*_args):
        _another_job_saves_a_key()
        return SNIPPET

    monkeypatch.setattr(enrich_markets, "_llm_rephrase_snippet", _rephrase)
    monkeypatch.setattr(
        "app.utils.snippet_angles.select_angle",
        lambda ctx: SimpleNamespace(angle_type="leader", template="Falcons are favoured"),
    )
    return await enrich_markets.enrich_snippet_angles(limit=1), {"snippet_v2"}


@pytest.mark.parametrize("job", ["hooks", "discover", "snippets", "profiles"])
@pytest.mark.parametrize(
    ("stored", "kept"),
    [
        ({"venue": {"id": "a"}}, {"venue": {"id": "a"}, "saved_meanwhile": 1}),
        # #219E: the array a jsonb concat once left keeps the object inside it.
        (
            [None, {"shape": {"kind": "binary"}, "venue": {"id": "a"}}, {"other": 1}],
            {"shape": {"kind": "binary"}, "venue": {"id": "a"}},
        ),
        ([None, 3], {}),
        (None, {}),
    ],
    ids=["object", "array", "array-without-an-object", "json-null"],
)
async def test_a_job_writes_its_own_keys_and_keeps_every_other(
    pg_engine, monkeypatch, job, stored, kept
):
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE futures_markets SET market_metadata = CAST(:m AS jsonb) WHERE id = :i"),
            {"m": json.dumps(stored), "i": M1},
        )

    stats, own = await _run_one_market(job, pg_engine, monkeypatch)

    assert (stats["processed"], stats["errors"]) == (1, 0)
    metadata = (await _rows(pg_engine))[M1]["market_metadata"]
    assert own <= set(metadata)
    assert {key: value for key, value in metadata.items() if key not in own} == kept


# ---------------------------------------------------------------------------
# #16369: three more writers read tied options in option-id order (#13917)
# ---------------------------------------------------------------------------

#: (rank, name, chance) in the order each writer must read them: rank, then id.
#: Three options share first place, and a later tie falls across seats eight and
#: nine, which the Discover metadata writer cuts at. Inside a tie neither the
#: names nor the chances are sorted, so only id fits.
TIED_LEADERS = [
    (1, "Option G", 0.21), (1, "Option K", 0.23), (1, "Option B", 0.19),
    (4, "Option E", 0.11), (4, "Option J", 0.14), (4, "Option A", 0.12),
    (7, "Option H", 0.04), (7, "Option D", 0.06), (7, "Option C", 0.05),
    (None, "Option I", 0.02), (None, "Option F", 0.03),
]
ARRIVALS = 100
#: Extra markets for the comparison writer, which needs eight cards.
CARD_IDS = tuple(range(1009200, 1009206))


@pytest.fixture
async def arrivals(pg_engine, monkeypatch):
    """Yield ``each``: rewrites one market's options in 100 orders, resetting it each time."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.tasks import enrich_markets

    async def _no_wait(_seconds):
        return None

    # One shared pool, and no pause between calls, for 100 runs of a writer.
    monkeypatch.setattr(
        enrich_markets, "get_task_session", async_sessionmaker(pg_engine, expire_on_commit=False)
    )
    monkeypatch.setattr(enrich_markets, "asyncio", SimpleNamespace(sleep=_no_wait))
    monkeypatch.setattr("app.services.llm._get_client", lambda: object())

    async def each(metadata=None):
        options = [
            {
                "id": TIED_FIRST_ID + n, "m": M1, "name": name, "p": chance, "rank": rank,
            }
            for n, (rank, name, chance) in enumerate(TIED_LEADERS)
        ]
        rng = random.Random(16369)
        for _ in range(ARRIVALS):
            rng.shuffle(options)
            # The server may walk the heap or the (market_id, external_id) index,
            # so the external ids follow the arrival order too. Without that, the
            # index hands back id order and a missing tie-break goes unseen.
            for seat, option in enumerate(options):
                option["x"] = f"{M1}-tied-{seat:02}"
            async with pg_engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM futures_outcomes WHERE market_id = :m"), {"m": M1}
                )
                await conn.execute(
                    text(
                        "INSERT INTO futures_outcomes "
                        "(id, market_id, external_id, name, current_probability, rank) "
                        "VALUES (:id, :m, :x, :name, :p, :rank)"
                    ),
                    options,
                )
                await conn.execute(
                    text(
                        "UPDATE futures_markets SET market_metadata = CAST(:md AS jsonb) "
                        "WHERE id = :m"
                    ),
                    {"m": M1, "md": json.dumps(metadata or {})},
                )
            yield
        async with pg_engine.connect() as conn:
            stored = (await conn.execute(
                text("SELECT rank FROM futures_outcomes WHERE market_id = :m ORDER BY id"), {"m": M1}
            )).scalars().all()
        assert stored == [rank for rank, _, _ in TIED_LEADERS], "a stored rank changed"

    return each


def _assert_every_arrival_reads(expected, results):
    wrong = [result for result in results if result != expected]
    assert len(results) == ARRIVALS
    assert not wrong, (
        f"{len(wrong)} of {ARRIVALS} arrival orders changed the result; "
        f"{len(set(map(repr, results)))} different results, e.g. {wrong[0]!r} not {expected!r}"
    )


def _option_names(prompt):
    return re.findall(r"Option [A-K]", prompt)


async def test_hooks_are_about_the_leader_the_card_shows_in_any_arrival_order(
    pg_engine, monkeypatch, arrivals
):
    """The hook writer and the cards must pick one leader, or the hook is hidden (#16369)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.models import FuturesMarket
    from app.tasks import enrich_markets
    from app.utils.hook_staleness import is_hook_stale
    from app.utils.outcome_display import chance_order_key

    # The hook queue only asks about a fixture that has not started, and the card
    # ranks by chance, so the options at rank 1 share one here.
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE events SET status = 'scheduled', commence_time = :c WHERE id = :i"),
            {"c": datetime.now(timezone.utc) + timedelta(hours=3), "i": EVENT_ID},
        )
        await conn.execute(
            text("UPDATE futures_markets SET llm_sport_category = 'politics' WHERE id = :m"),
            {"m": M1},
        )
    prompts, leaders, hidden = [], [], []

    def _chat(_kind, _client, **kwargs):
        prompts.append(kwargs["messages"][0]["content"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=HOOK))])

    monkeypatch.setattr(enrich_markets, "complete_chat", _chat)

    async for _ in arrivals():
        async with pg_engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE futures_outcomes SET current_probability = 0.21 "
                    "WHERE market_id = :m AND rank = 1"
                ),
                {"m": M1},
            )
            await conn.execute(
                text("UPDATE futures_markets SET hook_description = NULL WHERE id = :m"), {"m": M1}
            )
        assert (await enrich_markets.enrich_market_hooks(limit=1))["generated"] == 1
        async with enrich_markets.get_task_session() as session:
            market = (await session.execute(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(FuturesMarket.id == M1)
            )).scalar_one()
        leaders.append(market.hook_leader_at_generation)
        shown = sorted(market.outcomes, key=chance_order_key)[0]
        hidden.append(is_hook_stale(
            hook_description=market.hook_description,
            hook_generated_at=market.hook_generated_at,
            hook_leader_at_generation=market.hook_leader_at_generation,
            current_leader_name=shown.name,
            current_leader_probability=float(shown.current_probability),
            market_metadata=market.market_metadata,
        ))

    _assert_every_arrival_reads("Option G", leaders)
    _assert_every_arrival_reads(False, hidden)
    _assert_every_arrival_reads(
        [name for _, name, _ in TIED_LEADERS[:5]], [_option_names(prompt) for prompt in prompts]
    )


async def test_snippets_feature_the_same_tied_leader_in_any_arrival_order(
    pg_engine, monkeypatch, arrivals
):
    from app.tasks import enrich_markets

    async def _as_written(_market_name, raw_snippet, _angle_type):
        return raw_snippet

    monkeypatch.setattr(enrich_markets, "_llm_rephrase_snippet", _as_written)
    monkeypatch.setattr(
        "app.utils.snippet_angles.select_angle",
        lambda ctx: SimpleNamespace(
            angle_type="leader", template=f"{ctx.outcome_name} leads at {ctx.probability:.2f}"
        ),
    )
    snippets = []

    async for _ in arrivals():
        assert (await enrich_markets.enrich_snippet_angles(limit=1))["angles_found"] == 1
        rows = await _rows(pg_engine)
        snippets.append(rows[M1]["market_metadata"]["snippet_v2"]["snippet_text"])

    _assert_every_arrival_reads("Option G leads at 0.21", snippets)


async def test_discover_metadata_shows_the_same_eight_options_in_any_arrival_order(
    monkeypatch, arrivals
):
    from app.tasks import enrich_markets

    async def _served(_session, _now):
        return [M1]

    prompts = []
    reply = _LLMStub(_discover_payload())

    def _record(kind, client, **kwargs):
        prompts.append(kwargs["messages"][0]["content"])
        reply.calls = 0  # this test has no use for the second-call lock probe
        return reply(kind, client, **kwargs)

    monkeypatch.setattr(enrich_markets, "_discover_served_market_ids", _served)
    monkeypatch.setattr(enrich_markets, "complete_chat_detailed", _record)

    async for _ in arrivals():
        assert (await enrich_markets.enrich_discover_llm_metadata(limit=1))["generated"] == 1

    _assert_every_arrival_reads(
        [name for _, name, _ in TIED_LEADERS[:8]], [_option_names(prompt) for prompt in prompts]
    )
    assert len(set(prompts)) == 1, "the same market produced prompts that differ in some byte"


async def test_comparison_pairs_use_the_same_tied_leader_in_any_arrival_order(
    pg_engine, monkeypatch, arrivals
):
    from app.tasks import enrich_markets

    profile = {
        enrich_markets.DISCOVER_LLM_METADATA_KEY: {
            **_discover_payload(), "schema_version": enrich_markets.DISCOVER_LLM_SCHEMA_VERSION,
        }
    }
    saved = []

    class _Redis:
        async def setex(self, _key, _ttl, value):
            saved.append(value)

        async def aclose(self):
            return None

    prompts = []

    def _chat(_kind, _client, **kwargs):
        prompts.append(kwargs["messages"][0]["content"])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"pairs": []})))]
        )

    monkeypatch.setattr("app.tasks.redis_state.get_async_redis_client", _Redis)
    monkeypatch.setattr(enrich_markets, "complete_chat", _chat)
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE futures_markets SET market_metadata = CAST(:md AS jsonb) WHERE id = :m"),
            {"md": json.dumps(profile), "m": M2},
        )
        await conn.execute(
            text(
                "INSERT INTO futures_markets (id, source, external_id, name, category, "
                "llm_sport_category, mutually_exclusive, status, volume_24h, market_metadata) "
                "VALUES (:i, 'polymarket', :x, :n, 'game', 'football', true, 'open', :v, "
                "CAST(:md AS jsonb))"
            ),
            [
                {"i": i, "x": f"pm-16369-{i}", "n": f"Card {i}", "v": VOLUME - 10 - n,
                 "md": json.dumps(profile)}
                for n, i in enumerate(CARD_IDS)
            ],
        )
    try:
        async for _ in arrivals(profile):
            result = await enrich_markets.generate_discover_comparison_candidates(limit=1)
            assert result.get("errors") is None and result["candidate_cards"] >= 8
    finally:
        async with pg_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM futures_markets WHERE id = ANY(:ids)"), {"ids": list(CARD_IDS)}
            )

    cards = [json.loads(prompt.split("Cards:\n", 1)[1]) for prompt in prompts]
    _assert_every_arrival_reads(
        21, [next(c["leader_probability"] for c in deck if c["id"] == M1) for deck in cards]
    )
    assert len(saved) == ARRIVALS
    assert len(set(prompts)) == 1, "the same markets produced prompts that differ in some byte"
