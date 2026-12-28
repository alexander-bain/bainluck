"use client";

import React from "react";

export interface DailyFunnelStepCounts {
  landing: number;
  /** First tap on a card 1 answer, before Lock in. A server from before this step leaves it out. */
  card_1_tap?: number;
  card_1: number;
  card_5: number;
  card_10: number;
  card_15_finish: number;
  board_posted: number;
}

export interface DailyFunnelConversionRates {
  landing_to_card_1_tap?: number | null;
  landing_to_card_1: number | null;
  card_1_to_card_5: number | null;
  card_5_to_card_10: number | null;
  card_10_to_finish: number | null;
  finish_to_board: number | null;
  landing_to_finish: number | null;
  landing_to_board: number | null;
}

export interface DailyFunnelCampaignRow {
  utm_source: string;
  utm_medium: string;
  utm_campaign: string;
  utm_content: string;
  device_class: string;
  counts: DailyFunnelStepCounts;
  rates: DailyFunnelConversionRates;
}

export interface DailyFunnelDayRow {
  day_pt: string;
  counts: DailyFunnelStepCounts;
  capped: boolean;
}

export interface DailyFunnelUtmData {
  window_days: number;
  start_day: string;
  end_day: string;
  summary_totals: DailyFunnelStepCounts;
  conversion_rates: DailyFunnelConversionRates;
  rows: DailyFunnelCampaignRow[];
  by_day: DailyFunnelDayRow[];
  filters: {
    utm_sources: string[];
    utm_campaigns: string[];
    device_classes: string[];
  };
  capped_days: string[];
  max_distinct_keys_per_day: number;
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
  { key: "card_5", label: "Card 5", shortLabel: "C5", fromPrevKey: "card_1_to_card_5" },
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
];

function formatPct(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return `${value.toFixed(1)}%`;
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
}: DailyFunnelUtmCardProps) {
  const totals: DailyFunnelStepCounts = data?.summary_totals ?? {
    landing: 0,
    card_1: 0,
    card_5: 0,
    card_10: 0,
    card_15_finish: 0,
    board_posted: 0,
  };
  const maxStep = Math.max(
    totals.landing,
    totals.card_1_tap ?? 0,
    totals.card_1,
    totals.card_5,
    totals.card_10,
    totals.card_15_finish,
    totals.board_posted,
    1,
  );
  const sources = data?.filters.utm_sources ?? [];
  const campaigns = data?.filters.utm_campaigns ?? [];
  const devices = data?.filters.device_classes ?? ["mobile", "tablet", "desktop", "unknown"];

  return (
    <section
      data-testid="daily-funnel-utm-card"
      className="rounded-xl border border-surface-border bg-surface-card p-4 sm:p-5 space-y-4"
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
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <label className="flex flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Window
          <select
            aria-label="Daily funnel window"
            value={String(days)}
            onChange={(e) => onDaysChange(Number(e.target.value))}
            className="min-h-[40px] rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            <option value="1">Today (PT)</option>
            <option value="7">Last 7 PT days</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Source
          <select
            aria-label="Filter by utm_source"
            value={utmSource}
            onChange={(e) => onUtmSourceChange(e.target.value)}
            className="min-h-[40px] rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            <option value="">All sources</option>
            {sources.map((src) => (
              <option key={src} value={src}>
                {src}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Campaign
          <select
            aria-label="Filter by utm_campaign"
            value={utmCampaign}
            onChange={(e) => onUtmCampaignChange(e.target.value)}
            className="min-h-[40px] rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            <option value="">All campaigns</option>
            {campaigns.map((camp) => (
              <option key={camp} value={camp}>
                {camp}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[11px] font-semibold text-text-secondary-strong">
          Device
          <select
            aria-label="Filter by device class"
            value={deviceClass}
            onChange={(e) => onDeviceClassChange(e.target.value)}
            className="min-h-[40px] rounded-lg border border-surface-border bg-surface-elevated px-2.5 text-xs font-medium text-text-primary"
          >
            <option value="">All devices</option>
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

      {loading && !data && (
        <div className="py-4 text-xs text-text-secondary">
          Loading cookieless Daily funnel counts…
        </div>
      )}

      {!error && data && (
        <>
          {/* Summary 7-step funnel strip */}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-7">
            {STEP_META.map((step) => {
              const count = totals[step.key] ?? 0;
              const pct = step.fromPrevKey
                ? data.conversion_rates[step.fromPrevKey]
                : null;
              const barWidth = totals.landing > 0 || count > 0 ? Math.max(4, Math.round((count / maxStep) * 100)) : 0;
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
                    <span className="text-lg font-bold tabular-nums text-text-primary">
                      {count.toLocaleString()}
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
              <table className="w-full min-w-[640px] border-collapse text-left text-xs">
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
                        {STEP_META.map((step) => (
                          <td key={step.key} className="px-2 py-2 text-right tabular-nums text-text-primary">
                            {(row.counts[step.key] ?? 0).toLocaleString()}
                          </td>
                        ))}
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
                <table className="w-full min-w-[480px] border-collapse text-left text-xs">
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
                        {STEP_META.map((step) => (
                          <td key={step.key} className="px-2 py-1.5 text-right tabular-nums text-text-secondary-strong">
                            {(d.counts[step.key] ?? 0).toLocaleString()}
                          </td>
                        ))}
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
