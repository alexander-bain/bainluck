"""#15382 Step 2 guard: server public container URLs use /containers/<name> with no machinery- prefix."""

from __future__ import annotations

import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.routes.containers import _MAP_PNG_CACHE, get_container_card_art_jpg, get_container_map_png
from app.utils.container_presentation import (
    container_destination,
    container_public_href,
    container_public_slug,
    normalize_container_asset_url,
    normalize_container_web_href,
)
from app.utils.oddly_fun_public_edition import build_public_reminder_edition
from app.utils.roundup_containers import ROUNDUP_PRODUCERS, _register_builtin_producers
from app.utils.subject_sequence import _normalize_team_destination_href


BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND_ROOT / "app"

_ALLOWED_LEGACY_RECOGNIZER_FILES = frozenset(
    {
        "backend/app/routes/admin_analytics.py",
        "backend/app/utils/container_presentation.py",
        "backend/app/utils/grouping_captions.py",
        "backend/app/utils/oddly_fun_public_edition.py",
    }
)


def _iter_non_docstring_string_literals(tree: ast.AST):
    """Yield (lineno, value) for string constants that are not docstrings."""
    docstring_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node,
            (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
        ) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                docstring_nodes.add(id(first.value))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstring_nodes
        ):
            yield node.lineno, node.value


def test_container_public_href_strips_machinery_prefix_and_uses_containers_path():
    assert container_public_slug("machinery-nfl-week") == "nfl-week"
    assert container_public_href("machinery-nfl-week") == "/containers/nfl-week"
    assert container_public_href("midterms-2026") == "/containers/midterms-2026"
    assert container_public_href("roundup-closest-games-tonight") == "/containers/roundup-closest-games-tonight"


def test_normalize_container_web_href_rewrites_collections_and_preserves_team_links():
    assert normalize_container_web_href("/collections/machinery-nfl-week", "machinery-nfl-week") == "/containers/nfl-week"
    assert normalize_container_web_href("/collections/midterms-2026", "midterms-2026") == "/containers/midterms-2026"
    assert normalize_container_web_href("/containers/machinery-nba-night", "machinery-nba-night") == "/containers/nba-night"
    assert normalize_container_web_href("/sport/basketball/nba/team/boston-celtics", "celtics-next-3-games") == "/sport/basketball/nba/team/boston-celtics"
    assert normalize_container_web_href(None, "machinery-space-race") == "/containers/space-race"


def test_container_destination_keeps_stored_slug_and_api_with_public_web_href():
    dest = container_destination("machinery-nfl-week")
    assert dest == {
        "kind": "container",
        "slug": "machinery-nfl-week",
        "web": "/containers/nfl-week",
        "api": "/api/containers/machinery-nfl-week",
    }
    assert "machinery" not in dest["web"]
    assert "/collections/" not in dest["web"]


def test_all_registered_and_file_backed_containers_have_unique_clean_public_urls():
    _register_builtin_producers()
    slugs: set[str] = {slug for slug in ROUNDUP_PRODUCERS}

    for folder in (
        BACKEND_ROOT / "data/groupings/candidates",
        BACKEND_ROOT / "data/containers",
        BACKEND_ROOT / "data/collections",
    ):
        for path in sorted(folder.glob("*.json")):
            data = json.loads(path.read_text())
            slugs.add(str(data.get("slug") or path.stem))

    assert len(slugs) >= 82
    seen_public: dict[str, str] = {}
    for slug in sorted(slugs):
        pub = container_public_slug(slug)
        href = container_public_href(slug)
        assert href.startswith("/containers/"), slug
        assert "/collections/" not in href, (slug, href)
        assert "machinery" not in href, (slug, href)
        assert pub not in seen_public or seen_public[pub] == slug, (
            f"Public container name collision: {pub} <- {seen_public[pub]} vs {slug}"
        )
        seen_public[pub] = slug


def test_no_collections_url_builder_remains_in_backend_routes_or_utils():
    offenders: list[str] = []
    for folder in (APP_ROOT / "routes", APP_ROOT / "utils"):
        for path in sorted(folder.rglob("*.py")):
            rel = str(path.relative_to(BACKEND_ROOT.parent))
            if rel in _ALLOWED_LEGACY_RECOGNIZER_FILES:
                continue
            tree = ast.parse(path.read_text(), filename=rel)
            for lineno, value in _iter_non_docstring_string_literals(tree):
                if "/collections/" in value and not value.startswith("data/collections/"):
                    offenders.append(f"{rel}:{lineno}: {value!r}")
    assert not offenders, "Remaining /collections/ literals in backend code:\n" + "\n".join(offenders)


def test_row_e_candidate_asset_urls_have_no_machinery_prefix_and_helper_normalizes():
    assert (
        normalize_container_asset_url(
            "https://api.bainluck.com/api/containers/machinery-who-gets-engaged/card-art.jpg"
        )
        == "https://api.bainluck.com/api/containers/who-gets-engaged/card-art.jpg"
    )
    assert (
        normalize_container_asset_url(
            "https://api.bainluck.com/api/containers/machinery-white-christmas/map.png"
        )
        == "https://api.bainluck.com/api/containers/white-christmas/map.png"
    )
    assert (
        normalize_container_asset_url("https://thumb.wikimedia.org/example.jpg")
        == "https://thumb.wikimedia.org/example.jpg"
    )
    assert normalize_container_asset_url(None) is None

    offenders: list[str] = []
    for path in sorted((BACKEND_ROOT / "data/groupings/candidates").glob("*.json")):
        data = json.loads(path.read_text())
        rule = data.get("rule") or {}
        url = str(rule.get("card_image_url") or "")
        if "machinery-" in url:
            offenders.append(f"{path.name}: {url!r}")
    assert not offenders, f"Candidate asset URLs still contain machinery-: {offenders}"


@pytest.mark.asyncio
async def test_row_e_card_art_and_map_routes_serve_clean_and_legacy_slugs(
    monkeypatch: pytest.MonkeyPatch,
):
    for slug in (
        "who-gets-engaged",
        "2028-presidential",
        "machinery-who-gets-engaged",
        "machinery-2028-presidential",
    ):
        resp = await get_container_card_art_jpg(slug=slug)
        assert resp.media_type == "image/jpeg"
        assert resp.body.startswith(b"\xff\xd8\xff")

    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "1")
    _MAP_PNG_CACHE.clear()
    with (
        patch.dict(ROUNDUP_PRODUCERS, dict(ROUNDUP_PRODUCERS), clear=True),
        patch(
            "app.utils.roundup_containers._load_last_good_roundup_copy",
            new=AsyncMock(return_value=None),
        ),
    ):
        for slug in ("white-christmas", "machinery-white-christmas"):
            resp = await get_container_map_png(slug=slug, db=AsyncMock())
            assert resp.media_type == "image/png"
            assert resp.body.startswith(b"\x89PNG\r\n\x1a\n")


def test_row_f_stored_container_defs_and_configured_hrefs_use_containers():
    offenders: list[str] = []
    for path in sorted((BACKEND_ROOT / "data/containers").glob("*.json")):
        data = json.loads(path.read_text())
        href = str(data.get("destination_href") or "")
        if "/collections/" in href:
            offenders.append(f"{path.name}: {href!r}")
    assert not offenders, f"Stored containers still use /collections/: {offenders}"

    assert (
        _normalize_team_destination_href("/collections/foo", team_slug="bar")
        == "/containers/foo"
    )
    assert normalize_container_web_href("/collections/foo", "foo") == "/containers/foo"


def test_row_g_public_reminder_edition_normalizes_and_admits_container_routes():
    now_utc = datetime(2026, 10, 15, 16, 0, tzinfo=timezone.utc)
    obs_iso = (now_utc - timedelta(minutes=10)).isoformat()

    def _group_feed(href: str, slug_id: str) -> dict:
        group = {
            "type": "roundup",
            "data": {
                "id": f"roundup:{slug_id}",
                "title": "the Oakwood League playoff list",
                "status": "open",
                "all_candidates_covered": True,
                "collection_ref": {"href": href, "revision": 42},
                "email_slots": {"template": "group_top", "goal": "to reach the Oakwood League playoffs"},
                "roundup": {
                    "rows": [
                        {
                            "label": "Northport Wolves",
                            "percent": 88,
                            "market_id": 710,
                            "outcome_id": 7101,
                            "unit": "playoff_berth",
                            "season": "2026",
                            "condition": "reach_playoffs",
                            "observed_at": obs_iso,
                        },
                        {
                            "label": "Harbor City Owls",
                            "percent": 74,
                            "market_id": 711,
                            "outcome_id": 7111,
                            "unit": "playoff_berth",
                            "season": "2026",
                            "condition": "reach_playoffs",
                            "observed_at": obs_iso,
                        },
                    ]
                },
            },
        }
        fallback = {
            "type": "futures",
            "data": {
                "id": 9001,
                "name": "Will Maple City win the 2026 Oakwood Cup?",
                "status": "open",
                "outcomes": [
                    {"id": 90011, "name": "Yes", "probability": 0.64, "observed_at": obs_iso},
                    {"id": 90012, "name": "No", "probability": 0.36, "observed_at": obs_iso},
                ],
                "price_observed_at": obs_iso,
            },
        }
        return {"items": [group, fallback], "as_of": obs_iso}

    for href in (
        "/containers/oakwood-playoffs",
        "/collections/oakwood-playoffs",
        "/containers/machinery-oakwood-playoffs",
    ):
        res = build_public_reminder_edition(
            _group_feed(href, "oakwood-playoffs"),
            now=now_utc,
        )
        assert res["slots"][0]["card_id"] == "roundup:oakwood-playoffs"
        assert res["slots"][0]["route"] == "/containers/oakwood-playoffs"
