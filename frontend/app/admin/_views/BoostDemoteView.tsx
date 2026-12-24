"use client";

import { useState } from "react";
import useSWR from "swr";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminErrorSummary } from "@/lib/adminHealthStatus";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface FeedItem {
  type: string;
  score: number;
  reason: string;
  headline: string;
  data: {
    id: number;
    name?: string;
    source?: string;
    sport?: string;
    sport_name?: string;
    home_team?: string;
    away_team?: string;
    llm_sport_category?: string;
    category?: string;
  };
}

type Signal = "boost" | "demote";

/** What was sent this visit, so a look at another tab does not make it look unsent. */
const sentThisVisit: Record<string, Signal> = {};

/** A game and a market can share a number, so the kind is part of the name. */
const itemKey = (item: FeedItem) => `${item.type}/${item.data.id}`;

const itemName = (item: FeedItem) =>
  item.type === "event"
    ? `${item.data.away_team || "?"} at ${item.data.home_team || "?"}`
    : item.data.name || "?";

async function fetchFeed(): Promise<FeedItem[]> {
  const res = await fetch(`${API_URL}/api/feed?limit=100&event_pct=0.15`);
  if (!res.ok) throw new Error(`Discover answered ${res.status}.`);
  return (await res.json()).items ?? [];
}

export default function BoostDemoteView() {
  const { secret } = useAdminAuth();
  const { data: items, error, isLoading, mutate } = useSWR("admin-boost-demote", fetchFeed);

  const [sent, setSent] = useState<Record<string, Signal>>(() => ({ ...sentThisVisit }));
  const [sending, setSending] = useState<Record<string, boolean>>({});
  const [failed, setFailed] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});

  const send = async (item: FeedItem, signal: Signal) => {
    const key = itemKey(item);
    const note = notes[key]?.trim();
    const category =
      item.data.llm_sport_category || item.data.category || item.data.sport || "?";
    setSending((s) => ({ ...s, [key]: true }));
    setFailed(({ [key]: _gone, ...rest }) => rest);
    try {
      await adminFetchJSON("/api/admin/ranking-judgments/curation-signal", secret, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: `bainluck://${key}`,
          signal,
          notes: `[${itemName(item)}] ${note || `score=${item.score} cat=${category}`}`,
          source_device: "web_review",
        }),
      });
      sentThisVisit[key] = signal;
      setSent((s) => ({ ...s, [key]: signal }));
    } catch (err) {
      setFailed((f) => ({ ...f, [key]: adminErrorSummary(err) }));
    } finally {
      setSending((s) => ({ ...s, [key]: false }));
    }
  };

  const sentCount = Object.keys(sent).length;

  return (
    <div className="max-w-4xl space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="text-lg font-bold text-text-primary">Boost or demote what is in Discover now</h2>
        {sentCount > 0 && <span className="text-sm font-medium text-kit-accent">{sentCount} sent this visit</span>}
        <p className="w-full text-sm text-text-secondary-strong">
          The top 100 cards, in order. Boost what should be higher, demote what should not be there.
        </p>
      </div>

      {isLoading && <p className="text-sm text-text-muted">Loading…</p>}
      {error && !items && (
        <p role="alert" className="text-sm text-accent-danger">
          Discover could not be loaded. {error instanceof Error ? error.message : ""}{" "}
          <button type="button" onClick={() => void mutate()} className="font-medium underline">
            Try again
          </button>
        </p>
      )}
      {items?.length === 0 && <p className="text-sm text-text-secondary">Discover has no cards right now.</p>}

      {items && items.length > 0 && (
        <ol className="divide-y divide-surface-border rounded-xl border border-surface-border bg-surface-card">
          {items.map((item, idx) => {
            const key = itemKey(item);
            const done = sent[key];
            const about = [
              item.data.llm_sport_category || item.data.category || item.data.sport_name,
              item.data.source || (item.type === "event" ? "game" : null),
              `score ${Math.round(item.score * 10) / 10}`,
            ].filter(Boolean);
            return (
              <li key={`${key}-${idx}`} className="flex flex-col gap-3 p-3 md:flex-row md:items-center md:gap-4 md:px-4">
                <div className="flex min-w-0 flex-1 gap-3">
                  <span className="w-6 shrink-0 text-right font-mono text-sm text-text-muted">{idx + 1}</span>
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-text-primary">{itemName(item)}</div>
                    {item.headline && (
                      <div className="text-xs text-text-secondary">
                        {[item.headline, item.reason].filter(Boolean).join(" — ")}
                      </div>
                    )}
                    <div className="text-xs text-text-muted">{about.join(" · ")}</div>
                    {failed[key] && (
                      <div role="alert" className="mt-1 text-xs text-accent-danger">
                        Not sent. {failed[key]}
                      </div>
                    )}
                  </div>
                </div>
                {done ? (
                  <span
                    className={`self-start rounded-full px-3 py-1 text-xs font-semibold md:self-auto ${
                      done === "boost" ? "bg-accent-brand/10 text-kit-accent" : "bg-accent-warning/10 text-kit-warn"
                    }`}
                  >
                    {done === "boost" ? "Boosted" : "Demoted"}
                  </span>
                ) : (
                  <div className="flex gap-2 pl-9 md:pl-0">
                    <input
                      type="text"
                      aria-label={`Note about ${itemName(item)}`}
                      placeholder="Note (optional)"
                      value={notes[key] || ""}
                      onChange={(e) => setNotes((n) => ({ ...n, [key]: e.target.value }))}
                      className="min-w-0 flex-1 rounded-lg border border-surface-border bg-surface-card px-2.5 text-xs text-text-primary placeholder:text-text-muted md:w-44 md:flex-none"
                    />
                    {(["boost", "demote"] as const).map((signal) => (
                      <button
                        key={signal}
                        type="button"
                        onClick={() => void send(item, signal)}
                        disabled={sending[key]}
                        className="min-h-[40px] rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-40"
                      >
                        {signal === "boost" ? "Boost" : "Demote"}
                      </button>
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
