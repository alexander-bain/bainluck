import type { Metadata } from "next";

import { API_URL } from "../api";
import { cleanDailyNickname } from "./api";
import { fullPoints } from "./engine";
import type { GamePack, PackCard } from "./types";

export const DEFAULT_GUESS_TITLE = "Guess the Chance";
export const PLAIN_GUESS_DESCRIPTION =
  "Fifteen cards a day. Guess what the world thinks will happen and see how close you get. No betting.";
export const GUESS_SHARE_IMAGE = "/guess/opengraph-image";
export const GUESS_SHARE_ALT = "Guess the Chance — 15 cards on Bain Luck. No betting.";

export const PACK_METADATA_REVALIDATE_SECONDS = 600;
export const PACK_METADATA_TIMEOUT_MS = 2000;

const PERCENT_DIGIT_RE = /\d+\s*%/;
const VENUE_NAME_RE = /\b(kalshi|polymarket|draftkings|fanduel|betmgm|caesars|bovada|sportsbook)\b/i;
const SPORTS_TOPIC_RE = /^(?:sports?|nfl|nba|mlb|nhl|wnba|ncaa[bfw]?|golf|pga|lpga|tennis|mma|ufc|boxing|f1|soccer|football|basketball|baseball|hockey|cricket)$/i;
const KEEP_THIRD_PREPOSITIONS = new Set([
  "for",
  "to",
  "in",
  "on",
  "at",
  "by",
  "with",
  "from",
  "as",
  "over",
  "under",
  "before",
  "after",
]);
const ARTICLES = new Set(["a", "an", "the"]);

export interface PreviewSubjectPick {
  subjects: [string, string, string];
  halfSentences: [string, string, string];
  remaining: number;
}

export interface ChallengeMetaParams {
  name: string | null;
  score: number | null;
}

function firstParam(raw: string | string[] | null | undefined): string | null {
  if (Array.isArray(raw)) return raw[0] ?? null;
  return typeof raw === "string" ? raw : null;
}

function hasDisallowedShareText(text: string): boolean {
  return PERCENT_DIGIT_RE.test(text) || VENUE_NAME_RE.test(text);
}

function bareWord(word: string): string {
  return word.toLowerCase().replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, "");
}

export function isSportsTopic(topic: string): boolean {
  return SPORTS_TOPIC_RE.test(topic.trim());
}

/**
 * Cut a card's `short` name into a half-sentence teaser (641: C):
 * - requires at least 3 words;
 * - takes the first two words, or three when word 3 is a preposition;
 * - never ends on an article (`a`, `an`, `the`);
 * - returns `null` if no cut can leave a strictly shorter prefix than `short`,
 *   or append `…` (single unicode ellipsis, no space before it).
 */
export function cutToHalfSentence(short: string): string | null {
  const words = String(short ?? "").replace(/\s+/g, " ").trim().split(" ").filter(Boolean);
  if (words.length < 3) return null;

  let count = 2;
  if (KEEP_THIRD_PREPOSITIONS.has(bareWord(words[2]))) {
    count = 3;
  }
  while (count > 0 && ARTICLES.has(bareWord(words[count - 1]))) {
    count -= 1;
  }
  if (count < 1 || count >= words.length) return null;

  const prefix = words.slice(0, count).join(" ").replace(/[,:;.!?-]+$/, "").trim();
  if (!prefix) return null;
  return `${prefix}\u2026`;
}

/**
 * Walk `cards` in order and pick one subject per distinct topic (up to 3),
 * allowing at most one sports topic when the pack has any non-sports topic.
 * Prefers cards in each topic whose `short` produces a valid half-sentence cut;
 * falls back to the first safe `short` in that topic only if none can be cut.
 */
export function pickPreviewSubjects(cards: readonly PackCard[]): PreviewSubjectPick | null {
  if (!Array.isArray(cards) || cards.length < 3) return null;

  const hasNonSports = cards.some((card) => {
    const topic = String(card?.topic ?? "").trim();
    return Boolean(topic) && !isSportsTopic(topic);
  });

  // Group eligible cards by normalized topic key in first-appearance order.
  const topicOrder: string[] = [];
  const candidatesByTopic = new Map<string, { short: string; half: string | null }[]>();
  let pickedSports = false;

  for (const card of cards) {
    if (!card) continue;
    const topicRaw = String(card.topic ?? "").trim();
    const topicKey = topicRaw.toLowerCase();
    const short = String(card.short ?? "").replace(/\s+/g, " ").trim();
    if (!topicKey || !short) continue;
    if (hasDisallowedShareText(short)) continue;

    if (!candidatesByTopic.has(topicKey)) {
      const cardIsSports = isSportsTopic(topicKey);
      if (hasNonSports && cardIsSports && pickedSports) continue;
      if (cardIsSports) pickedSports = true;
      topicOrder.push(topicKey);
      candidatesByTopic.set(topicKey, []);
    }

    candidatesByTopic.get(topicKey)!.push({
      short,
      half: cutToHalfSentence(short),
    });
  }

  const subjects: string[] = [];
  const halfSentences: string[] = [];

  for (const topicKey of topicOrder) {
    if (subjects.length >= 3) break;
    const list = candidatesByTopic.get(topicKey) ?? [];
    if (!list.length) continue;
    const bestCuttable = list.find((entry) => entry.half !== null);
    const chosen = bestCuttable ?? list[0];
    subjects.push(chosen.short);
    halfSentences.push(chosen.half ?? chosen.short);
  }

  if (subjects.length < 3) return null;
  return {
    subjects: [subjects[0], subjects[1], subjects[2]],
    halfSentences: [halfSentences[0], halfSentences[1], halfSentences[2]],
    remaining: Math.max(0, cards.length - 3),
  };
}

export function maxPackScore(pack: GamePack): number {
  if (!pack || !Array.isArray(pack.cards)) return 0;
  return pack.cards.reduce((sum, card) => sum + fullPoints(card), 0);
}

/**
 * Parse `n` (exactly `cleanDailyNickname`) and `s` (whole integer in `[0, maxScore]`).
 */
export function parseChallengeParams(
  rawName: string | string[] | null | undefined,
  rawScore: string | string[] | null | undefined,
  maxScore: number,
): ChallengeMetaParams {
  const nVal = firstParam(rawName);
  const sVal = firstParam(rawScore)?.trim() ?? "";

  let name: string | null = null;
  if (nVal) {
    const cleaned = cleanDailyNickname(nVal);
    if (cleaned && !hasDisallowedShareText(cleaned)) {
      name = cleaned;
    }
  }

  let score: number | null = null;
  if (/^\d+$/.test(sVal) && Number.isFinite(maxScore) && maxScore >= 0) {
    const parsed = Number(sVal);
    if (Number.isSafeInteger(parsed) && parsed >= 0 && parsed <= maxScore) {
      score = parsed;
    }
  }

  return { name, score };
}

export async function fetchPackForMetadata(day?: string | string[] | null): Promise<GamePack | null> {
  const cleanDay = firstParam(day)?.trim() ?? "";
  const qs = cleanDay ? `?day=${encodeURIComponent(cleanDay)}` : "";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PACK_METADATA_TIMEOUT_MS);

  try {
    const res = await fetch(`${API_URL}/api/guess/today${qs}`, {
      next: { revalidate: PACK_METADATA_REVALIDATE_SECONDS },
      signal: controller.signal,
    });
    if (!res.ok) return null;
    const data = (await res.json()) as { pack?: GamePack } | null;
    if (!data?.pack || !Array.isArray(data.pack.cards) || data.pack.cards.length === 0) {
      return null;
    }
    return data.pack;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

export function buildGuessShareMetadata(input: {
  pack: GamePack | null;
  rawName?: string | string[] | null;
  rawScore?: string | string[] | null;
}): Metadata {
  const picked = input.pack ? pickPreviewSubjects(input.pack.cards) : null;

  let shareTitle = DEFAULT_GUESS_TITLE;
  let shareDescription = PLAIN_GUESS_DESCRIPTION;

  if (input.pack && picked) {
    const [a, b, c] = picked.subjects;
    const [ha, hb, hc] = picked.halfSentences;
    const nMore = picked.remaining;
    const subjectList = `${a}, ${b}, ${c} and ${nMore} more`;
    const challenge = parseChallengeParams(
      input.rawName,
      input.rawScore,
      maxPackScore(input.pack),
    );

    if (challenge.score !== null && challenge.name !== null) {
      shareTitle = `${challenge.name} scored ${challenge.score}. Can you beat it?`;
      shareDescription = `Today: ${subjectList}. Guess the Chance on Bain Luck. No betting.`;
    } else if (challenge.score !== null) {
      shareTitle = `Can you beat ${challenge.score} today?`;
      shareDescription = `Today: ${subjectList}. Guess the Chance on Bain Luck. No betting.`;
    } else {
      shareTitle = `${ha} ${hb} ${hc} Guess the chance.`;
      shareDescription = PLAIN_GUESS_DESCRIPTION;
    }
  }

  return {
    title: shareTitle,
    description: shareDescription,
    alternates: { canonical: "/guess" },
    robots: { index: false, follow: false },
    openGraph: {
      title: shareTitle,
      description: shareDescription,
      url: "/guess",
      images: [
        {
          url: GUESS_SHARE_IMAGE,
          width: 1200,
          height: 630,
          alt: GUESS_SHARE_ALT,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      title: shareTitle,
      description: shareDescription,
      images: [GUESS_SHARE_IMAGE],
    },
  };
}
