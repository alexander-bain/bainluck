/**
 * Landing-page UTM attribution helper for delayed analytics consent (#14566).
 *
 * Keeps only sanitized `utm_source`, `utm_medium`, and `utm_campaign` values
 * (`campaign_source`, `campaign_medium`, `campaign_name`) across navigation in
 * sessionStorage (never the full URL, never cookies or localStorage) so a
 * visitor who accepts analytics on a later page still attributes cleanly on the
 * first emitted `page_view` after grant. Cleared on denial or consumption.
 */

export interface LandingCampaignParams {
  campaign_source?: string;
  campaign_medium?: string;
  campaign_name?: string;
}

const LANDING_UTM_SLOT = "bl_644_landing_utm";
const UTM_VALUE_RE = /^[A-Za-z0-9_-]{1,40}$/;

let inMemoryLandingCampaign: LandingCampaignParams | null = null;

function sanitizeUtmTag(raw: string | null): string | undefined {
  if (typeof raw !== "string" || !UTM_VALUE_RE.test(raw)) {
    return undefined;
  }
  return raw;
}

function readStoredLandingCampaign(): LandingCampaignParams | null {
  if (inMemoryLandingCampaign) {
    return inMemoryLandingCampaign;
  }
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage?.getItem(LANDING_UTM_SLOT);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") return null;
    const cleaned: LandingCampaignParams = {};
    const src = sanitizeUtmTag(typeof parsed.campaign_source === "string" ? parsed.campaign_source : null);
    const med = sanitizeUtmTag(typeof parsed.campaign_medium === "string" ? parsed.campaign_medium : null);
    const name = sanitizeUtmTag(typeof parsed.campaign_name === "string" ? parsed.campaign_name : null);
    if (src) cleaned.campaign_source = src;
    if (med) cleaned.campaign_medium = med;
    if (name) cleaned.campaign_name = name;
    if (!cleaned.campaign_source && !cleaned.campaign_medium && !cleaned.campaign_name) {
      return null;
    }
    inMemoryLandingCampaign = cleaned;
    return cleaned;
  } catch {
    return null;
  }
}

export function extractLandingCampaignFromSearch(search: string | undefined | null): LandingCampaignParams | null {
  if (!search) return null;
  try {
    const params = new URLSearchParams(search);
    const out: LandingCampaignParams = {};
    const source = sanitizeUtmTag(params.get("utm_source"));
    const medium = sanitizeUtmTag(params.get("utm_medium"));
    const name = sanitizeUtmTag(params.get("utm_campaign"));
    if (source) out.campaign_source = source;
    if (medium) out.campaign_medium = medium;
    if (name) out.campaign_name = name;
    if (!out.campaign_source && !out.campaign_medium && !out.campaign_name) {
      return null;
    }
    return out;
  } catch {
    return null;
  }
}

export function captureLandingCampaign(denied: boolean): void {
  if (denied) {
    clearLandingCampaign();
    return;
  }
  if (typeof window === "undefined") return;
  if (readStoredLandingCampaign() !== null) return;
  const extracted = extractLandingCampaignFromSearch(window.location?.search);
  if (!extracted) return;
  inMemoryLandingCampaign = extracted;
  try {
    window.sessionStorage?.setItem(LANDING_UTM_SLOT, JSON.stringify(extracted));
  } catch {
    // Keep in-memory fallback when sessionStorage is unavailable.
  }
}

export function consumeLandingCampaign(): LandingCampaignParams | null {
  const existing = readStoredLandingCampaign();
  clearLandingCampaign();
  return existing;
}

export function clearLandingCampaign(): void {
  inMemoryLandingCampaign = null;
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage?.removeItem(LANDING_UTM_SLOT);
  } catch {
    // Ignore restricted sessionStorage environments.
  }
}
