"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { type AdminAccessLevel } from "@/lib/adminAccountSession";
import { adminFetchJSON } from "@/lib/adminFetch";

interface AccessAccountRow {
  id: number;
  email: string | null;
  display_name: string | null;
  access_level: string;
  effective_level: AdminAccessLevel;
  created_at: string | null;
}

interface AccessLevelsListResponse {
  accounts: AccessAccountRow[];
  levels: string[];
}

const LEVELS = ["reader", "labeler", "admin", "owner"] as const;

export default function AdminAccessLevelsPage() {
  usePageTracking({ pageType: "admin_dashboard", pageTitle: "Account Access" });
  useScrollDepth({ pageType: "admin_dashboard" });
  useEngagementTime({ pageType: "admin_dashboard" });

  const { secret, accessLevel, email: currentEmail } = useAdminAuth();
  const isOwner = accessLevel === "owner";

  const [accounts, setAccounts] = useState<AccessAccountRow[]>([]);
  const [levels, setLevels] = useState<string[]>([...LEVELS]);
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
        effective_level: AdminAccessLevel;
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
    <div className="max-w-4xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text-primary">
            Account Access Levels
          </h1>
          <p className="mt-1 text-xs text-text-muted">
            Signed in as owner ({currentEmail || "owner"}). New accounts default to reader; changes are logged with actor, time, previous level, and new level.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/grade/label/results"
            className="rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-accent-brand hover:bg-surface-elevated"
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
        <div className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs text-accent-success">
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
            </tr>
          </thead>
          <tbody className="divide-y divide-surface-border">
            {loading ? (
              <tr>
                <td colSpan={4} className="px-3 py-4 text-text-muted">
                  Loading accounts...
                </td>
              </tr>
            ) : accounts.length === 0 ? (
              <tr>
                <td colSpan={4} className="px-3 py-4 text-text-muted">
                  No signed-in accounts found.
                </td>
              </tr>
            ) : (
              accounts.map((acct) => (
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
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
