#!/bin/bash
# native — the unattended TestFlight path: archive → export → upload, no Xcode UI.
#
# WHY THIS EXISTS
# ---------------
# Build 7 reached TestFlight by a person driving Xcode. Everything the app has
# shipped since — the phone writing swipe/share/open rows among it — is invisible
# to Alex's phone until a build 8 exists, and nothing in this repo could make one.
# `tools/native-release-check.sh` proves the app can be ARCHIVED; it stops there.
# This carries the archive the remaining two steps.
#
# WHAT IS AND IS NOT AUTOMATED
#   archive  — no credential needed.
#   export   — no credential needed either, given an App Store distribution
#              profile ("iOS Team Store Provisioning Profile") for every bundle
#              the app carries: the app, the widget, and since #4932 the Watch
#              app and its SavedGlance extension. Preflight checks each one.
#   upload   — needs an App Store Connect API key, which is Alex's to mint. The
#              script takes it from the environment and never writes it anywhere
#              tracked (standing credential rule). Absent the key the script
#              stops AT the upload step having already produced the .ipa, and
#              says so in one line.
#
# THE TRAP THIS IS BUILT AROUND (gotcha #124, inherited from native-release-check)
# ------------------------------------------------------------------------------
# `xcodebuild archive` has exited 0 with no archive on disk, in this very repo.
# So no step here is graded on `$?`: every one grades its ARTIFACT — the archive
# directory, the .app inside it, the .ipa's size and its Payload — and reads the
# exit code only as one more fact to print. Same for `altool`, whose JSON carries
# `product-errors` on a delivery that exits 0.
#
# THE SECOND TRAP: A BUILD NUMBER THAT IS NOT THE ONE YOU GRADED
# --------------------------------------------------------------
# Xcode's export step renumbers builds by default (manageAppVersionAndBuildNumber).
# The export options file turns that off and this script reads CFBundleVersion
# back OUT of the exported .ipa, so the number it reports is the number App Store
# Connect will receive, not the number we asked for.
#
# USAGE
#   tools/native-upload.sh --dry-run                       # preflight only; runs no build
#   tools/native-upload.sh --archive --build 8
#   tools/native-upload.sh --export  --build 8             # archive + .ipa  (no credential)
#   tools/native-upload.sh --validate --build 8            # + App Store validation (key)
#   tools/native-upload.sh --upload --internal-only --build 8  # + internal TestFlight delivery (key)
#   tools/native-upload.sh --upload --owner-line-game-release 1.1.0 --build 8  # + App Store 1.1 owner-line upload
#   tools/native-upload.sh --export --reuse-archive
#
#   --repo PATH                        archive that tree instead of the script's own
#   --allow-stale-tree                 build anyway from a tree that is behind master or dirty
#   --internal-only                    allow BL_DAILY_GAME_ENABLED != NO for internal TestFlight only (refused for --validate)
#   --owner-line-game-release 1.1.0    allow BL_DAILY_GAME_ENABLED != NO for App Store 1.1 (version string 1.1.0) only (owner's own line)
#   --marketing-version VER            override MARKETING_VERSION (default: from project file)
#   --macos-only                       skip the iOS half and run only the macOS companion from the same tree/commit
#
# CREDENTIALS (upload/validate only; never committed, never printed)
#   ASC_KEY_ID     App Store Connect API key id       (e.g. ABCD123456)
#   ASC_ISSUER_ID  the issuer uuid from the same page
#   ASC_KEY_PATH   path to the downloaded AuthKey_<ASC_KEY_ID>.p8
#
# EXIT
#   0  every step attempted produced a graded artifact
#   1  a step ran and its artifact is wrong or missing
#   2  the rig itself is unusable (no project, bad arguments, missing credential
#      for a mode that needs one) — nothing was built
set -uo pipefail

# WHICH TREE GETS ARCHIVED (#5480's class, in the release tool)
# ------------------------------------------------------------
# `REPO_ROOT` comes from the SCRIPT'S OWN LOCATION, so
# `bash ~/bainluck/tools/native-upload.sh` archives ~/bainluck no matter which
# worktree you are standing in. For a release that default is right — a TestFlight
# build should be master, not a lane branch — and it is deliberately kept. What
# was wrong is that the script never SAID so, and never looked at whether that
# tree was current. `native-gates.sh` had the same bug and was fixed for it
# (#5480); the same silence in the tool that produces the binary means shipping
# stale code to Alex's phone with a clean-looking log. So the tree, its branch,
# its sha and its distance from the REMOTE master are printed in every mode, and
# the modes that actually build refuse a tree that is behind or dirty in `ios/`
# unless `--allow-stale-tree` says otherwise. `--repo PATH` picks a different one.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT_SOURCE="the script's own location"
ALLOW_STALE_TREE=0
# --repo is read before anything derives from REPO_ROOT, so the whole preflight
# describes the tree the caller actually meant.
_argv=("$@")
for _i in "${!_argv[@]}"; do
  if [ "${_argv[$_i]}" = "--repo" ]; then
    _next=$(( _i + 1 ))
    _cand="${_argv[$_next]:-}"
    if [ -z "$_cand" ] || [ ! -d "$_cand" ]; then
      echo "FAIL: --repo needs a directory that exists, got '${_cand:-<nothing>}'" >&2
      exit 2
    fi
    REPO_ROOT="$(cd "$_cand" && pwd)"
    REPO_ROOT_SOURCE="--repo"
  fi
done
PROJECT="$REPO_ROOT/ios/Bain Luck/Bain Luck.xcodeproj"
PBXPROJ="$PROJECT/project.pbxproj"
EXPORT_OPTIONS="${NATIVE_EXPORT_OPTIONS:-$REPO_ROOT/ios/ExportOptions-AppStore.plist}"
LOG_DIR="${NATIVE_UPLOAD_LOG_DIR:-/tmp}"
ARCHIVE="${NATIVE_UPLOAD_ARCHIVE:-/tmp/BainLuck-appstore.xcarchive}"
EXPORT_DIR="${NATIVE_UPLOAD_EXPORT_DIR:-/tmp/BainLuck-appstore-export}"
DERIVED_DATA_ROOT="${NATIVE_DERIVED_DATA_ROOT:-$HOME/Library/Developer/Xcode/DerivedData}"
ARCHIVE_DERIVED_DATA="${NATIVE_UPLOAD_DERIVED_DATA:-$LOG_DIR/BainLuck-appstore-deriveddata}"
ARCHIVE_LOG="$LOG_DIR/native-upload-archive.txt"
EXPORT_LOG="$LOG_DIR/native-upload-export.txt"
DELIVER_LOG="$LOG_DIR/native-upload-deliver.txt"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MAC_UPLOAD_SCRIPT="${NATIVE_MAC_UPLOAD_SCRIPT:-$SCRIPT_DIR/native-mac-upload.sh}"
MAC_EXPORT_OPTIONS="${NATIVE_MAC_EXPORT_OPTIONS:-$REPO_ROOT/ios/ExportOptions-MacAppStore.plist}"
MAC_ARCHIVE="${NATIVE_MAC_UPLOAD_ARCHIVE:-/tmp/BainLuck-macos-appstore.xcarchive}"
MAC_EXPORT_DIR="${NATIVE_MAC_UPLOAD_EXPORT_DIR:-/tmp/BainLuck-macos-appstore-export}"
SCHEME="${NATIVE_UPLOAD_SCHEME:-Bain Luck}"
APP_BUNDLE_ID="com.bainluck.Bain-Luck"
WIDGET_BUNDLE_ID="com.bainluck.Bain-Luck.BainLuckWidget"
CLIP_BUNDLE_ID="com.bainluck.Bain-Luck.Clip"
# Physical invocation (QR/NFC) uncompressed size ceiling for iOS App Clips.
CLIP_MAX_UNCOMPRESSED_BYTES=15728640
PROFILE_DIR="${NATIVE_PROFILE_DIR:-$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles}"

MODE=""
BUILD_NUMBER=""
REUSE_ARCHIVE=0
INTERNAL_ONLY=0
MACOS_ONLY=0
MARKETING_VERSION_OVERRIDE=""
OWNER_LINE_GAME_RELEASE=""
OWNER_LINE_GAME_RELEASE_SET=0
OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION="1.1.0"
CALL148_RECORD_PATH="${NATIVE_CALL148_RECORD_PATH:-$HOME/.bainluck/call148-build-record.json}"

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|--preflight) MODE="dry-run" ;;
    --archive)             MODE="archive" ;;
    --export)              MODE="export" ;;
    --validate)            MODE="validate" ;;
    --upload)              MODE="upload" ;;
    --reuse-archive)       REUSE_ARCHIVE=1 ;;
    --allow-stale-tree)    ALLOW_STALE_TREE=1 ;;
    --internal-only)       INTERNAL_ONLY=1 ;;
    --macos-only)          MACOS_ONLY=1 ;;
    --marketing-version)
      if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
        echo "FAIL: --marketing-version requires a version string (e.g. 1.2.0)" >&2
        exit 2
      fi
      shift
      MARKETING_VERSION_OVERRIDE="${1:-}"
      ;;
    --owner-line-game-release)
      OWNER_LINE_GAME_RELEASE_SET=1
      if [ $# -lt 2 ]; then
        echo "FAIL: --owner-line-game-release requires '$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION' (got nothing)" >&2
        exit 2
      fi
      shift
      OWNER_LINE_GAME_RELEASE="${1:-}"
      ;;
    --repo)                shift ;;  # already consumed above, before REPO_ROOT derived
    --build)               shift; BUILD_NUMBER="${1:-}" ;;
    -h|--help)             sed -n '1,62p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "FAIL: unknown argument '$1' (see --help)" >&2; exit 2 ;;
  esac
  shift
done

if [ -n "$MARKETING_VERSION_OVERRIDE" ] && ! [[ "$MARKETING_VERSION_OVERRIDE" =~ ^[0-9]+(\.[0-9]+)+$ ]]; then
  echo "FAIL: --marketing-version takes a numeric dotted version (e.g. 1.2.0), got '$MARKETING_VERSION_OVERRIDE'" >&2
  exit 2
fi
if [ "$OWNER_LINE_GAME_RELEASE_SET" -eq 1 ] && [ "$OWNER_LINE_GAME_RELEASE" != "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ]; then
  echo "FAIL: --owner-line-game-release only accepts '$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION', got '$OWNER_LINE_GAME_RELEASE'" >&2
  exit 2
fi
if [ "$OWNER_LINE_GAME_RELEASE_SET" -eq 1 ] && [ -n "$MARKETING_VERSION_OVERRIDE" ] && [ "$MARKETING_VERSION_OVERRIDE" != "$OWNER_LINE_GAME_RELEASE" ]; then
  echo "FAIL: --marketing-version '$MARKETING_VERSION_OVERRIDE' disagrees with --owner-line-game-release '$OWNER_LINE_GAME_RELEASE'" >&2
  exit 2
fi
if [ "$OWNER_LINE_GAME_RELEASE_SET" -eq 1 ] && [ "$INTERNAL_ONLY" -eq 1 ]; then
  echo "FAIL: --owner-line-game-release cannot be combined with --internal-only" >&2
  exit 2
fi

if [ -z "$MODE" ]; then
  echo "FAIL: name a mode — --dry-run, --archive, --export, --validate or --upload" >&2
  exit 2
fi
if [ -n "$BUILD_NUMBER" ] && ! [[ "$BUILD_NUMBER" =~ ^[0-9]+$ ]]; then
  echo "FAIL: --build takes a whole number, got '$BUILD_NUMBER'" >&2
  exit 2
fi

fail=0
note() { echo "  $1"; }
step() { echo; echo "==> $1"; }

# ─── PREFLIGHT ────────────────────────────────────────────────────────────────
# Everything checkable before a five-minute archive is checked before it. An
# export that dies on a missing distribution profile after the build is the same
# failure as one that dies before it, minus five minutes and a clear sentence.
step "preflight"

if [ ! -d "$PROJECT" ]; then
  echo "FAIL: no project at $PROJECT" >&2
  exit 2
fi
note "project : $PROJECT"

# ─── WHICH TREE, AND IS IT CURRENT ────────────────────────────────────────────
# Graded on the tree's own facts, never on $? — a tree can be a perfectly healthy
# git repo and still be the wrong one. The distance is measured against the
# REMOTE master by ls-remote, not against the local `origin/master` ref, because a
# checkout that has not fetched in hours has a stale local ref that would report a
# reassuring 0. If the remote sha is not present locally we say "unknown", which
# is a third answer and not a pass (gotcha #53: an absence is not a clean bill).
#
# TWO KINDS OF BAD NEWS, AND ONLY ONE OF THEM IS A REFUSAL. `TREE_STALE` is a
# MEASURED defect — this tree is demonstrably behind master, or demonstrably has
# uncommitted `ios/` changes — and it stops a build. `TREE_UNSURE` is the absence
# of a measurement: no git, no network, no local copy of the remote sha. Refusing
# on that would make the rig unusable offline and would refuse a perfectly good
# export from a tarball, so it is printed loudly and passes. Conflating the two
# is how a guard gets switched off wholesale the first time it is wrong.
TREE_STALE=""
TREE_UNSURE=""
if ! git -C "$REPO_ROOT" rev-parse --git-dir >/dev/null 2>&1; then
  note "tree    : $REPO_ROOT  (resolved from $REPO_ROOT_SOURCE) — NOT a git repo"
  TREE_UNSURE="not a git repo, so nothing here can say what code is in this build"
else
  TREE_BRANCH=$(git -C "$REPO_ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null)
  TREE_SHA=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null)
  note "tree    : $REPO_ROOT  (resolved from $REPO_ROOT_SOURCE)"
  note "          $TREE_BRANCH @ ${TREE_SHA:0:9}"

  IOS_DIRTY=$(git -C "$REPO_ROOT" status --porcelain -- ios/ 2>/dev/null | wc -l | tr -d ' ')
  REMOTE_MASTER=$(git -C "$REPO_ROOT" ls-remote origin refs/heads/master 2>/dev/null | /usr/bin/awk '{print $1}')

  if [ -z "$REMOTE_MASTER" ]; then
    note "          vs remote master: UNKNOWN — ls-remote said nothing (offline?)"
    TREE_UNSURE="cannot reach origin, so this tree's distance from master is unmeasured"
  elif ! git -C "$REPO_ROOT" cat-file -e "$REMOTE_MASTER^{commit}" 2>/dev/null; then
    note "          vs remote master: UNKNOWN — ${REMOTE_MASTER:0:9} is not in this tree yet (fetch)"
    TREE_UNSURE="the remote master commit is not local, so containment is unmeasured"
  elif git -C "$REPO_ROOT" merge-base --is-ancestor "$REMOTE_MASTER" HEAD 2>/dev/null; then
    note "          vs remote master: CONTAINS ${REMOTE_MASTER:0:9} — current"
  else
    BEHIND=$(git -C "$REPO_ROOT" rev-list --count "HEAD..$REMOTE_MASTER" 2>/dev/null)
    IOS_BEHIND=$(git -C "$REPO_ROOT" diff --name-only "HEAD..$REMOTE_MASTER" -- ios/ 2>/dev/null | wc -l | tr -d ' ')
    note "          vs remote master: BEHIND by ${BEHIND:-?} commit(s), ${IOS_BEHIND:-?} of them touching ios/"
    TREE_STALE="behind remote master by ${BEHIND:-?} commit(s) (${IOS_BEHIND:-?} touching ios/)"
  fi

  if [ "${IOS_DIRTY:-0}" != "0" ]; then
    note "          ios/ working tree: $IOS_DIRTY uncommitted change(s) — the build would include them"
    TREE_STALE="${TREE_STALE:+$TREE_STALE; }$IOS_DIRTY uncommitted change(s) under ios/"
  fi
fi

if [ -n "$TREE_UNSURE" ]; then
  note "          ** UNVERIFIED: $TREE_UNSURE"
fi

# The refusal binds only the modes that produce a binary. --dry-run must stay
# runnable on any tree — a preflight that refuses to describe a bad tree is how
# you end up with no warning at all — so it REPORTS and passes.
if [ -n "$TREE_STALE" ] && [ "$MODE" != "dry-run" ] && [ "$ALLOW_STALE_TREE" = "0" ]; then
  echo
  echo "FAIL: refusing to build from this tree — $TREE_STALE" >&2
  echo "      A TestFlight build is the code Alex's phone runs; a stale tree ships" >&2
  echo "      silently and the log looks clean (#5480's class)." >&2
  echo "      Fix the tree, or pass --repo <path>, or --allow-stale-tree if you mean it." >&2
  exit 2
fi

# The build number. --build is the authority; the project file is only consulted
# so a --dry-run on a machine with no argument still prints a concrete plan.
#
# That fallback is the HIGHEST CURRENT_PROJECT_VERSION in the file, not the app
# target's — the project holds two (the app's and the watch app's) and picking
# the right one means parsing pbxproj in bash, which is how a rig starts lying.
# It is labelled as the guess it is, and the two modes where being wrong costs
# something real (App Store Connect refuses a build number it has already seen,
# after the upload) refuse to run without an explicit --build.
PROJECT_BUILD=$(/usr/bin/grep -o 'CURRENT_PROJECT_VERSION = [0-9]*' "$PBXPROJ" 2>/dev/null \
  | /usr/bin/awk '{print $3}' | sort -rn | head -1)
PROJECT_BUILD=${PROJECT_BUILD:-?}
EFFECTIVE_BUILD="${BUILD_NUMBER:-$PROJECT_BUILD}"
if [ -n "$BUILD_NUMBER" ]; then
  note "build   : $EFFECTIVE_BUILD (--build)"
else
  note "build   : $EFFECTIVE_BUILD (highest in the project file — a guess)"
fi
PROJECT_MARKETING_VERSION=$(/usr/bin/grep -m1 -o 'MARKETING_VERSION = [^;]*' "$PBXPROJ" 2>/dev/null \
  | /usr/bin/sed 's/^MARKETING_VERSION = //' | tr -d '"' | tr -d ' ')
PROJECT_MARKETING_VERSION=${PROJECT_MARKETING_VERSION:-?}
EFFECTIVE_MARKETING_VERSION="${MARKETING_VERSION_OVERRIDE:-${OWNER_LINE_GAME_RELEASE:-$PROJECT_MARKETING_VERSION}}"
if [ -z "$EFFECTIVE_MARKETING_VERSION" ]; then
  EFFECTIVE_MARKETING_VERSION="?"
fi
note "version : $EFFECTIVE_MARKETING_VERSION ($EFFECTIVE_BUILD)"
if [ "$MACOS_ONLY" = "1" ]; then
  note "targets : macOS only (--macos-only)"
else
  note "targets : iOS then macOS (Call 201)"
fi

# Signing identity. `security find-identity` lists an identity per line; the
# name is what matters, not the count, because a machine with a Development
# identity and no Distribution one passes any count-based test.
if security find-identity -v -p codesigning 2>/dev/null | /usr/bin/grep -q "Apple Distribution"; then
  note "identity: Apple Distribution present"
else
  fail=1
  echo "FAIL: no 'Apple Distribution' code-signing identity in the keychain."
  note "An App Store export cannot be signed with a Development identity."
fi

# Export options. Validated BEFORE the provisioning-profile check so we can read
# `signingStyle` and `provisioningProfiles` from `$EXPORT_OPTIONS` when present.
# `plutil -lint` catches malformed files; the method and renumber checks catch
# files that export a testing archive or let Xcode rewrite CFBundleVersion.
if [ ! -f "$EXPORT_OPTIONS" ]; then
  fail=1
  echo "FAIL: no export options at $EXPORT_OPTIONS"
else
  if ! /usr/bin/plutil -lint "$EXPORT_OPTIONS" >/dev/null 2>&1; then
    fail=1
    echo "FAIL: $EXPORT_OPTIONS is not a valid plist"
  else
    method=$(/usr/bin/plutil -extract method raw -o - "$EXPORT_OPTIONS" 2>/dev/null || echo "")
    manage=$(/usr/bin/plutil -extract manageAppVersionAndBuildNumber raw -o - "$EXPORT_OPTIONS" 2>/dev/null || echo "")
    signing_style=$(/usr/bin/plutil -extract signingStyle raw -o - "$EXPORT_OPTIONS" 2>/dev/null || echo "automatic")
    note "export  : method=$method signingStyle=${signing_style:-automatic} manageAppVersionAndBuildNumber=$manage"
    if [ "$method" != "app-store-connect" ] && [ "$method" != "app-store" ]; then
      fail=1
      echo "FAIL: export method '$method' does not produce an App Store build."
    fi
    if [ "$manage" = "true" ] || [ "$manage" = "1" ]; then
      fail=1
      echo "FAIL: manageAppVersionAndBuildNumber is on — Xcode would renumber the"
      note "build during export and the number we graded is not the number shipped."
    fi
  fi
fi

# The App Store distribution profiles. A Store profile has no ProvisionedDevices
# array — that absence separates Store from Team Development of the same id.
# When export options specify `signingStyle = manual` (or name a profile in
# `provisioningProfiles`), match the exact mapped Name or UUID and check every
# candidate instead of taking the first bundle-id match, then verify expiry and
# (for the App Clip host app) `associated-appclip-app-identifiers`.
HAS_APP_CLIP=0
if /usr/bin/grep -q "com\.apple\.product-type\.application\.on-demand-install-capable" "$PBXPROJ" 2>/dev/null; then
  HAS_APP_CLIP=1
fi
EMBEDDED_BUNDLE_IDS=$(/usr/bin/grep -o "PRODUCT_BUNDLE_IDENTIFIER = \"\{0,1\}$APP_BUNDLE_ID\.[A-Za-z0-9.-]*" "$PBXPROJ" 2>/dev/null \
  | /usr/bin/sed 's/.*= "\{0,1\}//' | sort -u)
if [ "$HAS_APP_CLIP" = "1" ]; then
  PROFILE_BUNDLE_IDS=$(printf '%s\n' "$APP_BUNDLE_ID" "$WIDGET_BUNDLE_ID" "$CLIP_BUNDLE_ID" $EMBEDDED_BUNDLE_IDS | awk 'NF && !seen[$0]++')
else
  PROFILE_BUNDLE_IDS=$(printf '%s\n' "$APP_BUNDLE_ID" "$WIDGET_BUNDLE_ID" $EMBEDDED_BUNDLE_IDS | awk 'NF && !seen[$0]++')
fi

profile_report=$(/usr/bin/python3 - "$PROFILE_DIR" "$EXPORT_OPTIONS" "J893F72P4R" "$APP_BUNDLE_ID" "$CLIP_BUNDLE_ID" "$HAS_APP_CLIP" "$PROFILE_BUNDLE_IDS" <<'PY'
import datetime, glob, os, plistlib, subprocess, sys

prof_dir, export_opts_path, team_id, app_bid, clip_bid, has_clip_str, bids_text = sys.argv[1:8]
has_clip = has_clip_str == "1"
bids = [b for b in bids_text.splitlines() if b.strip()]

signing_style = "automatic"
prof_map = {}
if os.path.isfile(export_opts_path):
    try:
        with open(export_opts_path, "rb") as fh:
            eo = plistlib.load(fh)
        if isinstance(eo, dict):
            signing_style = str(eo.get("signingStyle") or "automatic")
            raw_map = eo.get("provisioningProfiles")
            if isinstance(raw_map, dict):
                prof_map = {str(k): str(v) for k, v in raw_map.items() if v is not None}
    except Exception:
        pass

manual_mode = signing_style == "manual"
now = datetime.datetime.now(datetime.timezone.utc)

store_profiles = []
for path in sorted(glob.glob(os.path.join(prof_dir, "*.mobileprovision"))):
    proc = subprocess.run(["security", "cms", "-D", "-i", path], capture_output=True)
    if proc.returncode != 0:
        continue
    try:
        pl = plistlib.loads(proc.stdout)
    except Exception:
        continue
    if not isinstance(pl, dict) or "ProvisionedDevices" in pl:
        continue
    ent = pl.get("Entitlements")
    if not isinstance(ent, dict):
        continue
    appid = str(ent.get("application-identifier") or "")
    name = str(pl.get("Name") or "")
    uuid = str(pl.get("UUID") or "")
    exp_raw = pl.get("ExpirationDate")
    exp_dt = None
    exp_iso = ""
    if isinstance(exp_raw, datetime.datetime):
        exp_dt = exp_raw if exp_raw.tzinfo else exp_raw.replace(tzinfo=datetime.timezone.utc)
        exp_iso = exp_dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif isinstance(exp_raw, str):
        exp_iso = exp_raw.strip()
        try:
            exp_dt = datetime.datetime.strptime(exp_iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            exp_dt = None
    clip_ent = ent.get("com.apple.developer.associated-appclip-app-identifiers")
    clip_list = [str(x) for x in clip_ent] if isinstance(clip_ent, (list, tuple)) else []
    store_profiles.append({
        "path": path,
        "appid": appid,
        "name": name,
        "uuid": uuid,
        "exp_iso": exp_iso,
        "exp_dt": exp_dt,
        "clip_list": clip_list,
    })

had_fail = False
for bid in bids:
    want_appid = f"{team_id}.{bid}"
    mapped = prof_map.get(bid)
    if manual_mode and not mapped:
        had_fail = True
        print(f"FAIL|missing mapping in {os.path.basename(export_opts_path)} provisioningProfiles for {bid}")
        continue

    candidates = [p for p in store_profiles if p["appid"] == want_appid]
    if mapped:
        matched = [p for p in candidates if mapped in (p["name"], p["uuid"])]
        if not matched:
            had_fail = True
            print(f"FAIL|no App Store distribution profile matching '{mapped}' installed for {bid}")
            continue
        candidates = matched

    if not candidates:
        had_fail = True
        print(f"FAIL|no App Store distribution profile installed for {bid}")
        print("NOTE|Xcode → Settings → Accounts → Download Manual Profiles, or supply an")
        print("NOTE|ASC key and the export step can fetch one with -allowProvisioningUpdates.")
        continue

    # Evaluate validity across all matched Store candidates: if manual named an
    # unambiguous profile (by UUID, or all identically named candidates), reject
    # on unparseable/expired dates or missing App Clip entitlements.
    unparseable = [p for p in candidates if p["exp_dt"] is None]
    unexpired = [p for p in candidates if p["exp_dt"] is not None and p["exp_dt"] >= now]
    if not unexpired:
        had_fail = True
        if unparseable and len(unparseable) == len(candidates):
            pexp = unparseable[0]["exp_iso"]
            print(f"FAIL|could not read that profile's expiry date ('{pexp}').")
            print("NOTE|Unparsed, an expired profile would pass this check.")
        else:
            expired = [p for p in candidates if p["exp_dt"] is not None]
            pexp = (expired[0]["exp_iso"] if expired else candidates[0]["exp_iso"])
            print(f"FAIL|that distribution profile EXPIRED on {pexp}.")
        continue

    selected_pool = unexpired
    if has_clip and bid == app_bid:
        want_clip_id = f"{team_id}.{clip_bid}"
        clip_ready = [p for p in selected_pool if want_clip_id in p["clip_list"]]
        if not clip_ready:
            had_fail = True
            print(f"FAIL|Store profile for {bid} lacks Entitlements.com.apple.developer.associated-appclip-app-identifiers containing {want_clip_id}")
            continue
        selected_pool = clip_ready

    chosen = selected_pool[0]
    label = f"{chosen['name']} ({chosen['uuid']})" if chosen["uuid"] else chosen["name"]
    print(f"OK|profile : {bid} → {label} (expires {chosen['exp_iso']})")

sys.exit(1 if had_fail else 0)
PY
)
profile_rc=$?
while IFS= read -r _pline; do
  case "$_pline" in
    OK\|*)   note "${_pline#OK|}" ;;
    NOTE\|*) note "${_pline#NOTE|}" ;;
    FAIL\|*) fail=1; echo "FAIL: ${_pline#FAIL|}" ;;
  esac
done <<< "$profile_report"
if [ "$profile_rc" -ne 0 ]; then
  fail=1
fi

# Credentials. REPORTED in every mode, REQUIRED only by the two that talk to
# Apple. Never echoed: the id is a secret's neighbour, and standing rule says a
# session holding one writes it nowhere.
CREDS_OK=1
for v in ASC_KEY_ID ASC_ISSUER_ID ASC_KEY_PATH; do
  if [ -z "${!v:-}" ]; then CREDS_OK=0; fi
done
if [ "$CREDS_OK" = "1" ] && [ ! -f "${ASC_KEY_PATH:-}" ]; then
  CREDS_OK=0
  note "key file: ASC_KEY_PATH is set but names no file"
fi
if [ "$CREDS_OK" = "1" ]; then
  note "asc key : present (id ending ${ASC_KEY_ID: -4})"
else
  note "asc key : ABSENT — archive and export still run; upload does not"
fi

# Master's resolved SPM checkout, borrowed rather than re-resolved (#117) and
# linked into the archive's own DerivedData folder so `Upload Crashlytics dSYMs`
# (`${BUILD_DIR%/Build/*}/SourcePackages/.../Crashlytics/run`) finds it on any
# worktree or `--repo` tree without manual setup or exit 65.
CRASHLYTICS_REL="checkouts/firebase-ios-sdk/Crashlytics/run"
count_spm_entries() {
  local sp_dir="$1" count=0 entry
  for entry in "$sp_dir/artifacts"/* "$sp_dir/checkouts"/*; do
    [ -e "$entry" ] && count=$((count + 1))
  done
  echo "$count"
}

SPM_STORE=""
SPM_STORE_SOURCE=""
if [ -n "${BAINLUCK_SPM_STORE:-}" ]; then
  SPM_STORE="$BAINLUCK_SPM_STORE"
  SPM_STORE_SOURCE="BAINLUCK_SPM_STORE"
else
  best_spm=""
  best_count=-1
  best_is_real=0
  for cand in "$DERIVED_DATA_ROOT"/Bain_Luck-*/SourcePackages; do
    [ -d "$cand" ] || continue
    [ -e "$cand/$CRASHLYTICS_REL" ] || continue
    cand_count=$(count_spm_entries "$cand")
    cand_is_real=1
    [ -L "$cand" ] && cand_is_real=0
    if [ "$cand_count" -gt "$best_count" ] || { [ "$cand_count" -eq "$best_count" ] && [ "$cand_is_real" -gt "$best_is_real" ]; }; then
      best_spm="$cand"
      best_count="$cand_count"
      best_is_real="$cand_is_real"
    fi
  done
  if [ -n "$best_spm" ]; then
    SPM_STORE="$best_spm"
    SPM_STORE_SOURCE="discovered under $DERIVED_DATA_ROOT"
  fi
fi

NEEDS_CRASHLYTICS=0
if /usr/bin/grep -q "SourcePackages/$CRASHLYTICS_REL" "$PBXPROJ" 2>/dev/null; then
  NEEDS_CRASHLYTICS=1
fi

SPM_FLAGS=()
if [ -n "${BAINLUCK_SPM_STORE:-}" ] && [ ! -d "$SPM_STORE" ]; then
  fail=1
  echo "FAIL: BAINLUCK_SPM_STORE does not exist: $SPM_STORE"
elif [ "$NEEDS_CRASHLYTICS" = "1" ] && [ "$REUSE_ARCHIVE" != "1" ] && { [ -z "$SPM_STORE" ] || [ ! -e "$SPM_STORE/$CRASHLYTICS_REL" ]; }; then
  fail=1
  echo "FAIL: no borrowed SourcePackages checkout containing $CRASHLYTICS_REL under $DERIVED_DATA_ROOT (needed by Upload Crashlytics dSYMs, or archive stops with exit 65; resolve packages in Xcode once or set BAINLUCK_SPM_STORE)."
fi

if [ -n "$SPM_STORE" ] && [ -d "$SPM_STORE" ]; then
  SPM_FLAGS=(-derivedDataPath "$ARCHIVE_DERIVED_DATA" -clonedSourcePackagesDirPath "$SPM_STORE")
  note "spm     : borrowing $SPM_STORE ($SPM_STORE_SOURCE)"
  note "derived : $ARCHIVE_DERIVED_DATA (SourcePackages linked before archive)"
elif [ "$fail" -eq 0 ]; then
  note "spm     : no store under $DERIVED_DATA_ROOT — the archive will resolve packages itself"
fi

# Call 148: fail closed unless BL_DAILY_GAME_ENABLED = NO in every config,
# or --internal-only is explicitly requested for an internal TestFlight build.
# --internal-only is refused for --validate (App Store Connect submission validation).
if [ "$INTERNAL_ONLY" -eq 1 ] && [ "$MODE" = "validate" ]; then
  echo
  echo "PREFLIGHT: FAIL — --internal-only is refused for --validate (Call 148)." >&2
  note "App Store review builds must have BL_DAILY_GAME_ENABLED = NO without --internal-only."
  exit 2
fi

GAME_SWITCH_INFO=$(/usr/bin/python3 -c '
import re, sys
path = sys.argv[1]
try:
    text = open(path, encoding="utf-8", errors="replace").read()
except OSError:
    print("UNREADABLE")
    sys.exit(0)
vals = [m.group(1).strip().strip("\"") for m in re.finditer(r"BL_DAILY_GAME_ENABLED\s*=\s*([^;\n]+);", text)]
if not vals:
    print("MISSING")
elif all(v.upper() == "NO" for v in vals):
    print("NO")
else:
    uniq = ",".join(dict.fromkeys(vals))
    print(uniq)
' "$PBXPROJ" 2>/dev/null)
GAME_SWITCH_INFO=${GAME_SWITCH_INFO:-UNREADABLE}
note "game sw : BL_DAILY_GAME_ENABLED=$GAME_SWITCH_INFO (internal_only=$INTERNAL_ONLY, owner_line_game_release=${OWNER_LINE_GAME_RELEASE:-none})"

PBX_GAME_OFF=0
if [ "$GAME_SWITCH_INFO" = "NO" ]; then
  PBX_GAME_OFF=1
elif [ "$INTERNAL_ONLY" -ne 1 ] && [ "$OWNER_LINE_GAME_RELEASE" != "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ]; then
  echo
  echo "PREFLIGHT: FAIL — Call 148 blocks non-internal builds when BL_DAILY_GAME_ENABLED is not NO (saw '$GAME_SWITCH_INFO')." >&2
  note "Set BL_DAILY_GAME_ENABLED = NO in every configuration, pass --internal-only for internal TestFlight only, or pass --owner-line-game-release $OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION on the owner's own line."
  exit 2
fi

if [ "$fail" -ne 0 ]; then
  echo
  echo "PREFLIGHT: FAIL — nothing was built."
  exit 2
fi

case "$MODE" in
  validate|upload)
    if [ -z "$BUILD_NUMBER" ]; then
      echo
      echo "PREFLIGHT: FAIL — --$MODE needs an explicit --build N."
      note "App Store Connect refuses a build number it has already accepted, and"
      note "it refuses it AFTER the upload. Name the number rather than inherit a"
      note "guess from the project file (currently $PROJECT_BUILD)."
      exit 2
    fi
    if [ "$CREDS_OK" != "1" ]; then
      echo
      echo "PREFLIGHT: FAIL — --$MODE needs ASC_KEY_ID, ASC_ISSUER_ID and ASC_KEY_PATH."
      note "Mint the key at App Store Connect → Users and Access → Integrations →"
      note "App Store Connect API, role App Manager, and export the three values."
      note "Run --export meanwhile: the .ipa is produced without any credential."
      exit 2
    fi
    ;;
esac

echo
echo "PREFLIGHT: PASS"

run_macos_half() {
  local mac_ver="$EFFECTIVE_MARKETING_VERSION"
  if [ -n "${i_ver:-}" ] && [ "${i_ver:-}" != "?" ]; then
    mac_ver="$i_ver"
  elif [ -n "${a_ver:-}" ] && [ "${a_ver:-}" != "?" ]; then
    mac_ver="$a_ver"
  fi
  if [ ! -f "$MAC_UPLOAD_SCRIPT" ]; then
    echo
    if [ "$MACOS_ONLY" = "1" ]; then
      echo "FAIL: macOS half failed — companion script not found at $MAC_UPLOAD_SCRIPT." >&2
    else
      echo "FAIL: macOS half failed — companion script not found at $MAC_UPLOAD_SCRIPT (iOS --$MODE already succeeded and stands)." >&2
    fi
    return 1
  fi
  local mac_args=(
    "--$MODE"
    --repo "$REPO_ROOT"
    --build "$EFFECTIVE_BUILD"
  )
  if [ -n "$mac_ver" ] && [ "$mac_ver" != "?" ]; then
    mac_args+=(--marketing-version "$mac_ver")
  fi
  if [ "$ALLOW_STALE_TREE" = "1" ]; then
    mac_args+=(--allow-stale-tree)
  fi
  if [ "$REUSE_ARCHIVE" = "1" ]; then
    mac_args+=(--reuse-archive)
  fi
  step "running macOS companion (--$MODE, ${TREE_SHA:-non-git}, ${mac_ver:-?} ($EFFECTIVE_BUILD))"
  if [ -n "${SPM_STORE:-}" ]; then
    BAINLUCK_SPM_STORE="$SPM_STORE" bash "$MAC_UPLOAD_SCRIPT" "${mac_args[@]}"
  else
    bash "$MAC_UPLOAD_SCRIPT" "${mac_args[@]}"
  fi
  local mac_rc=$?
  if [ "$mac_rc" -ne 0 ]; then
    echo
    if [ "$MACOS_ONLY" = "1" ]; then
      echo "FAIL: macOS half failed during --$MODE (exit $mac_rc)." >&2
    elif [ "$MODE" = "upload" ]; then
      echo "FAIL: macOS half failed (exit $mac_rc); iOS upload for build $EFFECTIVE_BUILD already succeeded and stands." >&2
    else
      echo "FAIL: macOS half failed during --$MODE (exit $mac_rc); iOS half already succeeded." >&2
    fi
    return "$mac_rc"
  fi
  return 0
}

if [ "$MODE" = "dry-run" ]; then
  echo
  echo "would run, in order (repo=$REPO_ROOT commit=${TREE_SHA:-non-git} version=$EFFECTIVE_MARKETING_VERSION build=$EFFECTIVE_BUILD):"
  if [ "$MACOS_ONLY" != "1" ]; then
    if [ -n "$SPM_STORE" ] && [ -d "$SPM_STORE" ]; then
      echo "  mkdir -p '$ARCHIVE_DERIVED_DATA' && ln -sfn '$SPM_STORE' '$ARCHIVE_DERIVED_DATA/SourcePackages'"
    fi
    echo "  # 1. iOS ($EFFECTIVE_MARKETING_VERSION ($EFFECTIVE_BUILD) @ ${TREE_SHA:-non-git})"
    echo "  xcodebuild -project '$PROJECT' -scheme '$SCHEME' \\"
    echo "    -destination 'generic/platform=iOS' -archivePath '$ARCHIVE' \\"
    echo "    -disableAutomaticPackageResolution ${SPM_FLAGS[*]+${SPM_FLAGS[*]}} \\"
    echo "    CURRENT_PROJECT_VERSION=$EFFECTIVE_BUILD \\"
    if [ -n "$EFFECTIVE_MARKETING_VERSION" ] && [ "$EFFECTIVE_MARKETING_VERSION" != "?" ]; then
      echo "    MARKETING_VERSION=$EFFECTIVE_MARKETING_VERSION \\"
    fi
    echo "    OTHER_SWIFT_FLAGS='\$(inherited) -Xfrontend -disable-sandbox' archive"
    echo "  xcodebuild -exportArchive -archivePath '$ARCHIVE' \\"
    echo "    -exportOptionsPlist '$EXPORT_OPTIONS' -exportPath '$EXPORT_DIR'"
    echo "  xcrun altool --upload-app -f '$EXPORT_DIR/<app>.ipa' -t ios \\"
    echo "    --apiKey \"\$ASC_KEY_ID\" --apiIssuer \"\$ASC_ISSUER_ID\" --output-format json"
    echo "  # 2. macOS ($EFFECTIVE_MARKETING_VERSION ($EFFECTIVE_BUILD) @ ${TREE_SHA:-non-git})"
  else
    echo "  # macOS only ($EFFECTIVE_MARKETING_VERSION ($EFFECTIVE_BUILD) @ ${TREE_SHA:-non-git})"
  fi
  echo "  bash '$MAC_UPLOAD_SCRIPT' --upload --repo '$REPO_ROOT' --build '$EFFECTIVE_BUILD'${EFFECTIVE_MARKETING_VERSION:+ --marketing-version '$EFFECTIVE_MARKETING_VERSION'}"
  echo "    -> xcodebuild -project '$PROJECT' -scheme '$SCHEME' -destination 'generic/platform=macOS' -archivePath '$MAC_ARCHIVE' CURRENT_PROJECT_VERSION=$EFFECTIVE_BUILD MARKETING_VERSION=$EFFECTIVE_MARKETING_VERSION archive"
  echo "    -> xcodebuild -exportArchive -archivePath '$MAC_ARCHIVE' -exportOptionsPlist '$MAC_EXPORT_OPTIONS' -exportPath '$MAC_EXPORT_DIR'"
  echo "    -> xcrun altool --upload-app -f '$MAC_EXPORT_DIR/Bain Luck.pkg' -t osx --apiKey \"\$ASC_KEY_ID\" --apiIssuer \"\$ASC_ISSUER_ID\" --output-format json"
  echo
  echo "DRY RUN: PASS  (no build ran)"
  exit 0
fi

if [ "$MACOS_ONLY" = "1" ]; then
  run_macos_half || exit $?
  exit 0
fi

# Verifies an embedded App Clip bundle in either the archive or exported .ipa:
# exists under AppClips/*.app, matches CLIP_BUNDLE_ID / host version / build,
# and stays below Apple's 15 MB uncompressed physical-invocation ceiling.
verify_embedded_clip() {
  local parent_dir="$1" expected_ver="$2" tag="$3"
  local clip_app c_bid c_ver c_build c_bytes c_mb
  clip_app=$(find "$parent_dir" -maxdepth 3 -path '*/AppClips/*.app' -type d 2>/dev/null | head -1)
  if [ -z "$clip_app" ] || [ ! -f "$clip_app/Info.plist" ]; then
    fail=1
    echo "FAIL: $tag contains no AppClips/*.app ($CLIP_BUNDLE_ID)."
    return 1
  fi
  c_bid=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$clip_app/Info.plist" 2>/dev/null || echo "?")
  c_ver=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$clip_app/Info.plist" 2>/dev/null || echo "?")
  c_build=$(/usr/libexec/PlistBuddy -c "Print :CFBundleVersion" "$clip_app/Info.plist" 2>/dev/null || echo "?")
  c_bytes=$(/usr/bin/python3 -c 'import os,sys
total=0
for root, dirs, files in os.walk(sys.argv[1]):
    for n in files + dirs:
        p=os.path.join(root, n)
        if os.path.islink(p): total += os.lstat(p).st_size
        elif os.path.isfile(p): total += os.path.getsize(p)
print(total)' "$clip_app" 2>/dev/null || echo 0)
  c_mb=$(/usr/bin/python3 -c 'import sys; print(f"{int(sys.argv[1])/1048576:.2f}")' "$c_bytes" 2>/dev/null || echo "?")
  note "$tag clip: $(basename "$clip_app")  $c_bid  $c_ver ($c_build)  $c_bytes B (${c_mb} MB uncompressed)"
  if [ "$c_bid" != "$CLIP_BUNDLE_ID" ]; then
    fail=1
    echo "FAIL: $tag App Clip bundle id is '$c_bid', expected '$CLIP_BUNDLE_ID'."
  fi
  if [ "$c_ver" != "$expected_ver" ] || [ "$c_build" != "$EFFECTIVE_BUILD" ]; then
    fail=1
    echo "FAIL: $tag App Clip version $c_ver ($c_build) disagrees with host $expected_ver ($EFFECTIVE_BUILD)."
  fi
  if [ "$c_bytes" -ge "$CLIP_MAX_UNCOMPRESSED_BYTES" ] 2>/dev/null; then
    fail=1
    echo "FAIL: $tag App Clip is $c_bytes B uncompressed (>= $CLIP_MAX_UNCOMPRESSED_BYTES B 15 MB limit)."
  fi
}

# ─── ARCHIVE ──────────────────────────────────────────────────────────────────
APP=""
if [ "$REUSE_ARCHIVE" = "1" ]; then
  step "reusing archive at $ARCHIVE"
else
  step "archiving (Release, generic/platform=iOS, build $EFFECTIVE_BUILD); log: $ARCHIVE_LOG"
  rm -rf "$ARCHIVE"
  # OTHER_SWIFT_FLAGS is NOT optional (gotcha #50): the widget's #Preview macro
  # cannot expand inside the compiler sandbox headlessly.
  # CURRENT_PROJECT_VERSION on the command line reaches EVERY target, which is
  # what we want — App Store Connect rejects a widget whose CFBundleVersion does
  # not match its host app's.
  # AND `-disableAutomaticPackageResolution` IS NOT ENOUGH ON ITS OWN (#117).
  # It stops xcodebuild UPDATING the package graph; it does not conjure one. A
  # `--repo` tree that has never been built — which is exactly what an archive
  # candidate is, a snapshot worktree checked out to be archived — has no
  # resolved checkout at all, so the archive resolves from scratch and dies
  # fetching the two Firebase BINARY targets from dl.google.com, which this
  # sandbox cannot reach. Measured 2026-09-18 archiving `22bf6e21d` for build 15:
  #
  #     xcodebuild archive exit: 74
  #     Could not resolve package dependencies: … downloadError("The request timed out.")
  #
  # and then, correctly, `FAIL: no archive at …` — this script grades artifacts,
  # so it did not call a network timeout a build failure. It just could not run.
  # Same store, same variable, same reason as `scripts/ios_native_gate.sh` and
  # (since native/233c) `tools/native-gates.sh`; absent store ⇒ flag omitted, so
  # a machine with egress is unaffected.
  if [ -n "$SPM_STORE" ] && [ -d "$SPM_STORE" ]; then
    mkdir -p "$ARCHIVE_DERIVED_DATA"
    if [ ! -d "$ARCHIVE_DERIVED_DATA/SourcePackages" ] || [ -L "$ARCHIVE_DERIVED_DATA/SourcePackages" ]; then
      ln -sfn "$SPM_STORE" "$ARCHIVE_DERIVED_DATA/SourcePackages"
    fi
  fi
  ARCHIVE_MARKETING_ARGS=()
  if [ -n "$EFFECTIVE_MARKETING_VERSION" ] && [ "$EFFECTIVE_MARKETING_VERSION" != "?" ]; then
    ARCHIVE_MARKETING_ARGS+=(MARKETING_VERSION="$EFFECTIVE_MARKETING_VERSION")
  fi
  xcodebuild \
    -project "$PROJECT" \
    -scheme "$SCHEME" \
    -destination 'generic/platform=iOS' \
    -archivePath "$ARCHIVE" \
    -disableAutomaticPackageResolution \
    ${SPM_FLAGS[@]+"${SPM_FLAGS[@]}"} \
    CURRENT_PROJECT_VERSION="$EFFECTIVE_BUILD" \
    ${ARCHIVE_MARKETING_ARGS[@]+"${ARCHIVE_MARKETING_ARGS[@]}"} \
    OTHER_SWIFT_FLAGS='$(inherited) -Xfrontend -disable-sandbox' \
    archive > "$ARCHIVE_LOG" 2>&1
  echo "  xcodebuild archive exit: $?  (a fact, not the verdict)"
fi

DUMPS=$(/usr/bin/grep -c "Stack dump" "$ARCHIVE_LOG" 2>/dev/null)
DUMPS=${DUMPS:-0}
if [ "$DUMPS" -gt 0 ] 2>/dev/null; then
  fail=1
  echo "FAIL: $DUMPS swift-frontend crash(es) — the optimizer died at -O."
  /usr/bin/grep -n "While running pass\| for 'deinit'" "$ARCHIVE_LOG" | head -6 | sed 's/^/    /'
fi

if [ ! -d "$ARCHIVE" ]; then
  fail=1
  echo "FAIL: no archive at $ARCHIVE"
else
  APP=$(find "$ARCHIVE/Products/Applications" -maxdepth 1 -name '*.app' 2>/dev/null | head -1)
  if [ -z "$APP" ]; then
    fail=1
    echo "FAIL: archive exists but contains no .app"
  else
    a_ver=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$APP/Info.plist" 2>/dev/null || echo "?")
    a_build=$(/usr/libexec/PlistBuddy -c "Print :CFBundleVersion" "$APP/Info.plist" 2>/dev/null || echo "?")
    note "archived: $(basename "$APP")  $a_ver ($a_build)"
    if [ -n "$MARKETING_VERSION_OVERRIDE" ] && [ "$a_ver" != "$EFFECTIVE_MARKETING_VERSION" ]; then
      fail=1
      echo "FAIL: archive carries version $a_ver, not the $EFFECTIVE_MARKETING_VERSION asked for."
    fi
    if [ "$a_build" != "$EFFECTIVE_BUILD" ]; then
      fail=1
      echo "FAIL: archive carries build $a_build, not the $EFFECTIVE_BUILD asked for."
    fi
    if [ "$HAS_APP_CLIP" = "1" ]; then
      verify_embedded_clip "$APP" "$a_ver" "archive"
    fi
  fi
fi

if [ "$fail" -ne 0 ]; then
  echo; echo "ARCHIVE: FAIL  (log: $ARCHIVE_LOG)"
  if /usr/bin/grep -q "error: " "$ARCHIVE_LOG" 2>/dev/null; then
    /usr/bin/grep "error: " "$ARCHIVE_LOG" | sort -u | head -8 | sed 's/^/    /'
  fi
  exit 1
fi
echo "ARCHIVE: PASS"
if [ "$MODE" = "archive" ]; then
  run_macos_half || exit $?
  exit 0
fi

# ─── EXPORT ───────────────────────────────────────────────────────────────────
step "exporting App Store .ipa; log: $EXPORT_LOG"
rm -rf "$EXPORT_DIR"
xcodebuild \
  -exportArchive \
  -archivePath "$ARCHIVE" \
  -exportOptionsPlist "$EXPORT_OPTIONS" \
  -exportPath "$EXPORT_DIR" > "$EXPORT_LOG" 2>&1
echo "  xcodebuild -exportArchive exit: $?  (a fact, not the verdict)"

IPA=$(find "$EXPORT_DIR" -maxdepth 1 -name '*.ipa' 2>/dev/null | head -1)
if [ -z "$IPA" ]; then
  fail=1
  echo "FAIL: no .ipa in $EXPORT_DIR"
  /usr/bin/grep -i "error\|Provisioning\|no profile" "$EXPORT_LOG" | sort -u | head -8 | sed 's/^/    /'
else
  # Size and payload, because an .ipa can exist and be a shell: a zip with no
  # Payload/*.app is what a partially-signed export leaves behind.
  bytes=$(/usr/bin/stat -f %z "$IPA" 2>/dev/null || echo 0)
  if [ "$bytes" -lt 1000000 ] 2>/dev/null; then
    fail=1
    echo "FAIL: $IPA is only $bytes bytes — that is not an app."
  fi
  # NOT `unzip -l … | grep -q` (gotcha #54, "never pipe a gate", in its nastiest
  # form): `grep -q` exits at the FIRST match, unzip takes SIGPIPE, and under
  # `set -o pipefail` the pipeline reports failure — so the check fails on
  # exactly the archives that pass it. Measured here on the first real export:
  # a correct 12 MB .ipa with 189 matching entries was reported as containing no
  # Payload. Read the listing once, then match the string.
  ipa_listing=$(/usr/bin/unzip -l "$IPA" 2>/dev/null)
  case "$ipa_listing" in
    *"Payload/"*".app/"*) ;;
    *) fail=1; echo "FAIL: $IPA contains no Payload/*.app" ;;
  esac
  # The number that will actually reach App Store Connect, read back out of the
  # exported artifact rather than assumed from what we passed in.
  tmp_ipa_dir=$(mktemp -d)
  /usr/bin/unzip -qq -o "$IPA" 'Payload/*/Info.plist' -d "$tmp_ipa_dir" 2>/dev/null
  ipa_plist=$(find "$tmp_ipa_dir/Payload" -maxdepth 2 -name Info.plist 2>/dev/null | head -1)
  if [ -z "$ipa_plist" ] && [ "$OWNER_LINE_GAME_RELEASE" = "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ]; then
    fail=1
    echo "FAIL: exported .ipa contains no Payload/*/Info.plist to verify CFBundleShortVersionString == $OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION."
  fi
  if [ -n "$ipa_plist" ]; then
    i_ver=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$ipa_plist" 2>/dev/null || echo "?")
    i_build=$(/usr/libexec/PlistBuddy -c "Print :CFBundleVersion" "$ipa_plist" 2>/dev/null || echo "?")
    note "ipa     : $(basename "$IPA")  $i_ver ($i_build)  $((bytes / 1024 / 1024)) MB"
    if [ "$OWNER_LINE_GAME_RELEASE" = "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ] && [ "$i_ver" != "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ]; then
      fail=1
      echo "FAIL: exported .ipa has CFBundleShortVersionString=$i_ver, expected '$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION' for --owner-line-game-release."
    fi
    if [ -n "$MARKETING_VERSION_OVERRIDE" ] && [ "$i_ver" != "$EFFECTIVE_MARKETING_VERSION" ]; then
      fail=1
      echo "FAIL: exported .ipa has CFBundleShortVersionString=$i_ver, expected '$EFFECTIVE_MARKETING_VERSION' for --marketing-version."
    fi
    if [ "$i_build" != "$EFFECTIVE_BUILD" ]; then
      fail=1
      echo "FAIL: the .ipa carries build $i_build, not $EFFECTIVE_BUILD — export renumbered it."
    fi
    i_game=$(/usr/libexec/PlistBuddy -c "Print :BLDailyGameEnabled" "$ipa_plist" 2>/dev/null || echo "missing")
    note "game pl : BLDailyGameEnabled=$i_game"
    IPA_GAME_OFF=0
    case "$(printf '%s' "$i_game" | tr '[:upper:]' '[:lower:]')" in
      false|no|0) IPA_GAME_OFF=1 ;;
      *)
        IPA_GAME_OFF=0
        if [ "$INTERNAL_ONLY" -ne 1 ] && [ "$OWNER_LINE_GAME_RELEASE" != "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ]; then
          fail=1
          echo "FAIL: exported .ipa has BLDailyGameEnabled=$i_game (expected false/NO) without --internal-only or --owner-line-game-release $OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION (Call 148)."
        fi
        if [ "$MODE" = "validate" ] && [ "$OWNER_LINE_GAME_RELEASE" != "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ]; then
          fail=1
          echo "FAIL: Call 148 forbids validating a build whose .ipa has BLDailyGameEnabled=$i_game."
        fi
        ;;
    esac
    if [ "$HAS_APP_CLIP" = "1" ]; then
      /usr/bin/unzip -qq -o "$IPA" 'Payload/*/AppClips/*' -d "$tmp_ipa_dir" 2>/dev/null || true
      verify_embedded_clip "$tmp_ipa_dir/Payload" "$i_ver" "ipa"
    fi
  fi
  rm -rf "$tmp_ipa_dir"
fi

if [ "$fail" -ne 0 ]; then
  echo; echo "EXPORT: FAIL  (log: $EXPORT_LOG)"
  exit 1
fi
echo "EXPORT: PASS"
echo "  $IPA"

if [ "$MODE" = "export" ]; then
  run_macos_half || exit $?
  echo
  echo "Stopped before delivery, as asked. To send these exact files:"
  echo "  tools/native-upload.sh --upload --reuse-archive --build $EFFECTIVE_BUILD"
  exit 0
fi

# ─── DELIVER ──────────────────────────────────────────────────────────────────
# altool looks for the .p8 in a fixed set of directories and takes only the key
# ID on the command line, so the file is staged (0600) rather than passed. It is
# copied to a directory altool searches; it is never copied into the repo.
KEY_HOME="$HOME/.appstoreconnect/private_keys"
mkdir -p "$KEY_HOME"
chmod 700 "$KEY_HOME"
STAGED_KEY="$KEY_HOME/AuthKey_${ASC_KEY_ID}.p8"
if [ ! -f "$STAGED_KEY" ]; then
  cp "$ASC_KEY_PATH" "$STAGED_KEY"
  chmod 600 "$STAGED_KEY"
fi

if [ "$MODE" = "validate" ]; then
  step "validating with App Store Connect; log: $DELIVER_LOG"
  ALTOOL_VERB="--validate-app"
  ITMS_MODE="verify"
else
  step "uploading to App Store Connect (TestFlight); log: $DELIVER_LOG"
  ALTOOL_VERB="--upload-app"
  ITMS_MODE="upload"
fi

record_call148_build() {
  local game_enabled_py="True"
  if [ "${IPA_GAME_OFF:-$PBX_GAME_OFF}" -eq 1 ] && [ "$PBX_GAME_OFF" -eq 1 ]; then
    game_enabled_py="False"
  fi
  local internal_only_py="False"
  if [ "$INTERNAL_ONLY" -eq 1 ]; then
    internal_only_py="True"
  fi
  /usr/bin/python3 -c '
import datetime, json, os, sys, tempfile
rec_path, build_num, sha, game_flag, internal_flag, owner_rel = sys.argv[1:7]
parent = os.path.dirname(os.path.abspath(rec_path))
os.makedirs(parent, exist_ok=True)
data = {"builds": {}}
if os.path.exists(rec_path):
    try:
        loaded = json.load(open(rec_path, encoding="utf-8"))
        if isinstance(loaded, dict) and isinstance(loaded.get("builds"), dict):
            data = loaded
    except Exception:
        data = {"builds": {}}
now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
entry = {
    "daily_game_enabled": (game_flag == "True"),
    "internal_only": (internal_flag == "True"),
    "sha": sha,
    "recorded_at": now_iso,
}
if owner_rel:
    entry["owner_line_game_release"] = owner_rel
    entry["owner_line_game_release_at"] = now_iso
data["builds"][str(build_num)] = entry
fd, tmp = tempfile.mkstemp(dir=parent, prefix=".call148.", suffix=".tmp")
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, rec_path)
except Exception:
    if os.path.exists(tmp):
        os.unlink(tmp)
    raise
' "$CALL148_RECORD_PATH" "$EFFECTIVE_BUILD" "${TREE_SHA:-unknown}" "$game_enabled_py" "$internal_only_py" "$OWNER_LINE_GAME_RELEASE"
}

# ─── WHICH DELIVERY TOOL, AND WHY IT IS NOT ALWAYS altool ────────────────────
#
# `altool` delivers through a Transporter child process that does NOT inherit
# this shell's proxy environment. On a machine whose only egress is an HTTP
# proxy — every lane VM here (`HTTPS_PROXY=http://localhost:10054`) — that child
# cannot reach Apple, and the failure it prints is:
#
#     Error: (null) 'The file "Defaults.properties" couldn't be opened.'
#
# which is a lie in the most expensive direction available. The file EXISTS
# (`~/Library/Caches/com.apple.amp.itmstransporter/Defaults.properties`, 1,120
# bytes) and is readable by this shell; the message describes the local artefact
# the network step was going to refresh, not the thing that went wrong. Measured
# 2026-09-15: fourteen consecutive sessions read that sentence and concluded the
# upload was attended-only, so every build since #8 was carried to Apple by hand.
# It is not attended-only. `curl https://www.apple.com` from the same shell
# returns 200 through the proxy, and `iTMSTransporter` — the same delivery
# engine, invoked directly — takes the proxy as a JVM argument and uploads in
# three seconds.
#
# Two things were tried first and did NOT work, recorded so nobody pays for them
# again: exporting `_JAVA_OPTIONS`/`JAVA_TOOL_OPTIONS` with the proxy properties
# (altool's child does not read them either), and running with the agent's
# command sandbox disabled (identical failure — the sandbox was never the cause).
#
# So: proxy present ⇒ iTMSTransporter with explicit proxy args. No proxy ⇒
# altool, unchanged, which is the path on Alex's own Mac.
PROXY_URL="${HTTPS_PROXY:-${https_proxy:-${HTTP_PROXY:-${http_proxy:-}}}}"
PROXY_HOST=""
PROXY_PORT=""
if [ -n "$PROXY_URL" ]; then
  PROXY_HOSTPORT="${PROXY_URL#*://}"
  PROXY_HOSTPORT="${PROXY_HOSTPORT%/}"
  PROXY_HOST="${PROXY_HOSTPORT%%:*}"
  PROXY_PORT="${PROXY_HOSTPORT##*:}"
  case "$PROXY_PORT" in
    ''|*[!0-9]*) PROXY_HOST=""; PROXY_PORT="" ;;  # not host:port — treat as no proxy
  esac
fi

ITMS="$(xcode-select -p)/usr/bin/iTMSTransporter"

# `-m verify` takes `-f <package directory>` — an `.itmsp`, which nothing here
# builds — while `-m upload` takes `-assetFile <ipa>`. So the proxy route covers
# delivery and NOT validation, and says so rather than composing a command that
# fails on a missing `-f` and reads like a broken script.
if [ -n "$PROXY_HOST" ] && [ -x "$ITMS" ] && [ "$MODE" = "validate" ]; then
  echo "FAIL: --validate is not available on a proxied machine."
  echo "  iTMSTransporter's verify mode wants an .itmsp package (-f), not the .ipa,"
  echo "  and altool cannot reach Apple through this shell's proxy at all."
  echo "  Use --upload: App Store Connect validates on ingest and reports the result"
  echo "  as the build's processingState (INVALID rather than VALID)."
  exit 1
fi

if [ "$MODE" = "upload" ] && [ "$OWNER_LINE_GAME_RELEASE" = "$OWNER_LINE_GAME_RELEASE_ALLOWED_VERSION" ]; then
  echo "This upload carries the daily game. It runs only on the owner's own line."
fi

if [ -n "$PROXY_HOST" ] && [ -x "$ITMS" ]; then
  echo "  route   : iTMSTransporter via proxy $PROXY_HOST:$PROXY_PORT (altool's child cannot see it)"
  "$ITMS" -m "$ITMS_MODE" \
    -assetFile "$IPA" \
    -apiKey "$ASC_KEY_ID" \
    -apiIssuer "$ASC_ISSUER_ID" \
    -Dhttp.proxyHost="$PROXY_HOST" -Dhttp.proxyPort="$PROXY_PORT" \
    -Dhttps.proxyHost="$PROXY_HOST" -Dhttps.proxyPort="$PROXY_PORT" \
    > "$DELIVER_LOG" 2>&1
  echo "  iTMSTransporter exit: $?  (a fact, not the verdict)"

  # Graded as a DOCUMENT, like altool's below: this tool logs `ERROR` lines and
  # keeps going, and its summary sentence is the only thing that means delivered.
  if [ ! -s "$DELIVER_LOG" ]; then
    echo "FAIL: iTMSTransporter wrote nothing at all."
    exit 1
  fi
  if /usr/bin/grep -qE "(uploaded|verified) successfully" "$DELIVER_LOG"; then
    echo
    if [ "$MODE" = "validate" ]; then
      echo "VALIDATE: PASS — build $EFFECTIVE_BUILD would be accepted."
    else
      record_call148_build
      echo "UPLOAD: PASS — build $EFFECTIVE_BUILD delivered."
      note "Processing takes ~10 minutes before it appears in TestFlight."
      note "Confirm it landed rather than assuming: the ASC builds endpoint"
      note "should list it with processingState VALID."
    fi
    note "log: $DELIVER_LOG"
    run_macos_half || exit $?
    exit 0
  fi
  echo "FAIL: iTMSTransporter did not report a successful $ITMS_MODE — read $DELIVER_LOG."
  /usr/bin/grep -E "ERROR|error:" "$DELIVER_LOG" | tail -5
  exit 1
fi

if [ -n "$PROXY_HOST" ]; then
  echo "  route   : altool — a proxy is set but $ITMS is not executable, so the"
  echo "            'Defaults.properties' failure is expected. Read the comment above."
fi

xcrun altool "$ALTOOL_VERB" \
  -f "$IPA" \
  -t ios \
  --apiKey "$ASC_KEY_ID" \
  --apiIssuer "$ASC_ISSUER_ID" \
  --output-format json > "$DELIVER_LOG" 2>&1
echo "  altool exit: $?  (a fact, not the verdict)"

# altool has exited 0 on a delivery whose JSON carries product-errors, which is
# the same shape of lie as the archive that exits 0 with no archive. Grade the
# document: an error array with anything in it is a failure whatever the code,
# and a document with neither an error array nor a success message is a failure
# too — "it returned" is not "it worked" (gotcha #53).
if [ ! -s "$DELIVER_LOG" ]; then
  echo "FAIL: altool wrote nothing at all."
  exit 1
fi
if /usr/bin/grep -q '"product-errors"' "$DELIVER_LOG"; then
  echo "FAIL: App Store Connect rejected it."
  /usr/bin/python3 -c '
import json,sys
try:
    d = json.load(open(sys.argv[1]))
except Exception as e:
    print("    (unparseable altool output: %s)" % e); sys.exit(0)
for e in d.get("product-errors", []):
    print("    %s: %s" % (e.get("code"), e.get("message")))
' "$DELIVER_LOG"
  exit 1
fi
if ! /usr/bin/grep -qi "success\|No errors" "$DELIVER_LOG"; then
  echo "FAIL: altool reported neither an error nor a success — read $DELIVER_LOG."
  exit 1
fi

echo
if [ "$MODE" = "validate" ]; then
  echo "VALIDATE: PASS — build $EFFECTIVE_BUILD would be accepted."
else
  record_call148_build
  echo "UPLOAD: PASS — build $EFFECTIVE_BUILD delivered."
  note "Processing takes ~10 minutes before it appears in TestFlight."
fi
note "log: $DELIVER_LOG"
run_macos_half || exit $?
exit 0
