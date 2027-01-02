/**
 * Repeatable freshness registry for every committed `/evals` saved report and
 * static module (Call 572, #14082 / #14083).
 *
 * Evidence dates are read directly from each committed record — never from
 * `new Date()` or build time — so refreshing the page or rebuilding the site
 * can never reset a measurement date. One-time studies stay `dated_study`.
 */

import combinationsRaw from "@/lib/evals/data/combinations-study-2026-12-21.json";
import cuCoverageRaw from "@/lib/evals/data/cu-coverage.json";
import cuFaultLibraryRaw from "@/lib/evals/data/cu-fault-library.json";
import cuRepeatabilityRaw from "@/lib/evals/data/cu-repeatability.json";
import cuScorecardRaw from "@/lib/evals/data/cu-scorecard.json";
import gapTargetsRaw from "@/lib/evals/data/gap-targets.json";
import matchingAuditRaw from "@/lib/evals/data/matching-audit-2026-12-23.json";
import newKindsExamRaw from "@/lib/evals/data/new-kinds-exam-2026-11.json";
import reviewerResultsRaw from "@/lib/evals/data/reviewer-results-2026-11-06.json";
import reviewerStudyRaw from "@/lib/evals/data/reviewer-study-2026-11-05.json";
import runsRaw from "@/lib/evals/data/runs-2026-11.json";
import scoreboardRaw from "@/lib/evals/data/scoreboard-2026-11-03.json";
import siblingExamRaw from "@/lib/evals/data/sibling-family-exam-2026-11.json";
import watchersRaw from "@/lib/evals/data/watchers-2026-11-06.json";
import fun852Raw from "@/lib/evals/fun852.json";
import { CARD_QUALITY_14_NIGHTS } from "@/lib/evals/cardQuality";
import { CHANCE_FAILURES } from "@/lib/evals/chanceFailures";
import { recordedDate } from "@/lib/evals/scoreboard";
import { KALSHI_NBA_COVERAGE } from "@/lib/evals/sourceCoverage";
import { SPEED_LOG_SAMPLE } from "@/lib/evals/speed";

export type EvalFreshnessKind = "recurring" | "dated_study" | "bar_registry" | "history";
export type EvalFreshnessStatus = "fresh" | "overdue" | "dated_study" | "unavailable";

export interface EvalSourceRecord {
  id: string;
  label: string;
  file: string;
  kind: EvalFreshnessKind;
  /** Evidence timestamp or calendar date read from the committed record, or null if unavailable. */
  evidenceDate: string | null;
  /** Producer workflow, script, or lane responsible for refreshing this record. */
  producer: string;
  /** Expected cadence in days for recurring records; null for one-time studies/history. */
  cadenceDays: number | null;
  /** Primary GitHub issue number tracking this source. */
  sourceIssue: number;
  /** Responsible lane when an update is overdue or unavailable. */
  ownerLane: string;
}

export interface EvalFreshnessEntry extends EvalSourceRecord {
  status: EvalFreshnessStatus;
  ageDays: number | null;
}

export interface WatcherFreshnessItem {
  id: string;
  runAt: string | null;
  status: "fresh" | "overdue" | "stopped" | "missing";
}

export interface WatchersFreshnessSummary {
  total: number;
  fresh: number;
  overdue: number;
  stopped: number;
  missing: number;
  watchers: WatcherFreshnessItem[];
  status: "fresh" | "overdue" | "unavailable";
}

export interface EvalFreshnessReport {
  asOf: string;
  entries: EvalFreshnessEntry[];
  counts: {
    total: number;
    fresh: number;
    overdue: number;
    datedStudy: number;
    unavailable: number;
  };
  watcherSummary: WatchersFreshnessSummary;
}

const WATCHER_FRESHNESS_LIMIT_MS = 48 * 3600_000;

/**
 * Evaluate every watcher individually using the exact same elapsed 48-hour
 * boundary as `watcherHealth`, so a partial refresh of one watcher never marks
 * overdue or missing watchers as fresh.
 */
export function evaluateWatchersFreshness(
  raw: unknown,
  now: Date
): WatchersFreshnessSummary {
  const nowMs = now.getTime();
  const list =
    raw && typeof raw === "object" && Array.isArray((raw as { watchers?: unknown }).watchers)
      ? ((raw as { watchers: unknown[] }).watchers)
      : [];
  const items: WatcherFreshnessItem[] = [];
  let fresh = 0;
  let overdue = 0;
  let stopped = 0;
  let missing = 0;

  for (const entry of list) {
    const id = String((entry as { id?: unknown })?.id ?? "unknown");
    const verdict = (entry as { verdict?: { state?: unknown; run_at?: unknown } | null })?.verdict;
    if (!verdict) {
      missing += 1;
      items.push({ id, runAt: null, status: "missing" });
      continue;
    }
    const runAt = asDateString(verdict.run_at);
    if (verdict.state === "red_stopped") {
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

  const status: "fresh" | "overdue" | "unavailable" =
    list.length === 0
      ? "unavailable"
      : overdue > 0 || stopped > 0
      ? "overdue"
      : missing > 0
      ? "unavailable"
      : "fresh";

  return { total: list.length, fresh, overdue, stopped, missing, watchers: items, status };
}

function asDateString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  return Number.isNaN(Date.parse(trimmed)) ? null : trimmed;
}

function latestWatcherRunAt(raw: unknown): string | null {
  if (!raw || typeof raw !== "object") return null;
  const watchers = (raw as { watchers?: unknown }).watchers;
  if (!Array.isArray(watchers)) return null;
  let latest: string | null = null;
  let latestMs = -Infinity;
  for (const item of watchers) {
    const verdict = (item as { verdict?: { run_at?: unknown } | null })?.verdict;
    const runAt = asDateString(verdict?.run_at);
    if (!runAt) continue;
    const ms = Date.parse(runAt);
    if (ms > latestMs) {
      latestMs = ms;
      latest = runAt;
    }
  }
  return latest;
}

function latestRunDate(raw: unknown): string | null {
  if (!raw || typeof raw !== "object") return null;
  const runs = (raw as { runs?: unknown }).runs;
  if (!Array.isArray(runs)) return null;
  let latest: string | null = null;
  let latestMs = -Infinity;
  for (const item of runs) {
    const d = asDateString((item as { date?: unknown })?.date);
    if (!d) continue;
    const ms = Date.parse(d);
    if (ms > latestMs) {
      latestMs = ms;
      latest = d;
    }
  }
  return latest;
}

function funRecordDate(raw: unknown): string | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as {
    current?: { as_of?: unknown } | null;
    baseline?: { as_of?: unknown } | null;
    unscored?: { as_of?: unknown } | null;
  };
  return (
    asDateString(r.current?.as_of) ??
    asDateString(r.unscored?.as_of) ??
    asDateString(r.baseline?.as_of)
  );
}

/** Build the default committed `/evals` source registry (no wall-clock defaults). */
export function buildDefaultEvalSources(): EvalSourceRecord[] {
  const scoreboardDate = asDateString(
    recordedDate(String((scoreboardRaw as { recorded_at_pt?: unknown }).recorded_at_pt ?? ""))
  );
  return [
    {
      id: "watchers",
      label: "12 site watchers",
      file: "frontend/lib/evals/data/watchers-2026-11-06.json",
      kind: "recurring",
      evidenceDate: latestWatcherRunAt(watchersRaw),
      producer: "production Celery beat + GitHub issue sync",
      cadenceDays: 2,
      sourceIssue: 12833,
      ownerLane: "Ops / Builder E",
    },
    {
      id: "scoreboard",
      label: "Test inventory & bite rate",
      file: "frontend/lib/evals/data/scoreboard-2026-11-03.json",
      kind: "recurring",
      evidenceDate: scoreboardDate,
      producer: "offline scoreboard exporter",
      cadenceDays: 7,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "cu-scorecard",
      label: "Content Understanding scorecard",
      file: "frontend/lib/evals/data/cu-scorecard.json",
      kind: "dated_study",
      evidenceDate: asDateString((cuScorecardRaw as { as_of?: unknown }).as_of),
      producer: "CU exam runner",
      cadenceDays: null,
      sourceIssue: 13898,
      ownerLane: "Builder B",
    },
    {
      id: "cu-repeatability",
      label: "Content Understanding repeatability",
      file: "frontend/lib/evals/data/cu-repeatability.json",
      kind: "dated_study",
      evidenceDate: asDateString((cuRepeatabilityRaw as { as_of?: unknown }).as_of),
      producer: "CU exam runner",
      cadenceDays: null,
      sourceIssue: 13898,
      ownerLane: "Builder B",
    },
    {
      id: "cu-coverage",
      label: "Content Understanding coverage",
      file: "frontend/lib/evals/data/cu-coverage.json",
      kind: "recurring",
      evidenceDate: asDateString((cuCoverageRaw as { as_of?: unknown }).as_of),
      producer: "CU coverage check",
      cadenceDays: 7,
      sourceIssue: 13898,
      ownerLane: "Builder B",
    },
    {
      id: "cu-fault-library",
      label: "Content Understanding fault library",
      file: "frontend/lib/evals/data/cu-fault-library.json",
      kind: "dated_study",
      evidenceDate: asDateString((cuFaultLibraryRaw as { as_of?: unknown }).as_of),
      producer: "CI fault library fixture",
      cadenceDays: null,
      sourceIssue: 13901,
      ownerLane: "Builder E",
    },
    {
      id: "source-coverage",
      label: "Kalshi NBA coverage",
      file: "frontend/lib/evals/sourceCoverage.ts",
      kind: "recurring",
      evidenceDate: asDateString(KALSHI_NBA_COVERAGE.truth.asOf),
      producer: "coverage audit script",
      cadenceDays: 7,
      sourceIssue: 14070,
      ownerLane: "Speed / Ops",
    },
    {
      id: "card-quality",
      label: "Card quality 14-night read",
      file: "frontend/lib/evals/cardQuality.ts",
      kind: "recurring",
      evidenceDate: asDateString(CARD_QUALITY_14_NIGHTS.truth.asOf),
      producer: "14-night rating readout",
      cadenceDays: 14,
      sourceIssue: 12619,
      ownerLane: "Speed",
    },
    {
      id: "speed",
      label: "Speed 7-day & 24h GET log read",
      file: "frontend/lib/evals/speed.ts",
      kind: "recurring",
      evidenceDate: asDateString(SPEED_LOG_SAMPLE.truth.asOf),
      producer: "production GET log sample",
      cadenceDays: 7,
      sourceIssue: 14074,
      ownerLane: "Builder E",
    },
    {
      id: "chance-failures",
      label: "Main-branch chance failures",
      file: "frontend/lib/evals/chanceFailures.ts",
      kind: "recurring",
      evidenceDate: asDateString(CHANCE_FAILURES.truth.asOf),
      producer: "backend/scripts/measure_ci_flake_rate.py",
      cadenceDays: 14,
      sourceIssue: 12518,
      ownerLane: "Builder E",
    },
    {
      id: "matching-audit",
      label: "Full matching check",
      file: "frontend/lib/evals/data/matching-audit-2026-12-23.json",
      kind: "recurring",
      evidenceDate: asDateString((matchingAuditRaw as { measured_at?: unknown }).measured_at),
      producer: "backend/scripts/audit_event_matching.py --self-check --json",
      cadenceDays: 14,
      sourceIssue: 12516,
      ownerLane: "Builder E",
    },
    {
      id: "fun-scoreboard",
      label: "Fun scoreboard",
      file: "frontend/lib/evals/fun852.json",
      kind: "recurring",
      evidenceDate: funRecordDate(fun852Raw),
      producer: "blind batch review",
      cadenceDays: 14,
      sourceIssue: 12538,
      ownerLane: "Builder E / Coordinator",
    },
    {
      id: "gap-targets",
      label: "Gap target bar registry",
      file: "frontend/lib/evals/data/gap-targets.json",
      kind: "bar_registry",
      evidenceDate: asDateString((gapTargetsRaw as { as_of?: unknown }).as_of),
      producer: "manual update on ruling",
      cadenceDays: null,
      sourceIssue: 14082,
      ownerLane: "Coordinator",
    },
    {
      id: "reviewer-results",
      label: "AI reviewer results",
      file: "frontend/lib/evals/data/reviewer-results-2026-11-06.json",
      kind: "dated_study",
      evidenceDate: asDateString((reviewerResultsRaw as { as_of?: unknown }).as_of),
      producer: "offline reviewer study",
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "reviewer-study",
      label: "AI reviewer study design",
      file: "frontend/lib/evals/data/reviewer-study-2026-11-05.json",
      kind: "dated_study",
      evidenceDate: asDateString((reviewerStudyRaw as { as_of?: unknown }).as_of),
      producer: "offline reviewer study",
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "combinations-study",
      label: "Combinations study",
      file: "frontend/lib/evals/data/combinations-study-2026-12-21.json",
      kind: "dated_study",
      evidenceDate: asDateString((combinationsRaw as { as_of?: unknown }).as_of),
      producer: "research loop",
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
      producer: "offline exam runner",
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "new-kinds-exam",
      label: "New-kinds exam",
      file: "frontend/lib/evals/data/new-kinds-exam-2026-11.json",
      kind: "dated_study",
      evidenceDate: asDateString((newKindsExamRaw as { date?: unknown }).date),
      producer: "offline exam runner",
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "sibling-family-exam",
      label: "Sibling-family exam",
      file: "frontend/lib/evals/data/sibling-family-exam-2026-11.json",
      kind: "dated_study",
      evidenceDate: asDateString((siblingExamRaw as { as_of?: unknown }).as_of),
      producer: "offline exam runner",
      cadenceDays: null,
      sourceIssue: 14083,
      ownerLane: "Builder E",
    },
    {
      id: "runs-history",
      label: "Timeline run history",
      file: "frontend/lib/evals/data/runs-2026-11.json",
      kind: "history",
      evidenceDate: latestRunDate(runsRaw),
      producer: "manual milestone append",
      cadenceDays: null,
      sourceIssue: 14082,
      ownerLane: "Builder E",
    },
  ];
}

/**
 * Evaluate freshness of every `/evals` record against `now` without mutating
 * any source `evidenceDate`.
 */
export function evaluateEvalsFreshness(
  now: Date,
  sources: readonly EvalSourceRecord[] = buildDefaultEvalSources()
): EvalFreshnessReport {
  const nowMs = now.getTime();
  const watcherSummary = evaluateWatchersFreshness(watchersRaw, now);
  const entries: EvalFreshnessEntry[] = sources.map((src) => {
    const parsedMs = src.evidenceDate ? Date.parse(src.evidenceDate) : NaN;
    if (!src.evidenceDate || Number.isNaN(parsedMs)) {
      return { ...src, status: "unavailable", ageDays: null };
    }
    const elapsedMs = nowMs - parsedMs;
    const ageDays = Math.max(0, Math.floor(elapsedMs / 86_400_000));
    if (src.kind === "recurring") {
      if (src.id === "watchers") {
        return { ...src, status: watcherSummary.status, ageDays };
      }
      if (src.cadenceDays === null || src.cadenceDays <= 0) {
        return { ...src, status: "unavailable", ageDays };
      }
      const status: EvalFreshnessStatus =
        elapsedMs > src.cadenceDays * 86_400_000 ? "overdue" : "fresh";
      return { ...src, status, ageDays };
    }
    return { ...src, status: "dated_study", ageDays };
  });

  const counts = {
    total: entries.length,
    fresh: entries.filter((e) => e.status === "fresh").length,
    overdue: entries.filter((e) => e.status === "overdue").length,
    datedStudy: entries.filter((e) => e.status === "dated_study").length,
    unavailable: entries.filter((e) => e.status === "unavailable").length,
  };

  return {
    asOf: now.toISOString(),
    entries,
    counts,
    watcherSummary,
  };
}

export interface RawScoreboardMember {
  name: string;
  cases?: number | null;
  last_result: { passed: number; failed: number; skipped: number } | null;
}

export interface RawScoreboardFamily {
  canonical: string;
  cases: number;
  members: RawScoreboardMember[];
}

export interface RawScoreboardSnapshot {
  recorded_at_pt: string;
  recorded_source_sha?: string;
  families: RawScoreboardFamily[];
  registry: {
    registered: number;
    grandfathered?: number;
    unregistered: number;
    unregistered_names?: string[];
  };
}

export interface ScoreboardFamilyChange {
  canonical: string;
  committedCases: number;
  generatedCases: number;
  addedMembers: string[];
  removedMembers: string[];
}

export interface ScoreboardUnrecordedMember {
  canonical: string;
  name: string;
  cases: number | null;
}

export interface ScoreboardInventoryDiff {
  /** Date the committed test run was actually recorded (never replaced by inventoryDate). */
  lastResultDate: string | null;
  /** Date this inventory comparison ran. */
  inventoryDate: string;
  committedFamilies: number;
  generatedFamilies: number;
  committedRegistered: number;
  generatedRegistered: number;
  committedUnregistered: number;
  generatedUnregistered: number;
  unregisteredNames: string[];
  addedFamilies: string[];
  removedFamilies: string[];
  changedFamilies: ScoreboardFamilyChange[];
  unrecordedMembers: ScoreboardUnrecordedMember[];
  hasDrift: boolean;
}

/**
 * Compare committed scoreboard JSON against freshly generated offline
 * `scoreboard.py --json` inventory contents without mutating the last run
 * date or counting unrecorded members as passing.
 */
export function compareScoreboardInventory(
  committed: RawScoreboardSnapshot,
  generated: RawScoreboardSnapshot,
  inventoryDate: string
): ScoreboardInventoryDiff {
  const lastResultDate = recordedDate(String(committed.recorded_at_pt ?? ""));
  const comMap = new Map(committed.families.map((f) => [f.canonical, f]));
  const genMap = new Map(generated.families.map((f) => [f.canonical, f]));

  const addedFamilies = generated.families
    .map((f) => f.canonical)
    .filter((c) => !comMap.has(c))
    .sort();
  const removedFamilies = committed.families
    .map((f) => f.canonical)
    .filter((c) => !genMap.has(c))
    .sort();

  const changedFamilies: ScoreboardFamilyChange[] = [];
  for (const genFam of generated.families) {
    const comFam = comMap.get(genFam.canonical);
    if (!comFam) continue;
    const comMembers = new Set(comFam.members.map((m) => m.name));
    const genMembers = new Set(genFam.members.map((m) => m.name));
    const addedMembers = Array.from(genMembers).filter((m) => !comMembers.has(m)).sort();
    const removedMembers = Array.from(comMembers).filter((m) => !genMembers.has(m)).sort();
    if (
      comFam.cases !== genFam.cases ||
      addedMembers.length > 0 ||
      removedMembers.length > 0
    ) {
      changedFamilies.push({
        canonical: genFam.canonical,
        committedCases: comFam.cases,
        generatedCases: genFam.cases,
        addedMembers,
        removedMembers,
      });
    }
  }

  const unrecordedMembers: ScoreboardUnrecordedMember[] = [];
  for (const genFam of generated.families) {
    for (const member of genFam.members) {
      if (member.last_result === null) {
        unrecordedMembers.push({
          canonical: genFam.canonical,
          name: member.name,
          cases: member.cases ?? null,
        });
      }
    }
  }

  const unregisteredNames = [...(generated.registry.unregistered_names ?? [])].sort();
  const hasDrift =
    committed.families.length !== generated.families.length ||
    committed.registry.registered !== generated.registry.registered ||
    committed.registry.unregistered !== generated.registry.unregistered ||
    addedFamilies.length > 0 ||
    removedFamilies.length > 0 ||
    changedFamilies.length > 0;

  return {
    lastResultDate,
    inventoryDate,
    committedFamilies: committed.families.length,
    generatedFamilies: generated.families.length,
    committedRegistered: committed.registry.registered,
    generatedRegistered: generated.registry.registered,
    committedUnregistered: committed.registry.unregistered,
    generatedUnregistered: generated.registry.unregistered,
    unregisteredNames,
    addedFamilies,
    removedFamilies,
    changedFamilies,
    unrecordedMembers,
    hasDrift,
  };
}
