/**
 * #14091 (website half): a frontend Jest file that writes or imports a near or future
 * calendar date, and never pins the process clock, fails on the pull request that adds
 * it — never months later when the calendar moves and turns master red with no code change.
 *
 * Mirrors `backend/tests/test_wall_clock_dated_fixtures_12252.py` (#14091):
 *   1. Lookback stays 30 days (`d >= today - 30d`), with NO upper ceiling for explicit-year
 *      dates, and yearless month-day literals (`"March 31"`, `"February 29"`, `"Nov 1"`)
 *      always resolve against `(today.year, today.year + 1, nextLeapYear(today.year))` so
 *      no file can silently enter the window later as the calendar advances.
 *   2. Requires a process clock pin (`jest.useFakeTimers({ now: ... })`,
 *      `.setSystemTime(...)`, `jest.spyOn(Date, ...)`, or `Date.now = ...`). Bare
 *      `jest.useFakeTimers()` without `now` or `.setSystemTime(...)`, and partial
 *      props/arguments like `nowMs` / `nowIso`, do not exempt the file.
 *   3. Scans all Jest-collected test files matching `** /__tests__/** /*.test.{ts,tsx}`
 *      across `frontend/` (plus referenced non-test fixtures under `frontend/__tests__/`,
 *      excluding `timing_quarantine.json` which is a live Ruling 241: A TTL manifest).
 *   4. Master release runs (`GITHUB_EVENT_NAME === "push"` on `refs/heads/master`) that do
 *      not touch Jest test files, fixtures under `frontend/__tests__/`, the guard, or the
 *      allowlist skip scanning existing unlisted files so non-test commits cannot fail
 *      because today's calendar moved.
 */

import * as childProcess from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

const FRONTEND = path.resolve(__dirname, "../..");
const TESTS_DIR = path.join(FRONTEND, "__tests__");
const REPO_ROOT = path.resolve(FRONTEND, "..");
const ALLOWLIST_PATH = path.join(TESTS_DIR, "wall_clock_allowlist.txt");

const WINDOW_DAYS = 30;
const ZERO_SHA = "0".repeat(40);
const SELF_REL_FROM_FRONTEND = "__tests__/lib/wallClockDatedFixtures14091.test.ts";
const SELF_REL_FROM_REPO = `frontend/${SELF_REL_FROM_FRONTEND}`;
const ALLOWLIST_REL_FROM_REPO = "frontend/__tests__/wall_clock_allowlist.txt";
const TIMING_QUARANTINE_TEST_REL = "__tests__/lib/timingQuarantine241a.test.ts";

const MONTHS: Record<string, number> = {
  jan: 1,
  january: 1,
  feb: 2,
  february: 2,
  mar: 3,
  march: 3,
  apr: 4,
  april: 4,
  may: 5,
  jun: 6,
  june: 6,
  jul: 7,
  july: 7,
  aug: 8,
  august: 8,
  sep: 9,
  sept: 9,
  september: 9,
  oct: 10,
  october: 10,
  nov: 11,
  november: 11,
  dec: 12,
  december: 12,
};

const ISO_RE = /(?<!\d)(20\d\d)-(\d\d)-(\d\d)(?!\d)/g;
const CTOR_RE = /\b(?:new\s+Date|Date\.UTC)\(\s*(20\d\d)\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})/g;
const YMD8_RE = /(?<!\d)(20[2-9]\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)/g;
const MONTH_RE = new RegExp(
  `\\b(${Object.keys(MONTHS).join("|")})\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?\\b(?:,?\\s*(20\\d\\d))?`,
  "gi",
);

// Matches explicit Jest fake-clock pinning or Date spy/stubbing; deliberately excludes bare
// `jest.useFakeTimers()` (which stays on real wall time) and partial `now=` / `nowMs` args.
const FREEZE_RE = new RegExp(
  [
    "\\bjest\\.useFakeTimers\\(\\s*\\{[^}]*\\bnow\\b(?:\\s*:|\\s*[,}])",
    "\\.\\s*setSystemTime\\(",
    "\\bjest\\.spyOn\\(\\s*(?:(?:globalThis|global)\\.)?Date\\b",
    "\\bjest\\.spyOn\\(\\s*(?:globalThis|global)\\s*,\\s*['\"]Date['\"]\\s*\\)",
    "\\bDate\\.now\\s*=\\s*",
  ].join("|"),
);

const MEASURED_RUN_RE = /\b(?:clock_sweep|timebomb_confirm|swept)\s+20\d\d-\d\d-\d\d\b/i;
const RULING_241A_TTL_RE = /\bRuling 241:\s*A\b[\s\S]*\bTTL\b/i;

interface DateSpecs {
  explicit: string[];
  yearless: Array<[number, number]>;
}

interface UnlistedSpec extends DateSpecs {
  rel: string;
}

/** Strip JS/TS comments while preserving `'...'`, `"..."`, and `` `...` `` string literals. */
function stripJsComments(source: string): string {
  const out: string[] = [];
  const n = source.length;
  let i = 0;

  while (i < n) {
    const ch = source[i];
    if (ch === "'" || ch === '"' || ch === "`") {
      const quote = ch;
      out.push(ch);
      i += 1;
      while (i < n) {
        const c = source[i];
        out.push(c);
        if (c === "\\" && i + 1 < n) {
          out.push(source[i + 1]);
          i += 2;
          continue;
        }
        if (c === quote) {
          i += 1;
          break;
        }
        i += 1;
      }
      continue;
    }
    if (ch === "/" && i + 1 < n && source[i + 1] === "/") {
      i += 2;
      while (i < n && source[i] !== "\n") {
        i += 1;
      }
      continue;
    }
    if (ch === "/" && i + 1 < n && source[i + 1] === "*") {
      i += 2;
      while (i + 1 < n && !(source[i] === "*" && source[i + 1] === "/")) {
        i += 1;
      }
      i += 2;
      out.push(" ");
      continue;
    }
    out.push(ch);
    i += 1;
  }

  return out.join("");
}

function validUtcDate(year: number, month1: number, day: number): string | null {
  if (month1 < 1 || month1 > 12 || day < 1 || day > 31) return null;
  const d = new Date(Date.UTC(year, month1 - 1, day));
  if (
    Number.isNaN(d.getTime()) ||
    d.getUTCFullYear() !== year ||
    d.getUTCMonth() + 1 !== month1 ||
    d.getUTCDate() !== day
  ) {
    return null;
  }
  return d.toISOString().slice(0, 10);
}

function addUtcDays(isoDate: string, days: number): string {
  return new Date(Date.parse(`${isoDate}T00:00:00Z`) + days * 86_400_000)
    .toISOString()
    .slice(0, 10);
}

function nextLeapYear(year: number): number {
  let y = year;
  while (!((y % 4 === 0 && y % 100 !== 0) || y % 400 === 0)) {
    y += 1;
  }
  return y;
}

function extractDateSpecs(code: string): DateSpecs {
  const explicit = new Set<string>();
  const yearlessMap = new Map<string, [number, number]>();
  let match: RegExpExecArray | null;

  ISO_RE.lastIndex = 0;
  while ((match = ISO_RE.exec(code)) !== null) {
    const iso = validUtcDate(Number(match[1]), Number(match[2]), Number(match[3]));
    if (iso) explicit.add(iso);
  }

  YMD8_RE.lastIndex = 0;
  while ((match = YMD8_RE.exec(code)) !== null) {
    const iso = validUtcDate(Number(match[1]), Number(match[2]), Number(match[3]));
    if (iso) explicit.add(iso);
  }

  CTOR_RE.lastIndex = 0;
  while ((match = CTOR_RE.exec(code)) !== null) {
    const iso = validUtcDate(Number(match[1]), Number(match[2]) + 1, Number(match[3]));
    if (iso) explicit.add(iso);
  }

  MONTH_RE.lastIndex = 0;
  while ((match = MONTH_RE.exec(code)) !== null) {
    const mon = MONTHS[match[1].toLowerCase()];
    const day = Number(match[2]);
    const yearStr = match[3];
    if (yearStr) {
      const iso = validUtcDate(Number(yearStr), mon, day);
      if (iso) explicit.add(iso);
    } else if (day >= 1 && day <= 31) {
      const key = `${mon}-${day}`;
      if (!yearlessMap.has(key)) yearlessMap.set(key, [mon, day]);
    }
  }

  return {
    explicit: Array.from(explicit).sort(),
    yearless: Array.from(yearlessMap.values()).sort((a, b) => a[0] - b[0] || a[1] - b[1]),
  };
}

function nearFromSpecs(specs: DateSpecs, todayIso: string): string[] {
  const cutoffIso = addUtcDays(todayIso, -WINDOW_DAYS);
  const out = new Set<string>(specs.explicit.filter((d) => d >= cutoffIso));
  const year = Number(todayIso.slice(0, 4));
  const years = [year, year + 1, nextLeapYear(year)];

  for (const [mon, day] of specs.yearless) {
    for (const yr of years) {
      const cand = validUtcDate(yr, mon, day);
      if (!cand) continue;
      if (cand >= cutoffIso) {
        out.add(cand);
        break;
      }
    }
  }
  return Array.from(out).sort();
}

function nearUnfrozen(source: string, todayIso: string): string[] {
  if (FREEZE_RE.test(source)) return [];
  const specs = extractDateSpecs(stripJsComments(source));
  return nearFromSpecs(specs, todayIso);
}

function readAllowlist(): Map<string, string> {
  const out = new Map<string, string>();
  const raw = fs.readFileSync(ALLOWLIST_PATH, "utf8");
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const sep = line.indexOf("  ");
    const rel = (sep >= 0 ? line.slice(0, sep) : line).trim();
    const reason = (sep >= 0 ? line.slice(sep + 2) : "").trim();
    out.set(rel, reason);
  }
  return out;
}

function allowlistReasonIsMeasured(relPath: string, reason: string): boolean {
  if (MEASURED_RUN_RE.test(reason)) return true;
  return relPath === TIMING_QUARANTINE_TEST_REL && RULING_241A_TTL_RE.test(reason);
}

function collectFiles(dir: string, predicate: (absPath: string) => boolean, acc: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name === ".next") continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      collectFiles(full, predicate, acc);
    } else if (entry.isFile() && predicate(full)) {
      acc.push(full);
    }
  }
  return acc;
}

function toFrontendRel(absPath: string): string {
  return path.relative(FRONTEND, absPath).split(path.sep).join("/");
}

function loadDatedFixtures(): Array<{ name: string; specs: DateSpecs }> {
  const fixtureFiles = collectFiles(TESTS_DIR, (full) => {
    const name = path.basename(full);
    if (name === "timing_quarantine.json" || /\.test\.tsx?$/.test(name)) return false;
    return /\.(json|ts|tsx|js)$/.test(name);
  });

  const out: Array<{ name: string; specs: DateSpecs }> = [];
  for (const full of fixtureFiles.sort()) {
    const raw = fs.readFileSync(full, "utf8");
    const code = full.endsWith(".json") ? raw : stripJsComments(raw);
    const specs = extractDateSpecs(code);
    if (specs.explicit.length > 0 || specs.yearless.length > 0) {
      out.push({ name: path.basename(full), specs });
    }
  }
  return out;
}

function unlistedFileSpecs(): UnlistedSpec[] {
  const listed = readAllowlist();
  const fixtures = loadDatedFixtures();
  const testFiles = collectFiles(FRONTEND, (full) => {
    const rel = toFrontendRel(full);
    return /(?:^|\/)__tests__\/.+\.test\.tsx?$/.test(rel);
  }).sort();

  const specsList: UnlistedSpec[] = [];
  for (const full of testFiles) {
    const rel = toFrontendRel(full);
    if (rel === SELF_REL_FROM_FRONTEND || listed.has(rel)) continue;
    const raw = fs.readFileSync(full, "utf8");
    if (FREEZE_RE.test(raw)) continue;

    const code = stripJsComments(raw);
    const base = extractDateSpecs(code);
    const explicit = new Set<string>(base.explicit);
    const yearlessMap = new Map<string, [number, number]>(
      base.yearless.map(([m, d]) => [`${m}-${d}`, [m, d]]),
    );

    for (const fx of fixtures) {
      if (!code.includes(fx.name)) continue;
      for (const d of fx.specs.explicit) explicit.add(d);
      for (const [m, d] of fx.specs.yearless) {
        const key = `${m}-${d}`;
        if (!yearlessMap.has(key)) yearlessMap.set(key, [m, d]);
      }
    }

    if (explicit.size > 0 || yearlessMap.size > 0) {
      specsList.push({
        rel,
        explicit: Array.from(explicit).sort(),
        yearless: Array.from(yearlessMap.values()).sort((a, b) => a[0] - b[0] || a[1] - b[1]),
      });
    }
  }
  return specsList;
}

function normalizePosix(p: string): string {
  return p.replace(/\\/g, "/").trim();
}

function isFrontendJestTestFromRepo(repoRel: string): boolean {
  return /^frontend\/(?:.+\/)?__tests__\/.+\.test\.tsx?$/.test(repoRel);
}

/**
 * Scope master push runs to touched test files so non-test commits never fail by calendar.
 *
 * Returns `null` when the full corpus must be scanned (all PRs, local runs, or master
 * pushes that touch the guard, the allowlist, or any non-test file under `frontend/__tests__`),
 * or a `Set` of `frontend`-relative Jest test paths (possibly empty) on a master push.
 */
function releaseRunTargetFiles(options?: {
  env?: Record<string, string | undefined>;
  repoRoot?: string;
  diffRunner?: (repoRoot: string, base: string, head: string) => string[];
}): Set<string> | null {
  const effEnv = options?.env ?? process.env;
  if (effEnv.GITHUB_EVENT_NAME !== "push" || effEnv.GITHUB_REF !== "refs/heads/master") {
    return null;
  }

  const root = options?.repoRoot ?? REPO_ROOT;
  let before = "";
  let after = "";
  let commitChanged: string[] | null = null;
  const eventPath = effEnv.GITHUB_EVENT_PATH;

  if (eventPath) {
    try {
      const payload = JSON.parse(fs.readFileSync(eventPath, "utf8")) as {
        before?: unknown;
        after?: unknown;
        commits?: Array<{ added?: unknown[]; modified?: unknown[]; removed?: unknown[] }>;
      };
      before = typeof payload.before === "string" ? payload.before.trim() : "";
      after = typeof payload.after === "string" ? payload.after.trim() : "";
      if (Array.isArray(payload.commits) && payload.commits.length > 0) {
        const collected = new Set<string>();
        for (const c of payload.commits) {
          for (const bucket of [c?.added, c?.modified, c?.removed]) {
            if (!Array.isArray(bucket)) continue;
            for (const entry of bucket) {
              if (typeof entry === "string" && entry.trim()) {
                collected.add(normalizePosix(entry));
              }
            }
          }
        }
        commitChanged = Array.from(collected);
      }
    } catch {
      // Ignore unreadable payload; git diff may still succeed.
    }
  }

  const head = (effEnv.GITHUB_SHA || after || "HEAD").trim();
  const base = before && before !== ZERO_SHA ? before : `${head}~1`;

  const defaultDiff = (r: string, b: string, h: string): string[] => {
    const out = childProcess.execFileSync("git", ["-C", r, "diff", "--name-only", b, h], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    });
    return out
      .split(/\r?\n/)
      .map(normalizePosix)
      .filter(Boolean);
  };

  let changed: string[] | null = null;
  try {
    changed = (options?.diffRunner ?? defaultDiff)(root, base, head).map(normalizePosix);
  } catch {
    // CI `frontend-build` uses shallow checkout (`fetch-depth: 1`), so fall back to push payload commits.
    changed = commitChanged;
  }

  if (changed === null) return null;

  for (const repoRel of changed) {
    if (repoRel === SELF_REL_FROM_REPO || repoRel === ALLOWLIST_REL_FROM_REPO) {
      return null;
    }
    if (repoRel.startsWith("frontend/__tests__/") && !/\.test\.tsx?$/.test(repoRel)) {
      return null;
    }
  }

  const targets = new Set<string>();
  for (const repoRel of changed) {
    if (isFrontendJestTestFromRepo(repoRel)) {
      targets.add(repoRel.slice("frontend/".length));
    }
  }
  return targets;
}

describe("#14091 — website wall-clock dated-fixture guard", () => {
  it("no unlisted Jest file writes or imports a near or future date without pinning the clock", () => {
    const todayIso = new Date().toISOString().slice(0, 10);
    const targets = releaseRunTargetFiles();
    if (targets !== null && targets.size === 0) return;

    const found: Record<string, string[]> = {};
    for (const spec of unlistedFileSpecs()) {
      if (targets !== null && !targets.has(spec.rel)) continue;
      const near = nearFromSpecs(spec, todayIso);
      if (near.length > 0) {
        found[spec.rel] = near.slice(0, 3);
      }
    }

    expect(found).toEqual({});
  });

  it("every allowlist entry exists on disk and cites a measured clock sweep (or Ruling 241: A TTL)", () => {
    const entries = readAllowlist();
    expect(entries.size).toBeGreaterThan(0);

    entries.forEach((reason, relPath) => {
      const full = path.join(FRONTEND, relPath);
      expect(fs.existsSync(full)).toBe(true);
      expect(reason.length).toBeGreaterThan(0);
      expect(allowlistReasonIsMeasured(relPath, reason)).toBe(true);
    });
  });

  it("refuses unpinned near/future/yearless/JS-ctor/YYYYMMDD fixtures in every spelling", () => {
    const TODAY = "2026-12-01";
    const spellings = [
      'const capturedAt = "2026-11-20T12:00:00Z";',
      "const cutoff = new Date(2026, 11, 1);", // JS month 11 = December 1
      "const utcEnd = Date.UTC(2027, 0, 15);", // JS month 0 = January 15
      'const label = "Before Dec 1, 2026";',
      'const title = "Will it happen by November 30?";',
      'const fullMonth = "Resolved by November 15, 2026";',
      'const rung = { label: "Before Dec 1, 2026", value: 20261201, source: "date_bucket" };',
    ];
    for (const spelling of spellings) {
      expect({ spelling, near: nearUnfrozen(spelling, TODAY) }).not.toEqual({
        spelling,
        near: [],
      });
    }
  });

  it("accepts genuine process-clock freezes while rejecting bare useFakeTimers() and partial now args", () => {
    const TODAY = "2026-12-01";
    const datedFixture = 'const rung = { label: "Before Dec 1, 2026", value: 20261201 };\n';

    for (const freeze of [
      "beforeEach(() => { jest.useFakeTimers({ now: new Date('2026-09-25T16:20:00Z') }); });",
      "const now = CAPTURED_AT; jest.useFakeTimers({ now });",
      "jest.useFakeTimers({ doNotFake: ['nextTick'] }).setSystemTime(NOW);",
      "jest.useFakeTimers().setSystemTime(new Date('2026-11-25T12:00:00Z'));",
      "jest.spyOn(Date, 'now').mockReturnValue(CAPTURED_MS);",
      "jest.spyOn(global, 'Date');",
      "Date.now = () => CAPTURED_MS;",
    ]) {
      expect(nearUnfrozen(`${datedFixture}${freeze}\n`, TODAY)).toEqual([]);
    }

    for (const nonFreeze of [
      "beforeEach(() => { jest.useFakeTimers(); });",
      "buildCard({ nowIso: '2026-09-25T16:20:00Z' });",
      "formatLabel(wire, NOW);",
      "const props = { now: '2026-09-25T16:20:00Z', nowMs: 123 };",
    ]) {
      expect(nearUnfrozen(`${datedFixture}${nonFreeze}\n`, TODAY).length).toBeGreaterThan(0);
    }
  });

  it("ignores >30d past dates, comment-only dates, and non-dates monotonically across +400d", () => {
    const DEC_1 = "2026-12-01";
    const safeSources = [
      'const kickoff = "2026-08-01T00:00:00Z";',
      'const historical = "on July 4, 2026";',
      "// Captured on 2026-12-31 in production; static string only.\nexport const X = 1;",
      "/* See Dec 31, 2027 audit note */\nexport const Y = 2;",
      'const urlStillScanned = "https://example.com/2026-08-01";',
      'const invalid = "2026-11-99";',
      'const feb30 = new Date(2026, 1, 30);',
    ];
    for (const src of safeSources) {
      expect(nearUnfrozen(src, DEC_1)).toEqual([]);
    }

    const monotonicSrc = 'const a = "2026-08-01T00:00:00Z";\nconst b = "July 4, 2026";';
    for (let offset = 0; offset <= 400; offset += 1) {
      expect(nearUnfrozen(monotonicSrc, addUtcDays(DEC_1, offset))).toEqual([]);
    }

    for (const immediateRefusal of [
      'const d = "2027-06-15T00:00:00Z";',
      "const d = new Date(2028, 1, 15);",
      'const q = "Resolved by March 31?";',
      'const q = "Bonus by Feb 29?";',
    ]) {
      expect(nearUnfrozen(immediateRefusal, DEC_1).length).toBeGreaterThan(0);
    }
  });

  it("allowlist refuses unmeasured prose and restricts Ruling 241: A TTL to timingQuarantine241a", () => {
    expect(
      allowlistReasonIsMeasured("__tests__/components/foo.test.tsx", "static fixture strings only"),
    ).toBe(false);
    expect(
      allowlistReasonIsMeasured(
        "__tests__/components/foo.test.tsx",
        "Intentional Ruling 241: A TTL enforcer",
      ),
    ).toBe(false);
    expect(
      allowlistReasonIsMeasured(
        "__tests__/components/foo.test.tsx",
        "Static fixture strings verified across 7 future dates (clock_sweep 2026-12-02)",
      ),
    ).toBe(true);
    expect(
      allowlistReasonIsMeasured(
        TIMING_QUARANTINE_TEST_REL,
        "Intentional Ruling 241: A TTL enforcer reading wall-clock today against frontend/__tests__/timing_quarantine.json (expires 2026-12-02)",
      ),
    ).toBe(true);
  });

  it("scopes master push runs cleanly (including shallow-clone fallback) while scanning full on PRs/local", () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "fe-wall-clock-14091-"));
    try {
      const evPath = path.join(tmpDir, "event.json");
      fs.writeFileSync(
        evPath,
        JSON.stringify({
          before: "a".repeat(40),
          after: "b".repeat(40),
          commits: [{ added: ["frontend/__tests__/fromPayload.test.tsx"], modified: [], removed: [] }],
        }),
        "utf8",
      );

      const masterEnv = {
        GITHUB_EVENT_NAME: "push",
        GITHUB_REF: "refs/heads/master",
        GITHUB_SHA: "b".repeat(40),
        GITHUB_EVENT_PATH: evPath,
      };

      expect(
        releaseRunTargetFiles({
          env: masterEnv,
          repoRoot: tmpDir,
          diffRunner: () => ["backend/app/routes/events.py", "frontend/components/DiscoverCard.tsx"],
        }),
      ).toEqual(new Set());

      expect(
        releaseRunTargetFiles({
          env: masterEnv,
          repoRoot: tmpDir,
          diffRunner: () => ["frontend/__tests__/newCard.test.tsx", "frontend/components/evals/__tests__/foo.test.tsx"],
        }),
      ).toEqual(new Set(["__tests__/newCard.test.tsx", "components/evals/__tests__/foo.test.tsx"]));

      for (const fullScanTrigger of [
        ALLOWLIST_REL_FROM_REPO,
        SELF_REL_FROM_REPO,
        "frontend/__tests__/fixtures/newCapture.json",
      ]) {
        expect(
          releaseRunTargetFiles({
            env: masterEnv,
            repoRoot: tmpDir,
            diffRunner: () => [fullScanTrigger],
          }),
        ).toBeNull();
      }

      // Shallow clone fallback when git diff throws on CI push runs
      expect(
        releaseRunTargetFiles({
          env: masterEnv,
          repoRoot: tmpDir,
          diffRunner: () => {
            throw new Error("fatal: bad object");
          },
        }),
      ).toEqual(new Set(["__tests__/fromPayload.test.tsx"]));

      expect(
        releaseRunTargetFiles({
          env: { ...masterEnv, GITHUB_EVENT_NAME: "pull_request", GITHUB_REF: "refs/pull/14091/merge" },
          repoRoot: tmpDir,
          diffRunner: () => ["frontend/components/DiscoverCard.tsx"],
        }),
      ).toBeNull();

      expect(releaseRunTargetFiles({ env: {}, repoRoot: tmpDir })).toBeNull();
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it("master stays green for +400 days forward with no code change", () => {
    const startIso = new Date().toISOString().slice(0, 10);
    const specs = unlistedFileSpecs();
    const tripped: Record<string, { day: string; dates: string[] }> = {};

    for (let offset = 0; offset <= 400; offset += 1) {
      const dayIso = addUtcDays(startIso, offset);
      for (const spec of specs) {
        if (tripped[spec.rel]) continue;
        const near = nearFromSpecs(spec, dayIso);
        if (near.length > 0) {
          tripped[spec.rel] = { day: dayIso, dates: near.slice(0, 3) };
        }
      }
    }

    expect(tripped).toEqual({});
  });

  it("freeze week Dec 7, 8, 9 2026 stays clean", () => {
    const specs = unlistedFileSpecs();
    for (const dayIso of ["2026-12-07", "2026-12-08", "2026-12-09"]) {
      const hits: Record<string, string[]> = {};
      for (const spec of specs) {
        const near = nearFromSpecs(spec, dayIso);
        if (near.length > 0) {
          hits[spec.rel] = near.slice(0, 3);
        }
      }
      expect(hits).toEqual({});
    }
  });
});
