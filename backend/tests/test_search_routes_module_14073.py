"""The Search routes live in ``routes/search.py`` and answer where they always did (#14073).

They moved out of ``routes/events.py`` byte for byte. What must not have moved: the five
addresses, the old import paths, and what a test's patch on ``app.routes.events`` reaches.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from app.main import app
from app.routes import events, search
from tests import events_search_patches

BACKEND = Path(__file__).resolve().parents[1]
ADDRESSES = {
    "/api/events/search": "search_events",
    "/api/events/typeahead": "typeahead_search",
    "/api/events/search/trending": "get_trending_searches",
    "/api/events/search/completions": "get_search_completions",
    "/api/events/search-suggestions": "search_suggestions",
}


def _served():
    return [(route.path, route.endpoint) for route in app.routes if hasattr(route, "endpoint")]


def test_the_five_addresses_are_served_from_the_new_module():
    served = {path: endpoint for path, endpoint in _served() if path in ADDRESSES}
    assert {path: endpoint.__name__ for path, endpoint in served.items()} == ADDRESSES
    assert {endpoint.__module__ for endpoint in served.values()} == {"app.routes.search"}
    assert len([path for path, _ in _served() if path in ADDRESSES]) == len(ADDRESSES)


def test_search_is_matched_before_an_event_id():
    """``/api/events/{event_id}`` would read "search" as an id. The order of mounting decides."""
    paths = [path for path, _ in _served()]
    event_id = paths.index("/api/events/{event_id}")
    assert all(paths.index(path) < event_id for path in ADDRESSES)


def test_the_old_names_still_resolve_on_the_events_module():
    assert search.OLD_NAMES_ON_EVENTS
    for name in search.OLD_NAMES_ON_EVENTS:
        assert getattr(events, name) is getattr(search, name), name
    assert events.router is not search.router


def test_no_route_was_left_behind_or_copied():
    """Each of the five is defined once, in the new module."""
    defined = {
        module: {
            node.name
            for node in ast.parse((BACKEND / "app" / "routes" / f"{module}.py").read_text()).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        for module in ("events", "search")
    }
    assert set(ADDRESSES.values()) <= defined["search"]
    assert not set(ADDRESSES.values()) & defined["events"]
    assert not defined["events"] & defined["search"]


def test_the_events_module_imports_search_as_its_last_statement():
    """Sooner, and a helper the Search module imports by name would not exist yet."""
    last = ast.parse((BACKEND / "app" / "routes" / "events.py").read_text()).body[-1]
    assert isinstance(last, ast.Import) and [a.name for a in last.names] == ["app.routes.search"]


@pytest.mark.parametrize("first", ["app.routes.search", "app.routes.events", "app.main"])
def test_either_module_can_be_imported_first(first):
    code = (
        f"import {first}, app.routes.events as e, app.routes.search as s; "
        "assert e.search_events is s.search_events and len(s.router.routes) == 5"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-600:]


def test_a_patch_on_the_events_module_reaches_search_and_is_undone(monkeypatch):
    assert events_search_patches.share_patches()
    name = "_strip_search_scaffolding"
    real = getattr(events, name)
    assert getattr(search, name) is real, "the Search module looks this helper up by name"
    with monkeypatch.context() as patch:
        patch.setattr(events, name, len)
        assert getattr(search, name) is len
    assert getattr(search, name) is real and getattr(events, name) is real


def test_a_patch_on_a_route_reaches_both_modules(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(events, "search_events", len)
        assert search.search_events is len
    assert search.search_events is events.search_events is not len


def test_each_module_keeps_its_own_router_and_search_patches_stay_in_search(monkeypatch):
    routers = (events.router, search.router)
    monkeypatch.setattr(events, "router", events.router)
    assert (events.router, search.router) == routers
    monkeypatch.setattr(search, "fill_page", len)
    assert not hasattr(events, "fill_page") or events.fill_page is not len


def test_the_source_helper_holds_both_files():
    text = events_search_patches.events_and_search_source()
    assert text.count("\nasync def search_events(") == 1
    assert text.count("\ndef _strip_search_scaffolding(") == 1


# --- from the review of the pull request ---------------------------------------------------


def test_what_a_reader_typed_cannot_start_a_second_log_line():
    assert events._log_safe("marlow\r\nERROR forged line") == "marlowERROR forged line"
    assert events._log_safe(17) == "17" and events._log_safe(ValueError("a\nb")) == "ab"
    assert search._log_safe is events._log_safe


def test_no_log_line_of_the_search_route_prints_the_search_as_typed():
    """Every one that names the search hands it to `_log_safe` first."""
    import re

    source = (BACKEND / "app" / "routes" / "search.py").read_text()
    route = source[source.index("async def search_events(") :]
    route = route[: route.index("\n@router.get(")]
    calls = re.findall(r"logger\.\w+\((?:[^()]|\([^()]*\))*\)", route)

    def prints_it_as_typed(call: str) -> bool:
        told = re.sub(r'"[^"]*"', '""', call[call.index("(") + 1 :])
        told = re.sub(r"\b\w+\([^()]*\)", "CLEANED_OR_COUNTED", told)
        return bool(re.search(r"(?<![\w.])(q|q_raw|q_stripped)\b", told))

    assert len(calls) > 20
    assert [" ".join(call.split()) for call in calls if prints_it_as_typed(call)] == []
    assert prints_it_as_typed('logger.info("for %r", q)')
    assert not prints_it_as_typed('logger.info("for %r (%d)", _log_safe(q), len(q))')


def test_the_window_read_is_called_through_the_events_module(monkeypatch):
    """A name bound at import would not see `events._fetch_futures_window` swapped."""
    assert not hasattr(search, "_fetch_futures_window")
    source = (BACKEND / "app" / "routes" / "search.py").read_text()
    assert source.count("await _events_module._fetch_futures_window(") == 1
    assert "await _fetch_futures_window(" not in source
    assert search._events_module is events
