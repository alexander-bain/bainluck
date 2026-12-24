"""The Kalshi cliff drain (#1586, queue 355).

These tests lock down the four properties that separate a drain from a rescan,
each of which has a named prior failure behind it:

* BOTH bounds on an expiring population (gotcha #41, and its inverse).
* A watermark that advances past outcomes that yield NOTHING — otherwise an
  empty leading edge pins the sweep in place forever.
* An empty 200 is disambiguated before any claim is written (gotcha #53).
* A run that could not persist its watermark reports FAILED, not progress.
"""

import inspect
from datetime import datetime, timedelta, timezone

import pytest

from app.tasks import kalshi_cliff as drain
from app.utils.kalshi_retention import (
    AT_RISK_AGE_DAYS,
    PROVABLY_PURGED_AGE_DAYS,
)


class _Row:
    def __init__(self, outcome_id, ticker, resolution_date):
        self.outcome_id = outcome_id
        self.ticker = ticker
        self.resolution_date = resolution_date


def _cohort(pairs):
    """Rows oldest-first, spaced a day apart inside the retention window."""
    base = datetime.now(timezone.utc) - timedelta(days=PROVABLY_PURGED_AGE_DAYS - 2)
    return [
        _Row(oid, ticker, base + timedelta(days=i))
        for i, (oid, ticker) in enumerate(pairs)
    ]


class _FakeResult:
    def __init__(self, rows=None, scalar=0, rowcount=0):
        self._rows = rows or []
        self._scalar = scalar
        self.rowcount = rowcount

    def fetchall(self):
        return self._rows

    def scalar(self):
        return self._scalar

    def one(self):
        return self._rows[0] if self._rows else None


class _AtRiskCount:
    """The row shape ``_count_at_risk`` reads."""

    def __init__(self, ahead=0, expiring_soon=0, historical_only=0):
        self.ahead = ahead
        self.expiring_soon = expiring_soon
        self.historical_only = historical_only


class _Crossed7dCount:
    """The row shape ``_count_crossed_7d`` reads."""

    def __init__(
        self,
        total_crossed=0,
        saved_history=0,
        unsaved_zero_volume=0,
        unsaved_positive_volume=0,
        unsaved_volume_unknown=0,
    ):
        self.total_crossed = total_crossed
        self.saved_history = saved_history
        self.unsaved_zero_volume = unsaved_zero_volume
        self.unsaved_positive_volume = unsaved_positive_volume
        self.unsaved_volume_unknown = unsaved_volume_unknown


#: Bound parameters that land on a ``timestamptz`` column, and therefore must
#: arrive as a ``datetime``. asyncpg does not cast at this boundary — psycopg2
#: would have, which is why the habit is easy to keep and the failure is not.
_TIMESTAMPTZ_PARAMS = ("cursor_date", "live_cutoff", "live_upper", "live_expiry_edge")


class _AsyncpgDataError(TypeError):
    """Stands in for ``asyncpg.exceptions.DataError`` (#1884).

    The real class is not importable from a pure-unit test without a driver
    connection, and the point being tested is the TYPE that crosses the bind,
    not the identity of the exception raised on the other side.
    """


class _FakeSession:
    """In-memory session that is STRICT ABOUT BIND TYPES, deliberately.

    The original double accepted ``params`` and discarded it. Every watermark
    test therefore passed while production threw ``asyncpg.DataError`` on its
    first statement of every run (#1884): the drain bound its cold-start
    watermark as an ISO *string* into a ``timestamptz`` comparison. No test
    could have caught it, because no test could see a bind at all.

    So this double now enforces what the driver enforces. That is what makes
    the pre-existing behavioural tests above and below real evidence rather
    than a description of the fake.
    """

    def __init__(
        self,
        rows,
        at_risk_rows=None,
        at_risk_count=None,
        remaining_count=0,
        age_band_counts=None,
        crossed_7d=None,
        fail_markers=None,
        opening_rowcount_fn=None,
    ):
        self._rows = rows
        self._remaining_count = remaining_count
        # The at-risk pass is a SEPARATE population on a SEPARATE watermark.
        # Feeding it the main cohort's rows would have every test silently
        # process each outcome twice, so it is empty unless a test asks for it.
        self._at_risk_rows = at_risk_rows or []
        self._at_risk_count = at_risk_count or _AtRiskCount()
        self._age_band_counts = age_band_counts or {}
        self._crossed_7d = crossed_7d or _Crossed7dCount()
        self._fail_markers = dict(fail_markers or {})
        self._opening_rowcount_fn = opening_rowcount_fn
        self.committed = 0
        self.bound_params = []
        self.at_risk_queries = 0
        # #683: outcomes past the 86-day line. Empty unless a test asks for them.
        self.older_rows = []
        self.older_queries = 0

    def _typecheck(self, params):
        if not params:
            return
        for name in _TIMESTAMPTZ_PARAMS:
            if name not in params:
                continue
            value = params[name]
            if not isinstance(value, datetime):
                raise _AsyncpgDataError(
                    "invalid input for query argument "
                    f"${name}: {value!r} (expected a datetime.datetime "
                    f"instance, got {type(value).__name__!r}). "
                    f"{name} is compared against fm.resolution_date, which is "
                    "DateTime(timezone=True) -> timestamptz."
                )

    async def execute(self, statement, params=None):
        sql = str(statement)
        self._typecheck(params)
        if params:
            self.bound_params.append(dict(params))
        for marker, exc in self._fail_markers.items():
            if marker in sql:
                raise exc
        if "/* at_risk_expiring_count */" in sql:
            return _FakeResult(scalar=self._at_risk_count.expiring_soon)
        if "/* at_risk_historical_count */" in sql:
            return _FakeResult(scalar=self._at_risk_count.historical_only)
        if "/* at_risk_ahead_count */" in sql:
            return _FakeResult(scalar=self._at_risk_count.ahead)
        if "/* age_band_count */" in sql:
            key = (
                (params or {}).get("min_age_days"),
                (params or {}).get("max_age_days"),
            )
            return _FakeResult(scalar=self._age_band_counts.get(key, 0))
        if "/* crossed_line_7d */" in sql:
            return _FakeResult(rows=[self._crossed_7d])
        if "/* at_risk_pass_count */" in sql:
            return _FakeResult(rows=[self._at_risk_count])
        if "/* older_pass */" in sql:
            self.older_queries += 1
            place = (params["cursor_date"], params["cursor_id"])
            page = [
                r for r in self.older_rows
                if r.resolution_date >= params["slice_start"]
                and (r.resolution_date, r.outcome_id) < place
            ]
            page.sort(key=lambda r: (r.resolution_date, r.outcome_id), reverse=True)
            return _FakeResult(rows=page[: params["limit"]])
        if "/* at_risk_pass */" in sql:
            self.at_risk_queries += 1
            return _FakeResult(rows=self._at_risk_rows)
        if "ORDER BY fm.resolution_date ASC" in sql:
            return _FakeResult(rows=self._rows)
        if "count(*)" in sql:
            return _FakeResult(scalar=self._remaining_count)
        if "UPDATE futures_outcomes" in sql and self._opening_rowcount_fn is not None:
            return _FakeResult(rowcount=self._opening_rowcount_fn(params))
        return _FakeResult()

    async def commit(self):
        self.committed += 1

    async def rollback(self):
        pass


class _FakeService:
    def __init__(
        self,
        candles_by_ticker,
        markets,
        *,
        historical_cutoff=None,
        historical_candles_by_ticker=None,
        historical_errors=None,
        cutoff_error=None,
    ):
        self._candles = candles_by_ticker
        self._markets = markets
        self._historical_cutoff = (
            historical_cutoff
            if historical_cutoff is not None
            else datetime.now(timezone.utc) - timedelta(days=PROVABLY_PURGED_AGE_DAYS)
        )
        self._historical_candles = dict(historical_candles_by_ticker or {})
        self._historical_errors = dict(historical_errors or {})
        self._cutoff_error = cutoff_error
        self.candle_calls = []
        self.historical_candle_calls = []
        self.market_calls = []
        self.cutoff_calls = 0

    async def get_historical_cutoff(self):
        self.cutoff_calls += 1
        if self._cutoff_error is not None:
            raise self._cutoff_error
        return {"market_settled_ts": self._historical_cutoff.isoformat()}

    async def get_market_candlesticks(self, ticker, period_interval=60,
                                      start_ts=None, end_ts=None):
        self.candle_calls.append((ticker, start_ts, end_ts))
        return self._candles.get(ticker, [])

    async def get_historical_market_candlesticks_raw(
        self, ticker, *, period_interval=60, start_ts=None, end_ts=None
    ):
        self.historical_candle_calls.append((ticker, period_interval, start_ts, end_ts))
        err = self._historical_errors.get(ticker)
        if isinstance(err, list):
            if err:
                nxt = err.pop(0)
                if nxt is not None:
                    raise nxt
        elif err is not None:
            raise err
        return self._historical_candles.get(ticker, [])

    async def get_market(self, ticker):
        self.market_calls.append(ticker)
        return self._markets.get(ticker)

    async def close(self):
        pass


def _install_fakes(
    monkeypatch, *, rows, candles_by_ticker, markets,
    at_risk_rows=None, at_risk_count=None, state=None, remaining_count=0,
    age_band_counts=None, crossed_7d=None, fail_markers=None,
    historical_cutoff=None, historical_candles_by_ticker=None,
    historical_errors=None, cutoff_error=None,
    opening_rowcount_fn=None,
):
    """Wire the drain to in-memory doubles and capture what it persists."""
    import contextlib

    session = _FakeSession(
        rows,
        at_risk_rows=at_risk_rows,
        at_risk_count=at_risk_count,
        remaining_count=remaining_count,
        age_band_counts=age_band_counts,
        crossed_7d=crossed_7d,
        fail_markers=fail_markers,
        opening_rowcount_fn=opening_rowcount_fn,
    )
    service = _FakeService(
        candles_by_ticker,
        markets,
        historical_cutoff=historical_cutoff,
        historical_candles_by_ticker=historical_candles_by_ticker,
        historical_errors=historical_errors,
        cutoff_error=cutoff_error,
    )
    captured = {"state": drain._default_state(), "service": service,
                "session": session}

    @contextlib.asynccontextmanager
    async def _fake_session(**budget):
        # #4482: the per-job query budget is a kwarg on `get_task_session` now,
        # not a `SET` executed on the session. Recorded rather than ignored so a
        # caller that stops arming one is visible here too.
        captured.setdefault("budgets", []).append(budget)
        yield session

    def _load_state():
        base = drain._default_state()
        if state:
            base.update(state)
        return base

    monkeypatch.setattr(drain, "get_task_session", _fake_session)
    monkeypatch.setattr(drain, "load_state", _load_state)
    monkeypatch.setattr(
        drain, "save_state", lambda s: (captured.update(state=dict(s)), True)[1]
    )
    monkeypatch.setattr(
        "app.services.kalshi_api.KalshiAPIService", lambda *a, **k: service
    )
    return captured


class TestCohortBounds:
    """An expiring population needs a floor AND an ordering (gotcha #41)."""

    def test_floor_uses_the_measured_constant_not_a_hand_count(self):
        src = inspect.getsource(drain)
        assert "PROVABLY_PURGED_AGE_DAYS" in src
        # A predicate cannot consume a range written in prose (gotcha #35).
        assert "86" not in drain._COHORT_SQL, "the horizon must not be inlined"

    def test_cohort_is_bounded_below_by_the_retention_floor(self):
        assert "make_interval(days => :purge_days)" in drain._COHORT_SQL
        assert ">= now() - make_interval(days => :purge_days)" in drain._COHORT_SQL

    def test_cohort_is_ordered_oldest_first_inside_that_floor(self):
        assert "ORDER BY fm.resolution_date ASC, fo.id ASC" in drain._COHORT_SQL

    def test_the_two_horizons_are_distinct_and_correctly_ordered(self):
        # Warn on the lower bound, skip work on the upper one.
        assert AT_RISK_AGE_DAYS < PROVABLY_PURGED_AGE_DAYS


class TestWatermark:
    """The property the old rail lacked: it can page past barren rows."""

    def test_cohort_query_filters_on_the_cursor(self):
        assert "(fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)" in (
            drain._COHORT_SQL
        )

    def test_the_cursor_tuple_matches_the_sort_key(self):
        """A watermark on a different key than the ORDER BY skips or repeats."""
        assert "ORDER BY fm.resolution_date ASC, fo.id ASC" in drain._COHORT_SQL
        assert "(fm.resolution_date, fo.id) >" in drain._COHORT_SQL

    def test_a_fresh_state_starts_at_the_epoch_not_at_null(self):
        """NULL in a row-value comparison matches nothing — the drain would
        select zero rows forever and report itself caught up."""
        params = drain._cursor_params(drain._default_state())
        assert params["cursor_date"] == drain._EPOCH
        assert params["cursor_id"] == 0

    # ----------------------------------------------------------------
    # #1884 — the cold watermark's TYPE, not just its value.
    #
    # The test directly above shipped green while the rail threw on every
    # run. It compared `_cursor_params()["cursor_date"]` against `_EPOCH`,
    # the same constant the production line binds — so it restated the
    # assignment and could not fail whatever the type was. The type is the
    # entire defect: `fm.resolution_date` is timestamptz, and asyncpg
    # refuses a `str` there instead of casting it.
    # ----------------------------------------------------------------

    def test_the_cold_watermark_binds_as_a_datetime_not_an_iso_string(self):
        """The #1884 defect, pinned at the bind.

        Asserting the TYPE is what the value comparison above could not do.
        """
        params = drain._cursor_params(drain._default_state())
        assert isinstance(params["cursor_date"], datetime), (
            "the cold-start watermark must bind as a datetime: "
            "fm.resolution_date is DateTime(timezone=True), so asyncpg "
            "raises DataError on a str rather than casting it, and the "
            "drain fails before its first fetch — permanently, because the "
            "cold path is the only path a never-advancing watermark takes."
        )
        assert params["cursor_date"].tzinfo is not None, (
            "a naive datetime against timestamptz is a silent timezone guess"
        )

    def test_a_warm_watermark_binds_as_a_datetime_too(self):
        """The warm path stores an ISO string in Redis and must parse it back.

        `state["cursor_date"] = row.resolution_date.isoformat()` is JSON-safe
        by necessity, so EVERY resumed run re-enters through a string. Fixing
        only the epoch would have moved the failure from run 1 to run 2.
        """
        moment = datetime(2026, 6, 1, 12, 30, tzinfo=timezone.utc)
        state = drain._default_state()
        state["cursor_date"] = moment.isoformat()
        state["cursor_id"] = 4242

        params = drain._cursor_params(state)

        assert isinstance(params["cursor_date"], datetime)
        assert params["cursor_date"] == moment
        assert params["cursor_id"] == 4242

    def test_an_unparseable_watermark_degrades_to_the_epoch_and_does_not_throw(
        self,
    ):
        """Ruling 039 — a lookup must never throw.

        A corrupt watermark costs a re-sweep of rows already known barren.
        Raising costs the rail, which is exactly the outage being fixed.
        """
        state = drain._default_state()
        state["cursor_date"] = "not-a-date"
        params = drain._cursor_params(state)
        assert params["cursor_date"] == drain._EPOCH

    @pytest.mark.asyncio
    async def test_a_cold_start_completes_a_first_drain_through_a_strict_bind(
        self, monkeypatch
    ):
        """watermark=None -> a real first drain, with the driver's type rule on.

        This is the end-to-end shape #1884 asked for. It runs the rail from a
        DEFAULT state (cursor_date None, cursor_id 0) against a session that
        rejects a non-datetime bind the way asyncpg does. On the shipped code
        the very first `session.execute` raises, `outcomes_seen` is 0 and the
        terminal is `failed` — which is what production recorded twice.
        """
        rows = _cohort([(31, "KX-A"), (32, "KX-B")])
        saved = _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={}
        )
        session = saved["session"]

        result = await drain.run_cliff_drain(limit=10)

        # It reached the rows at all — the bind was accepted.
        assert result["run"]["outcomes_seen"] == 2
        assert not result.get("errors"), result.get("errors")
        # And the watermark left its cold value, which is the property whose
        # absence made the failure permanent rather than merely repeated.
        assert saved["state"]["cursor_id"] == 32
        assert saved["state"]["cursor_date"] == rows[-1].resolution_date.isoformat()

        cold_binds = [
            p for p in session.bound_params if p.get("cursor_id") == 0
        ]
        assert cold_binds, "the cohort query never ran with the cold watermark"
        assert all(
            isinstance(p["cursor_date"], datetime) for p in cold_binds
        )

    @pytest.mark.asyncio
    async def test_the_strict_session_actually_rejects_a_string_watermark(self):
        """The guard's own control.

        A double that enforces nothing is the thing that let #1884 ship. This
        proves the strictness above is real, so a future change that reverts
        `_cursor_params` to an ISO string fails loudly rather than passing
        against a permissive fake.
        """
        session = _FakeSession(rows=[])
        with pytest.raises(_AsyncpgDataError):
            await session.execute(
                "SELECT 1 WHERE (fm.resolution_date, fo.id) > "
                "(:cursor_date, :cursor_id)",
                {"cursor_date": "1970-01-01T00:00:00+00:00", "cursor_id": 0},
            )

    @pytest.mark.asyncio
    async def test_watermark_advances_over_outcomes_that_yield_nothing(
        self, monkeypatch
    ):
        """The whole difference from a rescan, tested by behaviour not by grep.

        A barren leading edge is the expected state of this cohort — most of
        the oldest rows inside the window are outcomes Kalshi never traded or
        has already purged. If the watermark only moved on a successful fetch,
        the sweep would re-select those same rows every hour and never reach
        the ones that still have history.
        """
        rows = _cohort([(11, "KX-A"), (12, "KX-B"), (13, "KX-C")])
        saved = _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={}
        )

        result = await drain.run_cliff_drain(limit=10)

        assert result["run"]["outcomes_seen"] == 3
        assert result["run"]["snapshots_created"] == 0
        # Every row was barren, and the watermark still sits on the LAST one.
        assert saved["state"]["cursor_id"] == 13
        assert saved["state"]["cursor_date"] == rows[-1].resolution_date.isoformat()

    @pytest.mark.asyncio
    async def test_a_truncated_run_banks_the_rows_it_did_reach(
        self, monkeypatch
    ):
        """A deadline must cost the remainder of the run, never the progress."""
        rows = _cohort([(21, "KX-A"), (22, "KX-B"), (23, "KX-C")])
        saved = _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={}
        )
        # A deadline already in the past stops the loop before the first row.
        import time as _time

        result = await drain.run_cliff_drain(
            limit=10, deadline=_time.monotonic() - 1
        )
        assert result["run"]["outcomes_seen"] == 0
        assert saved["state"]["cursor_id"] == 0


class TestCheckpointArithmetic:
    """Repeated checkpoints inside one run must not inflate the totals."""

    def test_checkpoint_is_idempotent_within_a_run(self, monkeypatch):
        written = {}
        monkeypatch.setattr(
            drain, "save_state", lambda s: (written.update(s), True)[1]
        )
        state = drain._default_state()
        state["outcomes_seen"] = 100
        state["snapshots_created"] = 5000
        base = {"outcomes_seen": 100, "snapshots_created": 5000}
        run = {"outcomes_seen": 25, "snapshots_created": 900}

        drain._checkpoint(state, base, run)
        assert state["outcomes_seen"] == 125
        # Same checkpoint again (a second flush in the same run) must not add
        # the deltas twice.
        drain._checkpoint(state, base, run)
        assert state["outcomes_seen"] == 125
        assert state["snapshots_created"] == 5900

    def test_totals_accumulate_across_runs(self, monkeypatch):
        monkeypatch.setattr(drain, "save_state", lambda s: True)
        state = {**drain._default_state(), "outcomes_seen": 100}
        base = {"outcomes_seen": 100}
        drain._checkpoint(state, base, {"outcomes_seen": 25})
        # Next run's base is the new total.
        base2 = {"outcomes_seen": state["outcomes_seen"]}
        drain._checkpoint(state, base2, {"outcomes_seen": 40})
        assert state["outcomes_seen"] == 165


class TestTerminal:
    """"It returned" is not "it worked" (gotcha #53 / task_verdict)."""

    def test_a_failed_checkpoint_is_failed_even_with_snapshots_written(self):
        """Unresumable progress is progress that will be redone."""
        run = {"outcomes_seen": 50, "snapshots_created": 900}
        assert drain._terminal(run, False, checkpoint_ok=False, errors=[]) == "failed"

    def test_a_run_error_is_failed(self):
        run = {"outcomes_seen": 10}
        assert (
            drain._terminal(run, False, True, ["run_error: boom"]) == "failed"
        )

    def test_progress_is_partial_never_complete(self):
        """A cohort is still expiring; a working sweep must not read GREEN."""
        assert drain._terminal({"outcomes_seen": 400}, False, True, []) == "partial"

    def test_complete_only_when_the_window_is_caught_up(self):
        assert drain._terminal({"outcomes_seen": 0}, True, True, []) == "complete"

    def test_no_rows_without_exhaustion_is_not_complete(self):
        assert drain._terminal({"outcomes_seen": 0}, False, True, []) == "no_work"


class TestEmptyAnswerDisambiguation:
    """gotcha #53: an empty 200 is a response SHAPE, not an absence."""

    def test_empty_buckets_are_kept_separate(self):
        state = drain._default_state()
        for bucket in ("empty_purged", "empty_present", "empty_unprobed"):
            assert bucket in state, f"{bucket} must be counted on its own"

    def test_existence_probe_uses_the_only_404_bearing_call(self):
        """`get_market` returns None for 404 and ONLY for 404; candlesticks and
        trades both answer 200-with-nothing for a purged market."""
        src = inspect.getsource(drain._drain_one)
        assert "service.get_market(" in src
        assert "market is None" in src

    def test_unprobed_empties_are_never_folded_into_an_explanation(self):
        src = inspect.getsource(drain._drain_one)
        probe_off = src.index("if not probe_empties:")
        following = src[probe_off:probe_off + 200]
        assert "empty_unprobed" in following
        assert "empty_purged" not in following

    def test_probe_budget_is_bounded(self):
        assert drain.MAX_EXISTENCE_PROBES > 0
        assert "probes_used < MAX_EXISTENCE_PROBES" in inspect.getsource(
            drain.run_cliff_drain
        )

    @pytest.mark.asyncio
    async def test_purged_and_never_traded_are_counted_apart(self, monkeypatch):
        """The two facts an empty 200 cannot distinguish, distinguished.

        `KX-GONE` 404s on the market lookup: Kalshi deleted it, a fact about
        RETENTION. `KX-QUIET` still exists: it simply never traded, a fact
        about the MARKET. The old rail called both `api_empty` and a run that
        recovered nothing looked identical to a run with nothing to do.
        """
        rows = _cohort([(31, "KX-GONE"), (32, "KX-QUIET")])
        _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={},
            markets={"KX-QUIET": {"ticker": "KX-QUIET"}},   # KX-GONE → None/404
        )

        result = await drain.run_cliff_drain(limit=10)

        assert result["run"]["empty_purged"] == 1
        assert result["run"]["empty_present"] == 1
        assert result["run"]["empty_unprobed"] == 0

    @pytest.mark.asyncio
    async def test_a_zero_yield_run_is_never_terminal_complete(self, monkeypatch):
        """500 fetched, 500 empty, 0 created, recorded SUCCESS every 6h for ten
        weeks — the #683 shape this rail must not reproduce."""
        rows = _cohort([(41, "KX-A"), (42, "KX-B")])
        _install_fakes(monkeypatch, rows=rows, candles_by_ticker={}, markets={})

        result = await drain.run_cliff_drain(limit=10)
        assert result["run"]["snapshots_created"] == 0
        assert result["terminal"] == "partial"

        from app.utils.task_verdict import NOT_GREEN, classify_summary

        assert classify_summary(result).verdict in NOT_GREEN


class TestYield:
    """The happy path: history found inside the window actually lands."""

    @pytest.mark.asyncio
    async def test_candles_become_snapshots_and_seed_the_opening(
        self, monkeypatch
    ):
        rows = _cohort([(51, "KX-LIVE")])
        fakes = _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={
                "KX-LIVE": [
                    {"t": 1_750_000_000, "yes_price": 0.31},
                    {"t": 1_750_003_600, "yes_price": 0.48},
                    # Degenerate prices are dropped, not stored as 0/1.
                    {"t": 1_750_007_200, "yes_price": 0.0},
                    {"t": 1_750_010_800, "yes_price": 1.0},
                ]
            },
            markets={},
        )

        result = await drain.run_cliff_drain(limit=10)

        assert result["run"]["snapshots_created"] == 2
        assert result["run"]["outcomes_with_history"] == 1
        # No existence probe is spent when the answer was non-empty.
        assert fakes["service"].market_calls == []

    @pytest.mark.asyncio
    async def test_the_fetch_window_brackets_the_markets_own_settlement(
        self, monkeypatch
    ):
        """Not `now-90d..now`, which barely overlaps an 80-day-old market."""
        rows = _cohort([(61, "KX-OLD")])
        fakes = _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={}
        )

        await drain.run_cliff_drain(limit=10)

        ticker, start_ts, end_ts = fakes["service"].candle_calls[0]
        settled = rows[0].resolution_date.timestamp()
        assert ticker == "KX-OLD"
        assert start_ts < settled < end_ts
        assert (settled - start_ts) >= drain.LOOKBACK_DAYS * 86400 - 1


class TestCandlestickWindow:
    """The window is anchored on the market's settlement, not on now."""

    def test_range_is_derived_from_resolution_date(self):
        src = inspect.getsource(drain._drain_one)
        assert "resolution_date - timedelta(days=LOOKBACK_DAYS)" in src
        assert "resolution_date + timedelta(days=1)" in src

    def test_start_and_end_are_passed_explicitly(self):
        """The client default (now-90d..now) barely overlaps an 80-day-old
        market's life — the exact cohort this rail exists for."""
        src = inspect.getsource(drain._drain_one)
        assert "start_ts=start_ts" in src
        assert "end_ts=end_ts" in src


class TestRemainingCount:
    """A capped count reported as a total is the silent-truncation failure."""

    def test_remaining_is_bounded(self):
        assert ":cap" in drain._REMAINING_SQL
        assert "LIMIT :cap" in drain._REMAINING_SQL

    def test_the_cap_is_reported(self):
        src = inspect.getsource(drain._count_remaining)
        assert '"capped"' in src

    def test_an_unmeasurable_count_is_none_not_zero(self):
        src = inspect.getsource(drain._count_remaining)
        assert '"count": None' in src, (
            "a failed count must not report 0 remaining — that reads as done"
        )

    def test_remaining_uses_the_same_predicate_as_the_cohort(self):
        """Otherwise progress is measured against a different population."""
        for clause in (
            "fm.source = 'kalshi'",
            "fm.status = 'resolved'",
            ">= now() - make_interval(days => :purge_days)",
            "fm.resolution_date >= :cursor_date",
            "(fm.resolution_date, fo.id) > (:cursor_date, :cursor_id)",
        ):
            assert clause in drain._COHORT_SQL
            assert clause in drain._REMAINING_SQL


class TestWiring:
    def test_task_is_registered_and_scheduled(self):
        from app.tasks import celery_app

        assert "app.tasks.kalshi_cliff_drain" in celery_app.tasks
        entry = celery_app.conf.beat_schedule["kalshi-cliff-drain"]
        assert entry["task"] == "app.tasks.kalshi_cliff_drain"

    def test_the_beat_is_at_least_hourly(self):
        """Fetch-now-or-never: ~7,800 markets/week cross the horizon, so the
        drain must outpace expiry rather than merely make progress."""
        from app.tasks import celery_app

        entry = celery_app.conf.beat_schedule["kalshi-cliff-drain"]
        sched = entry["schedule"]
        # crontab(minute=N) → every hour.
        assert sched.hour == set(range(24)), "the drain must run hourly"

    def test_admin_endpoints_exist(self):
        from app.routes import admin_providers

        paths = {r.path for r in admin_providers.router.routes}
        assert "/kalshi/cliff-drain" in paths
        assert "/kalshi/cliff-drain/run" in paths

    def test_soft_limit_leaves_the_drain_room_to_checkpoint(self):
        """A drain SIGKILLed before its watermark write loses the whole run
        (project_celery_sigkill_untracked)."""
        from app.tasks import celery_app

        task = celery_app.tasks["app.tasks.kalshi_cliff_drain"]
        src = inspect.getsource(drain.run_cliff_drain)
        assert "deadline" in src
        assert task.soft_time_limit and task.soft_time_limit >= 780


# ==========================================================================
# Queue 359 (#1892): the cap is a shape problem, and liveness is what hid it
# ==========================================================================


def _at_risk_cohort(pairs, *, age_days):
    """Rows inside the 74-86d band, oldest-first."""
    base = datetime.now(timezone.utc) - timedelta(days=age_days)
    return [
        _Row(oid, ticker, base + timedelta(hours=i))
        for i, (oid, ticker) in enumerate(pairs)
    ]


class TestAtRiskPass:
    """A one-way watermark cannot serve a population that expires behind it.

    The main cursor walks FORWARD through resolution_date while the retention
    floor walks forward behind it, so a row examined at 20 days old is never
    looked at again and dies at 86 regardless. Measured 2026-08-17: 15,712
    uncovered outcomes sit behind the watermark inside the window, matching the
    rail's own `empty_present + empty_unprobed` (15,792) — i.e. all of them.
    """

    def test_the_band_is_bounded_on_both_sides(self):
        # Gotcha #41 in both directions at once: a floor so the sweep never
        # spends itself competition-wide on provably gone rows, and cutoff-aware
        # live bounds so Pass 1 targets live outcomes nearest the live cutoff.
        assert ">= now() - make_interval(days => :purge_days)" in drain._AT_RISK_SQL
        assert "AND fm.resolution_date >= :live_cutoff" in drain._AT_RISK_SQL
        assert "AND fm.resolution_date <  :live_upper" in drain._AT_RISK_SQL
        assert "fm.resolution_date >= :cursor_date" in drain._COHORT_SQL
        assert "fm.resolution_date >= :cursor_date" in drain._REMAINING_SQL
        assert "fm.resolution_date >= :cursor_date" in drain._AT_RISK_SQL
        assert "fm.resolution_date >= :cursor_date" in drain._AT_RISK_COUNT_SQL

    def test_the_band_uses_the_measured_constants_not_hand_counts(self):
        # A predicate cannot consume a range written in prose (gotcha #35).
        for literal in ("74", "86"):
            assert literal not in drain._AT_RISK_SQL
            assert literal not in drain._AT_RISK_COUNT_SQL

    def test_the_band_is_ordered_closest_to_death_first(self):
        assert "ORDER BY fm.resolution_date ASC, fo.id ASC" in drain._AT_RISK_SQL

    def test_the_at_risk_pass_has_its_own_watermark(self):
        """Sharing the main cursor would make the two passes fight over one
        position and each would undo the other's progress."""
        state = drain._default_state()
        assert "at_risk_cursor_date" in state
        assert "at_risk_cursor_id" in state
        # Distinct keys, and the SQL reads the at-risk one.
        src = inspect.getsource(drain.run_cliff_drain)
        assert "_at_risk_cursor_params(state)" in src
        assert 'state["at_risk_cursor_id"] = int(row.outcome_id)' in src

    def test_at_risk_cursor_binds_a_datetime_not_an_iso_string(self):
        """#1884 again: asyncpg does not cast at a timestamptz bind, and a
        second watermark is a second chance to make the bind that self-blocked
        the entire rail for its whole life."""
        params = drain._at_risk_cursor_params({"at_risk_cursor_date": "2026-07-01"})
        assert isinstance(params["cursor_date"], datetime)
        assert params["cursor_date"].tzinfo is not None

    @pytest.mark.asyncio
    async def test_at_risk_rows_are_drained_and_their_watermark_advances(
        self, monkeypatch
    ):
        at_risk = _at_risk_cohort([(91, "KX-DYING")], age_days=80)
        captured = _install_fakes(
            monkeypatch,
            rows=[],
            at_risk_rows=at_risk,
            candles_by_ticker={"KX-DYING": [{"t": 1_750_000_000, "yes_price": 0.4}]},
            markets={},
        )

        result = await drain.run_cliff_drain(limit=40)

        assert result["run"]["at_risk_outcomes_seen"] == 1
        assert result["run"]["at_risk_with_history"] == 1
        assert result["run"]["snapshots_created"] == 1
        assert captured["state"]["at_risk_cursor_id"] == 91

    @pytest.mark.asyncio
    async def test_the_at_risk_pass_runs_before_the_main_pass(self, monkeypatch):
        """The reserve exists because a step promised 'later, bounded' is a
        step that never runs — poll_kalshi's empty-event backfill is sitting on
        exactly that promise and has never executed."""
        order = []

        at_risk = _at_risk_cohort([(101, "KX-BAND")], age_days=80)
        main = _cohort([(102, "KX-MAIN")])
        fakes = _install_fakes(
            monkeypatch, rows=main, at_risk_rows=at_risk,
            candles_by_ticker={}, markets={},
        )
        original = fakes["service"].get_market_candlesticks

        async def _tracking(ticker, **kwargs):
            order.append(ticker)
            return await original(ticker, **kwargs)

        fakes["service"].get_market_candlesticks = _tracking

        await drain.run_cliff_drain(limit=40)

        assert order == ["KX-BAND", "KX-MAIN"]

    @pytest.mark.asyncio
    async def test_the_at_risk_budget_is_a_fraction_of_the_run_not_the_whole(
        self, monkeypatch
    ):
        """Live-cutoff share beats inflow (300/hr at limit=400) without starving main."""
        fakes = _install_fakes(
            monkeypatch, rows=[], candles_by_ticker={}, markets={},
        )
        result = await drain.run_cliff_drain(limit=400)
        assert result["saturation"]["at_risk_limit"] == 300
        assert result["saturation"]["at_risk_limit"] < 400
        # And the query was actually issued with that bound.
        band = [
            p for p in fakes["session"].bound_params
            if p.get("live_upper") is not None and "limit" in p
        ]
        assert band and band[0]["limit"] == 300

    @pytest.mark.asyncio
    async def test_expiring_rows_left_by_a_capped_pass_are_partial_backlog(
        self, monkeypatch
    ):
        """A capped at-risk pass leaving rows near the live cutoff is a backlog, not a loss."""
        at_risk = _at_risk_cohort(
            [(200 + i, f"KX-{i}") for i in range(25)], age_days=84
        )
        _install_fakes(
            monkeypatch, rows=[], at_risk_rows=at_risk,
            candles_by_ticker={}, markets={},
            at_risk_count=_AtRiskCount(ahead=900, expiring_soon=120),
        )

        result = await drain.run_cliff_drain(limit=100, at_risk_limit=25)

        assert result["saturation"]["at_risk_cap_bound"] is True
        assert result["at_risk"]["expiring_soon"] == 120
        assert result["terminal"] == "partial"
        backlog = [n for n in result["notes"] if "LIVE-TIER BACKLOG" in n]
        assert len(backlog) == 1
        assert "120 uncovered outcome(s)" in backlog[0]
        assert "/historical/*" in backlog[0]
        assert all("LOSS" not in n for n in result["notes"])

    @pytest.mark.asyncio
    async def test_a_backlog_the_pass_worked_through_is_not_a_failure(
        self, monkeypatch
    ):
        """Rows left ahead of a pass that ran out of ROWS is a contradiction;
        only a pass that ran out of BUDGET is the rail failing."""
        at_risk = _at_risk_cohort([(301, "KX-ONE")], age_days=80)
        _install_fakes(
            monkeypatch, rows=_cohort([(302, "KX-MAIN")]), at_risk_rows=at_risk,
            candles_by_ticker={}, markets={},
            at_risk_count=_AtRiskCount(ahead=0, expiring_soon=0),
        )

        result = await drain.run_cliff_drain(limit=100, at_risk_limit=25)

        assert result["window"]["at_risk_days"] == AT_RISK_AGE_DAYS
        assert result["saturation"]["at_risk_cap_bound"] is False
        assert result["terminal"] == "partial"

    def test_an_unmeasurable_at_risk_count_never_trips_the_alarm(self):
        """A missing probe is a finding, not a zero — and not a red either."""
        assert drain._terminal(
            {"outcomes_seen": 5}, False, True, [],
            at_risk_expiring=None, at_risk_cap_bound=True,
        ) == "partial"


class TestCeleryAlertingOnFailedVerdict:
    """#14012 Item 3: a run ending ``terminal == 'failed'`` must raise to Celery."""

    def _patch_runtime(self, monkeypatch, summary):
        from app.tasks import redis_state

        recorded = []

        async def _fake_run(**kwargs):
            return summary

        monkeypatch.setattr(drain, "run_cliff_drain", _fake_run)
        monkeypatch.setattr(redis_state, "touch_worker_liveness", lambda *a, **k: None)
        monkeypatch.setattr(redis_state, "record_task_label", lambda *a, **k: None)
        monkeypatch.setattr(
            redis_state,
            "record_task_failure",
            lambda task_name, duration_ms, error, verdict="thrown", verdict_reason="", result_summary=None: recorded.append(
                ("failure", task_name, verdict, verdict_reason, result_summary)
            ),
        )
        monkeypatch.setattr(
            redis_state,
            "record_task_incomplete",
            lambda task_name, duration_ms, verdict, verdict_reason, result_summary=None: recorded.append(
                ("incomplete", task_name, verdict, verdict_reason, result_summary)
            ),
        )
        monkeypatch.setattr(
            redis_state,
            "record_task_success",
            lambda task_name, duration_ms, result_summary=None, verdict="complete", verdict_reason="": recorded.append(
                ("success", task_name, verdict, verdict_reason, result_summary)
            ),
        )
        return recorded

    def test_failed_terminal_records_summary_and_raises_for_celery(self, monkeypatch):
        from app.tasks import kalshi_cliff_drain
        from app.utils.task_verdict import TaskFailedVerdictError

        summary = {
            "terminal": "failed",
            "run": {"outcomes_seen": 0},
            "errors": ["run_error: canceling statement due to statement timeout"],
        }
        recorded = self._patch_runtime(monkeypatch, summary)

        with pytest.raises(TaskFailedVerdictError, match="statement timeout"):
            kalshi_cliff_drain(limit=10)

        assert len(recorded) == 1
        kind, task_name, verdict, _reason, stored_summary = recorded[0]
        assert kind == "failure"
        assert task_name == "kalshi_cliff_drain"
        assert verdict == "failed"
        assert stored_summary == summary

    @pytest.mark.parametrize("terminal", ["partial", "complete", "no_work"])
    def test_non_failed_terminals_return_without_raising(self, monkeypatch, terminal):
        from app.tasks import kalshi_cliff_drain

        summary = {"terminal": terminal, "run": {"outcomes_seen": 10}, "errors": []}
        self._patch_runtime(monkeypatch, summary)

        assert kalshi_cliff_drain(limit=10) == summary

    def test_at_risk_backlog_routes_through_run_cliff_drain_as_partial_without_raising(
        self, monkeypatch
    ):
        """Real ``run_cliff_drain`` returning ``terminal='partial'`` on capped live-tier backlog."""
        from app.tasks import kalshi_cliff_drain, redis_state

        recorded = []
        at_risk = _at_risk_cohort([(900 + i, f"KX-EXP-{i}") for i in range(25)], age_days=84)
        _install_fakes(
            monkeypatch,
            rows=[],
            at_risk_rows=at_risk,
            candles_by_ticker={},
            markets={},
            at_risk_count=_AtRiskCount(ahead=900, expiring_soon=120),
        )
        monkeypatch.setattr(redis_state, "touch_worker_liveness", lambda *a, **k: None)
        monkeypatch.setattr(redis_state, "record_task_label", lambda *a, **k: None)
        monkeypatch.setattr(
            redis_state,
            "record_task_failure",
            lambda task_name, duration_ms, error, verdict="thrown", verdict_reason="", result_summary=None: recorded.append(
                ("failure", task_name, verdict, result_summary)
            ),
        )
        monkeypatch.setattr(
            redis_state,
            "record_task_incomplete",
            lambda task_name, duration_ms, verdict, verdict_reason, result_summary=None: recorded.append(
                ("incomplete", task_name, verdict, result_summary)
            ),
        )

        result = kalshi_cliff_drain(limit=25)

        assert result["terminal"] == "partial"
        assert result["at_risk"]["expiring_soon"] == 120
        assert not any(entry[0] == "failure" for entry in recorded)
        assert recorded == [("incomplete", "kalshi_cliff_drain", "partial", result)]


class TestSaturation:
    """`outcomes_seen == limit` on every run is the signal, and nothing said so.

    Measured across 21 consecutive production runs (#1892): exactly 400 every
    single time. A rail quietly pinned at its cap looks identical to a rail
    comfortably keeping up.
    """

    @pytest.mark.asyncio
    async def test_a_run_that_hits_its_cap_says_so_loudly(self, monkeypatch):
        rows = _cohort([(400 + i, f"KX-S{i}") for i in range(5)])
        _install_fakes(monkeypatch, rows=rows, candles_by_ticker={}, markets={})

        result = await drain.run_cliff_drain(limit=5, at_risk_limit=0)

        assert result["saturation"]["cap_bound"] is True
        assert result["saturation"]["outcomes_seen"] == 5
        assert any("SATURATED" in n for n in result["notes"])

    @pytest.mark.asyncio
    async def test_a_run_under_its_cap_is_not_reported_as_saturated(
        self, monkeypatch
    ):
        rows = _cohort([(500, "KX-U")])
        _install_fakes(monkeypatch, rows=rows, candles_by_ticker={}, markets={})

        result = await drain.run_cliff_drain(limit=50, at_risk_limit=0)

        assert result["saturation"]["cap_bound"] is False
        assert not any("SATURATED" in n for n in result["notes"])

    @pytest.mark.asyncio
    async def test_the_streak_is_what_distinguishes_pinned_from_busy(
        self, monkeypatch
    ):
        """One capped run is a busy hour. Twenty-one is a cap-bound rail."""
        rows = _cohort([(600 + i, f"KX-T{i}") for i in range(3)])
        _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={},
            state={"cap_bound_streak": 20, "runs": 20},
        )

        result = await drain.run_cliff_drain(limit=3, at_risk_limit=0)

        assert result["saturation"]["cap_bound_streak"] == 21


class TestConvergence:
    """Is `remaining` FALLING — the question liveness cannot answer.

    Every instrument on both #1892 and #1586 asked whether the task was
    MOVING: runs incrementing, cursors distinct, fetch_errors zero, wraps
    advancing. All read healthy. Movement is not progress.
    """

    def test_one_point_is_not_a_trend(self):
        """#1892 was itself filed on a two-point 'trend' that reversed sign on
        the third reading. One point must never be read optimistically."""
        out = drain.convergence([{"run": 1, "at": "2026-08-17T00:00:00+00:00",
                                  "remaining": 100}])
        assert out["verdict"] == "insufficient_data"
        assert out["samples"] == 1

    def test_an_empty_ring_is_insufficient_not_converging(self):
        assert drain.convergence([])["verdict"] == "insufficient_data"

    def test_unmeasured_remainings_are_skipped_not_counted_as_zero(self):
        """A failed count reads as `None`; treating it as 0 would fake a
        collapse to an empty backlog."""
        out = drain.convergence([
            {"run": 1, "at": "2026-08-17T00:00:00+00:00", "remaining": None},
            {"run": 2, "at": "2026-08-17T01:00:00+00:00", "remaining": None},
        ])
        assert out["verdict"] == "insufficient_data"
        assert out["samples"] == 0

    def test_a_falling_backlog_is_converging(self):
        out = drain.convergence([
            {"run": 25, "at": "2026-08-15T22:00:00+00:00", "remaining": 121818},
            {"run": 65, "at": "2026-08-17T15:00:00+00:00", "remaining": 109830},
        ])
        assert out["verdict"] == "converging"
        assert out["span_runs"] == 40
        assert out["per_run"] == -299.7
        assert out["runs_to_empty"] == 366

    def test_a_rising_backlog_is_diverging(self):
        out = drain.convergence([
            {"run": 23, "at": "2026-08-15T18:00:00+00:00", "remaining": 121279},
            {"run": 25, "at": "2026-08-15T20:00:00+00:00", "remaining": 121818},
        ])
        assert out["verdict"] == "diverging"
        assert out["delta"] == 539

    def test_a_flat_backlog_is_neither(self):
        out = drain.convergence([
            {"run": 1, "at": "2026-08-17T00:00:00+00:00", "remaining": 1000},
            {"run": 20, "at": "2026-08-17T19:00:00+00:00", "remaining": 1005},
        ])
        assert out["verdict"] == "flat"

    def test_convergence_never_raises_on_a_poisoned_ring(self):
        """A metric that can crash the rail it measures is worse than no
        metric (ruling 039)."""
        assert drain.convergence("not a list")["verdict"] in (
            "insufficient_data", "unmeasured"
        )
        assert drain.convergence([{"remaining": "x"}, None])["verdict"] == (
            "insufficient_data"
        )

    @pytest.mark.asyncio
    async def test_saturated_and_not_converging_is_stated_in_one_note(
        self, monkeypatch
    ):
        """The exact conjunction gotcha #41 describes: a bounded run whose
        bound sits below its inflow. Neither half alone says it."""
        rows = _cohort([(700 + i, f"KX-C{i}") for i in range(2)])
        _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={},
            state={
                "runs": 5,
                "history": [
                    {"run": 1, "at": "2026-08-17T00:00:00+00:00", "remaining": 500},
                    {"run": 5, "at": "2026-08-17T04:00:00+00:00", "remaining": 500},
                ],
            },
            remaining_count=500,
        )

        result = await drain.run_cliff_drain(limit=2, at_risk_limit=0)

        assert result["saturation"]["cap_bound"] is True
        assert result["convergence"]["verdict"] in ("flat", "diverging")
        assert any("NOT CONVERGING" in n for n in result["notes"])

    @pytest.mark.asyncio
    async def test_the_ring_is_bounded(self, monkeypatch):
        captured = _install_fakes(
            monkeypatch, rows=[], candles_by_ticker={}, markets={},
            state={"history": [
                {"run": i, "at": "2026-08-17T00:00:00+00:00", "remaining": i}
                for i in range(200)
            ]},
        )
        await drain.run_cliff_drain(limit=10, at_risk_limit=0)
        assert len(captured["state"]["history"]) == drain.CONVERGENCE_RING


class TestDegenerateCandles:
    """"No candles came back" and "every candle was 0 or 1" are not one fact."""

    @pytest.mark.asyncio
    async def test_all_degenerate_prices_are_not_reported_as_never_traded(
        self, monkeypatch
    ):
        rows = _cohort([(800, "KX-DEGEN")])
        _install_fakes(
            monkeypatch, rows=rows, markets={},
            candles_by_ticker={"KX-DEGEN": [
                {"t": 1_750_000_000, "yes_price": 0.0},
                {"t": 1_750_003_600, "yes_price": 1.0},
            ]},
        )

        result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert result["run"]["degenerate_candles"] == 1
        assert result["run"]["empty_present"] == 0
        assert result["run"]["snapshots_created"] == 0


class TestProgressEndpointBudget:
    """#1892 §2: this issue's own instrument H12'd for two days.

    `cliff_drain_progress` fired sequential probes at 25s EACH against
    Heroku's 30s hard router cap, so once any two were slow the endpoint could
    not succeed at all.
    """

    def test_the_probe_budgets_sum_to_under_the_router_cap(self):
        probes = 3  # remaining + at_risk + census
        assert drain.PROGRESS_PROBE_TIMEOUT_S * probes < 30

    def test_the_human_path_is_tighter_than_the_task_path(self):
        assert drain.PROGRESS_PROBE_TIMEOUT_S < drain.TASK_PROBE_TIMEOUT_S

    def test_progress_passes_the_tighter_budget_to_every_probe(self):
        src = inspect.getsource(drain.cliff_drain_progress)
        assert src.count("timeout_s=PROGRESS_PROBE_TIMEOUT_S") == 3


class TestSplitAtRiskAndDiagnosticProbes:
    """#14012 Part 2a: split count queries + age-band and 7d crossed-line probes."""

    def test_all_count_queries_use_materialized_lateral_and_constants(self):
        """Every count probe avoids full-table seq scans and hard-coded day counts."""
        queries = (
            drain._REMAINING_SQL,
            drain._AT_RISK_COUNT_SQL,
            drain._AT_RISK_EXPIRING_COUNT_SQL,
            drain._AT_RISK_AHEAD_COUNT_SQL,
            drain._AT_RISK_HISTORICAL_COUNT_SQL,
            drain._AGE_BAND_COUNT_SQL,
            drain._CROSSED_LINE_7D_SQL,
            drain._CENSUS_SQL,
        )
        for sql in queries:
            assert "matched_markets AS MATERIALIZED" in sql
            assert "CROSS JOIN LATERAL" in sql
            for literal in ("47", "61", "68", "74", "86", "93"):
                assert literal not in sql

    def test_ahead_timeout_preserves_expiring_count_and_records_partial_backlog(
        self, monkeypatch
    ):
        """A slow full-band ahead scan must not blank the <= 2d expiring backlog count."""
        from app.tasks import kalshi_cliff_drain, redis_state

        at_risk = _at_risk_cohort(
            [(950 + i, f"KX-ISO-{i}") for i in range(25)], age_days=84
        )
        _install_fakes(
            monkeypatch,
            rows=[],
            at_risk_rows=at_risk,
            candles_by_ticker={},
            markets={},
            at_risk_count=_AtRiskCount(ahead=900, expiring_soon=120),
            fail_markers={
                "/* at_risk_ahead_count */": TimeoutError("statement timeout")
            },
        )
        recorded = []
        monkeypatch.setattr(redis_state, "touch_worker_liveness", lambda *a, **k: None)
        monkeypatch.setattr(redis_state, "record_task_label", lambda *a, **k: None)
        monkeypatch.setattr(
            redis_state,
            "record_task_incomplete",
            lambda task_name, duration_ms, verdict, verdict_reason, result_summary=None: recorded.append(
                (task_name, verdict, result_summary)
            ),
        )

        summary = kalshi_cliff_drain(limit=25)

        assert len(recorded) == 1
        assert summary["terminal"] == "partial"
        assert summary["at_risk"]["expiring_soon"] == 120
        assert summary["at_risk"]["ahead"] is None
        assert "ahead_error" in summary["at_risk"]

    @pytest.mark.asyncio
    async def test_expiring_timeout_returns_none_never_zero_and_keeps_ahead(
        self, monkeypatch
    ):
        """Expiring timeout reports None (not 0) without false-tripping failed."""
        at_risk = _at_risk_cohort(
            [(980 + i, f"KX-EXPTO-{i}") for i in range(25)], age_days=84
        )
        _install_fakes(
            monkeypatch,
            rows=_cohort([(979, "KX-MAIN")]),
            at_risk_rows=at_risk,
            candles_by_ticker={},
            markets={},
            at_risk_count=_AtRiskCount(ahead=500, expiring_soon=10),
            fail_markers={
                "/* at_risk_expiring_count */": TimeoutError("statement timeout")
            },
        )

        res = await drain.run_cliff_drain(limit=25)

        assert res["terminal"] == "partial"
        assert res["at_risk"]["expiring_soon"] is None
        assert res["at_risk"]["ahead"] == 500
        assert "expiring_error" in res["at_risk"]

    @pytest.mark.asyncio
    async def test_progress_budget_skips_ahead_when_expiring_exhausts_window(
        self, monkeypatch
    ):
        """Under PROGRESS_PROBE_TIMEOUT_S, exhausted budget skips the ahead query cleanly."""
        captured = _install_fakes(
            monkeypatch,
            rows=[],
            candles_by_ticker={},
            markets={},
            at_risk_count=_AtRiskCount(ahead=500, expiring_soon=2),
        )
        ticks = iter([100.0, 100.0, 107.0])
        monkeypatch.setattr(drain, "_monotonic", lambda: next(ticks, 107.0))

        res = await drain._count_at_risk(
            drain._default_state(), timeout_s=drain.PROGRESS_PROBE_TIMEOUT_S
        )

        assert res["expiring_soon"] == 2
        assert res["ahead"] is None
        assert "budget exhausted" in res["ahead_error"]
        assert len(captured["session"].bound_params) == 1

    def test_post_drain_count_budget_fits_inside_task_soft_limit_margin(self):
        """Shared post-drain count budget must fit inside (soft_time_limit - drain_deadline)."""
        from app.tasks import celery_app

        task = celery_app.tasks["app.tasks.kalshi_cliff_drain"]
        assert task.soft_time_limit == 900
        src = inspect.getsource(task.run)
        assert "+ 780" in src
        margin = task.soft_time_limit - drain.DRAIN_DEADLINE_S
        assert drain.POST_DRAIN_COUNT_BUDGET_S < margin
        assert drain.TASK_PROBE_TIMEOUT_S <= drain.POST_DRAIN_COUNT_BUDGET_S
        assert drain.TASK_PROBE_TIMEOUT_S * 3 <= drain.POST_DRAIN_COUNT_BUDGET_S

    @pytest.mark.asyncio
    async def test_shared_post_drain_budget_clamps_statements_and_aborts_diagnostics(
        self, monkeypatch
    ):
        """Post-drain probes share one deadline and stop diagnostics on the first failure."""
        rows = _cohort([(1010, "KX-B1")])

        # Scenario A: clock advances inside verdict counts so remaining budget drops
        # to 12s before diagnostics and expires after the first band.
        captured_a = _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={},
            markets={},
            at_risk_count=_AtRiskCount(ahead=4, expiring_soon=0),
            remaining_count=10,
            age_band_counts={(0, 33): 11, (33, 47): 22, (47, 84): 33, (84, 86): 44},
            crossed_7d=_Crossed7dCount(total_crossed=55),
        )
        # time.monotonic calls (when include_diagnostics=True):
        # 1: started; 2: loop check (drains 1 row before deadline);
        # 3: the older pass asks for time (#683): 1 s is left, so it does not run;
        # 4: count_deadline now_m (=790 -> deadline+90=870 caps remaining window to 80s);
        # 5: expiring rem; 6: ahead rem; 7: historical rem; 8: remaining rem;
        # 9: band1 rem; 10+: band2 exhausted
        clock_a = iter(
            [0.0, 779.0, 779.0, 790.0, 790.0, 810.0, 825.0, 840.0, 865.0, 880.0]
        )
        monkeypatch.setattr(drain, "_monotonic", lambda: next(clock_a, 880.0))

        res_a = await drain.run_cliff_drain(
            limit=10, at_risk_limit=0, deadline=780.0, include_diagnostics=True
        )
        assert res_a["terminal"] == "partial"
        assert res_a["at_risk"]["expiring_soon"] == 0
        assert res_a["at_risk"]["ahead"] == 4
        assert res_a["remaining"]["count"] == 10
        assert res_a["age_bands"]["bands"]["young"]["count"] == 11
        assert res_a["age_bands"]["bands"]["early_look"]["count"] is None
        assert res_a["age_bands"]["bands"]["at_risk_non_expiring"]["count"] is None
        assert res_a["age_bands"]["bands"]["at_risk_expiring"]["count"] is None
        assert res_a["crossed_7d"]["total_crossed"] is None
        assert "error" in res_a["crossed_7d"]
        # Probe statement budgets recorded after main drain loop:
        # Main loop (60000), expiring (min(30, 80)=30s), ahead (30s), historical (30s),
        # remaining (30s), band1 (min(30, 5)=5s).
        probe_budgets_ms = [b["statement_timeout_ms"] for b in captured_a["budgets"][1:]]
        assert probe_budgets_ms == [30_000, 30_000, 30_000, 30_000, 5_000]

        # Scenario B: first age band fails on timeout -> bands 2..4 & crossed_7d skipped (0 DB queries).
        captured_b = _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={},
            markets={},
            fail_markers={"/* age_band_count */": TimeoutError("band timeout")},
        )
        res_b = await drain.run_cliff_drain(
            limit=10, at_risk_limit=0, include_diagnostics=True
        )
        assert res_b["terminal"] == "partial"
        assert res_b["age_bands"].get("stopped_early") is True
        assert all(
            b["count"] is None and "error" in b
            for b in res_b["age_bands"]["bands"].values()
        )
        assert res_b["crossed_7d"]["total_crossed"] is None
        assert "error" in res_b["crossed_7d"]
        # Only 1 age_band_count call and 0 crossed_line_7d calls executed!
        age_calls = [
            p for p in captured_b["session"].bound_params
            if "min_age_days" in p
        ]
        crossed_calls = [
            p for p in captured_b["session"].bound_params
            if "window_start_days" in p
        ]
        assert len(age_calls) == 1
        assert len(crossed_calls) == 0

    @pytest.mark.asyncio
    async def test_count_at_risk_binds_expiry_edge_and_reports_exact_cap(
        self, monkeypatch
    ):
        """Expiry probe binds ``live_expiry_edge = live_cutoff + grace`` and flags cap."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=61)
        monkeypatch.setattr(drain, "_AT_RISK_COUNT_CAP", 5)
        monkeypatch.setattr(drain, "_REMAINING_CAP", 5)
        captured = _install_fakes(
            monkeypatch,
            rows=[],
            candles_by_ticker={},
            markets={},
            at_risk_count=_AtRiskCount(ahead=5, expiring_soon=5, historical_only=5),
            remaining_count=5,
        )

        at_risk = await drain._count_at_risk(
            drain._default_state(), live_cutoff=cutoff
        )
        rem = await drain._count_remaining(drain._default_state())
        assert at_risk["expiring_capped"] is True
        assert at_risk["ahead_capped"] is True
        assert at_risk["historical_capped"] is True
        assert rem["capped"] is True

        exp_binds = [
            p for p in captured["session"].bound_params
            if "live_expiry_edge" in p
        ]
        assert exp_binds
        assert exp_binds[0]["live_cutoff"] == cutoff
        assert exp_binds[0]["live_expiry_edge"] == cutoff + timedelta(
            days=drain.AT_RISK_GRACE_DAYS
        )

        _install_fakes(
            monkeypatch,
            rows=[],
            candles_by_ticker={},
            markets={},
            at_risk_count=_AtRiskCount(ahead=4, expiring_soon=4, historical_only=4),
            remaining_count=4,
        )
        at_risk_under = await drain._count_at_risk(
            drain._default_state(), live_cutoff=cutoff
        )
        rem_under = await drain._count_remaining(drain._default_state())
        assert at_risk_under["expiring_capped"] is False
        assert at_risk_under["ahead_capped"] is False
        assert at_risk_under["historical_capped"] is False
        assert rem_under["capped"] is False

    @pytest.mark.asyncio
    async def test_age_bands_and_crossed_7d_in_summary_and_degrade_gracefully(
        self, monkeypatch
    ):
        rows = _cohort([(1001, "KX-D1")])
        _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={},
            markets={},
            age_band_counts={
                (0, 33): 4000,
                (33, 47): 1200,
                (47, 84): 800,
                (84, 86): 50,
            },
            crossed_7d=_Crossed7dCount(
                total_crossed=500,
                saved_history=120,
                unsaved_zero_volume=300,
                unsaved_positive_volume=60,
                unsaved_volume_unknown=20,
            ),
        )

        ok = await drain.run_cliff_drain(
            limit=10, at_risk_limit=0, include_diagnostics=True
        )
        assert ok["terminal"] == "partial"
        assert ok["age_bands"]["bands"]["young"]["count"] == 4000
        assert ok["age_bands"]["bands"]["early_look"]["count"] == 1200
        assert ok["age_bands"]["bands"]["at_risk_non_expiring"]["count"] == 800
        assert ok["age_bands"]["bands"]["at_risk_expiring"]["count"] == 50
        assert ok["crossed_7d"] == {
            "window_days": 7,
            "total_crossed": 500,
            "saved_history": 120,
            "unsaved_zero_volume": 300,
            "unsaved_positive_volume": 60,
            "unsaved_volume_unknown": 20,
        }

        _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={},
            markets={},
            fail_markers={
                "/* crossed_line_7d */": TimeoutError("7d timeout"),
            },
        )
        degraded = await drain.run_cliff_drain(
            limit=10, at_risk_limit=0, include_diagnostics=True
        )
        assert degraded["terminal"] == "partial"
        assert degraded["crossed_7d"]["total_crossed"] is None
        assert "error" in degraded["crossed_7d"]


def _archive(ts=1_577_836_800, price="0.4200"):
    return [{"end_period_ts": ts, "price": {"close": price}}]


class TestOlderPass683:
    """Outcomes that settled before the 86-day line get their history from the
    venue's archive, newest first, in the time the other two passes left."""

    @pytest.fixture(autouse=True)
    def _no_waiting(self, monkeypatch):
        monkeypatch.setattr(drain, "HISTORICAL_PACING_S", 0.0)

    def _fakes(self, monkeypatch, ages, *, state=None, errors=None, main=(), archive=None):
        now = datetime.now(timezone.utc)
        rows = [_Row(oid, f"KX-{oid}", now - timedelta(days=age)) for oid, age in ages]
        if archive is None:
            archive = {r.ticker: _archive() for r in rows}
        fakes = _install_fakes(
            monkeypatch, rows=list(main), candles_by_ticker={}, markets={}, state=state,
            historical_candles_by_ticker=archive, historical_errors=errors,
        )
        fakes["session"].older_rows = rows
        return fakes

    @staticmethod
    def _asked(fakes):
        return [call[0] for call in fakes["service"].historical_candle_calls]

    @pytest.mark.asyncio
    async def test_an_outcome_from_200_days_ago_is_read_from_the_archive_once(
        self, monkeypatch
    ):
        state = {}
        for _ in range(drain.OLDER_MAX_SLICES):
            fakes = self._fakes(monkeypatch, [(5001, 200)], state=state)
            result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)
            state = fakes["state"]
            if self._asked(fakes):
                break
        assert self._asked(fakes) == ["KX-5001"]
        assert fakes["service"].candle_calls == []
        assert result["older"]["outcomes_seen"] == result["older"]["with_history"] == 1
        assert result["older"]["snapshots_created"] == 1
        assert result["cumulative"]["older_with_history"] == 1

        again = self._fakes(monkeypatch, [(5001, 200)], state=state)
        await drain.run_cliff_drain(limit=10, at_risk_limit=0)
        assert self._asked(again) == []

    @pytest.mark.asyncio
    async def test_it_walks_back_newest_first_and_never_repeats_a_row(self, monkeypatch):
        monkeypatch.setattr(drain, "OLDER_LIMIT", 2)
        ages = [(1, 87), (2, 88), (3, 90), (4, 101), (5, 102)]
        state, asked = {}, []
        for _ in range(6):
            fakes = self._fakes(monkeypatch, ages, state=state)
            await drain.run_cliff_drain(limit=10, at_risk_limit=0)
            state = fakes["state"]
            asked += self._asked(fakes)
        assert asked == ["KX-1", "KX-2", "KX-3", "KX-4", "KX-5"]

    @pytest.mark.asyncio
    async def test_it_is_skipped_when_too_little_time_is_left(self, monkeypatch):
        fakes = self._fakes(
            monkeypatch, [(5001, 87)], main=_cohort([(1, "KX-MAIN")])
        )
        deadline = drain._monotonic() + drain.OLDER_MIN_TIME_LEFT_S - 1
        result = await drain.run_cliff_drain(
            limit=10, at_risk_limit=0, deadline=deadline
        )
        assert fakes["session"].older_queries == 0
        assert result["older"]["stopped"] == "no_time_left"
        assert result["run"]["outcomes_seen"] == 1

    @pytest.mark.asyncio
    async def test_its_counts_stay_out_of_the_main_numbers(self, monkeypatch):
        self._fakes(monkeypatch, [(5001, 87), (5002, 88)])
        result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)
        assert result["run"]["older_outcomes_seen"] == 2
        for key in ("outcomes_seen", "outcomes_with_history", "snapshots_created",
                    "historical_tier_outcomes"):
            assert result["run"][key] == 0, key
        assert result["saturation"]["cap_bound"] is False

    @pytest.mark.asyncio
    async def test_a_failed_read_is_asked_again_and_then_passed(self, monkeypatch):
        """KX-9 always fails while the main pass is answered; KX-8 waits behind it.
        (The main pass's own row is old enough to be read from the archive too.)"""
        state, asked = {}, []
        for _ in range(drain.OLDER_MAX_TRIES + 1):
            fakes = self._fakes(
                monkeypatch, [(9, 87), (8, 88)], state=state,
                main=_cohort([(1, "KX-MAIN")]),
                errors={"KX-9": RuntimeError("bad request")},
                archive={"KX-8": []},
            )
            result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)
            state = fakes["state"]
            asked.append(self._asked(fakes))
            assert result["terminal"] != "failed"
        held = ["KX-MAIN", "KX-9", "KX-8"]
        assert asked == [held] * drain.OLDER_MAX_TRIES + [["KX-MAIN"]]

    @pytest.mark.asyncio
    async def test_an_outage_never_makes_it_step_over_an_outcome(self, monkeypatch):
        state = {}
        down = {f"KX-{oid}": RuntimeError("503") for oid in (9, 8, 7, 6)}
        for _ in range(drain.OLDER_MAX_TRIES * 2):
            fakes = self._fakes(
                monkeypatch, [(9, 87), (8, 88), (7, 89), (6, 90)], state=state,
                errors=dict(down),
            )
            result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)
            state = fakes["state"]
            assert self._asked(fakes) == ["KX-9", "KX-8", "KX-7"]
            assert result["older"]["stopped"] == "venue_errors"
        back = self._fakes(monkeypatch, [(9, 87)], state=state)
        await drain.run_cliff_drain(limit=10, at_risk_limit=0)
        assert self._asked(back) == ["KX-9"]

    @pytest.mark.asyncio
    async def test_a_failed_page_keeps_its_place_and_the_runs_verdict(self, monkeypatch):
        fakes = self._fakes(
            monkeypatch, [(5001, 87)], main=_cohort([(1, "KX-MAIN")])
        )
        fakes["session"]._fail_markers = {"/* older_pass */": RuntimeError("timeout")}
        result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)
        assert result["older"]["stopped"] == "error"
        assert result["terminal"] == "partial" and result["errors"] == []
        assert fakes["state"]["older_cursor_date"] is None
        assert fakes["state"]["cursor_id"] == 1

    @pytest.mark.asyncio
    async def test_it_ends_when_it_reaches_the_start_of_the_archive(self, monkeypatch):
        state = {"older_cursor_date": "2021-05-30T00:00:00+00:00", "older_cursor_id": 0}
        fakes = self._fakes(monkeypatch, [(5001, 87)], state=state)
        result = await drain.run_cliff_drain(limit=10, at_risk_limit=0)
        assert fakes["session"].older_queries == 0
        assert result["older"]["exhausted"] is True

    def test_it_starts_at_the_line_and_never_at_the_epoch(self):
        line = datetime(2020, 6, 1, tzinfo=timezone.utc)
        start = {"cursor_date": line, "cursor_id": 0}
        assert drain._older_cursor_params(drain._default_state(), line) == start
        assert drain._older_cursor_params({"older_cursor_date": "junk"}, line) == start

    def test_only_settled_kalshi_outcomes_without_prices_before_the_line(self):
        sql = " ".join(drain._OLDER_SQL.split())
        assert "fm.source = 'kalshi' AND fm.status = 'resolved'" in sql
        assert "fm.resolution_date < now() - make_interval(days => :purge_days)" in sql
        assert "NOT EXISTS ( SELECT 1 FROM futures_odds_snapshots" in sql
        assert "ORDER BY fm.resolution_date DESC, sub.id DESC" in sql


class TestHistoricalCutoffRouting14296:
    """#14296: cutoff-aware live vs historical tier routing & truthful reporting."""

    @pytest.mark.asyncio
    async def test_cutoff_routing_live_before_cutoff_historical_after_cutoff(
        self, monkeypatch
    ):
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        old_row = _Row(2001, "KX-OLD-85D", now - timedelta(days=85))
        young_row = _Row(2002, "KX-NEW-30D", now - timedelta(days=30))

        # Raw archive candle format (no `_dollars` suffix); includes a previous-only row to drop.
        archive_candles = [
            {
                "end_period_ts": 1_757_260_800,
                "price": {"previous": "0.5500", "close": None},
                "yes_bid": {},
                "yes_ask": {},
            },
            {
                "end_period_ts": 1_757_264_400,
                "price": {"close": "0.4200"},
                "yes_bid": {"close": "0.4100"},
                "yes_ask": {"close": "0.4300"},
            },
        ]
        fakes = _install_fakes(
            monkeypatch,
            rows=[old_row, young_row],
            candles_by_ticker={
                "KX-NEW-30D": [{"t": 1_762_000_000, "yes_price": 0.65}],
            },
            markets={},
            historical_cutoff=cutoff,
            historical_candles_by_ticker={"KX-OLD-85D": archive_candles},
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["window"]["cutoff_source"] == "kalshi_api"
        assert res["run"]["historical_tier_outcomes"] == 1
        assert res["run"]["historical_tier_with_history"] == 1
        assert res["run"]["live_tier_outcomes"] == 1
        assert res["run"]["live_tier_with_history"] == 1
        assert res["run"]["snapshots_created"] == 2
        assert [c[0] for c in fakes["service"].historical_candle_calls] == [
            "KX-OLD-85D"
        ]
        assert [c[0] for c in fakes["service"].candle_calls] == ["KX-NEW-30D"]

    @pytest.mark.asyncio
    async def test_live_404_falls_back_to_historical_tier(self, monkeypatch):
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        row = _Row(2010, "KX-EARLY-ARCHIVED-55D", now - timedelta(days=55))
        _install_fakes(
            monkeypatch,
            rows=[row],
            candles_by_ticker={},
            markets={},  # get_market -> None (404 on live)
            historical_cutoff=cutoff,
            historical_candles_by_ticker={
                "KX-EARLY-ARCHIVED-55D": [
                    {"end_period_ts": 1_760_000_000, "price": {"close": "0.3700"}}
                ]
            },
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["run"]["live_fallback_to_historical"] == 1
        assert res["run"]["snapshots_created"] == 1
        assert res["run"]["empty_purged"] == 0

    @pytest.mark.asyncio
    async def test_historical_404_marks_empty_purged_and_429_retries_then_errors(
        self, monkeypatch
    ):
        import httpx

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        req = httpx.Request("GET", "https://api.elections.kalshi.com/trade-api/v2/historical")
        err_404 = httpx.HTTPStatusError(
            "not found", request=req, response=httpx.Response(404, request=req)
        )
        err_429 = httpx.HTTPStatusError(
            "rate limit", request=req, response=httpx.Response(429, request=req)
        )

        monkeypatch.setattr(drain, "HISTORICAL_429_RETRY_S", 0.0)
        rows = [
            _Row(2020, "KX-H404", now - timedelta(days=80)),
            _Row(2021, "KX-H429-FAIL", now - timedelta(days=79)),
        ]
        fakes = _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={},
            markets={},
            historical_cutoff=cutoff,
            historical_errors={
                "KX-H404": err_404,
                "KX-H429-FAIL": [err_429, err_429],
            },
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["run"]["empty_purged"] == 1
        assert res["run"]["fetch_errors"] == 1
        assert len(
            [c for c in fakes["service"].historical_candle_calls if c[0] == "KX-H429-FAIL"]
        ) == 2

    @pytest.mark.asyncio
    async def test_cutoff_fetch_failure_falls_back_to_measured_constant(
        self, monkeypatch
    ):
        from app.utils.kalshi_retention import OBSERVED_HISTORICAL_CUTOFF_AGE_DAYS

        now = datetime.now(timezone.utc)
        old_row = _Row(
            2030,
            "KX-OLD-FALLBACK",
            now - timedelta(days=OBSERVED_HISTORICAL_CUTOFF_AGE_DAYS + 5),
        )
        young_row = _Row(
            2031,
            "KX-YOUNG-30D-FALLBACK",
            now - timedelta(days=30),
        )
        fakes = _install_fakes(
            monkeypatch,
            rows=[old_row, young_row],
            candles_by_ticker={
                "KX-YOUNG-30D-FALLBACK": [
                    {"t": 1_762_000_000, "yes_price": 0.45}
                ]
            },
            markets={},
            cutoff_error=RuntimeError("cutoff endpoint unavailable"),
            historical_candles_by_ticker={
                "KX-OLD-FALLBACK": [
                    {"end_period_ts": 1_757_264_400, "price": {"close": "0.5200"}}
                ]
            },
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["window"]["cutoff_source"] == "fallback_constant"
        assert res["run"]["historical_tier_outcomes"] == 1
        assert res["run"]["live_tier_outcomes"] == 1
        assert res["run"]["snapshots_created"] == 2
        assert [c[0] for c in fakes["service"].historical_candle_calls] == [
            "KX-OLD-FALLBACK"
        ]
        assert [c[0] for c in fakes["service"].candle_calls] == [
            "KX-YOUNG-30D-FALLBACK"
        ]

    @pytest.mark.asyncio
    async def test_at_risk_pass_targets_live_cutoff_not_already_historical(
        self, monkeypatch
    ):
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        fakes = _install_fakes(
            monkeypatch,
            rows=[],
            candles_by_ticker={},
            markets={},
            historical_cutoff=cutoff,
        )

        await drain.run_cliff_drain(limit=100)

        pass_binds = [
            p for p in fakes["session"].bound_params
            if "live_upper" in p and "limit" in p
        ]
        assert pass_binds
        assert pass_binds[0]["live_cutoff"] == cutoff
        assert pass_binds[0]["live_upper"] > cutoff

    @pytest.mark.asyncio
    async def test_live_tier_backlog_note_splits_live_expiring_and_historical_only(
        self, monkeypatch
    ):
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        at_risk = [_Row(2040 + i, f"KX-L-{i}", cutoff + timedelta(hours=12)) for i in range(10)]
        _install_fakes(
            monkeypatch,
            rows=[],
            at_risk_rows=at_risk,
            candles_by_ticker={},
            markets={},
            historical_cutoff=cutoff,
            at_risk_count=_AtRiskCount(ahead=300, expiring_soon=120, historical_only=6486),
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=10)

        assert res["terminal"] == "partial"
        backlog = [n for n in res["notes"] if "LIVE-TIER BACKLOG" in n]
        assert len(backlog) == 1
        assert "120 uncovered outcome(s)" in backlog[0]
        assert "/historical/*" in backlog[0]
        assert "6486 uncovered outcome(s)" in backlog[0]
        assert "historical-only" in backlog[0]
        assert all("LOSS" not in n for n in res["notes"])
        assert "nothing recovers them afterwards" not in backlog[0]

    @pytest.mark.asyncio
    async def test_default_hourly_run_skips_heavy_age_bands_and_crossed_7d(
        self, monkeypatch
    ):
        rows = _cohort([(2060, "KX-SKIP-DIAG")])
        captured = _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={},
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["age_bands"]["skipped"] is True
        assert res["crossed_7d"]["skipped"] is True
        age_calls = [p for p in captured["session"].bound_params if "min_age_days" in p]
        crossed_calls = [
            p for p in captured["session"].bound_params if "window_start_days" in p
        ]
        assert age_calls == []
        assert crossed_calls == []

    @pytest.mark.asyncio
    async def test_summary_log_appends_plus_when_bounded_counts_hit_cap(
        self, monkeypatch, caplog
    ):
        """Fable #14296: log '<cap>+' when remaining or at-risk counts hit their cap."""
        import logging

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        _install_fakes(
            monkeypatch,
            rows=[],
            candles_by_ticker={},
            markets={},
            historical_cutoff=cutoff,
            remaining_count=drain._REMAINING_CAP,
            at_risk_count=_AtRiskCount(
                ahead=drain._AT_RISK_COUNT_CAP,
                expiring_soon=drain._AT_RISK_COUNT_CAP,
                historical_only=9999,
            ),
        )

        with caplog.at_level(logging.INFO, logger=drain.logger.name):
            await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        summary_lines = [
            r.message for r in caplog.records if r.message.startswith("cliff drain: terminal=")
        ]
        assert len(summary_lines) == 1
        line = summary_lines[0]
        assert f"remaining={drain._REMAINING_CAP}+" in line
        assert f"at_risk_ahead={drain._AT_RISK_COUNT_CAP}+" in line
        assert f"expiring={drain._AT_RISK_COUNT_CAP}+" in line
        assert "hist_only=9999 " in line

        assert drain._format_capped_count(None, True) is None

    @pytest.mark.asyncio
    async def test_opening_probabilities_set_counts_only_outcomes_gaining_opening_reading_14296(
        self, monkeypatch, caplog
    ):
        """#14296 / #14310 follow-up: count outcomes that gain an opening reading."""
        import logging

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        rows = [
            _Row(3001, "KX-OPEN-NEW", cutoff - timedelta(days=2)),
            _Row(3002, "KX-OPEN-EXISTS", cutoff - timedelta(days=1)),
        ]
        t_candle = int((cutoff - timedelta(days=3)).timestamp())
        candles = {
            "KX-OPEN-NEW": [{"end_period_ts": t_candle, "price": {"close": "0.4300"}, "yes_bid": {"close": "0.4200"}, "yes_ask": {"close": "0.4400"}}],
            "KX-OPEN-EXISTS": [{"end_period_ts": t_candle, "price": {"close": "0.6200"}, "yes_bid": {"close": "0.6100"}, "yes_ask": {"close": "0.6300"}}],
        }
        # Only outcome 3001 gained an opening reading (rowcount=1); 3002 already had one (rowcount=0).
        _install_fakes(
            monkeypatch,
            rows=rows,
            candles_by_ticker={},
            markets={},
            historical_cutoff=cutoff,
            historical_candles_by_ticker=candles,
            opening_rowcount_fn=lambda p: 1 if (p or {}).get("id") == 3001 else 0,
        )

        async def _fake_filter(_sess, batch):
            return list(batch)

        async def _fake_dirty(*_a, **_kw):
            return None

        monkeypatch.setattr(
            "app.utils.futures_snapshot_dedup.filter_new_snapshot_rows", _fake_filter
        )
        monkeypatch.setattr(
            "app.services.futures_chart_cache.mark_futures_chart_cache_dirty", _fake_dirty
        )

        with caplog.at_level(logging.INFO, logger=drain.logger.name):
            res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["run"]["outcomes_with_history"] == 2
        assert res["run"]["opening_probabilities_set"] == 1
        assert res["cumulative"]["opening_probabilities_set"] == 1
        summary_lines = [
            r.message for r in caplog.records if r.message.startswith("cliff drain: terminal=")
        ]
        assert len(summary_lines) == 1
        assert "opening_set=1 " in summary_lines[0]
        assert drain._format_capped_count(0, False) == 0

    @pytest.mark.asyncio
    async def test_historical_404_near_cutoff_falls_back_to_live_tier(self, monkeypatch):
        """#14296 / #14310 follow-up: archive 404 near cutoff tries the live tier."""
        import httpx

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        req = httpx.Request("GET", "https://api.elections.kalshi.com/trade-api/v2/historical")
        err_404 = httpx.HTTPStatusError(
            "not found", request=req, response=httpx.Response(404, request=req)
        )
        t_candle = int((cutoff - timedelta(days=2)).timestamp())
        fakes = _install_fakes(
            monkeypatch,
            rows=[_Row(3010, "KX-BOUNDARY-1D", cutoff - timedelta(days=1))],
            candles_by_ticker={
                "KX-BOUNDARY-1D": [{"t": t_candle, "yes_price": 0.58}],
            },
            markets={},
            historical_cutoff=cutoff,
            historical_errors={"KX-BOUNDARY-1D": err_404},
            opening_rowcount_fn=lambda _p: 1,
        )

        async def _fake_filter(_sess, batch):
            return list(batch)

        async def _fake_dirty(*_a, **_kw):
            return None

        monkeypatch.setattr(
            "app.utils.futures_snapshot_dedup.filter_new_snapshot_rows", _fake_filter
        )
        monkeypatch.setattr(
            "app.services.futures_chart_cache.mark_futures_chart_cache_dirty", _fake_dirty
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["run"]["historical_tier_outcomes"] == 1
        assert res["run"]["historical_fallback_to_live"] == 1
        assert res["run"]["live_tier_outcomes"] == 1
        assert res["run"]["live_tier_with_history"] == 1
        assert res["run"]["snapshots_created"] == 1
        assert res["run"]["opening_probabilities_set"] == 1
        assert res["run"]["empty_purged"] == 0
        assert res["cumulative"]["historical_fallback_to_live"] == 1
        assert [c[0] for c in fakes["service"].historical_candle_calls] == ["KX-BOUNDARY-1D"]
        assert [c[0] for c in fakes["service"].candle_calls] == ["KX-BOUNDARY-1D"]

    @pytest.mark.asyncio
    async def test_historical_404_near_cutoff_live_empty_present_not_purged(
        self, monkeypatch
    ):
        """#14296: archive 404 near cutoff with empty live candles checks get_market."""
        import httpx

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        req = httpx.Request("GET", "https://api.elections.kalshi.com/trade-api/v2/historical")
        err_404 = httpx.HTTPStatusError(
            "not found", request=req, response=httpx.Response(404, request=req)
        )
        fakes = _install_fakes(
            monkeypatch,
            rows=[_Row(3011, "KX-BOUNDARY-EMPTY", cutoff - timedelta(days=2))],
            candles_by_ticker={},
            markets={"KX-BOUNDARY-EMPTY": {"ticker": "KX-BOUNDARY-EMPTY", "status": "finalized"}},
            historical_cutoff=cutoff,
            historical_errors={"KX-BOUNDARY-EMPTY": err_404},
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["run"]["empty_present"] == 1
        assert res["run"]["empty_purged"] == 0
        assert res["run"]["historical_fallback_to_live"] == 0
        assert fakes["service"].market_calls == ["KX-BOUNDARY-EMPTY"]

    @pytest.mark.asyncio
    async def test_historical_404_far_before_cutoff_skips_live_fallback(
        self, monkeypatch
    ):
        """#14296: old archive 404s well before cutoff mark empty_purged without extra live calls."""
        import httpx

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=61)
        req = httpx.Request("GET", "https://api.elections.kalshi.com/trade-api/v2/historical")
        err_404 = httpx.HTTPStatusError(
            "not found", request=req, response=httpx.Response(404, request=req)
        )
        t_candle = int((cutoff - timedelta(days=20)).timestamp())
        fakes = _install_fakes(
            monkeypatch,
            rows=[
                _Row(
                    3012,
                    "KX-OLD-ARCHIVED",
                    cutoff - timedelta(days=drain.HISTORICAL_TO_LIVE_FALLBACK_DAYS + 3),
                )
            ],
            candles_by_ticker={"KX-OLD-ARCHIVED": [{"t": t_candle, "yes_price": 0.41}]},
            markets={},
            historical_cutoff=cutoff,
            historical_errors={"KX-OLD-ARCHIVED": err_404},
        )

        res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

        assert res["run"]["empty_purged"] == 1
        assert res["run"]["historical_fallback_to_live"] == 0
        assert res["run"]["snapshots_created"] == 0
        assert fakes["service"].candle_calls == []


class TestAnHourDoesAnHoursWork14296:
    """The backlog stayed flat because every run stopped at 400 outcomes, about 190
    of its 780 seconds in. The deadline should end a run that has more to do."""

    @staticmethod
    def _scheduled_limit() -> int:
        from app.tasks import celery_app

        return celery_app.conf.beat_schedule["kalshi-cliff-drain"]["kwargs"]["limit"]

    def test_the_schedule_asks_for_1600_outcomes_an_hour(self):
        assert self._scheduled_limit() >= 1_600

    @pytest.mark.asyncio
    async def test_a_full_run_that_meets_its_deadline_saves_its_place(self, monkeypatch):
        """Each outcome costs its pause and a third of a second for the answer, so 780
        seconds end the run part way. Nothing it did is lost: the next run starts at the
        first outcome this one did not reach."""
        clock = {"now": 0.0}

        async def _pause(seconds, *_args):
            clock["now"] += seconds + 0.35

        monkeypatch.setattr(drain, "_monotonic", lambda: clock["now"])
        monkeypatch.setattr(drain.asyncio, "sleep", _pause)
        limit = self._scheduled_limit()
        rows = _at_risk_cohort(
            [(10_000 + i, f"KX-H{i}") for i in range(limit)], age_days=80
        )
        archive = {"historical_cutoff": datetime.now(timezone.utc)}
        first = _install_fakes(
            monkeypatch, rows=rows, candles_by_ticker={}, markets={}, **archive
        )

        result = await drain.run_cliff_drain(limit=limit, deadline=780.0)

        seen = result["run"]["outcomes_seen"]
        assert 400 < seen < limit
        assert result["terminal"] == "partial"
        assert result["saturation"]["cap_bound"] is False
        assert result["saturation"]["at_risk_limit"] == limit * 3 // 4
        assert first["state"]["cursor_id"] == rows[seen - 1].outcome_id

        second = _install_fakes(
            monkeypatch,
            rows=[],
            candles_by_ticker={},
            markets={},
            state=first["state"],
            **archive,
        )
        await drain.run_cliff_drain(limit=limit)
        (resumed,) = [
            params
            for params in second["session"].bound_params
            if params.get("limit") == limit and "live_upper" not in params
        ]
        assert resumed["cursor_id"] == rows[seen - 1].outcome_id

    @pytest.mark.asyncio
    async def test_a_longer_run_does_not_hold_more_candles(self):
        rows = _at_risk_cohort([(20_000 + i, f"KX-C{i}") for i in range(95)], age_days=20)
        asked: list[int] = []

        class _Service:
            async def get_market_candlesticks_batch(self, tickers, **_kwargs):
                asked.append(len(tickers))
                return {t: [{"t": None, "yes_price": 0.4}] for t in tickers}

        fetcher = drain._LiveBatchFetcher(rows, _Service(), None, None)
        held = []
        for idx, row in enumerate(rows):
            batched, candles, error, _ = await fetcher.get(idx, row.resolution_date)
            assert (batched, error) == (True, None)
            assert candles == [{"t": None, "yes_price": 0.4}], "each row gets its own"
            held.append(len(fetcher._prefetched))

        assert sum(asked) == len(rows), "every row is fetched once"
        assert max(held) < drain.LIVE_CANDLE_BATCH_SIZE
        assert held[-1] == 0
