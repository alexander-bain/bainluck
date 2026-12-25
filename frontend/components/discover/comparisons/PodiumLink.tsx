"use client";

import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from "react";
import { ArrowUp, ListOrdered } from "lucide-react";
import type { FeedFuturesData } from "@/lib/types";
import type { Comparison } from "./ComparisonCard";

type Destination = { count: number; expires: number; open: () => void };
type Links = ReadonlyMap<string, Destination>;
const empty: Links = new Map();
const Read = createContext(empty);
const Publish = createContext<((links: Links) => void) | null>(null);

// Scope links to this feed. A hidden, unauthorized or unmounted shelf cannot
// leave behind destinations on a different page or in another preview.
export function PodiumLinkProvider({ children }: { children: ReactNode }) {
  const [links, publish] = useState(empty);
  return (
    <Publish.Provider value={publish}>
      <Read.Provider value={links}>{children}</Read.Provider>
    </Publish.Provider>
  );
}

export function usePodiumLinks(cards: Comparison[], jump: (index: number, fromFeed: boolean) => void) {
  const publish = useContext(Publish);
  useLayoutEffect(() => {
    if (!publish) return;
    const links = new Map<string, Destination>();
    const seen = new Set<string>();
    cards.forEach((card, index) => {
      if (card.kind !== "podium") return;
      const count = card.market_ids.length;
      if ((count !== 2 && count !== 3) || new Set(card.market_ids).size !== count ||
          !card.market_ids.every(id => /^[1-9][0-9]*$/.test(id))) return;
      const expires = Date.parse(card.expires_at);
      if (!(expires > Date.now())) return;
      for (const id of card.market_ids) {
        const key = card.source + "/" + id;
        // Never guess between two different tables for the same contract.
        if (seen.has(key)) links.delete(key);
        else links.set(key, { count, expires, open: () => jump(index, true) });
        seen.add(key);
      }
    });
    publish(links.size ? links : empty);
    return () => publish(empty);
  }, [cards, jump, publish]);
}

type Market = Pick<FeedFuturesData, "id" | "source" | "source_count" | "status" | "resolved" | "winner">;

export function PodiumLink({ market }: { market: Market }) {
  const links = useContext(Read);
  if (!market.source || market.source_count !== 1 || market.status !== "open" ||
      market.resolved || market.winner) return null;
  const target = links.get(market.source + "/" + market.id);
  if (!target || target.expires <= Date.now()) return null;

  return (
    <button
      type="button"
      className="mt-1 flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-surface-card text-sm font-semibold text-[var(--kit-accent)] hover:underline focus-visible:outline-2"
      onClick={() => { if (target.expires > Date.now()) target.open(); }}
    >
      <ListOrdered size={17} aria-hidden />
      {target.count === 3 ? "Compare #1, #2 and #3" : "Compare #1 and #2"}
      <ArrowUp size={15} aria-hidden />
    </button>
  );
}
