"""#1911 parity — the sentinel's events PUBLISHED aggregate is the curve's own admission.

PILLAR: TRUTH. SHIP: Accuracy alerts describe what the published chart actually
includes, with unproved comparisons explicitly UNKNOWN.

CERT-4150 and Root (2026-10-16) executed the curve's ``events_sql`` beside the
sentinel's ``_EVENTS_MINING_SQL`` over typed rows: a tied non-soccer game and a
terminal 1.0/0.0 price were counted by the sentinel as PUBLISHED (200) while the
curve admits none of them (0), and the alert then claimed "users see it". The
sentinel's published aggregate now carries the curve's two-way admission rule.

This runs BOTH real SQL strings — the curve's extracted from
``precompute_calibration.py`` by AST, never re-typed — over the same rows, in a
read-only transaction, and requires the published n, winners and probability
sum to agree case by case. A future edit to either side that breaks parity is
red here, not discovered from a mis-labelled alert.

Opt-in on ``SEARCH_TEST_DATABASE_URL`` and NAMED IN ``ci.yml``.
"""

from __future__ import annotations

import ast
import os
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run the real-Postgres #1911 events parity gate",
    ),
]

ROOT = Path(__file__).resolve().parents[2]


def _curve_events_sql() -> str:
    """The curve's ``events_sql`` text, taken from the source by AST."""
    src = (ROOT / "app" / "tasks" / "precompute_calibration.py").read_text()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "events_sql" for t in node.targets
        ):
            for inner in ast.walk(node.value):
                if isinstance(inner, ast.Constant) and isinstance(inner.value, str) and "SELECT" in inner.value:
                    return inner.value
    raise AssertionError("events_sql not found in precompute_calibration.py")


def _rows_prefix() -> str:
    return """WITH sports(id, key) AS (
        VALUES (1, 'icehockey_nhl'::text), (2, 'soccer_epl'::text)
    ), events AS (
        SELECT v.* FROM (VALUES (
            CAST(:sport_id AS int), 'completed'::text,
            CAST(:hs AS int), CAST(:aws AS int),
            CAST(:hp AS float), CAST(:ap AS float),
            NULL::float, NULL::float,
            CAST(:commence AS timestamptz), CAST(:period AS text), NULL::jsonb
        )) AS v(sport_id, status, home_score, away_score,
                opening_home_probability, opening_away_probability,
                closing_home_probability, closing_away_probability,
                commence_time, period, box_score_data)
        CROSS JOIN generate_series(1, 100)
    ) """


async def _both(session, **case):
    import importlib

    from app.utils.soccer_three_way import SOCCER_THREE_WAY_PARAMS

    # The MODULE, not `from app.tasks import calibration_sentinel`: the package
    # re-exports a Celery task under that name.
    cs = importlib.import_module("app.tasks.calibration_sentinel")

    params = dict(SOCCER_THREE_WAY_PARAMS, **case)
    await session.execute(text("SET TRANSACTION READ ONLY"))
    scan = (await session.execute(
        text(_rows_prefix() + cs._EVENTS_MINING_SQL.replace("WITH ev AS (", ", ev AS (", 1)),
        params,
    )).mappings().all()
    curve = (await session.execute(text(_rows_prefix() + _curve_events_sql()), params)).mappings().all()
    await session.rollback()
    return scan, curve


def _sum(rows, key):
    return sum(float(r[key] or 0) for r in rows)


@pytest.fixture
async def session():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(DB_URL)
    async with async_sessionmaker(engine)() as s:
        yield s
    await engine.dispose()


def _cases():
    from app.utils.soccer_three_way import SOCCER_THREE_WAY_PARAMS as P

    since = P["soccer_three_way_since"]
    after, before = since + timedelta(days=1), since - timedelta(days=1)
    reg = P["soccer_regulation_period"]
    return [
        # name, sport, home, away, p_home, p_away, commence, period, raw_n, published_n
        ("valid_control", 1, 2, 1, 0.6, 0.4, after, None, 200, 200),
        ("tied_non_soccer", 1, 1, 1, 0.6, 0.4, after, None, 200, 0),
        ("terminal_prices", 1, 2, 1, 1.0, 0.0, after, None, 200, 0),
        ("one_side_terminal", 1, 2, 1, 0.99, 0.0, after, None, 200, 100),
        ("soccer_two_way", 2, 2, 1, 0.6, 0.3, before, None, 200, 0),
        ("soccer_three_way", 2, 1, 1, 0.45, 0.30, after, reg, 300, 300),
    ]


@pytest.mark.parametrize("case", _cases(), ids=lambda c: c[0])
async def test_published_events_are_what_the_curve_admits(session, case):
    name, sport, hs, aws, hp, ap, commence, period, raw_n, published_n = case
    scan, curve = await _both(
        session, sport_id=sport, hs=hs, aws=aws, hp=hp, ap=ap,
        commence=commence, period=period,
    )
    assert int(_sum(scan, "n")) == raw_n, (name, "raw accounting is unchanged")
    assert int(_sum(curve, "n")) == published_n, (name, "the curve's own count")
    assert int(_sum(scan, "pub_n")) == published_n, (name, scan)
    assert int(_sum(scan, "pub_winners")) == int(_sum(curve, "winners")), name
    assert _sum(scan, "pub_sum_prob") == pytest.approx(_sum(curve, "sum_prob")), name


async def test_the_union_coverage_is_unchanged_by_the_parity_rule(session):
    """Raw mining and the union coverage stay as they were: a tie is not a new
    known exclusion class, only a row the published aggregate does not hold."""
    scan, _ = await _both(
        session, sport_id=1, hs=1, aws=1, hp=0.6, ap=0.4,
        commence=_cases()[0][6], period=None,
    )
    assert int(_sum(scan, "any_known_n")) == 0 and int(_sum(scan, "soccer_2way_n")) == 0


class TestPublishedGateFuturesParity12492_12611:
    """Real-Postgres parity for #12492 + #12611 against `_calibration_population_ctes()`."""

    @staticmethod
    async def _seed_binary_markets(
        session,
        *,
        start_market_id: int,
        count: int,
        category: str,
        external_prefix: str,
        resolution_source: str | None,
        yes_bid: float,
        yes_ask: float,
        last_price: float | None,
        winner_count_first_n: int,
        no_winner_all_false: bool = False,
        ungraded_outcomes: bool = False,
        outcome_a_prob: float = 0.80,
        outcome_b_prob: float = 0.15,
    ) -> int:
        from datetime import datetime, timezone
        from sqlalchemy import insert

        from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

        now_naive = (datetime.now(timezone.utc) - timedelta(days=5)).replace(tzinfo=None)
        markets = []
        outcomes = []
        snapshots = []
        oid = start_market_id * 10

        for idx in range(count):
            mid = start_market_id + idx
            markets.append(
                {
                    "id": mid,
                    "external_id": f"{external_prefix}-{mid}",
                    "name": f"{external_prefix} {mid}",
                    "source": "kalshi",
                    "status": "resolved",
                    "category": category,
                    "llm_sport_category": category,
                    "mutually_exclusive": True,
                    "market_type": "binary",
                    "volume": 100.0,
                    "created_at": now_naive,
                }
            )
            a_win = None if ungraded_outcomes else (False if no_winner_all_false else idx < winner_count_first_n)
            b_win = None if ungraded_outcomes else (False if no_winner_all_false else not a_win)
            oid_a = oid + idx * 2
            oid_b = oid_a + 1
            outcomes.append(
                {
                    "id": oid_a,
                    "market_id": mid,
                    "external_id": f"{external_prefix}-out-{oid_a}",
                    "name": "Yes",
                    "opening_probability": outcome_a_prob,
                    "calibration_probability": outcome_a_prob,
                    "is_winner": a_win,
                    "resolution_source": resolution_source,
                    "volume": 50.0,
                }
            )
            outcomes.append(
                {
                    "id": oid_b,
                    "market_id": mid,
                    "external_id": f"{external_prefix}-out-{oid_b}",
                    "name": "No",
                    "opening_probability": outcome_b_prob,
                    "calibration_probability": outcome_b_prob,
                    "is_winner": b_win,
                    "resolution_source": resolution_source,
                    "volume": 50.0,
                }
            )
            for out_id, prob in ((oid_a, outcome_a_prob), (oid_b, outcome_b_prob)):
                snapshots.append(
                    {
                        "outcome_id": out_id,
                        "bookmaker": "kalshi",
                        "probability": prob,
                        "yes_bid": yes_bid,
                        "yes_ask": yes_ask,
                        "last_price": last_price,
                        "reading_count": 1,
                        "captured_at": now_naive,
                    }
                )

        if markets:
            await session.execute(insert(FuturesMarket), markets)
            await session.execute(insert(FuturesOutcome), outcomes)
            await session.execute(insert(FuturesOddsSnapshot), snapshots)
        return start_market_id + count

    @staticmethod
    @pytest.fixture
    async def isolated_env(monkeypatch):
        import contextlib
        import importlib
        import uuid
        from types import SimpleNamespace
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        import app.services.durable_snapshots as durable_snapshots
        import app.utils.durable_state as durable_state
        from app.models.models import Base

        cs = importlib.import_module("app.tasks.calibration_sentinel")
        schema = f"sentinel_12492_{uuid.uuid4().hex[:10]}"
        pg_compat_tables = [
            tbl
            for tbl in Base.metadata.sorted_tables
            if not any(
                (idx.dialect_options.get("postgresql") or {}).get("nulls_not_distinct")
                for idx in tbl.indexes
            )
        ]
        engine = create_async_engine(DB_URL)
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn, tables=pg_compat_tables
                )
            )

        Session = async_sessionmaker(engine, expire_on_commit=False)

        @contextlib.asynccontextmanager
        async def _task_sess():
            async with Session() as s:
                await s.execute(text(f"SET search_path TO {schema}"))
                yield s

        async def _no_capture(session, prev):
            return {"findings": []}

        async def _publish(**kwargs):
            return {"durable": "ok", "volatile": "ok"}

        monkeypatch.setattr(cs, "_load_overrides", lambda: None)
        monkeypatch.setattr(cs, "get_task_session", _task_sess)
        monkeypatch.setattr(cs, "_read_capture_baseline", lambda: None)
        monkeypatch.setattr(cs, "_write_capture_baseline", lambda snap: None)
        monkeypatch.setattr(cs, "_mine_capture_cohorts", _no_capture)
        monkeypatch.setattr(durable_snapshots, "publish_sentinel_evidence", _publish)
        monkeypatch.setattr(
            durable_state,
            "evaluate_publication",
            lambda **kw: SimpleNamespace(raise_if_failed=lambda label: None),
        )
        try:
            yield Session, schema, cs
        finally:
            async with engine.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await engine.dispose()

    @staticmethod
    async def _run_with_schema(monkeypatch, cs):
        filed: list[dict] = []

        def _file(cohort, explained_by, coverage):
            filed.append(cohort)
            return {"fingerprint": cohort["fingerprint"], "action": "filed"}

        monkeypatch.setattr(cs, "file_cohort_issue", _file)
        stats = await cs._run_calibration_sentinel(publish_bar=1000)
        return stats, filed

    async def test_kxwtih_empty_writer_bar_no_winner_and_energy_24_do_not_file(
        self, isolated_env, monkeypatch
    ):
        Session, schema, cs = isolated_env
        async with Session() as s:
            await s.execute(text(f"SET search_path TO {schema}"))
            nxt = await self._seed_binary_markets(
                s,
                start_market_id=100,
                count=150,
                category="energy",
                external_prefix="KXWTIH-26DEC",
                resolution_source="api_settlement",
                yes_bid=0.0,
                yes_ask=0.99,
                last_price=None,
                winner_count_first_n=30,
                outcome_a_prob=0.92,
                outcome_b_prob=0.08,
            )
            nxt = await self._seed_binary_markets(
                s,
                start_market_id=nxt,
                count=24,
                category="energy",
                external_prefix="KXENERGYLIVE-26DEC",
                resolution_source="api_settlement",
                yes_bid=0.79,
                yes_ask=0.81,
                last_price=0.80,
                winner_count_first_n=4,
            )
            nxt = await self._seed_binary_markets(
                s,
                start_market_id=nxt,
                count=150,
                category="weather",
                external_prefix="KXNOWINNER-26DEC",
                resolution_source="api_settlement",
                yes_bid=0.79,
                yes_ask=0.81,
                last_price=0.80,
                winner_count_first_n=0,
                no_winner_all_false=True,
                outcome_a_prob=0.92,
                outcome_b_prob=0.08,
            )
            await self._seed_binary_markets(
                s,
                start_market_id=nxt,
                count=150,
                category="tech",
                external_prefix="KXCLEANRES-26DEC",
                resolution_source="clean_resolution",
                yes_bid=0.79,
                yes_ask=0.81,
                last_price=0.80,
                winner_count_first_n=30,
                ungraded_outcomes=True,
                outcome_a_prob=0.92,
                outcome_b_prob=0.08,
            )
            await s.commit()
            await s.execute(
                text("ANALYZE futures_markets, futures_outcomes, futures_odds_snapshots")
            )
            await s.commit()

        stats, filed = await self._run_with_schema(monkeypatch, cs)
        assert stats["flagged"] > 0
        assert filed == []
        assert all(
            f["disposition"] == cs.DISP_UNPUBLISHED for f in stats["findings"]
        )
        energy_cat = [
            f
            for f in stats["findings"]
            if f["dims"] == {"provenance": "futures", "category": "energy"}
        ]
        assert energy_cat and energy_cat[0]["published_n"] == 24
        assert energy_cat[0]["published_cell_n"] == 24

    async def test_published_politics_break_matches_cte_and_files_while_healthy_curve_suppresses(
        self, isolated_env, monkeypatch
    ):
        from app.tasks.precompute_calibration import (
            _calibration_population_ctes,
            _compute_horizon_mce,
        )

        Session, schema, cs = isolated_env
        async with Session() as s:
            await s.execute(text(f"SET search_path TO {schema}"))
            await self._seed_binary_markets(
                s,
                start_market_id=2000,
                count=1050,
                category="politics",
                external_prefix="KXPOLBREAK-26DEC",
                resolution_source="api_settlement",
                yes_bid=0.79,
                yes_ask=0.81,
                last_price=0.80,
                winner_count_first_n=420,
            )
            await s.commit()
            await s.execute(
                text("ANALYZE futures_markets, futures_outcomes, futures_odds_snapshots")
            )
            await s.commit()

            direct_rows = (
                await s.execute(
                    text(
                        "WITH "
                        + _calibration_population_ctes()
                        + """
                        SELECT
                            LEAST(FLOOR(adj_opening_probability * 10)::int, 9) AS bucket,
                            COUNT(*) AS n,
                            SUM(CASE WHEN is_winner THEN 1 ELSE 0 END) AS winners,
                            SUM(adj_opening_probability::float) AS sum_prob
                        FROM deduped
                        WHERE category = 'politics'
                        GROUP BY 1
                        ORDER BY 1
                        """
                    )
                )
            ).mappings().all()

        direct_n = sum(r["n"] for r in direct_rows)
        assert direct_n == 1050
        direct_mce = _compute_horizon_mce([dict(r) for r in direct_rows], weighted=True)
        stats, filed = await self._run_with_schema(monkeypatch, cs)
        assert filed
        assert all(f["disposition"] == cs.DISP_REAL_BREAK for f in filed)
        pol_filed = [
            f
            for f in filed
            if f["dims"] == {"provenance": "futures", "category": "politics"}
        ]
        assert len(pol_filed) == 1
        assert pol_filed[0]["published_n"] == 1050
        assert pol_filed[0]["published_cell_n"] == 1050
        assert pol_filed[0]["published_mce"] == direct_mce

        async with Session() as s:
            await s.execute(text(f"SET search_path TO {schema}"))
            await s.execute(text("TRUNCATE futures_odds_snapshots, futures_outcomes, futures_markets CASCADE"))
            nxt = await self._seed_binary_markets(
                s,
                start_market_id=5000,
                count=1050,
                category="politics",
                external_prefix="KXPOLOK-26DEC",
                resolution_source="api_settlement",
                yes_bid=0.79,
                yes_ask=0.81,
                last_price=0.80,
                winner_count_first_n=840,
            )
            await self._seed_binary_markets(
                s,
                start_market_id=nxt,
                count=400,
                category="politics",
                external_prefix="KXPOLBADBOOK-26DEC",
                resolution_source="api_settlement",
                yes_bid=0.0,
                yes_ask=0.99,
                last_price=None,
                winner_count_first_n=40,
            )
            await s.commit()
            await s.execute(
                text("ANALYZE futures_markets, futures_outcomes, futures_odds_snapshots")
            )
            await s.commit()

        healthy_stats, healthy_filed = await self._run_with_schema(monkeypatch, cs)
        assert healthy_stats["flagged"] > 0
        assert healthy_filed == []
        pol = [
            f
            for f in healthy_stats["findings"]
            if f["dims"] == {"provenance": "futures", "category": "politics"}
        ]
        assert pol and pol[0]["disposition"] == cs.DISP_EXCLUSION_WORKING
        assert pol[0]["published_n"] == 1050
