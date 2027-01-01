/**
 * TypeScript types for Bain Luck frontend
 */

import type { ConfidenceSignals } from "@/lib/confidence";
// The props section is shared with the tournament hub's match rows — one
// definition of a prop card, not a second copy that agrees today (UX-P152).
import type { MatchProp } from "@/lib/matchDetail";
// #11296: the served shape is declared once, beside the one rule that reads it.
import type { PregameProjection, PregameProjectionUnavailable } from "@/lib/finalForecastComparison";
// Same reasoning as `MatchProp` above: the finished match the by-event route
// serves IS a results-list row, so it is that type and not a copy of it (#2447),
// and the hub's result rows and an event page's settled hero are the SAME fact,
// so they share the one type (#2443).
import type { TournamentResult } from "@/lib/tournamentResults";
import type {
  GroundedCommentaryPayload,
  StoryRankedModulesPayload,
} from "@/lib/storyComposerModules";

/**
 * The `events` table's state vocabulary — ONE definition, because three
 * payloads carried three copies of the same inline union and a fourth carried
 * it as a comment on a bare `string`.
 *
 * `suspended` is new (live/048). It is what a staleness net writes when the
 * clock has run out and nothing that WATCHES the match has said it ended: a
 * rain delay, a match resuming tomorrow, a fixture whose only source went dark.
 * It is deliberately non-terminal and asserts no outcome, so it must never be
 * folded into the finished branch — a suspended match that renders "Final" is
 * the exact defect it exists to prevent (CERT-752: six US Open matches, one of
 * them 1-2 down in sets, were about to be settled and graded off a partial
 * score). Backend ladder and full reasoning: `app/utils/event_completion.py`
 * and EVENT-GRAPH-DOCTRINE §R.
 */
export type EventStatus =
  | "scheduled"
  | "live"
  | "suspended"
  | "completed"
  | "closed";

export interface Sport {
  id: number;
  key: string;
  name: string;
  group: string | null;
}

export interface CurrentOdds {
  bookmaker?: string;
  captured_at: string;
  home_moneyline?: number | null;
  away_moneyline?: number | null;
  home_probability: number | null; // 0.0-1.0
  away_probability: number | null; // 0.0-1.0
  draw_probability?: number | null; // 0.0-1.0 for three-way markets (#13131)
  // UX-P114: the whole percents the card PRINTS for the two probabilities above.
  // A game card draws both sides at once and the feed derives away as `1 - home`,
  // so rounding them independently printed 101 whenever the blend landed on a
  // half-percent (34 of 414 live/upcoming events, 2026-08-21). The decision is made
  // once on the server because four surfaces draw this strip; optional here, and
  // every consumer must fall back to `renderedDuelPercents`, because a cached or
  // pre-deploy payload will not carry it. See contracts/rendered_percent.json.
  home_rendered_percent?: number | null;
  away_rendered_percent?: number | null;
  draw_rendered_percent?: number | null;
  spread: number | null;
  home_spread?: number | null;
  over_under: number | null;
  projected_home_score: number | null;
  projected_away_score: number | null;
  bookmaker_count?: number;
  source?: string;
  // #1854 (UX-P077): `probability_range` was declared here and rendered by
  // nothing. The backend served the SPORTSBOOK min/max beside a hero that is the
  // multi-source blend, so the number this type describes sat outside its own
  // stated range (measured: 0.2813 in 0.6117–0.626). Declaring an unrendered
  // field is what made it a trap — the next person to reach for it would have
  // drawn a hero outside its envelope with every reason to trust the payload.
  // The field is gone from both hero payloads; the type goes with it.
}

export interface HighlightFlags {
  is_live: boolean;
  is_close_matchup: boolean;
  is_blowout: boolean;
  favorite_switched: boolean;
  probability_swing: "major" | "minor" | "stable";
  score_swing: "major" | "minor" | "stable";
  is_starting_soon: boolean;
  is_recently_finished: boolean;
  is_upset: boolean;
  league_tier: number;
}

export interface Highlight {
  score: number;
  reasons: string[];
  label: string | null;
  should_feature: boolean;
  flags: HighlightFlags;
}

export interface OpeningOdds {
  home_probability: number;
  away_probability: number | null;
  spread: number | null;
  over_under: number | null;
  favorite: "home" | "away" | "even" | null;
}

export interface EIMetadata {
  // New EI format
  raw_ei?: number;
  lead_changes: number;
  comeback_factor?: number;
  snapshot_count?: number;
  // Old Pulse format (backward compatibility for pre-migration events)
  heart_rate?: number;
  amplitude?: number;
  arrhythmia?: number;
  vitals?: number;
  time_weight?: number;
}

export interface EIData {
  score: number;           // 1-100 (percentile when available, raw otherwise)
  raw_score?: number;      // 1-100 raw score before percentile mapping
  status: string;          // 'incredible' | 'exciting' | 'competitive' | 'quiet' | 'flat'
  label: string;           // 'Must-Watch', 'Exciting', etc.
  emoji: string;           // 🔥 ⚡ 💪 😐 💤
  metadata?: EIMetadata;
}

// Backward compatibility aliases
export type GEIComponents = EIMetadata;
export type ExcitementData = EIData;
export type PulseComponents = EIMetadata;
export type PulseData = EIData;

export interface ESPNData {
  espn_id?: string;
  game_clock?: string;
  period?: string;
  broadcast?: string;
  win_probability?: number;  // 0.0-1.0, home team
}

export interface TeamData {
  slug?: string | null;
  primary_color: string | null;    // Hex e.g. "#552583"
  secondary_color: string | null;
  logo_small: string | null;       // Small logo URL
  logo_large: string | null;       // Large logo URL
  record: string | null;           // e.g. "34-18"
  standings?: {
    wins?: number;
    losses?: number;
    pct?: string;
    conf_rank?: number;
    div_rank?: number;
    conference?: string;
    division?: string;
    games_behind?: number;
  } | null;
  season_stats?: Record<string, number | string> | null;
  abbreviation?: string | null;
}

export interface Event {
  id: number;
  external_id: string;
  sport: string | null;
  /**
   * The league's display name as the server stores it ("Dutch Eredivisie"),
   * or null when the row has no sport. #4368.
   *
   * Optional because it was added to `_format_event` after the fact and a
   * cached or older payload will not carry it — `getSportLabel` treats a
   * missing name exactly like a raw one and falls back to the key parser, so
   * an absent field degrades to the previous behaviour rather than to blank.
   */
  sport_name?: string | null;
  home_team: string;
  away_team: string;
  commence_time: string;
  // #8841: the venue listed the game before its start was announced, so
  // `commence_time` is a placeholder — print the date, never the clock. Only an
  // explicit `true` suppresses a clock; absent means "print it as before".
  start_is_tbd?: boolean | null;
  // Authoritative finished-event date; prefer over commence_time for FINAL cards
  // to avoid rendering a stale/future date beside a Final badge (Queue #189 §B).
  completed_at?: string | null;
  status: EventStatus;
  home_score: number | null;
  away_score: number | null;
  /** #13000 (`250: A`) — present and `true` when no score source carries this live match. */
  score_source_unavailable?: boolean;
  /**
   * The per-period line under the score, when the authority holds one.
   *
   * Tennis only today, and PRESENT-ONLY: `home_score` on a tennis match is the
   * SET count (`0 – 3`) and this is what those sets were won by, in the same
   * home/away order — `sets: [[3, 6], [4, 6], [1, 6]]` for Alcaraz d. Wu
   * 6-3, 6-4, 6-1. `home_games`/`away_games` are the totals, which is the unit
   * the game-total market on the same page quotes (live/073).
   */
  linescore?: {
    sets: [number, number][];
    home_games: number;
    away_games: number;
    source?: string;
    /**
     * When we last CONFIRMED this line against ESPN's board — not when it last
     * changed (#3242). Present only while the match is in play, because a
     * decided match's line is final and has no freshness to report. The beat is
     * ~10 minutes, so this is what lets the hero say whether the games count is
     * from this minute or the last one; absent means say nothing.
     */
    observed_at?: string;
  } | null;
  /**
   * #4571 — when a writer last READ `home_score`/`away_score` on this row, and
   * which writer read it. NOT when the score last changed: a 0–0 that nobody
   * has looked at in twenty minutes and a 0–0 confirmed eight seconds ago are
   * different facts, and only this field can tell them apart.
   *
   * PRESENT-ONLY, and the two keys travel together or not at all. Absence means
   * *"no writer has read this row's score"*, which is a different statement from
   * *"we read it and it has no age"* — so test membership (`"score_observed_at"
   * in event`) rather than truthiness if you ever need to separate those.
   *
   * Served by `_format_event`, so the detail route and the list routes both
   * carry them. Owned by the LIVE lane (notice 41); the frontend only reads.
   */
  score_observed_at?: string | null;
  score_source?: string | null;
  current_odds?: CurrentOdds;
  bookmaker_odds?: BookmakerOddsDetail[];
  highlight?: Highlight;
  opening_odds?: OpeningOdds;
  prematch_odds?: FeedEventData["prematch_odds"];
  /**
   * #11296 — on a settled row only: each sportsbook's last projected pair
   * before the scheduled start (`/api/events/{id}` and search serve it), or the
   * reason there is none. OPTIONAL: an older or cached payload carries neither.
   * Read only through `finalForecastComparison`.
   */
  pregame_projection?: PregameProjection | null;
  pregame_projection_unavailable?: PregameProjectionUnavailable | null;
  /**
   * #11296 — on a settled SOCCER row only, and only when the row's own stored
   * period says the match ended at full time: the actual score is the
   * 90-minute one. Absent for extra time, penalties, an unknown finish and
   * every other sport. A fact about the score, served whether or not a
   * forecast was found. Read only through `finalScorePeriod`.
   */
  final_score_period?: "regulation" | null;
  /**
   * THE ONE BLEND (standing ruling #1) — the single probability every surface
   * shows for this event. The backend computes it with
   * `compute_aggregate_probability(event)`, the exact same call that produces
   * the Discover card's `current_odds.home_probability` (routes/feed.py:4592)
   * and, on a live game, the pinned right edge of `aggregate_line`. Bind the
   * hero to THIS rather than re-deriving a number per surface: that is what
   * card == hero == chart means in practice (UX-P003).
   *
   * #4797 — DECLARED ON `Event`, NOT ONLY ON `EventDetailResponse`. The hero
   * pair is emitted by BOTH hero arms of `routes/events.py` — the detail route
   * and the list/search formatter — and `/api/events/search` has always served
   * it on its rows. Sitting on the detail interface alone, the type said the
   * opposite, so `EventCard` (which takes an `Event`) could not read a number
   * its own payload was carrying and printed "No price yet" over it. The type
   * was the defect's last line of defence and it was pointing the wrong way.
   * `hero_probability_source` / `hero_settled_result` stay on the detail
   * interface: no `Event` consumer reads them, and moving a key nobody needs is
   * how a type grows claims nothing checks.
   *
   * ⚠️ NOT EVERY LIST ROUTE SERVES THEM: `/api/leagues/{sport_key}` does not
   * (measured 2026-09-19 across eight leagues — the rows carry `current_odds`
   * and no hero), which is why these are optional and why a reader must treat
   * absence as "this route does not say", never as "there is no blend".
   */
  hero_probability?: number;
  /**
   * The away half — or ABSENT because the server withheld it. On a draw-priced
   * sport `routes/events.py` runs the hero through `printable_away` (#6238), so
   * a missing value here means "this figure would be `1 − home`, which on a
   * three-way market is *the home team does not win* wearing the away team's
   * name". A client may not reconstruct it. See `lib/drawPricedWinner.ts`.
   */
  hero_probability_away?: number;
  hero_probability_draw?: number | null;
  event_tags?: string[];
  ei?: EIData;
  /** @deprecated Use `ei` instead */
  excitement?: EIData;
  /** @deprecated Use `ei` instead */
  pulse?: EIData;
  espn?: ESPNData;
  home_team_data?: TeamData;
  away_team_data?: TeamData;
  // #3784 — the four participant-image keys `FeedEventData` has carried since
  // #2919, now served by `_format_event` too, so the SHARED card can draw the
  // same face the feed card draws for the same match. Served for individual
  // sports only: a team sport has crests and these are always null there, so
  // the base formatter omits them rather than null-padding a 500-row list.
  // Optional here for that reason — `undefined` means "team sport", `null`
  // means "we looked and this player has no photo".
  home_image_url?: string | null;
  away_image_url?: string | null;
  home_flag_url?: string | null;
  away_flag_url?: string | null;
  // `updated_at` is the source's STAMPED write time. The API has always sent it
  // (it is what drives the hero's recency decay server-side); it was simply
  // absent from this type, so the live age stamp could not read it. live/034.
  win_probability_sources?: Record<string, { value: number; display_name: string; type: string; color: string; updated_at?: string }>;
  standings_context?: {
    home?: string;   // e.g. "34-18, 2nd East"
    away?: string;   // e.g. "28-24, 7th West"
    stakes?: string; // e.g. "Division rivals — 2 games apart"
  } | null;
  /**
   * #6381 — THE VENUE ALREADY GRADED THIS MATCH, WHILE THE HERO DENIED IT.
   *
   * `venue_settled` is true when the event holds at least one outcome with
   * `is_winner IS TRUE AND resolution_source = 'api_settlement'` — a source
   * that priced the match saying how it went. Served ONLY on rows that are
   * about to print `SUSPENDED_LABEL` and hold no score of their own, so the
   * three states are:
   *
   *   - ABSENT — out of scope; we never asked (a Final, a live game with a
   *     score, anything the page has a better answer for).
   *   - `false` — we asked and nothing has graded it.
   *   - `true` — a source settled its markets.
   *
   * One truthiness test covers all three, which is why it is a plain boolean
   * rather than #5077's present-only shape.
   *
   * `venue_settled_result` is what the venue said about the FULL CONTEST, as
   * a finished sentence, verbatim and unparsed. Two shapes, in precedence
   * order:
   *
   *   1. A graded full-scope SCORE market's outcome NAME — `"Draw 0-0"`
   *      (soccer, `Correct Score`), `"Aryna Sabalenka wins 2-0"` (tennis
   *      sets, `Exact Match Score`).
   *   2. #6739 — when no score market graded, a graded full-scope MONEYLINE
   *      naming one of the two sides, rendered as `"Fiona Crawley wins"`.
   *      This is the same sentence with the score removed, not a new
   *      register, and it is the common case: of the 1,121 `suspended` events
   *      holding a positive grade, 56 carry a score and 265 carry only a
   *      winner. Before #6739 those 265 printed the badge alone under an
   *      89%–11% chart.
   *
   * Null whenever neither graded — 16 graded props still do not add up to a
   * result — and null when two of them disagree, because picking one by sort
   * order would publish a guess. 🔴 Render it as given: the producer refuses
   * `1st Half Correct Score` and `Set 1 Winner` by market CLASS and
   * segment-exact name precisely so no consumer has to know the vocabulary,
   * and a client that parsed it would be the second place that rule lives.
   *
   * ── WHICH PAYLOADS CARRY THEM, MEASURED (#7070) ──
   *
   * On `Event` and not on `EventDetailResponse` since #6739's second half: the
   * LEAGUE rails (`/api/leagues/{sport_key}` — upcoming, recent AND unreported)
   * serve the two keys under these same names, so the shared card renders them
   * wherever that envelope reaches it.
   *
   * ⚠️ AMENDED 2026-09-19 04:1xZ (#7112). The paragraph here used to say
   * `/api/events` — the LIST route `/sports/[key]` reads — does NOT carry them,
   * off an 00:5xZ reading of 11 of 11 `tennis_atp` rows. #7092 shipped that
   * producer at 02:29Z and the sentence expired the same night. Re-measured on
   * `/api/events?sport=tennis_atp&limit=50`: 19 rows, and the keys are served
   * exactly where the producer scopes them —
   *
   *     3 `suspended`   key PRESENT, `venue_settled: true`, each with a result
   *     2 `live`        key absent
   *    14 `scheduled`   key absent
   *
   * The ABSENCE on the other 16 is the contract, not a gap: the keys are served
   * only on rows about to print `SUSPENDED_LABEL`, which is the three-state
   * shape the top of this comment describes. One truthiness test still covers
   * all three, so nothing downstream distinguishes absent from `false`.
   *
   * 🔴 A reading of this field's REACH ages out in hours, not weeks — twice
   * now. Re-measure before quoting the counts above; do not inherit them.
   *
   * Produced by `backend/app/utils/venue_settlement.py` (live lane, PR #6410
   * then #6756); read through `venueSettledSummary` and nowhere else. It
   * decides a winner only where the venue settled one outright: only positive
   * grades are read, so a
   * voided market — where every leg reads as a loss — cannot print a
   * fabricated verdict; a derivative book (set, half, handicap) is refused by
   * class; and an outcome name that reaches BOTH sides, or neither, names
   * nobody rather than guessing.
   */
  venue_settled?: boolean;
  /** @see Event.venue_settled */
  venue_settled_result?: string | null;
  /** #5811 — present (and `true`) only when the venue closed this scoreless
   *  row with no winner. Read through `venueSettledSummary` only. */
  venue_closed_no_winner?: boolean;
  /**
   * #9634 — the server's answer to "has this `scheduled` row's clock run out
   * with nothing reported?" (`event_completion.started_without_result`). It
   * knows what the clock cannot: an ESPN "not started" stamp (#9195) and a
   * StatPal later-session hold (#9613). Served by `/api/events/{id}` and the
   * `/api/events` list; ABSENT on the feed, search and league envelopes, where
   * `lib/eventState` falls back to the clock. Pass it to `hasNoReportedResult`.
   */
  started_without_result?: boolean | null;
  /**
   * #9968 — present (and `true`) only when this `scheduled` row's listed start
   * has passed and ESPN stamped "not begun" within the last 15 minutes. Absent
   * means not established, never "it has started". Served by `/api/events/{id}`,
   * `/api/events` and search; not on the feed. Read through
   * `serverHeldPastKickoff` only.
   */
  authority_not_started?: boolean;
  /**
   * #8515 — the provider's own doubleheader flag and 1-based game number (MLB
   * Stats API `doubleHeader` / `gameNumber`), under the names
   * `TeamGameBrief` already declares. Read through `providerGameNumber` and
   * nowhere else. Optional and they stay optional: absent means "we do not
   * know", never "not a doubleheader", and nothing may infer them from two
   * rows sharing teams and a day (#2866).
   */
  doubleheader?: boolean | null;
  game_number?: number | null;
}

export interface EventsResponse {
  events: Event[];
  count: number;
  next_offset?: number | null;
}

export interface BookmakerOddsDetail {
  bookmaker: string;
  home_moneyline: number | null;
  away_moneyline: number | null;
  home_probability: number | null;
  away_probability: number | null;
  captured_at: string; // When this bookmaker last updated their odds
  spread?: number | null;
  over_under?: number | null;
  projected_home_score?: number | null;
  projected_away_score?: number | null;
}

export interface LeagueContextData {
  league_slug: string;
  league_name: string;
  columns: { key: string; label: string }[];
  league_page_url: string;
  home_team?: {
    cells: Record<string, number>;
    changes_24h: Record<string, number>;
    record?: string | null;
    conference?: string | null;
    sources_available?: string[];
    /** The club's tag, e.g. "LAD" (`league_context.py`). */
    short_name?: string | null;
  };
  away_team?: {
    cells: Record<string, number>;
    changes_24h: Record<string, number>;
    record?: string | null;
    conference?: string | null;
    sources_available?: string[];
    /** The club's tag, e.g. "LAD" (`league_context.py`). */
    short_name?: string | null;
  };
}

export interface EventDetailResponse extends Event {
  current_odds?: CurrentOdds;
  story_ranked_modules?: StoryRankedModulesPayload | null;
  story_commentary?: GroundedCommentaryPayload | null;
  /**
   * #8315 — the pre-game reading the game's CARD prints (Kalshi → Polymarket →
   * sportsbooks, resolved server-side by the same call `/api/feed` uses). Served
   * on settled events only; absent on a cached pre-#8315 payload, where
   * `lib/settledPregameMark.ts` falls back to `opening_odds`.
   */
  prematch_odds?: FeedEventData["prematch_odds"];
  /**
   * "blend" when the aggregate exists, "opening" when only the opening line does,
   * "settled" when the game is over and the hero is the RESULT (Q441/#1495).
   *
   * "settled" is deliberately a new word rather than a reused "blend": every read
   * site that means "a live blended price" gates on the literal string "blend", so
   * a resolved result labelled "blend" would render as "Live · Bain Luck blend" on
   * a finished game. It is set only for `status='completed'` with a real completion
   * timestamp — never for `closed`, whose scores are frozen mid-game and invert the
   * winner (backend/app/utils/settled_hero.py carries the measurement).
   *
   * "final_unresolved" when the game is OVER and nothing named a winner — a `closed`
   * tennis match whose result lives in the tournament container, a row not yet
   * graded. The probability is still served and is still the last captured blend;
   * this value is a claim about what that number MEANS, not a deletion of it. It
   * exists so a client can tell three states apart that a single "blend" collapsed
   * into one: we know the result, we do not know it, and the question is still open.
   *
   * CERT-1942's follow-up `Q441-TYPE-FINAL-UNRESOLVED`. The backend emitted this
   * value one merge before this union learned about it — the two are pinned together
   * by `__tests__/lib/heroProbabilitySourceContract.test.ts`, which fails if the
   * union and `app/utils/settled_hero.py`'s constants drift apart again.
   */
  hero_probability_source?:
    | "blend"
    | "opening"
    | "settled"
    | "final_unresolved";
  /** Present only alongside `hero_probability_source === "settled"`. */
  hero_settled_result?: "home" | "away" | "draw";
  /**
   * #9081 / #9097: how many sportsbooks stand behind the blend hero — `0` when
   * none do (ruling 051 dropped the consensus, or no `betting` input at all).
   * Served only beside `hero_probability_source === "blend"`; `null`/absent
   * means unknown, and the caption keeps its older reading.
   */
  hero_sportsbook_count?: number | null;
  /**
   * #8749 / PR #8758: when the blend behind `hero_probability` was observed —
   * the newest write among the tier-1 sources it folded, carried WITH the value
   * (a cached hero keeps its cached clock). `null` on a non-blend hero or when
   * any admitted source lacked a clock: unknown, never "now". A frame applied by
   * `applyLiveFrame` restamps it with the frame's own `updated_at`. Absent on a
   * payload from before the contract. See `lib/blendObservationClock.ts`.
   */
  hero_probability_observed_at?: string | null;
  /**
   * #9051: `{ "<row id>": rev }` for every row the fold behind `hero_probability`
   * read (cached with it); `rev` follows each row's commit order. Held frames and
   * history edges are ordered against it by commit order, not by price clock.
   * Absent/malformed: no claim. See `lib/foldRevision.ts`.
   */
  blend_fold_revision?: Record<string, number> | null;
  /**
   * #14341 Call 365: computed on `GET /api/events/{id}` — whether the event (or
   * its absorbed twins) holds any stored odds, win-probability, or ESPN row.
   * When `false` on a begun event, the chart card is suppressed from first paint
   * rather than mounting a 642 pt loading box only to delete it after fetch.
   */
  has_price_history?: boolean;
  bookmaker_odds?: BookmakerOddsDetail[];
  ei?: EIData;
  /** @deprecated Use `ei` instead */
  excitement?: EIData;
  /** @deprecated Use `ei` instead */
  pulse?: EIData;
  league_context?: LeagueContextData;
  sport_key?: string;
  box_score_data?: Record<string, unknown>;
  /**
   * #5077 — THE SERVER WITHDRAWING THIS PAGE'S CLAIM TO BE LIVE.
   *
   * Present ONLY when the claim is unbacked, absent otherwise, and that shape is
   * the contract rather than an omission: a moving series and an out-of-scope
   * event both mean "nothing to say here", so there is no `false` to get wrong
   * and no absent-vs-null trap. The whole client test is `if (pinned)`.
   *
   * It exists because the client cannot work this out for itself. The page sees
   * one current number under a stamp that IS fresh — the polls write on
   * schedule, they just write the same value back — so no frontend age rule can
   * see this shape. Only the server can see that the same number came back
   * eleven times over two hours (`backend/app/routes/events.py`,
   * `_pinned_live_probability`, shipped in PR #5445).
   *
   * The fields below are for a probe and for a tooltip that may one day want
   * them. Standing notice 34 keeps them off the page body: the treatment is
   * removing a promise, not printing the reason it was removed.
   */
  live_probability_pinned?: LiveProbabilityPinned;
}


/** @see Event.live_probability_pinned */
export interface LiveProbabilityPinned {
  pinned: true;
  probability: number;
  observations: number;
  span_seconds: number;
  since: string;
}

export interface OddsHistoryPoint {
  timestamp: string;
  home_probability: number | null;
  away_probability: number | null;
  over_under: number | null;
  projected_home_score: number | null;
  projected_away_score: number | null;
  bookmaker: string;
  bookmaker_count?: number; // Number of bookmakers in the aggregate
  // Deduplication fields - for drawing flat lines between data points
  valid_until?: string; // If set, value was constant from timestamp to valid_until
  reading_count?: number; // How many times this value was confirmed
}

export interface BookmakerHistoryPoint {
  timestamp: string;
  home_probability: number | null;
  away_probability: number | null;
  valid_until?: string; // If set, value was constant from timestamp to valid_until
  projected_home_score?: number | null;
  projected_away_score?: number | null;
  /**
   * #10461: `recorded` = stamped at its own capture minute; `synthetic` = an
   * older capture the route re-stamped at its window cutoff. Absent on a
   * payload from before the contract, or when the server refused the instant.
   * Typed as `string` because a client must refuse a value it does not know.
   */
  kind?: string;
  /** #10461: OUR original capture instant (ISO-8601), never a venue trade time. */
  observed_at?: string | null;
}

export interface ScoreHistoryPoint {
  timestamp: string;
  home_score: number;
  away_score: number;
}

export interface ESPNHistoryPoint {
  timestamp: string;
  home_probability: number | null;
  away_probability: number | null;
  home_score: number | null;
  away_score: number | null;
  game_clock: string | null;
  period: string | null;
}

export interface WinProbHistoryPoint {
  timestamp: string;
  home_probability: number | null;
  away_probability: number | null;
  draw_probability?: number | null;
  game_state?: Record<string, unknown>;
  /**
   * #920 / #7878: the backend appends ONE synthetic point at "now" on a live
   * game, carrying the source's last real value. It is a delivery time, not
   * an observation — the chart must never read it as "the source reported
   * this at that minute". Already on the wire; typed here so the consumer can
   * tell it apart.
   */
  live_edge?: boolean;
  /**
   * NOT served on `win_prob_history` points, and never coverage evidence (Codex
   * card-B, #7878: a changed value closes the row at the NEXT reading's time,
   * so it can make a hole look observed). The contract-mode chart does not read
   * it; the pre-contract heuristic still honours it if an old server sends it.
   */
  valid_until?: string | null;
  /**
   * #7878 producer contract (`backend/app/utils/winprob_evidence.py`, live on
   * production since 2026-09-24). ABSENT on a plain reading — nearly every
   * point. Present, it says what the point is: `observed` (a reading that also
   * proves coverage through `covered_through`), `candle` / `price_history` (venue
   * backfill), `live_edge`, `final` (our resolved result) or `terminal_row` (a
   * finished game's last row, rewritten in place). Read only when the response
   * carries `evidence_contract`; see `lib/chartObservationSupport`.
   */
  evidence?: { kind: string; covered_through?: string };
}

export interface WinProbSourceMeta {
  display_name: string;
  type: "model" | "market";
  color: string;
  dash_pattern?: string | null;
  description?: string;
  methodology?: string;
  attribution_url?: string | null;
  attribution_name?: string | null;
  snapshot_count: number;
}

export interface EventHistoryResponse {
  event_id: number;
  home_team: string;
  away_team: string;
  completed_at?: string;
  /**
   * The event's served status when this history was built (`served_event_status`).
   * The page may hold a different, newer status; a reader of both must reconcile.
   */
  status?: string | null;
  history: OddsHistoryPoint[];
  bookmaker_history?: Record<string, BookmakerHistoryPoint[]>;
  score_history?: ScoreHistoryPoint[];
  espn_history?: ESPNHistoryPoint[];
  win_prob_history?: Record<string, WinProbHistoryPoint[]>;
  win_prob_sources?: Record<string, WinProbSourceMeta>;
  scoring_plays?: ScoringPlay[];
  /**
   * Chart period boundaries. `source` (#3348) names the instrument that saw the
   * period: `statpal` | `espn_box` | `win_prob` are measured, `estimated` means
   * nobody observed it and the backend did arithmetic on the scheduled kickoff.
   * Optional because a client may be reading an older payload. Markers that fall
   * off the drawn line are no longer served at all — the server drops them.
   */
  /** #3348 — `source` names the tier that answered (`estimated` = nobody
   * observed it); `precision`/`not_before` ride only on observed transitions.
   * See `ServedPeriodMarker` in `lib/periodMarkers.ts`. */
  period_markers?: Array<{
    timestamp: string;
    period: string;
    source?: string;
    precision?: string;
    not_before?: string | null;
  }>;
  aggregate_line?: Array<{ timestamp: string; home_probability: number }>;
  /**
   * #3911: true iff the backend PINNED the last point of `aggregate_line` — i.e.
   * iff that point is a claim about NOW rather than a real past bucket. It is
   * the server's answer to "may this edge be replaced by the hero the page was
   * served?", and the client must not re-derive it: the rule has four arms and
   * two disagreeing owners for "settled". See `lib/chartEdgePin.ts`.
   */
  blend_edge_pinned?: boolean;
  /**
   * #8749 / PR #8758: when the pinned edge's PRICE was observed. The edge's own
   * `timestamp` is the serve minute, which says nothing about how new its value
   * is, so it must never be ordered against a real observation clock. `null`
   * when there is no pin or its provenance is incomplete; absent on a payload
   * from before the contract.
   */
  blend_edge_observed_at?: string | null;
  /**
   * #9051: the `blend_fold_revision` of the fold snapshot the pinned edge comes
   * from — the same vector the detail hero carries, so the two order by commit.
   * Absent/malformed: no claim. See `lib/foldRevision.ts`.
   */
  blend_edge_fold_revision?: Record<string, number> | null;
  /**
   * #10090: `{ "<row id>": rev }` — a COMPLETE fresh build read every series it
   * draws after each listed row reached that revision. Null on a cached,
   * partial or doubtful build. Read ordering only, whether or not an edge is
   * pinned: never a value, clock, chart point or pin. See `lib/reconcileControl.ts`.
   */
  history_fold_revision?: Record<string, number> | null;
  /**
   * #6948: true iff the backend ACTUALLY removed points before kick-off, i.e. iff a second request
   * without `range=since_start` would answer with more. `false` on every payload served without the
   * parameter, and optional because a client may be reading an older payload.
   *
   * This is the server's answer to "is what I am holding the whole journey?", and the client must
   * not re-derive it by looking for points older than `commence_time`: a series can legitimately
   * have none, which is indistinguishable from a trim. The event page latches on this to decide
   * whether the chart's "All" range still owes a re-fetch.
   */
  pre_window_omitted?: boolean;
  /**
   * #7878 / #8215: true iff `commence_time` is an actual kick-off. `false` means the hour came out
   * of a venue column that is the match's expected END — Kalshi's `occurrence_datetime`, which is
   * byte-identical to `expected_expiration_time` and sits ~2h after a tennis match finishes.
   * Optional because a client may be reading an older payload.
   *
   * A statement about PROVENANCE, and the client must not re-derive it from the points: which venue
   * column the hour came from, and whether one of the serve-time recoveries (#5905 soccer pad,
   * #6568 combat-card ticker date) has since moved it, is invisible in the series. Same reason
   * `pre_window_omitted` is served rather than inferred. Measured on production over the 48h to
   * 2026-09-23: 139 of 208 `kalshi`-clocked events (66.8%) were already decided before their own
   * stored start, against 0.0% for `espn`.
   *
   * The charts read it to decide whether `commence_time` may be used as the "Since Start" cut.
   */
  commence_time_is_kickoff?: boolean;
  /**
   * #7878: served once per response by a server that classifies
   * `win_prob_history` points (`{v: "7878.v1", resolution_s: 300}`). Its absence
   * means the per-point `evidence` keys do not exist and the chart keeps its
   * pre-contract behaviour. `resolution_s` is the display evidence resolution G —
   * not a freshness SLA.
   */
  evidence_contract?: { v: string; resolution_s: number };
  points: number;
  espn_snapshot_count?: number;
  pm_spread_data?: {
    implied_spreads: Record<string, {
      /** Betting-line sign: negative = HOME favoured. */
      spread: number;
      /** Chart axis: positive = HOME leading. Always `-spread` (#3948). */
      home_margin?: number;
      confidence: number;
      contracts: Array<{ threshold: number; probability: number }>;
    }>;
    implied_totals: Record<string, {
      total: number;
      confidence: number;
      contracts: Array<{ threshold: number; probability: number }>;
    }>;
    projected_final?: {
      home_score: number;
      away_score: number;
      spread_source: string;
      total_source: string;
      spread_sources?: string[];
      total_sources?: string[];
    };
  };
}

/**
 * #4974 slice 1 — `GET /api/events/{id}/publications`. One vertex per recorded
 * blend checkpoint, in `rev` order. `t` is `recorded_at`, stamped at insert
 * before commit (`time_basis`): a checkpoint, never a publication, delivery or
 * receipt time, and `t` may be non-monotonic across `rev`. `p` is the HOME blend
 * probability (0–1), the same orientation as `aggregate_line`. Read through
 * `lib/publicationJourney.ts` only.
 */
export interface PublicationVertex {
  rev: number;
  t: string;
  p: number;
}

export interface EventPublicationsResponse {
  event_id: number;
  schema_version: number;
  time_basis: string;
  truncated: boolean;
  vertices: PublicationVertex[];
}

export interface ScoringPlay {
  timestamp: string;
  description: string;
  short_text?: string;
  team: string;
  type: string;
  home_score: number | null;
  away_score: number | null;
  period?: string | null;
  clock?: string | null;
}

/** Data emitted by OddsChart when the user hovers/scrubs */
export interface ActiveChartPoint {
  timestamp: string;
  homeProb: number;
  awayProb: number;
  homeScore?: number | null;
  awayScore?: number | null;
  period?: string | null;
  clock?: string | null;
  /** True when `clock` was carried forward from an earlier snapshot (gap-filled
   * minute) rather than observed at this point — render it as approximate (#925). */
  clockApprox?: boolean;
  /**
   * #925 — WHEN each half of the readout was last OBSERVED, and whether the
   * value shown here was carried to this point rather than seen at it.
   *
   * Three independent pairs, because the three fields are observed by
   * different rows: MLB serves a period with no clock, ESPN emits score-only
   * rows, and a clock-only row is the normal mid-period shape. A single shared
   * "state was observed at" would let a period-only row refresh the age of a
   * clock it never saw, and a clock-only row present a stale period as fresh.
   *
   * Absent means "this producer does not date its state" — the readout then
   * behaves exactly as it did before #925's dating layer.
   */
  periodObservedAt?: string | null;
  periodApprox?: boolean;
  clockObservedAt?: string | null;
  scoreObservedAt?: string | null;
  scoreApprox?: boolean;
  /**
   * #3459 — is `homeProb`/`awayProb` a READING, or the layout placeholder?
   *
   * `computeLastChartPoint` has to hand back numbers (the field is not nullable
   * and every scrub point genuinely has one), so when no source has a
   * probability it used to fall back to a bare `0.5` and nothing downstream
   * could tell that apart from a market that really is pick-'em. UNKNOWN and
   * EVEN shared one value domain, so each consumer had to re-guess: the hero
   * sniffed for the literal `0.5` and suppressed itself, `GamePlayCard` never
   * learned the trick and printed "50% — 50%" on an event with zero markets and
   * zero odds snapshots.
   *
   * Optional and absent-means-true on purpose: every existing producer —
   * OddsChart's scrub handler above all — keeps its current meaning untouched,
   * and only the one call site that fabricates a value has to say so.
   */
  probKnown?: boolean;
  scoringPlay?: ScoringPlay | null;
  /**
   * #4571 — THE CLOCK OF THE SCORE THIS POINT ACTUALLY CARRIES, or null when it
   * cannot be dated honestly.
   *
   * `timestamp` above is NOT this. The two are resolved by independent cascades:
   * `timestamp` falls through `lastEspn -> lastWp -> lastHist`, while
   * `homeScore` falls through `lastEspn -> event.home_score`. When there is no
   * ESPN row they come apart, and `timestamp` becomes a PRICE snapshot's clock
   * sitting beside a score off the event row. Measured by live/146 on production
   * event 15298476: 0 espn_history rows, so the score was the event row's `2`
   * while `timestamp` was Kalshi's price stamp. Dating the score with that is
   * the exact defect #4571 exists to kill, wearing a face that reads correct.
   *
   * So this field is derived from PROVENANCE, not position, and it is null
   * whenever any rendered side's age is unknown — an absence must not be dated
   * (#3473). `scoreFrom` names the arm it came from.
   */
  scoreStamp?: string | null;
  /**
   * Which cascade ARM supplied the score `scoreStamp` dates — an array, not a
   * writer.
   *
   * **`"history"` DELIBERATELY DOES NOT SAY "espn", AND THAT IS THE WHOLE POINT
   * OF THE NAME.** It was `"espn"` for one commit. live/147 measured why it
   * cannot be: `routes/events.py:15649` appends MLB Stats API and `stat_model`
   * rows into `espn_history` with no origin key, shaped exactly like ESPN rows,
   * then sorts by timestamp — and the supplement is dense (~50–130 points) where
   * ESPN is sparse (2–16). On **8 of 15** recent scoring MLB events the last row
   * — the one this cascade reads — is a supplement. `scoreStamp` is still
   * correct on those rows, because the row carries its own timestamp; only a
   * label naming ESPN would have lied.
   *
   * So this field answers "which array did the number come out of", which is all
   * the client can honestly know, and it is NOT an attribution. Do not render it.
   * If the badge should ever name the writer, that needs a `source` key on the
   * supplemented rows — live's, not ours — and even then it would not be this
   * field: backend `score_source` describes who wrote `events.home_score`, which
   * is the `"event"` arm only. A single "from X" string spanning both arms is a
   * third concept, not a rename.
   *
   * `"mixed"` is real and not defensive padding: the home and away arms resolve
   * independently, so the history array can hold one side and not the other, and
   * the pair is then only as current as its older half.
   */
  scoreFrom?: "history" | "event" | "mixed" | null;
}

export interface SportsResponse {
  sports: Sport[];
}

export interface BookmakerOdds {
  key: string;
  home_moneyline: number | null;
  away_moneyline: number | null;
  home_probability: number | null;
  away_probability: number | null;
  spread: number | null;
  over_under: number | null;
}

export interface LiveOddsEvent {
  event_id: string;
  home_team: string;
  away_team: string;
  commence_time: string;
  bookmakers: BookmakerOdds[];
}

export interface LiveOddsResponse {
  sport: string;
  events: LiveOddsEvent[];
  count: number;
}

// Futures/Outrights types
/** #698 — `app/utils/settlement_display.py`; `basis` names stored evidence, never a venue conclusion. */
export interface SettlementDisplay {
  /** `void` (#12656): the venue settled the whole market and named no winner. */
  verdict: "won" | "lost" | "unknown" | "void";
  basis: string;
}

export interface FuturesOutcome {
  rendered_percent?: number | null;
  /** A display-only bound, without a current probability. */
  probability_bound?: string;
  /** Venue-graded elimination on an otherwise open field. */
  is_out?: boolean;
  /** Kalshi rows only: nobody is offering to buy this option, so a number here
   *  is what a seller asks and an upper limit, not a probability. */
  kalshi_no_bid?: boolean | null;
  id: number;
  name: string;
  probability: number | null;
  american_odds: number | null;
  rank: number | null;
  rank_change_24h: number | null;
  probability_change_24h: number | null;
  movement: number | null; // alias for probability_change_24h in list view
  opening_probability: number | null;
  opening_american_odds: number | null;
  is_winner: boolean | null;
  /**
   * Which settlement process graded this outcome, or `null` for "nobody did".
   *
   * #4788/#4783. `is_winner` is `boolean NULL DEFAULT false`, so a row that was
   * never graded is indistinguishable from one graded a loser — the never-graded
   * cohort carries exactly `is_winner: false, resolution_source: null`. This is
   * the only field that separates them, so the verdict branches read it and not
   * `is_winner` alone (`outcomeRowVerdict` in `components/futures/OutcomeRow`).
   *
   * OPTIONAL on purpose, and the three states are distinct. A `string` is a
   * grade; a served `null` is "nobody graded this"; ABSENT is "this payload
   * cannot say" — which is what the old serialiser returns for the length of
   * every deploy, since Vercel ships ahead of Heroku. `outcomeRowVerdict`
   * therefore withholds on `=== null` only, and absent keeps prior behaviour.
   */
  resolution_source?: string | null;
  /**
   * #698 — what this settled row may SAY about its result, from the server's
   * read of the STORED row. Resolved Polymarket detail payloads only, and then
   * on every row. `unknown` means no result is printed at all — not Lost, not
   * 0% — and the row's finite price is a last recorded one. ABSENT means an
   * older server; `lib/settledResultDisplay` owns that fallback. Never nulls or
   * replaces `is_winner` / `resolution_source` on the wire.
   */
  settlement_display?: SettlementDisplay | null;
  /**
   * #8842/#8863 — `/api/events/search` only. A card recalled through an OUTCOME
   * name pins that outcome into its LAST row when the probability cut left it
   * out, and stamps it `query_match: true` plus `matched_rank`: its place on the
   * whole board by price, not its row index. Absent on every other row and every
   * other payload.
   *
   * #14073 — a live price patch keeps `matched_rank` true, and sets it to null
   * when the place can no longer be known (`matchedOutcomeRepriced`). Null means
   * "print no place for this row", not "count the row's index".
   */
  query_match?: boolean;
  matched_rank?: number | null;
  last_updated: string | null;
  /** When this price last moved; `last_updated` is when it was last read. Null
   *  when nobody has seen it move, absent from an older server. */
  price_changed_at?: string | null;
  /**
   * #9387/#10224 — `representation=verified_title` only. This outcome's actual
   * current contributors (`odds_api` · `kalshi` · `polymarket`), the oldest
   * included observation, and the resolver rule that produced `probability`.
   * Absent on every source-mode payload; read through `lib/verifiedTitleDetail`,
   * which refuses malformed values rather than trusting them.
   */
  contributing_sources?: string[];
  observed_at?: string | null;
  aggregation_rule?: string | null;
}

/** #10298: the game a search row is the Polymarket listing of, and how many questions it holds. */
export interface RelatedGameListing {
  event_id: number;
  question_count: number;
}

/** #14073 — see `FuturesMarket.matched_outcome`. The server's contract is the
 *  docstring of `backend/app/utils/search_matched_outcome.py`. */
export interface SearchMatchedOutcome {
  /** The option's id: the id of its row in `top_outcomes`. */
  id: number;
  name: string;
  /** 0 to 1, the number that row printed when the answer was built. A
   *  probability and nothing else: the field carries no betting price. A live
   *  price patch keeps it equal to the row's (`matchedOutcomeRepriced`). */
  probability: number | null;
  /** Its place on the board by price; 1 is the leader. Null when not known,
   *  which a live price patch on part of a board can make it. */
  rank: number | null;
  /** The registry's thing it was matched through, or null for a match by words. */
  entity_id: number | null;
}

export interface FuturesMarket {
  id: number;
  name: string;
  description: string | null;
  sport: string | null;
  sport_name: string | null;
  category: string | null;
  llm_sport_category: string | null;
  // #1541: "withdrawn" = the provider stopped offering it. Not a settlement.
  status: "open" | "resolved" | "closed" | "withdrawn";
  source: string | null;
  external_id: string | null;
  /**
   * The canonical shape field (`FuturesMarket.market_type`, #194). Every surface
   * keys its render kernel off this ONE value — see `lib/marketShape.ts`. Optional
   * because older payload shapes (and the ~70k pre-backfill resolved rows) omit it;
   * `resolveShape()` owns the fallback, callers must not re-derive shape themselves.
   */
  market_type?: string | null;
  mutually_exclusive: boolean;
  commence_time: string | null;
  resolution_date: string | null;
  top_outcomes?: FuturesOutcome[];
  /**
   * #14073 — `/api/events/search` only: the option the search names on this
   * market, when it is not the board's own leader. `stanford march madness`
   * reaches a champion board of seventy schools; this is Stanford. Null or
   * absent when the search names no option here, when that option already
   * leads, on a threshold ladder, and when it has no price to print. When
   * present, the same option is `top_outcomes[0]` (`query_match: true`) and the
   * board's leader follows it. Read it through `lib/searchMatchedOutcome`.
   */
  matched_outcome?: SearchMatchedOutcome | null;
  /**
   * #14073 — never served; set on a Search card by `lib/searchFuturesStream`.
   * The newest prices the live price book holds for options of this board that
   * the card does NOT list (null = withheld), highest first. A live answer can
   * carry an option the card never showed, and once it is priced above a listed
   * row that row is one place lower on the board than the rows alone say: the
   * named option's place (`matchedOutcomeRepriced`) and the card's row badges
   * (`FuturesCard`) both count these. Absent when the book holds none.
   */
  live_unlisted_prices?: (number | null)[];
  /**
   * #14073 — never served; set beside `live_unlisted_prices`. True when the book
   * knows an option of this board has a newer price than the one it last held
   * and was not sent that price (a live answer prices only its top options, but
   * dates every option). The option may be one the card does not list, or a row
   * of the card, which stays drawn at the last price it was sent. Where it now
   * stands is not known, so nothing on the card states a place while this is
   * set: not the named option's line, not a row badge, not "<name> leads".
   */
  live_place_unknown?: boolean;
  outcomes?: FuturesOutcome[];
  outcome_count: number;
  bookmakers?: string[];
  category_tags?: string[];
  created_at: string | null;
  updated_at: string | null;
  /**
   * #6018 — when the PRICES this payload carries were last written, as opposed
   * to `updated_at` above, which is when the market ROW was touched. Different
   * passes write the two, so they disagree by months in both directions; the
   * card's age pip reads this one via `lib/futuresCardPriceAge`.
   *
   * OPTIONAL, and absent is a third state, not a synonym for null: only
   * `/api/events/search` computes it (the detail payload carries per-outcome
   * `last_updated` instead, which the same helper folds), and Vercel ships
   * ahead of Heroku, so every deploy has a window where it is missing.
   */
  prices_updated_at?: string | null;
  /**
   * #5516 — the row's own tier (1 championship … 5 props/other), computed by
   * `compute_market_tier` from the market NAME. Carried here because it is the
   * only field that can contradict `category`, which Polymarket's poller sets to
   * `championship` for every sport-tagged row (see `marketCategoryLabel`).
   *
   * OPTIONAL, and absent is a third state, not a synonym for null: Vercel ships
   * ahead of Heroku, so every deploy has a window where an older payload omits
   * it. The chip's contradiction test reads an explicit 5 only, so that window
   * keeps today's behaviour rather than silently suppressing every chip.
   */
  market_tier?: number | null;
  /**
   * #8906 — the kickoff of the game this market is LINKED to (the event's
   * `commence_time`), served by `/api/events/search` only. For a Kalshi game
   * prop `resolution_date` is the venue's settlement date, ~2 days after the
   * game, so a search answer dated by it read `Sep 29` under a GAMES row for the
   * same game reading `Tomorrow`.
   *
   * OPTIONAL, and absent is a third state: an unlinked market (Fed, elections,
   * championships) never carries the key, and Vercel ships ahead of Heroku, so
   * an older payload omits it too. Absent keeps the settlement-date label.
   */
  event_commence_time?: string | null;
  /**
   * #10298 — set by `/api/events/search` and `/api/events/typeahead` only when this
   * row is Polymarket's mixed listing for a game that is ALSO in the same response.
   * Beside its own game the listing is a link to more questions on that game with
   * no percentages (#10089's rule), because its team-win leg printed a second,
   * disagreeing favourite next to the game card. Absent keeps today's render.
   */
  related_game_listing?: RelatedGameListing | null;
  source_count?: number;
  group_id?: string | null;
  canonical_market_key?: string | null;
  hook_description?: string | null;
  image_url?: string | null;
  // B7 (L2-91): up-link mesh — the richer event-concept page + competition hub this
  // market belongs to (null where no mapping exists). Server-derived so links resolve.
  event_concept_key?: string | null;
  // #1541: provider edition year of an odds_api board's current quotes (null when
  // no verified provider event names one). Titles the board via `editionTitle`.
  edition_year?: string | null;
  hub_slug?: string | null;
  // L2-94: mesh fallbacks below the hub — themed section page (politics/economics/
  // weather/entertainment) then a hub-less sport's sport page (soccer, …).
  category_page?: string | null;
  sport_page_key?: string | null;
  /** #15378: count of withheld outcome prices and explicit no-recent-probability flag for search rows. */
  prices_withheld?: number | null;
  no_recent_probability?: boolean | null;
  /** #15578: server-computed chance or gap metadata on number-search results. */
  number_search?: SearchCardNumberMeta | null;
}

// ---------------------------------------------------------------------------
// Futures group (cross-source comparison + threshold variants)
// ---------------------------------------------------------------------------

export interface FuturesGroupSourceMarket {
  id: number;
  name: string;
  source: string;
  external_id: string | null;
  status: string;
  outcome_count: number;
  group_type: string | null;
  group_position: number | null;
  canonical_market_key: string | null;
  outcomes: {
    id: number;
    name: string;
    probability: number | null;
    american_odds?: number | null;
    source: string;
  }[];
}

export interface FuturesGroupThresholdOutcome {
  outcome_id: number;
  name: string;
  probability: number | null;
  threshold_value: number;
  threshold_unit: string;
  threshold_direction: string;
  source: string;
}

export interface FuturesGroupResponse {
  group_id: string;
  group_title: string;
  group_type: string | null;
  market_count: number;
  markets: FuturesGroupSourceMarket[];
  threshold_groups: Record<string, FuturesGroupThresholdOutcome[]>;
  sources: string[];
}

export interface FuturesGroupSummary {
  group_id: string;
  group_type: string | null;
  market_count: number;
  representative_name: string;
  representative_id: number;
  sources: string[];
  last_updated: string | null;
}

export interface FuturesGroupsListResponse {
  total: number;
  offset: number;
  limit: number;
  groups: FuturesGroupSummary[];
}

// ── GROUPED FEED TYPES ──

export interface StatPropLine {
  id: number;
  name: string;
  probability: number | null;
  threshold_value: number;
  threshold_direction: string;
  source: string;
}

export interface StatPropFeedItem {
  type: "stat_prop";
  group_key: string;
  player_name: string;
  stat_category: string;
  lines: StatPropLine[];
  market_count: number;
  /** ESPN player ID for headshot lookup */
  espn_player_id?: string;
  /** Sport key for ESPN headshot path */
  sport_key?: string;
  /** Event matchup, e.g., "BOS @ MIA" */
  event_matchup?: string;
  /** Event start time (ISO string) */
  event_time?: string;
}

export interface PlayoffStage {
  id: number;
  name: string;
  stage_name: string;
  stage_order: number;
  probability: number | null;
  source: string;
}

export interface PlayoffProgressionFeedItem {
  type: "playoff_progression";
  group_key: string;
  entity_name: string;
  stages: PlayoffStage[];
  market_count: number;
}

export interface ThresholdPoint {
  id: number;
  name: string;
  probability: number | null;
  threshold_value: number;
  threshold_unit: string;
  threshold_direction: string;
  /**
   * UX-1052 item 2 — an explicit rung label supplied by the backend, used
   * verbatim when present. Exact-score rows carry the scoreline ("2–3"); a
   * threshold row omits it and the client formats "≥ N" from the numbers.
   */
  label?: string | null;
}

export interface ThresholdFeedItem {
  type: "threshold";
  /**
   * UX-1052 item 2 — what KIND of question this ladder is. Absent on rows
   * served by an older backend, which are thresholds by construction.
   */
  kind?: "threshold" | "exact_score";
  group_key: string;
  title: string;
  points: ThresholdPoint[];
  outcome_count: number;
}

/**
 * UX-1052 item 3 — one tournament's placement questions as ONE grid card
 * (players down, markets across), replacing the five near-identical cards
 * Alex found for the Omega European Masters.
 */
export interface PlacementGridFeedItem {
  type: "placement_grid";
  group_key: string;
  /** The tournament — the question context the grid is never shown without. */
  title: string;
  columns: { key: string; label: string }[];
  rows: { name: string; values: Record<string, number | null> }[];
  /** How many players the real field has, when the card shows a slice of it. */
  row_total: number;
  market_count: number;
  sources: string[];
}

export interface UngroupedMarketFeedItem {
  type: "market";
  market: {
    id: number;
    name: string;
    source: string;
    category: string | null;
    sport: string | null;
    outcomes: {
      id: number;
      name: string;
      probability: number | null;
      american_odds?: number | null;
    }[];
  };
}

export type GroupedFeedItem =
  | StatPropFeedItem
  | PlayoffProgressionFeedItem
  | ThresholdFeedItem
  | PlacementGridFeedItem
  | UngroupedMarketFeedItem;

export interface GroupedFeedResponse {
  feed: GroupedFeedItem[];
  total_grouped: number;
  total_ungrouped: number;
  group_counts: {
    stat_prop: number;
    playoff_progression: number;
    threshold: number;
    exact_score?: number;
    placement_grid?: number;
    // #4153 — Polymarket container groups folded into one field card. Optional
    // because a cached payload written before that deploy has no such key.
    container_field?: number;
  };
}

export interface FuturesMarketsResponse {
  markets: FuturesMarket[];
  count: number;
}

export interface FuturesMarketDetailResponse extends FuturesMarket {
  /** Verified title board to open for this alternate market address. */
  canonical_market_id?: number | null;
  outcomes: FuturesOutcome[];
  outcome_prices_are_independent?: boolean;
  /** 559 A: the page withheld the only usable quote on a board of three or more choices. */
  lone_quote_withheld_outcome_id?: number;
  display_category?: string;
  /** #8892: on a game container, the id of the match-winner outcome a hero leads
   *  with. Null everywhere else; absent on builds before #8894. */
  lead_outcome_id?: number | null;
  /** #11942: true when cumulative ladder rungs are out of order on an open market;
   *  every venue rung stays in `outcomes` with its `last_updated`, while the
   *  detail page refuses the ladder drawing and lists the rungs plainly. */
  ladder_treatment_refused?: boolean;
  /** #10165: on a Polymarket game container, the game it is the container OF —
   *  the page sends the reader there. Null everywhere else; absent on builds
   *  before #10173. */
  container_of_event_id?: number | null;
  /** #14658: on a single-date container_member, its parent `field` ladder
   *  (same `group_id`). Absent when none or not a single-date member. */
  parent_ladder?: { id: number; name: string } | null;
  /** #15292: another venue's open next-team board for the same player, which
   *  Search folded under one row. `closes` is that board's own closing date.
   *  Absent when there is none. */
  related_board?: { id: number; closes: string | null };
  /** #9387/#10224 — the EFFECTIVE representation, present only when the caller
   *  opted in. Absent ⇒ source (old server, or a caller that did not ask). */
  representation?: FuturesRepresentation;
  question_identity?: FuturesQuestionIdentity | null;
  /** Market-wide union of the outcomes' contributors — metadata only. */
  contributing_sources?: string[];
  /** Why an opted-in response is source mode (`anchor_missing`, …). */
  representation_fallback?: string;
  /** The registered contract terms differ only in the case named here. */
  settlement_note?: string | null;
}

/** #9387 — `/api/futures/{id}` and `/probability-timeline` opt-in vocabulary. */
export type FuturesRepresentation = "source" | "verified_title";

export interface FuturesQuestionIdentity {
  competition: string;
  edition: string;
  question: string;
}

/** The basis of the history points actually served. */
export type FuturesHistoryBasis =
  | { kind: "single_source"; source: string; market_id: number }
  | { kind: "combined"; market_id: number };

export interface FuturesHistoryPoint {
  timestamp: string;
  probability: number | null;
  american_odds: number | null;
  bookmaker: string;
  /** #683 — present only on a point recovered from Kalshi's archive
   *  (`"kalshi_archive"`). Such a point is an interval: `timestamp` is its
   *  close, `interval_start` its open. Live points carry none of these.
   *  #7351 — `"venue_history"` on a point from the venue's history bank. */
  provenance?: string;
  interval_start?: string;
  period_minutes?: number;
  price_basis?: "traded_interval" | "quote_only" | string;
}

export interface FuturesOutcomeHistory {
  /** Presentation metadata from canonical detail; never a verdict on historical points. */
  current_price_available?: boolean;
  outcome_id: number;
  name: string;
  history: FuturesHistoryPoint[];
  /** Whether this participant has been eliminated (probability stayed at ~0%) */
  eliminated?: boolean;
  /** ISO timestamp when the participant was first detected as eliminated */
  eliminated_at?: string | null;
}

/** #683 — what a `range=full` history read actually covered. Every field is
 *  the server's; the client reads it, never infers it from the points. */
export interface FuturesHistoryRange {
  requested: "full" | string;
  /** The first drawn archive interval's start when it precedes the live
   *  window, else the live window's start. ISO. */
  window_start?: string | null;
  /** Why it began there. Live captures stay inside `hours`, so never the market's open. */
  window_start_basis?: "archive_first_interval" | "hours" | string | null;
  /** The store's own word: "complete" only when every charted outcome has a
   *  complete import; null when no charted outcome has one. */
  archive_coverage?: "complete" | "incomplete" | string | null;
  /** The venue's open, ISO, when the plan knows it. */
  archive_venue_open?: string | null;
  /** Lines whose read was span-sampled to stay bounded (never tail-cut). */
  thinned_outcomes?: number[] | null;
  /** "partial" when archive intervals whose overlap with our own captures
   *  could not be decided inside the read budget were left out. Absent (older
   *  server) = complete. */
  served_history?: "complete" | "partial" | string | null;
  /** Counts of what `partial` left out — logs and tests only, never printed. */
  unresolved_withheld?: { archive_intervals?: number; venue_points?: number } | null;
}

export interface FuturesHistoryResponse {
  market_id: number;
  market_name: string;
  history_basis?: FuturesHistoryBasis;
  hours: number;
  /** Actual time window used (may be wider than `hours` if auto-extended for sparse data) */
  actual_hours?: number;
  /** #683 — the server's account of a `range=full` read (lib/historyRange.ts).
   *  Absent from a server that does not know the option, and on every other
   *  request, so absence means "the `hours` window, exactly as before". */
  history_range?: FuturesHistoryRange | null;
  outcomes: FuturesOutcomeHistory[];
  /** Round/phase boundaries for chart reference lines (from DataGolf round_history) */
  round_boundaries?: { timestamp: string; label: string }[] | null;
  /** Live leaderboard data (from DataGolf metadata) */
  leaderboard?: DataGolfLeaderboardEntry[] | null;
  /** Total data points across all outcomes (for sparse data detection) */
  total_data_points?: number;
  /** True if the backend auto-extended the time window beyond the requested hours */
  auto_extended?: boolean;
  /** True if fewer than 10 total data points (very sparse) */
  sparse?: boolean;
  /** #683 — the server's account of what the Kalshi archive served, present only
   *  when the archive store answered. Metadata: the chart labels archive points
   *  from the points themselves (`lib/archiveHistory.ts`), never from this block. */
  archive_history?: {
    state: string;
    points_served: number;
    observed_from?: string | null;
    observed_through?: string | null;
    /** Intervals left out because their live overlap was undecided. */
    withheld_unresolved_overlap?: number;
    /** Machine-keyed refusals (`overlap_admission` / `live_overlap_unresolved`). Never rendered. */
    refusals?: { scope?: string; reason?: string }[];
  };
  /** #883 — the server's account of the venue-history reader (`describe()` in
   *  routes/futures.py). Only `fill` is read: "requested" / "already_claimed"
   *  mean a background fill is in flight (lib/futuresHistoryFill.ts). */
  venue_history?: {
    state?: string;
    points_served?: number;
    fill?: string | null;
    fill_status?: string | null;
  } | null;
}

/** DataGolf leaderboard entry stored in FuturesMarket.metadata.leaderboard */
export interface DataGolfLeaderboardEntry {
  dg_id: number;
  name: string;
  position: string | null;
  total_score: number | null;
  today_score: number | null;
  thru: string | null;
  current_round: number | null;
}

export interface FuturesMover {
  outcome_id: number;
  name: string;
  market_id: number;
  market_name: string | null;
  current_probability: number | null;
  probability_change_24h: number | null;
  current_american_odds: number | null;
  rank: number | null;
  rank_change_24h: number | null;
}

export interface FuturesMoversResponse {
  movers: FuturesMover[];
  timeframe_hours: number;
}

// Related futures types
export interface RelatedFuture {
  market_id: number;
  market_name: string;
  clean_label?: string;
  display_category?: string;
  merge_group?: string | null;
  playoff_stage?: string | null;
  playoff_stage_type?: string | null;
  stage_order?: number | null;
  market_tier: number | null;
  category: string | null;
  source: string | null;
  outcome_id: number;
  outcome_name: string;
  probability: number | null;
  american_odds?: number | null;
  probability_change_24h: number | null;
  opening_probability: number | null;
  rank: number | null;
  relevance_score: number;
  relevance_reason: string;
  last_updated: string | null;
  next_update_expected: string;
  resolution_date: string | null;
  bookmaker_count?: number;
  all_sources?: string[];
  // #1986: set when two sources answering ONE question were merged through the
  // standing blend into this single row. Distinct from bookmaker_count, which
  // counts books inside a single source's own aggregate.
  source_count?: number;
  matched_player?: {
    name: string;
    espn_id?: string;
    headshot?: string;
  };
  team_logo?: string;
}

export interface SeriesMarketOutcome {
  outcome_id: number;
  name: string;
  probability: number | null;
  probability_change_24h: number | null;
  /** #9919: the leg's question is answered (`_outcome_is_settled`, #3868). Absent
   *  on a payload older than the field reads as not settled. */
  settled?: boolean;
  /** True won, false lost, null nobody has looked. Only read when `settled`. */
  is_winner?: boolean | null;
  /** #9715: explicit settled state ("Won" | "Lost") preserved against live movement. */
  settled_state?: "Won" | "Lost" | null;
  /** #9715: during-game baseline status and labeled game-start movement. */
  baseline_status?: "ok" | "missing_baseline" | "pre_game" | "settled_preserved";
  baseline_kind?: "game_start" | null;
  baseline_label?: string | null;
  baseline_probability?: number | null;
  baseline_at?: string | null;
  movement_since_baseline?: number | null;
  movement_percentage_points?: number | null;
  market_open_probability?: number | null;
  market_open_label?: string | null;
}

export interface SeriesMarket {
  market_id: number;
  market_name: string;
  source: string | null;
  status: string | null;
  resolution_date: string | null;
  outcomes: SeriesMarketOutcome[];
  /** #9715: 3-family classification and distribution contract. */
  series_family?:
    | "series_winner"
    | "exact_series_score"
    | "series_total_games"
    | "series_spread"
    | "other_series";
  series_family_label?: string;
  distribution_kind?: "exhaustive" | "independent_binary";
  exhaustive?: boolean;
  normalize_to_unit_sum?: boolean;
  sum_note?: string | null;
  baseline_status?: "ok" | "missing_baseline" | "pre_game" | "settled_preserved";
  baseline_kind?: "game_start" | null;
  baseline_label?: string | null;
  baseline_at?: string | null;
}

export interface SeriesContextData {
  section_title: string;
  series_hub_slug?: string | null;
  series_hub_href?: string | null;
  series_score_summary?: string | null;
  families_present: string[];
  core_families_present: string[];
  missing_families: string[];
  inventory_status: "complete" | "partial" | "empty";
  baseline_status: "ok" | "missing_baseline" | "pre_game" | "settled_preserved";
  baseline_kind: "game_start" | null;
  baseline_label: string | null;
  game_start: string | null;
  markets: SeriesMarket[];
  markets_by_family: Record<string, SeriesMarket[]>;
}

export interface CrossEventRippleSource {
  key?: string;
  name?: string;
  label?: string;
}

export interface CrossEventRippleMark {
  state?: string;
  label?: string | null;
  sources?: Array<string | CrossEventRippleSource>;
  reason?: string | null;
  [key: string]: unknown;
}

export interface CrossEventRipple {
  market_id: number | null;
  outcome_id?: number | null;
  side: "home" | "away";
  team_name: string;
  team_logo?: string | null;
  edge_type: "same_division" | "playoff_spot" | "same_conference" | "title_path";
  edge_label: string;
  label: string;
  market_name: string;
  probability: number;
  delta_1h: number;
  delta_1h_points: number;
  delta_window: "1h";
  last_updated: string | null;
  href: string | null;
  source_mark?: CrossEventRippleMark | null;
  phase: string;
  status?: string | null;
  settled?: boolean;
  is_resolved?: boolean;
  is_winner?: boolean;
  attribution_note?: string;
}

export interface StoryModule {
  kind:
    | "cross_event_ripple"
    | "live_swing"
    | "threshold_sweat"
    | "series_picture"
    | "prop_spotlight"
    | "final_recap";
  title: string;
  rank: number;
  score: number;
  item_count: number;
  reason: string;
}

export interface RippleContext {
  edge_types: string[];
  shared_division: string | null;
  shared_conference: string | null;
  withheld_stale_count: number;
  withheld_unmoved_count: number;
  withheld_settled_count?: number;
  game_price_fresh: boolean;
}

export interface StoryComposition {
  schema_version: number;
  surface: string;
  phase: "pre_event" | "in_play" | "intermission" | "delayed" | "settled";
  modules: StoryModule[];
  filtered_prop_count: number;
  ripples: CrossEventRipple[];
  ripple_context: RippleContext;
}

export interface RelatedFuturesResponse {
  event_id: number;
  home_team: string;
  away_team: string;
  home_team_futures: RelatedFuture[];
  away_team_futures: RelatedFuture[];
  series_markets: SeriesMarket[];
  series_context?: SeriesContextData | null;
  total_count: number;
  summary: string | null;
  event_status?: string;
  box_score?: Record<string, Record<string, number>> | null;
  league_context?: LeagueContextData | null;
  story_composition?: StoryComposition | null;
}

// EI (Excitement Index) rankings types
export interface RankedEvent extends Event {
  rank: number;
}

export interface EIRankingsResponse {
  highest: RankedEvent[];
  lowest: RankedEvent[];
  filters: {
    sport: string | null;
    limit: number;
  };
}

/** @deprecated Use EIRankingsResponse instead */
export type PulseRankingsResponse = EIRankingsResponse;

// Search types
export interface SearchPagination {
  total_results: number;
  page: number;
  per_page: number;
  total_pages: number;
  has_prev: boolean;
  has_next: boolean;
}

export interface SearchSportFacet {
  key: string;
  name: string;
  count: number;
}

export interface SearchTeam {
  id: number;
  name: string;
  slug: string | null;
  abbreviation: string | null;
  logo: string | null;
  record: string | null;
  sport_key: string | null;
  /** #14073: the plain name of a school's sport ("Football", "Men's Basketball",
   *  "Women's Basketball"), served on a college football or basketball card only. Print
   *  it as served; a card without it names its league as before. */
  sport_label?: string | null;
  /** Server-owned whole-name, nickname or curated misspelling match. */
  query_names_team?: boolean;
}

/** #993 L2-41: a backend-composed topical family of related futures markets.
 *  headline/members reuse the formatted-market shape; members is capped at 4
 *  (the rest counted in more_count). */
export interface FuturesFamily {
  family_key: string;
  label: string;
  headline: FuturesMarket;
  members: FuturesMarket[];
  more_count: number;
  member_count: number;
  // #11040: the published collection that admits every row this
  // family shows (the Discover theme-card resolver, run on the family's ids).
  collection_ref?: FeedThemeCollectionRef | null;
}

// #999 L2-65: an event concept (tournament page) surfaced in search.
export interface SearchEventConcept {
  key: string;
  name: string;
  domain: string;
  market_id: number;
}

export interface SearchGameSet {
  title: string;
  selector: { team_id: number | null; count: number; state: "scheduled" };
}

export type SearchNumberSearchKind =
  | "close_races"
  | "around_chance"
  | "big_leads"
  | "long_shots";

export interface SearchNumberIntentMeta {
  kind: SearchNumberSearchKind;
  target_pct?: number | null;
  category?: string | null;
  pool_limit?: number;
}

export interface SearchCardNumberMeta {
  kind: SearchNumberSearchKind;
  gap_pct?: number | null;
  chance_pct?: number | null;
  pool_limit?: number;
}

/** #14073: the instant answer of a results page. The server's contract is the
 *  docstring of `backend/app/utils/search_instant_answer.py`. Probabilities only. */
export interface SearchInstantAnswerRow {
  /** The card the number was read off: link to that market. */
  market_id: number;
  /** The option's row on that card. */
  outcome_id: number;
  /** That card's title. */
  label: string;
  /** 0 to 1. A fallback: print the card's own row for `outcome_id` when it is held. */
  probability: number;
}

export interface SearchInstantAnswer {
  /** The option the search names, as the cards print it. */
  label: string;
  entity_id: number | null;
  /** 2 to 4, in the page's own order. */
  rows: SearchInstantAnswerRow[];
}

export interface SearchResponse {
  game_set?: SearchGameSet;
  results: Event[];
  futures: FuturesMarket[];
  futures_families?: FuturesFamily[]; // #993: composed topical families (additive)
  event_concepts?: SearchEventConcept[]; // #999 L2-65: tournament pages, first-class
  collections?: FeedCollectionData[];
  teams: SearchTeam[];
  pagination: SearchPagination;
  sports: SearchSportFacet[];
  query: string;
  did_you_mean?: string;
  /** #14073: absent when the search has none (a bare name, one board, a filter). */
  instant_answer?: SearchInstantAnswer | null;
  number_search?: SearchNumberIntentMeta | null;
  /** #2239: the stages `/api/events/search` had to shed against its 20,000 ms
   *  deadline. ADDITIVE — absent means a complete answer. Present means the
   *  empty sections below it are "we stopped early", not "nothing matched", and
   *  the page must not render an absence claim over them
   *  (`lib/searchAnswerState.ts`). The backend has published this since
   *  LAT-P002; nothing modelled it, so nothing read it. */
  degraded?: string[];
}

// Search suggestions (zero-state)
export interface SearchSuggestion {
  query: string;
  label: string;
  type: "event" | "futures";
  event_id?: number;
  market_id?: number;
}

export interface SearchSuggestionsResponse {
  suggestions: SearchSuggestion[];
}

// Onboarding & Preferences types
export interface TeamSearchResult {
  id: number;
  name: string;
  location: string | null;
  sport_key: string | null;
  logo_url: string | null;
  abbreviation: string | null;
}

export interface UserFavoriteItem {
  team_id: number;
  team_name: string;
  relation_type: "follow" | "local" | "alma_mater" | "rival";
  sport_key: string | null;
  logo_url: string | null;
  source: string;
}

export interface UserPreferencesResponse {
  home_location: string | null;
  sport_affinities: Record<string, number>;
  onboarding_completed: boolean;
  favorites: UserFavoriteItem[];
  email_preferences?: {
    digest?: boolean;
    bug_updates?: boolean;
    market_alerts?: boolean;
    oddly_fun?: boolean;
  };
}

export interface OnboardingSubmission {
  home_location: string | null;
  local_teams: { team_id: number }[];
  follow_teams: { team_id: number }[];
  alma_mater_teams: { team_id: number }[];
  rival_teams: { team_id: number }[];
  sport_affinities: Record<string, number>;
  raw_inputs: Record<string, unknown>;
  /** Full-replace opt-in set only by the website wizard after loading saved state (#13779). */
  replace?: boolean;
}

// Unified Feed types
export interface FeedEventData {
  id: number;
  external_id: string;
  sport: string | null;
  sport_name: string | null;
  home_team: string;
  away_team: string;
  commence_time: string;
  // #8954 / #8841: `commence_time` is a placeholder the venue has not announced —
  // print the day, never the clock. Only an explicit `true` suppresses the clock;
  // absent (a cached payload from before the field) prints it as before.
  start_is_tbd?: boolean | null;
  /**
   * D109 (#4676) — when the game ENDED, present-only, settled rows only.
   *
   * StatPal's observed end if it reported one, else `completed_at`. A results
   * list is read from the top for the thing that just happened, so it must be
   * ordered by the END; ordering by `commence_time` put the NFL season opener
   * 6th at T+30 (it ENDED most recently and STARTED behind eight fixtures that
   * kicked off ten minutes later and finished fifty minutes earlier) and the
   * section's cap of 4 then cut it off the page.
   *
   * OPTIONAL and it must stay that way: it is absent on every unsettled row,
   * and a cached payload can predate the backend that added it. Consumers fall
   * back to `commence_time`.
   *
   * NOT for display. `completed_at` is a processing timestamp, not a whistle
   * (gotcha #22) — later than the true finish by a variable margin, and
   * sometimes BATCHED (three MLS rows shared one microsecond on 2026-09-10).
   * Fine for ordering, wrong to print as "ended at".
   */
  ended_at?: string | null;
  /**
   * True when Discover kept this finished game on purpose — one of at most two
   * marquee finals selected by `_recent_marquee_final_ids` (#4681) — and so is
   * owed `MARQUEE_FINAL_MAX_AGE_HOURS` rather than the ordinary eight (D118).
   *
   * Stamped by `/api/feed` in Discover mode on FINISHED event cards only, and
   * stamped `false` as well as `true` so "not selected this request" and "no
   * stamp at all" stay distinguishable. OPTIONAL for the second of those: a
   * `/sports` payload never carries it, and neither does a cached Discover
   * payload built before this shipped. Absent reads as the ordinary window —
   * see `finishedEventMaxAgeHours` for why it must never read as the long one.
   */
  discover_marquee_final?: boolean | null;
  /**
   * #14727 (267: A) — `true` on a game from a league few people follow, stamped
   * by `/api/feed?mode=sports` for the whole-list view only. Present-only: absent
   * means "draw it like any game", which is what every other request serves.
   */
  sports_all_tucked?: boolean;
  status: EventStatus;
  home_score: number | null;
  away_score: number | null;
  /** #13000 (`250: A`) — present and `true` when no score source carries this live match. */
  score_source_unavailable?: boolean;
  /**
   * #5811 — the venue already graded this scoreless row. Same keys, same
   * shared reader and same three states (absent / `false` / `true`) as
   * `Event.venue_settled`; `/api/feed` attaches them since live's #9728.
   * OPTIONAL: a cached feed page can predate that deploy, and absent reads as
   * "never asked" — the card stays exactly as it was.
   * @see Event.venue_settled — read through `venueSettledSummary` only.
   */
  venue_settled?: boolean;
  /** @see Event.venue_settled_result */
  venue_settled_result?: string | null;
  /** @see Event.venue_closed_no_winner */
  venue_closed_no_winner?: boolean;
  current_odds?: {
    home_probability: number | null;
    away_probability: number | null;
    draw_probability?: number | null;
    // UX-P114: the whole percents the card PRINTS for the two probabilities
    // above. The feed derives away as `1 - home`, so a game card draws an exact
    // complement pair — and rounding the two independently printed 101 whenever
    // the blend landed on a half-percent (34 of 414 live/upcoming events,
    // 2026-08-21). Decided once on the server because four surfaces draw this
    // strip. OPTIONAL, and every consumer falls back to `renderedDuelPercents`:
    // a Discover response is cached, so "the backend deployed it" is not "this
    // payload carries it".
    home_rendered_percent?: number | null;
    away_rendered_percent?: number | null;
    draw_rendered_percent?: number | null;
    bookmaker_count?: number;
    source?: string;  // "aggregate" when computed from non-sportsbook sources
    // #2920 / #9483 — the sportsbooks' projected pair `/api/events/{id}` and
    // search already serve. OPTIONAL: `/api/feed` does not send it yet, and a
    // card without it prints no projected final. Read only through
    // `cardProjectedFinal`.
    projected_home_score?: number | null;
    projected_away_score?: number | null;
  };
  /**
   * UX-P042 (#1640) — the feed has always sent this; the type simply omitted it,
   * which hid the evidence behind `current_odds` from every client-side check.
   *
   * NOTE THE SHAPE DIFFERENCE, it is load-bearing: `/api/feed` sends BARE NUMBERS
   * (`{"mlb": 0.629}`) while `/api/events/*` and `/search` send decorated objects
   * (`{"polymarket": {"value": 0.5, ...}}`). `lib/probabilityEvidence.ts` reads both.
   */
  win_probability_sources?: Record<string, number | { value?: number | null }>;
  /** #11296 — the same settled-row keys as `Event`. */
  pregame_projection?: PregameProjection | null;
  pregame_projection_unavailable?: PregameProjectionUnavailable | null;
  final_score_period?: "regulation" | null;
  opening_odds?: {
    home_probability: number;
    away_probability: number | null;
    favorite: string | null;
  };
  /**
   * ux/1036 — WHAT THE MARKET SAID BEFORE THE MATCH, AND WHO SAID IT.
   *
   * `opening_odds` above is the sportsbook median and only ever was: the sole
   * writer of `Event.opening_*` is `_maybe_set_opening_odds`. It arrives with no
   * source on it, so a card printing it cannot tell a reader whether they are
   * looking at a prediction market or at a book — and those are different
   * claims.
   *
   * This key resolves Alex's ladder server-side (Kalshi → Polymarket → books,
   * ordered, never merged) and names the rung. OPTIONAL: a feed response is
   * cached, so "the backend deployed it" is not "this payload carries it", and
   * `lib/prematchReading.ts` falls back to `opening_odds` labelled as the books
   * reading it has always been.
   */
  prematch_odds?: {
    home_probability: number;
    away_probability: number;
    /** The pair rounded ONCE, server-side — see UX-P114. */
    home_rendered_percent?: number | null;
    away_rendered_percent?: number | null;
    source: string;
  };
  home_team_data?: TeamData;
  away_team_data?: TeamData;
  /**
   * ux/1052 item 5 — a participant's pinned headshot and country flag, for
   * one-on-one sports (tennis today). Server-resolved from the verified
   * tournament register; NEVER looked up client-side (#1600: one draw fired
   * ~600 failing requests, and a bare-name lookup returns the wrong person
   * with a photo at HTTP 200).
   *
   * All four are served whenever the payload is current, so `undefined` means
   * "pre-#2919 build" and `null` means "we looked and there is no photo of
   * this player" — the card must not treat those alike. A face and a flag are
   * independent: measured 2026-09-03, 42 of 378 registered players have a flag
   * and no face, and 20 have a face and no flag.
   */
  home_image_url?: string | null;
  away_image_url?: string | null;
  home_flag_url?: string | null;
  away_flag_url?: string | null;
  highlight?: {
    label: string;
  };
  ei?: {
    score: number;
    label: string;
  };
  /** @deprecated Use `ei` instead */
  pulse?: {
    score: number;
    label: string;
  };
  event_tags?: string[];
  temporal_badge?: "Live" | "Closing Soon" | "New" | null;
  sport_label?: string | null;
  /** #490 — confidence signal (1-3 bars): how much we trust the probability. */
  confidence_tier?: "high" | "moderate" | "low" | null;
  confidence_score?: number | null;
  /** L2-172 — raw calibration-ready signals (not shown; for later calibration). */
  confidence_signals?: ConfidenceSignals | null;
  /** ESPN live game data */
  espn?: {
    game_clock?: string;
    period?: string;
    broadcast?: string;
  };
}

export interface FeedFuturesOutcome {
  id: number;
  name: string;
  /** Verified Wikipedia identity, when the collection register supplies one. */
  image_title?: string | null;
  probability: number | null;
  rank: number | null;
  movement: number | null;
  /**
   * The whole percent the SERVER rendered for this outcome (#2060/#2088), under
   * the card rule rather than one independent rounding per side. Annotated PER
   * OUTCOME rather than served as a card-level array because `FeedCard` re-orders
   * this list (`leaderFirstSlice`) before printing it — a positional array would
   * be mis-paired on exactly the cards where the stored rank disagrees with the
   * probability order. Optional only for a payload from a pre-#2088 backend.
   */
  rendered_percent?: number | null;
  /** #11920 / #12581: the sources the server says this number came from. */
  source_mark?: SourceMark;
}

export interface FeedFuturesData {
  id: number;
  name: string;
  short_label?: string | null;
  /** #13390 / #13393: single-row bundle title already names the resolved template answer. */
  title_states_single_answer?: boolean;
  sport: string | null;
  sport_name: string | null;
  llm_sport_category: string | null;
  source: string | null;
  source_count: number;
  market_tier: number | null;
  status: string;
  resolution_date: string | null;
  /**
   * When this card's prices were last SEEN — `MAX(outcome.last_updated)`, served
   * as an ISO stamp (#5752).
   *
   * 🔴 Not `resolution_date`, which is when the question gets answered. The two
   * were confused on the US Open final page: the hero said Sabalenka 40% with a
   * `20s` stamp and a card two screens down said 59% with no stamp at all, and a
   * reader had no way to rank them. The card was not wrong, it was an HOUR OLD,
   * and only one of the two said so.
   *
   * Absent and null are different facts, as with `card_sum_reason` above: absent
   * is a payload from before this shipped, null is "the server looked and this
   * market has no datable price". Both draw nothing — `PriceAgeMark` returns
   * null for an undatable stamp rather than inventing "just now".
   */
  price_observed_at?: string | null;
  /** The full screened field lacks enough price coverage to name a leader. */
  field_price_coverage_incomplete?: boolean;
  top_outcomes: FeedFuturesOutcome[];
  /** #11995: whole percentages were allocated over the complete one-winner field. */
  full_field_rendered?: boolean;
  /**
   * Why this card's printed percents do not total 100, or null if they do (#2088).
   *
   * The absence of the key and a served null are DIFFERENT facts and the card
   * treats them differently: absent means "pre-#2088 payload, derive it locally",
   * null means "the server checked and they total 100". Null for any arity other
   * than two, meaning "no claim about a total", never "checked and fine".
   */
  card_sum_reason?: string | null;
  outcome_count: number;
  canonical_market_key: string | null;
  /** Canonical market shape (`FuturesMarket.market_type`) — Queue 310. */
  market_type?: string | null;
  /** Cross-source grouping key; a shape signal for container members. */
  group_id?: string | null;
  image_url?: string | null;
  /**
   * True pixel size of the raster `image_url` returns (LAT-P193/P195, #2614) —
   * measured from the image bytes, NOT parsed from the url, because Pexels
   * serves through imgix and the parameters do not name the pixels.
   *
   * Null means "not measured yet", which is the majority while the backfill
   * drains. Every consumer must treat null as "carry on as before" rather than
   * substituting a guess; `buildHeroSrcSet` is the worked example.
   */
  image_width?: number | null;
  image_height?: number | null;
  image_presentation?: "portrait" | "logo" | "cover" | "photo" | "backdrop" | null;
  hook_description?: string | null;
  temporal_badge?: "Live" | "Closing Soon" | "New" | null;
  /** #490 — confidence signal (1-3 bars): how much we trust the probability. */
  confidence_tier?: "high" | "moderate" | "low" | null;
  confidence_score?: number | null;
  /** L2-172 — raw calibration-ready signals (not shown; for later calibration). */
  confidence_signals?: ConfidenceSignals | null;
  // Resolved market metadata (leader ≥97% with interesting journey)
  resolved?: boolean;
  winner?: string;
  winner_opening_probability?: number;
  matched_outcomes?: {
    name: string;
    probability: number | null;
    rank: number | null;
    movement: number | null;
  }[];
  market_tags?: string[];
  /** Provider condition/contract external ID when served by the producer (#9878 / #11040). */
  external_id?: string | null;
  /** Producer-verified cumulative deadline-family member evidence (#9878 / #11040). */
  deadline_member?: FeedDeadlineMemberContract | null;
  /** #11920 / #12581: server-owned source & settlement provenance. */
  source_mark?: SourceMark;
}

export interface FeedDeadlineMovementBasis {
  outcome_id: number;
  basis_price: number;
  observed_at: string;
  age_hours?: number | null;
  in_window?: boolean;
  admits_zero?: boolean;
}

export type FeedDeadlineSettlementState =
  | "open"
  | "deadline_passed"
  | "trading_closed"
  | "resolved"
  | "void"
  | "unknown";

export interface FeedDeadlineSettlementEvidence {
  state?: FeedDeadlineSettlementState;
  is_settled: boolean;
  is_trading_closed?: boolean;
  is_deadline_passed?: boolean;
  venue_closure_evidence?: boolean;
  conflicting_settlement_evidence?: boolean;
  status: string;
  winner?: "Yes" | "No" | string | null;
  result?: "Yes" | "No" | string | null;
  authoritative_source?: string | null;
  lagging_local_status?: boolean;
  untrusted_local_grade?: boolean;
  stale_observation?: boolean;
}

export interface FeedDeadlineRuleVerification {
  verified: boolean;
  evidence_source: string | null;
  rule_template_hash: string | null;
  cutoff_timezone: string | null;
  cutoff_local_time: string | null;
  reason?: string | null;
}

export interface FeedDeadlineMemberContract {
  market_id: number;
  name: string;
  source: string;
  external_id: string;
  group_id: string;
  group_type?: string | null;
  market_type?: string | null;
  stem_key: string;
  display_stem: string;
  shared_question: string;
  preposition: string;
  deadline_text: string;
  short_deadline: string;
  deadline_label: string;
  calendar_date: string;
  deadline_instant: string;
  deadline_epoch: number;
  cutoff_timezone?: string | null;
  cutoff_local_time?: string | null;
  rule_verification?: FeedDeadlineRuleVerification | null;
  rule_template_hash?: string | null;
  yes_outcome_id: number;
  yes_outcome_name: "Yes";
  yes_external_id?: string | null;
  no_outcome_id: number;
  no_external_id?: string | null;
  yes_probability: number | null;
  yes_rendered_percent?: number | null;
  no_probability?: number | null;
  price_observed_at?: string | null;
  stored_movement_claim: number | null;
  movement_basis: FeedDeadlineMovementBasis | null;
  movement_status:
    | "hero"
    | "moderate"
    | "sub_threshold"
    | "measured_zero"
    | "no_stored_claim"
    | "zero_stored_claim_refused"
    | "missing_or_invalid_basis"
    | "basis_out_of_window"
    | "settled_suppressed"
    | "trading_closed_suppressed"
    | "deadline_passed_suppressed"
    | "unobserved_current_price"
    | "unpriced";
  supported_move: number | null;
  supported_move_points: number | null;
  show_hero_movement_chip: boolean;
  show_row_movement_badge: boolean;
  settlement: FeedDeadlineSettlementEvidence;
  is_near_certain?: boolean;
  near_certain_open_eligible?: boolean;
  provider_market_count?: number | null;
  verified_family_count?: number | null;
  detail_href: string;
}

export interface FeedDeadlineFamilyContract {
  story_key: string;
  source: string;
  group_id: string;
  title: string;
  shared_question: string;
  family_state: "open" | "settled";
  rule_template_hash?: string | null;
  cutoff_timezone?: string | null;
  cutoff_local_time?: string | null;
  representative_market_id: number;
  representative_outcome_id: number;
  representative_deadline_label: string;
  selection_reason:
    | "largest_supported_dated_move"
    | "nearest_50_pct_fallback"
    | "settled_family";
  tie_break_rule: string;
  hero_min_movement_points: number;
  moderate_min_movement_points: number;
  represented_count: number;
  verified_family_count?: number | null;
  provider_market_count: number | null;
  inventory_complete: boolean | null;
  members: FeedDeadlineMemberContract[];
}

export interface FeedTournamentData {
  key: string;
  name: string;
  slug?: string;
  // Nullable since UX-P185: a tournament whose tour we cannot evidence carries no
  // tour rather than a guessed "pga". Consumers must use `||`, never a .get-style
  // default — the key is present, the value is null.
  tour?: string | null;
  tour_label?: string | null;
  is_major: boolean;
  venue?: string | null;
  location?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  schedule_status?: string | null;
  commence_time?: string | null;
  resolution_date?: string | null;
  golfers: {
    name: string;
    probability: number;
    rendered_percent?: number | null;
    rank: number;
    movement_24h: number | null;
    // #7226 — is `movement_24h` a dated 23-25h snapshot subtraction, or the
    // per-write `probability_change_24h` fallback? Only the first may be shown
    // as a 24h move. OPTIONAL because a payload built before the producer
    // shipped carries no such key, and absent is a refusal, not a false
    // negative to be defaulted away: gate on `=== true`, never on truthiness
    // of a `??`-defaulted value.
    movement_is_dated?: boolean;
  }[];
  market_ids: number[];
  source_count: number;
  // #235 Item 4 / L2-159: calendar-flagged marquee tournament. `marquee_whathit`
  // is true only in the T+36h post-settlement window — the card renders the
  // result-first ("what happened") framing instead of the live/upcoming one.
  is_marquee?: boolean;
  marquee_whathit?: boolean;
  /**
   * #9212 — who won, once ESPN calls the tournament final; null until then
   * (live's serve half, PR #9235). Spelled as this payload's own golfer row
   * spells the player, so a card finds the row by name; a cup side may be ESPN's
   * word ("USA"). Optional: a payload built before that half carries no key.
   */
  champion?: string | null;
}

// Event-concept feed card (#999 B3 / L2-84) — a tournament/card (UFC 329, …)
// surfaced as a rankable candidate that links to /event/{key}.
export interface FeedConceptData {
  key: string;
  name: string;
  domain: string;
  // #5603 (Brief18) — the SPORT/PROMOTION the card may claim, decided server-side
  // from evidence. `domain` above is OUR ROUTING token and is not evidence: the
  // `ufc` adapter ingests both Odds API MMA keys (`mma_ufc` +
  // `mma_mixed_martial_arts`) and every `KXUFC*` Kalshi ticker, so it carries
  // Power Slap and schedule-only MMA cards alongside real UFC ones.
  //
  // Discover owns this field's contract; this is the consumer declaration only.
  // Absent/blank is the OLD CACHED ENVELOPE and every payload built before that
  // half ships — `conceptDomainLabel` must not read the silence as "UFC".
  sport_label?: string | null;
  status: string;
  start_date?: string | null;
  is_major: boolean;
  fight_count: number;
  entry_count?: number;
  // #235 Item 4 / L2-159: marquee-pin state. `marquee_whathit` is true only in
  // the T+36h post-settlement window — the card leads with THE RESULT.
  is_marquee?: boolean;
  marquee_whathit?: boolean;
  // Result fields, surfaced result-first when `marquee_whathit` is true and the
  // payload provides them ("where the payload provides it" — graceful/optional so
  // no winner is ever fabricated when the backend hasn't graded a champion yet).
  winner?: string | null;
  result_summary?: string | null;
  // #1882 / #1939: the favourite of an UNSETTLED concept, in the same shape as
  // `FeedTournamentData.golfers[0]`, so the concept card reuses the tournament
  // probability treatment rather than inventing a second one. Absent (not null)
  // when the backend found no usable field — presence IS the "has a leader" test.
  leader?: FeedConceptLeader | null;
  // ux/1070 item 2: a fight card's MAIN EVENT, as a bout. Two participants, two
  // numbers, one date — the game archetype, from the one two-sided market, so
  // the pair is that market's own and cannot be assembled into a sum that is
  // not 100. Absent (not null) when the card has no priced main event, which is
  // what makes `leader` still the fallback rather than dead code.
  headline_bout?: FeedConceptBout | null;
  // #5778: when the prices behind `leader` were last polled, as a UTC ISO
  // instant. Same key and same level as `FeedFuturesData`'s (#5752), so both
  // cards hand `ActionBar` the same prop from the same path.
  //
  // `null` is "we checked and this market cannot be dated" — golf, a concept
  // with no futures market, tennis's compact cached row; `undefined` is a
  // payload built before #5778. `PriceAgeMark` draws nothing for either, and
  // nothing for a price inside 30 minutes, which is most of them.
  price_observed_at?: string | null;
}

/** The two sides of one bout, favourite first. */
export interface FeedConceptBout {
  competitors: { name: string; probability: number | null }[];
  commence_time?: string | null;
}

// #1939: web's half of #1882. The backend has served this since #1882 and iOS has
// rendered it since; this surface had neither the field nor a branch, so its
// classifier dropped every live concept as `empty_concept` rather than ship a
// probability-free tile. Adding the type is the first of the three pieces that
// must land together (type → render → classifier) — see `ConceptCard.tsx` and
// `feedItemSuppressionReason`.
export interface FeedConceptLeader {
  name: string;
  probability: number;
  movement_24h?: number | null;
  // How many competitors the probability was chosen from. A 52% favourite in a
  // two-way fight and a 52% favourite in a 30-rider field are different facts,
  // so the card prints "of N" only when N > 2.
  field_size?: number | null;
}

// Theme/comparison bundle: one feed slot that folds several same-theme markets
// into a single expandable card (geopolitics story clusters, comparison ranges).
export interface FeedBundleData {
  id: string;
  title: string;
  // "comparison" = numeric range heat-strip; "theme" = story/group cluster
  // (geopolitics story_key — slice 1; awards/competition group_id — slice 3).
  kind: "comparison" | "theme" | "roundup";
  comparison_theme?: string | null;
  story_key?: string | null;
  group_id?: string | null;
  // D1 clause c (#4066): the one sentence saying why these members belong
  // together — the question they are all answers to. Replaces "· N related",
  // which was a count of inventory. A group the backend cannot state a shared
  // question for is not folded at all, so this is present on every bundle the
  // feed serves; optional only for older cached payloads.
  shared_question?: string | null;
  item_count: number;
  member_ids: (number | string | null)[];
  // Member feed items, ranked — rendered as the mini-ranked-peek + on expand.
  items: FeedItem[];
  entities?: string[];
  // #9925: theme bundles only, and only when the server proved the whole
  // preview sits on that collection's published, complete page at `revision`
  // (`backend/app/utils/theme_collection_ref.py`). Absent = no link; the card
  // never guesses a destination.
  collection_ref?: FeedThemeCollectionRef | null;
  // #10357: `kind: "roundup"` only — the served round-up contract. The card is
  // drawn from this and nothing else; a round-up without it is not drawn.
  roundup?: FeedRoundupContract | null;
  /** Producer-verified cumulative deadline-family payload (#9878 / #11040). */
  deadline_family?: FeedDeadlineFamilyContract | null;
  /** Resolved Discover bundle hero image URL (#12825). */
  image_url?: string | null;
  image_presentation?: "portrait" | "logo" | "cover" | "photo" | "backdrop" | null;
  image_credit?: string | null;
}

// #10357 — a round-up card ("NFL division front-runners", "The closest games
// tonight", "College Football Playoff picture"). Every number is the server's
// served probability; the client orders, formats and ages, never computes. Each
// row keys on `market_id` (optionally with `outcome_id` for a `field_band`
// round-up whose rows are outcomes of one field market) or `event_id` (game
// round-up), never both `market_id` and `event_id`.
export type FeedRoundupRow = {
  /** "NFC East: Cowboys" — the division, game, or outcome label. */
  label: string;
  /** Optional short opponent label for subject_sequence strip cards (e.g. "at Bucks"). */
  opponent_label?: string | null;
  /** Optional short date label for subject_sequence strip cards (e.g. "Sun Nov 8"). */
  date_label?: string | null;
  /** Optional UTC ISO kickoff timestamp for sequence ordering. */
  commence_time?: string | null;
  /** The row's probability, a fraction in [0, 1]. */
  probability: number;
  /** The server's whole-percent rendering of `probability`, when it sent one. */
  rendered_percent?: number | null;
  unfloored_percent?: number | null;
  /** Optional second bar probability in [0, 1] for two-bar awards rows (e.g. nomination %). */
  secondary_probability?: number | null;
  /** The server's whole-percent rendering of `secondary_probability`, when it sent one. */
  secondary_rendered_percent?: number | null;
  secondary_unfloored_percent?: number | null;
  /** Optional short label for the primary bar when a second bar is present (e.g. "Wins"). */
  primary_bar_label?: string | null;
  /** Optional short label for the secondary bar when present (e.g. "Nominated"). */
  secondary_bar_label?: string | null;
  /** The OLDEST contributing price behind this row. */
  observed_at?: string | null;
  /** Vetted TMDB poster art attached by server (#15079, #15083). */
  art?: import("@/lib/discover/filmPosterArt").FilmPosterArt | null;
  /** Film box-office card payload when present on a roundup row (#15079). */
  box_office_card?: {
    art?: import("@/lib/discover/filmPosterArt").FilmPosterArt | null;
    film_title?: string | null;
    [key: string]: unknown;
  } | null;
} & (
  | { market_id: number; outcome_id?: number; event_id?: never }
  | { event_id: number; market_id?: never; outcome_id?: never }
);

export interface FeedRoundupContract {
  kicker: string;
  tag?: string | null;
  subtitle?: string | null;
  complete_group?: boolean;
  footer: string;
  count_line?: string | null;
  relations?: string[];
  level?: string | null;
  order?: string | null;
  presentation?: string | null;
  destination_href?: string | null;
  paired_metric_set?: import("@/lib/discover/visualForms").PairedMetricSet | null;
  machinery_card?: import("@/components/collections/MachinerySectionRenderer").MachineryCardContract | null;
  rows: FeedRoundupRow[];
  unpriced_outcomes?: import("@/lib/collections").MachineryOutcomeVisual[];
  caption?: import("@/lib/discover/collectionExplanation").FeedCollectionExplanation | null;
}

// #9925: where a theme card's "View collection" goes. `name` is the
// collection's own name ("Oscars 2027"), not the card's header;
// `collection_count` is the page's full shown count, distinct from the
// card's preview `item_count`.
export interface FeedThemeCollectionRef {
  slug: string;
  href?: string;
  name: string;
  short_name?: string | null;
  revision: number;
  collection_count: number;
}

// #9653 / #9905: a published NFL-week or MLB-postseason hub the feed placed
// before its strongest member (`backend/app/services/container_discovery.py`
// `collection_card`). Every field is optional because the client admits the
// card only after checking it — see `lib/discover/collectionFeed.ts`.
export interface FeedCollectionData {
  /** Typeahead heading verified non-empty by the live publication reader. */
  has_members?: boolean;
  type?: "collection";
  id?: number;
  slug?: string;
  name?: string;
  state?: string;
  revision?: number | null;
  edition?: {
    kind?: string;
    league?: string;
    season?: number;
    stage?: string | null;
    week?: number | null;
  } | null;
  game_count?: number;
  question_count?: number;
  matched_event_ids?: number[];
  destination?: {
    kind?: string;
    slug?: string;
    web?: string | null;
    api?: string;
  } | null;
}

export interface FeedItem {
  type: "event" | "futures" | "tournament" | "bundle" | "concept" | "collection";
  score: number;
  reason: string;
  headline: string | null;
  context_summary?: string | null;
  /** #12279 — the current percent a live event's movement sentence states, and
   *  whose. Absent when the sentence states none (an underdog lead quotes only
   *  the kickoff price). */
  live_claim_percent?: { side: "home" | "away"; percent: number } | null;
  data:
    | FeedEventData
    | FeedFuturesData
    | FeedTournamentData
    | FeedBundleData
    | FeedConceptData
    | FeedCollectionData;
  // Personalization fields (only present when authenticated + score was adjusted)
  personalized?: boolean;
  base_score?: number;
  multiplier?: number;
  personalization_reasons?: string[];
}

/** The backend's served `edition_status` values (`feed_editions.py`). */
export type FeedEditionStatus = "pinned" | "expired" | "superseded" | "invalidated";

export interface FeedResponse {
  items: FeedItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  // L2-238: bounded cache / build-quality metadata. Optional — an older backend
  // omits them entirely, and `build_quality`/`degraded_reason` are only present
  // when the build was NOT complete. Decode via `lib/discover/feedAvailability`,
  // never by reading `cache.status` inline: `unavailable` is a retryable no-data
  // terminal, not an exhausted feed.
  cache?: {
    status: string;
    ttl_seconds?: number;
    stale_ttl_seconds?: number;
    reason?: string;
  };
  build_quality?: string;
  degraded_reason?: string | null;
  /**
   * D1 clause (a) / #4110 — identifies THIS ordered list.
   *
   * Derived from the ordered membership of the whole ranked feed, so it changes
   * when cards are added, removed or reordered and stays put when only prices,
   * probabilities, scores or reason strings move. Every offset page of one build
   * carries the same value, so page 2 can prove it belongs to the list page 1
   * painted.
   *
   * A client compares two of these for equality; it never recomputes one. Equal
   * means "same list, safe to update in place"; different means the server has
   * genuinely reordered and a wholesale repaint is legal.
   *
   * Absent on an older backend and on every empty refusal (requires-auth,
   * leader-unavailable, input-age-ceiling) — the server states no ordering
   * opinion, so reconcile rather than reorder.
   */
  edition?: string;
  /**
   * #5105 — GLOBAL 0-based deck position where the ordinary-live continuation
   * begins; the same on every page of one edition. Absent/null = no section;
   * 0 is a real boundary. Read via `lib/discover/continuationSections`.
   */
  continuation_start?: number | null;
  /**
   * T4-B2/#5102 — what happened to the `edition` this request asked for:
   * `pinned` (served in that edition's order) or `expired` / `superseded` /
   * `invalidated` (the current list was served instead). Absent when no edition
   * was sent. Read via `lib/discover/feedEditionTransition`, never inline.
   */
  edition_status?: FeedEditionStatus;
  // Present when my_teams_only=true
  my_teams_only?: boolean;
  requires_auth?: boolean;
  matched_teams?: string[];
  // Present when Discover filtered out cards from sports marked Hide (#14346)
  hidden_sports_filtered_count?: number;
  hidden_sports_notice?: string;
  // Present when user is authenticated
  personalized?: boolean;
  personalization?: {
    team_count: number;
    sport_affinities_count: number;
    pinned_events: number;
    pinned_futures: number;
  };
  /**
   * #12095 — the deploy (git sha) that ranked this deck. Sent only while the
   * server's `RANKING_SNAPSHOTS` switch is on; Discover events carry it with
   * the `edition` as their slate id.
   */
  ranker_version?: string;
}

/**
 * #14515 — one calendar day of games in the reader's own time zone, from
 * `GET /api/feed/sports-day`. Read `truncated` before saying "that's all".
 */
export interface SportsDayResponse {
  day: string;
  day_kind: "past" | "today" | "future";
  timezone: string;
  total: number;
  /** The server cut the day short: more games were played than it sent. */
  truncated?: boolean;
  /** Games only, biggest first. */
  items: FeedItem[];
}

// Related events on futures detail pages
export interface RelatedEventLinkedTeam {
  side: "home" | "away";
  team_name: string;
  /** #10243: the outcome this row's number belongs to. Absent on older payloads. */
  outcome_id?: number;
  outcome_name: string;
  probability: number | null;
  american_odds: number | null;
  rank: number | null;
  /** #8627: false on a field of players — the price is `outcome_name`'s, not the team's. */
  outcome_is_team?: boolean;
  /** Never served. The whole percentage this outcome's own row prints on the
   *  page, set by `gamesOnThisBoard` so one contender has one number. */
  rendered_percent?: number | null;
}

export interface RelatedEvent {
  event_id: number;
  home_team: string;
  away_team: string;
  commence_time: string;
  status: EventStatus;
  sport: string | null;
  home_score: number | null;
  away_score: number | null;
  linked_teams: RelatedEventLinkedTeam[];
  /** True for a game that is live or still to come, false for one that has
   *  finished or whose result nobody has reported. Absent from an older server,
   *  which also serves the games by start time and not by what they decide. */
  undecided?: boolean;
}

/** An open market about the same top contenders as this one. Names only: it is
 *  another market, so its numbers stay on its own page. */
export interface RelatedBoard {
  id: number;
  name: string;
  /** The contenders both markets have near the top: their rows on THIS market. */
  shared: { outcome_id: number; name: string }[];
}

export interface RelatedEventsResponse {
  market_id: number;
  market_name: string;
  events: RelatedEvent[];
  total_count?: number;
  /** Most closely related first. Absent from an older server. */
  related_boards?: RelatedBoard[];
}

// Futures browse types (Search tab)
export interface FuturesBrowseItem {
  id: number;
  name: string;
  llm_sport_category: string | null;
  source: string | null;
  resolution_date: string | null;
  top_outcomes: {
    id: number;
    name: string;
    probability: number | null;
    movement: number | null;
  }[];
  outcome_count: number;
}

export interface FuturesBrowseResponse {
  items: FuturesBrowseItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface FuturesCategoryItem {
  key: string;
  count: number;
}

export interface FuturesCategoriesResponse {
  categories: FuturesCategoryItem[];
  total: number;
}

// Team Futures types (My Stuff → "Your Teams' Odds")
export interface TeamFutureItem {
  outcome_id: number;
  outcome_name: string;
  market_id: number;
  market_name: string;
  market_tier: number | null;
  category: string | null;
  source: string | null;
  probability: number | null;
  probability_change_24h: number | null;
  rank: number | null;
  total_outcomes: number | null;
  resolution_date: string | null;
  /** L2-174 Item 3d — settled-WON grade. True only for the graded winner (Kalshi
   *  settled markets stay status='open', gotcha #33), so the row can carry the
   *  WHAT-HIT/settled label. Null/false = not a confirmed hit → framed as live. */
  is_winner?: boolean | null;
  /** #10078 — team page only: the tier this row is SHOWN at. A qualifier, seed or
   *  award board stored at tier 1/2/4 (#7189) is served here as 3 or 5, so the page
   *  neither hides it behind the championship path nor labels it "Division".
   *  Absent elsewhere (My Stuff) — read `display_tier ?? market_tier`. */
  display_tier?: number | null;
  /** #11493 — team page only: "eliminated" | "won" when the championship grid has
   *  decided this row's column for the club. Absent when undecided or unknown. */
  state?: "eliminated" | "won" | null;
  canonical_market_key?: string | null;
  /** Season/year for display, e.g. "2025-26" or "2026" (BR52). */
  season_year?: string | null;
  matched_team: {
    id: number;
    name: string;
    logo_small: string | null;
    primary_color: string | null;
  };
}

export interface TeamFuturesResponse {
  items: TeamFutureItem[];
  team_ids: number[];
  total_count: number;
}

export interface SharedTeamFuturesResponse {
  items: TeamFutureItem[];
  teams: Array<{ id: number; name: string; logo_small: string | null; primary_color: string | null }>;
  total_count: number;
}

// ============================================================================
// Golf types
// ============================================================================

export type GolfLiveState = "pre_tournament" | "in_play" | "delayed" | "settled";

export interface GolfCutLine {
  cut_line_score: number | null;
  cut_line_display: string | null;
  cut_line_status: "projected" | "final" | null;
  players_making_cut: number | null;
  players_missed_cut: number | null;
}

export interface GolfHeadshotMonogram {
  initials: string;
  label: string;
  kind: "person";
  bg_hex: string;
  accent_hex: string;
}

export interface GolfFinishSourceMark {
  state: string;
  sources?: { key: string; name?: string; probability?: number | null; observed_at?: string | null }[];
  reason?: string | null;
}

export interface GolfMover1h {
  name: string;
  probability: number;
  win_prob: number;
  movement_1h: number;
  movement_1h_points: number;
  source_mark?: GolfFinishSourceMark | null;
}

export interface GolfGolfer {
  name: string;
  probability: number;
  rendered_percent?: number | null;
  american_odds: number | null;
  opening_probability: number | null;
  movement_24h: number | null;
  rank: number;
  sources: Record<string, number>;
  // Placement probabilities (from DataGolf pre-tournament / non-winner markets)
  top_5_prob?: number | null;
  top_10_prob?: number | null;
  top_20_prob?: number | null;
  top_40_prob?: number | null;
  make_cut_prob?: number | null;
  round_leader_prob?: number | null;
  // Live leaderboard fields (#16769)
  position?: string | null;
  total_score?: number | null;
  total_score_display?: string | null;
  today_score?: number | null;
  today_score_display?: string | null;
  thru?: string | null;
  current_round?: number | null;
  is_cut?: boolean | null;
  win_prob?: number | null;
  movement_1h?: number | null;
  movement_1h_points?: number | null;
  finish_probabilities?: {
    win?: number | null;
    top_5?: number | null;
    top_10?: number | null;
    top_20?: number | null;
    make_cut?: number | null;
  } | null;
  finish_source_marks?: Record<string, GolfFinishSourceMark> | null;
  headshot_url?: string | null;
  headshot_presentation?: "portrait" | "monogram" | null;
  headshot_monogram?: GolfHeadshotMonogram | null;
  headshot_credit?: string | null;
  // Pre-tournament expectation baseline & delta (#16771)
  pre_tournament_win_prob?: number | null;
  pre_tournament_rank?: number | null;
  vs_expectation_pts?: number | null;
}

export interface GolfChampionOutperformer {
  name: string;
  position: string;
  total_score_display?: string | null;
  pre_tournament_win_prob: number;
  pre_tournament_rank?: number | null;
}

export interface GolfChampionRecap {
  champion: string;
  pre_tournament_win_prob?: number | null;
  pre_tournament_rank?: number | null;
  lowest_in_play_win_prob?: number | null;
  lowest_in_play_win_prob_raw?: number | null;
  top_outperformers: GolfChampionOutperformer[];
}

export interface GolfRelatedFutureMarket {
  market_id: number;
  market_name: string;
  source?: string;
  sources?: { source: string; market_id: number; probability: number | null }[];
  outcomes: {
    name: string;
    probability: number | null;
    american_odds: number | null;
    probability_change_24h: number | null;
    is_winner?: boolean | null;
  }[];
}

export interface GolfH2HMatchup {
  market_id: number;
  source: string;
  golfer_a: { name: string; probability: number };
  golfer_b: { name: string; probability: number };
}

export type GolfOverflowOutcome = Pick<GolfGolfer, "name" | "probability" | "rendered_percent">;

export interface GolfTournament {
  key: string;
  name: string;
  slug?: string;
  is_major: boolean;
  is_tour_event?: boolean;
  is_womens?: boolean;
  // Nullable since UX-P185 — see FeedTournamentData.tour.
  tour?: string | null;
  tour_label?: string | null;
  commence_time: string | null;
  resolution_date: string | null;
  start_date?: string | null;
  end_date?: string | null;
  venue?: string | null;
  location?: string | null;
  schedule_status?: string | null;
  market_ids: number[];
  market_names?: string[];
  market_sources?: string[];
  golfers: GolfGolfer[];
  overflow_outcomes?: GolfOverflowOutcome[];
  prop_markets?: GolfPropMarket[];
  /** #9212 — see `FeedTournamentData.champion`. */
  champion?: string | null;
  /**
   * Content address of the win probabilities THIS payload publishes for this
   * tournament (UX-P271). Opaque to the client: it is handed back to
   * `GET /api/futures/{id}/progression` so the Win column binds to the card the
   * page is actually holding rather than to whatever the server's cache holds at
   * request time — which is a different object once this response has been served
   * out of its `max-age=300, stale-while-revalidate=60` HTTP cache.
   *
   * Null when the tournament publishes no golfers, and absent on a payload
   * written before UX-P271 deployed.
   */
  win_receipt?: string | null;
}

export interface GolfPropMarket {
  name: string;
  source: string;
  outcomes: { name: string; probability: number }[];
}

export interface GolfMover {
  name: string;
  tournament_key: string;
  tournament_name: string;
  movement_24h: number;
  probability: number;
}

// UX-P169: a scheduled tournament, not an `events` row. The old shape was
// `{id, name, commence_time, status}` fed from the `events` table, which holds
// six closed golf rows in all of history — the list was always empty. These
// come from the DataGolf schedule and so have no event id to link to.
export interface GolfUpcomingEvent {
  key: string | null;
  name: string;
  start_date: string | null;
  end_date: string | null;
  venue: string | null;
  location: string | null;
  tour: string | null;
  tour_label: string | null;
}

export interface GolfCurrentEvent {
  key: string;
  name: string;
  slug?: string;
  resolution_date: string | null;
  start_date: string | null;
  end_date: string | null;
  venue: string | null;
  golfer_count: number;
  leader: string | null;
  leader_probability: number | null;
  top_golfers?: GolfGolfer[];
  market_ids?: number[];
  /** Aligned with `market_ids` (served by `_build_current_event`). */
  market_names?: string[];
}

export interface GolfResponse {
  tournaments: GolfTournament[];
  biggest_movers: GolfMover[];
  upcoming_events: GolfUpcomingEvent[];
  current_event: GolfCurrentEvent | null;
  pga_schedule: GolfScheduleEvent[] | null;
  total_tournaments: number;
  total_golfers: number;
}

export interface GolfScheduleEvent {
  name: string;
  key: string;
  start_date: string | null;
  end_date: string | null;
  venue: string;
  status: string;
  round: string;
}

// ============================================================================
// Golf Tournament Detail types
// ============================================================================

export interface GolfMarketGroup {
  type: string;
  label: string;
  market_ids: number[];
  market_names?: string[];
}

export interface GolfTournamentDetailResponse {
  tournament: {
    name: string;
    slug: string;
    key: string;
    is_major: boolean;
    is_womens: boolean;
    start_date: string | null;
    end_date: string | null;
    venue: string | null;
    location: string | null;
    schedule_status: string | null;
    /** #9212 — see `FeedTournamentData.champion`. */
    champion?: string | null;
    commence_time: string | null;
    resolution_date: string | null;
    // Live leaderboard metadata (#16769)
    live_state?: GolfLiveState | null;
    current_round?: number | null;
    cut_line?: GolfCutLine | null;
    leaderboard_updated_at?: string | null;
    play_status?: string | null;
    delay_reason?: string | null;
    champion_recap?: GolfChampionRecap | null;
  };
  golfers: GolfGolfer[];
  overflow_outcomes?: GolfOverflowOutcome[];
  markets: GolfMarketGroup[];
  related_futures?: GolfRelatedFutureMarket[];
  evolution_market_id: number | null;
  biggest_movers: GolfMover[];
  movers_1h?: GolfMover1h[];
  h2h_matchups?: GolfH2HMatchup[];
  // #951: per-round "Round N Top M Finishers" markets, grouped by round → tier.
  // L2-89: also carries "End of Round N Leader" fields (kind="leader"); `label`
  // is the pre-formatted card title ("Round Leader" / "Top N Finishers").
  round_top_groups?: {
    market_id: number;
    market_name: string;
    round: number | null;
    top_n: number | null;
    kind?: "top" | "leader";
    label?: string;
    source?: string;
    outcomes: { name: string; probability: number | null }[];
  }[];
}

// ============================================================================
// Golf Leaderboard types
// ============================================================================

export interface GolfLeaderboardPlayer {
  position: string;
  name: string;
  score: string;
  total_score_raw: number | null;
  today: string;
  today_raw: number | null;
  thru: string;
  hole: string;
  win_prob: number;
  rendered_percent?: number | null;
  win_prob_change: number | null;
  position_change: number | null;
  top_5_prob: number | null;
  top_10_prob: number | null;
  top_20_prob: number | null;
  make_cut_prob: number | null;
  current_round: number | null;
  is_cut?: boolean | null;
  finish_probabilities?: GolfGolfer["finish_probabilities"];
  finish_source_marks?: GolfGolfer["finish_source_marks"];
  headshot_url?: string | null;
  headshot_presentation?: "portrait" | "monogram" | null;
  headshot_monogram?: GolfHeadshotMonogram | null;
  headshot_credit?: string | null;
  movement_1h?: number | null;
  movement_1h_points?: number | null;
}

export interface GolfLeaderboardResponse {
  status: "live" | "completed" | "no_event";
  live_state?: GolfLiveState | null;
  event_name: string | null;
  current_round: number | null;
  cut_line?: GolfCutLine | null;
  play_status?: string | null;
  delay_reason?: string | null;
  movers_1h?: GolfMover1h[];
  last_updated: string | null;
  tour: string;
  player_count: number;
  has_snapshot: boolean;
  players: GolfLeaderboardPlayer[];
  message?: string;
}

// ============================================================================
// Tournament Progression types
// ============================================================================

export interface ProgressionStage {
  key: string;
  label: string;
  order: number;
  market_id: number | null;
  market_name: string | null;
  /** Derived (#927): championship-grid column where every team is decided (0/1);
   *  rendered de-emphasized as "decided" instead of live bars. */
  resolved?: boolean;
}

export interface ProgressionParticipant {
  name: string;
  team_id: number | null;
  logo_url: string | null;
  primary_color: string | null;
  conference: string | null;
  region: string | null;
  seed: number | null;
  record: string | null;
  probabilities: Record<string, number | null>;
  /** Complete-field server allocation, carried by the exact golf card receipt. */
  rendered_percents?: Record<string, number | null>;
  changes_24h: Record<string, number | null>;
  /** null = live/trading. "missing"/"unavailable" come from the championship
   *  grid register cutover (Q295) and render as an honest empty cell. */
  status: Record<string, "clinched" | "eliminated" | "missing" | "unavailable" | null>;
  /** Per-source probabilities for each stage (optional, from championship grid) */
  sources_data?: Record<string, { source: string; probability: number }[]>;
}

export interface ProgressionResponse {
  sport: string;
  tournament_name: string | null;
  stages: ProgressionStage[];
  participants: ProgressionParticipant[];
  /**
   * The golf card snapshot the Win column was bound to (UX-P271), echoed so the
   * caller can tell whether it is the one it asked for. When this differs from
   * the receipt sent, the table could not bind to the card on screen — the
   * snapshot was evicted, or the caller predates the deploy — and the page
   * re-reads the card past its HTTP cache so the two converge. Null for
   * non-golf progressions and when no card is available.
   */
  golf_card_receipt?: string | null;
}

/** Playoff grid types (league-wide cross-source progression) */
export interface PlayoffGridStageSource {
  source: string;
  probability: number | null;
  market_id: number;
  change_24h: number | null;
}

export interface PlayoffGridStageData {
  sources: PlayoffGridStageSource[];
  probability: number | null;
  change_24h: number | null;
  status: "clinched" | "eliminated" | null;
  market_id: number | null;
}

export interface PlayoffGridTeam {
  name: string;
  team_id: number | null;
  logo_url: string | null;
  primary_color: string | null;
  secondary_color: string | null;
  conference: string | null;
  division: string | null;
  record: string | null;
  stages: Record<string, PlayoffGridStageData>;
}

export interface PlayoffGridStage {
  key: string;
  label: string;
  order: number;
  market_count: number;
  sources: string[];
  market_ids: number[];
}

export interface PlayoffGridResponse {
  sport: string;
  league: string | null;
  season: string | null;
  stages: PlayoffGridStage[];
  teams: PlayoffGridTeam[];
  sources: string[];
}

/** Championship Grid types (new /api/playoffs/{league_slug} endpoint) */

export interface ChampionshipGridColumn {
  key: string;
  label: string;
  order: number;
  sequential: boolean;
  /** Primary market ID for this column (for evolution chart) */
  market_id?: number | null;
  /** All market IDs for this column (cross-source aggregation) */
  market_ids?: number[];
  /** Derived (#927): true when every team is decided (0/1) for this column, so
   *  it can be de-emphasized instead of rendered as live probability bars. */
  resolved?: boolean;
}

export interface ChampionshipGridCellSource {
  source: string;
  probability: number;
}

export interface ChampionshipGridCell {
  /** Null for every non-live cell: settled and missing cells carry a state,
   *  not a number (Q295 register cutover). */
  merged_probability: number | null;
  sources: ChampionshipGridCellSource[];
  trend_24h: number | null;
  is_minimum_tick?: boolean;
  /** Register-backed cell state — one of the C108 reader states
   *  (live / won / eliminated / missing / unavailable). Absent on
   *  pre-register cached payloads. Normalize via `lib/gridCellState`. */
  state?: string | null;
}

export interface ChampionshipGridTeam {
  name: string;
  short_name: string;
  team_id: number | null;
  logo_url: string | null;
  primary_color: string | null;
  secondary_color: string | null;
  record: string | null;
  conference: string | null;
  division: string | null;
  region: string | null;
  seed: number | null;
  cells: Record<string, ChampionshipGridCell>;
}

export interface ChampionshipGridMover {
  name: string;
  short_name: string;
  team_id: number | null;
  column: string;
  change_24h: number;
  direction: "up" | "down";
  logo_url: string | null;
  primary_color: string | null;
}

export interface ChampionshipGridTrendChart {
  column: string;
  top: number;
  timeline: { timestamp: string; outcomes: Record<string, number> }[];
  outcomes?: {
    name: string;
    current_probability: number | null;
    primary_color?: string | null;
  }[];
}

export interface ChampionshipGridTournament {
  name: string;
  course: string;
  start_date: string;
  end_date: string;
  location: string;
  country: string;
  status: string;
  current_round: number | null;
}

/** A single golf tour event (returned in events array for multi-tour golf) */
export interface ChampionshipGridEvent {
  tour: string;
  tour_name: string;
  tournament: ChampionshipGridTournament;
  columns: ChampionshipGridColumn[];
  teams: ChampionshipGridTeam[];
  movers: ChampionshipGridMover[];
  trend_chart: ChampionshipGridTrendChart;
  team_count: number;
  field_count: number;
  sources_available: string[];
}

export interface ChampionshipGridResponse {
  league: string;
  name: string;
  season: string | null;
  columns: ChampionshipGridColumn[];
  teams: ChampionshipGridTeam[];
  grouped_teams: Record<string, ChampionshipGridTeam[]> | null;
  movers: ChampionshipGridMover[];
  trend_chart: ChampionshipGridTrendChart;
  team_count: number;
  last_updated: string;
  sources_available: string[];
  /** Championship column market ID for evolution chart */
  championship_market_id?: number | null;
  /** Golf-specific fields */
  tournament?: ChampionshipGridTournament | null;
  field_count?: number;
  source_of_truth?: string;
  /** Multi-tour golf events */
  events?: ChampionshipGridEvent[];
  /** #901: server returns {error:"timeout"} (HTTP 200) when the grid rebuild
   *  exceeds the 25s wait_for — the frontend must treat this as an error, not
   *  an empty/infinite-skeleton state. */
  error?: string;
  /** #1484 truthful degradation. The route labels a last-good serve rather than
   *  passing it off as this minute's build, and it grades the two causes
   *  differently — see `_mark_last_good` in `routes/playoffs.py`:
   *
   *  * `stale` alone (`stale_reason: "cache_miss"`) is ROUTINE — the fresh key
   *    was cold between warms, so the bounded last-good key answered. The grid
   *    is real and complete, just not this minute's. Worth a timestamp, never
   *    an alarm: three healthy grids carry it on an ordinary deploy.
   *  * `degraded` (`degraded_reason: "timeout"`) is a REAL DEFECT — the live
   *    build FAILED and old numbers are standing in for a measurement that
   *    could not be made. It must read as one.
   *
   *  Both were published and neither was read, so a degraded grid rendered
   *  identically to a fresh one (UX-P175). */
  stale?: boolean;
  stale_reason?: string;
  degraded?: boolean;
  degraded_reason?: string;
}

/** Team Progression types (event detail → championship grid row) */
export interface TeamProgressionStage {
  key: string;
  label: string;
  probability: number | null;
  trend_24h: number | null;
  sources: ChampionshipGridCellSource[];
}

export interface TeamProgressionRow {
  name: string;
  short_name: string;
  team_id: number | null;
  logo_url: string | null;
  primary_color: string | null;
  secondary_color: string | null;
  record: string | null;
  conference: string | null;
  stages: TeamProgressionStage[];
}

export interface TeamProgressionResponse {
  event_id: number;
  league: string | null;
  league_name?: string;
  grid_url?: string;
  columns?: { key: string; label: string; order: number }[];
  home_team: TeamProgressionRow | null;
  away_team: TeamProgressionRow | null;
}

/** Golf schedule types */
export interface GolfScheduleEvent {
  event_id: string;
  name: string;
  course: string | null;
  start_date: string | null;
  end_date: string | null;
  location: string | null;
  country: string | null;
  status: "current" | "upcoming" | "completed" | string;
  current_round: number | null;
  is_current: boolean;
}

export interface GolfScheduleTour {
  tour: string;
  tour_name: string;
  events: GolfScheduleEvent[];
  current_event_id: string | null;
}

export interface GolfScheduleResponse {
  tours: GolfScheduleTour[];
  last_updated: string;
}

/** Probability timeline types (for TournamentChart) */
export interface TimelineOutcomeMeta {
  id: number | null;
  name: string;
  current_probability: number | null;
  rank?: number | null;
  probability_change_24h?: number | null;
  opening_probability?: number | null;
  // Team enrichment
  team_id?: number | null;
  logo_small?: string | null;
  logo_large?: string | null;
  primary_color?: string | null;
  secondary_color?: string | null;
  abbreviation?: string | null;
  record?: string | null;
  location?: string | null;
  espn_id?: string | null;
  /** #9387/#10224 — opted-in timelines only; same meaning as on FuturesOutcome. */
  contributing_sources?: string[];
  observed_at?: string | null;
  aggregation_rule?: string | null;
}

export interface TimelineEntry {
  timestamp: string;
  outcomes: Record<string, number>;
}

export interface ProbabilityTimelineResponse {
  market_id: number;
  market_name: string;
  sport_category?: string | null;
  source?: string | null;
  /** Present when this is a cross-source merged timeline */
  canonical_key?: string | null;
  /** Sources contributing to the merged timeline */
  sources?: string[];
  hours: number;
  top: number;
  bucket_seconds: number;
  timeline: TimelineEntry[];
  outcomes: TimelineOutcomeMeta[];
  /** #9387/#10224 — present only when the caller opted in. `history_basis`
   *  names the single source whose history `timeline` is; the current column
   *  (`outcomes[].current_probability`) follows `representation`. */
  representation?: FuturesRepresentation;
  question_identity?: FuturesQuestionIdentity | null;
  contributing_sources?: string[];
  representation_fallback?: string;
  history_basis?: FuturesHistoryBasis;
}

// ============================================================================
// March Madness types
// ============================================================================

export interface MarchMadnessTeam {
  team_name: string;
  probability: number;
  rendered_percent?: number | null;
  movement_24h: number | null;
  opening_probability: number | null;
  sources: Record<string, number>;
  seed: number | null;
  region: string | null;
  is_eliminated: boolean;
  is_alma_mater: boolean;
  american_odds: string;
}

export interface BracketGame {
  event_id: number;
  round: string | null;
  region: string | null;
  home_team: string;
  away_team: string;
  seed_home: number | null;
  seed_away: number | null;
  score_home: number | null;
  score_away: number | null;
  status: string;
  commence_time: string | null;
  prob_home: number | null;
  prob_away: number | null;
  historical_upset_rate: number | null;
  seed_context: string | null;
  ei: number | null;
}

export interface MarchMadnessBracket {
  regions: string[];
  games: BracketGame[];
}

export interface MarchMadnessUpset {
  event_id: number;
  winner: string;
  loser: string;
  seed_winner: number;
  seed_loser: number;
  score: string;
  winner_pre_game_prob: number | null;
  historical_upset_rate: number | null;
  round: string | null;
}

export interface MarchMadnessCinderella {
  team_name: string;
  seed: number;
  region: string | null;
  title_odds: number;
  games_won: number;
  games_played: number;
}

export interface MarchMadnessMover {
  team_name: string;
  movement_24h: number;
  probability: number;
  seed: number | null;
}

export interface SeedHistoryEntry {
  higher_seed: number;
  lower_seed: number;
  matchups: number;
  higher_wins: number;
  upset_pct: number;
  label: string;
}

export interface NotableUpset {
  year: number;
  seed_winner: number;
  seed_loser: number;
  winner: string;
  loser: string;
  score: string;
  note: string;
}

export interface BracketBusterInsight {
  event_id: number | null;
  winner: string;
  loser: string;
  seed_winner: number | null;
  seed_loser: number | null;
  score: string;
  round: string | null;
  title_odds_before: number;
  title_odds_after: number;
  title_odds_delta: number;
  narrative: string | null;
}

export interface MarchMadnessResponse {
  tournament_type: 'mens' | 'womens';
  tournament_state: 'pre_selection' | 'pre_tournament' | 'in_progress' | 'completed';
  display_name: string;
  selection_sunday: string;
  championship_date: string;
  championship_odds: MarchMadnessTeam[];
  bracket: MarchMadnessBracket | null;
  live_games: BracketGame[];
  upsets: MarchMadnessUpset[];
  cinderellas: MarchMadnessCinderella[];
  biggest_movers: MarchMadnessMover[];
  seed_history: SeedHistoryEntry[];
  notable_upsets: NotableUpset[];
  alma_mater_teams: string[] | null;
  bracket_buster_insights: BracketBusterInsight[];
}

// ============================================================================
// Sport Hierarchy Types (for /sport/ page architecture)
// ============================================================================

export interface SportLeague {
  slug: string;
  name: string;
  sport_keys: string[];
  /**
   * Championship-grid slug, served from `SPORT_HIERARCHY` (UX-P062 / #1743).
   *
   * Register E5: this was a `GRID_SLUG_MAP` hardcoded inside the league page. Grid
   * slugs are register data — a copy in a page is a second register that drifts
   * the first time a grid is renamed. Absent for leagues with no grid.
   */
  grid_slug?: string | null;
}

export interface SportShowcaseEvent {
  name: string;
  type: string;
  /**
   * The open, priced market that IS this competition, when we hold one (#6249).
   *
   * Null is the honest answer for Wimbledon in September, and it is what the
   * "odds available closer to the event" card is FOR. The card only earns that
   * sentence when this is null — it was printing it for the Super Bowl beside
   * 32 priced teams, because the page had no way to ask.
   *
   * Which market counts as which competition is decided server-side against an
   * allowlist of provider ids (`app/utils/showcase_futures.py`), never by
   * matching this `name` against market names here: "Champions League" matches
   * the women's competition and the league phase too, which is a live defect
   * one surface over (#6250).
   */
  futures_market_id?: number | null;
  /** How many outcomes that market prices — the card's only number. */
  futures_priced_outcomes?: number | null;
}

export interface SportHierarchy {
  slug: string;
  name: string;
  leagues: SportLeague[];
  showcase_events: SportShowcaseEvent[];
}

export interface SportHierarchyListResponse {
  sports: SportHierarchy[];
}

// #999 Event Concept Pages (slice 1) — generic envelope for /api/event/{key}.
export interface EventConceptCompetitor {
  name: string;
  probability: number | null;
  // Server allocation for a complete one-winner field, or a proven two-sided
  // bout's hero (#6816, both-or-neither via `servedBoutPercents`).
  rendered_percent?: number | null;
  // L2-81: authoritative settled winner flag (from resolution). When the event is
  // settled the leaderboard renders the champion as "Won" instead of a stale %.
  won?: boolean | null;
  // L2-66 golf live-mode fields (present only when the tournament is in play):
  position?: string | null;      // leaderboard position, e.g. "T3"
  score_to_par?: number | null;  // total score to par (negative = under)
  today_score?: number | null;
  thru?: string | null;          // holes played this round, "F" = finished
  current_round?: number | null;
  prob_delta_live?: number | null; // L2-69: in-play win-prob move in POINTS ("who's charging")
  // L2-71: compact downsampled probability series (top competitors only), so the
  // leaderboard sparkline + race chart read from the envelope in one fetch.
  outcome_id?: number;
  history?: { timestamp: string; probability: number }[];
  // L2-130: entity linkage — national-team crest/identity for the winner-field
  // leaderboard (soccer World Cup). Present only where a competitor resolves to a
  // known team; absent (honest gap) otherwise.
  team?: EventConceptTeamRef | null;
  // #210: elimination FROM STRUCTURE — `{ out, round }` (settled knockout loss or
  // group non-advancer; price never decides). The legacy `boolean` shape may
  // still arrive from a pre-#210 cached envelope during rollout — consumers
  // (isEliminatedCompetitor) accept both.
  eliminated?: EventConceptElimination | boolean | null;
  [k: string]: unknown;
}

// #210: structure-based elimination envelope. `out` is the authoritative OUT
// signal; `round` is the round the competitor exited in (e.g. "Semifinal",
// "Group Stage"), or null when not derivable.
export interface EventConceptElimination {
  out: boolean;
  round?: string | null;
}

// L2-130: a resolved team-identity ref (crest + canonical name) carried on soccer
// winner-field competitors and matchup sides. All fields optional — a matchup side
// always has a `name`, but a crest only when the team resolves.
export interface EventConceptTeamRef {
  team_id?: number | null;
  name?: string | null;
  slug?: string | null;
  abbreviation?: string | null;
  logo?: string | null;
}

// L2-130: one side of a matchup (soccer duel child). Carries the team identity plus
// this side's blended win probability and (live/settled) score.
export interface EventConceptMatchupSide extends EventConceptTeamRef {
  probability?: number | null;
  score?: number | null;
}

export interface EventConceptSection {
  type: string;
  label: string;
  market_ids?: number[];
  market_names?: string[];
  [k: string]: unknown;
}

export interface EventConceptChildResult {
  state: "pending" | "closed" | "announced";
  evidence_kind: "none" | "venue_settlement" | "unconfirmed_grade" | "retracted_grade" | string;
  venue: string | null;
}

export interface EventConceptChild {
  // L2-130: matchup children (soccer games) come from the events table and carry
  // `event_id`, not `market_id` — so `market_id` is optional now.
  market_id?: number;
  market_name?: string;
  name?: string;
  probability?: number | null;
  settled?: boolean;
  // L2-175 Item 2b: the graded winner of a settled child (e.g. a completed Tour de
  // France stage). Emitted by the backend grading pass (#249 Item 4c). When present
  // (or a `settled` outcome carries `won:true`) the stage card renders the winner +
  // "Won" chip instead of two riders at 90%+ stale independent-binary prices.
  graded_winner?: string | null;
  // #5349: additive per-category/prop settlement provenance emitted by event_awards.py.
  result?: EventConceptChildResult | null;
  // #6816: `rendered_percent` — the whole percent the SERVER decided for this row
  // when the child is a proven two-sided bout (combat `kind: "fight"`), so the pair
  // cannot print 74 / 28. Read it through `servedBoutPercents` (both or neither),
  // never per row. Absent on a pre-#6816 cached envelope and on every other child.
  outcomes?: {
    name: string;
    probability: number | null;
    won?: boolean | null;
    rendered_percent?: number | null;
  }[];
  // L2-84: UFC cards tag children so the page splits fights (matchups rail) from
  // props (dedicated props section). Other domains leave these unset (all → rail).
  // L2-130: soccer bracket games tag `kind:"matchup"` and render as team duels.
  kind?: "fight" | "prop" | "matchup";
  prop_type?: "method" | "rounds" | "distance" | "occurrence" | string;
  // L2-130 matchup (soccer duel) fields — present only when kind === "matchup":
  event_id?: number;
  status?: string; // an EventStatus, widened here because this payload is loosely typed
  commence_time?: string | null;
  home?: EventConceptMatchupSide;
  away?: EventConceptMatchupSide;
  [k: string]: unknown;
}

export interface EventConceptResponse {
  event: {
    key: string;
    // L2-113: pretty, self-resolving URL slug (combat: headliner + date-token; golf:
    // the clean tournament slug). Absent on domains that haven't adopted it yet.
    slug?: string | null;
    domain: string;
    // #5603 (Brief18), event-page half: the EVIDENCED sport for this event, when
    // the server has one. `domain` is the routing namespace (`event:ufc:<token>`
    // covers all of MMA plus slap fighting), so it is not a label — see
    // `conceptDomainLabel`. Absent, never null-as-blank, on every domain the
    // backend makes no claim about, and absent from any envelope cached before
    // PR #6801 released (`/api/event` carries an 86400s positive mirror).
    sport_label?: string | null;
    name: string | null;
    status: "upcoming" | "live" | "settled" | "unknown";
    start_date?: string | null;
    end_date?: string | null;
    venue?: string | null;
    location?: string | null;
    is_major?: boolean;
    // L2-66: freshness stamp for live-mode (ISO); null unless live data was fused.
    as_of?: string | null;
    live_mode?: string | null; // e.g. "golf_leaderboard"
  };
  primary: {
    kind: "winner_field" | "co_equal_list";
    label: string;
    competitors: EventConceptCompetitor[];
    overflow_outcomes?: GolfOverflowOutcome[];
    evolution_market_id?: number | null;
  };
  sections: EventConceptSection[];
  children: EventConceptChild[];
  // L2-121: the shared PropsSection body (THE SCRIPT → THE DIVERGENCE) for the
  // FIELD hero — one mark per prop, each tracking its current-favorite outcome's
  // opening (`pregame_mark`) → current probability. Golf emits it today (empty
  // when settled or when no usable marks exist); domains that don't emit it fall
  // back to the plain props rendering. Same PropMark contract the DUEL page uses.
  props_script?: {
    key: string | number;
    market_id?: number;
    label: string;
    // Prop archetype (Alex's ruling, The Open 2026): the SHAPE decides the
    // visual — binary → divergence bar, ladder → QuantityGroup rungs, field →
    // named top-N mini-race (never a probability without a name). Absent on
    // domains that haven't adopted it (game props) → legacy row rendering.
    kind?: "binary" | "ladder" | "field" | null;
    // The bare question ("Top American Golfer") — the label may bake in the
    // favorite's name for legacy rendering.
    question?: string | null;
    // Top priced outcomes: field → top 3 by probability, ladder → its rungs,
    // binary → []. Probability-only ({name, probability, opening_probability}).
    outcomes?: {
      name: string | null;
      probability: number | null;
      opening_probability?: number | null;
    }[] | null;
    pregame_mark: number | null;
    current: number | null;
    graded_result?: "hit" | "miss" | "push" | null;
    graded_label?: string | null;
    // The Open 2026 p0 (settled-means-settled): a concluded round's leader prop
    // is graded even while the tournament is live. When true the mark renders as
    // WHAT HIT regardless of the section's overall state — never live odds for a
    // completed round.
    settled?: boolean | null;
    // L2-123 / #199: honest pending label for a family with no real price
    // ("Opens after Round N" / "No market yet") — no fabricated flat, never blank.
    pending_label?: string | null;
  }[];
  movers: { name?: string; change?: number | null; [k: string]: unknown }[];
  // Same-day live feature (2026-07-19): AI-generated live commentary box, present
  // ONLY on The Open Championship page while play is LIVE. Grounded strictly in
  // the leaderboard/win-probability numbers; absent (no box) otherwise or when
  // generation is unavailable — never a broken/empty box.
  commentary?: {
    text: string;
    generated_at?: string | null;
    as_of?: string | null;
  } | null;
  // UX-P065 (#1744 step 2a): the standing competition this page is an EDITION of.
  // Absent when the concept key maps to no register row, or when the register knows
  // the competition but has no edition to name (honest-empty, ruling 027).
  // Dates are absolute and the client computes any countdown — the envelope is
  // mirrored for up to 24h, so a server-side "in 240 days" would be wrong for most
  // of its life.
  competition?: {
    slug: string;
    name: string | null;
    domain?: string | null;
    // #12430: the edition this page IS ("The Oscars 2027"). Null on a standing page
    // ("The Masters"), absent on an envelope cached before the field existed.
    edition?: CompetitionEdition | null;
    next_edition?: CompetitionEdition | null;
    last_edition?: CompetitionEdition | null;
  } | null;
}

export interface CompetitionEdition {
  name: string | null;
  slug: string | null;
  // ⚠️ DECLARED, not guaranteed to resolve. Two edition keys in the calendar 404 in
  // production today (event:golf:masters-2027, event:golf:ryder-cup-2027) while their
  // year-less siblings serve. Do NOT turn this into a link without checking it first.
  concept_key: string | null;
  start: string | null; // ISO date (YYYY-MM-DD)
  end: string | null; // ISO date (YYYY-MM-DD)
  // #12201: "approximate" is a conventional window nobody has announced. It
  // prints as a month ("September 2027"), never a day, and no days count to it.
  date_confidence?: "confirmed" | "approximate" | null;
}

/* ─── Tournament extensions on a standard event page (UX-P152) ───
 *
 * A tournament is a container for ordinary events (Alex, 2026-08-28), so a
 * tennis match renders on `/events/{id}` like any other game and the tournament
 * adds sections to it. This is what `GET /api/tournaments/by-event/{id}`
 * returns.
 *
 * `advancement` deliberately reuses the shape of the league grid's per-team
 * progression, so one component renders both. See
 * `components/event/AdvancementPath`.
 */

export interface TournamentAdvancementStage {
  key: string;
  /** "Quarter-finals" — the destination in words, from the register's column. */
  label: string;
  probability: number | null;
  /** `null` when nothing was measured twice — never a 0 standing in for it. */
  trend_24h: number | null;
  sources: { source: string; probability: number | null }[];
}

export interface TournamentAdvancementRow {
  name: string;
  short_name: string;
  team_id: number | null;
  logo_url: string | null;
  primary_color: string | null;
  secondary_color: string | null;
  /** The one standing fact a draw holds about a player — "Seed 3". */
  record: string | null;
  conference: string | null;
  stages: TournamentAdvancementStage[];
  /**
   * Does the ladder fall the way a draw must — never likelier later?
   *
   * `false` means the market priced "reach the final" above "reach the semis"
   * for this player. Reported and not corrected (the grid's standing ruling:
   * 21 of 84 ladder players violate it, all in the sub-5% tail, and it is the
   * market's own incoherence). The card says so out loud, because at one
   * match's magnification a silent inversion reads as our mistake.
   */
  monotonic?: boolean;
}

export interface TournamentAdvancement {
  event_id: number;
  league: string | null;
  league_name?: string;
  grid_url?: string | null;
  columns?: { key: string; label: string; order: number }[];
  home_team: TournamentAdvancementRow | null;
  away_team: TournamentAdvancementRow | null;
  /** `event` when the two cards were ordered against the event row, else `register`. */
  side_order?: "event" | "register";
}

export interface EventTournamentResponse {
  event_id: number;
  /** `null` for almost every event on the site — the ordinary answer, not an error. */
  tournament: { slug: string; title: string; url: string } | null;
  /** Named, when there is one: `NOT_IN_REGISTER`, `REGISTER_MOVED`. */
  reason?: string;
  /**
   * Has the authority actually NAMED a start time for this fixture? (#3829)
   *
   * `true` — ESPN listed it and said there is no time yet, so its
   * `commence_time` is a placeholder and printing an hour off it is a
   * fabrication. `false` — a real published hour. `null`/absent — it is not on
   * today's order of play and we hold no opinion.
   *
   * **`null` is not `false`.** The only thing that may suppress a clock is an
   * explicit `true`; an absent flag leaves the page exactly as it was, which is
   * what keeps a finished match — always absent from today's slate — printing
   * the real time it was actually played at.
   */
  start_is_tbd?: boolean | null;
  matchup_key?: string;
  round?: string | null;
  draw_label?: string | null;
  advancement?: TournamentAdvancement | null;
  props: MatchProp[];
  props_count: number;
  props_dropped: Record<string, number>;
  decided: boolean;
  /**
   * The decided result — winner, score line and how it ended (#2443, #2447).
   *
   * The route has always returned this beside `decided`, and until #2443
   * nothing read it and it was not even declared here, which is the whole
   * reason a settled US Open match could render a `FINAL` badge with no
   * outcome under it. Optional, because the ordinary answer for an event that
   * is not in a tournament — or is in one and has not been played — is that
   * there is no result yet.
   *
   * It is the SAME shape the tournament's own results list holds, so it also
   * carries `players[].image` — the register's censused `player_image` block,
   * the one the tournament page's `PlayerAvatar` renders — which is what lets
   * the event hero draw a photograph of the person instead of falling through
   * a TEAM logo ladder to initials (#2447).
   *
   * Typed off `TournamentResult` rather than restated: a second copy of this
   * shape is a second thing to keep in step with `build_results`. #2443 and
   * #2447 each declared this field for their own reader and the two
   * declarations sat eleven lines apart; one field, one docstring.
   */
  result?: TournamentResult | null;
  /**
   * Where to watch, by region (UX-P154). The route has always returned it —
   * `"broadcasts": reg.broadcasts` — and nothing read it, because Alex's
   * ruling 7 put where-to-watch behind the match row's tap and the row owned
   * the drawer. UX-P154 deleted the drawer (the whole card is the link now), so
   * the ruling's "detail view" is this page and the field is finally consumed.
   */
  broadcasts?: { region: string; channels: string[]; note: string | null }[];
  generated_at?: string;
}
/** #12581: the server's selected contributors; clients do not reconstruct them. */
export interface SourceMark {
  state: "single" | "blend" | "settled" | "none";
  /** The actual server calculation, without inferred weights or depth. */
  method?: string;
  sources: {
    key: string;
    name: string;
    probability: number;
    observed_at: string | null;
    count?: number;
    reason?: string;
  }[];
  settled?: { source: string | null; result: string; at: string | null };
  reason?: string;
}

/**
 * Batch result for multi-ID lookups that distinguishes healthy items from
 * individual failures so a caller never drops failed items silently (#14655).
 */
export interface SettledBatchResult<T> {
  items: T[];
  failedIds: number[];
}

export type OutgoingShareSurface = "card" | "page" | "game" | "my_stuff" | "menu";

export type OutgoingShareContentType =
  | "event"
  | "futures"
  | "grid"
  | "collection"
  | "game"
  | "scorecard"
  | "my_odds"
  | "challenge";

export interface OutgoingShareLinkInput {
  path: string;
  surface: OutgoingShareSurface;
  contentType: OutgoingShareContentType;
  itemId: string | number;
  params?: Record<string, string | number | null | undefined>;
  hash?: string | null;
}
