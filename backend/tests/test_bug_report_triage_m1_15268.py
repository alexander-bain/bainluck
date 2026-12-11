"""Guard tests for #15268 Child M1 (Call 258): workflow validates and composes bug-report triage comments."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TRIAGE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "bug-report-triage.yml"


def _load_triage_workflow() -> dict:
    return yaml.safe_load(TRIAGE_WORKFLOW.read_text(encoding="utf-8"))


def _run_publisher_script(
    tmp_path: Path,
    triage_output: str,
    *,
    issue_number: int = 15999,
    now_lines_issue: int = 15141,
) -> tuple[subprocess.CompletedProcess[str], dict]:
    wf = _load_triage_workflow()
    script = wf["jobs"]["triage"]["steps"][-1]["with"]["script"]

    node = shutil.which("node")
    assert node, "node binary required to run workflow publisher script"

    gh_dir = tmp_path / ".github"
    gh_dir.mkdir(parents=True, exist_ok=True)
    (gh_dir / "now-lines-issue.txt").write_text(f"{now_lines_issue}\n", encoding="utf-8")

    harness = f"""
process.env.TRIAGE_OUTPUT = {json.dumps(triage_output)};
const posted = [];
const addedLabels = [];
const warnings = [];
const github = {{
  rest: {{
    issues: {{
      getLabel: async () => ({{ data: {{}} }}),
      createLabel: async () => ({{ data: {{}} }}),
      addLabels: async (args) => {{ addedLabels.push(args); }},
      get: async ({{ issue_number }}) => ({{
        data: {{ number: issue_number, state: 'open', comments: 42 }},
      }}),
      createComment: async (args) => {{ posted.push(args); }},
    }},
  }},
}};
const context = {{
  repo: {{ owner: 'alexander-bain', repo: 'bainluck' }},
  payload: {{ issue: {{ number: {issue_number}, title: '[Bug Report] Guard test report' }} }},
}};
const core = {{
  warning: (msg) => warnings.push(String(msg)),
}};
(async () => {{
  await (async () => {{
{script}
  }})();
  console.log(JSON.stringify({{ posted, addedLabels, warnings }}));
}})().catch((err) => {{
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
}});
"""
    proc = subprocess.run(
        [node, "-e", harness],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    payload = {}
    if proc.returncode == 0 and proc.stdout.strip():
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    return proc, payload


def test_triage_model_step_has_read_only_tools_and_structured_schema():
    """The model step cannot post comments and uses structured JSON schema output."""
    wf = _load_triage_workflow()
    triage_step = wf["jobs"]["triage"]["steps"][1]
    publisher_step = wf["jobs"]["triage"]["steps"][-1]

    assert triage_step.get("id") == "triage"
    triage_with = triage_step["with"]
    claude_args = triage_with["claude_args"]
    prompt = triage_with["prompt"]

    assert "gh issue comment" not in claude_args
    assert "gh issue comment" not in prompt
    assert "--json-schema" in claude_args
    assert publisher_step["env"]["TRIAGE_OUTPUT"] == "${{ steps.triage.outputs.structured_output }}"


def test_publisher_strips_private_prose_and_invalid_references(tmp_path):
    """Extra prose fields, private strings, and invalid/unsafe references never reach GitHub."""
    valid_file = tmp_path / "backend" / "app" / "services" / "chart_history.py"
    valid_file.parent.mkdir(parents=True)
    valid_file.write_text("\n".join(f"line_{i} = {i}" for i in range(1, 31)) + "\n", encoding="utf-8")

    # Files outside repo root or .env must be rejected even if present on disk.
    (tmp_path / ".env.production").write_text("SECRET=should_not_leak\n", encoding="utf-8")
    outside_secret = tmp_path.parent / "secret.txt"
    outside_secret.write_text("top secret\n", encoding="utf-8")

    triage_output = json.dumps(
        {
            "owner": "speed",
            "reason_code": "charts-history-freshness",
            "references": [
                "backend/app/services/chart_history.py:12-20",
                "backend/app/services/does_not_exist.py:1",
                "backend/app/services/chart_history.py:1-999",
                "../secret.txt:1",
                ".env.production:1",
                "Alex Bain saw score 94 on unsupported diagnosis",
            ],
            "likely_cause": "Alex Bain saw score 94 because unsupported diagnosis leaked",
            "screen": "Private user Alex Bain screen",
            "user_name": "Alex Bain",
            "score": "score 94",
            "notes": "unsupported diagnosis free text",
        }
    )

    proc, payload = _run_publisher_script(tmp_path, triage_output, issue_number=16001, now_lines_issue=15141)
    assert proc.returncode == 0, proc.stderr
    assert payload["warnings"] == []
    assert payload["addedLabels"] == [
        {"owner": "alexander-bain", "repo": "bainluck", "issue_number": 16001, "labels": ["owner:speed"]}
    ]
    assert len(payload["posted"]) == 2

    issue_comment = payload["posted"][0]
    now_comment = payload["posted"][1]
    assert issue_comment["issue_number"] == 16001
    assert now_comment["issue_number"] == 15141

    combined_bodies = issue_comment["body"] + "\n" + now_comment["body"]
    for forbidden in (
        "Alex Bain",
        "score 94",
        "unsupported diagnosis",
        "does_not_exist.py",
        "secret.txt",
        ".env.production",
        "1-999",
    ):
        assert forbidden not in combined_bodies

    assert issue_comment["body"] == (
        "**Triage (automatic, read-only).**\n"
        "- Owner: `speed` (Speed)\n"
        "- Reason: `charts-history-freshness` — Charts, history, or data freshness\n"
        "- References: `backend/app/services/chart_history.py:12-20`"
    )
    assert now_comment["body"] == (
        "**Speed: the owner's report #16001 is yours** (automatic triage, `charts-history-freshness`): "
        "Charts, history, or data freshness. Start now; Fable confirms or corrects the lane within the hour."
    )


def test_publisher_unknown_reason_falls_back_to_fixed_reason(tmp_path):
    """An unrecognized reason_code falls back to `not-determined` without echoing untrusted text."""
    triage_output = json.dumps(
        {
            "owner": "atlas",
            "reason_code": "free-form leaked sentence about Alex",
            "references": [],
        }
    )

    proc, payload = _run_publisher_script(tmp_path, triage_output, issue_number=16002, now_lines_issue=15141)
    assert proc.returncode == 0, proc.stderr
    assert payload["addedLabels"] == [
        {"owner": "alexander-bain", "repo": "bainluck", "issue_number": 16002, "labels": ["owner:atlas"]}
    ]
    assert len(payload["posted"]) == 2
    assert "free-form leaked sentence" not in payload["posted"][0]["body"]
    assert "free-form leaked sentence" not in payload["posted"][1]["body"]
    assert "- Reason: `not-determined` — Not determined from report" in payload["posted"][0]["body"]
    assert "- References: none verified" in payload["posted"][0]["body"]


def test_publisher_rejects_malformed_json_or_unknown_owner(tmp_path):
    """Malformed JSON or unknown owner warns cleanly and publishes nothing."""
    for bad_output in ("", "not-json", json.dumps({"owner": "unknown-lane", "reason_code": "app-game", "references": []})):
        proc, payload = _run_publisher_script(tmp_path, bad_output, issue_number=16003, now_lines_issue=15141)
        assert proc.returncode == 0, proc.stderr
        assert payload["posted"] == []
        assert payload["addedLabels"] == []
        assert payload["warnings"]
