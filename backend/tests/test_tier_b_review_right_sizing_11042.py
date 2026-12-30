"""#11042: the installed review costs what the pull request in front of it needs.

Three things in ``.github/workflows/tier-b-review.yml``, each run here and not read:

* a push starts no review and wakes no runner. Its run exists to supersede a review
  still running on the head the push replaced, and CI's completion reviews the new one;
* nothing else cancels a review in flight: not a label, a reopen, a ready-for-review or
  a CI completion, and never anything on a study pull request;
* a small ordinary pull request is reviewed under a tighter cap. Unknown, moved, large,
  a study input or a change to the gate itself keeps the full cap, and so does a re-run.

The approval gate is not in this file's subject: who must approve, at which head, is
``tools/release/tier_b.cjs``, signalled on every push by ``tier-b-trigger.yml``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
REVIEW = WORKFLOWS / "tier-b-review.yml"

EVALUATOR = r"""
const fs = require('node:fs');
const {wf, sizeCases} = JSON.parse(fs.readFileSync(0, 'utf8'));
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
function evaluate(expr, scope) {
  const e = String(expr).replace(/^\$\{\{\s*|\s*\}\}$/g, '')
    .replaceAll('github.event.pull_request.labels.*.name', 'github.event.pull_request.labels.map(l => l.name)')
    // A property of nothing is null in a workflow expression, not an error.
    .replace(/\.(?=[a-z_])/gi, '?.');
  return new Function('github', 'steps', 'contains', 'startsWith', `return (${e})`)(
    scope.github, scope.steps, (list, value) => list.includes(value), (value, prefix) => String(value).startsWith(prefix));
}
const template = (text, scope) => String(text).replace(/\$\{\{(.*?)\}\}/gs, (_, e) => evaluate(e, scope));
const repo = 'owner/repo';
function pr(action, {labels = ['tier-b'], draft = false, label, from = repo, branch = 'feat/x'} = {}) {
  return {github: {event_name: 'pull_request', repository: repo, repository_owner: 'owner', run_attempt: 1,
    event: {action, ...(label && {label: {name: label}}),
      pull_request: {draft, labels: labels.map(name => ({name})), head: {ref: branch, repo: {full_name: from}}}}}};
}
function ci(conclusion, {event = 'pull_request', actor = 'owner', from = repo, branch = 'feat/x'} = {}) {
  return {github: {event_name: 'workflow_run', repository: repo, repository_owner: 'owner', run_attempt: 1,
    event: {action: 'completed', workflow_run: {event, conclusion, head_branch: branch,
      actor: {login: actor}, triggering_actor: {login: actor}, head_repository: {full_name: from}}}}};
}
const shapes = {
  push: pr('synchronize'),
  push_to_a_study_pr: pr('synchronize', {labels: ['tier-b', 'eval-candidate']}),
  push_from_a_fork_with_the_same_branch_name: pr('synchronize', {from: 'fork/repo'}),
  tier_b_label_added: pr('labeled', {label: 'tier-b'}),
  another_label_added: pr('labeled', {label: 'bug'}),
  study_label_added: pr('labeled', {label: 'eval-candidate', labels: ['tier-b', 'eval-candidate']}),
  reopened: pr('reopened'),
  ready_for_review: pr('ready_for_review'),
  ready_without_the_label: pr('ready_for_review', {labels: []}),
  reopened_as_a_draft: pr('reopened', {draft: true}),
  reopened_from_a_fork: pr('reopened', {from: 'fork/repo'}),
  ci_green: ci('success'),
  ci_skipped_by_the_owner: ci('skipped'),
  ci_skipped_by_someone_else: ci('skipped', {actor: 'someone'}),
  ci_red: ci('failure'),
  ci_cancelled: ci('cancelled'),
  ci_of_a_master_push: ci('success', {event: 'push'}),
  ci_green_on_a_fork: ci('success', {from: 'fork/repo'}),
};
const job = wf.jobs.review;
const out = {events: {}, caps: {}, size: {}};
for (const [name, scope] of Object.entries(shapes)) {
  out.events[name] = {
    reviews: Boolean(evaluate(job.if, scope)),
    cancels: Boolean(evaluate(wf.concurrency['cancel-in-progress'], scope)),
    group: template(wf.concurrency.group, scope),
  };
}
const action = job.steps.find(step => step.uses === 'anthropics/claude-code-action@v1');
for (const [name, branch, small, attempt] of [
  ['large', 'feat/x', '', 1], ['small', 'feat/x', 'true', 1], ['small_rerun', 'feat/x', 'true', 2],
  ['small_third_try', 'feat/x', 'true', '3'], ['study', 'codex/eval-reviewer-full-r01-p1-20261105', '', 1],
  ['study_called_small', 'codex/eval-reviewer-full-r01-p1-20261105', 'true', 1],
]) {
  out.caps[name] = template(action.with.claude_args,
    {github: {run_attempt: attempt}, steps: {select: {outputs: {branch}}, size: {outputs: {small}}}})
    .match(/--max-(?:turns|budget-usd) \S+/g);
}
const size = new AsyncFunction('github', 'context', 'core', 'process', job.steps.find(step => step.id === 'size').with.script);
(async () => {
  for (const [name, c] of Object.entries(sizeCases)) {
    const outputs = [], notes = [], calls = [];
    const github = {
      rest: {pulls: {
        get: async () => { calls.push('get'); if (c.getFails) throw new Error('500'); return {data: c.pr}; },
        listFiles: async () => { calls.push('files'); if (c.filesFail) throw new Error('502'); return c.files; },
      }},
      paginate: async (fn, args) => fn(args),
    };
    await size(github, {repo: {owner: 'owner', repo: 'repo'}},
      {setOutput: (k, v) => outputs.push([k, v]), notice: m => notes.push(m), warning: m => notes.push('warning: ' + m)},
      {env: {REVIEW_PR: '61', REVIEW_HEAD: 'head', EVAL_CANDIDATE: c.study ? 'true' : ''}});
    out.size[name] = {outputs, calls, warned: notes.some(n => n.startsWith('warning: '))};
  }
  process.stdout.write(JSON.stringify(out));
})();
"""


def _workflow() -> dict:
    wf = yaml.safe_load(REVIEW.read_text())
    wf["on"] = wf.get("on", wf.get(True))
    wf.pop(True, None)
    return wf


def _pr(lines=(100, 50), files=("backend/app/a.py", "backend/tests/test_a.py"), **more) -> dict:
    return {
        "pr": {
            "additions": lines[0],
            "deletions": lines[1],
            "changed_files": len(files),
            "head": {"sha": "head"},
            "labels": [{"name": "tier-b"}],
            **more,
        },
        "files": [{"filename": name} for name in files],
    }


def _gate(path: str) -> dict:
    return _pr(lines=(2, 1), files=("backend/app/a.py", path))


SIZE_CASES: dict[str, dict] = {
    # Small: at most 150 changed lines, every file listed, none of them the gate's.
    "small_150_lines": _pr(),
    "small_one_line": _pr(lines=(1, 0), files=("backend/app/a.py",)),
    "small_only_deletions": _pr(lines=(0, 150)),
    # Not small.
    "lines_151": _pr(lines=(101, 50)),
    "lines_unknown": _pr(lines=(None, 5)),
    "lines_not_a_number": _pr(lines=("10", 5)),
    "lines_negative": _pr(lines=(-200, 5)),
    "deletions_unknown": _pr(lines=(5, None)),
    "file_count_unknown": {**_pr(), "pr": {**_pr()["pr"], "changed_files": None}},
    "nothing_changed": _pr(lines=(0, 0)),
    "no_files_counted": {**_pr(), "pr": {**_pr()["pr"], "changed_files": 0}},
    "more_files_than_a_page": {**_pr(), "pr": {**_pr()["pr"], "changed_files": 101}},
    "file_list_short_of_the_count": {**_pr(), "files": [{"filename": "backend/app/a.py"}]},
    "head_moved": _pr(head={"sha": "newer"}),
    "study_label": _pr(labels=[{"name": "tier-b"}, {"name": "eval-candidate"}]),
    "study_run": {**_pr(), "study": True},
    "the_pr_cannot_be_read": {**_pr(), "getFails": True},
    "the_files_cannot_be_read": {**_pr(), "filesFail": True},
    # A change to the gate itself is reviewed under the full cap, however small.
    "gate_workflow": _gate(".github/workflows/tier-b-review.yml"),
    "gate_ci_script": _gate(".github/scripts/run-pg-junit-gate.sh"),
    "gate_policy": _gate("tools/release/tier_b.cjs"),
    "gate_review_brief": _gate("docs/release-loop/tier-b-review-brief.md"),
    "gate_migration": _gate("backend/alembic/versions/abc_add.py"),
    "gate_project_rules": _gate("CLAUDE.md"),
    "gate_file_moved_out": {
        **_pr(lines=(2, 1), files=("backend/app/a.py", "docs/moved.md")),
        "files": [
            {"filename": "backend/app/a.py"},
            {"filename": "docs/moved.md", "previous_filename": "tools/release/tier_b.cjs"},
        ],
    },
    # Names that only look like the gate's are ordinary files.
    "not_the_gate": _pr(lines=(2, 1), files=("docs/CLAUDE.md.notes", "backend/tools/release/x.py", "github/a.yml")),
}
SMALL = {"small_150_lines", "small_one_line", "small_only_deletions", "not_the_gate"}


def _run() -> dict:
    result = subprocess.run(
        ["node", "-e", EVALUATOR],
        input=json.dumps({"wf": _workflow(), "sizeCases": SIZE_CASES}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_the_review_wakes_for_a_label_a_reopen_a_ready_pr_and_ci_and_not_for_a_push():
    wf = _workflow()
    assert wf["on"]["pull_request"]["types"] == ["reopened", "synchronize", "labeled", "ready_for_review"]
    assert wf["on"]["workflow_run"] == {"workflows": ["CI"], "types": ["completed"]}
    events = _run()["events"]
    reviews = {name for name, event in events.items() if event["reviews"]}
    assert reviews == {
        "tier_b_label_added",
        "reopened",
        "ready_for_review",
        "ci_green",
        "ci_skipped_by_the_owner",
    }
    # The two that used to wake a runner only to find CI still running.
    assert not events["push"]["reviews"] and not events["another_label_added"]["reviews"]


def test_only_a_push_to_an_ordinary_pr_cancels_a_review_in_flight():
    events = _run()["events"]
    assert {name for name, event in events.items() if event["cancels"]} == {"push"}
    # The study's runs are never cancelled, and neither is a review by a label or by CI.
    assert not events["push_to_a_study_pr"]["cancels"]
    # A fork's branch of the same name lands in the same group (the name is all the group
    # holds), so its push must not be able to stop a review of this repository's branch.
    fork = events["push_from_a_fork_with_the_same_branch_name"]
    assert fork["group"] == events["ci_green"]["group"] and not fork["cancels"] and not fork["reviews"]
    assert not events["ci_green"]["cancels"] and not events["tier_b_label_added"]["cancels"]


def test_a_push_and_the_review_it_supersedes_share_one_group():
    """The push's own run is skipped, so it costs no runner; what it shares with the
    review of the older head, however that review was started, is the group."""
    events = _run()["events"]
    assert {event["group"] for event in events.values()} == {"tier-b-review-feat/x"}


def test_the_cap_follows_the_size_and_a_rerun_gets_the_full_one():
    caps = _run()["caps"]
    full, tight = ["--max-turns 25", "--max-budget-usd 1.50"], ["--max-turns 15", "--max-budget-usd 0.75"]
    study = ["--max-turns 60", "--max-budget-usd 0.40"]
    assert caps["large"] == full
    assert caps["small"] == tight
    # A small review that ran out of room is run again by hand: that run has the full cap.
    assert caps["small_rerun"] == full and caps["small_third_try"] == full
    # The study keeps its own cap whatever the size step says.
    assert caps["study"] == study and caps["study_called_small"] == study


def test_only_a_known_small_ordinary_pr_is_called_small():
    size = _run()["size"]
    assert set(size) == set(SIZE_CASES)
    for name, result in size.items():
        expected = [["small", "true"]] if name in SMALL else []
        assert result["outputs"] == expected, name
    # A study run asks GitHub nothing; a read that fails warns and keeps the full cap.
    assert size["study_run"]["calls"] == []
    assert size["lines_151"]["calls"] == ["get"]
    for unread in ("the_pr_cannot_be_read", "the_files_cannot_be_read"):
        assert size[unread]["warned"] and size[unread]["outputs"] == []


def test_the_size_step_sits_between_the_start_record_and_the_reviewer():
    steps = _workflow()["jobs"]["review"]["steps"]
    order = [step.get("id") or step.get("uses") or step.get("name") for step in steps]
    started, size = order.index("review_started"), order.index("size")
    reviewer = order.index("anthropics/claude-code-action@v1")
    assert (started, size, reviewer) == (started, started + 1, started + 2)
    gate = "steps.ci.outputs.ready == 'true' && steps.still_needed.outputs.proceed == 'true'"
    assert steps[size]["if"] == gate == steps[reviewer]["if"] == steps[started]["if"]
    assert steps[size]["uses"] == "actions/github-script@v8"


def test_what_the_reviewer_may_run_and_which_model_reviews_are_unchanged():
    wf = _workflow()
    args = next(
        step["with"]["claude_args"]
        for step in wf["jobs"]["review"]["steps"]
        if step.get("uses") == "anthropics/claude-code-action@v1"
    )
    assert "--model claude-sonnet-5-5" in args
    assert "--dangerously-skip-permissions" not in args
    assert wf["jobs"]["review"]["timeout-minutes"] == 40
    assert wf["permissions"] == {
        "contents": "read",
        "actions": "read",
        "checks": "write",
        "pull-requests": "write",
        "issues": "read",
        "id-token": "write",
    }


def test_the_approval_check_is_still_signalled_on_every_push():
    """The review no longer wakes on a push. The approval check does not depend on it:
    its own trigger runs on every push and the evaluator reads the current head."""
    trigger = yaml.safe_load((WORKFLOWS / "tier-b-trigger.yml").read_text())
    trigger_on = trigger.get("on", trigger.get(True))
    assert {"opened", "synchronize", "reopened", "labeled", "unlabeled"} <= set(trigger_on["pull_request"]["types"])
    policy = yaml.safe_load((WORKFLOWS / "tier-b.yml").read_text())
    policy_on = policy.get("on", policy.get(True))
    assert policy_on["workflow_run"]["workflows"] == ["Tier-B review", "Tier-B policy trigger"]
    assert "schedule" in policy_on
