"""#2199 — guards for the high-value futures price refresher.

The class this file exists to catch is not "the refresher has a bug". It is the
one that produced #2199 in the first place: **price capture for a known market
riding on a bounded discovery scan**, so that a poll reporting success can leave
the platform's most valuable markets dark for a month. The tests below pin the
four properties that keep that from coming back:

1. The selection predicate is value-floored and liveness-floored, and the guard
   endpoint asserts over the SAME set the task refreshes — a guard covering a
   different population than the fix is how a breach reads green.
2. The ordering has no fixed point. Oldest-capture-first is the intuitive choice
   and it is a trap: an unpriceable market pins the head of the queue forever.
3. The task's terminal is honest — attempted-and-wrote-nothing is `failed`.
4. The writer refuses to create identity, refuses settled outcomes, and refuses
   a null price.
"""

import json
import re
from pathlib import Path

import pytest

from app.tasks import futures_price_refresh as fpr
from app.utils.task_verdict import ENFORCED_TASKS, classify_summary

_MODULE_SRC = Path(fpr.__file__).read_text()
_ADMIN_SRC = (
    Path(fpr.__file__).parent.parent / "routes" / "admin_source_health.py"
).read_text()


class TestSelectionPredicate:
    """The fix and its guard must cover one population, not two."""

    def test_predicate_carries_every_floor(self):
        sql = fpr._CANDIDATE_SQL.text
        assert "fm.status = 'open'" in sql
        assert "fm.volume >= :volume_floor" in sql
        # Gotcha #33: settled Kalshi markets keep status='open', so `status`
        # alone is not a liveness test. The resolution-date bound is what keeps
        # the dead out of an ordering that would otherwise never release them.
        assert "resolution_date > NOW()" in sql

    def test_tier_is_an_admission_and_never_a_fence(self):
        """#3315. The clause that hid the entire front page for 46 days.

        `market_tier` still appears in the predicate, so a substring test for it
        proves nothing — the question is which DIRECTION it points. It may admit
        a tier-1 row whose volume we never recorded; it may not exclude a row for
        being tier 2. All seven Polymarket cards on Discover page one were tier
        2 on 2026-09-05, one of them 13.7 points wrong on $114M of volume.

        Asserted on the composed predicate rather than on a comment, and both
        directions are asserted: dropping the `volume IS NULL` conjunct turns the
        admission back into a fence and reddens the second half.
        """
        assert fpr.HIGH_VALUE_SQL.count("market_tier") == 1
        assert "market_tier = 1" in fpr.HIGH_VALUE_SQL
        # The value arm names no tier at all: volume alone admits Brazil.
        assert "market_tier" not in fpr.VALUE_MEASURED_SQL
        # and the halves are a disjunction, not a conjunction. #5781's arm
        # carries an internal AND (`volume IS NULL AND liquidity >= floor`), so
        # it is stripped with the tier arm before the test — what may never
        # appear is an AND *between* arms, which is what would turn any one of
        # them back into a fence.
        assert " OR " in fpr.HIGH_VALUE_SQL
        between_arms = (
            fpr.HIGH_VALUE_SQL
            .replace(fpr.VALUE_TIER1_SQL, "")
            .replace(fpr.VALUE_LIQUID_SQL, "")
        )
        assert " AND " not in between_arms
        # #5781: the liquid arm names no tier either. A tier word inside it
        # would re-fence exactly the tier-2 population it was added to admit.
        assert "market_tier" not in fpr.VALUE_LIQUID_SQL
        # #5268: the tier arm carries NO volume qualifier of any kind. A volume
        # word inside it is the `IS NULL` fence coming back under another name.
        assert "volume" not in fpr.VALUE_TIER1_SQL

    def test_null_volume_is_not_read_as_a_measured_zero(self):
        """The second hole: `volume >= 10000` is NULL-rejecting.

        1,199 of 3,081 open tier-1 markets carry NULL volume — 39% of the very
        population the sweep believed it covered. "We never measured this" and
        "this is worthless" are opposite facts that were arriving as one.

        Expressed as SQL semantics rather than as a string match, so a rewrite
        that keeps the words and loses the meaning fails here.
        """
        import sqlite3

        con = sqlite3.connect(":memory:")
        con.execute(
            "CREATE TABLE fm (id INT, market_tier INT, volume INT, liquidity REAL)"
        )
        con.executemany(
            "INSERT INTO fm VALUES (?,?,?,?)",
            [
                (1, 1, None, None),      # tier 1, unmeasured -> admitted
                (2, 2, 114_137_967, 0),  # Brazil: tier 2, huge -> admitted
                # #5781 flipped this row's neighbours, not this row: tier 2 and
                # unmeasured is STILL not enough. A posted book is what admits.
                (3, 2, None, None),      # tier 2, unmeasured, no book -> out
                (4, 5, 12, 50_000),      # measured and small, LOW tier -> out
                # #5268, the specimen: KXWBCHEAVYWEIGHTTITLE-27, tier 1, volume
                # 2,814. `>= 10000` false, `IS NULL` false -> it passed NEITHER
                # arm and was refreshed by nothing, while serving six boxers at
                # 96% for one belt off a quote last written 35 hours earlier.
                (5, 1, 2_814, None),   # tier 1, measured and small -> admitted
                # #5781, the specimen: market 57792790, `NCAA Football 2026 Big
                # Ten Conference: Winner`. Tier 2, volume NULL, liquidity
                # 8,930.67 written by the SAME ingest statement that wrote the
                # NULL. It served Michigan at 4.5% against the venue's 16.5% for
                # six weeks because no arm could select it.
                (6, 2, None, 8_930.67),
                # ...and its control one notch down: same shape, a book too thin
                # to be worth a venue round trip. The floor is a floor.
                (7, 2, None, 120.0),
            ],
        )
        where = (
            fpr.HIGH_VALUE_SQL.replace("fm.", "")
            .replace(":volume_floor", "10000")
            .replace(":liquidity_floor", "1000")
        )
        got = {r[0] for r in con.execute(f"SELECT id FROM fm WHERE {where}")}
        assert got == {1, 2, 5, 6}
        # Both directions. Tier 1 is an admission, so 5 is in; it is not a
        # licence, so 4 — measured, small and tier 5 — stays out.
        assert 4 not in got
        # #5781 both directions too. 4 carries 50,000 of liquidity and is still
        # out, because its volume WAS measured: the liquid arm answers "we never
        # asked", never "we asked and the answer was small" (that is #5268's
        # question, and it is answered by tier).
        assert 4 not in got and 7 not in got and 3 not in got

    def test_uses_exists_not_max_captured_at(self):
        """MAX(captured_at) over the 179M-row snapshot table times out at 10s.

        Pinned because the aggregate form is the natural thing to write, reads
        correctly, and takes the task's own selector down in production — a
        selector that times out is a refresher that never runs.
        """
        sql = fpr._CANDIDATE_SQL.text
        assert "NOT EXISTS" in sql
        assert "MAX(" not in sql.upper()

    def test_guard_endpoint_uses_the_same_predicate(self):
        """A guard over a different set than the fix cannot prove the fix worked."""
        task_sql = _normalise(fpr._CANDIDATE_SQL.text)
        for name in ("_PRICE_DARK_SQL",):
            guard_sql = _normalise(_extract_sql_literal(_ADMIN_SRC, name))
            for clause in (
                "fm.status = 'open'",
                # #3315: the value test, both halves, on both sides.
                "fm.volume >= :volume_floor",
                # #5268: the tier arm is now an unqualified admission on both
                # sides. If the guard and the task ever disagree about the
                # volume qualifier again, they are measuring two populations.
                "fm.market_tier = 1",
                "fm.resolution_date > now()",
                "not exists",
            ):
                assert clause.lower() in guard_sql, f"{name} is missing {clause!r}"
                assert clause.lower() in task_sql

    def test_every_liveness_asker_composes_the_one_shared_string(self):
        """#2222 — clause-by-clause agreement is not the same as one predicate.

        The test above checks that five named clauses appear on both sides. It
        passed throughout the month `futures-price-freshness` was stuck red,
        because the clause the two sides were *missing* was missing from both.
        Six hand-copied WHERE blocks agree until the day one of them needs a
        sixth clause.

        This asserts something the clause list cannot: that every selector and
        every guard interpolates the SAME STRING, so a bound added in
        `futures_liveness` reaches all of them or none of them. Normalised
        because the f-strings indent it differently at each site.
        """
        import app.routes.admin_source_health as _health
        import app.tasks.tournament_price_refresh as _tpr
        from app.utils.futures_liveness import LIVE_MARKET_SQL

        shared = _normalise(LIVE_MARKET_SQL)
        assert shared, "the shared predicate must not be empty"

        askers = {
            "task._CANDIDATE_SQL": fpr._CANDIDATE_SQL.text,
            "task._REGISTERED_CANDIDATE_SQL": fpr._REGISTERED_CANDIDATE_SQL.text,
            # #3315: the served arm and the reachability census are askers too.
            # The served arm decides whether a card on page one gets a price at
            # all, so a liveness clause that reached everything except it would
            # be the #2222 drift with the front page as its blast radius.
            "task._SERVED_CANDIDATE_SQL": fpr._SERVED_CANDIDATE_SQL.text,
            "task._SERVED_REACHABLE_SQL": fpr._SERVED_REACHABLE_SQL.text,
            "task.ELIGIBLE_POOL_SQL": fpr.ELIGIBLE_POOL_SQL,
            "guard._PRICE_DARK_SQL": _health._PRICE_DARK_SQL,
            "guard._REGISTERED_SQL": _health._REGISTERED_SQL,
            # CERT-452: the seventh. `tournament_price_refresh` runs every ten
            # minutes against register-pinned Polymarket identities and was
            # outside this predicate entirely, so a market the hourly refresher
            # and its guard had both retired kept being fetched and its settled
            # outcomes overwritten.
            "tournament._LIVE_REGISTERED_CONDITIONS_SQL":
                _tpr._LIVE_REGISTERED_CONDITIONS_SQL,
            # #4253 reach arm: the ninth. It selects live Kalshi markets whose
            # delisted legs the staleness-gated batch can never reach, and it
            # WRITES (withdraws a price), so a liveness clause that skipped it
            # would let the reach arm retire legs on a market the other eight
            # have already retired.
            "task._KALSHI_UNREACHED_FROZEN_SQL": fpr._KALSHI_UNREACHED_FROZEN_SQL.text,
            # #8718: the tenth. The in-play arm is an identity arm (taken before
            # the budget), so a liveness clause that skipped it would re-price a
            # market every other asker has retired — every 45 minutes.
            "task._IN_PLAY_CANDIDATE_SQL": fpr._IN_PLAY_CANDIDATE_SQL.text,
            # #4983: the eleventh. The condition-twin lookup picks which OTHER
            # rows a priced condition is written onto, so a liveness clause that
            # skipped it would re-price a twin every other asker has retired.
            "task.CONDITION_TWIN_MARKETS_SQL": fpr.CONDITION_TWIN_MARKETS_SQL,
            # #9220: the twelfth. The Series card arm is an identity arm like
            # in-play, so the same 45-minute re-price of a retired market.
            "task._SERIES_CARD_CANDIDATE_SQL": fpr._SERIES_CARD_CANDIDATE_SQL.text,
            # #9543 / CERT-3817: the thirteenth. The threshold-label arm is an
            # identity arm too; a liveness clause that skipped it would fetch
            # (and re-price) a retired market on every rotation.
            "task._THRESHOLD_LABEL_CANDIDATE_SQL":
                fpr._THRESHOLD_LABEL_CANDIDATE_SQL.text,
            # Call 393 (#15843): the fourteenth & fifteenth. Game-market arm
            # selects today..+2 Daily and active Rodeo markets, and its 12h
            # census measures remaining stale live game markets.
            "task._GAME_MARKET_CANDIDATE_SQL":
                fpr._GAME_MARKET_CANDIDATE_SQL.text,
            "task._GAME_MARKET_STALE_CENSUS_SQL":
                fpr._GAME_MARKET_STALE_CENSUS_SQL.text,
        }
        for name, sql in askers.items():
            assert shared in _normalise(sql), f"{name} does not compose LIVE_MARKET_SQL"

    def test_split_liveness_askers_compose_the_one_shared_split_form(self):
        """#13742: CTE-split selectors must interpolate the split form from
        `futures_liveness`, not rebuild any liveness arm by hand."""
        import inspect

        from app.tasks import venue_poll_30s as v
        from app.utils.futures_liveness import (
            EXACTLY_ONE_WINNER_SQL,
            LIVE_MARKET_WITHOUT_WINNER_PROBE_SQL,
            settled_one_winner_markets_sql,
        )

        split_src = inspect.getsource(v)
        assert split_src.count("{LIVE_MARKET_WITHOUT_WINNER_PROBE_SQL}") == 2
        assert split_src.count("{settled_one_winner_markets_sql()}") == 2
        for name, builder in (
            ("venue_poll_30s.kalshi_population_sql", v.kalshi_population_sql),
            ("venue_poll_30s.polymarket_population_sql", v.polymarket_population_sql),
        ):
            for arm in (False, True):
                sql = _normalise(builder(open_arm=arm))
                assert _normalise(LIVE_MARKET_WITHOUT_WINNER_PROBE_SQL) in sql, (
                    f"{name}({arm}) does not compose LIVE_MARKET_WITHOUT_WINNER_PROBE_SQL"
                )
                assert _normalise(EXACTLY_ONE_WINNER_SQL) in sql, (
                    f"{name}({arm}) does not compose EXACTLY_ONE_WINNER_SQL"
                )
                assert _normalise(settled_one_winner_markets_sql()) in sql, (
                    f"{name}({arm}) does not compose settled_one_winner_markets_sql()"
                )

    def test_the_census_cannot_be_satisfied_by_a_short_list(self):
        """CERT-452's structural finding, not just its instance.

        The dictionary above is hand-maintained, so it discovers nothing: it
        enumerated six askers for as long as there were seven, and the seventh
        was a Tier-1 unattended writer on a ten-minute cadence. This asserts the
        count so ADDING an asker without enrolling it fails here rather than in
        production — the same reason `ENFORCED_TASKS` needs a terminal.

        If you are here because you added a price asker: enrol it above, do not
        bump this number alone.
        """
        import inspect

        import app.routes.admin_source_health as _health
        import app.tasks.tournament_price_refresh as _tpr

        # #3315 made the composition two-level: sites that interpolate
        # LIVE_MARKET_SQL directly, and sites that compose it transitively
        # through ELIGIBLE_POOL_SQL (which is itself one of them). Counting only
        # the direct token would let a new asker join through the pool without
        # ever being enrolled, which is exactly the hole this census exists to
        # close.
        #
        # Went 9 -> 8 when the guard's two registered statements became one
        # (`_REGISTERED_SQL`): a REMOVED asker is as much a census event as an
        # added one, because the number is what makes the dictionary honest.
        #
        # 8 -> 9 for #4253's reach arm (`_KALSHI_UNREACHED_FROZEN_SQL`). This
        # guard worked exactly as designed: the arm was written, the suite went
        # red here, and the number was not touched until the asker was enrolled
        # in the dictionary above.
        #
        # 9 -> 10 for #8718's in-play arm (`_IN_PLAY_CANDIDATE_SQL`), enrolled
        # above before this number moved.
        #
        # 10 -> 11 for #4983's condition-twin lookup
        # (`CONDITION_TWIN_MARKETS_SQL`), enrolled above before this moved.
        #
        # 11 -> 12 for #9220's Series card arm (`_SERIES_CARD_CANDIDATE_SQL`),
        # enrolled above before this moved.
        #
        # 12 -> 13 for #9543's threshold-label arm
        # (`_THRESHOLD_LABEL_CANDIDATE_SQL`), enrolled above before this moved.
        #
        # 13 -> 15 for Call 393 (#15843): `_GAME_MARKET_CANDIDATE_SQL` and
        # `_GAME_MARKET_STALE_CENSUS_SQL`, both enrolled above.
        enrolled = 15
        # SITES THAT ARE NOT ASKERS, ACCOUNTED SEPARATELY RATHER THAN FOLDED IN.
        # An asker is a statement that selects live markets; the dictionary
        # enrols those by name. Two interpolation sites are neither:
        #
        #   1. the task's own `remaining_stale` census, which composes the whole
        #      pool inline and has no constant to enrol;
        #   2. #5781's `liquid_pool` — a THIRD BRANCH inside `ELIGIBLE_POOL_SQL`,
        #      which is already enrolled above. It interpolates the shared
        #      predicate a third time inside one asker.
        #
        # They are named here rather than absorbed into `enrolled` because
        # `enrolled` is what makes the dictionary honest: inflating it to make
        # arithmetic work is how a real unenrolled asker would hide.
        unenrolled_sites = 2
        found = sum(
            inspect.getsource(mod).count("{LIVE_MARKET_SQL}")
            + inspect.getsource(mod).count("{ELIGIBLE_POOL_SQL}")
            for mod in (fpr, _health, _tpr)
        )
        assert found == enrolled + unenrolled_sites, (
            f"{found - unenrolled_sites} interpolation sites across the three "
            f"asker modules but {enrolled} enrolled in the census (the "
            f"{unenrolled_sites} unenrolled are the task's remaining_stale "
            f"census and the pool's liquid_pool branch)"
        )

    def test_the_remaining_stale_census_is_an_asker_too(self):
        """The task's own closing count is the number the run REPORTS.

        It was the third copy of the predicate inside the task, and a census
        that measures a different set than the selector makes the run's own
        `remaining_stale` a number about nobody.
        """
        from app.utils.futures_liveness import LIVE_MARKET_SQL

        source = _normalise(_MODULE_SRC)
        # The census is built with an f-string, so the source carries the
        # interpolation and the module carries the result. Assert on the source:
        # there is no module-level constant to read for this one.
        assert "{LIVE_MARKET_SQL}" in _MODULE_SRC
        assert _MODULE_SRC.count("{LIVE_MARKET_SQL}") == 12, (
            "all THREE pool branches (#5781 added liquid_pool), the by-id "
            "selector, the reachability census, #4253's reach arm "
            "(_KALSHI_UNREACHED_FROZEN_SQL), #8718's in-play arm "
            "(_IN_PLAY_CANDIDATE_SQL), #4983's condition-twin lookup "
            "(CONDITION_TWIN_MARKETS_SQL), #9220's Series card arm "
            "(_SERIES_CARD_CANDIDATE_SQL), #9543's threshold-label arm "
            "(_THRESHOLD_LABEL_CANDIDATE_SQL), and Call 393's game-market arm "
            "(_GAME_MARKET_CANDIDATE_SQL + _GAME_MARKET_STALE_CENSUS_SQL)"
        )
        # #3315: the census now composes the whole ELIGIBLE POOL, not just the
        # liveness clause. A census that kept the liveness bounds but not the
        # widened value test would report the pre-#3315 number under the
        # post-#3315 name — the worst of both, because it reads like coverage.
        assert _MODULE_SRC.count("{ELIGIBLE_POOL_SQL}") == 2, (
            "the class selector plus the remaining_stale census"
        )
        assert _normalise(LIVE_MARKET_SQL) in _normalise(fpr._CANDIDATE_SQL.text)
        assert "select count(*) from futures_markets fm" in source

    def test_guard_endpoint_requires_price_observation_not_market_metadata(self):
        """`futures_markets.updated_at` is what made this class invisible.

        The discovery polls stamp `updated_at` on rows they re-read while
        capturing no price, so a freshness check built on it reads green over a
        month-dark market. A chart point must also have a recent outcome
        observation: a keepalive alone does not establish a venue price read.
        """
        for name in ("_PRICE_DARK_SQL", "_REGISTERED_SQL"):
            sql = _extract_sql_literal(_ADMIN_SRC, name)
            assert "futures_odds_snapshots" in sql
            assert "s.captured_at" in sql
            assert "fo.last_updated" in sql
            assert "fm.updated_at" not in sql


class TestOrderingHasNoFixedPoint:
    def test_orders_by_value_not_by_staleness(self):
        """Oldest-capture-first is the trap, and it is the intuitive choice.

        A market whose book cannot be priced never gets a snapshot, so its
        last-capture stays NULL forever. Under `ORDER BY last_capture NULLS
        FIRST` it holds the head of the queue on every run, permanently starving
        everything behind it — the same starvation shape (gotcha #41) that this
        whole task exists to undo. Volume DESC has no such fixed point.
        """
        sql = fpr._CANDIDATE_SQL.text
        assert "ORDER BY fm.volume DESC" in sql
        assert "NULLS FIRST" not in sql.upper()

    def test_attempt_markers_record_attempts_not_successes(self):
        """The rotation only works if a FAILED attempt also advances the cursor.

        Marking successes would put every unpriceable market back at the front on
        the very next run, which is the fixed point again with extra steps.
        """
        assert "_mark_attempted(attempted_ids" in _MODULE_SRC
        # Both loops record through one helper, called BEFORE the fetch is known
        # to have worked. Counting `_note_attempt(` rather than the raw appends
        # keeps this honest: `registered_attempted_ids.append(` contains
        # `attempted_ids.append(` as a substring, so the old raw count passed for
        # the wrong reason the moment the second list existed.
        assert "def _note_attempt(" in _MODULE_SRC
        assert _MODULE_SRC.count("_note_attempt(market)") == 3, (
            "one call per source loop plus the unaddressable-poly-row path"
        )

    def test_scan_is_wider_than_one_budget(self):
        """Without headroom, a run whose top-N were all just attempted does nothing.

        #3315 moved the headroom from an outer `scan_limit` to the POOL, because
        on the widened query an outer LIMIT bounded no work at all — production's
        plan sorts above the anti-join, so every open market was probed against
        the 179M-row snapshot table before the LIMIT applied. The property being
        guarded is unchanged: the scan must see more than one run can take.
        """
        assert fpr.VALUE_POOL_LIMIT > fpr.DEFAULT_MARKET_BUDGET
        assert fpr.TIER1_POOL_LIMIT > fpr.KALSHI_MARKET_BUDGET

    def test_the_pool_is_materialised_so_the_planner_cannot_undo_it(self):
        """PG12+ inlines a single-reference CTE, which restores the bad plan.

        Not a style point and not cosmetic: measured on production 2026-09-05,
        the inlined form did not finish inside 10s at ANY outer LIMIT including
        1,500, while the materialised two-pool form returned the same rows in
        2.8s + 9.4s. Dropping the keyword is a silent revert to a selector that
        times out, and a selector that times out is a refresher that never runs.
        """
        assert "AS MATERIALIZED" in fpr.ELIGIBLE_POOL_SQL
        assert "AS MATERIALIZED" in fpr._CANDIDATE_SQL.text


class TestTier1PoolIsSizedAboveItsPopulation:
    """#5268. A stable ordering under a BINDING limit is a fixed point.

    The tier-1 arm orders by `fm.id` and there is no value key to sort on. That
    is safe only while the limit exceeds the population: the moment it binds,
    the same head is selected every run and the tail — the highest ids, meaning
    the NEWEST markets — is never seen at all. That is the starvation this
    module exists to end, reintroduced by a constant.
    """

    #: Production 2026-09-11, under the FULL liveness predicate. Recorded so the
    #: limit is checked against a measurement rather than against a feeling.
    MEASURED_TIER1_POPULATION = 2_786
    MEASURED_VALUE_POPULATION = 4_377

    def test_limit_leads_the_measured_population(self):
        assert fpr.TIER1_POOL_LIMIT > self.MEASURED_TIER1_POPULATION
        assert fpr.VALUE_POOL_LIMIT > self.MEASURED_VALUE_POPULATION

    def test_the_headroom_is_declared_and_met(self):
        """Not just "above" — above by a stated margin, both pools.

        The value pool is the thin one (4,377 of 4,500) and this test is where
        that becomes visible instead of becoming a Tuesday.
        """
        for limit, population in (
            (fpr.TIER1_POOL_LIMIT, self.MEASURED_TIER1_POPULATION),
            (fpr.VALUE_POOL_LIMIT, self.MEASURED_VALUE_POPULATION),
        ):
            headroom = (limit - population) / limit
            assert headroom >= fpr._POOL_LIMIT_HEADROOM_MIN, (
                f"pool limit {limit} leaves {headroom:.1%} over a measured "
                f"{population}; below the declared "
                f"{fpr._POOL_LIMIT_HEADROOM_MIN:.0%} the pool is one ingest "
                "away from truncating a stable ordering"
            )

    def test_widening_the_arm_without_raising_the_limit_is_caught(self):
        """The mutation this class exists for, asserted as arithmetic.

        #5268 widened the tier-1 arm from `volume IS NULL` (866 rows) to any
        volume (2,786). Shipping that against the old 2,000 limit would have
        truncated 786 markets by id, silently and forever. Pinned so the pair
        can never be half-applied.
        """
        assert fpr.TIER1_POOL_LIMIT > 2_000, (
            "the tier-1 arm now admits every tier-1 market, so the pre-#5268 "
            "limit of 2,000 sits UNDER the population it must lead"
        )


class TestThePoolReportsWhenTheLimitDecided:
    """#5268. The docstring promised `unpriced_pool_hit`; no such stat existed.

    The name appeared in a comment and nowhere in the code, so the documented
    safety net for a truncating pool was prose. These pin the real one — because
    a pool that returned everything and a pool that returned the first N of
    everything both just return N rows, and nothing downstream can tell them
    apart after the fact.
    """

    def test_the_stat_names_exist_and_are_distinct(self):
        assert fpr._STAT_TIER1_POOL_HIT == "tier1_pool_hit"
        assert fpr._STAT_VALUE_POOL_HIT == "value_pool_hit"
        assert fpr._STAT_TIER1_POOL_HIT != fpr._STAT_VALUE_POOL_HIT

    def test_the_sizes_are_selected_from_the_materialised_pools(self):
        """Read off the CTEs, not re-counted.

        A second scan to ask "did the limit bind?" would cost the ~12s the pools
        exist to avoid paying twice, so the sizes ride the statement that is
        already running. If these subqueries ever name a table instead of the
        pool CTEs, the diagnostic has quietly become a third scan.
        """
        sql = fpr._CANDIDATE_SQL.text
        assert "(SELECT count(*) FROM value_pool) AS value_pool_size" in sql
        assert "(SELECT count(*) FROM tier1_pool) AS tier1_pool_size" in sql

    class _PoolResult:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    class _PoolSession:
        """Returns candidate rows in the class arm's 8-column shape."""

        def __init__(self, rows):
            self._rows = rows

        async def execute(self, statement, params=None):
            return TestThePoolReportsWhenTheLimitDecided._PoolResult(self._rows)

    @staticmethod
    def _row(mid, value_size, tier1_size, liquid_size=0):
        # id, source, external_id, volume, poly_event_id, venue_settled_since,
        # value_pool_size, tier1_pool_size, liquid_pool_size (#5781)
        return (
            mid, "kalshi", f"KX{mid}", 2_814, None, None,
            value_size, tier1_size, liquid_size,
        )

    async def _scan(self, rows, **kw):
        stats: dict = {}
        session = self._PoolSession(rows)
        markets = await fpr._scan_candidates(
            session, volume_floor=10_000, stale_hours=6, stats=stats, **kw
        )
        return markets, stats

    async def test_a_pool_at_its_limit_raises_the_flag(self):
        _, stats = await self._scan(
            [self._row(1, 10, 50)], value_pool_limit=100, tier1_pool_limit=50
        )
        assert stats[fpr._STAT_TIER1_POOL_HIT] is True
        assert fpr._STAT_VALUE_POOL_HIT not in stats
        assert stats["tier1_pool_size"] == 50
        assert stats["value_pool_size"] == 10

    async def test_a_pool_under_its_limit_raises_nothing(self):
        _, stats = await self._scan(
            [self._row(1, 10, 20)], value_pool_limit=100, tier1_pool_limit=50
        )
        assert fpr._STAT_TIER1_POOL_HIT not in stats
        assert fpr._STAT_VALUE_POOL_HIT not in stats
        assert fpr._STAT_POOL_HEADROOM_LOW not in stats
        assert stats["tier1_pool_size"] == 20

    async def test_approaching_the_limit_warns_before_anything_is_lost(self):
        """A `*_pool_hit` is a post-mortem: at the limit, rows are ALREADY gone.

        99 of 100 leaves 1% headroom against a declared 2% minimum, and nothing
        has been truncated yet — the only moment at which raising the limit is
        still free. This is the signal that arrives in time.
        """
        _, stats = await self._scan(
            [self._row(1, 10, 99)], value_pool_limit=1_000, tier1_pool_limit=100
        )
        assert fpr._STAT_TIER1_POOL_HIT not in stats, "nothing truncated yet"
        assert "tier1 99/100" in stats[fpr._STAT_POOL_HEADROOM_LOW]
        assert "value" not in stats[fpr._STAT_POOL_HEADROOM_LOW]

    async def test_exactly_the_declared_headroom_is_not_low(self):
        """The boundary, pinned so the runtime check and the CI guard agree.

        98 of 100 leaves exactly 2%, which MEETS `_POOL_LIMIT_HEADROOM_MIN`.
        `TestTier1PoolIsSizedAboveItsPopulation` accepts the same margin with
        `headroom >= _POOL_LIMIT_HEADROOM_MIN`; if these two ever disagree about
        the boundary, a pool passes CI and warns in production, or the reverse.
        """
        _, stats = await self._scan(
            [self._row(1, 10, 98)], value_pool_limit=1_000, tier1_pool_limit=100
        )
        assert fpr._STAT_POOL_HEADROOM_LOW not in stats

    async def test_a_pool_at_its_limit_is_a_hit_not_merely_low(self):
        """The two states are distinct and must not collapse into one."""
        _, stats = await self._scan(
            [self._row(1, 10, 50)], value_pool_limit=100, tier1_pool_limit=50
        )
        assert stats[fpr._STAT_TIER1_POOL_HIT] is True
        assert fpr._STAT_POOL_HEADROOM_LOW not in stats

    async def test_zero_candidates_does_not_report_an_empty_pool(self):
        """The quiet-night trap, and the reason the sizes are not defaulted.

        Every market being FRESH returns no candidate rows. The pool sizes are
        unreadable in that case — they can only be read off a row — so recording
        `0` would publish "the eligible population is empty" on exactly the night
        the sweep is working perfectly, and a monitor reading it would invert.
        """
        markets, stats = await self._scan([])
        assert markets == []
        assert "tier1_pool_size" not in stats
        assert "value_pool_size" not in stats
        assert fpr._STAT_TIER1_POOL_HIT not in stats

    async def test_the_two_extra_columns_do_not_reach_the_market_dicts(self):
        """The class arm selects 8 columns; a market has 6 fields.

        `_rows_to_markets` is shared with the two identity arms, whose statements
        still select 6. A fixed-tuple unpack would make this an unpack error in
        the arms that never changed.
        """
        markets, _ = await self._scan([self._row(7, 10, 20)])
        assert len(markets) == 1
        assert markets[0]["id"] == 7
        assert markets[0]["external_id"] == "KX7"
        assert markets[0]["arm"] == fpr._ARM_CLASS
        assert "value_pool_size" not in markets[0]

    def test_union_not_union_all_still_dedupes_the_overlap(self):
        """Load-bearing since #5268 in a way it was not before.

        A tier-1 market whose volume clears the floor now satisfies BOTH arms.
        Under UNION ALL it would arrive as two candidates and be priced twice,
        spending a budget the module measures in markets-per-run.
        """
        assert "UNION ALL" not in fpr.ELIGIBLE_POOL_SQL
        assert "UNION" in fpr.ELIGIBLE_POOL_SQL


class TestTerminalIsHonest:
    """Gotcha #53 / task_verdict: "it returned" is not "it worked"."""

    def test_enrolled_in_enforced_tasks(self):
        assert "futures_price_refresh" in ENFORCED_TASKS

    @pytest.mark.parametrize(
        "stats,expected",
        [
            ({"markets_attempted": 0, "snapshots_written": 0, "budget_hit": False, "errors": []}, "no_work"),
            # The founding case: markets were fetched, nothing was written.
            ({"markets_attempted": 40, "snapshots_written": 0, "budget_hit": False, "errors": []}, "failed"),
            ({"markets_attempted": 40, "snapshots_written": 12, "budget_hit": True, "errors": []}, "partial"),
            ({"markets_attempted": 40, "snapshots_written": 12, "budget_hit": False, "errors": ["x"]}, "partial"),
            ({"markets_attempted": 40, "snapshots_written": 40, "budget_hit": False, "errors": []}, "complete"),
        ],
    )
    def test_terminal(self, stats, expected):
        assert fpr._terminal(stats) == expected

    def test_only_complete_reads_green(self):
        """Enrolment is a no-op unless the non-complete terminals block success."""
        assert classify_summary({"terminal": "complete"}).is_green
        for terminal in ("failed", "partial", "no_work"):
            verdict = classify_summary({"terminal": terminal})
            assert not verdict.is_green, terminal
            assert verdict.authoritative, terminal

    def test_empty_run_distinguishes_its_two_causes(self):
        """"Nothing was stale" and "everything stale was just attempted" are opposite.

        Gotcha #53: an empty result is a response shape, not an absence. Collapsing
        the two into one silent return is how a wedged refresher looks healthy.
        """
        assert '"complete" if not scan else "no_work"' in _MODULE_SRC


class TestWriterRefusals:
    def test_never_creates_an_outcome(self):
        """Price-only. Minting identity here would bypass categorisation and tiering."""
        assert "pg_insert(FuturesOutcome)" not in _MODULE_SRC
        assert "pg_insert(FuturesMarket)" not in _MODULE_SRC
        assert 'stats["unknown_outcomes"] += 1' in _MODULE_SRC

    def test_never_touches_a_settled_outcome(self):
        """Gotcha #21: a settled book stops quoting; re-pricing it can only corrupt.

        This assertion used to read ``assert "is_winner IS NULL" in _MODULE_SRC``
        and it is the reason 19,906 tests passed over a task that could not write
        a single row. A grep of the implementation passes **iff the bug is
        present**: `is_winner` is non-nullable with `default=False`, so `IS NULL`
        matched zero production rows and the writer was inert by construction.

        Two changes. The negative assertion is now the load-bearing one — the
        broken predicate must be ABSENT, so re-introducing it fails here. And the
        real gate for this property is no longer a grep at all: it is
        `tests/integration/test_futures_price_refresh_writes_pg.py`, which seeds
        an outcome the way production seeds it and asserts a snapshot lands.
        """
        assert "is_winner IS NOT TRUE" in _MODULE_SRC
        assert "is_winner IS NULL" not in _MODULE_SRC

    def test_the_settled_refusal_has_a_data_level_gate(self):
        """A source-text assertion may not be the only guard on this property.

        Pinned so the data-level file cannot be deleted or renamed leaving the
        grep above as the sole cover — which is precisely the state that shipped.
        """
        pg_gate = (
            Path(__file__).parent
            / "integration"
            / "test_futures_price_refresh_writes_pg.py"
        )
        assert pg_gate.exists(), "the real-Postgres writer gate is missing"
        src = pg_gate.read_text()
        assert "is_winner=False" in src, "must seed the way production seeds"
        assert "SEARCH_TEST_DATABASE_URL" in src, "must be armed in the CI PG job"

    def test_never_writes_a_null_or_out_of_range_probability(self):
        assert "if prob is None or not (0 < prob < 1):" in _MODULE_SRC

    def test_reuses_the_source_price_guards_rather_than_reimplementing(self):
        """A second, subtly different price derivation is a second set of bugs.

        `_kalshi_yes_probability` carries the wide/one-sided-book refusal;
        `_resolve_market_probability` carries the placeholder gate (gotcha #19);
        `complementary_book` is the No side's book as an identity rather than an
        estimate (CAL-P095); `field_is_incoherent` carries #1527. This path must
        not be able to write a price the ingest path would have refused.
        """
        assert "from app.tasks.kalshi import _kalshi_yes_probability" in _MODULE_SRC
        assert "from app.tasks.polymarket import _resolve_market_probability" in _MODULE_SRC
        assert "complementary_book" in _MODULE_SRC
        assert "field_is_incoherent" in _MODULE_SRC

    def test_kalshi_adapter_parses_through_the_service(self):
        """Kalshi v2 quotes prices as decimal-string dollars OR integer cents.

        `_parse_market` resolves that pair. Re-deriving it here risks writing 95
        where 0.95 belongs — a coherent-looking wrong price, which no downstream
        check would catch.
        """
        assert "service._parse_event(raw)" in _MODULE_SRC
        assert "/ 100" not in _MODULE_SRC


class TestWiring:
    def test_beat_is_registered_and_routed_to_heavy(self):
        from app.tasks import HEAVY_TASKS, celery_app

        entry = celery_app.conf.beat_schedule["refresh-stale-futures-prices-hourly"]
        assert entry["task"] == "app.tasks.refresh_stale_futures_prices"
        assert entry["options"]["queue"] == "heavy"
        # Background has ~one effective slot for ~40 beats; a 420s-budget task
        # placed there closes the queue rather than sharing it.
        assert "app.tasks.refresh_stale_futures_prices" in HEAVY_TASKS
        assert (
            celery_app.conf.task_routes["app.tasks.refresh_stale_futures_prices"]
            == {"queue": "heavy"}
        )

    def test_does_not_collide_with_the_hourly_heavy_precompute(self):
        from app.tasks import celery_app

        ours = celery_app.conf.beat_schedule["refresh-stale-futures-prices-hourly"]
        precompute = celery_app.conf.beat_schedule["precompute-calibration-main"]
        assert ours["schedule"].minute != precompute["schedule"].minute

    def test_wall_budget_sits_under_the_soft_limit(self):
        from app.tasks import celery_app

        task = celery_app.tasks["app.tasks.refresh_stale_futures_prices"]
        assert fpr._TIME_BUDGET_S < task.soft_time_limit < task.time_limit

    def test_the_first_loop_cannot_spend_the_whole_wall(self):
        """Per-source MARKET budgets do not bound per-source WALL time.

        The two loops run in sequence against one clock with Polymarket first, so
        a slow Gamma consumes the entire 420s and the Kalshi loop — the larger
        backlog — never runs. Splitting the market budget without splitting the
        clock leaves the starvation exactly where it was, one level up.

        Both bounds are asserted, not just the existence of the constant: it must
        leave the Kalshi loop more than its measured worst case (175s), and it
        must be comfortably above Polymarket's own (78s) so it binds only on a
        pathological run.
        """
        assert fpr._POLYMARKET_WALL_BUDGET_S < fpr._TIME_BUDGET_S
        assert fpr._TIME_BUDGET_S - fpr._POLYMARKET_WALL_BUDGET_S > 175
        assert fpr._POLYMARKET_WALL_BUDGET_S > 2 * 78
        # And the loop reads the share, not the whole wall.
        assert "poly_deadline = min(" in _MODULE_SRC
        assert "started > poly_deadline" in _MODULE_SRC

    def test_the_per_source_budgets_cover_their_backlogs_within_the_stale_window(self):
        """The convergence claim, as arithmetic rather than as prose.

        The attempt marker's TTL is the staleness window, so a source's whole
        standing backlog has to fit in `budget x (window / beat period)` runs or
        the 6h invariant is unreachable and `futures-price-freshness` stays red
        forever — the #2222 shape, arrived at from the other side.

        Backlogs measured on production 2026-09-05 under the widened predicate,
        pinned here so a budget cut has to argue with the number it breaks.
        """
        runs_per_window = fpr.STALE_AFTER_HOURS  # hourly beat, 6h window
        assert fpr.KALSHI_MARKET_BUDGET * runs_per_window >= 2_010
        assert fpr.POLYMARKET_MARKET_BUDGET * runs_per_window >= 1_974
        # ...and the two together must still fit the wall at their measured
        # per-market costs, or the budgets are a promise the clock cannot keep.
        wall = fpr.KALSHI_MARKET_BUDGET * 0.35 + fpr.POLYMARKET_MARKET_BUDGET * 0.065
        assert wall < fpr._TIME_BUDGET_S

    def test_staleness_window_matches_the_render_contract(self):
        """The producer and the renderer must not hold two definitions of stale.

        `utils/tournament_register.py::check_freshness` blocks a row from
        rendering as a confident live number past 6h (`LIVE_PRICE_STALE`,
        UX-P130). A refresher with a looser window would leave a permanent band
        where the board refuses to render a price that nothing is trying to
        refresh.

        Pinned as a bare constant rather than by reading the register: that
        module lives on the unmerged `program/ux-113` branch, and a test that
        imports across an integration boundary fails for a reason that has
        nothing to do with what it is guarding.
        """
        assert fpr.STALE_AFTER_HOURS == 6


class TestRegisteredMarketsAreReachable:
    """The class that emptied the US Open "More predictions" section.

    Measured in production 2026-08-27: all three markets behind that section
    were tier 5 (two at 837h stale, one at 215h), and `_CANDIDATE_SQL` admits
    only `market_tier = 1 AND volume >= 10_000`. The only rail that can reach a
    market the discovery polls cannot therefore excluded every curated prop
    **permanently** — not as a backlog, as a predicate. The page rendered its
    honest empty state and nothing anywhere was red.
    """

    def test_registered_arm_drops_the_value_bounds_and_keeps_the_liveness_bounds(self):
        sql = fpr._REGISTERED_CANDIDATE_SQL.text
        # The whole point: curation is the value floor for these rows.
        assert "market_tier" not in sql
        assert "volume_floor" not in sql
        # ...but a curated row is not a licence to re-animate the dead.
        # Gotcha #33: settled Kalshi markets keep status='open'.
        assert "fm.status = 'open'" in sql
        assert "resolution_date > NOW()" in sql
        assert "NOT EXISTS" in sql

    async def test_the_run_scans_midterms_even_when_they_are_absent_from_the_feed(self, monkeypatch):
        from unittest.mock import AsyncMock

        from app.tasks import SHOWN_REFRESH_MINUTES, _shown_refresh_windows
        from app.utils.feed_served_markets import SERVED_EMPTY, ServedSignal
        from app.utils.midterms_collection import MARKET_IDS, REGISTERED_POLYMARKET_TWIN_IDS

        tournament_id = 59172808
        harness = _RunHarness(
            signal=ServedSignal(state=SERVED_EMPTY, ids=[]),
            class_rows=[],
            registered_ids={tournament_id, 112905},
        )
        scan = AsyncMock(wraps=fpr._scan_registered_candidates)
        monkeypatch.setattr(fpr, "_scan_registered_candidates", scan)

        await harness.run(monkeypatch, **_shown_refresh_windows())

        assert scan.await_count == 1
        ids = scan.await_args.kwargs["market_ids"]
        assert ids == sorted({tournament_id, *MARKET_IDS, *REGISTERED_POLYMARKET_TWIN_IDS})
        assert 108629 in ids
        assert 64546265 not in ids
        assert scan.await_args.kwargs["stale_minutes"] == SHOWN_REFRESH_MINUTES

    def test_the_committed_us_open_register_reaches_its_curated_props(self):
        """Behavioural, against the real committed file — not a shape assertion.

        The markets named here are the ones whose darkness Alex actually saw. If
        a collector regression drops them, the section empties again and this is
        the test that says so.

        THE THIRD MARKET LEFT ON PURPOSE. This pinned `53796`
        (`alcaraz-second-major`) until UX-P139 (`af888d29`) **de-curated** it at
        the source — "one question with two names in it, next to
        sinner-second-major" — and the pin then failed in the merge tree while
        passing on both sides alone (INT-141). Curation is a product decision
        this test may not out-vote: what a register curates is the register's
        call, and what this class guards is that whatever it curates is
        *reachable by the price rail*. Hence the two survivors below by name,
        and every id the file names — however many that is — by derivation in
        :meth:`test_every_market_the_us_open_register_names_is_reachable`.
        """
        from app.utils.tournament_register import registered_market_ids

        ids = registered_market_ids()
        for market_id, what in (
            (59172808, "sinner-competes"),
            (53795, "sinner-second-major"),
        ):
            assert market_id in ids, f"{what} ({market_id}) is not reachable"

    def test_every_market_the_us_open_register_names_is_reachable(self):
        """The class assertion, derived from the file — curation-edit proof.

        Read independently of the collector: this walks the register's ``props``
        section by name and asserts the rail reaches every market id in it. A
        curation edit that adds, drops or regroups a prop moves this test's own
        expectation with it, so a deliberate register change can never look like
        a rail regression again — while a collector that stops covering props
        still fails here, loudly, with the ids it lost.
        """
        from app.utils.tournament_register import REGISTER_DIR, registered_market_ids

        register = json.loads((REGISTER_DIR / "us-open-2026.json").read_text())
        props = register.get("props") or []
        assert props, "the committed register curates no props — nothing to reach"

        named: set[int] = set()

        def collect(node):
            if isinstance(node, dict):
                market_id = node.get("market_id")
                if isinstance(market_id, int) and not isinstance(market_id, bool):
                    named.add(market_id)
                for value in node.values():
                    collect(value)
            elif isinstance(node, list):
                for value in node:
                    collect(value)

        collect(props)
        assert named, "the committed props name no market ids at all"
        assert named <= registered_market_ids(), (
            f"curated props unreachable by the price rail: {sorted(named - registered_market_ids())}"
        )

    def test_a_prop_that_carries_a_list_of_markets_is_reached_too(self, tmp_path):
        """The incoming shape, pinned as a fixture rather than as a dependency.

        UX-P151 gives the two `*-second-major` markets ONE combined card, so that
        prop carries no top-level ``market_id`` at all — its ids live in a nested
        ``markets: [...]`` list. Walking the whole document already covers this;
        a props reader that had enumerated ``prop["market_id"]`` would have gone
        dark on both of them the day that card landed. Synthetic on purpose: this
        must hold before, during and after any register the UX lane commits.
        """
        from app.utils.tournament_register import registered_market_ids

        (tmp_path / "us-open-2026.json").write_text(
            json.dumps(
                {
                    "props": [
                        {"key": "sinner-competes", "market_id": 59172808},
                        {
                            "key": "second-major",
                            "title": "Who wins a second major this year?",
                            "markets": [
                                {"market_id": 53796, "market_external_id": "KXGRANDSLAM-CALC26"},
                                {"market_id": 53795, "market_external_id": "KXGRANDSLAM-JSIN26"},
                            ],
                        },
                    ]
                }
            )
        )
        assert registered_market_ids(directory=tmp_path) == {59172808, 53796, 53795}

    def test_it_also_reaches_the_four_outright_winner_fields(self):
        """CERT-404's population. The boards and the props ride one rail."""
        from app.utils.tournament_register import registered_market_ids

        ids = registered_market_ids()
        # Kalshi KXATP-26USO / KXWTA-26USO, Polymarket 139236 / 139255.
        assert {34277822, 34277839, 114159, 114160} <= ids

    def test_a_malformed_register_yields_nothing_and_never_raises(self, tmp_path):
        """A broken file must degrade the sweep to its class, never abort the beat."""
        from app.utils.tournament_register import registered_market_ids

        (tmp_path / "broken-2026.json").write_text("{not json")
        (tmp_path / "good-2026.json").write_text('{"props":[{"market_id": 7}]}')
        assert registered_market_ids(directory=tmp_path) == {7}

    def test_fixture_registers_are_not_treated_as_committed(self, tmp_path):
        from app.utils.tournament_register import registered_market_ids

        (tmp_path / "_synthetic-draw.json").write_text('{"props":[{"market_id": 9}]}')
        assert registered_market_ids(directory=tmp_path) == set()

    def test_collector_walks_the_whole_document(self, tmp_path):
        """Enumerating today's section names silently stops covering tomorrow's."""
        from app.utils.tournament_register import registered_market_ids

        (tmp_path / "t-2026.json").write_text(
            '{"players":[{"sources":[{"market_id": 1}]}],'
            ' "props":[{"market_id": 2}],'
            ' "a_section_that_does_not_exist_yet":[{"market_id": 3}]}'
        )
        assert registered_market_ids(directory=tmp_path) == {1, 2, 3}

    def test_true_is_not_collected_as_market_one(self, tmp_path):
        from app.utils.tournament_register import registered_market_ids

        (tmp_path / "t-2026.json").write_text('{"props":[{"market_id": true}]}')
        assert registered_market_ids(directory=tmp_path) == set()


class TestTheGuardCanSeeTheCuratedPopulation:
    """A guard bounded by value cannot report a failure that is tier 5.

    When the section emptied, `/futures-price-freshness` was reporting on a
    denominator the three dark markets were never in. It was not wrong, it was
    blind — and a blind guard reads exactly like a green one (gotcha #53).
    """

    def test_registered_arm_exists_and_drops_the_value_bounds(self):
        sql = _extract_sql_literal(_ADMIN_SRC, "_REGISTERED_SQL")
        assert "market_tier = 1" not in sql
        assert "volume_floor" not in sql
        assert "fm.id = ANY(:market_ids)" in sql
        # Same liveness bounds and the same snapshot-derived freshness as the
        # class arm — only the membership test differs.
        assert "fm.status = 'open'" in sql
        assert "resolution_date > NOW()" in sql
        assert "s.captured_at" in sql
        assert "updated_at" not in sql

    def test_it_reports_tier_so_a_reader_sees_why_the_class_arm_missed_it(self):
        assert "fm.market_tier" in _extract_sql_literal(_ADMIN_SRC, "_REGISTERED_SQL")
        assert '"market_tier": r[4]' in _ADMIN_SRC

    def test_the_class_verdict_keeps_its_meaning(self):
        """CERT-404 G5 and the dashboards read `status`. Redefining it under them
        would move a number they are grading against."""
        assert '"status": "green" if dark_total == 0 else "red",' in _ADMIN_SRC

    def test_a_single_field_answers_is_anything_dark(self):
        """Two verdicts and no combined one is how the second gets ignored."""
        assert '"status_all"' in _ADMIN_SRC
        assert "dark_total == 0 and not registered_dark" in _ADMIN_SRC


class TestTheProducerClockLeadsTheRenderClock:
    def test_registered_window_is_a_strict_sub_interval_of_the_beat(self):
        """Producer-at-6h + renderer-at-6h is a lockstep, not a margin.

        The sweep only became interested in a market once it had ALREADY
        breached the bound the page renders through, so a refresh could only ever
        arrive after the dark window opened. Observed in production: the two
        Polymarket winner fields captured at 01:50, 08:50, 14:50 and 21:50 — a
        6-7h cadence against a 6h render gate, dark for the remainder.

        60 minutes is not good enough either, and this is the subtle half: the
        window is evaluated a few seconds LATER each hour than the capture it is
        testing, so at exactly 60 the previous run's own snapshot still sits
        inside it and the market refreshes every OTHER hour.
        """
        assert 0 < fpr.REGISTERED_REFRESH_MINUTES < 60
        assert fpr.REGISTERED_REFRESH_MINUTES < fpr.STALE_AFTER_HOURS * 60

    def test_identity_attempt_marker_cannot_outlive_its_next_beat(self):
        """A 6h marker on a 45m window is the lockstep restored via Redis.

        #3315 put two identity arms behind one marker, so the TTL is the SHORTER
        of the two windows. `max` there would let a row on both arms hold a
        marker past the shorter arm's next beat, which is the lockstep again with
        the served arm as its victim.
        """
        # #8718 made it three identity arms behind one marker; the rule is the
        # same, over all three. `TestTheRunTreatsAnInPlayOutrightAsIdentity`
        # proves the TTL the run actually writes.
        src = _MODULE_SRC.replace("\n", " ")
        assert (
            "min(registered_refresh_minutes, served_refresh_minutes, in_play_refresh_minutes)"
            in src
        ), "the identity marker must be sized off the shorter window"
        assert "max(registered_refresh_minutes" not in src

    def test_identity_rows_lead_and_survive_the_budget(self):
        """Both source loops are wall-budget truncated, so head position IS the guard.

        Behavioural, and it asserts the two properties separately because
        #3315's per-source budgets broke the old proof: under one shared cap,
        being sorted to the head was enough to survive `[:budget]`. Under two,
        an interleaved slice would make survival depend on how many class rows
        happened to sort in front — a guarantee that holds by arithmetic
        coincidence is not one.
        """
        rows = [
            {"id": 1, "source": "kalshi", "priority": False},
            {"id": 2, "source": "kalshi", "priority": True},
            {"id": 3, "source": "polymarket", "priority": True},
            {"id": 4, "source": "kalshi", "priority": False},
            {"id": 5, "source": "kalshi", "priority": True},
        ]
        # Budget of 3 for Kalshi: both identity rows lead, and exactly one
        # class row rides along in the remaining slot.
        taken = fpr._take_for_source(rows, "kalshi", 3)
        assert [m["id"] for m in taken] == [2, 5, 1]
        # A budget SMALLER than the identity count spends nothing on the class.
        assert [m["id"] for m in fpr._take_for_source(rows, "kalshi", 1)] == [2, 5]
        # A budget of ZERO still cannot drop an identity row.
        assert [m["id"] for m in fpr._take_for_source(rows, "kalshi", 0)] == [2, 5]
        # Sources do not leak into each other.
        assert [m["id"] for m in fpr._take_for_source(rows, "polymarket", 9)] == [3]


class TestPolymarketAddressing:
    """`external_id` is the Gamma EVENT id for a field row and a CONDITION id for
    a prop row. Assuming the first for both is why the curated props could not
    have been priced even once selection was fixed."""

    def test_event_id_expression_prefers_metadata_then_group_id(self):
        sql = fpr._POLY_EVENT_ID_SQL
        assert "market_metadata->>'polymarket_event_id'" in sql
        assert "^polymarket:(.+)$" in sql
        # A bare `0x…` condition id must NOT be passed off as an event id:
        # `/events?id=0x…` does not resolve it.
        assert "fm.external_id ~ '^[0-9]+$'" in sql

    def test_both_candidate_arms_select_the_event_id(self):
        for sql in (fpr._CANDIDATE_SQL.text, fpr._REGISTERED_CANDIDATE_SQL.text):
            assert "poly_event_id" in sql

    def test_markets_are_grouped_by_event_not_keyed_one_per_event(self):
        """Two curated props share Gamma event 910171. Keying market-per-event
        drops the second one silently."""
        assert "by_event.setdefault(str(event_id), []).append(market)" in _MODULE_SRC
        assert "for market in by_event[event_id]:" in _MODULE_SRC

    async def test_fetch_keys_by_event_and_emits_the_no_leg(self):
        priced, _unpriced = await fpr._fetch_polymarket_prices(
            _FakePolyService(_poly_event("910171", [_poly_market("0xabc", 0.575, 0.425)])),
            ["910171"],
        )
        assert list(priced) == ["910171"]
        item = priced["910171"][0]
        assert item["external_id"] == "0xabc"
        assert item["probability"] == pytest.approx(0.575)
        assert item["no"]["probability"] == pytest.approx(0.425)

    async def test_the_no_leg_complements_the_accepted_price_not_outcome_prices(self):
        """#12658: old raw .32/.68 beside a current .51/.55 book.

        The accepted quote is .53/.47. Its complement must not come from the
        old raw pair. The historical .11/.53 wide book is now refused.
        """
        market = _poly_market("0xabc", 0.32, 0.68, volume_24h=1_450.0)
        market.best_bid = 0.51
        market.best_ask = 0.55
        market.last_trade_price = 0.53
        priced, _unpriced = await fpr._fetch_polymarket_prices(
            _FakePolyService(_poly_event("910171", [market])), ["910171"]
        )
        item = priced["910171"][0]
        assert item["probability"] == pytest.approx(0.53)
        assert item["no"]["probability"] == pytest.approx(0.47)
        assert item["probability"] + item["no"]["probability"] == pytest.approx(1.0)

    async def test_the_same_wide_book_untraded_publishes_neither_leg(self):
        """Q432's twin of the test above, and the half this file could not see.

        Identical quotes, identical last trade, nobody transacting in the last
        24 hours. Q428's bound declines the trade, `_resolve_market_probability`
        returns None, and the question this lane's ship exists to light up stays
        dark — which is the right answer, because the alternative is printing
        0.53 as a present-tense belief when the present tense is empty.

        **The design call, stated rather than left to fall out of the code: the
        declined market emits NOTHING — no Yes, no No, and no event key at all.**
        Two reasons, and neither is "that is what the code happens to do".

        1. There is no No leg to declare. This rail publishes `1 - accepted`,
           and when nothing is accepted the complement is undefined. A "declared
           decline" would have to invent the number it is declining to invent.
        2. Silence here is not invisible, which is the only thing that would
           make it wrong (gotcha #53). A market that is not refreshed keeps its
           age, so the row renders `price_state: dark` on `More predictions`
           with the staleness the user can see, and it is counted by the
           `registered` arm of `/api/admin/source-health/futures-price-freshness`
           that the same queue added. The decline is legible on both the page and
           the operator surface without a sentinel value in the price channel.

        So the assertion is the strong one — the event key is absent entirely,
        not merely a Yes without a No.
        """
        # `volume_24h=None` is stated at the call site rather than inherited from
        # the helper default. Relying on a default to carry a specimen's central
        # premise is the exact bug class that bounced this branch — the premise
        # goes unsaid, another lane changes what the unsaid value means, and two
        # certs pass a combination that is red. This one says it out loud.
        market = _poly_market("0xabc", 0.32, 0.68, volume_24h=None)
        market.best_bid = 0.11
        market.best_ask = 0.53
        market.last_trade_price = 0.53
        priced, _unpriced = await fpr._fetch_polymarket_prices(
            _FakePolyService(_poly_event("910171", [market])), ["910171"]
        )
        assert priced == {}, f"an untraded wide book published {priced}"

    async def test_the_pair_always_sums_to_one(self):
        """The invariant a rendered binary card depends on, whatever the source."""
        for yes, no, bid, ask, last, vol in (
            # accepted from outcome_prices — a tight book never reaches the
            # Q428 volume gate, so this row means the same with or without it.
            (0.575, 0.425, 0.57, 0.58, 0.575, None),
            # refused midpoint -> last trade, and only because the market was
            # still being traded. Its untraded twin is the test above, which
            # asserts the pair is never published at all rather than summing.
            (0.32, 0.68, 0.51, 0.55, 0.53, 1_450.0),
        ):
            market = _poly_market("0xabc", yes, no, volume_24h=vol)
            market.best_bid, market.best_ask, market.last_trade_price = bid, ask, last
            priced, _unpriced = await fpr._fetch_polymarket_prices(
                _FakePolyService(_poly_event("910171", [market])), ["910171"]
            )
            item = priced["910171"][0]
            total = item["probability"] + item["no"]["probability"]
            assert total == pytest.approx(1.0), f"{yes}/{no} summed to {total}"


class TestWriterResolvesBothOutcomeConventions:
    async def test_suffixed_yes_no_legs_are_both_written(self):
        """The prop convention. Before this, both legs counted as
        `unknown_outcomes` and the card stayed dark with the price in hand."""
        session = _FakeSession({"0xabc_yes": 11, "0xabc_no": 12})
        stats = {"unknown_outcomes": 0}
        written = await fpr._write_prices(
            session,
            59556735,
            "polymarket",
            [
                {
                    "external_id": "0xabc",
                    "probability": 0.575,
                    "yes_bid": 0.57,
                    "yes_ask": 0.58,
                    "last_price": 0.575,
                    "no": {
                        "probability": 0.425,
                        "yes_bid": 0.42,
                        "yes_ask": 0.43,
                        "last_price": 0.425,
                    },
                }
            ],
            stats,
        )
        assert written == 2
        assert stats["unknown_outcomes"] == 0
        assert session.snapshot_probabilities == pytest.approx([0.575, 0.425])

    async def test_bare_convention_still_writes_exactly_once(self):
        """A negRisk field outcome must not also match a suffixed lookup."""
        session = _FakeSession({"0xabc": 11})
        stats = {"unknown_outcomes": 0}
        written = await fpr._write_prices(
            session,
            114159,
            "polymarket",
            [{"external_id": "0xabc", "probability": 0.27, "no": {"probability": 0.73}}],
            stats,
        )
        assert written == 1
        assert session.snapshot_probabilities == pytest.approx([0.27])

    async def test_an_unheld_id_is_still_counted_as_unknown(self):
        """The refusal must stay visible — it is how "we do not hold this" is said."""
        session = _FakeSession({"0xother_yes": 11})
        stats = {"unknown_outcomes": 0}
        written = await fpr._write_prices(
            session, 1, "polymarket", [{"external_id": "0xabc", "probability": 0.5}], stats
        )
        assert written == 0
        assert stats["unknown_outcomes"] == 1

    async def test_a_missing_no_row_does_not_block_the_yes_leg(self):
        session = _FakeSession({"0xabc_yes": 11})
        stats = {"unknown_outcomes": 0}
        written = await fpr._write_prices(
            session,
            1,
            "polymarket",
            [{"external_id": "0xabc", "probability": 0.6, "no": {"probability": 0.4}}],
            stats,
        )
        assert written == 1
        assert stats["unknown_outcomes"] == 0


# --- fakes -------------------------------------------------------------------


def _poly_market(condition_id: str, yes: float, no: float, volume_24h: float | None = None):
    """A Gamma market row, tight-booked by default.

    ``volume_24h`` defaults to absent on purpose, matching ``_market`` in
    ``tests/test_polymarket_untradeable_book.py``: since Q428 the last-trade
    escape hatch is bounded on Gamma's 24-hour window, so a specimen that means
    to exercise it has to SAY the market was being traded rather than inherit it
    from a helper. Every specimen here that keeps a tight book never reaches
    that gate, so the default costs them nothing.
    """
    from app.services.polymarket_api import PolymarketMarket

    return PolymarketMarket(
        condition_id=condition_id,
        question="Will X advance?",
        outcomes=["Yes", "No"],
        outcome_prices=[yes, no],
        best_bid=yes - 0.005,
        best_ask=yes + 0.005,
        last_trade_price=yes,
        volume_24h=volume_24h,
    )


def _poly_event(event_id: str, markets: list):
    from app.services.polymarket_api import PolymarketEvent

    return PolymarketEvent(id=event_id, title="US Open", markets=markets)


class _FakePolyService:
    def __init__(self, event):
        self._event = event

    async def get_events_by_ids(self, event_ids):
        return [{"id": eid} for eid in event_ids]

    def _parse_event(self, raw):
        return self._event if raw["id"] == self._event.id else None


class _FakeSession:
    """Records what the writer would send, without a database.

    The real-Postgres gate (`tests/integration/test_futures_price_refresh_writes_pg.py`)
    remains the authority on whether a row actually lands; this fake exists to
    pin the *resolution* logic, which is pure and was the defect.
    """

    def __init__(self, outcomes_by_external_id: dict):
        self._outcomes = outcomes_by_external_id
        self.snapshot_probabilities: list[float] = []

    async def execute(self, statement, params=None):
        compiled = str(statement)
        if "SELECT id, external_id FROM futures_outcomes" in compiled:
            return _FakeResult([(oid, ext) for ext, oid in self._outcomes.items()])
        if compiled.lstrip().upper().startswith("INSERT INTO FUTURES_ODDS_SNAPSHOTS"):
            multi = getattr(statement, "_multi_values", None)
            if multi:
                for chunk in multi:
                    for row in chunk:
                        prob = next(
                            v for k, v in row.items()
                            if getattr(k, "key", str(k)) == "probability"
                        )
                        self.snapshot_probabilities.append(float(prob))
            else:
                self.snapshot_probabilities.append(
                    float(statement.compile().params["probability"])
                )
        return _FakeResult([])


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


def _extract_sql_literal(source: str, name: str) -> str:
    """The RENDERED constant, not the source text it was typed as.

    #2222 turned the guard's four SQL constants into f-strings that interpolate
    the shared liveness predicate, at which point reading the source gave back
    the literal characters ``{LIVE_MARKET_SQL}`` and every clause assertion
    below started failing against code that was correct. Reading the module
    attribute tests the string that actually reaches Postgres, which is what
    these assertions were always trying to say.

    ``source`` is kept in the signature because the callers name which module
    they mean, and losing that would make the call sites ambiguous.
    """
    import app.routes.admin_source_health as _health

    assert source is _ADMIN_SRC, "only the admin-health module is extractable here"
    sql = getattr(_health, name, None)
    assert sql, f"{name} not found — did the constant get renamed?"
    return sql


def _normalise(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip().lower()


# --- CERT-1970: an unavailable page-one signal must not read green ------------


class _RunHarness:
    """Drives `_refresh_stale_futures_prices` end to end without a database.

    Deliberately NOT a stub of `_terminal`. The block's finding was that the
    field existed and nothing consulted it, so a test that asserts `_terminal`
    in isolation proves the honouring and not the WIRING — and the wiring is
    where the defect lived. This runs the real entry point, so the summary it
    classifies is the one production returns.
    """

    def __init__(self, *, signal, class_rows, registered_ids=()):
        self.signal = signal
        self.class_rows = class_rows
        self.registered_ids = set(registered_ids)
        self.snapshot_probabilities: list[float] = []
        self.marker_written = False

    class _Result:
        def __init__(self, rows=(), scalar=0):
            self._rows = list(rows)
            self._scalar = scalar
            # #6598: a real `CursorResult` always carries `rowcount`, and the
            # sweep now reads it off the field re-derivation. A fake narrower
            # than the object it stands in for raises inside the per-market
            # `try`, which this harness reports as `terminal: failed` — a
            # failure of the fake wearing the shape of a failure of the task.
            self.rowcount = len(self._rows)

        def fetchall(self):
            return self._rows

        def scalar(self):
            return self._scalar

    class _Session:
        def __init__(self, outer):
            self.outer = outer

        async def execute(self, statement, params=None):
            sql = str(statement)
            # #5268 split the one pool CTE into value_pool/tier1_pool/pool, so
            # the old `WITH pool` prefix no longer matches the class
            # arm. Keyed on the substring all three share.
            if "pool AS MATERIALIZED" in sql:
                if "COUNT(*)" in sql:
                    return _RunHarness._Result(scalar=0)
                return _RunHarness._Result(self.outer.class_rows)
            if "SELECT id, external_id FROM futures_outcomes" in sql:
                return _RunHarness._Result([(11, "0xabc")])
            if sql.lstrip().upper().startswith("INSERT INTO FUTURES_ODDS_SNAPSHOTS"):
                multi = getattr(statement, "_multi_values", None)
                if multi:
                    for chunk in multi:
                        for row in chunk:
                            prob = next(
                                v for k, v in row.items()
                                if getattr(k, "key", str(k)) == "probability"
                            )
                            self.outer.snapshot_probabilities.append(float(prob))
                else:
                    self.outer.snapshot_probabilities.append(
                        float(statement.compile().params["probability"])
                    )
                return _RunHarness._Result()
            if "fm.id = ANY(:market_ids)" in sql:
                return _RunHarness._Result([], scalar=0)
            return _RunHarness._Result()

        async def commit(self):
            return None

        async def rollback(self):
            return None

    def _mark(self, ids, ttl_seconds):
        # A no-op here; #8718's subclass records it.
        return None

    def _attempt_skips(self, ids):
        # Nothing read inside its window here; #9543's subclass overrides it.
        return set()

    def _category_served(self, now=None):
        # No category page has published here; #10320's subclass overrides it.
        from app.utils.category_served_markets import CategoryServed

        return CategoryServed(ids=[])

    async def run(self, monkeypatch, **refresh_windows):
        import contextlib

        from app.tasks import futures_price_refresh as mod

        session = self._Session(self)

        @contextlib.asynccontextmanager
        async def _fake_session(**_budget):
            # #4482: statement/lock budgets arrive as kwargs on
            # `get_task_session` rather than as `SET`s on the session.
            yield session

        monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
        monkeypatch.setattr(
            "app.utils.tournament_register.registered_market_ids", lambda: self.registered_ids
        )
        monkeypatch.setattr(
            "app.utils.feed_served_markets.served_signal", lambda: self.signal
        )
        # #10320: hermetic — the category-page arm reads its own Redis key, and a
        # run here must not depend on whatever a local Redis happens to hold.
        monkeypatch.setattr(
            "app.utils.category_served_markets.category_served_market_ids",
            self._category_served,
        )

        def _note(*a, **kw):
            self.marker_written = True

        monkeypatch.setattr(
            "app.utils.feed_served_markets.note_served_signal_healthy", _note
        )
        monkeypatch.setattr(mod, "_load_attempt_skips", self._attempt_skips)
        monkeypatch.setattr(mod, "_mark_attempted", self._mark)

        class _Service:
            async def close(self):
                return None

        monkeypatch.setattr(
            "app.services.polymarket_api.PolymarketAPIService", lambda: _Service()
        )

        # #5869: mirrors the real signature. The run passes `stats` so the
        # decline counters land in the summary; a fake that refuses the argument
        # makes the whole polymarket batch raise, and the run reports `no_work`
        # rather than the price it was set up to write. #9399 added
        # `refuted_out` for the same reason.
        async def _priced(service, event_ids, stats=None, refuted_out=None, book_refused_out=None):
            return (
                {
                    eid: [
                        {
                            "external_id": "0xabc",
                            "probability": 0.399,
                            "yes_bid": 0.39,
                            "yes_ask": 0.40,
                            "last_price": 0.399,
                        }
                    ]
                    for eid in event_ids
                },
                {eid: [] for eid in event_ids},
            )

        monkeypatch.setattr(mod, "_fetch_polymarket_prices", _priced)
        return await mod._refresh_stale_futures_prices(**refresh_windows)


def _brazil_class_row():
    """One class-arm market that WILL price: tier-2 Brazil, addressable.

    Eight columns, matching the class arm's real statement: the six market
    columns plus the two pool sizes it trails since #5268. Kept faithful to the
    production shape on purpose — a fake that is narrower than the statement it
    stands in for is how a row-shape regression reads green here.
    """
    return [(112996, "polymarket", "0xbrazil", 114_137_967, "45915", None, 10, 20)]


class TestAnUnavailablePageOneSignalCannotReadGreen:
    """🔴 THE CERT-1970 REGRESSION, in the exact shape the block required.

    "Force the served-signal read unavailable while another class market prices
    successfully and prove the task summary does not classify green; add a
    sibling present-but-empty control that remains valid."

    The failure it catches is not "the terminal is wrong". It is that the third
    arm — the only thing that makes "front-page cards show the venue's quote"
    true at ANY tier and volume — can go dark while the enforced verdict says
    `complete`, so a low-value page-one card stays stale forever with nothing
    anywhere disagreeing. That is the same class of silence #3315 itself was.
    """

    @pytest.mark.asyncio
    async def test_unavailable_plus_successful_class_writes_is_not_green(
        self, monkeypatch
    ):
        from app.utils.feed_served_markets import SERVED_UNAVAILABLE, ServedSignal

        harness = _RunHarness(
            signal=ServedSignal(state=SERVED_UNAVAILABLE, ids=[]),
            class_rows=_brazil_class_row(),
        )
        stats = await harness.run(monkeypatch)

        # The class arm really did work — otherwise this proves nothing about
        # the served arm, only that a failing run fails.
        assert stats["snapshots_written"] >= 1
        assert stats["markets_priced"] >= 1

        assert stats["served_state"] == SERVED_UNAVAILABLE
        assert stats["served_signal_ok"] is False
        assert stats["terminal"] == "partial"
        assert not classify_summary(stats).is_green, (
            "a run whose page-one arm is dark read GREEN off successful class "
            "work — the exact false green CERT-1970 blocked"
        )
        assert not harness.marker_written, (
            "the health marker was refreshed on an unhealthy observation, which "
            "would let the grace renew itself forever"
        )

    @pytest.mark.asyncio
    async def test_present_but_empty_is_valid_and_still_green(self, monkeypatch):
        """THE CONTROL. Without it the test above is satisfied by "never green".

        A page one that genuinely holds no futures cards is the arm WORKING. If
        that also read not-green the repair would be a permanent alarm, and a
        permanent alarm is not an instrument.
        """
        from app.utils.feed_served_markets import SERVED_EMPTY, ServedSignal

        harness = _RunHarness(
            signal=ServedSignal(state=SERVED_EMPTY, ids=[], shapes=2),
            class_rows=_brazil_class_row(),
        )
        stats = await harness.run(monkeypatch)

        assert stats["snapshots_written"] >= 1
        assert stats["served_state"] == SERVED_EMPTY
        assert stats["served_signal_ok"] is True
        assert stats["terminal"] == "complete"
        assert classify_summary(stats).is_green
        assert harness.marker_written, (
            "a healthy observation must refresh the marker the grace is measured "
            "from, or the grace expires under a working rail"
        )

    @pytest.mark.asyncio
    async def test_a_cold_start_is_not_treated_as_a_regression(self, monkeypatch):
        """`never_seen` permits green: a first deploy must not alarm on bootstrap.

        And it must NOT write the marker, or the very first run would forge the
        history the `unavailable` branch is supposed to check for.
        """
        from app.utils.feed_served_markets import SERVED_NEVER_SEEN, ServedSignal

        harness = _RunHarness(
            signal=ServedSignal(state=SERVED_NEVER_SEEN, ids=[]),
            class_rows=_brazil_class_row(),
        )
        stats = await harness.run(monkeypatch)
        assert stats["terminal"] == "complete"
        assert classify_summary(stats).is_green
        assert not harness.marker_written

    @pytest.mark.asyncio
    async def test_the_short_return_path_cannot_read_green_either(self, monkeypatch):
        """A false green does not become true by being reached through a branch.

        With nothing stale the run returns early, long before `_terminal`. On
        that path "nothing was stale" is a claim about a population we could not
        enumerate, so it must not be `complete`.
        """
        from app.utils.feed_served_markets import SERVED_UNAVAILABLE, ServedSignal

        harness = _RunHarness(
            signal=ServedSignal(state=SERVED_UNAVAILABLE, ids=[]), class_rows=[]
        )
        stats = await harness.run(monkeypatch)
        assert stats["markets_attempted"] == 0
        assert stats["terminal"] == "no_work"
        assert not classify_summary(stats).is_green
        assert "unavailable" in stats["reason"]

    @pytest.mark.asyncio
    async def test_a_rail_that_never_started_stops_reading_green(self, monkeypatch):
        """🔴 CERT-1974's regression, end to end, in the shape the block required.

        "Drive the real `served_signal()` against the same empty healthy store at
        t0 and t0 + grace + 1, then feed the latter through
        `_refresh_stale_futures_prices()` with successful class writes and prove
        the verdict is not green."

        `never_seen` used to be ABSORBING: a healthy Redis holding nothing kept
        the enforced task green at 0h, 4h, 24h and 744h, so a pre-warm hook that
        never fired would have looked exactly like a working one forever. The
        signal below is produced by the REAL state machine against a store that
        PERSISTS what the first read wrote — a fresh fake per call passes against
        the blocked code and proves nothing.
        """
        from app.utils import feed_served_markets as fsm
        from tests.test_feed_served_markets import _FakeRedis

        rc = _FakeRedis()
        monkeypatch.setattr(
            "app.tasks.redis_state.get_redis_client", lambda **kw: rc
        )
        anchor = 1_788_600_000.0

        first = fsm.served_signal(now=anchor)
        assert first.state == fsm.SERVED_NEVER_SEEN, "control: the cold start"

        aged = fsm.served_signal(now=anchor + fsm.SERVED_SIGNAL_GRACE_S + 1)
        assert aged.state == fsm.SERVED_UNAVAILABLE

        harness = _RunHarness(signal=aged, class_rows=_brazil_class_row())
        stats = await harness.run(monkeypatch)

        assert stats["snapshots_written"] >= 1, (
            "the class arm must succeed, or this proves only that a failing run "
            "fails"
        )
        assert stats["served_state"] == fsm.SERVED_UNAVAILABLE
        assert stats["terminal"] == "partial"
        assert not classify_summary(stats).is_green

    @pytest.mark.asyncio
    async def test_the_cold_start_control_still_runs_green(self, monkeypatch):
        """The other side of the same store: at t0 the run is green.

        Without this, the test above is satisfied by a repair that simply never
        permits green during bootstrap — which would alarm on every first deploy
        and be switched off within a week.
        """
        from app.utils import feed_served_markets as fsm
        from tests.test_feed_served_markets import _FakeRedis

        rc = _FakeRedis()
        monkeypatch.setattr(
            "app.tasks.redis_state.get_redis_client", lambda **kw: rc
        )
        signal = fsm.served_signal(now=1_788_600_000.0)
        assert signal.state == fsm.SERVED_NEVER_SEEN

        harness = _RunHarness(signal=signal, class_rows=_brazil_class_row())
        stats = await harness.run(monkeypatch)
        assert stats["terminal"] == "complete"
        assert classify_summary(stats).is_green

    def test_the_terminal_guard_is_not_dead_code(self):
        """It has to fire on the summary shape the run actually returns.

        Pinned separately because the block's probe was exactly this: a plausible
        summary dict fed to the classifier. It returned green.
        """
        base = {
            "markets_attempted": 3,
            "snapshots_written": 3,
            "budget_hit": False,
            "errors": [],
        }
        assert fpr._terminal({**base, "served_signal_ok": True}) == "complete"
        assert fpr._terminal({**base, "served_signal_ok": False}) == "partial"
        # A summary that predates the field keeps its old meaning rather than
        # turning every legacy caller amber.
        assert fpr._terminal(base) == "complete"


class TestTheGuardAnswersInsideTheRoutersWall:
    """#3315, found by the post-deploy check on `f96114d7`.

    The widening was right and it made the guard unreadable. Measured on
    production 2026-09-06 00:20Z, ~10 minutes after the merge went live: the
    four statements the endpoint ran IN SERIES cost 15.1s + 3.3s + 1.4s + 1.1s,
    26.0s end to end, and one read in two came back as Heroku's H12 HTML error
    page. The same census under the pre-#3315 predicate cost 2.2s over 872
    markets; the new pool is 4,916.

    Two failures, not one, and the second is the one that matters. A guard that
    is slow is an annoyance. A guard whose failure arrives as an HTML 503 is a
    guard whose reader cannot distinguish "the invariant holds" from "nobody
    checked" — the exact shape of the bug this endpoint exists to catch
    (gotcha #53), reappearing one level up in the instrument itself.
    """

    def _endpoint_ast(self):
        import ast

        tree = ast.parse(_ADMIN_SRC)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.AsyncFunctionDef)
                and node.name == "futures_price_freshness"
            ):
                return node
        raise AssertionError("futures_price_freshness not found in the module")

    def test_the_wall_is_below_the_routers(self):
        """22s against the router's 30s. Both numbers are load-bearing: above
        30s the wall never fires, and the reader gets HTML instead of JSON."""
        import app.routes.admin_source_health as _health

        assert _health._CENSUS_STATEMENT_TIMEOUT_MS < 30_000
        # And it is actually applied, server-side, per statement.
        import inspect

        src = inspect.getsource(_health._census_rows)
        assert "SET LOCAL statement_timeout" in src
        assert "_CENSUS_STATEMENT_TIMEOUT_MS" in src

    def test_no_census_statement_escapes_the_wall(self):
        """AST, not a substring: a statement issued on the request-scoped
        session carries no timeout, and it is one line to add one back."""
        import ast

        node = self._endpoint_ast()
        for call in ast.walk(node):
            if isinstance(call, ast.Attribute) and call.attr == "execute":
                raise AssertionError(
                    "the endpoint executes SQL outside _census_rows, so that "
                    "statement runs without the wall"
                )

    def test_the_statements_run_concurrently(self):
        """The serial shape is what turned a 15s query into a 26s request.

        Asserted structurally rather than by timing: every `_census_rows` call
        in the endpoint has to be inside the `asyncio.gather`, because one left
        outside it is added back to the wall in full.
        """
        import ast

        node = self._endpoint_ast()
        gathers = [
            c
            for c in ast.walk(node)
            if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute)
            and c.func.attr == "gather"
        ]
        assert len(gathers) == 1, "expected exactly one asyncio.gather"
        assert len(gathers[0].args) >= 3, (
            "the census is three statements; gathering fewer means one of them "
            "is still serial"
        )

    def test_the_total_deadline_is_below_the_routers_and_above_the_statement_wall(
        self,
    ):
        """CERT-1981 follow-up L1B-051B-POOL-CHECKOUT-WALL. Both inequalities
        are load-bearing and they bound it from opposite sides.

        ABOVE the statement wall, so the ordinary slow-query path still trips
        the wall that can NAME the query and report `census_timeout`; a total
        deadline that fired first would turn every slow query into an
        undiagnosable `census_deadline`. BELOW the router's 30s, because the
        whole point is to answer in JSON rather than let Heroku answer in HTML.
        """
        import app.routes.admin_source_health as _health

        assert (
            _health._CENSUS_STATEMENT_TIMEOUT_MS / 1000
            < _health._CENSUS_TOTAL_DEADLINE_S
            < 30
        )

    def test_the_census_is_bounded_as_a_WHOLE_not_only_per_statement(self):
        """`statement_timeout` bounds a statement the server is RUNNING. It
        cannot see the wait for a connection, and this engine's `pool_timeout`
        default is 30s — the router's own limit. So under pool pressure the
        endpoint could H12 in checkout without Postgres being asked anything:
        the exact failure CERT-1981 removed, through the one door it left."""
        import ast

        node = self._endpoint_ast()
        waits = [
            c
            for c in ast.walk(node)
            if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute)
            and c.func.attr == "wait_for"
        ]
        assert len(waits) == 1, "the census gather is not under a total deadline"
        # …and the thing it wraps is the gather, not something cheaper beside it.
        assert any(
            isinstance(a, ast.Call)
            and isinstance(a.func, ast.Attribute)
            and a.func.attr == "gather"
            for a in waits[0].args
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "exc,expected_reason",
        [
            ("pool", "census_pool_exhausted"),
            ("deadline", "census_deadline"),
        ],
    )
    async def test_the_other_two_walls_also_report_unknown_and_say_which(
        self, monkeypatch, exc, expected_reason
    ):
        """THREE causes, three reasons, one verdict.

        A pool that cannot hand out a connection and a deadline that expired
        are not `DBAPIError`, so before this they escaped as a 500 — which a
        reader distinguishes from a green verdict no better than an H12. And
        they must not collapse into one reason: a reader acting on an `unknown`
        needs to know whether to look at the query, the pool, or the endpoint.
        """
        import asyncio as _asyncio

        from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

        import app.routes.admin_source_health as _health

        raised = (
            SQLAlchemyTimeoutError("QueuePool limit of size 10 overflow 10 reached")
            if exc == "pool"
            else _asyncio.TimeoutError()
        )

        async def _boom(sql, params):
            raise raised

        monkeypatch.setattr(_health, "_census_rows", _boom)
        monkeypatch.setattr(_health, "_check_admin_secret", lambda *a, **kw: None)

        out = await _health.futures_price_freshness(
            request=object(), secret="x", max_age_hours=24
        )
        assert out["status"] == "unknown"
        assert out["status_all"] == "unknown"
        assert out["reason"] == expected_reason
        assert "price_dark" not in out

    @pytest.mark.asyncio
    async def test_a_census_that_cannot_finish_does_not_read_green(
        self, monkeypatch
    ):
        """THE POINT OF THE WALL. A timeout must be a third state.

        Before this, a census that blew the router's wall returned an HTML 503
        with no body. Any caller that branches on `status == "red"` — the
        cockpit tile, CERT-404 G5, this lane's own post-deploy check — read that
        as "not red", which is to say as a pass.
        """
        from sqlalchemy.exc import DBAPIError

        import app.routes.admin_source_health as _health

        async def _boom(sql, params):
            raise DBAPIError(
                "SELECT ...",
                {},
                Exception("canceling statement due to statement timeout"),
            )

        monkeypatch.setattr(_health, "_census_rows", _boom)
        monkeypatch.setattr(
            _health, "_check_admin_secret", lambda *a, **kw: None
        )

        out = await _health.futures_price_freshness(
            request=object(), secret="x", max_age_hours=24
        )
        assert out["status"] == "unknown"
        assert out["status_all"] == "unknown"
        assert out["reason"] == "census_timeout"
        # And it must not carry a verdict-shaped zero beside the unknown: a
        # `price_dark: 0` next to `status: unknown` is how a reader talks
        # themselves into green.
        assert "price_dark" not in out
        assert "eligible_markets" not in out


# --- #8718: a tier-1 outright in its last days is re-priced like an identity row ---


class TestInPlayOutrightsAreRepricedOnTheShortClock:
    """#8718. The Presidents Cup winner (Kalshi `KXPRESCUP-26`, tier 1, no
    `event_id`) read USA 85.5% through round 2 while Kalshi traded it at 64¢,
    because the only arm that could see it was the 6h class arm.
    """

    def _sql(self) -> str:
        return _normalise(fpr._IN_PLAY_CANDIDATE_SQL.text)

    def test_the_arm_selects_tier_one_inside_the_horizon_on_the_minute_clock(self):
        sql = self._sql()
        assert "fm.market_tier = 1" in sql
        assert "fm.resolution_date <= now() + make_interval(hours => :in_play_hours)" in sql
        # The window is the identity arms' MINUTE clock, not the class arm's
        # hours — `hours => :stale_minutes` would read 45 as 45 hours.
        assert "make_interval(mins => :stale_minutes)" in sql
        assert "stale_hours" not in sql
        assert "limit :in_play_limit" in sql

    def test_a_row_past_its_stored_date_stays_in_while_unsettled(self):
        """CERT-3515. `KXPRESCUP-26` stores 2026-09-27 14:00Z (Kalshi's EXPECTED
        expiration; `close_time` is 10-11) and Sunday's singles run past it, so
        the shared `resolution_date > NOW()` alone drops the market at the start
        of the final day. The grace branch admits it for a bounded window and is
        STRICTER than the shared contract on settlement: no winner of any shape,
        no venue-settled stamp at all (not merely an unconfirmed one).
        """
        from app.utils.futures_liveness import LIVE_MARKET_SQL, VENUE_SETTLED_KEY

        sql = self._sql()
        # The shared contract is still one arm of the OR — the census holds.
        assert _normalise(LIVE_MARKET_SQL) in sql
        grace = sql.split(" or (", 1)[1]
        assert "fm.status = 'open'" in grace
        assert "fm.source in ('kalshi', 'polymarket')" in grace
        assert "fm.resolution_date <= now()" in grace
        assert (
            "fm.resolution_date > now() - make_interval(hours => :in_play_grace_hours)"
            in grace
        )
        assert f"fm.market_metadata->>'{VENUE_SETTLED_KEY}' is null" in grace
        assert "fo_g.is_winner is true" in grace
        # No shape gate on the winner test: past its date, ANY settled leg ends it.
        assert "expected_winners" not in grace.split("and fm.market_tier", 1)[0]

    def test_the_grace_is_bounded_and_shorter_than_the_horizon(self):
        assert fpr.IN_PLAY_GRACE_HOURS == 36
        assert 0 < fpr.IN_PLAY_GRACE_HOURS < fpr.IN_PLAY_HORIZON_HOURS

    def test_the_constants_match_the_other_identity_windows(self):
        assert fpr.IN_PLAY_REFRESH_MINUTES == fpr.SERVED_REFRESH_MINUTES
        assert fpr.IN_PLAY_REFRESH_MINUTES < 60, "must be a sub-interval of the hourly beat"
        assert fpr.IN_PLAY_HORIZON_HOURS == 72
        # Ceiling well above the measured 22, and small against the Kalshi budget
        # it is taken ahead of.
        assert 22 * 5 < fpr.IN_PLAY_LIMIT < fpr.KALSHI_MARKET_BUDGET

    @pytest.mark.asyncio
    async def test_the_scan_binds_every_parameter_and_tags_the_arm(self):
        seen = {}

        class _S:
            async def execute(self, statement, params=None):
                seen["sql"] = str(statement)
                seen["params"] = params
                return _FakeResult([(16757297, "kalshi", "KXPRESCUP-26", 67447, None, None)])

        out = await fpr._scan_in_play_candidates(_S(), stale_minutes=45)
        assert seen["params"] == {
            "stale_minutes": 45,
            "in_play_hours": fpr.IN_PLAY_HORIZON_HOURS,
            "in_play_grace_hours": fpr.IN_PLAY_GRACE_HOURS,
            "in_play_limit": fpr.IN_PLAY_LIMIT,
        }
        assert [m["id"] for m in out] == [16757297]
        assert out[0]["arm"] == fpr._ARM_IN_PLAY
        assert out[0]["priority"] is True
        assert out[0]["registered"] is False and out[0]["served"] is False

    def test_an_in_play_row_is_taken_ahead_of_an_exhausted_class_budget(self):
        in_play = fpr._rows_to_markets(
            [(16757297, "kalshi", "KXPRESCUP-26", 67447, None, None)],
            arm=fpr._ARM_IN_PLAY,
        )
        klass = fpr._rows_to_markets(
            [(1, "kalshi", "KXBIG", 9_000_000, None, None)], arm=fpr._ARM_CLASS
        )
        taken = fpr._take_for_source(in_play + klass, "kalshi", budget=0)
        assert [m["id"] for m in taken] == [16757297]


class _InPlayHarness(_RunHarness):
    """The real entry point with one in-play Kalshi row and one class row that
    names the SAME market — the Presidents Cup is tier 1, so it is in both."""

    IN_PLAY_ROW = (16757297, "kalshi", "KXPRESCUP-26", 67447, None, None)

    def __init__(self, *, signal):
        super().__init__(signal=signal, class_rows=[self.IN_PLAY_ROW + (0, 1)])
        self.marks: dict[tuple[int, ...], int] = {}
        self.kalshi_fetched: list[str] = []

    class _Session(_RunHarness._Session):
        async def execute(self, statement, params=None):
            if "in_play_hours" in str(statement):
                return _RunHarness._Result([_InPlayHarness.IN_PLAY_ROW])
            return await super().execute(statement, params)

    def _mark(self, ids, ttl_seconds):
        self.marks[tuple(ids)] = ttl_seconds

    async def run(self, monkeypatch):
        from app.tasks import futures_price_refresh as mod

        async def _fetch(service, external_id, **_kw):
            self.kalshi_fetched.append(external_id)
            return None

        async def _no_reach(*a, **k):
            return None

        class _KService:
            async def close(self):
                return None

        monkeypatch.setenv("KALSHI_API_KEY", "test-only")
        monkeypatch.setattr(mod, "_fetch_kalshi_prices", _fetch)
        monkeypatch.setattr(mod, "_kalshi_reach_arm", _no_reach)
        monkeypatch.setattr(
            "app.services.kalshi_api.KalshiAPIService", lambda *a, **k: _KService()
        )
        return await super().run(monkeypatch)


class _PastDateInPlayHarness(_InPlayHarness):
    """CERT-3515: Sunday after 14:00Z. The row is past its stored date, so the
    class arm (which composes the shared `resolution_date > NOW()`) no longer
    returns it — the in-play grace is the ONLY arm that can."""

    def __init__(self, *, signal):
        super().__init__(signal=signal)
        self.class_rows = []


class TestTheRunTreatsAnInPlayOutrightAsIdentity:
    @pytest.mark.asyncio
    async def test_past_its_stored_date_it_is_fetched_once_on_the_short_ttl(
        self, monkeypatch
    ):
        from app.utils.feed_served_markets import SERVED_EMPTY

        signal = type(
            "Sig",
            (),
            {
                "ids": [],
                "state": SERVED_EMPTY,
                "green_allowed": True,
                "shapes": 0,
                "stale_shapes": 0,
                "unreadable_shapes": 0,
            },
        )()
        h = _PastDateInPlayHarness(signal=signal)
        stats = await h.run(monkeypatch)

        assert stats["in_play_candidates"] == 1
        assert stats["candidates"] == 1
        assert stats["in_play_attempted"] == 1
        assert h.kalshi_fetched == ["KXPRESCUP-26"]
        assert h.marks.get((16757297,)) == fpr.IN_PLAY_REFRESH_MINUTES * 60

    @pytest.mark.asyncio
    async def test_counted_once_attempted_and_marked_on_the_short_ttl(self, monkeypatch):
        from app.utils.feed_served_markets import SERVED_EMPTY

        signal = type(
            "Sig",
            (),
            {
                "ids": [],
                "state": SERVED_EMPTY,
                "green_allowed": True,
                "shapes": 0,
                "stale_shapes": 0,
                "unreadable_shapes": 0,
            },
        )()
        h = _InPlayHarness(signal=signal)
        stats = await h.run(monkeypatch)

        assert stats["in_play_candidates"] == 1
        # It qualified on the class arm too, and is ONE candidate, not two.
        assert stats["candidates"] == 1
        assert stats["in_play_attempted"] == 1
        assert h.kalshi_fetched == ["KXPRESCUP-26"]
        # The attempt marker is the identity TTL (45 min), never the class 6h —
        # otherwise the next three beats would skip it and the short clock is
        # undone.
        assert h.marks.get((16757297,)) == fpr.IN_PLAY_REFRESH_MINUTES * 60
        assert h.marks.get(()) == fpr.STALE_AFTER_HOURS * 3600


class _TwinHarness(_RunHarness):
    """#4983: the run hands every priced condition to the twin lookup, with the
    rows it already addressed excluded, and writes the twin the lookup names."""

    TWIN_ID = 999

    def __init__(self, *, twin_rows, **kw):
        super().__init__(**kw)
        self.twin_rows = twin_rows
        self.twin_params: list[dict] = []
        self.written_market_ids: list[int] = []

    class _Session(_RunHarness._Session):
        async def execute(self, statement, params=None):
            sql = str(statement)
            if "fo.external_id = ANY(:leg_keys)" in sql:
                self.outer.twin_params.append(dict(params or {}))
                return _RunHarness._Result(self.outer.twin_rows)
            if "SELECT id, external_id FROM futures_outcomes" in sql:
                self.outer.written_market_ids.append((params or {}).get("mid"))
            return await super().execute(statement, params)


class TestTheRunPricesConditionTwins:
    @pytest.mark.asyncio
    async def test_the_twin_the_lookup_names_is_written(self, monkeypatch):
        from app.utils.feed_served_markets import SERVED_EMPTY, ServedSignal

        harness = _TwinHarness(
            twin_rows=[(_TwinHarness.TWIN_ID, "0xabc")],
            signal=ServedSignal(state=SERVED_EMPTY, ids=[], shapes=2),
            class_rows=_brazil_class_row(),
        )
        stats = await harness.run(monkeypatch)

        assert len(harness.twin_params) == 1
        params = harness.twin_params[0]
        assert params["exclude_ids"] == [112996], (
            "the addressed row must be excluded or it is written twice"
        )
        assert set(params["leg_keys"]) == {"0xabc", "0xabc_yes", "0xabc_no"}
        assert harness.written_market_ids == [112996, _TwinHarness.TWIN_ID]
        assert stats["twin_markets_priced"] == 1
        assert stats["twin_snapshots_written"] == 1

    @pytest.mark.asyncio
    async def test_no_twin_writes_nothing_extra(self, monkeypatch):
        """THE CONTROL: an empty lookup leaves the run exactly as it was."""
        from app.utils.feed_served_markets import SERVED_EMPTY, ServedSignal

        harness = _TwinHarness(
            twin_rows=[],
            signal=ServedSignal(state=SERVED_EMPTY, ids=[], shapes=2),
            class_rows=_brazil_class_row(),
        )
        stats = await harness.run(monkeypatch)

        assert harness.written_market_ids == [112996]
        assert stats["twin_markets_priced"] == 0
        assert stats["twin_snapshots_written"] == 0


# --- #9220: the Series card's playoff-series markets are re-priced on the short clock ---


class TestSeriesCardMarketsAreRepricedOnTheShortClock:
    """#9220. `/events/15318132` (Liberty 91-75 Lynx, Game 1) printed Minnesota
    76% to win the series (Kalshi 45%) and 44% to sweep under a New York win:
    every `KXWNBASERIES*` row last wrote 2026-09-26 05:02Z. They are tier 5,
    volume 8-1,519, no liquidity and no `event_id`, so no arm could see them and
    the discovery poll that did stopped reaching them.
    """

    #: Every open family the page's "Pass 3" served on 2026-09-27, verbatim.
    PRODUCTION_SERIES_TICKERS = (
        "KXWNBASERIES-26NYMINR1",
        "KXWNBASERIESGAMES-26NYMINR1",
        "KXWNBASERIESSCORE-26NYMINR1",
        "KXMLBSERIES-26BOSNYYWC",
        "KXMLBSERIESGAMES-26CHCSDWC",
        "KXMLBSERIESSCORE-26BOSNYYWC",
        # Named before their playoffs so round one does not repeat this.
        "KXNBASERIES-26MINSASR2",
        "KXNBASERIESGAMES-26MINSASR2",
        "KXNHLSERIESSCORE-26EDMFLAR4",
    )

    #: Open Kalshi rows whose NAME says "series" on the same day, and which are
    #: not a game's series: the family must not reach them.
    NOT_A_PLAYOFF_SERIES = (
        "KXTOPSERIESNFLX-27APR25",
        "KXNASCARCUPSERIES-26",
        "KXAISTREAMSERIES-27",
        "KXMLB-26",  # the World Series WINNER, a championship
        "KXWNBAGAME-26SEP29MINNY",
        "KXWNBAMATCHUP-26FIN",
        "KXTEAMSINWS-26",
        "XKXWNBASERIES-26NYMINR1",
        # Hypothetical, and the reason the family ends on the dash: a series-MVP
        # or series-leader family would share the whole prefix.
        "KXNBASERIESMVP-26WCF",
    )

    def _sql(self) -> str:
        return _normalise(fpr._SERIES_CARD_CANDIDATE_SQL.text)

    def test_the_family_selects_every_playoff_series_and_nothing_else(self):
        import re

        family = re.compile(fpr.SERIES_CARD_TICKER_RE)
        missed = [t for t in self.PRODUCTION_SERIES_TICKERS if not family.search(t)]
        leaked = [t for t in self.NOT_A_PLAYOFF_SERIES if family.search(t)]
        assert missed == [] and leaked == [], (missed, leaked)

    def test_the_arm_is_kalshi_only_on_the_shared_liveness_and_minute_clock(self):
        from app.utils.futures_liveness import LIVE_MARKET_SQL

        sql = self._sql()
        assert _normalise(LIVE_MARKET_SQL) in sql
        assert "fm.source = 'kalshi'" in sql
        assert "fm.external_id ~ :series_ticker_re" in sql
        # The identity arms' MINUTE clock, not the class arm's hours.
        assert "make_interval(mins => :stale_minutes)" in sql
        assert "stale_hours" not in sql
        assert "limit :series_card_limit" in sql
        # No value test: failing every one of them is why this arm exists.
        assert ":volume_floor" not in sql and "market_tier" not in sql

    def test_the_ceiling_is_above_a_full_first_round_and_below_the_budget(self):
        # NBA + NHL first rounds together: 16 series x 3 families.
        assert 16 * 3 < fpr.SERIES_CARD_LIMIT < fpr.KALSHI_MARKET_BUDGET

    @pytest.mark.asyncio
    async def test_the_scan_binds_every_parameter_on_the_in_play_clock_and_tags_the_arm(self):
        seen = {}

        class _S:
            async def execute(self, statement, params=None):
                seen["sql"] = str(statement)
                seen["params"] = params
                return _FakeResult(
                    [(62383749, "kalshi", "KXWNBASERIES-26NYMINR1", 1177, None, None)]
                )

        out = await fpr._scan_series_card_candidates(
            _S(), stale_minutes=fpr.IN_PLAY_REFRESH_MINUTES
        )
        assert seen["params"] == {
            "stale_minutes": fpr.IN_PLAY_REFRESH_MINUTES,
            "series_ticker_re": fpr.SERIES_CARD_TICKER_RE,
            "title_ticker_re": fpr.TITLE_TICKER_RE,
            "series_card_limit": fpr.SERIES_CARD_LIMIT,
        }
        assert [m["id"] for m in out] == [62383749]
        assert out[0]["arm"] == fpr._ARM_SERIES_CARD
        assert out[0]["priority"] is True
        assert out[0]["registered"] is False and out[0]["served"] is False

    def test_a_series_row_is_taken_ahead_of_an_exhausted_class_budget(self):
        series = fpr._rows_to_markets(
            [(62383749, "kalshi", "KXWNBASERIES-26NYMINR1", 1177, None, None)],
            arm=fpr._ARM_SERIES_CARD,
        )
        klass = fpr._rows_to_markets(
            [(1, "kalshi", "KXBIG", 9_000_000, None, None)], arm=fpr._ARM_CLASS
        )
        taken = fpr._take_for_source(series + klass, "kalshi", budget=0)
        assert [m["id"] for m in taken] == [62383749]


class _SeriesCardHarness(_InPlayHarness):
    """The real entry point with one Series card row and NOTHING on any other
    arm — the production shape: no class, served, registered or in-play arm
    returned `KXWNBASERIES-26NYMINR1`."""

    SERIES_ROW = (62383749, "kalshi", "KXWNBASERIES-26NYMINR1", 1177, None, None)

    def __init__(self, *, signal):
        super().__init__(signal=signal)
        self.class_rows = []

    class _Session(_InPlayHarness._Session):
        async def execute(self, statement, params=None):
            sql = str(statement)
            if "series_ticker_re" in sql:
                return _RunHarness._Result([_SeriesCardHarness.SERIES_ROW])
            if "in_play_hours" in sql:
                return _RunHarness._Result([])
            return await super().execute(statement, params)


class TestTheRunRepricesTheSeriesCard:
    @pytest.mark.asyncio
    async def test_counted_attempted_fetched_and_marked_on_the_short_ttl(
        self, monkeypatch
    ):
        from app.utils.feed_served_markets import SERVED_EMPTY

        signal = type(
            "Sig",
            (),
            {
                "ids": [],
                "state": SERVED_EMPTY,
                "green_allowed": True,
                "shapes": 0,
                "stale_shapes": 0,
                "unreadable_shapes": 0,
            },
        )()
        h = _SeriesCardHarness(signal=signal)
        stats = await h.run(monkeypatch)

        assert stats["series_card_candidates"] == 1
        assert stats["candidates"] == 1
        assert stats["series_card_attempted"] == 1
        assert stats["in_play_attempted"] == 0
        assert h.kalshi_fetched == ["KXWNBASERIES-26NYMINR1"]
        # The identity TTL, never the class 6h — otherwise the next five beats
        # skip it and a series card goes back to printing the pre-game price.
        assert h.marks.get((62383749,)) == fpr.IN_PLAY_REFRESH_MINUTES * 60


# --- #1845: the playoff grid's title and pennant markets ride the same clock ---


class TestTitleMarketsRideTheSeriesCardClock:
    """#1845. /playoffs/mlb printed Dodgers K32 / Brewers K35 at 01:44Z on
    2026-10-13 while Kalshi read 0.198 / 0.435: every leg of `KXMLB-26` (market
    275, tier 1) last snapshotted 22:22:48Z, and the class arm's 6h market-level
    gate was the only rail that could select it.
    """

    #: The open rows the grid's championship and pennant columns render,
    #: read off production 2026-10-13 (ids 275, 274, 270, 52755651, 52755659,
    #: 12046267).
    TITLE_TICKERS = (
        "KXMLB-26",
        "KXMLBAL-26",
        "KXMLBNL-26",
        "KXNBA-27",
        "KXNHL-27",
        "KXWNBA-26",
    )

    #: Same prefixes, different questions: none of them is a title.
    NOT_A_TITLE = (
        "KXMLBALCY-26",  # AL Cy Young
        "KXMLBNLWEST-26",  # a division
        "KXMLBPLAYOFFS-26",
        "KXMLBBESTRECORD-26",
        "KXMLBALCS-26",
        "KXTEAMSINWS-26",
        "KXNBAEAST-27",
        "KXMLB-26-LAD",  # an OUTCOME ticker, not a market
        "KXMLBSERIES-26BOSNYYWC",
        "KXSB-27",
        "XKXMLB-26",
    )

    def test_the_title_family_selects_every_title_and_nothing_else(self):
        family = re.compile(fpr.TITLE_TICKER_RE)
        missed = [t for t in self.TITLE_TICKERS if not family.search(t)]
        leaked = [t for t in self.NOT_A_TITLE if family.search(t)]
        assert missed == [] and leaked == [], (missed, leaked)

    def test_the_two_families_stay_disjoint(self):
        # The series family's guard pins `KXMLB-26` OUT; the title family must
        # not take a series row either, or the counter below double-reads.
        series = re.compile(fpr.SERIES_CARD_TICKER_RE)
        title = re.compile(fpr.TITLE_TICKER_RE)
        assert not any(series.search(t) for t in self.TITLE_TICKERS)
        assert not any(
            title.search(t)
            for t in TestSeriesCardMarketsAreRepricedOnTheShortClock.PRODUCTION_SERIES_TICKERS
        )

    def test_the_statement_admits_either_family_on_the_same_bounds(self):
        sql = _normalise(fpr._SERIES_CARD_CANDIDATE_SQL.text)
        assert (
            "(fm.external_id ~ :series_ticker_re or fm.external_id ~ :title_ticker_re)"
            in sql.lower()
        )
        assert "fm.source = 'kalshi'" in sql
        assert "make_interval(mins => :stale_minutes)" in sql


class _TitleHarness(_SeriesCardHarness):
    """`KXMLB-26` as production holds it: tier 1, so the class arm returns it
    too, and the series arm must keep it on the identity clock."""

    SERIES_ROW = (275, "kalshi", "KXMLB-26", 123192109, None, None)

    def __init__(self, *, signal):
        super().__init__(signal=signal)
        self.class_rows = [self.SERIES_ROW + (0, 1)]

    class _Session(_SeriesCardHarness._Session):
        async def execute(self, statement, params=None):
            if "series_ticker_re" in str(statement):
                return _RunHarness._Result([_TitleHarness.SERIES_ROW])
            return await super().execute(statement, params)


class TestTheRunRepricesTheWorldSeriesBoard:
    @pytest.mark.asyncio
    async def test_fetched_once_counted_as_a_title_and_marked_on_the_short_ttl(
        self, monkeypatch
    ):
        from app.utils.feed_served_markets import SERVED_EMPTY

        signal = type(
            "Sig",
            (),
            {
                "ids": [],
                "state": SERVED_EMPTY,
                "green_allowed": True,
                "shapes": 0,
                "stale_shapes": 0,
                "unreadable_shapes": 0,
            },
        )()
        h = _TitleHarness(signal=signal)
        stats = await h.run(monkeypatch)

        assert stats["series_card_candidates"] == 1
        assert stats["series_card_title_candidates"] == 1
        assert stats["candidates"] == 1
        assert h.kalshi_fetched == ["KXMLB-26"]
        # Not the class arm's 6h marker, which would hold the board through
        # the next five beats exactly as the 6h snapshot gate did.
        assert h.marks.get((275,)) == fpr.IN_PLAY_REFRESH_MINUTES * 60

    @pytest.mark.asyncio
    async def test_a_series_row_is_not_counted_as_a_title(self, monkeypatch):
        from app.utils.feed_served_markets import SERVED_EMPTY

        signal = type(
            "Sig",
            (),
            {
                "ids": [],
                "state": SERVED_EMPTY,
                "green_allowed": True,
                "shapes": 0,
                "stale_shapes": 0,
                "unreadable_shapes": 0,
            },
        )()
        stats = await _SeriesCardHarness(signal=signal).run(monkeypatch)
        assert stats["series_card_candidates"] == 1
        assert stats["series_card_title_candidates"] == 0


class _ClassScanTimesOutHarness(_TitleHarness):
    """#1845: the class statement hits the 60s bound — 06:51Z 2026-10-13, the
    first run on the title fix, threw there and priced nothing."""

    def __init__(self, *, signal, title_row=True):
        super().__init__(signal=signal)
        self.title_row = title_row
        self.rollbacks = 0

    class _Session(_TitleHarness._Session):
        async def execute(self, statement, params=None):
            from sqlalchemy.exc import OperationalError

            sql = str(statement)
            if "pool AS MATERIALIZED" in sql and "COUNT(*)" not in sql:
                raise OperationalError(
                    "WITH value_pool AS MATERIALIZED (...)",
                    {},
                    Exception("canceling statement due to statement timeout"),
                )
            if "series_ticker_re" in sql and not self.outer.title_row:
                return _RunHarness._Result([])
            return await super().execute(statement, params)

        async def rollback(self):
            self.outer.rollbacks += 1


class TestAClassScanTimeoutStillPricesTheIdentityArms:
    @staticmethod
    def _signal():
        from app.utils.feed_served_markets import SERVED_EMPTY

        return type(
            "Sig",
            (),
            {
                "ids": [],
                "state": SERVED_EMPTY,
                "green_allowed": True,
                "shapes": 0,
                "stale_shapes": 0,
                "unreadable_shapes": 0,
            },
        )()

    @pytest.mark.asyncio
    async def test_the_world_series_board_is_priced_and_the_run_is_partial(
        self, monkeypatch
    ):
        h = _ClassScanTimesOutHarness(signal=self._signal())
        stats = await h.run(monkeypatch)

        assert h.kalshi_fetched == ["KXMLB-26"]
        assert stats["series_card_title_candidates"] == 1
        assert stats["class_scan_failed"] is True
        assert h.rollbacks >= 1
        assert any(e.startswith("class scan: ") for e in stats["errors"]), stats["errors"]
        assert "statement timeout" in " ".join(stats["errors"])
        # The harness's Kalshi fetch writes no snapshot, so the terminal is the
        # attempted-and-wrote-nothing `failed`; what matters is it never greens.
        assert stats["terminal"] != "complete"

    @pytest.mark.asyncio
    async def test_nothing_else_stale_is_failed_not_complete(self, monkeypatch):
        # The early "nothing stale" exit sets its terminal literally; without
        # the clause this run would read `complete` over an unread class arm.
        h = _ClassScanTimesOutHarness(signal=self._signal(), title_row=False)
        stats = await h.run(monkeypatch)

        assert h.kalshi_fetched == []
        assert stats["class_scan_failed"] is True
        assert stats["terminal"] == "failed"

    @pytest.mark.asyncio
    async def test_a_healthy_run_reports_the_flag_false(self, monkeypatch):
        stats = await _TitleHarness(signal=self._signal()).run(monkeypatch)
        assert stats["class_scan_failed"] is False
        assert not any(e.startswith("class scan: ") for e in stats["errors"])
