"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import useSWR from "swr";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import NeedsAdminSecret from "@/components/admin/NeedsAdminSecret";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminErrorSummary } from "@/lib/adminHealthStatus";
import { destructiveRequest } from "@/lib/destructiveToken";
import { trackEvent } from "@/lib/analytics";
import {
  INITIAL_SESSION,
  forgetVerdict,
  isReversible,
  keyToAction,
  navigate,
  progressLabel,
  recordVerdict,
  reconcileVerdict,
  rollbackVerdict,
  type Verdict,
} from "@/lib/teamClusterSession";

interface Member {
  id: number;
  name: string;
  slug: string;
  recent_events: number;
  total_events: number;
  mappings: number;
}
interface Recommendation {
  action: Verdict;
  canonical_id: number;
  fold_ids: number[];
  reason: string;
}
interface Cluster {
  cluster_key: string;
  sport_key: string | null;
  espn_id: string | null;
  status: string;
  reason: string;
  members: Member[];
  member_ids: number[];
  recommended: Recommendation;
}

const VERDICT_LABEL: Record<Verdict, string> = {
  merge: "Merge",
  keep_separate: "Keep separate",
  defer: "Decide later",
};

const KEY = "font-mono font-semibold text-text-secondary";

export default function TeamDuplicatesView() {
  const { secret, mode } = useAdminAuth();
  // The server takes these from the typed secret only; `NeedsAdminSecret` says so.
  const canSave = mode !== "account";

  const { data, error } = useSWR(
    secret ? ["team-clusters-pending", secret] : null,
    () => adminFetchJSON<{ items?: Cluster[] }>("/api/admin/team-clusters/pending", secret)
  );

  const [session, setSession] = useState(INITIAL_SESSION);
  // Chosen canonical per cluster (defaults to the recommendation). Keyed by
  // cluster_key so it survives arrow navigation.
  const [canonicalPick, setCanonicalPick] = useState<Record<string, number>>({});
  // A merge deletes rows for good, so it is asked twice: this holds the group
  // whose merge has been asked for and not yet confirmed.
  const [confirming, setConfirming] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const uidRef = useRef(0);
  const undoing = useRef(false);

  // On a phone "are you sure?" opens under the bottom bar, so bring it into sight.
  const confirmBox = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (confirming) confirmBox.current?.scrollIntoView?.({ block: "nearest" });
  }, [confirming]);

  const items = data?.items ?? [];
  const total = items.length;
  const current: Cluster | null = items[session.index] ?? null;

  const selectedCanonical = current
    ? canonicalPick[current.cluster_key] ?? current.recommended.canonical_id
    : null;

  const handleVerdict = useCallback(
    (verdict: Verdict) => {
      if (!current || !secret || !canSave) return;
      const clusterKey = current.cluster_key;
      // Arrow-nav can land back on an already-decided cluster — never double-record.
      if (session.history.some((h) => h.clusterKey === clusterKey)) return;

      if (verdict === "merge" && confirming !== clusterKey) {
        setNotice(null);
        setConfirming(clusterKey);
        return;
      }
      setConfirming(null);
      setNotice(null);

      const canonicalId = canonicalPick[clusterKey] ?? current.recommended.canonical_id;
      const foldIds =
        verdict === "merge" ? current.member_ids.filter((id) => id !== canonicalId) : [];

      const uid = ++uidRef.current;
      // Optimistic advance: the next cluster slides in immediately. A verdict the
      // server did not take brings this one back, with the reason.
      setSession((s) =>
        recordVerdict(s, {
          uid,
          clusterKey,
          verdict,
          reversible: isReversible(verdict),
          pending: true,
        })
      );

      (async () => {
        // Destructive: a `merge` verdict re-points FKs and deletes the stub
        // rows via the team_merge rail, and is NOT reversible by /undo.
        const result = await destructiveRequest("/api/admin/team-clusters/verdict", secret, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            cluster_key: clusterKey,
            verdict,
            sport_key: current.sport_key,
            canonical_id: verdict === "merge" ? canonicalId : null,
            fold_ids: foldIds,
            member_ids: current.member_ids,
            reason: current.recommended.reason,
          }),
        });
        if (!result.ok) {
          setSession((s) => rollbackVerdict(s, uid));
          setNotice(result.message);
          return;
        }
        trackEvent("team_cluster_verdict", {
          verdict,
          cluster_key: clusterKey,
          sport: current.sport_key || undefined,
          status: current.status,
          followed_recommendation: verdict === current.recommended.action,
          surface: "team_clusters",
        });
        setSession((s) => reconcileVerdict(s, uid));
      })();
    },
    [current, secret, canSave, session.history, canonicalPick, confirming]
  );

  const handleUndo = useCallback(async () => {
    const last = session.history[session.history.length - 1];
    if (!last || !secret || !canSave || undoing.current) return;
    setConfirming(null);
    if (last.pending) {
      setNotice("The last one is still being saved. Try undo again in a moment.");
      return;
    }
    undoing.current = true;
    const result = await destructiveRequest<{ reversible?: boolean }>(
      "/api/admin/team-clusters/undo",
      secret,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cluster_key: last.clusterKey }),
      }
    );
    undoing.current = false;
    if (!result.ok) {
      setNotice(result.message);
      return;
    }
    if (last.reversible) {
      setSession((s) => rollbackVerdict(s, last.uid));
      setNotice(null);
    } else {
      setSession((s) => forgetVerdict(s, last.uid));
      setNotice("The record of that merge was removed. The teams stay merged: a merge cannot be reversed.");
    }
  }, [session, secret, canSave]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      // A held key repeats, and a repeated "m" would answer its own "are you sure?".
      if (e.repeat && !e.key.startsWith("Arrow")) return;
      if (e.key === "Escape") {
        setConfirming(null);
        return;
      }
      // Number keys pick the canonical among the current cluster's members.
      if (current && /^[1-9]$/.test(e.key)) {
        const idx = parseInt(e.key, 10) - 1;
        const m = current.members[idx];
        if (m) setCanonicalPick((p) => ({ ...p, [current.cluster_key]: m.id }));
        return;
      }
      const action = keyToAction(e.key);
      if (!action) return;
      if (action === "merge" || action === "keep_separate" || action === "defer") {
        handleVerdict(action);
      } else if (action === "undo") {
        void handleUndo();
      } else if (action === "next" || action === "prev") {
        setConfirming(null);
        setSession((s) => navigate(s, action, total));
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [handleVerdict, handleUndo, total, current]);

  if (error)
    return (
      <p role="alert" className="text-sm text-accent-danger">
        The list could not be loaded. {adminErrorSummary(error)}
      </p>
    );
  if (!data) return <p className="text-sm text-text-muted">Loading…</p>;

  const noticeLine = notice && (
    <p
      role="status"
      className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-sm text-text-secondary-strong"
    >
      {notice}
    </p>
  );
  const undoButton = (
    <button
      type="button"
      onClick={() => void handleUndo()}
      disabled={!canSave || session.history.length === 0}
      className="min-h-[36px] text-sm font-medium text-text-secondary-strong hover:text-text-primary disabled:opacity-40"
    >
      Undo last (u)
    </button>
  );

  if (!current) {
    return (
      <div className="max-w-3xl space-y-3">
        <h2 className="text-lg font-bold text-text-primary">
          {total === 0 ? "No team duplicates waiting" : "All done"}
        </h2>
        {total > 0 && <p className="text-sm text-text-secondary">{progressLabel(session, total)}.</p>}
        {noticeLine}
        {session.history.length > 0 && undoButton}
      </div>
    );
  }

  const rec = current.recommended;
  const canonical = current.members.find((m) => m.id === selectedCanonical);
  const folding = current.members.filter((m) => m.id !== selectedCanonical);
  const askingToMerge = confirming === current.cluster_key;

  return (
    <div className="max-w-3xl space-y-4">
      <div>
        <div className="flex items-baseline justify-between gap-3">
          <h2 className="text-lg font-bold text-text-primary">Are these the same team?</h2>
          <span className="shrink-0 font-mono text-sm text-text-muted">
            {session.index + 1} / {total}
          </span>
        </div>
        <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
          Pick the row to keep, then merge the others into it, or say they are different teams.
        </p>
        <p className="mt-1 font-mono text-xs text-text-muted" data-testid="progress-strip">
          {progressLabel(session, total)}
        </p>
      </div>

      <NeedsAdminSecret action="Saving a decision here" />
      {noticeLine}

      <div className="rounded-xl border border-surface-border bg-surface-card p-4 md:p-5">
        <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded-full bg-surface-elevated px-2 py-0.5 font-bold uppercase tracking-wider text-text-secondary-strong">
            {current.sport_key || "unknown"}
          </span>
          {current.espn_id && <span className="font-mono text-text-muted">espn_id {current.espn_id}</span>}
          <span className="ml-auto font-mono text-text-muted">{current.status}</span>
        </div>

        <p
          className={`mb-4 rounded-lg px-3 py-2 text-sm ${
            rec.action === "merge"
              ? "bg-accent-brand/10 text-kit-accent"
              : rec.action === "keep_separate"
                ? "bg-accent-warning/10 text-kit-warn"
                : "bg-surface-elevated text-text-secondary-strong"
          }`}
        >
          <span className="font-semibold">Suggested: {VERDICT_LABEL[rec.action]}.</span> {rec.reason}
        </p>

        <div className="space-y-2">
          {current.members.map((m, i) => {
            const isCanonical = m.id === selectedCanonical;
            return (
              <button
                key={m.id}
                type="button"
                aria-pressed={isCanonical}
                onClick={() => {
                  setConfirming(null);
                  setCanonicalPick((p) => ({ ...p, [current.cluster_key]: m.id }));
                }}
                className={`w-full rounded-lg border px-3 py-2 text-left transition-colors ${
                  isCanonical
                    ? "border-accent-brand bg-accent-brand/5 ring-1 ring-accent-brand/30"
                    : "border-surface-border bg-surface-card hover:bg-surface-elevated"
                }`}
              >
                <div className="flex items-center gap-2">
                  <span className="w-4 font-mono text-xs text-text-muted">{i + 1}</span>
                  <span className="font-semibold text-text-primary">{m.name}</span>
                  {isCanonical && (
                    <span className="text-micro font-bold uppercase tracking-wider text-kit-accent">keep</span>
                  )}
                  <span className="ml-auto font-mono text-xs text-text-muted">id {m.id}</span>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 pl-6 font-mono text-xs text-text-muted">
                  <span>/{m.slug}</span>
                  <span>{m.recent_events} recent</span>
                  <span>{m.total_events} total events</span>
                  <span>{m.mappings} mappings</span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {askingToMerge ? (
        <div
          ref={confirmBox}
          role="alertdialog"
          aria-label="Confirm merge"
          className="scroll-mb-24 rounded-xl border border-accent-warning bg-accent-warning/10 p-4"
        >
          <p className="text-sm font-semibold text-text-primary">
            Merge {folding.map((m) => m.name).join(" and ")} into {canonical?.name ?? "the kept row"} (id {selectedCanonical})?
          </p>
          <p className="mt-1 text-sm text-text-secondary-strong">
            {folding.length === 1 ? "The other row is" : `The other ${folding.length} rows are`} deleted. A merge cannot be reversed.
          </p>
          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={() => handleVerdict("merge")}
              className="min-h-[44px] flex-1 rounded-lg bg-text-primary px-4 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90"
            >
              Yes, merge (m)
            </button>
            <button
              type="button"
              onClick={() => setConfirming(null)}
              className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-4 text-sm font-semibold text-text-secondary-strong hover:bg-surface-elevated"
            >
              Cancel (Esc)
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-2 sm:flex-row sm:gap-3">
          <button
            type="button"
            onClick={() => handleVerdict("merge")}
            disabled={!canSave}
            className="min-h-[44px] flex-1 rounded-lg bg-text-primary px-4 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            Same team: merge (m)
          </button>
          <button
            type="button"
            onClick={() => handleVerdict("keep_separate")}
            disabled={!canSave}
            className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-4 text-sm font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-40"
          >
            Different teams (k)
          </button>
          <button
            type="button"
            onClick={() => handleVerdict("defer")}
            disabled={!canSave}
            className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-4 text-sm font-semibold text-text-secondary-strong hover:bg-surface-elevated disabled:opacity-40"
          >
            Decide later (d)
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-text-muted">
        {undoButton}
        <span className="hidden md:inline">
          <kbd className={KEY}>1–9</kbd> pick the row to keep
        </span>
        <span className="hidden md:inline">
          <kbd className={KEY}>← →</kbd> look at others
        </span>
      </div>
    </div>
  );
}
