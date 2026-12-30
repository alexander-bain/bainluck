"use client";

import { useEffect, useRef, useState } from "react";
import MarketAhead from "@/components/futures/MarketAhead";
import { API_URL } from "@/lib/api";
import { detailIdFromHref, parkEventOpenIntent } from "@/lib/event/detailBoot";

/** Desktop hover must rest this long on an event link before it costs a request. */
const HOVER_DWELL_MS = 120;
/** At most this many hover-started parks per rolling minute (anonymous rate budget). */
const HOVER_PARKS_PER_MINUTE = 8;

/**
 * #1469 — starts an event page's hero + chart requests at the moment a reader commits to opening
 * it (a plain left click / tap, or a resting desktop hover), instead of after the route payload and
 * the page chunk arrive. One document-level listener covers every surface that links to
 * `/events/{id}` (Discover, Sports, search, team pages). See `parkEventOpenIntent`.
 *
 * #11932 — a market page (`/futures/{id}`) does the same with its one first request, see `MarketAhead`.
 */
export default function EventOpenIntent() {
  const [marketId, setMarketId] = useState<number | null>(null);
  /** The market a resting mouse has read; a second rest on it costs nothing, unless that read failed. */
  const hoveredMarket = useRef<number | null>(null);

  useEffect(() => {
    const anchorFor = (target: EventTarget | null): Element | null => {
      if (!(target instanceof Element)) return null;
      const anchor = target.closest("a[href]");
      const linkTarget = anchor?.getAttribute("target");
      return linkTarget && linkTarget !== "_self" ? null : anchor;
    };
    const idFor = (anchor: Element | null, page: "events" | "futures"): number | null =>
      detailIdFromHref(anchor?.getAttribute("href"), window.location.origin, page);

    const onClick = (e: MouseEvent) => {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const anchor = anchorFor(e.target);
      const event = idFor(anchor, "events");
      if (event) parkEventOpenIntent(API_URL, event);
      const market = idFor(anchor, "futures");
      // A button on the card (its pin) is not the way to the page.
      if (market && !anchor?.contains((e.target as Element).closest("button"))) setMarketId(market);
    };

    let hoverTimer: ReturnType<typeof setTimeout> | undefined;
    let hovered: string | null = null;
    const hoverStarts: number[] = [];
    const onPointerOver = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      const anchor = anchorFor(e.target);
      const event = idFor(anchor, "events");
      const market = idFor(anchor, "futures");
      const over = event ? `events/${event}` : market ? `futures/${market}` : null;
      if (over === hovered) return;
      if (hoverTimer) clearTimeout(hoverTimer);
      hovered = over;
      if (!over) return;
      hoverTimer = setTimeout(() => {
        const now = Date.now();
        while (hoverStarts.length && now - hoverStarts[0] > 60_000) hoverStarts.shift();
        if (hoverStarts.length >= HOVER_PARKS_PER_MINUTE) return;
        if (event && parkEventOpenIntent(API_URL, event)) hoverStarts.push(now);
        if (market && market !== hoveredMarket.current) {
          hoveredMarket.current = market;
          setMarketId(market);
          hoverStarts.push(now);
        }
      }, HOVER_DWELL_MS);
    };

    document.addEventListener("click", onClick, true);
    document.addEventListener("pointerover", onPointerOver, { passive: true });
    return () => {
      if (hoverTimer) clearTimeout(hoverTimer);
      document.removeEventListener("click", onClick, true);
      document.removeEventListener("pointerover", onPointerOver);
    };
  }, []);

  const forget = () => {
    hoveredMarket.current = null;
    setMarketId(null);
  };
  return marketId ? <MarketAhead marketId={marketId} onFail={forget} /> : null;
}
