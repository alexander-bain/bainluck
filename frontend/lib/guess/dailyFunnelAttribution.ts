/**
 * 100% cookieless, privacy-safe first-party Daily Challenge funnel & campaign
 * attribution client so paid social traffic (Meta & Reddit) to `/guess` has
 * step-by-step drop-off visibility even when GA4 cookie consent is withheld.
 *
 * Guarantees:
 * - ZERO cookies, ZERO localStorage, ZERO sessionStorage reads or writes.
 * - ZERO user IDs, session IDs, IP addresses, or raw user-agent strings.
 * - Strict UTM sanitization & character allowlist (unknown/untagged -> "direct").
 * - In-memory per-page-load deduplication (one fire per step per round).
 * - Non-blocking `fetch(..., { keepalive: true, credentials: "omit" })` so
 *   gameplay latency is 0 ms and cross-origin CORS sends zero credentials.
 */

import { countVersionStep } from "./versions";

export const DAILY_FUNNEL_STEPS = [
  "landing",
  "card_1_tap",
  "card_1",
  "card_2",
  "card_3",
  "card_4",
  "card_5",
  "five_card_result",
  "five_card_continue",
  "five_card_share",
  "card_6",
  "card_10",
  "card_15_finish",
  "board_posted",
  "share",
  "results_card_share",
  "question_share",
  "five_card_app_seen",
  "five_card_app_tap",
  "five_card_remind_seen",
  "five_card_remind_tap",
] as const;

export type DailyFunnelStep = (typeof DAILY_FUNNEL_STEPS)[number];

export type DailyFunnelDeviceClass = "mobile" | "tablet" | "desktop" | "unknown";

export interface DailyFunnelUtmTags {
  utm_source: string;
  utm_medium: string;
  utm_campaign: string;
  utm_content: string;
}

export interface DailyFunnelEventPayload extends DailyFunnelUtmTags {
  step: DailyFunnelStep;
  device_class: DailyFunnelDeviceClass;
}

const DEFAULT_SOURCE = "direct";
const DEFAULT_TAG = "none";
const UTM_SAFE_RE = /^[a-z0-9][a-z0-9_-]{0,39}$/;

// Strictly in-memory (cleared on full page reload; NEVER persisted to storage).
let inMemoryUtm: DailyFunnelUtmTags | null = null;
let inMemoryDeviceClass: DailyFunnelDeviceClass | null = null;
const firedSteps = new Set<string>();
const firedStepUtm = new Map<string, string>();

function utmAttributionKey(utm: DailyFunnelUtmTags | null): string {
  if (!utm) return "";
  return `${utm.utm_source}|${utm.utm_medium}|${utm.utm_campaign}|${utm.utm_content}`;
}

function resolveApiBase(): string {
  const envBase =
    typeof process !== "undefined" ? process.env.NEXT_PUBLIC_API_URL : undefined;
  return (envBase || "http://localhost:8000").replace(/\/+$/, "");
}

export function sanitizeUtmValue(
  raw: string | null | undefined,
  fallback: string,
): string {
  if (typeof raw !== "string") return fallback;
  const cleaned = raw.trim().toLowerCase();
  if (!cleaned || !UTM_SAFE_RE.test(cleaned)) return fallback;
  return cleaned;
}

export function parseDailyFunnelUtmFromSearch(
  search: string | null | undefined,
): DailyFunnelUtmTags {
  const empty: DailyFunnelUtmTags = {
    utm_source: DEFAULT_SOURCE,
    utm_medium: DEFAULT_TAG,
    utm_campaign: DEFAULT_TAG,
    utm_content: DEFAULT_TAG,
  };
  if (!search) return empty;
  try {
    const params = new URLSearchParams(search);
    const source = sanitizeUtmValue(params.get("utm_source"), DEFAULT_SOURCE);
    const medium = sanitizeUtmValue(params.get("utm_medium"), DEFAULT_TAG);
    const campaign = sanitizeUtmValue(params.get("utm_campaign"), DEFAULT_TAG);
    const content = sanitizeUtmValue(params.get("utm_content"), DEFAULT_TAG);
    return {
      utm_source: source,
      utm_medium: medium,
      utm_campaign: campaign,
      utm_content: content,
    };
  } catch {
    return empty;
  }
}

/** Coarse viewport-only device class; never reads `navigator.userAgent`. */
export function detectDeviceClass(
  viewportWidth?: number,
): DailyFunnelDeviceClass {
  const width =
    typeof viewportWidth === "number" && Number.isFinite(viewportWidth)
      ? viewportWidth
      : typeof window !== "undefined" && typeof window.innerWidth === "number"
        ? window.innerWidth
        : NaN;
  if (!Number.isFinite(width) || width <= 0) return "unknown";
  if (width < 768) return "mobile";
  if (width < 1024) return "tablet";
  return "desktop";
}

/**
 * Capture sanitized UTM tags and the visit's initial coarse device class in
 * memory for the current SPA page load. Rotating the viewport mid-visit keeps
 * the pinned device class so funnel steps never split across Mobile and Tablet.
 * Does not touch cookies, localStorage, or sessionStorage.
 */
export function captureDailyFunnelAttribution(
  search?: string | null,
  viewportWidth?: number,
): DailyFunnelUtmTags {
  const rawSearch =
    search !== undefined
      ? search
      : typeof window !== "undefined"
        ? window.location?.search
        : "";
  const parsed = parseDailyFunnelUtmFromSearch(rawSearch);
  const hasExplicitUtm =
    parsed.utm_source !== DEFAULT_SOURCE ||
    parsed.utm_medium !== DEFAULT_TAG ||
    parsed.utm_campaign !== DEFAULT_TAG ||
    parsed.utm_content !== DEFAULT_TAG;

  const isUtmChanged =
    inMemoryUtm !== null &&
    (parsed.utm_source !== inMemoryUtm.utm_source ||
      parsed.utm_medium !== inMemoryUtm.utm_medium ||
      parsed.utm_campaign !== inMemoryUtm.utm_campaign ||
      parsed.utm_content !== inMemoryUtm.utm_content);

  if (hasExplicitUtm || inMemoryUtm === null) {
    inMemoryUtm = parsed;
    if (hasExplicitUtm && isUtmChanged) {
      inMemoryDeviceClass =
        typeof viewportWidth === "number" ? detectDeviceClass(viewportWidth) : null;
    } else if (inMemoryDeviceClass === null && typeof viewportWidth === "number") {
      inMemoryDeviceClass = detectDeviceClass(viewportWidth);
    }
  } else if (inMemoryDeviceClass === null && typeof viewportWidth === "number") {
    inMemoryDeviceClass = detectDeviceClass(viewportWidth);
  }
  return inMemoryUtm;
}

/** Preserved helper; `useDailyGame` now calls `recordDailyFunnelStep("card_6", ...)` directly. */
export function recordCardSixForVersions(roundKey: string): void {
  const utm = inMemoryUtm ?? captureDailyFunnelAttribution();
  countVersionStep("card_6", roundKey, utm);
}

/**
 * An answer that surprised an ad visitor, whether or not their version offers to send it. Not in the Daily
 * funnel. `test` is the one it counts for, where that isn't the test on the first five cards.
 */
export function recordSurpriseForVersions(roundKey: string, test?: string): void {
  const utm = inMemoryUtm ?? captureDailyFunnelAttribution();
  countVersionStep("surprise", roundKey, utm, test);
}

/** An ad visitor's first card has been up for the nudge's wait with no tap, in both versions. Not in the Daily funnel. */
export function recordNudgeDueForVersions(roundKey: string): void {
  const utm = inMemoryUtm ?? captureDailyFunnelAttribution();
  countVersionStep("nudge_due", roundKey, utm);
}

/**
 * Whether this page load counted `step` for that day's cards under the current
 * attribution. A reload starts over, and switching to a different ad link in the
 * same tab no longer matches the earlier ad's counted result.
 */
export function dailyFunnelStepCounted(step: DailyFunnelStep, roundKey: string): boolean {
  const key = `${roundKey}:${step}`;
  if (!firedSteps.has(key)) return false;
  if (inMemoryUtm === null) return false;
  return firedStepUtm.get(key) === utmAttributionKey(inMemoryUtm);
}

/**
 * Record one cookieless funnel step non-blockingly. Deduplicates strictly in
 * memory by `(roundKey, step)` within the current page load.
 * Returns `true` if a request was dispatched, `false` if deduplicated/skipped.
 */
export function recordDailyFunnelStep(
  step: DailyFunnelStep,
  options: {
    roundKey?: string;
    search?: string | null;
    viewportWidth?: number;
    versionStep?: string | null;
    /** Counts the step for this test alone. */
    versionTest?: string;
  } = {},
): boolean {
  const roundKey = (options.roundKey || "daily").trim() || "daily";
  const versionStep = options.versionStep === undefined ? step : options.versionStep;
  const dedupKey = `${roundKey}:${step}`;
  if (firedSteps.has(dedupKey)) {
    // One page can send an ad's question and then a card. The funnel counts that page once, and each
    // of the two tests still counts its own first send. A post-score send passes `versionStep: null`
    // so it never credits a pre-score experiment step.
    if (step === "question_share" && versionStep && inMemoryUtm) {
      countVersionStep(versionStep, roundKey, inMemoryUtm, options.versionTest);
    }
    return false;
  }

  const utm =
    options.search !== undefined
      ? captureDailyFunnelAttribution(options.search, options.viewportWidth)
      : inMemoryUtm ?? captureDailyFunnelAttribution(undefined, options.viewportWidth);

  if (inMemoryDeviceClass === null) {
    inMemoryDeviceClass = detectDeviceClass(options.viewportWidth);
  }

  firedSteps.add(dedupKey);
  firedStepUtm.set(dedupKey, utmAttributionKey(utm));
  // For a visit that drew a version of a screen. Everyone else has drawn none, so this does nothing.
  // `versionStep` is the name a test counts this step by, where it isn't the funnel's own, or `null`
  // when a step (such as a post-score results highlight share) should not credit an experiment step.
  if (versionStep) {
    countVersionStep(versionStep, roundKey, utm, options.versionTest);
  }

  if (typeof fetch !== "function") return false;

  const payload: DailyFunnelEventPayload = {
    step,
    utm_source: utm.utm_source,
    utm_medium: utm.utm_medium,
    utm_campaign: utm.utm_campaign,
    utm_content: utm.utm_content,
    device_class: inMemoryDeviceClass,
  };

  try {
    const req = fetch(`${resolveApiBase()}/api/guess/funnel/event`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      keepalive: true,
      credentials: "omit",
    });
    if (req && typeof req.catch === "function") {
      void req.catch(() => {});
    }
    return true;
  } catch {
    return false;
  }
}

export function getCurrentDailyFunnelAttribution(): DailyFunnelUtmTags | null {
  return inMemoryUtm ? { ...inMemoryUtm } : null;
}

export function getCurrentDailyFunnelDeviceClass(): DailyFunnelDeviceClass | null {
  return inMemoryDeviceClass;
}

export function resetDailyFunnelAttributionForTests(): void {
  inMemoryUtm = null;
  inMemoryDeviceClass = null;
  firedSteps.clear();
  firedStepUtm.clear();
}
