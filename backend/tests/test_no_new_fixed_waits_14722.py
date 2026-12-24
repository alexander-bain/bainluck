"""#14722: no new test may sleep a fixed time and then look at the result.

``await asyncio.sleep(0.08)`` followed by an ``assert`` says "80 ms are always
enough". On a busy runner they are not, and a red master then means nothing: of
32 red runs in one week, 12 passed when they were simply run again. A test waits
for its own signal instead: the frame arrived, the task ended, the read began.

The files below did this before the guard was written. Their numbers are
ceilings and only go down; take them as the files are next touched. A file that
is not listed may not start.

Counted: ``asyncio.sleep`` or ``time.sleep`` of a fixed number above zero, as a
step of its own, with an ``assert`` later in the same block. Not counted: a sleep
inside a loop (that is polling for a signal), ``sleep(0)`` (that only gives way),
and a pause with nothing asserted after it.

This is a sibling of the dated-fixture guard (``test_clock_anchor_guard.py``),
not a part of it: that one runs an anchor against a moving clock, this one only
reads the shape of a test, and joining them would have been the larger change.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
SLEEPS = {"asyncio.sleep", "time.sleep", "anyio.sleep", "sleep"}
LOOPS = (ast.While, ast.For, ast.AsyncFor)


def _fixed_sleep(step: ast.stmt) -> bool:
    call = step.value if isinstance(step, ast.Expr) else None
    if isinstance(call, ast.Await):
        call = call.value
    if not (isinstance(call, ast.Call) and call.args):
        return False
    seconds = call.args[0]
    return (
        ast.unparse(call.func) in SLEEPS
        and isinstance(seconds, ast.Constant)
        and isinstance(seconds.value, (int, float))
        and seconds.value > 0
    )


def fixed_waits(source: str) -> list[int]:
    """Lines that sleep a fixed time and assert afterwards in the same block."""
    if "sleep(" not in source:  # nine files in ten, and parsing them all takes 30 s
        return []
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, LOOPS):
            blocks = [node.orelse]
        else:
            blocks = [getattr(node, f, None) for f in ("body", "orelse", "finalbody")]
        for block in blocks:
            if not isinstance(block, list):
                continue
            for at, step in enumerate(block):
                if _fixed_sleep(step) and any(
                    isinstance(later, ast.Assert) for later in block[at + 1 :]
                ):
                    lines.append(step.lineno)
    return sorted(lines)


CEILINGS: dict[str, int] = {
    "integration/test_activitykit_credential_expiry_pg.py": 1,
    "integration/test_activitykit_worker_pg.py": 2,
    "integration/test_container_assembly_real_postgres.py": 2,
    "integration/test_fold_revision_9051_pg.py": 1,
    "integration/test_futures_price_refresh_writes_pg.py": 1,
    "integration/test_kalshi_live_beside_inflight_nonlive_10090_pg.py": 1,
    "integration/test_kalshi_price_lock_budget_pg_10661.py": 2,  # one is in #16476
    "integration/test_kalshi_price_pipeline_10693_pg.py": 1,
    "integration/test_kalshi_skip_locked_row_10090_pg.py": 1,
    "integration/test_next_quote_history_owner_10090_pg.py": 1,
    "integration/test_nonvenue_live_push_pg_8761.py": 1,
    "integration/test_observation_read_deadline_keeps_connection_10090_pg.py": 2,
    "integration/test_pm_bulk_price_write_10664_pg.py": 1,
    "integration/test_pm_held_price_row_stamps_received_quote_11138_pg.py": 1,
    "integration/test_pm_withdrawal_debt_10090_pg.py": 1,
    "integration/test_pm_withdrawal_peer_publication_and_startup_10090_pg.py": 5,
    "integration/test_pm_withdrawal_recovery_regression_10090_pg.py": 13,
    "integration/test_probability_publication_pg_4971.py": 1,
    "integration/test_provider_event_collections_5343_pg.py": 2,
    "integration/test_repair_6974_fold_nba_apply_restore_pg.py": 1,
    "integration/test_repair_7640_rank_roundtrip_real_postgres.py": 1,
    "integration/test_stamp_fused_intent_10090_pg.py": 1,
    "integration/test_ws_consumer_preping_10090_pg.py": 2,
    "test_calibration_paired_publication_6176.py": 2,
    "test_clock_bridge_10090.py": 1,
    "test_confirmed_at_10090.py": 8,
    "test_container_machinery_prewarm_and_pin_12288.py": 1,
    "test_dnpl_alert_monitor_14652.py": 1,  # in #16280, open when this was written
    "test_event_history_cache_load_speed.py": 1,
    "test_events_faceted_speed_14074.py": 1,  # in #15769, open when this was written
    "test_event_history_speed_14074.py": 4,
    "test_event_publications_speed_14074.py": 1,
    "test_event_stream_initial_subscribe_replay_10090.py": 2,
    "test_event_stream_lost_cancel_10090.py": 2,
    "test_fable_write_under_queued_10090.py": 2,
    "test_golf_base_cache.py": 4,
    "test_golf_blended_timeline_13426.py": 1,
    "test_kalshi_archive_first_import_rail_683.py": 1,
    "test_kalshi_changed_scope_continuity_10090.py": 3,
    "test_kalshi_observation_beside_price_10090.py": 3,
    "test_kalshi_quote_priority_10090.py": 1,
    "test_kalshi_quote_priority_start_10090.py": 2,
    "test_kalshi_quote_priority_wake_10090.py": 6,
    "test_kalshi_refresh_wait_independent_10090.py": 1,
    "test_lane_launchers.py": 1,
    "test_loop_cpu_sampler_10090.py": 1,
    "test_market_preview_10090.py": 5,
    "test_next_quote_owns_no_chart_wait_10090.py": 1,
    "test_plan847_binding.py": 1,
    "test_pm_bridged_side_first_10090.py": 1,
    "test_pm_bridged_writer_10090.py": 3,
    "test_pm_catalog_fence_stamp_settle_10090.py": 4,
    "test_pm_catalog_handover_phases_10090.py": 3,
    "test_pm_cross_batch_fresh_admission_10090.py": 1,
    "test_pm_live_bridged_side_priority_10090.py": 2,
    "test_pm_observation_beside_price_10090.py": 1,
    "test_pm_open_receiver_process_10090.py": 3,
    "test_pm_standalone_flush_off_game_path_10090.py": 4,
    "test_polymarket_ws_initial_dump_max_size_837.py": 1,
    "test_priority_claim_lock_10090.py": 6,
    "test_rate_limit.py": 1,
    "test_recovery_inflight_wait161.py": 1,
    "test_recovery_policy169.py": 3,
    "test_recovery_reservation_wait169.py": 3,
    "test_recovery_resource169.py": 1,
    "test_redis_pool_fits_the_shared_budget_1197.py": 1,
    "test_request_cache.py": 1,
    "test_retained_projection160.py": 1,
    "test_sse_shares_one_pubsub_connection_6515.py": 2,
    "test_stage_cert_duplicate_sha.py": 1,
    "test_stream_recovery_10666.py": 1,
    "test_the_unreachable_suspended_row_gets_a_door_5532.py": 1,
    "test_theme_collection_ref_9925.py": 1,
    "test_ws_admission_9418.py": 1,
    "test_ws_consumer_session_lifetime_2471.py": 1,
    "test_ws_polymarket_open_contract_prices_9484.py": 3,
}


def test_no_file_sleeps_and_then_asserts_more_often_than_it_did():
    over = {}
    for path in sorted(TESTS.rglob("test_*.py")):
        name = path.relative_to(TESTS).as_posix()
        lines = fixed_waits(path.read_text(encoding="utf-8"))
        if len(lines) > CEILINGS.get(name, 0):
            over[name] = (CEILINGS.get(name, 0), lines)
    assert not over, "\n".join(
        [
            "These tests sleep a fixed time and then assert, so they fail when the "
            "machine is slow. Wait for the thing itself (poll until it is there, "
            "await the task or an asyncio.Event), with a long bound:"
        ]
        + [
            f"  tests/{name}: lines {', '.join(map(str, lines))} (allowed: {allowed})"
            for name, (allowed, lines) in over.items()
        ]
    )


FIXED = "async def test_x():\n    act()\n    await asyncio.sleep(0.08)\n"


@pytest.mark.parametrize(
    "source, count",
    [
        (FIXED + "    assert seen\n", 1),
        (FIXED + "    seen = read()\n    assert seen\n", 1),
        ("def test_x():\n    time.sleep(1)\n    assert seen\n", 1),
        (
            "def test_x():\n    with rig():\n        time.sleep(1)\n        assert a\n",
            1,
        ),
        (FIXED, 0),  # nothing is asserted after it
        (FIXED.replace("0.08", "0") + "    assert seen\n", 0),  # only gives way
        (FIXED.replace("0.08", "pause") + "    assert seen\n", 0),  # not a fixed number
        (
            "def test_x():\n    while not seen():\n        time.sleep(0.01)\n    assert a\n",
            0,
        ),
        (
            "def test_x():\n    time.sleep(1)\n    return 1\n\ndef test_y():\n    assert a\n",
            0,
        ),
    ],
)
def test_what_counts(source, count):
    assert len(fixed_waits(source)) == count
