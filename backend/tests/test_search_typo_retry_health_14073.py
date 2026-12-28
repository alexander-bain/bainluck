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
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.store[key] = value
        self.ttls[key] = ttl
        return True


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
    async def cut_off(_db, _word, _deadline):
        return None

    async def nothing(_db, _word, _deadline):
        return [], False

    monkeypatch.setattr(route, "_search_typo_names", cut_off)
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
