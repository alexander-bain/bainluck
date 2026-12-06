"""Select bounded cross-tier Jest tests for server-only master pushes (#668 Item 4).

Mirrors #14355/`tools/release/pr_impact_tests.py` for the website's `frontend-build`
job on `master` pushes:
- Any change to `frontend/**`, workflow/infra files (`.github/`, `.claude/`,
  `.Codex/`, root configs/lockfiles, or unplaced paths), empty/unreadable diffs,
  or unresolved deploy bases fails closed to `frontend_mode=full`.
- Non-frontend changes (`backend/**`, `ios/**`, `docs/**`, `alex-inbox/**`,
  `tools/**`, root `*.md`) inspect every file under `frontend/__tests__/`,
  propagating through JS/TS helper imports and spawned/referenced Python scripts
  under `backend/`.
- Zero matched Jest files -> `frontend_mode=skip` (`frontend_tests=[]`).
- Any matched Jest file that reads `.next/` build output (or imports a helper
  that does) fails closed to `frontend_mode=full`.
- Non-empty matched non-`.next` Jest files -> `frontend_mode=subset` with the
  exact `frontend/`-relative `__tests__/...` list.
"""
from __future__ import annotations

import argparse
import ast
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import warnings

DEFAULT_SUBSET_EXTS = (".ts", ".tsx", ".js", ".jsx")
TEST_FILE_RE = re.compile(r"\.test\.[tj]sx?$")
PATH_LITERAL_RE = re.compile(
    r"""["'`]((?:backend|ios|docs|alex-inbox|tools)/[A-Za-z0-9_./-]+/?)["'`]"""
)
JOIN_CALL_RE = re.compile(
    r"""path\.(?:join|resolve)\([^)]*["'`](backend|ios|docs|alex-inbox|tools)["'`][^)]*\)"""
)
QUOTED_STR_RE = re.compile(r"""["'`]([A-Za-z0-9_./-]{1,180})["'`]""")
JS_REL_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[\s\S]*?from\s+)?|require\s*\()\s*["'](\.[^"']+)["']"""
)
BUILD_OUTPUT_MARKERS = (".next/", "readCompiledCss", "compiledCss", "STATIC_CHUNKS")

FORCED_FULL_ROOT_FILES = frozenset(
    {
        "package.json",
        "package-lock.json",
        "tsconfig.json",
        "Procfile",
        "runtime.txt",
        "app.json",
    }
)


def _is_placed_non_frontend(repo_rel: str) -> bool:
    if repo_rel.startswith(("backend/", "ios/", "docs/", "alex-inbox/", "tools/")):
        return True
    return "/" not in repo_rel and repo_rel.endswith(".md")


def _forces_full(repo_rel: str) -> bool:
    if repo_rel.startswith(("frontend/", ".github/", ".claude/", ".Codex/")):
        return True
    if repo_rel in FORCED_FULL_ROOT_FILES:
        return True
    return not _is_placed_non_frontend(repo_rel)


def _resolve_js_import(src_file: Path, spec: str, known: set[Path]) -> Path | None:
    base = (src_file.parent / spec).resolve()
    candidates = [base]
    for ext in DEFAULT_SUBSET_EXTS:
        candidates.append(Path(str(base) + ext))
    for ext in DEFAULT_SUBSET_EXTS:
        candidates.append(base / f"index{ext}")
    for cand in candidates:
        if cand in known:
            return cand
    return None


def _python_module_from_repo_path(repo_rel: str) -> str | None:
    if not (repo_rel.startswith("backend/") and repo_rel.endswith(".py")):
        return None
    mod = repo_rel.removeprefix("backend/").removesuffix(".py").replace("/", ".")
    return mod.removesuffix(".__init__")


def _extract_python_imports(tree: ast.AST, current_mod: str) -> set[str]:
    refs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = current_mod.split(".")
                parent = parts[: -node.level] if node.level <= len(parts) else []
                base = ".".join(parent + ([base] if base else []))
            if base:
                refs.add(base)
                for alias in node.names:
                    refs.add(f"{base}.{alias.name}")
    return refs


def _backend_module_index(root: Path) -> tuple[dict[str, set[str]], dict[str, str]]:
    """Map `repo_rel -> set[imported_backend_repo_rel]` for `backend/{app,scripts}/*.py`."""
    mod_to_rel: dict[str, str] = {}
    raw_imports: dict[str, set[str]] = {}
    for sub in ("backend/app", "backend/scripts"):
        base = root / sub
        if not base.is_dir():
            continue
        for py_file in sorted(base.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel = py_file.relative_to(root).as_posix()
            mod = _python_module_from_repo_path(rel)
            if not mod:
                continue
            mod_to_rel[mod] = rel
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)
                    tree = ast.parse(py_file.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeError, OSError):
                continue
            raw_imports[rel] = _extract_python_imports(tree, mod)
    edges: dict[str, set[str]] = {}
    for rel, imps in raw_imports.items():
        targets: set[str] = set()
        for imp in imps:
            if imp in mod_to_rel:
                targets.add(mod_to_rel[imp])
            elif "." in imp:
                parent = imp.rsplit(".", 1)[0]
                if parent in mod_to_rel:
                    targets.add(mod_to_rel[parent])
        edges[rel] = targets
    return edges, mod_to_rel


def _python_closure(seed_rels: set[str], edges: dict[str, set[str]]) -> set[str]:
    visited = set(seed_rels)
    queue: deque[str] = deque(seed_rels)
    while queue:
        cur = queue.popleft()
        for nxt in edges.get(cur, ()):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return visited


def _extract_file_refs(text: str) -> tuple[set[str], set[str], set[str]]:
    """Return `(path_refs, dir_prefixes, basename_tokens)` from a Jest/helper file."""
    path_refs: set[str] = set()
    dir_prefixes: set[str] = set()
    tokens: set[str] = set()

    for match in PATH_LITERAL_RE.findall(text):
        if match.endswith("/"):
            dir_prefixes.add(match)
        else:
            path_refs.add(match)
            if "." not in Path(match).name:
                dir_prefixes.add(match + "/")

    for match in JOIN_CALL_RE.finditer(text):
        segs = QUOTED_STR_RE.findall(match.group(0))
        root_seg = match.group(1)
        if root_seg in segs:
            idx = segs.index(root_seg)
            tail = [s.strip("/") for s in segs[idx:] if s.strip("/")]
            # Require >= 2 segments (`backend/scripts/...`) so `path.resolve(..., "backend")`
            # defining a base constant does not treat the entire directory as matched.
            if len(tail) >= 2:
                joined = "/".join(tail)
                if "." in tail[-1]:
                    path_refs.add(joined)
                else:
                    dir_prefixes.add(joined + "/")

    for q in QUOTED_STR_RE.findall(text):
        if "/" in q:
            path_refs.add(q.rstrip("/"))
            if q.endswith("/") or "." not in Path(q).name:
                dir_prefixes.add(q.rstrip("/") + "/")
        elif "." in q and not q.startswith("."):
            tokens.add(q)

    return path_refs, dir_prefixes, tokens


def _matches_changed_path(
    repo_rel: str,
    path_refs: set[str],
    dir_prefixes: set[str],
    tokens: set[str],
) -> bool:
    if repo_rel in path_refs:
        return True
    if any(repo_rel.startswith(prefix) for prefix in dir_prefixes):
        return True
    name = Path(repo_rel).name
    if name in tokens:
        return True
    for ref in path_refs:
        if repo_rel.endswith("/" + ref):
            return True
    return False


def analyze_frontend_impact(root: Path, changed: list[str]) -> dict[str, object]:
    """Classify server-side push impact on `frontend-build`: `skip`, `subset`, or `full`."""
    clean_changed = [p.strip() for p in changed if p.strip()]
    if not clean_changed:
        return {"frontend_mode": "full", "frontend_tests": []}
    if any(_forces_full(p) for p in clean_changed):
        return {"frontend_mode": "full", "frontend_tests": []}

    tests_root = root / "frontend" / "__tests__"
    if not tests_root.is_dir():
        return {"frontend_mode": "full", "frontend_tests": []}

    all_files = sorted(
        p.resolve()
        for ext in DEFAULT_SUBSET_EXTS
        for p in tests_root.rglob(f"*{ext}")
    )
    known_set = set(all_files)
    py_edges, _ = _backend_module_index(root)

    file_meta: dict[Path, dict[str, object]] = {}
    helper_to_tests: dict[Path, set[Path]] = {}
    needs_build_direct: dict[Path, bool] = {}

    for path in all_files:
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeError, OSError):
            return {"frontend_mode": "full", "frontend_tests": []}
        path_refs, dir_prefixes, tokens = _extract_file_refs(text)
        # Follow runtime Python imports only for `backend/scripts/*.py` executed as subprocesses.
        if any(tok in text for tok in ("execFileSync", "spawnSync", "execSync")):
            script_seeds = {
                r for r in path_refs if r.startswith("backend/scripts/") and r.endswith(".py")
            }
            if script_seeds:
                path_refs.update(_python_closure(script_seeds, py_edges))
        file_meta[path] = {
            "path_refs": path_refs,
            "dir_prefixes": dir_prefixes,
            "tokens": tokens,
        }
        needs_build_direct[path] = any(marker in text for marker in BUILD_OUTPUT_MARKERS)

        if TEST_FILE_RE.search(path.name):
            # Walk transitive relative helper imports within `frontend/__tests__/`.
            seen_imports = {path}
            q: deque[Path] = deque([path])
            while q:
                cur = q.popleft()
                cur_text = cur.read_text(encoding="utf-8", errors="ignore")
                for spec in JS_REL_IMPORT_RE.findall(cur_text):
                    dep = _resolve_js_import(cur, spec, known_set)
                    if dep is not None and dep not in seen_imports:
                        seen_imports.add(dep)
                        q.append(dep)
                        helper_to_tests.setdefault(dep, set()).add(path)

    matched_tests: set[Path] = set()
    for path in all_files:
        meta = file_meta[path]
        if any(
            _matches_changed_path(
                c,
                meta["path_refs"],  # type: ignore[arg-type]
                meta["dir_prefixes"],  # type: ignore[arg-type]
                meta["tokens"],  # type: ignore[arg-type]
            )
            for c in clean_changed
        ):
            if TEST_FILE_RE.search(path.name):
                matched_tests.add(path)
            else:
                dependents = helper_to_tests.get(path)
                if not dependents:
                    return {"frontend_mode": "full", "frontend_tests": []}
                matched_tests.update(dependents)

    if not matched_tests:
        return {"frontend_mode": "skip", "frontend_tests": []}

    # Propagate needs_build from imported helpers to each matched test.
    for test_path in matched_tests:
        if needs_build_direct.get(test_path):
            return {"frontend_mode": "full", "frontend_tests": []}
        for helper, tests in helper_to_tests.items():
            if test_path in tests and needs_build_direct.get(helper):
                return {"frontend_mode": "full", "frontend_tests": []}

    fe_dir = (root / "frontend").resolve()
    rel_tests = sorted(p.relative_to(fe_dir).as_posix() for p in matched_tests)
    return {"frontend_mode": "subset", "frontend_tests": rel_tests}


def git_changed_files(root: Path, base: str, head: str) -> list[str] | None:
    if not base or set(base) == {"0"} or not head:
        return None
    proc = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", "--no-renames", base, head],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def resolve_push_base(root: Path, push_base: str, head: str) -> tuple[str, bool]:
    """Run `.github/scripts/ci-deploy-base.sh` and fail closed unless production base is confirmed."""
    script = root / ".github" / "scripts" / "ci-deploy-base.sh"
    if not script.is_file():
        return push_base, False
    proc = subprocess.run(
        ["bash", str(script), push_base, head],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    resolved = proc.stdout.strip() or push_base
    confirmed = proc.returncode == 0 and bool(proc.stdout.strip()) and bool(
        re.search(r"production (?:already )?serves ", proc.stderr)
    )
    return resolved, confirmed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--root", default=".")
    parser.add_argument("--base-resolved", default="1")
    parser.add_argument("--resolve-push-base", action="store_true")
    parser.add_argument("--json", action="store_true", dest="json_only")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    base = args.base
    base_resolved = args.base_resolved == "1"
    if args.resolve_push_base:
        base, base_resolved = resolve_push_base(root, args.base, args.head)
    if not base_resolved:
        analysis: dict[str, object] = {"frontend_mode": "full", "frontend_tests": []}
    else:
        changed = git_changed_files(root, base, args.head)
        if changed is None:
            analysis = {"frontend_mode": "full", "frontend_tests": []}
        else:
            analysis = analyze_frontend_impact(root, changed)

    if args.json_only:
        print(json.dumps(analysis))
        return 0

    payload = (
        f"frontend_mode={analysis['frontend_mode']}\n"
        f"frontend_tests={json.dumps(analysis['frontend_tests'])}\n"
    )
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(payload)
    print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
