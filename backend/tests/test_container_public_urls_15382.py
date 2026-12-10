"""#15382 Step 2 guard: server public container URLs use /containers/<name> with no machinery- prefix."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from app.utils.container_presentation import (
    container_destination,
    container_public_href,
    container_public_slug,
    normalize_container_web_href,
)
from app.utils.roundup_containers import ROUNDUP_PRODUCERS, _register_builtin_producers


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
