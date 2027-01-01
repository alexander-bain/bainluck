"use client";

import React from "react";

import DailyFunnelCreativeTable, { type DailyFunnelCreativeRow } from "./DailyFunnelCreativeTable";

export interface DailyFunnelStepCounts {
  landing: number;
  /** First tap on a card 1 answer, before Lock in. A server from before this step leaves it out. */
  card_1_tap?: number;
  card_1: number;
  /** Card 2 answer locked in. Older days/servers leave it out (treated as 0). */
  card_2?: number;
  card_5: number;
  /** Five-card checkpoint result shown to paid-ad visitors. */
  five_card_result?: number | null;
  /** Card 6 locked in on a visit that reached the five-card checkpoint result. */
  five_card_continue?: number | null;
  /** Single-card share sent from the five-card checkpoint result. */
  five_card_share?: number | null;
  /** Card 6 answer locked in (first card of Round 2). */
  card_6?: number | null;
  card_10: number;
  card_15_finish: number;
  board_posted: number;
  /** Completed share or link copy from Daily results, separate from board_posted. */
  share?: number;
  /** Single highlight card shared from the 15-card results screen (null until wired). */
  results_card_share?: number | null;
  /** Card 1 sent to a friend on its own. */
  question_share?: number;
  /** The "Get the app" line under the five-card score came on screen (Apple devices only). */
  five_card_app_seen?: number;
  /** A tap on that line. Not an install: App Store Connect counts those. */
  five_card_app_tap?: number;
  /** "Remind me tomorrow" under the five-card score came on screen (Android, and Instagram on an iPhone). */
  five_card_remind_seen?: number;
  /** A tap on that line. It does not say the calendar note was saved. */
  five_card_remind_tap?: number;
}

export interface DailyFunnelConversionRates {
  landing_to_card_1_tap?: number | null;
  landing_to_card_1: number | null;
  card_1_to_card_2?: number | null;
  card_2_to_card_5?: number | null;
  card_1_to_card_5: number | null;
  card_5_to_card_10: number | null;
  card_10_to_finish: number | null;
  finish_to_board: number | null;
  finish_to_share?: number | null;
  landing_to_finish: number | null;
  landing_to_board: number | null;
  landing_to_share?: number | null;
}

export interface DailyFunnelDropoffTransition {
  from_step: keyof DailyFunnelStepCounts;
  to_step: keyof DailyFunnelStepCounts;
  from_count: number;
  to_count: number;
  drop_count: number;
  retain_pct: number | null;
  drop_pct: number | null;
  available?: boolean;
  measured_days?: number;
  excluded_days?: number;
}

export interface DailyFunnelPerCardDropoff {
  steps: Array<keyof DailyFunnelStepCounts>;
  transitions: DailyFunnelDropoffTransition[];
  biggest_drop: DailyFunnelDropoffTransition | null;
  comparison_scope?: "common_window" | "available_pairs" | "aggregate";
  measured_days?: number;
  excluded_days?: number;
  has_unmeasured_days?: boolean;
  tracked_days?: string[];
  untracked_days?: string[];
}

export interface DailyFunnelCheckpointBridge {
  stage_1_five_card: {
    five_card_completion_rate: number | null;
    round_2_continuation_from_five_card_result: number | null;
    round_2_continuation_from_card_5: number | null;
    round_2_survival_rate: number | null;
    five_card_share_rate: number | null;
    measured_days: number;
  };
  stage_2_fifteen_card: {
    full_finish_from_card_5: number | null;
    full_finish_from_card_6: number | null;
    results_total_share_rate: number | null;
    measured_days: number;
  };
}

export interface DailyFunnelCampaignRow {
  utm_source: string;
  utm_medium: string;
  utm_campaign: string;
  utm_content: string;
  device_class: string;
  counts: DailyFunnelStepCounts;
  tracked_steps?: Array<keyof DailyFunnelStepCounts>;
  rates: DailyFunnelConversionRates;
  checkpoint_bridge?: DailyFunnelCheckpointBridge;
}

export interface DailyFunnelDayRow {
  day_pt: string;
  counts: DailyFunnelStepCounts;
  capped: boolean;
  tracked_steps?: Array<keyof DailyFunnelStepCounts>;
  checkpoint_bridge?: DailyFunnelCheckpointBridge;
}

export interface DailyFunnelUtmData {
  window_days: number;
  start_day: string;
  end_day: string;
  summary_totals: DailyFunnelStepCounts;
  tracked_steps?: Array<keyof DailyFunnelStepCounts>;
  conversion_rates: DailyFunnelConversionRates;
  checkpoint_bridge?: DailyFunnelCheckpointBridge;
  per_card_dropoff?: DailyFunnelPerCardDropoff;
  rows: DailyFunnelCampaignRow[];
  /** One row for each ad, all devices together (#15273). A server from before it leaves it out. */
  creatives?: DailyFunnelCreativeRow[];
  /** The first whole Pacific day on the paid flow as it is now. */
  paid_flow_since?: string;
  /** How many days of this window are from before that day. */
  days_before_paid_flow?: number;
  /** The Pacific day the score screen stopped offering a friend link. Its share stops before it. */
  five_card_share_ended?: string;
  /** The choices this answer was made for. A server from before it leaves it out. */
  applied?: {
    days: number;
    utm_source: string | null;
    utm_campaign: string | null;
    utm_content: string | null;
    device_class: string | null;
  };
  by_day: DailyFunnelDayRow[];
  filters: {
    utm_sources: string[];
    utm_campaigns: string[];
    /** The paid ads (`utm_content`) of the source and campaign chosen. */
    utm_contents?: string[];
    device_classes: string[];
  };
  capped_days: string[];
  max_distinct_keys_per_day: number;
}

/**
 * The first whole Pacific day on the paid flow as it is now; the server says the same
 * (#16866 and #16872 on Dec 28, #16895 early on Dec 29, #17055 on Dec 31).
 */
export const PAID_FLOW_SINCE = "2027-01-01";

/** The server reads at most this many days. */
export const DAILY_FUNNEL_MAX_DAYS = 30;

const WINDOW_PRESETS: ReadonlyArray<{ days: number; label: string }> = [
  { days: 1, label: "Today (PT)" },
  { days: 7, label: "Last 7 PT days" },
  { days: 14, label: "Last 14 PT days" },
];

/** Today's date in Pacific Time, as YYYY-MM-DD. */
export function pacificToday(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);
  const part = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

/**
 * How many days back the window must reach to start on `since` and end on `today`, both
 * YYYY-MM-DD. Null when `since` is still to come, or farther back than the server reads.
 */
export function daysSince(since: string, today: string): number | null {
  const from = Date.parse(`${since}T00:00:00Z`);
  const to = Date.parse(`${today}T00:00:00Z`);
  if (!Number.isFinite(from) || !Number.isFinite(to)) return null;
  const days = Math.round((to - from) / 86_400_000) + 1;
  return days >= 1 && days <= DAILY_FUNNEL_MAX_DAYS ? days : null;
}

function monthDay(day: string): string {
  const [, month, date] = day.split("-").map(Number);
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return month >= 1 && month <= 12 && date ? `${names[month - 1]} ${date}` : day;
}

export interface DailyFunnelUtmCardProps {
  data: DailyFunnelUtmData | undefined;
  loading: boolean;
  error: Error | undefined;
  days: number;
  onDaysChange: (days: number) => void;
  utmSource: string;
  onUtmSourceChange: (value: string) => void;
  utmCampaign: string;
  onUtmCampaignChange: (value: string) => void;
  deviceClass: string;
  onDeviceClassChange: (value: string) => void;
  /** One ad (`utm_content`). Left out, the card offers no choice of ad. */
  utmContent?: string;
  onUtmContentChange?: (value: string) => void;
  /** For tests: the Pacific day to count "since" from. */
  todayPt?: string;
}

const STEP_META: ReadonlyArray<{
  key: keyof DailyFunnelStepCounts;
  label: string;
  shortLabel: string;
  fromPrevKey?: keyof DailyFunnelConversionRates;
}> = [
  { key: "landing", label: "Landing", shortLabel: "Land" },
  { key: "card_1_tap", label: "Card 1 Tap", shortLabel: "Tap", fromPrevKey: "landing_to_card_1_tap" },
  { key: "card_1", label: "Card 1", shortLabel: "C1", fromPrevKey: "landing_to_card_1" },
  { key: "card_2", label: "Card 2", shortLabel: "C2", fromPrevKey: "card_1_to_card_2" },
  { key: "card_5", label: "Card 5", shortLabel: "C5", fromPrevKey: "card_2_to_card_5" },
  { key: "five_card_continue", label: "5-Card Continue", shortLabel: "5C cont." },
  { key: "card_6", label: "Card 6", shortLabel: "C6" },
  { key: "card_10", label: "Card 10", shortLabel: "C10", fromPrevKey: "card_5_to_card_10" },
  {
    key: "card_15_finish",
    label: "Card 15 Finish",
    shortLabel: "Finish",
    fromPrevKey: "card_10_to_finish",
  },
  {
    key: "board_posted",
    label: "Board Posted",
    shortLabel: "Board",
    fromPrevKey: "finish_to_board",
  },
  {
    key: "share",
    label: "Share",
    shortLabel: "Share",
    fromPrevKey: "finish_to_share",
  },
  { key: "results_card_share", label: "Results Card Share", shortLabel: "Card sh." },
  { key: "question_share", label: "Question Sent", shortLabel: "Ask" },
  { key: "five_card_app_seen", label: "App Line Seen", shortLabel: "App seen" },
  { key: "five_card_app_tap", label: "App Line Tap", shortLabel: "App tap" },
  { key: "five_card_remind_seen", label: "Reminder Seen", shortLabel: "Remind seen" },
  { key: "five_card_remind_tap", label: "Reminder Tap", shortLabel: "Remind tap" },
];

const PER_CARD_SEQUENCE: ReadonlyArray<keyof DailyFunnelStepCounts> = [
  "card_1",
  "card_2",
  "card_5",
  "card_10",
  "card_15_finish",
  "share",
];

const DROPOFF_STEP_LABEL: Record<string, string> = {
  card_1: "Card 1",
  card_2: "Card 2",
  card_5: "Card 5",
  card_10: "Card 10",
  card_15_finish: "Card 15",
  share: "Share",
};

function trackedStepsForDayRow(row: DailyFunnelDayRow): Set<keyof DailyFunnelStepCounts> {
  if (Array.isArray(row.tracked_steps)) {
    return new Set(row.tracked_steps);
  }
  const present = new Set<keyof DailyFunnelStepCounts>();
  for (const key of PER_CARD_SEQUENCE) {
    if (
      Object.prototype.hasOwnProperty.call(row.counts, key) &&
      typeof row.counts[key] === "number"
    ) {
      present.add(key);
    }
  }
  return present;
}

function makeTransition(
  fromStep: keyof DailyFunnelStepCounts,
  toStep: keyof DailyFunnelStepCounts,
  fromCount: number,
  toCount: number,
  opts: { available: boolean; measuredDays: number; excludedDays: number },
): DailyFunnelDropoffTransition {
  if (!opts.available) {
    return {
      from_step: fromStep,
      to_step: toStep,
      from_count: 0,
      to_count: 0,
      drop_count: 0,
      retain_pct: null,
      drop_pct: null,
      available: false,
      measured_days: 0,
      excluded_days: opts.excludedDays,
    };
  }
  const dropCount = fromCount > 0 ? Math.max(0, fromCount - toCount) : 0;
  const retainPct =
    fromCount > 0 ? Math.round((toCount / fromCount) * 1000) / 10 : null;
  const dropPct =
    fromCount > 0
      ? Math.round(Math.max(0, ((fromCount - toCount) / fromCount) * 1000)) / 10
      : null;
  return {
    from_step: fromStep,
    to_step: toStep,
    from_count: fromCount,
    to_count: toCount,
    drop_count: dropCount,
    retain_pct: retainPct,
    drop_pct: dropPct,
    available: true,
    measured_days: opts.measuredDays,
    excluded_days: opts.excludedDays,
  };
}

function pickBiggestDrop(
  transitions: DailyFunnelDropoffTransition[],
): DailyFunnelDropoffTransition | null {
  let biggestDrop: DailyFunnelDropoffTransition | null = null;
  for (const entry of transitions) {
    if (entry.available === false) continue;
    const dropPct = entry.drop_pct;
    if (
      dropPct !== null &&
      dropPct > 0 &&
      (biggestDrop === null ||
        dropPct > (biggestDrop.drop_pct ?? 0) ||
        (dropPct === biggestDrop.drop_pct && entry.drop_count > biggestDrop.drop_count))
    ) {
      biggestDrop = entry;
    }
  }
  return biggestDrop;
}

function computeLocalPerCardDropoff(
  data: DailyFunnelUtmData,
): DailyFunnelPerCardDropoff {
  const dayRecords = (data.by_day ?? []).map((row) => ({
    day_pt: row.day_pt,
    counts: row.counts,
    tracked: trackedStepsForDayRow(row),
  }));

  if (dayRecords.length === 0) {
    const totals = data.summary_totals;
    const hasAllKeys = PER_CARD_SEQUENCE.every(
      (s) =>
        Object.prototype.hasOwnProperty.call(totals, s) &&
        typeof totals[s] === "number",
    );
    const transitions: DailyFunnelDropoffTransition[] = [];
    for (let i = 0; i < PER_CARD_SEQUENCE.length - 1; i += 1) {
      const fromStep = PER_CARD_SEQUENCE[i];
      const toStep = PER_CARD_SEQUENCE[i + 1];
      const available =
        Object.prototype.hasOwnProperty.call(totals, fromStep) &&
        typeof totals[fromStep] === "number" &&
        Object.prototype.hasOwnProperty.call(totals, toStep) &&
        typeof totals[toStep] === "number";
      transitions.push(
        makeTransition(
          fromStep,
          toStep,
          Math.max(0, totals[fromStep] ?? 0),
          Math.max(0, totals[toStep] ?? 0),
          {
            available,
            measuredDays: available ? 1 : 0,
            excludedDays: 0,
          },
        ),
      );
    }
    return {
      steps: [...PER_CARD_SEQUENCE],
      transitions,
      biggest_drop: pickBiggestDrop(transitions),
      comparison_scope: hasAllKeys ? "aggregate" : "available_pairs",
      measured_days: 0,
      excluded_days: 0,
      has_unmeasured_days: !hasAllKeys,
      tracked_days: [],
      untracked_days: [],
    };
  }

  const dataDays = dayRecords.filter((rec) =>
    PER_CARD_SEQUENCE.some((s) => Math.max(0, rec.counts[s] ?? 0) > 0),
  );
  const commonDays = dayRecords.filter((rec) =>
    PER_CARD_SEQUENCE.every((s) => rec.tracked.has(s)),
  );
  const commonDataDays = dataDays.filter((rec) =>
    PER_CARD_SEQUENCE.every((s) => rec.tracked.has(s)),
  );
  const untrackedDataDays = dataDays.filter(
    (rec) => !PER_CARD_SEQUENCE.every((s) => rec.tracked.has(s)),
  );

  const transitions: DailyFunnelDropoffTransition[] = [];
  if (commonDays.length > 0) {
    for (let i = 0; i < PER_CARD_SEQUENCE.length - 1; i += 1) {
      const fromStep = PER_CARD_SEQUENCE[i];
      const toStep = PER_CARD_SEQUENCE[i + 1];
      const fromCount = commonDays.reduce(
        (sum, rec) => sum + Math.max(0, rec.counts[fromStep] ?? 0),
        0,
      );
      const toCount = commonDays.reduce(
        (sum, rec) => sum + Math.max(0, rec.counts[toStep] ?? 0),
        0,
      );
      transitions.push(
        makeTransition(fromStep, toStep, fromCount, toCount, {
          available: true,
          measuredDays: commonDataDays.length,
          excludedDays: untrackedDataDays.length,
        }),
      );
    }
    return {
      steps: [...PER_CARD_SEQUENCE],
      transitions,
      biggest_drop: pickBiggestDrop(transitions),
      comparison_scope: "common_window",
      measured_days: commonDataDays.length,
      excluded_days: untrackedDataDays.length,
      has_unmeasured_days: untrackedDataDays.length > 0,
      tracked_days: commonDataDays.map((r) => r.day_pt).sort(),
      untracked_days: untrackedDataDays.map((r) => r.day_pt).sort(),
    };
  }

  for (let i = 0; i < PER_CARD_SEQUENCE.length - 1; i += 1) {
    const fromStep = PER_CARD_SEQUENCE[i];
    const toStep = PER_CARD_SEQUENCE[i + 1];
    const pairDays = dayRecords.filter(
      (rec) => rec.tracked.has(fromStep) && rec.tracked.has(toStep),
    );
    const pairDataDays = pairDays.filter(
      (rec) =>
        Math.max(0, rec.counts[fromStep] ?? 0) > 0 ||
        Math.max(0, rec.counts[toStep] ?? 0) > 0,
    );
    const pairExcluded = dataDays.filter(
      (rec) => !(rec.tracked.has(fromStep) && rec.tracked.has(toStep)),
    );
    if (pairDays.length === 0) {
      transitions.push(
        makeTransition(fromStep, toStep, 0, 0, {
          available: false,
          measuredDays: 0,
          excludedDays: pairExcluded.length,
        }),
      );
      continue;
    }
    const fromCount = pairDays.reduce(
      (sum, rec) => sum + Math.max(0, rec.counts[fromStep] ?? 0),
      0,
    );
    const toCount = pairDays.reduce(
      (sum, rec) => sum + Math.max(0, rec.counts[toStep] ?? 0),
      0,
    );
    transitions.push(
      makeTransition(fromStep, toStep, fromCount, toCount, {
        available: true,
        measuredDays: pairDataDays.length,
        excludedDays: pairExcluded.length,
      }),
    );
  }
  return {
    steps: [...PER_CARD_SEQUENCE],
    transitions,
    biggest_drop: pickBiggestDrop(transitions),
    comparison_scope: "available_pairs",
    measured_days: 0,
    excluded_days: untrackedDataDays.length,
    has_unmeasured_days: untrackedDataDays.length > 0,
    tracked_days: [],
    untracked_days: untrackedDataDays.map((r) => r.day_pt).sort(),
  };
}

function stepLabel(step: string): string {
  return DROPOFF_STEP_LABEL[step] ?? step;
}

function formatPct(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return `${value.toFixed(1)}%`;
}

/**
 * Format a raw funnel count while distinguishing untracked/unwired cells ("n/a")
 * from genuinely measured zeros ("0"). When an older server omits `tracked_steps`,
 * fall back to displaying explicit numeric counts (with `null` still shown as "n/a").
 */
function formatRawStepCount(
  counts: DailyFunnelStepCounts,
  key: keyof DailyFunnelStepCounts,
  trackedSteps?: ReadonlyArray<keyof DailyFunnelStepCounts>,
): { text: string; tracked: boolean; numeric: number } {
  const raw = counts[key];
  if (raw === null) {
    return { text: "n/a", tracked: false, numeric: 0 };
  }
  const numeric = typeof raw === "number" && Number.isFinite(raw) ? raw : 0;
  if (Array.isArray(trackedSteps) && !trackedSteps.includes(key) && numeric === 0) {
    return { text: "n/a", tracked: false, numeric: 0 };
  }
  return { text: numeric.toLocaleString(), tracked: true, numeric };
}

export default function DailyFunnelUtmCard({
  data,
  loading,
  error,
  days,
  onDaysChange,
  utmSource,
  onUtmSourceChange,
  utmCampaign,
  onUtmCampaignChange,
  deviceClass,
  onDeviceClassChange,
  utmContent = "",
  onUtmContentChange,
  todayPt,
}: DailyFunnelUtmCardProps) {
  const paidFlowSince = data?.paid_flow_since ?? PAID_FLOW_SINCE;
  const sinceDays = daysSince(paidFlowSince, todayPt ?? pacificToday());
  const sinceIsItsOwnChoice = sinceDays !== null && !WINDOW_PRESETS.some((preset) => preset.days === sinceDays);
  const windowIsListed = WINDOW_PRESETS.some((preset) => preset.days === days) || (sinceIsItsOwnChoice && days === sinceDays);
  const olderDays = data?.days_before_paid_flow ?? 0;
  const contents = data?.filters.utm_contents ?? [];
  // What the numbers on the card are for. While a new choice loads, the page keeps showing the
  // answer before it, so the labels follow the answer's own choices, never the ones just made.
  const applied = data?.applied;
  const shown = applied
    ? {
        days: applied.days,
        source: applied.utm_source ?? "",
        campaign: applied.utm_campaign ?? "",
        content: applied.utm_content ?? "",
        device: applied.device_class ?? "",
      }
    : { days, source: utmSource, campaign: utmCampaign, content: utmContent, device: deviceClass };
  // The answer on the card is not yet the one asked for. An older server does not say what its
  // answer was for, so any answer still loading counts.
  const waitingForChoice = Boolean(
    data &&
      (applied
        ? shown.days !== days ||
          shown.source !== utmSource ||
          shown.campaign !== utmCampaign ||
          shown.content !== utmContent ||
          shown.device !== deviceClass
        : loading),
  );
  // An older server's answer that is still on the card while another loads: what it was made
  // for is not known, and the card does not guess. It is called the earlier answer, no more.
  const scopeUnknown = waitingForChoice && !applied;
  // The choices behind the numbers, in the card's own words: said back where they match nothing.
  const scope = scopeUnknown ? [] : [
    shown.source && `source ${shown.source}`,
    shown.campaign && `campaign ${shown.campaign}`,
    shown.content && `ad ${shown.content}`,
    shown.device && `${shown.device} only`,
  ].filter((part): part is string => Boolean(part));
  const totals: DailyFunnelStepCounts = data?.summary_totals ?? {
    landing: 0,
    card_1: 0,
    card_2: 0,
    card_5: 0,
    card_10: 0,
    card_15_finish: 0,
    board_posted: 0,
    share: 0,
  };
  const maxStep = Math.max(
    totals.landing,
    totals.card_1_tap ?? 0,
    totals.card_1,
    totals.card_2 ?? 0,
    totals.card_5,
    totals.card_10,
    totals.card_15_finish,
    totals.board_posted,
    totals.share ?? 0,
    1,
  );
  const perCardDropoff = data
    ? (data.per_card_dropoff ?? computeLocalPerCardDropoff(data))
    : null;
  const biggestDrop = perCardDropoff?.biggest_drop ?? null;
  const hasUnavailableTransitions = Boolean(
    perCardDropoff?.transitions.some((t) => t.available === false),
  );
  const excludedDays = perCardDropoff?.excluded_days ?? 0;
  const showUnmeasuredWarning = Boolean(
    perCardDropoff?.has_unmeasured_days ||
      excludedDays > 0 ||
      hasUnavailableTransitions,
  );
  const sources = data?.filters.utm_sources ?? [];
  const campaigns = data?.filters.utm_campaigns ?? [];
  const devices = data?.filters.device_classes ?? ["mobile", "tablet", "desktop", "unknown"];

  return (
    <section
      data-testid="daily-funnel-utm-card"
      className="min-w-0 max-w-full overflow-hidden rounded-xl border border-surface-border bg-surface-card p-4 sm:p-5 space-y-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-base font-bold tracking-tight text-text-primary">
            Daily Challenge Funnel (Cookieless UTM)
          </h3>
          <p className="mt-0.5 text-xs text-text-secondary-strong">
            Aggregate event counts only · Step ratios compare event totals, not unique visitors (returning tabs add a landing) · No cookies, IDs, IPs, or user agents · Pacific Time
          </p>
        </div>
        {data && data.capped_days.length > 0 && (
          <span className="rounded-full bg-surface-elevated px-2.5 py-1 text-[11px] font-semibold text-kit-warn">
            Key cap reached ({data.max_distinct_keys_per_day}/day) on {data.capped_days.length}d
          </span>
        )}
      </div>

      {/* Filters */}
      <div className={`grid grid-cols-2 gap-2 ${onUtmContentChange ? "sm:grid-cols-5" : "sm:grid-cols-4"}`}>
        <label className="flex min-w-0 flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Window
          <select
            aria-label="Daily funnel window"
            value={String(days)}
            onChange={(e) => onDaysChange(Number(e.target.value))}
            className="min-h-[40px] w-full min-w-0 rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            {WINDOW_PRESETS.map((preset) => (
              <option key={preset.days} value={String(preset.days)}>
                {preset.label}
              </option>
            ))}
            {sinceIsItsOwnChoice && sinceDays !== null && (
              <option value={String(sinceDays)}>Since {monthDay(paidFlowSince)} (paid flow as now)</option>
            )}
            {!windowIsListed && <option value={String(days)}>Last {days} PT days</option>}
          </select>
        </label>
        <label className="flex min-w-0 flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Source
          <select
            aria-label="Filter by utm_source"
            value={utmSource}
            onChange={(e) => onUtmSourceChange(e.target.value)}
            className="min-h-[40px] w-full min-w-0 rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            <option value="">All sources</option>
            {/* A choice with nothing in this window still shows, so it cannot narrow the card unseen. */}
            {utmSource && !sources.includes(utmSource) && <option value={utmSource}>{utmSource}</option>}
            {sources.map((src) => (
              <option key={src} value={src}>
                {src}
              </option>
            ))}
          </select>
        </label>
        <label className="flex min-w-0 flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Campaign
          <select
            aria-label="Filter by utm_campaign"
            value={utmCampaign}
            onChange={(e) => onUtmCampaignChange(e.target.value)}
            className="min-h-[40px] w-full min-w-0 rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            <option value="">All campaigns</option>
            {utmCampaign && !campaigns.includes(utmCampaign) && <option value={utmCampaign}>{utmCampaign}</option>}
            {campaigns.map((camp) => (
              <option key={camp} value={camp}>
                {camp}
              </option>
            ))}
          </select>
        </label>
        {onUtmContentChange && (
          <label className="flex min-w-0 flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
            Ad (paid links)
            <select
              aria-label="Filter by utm_content"
              value={utmContent}
              onChange={(e) => onUtmContentChange(e.target.value)}
              className="min-h-[40px] w-full min-w-0 rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
            >
              <option value="">All traffic</option>
              {utmContent && !contents.includes(utmContent) && <option value={utmContent}>{utmContent}</option>}
              {contents.map((content) => (
                <option key={content} value={content}>
                  {content}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="flex min-w-0 flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Device
          <select
            aria-label="Filter by device class"
            value={deviceClass}
            onChange={(e) => onDeviceClassChange(e.target.value)}
            className="min-h-[40px] w-full min-w-0 rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            <option value="">All devices</option>
            {deviceClass && !devices.includes(deviceClass) && <option value={deviceClass}>{deviceClass}</option>}
            {devices.map((dev) => (
              <option key={dev} value={dev}>
                {dev}
              </option>
            ))}
          </select>
        </label>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-accent-danger/40 bg-surface-elevated px-3 py-2 text-xs font-medium text-accent-danger"
        >
          Could not load cookieless Daily funnel: {error.message}
        </div>
      )}

      {waitingForChoice && !error && (
        <p
          data-testid="daily-funnel-waiting-for-choice"
          role="status"
          className="rounded-lg border border-kit-warn/40 bg-surface-elevated px-2.5 py-1.5 text-[11px] font-semibold text-text-secondary-strong"
        >
          {scopeUnknown
            ? "Loading your new choice. The numbers below are from the choice before it."
            : `Loading your new choice. The numbers below are still for ${[
                shown.days === 1 ? "today" : `the last ${shown.days} PT days`,
                ...(scope.length > 0 ? scope : ["all traffic"]),
              ].join(" · ")}.`}
        </p>
      )}

      {loading && !data && (
        <div className="py-4 text-xs text-text-secondary">
          Loading cookieless Daily funnel counts…
        </div>
      )}

      {!error && data && olderDays > 0 && (
        <p
          data-testid="daily-funnel-older-flow-note"
          role="note"
          className="rounded-lg border border-kit-warn/40 bg-surface-elevated px-2.5 py-1.5 text-[11px] text-text-secondary-strong"
        >
          {olderDays === 1 ? "1 day" : `${olderDays} days`} of this window {olderDays === 1 ? "is" : "are"} from before{" "}
          {monthDay(paidFlowSince)} PT, when what a paid visitor sees last changed. Ads compared across that day are
          not on the same flow.
          {sinceDays !== null && ` Choose a window of ${sinceDays} ${sinceDays === 1 ? "day" : "days"} or fewer to leave those days out.`}
        </p>
      )}

      {!error && data && (
        <>
          {/* Per-Card Drop-Off view (#15273) */}
          <div
            data-testid="daily-funnel-per-card-dropoff"
            className="rounded-xl border border-surface-border bg-surface-elevated p-3.5 sm:p-4 space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <h4 className="text-sm font-bold text-text-primary">
                  Per-Card Drop-Off
                </h4>
                <p className="text-[11px] text-text-secondary-strong">
                  Card 1 → Card 2 → Card 5 → Card 10 → Card 15 → Share (same measured days on both sides; skips zero denominators and pre-tracking steps; reloads can recount in-memory steps)
                </p>
              </div>
              {biggestDrop ? (
                <span
                  data-testid="daily-funnel-biggest-drop"
                  className="inline-flex max-w-full flex-wrap items-center rounded-lg border border-accent-danger/40 bg-surface-card px-2.5 py-1 text-[11px] font-bold leading-snug tabular-nums text-accent-danger sm:rounded-full"
                >
                  Biggest drop-off: {stepLabel(biggestDrop.from_step)} → {stepLabel(biggestDrop.to_step)} · -{formatPct(biggestDrop.drop_pct)} ({biggestDrop.drop_count.toLocaleString()} dropped)
                </span>
              ) : (
                <span
                  data-testid="daily-funnel-biggest-drop"
                  className="inline-flex max-w-full items-center rounded-full border border-surface-border bg-surface-card px-2.5 py-1 text-[11px] font-semibold text-text-secondary-strong"
                >
                  No measured drop-off yet
                </span>
              )}
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
              {(perCardDropoff?.transitions ?? []).map((t) => {
                const unavailable = t.available === false;
                const isBiggest =
                  !unavailable &&
                  biggestDrop !== null &&
                  biggestDrop.from_step === t.from_step &&
                  biggestDrop.to_step === t.to_step;
                const retainBar =
                  unavailable || t.retain_pct == null
                    ? 0
                    : Math.max(0, Math.min(100, Math.round(t.retain_pct)));
                return (
                  <div
                    key={`${t.from_step}->${t.to_step}`}
                    data-testid={`daily-funnel-dropoff-${t.from_step}-to-${t.to_step}`}
                    className={`rounded-lg border p-2.5 ${
                      isBiggest
                        ? "border-accent-danger/50 bg-surface-card"
                        : "border-surface-border bg-surface-card"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="text-[11px] font-bold text-text-primary">
                        {stepLabel(t.from_step)} → {stepLabel(t.to_step)}
                      </span>
                      {isBiggest && (
                        <span className="rounded bg-accent-danger px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-surface-card">
                          Biggest
                        </span>
                      )}
                      {unavailable && (
                        <span className="rounded bg-surface-elevated px-1.5 py-0.5 text-[10px] font-semibold text-text-secondary-strong">
                          Pre-tracking
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex items-baseline justify-between gap-1">
                      <span className="text-xs font-semibold tabular-nums text-text-secondary-strong">
                        {unavailable
                          ? "Not tracked"
                          : `${t.from_count.toLocaleString()} → ${t.to_count.toLocaleString()}`}
                      </span>
                      <span
                        className={`text-sm font-bold tabular-nums ${
                          isBiggest
                            ? "text-accent-danger"
                            : unavailable
                              ? "text-text-secondary"
                              : "text-text-primary"
                        }`}
                      >
                        {unavailable || t.drop_pct == null ? "—" : `-${formatPct(t.drop_pct)}`}
                      </span>
                    </div>
                    <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-kit-track">
                      <div
                        className={`h-full rounded-full ${
                          isBiggest ? "bg-accent-danger" : "bg-kit-accent"
                        }`}
                        style={{ width: `${retainBar}%` }}
                      />
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[10px] tabular-nums text-text-secondary-strong">
                      <span>
                        {unavailable
                          ? "Excluded from ranking"
                          : t.retain_pct == null
                            ? "No prior events"
                            : `${formatPct(t.retain_pct)} kept`}
                      </span>
                      <span>
                        {!unavailable && t.from_count > 0
                          ? `${t.drop_count.toLocaleString()} dropped`
                          : "—"}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
            {showUnmeasuredWarning && (
              <p
                data-testid="daily-funnel-unmeasured-warning"
                role="note"
                className="rounded-lg border border-kit-warn/40 bg-surface-card px-2.5 py-1.5 text-[11px] text-text-secondary-strong"
              >
                {excludedDays > 0
                  ? `${excludedDays} earlier ${excludedDays === 1 ? "day lacks" : "days lack"} Card 2 or Share tracking and ${excludedDays === 1 ? "is" : "are"} excluded from Per-Card Drop-Off${perCardDropoff?.measured_days ? ` (comparing ${perCardDropoff.measured_days} measured ${perCardDropoff.measured_days === 1 ? "day" : "days"})` : ""}. Raw totals below include every day.`
                  : "Earlier days or older responses lack Card 2 or Share tracking; unavailable comparisons are excluded from ranking while raw totals remain visible below."}
              </p>
            )}
          </div>

          {data.checkpoint_bridge && (
            <div
              data-testid="daily-funnel-checkpoint-bridge"
              className="rounded-xl border border-surface-border bg-surface-elevated p-3.5 sm:p-4 space-y-3"
            >
              <div>
                <h4 className="text-sm font-bold text-text-primary">
                  5-Card to 15-Card Checkpoint Scorecard
                </h4>
                <p className="text-[11px] text-text-secondary-strong">
                  Matched tracked days only; untracked pre-upgrade steps show n/a instead of zero.
                </p>
              </div>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <div className="rounded-lg border border-surface-border bg-surface-card p-3 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-text-primary">Stage 1: 5-Card Landing</span>
                    <span className="text-[10px] font-semibold tabular-nums text-text-secondary-strong">
                      {data.checkpoint_bridge.stage_1_five_card.measured_days}d tracked
                    </span>
                  </div>
                  <dl className="space-y-1 text-xs tabular-nums">
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">Card 5 / Landing</dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_1_five_card.five_card_completion_rate == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_1_five_card.five_card_completion_rate)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">5-Card Continue / 5-Card Result</dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_1_five_card.round_2_continuation_from_five_card_result == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_1_five_card.round_2_continuation_from_five_card_result)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">Card 6 / Card 5</dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_1_five_card.round_2_continuation_from_card_5 == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_1_five_card.round_2_continuation_from_card_5)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">Card 10 / Card 6</dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_1_five_card.round_2_survival_rate == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_1_five_card.round_2_survival_rate)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">
                        5-Card Share / 5-Card Result
                        {data.five_card_share_ended && ` (before ${monthDay(data.five_card_share_ended)}, when it ended)`}
                      </dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_1_five_card.five_card_share_rate == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_1_five_card.five_card_share_rate)}
                      </dd>
                    </div>
                  </dl>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-3 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-text-primary">Stage 2: 15-Card Landing</span>
                    <span className="text-[10px] font-semibold tabular-nums text-text-secondary-strong">
                      {data.checkpoint_bridge.stage_2_fifteen_card.measured_days}d tracked
                    </span>
                  </div>
                  <dl className="space-y-1 text-xs tabular-nums">
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">Finish / Card 5</dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_2_fifteen_card.full_finish_from_card_5 == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_2_fifteen_card.full_finish_from_card_5)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">Finish / Card 6</dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_2_fifteen_card.full_finish_from_card_6 == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_2_fifteen_card.full_finish_from_card_6)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-text-secondary-strong">(Share + Card Share) / Finish</dt>
                      <dd className="font-semibold text-text-primary">
                        {data.checkpoint_bridge.stage_2_fifteen_card.results_total_share_rate == null
                          ? "n/a"
                          : formatPct(data.checkpoint_bridge.stage_2_fifteen_card.results_total_share_rate)}
                      </dd>
                    </div>
                  </dl>
                </div>
              </div>
            </div>
          )}

          <DailyFunnelCreativeTable
            creatives={data.creatives}
            paidFlowSince={paidFlowSince}
            deviceClass={scopeUnknown ? null : shown.device}
            scope={scope}
          />

          {/* Summary step funnel strip */}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {STEP_META.map((step) => {
              const formatted = formatRawStepCount(totals, step.key, data.tracked_steps);
              const count = formatted.numeric;
              const pct = step.fromPrevKey
                ? data.conversion_rates[step.fromPrevKey]
                : null;
              const barWidth =
                formatted.tracked && (totals.landing > 0 || count > 0)
                  ? Math.max(4, Math.round((count / maxStep) * 100))
                  : 0;
              return (
                <div
                  key={step.key}
                  data-testid={`daily-funnel-step-${step.key}`}
                  className="rounded-lg border border-surface-border bg-surface-elevated p-2.5"
                >
                  <div className="text-[11px] font-semibold text-text-secondary-strong">
                    {step.label}
                  </div>
                  <div className="mt-1 flex items-baseline justify-between gap-1">
                    <span
                      className={`text-lg font-bold tabular-nums ${
                        formatted.tracked ? "text-text-primary" : "text-text-secondary"
                      }`}
                    >
                      {formatted.text}
                    </span>
                    {step.fromPrevKey && (
                      <span className="rounded-full bg-surface-card px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-kit-accent">
                        {formatPct(pct)}
                      </span>
                    )}
                  </div>
                  <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-kit-track">
                    <div
                      className="h-full rounded-full bg-kit-accent"
                      style={{ width: `${barWidth}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-text-secondary-strong">
            <span>
              Overall finish:{" "}
              <strong className="tabular-nums text-text-primary">
                {formatPct(data.conversion_rates.landing_to_finish)}
              </strong>
            </span>
            <span>
              Overall board posted:{" "}
              <strong className="tabular-nums text-text-primary">
                {formatPct(data.conversion_rates.landing_to_board)}
              </strong>
            </span>
            <span>
              Overall share:{" "}
              <strong className="tabular-nums text-text-primary">
                {formatPct(data.conversion_rates.landing_to_share)}
              </strong>
            </span>
            <span className="text-text-secondary">
              {data.start_day} to {data.end_day} (PT)
            </span>
          </div>

          {/* Campaign breakdown table */}
          {data.rows.length === 0 ? (
            <div className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-4 text-center text-xs text-text-secondary">
              No cookieless Daily funnel events recorded for this filter yet.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-surface-border">
              <table className="w-full min-w-[760px] border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-surface-border bg-surface-elevated text-[11px] font-semibold uppercase tracking-wide text-text-secondary-strong">
                    <th className="px-3 py-2">Source / Campaign</th>
                    <th className="px-2 py-2">Device</th>
                    {STEP_META.map((step) => (
                      <th key={step.key} className="px-2 py-2 text-right tabular-nums">
                        {step.shortLabel}
                      </th>
                    ))}
                    <th className="px-2 py-2 text-right tabular-nums">Finish %</th>
                    <th className="px-3 py-2 text-right tabular-nums">Board %</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-surface-border">
                  {data.rows.map((row) => {
                    const rowKey = `${row.utm_source}|${row.utm_medium}|${row.utm_campaign}|${row.utm_content}|${row.device_class}`;
                    const subParts = [
                      row.utm_medium !== "none" ? row.utm_medium : null,
                      row.utm_content !== "none" ? row.utm_content : null,
                    ].filter(Boolean);
                    return (
                      <tr key={rowKey} className="bg-surface-card hover:bg-surface-elevated/60">
                        <td className="px-3 py-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="rounded bg-surface-elevated px-1.5 py-0.5 font-semibold text-text-primary">
                              {row.utm_source}
                            </span>
                            {row.utm_campaign !== "none" && (
                              <span className="font-medium text-text-primary">
                                {row.utm_campaign}
                              </span>
                            )}
                          </div>
                          {subParts.length > 0 && (
                            <div className="mt-0.5 text-[11px] text-text-secondary">
                              {subParts.join(" · ")}
                            </div>
                          )}
                        </td>
                        <td className="px-2 py-2 capitalize text-text-secondary-strong">
                          {row.device_class}
                        </td>
                        {STEP_META.map((step) => {
                          const cell = formatRawStepCount(row.counts, step.key, row.tracked_steps);
                          return (
                            <td
                              key={step.key}
                              className={`px-2 py-2 text-right tabular-nums ${
                                cell.tracked ? "text-text-primary" : "text-text-secondary"
                              }`}
                            >
                              {cell.text}
                            </td>
                          );
                        })}
                        <td className="px-2 py-2 text-right font-semibold tabular-nums text-kit-accent">
                          {formatPct(row.rates.landing_to_finish)}
                        </td>
                        <td className="px-3 py-2 text-right font-semibold tabular-nums text-text-primary">
                          {formatPct(row.rates.landing_to_board)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {/* Daily totals breakdown */}
          {data.by_day.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-text-secondary-strong">
                By Pacific Day
              </div>
              <div className="overflow-x-auto rounded-lg border border-surface-border">
                <table className="w-full min-w-[580px] border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-surface-border bg-surface-elevated text-[11px] font-semibold text-text-secondary-strong">
                      <th className="px-3 py-1.5">Day (PT)</th>
                      {STEP_META.map((step) => (
                        <th key={step.key} className="px-2 py-1.5 text-right tabular-nums">
                          {step.shortLabel}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-surface-border">
                    {data.by_day.map((d) => (
                      <tr key={d.day_pt} className="bg-surface-card">
                        <td className="px-3 py-1.5 font-medium tabular-nums text-text-primary">
                          {d.day_pt}
                          {d.capped && (
                            <span className="ml-1.5 text-[10px] font-semibold text-kit-warn">
                              capped
                            </span>
                          )}
                        </td>
                        {STEP_META.map((step) => {
                          const cell = formatRawStepCount(d.counts, step.key, d.tracked_steps);
                          return (
                            <td
                              key={step.key}
                              className={`px-2 py-1.5 text-right tabular-nums ${
                                cell.tracked ? "text-text-secondary-strong" : "text-text-secondary"
                              }`}
                            >
                              {cell.text}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
