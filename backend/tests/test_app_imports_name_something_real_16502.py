"""#16502 — an import inside a function must name something that exists.

`withheld_trades_cache._shared_redis` imported the shared Redis client from a
module that was never there. The `except Exception: return None` below it read
the import error as "no shared copy", so the newest trades were never shared
between servers and nothing said so. The older tests replaced the function, so
they could not see it.

The first test goes through the real import. The last one looks for the same
fault in every file of `app/`: a wrong name at the top of a file stops the
release, a wrong name inside a function only stops the feature.
"""

import ast
import re
from functools import cache
from pathlib import Path

import pytest

from app.utils import request_cache
from app.utils import withheld_trades_cache as trades

BACKEND = Path(__file__).resolve().parents[1]

#: Two repair jobs that are only started by hand. #16503 holds the choice.
KNOWN = {
    ("app/tasks/snapshot_sparsity.py", "app.tasks.redis_state.record_task_metric"),
    ("app/tasks/game_state_backfill.py", "app.services.espn_api.ESPNApiClient"),
}


class _Redis:
    def __init__(self):
        self.store = {}

    async def mget(self, keys):
        return [self.store.get(key) for key in keys]

    def pipeline(self, transaction=False):
        return self

    def setex(self, key, _ttl, value):
        self.store[key] = value

    async def execute(self):
        return []


@pytest.fixture
def shared(monkeypatch):
    """The one shared client, handed out by the module that really owns it."""
    client = _Redis()

    async def _client():
        return client

    monkeypatch.setattr(request_cache, "get_shared_async_redis", _client)
    trades.clear_withheld_trades_cache()
    yield client
    trades.clear_withheld_trades_cache()


async def test_a_second_server_reads_the_first_ones_trades(shared):
    """The three meanings survive: no row, a row without a price, a price."""
    await trades.store_cached_venue_trades("kalshi", [1, 2, 3], [(2, None), (3, 0.42)])
    assert len(shared.store) == 3

    trades.clear_withheld_trades_cache()  # another server has nothing of its own
    hits, to_read = await trades.resolve_cached_venue_trades("kalshi", [1, 2, 3, 4])
    assert hits == {1: [], 2: [None], 3: [0.42]}
    assert to_read == [4]


async def test_the_switch_still_turns_sharing_off(shared, monkeypatch):
    monkeypatch.setenv(trades.WITHHELD_TRADES_CACHE_SHARED_ENV, "0")
    await trades.store_cached_venue_trades("kalshi", [3], [(3, 0.42)])
    assert shared.store == {}


# ---------------------------------------------------------------------------
# The same fault anywhere in app/
# ---------------------------------------------------------------------------


IMPORT = re.compile(
    r"^[ \t]*from[ \t]+(app(?:\.\w+)*|\.+[\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n(]+)"
    r"|^[ \t]*import[ \t]+(app(?:\.\w+)*)",
    re.M,
)
BOUND = re.compile(r"^(?:(?:async[ \t]+)?def|class)[ \t]+(\w+)|^(\w+)[ \t]*[:=]", re.M)


def _module_file(module: str) -> Path | None:
    path = BACKEND.joinpath(*module.split("."))
    for candidate in (path.with_suffix(".py"), path / "__init__.py", path):
        if candidate.exists():
            return candidate
    return None


def _source(dots: int, module: str | None, inside: str, is_package: bool) -> str:
    if not dots:
        return module or ""
    parts = inside.split(".") if is_package else inside.split(".")[:-1]
    parts = parts[: len(parts) - (dots - 1)]
    return ".".join(parts + ([module] if module else []))


@cache
def _plain_names(module: str) -> frozenset[str]:
    """What a quick read finds: definitions and values at the left margin."""
    path = _module_file(module)
    if path is None or path.is_dir():
        return frozenset()
    return frozenset(a or b for a, b in BOUND.findall(path.read_text()))


@cache
def _all_names(module: str) -> frozenset[str]:
    """Every name the module binds outside its functions and classes."""
    path = _module_file(module)
    if path is None or path.is_dir():
        return frozenset()
    names: set[str] = set()
    todo = list(ast.parse(path.read_text()).body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            continue
        if isinstance(node, ast.ImportFrom):
            package = path.name == "__init__.py"
            source = _source(node.level, node.module, module, package)
            for alias in node.names:
                if alias.name == "*":
                    names |= _all_names(source)
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        todo.extend(ast.iter_child_nodes(node))
    return frozenset(names)


def _exists(source: str, name: str) -> bool:
    if _module_file(source) is None:
        return False
    return (
        name in ("", "*")
        or name in _plain_names(source)
        or _module_file(f"{source}.{name}") is not None
        or name in _all_names(source)
    )


def _wanted(text: str, module: str, package: bool):
    """Every ``(module, name)`` of ours that a file's import lines ask for."""
    for match in IMPORT.finditer(text):
        origin, names, plain = match.groups()
        if plain:
            yield plain, ""
            continue
        dots = len(origin) - len(origin.lstrip("."))
        source = _source(dots, origin.lstrip(".") or None, module, package)
        for line in names.strip("()").splitlines():
            for name in line.split("#")[0].split(","):
                if name.strip():
                    yield source, name.split()[0]


def _imports_of_nothing() -> set[tuple[str, str]]:
    lost = set()
    for path in sorted((BACKEND / "app").rglob("*.py")):
        where = path.relative_to(BACKEND)
        package = path.name == "__init__.py"
        module = ".".join((where.parent if package else where.with_suffix("")).parts)
        for source, name in _wanted(path.read_text(), module, package):
            if not _exists(source, name):
                lost.add((where.as_posix(), f"{source}.{name}".rstrip(".")))
    return lost


def test_the_search_sees_what_it_should():
    """Every form an import takes in our code, one of them in a function."""
    text = """
from app.utils.request_cache import (
    get_shared_async_redis,  # a note, with a comma
    nothing_like_this as other,
)
from . import request_cache
from ..tasks import redis_state
import app.utils.redis_client

def inside():
    from app.utils.redis_client import get_shared_async_redis
"""
    asked = set(_wanted(text, "app.utils.somewhere", False))
    assert {pair for pair in asked if not _exists(*pair)} == {
        ("app.utils.request_cache", "nothing_like_this"),
        ("app.utils.redis_client", ""),
        ("app.utils.redis_client", "get_shared_async_redis"),
    }
    assert len(asked) == 6


def test_every_import_in_app_names_something_that_exists():
    assert _imports_of_nothing() == KNOWN
