"""Default DNPL admits new games after stale/deleted rows leave the slate."""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta

import pytest
from redis.asyncio import Redis
from sqlalchemy import select, text

from app.models.models import Event, Sport
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils import blend_preview
from app.utils.live_push import event_channel
from app.utils.preview_reservations import RESERVATIONS_ENV
from tests.integration.test_live_blend_grouped_commit_8129_pg import DB_URL, rig  # noqa: F401
from tests.test_blend_preview_ledger_tsp1_10090 import redis_kwargs, _ev, _capacity_event, BASE10  # noqa: F401

pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(
    not DB_URL, reason="requires disposable SEARCH_TEST_DATABASE_URL",
)]


@pytest.fixture
async def capacity(rig, redis_kwargs, monkeypatch):
    # `_capacity_event` fills the six v1 reservations (192,64,128,64,48,16;
    # total 512). The default is production's v2 split since the settings
    # freeze (docs/live-settings.md), so every registry here is v1 explicitly.
    monkeypatch.setenv(RESERVATIONS_ENV, '192,64,128,64,48,16')
    blend_preview.reset_registry_for_tests()
    # These retained lifecycle/relay controls exercise the legacy key and wire
    # contract explicitly. Default v3 producer coverage uses a ready PG domain.
    monkeypatch.setattr(blend_preview, '_REGISTRY',
                        blend_preview.LedgerRegistry(sources=('kalshi', 'polymarket')))
    client = Redis(**redis_kwargs)
    registry = blend_preview.registry()
    await registry.claim(client.execute_command, 'kalshi')
    await registry.claim(client.execute_command, 'polymarket')
    reads = []

    @asynccontextmanager
    async def factory():
        async with rig.maker() as session:
            execute = session.execute
            async def recording(statement, *args, **kwargs):
                reads.append(str(statement))
                return await execute(statement, *args, **kwargs)
            session.execute = recording
            yield session
            await session.commit()

    worker = LiveBlendRefresher('kalshi', session_factory=factory)
    monkeypatch.setattr(worker, '_client', lambda: client)
    now = datetime.now(timezone.utc)
    contexts = {}
    async with rig.maker() as session:
        keys = ('americanfootball_nfl', 'basketball_wnba', 'tennis_atp')
        session.add_all([Sport(id=i+1, key=key, name=key) for i, key in enumerate(keys)])
        await session.flush()
        for eid in range(1, 514):
            # Keep raced late candidate481 in Other upcoming without changing
            # any bucket total;497 takes its active position.
            event = _capacity_event(497 if eid == 481 else 481 if eid == 497 else eid)
            event.sport_key = event.sport_key or 'tennis_atp'
            event.preview_context_at = now
            event.commence_time = now + timedelta(hours=1 if event.status == 'scheduled' else -1)
            contexts[eid] = event
            session.add(Event(id=eid, sport_id=keys.index(event.sport_key)+1, status=event.status,
                              home_team_name='A', away_team_name='B',
                              commence_time=event.commence_time,
                              win_probability_sources=BASE10, win_probability_sources_rev=10))
        await session.commit()
    for eid in range(1, 513):
        ops = registry.propose(eid, 'kalshi', value=.7, event=contexts[eid],
                               row_sources=BASE10, row_rev=10, stamped_at=now)
        assert ops
        await registry.execute(ops, client.execute_command, event_channel, worker.preview_stats)
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512
    # Warm asyncpg pool/statement state (#13555) before timed admissions run.
    async with rig.maker() as warm:
        await warm.execute(text("SELECT 1"))
    try:
        yield worker, registry, client, reads
    finally:
        await worker._close_preview_maintenance()
        await client.aclose()
        blend_preview.reset_registry_for_tests()


@pytest.fixture
async def ordinary_capacity(capacity, monkeypatch):
    """Only #11550 ordinary lifecycle semantics; policy retirement is disabled.

    The separate reservation integration suite and full-capacity scan control
    run both paths together. Classification remains enabled in these cases.
    """
    worker = capacity[0]
    async def no_policy_retirement(event_ids, ticket, deadline_ms, when):
        return None
    monkeypatch.setattr(worker, '_retire_policy_preview_events', no_policy_retirement)
    return capacity


@pytest.fixture
def unhurried_pass(monkeypatch):
    """One upkeep pass ends when its batch is done, not when this machine's second is.

    Production gives a pass one second and each retirement 250 ms, and what a pass
    does not reach waits for the next one, 30 s later. On a loaded runner a pass
    got through 0 to 31 of the batch's 32 retirements, each a Redis ticket, a
    database read and a commit (#13555, #15544). A case that counts what ONE pass
    retires, and never waits for a budget to run out, therefore gets longer ones.
    The batch bound, the order and every fence are unchanged.
    """
    real_timeout = asyncio.timeout
    monkeypatch.setattr(asyncio, 'timeout',
                        lambda delay: real_timeout(None if delay is None else max(delay, 60)))


async def fresh_event(rig, eid, ticket):
    """An actual canonical row read after its Redis ticket."""
    from types import SimpleNamespace
    worker_query = LiveBlendRefresher._reservation_context_query([eid])
    async with rig.maker() as session:
        row = (await session.execute(worker_query)).first()
    return SimpleNamespace(**row._mapping, preview_read_ticket=ticket,
                           espn_win_prob_home=None, opening_home_probability=None)


@pytest.mark.parametrize('state', ['suspended', 'scheduled', 'deleted'])
async def test_full_stale_slate_retires_and_new_live_event_publishes(
        rig, ordinary_capacity, unhurried_pass, state):
    worker, registry, client, reads = ordinary_capacity
    before_disappearance = await fresh_event(rig, 1, 0)
    async with rig.engine.begin() as conn:
        if state == 'deleted':
            await conn.execute(text('DELETE FROM events WHERE id <= 512'))
        else:
            await conn.execute(text("UPDATE events SET status=:status, "
                                    "commence_time=NOW()-INTERVAL '3 days' WHERE id <= 512"),
                               {'status': state})
    # Prepared before disappearance: it must never resurrect the old chain.
    stale = registry.propose(1, 'polymarket', value=.8, event=before_disappearance,
                             row_sources=BASE10, row_rev=10,
                             stamped_at=datetime.now(timezone.utc))
    assert stale
    await worker._preview_admission_read()
    await worker._preview_maintenance_task
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 480
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is None
    assert not await registry.prepare(stale, client.execute_command, worker.preview_stats)
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is None
    if state != 'deleted':
        async with rig.maker() as session:
            assert await session.scalar(select(Event.win_probability_sources_rev).where(Event.id == 1)) == 11
    subscriber = client.pubsub()
    await subscriber.subscribe(event_channel(513))
    assert await subscriber.get_message(timeout=30), 'the subscription was never confirmed'
    try:
        ticket = await worker._preview_admission_read()
        event = await fresh_event(rig, 513, ticket)
        ops = registry.propose(513, 'kalshi', value=.8, event=event,
                               row_sources=BASE10, row_rev=10,
                               stamped_at=datetime.now(timezone.utc))
        await registry.execute(ops, client.execute_command, event_channel, worker.preview_stats)
        msg = await subscriber.get_message(ignore_subscribe_messages=True, timeout=30)
        assert msg is not None
        frame = json.loads(msg['data'])
        assert frame['event_id'] == 513 and frame['preview']['kind'] == 'blend'
        assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 481
    finally:
        await subscriber.aclose()


async def test_capacity_scans_are_background_and_once_per_cadence(rig, capacity, monkeypatch):
    worker, registry, client, reads = capacity
    ticket, candidates = await registry.read_ticket(client.execute_command, 'kalshi')
    assert ticket == 0 and candidates == []
    ticket, candidates = await registry.read_ticket(client.execute_command, 'kalshi', include_candidates=True)
    assert len(candidates) == 512
    await worker._preview_admission_read()
    await worker._preview_maintenance_task
    scan = [s for s in reads if 'retirable' in s]
    assert len(scan) == 1
    task = worker._preview_maintenance_task
    hkeys = (await client.info('commandstats'))['cmdstat_hkeys']['calls']
    for _ in range(50):
        assert await worker._preview_admission_read() == 0
    assert worker._preview_maintenance_task is task
    assert (await client.info('commandstats'))['cmdstat_hkeys']['calls'] == hkeys
    assert len([s for s in reads if 'retirable' in s]) == 1
    worker._preview_maintenance_after = 0
    await worker._preview_admission_read()
    await worker._preview_maintenance_task
    assert len([s for s in reads if 'retirable' in s]) == 2
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512


async def test_shutdown_cancels_and_joins_capacity_scan(ordinary_capacity, monkeypatch):
    worker, registry, client, reads = ordinary_capacity
    entered, cleanup, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    async def held():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleanup.set()
            await release.wait()
    monkeypatch.setattr(worker, '_maintain_preview_capacity', held)
    worker._start_preview_maintenance()
    await entered.wait()
    close = asyncio.create_task(worker._close_preview_maintenance())
    await cleanup.wait()
    close.cancel()
    await asyncio.sleep(0)
    assert not close.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await close
    assert worker._preview_maintenance_task.done()
    previous = worker._preview_maintenance_task
    worker._preview_maintenance_after = 0
    worker._start_preview_maintenance()
    assert worker._preview_maintenance_task is previous


async def test_missing_retirement_rejects_obsolete_owner_and_ticket(rig, ordinary_capacity):
    async with rig.engine.begin() as conn:
        await conn.execute(text("DELETE FROM events WHERE id IN (1, 2)"))
    worker, registry, client, reads = ordinary_capacity
    ticket, _ = await registry.read_ticket(client.execute_command, 'kalshi')
    replacement = blend_preview.LedgerRegistry(sources=blend_preview.PREVIEW_SOURCES)
    await replacement.claim(client.execute_command, 'kalshi')
    stats = {}
    await registry.prepare([registry.retire_missing(1, 'kalshi', ticket)],
                           client.execute_command, stats)
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is not None
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'retired')) == 0
    assert stats['fenced'] == 1
    # A separate proven deletion invalidates all preceding absence proofs.
    await replacement.prepare([replacement.retire_missing(2, 'kalshi', ticket)],
                              client.execute_command, stats)
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'retired')) == 1
    await replacement.prepare([replacement.retire_missing(1, 'kalshi', ticket)],
                              client.execute_command, stats)
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is not None
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 511


async def test_repeated_withdrawal_reads_do_not_spawn_capacity_owners(rig, ordinary_capacity, monkeypatch):
    from types import SimpleNamespace
    from app.models.models import FuturesMarket
    from app.tasks import live_blend_refresh, polymarket_ws

    worker, registry, client, reads = ordinary_capacity
    created = []
    class RecordingRefresher(LiveBlendRefresher):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created.append(self)
        def _client(self):
            return client
    monkeypatch.setattr(live_blend_refresh, 'LiveBlendRefresher', RecordingRefresher)
    async with rig.maker() as session:
        session.add(FuturesMarket(id=1, sport_id=1, event_id=513,
                                  source='polymarket', external_id='withdrawn',
                                  name='A vs B', status='open'))
        await session.commit()
    withdrawn = [SimpleNamespace(id=1, market_id=1,
                                last_updated=datetime.now(timezone.utc))]
    before = (await client.info('commandstats')).get('cmdstat_hkeys', {}).get('calls', 0)
    for _ in range(20):
        async with rig.maker() as session:
            assert await polymarket_ws.withdraw_attributed_event_sources(session, withdrawn) == []
    assert len(created) == 20
    assert all(isinstance(ref.preview_events, blend_preview.PreviewEventScope)
               and 513 in ref.preview_events and ref.preview for ref in created)
    assert all(ref._preview_maintenance_task is None for ref in created)
    assert (await client.info('commandstats')).get('cmdstat_hkeys', {}).get('calls', 0) == before
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512


@pytest.mark.parametrize('state', ['live', 'scheduled', 'suspended'])
async def test_idle_residency_reclaims_settled_slots_and_admits_eligible_pages(rig, ordinary_capacity, state):
    worker, registry, client, reads = ordinary_capacity
    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE events SET status=:status, win_probability_sources_rev=11, "
                                "commence_time=NOW()+INTERVAL '2 hours'"),
                           {'status': state})
    for eid in range(1, 513):
        seq = registry.pending_seq(eid, 'kalshi')
        assert seq is not None
        await registry.execute(registry.committed(eid, 'kalshi', seq=seq, sources=BASE10, rev=11),
                               client.execute_command, event_channel, worker.preview_stats)
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512
    ticket, candidates, idle, _ = await registry.capacity_ticket(client.execute_command, 'kalshi')
    assert set(candidates) == idle == set(range(1, 513))
    old_gen = int(await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen'))
    event = await fresh_event(rig, 1, ticket)
    delayed = registry.propose(1, 'polymarket', value=.8, event=event,
                               row_sources=BASE10, row_rev=11)
    subscriber = client.pubsub()
    await subscriber.subscribe(event_channel(1), event_channel(513))
    await subscriber.get_message(timeout=1)
    await subscriber.get_message(timeout=1)
    try:
        await worker._maintain_preview_capacity()
        if state in ('live', 'suspended'):
            # K1 supersedes the old expectation that settled LIVE residency
            # may be discarded. Protected capacity stays safely full.
            assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512
            assert int(await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen')) == old_gen
            ticket, _ = await registry.read_ticket(client.execute_command, 'kalshi')
            event.preview_read_ticket = ticket
            frames = await registry.prepare(registry.propose(1, 'kalshi', value=.8,
                event=event, row_sources=BASE10, row_rev=11), client.execute_command, worker.preview_stats)
            assert frames and frames[0]['preview']['kind'] == 'blend'
            return
        assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 480
        assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is None
        assert not any('UPDATE events' in sql for sql in reads)
        async with rig.maker() as session:
            assert await session.scalar(select(Event.win_probability_sources_rev).where(Event.id == 1)) == 11
        revoke_msg = await subscriber.get_message(ignore_subscribe_messages=True, timeout=1)
        assert revoke_msg is not None
        old_revoke = json.loads(revoke_msg['data'])
        assert old_revoke['preview']['kind'] == 'revoke'
        assert old_revoke['preview']['reason'] == 'idle'
        assert not await registry.prepare(delayed, client.execute_command, worker.preview_stats)
        # Ordinary retirement freed active T1 charges. The upcoming T1
        # reservation remains full, so use newly live canonical rows.
        async with rig.engine.begin() as conn:
            await conn.execute(text("UPDATE events SET status='live' WHERE id IN (1,513)"))
        for eid in (513, 1):
            ticket, _ = await registry.read_ticket(client.execute_command, 'kalshi')
            event = await fresh_event(rig, eid, ticket)
            await worker._publish_previews(registry.propose(
                eid, 'kalshi', value=.8, event=event, row_sources=BASE10, row_rev=11))
            message = await subscriber.get_message(ignore_subscribe_messages=True, timeout=1)
            assert message is not None
            frame = json.loads(message['data'])
            assert frame['event_id'] == eid and frame['preview']['kind'] == 'blend'
            assert frame['preview']['epoch'] > old_gen
            if eid == 1:
                assert frame['preview']['epoch'] > old_revoke['preview']['epoch']
        assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 482
        assert worker.preview_stats['publish_errors'] == 0
    finally:
        await subscriber.aclose()


async def test_idle_candidates_are_filtered_before_batch_limit_and_rechecked(rig, ordinary_capacity, monkeypatch):
    worker, registry, client, reads = ordinary_capacity
    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE events SET status='scheduled', commence_time=NOW()+INTERVAL '2 hours'"))
    # First 480 are active; only the late 32 are idle. None may starve behind the first 32.
    for eid in range(481, 513):
        await registry.execute(registry.committed(eid, 'kalshi', seq=registry.pending_seq(eid, 'kalshi'),
                               sources=BASE10, rev=10), client.execute_command, event_channel, worker.preview_stats)
    prepare = worker._prepare_ledger_previews
    raced = False
    async def racing_prepare(items):
        nonlocal raced
        if not raced and items and items[0].get('ledger_op') == 'retire_idle':
            raced = True
            ticket, _ = await registry.read_ticket(client.execute_command, 'polymarket')
            event = await fresh_event(rig, 481, ticket)
            await registry.execute(registry.propose(481, 'polymarket', value=.8, event=event,
                                   row_sources=BASE10, row_rev=10),
                                   client.execute_command, event_channel, worker.preview_stats)
        return await prepare(items)
    monkeypatch.setattr(worker, '_prepare_ledger_previews', racing_prepare)
    await worker._maintain_preview_capacity()
    assert raced
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 481
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:481:m:polymarket') is not None
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:512:gen') is None
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:m:kalshi') is not None
    assert worker.preview_stats['publish_errors'] == 0


async def test_adversarial_k1_live_residents_survive_and_farthest_scheduled_go_first(rig, ordinary_capacity):
    worker, registry, client, reads = ordinary_capacity
    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE events SET status='scheduled', commence_time=NOW()+INTERVAL '2 hours'"))
        await conn.execute(text("UPDATE events SET status='live', commence_time=NOW()-INTERVAL '1 hour' WHERE id<=20"))
        await conn.execute(text("UPDATE events SET status='suspended', commence_time=NOW()-INTERVAL '2 hours' WHERE id BETWEEN 21 AND 40"))
        await conn.execute(text("UPDATE events SET commence_time=NOW()+id*INTERVAL '1 day' WHERE id>=481"))
    for eid in range(1, 513):
        await registry.execute(registry.committed(eid, 'kalshi', seq=registry.pending_seq(eid, 'kalshi'),
                               sources=BASE10, rev=10), client.execute_command, event_channel, worker.preview_stats)
    await worker._maintain_preview_capacity()
    assert all([await client.hget(blend_preview.LEDGER_KEY, f'e:{eid}:gen') is not None
                for eid in range(1, 41)]), 'K1: known-live or in-play suspended resident was reclaimed'
    assert all([await client.hget(blend_preview.LEDGER_KEY, f'e:{eid}:gen') is None
                for eid in range(481, 513)]), 'K1: farthest scheduled slots were not preferred'
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:480:gen') is not None
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 480


@pytest.mark.parametrize('dead', ['old_owner', 'expired'])
async def test_adversarial_k2_dead_metadata_is_reclaimed_by_actual_caller(rig, ordinary_capacity, monkeypatch, dead):
    worker, registry, client, reads = ordinary_capacity
    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE events SET status='scheduled', commence_time=NOW()+INTERVAL '8 days'"))
    if dead == 'old_owner':
        replacement = blend_preview.LedgerRegistry(sources=blend_preview.PREVIEW_SOURCES)
        await replacement.claim(client.execute_command, 'kalshi')
        monkeypatch.setattr(blend_preview, 'registry', lambda: replacement)
    else:
        # Execute the production Redis-clock check at an exact expired deadline.
        # Only time is virtual; metadata is produced by the actual fixture proposals.
        # One ms past the registry's own uncommitted bound (180 s since the
        # settings freeze, blend_preview.DEFAULT_MAX_UNCOMMITTED_S; it was 60 s).
        past_deadline_ms = int(registry.max_uncommitted_s * 1000) + 1
        script = blend_preview.LEDGER_SCRIPT
        monkeypatch.setattr(blend_preview, 'LEDGER_SCRIPT', script.replace(
            'local now = now_ms()', f'local now = now_ms() + {past_deadline_ms}'))
    await worker._maintain_preview_capacity()
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 480, 'K2: dead metadata still blocks idle reclamation'
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is None
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:m:kalshi') is None

    if dead == 'expired':
        ticket, _ = await registry.read_ticket(client.execute_command, 'kalshi')
        event = await fresh_event(rig, 1, ticket)
        assert registry._events[1].expired['kalshi'] == .7
        assert registry.propose(1, 'kalshi', value=.7, event=event, row_sources=BASE10, row_rev=10) == []
        assert await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is None


@pytest.mark.parametrize('race', ['before_lock', 'before_lock_suspended', 'before_lock_started',
                                  'before_lock_null', 'locked_row', 'during_mutation'])
async def test_idle_status_proof_is_locked_and_busy_rows_are_skipped(rig, ordinary_capacity, monkeypatch, race):
    from sqlalchemy.exc import DBAPIError
    worker, registry, client, reads = ordinary_capacity
    async with rig.engine.begin() as conn:
        if race == 'before_lock_null':
            # The model is NOT NULL; test the defensive guard under an
            # explicitly relaxed disposable schema, never production.
            await conn.execute(text("ALTER TABLE events ALTER COLUMN commence_time DROP NOT NULL"))
        await conn.execute(text("UPDATE events SET status='scheduled', commence_time=NOW()+INTERVAL '8 days' WHERE id=481"))
    await registry.execute(registry.committed(481, 'kalshi', seq=registry.pending_seq(481, 'kalshi'),
                           sources=BASE10, rev=10), client.execute_command, event_channel, worker.preview_stats)
    entered = False
    if race.startswith('before_lock'):
        retire = worker._retire_idle_preview_events
        async def flip_then_retire(eids, ticket, deadline_ms, when):
            nonlocal entered
            entered = True
            async with rig.engine.begin() as conn:
                changes = {
                    'before_lock': "status='live'",
                    'before_lock_suspended': "status='suspended'",
                    'before_lock_started': "commence_time=NOW()-INTERVAL '1 minute'",
                    'before_lock_null': "commence_time=NULL",
                }
                await conn.execute(text("UPDATE events SET " + changes[race] + " WHERE id=481"))
            await retire(eids, ticket, deadline_ms, when)
        monkeypatch.setattr(worker, '_retire_idle_preview_events', flip_then_retire)
    elif race == 'during_mutation':
        prepare = worker._prepare_ledger_previews
        async def prove_status_update_is_locked(items):
            nonlocal entered
            if not items or items[0].get('ledger_op') != 'retire_idle':
                return await prepare(items)
            entered = True
            with pytest.raises(DBAPIError) as exc:
                async with rig.engine.begin() as conn:
                    await conn.execute(text("SET LOCAL lock_timeout='20ms'"))
                    await conn.execute(text("UPDATE events SET status='live' WHERE id=481"))
            assert 'lock timeout' in str(exc.value)
            return await prepare(items)
        monkeypatch.setattr(worker, '_prepare_ledger_previews', prove_status_update_is_locked)
    if race == 'locked_row':
        async with rig.engine.begin() as conn:
            await conn.execute(text("UPDATE events SET status='scheduled' WHERE id=481"))
            await worker._maintain_preview_capacity()
    else:
        await worker._maintain_preview_capacity()
        assert entered
    if race == 'during_mutation':
        assert await client.hget(blend_preview.LEDGER_KEY, 'e:481:gen') is None
        # The row lock is released before publishing and does not outlive maintenance.
        async with rig.engine.begin() as conn:
            await conn.execute(text("UPDATE events SET status='live' WHERE id=481"))
    else:
        assert await client.hget(blend_preview.LEDGER_KEY, 'e:481:gen') is not None
        assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512
        assert int(await client.hget(blend_preview.LEDGER_KEY, 'retired')) == 0
    assert worker.preview_stats['publish_errors'] == 0


async def test_idle_cancel_before_eval_releases_status_lock_without_reclaim(rig, ordinary_capacity, monkeypatch):
    worker, registry, client, reads = ordinary_capacity
    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE events SET status='scheduled', commence_time=NOW()+INTERVAL '8 days' WHERE id=481"))
    await registry.execute(registry.committed(481, 'kalshi', seq=registry.pending_seq(481, 'kalshi'),
                           sources=BASE10, rev=10), client.execute_command, event_channel, worker.preview_stats)
    entered = asyncio.Event()
    async def pause_before_eval(items):
        entered.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(worker, '_prepare_ledger_previews', pause_before_eval)
    task = asyncio.create_task(worker._maintain_preview_capacity())
    try:
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert await client.hget(blend_preview.LEDGER_KEY, 'e:481:gen') is not None
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'retired')) == 0
    async with rig.engine.begin() as conn:
        await conn.execute(text("SET LOCAL lock_timeout='20ms'"))
        await conn.execute(text("UPDATE events SET status='live' WHERE id=481"))


@pytest.mark.parametrize('state', ['live', 'suspended', 'scheduled', 'unknown_start', 'boundary', 'future'])
async def test_existing_inplay_resident_keeps_preview_against_newcomer_without_pregame_escape(rig, ordinary_capacity, state):
    worker, registry, client, reads = ordinary_capacity
    async with rig.engine.begin() as conn:
        if state == 'unknown_start':
            # Explicit malformed-state control in this disposable schema.
            await conn.execute(text("ALTER TABLE events ALTER COLUMN commence_time DROP NOT NULL"))
        start = {'unknown_start': 'NULL', 'boundary': 'NOW()',
                 'future': "NOW()+INTERVAL '8 days'"}.get(state, "NOW()-INTERVAL '2 hours'")
        await conn.execute(text("UPDATE events SET status=:status, commence_time=" + start + " WHERE id=1"),
                           {'status': state if state in ('live', 'suspended') else 'scheduled'})
    await registry.execute(registry.committed(1, 'kalshi', seq=registry.pending_seq(1, 'kalshi'),
                           sources=BASE10, rev=10), client.execute_command, event_channel, worker.preview_stats)
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512
    await worker._maintain_preview_capacity()
    resident_survives = await client.hget(blend_preview.LEDGER_KEY, 'e:1:gen') is not None
    ticket, _ = await registry.read_ticket(client.execute_command, 'kalshi')
    event = await fresh_event(rig, 513, ticket)
    newcomer = await registry.prepare(registry.propose(513, 'kalshi', value=.8, event=event,
                               row_sources=BASE10, row_rev=10), client.execute_command, worker.preview_stats)
    ticket, _ = await registry.read_ticket(client.execute_command, 'kalshi')
    event = await fresh_event(rig, 1, ticket)
    existing = await registry.prepare(registry.propose(1, 'kalshi', value=.9, event=event,
                               row_sources=BASE10, row_rev=10), client.execute_command, worker.preview_stats)
    if state == 'future':
        assert not resident_survives
        assert any(f['event_id'] == 513 and f['preview']['kind'] == 'blend' for f in newcomer)
        return
    assert resident_survives, 'CERT4288: the only idle in-play resident lost residency'
    assert not any(f['event_id'] == 513 and f['preview']['kind'] == 'blend' for f in newcomer)
    if state == 'unknown_start':
        # Ordinary K1 preserves residency, but no known start means outside
        # reservation admission after the committed chain drained.
        assert not existing
    else:
        assert any(f['event_id'] == 1 and f['preview']['kind'] == 'blend' for f in existing)
    assert int(await client.hget(blend_preview.LEDGER_KEY, 'nevents')) == 512
