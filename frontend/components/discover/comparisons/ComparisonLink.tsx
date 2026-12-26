"use client";

import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from "react";
import { ArrowUp, ChartNoAxesColumn, ListOrdered } from "lucide-react";
import type { FeedFuturesData } from "@/lib/types";
import type { Comparison } from "./ComparisonCard";

type Destination = { label: string; ranked: boolean; expires: number; open: () => void };
type Links = ReadonlyMap<string, Destination>;
const empty: Links = new Map();
const Read = createContext(empty);
const Publish = createContext<((links: Links) => void) | null>(null);

// Scope links to this feed. A hidden, unauthorized or unmounted shelf cannot
// leave behind destinations on a different page or in another preview.
export function ComparisonLinkProvider({ children }: { children: ReactNode }) {
  const [links, publish] = useState(empty);
  return (
    <Publish.Provider value={publish}>
      <Read.Provider value={links}>{children}</Read.Provider>
    </Publish.Provider>
  );
}

function linkLabel(card: Comparison) {
  switch (card.kind) {
    case "milestones": return card.subject === "Department" ? "Compare departments" : "Compare " + card.section.toLowerCase();
    case "podium":
      if (card.rank_type === "top") return "Compare rank cutoffs";
      if (card.rank_type === "team") return "Compare team selections";
      if (card.market_ids.length === 3) return "Compare #1, #2 and #3";
      if (card.market_ids.length === 2) return "Compare #1 and #2";
      return null;
    case "opening_weekend":
      return card.market_ids.length === 2 ? "Compare opening weekends" : null;
    case "shared_ladder":
      switch (card.measure) {
        case "rotten tomatoes score": return "Compare movie scores";
        case "peak daily youtube views": return "Compare peak daily views";
        case "revenue": return "Compare quarterly revenue";
        case "government budget balance": return "Compare budget balances";
        default: return null;
      }
    case "award_count":
      return card.measure === "oscar_nominations" ? "Compare Oscar nominations" : "Compare Golden Globe wins";
    case "season_total":
      return card.measure === "nba_wins" ? "Compare NBA wins" : "Compare NHL points";
    case "football_wins": return "Compare NFL wins";
    case "college_wins": return "Compare college wins";
    default: return null;
  }
}

export function useComparisonLinks(cards: Comparison[], jump: (index: number, origin: "feed") => void) {
  const publish = useContext(Publish);
  useLayoutEffect(() => {
    if (!publish) return;
    const links = new Map<string, Destination>();
    const seen = new Set<string>();
    cards.forEach((card, index) => {
      const label = linkLabel(card);
      const expires = Date.parse(card.expires_at);
      if (!label || !(expires > Date.now())) return;
      // Use every linked parent exactly once. Never join on a child outcome ID.
      const ids = "market_ids" in card ? card.market_ids : card.rows.map(row => row.market_id);
      if (ids.length < 2 || new Set(ids).size !== ids.length ||
          !ids.every(id => typeof id === "string" && /^[1-9][0-9]*$/.test(id))) return;
      const target = { label, ranked: card.kind === "podium" || card.kind === "milestones", expires, open: () => jump(index, "feed") };
      for (const id of ids) {
        const key = card.source + "/" + id;
        // Never guess between two different tables for the same contract.
        if (seen.has(key)) links.delete(key);
        else links.set(key, target);
        seen.add(key);
      }
    });
    publish(links.size ? links : empty);
    return () => publish(empty);
  }, [cards, jump, publish]);
}

type Market = Pick<FeedFuturesData, "id" | "source" | "source_count" | "status" | "resolved" | "winner">;

export function ComparisonLink({ market }: { market: Market }) {
  const links = useContext(Read);
  if (!market.source || market.source_count !== 1 || market.status !== "open" ||
      market.resolved || market.winner) return null;
  const target = links.get(market.source + "/" + market.id);
  if (!target || target.expires <= Date.now()) return null;

  const Icon = target.ranked ? ListOrdered : ChartNoAxesColumn;
  return (
    <button
      type="button"
      className="mt-1 flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-surface-card text-sm font-semibold text-[var(--kit-accent)] hover:underline focus-visible:outline-2"
      onClick={() => { if (target.expires > Date.now()) target.open(); }}
    >
      <Icon size={17} aria-hidden />
      {target.label}
      <ArrowUp size={15} aria-hidden />
    </button>
  );
}
