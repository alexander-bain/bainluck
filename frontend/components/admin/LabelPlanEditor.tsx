"use client";

import { useEffect, useRef, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetch } from "@/lib/adminFetch";

const inputs = {
  daily_cap: "Daily limit in USD (optional)",
  catch_bonus: "Bonus for a confirmed catch in USD",
  minimum_checks: "Checks needed before accuracy counts",
  recent_checks: "Recent checks to use",
  zero_percent: "Accuracy that earns nothing (%)",
  full_percent: "Accuracy that earns the full rate (%)",
  start_day: "Start date (Pacific time)",
};
type Setting = keyof typeof inputs;
type Fields = Record<Setting, string> & { rates: Record<string, string> };
type Plan = Omit<Fields, "daily_cap"> & { daily_cap: string | null };
export interface PlanEditor {
  revision: string;
  kinds: { key: string; label: string }[];
  values: Plan | null;
}
const keys = Object.keys(inputs) as Setting[];
const decimal = (s: unknown): s is string =>
  typeof s === "string" && /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(s);
const positive = (s: unknown) => typeof s === "string" && /^[1-9]\d*$/.test(s);
const percent = (s: unknown) => decimal(s) && /^(?:\d{1,2}(?:\.\d+)?|100(?:\.0+)?)$/.test(s);

// Keep all decimal places. Rounding is the server's job when a payment is recorded.
function below(low: string, high: string) {
  const [a, x = ""] = low.split(".");
  const [b, y = ""] = high.split(".");
  if (a.length !== b.length) return a.length < b.length;
  return a === b ? x.padEnd(y.length, "0") < y.padEnd(x.length, "0") : a < b;
}

function errorFor(plan: Plan) {
  if (!Object.values(plan.rates).every(decimal) || !decimal(plan.catch_bonus) ||
      (plan.daily_cap !== null && !decimal(plan.daily_cap))) return "Use digits and a decimal point for each amount.";
  if (!positive(plan.minimum_checks) || !positive(plan.recent_checks)) return "Enter a positive whole number for each check count.";
  if (!percent(plan.zero_percent) || !percent(plan.full_percent) ||
      !below(plan.zero_percent, plan.full_percent)) return "Enter valid percentages. Full pay needs the higher accuracy.";
  if (typeof plan.start_day !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(plan.start_day) ||
      !Number.isFinite(Date.parse(plan.start_day)) || new Date(plan.start_day).toISOString().slice(0, 10) !== plan.start_day) {
    return "Choose a valid start date.";
  }
  return null;
}

export function validPlanEditor(editor: PlanEditor) {
  const { revision, kinds, values } = editor;
  if (typeof revision !== "string" || !/^[a-f0-9]{64}$/.test(revision) || !Array.isArray(kinds) ||
      !kinds.length || kinds.some((k) => !k || typeof k.label !== "string" || !k.label.trim() ||
        typeof k.key !== "string" || !/^[a-z]+$/.test(k.key)) ||
      new Set(kinds.map((k) => k.key)).size !== kinds.length) return false;
  if (values === null) return true;
  return !!values && typeof values === "object" && Object.keys(values).length === keys.length + 1 &&
    !!values.rates && typeof values.rates === "object" && Object.keys(values.rates).length === kinds.length &&
    kinds.every(({ key }) => Object.hasOwn(values.rates, key)) && !errorFor(values);
}

export default function LabelPlanEditor({ editor, blocked, onChange, onRefresh }: {
  editor: PlanEditor;
  blocked: boolean;
  onChange: (dirty: boolean) => void;
  onRefresh: (message: string) => void;
}) {
  const { accessLevel, mode, secret } = useAdminAuth();
  const [draft, setDraft] = useState<Fields | null>(null);
  const [saving, setSaving] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), [editor.revision]);
  if (mode !== "account" || accessLevel !== "owner" || !validPlanEditor(editor)) return null;

  const initial: Fields = {
    daily_cap: "", catch_bonus: "", minimum_checks: "", recent_checks: "",
    zero_percent: "", full_percent: "", start_day: "",
    rates: Object.fromEntries(editor.kinds.map(({ key }) => [key, ""])),
  };
  if (editor.values) {
    for (const key of keys) initial[key] = editor.values[key] ?? "";
    initial.rates = editor.values.rates;
  }
  const changed = (current: Fields) => keys.some((key) => current[key] !== initial[key]) ||
    editor.kinds.some(({ key }) => current.rates[key] !== initial.rates[key]);
  if (!draft) return (
    <button type="button" disabled={blocked}
      className="mb-3 min-h-11 w-full rounded-lg border border-surface-border px-3 text-sm font-semibold disabled:opacity-50"
      onClick={() => setDraft(initial)}>
      {editor.values ? "Edit shared pay settings" : "Set up pay for all helpers"}
    </button>
  );

  const dirty = changed(draft);
  const plan: Plan = { ...draft, daily_cap: draft.daily_cap || null };
  const error = errorFor(plan);
  const complete = keys.every((key) => key === "daily_cap" || Boolean(draft[key])) &&
    editor.kinds.every(({ key }) => Boolean(draft.rates[key]));
  const canSave = !blocked && dirty && !error && complete && !saving;
  const update = (next: Fields) => {
    if (blocked || saving) return;
    setDraft(next);
    if (changed(next) !== dirty) onChange(!dirty);
  };
  async function save() {
    if (!canSave || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setSaving(true);
    let notice = "Could not confirm the settings. Check the latest version.";
    try {
      const res = await adminFetch("/api/admin/ranking/label/plan", secret, {
        method: "POST", cache: "no-store", signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: editor.revision, values: plan }),
      });
      if (res.status === 409) notice = "Settings changed elsewhere. Review them before editing again.";
      else if (res.ok && (await res.json()).status === "ok") notice = "Shared settings saved. Past answers stay the same.";
    } catch {
      // The server may have committed the change. Always reread before another edit.
    }
    if (!controller.signal.aborted) onRefresh(notice);
  }

  const fieldStyle = "mt-1 block min-h-11 w-full min-w-0 rounded-lg border border-surface-border bg-surface-card px-3 text-base tabular-nums";
  const field = (key: Setting) => (
    <label key={key} className="block min-w-0 text-sm font-medium">
      {inputs[key]}
      <input type={key === "start_day" ? "date" : "text"}
        inputMode={key === "start_day" ? undefined : key.endsWith("_checks") ? "numeric" : "decimal"}
        autoComplete="off" spellCheck={false} className={fieldStyle}
        required={key !== "daily_cap"} value={draft[key]}
        onChange={(event) => update({ ...draft, [key]: event.currentTarget.value })} />
    </label>
  );
  return (
    <fieldset disabled={blocked || saving}
      className="mb-3 min-w-0 space-y-4 rounded-xl border border-surface-border p-3 text-sm disabled:opacity-50">
      <legend className="px-1 font-semibold">Pay for all helpers</legend>
      <p className="leading-snug">These settings apply to new answers only. Each real answer counts once. Skips and practice do not count.</p>
      <div className="space-y-2">
        <h4 className="font-semibold">Rate per answer in USD</h4>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {editor.kinds.map(({ key, label }) => (
            <label key={key} className="block min-w-0 font-medium [overflow-wrap:anywhere]">{label}
              <input type="text" inputMode="decimal" required autoComplete="off" spellCheck={false}
                className={fieldStyle} value={draft.rates[key]}
                onChange={(event) => update({ ...draft, rates: { ...draft.rates, [key]: event.currentTarget.value } })} />
            </label>
          ))}
        </div>
      </div>
      <div className="space-y-2 border-t border-surface-border pt-3">
        <h4 className="font-semibold">Accuracy</h4>
        <p className="text-xs leading-relaxed text-text-secondary-strong">Full pay applies until enough hidden checks are in. After that, each day’s pay uses recent checks when the day ends in Pacific time.</p>
        {field("minimum_checks")}{field("recent_checks")}{field("zero_percent")}{field("full_percent")}
      </div>
      <div className="space-y-2 border-t border-surface-border pt-3">
        <h4 className="font-semibold">Limits and good catches</h4>
        <p className="text-xs leading-relaxed text-text-secondary-strong">Leave the limit blank for no limit. A good catch earns its bonus outside the limit on the day you confirm it.</p>
        {field("daily_cap")}{field("catch_bonus")}{field("start_day")}
      </div>
      {!complete && <p className="text-xs text-text-secondary-strong">Fill every field except the optional daily limit.</p>}
      {complete && error && <p role="alert" className="text-sm text-accent-danger">{error}</p>}
      <p id="label-plan-effect" className="text-xs leading-relaxed text-text-secondary-strong">
        These settings apply to new answers after you save. Earlier answers keep their original terms.
      </p>
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={() => { setDraft(null); onChange(false); }}
          className="min-h-11 rounded-lg border border-surface-border px-3 font-semibold">Discard</button>
        <button type="button" aria-describedby="label-plan-effect" disabled={!canSave} onClick={() => void save()}
          className="min-h-11 grow rounded-lg bg-kit-accent px-3 font-semibold text-text-inverse disabled:opacity-50">
          {saving ? "Saving…" : "Save shared settings"}
        </button>
      </div>
    </fieldset>
  );
}
