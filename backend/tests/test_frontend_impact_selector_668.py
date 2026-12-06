"""Tests for #668 Item 4: frontend-build mirror for server-only master pushes."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SELECTOR_PATH = REPO_ROOT / "tools" / "release" / "frontend_impact_tests.py"
SUBSET_SH = REPO_ROOT / ".github" / "scripts" / "run-frontend-subset-jest.sh"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fe_impact = _load("frontend_impact_tests_668", SELECTOR_PATH)


FE = "front" + "end"


def _plant_mirror_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "backend" / "app" / "services").mkdir(parents=True)
    (root / "backend" / "app" / "routes").mkdir(parents=True)
    (root / "backend" / "app" / "utils").mkdir(parents=True)
    (root / "backend" / "scripts").mkdir(parents=True)
    (root / "backend" / "tests" / "fixtures").mkdir(parents=True)
    (root / FE / "__tests__" / "helpers").mkdir(parents=True)
    (root / "docs").mkdir(parents=True)

    (root / "backend" / "app" / "services" / "pure_server.py").write_text("X = 1\n", encoding="utf-8")
    (root / "backend" / "app" / "utils" / "shared_ufc.py").write_text("SPORT = 'ufc'\n", encoding="utf-8")
    (root / "backend" / "app" / "utils" / "specimen_helper.py").write_text("VAL = 42\n", encoding="utf-8")
    (root / "backend" / "scripts" / "emit_specimen.py").write_text(
        "from app.utils.specimen_helper import VAL\nprint(VAL)\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "fixtures" / "sample_fixture.json").write_text("{}", encoding="utf-8")

    (root / FE / "__tests__" / "helpers" / "fixtureLoader.ts").write_text(
        'export const PATH = "backend/tests/fixtures/sample_fixture.json";\n',
        encoding="utf-8",
    )
    (root / FE / "__tests__" / "helpers" / "cssReader.ts").write_text(
        f'export const CSS = "{FE}/.next/static/css/app.css";\n',
        encoding="utf-8",
    )
    (root / FE / "__tests__" / "ufcChip.test.tsx").write_text(
        'const src = "backend/app/utils/shared_ufc.py";\n', encoding="utf-8"
    )
    (root / FE / "__tests__" / "fixtureConsumer.test.ts").write_text(
        'import { PATH } from "./helpers/fixtureLoader";\n', encoding="utf-8"
    )
    (root / FE / "__tests__" / "specimenSpawn.test.tsx").write_text(
        'import { execFileSync } from "child_process";\nimport path from "path";\n'
        'const s = path.join(ROOT, "backend", "scripts", "emit_specimen.py");\n'
        'execFileSync("python3", [s]);\n',
        encoding="utf-8",
    )
    (root / FE / "__tests__" / "cssBuildConsumer.test.tsx").write_text(
        'import { CSS } from "./helpers/cssReader";\n', encoding="utf-8"
    )
    return root


def test_unreferenced_server_change_skips_and_referenced_runs_exact_subset(tmp_path):
    root = _plant_mirror_repo(tmp_path)

    # Pure server file not read by any Jest test -> skip
    out_skip = fe_impact.analyze_frontend_impact(root, ["backend/app/services/pure_server.py"])
    assert out_skip == {"frontend_mode": "skip", "frontend_tests": []}

    # Direct backend path reference -> subset with only that Jest test
    out_direct = fe_impact.analyze_frontend_impact(root, ["backend/app/utils/shared_ufc.py"])
    assert out_direct == {
        "frontend_mode": "subset",
        "frontend_tests": ["__tests__/ufcChip.test.tsx"],
    }

    # Helper file importing a backend fixture -> propagates to importing Jest test
    out_helper = fe_impact.analyze_frontend_impact(root, ["backend/tests/fixtures/sample_fixture.json"])
    assert out_helper == {
        "frontend_mode": "subset",
        "frontend_tests": ["__tests__/fixtureConsumer.test.ts"],
    }

    # Python module imported by a Jest-spawned backend/scripts/*.py -> selects that Jest test
    out_py = fe_impact.analyze_frontend_impact(root, ["backend/app/utils/specimen_helper.py"])
    assert out_py == {
        "frontend_mode": "subset",
        "frontend_tests": ["__tests__/specimenSpawn.test.tsx"],
    }


def test_build_dependent_test_and_uncertain_paths_fail_closed_to_full(tmp_path):
    root = _plant_mirror_repo(tmp_path)

    # Empty diff or unplaced infra / frontend / github / root configs fail closed to full
    for bad in (
        [],
        ["/".join(("frontend", "components", "DiscoverCard.tsx"))],
        [".github/workflows/ci.yml"],
        ["package.json"],
        ["docker-compose.yml"],
    ):
        assert fe_impact.analyze_frontend_impact(root, bad) == {
            "frontend_mode": "full",
            "frontend_tests": [],
        }, bad

    # A Jest test that transitively depends on `.next/` build output fails closed to full
    (root / FE / "__tests__" / "helpers" / "cssReader.ts").write_text(
        f'export const DOC = "docs/ok.md";\nexport const CSS = "{FE}/.next/static/css/app.css";\n',
        encoding="utf-8",
    )
    assert fe_impact.analyze_frontend_impact(root, ["docs/ok.md"]) == {
        "frontend_mode": "full",
        "frontend_tests": [],
    }


def test_real_repo_classification_examples():
    # Direct cross-tier backend reader (does not read .next/) -> subset
    out_ufc = fe_impact.analyze_frontend_impact(REPO_ROOT, ["backend/app/utils/event_ufc.py"])
    assert out_ufc["frontend_mode"] == "subset"
    assert "__tests__/aSlapFightingCardStopsWearingAUfcChip5603.test.tsx" in out_ufc["frontend_tests"]

    # Backend service unreferenced by frontend/__tests__ -> skip
    out_pexels = fe_impact.analyze_frontend_impact(REPO_ROOT, ["backend/app/services/pexels_service.py"])
    assert out_pexels == {"frontend_mode": "skip", "frontend_tests": []}

    # `.next/` reader match (`__tests__/capture/...` or `backend/app/routes/events.py` / `.next`) fails closed to full
    out_full = fe_impact.analyze_frontend_impact(REPO_ROOT, ["backend/tests/fixtures/golf_field_20260829.json"])
    assert out_full == {"frontend_mode": "full", "frontend_tests": []}


def test_cli_fails_closed_when_deploy_base_unresolved(tmp_path):
    proc = subprocess.run(
        [
            sys.executable,
            str(SELECTOR_PATH),
            "--base",
            "0" * 40,
            "--head",
            "a" * 40,
            "--root",
            str(REPO_ROOT),
            "--base-resolved",
            "0",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(proc.stdout) == {"frontend_mode": "full", "frontend_tests": []}


def test_subset_runner_script_refuses_empty_or_invalid_lists(tmp_path):
    for bad in ("[]", '["../escape.test.ts"]', "not-json"):
        proc = subprocess.run(
            ["bash", str(SUBSET_SH)],
            env={"PATH": "/usr/bin:/bin", "FRONTEND_TESTS": bad},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, bad


def test_workflow_wires_mirror_and_preserves_full_paths():
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    cs = ci["jobs"]["change-scope"]
    assert f"{FE}/__tests__" in cs["steps"][0]["with"]["sparse-checkout"]
    assert cs["outputs"]["frontend_mode"] == "${{ steps.frontend_impact.outputs.frontend_mode }}"
    assert cs["outputs"]["frontend_tests"] == "${{ steps.frontend_impact.outputs.frontend_tests }}"
    fe = ci["jobs"]["frontend-build"]
    steps_by_name = {s.get("name"): s for s in fe["steps"] if s.get("name")}
    assert steps_by_name["Cross-tier unit tests (subset)"]["run"].strip() == (
        "bash ../.github/scripts/run-frontend-subset-jest.sh"
    )
    assert "needs.change-scope.outputs.frontend_mode != 'skip'" in steps_by_name["Install dependencies"]["if"]
    assert "needs.change-scope.outputs.frontend_mode != 'subset'" in steps_by_name["Build (ESLint gate — NOT a TypeScript gate, see the step below)"]["if"]
    assert "needs.change-scope.outputs.frontend_mode != 'subset'" in steps_by_name["Type check (fail-on-new)"]["if"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
