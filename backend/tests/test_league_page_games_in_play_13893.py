"""#13893: a league page shows a game in play as it is now, not as it was stored.

The stored page lives 300 seconds and its rebuild once took 167 more to arrive, so a
live game read 70% on its league page and 79% on its own. The page is still stored;
only the games in play are read again when it is served, once per 20 seconds for all
readers. The nightly check had the mirror fault: it compared copies of different ages.
"""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.routes import league_futures as lf
from app.utils import feed_cache
from scripts import nightly_standing_scores as nightly

from tests.integration.test_route_league_revalidation import FakeRedis
from tests.test_league_games_rail_probability import FakeEvent
from tests.test_nightly_standing_scores_13514 import NOW, _event_payload

SPORT = "baseball_mlb"
GAME = FakeEvent().id


def _ago(seconds):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


def _stored(**over):
    row = {
        "id": GAME, "sport": SPORT, "status": "live", "commence_time": _ago(3600),
        "home_score": 1, "away_score": 0, "home_win_probability": 0.70,
        "current_odds": {
            "home_probability": 0.70, "away_probability": 0.30,
            "projected_home_score": 5.1, "projected_away_score": 3.9,
        },
        "espn": {"period": "Top 3rd"},
        "home_team_data": {"logo": "kept"},
    }
    return {**row, **over}


LATER = _stored(id=2, status="scheduled", commence_time=(
    datetime.now(timezone.utc) + timedelta(days=1)
).isoformat())


class _Db:
    """Answers the overlay's one row read, and counts what it was asked."""

    def __init__(self, *events, fail=False):
        self.events, self.fail, self.reads = events, fail, 0

    async def execute(self, _statement):
        self.reads += 1
        if self.fail:
            raise RuntimeError("the database is busy")
        return self

    def scalars(self):
        return self

    def all(self):
        return list(self.events)


@pytest.fixture
def serve(monkeypatch):
    """``await serve(db, rows, age)``: the route's answer from a page stored ``age`` s ago."""
    redis, dispatched = FakeRedis(), []

    async def no_folds(_db, events, **_k):
        from types import SimpleNamespace

        return SimpleNamespace(by_id={})

    monkeypatch.setattr(lf, "_redis_or_none", lambda: redis)
    monkeypatch.setattr(lf, "_schedule_league_refresh", lambda *a: dispatched.append(a))
    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", no_folds)

    async def run(db, rows, age=200):
        payload = {
            "sport_key": SPORT, "sections": {}, "upcoming_games": rows,
            "recent_results": [], "unreported_games": [], "built_at": _ago(age),
            "availability": "fresh",
        }
        lf._write_league_payload(redis, lf.league_cache_keys(SPORT), payload)
        return await lf.get_league_futures(SPORT, db)

    run.redis = redis
    return run


def _now_reading(**over):
    fields = {
        "sources": {"betting": {"value": 0.79}}, "status": "live",
        "period": "Bot 7th", "scores": (4, 1),
    }
    return FakeEvent(**{**fields, **over})


@pytest.mark.asyncio
class TestTheServedPage:
    async def test_the_live_game_is_current_and_the_rest_is_the_stored_page(self, serve):
        body = await serve(_Db(_now_reading()), [_stored(), LATER])
        live, later = body["upcoming_games"]
        assert live["home_win_probability"] == pytest.approx(0.79)
        assert live["current_odds"]["home_probability"] == pytest.approx(0.79)
        assert (live["home_score"], live["away_score"]) == (4, 1)
        assert "7th" in live["espn"]["period"]
        # What the build adds and this read does not: crests and the projected pair.
        assert live["home_team_data"] == {"logo": "kept"}
        assert live["current_odds"]["projected_home_score"] == 5.1
        assert later == LATER
        assert lf.payload_age_seconds(
            {"built_at": body["in_play_read_at"]}, datetime.now(timezone.utc)
        ) < 45

    async def test_one_read_serves_everybody_for_twenty_seconds(self, serve):
        db = _Db(_now_reading())
        await serve(db, [_stored()])
        body = await serve(db, [_stored()])
        assert db.reads == 1
        assert body["upcoming_games"][0]["home_score"] == 4
        slot = f"{lf.league_cache_keys(SPORT).primary}:in-play"
        assert (slot, lf.LEAGUE_IN_PLAY_ROWS_TTL) in serve.redis.writes

    async def test_a_game_that_started_after_the_page_was_built_goes_live(self, serve):
        due = _stored(status="scheduled", commence_time=_ago(120), home_score=None)
        body = await serve(_Db(_now_reading()), [due])
        assert body["upcoming_games"][0]["status"] == "live"

    async def test_a_live_game_that_lost_its_price_does_not_keep_the_old_one(self, serve):
        body = await serve(_Db(_now_reading(sources={}, period=None)), [_stored()])
        assert body["upcoming_games"][0]["home_win_probability"] is None
        assert "current_odds" not in body["upcoming_games"][0]
        assert "espn" not in body["upcoming_games"][0]

    @pytest.mark.parametrize("rows, age", [([LATER], 200), ([], 200), ([_stored()], 5)])
    async def test_no_game_in_play_or_a_new_page_costs_no_read(self, serve, rows, age):
        db = _Db(_now_reading())
        body = await serve(db, rows, age)
        assert db.reads == 0 and body["upcoming_games"] == rows
        assert (lf.league_cache_keys(SPORT).primary, lf.LEAGUE_PRIMARY_TTL) in serve.redis.writes

    async def test_a_failed_read_serves_the_stored_page(self, serve):
        body = await serve(_Db(fail=True), [_stored()])
        assert body["upcoming_games"][0]["home_win_probability"] == 0.70


def _age(copy=None, reading=None):
    """One side's ages, in seconds before NOW."""
    def at(seconds):
        return None if seconds is None else (NOW - timedelta(seconds=seconds)).isoformat()

    return {
        "copy_age_seconds": copy, "copy_made_at": at(copy), "reading_observed_at": at(reading),
    }


SEARCH, LEAGUE = "GET /api/events/search", "GET /api/leagues/baseball_mlb"


class TestTheNightlyCheck:
    @pytest.mark.parametrize("surface, listed, page, only_age", [
        (SEARCH, _age(120), _age(0), True),             # two minutes apart: a live tick
        (LEAGUE, _age(30), _age(0), True),
        (LEAGUE, _age(10), _age(0), False),             # the same age: a finding
        (LEAGUE, _age(120), _age(0), False),            # older than the page may be
        (SEARCH, _age(None, 144), _age(0, 7), True),    # judged by the newest reading
        (SEARCH, _age(None, 10), _age(0, 7), False),
        (SEARCH, _age(), _age(0), False),               # cannot tell: never a pass
    ])
    def test_a_live_difference(self, surface, listed, page, only_age):
        assert nightly.live_difference_is_only_age(surface, listed, page) is only_age

    def _run(self, list_age, status="live"):
        stored = _event_payload(7, sport=SPORT, status=status, hours_from_now=-1.0, hero=0.70)
        page = _event_payload(7, sport=SPORT, status=status, hours_from_now=-1.0, hero=0.79)
        page.update(state_read_fresh=True, state_read_not_after=NOW.isoformat())

        def at(seconds):
            return (NOW - timedelta(seconds=seconds)).isoformat()

        def handler(request):
            path = request.url.path
            if path == "/api/health":
                return httpx.Response(200, json={"status": "ok", "commit": "abc"})
            if path == "/api/events":
                rows = [page] if f"status={status}" in str(request.url) else []
                return httpx.Response(200, json={"events": rows})
            if path.startswith("/api/leagues/"):
                return httpx.Response(200, json={
                    "built_at": at(280), "in_play_read_at": at(list_age),
                    "upcoming_games": [stored],
                })
            if path == "/api/events/7":
                return httpx.Response(200, json=page)
            return httpx.Response(200, json={"items": [], "results": []})

        return nightly.run_standing_scores(
            base_url="http://test", pace_seconds=0.0, transport=httpx.MockTransport(handler),
            now_fn=lambda: NOW, sleep_fn=lambda _: None,
        )

    def test_a_whole_night_passes_while_a_live_game_moves(self):
        result = self._run(list_age=30)
        assert result["overall_status"] == "PASS", result["status_summary"]
        assert result["list_vs_page"]["live_tick_age_only_count"] == 1
        assert "different ages:** `1`" in nightly.render_markdown_report(result)

    def test_the_same_numbers_at_the_same_age_are_still_a_finding(self):
        assert self._run(list_age=5)["overall_status"] == "FAIL"

    def test_live_copy_ages_match_the_app_13893(self):
        limits = nightly.LIVE_COPY_MAX_AGE_SECONDS
        assert limits["GET /api/feed"] == feed_cache.FEED_RESPONSE_STALE_TTL_LIVE_SECONDS
        # The read is shared for its life and may take its whole budget to arrive.
        served = lf.LEAGUE_IN_PLAY_ROWS_TTL + lf.LEAGUE_IN_PLAY_READ_BUDGET_S
        assert served < limits["GET /api/leagues/"] == 45
        assert json.dumps(limits)
