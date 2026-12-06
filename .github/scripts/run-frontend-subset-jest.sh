#!/usr/bin/env bash
set -euo pipefail
exec python3 - <<'PY'
import json
import os
import subprocess

raw = json.loads(os.environ.get("FRONTEND_TESTS", "[]"))
if (
    not isinstance(raw, list)
    or not raw
    or not all(
        isinstance(item, str)
        and item.startswith("__tests__/")
        and item.endswith((".test.ts", ".test.tsx", ".test.js", ".test.jsx"))
        for item in raw
    )
):
    raise SystemExit("::error::frontend_mode=subset with empty or invalid FRONTEND_TESTS")
files = sorted(set(raw))
print(f"Running {len(files)} cross-tier Jest suite(s): {files}")
raise SystemExit(subprocess.run(["npx", "jest", "--ci", *files], check=False).returncode)
PY
