// #999 Event Concept Pages (slice 1) — pure display helpers for /event/[key].
// Extracted so the rendering logic is unit-tested without mounting the page.
// D1 binds: probabilities only, never odds.

import { renderedOutcomeRowPercents } from "./renderedPercent";
import { isSettlementPoint, splitSettlementPoints } from "./chartSettlementPoints";
import { espnTeamLogoByName } from "./images";
import { withReaderZone } from "@/lib/readerClock";
import type {
  CompetitionEdition,
  EventConceptCompetitor,
  EventConceptChild,
  EventConceptResponse,
  FeedConceptData,
  FuturesOutcomeHistory,
} from "./types";

/**
 * The phase chip's text, or `null` when the payload makes no phase claim.
 *
 * #3673 — WHY THERE IS A NULL ARM. This was a three-case switch with a
 * `default` that answered **Upcoming**, so every value that was not `live` or
 * `settled` — including the deliberate `unknown` that `tennis_status` emits
 * when it has no start signal, and including an empty string — printed a
 * confident claim about a tournament's phase. That is CERT-519's finding, one
 * level down: the hub rail had already been blocked for rendering a
 * no-evidence state as UPCOMING, `HubStatusPill` was taught to withhold the
 * label, and the concept header — the flagship page during a slam — never got
 * the equivalent.
 *
 * Doctrine 1: could-not-check never renders as nothing-to-report. A caller that
 * gets `null` renders no chip at all, which is the only honest rendering of
 * "we do not know". The three real phases are unchanged, so a genuinely
 * upcoming tournament still says Upcoming and a settled one still says Settled.
 */
export function statusLabel(status: string): string | null {
  switch (status) {
    case "live":
      return "Live";
    case "settled":
      return "Settled";
    case "upcoming":
      return "Upcoming";
    default:
      return null;
  }
}

/**
 * UX-1052 item 1 — the sport glyph beside a concept card's domain label.
 *
 * The card printed a hardcoded 🥊 next to whatever `domain` said, so /sports
 * Live Now read "Vuelta a España 2026 · 🥊 CYCLING" (Alex, 2026-09-03 shop).
 * Every registered adapter domain gets its own glyph here; an unregistered
 * domain gets NO glyph rather than a wrong one — the same discipline as the
 * ladder rungs in this queue: a thing that cannot be labelled is not rendered.
 *
 * Keys are the `domain` values the concept adapters emit
 * (`backend/app/utils/event_*.py`: soccer, cycling, election, f1, golf,
 * tennis, awards) plus the aliases the feed classifier can hand us.
 */
const DOMAIN_EMOJI: Record<string, string> = {
  awards: "🏆",
  baseball: "⚾",
  basketball: "🏀",
  boxing: "🥊",
  cricket: "🏏",
  cycling: "🚴",
  election: "🗳",
  f1: "🏎",
  football: "🏈",
  golf: "⛳",
  hockey: "🏒",
  mma: "🥋",
  motorsports: "🏎",
  olympics: "🏅",
  soccer: "⚽",
  tennis: "🎾",
};

/**
 * The glyph for a concept domain, or null when we have none.
 *
 * Callers MUST render nothing when this is null. Returning a generic fallback
 * would reproduce the defect in a quieter register — a glyph that is merely
 * unrelated instead of actively wrong.
 */
export function conceptDomainEmoji(domain?: string | null): string | null {
  if (!domain) return null;
  return DOMAIN_EMOJI[domain.trim().toLowerCase()] ?? null;
}

/** L2-147: domains whose winner-field / named-field rows are individual PEOPLE, so
 *  a Wikipedia headshot is meaningful (the leaderboard already opts golf in; this
 *  extends the same signal to the props section). Team/region/numeric fields are
 *  excluded — no headshot for "United States" or "Under 63.5". */
const PERSON_FIELD_DOMAINS = new Set(["golf", "mma", "boxing", "tennis", "cycling"]);

/** True when a domain's competitors are individual people (headshot-worthy). */
export function isPersonFieldDomain(domain?: string | null): boolean {
  return domain != null && PERSON_FIELD_DOMAINS.has(domain.toLowerCase());
}

/**
 * UX-P032 (#1600) — is this string plausibly a PERSON'S NAME, as opposed to a
 * market outcome label?
 *
 * The domain gate above is necessary but not sufficient, and the gap is exactly
 * what the comment on `PERSON_FIELD_DOMAINS` already promised and the code never
 * delivered: "no headshot for 'United States' or 'Under 63.5'". Tennis IS a
 * person-field domain, so `isPersonFieldDomain` returns true — and the avatar is
 * then rendered for every OUTCOME name on the page, which on a prop row is
 * `Over 16.5 games`, `Adrian Mannarino -1.5 games`, `Under`, `No`.
 *
 * Each of those became a Wikipedia lookup. A single tennis draw fired ~600 of
 * them (browser-audit 31323268137), and none could ever resolve — they are not
 * article titles and never will be. Domain-level gating asks "could a row here be
 * a person?"; this asks "is THIS row a person?", which is the question the lookup
 * actually depends on.
 *
 * Deliberately conservative in the direction of REJECTING. A missed headshot is
 * an initials circle nobody notices; a wrong lookup is a doomed network request
 * that costs the user and hammers a third party. Only applied where we are
 * already claiming the row is a person — it is NOT a general entity filter, and
 * must not be used on award nominees or film titles, where digits and colons are
 * ordinary ("Blade Runner 2049", "Mission: Impossible").
 */
/**
 * Words that mark a market OUTCOME rather than a competitor. A person's name
 * essentially never contains one, and every entry here was observed as a real
 * lookup title on the tennis draw or is the direct analogue on another
 * person-field domain (MMA method-of-victory outcomes are literally "Decision",
 * "Submission", "KO/TKO" — the same defect wearing a different sport).
 *
 * Matched as whole tokens, never as prefixes: "over" must not reject "Overton".
 */
const MARKET_OUTCOME_TOKENS = new Set([
  // binary / threshold
  "over", "under", "yes", "no", "draw", "tie", "any", "either", "neither",
  "o", "u",
  // scoring units
  "game", "games", "set", "sets", "point", "points", "ace", "aces", "break",
  "breaks", "tiebreak", "tiebreaker", "total", "totals", "spread", "handicap",
  // match-state outcomes
  "match", "matches", "completed", "retired", "walkover", "abandoned",
  "cancelled", "canceled", "postponed", "suspended",
  // combat / generic result outcomes
  "decision", "submission", "knockout", "ko", "tko", "round", "rounds",
  "winner", "win", "wins", "loss", "losses", "field", "other",
]);

export function isLikelyPersonName(name?: string | null): boolean {
  if (!name) return false;
  const trimmed = name.trim();
  if (!trimmed) return false;

  // A person's name carries no digits. This single rule retires the whole
  // handicap/threshold family: "-1.5 games", "Over 16.5", "Under 63.5".
  if (/\d/.test(trimmed)) return false;

  // Matchup and market-title shapes rather than a competitor. `\bv\b` does not
  // fire inside "van Gisbergen" — the boundary after `v` is what makes it safe.
  if (/\bv(s\.?)?\b/i.test(trimmed)) return false;
  if (trimmed.includes(":")) return false;

  // Market vocabulary. Tokenised on non-letters rather than matched as a prefix,
  // which is what keeps "Overton" and "Nooijer" — real surnames that merely BEGIN
  // with an outcome word — out of the net. It also splits "O/U" and "KO/TKO" into
  // their parts, so the notation forms are caught without a special case.
  const tokens = trimmed.toLowerCase().split(/[^a-z]+/i).filter(Boolean);
  if (tokens.some((t) => MARKET_OUTCOME_TOKENS.has(t))) return false;

  // A market title dressed as a row. Real names — including
  // "Jean-Christophe Peraud" or "Juan Manuel Cerundolo" — stay well inside this.
  if (trimmed.split(/\s+/).length > 5) return false;

  return true;
}

const NON_PERSON_OUTCOME_TOKENS = new Set([
  "democrat", "democrats", "democratic", "republican", "republicans", "gop",
  "party", "parties", "senate", "house", "congress", "sweep", "control",
  "majority", "candidate", "candidates", "nominee", "nominees", "another",
  "none", "undecided", "tbd", "team", "state", "states", "united",
]);

const US_STATES = new Set([
  "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
  "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
  "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
  "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
  "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey",
  "new mexico", "new york", "north carolina", "north dakota", "ohio",
  "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina",
  "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
  "washington", "west virginia", "wisconsin", "wyoming",
  "district of columbia", "puerto rico",
]);

/** #11877: strip trailing party tags ("Saritha Komatireddy (R)" → "Saritha Komatireddy")
 *  so Wikipedia lookups ask for the person's name. */
export function cleanPersonOutcomeName(name?: string | null): string {
  if (!name) return "";
  return name.replace(/\s*\([RDI]\)\s*$/i, "").trim();
}

/** #11877: true when a collection card outcome is a person's name (governor,
 *  Senate candidate, player) rather than a party, chamber, state, team or binary label. */
export function isPersonOutcomeName(name?: string | null): boolean {
  const cleaned = cleanPersonOutcomeName(name);
  if (!isLikelyPersonName(cleaned)) return false;
  const words = cleaned.split(/\s+/).filter(Boolean);
  if (words.length < 2 || words.length > 4) return false;
  const lower = cleaned.toLowerCase();
  if (US_STATES.has(lower)) return false;
  if (espnTeamLogoByName(cleaned) !== null) return false;
  const tokens = lower.split(/[^a-z]+/i).filter(Boolean);
  if (tokens.some((t) => NON_PERSON_OUTCOME_TOKENS.has(t))) return false;
  return true;
}

/** Competitors sorted by probability desc (the winner-field leaderboard order). */
export function fieldOrder(
  competitors: EventConceptCompetitor[],
): EventConceptCompetitor[] {
  return [...(competitors || [])].sort(
    (a, b) => (b.probability ?? -1) - (a.probability ?? -1),
  );
}

/** The leading outcome (name + probability) for a child matchup/prop row.
 *  Falls back to the child's own name/probability when it has no outcomes. */
export function childLeader(
  child: EventConceptChild,
): { name: string; probability: number | null } | null {
  const outs = child.outcomes || [];
  if (outs.length > 0) {
    const top = [...outs].sort(
      (a, b) => (b.probability ?? -1) - (a.probability ?? -1),
    )[0];
    return { name: top.name, probability: top.probability ?? null };
  }
  if (child.name) return { name: child.name, probability: child.probability ?? null };
  if (child.market_name) return { name: child.market_name, probability: child.probability ?? null };
  return null;
}

// L2-175 Item 2b: a single-winner prop is "decided" only if a runner-up is also at
// an impossible-live extreme. Two riders can't both be ~certain to win ONE stage —
// prices like {Vingegaard 0.99, Vauquelin 0.94} are stale/settled independent
// binaries (Kalshi settled markets keep status=open, gotcha #33), not a live race.
const STAGE_SETTLED_FLOOR = 0.9;

/** L2-175 Item 2b: the graded winner of a settled single-winner child (a completed
 *  Tour de France stage), or null when it is live/undecided or settled without a
 *  grade. Prefers
 *  authoritative signals — the backend `graded_winner` (#249 Item 4c) or an outcome
 *  flagged `won` on a settled child — then falls back to the impossible-live tell
 *  above so a completed stage never renders two riders at 90%+ even before the
 *  grading pass ships. NEVER crowns a genuine live favorite (a sole leader < 0.90,
 *  or a lone extreme with no second extreme and no settled flag → null). Pure. */
export function stageGradedWinner(
  child: EventConceptChild,
): { name: string } | null {
  const outs = child.outcomes || [];
  const graded = child.graded_winner?.trim();
  if (graded) return { name: graded };
  const wonOutcome = outs.find((o) => o.won === true);
  if (wonOutcome) return { name: wonOutcome.name };
  if (outs.length === 0) return null;
  const ranked = [...outs].sort((a, b) => (b.probability ?? -1) - (a.probability ?? -1));
  const top = ranked[0];
  const second = ranked[1];
  // #11655: finished with no grade names nobody. Price order is not a result (a
  // dead heat can leave every priced row at 0, and the first row is a loser).
  if (child.settled === true) return null;
  // Impossible-live: two outcomes both at/above the extreme floor → stale/settled.
  if (
    top &&
    second &&
    (top.probability ?? 0) >= STAGE_SETTLED_FLOOR &&
    (second.probability ?? 0) >= STAGE_SETTLED_FLOOR
  ) {
    return { name: top.name };
  }
  return null;
}

/** L2-175 Item 2b: an honest label for an upcoming (unpriced) stage card — "Stage
 *  20 · Saturday" — instead of an empty card. Extracts the stage number from the
 *  market name and a weekday from `commence_time` when present. Falls back to the
 *  bare market name; never fabricates a date. Pure. */
export function stagePendingLabel(child: EventConceptChild): string {
  const name = child.market_name || child.name || "Stage";
  const stageMatch = name.match(/stage\s+\d+/i);
  const base = stageMatch ? stageMatch[0].replace(/^s/, "S") : name;
  const ts = child.commence_time ? Date.parse(child.commence_time) : NaN;
  if (!Number.isNaN(ts)) {
    const weekday = new Date(ts).toLocaleDateString("en-US", { weekday: "long" });
    return `${base} · ${weekday}`;
  }
  return base;
}

/** Split children into live vs settled (decided) so the page keeps live matchups
 *  prominent and groups/de-emphasizes completed ones (L2-63 Item 2 — a decided
 *  match must not masquerade as live at 99%). Settled = the envelope flag, or a
 *  dead-extreme leader as a fallback. */
export function splitChildren(
  children: EventConceptChild[],
  domain?: string | null,
): { live: EventConceptChild[]; settled: EventConceptChild[] } {
  const live: EventConceptChild[] = [];
  const settled: EventConceptChild[] = [];
  for (const c of children || []) {
    const p = c.probability;
    const decided = domain === "awards"
      ? c.settled === true || (c.outcomes ?? []).some((outcome) => outcome.won === true)
      : c.settled === true || (p != null && (p >= 0.97 || p <= 0.03));
    (decided ? settled : live).push(c);
  }
  return { live, settled };
}

/** L2-81: the champion of a SETTLED winner-field, or null when it can't be named
 *  honestly. Prefers the authoritative `won` flag (from resolution); falls back to
 *  the top-probability competitor ONLY when it's a confident ~1.0 (>=0.9), so a
 *  stale mid-tournament field (or a blowout with a stale midpoint) never falsely
 *  crowns someone. Pure so the "who won" wording is unit-tested. */
export function settledChampion(
  competitors: EventConceptCompetitor[],
): EventConceptCompetitor | null {
  const ranked = fieldOrder(competitors);
  const won = ranked.find((c) => c.won === true);
  if (won) return won;
  const top = ranked[0];
  if (top && (top.probability ?? 0) >= 0.9) return top;
  return null;
}

// ---------------------------------------------------------------------------
// Eliminated-entrant chrome (L2-132 — WC winner field).
//
// A live/upcoming winner field (World Cup: 48 nations) has a long trailing tail
// of entrants whose win probability rounds to 0% (today: 45 of 48 — only Spain /
// Argentina / England price above 0.5% pre-tournament). Two DISTINCT ideas, kept
// separate so we never lie about the tournament state:
//
//   • ELIMINATED (OUT chip, no green, muted) — the AUTHORITATIVE signal is the
//     adapter's `eliminated` flag (#208 grades dead entrants to a settled/
//     eliminated state as knockout rounds resolve). We do NOT infer elimination
//     from a 0% price: before kickoff a 0% nation is a LONGSHOT, not eliminated —
//     inferring OUT from price alone would falsely knock out 45/48 nations pre-
//     tournament. Consumed automatically once #208 sets the flag.
//
//   • ZERO TAIL (collapse behind the "show all" expander) — a row whose
//     probability rounds to 0%. Collapsed so the main leaderboard isn't a wall of
//     zeros, but rendered honestly (reads "0%", no OUT chip) unless it is ALSO
//     adapter-eliminated. This is the L2-130 "trim the trailing all-0% tail" ask.
//
// A `won` champion is never in the tail and never OUT.
// ---------------------------------------------------------------------------

/** L2-132 / #210: is this winner-field competitor OUT — eliminated? Authoritative
 *  adapter elimination signal ONLY (never inferred from a 0% longshot price). The
 *  settled champion (`won`) is never out. Accepts BOTH the #210 structure shape
 *  `{ out, round }` and the legacy boolean (a pre-#210 cached envelope). */
export function isEliminatedCompetitor(c: EventConceptCompetitor): boolean {
  if (c.won === true) return false;
  const e = (c as Record<string, unknown>).eliminated;
  if (e && typeof e === "object") return (e as { out?: unknown }).out === true;
  return e === true;
}

/** #210: the round a competitor exited in ("Semifinal", "Group Stage", …), or
 *  null. Only meaningful when isEliminatedCompetitor(c) is true. */
export function eliminatedRound(c: EventConceptCompetitor): string | null {
  const e = (c as Record<string, unknown>).eliminated;
  if (e && typeof e === "object") {
    const r = (e as { round?: unknown }).round;
    return typeof r === "string" ? r : null;
  }
  return null;
}

/** Probability under which a winner-field row rounds to 0% — the trailing tail. */
export const ZERO_TAIL_PROB_FLOOR = 0.005;

/** L2-132: a zero-probability longshot (rounds to 0%) — collapsed into the "show
 *  all" tail, but NOT labeled OUT unless separately eliminated. A `won` row is
 *  never tail. */
export function isZeroTailCompetitor(c: EventConceptCompetitor): boolean {
  if (c.won === true) return false;
  const p = c.probability;
  return p != null && p < ZERO_TAIL_PROB_FLOOR;
}

/** L2-132: split a live/upcoming winner field into the contenders shown up-front
 *  and the collapsed tail (zero-probability longshots + adapter-eliminated rows),
 *  both preserving field (probability-desc) order. The leaderboard renders
 *  contenders with green bars and collapses the tail behind a "Show all N"
 *  expander; within the tail, eliminated rows carry an OUT chip while longshots
 *  simply read 0%. */
export function partitionWinnerField(
  competitors: EventConceptCompetitor[],
): { contenders: EventConceptCompetitor[]; tail: EventConceptCompetitor[] } {
  const contenders: EventConceptCompetitor[] = [];
  const tail: EventConceptCompetitor[] = [];
  for (const c of fieldOrder(competitors)) {
    (isZeroTailCompetitor(c) || isEliminatedCompetitor(c) ? tail : contenders).push(c);
  }
  return { contenders, tail };
}

// ---------------------------------------------------------------------------
// Matchup duels (L2-130 — soccer World Cup bracket games as team duels).
//
// The soccer adapter is the first to fuse the events data-plane into concept
// children: each bracket game is a `kind:"matchup"` child carrying `home`/`away`
// team sides (crest + blended win probability + score) and `event_id` (NOT a
// `market_id`). These helpers keep the rail/hero rendering pure + unit-tested.
// ---------------------------------------------------------------------------

/** True when a child is a soccer-style team duel (home vs away), not a combat
 *  fight-card outcome list or a prop. Detected by the explicit `matchup` kind or,
 *  defensively, by the presence of a `home`/`away` side. */
export function isMatchupChild(child: EventConceptChild): boolean {
  return (
    child.kind === "matchup" ||
    child.home != null ||
    child.away != null
  );
}

/** A stable React key for any child. Matchup children carry `event_id` (no
 *  `market_id`), so `market_id` alone keyed every soccer game as `undefined`
 *  (React dup-key warning + broken reconciliation). Falls back through
 *  event_id → market name → index. */
export function childReactKey(child: EventConceptChild, index: number): string {
  if (typeof child.market_id === "number") return `m${child.market_id}`;
  if (typeof child.event_id === "number") return `e${child.event_id}`;
  return `${child.market_name || child.name || "child"}-${index}`;
}

/** The headliner matchup for the container hero: the live game if one is in play,
 *  else the soonest upcoming game. Returns null when there is no live/upcoming
 *  matchup (e.g. a fully-settled tournament — the hero is then suppressed and the
 *  final result reads from the leaderboard). Pure. */
export function headlinerMatchup(
  children: EventConceptChild[],
): EventConceptChild | null {
  const matchups = (children || []).filter(isMatchupChild);
  const live = matchups.find((c) => (c.status || "").toLowerCase() === "live");
  if (live) return live;
  const upcoming = matchups
    .filter((c) => (c.status || "").toLowerCase() === "scheduled")
    .sort((a, b) => {
      const ta = a.commence_time ? Date.parse(a.commence_time) : Infinity;
      const tb = b.commence_time ? Date.parse(b.commence_time) : Infinity;
      return ta - tb;
    });
  return upcoming[0] ?? null;
}

/** A human kickoff/status label for a matchup, from `now` (ms). Live → "Live";
 *  settled → "Final"; upcoming → a relative "Kicks off in Nh Mm" within a day, a
 *  weekday+time within a week, else a short date. Returns null when there's no
 *  usable time for an upcoming game. Pure so the wording is clock-free tested. */
export function matchupKickoffLabel(
  child: EventConceptChild,
  now: number,
): string | null {
  const status = (child.status || "").toLowerCase();
  if (status === "live") return "Live";
  if (child.settled || status === "completed" || status === "closed") return "Final";
  const ct = child.commence_time;
  if (!ct) return null;
  const t = Date.parse(ct);
  if (Number.isNaN(t)) return null;
  const diffMs = t - now;
  if (diffMs <= 0) return "Kicking off";
  const mins = Math.round(diffMs / 60000);
  if (mins < 60) return `Kicks off in ${mins}m`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) {
    const rem = mins % 60;
    return rem > 0 ? `Kicks off in ${hours}h ${rem}m` : `Kicks off in ${hours}h`;
  }
  const dt = new Date(t);
  const days = Math.floor(diffMs / (24 * 3600 * 1000));
  if (days < 7) {
    return withReaderZone(dt.toLocaleDateString("en-US", {
      weekday: "short",
      hour: "numeric",
      minute: "2-digit",
    }), dt);
  }
  return dt.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

// ---------------------------------------------------------------------------
// Finish-position ladder (L2-116 RENDER ruling).
//
// Golf placement markets — "Top 5 / Top 10 / Top 20 / Make Cut" — are
// multi-outcome markets whose per-competitor probabilities are fused onto each
// competitor by the golf aggregation as `top_5_prob` / `top_10_prob` /
// `top_20_prob` / `make_cut_prob` (0–100 POINTS). They live in the envelope
// `sections` (types top_5/top_10/top_20/make_cut) but had NO renderer on the
// concept page — so they were counted by the header chip yet invisible. The
// ruling: render them as a threshold-group ladder, and count only what renders
// (both directions). These two helpers are the single source of truth shared by
// the renderer (FinishPositionLadder) and the count (marketsTracked), so the two
// can never drift.
// ---------------------------------------------------------------------------

export interface FinishPositionColumn {
  /** Envelope section `type` for this column's market group. */
  type: string;
  /** Competitor field carrying this column's probability (0–100 points). */
  key: string;
  /** Short header label. */
  label: string;
}

/** The ladder columns, ordered widest-net last (Win is the anchor rendered
 *  separately by the leaderboard). Order mirrors golf's `type_order`. */
export const FINISH_POSITION_COLUMNS: FinishPositionColumn[] = [
  { type: "top_5", key: "top_5_prob", label: "Top 5" },
  { type: "top_10", key: "top_10_prob", label: "Top 10" },
  { type: "top_20", key: "top_20_prob", label: "Top 20" },
  // Alex's ruling (The Open 2026): every per-golfer placement market the backend
  // fuses becomes a column in the ONE golfer grid — Top 40 joins the ladder.
  { type: "top_40", key: "top_40_prob", label: "Top 40" },
  { type: "make_cut", key: "make_cut_prob", label: "Make cut" },
];

/** Read a competitor's 0–100 finish-position value for a column key, or null. */
function finishValue(
  c: EventConceptCompetitor,
  key: string,
): number | null {
  const raw = (c as Record<string, unknown>)[key];
  return typeof raw === "number" && !Number.isNaN(raw) ? raw : null;
}

// L2-123 / #199: a finish-position column whose values are an all-tied flat
// placeholder (every golfer at ~the same 0–100 points — the wide-spread/no-trade
// capture class: The Open's make-cut showed the whole field at ≈1.1 pts, top-5
// crowned a ceremonial past champion) is NOT a real book. It must not render as a
// wall of fake flats. A genuine placement field spreads tens of points across the
// leaderboard, so "agreement" only appears on fabricated placeholders. Tested by
// absolute floor OR relative ratio (mirrors the props path) so a placeholder that
// is near-flat but not perfectly tied is still caught. Guarded on ≥5 values so an
// early, thin-but-real field is never mistaken for one.
const FINISH_COLUMN_DEGENERATE_SPREAD = 1.0; // points (0–100 scale)
const FINISH_COLUMN_FLAT_RATIO = 0.1; // (max-min)/max

function finishColumnIsDegenerate(
  comps: EventConceptCompetitor[],
  key: string,
): boolean {
  const vals = comps
    .map((c) => finishValue(c, key))
    .filter((v): v is number => v != null);
  if (vals.length < 5) return false;
  const mx = Math.max(...vals);
  const mn = Math.min(...vals);
  if (mx <= 0) return true;
  const spread = mx - mn;
  return spread <= FINISH_COLUMN_DEGENERATE_SPREAD || spread / mx <= FINISH_COLUMN_FLAT_RATIO;
}

/** The finish-position columns that ACTUALLY render for this field: a column
 *  renders iff its market group exists in `sections` AND at least one competitor
 *  carries a value for it. Suppressed entirely once the event is settled — a
 *  concluded field shows the champion, not stale placement percentages
 *  (settled-means-settled). This predicate is the single source of truth for both
 *  the renderer and the header count, so a finish-position market is counted iff
 *  its column renders (both directions). */
export function renderedFinishColumns(
  data: EventConceptResponse,
): FinishPositionColumn[] {
  if (data.event?.status === "settled") return [];
  const sectionTypes = new Set((data.sections || []).map((s) => s.type));
  const comps = data.primary?.competitors || [];
  return FINISH_POSITION_COLUMNS.filter(
    (col) =>
      sectionTypes.has(col.type) &&
      comps.some((c) => finishValue(c, col.key) != null) &&
      // L2-123 / #199: drop degenerate all-tied-flat placeholder columns so the
      // ladder never shows a wall of fake finish percentages (the honest treatment
      // for the wide-spread/no-trade capture class is to suppress the column).
      !finishColumnIsDegenerate(comps, col.key),
  );
}

/** Competitors that carry ≥1 rendered finish-position value, ordered by win
 *  probability desc and limited — the rows of the finish-position ladder. Each
 *  row keeps the competitor plus a `values` map of column-key → 0–100 points (or
 *  null where that golfer has no odds for that column — rendered as "—", never
 *  fabricated). Returns [] when no columns render. */
export function finishPositionRows(
  data: EventConceptResponse,
  columns: FinishPositionColumn[],
  limit = 20,
): { competitor: EventConceptCompetitor; values: Record<string, number | null> }[] {
  if (!columns.length) return [];
  const comps = fieldOrder(data.primary?.competitors || []);
  const rows: {
    competitor: EventConceptCompetitor;
    values: Record<string, number | null>;
  }[] = [];
  for (const c of comps) {
    const values: Record<string, number | null> = {};
    let any = false;
    for (const col of columns) {
      const v = finishValue(c, col.key);
      values[col.key] = v;
      if (v != null) any = true;
    }
    if (any) rows.push({ competitor: c, values });
    if (rows.length >= limit) break;
  }
  return rows;
}

/** Count of distinct markets tracked on this page — for the header "N markets"
 *  chip. Counts ONLY what the page actually renders (L2-116 RENDER ruling — both
 *  directions): the evolution market (the winner leaderboard / race / path
 *  chart), every rendered child (matchups rail + props section — already
 *  cross-source-deduped and outcome-filtered upstream), and one question per
 *  rendered finish-position ladder column. It deliberately does NOT union raw
 *  `sections`, which carried counted-but-invisible markets — hidden placement
 *  ladders, "Winner Nationality"/"Tour of Winner" props, outcome-less skips, and
 *  cross-source duplicates. */
export function marketsTracked(data: EventConceptResponse): number {
  const ids = new Set<number>();
  const ev = data.primary?.evolution_market_id;
  if (typeof ev === "number") ids.add(ev);
  for (const c of data.children || []) {
    if (typeof c.market_id === "number") ids.add(c.market_id);
    // L2-130: matchup children (soccer games) carry `event_id`, not `market_id`;
    // count each rendered game so the header reflects the bracket, not just the
    // winner market. Offset the id space so an event_id can't collide with a
    // market_id in the same Set.
    else if (typeof c.event_id === "number") ids.add(-c.event_id - 1);
  }
  // One tracked question per rendered finish-position column (a column may be
  // backed by several source markets but renders as a single blended ladder
  // rung — counting it once mirrors how deduped children are counted).
  return ids.size + renderedFinishColumns(data).length;
}

/** 24h probability movement for a competitor, read defensively from either the
 *  golf-shaped `movement_24h` or the generic `probability_change_24h` extra key.
 *  Returns a signed FRACTION (e.g. +0.03), or null when absent. */
export function competitorMovement(c: EventConceptCompetitor): number | null {
  const raw =
    (c as Record<string, unknown>).movement_24h ??
    (c as Record<string, unknown>).probability_change_24h;
  if (typeof raw !== "number" || Number.isNaN(raw)) return null;
  // Golf movement_24h is already a probability fraction; a value with abs>1 is
  // almost certainly already in points — normalize both to fraction.
  return Math.abs(raw) > 1 ? raw / 100 : raw;
}

/** Format a signed probability fraction as movement points, e.g. +3.2 / -1.0.
 *  Returns null for a null/zero-rounding change so callers can omit the chip. */
export function formatMovement(
  change: number | null | undefined,
): { text: string; dir: "up" | "down" } | null {
  if (change == null || Number.isNaN(change)) return null;
  const pts = change * 100;
  if (Math.abs(pts) < 0.05) return null;
  const dir = pts > 0 ? "up" : "down";
  return { text: `${pts > 0 ? "+" : "−"}${Math.abs(pts).toFixed(1)}`, dir };
}

/** Extract a competitor's probability series (0–1) from fetched history, matched
 *  by normalized name. Returns time-ordered probabilities (nulls dropped). Empty
 *  when the competitor has no matching series — the caller then omits the
 *  sparkline rather than inventing history. */
export function seriesForName(
  outcomes: FuturesOutcomeHistory[] | undefined,
  name: string,
): number[] {
  if (!outcomes || !name) return [];
  const norm = (s: string) => s.trim().toLowerCase();
  const target = norm(name);
  const match = outcomes.find((o) => norm(o.name) === target);
  if (!match) return [];
  return match.history
    .filter((p) => p.probability != null)
    .map((p) => p.probability as number);
}

/** L2-71: a competitor's own probability series (from the envelope-attached
 *  history), for the sparkline. Empty when no history — omit, never fabricate. */
export function seriesFromCompetitor(c: EventConceptCompetitor): number[] {
  return (c.history || [])
    .filter((p) => p && p.probability != null)
    .map((p) => p.probability);
}

/** The latest (most recent) non-null probability in an outcome's history, or -1
 *  when it has none. Walks from the end so sparse tails don't hide the last real
 *  price. #10955: a settlement point is the result, not a reading, so it is
 *  skipped — every evidenced loser's 0 would otherwise tie and hand the order
 *  back to the endpoint. */
export function latestOutcomeProb(o: FuturesOutcomeHistory): number {
  for (let i = o.history.length - 1; i >= 0; i--) {
    const point = o.history[i];
    if (!point || isSettlementPoint(point)) continue;
    if (point.probability != null) return point.probability;
  }
  return -1;
}

/** L2-132: order fetched history outcomes by their LATEST win probability, desc.
 *  The futures-history endpoint returns outcomes in a volume-ish order, not by win
 *  probability (the World Cup payload leads with Egypt and trails with England).
 *  The WinnerEvolutionChart draws the top 5, so without this it would plot flat-0%
 *  longshots and omit the real contenders. Pure so the ordering is unit-tested. */
export function outcomesByLatestProb(
  outcomes: FuturesOutcomeHistory[],
): FuturesOutcomeHistory[] {
  // #10955: an evidenced winner leads AS A RESULT — an upset winner whose last
  // real price was low must never fall out of the drawn set.
  const { results } = splitSettlementPoints(outcomes || []);
  const won = (o: FuturesOutcomeHistory) => (results.get(o.outcome_id) === "won" ? 1 : 0);
  return [...(outcomes || [])].sort(
    (a, b) => won(b) - won(a) || latestOutcomeProb(b) - latestOutcomeProb(a),
  );
}

/** L2-71: build FuturesOutcomeHistory[] from the envelope competitors that carry
 *  history, so the RaceToTitleChart draws from the envelope (no extra fetch).
 *  Optionally filter each series to the last `hours` (client-side range switch). */
export function competitorsToOutcomeHistory(
  competitors: EventConceptCompetitor[],
  hours?: number,
): FuturesOutcomeHistory[] {
  const cutoff =
    hours && hours > 0 ? Date.now() - hours * 3600 * 1000 : null;
  const out: FuturesOutcomeHistory[] = [];
  for (const c of competitors || []) {
    if (typeof c.outcome_id !== "number" || !c.history || c.history.length === 0) continue;
    const pts = cutoff
      ? c.history.filter((p) => {
          const t = new Date(p.timestamp).getTime();
          return Number.isNaN(t) || t >= cutoff;
        })
      : c.history;
    out.push({
      outcome_id: c.outcome_id,
      name: c.name,
      history: pts.map((p) => ({
        timestamp: p.timestamp,
        probability: p.probability,
        american_odds: null,
        bookmaker: "aggregate",
      })),
    });
  }
  return out;
}

/** #8372: can the race chart draw anything at all, in any range? True when at
 *  least one competitor carries two priced points — the same bar the chart's own
 *  empty state uses, over the whole series (the "All" range). The page asks this
 *  before mounting the chart: a first card that can only say "history isn't
 *  available" is the explained emptiness notice 34 keeps off a reader's screen.
 *  The Presidents Cup's two-team Winner field carried no history at all. */
export function raceChartHasHistory(competitors: EventConceptCompetitor[]): boolean {
  return competitorsToOutcomeHistory(competitors).some(
    (o) => o.history.filter((p) => p.probability != null).length >= 2,
  );
}

/** L2-78: calendar days until an event starts, from `now` (ms). Honest countdown
 *  for the pre-tournament header — the *calendar-day* difference (UTC), so July 9
 *  → July 15 reads "6 days" the way a person counts it (not 5-and-a-fraction).
 *  Returns null when there's no start, the date is unparseable, or the start day
 *  is already past. 0 = starts on today's date. Pure so it's clock-free tested. */
export function daysUntilStart(
  start: string | null | undefined,
  now: number,
): number | null {
  if (!start) return null;
  const t = new Date(start).getTime();
  if (Number.isNaN(t)) return null;
  const dayMs = 24 * 3600 * 1000;
  const days = Math.floor(t / dayMs) - Math.floor(now / dayMs);
  if (days < 0) return null;
  return days;
}

/** L2-78: the header countdown label for an upcoming event, or null when there's
 *  nothing to show (live/settled, or no future start). Kept pure + separate from
 *  the component so the wording is unit-tested. */
export function countdownLabel(
  status: string,
  start: string | null | undefined,
  now: number,
): string | null {
  if (status === "live" || status === "settled") return null;
  const days = daysUntilStart(start, now);
  if (days == null) return null;
  if (days === 0) return "Starts today";
  return `Starts in ${days} day${days === 1 ? "" : "s"}`;
}

/**
 * A readable event date range (either bound optional).
 *
 * #3673, TWO FIXES, both of them UX-P178's rule arriving on this surface:
 *
 * 1. **The zone is pinned to UTC.** These instants are midnight UTC, so
 *    rendering them in the viewer's zone moves the DAY for everyone west of
 *    Greenwich: `2026-09-13T00:00:00Z` reads "Sep 12" in Los Angeles and "Sep
 *    13" in UTC. `/hub/tennis` pins (`HubUpcomingRail.formatDate`, and its
 *    header says why in full); this header did not, so the two surfaces could
 *    print different days for one timestamp even once they agreed on which
 *    timestamp to read. `Intl.DateTimeFormat` rather than
 *    `toLocaleDateString` for the same reason the rail gives: CI runs `TZ=UTC`,
 *    where the buggy call and the pinned one produce the same string, so only
 *    a guard that can substitute a non-UTC ambient default proves the pin bites
 *    — and `Date.prototype.toLocaleDateString` reaches ICU without passing
 *    through the JS-visible constructor, so it cannot be intercepted.
 *
 * 2. **An end-only date says so.** A bare date on an event header reads as
 *    "when it starts". Tennis has no tournament start to give — `start_date` is
 *    `null` by construction there — so its only date is the END, and printing
 *    it bare told the reader the US Open began the day of its final. The rail
 *    already labels this exact value "Ends Sun, Sep 13"; the same fact, stated.
 *    A start, or a real range, still prints bare: those read correctly already.
 */
export function eventDateRange(
  start?: string | null,
  end?: string | null,
): string | null {
  const fmt = (d: string) => {
    const dt = new Date(d);
    return Number.isNaN(dt.getTime())
      ? d
      : new Intl.DateTimeFormat("en-US", {
          month: "short",
          day: "numeric",
          timeZone: "UTC",
        }).format(dt);
  };
  if (start && end) return `${fmt(start)} – ${fmt(end)}`;
  if (start) return fmt(start);
  if (end) return `Ends ${fmt(end)}`;
  return null;
}

// ---------------------------------------------------------------------------
// #8139 concept-page half (ux/1455) — a standing competition states WHEN it is.
//
// `formatEditionWindow`/`daysUntil`/`parseISODate` moved here verbatim from
// `components/event/NextEditionStrip`, which re-exports them so its own tests
// and imports are unchanged. They are pure date display, this file is where the
// header's other date helpers live, and `conceptHeaderDate` below needs the
// window formatter — a lib importing a `"use client"` component to get it would
// be the wrong direction.
// ---------------------------------------------------------------------------

function parseISODate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const ms = Date.parse(`${value.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(ms) ? null : new Date(ms);
}

/**
 * "April 8–11, 2027" · "April 8, 2027" · "December 30, 2026 – January 2, 2027";
 * approximate (#12201): "September 2027" · "August – September 2027".
 *
 * ⚠️ THE YEAR IS ALWAYS PRINTED, and that is exactly why a declared edition
 * window goes through this and never through `eventDateRange`. An edition window
 * is by construction not the current season's, and `eventDateRange` prints no
 * year — so it would render the Ryder Cup's `2027-09-17 → 2027-09-19` as
 * "Sep 17 – Sep 19", which a reader in September 2026 reads as *this week*.
 * live/523 refused to ship #8139's backend half alone for that exact reason, and
 * live/524 flagged the same trap when it handed this surface over.
 */
export function formatEditionWindow(
  startISO: string | null | undefined,
  endISO: string | null | undefined,
  approximate = false,
): string | null {
  const start = parseISODate(startISO);
  if (!start) return null;
  const end = parseISODate(endISO) ?? start;
  const month = (d: Date) => d.toLocaleString("en-US", { month: "long", timeZone: "UTC" });
  const day = (d: Date) => d.getUTCDate();
  if (approximate) {
    // #12201: a conventional window (the calendar's `date_confidence:
    // approximate`) states the month and the year it falls in, and no day.
    if (start.getUTCFullYear() !== end.getUTCFullYear()) {
      return `${month(start)} ${start.getUTCFullYear()} – ${month(end)} ${end.getUTCFullYear()}`;
    }
    if (start.getUTCMonth() !== end.getUTCMonth()) {
      return `${month(start)} – ${month(end)} ${end.getUTCFullYear()}`;
    }
    return `${month(start)} ${start.getUTCFullYear()}`;
  }
  if (start.getTime() === end.getTime()) {
    return `${month(start)} ${day(start)}, ${start.getUTCFullYear()}`;
  }
  if (start.getUTCFullYear() !== end.getUTCFullYear()) {
    return `${month(start)} ${day(start)}, ${start.getUTCFullYear()} – ${month(end)} ${day(
      end,
    )}, ${end.getUTCFullYear()}`;
  }
  if (start.getUTCMonth() !== end.getUTCMonth()) {
    return `${month(start)} ${day(start)} – ${month(end)} ${day(end)}, ${end.getUTCFullYear()}`;
  }
  return `${month(start)} ${day(start)}–${day(end)}, ${end.getUTCFullYear()}`;
}

/**
 * Whole days from `now` until the edition starts, or null when that is not a
 * forward-looking number. The countdown is computed in the CLIENT and never read
 * off the payload: the envelope is mirrored for up to 24h and served stale on a
 * miss, so a server-stamped "240 days" would be wrong for most of the life of the
 * response it rode in on (the gotcha #118 shape — a number with no window is not
 * a measurement).
 */
export function daysUntil(startISO: string | null | undefined, now: Date): number | null {
  const start = parseISODate(startISO);
  if (!start) return null;
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const days = Math.round((start.getTime() - today) / 86_400_000);
  return days > 0 ? days : null;
}

/**
 * The edition a concept header may borrow its date line from.
 *
 * #12430: "The Oscars 2027" serves no date of its own, and the next edition is a
 * DIFFERENT year from the day after the ceremony: the header would have read
 * "March 5, 2028" under that title. A dated page is one edition, the calendar says
 * which, and that one wins. A standing page (the Ryder Cup) is no edition in
 * particular and keeps the next one.
 */
export function headerEdition(
  competition: EventConceptResponse["competition"],
): CompetitionEdition | null {
  return competition?.edition ?? competition?.next_edition ?? null;
}

/**
 * The date line for a concept header: the event's own window when it has one,
 * otherwise the competition's declared next edition.
 *
 * WHY THE FALLBACK EXISTS. A standing-competition concept can carry no dates of
 * its own. `GET /api/event/event:golf:ryder-cup` served `start_date: null`,
 * `end_date: null`, `status: "upcoming"` on production `83a20bc7` — so the header
 * printed no date and the page read "Ryder Cup · UPCOMING" with nothing anywhere
 * saying it is two years out. The date was in the payload the whole time, one
 * field over, as `competition.next_edition` (2027-09-17 → 2027-09-19); it was
 * only ever on screen via the NEXT EDITION strip, which is a concluded-event
 * affordance, so #8141 correctly flipping the badge settled→upcoming retired the
 * strip and took the page's only date with it (live/524).
 *
 * WHY IT IS GATED ON live/settled. The next edition is only the page's own date
 * when the page has no edition of its own in play:
 *  - `live` — the reader is watching it; a future edition's date is not this
 *    page's date and would contradict the LIVE chip beside it.
 *  - `settled` — `NextEditionStrip` already prints this window as a sentence
 *    ("The Masters returns April 8–11, 2027"). Putting it in the header too
 *    would state one fact twice, in two grammars, on one screen.
 * So the fallback lands only where the defect is: a competition that has not
 * begun and cannot say when it does.
 *
 * Honest-empty (ruling 027): no own window and no declared edition ⇒ null, and
 * the header renders no date rather than a hedge about why (notice 34).
 *
 * WHY THE OWN WINDOW ALSO NEEDS THE YEAR (#8197). `formatEditionWindow` above
 * documents this trap and routes the *edition* window around it, on the
 * reasoning that "an edition window is by construction not the current
 * season's". The event's OWN window was assumed to be the current season's —
 * true for a game, false for a standing concept. #8139's producer half then
 * filled this very page's `start_date`/`end_date` with `2027-09-17 →
 * 2027-09-19`, so it stopped taking the fallback and started taking the
 * short-circuit — and `eventDateRange` prints no year. Production served
 * `Sep 17 – Sep 19 · 3 markets tracked` beside a `STARTS IN 359 DAYS` badge:
 * the page contradicted itself, and the date is the more specific-looking of
 * the two, so it is the one a reader believes. The gate was on the right
 * hazard and the wrong field.
 *
 * So the year is a property of the WINDOW, not of which field carried it: an
 * out-of-year window prints through the year-bearing grammar whichever branch
 * produced it. No new date grammar — both already exist, this only picks.
 * In-season headers are byte-identical (the settled `/event/golf/the-masters`
 * control stays `Apr 9 – Apr 12`), so only a header that is currently lying
 * moves.
 */
export function conceptHeaderDate(
  status: string,
  start: string | null | undefined,
  end: string | null | undefined,
  nextEdition:
    | { start?: string | null; end?: string | null; date_confidence?: string | null }
    | null
    | undefined,
  now: Date = new Date(),
): string | null {
  const own = eventDateRange(start, end);
  if (own) {
    // EVERY defined endpoint must sit in the current year to stay compact — a
    // window straddling New Year (Dec 30 → Jan 2) needs the year precisely
    // because its two halves disagree about which one they are in.
    const years = [parseISODate(start), parseISODate(end)]
      .filter((d): d is Date => d !== null)
      .map((d) => d.getUTCFullYear());
    const outOfYear = years.some((y) => y !== now.getUTCFullYear());
    // `?? own` is load-bearing for the end-only window: `eventDateRange` can
    // say "Ends Sep 19", `formatEditionWindow` needs a start and returns null.
    return outOfYear ? (formatEditionWindow(start, end) ?? own) : own;
  }
  if (status === "live" || status === "settled") return null;
  return formatEditionWindow(
    nextEdition?.start,
    nextEdition?.end,
    nextEdition?.date_confidence === "approximate",
  );
}

// ---------------------------------------------------------------------------
// ux/1070 item 2 — a fight card's MAIN EVENT, as a bout.
// ---------------------------------------------------------------------------

/** One side of a bout, ready to print. */
export interface ConceptBoutSide {
  name: string;
  percent: number;
}

/** A card's main event: two named sides, two whole percents that sum to 100. */
export interface ConceptHeadlineBout {
  sides: [ConceptBoutSide, ConceptBoutSide];
  /** "Fri, Sep 19" — the third thing a game card owes the reader. */
  dateLabel: string | null;
}

/**
 * The main event of a fight card, or null when the payload has no usable one.
 *
 * WHY THIS IS ONE FUNCTION FOR TWO RENDERERS. A fight card was printing the
 * OUTRIGHT shape — one name and one percentage, from `leader`, which is the top
 * entry of the card's whole competitor list. On a 30-rider grand tour that is
 * the favourite. On a card of ten two-sided fights it is the most lopsided
 * fight of the night, and measured on production 2026-09-04 it was not even in
 * the bout the card was named after: `event:ufc:26sep10`, titled "Alexandre
 * Pantoja vs Joshua Van", led with "Tai Tuivasa 84%".
 *
 * A bout is the game archetype: two participants, two numbers, the date. Both
 * renderers ask this one function so they cannot answer differently, and the
 * guard is the same shape `feedItemSuppressionReason` admits the card on — a
 * renderer laxer than its gate paints "undefined%".
 *
 * THE PAIR IS NORMALIZED, not rounded twice. Two Kalshi sides of one fight
 * carry the vig and land on 63/38; printing both raw is #2582 ("every two-way
 * market sums to 101-102%"). `renderedOutcomeRowPercents` is the shared,
 * contract-backed treatment for exactly this — a market's own two rows — so the
 * bout inherits it rather than growing a third rounding rule.
 */
export function conceptHeadlineBout(
  data: FeedConceptData,
  locale?: string,
  // #8223 — threaded rather than left to `boutDateLabel`'s own default so the
  // wrapper is pinnable in a test. A defaulted `now` here cannot re-acquire the
  // defect the way a defaulted `startDate` could in `formatDeclaredStartLabel`:
  // the reader's clock is the only correct value in production, so the default
  // IS the production behaviour, not a silent opt-out of it.
  now: Date = new Date(),
): ConceptHeadlineBout | null {
  // Settled means settled: a card in its WHAT-HIT window leads with the result,
  // never with a price that is now history.
  if (data.marquee_whathit === true) return null;
  const sides = data.headline_bout?.competitors;
  if (!Array.isArray(sides) || sides.length !== 2) return null;
  const usable = sides.every(
    (s) =>
      s &&
      typeof s.name === "string" &&
      s.name.trim() &&
      typeof s.probability === "number" &&
      Number.isFinite(s.probability) &&
      s.probability >= 0 &&
      s.probability <= 1,
  );
  if (!usable) return null;

  const [first, second] = renderedOutcomeRowPercents([
    sides[0].probability,
    sides[1].probability,
  ]);
  if (first == null || second == null) return null;

  return {
    sides: [
      { name: sides[0].name.trim(), percent: first },
      { name: sides[1].name.trim(), percent: second },
    ],
    dateLabel: boutDateLabel(
      data.headline_bout?.commence_time ?? data.start_date,
      locale,
      now,
    ),
  };
}

/**
 * "Fri, Sep 19" for a bout in the reader's current year, "Thu, Jul 1, 2027" when
 * it is not, or null when there is no parseable start.
 *
 * WHY THE YEAR (#8223). This label was weekday/month/day in every branch. On the
 * default landing page on 2026-09-23 that put three 2027 UFC cards on screen
 * reading `Wed, Jun 30`, `Thu, Jul 1` and `Sat, Jul 10` — dates a reader in
 * September 2026 places three months in the PAST, on cards advertising fights
 * nine months in the future. Same-page 2026 cards (`Sat, Oct 3`, `Sat, Dec 26`)
 * were already right and stay byte-identical: only a card that is currently
 * lying moves.
 *
 * ⚠️ THE YEAR IS ASKED OF THE SAME FORMATTER THAT PRINTS THE DAY, and that is
 * the whole design of this branch rather than a flourish. The obvious spelling
 * is `d.getFullYear() !== now.getFullYear()`, and the obvious "tidy-up" a later
 * reader makes is swapping it to `getUTCFullYear` — because `conceptHeaderDate`
 * twenty lines above legitimately does exactly that. It is right there and wrong
 * here: that function picks between formatters that pin `timeZone: "UTC"`, so
 * UTC IS its render clock, whereas this label passes no `timeZone` and renders
 * in the reader's own zone. A UTC comparison here misjudges every bout within a
 * few hours of New Year — `2026-01-01T02:00:00Z` renders `Wed, Dec 31` for every
 * reader in the Americas, which is December 2025, and a UTC year of 2026 matches
 * the reader's and suppresses the year, dating a year-old fight as last week.
 *
 * Comparing two renders from the same formatter cannot make that mistake: there
 * is no second clock to be inconsistent with. It also removes the failure from
 * the guard's reach and puts it out of the next reader's reach, which matters
 * because the frontend jest gate runs `TZ=UTC` — a gate in which the local and
 * UTC spellings are indistinguishable and NO test can tell them apart. The
 * ambiguity is removed by construction precisely because it cannot be caught.
 *
 * `now` is injected rather than read from `Date.now()` inside the branch because
 * this is the class of #1093 and #3458 — combat card-concept tests that pinned
 * the real calendar and took CI red near UTC midnight on every branch at once.
 */
export function boutDateLabel(
  when?: string | null,
  locale?: string,
  now: Date = new Date(),
): string | null {
  if (!when) return null;
  const d = new Date(when);
  if (Number.isNaN(d.getTime())) return null;
  // The year AS THIS LABEL WOULD PRINT IT — same locale, same (unpinned, so
  // reader-local) zone as the weekday/month/day below. See the ⚠️ above.
  const renderedYear = (x: Date) => x.toLocaleDateString(locale, { year: "numeric" });
  return d.toLocaleDateString(locale, {
    weekday: "short",
    month: "short",
    day: "numeric",
    ...(renderedYear(d) !== renderedYear(now) ? { year: "numeric" as const } : {}),
  });
}

/** The words `_concept_headline` uses to count down to a card. */
const CONCEPT_COUNTDOWN_WORDS = new Set(["Today", "Tomorrow", "This week"]);

/** "2026-10-01" for an instant, as a calendar in `timeZone` (default: the reader's). */
function calendarDayKey(at: Date, timeZone?: string): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(at);
}

/**
 * A concept card's countdown pill, counted on the READER's calendar (#10161).
 *
 * The server's `headline` is `(start.date() - now.date()).days` on UTC dates, so
 * from 5 PM Pacific every "Today / Tomorrow / This week" runs a day ahead in the
 * Americas. On `/sports` at 9:05 PM PT on Thu 10/1 the Fahmi–El Sisy card read
 * "Today · Fri, Oct 2" four cards above its own game card reading
 * "Tomorrow 8:00 AM", and UFC 332 (Saturday) read "Tomorrow". The date line on
 * the same card (`boutDateLabel`) and every game card already speak the reader's
 * zone; this pill was the one clock that did not.
 *
 * Same instant as the server (`start_date` is the card's `opens_at` — #6747), same
 * thresholds, only the calendar moves. Anything that is not one of the three
 * countdown words ("Live", null) and any card without a parseable start keeps
 * the server's value: with no instant there is nothing to re-count.
 *
 * `timeZone` exists for the guard: jest pins `TZ=UTC`, where the reader's zone
 * and the server's are the same and the defect cannot be seen. Production passes
 * nothing and gets the reader's own zone.
 */
export function conceptCountdownHeadline(
  headline: string | null | undefined,
  startDate: string | null | undefined,
  now: Date = new Date(),
  timeZone?: string,
): string | null {
  const served = headline ?? null;
  if (!served || !CONCEPT_COUNTDOWN_WORDS.has(served) || !startDate) return served;
  const start = new Date(startDate);
  if (Number.isNaN(start.getTime())) return served;
  const MS_PER_DAY = 24 * 60 * 60 * 1000;
  const days = Math.round(
    (Date.parse(calendarDayKey(start, timeZone)) - Date.parse(calendarDayKey(now, timeZone))) /
      MS_PER_DAY,
  );
  if (days <= 0) return "Today";
  if (days === 1) return "Tomorrow";
  if (days <= 7) return "This week";
  return null;
}

const AWARDS_SETTLING_VENUE_LABELS: Record<string, string> = {
  kalshi: "Result source · Kalshi",
  polymarket: "Result source · Polymarket",
};

// #5349: trading closed is not a category announcement. Read only own grades;
// never the price-ranked leader or a standalone convenience winner string.
export function awardsResult(child: EventConceptChild): {
  state: "announced" | "closed" | "pending";
  names: string[];
  prop: boolean;
  nominations: boolean;
  settledByLabel: string | null;
} {
  const names = Array.from(
    new Set(
      (child.outcomes ?? [])
        .filter((outcome) => outcome.won === true && outcome.name.trim())
        .map((outcome) => outcome.name.trim()),
    ),
  );
  const state: "announced" | "closed" | "pending" = names.length
    ? "announced"
    : child.settled === true
      ? "closed"
      : "pending";
  const prop = child.kind === "prop";
  const nominations = prop && child.prop_type === "nominations";
  const venueKey =
    state === "announced" &&
    child.result?.state === "announced" &&
    child.result?.evidence_kind === "venue_settlement" &&
    typeof child.result?.venue === "string"
      ? child.result.venue.trim().toLowerCase()
      : "";
  const settledByLabel = venueKey ? (AWARDS_SETTLING_VENUE_LABELS[venueKey] ?? null) : null;
  return { state, names, prop, nominations, settledByLabel };
}

export function awardsRefreshInterval(latest: { event?: { domain?: string; key?: string; status?: string | null; end_date?: string | null }; children?: EventConceptChild[] } | null | undefined, openedAt: number, now = Date.now(), routeKey?: string): number {
  if (latest === null || (latest && latest.event?.domain !== "awards") || (!latest && !routeKey) || latest?.event?.status === "settled" || now < openedAt || now - openedAt >= 30 * 60 * 1000) return 0;
  const edition = /^event:awards:[a-z-]+-(20\d{2})$/.exec(latest?.event?.key ?? routeKey ?? "");
  const year = new Date(now).getUTCFullYear();
  if (!edition || Number(edition[1]) < year || Number(edition[1]) > year + 1) return 0;
  const date = latest?.event?.end_date ? Date.parse(latest.event.end_date) : NaN;
  if (Number.isFinite(date) && (date - now > 24 * 60 * 60 * 1000 || now - date > 12 * 60 * 60 * 1000)) return 0;
  // SWR computes its first interval before asynchronous data exists. A zero at
  // that point never starts polling. Arm only this eligible route's bounded
  // reading window; the first real envelope then supplies all stop conditions.
  if (latest === undefined) return 30000;
  const children = latest.children ?? [];
  if (!children.length || children.every((child) => awardsResult(child).state === "announced")) return 0;
  // Existing live cadence, only while this current/next edition is being read;
  // stop at the30minute reading window, complete own grades, or date/edition exit.
  // Historical unknown editions never acquire perpetual polling.
  return 30000;
}
