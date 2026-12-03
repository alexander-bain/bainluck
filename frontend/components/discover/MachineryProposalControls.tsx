"use client";

import { useEffect, useState } from "react";
import { adminFetchJSON } from "@/lib/adminFetch";
import type { FeedItem, FeedRoundupContract } from "@/lib/types";

export const MACHINERY_PROPOSAL_PREFIX = "roundup:machinery-";

export type ProposalLabel = "keep" | "kill";

export interface MachineryProposalVerdict {
  grouping_id: string;
  label: ProposalLabel;
  why?: string | null;
  review_day?: string;
}

export interface MachineryProposalSubmitPayload {
  grouping_id: string;
  label: ProposalLabel;
  why?: string;
  title?: string;
  member_ids: number[];
  member_names: string[];
}

export type MachineryProposalSubmitHandler = (
  payload: MachineryProposalSubmitPayload
) => Promise<void> | void;

export interface ExtractedProposedGrouping {
  grouping_id: string;
  slug: string;
  title: string;
  member_ids: number[];
  member_names: string[];
  contract: FeedRoundupContract;
  items: FeedItem[];
}

export function isProposedMachineryGrouping(
  bundleId: string | null | undefined,
  contract: FeedRoundupContract | null | undefined
): boolean {
  return (
    typeof bundleId === "string" &&
    bundleId.startsWith(MACHINERY_PROPOSAL_PREFIX) &&
    Boolean(contract?.machinery_card)
  );
}

export function extractMemberMeta(items: FeedItem[] | null | undefined): {
  memberIds: number[];
  memberNames: string[];
} {
  const memberIds: number[] = [];
  const memberNames: string[] = [];
  if (!Array.isArray(items)) return { memberIds, memberNames };
  for (const member of items) {
    const data = member?.data as
      | { id?: number; name?: string; title?: string }
      | undefined;
    if (!data) continue;
    if (typeof data.id === "number" && !memberIds.includes(data.id)) {
      memberIds.push(data.id);
    }
    const label = String(data.name ?? data.title ?? "").trim();
    if (label) {
      memberNames.push(label);
    }
  }
  return { memberIds, memberNames };
}

export function extractProposedGroupingsFromFeed(
  items: FeedItem[] | null | undefined
): ExtractedProposedGrouping[] {
  if (!Array.isArray(items)) return [];
  const out: ExtractedProposedGrouping[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    if (item?.type !== "bundle" || !item.data) continue;
    const bundle = item.data as {
      id?: string;
      title?: string;
      items?: FeedItem[];
      roundup?: FeedRoundupContract | null;
    };
    const groupingId = typeof bundle.id === "string" ? bundle.id : "";
    const contract = bundle.roundup ?? null;
    if (!isProposedMachineryGrouping(groupingId, contract) || !contract) continue;
    if (seen.has(groupingId)) continue;
    seen.add(groupingId);
    const card = contract.machinery_card;
    const slug =
      (card?.slug || groupingId.replace(/^roundup:/, "")).trim() || groupingId;
    const title = (card?.title || bundle.title || slug).trim();
    const { memberIds, memberNames } = extractMemberMeta(bundle.items);
    out.push({
      grouping_id: groupingId,
      slug,
      title,
      member_ids: memberIds,
      member_names: memberNames,
      contract,
      items: Array.isArray(bundle.items) ? bundle.items : [],
    });
  }
  return out;
}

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
      onSaved?.({ grouping_id: groupingId, ...next });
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
