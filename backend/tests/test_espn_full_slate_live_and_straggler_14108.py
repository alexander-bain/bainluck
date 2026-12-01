"""#14108 — ESPN full-slate group parameter on live-widening and straggler settlement.

Why: ESPN's undated/featured scoreboard returns only ~10 featured D-I women's
basketball games per day, whereas `?dates=YYYYMMDD&groups=50` returns the full
~70-game D-I slate. Anchored (`espn_id` set) non-featured `basketball_wncaab` rows
never got live scores or final completion because `_fetch_dated_board`,
`_settle_authority_stragger_groups`, and historical backfill asked ESPN with
`dates=...` and no `groups=50` — causing 62 WBB games to sit `suspended` with no
result and live games to stay scoreless.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.espn_api import ESPNEvent, ESPNTeam
from app.tasks.espn_sync import (
    _ask_boards_by_espn_id,
    _get_dated_scoreboard_for_sport,
    _process_live_sport,
    _settle_deep_authority_stragglers,
)
from app.utils.espn_helpers import update_event_fields_from_espn
from tests.test_the_anchored_straggler_past_the_window_6280 import (
    _FakeEvent,
    _FakeSession,
)

NOW = datetime(2025, 12, 2, 4, 0, tzinfo=timezone.utc)


def _espn_event(
    espn_id: str,
    *,
    home_score: int | None,
    away_score: int | None,
    status: str = "post",
    detail: str = "Final",
    home_name: str = "Arkansas State Red Wolves",
    away_name: str = "Central Arkansas Bears",
    commence: datetime = datetime(2025, 11, 29, 21, 30, tzinfo=timezone.utc),
) -> ESPNEvent:
    return ESPNEvent(
        espn_id=espn_id,
        name=f"{away_name} at {home_name}",
        short_name=f"{away_name} @ {home_name}",
        date=commence,
        status=status,
        status_detail=detail,
        period="Final" if status == "post" else "3rd",
        clock=None,
        home_team=ESPNTeam(
            espn_id="home-1",
            name="Red Wolves",
            abbreviation="ARST",
            display_name=home_name,
            short_name="Arkansas St",
            nickname="Arkansas State",
            primary_color=None,
            secondary_color=None,
            logo_url=None,
            logo_url_dark=None,
            record=None,
            location="Arkansas State",
        ),
        away_team=ESPNTeam(
            espn_id="away-1",
            name="Bears",
            abbreviation="UCA",
            display_name=away_name,
            short_name="C Arkansas",
            nickname="Central Arkansas",
            primary_color=None,
            secondary_color=None,
            logo_url=None,
            logo_url_dark=None,
            record=None,
            location="Central Arkansas",
        ),
        home_score=home_score,
        away_score=away_score,
        venue=None,
        broadcasts=[],
        home_win_probability=None,
        stopped_without_result=False,
    )


class _GroupAwareESPN:
    """Returns non-featured WBB games ONLY when `groups='50'` is requested."""

    def __init__(self, full_slate_map: dict[tuple[str, str, str | None], list[ESPNEvent]]):
        self._boards = full_slate_map
        self.calls: list[tuple[str, str, str | None]] = []

    async def get_scoreboard(self, sport_key: str, date: str | None = None, groups: str | None = None):
        self.calls.append((sport_key, date, groups))
        return self._boards.get((sport_key, date, groups), [])

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_dated_scoreboard_helper_passes_full_slate_group_only_for_mapped_leagues():
    espn = _GroupAwareESPN({})
    await _get_dated_scoreboard_for_sport(espn, "basketball_wncaab", "20251129")
    await _get_dated_scoreboard_for_sport(espn, "basketball_ncaab", "20251129")
    await _get_dated_scoreboard_for_sport(espn, "americanfootball_ncaaf", "20251129")
    await _get_dated_scoreboard_for_sport(espn, "basketball_nba", "20251129")
    await _get_dated_scoreboard_for_sport(espn, "soccer_epl", "20251129")

    assert espn.calls == [
        ("basketball_wncaab", "20251129", "50"),
        ("basketball_ncaab", "20251129", "50"),
        ("americanfootball_ncaaf", "20251129", "80"),
        ("basketball_nba", "20251129", None),
        ("soccer_epl", "20251129", None),
    ]


@pytest.mark.asyncio
async def test_deep_straggler_settles_suspended_wbb_game_from_groups_50_slate():
    """62-stuck-WBB class: non-featured game missing from default board settles once groups='50' asks full slate."""
    wbb_row = _FakeEvent(
        15349218,
        "401918522",
        "Arkansas State Red Wolves",
        "Central Arkansas Bears",
        datetime(2025, 11, 29, 21, 30, tzinfo=timezone.utc),
        status="suspended",
        sport_key="basketball_wncaab",
    )
    final_ee = _espn_event("401918522", home_score=50, away_score=55, status="post")

    # Note: ("basketball_wncaab", "20251129", None) intentionally has NO games!
    # The fixture ONLY appears when groups="50" is requested.
    espn = _GroupAwareESPN({("basketball_wncaab", "20251129", "50"): [final_ee]})
    session = _FakeSession([wbb_row])
    stats = {"authority_dark_sports": 0, "errors": []}

    await _settle_deep_authority_stragglers(
        session, espn, NOW, stats, update_event_fields_from_espn
    )

    assert espn.calls == [("basketball_wncaab", "20251129", "50")]
    assert wbb_row.status == "completed"
    assert stats["deep_straggler_settled"] == 1
    written = {}
    for _sql, params in session.updates:
        written.update(params)
    assert written["home_score"] == 50
    assert written["away_score"] == 55


@pytest.mark.asyncio
async def test_ask_boards_by_espn_id_queries_groups_50_for_wbb():
    """Direct guard on _ask_boards_by_espn_id forwarding groups='50' for WBB."""
    row = _FakeEvent(
        15349219,
        "401918558",
        "Louisiana-Lafayette Ragin' Cajuns",
        "Jackson State Tigers",
        datetime(2025, 11, 29, 22, 0, tzinfo=timezone.utc),
        status="suspended",
        sport_key="basketball_wncaab",
    )
    final_ee = _espn_event(
        "401918558",
        home_score=55,
        away_score=69,
        home_name="Louisiana Ragin' Cajuns",
        away_name="Jackson State Lady Tigers",
    )
    espn = _GroupAwareESPN({("basketball_wncaab", "20251129", "50"): [final_ee]})
    session = _FakeSession([row])
    stats = {
        "authority_dark_sports": 0,
        "straggler_boards_fetched": 0,
        "straggler_settled": 0,
        "errors": [],
    }

    await _ask_boards_by_espn_id(
        session,
        espn,
        [(("basketball_wncaab", "20251129"), [row])],
        stats,
        update_event_fields_from_espn,
        stat_prefix="straggler",
        log_tag="test %d (%s vs %s, %s) %s -> %s [%s]",
        allow_unstarted=False,
    )

    assert espn.calls == [("basketball_wncaab", "20251129", "50")]
    assert row.status == "completed"
    assert stats["straggler_settled"] == 1


@pytest.mark.asyncio
async def test_live_widening_passes_groups_50_for_wbb_without_creating_unmatched_events():
    """_process_live_sport widens via _get_dated_scoreboard_for_sport(groups='50') without changing creation pool."""
    live_row = SimpleNamespace(
        id=15349758,
        sport_id=10,
        sport=SimpleNamespace(id=10, key="basketball_wncaab"),
        home_team_name="Western Illinois Leathernecks",
        away_team_name="Hannibal-LaGrange Trojans",
        commence_time=datetime(2025, 12, 1, 23, 0, tzinfo=timezone.utc),
        completed_at=None,
        status="live",
        home_score=None,
        away_score=None,
        period=None,
        game_clock=None,
        external_id=None,
        espn_id="401999111",
        home_team_id=1,
        away_team_id=2,
        broadcast=None,
        win_probability_sources={},
    )
    live_ee = _espn_event(
        "401999111",
        home_score=44,
        away_score=31,
        status="in",
        detail="3rd Quarter",
        home_name="Western Illinois Leathernecks",
        away_name="Hannibal-LaGrange Trojans",
        commence=datetime(2025, 12, 1, 23, 0, tzinfo=timezone.utc),
    )
    espn = _GroupAwareESPN({("basketball_wncaab", "20251201", "50"): [live_ee]})

    class _LiveSession(_FakeSession):
        async def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            if "FROM teams" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []), all=lambda: [])
            if "SELECT espn_id" in sql or "SELECT events.espn_id" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []), all=lambda: [])
            return await super().execute(stmt, *args, **kwargs)

    session = _LiveSession([live_row])
    stats = {
        "events_synced": 0,
        "events_unmatched": 0,
        "dated_board_hits": 0,
        "events_updated": 0,
        "sources_merged": 0,
        "probs_written": 0,
        "errors": [],
    }
    updated_calls: list[tuple[int, str]] = []
    created_boards: list[tuple] = []

    async def _fetch_dated_board(sport_key: str, board_day: str):
        return await _get_dated_scoreboard_for_sport(espn, sport_key, board_day)

    def _match(event, pool, by_id, claimed, names_match_fn):
        ee = by_id.get(event.espn_id)
        if ee is not None:
            return ee, "espn_id"
        return None, None

    async def _update_fields(sess, event, ee, claimed_ids, stats_dict, **kwargs):
        updated_calls.append((event.id, ee.espn_id))
        stats_dict["events_updated"] = stats_dict.get("events_updated", 0) + 1
        return True

    async def _noop(*a, **k):
        return None

    async def _create_unmatched(sess, rows, board, key, st):
        created_boards.append((key, list(board)))

    featured_board = [_espn_event("401900001", home_score=60, away_score=58, status="in")]
    await _process_live_sport(
        session,
        "basketball_wncaab",
        featured_board,
        stats,
        NOW - timedelta(hours=6),
        NOW - timedelta(hours=5),
        lambda a, b: True,
        _noop,
        _noop,
        _match,
        _update_fields,
        _noop,
        _noop,
        _create_unmatched,
        dated_board_fetcher=_fetch_dated_board,
        observed_at=NOW,
    )

    assert espn.calls == [("basketball_wncaab", "20251201", "50")]
    assert updated_calls == [(15349758, "401999111")]
    # Unmatched creation still receives ONLY the original undated featured board (#8682 invariant).
    assert created_boards == [("basketball_wncaab", featured_board)]


def _wire_whole_sync_task(
    monkeypatch,
    espn_factory,
    *,
    live_sport_hook=None,
    scheduled_prefetch_hook=None,
):
    """Stub dependencies around `_sync_espn_live_events` so its real closures run."""
    import app.services.espn_api as espn_api
    import app.tasks.espn_sync as espn_sync
    import app.utils.espn_helpers as helpers

    async def _nothing(*a, **k):
        return None

    async def _no_rows(*a, **k):
        return SimpleNamespace(all=lambda: [])

    class _Ctx:
        async def __aenter__(self):
            return SimpleNamespace(
                begin_nested=_Ctx,
                flush=_nothing,
                execute=_no_rows,
                commit=_nothing,
                info={},
            )

        async def __aexit__(self, *exc):
            return False

    async def _keys(_session):
        return ["basketball_wncaab"], ["basketball_wncaab"]

    async def _decide(*a, **k):
        return {}

    async def _default_live(*a, **k):
        return None

    monkeypatch.setattr(espn_sync, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(espn_api, "ESPNAPIService", espn_factory)
    monkeypatch.setattr(espn_sync, "_find_sport_keys_to_sync", _keys)
    for name in (
        "_settle_authority_stragglers",
        "_settle_deep_authority_stragglers",
        "_recover_unstarted_authority_fixtures",
        "_act_on_failovers",
    ):
        monkeypatch.setattr(espn_sync, name, _nothing)
    monkeypatch.setattr(espn_sync, "_decide_failovers", _decide)
    monkeypatch.setattr(
        espn_sync, "_process_live_sport", live_sport_hook or _default_live
    )
    if scheduled_prefetch_hook is not None:
        monkeypatch.setattr(
            espn_sync, "_prefetch_scheduled_dated_boards", scheduled_prefetch_hook
        )
    monkeypatch.setattr(helpers, "sync_scheduled_events", _nothing)
    for name in (
        "fetch_completed_box_scores",
        "fetch_live_box_scores",
        "backfill_missing_scores",
    ):
        monkeypatch.setattr(helpers, name, _nothing)


class _SyncScoreboardESPN(_GroupAwareESPN):
    rate_limit_delay = 0.0

    def __init__(self, full_slate_map, featured=None):
        super().__init__(full_slate_map)
        self._featured = list(featured) if featured is not None else [
            _espn_event("401900001", home_score=60, away_score=58, status="in")
        ]

    async def get_scoreboard(self, sport_key: str, date: str | None = None, groups: str | None = None):
        if date is None:
            return list(self._featured)
        return await super().get_scoreboard(sport_key, date=date, groups=groups)


@pytest.mark.asyncio
async def test_sync_espn_live_events_fetch_dated_board_closure_passes_groups_50(monkeypatch):
    """Pin #14128 fault 1: `_fetch_dated_board` inside `_sync_espn_live_events` must ask groups='50'."""
    from app.tasks.espn_sync import _sync_espn_live_events

    live_ee = _espn_event("401999112", home_score=51, away_score=48, status="in")
    espn = _SyncScoreboardESPN({("basketball_wncaab", "20280215", "50"): [live_ee]})
    fetched_via_closure: list[list[ESPNEvent]] = []

    async def _capture_live(
        _session, _sport_key, _espn_events, _stats, *args, dated_board_fetcher=None, **kwargs
    ):
        assert dated_board_fetcher is not None
        fetched_via_closure.append(
            await dated_board_fetcher("basketball_wncaab", "20280215")
        )

    _wire_whole_sync_task(monkeypatch, lambda: espn, live_sport_hook=_capture_live)
    await _sync_espn_live_events()

    assert fetched_via_closure == [[live_ee]]
    assert ("basketball_wncaab", "20280215", "50") in espn.calls
    assert ("basketball_wncaab", "20280215", None) not in espn.calls


@pytest.mark.asyncio
async def test_backfill_espn_ids_queries_groups_50_for_wbb(monkeypatch):
    """Pin #14128 fault 2: `_backfill_espn_ids` must pass groups='50' when fetching dated boards."""
    import app.services.espn_api as espn_api
    import app.tasks.espn_sync as espn_sync
    import app.utils.espn_id_stamp as id_stamp

    row = _FakeEvent(
        15349220,
        None,
        "Arkansas State Red Wolves",
        "Central Arkansas Bears",
        datetime(2028, 2, 15, 21, 30, tzinfo=timezone.utc),
        status="completed",
        sport_key="basketball_wncaab",
    )
    row.home_team_normalized = None
    row.away_team_normalized = None
    row.home_team_alt_names = None
    row.away_team_alt_names = None
    final_ee = _espn_event(
        "401999222",
        home_score=70,
        away_score=64,
        status="post",
        commence=datetime(2028, 2, 15, 21, 30, tzinfo=timezone.utc),
    )
    espn = _GroupAwareESPN({("basketball_wncaab", "20280215", "50"): [final_ee]})

    class _BackfillSession:
        def __init__(self, target):
            self._call = 0
            self._target = target
            self.committed = False

        async def execute(self, _stmt):
            self._call += 1
            if self._call == 1:
                return SimpleNamespace(all=lambda: [(10,)])
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: [self._target])
            )

        async def commit(self):
            self.committed = True

    session = _BackfillSession(row)

    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *exc):
            return False

    async def _stamp_direct(_sess, event, espn_id, *, context, claimed):
        event.espn_id = espn_id
        claimed.add(espn_id)
        return id_stamp.STAMPED, None

    monkeypatch.setattr(espn_sync, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(espn_api, "ESPNAPIService", lambda: espn)
    monkeypatch.setattr(id_stamp, "stamp_espn_id_if_unheld", _stamp_direct)

    stats = await espn_sync._backfill_espn_ids(limit=10)

    assert espn.calls == [("basketball_wncaab", "20280215", "50")]
    assert stats["events_matched"] == 1
    assert row.espn_id == "401999222"
    assert session.committed is True


@pytest.mark.asyncio
async def test_sync_espn_live_events_fetch_scheduled_dated_closure_passes_groups_50(monkeypatch):
    """Pin #14128 fault 3: `_fetch_scheduled_dated` inside `_sync_espn_live_events` must ask groups='50'."""
    from app.tasks.espn_sync import _sync_espn_live_events

    sched_ee = _espn_event("401999333", home_score=None, away_score=None, status="pre", detail="7:00 PM")
    espn = _SyncScoreboardESPN({("basketball_wncaab", "20280216", "50"): [sched_ee]})
    fetched_via_closure: list[list[ESPNEvent]] = []

    async def _capture_scheduled_dated(
        _session, _sport_keys, _espn_data, _full_slate, fetch_dated_board, _now, _stats
    ):
        fetched_via_closure.append(
            await fetch_dated_board("basketball_wncaab", "20280216")
        )
        return {}

    _wire_whole_sync_task(
        monkeypatch,
        lambda: espn,
        scheduled_prefetch_hook=_capture_scheduled_dated,
    )
    await _sync_espn_live_events()

    assert fetched_via_closure == [[sched_ee]]
    assert ("basketball_wncaab", "20280216", "50") in espn.calls
    assert ("basketball_wncaab", "20280216", None) not in espn.calls
