"use client";

import { useEffect, useState } from "react";
import { adminFetchJSON } from "@/lib/adminFetch";
import type {
  MachineryProposalSubmitHandler,
  MachineryProposalSubmitPayload,
  MachineryProposalVerdict,
  ProposalLabel,
} from "@/lib/machineryProposals";

export type {
  ExtractedProposedGrouping,
  MachineryProposalSubmitHandler,
  MachineryProposalSubmitPayload,
  MachineryProposalVerdict,
  ProposalLabel,
} from "@/lib/machineryProposals";

export function ProposedGroupingBadge() {
  return (
    <span
      data-testid="machinery-proposed-badge"
      className="inline-flex items-center rounded-full border border-accent-brand/30 bg-accent-brand/10 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-accent-brand"
    >
      Proposed
    </span>
  );
}

export function MachineryProposalFeedbackBar({
  groupingId,
  title,
  memberIds,
  memberNames,
  verdict,
  secret,
  onSubmit,
  onSaved,
}: {
  groupingId: string;
  title?: string;
  memberIds: number[];
  memberNames: string[];
  verdict?: { label: ProposalLabel; why?: string | null } | null;
  secret?: string;
  onSubmit?: MachineryProposalSubmitHandler;
  onSaved?: (saved: MachineryProposalVerdict) => void;
}) {
  const [why, setWhy] = useState(verdict?.why ?? "");
  const [saving, setSaving] = useState<ProposalLabel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [localVerdict, setLocalVerdict] = useState<{
    label: ProposalLabel;
    why?: string | null;
  } | null>(verdict ?? null);

  useEffect(() => {
    setLocalVerdict(verdict ?? null);
    setWhy(verdict?.why ?? "");
  }, [verdict]);

  async function handleChoose(label: ProposalLabel) {
    if (saving) return;
    setSaving(label);
    setError(null);
    const trimmedWhy = why.trim();
    const payload: MachineryProposalSubmitPayload = {
      grouping_id: groupingId,
      label,
      ...(trimmedWhy ? { why: trimmedWhy } : {}),
      ...(title ? { title } : {}),
      member_ids: memberIds,
      member_names: memberNames,
    };
    try {
      if (onSubmit) {
        await onSubmit(payload);
      } else {
        await adminFetchJSON("/api/admin/ranking-judgments/machinery-proposals", secret ?? "", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      }
      const next = { label, why: trimmedWhy || null };
      setLocalVerdict(next);
      onSaved?.({
        grouping_id: groupingId,
        ...next,
        title: title ?? null,
        member_ids: memberIds,
        member_names: memberNames,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save verdict");
    } finally {
      setSaving(null);
    }
  }

  return (
    <div
      data-testid={`proposal-feedback-bar-${groupingId}`}
      className="mt-2 space-y-2 rounded-xl border border-surface-border bg-surface-card p-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          data-testid="proposal-keep-btn"
          disabled={saving !== null}
          onClick={() => void handleChoose("keep")}
          className={`flex-1 rounded-button border px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-60 ${
            localVerdict?.label === "keep"
              ? "border-accent-brand bg-accent-brand text-white"
              : "border-surface-border bg-surface-elevated text-text-primary hover:border-accent-brand/50"
          }`}
        >
          {saving === "keep" ? "Saving…" : localVerdict?.label === "keep" ? "Kept ✓" : "Keep"}
        </button>
        <button
          type="button"
          data-testid="proposal-kill-btn"
          disabled={saving !== null}
          onClick={() => void handleChoose("kill")}
          className={`flex-1 rounded-button border px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-60 ${
            localVerdict?.label === "kill"
              ? "border-accent-danger bg-accent-danger text-white"
              : "border-surface-border bg-surface-elevated text-text-primary hover:border-accent-danger/50"
          }`}
        >
          {saving === "kill" ? "Saving…" : localVerdict?.label === "kill" ? "Killed ✕" : "Kill"}
        </button>
      </div>
      <input
        type="text"
        data-testid="proposal-why-input"
        value={why}
        maxLength={300}
        onChange={(e) => setWhy(e.target.value)}
        placeholder="Why? (optional)"
        aria-label="Why? (optional)"
        className="w-full rounded-lg border border-surface-border bg-surface-primary px-2.5 py-1.5 text-xs text-text-primary placeholder:text-text-muted focus:border-accent-brand focus:outline-none"
      />
      {error && (
        <div
          data-testid="proposal-feedback-error"
          className="text-[11px] font-medium text-accent-danger"
        >
          {error}
        </div>
      )}
    </div>
  );
}
