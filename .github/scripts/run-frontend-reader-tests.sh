#!/usr/bin/env bash
set -euo pipefail

TESTS=()
while IFS= read -r line; do
  [ -n "$line" ] && TESTS+=("$line")
done < <(
  python3 -c '
import json, os
raw = os.environ.get("FRONTEND_READER_TESTS", "[]")
items = json.loads(raw)
if not isinstance(items, list):
    raise SystemExit("FRONTEND_READER_TESTS must be a JSON list")
for item in items:
    if not isinstance(item, str) or not item.startswith("__tests__/"):
        raise SystemExit(f"Invalid frontend reader test path: {item!r}")
    print(item)
'
)

if [ "${#TESTS[@]}" -eq 0 ]; then
  echo "No impacted frontend cross-tier reader tests."
  exit 0
fi

cd frontend
if [ ! -d node_modules ]; then
  npm ci
fi
echo "Running ${#TESTS[@]} impacted cross-tier website test file(s): ${TESTS[*]}"
npx jest --ci -- "${TESTS[@]}"
