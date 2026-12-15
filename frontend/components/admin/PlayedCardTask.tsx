"use client";

import { useState } from "react";
import type { UnifiedLabelItem } from "@/lib/ranking/unifiedLabelSession";

const reasons = [
  ["unknown_subject", "I didn’t know the subject"],
  ["too_hard", "Too hard"],
  ["too_obvious", "Too obvious"],
  ["confusing", "Confusing wording"],
  ["not_interesting", "I didn’t care"],
] as const;
const ratings = ["great", "good", "meh", "bad", "skip"];

export function isPlayedCard(item?: UnifiedLabelItem) {
  return !!item && (item.choices?.some(c => ratings.slice(0, 4).includes(c.value)) ||
    ("category" in item.card && ["Daily", "Rodeo"].includes(item.card.category)));
}

export function pastPlay(item: UnifiedLabelItem, now = new Date()) {
  if ((item.kind !== "assigned_card" && item.kind !== "keep_fix_drop") || !("date_line" in item.card) ||
      !["Daily", "Rodeo"].includes(item.card.category) ||
      item.choices?.map(c => c.value).join() !== ratings.join()) return false;
  const day = item.card.date_line;
  if (!/^\d{4}-\d\d-\d\d$/.test(day) || !Number.isFinite(Date.parse(day)) ||
      new Date(day).toISOString().slice(0, 10) !== day) return false;
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "America/Los_Angeles", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(now);
  return day < today;
}

export default function PlayedCardTask({ saving, submit }: {
  saving: boolean;
  submit: (choice: string, reason?: string) => void;
}) {
  const [pick, setPick] = useState<string | null>(null);
  const style = "min-h-12 rounded-xl border border-surface-border bg-surface-card px-3 py-2 text-sm font-semibold text-text-primary disabled:opacity-50";
  return (
    <fieldset disabled={saving} className="mt-4 grid grid-cols-2 gap-2">
      <legend className="mb-2 font-semibold text-text-primary" aria-live="polite">
        {pick ? (pick === "meh" ? "Meh. What could be better?" : "Bad. What went wrong?") : "How was this card?"}
      </legend>
      {pick ? <>
        {reasons.map(([code, label]) =>
          <button type="button" key={code} className={style} onClick={() => submit(pick, code)}>{label}</button>)}
        <button type="button" className={style} onClick={() => submit(pick)}>Save without a reason</button>
        <button type="button" className={style + " col-span-2"} onClick={() => setPick(null)}>Change rating</button>
      </> : ratings.map(value =>
        <button type="button" key={value} className={style + (value === "skip" ? " col-span-2" : "")}
          onClick={() => value === "meh" || value === "bad" ? setPick(value) : submit(value)}>
          {value[0].toUpperCase() + value.slice(1)}
        </button>)}
    </fieldset>
  );
}
