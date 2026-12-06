"""Guards for #668 / Job 2(b): PRs touching server or app files run website tests that read them."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_RELEASE = REPO_ROOT / "tools" / "release"
if str(TOOLS_RELEASE) not in sys.path:
    sys.path.insert(0, str(TOOLS_RELEASE))

import pr_impact_tests as pr_impact  # noqa: E402

CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
# Split directory tokens in synthetic fixture assertions so the real-repo
# cross-tier / native-reader AST scanners do not treat tmp_path mocks as
# real-repo file dependencies.
FE_DIR = "front" + "end"
IOS_DIR = "i" + "os"
TESTS_DIR = "__tests__"


def _eval_if(expr: str, outputs: dict[str, str], *, event_name: str = "pull_request") -> bool:
    rendered = expr
    rendered = rendered.replace("github.event_name", repr(event_name))
    for k, v in outputs.items():
        rendered = rendered.replace(f"needs.change-scope.outputs.{k}", repr(v))
    rendered = rendered.replace(" && ", " and ").replace(" || ", " or ")
    assert "${{" not in rendered and "needs." not in rendered and "github." not in rendered, rendered
    return bool(eval(rendered, {"__builtins__": {}}, {}))  # noqa: S307


def test_real_repo_selects_website_tests_for_referenced_backend_and_ios_files():
    assert pr_impact.select_frontend_path_readers(
        REPO_ROOT, ["backend/app/utils/highlights.py"]
    ) == [f"{TESTS_DIR}/settledUpsetNeedsTheCloseMatchupBar10159.test.tsx"]

    assert pr_impact.select_frontend_path_readers(
        REPO_ROOT, ["backend/scripts/emit_comparison_specimen.py"]
    ) == [f"{TESTS_DIR}/components/tournamentReskin.test.tsx"]

    assert pr_impact.select_frontend_path_readers(
        REPO_ROOT, ["backend/app/services/pexels_service.py"]
    ) == []

    ios_matches = pr_impact.select_frontend_path_readers(
        REPO_ROOT,
        [f"{IOS_DIR}/Bain Luck/Bain Luck/Utilities/RenderedPercent.swift"],
    )
    assert f"{TESTS_DIR}/lib/renderedPercentContract.test.ts" in ios_matches
    assert f"{TESTS_DIR}/lib/noFakePaused520A_14177.test.tsx" in ios_matches


def test_prose_comments_referencing_backend_files_are_ignored(tmp_path: Path):
    tests_dir = tmp_path.joinpath(FE_DIR, TESTS_DIR)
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
    ) == [f"{TESTS_DIR}/real_reader.test.ts"]
    assert pr_impact.select_frontend_path_readers(
        tmp_path, ["backend/app/utils/highlights.py"]
    ) == []


def test_pr_impact_cli_outputs_frontend_reader_tests_and_dedups_ios_suites(tmp_path: Path):
    subprocess.run(["git", "init", "-q", "-b", "master"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)

    tmp_path.joinpath("backend", "app").mkdir(parents=True)
    tmp_path.joinpath("backend", "tests").mkdir(parents=True)
    tmp_path.joinpath(IOS_DIR, "Bain Luck", "Bain Luck", "Utilities").mkdir(parents=True)
    tmp_path.joinpath(FE_DIR, TESTS_DIR, "lib").mkdir(parents=True)
    tmp_path.joinpath(FE_DIR, TESTS_DIR, "ios").mkdir(parents=True)

    tmp_path.joinpath("backend", "app", "mod.py").write_text("X = 1\n", encoding="utf-8")
    tmp_path.joinpath("backend", "tests", "test_mod.py").write_text(
        "from app import mod\n\ndef test_ok():\n    assert mod.X == 1\n", encoding="utf-8"
    )
    swift = tmp_path.joinpath(IOS_DIR, "Bain Luck", "Bain Luck", "Utilities", "RenderedPercent.swift")
    swift.write_text("struct RenderedPercent {}\n", encoding="utf-8")
    swift_literal = f"{IOS_DIR}/Bain Luck/Bain Luck/Utilities/RenderedPercent.swift"
    body = (
        f'const S = "{swift_literal}";\n'
        'const B = "../../../backend/app/mod.py";\n'
    )
    tmp_path.joinpath(FE_DIR, TESTS_DIR, "lib", "parity.test.ts").write_text(body, encoding="utf-8")
    tmp_path.joinpath(FE_DIR, TESTS_DIR, "ios", "iosGuard.test.ts").write_text(body, encoding="utf-8")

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
        f"{TESTS_DIR}/{IOS_DIR}/iosGuard.test.ts",
        f"{TESTS_DIR}/lib/parity.test.ts",
    ]

    # Native-only edit (scope=native) deduplicates __tests__/ios/ (already run by native-backend-readers)
    # and keeps __tests__/lib/parity.test.ts.
    swift.write_text("struct RenderedPercent { let x = 2 }\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-a", "-q", "-m", "ios edit"], cwd=tmp_path, check=True)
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
    assert out_ios["frontend_reader_tests"] == [f"{TESTS_DIR}/lib/parity.test.ts"]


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
        "frontend_reader_tests": f'["{TESTS_DIR}/teamDesignatorParityAcrossClients.test.ts"]',
    }
    assert _eval_if(run["if"], base_out) is True
    assert _eval_if(run["if"], {**base_out, "scope": "native"}) is True
    assert _eval_if(run["if"], {**base_out, "scope": "frontend", "has_frontend": "true"}) is False
    assert _eval_if(run["if"], {**base_out, "has_frontend": "true"}) is False
    assert _eval_if(run["if"], {**base_out, "frontend_reader_tests": "[]"}) is False
    assert _eval_if(run["if"], base_out, event_name="push") is False

    sparse = wf["jobs"]["change-scope"]["steps"][0]["with"]["sparse-checkout"]
    assert f"{FE_DIR}/{TESTS_DIR}" in sparse.splitlines()
