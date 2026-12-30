"""A playoff match fixed by hand is saved (#16556).

``add_matching_override`` read ``request`` without taking it as a parameter, so
from 2026-06-11 every answer of "bad match" ended in a 500 and nothing was kept.
The second test holds the whole class: any route in ``app/routes`` that uses
``request`` has to be given one.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.main import app
from app.models import MatchingOverride
from app.services import get_db_rw

ROUTES = Path(__file__).resolve().parents[1] / "app" / "routes"
TOKEN = "machine-token-for-tests-only"


class OneTable:
    """Just enough of a session: one saved row at most."""

    def __init__(self) -> None:
        self.row: MatchingOverride | None = None
        self.commits = 0

    async def execute(self, _stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: self.row)

    def add(self, row: MatchingOverride) -> None:
        assert self.row is None, "the same fix was added twice"
        self.row = row

    async def commit(self) -> None:
        self.commits += 1


@pytest.fixture
def table(monkeypatch) -> OneTable:
    held = OneTable()

    async def session():
        yield held

    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    monkeypatch.setitem(app.dependency_overrides, get_db_rw, session)
    return held


async def save(decision: str, token: str = TOKEN) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(
            "/api/admin/matching-review/nba/override",
            params={
                "override_type": "dismiss",
                "source_name": "Harbor:champion",
                "decision": decision,
                "reason": "made up",
            },
            headers={"Authorization": f"Bearer {token}"},
        )


@pytest.mark.asyncio
async def test_a_fix_is_saved_and_a_second_answer_replaces_it(table):
    first = await save("rejected")
    assert first.status_code == 200, first.text
    assert (table.row.league_slug, table.row.source_name, table.row.decision) == (
        "nba",
        "Harbor:champion",
        "rejected",
    )
    assert table.row.context["reason"] == "made up"

    assert (await save("approved")).status_code == 200
    assert table.row.decision == "approved"
    assert table.commits == 2


@pytest.mark.asyncio
async def test_it_still_needs_the_admin_token(table):
    assert (await save("rejected", token="wrong")).status_code == 403
    assert table.row is None


def _is_route(function: ast.AST) -> bool:
    return isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) and any(
        isinstance(d, ast.Call)
        and isinstance(d.func, ast.Attribute)
        and d.func.attr in {"get", "post", "put", "patch", "delete", "api_route"}
        for d in function.decorator_list
    )


def test_every_route_that_uses_the_request_is_given_one():
    checked, missing = 0, []
    for path in sorted(ROUTES.rglob("*.py")):
        for route in filter(_is_route, ast.walk(ast.parse(path.read_text()))):
            names = [n for n in ast.walk(route) if isinstance(n, ast.Name)]
            uses = [n for n in names if n.id == "request"]
            if not any(isinstance(n.ctx, ast.Load) for n in uses):
                continue
            checked += 1
            a = route.args
            given = {p.arg for p in (*a.posonlyargs, *a.args, *a.kwonlyargs)}
            assigned = any(isinstance(n.ctx, ast.Store) for n in uses)
            if "request" not in given and not assigned:
                missing.append(f"{path.name}:{route.lineno} {route.name}")
    assert checked > 100, "found almost no routes, so this proved nothing"
    assert missing == []
