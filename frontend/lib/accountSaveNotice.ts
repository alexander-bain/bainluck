/**
 * Choices a signed-in reader made that the account did not get (#15268, child E3; Call 259).
 *
 * A pin or an interest is drawn at once and sent to the account after. When the
 * account refused it, the site wrote that to the browser's console and nowhere
 * else, so the screen went on showing a choice the reader would not find on their
 * phone. Both hooks now send through `saveToAccount`, and `AccountSaveNotice`
 * draws one line for whatever is still unsaved.
 *
 * Two rules keep the line true:
 *   • One entry per thing chosen. A later tap on the same pin takes the earlier
 *     one's entry away as soon as it is made, so "Try again" can never send the
 *     older choice after the newer one. Only the latest attempt may settle it, so a
 *     slow failure cannot bring back a choice the reader has already changed.
 *   • An entry belongs to the account it was made in. Changing accounts drops it,
 *     so "Try again" can never write one reader's choice into another's account
 *     (#1496).
 *
 * Nothing here is stored: after a reload the screen shows what the account holds.
 */

export type AccountSaveKind = "pin" | "interest";

interface AccountSave {
  kind: AccountSaveKind;
  /** What was chosen, e.g. `event:12`. The same key is the same choice. */
  key: string;
  /** The signed-in account (`clientPrincipal`) the choice belongs to. */
  owner: string;
  send: () => Promise<unknown>;
}

export interface UnsavedChoices {
  pin: boolean;
  interest: boolean;
  /** A "Try again" is on its way. */
  sending: boolean;
}

const NOTHING_UNSAVED: UnsavedChoices = { pin: false, interest: false, sending: false };

const unsaved = new Map<string, AccountSave>();
const latest = new Map<string, number>();
const listeners = new Set<() => void>();
let owner: string | null = null;
let sending = false;
let attempts = 0;
let snapshot = NOTHING_UNSAVED;

function publish(): void {
  const kinds = new Set([...unsaved.values()].map((save) => save.kind));
  const next = { pin: kinds.has("pin"), interest: kinds.has("interest"), sending };
  if (
    next.pin === snapshot.pin &&
    next.interest === snapshot.interest &&
    next.sending === snapshot.sending
  ) {
    return;
  }
  snapshot = next;
  listeners.forEach((listener) => listener());
}

export function subscribeUnsavedChoices(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function readUnsavedChoices(): UnsavedChoices {
  return snapshot;
}

/** Whether `accountOwner` currently has unsaved choices of `kind` (optionally filtered by key prefix, e.g. `"event:"`). */
export function hasUnsavedChoicesFor(
  kind: AccountSaveKind,
  accountOwner: string,
  keyPrefix?: string,
): boolean {
  for (const save of unsaved.values()) {
    if (
      save.kind === kind &&
      save.owner === accountOwner &&
      (!keyPrefix || save.key.startsWith(keyPrefix))
    ) {
      return true;
    }
  }
  return false;
}

/** Name the current account (`null` when nobody is signed in). A change drops what was unsaved. */
export function setAccountSaveOwner(next: string | null): void {
  if (next === owner) return;
  owner = next;
  unsaved.clear();
  latest.clear();
  publish();
}

/** The reader closed the line: they were told, and chose not to try again. */
export function forgetUnsavedChoices(): void {
  unsaved.clear();
  publish();
}

/** Send one choice to the account, and remember it if the account does not take it. */
export async function saveToAccount(save: AccountSave): Promise<void> {
  const id = `${save.kind}:${save.key}`;
  const attempt = ++attempts;
  latest.set(id, attempt);
  // A changed choice. "Try again" sends the entry itself, and that one stays.
  if (unsaved.get(id) !== save && unsaved.delete(id)) publish();
  let saved = true;
  try {
    await save.send();
  } catch (err) {
    saved = false;
    console.warn(`Failed to save ${save.kind} to the account:`, err);
  }
  if (latest.get(id) !== attempt) return;
  if (saved) unsaved.delete(id);
  else if (save.owner === owner) unsaved.set(id, save);
  publish();
}

/** Send every unsaved choice again, once. A second tap while they are on their way does nothing. */
export async function retryAccountSaves(): Promise<void> {
  if (sending || unsaved.size === 0) return;
  sending = true;
  publish();
  await Promise.all([...unsaved.values()].map(saveToAccount));
  sending = false;
  publish();
}
