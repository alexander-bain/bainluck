"use client";

import { useEffect, useReducer } from "react";
import { explanationRepeatsCardNumbers, isDiscoverCollectionExplanationsEnabled } from "@/lib/discover/collectionExplanation";
import { formatGroupedProbability, formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedPercent } from "@/lib/renderedPercent";
import { FUTURES_STALE_AFTER_MS } from "@/lib/sourceAge";

// Accept only the offline writer's complete, verifiable sentences. The browser
// never invents a replacement for a missing or invalid explanation.
const ladder = "Reaching a tougher target also clears every easier one. ";
const copy = {
  first: ladder + "Only the easiest target looks more likely than not.",
  last: ladder + "The odds favor reaching every target except the toughest one.",
  contenders: "More than one contender can succeed, so their chances can overlap. Both favorites look more likely than not, while the outsider faces long odds.",
};

type Row = Record<string, unknown>;
const object = (value: unknown): Row =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
const id = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value > 0;

function open(row: Row) {
  return (row.status === undefined || row.status === "open" || row.status === "active") &&
    !row.settled && !row.is_settled && !row.is_winner && !row.resolution_source &&
    !row.price_withheld && !row.withheld_reason && !row.settled_winner && !row.is_out && !row.field_price_coverage_incomplete && !row.kalshi_no_bid &&
    !("settled_out" in row) && row.secondary_probability == null &&
    !row.blended_sources && !row.unpriced_outcomes;
}

function shapeOf(names: string[], shown: number[]) {
  if (shown.some((n, i) => n === 50 || (i && n >= shown[i - 1]))) return null;
  const targets = names.map(name => /^(?:(at least|over|above|>=|>)\s*(\d{1,9})|(\d{1,9})\+)( [a-z]+)?$/i.exec(name));
  if (targets.every(m => m !== null)) {
    const values = targets.map(m => Number(m[2] ?? m[3]));
    if (targets.some((m, i) => m[1] !== targets[0][1] || m[4] !== targets[0][4] ||
        (i && values[i] <= values[i - 1]))) return null;
    if (shown[0] > 50 && shown[1] < 50) return "first";
    if (shown.at(-2)! > 50 && shown.at(-1)! < 50) return "last";
  } else if (names.length === 3 && shown[1] > 50 && shown[2] <= 20 &&
      names.every(name => /^\p{L}[^\d%<>+]*$/u.test(name) && !/^(yes|no|other|none)$/i.test(name))) {
    return "contenders";
  }
  return null;
}

function agrees(row: Row, leg: Row, mid: number, p: number, shown: number) {
  const mark = object(row.source_mark);
  const source = object(Array.isArray(mark.sources) && mark.sources.length === 1 && mark.sources[0]);
  return open(row) && (row.market_id === undefined || row.market_id === mid) &&
    (row.outcome_id === undefined || row.outcome_id === leg.id) &&
    row.name === leg.name && row.probability === p &&
    (row.rendered_percent === shown || row.rendered_percent === Math.min(99, Math.max(1, shown))) &&
    (row.unfloored_percent ?? row.rendered_percent) === shown &&
    formatGroupedProbability(row) === formatProbabilityPercent(p) &&
    row.observed_at === leg.observed_at && mark.state === "single" &&
    (mark.market_id === undefined || mark.market_id === mid) &&
    (mark.outcome_id === undefined || mark.outcome_id === leg.id) &&
    source.observed_at === leg.observed_at && source.probability === p &&
    typeof leg.source === "string" && source.key === leg.source;
}

interface Props {
  saved: unknown;
  slug: string;
  items?: readonly unknown[];
  visual: Row;
  hub?: boolean;
}

function verify({ saved, slug, items, visual, hub }: Props, now: number) {
  const cap = object(saved);
  const proof = object(cap.machinery);
  const { legs, market_order: order, market_id: mid } = proof;
  const item = object(items?.[0]);
  const market = object(item.data);
  const outcomes = market.top_outcomes;
  const page = object(object(market.member_page_numbers).by_outcome_id);
  const block = hub ? object(Array.isArray(visual.items) && visual.items.length === 1 && visual.items[0]) : visual;
  const rows = hub ? block.outcomes : block.rows;
  if (cap.kind !== "comparison" || !slug || proof.slug !== slug || !id(mid) ||
      visual.form_id !== "contender_spotlight" || !open(block) ||
      (hub ? block.market_id !== mid : block.section_count !== 1 || (block.look ?? "bars") !== "bars") ||
      !Array.isArray(items) || items.length !== 1 || item.type !== "futures" ||
      market.id !== mid || !market.status || !open(market) || market.mutually_exclusive !== false ||
      !Array.isArray(legs) || legs.length < 3 || legs.length > 4 ||
      !Array.isArray(rows) || rows.length !== legs.length ||
      !Array.isArray(order) || order.length !== legs.length || new Set(order).size !== legs.length ||
      !Array.isArray(outcomes) || outcomes.length !== legs.length ||
      market.outcome_count !== legs.length ||
      !outcomes.every((outcome, i) => object(outcome).id === order[i])) return null;

  const names: string[] = [];
  const percents: number[] = [];
  let expires = Infinity;
  for (const [i, raw] of legs.entries()) {
    const leg = object(raw);
    const { id: oid, name, probability: p, observed_at: stamp } = leg;
    const row = object(rows[i]);
    if (!id(oid) || row.outcome_id !== oid || (!hub && row.market_id !== mid) ||
        typeof name !== "string" || !name.trim() ||
        typeof p !== "number" || !(p > 0 && p < 1) || typeof stamp !== "string" ||
        !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z$/.test(stamp)) return null;
    const time = Date.parse(stamp);
    if (!(time <= now && now - time < FUTURES_STALE_AFTER_MS) ||
        new Date(time).toISOString().slice(0, 19) !== stamp.slice(0, 19)) return null;
    expires = Math.min(expires, time + FUTURES_STALE_AFTER_MS);
    const shown = renderedPercent(p)!;
    const outcome = object(outcomes[order.indexOf(oid)]);
    if (leg.shown !== shown || leg.source !== market.source ||
        (page[oid] !== shown && page[oid] !== Math.max(1, Math.min(99, shown))) ||
        !agrees(row, leg, mid, p, shown) || !agrees(outcome, leg, mid, p, shown)) return null;
    names.push(name);
    percents.push(shown);
  }
  const shape = shapeOf(names, percents);
  if (!shape || shape !== proof.shape || block.scale_ordered !== (shape !== "contenders") ||
      new Set(names.map(name => name.toLowerCase())).size !== names.length ||
      cap.commentary !== copy[shape] || explanationRepeatsCardNumbers(cap.commentary)) return null;
  return { text: cap.commentary, expires };
}

export default function MachineryExplanation(props: Props) {
  const [, refresh] = useReducer(n => n + 1, 0);
  const accepted = isDiscoverCollectionExplanationsEnabled() ? verify(props, Date.now()) : null;
  const expires = accepted?.expires;
  // Expire on the oldest contributing observation, even on an idle open page.
  useEffect(() => {
    if (expires === undefined) return;
    const handle = window.setTimeout(refresh, Math.max(0, expires - Date.now()));
    return () => window.clearTimeout(handle);
  }, [expires]);
  if (!accepted) return null;
  return (
    <p data-testid="machinery-collection-explanation" data-collection-caption-commentary={props.hub || undefined}
      className="mt-2 rounded-xl border border-surface-border bg-surface-elevated/60 px-3 py-2 text-[13px] leading-[1.45] text-text-secondary-strong">
      {accepted.text}
    </p>
  );
}
