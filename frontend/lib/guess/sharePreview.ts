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

export const MAX_PREVIEW_SUBJECT_LENGTH = 24;
export const PACK_METADATA_REVALIDATE_SECONDS = 600;
export const PACK_METADATA_TIMEOUT_MS = 2000;

const PERCENT_DIGIT_RE = /\d+\s*%/;
const VENUE_NAME_RE = /\b(kalshi|polymarket|draftkings|fanduel|betmgm|caesars|bovada|sportsbook)\b/i;
const SPORTS_TOPIC_RE = /^(?:sports?|nfl|nba|mlb|nhl|wnba|ncaa[bfw]?|golf|pga|lpga|tennis|mma|ufc|boxing|f1|soccer|football|basketball|baseball|hockey|cricket)$/i;

export interface PreviewSubjectPick {
  subjects: [string, string, string];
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

export function isSportsTopic(topic: string): boolean {
  return SPORTS_TOPIC_RE.test(topic.trim());
}

/**
 * Walk `cards` in order and pick the first usable `short` (<= 24 chars) from
 * three distinct topics, allowing at most one sports subject when the pack has
 * any non-sports topic.
 */
export function pickPreviewSubjects(cards: readonly PackCard[]): PreviewSubjectPick | null {
  if (!Array.isArray(cards) || cards.length < 3) return null;

  const hasNonSports = cards.some((card) => {
    const topic = String(card?.topic ?? "").trim();
    return Boolean(topic) && !isSportsTopic(topic);
  });

  const seenTopics = new Set<string>();
  const picked: string[] = [];
  let pickedSports = false;

  for (const card of cards) {
    if (!card) continue;
    const topicRaw = String(card.topic ?? "").trim();
    const topicKey = topicRaw.toLowerCase();
    const short = String(card.short ?? "").replace(/\s+/g, " ").trim();
    if (!topicKey || !short) continue;
    if (short.length > MAX_PREVIEW_SUBJECT_LENGTH) continue;
    if (hasDisallowedShareText(short)) continue;
    if (seenTopics.has(topicKey)) continue;

    const cardIsSports = isSportsTopic(topicKey);
    if (hasNonSports && cardIsSports && pickedSports) continue;

    seenTopics.add(topicKey);
    if (cardIsSports) pickedSports = true;
    picked.push(short);

    if (picked.length === 3) break;
  }

  if (picked.length < 3) return null;
  return {
    subjects: [picked[0], picked[1], picked[2]],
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
      shareTitle = `Guess the chance: ${subjectList}`;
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
