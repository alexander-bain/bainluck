#!/bin/bash
# Run the complete iPhone unit/UI test scheme (`BainLuckTests`) once on a disposable
# iPhone simulator on a hosted macOS runner without any test-selection subset filters.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${NIGHTLY_IPHONE_OUT:-$ROOT/build/nightly-iphone-tests}"
DERIVED="$OUT/DerivedData"
RESULT_BUNDLE="$OUT/BainLuckTests.xcresult"
mkdir -p "$OUT"
rm -rf "$RESULT_BUNDLE"

# The hosted job is cancelled at 90 minutes, and a cancelled job files no result.
# This script ends itself at 82, which leaves time for the upload and the issue
# (#14412). `SECONDS` counts from the start of this shell.
BUDGET_SECONDS="${NIGHTLY_IPHONE_BUDGET_SECONDS:-4920}"
step() {  # step <log> <command...>: run it inside what is left of the budget
  local log="$1"; shift
  python3 "$ROOT/tools/nightly_iphone_step.py" --log "$log" \
    --seconds "$((BUDGET_SECONDS - SECONDS))" -- "$@"
}

if [[ -z "${DEVELOPER_DIR:-}" ]]; then
  if [[ -d /Applications/Xcode_27.2.app/Contents/Developer ]]; then
    export DEVELOPER_DIR=/Applications/Xcode_27.2.app/Contents/Developer
  elif [[ -d /Applications/Xcode_27.0.app/Contents/Developer ]]; then
    export DEVELOPER_DIR=/Applications/Xcode_27.0.app/Contents/Developer
  fi
fi

SIM_UDID=""
cleanup() {
  if [[ -n "$SIM_UDID" ]]; then
    xcrun simctl shutdown "$SIM_UDID" >/dev/null 2>&1 || true
    xcrun simctl delete "$SIM_UDID" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

SHA="$(git -C "$ROOT" rev-parse HEAD)"
printf '%s\n' "$SHA" > "$OUT/source.txt"
xcodebuild -version > "$OUT/toolchain.txt"
xcrun simctl list --json > "$OUT/simulators.json"
SDK_VERSION="$(xcrun --sdk iphonesimulator --show-sdk-version)"

python3 - "$OUT/simulators.json" "$SDK_VERSION" > "$OUT/destination-spec.txt" <<'PY'
import json
import re
import sys
from pathlib import Path

info = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
target_major_minor = sys.argv[2].split(".")[:2]
# Match tools/watch-iphone-compatibility.sh on hosted CI (`iOS-27-2` exact SDK match),
# while falling back to the newest same-major slab iOS runtime (e.g. local `iOS-27-0`)
# when an exact minor runtime image is not downloaded locally.
runtimes = sorted(
    (
        r
        for r in info.get("runtimes", [])
        if r.get("isAvailable") and ".iOS-" in r.get("identifier", "")
    ),
    key=lambda r: (
        1 if r.get("version", "").split(".")[:2] == target_major_minor else 0,
        1 if r.get("version", "").split(".")[:1] == target_major_minor[:1] else 0,
        tuple(int(v) for v in r["version"].split(".") if v.isdigit()),
        1 if re.fullmatch(r".*\.iOS-\d+-\d+", r["identifier"]) else 0,
    ),
    reverse=True,
)
candidates = []
for runtime in runtimes:
    for device in info.get("devices", {}).get(runtime["identifier"], []):
        kind = device.get("deviceTypeIdentifier", "")
        if device.get("isAvailable") and "iPhone" in kind:
            candidates.append((0 if "Duo" in kind else 1, kind, runtime["identifier"]))
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        print(candidates[0][1])
        print(candidates[0][2])
        raise SystemExit(0)
raise SystemExit(f"No available iPhone simulator matching SDK {sys.argv[2]}")
PY

DEVICE_TYPE="$(sed -n '1p' "$OUT/destination-spec.txt")"
RUNTIME="$(sed -n '2p' "$OUT/destination-spec.txt")"
SIM_UDID="$(xcrun simctl create "nightly-iphone-tests-$$" "$DEVICE_TYPE" "$RUNTIME")"
printf '%s\n' "$SIM_UDID" > "$OUT/destination.txt"
xcrun simctl boot "$SIM_UDID"
xcrun simctl bootstatus "$SIM_UDID" -b

# Resolve packages once before timing tests.
xcodebuild -resolvePackageDependencies \
  -project "$ROOT/ios/Bain Luck/Bain Luck.xcodeproj" \
  -scheme BainLuckTests \
  -derivedDataPath "$DERIVED" \
  > "$OUT/resolve.log" 2>&1

COMMON=(
  -project "$ROOT/ios/Bain Luck/Bain Luck.xcodeproj"
  -scheme BainLuckTests
  -configuration Debug
  -destination "platform=iOS Simulator,id=$SIM_UDID"
  -derivedDataPath "$DERIVED"
  CODE_SIGNING_ALLOWED=NO
  'OTHER_SWIFT_FLAGS=$(inherited) -Xfrontend -disable-sandbox'
)

# Build once, then run every test from that build. A test that hangs costs one
# minute: unit tests here take well under a second.
: > "$OUT/tests.log"
READY_AT=$SECONDS
set +e
step "$OUT/build.log" xcodebuild build-for-testing "${COMMON[@]}"
TEST_EXIT=$?
BUILT_AT=$SECONDS
if [[ "$TEST_EXIT" -eq 0 ]]; then
  step "$OUT/tests.log" xcodebuild test-without-building "${COMMON[@]}" \
    -resultBundlePath "$RESULT_BUNDLE" \
    -parallel-testing-enabled NO \
    -collect-test-diagnostics never \
    -test-timeouts-enabled YES \
    -default-test-execution-time-allowance 60 \
    -maximum-test-execution-time-allowance 60
  TEST_EXIT=$?
else
  python3 "$ROOT/tools/nightly_iphone_step.py" --describe-build --log "$OUT/build.log"
fi
set -e

printf '%s\n' "$TEST_EXIT" > "$OUT/test-exit.txt"
echo "Setup $((READY_AT / 60)) min, build $(((BUILT_AT - READY_AT) / 60)) min, tests $(((SECONDS - BUILT_AT) / 60)) min; exit code $TEST_EXIT (124: this script's own ${BUDGET_SECONDS} s limit)."
# The job log is public: it names the failed tests. What each one said stays in tests.log.
python3 "$ROOT/tools/nightly_iphone_step.py" --describe --log "$OUT/tests.log" | tee "$OUT/slowest-classes.txt"

python3 "$ROOT/tools/watch_iphone_receipt.py" \
  --log "$OUT/tests.log" \
  --exit-code "$TEST_EXIT" \
  --sha "$SHA" \
  --output "$OUT/receipt.json" \
  --suite-name "All tests" \
  --min-tests 7800
