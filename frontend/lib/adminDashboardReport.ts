/**
 * The budget and worker halves of `/api/admin/dashboard`, read field by field.
 *
 * The server reads both from its cache. When that read fails it still answers, with what it
 * has: `{status: "error"}` in the place of the budget counts, or a job row with no health.
 * The page used to do arithmetic on those places, so one missing field took all of it down.
 * Here a field that did not come is null, and null is shown as "no reading", never as zero.
 */

export interface DailyUsage {
  date: string;
  daily_requests: number;
  cumulative: number;
}

export interface DailyByTask {
  date: string;
  poll_odds?: number;
  discover_events?: number;
  poll_futures?: number;
  score_fetch?: number;
  [key: string]: string | number | undefined;
}

export interface TaskMetric {
  /** Missing when the list of jobs itself could not be read. */
  task?: string;
  /** `error`: this job's record could not be read, and nothing else in the row is known. */
  status?: string;
  health?: string;
  successes_24h?: number | null;
  failures_24h?: number | null;
  incompletes_24h?: number | null;
  starts_24h?: number | null;
  last_success_at?: string | null;
  last_duration_ms?: string | null;
}

type Maybe<T> = { [K in keyof T]?: T[K] | null };

/** What the server may send. Any field can be missing. */
export interface QuotaSection {
  current?: Maybe<{ remaining: number; used: number; total: number; pct_used: number; health: string; status: string }> | null;
  budget?: Maybe<{
    total: number;
    days_in_month: number;
    linear_daily_budget: number;
    pace_48h_daily: number;
    projected_eom: number;
    projected_surplus: number;
  }> | null;
  daily_usage?: DailyUsage[] | null;
  daily_by_task?: DailyByTask[] | null;
}

export interface WorkerSection {
  worker_status?: string;
  heartbeat_age_seconds?: number | null;
  overall_health?: string;
  critical_tasks?: string[];
  degraded_tasks?: string[];
  /** The same jobs, each as a plain sentence. An older answer does not have them. */
  critical_words?: string[];
  degraded_words?: string[];
  /** Records nobody could read: how many, and the same as a sentence. */
  unread_count?: number;
  unread_words?: string | null;
  tasks?: TaskMetric[];
}

export interface Budget {
  /** True when both what is used and where the month will end are known. */
  known: boolean;
  health: string | null;
  used: number | null;
  total: number | null;
  pctUsed: number | null;
  projected: number | null;
  surplus: number | null;
  pace: number | null;
  perDay: number | null;
  monthly: number | null;
  daysInMonth: number | null;
  daily: DailyUsage[];
  byTask: DailyByTask[];
}

const number = (value: unknown): number | null =>
  typeof value === "number" && Number.isFinite(value) ? value : null;
const list = <T,>(value: T[] | null | undefined): T[] => (Array.isArray(value) ? value : []);

export function readBudget(quota: QuotaSection | null | undefined): Budget {
  const { current, budget } = quota ?? {};
  const pctUsed = number(current?.pct_used);
  const surplus = number(budget?.projected_surplus);
  return {
    known: pctUsed !== null && surplus !== null,
    health: current?.health ?? null,
    used: number(current?.used),
    total: number(current?.total),
    pctUsed,
    projected: number(budget?.projected_eom),
    surplus,
    pace: number(budget?.pace_48h_daily),
    perDay: number(budget?.linear_daily_budget),
    monthly: number(budget?.total),
    daysInMonth: number(budget?.days_in_month),
    daily: list(quota?.daily_usage),
    byTask: list(quota?.daily_by_task),
  };
}

/** True when this row says only that the job's record could not be read. */
export function isUnread(task: TaskMetric): boolean {
  return task.status === "error" || !task.health;
}

export interface Workers {
  /** `healthy`, `unhealthy`, `unknown` (no check-in saved), `error` (could not be read). */
  status: string | null;
  /** `healthy`, `degraded`, `critical`, `worker_down`, `no_data` or `unknown`. */
  overall: string;
  checkedInSecondsAgo: number | null;
  critical: string[];
  degraded: string[];
  criticalWords?: string[];
  degradedWords?: string[];
  tasks: TaskMetric[];
  /** Said once, in words, when some record could not be read. */
  unread: string | null;
  /** Said when every record was read and none shows a run in the last day. */
  quiet: string | null;
}

export function readWorkers(worker: WorkerSection | null | undefined): Workers {
  const tasks = list(worker?.tasks);
  const unread = tasks.filter(isUnread).length;
  const said = worker?.overall_health ?? "unknown";
  // Rows are kept longer than the day they count, so rows alone are not healthy jobs.
  const overall = said === "healthy" && tasks.length > 0 && !tasks.some((t) => t.health === "healthy") ? "no_data" : said;
  return {
    status: worker?.worker_status ?? null,
    overall,
    checkedInSecondsAgo: number(worker?.heartbeat_age_seconds),
    critical: list(worker?.critical_tasks),
    degraded: list(worker?.degraded_tasks),
    criticalWords: worker?.critical_words,
    degradedWords: worker?.degraded_words,
    tasks,
    unread:
      worker?.unread_words ??
      (unread === 1
        ? "The record for one job could not be read."
        : unread > 1
          ? `The records for ${unread} jobs could not be read.`
          : null),
    quiet:
      overall !== "no_data"
        ? null
        : tasks.length > 0
          ? "No background job has run in the last day."
          : "No job has reported yet.",
  };
}

/** The workers have stopped: they last checked in too long ago, or not at all. */
export const workersDown = (status: string | null | undefined): boolean =>
  Boolean(status) && status !== "healthy" && status !== "error";

/**
 * Plain summary under the Owner dashboard's Worker card (#17067 / #17073).
 * Counts distinct readable tasks that ran (success, failure, incomplete, or start)
 * and omits zero totals when the job list itself could not be read.
 */
export function workerTasksDetail(workers: Workers): string {
  const readable = workers.tasks.filter((t) => !isUnread(t));
  const listUnavailable =
    readable.length === 0 &&
    (Boolean(workers.unread) ||
      workers.status === "error" ||
      workers.overall === "unknown" ||
      workers.tasks.some(isUnread));
  if (listUnavailable) {
    return workers.unread ?? "The list of jobs could not be read.";
  }
  const ran24h = readable.filter(
    (t) =>
      (t.successes_24h ?? 0) > 0 ||
      (t.failures_24h ?? 0) > 0 ||
      (t.incompletes_24h ?? 0) > 0 ||
      (t.starts_24h ?? 0) > 0,
  ).length;
  return [
    `${readable.length} ${readable.length === 1 ? "task" : "tasks"} tracked. ${ran24h} ran in last 24h.`,
    workers.unread,
  ]
    .filter(Boolean)
    .join(" ");
}
