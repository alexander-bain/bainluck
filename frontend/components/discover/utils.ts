import type {
  FeedItem,
  FeedEventData,
  FeedFuturesData,
  FeedConceptBout,
  FeedConceptData,
  FeedConceptLeader,
  FeedTournamentData,
  FeedBundleData,
} from "@/lib/types";
import { marketEventKey, tournamentEventKey, eventPath } from "@/lib/eventKey";
import { heroOutcome } from "@/lib/discover/heroOutcome";
import { ATLAS_STATE_COPY } from "@/components/atlas/atlasStateCopy";
import { isStoredOpeningChance } from "@/lib/probabilityEvidence";
// UX-P053 (#1717) — the ONE formatter for "Resolves <date>", shared with the
// tournament card rather than reimplemented here. See `resolvesLabel` below.
import { formatResolvesLabel } from "@/lib/gameTimeLabel";
import { withReaderZone } from "@/lib/readerClock";

// L2-175 Item 1: the single detail destination for a feed card, mirroring each leaf
// card's own <Link href>. Used for whole-card tap navigation so the hero (which is
// NOT a link) is clickable, not just the small title. Returns null for card types
// that own their internal navigation (bundles/groups/comparison sub-links).
export function feedItemHref(item: FeedItem): string | null {
  switch (item.type) {
    case "event": {
      const d = item.data as FeedEventData;
      return d?.id != null ? `/events/${d.id}` : null;
    }
    case "futures": {
      const d = item.data as FeedFuturesData;
      const conceptKey = marketEventKey(d);
      if (conceptKey) return eventPath(conceptKey);
      return d?.id != null ? `/futures/${d.id}` : null;
    }
    case "concept": {
      const d = item.data as FeedConceptData;
      return d?.key ? eventPath(d.key) : null;
    }
    case "tournament": {
      const d = item.data as FeedTournamentData;
      const key = tournamentEventKey(d);
      return key ? eventPath(key) : "/sport/golf";
    }
    default:
      return null;
  }
}

/**
 * The timing line on a futures / comparison card.
 *
 * UX-P053 (#1717) — BEYOND 7 DAYS IT USED TO SAY NOTHING, AND THE CARD BESIDE IT
 * SAID SOMETHING.
 *
 * The old rule ended `// Beyond 7 days: don't show on the card (available in
 * detail view)`. That was a defensible choice in isolation and stopped being one
 * the moment #1708 taught the tournament card to fall back to its resolution
 * date: one feed, one question ("when does this resolve?"), one wire field, two
 * opposite answers. Measured on production 2026-08-11T01:10Z at the deployed sha
 * `8bf7cce5`, across 60 unique futures cards — the dominant card type on the
 * default landing page now that #1698 is fixed:
 *
 *   - 6 printed a timing line (all resolving inside 7 days)
 *   - 49 carried a `resolution_date` on the wire and printed NOTHING
 *   - 5 had no `resolution_date` at all
 *
 * So 49 of 60 cards on the first screen of every session were silent about a
 * date they were holding, next to a golf card that printed it.
 *
 * THE FIX IS A DELEGATION, NOT A SECOND LADDER. Alex's ruling this cycle was to
 * use the IDENTICAL formatter, "one formatting authority, so the next drift is
 * unrepresentable rather than refiled" — so the far-horizon branch calls
 * `formatResolvesLabel`, the same function the tournament card calls, and this
 * module constructs no "Resolves" string of its own.
 *
 * WHAT DELIBERATELY DID NOT CHANGE. The inside-7-days ladder is untouched:
 * "Closes in 45m" is a better line than "Resolves Aug 11" for a market closing
 * today, and rewriting it would have moved the 6 cards that were already correct
 * in the same commit that fixed the 49 that were silent — making the acceptance
 * unmeasurable (the UX-P045 rule).
 *
 * DECLARED BEHAVIOUR CHANGE: a past `resolution_date` used to print "Resolved".
 * That is the guess #1700 refused and #1708 explicitly banked against —
 * `resolution_date` is the SCHEDULED resolution, never an observed one
 * (`reference_futures_markets_no_transition_timestamp`), so a date merely passing
 * is not evidence a market settled. It is now silent, and the authority is the
 * one place that decides. Measured blast radius: ZERO cards. The feed hard-
 * excludes past-resolution markets in SQL (`feed.py:5043`) and blocks them again
 * as `past_resolution_date` (`feed.py:3054`), and 0 of 60 live cards reached the
 * branch — though 8,609 open markets (2,260 of them tier 1-2) are in the class,
 * so it was a live landmine behind two filters rather than dead code.
 */
export function resolvesLabel(d: string | null | undefined): string {
  if (!d) return "";
  const date = new Date(d);
  if (Number.isNaN(date.getTime())) return "";
  const diffH = (date.getTime() - Date.now()) / 36e5;
  // A date already gone is decided FIRST, and by the authority — which answers
  // "" for it. Ordering matters and is load-bearing: `diffH < 1` is also true of
  // every negative diff, so letting a past date reach the ladder would print
  // "Closes in 1m" about a market whose date went by last year. Removing the old
  // "Resolved" branch without this line replaces one wrong claim with a worse one.
  if (diffH < 0) return formatResolvesLabel(d);
  if (diffH < 1) return `Closes in ${Math.max(1, Math.round(diffH * 60))}m`;
  if (diffH < 24) return `Closes in ${Math.round(diffH)}h`;
  if (diffH < 48) return "Closes tomorrow";
  if (diffH < 168) return `Closes ${date.toLocaleDateString("en-US", { month: "short", day: "numeric" })}`;
  // Beyond 7 days the shared authority answers. It prints the year — a
  // multi-year question misread as months away is the failure #1708 named.
  return formatResolvesLabel(d);
}

/**
 * L2-164 Item 3 — 0% card display guard (web parity with #240's native
 * suppression). A default futures card's hero is its LEADING outcome's
 * probability; a leader sitting below 1% renders as a bare, live-looking "0%" —
 * the stale post-Open golf-card class Alex flagged. This is the belt-and-
 * suspenders DISPLAY check (the real ranking-side suppression is #240's backend):
 * a futures card is suppressed when its leader is sub-1% AND it carries no
 * settled/resolved context to label the number honestly.
 *
 * Never suppresses:
 *  - distribution / heatmap formats — they render a ladder (with "—" for zeros),
 *    not a bare live hero, so a low leader reads fine there.
 *  - settled markets — a resolved flag, a named winner, a settled status, or a
 *    past resolution_date mean the low number is contextual, not bare-live.
 * Non-futures items are never affected.
 *
 * UX-P053 (#1717) — THIS COMMENT USED TO CITE A LABEL THAT NO LONGER EXISTS. It
 * read "...already give the card a 'Resolved' label", which was true when
 * `resolvesLabel` printed "Resolved" for a passed date and is not true now that
 * the shared authority stays silent about one. The BEHAVIOUR here is unchanged —
 * `settledByDate` below reads `resolution_date` itself and never consulted that
 * label — but a comment asserting something the code does not do is the exact
 * defect C185 shipped behind this cycle, so it is corrected rather than left to
 * mislead the next reader into thinking suppression depends on the label.
 */
export function suppressBareZeroFuturesCard(
  item: FeedItem,
  now: number = Date.now(),
): boolean {
  if (item.type !== "futures") return false;
  const data = item.data as FeedFuturesData;
  // `discover_card` isn't in the shared FeedFuturesData type yet (same loose access
  // as DiscoverCard/FuturesCard); read it via a narrow local cast to stay
  // self-contained and avoid editing lib/types.ts.
  const format = (data as { discover_card?: { suggested_format?: string } }).discover_card
    ?.suggested_format;
  // Ladder-style formats don't show a bare hero number — leave them alone.
  if (format === "outcome_distribution" || format === "threshold_heatmap") return false;
  // UX-P238 — this guard exists to stop a bare sub-1% hero rendering, so it has
  // to read the number the hero ACTUALLY prints. Once the card headlines the
  // affirmative side of a negation pair, `top_outcomes[0]` is the 99% No side
  // and this check would wave through the sub-1% print it was written to catch.
  // (Deliberately not quoting the boundary string: `probabilityDisplay.ts` is
  // its one home and an anti-drift guard scans for a second quoted copy.)
  const leaderProb = heroOutcome(data.top_outcomes, data.name)?.probability ?? null;
  // Only the sub-1% ("0%" when rounded) leader is the problem; a null leader
  // already renders name-only (no bare hero), so it's fine.
  if (leaderProb == null || leaderProb >= 0.01) return false;
  const status = (data.status || "").toLowerCase();
  const settledByState =
    data.resolved === true ||
    !!data.winner ||
    ["resolved", "closed", "settled", "finalized", "final"].includes(status);
  const settledByDate =
    !!data.resolution_date && new Date(data.resolution_date).getTime() < now;
  return !(settledByState || settledByDate);
}

// L2-215 Item 1 — fail-closed empty-envelope guard (#1486). A card presented as a
// prediction must carry EITHER a renderable outcome/probability OR an authoritative
// result; otherwise it renders as a bare tile (colored image + title + Like/Share,
// nothing to predict) — the concept/bundle "empty envelope" class Alex flagged
// (Tour de France 2026, Belgian GP Winner). This is the SHARED client eligibility
// boundary consumed by both the Discover and Sports feed dispatchers.
//
// It NEVER fabricates a percentage/label — it only keeps or drops. It sits ABOVE
// the leaf render (unlike `suppressBareZeroFuturesCard`, which is a per-card
// sub-1%-hero display fix) so an empty envelope contributes no card, group slot,
// or bundle member.
const _SETTLED_STATUSES = new Set([
  "resolved",
  "closed",
  "settled",
  "finalized",
  "final",
]);

function _futuresIsSettled(d: FeedFuturesData, now: number): boolean {
  const status = (d.status || "").toLowerCase();
  if (d.resolved === true || !!d.winner || _SETTLED_STATUSES.has(status)) return true;
  return !!d.resolution_date && new Date(d.resolution_date).getTime() < now;
}

/**
 * #1939 — the 24h movement chip on a concept leader, or `null` for "say nothing".
 *
 * ONE implementation, exported, because this surface has TWO concept renderers
 * (`discover/ConceptCard` and `FeedCard`'s `ConceptFeedCard`) and the whole
 * subject of this fix is a rule that drifted between surfaces. A second copy here
 * would be the same mistake at smaller scale.
 *
 * Matches native's `movementLabel` exactly, including the sub-1-point deadband:
 * a probability that moved a third of a point is noise, and "▲0" is worse than
 * silence.
 */
export function formatConceptMovement(
  movement: number | null | undefined,
): string | null {
  if (typeof movement !== "number" || !Number.isFinite(movement)) return null;
  const points = movement * 100;
  if (Math.abs(points) < 1) return null;
  const rounded = Math.round(points);
  return rounded > 0 ? `▲${rounded}` : `▼${Math.abs(rounded)}`;
}

/**
 * #5603 (Brief18) — THE CHIP OVER A CONCEPT HERO, AND WHY IT MAY NOT READ THE
 * ROUTING TOKEN.
 *
 * `ConceptCard` printed `(data.domain || "event").toUpperCase()`. `domain` is
 * the event-key namespace this codebase routes on — `event:ufc:<token>` — and
 * `UFC_CONFIG` (`backend/app/utils/event_ufc.py`) declares exactly how wide that
 * namespace is: schedule keys `mma_ufc` AND `mma_mixed_martial_arts`, plus every
 * `KXUFC*` Kalshi ticker. It is the MMA adapter, named after its biggest tenant.
 *
 * MEASURED ON PRODUCTION 2026-09-17 19:52Z, `GET /api/feed?limit=150`: 8 of 8
 * concept cards carried `domain: "ufc"` and NO `sport_label`, and one of the
 * eight is **"Power Slap 23"** — a slap-fighting card wearing a `UFC` chip on
 * the Discover feed. That is not a near-miss of a label; it is the card naming a
 * promotion the event has nothing to do with.
 *
 * THE FALLBACK IS THE WHOLE FIX, NOT A DEFENSIVE BRANCH. The obvious shape —
 * `sport_label || domain` — is the defect again the moment the label is absent,
 * which is *every card served today* and every envelope already in a CDN or a
 * client cache after the backend half ships. So a combat-namespace card with no
 * evidence falls to the generic `COMBAT`: strictly less than the payload knows,
 * never more. A real UFC card gets its name back the instant the server says so.
 *
 * SCOPED TO THE ONE MIXED NAMESPACE, deliberately. `boxing` is its own adapter
 * and its own sport, so `BOXING` is true; `cycling`, `f1` and `motorsports` keep
 * the fallback they have always had. Widening this set would spend a truthful
 * label to fix an untruthful one.
 *
 * Discover owns the backend contract for `sport_label` and native owns its two
 * Swift edits (codex 2026-09-17 19:07Z); this is the web consumer and nothing
 * else — no suppression, no ranking, no key or link changes.
 */
const UNEVIDENCED_COMBAT_DOMAINS = new Set(["ufc"]);

export function conceptDomainLabel(
  sportLabel: string | null | undefined,
  domain: string | null | undefined,
): string {
  // `.trim()` is load-bearing and not hygiene: `""` is already falsy, but a
  // label of spaces would satisfy `||` and render the chip BLANK — the one
  // outcome worse than either label.
  const declared = (sportLabel ?? "").trim();
  if (declared) return declared.toUpperCase();
  const routing = (domain ?? "").trim();
  if (UNEVIDENCED_COMBAT_DOMAINS.has(routing.toLowerCase())) return "COMBAT";
  return (routing || "event").toUpperCase();
}

/**
 * #1939 — is a concept `leader` something the card can actually PRINT?
 *
 * Native writes this test as `concept.leader != nil` and that is complete THERE,
 * because `FeedConceptLeader` decodes `name: String` / `probability: Double` as
 * non-optional: a malformed leader throws during decode and the field is already
 * nil by the time the predicate runs. TypeScript has no such gate — the interface
 * is erased at runtime, so a `{}` or a `{name: ""}` on the wire would satisfy a
 * bare `leader != null` and admit a card whose hero renders "undefined%".
 *
 * So the two surfaces reach the SAME rule by different amounts of code, and this
 * function is the difference. Writing it as a presence test to "match native"
 * would have matched the source and not the behaviour.
 *
 * Mirrors the backend's own guards (`_resolve_concept_leader`): a non-empty name
 * and a finite probability in [0, 1]. The range check is not defensive padding —
 * an independent-binary field can sum well past 100% (gotcha #23), so a single
 * leader reading over 1.0 is corrupt rather than merely confident.
 */
function _conceptLeaderIsUsable(
  leader: FeedConceptLeader | null | undefined,
): boolean {
  if (!leader || typeof leader !== "object") return false;
  if (typeof leader.name !== "string" || !leader.name.trim()) return false;
  const p = leader.probability;
  return typeof p === "number" && Number.isFinite(p) && p >= 0 && p <= 1;
}

/**
 * ux/1070 item 2 — a usable bout is EXACTLY two named sides, both priced.
 *
 * Held to the same bar as the leader above, side by side: a name that is a real
 * string and a finite probability in [0, 1]. One side is not a bout — printing
 * "Pantoja 52%" alone is the outright shape this replaces — and three sides is
 * not one either, so the length test is part of the predicate rather than an
 * assumption about the payload.
 */
function _conceptBoutIsUsable(
  bout: FeedConceptBout | null | undefined,
): boolean {
  if (!bout || typeof bout !== "object") return false;
  const sides = bout.competitors;
  if (!Array.isArray(sides) || sides.length !== 2) return false;
  return sides.every((side) => {
    if (!side || typeof side.name !== "string" || !side.name.trim()) return false;
    const p = side.probability;
    return typeof p === "number" && Number.isFinite(p) && p >= 0 && p <= 1;
  });
}

/**
 * Returns a short, identity-free machine reason when a feed card should be
 * SUPPRESSED as an empty predictive envelope, or `null` when it carries renderable
 * content. Rules (fail closed — an unknown/empty card is dropped, never shown bare):
 *  - `event`: always kept — an event card shows a real matchup + status/score, never
 *    a bare tile.
 *  - `futures`: kept when it carries ≥1 outcome row OR an authoritative result
 *    (resolved / named winner / settled status / past resolution_date). A
 *    zero-outcome, unsettled futures → `"empty_futures"`.
 *  - `tournament`: kept when it carries ≥1 golfer OR a settled marquee result;
 *    otherwise → `"empty_tournament"`.
 *  - `concept`: hub cards carry NO inline outcomes by design, so a concept is kept
 *    ONLY when it leads with an authoritative result (WHAT-HIT window + a
 *    winner/result summary). A live/upcoming concept with nothing to predict →
 *    `"empty_concept"` (this is the #1486 TdF / Belgian GP class).
 *  - `bundle`: kept when ≥1 member is itself renderable; an all-empty bundle →
 *    `"empty_bundle"`.
 *  - unknown type → `"unknown_type"`.
 *  - a card whose `data` never arrived, or arrived as a non-object →
 *    `"malformed_envelope"`.
 *
 * THE DECISION THIS ENCODES IS SHARED, NOT LOCAL. Every row it must satisfy lives
 * in `contracts/feed_card_admission.json`, and the other two implementations of
 * this same rule are driven through the same rows. See that file's header before
 * changing any arm here — an arm changed on one surface only is #1939, #1935 and
 * #1951 in turn, three times in five weeks.
 */
export function feedItemSuppressionReason(
  item: FeedItem,
  now: number = Date.now(),
  depth = 0,
): string | null {
  // THE ENVELOPE, BEFORE ITS CONTENTS (#1951). Each arm below reads `item.data`
  // through an `as` cast, which is erased at runtime — so a card that arrived
  // with no `data` at all made `d.marquee_whathit` throw a TypeError. This
  // function is called inside a `.filter()` in a render memo
  // (`app/discover/page.tsx`) and inside `DiscoverCard`/`FeedCard` bodies, so
  // that throw does not drop one card, it blanks the main region — #1909's exact
  // failure mode, arriving through the predicate whose stated property is that it
  // "fails closed". A throw is not falling closed.
  //
  // Measured 2026-08-18 while folding the three copies onto one table: of the
  // five malformed-envelope shapes, web THREW on two (`data` absent, `data`
  // null), while the Python mirror suppressed all five and native — whose
  // decoder rejects the payload long before its predicate runs — suppressed all
  // five too. Web was the only surface that could take the page down, and it was
  // the only one on the page.
  //
  // Named distinctly rather than folded into `empty_*`: a card with no envelope
  // is not a card with an empty envelope, and reporting the second for the first
  // would put a lie in the suppression telemetry. If this code ever appears in
  // those counts, a payload contract broke upstream.
  if (!item || typeof item !== "object") return "unknown_type";
  const data: unknown = (item as { data?: unknown }).data;
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    return "malformed_envelope";
  }
  switch (item.type) {
    case "event":
      return null;
    case "futures": {
      const d = item.data as FeedFuturesData;
      if ((d.top_outcomes?.length ?? 0) > 0) return null;
      if (_futuresIsSettled(d, now)) return null;
      return "empty_futures";
    }
    case "tournament": {
      const d = item.data as FeedTournamentData;
      if ((d.golfers?.length ?? 0) > 0) return null;
      // #1935: the bare `marquee_whathit` arm is GONE. `TournamentCard.tsx`
      // renders its entire hero inside `{leader && (...)}` where
      // `leader = data.golfers?.[0]`, so a golferless WHAT-HIT tournament is a
      // green gradient, a "Golf" chip, a "Final" chip and a title — no champion,
      // no probability, nothing that happened. Since the arm above already
      // admits every tournament WITH golfers, this one only ever fired for the
      // case the card cannot render.
      //
      // Worth recording, because it is why this survived: native added its
      // matching arm in L2-224 as a deliberate PARITY fix ("web keeps a
      // golfer-less settled marquee; native dropped it"). It was accurate — web
      // did keep it — and parity was reached with a card that is equally empty
      // here. Agreement between two surfaces is not evidence either is right.
      return "empty_tournament";
    }
    case "concept": {
      const d = item.data as FeedConceptData;
      // #1935: WHAT-HIT admits the card only when it can NAME the result. The
      // "FINAL / see the recap" framing is not itself a result — a settled card
      // that cannot say what happened is the #1486 empty tile wearing a badge,
      // and `_resolve_concept_champion` returns nil for an ungradeable crown by
      // design, so this is reachable rather than theoretical.
      if (d.marquee_whathit === true) {
        const named = (d.winner ?? "").trim();
        const summary = (d.result_summary ?? "").trim();
        return named || summary ? null : "empty_concept";
      }
      // #1939: NOW extended to #1882's `leader`, and only because the other two
      // pieces landed in the same commit. The previous revision of this comment
      // refused the extension on the grounds that admitting the card without a
      // render branch "would produce exactly the probability-free tile the clause
      // above just closed" — that reasoning was right and is the reason the type
      // (`FeedConceptLeader`), both renderers (`ConceptCard`, `ConceptFeedCard`)
      // and this predicate move together. A classifier-only fix here would have
      // re-opened #1935 while closing #1939.
      //
      // Measured on production `5542f8c4` (identified, `limit=50`): 7 of 50 cards
      // were concepts, ALL unsettled, and ALL SEVEN carried a real leader —
      // Pogačar 0.751 (field 30), Joshua Van 0.5217, Anthony Hernandez 0.635.
      // Web was dropping 14% of the page while iOS rendered it. This is not a
      // card with nothing to predict (the #1486 class this gate exists for); it
      // is an answer the surface already had and declined to print.
      //
      // Order matches native exactly (`DiscoverViewModel.suppressionReason`):
      // the settled arm is FIRST so that "settled means settled" holds — a card
      // with a result leads with the result and never falls back to a
      // probability that is now history.
      // ux/1070 item 2: a card whose MAIN EVENT is a priced two-sided bout can
      // answer its own question with two names and two numbers, which is
      // strictly more than the one the leader arm admits on. Admitted here for
      // the same reason and under the same discipline: type, both renderers and
      // this predicate move together, so the card is never admitted to a
      // surface that would print it bare.
      if (_conceptBoutIsUsable(d.headline_bout)) return null;
      if (_conceptLeaderIsUsable(d.leader)) return null;
      return "empty_concept";
    }
    case "bundle": {
      // Recursion backstop — bundles are not expected to nest, but a malformed
      // deep chain must never blow the stack.
      if (depth > 3) return "empty_bundle";
      const d = item.data as FeedBundleData;
      if (
        d.kind === "roundup" &&
        d.roundup?.machinery_card?.form_id === "leader_bars" &&
        Array.isArray(d.roundup.machinery_card.rows) &&
        d.roundup.machinery_card.rows.length > 0
      ) {
        return null;
      }
      const members = d.items ?? [];
      const anyRenderable = members.some(
        (m) => feedItemSuppressionReason(m, now, depth + 1) === null,
      );
      return anyRenderable ? null : "empty_bundle";
    }
    default:
      return "unknown_type";
  }
}

/** Boolean convenience wrapper over {@link feedItemSuppressionReason}. */
export function feedItemHasRenderableContent(
  item: FeedItem,
  now: number = Date.now(),
): boolean {
  return feedItemSuppressionReason(item, now) === null;
}

/**
 * Collect the identity-free `{type, reason}` of every suppressed card in a list —
 * the input for suppression telemetry. Carries only the card type and the machine
 * reason (no ids, names, sessions, or market text).
 */
export function collectSuppressedEnvelopes(
  items: FeedItem[],
  now: number = Date.now(),
): { type: string; reason: string }[] {
  const out: { type: string; reason: string }[] = [];
  for (const item of items) {
    const reason = feedItemSuppressionReason(item, now);
    if (reason) out.push({ type: item?.type ?? "unknown", reason });
  }
  return out;
}

export function isTrending(item: FeedItem): boolean {
  if (item.type === "futures") {
    const m = (item.data as FeedFuturesData).top_outcomes?.[0]?.movement;
    return !!m && Math.abs(m) >= 0.05;
  }
  if (item.type === "event") {
    // #5766 — A SETTLED GAME IS NEVER TRENDING, AT ANY EI.
    //
    // The EI arm below had no status test, and EI is written for live AND
    // completed events (`_recent_marquee_final_ids` in `routes/feed.py` says so
    // in as many words). So a finished game with EI >= 70 wore the orange
    // present-tense flame over its own `Final` score.
    //
    // STRUCTURAL, NOT INCIDENTAL, which is why the guard belongs in the
    // predicate and not in the one card that showed it: the finished-marquee
    // arm (#4681 admission, #5100 placement, D118 = B) picks the finals it
    // seats on page one by EI RANK. The cards it seats are therefore, by
    // construction, the cards this arm calls trending. Measured on production
    // 2026-09-12 22:05Z: 16 trend badges on Discover page one, and the only two
    // on a card reading `Final` were the two seated finals, `ei.score` 100 and
    // 70 — the whole of the bus's "2 dead / 20".
    //
    // `eventIsSettled` rather than a second status list: it is the predicate
    // the caption chain already uses to pick the past tense, and this file's
    // own history is two predicates that agreed until they didn't.
    if (eventIsSettled(item)) return false;
    const ed = item.data as FeedEventData;
    return ed.status === "live" || (ed.ei?.score ?? 0) >= 70;
  }
  return false;
}

/** A settled game — the state whose caption must read in the past tense. */
function eventIsSettled(item: FeedItem): boolean {
  if (item?.type !== "event") return false;
  const status = (item.data as FeedEventData)?.status;
  return status === "completed" || status === "closed";
}

/** First candidate carrying actual text, trimmed; `""` if none.
 *
 * #4265. `||` already treats `""` as absent, which is most of why web was the
 * client that behaved — but it does NOT treat `"   "` as absent, and a caption
 * of spaces reserves a line the reader sees as blank. Both clients trim before
 * deciding; the Swift twin is `DiscoverCaption.firstMeaningful`. */
function firstMeaningful(candidates: (string | null | undefined)[]): string {
  for (const candidate of candidates) {
    const trimmed = (candidate ?? "").trim();
    if (trimmed) return trimmed;
  }
  return "";
}

/** The backend's word-boundary truncation mark, as `_short_market_name` writes
 *  it: a run of text followed by `...` (never a single `…` glyph).
 *
 *  #8151 — THE LOOKAHEAD USED TO BE `(?=\s|$)`, WHICH THE BACKEND'S OWN REASON
 *  TEMPLATE CANNOT SATISFY. `generate_futures_reason` composes `f"{title}:
 *  {context}"`, so on a truncated title the mark is followed by a COLON and
 *  never by a space:
 *
 *      Will Tatyana Ali be eliminated in week 2 of Dancing...: 38% chance, …
 *
 *  `stripCardTitleHead` therefore returned that whole string unchanged — the
 *  card saying its own heading back to it, which is the defect #6903 closed for
 *  the un-truncated shape and left open here for want of one character class.
 *  The class below is the same one the `rest` slice already trims after the cut,
 *  so the two ends of that function now agree on what a separator is. */
const TRUNCATED_HEAD_RE = /^(.{12,}?)\.\.\.(?=[\s:,;–—-]|$)/;

/**
 * Drop a leading restatement of the card's own heading.
 *
 * #6903. `generate_futures_headline` substitutes the MARKET NAME for the subject
 * whenever the mover's own label cannot stand alone — a bare number, a month-day
 * such as `October 31`, `Yes`/`No` (`_weak_outcome_label`):
 *
 *     "Ren Zhengfei public appearance odds up 53.5 points"
 *     "Velo Point of Sale Growth in September resolves within a month"
 *
 * That substitution is right for a BUNDLE MEMBER ROW, which prints `headline` and
 * nothing else. On a card that prints `data.name` as its heading one line above it
 * is a sentence the reader has just read, and it is at the FRONT — so on a
 * `truncate`d badge the restatement is the part that survives and the movement the
 * string exists to deliver is the part that falls off ("Ren Zhengfei public
 * appearanc…", measured on production /categories/tech 2026-09-18 08:20Z; 14 of 244
 * served futures cards carry the shape, 7 of them with `resolves within a month` as
 * their whole payload behind the title).
 *
 * #6560 fixed the `reason`-shaped half of this class and measured `headline`
 * restating the name 0 of 27 — on 27 cards that happened to carry no weak-label
 * template. This is the residual, and it is the same DELETION `stripMarketNameTail`
 * already performs on the other end of the sentence (UX-1052): no copy is minted
 * here, only a clause the reader has already read is removed (ruling 003).
 */
export function stripCardTitleHead(
  text: string | null | undefined,
  marketName?: string | null,
): string {
  const raw = (text ?? "").trim();
  // The heading prints without its trailing `?`, and so does `_short_market_name`.
  const name = (marketName ?? "").trim().replace(/\s*\?\s*$/, "");
  if (!raw || !name) return raw;

  let cut = -1;
  if (raw.toLowerCase().startsWith(name.toLowerCase())) {
    cut = name.length;
  } else {
    const truncated = raw.match(TRUNCATED_HEAD_RE);
    // Only a head that is genuinely a PREFIX of this card's name — never any
    // sentence that happens to contain an ellipsis.
    if (truncated && name.toLowerCase().startsWith(truncated[1].trim().toLowerCase())) {
      cut = truncated[0].length;
    }
  }
  if (cut < 0) return raw;

  // `?` IS A SEPARATOR HERE, AND ONLY HERE (#2096's residual). `name` is matched
  // with its trailing `?` already removed — the heading prints without one — so a
  // backend string that spliced the title WITH its mark leaves that mark as the
  // first character of `rest`, where the capitalisation below promotes it to the
  // first character of the sentence the reader reads:
  //
  //     backend  "Saudi Arabia military action against Yemen? resolves within a month"
  //     heading  "Saudi Arabia military action against Yemen?"
  //     printed  "? resolves within a month"
  //
  // Photographed at 390px on production /categories/geopolitics 2026-09-22.
  // `feed_reasons._market_name_as_subject` is the real repair and removes the
  // mark at the source; this is the belt, because the cut is only ever one
  // character from the title the reader has already read, so a `?` in this exact
  // position is always that title's own punctuation and never a word of copy.
  // Still a pure DELETION (ruling 003) — it can shorten this string and can
  // never mint one.
  const rest = raw.slice(cut).replace(/^[\s:,;?–—-]+/, "");
  // Nothing but the heading: the caller falls through to its next candidate
  // rather than printing an empty badge or a blank caption line.
  if (!rest) return "";
  return rest.charAt(0).toUpperCase() + rest.slice(1);
}

/** The resolution-window clauses `feed_reasons.py` composes, and only those.
 *
 *  Four windows (`resolving_soon_1d/2d/7d/30d`) in two tenses: the leader-clause
 *  ladder writes `resolves`, the headline templates write `resolving`. Nothing
 *  else is listed, because this expression only ever DELETES, and a pattern
 *  wider than the copy the backend actually emits would delete a sentence
 *  nobody wrote. */
const RESOLUTION_WINDOW = String.raw`resolv(?:es|ing) within (?:a day|two days|a week|a month)`;
/** `"Resolves within a month"` — the whole caption is the clause. */
const WINDOW_ONLY_RE = new RegExp(`^(?:${RESOLUTION_WINDOW})\\.?$`, "i");
/** `"Na Rin An leads at 32%; resolves within a week"` — and the `,` twin. */
const WINDOW_TAIL_RE = new RegExp(`\\s*[;,]\\s*(?:${RESOLUTION_WINDOW})\\.?\\s*$`, "i");
/** `"… resolving within a day, {clause}"` once the heading is subtracted. */
const WINDOW_HEAD_RE = new RegExp(`^(?:${RESOLUTION_WINDOW})\\s*,\\s*`, "i");

/**
 * Drop a resolution-window clause the card's own eyebrow already states exactly.
 *
 * #7872. The eyebrow and the caption are two renderings of ONE field. The
 * eyebrow is `resolvesLabel(data.resolution_date)`; the caption's trailing
 * clause is `feed_reasons.py`'s `resolving_soon_*` rung, keyed off the same
 * date. So the card says one fact twice, once exactly and once vaguely:
 *
 *     Resolves Oct 10, 2026                                     ← eyebrow
 *     Sudan's Emergency Response Rooms leads; resolves within a month
 *
 * The vague half is never the better half — in all three shapes the eyebrow is
 * strictly more precise about the same field ("Closes in 5h" over "resolves
 * within a day") — and it costs the caption's second clause, the one line the
 * card has for a why-now. Measured on production `GET /api/feed?limit=200`
 * 2026-09-21 23:15Z: 31 of 91 served futures cards carry the shape, and one of
 * them (`S&P 500 (SPY) closes above ___ on September 22?`) has NOTHING else in
 * its caption — "Resolves within a day" under "Closes in 21h" was the whole
 * line, and with the clause gone the chain falls through to "Big odds
 * movement", a sentence the reader cannot get from the eyebrow.
 *
 * THE GATE IS THE CALLER'S, NOT THIS MODULE'S, and that is the whole care in
 * this change. `resolution_date` being present does NOT mean the reader can see
 * it: `FuturesCompactRow` — the group/bundle member row — prints this caption
 * and no eyebrow at all, and its own comment quotes `Core CPI YoY - September
 * 2026 · 2.4% · Resolves within a month`, where the clause is the row's ONLY
 * statement of when. Reading the date here and inferring the eyebrow would
 * delete it. So the caller passes the string it actually renders, and a caller
 * that renders none passes nothing and keeps every word.
 *
 * A DELETION, NOT A REWRITE (ruling 003) — the same subtraction
 * `stripCardTitleHead` performs on the other end of the sentence. No copy is
 * minted: every remaining word is a word the backend served. And when the
 * clause was the entire candidate this returns `""`, so the chain moves to the
 * next door rather than printing a blank line — which is why the count of cards
 * this SILENCES is 0 of 91 and not 1.
 */
export function stripResolutionWindowClause(
  text: string | null | undefined,
  resolutionLabel: string | null | undefined,
): string {
  const raw = (text ?? "").trim();
  // No eyebrow, no duplication: the clause is the reader's only timing signal.
  if (!raw || !(resolutionLabel ?? "").trim()) return raw;
  if (WINDOW_ONLY_RE.test(raw)) return "";
  const rest = raw.replace(WINDOW_TAIL_RE, "").replace(WINDOW_HEAD_RE, "").trim();
  if (!rest) return "";
  return rest.charAt(0).toUpperCase() + rest.slice(1);
}

/**
 * Drop a `{pct}% chance` clause when the card's own hero already prints `{pct}`.
 *
 * #8151, and the same subtraction as #7872 one field over: the hero and the
 * caption are two renderings of ONE number. Production 2026-09-23 01:5xZ, 390px
 * (`artifacts-discover/d426/hero-06.png`):
 *
 *     18%   ↓ 52.0 pts                                  ← hero, 48pt
 *     Will Netflix, Inc. (NFLX) hit (HIGH) $75 …?
 *     Down 52 points today — now 18% chance             ← caption
 *
 * THIS IS #4056's OWN RULING, APPLIED TO THE CLAUSE IT LEFT BEHIND.
 * `binary_card_copy` builds `answer = f"{pct}% chance"` once and glues it onto
 * four of its five rungs. #4056 deleted the fifth — the one where `answer` was
 * the WHOLE caption — and its comment is still in `feed_reasons.py`: *"a bare
 * '42% chance' above a 42% hero IS the empty case, wearing text."* The clause
 * form is the residual: 28 of 89 served futures captions, and 5 of the 7 hero
 * cards a reader meets on page one.
 *
 * BUILT FROM THE HERO STRING, NOT FROM A PERCENT PATTERN. The expressions are
 * composed out of the very characters the caller says it rendered, so this can
 * only ever delete a number the reader is already looking at. A caption stating
 * a DIFFERENT percent than the hero is left alone — that is two numbers on one
 * card, which is a defect to report and never one to hide by deletion. The same
 * property makes the `<1%` / `>99%` heroes a deliberate no-op: `_display_pct`
 * returns an int, so the caption says `0% chance` under a `<1%` hero, the
 * strings differ, and nothing is removed.
 *
 * THE GATE IS THE CALLER'S, exactly as `stripResolutionWindowClause` records.
 * Only two of `FuturesCard`'s four `<article>` roots render `pctDisplay`; the
 * heatmap and leaderboard roots print no hero, so for them the caption is the
 * reader's only statement of the number and they pass nothing.
 *
 * NARROWER THAN THE RESTATEMENT IT COULD CATCH, on purpose:
 *  - `"Democratic Party leads at 66%"` under a `66%` hero is UNTOUCHED. The hero
 *    is a bare number with no subject, so `Democratic Party` is the only thing
 *    saying which side owns the 66 — stripping it re-creates #8127.
 *  - `"{pct}% chance by {date}"` (#6470's deadline level) is untouched: the
 *    remainder would be a bare `"By December 31"`, and the date is the eyebrow's
 *    field, not this one. 0 of 89 carried that shape today, so it is out of
 *    scope rather than unmeasured-and-ignored.
 *
 * A DELETION, NOT A REWRITE (ruling 003). Every remaining word is a word the
 * backend served, and when the clause was the entire candidate this returns `""`
 * so the chain moves to its next door rather than printing a blank line.
 */
export function stripHeroProbabilityRestatement(
  text: string | null | undefined,
  heroPercent: string | null | undefined,
): string {
  const raw = (text ?? "").trim();
  // No hero on screen, no duplication: the caption is the only number there is.
  const hero = (heroPercent ?? "").trim();
  if (!raw || !hero) return raw;
  const answer = `${hero} chance`.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // `"38% chance"` — the whole caption, which is what #7872's window strip
  // leaves behind on the two `resolving_soon_*` rungs.
  if (new RegExp(`^${answer}\\.?$`, "i").test(raw)) return "";
  const rest = raw
    // `"Down 52 points today — now 18% chance"` (`feed_reasons.py:1119, :1154`)
    .replace(new RegExp(`\\s*—\\s*now ${answer}\\.?\\s*$`, "i"), "")
    // `"68% chance, up 53 points since Apr 29"` (`feed_reasons.py:1152`)
    .replace(new RegExp(`^${answer}\\s*,\\s*`, "i"), "")
    .trim();
  if (!rest) return "";
  return rest.charAt(0).toUpperCase() + rest.slice(1);
}

function futuresProbabilityWasWithdrawn(data: FeedFuturesData): boolean {
  return data.status === "open" && data.field_price_coverage_incomplete === true;
}

/**
 * @param resolutionLabel the resolution eyebrow THIS CALLER RENDERS, verbatim
 *   (`resolvesLabel(data.resolution_date)`), or nothing if it renders none.
 *   Futures only, and it can only ever subtract — see
 *   `stripResolutionWindowClause` for why the caller has to be the one to say.
 * @param heroPercent the hero probability THIS CALLER RENDERS, verbatim
 *   (`pctDisplay`), or nothing if it renders none. Same contract, same reason —
 *   see `stripHeroProbabilityRestatement` (#8151).
 */
export function feedContextSnippet(
  item: FeedItem,
  resolutionLabel?: string | null,
  heroPercent?: string | null,
): string {
  if (item.type === "futures") {
    // #4265 — ONE chain with iOS (`DiscoverCaption.feedCaption`), graded
    // against `fixtures/discover/caption-chain-record-2026-09-09.json`.
    //
    // `headline` above `reason` because on real strings `reason` restates the
    // market name the card already prints as its heading — "Los Angeles
    // Dodgers (31%) leads MLB World Series Winner" under a title that reads
    // "MLB World Series Winner" — while `headline` is "Los Angeles Dodgers
    // leads at 31%". The UX-P045 promotion below is a SETTLED-EVENT rule
    // (`headline` is a bucket label there) and deliberately does not carry.
    //
    // #6903 — and each candidate loses a leading restatement of that same
    // heading before it is considered, so a candidate that is NOTHING but the
    // heading no longer wins the chain over one that says something.
    const data = item.data as FeedFuturesData;
    if (futuresProbabilityWasWithdrawn(data)) return ATLAS_STATE_COPY.noRecentPrice;
    // The heading is an ARGUMENT here, never a candidate: it is what the card
    // already prints, so it can only ever be subtracted. Hoisted to a local so
    // the four doors below stay the four doors — `test_silent_first_page_cards_
    // yield_the_slot_4695` reads this array literal to keep the backend silence
    // predicate and this chain from drifting apart, and a bare `data.name`
    // inside it would read as a fifth door.
    const heading = data.name;
    // #7872 — the second subtraction, hoisted for exactly the reason `heading`
    // is: it is what the card already prints, so it can only be taken away.
    // #8151 adds the third, the card's own hero number, on the same contract.
    // All three live OUTSIDE the array literal so the four doors stay the four
    // doors the backend guard counts.
    //
    // ORDER: the hero strip runs LAST, on text the other two have already cut
    // down. That is what makes `"38% chance, resolving within a day"` reach ""
    // rather than stopping at a bare `"38% chance"` — #7872's tail strip leaves
    // exactly the string #4056 ruled was the empty case, and this is the pass
    // that sees it. (The reverse order also terminates at ""; this one states
    // the dependency instead of relying on both paths agreeing.)
    const strip = (candidate: string | null | undefined): string =>
      stripHeroProbabilityRestatement(
        stripResolutionWindowClause(
          stripCardTitleHead(candidate, heading),
          resolutionLabel,
        ),
        heroPercent,
      );
    return firstMeaningful([
      strip(item.context_summary),
      strip(item.headline),
      strip(item.reason),
      strip(data.hook_description),
    ]);
  }
  if (item.context_summary) return item.context_summary;
  // UX-P045 — on a SETTLED event card, prefer `reason` over `headline`.
  //
  // `headline` is a BUCKET LABEL tensed for a live market; `reason` is the
  // specific sentence the backend already wrote for the settled state. Measured
  // 2026-08-10, five of fifteen finished games were captioned "Line moving" —
  // present progressive, over a game that ended 13-19 hours earlier — while the
  // wire carried "San Diego Padres odds shifted 49% during the game" in `reason`
  // and this `||` chain threw it away (`context_summary` was null on 15 of 15).
  //
  // This is a preference order, not an inference: both strings come from the
  // backend and neither is derived here (ruling 003). Unsettled cards are
  // untouched.
  if (eventIsSettled(item)) return item.reason || item.headline || "";
  return item.headline || item.reason || "";
}

/** Words for the overlap test: lowercase, punctuation stripped.
 *
 * UX-1052 item 4. Splitting on whitespace alone made "opening;" and "opening"
 * different words, which is how the iPhone-18 card came to print its own
 * clause twice — see `feedExpandedContext`. */
function contextWords(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}%.$-]+/gu, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

/** Split copy into the clauses a reader hears as separate statements. */
function contextClauses(text: string): string[] {
  return text
    .split(/\s*[;—]\s*|(?<=[.!?])\s+/)
    .map((c) => c.trim())
    .filter(Boolean);
}

/** Fraction of `candidate`'s words that already appear in `known`. */
function overlapRatio(candidate: string[], known: Set<string>): number {
  if (candidate.length === 0) return 1;
  return candidate.filter((w) => known.has(w)).length / candidate.length;
}

/**
 * Strip a trailing " in <market name>" tail.
 *
 * UX-1052 item 4: `generate_futures_reason` ends with the market name ("…
 * moved down 30.5 points from opening in When will Apple release the iPhone
 * 18?"), which the card already prints as its heading two lines above. On the
 * overlap test that tail is a wall of words the snippet does not contain, so it
 * dragged the ratio under the threshold and admitted a clause the reader had
 * just read. Removing it makes the comparison about the CLAIM.
 */
function stripMarketNameTail(text: string, marketName?: string | null): string {
  const name = (marketName ?? "").trim();
  if (!name) return text;
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return text.replace(new RegExp(`\\s+in\\s+${escaped}\\s*[.?!]?\\s*$`, "i"), "").trim();
}

/**
 * The full context for "See more" — a superset of the snippet, never a repeat
 * of it.
 *
 * UX-1052 item 4. Alex, on the "When will Apple release the iPhone 18?" card:
 * "a sentence that says the same thing twice" —
 *
 *     "Before October down 30.5 points from opening; Before 2027 leads at 15%
 *      — Before October moved down 30.5 points from opening in When will…"
 *
 * Both halves came from here. The old test compared the candidate against a
 * whitespace-split bag of the WHOLE snippet, which failed twice over: the
 * snippet's "opening;" never matched the candidate's "opening", and the
 * candidate's trailing market name contributed a dozen unmatched words that
 * pushed the ratio below the 70% bar on its own.
 *
 * Now the comparison is clause-wise and punctuation-blind, and the market-name
 * tail is dropped first. Alex's rule for this queue: **one sentence that never
 * repeats a clause.** The 0.7 bar is unchanged — this is a better duplicate
 * detector, not a stricter one.
 */
export function feedExpandedContext(item: FeedItem): string {
  const snippet = feedContextSnippet(item);
  const candidates: string[] = [];

  let marketName: string | null = null;
  if (item.type === "futures") {
    const data = item.data as FeedFuturesData;
    if (futuresProbabilityWasWithdrawn(data)) return "";
    marketName = data.name ?? null;
    if (data.hook_description) candidates.push(data.hook_description);
  }
  if (item.reason) candidates.push(item.reason);

  // #8091 — THE BUCKET LABEL IS A CLAUSE THE READER HAS ALREADY READ, EVEN WHEN
  // THE SNIPPET NO LONGER SPELLS IT.
  //
  // This test asks "does the candidate repeat the snippet?", and until #6567
  // that was the whole question: an unsettled game card's snippet WAS the bucket
  // label ("Close matchup"), so `reason` — "Starting soon — close matchup" — lost
  // its second clause here and the card correctly offered no "See more".
  //
  // #6567 replaced that snippet with the two seasons ("TOR 77-80 · BAL 76-81")
  // on the thesis, which shipped, that the bucket label is the probability bar
  // restated as prose. The label stopped appearing in the snippet, so it stopped
  // being detected as a repeat, so the expanded context began re-admitting the
  // exact sentence #6567 removed — measured on production 2026-09-22 21:4xZ,
  // where every pregame card grew a "See more" that opened to
  // "TOR 77-80 · BAL 76-81 — Starting soon — close matchup".
  //
  // So the comparison set is what the reader has ALREADY SEEN, which is the
  // snippet plus the bucket the bar draws — not the snippet's text alone. Read
  // off `highlight.label` rather than matched against a hardcoded "close
  // matchup": the label is served (`test_the_highlight_label_is_byte_identical_
  // so_the_rank_cannot_move` keeps it that way) and it is the same string the
  // backend caption pass consumed, so the two halves cannot drift apart.
  const alreadyRead = [snippet];
  if (item.type === "event") {
    const label = ((item.data as FeedEventData)?.highlight?.label ?? "").trim();
    if (label) alreadyRead.push(label);
  }

  const snippetClauses = alreadyRead.flatMap(contextClauses).map(contextWords);
  const snippetWordSet = new Set(snippetClauses.flat());

  const extras = candidates
    .map((c) => stripMarketNameTail(c, marketName))
    .filter((c) => {
      if (c.trim().length <= 10) return false;
      // Every clause of the candidate must add something. A candidate whose
      // opening clause merely restates one the reader has already seen is a
      // repeat, however much new text trails behind it.
      return contextClauses(c).every((clause) => {
        const words = contextWords(clause);
        if (words.length === 0) return false;
        if (overlapRatio(words, snippetWordSet) >= 0.7) return false;
        return snippetClauses.every((sc) => {
          const known = new Set(sc);
          return (
            overlapRatio(words, known) < 0.7 &&
            overlapRatio(sc, new Set(words)) < 0.7
          );
        });
      });
    });

  if (extras.length > 0) {
    return snippet + " — " + extras[0];
  }
  return snippet;
}

export const CONTEXT_PREVIEW_CHARS = 145;

export function sentencePreview(text: string, maxChars = CONTEXT_PREVIEW_CHARS): string {
  const trimmed = text.trim().replace(/\s+/g, " ");
  if (trimmed.length <= maxChars) return trimmed;
  const sentenceEnd = trimmed.slice(0, maxChars + 1).search(/[.!?]\s/);
  if (sentenceEnd >= 64) return trimmed.slice(0, sentenceEnd + 1);
  const cut = trimmed.slice(0, maxChars);
  const wordBoundary = cut.lastIndexOf(" ");
  // A shorter limit (#14341) still ends on a whole word: "18%" must never read "1...".
  const earliest = Math.min(80, maxChars * 0.6);
  return `${cut.slice(0, wordBoundary > earliest ? wordBoundary : maxChars).trim()}...`;
}

export function getSessionId(): string {
  if (typeof window === "undefined") return "";
  let id = localStorage.getItem("bainluck_session_id");
  if (!id) {
    id = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
    localStorage.setItem("bainluck_session_id", id);
  }
  return id;
}

export function generateThreshold(actualProb: number): number {
  const minGap = 0.10;
  // Randomly go higher or lower, at least 10% away
  const goHigher = Math.random() > 0.5;
  const offset = minGap + Math.random() * 0.15; // 10-25% away
  let threshold = goHigher ? actualProb + offset : actualProb - offset;
  // Clamp to 5%-95% range
  threshold = Math.max(0.05, Math.min(0.95, threshold));
  // Ensure still at least 10% away after clamping
  if (Math.abs(threshold - actualProb) < minGap) {
    threshold = actualProb > 0.5 ? actualProb - offset : actualProb + offset;
    threshold = Math.max(0.05, Math.min(0.95, threshold));
  }
  return Math.round(threshold * 100);
}

const OUTCOME_NAME_BUDGET = 22;

/** Nobiliary and patronymic particles, which are part of a name but are never
 *  initialised. `Botic Van de Zandschulp` reads `B. Van de Zandschulp`, never
 *  `B. V. d. Zandschulp`. */
const NAME_PARTICLES = new Set([
  "de", "del", "della", "der", "den", "di", "do", "dos", "du", "da", "das",
  "la", "le", "van", "von", "bin", "ibn", "al", "y",
]);

const NAME_SUFFIXES = new Set(["Jr.", "Jr", "Sr.", "Sr", "II", "III", "IV", "V"]);

const isNameParticle = (part: string) => NAME_PARTICLES.has(part.toLowerCase());

/**
 * Is this label a PERSON'S NAME, and therefore safe to initialise?
 *
 * Initialising throws away every token but the last, so it is only ever
 * readable when the last token is a surname. The test is deliberately strict:
 * two or three capitalised words (particles don't count toward the total and
 * may never lead), and nothing that marks the string as a matchup, a title or
 * a phrase — a digit, a colon, a bracket, a dash, or any lowercase word that
 * is not a particle. `vs`, `with`, `of`, `by` and `to` all fail on that last
 * clause, which is what keeps matchups and show titles out.
 */
function looksLikePersonName(parts: string[]): boolean {
  const named = parts.filter((part) => !isNameParticle(part));
  if (named.length < 2 || named.length > 3) return false;
  return parts.every((part, index) => {
    if (isNameParticle(part)) return index > 0;
    return /^\p{Lu}/u.test(part) && !/[\d:()[\]{}–—/&,+]/u.test(part);
  });
}

/**
 * UX-P263 (#2561) — this is a person-name abbreviator, and it used to run on
 * every label longer than 22 characters.
 *
 * `Tampa Bay vs Los Angeles D` came out as `T. B. v. L. A. D` — it initialised
 * the separator itself — and `Spider-Man: Brand New Day` as `S. B. N. Day`.
 * Replayed over a live `GET /api/feed` capture, master abbreviated 19 of the
 * 231 distribution labels on screen and only 3 of those 19 were people; the
 * rest were matchups, show titles, party names and date phrases like
 * `No release by September 30` -> `N. r. b. S. 30`.
 *
 * So initialising is now opt-in. A label earns it by reading as a person's
 * name; everything else keeps its words and is clipped at the real pixel
 * boundary by the `truncate` on the span that renders it. That span has always
 * carried the untouched string as its `title`, so nothing is lost either way.
 *
 * Within the person branch, given names are initialised from the left ONE AT A
 * TIME and stop as soon as the label fits, rather than all at once. That is
 * what keeps `B. Van de Zandschulp` and `L. I. Lula da Silva` intact.
 */
export function compactOutcomeName(name: string): string {
  const trimmed = name.trim().replace(/\s+/g, " ");
  if (trimmed.length <= OUTCOME_NAME_BUDGET) return trimmed;

  const parts = trimmed.split(" ").filter(Boolean);
  if (parts.length < 2) return trimmed;

  const suffix = NAME_SUFFIXES.has(parts[parts.length - 1]) ? ` ${parts.pop()}` : "";
  if (!looksLikePersonName(parts)) return trimmed;

  for (let take = 1; take < parts.length; take += 1) {
    const head = parts
      .slice(0, take)
      .map((part) => (isNameParticle(part) ? part : `${part[0]}.`))
      .join(" ");
    const candidate = `${head} ${parts.slice(take).join(" ")}${suffix}`.trim();
    if (candidate.length <= OUTCOME_NAME_BUDGET || take === parts.length - 1) {
      return candidate;
    }
  }

  return `${parts.join(" ")}${suffix}`.trim();
}

/**
 * May this feed item be put to the reader as a "higher or lower?" question?
 *
 * #5763. TWO call sites in `app/discover/page.tsx` decide independently who
 * gets a `GuessCard` — `isGuessSlot` (every fifth card in the feed) and
 * `challengeItems` (the daily challenge's five questions) — and they did not
 * agree. `challengeItems` required a probability to exist; `isGuessSlot`
 * required only `type === "futures" || type === "event"`. Neither asked whether
 * the game had already been played.
 *
 * MEASURED ON PRODUCTION 2026-09-12. Discover page one served Pittsburgh
 * Pirates @ Chicago Cubs `completed`, final 4-3, at DOM index 9 — `(9 + 1) % 5
 * === 0`, so the feed asked a reader to guess whether the Cubs' chance was
 * "higher or lower than 68%" on a game that had finished 75 minutes earlier,
 * with no score and no FINAL badge on the card. The grading number is worse
 * than the question: `current_odds.home_probability` was 0.921, an in-game
 * reading frozen at the whistle, while the true settled answer is 100% — so the
 * reader is marked wrong against a number that stopped being true.
 *
 * A LATENT BUG THAT #4681 MADE REACHABLE, NOT A REASON TO REVERT #4681. Before
 * the finished-marquee arm seated finals on page one, a `completed` event could
 * not land in the first twenty cards, so the missing status test cost nothing.
 * The negative specimen confirms the mechanism rather than the coincidence:
 * Elche CF @ Athletic Bilbao, also `completed`, sat at index 10 and correctly
 * rendered as a FINAL card.
 *
 * Two conditions, one predicate, both call sites:
 *
 * * **Not settled.** `eventIsSettled` — the module's own past-tense predicate —
 *   rather than a third copy of the status list.
 * * **Has the number it will grade against.** `challengeItems` already demanded
 *   this and `isGuessSlot` did not; adopting it at both sites is the point of
 *   writing this once. Without it the card falls back to `actualProb ?? 0` and
 *   asks a question whose answer is 0%.
 *
 * FUTURES ARE DELIBERATELY UNCHANGED beyond the probability test they already
 * had. Every futures row on the page is served `open`, so a settled-futures arm
 * here would be a branch with no specimen behind it; the day one is measured it
 * belongs in this function, next to the event arm.
 */
export function feedItemCanBeGuessed(item: FeedItem | null | undefined): boolean {
  if (!item) return false;
  if (item.type === "futures") {
    return (item.data as FeedFuturesData)?.top_outcomes?.[0]?.probability != null;
  }
  if (item.type === "event") {
    if (eventIsSettled(item)) return false;
    const event = item.data as FeedEventData | null | undefined;
    return event != null && !isStoredOpeningChance(event) && event.current_odds?.home_probability != null;
  }
  return false;
}

// #8277 — THE PRE-GAME SLOT BETWEEN THE CRESTS NEVER COUNTS PAST ZERO. It used to
// be `Math.round(diffH * 60)m` with no floor, so the last 30 seconds printed `0m`
// and every minute after the scheduled start — until the server flips the event
// to live (poll lag, a rain delay, a late kickoff) — printed `-3m`, `-45m`, and a
// game delayed two hours read `-120m`. A scheduled start is not proof the game
// began (Alex, 9/14), so the slot does not say "Started": once the time passes it
// shows the scheduled time of day, which stays true however long the wait.
export function pregameSlotLabel(commenceTime: string, nowMs: number = Date.now()): string {
  const d = new Date(commenceTime);
  const ms = d.getTime();
  if (Number.isNaN(ms)) return "";
  const diffH = (ms - nowMs) / 36e5;
  if (diffH <= 0) return withReaderZone(d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }), d);
  if (diffH < 1) return `${Math.max(1, Math.ceil(diffH * 60))}m`;
  if (diffH < 24) return `${Math.round(diffH)}h`;
  if (diffH < 48) return "Tomorrow";
  return d.toLocaleDateString("en-US", { weekday: "short" });
}
