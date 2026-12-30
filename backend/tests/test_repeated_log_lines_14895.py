"""#14895: two of the seven log lines that repeated with no issue.

1. ``Discover theme publication read did not finish inside N ms``. A reader's
   own request already had a saved copy to fall back on (#13350). The background
   refresh of Discover had none: one slow read and the refreshed page lost the
   "View collection" link of every theme card, and was saved under the
   ``theme:unverified`` key, which no reader with a healthy read asks for.
2. ``participant fill: ... reason=occupied_...``, once per pass for the same row.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from app.utils import espn_participant_fill as fill
from app.utils import request_cache as _rc
from app.utils import theme_collection_ref as tcr

from tests.test_discover_fingerprint_resilience_13350 import (
    _Session,
    _drain,
    _install_fake_redis,
)

CID = 101
REV18 = tcr.PublishedThemes((tcr.PublishedTheme(CID, "ai", 18),))
REV19 = tcr.PublishedThemes((tcr.PublishedTheme(CID, "ai", 19),))


@pytest.fixture(autouse=True)
def _no_copy_from_another_test():
    tcr._reset_published_cache_for_tests()
    yield
    tcr._reset_published_cache_for_tests()


@pytest.fixture
def nothing_said_yet(monkeypatch):
    monkeypatch.setattr(fill, "_conflicts_said", {}, raising=False)


@pytest.fixture
def clock(monkeypatch):
    """The two clocks the saved copy is aged by, moved by hand. Only for reads
    that fail at once: the event loop times a slow read by the same clock."""
    now = {"mono": 1000.0, "wall": 2_000_000.0}
    monkeypatch.setattr(tcr.time, "monotonic", lambda: now["mono"])
    monkeypatch.setattr(tcr.time, "time", lambda: now["wall"])

    def advance(seconds):
        now["mono"] += seconds
        now["wall"] += seconds

    return advance


@pytest.fixture
def redis(monkeypatch):
    fake, scheduled = _install_fake_redis(monkeypatch)
    yield fake, scheduled
    for coro in scheduled:
        coro.close()
    _rc._reset_shared_client_for_tests()


async def _refresh(session, budget=0.05):
    """The background refresh's read: no freshness window, so always a real read."""
    return await tcr.read_published_themes(
        budget_seconds=budget, session_factory=lambda: session
    )


async def _reader(session):
    return await tcr.read_published_themes(
        max_age_seconds=5.0, session_factory=lambda: session
    )


def _slow():
    return _Session(rows=[(CID, "ai", 18)], delay=30.0)


def _broken():
    return _Session(error=RuntimeError("db down"))


@pytest.mark.parametrize("failing", [_slow, _broken])
@pytest.mark.parametrize("held_in", ["process", "redis"])
async def test_a_refresh_that_cannot_read_uses_the_saved_copy(redis, failing, held_in):
    _, scheduled = redis
    assert await _reader(_Session(rows=[(CID, "ai", 18)])) == REV18
    await _drain(scheduled)
    if held_in == "redis":  # another process made the healthy read
        tcr._reset_published_cache_for_tests()

    assert await _refresh(failing()) == REV18


async def test_the_refreshed_page_is_saved_under_the_key_a_reader_asks_for():
    reader = await _reader(_Session(rows=[(CID, "ai", 18)]))
    refreshed = await _refresh(_slow())

    def key(published):
        return tcr.compose_collections_fingerprint(
            "f00d", published, theme_unavailable=published is None
        )

    assert key(refreshed) == key(reader)
    assert "unverified" not in key(refreshed)


async def test_the_copy_is_the_newest_state_this_process_read(redis):
    """A refresh's own healthy read replaces an older copy taken from Redis."""
    _, scheduled = redis
    await _reader(_Session(rows=[(CID, "ai", 18)]))
    await _drain(scheduled)
    tcr._reset_published_cache_for_tests()
    assert await _refresh(_broken()) == REV18  # now held in this process

    assert await _refresh(_Session(rows=[(CID, "ai", 19)])) == REV19
    assert await _refresh(_broken()) == REV19


async def test_a_copy_older_than_ten_minutes_is_not_used(clock):
    assert await _refresh(_Session(rows=[(CID, "ai", 18)])) == REV18
    clock(tcr.THEME_PUBLICATION_LKG_MAX_AGE_SECONDS - 1)
    assert await _refresh(_broken()) == REV18
    clock(1)
    assert await _refresh(_broken()) is None


async def test_a_failed_refresh_never_holds_back_a_readers_own_read():
    await _reader(_Session(rows=[(CID, "ai", 18)]))
    assert await _refresh(_broken()) == REV18

    healthy = _Session(rows=[(CID, "ai", 19)])
    assert await _reader(healthy) == REV19
    assert healthy.calls == 1
    assert tcr.get_published_themes_cache_status()["state"] == "fresh"


@pytest.mark.parametrize("read", [_refresh, _reader])
async def test_a_slow_read_warns_only_when_no_copy_covers_it(read, caplog, monkeypatch):
    monkeypatch.setattr(tcr, "THEME_PUBLICATION_READ_BUDGET_SECONDS", 0.05)
    await _reader(_Session(rows=[(CID, "ai", 18)]))
    # One minute old, so a reader reads again. (Moving the clock itself would
    # also stop the event loop's timer that ends a slow read.)
    tcr._published_cache = (tcr._published_cache[0] - 60.0, REV18)
    with caplog.at_level(logging.INFO, logger=tcr.logger.name):
        assert await read(_slow()) == REV18
    assert [r.levelno for r in caplog.records] == [logging.INFO]
    assert "did not finish inside" in caplog.text

    caplog.clear()
    tcr._reset_published_cache_for_tests()
    with caplog.at_level(logging.INFO, logger=tcr.logger.name):
        assert await read(_slow()) is None
    (warning,) = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert "no saved copy is left" in warning.getMessage()


# --- the participant fill -------------------------------------------------


def _verdict(reason):
    return SimpleNamespace(action=fill.CONFLICT, reason=reason)


async def _pass(monkeypatch, event_id, reason, stats):
    monkeypatch.setattr(fill, "participant_fill_verdict", lambda *a: _verdict(reason))
    event = SimpleNamespace(id=event_id, espn_id="990401")
    assert await fill.maybe_fill_participants(None, event, None, {}, stats) is None


async def test_a_refused_row_is_said_once_and_counted_every_time(
    nothing_said_yet, monkeypatch, caplog
):
    now = {"t": 50.0}
    monkeypatch.setattr("time.monotonic", lambda: now["t"])
    stats: dict = {}
    with caplog.at_level(logging.WARNING, logger=fill.logger.name):
        for _ in range(7):
            await _pass(monkeypatch, 1, "occupied_side_unresolved", stats)
            now["t"] += 60
        assert len(caplog.records) == 1
        # Another row, or the same row for another reason, is news.
        await _pass(monkeypatch, 2, "occupied_side_unresolved", stats)
        await _pass(monkeypatch, 1, "occupied_side_swapped", stats)
        assert len(caplog.records) == 3
        now["t"] += fill.CONFLICT_SAID_AGAIN_AFTER_SECONDS
        await _pass(monkeypatch, 1, "occupied_side_unresolved", stats)
        assert len(caplog.records) == 4
    assert stats == {"participant_fill": {"orientation_conflict": 10}}


def test_the_memory_of_said_rows_is_bounded(nothing_said_yet):
    for event_id in range(3 * fill._CONFLICTS_REMEMBERED):
        assert fill._conflict_is_news(event_id, "occupied_side_swapped")
    assert len(fill._conflicts_said) <= fill._CONFLICTS_REMEMBERED
