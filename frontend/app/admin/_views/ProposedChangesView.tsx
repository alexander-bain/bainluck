"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import useSWR from "swr";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import NeedsAdminSecret from "@/components/admin/NeedsAdminSecret";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminErrorSummary, saveFailure } from "@/lib/adminHealthStatus";
import { destructiveRequest } from "@/lib/destructiveToken";
import { trackEvent } from "@/lib/analytics";
import { cardSumReason, renderedPercent } from "@/lib/renderedPercent";
import { cardSumExplanation } from "@/lib/cardSum";
import {
  INITIAL_SESSION,
  keyToAction,
  recordVerdict,
  reconcileVerdict,
  rollbackVerdict,
  navigate,
  sessionTotals,
  progressLabel,
  verdictRefusal,
  refusalMessage,
  type Verdict,
} from "@/lib/labelPassSession";

const KEY = "font-mono font-semibold text-text-secondary-strong";

export default function ProposedChangesView() {
  const { secret, mode } = useAdminAuth();
  // Undo deletes a saved answer, which the server takes from the typed secret only.
  const canUndo = mode !== "account";

  const { data, error, mutate } = useSWR(
    secret ? ["label-pass-pending", secret] : null,
    () => adminFetchJSON("/api/admin/label-pass/pending", secret)
  );

  // #1542/#1873: what the server did not take, and why. The session already rolls
  // the optimistic tap back; without this the same card silently returned.
  const [notice, setNotice] = useState<string | null>(null);

  // L2-168: the whole session is a pure state machine (labelPassSession.ts) so
  // the velocity logic is node-testable; this component is a thin wiring shell.
  const [session, setSession] = useState(INITIAL_SESSION);
  const uidRef = useRef(0);
  const undoing = useRef(false);

  const items = (data as Record<string, unknown[]>)?.items || [];
  const total = items.length;

  // #1542: lifecycle-safety summary — how many stale proposals were retired /
  // quarantined before Alex ever saw them, and any already-applied verdict now
  // on a stale market (review only, never auto-deleted).
  const lifecycle = data as {
    retired?: { count?: number; reasons?: Record<string, number> };
    quarantined?: { count?: number; reasons?: Record<string, number> };
    stale_applied_review?: { count?: number; reasons?: Record<string, number> };
  } | undefined;
  const retiredCount = lifecycle?.retired?.count || 0;
  const quarantinedCount = lifecycle?.quarantined?.count || 0;
  const staleAppliedCount = lifecycle?.stale_applied_review?.count || 0;
  const reasonSummary = (reasons?: Record<string, number>) =>
    Object.entries(reasons || {})
      .sort((a, b) => b[1] - a[1])
      .map(([k, v]) => `${k}: ${v}`)
      .join(" · ");
  const current = (items[session.index] as Record<string, unknown> | null) || null;
  const totals = sessionTotals(session);

  const handleVerdict = useCallback(
    (verdict: Verdict) => {
      if (!current || !secret) return;
      const c = current as Record<string, unknown>;
      const decisionId = c.id as number;
      // Arrow-navigation can land back on an already-decided card — never double-record.
      if (session.history.some((h) => h.id === decisionId)) return;

      const uid = ++uidRef.current;
      // Optimistic advance: the next card slides in immediately (no spinner-per-verdict).
      setSession((s) =>
        recordVerdict(s, { uid, id: decisionId, verdict, applied: false, pending: true })
      );

      (async () => {
        try {
          const res = (await adminFetchJSON("/api/admin/label-pass/verdict", secret, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ decision_id: decisionId, verdict, features: c.features || {} }),
          })) as { new_id?: number; applied?: boolean } | null;
          // #222: `applied` reflects reality — true only when an Accept applied a
          // live Discover-ranking term (kill switch on), false otherwise.
          const applied = verdict === "accept" ? Boolean(res?.applied) : false;
          trackEvent("eval_verdict", {
            verdict,
            decision_id: decisionId,
            proposal: ((c.decision as string) || "").replace("llm_proposed_", "") || undefined,
            item_name: (c.item_name as string) || undefined,
            category: (c.category as string) || undefined,
            applied,
            surface: "label_pass",
          });
          setSession((s) => reconcileVerdict(s, uid, { newId: res?.new_id, applied }));
          setNotice(null);
        } catch (e) {
          console.error(e);
          // POST failed — drop the phantom verdict and step back so it can be retried.
          setSession((s) => rollbackVerdict(s, uid));
          const reason = verdictRefusal(e);
          setNotice(
            reason
              ? `Not saved: ${refusalMessage(reason)}`
              : `${saveFailure("Not saved.", e)} This card is back so you can try again.`
          );
          // A drift refusal means our copy of the card is out of date, so the
          // retry must be against a fresh one — otherwise the next keystroke
          // posts the same stale fingerprint and bounces again.
          if (reason === "card_drifted") void mutate();
        }
      })();
    },
    [current, secret, session.history, mutate]
  );

  // #222 server-side undo: delete the verdict row so any applied ranking boost
  // is reverted and the proposal returns to the pending queue. The screen goes
  // back only once the server has done it.
  const handleUndo = useCallback(async () => {
    const last = session.history[session.history.length - 1];
    if (!last || !secret || !canUndo || undoing.current) return;
    if (last.pending) {
      setNotice("The last one is still being saved. Try undo again in a moment.");
      return;
    }
    if (last.newId != null) {
      undoing.current = true;
      const result = await destructiveRequest("/api/admin/label-pass/undo", secret, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision_id: last.newId }),
      });
      undoing.current = false;
      if (!result.ok) {
        setNotice(result.message);
        return;
      }
    }
    setSession((s) => rollbackVerdict(s, last.uid));
    setNotice(null);
  }, [session, secret, canUndo]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      const action = keyToAction(e.key);
      if (!action) return;
      if (action === "accept" || action === "reject" || action === "skip") {
        if (e.key === " ") e.preventDefault();
        handleVerdict(action);
      } else if (action === "undo") {
        void handleUndo();
      } else if (action === "next" || action === "prev") {
        setSession((s) => navigate(s, action, total));
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [handleVerdict, handleUndo, total]);

  if (error)
    return (
      <p role="alert" className="text-sm text-accent-danger">
        The list could not be loaded. {adminErrorSummary(error)}
      </p>
    );
  if (!data) return <p className="text-sm text-text-muted">Loading…</p>;

  const noticeLine = notice ? (
    <p
      role="status"
      data-testid="verdict-refusal"
      className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-sm leading-relaxed text-text-secondary-strong"
    >
      {notice}
    </p>
  ) : null;
  const undoButton = (
    <button
      type="button"
      onClick={() => void handleUndo()}
      disabled={!canUndo || session.history.length === 0}
      className="min-h-[36px] text-sm font-medium text-text-secondary-strong hover:text-text-primary disabled:opacity-40"
    >
      Undo last (u)
    </button>
  );

  const lifecycleBanner = (retiredCount > 0 || quarantinedCount > 0 || staleAppliedCount > 0) ? (
    <div
      data-testid="lifecycle-summary"
      className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs text-text-secondary-strong leading-relaxed"
    >
      <span className="font-semibold text-text-primary">Left out because they are out of date:</span>{" "}
      {retiredCount} retired
      {retiredCount > 0 && lifecycle?.retired?.reasons && (
        <span className="text-text-muted"> ({reasonSummary(lifecycle.retired.reasons)})</span>
      )}
      {" · "}{quarantinedCount} quarantined
      {quarantinedCount > 0 && lifecycle?.quarantined?.reasons && (
        <span className="text-text-muted"> ({reasonSummary(lifecycle.quarantined.reasons)})</span>
      )}
      {staleAppliedCount > 0 && (
        <span className="text-accent-danger">
          {" · "}{staleAppliedCount} applied verdict{staleAppliedCount === 1 ? "" : "s"} now stale — review
        </span>
      )}
    </div>
  ) : null;

  if (!current) {
    return (
      <div className="max-w-2xl space-y-3">
        <h2 className="text-lg font-bold text-text-primary">
          {total === 0 ? "No proposed changes waiting" : "All done"}
        </h2>
        {lifecycleBanner}
        {total > 0 && <p className="text-sm text-text-secondary">{progressLabel(session, total)}.</p>}
        {noticeLine}
        {session.history.length > 0 && (
          <>
            {undoButton}
            <NeedsAdminSecret action="Undo" />
          </>
        )}
        <div className="space-y-1">
          {session.history.map((h) => (
            <div key={h.uid} className="text-xs text-text-muted">
              #{h.id} → {h.verdict}
              {h.applied ? " · applied" : ""}
            </div>
          ))}
        </div>
      </div>
    );
  }

  const item = current as Record<string, unknown>;
  const proposal = ((item.decision as string) || "").replace("llm_proposed_", "") || "unknown";
  const direction = proposal === "promote" ? "up" : "down";
  const features = (item.features || {}) as Record<string, unknown>;
  const featureNum = (key: string): number | null => {
    const v = features[key];
    return typeof v === "number" ? v : null;
  };
  const servedOutcomes = (Array.isArray(features.outcomes) ? features.outcomes : []) as Array<{
    name?: string | null;
    probability?: number | null;
    rendered_percent?: number | null;
  }>;
  // ── #2060: read the SERVED percent, do not re-round the leader float ────────
  //
  // The shared arm of `contracts/rendered_percent.json`. The server takes this
  // card's drift fingerprint at exactly this resolution, so an inline copy here
  // is a second implementation of a cross-runtime rule (#1933) — and since #2060
  // the card-level rule can move the leader by a point (a pair summing to 1.01
  // renders 70/30, not 71/31). Rounding `features.probability` here would print
  // 71 against a digest taken over 70, and refuse the verdict for a drift nobody
  // could see. `renderedPercent` remains the fallback for a pre-#2060 payload.
  const servedPct = servedOutcomes[0]?.rendered_percent;
  const pct = servedPct != null ? servedPct : renderedPercent(featureNum("probability"));
  const probPct = pct != null ? `${pct}%` : "—";
  // #2088. The SERVED reason is authoritative — including when it is null, which
  // means "checked, and these do total 100". So the fallback keys on the KEY
  // BEING ABSENT (a payload minted before this shipped), never on the value being
  // falsy: `?? derive()` would quietly re-derive on every correct card and make
  // the server's answer decorative.
  const sumExplanation = cardSumExplanation(
    "card_sum_reason" in features
      ? features.card_sum_reason
      : cardSumReason(servedOutcomes.map((o) => o.probability ?? null))
  );
  const commenceLabel = (() => {
    const iso = features.commence_time;
    if (typeof iso !== "string") return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    return d.toLocaleString(undefined, {
      weekday: "short", month: "short", day: "numeric",
      hour: "numeric", minute: "2-digit",
    });
  })();

  return (
    <div className="max-w-2xl space-y-4">
      <div>
        <div className="flex items-baseline justify-between gap-3">
          <h2 className="text-lg font-bold text-text-primary">Should Discover change this?</h2>
          <span className="shrink-0 font-mono text-sm text-text-muted">{session.index + 1} / {total}</span>
        </div>
        {/* Only an Accept steers (`APPLIED_DECISIONS`), in the direction suggested.
            This used to say Accept always promotes and Reject suppresses. */}
        <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
          Accept moves this market {direction} in Discover for 14 days. Reject leaves it where it is. Either
          answer teaches the scorer.
        </p>
        {/* L2-168 session progress strip — live counts reflect accepts in real time */}
        <div className="mt-1 font-mono text-xs text-text-muted" data-testid="progress-strip">
          {progressLabel(session, total)}
          {totals.applied > 0 && (
            // L2-169: "this session" disambiguates from the cockpit's persistent
            // all-time applied-boosts count (they are different numbers by design).
            <span className="ml-2 text-kit-accent">● {totals.applied} live boost{totals.applied === 1 ? "" : "s"} this session</span>
          )}
        </div>
      </div>

      {noticeLine}
      {lifecycleBanner}

      {/* Card */}
      <div className="rounded-xl border border-surface-border bg-surface-card p-4 md:p-5">
        <div className="flex items-center gap-2 mb-2">
          <span className={`text-xs font-bold uppercase tracking-wider px-2 py-0.5 rounded-full ${
            proposal === "promote" ? "bg-accent-brand/10 text-kit-accent" : "bg-accent-warning/10 text-kit-warn"
          }`}>
            Suggested: move {direction}
          </span>
          <span className="text-xs text-text-muted">{item.category as string}</span>
          <span className="ml-auto font-mono text-lg font-bold text-text-primary">{probPct}</span>
        </div>
        <h3 className="text-lg font-semibold text-text-primary mb-2 leading-tight">{item.item_name as string}</h3>
        {!!item.admin_notes && (
          <p className="text-sm text-text-secondary leading-relaxed mb-3">{item.admin_notes as string}</p>
        )}
        {/* #2060 item 1 — the served field, rendered from the SERVER's percents so
            a two-outcome card cannot print 101. */}
        {servedOutcomes.length > 1 && (
          <div className="space-y-1 mb-3">
            {servedOutcomes.slice(0, 4).map((o, i) => (
              <div key={i} className="flex items-center justify-between text-sm">
                <span className="text-text-secondary truncate flex-1 mr-2">{o.name || "Outcome"}</span>
                <span className="font-mono text-text-primary">
                  {o.rendered_percent != null
                    ? `${o.rendered_percent}%`
                    : (() => {
                        const p = renderedPercent(o.probability ?? null);
                        return p == null ? "--" : `${p}%`;
                      })()}
                </span>
              </div>
            ))}
            {/* #2088 — an unexplained non-100 is the defect; a labelled one is a
                fact. The reason is SERVED (`card_sum_reason`); `cardSumReason`
                is the fallback for a payload minted before it was, exactly as
                `renderedPercent` is above. */}
            {sumExplanation && (
              <p
                className="text-xs text-text-muted leading-relaxed pt-1"
                data-testid="card-sum-explanation"
              >
                {sumExplanation}
              </p>
            )}
          </div>
        )}
        <div className="flex gap-4 text-xs text-text-muted">
          {/* #2060 item 2 — a probability is ungradeable without a when. */}
          {commenceLabel && <span>Starts {commenceLabel}</span>}
          {featureNum("movement_24h") != null && (
            <span>24h: {featureNum("movement_24h")! > 0 ? "+" : ""}{(featureNum("movement_24h")! * 100).toFixed(1)}pts</span>
          )}
          {featureNum("volume_24h") != null && (
            <span>Vol: ${Math.round(featureNum("volume_24h")! / 1000)}K</span>
          )}
          {!!item.archetype && <span>{item.archetype as string}</span>}
        </div>
      </div>

      {/* Actions — optimistic (never disabled; the next card slides in on click) */}
      <div className="flex gap-2 sm:gap-3">
        <button
          type="button"
          onClick={() => handleVerdict("accept")}
          className="min-h-[44px] flex-1 rounded-lg bg-text-primary px-3 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90"
        >
          Accept (a)
        </button>
        <button
          type="button"
          onClick={() => handleVerdict("reject")}
          className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-3 text-sm font-semibold text-text-primary hover:bg-surface-elevated"
        >
          Reject (r)
        </button>
        <button
          type="button"
          onClick={() => handleVerdict("skip")}
          className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-3 text-sm font-semibold text-text-secondary-strong hover:bg-surface-elevated"
        >
          Skip (s)
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-text-muted">
        {undoButton}
        <span className="hidden md:inline">
          <kbd className={KEY}>← →</kbd> look at others
        </span>
      </div>
      {session.history.length > 0 && <NeedsAdminSecret action="Undo" />}
    </div>
  );
}
