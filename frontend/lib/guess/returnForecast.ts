// First-session "Chance you're back tomorrow" forecast & once-only first-return grade (#14564, Call 134).
//
// Zero model calls happen during play: `fetchReturnForecast` reads stored nightly weights
// (plus first-session/first-return state when signed in), and `evaluateReturnForecast` updates
// the percentage during the first session only. On the player's first return it is graded once
// in one line; after that neither the forecast nor the grade appears again.

import { API_URL } from "../api";
import { sendAnonymousGuessReturnFunnelStep } from "../analytics/guessReturnFunnel";

export type ReturnForecastStage = "first_session" | "first_return" | "done";
export type ReturnSelfForecast = "yes" | "maybe" | "no";
export type ReturnAskKind = "challenge" | "follow" | "reminder" | "account";

export interface ReturnRuleDelta {
  delta: number;
  reason: string;
}

export interface ObservedReturnBasis {
  key: string;
  n: number;
  returned: number;
  pct: number | null;
  margin_pct: number | null;
  sentence: string | null;
}

export interface ReturnForecastRules {
  base_pct: number;
  base_basis: string;
  deltas: Record<string, ReturnRuleDelta>;
  observed_bases?: Record<string, ObservedReturnBasis>;
}

export interface ReturnForecastResponse {
  mode: "session" | "account";
  stage?: ReturnForecastStage;
  day: string;
  base_pct: number | null;
  basis: string;
  rules: ReturnForecastRules;
  self_forecast?: ReturnSelfForecast | null;
  asks_accepted?: ReturnAskKind[];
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
  self_forecast?: ReturnSelfForecast | null;
  asks_accepted?: readonly ReturnAskKind[];
  self_yes?: boolean;
  self_maybe?: boolean;
  self_no?: boolean;
  ask_challenge?: boolean;
  ask_follow?: boolean;
  ask_reminder?: boolean;
  ask_account?: boolean;
}

export interface EvaluatedReturnForecast {
  pct: number | null;
  basis: string;
  basis_key?: string | null;
  observed_n?: number;
  observed_returned?: number;
}

export const RETURN_FORECAST_REAL_MIN_N = 100;
export const TOO_FEW_PLAYERS_LINE =
  "Too few players so far to say. Come back tomorrow and you are one of the first we count.";

const OBSERVED_BASIS_SPECS: ReadonlyArray<{ key: string; phrase: string }> = [
  { key: "self_yes", phrase: "who said yes to coming back on their first day" },
  { key: "self_maybe", phrase: "who said maybe to coming back on their first day" },
  { key: "self_no", phrase: "who said no to coming back on their first day" },
  { key: "ask_reminder", phrase: "who turned on a reminder on their first day" },
  { key: "ask_challenge", phrase: "who sent a challenge on their first day" },
  { key: "ask_follow", phrase: "who followed something on their first day" },
  { key: "ask_account", phrase: "who made an account on their first day" },
  { key: "all_finished", phrase: "who finished all fifteen on their first day" },
  { key: "easy_finished", phrase: "who finished Easy on their first day" },
];

const SELF_VALUES: readonly ReturnSelfForecast[] = ["yes", "maybe", "no"];
const ASK_VALUES: readonly ReturnAskKind[] = ["challenge", "follow", "reminder", "account"];

const DEFAULT_RULES: ReturnForecastRules = {
  base_pct: 24,
  base_basis: "Based on what you played today.",
  deltas: {
    easy_finished: { delta: 6, reason: "Finished the Easy cards." },
    all_finished: { delta: 12, reason: "Finished all 15 cards." },
    self_yes: { delta: 18, reason: "You said yes to tomorrow." },
    self_maybe: { delta: 4, reason: "You said maybe to tomorrow." },
    self_no: { delta: -10, reason: "You said not tomorrow." },
    ask_challenge: { delta: 6, reason: "Sent a challenge to a friend." },
    ask_follow: { delta: 6, reason: "Followed a team or market." },
    ask_reminder: { delta: 8, reason: "Turned on the daily reminder." },
    ask_account: { delta: 8, reason: "Saved your game to an account." },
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
  const pct = clampPct(predictedPct, 0, 100);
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
    base_pct: null,
    basis: TOO_FEW_PLAYERS_LINE,
    rules: { ...DEFAULT_RULES, observed_bases: {} },
    yesterday: null,
  };
}

export function evaluateReturnForecast(
  config: ReturnForecastResponse,
  signals: SessionReturnSignals,
): EvaluatedReturnForecast {
  const rules = config.rules ?? DEFAULT_RULES;
  const activeFlags: Record<string, boolean> = {
    easy_finished: Boolean(signals.easy_finished),
    all_finished: Boolean(signals.all_finished),
    self_yes: Boolean(signals.self_yes),
    self_maybe: Boolean(signals.self_maybe),
    self_no: Boolean(signals.self_no),
    ask_challenge: Boolean(signals.ask_challenge),
    ask_follow: Boolean(signals.ask_follow),
    ask_reminder: Boolean(signals.ask_reminder),
    ask_account: Boolean(signals.ask_account),
  };
  if (signals.self_forecast && SELF_VALUES.includes(signals.self_forecast)) {
    for (const val of SELF_VALUES) {
      activeFlags[`self_${val}`] = val === signals.self_forecast;
    }
  }
  if (Array.isArray(signals.asks_accepted)) {
    for (const ask of signals.asks_accepted) {
      if (ASK_VALUES.includes(ask)) {
        activeFlags[`ask_${ask}`] = true;
      }
    }
  }

  const observed = rules.observed_bases ?? {};
  for (const spec of OBSERVED_BASIS_SPECS) {
    if (!activeFlags[spec.key]) continue;
    const entry = observed[spec.key];
    if (entry && entry.n >= RETURN_FORECAST_REAL_MIN_N && typeof entry.pct === "number" && Number.isFinite(entry.pct)) {
      const sentence = sanitizeReturnBasis(
        entry.sentence ?? `Of ${entry.n} players ${spec.phrase}, ${entry.returned} came back the next day.`,
        TOO_FEW_PLAYERS_LINE,
      );
      return {
        pct: clampPct(entry.pct, 0, 100),
        basis: sentence,
        basis_key: spec.key,
        observed_n: entry.n,
        observed_returned: entry.returned,
      };
    }
  }

  const plain = observed.plain;
  if (plain && plain.n >= RETURN_FORECAST_REAL_MIN_N && typeof plain.pct === "number" && Number.isFinite(plain.pct)) {
    const sentence = sanitizeReturnBasis(
      plain.sentence ?? `Of ${plain.n} players on their first day, ${plain.returned} came back the next day.`,
      TOO_FEW_PLAYERS_LINE,
    );
    return {
      pct: clampPct(plain.pct, 0, 100),
      basis: sentence,
      basis_key: "plain",
      observed_n: plain.n,
      observed_returned: plain.returned,
    };
  }

  return {
    pct: null,
    basis: TOO_FEW_PLAYERS_LINE,
    basis_key: null,
    observed_n: plain?.n ?? 0,
    observed_returned: plain?.returned ?? 0,
  };
}

interface StoredLocalForecast {
  firstDay: string;
  pct: number | null;
  gradedDay: string | null;
  firstReturnDay?: string;
  selfForecast?: ReturnSelfForecast | null;
  asksAccepted?: ReturnAskKind[];
}

export interface LocalReturnResolution {
  stage: ReturnForecastStage;
  line: string | null;
}

function normalizeSelfForecast(raw: unknown): ReturnSelfForecast | null {
  return typeof raw === "string" && SELF_VALUES.includes(raw as ReturnSelfForecast)
    ? (raw as ReturnSelfForecast)
    : null;
}

function normalizeAsksAccepted(raw: unknown): ReturnAskKind[] {
  if (!Array.isArray(raw)) return [];
  const out: ReturnAskKind[] = [];
  for (const item of raw) {
    if (typeof item === "string" && ASK_VALUES.includes(item as ReturnAskKind) && !out.includes(item as ReturnAskKind)) {
      out.push(item as ReturnAskKind);
    }
  }
  return out;
}

function readStoredForecast(): StoredLocalForecast | null {
  if (typeof window === "undefined") return null;
  const raw = window.localStorage.getItem(LOCAL_STORE_NAME);
  if (!raw) return null;
  const parsed = JSON.parse(raw) as Partial<StoredLocalForecast & { day?: string }>;
  const firstDay =
    typeof parsed.firstDay === "string"
      ? parsed.firstDay
      : typeof parsed.day === "string"
        ? parsed.day
        : null;
  if (!firstDay || (parsed.pct !== null && typeof parsed.pct !== "number")) return null;
  return {
    firstDay,
    pct: typeof parsed.pct === "number" ? clampPct(parsed.pct, 0, 100) : null,
    gradedDay: typeof parsed.gradedDay === "string" ? parsed.gradedDay : null,
    firstReturnDay: typeof parsed.firstReturnDay === "string" ? parsed.firstReturnDay : undefined,
    selfForecast: normalizeSelfForecast(parsed.selfForecast),
    asksAccepted: normalizeAsksAccepted(parsed.asksAccepted),
  };
}

export function hasEarlierGuessGameInBrowser(currentDay: string): boolean {
  if (typeof window === "undefined") return false;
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

function normalizeStoredPct(value: number | null): number | null {
  return typeof value === "number" && Number.isFinite(value) ? clampPct(value, 0, 100) : null;
}

export function resolveLocalReturnStage(currentDay: string, currentPct: number | null): LocalReturnResolution {
  if (typeof window === "undefined") {
    return { stage: "first_session", line: null };
  }
  const normalizedPct = normalizeStoredPct(currentPct);
  try {
    const prev = readStoredForecast();
    if (!prev) {
      if (hasEarlierGuessGameInBrowser(currentDay)) {
        window.localStorage.setItem(
          LOCAL_STORE_NAME,
          JSON.stringify({
            firstDay: currentDay,
            pct: normalizedPct,
            gradedDay: currentDay,
          } satisfies StoredLocalForecast),
        );
        return { stage: "done", line: null };
      }
      window.localStorage.setItem(
        LOCAL_STORE_NAME,
        JSON.stringify({
          firstDay: currentDay,
          pct: normalizedPct,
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
          pct: normalizedPct,
          gradedDay: null,
          selfForecast: prev.selfForecast ?? null,
          asksAccepted: prev.asksAccepted ?? [],
        } satisfies StoredLocalForecast),
      );
      return { stage: "first_session", line: null };
    }
    if (prev.firstDay < currentDay) {
      const firstReturnDay = prev.firstReturnDay ?? currentDay;
      const expectedPrev = previousPtDay(firstReturnDay);
      const returned = expectedPrev !== null && prev.firstDay === expectedPrev;
      window.localStorage.setItem(
        LOCAL_STORE_NAME,
        JSON.stringify({
          ...prev,
          firstReturnDay,
          gradedDay: prev.pct === null ? currentDay : null,
        } satisfies StoredLocalForecast),
      );
      if (prev.pct === null) {
        return { stage: "done", line: null };
      }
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

export function markLocalReturnGradeShown(day: string): void {
  try {
    const prev = readStoredForecast();
    if (prev?.firstReturnDay && !prev.gradedDay) {
      window.localStorage.setItem(LOCAL_STORE_NAME, JSON.stringify({ ...prev, gradedDay: day }));
    }
  } catch {
    // A browser without writable storage can still show the line.
  }
}

export function updateFirstSessionReturnPct(currentDay: string, currentPct: number | null): void {
  if (typeof window === "undefined") return;
  const normalizedPct = normalizeStoredPct(currentPct);
  try {
    const prev = readStoredForecast();
    if (!prev || prev.gradedDay !== null || prev.firstDay !== currentDay) return;
    window.localStorage.setItem(
      LOCAL_STORE_NAME,
      JSON.stringify({
        firstDay: currentDay,
        pct: normalizedPct,
        gradedDay: null,
        selfForecast: prev.selfForecast ?? null,
        asksAccepted: prev.asksAccepted ?? [],
      } satisfies StoredLocalForecast),
    );
  } catch {
    // Storage failures never affect gameplay.
  }
}

export function readFirstSessionSelections(currentDay: string): {
  selfForecast: ReturnSelfForecast | null;
  asksAccepted: ReturnAskKind[];
} {
  if (typeof window === "undefined") {
    return { selfForecast: null, asksAccepted: [] };
  }
  try {
    const prev = readStoredForecast();
    if (!prev || prev.gradedDay !== null || prev.firstDay !== currentDay) {
      return { selfForecast: null, asksAccepted: [] };
    }
    return {
      selfForecast: prev.selfForecast ?? null,
      asksAccepted: prev.asksAccepted ?? [],
    };
  } catch {
    return { selfForecast: null, asksAccepted: [] };
  }
}

export function saveFirstSessionSelfForecast(currentDay: string, selfForecast: ReturnSelfForecast): void {
  if (typeof window === "undefined") return;
  try {
    const prev = readStoredForecast();
    if (prev && (prev.gradedDay !== null || prev.firstDay !== currentDay)) return;
    window.localStorage.setItem(
      LOCAL_STORE_NAME,
      JSON.stringify({
        firstDay: currentDay,
        pct: prev ? prev.pct : null,
        gradedDay: null,
        selfForecast,
        asksAccepted: prev?.asksAccepted ?? [],
      } satisfies StoredLocalForecast),
    );
  } catch {
    // Storage failures never affect gameplay.
  }
}

export function saveFirstSessionAskAccepted(currentDay: string, ask: ReturnAskKind): void {
  if (typeof window === "undefined") return;
  try {
    const prev = readStoredForecast();
    if (prev && (prev.gradedDay !== null || prev.firstDay !== currentDay)) return;
    const nextAsks = prev?.asksAccepted ? [...prev.asksAccepted] : [];
    if (!nextAsks.includes(ask)) nextAsks.push(ask);
    window.localStorage.setItem(
      LOCAL_STORE_NAME,
      JSON.stringify({
        firstDay: currentDay,
        pct: prev ? prev.pct : null,
        gradedDay: null,
        selfForecast: prev?.selfForecast ?? null,
        asksAccepted: nextAsks,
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
    if ((data.base_pct !== null && typeof data.base_pct !== "number") || typeof data.basis !== "string" || !data.rules) {
      return defaultReturnForecastConfig(fallbackDay);
    }
    const stage: ReturnForecastStage =
      data.stage === "first_return" || data.stage === "done" ? data.stage : "first_session";
    return {
      mode: data.mode === "account" ? "account" : "session",
      stage,
      day: typeof data.day === "string" ? data.day : fallbackDay,
      base_pct: typeof data.base_pct === "number" ? clampPct(data.base_pct, 0, 100) : null,
      basis: sanitizeReturnBasis(data.basis, TOO_FEW_PLAYERS_LINE),
      rules: data.rules,
      self_forecast: normalizeSelfForecast(data.self_forecast),
      asks_accepted: normalizeAsksAccepted(data.asks_accepted),
      yesterday: data.yesterday ?? null,
    };
  } catch {
    return defaultReturnForecastConfig(fallbackDay);
  }
}

const PENDING_RETURN_FORECAST_PREFIX = "bainluck_guess_pending_return_forecast_v1:";

export interface PendingReturnForecastSelection {
  dayPt: string;
  self_forecast?: ReturnSelfForecast;
  ask_accepted?: ReturnAskKind;
}

function pendingReturnForecastKey(dayPt: string): string {
  return `${PENDING_RETURN_FORECAST_PREFIX}${dayPt}`;
}

export function loadPendingReturnForecastSelection(dayPt: string): PendingReturnForecastSelection | null {
  if (typeof window === "undefined" || !dayPt) return null;
  try {
    const raw = window.localStorage.getItem(pendingReturnForecastKey(dayPt));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PendingReturnForecastSelection>;
    if (!parsed || parsed.dayPt !== dayPt) return null;
    return {
      dayPt,
      ...(parsed.self_forecast ? { self_forecast: parsed.self_forecast } : {}),
      ...(parsed.ask_accepted ? { ask_accepted: parsed.ask_accepted } : {}),
    };
  } catch {
    return null;
  }
}

function savePendingReturnForecastSelection(
  dayPt: string,
  input: { self_forecast?: ReturnSelfForecast; ask_accepted?: ReturnAskKind },
): PendingReturnForecastSelection | null {
  if (typeof window === "undefined" || !dayPt) return null;
  const prev = loadPendingReturnForecastSelection(dayPt);
  const next: PendingReturnForecastSelection = {
    dayPt,
    ...(prev?.self_forecast ? { self_forecast: prev.self_forecast } : {}),
    ...(prev?.ask_accepted ? { ask_accepted: prev.ask_accepted } : {}),
    ...(input.self_forecast ? { self_forecast: input.self_forecast } : {}),
    ...(input.ask_accepted ? { ask_accepted: input.ask_accepted } : {}),
  };
  try {
    window.localStorage.setItem(pendingReturnForecastKey(dayPt), JSON.stringify(next));
  } catch {
    // Ignore storage failures cleanly.
  }
  return next;
}

function clearPendingReturnForecastSelection(dayPt: string): void {
  if (typeof window === "undefined" || !dayPt) return;
  try {
    window.localStorage.removeItem(pendingReturnForecastKey(dayPt));
  } catch {
    // Ignore storage failures cleanly.
  }
}

async function resolveAccountToken(getToken?: () => Promise<string | null>): Promise<string | null> {
  if (getToken) {
    try {
      const explicit = await getToken();
      if (explicit) return explicit;
    } catch {
      // Fall through to Firebase helper below.
    }
  }
  try {
    const { getIdTokenAfterAuthReady } = await import("@/lib/firebase");
    return await getIdTokenAfterAuthReady();
  } catch {
    return null;
  }
}

async function isSignedInReturnForecast(explicitAuth?: boolean): Promise<boolean> {
  if (explicitAuth === true) return true;
  if (explicitAuth === false) return false;
  try {
    const { hasStoredAccountSession } = await import("@/lib/adminAccountSession");
    const { BACKEND_AUTH_KEY } = await import("@/lib/firebase");
    const { SIGNED_IN_MARKER } = await import("@/hooks/useAuth");
    return hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY);
  } catch {
    return false;
  }
}

export async function recordReturnForecastSelection(
  dayPt: string,
  input: { self_forecast?: ReturnSelfForecast; ask_accepted?: ReturnAskKind },
  options?: { isAuthenticated?: boolean; getToken?: () => Promise<string | null> },
): Promise<{ ok: boolean; mode: "account" | "guest" }> {
  if (typeof window === "undefined") return { ok: false, mode: "guest" };
  const signedIn = await isSignedInReturnForecast(options?.isAuthenticated);
  if (signedIn) {
    const pending = savePendingReturnForecastSelection(dayPt, input) ?? { dayPt, ...input };
    const token = await resolveAccountToken(options?.getToken);
    if (!token) {
      return { ok: false, mode: "account" };
    }
    try {
      const resp = await fetch(`${API_URL}/api/guess/return-forecast/activity`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          day_pt: dayPt,
          stage: "signal_update",
          ...(pending.self_forecast ? { self_forecast: pending.self_forecast } : {}),
          ...(pending.ask_accepted ? { ask_accepted: pending.ask_accepted } : {}),
        }),
      });
      if (!resp.ok) {
        return { ok: false, mode: "account" };
      }
      const data = (await resp.json().catch(() => null)) as { recorded?: unknown } | null;
      if (data?.recorded !== true) {
        return { ok: false, mode: "account" };
      }
      clearPendingReturnForecastSelection(dayPt);
      return { ok: true, mode: "account" };
    } catch {
      return { ok: false, mode: "account" };
    }
  }

  try {
    if (input.self_forecast) {
      await sendAnonymousGuessReturnFunnelStep(`back_${input.self_forecast}`);
    }
    if (input.ask_accepted) {
      const factMap: Record<ReturnAskKind, "invite_sent" | "first_follow" | "reminder_yes" | "account_yes"> = {
        challenge: "invite_sent",
        follow: "first_follow",
        reminder: "reminder_yes",
        account: "account_yes",
      };
      await sendAnonymousGuessReturnFunnelStep(factMap[input.ask_accepted]);
    }
  } catch {
    // Identifier-free telemetry fails open.
  }
  return { ok: true, mode: "guest" };
}

export async function flushPendingReturnForecastSelection(
  dayPt: string,
  options?: { isAuthenticated?: boolean; getToken?: () => Promise<string | null> },
): Promise<{ ok: boolean; pending: boolean }> {
  const existing = loadPendingReturnForecastSelection(dayPt);
  if (!existing) return { ok: true, pending: false };
  const res = await recordReturnForecastSelection(
    dayPt,
    {
      ...(existing.self_forecast ? { self_forecast: existing.self_forecast } : {}),
      ...(existing.ask_accepted ? { ask_accepted: existing.ask_accepted } : {}),
    },
    options,
  );
  if (res.mode === "guest") return { ok: true, pending: false };
  return { ok: res.ok, pending: !res.ok };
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
