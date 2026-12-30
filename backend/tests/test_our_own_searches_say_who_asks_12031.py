"""#12031: the search log is a record of what people looked for, not of our own checks.

`/api/events/search` keeps the text of a search and leaves out a caller that names itself.
Two of our own programs did not: the nightly check of the site (33 searches a night) and the
reader walk (37 searches, each asked two or three times). Both stood in the log as readers.

The real programs run here against a made-up site, and the site's own rule reads each request
they send. Nothing leaves this machine.
"""

from __future__ import annotations

import importlib
import importlib.util
import io
import json
from pathlib import Path

import httpx
import pytest
from starlette.requests import Request

from app.routes import events
from app.tasks import typeahead_warmer
from app.utils.agent_origin import ORIGIN_HEADER

# `from app.tasks import flow_sentinel` is the Celery task of that name, not the module.
flow_sentinel = importlib.import_module("app.tasks.flow_sentinel")

REPO = Path(__file__).resolve().parents[2]
WALK_PATH = REPO / "tools" / "reader_walk" / "walk.py"


def _as_the_site_sees_it(headers: dict[str, str]) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request(
        {"type": "http", "method": "GET", "path": "/api/events/search", "headers": raw, "query_string": b""}
    )


@pytest.fixture
def log(monkeypatch):
    """What the site would write into the search log, by its own recorder."""
    rows: list[str] = []
    monkeypatch.setattr(events, "_dispatch_search_log", lambda **kw: rows.append(kw["query"]))
    return rows


async def _nightly_check(monkeypatch) -> list[httpx.Request]:
    """One real run of the nightly check against a site that answers every read with `{}`."""
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        flow_sentinel.httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(answer), **kw),
    )
    monkeypatch.setattr(flow_sentinel, "_load_overrides", lambda: None)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)

    async def kept(**_kw):
        return {"durable": "ok", "volatile": "ok"}

    monkeypatch.setattr("app.services.durable_snapshots.publish_sentinel_evidence", kept)
    await flow_sentinel._run_flow_sentinel(file_issues=False)
    return sent


async def test_the_nightly_check_leaves_no_search_in_the_log(monkeypatch, log):
    sent = await _nightly_check(monkeypatch)
    searches = [r for r in sent if r.url.path == "/api/events/search"]
    assert len(searches) == (
        len(flow_sentinel.GOLD_SET)
        + len(flow_sentinel.GOLD_SET_TOP1)
        + len(flow_sentinel.GOLD_FAMILY)
    )

    for request in searches:
        events._record_search_query(
            {"results": []}, q=request.url.params["q"],
            request=_as_the_site_sees_it(dict(request.headers)), current_user=None,
        )
    assert log == []


async def test_every_request_of_the_nightly_check_says_who_asks(monkeypatch):
    sent = await _nightly_check(monkeypatch)
    assert {r.headers.get(ORIGIN_HEADER) for r in sent} == {"flow-sentinel"}


def test_the_reader_walk_leaves_no_search_in_the_log(monkeypatch, log):
    spec = importlib.util.spec_from_file_location("reader_walk_12031", WALK_PATH)
    walk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(walk)
    sent = []

    class Answer(io.BytesIO):
        status = 200

    def answer(request, timeout):
        sent.append(request)
        return Answer(json.dumps({"results": []}).encode())

    monkeypatch.setattr(walk.urllib.request, "urlopen", answer)
    status, _ms, _payload = walk.fetch("https://site.example", "/api/events/search?q=harbor+point")
    assert status == 200 and len(sent) == 1

    headers = {k: v for k, v in sent[0].header_items()}
    assert set(walk.ASKED_BY) == {ORIGIN_HEADER}
    events._record_search_query(
        {"results": []}, q="harbor point", request=_as_the_site_sees_it(headers), current_user=None,
    )
    assert log == []


@pytest.mark.parametrize("headers", [{}, {"x-session-id": "a-reader"}, {ORIGIN_HEADER: "user"}, {ORIGIN_HEADER: ""}])
def test_a_person_is_still_in_the_log(headers, log):
    events._record_search_query(
        {"results": []}, q="harbor point", request=_as_the_site_sees_it(headers), current_user=None,
    )
    assert log == ["harbor point"]


GOLD = typeahead_warmer.flow_sentinel_gold_terms()


@pytest.mark.parametrize(
    "searched, expected",
    [
        # Few people searched: theirs come first, the check's own terms fill the rest.
        (["harbor point", "river city"], ["harbor point", "river city", *GOLD[:6]]),
        # A term people searched is not warmed twice.
        ([GOLD[1]], [GOLD[1], GOLD[0], *GOLD[2:8]]),
        # Enough searches: nothing is added.
        ([f"search {i}" for i in range(8)], [f"search {i}" for i in range(8)]),
    ],
)
async def test_the_list_kept_ready_stays_eight_long(monkeypatch, searched, expected):
    """The log elects the list the suggestions keep ready, and it no longer holds the check's votes."""
    warmed: list[str] = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

    async def elected(_session, _limit):
        return list(searched), "db:search_query_logs:30d"

    async def warm(_sessions, head):
        warmed.extend(head)
        return []

    monkeypatch.setattr("app.tasks.base.get_task_session", Session)
    monkeypatch.setattr(typeahead_warmer, "resolve_head", elected)
    monkeypatch.setattr(typeahead_warmer, "_warm_head_concurrently", warm)
    monkeypatch.setattr(typeahead_warmer, "_acquire_run_lock", lambda: "token")
    monkeypatch.setattr(typeahead_warmer, "_release_run_lock", lambda _t: None)
    monkeypatch.setattr(typeahead_warmer, "_seconds_since_last_pass", lambda _now: None)
    monkeypatch.setattr(typeahead_warmer, "_record_pass_start", lambda _now: None)
    monkeypatch.setattr(typeahead_warmer, "_record_outcome", lambda _s: None)
    await typeahead_warmer._warm_typeahead()
    assert warmed == expected
