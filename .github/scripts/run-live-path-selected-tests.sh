#!/usr/bin/env bash
set -euo pipefail
if [ -d tools/speed ]; then
  python -m compileall -q tools/speed
  while IFS= read -r -d '' SCRIPT; do bash -n "$SCRIPT"; done < <(find tools/speed -name '*.sh' -print0)
fi
SMOKE_TEST="${1:-tests/test_startup.py}" python - <<'PYCODE'
import json, os, subprocess, sys
tests = json.loads(os.environ["SELECTED_TESTS"])
smoke = os.environ["SMOKE_TEST"]
if not tests or smoke not in tests:
    raise SystemExit(f"No selected tests or missing {smoke}")
subprocess.run([sys.executable, "-m", "pytest", *tests, "-q"], cwd="backend", check=True)
PYCODE
