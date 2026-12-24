/**
 * UX-P238 — the hero number answers the question the card asks.
 *
 * A futures card headlines ONE number (Alex's standing ruling: "the blend is the
 * product — one number per question"). Every surface picked that number as
 * `top_outcomes[0]`, the probability leader. For a binary market that is a
 * silent inversion whenever the answer is "probably not": the card asks
 * *"Will Neuralink's valuation hit $47.5B?"* and prints the leader — which is
 * the **No** side — as a bare 4xl `73%`. The truth is 27.5%.
 *
 * 🔴 MEASURED on the live feed 2026-08-31 (`GET /api/feed?limit=100`, 96 items,
 * 62 futures cards). Every two-outcome futures card in the whole servable feed
 * is one of 7, and **2 of those 7 print the negation of their own question**:
 *
 *   59934328  Will "Onslaught" score at least 80 on the Tomatometer?
 *             hero 88%  ← 'No: "Onslaught" score at least 80 on ...'   truth 12%
 *   57792416  Will Neuralink's valuation hit (HIGH) $47.5B by August 31?
 *             hero 73%  ← "Not Neuralink's valuation"                  truth 27.5%
 *
 * Both were rendered through the real `DiscoverCard` entry point to confirm the
 * reader sees a bare number under the question with no outcome label attached —
 * measuring the RENDER, not the payload.
 *
 * 🔴 THE NEAR MISS THIS FILE EXISTS TO RECORD. `FeedCard.tsx` already carries a
 * measured note naming `Will Neuralink's valuation hit (HIGH) $47.5B` — #2088
 * audited that exact card because its two printed percents summed to 101, fixed
 * the rounding, and never noticed that the headline was the wrong side. A card
 * whose numbers add up is not a card that is telling the truth.
 *
 * WHY A SHARED MODULE. Three components pick this headline off the same payload
 * — `FuturesCard` (Discover), `FuturesCompactRow` (group + theme-bundle rows)
 * and `FeedCard` (`/categories/*`, `/sports`, `/my-stuff`) — and UX-P162 already
 * paid the price of letting two of them hand-copy one decision. The choice of
 * WHICH outcome is the headline belongs beside `renderedLeaderPercent`'s choice
 * of what percent to print for it.
 *
 * WHAT THIS DELIBERATELY DOES NOT DO. It does not touch `renderedLeaderPercent`
 * or `renderedCardPercents`. Those are the cross-runtime rounding contract
 * (`contracts/rendered_percent.json`); the affirmative side is looked up there
 * BY IDENTITY, which that function already supports on purpose — "the hero is
 * then found BY IDENTITY, not by position ... 1 of the 103 multi-outcome cards
 * already ships `top_outcomes[0]` that is NOT the maximum, which is what makes
 * decision 3 load-bearing". This change is the first caller to use it.
 */

/** The shape any surface's outcome row has that this decision needs. */
export interface HeroCandidate {
  name?: string | null;
  probability?: number | null;
}

/**
 * A negation MARKER, not the word "no". The trailing `\s+` is load-bearing: it
 * is what stops "Norway" and "No. 1 seed" from parsing as negations of
 * something. The optional separator carries Polymarket's `No: <restatement>`.
 */
const NEGATION_PREFIX = /^\s*(?:no|not)\s*[:\-–—]?\s+/i;

/**
 * Below this many characters a restatement is too short to be evidence. "No A"
 * beside "A B C" would otherwise satisfy the prefix test on one letter.
 */
const MIN_RESTATEMENT_CHARS = 4;

/**
 * Feed outcome names arrive truncated at differing lengths on the two sides of
 * one pair — `'No: "Onslaught" score at least 80 on ...'` against
 * `'"Onslaught" score at least 80 on the ...'` — so the ellipsis comes off
 * before the two are compared and the comparison is prefix-tolerant in BOTH
 * directions.
 */
function normalize(name: string | null | undefined): string {
  return (name ?? "").replace(/\s*(?:\.{3}|…)\s*$/, "").trim().toLowerCase();
}

/**
 * True when `negative` reads as the explicit negation of `affirmative`.
 *
 * 🔴 THE RULE IS PAIR-RELATIVE ON PURPOSE, and a bare prefix regex would be
 * wrong. The Fed's real outcome row is **"No change"** — named in
 * `leaderOrder.ts` as the 56% row a slice once dropped — and `/^no\b/` matches
 * it. Requiring the text after the marker to RESTATE the sibling is what keeps
 * "No change" (whose sibling is "25 bps cut") from being read as a negation of
 * anything. The pair test is the guard; the prefix alone is not.
 */
export function negates(negative: HeroCandidate, affirmative: HeroCandidate): boolean {
  const neg = normalize(negative.name);
  const aff = normalize(affirmative.name);
  if (!neg || !aff) return false;

  // The canonical binary. "No" alone restates nothing, so it is matched as a
  // pair rather than through the restatement test below.
  if (neg === "no" && aff === "yes") return true;

  const marker = NEGATION_PREFIX.exec(neg);
  if (!marker) return false;
  const restatement = neg.slice(marker[0].length).trim();
  if (restatement.length < MIN_RESTATEMENT_CHARS) return false;
  return restatement.startsWith(aff) || aff.startsWith(restatement);
}

/**
 * #9401 — a title that names one of the market's own DATE legs.
 *
 * Production 2026-09-28 16:0xZ, page one, the Middle East bundle:
 *
 *     Will Iran target an Arab country by September 30, 2026?
 *     October 31 · Resolves within a week                       64%
 *
 * The venue's event is "Will Iran target an Arab country by...?" with three
 * cumulative date legs; our stored name is ONE leg's question. The served order
 * is by price, so the hero was the October 31 leg — while the words above it
 * ask about September 30, which traded at 28.5%.
 *
 * Only an explicit deadline preposition counts ("by/before/through <Month>
 * <day>"), and only an outcome whose name IS that date (a trailing year is
 * allowed on either side). Exactly one match, or nothing: two legs both
 * reading "September 30" is not a title we can resolve.
 */
const MONTHS = "jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?";
const PREPS = "on\\s+or\\s+before|prior\\s+to|before|by|through";
const TITLE_LEAD = `(${PREPS})\\s+(?:(?:the\\s+)?end\\s+of\\s+|the\\s+)?`;
const YEAR_TOKEN = "(?:19|20)\\d{2}";
const EXPLICIT_YEAR_RE = /\b(?:19|20)\d{2}\b/;
const MONTH_NUM_ABBR = ["", "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

const TITLE_DEADLINE_ISO = new RegExp(`\\b${TITLE_LEAD}(${YEAR_TOKEN})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\\d|3[01])\\b`, "i");
const TITLE_DEADLINE_DAY = new RegExp(`\\b${TITLE_LEAD}(${MONTHS})\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s*(\\d{4}))?\\b`, "i");
const TITLE_DEADLINE_DAY_FIRST = new RegExp(`\\b${TITLE_LEAD}(\\d{1,2})(?:st|nd|rd|th)?\\s+(?:of\\s+)?(${MONTHS})\\.?(?:,?\\s*(${YEAR_TOKEN}))?\\b`, "i");
const YEAR_FLEX = "(?:19|20)\\d{2}|\\d{2}";
const TITLE_DEADLINE_SLASH = new RegExp(`\\b${TITLE_LEAD}(\\d{1,2})/(\\d{1,2})(?:/(${YEAR_FLEX}))?(?!\\s*%)(?![/\\d])\\b`, "i");
const TITLE_DEADLINE_NUM_HYPHEN = new RegExp(`\\b${TITLE_LEAD}(\\d{1,2})-(\\d{1,2})-(${YEAR_FLEX})(?![-\\d])\\b`, "i");
const TITLE_DEADLINE_ISO_YM = new RegExp(`\\b${TITLE_LEAD}(${YEAR_TOKEN})-(0?[1-9]|1[0-2])(?![-/]\\d)\\b`, "i");
const TITLE_DEADLINE_MONTH = new RegExp(`\\b${TITLE_LEAD}(${MONTHS})\\.?(?:,?\\s*(${YEAR_TOKEN}))?(?!\\s+\\d{1,2}\\b)\\b`, "i");
const TITLE_DEADLINE_YEAR = new RegExp(`\\b${TITLE_LEAD}(${YEAR_TOKEN})(?![-/]\\d)\\b`, "i");

const OUTCOME_DATE_ISO = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(${YEAR_TOKEN})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\\d|3[01])(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");
const OUTCOME_DATE_DAY = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(${MONTHS})\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:\\s*,?\\s*(\\d{4}))?(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");
const OUTCOME_DATE_DAY_FIRST = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(?:the\\s+)?(\\d{1,2})(?:st|nd|rd|th)?\\s+(?:of\\s+)?(${MONTHS})\\.?(?:\\s*,?\\s*(${YEAR_TOKEN}))?(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");
const OUTCOME_DATE_SLASH = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(\\d{1,2})/(\\d{1,2})(?:/(${YEAR_FLEX}))?(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");
const OUTCOME_DATE_NUM_HYPHEN = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(\\d{1,2})-(\\d{1,2})-(${YEAR_FLEX})(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");
const OUTCOME_DATE_ISO_YM = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(${YEAR_TOKEN})-(0?[1-9]|1[0-2])(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");
const OUTCOME_DATE_MONTH = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(${MONTHS})\\.?(?:\\s*,?\\s*(${YEAR_TOKEN}))?(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");
const OUTCOME_DATE_YEAR = new RegExp(`^\\s*(?:(${PREPS})\\s+)?(${YEAR_TOKEN})(?:\\s+(or\\s+earlier|or\\s+before))?\\s*$`, "i");

const INCLUSIVE_QUALIFIERS = new Set(["by", "on or before", "through", "or earlier", "or before"]);
const STRICT_QUALIFIERS = new Set(["before", "prior to"]);

const MONTH_INDEX: Record<string, number> = {
  jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6,
  jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12,
};

export interface TitleDateThresholdPoint {
  label?: string | null;
  value?: number | null;
  source?: string | null;
}

export interface TitleDateMeta {
  duplicateDateMonthDays?: readonly string[] | null;
  thresholdPointsTruncated?: boolean | null;
  outcomeCount?: number | null;
  hasDateBucketLadder?: boolean | null;
  thresholdPoints?: readonly TitleDateThresholdPoint[] | null;
  distributionOutcomes?: ReadonlyArray<{ name?: string | null; label?: string | null }> | null;
  discoverCard?: object | null;
}

interface ParsedDeadline {
  prep?: string;
  tail?: string;
  key: string;
  month: number;
  day: number;
  year: number | null;
}

function monthAbbr(month: string): string {
  return month.slice(0, 3).toLowerCase();
}

function monthDayKey(month: string, day: string): string {
  return `${monthAbbr(month)} ${Number(day)}`;
}

function expandYear(raw: string): number {
  const n = Number(raw);
  if (raw.length === 2) return n <= 69 ? 2000 + n : 1900 + n;
  return n;
}

function parseSlashParts(rawA: string, rawB: string): { month: number; day: number } | null {
  const a = Number(rawA);
  const b = Number(rawB);
  if (a >= 1 && a <= 12 && b >= 1 && b <= 31) return { month: a, day: b };
  if (a >= 13 && a <= 31 && b >= 1 && b <= 12) return { month: b, day: a };
  return null;
}

function parseTitleDeadline(title: string | null | undefined): ParsedDeadline | null {
  const s = (title ?? "").replace(/\s*\(\s*((?:19|20)\d{2})\s*\)/g, " $1");
  let m = TITLE_DEADLINE_ISO.exec(s);
  if (m) {
    const year = Number(m[2]);
    const month = Number(m[3]);
    const day = Number(m[4]);
    return { prep: m[1], key: `${MONTH_NUM_ABBR[month]} ${day}`, month, day, year };
  }
  m = TITLE_DEADLINE_DAY.exec(s);
  if (m) {
    const day = Number(m[3]);
    if (day >= 1 && day <= 31) {
      const abbr = monthAbbr(m[2]);
      return {
        prep: m[1],
        key: monthDayKey(m[2], m[3]),
        month: MONTH_INDEX[abbr] ?? 0,
        day,
        year: m[4] ? Number(m[4]) : null,
      };
    }
  }
  m = TITLE_DEADLINE_DAY_FIRST.exec(s);
  if (m) {
    const day = Number(m[2]);
    if (day >= 1 && day <= 31) {
      const abbr = monthAbbr(m[3]);
      return {
        prep: m[1],
        key: monthDayKey(m[3], m[2]),
        month: MONTH_INDEX[abbr] ?? 0,
        day,
        year: m[4] ? Number(m[4]) : null,
      };
    }
  }
  m = TITLE_DEADLINE_SLASH.exec(s);
  if (m) {
    const slash = parseSlashParts(m[2], m[3]);
    if (slash) {
      return {
        prep: m[1],
        key: `${MONTH_NUM_ABBR[slash.month]} ${slash.day}`,
        month: slash.month,
        day: slash.day,
        year: m[4] ? expandYear(m[4]) : null,
      };
    }
  }
  m = TITLE_DEADLINE_NUM_HYPHEN.exec(s);
  if (m) {
    const slash = parseSlashParts(m[2], m[3]);
    if (slash) {
      return {
        prep: m[1],
        key: `${MONTH_NUM_ABBR[slash.month]} ${slash.day}`,
        month: slash.month,
        day: slash.day,
        year: expandYear(m[4]),
      };
    }
  }
  m = TITLE_DEADLINE_ISO_YM.exec(s);
  if (m) {
    const year = Number(m[2]);
    const month = Number(m[3]);
    return { prep: m[1], key: `month:${MONTH_NUM_ABBR[month]}`, month, day: 0, year };
  }
  m = TITLE_DEADLINE_MONTH.exec(s);
  if (m) {
    const abbr = monthAbbr(m[2]);
    return {
      prep: m[1],
      key: `month:${abbr}`,
      month: MONTH_INDEX[abbr] ?? 0,
      day: 0,
      year: m[3] ? Number(m[3]) : null,
    };
  }
  m = TITLE_DEADLINE_YEAR.exec(s);
  if (m) {
    const y = Number(m[2]);
    return { prep: m[1], key: `year:${y}`, month: 0, day: 0, year: y };
  }
  return null;
}

function parseOutcomeDate(name: string | null | undefined): ParsedDeadline | null {
  const s = name ?? "";
  let m = OUTCOME_DATE_ISO.exec(s);
  if (m) {
    const year = Number(m[2]);
    const month = Number(m[3]);
    const day = Number(m[4]);
    return { prep: m[1], tail: m[5], key: `${MONTH_NUM_ABBR[month]} ${day}`, month, day, year };
  }
  m = OUTCOME_DATE_DAY.exec(s);
  if (m) {
    const day = Number(m[3]);
    if (day >= 1 && day <= 31) {
      const abbr = monthAbbr(m[2]);
      return {
        prep: m[1],
        tail: m[5],
        key: monthDayKey(m[2], m[3]),
        month: MONTH_INDEX[abbr] ?? 0,
        day,
        year: m[4] ? Number(m[4]) : null,
      };
    }
  }
  m = OUTCOME_DATE_DAY_FIRST.exec(s);
  if (m) {
    const day = Number(m[2]);
    if (day >= 1 && day <= 31) {
      const abbr = monthAbbr(m[3]);
      return {
        prep: m[1],
        tail: m[5],
        key: monthDayKey(m[3], m[2]),
        month: MONTH_INDEX[abbr] ?? 0,
        day,
        year: m[4] ? Number(m[4]) : null,
      };
    }
  }
  m = OUTCOME_DATE_SLASH.exec(s);
  if (m) {
    const slash = parseSlashParts(m[2], m[3]);
    if (slash) {
      return {
        prep: m[1],
        tail: m[5],
        key: `${MONTH_NUM_ABBR[slash.month]} ${slash.day}`,
        month: slash.month,
        day: slash.day,
        year: m[4] ? expandYear(m[4]) : null,
      };
    }
  }
  m = OUTCOME_DATE_NUM_HYPHEN.exec(s);
  if (m) {
    const slash = parseSlashParts(m[2], m[3]);
    if (slash) {
      return {
        prep: m[1],
        tail: m[5],
        key: `${MONTH_NUM_ABBR[slash.month]} ${slash.day}`,
        month: slash.month,
        day: slash.day,
        year: expandYear(m[4]),
      };
    }
  }
  m = OUTCOME_DATE_ISO_YM.exec(s);
  if (m) {
    const year = Number(m[2]);
    const month = Number(m[3]);
    return { prep: m[1], tail: m[4], key: `month:${MONTH_NUM_ABBR[month]}`, month, day: 0, year };
  }
  m = OUTCOME_DATE_MONTH.exec(s);
  if (m) {
    const abbr = monthAbbr(m[2]);
    return {
      prep: m[1],
      tail: m[4],
      key: `month:${abbr}`,
      month: MONTH_INDEX[abbr] ?? 0,
      day: 0,
      year: m[3] ? Number(m[3]) : null,
    };
  }
  m = OUTCOME_DATE_YEAR.exec(s);
  if (m) {
    const y = Number(m[2]);
    return { prep: m[1], tail: m[3], key: `year:${y}`, month: 0, day: 0, year: y };
  }
  return null;
}

function extractValueDateTuple(value: unknown): [number, number, number] | null {
  if (typeof value !== "number" || !Number.isFinite(value) || Math.trunc(value) !== value) return null;
  if (value < 19000000 || value > 21999999) return null;
  const y = Math.floor(value / 10000);
  const m = Math.floor((value % 10000) / 100);
  const d = value % 100;
  return [y, m, d];
}

function compareDateTuples(a: [number, number, number], b: [number, number, number]): number {
  if (a[0] !== b[0]) return a[0] - b[0];
  if (a[1] !== b[1]) return a[1] - b[1];
  return a[2] - b[2];
}

function yearlessPlacedOutsideYear(
  label: string,
  parsed: ParsedDeadline,
  titleYear: number,
  thresholdPoints: readonly TitleDateThresholdPoint[] | null | undefined,
  hasAnyExplicitYearInLadder: boolean,
): boolean {
  if (!thresholdPoints || thresholdPoints.length === 0) return false;
  const norm = label.trim().toLowerCase();
  const ci = thresholdPoints.findIndex((pt) => (pt.label ?? "").trim().toLowerCase() === norm);
  if (ci < 0) return hasAnyExplicitYearInLadder;
  const ptVal = extractValueDateTuple(thresholdPoints[ci].value);
  if (hasAnyExplicitYearInLadder && ptVal && ptVal[0] !== titleYear) {
    return true;
  }
  const candTuple: [number, number, number] = [titleYear, parsed.month, parsed.day];
  for (let oi = 0; oi < thresholdPoints.length; oi += 1) {
    if (oi === ci) continue;
    const other = thresholdPoints[oi];
    const otherParsed = parseOutcomeDate(other.label);
    let otherTuple: [number, number, number] | null = null;
    if (otherParsed && otherParsed.year !== null) {
      otherTuple = [otherParsed.year, otherParsed.month, otherParsed.day];
    } else if (hasAnyExplicitYearInLadder) {
      otherTuple = extractValueDateTuple(other.value);
    }
    if (!otherTuple) continue;
    if (oi < ci && compareDateTuples(otherTuple, candTuple) > 0) return true;
    if (oi > ci && compareDateTuples(otherTuple, candTuple) < 0) return true;
  }
  return false;
}

function qualifiersCompatible(
  titlePrep: string,
  outcomePrep: string | undefined,
  outcomeTail?: string | undefined,
): boolean {
  const quals = [outcomePrep, outcomeTail].filter((q): q is string => Boolean(q));
  if (quals.length === 0) return true;
  for (const raw of quals) {
    const norm = raw.trim().toLowerCase().replace(/\s+/g, " ");
    if (INCLUSIVE_QUALIFIERS.has(titlePrep)) {
      if (!INCLUSIVE_QUALIFIERS.has(norm)) return false;
    } else if (STRICT_QUALIFIERS.has(titlePrep)) {
      if (!STRICT_QUALIFIERS.has(norm)) return false;
    } else if (norm !== titlePrep) {
      return false;
    }
  }
  return true;
}

function inspectTitleDateLeg<T extends HeroCandidate>(
  outcomes: readonly T[],
  title: string | null | undefined,
  meta?: TitleDateMeta,
): { leg: T | undefined; unresolvedExplicitYear: boolean; ambiguous: boolean } {
  const named = parseTitleDeadline(title);
  if (!named || !named.prep) return { leg: undefined, unresolvedExplicitYear: false, ambiguous: false };
  const titlePrep = named.prep.trim().toLowerCase().replace(/\s+/g, " ");
  const key = named.key;
  const titleYear = named.year;
  const hasDupMeta = Array.isArray(meta?.duplicateDateMonthDays);
  if (
    titleYear === null &&
    hasDupMeta &&
    meta!.duplicateDateMonthDays!.some((k) => k.trim().toLowerCase() === key)
  ) {
    return { leg: undefined, unresolvedExplicitYear: false, ambiguous: true };
  }
  const coverageIncomplete =
    typeof meta?.outcomeCount === "number" &&
    Number.isFinite(meta.outcomeCount) &&
    meta.outcomeCount > outcomes.length;
  const thresholdPoints = meta?.thresholdPoints;
  const distributionOutcomes =
    meta?.distributionOutcomes ??
    (meta?.discoverCard as { distribution_outcomes?: ReadonlyArray<{ name?: string | null; label?: string | null }> | null } | null)?.distribution_outcomes;
  let hasAnyExplicitYearInLadder = false;
  for (const o of outcomes) {
    if (EXPLICIT_YEAR_RE.test(o.name ?? "")) {
      hasAnyExplicitYearInLadder = true;
      break;
    }
  }
  if (!hasAnyExplicitYearInLadder && distributionOutcomes) {
    for (const d of distributionOutcomes) {
      if (EXPLICIT_YEAR_RE.test(d.name ?? d.label ?? "")) {
        hasAnyExplicitYearInLadder = true;
        break;
      }
    }
  }
  if (!hasAnyExplicitYearInLadder && thresholdPoints) {
    for (const pt of thresholdPoints) {
      if (EXPLICIT_YEAR_RE.test(pt.label ?? "")) {
        hasAnyExplicitYearInLadder = true;
        break;
      }
      if (pt.source === "date_bucket") {
        const tuple = extractValueDateTuple(pt.value);
        if (tuple && tuple[0] !== 2000) {
          hasAnyExplicitYearInLadder = true;
          break;
        }
      }
    }
  }
  const mdMatches: Array<{ leg: T; parsed: ParsedDeadline }> = [];
  let parsedDateLegs = 0;
  let incompatibleMdMatches = 0;
  for (const o of outcomes) {
    const p = parseOutcomeDate(o.name);
    if (!p) continue;
    parsedDateLegs += 1;
    if (p.key === key) {
      if (!qualifiersCompatible(titlePrep, p.prep, p.tail)) {
        incompatibleMdMatches += 1;
        continue;
      }
      if (
        titleYear !== null &&
        p.year === null &&
        yearlessPlacedOutsideYear(o.name ?? "", p, titleYear, thresholdPoints, hasAnyExplicitYearInLadder)
      ) {
        continue;
      }
      mdMatches.push({ leg: o, parsed: p });
    }
  }
  const isDateLadder =
    parsedDateLegs >= 2 ||
    meta?.hasDateBucketLadder === true ||
    (meta?.thresholdPointsTruncated === true && parsedDateLegs >= 1);
  if (titleYear === null && coverageIncomplete && isDateLadder) {
    return { leg: undefined, unresolvedExplicitYear: false, ambiguous: true };
  }
  if (mdMatches.length === 0 && incompatibleMdMatches > 0) {
    return { leg: undefined, unresolvedExplicitYear: false, ambiguous: true };
  }
  const hasExplicitYear = mdMatches.some((x) => x.parsed.year !== null);
  let matches: T[];
  if (titleYear !== null && hasExplicitYear) {
    matches = mdMatches.filter((x) => x.parsed.year === titleYear).map((x) => x.leg);
    if (matches.length === 0) {
      return { leg: undefined, unresolvedExplicitYear: true, ambiguous: true };
    }
  } else if (titleYear !== null && mdMatches.length === 0 && isDateLadder) {
    return { leg: undefined, unresolvedExplicitYear: true, ambiguous: true };
  } else {
    matches = mdMatches.map((x) => x.leg);
  }
  if (matches.length > 1) {
    return { leg: undefined, unresolvedExplicitYear: false, ambiguous: true };
  }
  if (matches.length !== 1) {
    if (isDateLadder) {
      return { leg: undefined, unresolvedExplicitYear: titleYear !== null, ambiguous: true };
    }
    return { leg: undefined, unresolvedExplicitYear: false, ambiguous: false };
  }
  const leg = matches[0];
  if (leg.probability == null || !Number.isFinite(leg.probability)) {
    return { leg: undefined, unresolvedExplicitYear: titleYear !== null, ambiguous: true };
  }
  return { leg, unresolvedExplicitYear: false, ambiguous: false };
}

export function titleNamedDateLeg<T extends HeroCandidate>(
  outcomes: readonly T[],
  title: string | null | undefined,
  meta?: TitleDateMeta,
): T | undefined {
  return inspectTitleDateLeg(outcomes, title, meta).leg;
}

export function hasUnresolvedTitleDateLeg<T extends HeroCandidate>(
  outcomes: readonly T[],
  title: string | null | undefined,
  meta?: TitleDateMeta,
): boolean {
  return inspectTitleDateLeg(outcomes, title, meta).ambiguous;
}

/**
 * The outcome a card's hero number speaks for.
 *
 * The served headline (`top_outcomes[0]`) in every case except two: a
 * two-outcome market whose headline is the explicit negation of its sibling,
 * where the hero becomes the affirmative side so the number answers the
 * question the title asks; and (#9401) a title that names one of the market's
 * own date legs, where the hero is that leg.
 *
 * 🔴 A SWAP THAT LEFT THE CARD WORSE WOULD NOT BE A FIX (UX-P237-5). The
 * affirmative side must actually have a number to print — otherwise the card
 * would trade a wrong hero for no hero at all — so an unpriced affirmative
 * keeps the served headline and the card renders exactly as it does today.
 * The same holds for an unpriced date leg.
 */
export function heroOutcome<T extends HeroCandidate>(
  outcomes: readonly T[] | null | undefined,
  title?: string | null,
): T | undefined {
  const served = outcomes?.[0];
  if (!served || !outcomes) return served;
  const inspected = inspectTitleDateLeg(outcomes, title);
  if (inspected.unresolvedExplicitYear) return undefined;
  if (inspected.leg) return inspected.leg;
  if (outcomes.length !== 2) return served;

  const other = outcomes[1];
  if (!other || !negates(served, other)) return served;
  if (other.probability == null || !Number.isFinite(other.probability)) return served;
  return other;
}
