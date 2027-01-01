"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { trackEvent } from "@/lib/analytics";
import FileThisButton from "@/components/admin/FileThisButton";
import { killSwitchView, interpretToggleStatus } from "@/lib/evalPromoteSwitch";
import { adminHref, adminSection } from "@/lib/adminSections";
import { adminErrorSummary } from "@/lib/adminHealthStatus";
import { verdictFailureText } from "@/lib/labelPassSession";
import { adminClock } from "@/lib/adminDashboardPanels";

// --- Types (matches GET /api/admin/cockpit) ---

interface TileContext {
  label: string;
  value: string;
  kind: "tracked" | "artifact" | "untracked";
  note: string | null;
  ref: string | null;
  url: string | null;
}

interface HealthTile {
  key: string;
  label: string;
  value: string;
  numeric: number | null;
  status: "green" | "amber" | "red" | "unknown";
  detail?: string | null;
  /** One plain sentence on what is wrong. Null when nothing is. */
  plain?: string | null;
  /** What to do about it. Null when nothing is wrong. */
  next_step?: string | null;
  /** Code names, for the issue "File this" opens. Never shown on the page. */
  technical?: string | null;
  context?: TileContext[];
  href: string;
}

interface WaitingItem {
  ref: string;
  title: string;
  action: string;
  url: string;
}

interface EvalSample {
  id: number;
  item_name: string | null;
  category: string | null;
  decision: string;
  created_at: string | null;
  ends_at?: string | null;
  /** What the server checks an answer against. Sent back exactly as it came. */
  features?: Record<string, unknown>;
}

interface FlowSentinelFlow {
  flow: string;
  plain?: string;
  passed: boolean;
  skipped: boolean;
  checked: number | null;
  failing: number | null;
  status: "green" | "amber" | "red";
  issue: number | null;
  issue_url: string | null;
}

interface FlowSentinelData {
  status: "green" | "amber" | "red" | "unknown";
  mode?: string | null;
  flows_total?: number | null;
  flows_passed?: number | null;
  flows_failed?: number | null;
  duration_seconds?: number | null;
  detail?: string | null;
  per_flow: FlowSentinelFlow[];
}

// L2-140 Item 1 — the data-quality watchdog RED tile (display half). The server
// half (#218 Item 3) mirrors _flow_sentinel_group(): it persists the P0/P1
// watchdog results and shapes them into this `data_quality_watchdog` group on
// the cockpit payload — one row per FAILING check with its severity, the action
// sentence (message), and the auto-filed GitHub issue link. This tile renders
// them so an "email-only P0" can no longer hide: a firing alert is RED and
// on-screen. Absent key (server half not deployed yet) → the card simply
// doesn't render.
interface DataQualityWatchdogCheck {
  name: string;
  plain?: string;
  severity: string; // "P0" | "P1"
  message: string; // the action sentence
  value: number | null;
  threshold: number | null;
  status: "green" | "amber" | "red";
  issue: number | null;
  issue_url: string | null;
}

interface DataQualityWatchdogData {
  status: "green" | "amber" | "red" | "unknown";
  detail?: string | null;
  checks_run?: number | null;
  checks_passed?: number | null;
  alerts_fired?: number | null;
  last_run?: string | null;
  // Set when the watchdog itself errored (monitor unreliable → amber).
  self_error?: boolean | string | null;
  per_check: DataQualityWatchdogCheck[];
}

interface CockpitData {
  generated_at: string;
  cached: boolean;
  health: HealthTile[];
  waiting_on_you: { source: string; items: WaitingItem[] };
  eval_queue: {
    pending_eval_count: number;
    pending_eval_sample: EvalSample[];
    new_bug_reports: number;
    applied_boosts_count?: number;
    eval_promote_enabled?: boolean;
    verdict_endpoint: string;
    undo_endpoint?: string;
    eval_href: string;
    bug_reports_href: string;
  };
  flow_sentinel?: FlowSentinelData;
  data_quality_watchdog?: DataQualityWatchdogData;
}

// --- Status → design-system colors ---

function statusText(status: string): string {
  switch (status) {
    case "green": return "text-kit-accent";
    case "amber": return "text-kit-warn";
    case "red": return "text-accent-danger";
    default: return "text-text-muted";
  }
}

function statusBg(status: string): string {
  switch (status) {
    case "green": return "bg-accent-live/10 border-accent-live/20";
    case "amber": return "bg-accent-warning/10 border-accent-warning/20";
    case "red": return "bg-accent-danger/10 border-accent-danger/20";
    default: return "bg-surface-card border-surface-border";
  }
}

function dotBg(status: string): string {
  switch (status) {
    case "green": return "bg-accent-live";
    case "amber": return "bg-accent-warning";
    case "red": return "bg-accent-danger";
    default: return "bg-text-muted";
  }
}

// L2-104 honesty pass: a RED sub-signal reads as one of three things. Tracked =
// there's an open issue (link it). Artifact = a known/expected zero (label it,
// muted). Untracked = neither → the ONLY true four-alarm state, made visually
// distinct (danger ring + ⚠) so it can't hide among explained REDs.
function ContextBadge({ c }: { c: TileContext }) {
  if (c.kind === "tracked") {
    return (
      <a
        href={c.url ?? "#"}
        target="_blank"
        rel="noopener noreferrer"
        title={c.note ?? undefined}
        className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-micro font-medium bg-accent-warning/10 text-kit-warn hover:bg-accent-warning/20"
      >
        {c.label} {c.value} — tracked {c.ref}
      </a>
    );
  }
  if (c.kind === "artifact") {
    return (
      <span
        title={c.note ?? undefined}
        className="inline-flex items-center rounded-md px-1.5 py-0.5 text-micro font-medium bg-surface-elevated text-text-muted"
      >
        {c.label} {c.value} — {c.note ?? "expected"}
      </span>
    );
  }
  // untracked — the true four-alarm state
  return (
    <span className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-micro font-bold bg-accent-danger/15 text-accent-danger ring-1 ring-accent-danger/40">
      ⚠ {c.label} {c.value} — untracked
    </span>
  );
}

// L2-128 Item 2c — THE ACTION RULE: no non-green tile is allowed to be a dead end.
// The tile already says what is wrong (`detail`), so this says only what to do about
// it. It used to start with `detail` again, which printed every problem twice.
function tileAction(t: HealthTile): { text: string; tone: "danger" | "warn" | "muted" } | null {
  if (t.status === "green") return null;
  const ctx = t.context ?? [];
  const tracked = ctx.filter((c) => c.kind === "tracked");
  const untracked = ctx.filter((c) => c.kind === "untracked");
  if (t.status === "unknown") {
    return { text: t.next_step || `Open ${t.label} to check.`, tone: "muted" };
  }
  if (untracked.length > 0) {
    return {
      text: `Nobody is working on this yet: ${untracked.map((c) => `${c.label} ${c.value}`).join(", ")}. File it so it gets looked at.`,
      tone: "danger",
    };
  }
  if (tracked.length > 0) {
    const refs = tracked.map((c) => c.ref).filter(Boolean).join(", ");
    return {
      text: `Already being worked on${refs ? ` in ${refs}` : ""}.`,
      tone: "warn",
    };
  }
  return {
    text: t.next_step || `Open ${t.label} for the details.`,
    tone: t.status === "red" ? "danger" : "warn",
  };
}

/** The one line "Needs attention" shows for a tile. */
function tilePlain(t: HealthTile): string {
  return t.plain || t.detail || `${t.label} needs a look.`;
}

/** Code names with the underscores out, for a server that has not sent words yet. */
function spaced(name: string): string {
  return name.replace(/_/g, " ");
}

/** "ends Jan 12", in the reader's own time zone. */
function endsText(iso: string | null | undefined): string {
  const when = iso ? new Date(iso) : null;
  return when && !Number.isNaN(when.getTime())
    ? ` · ends ${when.toLocaleDateString(undefined, { month: "short", day: "numeric" })}`
    : "";
}

// A red/amber tile "lacking a linked issue" (L2-142 Item 1) = one with no
// tracked context badge. Those get the one-tap File-this rail; tiles already
// tracked link to their open issue instead.
function tileHasIssue(t: HealthTile): boolean {
  return (t.context ?? []).some((c) => c.kind === "tracked" && !!c.ref);
}

function tileSeverity(status: string): string {
  return status === "red" ? "P1" : "P2";
}

// Body for a one-tap filing from a health tile — the tile's own action sentence
// is the best first line of "what to do".
function tileFileBody(t: HealthTile): string {
  const a = tileAction(t);
  return [
    `**${t.label}** is ${t.status.toUpperCase()} — ${t.value}.`,
    t.detail ? `\n${t.detail}` : "",
    t.technical ? `\n\nJobs: ${t.technical}` : "",
    a ? `\n\n${a.text}` : "",
    `\n\nSurfaced by the Alex cockpit (${t.href}).`,
  ].join("");
}

export default function AdminCockpit() {
  const { secret } = useAdminAuth();
  const { data, error, isLoading, mutate } = useSWR<CockpitData>(
    secret ? ["admin-cockpit", secret] : null,
    () => adminFetchJSON<CockpitData>("/api/admin/cockpit", secret),
    { refreshInterval: 300000 }
  );

  const [busyId, setBusyId] = useState<number | null>(null);
  const [verdictNotice, setVerdictNotice] = useState<string | null>(null);
  // Kill switch (Item 1). `toggleUnavailable` is set when the toggle endpoint
  // 404s (#232 not deployed yet) so the button hides instead of crashing.
  const [toggleBusy, setToggleBusy] = useState(false);
  const [toggleUnavailable, setToggleUnavailable] = useState(false);

  async function toggleEvalPromote(currentlyEnabled: boolean) {
    if (!secret || !data) return;
    const view = killSwitchView(currentlyEnabled, toggleUnavailable);
    if (view.confirmMessage && !window.confirm(view.confirmMessage)) return;

    const nextEnabled = !currentlyEnabled;
    setToggleBusy(true);
    try {
      const res = await adminFetch("/api/admin/eval-promote/toggle", secret, {
        method: "POST",
      });
      const outcome = interpretToggleStatus(res.status);
      if (outcome === "unavailable") {
        // Endpoint not deployed yet — feature-detect and hide the button.
        setToggleUnavailable(true);
        return;
      }
      if (outcome === "error") return; // leave state; next refresh reconciles

      trackEvent("eval_promote_toggle", {
        enabled: nextEnabled,
        surface: "cockpit",
      });
      // Optimistic: reflect the new state immediately, then revalidate.
      await mutate(
        {
          ...data,
          eval_queue: { ...data.eval_queue, eval_promote_enabled: nextEnabled },
        },
        { revalidate: true },
      );
    } catch {
      // Network error — non-fatal; next refresh reconciles.
    } finally {
      setToggleBusy(false);
    }
  }

  async function submitVerdict(
    item: EvalSample,
    verdict: "accept" | "reject" | "skip",
  ) {
    if (!secret) return;
    setBusyId(item.id);
    setVerdictNotice(null);
    try {
      const res = (await adminFetchJSON("/api/admin/label-pass/verdict", secret, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision_id: item.id, verdict, features: item.features ?? {} }),
      })) as { applied?: boolean } | null;
      // Cockpit (Alex-ops) funnel (measurement_spec §2). #222: `applied` reflects
      // whether the Accept applied a live Discover-ranking term (kill switch on).
      trackEvent("eval_verdict", {
        verdict,
        decision_id: item.id,
        proposal: item.decision.replace("llm_proposed_", ""),
        item_name: item.item_name ?? undefined,
        category: item.category ?? undefined,
        applied: verdict === "accept" ? Boolean(res?.applied) : false,
        surface: "cockpit",
      });
      await mutate();
    } catch (e) {
      // Say so, and ask for the list again. An answer the server turned down used to leave
      // the row sitting there as if the button did nothing.
      setVerdictNotice(verdictFailureText(e));
      await mutate().catch(() => undefined);
    } finally {
      setBusyId(null);
    }
  }

  // Only when there is nothing to show. A failed refresh keeps the last answer on screen,
  // with its time beside the heading.
  if (error && !data) {
    return (
      <div role="alert" className="rounded-xl border border-accent-danger/20 bg-accent-danger/10 p-4 text-sm text-accent-danger">
        This part of the page could not be loaded. {adminErrorSummary(error)}
        <button
          type="button"
          onClick={() => void mutate()}
          className="ml-2 font-medium underline underline-offset-2"
        >
          Try again
        </button>
      </div>
    );
  }

  if (isLoading || !data) {
    return (
      <div className="rounded-xl border border-surface-border bg-surface-card p-4 text-sm text-text-muted animate-pulse">
        Loading cockpit…
      </div>
    );
  }

  const evalQ = data.eval_queue;
  const fs = data.flow_sentinel;
  const dqw = data.data_quality_watchdog;

  // L2-142 Item 2 — reds-with-actions first. Everything that needs someone's
  // attention (non-green tiles + firing watchdog checks + failing flows) is
  // hoisted into ONE strip at the very top so the first screenful answers
  // "what needs attention." Green tiles and full detail stay below.
  const attentionTiles = data.health.filter((t) => t.status === "red" || t.status === "amber");
  const firingChecks = (dqw?.per_check ?? []).filter((c) => c.status === "red");
  const failingFlows = (fs?.per_flow ?? []).filter((f) => f.status === "red" && !f.skipped);
  const attentionCount = attentionTiles.length + firingChecks.length + failingFlows.length;

  return (
    <div className="space-y-4">
      <div className="flex items-baseline justify-between">
        <h2 className="text-lg font-bold text-text-primary">Cockpit</h2>
        <span className="text-micro text-text-muted">
          Checked at {adminClock(data.generated_at)}
          {error ? ". The latest try failed." : ""}
        </span>
      </div>

      {/* Needs attention (L2-142 Item 2) — reds-with-actions, first. */}
      <div
        className={
          "rounded-xl border p-4 " +
          (attentionCount > 0
            ? "border-accent-danger/40 bg-accent-danger/5"
            : "border-accent-live/20 bg-accent-live/5")
        }
      >
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-semibold text-text-primary">Needs attention</h3>
          <span
            className={
              "text-micro font-medium " + (attentionCount > 0 ? "text-accent-danger" : "text-kit-accent")
            }
          >
            {attentionCount > 0 ? `${attentionCount} to handle` : "all clear"}
          </span>
        </div>
        {attentionCount === 0 ? (
          <div className="text-sm text-text-muted">
            Nothing is red or amber. The site is doing what it&apos;s supposed to.
          </div>
        ) : (
          <ul className="space-y-2">
            {attentionTiles.map((t) => {
              const tracked = (t.context ?? []).find((c) => c.kind === "tracked" && !!c.ref);
              return (
                <li key={`tile-${t.key}`} className="flex items-start gap-2 text-sm">
                  <span className={"h-2 w-2 rounded-full shrink-0 mt-1.5 " + dotBg(t.status)} />
                  <span className="flex-1 min-w-0">
                    <Link href={t.href} className="text-text-primary font-medium hover:underline">
                      {t.label}: {t.value}
                    </Link>
                    <span className="text-micro text-text-muted block leading-relaxed">{tilePlain(t)}</span>
                  </span>
                  {tracked ? (
                    <a
                      href={tracked.url ?? "#"}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-accent-brand hover:underline shrink-0 text-micro mt-0.5"
                    >
                      {tracked.ref}
                    </a>
                  ) : (
                    <FileThisButton
                      compact
                      source="cockpit_tile"
                      itemKey={t.key}
                      title={`${t.label} ${t.status.toUpperCase()}: ${t.value}`}
                      body={tileFileBody(t)}
                      severity={tileSeverity(t.status)}
                      labels={["area:infra"]}
                    />
                  )}
                </li>
              );
            })}
            {firingChecks.map((c) => (
              <li key={`check-${c.name}`} className="flex items-start gap-2 text-sm">
                <span className="h-2 w-2 rounded-full shrink-0 mt-1.5 bg-accent-danger" />
                <span className="flex-1 min-w-0">
                  <span className="text-text-primary font-medium block" title={c.message}>
                    {c.plain || spaced(c.name)}.
                  </span>
                </span>
                {c.issue_url ? (
                  <a
                    href={c.issue_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-accent-brand hover:underline shrink-0 text-micro mt-0.5"
                  >
                    #{c.issue}
                  </a>
                ) : (
                  <FileThisButton
                    compact
                    source="watchdog_check"
                    itemKey={c.name}
                    title={`[${c.severity}] ${c.name.replace(/_/g, " ")}`}
                    body={c.message}
                    severity={c.severity}
                    labels={["area:data"]}
                  />
                )}
              </li>
            ))}
            {failingFlows.map((f) => (
              <li key={`flow-${f.flow}`} className="flex items-start gap-2 text-sm">
                <span className="h-2 w-2 rounded-full shrink-0 mt-1.5 bg-accent-danger" />
                <span className="flex-1 min-w-0">
                  <span className="text-text-primary font-medium block">
                    {f.plain || spaced(f.flow)}.
                  </span>
                  {f.failing != null && f.checked != null && (
                    <span className="text-micro text-text-muted block leading-relaxed">
                      {f.failing} of the {f.checked} checked failed.
                    </span>
                  )}
                </span>
                {f.issue_url ? (
                  <a
                    href={f.issue_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-accent-brand hover:underline shrink-0 text-micro mt-0.5"
                  >
                    #{f.issue}
                  </a>
                ) : (
                  <FileThisButton
                    compact
                    source="flow_sentinel"
                    itemKey={f.flow}
                    title={`Flow failing: ${f.flow.replace(/_/g, " ")}`}
                    body={`${f.failing} failing of ${f.checked ?? "?"} checked in the ${f.flow} flow.`}
                    severity="P1"
                    labels={["area:infra"]}
                  />
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Detail strip: all health tiles */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {data.health.map((t) => (
          <div key={t.key} className={"rounded-xl border p-4 " + statusBg(t.status)}>
            {/* Card headline navigates to the drill-in; context badges below are
                their own links, so the card is NOT a single anchor (nested <a>). */}
            <Link href={t.href} className="block transition-colors hover:brightness-105">
              <div className="text-micro text-text-muted uppercase tracking-wider">{t.label}</div>
              <div className={"text-2xl font-bold mt-1 " + statusText(t.status)}>{t.value}</div>
              {t.detail && <div className="text-micro text-text-muted mt-1 leading-relaxed">{t.detail}</div>}
            </Link>
            {t.context && t.context.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1">
                {t.context.map((c) => (
                  <ContextBadge key={c.label} c={c} />
                ))}
              </div>
            )}
            {/* THE ACTION RULE (L2-128 Item 2c): non-green tiles always carry an action sentence. */}
            {(() => {
              const a = tileAction(t);
              if (!a) return null;
              const cls =
                a.tone === "danger"
                  ? "text-accent-danger"
                  : a.tone === "warn"
                    ? "text-kit-warn"
                    : "text-text-muted";
              return <div className={"mt-2 text-micro leading-relaxed " + cls}>{a.text}</div>;
            })()}
            {/* L2-142 Item 1 — a red/amber tile with no linked issue gets the
                one-tap rail. Tiles already tracked show their issue badge above. */}
            {(t.status === "red" || t.status === "amber") && !tileHasIssue(t) && (
              <div className="mt-2">
                <FileThisButton
                  compact
                  source="cockpit_tile"
                  itemKey={t.key}
                  title={`${t.label} ${t.status.toUpperCase()}: ${t.value}`}
                  body={tileFileBody(t)}
                  severity={tileSeverity(t.status)}
                  labels={["area:infra"]}
                />
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Middle: waiting on you */}
      <div className="rounded-xl border border-surface-border bg-surface-card p-4">
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-semibold text-text-primary">Waiting on you</h3>
          <span className="text-micro text-text-muted">
            {data.waiting_on_you.source === "github" ? "live from GitHub" : ""}
          </span>
        </div>
        {data.waiting_on_you.items.length === 0 ? (
          <div className="text-sm text-text-muted">Nothing waiting — you&apos;re clear.</div>
        ) : (
          <ul className="space-y-2">
            {data.waiting_on_you.items.map((w) => (
              <li key={w.ref} className="flex items-start gap-2 text-sm">
                <span className="text-micro font-mono text-text-muted mt-0.5 shrink-0">{w.ref}</span>
                <span className="text-text-secondary flex-1">{w.action}</span>
                {w.url && (
                  <a
                    href={w.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-accent-brand hover:underline shrink-0"
                  >
                    open
                  </a>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Bottom: quick eval queue */}
      <div className="rounded-xl border border-surface-border bg-surface-card p-4">
        <div className="flex items-center justify-between mb-1">
          <h3 className="text-sm font-semibold text-text-primary">Quick eval queue</h3>
          <div className="flex gap-3 text-micro">
            {/* L2-168: straight to the fast one-at-a-time queue. */}
            <Link
              href={adminHref(adminSection("content"), "proposed")}
              className="text-kit-accent hover:underline font-medium"
            >
              Review {evalQ.pending_eval_count} pending →
            </Link>
            {evalQ.applied_boosts_count != null && (
              <span
                className={
                  evalQ.eval_promote_enabled === false
                    ? "text-accent-danger"
                    : "text-text-secondary"
                }
                title={
                  evalQ.eval_promote_enabled === false
                    ? "Kill switch ON — applied steers are NOT affecting Discover"
                    : "All human-accepted steers currently live in Discover (within 14-day TTL) — a persistent total, not this label-pass session"
                }
              >
                {/* L2-169: "total" marks this as the persistent all-time count so it
                    never reads as a contradiction of the label-pass session strip's
                    "N live boosts this session". */}
                {evalQ.applied_boosts_count} live boost
                {evalQ.applied_boosts_count === 1 ? "" : "s"} total
                {evalQ.eval_promote_enabled === false ? " (off)" : ""}
              </span>
            )}
            {/* Item 1 — one-tap kill switch. Hidden when the state is unknown
                (#231 field absent) or the toggle endpoint 404s (#232 not
                deployed). Disabling confirms first — it zeroes all live boosts. */}
            {(() => {
              const ks = killSwitchView(evalQ.eval_promote_enabled, toggleUnavailable);
              if (!ks.visible) return null;
              return (
                <button
                  onClick={() => toggleEvalPromote(ks.enabled)}
                  disabled={toggleBusy}
                  title={
                    ks.enabled
                      ? "Kill switch: turn OFF live eval-promote steering"
                      : "Turn ON live eval-promote steering"
                  }
                  className={
                    "rounded-md px-2 py-0.5 text-micro font-medium disabled:opacity-50 " +
                    (ks.enabled
                      ? "bg-accent-danger/10 text-accent-danger hover:bg-accent-danger/20"
                      : "bg-accent-live/10 text-kit-accent hover:bg-accent-live/20")
                  }
                >
                  {toggleBusy ? "…" : ks.label}
                </button>
              );
            })()}
            <Link href={evalQ.bug_reports_href} className="text-kit-accent hover:underline">
              {evalQ.new_bug_reports} new bugs
            </Link>
          </div>
        </div>
        {/* Only an Accept steers Discover (`APPLIED_DECISIONS` in eval_promote.py):
            bounded, 14 days, and switched off with the control above. The live-boost
            count tracks accepted steers within that window. */}
        <p className="text-micro text-text-muted mb-2 leading-relaxed">
          Accept makes the suggested change in Discover for 14 days. Reject leaves the
          market where it is. Either answer teaches the scorer.
        </p>
        {verdictNotice && (
          <p
            role="status"
            className="mb-2 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-sm text-text-secondary"
          >
            {verdictNotice}
          </p>
        )}

        {evalQ.pending_eval_sample.length === 0 ? (
          <div className="text-sm text-text-muted">Nothing is waiting for your answer.</div>
        ) : (
          <ul className="space-y-1.5">
            {evalQ.pending_eval_sample.map((item) => (
              <li
                key={item.id}
                className="flex items-center gap-2 text-sm py-1.5 border-b border-surface-border last:border-0"
              >
                <span className="flex-1 min-w-0">
                  <span className="text-text-primary truncate block">
                    {item.item_name || `#${item.id}`}
                  </span>
                  <span className="text-micro text-text-muted">
                    Suggested: move {item.decision.includes("promote") ? "up" : "down"}
                    {item.category ? ` · ${item.category}` : ""}
                    {endsText(item.ends_at)}
                  </span>
                </span>
                <div className="flex gap-1 shrink-0">
                  <button
                    onClick={() => submitVerdict(item, "accept")}
                    disabled={busyId === item.id}
                    className="px-2 py-1 rounded-md text-micro font-medium bg-accent-live/10 text-kit-accent hover:bg-accent-live/20 disabled:opacity-50"
                  >
                    Accept
                  </button>
                  <button
                    onClick={() => submitVerdict(item, "reject")}
                    disabled={busyId === item.id}
                    className="px-2 py-1 rounded-md text-micro font-medium bg-accent-danger/10 text-accent-danger hover:bg-accent-danger/20 disabled:opacity-50"
                  >
                    Reject
                  </button>
                  <button
                    onClick={() => submitVerdict(item, "skip")}
                    disabled={busyId === item.id}
                    className="px-2 py-1 rounded-md text-micro font-medium text-text-muted hover:bg-surface-elevated disabled:opacity-50"
                  >
                    Skip
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Data-quality watchdog (L2-140 Item 1): P0/P1 alerts as a RED tile with
          the action sentence + filed-issue link. A firing alert can no longer
          be an "email-only P0" — it's on-screen and RED. Card is loud when
          alerting (danger border), quiet green when all checks pass. */}
      {dqw && (
        <div
          className={
            "rounded-xl border p-4 " +
            (dqw.status === "red"
              ? "border-accent-danger/40 bg-accent-danger/10"
              : "border-surface-border bg-surface-card")
          }
        >
          <div className="flex items-center justify-between mb-2">
            <h3 className="text-sm font-semibold text-text-primary flex items-center gap-2">
              <span className={"h-2 w-2 rounded-full shrink-0 " + dotBg(dqw.status)} />
              Data checks
            </h3>
            <span className={"text-micro font-medium " + statusText(dqw.status)}>
              {dqw.status === "red"
                ? `${dqw.alerts_fired ?? dqw.per_check.filter((c) => c.status === "red").length} alert${
                    (dqw.alerts_fired ?? dqw.per_check.length) === 1 ? "" : "s"
                  } on`
                : dqw.checks_run != null
                ? `${dqw.checks_passed ?? 0}/${dqw.checks_run} checks passing`
                : dqw.status === "unknown"
                ? "no reading"
                : "all clear"}
            </span>
          </div>
          {dqw.self_error && (
            <div className="mb-2 text-micro text-kit-warn leading-relaxed">
              ⚠ The checker itself had an error, so a green result here may be wrong until the next run.
            </div>
          )}
          {dqw.per_check.length === 0 ? (
            <div className="text-sm text-text-muted">
              {dqw.detail ||
                (dqw.status === "unknown"
                  ? "No result yet. The checks run every 2 hours."
                  : "All data-quality checks passing.")}
            </div>
          ) : (
            <ul className="space-y-1.5">
              {dqw.per_check.map((c) => (
                <li
                  key={c.name}
                  className="flex items-start gap-2 text-sm py-1 border-b border-surface-border last:border-0"
                >
                  <span
                    className={
                      "shrink-0 mt-0.5 rounded px-1.5 py-0.5 text-micro font-bold " +
                      (c.severity === "P0"
                        ? "bg-accent-danger/15 text-accent-danger"
                        : "bg-accent-warning/15 text-kit-warn")
                    }
                  >
                    {c.severity}
                  </span>
                  <span className="flex-1 min-w-0">
                    <span className="text-text-primary block">{c.plain || spaced(c.name)}</span>
                    {/* THE ACTION SENTENCE — what's wrong, from the check's message. */}
                    <span className="text-micro text-text-muted leading-relaxed block">
                      {c.message}
                    </span>
                  </span>
                  {c.issue_url ? (
                    <a
                      href={c.issue_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-accent-brand hover:underline shrink-0 mt-0.5"
                    >
                      #{c.issue}
                    </a>
                  ) : (
                    /* L2-142 Item 1 — was a dead "no issue" label; now the one-tap
                       rail so an email-only P0 becomes a filed issue in front of Alex. */
                    <span className="shrink-0 mt-0.5">
                      <FileThisButton
                        compact
                        source="watchdog_check"
                        itemKey={c.name}
                        title={`[${c.severity}] ${c.name.replace(/_/g, " ")}`}
                        body={c.message}
                        severity={c.severity}
                        labels={["area:data"]}
                      />
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Flow Sentinel scorecard (per-flow pass/fail; click → filed issue) */}
      {fs && (
        <div className="rounded-xl border border-surface-border bg-surface-card p-4">
          <div className="flex items-center justify-between mb-2">
            <h3 className="text-sm font-semibold text-text-primary">Page tests</h3>
            <span className={"text-micro font-medium " + statusText(fs.status)}>
              {fs.flows_total != null
                ? `${fs.flows_passed ?? 0} of ${fs.flows_total} passing`
                : "no reading"}
            </span>
          </div>
          {fs.per_flow.length === 0 ? (
            <div className="text-sm text-text-muted">
              {fs.detail || "No result yet."}
            </div>
          ) : (
            <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1.5">
              {fs.per_flow.map((f) => (
                <li key={f.flow} className="flex items-center gap-2 text-sm py-0.5">
                  <span className={"h-2 w-2 rounded-full shrink-0 " + dotBg(f.status)} />
                  <span className="text-text-secondary flex-1 truncate">
                    {f.status === "green" || f.skipped ? spaced(f.flow) : f.plain || spaced(f.flow)}
                    {f.skipped ? " (skipped)" : ""}
                  </span>
                  <span className="text-micro text-text-muted shrink-0">
                    {f.failing
                      ? `${f.failing} failing`
                      : f.checked != null
                      ? `${f.checked} ok`
                      : ""}
                  </span>
                  {f.issue_url && (
                    <a
                      href={f.issue_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-accent-brand hover:underline shrink-0"
                    >
                      #{f.issue}
                    </a>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
