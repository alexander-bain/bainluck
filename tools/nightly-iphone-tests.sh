#!/bin/bash
# Scratch only (throwaway branch, never merged). Stands in for the nightly script on this branch: builds and
# tests the trees named below on this disposable machine and prints what happened. It only reads this
# repository, and the app's own guard keeps tests away from production.
set -uo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ]]; then
  echo 'This runs only on a disposable GitHub-hosted runner.' >&2
  exit 2
fi
export SWEEP_T0="$(date +%s)"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/build/sweep"
DERIVED="$OUT/DerivedData"
mkdir -p "$OUT"
stamp() { echo "SWEEP SETUP $1 at $(( $(date +%s) - SWEEP_T0 ))s"; }
cat > "$OUT/sweep.json" <<'SWEEP_JSON_END'
{"master": "6c9d4f526a03a018d82c84fcf3347630750acc81", "heads": {"16479": "d480665aab9d5b2cb760faba75ae786c55b25ad7", "16500": "2fa1fd433999287ba060f198a9fdab94b8ae750f", "16464": "d38d8ce433d283dfc241cb152e5dc0b504d50183", "16462": "7b224570c1ca129d1f302ae3628bb4c71f8afa72", "16497": "755465c30035a1d054f8d4ace69441dea0f8ff68"}, "script": "tools/nightly-iphone-tests.sh", "limit_minutes": 55, "not_after": 1798106040.0, "known_on_master": ["APregameForecastFinalReadsTheLadders9496Tests.testThereIsNoPregameScoreDifferentialChart", "DailyGame12619Tests.testDailyGameSwitchFollowsBuildSettingAndIsolatesLegacyQuizViews", "FirstRunChecklist364ATests.testMajorLeaguesLeadRow1AndRow2AheadOfWoffordCollegeGame", "GameCardAX5Layout466ATests.testCaptureFourSurfacesAtAX5TodayOrAfter", "GroupingMachinery12288Tests.testLiveFourGroupingsCardsPagesDiversityCountsAnd390PxRenders", "MyStuffPinnedStability14337Tests.testTeamFeedViewHoldsAboutRowStationaryWhenTeamFuturesArrivesLate14341", "ProjectedPointsParity10549Tests.testThePageAsksOnceAndGatesBothCardsAndTheAbsenceNoteOnIt", "SearchFamiliesAndSets14657Tests.testSearchRendersFamilyCardsAndDetailWithStandardMarketRows", "SubsecondHeldDelivery10090Tests.testHostedPageDrawsTheBurstsChangedLastFrameInTheHeroAndAtTheChartEnd", "WalkRoundTwoStress14341Tests.testRoundTwoStressWalkReportsTable14341", "TeamDivisionRaceWebParity9368Tests.testTheGridSlugTableMatchesWebEntryForEntry", "VoiceOverWeekScreensSweep13662Tests.testUsageStatsPromptChecklistAndPreferencesVoiceOver", "DailyGameIPadMacSidebar14822A2Tests.testMacSidebarWindowShowsPlayAndBrowseTogether", "MacMainWindow10878Tests.testEveryDeepLinkLandsOnAPlaceTheSidebarHighlights", "MacMainWindow10878Tests.testThisIOSHostIsNotTreatedAsAMac"], "steps": [{"key": "mac16479", "mac": true, "sha": "2b0100b663a5a1eeaa2bf386786cbb04df8d243b", "name": "the Mac app, current master with only #16479 at d480665aab", "need_minutes": 5, "reserve": 7, "expect": {"DailyGameIPadMacSidebar14822A2Tests": 3, "MacMainWindow10878Tests": 17, "MacReadingPlace10878Tests": 27, "WalkRoundTwoMac14341Tests": 1}, "sets": [{"name": "target", "classes": ["DailyGameIPadMacSidebar14822A2Tests", "MacMainWindow10878Tests", "MacReadingPlace10878Tests", "WalkRoundTwoMac14341Tests"], "minutes": 5, "allow": 120}]}, {"key": "mac16500", "mac": true, "sha": "bafd24fd25fea4fbaa468511b89d1444015d8756", "name": "the Mac app, current master with only #16500 at 2fa1fd4339", "need_minutes": 5, "reserve": 7, "expect": {"DailyGameIPadMacSidebar14822A2Tests": 3, "MacMainWindow10878Tests": 17, "MacReadingPlace10878Tests": 27, "WalkRoundTwoMac14341Tests": 1}, "sets": [{"name": "target", "classes": ["DailyGameIPadMacSidebar14822A2Tests", "MacMainWindow10878Tests", "MacReadingPlace10878Tests", "WalkRoundTwoMac14341Tests"], "minutes": 5, "allow": 120}]}, {"key": "mac16464", "mac": true, "sha": "7f95fe2fed1a5856d5a4377351d53fe0e9d7c59f", "name": "the Mac app, current master with only #16464 at d38d8ce433", "need_minutes": 5, "reserve": 7, "expect": {"DailyGameIPadMacSidebar14822A2Tests": 3, "MacMainWindow10878Tests": 17, "MacReadingPlace10878Tests": 27, "WalkRoundTwoMac14341Tests": 1}, "sets": [{"name": "target", "classes": ["DailyGameIPadMacSidebar14822A2Tests", "MacMainWindow10878Tests", "MacReadingPlace10878Tests", "WalkRoundTwoMac14341Tests"], "minutes": 5, "allow": 120}]}, {"key": "mac16462", "mac": true, "sha": "07a591860771a6449ba1c47dc950969a0cd4584f", "name": "the Mac app, current master with only #16462 at 7b224570c1", "need_minutes": 5, "reserve": 7, "expect": {"DailyGameIPadMacSidebar14822A2Tests": 3, "MacMainWindow10878Tests": 17, "MacReadingPlace10878Tests": 27, "WalkRoundTwoMac14341Tests": 1}, "sets": [{"name": "target", "classes": ["DailyGameIPadMacSidebar14822A2Tests", "MacMainWindow10878Tests", "MacReadingPlace10878Tests", "WalkRoundTwoMac14341Tests"], "minutes": 5, "allow": 120}]}, {"key": "mac16497", "mac": true, "sha": "87f6f6bfc5ca8486e18e9261689363bb533a0cf7", "name": "the Mac app, current master with only #16497 at 755465c300", "need_minutes": 5, "reserve": 7, "expect": {"DailyGameIPadMacSidebar14822A2Tests": 3, "MacMainWindow10878Tests": 17, "MacReadingPlace10878Tests": 27, "WalkRoundTwoMac14341Tests": 1}, "sets": [{"name": "target", "classes": ["DailyGameIPadMacSidebar14822A2Tests", "MacMainWindow10878Tests", "MacReadingPlace10878Tests", "WalkRoundTwoMac14341Tests"], "minutes": 5, "allow": 120}]}, {"key": "macmaster", "mac": true, "sha": "a5c7ddcb552a8d275e250c4c638fe27af18b1fb8", "name": "the Mac app, plain master", "need_minutes": 5, "reserve": 0, "expect": {"DailyGameIPadMacSidebar14822A2Tests": 3, "MacMainWindow10878Tests": 17, "MacReadingPlace10878Tests": 27, "WalkRoundTwoMac14341Tests": 1}, "sets": [{"name": "target", "classes": ["DailyGameIPadMacSidebar14822A2Tests", "MacMainWindow10878Tests", "MacReadingPlace10878Tests", "WalkRoundTwoMac14341Tests"], "minutes": 5, "allow": 120}], "baseline_of": ["mac16479", "mac16500", "mac16464", "mac16462", "mac16497"], "reds_in_sets": true}]}
SWEEP_JSON_END
cat > "$OUT/mac_run.py" <<'SWEEP_PY_END'
#!/usr/bin/env python3
"""Scratch only (throwaway branch, never merged). Builds one tree after the other on this disposable Mac,
runs the named test classes in it and prints what happened. A tree is current master joined with one pull
request and with nothing else, or plain master. No app file and no test is changed here; test files that
this job does not need are left out of the build."""
import glob, json, os, re, signal, subprocess, sys, threading, time

ROOT = os.environ["SWEEP_ROOT"]
OUT = os.environ["SWEEP_OUT"]
DERIVED = os.environ["SWEEP_DERIVED"]
SIM = os.environ["SIM_UDID"]
T0 = float(os.environ["SWEEP_T0"])
CFG = json.load(open(os.environ["SWEEP_CFG"]))
LIMIT = CFG["limit_minutes"] * 60
if CFG.get("not_after"):  # the clock on the wall: the nightly must find an empty lane
    LIMIT = min(LIMIT, CFG["not_after"] - T0)
SCRIPT = CFG["script"]  # the shell script that runs this: no tree may write over it
APP = "com.bainluck.Bain-Luck"
PROJECT = ROOT + "/ios/Bain Luck/Bain Luck.xcodeproj"
TESTS = "ios/Bain Luck/BainLuckTests/"
FLAGS = ["CODE_SIGNING_ALLOWED=NO", "COMPILER_INDEX_STORE_ENABLE=NO",
         "OTHER_SWIFT_FLAGS=$(inherited) -Xfrontend -disable-sandbox"]
HINT = set(CFG.get("known_on_master") or [])  # only decides what is repeated three times, never a result


def target(step):
    return "BainLuckMacTests" if step.get("mac") else step.get("scheme") or "BainLuckTests"


def how(step):
    if step.get("mac"):
        place = ["-destination", "platform=macOS,arch=arm64", "-derivedDataPath", DERIVED + "-mac"]
    else:
        place = ["-destination", "platform=iOS Simulator,id=" + SIM, "-derivedDataPath", DERIVED]
    return ["-project", PROJECT, "-scheme", target(step), "-configuration", "Debug"] + place + FLAGS


def say(*parts):
    print("SWEEP", *parts, flush=True)


def left():
    return LIMIT - (time.time() - T0)


def clock():
    return "%.1fm" % ((time.time() - T0) / 60)


def watchdog():
    """The log of a job that the runner cuts off is lost, so this stops the job first."""
    time.sleep(max(1, LIMIT + 20 - (time.time() - T0)))
    print("SWEEP WATCHDOG out of time, stopping here at", clock(), flush=True)
    os._exit(3)


def flag(kind, *parts):
    """Also as a notice on the job: those stay readable when the log itself is lost."""
    flag.used[kind] = flag.used.get(kind, 0) + 1
    if flag.used[kind] <= 10:
        print("::%s title=SWEEP::%s" % (kind, " ".join(str(x) for x in parts)[:900]), flush=True)


flag.used = {}


def run(cmd, log, limit, env=None):
    """Exit code, or 'TIMEOUT' after `limit` seconds."""
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
                             env=dict(os.environ, **(env or {})))
        try:
            return p.wait(timeout=max(30, limit))
        except subprocess.TimeoutExpired:
            for s in (signal.SIGINT, signal.SIGKILL):
                try:
                    os.killpg(p.pid, s)
                    p.wait(timeout=20)
                    break
                except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
                    continue
            return "TIMEOUT"


def git(*a, binary=False):
    r = subprocess.run(["git", "-C", ROOT] + list(a), capture_output=True)
    if r.returncode:
        raise RuntimeError("git %s: %s" % (a[0], r.stderr.decode("utf8", "replace")[-300:]))
    return r.stdout if binary else r.stdout.decode("utf8", "replace")


HEAD = git("rev-parse", "HEAD").strip()
current = HEAD
holes = set()  # test files that did not compile in the tree before


def fetch(sha):
    for n in range(4):
        try:
            git("fetch", "-q", "--depth", "1", "origin", sha)
            return
        except RuntimeError as e:
            say("fetch retry", n, e)
            time.sleep(5 * (n + 1))
    raise RuntimeError("could not fetch " + sha)


def write(path, data):
    full = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(data)


def sync(sha, name):
    """Make the checkout the tree of `sha`, touching only files that differ. A Swift file that is not in that
    tree becomes an empty file once something was built, so the compiler keeps what it knows."""
    global current
    fetch(sha)
    raw = git("diff", "--name-status", "--no-renames", "-z", current, sha, "--", ".", ":(exclude)" + SCRIPT, binary=True)
    parts = [x for x in raw.decode("utf8").split("\0") if x]
    n = 0
    for status, path in zip(parts[::2], parts[1::2]):
        full = os.path.join(ROOT, path)
        if status == "D":
            if path.endswith(".swift") and build.count:
                write(path, b"// not in this tree\n")
            elif os.path.exists(full):
                os.remove(full)
        else:
            write(path, git("cat-file", "blob", sha + ":" + path, binary=True))
        n += 1
    for path in sorted(holes):
        try:
            write(path, git("cat-file", "blob", sha + ":" + path, binary=True))
            n += 1
        except RuntimeError:
            continue
    holes.clear()
    current = sha
    say("tree is now", name, sha[:10], "files rewritten", n, clock())


ERR = re.compile(r"^(/.+?\.swift):(\d+):(\d+): error: (.*)$")


def errors(log):
    seen, out, other = set(), [], []
    for line in open(log, errors="replace"):
        line = line.rstrip()
        m = ERR.match(line)
        if m:
            path = m[1][len(ROOT) + 1:] if m[1].startswith(ROOT) else m[1]
            key = (path, m[2], m[3], m[4])
            if key not in seen:
                seen.add(key)
                out.append(key)
        elif re.match(r"^(error: |ld: |.*: error: )", line) and "logger.error" not in line and line not in other:
            other.append(line)
    return out, other


def build(label, step):
    build.count += 1
    log = os.path.join(OUT, "build-%d-%s.log" % (build.count, label))
    t = time.time()
    rc = run(["xcodebuild", "build-for-testing", "-IDEBuildingContinueBuildingAfterErrors=YES"] + how(step), log, left() - 60)
    errs, other = errors(log)
    compiled = sum(1 for l in open(log, errors="replace") if l.startswith("SwiftCompile normal"))
    took = "took %.1fm" % ((time.time() - t) / 60)
    say("BUILD", label, "exit", rc, took, "swift files compiled", compiled, "at", clock())
    flag("notice" if rc == 0 else "error", "BUILD", label, "exit", rc, took, "errors %d" % len(errs),
         "; ".join("%s:%s %s" % (os.path.basename(e[0]), e[1], e[3][:160]) for e in errs[:5]))
    if rc != 0:
        for path, line, col, msg in errs[:80]:
            say("ERR", label, "%s:%s:%s: %s" % (path, line, col, msg[:260]))
        for o in other[:20]:
            say("ERR", label, o[:300])
        if not errs and not other:
            for l in open(log, errors="replace").read().splitlines()[-25:]:
                say("TAIL", label, l[:300])
    return rc, errs


build.count = 0


def build_step(step):
    """A test file that does not compile in this tree is named, left out, and the rest is still built."""
    rc = None
    for _ in range(4):
        rc, errs = build(step["key"], step)
        bad = sorted({e[0] for e in errs})
        if rc == 0 or rc == "TIMEOUT" or not bad or left() < 420 or any(not f.startswith(TESTS) for f in bad):
            return rc
        for f in bad:
            write(f, b"// left out: it does not compile in this tree\n")
            holes.add(f)
            say("LEFT OUT a test file that does not compile in", step["key"], os.path.basename(f))
    return rc


def resolve(step):
    t = time.time()
    rc = run(["xcodebuild", "-resolvePackageDependencies"] + how(step)[:4] + ["-derivedDataPath", DERIVED + ("-mac" if step.get("mac") else "")],
             os.path.join(OUT, "resolve.log"), 1200)
    say("PACKAGES exit", rc, "took %.1fm" % ((time.time() - t) / 60), "at", clock())


def hogs(when):
    """Names what uses the machine, so a slow job explains itself."""
    try:
        rows = []
        for l in subprocess.run(["ps", "-A", "-c", "-r", "-o", "%cpu=", "-o", "comm="], capture_output=True, text=True).stdout.split("\n"):
            f = l.split(None, 1)
            if len(f) == 2:
                rows.append("%s%% %s" % (f[0], f[1]))
        say("BUSY", when, "|", "; ".join(rows[:7]), "| load %.1f" % os.getloadavg()[0], "| at", clock())
    except Exception as e:  # never let the helper stop the job
        say("BUSY", when, repr(e)[:100])


def boot_early():
    """Starts the simulator at once, beside the packages and the build, so its first work is done when the tests start."""
    t = time.time()
    a = run(["xcrun", "simctl", "boot", SIM], os.path.join(OUT, "boot.log"), 600)
    b = run(["xcrun", "simctl", "bootstatus", SIM, "-b"], os.path.join(OUT, "bootstatus.log"), 900)
    say("SIMULATOR start exit", a, "status exit", b, "took %.1fm" % ((time.time() - t) / 60), "at", clock())


def wait_boot():
    if not wait_boot.done and boot_early.thread:
        boot_early.thread.join(900)
        hogs("before the first test")
    wait_boot.done = True


boot_early.thread = None
wait_boot.done = False

NAME = r"'-?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]?'"
# Not tied to the start of a line: when the app prints without a line end, the result stands behind its words.
CASE = re.compile(r"Test [Cc]ase " + NAME + r" (passed|failed|skipped)(?: on '[^']*')? \(([0-9.]+) seconds\)")
BEGUN = re.compile(r"Test [Cc]ase " + NAME + r" started")
FAIL = re.compile(r"(/[^:]+?):(\d+): error: -?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]? : (.*)$")
SKIP = re.compile(r"(/[^:]+?):(\d+): (?:error: )?-?\[?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[ .]([A-Za-z0-9_]+)(?:\(\))?\]? : Test skipped(?: - )?(.*)$")
LATE = re.compile(r"Test Case '-?\[?(?:\w+\.)?(\w+) (\w+)\]?' exceeded execution time allowance of ([^.]+)\.")
LISTED = re.compile(r"^\s+(?:-\[)?(?:BainLuck\w*\.)?([A-Za-z0-9_]+)[. /]([A-Za-z0-9_]+)(?:\(\))?\]?\s*$")
CRASH = re.compile(r"(Restarting after unexpected exit|Fatal error|crashed|exceeded execution time allowance)")
TABLE = re.compile(r"WALK14341_MAC_(BEGIN|END)")


def parse(log):
    """(class -> test -> state, seconds per test, messages, turns, why skipped, begun and never ended, notes)"""
    res, secs, msg, tries, why, begun, notes, table = {}, {}, {}, {}, {}, {}, [], []
    listed = inside = False
    for line in open(log, errors="replace"):
        line = line.rstrip("\n")
        if "est case '" in line or "est Case '" in line:
            for m in BEGUN.finditer(line):
                begun[(m[1], m[2])] = begun.get((m[1], m[2]), 0) + 1
            for m in CASE.finditer(line):
                k = (m[1], m[2])
                tries.setdefault(k, []).append(m[3])
                begun[k] = begun.get(k, 1) - 1
                # a test that is run several times counts as failed when one of its turns failed
                res.setdefault(m[1], {})[m[2]] = "failed" if "failed" in tries[k] else m[3]
                secs[k] = secs.get(k, 0) + float(m[4])
            m = LATE.search(line)
            if m:
                res.setdefault(m[1], {})[m[2]] = "failed"
                msg.setdefault((m[1], m[2]), []).append("ran past the limit of %s" % m[3])
        m = SKIP.search(line) if ": Test skipped" in line else None
        if m:
            why[(m[3], m[4])] = "%s:%s %s" % (os.path.basename(m[1]), m[2], m[5].strip())
        elif ": error: " in line:
            m = FAIL.search(line[:20000])
            if m:
                msg.setdefault((m[3], m[4]), []).append("%s:%s %s" % (os.path.basename(m[1]), m[2], m[5].strip()))
        if len(notes) < 12 and len(line) < 2000 and CRASH.search(line):
            notes.append(line.strip()[:260])
        # xcodebuild's own list at the end also names a test that took the app down and has no line of its own
        if line.strip() == "Failing tests:":
            listed = True
            continue
        if listed:
            m = LISTED.match(line)
            if m:
                if res.get(m[1], {}).get(m[2]) != "failed":
                    msg.setdefault((m[1], m[2]), []).append("named in xcodebuild's own list of failing tests, without a result line")
                res.setdefault(m[1], {})[m[2]] = "failed"
            elif line.strip() and not line.startswith(("\t", " ")):
                listed = False
        m = TABLE.search(line) if "WALK14341_MAC_" in line else None
        if m:
            inside = m[1] == "BEGIN"
        elif inside and line.strip():
            table.append(line.strip()[:300])
    open_ = sorted("%s.%s" % k for k, n in begun.items() if n > 0 and k[1] not in res.get(k[0], {}))
    return res, secs, msg, tries, why, open_, notes, table


def test_once(label, step, classes, limit, allow=300, times=1, env=None):
    log = os.path.join(OUT, "tests-%s.log" % label)
    t = time.time()
    if not step.get("mac"):
        wait_boot()
        limit -= time.time() - t
    t = time.time()
    rc = run(["xcodebuild", "test-without-building"] + how(step)
             + ["-only-testing:%s/%s" % (target(step), c) for c in classes]
             + ["-parallel-testing-enabled", "NO"] + (["-test-iterations", str(times)] if times > 1 else [])
             + ["-test-timeouts-enabled", "YES", "-maximum-test-execution-time-allowance", str(allow),
                "-collect-test-diagnostics", "never"], log, limit, env)
    res, secs, msg, tries, why, open_, notes, table = parse(log)
    n = {s: sum(1 for c in res.values() for x in c.values() if x == s) for s in ("passed", "failed", "skipped")}
    asked = {c.split("/")[0] for c in classes}
    say("TESTS", label, "exit", rc, "classes", len(res), "of", len(asked), "tests", sum(n.values()), "passed", n["passed"],
        "failed", n["failed"], "skipped", n["skipped"], "took %.1fm" % ((time.time() - t) / 60), "at", clock())
    bad = sorted("%s.%s" % (c, x) for c, v in res.items() for x, s in v.items() if s == "failed")
    flag("notice", "TESTS", label, "classes %d of %d" % (len(res), len(asked)), "passed", n["passed"], "failed", n["failed"],
         "skipped", n["skipped"], "at", clock())
    if bad:
        flag("warning", "FAILED", label, " ".join(bad))
    if (rc == 0) != (not bad) and rc != "TIMEOUT":
        say("ODD", label, "exit", rc, "with", len(bad), "failed tests")
    per = {}
    for (c, x), s in secs.items():
        per[c] = per.get(c, 0) + s
    say("SECONDS", label, "sum %d" % sum(per.values()), " ".join("%s=%.1f" % (c, s) for c, s in sorted(per.items(), key=lambda y: -y[1]) if s >= 0.2))
    if times > 1:
        for (c, x), turns in sorted(tries.items()):
            say("REPEAT", label, "%s.%s" % (c, x), "passed", turns.count("passed"), "of", len(turns), "turns:", " ".join(turns))
    if rc == "TIMEOUT":
        hogs("when time ran out")
        say("CUT", label, "running at the end:", " ".join(open_[:5]) or "nothing seen")
    for c in sorted(res):
        say("EACH", label, c, " ".join("%s=%s" % (x, "ok" if s == "passed" else s) for x, s in sorted(res[c].items())))
        for x, s in sorted(res[c].items()):
            if s == "failed":
                for m in (msg.get((c, x)) or ["(no message)"])[:4]:
                    say("FAILED", label, c + "." + x, "|", m[:600])
    for c, x in sorted(why):
        say("SKIPPED TEST", label, c + "." + x, "|", why[(c, x)][:400])
    for l in notes:
        say("NOTE", label, l)
    for l in table:
        say("TABLE", label, "|", l)
    if not res:
        for l in open(log, errors="replace").read().splitlines()[-30:]:
            say("TAIL", label, l[:300])
    return rc, res, secs


def lacking(classes, res, expect):
    """Classes with fewer results than the source has tests."""
    return [c for c in classes if "/" not in c and len(res.get(c, {})) < expect.get(c, 1)]


def merge(into, more):
    for c, tests in more.items():
        for x, s in tests.items():
            old = into.setdefault(c, {}).get(x)
            into[c][x] = "failed" if "failed" in (old, s) else s


def test(label, step, classes, limit, allow=300, times=1):
    """Runs the classes. A class that ends with fewer results than it has tests is run once more by itself."""
    if not classes or limit < 60:
        say("TESTS", label, "not run,", "no time left" if classes else "nothing to run", clock())
        return {}, {}
    end = time.time() + limit
    expect = step.get("expect") or {}
    rc, res, secs = test_once(label, step, classes, limit, allow, times)
    if times == 1:
        short = lacking(classes, res, expect)
        if short and rc != "TIMEOUT" and end - time.time() > 90:
            say("AGAIN", label, "fewer results than tests in", " ".join("%s=%d/%d" % (c, len(res.get(c, {})), expect.get(c, 1)) for c in short))
            _, more, s2 = test_once(label + "-again", step, short, end - time.time(), allow)
            merge(res, more)
            for k, s in s2.items():
                secs.setdefault(k, s)
        short = lacking(classes, res, expect)
        if short:
            say("SHORT", label, " ".join("%s=%d/%d" % (c, len(res.get(c, {})), expect.get(c, 1)) for c in short))
            if rc != "TIMEOUT":
                odd.setdefault(step["key"], set()).update(short)
    return res, secs


seen, took, odd, fresh = {}, {}, {}, {}


def failing(res):
    return sorted((c, x) for c, r in res.items() for x, s in r.items() if s == "failed")


def record(key, res, secs):
    merge(seen.setdefault(key, {}), res)
    took.setdefault(key, {}).update(secs)


def turns(key, step, names, keep):
    """Three more turns for a failure nobody has seen on plain master, so an unsteady test shows itself."""
    need = 75 + 3 * sum(took.get(key, {}).get(k, 20) for k in names)
    if names and left() - keep > need:
        test_once("%s-turns" % key, step, ["%s/%s" % k for k in names], min(need * 2, left() - keep - 30), times=3)
    elif names:
        say("TURNS not run, no time:", key, " ".join("%s.%s" % k for k in names))


def one_step(step):
    key, keep = step["key"], step.get("reserve", 0) * 60
    pairs, news, lost = [], [], []
    if step.get("baseline_of"):
        pairs = sorted({k for b in step["baseline_of"] for k in failing(seen.get(b, {}))})
        news = sorted({k for b in step["baseline_of"] for k in fresh.get(b, [])})
        lost = sorted({c for b in step["baseline_of"] for c in odd.get(b, ())})
        if not pairs and not lost and not step.get("sets"):
            say("BASELINE not needed: nothing failed in", " ".join(step["baseline_of"]), clock())
            return
    if left() < step.get("need_minutes", 8) * 60:
        say("SKIPPED, no time left:", step["name"], clock())
        return
    sync(step["sha"], step["name"])
    if build_step(step) != 0:
        say("NOT BUILT", key, clock())
        return
    if not step.get("mac"):
        # every tree starts like a new phone: nothing stays from the tree before
        wait_boot()
        say("removed", APP, "exit", run(["xcrun", "simctl", "uninstall", SIM, APP], os.path.join(OUT, "uninstall.log"), 60))
    if step.get("sets_first"):
        run_sets(step, key, keep)
    if (pairs or lost) and not step.get("reds_in_sets"):
        baseline(step, key, keep, pairs, lost, news)
    if not step.get("sets_first"):
        run_sets(step, key, keep)
    if not step.get("baseline_of"):
        fresh[key] = [k for k in failing(seen.get(key, {})) if "%s.%s" % k not in HINT]
        turns(key, step, fresh[key], keep)


def baseline(step, key, keep, pairs, lost, news):
    """Plain master is asked for every test that failed: first the test alone, and when it passes alone, once more
    inside its whole class, because that is how it ran on the head."""
    there = step.get("expect") or {}
    absent = [] if step.get("only_tests") else sorted(({c for c, _ in pairs} | set(lost)) - set(there))
    if absent:
        say("NEW CLASS, not on plain master:", " ".join(absent))
    pairs = [k for k in pairs if k[0] not in absent]
    lost = [c for c in lost if c not in absent]
    news = [k for k in news if k[0] not in absent]
    say("BASELINE for", len(pairs), "tests that failed before:", " ".join("%s.%s" % k for k in pairs), "| classes without a full result:", " ".join(lost) or "none")
    if pairs:
        res, secs = test("%s-red" % key, step, ["%s/%s" % k for k in pairs], left() - 45 - keep)
        record(key, res, secs)
    if not step.get("only_tests"):
        now = seen.get(key, {})
        whole = sorted({c for c, x in pairs if now.get(c, {}).get(x) != "failed"} | set(lost))
        if whole:
            res, secs = test("%s-class" % key, step, whole, left() - 45 - keep)
            record(key, res, secs)
    turns(key, step, news, keep)


def run_sets(step, key, keep):
    for s in step.get("sets") or []:
        room = left() - 45 - keep
        if room < 100:
            say("SET LEFT OUT, no time:", key, s["name"], clock())
            continue
        res, secs = test("%s-%s" % (key, s["name"]), step, s["classes"], min(s.get("minutes", 6) * 60, room), s.get("allow", 300), s.get("times", 1))
        if s.get("times", 1) == 1:
            record(key, res, secs)


def main():
    threading.Thread(target=watchdog, daemon=True).start()
    if LIMIT < 600:
        say("TOO LATE to begin, the lane belongs to the nightly soon")
        return 0
    say("start", clock(), "may run for %.0f minutes" % (LIMIT / 60), "head", HEAD[:10], "master", CFG["master"], "|", " ".join("#%s=%s" % x for x in sorted(CFG["heads"].items())))
    if any(not s.get("mac") for s in CFG["steps"]):
        boot_early.thread = threading.Thread(target=boot_early, daemon=True)
        boot_early.thread.start()
    resolve(CFG["steps"][0])
    for step in CFG["steps"]:
        one_step(step)
    say("done", clock())
    return 0


if __name__ == "__main__":
    sys.exit(main())
SWEEP_PY_END
xcodebuild -version > "$OUT/toolchain.txt"; stamp "xcode $(tr '\n' ' ' < "$OUT/toolchain.txt")"
stamp "macOS $(sw_vers -productVersion) $(uname -m), cores $(sysctl -n hw.ncpu)"
SIM_UDID=none
if [[ "no" == yes ]]; then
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
  SIM_UDID="$(xcrun simctl create "sweep-$$" "$(sed -n '1p' "$OUT/destination-spec.txt")" "$(sed -n '2p' "$OUT/destination-spec.txt")")"
  stamp "made a simulator $(tr '\n' ' ' < "$OUT/destination-spec.txt")"
fi
export SWEEP_ROOT="$ROOT" SWEEP_OUT="$OUT" SWEEP_DERIVED="$DERIVED" SIM_UDID SWEEP_CFG="$OUT/sweep.json"
python3 "$OUT/mac_run.py"
SWEEP_EXIT=$?
# Leave a quiet machine to the steps that follow, or the log is lost.
(
  for name in xcodebuild swift-frontend launchd_sim update_dyld_sim_shared_cache; do sudo -n pkill -9 "$name"; done
  sudo -n pkill -9 -f CoreSimulator
) > /dev/null 2>&1 &
CLEAN=$!
for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do kill -0 "$CLEAN" 2>/dev/null || break; sleep 3; done
echo "SWEEP ended at $(( $(date +%s) - SWEEP_T0 ))s"
exit "$SWEEP_EXIT"
