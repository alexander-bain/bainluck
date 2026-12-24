"""#1206: every night the search dropdown is asked the family's own queries, and a ticket
is filed when a search box that used to lead with the right row leads with another one.
"""

from __future__ import annotations

import asyncio
import json
import math
from contextlib import asynccontextmanager
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.utils.search_box_rows import APP, PHONE_WEB, WIDE_WEB

# The package's attribute of this name is the job; the module is what is tested.
fs = import_module("app.tasks.flow_sentinel")

ROOT = Path(__file__).resolve().parents[2]
PROBES = ROOT / "backend/scripts/evals/search_gold_probes.json"
SHARED = ROOT / "contracts/search_box_first_row.json"
FLOW = "search_gold_dropdown"
WRONG = {"type": "event", "event_id": 5, "text": "Harbor Point at Larkmoor"}
DOWN = httpx.ConnectError("503")


def _right_row(marker: str) -> dict:
    kind, _, wanted = marker.partition(":")
    if kind == "says":
        return {"type": "futures", "text": f"Who wins the {wanted.split('|')[0]}?"}
    row = {
        "type": kind,
        fs._DROPDOWN_KEY_FIELD[kind]: f"{wanted}-2031",
        "text": "Harbor",
    }
    return {**row, "query_names_team": True} if kind == "team" else row


def _collection(name: str) -> dict:
    slug = "harbor-week-3"
    to = {"kind": "container", "slug": slug, "web": f"/containers/{slug}"}
    return {
        "id": 3,
        "revision": 1,
        "state": "published",
        "slug": slug,
        "name": name,
        "game_count": 0,
        "question_count": 1,
        "destination": to,
    }


def _site(
    change: dict | None = None, collection: str | None = None, reverse=False
) -> dict:
    """What the made-up site answers, by query: the right row, then a stranger."""
    site = {}
    for query, marker in fs.GOLD_DROPDOWN:
        rows = [_right_row(marker), WRONG]
        site[query] = {"suggestions": rows[::-1] if reverse else rows}
        if collection:
            site[query]["collections"] = [_collection(collection)]
    for query, answer in (change or {}).items():
        site[query] = {"suggestions": [answer, WRONG]} if answer is WRONG else answer
    return site


EMPTY = {"suggestions": []}
ALL_DOWN = {query: DOWN for query, _ in fs.GOLD_DROPDOWN}


class _Client:
    """Answers each query from a table; an exception in it is raised."""

    def __init__(self, site: dict):
        self.site = site

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def get(self, path, params):
        assert path == "/api/events/typeahead"
        answer = self.site[params["q"]]
        if isinstance(answer, Exception):
            raise answer
        if answer == "hangs":
            await asyncio.sleep(3600)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: answer)


@pytest.fixture
def job(monkeypatch):
    """The whole nightly job, with its other checks passing. What one night stores is what
    the next night reads, and ``ticket`` is what it did with this check's ticket."""
    state = SimpleNamespace(stored={"flows": [], "errors": []}, ticket="none", reads=[])

    def _passes(name):
        async def run(*_args):
            return {
                "flow": name,
                "checked": 1,
                "passed": True,
                "failures": [],
                "evidence": {},
            }

        return run

    for name in [n for n in vars(fs) if n.startswith("_run_")]:
        if name not in ("_run_flow_sentinel", "_run_search_gold_dropdown"):
            monkeypatch.setattr(fs, name, _passes(name))

    @asynccontextmanager
    async def session():
        yield None

    async def read(_db, *, identity, redis_key):
        assert (identity, redis_key) == ("sentinel:flow", "bainluck:flow_sentinel:last")
        stored = state.reads.pop(0) if state.reads else state.stored
        if isinstance(stored, Exception):
            raise stored
        return stored

    async def publish(*, stats, **_):
        state.stored = json.loads(json.dumps(stats, default=str))
        return {"durable": "ok", "volatile": "ok"}

    def reconcile(*, red, fingerprint, **_):
        if fingerprint == fs.flow_fingerprint(FLOW) and (red or state.ticket == "open"):
            state.ticket = "open" if red else "closed"
        return {"action": "filed" if red else "resolved"}

    monkeypatch.setattr(fs, "_load_overrides", lambda: None)  # reads Redis
    monkeypatch.setattr("app.tasks.base.get_task_session", session)
    monkeypatch.setattr("app.services.durable_snapshots.read_sentinel_evidence", read)
    monkeypatch.setattr(
        "app.services.durable_snapshots.publish_sentinel_evidence", publish
    )
    monkeypatch.setattr("app.tasks.sentinel_filing.list_open_alert_issues", lambda: [])
    monkeypatch.setattr("app.tasks.sentinel_filing.reconcile_issue", reconcile)

    async def night(site: dict) -> dict:
        monkeypatch.setattr(fs.httpx, "AsyncClient", lambda **_: _Client(site))
        stats = await fs._run_flow_sentinel()
        return next(f for f in stats["flows"] if f["flow"] == FLOW)

    state.night = night
    return state


def _lost(result: dict) -> list[str]:
    return [f["query"] for f in result["failures"]]


# --- the marker of each query -------------------------------------------------------------


@pytest.mark.parametrize("query,marker", fs.GOLD_DROPDOWN)
def test_each_marker_takes_its_own_row_and_no_stranger(query, marker):
    assert fs.dropdown_row_matches(_right_row(marker), marker)
    assert not fs.dropdown_row_matches(WRONG, marker)
    assert not fs.dropdown_row_matches(None, marker)
    # A collection that holds the words may stand in for a market, never for a named page.
    named = {"type": "hub", "text": f"All about {query}", "href": "/containers/a"}
    assert fs.dropdown_row_matches(named, marker) is marker.startswith("says:")


def _concept(key: str, text: str) -> dict:
    return {"type": "event_concept", "event_key": key, "text": text}


def _team(slug: str, text: str) -> dict:
    return {"type": "team", "team_slug": slug, "text": text}


@pytest.mark.parametrize(
    "query,row",
    [
        # What production once answered, from the comments of #1206.
        ("super bowl", _concept("event:awards:emmys", "The Emmys")),
        ("world series", _concept("event:awards:emmys", "The Emmys")),
        ("wwe", _concept("event:awards:emmys", "The Emmys")),
        ("ai", _team("1-fc-kaiserslautern", "1. FC Kaiserslautern")),
        ("ipo", _team("asteras-tripolis", "Asteras Tripolis")),
        ("british open", _team("brito", "Brito")),
        ("patriots", _team("california-baptist", "California Baptist")),
        ("bruins", _team("belmont-bruins-ncaa", "Belmont Bruins")),
        (
            "president",
            {"type": "futures", "text": "Uni-President Lions vs Harbor Bears"},
        ),
        ("president", {"type": "event", "text": "Harbor Bears at Uni-President Lions"}),
    ],
)
def test_the_misses_that_were_found_by_hand_are_misses_here(query, row):
    assert not fs.dropdown_row_matches(row, dict(fs.GOLD_DROPDOWN)[query])


def test_the_list_is_the_owners_and_can_be_asked():
    approved = {
        p["presentation"]["query"].lower()
        for p in json.loads(PROBES.read_text())["probes"]
    } | {q for q, _, _ in fs.GOLD_SET_TOP1}
    queries = [q for q, _ in fs.GOLD_DROPDOWN]
    assert len(queries) == len(set(queries)) >= 30
    assert set(queries) <= approved
    assert all(2 <= len(q) <= 50 for q in queries)
    kinds = {m.partition(":")[0] for _, m in fs.GOLD_DROPDOWN}
    assert kinds <= {"says", *fs._DROPDOWN_KEY_FIELD}
    # The website's test holds that its own table of words matches none of these.
    assert json.loads(SHARED.read_text())["nightly_queries"] == queries


# --- night after night: what happens to the ticket ----------------------------------------

RIGHT, FED, TIMES_OUT = _site(), _site({"fed": WRONG}), _site({"fed": DOWN})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "nights",
    [
        # The two of the review of 012a6de9a9.
        [
            (RIGHT, "none"),
            (FED, "open"),
            (FED, "open"),
            (TIMES_OUT, "open"),
            (FED, "open"),
        ],
        [(RIGHT, "none"), (ALL_DOWN, "none"), (FED, "open")],
        # Only the right row, seen again for the same query, closes it.
        [
            (RIGHT, "none"),
            (FED, "open"),
            (ALL_DOWN, "open"),
            (TIMES_OUT, "open"),
            (RIGHT, "closed"),
        ],
        # An empty list does not say that the wrong row is gone, for a market's word.
        [
            (RIGHT, "none"),
            (FED, "open"),
            (_site({"fed": EMPTY}), "open"),
            (RIGHT, "closed"),
        ],
        # An answer that names a lost part is no answer.
        [
            (RIGHT, "none"),
            (FED, "open"),
            (_site({"fed": {**RIGHT["fed"], "degraded": ["futures"]}}), "open"),
            (RIGHT, "closed"),
        ],
        # Two lost: one is right again and the other gives no answer, then is still wrong.
        [
            (RIGHT, "none"),
            (_site({"fed": WRONG, "pats": WRONG}), "open"),
            (_site({"fed": DOWN}), "open"),
            (FED, "open"),
            (RIGHT, "closed"),
        ],
        # Never right: no ticket. Right once: from then on.
        [(FED, "none"), (FED, "none"), (RIGHT, "none"), (FED, "open")],
        [
            (ALL_DOWN, "none"),
            (FED, "none"),
            (RIGHT, "none"),
            (ALL_DOWN, "none"),
            (FED, "open"),
        ],
        # An empty list: a miss for a team, no miss for a market that no venue lists today.
        [(RIGHT, "none"), (_site({"pats": EMPTY}), "open")],
        [
            (RIGHT, "none"),
            (_site({"wwe": EMPTY}), "none"),
            (_site({"wwe": WRONG}), "open"),
        ],
    ],
)
async def test_the_ticket_night_after_night(job, nights):
    for number, (site, ticket) in enumerate(nights, 1):
        await job.night(site)
        assert job.ticket == ticket, f"night {number}"


@pytest.mark.asyncio
async def test_what_each_night_says_about_itself(job):
    size = len(fs.GOLD_DROPDOWN)
    result = await job.night(RIGHT)
    assert (fs.flow_outcome(result), result["checked"]) == ("pass", size)
    assert result["evidence"]["right"] == {APP: size, PHONE_WEB: size, WIDE_WEB: size}

    result = await job.night(FED)
    assert (fs.flow_outcome(result), _lost(result)) == ("fail", ["fed"])
    assert result["failures"][0]["detail"] == (
        "typing 'fed' now leads with event: Harbor Point at Larkmoor in the app (the server's "
        "own list) and on the phone website and on the wide website; expected says:fed"
    )

    result = await job.night(TIMES_OUT)
    assert (fs.flow_outcome(result), result["checked"]) == ("unknown", size - 1)
    assert result["evidence"]["no_answer"] == ["fed"]
    assert len(result["evidence"]["not_settled_tonight"]) == 3

    # A lost row without an answer stays in the ticket beside one that is lost tonight.
    result = await job.night(_site({"fed": DOWN, "pats": WRONG}))
    assert _lost(result) == ["pats", "fed"]
    assert "(on its last answer; none tonight)" in result["failures"][1]["detail"]

    result = await job.night(ALL_DOWN)
    assert (fs.flow_outcome(result), result["checked"]) == ("unknown", 0)


@pytest.mark.asyncio
async def test_a_query_that_was_never_right_is_shown_and_not_filed(job):
    result = await job.night(FED)
    assert fs.flow_outcome(result) == "pass"
    shown = result["evidence"]["never_right_yet"]
    assert len(shown) == 3 and all("Harbor Point" in line for line in shown)


# --- the memory that cannot be read -------------------------------------------------------

TORN = [
    None,
    {},
    {"flows": None},
    {"flows": [{"flow": FLOW, "evidence": {"crash": "x"}}]},
    {"flows": [{"flow": "other"}], "errors": [{"deadline": "stopped before x"}]},
    ConnectionError("the database is away"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("torn", TORN, ids=str)
@pytest.mark.parametrize("site", [FED, TIMES_OUT], ids=["still wrong", "no answer"])
async def test_without_the_memory_no_ticket_is_opened_or_closed(job, torn, site):
    for ticket in ("open", "none"):
        await job.night(RIGHT)
        await job.night(FED)
        job.ticket, job.reads = ticket, [torn, torn]
        assert fs.flow_outcome(await job.night(site)) == "unknown"
        assert job.ticket == ticket
        await job.night(RIGHT)  # the right row settles it
        assert job.ticket == ("closed" if ticket == "open" else "none")


@pytest.mark.asyncio
async def test_a_memory_that_is_back_after_the_answers_is_used(job):
    await job.night(RIGHT)
    job.reads = [ConnectionError("the database is away")]
    await job.night(FED)
    assert job.ticket == "open"


def _stored_rows(job) -> list[dict]:
    mine = next(f for f in job.stored["flows"] if f["flow"] == FLOW)
    return mine["evidence"]["per_entity"]


def _drop_box(row, box):
    del row["boxes"][box]


def _drop_all_boxes(row, _box):
    row["boxes"] = None


def _drop_past(row, box):
    del row["boxes"][box]["was_right"]


def _drop_present(row, box):
    del row["boxes"][box]["right"]


def _blank_present(row, box):
    row["boxes"][box]["right"] = None  # was right once, and says nothing of now


def _garble(row, box):
    row["boxes"][box] = "x"


@pytest.mark.asyncio
@pytest.mark.parametrize("box", [APP, PHONE_WEB, WIDE_WEB])
@pytest.mark.parametrize(
    "damage",
    [_drop_box, _drop_all_boxes, _drop_past, _drop_present, _blank_present, _garble],
)
async def test_a_box_that_the_last_report_lost_is_not_known(job, damage, box):
    """The review's case: the failing box alone is missing from the report, its query then
    times out, and the wrong row comes back."""
    lost_in = {
        APP: _site({"fed": {"suggestions": [WRONG], "degraded": ["collections"]}}),
        PHONE_WEB: _site(
            {"pats": {**RIGHT["pats"], "collections": [_collection("A")]}}
        ),
        WIDE_WEB: FED,
    }[box]
    query = "pats" if box == PHONE_WEB else "fed"
    await job.night(RIGHT)
    await job.night(lost_in)
    assert job.ticket == "open"
    damage(next(r for r in _stored_rows(job) if r["query"] == query), box)
    for site in (_site({query: DOWN}), lost_in, lost_in, _site({query: DOWN})):
        await job.night(site)
        assert job.ticket == "open"
    await job.night(RIGHT)
    assert job.ticket == "closed"


@pytest.mark.asyncio
async def test_a_query_that_the_last_report_lost_is_not_known(job):
    await job.night(RIGHT)
    await job.night(FED)
    rows = _stored_rows(job)
    rows.remove(next(r for r in rows if r["query"] == "fed"))
    for site in (TIMES_OUT, FED):
        assert fs.flow_outcome(await job.night(site)) == "unknown"
        assert job.ticket == "open"
    await job.night(RIGHT)
    assert job.ticket == "closed"


@pytest.mark.asyncio
async def test_a_query_that_is_new_in_the_list_has_no_past(job, monkeypatch):
    """So a first row that is wrong from its first night does not hold the check."""
    whole_list = fs.GOLD_DROPDOWN
    monkeypatch.setattr(
        fs, "GOLD_DROPDOWN", tuple(row for row in whole_list if row[0] != "fed")
    )
    await job.night(RIGHT)
    monkeypatch.setattr(fs, "GOLD_DROPDOWN", whole_list)
    result = await job.night(FED)
    assert fs.flow_outcome(result) == "pass"
    assert len(result["evidence"]["never_right_yet"]) == 3


# --- three search boxes, three first rows -------------------------------------------------

TEAMS = [q for q, m in fs.GOLD_DROPDOWN if m.startswith("team:")]
MARKETS = [q for q, m in fs.GOLD_DROPDOWN if m.startswith("says:")]
STRANGER = "Harbor week 3"


def _boxes_lost(result: dict) -> dict[str, int]:
    rows = result["evidence"]["per_entity"]
    return {box: sum(fs._is_lost(r["boxes"][box]) for r in rows) for box in fs.BOXES}


@pytest.mark.asyncio
async def test_a_collection_in_front_is_seen_where_it_stands_in_front(job):
    """The review's own case: 34 first taps change on the phone website, 26 on the wide one."""
    size = len(fs.GOLD_DROPDOWN)
    await job.night(RIGHT)
    result = await job.night(_site(collection=STRANGER))
    assert _boxes_lost(result) == {APP: 0, PHONE_WEB: size, WIDE_WEB: size - len(TEAMS)}
    assert (size, len(TEAMS)) == (34, 8)
    detail = {f["query"]: f["detail"] for f in result["failures"]}
    assert detail["fed"] == (
        "typing 'fed' now leads with hub: Harbor week 3 on the phone website and on "
        "the wide website; expected says:fed"
    )
    assert "wide website" not in detail["pats"] and "in the app" not in detail["pats"]
    assert job.ticket == "open"
    await job.night(RIGHT)  # withdrawn
    assert job.ticket == "closed"


@pytest.mark.asyncio
async def test_the_servers_order_alone_is_the_app_alone(job):
    """With a collection in front, turning the server's list around changes no first row of
    the phone website; the wide one still puts the eight named teams first."""
    await job.night(_site(collection=STRANGER))
    result = await job.night(_site(collection=STRANGER, reverse=True))
    assert _boxes_lost(result) == {
        APP: len(fs.GOLD_DROPDOWN),
        PHONE_WEB: 0,
        WIDE_WEB: 0,
    }
    assert all("website" not in f["detail"] for f in result["failures"])


@pytest.mark.asyncio
async def test_a_collection_about_the_typed_word_is_right_for_a_market(job):
    await job.night(RIGHT)
    words = {
        q: {**RIGHT[q], "collections": [_collection(f"The week: {q}, NBA")]}
        for q in RIGHT
    }
    result = await job.night(words)
    assert set(_lost(result)).isdisjoint(MARKETS)
    assert len(_lost(result)) == len(fs.GOLD_DROPDOWN) - len(MARKETS)


@pytest.mark.asyncio
async def test_without_the_collections_the_website_is_not_judged(job):
    await job.night(RIGHT)
    await job.night(_site(collection=STRANGER))
    partial = {q: {**RIGHT[q], "degraded": ["collections"]} for q in RIGHT}
    result = await job.night(partial)
    assert (fs.flow_outcome(result), job.ticket) == ("unknown", "open")
    assert result["evidence"]["right"] == {APP: 34, PHONE_WEB: 0, WIDE_WEB: 0}


# --- the job around it --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_silent_search_is_no_answer_and_does_not_hold_the_night(
    job, monkeypatch
):
    monkeypatch.setattr(fs, "DROPDOWN_TIMEOUT_S", 0.02)
    result = await job.night(_site({"fed": "hangs"}))
    assert result["evidence"]["no_answer"] == ["fed"]


def test_a_silent_search_leaves_the_other_checks_a_third_of_the_night():
    def rounds(queries: int) -> int:
        return math.ceil(queries / fs.SEARCH_CONCURRENCY)

    before = rounds(len(fs.GOLD_SET) + 1) + rounds(len(fs.GOLD_SET_TOP1))
    here = rounds(len(fs.GOLD_DROPDOWN)) * fs.DROPDOWN_TIMEOUT_S
    deadline = fs._run_flow_sentinel.__defaults__[-1]
    assert before * fs.HTTP_TIMEOUT + here <= deadline * 2 / 3


def test_the_flow_runs_every_night_and_has_a_ticket_of_its_own():
    source = Path(fs.__file__).read_text()
    assert '("search_gold_dropdown", _run_search_gold_dropdown),' in source
    assert fs._FLOW_AREA_LABELS[FLOW] == "area:search"
    assert FLOW in fs._FLOW_TITLES
