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


def _triage_step(wf: dict) -> dict:
    return next(s for s in wf["jobs"]["triage"]["steps"] if s.get("id") == "triage")


def test_triage_model_step_has_read_only_tools_and_structured_schema():
    """The model step cannot post comments, holds no admin token, and uses structured JSON schema."""
    wf = _load_triage_workflow()
    steps = wf["jobs"]["triage"]["steps"]
    fetch_step = next(s for s in steps if s.get("id") == "fetch_context")
    triage_step = _triage_step(wf)
    publisher_step = steps[-1]

    assert fetch_step.get("continue-on-error") is True
    assert "${{ secrets.ADMIN_TOKEN }}" in str(fetch_step.get("env", {}).get("ADMIN_TOKEN", ""))
    triage_with = triage_step["with"]
    triage_env = triage_step.get("env") or {}
    assert "ADMIN_TOKEN" not in triage_env
    assert "ADMIN_SECRET" not in triage_env
    assert "ADMIN_TOKEN" not in str(triage_with)

    claude_args = triage_with["claude_args"]
    prompt = triage_with["prompt"]

    assert "gh issue comment" not in claude_args
    assert "gh issue comment" not in prompt
    assert ".triage-context.json" in prompt
    assert "--json-schema" in claude_args
    assert publisher_step["env"]["TRIAGE_OUTPUT"] == "${{ steps.triage.outputs.structured_output }}"


def test_publisher_strips_private_prose_and_invalid_references(tmp_path):
    """Extra prose fields, private strings, and invalid/unsafe references never reach GitHub."""
    valid_file = tmp_path / "backend" / "app" / "services" / "chart_history.py"
    valid_file.parent.mkdir(parents=True)
    valid_file.write_text("\n".join(f"line_{i} = {i}" for i in range(1, 31)) + "\n", encoding="utf-8")

    # Files outside repo root, .triage-context.json, or .env must be rejected even if present on disk.
    (tmp_path / ".triage-context.json").write_text(
        json.dumps({"description": "Mara Quill saw a private sentence mara.quill@example.com"}),
        encoding="utf-8",
    )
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
                ".triage-context.json:1",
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
    assert not (tmp_path / ".triage-context.json").exists()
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
        "Mara Quill",
        "mara.quill@example.com",
        "private sentence",
        "score 94",
        "unsupported diagnosis",
        "does_not_exist.py",
        "secret.txt",
        ".triage-context.json",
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


def test_fetch_bug_report_triage_context_extracts_id_and_scrubs_pii(tmp_path, monkeypatch):
    """Fetch helper extracts report id cleanly, scrubs PII/emails, tags traffic, and fails open."""
    import importlib.util
    import urllib.error

    helper_path = REPO_ROOT / "scripts" / "fetch_bug_report_triage_context.py"
    spec = importlib.util.spec_from_file_location("fetch_triage_context_15399", helper_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sample_body = (
        "### Device Context\n"
        "| Field | Value |\n"
        "|-------|-------|\n"
        "| Report ID | #330 |\n"
    )
    assert mod.extract_report_id(sample_body) == 330
    assert mod.extract_report_id("No id here") is None

    seen_headers: list[dict[str, str]] = []

    class _FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self):
            return json.dumps(
                {
                    "report_id": 330,
                    "description": "Live blend read 17.9%, contact tester@example.com",
                    "screenshot_summary": "- Vikings 82.1% / Patriots 17.9%",
                    "user_email": "secret@example.com",
                    "user_id": 999,
                    "session_id": "tf-shot:abc",
                    "screenshot_base64": "ZmFrZQ==",
                }
            ).encode("utf-8")

    def _fake_urlopen(req, timeout=8.0):
        seen_headers.append(dict(req.header_items()))
        return _FakeResp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", _fake_urlopen)
    out_file = tmp_path / ".triage-context.json"
    monkeypatch.setenv("TRIAGE_CONTEXT_PATH", str(out_file))
    monkeypatch.setenv("ADMIN_TOKEN", "tok-123")
    monkeypatch.setenv("ISSUE_BODY", sample_body)
    monkeypatch.setenv("BL_AGENT", "ci-bug-report-triage")

    assert mod.main() == 0
    assert out_file.exists()
    stored = json.loads(out_file.read_text(encoding="utf-8"))
    assert stored["report_id"] == 330
    assert "Live blend read 17.9%" in stored["description"]
    assert "tester@example.com" not in stored["description"]
    assert "secret@example.com" not in out_file.read_text(encoding="utf-8")
    for dropped in ("user_email", "user_id", "session_id", "screenshot_base64"):
        assert dropped not in stored
    assert seen_headers and seen_headers[0].get("X-bainluck-origin") == "ci-bug-report-triage"

    # Network error removes any stale file and still exits 0 without failing triage.
    monkeypatch.setattr(
        mod.urllib.request,
        "urlopen",
        lambda *_a, **_k: (_ for _ in ()).throw(urllib.error.URLError("down")),
    )
    assert mod.main() == 0
    assert not out_file.exists()
