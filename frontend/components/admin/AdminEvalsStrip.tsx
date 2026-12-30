"use client";

import { useMemo, useState } from "react";
import useSWR from "swr";
import { ChevronDown, ExternalLink } from "lucide-react";

import { useEvalsGroupings } from "@/components/evals/useEvalsGroupings";
import { useEvalsSearch } from "@/components/evals/useEvalsSearch";
import { useForwardRecord } from "@/components/evals/useForwardRecord";
import { adminFetchJSON } from "@/lib/adminFetch";
import {
  buildAdminEvalRows,
  type AdminDashboardCoverageInput,
  type AdminEvalRowView,
  type AdminLatencyStatsInput,
  type EvalRowStatus,
  type FunnelSummaryInput,
  type GuessEvalSummaryInput,
} from "@/lib/evals/programRows";
import { loadReviewerResults } from "@/lib/evals/reviewerResults";
import { loadReviewerStudy } from "@/lib/evals/reviewerStudy";
import { loadScoreboard } from "@/lib/evals/scoreboard";
import { loadSiblingFamilyExam } from "@/lib/evals/siblingFamilyExam";
import { loadWatchers } from "@/lib/evals/watchers";

const STATUS_BADGE: Record<EvalRowStatus, string> = {
  met: "bg-accent-live/10 text-accent-live border-accent-live/25",
  missed: "bg-accent-danger/10 text-accent-danger border-accent-danger/30",
  no_bar: "bg-surface-elevated text-text-primary border-surface-border",
  unmeasured: "bg-surface-elevated text-text-secondary border-surface-border",
};

const TONE_DOT: Record<"good" | "warning" | "danger" | "neutral", string> = {
  good: "bg-accent-live",
  warning: "bg-accent-warning",
  danger: "bg-accent-danger",
  neutral: "bg-text-muted",
};

function resolveSwrStatus<T>(
  data: T | null | undefined,
  error: unknown,
  isLoading?: boolean
): "loading" | "ready" | "unavailable" {
  if (error) return "unavailable";
  if (data !== undefined && data !== null) return "ready";
  if (isLoading || data === undefined) return "loading";
  return "unavailable";
}

function useAdminEvalLatency(secret: string) {
  return useSWR<AdminLatencyStatsInput>(
    ["admin-evals-latency", secret],
    () => adminFetchJSON<AdminLatencyStatsInput>("/api/admin/latency-stats?minutes=60", secret),
    { refreshInterval: 300000, shouldRetryOnError: false }
  );
}

export interface AdminEvalsStripProps {
  dashboardData?: AdminDashboardCoverageInput | null;
  dashboardLoading?: boolean;
  dashboardError?: boolean;
  secret: string;
}

export default function AdminEvalsStrip({
  dashboardData,
  dashboardLoading = false,
  dashboardError = false,
  secret,
}: AdminEvalsStripProps) {
  const forward = useForwardRecord();
  const searchGrades = useEvalsSearch();
  const groupingGrades = useEvalsGroupings();

  const {
    data: latencyData,
    error: latencyError,
    isLoading: latencyLoading,
  } = useAdminEvalLatency(secret);

  const {
    data: guessData,
    error: guessError,
    isLoading: guessLoading,
  } = useSWR<GuessEvalSummaryInput>(
    ["admin-evals-guess-summary", secret],
    () => adminFetchJSON<GuessEvalSummaryInput>("/api/guess/admin/eval-summary?days=7", secret),
    { refreshInterval: 300000, shouldRetryOnError: false }
  );

  const staticRecords = useMemo(() => {
    const scoreboard = loadScoreboard();
    const reviewerStudy = loadReviewerStudy();
    const reviewerResults = loadReviewerResults(reviewerStudy);
    const watchers = loadWatchers();
    const siblingExam = loadSiblingFamilyExam();
    return { scoreboard, reviewerStudy, reviewerResults, watchers, siblingExam };
  }, []);

  const dashboardStatus: "loading" | "ready" | "unavailable" = dashboardError
    ? "unavailable"
    : dashboardData
      ? "ready"
      : dashboardLoading
        ? "loading"
        : "unavailable";
  const latencyStatus = resolveSwrStatus(latencyData, latencyError, latencyLoading);
  const guessStatus = resolveSwrStatus(guessData, guessError, guessLoading);

  const rows: AdminEvalRowView[] = useMemo(
    () =>
      buildAdminEvalRows({
        forward:
          forward.status === "ready"
            ? { status: "ready", view: forward.view }
            : { status: forward.status },
        dashboard: dashboardData,
        dashboardStatus,
        latency: latencyData,
        latencyStatus,
        guessSummary: guessData,
        guessStatus,
        scoreboard: staticRecords.scoreboard,
        reviewerResults: staticRecords.reviewerResults,
        reviewerStudy: staticRecords.reviewerStudy,
        watchers: staticRecords.watchers,
        searchGrades,
        groupingGrades,
        siblingExam: staticRecords.siblingExam,
        now: new Date(),
      }),
    [
      forward,
      dashboardData,
      dashboardStatus,
      latencyData,
      latencyStatus,
      searchGrades,
      groupingGrades,
      guessData,
      guessStatus,
      staticRecords,
    ]
  );

  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);
  const measuredTodayCount = rows.filter((r) => r.status !== "unmeasured" && r.measuredToday).length;
  const olderRecordedCount = rows.filter((r) => r.status !== "unmeasured" && !r.measuredToday).length;
  const metCount = rows.filter((r) => r.status === "met").length;
  const missedCount = rows.filter((r) => r.status === "missed").length;
  const noBarCount = rows.filter((r) => r.status === "no_bar").length;

  return (
    <section
      data-testid="admin-evals-strip"
      aria-labelledby="admin-evals-strip-heading"
      className="bg-surface-card rounded-xl border border-surface-border p-4 space-y-3"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 id="admin-evals-strip-heading" className="text-base font-semibold text-text-primary">
            How We Are Doing (Evals)
          </h2>
          <p className="text-xs text-text-secondary">
            {measuredTodayCount} of {rows.length} rows measured today
            {olderRecordedCount > 0 ? `, ${olderRecordedCount} older recorded` : ""} ({metCount} met, {missedCount} missed
            {noBarCount > 0 ? `, ${noBarCount} with no bar set` : ""}). Click any measured row to
            see which group moved it.
          </p>
        </div>
        <a
          href="/evals"
          className="text-xs font-medium text-accent-brand hover:underline inline-flex items-center gap-1"
        >
          Open public /evals
          <ExternalLink className="w-3 h-3" />
        </a>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-xs border-collapse">
          <thead>
            <tr className="border-b border-surface-border text-text-muted">
              <th className="text-left py-2 pr-3 font-medium">Promise</th>
              <th className="text-left py-2 pr-3 font-medium">Bar</th>
              <th className="text-left py-2 pr-3 font-medium">Today</th>
              <th className="text-left py-2 pr-3 font-medium">Status</th>
              <th className="text-left py-2 pr-3 font-medium">Last measured</th>
              <th className="text-left py-2 pr-3 font-medium">Since yesterday</th>
              <th className="text-left py-2 font-medium">Since last week</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const canExpand = row.status !== "unmeasured" && Boolean(row.breakdown);
              const isExpanded = canExpand && expandedRowId === row.id;
              return (
                <RowGroup
                  key={row.id}
                  row={row}
                  canExpand={canExpand}
                  isExpanded={isExpanded}
                  onToggle={() => setExpandedRowId((cur) => (cur === row.id ? null : row.id))}
                />
              );
            })}
          </tbody>
        </table>
      </div>

      <p className="text-[11px] text-text-muted">
        Daily saved-reading history (since yesterday / since last week across all rows) is held for owner approval on #14082.
      </p>

      {guessData?.return_forecast_grades && (
        <div
          className="rounded-lg border border-surface-border bg-surface-elevated/40 p-3 space-y-2"
          data-testid="admin-return-forecast-grades"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-xs font-semibold text-text-primary">
              Chance You&apos;re Back Tomorrow — Morning Grade vs. Plain Rate (#14564)
            </h3>
            <span className="text-[11px] text-text-secondary">
              {guessData.return_forecast_grades.latest_run
                ? `Latest run ${guessData.return_forecast_grades.latest_run.day} (${guessData.return_forecast_grades.latest_run.status}): $${guessData.return_forecast_grades.latest_run.estimated_cost_usd.toFixed(4)} / $${guessData.return_forecast_grades.daily_cap_usd.toFixed(2)} cap`
                : `Cap $${guessData.return_forecast_grades.daily_cap_usd.toFixed(2)}/day`}
            </span>
          </div>
          {typeof guessData.return_forecast_grades.signed_in_players_today === "number" && (
            <p className="text-[11px] text-text-secondary" data-testid="return-forecast-signed-in-count">
              Signed-in players queued to grade today: {guessData.return_forecast_grades.signed_in_players_today}
              {guessData.return_forecast_grades.signed_in_players_today <
              (guessData.return_forecast_grades.small_sample_threshold ?? 20)
                ? " (small sample — handful of signed-in accounts so far)"
                : ""}
            </p>
          )}
          {guessData.return_forecast_grades.model_behind_plain_14d && (
            <p className="text-xs font-semibold text-accent-danger" data-testid="return-forecast-14d-alert">
              Model trails the plain return rate over the trailing 14 graded days.
            </p>
          )}
          {guessData.return_forecast_grades.days.length === 0 ? (
            <p className="text-xs text-text-secondary">No morning return-forecast grades recorded yet.</p>
          ) : (
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="border-b border-surface-border text-text-muted">
                  <th className="py-1 pr-2 text-left font-medium">Day</th>
                  <th className="py-1 pr-2 text-right font-medium">Signed-In Graded</th>
                  <th className="py-1 pr-2 text-right font-medium">Actual</th>
                  <th className="py-1 pr-2 text-right font-medium">Plain Rate</th>
                  <th className="py-1 pr-2 text-right font-medium">Model Brier</th>
                  <th className="py-1 text-right font-medium">Plain Brier</th>
                </tr>
              </thead>
              <tbody>
                {guessData.return_forecast_grades.days.slice(0, 7).map((row) => (
                  <tr key={row.day} className="border-b border-surface-border/60 text-text-primary">
                    <td className="py-1 pr-2 tabular-nums">{row.day}</td>
                    <td className="py-1 pr-2 text-right tabular-nums">
                      {row.n_graded}
                      {row.n_graded < (guessData.return_forecast_grades?.small_sample_threshold ?? 20) && (
                        <span className="ml-1 text-[10px] text-text-secondary">(small sample)</span>
                      )}
                    </td>
                    <td className="py-1 pr-2 text-right tabular-nums">
                      {row.actual_return_rate != null ? `${Math.round(row.actual_return_rate * 100)}%` : "—"}
                    </td>
                    <td className="py-1 pr-2 text-right tabular-nums">
                      {row.plain_rate_pct != null ? `${row.plain_rate_pct}%` : "—"}
                    </td>
                    <td className="py-1 pr-2 text-right tabular-nums">
                      {row.model_brier != null ? row.model_brier.toFixed(3) : "—"}
                    </td>
                    <td className="py-1 text-right tabular-nums">
                      {row.plain_brier != null ? row.plain_brier.toFixed(3) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {guessData.return_forecast_grades.observed_bases && (
            <div className="pt-2 border-t border-surface-border/60" data-testid="admin-return-forecast-bases">
              <div className="text-[11px] font-semibold text-text-secondary mb-1">
                28-day observed Door G bases (n ≥ 100 required on site)
              </div>
              <table className="w-full text-xs border-collapse">
                <thead>
                  <tr className="border-b border-surface-border text-text-muted">
                    <th className="py-1 pr-2 text-left font-medium">Basis</th>
                    <th className="py-1 pr-2 text-right font-medium">Day 1</th>
                    <th className="py-1 pr-2 text-right font-medium">Returned</th>
                    <th className="py-1 pr-2 text-right font-medium">Rate</th>
                    <th className="py-1 text-right font-medium">±Margin</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    "plain",
                    "easy_finished",
                    "all_finished",
                    "self_yes",
                    "self_maybe",
                    "self_no",
                    "ask_reminder",
                    "ask_challenge",
                    "ask_follow",
                    "ask_account",
                  ].map((basisKey) => {
                    const row = guessData.return_forecast_grades?.observed_bases?.[basisKey];
                    if (!row) return null;
                    return (
                      <tr key={basisKey} className="border-b border-surface-border/60 text-text-primary">
                        <td className="py-1 pr-2 font-mono text-[11px]">{basisKey}</td>
                        <td className="py-1 pr-2 text-right tabular-nums">{row.n}</td>
                        <td className="py-1 pr-2 text-right tabular-nums">{row.returned}</td>
                        <td className="py-1 pr-2 text-right tabular-nums">
                          {row.pct !== null ? `${row.pct}%` : "<100"}
                        </td>
                        <td className="py-1 text-right tabular-nums">
                          {row.margin_pct !== null ? `±${row.margin_pct}%` : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

/** Verdict-free 60-minute endpoint sample panel linked from `#pages-open-fast` (#14082, #14074). */
export function AdminLatencySampleSection({ secret }: { secret: string }) {
  const { data, error, isLoading } = useAdminEvalLatency(secret);
  const endpoints = (data?.endpoints ?? []).filter(
    (ep) => !ep.no_samples_in_window && (ep.p95_ms !== null || ep.max_ms !== null)
  );

  return (
    <section
      id="latency-sample"
      data-testid="admin-latency-sample"
      className="bg-surface-card rounded-xl border border-surface-border p-4 space-y-2"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-text-primary">
          60-Minute Endpoint Sample (No Bar Verdict)
        </h3>
        <span className="text-micro text-text-muted">
          In-memory sample; #14074 tracks all reads over 2 seconds across seven nights
        </span>
      </div>
      {isLoading && <p className="text-xs text-text-secondary">loading</p>}
      {Boolean(error) && !isLoading && (
        <p className="text-xs text-accent-danger">could not be read</p>
      )}
      {!isLoading && !error && endpoints.length === 0 && (
        <p className="text-xs text-text-secondary">No sampled reads recorded in this 60-minute window.</p>
      )}
      {endpoints.length > 0 && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
          {endpoints.slice(0, 12).map((ep) => (
            <div
              key={ep.endpoint}
              className="rounded-lg border border-surface-border bg-surface-elevated/40 px-2.5 py-1.5 text-xs"
            >
              <div className="font-medium text-text-primary truncate">{ep.endpoint}</div>
              <div className="text-[11px] text-text-secondary">
                {ep.p95_ms !== null
                  ? `p95 ${Math.round(ep.p95_ms)} ms · p50 ${ep.p50_ms != null ? Math.round(ep.p50_ms) : "—"} ms`
                  : `max ${ep.max_ms != null ? Math.round(ep.max_ms) : "—"} ms (p95 needs 20+)`}{" "}
                ({ep.samples} reads)
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

const FUNNEL_DOOR_LABEL: Record<string, string> = {
  G: "Door G (/guess)",
  S: "Door S (App Cold Open)",
  E: "Door E (Shared Link)",
};

const FUNNEL_STEP_LABEL: Record<string, string> = {
  arrived: "Arrived",
  first_card_answered: "First card",
  easy_finished: "Easy done",
  all_fifteen_finished: "All 15 done",
  market_tap_through: "Market tap",
  first_follow: "First follow",
  reminder_yes: "Reminder yes",
  reminder_no: "Reminder no",
  account_yes: "Account yes",
  account_no: "Account no",
  account_yes_first_pin: "Account yes, first pin",
  account_yes_first_guess_finish: "Account yes, after the game",
  account_yes_discover_like: "Account yes, Discover like",
  account_yes_my_stuff: "Account yes, My Stuff",
  account_no_first_pin: "Account no, first pin",
  account_no_first_guess_finish: "Account no, after the game",
  account_no_discover_like: "Account no, Discover like",
  account_no_my_stuff: "Account no, My Stuff",
  bet_check_yes: "Bet check yes",
  bet_check_no: "Bet check no",
  invite_sent: "Invite sent",
  opened_next_day: "Next day",
  opened_within_week: "Within week",
};

type CampaignShareDenominator = "arrived" | "d1_finishers" | "reminders" | "finishers" | "answers";

const CAMPAIGN_TABLE_COLUMNS: readonly {
  step: string;
  label: string;
  denominator: CampaignShareDenominator;
}[] = [
  { step: "arrived", label: "Arrived", denominator: "arrived" },
  { step: "first_card_answered", label: "First card", denominator: "arrived" },
  { step: "easy_finished", label: "Finished 5", denominator: "arrived" },
  { step: "all_fifteen_finished", label: "Finished 15", denominator: "arrived" },
  { step: "invite_sent", label: "Invite sent", denominator: "arrived" },
  { step: "opened_next_day", label: "Back next day", denominator: "arrived" },
  {
    step: "back_after_all_fifteen_finished",
    label: "Back next day, of day-one finishers",
    denominator: "d1_finishers",
  },
  { step: "opened_within_week", label: "Back in week", denominator: "arrived" },
  { step: "reminder_yes", label: "Reminder yes", denominator: "reminders" },
  { step: "account_yes", label: "Account yes", denominator: "arrived" },
  // The same yes by the moment that asked (#15210). The game's result has no "Not now",
  // so its share is of the people who finished; the others are of those who answered.
  { step: "account_yes_first_guess_finish", label: "Yes after the game, of finishers", denominator: "finishers" },
  { step: "account_yes_first_pin", label: "Yes after a first pin, of answers", denominator: "answers" },
  { step: "account_yes_discover_like", label: "Yes after a Discover like, of answers", denominator: "answers" },
  { step: "account_yes_my_stuff", label: "Yes in My Stuff, of answers", denominator: "answers" },
];

/** `account_no_first_pin` for `account_yes_first_pin`. */
function noStepFor(yesStep: string): string {
  return yesStep.replace("_yes_", "_no_");
}

const CAMPAIGN_SUM_STEPS: readonly string[] = [
  ...CAMPAIGN_TABLE_COLUMNS.map((c) => c.step),
  ...CAMPAIGN_TABLE_COLUMNS.filter((c) => c.denominator === "answers").map((c) => noStepFor(c.step)),
  "d1_all_fifteen_finished",
  "reminder_no",
];

function formatSharePercent(value: number, denominator: number): string {
  if (denominator <= 0) return "—";
  return `${Math.round((value / denominator) * 100)}%`;
}

function campaignColumnDenominator(
  counts: Record<string, number>,
  mode: CampaignShareDenominator,
  step: string
): number {
  if (mode === "answers") return (counts[step] ?? 0) + (counts[noStepFor(step)] ?? 0);
  if (mode === "finishers") return counts.all_fifteen_finished ?? 0;
  if (mode === "d1_finishers") return counts.d1_all_fifteen_finished ?? 0;
  if (mode === "reminders") return (counts.reminder_yes ?? 0) + (counts.reminder_no ?? 0);
  return counts.arrived ?? 0;
}

function formatFunnelRatio(numerator: number, denominator: number): string {
  if (denominator <= 0) return "—";
  return (numerator / denominator).toFixed(2);
}

/** Anonymous daily new-person funnel counts grouped by door and campaign (#14566, #15210, 608: A). */
export function AdminFunnelSummarySection({ secret }: { secret: string }) {
  const [selectedDoor, setSelectedDoor] = useState<string>("all");
  const { data, error, isLoading } = useSWR<FunnelSummaryInput>(
    ["admin-funnel-summary", secret],
    () => adminFetchJSON<FunnelSummaryInput>("/api/admin/funnel-summary?days=7", secret),
    { refreshInterval: 300000, shouldRetryOnError: false }
  );

  const steps = data?.steps ?? [];
  const doors = data?.doors ?? [];
  const campaigns = data?.campaigns ?? [];

  const activeCampaignRows = useMemo(() => {
    const rows: { campaign: string; counts: Record<string, number> }[] = [];
    for (const c of campaigns) {
      const counts = selectedDoor === "all" ? c.totals : c.by_door?.[selectedDoor] ?? {};
      const hasCount = Object.values(counts).some((v) => v > 0);
      if (hasCount) {
        rows.push({ campaign: c.campaign, counts });
      }
    }
    return rows;
  }, [campaigns, selectedDoor]);

  const allCampaignCounts = useMemo(() => {
    const totals: Record<string, number> = {};
    for (const step of CAMPAIGN_SUM_STEPS) {
      totals[step] = activeCampaignRows.reduce(
        (sum, r) => sum + (r.counts[step] ?? 0),
        0
      );
    }
    return totals;
  }, [activeCampaignRows]);

  const inviteCampaignCounts =
    activeCampaignRows.find((r) => r.campaign === "invite")?.counts ?? {};
  const invitesPerFinisher = formatFunnelRatio(
    allCampaignCounts.invite_sent ?? 0,
    allCampaignCounts.all_fifteen_finished ?? 0
  );
  const arrivalsPerInvite = formatFunnelRatio(
    inviteCampaignCounts.arrived ?? 0,
    allCampaignCounts.invite_sent ?? 0
  );
  const newFinishersPerFinisher = formatFunnelRatio(
    inviteCampaignCounts.all_fifteen_finished ?? 0,
    allCampaignCounts.all_fifteen_finished ?? 0
  );

  return (
    <section
      id="new-person-funnel"
      data-testid="admin-funnel-summary"
      className="bg-surface-card rounded-xl border border-surface-border p-4 space-y-3"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-text-primary">
          New-Person Funnel (7d, Anonymous Step Counts)
        </h3>
        <span className="text-micro text-text-muted">
          608: A aggregate counters only · zero user, device, session, card, or IP storage
        </span>
      </div>
      {isLoading && <p className="text-xs text-text-secondary">loading</p>}
      {Boolean(error) && !isLoading && (
        <p className="text-xs text-accent-danger">could not be read</p>
      )}
      {!isLoading && !error && data && !data.available && (
        <p className="text-xs text-text-secondary">
          Funnel counter table pending migration ({data.error ?? "table_missing"}).
        </p>
      )}
      {!isLoading && !error && data?.available && campaigns.length > 0 && (
        <div data-testid="admin-funnel-campaigns" className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-medium text-text-primary">
              By campaign ({data.window_days}d)
            </span>
            <label className="flex items-center gap-1.5 text-xs text-text-primary">
              <span>Door</span>
              <select
                aria-label="Campaign door filter"
                value={selectedDoor}
                onChange={(e) => setSelectedDoor(e.target.value)}
                className="rounded border border-surface-border bg-surface-elevated px-2 py-1 text-xs text-text-primary"
              >
                <option value="all">All doors</option>
                {doors.map((d) => (
                  <option key={d.door} value={d.door}>
                    {FUNNEL_DOOR_LABEL[d.door] ?? `Door ${d.door}`}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {activeCampaignRows.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="w-full text-xs border-collapse text-text-primary">
                <thead>
                  <tr className="border-b border-surface-border text-text-primary">
                    <th className="text-left py-2 pr-2 font-medium align-bottom whitespace-nowrap">
                      Campaign
                    </th>
                    {CAMPAIGN_TABLE_COLUMNS.map((col) => (
                      <th
                        key={col.step}
                        className="text-right py-2 px-1.5 font-medium align-bottom leading-tight max-w-[120px]"
                      >
                        {col.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[
                    ...activeCampaignRows,
                    { campaign: "all", counts: allCampaignCounts },
                  ].map((row) => {
                    const isAll = row.campaign === "all";
                    return (
                      <tr
                        key={row.campaign}
                        data-campaign-row={row.campaign}
                        className={
                          isAll
                            ? "border-t border-surface-border font-semibold bg-surface-elevated/40 text-text-primary"
                            : "border-b border-surface-border/60 text-text-primary"
                        }
                      >
                        <td className="py-1.5 pr-2 font-medium text-text-primary whitespace-nowrap">
                          {row.campaign}
                        </td>
                        {CAMPAIGN_TABLE_COLUMNS.map((col) => {
                          const count = row.counts[col.step] ?? 0;
                          const denominator = campaignColumnDenominator(row.counts, col.denominator, col.step);
                          return (
                            <td
                              key={`${row.campaign}-${col.step}`}
                              className="py-1.5 px-1.5 text-right tabular-nums text-text-primary whitespace-nowrap"
                            >
                              {count.toLocaleString()} ({formatSharePercent(count, denominator)})
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-xs text-text-primary">No campaign counts for this door.</p>
          )}
          <div
            data-testid="admin-funnel-campaign-ratios"
            className="flex flex-wrap gap-x-6 gap-y-1 pt-1 text-xs text-text-primary"
          >
            <span>
              Invites per finisher:{" "}
              <strong className="font-semibold text-text-primary tabular-nums">
                {invitesPerFinisher}
              </strong>
            </span>
            <span>
              Arrivals per invite:{" "}
              <strong className="font-semibold text-text-primary tabular-nums">
                {arrivalsPerInvite}
              </strong>
            </span>
            <span>
              New finishers per finisher:{" "}
              <strong className="font-semibold text-text-primary tabular-nums">
                {newFinishersPerFinisher}
              </strong>
            </span>
          </div>
        </div>
      )}
      {!isLoading && !error && data?.available && doors.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="border-b border-surface-border text-text-muted">
                <th className="text-left py-2 pr-3 font-medium whitespace-nowrap">Step</th>
                {doors.map((d) => (
                  <th key={d.door} className="text-right py-2 px-3 font-medium whitespace-nowrap">
                    {FUNNEL_DOOR_LABEL[d.door] ?? `Door ${d.door}`}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {steps.map((step) => (
                <tr key={step} className="border-b border-surface-border/60">
                  <td className="py-1.5 pr-3 font-medium text-text-primary whitespace-nowrap">
                    {FUNNEL_STEP_LABEL[step] ?? step}
                  </td>
                  {doors.map((d) => (
                    <td
                      key={`${d.door}-${step}`}
                      className="py-1.5 px-3 text-right tabular-nums text-text-secondary"
                    >
                      {(d.totals[step] ?? 0).toLocaleString()}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function RowGroup({
  row,
  canExpand,
  isExpanded,
  onToggle,
}: {
  row: AdminEvalRowView;
  canExpand: boolean;
  isExpanded: boolean;
  onToggle: () => void;
}) {
  return (
    <>
      <tr
        data-eval-row={row.id}
        data-eval-status={row.status}
        className="border-b border-surface-border/60 align-top hover:bg-surface-elevated/30"
      >
        <td className="py-2 pr-3 text-text-primary font-medium min-w-[180px]">
          <div className="flex items-start gap-1.5">
            {canExpand && (
              <button
                type="button"
                aria-expanded={isExpanded}
                aria-label={`Toggle breakdown for ${row.promise}`}
                onClick={onToggle}
                className="mt-0.5 text-text-muted hover:text-text-primary shrink-0"
              >
                <ChevronDown
                  className={`w-3.5 h-3.5 transition-transform ${isExpanded ? "rotate-180" : ""}`}
                />
              </button>
            )}
            <div>
              <span>{row.promise}</span>
              <div className="text-[11px] font-normal text-text-muted mt-0.5 flex flex-wrap items-center gap-2">
                <a
                  href={row.issueUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-accent-brand hover:underline"
                >
                  #{row.issue}
                </a>
                {row.adminSectionHref && (
                  <a href={row.adminSectionHref} className="text-text-secondary hover:underline">
                    {row.adminSectionLabel ?? "Full table below"}
                  </a>
                )}
              </div>
            </div>
          </div>
        </td>
        <td className="py-2 pr-3 text-text-secondary min-w-[150px]">{row.bar}</td>
        <td className="py-2 pr-3 text-text-primary min-w-[180px]">
          {row.status === "unmeasured" ? (
            row.statusLabel === "Not measured yet" ? (
              <span className="text-text-secondary">
                {row.todayText} ·{" "}
                <a
                  href={row.issueUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-accent-brand hover:underline"
                >
                  #{row.issue}
                </a>{" "}
                · {row.expectedDate ? `Expected ${row.expectedLabel}` : row.expectedLabel}
              </span>
            ) : (
              <span className="text-text-secondary">{row.todayText}</span>
            )
          ) : (
            <span>{row.todayText}</span>
          )}
        </td>
        <td className="py-2 pr-3 whitespace-nowrap">
          <span
            className={`inline-flex items-center text-[11px] leading-4 font-semibold uppercase tracking-wide px-1.5 py-0.5 rounded border ${STATUS_BADGE[row.status]}`}
          >
            {row.statusLabel}
          </span>
        </td>
        <td className="py-2 pr-3 text-text-secondary whitespace-nowrap">{row.lastMeasured}</td>
        <td className="py-2 pr-3 text-text-secondary whitespace-nowrap">{row.sincePriorDay}</td>
        <td className="py-2 text-text-secondary whitespace-nowrap">{row.sinceLastWeek}</td>
      </tr>
      {isExpanded && row.breakdown && (
        <tr data-eval-breakdown={row.id} className="bg-surface-elevated/40 border-b border-surface-border">
          <td colSpan={7} className="px-4 py-3 space-y-2">
            <div className="text-xs font-medium text-text-primary">{row.breakdown.summary}</div>
            <ul className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {row.breakdown.items.map((item) => (
                <li
                  key={item.label}
                  className="rounded-lg border border-surface-border bg-surface-card px-2.5 py-1.5 flex items-start gap-2"
                >
                  <span
                    className={`w-2 h-2 rounded-full mt-1 shrink-0 ${TONE_DOT[item.tone ?? "neutral"]}`}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-medium text-text-primary">{item.label}</div>
                    <div className="text-[11px] text-text-secondary">{item.value}</div>
                    {item.note && <div className="text-[11px] text-text-muted">{item.note}</div>}
                  </div>
                </li>
              ))}
            </ul>
            {row.breakdown.footnote && (
              <p className="text-[11px] text-text-muted">{row.breakdown.footnote}</p>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
