import { API_URL } from "./api";

/**
 * The number of the signed-in reader's account: the id the iPhone app gives to
 * Google Analytics (#12029). The website gave the Firebase uid, so one person who
 * uses both was counted as two.
 *
 * The server says it once per account and browser. It is kept beside the uid it
 * belongs to, so it can never be used for someone else who signs in here.
 */
const ACCOUNT_ID_KEY = "bainluck_accountId";

/** A first sign-in can ask before the server has made the account: wait and ask again. */
const RETRY_AFTER_MS = [2_000, 8_000];

export function storedAccountId(uid: string): string | null {
  try {
    const kept = JSON.parse(localStorage.getItem(ACCOUNT_ID_KEY) ?? "null") as { uid?: unknown; id?: unknown } | null;
    return kept?.uid === uid && typeof kept.id === "string" && kept.id ? kept.id : null;
  } catch {
    return null;
  }
}

export function forgetAccountId(): void {
  try {
    localStorage.removeItem(ACCOUNT_ID_KEY);
  } catch {
    // Storage is blocked, so nothing was kept.
  }
}

async function askServer(
  getToken: () => Promise<string | null>,
  stillWanted: () => boolean,
): Promise<string | null> {
  try {
    const token = await getToken();
    // The reader can say no to analytics while the token is on its way.
    if (!token || !stillWanted()) return null;
    const res = await fetch(`${API_URL}/api/auth/me`, { headers: { Authorization: `Bearer ${token}` } });
    if (!res.ok) return null;
    const profile = (await res.json()) as { id?: unknown };
    return Number.isInteger(profile.id) ? String(profile.id) : null;
  } catch {
    return null;
  }
}

/** The account's number for this uid, or null when the server did not say it. */
export async function loadAccountId(
  uid: string,
  getToken: () => Promise<string | null>,
  stillWanted: () => boolean = () => true,
): Promise<string | null> {
  const kept = storedAccountId(uid);
  if (kept) return kept;
  for (const wait of [0, ...RETRY_AFTER_MS]) {
    if (wait) await new Promise((resolve) => setTimeout(resolve, wait));
    if (!stillWanted()) return null;
    const id = await askServer(getToken, stillWanted);
    if (!stillWanted()) return null;
    if (!id) continue;
    try {
      localStorage.setItem(ACCOUNT_ID_KEY, JSON.stringify({ uid, id }));
    } catch {
      // Storage is blocked: the next page load asks again.
    }
    return id;
  }
  return null;
}
