"use client";

import { useState, type FormEvent } from "react";
import useSWR from "swr";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON, AdminApiError, isAdminAuthError, isAdminRefusal } from "@/lib/adminFetch";
import { adminErrorSummary } from "@/lib/adminHealthStatus";

interface Invite {
  id: string;
  label: string;
  /** The whole address to send, made by the server. */
  link: string;
  /** Null while nobody can say: from the press until the server, or a fresh read of the list, has said. */
  active: boolean | null;
  created_at: string;
  /** How many accounts came in by it. Null when the server could not count them. */
  joined?: number | null;
}

interface InviteList {
  invites: Invite[];
}

/** Something to tell the owner. One about a link shows only while that link is in the state it names. */
interface Notice {
  text: string;
  about?: { id: string; active: boolean };
}

const URL_BASE = "/api/admin/grader-invites";

/** A save whose answer was lost can still land: the server allows it a 2 second read and a 5 second write. */
const MAY_LAND_FOR_MS = 8_000;
/** The pause before each look at the list after that. The last look starts once nothing can land any more. */
const LOOK_AFTER_MS = [0, 2_000, 6_500];

/** The app's own sentence ("There is already a link called Mom."). A gateway's page, or no answer, has none. */
function sentenceFrom(err: unknown): string | null {
  if (!(err instanceof AdminApiError)) return null;
  try {
    const { detail } = JSON.parse(err.body);
    return typeof detail === "string" ? detail : null;
  } catch {
    return null;
  }
}

function why(err: unknown): string {
  if (isAdminAuthError(err)) return "Your sign-in was not accepted. Sign in again, then retry.";
  return sentenceFrom(err) ?? adminErrorSummary(err);
}

const onOff = (active: boolean) => (active ? "on" : "off");

/** What is under way for a link, in the words its row shows. "Checking…" is a save whose answer was lost. */
type Doing = "Saving…" | "Checking…";

const joinedBy = ({ joined }: Invite) => (typeof joined === "number" ? String(joined) : "Not known");

const madeOn = (iso: string) =>
  new Date(iso).toLocaleDateString("en-US", { timeZone: "America/Los_Angeles", month: "short", day: "numeric", year: "numeric" });

/**
 * On, off, or half way while nobody can say which. Half way is not called a switch, because a
 * screen reader would announce it as off. The words sit in the row's own margin, so nothing moves,
 * and a save says so only once it takes half a second.
 */
function LinkSwitch({ invite, doing, onPress }: { invite: Invite; doing?: Doing; onPress: () => void }) {
  const on = doing ? null : invite.active;
  const words = doing ?? (on === null ? "Not confirmed" : null);
  const track = words === "Saving…" ? "bg-text-muted opacity-50" : "bg-accent-warning";
  return (
    <span className="relative inline-flex">
      <button
        type="button"
        role={on === null ? undefined : "switch"}
        aria-checked={on ?? undefined}
        aria-label={on === null ? `Link for ${invite.label}, not known to be on or off` : `Link for ${invite.label}`}
        disabled={on === null}
        onClick={onPress}
        className={`inline-flex h-7 w-12 shrink-0 items-center rounded-full transition-colors ${
          on === null ? track : on ? "bg-kit-accent" : "bg-text-muted"
        }`}
      >
        <span
          className={`inline-block h-5 w-5 rounded-full bg-surface-card transition-transform ${
            on === null ? "translate-x-3.5" : on ? "translate-x-6" : "translate-x-1"
          }`}
        />
      </button>
      <span
        role="status"
        className={`absolute right-0 top-full whitespace-nowrap text-[11px] leading-4 text-kit-warn transition-opacity ${
          words ? "opacity-100" : "opacity-0"
        } ${words === "Saving…" ? "delay-500" : ""}`}
      >
        {words}
      </span>
    </span>
  );
}

/** The links that let friends and family in: make one, name it, copy it, switch it off (#16556). */
export default function InviteLinks() {
  const { secret } = useAdminAuth();
  const read = () => adminFetchJSON<InviteList>(URL_BASE, secret);
  const { data, error, isLoading, isValidating, mutate } = useSWR(["grader-invites", secret], read);
  const [label, setLabel] = useState("");
  const [making, setMaking] = useState(false);
  /** By the link's id. */
  const [doing, setDoing] = useState<Record<string, Doing>>({});
  const [copied, setCopied] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const invites = data?.invites ?? [];
  const unknown = invites.filter((i) => i.active === null && !doing[i.id]);
  const told = notice?.about && invites.find((i) => i.id === notice.about?.id)?.active !== notice.about.active ? null : notice;

  const send = async (path: string, method: "POST" | "PATCH", body: object) =>
    adminFetchJSON<Invite>(path, secret, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

  /** Kept in the list itself, so a link nobody can vouch for is still unknown after leaving and coming back. */
  const setActive = (id: string, active: boolean | null) =>
    mutate(
      (now) => {
        const list = now ?? data;
        return list && { invites: list.invites.map((i) => (i.id === id ? { ...i, active } : i)) };
      },
      { revalidate: false },
    );

  /**
   * Looks at the list until it shows whether a save landed. Null when it could not be read.
   * A look that still shows the old state settles nothing while the save may be on its way.
   */
  const lookAgain = async (landed: (list: Invite[]) => boolean, err: unknown): Promise<Invite[] | null> => {
    const settledFrom = sentenceFrom(err) === null ? performance.now() + MAY_LAND_FOR_MS : 0;
    for (const pause of LOOK_AFTER_MS) {
      await new Promise((go) => setTimeout(go, pause));
      const began = performance.now();
      const list = await read().then((found) => found.invites, () => null);
      if (list && (landed(list) || began >= settledFrom)) return list;
    }
    return null;
  };

  const make = async (e: FormEvent) => {
    e.preventDefault();
    const name = label.trim().replace(/\s+/g, " ");
    if (!name || making) return;
    const before = new Set(invites.map((i) => i.id));
    const isIt = (i: Invite) => i.label === name && !before.has(i.id);
    const add = (made: Invite) =>
      data ? mutate((now) => ({ invites: [made, ...(now ?? data).invites] }), { revalidate: false }) : mutate();
    setMaking(true);
    setNotice(null);
    try {
      const made = await send(URL_BASE, "POST", { label });
      if (!made?.id) throw new Error("The answer was not a link.");
      await add(made);
      setLabel("");
    } catch (err) {
      if (isAdminRefusal(err)) {
        setNotice({ text: why(err) });
        void mutate();
        return;
      }
      const list = await lookAgain((found) => found.some(isIt), err);
      const made = list?.find(isIt);
      if (made) {
        await add(made);
        setLabel("");
      } else {
        setNotice({
          text: list
            ? `The link for ${name} was not made. ${sentenceFrom(err) ?? "Try again."}`
            : `Not confirmed: the link for ${name} may have been made. Press Make a link again: no name is made twice.`,
        });
      }
    } finally {
      setMaking(false);
    }
  };

  const toggle = async (invite: Invite) => {
    const { id, label: name } = invite;
    const asked = !invite.active;
    const stillAsItWas = (reason: string) =>
      setNotice({ text: `${name} is still ${onOff(!asked)}. ${reason}`, about: { id, active: !asked } });
    setNotice(null);
    setDoing((now) => ({ ...now, [id]: "Saving…" }));
    await setActive(id, null);
    try {
      const saved = await send(`${URL_BASE}/${id}`, "PATCH", { active: asked });
      if (saved.id !== id || saved.active !== asked) throw new Error("The answer was not about this change.");
      await setActive(id, asked);
    } catch (err) {
      if (isAdminRefusal(err)) {
        await setActive(id, !asked);
        stillAsItWas(why(err));
        void mutate();
      } else {
        setDoing((now) => ({ ...now, [id]: "Checking…" }));
        const list = await lookAgain((found) => found.some((i) => i.id === id && i.active === asked), err);
        const active = list?.find((i) => i.id === id)?.active ?? null;
        await setActive(id, active);
        if (active === !asked) stillAsItWas(sentenceFrom(err) ?? "The change was not saved.");
      }
    } finally {
      setDoing(({ [id]: _done, ...rest }) => rest);
    }
  };

  const copy = async (invite: Invite) => {
    setNotice(null);
    try {
      await navigator.clipboard.writeText(invite.link);
      setCopied(invite.id);
      setTimeout(() => setCopied((now) => (now === invite.id ? null : now)), 2000);
    } catch {
      setNotice({ text: `Could not copy it for you. The link for ${invite.label} is ${invite.link}` });
    }
  };

  return (
    <section aria-label="Invite links" className="space-y-3">
      <div>
        <h2 className="text-lg font-bold text-text-primary">Invite links</h2>
        <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
          One link for each person or group. It opens a warm-up pair, then asks them to sign in, and they are in.
          Friends start at $0.00 and never see a balance. Paid helpers (labelers and admins) keep earning their
          rate above even when they use a link you sent them. Switch a link off and nobody new can join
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
          disabled={!label.trim() || making}
          className="min-h-[44px] rounded-lg bg-text-primary px-5 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-40"
        >
          {making ? "Making it…" : "Make a link"}
        </button>
      </form>

      {told && (
        <p role="status" className="break-words text-sm text-accent-danger">
          {told.text}
        </p>
      )}
      {unknown.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-accent-warning/30 bg-accent-warning/10 px-3 py-2"
        >
          <p className="min-w-0 flex-1 basis-56 break-words text-sm text-kit-warn">
            Not confirmed: {unknown.map((i) => i.label).join(", ")}. The server&apos;s answer was lost and the list could
            not be read to check, so {unknown.length === 1 ? "this link" : "each of these links"} may be on or off.
          </p>
          <button
            type="button"
            onClick={() => void mutate()}
            disabled={isValidating}
            className="min-h-[36px] rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-50"
          >
            {isValidating ? "Checking…" : "Check again"}
          </button>
        </div>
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
                  <span className={`break-words font-medium ${invite.active === false ? "text-text-muted" : "text-text-primary"}`}>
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
                  <LinkSwitch invite={invite} doing={doing[invite.id]} onPress={() => void toggle(invite)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
