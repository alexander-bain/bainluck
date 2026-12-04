export type AccountPitchMoment =
  | "first_pin"
  | "first_guess_finish"
  | "discover_like"
  | "my_stuff";

export const ACCOUNT_PITCH_DISMISSED_STORAGE_KEY =
  "bainluck_account_pitch_dismissed_v1";

export const ACCOUNT_PITCH_FIRST_PIN_EVENT =
  "bainluck:account-pitch:first-pin";

const VALID_MOMENTS = new Set<AccountPitchMoment>([
  "first_pin",
  "first_guess_finish",
  "discover_like",
  "my_stuff",
]);

function readDismissedSet(): Set<AccountPitchMoment> {
  if (typeof window === "undefined") return new Set();
  try {
    const raw = window.localStorage.getItem(
      ACCOUNT_PITCH_DISMISSED_STORAGE_KEY,
    );
    if (!raw) return new Set();
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    const out = new Set<AccountPitchMoment>();
    for (const item of parsed) {
      if (
        typeof item === "string" &&
        VALID_MOMENTS.has(item as AccountPitchMoment)
      ) {
        out.add(item as AccountPitchMoment);
      }
    }
    return out;
  } catch {
    return new Set();
  }
}

export function isMomentDismissed(moment: AccountPitchMoment): boolean {
  return readDismissedSet().has(moment);
}

export function dismissMoment(moment: AccountPitchMoment): void {
  if (typeof window === "undefined") return;
  try {
    const set = readDismissedSet();
    set.add(moment);
    window.localStorage.setItem(
      ACCOUNT_PITCH_DISMISSED_STORAGE_KEY,
      JSON.stringify(Array.from(set)),
    );
  } catch {
    // Ignore storage quota or private-browsing write errors.
  }
}

export function notifyAnonymousFirstPin(kind: "event" | "future"): void {
  if (typeof window === "undefined") return;
  try {
    window.dispatchEvent(
      new CustomEvent(ACCOUNT_PITCH_FIRST_PIN_EVENT, { detail: { kind } }),
    );
  } catch {
    // Ignore CustomEvent failure in constrained environments.
  }
}
