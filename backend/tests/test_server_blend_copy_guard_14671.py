"""#14671 Group 2 guard: no unapproved 'blend' wording in covered Discover bundle copy."""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

TARGET_FILE = "backend/app/utils/discover_bundles.py"
BANNED_BLEND_RE = re.compile(r"\bblend(?:ed|ing|s)?\b", re.IGNORECASE)

_LOG_METHODS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical"})
_DICT_ACCESS_METHODS = frozenset({"get", "pop", "setdefault"})

# Exhaustive allow-list for any intentionally kept non-reader or permitted string.
ALLOWED_BLEND_STRINGS: dict[tuple[str, str], str] = {}


def _is_docstring_expr(node: ast.AST, parent: ast.AST | None) -> bool:
    return (
        isinstance(parent, ast.Expr)
        and isinstance(getattr(parent, "_scope_parent", None), (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and getattr(parent._scope_parent, "body", [None])[0] is parent
    )


def _is_ignored_context(node: ast.Constant, parent: ast.AST | None) -> bool:
    if _is_docstring_expr(node, parent):
        return True
    if isinstance(parent, ast.Dict) and node in parent.keys:
        return True
    if isinstance(parent, ast.Subscript) and parent.slice is node:
        return True
    if (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Attribute)
        and parent.func.attr in _DICT_ACCESS_METHODS
        and parent.args
        and parent.args[0] is node
    ):
        return True
    cur: ast.AST | None = parent
    while cur is not None:
        if (
            isinstance(cur, ast.Call)
            and isinstance(cur.func, ast.Attribute)
            and cur.func.attr in _LOG_METHODS
            and (
                isinstance(cur.func.value, ast.Name)
                and "log" in cur.func.value.id.lower()
                or isinstance(cur.func.value, ast.Attribute)
                and "log" in cur.func.value.attr.lower()
            )
        ):
            return True
        cur = getattr(cur, "_parent", None)
    return False


def test_discover_bundles_has_no_unapproved_blend_copy():
    source = (REPO_ROOT / TARGET_FILE).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=TARGET_FILE)
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            setattr(child, "_parent", parent)
            if isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                setattr(child, "_scope_parent", parent)

    unexpected: list[str] = []
    seen_allowed: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        parent = getattr(node, "_parent", None)
        if _is_ignored_context(node, parent):
            continue
        if BANNED_BLEND_RE.search(node.value):
            key = (TARGET_FILE, node.value)
            if key in ALLOWED_BLEND_STRINGS:
                seen_allowed.add(key)
            else:
                unexpected.append(f"{TARGET_FILE}:{node.lineno}: {node.value!r}")

    assert not unexpected, "Unapproved 'blend' copy in discover_bundles.py:\n" + "\n".join(unexpected)
    stale = set(ALLOWED_BLEND_STRINGS) - seen_allowed
    assert not stale, f"Stale #14671 Group 2 allow-list entries: {sorted(stale)}"


def test_replaced_bain_luck_blend_footer_is_absent():
    from app.utils.discover_bundles import NFL_DIVISION_ROUNDUP_FOOTER

    text = (REPO_ROOT / TARGET_FILE).read_text(encoding="utf-8")
    assert "Bain Luck blend" not in text
    assert NFL_DIVISION_ROUNDUP_FOOTER == "The 4 closest of 8 divisions"
