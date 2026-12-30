"""#980: an old final stored 0 to 0 takes ESPN's final, once, on a schedule.

The page, the write and the mark are the shipped statements, answered here by an
in-memory table that reads their binds; the guards are the attended repair's own
(`scripts/repair_980_boxed_zero_scores.adjudicate`), run for real against a stub
ESPN. Made-up clubs.
"""

import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.services import espn_api
from app.tasks import espn_sync
from app.tasks import zero_final_recheck as zf
from tests.test_repair_980_boxed_zero_scores import _ESPN, _anchor

TIP_OFF = datetime(2020, 3, 8, 23, 0, tzinfo=timezone.utc)
OLD_CHECK = {"players": {"a": 1}, "scores_checked_at": "2020-03-09T00:00:00+00:00"}


class _Rows(list):
    def all(self):
        return list(self)

    def first(self):
        return self[0] if self else None


class _Games:
    """`events`, reduced to what the page reads and writes. A commit applies."""

    def __init__(self):
        self.games, self._pending, self.before_write = {}, [], None

    def add(
        self,
        gid,
        sport="basketball_ncaab",
        start=TIP_OFF,
        score=(0, 0),
        status="completed",
        box=OLD_CHECK,
        home="Otters",
        away="Herons",
    ):
        self.games[gid] = SimpleNamespace(
            id=gid,
            sport_key=sport,
            sport_id=1,
            status=status,
            espn_id=f"e{gid}",
            home_team_name=home,
            away_team_name=away,
            commence_time=start,
            home_score=score[0],
            away_score=score[1],
            box=dict(box) if box is not None else None,
        )
        return self.games[gid]

    async def execute(self, stmt, params):
        sql, p = " ".join(str(stmt).split()), params
        if "FROM events t" in sql:  # the repair's scored-twin read
            return _Rows(
                g
                for g in self.games.values()
                if g.id != p["eid"]
                and (g.home_score or g.away_score)
                and p["lo"] <= g.commence_time <= p["hi"]
                and (g.home_team_name, g.away_team_name) == (p["home"], p["away"])
            )
        if sql.startswith("SELECT"):
            assert "ORDER BY e.commence_time, e.id" in sql
            page = [
                SimpleNamespace(**vars(g))
                for g in self.games.values()
                if g.status in p["settled"]
                and g.sport_key in p["sports"]
                and g.commence_time < p["settled_before"]
                and not (g.home_score or g.away_score)
                and isinstance(g.box, dict)
                and g.box.get("scores_checked_at", "") < p["checked_before"]
                and zf.MARK not in g.box
            ]
            return _Rows(
                sorted(page, key=lambda g: (g.commence_time, g.id))[: p["limit"]]
            )
        game = self.games[p["eid"]]
        if "home_score = :home_score" in sql:
            if self.before_write:
                self.before_write()
            still = not (game.home_score or game.away_score) and (
                game.status,
                game.espn_id,
                game.commence_time,
            ) == (p["status"], p["espn_id"], p["commence_time"])
            if still:
                self._pending.append(
                    lambda: vars(game).update(
                        home_score=p["home_score"], away_score=p["away_score"]
                    )
                )
            return SimpleNamespace(rowcount=int(still))
        assert "jsonb_build_object" in sql
        self._pending.append(lambda: game.box.update({zf.MARK: p["marked_at"]}))
        return SimpleNamespace(rowcount=1)

    async def commit(self):
        for apply in self._pending:
            apply()
        self._pending = []

    async def rollback(self):
        self._pending = []


@pytest.fixture
def games(monkeypatch):
    table = _Games()

    @asynccontextmanager
    async def _session(**_kw):
        yield table

    monkeypatch.setattr(zf, "get_task_session", _session)
    monkeypatch.setattr(zf, "ESPN_PAUSE_S", 0)
    monkeypatch.setattr(zf, "CHECKED_BEFORE", "2020-06-01")
    espn_api.reset_espn_authority_state()
    yield table
    espn_api.reset_espn_authority_state()


def _espn(monkeypatch, answers):
    espn = _ESPN(answers)
    real = espn_api.ESPNAPIService
    espn._get_espn_path = lambda sport_key: real._get_espn_path(None, sport_key)

    async def _close():
        pass

    espn.close = _close
    monkeypatch.setattr(espn_api, "ESPNAPIService", lambda *a, **k: espn)
    return espn


def _final(gid, home_score, away_score, **kw):
    return {
        f"e{gid}": _anchor(
            f"e{gid}",
            date=TIP_OFF,
            home="Otters",
            away="Herons",
            home_score=home_score,
            away_score=away_score,
            **kw,
        )
    }


@pytest.mark.asyncio
async def test_an_old_final_with_an_old_mark_takes_espns_final_once(games, monkeypatch):
    game = games.add(1)
    espn = _espn(monkeypatch, _final(1, 84, 79))
    out = await zf.recheck_zero_finals()
    assert (game.home_score, game.away_score) == (84, 79)
    assert out["corrected"] == 1 and out["corrected_ids"] == [1]
    # Nothing on the game but the two scores and the mark.
    assert game.status == "completed"
    assert {k: v for k, v in game.box.items() if k != zf.MARK} == OLD_CHECK
    await zf.recheck_zero_finals()
    assert espn.asked == ["e1"]


@pytest.mark.asyncio
async def test_a_postponed_game_stays_as_it_is_and_is_marked(games, monkeypatch):
    game = games.add(1)
    espn = _espn(monkeypatch, _final(1, 0, 0, stopped_without_result=True))
    out = await zf.recheck_zero_finals()
    assert (game.home_score, game.away_score) == (0, 0)
    assert zf.MARK in game.box and out["left_as_stored"] == 1
    await zf.recheck_zero_finals()
    assert espn.asked == ["e1"]


@pytest.mark.asyncio
async def test_a_failed_read_leaves_no_mark_and_is_asked_again(games, monkeypatch):
    game = games.add(1)
    espn = _espn(monkeypatch, {"e1": RuntimeError("no answer")})
    out = await zf.recheck_zero_finals()
    assert out["espn_did_not_answer"] == 1
    assert game.box == OLD_CHECK and game.home_score == 0
    espn.answers = _final(1, 84, 79)
    await zf.recheck_zero_finals()
    assert espn.asked == ["e1", "e1"] and game.home_score == 84


@pytest.mark.asyncio
async def test_what_never_takes_a_place(games, monkeypatch):
    """The control: every game here is left exactly as it is, and not asked about."""
    games.add(1, score=(3, 2))  # a real score
    games.add(2, sport="tennis_atp")  # ESPN is not its source
    games.add(3, sport="soccer_epl")  # 0 to 0 is a real result
    games.add(4, status="live")
    games.add(5, box=None)  # the score job's own work
    games.add(6, start=datetime.now(timezone.utc) - timedelta(days=1))
    games.add(
        7, box={"scores_checked_at": "2020-09-01T00:00:00+00:00"}
    )  # checked since
    before = {g.id: dict(vars(g)) for g in games.games.values()}
    espn = _espn(monkeypatch, {})
    out = await zf.recheck_zero_finals()
    assert espn.asked == [] and out["selected"] == 0
    assert {g.id: vars(g) for g in games.games.values()} == before


@pytest.mark.asyncio
async def test_a_score_that_lands_while_we_ask_is_kept(games, monkeypatch):
    game = games.add(1)
    _espn(monkeypatch, _final(1, 84, 79))
    games.before_write = lambda: vars(game).update(home_score=70, away_score=68)
    out = await zf.recheck_zero_finals()
    assert (game.home_score, game.away_score) == (70, 68)
    assert out["changed_meanwhile"] == 1 and zf.MARK not in game.box


@pytest.mark.asyncio
async def test_the_wrong_game_and_a_game_already_scored_elsewhere_are_refused(
    games, monkeypatch
):
    games.add(1, home="Otters", away="Badgers")  # ESPN's e1 is Otters v Herons
    games.add(2)
    games.add(3, score=(84, 79))  # the same game, already scored
    espn = _espn(monkeypatch, {**_final(1, 84, 79), **_final(2, 84, 79)})
    out = await zf.recheck_zero_finals()
    assert out["corrected"] == 0 and out["left_as_stored"] == 2
    assert espn.asked == ["e1"]
    assert games.games[1].home_score == games.games[2].home_score == 0


@pytest.mark.asyncio
async def test_the_page_is_small_oldest_first_and_stops_on_time(games, monkeypatch):
    for gid in range(1, 61):
        games.add(gid, start=TIP_OFF - timedelta(days=gid))
    espn = _espn(monkeypatch, {})
    out = await zf.recheck_zero_finals()
    assert zf.ZERO_FINAL_LIMIT == out["asked"] == 50
    assert espn.asked[0] == "e60"

    ticks = iter([0, 0, zf.ZERO_FINAL_SECONDS + 1])
    out = await zf.recheck_zero_finals(clock=lambda: next(ticks))
    assert out["asked"] == 1 and out["stopped_on_time"] is True


# --- the score job itself ---------------------------------------------------


class _Capture:
    """Takes the job's SELECT, hands back `events`, and counts the saves."""

    def __init__(self, events=()):
        self.events, self.statements, self.commits = list(events), [], 0

    async def execute(self, stmt):
        self.statements.append(stmt)
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: list(self.events))
        )

    async def commit(self):
        self.commits += 1


def _drive_score_job(monkeypatch, session, **kw):
    @asynccontextmanager
    async def _session():
        yield session

    monkeypatch.setattr(espn_sync, "get_task_session", _session)
    return espn_sync._backfill_box_scores(**kw)


@pytest.mark.asyncio
@pytest.mark.parametrize("priority", [True, False])
async def test_only_sports_espn_covers_take_a_place(monkeypatch, priority):
    session = _Capture()
    await _drive_score_job(monkeypatch, session, priority_calibration=priority)
    compiled = session.statements[0].compile(dialect=postgresql.dialect())
    assert "events.sport_id IN (SELECT sports.id" in " ".join(str(compiled).split())
    keys = next(v for k, v in compiled.params.items() if k.startswith("key"))
    assert set(keys) == set(espn_sync.ESPN_SPORT_MAPPING)
    assert "tennis_atp" not in keys


@pytest.mark.asyncio
async def test_the_score_job_saves_as_it_goes_and_stops_on_time(monkeypatch):
    class _Dark:
        async def get_event_context(self, sport_key, espn_id):
            return None  # ESPN did not answer: nothing to store, nothing to wait for

        async def close(self):
            pass

    monkeypatch.setattr(espn_api, "ESPNAPIService", _Dark)
    game = SimpleNamespace(
        id=1, espn_id="e1", sport=SimpleNamespace(key="baseball_mlb")
    )
    every = espn_sync._BOX_SCORE_SAVE_EVERY
    session = _Capture([game] * (every * 2 + 1))
    stats = await _drive_score_job(monkeypatch, session, limit=500)
    assert stats["checked"] == every * 2 + 1 and session.commits == 2

    stats = await _drive_score_job(monkeypatch, session, limit=500, max_seconds=-1)
    assert stats["checked"] == 0 and stats["stopped_on_time"] is True


@pytest.mark.asyncio
async def test_the_schedule_runs_both_and_reports_them_apart(monkeypatch):
    async def _page():
        return {"corrected": 3}

    async def _job(**kw):
        return {
            "checked": 1,
            "fetched": 1,
            "scores_backfilled": 0,
            "skipped_no_data": 0,
            "errors": 0,
            "kw": kw,
        }

    monkeypatch.setattr(zf, "recheck_zero_finals", _page)
    monkeypatch.setattr(espn_sync, "_backfill_box_scores", _job)
    stats = await zf.run_scheduled_score_job(500, True)
    assert stats["zero_finals"] == {"corrected": 3}
    assert stats["kw"] == {
        "limit": 500,
        "priority_calibration": True,
        "max_seconds": zf.SCHEDULED_BOX_SCORE_SECONDS,
    }
    # Both budgets and one slow read after each fit under the 300 s hard limit.
    assert zf.SCHEDULED_BOX_SCORE_SECONDS + zf.ZERO_FINAL_SECONDS + 60 < 300


@pytest.mark.asyncio
async def test_a_worker_that_cannot_load_the_rules_still_runs_the_score_job(monkeypatch):
    """The rules live in scripts/. Without them the page fails, not the score job."""
    monkeypatch.setitem(sys.modules, "scripts.repair_980_boxed_zero_scores", None)

    async def _job(**kw):
        return {
            "checked": 1,
            "fetched": 1,
            "scores_backfilled": 0,
            "skipped_no_data": 0,
            "errors": 0,
        }

    monkeypatch.setattr(espn_sync, "_backfill_box_scores", _job)
    stats = await zf.run_scheduled_score_job(500, True)
    assert stats["checked"] == 1
    assert stats["zero_finals"]["selected"] == 0
    assert len(stats["zero_finals"]["errors"]) == 1
