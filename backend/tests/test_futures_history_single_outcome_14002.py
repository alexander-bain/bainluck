"""Parity and cost-guard tests for single-outcome futures history (#14002)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from time import process_time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from app.routes import futures as futures_route
from app.utils.kalshi_archive_reader import ArchiveHistory


def _outcome(
    oid: int,
    market_id: int,
    prob: float = 0.1,
    *,
    last_updated: datetime | None = None,
    bid: float | None = None,
    ask: float | None = None,
    volume_24h: float | None = None,
    volume_24h_at: datetime | None = None,
) -> SimpleNamespace:
    stamp = last_updated or (datetime.now(timezone.utc) - timedelta(minutes=5))
    return SimpleNamespace(
        id=oid,
        market_id=market_id,
        external_id=f"ext-{oid}",
        name=f"Team {oid}",
        current_probability=prob,
        probability=prob,
        resolution_source=None,
        is_winner=None,
        current_yes_bid=prob if bid is None else bid,
        current_yes_ask=prob if ask is None else ask,
        last_updated=stamp,
        price_changed_at=None,
        volume_24h=volume_24h,
        volume_24h_at=volume_24h_at,
    )


def _market(
    market_id: int,
    outcomes: list[SimpleNamespace],
    *,
    source: str = "odds_api",
    name: str = "Championship Winner",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=market_id,
        name=name,
        source=source,
        status="open",
        mutually_exclusive=True,
        outcomes=outcomes,
        market_metadata=None,
        settled_at=None,
        group_id=None,
        category="basketball",
    )


def _snapshot(
    sid: int,
    outcome_id: int,
    captured_at: datetime,
    prob: float,
    bookmaker: str = "draftkings",
    *,
    bid: float | None = None,
    ask: float | None = None,
    last_price: float | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=sid,
        outcome_id=outcome_id,
        bookmaker=bookmaker,
        probability=prob,
        captured_at=captured_at,
        yes_bid=bid,
        yes_ask=ask,
        last_price=last_price,
    )


class _Result:
    def __init__(self, *, scalar=None, rows=()):
        self._scalar = scalar
        self._rows = list(rows)

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._rows))

    def all(self):
        return list(self._rows)


class _RecordingSession:
    def __init__(self, market, snapshot_batches):
        self._market = market
        self._batches = list(snapshot_batches)
        self.compiled_snapshot_sqls: list[str] = []
        self.executed_snapshot_stmts: list = []
        self._snap_calls = 0

    async def execute(self, stmt):
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        if "FROM futures_markets" in sql:
            return _Result(scalar=self._market)
        if "FROM futures_odds_snapshots" in sql:
            self.compiled_snapshot_sqls.append(sql)
            self.executed_snapshot_stmts.append(stmt)
            idx = min(self._snap_calls, len(self._batches) - 1)
            self._snap_calls += 1
            return _Result(rows=self._batches[idx] if self._batches else [])
        return _Result(rows=[])


async def _run_both_views(
    market: SimpleNamespace,
    rows: list[SimpleNamespace],
    target_id: int,
    *,
    hours: int = 168,
    top_n: int = 10,
    withheld: set[int] | None = None,
):
    with (
        patch.object(
            futures_route,
            "_withheld_price_outcome_ids",
            AsyncMock(return_value=set(withheld or ())),
        ),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        db_full = _RecordingSession(market, [rows])
        full_payload = await futures_route.get_futures_history(
            market.id, outcome_id=None, hours=hours, top_n=top_n, champion=None, db=db_full
        )
        t_single = process_time()
        db_single = _RecordingSession(market, [rows])
        single_payload = await futures_route.get_futures_history(
            market.id, outcome_id=target_id, hours=hours, top_n=top_n, champion=None, db=db_single
        )
        elapsed_single = process_time() - t_single
    return full_payload, single_payload, db_full, db_single, elapsed_single


def _assert_same_outcome_series(
    full_payload: dict,
    single_payload: dict,
    target_id: int,
) -> list[dict]:
    full_entry = next(o for o in full_payload["outcomes"] if o["outcome_id"] == target_id)
    assert len(single_payload["outcomes"]) == 1
    single_entry = single_payload["outcomes"][0]
    assert single_entry["outcome_id"] == target_id
    assert single_entry["history"] == full_entry["history"]
    assert single_payload.get("venue_history") == full_payload.get("venue_history")
    assert single_payload.get("archive_history") == full_payload.get("archive_history")
    return single_entry["history"]


@pytest.mark.asyncio
async def test_single_outcome_parity_across_two_books_with_different_column_totals():
    now = datetime.now(timezone.utc)
    # 4 teams; DK column sums 1.25 (0.375/1.25 = 0.30), FD column sums 1.20 (0.36/1.20 = 0.30).
    dk_probs = [0.375, 0.3125, 0.3125, 0.25]
    fd_probs = [0.36, 0.30, 0.30, 0.24]
    outcomes = [_outcome(100 + i, 10, dk_probs[i] / 1.25, last_updated=now) for i in range(4)]
    market = _market(10, outcomes, source="odds_api")
    rows = []
    sid = 1
    for h in range(12):
        ts = now - timedelta(hours=h + 1)
        for i in range(4):
            rows.append(_snapshot(sid, outcomes[i].id, ts, dk_probs[i], "draftkings"))
            sid += 1
            rows.append(_snapshot(sid, outcomes[i].id, ts, fd_probs[i], "fanduel"))
            sid += 1

    full_payload, single_payload, _, _, _ = await _run_both_views(market, rows, outcomes[0].id)
    series = _assert_same_outcome_series(full_payload, single_payload, outcomes[0].id)
    assert len(series) == 12
    assert all(pt["probability"] == pytest.approx(0.30, abs=1e-6) for pt in series)


@pytest.mark.asyncio
async def test_single_outcome_parity_one_book_with_49_team_long_tail():
    now = datetime.now(timezone.utc)
    # 49 teams summing to 1.45: target 0.1102 / 1.45 = 0.076, 48 siblings split the remaining 1.3398.
    target_raw = 0.1102
    tail_raw = (1.45 - target_raw) / 48.0
    outcomes = [_outcome(200, 3, 0.076, last_updated=now)] + [
        _outcome(200 + i, 3, round(tail_raw / 1.45, 4), last_updated=now) for i in range(1, 49)
    ]
    market = _market(3, outcomes, source="odds_api")
    rows = []
    sid = 1
    for h in range(12):
        ts = now - timedelta(hours=h + 1)
        rows.append(_snapshot(sid, outcomes[0].id, ts, target_raw, "draftkings"))
        sid += 1
        for sibling in outcomes[1:]:
            rows.append(_snapshot(sid, sibling.id, ts, tail_raw, "draftkings"))
            sid += 1

    full_payload, single_payload, _, _, _ = await _run_both_views(market, rows, outcomes[0].id)
    series = _assert_same_outcome_series(full_payload, single_payload, outcomes[0].id)
    assert len(series) == 12
    assert all(pt["probability"] == pytest.approx(0.076, abs=1e-4) for pt in series)


@pytest.mark.asyncio
async def test_single_outcome_parity_kalshi_field_over_100_complete_and_withheld_and_missing_sibling():
    now = datetime.now(timezone.utc)
    # 4 outcomes on Kalshi totaling 1.38: target 0.38502 / 1.38 = 0.279.
    raw_probs = [0.38502, 0.34498, 0.34, 0.31]
    outcomes = [
        _outcome(300 + i, 181, raw_probs[i], last_updated=now, bid=raw_probs[i], ask=raw_probs[i])
        for i in range(4)
    ]
    market = _market(181, outcomes, source="kalshi")

    # Case 3: Kalshi field > 100% with every outcome present.
    complete_rows = []
    sid = 1
    for h in range(12):
        ts = now - timedelta(hours=h + 1)
        for i, p in enumerate(raw_probs):
            complete_rows.append(
                _snapshot(sid, outcomes[i].id, ts, p, "kalshi", bid=p, ask=p, last_price=p)
            )
            sid += 1

    full_k, single_k, _, _, _ = await _run_both_views(market, complete_rows, outcomes[0].id)
    k_series = _assert_same_outcome_series(full_k, single_k, outcomes[0].id)
    assert all(pt["probability"] == pytest.approx(0.279, abs=1e-4) for pt in k_series)

    # Case 4: One sibling price withheld -> Call 299 amended caps the >100% surviving
    # field (0.38502 + 0.34498 + 0.34 = 1.07) to 100% on both full and single-outcome views.
    full_w, single_w, _, _, _ = await _run_both_views(
        market, complete_rows, outcomes[0].id, withheld={outcomes[3].id}
    )
    w_series = _assert_same_outcome_series(full_w, single_w, outcomes[0].id)
    assert all(pt["probability"] == pytest.approx(0.38502 / 1.07, abs=1e-5) for pt in w_series)

    # Case 5: Initial instant missing sibling (cannot carry back), later instants complete.
    mixed_rows = []
    sid = 1
    earliest = now - timedelta(hours=13)
    for i in range(3):  # outcome[3] missing at earliest instant
        p = raw_probs[i]
        mixed_rows.append(
            _snapshot(sid, outcomes[i].id, earliest, p, "kalshi", bid=p, ask=p, last_price=p)
        )
        sid += 1
    for h in range(12, 0, -1):
        ts = now - timedelta(hours=h)
        for i, p in enumerate(raw_probs):
            mixed_rows.append(
                _snapshot(sid, outcomes[i].id, ts, p, "kalshi", bid=p, ask=p, last_price=p)
            )
            sid += 1

    full_m, single_m, _, _, _ = await _run_both_views(market, mixed_rows, outcomes[0].id)
    m_series = _assert_same_outcome_series(full_m, single_m, outcomes[0].id)
    assert m_series[0]["probability"] == pytest.approx(0.38502, abs=1e-5)
    assert all(pt["probability"] == pytest.approx(0.279, abs=1e-4) for pt in m_series[1:])


@pytest.mark.asyncio
async def test_cost_guard_long_window_thins_in_sql_and_aligns_large_markets_fast():
    now = datetime.now(timezone.utc)

    # 1) Polymarket 50 outcomes, 5,000 unaligned rows across 180 days (hours=4320).
    poly_outcomes = [_outcome(400 + i, 58420055, round(1.0 / 50, 4), last_updated=now) for i in range(50)]
    poly_market = _market(58420055, poly_outcomes, source="polymarket")
    poly_rows = []
    for idx in range(5000):
        oid = poly_outcomes[idx % 50].id
        ts = now - timedelta(minutes=10 + idx * 50)
        poly_rows.append(
            _snapshot(idx + 1, oid, ts, 0.02, "polymarket", bid=0.02, ask=0.02, last_price=0.02)
        )
    poly_rows.reverse()

    full_poly, single_poly, db_full, db_single, elapsed_poly_single = await _run_both_views(
        poly_market, poly_rows, poly_outcomes[0].id, hours=4320
    )

    assert len(db_single.compiled_snapshot_sqls) == 1
    poly_series = _assert_same_outcome_series(full_poly, single_poly, poly_outcomes[0].id)
    assert len(poly_series) == len(full_poly["outcomes"][0]["history"])
    assert elapsed_poly_single < 5.0, (
        f"50-outcome 4320h single-outcome took {elapsed_poly_single:.3f}s CPU"
    )

    # 2) Short window (hours=168) stays unthinned.
    _, _, _, db_short, _ = await _run_both_views(
        poly_market, poly_rows[:200], poly_outcomes[0].id, hours=168
    )
    assert len(db_short.compiled_snapshot_sqls) >= 1

    # 3) NCAAB 239 outcomes, 5 sportsbooks across 45 buckets.
    ncaab_outcomes = [_outcome(1000 + i, 3, round(1.0 / 239, 5), last_updated=now) for i in range(239)]
    ncaab_market = _market(3, ncaab_outcomes, source="odds_api")
    ncaab_rows = []
    sid = 1
    books = ("draftkings", "fanduel", "betmgm", "caesars", "betrivers")
    for b_idx in range(45):
        ts = now - timedelta(hours=4 * 24 * b_idx + 1)
        for o in ncaab_outcomes:
            for bk in books:
                ncaab_rows.append(_snapshot(sid, o.id, ts, 1.2 / 239, bk))
                sid += 1

    full_ncaab, single_ncaab, _, _, elapsed_ncaab_single = await _run_both_views(
        ncaab_market, ncaab_rows, ncaab_outcomes[0].id, hours=4320
    )

    ncaab_series = _assert_same_outcome_series(full_ncaab, single_ncaab, ncaab_outcomes[0].id)
    assert len(ncaab_series) == 45
    assert all(pt["probability"] == pytest.approx(1.0 / 239, abs=1e-5) for pt in ncaab_series)
    assert elapsed_ncaab_single < 5.0, (
        f"239-outcome 5-book 4320h single-outcome took {elapsed_ncaab_single:.3f}s CPU"
    )


@pytest.mark.asyncio
async def test_unknown_outcome_id_returns_empty_without_failing():
    now = datetime.now(timezone.utc)
    outcomes = [_outcome(100 + i, 181, 0.25, last_updated=now) for i in range(4)]
    market = _market(181, outcomes, source="kalshi")
    rows = [_snapshot(i + 1, outcomes[i].id, now - timedelta(hours=1), 0.25, "kalshi") for i in range(4)]

    db = _RecordingSession(market, [rows])
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        payload = await futures_route.get_futures_history(
            181, outcome_id=999999999, hours=4320, top_n=10, champion=None, db=db
        )

    assert payload["outcomes"] == []
    assert payload["total_data_points"] == 0


@pytest.mark.asyncio
async def test_empty_market_outcomes_still_executes_market_id_snapshot_query():
    market = _market(58492243, [], source="polymarket")
    db = _RecordingSession(market, [[]])
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_history_steps", AsyncMock()),
        patch.object(futures_route, "out_legs_by_market", AsyncMock(return_value={})),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        payload = await futures_route.get_futures_history(
            58492243, outcome_id=None, hours=8760, top_n=10, champion=None, db=db
        )

    assert payload["outcomes"] == []
    assert len(db.executed_snapshot_stmts) >= 1
    assert db.executed_snapshot_stmts[0].compile().params["market_id_1"] == 58492243


@pytest.mark.asyncio
async def test_market_unchanged_when_outcome_id_is_none_on_dense_or_sparse_windows():
    now = datetime.now(timezone.utc)
    outcomes = [_outcome(700, 99123, 0.42, last_updated=now)]
    market = _market(99123, outcomes, source="kalshi")
    sparse_rows = [
        _snapshot(i + 1, 700, now - timedelta(hours=250 - i), 0.42, "kalshi", bid=0.41, ask=0.43, last_price=0.42)
        for i in range(210)
    ]

    full_payload, single_payload, db_full, db_single, _ = await _run_both_views(
        market, sparse_rows, 700, hours=4800
    )

    assert len(db_full.compiled_snapshot_sqls) == 1
    assert "DISTINCT ON" not in db_full.compiled_snapshot_sqls[0]
    assert len(db_single.compiled_snapshot_sqls) == 1

    series = _assert_same_outcome_series(full_payload, single_payload, 700)
    assert [pt["timestamp"] for pt in series] == [r.captured_at.isoformat() for r in sparse_rows]
    assert len(series) == 210

    # PostgreSQL detection must only engage on real PostgreSQL sessions.
    assert futures_route._session_is_postgres(db_full) is False
    fake_pg = SimpleNamespace(get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))
    assert futures_route._session_is_postgres(fake_pg) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("newest_rows", "every_row", "questions"),
    [
        (None, None, 1),  # nothing in the window: every row would say the same
        (23, None, 1),  # seen in the last day: the newest rows are the last word
        (25, 24.5, 2),  # not seen for a day: a span may reach past the newest row
        (25, 25, 2),
    ],
)
async def test_every_row_is_asked_only_for_a_market_nobody_saw_for_a_day(
    newest_rows, every_row, questions
):
    """#14466: hours since the market was last seen, by its newest rows and by every row."""
    from app.utils import futures_single_outcome_history as history

    now = datetime.now(timezone.utc)
    answers = [None if h is None else now - timedelta(hours=h) for h in (newest_rows, every_row)]
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[SimpleNamespace(scalar_one_or_none=lambda a=a: a) for a in answers]
    )
    got = await history._newest_reading(
        db, None, all_outcome_ids=[1, 2], cutoff=now - timedelta(days=180), upper_bound=now
    )
    assert got == answers[questions - 1]
    asked = [call.args[0] for call in db.execute.await_args_list]
    assert asked == [history._NEWEST_ROWS_TS_SQL, history._MAX_FIELD_TS_SQL][:questions]


def test_no_fold_reaches_into_the_day_for_which_the_newest_rows_are_trusted():
    """#14466: a chart takes the newest rows' word for a market seen in the last day.

    That holds because folding, the one writer that gives a row a span a backfill can land
    in, leaves younger rows alone. Whoever lowers its age has to lower ``_FOLD_MIN_AGE`` too.
    """
    import inspect
    import re

    from app import tasks
    from app.routes import admin_data_quality
    from app.tasks import retention
    from app.utils.futures_single_outcome_history import _FOLD_MIN_AGE

    ages = [
        int(hours)
        for source in (tasks, retention, admin_data_quality)
        for hours in re.findall(
            r"min_age_hours\W+(?:int\W+)?(?:Query\()?(\d+)", inspect.getsource(source)
        )
    ]
    assert len(ages) >= 5  # the task, its two turbo passes, the fold itself, the admin route
    assert timedelta(hours=min(ages)) >= _FOLD_MIN_AGE
