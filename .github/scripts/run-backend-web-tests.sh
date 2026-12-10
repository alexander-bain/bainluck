#!/usr/bin/env bash
set -euo pipefail

PATTERN="$(
  python3 -c '
import json, os, re
raw = os.environ.get("BACKEND_WEB_TESTS", "[]")
items = json.loads(raw)
if not isinstance(items, list):
    raise SystemExit("BACKEND_WEB_TESTS must be a JSON list")
valid = []
for item in items:
    if not isinstance(item, str) or not item.startswith("__tests__/"):
        raise SystemExit(f"Invalid backend web test path: {item!r}")
    valid.append(item)
if not valid:
    print("")
else:
    print("(" + "|".join(re.escape(p) + "$" for p in valid) + ")")
'
)"

if [ -z "$PATTERN" ]; then
  echo "No impacted backend-to-website reader tests."
  exit 0
fi

cd frontend
if [ ! -d node_modules ]; then
  npm ci
fi
echo "Running targeted cross-tier website Jest suites: $PATTERN"
npx jest --ci --testPathPatterns="$PATTERN"
