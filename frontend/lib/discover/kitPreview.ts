// Kit v1 looks for Discover's grouped cards, for the owner only (#13551).
//
// `?kit=1` asks for them in this browser and `?kit=0` stops asking, the same
// arrangement as `?moves=1` (#9878). A browser that did not ask, or that holds
// no signed-in account, does nothing here: no request, no code loaded, no card
// changed.
//
// For the owner, the page sends the grouped cards it holds and gets a kit card
// back for each one that fits. Three rules keep the page true and still:
//
// - A kit card is drawn only for the card it was built from. When a price moves
//   it keeps what it shows while the new one is built, for 2.5 seconds at most.
//   When a member settles, joins or leaves it goes at once.
// - A card on the screen never turns into a kit card. The first cards wait
//   behind a placeholder for their answer, for 3 seconds at most. Later cards
//   change only while they are still wholly below the screen.
// - Anything late, missing or unreadable means today's card.

import type { ComponentType } from "react";
import type { KitV1CardSpec } from "@/components/discover/kit/types";
import { hasStoredAccountSession } from "@/lib/adminAccountSession";
import type { FeedBundleData, FeedItem } from "@/lib/types";

export const KIT_PREVIEW_PARAM = "kit";
export const KIT_PREVIEW_STORAGE_SLOT = "discover_kit_cards_on";
/**
 * SIGNED_IN_MARKER and BACKEND_AUTH_KEY, written out: importing them would load
 * the sign-in code on every reader's page. A test holds them to the originals.
 */
export const SIGN_IN_MARKS = ["bainluck_previouslySignedIn", "bainluck_backendAuth"] as const;

export const KIT_WAIT_MS = 3_000;
export const KIT_KEEP_MS = 2_500;
export const KIT_ANSWER_MS = 4_000;
/** The server's own limit is the same (`KIT_DISCOVER_MAX_CARDS`). */
export const KIT_CARDS_PER_REQUEST = 24;
const GATHER_MS = 40;
/** The grading pages draw the same cards; they must never change under a grader. */
const DISCOVER_PAGES = new Set(["/", "/discover"]);

// ── What is sent ──

export interface SentCard {
  key: string;
  /** The card as JSON: what the server reads, and what its answer is true of. */
  body: string;
  /** Who is on the card and what has its result, whatever the prices do. */
  cast: string;
}

/** Heavy or ticking fields that no kit card draws. */
const NOT_SENT = new Set([
  "discover_llm",
  "last_updated",
  "market_tags",
  "newest_outcome_updated_at",
  "observed_at",
  "price_observed_at",
  "prices_updated_at",
  "updated_at",
  "volume",
]);
/** A game's score and prices tick by the second; its row carries what the card prints. */
const SENT_OF_A_GAME = [
  "id",
  "sport",
  "sport_name",
  "home_team",
  "away_team",
  "home_team_data",
  "away_team_data",
  "home_art",
  "away_art",
  "commence_time",
  "completed_at",
  "status",
  "is_live",
  "winner",
  "result",
  "source",
  "sources",
];
/** Set only when something on the card has its result. */
const RESULT_MARKS = new Set([
  "completed_at",
  "is_settled",
  "is_winner",
  "resolved",
  "result",
  "settled",
  "settled_at",
  "settled_winner",
  "stage_1_settled",
  "stage_2_settled",
  "stage_2_winner_subject",
  "winner",
  "winning_outcome",
]);
const IS_OVER = /^(resolved|closed|settled|final|finalized|completed|cancell?ed|voided)$/i;
/** `RETRACTED_RESOLUTION_SOURCE`, written out: a grade that was taken back is no result. */
export const TAKEN_BACK = "ungradeable_result";

/**
 * Does this field say that what holds it has its result? The server's own rule
 * (`_is_decided`): a date settled No can say so by its source alone, and an answer
 * at exactly 0 or 1 is not a chance any more.
 */
function saysItIsOver(key: string, value: unknown): boolean {
  if (key === "status") return IS_OVER.test(String(value));
  if (key === "probability") return value === 0 || value === 1;
  if (key === "resolution_source") return Boolean(value) && value !== TAKEN_BACK;
  return Boolean(value) && RESULT_MARKS.has(key);
}

function sourceKeys(mark: unknown): { sources: { key: unknown }[] } {
  const listed = (mark as { sources?: { key?: unknown }[] } | null)?.sources;
  return { sources: Array.isArray(listed) ? listed.map((s) => ({ key: s?.key })) : [] };
}

const idOf = (member: FeedItem) => (member.data as { id?: number | string }).id;

function sentMember(member: FeedItem): object {
  const data = member.data as unknown as Record<string, unknown>;
  if (member.type !== "event") return { type: member.type, data };
  const game = Object.fromEntries(SENT_OF_A_GAME.map((field) => [field, data[field]]));
  return { type: "event", data: { ...game, source_mark: data.source_mark } };
}

/**
 * The card the page holds, ready to send. Null when it is not a readable grouped
 * card. Why a card is in this reader's feed is not part of it, and is never sent.
 */
export function sentCard(card: Pick<FeedItem, "headline" | "data">): SentCard | null {
  try {
    const data = card.data as FeedBundleData;
    const rows = [...(data.roundup?.rows ?? []), ...(data.roundup?.machinery_card?.rows ?? [])];
    const printedGames = new Set<unknown>(rows.map((row) => row.event_id));
    const members = data.items.filter((m) => m.type !== "event" || printedGames.has(idOf(m)));
    const sent = {
      type: "bundle",
      headline: card.headline,
      data: { ...data, items: members.map(sentMember) },
    };
    const cast = members.map((m) => `${m.type} ${idOf(m)}`);
    const body = JSON.stringify(sent, function (this: Record<string, unknown>, key, value) {
      if (NOT_SENT.has(key)) return undefined;
      if (saysItIsOver(key, value)) {
        const whose = this.id ?? this.outcome_id ?? this.name ?? this.label ?? "";
        cast.push(`${key} ${String(value)} ${String(whose)}`);
      }
      return key.endsWith("source_mark") ? sourceKeys(value) : value;
    });
    return data.id ? { key: String(data.id), body, cast: cast.sort().join("|") } : null;
  } catch {
    return null;
  }
}

// ── The switch, the owner check and the answers ──

export interface KitCardProps {
  spec: KitV1CardSpec;
  item: FeedItem;
  positionIndex?: number;
  onDismiss?: () => void;
  /** Opens today's card with every member, for a set that has no page of its own. */
  onOpenAll: () => void;
}

/** Everything outside this file that the preview needs, so a test can stand in for it. */
export interface KitPreviewWorld {
  page: () => { pathname: string; search: string } | null;
  storage: () => Pick<Storage, "getItem" | "setItem"> | null;
  signedIn: () => boolean;
  isOwner: () => Promise<boolean>;
  /** Resolves with `{ card key: answer }`. */
  ask: (body: string) => Promise<Record<string, unknown>>;
  /** The drawing half, loaded only for the owner. */
  drawing: () => Promise<{
    KitPreviewCard: ComponentType<KitCardProps>;
    readKitAnswer: (answer: unknown) => KitV1CardSpec | null;
  }>;
}

interface Answer {
  cast: string;
  spec: KitV1CardSpec | null;
  /** May it be drawn, or was today's card already on the screen when it came? */
  drawn: boolean;
}

const inTime = <T>(work: Promise<T>, ms: number): Promise<T> =>
  Promise.race([
    work,
    new Promise<never>((_, reject) => setTimeout(() => reject(new Error("too late")), ms)),
  ]);

export function createKitPreview(world: KitPreviewWorld) {
  let phase: "unread" | "off" | "checking" | "on" = "unread";
  let waiting = false;
  let started = false;
  let gathering = false;
  let asking = 0;
  let drawing: Awaited<ReturnType<KitPreviewWorld["drawing"]>> | null = null;
  const listeners = new Set<() => void>();
  const answers = new Map<string, Answer>();
  /** The newest version of each card, as sent or about to be. */
  const wanted = new Map<string, string>();
  const queue = new Map<string, { sent: SentCard; isBelow: () => boolean }>();
  const keeping = new Map<string, ReturnType<typeof setTimeout>>();
  const expired = new Set<string>();

  const tell = () => listeners.forEach((listener) => listener());

  const param = () => new URLSearchParams(world.page()?.search ?? "").get(KIT_PREVIEW_PARAM);

  function remember(value: "1" | "0") {
    try {
      world.storage()?.setItem(KIT_PREVIEW_STORAGE_SLOT, value);
    } catch {
      // Nothing to remember in a browser without storage.
    }
  }

  /** Did this browser ask? The link wins over the remembered choice. */
  function requested(): boolean {
    const link = param();
    if (link === "1" || link === "0") return link === "1";
    try {
      return world.storage()?.getItem(KIT_PREVIEW_STORAGE_SLOT) === "1";
    } catch {
      return false;
    }
  }

  function read(): "off" | "checking" | "on" {
    const page = world.page();
    if (!page || !DISCOVER_PAGES.has(page.pathname)) return "off";
    if (phase === "unread") {
      phase = requested() && world.signedIn() ? "checking" : "off";
      waiting = phase === "checking";
    }
    return phase;
  }

  function endWait() {
    waiting = false;
    tell();
  }

  async function start() {
    const lastMoment = setTimeout(endWait, KIT_WAIT_MS);
    try {
      if (!(await world.isOwner())) throw new Error("not the owner");
      if (param() === "1") remember("1");
      drawing = await world.drawing();
      phase = "on";
      tell();
      // No grouped card among the first ones: there is nothing to wait for.
      setTimeout(() => wanted.size === 0 && endWait(), 2 * GATHER_MS);
    } catch {
      phase = "off";
      clearTimeout(lastMoment);
      endWait();
    }
  }

  function subscribe(listener: () => void): () => void {
    listeners.add(listener);
    if (!started && world.page() && DISCOVER_PAGES.has(world.page()!.pathname)) {
      started = true;
      if (param() === "0") remember("0");
      if (read() === "checking") void start();
    }
    return () => listeners.delete(listener);
  }

  const isDrawn = (key: string, cast: string) => {
    const answer = answers.get(key);
    return Boolean(answer?.spec && answer.drawn && answer.cast === cast && !expired.has(key));
  };

  /** Ask for this card's kit look, unless the answer for exactly this card is here. */
  function want(sent: SentCard | null, isBelow: () => boolean) {
    if (!sent || wanted.get(sent.key) === sent.body) return;
    wanted.set(sent.key, sent.body);
    queue.set(sent.key, { sent, isBelow });
    if (answers.has(sent.key) && !keeping.has(sent.key)) {
      const giveUp = () => {
        expired.add(sent.key);
        tell();
      };
      keeping.set(sent.key, setTimeout(giveUp, KIT_KEEP_MS));
    }
    if (!gathering) {
      gathering = true;
      setTimeout(send, GATHER_MS);
    }
  }

  async function send() {
    const batch = [...queue.values()].slice(0, KIT_CARDS_PER_REQUEST);
    batch.forEach(({ sent }) => queue.delete(sent.key));
    gathering = queue.size > 0;
    if (gathering) setTimeout(send, 0);
    const cards = batch.map(({ sent }) => `{"key":${JSON.stringify(sent.key)},"item":${sent.body}}`);
    let replies: Record<string, unknown> = {};
    asking += 1;
    try {
      replies = await inTime(world.ask(`{"cards":[${cards.join(",")}]}`), KIT_ANSWER_MS);
    } catch {
      // Refused, broken or too slow: every card of this request keeps today's look.
    }
    asking -= 1;
    for (const { sent, isBelow } of batch) {
      // The card changed after it was sent: its newer version has its own answer coming.
      if (wanted.get(sent.key) !== sent.body) continue;
      const drawn = isDrawn(sent.key, sent.cast) || waiting || isBelow();
      const spec = drawing?.readKitAnswer(replies?.[sent.key]) ?? null;
      answers.set(sent.key, { cast: sent.cast, spec, drawn });
      clearTimeout(keeping.get(sent.key));
      keeping.delete(sent.key);
      expired.delete(sent.key);
    }
    if (gathering || asking) tell();
    else endWait();
  }

  return {
    subscribe,
    want,
    isOn: () => read() === "on",
    /** The first cards are waiting for their answer: draw no card yet. */
    isWaiting: () => read() !== "off" && waiting,
    /** The kit card to draw for this card, or null for today's. */
    lookFor(sent: SentCard | null): KitV1CardSpec | null {
      return sent && isDrawn(sent.key, sent.cast) ? answers.get(sent.key)!.spec : null;
    },
    Card: () => drawing?.KitPreviewCard ?? null,
  };
}

const owner = () => import("./kitPreviewOwner");

export const kitPreview = createKitPreview({
  page: () => (typeof window === "undefined" ? null : window.location),
  storage: () => {
    try {
      return window.localStorage;
    } catch {
      return null;
    }
  },
  signedIn: () => hasStoredAccountSession(...SIGN_IN_MARKS),
  isOwner: async () => (await owner()).isOwner(),
  ask: async (body) => (await owner()).askForKitCards(body),
  drawing: () => import("@/components/discover/kit/KitPreviewCard"),
});
