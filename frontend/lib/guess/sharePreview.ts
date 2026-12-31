import type { Metadata } from "next";

import { API_URL } from "../api";
import { APP_STORE_CAMPAIGNS, smartAppBannerContent } from "../brandCopy";
import { getSiteUrl } from "../siteUrl";
import { askedOpenerFrom, isPlayableOpener } from "./adOpener";
import { cleanDailyNickname, isValidGroupCode } from "./api";
import { fullPoints } from "./engine";
import { friendQuestionFrom, questionInWords, readAsk, readCardNumber } from "./oneQuestion";
import { friendScoreFrom, readFive } from "./scoreBack";
import type { GamePack, PackCard, VersusCard } from "./types";

const ISO_DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const UTM_TAG_RE = /^[A-Za-z0-9_-]{1,40}$/;
const ITEM_ID_RE = /^[A-Za-z0-9_.:-]{1,64}$/;
const OUTGOING_SHARE_CONTENT_TYPES = new Set([
  "event",
  "futures",
  "grid",
  "collection",
  "game",
  "scorecard",
  "my_odds",
  "challenge",
]);

export const DEFAULT_GUESS_TITLE = "Oddly Fun";
export const PLAIN_GUESS_DESCRIPTION =
  "Fifteen cards a day. Guess what the world thinks will happen and see how close you get. No betting.";
export const ONE_QUESTION_DESCRIPTION = "Tap your answer. It's a free daily guessing game.";
export const GUESS_SHARE_IMAGE = "/guess/opengraph-image";
export const GUESS_SHARE_ALT = "Oddly Fun: 15 cards on Bain Luck. No betting.";

export const PACK_METADATA_REVALIDATE_SECONDS = 600;
export const PACK_METADATA_TIMEOUT_MS = 2000;

const PERCENT_DIGIT_RE = /\d+\s*%/;
const VENUE_NAME_RE = /\b(kalshi|polymarket|draftkings|fanduel|betmgm|caesars|bovada|sportsbook)\b/i;
const SPORTS_TOPIC_RE = /^(?:sports?|nfl|nba|mlb|nhl|wnba|ncaa[bfw]?|golf|pga|lpga|tennis|mma|ufc|boxing|f1|soccer|football|basketball|baseball|hockey|cricket)$/i;
const ALL_PREPOSITIONS = new Set([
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
  "of",
  "above",
  "below",
  "into",
  "onto",
  "about",
  "against",
  "between",
  "through",
  "during",
  "without",
  "within",
  "along",
  "across",
  "behind",
  "beyond",
  "near",
  "off",
  "out",
  "up",
  "down",
]);
const KEEP_TRAILING_PREPOSITIONS = new Set([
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
const BANNED_NAME_WORDS = new Set([
  "a",
  "an",
  "the",
  "no",
  "best",
  "top",
  "under",
  "zero",
  "one",
  "two",
  "three",
  "four",
  "five",
  "six",
  "seven",
  "eight",
  "nine",
  "ten",
  "eleven",
  "twelve",
  "thirteen",
  "fourteen",
  "fifteen",
  "sixteen",
  "seventeen",
  "eighteen",
  "nineteen",
  "twenty",
  "thirty",
  "forty",
  "fifty",
  "sixty",
  "seventy",
  "eighty",
  "ninety",
  "hundred",
  "thousand",
  "million",
  "billion",
]);
const NON_VERB_MODIFIERS = new Set(["top", "best", "next", "new", "no"]);

export interface PreviewSubjectPick {
  subjects: [string, string, string];
  halfSentences: [string, string, string] | null;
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

function isHalfSentenceNameWord(word: string): boolean {
  if (!word || word.includes(":") || /\d/.test(word)) return false;
  if (/['\u2019]s$/i.test(word)) return false;
  if (!/^[A-Z]/.test(word)) return false;
  const bare = bareWord(word);
  return Boolean(bare) && !BANNED_NAME_WORDS.has(bare);
}

function isHalfSentenceVerbWord(word: string): boolean {
  if (!/^[a-z]+$/.test(word)) return false;
  return !ALL_PREPOSITIONS.has(word) && !ARTICLES.has(word) && !NON_VERB_MODIFIERS.has(word);
}

/**
 * Cut a card's `short` name into a half-sentence teaser (final #14649 weekend rule):
 * 1. Name (1 or 2 words): each word starts with a capital letter (`A-Z`), has no
 *    colon, no digits, is not possessive (`'s` / `’s`), and is not an article,
 *    `"no"`, `"best"`, `"top"`, `"under"`, or a number word.
 * 2. Verb (next word): all lowercase ASCII letters, not a preposition, article,
 *    or non-verb modifier (`top`, `best`, `next`, `new`, `no`).
 * 3. Optional trailing preposition (`for`, `to`, `in`, `on`, `at`, `by`, `with`,
 *    `from`, `as`, `over`, `under`, `before`, `after`) right after the verb.
 * 4. Must leave a strictly shorter prefix than `short`; returns `prefix + "…"`.
 */
export function cutToHalfSentence(short: string): string | null {
  const words = String(short ?? "").replace(/\s+/g, " ").trim().split(" ").filter(Boolean);
  if (words.length < 3) return null;

  let nameLen: 1 | 2 | null = null;
  if (isHalfSentenceNameWord(words[0]) && isHalfSentenceVerbWord(words[1])) {
    nameLen = 1;
  } else if (
    words.length >= 4 &&
    (isHalfSentenceNameWord(words[0]) || words[0] === "The") &&
    isHalfSentenceNameWord(words[1]) &&
    isHalfSentenceVerbWord(words[2])
  ) {
    nameLen = 2;
  }
  if (nameLen === null) return null;

  let count = nameLen + 1;
  if (count < words.length && KEEP_TRAILING_PREPOSITIONS.has(bareWord(words[count]))) {
    count += 1;
  }
  if (count >= words.length) return null;

  const prefix = words.slice(0, count).join(" ").replace(/[,:;.!?-]+$/, "").trim();
  if (!prefix) return null;
  return `${prefix}\u2026`;
}

/**
 * Walk `cards` in order and pick one subject per distinct topic (up to 3),
 * allowing at most one sports topic when the pack has any non-sports topic.
 * For `halfSentences`, collect only cards that produce a valid half-sentence cut
 * (one per distinct topic, or first 3 in card order if the pack has only one topic,
 * with at most one sports card). Returns `halfSentences: null` if fewer than 3
 * valid half-sentences exist — never emits an uncut subject or bad cut.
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
  const allEligibleCards: { topicKey: string; short: string; half: string | null }[] = [];
  let pickedSportsSubject = false;

  for (const card of cards) {
    if (!card) continue;
    const topicRaw = String(card.topic ?? "").trim();
    const topicKey = topicRaw.toLowerCase();
    const short = String(card.short ?? "").replace(/\s+/g, " ").trim();
    if (!topicKey || !short) continue;
    if (hasDisallowedShareText(short)) continue;

    const entry = { topicKey, short, half: cutToHalfSentence(short) };
    allEligibleCards.push(entry);

    if (!candidatesByTopic.has(topicKey)) {
      const cardIsSports = isSportsTopic(topicKey);
      if (hasNonSports && cardIsSports && pickedSportsSubject) continue;
      if (cardIsSports) pickedSportsSubject = true;
      topicOrder.push(topicKey);
      candidatesByTopic.set(topicKey, []);
    }

    candidatesByTopic.get(topicKey)!.push({
      short: entry.short,
      half: entry.half,
    });
  }

  const distinctTopics = new Set(allEligibleCards.map((entry) => entry.topicKey));
  const subjects: string[] = [];
  const pickedHalves: string[] = [];
  const pickedHalfIndexes = new Set<number>();

  const indexedEligible = allEligibleCards.map((entry, idx) => ({ ...entry, idx }));
  if (distinctTopics.size === 1) {
    let pickedSportsSubjectInSingle = false;
    for (const entry of indexedEligible) {
      const cardIsSports = isSportsTopic(entry.topicKey);
      if (subjects.length < 3 && !(hasNonSports && cardIsSports && pickedSportsSubjectInSingle)) {
        if (cardIsSports) pickedSportsSubjectInSingle = true;
        subjects.push(entry.short);
      }
    }
  } else {
    for (const topicKey of topicOrder) {
      if (subjects.length >= 3) break;
      const list = candidatesByTopic.get(topicKey) ?? [];
      if (!list.length) continue;
      const bestCuttable = list.find((entry) => entry.half !== null);
      subjects.push((bestCuttable ?? list[0]).short);
    }
  }

  if (subjects.length < 3) return null;

  // Pass 1: one kept half-sentence per topic in first-appearance topic order (at most 1 sports when non-sports exist).
  let pickedSportsHalf = false;
  if (distinctTopics.size > 1) {
    for (const topicKey of topicOrder) {
      if (hasNonSports && isSportsTopic(topicKey) && pickedSportsHalf) continue;
      const firstHalf = indexedEligible.find(
        (entry) => entry.topicKey === topicKey && entry.half !== null,
      );
      if (!firstHalf?.half) continue;
      if (isSportsTopic(topicKey)) pickedSportsHalf = true;
      pickedHalves.push(firstHalf.half);
      pickedHalfIndexes.add(firstHalf.idx);
      if (pickedHalves.length >= 3) break;
    }
  } else {
    for (const entry of indexedEligible) {
      if (!entry.half) continue;
      const cardIsSports = isSportsTopic(entry.topicKey);
      if (hasNonSports && cardIsSports && pickedSportsHalf) continue;
      if (cardIsSports) pickedSportsHalf = true;
      pickedHalves.push(entry.half);
      pickedHalfIndexes.add(entry.idx);
      if (pickedHalves.length >= 3) break;
    }
  }

  // Pass 2a: if any topic had no kept line, fill remaining slots with non-sports kept lines first.
  if (pickedHalves.length < 3) {
    for (const entry of indexedEligible) {
      if (!entry.half || pickedHalfIndexes.has(entry.idx)) continue;
      if (isSportsTopic(entry.topicKey)) continue;
      pickedHalves.push(entry.half);
      pickedHalfIndexes.add(entry.idx);
      if (pickedHalves.length >= 3) break;
    }
  }

  // Pass 2b: only if non-sports kept lines are exhausted, fill remaining slots with sports kept lines.
  if (pickedHalves.length < 3) {
    for (const entry of indexedEligible) {
      if (!entry.half || pickedHalfIndexes.has(entry.idx)) continue;
      pickedHalves.push(entry.half);
      pickedHalfIndexes.add(entry.idx);
      if (pickedHalves.length >= 3) break;
    }
  }

  return {
    subjects: [subjects[0], subjects[1], subjects[2]],
    halfSentences:
      pickedHalves.length === 3
        ? [pickedHalves[0], pickedHalves[1], pickedHalves[2]]
        : null,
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

type RawParam = string | string[] | null | undefined;

/** The name of an ad's question in a link that sends it to a friend. Null for every other link. */
export function openerNameFromLink(raw: Partial<Record<"c" | "opener" | "ask" | "day" | "group", RawParam>>): string | null {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(raw)) {
    const first = firstParam(value);
    if (first !== null) params.set(key, first);
  }
  return askedOpenerFrom(params)?.name ?? null;
}

/** The ad's question itself, for the preview of that link. */
export async function fetchOpenerForMetadata(name: string): Promise<VersusCard | null> {
  try {
    const res = await fetch(`${API_URL}/api/guess/openers/${name}`, {
      next: { revalidate: PACK_METADATA_REVALIDATE_SECONDS },
      signal: AbortSignal.timeout(PACK_METADATA_TIMEOUT_MS),
    });
    if (!res.ok) return null;
    const { card } = (await res.json()) as { card?: unknown };
    return isPlayableOpener(card) ? card : null;
  } catch {
    return null;
  }
}

export function buildGuessShareImageUrl(input: {
  challenge: ChallengeMetaParams;
  rawDay?: string | string[] | null;
  /** The place of the card, from 0, when the link sends one question: the picture is that question. */
  oneQuestion?: number | null;
  /** The name of the ad's question, when the link sends that. */
  opener?: string | null;
}): string {
  if (input.opener) return `/guess/share-image?${new URLSearchParams({ q: "1", opener: input.opener })}`;
  const cleanDay = firstParam(input.rawDay)?.trim() ?? "";
  if (typeof input.oneQuestion === "number") {
    const q = new URLSearchParams({ q: "1", day: cleanDay });
    if (input.oneQuestion > 0) q.set("card", String(input.oneQuestion + 1));
    return `/guess/share-image?${q}`;
  }
  if (input.challenge.score === null && !cleanDay) {
    return GUESS_SHARE_IMAGE;
  }
  const params = new URLSearchParams();
  if (input.challenge.score !== null) {
    params.set("s", String(input.challenge.score));
    if (input.challenge.name !== null) {
      params.set("n", input.challenge.name);
    }
  }
  if (cleanDay) {
    params.set("day", cleanDay);
  }
  return `/guess/share-image?${params.toString()}`;
}

function cleanTagParam(raw: string | string[] | null | undefined, pattern: RegExp): string | null {
  const val = firstParam(raw);
  return val && pattern.test(val) ? val : null;
}

export function buildGuessSharePageUrl(input: {
  rawGroup?: string | string[] | null;
  rawDay?: string | string[] | null;
  challenge?: ChallengeMetaParams;
  rawName?: string | string[] | null;
  rawScore?: string | string[] | null;
  maxScore?: number;
  rawUtmSource?: string | string[] | null;
  rawUtmMedium?: string | string[] | null;
  rawUtmCampaign?: string | string[] | null;
  rawContentType?: string | string[] | null;
  rawItemId?: string | string[] | null;
  rawC?: string | string[] | null;
  rawUtmContent?: string | string[] | null;
  rawAsk?: string | string[] | null;
  rawCard?: string | string[] | null;
  rawOpener?: string | string[] | null;
  rawFive?: string | string[] | null;
}): string {
  const cleanGroup = firstParam(input.rawGroup)?.trim() ?? "";
  const validGroup = isValidGroupCode(cleanGroup) ? cleanGroup : null;
  const cleanDay = firstParam(input.rawDay)?.trim() ?? "";
  const validDay = ISO_DAY_RE.test(cleanDay) ? cleanDay : null;
  const challenge =
    input.challenge ??
    parseChallengeParams(
      input.rawName,
      input.rawScore,
      typeof input.maxScore === "number" ? input.maxScore : -1,
    );
  const utmSource = cleanTagParam(input.rawUtmSource, UTM_TAG_RE);
  const utmMedium = cleanTagParam(input.rawUtmMedium, UTM_TAG_RE);
  const utmCampaign = cleanTagParam(input.rawUtmCampaign, UTM_TAG_RE);
  const rawContentType = firstParam(input.rawContentType);
  const contentType =
    rawContentType && OUTGOING_SHARE_CONTENT_TYPES.has(rawContentType) ? rawContentType : null;
  const itemId = cleanTagParam(input.rawItemId, ITEM_ID_RE);
  const campaignParam = cleanTagParam(input.rawC, UTM_TAG_RE);

  const utmContent = cleanTagParam(input.rawUtmContent, UTM_TAG_RE);
  const ask = readAsk(firstParam(input.rawAsk));
  const cardNumber = readCardNumber(firstParam(input.rawCard));

  const params = new URLSearchParams();
  if (campaignParam) params.set("c", campaignParam);
  if (validGroup) params.set("group", validGroup);
  if (validDay) params.set("day", validDay);
  if (challenge.name !== null) params.set("n", challenge.name);
  if (challenge.score !== null) params.set("s", String(challenge.score));
  if (validDay && ask !== null) params.set("ask", String(ask));
  if (validDay && ask !== null && cardNumber !== null && cardNumber > 1) params.set("card", String(cardNumber));
  const five = readFive(firstParam(input.rawFive));
  if (validDay && five !== null) params.set("five", String(five));
  const opener = openerNameFromLink({
    c: input.rawC,
    opener: input.rawOpener,
    ask: input.rawAsk,
    day: input.rawDay,
    group: input.rawGroup,
  });
  if (opener) {
    params.set("opener", opener);
    params.set("ask", String(ask));
  }
  if (utmSource) params.set("utm_source", utmSource);
  if (utmMedium) params.set("utm_medium", utmMedium);
  if (utmCampaign) params.set("utm_campaign", utmCampaign);
  if (utmContent) params.set("utm_content", utmContent);
  if (contentType) params.set("content_type", contentType);
  if (itemId) params.set("item_id", itemId);
  const qs = params.toString();
  return qs ? `/guess?${qs}` : "/guess";
}

export function buildGuessShareMetadata(input: {
  pack: GamePack | null;
  rawName?: string | string[] | null;
  rawScore?: string | string[] | null;
  rawDay?: string | string[] | null;
  rawGroup?: string | string[] | null;
  rawUtmSource?: string | string[] | null;
  rawUtmMedium?: string | string[] | null;
  rawUtmCampaign?: string | string[] | null;
  rawContentType?: string | string[] | null;
  rawItemId?: string | string[] | null;
  rawC?: string | string[] | null;
  rawUtmContent?: string | string[] | null;
  rawAsk?: string | string[] | null;
  rawCard?: string | string[] | null;
  rawOpener?: string | string[] | null;
  rawFive?: string | string[] | null;
  /** The ad's question that `rawOpener` names, when this link sends it to a friend. */
  openerCard?: VersusCard | null;
}): Metadata {
  const picked = input.pack ? pickPreviewSubjects(input.pack.cards) : null;
  const validatedChallenge = parseChallengeParams(
    input.rawName,
    input.rawScore,
    input.pack ? maxPackScore(input.pack) : -1,
  );

  let shareTitle = DEFAULT_GUESS_TITLE;
  let shareDescription = PLAIN_GUESS_DESCRIPTION;
  let challenge: ChallengeMetaParams = { name: null, score: null };

  if (input.pack && picked) {
    const [a, b, c] = picked.subjects;
    const nMore = picked.remaining;
    const subjectList = `${a}, ${b}, ${c} and ${nMore} more`;
    challenge = validatedChallenge;

    if (challenge.score !== null && challenge.name !== null) {
      shareTitle = `${challenge.name} scored ${challenge.score}. Can you beat it?`;
      shareDescription = `Today: ${subjectList}. Oddly Fun on Bain Luck. No betting.`;
    } else if (challenge.score !== null) {
      shareTitle = `Can you beat ${challenge.score} today?`;
      shareDescription = `Today: ${subjectList}. Oddly Fun on Bain Luck. No betting.`;
    } else if (picked.halfSentences !== null) {
      const [ha, hb, hc] = picked.halfSentences;
      shareTitle = `${ha} ${hb} ${hc} Guess the chance.`;
      shareDescription = PLAIN_GUESS_DESCRIPTION;
    }
  }

  // One question from a friend: the preview asks it and leaves the answer, and the sender's pick, out.
  const asked =
    input.pack === null || firstParam(input.rawGroup)
      ? null
      : friendQuestionFrom(
          new URLSearchParams({
            day: firstParam(input.rawDay) ?? "",
            ask: firstParam(input.rawAsk) ?? "",
            card: firstParam(input.rawCard) ?? "",
          }),
          input.pack,
        );
  let friendScore: number | null = null;
  if (input.pack && asked) {
    shareTitle = questionInWords(input.pack.cards[asked.index]);
    shareDescription = ONE_QUESTION_DESCRIPTION;
  } else if (input.openerCard) {
    shareTitle = questionInWords(input.openerCard);
    shareDescription = ONE_QUESTION_DESCRIPTION;
  } else if (input.pack && !firstParam(input.rawGroup)) {
    const rawAsk = firstParam(input.rawAsk);
    friendScore = friendScoreFrom(
      new URLSearchParams({
        c: firstParam(input.rawC) ?? "",
        day: firstParam(input.rawDay) ?? "",
        five: firstParam(input.rawFive) ?? "",
        ...(typeof rawAsk === "string" ? { ask: rawAsk } : {}),
      }),
      input.pack,
    );
    if (friendScore !== null) shareTitle = `Your friend got ${friendScore} of ${input.pack.perRound}. What did you get?`;
  }

  const pageUrl = buildGuessSharePageUrl({
    rawGroup: input.rawGroup,
    rawDay: input.rawDay,
    challenge: validatedChallenge,
    rawUtmSource: input.rawUtmSource,
    rawUtmMedium: input.rawUtmMedium,
    rawUtmCampaign: input.rawUtmCampaign,
    rawContentType: input.rawContentType,
    rawItemId: input.rawItemId,
    rawC: input.rawC,
    rawUtmContent: input.rawUtmContent,
    rawAsk: input.rawAsk,
    rawCard: input.rawCard,
    rawOpener: input.rawOpener,
    rawFive: input.rawFive,
  });
  const imageUrl = buildGuessShareImageUrl({
    challenge,
    rawDay: input.rawDay,
    oneQuestion: asked?.index ?? null,
    opener: input.openerCard ? firstParam(input.rawOpener) : null,
  });
  // #16275: Safari's banner opens the app on this same game and group. Only a
  // group and day that pass their checks go in, never `n`: it is a name someone typed.
  // What a friend sent goes in too, once it has passed its own checks: the card and their pick, or
  // their five-card score.
  const fromFriend = asked !== null || Boolean(input.openerCard) || friendScore !== null;
  const appPath = buildGuessSharePageUrl({
    rawGroup: input.rawGroup,
    rawDay: input.rawDay,
    ...(fromFriend
      ? {
          rawC: input.rawC,
          rawAsk: input.rawAsk,
          rawCard: input.rawCard,
          rawOpener: input.rawOpener,
          rawFive: friendScore !== null ? input.rawFive : null,
        }
      : {}),
  });

  return {
    description: shareDescription,
    alternates: { canonical: pageUrl },
    other: { "apple-itunes-app": smartAppBannerContent(APP_STORE_CAMPAIGNS.banner, `${getSiteUrl()}${appPath}`) },
    robots: { index: false, follow: false },
    openGraph: {
      title: shareTitle,
      description: shareDescription,
      url: pageUrl,
      images: [
        {
          url: imageUrl,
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
      images: [imageUrl],
    },
  };
}
