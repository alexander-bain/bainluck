"use client";

/**
 * #13551 (Item 3) — Card preview, Real sets:
 * Side-by-side 390px comparison sheet: Today's served card (left) beside
 * deterministic Kit v1 card (right), covering tonight's Top 10 Discover sets
 * and every additional public set that fits, plus the full list of sets kept
 * on today's card with exact refusal reasons.
 */

import { useEffect, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { KitCardRenderer } from "@/components/discover/kit/KitCardRenderer";
import type { KitV1CardSpec } from "@/components/discover/kit/types";
import { adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";

import { formatCaptureTimePT } from "./captureTime";

interface TodayRow {
  label: string;
  value: string;
  img?: string | null;
}

interface TodayCardSummary {
  slug: string;
  kind: string;
  form_id: string;
  kicker: string;
  headline: string;
  subtitle: string;
  rows: TodayRow[];
}

interface RealSetComparisonEntry {
  rank: number;
  in_top_10: boolean;
  slug: string;
  common_headline: string;
  stat_caption: string;
  fits: boolean;
  layout: string | null;
  variant: string | null;
  refusal_reason: string | null;
  today: TodayCardSummary;
  kit_card: KitV1CardSpec;
}

interface KeptTodayRow {
  rank: number;
  in_top_10: boolean;
  slug: string;
  name: string;
  today_form: string;
  refusal_reason: string;
}

interface KitV1RealSetsReport {
  kit_version: number;
  status?: string;
  served_from?: string;
  message?: string;
  generated_at: string | null;
  snapshot_captured_at?: string | null;
  build_elapsed_s?: number | null;
  total_sets: number;
  fitting_count: number;
  kept_today_count: number;
  top_10: RealSetComparisonEntry[];
  fitting_beyond_top_10: RealSetComparisonEntry[];
  alex_question_examples?: RealSetComparisonEntry[];
  kept_today: KeptTodayRow[];
}

function TodayCardBox({ today, rank }: { today: TodayCardSummary; rank: number }) {
  return (
    <article className="w-[390px] max-w-full rounded-2xl border border-surface-border bg-surface-card p-3.5 shadow-sm">
      <div className="flex items-center justify-between gap-2 text-[10px] font-bold uppercase tracking-wider text-text-muted">
        <span className="truncate">{today.kicker || "TODAY"}</span>
        <span className="shrink-0">
          Today #{rank} · {today.form_id}
        </span>
      </div>
      <h4 className="mt-1.5 text-[15px] font-bold leading-snug text-text-primary">
        {today.headline}
      </h4>
      {today.subtitle && (
        <p className="mt-1 text-[12px] leading-relaxed text-text-secondary">
          {today.subtitle}
        </p>
      )}
      {today.rows.length > 0 && (
        <ul className="mt-2.5 space-y-1.5 border-t border-surface-border pt-2">
          {today.rows.map((r, idx) => {
            const initials = r.label
              .split(/\s+/)
              .filter(Boolean)
              .slice(0, 2)
              .map((w) => w[0]?.toUpperCase() ?? "")
              .join("");
            return (
              <li
                key={`${r.label}-${idx}`}
                className="flex items-center justify-between gap-2 text-[12px]"
              >
                <div className="flex min-w-0 items-center gap-2">
                  {r.img ? (
                    <img
                      src={r.img}
                      alt={r.label}
                      className="h-7 w-7 shrink-0 rounded-full border border-surface-border bg-surface-elevated object-cover"
                    />
                  ) : (
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-surface-border bg-surface-elevated text-[10px] font-bold text-text-muted">
                      {initials || "·"}
                    </span>
                  )}
                  <span className="truncate text-text-primary">{r.label}</span>
                </div>
                <span className="shrink-0 font-semibold tabular-nums text-text-secondary">
                  {r.value}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </article>
  );
}

function ComparisonRow({
  entry,
  kitBadgeText,
}: {
  entry: RealSetComparisonEntry;
  kitBadgeText?: string;
}) {
  return (
    <div
      data-comparison-slug={entry.slug}
      className="space-y-1.5 rounded-2xl border border-surface-border bg-surface-elevated/60 p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] font-semibold text-text-muted">
        <span>
          #{entry.rank} · <code className="text-text-primary">{entry.slug}</code>
        </span>
        <span>
          {kitBadgeText ??
            (entry.fits ? `Kit: ${entry.layout} (${entry.variant ?? "none"})` : "Kept today's card")}
        </span>
      </div>
      <div className="flex flex-col items-center gap-3 md:grid md:grid-cols-[390px_390px] md:items-start md:justify-center md:gap-4">
        <div className="w-[390px] max-w-full space-y-1">
          <div className="px-1 text-[10px] font-bold uppercase tracking-wider text-text-muted">
            Today
          </div>
          <TodayCardBox today={entry.today} rank={entry.rank} />
        </div>
        <div className="w-[390px] max-w-full space-y-1">
          <div className="px-1 text-[10px] font-bold uppercase tracking-wider text-accent-brand">
            Kit v1
          </div>
          <KitCardRenderer spec={entry.kit_card} />
        </div>
      </div>
    </div>
  );
}

export default function RealSetsView() {
  // Looking at cards here must not teach Discover anything.
  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  const { secret, clearSecret } = useAdminAuth();
  const [report, setReport] = useState<KitV1RealSetsReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [refreshing, setRefreshing] = useState(false);
  const [refreshMsg, setRefreshMsg] = useState<string | null>(null);

  async function handleReload() {
    if (!secret) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await adminFetchJSON<KitV1RealSetsReport>(
        "/api/containers/preview/kit-v1-real-sets",
        secret
      );
      setReport(res);
    } catch (err) {
      if (isAdminAuthError(err)) {
        setErrorMsg("Admin authentication required.");
      } else {
        setErrorMsg(err instanceof Error ? err.message : "Failed to load saved snapshot.");
      }
    } finally {
      setLoading(false);
    }
  }

  async function handleRefreshWorker() {
    if (!secret || refreshing) return;
    setRefreshing(true);
    setRefreshMsg(null);
    try {
      const res = await adminFetchJSON<{
        status: string;
        task_id?: string | null;
        message?: string;
      }>("/api/containers/preview/kit-v1-real-sets/refresh", secret, {
        method: "POST",
      });
      setRefreshMsg(
        res.message ??
          `Being built${res.task_id ? ` (${res.task_id})` : ""}. Press "Show the latest saved one" in about 30 seconds.`
      );
    } catch (err) {
      if (isAdminAuthError(err)) {
        setErrorMsg("Admin authentication required.");
      } else {
        setRefreshMsg(
          err instanceof Error ? err.message : "Failed to enqueue worker snapshot refresh."
        );
      }
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => {
    if (!secret) return;
    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    adminFetchJSON<KitV1RealSetsReport>("/api/containers/preview/kit-v1-real-sets", secret)
      .then((res) => {
        if (!cancelled) setReport(res);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (isAdminAuthError(err)) {
          clearSecret({ rejected: true });
          return;
        }
        setErrorMsg(err instanceof Error ? err.message : "Failed to load real-sets audit");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [secret, clearSecret]);

  return (
    <div className="w-full max-w-[880px] space-y-5">
        <div>
          <h2 className="text-lg font-bold text-text-primary">Today&apos;s card beside the new one</h2>
          <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
            Tonight&apos;s first 10 sets in Discover and every other set the new style can draw. Preview
            only: nothing here changes Discover.
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleRefreshWorker()}
              disabled={!secret || refreshing}
              className="min-h-[40px] rounded-lg bg-text-primary px-4 text-xs font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {refreshing ? "Asking for a fresh one…" : "Refresh"}
            </button>
            <button
              type="button"
              onClick={() => void handleReload()}
              disabled={!secret || loading}
              className="min-h-[40px] rounded-lg border border-surface-border bg-surface-card px-4 text-xs font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-50"
            >
              Show the latest saved one
            </button>
            {refreshMsg && (
              <span role="status" className="text-xs text-text-secondary-strong">{refreshMsg}</span>
            )}
          </div>
          {report && report.status !== "not_built_yet" && (
            <div className="mt-2.5 flex flex-wrap gap-2 text-[11px] font-semibold">
              <span
                data-testid="snapshot-captured-at"
                className="rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-text-primary"
              >
                Saved{" "}
                {formatCaptureTimePT(report.snapshot_captured_at ?? report.generated_at)}
              </span>
              {report.build_elapsed_s != null && (
                <span className="rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-text-secondary">
                  Took {report.build_elapsed_s.toFixed(1)}s to build
                </span>
              )}
              <span className="rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-text-primary">
                {report.total_sets} sets
              </span>
              <span className="rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-kit-accent">
                {report.fitting_count} drawn in the new style
              </span>
              <span className="rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-text-secondary">
                {report.kept_today_count} kept as they are
              </span>
            </div>
          )}
        </div>

        {loading && (
          <div className="rounded-xl border border-surface-border bg-surface-card p-4 text-xs text-text-muted">
            Loading…
          </div>
        )}

        {errorMsg && (
          <div className="rounded-xl border border-accent-danger/40 bg-surface-card p-4 text-xs text-accent-danger">
            {errorMsg}
          </div>
        )}

        {report && report.status === "not_built_yet" && (
          <div
            data-testid="kit-v1-not-built-yet"
            className="space-y-1.5 rounded-xl border border-surface-border bg-surface-card p-4 text-xs text-text-secondary"
          >
            <p className="font-semibold text-text-primary">Nothing saved yet</p>
            <p>Press Refresh to build it. It takes about 30 seconds.</p>
          </div>
        )}

        {report && report.status !== "not_built_yet" && (
          <>
            <section className="space-y-3">
              <h3 className="px-1 text-xs font-bold uppercase tracking-wide text-text-muted">
                Tonight&apos;s first 10 in Discover ({report.top_10.length})
              </h3>
              {report.top_10.map((entry) => (
                <ComparisonRow key={`top-${entry.rank}-${entry.slug}`} entry={entry} />
              ))}
            </section>

            <section className="space-y-3 pt-2">
              <h3 className="px-1 text-xs font-bold uppercase tracking-wide text-text-muted">
                Every other set it can draw ({report.fitting_beyond_top_10.length})
              </h3>
              {report.fitting_beyond_top_10.map((entry) => (
                <ComparisonRow key={`extra-${entry.rank}-${entry.slug}`} entry={entry} />
              ))}
            </section>

            {report.alex_question_examples && report.alex_question_examples.length > 0 && (
              <section className="space-y-3 pt-2" data-testid="alex-question-examples">
                <h3 className="px-1 text-xs font-bold uppercase tracking-wide text-kit-accent">
                  Question for Alex (not counted): plain bars for rows that are not a person, team or film
                </h3>
                {report.alex_question_examples.map((entry) => (
                  <ComparisonRow
                    key={`question-${entry.rank}-${entry.slug}`}
                    entry={entry}
                    kitBadgeText="Question for Alex · Not counted (plain_bar_stack)"
                  />
                ))}
              </section>
            )}

            <section className="space-y-2 pt-2">
              <h3 className="px-1 text-xs font-bold uppercase tracking-wide text-text-muted">
                Kept as they are, and why ({report.kept_today.length})
              </h3>
              <div className="overflow-x-auto rounded-xl border border-surface-border bg-surface-card">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="border-b border-surface-border bg-surface-elevated text-[11px] uppercase tracking-wider text-text-muted">
                    <tr>
                      <th className="px-3 py-2">#</th>
                      <th className="px-3 py-2">Set</th>
                      <th className="px-3 py-2">Today&apos;s form</th>
                      <th className="px-3 py-2">Why</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-surface-border">
                    {report.kept_today.map((row) => (
                      <tr key={`kept-${row.rank}-${row.slug}`}>
                        <td className="px-3 py-2 font-mono text-text-muted">
                          {row.rank}
                          {row.in_top_10 ? "★" : ""}
                        </td>
                        <td className="px-3 py-2 font-semibold text-text-primary">{row.slug}</td>
                        <td className="px-3 py-2 font-mono text-text-secondary">
                          {row.today_form}
                        </td>
                        <td className="px-3 py-2 text-text-secondary">{row.refusal_reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}
    </div>
  );
}
