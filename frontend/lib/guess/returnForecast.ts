// Live "Chance you're back tomorrow" forecast & device settlement for `/guess` (#14564, 606: A, 609: A).
//
// Zero model calls happen during play: `fetchReturnForecast` reads stored nightly weights
// (plus account forecast/settlement when signed in), and `evaluateReturnForecast` updates
// the live percentage and plain-English basis as the player acts in this session.
// Signed-out settlement reads only from `localStorage` (`569: A`).

import { API_URL } from "../api";

export interface ReturnRuleDelta {
  delta: number;
  reason: string;
}

export interface ReturnForecastRules {
  base_pct: number;
  base_basis: string;
  deltas: Record<string, ReturnRuleDelta>;
}

export interface ReturnForecastResponse {
  mode: "session" | "account";
  day: string;
  base_pct: number;
  basis: string;
  rules: ReturnForecastRules;
  yesterday: {
    day: string;
    predicted_pct: number;
    returned: boolean;
    line: string;
  } | null;
}

export interface SessionReturnSignals {
  easy_finished?: boolean;
  medium_finished?: boolean;
  all_finished?: boolean;
  rated_card?: boolean;
  shared_link?: boolean;
  joined_group?: boolean;
}

export interface EvaluatedReturnForecast {
  pct: number;
  basis: string;
}

const DEFAULT_RULES: ReturnForecastRules = {
  base_pct: 24,
  base_basis: "Based on what you played today.",
  deltas: {
    easy_finished: { delta: 6, reason: "Finished the Easy cards." },
    medium_finished: { delta: 8, reason: "Finished Medium too." },
    all_finished: { delta: 12, reason: "Finished all 15 cards." },
    rated_card: { delta: 5, reason: "Shared your take on a card." },
    shared_link: { delta: 9, reason: "Sent a link to friends." },
    joined_group: { delta: 7, reason: "Played on a group board." },
  },
};

const LOCAL_STORE_NAME = "guess-return-forecast-v1";
const COHORT_WORD_RE = /\bcohorts?\b/gi;

export function sanitizeReturnBasis(text: string | undefined | null, fallback = DEFAULT_RULES.base_basis): string {
  const fb = (fallback || DEFAULT_RULES.base_basis).replace(COHORT_WORD_RE, "group").trim() || DEFAULT_RULES.base_basis;
  const cleaned = String(text ?? "").replace(COHORT_WORD_RE, "group").replace(/\s+/g, " ").trim();
  return cleaned || fb;
}

function clampPct(value: number, low = 5, high = 95): number {
  if (!Number.isFinite(value)) return DEFAULT_RULES.base_pct;
  return Math.max(low, Math.min(high, Math.round(value)));
}

export function buildLocalSettlementLine(predictedPct: number, returned: boolean): string {
  const pct = clampPct(predictedPct, 1, 99);
  return returned ? `We said ${pct}%. You came back.` : `We said ${pct}%. You sat that one out.`;
}

function previousPtDay(dayIso: string): string | null {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dayIso);
  if (!parts) return null;
  const dt = new Date(Date.UTC(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3])));
  dt.setUTCDate(dt.getUTCDate() - 1);
  return dt.toISOString().slice(0, 10);
}

export function defaultReturnForecastConfig(day: string): ReturnForecastResponse {
  return {
    mode: "session",
    day,
    base_pct: DEFAULT_RULES.base_pct,
    basis: DEFAULT_RULES.base_basis,
    rules: DEFAULT_RULES,
    yesterday: null,
  };
}

export function evaluateReturnForecast(
  config: ReturnForecastResponse,
  signals: SessionReturnSignals,
): EvaluatedReturnForecast {
  const isAccount = config.mode === "account";
  const base = Number.isFinite(config.base_pct) ? config.base_pct : DEFAULT_RULES.base_pct;
  const rules = config.rules ?? DEFAULT_RULES;
  let pct = base;
  const activeReasons: string[] = [];

  for (const key of ["easy_finished", "medium_finished", "all_finished", "rated_card", "shared_link", "joined_group"] as const) {
    if (!signals[key]) continue;
    const rule = rules.deltas?.[key] ?? DEFAULT_RULES.deltas[key];
    if (!rule) continue;
    pct += rule.delta;
    activeReasons.push(sanitizeReturnBasis(rule.reason, DEFAULT_RULES.base_basis));
  }

  const baseReason = sanitizeReturnBasis(isAccount ? config.basis : rules.base_basis || config.basis);
  const basis = activeReasons.length > 0 ? sanitizeReturnBasis(`${baseReason} ${activeReasons.join(" ")}`, baseReason) : baseReason;
  return {
    pct: clampPct(pct, 5, 95),
    basis,
  };
}

interface StoredLocalForecast {
  day: string;
  pct: number;
  basis: string;
}

export function resolveAndSaveLocalReturnSettlement(
  currentDay: string,
  currentPct: number,
  currentBasis: string,
): { day: string; predictedPct: number; returned: boolean; line: string } | null {
  if (typeof window === "undefined" || !window.localStorage) return null;
  let settlement: { day: string; predictedPct: number; returned: boolean; line: string } | null = null;
  try {
    const raw = window.localStorage.getItem(LOCAL_STORE_NAME);
    if (raw) {
      const prev = JSON.parse(raw) as Partial<StoredLocalForecast>;
      if (typeof prev.day === "string" && typeof prev.pct === "number" && prev.day < currentDay) {
        const expectedPrev = previousPtDay(currentDay);
        const returned = expectedPrev !== null && prev.day === expectedPrev;
        settlement = {
          day: prev.day,
          predictedPct: clampPct(prev.pct, 1, 99),
          returned,
          line: buildLocalSettlementLine(prev.pct, returned),
        };
      }
    }
    const nextPayload: StoredLocalForecast = {
      day: currentDay,
      pct: clampPct(currentPct, 5, 95),
      basis: sanitizeReturnBasis(currentBasis),
    };
    window.localStorage.setItem(LOCAL_STORE_NAME, JSON.stringify(nextPayload));
  } catch {
    return null;
  }
  return settlement;
}

export async function fetchReturnForecast(fallbackDay: string): Promise<ReturnForecastResponse> {
  const headers: Record<string, string> = {};
  if (typeof window !== "undefined") {
    try {
      const { hasStoredAccountSession } = await import("@/lib/adminAccountSession");
      const { BACKEND_AUTH_KEY, getIdTokenAfterAuthReady } = await import("@/lib/firebase");
      const { SIGNED_IN_MARKER } = await import("@/hooks/useAuth");
      if (hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY)) {
        const token = await getIdTokenAfterAuthReady();
        if (token) headers.Authorization = `Bearer ${token}`;
      }
    } catch {
      // Signed-out or test environments omit Authorization.
    }
  }
  try {
    const res = await fetch(`${API_URL}/api/guess/return-forecast`, { headers });
    if (!res.ok) return defaultReturnForecastConfig(fallbackDay);
    const data = (await res.json()) as Partial<ReturnForecastResponse>;
    if (typeof data.base_pct !== "number" || typeof data.basis !== "string" || !data.rules) {
      return defaultReturnForecastConfig(fallbackDay);
    }
    return {
      mode: data.mode === "account" ? "account" : "session",
      day: typeof data.day === "string" ? data.day : fallbackDay,
      base_pct: clampPct(data.base_pct, 5, 95),
      basis: sanitizeReturnBasis(data.basis),
      rules: data.rules,
      yesterday: data.yesterday ?? null,
    };
  } catch {
    return defaultReturnForecastConfig(fallbackDay);
  }
}

export async function recordReturnForecastPlayActivity(
  dayPt: string,
  stage: "started" | "easy_finished" | "all_finished",
): Promise<void> {
  if (typeof window === "undefined") return;
  try {
    const { hasStoredAccountSession } = await import("@/lib/adminAccountSession");
    const { BACKEND_AUTH_KEY, getIdTokenAfterAuthReady } = await import("@/lib/firebase");
    const { SIGNED_IN_MARKER } = await import("@/hooks/useAuth");
    if (!hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY)) return;
    const token = await getIdTokenAfterAuthReady();
    if (!token) return;
    await fetch(`${API_URL}/api/guess/return-forecast/activity`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ day_pt: dayPt, stage }),
    });
  } catch {
    // Play activity sync is best-effort and never blocks gameplay.
  }
}
