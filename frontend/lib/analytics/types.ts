/**
 * Google Analytics 4 Event Types for Bain Luck
 *
 * Taxonomy Hierarchy:
 * - Category: High-level grouping (navigation, filter, event_interaction, etc.)
 * - Action: What happened (view, click, change, etc.)
 * - Parameters: Rich context about the event
 *
 * @see https://developers.google.com/analytics/devguides/collection/ga4/reference/events
 */

import type { MarketShape } from '@/lib/marketShape';
// The event state vocabulary has ONE definition (live/048). Analytics had
// its own copy, so a new status was a type error here before it was ever a
// reporting gap — which is the right failure, but only once.
import type { EventStatus } from '@/lib/types';

// ============================================================================
// User Properties (set once per session/user change)
// ============================================================================

export interface UserProperties {
  /** Internal user ID - enables cross-platform tracking */
  user_id?: string;
  /** Current authentication state */
  login_status: 'anonymous' | 'logged_out' | 'logged_in';
  /** Platform identifier */
  platform: 'web' | 'ios' | 'android';
  /** User's preferred sport (derived from behavior) */
  preferred_sport?: string;
  /** Account type if applicable */
  account_type?: 'free' | 'premium';
}

// ============================================================================
// Consent State
// ============================================================================

export type ConsentState = 'granted' | 'denied';

export interface ConsentSettings {
  analytics_storage: ConsentState;
  ad_storage: ConsentState;
  ad_user_data: ConsentState;
  ad_personalization: ConsentState;
}

// ============================================================================
// Navigation Events
// ============================================================================

export interface PageViewParams {
  page_type: 'home' | 'event_detail' | 'sport' | 'error'
    | 'pulse' | 'pulse_hof' | 'about' | 'models'
    | 'futures' | 'futures_detail' | 'market_moves' | 'oscars'
    | 'search' | 'my_stuff' | 'preferences' | 'onboarding'
    | 'share' | 'golf' | 'golf_tournament' | 'event_concept' | 'category' | 'category_index' | 'admin_taxonomy' | 'admin_matching' | 'admin_cohort_views' | 'explore'
    | 'march_madness' | 'march_madness_picks' | 'playoff_grid' | 'oscars_pool'
    | 'leagues_index' | 'admin_dashboard' | 'admin_eval' | 'admin_discover_quality' | 'admin_story'
    | 'masters_live'
    | 'sport_hub' | 'sport_league' | 'sport_event'
    | 'tournament'
    // UX-P149: one match's own page under a tournament hub.
    | 'tournament_match'
    | 'wrestlemania'
    | 'weather'
    | 'economics'
    | 'politics'
    | 'team'
    | 'discover'
    | 'entertainment'
    | 'privacy'
    | 'prediction_stats'
    | 'calibration'
    | 'evals'
    | 'competition_hub'
    // /guess, the unlisted guessing game (425: C). Its own value, so its
    // visits are never counted with another page's.
    | 'guess'
    | 'sports'
    | 'scorecard'
    | 'bug_reports'
    | 'admin_grade'
    | 'picture_credits'
    | 'admin_guess_quality';
  page_path: string;
  page_title: string;
  /** For event_detail pages */
  event_id?: number;
  sport?: string;
  league?: string;
  event_status?: EventStatus;
  /** Referrer info */
  referrer?: string;
  /** Internal navigation source */
  navigation_source?: 'direct' | 'internal' | 'external';
  /** Sanitized landing UTM tags attached to first page_view after grant (#14566) */
  campaign_source?: string;
  campaign_medium?: string;
  campaign_name?: string;
}

export interface NavigationClickParams {
  click_type: 'logo' | 'back' | 'footer_link' | 'search_typeahead' | 'nav_tab';
  from_page: string;
  to_page: string;
}

// ============================================================================
// Filter Events
// ============================================================================

export interface FilterCategoryParams {
  action: 'select' | 'deselect';
  category: string;
  category_tier: 1 | 2 | 3;
  previous_category?: string | null;
  /** How many events are in this category */
  event_count?: number;
}

export interface FilterLeagueParams {
  action: 'select' | 'deselect';
  league: string;
  league_display_name: string;
  category: string;
  league_tier: 1 | 2 | 3;
  previous_league?: string | null;
}

export interface FilterViewModeParams {
  mode: 'smart' | 'time' | 'closeness';
  previous_mode: 'smart' | 'time' | 'closeness';
}

export interface FilterMoreSportsParams {
  expanded: boolean;
  visible_categories: string[];
}

// ============================================================================
// Event Interaction Events
// ============================================================================

export interface EventCardClickParams {
  event_id: number;
  sport: string;
  league: string;
  league_tier: 1 | 2 | 3;
  home_team: string;
  away_team: string;
  status: EventStatus;
  home_probability: number | null;
  away_probability: number | null;
  /** Is this a close game (<10% difference)? */
  is_close_game: boolean;
  /** Is this game currently live? */
  is_live: boolean;
  /** Where on the page was this card? */
  source_section: 'featured' | 'feed' | 'sport_category' | 'recently_finished' | 'archived' | 'search_results' | 'pinned' | 'my_stuff';
  /** Position in the list (0-indexed) */
  position_index: number;
  /** Time until game starts (minutes, negative if started) */
  minutes_to_start: number;
}

export interface EventCardImpressionParams {
  /** Batch of event IDs that were viewed */
  event_ids: number[];
  source_section: 'featured' | 'sport_category' | 'recently_finished' | 'archived' | 'pinned';
  /** Viewport info */
  viewport_position: 'above_fold' | 'below_fold';
}

export interface EventDetailViewParams {
  event_id: number;
  sport: string;
  league: string;
  home_team: string;
  away_team: string;
  status: EventStatus;
  home_probability: number | null;
  away_probability: number | null;
  is_close_game: boolean;
  is_live: boolean;
  /** Is the data stale? */
  is_stale: boolean;
  is_needs_review: boolean;
  /** Number of bookmakers with data */
  bookmaker_count: number;
  /** Time until/since game start */
  minutes_to_start: number;
  /** Did user come from card click or direct link? */
  entry_method: 'card_click' | 'direct' | 'back_navigation';
}

export interface BookmakerHoverParams {
  event_id: number;
  bookmaker: string;
  home_probability: number | null;
  away_probability: number | null;
  is_divergent: boolean;
  is_stale: boolean;
}

// ============================================================================
// Section Events
// ============================================================================

export interface SectionToggleParams {
  action: 'expand' | 'collapse';
  section_type: 'sport_category' | 'league' | 'featured' | 'recently_finished' | 'archived' | 'more_sports';
  section_name: string;
  /** For sport categories or leagues */
  sport_category?: string;
  /** Number of items in the section */
  item_count?: number;
}

// ============================================================================
// Chart Events
// ============================================================================

export interface ChartTimeRangeParams {
  chart_type: 'probability_trend' | 'projected_score' | 'actual_score';
  event_id: number;
  range: 'all' | '24h' | '12h' | '6h' | '3h' | '1h' | 'live';
  previous_range: 'all' | '24h' | '12h' | '6h' | '3h' | '1h' | 'live';
  /** Did this range have data? */
  has_data: boolean;
  data_points_count: number;
}

export interface ChartDataPointHoverParams {
  chart_type: 'probability_trend' | 'projected_score' | 'actual_score';
  event_id: number;
  timestamp: string;
  /** The values at this point */
  home_value: number | null;
  away_value: number | null;
  /** Which bookmaker (if showing individual lines) */
  bookmaker?: string;
}

export interface ChartViewParams {
  chart_type: 'probability_trend' | 'projected_score' | 'actual_score';
  event_id: number;
  has_data: boolean;
  data_points_count: number;
  bookmaker_count: number;
  /** Time span of data in hours */
  data_span_hours: number;
}

// ============================================================================
// Engagement Events
// ============================================================================

export interface ScrollDepthParams {
  page_type: 'home' | 'event_detail' | 'sport' | 'error'
    | 'pulse' | 'pulse_hof' | 'about' | 'models'
    | 'futures' | 'futures_detail' | 'market_moves' | 'oscars'
    | 'search' | 'my_stuff' | 'preferences' | 'onboarding'
    | 'share' | 'golf' | 'golf_tournament' | 'event_concept' | 'category' | 'category_index' | 'admin_taxonomy' | 'admin_matching' | 'admin_cohort_views' | 'explore'
    | 'march_madness' | 'march_madness_picks' | 'playoff_grid' | 'oscars_pool'
    | 'leagues_index' | 'admin_dashboard' | 'admin_eval' | 'admin_discover_quality' | 'admin_story'
    | 'masters_live'
    | 'sport_hub' | 'sport_league' | 'sport_event'
    | 'tournament'
    // UX-P149: one match's own page under a tournament hub.
    | 'tournament_match'
    | 'wrestlemania'
    | 'weather'
    | 'economics'
    | 'politics'
    | 'team'
    | 'discover'
    | 'entertainment'
    | 'privacy'
    | 'prediction_stats'
    | 'calibration'
    | 'evals'
    | 'competition_hub'
    // /guess, the unlisted guessing game (425: C). Its own value, so its
    // visits are never counted with another page's.
    | 'guess'
    | 'sports'
    | 'scorecard'
    | 'bug_reports'
    | 'admin_grade'
    | 'picture_credits'
    | 'admin_guess_quality';
  depth_percent: 25 | 50 | 75 | 90 | 100;
  /** Page path for context */
  page_path: string;
  /** For event pages */
  event_id?: number;
}

export interface TimeOnPageParams {
  page_type: 'home' | 'event_detail' | 'sport' | 'error'
    | 'pulse' | 'pulse_hof' | 'about' | 'models'
    | 'futures' | 'futures_detail' | 'market_moves' | 'oscars'
    | 'search' | 'my_stuff' | 'preferences' | 'onboarding'
    | 'share' | 'golf' | 'golf_tournament' | 'event_concept' | 'category' | 'category_index' | 'admin_taxonomy' | 'admin_matching' | 'admin_cohort_views' | 'explore'
    | 'march_madness' | 'march_madness_picks' | 'playoff_grid' | 'oscars_pool'
    | 'leagues_index' | 'admin_dashboard' | 'admin_eval' | 'admin_discover_quality' | 'admin_story'
    | 'masters_live'
    | 'sport_hub' | 'sport_league' | 'sport_event'
    | 'tournament'
    // UX-P149: one match's own page under a tournament hub.
    | 'tournament_match'
    | 'wrestlemania'
    | 'weather'
    | 'economics'
    | 'politics'
    | 'team'
    | 'discover'
    | 'entertainment'
    | 'privacy'
    | 'prediction_stats'
    | 'calibration'
    | 'evals'
    | 'competition_hub'
    // /guess, the unlisted guessing game (425: C). Its own value, so its
    // visits are never counted with another page's.
    | 'guess'
    | 'sports'
    | 'scorecard'
    | 'bug_reports'
    | 'admin_grade'
    | 'picture_credits'
    | 'admin_guess_quality';
  seconds: number;
  page_path: string;
  event_id?: number;
  /** Was user actively engaged (not tabbed away)? */
  active_time_seconds: number;
}

export interface SessionEngagementParams {
  /** Total events viewed this session */
  events_viewed_count: number;
  /** Unique sports browsed */
  sports_browsed: string[];
  /** Total pages viewed */
  pages_viewed: number;
  /** Session duration in seconds */
  session_duration_seconds: number;
  /** Did user use filters? */
  used_filters: boolean;
  /** Did user view any charts? */
  viewed_charts: boolean;
}

// ============================================================================
// Error Events
// ============================================================================

export interface ApiErrorParams {
  error_type: 'network' | 'api' | 'timeout' | 'parse';
  endpoint: string;
  status_code?: number;
  error_message: string;
  /** Which page/component triggered this */
  context: string;
}

export interface RetryClickParams {
  error_type: 'api' | 'network' | 'load';
  context: string;
  retry_count: number;
}

export interface StaleDataViewParams {
  event_id: number;
  stale_minutes: number;
  is_live: boolean;
  data_type: 'odds' | 'score' | 'status';
}

// ============================================================================
// Performance / Observability Events (L2-189)
// ============================================================================

/**
 * Feed latency telemetry — bounded, non-PII. Emitted once per `/api/feed`
 * fetch from browser-visible timing/cache headers. Carries no token, cookie,
 * session id, user id, or market payload; `cohort` is a coarse audience label.
 */
export interface FeedTelemetryParams {
  /** Endpoint path only, e.g. "/api/feed" — never the query string / ids. */
  endpoint: string;
  /** Coarse audience bucket. */
  cohort: 'authenticated' | 'session_anon' | 'shared_anon';
  /** Backend cache disposition from `X-Feed-Cache` (or "unknown"). */
  cache_status: string;
  /** Backend compute time in ms from `X-Feed-Elapsed-Ms` (null if hidden). */
  backend_elapsed_ms: number | null;
  /** Client-observed time-to-response in ms. */
  duration_ms: number;
}

/**
 * A single Core Web Vital sample (LCP/INP/CLS/TTFB/FCP) reported via Next's
 * `useReportWebVitals`. Value units follow web-vitals (ms for time metrics,
 * unitless for CLS). No PII; page_path is a route path only.
 */
export interface WebVitalParams {
  /** Metric id, e.g. "LCP", "INP", "CLS", "TTFB", "FCP". */
  metric_name: string;
  /** Metric value (ms for time metrics; unitless score for CLS). */
  metric_value: number;
  /** web-vitals rating bucket when provided by the source. */
  rating?: 'good' | 'needs-improvement' | 'poor';
  /** Navigation type reported by web-vitals (navigate/reload/back-forward…). */
  navigation_type?: string;
  /** Route path the metric was measured on (no query string / ids). */
  page_path: string;
}

/**
 * SCREEN TIMING — the felt number, on every surface, on every platform.
 *
 * One packet per screen arrival. It answers the only latency question a reader
 * has: *how long until I could see a real card, and how long until I could use
 * the screen*. Deliberately identical in name and parameter shape to the iOS /
 * iPadOS / macOS / watchOS packet (`Services/ScreenTiming.swift`), so web and
 * native land in ONE table rather than two that have to be reconciled by hand.
 *
 * WHY NOT WEB VITALS. FCP fires when the SKELETON paints — a grey placeholder
 * grid is contentful — so a screen can post a 0.4 s FCP and still be showing the
 * reader nothing they came for. LCP names the largest element, which on a card
 * surface is usually a hero photograph. Neither is the felt number, and no
 * amount of aggregation turns them into it. `first_card_ms` is measured from a
 * real card actually being in the DOM, unskeletoned.
 *
 * CONVENTIONS, matching `MyStuffLoadParams` above so the two rails read alike:
 * every duration is milliseconds, and **-1 means "not measurable / did not
 * happen"** — never 0, which is a real and very different claim.
 *
 * Carries no uid, email, token, session id, item id, market text or URL. The
 * only free-ish string is `surface`, which is a bounded route slug derived from
 * `pathname` with every dynamic segment replaced (`/events/:id`), so a packet
 * cannot smuggle an entity id in the surface name.
 */
export interface ScreenTimingParams {
  /** Bounded route slug, dynamic segments masked — e.g. "discover", "events/:id". */
  surface: string;
  /**
   * `cold` = a document load (or a native cold app launch). `warm` = an in-app
   * transition to this screen with the runtime already up. Averaging the two
   * hides the only distinction the target is written in terms of (<3 s cold,
   * <1 s warm), so it is a dimension, never a blend.
   */
  entry: 'cold' | 'warm';
  /** Time to first contentful paint (web) / first frame (native). -1 if n/a. */
  shell_ms: number;
  /** 🔴 THE NEEDLE. Time until the first real, non-skeleton card was on screen. */
  first_card_ms: number;
  /** Time until the last above-the-fold real card appeared (first screen settled). */
  fold_ms: number;
  /** Time until the screen stopped blocking input / finished its critical work. */
  interactive_ms: number;
  /** Real cards above the fold when the first screen settled. */
  card_count: number;
  /** Coarse hardware class. `watch` exists so the Watch surface is not invisible. */
  device_class: 'phone' | 'tablet' | 'desktop' | 'watch' | 'unknown';
  /** Coarse network label from the Network Information API / native reachability. */
  network_class: string;
  /** Deploy tag (short commit sha, or "web") — never user data. */
  app_build: string;
  /**
   * Bounded outcome class. `ok` = a real card appeared. `empty` = the screen
   * legitimately had nothing to show. `no_card` = the budget expired with
   * neither — the failure that a timing-only rail reports as a FAST result,
   * because a page that renders nothing paints quickly (LAT-P202).
   */
  outcome_class: 'ok' | 'empty' | 'no_card' | 'error';
}

/**
 * My Stuff load attribution (L2-217 / C88) — bounded, non-PII. One packet per
 * stage: `data_ready` (the required team feed was assigned) and `first_render`
 * (a real team card actually rendered). Keeping them distinct is the point: a
 * fast model assignment must never be readable as a fast first paint.
 *
 * `first_render_ms` is only ever set on the `first_render` stage AND only when
 * `item_count > 0`; every other case reports -1, which is also the convention
 * for a stage that did not run or is not measurable from the browser. Carries
 * no uid, email, token, session id, item id, or market text.
 */
export interface MyStuffLoadParams {
  stage: 'data_ready' | 'first_render';
  auth_ready_ms: number;
  network_ms: number;
  backend_elapsed_ms: number;
  decode_ms: number;
  required_data_ready_ms: number;
  first_render_ms: number;
  cache_outcome: 'hit' | 'miss' | 'none';
  cache_age_seconds: number;
  item_count: number;
  /** Deploy tag (short commit sha, or "web") — never user data. */
  app_build: string;
  surface: 'my_stuff';
  outcome_class: string;
}

// ============================================================================
// Account Events (for future auth integration)
// ============================================================================

export interface SignUpParams {
  method: 'google' | 'apple' | 'email';
}

export interface LoginParams {
  method: string;
  is_returning_user?: boolean;
}

export interface LogoutParams {
  session_duration_seconds?: number;
}

export interface FuturesCardClickParams {
  market_id: number;
  category: string;
  position_index: number;
  source_section: string;
}

export interface FuturesDetailViewParams {
  market_id: number;
  category: string;
  source_count: number;
}

// ============================================================================
// Phase 2: Funnel & Retention Events
// ============================================================================

export interface OnboardingStartParams {
  entry_point: string;
}

export interface OnboardingSkipParams {
  last_step_completed: number;
  last_step_name: string;
}

export interface SearchResultClickParams extends FunnelDimensions {
  query: string;
  // #993 L2-42: family_headline/family_member for composed family rows
  // #999 L2-65: event_concept for tournament concept pages
  // #14073: instant_answer for a row of the strip above the cards (result_id is its market)
  result_type:
    | 'event'
    | 'futures'
    | 'team'
    | 'family_headline'
    | 'family_member'
    | 'event_concept'
    | 'instant_answer';
  result_id: number | string;
  /** 0-indexed rank of the result within its section (the funnel "rank" dim). */
  position: number;
}

/** #993 Instant Answers: fired when the typeahead dropdown shows probability
 *  answers inline (measures real exposure for the Alex-test interviews). */
export interface AnswerVisibleTypeaheadParams {
  query: string;
  answers_shown: number;
  /**
   * Which dropdown rendered the answer (#1620). The two search surfaces are
   * mutually exclusive by viewport, and until #1620 only the desktop one both
   * showed answers and reported them — so this metric silently described half
   * the user base. Optional to stay additive for any historical consumer.
   */
  surface?: "desktop" | "mobile";
}

export interface ReturnVisitParams {
  days_since_last: number;
  session_number: number;
}

// ============================================================================
// Phase 3: Content Interaction Events
// ============================================================================

export interface GridCellClickParams {
  sport: string;
  team: string;
  column: string;
  probability: number;
}

export interface PlayerPropClickParams {
  event_id: number;
  player_name: string;
  prop_type: string;
  threshold: number;
}

export interface MarketMapInteractParams {
  map_type: 'margin' | 'total';
  segment: 'full' | '1H' | '2H';
  action: 'ladder_click' | 'marker_hover';
}

export interface ShareParams {
  content_type: 'event' | 'futures' | 'grid' | 'collection';
  item_id: number | string;
  method: string;
  item_name?: string;
  source_section?: string;
  url?: string;
}

/**
 * The Discover Stats scorecard share (L2-220 Item 1 / #1453).
 *
 * This event used to be emitted by a direct `window.gtag('event', …)` call in
 * `app/discover/stats/page.tsx`, which bypassed the consent gate and the
 * sanitation boundary entirely — after a grant→revoke it would still fire,
 * because revoking does not delete the `window.gtag` global. It is registered
 * here so it travels the one authority like every other event.
 *
 * Deliberately identity-free: aggregate counts about the user's own scorecard,
 * no session id, no market text, no prediction rows.
 */
export interface ShareScorecardParams {
  /** Whole-percent accuracy, 0-100. */
  accuracy_percent: number;
  /** How many predictions the scorecard covers. */
  total_questions: number;
  /** Current streak at share time. */
  streak: number;
}

export interface SharedLinkOpenParams {
  content_type: 'event' | 'futures' | 'grid' | 'collection';
  item_id: number | string;
  source: string;
  medium?: string;
  campaign?: string;
}

export interface PredictionSubmitParams extends FunnelDimensions {
  market_id: number;
  guess: 'higher' | 'lower';
  threshold: number;
  actual_probability: number;
  correct: boolean;
  content_type: 'event' | 'futures';
  category: string;
  surface: 'discover' | 'challenge' | 'daily';
}

export interface FeedCardImpressionParams extends FunnelDimensions {
  content_type: 'event' | 'futures' | 'grid' | 'bundle';
  item_id: number | string;
  category: string;
  position: number;
  score: number;
  item_name?: string;
  headline?: string;
  personalized?: boolean;
  surface: 'discover';
  /** Market shape (Queue 310). See the note on FeedCardActionParams.market_type. */
  market_type?: MarketShape;
}

export interface FeedCardActionParams {
  action: 'detail_click' | 'dismiss' | 'like' | 'like_undo' | 'unlike' | 'share' | 'group_expand' | 'context_expand' | 'context_collapse' | 'challenge_start' | 'challenge_complete';
  content_type: 'event' | 'futures' | 'grid' | 'bundle';
  item_id: number | string;
  category: string;
  position?: number;
  score?: number;
  item_name?: string;
  headline?: string;
  personalized?: boolean;
  surface: 'discover' | 'discover_guess';
  /**
   * #4428 — set only by a BUNDLE's own action bar (`BundleActionBar`), never by
   * a member's card. That is the whole reason they are here: `FuturesCard` logs
   * `feed_card_action` for the members inside a bundle too, so without a marker
   * "did anyone use the group's Share?" is unanswerable.
   *
   * Both keys are already in `analytics/sanitize.ts`'s `ALLOWED_PARAM_KEYS`
   * (`theme_bundle_expand` sends them), so they reach GA4. A new key would have
   * been stripped at that boundary in silence — L2-217's failure mode.
   */
  story_key?: string;
  member_count?: number;
  /**
   * Market shape (Queue 310) — makes "do quantity ladders out-tap fields?"
   * answerable, which needs the shape on BOTH the tap and the impression.
   *
   * Deliberately NOT `FunnelDimensions.shape`, and this is not a style choice:
   * that union is `claim|quantity|duel|field|container` while the canonical
   * `MarketShape` is `claim|quantity|duel|field|container_member|unshaped`.
   * `container` is not a real shape and `unshaped` is missing, so assigning a
   * genuine shape into `shape` is a type error today. Typed against the one
   * canonical union in `lib/marketShape.ts` instead — the same vocabulary the
   * backend classifier and `FuturesMarket.market_type` already use.
   */
  market_type?: MarketShape;
}

export interface FeedRefreshParams {
  trigger: 'manual' | 'auto';
  new_items_count: number;
}

/**
 * L2-215 Item 1 (#1486) — an empty predictive envelope (a concept/bundle/tournament/
 * futures with neither a renderable probability nor an authoritative result) was
 * failed closed at the client eligibility boundary. Identity-free: carries only the
 * card type, the machine reason, a count, and the surface.
 */
export interface FeedCardSuppressedParams {
  card_type: string;
  suppression_reason: string;
  count: number;
  surface: 'discover' | 'sports';
}

/**
 * Discover theme-bundle card expanded. Carries the primary item's discover
 * analytics (all optional — a bundle may have only a fallback category) plus the
 * story grouping + position. Registered so the sanitation boundary keeps it.
 */
export interface ThemeBundleExpandParams {
  content_type?: 'event' | 'futures' | 'grid' | 'bundle';
  item_id?: number | string;
  category?: string;
  item_name?: string;
  score?: number;
  headline?: string;
  personalized?: boolean;
  story_key: string;
  member_count: number;
  position?: number;
  surface: 'discover';
}

// ============================================================================
// Search Events
// ============================================================================

export interface SearchSubmitParams extends FunnelDimensions {
  query: string;
  results_count: number;
  futures_count: number;
}

// ============================================================================
// Onboarding Events
// ============================================================================

export interface OnboardingStepParams {
  step: number;
  step_name: 'location' | 'follow' | 'alma_maters' | 'interests' | 'rivals';
  selections_count: number;
}

export interface OnboardingCompleteParams {
  total_teams: number;
  total_sports: number;
  total_rivals: number;
}

// ============================================================================
// Feed Filter Chip Events
// ============================================================================

export interface FeedFilterChipParams {
  chip_label: string;
  chip_tags: string[];
  action: 'select' | 'deselect';
}

// ============================================================================
// Progression Table Events
// ============================================================================

export interface ProgressionSortParams {
  stage_key: string;
  stage_label: string;
  direction: 'asc' | 'desc';
  sport: string;
  page_type: string;
}

export interface ProgressionStageClickParams {
  stage_key: string;
  stage_label: string;
  market_id: number;
  sport: string;
  page_type: string;
}

// ============================================================================
// Funnel dimensions + funnel events (Queue L2-133 Item 2 — measurement_spec §2)
// ============================================================================

/**
 * Shared custom dimensions attached to funnel events so every step is sliceable
 * by the same taxonomy the product thinks in (measurement_spec.md §1). All
 * optional — phase-1 populates what the emitting surface has on hand; `shape`
 * comes from the market-shape classifier and is only present where the feed item
 * carries it. Register these as event-scoped custom dimensions in GA4 admin.
 */
export interface FunnelDimensions {
  /** Market shape from the classifier (#194). */
  shape?: 'claim' | 'quantity' | 'duel' | 'field' | 'container';
  /** Lifecycle state of the underlying market/event. */
  archetype_state?: 'upcoming' | 'live' | 'settled';
  category?: string;
  concept_slug?: string;
  card_angle?: string;
  surface?: string;
}

/** GUESS funnel step 3: a correct guess extended the running streak. */
export interface StreakContinuedParams extends FunnelDimensions {
  /** Length of the streak AFTER this guess (>= 2 when a streak "continued"). */
  streak_length: number;
  market_id?: number | string;
  content_type?: 'event' | 'futures';
}

/** GUESS funnel step 4: a challenge run finished (daily = all questions; friend = pick locked). */
export interface ChallengeCompletedParams extends FunnelDimensions {
  challenge_type: 'daily' | 'friend';
  total_questions: number;
  correct: number;
  /** Running streak after completion (day-streak for daily; 0 when N/A). */
  streak: number;
  challenge_id?: string;
}

/** SEARCH funnel step 1: the search surface was opened. */
export interface SearchOpenedParams extends FunnelDimensions {
  /** Opened already carrying a query (deep link / typeahead) vs a blank zero-state. */
  has_query: boolean;
}

/**
 * SEARCH funnel step 4 (the "Lisa metric"): the user actually engaged with the
 * destination they clicked from search — measured as an engaged dwell/scroll on
 * the destination page, correlated back to the originating result via a
 * short-lived breadcrumb.
 */
export interface DestinationEngagedParams extends FunnelDimensions {
  query: string;
  result_type: string;
  result_id: number | string;
  /** 0-indexed rank of the clicked result in its section. */
  rank: number;
  dwell_ms: number;
}

/**
 * COCKPIT funnel (measurement_spec §2 — Alex-ops): a human verdict on an LLM
 * proposal in the eval queue (cockpit quick-eval or the label-pass page).
 * `applied` is false until #222 wires Accept to a real Discover-scoring term;
 * it ships now so the funnel measures verdict volume from day one and flips to
 * true the moment the promote build lands.
 */
export interface EvalVerdictParams extends FunnelDimensions {
  verdict: 'accept' | 'reject' | 'skip';
  decision_id: number | string;
  /** The proposal being judged, e.g. "promote" | "downrank". */
  proposal?: string;
  item_name?: string;
  /** Whether this verdict changed live ranking (false until #222). */
  applied: boolean;
  surface: 'cockpit' | 'label_pass';
}

/** Cockpit: toggled whether accepted eval proposals steer live ranking (#222). */
export interface EvalPromoteToggleParams {
  enabled: boolean;
  surface: 'cockpit';
}

/** Admin: a human verdict on a team-identity cluster recommendation. */
export interface TeamClusterVerdictParams {
  verdict: string;
  cluster_key: string;
  sport?: string;
  status?: string;
  followed_recommendation: boolean;
  surface: 'team_clusters';
}

/** Friend-challenge surface opened. */
export interface FriendChallengeViewParams {
  challenge_code: string;
  market_id: number;
  accepted: boolean;
}

/** Friend locked their pick on a shared challenge. */
export interface FriendChallengeAcceptParams {
  challenge_code: string;
  market_id: number;
  guess: 'higher' | 'lower';
}

/** A friend challenge was shared (native share sheet / clipboard). */
export interface FriendChallengeShareParams {
  challenge_code: string;
  method: string;
}

// ============================================================================
// Launch instrumentation (Queue 310) — four events, content-free by construction
// ============================================================================

/**
 * First packet of a browsing session — the first-session depth cut.
 *
 * ⚠️ NOT NAMED `session_start`. That name is RESERVED by GA4 (it is an
 * automatically-collected event), so a custom send under it is rejected — and it
 * is already load-bearing in our own code under its automatic meaning:
 * `routes/admin_analytics.py:316` counts `session_start` as a funnel "visit"
 * stage, and `scripts/setup_ga4.py:169` defines the **Power Users audience** on
 * it. A custom emission that GA4 *did* accept would double-count visits and
 * inflate that audience. `session_open` is ours; leave the reserved name alone.
 *
 * Identity-free: a boolean, a counter, and a coarse date.
 */
export interface SessionOpenParams {
  /** True only on a reader's very first session (no prior visit recorded). */
  is_first_session: boolean;
  /** 1-indexed count of sessions this browser has opened. */
  session_number: number;
  /** Date this browser was first seen, `YYYY-MM-DD`. Never a timestamp. */
  first_seen_date: string;
}

/**
 * The session-death event: how a Discover session ended.
 *
 * Content-free by construction — positions, counts, a duration and one enum. No
 * item id, market text, category or headline may be added here; the whole point
 * is that "how sessions die" is answerable without describing what the reader
 * was looking at.
 *
 * Emitted on `visibilitychange`→hidden / `beforeunload`, at most once per page
 * life, and always with `{ immediate: true }` — a deferred send would be dropped,
 * because `requestIdleCallback` never runs during unload.
 */
export interface FeedExitParams {
  /** 0-indexed position of the deepest card the reader actually saw. */
  last_position: number;
  /** How many distinct cards were seen this session. */
  visible_count: number;
  /** Deepest scroll reached, whole percent 0-100. */
  max_scroll_depth: number;
  /** Time on the feed in ms. */
  dwell_ms: number;
  /** How the session ended. */
  terminal_state: 'end_of_feed' | 'unavailable' | 'mid_scroll' | 'dismissed_last';
}

/**
 * A search that returned nothing — distinguishes "search failed the reader"
 * from "the reader wandered off".
 *
 * Emit with the RAW `query`: the sanitation boundary replaces it with
 * `query_hash`/`query_length`/`query_word_count` and hard-drops the raw text.
 * Hashing at the call site instead would produce a hash that does not join to
 * `search_submit` / `search_result_click`, which is the only reason the hash
 * exists.
 */
export interface SearchNoResultsParams extends FunnelDimensions {
  query: string;
  /** Always 0 — carried so the event is self-describing in GA4. */
  results_count: 0;
}

// ============================================================================
// Event Map (all events with their parameters)
// ============================================================================

export interface AnalyticsEventMap {
  // Navigation
  page_view: PageViewParams;
  navigation_click: NavigationClickParams;

  // Filters
  filter_category: FilterCategoryParams;
  filter_league: FilterLeagueParams;
  filter_view_mode: FilterViewModeParams;
  filter_more_sports: FilterMoreSportsParams;

  // Event Interactions
  event_card_click: EventCardClickParams;
  event_card_impression: EventCardImpressionParams;
  event_detail_view: EventDetailViewParams;
  bookmaker_hover: BookmakerHoverParams;

  // Sections
  section_toggle: SectionToggleParams;

  // Charts
  chart_time_range: ChartTimeRangeParams;
  chart_data_hover: ChartDataPointHoverParams;
  chart_view: ChartViewParams;

  // Engagement
  scroll_depth: ScrollDepthParams;
  time_on_page: TimeOnPageParams;
  session_engagement: SessionEngagementParams;

  // Errors
  api_error: ApiErrorParams;
  retry_click: RetryClickParams;
  stale_data_view: StaleDataViewParams;

  // Search
  search_submit: SearchSubmitParams;
  answer_visible_typeahead: AnswerVisibleTypeaheadParams;

  // Onboarding
  onboarding_step: OnboardingStepParams;
  onboarding_complete: OnboardingCompleteParams;

  // Feed filter chips
  feed_filter_chip: FeedFilterChipParams;

  // Progression table
  progression_sort: ProgressionSortParams;
  progression_stage_click: ProgressionStageClickParams;

  // Account
  sign_up: SignUpParams;
  login: LoginParams;
  logout: LogoutParams;

  // Futures
  futures_card_click: FuturesCardClickParams;
  // #999 B3 / L2-84 — event-concept (UFC card, …) feed card click.
  concept_card_click: FuturesCardClickParams;
  futures_detail_view: FuturesDetailViewParams;

  // Funnel & Retention (Phase 2)
  onboarding_start: OnboardingStartParams;
  onboarding_skip: OnboardingSkipParams;
  search_result_click: SearchResultClickParams;
  return_visit: ReturnVisitParams;

  // Content Interaction (Phase 3)
  grid_cell_click: GridCellClickParams;
  player_prop_click: PlayerPropClickParams;
  market_map_interact: MarketMapInteractParams;
  share: ShareParams;
  share_scorecard: ShareScorecardParams;
  shared_link_open: SharedLinkOpenParams;
  prediction_submit: PredictionSubmitParams;
  feed_card_impression: FeedCardImpressionParams;
  feed_card_action: FeedCardActionParams;
  feed_refresh: FeedRefreshParams;
  feed_card_suppressed: FeedCardSuppressedParams;
  theme_bundle_expand: ThemeBundleExpandParams;

  // Funnel events (Phase 1 — Queue L2-133 Item 2, measurement_spec §2)
  streak_continued: StreakContinuedParams;
  challenge_completed: ChallengeCompletedParams;
  search_opened: SearchOpenedParams;
  destination_engaged: DestinationEngagedParams;

  // Cockpit (Alex-ops) funnel (measurement_spec §2 — Queue L2-142 Item 4)
  eval_verdict: EvalVerdictParams;
  eval_promote_toggle: EvalPromoteToggleParams;

  // Admin taxonomy
  team_cluster_verdict: TeamClusterVerdictParams;

  // Friend challenge (GUESS funnel)
  friend_challenge_view: FriendChallengeViewParams;
  friend_challenge_accept: FriendChallengeAcceptParams;
  friend_challenge_share: FriendChallengeShareParams;

  // Performance / observability (L2-189)
  feed_telemetry: FeedTelemetryParams;
  web_vital: WebVitalParams;

  // My Stuff first-card attribution (L2-217 / C88)
  my_stuff_load: MyStuffLoadParams;

  // The felt number, every surface, web + native (latency/121)
  screen_timing: ScreenTimingParams;

  // Launch instrumentation (Queue 310)
  session_open: SessionOpenParams;
  feed_exit: FeedExitParams;
  search_no_results: SearchNoResultsParams;

  // Follow & Pin (#13261 row 5)
  follow_team: FollowTeamParams;
  pin_item: PinItemParams;

  // Daily game /guess funnel steps (#12619 Item 1)
  guess_game_start: GuessGameStartParams;
  guess_card_answer: GuessStepCardAnswerParams;
  guess_game_finish: GuessGameFinishParams;
  guess_board_open: GuessBoardOpenParams;
  guess_link_share: GuessLinkShareParams;
  // Daily game /guess rotating post-result check-in (#12619 Item 2, 471: A, #15585)
  guess_daily_prompt: GuessDailyPromptParams;
  guess_get_app_tap: GuessGetAppTapParams;
  guess_results_tap: GuessResultsTapParams;

  // Unlisted /guess/start, /guess/rodeo, /guess/showdown (#14919, #14984)
  guess_start_door_tap: GuessStartDoorTapParams;
  guess_sign_in_gate_shown: GuessSignInGateShownParams;
  guess_sign_in_gate_tap: GuessSignInGateTapParams;
  guess_rodeo_card_lock: GuessRodeoCardLockParams;
  guess_rodeo_run_end: GuessRodeoRunEndParams;
  guess_rodeo_start_over: GuessRodeoStartOverParams;
  guess_showdown_start: GuessShowdownStartParams;
  guess_showdown_finish: GuessShowdownFinishParams;
  // Shared event landing -> Daily game bridge (#14563)
  shared_landing_daily_tap: SharedLandingDailyTapParams;
}

export interface SharedLandingDailyTapParams {
  event_id?: number;
  from_page: 'shared_event';
  to_page: '/guess/start';
}

export interface GuessStartDoorTapParams {
  door: 'today' | 'rodeo' | 'showdown' | 'together';
  played_today: boolean;
}

export interface GuessSignInGateShownParams {
  game: 'daily' | 'rodeo' | 'showdown';
}

export interface GuessSignInGateTapParams {
  game: 'daily' | 'rodeo' | 'showdown';
  action: 'apple' | 'google' | 'daily';
}

export interface GuessRodeoCardLockParams {
  topic: string;
  miss: number;
  is_safe: boolean;
  run_length: number;
}

export interface GuessRodeoRunEndParams {
  run_length: number;
  cards_played: number;
  handicap: number;
}

export interface GuessRodeoStartOverParams {
  cards_played: number;
  run_length: number;
}

export interface GuessShowdownStartParams {
  player_count: number;
}

export interface GuessShowdownFinishParams {
  player_count: number;
  pure_luck_won: boolean;
}

export interface GuessDailyPromptParams {
  guess_day: string;
  prompt_topic: 'length' | 'difficulty' | 'notify_channel';
  prompt_answer: string;
  has_group: boolean;
  is_legacy_pack: boolean;
}

export interface GuessGetAppTapParams {
  guess_day: string;
  surface: 'checklist' | 'results_card';
  campaign: string;
  has_group: boolean;
  is_legacy_pack: boolean;
}

export interface GuessResultsTapParams {
  guess_day: string;
  tap_target:
    | 'show_all_cards'
    | 'show_fewer_cards'
    | 'open_market'
    | 'open_more_details'
    | 'jump_everyone_today'
    | 'open_discover'
    | 'send_name_save'
    | 'send_name_skip'
    | 'card_thumb_up'
    | 'card_thumb_down'
    | 'card_down_reason';
  card_index?: number;
  market_id?: number;
  has_group: boolean;
  is_legacy_pack: boolean;
}

export interface GuessGameStartParams {
  guess_day: string;
  player_count: number;
  has_group: boolean;
  is_legacy_pack: boolean;
}

export interface GuessStepCardAnswerParams {
  guess_day: string;
  card_index: number;
  step_index: number;
  card_kind: string;
  seconds_spent: number;
  player_count: number;
  is_legacy_pack: boolean;
}

export interface GuessGameFinishParams {
  guess_day: string;
  total_cards: number;
  total_seconds: number;
  score_points: number;
  player_count: number;
  has_group: boolean;
  is_legacy_pack: boolean;
}

export interface GuessBoardOpenParams {
  guess_day: string;
  board_surface: 'start' | 'results';
  board_trigger: 'toggle' | 'after_finish' | 'revisit';
  has_group: boolean;
  is_legacy_pack: boolean;
}

export interface GuessLinkShareParams {
  guess_day: string;
  share_method: 'native_share' | 'copy' | 'text_message';
  share_surface: 'step_end' | 'results' | 'home' | 'card_reveal' | 'one_question';
  has_group: boolean;
  is_legacy_pack: boolean;
}

export interface FollowTeamParams {
  action: 'follow' | 'unfollow';
  sport?: string;
  relation_type?: 'follow' | 'local' | 'alma_mater' | 'rival';
  surface?: 'onboarding' | 'preferences';
}

export interface PinItemParams {
  item_type: 'event' | 'future';
  action: 'pin' | 'unpin';
}

export type AnalyticsEventName = keyof AnalyticsEventMap;
