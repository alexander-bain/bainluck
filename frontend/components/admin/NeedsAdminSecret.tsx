"use client";

import { Lock } from "lucide-react";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";

/**
 * Said up front, where an action needs the typed admin secret and this tab was
 * opened with an account (#16556).
 *
 * The server refuses merges, undos and removals from an account session on
 * purpose (`_check_admin_destructive`). The screens never mentioned it: the
 * refusal was swallowed and the button simply did nothing.
 */
export default function NeedsAdminSecret({ action }: { action: string }) {
  const { mode, clearSecret } = useAdminAuth();
  if (mode !== "account") return null;

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-surface-border bg-surface-elevated p-3 text-sm sm:flex-row sm:items-center">
      <p className="flex min-w-0 flex-1 gap-2.5 text-text-secondary-strong">
        <Lock className="mt-0.5 h-4 w-4 shrink-0 text-text-muted" />
        {action} needs the admin secret. Being signed in with an account is not enough.
      </p>
      <button
        type="button"
        onClick={() => clearSecret()}
        className="min-h-[36px] self-start rounded-lg bg-text-primary px-3 text-xs font-medium text-text-inverse transition-opacity hover:opacity-90"
      >
        Use the admin secret
      </button>
    </div>
  );
}
