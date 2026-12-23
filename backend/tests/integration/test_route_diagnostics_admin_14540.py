"""#14540: every diagnostics route asks for the admin check, and the unused ones are gone.

No page and no app reads a diagnostics route. The walk below reads the real route
table, so a new one cannot be added without the check.
"""

import re

import pytest

from app.main import app

ADMIN_TOKEN = "test-admin-token-0123456789abcdef"
READONLY_TOKEN = "test-readonly-token-0123456789abcdef"

_DEBUG_WORD = re.compile(r"(?:^|[/_-])debug(?:[/_-]|$)")


def _diagnostics_routes() -> list[tuple[str, str]]:
    """``(method, address)`` of every route with ``debug`` as a word in its path."""
    found = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not _DEBUG_WORD.search(path) or not hasattr(route, "dependant"):
            continue
        address = re.sub(r"\{[^}]+\}", "1", path)
        required = [
            q.alias for q in route.dependant.query_params if q.field_info.is_required()
        ]
        if required:
            address += "?" + "&".join(f"{name}=1" for name in required)
        found += [(method, address) for method in sorted(route.methods - {"HEAD"})]
    return found


ROUTES = _diagnostics_routes()
#: The ones outside the admin pages that this change put behind the check.
GATED = [
    "/api/futures/debug/sources",
    "/api/events/debug/sport-keys",
    "/api/events/debug/pulse",
    "/api/events/debug/ei",
    "/api/events/1/debug",
    "/api/golf/leaderboard/debug",
]


@pytest.fixture(autouse=True)
def _tokens(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_TOKEN)


def test_the_walk_sees_the_routes_it_is_meant_to_hold():
    assert set(GATED) <= {address for _method, address in ROUTES}


@pytest.mark.parametrize("method,address", ROUTES, ids=[f"{m} {a}" for m, a in ROUTES])
async def test_no_diagnostics_route_answers_without_the_admin_check(
    client, mock_db, method, address
):
    resp = await client.request(method, address)
    assert resp.status_code == 403, address
    mock_db.execute.assert_not_awaited()


@pytest.mark.parametrize("address", GATED[:4])
async def test_an_admin_still_reads_them(client, address):
    resp = await client.get(address, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("address", GATED)
async def test_the_read_only_key_does_not_open_them(client, mock_db, address):
    """The pinned list of read-only addresses (#11996) stays as it is."""
    resp = await client.get(
        address, headers={"Authorization": f"Bearer {READONLY_TOKEN}"}
    )
    assert resp.status_code == 403
    mock_db.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "address",
    [
        "/api/futures/debug/sport-mapping",
        "/api/events/debug/all-events",
        "/api/events/debug/db-bookmakers",
    ],
)
async def test_the_unused_ones_are_gone(client, address):
    assert address not in {getattr(route, "path", "") for route in app.routes}
    resp = await client.get(address, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
    assert resp.status_code == 404
