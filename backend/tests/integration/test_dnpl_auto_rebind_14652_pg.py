"""Real PG + Unix-socket Redis integration controls for DNPL Step 8 auto-rebind."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
import runpy
from types import SimpleNamespace
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
from redis.asyncio import Redis
import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services import dnpl_activation as activation
from app.services.dnpl_authority import (
    AuthorityStore,
    AuthorityWriteUncertain,
    preparing_candidate,
)
from app.services.dnpl_auto_rebind import (
    maybe_auto_rebind_on_startup,
    read_auto_rebind_health,
)
from app.utils.dnpl_redis_authority import (
    GUARDED_LEDGER_SCRIPT,
    guard_token,
    namespace_keys,
    validate_namespace,
)
from app.utils.preview_reservations import ReservationPolicy
from tests.integration.test_dnpl_authority_10090_pg import DB_URL
from tests.test_blend_preview_ledger_tsp1_10090 import redis_kwargs  # noqa: F401

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL, reason="requires disposable SEARCH_TEST_DATABASE_URL"
    ),
]


_REBIND_EVENTS_TABLE = sa.table(
    "dnpl_auto_rebind_events",
    sa.column("bound_at"),
    sa.column("old_incarnation"),
    sa.column("new_incarnation"),
    sa.column("redis_run_id"),
    sa.column("redis_master_replid"),
    sa.column("outcome"),
)


@pytest.fixture
async def dnpl_rig(redis_kwargs):  # noqa: F811
    schema = "dnpl_auto_rebind_" + uuid4().hex
    admin = create_async_engine(DB_URL)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_async_engine(
        DB_URL, connect_args={"server_settings": {"search_path": schema}}
    )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    versions = Path(__file__).parents[2] / "alembic/versions"
    m1 = runpy.run_path(str(versions / "dnpl_authority_10090.py"))
    m2 = runpy.run_path(str(versions / "dnpl_retirement_10090.py"))

    def upgrade(conn):
        with Operations.context(MigrationContext.configure(conn)):
            m1["upgrade"]()
            m2["upgrade"]()
        conn.execute(text("""
                CREATE TABLE dnpl_auto_rebind_events (
                    id BIGSERIAL PRIMARY KEY,
                    bound_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    old_incarnation BIGINT NOT NULL,
                    new_incarnation BIGINT NOT NULL,
                    redis_run_id VARCHAR(40) NOT NULL,
                    redis_master_replid VARCHAR(40) NOT NULL,
                    outcome VARCHAR(32) NOT NULL
                )
                """))
        conn.execute(
            text(
                "CREATE INDEX ix_dnpl_auto_rebind_events_bound_at "
                "ON dnpl_auto_rebind_events (bound_at)"
            )
        )

    client = Redis(**redis_kwargs, decode_responses=True)
    policy_fp = ReservationPolicy().fingerprint

    try:
        async with engine.begin() as conn:
            await conn.run_sync(upgrade)
        async with maker() as warm:
            await warm.execute(text("SELECT 1"))

        store = AuthorityStore(maker)
        store.budget_s = 2.0

        info = await client.info("all")
        live_run_id = info["run_id"]
        live_replid = info["master_replid"]

        async def seed_ready(
            *,
            run_id: str | None = None,
            replid: str | None = None,
            fp: str | None = None,
            activate_on_redis: bool = False,
        ):
            cur = await store.read()
            target_run = run_id or live_run_id
            target_repl = replid or live_replid
            cand = preparing_candidate(
                cur,
                namespace=uuid4(),
                operation_id=uuid4(),
                redis_run_id=target_run,
                redis_master_replid=target_repl,
                policy_fingerprint=fp or policy_fp,
            )
            prep = await store.prepare(cur, cand)
            if activate_on_redis:
                ctrl = activation.ActivationController(
                    store, client, command_budget_s=2.0
                )
                await ctrl.arm(prep)
                await ctrl.initialize(prep)
                return await ctrl.ready(prep)
            await store.take_activation_step(prep, 1)
            await store.take_activation_step(prep, 2)
            return await store.ready(prep)

        yield SimpleNamespace(
            schema=schema,
            engine=engine,
            maker=maker,
            store=store,
            client=client,
            redis_kwargs=redis_kwargs,
            policy_fp=policy_fp,
            live_primary=(live_run_id, live_replid),
            seed_ready=seed_ready,
        )
    finally:
        await client.aclose()
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


async def test_startup_noop_when_primary_unchanged(dnpl_rig):
    auth = await dnpl_rig.seed_ready(activate_on_redis=True)
    res = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    assert res.status == "noop"
    assert res.reason == "already_bound"
    assert res.changed is False
    assert await dnpl_rig.store.read() == auth


async def test_primary_change_auto_rebind_end_to_end_reader_view_and_health(dnpl_rig):
    old_run = "1" * 40
    old_repl = "2" * 40
    old_auth = await dnpl_rig.seed_ready(run_id=old_run, replid=old_repl)

    res = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert res.status == "bound"
    assert res.changed is True
    assert res.old_incarnation == old_auth.incarnation
    assert res.new_incarnation == old_auth.incarnation + 1
    assert res.elapsed_s > 0.0
    assert res.authority is not None and res.authority.state == "ready"
    assert (
        res.authority.redis_run_id,
        res.authority.redis_master_replid,
    ) == dnpl_rig.live_primary
    assert await validate_namespace(dnpl_rig.client, res.authority) is True
    assert await dnpl_rig.store.read_retirement() is None

    last_at, count_24h = await read_auto_rebind_health(dnpl_rig.maker)
    assert last_at is not None
    assert count_24h == 1


async def test_dual_simultaneous_startup_allocates_once(dnpl_rig):
    await dnpl_rig.seed_ready(run_id="3" * 40, replid="4" * 40)

    r1, r2 = await asyncio.gather(
        maybe_auto_rebind_on_startup(
            store=dnpl_rig.store,
            redis=dnpl_rig.client,
            policy_fingerprint=dnpl_rig.policy_fp,
            command_budget_s=2.0,
        ),
        maybe_auto_rebind_on_startup(
            store=dnpl_rig.store,
            redis=dnpl_rig.client,
            policy_fingerprint=dnpl_rig.policy_fp,
            command_budget_s=2.0,
        ),
    )
    statuses = sorted([r1.status, r2.status])
    assert statuses == ["bound", "noop"]
    current = await dnpl_rig.store.read()
    assert current.incarnation == 2
    assert current.state == "ready"
    _, count_24h = await read_auto_rebind_health(dnpl_rig.maker)
    assert count_24h == 1


async def test_back_to_back_primary_change_clears_unretired_predecessor(dnpl_rig):
    p1 = await dnpl_rig.seed_ready(run_id="1" * 40, replid="1" * 40)
    # Prepare + ready inc 2 on P2 WITHOUT retiring P1 yet.
    p2_cand = preparing_candidate(
        p1,
        namespace=uuid4(),
        operation_id=uuid4(),
        redis_run_id="2" * 40,
        redis_master_replid="2" * 40,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    p2_prep = await dnpl_rig.store.prepare(p1, p2_cand)
    await dnpl_rig.store.take_activation_step(p2_prep, 1)
    await dnpl_rig.store.take_activation_step(p2_prep, 2)
    p2 = await dnpl_rig.store.ready(p2_prep)
    assert await dnpl_rig.store.read_retirement() == p1

    res = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert res.status == "bound"
    assert res.old_incarnation == p2.incarnation
    assert res.new_incarnation == p2.incarnation + 1
    assert await dnpl_rig.store.read_retirement() is None
    assert await validate_namespace(dnpl_rig.client, res.authority) is True


async def test_old_identity_writer_fenced_across_all_transitions_and_reader_committed_only(
    dnpl_rig,
):
    old_auth = await dnpl_rig.seed_ready(run_id="a" * 40, replid="b" * 40)
    new_cand = preparing_candidate(
        old_auth,
        namespace=uuid4(),
        operation_id=uuid4(),
        redis_run_id=dnpl_rig.live_primary[0],
        redis_master_replid=dnpl_rig.live_primary[1],
        policy_fingerprint=dnpl_rig.policy_fp,
    )

    async def probe_old_writer(target_auth):
        # Attempt a claim on the target slot using old writer identity or stale guard.
        return await activation.eval_once(
            dnpl_rig.client,
            GUARDED_LEDGER_SCRIPT,
            namespace_keys(target_auth),
            (
                guard_token(old_auth),
                old_auth.redis_run_id,
                old_auth.redis_master_replid,
                "kalshi",
                "1",
                old_auth.policy_fingerprint,
                "claim",
                "kalshi",
            ),
            budget_s=2.0,
        )

    # Phase 1: prepare (reader must refuse non-ready; old writer fenced)
    prepared = await dnpl_rig.store.prepare(old_auth, new_cand)
    with pytest.raises(ValueError):
        prepared.wire_identity()
    assert await validate_namespace(dnpl_rig.client, prepared) is False
    assert (await probe_old_writer(prepared))[0] in (
        "identity_changed",
        b"identity_changed",
    )

    # Phase 2: arm
    ctrl = activation.ActivationController(
        dnpl_rig.store, dnpl_rig.client, command_budget_s=2.0
    )
    await ctrl.arm(prepared)
    assert (await probe_old_writer(prepared))[0] in (
        "identity_changed",
        b"identity_changed",
    )

    # Phase 3: initialize (reader STILL cannot validate until PG ready!)
    await ctrl.initialize(prepared)
    assert (await dnpl_rig.store.read()).state == "preparing"
    assert await validate_namespace(dnpl_rig.client, prepared) is False
    assert (await probe_old_writer(prepared))[0] in (
        "identity_changed",
        b"identity_changed",
    )

    # Phase 4: ready (now valid namespace & old writer still fenced against new slot too!)
    ready_auth = await ctrl.ready(prepared)
    assert await validate_namespace(dnpl_rig.client, ready_auth) is True
    assert (await probe_old_writer(ready_auth))[0] in (
        "identity_changed",
        b"identity_changed",
    )

    # Even if an old writer presents the LIVE Redis primary IDs, old guard token fails.
    forged = await activation.eval_once(
        dnpl_rig.client,
        GUARDED_LEDGER_SCRIPT,
        namespace_keys(ready_auth),
        (
            guard_token(old_auth),
            dnpl_rig.live_primary[0],
            dnpl_rig.live_primary[1],
            "kalshi",
            "1",
            old_auth.policy_fingerprint,
            "claim",
            "kalshi",
        ),
        budget_s=2.0,
    )
    assert forged[0] in ("guard_refused", b"guard_refused")

    # Phase 5: retire
    await ctrl.retire(ready_auth)
    assert (await probe_old_writer(ready_auth))[0] in (
        "identity_changed",
        b"identity_changed",
    )


@pytest.mark.parametrize("lost_at", ["arm", "initialize", "ready"])
async def test_lost_reply_resolves_via_readback_without_replay_or_new_incarnation(
    dnpl_rig, monkeypatch, lost_at
):
    old_auth = await dnpl_rig.seed_ready(run_id="5" * 40, replid="6" * 40)

    real_eval = activation.eval_once
    real_ready = dnpl_rig.store.ready
    send_counts = {"arm": 0, "initialize": 0, "ready": 0}

    async def dropping_eval(client, script, keys, args, *, budget_s=None):
        if lost_at == "arm" and script == activation.ARM_SCRIPT:
            send_counts["arm"] += 1
            await real_eval(client, script, keys, args, budget_s=budget_s)
            raise asyncio.TimeoutError("simulated lost arm ack")
        if lost_at == "initialize" and script == activation.INITIALIZE_ONCE_SCRIPT:
            send_counts["initialize"] += 1
            await real_eval(client, script, keys, args, budget_s=budget_s)
            raise asyncio.TimeoutError("simulated lost initialize ack")
        return await real_eval(client, script, keys, args, budget_s=budget_s)

    async def dropping_ready(expected):
        if lost_at == "ready":
            send_counts["ready"] += 1
            await real_ready(expected)
            raise AuthorityWriteUncertain("simulated lost ready commit ack")
        return await real_ready(expected)

    monkeypatch.setattr(activation, "eval_once", dropping_eval)
    monkeypatch.setattr(dnpl_rig.store, "ready", dropping_ready)

    res = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert res.status == "bound"
    assert res.new_incarnation == old_auth.incarnation + 1
    assert send_counts[lost_at] == 1  # ZERO replay of the committed send
    assert (await dnpl_rig.store.read()).incarnation == old_auth.incarnation + 1


async def test_lost_unsent_initialize_stays_stopped_without_replay(
    dnpl_rig, monkeypatch
):
    old_auth = await dnpl_rig.seed_ready(run_id="7" * 40, replid="8" * 40)
    calls = {"init": 0}

    async def failing_eval(client, script, keys, args, *, budget_s=None):
        if script == activation.INITIALIZE_ONCE_SCRIPT:
            calls["init"] += 1
            raise asyncio.TimeoutError("dropped before redis execution")
        return await real_eval(client, script, keys, args, budget_s=budget_s)

    real_eval = activation.eval_once
    monkeypatch.setattr(activation, "eval_once", failing_eval)

    res = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert res.status == "uncertain"
    assert res.reason == "uncertain:initialize"
    assert calls["init"] == 1
    # Next startup sees step==2 consumed on PG, verifies Redis not_initialized, and STILL refuses!
    res2 = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert res2.status == "refused"
    assert (await dnpl_rig.store.read()).incarnation == old_auth.incarnation + 1
    assert (await dnpl_rig.store.read()).state == "preparing"


async def test_stay_stopped_refusals_and_flap_limits(dnpl_rig):
    # 1. Seed / disabled incarnation 0 stays stopped cleanly.
    seed = await dnpl_rig.store.read()
    r_seed = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    assert (r_seed.status, r_seed.reason) == ("refused", "disabled_or_seed")
    assert await dnpl_rig.store.read() == seed

    # 2. Explicitly disabled allocated row stays stopped cleanly.
    ready_old = await dnpl_rig.seed_ready(run_id="1" * 40, replid="2" * 40)
    disabled = await dnpl_rig.store.disable(ready_old)
    r_dis = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    assert (r_dis.status, r_dis.reason) == ("refused", "disabled_or_seed")
    assert await dnpl_rig.store.read() == disabled

    # 3. Missing row stays stopped cleanly.
    async with dnpl_rig.maker() as session:
        async with session.begin():
            await session.execute(text("DELETE FROM dnpl_authority"))
    r_lost = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    assert (r_lost.status, r_lost.reason) == ("refused", "authority_lost")


async def test_policy_mismatch_rewind_corrupt_admission_and_flap_ceilings(dnpl_rig):
    # Setup ready on P1
    p1 = await dnpl_rig.seed_ready(run_id="9" * 40, replid="8" * 40)

    # 1. Policy mismatch stays stopped cleanly.
    r_pol = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint="v1-mismatched:1,1,1,1,1,1",
    )
    assert (r_pol.status, r_pol.reason) == ("refused", "policy_mismatch")
    assert (await dnpl_rig.store.read()).incarnation == p1.incarnation

    # 2. Same-identity rewind (unretired predecessor has live primary identity) refuses cleanly.
    p2_cand = preparing_candidate(
        p1,
        namespace=uuid4(),
        operation_id=uuid4(),
        redis_run_id=dnpl_rig.live_primary[0],
        redis_master_replid=dnpl_rig.live_primary[1],
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    # Wait: put live_primary into retirement while current is another identity -> rewind!
    p_live = await dnpl_rig.store.prepare(p1, p2_cand)
    await dnpl_rig.store.take_activation_step(p_live, 1)
    await dnpl_rig.store.take_activation_step(p_live, 2)
    p_live = await dnpl_rig.store.ready(p_live)
    await dnpl_rig.store.complete_retirement(p_live, p1)
    p3 = await dnpl_rig.store.prepare(
        p_live,
        replace(
            preparing_candidate(
                p_live,
                namespace=uuid4(),
                operation_id=uuid4(),
                redis_run_id="c" * 40,
                redis_master_replid="d" * 40,
                policy_fingerprint=dnpl_rig.policy_fp,
            )
        ),
    )
    await dnpl_rig.store.take_activation_step(p3, 1)
    await dnpl_rig.store.take_activation_step(p3, 2)
    await dnpl_rig.store.ready(p3)
    # Now current is c*40/d*40 and retirement is live_primary -> rewind refuses!
    r_rewind = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert r_rewind.status == "refused"
    assert (
        "identity_not_replaced" in r_rewind.reason
        or "retire_before_prepare" in r_rewind.reason
    )
    assert (await dnpl_rig.store.read()).incarnation == 3

    # Clear retirement and corrupt ADMISSION_KEY -> refuses cleanly at arm.
    async with dnpl_rig.maker() as session:
        async with session.begin():
            await session.execute(text("DELETE FROM dnpl_namespace_retirement"))
    await dnpl_rig.client.set(activation.ADMISSION_KEY, "corrupt-string")
    r_corrupt = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert r_corrupt.status == "refused"
    assert "admission_corrupt" in r_corrupt.reason

    # 3. Flap limits: 300s cooldown, 2/60m, 4/24h.
    await dnpl_rig.client.flushdb()
    async with dnpl_rig.maker() as session:
        async with session.begin():
            await session.execute(
                text(
                    "UPDATE dnpl_authority SET incarnation = 3, state = 'ready', "
                    "redis_run_id = :r, redis_master_replid = :m, activation_step = 2"
                ),
                {"r": "e" * 40, "m": "f" * 40},
            )
            await session.execute(
                sa.insert(_REBIND_EVENTS_TABLE).values(
                    bound_at=sa.func.clock_timestamp() - sa.text("INTERVAL '60 seconds'"),
                    old_incarnation=2,
                    new_incarnation=3,
                    redis_run_id="e" * 40,
                    redis_master_replid="f" * 40,
                    outcome="ready",
                )
            )
    r_cd = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    assert (r_cd.status, r_cd.reason) == ("refused", "flap_cooldown_300s")

    async with dnpl_rig.maker() as session:
        async with session.begin():
            await session.execute(sa.delete(_REBIND_EVENTS_TABLE))
            await session.execute(
                sa.insert(_REBIND_EVENTS_TABLE).values(
                    [
                        {
                            "bound_at": sa.func.clock_timestamp() - sa.text("INTERVAL '40 minutes'"),
                            "old_incarnation": 1,
                            "new_incarnation": 2,
                            "redis_run_id": "e" * 40,
                            "redis_master_replid": "f" * 40,
                            "outcome": "ready",
                        },
                        {
                            "bound_at": sa.func.clock_timestamp() - sa.text("INTERVAL '20 minutes'"),
                            "old_incarnation": 2,
                            "new_incarnation": 3,
                            "redis_run_id": "e" * 40,
                            "redis_master_replid": "f" * 40,
                            "outcome": "ready",
                        },
                    ]
                )
            )
    r_hr = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    assert (r_hr.status, r_hr.reason) == ("refused", "flap_hourly_limit")

    async with dnpl_rig.maker() as session:
        async with session.begin():
            await session.execute(sa.delete(_REBIND_EVENTS_TABLE))
            await session.execute(
                sa.insert(_REBIND_EVENTS_TABLE).values(
                    [
                        {
                            "bound_at": sa.func.clock_timestamp() - sa.text(f"INTERVAL '{hours} hours'"),
                            "old_incarnation": idx + 1,
                            "new_incarnation": idx + 2,
                            "redis_run_id": "e" * 40,
                            "redis_master_replid": "f" * 40,
                            "outcome": "ready",
                        }
                        for idx, hours in enumerate((10, 8, 6, 4))
                    ]
                )
            )
    r_day = await maybe_auto_rebind_on_startup(
        store=dnpl_rig.store,
        redis=dnpl_rig.client,
        policy_fingerprint=dnpl_rig.policy_fp,
    )
    assert (r_day.status, r_day.reason) == ("refused", "flap_daily_limit")


async def test_owned_clients_startup_rebind_binds_without_pool_starvation(
    dnpl_rig, monkeypatch
):
    """Real worker path (`database_url` + `redis_url`, no injected store/redis)."""
    from app.services import dnpl_auto_rebind as rebind_mod

    old_auth = await dnpl_rig.seed_ready(run_id="1" * 40, replid="2" * 40)

    if "unix_socket_path" in dnpl_rig.redis_kwargs:
        redis_url = f"unix://{dnpl_rig.redis_kwargs['unix_socket_path']}"
    else:
        redis_url = (
            f"redis://{dnpl_rig.redis_kwargs['host']}:"
            f"{dnpl_rig.redis_kwargs['port']}/{dnpl_rig.redis_kwargs['db']}"
        )

    real_create_engine = rebind_mod.create_async_engine
    seen_pool_sizes: list[int | None] = []

    def _create_engine_with_schema(url, **kwargs):
        seen_pool_sizes.append(kwargs.get("pool_size"))
        connect_args = dict(kwargs.get("connect_args") or {})
        server_settings = dict(connect_args.get("server_settings") or {})
        server_settings["search_path"] = dnpl_rig.schema
        connect_args["server_settings"] = server_settings
        kwargs["connect_args"] = connect_args
        return real_create_engine(url, **kwargs)

    monkeypatch.setattr(rebind_mod, "create_async_engine", _create_engine_with_schema)

    res = await maybe_auto_rebind_on_startup(
        database_url=DB_URL,
        redis_url=redis_url,
        policy_fingerprint=dnpl_rig.policy_fp,
        command_budget_s=2.0,
    )
    assert seen_pool_sizes == [2]
    assert res.status == "bound"
    assert res.changed is True
    assert res.old_incarnation == old_auth.incarnation
    assert res.new_incarnation == old_auth.incarnation + 1
    assert res.authority is not None and res.authority.state == "ready"
    assert (
        res.authority.redis_run_id,
        res.authority.redis_master_replid,
    ) == dnpl_rig.live_primary
