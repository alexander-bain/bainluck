"""#14798: a background job never inherits another job's cache connection.

A worker process runs many jobs, one after another, and each job gets an event loop
of its own that is closed when the job ends. The shared cache connection used to
outlive the loop that made it. The next job in the same process then lost its first
cache read with "Event loop is closed" and logged "Fatal error on SSL protocol",
hundreds of times a day.

Now a job closes the connection it opened while its own loop still runs, and a
connection made by another loop is never handed out.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import sys
from pathlib import Path

import pytest

from app import tasks
from app.tasks import base, container_proposer, redis_state
from app.tasks.base import run_async
from app.utils import request_cache


class _Client:
    """Stands in for the cache client; remembers which loop made and closed it."""

    def __init__(self):
        self.made_in = asyncio.get_running_loop()
        self.closed_in = None

    async def aclose(self):
        await asyncio.sleep(
            0
        )  # a real close waits for the socket, so it needs a live loop
        self.closed_in = asyncio.get_running_loop()


@pytest.fixture
def clients(monkeypatch):
    """Every cache client made during the test, in order."""
    made: list[_Client] = []

    def _make():
        made.append(_Client())
        return made[-1]

    monkeypatch.setattr(redis_state, "get_async_redis_client", _make)
    request_cache._reset_shared_client_for_tests()
    yield made
    request_cache._reset_shared_client_for_tests()


async def _job_that_reads_the_cache():
    first = await request_cache.get_shared_async_redis()
    assert await request_cache.get_shared_async_redis() is first, "one per job"
    assert first.made_in is asyncio.get_running_loop()
    return "done"


def _assert_closed_by_its_own_job(client: _Client) -> None:
    assert client.closed_in is client.made_in
    assert client.made_in.is_closed()


def test_two_jobs_in_one_process_each_get_and_close_their_own_connection(clients):
    assert [run_async(_job_that_reads_the_cache()) for _ in range(2)] == ["done"] * 2

    assert len(clients) == 2
    assert clients[0].made_in is not clients[1].made_in
    for client in clients:
        _assert_closed_by_its_own_job(client)


def test_a_job_that_fails_still_closes_its_connection_and_still_fails(clients):
    async def _fails():
        await request_cache.get_shared_async_redis()
        raise ValueError("the job's own error")

    with pytest.raises(ValueError, match="the job's own error"):
        run_async(_fails())

    (client,) = clients
    _assert_closed_by_its_own_job(client)


def test_a_job_stopped_from_outside_closes_its_connection_on_the_way_out(clients):
    """A time limit or a worker shutdown ends the loop while the job is waiting."""

    async def _waits_for_ever():
        await request_cache.get_shared_async_redis()
        asyncio.get_running_loop().call_soon(sys.exit)
        await asyncio.Event().wait()

    with pytest.raises(SystemExit):
        run_async(_waits_for_ever())

    (client,) = clients
    _assert_closed_by_its_own_job(client)


def test_a_job_that_never_reads_the_cache_opens_no_connection(clients):
    async def _no_cache():
        return 7

    assert run_async(_no_cache()) == 7
    assert clients == []


@pytest.mark.parametrize("trouble", ["hangs", "raises"])
def test_a_close_that_goes_wrong_never_costs_the_job_its_result(
    clients, monkeypatch, trouble
):
    async def _bad_close(self):
        if trouble == "raises":
            raise OSError("socket already gone")
        await asyncio.Event().wait()

    monkeypatch.setattr(_Client, "aclose", _bad_close)
    monkeypatch.setattr(base, "CACHE_CLOSE_CAP_S", 0.01)

    assert run_async(_job_that_reads_the_cache()) == "done"
    assert run_async(_job_that_reads_the_cache()) == "done"
    assert len(clients) == 2, "the next job must not be given the broken one"


def test_a_connection_from_another_loop_is_neither_handed_out_nor_closed(clients):
    """A worker process is forked from one that may be holding a connection."""

    async def _leave_it_open():
        return await request_cache.get_shared_async_redis()

    left_open = asyncio.run(_leave_it_open())

    async def _close_from_here():
        await request_cache.close_shared_async_redis()

    run_async(_close_from_here())
    assert left_open.closed_in is None

    assert run_async(_job_that_reads_the_cache()) == "done"
    assert clients[0] is left_open and left_open.closed_in is None
    _assert_closed_by_its_own_job(clients[1])


async def test_the_website_keeps_one_connection_for_its_whole_life(clients):
    """One loop, as on the web server: every request shares one client, and the
    shutdown closes it."""
    got = await asyncio.gather(
        *(request_cache.get_shared_async_redis() for _ in range(20))
    )

    (client,) = clients
    assert all(one is client for one in got)
    await request_cache.close_shared_async_redis()
    assert client.closed_in is asyncio.get_running_loop()


def test_the_two_jobs_that_opened_their_own_loop_close_their_connection(
    clients, monkeypatch
):
    async def _uses_the_cache(**_kwargs):
        await request_cache.get_shared_async_redis()
        return {"terminal": "complete"}

    # By path: `app.tasks` also holds a task with this module's name.
    sports_day = importlib.import_module("app.tasks.precompute_category_pages")
    monkeypatch.setattr(sports_day, "_prewarm_sports_day_upcoming", _uses_the_cache)
    monkeypatch.setattr(
        container_proposer, "run_nightly_container_proposer", _uses_the_cache
    )
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: object())

    tasks._run_sports_day_boot_prewarm()
    assert container_proposer.propose_uncovered_containers() == {"terminal": "complete"}

    assert len(clients) == 2
    for client in clients:
        _assert_closed_by_its_own_job(client)


def test_no_background_job_starts_its_loop_past_run_async():
    """The class of the bug: a bare ``asyncio.run`` in a job skips the close.

    Two modules are also command-line tools; their ``main`` ends with the process.
    """
    found: set[str] = set()
    folder = Path(tasks.__file__).parent
    for path in folder.rglob("*.py"):
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(function):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "run"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in {"asyncio", "_asyncio"}
                ):
                    found.add(f"{path.relative_to(folder)}::{function.name}")

    assert found == {
        "base.py::run_async",
        "load_search_eval_batch.py::main",
        "odds_api_remint_sweep.py::main",
    }
