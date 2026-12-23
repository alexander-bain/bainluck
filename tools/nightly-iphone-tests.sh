#!/bin/bash
# Scratch only (throwaway branch, never merged). Makes a disposable iPhone simulator, starts it while the
# build runs, and hands over to sweep_run.py.
set -uo pipefail
export SWEEP_T0="$(date +%s)"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${NIGHTLY_IPHONE_OUT:-$ROOT/build/nightly-iphone-tests}"
DERIVED="$OUT/DerivedData"
mkdir -p "$OUT"
stamp() { echo "SWEEP SETUP $1 at $(( $(date +%s) - SWEEP_T0 ))s"; }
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
git -C "$ROOT" rev-parse HEAD > "$OUT/source.txt"
xcodebuild -version > "$OUT/toolchain.txt"; stamp "xcode $(tr '\n' ' ' < "$OUT/toolchain.txt")"
SDK_VERSION="$(xcrun --sdk iphonesimulator --show-sdk-version)"
xcrun simctl list --json > "$OUT/simulators.json"; stamp "listed simulators"
python3 - "$OUT/simulators.json" "$SDK_VERSION" > "$OUT/destination-spec.txt" <<'PY'
import json, re, sys
from pathlib import Path
info = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
target = sys.argv[2].split(".")[:2]
runtimes = sorted(
    (r for r in info.get("runtimes", []) if r.get("isAvailable") and ".iOS-" in r.get("identifier", "")),
    key=lambda r: (
        1 if r.get("version", "").split(".")[:2] == target else 0,
        1 if r.get("version", "").split(".")[:1] == target[:1] else 0,
        tuple(int(v) for v in r["version"].split(".") if v.isdigit()),
        1 if re.fullmatch(r".*\.iOS-\d+-\d+", r["identifier"]) else 0,
    ),
    reverse=True,
)
for runtime in runtimes:
    found = []
    for device in info.get("devices", {}).get(runtime["identifier"], []):
        kind = device.get("deviceTypeIdentifier", "")
        if device.get("isAvailable") and "iPhone" in kind:
            found.append((0 if "Duo" in kind else 1, kind, runtime["identifier"]))
    if found:
        found.sort(key=lambda item: item[0], reverse=True)
        print(found[0][1])
        print(found[0][2])
        raise SystemExit(0)
raise SystemExit("No available iPhone simulator matching SDK " + sys.argv[2])
PY
DEVICE_TYPE="$(sed -n '1p' "$OUT/destination-spec.txt")"
RUNTIME="$(sed -n '2p' "$OUT/destination-spec.txt")"
SIM_UDID="$(xcrun simctl create "nightly-iphone-tests-$$" "$DEVICE_TYPE" "$RUNTIME")"
stamp "made a simulator $DEVICE_TYPE $RUNTIME"
(
  xcrun simctl boot "$SIM_UDID" > "$OUT/boot.log" 2>&1
  xcrun simctl bootstatus "$SIM_UDID" -b >> "$OUT/boot.log" 2>&1
  stamp "simulator is up"
  touch "$OUT/booted"
) &
export SWEEP_ROOT="$ROOT" SWEEP_OUT="$OUT" SWEEP_DERIVED="$DERIVED" SIM_UDID
python3 "$ROOT/tools/sweep_run.py"
SWEEP_EXIT=$?
printf '%s\n' "$SWEEP_EXIT" > "$OUT/test-exit.txt"
exit "$SWEEP_EXIT"
