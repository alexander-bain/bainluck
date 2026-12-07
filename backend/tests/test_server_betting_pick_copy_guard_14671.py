"""#14671 Group 1 guard: no unreviewed betting/pick wording in covered server copy."""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

COVERED_SERVER_FILES: tuple[str, ...] = (
    "backend/app/config/win_prob_sources.py",
    "backend/app/routes/guess.py",
    "backend/app/routes/oscars_pool.py",
    "backend/app/utils/guess_daily.py",
    "backend/app/utils/guess_daily_writer.py",
    "backend/app/utils/kit_container_page_builder.py",
)

BANNED_WORD_RE = re.compile(r"\b(?:bet|bets|betting|bettor|bettors|pick|picks)\b", re.IGNORECASE)

FORBIDDEN_REPLACED_PHRASES: tuple[str, ...] = (
    "Betting Odds",
    "Outside Bets",
    "participants betting",
    "traders betting",
)

# Exhaustive allow-list for the 10 kept list-7 strings across the 6 covered files.
# Each entry maps (repo_rel_path, exact_string_literal) -> reason it is non-betting copy.
ALLOWED_NON_BETTING_STRINGS: dict[tuple[str, str], str] = {
    (
        "backend/app/routes/guess.py",
        "Please pick another nickname.",
    ): "Choosing a display nickname, not a betting pick.",
    (
        "backend/app/routes/oscars_pool.py",
        "Picks are locked! The ceremony has started.",
    ): "Oscars pool ballot choices, not betting picks.",
    (
        "backend/app/routes/oscars_pool.py",
        "Maximum 3 confidence picks allowed",
    ): "Oscars pool ballot choices, not betting picks.",
    (
        "backend/app/routes/oscars_pool.py",
        "Picks are locked!",
    ): "Oscars pool ballot choices, not betting picks.",
    (
        "backend/app/routes/oscars_pool.py",
        "Only the pool creator can lock picks",
    ): "Oscars pool ballot choices, not betting picks.",
    (
        "backend/app/routes/oscars_pool.py",
        "All picks are now locked and visible!",
    ): "Oscars pool ballot choices, not betting picks.",
    (
        "backend/app/utils/guess_daily_writer.py",
        "Pick one of four.",
    ): "Choosing a /guess trivia answer (explicitly allowed in #14671).",
    (
        "backend/app/utils/guess_daily.py",
        "Please pick a nickname using letters or numbers.",
    ): "Choosing a board nickname, not a betting pick.",
    (
        "backend/app/utils/guess_daily.py",
        "Names can use only letters, numbers, spaces, periods, apostrophes, and hyphens. Please pick another.",
    ): "Choosing a board nickname, not a betting pick.",
    (
        "backend/app/utils/guess_daily.py",
        "That name is taken by the house. Please pick another nickname.",
    ): "Choosing a board nickname, not a betting pick.",
    (
        "backend/app/utils/guess_daily.py",
        "Please pick another nickname for the board.",
    ): "Choosing a board nickname, not a betting pick.",
    (
        "backend/app/utils/guess_daily_writer.py",
        '\n2. REQUIRED keys on EVERY card: `"kind"` (NEVER `"type"`, omit `"step"`), `"topic"` (`"Sports" | "Stars" | "Odd stuff"`), `"prompt"` (<= 110 chars), `"short"` (<= 110 chars), `"context"` (1 crisp sentence <= 120 chars), `"emoji"` (1 emoji), plus step fields (`"extras"` + `"source"`, or `"options"` / `"market_id"`, plus `"roastHigh"`/`"roastLow"` for `"chance"`).\n3. Balance across all 3 topics using candidate field `t`. Candidates use compact keys: `id` (market_id), `t` (topic), `q` (market title), `end` (YYYY-MM-DD end date or null), `o` ([[outcome_name, pct], ...]).\n4. TRUTH rules (strictly enforced in code):\n   - Every `outcome_name` MUST copy an EXACT verbatim outcome string from that market\'s `o` list — never paraphrase or invent an outcome name.\n   - Use the named `outcome_name`\'s own words in `prompt`/`short` (or option `label`/`short` for versus/leader), or key words from `q` for Yes/No.\n   - NEVER invent a month or year deadline; mention a month or year ONLY if `end` is non-null and matches that exact month and year.\n5. NO jargon (never use: implied probability, american odds, moneyline, vig, juice, parlay, kalshi, polymarket, sportsbook, betting market, prediction market, futures market).\n6. Roast rules for `chance`: BOTH `roastHigh` AND `roastLow` MUST each repeat at least one exact 4+ letter keyword from `prompt`/`short`, include `{n}` or `{g}`, and NEVER end on "world says" or "world said".\n7. Include original comparison (`versus` / `leader`) cards; do not repeat `already_accepted_market_ids`.',
    ): "Internal LLM system prompt ban list forbidding 'betting market' in generated /guess copy.",
    (
        "backend/app/utils/guess_daily_writer.py",
        r"\b(?:favor(?:ite|ites|ed)|front[\s-]?runners?|unlikely|likely|expected|leads|leading|top\s+picks?|long[\s-]?shots?|(?:few|most)\s+think|most\s+expect|a\s+lock)\b",
    ): "Internal lean-word door regex banning 'top pick' in generated /guess copy (#14989).",
    (
        "backend/app/utils/guess_daily_writer.py",
        '\n8. CONTEXT rules (line under card — strictly enforced in code):\n   - Give ONE factual clue a person can guess with (who, when, how the rule works) and NEVER say which way the answer leans.\n   - NEVER use lean words in `context` (favorite, favored, front-runner, frontrunner, likely, unlikely, expected, leads, leading, top pick, long shot, few think, most think, most expect, a lock).\n   - On `leader` and `versus` cards, NEVER name one option in `context` without naming all options.\n9. SUBJECT & NAMING rules (Call 179 — strictly enforced in code):\n   - Choose subjects a casual fan knows by name; use the well-known name people use for an event (e.g., "Super Bowl LXI", not a stadium/venue stand-in).\n   - NEVER select markets about who wins an election/nomination, a war or attack, a ceasefire, a death, or a disaster.\n   - NEVER write two cards of the same day that share a market or a named subject.\n10. NEVER use the `price` word family (`price`/`prices`/`priced`/`pricing`) anywhere in any card field.',
    ): "Internal LLM system prompt ban list forbidding 'top pick' in generated /guess hint lines (#14989).",
}

_LOG_METHODS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical"})
_DICT_ACCESS_METHODS = frozenset({"get", "pop", "setdefault"})
_ROUTE_DECORATOR_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "api_route"})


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
            and (
                (
                    cur.func.attr in _LOG_METHODS
                    and (
                        isinstance(cur.func.value, ast.Name)
                        and "log" in cur.func.value.id.lower()
                        or isinstance(cur.func.value, ast.Attribute)
                        and "log" in cur.func.value.attr.lower()
                    )
                )
                or (
                    cur.func.attr in _ROUTE_DECORATOR_METHODS
                    and isinstance(cur.func.value, ast.Name)
                    and cur.func.value.id == "router"
                    and isinstance(node.value, str)
                    and node.value.startswith("/")
                )
            )
        ):
            return True
        cur = getattr(cur, "_parent", None)
    return False


def _scan_file_literals(repo_rel: str) -> list[tuple[int, str]]:
    source = (REPO_ROOT / repo_rel).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=repo_rel)
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            setattr(child, "_parent", parent)
            if isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                setattr(child, "_scope_parent", parent)

    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        parent = getattr(node, "_parent", None)
        if _is_ignored_context(node, parent):
            continue
        if BANNED_WORD_RE.search(node.value):
            hits.append((node.lineno, node.value))
    return hits


def test_covered_server_files_have_no_unapproved_betting_or_pick_copy():
    unexpected: list[str] = []
    seen_allowed: set[tuple[str, str]] = set()

    for repo_rel in COVERED_SERVER_FILES:
        for lineno, literal in _scan_file_literals(repo_rel):
            key = (repo_rel, literal)
            if key in ALLOWED_NON_BETTING_STRINGS:
                seen_allowed.add(key)
            else:
                unexpected.append(f"{repo_rel}:{lineno}: {literal!r}")

    assert not unexpected, "Unapproved betting/pick copy in covered server files:\n" + "\n".join(unexpected)
    stale = set(ALLOWED_NON_BETTING_STRINGS) - seen_allowed
    assert not stale, f"Stale #14671 allow-list entries (remove if no longer present): {sorted(stale)}"


def test_replaced_list7_group1_strings_are_absent():
    for repo_rel in COVERED_SERVER_FILES:
        text = (REPO_ROOT / repo_rel).read_text(encoding="utf-8")
        for phrase in FORBIDDEN_REPLACED_PHRASES:
            assert phrase not in text, f"{repo_rel} still contains replaced Group 1 phrase {phrase!r}"
