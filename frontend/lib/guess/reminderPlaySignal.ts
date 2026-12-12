"use client";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const SIGNED_PLAY_DAY_PREFIX = "bl_15245_signed_play_v1:";
const ISO_DAY_RE = /^\d{4}-\d{2}-\d{2}$/;

const sentSignedPlayKeys = new Set<string>();
const inFlightSignedPlayKeys = new Set<string>();

/**
 * Child G / Child I (#15245): advance the opted-in account's Pacific play-day
 * marker on the first accepted Daily answer, completely separate from the
 * anonymous `/api/funnel/count` counter.
 */
export async function recordSignedInDailyPlaySignal(
  dayPt: string,
  opts: { userKey: string; getToken: () => Promise<string | null> },
): Promise<boolean> {
  if (typeof window === "undefined" || !ISO_DAY_RE.test(dayPt) || !opts.userKey) {
    return false;
  }
  const memKey = `${opts.userKey}:${dayPt}`;
  const storageKey = `${SIGNED_PLAY_DAY_PREFIX}${dayPt}`;
  if (sentSignedPlayKeys.has(memKey) || inFlightSignedPlayKeys.has(memKey)) return false;
  try {
    if (window.localStorage?.getItem(storageKey) === memKey) {
      sentSignedPlayKeys.add(memKey);
      return false;
    }
  } catch {
    // Ignore storage read errors.
  }

  let token: string | null = null;
  try {
    token = await opts.getToken();
  } catch {
    token = null;
  }
  if (!token) return false;

  inFlightSignedPlayKeys.add(memKey);
  try {
    const res = await fetch(`${API_URL}/api/guess/me/play-day`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ day: dayPt, source: "first_answer" }),
    });
    if (!res.ok) return false;
    sentSignedPlayKeys.add(memKey);
    try {
      window.localStorage?.setItem(storageKey, memKey);
    } catch {
      // Ignore storage write errors.
    }
    return true;
  } catch {
    return false;
  } finally {
    inFlightSignedPlayKeys.delete(memKey);
  }
}

export function _resetSignedInPlaySignalForTest(): void {
  sentSignedPlayKeys.clear();
  inFlightSignedPlayKeys.clear();
}
