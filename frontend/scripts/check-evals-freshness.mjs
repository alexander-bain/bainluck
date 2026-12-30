#!/usr/bin/env node
/**
 * Repeatable zero-dependency freshness checker for committed `/evals` reports
 * and static modules (Call 572, #14082 / #14083).
 *
 * Usage:
 *   node scripts/check-evals-freshness.mjs
 *   node scripts/check-evals-freshness.mjs --as-of 2026-12-22T19:00:00Z
 *   node scripts/check-evals-freshness.mjs --json
 *   node scripts/check-evals-freshness.mjs --fail-on-overdue
 *   node scripts/check-evals-freshness.mjs --skip-scoreboard-diff
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const repoRoot = path.resolve(frontendRoot, "..");

function parseArgs(argv) {
  let asOf = new Date().toISOString();
  let json = false;
  let failOnOverdue = false;
  let skipScoreboardDiff = false;
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--as-of" && argv[i + 1]) {
      asOf = argv[i + 1];
      i += 1;
    } else if (arg === "--json") {
      json = true;
    } else if (arg === "--fail-on-overdue") {
      failOnOverdue = true;
    } else if (arg === "--skip-scoreboard-diff") {
      skipScoreboardDiff = true;
    }
  }
  const nowMs = Date.parse(asOf);
  if (Number.isNaN(nowMs)) {
    throw new Error(`Invalid --as-of timestamp: ${asOf}`);
  }
  return { asOf: new Date(nowMs).toISOString(), nowMs, json, failOnOverdue, skipScoreboardDiff };
}

function readJson(relPath) {
  const full = path.join(frontendRoot, relPath);
  if (!fs.existsSync(full)) return null;
  return JSON.parse(fs.readFileSync(full, "utf8"));
}

function readTsAsOf(relPath) {
  const full = path.join(frontendRoot, relPath);
  if (!fs.existsSync(full)) return null;
  const text = fs.readFileSync(full, "utf8");
  const m = text.match(/asOf:\s*"([^"]+)"/);
  return m ? m[1] : null;
}

function parsePtDate(raw) {
  if (typeof raw !== "string") return null;
  const m = raw.match(/^(\d{4}-\d{2}-\d{2})/);
  return m ? m[1] : null;
}

function latestDate(values) {
  let best = null;
  let bestMs = -Infinity;
  for (const v of values) {
    if (typeof v !== "string" || !v.trim()) continue;
    const ms = Date.parse(v);
    if (!Number.isNaN(ms) && ms > bestMs) {
      bestMs = ms;
      best = v.trim();
    }
  }
  return best;
}

function buildEntries() {
  const watchers = readJson("lib/evals/data/watchers-2026-11-06.json");
  const watcherRunDates = Array.isArray(watchers?.watchers)
    ? watchers.watchers.map((w) => w?.verdict?.run_at)
    : [];
  const missingWatchers = Array.isArray(watchers?.watchers)
    ? watchers.watchers.filter((w) => !w?.verdict).map((w) => w.id)
    : [];
  const scoreboard = readJson("lib/evals/data/scoreboard-2026-11-03.json");
  const cuScorecard = readJson("lib/evals/data/cu-scorecard.json");
  const cuRepeat = readJson("lib/evals/data/cu-repeatability.json");
  const cuCoverage = readJson("lib/evals/data/cu-coverage.json");
  const cuFaultLibrary = readJson("lib/evals/data/cu-fault-library.json");
  const gapTargets = readJson("lib/evals/data/gap-targets.json");
  const matchingAudit = readJson("lib/evals/data/matching-audit-2026-12-23.json");
  const reviewerResults = readJson("lib/evals/data/reviewer-results-2026-11-06.json");
  const reviewerStudy = readJson("lib/evals/data/reviewer-study-2026-11-05.json");
  const combinations = readJson("lib/evals/data/combinations-study-2026-12-21.json");
  const newKinds = readJson("lib/evals/data/new-kinds-exam-2026-11.json");
  const sibling = readJson("lib/evals/data/sibling-family-exam-2026-11.json");
  const runs = readJson("lib/evals/data/runs-2026-11.json");
  const fun = readJson("lib/evals/fun852.json");

  return [
    {
      id: "watchers",
      label: "12 site watchers",
      file: "frontend/lib/evals/data/watchers-2026-11-06.json",
      kind: "recurring",
      evidenceDate: latestDate(watcherRunDates),
      cadenceDays: 2,
      sourceIssue: 12833,
      ownerLane: "Ops / Builder E",
      note: missingWatchers.length ? `${missingWatchers.length} missing verdict: ${missingWatchers.join(", ")}` : "",
    },
    {
      id: "scoreboard",
      label: "Test inventory & bite rate",
      file: "frontend/lib/evals/data/scoreboard-2026-11-03.json",
      kind: "recurring",
      evidenceDate: parsePtDate(scoreboard?.recorded_at_pt),
      cadenceDays: 7,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "cu-scorecard",
      label: "Content Understanding scorecard",
      file: "frontend/lib/evals/data/cu-scorecard.json",
      kind: "recurring",
      evidenceDate: cuScorecard?.as_of ?? null,
      cadenceDays: 14,
      sourceIssue: 13898,
      ownerLane: "Builder B",
    },
    {
      id: "cu-repeatability",
      label: "Content Understanding repeatability",
      file: "frontend/lib/evals/data/cu-repeatability.json",
      kind: "recurring",
      evidenceDate: cuRepeat?.as_of ?? null,
      cadenceDays: 14,
      sourceIssue: 13898,
      ownerLane: "Builder B",
    },
    {
      id: "cu-coverage",
      label: "Content Understanding coverage",
      file: "frontend/lib/evals/data/cu-coverage.json",
      kind: "recurring",
      evidenceDate: cuCoverage?.as_of ?? null,
      cadenceDays: 7,
      sourceIssue: 13898,
      ownerLane: "Builder B",
    },
    {
      id: "cu-fault-library",
      label: "Content Understanding fault library",
      file: "frontend/lib/evals/data/cu-fault-library.json",
      kind: "dated_study",
      evidenceDate: cuFaultLibrary?.as_of ?? null,
      cadenceDays: null,
      sourceIssue: 13901,
      ownerLane: "Builder E",
    },
    {
      id: "source-coverage",
      label: "Kalshi NBA coverage",
      file: "frontend/lib/evals/sourceCoverage.ts",
      kind: "recurring",
      evidenceDate: readTsAsOf("lib/evals/sourceCoverage.ts"),
      cadenceDays: 7,
      sourceIssue: 14070,
      ownerLane: "Speed / Ops",
    },
    {
      id: "card-quality",
      label: "Card quality 14-night read",
      file: "frontend/lib/evals/cardQuality.ts",
      kind: "recurring",
      evidenceDate: readTsAsOf("lib/evals/cardQuality.ts"),
      cadenceDays: 14,
      sourceIssue: 12619,
      ownerLane: "Speed",
    },
    {
      id: "speed",
      label: "Speed 24h GET log sample",
      file: "frontend/lib/evals/speed.ts",
      kind: "recurring",
      evidenceDate: readTsAsOf("lib/evals/speed.ts"),
      cadenceDays: 7,
      sourceIssue: 14074,
      ownerLane: "Builder E",
    },
    {
      id: "chance-failures",
      label: "Main-branch chance failures",
      file: "frontend/lib/evals/chanceFailures.ts",
      kind: "recurring",
      evidenceDate: readTsAsOf("lib/evals/chanceFailures.ts"),
      cadenceDays: 14,
      sourceIssue: 12518,
      ownerLane: "Builder E",
    },
    {
      id: "matching-audit",
      label: "Full matching check",
      file: "frontend/lib/evals/data/matching-audit-2026-12-23.json",
      kind: "recurring",
      evidenceDate: matchingAudit?.measured_at ?? null,
      cadenceDays: 14,
      sourceIssue: 12516,
      ownerLane: "Builder E",
    },
    {
      id: "fun-scoreboard",
      label: "Fun scoreboard",
      file: "frontend/lib/evals/fun852.json",
      kind: "recurring",
      evidenceDate: fun?.current?.as_of ?? fun?.unscored?.as_of ?? fun?.baseline?.as_of ?? null,
      cadenceDays: 14,
      sourceIssue: 12538,
      ownerLane: "Builder E / Coordinator",
    },
    {
      id: "gap-targets",
      label: "Gap target bar registry",
      file: "frontend/lib/evals/data/gap-targets.json",
      kind: "bar_registry",
      evidenceDate: gapTargets?.as_of ?? null,
      cadenceDays: null,
      sourceIssue: 14082,
      ownerLane: "Coordinator",
    },
    {
      id: "reviewer-results",
      label: "AI reviewer results",
      file: "frontend/lib/evals/data/reviewer-results-2026-11-06.json",
      kind: "dated_study",
      evidenceDate: reviewerResults?.as_of ?? null,
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "reviewer-study",
      label: "AI reviewer study design",
      file: "frontend/lib/evals/data/reviewer-study-2026-11-05.json",
      kind: "dated_study",
      evidenceDate: reviewerStudy?.as_of ?? null,
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "combinations-study",
      label: "Combinations study",
      file: "frontend/lib/evals/data/combinations-study-2026-12-21.json",
      kind: "dated_study",
      evidenceDate: combinations?.as_of ?? null,
      cadenceDays: null,
      sourceIssue: 14077,
      ownerLane: "Cloud B",
    },
    {
      id: "twin-exam",
      label: "Twin matching exam",
      file: "frontend/lib/evals/data/twin-exam-2026-11-05.json",
      kind: "dated_study",
      evidenceDate: "2026-11-05",
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "new-kinds-exam",
      label: "New-kinds exam",
      file: "frontend/lib/evals/data/new-kinds-exam-2026-11.json",
      kind: "dated_study",
      evidenceDate: newKinds?.date ?? null,
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "sibling-family-exam",
      label: "Sibling-family exam",
      file: "frontend/lib/evals/data/sibling-family-exam-2026-11.json",
      kind: "dated_study",
      evidenceDate: sibling?.as_of ?? null,
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "runs-history",
      label: "Timeline run history",
      file: "frontend/lib/evals/data/runs-2026-11.json",
      kind: "history",
      evidenceDate: latestDate(Array.isArray(runs?.runs) ? runs.runs.map((r) => r?.date) : []),
      cadenceDays: null,
      sourceIssue: 14082,
      ownerLane: "Builder E",
    },
  ];
}

function runScoreboardInventoryDiff(inventoryDate) {
  const committed = readJson("lib/evals/data/scoreboard-2026-11-03.json");
  if (!committed) return { status: "unavailable", reason: "committed scoreboard missing" };
  const scriptPath = path.join(repoRoot, "backend", "scripts", "evals", "scoreboard.py");
  if (!fs.existsSync(scriptPath)) {
    return { status: "unavailable", reason: "backend/scripts/evals/scoreboard.py not found" };
  }
  const candidates = ["python3", "/opt/homebrew/bin/python3.12"];
  let raw = null;
  let lastError = null;
  for (const bin of candidates) {
    try {
      raw = execFileSync(bin, [scriptPath, "--json"], {
        cwd: repoRoot,
        env: { ...process.env, PYTHONPATH: path.join(repoRoot, "backend") },
        encoding: "utf8",
        stdio: ["ignore", "pipe", "pipe"],
      });
      break;
    } catch (err) {
      lastError = err;
    }
  }
  if (!raw) {
    return {
      status: "unavailable",
      reason: lastError instanceof Error ? lastError.message.split("\n")[0] : "scoreboard.py failed",
    };
  }
  const generated = JSON.parse(raw);
  const comMap = new Map(committed.families.map((f) => [f.canonical, f]));
  const genMap = new Map(generated.families.map((f) => [f.canonical, f]));
  const addedFamilies = generated.families.map((f) => f.canonical).filter((c) => !comMap.has(c)).sort();
  const removedFamilies = committed.families.map((f) => f.canonical).filter((c) => !genMap.has(c)).sort();
  const changedFamilies = [];
  for (const genFam of generated.families) {
    const comFam = comMap.get(genFam.canonical);
    if (!comFam) continue;
    const comMembers = new Set(comFam.members.map((m) => m.name));
    const genMembers = new Set(genFam.members.map((m) => m.name));
    const addedMembers = [...genMembers].filter((m) => !comMembers.has(m)).sort();
    const removedMembers = [...comMembers].filter((m) => !genMembers.has(m)).sort();
    if (comFam.cases !== genFam.cases || addedMembers.length > 0 || removedMembers.length > 0) {
      changedFamilies.push({
        canonical: genFam.canonical,
        committedCases: comFam.cases,
        generatedCases: genFam.cases,
        addedMembers,
        removedMembers,
      });
    }
  }
  const unrecordedMembers = [];
  for (const genFam of generated.families) {
    for (const m of genFam.members) {
      if (m.last_result === null) {
        unrecordedMembers.push({ canonical: genFam.canonical, name: m.name, cases: m.cases ?? null });
      }
    }
  }
  const hasDrift =
    committed.families.length !== generated.families.length ||
    committed.registry.registered !== generated.registry.registered ||
    committed.registry.unregistered !== generated.registry.unregistered ||
    addedFamilies.length > 0 ||
    removedFamilies.length > 0 ||
    changedFamilies.length > 0;
  return {
    status: hasDrift ? "drift" : "match",
    lastResultDate: parsePtDate(committed.recorded_at_pt),
    inventoryDate,
    committedFamilies: committed.families.length,
    generatedFamilies: generated.families.length,
    committedRegistered: committed.registry.registered,
    generatedRegistered: generated.registry.registered,
    committedUnregistered: committed.registry.unregistered,
    generatedUnregistered: generated.registry.unregistered,
    unregisteredNames: [...(generated.registry.unregistered_names ?? [])].sort(),
    addedFamilies,
    removedFamilies,
    changedFamilies,
    unrecordedMembers,
    hasDrift,
  };
}

const WATCHER_FRESHNESS_LIMIT_MS = 48 * 3600_000;

function pacificIsoDay(ms) {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(ms));
}

function evaluateWatchers(watchersJson, nowMs) {
  const list = Array.isArray(watchersJson?.watchers) ? watchersJson.watchers : [];
  const items = [];
  let fresh = 0;
  let overdue = 0;
  let stopped = 0;
  let missing = 0;
  for (const w of list) {
    const id = String(w?.id ?? "unknown");
    const v = w?.verdict;
    if (!v) {
      missing += 1;
      items.push({ id, runAt: null, status: "missing" });
      continue;
    }
    const runAt = typeof v.run_at === "string" && v.run_at.trim() ? v.run_at.trim() : null;
    if (v.state === "red_stopped") {
      stopped += 1;
      items.push({ id, runAt, status: "stopped" });
      continue;
    }
    const parsedMs = runAt ? Date.parse(runAt) : NaN;
    if (!runAt || Number.isNaN(parsedMs) || nowMs - parsedMs > WATCHER_FRESHNESS_LIMIT_MS) {
      overdue += 1;
      items.push({ id, runAt, status: "overdue" });
    } else {
      fresh += 1;
      items.push({ id, runAt, status: "fresh" });
    }
  }
  const status =
    list.length === 0
      ? "unavailable"
      : overdue > 0 || stopped > 0
      ? "overdue"
      : missing > 0
      ? "unavailable"
      : "fresh";
  return { total: list.length, fresh, overdue, stopped, missing, watchers: items, status };
}

const args = parseArgs(process.argv.slice(2));
const watchersRaw = readJson("lib/evals/data/watchers-2026-11-06.json");
const watcherSummary = evaluateWatchers(watchersRaw, args.nowMs);
const evaluated = buildEntries().map((item) => {
  const parsedMs = item.evidenceDate ? Date.parse(item.evidenceDate) : NaN;
  if (!item.evidenceDate || Number.isNaN(parsedMs)) {
    return { ...item, status: "unavailable", ageDays: null };
  }
  const elapsedMs = args.nowMs - parsedMs;
  const ageDays = Math.max(0, Math.floor(elapsedMs / 86_400_000));
  if (item.kind === "recurring") {
    if (item.id === "watchers") {
      return {
        ...item,
        status: watcherSummary.status,
        ageDays,
        note: `${watcherSummary.fresh}/${watcherSummary.total} fresh · ${watcherSummary.overdue} overdue · ${watcherSummary.stopped} stopped · ${watcherSummary.missing} missing`,
      };
    }
    const status = elapsedMs > item.cadenceDays * 86_400_000 ? "overdue" : "fresh";
    return { ...item, status, ageDays };
  }
  return { ...item, status: "dated_study", ageDays };
});

const counts = {
  total: evaluated.length,
  fresh: evaluated.filter((e) => e.status === "fresh").length,
  overdue: evaluated.filter((e) => e.status === "overdue").length,
  datedStudy: evaluated.filter((e) => e.status === "dated_study").length,
  unavailable: evaluated.filter((e) => e.status === "unavailable").length,
};

const scoreboardInventoryDrift = args.skipScoreboardDiff
  ? null
  : runScoreboardInventoryDiff(pacificIsoDay(args.nowMs));

if (args.json) {
  console.log(
    JSON.stringify(
      { asOf: args.asOf, counts, entries: evaluated, watcherSummary, scoreboardInventoryDrift },
      null,
      2
    )
  );
} else {
  console.log(`Evals freshness check as of ${args.asOf}`);
  console.log(
    `Total: ${counts.total} | Fresh: ${counts.fresh} | Overdue: ${counts.overdue} | Dated study/history: ${counts.datedStudy} | Unavailable: ${counts.unavailable}`
  );
  console.log(
    `Watchers (per-watcher 48h): ${watcherSummary.fresh}/${watcherSummary.total} fresh · ${watcherSummary.overdue} overdue · ${watcherSummary.stopped} stopped · ${watcherSummary.missing} missing`
  );
  console.log("");
  console.log("| Source | Evidence date | Age | Cadence | Status | Issue | Lane |");
  console.log("|---|---|---:|---:|---|---|---|");
  for (const e of evaluated) {
    const age = e.ageDays === null ? "n/a" : `${e.ageDays}d`;
    const cad = e.cadenceDays === null ? "study" : `${e.cadenceDays}d`;
    console.log(`| ${e.label} | ${e.evidenceDate ?? "missing"} | ${age} | ${cad} | ${e.status} | #${e.sourceIssue} | ${e.ownerLane} |`);
  }
  if (scoreboardInventoryDrift) {
    console.log("");
    if (scoreboardInventoryDrift.status === "unavailable") {
      console.log(`Scoreboard inventory diff: unavailable (${scoreboardInventoryDrift.reason})`);
    } else {
      console.log(
        `Scoreboard inventory diff (inventory date ${scoreboardInventoryDrift.inventoryDate}; last test result date ${scoreboardInventoryDrift.lastResultDate}): ${scoreboardInventoryDrift.hasDrift ? "DRIFT" : "MATCH"}`
      );
      console.log(
        `  Families: ${scoreboardInventoryDrift.committedFamilies} -> ${scoreboardInventoryDrift.generatedFamilies} | Registered: ${scoreboardInventoryDrift.committedRegistered} -> ${scoreboardInventoryDrift.generatedRegistered} | Unregistered: ${scoreboardInventoryDrift.committedUnregistered} -> ${scoreboardInventoryDrift.generatedUnregistered}`
      );
      if (scoreboardInventoryDrift.addedFamilies.length) {
        console.log(`  Added families: ${scoreboardInventoryDrift.addedFamilies.join(", ")}`);
      }
      if (scoreboardInventoryDrift.changedFamilies.length) {
        for (const c of scoreboardInventoryDrift.changedFamilies) {
          console.log(
            `  Changed family: ${c.canonical} (${c.committedCases} -> ${c.generatedCases} cases; +${c.addedMembers.length}/-${c.removedMembers.length} members)`
          );
        }
      }
      if (scoreboardInventoryDrift.unrecordedMembers.length) {
        console.log(
          `  Unrecorded members (never counted as pass): ${scoreboardInventoryDrift.unrecordedMembers.map((m) => m.name).join(", ")}`
        );
      }
    }
  }
}

if (
  args.failOnOverdue &&
  (counts.overdue > 0 || counts.unavailable > 0 || scoreboardInventoryDrift?.hasDrift)
) {
  process.exit(1);
}
