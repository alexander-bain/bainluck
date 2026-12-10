"""Select bounded PR impacted tests from git diff and static AST imports (#14355, 553: A).

How "the area it touches" is computed
-------------------------------------
Given a base..head commit range (`git diff --name-only --no-renames`):
1. If CI scope is `native` (`ios/` only), or pure `frontend/`
   outside `.github/ci-cross-tier-paths.txt`, backend PR impact mode is `none`
   (`native-backend-readers` handles `native`, `frontend-build` handles website).
   `docs/**`, `alex-inbox/**`, and root `*.md` consult the path-literal graph and
   return `none` only when no backend test references them; `.claude/` and
   `.Codex/` fail closed to `pr_mode=full_pr`.
2. Any migration (`alembic` / `migrations`), `backend/app/models/*`,
   `.github/ci-postgres-groups.json`, `.github/scripts/provision-pg-trgm.py`,
   or `.github/scripts/run-pg-junit-gate.sh` edit sets `run_db_groups=true` and
   `pr_mode=full_pr` (runs every `database-integration` group and all backend
   shards before merge).
3. Any change under `.github/`, `requirements*.txt`, `Procfile`, `runtime.txt`,
   `app.json`, any `conftest.py`, `*/__init__.py` under `backend/`,
   `backend/app/config/`, or global hubs (`main.py`, `database.py`, `celery_app.py`)
   sets `pr_mode=full_pr` so unplaceable infrastructure changes run the full suite.
4. For placed changes (`backend/tests/**/test_*.py`, `backend/app/**/*.py`,
   `backend/scripts/**/*.py`, `backend/tests/**` helpers, cross-tier `frontend/`):
   all `.py` files under `backend/app/`, `backend/scripts/`, `backend/tests/` are
   parsed once with `ast.parse` to collect imports and dotted/path string literals.
   Changed modules propagate 1 hop in `app/`/`scripts/` and transitively through
   `tests/` helpers to find every test that uses them. If ANY changed backend/tool/
   cross-tier file cannot be placed to at least one runnable non-PG test in the
   graph, fail closed to `pr_mode=full_pr` so no unplaced file ever runs nothing.
5. `pr_mode=subset` runs the explicitly impacted non-PG tests + `tests/test_startup.py`
   (including impacted doc/rule guards so `CLAUDE.md`/`AGENTS.md` directly select
   `tests/test_claude_md_size.py`, while real-Postgres-only tests remain owned by
   `database-integration`).
"""
from __future__ import annotations

import argparse
import ast
from collections import deque
import json
import math
import os
import re
import subprocess
import warnings
from pathlib import Path

GLOBAL_HUBS = frozenset(
    {
        "backend/app/main.py",
        "backend/app/database.py",
        "backend/app/celery_app.py",
    }
)
FORCED_FULL_SCRIPTS = frozenset(
    {
        "backend/scripts/ci_shard.py",
        "backend/scripts/ci_shard_parallel.py",
        "tools/release/pr_impact_tests.py",
    }
)
MAX_APP_FANOUT = 35
MAX_SUBSET_TESTS = 250
MAX_PR_SHARDS = 8
TARGET_TESTS_PER_SHARD = 560
DEFAULT_SHARD_WEIGHT = 2.0

PG_ONLY_EXACT = frozenset(
    {
        "tests/integration/test_bookmaker_count_real_postgres.py",
        "tests/integration/test_create_wave_insert_bind_contract.py",
        "tests/integration/test_kalshi_cliff_bind_contract.py",
        "tests/integration/test_repair_3672_bind_contract.py",
        "tests/integration/test_search_odds_enrichment_equivalence.py",
        "tests/integration/test_search_recall_contract.py",
        "tests/integration/test_signed_in_sports_metadata_reuse_10090.py",
        "tests/integration/test_stale_futures_leg_retires_to_null_5869.py",
        "tests/integration/test_the_timeline_route_loads_on_a_real_session_7284.py",
        "tests/test_blend_preview_ledger_tsp1_10090.py",
        "tests/test_calibration_examples_canonical_262.py",
        "tests/test_calibration_horizon_honest_263.py",
        "tests/test_dnpl_idle_retirement_cancellation_10090.py",
        "tests/test_espn_announced_start_retires_placeholder_8841.py",
        "tests/test_espn_start_placeholder_is_tbd_8981.py",
        "tests/test_kalshi_price_pipeline_10693.py",
        "tests/test_kalshi_price_statement_10689.py",
        "tests/test_observed_span_steps_11929.py",
        "tests/test_placeholder_equal_instant_statpal_mark_retired_8841.py",
        "tests/test_pm_standalone_flush_off_game_path_10090.py",
        "tests/test_poly_ws_binary_complement_9733.py",
        "tests/test_poly_ws_book_snapshot_prices_9733.py",
        "tests/test_polymarket_container_sibling_5821.py",
        "tests/test_preview_reservation_policy_10090.py",
        "tests/test_preview_reservations_redis_10090.py",
        "tests/test_price_change_stamp.py",
        "tests/test_repair_10520_keeper_current_anchor.py",
        "tests/test_search_untraded_window_guard_12818.py",
        "tests/test_start_placeholder_is_tbd_8841.py",
        "tests/test_stream_history_keepalive_11929.py",
        "tests/test_stream_history_points_11929.py",
        "tests/test_stream_observed_spans_11929.py",
        "tests/test_team_merge_keeps_distinct_names_12519.py",
        "tests/test_time_horizon_bounded_chunks.py",
        "tests/test_venue_history_backfill_11929.py",
        "tests/test_ws_market_change_hooks_9484.py",
        "tests/test_ws_polymarket_open_contract_prices_9484.py",
    }
)
PG_ONLY_NAME_RE = re.compile(r"(?:^|_)pg(?:_|\.py$)|real_postgres|real_pg")


def is_pg_only_test(backend_rel: str) -> bool:
    if backend_rel in PG_ONLY_EXACT:
        return True
    return bool(PG_ONLY_NAME_RE.search(Path(backend_rel).name))


def load_housekeeping_tests(root: Path) -> set[str]:
    manifest = root / ".github" / "ci-fast-gate-housekeeping-tests.txt"
    if not manifest.is_file():
        return set()
    entries: set[str] = set()
    for raw in manifest.read_text(encoding="utf-8").splitlines():
        entry = raw.split("#", 1)[0].strip()
        if entry:
            entries.add(entry)
    return entries


def module_name(repo_rel: str) -> str:
    name = repo_rel.removeprefix("backend/").removesuffix(".py").replace("/", ".")
    return name.removesuffix(".__init__")


_PATH_LITERAL_EXTS = (
    ".yml",
    ".yaml",
    ".sh",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".md",
    ".json",
    ".txt",
    ".toml",
    ".sql",
)


def _extract_div_path_chain(node: ast.BinOp) -> str | None:
    """Extract `"a/b/c"` or single-literal `"CLAUDE.md"` from `BASE / "a" / ...`."""
    parts: list[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
        right = cur.right
        if not (isinstance(right, ast.Constant) and isinstance(right.value, str)):
            return None
        seg = right.value.strip().strip("/")
        if not seg or len(seg) > 120 or "\n" in seg:
            return None
        parts.append(seg)
        cur = cur.left
    if isinstance(cur, ast.Constant) and isinstance(cur.value, str):
        head = cur.value.strip().strip("/")
        if head and len(head) <= 120 and "\n" not in head:
            parts.append(head)
    if len(parts) < 2 and not (
        len(parts) == 1 and ("/" in parts[0] or parts[0].endswith(_PATH_LITERAL_EXTS))
    ):
        return None
    parts.reverse()
    return "/".join(parts)


def _extract_refs(tree: ast.AST, current_module: str) -> tuple[set[str], set[str]]:
    """Return `(module_refs, literal_path_refs)` from an AST."""
    mod_refs: set[str] = set()
    path_refs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod_refs.add(alias.name)
                if "." in alias.name:
                    mod_refs.add(alias.name.rsplit(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = current_module.split(".")
                parent = parts[: -node.level] if node.level <= len(parts) else []
                base = ".".join(parent + ([base] if base else []))
            if base:
                mod_refs.add(base)
                for alias in node.names:
                    mod_refs.add(f"{base}.{alias.name}")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            joined = _extract_div_path_chain(node)
            if joined:
                path_refs.add(joined)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            raw = node.value.strip()
            if not raw or len(raw) > 220 or "\n" in raw:
                continue
            norm = raw.replace("/", ".").removeprefix("backend.").removesuffix(".py")
            if norm.startswith(("app.", "scripts.", "tests.")):
                mod_refs.add(norm)
                if norm.count(".") >= 2:
                    mod_refs.add(norm.rsplit(".", 1)[0])
            if "/" in raw or raw.endswith(_PATH_LITERAL_EXTS):
                path_refs.add(raw)
    return mod_refs, path_refs


def _build_dependency_index(
    root: Path,
) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, str], bool]:
    mod_deps: dict[str, set[str]] = {}
    path_deps: dict[str, set[str]] = {}
    mod_to_repo_path: dict[str, str] = {}
    parse_error = False
    for rel_dir in ("backend/app", "backend/scripts", "backend/tests"):
        base_dir = root / rel_dir
        if not base_dir.is_dir():
            continue
        for file_path in sorted(base_dir.rglob("*.py")):
            if "__pycache__" in file_path.parts:
                continue
            repo_rel = file_path.relative_to(root).as_posix()
            mod = module_name(repo_rel)
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)
                    tree = ast.parse(file_path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeError, OSError):
                parse_error = True
                continue
            m_refs, p_refs = _extract_refs(tree, mod)
            mod_deps[mod] = m_refs
            path_deps[mod] = p_refs
            mod_to_repo_path[mod] = repo_rel
    return mod_deps, path_deps, mod_to_repo_path, parse_error


def _is_test_module(repo_rel: str) -> bool:
    name = Path(repo_rel).name
    return repo_rel.startswith("backend/tests/") and name.startswith("test_") and name.endswith(".py")


def _module_lookup_keys(target_mod: str) -> tuple[str, ...]:
    keys = [target_mod]
    for root_prefix in ("tests.", "scripts."):
        if target_mod.startswith(root_prefix):
            keys.append(target_mod.removeprefix(root_prefix))
    return tuple(keys)


def _index_ref_prefixes(rev: dict[str, set[str]], owner_mod: str, refs: set[str]) -> None:
    """Index ``owner_mod`` by each ref and every dotted prefix matching ``r.startswith(cand + '.')``."""
    for ref in refs:
        rev.setdefault(ref, set()).add(owner_mod)
        idx = ref.find(".")
        while idx != -1:
            rev.setdefault(ref[:idx], set()).add(owner_mod)
            idx = ref.find(".", idx + 1)


def _build_reverse_indices(
    mod_deps: dict[str, set[str]],
    mod_to_repo_path: dict[str, str],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Build O(1) lookup tables `(rev_test_deps, rev_caller_deps)` equivalent to `_matches_changed_module`."""
    rev_test_deps: dict[str, set[str]] = {}
    rev_caller_deps: dict[str, set[str]] = {}
    for mod, refs in mod_deps.items():
        if mod.startswith("tests."):
            _index_ref_prefixes(rev_test_deps, mod, refs)
        else:
            rel_path = mod_to_repo_path.get(mod, "")
            if rel_path not in GLOBAL_HUBS and not rel_path.endswith("/__init__.py"):
                _index_ref_prefixes(rev_caller_deps, mod, refs)
    return rev_test_deps, rev_caller_deps


def _matches_changed_module(refs: set[str], target_mod: str) -> bool:
    for cand in _module_lookup_keys(target_mod):
        if cand in refs:
            return True
        prefix = cand + "."
        if any(r.startswith(prefix) for r in refs):
            return True
    return False


def _is_doc_or_notes_path(repo_rel: str) -> bool:
    if repo_rel.startswith(("docs/", "alex-inbox/")):
        return True
    return "/" not in repo_rel and repo_rel.endswith(".md")


def _doc_ref_matches(repo_rel: str, ref: str) -> bool:
    name = Path(repo_rel).name
    if ref == repo_rel or ref.endswith("/" + repo_rel) or ("/" in repo_rel and repo_rel in ref):
        return True
    if ref == name or ref.endswith("/" + name):
        return True
    trimmed = ref.rstrip("/")
    if trimmed.startswith(("docs/", "alex-inbox/")) and repo_rel.startswith(trimmed + "/"):
        return True
    return False


def _propagate_test_closure(
    seed_mods: set[str],
    mod_deps: dict[str, set[str]],
    rev_test_deps: dict[str, set[str]] | None = None,
) -> set[str]:
    if rev_test_deps is None:
        rev_test_deps = {}
        for mod, refs in mod_deps.items():
            if mod.startswith("tests."):
                _index_ref_prefixes(rev_test_deps, mod, refs)
    affected = set(seed_mods)
    queue: deque[str] = deque(seed_mods)
    while queue:
        cur = queue.popleft()
        for key in _module_lookup_keys(cur):
            for dep in rev_test_deps.get(key, ()):
                if dep not in affected:
                    affected.add(dep)
                    queue.append(dep)
    return affected


def _is_migration_or_models(repo_rel: str) -> bool:
    if repo_rel.startswith(("backend/alembic/", "alembic/")) or "/alembic/" in repo_rel:
        return True
    if repo_rel.endswith("alembic.ini") or "/migrations/" in repo_rel or repo_rel.startswith("migrations/"):
        return True
    if repo_rel.startswith("backend/app/models/"):
        return True
    return False


def _forces_full_pr(repo_rel: str) -> bool:
    name = Path(repo_rel).name
    if repo_rel.startswith((".github/", ".claude/", ".Codex/")):
        return True
    if re.fullmatch(r"(?:.*/)?requirements[^/]*\.txt", repo_rel):
        return True
    if name in ("conftest.py", "Procfile", "runtime.txt", "app.json"):
        return True
    if repo_rel in GLOBAL_HUBS or repo_rel in FORCED_FULL_SCRIPTS or repo_rel.startswith("backend/app/config/"):
        return True
    if repo_rel.startswith("backend/") and repo_rel.endswith("/__init__.py"):
        return True
    return False


def _needs_dependency_index(root: Path, repo_rel: str, scope: str) -> bool:
    """Return True when `repo_rel` can inspect the import/path graph for dependents."""
    if _forces_full_pr(repo_rel):
        return False
    if repo_rel.startswith("ios/"):
        return False
    if scope == "frontend" and repo_rel.startswith("frontend/"):
        return False
    if _is_test_module(repo_rel):
        return False
    if _is_doc_or_notes_path(repo_rel) or repo_rel.startswith("frontend/"):
        return True
    return (
        repo_rel.endswith(".py")
        and repo_rel.startswith(("backend/app/", "backend/scripts/", "backend/tests/"))
        and (root / repo_rel).is_file()
    )


def _load_shard_weights(root: Path) -> tuple[dict[str, float], float, float]:
    """Return `(per_file_weights, default_weight, target_shard_weight)` from CI shard hints."""
    durations_path = root / "backend" / "scripts" / "ci_shard_durations.json"
    default_weight = DEFAULT_SHARD_WEIGHT
    weights: dict[str, float] = {}
    if durations_path.is_file():
        try:
            payload = json.loads(durations_path.read_text(encoding="utf-8"))
            raw_files = payload.get("files") if isinstance(payload, dict) else None
            if isinstance(raw_files, dict):
                weights = {
                    str(k): float(v)
                    for k, v in raw_files.items()
                    if isinstance(k, str) and isinstance(v, (int, float)) and float(v) > 0
                }
            if isinstance(payload, dict) and isinstance(payload.get("default_weight"), (int, float)):
                default_weight = max(0.1, float(payload["default_weight"]))
        except (OSError, json.JSONDecodeError, ValueError):
            weights = {}
    total_weight = sum(weights.values())
    if total_weight <= 0:
        total_weight = MAX_PR_SHARDS * TARGET_TESTS_PER_SHARD * default_weight
    target_shard_weight = max(default_weight, total_weight / MAX_PR_SHARDS)
    return weights, default_weight, target_shard_weight


def plan_pr_shards(
    tests: list[str],
    root: Path,
    *,
    max_shards: int = MAX_PR_SHARDS,
) -> tuple[int, list[list[str]]]:
    """Pack impacted non-PG tests into `1..max_shards-1` disjoint LPT bins, or return `(max_shards, [])`."""
    unique = sorted(set(tests))
    if not unique:
        return 0, []
    weights, default_weight, target_shard_weight = _load_shard_weights(root)
    impacted_weight = sum(weights.get(t, default_weight) for t in unique)
    by_weight = math.ceil(impacted_weight / target_shard_weight)
    by_count = math.ceil(len(unique) / TARGET_TESTS_PER_SHARD)
    k = max(1, by_weight, by_count)
    if k >= max_shards:
        return max_shards, []
    k = min(k, len(unique))
    ordered = sorted(unique, key=lambda f: (-weights.get(f, default_weight), f))
    bins: list[list[str]] = [[] for _ in range(k)]
    loads = [0.0] * k
    for path in ordered:
        idx = loads.index(min(loads))
        bins[idx].append(path)
        loads[idx] += weights.get(path, default_weight)
    non_empty = [sorted(b) for b in bins if b]
    return len(non_empty), non_empty


def analyze_pr_impact(
    root: Path,
    changed: list[str],
    *,
    scope: str = "full",
    _index: tuple[dict[str, set[str]], dict[str, set[str]], dict[str, str], bool] | None = None,
) -> dict[str, object]:
    """Classify PR test impact: returns `{pr_mode, pr_tests, pr_shards, pr_shard_bins, run_db_groups}`."""
    clean_changed = [p.strip() for p in changed if p.strip()]
    if not clean_changed:
        return {"pr_mode": "full_pr", "pr_tests": [], "pr_shards": MAX_PR_SHARDS, "pr_shard_bins": [], "run_db_groups": True}
    if scope == "native":
        return {"pr_mode": "none", "pr_tests": [], "pr_shards": 0, "pr_shard_bins": [], "run_db_groups": False}
    if scope == "frontend" and all(p.startswith("frontend/") for p in clean_changed):
        return {"pr_mode": "none", "pr_tests": [], "pr_shards": 0, "pr_shard_bins": [], "run_db_groups": False}

    if any(_is_migration_or_models(p) for p in clean_changed):
        return {"pr_mode": "full_pr", "pr_tests": [], "pr_shards": MAX_PR_SHARDS, "pr_shard_bins": [], "run_db_groups": True}

    run_db_groups = any(
        p in (
            ".github/ci-postgres-groups.json",
            ".github/scripts/provision-pg-trgm.py",
            ".github/scripts/run-pg-junit-gate.sh",
        )
        or (_is_test_module(p) and is_pg_only_test(p.removeprefix("backend/")))
        for p in clean_changed
    )
    force_full_pr = any(_forces_full_pr(p) for p in clean_changed)
    if force_full_pr and not any(_needs_dependency_index(root, p, scope) for p in clean_changed):
        return {"pr_mode": "full_pr", "pr_tests": [], "pr_shards": MAX_PR_SHARDS, "pr_shard_bins": [], "run_db_groups": run_db_groups}

    mod_deps, path_deps, mod_to_repo_path, parse_error = (
        _index if _index is not None else _build_dependency_index(root)
    )
    if parse_error:
        return {"pr_mode": "full_pr", "pr_tests": [], "pr_shards": MAX_PR_SHARDS, "pr_shard_bins": [], "run_db_groups": True}

    rev_test_deps, rev_caller_deps = _build_reverse_indices(mod_deps, mod_to_repo_path)
    test_path_deps: list[tuple[str, set[str]]] = [
        (mod_to_repo_path[mod].removeprefix("backend/"), p_refs)
        for mod, p_refs in path_deps.items()
        if _is_test_module(mod_to_repo_path.get(mod, ""))
    ]

    selected: set[str] = set()
    for repo_rel in clean_changed:
        # Ignore pure frontend/ios files beside placed backend/doc edits when frontend-build/native handles them.
        if repo_rel.startswith("ios/"):
            continue
        if scope == "frontend" and repo_rel.startswith("frontend/"):
            continue
        if _is_doc_or_notes_path(repo_rel):
            doc_seed_mods = {
                mod
                for mod, p_refs in path_deps.items()
                if any(_doc_ref_matches(repo_rel, ref) for ref in p_refs)
            }
            if not doc_seed_mods:
                continue
            affected_doc = _propagate_test_closure(doc_seed_mods, mod_deps, rev_test_deps)
            doc_tests = {
                mod_to_repo_path[mod].removeprefix("backend/")
                for mod in affected_doc
                if _is_test_module(mod_to_repo_path.get(mod, ""))
            }
            if any(is_pg_only_test(t) for t in doc_tests):
                run_db_groups = True
            selected.update(t for t in doc_tests if not is_pg_only_test(t))
            continue
        if repo_rel.startswith("frontend/"):
            # Cross-tier frontend file (scope != frontend): find backend tests referencing this path.
            tokens = {repo_rel, Path(repo_rel).name}
            matched_ct = {
                rel_path
                for rel_path, p_refs in test_path_deps
                if any(any(tok == ref or ref.endswith("/" + tok) or tok in ref for tok in tokens) for ref in p_refs)
            }
            if not matched_ct:
                force_full_pr = True
                continue
            if any(is_pg_only_test(t) for t in matched_ct):
                run_db_groups = True
            selected.update(t for t in matched_ct if not is_pg_only_test(t))
            continue

        if _is_test_module(repo_rel):
            backend_rel = repo_rel.removeprefix("backend/")
            if not (root / repo_rel).is_file():
                # Deleted test file: run full PR gate rather than guessing impact.
                if is_pg_only_test(backend_rel):
                    run_db_groups = True
                force_full_pr = True
                continue
            if is_pg_only_test(backend_rel):
                run_db_groups = True
            else:
                selected.add(backend_rel)
            continue

        if _forces_full_pr(repo_rel):
            force_full_pr = True
            continue

        if not (
            repo_rel.endswith(".py")
            and repo_rel.startswith(("backend/app/", "backend/scripts/", "backend/tests/"))
            and (root / repo_rel).is_file()
        ):
            # Any non-Python or unmapped backend/tool/script file falls back to full suite.
            force_full_pr = True
            continue

        target = module_name(repo_rel)
        direct_callers: set[str] = set()
        for key in _module_lookup_keys(target):
            direct_callers.update(rev_caller_deps.get(key, ()))
        affected_for_file = _propagate_test_closure(
            {target, *direct_callers}, mod_deps, rev_test_deps
        )

        tokens = {repo_rel, target}
        file_tests: set[str] = set()
        for mod in affected_for_file:
            rel_path = mod_to_repo_path.get(mod, "")
            if _is_test_module(rel_path):
                file_tests.add(rel_path.removeprefix("backend/"))
        for rel_path, p_refs in test_path_deps:
            if any(
                any(tok == ref or ref.endswith("/" + tok) or tok in ref for tok in tokens)
                for ref in p_refs
            ):
                file_tests.add(rel_path)

        if any(is_pg_only_test(t) for t in file_tests):
            run_db_groups = True

        if len(direct_callers) > MAX_APP_FANOUT or not file_tests:
            # High-fanout hub or module with zero placed tests -> fail closed to full suite,
            # after recording any reachable Postgres-only dependents and continuing to check siblings.
            force_full_pr = True
            continue
        non_pg_for_file = {t for t in file_tests if not is_pg_only_test(t)}
        if not non_pg_for_file:
            # Non-test backend module whose placed tests are exclusively PG-only fails closed to full suite.
            force_full_pr = True
            run_db_groups = True
            continue
        selected.update(non_pg_for_file)

    if force_full_pr:
        return {"pr_mode": "full_pr", "pr_tests": [], "pr_shards": MAX_PR_SHARDS, "pr_shard_bins": [], "run_db_groups": run_db_groups}

    if (
        not selected
        and not run_db_groups
        and all(
            _is_doc_or_notes_path(p)
            or p.startswith("ios/")
            or (scope == "frontend" and p.startswith("frontend/"))
            for p in clean_changed
        )
    ):
        return {"pr_mode": "none", "pr_tests": [], "pr_shards": 0, "pr_shard_bins": [], "run_db_groups": False}

    filtered = {
        rel
        for rel in selected
        if not is_pg_only_test(rel)
        and (root / "backend" / rel).is_file()
    }
    if (root / "backend" / "tests" / "test_startup.py").is_file():
        filtered.add("tests/test_startup.py")
    if (
        any(p.startswith(("backend/scripts/", "scripts/")) for p in clean_changed)
        and (root / "backend" / "tests" / "test_agent_origin_outbound_tag.py").is_file()
    ):
        filtered.add("tests/test_agent_origin_outbound_tag.py")

    if len(filtered) > MAX_SUBSET_TESTS:
        k, bins = plan_pr_shards(sorted(filtered), root)
        if k >= MAX_PR_SHARDS or not bins:
            return {"pr_mode": "full_pr", "pr_tests": [], "pr_shards": MAX_PR_SHARDS, "pr_shard_bins": [], "run_db_groups": run_db_groups}
        return {
            "pr_mode": "sliced",
            "pr_tests": [],
            "pr_shards": k,
            "pr_shard_bins": bins,
            "run_db_groups": run_db_groups,
        }

    return {
        "pr_mode": "subset",
        "pr_tests": sorted(filtered),
        "pr_shards": 0,
        "pr_shard_bins": [],
        "run_db_groups": run_db_groups,
    }


def _strip_js_comments(src: str) -> str:
    """Remove // and /* */ comments while preserving string/template literals."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = src[i]
                out.append(c)
                if c == "\\":
                    i += 1
                    if i < n:
                        out.append(src[i])
                elif c == quote:
                    break
                i += 1
            i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_QUOTED_PATH_RE = re.compile(r"""(['"`])([^'"`\n]+)\1""")
_CALL_START_RE = re.compile(r"""\b(?:join|resolve)\s*\(""")
_VAR_BASE_RE = re.compile(r"""\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:path\.)?(?:join|resolve)\s*\(""")
BACKEND_TO_FRONTEND_MANIFEST = ".github/ci-backend-to-frontend-tests.txt"


def _iter_balanced_call_args(src: str, start_re: re.Pattern[str]) -> list[tuple[re.Match[str], str]]:
    results: list[tuple[re.Match[str], str]] = []
    for m in start_re.finditer(src):
        idx = m.end()
        depth = 1
        n = len(src)
        while idx < n and depth > 0:
            ch = src[idx]
            if ch in ("'", '"', "`"):
                q = ch
                idx += 1
                while idx < n:
                    c = src[idx]
                    if c == "\\":
                        idx += 2
                        continue
                    if c == q:
                        break
                    idx += 1
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    results.append((m, src[m.end():idx]))
                    break
            idx += 1
    return results


def _normalize_cross_tier_ref(raw: str, *, allow_bain_luck: bool) -> str | None:
    cleaned = re.sub(r"\$\{[^}]+\}/?", "", raw.strip()).lstrip("./")
    while cleaned.startswith("../"):
        cleaned = cleaned[3:]
    for prefix in ("backend/", "ios/"):
        if prefix in cleaned:
            idx = cleaned.index(prefix)
            candidate = cleaned[idx:]
            if "/" in candidate and any(ch not in " \t" for ch in candidate.split("/", 1)[1]):
                return candidate
    if allow_bain_luck and cleaned.startswith("Bain Luck/"):
        return "ios/" + cleaned
    return None


def _extract_segments_ref(parts: list[str]) -> str | None:
    for idx, part in enumerate(parts):
        if part in ("backend", "ios") and idx + 1 < len(parts):
            subparts = [p.strip("/") for p in parts[idx:] if p.strip("/")]
            if len(subparts) >= 2:
                return "/".join(subparts)
    return None


def _extract_frontend_cross_tier_refs(src: str) -> set[str]:
    stripped = _strip_js_comments(src)
    allow_bain_luck = bool(re.search(r"""['"`][^'"`\n]*\bios\b""", stripped))
    refs: set[str] = set()
    for _, raw in _QUOTED_PATH_RE.findall(stripped):
        norm = _normalize_cross_tier_ref(raw, allow_bain_luck=allow_bain_luck)
        if norm:
            refs.add(norm)

    base_vars: dict[str, str] = {}
    for m, call_args in _iter_balanced_call_args(stripped, _VAR_BASE_RE):
        parts = [val for _, val in _QUOTED_PATH_RE.findall(call_args)]
        seg_ref = _extract_segments_ref(parts)
        if seg_ref:
            base_vars[m.group(1)] = seg_ref
        elif "backend" in parts:
            idx = parts.index("backend")
            tail = [p.strip("/") for p in parts[idx:] if p.strip("/")]
            if tail:
                base_vars[m.group(1)] = "/".join(tail)

    for _, call_args in _iter_balanced_call_args(stripped, _CALL_START_RE):
        parts = [val for _, val in _QUOTED_PATH_RE.findall(call_args)]
        seg_ref = _extract_segments_ref(parts)
        if seg_ref:
            refs.add(seg_ref)
        first_ident = re.match(r"^\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*,", call_args)
        if first_ident and first_ident.group(1) in base_vars and parts:
            base = base_vars[first_ident.group(1)].rstrip("/")
            subparts = [p.strip("/") for p in parts if p.strip("/")]
            if subparts:
                refs.add(f"{base}/{'/'.join(subparts)}")
    return refs


def load_backend_to_frontend_manifest(root: Path) -> list[tuple[str, str]]:
    """Parse `.github/ci-backend-to-frontend-tests.txt` (`<backend-path> -> <__tests__/...>`)."""
    manifest = root / BACKEND_TO_FRONTEND_MANIFEST
    if not manifest.is_file():
        return []
    entries: list[tuple[str, str]] = []
    for raw in manifest.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "->" not in line:
            continue
        be_path, fe_test = (part.strip() for part in line.split("->", 1))
        if be_path and fe_test:
            entries.append((be_path, fe_test))
    return entries


def select_manifest_backend_web_tests(root: Path, changed: list[str]) -> tuple[list[str], list[str]]:
    """Return `(non_build_tests, build_tests)` matched via `.github/ci-backend-to-frontend-tests.txt`."""
    targets = [p.strip() for p in changed if p.strip().startswith("backend/")]
    if not targets:
        return [], []
    entries = load_backend_to_frontend_manifest(root)
    if not entries:
        return [], []

    matched_non_build: set[str] = set()
    matched_build: set[str] = set()
    for be_path, fe_test in entries:
        is_dir = be_path.endswith("/")
        clean = be_path.rstrip("/")
        hit = any(
            (p.startswith(clean + "/") if is_dir else p == clean)
            for p in targets
        )
        if not hit:
            continue
        if _frontend_test_needs_build(root, fe_test):
            matched_build.add(fe_test)
        else:
            matched_non_build.add(fe_test)
    return sorted(matched_non_build), sorted(matched_build)


def iter_frontend_cross_tier_refs(root: Path) -> list[tuple[str, set[str]]]:
    """Return `(relative_test_path, extracted_cross_tier_refs)` pairs for `frontend/__tests__/`."""
    tests_root = root / "frontend" / "__tests__"
    if not tests_root.is_dir():
        return []
    fe_root = root / "frontend"
    pairs: list[tuple[str, set[str]]] = []
    for path in sorted(tests_root.rglob("*")):
        if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".jsx"}:
            continue
        name = path.name
        if ".test." not in name and ".spec." not in name:
            continue
        src = path.read_text(encoding="utf-8", errors="ignore")
        refs = _extract_frontend_cross_tier_refs(src)
        if refs:
            pairs.append((path.relative_to(fe_root).as_posix(), refs))
    return pairs


def _frontend_test_needs_build(root: Path, test_rel: str) -> bool:
    """True when a frontend Jest reader test requires `npm run build` (.next output)."""
    path = root / "frontend" / test_rel
    if not path.is_file():
        return False
    src = path.read_text(encoding="utf-8", errors="ignore")
    return ".next/static/" in src or "compiledCss" in src


def select_frontend_path_readers(root: Path, changed: list[str]) -> list[str]:
    """Return frontend Jest test files under `frontend/__tests__/` reading changed `backend/` or `ios/` paths."""
    targets = [p.strip() for p in changed if p.strip().startswith(("backend/", "ios/"))]
    if not targets:
        return []

    dir_cache: dict[str, bool] = {}

    def _is_dir(rel: str) -> bool:
        clean = rel.rstrip("/")
        if clean not in dir_cache:
            dir_cache[clean] = (root / clean).is_dir()
        return dir_cache[clean]

    matched: list[str] = []
    for test_rel, refs in iter_frontend_cross_tier_refs(root):
        hit = False
        for changed_path in targets:
            for ref in refs:
                ref_clean = ref.rstrip("/")
                if changed_path == ref_clean:
                    hit = True
                    break
                if (ref.endswith("/") or _is_dir(ref_clean)) and changed_path.startswith(ref_clean + "/"):
                    hit = True
                    break
            if hit:
                break
        if hit:
            matched.append(test_rel)
    return matched


def select_pr_impact_tests(
    root: Path,
    changed: list[str],
    *,
    scope: str = "full",
) -> list[str]:
    """Compatibility helper returning `pr_tests` list."""
    return list(analyze_pr_impact(root, changed, scope=scope)["pr_tests"])  # type: ignore[arg-type]


def git_changed_files(root: Path, base: str, head: str) -> list[str]:
    if not base or set(base) == {"0"} or not head:
        return []
    proc = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", "--no-renames", base, head],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--scope", default="full")
    parser.add_argument("--root", default=".")
    parser.add_argument("--plan-out", help="Optional path to write PR shard plan JSON")
    parser.add_argument("--json", action="store_true", dest="json_only")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    changed = git_changed_files(root, args.base, args.head)
    analysis = analyze_pr_impact(root, changed, scope=args.scope)

    if args.plan_out:
        plan_path = Path(args.plan_out)
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(
            json.dumps(
                {
                    "mode": analysis["pr_mode"],
                    "shards": analysis["pr_shards"],
                    "bins": analysis["pr_shard_bins"],
                }
            ),
            encoding="utf-8",
        )

    has_frontend = any(p.startswith("frontend/") for p in changed)
    has_ios = any(p.startswith("ios/") for p in changed)
    if args.scope == "frontend" or has_frontend:
        manifest_non_build: list[str] = []
        manifest_build: list[str] = []
        raw_frontend_readers: list[str] = []
    else:
        manifest_non_build, manifest_build = select_manifest_backend_web_tests(root, changed)
        raw_frontend_readers = select_frontend_path_readers(root, changed)
    # #14167 / #10708 already run `__tests__/ios/` when `has_ios` or `scope == 'native'`.
    deduped_readers = [
        p
        for p in raw_frontend_readers
        if not ((has_ios or args.scope == "native") and p.startswith("__tests__/ios/"))
    ]
    # #15349: run non-build backend-to-frontend manifest suites in their own small parallel job;
    # keep `.next/static/` bundle readers routed to `frontend-build`.
    backend_web_tests = sorted(set(manifest_non_build))
    backend_web_set = set(backend_web_tests)
    frontend_build_reader_tests = sorted(
        set(manifest_build)
        | {p for p in deduped_readers if _frontend_test_needs_build(root, p)}
    )
    frontend_reader_tests = [
        p
        for p in deduped_readers
        if not _frontend_test_needs_build(root, p) and p not in backend_web_set
    ]
    needs_frontend_build = bool(frontend_build_reader_tests)

    if args.json_only:
        print(
            json.dumps(
                {
                    **analysis,
                    "has_frontend": has_frontend,
                    "has_ios": has_ios,
                    "backend_web_tests": backend_web_tests,
                    "frontend_reader_tests": frontend_reader_tests,
                    "frontend_build_reader_tests": frontend_build_reader_tests,
                    "needs_frontend_build": needs_frontend_build,
                }
            )
        )
        return 0

    payload = (
        f"pr_mode={analysis['pr_mode']}\n"
        f"pr_tests={json.dumps(analysis['pr_tests'])}\n"
        f"pr_shards={analysis['pr_shards']}\n"
        f"run_db_groups={str(bool(analysis['run_db_groups'])).lower()}\n"
        f"has_frontend={str(has_frontend).lower()}\n"
        f"has_ios={str(has_ios).lower()}\n"
        f"backend_web_tests={json.dumps(backend_web_tests)}\n"
        f"frontend_reader_tests={json.dumps(frontend_reader_tests)}\n"
        f"needs_frontend_build={str(needs_frontend_build).lower()}\n"
    )
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(payload)
    print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
