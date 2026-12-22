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
import cuRepeatabilityRaw from "@/lib/evals/data/cu-repeatability.json";
import cuScorecardRaw from "@/lib/evals/data/cu-scorecard.json";
import gapTargetsRaw from "@/lib/evals/data/gap-targets.json";
import newKindsExamRaw from "@/lib/evals/data/new-kinds-exam-2026-11.json";
import reviewerResultsRaw from "@/lib/evals/data/reviewer-results-2026-11-06.json";
import reviewerStudyRaw from "@/lib/evals/data/reviewer-study-2026-11-05.json";
import runsRaw from "@/lib/evals/data/runs-2026-11.json";
import scoreboardRaw from "@/lib/evals/data/scoreboard-2026-11-03.json";
import siblingExamRaw from "@/lib/evals/data/sibling-family-exam-2026-11.json";
import watchersRaw from "@/lib/evals/data/watchers-2026-11-06.json";
import fun852Raw from "@/lib/evals/fun852.json";
import { CARD_QUALITY_14_NIGHTS } from "@/lib/evals/cardQuality";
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
      kind: "recurring",
      evidenceDate: asDateString((cuScorecardRaw as { as_of?: unknown }).as_of),
      producer: "CU exam runner",
      cadenceDays: 14,
      sourceIssue: 13898,
      ownerLane: "Builder B",
    },
    {
      id: "cu-repeatability",
      label: "Content Understanding repeatability",
      file: "frontend/lib/evals/data/cu-repeatability.json",
      kind: "recurring",
      evidenceDate: asDateString((cuRepeatabilityRaw as { as_of?: unknown }).as_of),
      producer: "CU exam runner",
      cadenceDays: 14,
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
      label: "Speed 24h GET log sample",
      file: "frontend/lib/evals/speed.ts",
      kind: "recurring",
      evidenceDate: asDateString(SPEED_LOG_SAMPLE.truth.asOf),
      producer: "production GET log sample",
      cadenceDays: 7,
      sourceIssue: 14074,
      ownerLane: "Speed / Ops",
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
  const entries: EvalFreshnessEntry[] = sources.map((src) => {
    const parsedMs = src.evidenceDate ? Date.parse(src.evidenceDate) : NaN;
    if (!src.evidenceDate || Number.isNaN(parsedMs)) {
      return { ...src, status: "unavailable", ageDays: null };
    }
    const ageDays = Math.max(0, Math.floor((nowMs - parsedMs) / 86_400_000));
    if (src.kind === "recurring") {
      if (src.cadenceDays === null || src.cadenceDays <= 0) {
        return { ...src, status: "unavailable", ageDays };
      }
      const status: EvalFreshnessStatus = ageDays > src.cadenceDays ? "overdue" : "fresh";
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
  };
}
