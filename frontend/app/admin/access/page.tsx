"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { AdminSectionHeader } from "@/components/admin/AdminSectionPage";
import HelperWorkAndPayouts from "@/components/admin/HelperWorkAndPayouts";
import InviteLinks from "@/components/admin/InviteLinks";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminSection } from "@/lib/adminSections";

interface AccessAccountRow {
  id: number;
  email: string | null;
  display_name: string | null;
  access_level: string;
  effective_level: string;
  label_allowed_categories?: string[] | null;
  created_at: string | null;
}

interface AccessLevelsListResponse {
  accounts: AccessAccountRow[];
  levels: string[];
  label_categories?: string[];
  label_category_labels?: Record<string, string>;
}

const LEVELS = ["reader", "friend", "labeler", "admin", "owner"] as const;
const DEFAULT_LABEL_CATEGORIES = [
  "sports",
  "politics",
  "economics",
  "entertainment",
  "tech",
  "culture",
  "weather",
] as const;
const DEFAULT_CATEGORY_LABELS: Record<string, string> = {
  sports: "Sports",
  politics: "Politics",
  economics: "Economics",
  entertainment: "Entertainment",
  tech: "Tech",
  culture: "Culture",
  weather: "Weather",
};

export default function AdminAccessLevelsPage() {
  usePageTracking({ pageType: "admin_dashboard", pageTitle: "Account Access" });
  useScrollDepth({ pageType: "admin_dashboard" });
  useEngagementTime({ pageType: "admin_dashboard" });

  const { secret, accessLevel, email: currentEmail } = useAdminAuth();
  const isOwner = accessLevel === "owner";

  const [accounts, setAccounts] = useState<AccessAccountRow[]>([]);
  const [levels, setLevels] = useState<string[]>([...LEVELS]);
  const [labelCategories, setLabelCategories] = useState<string[]>([...DEFAULT_LABEL_CATEGORIES]);
  const [categoryLabels, setCategoryLabels] = useState<Record<string, string>>(DEFAULT_CATEGORY_LABELS);
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadAccounts = useCallback(async () => {
    if (!isOwner) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await adminFetchJSON<AccessLevelsListResponse>(
        "/api/admin/access-levels",
        secret,
      );
      setAccounts(data.accounts);
      if (data.levels?.length) setLevels(data.levels);
      if (data.label_categories?.length) setLabelCategories(data.label_categories);
      if (data.label_category_labels) setCategoryLabels(data.label_category_labels);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Could not load accounts");
    } finally {
      setLoading(false);
    }
  }, [isOwner, secret]);

  useEffect(() => {
    void loadAccounts();
  }, [loadAccounts]);

  const updateLevel = async (userId: number, nextLevel: string) => {
    setSavingId(userId);
    setError(null);
    setStatusMessage(null);
    try {
      const updated = await adminFetchJSON<{
        id: number;
        email: string | null;
        from_level: string;
        access_level: string;
        effective_level: string;
      }>(`/api/admin/access-levels/${userId}`, secret, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ access_level: nextLevel }),
      });
      setAccounts((prev) =>
        prev.map((row) =>
          row.id === userId
            ? {
                ...row,
                access_level: updated.access_level,
                effective_level: updated.effective_level,
              }
            : row,
        ),
      );
      setStatusMessage(
        `Updated #${updated.id} (${updated.email || "account"}): ${updated.from_level} -> ${updated.access_level}`,
      );
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to update access level");
    } finally {
      setSavingId(null);
    }
  };

  const updateCategories = async (userId: number, nextCategories: string[] | null) => {
    setSavingId(userId);
    setError(null);
    setStatusMessage(null);
    const payloadCategories = nextCategories && nextCategories.length > 0 ? nextCategories : null;
    try {
      const updated = await adminFetchJSON<{
        id: number;
        email: string | null;
        label_allowed_categories: string[] | null;
      }>(`/api/admin/access-levels/${userId}`, secret, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label_allowed_categories: payloadCategories }),
      });
      setAccounts((prev) =>
        prev.map((row) =>
          row.id === userId
            ? {
                ...row,
                label_allowed_categories: updated.label_allowed_categories ?? null,
              }
            : row,
        ),
      );
      const summaryLabel =
        updated.label_allowed_categories && updated.label_allowed_categories.length > 0
          ? updated.label_allowed_categories
              .map((cat) => categoryLabels[cat] || cat)
              .join(", ")
          : "All categories";
      setStatusMessage(
        `Updated categories for #${updated.id} (${updated.email || "account"}): ${summaryLabel}`,
      );
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to update label categories");
    } finally {
      setSavingId(null);
    }
  };

  const toggleCategory = (acct: AccessAccountRow, categoryKey: string) => {
    const current = acct.label_allowed_categories ?? [];
    const exists = current.includes(categoryKey);
    const next = exists
      ? current.filter((c) => c !== categoryKey)
      : labelCategories.filter((c) => c === categoryKey || current.includes(c));
    void updateCategories(acct.id, next.length > 0 ? next : null);
  };

  if (!isOwner) {
    return (
      <div className="max-w-xl rounded-xl border border-surface-border bg-surface-card p-6">
        <h1 className="text-lg font-semibold text-text-primary">
          Owner access required
        </h1>
        <p className="mt-2 text-sm text-text-secondary">
          Only the signed-in owner account can view signed-in accounts or change access levels.
        </p>
      </div>
    );
  }

  return (
    <div className="max-w-4xl space-y-8 pb-10">
      <AdminSectionHeader section={adminSection("access")} />
      <HelperWorkAndPayouts />
      <InviteLinks />

      <section aria-label="Accounts" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-text-primary">
            Account Access Levels
          </h2>
          <p className="mt-1 text-sm text-text-secondary-strong">
            Signed in as owner ({currentEmail || "owner"}). A new account starts as a reader. An invite link makes it a
            friend, which opens the unpaid rounds at /grade and nothing else. A labeler is a paid helper. Every change is
            logged.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/grade/label/results"
            className="rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-kit-accent hover:bg-surface-elevated"
          >
            Helper labeling results
          </Link>
          <button
            type="button"
            onClick={() => void loadAccounts()}
            className="rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-text-secondary hover:bg-surface-elevated"
          >
            Refresh
          </button>
        </div>
      </div>

      {statusMessage && (
        <div className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs text-kit-accent">
          {statusMessage}
        </div>
      )}
      {error && (
        <div className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs text-accent-danger">
          {error}
        </div>
      )}

      <div className="overflow-x-auto rounded-xl border border-surface-border bg-surface-card">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-surface-border bg-surface-elevated text-text-secondary">
            <tr>
              <th className="px-3 py-2 font-semibold">ID</th>
              <th className="px-3 py-2 font-semibold">Account</th>
              <th className="px-3 py-2 font-semibold">Effective</th>
              <th className="px-3 py-2 font-semibold">Stored Level</th>
              <th className="px-3 py-2 font-semibold">Label Categories</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-surface-border">
            {loading ? (
              <tr>
                <td colSpan={5} className="px-3 py-4 text-text-muted">
                  Loading accounts...
                </td>
              </tr>
            ) : accounts.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-3 py-4 text-text-muted">
                  {error ? "The accounts could not be loaded." : "No signed-in accounts found."}
                </td>
              </tr>
            ) : (
              accounts.map((acct) => {
                const activeCats = acct.label_allowed_categories ?? [];
                const isUnrestricted = activeCats.length === 0;
                const acctLabel = acct.email || acct.display_name || String(acct.id);
                return (
                  <tr key={acct.id}>
                    <td className="px-3 py-2 text-text-muted">{acct.id}</td>
                    <td className="px-3 py-2">
                      <div className="font-medium text-text-primary">
                        {acct.email || acct.display_name || `User ${acct.id}`}
                      </div>
                      {acct.display_name && acct.email && (
                        <div className="text-text-muted">{acct.display_name}</div>
                      )}
                    </td>
                    <td className="px-3 py-2 font-medium text-text-secondary">
                      {acct.effective_level}
                    </td>
                    <td className="px-3 py-2">
                      <select
                        aria-label={`Access level for ${acct.email || acct.id}`}
                        value={acct.access_level}
                        disabled={savingId === acct.id}
                        onChange={(e) => void updateLevel(acct.id, e.target.value)}
                        className="rounded-md border border-surface-border bg-surface-deep px-2 py-1 text-xs text-text-primary disabled:opacity-50"
                      >
                        {levels.map((lvl) => (
                          <option key={lvl} value={lvl}>
                            {lvl}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="px-3 py-2">
                      <div
                        className="flex flex-wrap items-center gap-1"
                        role="group"
                        aria-label={`Label categories for ${acctLabel}`}
                      >
                        <button
                          type="button"
                          disabled={savingId === acct.id}
                          aria-pressed={isUnrestricted}
                          onClick={() => void updateCategories(acct.id, null)}
                          className={`rounded-md border px-2 py-1 text-[11px] font-medium transition-colors disabled:opacity-50 ${
                            isUnrestricted
                              ? "border-kit-accent bg-accent-brand/10 text-kit-accent"
                              : "border-surface-border bg-surface-card text-text-secondary hover:bg-surface-elevated"
                          }`}
                        >
                          All categories
                        </button>
                        {labelCategories.map((cat) => {
                          const selected = activeCats.includes(cat);
                          return (
                            <button
                              key={cat}
                              type="button"
                              disabled={savingId === acct.id}
                              aria-pressed={selected}
                              onClick={() => toggleCategory(acct, cat)}
                              className={`rounded-md border px-2 py-1 text-[11px] font-medium transition-colors disabled:opacity-50 ${
                                selected
                                  ? "border-kit-accent bg-accent-brand/10 text-kit-accent"
                                  : "border-surface-border bg-surface-card text-text-muted hover:bg-surface-elevated"
                              }`}
                            >
                              {categoryLabels[cat] || cat}
                            </button>
                          );
                        })}
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      </section>
    </div>
  );
}
