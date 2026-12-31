import os
import json
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import yaml
ROOT = Path(__file__).resolve().parents[3]


def missing_workflow_scripts(root: Path) -> list[tuple[str, str, str]]:
    """Return (workflow_relpath, job_name, missing_script_relpath) for every missing local script."""
    workflows_dir = root / '.github' / 'workflows'
    missing: list[tuple[str, str, str]] = []
    # Match interpreter invocations (`python3 path/to/script.py`, `bash path.sh`, `node path.cjs`)
    # inside workflow `run:` blocks while ignoring heredocs (`- <<'EOF'`), `-c` inline code, `-m` modules,
    # shell variables, and remote URLs.
    cmd_re = re.compile(
        r'(?:^|[;&|(\n])\s*(?:env\s+(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*)?'
        r'(?:python3?|bash|sh|node)\s+([^\n|;&`]+)'
    )
    script_exts = ('.py', '.sh', '.cjs', '.mjs', '.js')

    for wf_path in sorted(workflows_dir.glob('*.yml')) + sorted(workflows_dir.glob('*.yaml')):
        data = yaml.safe_load(wf_path.read_text()) or {}
        jobs = data.get('jobs') or {}
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            default_wd = ((job.get('defaults') or {}).get('run') or {}).get('working-directory') or '.'
            for step in job.get('steps') or []:
                if not isinstance(step, dict) or 'run' not in step:
                    continue
                run_text = str(step['run'] or '')
                step_wd = step.get('working-directory') or default_wd
                if '$' in str(step_wd):
                    continue
                for match in cmd_re.finditer(run_text):
                    tail = match.group(1).strip()
                    if not tail:
                        continue
                    try:
                        tokens = shlex.split(tail, posix=True)
                    except ValueError:
                        tokens = tail.split()
                    for tok in tokens:
                        if tok in ('-', '-c', '-m', '-e', '-n', '-u', '-x', '-euc', '-eu'):
                            break
                        if tok.startswith('-'):
                            continue
                        if tok.startswith(('/', '~', '$', 'http://', 'https://')) or '${{' in tok or '$' in tok:
                            break
                        if any(tok.endswith(ext) for ext in script_exts):
                            base_dir = (root / step_wd).resolve()
                            if any(ch in tok for ch in '*?['):
                                if not any(p.is_file() for p in base_dir.glob(tok)):
                                    missing.append((wf_path.relative_to(root).as_posix(), str(job_name), tok))
                            else:
                                resolved = (base_dir / tok).resolve()
                                if not resolved.is_file():
                                    missing.append((wf_path.relative_to(root).as_posix(), str(job_name), tok))
                        break
    return missing

class WorkflowTests(unittest.TestCase):
    def test_fast_gate_must_finish_before_any_required_backend_context(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        self.assertIn('fast-gate', jobs, 'bounded fast gate is missing')
        # #412: D runs housekeeping guard tests in fast-gate; 553: A runs PR impact subset there (<=10m).
        self.assertEqual(jobs['fast-gate']['timeout-minutes'], 10)
        self.assertEqual(jobs['e2e-contract']['timeout-minutes'], 5)
        self.assertIn('fast-gate', jobs['backend-tests']['needs'])
        self.assertEqual(jobs['backend-tests']['strategy']['matrix']['shard'], list(range(1, 9)))
        self.assertIn('fast-gate', jobs['deploy-after-full']['needs'])
        gate = str(jobs['fast-gate'])
        self.assertIn('3.11', gate)
        self.assertIn('compileall', gate)
        self.assertIn('test_startup', gate)

    def test_normal_ci_is_retained_and_live_deploy_cannot_ignore_failed_fast_gate(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        self.assertNotIn('deploy', jobs)
        self.assertIn('fast-gate', jobs['deploy-after-full']['needs'])
        self.assertIn("needs.fast-gate.result == 'success'", jobs['deploy-after-full']['if'])
        self.assertIn("github.event_name == 'push'", jobs['deploy-after-full']['if'])
        self.assertIn("github.ref == 'refs/heads/master'", jobs['deploy-after-full']['if'])
        for job in ['shard-completeness', 'database-integration', 'frontend-build']:
            self.assertIn("needs.change-scope.outputs.live != 'true'", jobs[job]['if'])

    def test_full_watchdog_has_original_shards_and_alerts_instead_of_rollback(self):
        path = ROOT / '.github/workflows/live-path-watchdog.yml'
        self.assertTrue(path.exists(), 'post-deploy full-suite watchdog missing')
        workflow = yaml.safe_load(path.read_text())
        jobs = workflow['jobs']
        self.assertEqual(jobs['backend-tests']['strategy']['matrix']['shard'], list(range(1, 9)))
        self.assertGreater(len(jobs['database-integration']['steps']), 200)
        self.assertNotIn('deploy', jobs)
        self.assertEqual(jobs['e2e-contract']['timeout-minutes'], 5)
        self.assertNotEqual(workflow['permissions'].get('deployments'), 'write')
        self.assertEqual(workflow['permissions'].get('issues'), 'write')
        self.assertNotIn('veto', jobs)
        self.assertNotIn('rollback', jobs)
        for doc_rel in (
            '.github/workflows/live-path-watchdog.yml',
            'tools/release/live_path.py',
            'docs/release-loop/live-path.md',
        ):
            text = (ROOT / doc_rel).read_text()
            self.assertNotIn('veto.py', text, doc_rel)
            self.assertNotIn('rollback.py', text, doc_rel)

        notify_failure = jobs['notify-failure']
        self.assertLessEqual(notify_failure['timeout-minutes'], 5)
        self.assertNotIn('HEROKU_API_KEY', str(notify_failure))
        self.assertIn("!cancelled()", notify_failure['if'])
        self.assertIn("== 'failure'", notify_failure['if'])
        self.assertNotIn("!= 'success'", notify_failure['if'])
        self.assertIn('now-lines-issue.txt', str(notify_failure))
        self.assertIn('BETTERSTACK_HEARTBEAT_LIVE_WATCHDOG', str(notify_failure))

        notify_cancelled = jobs['notify-cancelled']
        self.assertIn("== 'cancelled'", notify_cancelled['if'])
        self.assertIn('did not run', str(notify_cancelled))
        self.assertNotIn('HEROKU_API_KEY', str(notify_cancelled))
        self.assertIn("needs.change-scope.result == 'success'", jobs['search-recall']['if'])

    def test_every_workflow_script_reference_exists_in_repository(self):
        missing = missing_workflow_scripts(ROOT)
        self.assertEqual(missing, [], f'Workflow(s) name missing scripts: {missing}')

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            wf_dir = tmp_root / '.github' / 'workflows'
            wf_dir.mkdir(parents=True)
            (wf_dir / 'broken.yml').write_text(
                "name: Broken\non: push\njobs:\n"
                "  veto:\n    runs-on: ubuntu-latest\n    steps:\n"
                "      - run: python3 tools/release/veto.py --candidate-sha x\n"
                "  rollback:\n    runs-on: ubuntu-latest\n    steps:\n"
                "      - run: python3 tools/release/rollback.py --provider heroku\n"
            )
            found = missing_workflow_scripts(tmp_root)
            self.assertEqual(
                found,
                [
                    ('.github/workflows/broken.yml', 'veto', 'tools/release/veto.py'),
                    ('.github/workflows/broken.yml', 'rollback', 'tools/release/rollback.py'),
                ],
            )

    def test_corrupt_or_missing_gate_record_cannot_skip_the_watchdog(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/live-path-watchdog.yml').read_text())['jobs']
        command = jobs['select']['steps'][0]['run']
        code = command.split("python3 - <<'MODE'\n", 1)[1].rsplit('\nMODE', 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / 'record.json'
            output = Path(tmp) / 'output'
            code = code.replace('/tmp/release-loop-mode/release-loop-mode.json', str(record))
            for content, expected_live in [('broken',True), ('null',True), ('{"sha":"abc","run_id":"7","run_attempt":"2","live":true}',True), ('{"sha":"abc","run_id":"7","run_attempt":"2","live":false}',False), ('{"sha":"abc","run_id":"7","run_attempt":"1","live":false}',True)]:
                record.write_text(content)
                output.write_text('')
                subprocess.run([sys.executable, '-c', code], env={**os.environ, 'CANDIDATE_SHA':'abc', 'RUN_ID':'7', 'RUN_ATTEMPT':'2', 'GITHUB_OUTPUT':str(output)}, check=True)
                self.assertEqual(output.read_text(), 'live=true\n' if expected_live else 'live=false\n')

    def test_heroku_push_refuses_a_durable_failed_source(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
        self.assertNotIn('deploy', workflow['jobs'])
        job = workflow['jobs']['deploy-after-full']
        deploy_step = next(s for s in job['steps'] if s.get('id') == 'heroku_deploy')
        self.assertEqual(deploy_step['run'].strip(), 'bash .github/scripts/heroku-deploy.sh')
        self.assertEqual(job['env']['GH_TOKEN'], '${{ github.token }}')
        run = (ROOT / '.github/scripts/heroku-deploy.sh').read_text()
        self.assertIn("python3 - <<'SOURCE_VETO'", run, 'Heroku release ignores failed-source receipts')
        code = run.split("python3 - <<'SOURCE_VETO'\n", 1)[1].split('\nSOURCE_VETO', 1)[0]
        self.assertLess(run.index("python3 - <<'SOURCE_VETO'"), run.index('if git push heroku'))
        self.assertGreaterEqual(run.count('check_source_veto'),4)
        self.assertEqual(workflow['permissions']['deployments'], 'read')
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / 'tools/release/discover.py'
            module.parent.mkdir(parents=True)
            module.write_text('def receipt_rows(provider): return []\ndef failed_sources(rows): return {"' + 'a'*40 + '"}\n')
            result = subprocess.run([sys.executable, '-c', code], cwd=tmp, env={**os.environ, 'GITHUB_SHA':'a'*40}, capture_output=True)
            self.assertNotEqual(result.returncode, 0, 'failed source was admitted into Heroku')

    def test_watchdog_preserves_every_full_ci_test_command(self):
        ci = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        watch = yaml.safe_load((ROOT / '.github/workflows/live-path-watchdog.yml').read_text())['jobs']
        for name in ['backend-tests', 'shard-completeness', 'database-integration', 'search-recall', 'frontend-build', 'e2e-contract']:
            # #10708 & #15349: PR-only cross-tier verification steps run only on PRs; the watchdog is always full.
            commands = lambda job: [(step.get('uses'), step.get('run')) for step in job['steps'] if step.get('name') != "Require this run's change-scope attempt" and not str(step.get('name', '')).startswith('Native candidate') and not str(step.get('name', '')).startswith('Verify cross-tier website reader tests')]
            self.assertEqual(commands(ci[name]), commands(watch[name]), name + ' full-suite commands drifted')
        self.assertIn('scope=full', str(watch['change-scope']))

    def test_database_steps_continue_after_failure_but_stop_on_cancellation(self):
        for workflow in ['ci.yml', 'live-path-watchdog.yml']:
            self.assertLess((ROOT / '.github/workflows' / workflow).stat().st_size, 500 * 1024,
                            'GitHub rejects workflow files above 500 KiB')
            job = yaml.safe_load((ROOT / '.github/workflows' / workflow).read_text())['jobs']['database-integration']
            steps = job['steps']
            summaries = [step for step in steps if step.get('id') == 'database_integration_summary']
            self.assertEqual(len(summaries), 1, workflow)
            self.assertIs(steps[-1], summaries[0])
            self.assertEqual(summaries[0]['if'], '${{ !cancelled() }}')
            self.assertTrue(summaries[0]['continue-on-error'], 'summary errors must not change the gate result')
            self.assertEqual(len({step['id'] for step in steps}), len(steps))
            self.assertNotIn('continue-on-error', job)
            for step in steps[:-1]:
                self.assertIn('!cancelled()', step['if'], step.get('name', step.get('uses')))
                self.assertNotIn('success()', step['if'])
                self.assertNotIn('continue-on-error', step, 'original failures must still fail the job')
                if 'pytest' in step.get('run', ''):
                    self.assertIn('matrix.group', step['if'])
                    self.assertIn("needs.change-scope.outputs.reuse != 'true'", step['if'])

    def test_database_summary_lists_both_failed_steps_and_leaves_successes_out(self):
        for workflow in ['ci.yml', 'live-path-watchdog.yml']:
            steps = yaml.safe_load((ROOT / '.github/workflows' / workflow).read_text())['jobs']['database-integration']['steps']
            code = steps[-1]['run'].split("python - <<'SUMMARY'\n", 1)[1].rsplit('\nSUMMARY', 1)[0]
            fixtures = [
                ({'first_integration': {'outcome': 'failure'}, 'passing': {'outcome': 'success'},
                  'second_integration': {'outcome': 'failure'}, 'skipped': {'outcome': 'skipped'}}, True),
                ({'passing': {'outcome': 'success'}, 'skipped': {'outcome': 'skipped'}}, False),
            ]
            with tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / 'summary.md'
                for results, failed in fixtures:
                    output.write_text('')
                    result = subprocess.run([sys.executable, '-c', code], env={**os.environ,
                        'STEP_RESULTS': json.dumps(results), 'INTEGRATION_GROUP': 'shared',
                        'GITHUB_STEP_SUMMARY': str(output)}, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    summary = output.read_text()
                    self.assertEqual(summary.count('## Database integration'), 1)
                    self.assertIn('shared', summary)
                    for name in ['first_integration', 'second_integration']:
                        self.assertEqual(name in summary, failed)
                    self.assertNotIn('passing', summary)
                    self.assertNotIn('skipped', summary)
                    self.assertEqual('No failed steps.' in summary, not failed)

if __name__ == '__main__': unittest.main()
