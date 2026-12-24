"""#15227: the tools a person runs by hand read the venue's new trade list, and an error is
never "no trades".

The venue retired the first list: 410 for every market. The evidence repair, the ladder book
pull and the retention probe still asked it.
"""

import ast
import importlib.util
import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.tasks import repair_polymarket_evidence as repair_tool
from app.utils.polymarket_evidence import (
    PM_ADDRESSABLE_FROM,
    PMEvidence,
    classify_pm_evidence,
)
from app.utils.polymarket_fills import Fill, FillPage, FillsUnavailable, read_fills

BACKEND = Path(__file__).resolve().parents[1]
CAPTURED = json.loads((BACKEND / "tests/fixtures/polymarket_v2_trades_14516.json").read_text())
MARKET = CAPTURED["data"][0]["condition_id"]


def _client(answer):
    """A venue that answers with ``answer(request)``; both hosts, no network."""
    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


def _raise(error):
    def answer(_request):
        raise error

    return answer


async def test_the_captured_page_is_read():
    asked = []

    def venue(request):
        asked.append(str(request.url))
        return httpx.Response(200, json=CAPTURED)

    async with _client(venue) as client:
        page = await read_fills(client, MARKET)
    assert page == FillPage([Fill(1790000004.0, 0.59), Fill(1790000002.0, 8.904762)], False)
    assert asked == [f"https://data-api.polymarket.com/v2/trades?condition={MARKET}&limit=100"]


OLD_ROW = {"conditionId": MARKET, "asset": "1", "timestamp": 1790000004, "size": 2}
UNREADABLE = {
    "retired": lambda r: httpx.Response(410, json={"error": "gone, use /v2/"}),
    "rate limit": lambda r: httpx.Response(429),
    "venue down": lambda r: httpx.Response(503),
    "too slow": _raise(httpx.ReadTimeout("made up")),
    "no connection": _raise(httpx.ConnectError("made up")),
    "not json": lambda r: httpx.Response(200, text="<html>"),
    "a bare list, as the first version sent": lambda r: httpx.Response(200, json=[]),
    "rows with other names": lambda r: httpx.Response(200, json={"data": [OLD_ROW]}),
    "rows of another market": lambda r: httpx.Response(
        200, json={"data": [dict(CAPTURED["data"][0], condition_id="0xother")]}
    ),
    "rows without a time": lambda r: httpx.Response(
        200, json={"data": [dict(CAPTURED["data"][0], timestamp=None)]}
    ),
}


@pytest.mark.parametrize("answer", UNREADABLE.values(), ids=UNREADABLE.keys())
async def test_anything_else_is_a_failure_with_a_reason(answer):
    async with _client(answer) as client:
        with pytest.raises(FillsUnavailable) as failure:
            await read_fills(client, MARKET)
    assert str(failure.value)


async def test_an_empty_list_is_the_one_no_trades():
    async with _client(lambda r: httpx.Response(200, json={"data": []})) as client:
        assert await read_fills(client, MARKET) == FillPage([], False)


async def test_one_bad_row_does_not_hide_the_others_and_a_full_page_says_so():
    rows = [CAPTURED["data"][0]] * 99 + [OLD_ROW]
    async with _client(lambda r: httpx.Response(200, json={"data": rows})) as client:
        page = await read_fills(client, MARKET)
    assert len(page.fills) == 99 and page.full is True


# ---- the evidence repair ----


@pytest.mark.parametrize(
    ("exists", "trades", "verdict"),
    [
        (200, httpx.Response(200, json=CAPTURED), PMEvidence.TRADED),
        (200, httpx.Response(200, json={"data": []}), PMEvidence.CONFIRMED_ZERO),
        (200, httpx.Response(410), PMEvidence.INDETERMINATE),
        (200, httpx.Response(200, json={"data": [OLD_ROW]}), PMEvidence.INDETERMINATE),
        (404, None, PMEvidence.UNADDRESSABLE),
    ],
)
async def test_the_repair_asks_the_new_list(monkeypatch, exists, trades, verdict):
    monkeypatch.setattr(repair_tool, "VENUE_PAUSE", 0)

    def venue(request):
        if request.url.host == "clob.polymarket.com":
            return httpx.Response(exists)
        assert request.url.path == "/v2/trades"
        return trades

    async with _client(venue) as client:
        status, fills = await repair_tool._probe_market(client, MARKET)
    assert classify_pm_evidence(clob_status=status, trades=fills) is verdict


async def test_the_repair_writes_nothing_before_the_boundary_is_measured_on_the_new_list():
    # No session: a refused apply must not even look at the database.
    out = await repair_tool.repair(None, apply=True)
    assert out["applied"] is False and out["success"] is False
    assert "probe_polymarket_retention.py" in out["verdict"]


# ---- the two scripts ----


@pytest.fixture
def script(monkeypatch):
    def load(name):
        spec = importlib.util.spec_from_file_location(name, BACKEND / "scripts" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)
        return module

    return load


def _reader(answers):
    def read(condition_id):
        answer = answers[condition_id]
        if isinstance(answer, Exception):
            raise answer
        return FillPage(answer, False)

    return read


@pytest.mark.parametrize("broken", [True, False])
def test_the_ladder_pull_names_a_tape_it_could_not_read(script, monkeypatch, tmp_path, broken):
    pull = script("pull_ladder_books")
    now = 1_790_000_000.0
    monkeypatch.setattr(pull.time, "time", lambda: now)
    monkeypatch.setattr(pull, "fetch_live", lambda ids: {})
    answers = {
        "0xsold": [Fill(now - 90_000, 1.0), Fill(now - 7_200, 2.0)],
        "0xquiet": [],
        "0xbroken": FillsUnavailable("the venue answered 410") if broken else [],
    }
    monkeypatch.setattr(pull, "read_fills_now", _reader(answers))
    ids, out = tmp_path / "ids.json", tmp_path / "out.json"
    ids.write_text(json.dumps({key: {} for key in [*answers, "_meta"]}))
    monkeypatch.setattr(
        pull.sys,
        "argv",
        ["pull", "--condition-ids-from", str(ids), "--out", str(out), "--no-stored"],
    )
    assert pull.main() == (1 if broken else 0)
    saved = json.loads(out.read_text())
    sold, quiet = saved["0xsold"], saved["0xquiet"]
    assert (sold["trades_sampled"], sold["trades_in_24h"], sold["newest_trade_age_h"]) == (2, 1, 2)
    assert (quiet["trades_sampled"], quiet["newest_trade_age_h"]) == (0, None)
    assert ("trades_sampled" in saved["0xbroken"]) is not broken
    assert saved["_meta"]["tape_failed"] == (
        {"0xbroken": "the venue answered 410"} if broken else {}
    )


def _probe(script, monkeypatch, *, fails=(), quiet=()):
    """The retention probe over its own specimens, as they read when it was first run."""
    probe = script("probe_polymarket_retention")
    when = {cid: date.fromisoformat(day) for day, cid in [*probe.SPECIMENS, probe.CONTROL]}
    monkeypatch.setattr(
        probe,
        "_get",
        lambda url: (200 if when[url.rsplit("/", 1)[1]] >= PM_ADDRESSABLE_FROM else 404, ""),
    )
    monkeypatch.setattr(
        probe,
        "read_fills_now",
        _reader(
            {
                cid: (
                    FillsUnavailable("the venue answered 410")
                    if str(day) in fails
                    else [] if str(day) in quiet else [Fill(1.0, 1.0)]
                )
                for cid, day in when.items()
            }
        ),
    )
    monkeypatch.setattr(probe.sys, "argv", ["probe", "--skip-offset"])
    return probe.main()


def test_the_probe_holds_and_says_what_to_save(script, monkeypatch, capsys):
    assert _probe(script, monkeypatch) == 0
    said = capsys.readouterr().out
    assert "All bounds hold" in said and "PM_BOUNDARY_TRADE_LIST = PM_TRADE_LIST" in said


def test_a_list_that_may_not_reach_back_does_not_open_the_repair(script, monkeypatch, capsys):
    """Only the control shows trades; every older market that exists answers with an empty list."""
    quiet = {"2023-11-03", "2023-11-05", "2024-02-11", "2025-01-03"}
    assert _probe(script, monkeypatch, quiet=quiet) == 2
    said = capsys.readouterr().out
    assert "Do not save this run" in said and "can write after that" not in said


def test_a_specimen_nobody_could_read_does_not_move_the_boundary(script, monkeypatch, capsys):
    assert _probe(script, monkeypatch, fails={str(PM_ADDRESSABLE_FROM)}) == 2
    said = capsys.readouterr().out
    assert "Nothing was measured" in said and "BOUNDS MOVED" not in said


@pytest.mark.parametrize("control", ["fails", "quiet"])
def test_a_control_without_its_trades_stops_the_probe(script, monkeypatch, capsys, control):
    assert _probe(script, monkeypatch, **{control: {"2026-08-09"}}) == 2
    assert "BOUNDS MOVED" not in capsys.readouterr().out


# ---- the class ----

#: ``/trades`` at the end of a path, unless it is the new list or the other venue's.
RETIRED = re.compile(r"(?<!/v2)(?<!/markets)/trades(?=\?|/|$)")


def _built_in_code(path: Path) -> list[str]:
    """String constants of a file that speaks of trades, its docstrings left out."""
    source = path.read_text(encoding="utf-8")
    if "/trades" not in source:
        return []
    tree = ast.parse(source)
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in prose
    ]


def test_nothing_on_the_server_builds_the_retired_address():
    files = [p for folder in ("app", "scripts") for p in (BACKEND / folder).rglob("*.py")]
    built = {p: _built_in_code(p) for p in files}
    retired = {
        str(p.relative_to(BACKEND))
        for p, texts in built.items()
        for t in texts
        if RETIRED.search(t)
    }
    assert retired == set()
    # And the new one is asked for in one place.
    new = [
        str(p.relative_to(BACKEND))
        for p, texts in built.items()
        for t in texts
        if t == "/v2/trades"
    ]
    assert new == ["app/services/polymarket_api.py"]


@pytest.mark.parametrize(
    ("text", "old"),
    [
        ("https://data-api.polymarket.com/trades", True),
        ("/trades?market=", True),
        ("https://data-api.polymarket.com/v2/trades", False),
        ("/markets/trades", False),
        (" /trades=", False),
    ],
)
def test_the_guard_knows_the_two_lists_apart(text, old):
    assert bool(RETIRED.search(text)) is old
