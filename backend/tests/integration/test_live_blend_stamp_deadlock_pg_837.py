"""Two venues' live stamps no longer deadlock each other. #837, real Postgres.

## what production showed

`worker-ws` runs the Kalshi and Polymarket consumers side by side, each with its
own `LiveBlendRefresher`, and each stamps a BATCH of live events'
`win_probability_sources` inside one transaction. Walked in join order, two
overlapping batches locked the same `events` rows in opposite orders. Postgres
log, 2026-09-24 19:38:07Z::

    ERROR:  deadlock detected
    DETAIL: Process 2268400 waits for ShareLock on transaction 22324307;
            blocked by process 2268393.
    CONTEXT: while updating tuple (3869,9) in relation "events"
    ERROR:  current transaction is aborted, commands ignored until end of
            transaction block

Five of those in 13 minutes on a nine-game Thursday slate. The second line is
the expensive one: the per-event `except` logged the victim and carried on, but
a deadlock aborts the whole transaction, so every later event in the batch
failed too and the commit discarded the stamps that HAD succeeded. The
Polymarket headline on five live games (the #837 specimen among them, market
62155959) waited for the next price instead of showing this one.

## what these cases prove, against real row locks

Both arms run the REAL `_refresh_batch` on one engine, concurrently. A barrier
inside `_oriented` (called just before each event's UPDATE) holds each arm after
its first stamp until the other arm has stamped its first — the exact
interleaving that deadlocks when the two orders disagree.

* ``test_both_arms_stamp_both_events`` is the ship: with one lock order the
  second arm simply waits for the first, and all four stamps land, 0 errors.
* ``test_a_deadlock_costs_one_event_not_the_batch`` is the control AND the
  savepoint's case: one arm is forced back into the opposite order, so the
  harness really does deadlock (the log says so), and the victim still commits
  the event it had already stamped. Before the savepoint it lost both.
"""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import logging
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

#: A database of its own, for the reason `test_a_delay_is_not_silence_pg_7617.py`
#: gives: this file drops and creates the tables it touches. No fallback URL.
DB_URL = os.environ.get("BLEND_DEADLOCK_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set BLEND_DEADLOCK_DATABASE_URL to run the real-Postgres #837 stamp "
            "deadlock gate (CI job `search-recall` provisions a disposable one)"
        ),
    ),
]

#: How long an arm holds at the barrier for its sibling. In the ship case the
#: sibling is blocked on a row lock and never arrives, so this is also how long
#: that case takes; it only has to exceed scheduling noise.
BARRIER_S = 2.0


def _acknowledged(batch):
    """As Redis does (#10090 attempt151): a positive PUBLISH reply per frame
    acknowledges its revision, so the stamp's publication intent is settled
    and recovery owes no price-free control for it."""
    return {
        (f["event_id"], f["rev"][str(f["event_id"])]) for f in batch
        if isinstance(f.get("rev"), dict)
        and type(f["rev"].get(str(f["event_id"]))) is int
    }


@pytest.fixture
async def maker():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.services.database import Base

    wanted = [
        Base.metadata.tables[name]
        for name in (
            "sports", "teams", "venues", "events", "futures_markets", "futures_outcomes", "win_prob_snapshots",
            # #10090 attempt151: a stamp commits its publication intent here.
            "owed_chart_points",
        )
    ]
    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all, tables=wanted, checkfirst=True)
        await conn.run_sync(Base.metadata.create_all, tables=wanted)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _seed(maker) -> list[int]:
    """Two live events, each linked to one Kalshi and one Polymarket market."""
    from app.models.models import Event, FuturesMarket, Sport

    async with maker() as session:
        sport = Sport(key="baseball_mlb", name="MLB")
        session.add(sport)
        await session.flush()
        ids = []
        for n in range(2):
            event = Event(
                sport_id=sport.id,
                home_team_name=f"Cubs {n}",
                away_team_name=f"Marlins {n}",
                commence_time=datetime.now(timezone.utc),
                status="live",
                win_probability_sources={},
            )
            session.add(event)
            await session.flush()
            ids.append(event.id)
        low, high = sorted(ids)
        # Insertion order is heap order on a fresh table, and the batch's join
        # has no ORDER BY: so the Kalshi arm meets HIGH first and the Polymarket
        # arm meets LOW first. That disagreement is production's, and it is
        # what makes the ship case fail if the batch walks join order.
        for source, event_id in (
            ("kalshi", high), ("kalshi", low), ("polymarket", low), ("polymarket", high),
        ):
            session.add(
                FuturesMarket(
                    sport_id=sport.id, event_id=event_id, source=source,
                    external_id=f"{source}-{event_id}", name=f"game {event_id}",
                )
            )
            await session.flush()  # one INSERT per row: insertion order is kept
        await session.commit()
    return [low, high]


async def _run_both_arms(maker, monkeypatch, *, reverse_arm=None, direct_batch=False):
    """Run the real `_refresh_batch` for both venues at once, return (stats, frames).

    e0b52e11ed: `refresh` now gives each event its own write transaction, so a
    two-event refresh holds one row at a time. ``direct_batch`` drives the
    two-event `_refresh_batch` transaction itself — the shape that deadlocked
    in production and that the per-event savepoint still contains.
    """
    from app.tasks import live_blend_refresh as lbr
    from app.utils import live_blend

    event_ids = await _seed(maker)
    price = {"kalshi": 0.55, "polymarket": 0.57}

    def _reading(group, home, away):
        source = group[0].market.source
        return SimpleNamespace(home_probability=price[source], eligibility=None)

    monkeypatch.setattr(live_blend, "compute_source_home_probability", _reading)

    @contextlib.asynccontextmanager
    async def _session(**_kwargs):
        async with maker() as session:
            yield session
            await session.commit()

    monkeypatch.setattr("app.tasks.base.get_task_session", _session)

    if reverse_arm is not None:
        # The control: this one arm walks its batch in the opposite order, which
        # is what join order did to one of the two arms in production.
        def _sorted(xs, *a, **k):
            out = builtins.sorted(xs, *a, **k)
            task = asyncio.current_task()
            return out[::-1] if task and task.get_name() == reverse_arm else out

        monkeypatch.setattr(lbr, "sorted", _sorted, raising=False)

    holding = {"kalshi": asyncio.Event(), "polymarket": asyncio.Event()}
    frames = {"kalshi": [], "polymarket": []}
    arms = {}
    for source in ("kalshi", "polymarket"):
        # Waits unbounded, as before the #837 tail fix: these two cases are
        # about lock ORDER and the savepoint, and a 500ms timeout (under the 1s
        # deadlock_timeout) would stop the control from ever deadlocking.
        arm = lbr.LiveBlendRefresher(source, stamp_lock_timeout_ms=None)
        calls = {"n": 0}
        other = "polymarket" if source == "kalshi" else "kalshi"

        async def _oriented(
            session, event_id, home_prob, _calls=calls, _me=source, _other=other,
            *, reading=None, before_fallback=None, **kw,
        ):
            _calls["n"] += 1
            if _calls["n"] == 2:  # first event's UPDATE is done: its row is locked
                holding[_me].set()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(holding[_other].wait(), BARRIER_S)
            return home_prob

        async def _publish(batch, _me=source):
            frames[_me].extend(batch)
            return _acknowledged(batch)

        arm._oriented = _oriented
        arm._publish = _publish
        # No chart points here: this gate is about the stamp's locks.
        now_mark = float("inf")
        arm._last_snapshot_at = {eid: now_mark for eid in event_ids}
        arms[source] = arm

    def stamp(arm):
        if direct_batch:
            arm._dispositions = {}
            return arm._refresh_batch(event_ids, lbr._mono())
        return arm.refresh(event_ids)

    tasks = [
        asyncio.create_task(stamp(arms[s]), name=s)
        for s in ("kalshi", "polymarket")
    ]
    await asyncio.wait_for(asyncio.gather(*tasks), 30)

    from sqlalchemy import select

    from app.models.models import Event

    async with maker() as session:
        stored = dict(
            (
                await session.execute(
                    select(Event.id, Event.win_probability_sources).where(
                        Event.id.in_(event_ids)
                    )
                )
            ).all()
        )
    written = {s: dict(arms[s]._last_written_value) for s in arms}
    return event_ids, {s: {**arms[s].stats, "written": written[s]} for s in arms}, frames, stored


async def test_both_arms_stamp_both_events(maker, monkeypatch, caplog):
    caplog.set_level(logging.ERROR, logger="app.tasks.live_blend_refresh")
    event_ids, stats, frames, stored = await _run_both_arms(maker, monkeypatch)

    assert not [r for r in caplog.records if "deadlock" in str(r.exc_info).lower()]
    for source in ("kalshi", "polymarket"):
        assert stats[source]["errors"] == 0, stats[source]
        assert stats[source]["stamped"] == 2, stats[source]
        assert sorted(f["event_id"] for f in frames[source]) == event_ids
    for eid in event_ids:
        assert set(stored[eid]) == {"kalshi", "polymarket"}, stored[eid]


async def test_a_deadlock_costs_one_event_not_the_batch(maker, monkeypatch, caplog):
    caplog.set_level(logging.ERROR, logger="app.tasks.live_blend_refresh")
    event_ids, stats, frames, stored = await _run_both_arms(
        maker, monkeypatch, reverse_arm="kalshi", direct_batch=True,
    )

    # The control half: opposite orders really do deadlock in this harness.
    deadlocks = [r for r in caplog.records if "deadlock detected" in str(r.exc_info)]
    assert len(deadlocks) == 1, [str(r.exc_info)[-300:] for r in caplog.records]
    assert stats["kalshi"]["errors"] + stats["polymarket"]["errors"] == 1

    # The savepoint half: the victim lost ONE event and kept the other.
    victim = "kalshi" if stats["kalshi"]["errors"] else "polymarket"
    survivor = "polymarket" if victim == "kalshi" else "kalshi"
    assert stats[victim]["stamped"] == 1, stats[victim]
    assert len(stats[victim]["written"]) == 1, "a rolled-back stamp must not read as written"
    assert len(frames[victim]) == 1, "the victim must still publish the event it kept"
    assert stats[survivor]["stamped"] == 2
    stamped_keys = sum(len(stored[eid]) for eid in event_ids)
    assert stamped_keys == 3, stored


#: How long the foreign transaction holds the row. Production held 10.6s; this
#: only has to be long enough that "waited it out" and "gave up at 500ms" cannot
#: be confused with scheduling noise.
FOREIGN_HOLD_S = 3.0


async def _one_arm_behind_a_foreign_lock(maker, monkeypatch, *, lock_timeout_ms):
    """The #837 tail specimen, against a real row lock.

    Another connection — standing in for the worker-realtime transaction that
    held a live game's `events` row for 10.6s on 2026-09-24 23:16:09Z — takes
    `FOR UPDATE` on the LOW event and sits on it. One arm then refreshes BOTH
    events. Returns (elapsed_s, stats, frames, arm, event_ids, release).
    """
    import time

    from sqlalchemy import text

    from app.tasks import live_blend_refresh as lbr
    from app.utils import live_blend

    event_ids = await _seed(maker)
    low, high = event_ids

    monkeypatch.setattr(
        live_blend, "compute_source_home_probability",
        lambda group, home, away: SimpleNamespace(home_probability=0.565, eligibility=None),
    )

    @contextlib.asynccontextmanager
    async def _session(**_kwargs):
        async with maker() as session:
            yield session
            await session.commit()

    monkeypatch.setattr("app.tasks.base.get_task_session", _session)

    holder = maker()
    await holder.execute(text("SELECT id FROM events WHERE id = :id FOR UPDATE"), {"id": low})
    release = asyncio.get_running_loop().create_task(asyncio.sleep(FOREIGN_HOLD_S))

    async def _release_later():
        await release
        await holder.commit()
        await holder.close()

    releaser = asyncio.create_task(_release_later())

    arm = lbr.LiveBlendRefresher("polymarket", stamp_lock_timeout_ms=lock_timeout_ms)
    frames = []

    async def _oriented(session, event_id, home_prob, *, reading=None, before_fallback=None,
                        **kw):
        return home_prob

    async def _publish(batch):
        frames.extend(batch)
        return _acknowledged(batch)

    arm._oriented = _oriented
    arm._publish = _publish
    arm._last_snapshot_at = {eid: float("inf") for eid in event_ids}

    started = time.monotonic()
    await asyncio.wait_for(arm.refresh(event_ids), 30)
    elapsed = time.monotonic() - started
    return elapsed, arm.stats, frames, arm, event_ids, releaser


async def test_a_foreign_row_lock_no_longer_freezes_the_other_games(maker, monkeypatch):
    elapsed, stats, frames, arm, (low, high), releaser = await _one_arm_behind_a_foreign_lock(
        maker, monkeypatch, lock_timeout_ms=lbr_default()
    )

    # THE SHIP: the unlocked game is stamped and pushed without waiting out
    # the foreign transaction.
    assert elapsed < FOREIGN_HOLD_S / 2, f"the batch waited {elapsed:.2f}s behind a lock"
    assert [f["event_id"] for f in frames] == [high]
    assert stats["stamped"] == 1 and stats["errors"] == 0, stats
    assert stats["lock_skipped"] == 1, stats
    assert arm._lock_retry == {low}

    # And the locked game is not stranded: once the holder commits, the next
    # flush stamps it even though that flush's batch does not name it.
    await releaser
    await arm.refresh([])
    assert [f["event_id"] for f in frames] == [high, low]
    assert arm.stats["stamped"] == 2 and arm.stats["errors"] == 0, arm.stats


async def test_control_unbounded_waits_do_freeze_the_batch(maker, monkeypatch):
    """Without this the case above could pass on a rig whose lock binds nothing."""
    elapsed, stats, frames, _arm, (low, high), releaser = await _one_arm_behind_a_foreign_lock(
        maker, monkeypatch, lock_timeout_ms=None
    )
    await releaser
    assert elapsed >= FOREIGN_HOLD_S * 0.9, f"returned after {elapsed:.2f}s: the lock did not bind"
    assert sorted(f["event_id"] for f in frames) == [low, high]
    assert stats["lock_skipped"] == 0


def lbr_default() -> int:
    from app.tasks.live_blend_refresh import DEFAULT_STAMP_LOCK_TIMEOUT_MS

    return DEFAULT_STAMP_LOCK_TIMEOUT_MS


# ── #11138: the budget bounds the WHOLE stamp statement ─────────────────────
#
# v5763 10:36:27Z: Kalshi's stamp of PM 15331282 wrote its clock at .419 and
# committed ~29.2 (its chart point drew after points stamped 29.25), so the PM
# stamp queued behind it gave up at 28.625 and published at 29.258. Both carried
# the 500 ms `lock_timeout`, which bounds each lock ACQUISITION: a stamp that
# queues behind a holder and then behind the writer that took the row first
# waits twice, each under budget. Here a foreign holder (FOR UPDATE) releases
# into a queued writer that then holds the row too; the arm queues behind both.

#: Test-local budget, wide enough that neither single wait below can reach it on
#: a slow runner, while their sum clearly does.
CHAIN_BUDGET_MS = 2000
#: How long the holder keeps the row after the arm queues, and how long the
#: queued writer then keeps it. Each < budget; together > budget.
CHAIN_HOLD_S = 1.25


async def _one_arm_behind_a_chain(
    maker, monkeypatch, *, statement_bound, trace: dict | None = None
):
    import time

    from sqlalchemy import text

    from app.tasks import live_blend_refresh as lbr
    from app.utils import live_blend, repair_lock_budget

    event_ids = await _seed(maker)
    low, _high = event_ids
    monkeypatch.setattr(
        live_blend, "compute_source_home_probability",
        lambda group, home, away: SimpleNamespace(home_probability=0.565, eligibility=None),
    )
    if not statement_bound:
        # The parent's behaviour: the stamp installs its lock budget only.
        monkeypatch.setattr(
            repair_lock_budget, "SET_LOCK_AND_STATEMENT_TIMEOUT_SQL",
            repair_lock_budget.SET_LOCK_TIMEOUT_SQL,
        )

    @contextlib.asynccontextmanager
    async def _session(**_kwargs):
        async with maker() as session:
            yield session
            await session.commit()

    monkeypatch.setattr("app.tasks.base.get_task_session", _session)

    holder, writer = maker(), maker()
    await holder.execute(text("SELECT id FROM events WHERE id = :id FOR UPDATE"), {"id": low})
    writer_has_row = asyncio.Event()
    writer_released = asyncio.Event()
    writer_released_at: list[float] = []

    async def _writer():
        await writer.execute(
            text("UPDATE events SET home_score = 1 WHERE id = :id"), {"id": low},
        )
        writer_has_row.set()
        await asyncio.sleep(CHAIN_HOLD_S)
        await writer.commit()
        writer_released_at.append(time.monotonic())
        writer_released.set()
        await writer.close()

    writing = asyncio.create_task(_writer())
    # Wait deterministically until `_writer` is actually queued on Postgres's row lock
    # so `arm.refresh` can never enter the lock queue ahead of it on a busy runner.
    writer_queued = False
    for _ in range(500):
        async with maker() as probe:
            seen_writer = (await probe.execute(text(
                "SELECT 1 FROM pg_stat_activity WHERE datname = current_database()"
                " AND wait_event_type = 'Lock'"
                " AND query ILIKE '%SET home_score = 1%'"
            ))).first()
        if seen_writer:
            writer_queued = True
            break
        await asyncio.sleep(0.01)
    assert writer_queued, "rig: writer never queued behind holder"

    waiting_since = []
    holder_released_at: list[float] = []

    async def _release_holder():
        # Clocked from the stamp's UPDATE actually waiting, not from the call:
        # a slow runner's reads before it must not eat the chain.
        while not waiting_since:
            async with maker() as probe:
                seen = (await probe.execute(text(
                    "SELECT 1 FROM pg_stat_activity WHERE datname = current_database()"
                    " AND wait_event_type = 'Lock'"
                    " AND query ILIKE '%SET win_probability_sources%'"
                ))).first()
            if seen:
                waiting_since.append(time.monotonic())
            else:
                await asyncio.sleep(0.01)
        await asyncio.sleep(CHAIN_HOLD_S)
        await holder.commit()
        holder_released_at.append(time.monotonic())
        await holder.close()

    arm = lbr.LiveBlendRefresher("polymarket", stamp_lock_timeout_ms=CHAIN_BUDGET_MS)
    frames = []

    async def _oriented(session, event_id, home_prob, *, reading=None, before_fallback=None,
                        **kw):
        return home_prob

    async def _publish(batch):
        frames.extend(batch)
        return _acknowledged(batch)

    arm._oriented = _oriented
    arm._publish = _publish
    arm._last_snapshot_at = {eid: float("inf") for eid in event_ids}

    releasing = asyncio.create_task(_release_holder())
    await asyncio.wait_for(arm.refresh([low]), 30)
    stamp_finished_at = time.monotonic()
    assert waiting_since, "rig: the stamp never queued behind the holder"
    waited = stamp_finished_at - waiting_since[0]
    assert writer_has_row.is_set() or not frames, "rig: the arm cannot pass the writer"
    if trace is not None:
        trace.update(
            {
                "waiting_since": waiting_since[0],
                "holder_released_at": holder_released_at[0] if holder_released_at else None,
                "writer_released": writer_released,
                "writer_released_at": writer_released_at[0] if writer_released_at else None,
                "stamp_finished_at": stamp_finished_at,
            }
        )
    return waited, arm, frames, low, releasing, writing


async def test_a_chained_row_wait_is_cut_at_the_budget_and_requeued(maker, monkeypatch):
    waited, arm, frames, low, releasing, writing = await _one_arm_behind_a_chain(
        maker, monkeypatch, statement_bound=True,
    )
    # THE SHIP: the stamp stops occupying the row's queue at its budget — it
    # returns while the queued writer still holds the row, so no sibling stamp
    # queues behind a wait that has outlived its own bound.
    assert not writing.done(), f"the stamp waited out the whole chain ({waited:.2f}s)"
    assert waited < 2 * CHAIN_HOLD_S, f"the stamp held the queue {waited:.2f}s"
    assert frames == [] and arm.stats["lock_skipped"] == 1, arm.stats
    assert arm.stats["errors"] == 0 and arm._lock_retry == {low}, arm.stats

    # Requeued, not lost: once the row is free the next flush stamps it.
    await asyncio.gather(releasing, writing)
    await arm.refresh([])
    assert [f["event_id"] for f in frames] == [low]
    assert arm.stats["stamped"] == 1 and arm.stats["errors"] == 0, arm.stats


async def test_control_lock_timeout_alone_lets_one_stamp_outlive_its_budget(maker, monkeypatch):
    """Without this the case above could pass on a rig whose chain never
    outlasts the budget: here the parent's per-acquisition bound waits through
    both holders and stamps."""
    trace: dict = {}
    waited, arm, frames, low, releasing, writing = await _one_arm_behind_a_chain(
        maker, monkeypatch, statement_bound=False, trace=trace,
    )
    assert trace["writer_released"].is_set(), (
        f"control returned before second holder released (waited={waited:.2f}s)"
    )
    assert trace["stamp_finished_at"] >= trace["writer_released_at"], (
        f"control stamp finished before second holder committed ({waited:.2f}s)"
    )
    chain_held = trace["writer_released_at"] - trace["waiting_since"]
    assert chain_held > CHAIN_BUDGET_MS / 1000, (
        f"rig chain ({chain_held:.2f}s) did not outlast {CHAIN_BUDGET_MS / 1000:.2f}s budget"
    )
    assert waited >= chain_held, f"stamp waited {waited:.2f}s < chain_held {chain_held:.2f}s"
    await asyncio.gather(releasing, writing)
    assert [f["event_id"] for f in frames] == [low], arm.stats
    assert arm.stats["lock_skipped"] == 0 and arm.stats["errors"] == 0, arm.stats
