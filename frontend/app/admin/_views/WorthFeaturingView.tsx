"use client";

import { useMemo, useState } from "react";
import useSWR from "swr";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminErrorSummary, saveFailure } from "@/lib/adminHealthStatus";

import { fetchEvalDecisions, saveEvalDecision } from "./evalDecisions";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

/** Sports have games to carry them; these are the ones that need an eye. */
const CATEGORIES = [
  "politics",
  "entertainment",
  "economy",
  "science",
  "technology",
  "weather",
  "culture",
  "other",
];

interface FuturesMarket {
  id: number;
  name: string;
  llm_sport_category: string | null;
  source: string;
  resolution_date: string | null;
  top_outcomes: { id: number; name: string; probability: number | null; movement: number | null }[];
  outcome_count: number;
}

interface Batch {
  markets: FuturesMarket[];
  /** Categories that did not answer, so a short list is never passed off as all of it. */
  missing: string[];
}

async function fetchBatch(page: number): Promise<Batch> {
  const missing: string[] = [];
  const lists = await Promise.all(
    CATEGORIES.map(async (category) => {
      try {
        const res = await fetch(`${API_URL}/api/futures/faceted?category=${category}&page=${page}&per_page=20`);
        if (!res.ok) throw new Error(String(res.status));
        return ((await res.json()).markets ?? []) as FuturesMarket[];
      } catch {
        missing.push(category);
        return [];
      }
    }),
  );
  if (missing.length === CATEGORIES.length) throw new Error("No category answered.");
  return { markets: Array.from(new Map(lists.flat().map((m) => [m.id, m])).values()), missing };
}

const keyOf = (market: FuturesMarket) => `futures:${market.id}`;

export default function WorthFeaturingView() {
  const { secret } = useAdminAuth();
  const [page, setPage] = useState(1);
  const [answered, setAnswered] = useState<Record<string, true>>({});
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const batch = useSWR(["admin-worth-featuring", page], () => fetchBatch(page), { keepPreviousData: false });
  const saved = useSWR(["eval-decisions", secret], () => fetchEvalDecisions(secret));

  const queue = useMemo(() => {
    const done = new Set((saved.data ?? []).map((d) => d.market_name));
    return (batch.data?.markets ?? []).filter((m) => !done.has(keyOf(m)) && !answered[keyOf(m)]);
  }, [batch.data, saved.data, answered]);
  const market = queue[0] ?? null;

  const answer = async (decision: "interesting" | "skip" | "never") => {
    if (!market) return;
    setSaving(true);
    setNotice(null);
    try {
      await saveEvalDecision(secret, {
        sourceName: keyOf(market),
        decision,
        category: "futures",
        reason: `${market.source}: "${market.name}" (${market.llm_sport_category || "uncategorized"})`,
      });
      setAnswered((a) => ({ ...a, [keyOf(market)]: true }));
      void saved.mutate();
    } catch (err) {
      setNotice(saveFailure("Not saved.", err));
    } finally {
      setSaving(false);
    }
  };

  const resDate = market?.resolution_date
    ? new Date(market.resolution_date).toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
        year: "numeric",
      })
    : null;

  return (
    <div className="max-w-2xl space-y-4">
      <div>
        <h2 className="text-lg font-bold text-text-primary">Is this worth featuring?</h2>
        <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
          Markets that are not sports. Your answers teach the scorer over time; they do not move this one card today.
        </p>
      </div>

      {notice && (
        <p role="status" className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-sm text-text-secondary-strong">
          {notice}
        </p>
      )}
      {batch.data && batch.data.missing.length > 0 && (
        <p className="text-xs text-kit-warn">Could not be loaded just now: {batch.data.missing.join(", ")}.</p>
      )}

      {batch.error && !batch.data ? (
        <p role="alert" className="text-sm text-accent-danger">
          The markets could not be loaded.{" "}
          <button type="button" onClick={() => void batch.mutate()} className="font-medium underline">
            Try again
          </button>
        </p>
      ) : saved.error && !saved.data ? (
        <p role="alert" className="text-sm text-accent-danger">
          What has already been answered could not be loaded. {adminErrorSummary(saved.error)}
        </p>
      ) : !batch.data || !saved.data ? (
        <p className="text-sm text-text-muted">Loading…</p>
      ) : market ? (
        <>
          <p className="text-xs text-text-muted">{queue.length} left on page {page}</p>
          <div className="space-y-4 rounded-xl border border-surface-border bg-surface-card p-4 md:p-5">
            <div>
              <h3 className="text-lg font-bold leading-snug text-text-primary">{market.name}</h3>
              <p className="mt-1 text-xs text-text-secondary">
                <span className="capitalize">{market.llm_sport_category || "uncategorized"}</span>
                {" · "}
                <span className="capitalize">{market.source}</span>
                {resDate && <> · Resolves {resDate}</>}
              </p>
            </div>
            {market.top_outcomes.length > 0 && (
              <ul className="divide-y divide-surface-border">
                {market.top_outcomes.map((o) => (
                  <li key={o.id} className="flex items-center justify-between gap-3 py-1.5 text-sm text-text-primary">
                    <span className="min-w-0 flex-1">{o.name}</span>
                    {o.movement !== null && Math.abs(o.movement) >= 0.01 && (
                      <span className={`text-xs font-semibold ${o.movement > 0 ? "text-kit-accent" : "text-accent-danger"}`}>
                        {o.movement > 0 ? "+" : ""}
                        {(o.movement * 100).toFixed(1)}
                      </span>
                    )}
                    {o.probability !== null && (
                      <span className="font-mono font-bold">{(o.probability * 100).toFixed(0)}%</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {market.outcome_count > market.top_outcomes.length && (
              <p className="text-xs text-text-muted">
                +{market.outcome_count - market.top_outcomes.length} more outcomes
              </p>
            )}
          </div>
          <div className="flex gap-2 sm:gap-3">
            <button
              type="button"
              onClick={() => void answer("interesting")}
              disabled={saving}
              className="min-h-[44px] flex-1 rounded-lg bg-text-primary px-3 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              Feature
            </button>
            <button
              type="button"
              onClick={() => void answer("skip")}
              disabled={saving}
              className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-3 text-sm font-semibold text-text-secondary-strong hover:bg-surface-elevated disabled:opacity-50"
            >
              Skip
            </button>
            <button
              type="button"
              onClick={() => void answer("never")}
              disabled={saving}
              className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-3 text-sm font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-50"
            >
              Never
            </button>
          </div>
        </>
      ) : (
        <div className="space-y-3 rounded-xl border border-surface-border bg-surface-card p-6 text-center">
          <p className="text-sm text-text-secondary">
            {batch.data.markets.length > 0 ? `Page ${page} is done.` : "There are no more markets to look at."}
          </p>
          {batch.data.markets.length > 0 && (
            <button
              type="button"
              onClick={() => setPage((p) => p + 1)}
              className="min-h-[44px] rounded-lg bg-text-primary px-5 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90"
            >
              Show more
            </button>
          )}
        </div>
      )}
    </div>
  );
}
