// What the kit preview asks the server (#13551). Loaded only in a browser that
// asked for the preview and holds a signed-in account.

import { probeAdminAccount } from "@/lib/adminAccountSession";
import { adminFetchJSON } from "@/lib/adminFetch";
import { getIdTokenAfterAuthReady } from "@/lib/firebase";

/** The admin check that `?moves=1` and the game page's owner strip use (#13511). */
export async function isOwner(): Promise<boolean> {
  const account = await probeAdminAccount({
    getToken: getIdTokenAfterAuthReady,
    whoami: (token) => adminFetchJSON("/api/admin/whoami", token),
  });
  return account !== null;
}

/** Sends the page's own cards; resolves with `{ card key: answer }`. */
export async function askForKitCards(body: string): Promise<Record<string, unknown>> {
  // Asked for each time, because a page can stay open longer than a token lives.
  const token = await getIdTokenAfterAuthReady();
  if (!token) throw new Error("signed out");
  const reply = await adminFetchJSON<{ cards?: Record<string, unknown> }>(
    "/api/containers/preview/kit-discover",
    token,
    { method: "POST", headers: { "Content-Type": "application/json" }, body },
  );
  return reply.cards ?? {};
}
