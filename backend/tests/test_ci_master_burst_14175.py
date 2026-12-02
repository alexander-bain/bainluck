"""#14175: master burst concurrency, per-commit isolation, and non-backwards deploy."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DEPLOY_BASE_SH = REPO_ROOT / ".github" / "scripts" / "ci-deploy-base.sh"
SUPERSEDED_SH = REPO_ROOT / ".github" / "scripts" / "ci-master-superseded.sh"
RELEASE_REQUIRED_SH = REPO_ROOT / ".github" / "scripts" / "heroku-release-required.sh"
WAIT_FULL_SH = REPO_ROOT / ".github" / "scripts" / "heroku-release-wait-full.sh"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), "-c", "commit.gpgsign=false", *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return proc.stdout.strip()


def _superseded(repo: Path, sha: str, remote: str = "origin") -> str:
    proc = subprocess.run(
        ["bash", str(SUPERSEDED_SH), sha],
        cwd=repo,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "CI_SUPERSEDED_REMOTE": remote},
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return proc.stdout.strip()


def _evaluate(expr, *, github: dict, needs: dict, parents_passed: bool = True):
    if expr is None or isinstance(expr, bool):
        return True if expr is None else expr
    raw = str(expr).strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", raw, re.S)
    src = (m.group(1) if m else raw).replace("&&", " and ").replace("||", " or ")
    src = src.replace(
        "github.event.pull_request.labels.*.name",
        "__pr_labels__",
    )
    roots = {"github": github, "needs": needs}

    def _ctx(match):
        parts = match.group(0).split(".")
        node = roots.get(parts[0])
        for part in parts[1:]:
            node = node.get(part) if isinstance(node, dict) else None
        return repr(node)

    src = re.sub(r"\b(?:github|needs)(?:\.[A-Za-z0-9_-]+)+", _ctx, src)
    labels = [
        item.get("name")
        for item in ((github.get("event") or {}).get("pull_request") or {}).get("labels") or []
    ]
    src = src.replace("__pr_labels__", repr(labels))
    src = src.replace("'true'", "'true'").replace("true", "True").replace("false", "False")
    src = re.sub(r"!(?!=)", " not ", src)
    env = {
        "cancelled": lambda: False,
        "always": lambda: True,
        "success": lambda: parents_passed,
        "contains": lambda seq, val: val in (seq or []),
        "startsWith": lambda val, prefix: str(val or "").startswith(prefix),
        "format": lambda fmt, *args: re.sub(r"\{(\d+)\}", lambda k: str(args[int(k.group(1))]), fmt),
    }
    return bool(eval(src, {"__builtins__": {}}, env))


def _evaluate_ci_graph(
    wf: dict,
    *,
    sha: str,
    scope: str,
    change_scope_superseded: str,
    fast_gate_superseded: str,
    release_required: str,
    wait_full: str,
):
    github = {
        "event_name": "push",
        "ref": "refs/heads/master",
        "sha": sha,
        "run_id": 9001,
        "event": {},
    }
    outputs = {
        "change-scope": {
            "scope": scope,
            "reuse": "false",
            "live": "false",
            "quarantine": '["tests/test_q.py::test_q"]',
            "superseded": change_scope_superseded,
        },
        "fast-gate": {"superseded": fast_gate_superseded},
        "release-required": {"required": release_required, "wait_full": wait_full},
        "deploy": {"deployed": "true", "prev_live_sha": "0" * 40},
        "deploy-after-full": {"deployed": "true", "prev_live_sha": "0" * 40},
    }
    states = {}

    def _eval_job(name: str):
        if name in states:
            return
        job = wf["jobs"][name]
        deps = [job["needs"]] if isinstance(job.get("needs"), str) else list(job.get("needs") or [])
        for dep in deps:
            _eval_job(dep)
        parents_passed = all(states[d] == "success" for d in deps)
        needs = {d: {"result": states[d], "outputs": outputs.get(d, {})} for d in deps}
        raw_if = str(job.get("if", "true"))
        explicit_status = bool(re.search(r"\b(?:always|cancelled|success|failure)\(", raw_if))
        enabled = (explicit_status or parents_passed) and _evaluate(
            job.get("if"),
            github=github,
            needs=needs,
            parents_passed=parents_passed,
        )
        states[name] = "success" if enabled else "skipped"

    for job_name in wf["jobs"]:
        _eval_job(job_name)
    return states


def _init_origin_and_work(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    subprocess.run(["git", "init", "--bare", "-q", "-b", "master", str(bare)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(bare), str(work)], check=True)
    _git(work, "config", "user.name", "Burst Test")
    _git(work, "config", "user.email", "burst@example.invalid")
    (work / "backend" / "app").mkdir(parents=True)
    (work / "docs").mkdir(parents=True)
    (work / "backend" / "app" / "core.py").write_text("V = 0\n", encoding="utf-8")
    (work / "docs" / "note.md").write_text("v0\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-qm", "base")
    _git(work, "push", "-q", "origin", "master")
    return bare, work


def _commit_push(work: Path, rel: str, content: str, msg: str, date_iso: str) -> str:
    path = work / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    _git(work, "add", rel)
    subprocess.run(
        ["git", "-C", str(work), "-c", "commit.gpgsign=false", "commit", "-qm", msg],
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "GIT_AUTHOR_DATE": date_iso,
            "GIT_COMMITTER_DATE": date_iso,
        },
        check=True,
    )
    _git(work, "push", "-q", "origin", "master")
    return _git(work, "rev-parse", "HEAD")


def test_ci_master_superseded_script_distinguishes_head_ancestor_diverged_and_missing(tmp_path: Path):
    _, work = _init_origin_and_work(tmp_path)
    c0 = _git(work, "rev-parse", "HEAD")
    c1 = _commit_push(work, "backend/app/core.py", "V = 1\n", "c1", "2024-06-01T14:45:00Z")

    assert _superseded(work, c0) == "true"
    assert _superseded(work, c1) == "false"
    assert _superseded(work, c1, remote="missing-remote") == "false"
    assert _superseded(work, "deadbeef" * 5) == "false"

    # Unmerged sibling branch descending from c0 is not superseded by c1.
    _git(work, "checkout", "-qb", "side", c0)
    (work / "backend" / "app" / "side.py").write_text("S = 1\n", encoding="utf-8")
    _git(work, "add", "backend/app/side.py")
    _git(work, "commit", "-qm", "side")
    side_sha = _git(work, "rev-parse", "HEAD")
    assert _superseded(work, side_sha) == "false"


def test_three_pushes_ten_seconds_apart_complete_head_without_cancelling_or_leaving_server_behind(tmp_path: Path):
    wf = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    # No per-job master concurrency group exists that can cancel a newer commit.
    for full_job in (
        "backend-tests",
        "shard-completeness",
        "database-integration",
        "flaky-canary",
        "search-recall",
        "frontend-build",
    ):
        assert "concurrency" not in wf["jobs"][full_job]

    bare, work = _init_origin_and_work(tmp_path)
    base_sha = _git(work, "rev-parse", "HEAD")
    shutil.copy2(RELEASE_REQUIRED_SH, work / "release-req.sh")
    shutil.copy2(WAIT_FULL_SH, work / "wait-full.sh")

    # Three pushes 10 seconds apart: C1 (docs-only), C2 (backend), C3 (head, docs-only over C2).
    c1 = _commit_push(work, "docs/note.md", "v1\n", "c1", "2024-06-01T14:45:00Z")
    c2 = _commit_push(work, "backend/app/core.py", "V = 2\n", "c2", "2024-06-01T14:45:10Z")
    c3 = _commit_push(work, "docs/note.md", "v3\n", "c3", "2024-06-01T14:45:20Z")

    # Local checkouts behind origin simulate C3 running before C1/C2 (adversarial queue order).
    c3_repo = tmp_path / "c3"
    subprocess.run(["git", "clone", "-q", str(bare), str(c3_repo)], check=True)
    _git(c3_repo, "checkout", "-q", c3)

    c1_repo = tmp_path / "c1"
    subprocess.run(["git", "clone", "-q", str(bare), str(c1_repo)], check=True)
    _git(c1_repo, "checkout", "-q", c1)

    c2_repo = tmp_path / "c2"
    subprocess.run(["git", "clone", "-q", str(bare), str(c2_repo)], check=True)
    _git(c2_repo, "checkout", "-q", c2)

    assert _superseded(c3_repo, c3) == "false"
    assert _superseded(c2_repo, c2) == "true"
    assert _superseded(c1_repo, c1) == "true"

    # C1 and C2 see C3 on master, so they skip full suite + deploys cleanly without cancelling C3.
    for stale_sha, scope in ((c1, "frontend"), (c2, "full")):
        stale_states = _evaluate_ci_graph(
            wf,
            sha=stale_sha,
            scope=scope,
            change_scope_superseded="true",
            fast_gate_superseded="true",
            release_required="true",
            wait_full="false",
        )
        assert stale_states["backend-tests"] == "skipped"
        assert stale_states["database-integration"] == "skipped"
        assert stale_states["frontend-build"] == "skipped"
        assert stale_states["deploy"] == "skipped"
        assert stale_states["deploy-after-full"] == "skipped"

    # C3 checks release-required from live base_sha..C3: sees C2's backend change and releases C3!
    req_proc = subprocess.run(
        ["bash", str(RELEASE_REQUIRED_SH), base_sha, c3],
        cwd=work,
        capture_output=True,
        text=True,
        check=True,
    )
    assert req_proc.stdout.strip() == "true"

    head_states = _evaluate_ci_graph(
        wf,
        sha=c3,
        scope="full",
        change_scope_superseded="false",
        fast_gate_superseded="false",
        release_required=req_proc.stdout.strip(),
        wait_full="false",
    )
    for job_name in (
        "change-scope",
        "fast-gate",
        "backend-tests",
        "shard-completeness",
        "database-integration",
        "search-recall",
        "frontend-build",
        "deploy",
    ):
        assert head_states[job_name] == "success", (job_name, head_states)
    assert head_states["deploy-after-full"] == "skipped"

    # If C2 already deployed before C3 (docs-only), release-required logs why nothing deploys.
    no_rel = subprocess.run(
        ["bash", str(RELEASE_REQUIRED_SH), c2, c3],
        cwd=work,
        capture_output=True,
        text=True,
        check=True,
    )
    assert no_rel.stdout.strip() == "false"
    assert "DECISION: false" in no_rel.stderr
    noop_states = _evaluate_ci_graph(
        wf,
        sha=c3,
        scope="frontend",
        change_scope_superseded="false",
        fast_gate_superseded="false",
        release_required=no_rel.stdout.strip(),
        wait_full="false",
    )
    assert noop_states["deploy"] == "skipped"
    assert noop_states["deploy-after-full"] == "skipped"


def test_ci_master_superseded_fails_safe_on_unreachable_remote_and_unfetchable_tip(tmp_path: Path):
    _, work = _init_origin_and_work(tmp_path)
    c1 = _commit_push(work, "backend/app/core.py", "V = 1\n", "c1", "2024-06-01T14:45:00Z")

    # 1. Unreachable remote -> fail safe to "false" (never suppress head run on query error).
    _git(work, "remote", "add", "unreachable", f"file://{tmp_path / 'does-not-exist.git'}")
    proc_unreachable = subprocess.run(
        ["bash", str(SUPERSEDED_SH), c1],
        cwd=work,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "CI_SUPERSEDED_REMOTE": "unreachable"},
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert proc_unreachable.stdout.strip() == "false"
    assert "could not query unreachable master" in proc_unreachable.stderr

    # 2. Remote returns a tip SHA that is absent locally and cannot be fetched -> fail safe "false".
    real_git = shutil.which("git")
    assert real_git is not None
    shim_dir = tmp_path / "git-shim"
    shim_dir.mkdir()
    shim = shim_dir / "git"
    shim.write_text(
        f"""#!/usr/bin/env sh
case "${{1:-}}" in
  ls-remote)
    printf 'ffffffffffffffffffffffffffffffffffffffff\\trefs/heads/master\\n'
    exit 0
    ;;
  fetch)
    exit 1
    ;;
  *)
    exec "{real_git}" "$@"
    ;;
esac
""",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    proc_unfetchable = subprocess.run(
        ["bash", str(SUPERSEDED_SH), c1],
        cwd=work,
        env={"PATH": f"{shim_dir}:/usr/bin:/bin:/usr/local/bin", "CI_SUPERSEDED_REMOTE": "origin"},
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert proc_unfetchable.stdout.strip() == "false"
    assert "unavailable locally" in proc_unfetchable.stderr


def test_unresolved_health_on_overtaken_server_commit_forces_full_and_release_required(tmp_path: Path):
    _, work = _init_origin_and_work(tmp_path)
    _commit_push(work, "backend/app/core.py", "V = 1\n", "base-c1", "2024-06-01T14:44:00Z")
    c2 = _commit_push(work, "backend/app/core.py", "V = 2\n", "c2-server", "2024-06-01T14:45:00Z")
    c3 = _commit_push(work, "docs/note.md", "v3\n", "c3-docs-head", "2024-06-01T14:45:10Z")

    # C2 is superseded by C3, so C2's own CI skips deploying C2.
    assert _superseded(work, c2) == "true"
    assert _superseded(work, c3) == "false"

    # C3's 10s `/api/health` check fails (`unresolved`), so `ci-deploy-base.sh` falls back to C2.
    status_file = tmp_path / "deploy-base-status.txt"
    base_proc = subprocess.run(
        ["bash", str(DEPLOY_BASE_SH), c2, c3],
        cwd=work,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "CI_DEPLOYED_SHA_URL": f"file://{tmp_path / 'missing-health.json'}",
            "CI_DEPLOY_BASE_STATUS_FILE": str(status_file),
        },
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert base_proc.stdout.strip() == c2
    assert status_file.read_text(encoding="utf-8").strip() == "unresolved"

    # Without `unresolved`, `c2..c3` (docs-only) answers `false`; with `unresolved`, BOTH gates fail closed.
    rel_resolved = subprocess.run(
        ["bash", str(RELEASE_REQUIRED_SH), c2, c3, "resolved"],
        cwd=work,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert rel_resolved.stdout.strip() == "false"

    rel_unresolved = subprocess.run(
        ["bash", str(RELEASE_REQUIRED_SH), c2, c3, "unresolved"],
        cwd=work,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert rel_unresolved.stdout.strip() == "true"

    wait_unresolved = subprocess.run(
        ["bash", str(WAIT_FULL_SH), c2, c3, "unresolved"],
        cwd=work,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert wait_unresolved.stdout.strip() == "true"

    # Workflow wiring guarantees master `change-scope` widens to `full` and `release-required`
    # forwards `"$BASE_STATUS"`, so `deploy-after-full` and full shards carry C2 out.
    wf = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    scope_run = next(s for s in wf["jobs"]["change-scope"]["steps"] if s.get("id") == "decide")["run"]
    unresolved_scope_block = (
        'if [ "${{ github.event_name }}" = "push" ] && [ "${GITHUB_REF:-}" = "refs/heads/master" ] '
        '&& [ "${BASE_RESOLVED:-0}" != "1" ] && [ "$SCOPE" != "full" ]; then\n'
        '  echo "master push with unresolved deploy base (scope=$SCOPE) — defaulting to full"\n'
        "  SCOPE=full\n"
        "fi"
    )
    assert unresolved_scope_block in scope_run
    rel_run = next(s for s in wf["jobs"]["release-required"]["steps"] if s.get("id") == "decide")["run"]
    rel_run_norm = " ".join(rel_run.replace("\\\n", " ").split())
    assert 'bash .github/scripts/heroku-release-required.sh "$BASE" \'${{ github.sha }}\' "$BASE_STATUS"' in rel_run_norm

    states = _evaluate_ci_graph(
        wf,
        sha=c3,
        scope="full",
        change_scope_superseded="false",
        fast_gate_superseded="false",
        release_required=rel_unresolved.stdout.strip(),
        wait_full=wait_unresolved.stdout.strip(),
    )
    for job_name in (
        "backend-tests",
        "shard-completeness",
        "database-integration",
        "search-recall",
        "frontend-build",
        "deploy-after-full",
    ):
        assert states[job_name] == "success", (job_name, states)
    assert states["deploy"] == "skipped"
