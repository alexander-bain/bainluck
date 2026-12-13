import {
  loadCardDownReason,
  loadCardVote,
  saveCardDownReason,
  saveCardVote,
  submitCardRating,
  type CardDownReason,
  type CardRatingTarget,
  type CardRatingVote,
} from "./api";

export const MAX_RATING_RETRY_ATTEMPTS = 3;

export const CARD_RATING_QUEUE_CHANGED = "guess-rating-queue-changed";

export function pendingCardRatingCount(day: string): number {
  return readQueue(day).length;
}

const RETRY_QUEUE_STORAGE_KEY = "bainluck_guess_rating_retry_v1";
const DROPPED_COUNT_STORAGE_KEY = "bainluck_guess_rating_dropped_v1";
const DROPPED_REPORTED_STORAGE_KEY = "bainluck_guess_rating_dropped_reported_v1";

export interface FailedCardRatingItem {
  day: string;
  cardId: string;
  target: CardRatingTarget;
  vote: CardRatingVote;
  reason?: CardDownReason;
  attempts: number;
}

interface DroppedCountRecord {
  day: string;
  count: number;
}

function readQueue(day: string): FailedCardRatingItem[] {
  try {
    if (typeof window === "undefined" || !window.localStorage) return [];
    const raw = window.localStorage.getItem(RETRY_QUEUE_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const kept: FailedCardRatingItem[] = [];
    for (const item of parsed) {
      if (
        item &&
        typeof item === "object" &&
        typeof item.day === "string" &&
        item.day === day &&
        typeof item.cardId === "string" &&
        (item.target === "card" || item.target === "roast") &&
        typeof item.vote === "string" &&
        typeof item.attempts === "number" &&
        Number.isFinite(item.attempts) &&
        item.attempts >= 0
      ) {
        kept.push({
          day: item.day,
          cardId: item.cardId,
          target: item.target,
          vote: item.vote as CardRatingVote,
          ...(typeof item.reason === "string" ? { reason: item.reason as CardDownReason } : {}),
          attempts: item.attempts,
        });
      }
    }
    if (kept.length !== parsed.length) {
      writeQueue(kept);
    }
    return kept;
  } catch {
    return [];
  }
}

function writeQueue(items: FailedCardRatingItem[]): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    if (items.length === 0) {
      window.localStorage.removeItem(RETRY_QUEUE_STORAGE_KEY);
    } else {
      window.localStorage.setItem(RETRY_QUEUE_STORAGE_KEY, JSON.stringify(items));
    }
    window.dispatchEvent(new Event(CARD_RATING_QUEUE_CHANGED));
  } catch {
    // Ignore private-browsing storage errors cleanly.
  }
}

function readDroppedCount(day: string): number {
  try {
    if (typeof window === "undefined" || !window.localStorage) return 0;
    const raw = window.localStorage.getItem(DROPPED_COUNT_STORAGE_KEY);
    if (!raw) return 0;
    const parsed = JSON.parse(raw) as Partial<DroppedCountRecord>;
    if (parsed.day !== day || typeof parsed.count !== "number" || !Number.isFinite(parsed.count)) {
      return 0;
    }
    return Math.max(0, Math.trunc(parsed.count));
  } catch {
    return 0;
  }
}

function incrementDroppedCount(day: string, delta: number): number {
  const next = readDroppedCount(day) + delta;
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(DROPPED_COUNT_STORAGE_KEY, JSON.stringify({ day, count: next }));
      window.dispatchEvent(new Event(CARD_RATING_QUEUE_CHANGED));
    }
  } catch {
    // Ignore private-browsing storage errors cleanly.
  }
  return next;
}

function hasReportedDropToday(day: string): boolean {
  try {
    if (typeof window === "undefined" || !window.localStorage) return false;
    return window.localStorage.getItem(DROPPED_REPORTED_STORAGE_KEY) === day;
  } catch {
    return false;
  }
}

function markDropReportedToday(day: string): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(DROPPED_REPORTED_STORAGE_KEY, day);
    }
  } catch {
    // Ignore private-browsing storage errors cleanly.
  }
}

function reportDroppedRatingsOncePerDay(message: string, totalDropped: number, day: string): void {
  if (hasReportedDropToday(day)) return;
  markDropReportedToday(day);
  if (!process.env.NEXT_PUBLIC_SENTRY_DSN) return;
  void import("@sentry/nextjs")
    .then((Sentry) => {
      Sentry.captureMessage(message, {
        level: "warning",
        tags: { feature: "guess_card_rating", day },
        extra: { dropped: totalDropped, day },
      });
    })
    .catch(() => {});
}

export function getUnsavedCardRatingDropCount(day: string): number {
  return readDroppedCount(day);
}

export function clearFailedCardRating(day: string, cardId: string, target: CardRatingTarget): void {
  const items = readQueue(day).filter((item) => {
    if (item.cardId !== cardId || item.target !== target) return true;
    // A plain down-vote receipt cannot acknowledge a reason that arrived later.
    return Boolean(item.reason && loadCardDownReason(day, cardId) !== item.reason);
  });
  writeQueue(items);
}

export function enqueueFailedCardRating(rating: {
  day: string;
  cardId: string;
  target: CardRatingTarget;
  vote: CardRatingVote;
  reason?: CardDownReason;
}): void {
  const queue = readQueue(rating.day);
  if (
    !rating.reason &&
    queue.some((item) => item.cardId === rating.cardId && item.target === rating.target && item.reason)
  ) {
    return;
  }
  const existing = queue.filter(
    (item) => !(item.cardId === rating.cardId && item.target === rating.target),
  );
  existing.push({
    day: rating.day,
    cardId: rating.cardId,
    target: rating.target,
    vote: rating.vote,
    ...(rating.reason ? { reason: rating.reason } : {}),
    attempts: 0,
  });
  writeQueue(existing);
}

function isAlreadySavedLocally(item: FailedCardRatingItem): boolean {
  if (item.reason) {
    return loadCardDownReason(item.day, item.cardId) === item.reason;
  }
  if (item.target === "card" && item.vote === "down" && loadCardDownReason(item.day, item.cardId) !== null) {
    return true;
  }
  return loadCardVote(item.day, item.cardId, item.target) === item.vote;
}

let inFlightFlush: Promise<void> | null = null;

export function flushPendingCardRatings(day: string): Promise<void> {
  if (inFlightFlush) return inFlightFlush;
  const run = (async () => {
    const queue = readQueue(day);
    if (queue.length === 0) return;
    const remaining: FailedCardRatingItem[] = [];
    let droppedThisPass = 0;

    for (const item of queue) {
      if (isAlreadySavedLocally(item)) {
        continue;
      }
      try {
        await submitCardRating({
          day: item.day,
          cardId: item.cardId,
          target: item.target,
          vote: item.vote,
          ...(item.reason ? { reason: item.reason } : {}),
        });
        saveCardVote(item.day, item.cardId, item.target, item.vote);
        if (item.reason && item.target === "card" && item.vote === "down") {
          saveCardDownReason(item.day, item.cardId, item.reason);
        }
      } catch {
        const nextAttempts = item.attempts + 1;
        if (nextAttempts >= MAX_RATING_RETRY_ATTEMPTS) {
          droppedThisPass += 1;
        } else {
          remaining.push({ ...item, attempts: nextAttempts });
        }
      }
    }

    // A different card (or a down-reason for this one) may have arrived during the POST.
    // Reconcile only the exact items this flush attempted.
    const current = readQueue(day);
    const next = current.flatMap((item) => {
      const matches = (other: FailedCardRatingItem) =>
        other.cardId === item.cardId &&
        other.target === item.target &&
        other.vote === item.vote &&
        other.reason === item.reason;
      if (!queue.some(matches)) return [item];
      return remaining.filter(matches);
    });
    writeQueue(next);
    if (droppedThisPass > 0) {
      const totalDropped = incrementDroppedCount(day, droppedThisPass);
      const message = `[guess] card rating never saved (dropped=${totalDropped}, day=${day})`;
      console.warn(message);
      reportDroppedRatingsOncePerDay(message, totalDropped, day);
    }
  })();

  inFlightFlush = run.finally(() => {
    inFlightFlush = null;
  });
  return inFlightFlush;
}
