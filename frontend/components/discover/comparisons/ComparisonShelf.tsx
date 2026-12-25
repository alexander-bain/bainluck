"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import useSWR from "swr";
import { API_URL } from "@/lib/api";
import { ComparisonCard, comparisonId, type Comparison } from "./ComparisonCard";
import styles from "./comparisons.module.css";

const path = "/api/markets/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1";

async function readCards(preview: boolean): Promise<Comparison[]> {
  if (preview) {
    const { getIdTokenAfterAuthReady } = await import("@/lib/firebase");
    const token = await getIdTokenAfterAuthReady();
    if (!token) return [];
    const { adminFetchJSON } = await import("@/lib/adminFetch");
    const reply = await adminFetchJSON<{ cards: Comparison[] }>(path, token);
    return Array.isArray(reply.cards) ? reply.cards : [];
  }
  const reply = await fetch(API_URL + path, { credentials: "omit" });
  if (!reply.ok) return [];
  const { cards } = await reply.json();
  return Array.isArray(cards) ? cards : [];
}

export default function ComparisonShelf({ preview }: { preview: boolean }) {
  const { data, error } = useSWR([path, preview], () => readCards(preview), {
    refreshInterval: 60_000, shouldRetryOnError: false,
  });
  // SWR can reuse an unchanged response without rendering. The earliest
  // contract close must still retire its card, even while a refresh is offline.
  const [revision, recheck] = useReducer((value: number) => value + 1, 0);
  const now = Date.now();
  const cards = error ? [] : (data ?? []).filter(card => card && Date.parse(card.expires_at) > now);
  // A direct price may age out before its parent closes. Reuse the shelf's
  // wakeup so a cached reply loses just that option, keeping the ranges.
  const closes = cards.map(card => Date.parse(card.expires_at));
  for (const card of cards) {
    if (card.kind !== "shared_ladder" || card.method !== "peak_quoted_bin") continue;
    for (const line of card.score_lines ?? []) {
      const end = Date.parse(line.expires_at);
      if (end > now) closes.push(end);
    }
  }
  const close = Math.min(...closes);
  useEffect(() => {
    if (!Number.isFinite(close)) return;
    // Recheck distant deadlines in pieces to stay below the browser's delay limit.
    const delay = Math.min(Math.max(0, close - Date.now()), 2_147_483_647);
    const wake = window.setTimeout(recheck, delay);
    document.addEventListener("visibilitychange", recheck);
    return () => {
      window.clearTimeout(wake);
      document.removeEventListener("visibilitychange", recheck);
    };
  }, [close, revision]);

  if (!cards.length) return null;
  return <Rail cards={cards} />;
}

function Rail({ cards }: { cards: Comparison[] }) {
  const rail = useRef<HTMLDivElement>(null);
  const [[start, end], setRange] = useState([1, 1]);
  useEffect(() => {
    const node = rail.current!;
    const measure = () => {
      const bounds = node.getBoundingClientRect();
      const visible = Array.from(node.children).map((item, index) => {
        const { left, width } = item.getBoundingClientRect();
        const center = left + width / 2;
        return center >= bounds.left && center <= bounds.right ? index + 1 : 0;
      }).filter(Boolean);
      if (visible.length) setRange([visible[0], visible[visible.length - 1]]);
    };
    measure();
    const resize = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    resize?.observe(node);
    node.addEventListener("scroll", measure, { passive: true });
    return () => {
      resize?.disconnect();
      node.removeEventListener("scroll", measure);
    };
  }, [cards.length]);

  function step(delta: number) {
    const node = rail.current!;
    const target = node.children[start - 1 + delta] as HTMLElement | undefined;
    if (target) node.scrollTo({ left: target.offsetLeft });
  }

  return (
    <section className={styles.shelf} aria-label="Compare markets">
      <div className={styles.controls}>
        <h2>Side by side</h2>
        <span aria-live="polite">{start === end ? start : `${start}–${end}`} of {cards.length}</span>
        <button type="button" disabled={start <= 1} aria-label="Previous comparison" onClick={() => step(-1)}>
          <ChevronLeft size={18} />
        </button>
        <button type="button" disabled={end >= cards.length} aria-label="Next comparison" onClick={() => step(1)}>
          <ChevronRight size={18} />
        </button>
      </div>
      <div className={styles.rail} ref={rail}>
        {cards.map(card => <ComparisonCard key={comparisonId(card)} card={card} />)}
      </div>
    </section>
  );
}
