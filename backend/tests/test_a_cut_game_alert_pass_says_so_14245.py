"""#14245: when more pinned games are on than one pass can serve, the pass says so.

``deliver_game_alerts`` takes 50 live and 50 finished games every 30 seconds. A 51st
pinned game waited or was missed, and the pass still reported "ok" and only the 50.
"""

import logging
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.dialects import postgresql

from app.services import game_alerts_dispatch as alerts
from app.services.game_alerts_dispatch import (
    GameAlertDispatchSummary,
    dispatch_game_alerts,
)
from tests.test_game_alerts_13081 import (
    NOW,
    _dummy_sessions,
    _event_detail,
    _MemoryDedup,
    _RecordingPool,
)


@pytest.mark.parametrize(
    "live,final,failed,terminal",
    [
        ((0, 0), (0, 0), 0, "ok"),
        ((50, 50), (50, 50), 0, "ok"),
        ((57, 50), (3, 3), 0, "partial"),
        ((3, 3), (52, 50), 0, "partial"),
        ((3, 3), (3, 3), 1, "partial"),
    ],
)
def test_a_pass_is_whole_only_when_nothing_was_cut(live, final, failed, terminal):
    said = GameAlertDispatchSummary(
        live_events_matched=live[0],
        live_events_scanned=live[1],
        final_events_matched=final[0],
        final_events_scanned=final[1],
        failed=failed,
    ).as_dict()

    assert said["live_events_truncated"] == live[0] - live[1]
    assert said["final_events_truncated"] == final[0] - final[1]
    assert (said["status"], said["terminal"]) == (terminal, terminal)


class _Rows(list):
    def all(self):
        return self


def _database(live, final):
    """Answers the two real finders the way Postgres does: ids up to the LIMIT, each with
    the count of everything that matched."""
    asked = []

    class _Session:
        async def execute(self, statement):
            sql = str(statement.compile(dialect=postgresql.dialect()))
            asked.append(sql)
            matched = final if "events.completed_at ASC" in sql else live
            shown = min(matched, statement._limit)
            return _Rows((event_id, matched) for event_id in range(1, shown + 1))

    @asynccontextmanager
    async def sessions():
        yield _Session()

    return sessions, asked


async def _pass(sessions, monkeypatch, **finders):
    async def quiet_game(_db, event_id):
        return _event_detail(event_id=event_id, period="2nd Quarter")

    async def token():
        return "unused"

    monkeypatch.setattr(alerts, "MAX_EVENTS_PER_BEAT", 4)
    return await dispatch_game_alerts(
        sessions,
        _RecordingPool(),
        token,
        _MemoryDedup(bootstrapped=True),
        now=NOW,
        detail_reader=quiet_game,
        **finders,
    )


@pytest.mark.asyncio
async def test_the_pass_counts_before_the_cut_and_warns(monkeypatch, caplog):
    sessions, asked = _database(live=6, final=5)

    with caplog.at_level(logging.WARNING, logger=alerts.__name__):
        summary = await _pass(sessions, monkeypatch)

    assert (summary.live_events_matched, summary.live_events_scanned) == (6, 4)
    assert (summary.final_events_matched, summary.final_events_scanned) == (5, 4)
    assert all("count(*) OVER ()" in sql and "LIMIT" in sql for sql in asked)
    assert "live 4 of 6, final 4 of 5" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("live,final", [(4, 4), (0, 0)])
async def test_a_whole_pass_is_quiet(monkeypatch, caplog, live, final):
    sessions, _asked = _database(live=live, final=final)

    with caplog.at_level(logging.WARNING, logger=alerts.__name__):
        summary = await _pass(sessions, monkeypatch)

    assert summary.as_dict()["terminal"] == "ok" and caplog.text == ""
    assert (summary.live_events_matched, summary.final_events_matched) == (live, final)


@pytest.mark.asyncio
async def test_a_finder_of_ones_own_is_never_called_cut(monkeypatch):
    async def six(_db, _now):
        return [1, 2, 3, 4, 5, 6]

    summary = await _pass(
        _dummy_sessions(), monkeypatch, live_finder=six, final_finder=six
    )

    assert (summary.live_events_truncated, summary.final_events_truncated) == (0, 0)


def test_the_job_fails_out_loud_when_a_pass_was_cut(monkeypatch):
    from app import tasks

    cut = GameAlertDispatchSummary(live_events_matched=57, live_events_scanned=50)

    async def one_pass():
        return cut.as_dict()

    monkeypatch.setattr("app.tasks.game_alerts.run_game_alerts_dispatch", one_pass)

    with pytest.raises(RuntimeError, match="Game alerts dispatch incomplete"):
        tasks.deliver_game_alerts()
