"""#14073: what Search keeps after it answered an empty page with a corrected search.

An empty page for a name a letter or two off is asked once more, for the search that was
meant, and that second answer is served under the typed words. The typed words' own
lookup found nothing and lost nothing, so by its own account the page was complete: it
was kept for the full three minutes and written over the last complete copy.

But the page a reader is given is the SECOND answer. When that one lost a stage, ran an
arm out of time, failed, or could not be looked up at all, the typed words kept a
partial page for three minutes after everything had recovered, and lost the complete
copy that would have stood in for it. These tests pin that the second answer's health
decides what is kept: nothing for a page that lost a stage, the short life for one whose
arm did not merge or whose health is not known, the full life and the last-complete
copy only for a second answer that was itself complete.

Offline: the route's own publication block, a dictionary for Redis, and a second answer
handed in by the test. Every name here is invented.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request
from starlette.responses import Response

from app.routes import events as events_route
from app.routes import search as route
from app.utils import search_cache as sc_mod

TYPED = "avry stone"
MEANT = "avery stone"
TEAM = {"id": 41, "name": "Stone Harbor Gulls"}
MARKET = {"id": 199001, "name": "Harbor Cup 2031 winner", "outcomes": []}


class _FakeRedis:
    """A value, the life it was given, and a clock a test can move (``now``)."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.ends: dict[str, float] = {}
        self.now = 0.0

    def get(self, key: str):
        if key in self.ends and self.ends[key] <= self.now:
            for held in (self.store, self.ttls, self.ends):
                held.pop(key, None)
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.store[key] = value
        self.ttls[key] = ttl
        self.ends[key] = self.now + ttl
        return True

    def ttl(self, key: str) -> int:
        if self.get(key) is None:
            return -2
        return int(self.ends[key] - self.now) if key in self.ends else -1


class _Result:
    def scalars(self):
        return self

    def unique(self):
        return self

    def all(self):
        return []

    def scalar(self):
        return 0

    def scalar_one(self):
        return 0

    def scalar_one_or_none(self):
        return None

    def first(self):
        return None


class _Savepoint:
    async def rollback(self) -> None:
        return None

    async def commit(self) -> None:
        return None


class _EmptyDB:
    """A database in which the typed words find nothing."""

    bind = None

    async def execute(self, *_args, **_kwargs):
        return _Result()

    async def scalar(self, *_args, **_kwargs):
        return 0

    async def rollback(self) -> None:
        return None

    async def begin_nested(self):
        return _Savepoint()


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/events/search",
            "headers": [],
            "query_string": b"",
        }
    )


def _key(q: str) -> str:
    return sc_mod.search_response_cache_key(
        q=q,
        sport=None,
        tags=None,
        page=1,
        per_page=25,
        days_back=30,
        include_upcoming=True,
    )


def _page(
    *, team: bool = True, market: bool = True, degraded: list | None = None
) -> dict:
    return {
        "query": MEANT,
        "results": [],
        "teams": [TEAM] if team else [],
        "futures": [MARKET] if market else [],
        "event_concepts": [],
        **({"degraded": degraded} if degraded else {}),
    }


COMPLETE = {
    "degraded": [],
    "futures_outcome_arm": "merged",
    "futures_split_arm": "absent",
    "futures_sunk_slot_arm": "not_fired",
    "super_bowl_arm": "not_fired",
}


class _Second:
    """The second answer: what it returns, and the health it reports, set by each test."""

    def __init__(self) -> None:
        self.page: dict | Exception | None = _page()
        self.health: dict | None = dict(COMPLETE)
        self.calls = 0

    async def __call__(self, **_kwargs):
        self.calls += 1
        if isinstance(self.page, Exception):
            raise self.page
        holder = getattr(route, "_search_typo_retry_health", None)
        holder = holder.get() if holder is not None else None
        if holder is not None and self.health is not None:
            holder.update(self.health)
        return self.page


@pytest.fixture
def searched(monkeypatch):
    """The typed search through the real route; the second answer is the test's."""
    redis = _FakeRedis()
    second = _Second()
    typed_route = route.search_events
    state = {"correction": MEANT, "age": 3600.0}

    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: redis)
    monkeypatch.setattr(sc_mod, "search_response_cache_enabled", lambda: True)
    events_route._ei_cache = {}
    events_route._ei_cache_time = 0.0
    events_route._team_cache = {}
    events_route._team_cache_time = 0.0
    monkeypatch.setattr(events_route, "search_parallel_stages_enabled", lambda: False)
    monkeypatch.setattr(
        events_route, "_load_ei_percentiles", AsyncMock(return_value={})
    )
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_apply_search_statement_timeout", AsyncMock())
    monkeypatch.setattr(
        events_route, "_roster_player_team_ids", AsyncMock(return_value=set())
    )
    monkeypatch.setattr(events_route, "_record_search_query", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        events_route,
        "_refresh_live_search_results",
        AsyncMock(side_effect=lambda _db, body: (body, "skipped")),
    )
    monkeypatch.setattr(
        events_route,
        "attach_search_collections",
        AsyncMock(side_effect=lambda _db, body: body),
    )
    for module in (events_route, route):
        if hasattr(module, "_record_search_query"):
            monkeypatch.setattr(module, "_record_search_query", lambda *_a, **_kw: None)
        if hasattr(module, "attach_search_collections"):
            monkeypatch.setattr(
                module,
                "attach_search_collections",
                AsyncMock(side_effect=lambda _db, body: body),
            )
        if hasattr(module, "_refresh_live_search_results"):
            monkeypatch.setattr(
                module,
                "_refresh_live_search_results",
                AsyncMock(side_effect=lambda _db, body: (body, "skipped")),
            )
        if hasattr(module, "_apply_search_statement_timeout"):
            monkeypatch.setattr(module, "_apply_search_statement_timeout", AsyncMock())
    monkeypatch.setattr(
        events_route, "_search_worker_age_seconds", lambda: state["age"]
    )
    if hasattr(route, "_search_worker_age_seconds"):
        monkeypatch.setattr(route, "_search_worker_age_seconds", lambda: state["age"])

    async def correction(_db, _q, _deadline, **kwargs):
        health = kwargs.get("health")
        if (
            state["correction"] is None
            and health is not None
            and state.get("lookup_failed")
        ):
            health["unverified"] = True
        return state["correction"]

    monkeypatch.setattr(route, "_search_typo_correction", correction)
    monkeypatch.setattr(route, "search_events", second)

    async def ask() -> tuple[dict, Response]:
        response = Response()
        answer = await typed_route(
            request=_request(),
            response=response,
            q=TYPED,
            sport=None,
            tags=None,
            page=1,
            per_page=25,
            days_back=30,
            include_upcoming=True,
            debug_timing=False,
            db=_EmptyDB(),
            current_user=None,
        )
        return answer, response

    ask.redis = redis
    ask.second = second
    ask.state = state
    return ask


def _last_good(redis: _FakeRedis) -> dict | None:
    raw = redis.store.get(sc_mod.search_last_good_cache_key(_key(TYPED)))
    return json.loads(raw) if raw else None


def _seed_last_good(redis: _FakeRedis) -> None:
    """A complete copy from before: the team and the market, under the typed words."""
    events_route._write_search_last_good_answer(
        _key(TYPED), {**_page(), "query": TYPED, "did_you_mean": MEANT}
    )
    assert _last_good(redis)["futures"] == [MARKET]


# --- the control: a second answer that was complete ---------------------------------------------


async def test_a_complete_second_answer_is_kept_for_the_full_life_and_as_the_last_complete_copy(
    searched,
):
    answer, _response = await searched()
    assert answer["did_you_mean"] == MEANT and answer["query"] == TYPED
    assert answer["teams"] == [TEAM] and answer["futures"] == [MARKET]
    redis = searched.redis
    assert redis.ttls[_key(TYPED)] == sc_mod.SEARCH_RESPONSE_TTL_SECONDS == 180
    assert _last_good(redis)["futures"] == [MARKET]
    # Kept: the next ask is answered from the cache, and nothing is looked up again.
    again, response = await searched()
    assert again["futures"] == [MARKET] and searched.second.calls == 1
    assert response.headers[sc_mod.SEARCH_CACHE_HEADER] == "hit"


# --- the finding: the second answer lost its futures stage ---------------------------------------


async def test_a_second_answer_that_lost_a_stage_is_not_kept_and_recovery_is_immediate(
    searched,
):
    redis = searched.redis
    _seed_last_good(redis)
    searched.second.page = _page(market=False, degraded=["futures"])
    searched.second.health = {**COMPLETE, "degraded": ["futures"]}

    partial, _response = await searched()
    # The reader is given what there is, and told the page stopped early.
    assert partial["teams"] == [TEAM] and partial["futures"] == []
    assert partial["degraded"] == ["futures"] and partial["did_you_mean"] == MEANT
    # Nothing is kept for the typed words, and the complete copy from before stands.
    assert _key(TYPED) not in redis.store
    assert _last_good(redis)["futures"] == [MARKET]

    # The market is back. The very next ask shows it: a second lookup ran.
    searched.second.page = _page()
    searched.second.health = dict(COMPLETE)
    recovered, response = await searched()
    assert recovered["futures"] == [MARKET] and recovered["teams"] == [TEAM]
    assert searched.second.calls == 2
    assert response.headers[sc_mod.SEARCH_CACHE_HEADER] == "miss"
    assert redis.ttls[_key(TYPED)] == 180


async def test_inside_the_restart_window_the_complete_copy_from_before_is_served(
    searched,
):
    redis = searched.redis
    _seed_last_good(redis)
    searched.state["age"] = 5.0
    searched.second.page = _page(market=False, degraded=["futures"])
    searched.second.health = {**COMPLETE, "degraded": ["futures"]}

    answer, response = await searched()
    assert answer["futures"] == [MARKET] and answer["teams"] == [TEAM]
    assert response.headers[sc_mod.SEARCH_CACHE_HEADER] == "stale-fallback"
    assert _last_good(redis)["futures"] == [MARKET]


# --- the finding's second half: an arm of the second answer ran out of time ----------------------


@pytest.mark.parametrize(
    "arm",
    [
        "futures_outcome_arm",
        "futures_split_arm",
        "futures_sunk_slot_arm",
        "super_bowl_arm",
    ],
)
@pytest.mark.parametrize("state", ["budget_exceeded", "shed"])
async def test_a_second_answer_whose_arm_did_not_merge_gets_the_short_life(
    searched, arm, state
):
    redis = searched.redis
    _seed_last_good(redis)
    searched.second.page = _page(market=False)
    searched.second.health = {**COMPLETE, arm: state}

    thin, _response = await searched()
    assert thin["teams"] == [TEAM] and thin["futures"] == []
    assert redis.ttls[_key(TYPED)] == sc_mod.SEARCH_THIN_RESPONSE_TTL_SECONDS == 30
    assert _last_good(redis)["futures"] == [
        MARKET
    ], "the complete copy is not written over"


# --- the same fault by other doors -----------------------------------------------------------------


async def test_a_second_answer_read_from_the_cache_says_nothing_of_its_health_and_gets_the_short_life(
    searched,
):
    """The corrected words' own cache can hold a thin page with 30 s to live. The copy
    under the typed words cannot be told from it, so it lives no longer."""
    redis = searched.redis
    _seed_last_good(redis)
    searched.second.page = _page(market=False)
    searched.second.health = None

    answer, _response = await searched()
    assert answer["teams"] == [TEAM]
    assert redis.ttls[_key(TYPED)] == 30
    assert _last_good(redis)["futures"] == [MARKET]


NEW_MARKET = {"id": 199002, "name": "Harbor Cup 2031 top scorer", "outcomes": []}


def _newer_page() -> dict:
    """The corrected search's page once a new market has appeared."""
    page = _page()
    return {**page, "futures": [*page["futures"], NEW_MARKET]}


def _last_good_life(redis: _FakeRedis) -> int | None:
    return redis.ttls.get(sc_mod.search_last_good_cache_key(_key(TYPED)))


@pytest.mark.parametrize("age", [5.0, 3600.0], ids=["restart window", "long up"])
async def test_the_corrected_searchs_last_complete_copy_read_from_its_cache_is_not_replaced(
    searched, age
):
    """Checker's second replay, the typed search's side. The corrected spelling was kept
    whole a moment ago; the typed words hold an older copy, from before the new market.
    """
    redis = searched.redis
    _seed_last_good(redis)
    searched.state["age"] = age
    searched.second.page = _newer_page()
    searched.second.health = {"last_complete": True, "last_complete_seconds_left": 150}

    answer, response = await searched()
    assert answer["futures"] == [
        MARKET,
        NEW_MARKET,
    ], "the newer page, not the older copy"
    assert answer["did_you_mean"] == MEANT and "degraded" not in answer
    assert response.headers[sc_mod.SEARCH_CACHE_HEADER] == "miss"
    # Kept for the short life: a page read from a cache is not given a fresh three minutes.
    assert redis.ttls[_key(TYPED)] == 30
    assert json.loads(redis.store[_key(TYPED)])["futures"] == [MARKET, NEW_MARKET]
    # And it is now these words' copy too, for as long as the corrected search keeps its own.
    assert _last_good(redis)["futures"] == [MARKET, NEW_MARKET]
    assert _last_good_life(redis) == 150


async def test_the_last_complete_copy_the_second_answer_served_in_its_restart_window_is_not_replaced(
    searched,
):
    """The second answer was built, lost its futures stage, and served its own last
    complete copy. That copy is the page; the typed words' older one does not replace it,
    and a whole copy is not marked as a page that stopped early."""
    redis = searched.redis
    _seed_last_good(redis)
    searched.state["age"] = 5.0
    searched.second.page = _newer_page()
    searched.second.health = {
        **COMPLETE,
        "degraded": ["futures"],
        "last_complete": True,
        "last_complete_seconds_left": 90,
    }

    answer, _response = await searched()
    assert answer["futures"] == [MARKET, NEW_MARKET] and "degraded" not in answer
    assert (
        redis.ttls[_key(TYPED)] == 30
    ), "put back for the short life, as a fallback is"
    assert _last_good(redis)["futures"] == [MARKET, NEW_MARKET]
    assert _last_good_life(redis) == 90


async def test_a_last_complete_copy_whose_life_is_not_known_is_served_and_not_kept_as_a_copy(
    searched,
):
    redis = searched.redis
    _seed_last_good(redis)
    searched.state["age"] = 5.0
    searched.second.page = _newer_page()
    searched.second.health = {"last_complete": True}

    answer, _response = await searched()
    assert answer["futures"] == [MARKET, NEW_MARKET]
    assert redis.ttls[_key(TYPED)] == 30
    assert _last_good(redis)["futures"] == [MARKET], "the copy from before stands"
    assert _last_good_life(redis) == 180


async def test_a_cached_page_that_is_not_a_last_complete_copy_still_gives_way_in_the_restart_window(
    searched,
):
    """The restart protection, kept. The corrected words' cache holds a thin page; it
    says nothing of itself, and the typed words' complete copy is served."""
    redis = searched.redis
    _seed_last_good(redis)
    searched.state["age"] = 5.0
    searched.second.page = _page(market=False)
    searched.second.health = None

    answer, response = await searched()
    assert answer["futures"] == [MARKET]
    assert response.headers[sc_mod.SEARCH_CACHE_HEADER] == "stale-fallback"
    assert _last_good_life(redis) == 180


async def test_a_last_complete_copy_that_shows_nothing_is_not_taken_and_claims_nothing(
    searched,
):
    redis = searched.redis
    _seed_last_good(redis)
    searched.state["age"] = 5.0
    searched.second.page = _page(team=False, market=False)
    searched.second.health = {"last_complete": True, "last_complete_seconds_left": 150}

    answer, response = await searched()
    assert answer["futures"] == [MARKET], "the typed words' own copy, as before"
    assert response.headers[sc_mod.SEARCH_CACHE_HEADER] == "stale-fallback"
    assert _last_good_life(redis) == 180


async def test_a_second_answer_that_came_back_empty_because_it_lost_a_stage_is_not_an_empty_page(
    searched,
):
    redis = searched.redis
    _seed_last_good(redis)
    searched.second.page = _page(team=False, market=False, degraded=["futures"])
    searched.second.health = {**COMPLETE, "degraded": ["futures"]}

    answer, _response = await searched()
    # The typed page stands, and says it stopped early: it is not known to be empty.
    assert (
        "did_you_mean" not in answer
        and answer["futures"] == []
        and answer["teams"] == []
    )
    assert answer["degraded"] == ["futures"]
    assert _key(TYPED) not in redis.store
    assert _last_good(redis)["futures"] == [MARKET]

    searched.second.page = _page()
    searched.second.health = dict(COMPLETE)
    recovered, _response = await searched()
    assert recovered["futures"] == [MARKET] and searched.second.calls == 2


async def test_a_second_answer_that_failed_leaves_an_empty_page_with_the_short_life(
    searched, monkeypatch
):
    redis = searched.redis
    _seed_last_good(redis)
    monkeypatch.setattr(route, "_recover_search_session", AsyncMock())
    searched.second.page = RuntimeError("boom")

    answer, _response = await searched()
    assert "did_you_mean" not in answer and answer["futures"] == []
    assert redis.ttls[_key(TYPED)] == 30
    assert _last_good(redis)["futures"] == [MARKET]


async def test_a_names_lookup_that_failed_leaves_an_empty_page_with_the_short_life(
    searched,
):
    redis = searched.redis
    _seed_last_good(redis)
    searched.state["correction"] = None
    searched.state["lookup_failed"] = True

    answer, _response = await searched()
    assert "did_you_mean" not in answer and searched.second.calls == 0
    assert redis.ttls[_key(TYPED)] == 30
    assert _last_good(redis)["futures"] == [MARKET]


async def test_no_correction_found_is_an_empty_page_kept_as_before(searched):
    """The control for the three above: nothing failed, so the empty page is the answer."""
    redis = searched.redis
    searched.state["correction"] = None

    answer, _response = await searched()
    assert "did_you_mean" not in answer and searched.second.calls == 0
    assert redis.ttls[_key(TYPED)] == 180
    assert _last_good(redis) is None, "an empty page is never the last complete copy"


async def test_a_healthy_second_answer_that_found_nothing_is_an_empty_page_kept_as_before(
    searched,
):
    redis = searched.redis
    searched.second.page = _page(team=False, market=False)

    answer, _response = await searched()
    assert "did_you_mean" not in answer and "degraded" not in answer
    assert redis.ttls[_key(TYPED)] == 180


# --- the rule itself -------------------------------------------------------------------------------

_TYPED_ARMS = {name: COMPLETE[name] for name in route._TYPO_HEALTH_ARMS}


def test_the_worse_of_the_two_lookups_is_taken_stage_by_stage():
    health = route._typo_page_health
    # A complete second answer changes nothing.
    assert health(dict(COMPLETE), degraded=[], arms=_TYPED_ARMS) == ([], _TYPED_ARMS)
    # A stage it shed is a stage the page shed, once, after the typed lookup's own.
    assert health(
        {**COMPLETE, "degraded": ["futures", "teams"]},
        degraded=["teams"],
        arms=_TYPED_ARMS,
    )[0] == [
        "teams",
        "futures",
    ]
    for arm in route._TYPO_HEALTH_ARMS:
        for state in sorted(sc_mod.THIN_FUTURES_OUTCOME_ARM_STATES):
            # An arm of the second answer that did not merge did not merge here.
            assert health({**COMPLETE, arm: state}, degraded=[], arms=_TYPED_ARMS)[
                1
            ] == {**_TYPED_ARMS, arm: state}
            # An arm of the typed lookup that did not merge is not made whole by the second answer.
            assert (
                health(dict(COMPLETE), degraded=[], arms={**_TYPED_ARMS, arm: state})[
                    1
                ][arm]
                == state
            )
    # Health not known: kept as an answer whose outcome arm was shed, and no worse than it was.
    assert health({"unverified": True}, degraded=[], arms=_TYPED_ARMS)[1] == {
        **_TYPED_ARMS,
        "futures_outcome_arm": "shed",
    }
    exceeded = {**_TYPED_ARMS, "futures_outcome_arm": "budget_exceeded"}
    assert health({"unverified": True}, degraded=[], arms=exceeded)[1] == exceeded
    # Nothing it is given is changed in place.
    typed, stages = dict(_TYPED_ARMS), ["teams"]
    health(
        {**COMPLETE, "degraded": ["futures"], "futures_split_arm": "shed"},
        degraded=stages,
        arms=typed,
    )
    assert typed == _TYPED_ARMS and stages == ["teams"]


def test_every_arm_the_cache_rule_reads_is_carried():
    import inspect

    reads = set(inspect.signature(sc_mod.is_complete_search_answer).parameters) - {
        "degraded"
    }
    assert (
        set(route._TYPO_HEALTH_ARMS) == reads
    ), "an arm the cache rule reads is not carried across"


# --- how the second answer's health reaches the first --------------------------------------------


async def _corrected(monkeypatch, second, health):
    monkeypatch.setattr(route, "search_events", second)
    monkeypatch.setattr(route, "_recover_search_session", AsyncMock())
    return await route._answer_corrected_search(
        MEANT,
        {"query": TYPED, "futures": []},
        request=None,
        db="db",
        current_user=None,
        per_page=25,
        days_back=30,
        include_upcoming=True,
        deadline=None,
        health=health,
    )


async def test_the_health_the_second_answer_reports_is_handed_back_taken_or_not(
    monkeypatch,
):
    for page in (_page(), _page(team=False, market=False)):

        async def second(**_kwargs):
            route._search_typo_retry_health.get().update(
                {**COMPLETE, "futures_split_arm": "shed"}
            )
            return page

        health: dict = {}
        await _corrected(monkeypatch, second, health)
        assert health == {**COMPLETE, "futures_split_arm": "shed"}
    assert (
        route._search_typo_retry_health.get() is None
    ), "put back when the second answer is in"


async def test_a_second_answer_that_reports_nothing_or_fails_is_unverified(monkeypatch):
    async def from_the_cache(**_kwargs):
        assert route._search_typo_retry_health.get() == {}
        return _page()

    async def boom(**_kwargs):
        raise RuntimeError("boom")

    for second in (from_the_cache, boom):
        health: dict = {}
        await _corrected(monkeypatch, second, health)
        assert health == {"unverified": True}
        assert route._search_typo_retry_health.get() is None


async def test_a_names_lookup_that_was_cut_off_is_unverified_and_one_that_found_nothing_is_not(
    monkeypatch,
):
    async def cut_off(_db, _word, _deadline, _skipped=None):
        return None

    async def one_read_lost(_db, _word, _deadline, _skipped=None):
        # #16893: the reads fail one by one. A look-up that lost one is not whole.
        return route._TypoWord(names=[], in_title=False, whole=False)

    async def nothing(_db, _word, _deadline, _skipped=None):
        return route._TypoWord(names=[], in_title=False, whole=True)

    for lost in (cut_off, one_read_lost):
        monkeypatch.setattr(route, "_search_typo_names", lost)
        health: dict = {}
        assert (
            await route._search_typo_correction("db", "zzqxv stone", None, health=health)
            is None
        )
        assert health == {"unverified": True}
    monkeypatch.setattr(route, "_search_typo_names", nothing)
    health = {}
    assert (
        await route._search_typo_correction("db", "zzqxv stone", None, health=health)
        is None
    )
    assert health == {}


# --- the second answer itself: what the real route reports ---------------------------------------


@pytest.fixture
def second_answer(monkeypatch, searched):
    """The real route asked as the second answer, with somewhere to report."""
    monkeypatch.undo()
    redis = _FakeRedis()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: redis)
    events_route._ei_cache = {}
    events_route._team_cache = {}
    monkeypatch.setattr(events_route, "search_parallel_stages_enabled", lambda: False)
    monkeypatch.setattr(
        events_route, "_load_ei_percentiles", AsyncMock(return_value={})
    )
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))
    monkeypatch.setattr(
        events_route, "_roster_player_team_ids", AsyncMock(return_value=set())
    )
    for module in (events_route, route):
        for name, stub in (
            ("_record_search_query", lambda *_a, **_kw: None),
            (
                "attach_search_collections",
                AsyncMock(side_effect=lambda _db, body: body),
            ),
            (
                "_refresh_live_search_results",
                AsyncMock(side_effect=lambda _db, body: (body, "skipped")),
            ),
            ("_apply_search_statement_timeout", AsyncMock()),
        ):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, stub)

    async def ask() -> dict:
        reported: dict = {}
        told = route._search_typo_retry_health.set(reported)
        retry = route._search_typo_retry.set(True)
        try:
            await route.search_events(
                request=_request(),
                response=Response(),
                q=MEANT,
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=False,
                db=_EmptyDB(),
                current_user=None,
            )
        finally:
            route._search_typo_retry.reset(retry)
            route._search_typo_retry_health.reset(told)
        return reported

    ask.redis = redis
    return ask


async def test_the_route_reports_a_complete_answer_as_complete(second_answer):
    reported = await second_answer()
    assert reported["degraded"] == []
    assert set(reported) == {"degraded", *route._TYPO_HEALTH_ARMS}
    assert (
        not set(reported[arm] for arm in route._TYPO_HEALTH_ARMS)
        & sc_mod.THIN_FUTURES_OUTCOME_ARM_STATES
    )


async def test_the_route_reports_an_arm_that_ran_out_of_time(
    second_answer, monkeypatch
):
    async def window(
        db, window_query, candidates_in, tier1_arms, outcome_arm, deadline, **kw
    ):
        if kw.get("split_report") is not None:
            kw["split_report"]["state"] = "absent"
        return [], "budget_exceeded"

    monkeypatch.setattr(events_route, "_fetch_futures_window", window)
    assert (await second_answer())["futures_outcome_arm"] == "budget_exceeded"


class _QueryCanceled(Exception):
    """What Postgres raises when a statement outruns its bound."""

    sqlstate = "57014"


async def test_the_route_reports_a_stage_it_lost(second_answer, monkeypatch):
    async def window(*_args, **_kwargs):
        raise _QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(events_route, "_fetch_futures_window", window)
    assert "futures" in (await second_answer())["degraded"]


async def test_an_answer_read_from_the_cache_reports_nothing(second_answer):
    second_answer.redis.store[_key(MEANT)] = json.dumps(_page())
    assert await second_answer() == {}


# --- a page read from the cache that IS the last complete copy -----------------------------------
#
# Checker's second replay. The corrected spelling is searched first and kept whole. The
# typo is searched next: its second answer is read from that cache and reports no health,
# so inside the restart window the typed words' own, older, copy was put in its place.
# A cached page says one thing of itself: whether it is these words' last complete copy.


def _keep_whole(redis: _FakeRedis, page: dict, *, life: int = 180) -> None:
    """What a complete answer leaves behind: the kept answer and the last complete copy."""
    redis.setex(_key(MEANT), life, json.dumps(page))
    redis.setex(sc_mod.search_last_good_cache_key(_key(MEANT)), life, json.dumps(page))


async def test_a_complete_answer_read_whole_from_the_cache_says_it_is_the_last_complete_copy(
    second_answer,
):
    redis = second_answer.redis
    _keep_whole(redis, _page())
    redis.now = 40.0
    assert await second_answer() == {
        "last_complete": True,
        "last_complete_seconds_left": 140,
    }


async def test_a_cached_page_that_is_not_the_last_complete_copy_says_nothing(
    second_answer,
):
    redis = second_answer.redis
    # A thin page under the kept key, the complete copy beside it.
    _keep_whole(redis, _page())
    redis.setex(_key(MEANT), 30, json.dumps(_page(market=False)))
    assert await second_answer() == {}
    # No copy at all.
    redis.store.pop(sc_mod.search_last_good_cache_key(_key(MEANT)))
    redis.setex(_key(MEANT), 180, json.dumps(_page()))
    assert await second_answer() == {}


async def test_a_copy_with_no_end_or_no_clock_says_nothing(second_answer, monkeypatch):
    redis = second_answer.redis
    _keep_whole(redis, _page())
    redis.ends.pop(sc_mod.search_last_good_cache_key(_key(MEANT)))  # kept for ever
    assert await second_answer() == {}
    _keep_whole(redis, _page())
    monkeypatch.setattr(
        _FakeRedis, "ttl", lambda self, key: (_ for _ in ()).throw(OSError())
    )
    assert await second_answer() == {}


def test_a_page_is_the_same_but_for_what_a_serve_refreshes_on_its_games():
    game = {"id": 7, "home_score": 1}
    one = {**_page(), "results": [game]}
    assert route._same_answer_but_for_live_games(
        one, {**_page(), "results": [{"id": 7, "home_score": 2}]}
    )
    assert not route._same_answer_but_for_live_games(
        one, {**_page(), "results": [{"id": 8}]}
    )
    assert not route._same_answer_but_for_live_games(
        one, {**_page(market=False), "results": [game]}
    )
    assert not route._same_answer_but_for_live_games(one, {**_page(), "results": []})


async def test_the_route_serving_its_last_complete_copy_says_so(
    second_answer, monkeypatch
):
    """The other way a second answer hands back its last complete copy: built inside the
    restart window, a stage lost, the copy served in the page's place."""
    redis = second_answer.redis
    redis.setex(
        sc_mod.search_last_good_cache_key(_key(MEANT)), 180, json.dumps(_page())
    )
    redis.now = 25.0

    async def window(*_args, **_kwargs):
        raise _QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(events_route, "_fetch_futures_window", window)
    for module in (events_route, route):
        if hasattr(module, "_search_worker_age_seconds"):
            monkeypatch.setattr(module, "_search_worker_age_seconds", lambda: 5.0)
    reported = await second_answer()
    assert "futures" in reported["degraded"]
    assert (reported["last_complete"], reported["last_complete_seconds_left"]) == (
        True,
        155,
    )
    # The copy it put back under its own words is read from the cache as what it is.
    assert (await second_answer())["last_complete"] is True
    # Outside the window, once that has run out, nothing is served in the page's place
    # and nothing is claimed.
    redis.now = 60.0
    for module in (events_route, route):
        if hasattr(module, "_search_worker_age_seconds"):
            monkeypatch.setattr(module, "_search_worker_age_seconds", lambda: 3600.0)
    assert "last_complete" not in await second_answer()


def test_a_copy_of_another_searchs_copy_lives_only_as_long_as_that_one(monkeypatch):
    redis = _FakeRedis()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: redis)
    monkeypatch.setattr(sc_mod, "search_response_cache_enabled", lambda: True)
    copy_key = sc_mod.search_last_good_cache_key(_key(TYPED))
    events_route._write_search_last_good_answer(_key(TYPED), _page(), seconds_left=40)
    assert redis.ttls[copy_key] == 40
    events_route._write_search_last_good_answer(_key(TYPED), _page(), seconds_left=500)
    assert redis.ttls[copy_key] == 180, "never longer than a copy's own life"
    # Not known, or nothing left: no copy is written, and the one there stands.
    for unknown in (None, 0, -2, True, "40"):
        redis.ttls[copy_key] = -99
        events_route._write_search_last_good_answer(
            _key(TYPED), _page(), seconds_left=unknown
        )
        assert redis.ttls[copy_key] == -99, unknown
    # Left out, the usual life.
    events_route._write_search_last_good_answer(_key(TYPED), _page())
    assert redis.ttls[copy_key] == 180


async def test_a_search_nobody_is_waiting_on_reports_to_nobody(second_answer):
    """Outside a retry there is nowhere to report, and the route does not make one."""
    assert route._search_typo_retry_health.get() is None
    await route.search_events(
        request=_request(),
        response=Response(),
        q=MEANT,
        sport=None,
        tags=None,
        page=1,
        per_page=25,
        days_back=30,
        include_upcoming=True,
        debug_timing=False,
        db=_EmptyDB(),
        current_user=None,
    )
    assert route._search_typo_retry_health.get() is None


async def test_the_route_reports_the_split_arm_that_ran_out_of_time(
    second_answer, monkeypatch
):
    async def window(
        db, window_query, candidates_in, tier1_arms, outcome_arm, deadline, **kw
    ):
        if kw.get("split_report") is not None:
            kw["split_report"]["state"] = "budget_exceeded"
        return [], "merged"

    monkeypatch.setattr(events_route, "_fetch_futures_window", window)
    reported = await second_answer()
    assert reported["futures_split_arm"] == "budget_exceeded"
    assert reported["futures_outcome_arm"] == "merged"


def test_the_route_reports_exactly_what_its_own_cache_rule_read():
    """POSITIONAL. What the second answer says of itself is, name for name, what the
    route handed `is_complete_search_answer` for that same answer: a report built from
    anything else could call complete an answer the route itself would not keep."""
    import ast
    import inspect
    import textwrap

    tree = ast.parse(textwrap.dedent(inspect.getsource(route.search_events)))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    rule = [
        c
        for c in calls
        if isinstance(c.func, ast.Name) and c.func.id == "is_complete_search_answer"
    ]
    report = [
        c
        for c in calls
        if isinstance(c.func, ast.Attribute)
        and c.func.attr == "update"
        and isinstance(c.func.value, ast.Name)
        and c.func.value.id == "_retry_health"
    ]
    assert len(rule) == 1 and len(report) == 1
    read = {k.arg: ast.dump(k.value) for k in rule[0].keywords}
    said = {k.arg: ast.dump(k.value) for k in report[0].keywords}
    listed = ast.dump(ast.parse("list(degraded)", mode="eval").body)
    assert said.pop("degraded") == listed and "Name(id='degraded'" in read.pop(
        "degraded"
    )
    assert said == read
    assert (
        rule[0].lineno < report[0].lineno
    ), "reported after the rule's own inputs are final"
