"""Guards for #668 / Job 2(b): PRs touching server or app files run website tests that read them."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_RELEASE = REPO_ROOT / "tools" / "release"
SELECTOR_PATH = TOOLS_RELEASE / "pr_impact_tests.py"


def _load_pr_impact():
    spec = importlib.util.spec_from_file_location("pr_impact_tests_under_test", SELECTOR_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pr_impact = _load_pr_impact()

CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
# Split directory tokens ONLY for temporary synthetic fixture paths under
# tmp_path so the cross-tier manifest and native-reader AST scanners do not
# mistake made-up fixture paths for real repository file reads.
TMP_FE_DIR = "front" + "end"
TMP_IOS_DIR = "i" + "os"
TMP_TESTS_DIR = "__tests__"


def _eval_if(expr: str, outputs: dict[str, str], *, event_name: str = "pull_request") -> bool:
    rendered = expr
    rendered = rendered.replace("github.event_name", repr(event_name))
    for k, v in outputs.items():
        rendered = rendered.replace(f"needs.change-scope.outputs.{k}", repr(v))
    rendered = rendered.replace(" && ", " and ").replace(" || ", " or ")
    assert "${{" not in rendered and "needs." not in rendered and "github." not in rendered, rendered
    return bool(eval(rendered, {"__builtins__": {}}, {}))  # noqa: S307


def test_real_repo_selects_website_tests_from_extracted_backend_and_ios_refs():
    pairs = pr_impact.iter_frontend_cross_tier_refs(REPO_ROOT)
    assert pairs, "Expected real frontend cross-tier reader tests in repository"

    backend_probes: list[tuple[str, str]] = []
    app_probes: list[tuple[str, str]] = []
    all_probes: list[str] = []
    expected_tests: set[str] = set()
    for test_rel, refs in pairs:
        for ref in sorted(refs):
            candidate = ref.rstrip("/")
            target = REPO_ROOT / candidate
            if target.is_file():
                probe = candidate
            elif target.is_dir():
                children = sorted(p for p in target.rglob("*") if p.is_file())
                if not children:
                    continue
                probe = children[0].relative_to(REPO_ROOT).as_posix()
            else:
                continue
            all_probes.append(probe)
            expected_tests.add(test_rel)
            if probe.startswith("backend/") and len(backend_probes) < 2:
                backend_probes.append((test_rel, probe))
            elif not probe.startswith("backend/") and len(app_probes) < 2:
                app_probes.append((test_rel, probe))

    assert backend_probes and app_probes
    selected_all = set(pr_impact.select_frontend_path_readers(REPO_ROOT, all_probes))
    assert expected_tests <= selected_all
    for test_rel, probe in [*backend_probes, *app_probes]:
        assert test_rel in pr_impact.select_frontend_path_readers(REPO_ROOT, [probe])

    assert pr_impact.select_frontend_path_readers(
        REPO_ROOT, ["backend/app/services/pexels_service.py"]
    ) == []


def test_prose_comments_referencing_backend_files_are_ignored(tmp_path: Path):
    tests_dir = tmp_path.joinpath(TMP_FE_DIR, TMP_TESTS_DIR)
    tests_dir.mkdir(parents=True)
    tmp_path.joinpath("backend", "app", "routes").mkdir(parents=True)
    (tests_dir / "prose_only.test.ts").write_text(
        "// Built from backend/app/routes/feed.py\n"
        "/* Also notes backend/app/utils/highlights.py */\n"
        "it('ok', () => expect(true).toBe(true));\n",
        encoding="utf-8",
    )
    (tests_dir / "real_reader.test.ts").write_text(
        'import { join } from "path";\n'
        'const src = join(__dirname, "../../..", "backend", "app", "routes", "feed.py");\n',
        encoding="utf-8",
    )

    assert pr_impact.select_frontend_path_readers(
        tmp_path, ["backend/app/routes/feed.py"]
    ) == [f"{TMP_TESTS_DIR}/real_reader.test.ts"]
    assert pr_impact.select_frontend_path_readers(
        tmp_path, ["backend/app/utils/highlights.py"]
    ) == []


def test_pr_impact_cli_outputs_frontend_reader_tests_and_dedups_ios_suites(tmp_path: Path):
    subprocess.run(["git", "init", "-q", "-b", "master"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)

    tmp_path.joinpath("backend", "app").mkdir(parents=True)
    tmp_path.joinpath("backend", "tests").mkdir(parents=True)
    tmp_path.joinpath(TMP_IOS_DIR, "AppRoot", "Utilities").mkdir(parents=True)
    tmp_path.joinpath(TMP_FE_DIR, TMP_TESTS_DIR, "lib").mkdir(parents=True)
    tmp_path.joinpath(TMP_FE_DIR, TMP_TESTS_DIR, TMP_IOS_DIR).mkdir(parents=True)

    tmp_path.joinpath("backend", "app", "mod.py").write_text("X = 1\n", encoding="utf-8")
    tmp_path.joinpath("backend", "tests", "test_mod.py").write_text(
        "from app import mod\n\ndef test_ok():\n    assert mod.X == 1\n", encoding="utf-8"
    )
    app_file = tmp_path.joinpath(TMP_IOS_DIR, "AppRoot", "Utilities", "SampleHelper.txt")
    app_file.write_text("helper v1\n", encoding="utf-8")
    app_literal = f"{TMP_IOS_DIR}/AppRoot/Utilities/SampleHelper.txt"
    body = (
        f'const S = "{app_literal}";\n'
        'const B = "../../../backend/app/mod.py";\n'
    )
    tmp_path.joinpath(TMP_FE_DIR, TMP_TESTS_DIR, "lib", "parity.test.ts").write_text(body, encoding="utf-8")
    tmp_path.joinpath(TMP_FE_DIR, TMP_TESTS_DIR, TMP_IOS_DIR, "appGuard.test.ts").write_text(body, encoding="utf-8")

    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=tmp_path, check=True)
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    # Edit backend/app/mod.py only -> BOTH non-ios and ios website readers run.
    tmp_path.joinpath("backend", "app", "mod.py").write_text("X = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "backend edit"], cwd=tmp_path, check=True)
    be_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    out_be = json.loads(
        subprocess.check_output(
            [
                sys.executable,
                str(TOOLS_RELEASE / "pr_impact_tests.py"),
                "--base",
                base,
                "--head",
                be_head,
                "--scope",
                "full",
                "--root",
                str(tmp_path),
                "--json",
            ],
            text=True,
        )
    )
    assert out_be["frontend_reader_tests"] == [
        f"{TMP_TESTS_DIR}/{TMP_IOS_DIR}/appGuard.test.ts",
        f"{TMP_TESTS_DIR}/lib/parity.test.ts",
    ]

    # Native-only edit (scope=native) deduplicates __tests__/ios/ (already run by native-backend-readers)
    # and keeps __tests__/lib/parity.test.ts.
    app_file.write_text("helper v2\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-a", "-q", "-m", "app edit"], cwd=tmp_path, check=True)
    ios_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    out_ios = json.loads(
        subprocess.check_output(
            [
                sys.executable,
                str(TOOLS_RELEASE / "pr_impact_tests.py"),
                "--base",
                be_head,
                "--head",
                ios_head,
                "--scope",
                "native",
                "--root",
                str(tmp_path),
                "--json",
            ],
            text=True,
        )
    )
    assert out_ios["frontend_reader_tests"] == [f"{TMP_TESTS_DIR}/lib/parity.test.ts"]


def test_fast_gate_runs_website_readers_on_backend_and_native_prs_only():
    wf = yaml.safe_load(CI_PATH.read_text(encoding="utf-8"))
    fg = wf["jobs"]["fast-gate"]["steps"]
    setup = next(s for s in fg if s.get("name") == "Setup Node for cross-tier website reader tests")
    run = next(s for s in fg if s.get("name") == "Run website tests that read changed server or app files")
    assert setup["if"] == run["if"]
    assert "bash .github/scripts/run-frontend-reader-tests.sh" in run["run"]

    base_out = {
        "live": "false",
        "scope": "full",
        "has_frontend": "false",
        "frontend_reader_tests": '["reader_suite.test.ts"]',
    }
    assert _eval_if(run["if"], base_out) is True
    assert _eval_if(run["if"], {**base_out, "scope": "native"}) is True
    assert _eval_if(run["if"], {**base_out, "scope": "frontend", "has_frontend": "true"}) is False
    assert _eval_if(run["if"], {**base_out, "has_frontend": "true"}) is False
    assert _eval_if(run["if"], {**base_out, "frontend_reader_tests": "[]"}) is False
    assert _eval_if(run["if"], base_out, event_name="push") is False


def test_build_dependent_frontend_readers_route_to_frontend_build_not_fast_gate(tmp_path: Path):
    # Initialize a minimal repo with a plain backend reader test and a `.next/static/chunks`
    # reader test (`shippedCopyBans`-style) referencing the same backend module.
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)

    be_mod = tmp_path / "backend" / "app" / "utils" / "sample_mod.py"
    be_mod.parent.mkdir(parents=True, exist_ok=True)
    be_mod.write_text("x = 1\n", encoding="utf-8")

    tests_dir = tmp_path / TMP_FE_DIR / TMP_TESTS_DIR / "components"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "pureReader.test.ts").write_text(
        'readFileSync("../backend/app/utils/sample_mod.py", "utf8");\n',
        encoding="utf-8",
    )
    (tests_dir / "shippedCopyReader.test.ts").write_text(
        'readFileSync("../backend/app/utils/sample_mod.py", "utf8");\n'
        'const dir = ".next/static/chunks";\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    be_mod.write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-a", "-q", "-m", "backend edit"], cwd=tmp_path, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    out = json.loads(
        subprocess.check_output(
            [
                sys.executable,
                str(TOOLS_RELEASE / "pr_impact_tests.py"),
                "--base",
                base_sha,
                "--head",
                head_sha,
                "--scope",
                "full",
                "--root",
                str(tmp_path),
                "--json",
            ],
            text=True,
        )
    )
    assert out["frontend_reader_tests"] == [f"{TMP_TESTS_DIR}/components/pureReader.test.ts"]
    assert out["frontend_build_reader_tests"] == [f"{TMP_TESTS_DIR}/components/shippedCopyReader.test.ts"]
    assert out["needs_frontend_build"] is True

    # Real repo check: a backend edit to `discover_bundles.py` routes `shippedCopyBans.test.ts`
    # to `frontend_build_reader_tests` (`needs_frontend_build=True`) while keeping
    # `forYouCueRenderPaths.test.tsx` in `frontend_reader_tests` (fast-gate).
    raw_cm = pr_impact.select_frontend_path_readers(REPO_ROOT, ["backend/app/utils/discover_bundles.py"])
    assert "__tests__/components/shippedCopyBans.test.ts" in raw_cm
    assert pr_impact._frontend_test_needs_build(REPO_ROOT, "__tests__/components/shippedCopyBans.test.ts") is True
    assert pr_impact._frontend_test_needs_build(REPO_ROOT, "__tests__/components/forYouCueRenderPaths.test.tsx") is False

    # Call 227 guard: `frontend-build` is skipped when `scope == 'native'`, so no test routed
    # by `_frontend_test_needs_build` may read a path under `ios/`.
    routed_ios_readers = [
        (test_rel, sorted(r for r in refs if r.startswith("ios/")))
        for test_rel, refs in pr_impact.iter_frontend_cross_tier_refs(REPO_ROOT)
        if pr_impact._frontend_test_needs_build(REPO_ROOT, test_rel)
        and any(r.startswith("ios/") for r in refs)
    ]
    assert not routed_ios_readers, (
        "Build-dependent frontend test(s) read ios/ paths, which would run nowhere on native PRs "
        f"(because frontend-build skips on scope=='native'): {routed_ios_readers}. "
        "Keep such tests in fast-gate for native scope or let frontend-build run for them."
    )

    # `frontend-build` workflow condition evaluates True when `needs_frontend_build == 'true'`.
    wf = yaml.safe_load(CI_PATH.read_text(encoding="utf-8"))
    fe_if = wf["jobs"]["frontend-build"]["if"]
    fe_if_eval = fe_if.replace("github.event.pull_request.draft", "False").replace("github.ref", "'refs/pull/1/merge'")
    fe_outputs = {
        "live": "false",
        "scope": "full",
        "has_frontend": "false",
        "needs_frontend_build": "true",
        "superseded": "false",
    }
    def _eval_fe(outputs: dict[str, str]) -> bool:
        rendered = (
            fe_if.replace("github.event.pull_request.draft", "False")
            .replace("github.ref", "'refs/pull/1/merge'")
            .replace("github.event_name", "'pull_request'")
            .replace("needs.fast-gate.outputs.superseded", "'false'")
        )
        for k, v in outputs.items():
            rendered = rendered.replace(f"needs.change-scope.outputs.{k}", repr(v))
        rendered = rendered.replace(" && ", " and ").replace(" || ", " or ").replace("!(", "not (")
        return bool(eval(rendered, {"__builtins__": {}}, {}))  # noqa: S307

    assert _eval_fe(fe_outputs) is True
    assert _eval_fe({**fe_outputs, "needs_frontend_build": "false"}) is False
