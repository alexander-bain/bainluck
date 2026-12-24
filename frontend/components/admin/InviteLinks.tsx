"use client";

import { useState, type FormEvent } from "react";
import useSWR from "swr";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON, AdminApiError } from "@/lib/adminFetch";
import { adminErrorSummary } from "@/lib/adminHealthStatus";

interface Invite {
  id: string;
  label: string;
  /** The whole address to send, made by the server. */
  link: string;
  active: boolean;
  created_at: string;
  /** How many accounts came in by it. Null when the server could not count them. */
  joined?: number | null;
}

const URL_BASE = "/api/admin/grader-invites";

/** The server's own sentence when it refused ("There is already a link called Mom."), else ours. */
function why(err: unknown): string {
  if (err instanceof AdminApiError && err.status !== 401 && err.status !== 403) {
    try {
      const { detail } = JSON.parse(err.body);
      if (typeof detail === "string") return detail;
    } catch {
      // Not JSON: fall through to the general words.
    }
  }
  return adminErrorSummary(err);
}

const joinedBy = ({ joined }: Invite) => (typeof joined === "number" ? String(joined) : "Not known");

const madeOn = (iso: string) =>
  new Date(iso).toLocaleDateString("en-US", { timeZone: "America/Los_Angeles", month: "short", day: "numeric", year: "numeric" });

/** The links that let friends and family in: make one, name it, copy it, switch it off (#16556). */
export default function InviteLinks() {
  const { secret } = useAdminAuth();
  const { data, error, isLoading, mutate } = useSWR(["grader-invites", secret], () =>
    adminFetchJSON<{ invites: Invite[] }>(URL_BASE, secret),
  );
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const invites = data?.invites ?? [];

  const send = async (path: string, method: "POST" | "PATCH", body: object) =>
    adminFetchJSON<Invite>(path, secret, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

  const make = async (e: FormEvent) => {
    e.preventDefault();
    if (!label.trim() || busy) return;
    setBusy("new");
    setNotice(null);
    try {
      const made = await send(URL_BASE, "POST", { label });
      await mutate((now) => ({ invites: [made, ...(now?.invites ?? [])] }), { revalidate: false });
      setLabel("");
    } catch (err) {
      setNotice(why(err));
    } finally {
      setBusy(null);
    }
  };

  const toggle = async (invite: Invite) => {
    setBusy(invite.id);
    setNotice(null);
    try {
      const saved = await send(`${URL_BASE}/${invite.id}`, "PATCH", { active: !invite.active });
      await mutate(
        // The switch answers without a count, so the one on screen stays.
        (now) => ({
          invites: (now?.invites ?? []).map((i) => (i.id === saved.id ? { ...saved, joined: i.joined } : i)),
        }),
        { revalidate: false },
      );
    } catch (err) {
      setNotice(`${invite.label} is still ${invite.active ? "on" : "off"}. ${why(err)}`);
    } finally {
      setBusy(null);
    }
  };

  const copy = async (invite: Invite) => {
    setNotice(null);
    try {
      await navigator.clipboard.writeText(invite.link);
      setCopied(invite.id);
      setTimeout(() => setCopied((now) => (now === invite.id ? null : now)), 2000);
    } catch {
      setNotice(`Could not copy it for you. The link for ${invite.label} is ${invite.link}`);
    }
  };

  return (
    <section aria-label="Invite links" className="space-y-3">
      <div>
        <h2 className="text-lg font-bold text-text-primary">Invite links</h2>
        <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
          One link for each person or group. It opens a warm-up pair, then asks them to sign in, and they are in.
          Friends and family are never paid and never see a balance. Switch a link off and nobody new can join
          with it. To stop one person, set their level to reader below.
        </p>
      </div>

      <form onSubmit={make} className="flex flex-col gap-2 sm:flex-row">
        <input
          type="text"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          maxLength={60}
          aria-label="Name for a new link"
          placeholder="Name it, such as Mom or Family group chat"
          className="min-h-[44px] min-w-0 flex-1 rounded-lg border border-surface-border bg-surface-card px-3 text-sm text-text-primary placeholder:text-text-muted"
        />
        <button
          type="submit"
          disabled={!label.trim() || busy === "new"}
          className="min-h-[44px] rounded-lg bg-text-primary px-5 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-40"
        >
          {busy === "new" ? "Making it…" : "Make a link"}
        </button>
      </form>

      {notice && (
        <p role="status" className="break-words text-sm text-accent-danger">
          {notice}
        </p>
      )}

      {isLoading && <p className="text-sm text-text-muted">Loading…</p>}
      {error && !data && (
        <p role="alert" className="text-sm text-accent-danger">
          The links could not be loaded. {why(error)}
        </p>
      )}
      {data && invites.length === 0 && <p className="text-sm text-text-secondary">No links yet.</p>}

      {invites.length > 0 && (
        <table className="w-full overflow-hidden rounded-xl border border-surface-border bg-surface-card text-left text-sm">
          <thead className="bg-surface-elevated text-xs text-text-secondary-strong">
            <tr>
              <th className="px-4 py-2 font-medium">Who it is for</th>
              <th className="hidden px-4 py-2 font-medium sm:table-cell">Made</th>
              <th className="hidden px-4 py-2 text-right font-medium sm:table-cell">Joined</th>
              <th className="px-2 py-2 font-medium">Link</th>
              <th className="px-4 py-2 text-right font-medium">On</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-surface-border">
            {invites.map((invite) => (
              <tr key={invite.id}>
                <td className="px-4 py-2.5">
                  <span className={`break-words font-medium ${invite.active ? "text-text-primary" : "text-text-muted"}`}>
                    {invite.label}
                  </span>
                  <span className="block text-xs text-text-secondary-strong sm:hidden">Joined: {joinedBy(invite)}</span>
                </td>
                <td className="hidden px-4 py-2.5 text-text-secondary sm:table-cell">{madeOn(invite.created_at)}</td>
                <td className="hidden px-4 py-2.5 text-right tabular-nums text-text-primary sm:table-cell">
                  {joinedBy(invite)}
                </td>
                <td className="px-2 py-2.5">
                  <button
                    type="button"
                    onClick={() => void copy(invite)}
                    className="min-h-[36px] whitespace-nowrap rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-semibold text-text-primary hover:bg-surface-elevated"
                  >
                    {copied === invite.id ? "Copied" : "Copy link"}
                  </button>
                </td>
                <td className="px-4 py-2.5 text-right">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={invite.active}
                    aria-label={`Link for ${invite.label}`}
                    disabled={busy === invite.id}
                    onClick={() => void toggle(invite)}
                    className={`relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition-colors disabled:opacity-50 ${
                      invite.active ? "bg-kit-accent" : "bg-text-muted"
                    }`}
                  >
                    <span
                      className={`inline-block h-5 w-5 rounded-full bg-surface-card transition-transform ${
                        invite.active ? "translate-x-6" : "translate-x-1"
                      }`}
                    />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
