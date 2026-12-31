// The question an ad asked, when it isn't one of the day's fifteen (#15273, ruling 915).
//
// A paid ad's link can name it: `/guess?utm_medium=paid&...&opener=boston`. That visitor answers
// the ad's question first and then plays the day's cards as they are. The question is in nobody's
// Daily: it changes no score, streak or board.
//
// It must never stand between an ad visitor and the game. When the server has no such question,
// or is slow to say, they start on the day's own card 1.
//
// Someone who answered it can send it on, to the other side of a hometown question first of all.
// That link holds the same name and the answer they tapped (`ask`), and nothing else about them. The
// friend answers it beside theirs and then plays the day's cards.
//
// Easy to undo: take `opener=` off the ad's link.

import { buildOutgoingShareUrl } from "../share";
import { isPaidAdLink } from "./adLink";
import { isValidGuess } from "./engine";
import { questionShareText, readAsk } from "./oneQuestion";
import type { PackCard, VersusCard } from "./types";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const OPENER_NAME = /^[a-z0-9_]{1,24}$/;
/** How long an ad visitor waits for the ad's question before the game goes on without it. */
export const AD_OPENER_TIMEOUT_MS = 2_500;

const slotFor = (name: string) => `bainluck_guess_ad_opener:${name}`;

/** The question this ad's link names, unless this phone has answered it before. */
export function adOpenerFrom(params: URLSearchParams): string | null {
  const name = params.get("opener") ?? "";
  if (!isPaidAdLink(params) || !OPENER_NAME.test(name)) return null;
  try {
    if (window.localStorage.getItem(slotFor(name))) return null;
  } catch {
    // A browser that keeps nothing asks again after a reload.
  }
  return name;
}

/** Its answer is on screen from here on, so it is not asked again. */
export function keepAdOpenerAnswered(name: string, pick: number): void {
  try {
    window.localStorage.setItem(slotFor(name), `pick:${pick}`);
  } catch {
    // Nothing is kept. The game goes on.
  }
}

/** What this phone answered. Null when it hasn't, or did so before the answer itself was kept. */
export function adOpenerAnswer(name: string): number | null {
  try {
    const kept = /^pick:([01])$/.exec(window.localStorage.getItem(slotFor(name)) ?? "");
    return kept ? Number(kept[1]) : null;
  } catch {
    return null;
  }
}

/** Who sits on the other side of a hometown question, for the button that sends it there. */
const RIVALS: Record<string, string> = { boston: "Yankees fan", chicago: "Packers fan" };

/** Goes on the link, so friends who arrive from it are counted on a row of their own. */
export const ASK_RIVAL_TAG = "ask_rival";
/** The same, for someone sent the question by a friend who had been sent it too. */
export const ASK_RIVAL_PASSED_ON_TAG = "ask_rival_passed_on";

export const openerSendLabel = (name: string): string => `Ask a ${RIVALS[name] ?? "friend"}`;

/** The sender's pick, and never whether it was right. */
export function openerShareText(name: string, card: VersusCard, pick: number): string {
  const words = questionShareText(card, pick);
  return RIVALS[name] ? `One for a ${RIVALS[name]}: ${words}` : words;
}

export function openerShareUrl(name: string, pick: number, tag: string): string {
  return buildOutgoingShareUrl({
    path: "/guess",
    surface: "game",
    contentType: "game",
    itemId: `opener_${name}`,
    params: { c: "invite", opener: name, ask: String(pick), utm_content: tag },
  });
}

export interface AskedOpener {
  name: string;
  /** The answer that the friend tapped. */
  pick: number;
}

/** The ad's question that a friend sent with their own answer, or null when this link holds none. */
export function askedOpenerFrom(params: URLSearchParams): AskedOpener | null {
  const name = params.get("opener") ?? "";
  const pick = readAsk(params.get("ask"));
  if (params.get("c") !== "invite" || isPaidAdLink(params) || !OPENER_NAME.test(name)) return null;
  // It belongs to no day and no group. A link with either is another kind of link.
  if (params.has("day") || params.has("group")) return null;
  return pick === 0 || pick === 1 ? { name, pick } : null;
}

export function isPlayableOpener(card: unknown): card is VersusCard {
  const { kind, prompt, options } = (card ?? {}) as Partial<VersusCard>;
  return (
    kind === "versus" &&
    typeof prompt === "string" &&
    Array.isArray(options) &&
    options.length === 2 &&
    options.every((option) => Boolean(option?.label) && Number.isFinite(option.percent)) &&
    isValidGuess(card as VersusCard, 0)
  );
}

/** Whether the day's card 1 already asks what the ad asked. The two sides can be in either order. */
export function isCardOneToo(opener: VersusCard, cardOne: PackCard | undefined): boolean {
  if (cardOne?.kind !== "versus") return false;
  const labels = new Set(cardOne.options.map((option) => option.label));
  return opener.options.every((option) => labels.has(option.label));
}

/** The ad's question at live prices. Null, never an error, when it can't be asked now. */
export async function fetchAdOpener(name: string): Promise<VersusCard | null> {
  const request = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const tooSlow = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      resolve(null);
      request.abort();
    }, AD_OPENER_TIMEOUT_MS);
  });
  const answer = (async () => {
    try {
      const res = await fetch(`${API_URL}/api/guess/openers/${name}`, { signal: request.signal, credentials: "omit" });
      if (!res.ok) return null;
      const { card } = (await res.json()) as { card?: unknown };
      return isPlayableOpener(card) ? card : null;
    } catch {
      return null;
    }
  })();
  try {
    return await Promise.race([answer, tooSlow]);
  } finally {
    clearTimeout(timer);
  }
}
