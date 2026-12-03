"""Fable review of #14291, second head: the same race at other moments of one fill."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import insert, select

from app.models.models import FuturesChartCache, FuturesOddsSnapshot
from app.services import futures_chart_cache as svc
from tests.integration import test_futures_chart_cache_14002_pg as h

pytestmark = h.pytestmark
UTC = h.UTC


@pytest.mark.parametrize("which", ["market", "single_outcome"])
@pytest.mark.parametrize(
    "moment",
    ["last_checkpoint", "first_checkpoint", "every_checkpoint", "mark_with_no_time"],
)
async def test_late_write_at_other_moments(monkeypatch, which, moment):
    async with h._isolated_pg_schema() as Session:
        base_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=3)
        mid = {"market": 8500, "single_outcome": 8600}[which] + [
            "last_checkpoint",
            "first_checkpoint",
            "every_checkpoint",
            "mark_with_no_time",
        ].index(moment)
        async with Session() as s:
            _, oids = await h._seed_dense_market(
                s,
                market_id=mid,
                n_outcomes=6,
                n_instants=500,
                step_hours=8.0,
                end_ts=base_now - timedelta(hours=2),
                mutually_exclusive=True,
                source="odds_api",
            )
        target = oids[0]
        scope = (
            svc.market_scope_key(hours=4320)
            if which == "market"
            else svc.single_outcome_scope_key(target, 4320)
        )
        real_upsert = svc._upsert_cache_row
        seen = {"n": 0, "planted": 0}

        async def plant(late_ts, with_time=True):
            async with Session() as s2:
                await s2.execute(
                    insert(FuturesOddsSnapshot),
                    [
                        {
                            "outcome_id": target,
                            "bookmaker": "book_a",
                            "probability": 0.88,
                            "yes_bid": 0.88,
                            "yes_ask": 0.89,
                            "last_price": 0.88,
                            "captured_at": late_ts,
                            "reading_count": 1,
                        }
                    ],
                )
                await svc.mark_futures_chart_cache_dirty(
                    s2, [target], earliest_ts=late_ts if with_time else None
                )
                await s2.commit()
            seen["planted"] += 1

        async def racing_upsert(db, *, market_id, scope_key, values):
            seen["n"] += 1
            cur = values.get("fill_cursor_at")
            status = values.get("fill_status")
            if moment == "last_checkpoint" and status == "ready" and seen["planted"] == 0:
                await plant(base_now - timedelta(days=100, minutes=7))
            elif (
                moment == "first_checkpoint"
                and seen["n"] == 2
                and seen["planted"] == 0
                and cur is not None
            ):
                await plant(svc.ensure_utc(cur) - timedelta(days=3, minutes=7))
            elif (
                moment == "every_checkpoint"
                and seen["planted"] < 4
                and cur is not None
                and status != "ready"
                and seen["n"] % 3 == 0
            ):
                await plant(svc.ensure_utc(cur) - timedelta(days=2, minutes=7 + seen["planted"]))
            elif (
                moment == "mark_with_no_time"
                and seen["planted"] == 0
                and cur is not None
                and svc.ensure_utc(cur) > base_now - timedelta(days=120)
            ):
                await plant(base_now - timedelta(days=150, minutes=7), with_time=False)
            return await real_upsert(db, market_id=market_id, scope_key=scope_key, values=values)

        monkeypatch.setattr(svc, "_upsert_cache_row", racing_upsert)
        async with Session() as s:
            res = await svc.fill_futures_chart_cache_scope_async(s, mid, scope, now=base_now)
            # A fill that gave way to the writer may need one more call to finish; that is fine.
            if res.get("terminal") != "complete":
                monkeypatch.setattr(svc, "_upsert_cache_row", real_upsert)
                res2 = await svc.fill_futures_chart_cache_scope_async(s, mid, scope, now=base_now)
            else:
                res2 = None
        monkeypatch.setattr(svc, "_upsert_cache_row", real_upsert)

        async with Session() as s:
            row = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == mid,
                        FuturesChartCache.scope_key == scope,
                    )
                )
            ).scalar_one()
            state = (row.fill_status, bool(row.dirty), row.row_count)
            oid_arg = None if which == "market" else target
            live = h._history_points_by_outcome(
                await h._run_history(s, mid, hours=4320, outcome_id=oid_arg, bypass_cache=True)
            )
            cached = h._history_points_by_outcome(
                await h._run_history(s, mid, hours=4320, outcome_id=oid_arg, bypass_cache=False)
            )
        diff = {
            o: (len(live[o]), len(cached.get(o, [])))
            for o in live
            if live[o] != cached.get(o)
        }
        print(
            f"\nFABLE {which}/{moment}: first={res.get('terminal')}/{res.get('reason')} "
            f"second={(res2 or {}).get('terminal')} upserts={seen['n']} planted={seen['planted']} "
            f"row={state} differing={diff}"
        )
        assert seen["planted"] >= 1, "nothing was planted"
        usable = state[0] == "ready" and not state[1]
        assert (
            (not usable) or cached == live
        ), "stored chart is served as ready and clean but differs from the live chart"
