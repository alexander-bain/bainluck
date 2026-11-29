import { ALL_MARKETS_ANCHOR_ID } from "@/lib/eventHighlightsPreview";
import type {
  GameNuggetItem,
  KindCountEntry,
} from "@/lib/ranking/gameNuggetsSession";

export const OWNER_NUGGETS_STORAGE_SLOT = "nuggets_strip_on";

export const NUGGET_SECTION_IDS: Record<string, string> = {
  "totals-spreads": "nuggets-section-totals-spreads",
  "player-props": "nuggets-section-player-props",
  "team-totals": "nuggets-section-team-totals",
  "period-markets": "nuggets-section-team-totals",
  "related-futures": "nuggets-section-related-futures",
  "other-markets": "nuggets-section-other-markets",
};

/**
 * Read the owner-only preview toggle preference. Must be invoked only after
 * `/api/admin/whoami` confirms `isOwner === true`.
 */
export function readOwnerNuggetsPreference(
  storage?: Pick<Storage, "getItem"> | null,
  searchParams?: Pick<URLSearchParams, "get"> | null,
): boolean {
  const param = searchParams?.get("nuggets");
  if (param === "1") return true;
  if (param === "0") return false;
  try {
    return storage?.getItem(OWNER_NUGGETS_STORAGE_SLOT) === "1";
  } catch {
    return false;
  }
}

export function writeOwnerNuggetsPreference(
  enabled: boolean,
  storage?: Pick<Storage, "setItem"> | null,
): void {
  try {
    storage?.setItem(OWNER_NUGGETS_STORAGE_SLOT, enabled ? "1" : "0");
  } catch {
    // Storage unavailable in private browsing or restricted contexts.
  }
}

/**
 * Only ask `/api/admin/whoami` when this browser explicitly asked for the
 * owner preview (`?nuggets=1` / `?nuggets=0` or stored slot already present),
 * so ordinary signed-in readers never trigger a 403 admin probe per game page.
 */
export function hasRequestedOwnerNuggetsPreview(
  storage?: Pick<Storage, "getItem"> | null,
  searchParams?: Pick<URLSearchParams, "get"> | null,
): boolean {
  const param = searchParams?.get("nuggets");
  if (param === "1" || param === "0") return true;
  try {
    const stored = storage?.getItem(OWNER_NUGGETS_STORAGE_SLOT);
    return stored === "1" || stored === "0";
  } catch {
    return false;
  }
}

export async function resolveOwnerNuggetsAuthorization(deps: {
  storage?: Pick<Storage, "getItem"> | null;
  searchParams?: Pick<URLSearchParams, "get"> | null;
  probe: () => Promise<{ token: string } | null>;
}): Promise<boolean> {
  if (!hasRequestedOwnerNuggetsPreview(deps.storage, deps.searchParams)) {
    return false;
  }
  try {
    const session = await deps.probe();
    return Boolean(session);
  } catch {
    return false;
  }
}

export interface OwnerNuggetsViewState {
  showSwitch: boolean;
  shouldFetch: boolean;
  showStrip: boolean;
  showLists: boolean;
}

export function resolveOwnerNuggetsViewState(args: {
  isOwner: boolean;
  switchOn: boolean;
  listsOpen: boolean;
  hasHighlights: boolean;
}): OwnerNuggetsViewState {
  const showSwitch = Boolean(args.isOwner);
  const shouldFetch = Boolean(args.isOwner && args.switchOn);
  const showStrip = shouldFetch;
  const showLists = !(showStrip && args.hasHighlights) || Boolean(args.listsOpen);
  return {
    showSwitch,
    shouldFetch,
    showStrip,
    showLists,
  };
}

/**
 * Format signed movement points when the nugget claim does not already carry
 * its own movement phrase ("since pregame" / "in 24h").
 */
export function formatNuggetMovement(
  nugget: Pick<GameNuggetItem, "claim" | "change_points" | "change_since">,
): string | null {
  const delta = nugget.change_points;
  if (typeof delta !== "number" || !Number.isFinite(delta) || delta === 0) {
    return null;
  }
  const claimLower = (nugget.claim || "").toLowerCase();
  if (
    claimLower.includes("since pregame") ||
    claimLower.includes("in 24h") ||
    claimLower.includes("in 24 hours")
  ) {
    return null;
  }
  const absDelta = Math.abs(Math.round(delta));
  if (absDelta === 0) return null;
  const sign = delta > 0 ? "+" : "-";
  const unit = absDelta === 1 ? "percentage point" : "percentage points";
  const windowLabel =
    nugget.change_since === "pregame" ? "since pregame" : "in 24h";
  return `${sign}${absDelta} ${unit} ${windowLabel}`;
}

export function visibleEverythingMapEntries(
  entries: KindCountEntry[] | null | undefined,
): KindCountEntry[] {
  if (!Array.isArray(entries)) return [];
  return entries.filter((entry) => entry.count > 0);
}

/**
 * Open and scroll to an existing event-page list section from the
 * "Everything on this game" map.
 */
export function openNuggetTargetSection(
  targetSection: string,
  doc: Document = document,
  options?: { requireReady?: boolean },
): boolean {
  const primaryId = NUGGET_SECTION_IDS[targetSection];
  let target: HTMLElement | null = primaryId
    ? doc.getElementById(primaryId)
    : null;
  if (
    !target &&
    (targetSection === "other-markets" || targetSection === "totals-spreads")
  ) {
    target = doc.getElementById(ALL_MARKETS_ANCHOR_ID);
  }
  if (!target) {
    target = doc.getElementById(ALL_MARKETS_ANCHOR_ID);
  }
  if (!target) return false;

  if (options?.requireReady) {
    if (target.childElementCount === 0) return false;
    if (
      (targetSection === "team-totals" ||
        targetSection === "period-markets" ||
        targetSection === "player-props") &&
      target.querySelectorAll("details").length === 0
    ) {
      return false;
    }
  }

  const detailsEls = target.querySelectorAll("details");
  detailsEls.forEach((d) => {
    d.open = true;
  });

  if (targetSection === "team-totals" || targetSection === "period-markets") {
    const desiredTab =
      targetSection === "period-markets" ? "periods" : "team scoring";
    const buttons = target.querySelectorAll("button");
    buttons.forEach((btn) => {
      if ((btn.textContent || "").trim().toLowerCase() === desiredTab) {
        btn.click();
      }
    });
  }

  target.scrollIntoView?.({ behavior: "smooth", block: "start" });
  return true;
}

/**
 * Retry opening and scrolling to an existing right-column list section while
 * lazy `dynamic()` market components finish mounting into the DOM.
 */
export function scheduleNuggetSectionJump(args: {
  targetSection: string;
  doc?: Document;
  onComplete: () => void;
  maxAttempts?: number;
  intervalMs?: number;
  openSection?: typeof openNuggetTargetSection;
}): () => void {
  const maxAttempts = args.maxAttempts ?? 40;
  const intervalMs = args.intervalMs ?? 50;
  const openSection = args.openSection ?? openNuggetTargetSection;
  let cancelled = false;
  let attempt = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const tryJump = () => {
    if (cancelled) return;
    attempt += 1;
    const done = openSection(args.targetSection, args.doc, {
      requireReady: attempt < maxAttempts,
    });
    if (done || attempt >= maxAttempts) {
      args.onComplete();
      return;
    }
    timer = setTimeout(tryJump, intervalMs);
  };

  timer = setTimeout(tryJump, 0);
  return () => {
    cancelled = true;
    if (timer !== null) clearTimeout(timer);
  };
}
