import { API_URL } from "../api";

const FUNNEL_STEP_SENT_PREFIX = "bl_627a_funnel_sent";
const CAMPAIGN_SLOT = "bl_617a_campaign";
const ALLOWED_CAMPAIGNS = new Set(["family", "friends", "post1", "post2", "none"]);
const sentFunnelKeysInMemory = new Set<string>();

function resolveClosedCampaign(): string {
  if (typeof window === "undefined") return "none";
  try {
    const rawParam = new URLSearchParams(window.location.search || "").get("c");
    const candidate = (rawParam ?? window.sessionStorage?.getItem(CAMPAIGN_SLOT) ?? "none")
      .trim()
      .toLowerCase();
    return ALLOWED_CAMPAIGNS.has(candidate) ? candidate : "none";
  } catch {
    return "none";
  }
}

export async function sendAnonymousGuessReturnFunnelStep(dayPt: string, step: string): Promise<void> {
  if (typeof window === "undefined") return;
  const dedupeKey = `${dayPt}:${step}`;
  if (sentFunnelKeysInMemory.has(dedupeKey)) return;
  try {
    const storageKey = `${FUNNEL_STEP_SENT_PREFIX}:${dedupeKey}`;
    if (window.localStorage?.getItem(storageKey)) {
      sentFunnelKeysInMemory.add(dedupeKey);
      return;
    }
    sentFunnelKeysInMemory.add(dedupeKey);
    window.localStorage?.setItem(storageKey, "1");
  } catch {
    sentFunnelKeysInMemory.add(dedupeKey);
  }
  try {
    await fetch(`${API_URL}/api/funnel/count`, {
      method: "POST",
      credentials: "omit",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        step,
        door: "G",
        day_pt: dayPt,
        app_version: "web",
        campaign: resolveClosedCampaign(),
        count: 1,
      }),
    });
  } catch {
    // Funnel increments are best-effort and identifier-free.
  }
}
