// Owner-only preview switch for "Moving now" (#9878), the same arrangement as
// the game page's strip (#13511): `?moves=1` turns it on for this browser,
// `?moves=0` turns it off, and the admin check runs only for a browser that
// asked. Ordinary readers never trigger it.

export const OWNER_RIPPLES_STORAGE_SLOT = "moving_now_strip_on";
export const OWNER_RIPPLES_PARAM = "moves";

type ReadableParams = Pick<URLSearchParams, "get"> | null | undefined;

function readSlot(storage?: Pick<Storage, "getItem"> | null): string | null {
  try {
    return storage?.getItem(OWNER_RIPPLES_STORAGE_SLOT) ?? null;
  } catch {
    // Storage is unavailable in private browsing and some embedded browsers.
    return null;
  }
}

/** Did this browser ask for the preview, by link or by an earlier choice? */
export function hasRequestedOwnerRipplesPreview(
  storage?: Pick<Storage, "getItem"> | null,
  searchParams?: ReadableParams,
): boolean {
  const param = searchParams?.get(OWNER_RIPPLES_PARAM);
  if (param === "1" || param === "0") return true;
  const stored = readSlot(storage);
  return stored === "1" || stored === "0";
}

/** The link wins over the stored choice. Call only for a confirmed owner. */
export function readOwnerRipplesPreference(
  storage?: Pick<Storage, "getItem"> | null,
  searchParams?: ReadableParams,
): boolean {
  const param = searchParams?.get(OWNER_RIPPLES_PARAM);
  if (param === "1") return true;
  if (param === "0") return false;
  return readSlot(storage) === "1";
}

export function writeOwnerRipplesPreference(
  enabled: boolean,
  storage?: Pick<Storage, "setItem"> | null,
): void {
  try {
    storage?.setItem(OWNER_RIPPLES_STORAGE_SLOT, enabled ? "1" : "0");
  } catch {
    // Nothing to remember in a browser without storage.
  }
}

/**
 * Whether to show the preview. A failed admin check means no: the strip stays
 * hidden rather than open to everyone.
 */
export async function resolveOwnerRipplesPreview(deps: {
  storage?: (Pick<Storage, "getItem"> & Pick<Storage, "setItem">) | null;
  searchParams?: ReadableParams;
  probe: () => Promise<{ token: string } | null>;
}): Promise<boolean> {
  if (!hasRequestedOwnerRipplesPreview(deps.storage, deps.searchParams)) {
    return false;
  }
  let isOwner = false;
  try {
    isOwner = Boolean(await deps.probe());
  } catch {
    isOwner = false;
  }
  if (!isOwner) return false;
  const enabled = readOwnerRipplesPreference(deps.storage, deps.searchParams);
  const param = deps.searchParams?.get(OWNER_RIPPLES_PARAM);
  if (param === "1" || param === "0") {
    writeOwnerRipplesPreference(enabled, deps.storage);
  }
  return enabled;
}
