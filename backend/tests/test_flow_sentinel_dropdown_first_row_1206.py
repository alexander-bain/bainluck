"""#1206: every night the search dropdown is asked the family's own queries, and a ticket
is filed when one that used to lead with the right row leads with another."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

# The package's attribute of this name is the job; the module is what is tested.
fs = import_module("app.tasks.flow_sentinel")

PROBES = Path(__file__).resolve().parents[1] / "scripts/evals/search_gold_probes.json"


def _right_row(marker: str) -> dict:
    kind, _, wanted = marker.partition(":")
    if kind == "says":
        return {"type": "futures", "text": f"Who wins the {wanted.split('|')[0]}?"}
    return {
        "type": kind,
        fs._DROPDOWN_KEY_FIELD[kind]: f"{wanted}-2031",
        "text": "Harbor",
    }


WRONG = {"type": "team", "team_slug": "harbor-point", "text": "Harbor Point"}


class _Client:
    """Answers each query from a table. A missing query lists nothing; an exception is raised."""

    def __init__(self, first_rows: dict):
        self.first_rows, self.headers = first_rows, []

    async def get(self, path, params=None, headers=None):
        assert path == "/api/events/typeahead"
        self.headers.append(headers)
        row = self.first_rows.get(params["q"])
        if isinstance(row, Exception):
            raise row
        body = {"suggestions": [row, WRONG] if row else []}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)


@pytest.fixture
def last_run(monkeypatch):
    """The stored evidence of the run before; the test may replace it."""
    box = {"value": None}

    def read(key):
        assert key == "bainluck:flow_sentinel:last"
        return SimpleNamespace(ok=box["value"] is not None, value=box["value"])

    monkeypatch.setattr("app.utils.health_reads.read_json_key", read)
    return box


def _all_right() -> dict:
    return {q: _right_row(m) for q, m in fs.GOLD_DROPDOWN}


@pytest.mark.parametrize("query,marker", fs.GOLD_DROPDOWN)
def test_each_marker_takes_its_own_row_and_no_stranger(query, marker):
    assert fs.dropdown_row_matches(_right_row(marker), marker)
    assert not fs.dropdown_row_matches(WRONG, marker)
    assert not fs.dropdown_row_matches(None, marker)


@pytest.mark.parametrize(
    "query,row",
    [
        # What production once answered, from the comments of #1206.
        (
            "super bowl",
            {
                "type": "event_concept",
                "event_key": "event:awards:emmys",
                "text": "The Emmys",
            },
        ),
        (
            "world series",
            {
                "type": "event_concept",
                "event_key": "event:awards:emmys",
                "text": "The Emmys",
            },
        ),
        (
            "wwe",
            {
                "type": "event_concept",
                "event_key": "event:awards:emmys",
                "text": "The Emmys",
            },
        ),
        (
            "ai",
            {
                "type": "team",
                "team_slug": "1-fc-kaiserslautern",
                "text": "1. FC Kaiserslautern",
            },
        ),
        (
            "ipo",
            {
                "type": "team",
                "team_slug": "asteras-tripolis",
                "text": "Asteras Tripolis",
            },
        ),
        ("british open", {"type": "team", "team_slug": "brito", "text": "Brito"}),
        (
            "patriots",
            {
                "type": "team",
                "team_slug": "california-baptist",
                "text": "California Baptist",
            },
        ),
        (
            "bruins",
            {
                "type": "team",
                "team_slug": "belmont-bruins-ncaa",
                "text": "Belmont Bruins",
            },
        ),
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
    }
    approved |= {q for q, _, _ in fs.GOLD_SET_TOP1}
    queries = [q for q, _ in fs.GOLD_DROPDOWN]
    assert len(queries) == len(set(queries)) >= 30
    assert set(queries) <= approved
    assert all(2 <= len(q) <= 50 for q in queries)
    assert {m.partition(":")[0] for _, m in fs.GOLD_DROPDOWN} <= {
        "says",
        *fs._DROPDOWN_KEY_FIELD,
    }


@pytest.mark.asyncio
async def test_all_right_passes_and_asks_as_a_check_not_a_person(last_run):
    client = _Client(_all_right())
    result = await fs._run_search_gold_dropdown(client)
    assert fs.flow_outcome(result) == "pass"
    assert result["checked"] == result["evidence"]["right"] == len(fs.GOLD_DROPDOWN)
    assert {h["x-bainluck-origin"] for h in client.headers} == {"flow-sentinel"}


@pytest.mark.asyncio
async def test_a_query_that_was_never_right_is_shown_and_not_filed(last_run):
    result = await fs._run_search_gold_dropdown(_Client({**_all_right(), "fed": WRONG}))
    assert fs.flow_outcome(result) == "pass"
    assert result["evidence"]["never_right_yet"] == ["fed -> team: Harbor Point"]


@pytest.mark.asyncio
async def test_a_query_that_was_right_is_filed_until_it_is_right_again(last_run):
    async def night(rows):
        result = await fs._run_search_gold_dropdown(_Client(rows))
        last_run["value"] = json.loads(
            json.dumps({"flows": [{"flow": "other"}, result]})
        )
        return result

    broken = {**_all_right(), "fed": WRONG}
    assert fs.flow_outcome(await night(_all_right())) == "pass"
    for _ in range(2):  # the second broken night must not count as the new normal
        result = await night(broken)
        assert fs.flow_outcome(result) == "fail"
        assert [f["query"] for f in result["failures"]] == ["fed"]
        assert "team: Harbor Point" in result["failures"][0]["detail"]
    assert fs.flow_outcome(await night(_all_right())) == "pass"


@pytest.mark.asyncio
async def test_an_empty_list_is_a_miss_for_a_team_and_not_for_a_market(last_run):
    await _remember_all_right(last_run)
    rows = {q: r for q, r in _all_right().items() if q not in ("pats", "wwe")}
    result = await fs._run_search_gold_dropdown(_Client(rows))
    assert [f["query"] for f in result["failures"]] == ["pats"]


@pytest.mark.asyncio
async def test_a_failed_request_is_no_answer_and_no_wrong_answer(last_run):
    await _remember_all_right(last_run)
    down = httpx.ConnectError("503")
    some = await fs._run_search_gold_dropdown(_Client({**_all_right(), "pats": down}))
    assert fs.flow_outcome(some) == "pass"
    assert some["evidence"]["errors"] == ["pats"]
    assert some["checked"] == len(fs.GOLD_DROPDOWN) - 1
    none = await fs._run_search_gold_dropdown(
        _Client({q: down for q, _ in fs.GOLD_DROPDOWN})
    )
    assert fs.flow_outcome(none) == "unknown"


@pytest.mark.parametrize(
    "stored", [{}, {"flows": None}, {"flows": ["x", {"flow": "search_gold_dropdown"}]}]
)
def test_a_broken_or_missing_history_files_nothing(last_run, stored):
    last_run["value"] = stored
    assert fs._dropdown_queries_right_before() == set()


def test_the_flow_runs_every_night_and_has_a_ticket_of_its_own():
    source = Path(fs.__file__).read_text()
    assert '("search_gold_dropdown", _run_search_gold_dropdown),' in source
    assert fs._FLOW_AREA_LABELS["search_gold_dropdown"] == "area:search"
    assert "search_gold_dropdown" in fs._FLOW_TITLES


async def _remember_all_right(last_run):
    result = await fs._run_search_gold_dropdown(_Client(_all_right()))
    last_run["value"] = {"flows": [result]}
