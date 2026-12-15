"use client";

import { useEffect, useRef, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetch } from "@/lib/adminFetch";

const fields = [
  ["rate", "Rate per label (USD)"],
  ["daily_cap", "Daily cap (USD)"],
  ["minimum_multiplier", "Minimum multiplier"],
  ["maximum_multiplier", "Maximum multiplier"],
  ["catch_bonus", "Confirmed catch bonus (USD)"],
] as const;
type Values = Record<(typeof fields)[number][0], string>;
export interface TermsEditor {
  revision: string;
  values: Values | null;
}

function decimal(value: unknown): value is string {
  return typeof value === "string" && value.trim() === value && /^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(value);
}

// Compare the typed decimals without rounding either to a floating-point number.
function ordered(minimum: string, maximum: string) {
  const [a, x = ""] = minimum.split(".");
  const [b, y = ""] = maximum.split(".");
  if (a.length !== b.length) return a.length < b.length;
  if (a !== b) return a < b;
  return x.padEnd(y.length, "0") <= y.padEnd(x.length, "0");
}

function valid(values: Values) {
  return fields.every(([key]) => decimal(values[key])) &&
    ordered(values.minimum_multiplier, values.maximum_multiplier);
}

export function validEditor(editor: TermsEditor) {
  return editor && typeof editor.revision === "string" && /^[0-9a-f]{64}$/.test(editor.revision) &&
    (editor.values === null || (typeof editor.values === "object" &&
      Object.keys(editor.values).length === fields.length && valid(editor.values)));
}

export default function LabelTermsEditor({ editor, blocked, onChange, onRefresh }: {
  editor: TermsEditor;
  blocked: boolean;
  onChange: (dirty: boolean) => void;
  onRefresh: (message: string) => void;
}) {
  const { accessLevel, mode, secret } = useAdminAuth();
  const [draft, setDraft] = useState<Values | null>(null);
  const [saving, setSaving] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), [editor.revision]);
  if (mode !== "account" || accessLevel !== "owner" || !validEditor(editor)) return null;

  const changed = (next: Values) => fields.some(([key]) => next[key] !== (editor.values?.[key] ?? ""));

  async function save() {
    if (blocked || !draft || !changed(draft) || !valid(draft) || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setSaving(true);
    let notice = "Could not confirm the draft. Check the latest settings.";
    try {
      const response = await adminFetch("/api/admin/ranking/label/terms", secret, {
        method: "POST", cache: "no-store", signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: editor.revision, values: draft }),
      });
      if (response.status === 409) {
        notice = "This account changed. Check the latest settings before editing again.";
      } else if (response.ok && (await response.json()).status === "ok") {
        notice = "Private draft saved. Earnings are unchanged.";
      }
    } catch {
      // Never echo a server response or the submitted values.
    }
    if (!controller.signal.aborted) onRefresh(notice);
  }

  if (!draft) return (
    <button type="button" disabled={blocked} className="mt-3 min-h-11 w-full rounded-lg border border-surface-border px-3 text-sm font-semibold disabled:opacity-50"
      onClick={() => setDraft(editor.values ?? {
        rate: "", daily_cap: "", minimum_multiplier: "", maximum_multiplier: "", catch_bonus: "",
      })}>
      {editor.values ? "Edit pay settings" : "Set up pay"}
    </button>
  );

  const dirty = changed(draft);
  const complete = fields.every(([key]) => draft[key] !== "");
  return (
    <fieldset className="mt-4 min-w-0 rounded-xl border border-surface-border p-3 disabled:opacity-50" disabled={blocked || saving}>
      <legend className="px-1 text-sm font-semibold">Private pay settings</legend>
      <p className="text-xs leading-relaxed text-text-secondary-strong">
        Only you can see this draft. Saving it leaves earnings and recorded payments unchanged.
      </p>
      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
        {fields.map(([key, label]) => (
          <label key={key} className="text-sm font-medium">
            {label}
            <input type="text" inputMode="decimal" autoComplete="off" spellCheck={false}
              className="mt-1 block min-h-11 w-full min-w-0 rounded-lg border border-surface-border bg-surface-card px-3 text-base tabular-nums"
              required value={draft[key]} onChange={(event) => {
                if (blocked || saving) return;
                const next = { ...draft, [key]: event.currentTarget.value };
                setDraft(next);
                const edited = changed(next);
                if (edited !== dirty) onChange(edited);
              }} />
          </label>
        ))}
      </div>
      {complete && !valid(draft) && <p className="mt-2 text-sm text-accent-danger" role="alert">
        {fields.some(([key]) => !decimal(draft[key]))
          ? "Use digits and a decimal point only."
          : "The minimum multiplier must be at or below the maximum."}
      </p>}
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" onClick={() => { setDraft(null); onChange(false); }}
          className="min-h-11 rounded-lg border border-surface-border px-3 text-sm font-semibold">Discard</button>
        <button type="button" disabled={!dirty || !valid(draft)} onClick={() => void save()}
          className="min-h-11 grow rounded-lg bg-kit-accent px-3 text-sm font-semibold text-text-inverse disabled:opacity-50">
          {saving ? "Saving…" : "Save private draft"}
        </button>
      </div>
    </fieldset>
  );
}
