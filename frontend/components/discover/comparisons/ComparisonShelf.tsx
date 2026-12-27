"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, List } from "lucide-react";
import useSWR from "swr";
import { useSearchParams } from "next/navigation";
import { API_URL } from "@/lib/api";
import { ComparisonCard, comparisonId, type Comparison } from "./ComparisonCard";
import { useComparisonLinks } from "./ComparisonLink";
import { ComparisonDirectory } from "./ComparisonDirectory";
import directory from "./comparisonDirectory.module.css";
import styles from "./comparisons.module.css";

const path = "/api/markets/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1&ranks=1&milestones=1&fields=1&balances=1";

async function readCards(url: string, preview: boolean): Promise<Comparison[]> {
  if (preview) {
    const { getIdTokenAfterAuthReady } = await import("@/lib/firebase");
    const token = await getIdTokenAfterAuthReady();
    if (!token) return [];
    const { adminFetchJSON } = await import("@/lib/adminFetch");
    const reply = await adminFetchJSON<{ cards: Comparison[] }>(url, token);
    return Array.isArray(reply.cards) ? reply.cards : [];
  }
  const reply = await fetch(API_URL + url, { credentials: "omit" });
  if (!reply.ok) return [];
  const { cards } = await reply.json();
  return Array.isArray(cards) ? cards : [];
}

export default function ComparisonShelf({ preview }: { preview: boolean }) {
  const url = useSearchParams()?.get("cu") === "1" ? path + "&cu=1" : path;
  const { data, error } = useSWR([url, preview], () => readCards(url, preview), {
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
  const dialog = useRef<HTMLDialogElement>(null);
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

  const jump = useCallback((index: number, origin?: "feed") => {
    const node = rail.current;
    const card = node?.children[index] as HTMLElement | undefined;
    if (!node || !card) return;
    dialog.current?.close();
    node.scrollTo({ left: card.offsetLeft, behavior: "instant" });
    // Announce the chosen card. Tab continues to its first control or market.
    card.tabIndex = -1;
    card.focus({ preventScroll: true });
    if (origin === "feed") node.scrollIntoView({ block: "start", inline: "nearest", behavior: "instant" });
  }, []);
  useComparisonLinks(cards, jump);

  const visible = start === end ? start : `${start}–${end}`;
  const range = `${visible} of ${cards.length}`;
  return (
    <section className={styles.shelf} aria-label="Compare markets">
      <div className={styles.controls}>
        <h2>Side by side</h2>
        {cards.length > 1 ? (
          <button type="button" className={directory.browse} aria-haspopup="dialog"
            aria-label={`Browse comparisons, ${range}`} onClick={() => dialog.current?.showModal()}>
            <List size={16} aria-hidden />
            <span aria-live="polite">{range}</span>
          </button>
        ) : <span>{range}</span>}
        <button type="button" disabled={start <= 1} aria-label="Previous comparison" onClick={() => step(-1)}>
          <ChevronLeft size={18} />
        </button>
        <button type="button" disabled={end >= cards.length} aria-label="Next comparison" onClick={() => step(1)}>
          <ChevronRight size={18} />
        </button>
      </div>
      <div className={styles.rail + " scroll-mt-20"} ref={rail}>
        {cards.map(card => <ComparisonCard key={comparisonId(card)} card={card} />)}
      </div>
      {cards.length > 1 && (
        <dialog ref={dialog} className={directory.panel} aria-label="All comparisons">
          <ComparisonDirectory cards={cards} start={start} end={end}
            onChoose={jump} onClose={() => dialog.current?.close()} />
        </dialog>
      )}
    </section>
  );
}
