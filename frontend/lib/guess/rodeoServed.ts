// The served deck (#14961, Call 177): the cards the Rodeo and Showdown deal on
// the website once the server hands them out.
//
// WHAT IS SERVED. `GET /api/guess/rodeo/cards` returns, by default, only the
// cards that have been cleared to be dealt: today that is the Daily's
// hand-written slider cards, each with the world's percent read at that moment.
//
// WHAT HAPPENS WHEN IT IS NOT. A slow answer, an error, a body this page cannot
// read, or fewer than `SERVED_MIN_CARDS` readable cards: the page deals the
// starter bank it carries (`rodeoBank.ts`), as it did before, and says on its
// face when those numbers were read. A person never waits on this for more than
// `SERVED_WAIT_MS`, and never meets an empty page because of it.
//
// THE DECK IS READ CARD BY CARD. One card this page cannot read (a topic it
// does not know, a number that is not a whole percent from 1 to 99, no words)
// is left out. It does not cost the other cards.

import { useCallback, useEffect, useState } from "react";

import { API_URL } from "../api";
import { cleanRodeoCardSub, hasRodeoCardWords, RODEO_TOPICS, sanitizeRodeoBank, type RodeoCard, type RodeoTopic } from "./rodeo";
import { RODEO_BANK, RODEO_BANK_READ } from "./rodeoBank";
import { saveCardsFromDaily } from "./rodeoStorage";
import { SHOWDOWN_CARDS } from "./showdown";

/** Fewer served cards than this and the page keeps its own: two Showdown rounds with no card twice. */
export const SERVED_MIN_CARDS = SHOWDOWN_CARDS * 2;

/** How long the page waits for the served cards before it deals its own. */
export const SERVED_WAIT_MS = 4000;

/** How many cards the page asks for: the whole bank, which holds up to 50 in each of its four topics. */
export const SERVED_ASK = 200;

/** What the server calls a card that was first in a past Daily. */
const FROM_DAILY_SOURCE = "daily_stock";

export interface ServedDeck {
  cards: RodeoCard[];
  /** The ids of the cards that were first in a past Daily (#15481). */
  fromDaily: string[];
  /** When the server read the numbers, as it said it (ISO 8601). */
  readAt: string;
}

function readCard(raw: unknown): RodeoCard | null {
  if (typeof raw !== "object" || raw === null) return null;
  const c = raw as Record<string, unknown>;
  const id = typeof c.id === "string" ? c.id.trim() : "";
  const prompt = typeof c.prompt === "string" ? c.prompt.trim() : "";
  const topic = typeof c.topic === "string" ? c.topic : "";
  const answer = c.answer;
  if (!id || !hasRodeoCardWords({ prompt })) return null;
  if (!(RODEO_TOPICS as string[]).includes(topic)) return null;
  if (typeof answer !== "number" || !Number.isInteger(answer) || answer < 1 || answer > 99) return null;
  const cluster = typeof c.cluster === "string" && c.cluster.trim() ? c.cluster : undefined;
  const marketId =
    typeof c.market_id === "number" || typeof c.market_id === "string"
      ? String(c.market_id).trim() || undefined
      : typeof c.marketId === "number" || typeof c.marketId === "string"
        ? String(c.marketId).trim() || undefined
        : undefined;
  return {
    id,
    topic: topic as RodeoTopic,
    prompt,
    sub: cleanRodeoCardSub(c.sub),
    answer,
    ...(cluster ? { cluster } : {}),
    ...(marketId ? { marketId } : {}),
  };
}

export type ServedDeckClassification =
  | { state: "served"; deck: ServedDeck }
  | { state: "empty" }
  | { state: "not_found" }
  | { state: "failed" };

/**
 * Classify one parsed `/api/guess/rodeo/cards` JSON body into `"served"`,
 * a true `"empty"` (valid shape with fewer than `SERVED_MIN_CARDS` and no unreadable rows),
 * or `"failed"` (malformed envelope, or unreadable rows leaving fewer than `SERVED_MIN_CARDS`).
 */
export function classifyServedDeck(body: unknown): ServedDeckClassification {
  if (typeof body !== "object" || body === null) return { state: "failed" };
  const b = body as Record<string, unknown>;
  if (!Array.isArray(b.cards)) return { state: "failed" };
  const readAt = typeof b.read_at === "string" ? b.read_at : "";
  if (!readAt || Number.isNaN(Date.parse(readAt))) return { state: "failed" };
  const seen = new Set<string>();
  const cards: RodeoCard[] = [];
  const fromDaily: string[] = [];
  let unreadable = 0;
  for (const raw of b.cards) {
    const card = readCard(raw);
    if (card === null) {
      unreadable += 1;
      continue;
    }
    if (seen.has(card.id)) continue;
    seen.add(card.id);
    cards.push(card);
    if ((raw as { source?: unknown }).source === FROM_DAILY_SOURCE) fromDaily.push(card.id);
  }
  if (cards.length < SERVED_MIN_CARDS) {
    if (unreadable > 0) return { state: "failed" };
    return { state: "empty" };
  }
  return { state: "served", deck: { cards, fromDaily, readAt } };
}

/**
 * The cards of one answer from the server, read one at a time. `null` when the
 * answer is not a deck this page can deal from: no list, no time of reading, or
 * too few cards it can read.
 */
export function decodeServedDeck(body: unknown): ServedDeck | null {
  const classified = classifyServedDeck(body);
  return classified.state === "served" ? classified.deck : null;
}

/** "4:21 AM PT on Mon Dec 7": the time the numbers were read, in Pacific time, as the page prints it. */
export function readAtLabel(iso: string): string {
  const at = new Date(iso);
  const part = (options: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat("en-US", { timeZone: "America/Los_Angeles", ...options }).format(at);
  const time = part({ hour: "numeric", minute: "2-digit", hour12: true });
  return `${time} PT on ${part({ weekday: "short" })} ${part({ month: "short" })} ${part({ day: "numeric" })}`;
}

export async function fetchServedDeckResult(signal?: AbortSignal): Promise<ServedDeckClassification> {
  if (typeof fetch !== "function") return { state: "failed" };
  try {
    const res = await fetch(`${API_URL}/api/guess/rodeo/cards?limit=${SERVED_ASK}`, { cache: "no-store", signal });
    if (res.status === 404 || res.status === 410) return { state: "not_found" };
    if (!res.ok) return { state: "failed" };
    return classifyServedDeck(await res.json());
  } catch {
    // The network, a stopped request, a body that is not JSON: the page deals its own cards.
    return { state: "failed" };
  }
}

/** The served cards, or `null` for any reason they cannot be had. It never throws. */
export async function fetchServedDeck(signal?: AbortSignal): Promise<ServedDeck | null> {
  const res = await fetchServedDeckResult(signal);
  return res.state === "served" ? res.deck : null;
}

export type ServedDeckSourceState = "loading" | "served" | "failed" | "not_found" | "empty";

export interface RodeoDeck {
  /** False until the page knows which cards it deals. Nothing is dealt before then. */
  ready: boolean;
  /** True when the cards came from the server with numbers read at `readLabel`. */
  served: boolean;
  cards: RodeoCard[];
  /** When the numbers on these cards were read, as the page prints it. */
  readLabel: string;
  /** Distinguishes served vs truly empty vs failed served-deck fetches. */
  sourceState?: ServedDeckSourceState;
  /** Re-fetches `/api/guess/rodeo/cards` after a failure. */
  retry?: () => void;
}

const PAGE_DECK = { served: false, cards: sanitizeRodeoBank(RODEO_BANK), readLabel: RODEO_BANK_READ };

/**
 * The cards this visit deals: the served ones when they arrive in time and can
 * be read, the page's own otherwise. Decided once per visit, so a run never
 * changes decks under a person.
 */
export function useRodeoDeck(): RodeoDeck {
  const [attempt, setAttempt] = useState(0);
  const [deck, setDeck] = useState<RodeoDeck>({ ready: false, sourceState: "loading", ...PAGE_DECK });

  const retry = useCallback(() => {
    setDeck({ ready: false, sourceState: "loading", ...PAGE_DECK });
    setAttempt((n) => n + 1);
  }, []);

  useEffect(() => {
    let settled = false;
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const settle = (res: ServedDeckClassification) => {
      if (settled) return;
      settled = true;
      if (res.state === "served") saveCardsFromDaily(res.deck.fromDaily);
      setDeck(
        res.state === "served"
          ? {
              ready: true,
              served: true,
              cards: res.deck.cards,
              readLabel: readAtLabel(res.deck.readAt),
              sourceState: "served",
            }
          : { ready: true, ...PAGE_DECK, sourceState: res.state },
      );
    };
    const timer = setTimeout(() => {
      settle({ state: "failed" });
      controller?.abort();
    }, SERVED_WAIT_MS);
    void fetchServedDeckResult(controller?.signal).then((res) => {
      clearTimeout(timer);
      settle(res);
    });
    return () => {
      settled = true;
      clearTimeout(timer);
      controller?.abort();
    };
  }, [attempt]);

  return { ...deck, retry };
}
