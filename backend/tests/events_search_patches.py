"""A test's patch on ``app.routes.events`` also reaches ``app.routes.search`` (#14073).

The Search routes moved from ``routes/events.py`` to ``routes/search.py``. They still call
helpers that live in ``routes/events.py``, by names that ``routes/search.py`` imports. So
``monkeypatch.setattr(events, "_some_helper", fake)`` no longer changes what a Search
route calls: it looks the name up in its own module.

More than a hundred test files patch Search that way. Until they name
``app.routes.search`` themselves, this keeps them meaning what they meant: a value set on
``app.routes.events`` is also set on ``app.routes.search`` when that module has the name.
A new test should patch ``app.routes.search`` directly.

Tests only. Production code never loads this file.
"""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import sys
import types

EVENTS = "app.routes.events"
SEARCH = "app.routes.search"
#: Names the two modules hold separately on purpose.
NOT_SHARED = frozenset({"router", "OLD_NAMES_ON_EVENTS"})


class _EventsModule(types.ModuleType):
    def __setattr__(self, name: str, value: object) -> None:
        super().__setattr__(name, value)
        search = sys.modules.get(SEARCH)
        if (
            search is not None
            and name in vars(search)
            and name not in NOT_SHARED
            and not name.startswith("__")
        ):
            vars(search)[name] = value


def share_patches() -> bool:
    """Start sharing, once both modules are loaded. True when it is on."""
    events, search = sys.modules.get(EVENTS), sys.modules.get(SEARCH)
    if events is None or search is None or not hasattr(search, "OLD_NAMES_ON_EVENTS"):
        return False
    if not isinstance(events, _EventsModule):
        events.__class__ = _EventsModule
    return True


class _AfterSearchLoads(importlib.abc.MetaPathFinder):
    """Turn sharing on the moment ``routes/search.py`` has finished loading."""

    def find_spec(self, fullname, path, target=None):
        if fullname != SEARCH:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec is None or spec.loader is None:
            return None
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)
            share_patches()

        spec.loader.exec_module = exec_module  # type: ignore[method-assign]
        return spec


def install() -> None:
    if share_patches():
        return
    if not any(isinstance(finder, _AfterSearchLoads) for finder in sys.meta_path):
        sys.meta_path.insert(0, _AfterSearchLoads())


def events_and_search_source() -> str:
    """The source of ``routes/events.py`` and ``routes/search.py`` as one text.

    For a test that reads the source to see what a Search route does. Before the move it
    read one file; the routes are in the second now and their helpers still in the first.
    """
    from pathlib import Path

    routes = Path(__file__).resolve().parents[1] / "app" / "routes"
    return (routes / "events.py").read_text() + "\n\n" + (routes / "search.py").read_text()
