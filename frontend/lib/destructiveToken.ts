/**
 * The second token for destructive admin operations (Queue 315 Item 2 / Queue 332 Item 1).
 *
 * Nine directly-destructive routes were wired through `_check_admin_destructive` in
 * Queue 332, and four of them are called from this admin UI: label-pass undo,
 * team-cluster verdict, team-cluster undo, and matching-override delete. They now
 * require `X-Admin-Destructive-Token` in addition to the ordinary admin bearer, so
 * without this module those four buttons would simply 403.
 *
 * WHY sessionStorage AND A PROMPT, rather than the localStorage treatment the admin
 * token gets: the standing ruling is that destructive operations are ATTENDED. A second
 * token persisted next to the first is not a second factor — it is one factor stored
 * twice, and an unattended tab left open would carry full destructive authority for as
 * long as it lived. Holding it per-tab, entered on first destructive use, means the
 * person doing the destroying is present at the moment of destruction, which is the
 * property the ruling is actually about.
 */

import { adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";
import { saveFailure } from "@/lib/adminHealthStatus";

const SESSION_KEY = "bainluck_admin_destructive_token";

/**
 * Return the destructive token, prompting once per tab if it is not yet held.
 * Returns `null` when the operator dismisses the prompt — callers must treat that
 * as "do not perform the destructive action" rather than falling back to a
 * single-token request, which would only produce a confusing 403.
 */
export function requireDestructiveToken(): string | null {
  if (typeof window === "undefined") return null;

  const held = window.sessionStorage.getItem(SESSION_KEY);
  if (held) return held;

  const entered = window.prompt(
    "This is a destructive operation and needs the second token.\n\n" +
      "Paste $ADMIN_TOKEN_DESTRUCTIVE (kept for this tab only):"
  );
  const trimmed = (entered || "").trim();
  if (!trimmed) return null;

  window.sessionStorage.setItem(SESSION_KEY, trimmed);
  return trimmed;
}

/** Drop the held token — use after a 403 so a mistyped value can be re-entered. */
export function clearDestructiveToken(): void {
  if (typeof window === "undefined") return;
  window.sessionStorage.removeItem(SESSION_KEY);
}

export type DestructiveResult<T> = { ok: true; data: T } | { ok: false; message: string };

/**
 * Make a call that needs the second token, and say in words how it went.
 *
 * The screen may change only when `ok` is true. Undo used to redraw first and ask
 * afterwards, so a dismissed prompt or a refused call still looked done while
 * nothing had changed on the server (#2178, and three more screens in #16556).
 */
export async function destructiveRequest<T = unknown>(
  path: string,
  secret: string,
  options: RequestInit
): Promise<DestructiveResult<T>> {
  const token = requireDestructiveToken();
  if (!token) return { ok: false, message: "The second token was not entered, so nothing changed." };
  try {
    return { ok: true, data: await adminFetchJSON<T>(path, secret, options, token) };
  } catch (err) {
    if (isAdminAuthError(err)) {
      // A mistyped token would otherwise be held, and refused, until the tab closes.
      clearDestructiveToken();
      return {
        ok: false,
        message: "The server refused it, so nothing changed. You will be asked for the second token again.",
      };
    }
    return { ok: false, message: saveFailure("Nothing changed.", err) };
  }
}
