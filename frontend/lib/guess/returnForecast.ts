// First-session "Chance you're back tomorrow" forecast & once-only first-return grade (#14564, Call 134).
//
// Zero model calls happen during play: `fetchReturnForecast` reads stored nightly weights
// (plus first-session/first-return state when signed in), and `evaluateReturnForecast` updates
// the percentage during the first session only. On the player's first return it is graded once
// in one line; after that neither the forecast nor the grade appears again.

import { API_URL } from "../api";

export type ReturnForecastStage = "first_session" | "first_return" | "done";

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
  stage?: ReturnForecastStage;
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
  all_finished?: boolean;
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
    all_finished: { delta: 12, reason: "Finished all 15 cards." },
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
    stage: "first_session",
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
  const base = Number.isFinite(config.base_pct) ? config.base_pct : DEFAULT_RULES.base_pct;
  const rules = config.rules ?? DEFAULT_RULES;
  let pct = base;
  const activeReasons: string[] = [];

  for (const key of ["easy_finished", "all_finished"] as const) {
    if (!signals[key]) continue;
    const rule = rules.deltas?.[key] ?? DEFAULT_RULES.deltas[key];
    if (!rule) continue;
    pct += rule.delta;
    activeReasons.push(sanitizeReturnBasis(rule.reason, DEFAULT_RULES.base_basis));
  }

  const baseReason = sanitizeReturnBasis(rules.base_basis || config.basis);
  const basis = activeReasons.length > 0 ? sanitizeReturnBasis(activeReasons.join(" "), baseReason) : baseReason;
  return {
    pct: clampPct(pct, 5, 95),
    basis,
  };
}

interface StoredLocalForecast {
  firstDay: string;
  pct: number;
  gradedDay: string | null;
}

export interface LocalReturnResolution {
  stage: ReturnForecastStage;
  line: string | null;
}

function readStoredForecast(): StoredLocalForecast | null {
  if (typeof window === "undefined" || !window.localStorage) return null;
  const raw = window.localStorage.getItem(LOCAL_STORE_NAME);
  if (!raw) return null;
  const parsed = JSON.parse(raw) as Partial<StoredLocalForecast & { day?: string }>;
  const firstDay =
    typeof parsed.firstDay === "string"
      ? parsed.firstDay
      : typeof parsed.day === "string"
        ? parsed.day
        : null;
  if (!firstDay || typeof parsed.pct !== "number") return null;
  return {
    firstDay,
    pct: clampPct(parsed.pct, 1, 99),
    gradedDay: typeof parsed.gradedDay === "string" ? parsed.gradedDay : null,
  };
}

export function hasEarlierGuessGameInBrowser(currentDay: string): boolean {
  if (typeof window === "undefined" || !window.localStorage) return false;
  try {
    const prefix = "bainluck_guess_v1:";
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i);
      if (!k) continue;
      if (k.startsWith(prefix)) {
        const packId = k.slice(prefix.length);
        if (packId && packId !== currentDay) return true;
      } else if (k === "bainluck_guess_v1") {
        const raw = window.localStorage.getItem(k);
        if (raw) {
          const parsed = JSON.parse(raw) as { packId?: unknown };
          if (typeof parsed.packId === "string" && parsed.packId && parsed.packId !== currentDay) {
            return true;
          }
        }
      }
    }
  } catch {
    return false;
  }
  return false;
}

export function resolveLocalReturnStage(currentDay: string, currentPct: number): LocalReturnResolution {
  if (typeof window === "undefined" || !window.localStorage) {
    return { stage: "first_session", line: null };
  }
  try {
    const prev = readStoredForecast();
    if (!prev) {
      if (hasEarlierGuessGameInBrowser(currentDay)) {
        window.localStorage.setItem(
          LOCAL_STORE_NAME,
          JSON.stringify({
            firstDay: currentDay,
            pct: clampPct(currentPct, 5, 95),
            gradedDay: currentDay,
          } satisfies StoredLocalForecast),
        );
        return { stage: "done", line: null };
      }
      window.localStorage.setItem(
        LOCAL_STORE_NAME,
        JSON.stringify({
          firstDay: currentDay,
          pct: clampPct(currentPct, 5, 95),
          gradedDay: null,
        } satisfies StoredLocalForecast),
      );
      return { stage: "first_session", line: null };
    }
    if (prev.gradedDay !== null) {
      return { stage: "done", line: null };
    }
    if (prev.firstDay === currentDay) {
      window.localStorage.setItem(
        LOCAL_STORE_NAME,
        JSON.stringify({
          firstDay: currentDay,
          pct: clampPct(currentPct, 5, 95),
          gradedDay: null,
        } satisfies StoredLocalForecast),
      );
      return { stage: "first_session", line: null };
    }
    if (prev.firstDay < currentDay) {
      const expectedPrev = previousPtDay(currentDay);
      const returned = expectedPrev !== null && prev.firstDay === expectedPrev;
      window.localStorage.setItem(
        LOCAL_STORE_NAME,
        JSON.stringify({
          firstDay: prev.firstDay,
          pct: prev.pct,
          gradedDay: currentDay,
        } satisfies StoredLocalForecast),
      );
      return {
        stage: "first_return",
        line: buildLocalSettlementLine(prev.pct, returned),
      };
    }
    return { stage: "first_session", line: null };
  } catch {
    return { stage: "first_session", line: null };
  }
}

export function updateFirstSessionReturnPct(currentDay: string, currentPct: number): void {
  if (typeof window === "undefined" || !window.localStorage) return;
  try {
    const prev = readStoredForecast();
    if (!prev || prev.gradedDay !== null || prev.firstDay !== currentDay) return;
    window.localStorage.setItem(
      LOCAL_STORE_NAME,
      JSON.stringify({
        firstDay: currentDay,
        pct: clampPct(currentPct, 5, 95),
        gradedDay: null,
      } satisfies StoredLocalForecast),
    );
  } catch {
    // Storage failures never affect gameplay.
  }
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
    const stage: ReturnForecastStage =
      data.stage === "first_return" || data.stage === "done" ? data.stage : "first_session";
    return {
      mode: data.mode === "account" ? "account" : "session",
      stage,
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
  stage: "started" | "easy_finished" | "all_finished" | "grade_shown",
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
