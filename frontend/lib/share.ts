// LAT-P278: the origin (and the NEXT_PUBLIC_SITE_URL override that used to live
// here) moved to `lib/siteUrl.ts` so the site names ONE host. A share link is
// the single most load-bearing caller — it is the URL a stranger actually
// receives — so it must not be the one that still says the apex.
import { heroOutcome } from "./discover/heroOutcome";
import {
  ABOVE_NINETY_NINE_PERCENT,
  BELOW_ONE_PERCENT,
  formatProbabilityPercent,
} from "./probabilityDisplay";
import type { HeadlineModel199 } from "./headlineModel199";
import { renderedLeaderPercent } from "./renderedPercent";
import { getSiteUrl } from "./siteUrl";
import type {
  FeedFuturesData,
  OutgoingShareContentType,
  OutgoingShareLinkInput,
  OutgoingShareSurface,
} from "./types";

export type {
  OutgoingShareContentType,
  OutgoingShareLinkInput,
  OutgoingShareSurface,
};

export type ShareContentType = "event" | "futures" | "grid" | "collection";

export function buildShareUrl(
  path: string,
  params?: Record<string, string | number | null | undefined>
): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = new URL(`${getSiteUrl()}${normalizedPath}`);

  Object.entries(params ?? {}).forEach(([key, value]) => {
    if (value !== null && value !== undefined && value !== "") {
      url.searchParams.set(key, String(value));
    }
  });

  return url.toString();
}

/**
 * #14758 — THE ONE OUTGOING SHARE-LINK BUILDER FOR THE WEBSITE.
 *
 * Every link the website hands out receives the same five attribution parameters:
 * `utm_source=share`, `utm_medium=web`, `utm_campaign=<surface>`, `content_type`,
 * and `item_id`. Extra surface params (e.g. `group`, `d`, `s`) and `hash` are
 * preserved, while the five attribution parameters are written last so neither a
 * path query string nor `params` can override or omit them.
 */
export function buildOutgoingShareUrl({
  path,
  surface,
  contentType,
  itemId,
  params,
  hash,
}: OutgoingShareLinkInput): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = new URL(`${getSiteUrl()}${normalizedPath}`);

  Object.entries(params ?? {}).forEach(([key, value]) => {
    if (value !== null && value !== undefined && value !== "") {
      url.searchParams.set(key, String(value));
    }
  });

  const normalizedItemId = String(itemId).trim();
  url.searchParams.set("utm_source", "share");
  url.searchParams.set("utm_medium", "web");
  url.searchParams.set("utm_campaign", surface);
  url.searchParams.set("content_type", contentType);
  url.searchParams.set("item_id", normalizedItemId);

  const trimmedHash = hash?.trim();
  if (trimmedHash) {
    url.hash = trimmedHash.startsWith("#") ? trimmedHash : `#${trimmedHash}`;
  }

  return url.toString();
}

/**
 * The percentage a SHARE surface prints — the sentence under a pasted link, and
 * the number the PICTURE of that link draws.
 *
 * ═══ #7716 — THE PAGE AND THE PICTURE OF THE PAGE DISAGREED ═══
 *
 * This was a bare `Math.round(p * 100)`: the rule the rest of the site has
 * stopped using twice. Measured on production 2026-09-21, both ends live in the
 * same minute:
 *
 *   /sport/baseball/mlb/team/baltimore-orioles-mlb   (championship_path 0.004)
 *     og:description  "Baltimore Orioles: 0% to win the championship."
 *     the page        "CHAMPIONSHIP  <1%"                                (#7710)
 *
 *   /futures/400   (La Liga Winner, status `open`, Barcelona at 0.995)
 *     og:title        "Barcelona 100% - La Liga Winner"
 *     the card        a 96px "100%" above a bar clamped to 97 — the picture
 *                     contradicting its own number inside one frame
 *
 * Three decisions were being retaken here rather than deferred to, and all three
 * are already owned one import away:
 *
 *  1. UX-P046's boundary rule — "rounding may never move a probability across a
 *     boundary it is not on". 6,799 outcomes on open markets sit in (0, 0.005)
 *     and 1,904 in [0.995, 1); 120 and 891 of those are the rank-1 leader a
 *     share sentence actually NAMES (db-query, 2026-09-21).
 *  2. #3867's rounding contract — `renderedPercent` recovers the quoted decimal
 *     before rounding and this did not, so the four wire values that ruling
 *     measured printed a point away from the page they depict. All four are
 *     live: 0.145 / 0.285 / 0.565 / 0.575 hold 1,715 outcomes and 388 leaders
 *     on open markets today.
 *  3. Nothing new. `probabilityParts` already composes 1 and 2, and #6849 took
 *     exactly this trade for the two-competitor case in `eventConceptShareMeta`
 *     — "leaving the formatter's here would trade a sum defect for an unfurl
 *     that disagrees with the page it depicts". This is that sentence, whole.
 *
 * ═══ WHAT DOES NOT MOVE ═══
 *
 * **An exact 0 still returns `null`, and it is load-bearing.** It is not "0%"
 * and never was: it is the signal every caller reads to drop the number from the
 * sentence rather than print a zero into it. `pricedCompetitors` sheds the 199
 * golfers behind a settled winner with it, `boardLeader` and `futuresBoardPrice`
 * withhold a whole unpriced board on it, and `/futures/[id]`'s picture stopped
 * drawing a 96px dash because of it (#6127). Routing an exact 0 through
 * `formatProbabilityPercent` would print "0%" — right for that function, whose
 * callers keep their own em-dash rule, and wrong for every caller of this one.
 *
 * An exact 1 still prints "100%". That IS a boundary; the rule above only
 * refuses to claim one a value is not on.
 *
 * ═══ THE WIDEST STRING IS UNCHANGED, WHICH IS WHY THE FIXED BOXES ARE SAFE ═══
 *
 * A share percent is drawn into a slot Satori will not reflow — 92px in
 * `UnfurlCard`'s hero row, 96px on `/futures/[id]`'s card. `<1%` is three glyphs
 * against `0%`'s two, and `>99%` is four against `100%`'s four, so the longest
 * string this can now produce is the one those slots have always drawn.
 * `shareBoundaryPercent7716.test.tsx` renders both cards at the two boundaries
 * and pins that, rather than leaving it as an argument about glyph widths.
 *
 * A non-finite value now returns `null` instead of "Infinity%". `NaN` already
 * did; `Infinity` reached `Math.round` and printed. No caller wanted either.
 *
 * ⚠️ The two boundary strings are deliberately NOT spelled in this file.
 * `probabilityDisplay.ts` is their one home and its suite walks `lib/` and
 * `components/` to keep it that way — a second spelling is exactly how the copy
 * this deletes came to exist.
 */
export function formatShareProbability(
  probability: number | null | undefined,
  options?: { rendered?: number | null },
): string | null {
  if (
    probability === null ||
    probability === undefined ||
    !Number.isFinite(probability) ||
    probability === 0
  ) {
    return null;
  }
  return formatProbabilityPercent(probability, options);
}

/**
 * Format a share probability on an OPEN market (#14649):
 * never prints exact 100% or 0% on a still-open market.
 */
export function formatOpenShareProbability(
  probability: number | null | undefined,
  options?: { rendered?: number | null },
): string | null {
  if (
    probability === null ||
    probability === undefined ||
    !Number.isFinite(probability) ||
    probability <= 0
  ) {
    return null;
  }
  if (probability >= 1) {
    return ABOVE_NINETY_NINE_PERCENT;
  }
  return formatShareProbability(probability, options);
}

/**
 * Fit share text to a budget, cutting at a WORD boundary.
 *
 * The cut used to land wherever `maxLength` fell, so the card for
 * `/futures/60276241` read "...has become increasingly perti..." and its
 * `og:description` "...raising conc...". A half-word is not an abbreviation; it
 * reads as a rendering failure, and it is the first thing a reader sees under a
 * pasted link.
 *
 * Two deliberate limits:
 *  - A boundary is only honoured if it keeps at least half the budget. One
 *    pathological token — `tournamentShareMeta`'s guard feeds a 400-character
 *    display name — would otherwise rewind past everything before it and emit
 *    "US Open 2026:...". Cutting that token mid-word is the lesser failure, so
 *    below the floor the old behaviour stands.
 *  - The ellipsis is still added AFTER the budget, so the ceiling remains
 *    `maxLength + 2`. Callers have been pinned to that since #4149 and this is
 *    not the change that moves it.
 */
export function truncateShareText(text: string, maxLength = 180): string {
  const cleaned = text.replace(/\s+/g, " ").trim();
  if (cleaned.length <= maxLength) return cleaned;
  const clipped = cleaned.slice(0, maxLength - 1);
  const lastSpace = clipped.lastIndexOf(" ");
  const atBoundary =
    lastSpace >= Math.floor((maxLength - 1) / 2) ? clipped.slice(0, lastSpace) : clipped;
  return `${atBoundary.trim()}...`;
}

/**
 * End a share sentence whose last clause is a MARKET NAME, without doubling the
 * terminator the name already carries.
 *
 * A market name is very often itself a question — 136,601 of the 996,337 resolved
 * markets and 9,684 of the 36,398 open ones end in `?` (production db-query,
 * 2026-09-13 21:52Z). Appending `.` unconditionally is what printed this on
 * `/futures/60544511`, read off production the same minute:
 *
 *   og:description  "77° or above won Temperature in New York City on Sep 3,
 *                    2026 at 7pm EDT?. See the full probability board on Bain Luck."
 *
 * `?.` is not a typo a reader forgives; it is the first thing under a pasted
 * link. The rule is punctuation-only and deliberately narrow: it appends a period
 * when the text ends in none of `.`/`!`/`?`, and otherwise leaves the text exactly
 * as the market named itself. It never REMOVES a terminator — stripping the `?`
 * would edit the market's own question, which is the venue's wording and not ours.
 */
export function endShareSentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

export interface ScorecardStats {
  accuracy: number;
  total: number;
  correct: number;
  streak: number;
  best: number;
}

/**
 * The five numbers behind a shared prediction scorecard, or `null` when the URL
 * does not describe a real one.
 *
 * `/discover/scorecard` is a share TARGET: everything it draws arrives in the
 * query string. The page body has always sanitized (`parseInt(...) || 0`);
 * `generateMetadata` did not, so one URL told two stories. Read off production
 * 2026-09-13 22:03Z:
 *
 *   ?accuracy=999999&total=abc&correct=-5
 *   og:description  "999999% accurate across abc predictions on Bain Luck!"
 *   the page         999999% over 0 predictions
 *
 * and a bare `/discover/scorecard` unfurled "0% accurate across 0 predictions".
 * Our own `handleShare` never writes those — it is a hand-edited or mangled
 * link — but it still unfurls chosen copy under our name, which is the thing a
 * pasted link is judged on.
 *
 * So this REFUSES rather than invents. A scorecard has to be internally
 * possible to be described at all: five plain non-negative integers (no signs,
 * no decimals, no `abc`, which `parseInt` would otherwise read as far as it can
 * and shrug), an accuracy inside 0-100, at least one prediction, and no more
 * correct than were made. Anything else is not a low scorecard, it is not a
 * scorecard, and the caller says so in words instead of printing a number.
 */
export function readScorecardStats(params: {
  accuracy?: string;
  total?: string;
  correct?: string;
  streak?: string;
  best?: string;
}): ScorecardStats | null {
  const read = (raw: string | undefined): number | null =>
    raw !== undefined && /^\d+$/.test(raw) ? Number(raw) : null;

  const accuracy = read(params.accuracy);
  const total = read(params.total);
  const correct = read(params.correct);
  const streak = read(params.streak);
  const best = read(params.best);

  if (accuracy === null || total === null || correct === null || streak === null || best === null) {
    return null;
  }
  if (accuracy > 100 || total < 1 || correct > total || streak > total || best > total) {
    return null;
  }
  return { accuracy, total, correct, streak, best };
}

/**
 * The one sentence a shared scorecard prints, in the unfurl and in the text the
 * reader posts beside it.
 *
 * Both sites said "across ${total} predictions" unconditionally, so the reader
 * with exactly ONE settled prediction — who is past `handleShare`'s only guard,
 * `stats.total === 0`, and is by construction the newest sharer we have —
 * posted "100% accurate across 1 predictions on Bain Luck!".
 */
export function buildScorecardShareSentence(stats: ScorecardStats): string {
  const noun = stats.total === 1 ? "prediction" : "predictions";
  return `${stats.accuracy}% accurate across ${stats.total} ${noun} on Bain Luck!`;
}

export type ShareMethod = "native" | "clipboard";

export interface ShareAttempt {
  title: string;
  text: string;
  url: string;
  /** What goes on the clipboard when there is no share sheet. Defaults to `url`. */
  clipboardText?: string;
}

/**
 * Share through whichever capability the browser ACTUALLY has, and return the
 * method that carried it — or `null` when it has neither.
 *
 * Two separate things this exists to stop, both of which shipped:
 *
 * 1. `Navigator.share` is declared non-optionally in `lib.dom`, so
 *    `navigator.share ? "native" : "clipboard"` is TS2774: TypeScript narrows
 *    it to always-true. The compiler is wrong about the runtime — Firefox
 *    desktop has no share sheet — but right that a bare function reference is
 *    not a predicate.
 * 2. Re-deriving the label from `navigator` AFTER the branch already ran let
 *    the analytics event disagree with what happened. A browser with neither
 *    capability took no branch at all and still logged `method: "clipboard"`.
 *
 * The caller keeps its own try/catch on purpose: a rejected native share (the
 * user dismissing the sheet) stays a throw, because a cancelled share is not a
 * share — the rule `app/discover/stats/page.tsx` already establishes. Failing
 * that way means an unknown outcome reports nothing rather than success.
 */
export async function shareContent(
  attempt: ShareAttempt,
  nav: Navigator
): Promise<ShareMethod | null> {
  const { title, text, url, clipboardText } = attempt;

  if (typeof nav?.share === "function") {
    await nav.share({ title, text, url });
    return "native";
  }

  if (typeof nav?.clipboard?.writeText === "function") {
    await nav.clipboard.writeText(clipboardText ?? url);
    return "clipboard";
  }

  return null;
}

/**
 * What KIND of ladder a `threshold_heatmap` card is drawing.
 *
 * One card shape covers two axes. "Before October · Before 2027" is a ladder in
 * TIME; "$480 · $490 · $500" is a ladder in MAGNITUDE. The backend already
 * tells them apart — `discover_card_archetypes._date_bucket_points` stamps
 * every date rung `source: "date_bucket"` — and it returns the date points
 * WHOLE and FIRST, so a ladder is homogeneous by construction and never half
 * of each. That is what makes one kind per card a safe reading.
 */
export type LadderKind = "date" | "threshold";

/**
 * The rung noun that is TRUE of each ladder kind.
 *
 * A table rather than a ternary so that adding a third axis is a line here
 * instead of a second place to forget.
 */
const LADDER_RUNG_NOUN: Record<LadderKind, string> = {
  date: "window",
  threshold: "outcome",
};

/**
 * The share sentence for a ladder card — UX-1052 item 4, repaired by CERT-867.
 *
 * Alex, on the original: *"the share text ('Before 2027 is at 15% in When will
 * Apple…') gets the same treatment."* Two things were wrong with it. It reads
 * backwards — the answer arrives before the question — and it hands the reader
 * the single number the card itself had just been criticised for showing,
 * saying nothing about the ladder the card now draws.
 *
 * One sentence, question first, leader named, and a count of rungs so the
 * reader knows there is a distribution behind it.
 *
 * CERT-867: that count used to be spelled "N windows" unconditionally, because
 * the sentence was written for the date card it shipped with. `threshold_heatmap`
 * is not only the date card. On the live feed the day this was repaired, SIX of
 * six heatmap cards were magnitude ladders and NONE was a date ladder, so the
 * only sentences this function actually produced told readers that a share
 * price and a box-office gross had "5 windows" and "6 windows".
 *
 * `kind` therefore has NO DEFAULT. A default is what turns the next call site
 * into a silent re-acquisition of this bug, and there is exactly one call site,
 * so requiring it costs nothing.
 *
 * Exported rather than inlined because `ActionBar` takes share text as a prop
 * and never renders it. Note what that does NOT buy: asserting this builder
 * proves the SENTENCE is well-formed and says nothing about which arguments the
 * card hands it — which is precisely how the wrong noun shipped green. The
 * wiring is held by a component-level share-action regression that captures the
 * prop (`ladderShareNoun867.test.tsx`), not by this export.
 */
export interface ShareGameSideInput {
  label: string;
  percent: string | number | null | undefined;
}

/**
 * Format an already-rounded integer/percentage label for an OPEN share sentence,
 * ensuring exact zero and exact 100 use `probabilityDisplay.ts` boundary forms.
 */
export function formatOpenSharePercentDisplay(
  raw: string | number | null | undefined,
): string | null {
  if (raw === null || raw === undefined) return null;
  if (typeof raw === "number") {
    if (!Number.isFinite(raw)) return null;
    if (raw <= 0) return BELOW_ONE_PERCENT;
    if (raw >= 100) return ABOVE_NINETY_NINE_PERCENT;
    return `${Math.round(raw)}%`;
  }
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const compact = trimmed.replace(/\s+/g, "");
  if (/^0(?:\.0+)?%$/.test(compact)) return BELOW_ONE_PERCENT;
  if (/^100(?:\.0+)?%$/.test(compact)) return ABOVE_NINETY_NINE_PERCENT;
  if (!/^(?:[<>])?\d+(?:\.\d+)?%$/.test(compact)) return null;
  return compact.startsWith("<") || compact.startsWith(">") ? compact : trimmed;
}

/**
 * Prefix a share sentence with its subject title:
 * - Question titles keep `?` followed by a space (never adding `?.` or `:`).
 * - Non-question titles take `:` followed by a space (strip trailing `.` / `:`).
 */
export function shareTitlePrefix(rawTitle: string): string {
  const cleaned = rawTitle.replace(/\s+/g, " ").trim();
  if (!cleaned) return "";
  if (cleaned.endsWith("?")) return `${cleaned} `;
  const stripped = cleaned.replace(/[.:]+$/, "").trim();
  return stripped ? `${stripped}: ` : "";
}

function formatMarketFallback(title: string): string {
  const cleaned = title.replace(/\s+/g, " ").trim().replace(/[.:]+$/, "").trim();
  if (cleaned.endsWith("?")) return cleaned;
  return `${cleaned || "Bain Luck"} on Bain Luck.`;
}

/**
 * Resolve the formatted percentage for an OPEN market share sentence:
 * prefers the page/card's `rendered_percent` when supplied so the shared
 * number matches what the reader sees (#14707 parity), then clamps boundary
 * readings through `formatOpenSharePercentDisplay`.
 */
export function resolveOpenMarketSharePercent(
  probability: number | null | undefined,
  renderedPercent?: number | null,
): string | null {
  if (probability === null || probability === undefined || !Number.isFinite(probability) || probability <= 0) {
    return null;
  }
  if (renderedPercent !== null && renderedPercent !== undefined && Number.isFinite(renderedPercent)) {
    return formatOpenSharePercentDisplay(renderedPercent);
  }
  return formatOpenShareProbability(probability);
}

/**
 * Decision 656: A — ONE table holding every outgoing share sentence shape.
 *
 * Keeps every card and page surface aligned on one short, flat form:
 * - No long dash (`—`), no double punctuation (`?.`), no "Follow"/"Track",
 *   no "chance of No", and no "across N markets".
 * - Open forecasts clamp boundary readings via `probabilityDisplay.ts`.
 */
export const SHARE_SENTENCE_TEMPLATES = {
  yesNoMarket: (title: string, yesPercent: string) =>
    `${shareTitlePrefix(title)}${yesPercent} chance.`,
  multiOutcomeMarket: (title: string, leaderName: string, percent: string) =>
    `${shareTitlePrefix(title)}${leaderName}, ${percent} chance.`,
  settledMarket: (title: string, winner: string | null) => {
    if (!winner) return formatMarketFallback(title);
    if (/^yes$/i.test(winner)) return `${shareTitlePrefix(title)}Happened.`;
    if (/^no$/i.test(winner)) return `${shareTitlePrefix(title)}Did not happen.`;
    return `${shareTitlePrefix(title)}${winner} won.`;
  },
  openGameTwoWay: (
    firstLabel: string,
    firstPercent: string,
    secondLabel: string,
    secondPercent: string,
  ) => `${firstLabel} ${firstPercent} chance, ${secondLabel} ${secondPercent}.`,
  openGameThreeWay: (
    firstLabel: string,
    firstPercent: string,
    secondLabel: string,
    secondPercent: string,
    drawPercent: string,
  ) => `${firstLabel} ${firstPercent} chance, ${secondLabel} ${secondPercent}, draw ${drawPercent}.`,
  finishedGame: (awayLabel: string, homeLabel: string, winnerName: string, isDraw = false) =>
    isDraw
      ? `${awayLabel} at ${homeLabel}: draw.`
      : `${awayLabel} at ${homeLabel}: ${winnerName} won.`,
  marketFallback: formatMarketFallback,
  gameFallback: (awayLabel: string, homeLabel: string) => `${awayLabel} vs ${homeLabel} on Bain Luck.`,
} as const;

/**
 * One sentence for a ladder card (`threshold_heatmap`), using the Decision 656: A table.
 */
export function buildLadderShareText(
  marketName: string,
  leaderLabel: string,
  leaderProbability: number,
  _rungCount: number,
  _kind: LadderKind,
  /** #14071 — the whole percent the rung shows. Absent: the rung rounds its own, and so does this. */
  rendered?: number | null,
): string {
  const percent = formatOpenShareProbability(leaderProbability, { rendered });
  if (!percent) {
    return SHARE_SENTENCE_TEMPLATES.marketFallback(marketName);
  }
  return SHARE_SENTENCE_TEMPLATES.multiOutcomeMarket(marketName, leaderLabel, percent);
}

/** One bundle member, reduced to the three things a share sentence can say about it. */
export interface BundleShareMember {
  /** The market's question, exactly as the bundle's row prints it. */
  name: string;
  /** Server-supplied short label for a row inside a question-named set (e.g. `"Colorado Avalanche"`). */
  shortLabel?: string | null;
  /** The outcome the percent speaks for — `heroOutcome`'s pick — or null when unpriced. */
  leaderLabel: string | null;
  /**
   * The percent ALREADY FORMATTED by the surface — `56%`, or either of the two
   * boundary forms `probabilityDisplay.ts` owns — or null.
   *
   * ⚠️ Those two forms are named here in BACKTICKS and not in quotes on purpose:
   * `probabilityDisplay.test.ts`'s anti-drift guard walks `lib/` and `components/`
   * for the quoted literal and requires exactly one module to hold it. It cannot
   * tell a doc comment from a second implementation — and it should not have to,
   * because a comment that spells the string is how the second implementation
   * gets written. This file spelled it and went red in CI.
   *
   * A string and not a probability on purpose: `FuturesCompactRow` prints
   * `formatProbabilityPercent(p, { rendered: renderedLeaderPercent(...) })`, and
   * a builder that re-rounded the raw probability would be the second copy of a
   * rule that already moved once (#3867) — the share would then quote a number
   * the reader cannot find on the card it came from.
   */
  percent: string | null;
  /** Raw leader probability (`0..1`) used to pick the leading open member of a set. */
  probability?: number | null;
  /** True once a market has settled so an open set share never quotes a historical result. */
  settled?: boolean;
}

/**
 * Determine whether a futures payload represents a settled/resolved market so
 * set-level open-market shares never quote a settled member's historical winner.
 */
export function isFuturesDataSettled(
  data:
    | {
        status?: string | null;
        settled_winner?: string | null;
        winning_outcome?: string | null;
        is_settled?: boolean;
      }
    | null
    | undefined,
): boolean {
  if (!data) return false;
  if (typeof data.settled_winner === "string" && data.settled_winner.trim() !== "") return true;
  if (typeof data.winning_outcome === "string" && data.winning_outcome.trim() !== "") return true;
  if (data.is_settled === true) return true;
  return /^(?:settled|resolved|closed|final)$/i.test((data.status ?? "").trim());
}

/**
 * Reduce a futures market payload to `BundleShareMember`, preserving its
 * open-leader probability and settled flag for both `CollectionHub` and Discover
 * `BundleActionBar`.
 */
export function toBundleShareMemberFromFutures(
  data:
    | (FeedFuturesData & {
        settled_winner?: string | null;
        winning_outcome?: string | null;
        is_settled?: boolean;
      })
    | null
    | undefined,
  options?: { shortLabel?: string | null; forceSettled?: boolean },
): BundleShareMember {
  const shortLabel = options?.shortLabel ?? data?.short_label ?? null;
  const settled = Boolean(options?.forceSettled) || isFuturesDataSettled(data);
  if (!data) {
    return { name: "Market", shortLabel, leaderLabel: null, percent: null, probability: null, settled };
  }
  const fallbackLead = heroOutcome(data.top_outcomes, data.name);
  const lead = pickMarketShareOutcome(data.top_outcomes, fallbackLead).outcome;
  const prob = lead?.probability;
  if (!lead || prob == null || !(prob > 0)) {
    return { name: data.name, shortLabel, leaderLabel: null, percent: null, probability: null, settled };
  }
  return {
    name: data.name,
    shortLabel,
    leaderLabel: lead.name,
    percent: formatProbabilityPercent(prob, {
      rendered: renderedLeaderPercent(data.top_outcomes, lead),
    }),
    probability: prob,
    settled,
  };
}

function resolveBundleMemberProbability(
  probability: number | null | undefined,
  safePercent: string,
): number {
  if (probability !== null && probability !== undefined && Number.isFinite(probability) && probability > 0) {
    return probability;
  }
  const compact = safePercent.replace(/\s+/g, "");
  if (compact.startsWith("<")) return 0.005;
  if (compact.startsWith(">")) return 0.995;
  const parsed = Number.parseFloat(
    compact.endsWith("%") ? compact.slice(0, -1) : compact,
  );
  return Number.isFinite(parsed) ? parsed / 100 : 0;
}

/** The most members a bundle share will name, however short their names are. */
const BUNDLE_SHARE_MEMBERS = 3;

/** The length a bundle share fits itself to — `truncateShareText`'s own cap. */
const BUNDLE_SHARE_MAX = 180;

/**
 * The share sentence for a BUNDLE — #4428.
 *
 * A bundle has no detail page, so what it can share is what it IS: the question
 * its members all answer, and how those members currently answer it. Alex, on
 * Discover the morning of 2026-09-09: grouped cards "have no share". Measured
 * that morning, 0 of 5 bundles on page one carried one while 13 of 14 single
 * cards did.
 *
 * Named members and not just a count because the count is the thing the header
 * already stopped printing (D1 clause c, #4066): "5 related" is inventory, and a
 * share that says only "5 markets" hands a stranger nothing to be interested in.
 *
 * ⚠️ The member list is a PREFIX, never a summary, and the count always rides at
 * the end. Naming two of five and saying there are five is honest; naming two and
 * letting them read as all of them is not. Members with no priced leader are
 * dropped rather than printed bare — "2028 Republican presidential nominee: " is
 * a defect in a share sheet, where there is no card underneath to explain it.
 *
 * ⚠️ IT DROPS A WHOLE MEMBER RATHER THAN LETTING THE CAP CUT ONE IN HALF. The
 * sentence is assembled member by member and stops before it crosses the cap, so
 * `truncateShareText` below is a backstop for a monstrous question and not the
 * normal path. A blind `slice(0, 3)` then truncate produced
 * `"… · Jon Ossoff 17% (2028 Democratic presidential nomi..."` on the very first
 * three-member bundle it met, which reads as a broken share, not a short one.
 *
 * The leader leads and the market follows in parentheses, rather than
 * `name: leader`, because a bundle member's name is very often itself a question
 * — five of the five bundles on page one on 2026-09-09 had at least one — and
 * `"2028 U.S. Presidential Election winner?: J.D. Vance 23%"` is unreadable.
 */
function pickBundleComparisonLeader(
  shortTitle: string,
  members: readonly BundleShareMember[],
): { leaderName: string; percent: string } | null {
  const normalizedTitle = shortTitle.replace(/\s+/g, " ").trim().toLowerCase();
  let best: { leaderName: string; percent: string; rankProb: number } | null = null;
  for (const member of members) {
    if (member.settled === true) continue;
    const safePercent = formatOpenSharePercentDisplay(member.percent);
    if (!safePercent) continue;
    const rawLeader = member.leaderLabel?.trim() ?? "";
    if (!rawLeader) continue;
    let leaderName: string | null = null;
    if (!/^(?:yes|no)$/i.test(rawLeader)) {
      leaderName = rawLeader;
    } else if (/^yes$/i.test(rawLeader)) {
      const candidates = [member.shortLabel, member.name]
        .map((value) => (value ?? "").replace(/\s+/g, " ").trim())
        .filter((value, idx, arr) => value.length > 0 && arr.indexOf(value) === idx);
      for (const candidateRowName of candidates) {
        const looksLikeOutcomeLabel =
          candidateRowName.length > 0 &&
          candidateRowName.length <= 48 &&
          candidateRowName.toLowerCase() !== normalizedTitle &&
          !candidateRowName.endsWith("?") &&
          !/^(?:will|who|which|what|when|where|how|is|are|does|do|can|could|should|would)\b/i.test(
            candidateRowName,
          );
        if (looksLikeOutcomeLabel) {
          leaderName = candidateRowName;
          break;
        }
      }
    }
    if (!leaderName) continue;
    const rankProb = resolveBundleMemberProbability(member.probability, safePercent);
    if (!best || rankProb > best.rankProb) {
      best = { leaderName, percent: safePercent, rankProb };
    }
  }
  return best ? { leaderName: best.leaderName, percent: best.percent } : null;
}

export interface BundleShareOptions {
  /**
   * True only when the set is one comparison with a server-supplied short name
   * (Case a, e.g. `"Oscars Best Picture"`). Theme/mixed sets (`"AI"`,
   * `"By December 31"`) leave this false so a single row is never quoted as
   * the set's chance.
   */
  isSingleComparison?: boolean;
}

/**
 * The share sentence for a BUNDLE / SET (`Decision 656: A`):
 * - (a) Single comparison with a server short name -> `"<Short Name>: <Leader>, <N>% chance."`
 * - (b) Question-named set whose rows are its outcomes -> `"<Question> <Leader>, <N>% chance."`
 * - (c) Theme or mixed set -> `"<Name> on Bain Luck."`
 */
export function buildBundleShareText(
  shortTitle: string,
  members: readonly BundleShareMember[],
  _totalCount: number,
  _maxMembers = BUNDLE_SHARE_MEMBERS,
  options?: BundleShareOptions,
): string {
  const cleanedTitle = shortTitle.replace(/\s+/g, " ").trim();
  const canQuoteLeader = cleanedTitle.endsWith("?") || options?.isSingleComparison === true;
  if (canQuoteLeader) {
    const picked = pickBundleComparisonLeader(cleanedTitle, members);
    if (picked) {
      return truncateShareText(
        SHARE_SENTENCE_TEMPLATES.multiOutcomeMarket(cleanedTitle, picked.leaderName, picked.percent),
        BUNDLE_SHARE_MAX,
      );
    }
  }
  return truncateShareText(SHARE_SENTENCE_TEMPLATES.marketFallback(cleanedTitle), BUNDLE_SHARE_MAX);
}

/**
 * Outgoing share sentence for `/collections/[slug]` across Fable's three set cases:
 * - (c) Theme / mixed sets (`"AI"`, `"By December 31"`) always use the fallback.
 * - (a) Single-comparison sets use the server-supplied `shortName` verbatim when present,
 *   or fall back to `parentName` (`"Oscars 2027 on Bain Luck."`) until `short_name` ships.
 * - (b) Question-named sets quote their non-Yes/No leader clamped via open-market rules.
 */
export function buildCollectionPageShareSentence({
  title,
  shortName,
  parentName,
  isTheme,
  isPairedComparison,
  members,
  totalMarkets,
}: {
  title: string | null | undefined;
  shortName?: string | null;
  parentName?: string | null;
  isTheme?: boolean;
  isPairedComparison?: boolean;
  members: readonly BundleShareMember[];
  totalMarkets: number;
}): { title: string; sentence: string } {
  const cleanTitle = title?.replace(/\s+/g, " ").trim() || "Collection";
  if (isTheme) {
    return {
      title: cleanTitle,
      sentence: truncateShareText(SHARE_SENTENCE_TEMPLATES.marketFallback(cleanTitle), BUNDLE_SHARE_MAX),
    };
  }
  const cleanShortName = shortName?.replace(/\s+/g, " ").trim() || "";
  if (cleanShortName) {
    return {
      title: cleanShortName,
      sentence: buildBundleShareText(cleanShortName, members, totalMarkets, undefined, {
        isSingleComparison: true,
      }),
    };
  }
  if (isPairedComparison) {
    const fallbackTitle = parentName?.replace(/\s+/g, " ").trim() || cleanTitle;
    return {
      title: fallbackTitle,
      sentence: truncateShareText(SHARE_SENTENCE_TEMPLATES.marketFallback(fallbackTitle), BUNDLE_SHARE_MAX),
    };
  }
  return {
    title: cleanTitle,
    sentence: buildBundleShareText(cleanTitle, members, totalMarkets),
  };
}

export interface BinaryPickInput {
  id?: number;
  name: string;
  probability?: number | null;
}

/** True when a market's outcomes form a binary Yes/No pair. */
export function isBinaryYesNoOutcomes(outcomes: readonly BinaryPickInput[] | null | undefined): boolean {
  if (!outcomes || outcomes.length === 0 || outcomes.length > 2) return false;
  const hasYes = outcomes.some((o) => /^yes$/i.test((o.name ?? "").trim()));
  const hasNo = outcomes.some((o) => /^no$/i.test((o.name ?? "").trim()));
  return hasYes && (hasNo || outcomes.length === 1);
}

/**
 * Choose the subject outcome for sharing a market:
 * - Open binary Yes/No markets ALWAYS quote the Yes side (`Decision 656: A`).
 * - Multi-outcome markets quote the supplied leader outcome.
 */
export function pickMarketShareOutcome<T extends BinaryPickInput>(
  outcomes: readonly T[] | null | undefined,
  fallbackLeader: T | null | undefined,
): { outcome: T | null; isBinaryYesNo: boolean } {
  if (isBinaryYesNoOutcomes(outcomes)) {
    const yesOutcome = outcomes?.find((o) => /^yes$/i.test((o.name ?? "").trim())) ?? null;
    return { outcome: yesOutcome, isBinaryYesNo: true };
  }
  return { outcome: fallbackLeader ?? null, isBinaryYesNo: false };
}

/** Outgoing share sentence for a single market, tournament, or concept (`Decision 656: A`). */
export function buildMarketShareSentence({
  name,
  leaderName,
  percent,
  resolved,
  winner,
  isBinaryYesNo = false,
}: {
  name: string;
  leaderName?: string | null;
  percent?: string | number | null;
  resolved?: boolean;
  winner?: string | null;
  isBinaryYesNo?: boolean;
}): string {
  const trimmedWinner = winner?.trim() || null;
  if (resolved) {
    return SHARE_SENTENCE_TEMPLATES.settledMarket(name, trimmedWinner);
  }
  const safePercent = formatOpenSharePercentDisplay(percent);
  if (safePercent) {
    const trimmedLeader = leaderName?.trim() ?? "";
    if (isBinaryYesNo || !trimmedLeader || /^yes$/i.test(trimmedLeader)) {
      return SHARE_SENTENCE_TEMPLATES.yesNoMarket(name, safePercent);
    }
    if (/^no$/i.test(trimmedLeader)) {
      return SHARE_SENTENCE_TEMPLATES.marketFallback(name);
    }
    return SHARE_SENTENCE_TEMPLATES.multiOutcomeMarket(name, trimmedLeader, safePercent);
  }
  return SHARE_SENTENCE_TEMPLATES.marketFallback(name);
}

/** Outgoing share sentence for a game (`Decision 656: A`). */
export function buildGameShareSentence({
  awayLabel,
  homeLabel,
  sides,
  awayPct,
  homePct,
  drawPct,
  isFinished,
  winnerName,
  isDrawResult = false,
}: {
  awayLabel: string;
  homeLabel: string;
  /** Ordered competitor chances matching the visible headline (`[first, second]` or 3-way with draw). */
  sides?: readonly ShareGameSideInput[];
  awayPct?: number | null;
  homePct?: number | null;
  drawPct?: number | null;
  isFinished?: boolean;
  winnerName?: string | null;
  isDrawResult?: boolean;
}): string {
  if (isFinished) {
    if (isDrawResult) {
      return SHARE_SENTENCE_TEMPLATES.finishedGame(awayLabel, homeLabel, "draw", true);
    }
    const trimmedWinner = winnerName?.trim();
    if (trimmedWinner) {
      return SHARE_SENTENCE_TEMPLATES.finishedGame(awayLabel, homeLabel, trimmedWinner, false);
    }
    return SHARE_SENTENCE_TEMPLATES.gameFallback(awayLabel, homeLabel);
  }

  if (sides && sides.length >= 2) {
    const formatted = sides.map((s) => ({
      label: s.label,
      pct: formatOpenSharePercentDisplay(s.percent),
    }));
    if (formatted.every((s) => s.pct !== null)) {
      if (formatted.length >= 3) {
        return SHARE_SENTENCE_TEMPLATES.openGameThreeWay(
          formatted[0].label,
          formatted[0].pct!,
          formatted[1].label,
          formatted[1].pct!,
          formatted[2].pct!,
        );
      }
      return SHARE_SENTENCE_TEMPLATES.openGameTwoWay(
        formatted[0].label,
        formatted[0].pct!,
        formatted[1].label,
        formatted[1].pct!,
      );
    }
    return SHARE_SENTENCE_TEMPLATES.gameFallback(awayLabel, homeLabel);
  }

  const safeHome = formatOpenSharePercentDisplay(homePct);
  const safeAway = formatOpenSharePercentDisplay(awayPct);
  const safeDraw = formatOpenSharePercentDisplay(drawPct);
  if (safeHome && safeAway) {
    if (safeDraw) {
      return SHARE_SENTENCE_TEMPLATES.openGameThreeWay(homeLabel, safeHome, awayLabel, safeAway, safeDraw);
    }
    return SHARE_SENTENCE_TEMPLATES.openGameTwoWay(homeLabel, safeHome, awayLabel, safeAway);
  }
  return SHARE_SENTENCE_TEMPLATES.gameFallback(awayLabel, homeLabel);
}

/**
 * Derive the game page's share sentence directly from the visible `HeadlineModel199`
 * (`resolveEventPageHeadline199`), guaranteeing headline order and exact number parity
 * across 2-way and 3-way (draw) sports without re-rounding.
 */
export function buildEventPageShareSentence(
  headlineModel: HeadlineModel199,
  {
    awayLabel,
    homeLabel,
    isFinished,
    winnerName,
    isDrawResult = false,
    suppressForecast = false,
  }: {
    awayLabel: string;
    homeLabel: string;
    isFinished: boolean;
    winnerName?: string | null;
    isDrawResult?: boolean;
    suppressForecast?: boolean;
  },
): string {
  if (isFinished) {
    return buildGameShareSentence({
      awayLabel,
      homeLabel,
      isFinished: true,
      winnerName,
      isDrawResult,
    });
  }
  if (suppressForecast || headlineModel.isStoppedOrNoResult) {
    return SHARE_SENTENCE_TEMPLATES.gameFallback(awayLabel, homeLabel);
  }
  const probColIdx = headlineModel.columns.findIndex(
    (col) => col.role === "now" || col.role === "chance",
  );
  if (probColIdx < 0 || headlineModel.rows.length < 2) {
    return SHARE_SENTENCE_TEMPLATES.gameFallback(awayLabel, homeLabel);
  }
  const sides: ShareGameSideInput[] = headlineModel.rows.map((row) => ({
    label: row.role === "draw" ? "draw" : row.shortName,
    percent: row.cells[probColIdx] ?? null,
  }));
  return buildGameShareSentence({ awayLabel, homeLabel, sides });
}
