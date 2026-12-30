"""#13893: a league page shows a game in play as it is now, not as it was stored.

The stored page lives 300 seconds and its rebuild once took 167 more to arrive, so a
live game read 70% on its league page and 79% on its own. The page is still stored;
only the games in play are read again when it is served, once per 20 seconds for all
readers. The nightly check says when a live game's two copies were read at two moments,
and still counts every difference a reader can see.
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
        (SEARCH, _age(120), _age(0), True),             # two minutes apart
        (LEAGUE, _age(30), _age(0), True),
        (LEAGUE, _age(10), _age(0), False),             # the same age
        (LEAGUE, _age(120), _age(0), False),            # older than the page may be
        (SEARCH, _age(None, 144), _age(0, 7), True),    # judged by the newest reading
        (SEARCH, _age(None, 10), _age(0, 7), False),
        (SEARCH, _age(), _age(0), False),               # cannot tell
    ])
    def test_why_a_live_difference_is_there(self, surface, listed, page, only_age):
        assert nightly.live_difference_is_only_age(surface, listed, page) is only_age

    def _night(self, *games):
        """One night's check. A game is (its list, that copy's age, its page's age, its status)."""
        def at(seconds):
            return (NOW - timedelta(seconds=seconds)).isoformat()

        pages, leagues, feed = {}, {}, {"items": []}
        for eid, (listed_on, list_age, page_age, status) in enumerate(games, start=7):
            sport = f"league_{eid}"
            card, page = (
                _event_payload(
                    eid, sport=sport, status=status, hero=hero,
                    hours_from_now=-1.0 if status == "live" else 4.0,
                )
                for hero in (0.70, 0.79)
            )
            page.update(state_read_fresh=page_age == 0, state_read_not_after=at(page_age))
            pages[eid] = page
            if listed_on == "feed":
                feed = {
                    "built_at": at(list_age),
                    "items": [*feed["items"], {"type": "event", "data": card}],
                }
            else:
                stamp = "in_play_read_at" if status == "live" else "built_at"
                leagues[sport] = {
                    "built_at": at(list_age + 250), "upcoming_games": [card], stamp: at(list_age),
                }

        def handler(request):
            path = request.url.path
            if path == "/api/health":
                return httpx.Response(200, json={"status": "ok", "commit": "abc"})
            if path == "/api/events":
                rows = [p for p in pages.values() if f"status={p['status']}" in str(request.url)]
                return httpx.Response(200, json={"events": rows})
            if path.startswith("/api/leagues/"):
                empty = {"upcoming_games": []}
                return httpx.Response(200, json=leagues.get(path.rsplit("/", 1)[-1], empty))
            if path == "/api/feed":
                return httpx.Response(200, json=feed)
            if path.removeprefix("/api/events/").isdigit():
                return httpx.Response(200, json=pages[int(path.rsplit("/", 1)[-1])])
            return httpx.Response(200, json={"items": [], "results": []})

        return nightly.run_standing_scores(
            base_url="http://test", pace_seconds=0.0, transport=httpx.MockTransport(handler),
            now_fn=lambda: NOW, sleep_fn=lambda _: None,
        )

    @pytest.mark.parametrize("list_age, at_two_moments", [(30, 2), (5, 0), (120, 0)])
    def test_a_difference_that_is_still_there_is_a_finding_at_any_age(self, list_age, at_two_moments):
        result = self._night(("league", list_age, 0, "live"))
        found = result["list_vs_page"]
        assert result["overall_status"] == "FAIL"
        assert found["disagreements_count"] == 2  # the headline and its one source
        assert found["disagreements_at_different_ages_count"] == at_two_moments
        assert found["live_tick_drifts_count"] == found["rechecks_matched_count"] == 0

    def test_the_games_of_the_dec_25_report_all_stay_counted(self):
        """With the ages it recorded: two games on league pages, and a live one in the sports feed."""
        result = self._night(
            ("league", 149.6, 20.4, "scheduled"),
            ("feed", 19.4, 0, "live"),
            ("league", 308.2, 20.6, "scheduled"),
        )
        found = result["list_vs_page"]
        assert result["overall_status"] == "FAIL"
        assert result["status_summary"].startswith("6 list-vs-page disagreement(s)")
        noted = [d["surface"] for d in found["disagreements"] if "reason" in d]
        assert noted == ["GET /api/feed?mode=sports"] * 2
        report = nightly.render_markdown_report(result)
        assert "- **List vs Page Disagreements:** `6`" in report
        assert "- **Of those, a live game read at two different moments:** `2`" in report
        assert "- **Live Tick Drifts (re-verified equal):** `0`" in report
        assert report.count("| read at two different moments |") == 2

    def test_live_copy_ages_match_the_app_13893(self):
        limits = nightly.LIVE_COPY_MAX_AGE_SECONDS
        assert limits["GET /api/feed"] == feed_cache.FEED_RESPONSE_STALE_TTL_LIVE_SECONDS
        # The read is shared for its life and may take its whole budget to arrive.
        served = lf.LEAGUE_IN_PLAY_ROWS_TTL + lf.LEAGUE_IN_PLAY_READ_BUDGET_S
        assert served < limits["GET /api/leagues/"] == 45
        assert json.dumps(limits)
