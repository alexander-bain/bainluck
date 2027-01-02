/**
 * API client for Bain Luck backend
 */

import type { EntityAvailability, EntityTier } from "@/lib/entityPageChrome";
import type { DiscoverPriceCards } from "@/lib/discover/priceRefresh";
import type { TournamentPayload } from "@/lib/tournament";
import type { ClosedPeriodRow } from "@/lib/marketMapUtils";
import type { HistoryRangeRequest } from "@/lib/historyRange";
import type { GameNuggetItem, KindCountEntry } from "@/lib/ranking/gameNuggetsSession";
import { withReaderZone } from "@/lib/readerClock";
import type {
  SettledBatchResult,
  SourceMark,
  EventsResponse,
  EventDetailResponse,
  EventHistoryResponse,
  EventPublicationsResponse,
  SportsResponse,
  LiveOddsResponse,
  FuturesMarketsResponse,
  FuturesMarketDetailResponse,
  FuturesRepresentation,
  FuturesHistoryResponse,
  FuturesMoversResponse,
  SearchResponse,
  SearchSuggestionsResponse,
  EIRankingsResponse,
  RelatedFuturesResponse,
  RelatedEventsResponse,
  FeedResponse,
  SportsDayResponse,
  TeamSearchResult,
  UserPreferencesResponse,
  OnboardingSubmission,
  FuturesBrowseResponse,
  FuturesCategoriesResponse,
  TeamFuturesResponse,
  SharedTeamFuturesResponse,
  GolfResponse,
  GolfTournamentDetailResponse,
  ProgressionResponse,
  ProbabilityTimelineResponse,
  PlayoffGridResponse,
  MarchMadnessResponse,
  FuturesGroupResponse,
  FuturesGroupsListResponse,
  GroupedFeedResponse,
  ChampionshipGridResponse,
  GolfScheduleResponse,
  TeamProgressionResponse,
  EventTournamentResponse,
  SportHierarchyListResponse,
  SportHierarchy,
  EventConceptResponse,
  Event,
  EventStatus,
  FeedEventData,
  GolfLeaderboardResponse,
  TeamData,
  RelatedGameListing,
} from "./types";
import { getDiscoverSessionId, noteDiscoverSlate } from "./discoverInteractions";
import { VERIFIED_TITLE, sanitizeVerifiedTitleDetail } from "./verifiedTitleDetail";
import { stampHistoryRequest } from "./futuresDetailStream";
import {
  formatProbabilityPercent,
  type ProbabilityFormatOptions,
} from "./probabilityDisplay";
import { reportFeedTelemetry } from "./feedTelemetry";
import { resolveSharedAnonSuppression } from "./discover/sharedAnonFeed";
import { normalizeFeedNumbers } from "./discover/feedNumbers";
import {
  FEED_BOOT_CLAIM_TIMEOUT_MS,
  bootDurationMs,
  claimBootFeed,
} from "./discover/feedBoot";
import {
  HUB_BOOT_CLAIM_TIMEOUT_MS,
  claimHubBoot,
  hubBootPath,
} from "./tournament/hubBoot";
import {
  EVENT_BOOT_CLAIM_TIMEOUT_MS,
  EVENT_BOOT_HISTORY_HOURS,
  claimEventBoot,
} from "./event/detailBoot";

/** The API origin. Exported so `feedBoot.ts` builds its boot URL against the
 *  same value this module fetches from, rather than a second copy of the
 *  env-var-plus-fallback expression (LAT-P184). */
export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const AUTH_TOKEN_TIMEOUT_MS = 2500;

/**
 * Upper bound on the jitter added to a `Retry-After` wait (CAL-P1023, #3297).
 *
 * Every client behind one NAT shares one rate-limit bucket and is therefore
 * told to come back at the SAME second — the window boundary. Retrying exactly
 * then is a synchronised herd that re-saturates the next window, i.e. the fix
 * causing the bug. Spreading the return over a second is enough to break the
 * lockstep and is invisible next to a wait measured in whole seconds.
 */
const RETRY_AFTER_JITTER_MS = 1000;

/**
 * How long a 429 says to wait, in ms, or `null` when it did not say.
 *
 * Two places carry it and both are read, header first: `Retry-After` is the
 * HTTP-standard answer and the one a proxy or CDN in front of us would set,
 * while `retry_after` is what our own limiter puts at the ROOT of the JSON body
 * — a sibling of `detail`, not a field inside it (`app/utils/rate_limit.py`,
 * both the Redis and the in-memory path). Preferring the header means an
 * intermediary that throttles us before the request reaches our app is still
 * honoured.
 *
 * IN A BROWSER THE BODY IS USUALLY THE ONLY ONE OF THE TWO WE CAN READ, and
 * that is measured, not assumed: `api.bainluck.com` is a different origin, so
 * `res.headers.get()` sees only the CORS-exposed set, and `main.py`'s
 * `expose_headers` lists nine `X-…` headers and not `Retry-After`. A production
 * run of this exact path logged one `429` and no retry until the body was read
 * correctly. The header branch therefore stays for same-origin and for
 * intermediaries, but the body branch is the one that fires for real readers.
 *
 * Deliberately strict: only a finite, positive, whole-second count is a wait.
 * `Retry-After` also permits an HTTP-date form, which we do NOT parse — a date
 * needs a trusted clock and a wrong one produces either an instant retry or a
 * wait of days. Unparseable means "the server did not say", which routes to the
 * caller's existing backoff rather than to a guess.
 */
export function parseRetryAfterMs(
  header: string | null | undefined,
  body: unknown,
): number | null {
  const fromHeader = Number((header ?? "").trim());
  if (Number.isFinite(fromHeader) && fromHeader > 0) {
    return Math.round(fromHeader * 1000);
  }
  const fromBody = (body as { retry_after?: unknown })?.retry_after;
  if (typeof fromBody === "number" && Number.isFinite(fromBody) && fromBody > 0) {
    return Math.round(fromBody * 1000);
  }
  return null;
}

/**
 * Auth token getter — set by AuthProvider when user signs in.
 * This avoids a circular dependency between api.ts and useAuth.ts.
 */
let _getAuthToken: (() => Promise<string | null>) | null = null;

export function setAuthTokenGetter(getter: (() => Promise<string | null>) | null) {
  _getAuthToken = getter;
}

async function getAuthTokenWithTimeout(): Promise<string | null> {
  if (!_getAuthToken) return null;

  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      _getAuthToken(),
      new Promise<null>((resolve) => {
        timeout = setTimeout(() => resolve(null), AUTH_TOKEN_TIMEOUT_MS);
      }),
    ]);
  } catch (error) {
    console.warn("[API] Auth token unavailable; continuing without auth", error);
    return null;
  } finally {
    if (timeout) clearTimeout(timeout);
  }
}

/**
 * An HTTP error from `apiFetch`, carrying the status and the raw `detail` body
 * so a page can distinguish a typed degradation (a structured `detail` object)
 * from a generic failure and render accordingly.
 */
export interface ApiError extends Error {
  status?: number;
  detail?: unknown;
  /**
   * The limiter's advertised wait, in ms, when a 429 reached the caller rather
   * than being absorbed by the retry below. #5072's poll recovery reads it to
   * decide when to come back; without it that decision is a guess in the one
   * case where the server actually told us.
   */
  retryAfterMs?: number;
}

/**
 * Base fetch wrapper with error handling and optional auth
 */
async function apiFetch<T>(
  endpoint: string,
  options?: RequestInit & {
    timeoutMs?: number;
    /** Stream owners pace their reads and pass 0 to avoid hidden retry bursts. */
    maxRetries?: number;
    /**
     * Optional observability hook (L2-189). When provided, it is invoked with
     * the raw `Response` (before the body is parsed) and a small meta object,
     * so callers such as fetchFeed can read exposed headers without weakening
     * the generic `Promise<T>` contract. It must never throw; callers wrap
     * their own body in try/catch and this call site does too.
     */
    onResponse?: (res: Response, meta: { authenticated: boolean }) => void;
  }
): Promise<T> {
  const headers: Record<string, string> = {
    ...(options?.headers as Record<string, string> || {}),
  };

  // Attach auth token if available
  const token = await getAuthTokenWithTimeout();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const timeoutMs = options?.timeoutMs ?? 20000;
  const maxRetries = Math.max(0, Math.min(2, Math.floor(options?.maxRetries ?? 2)));

  // An externally-supplied signal (e.g. SearchBar's typeahead AbortController)
  // must cancel the in-flight fetch AND stop the retry loop. It is separate
  // from the per-attempt timeout controller below, so wire the two together.
  const externalSignal = options?.signal ?? undefined;
  if (externalSignal?.aborted) {
    throw new DOMException("Aborted", "AbortError");
  }

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    const onExternalAbort = () => controller.abort();
    externalSignal?.addEventListener("abort", onExternalAbort);

    try {
      const res = await fetch(`${API_URL}${endpoint}`, {
        ...options,
        headers,
        signal: controller.signal,
      });

      clearTimeout(timeout);
      externalSignal?.removeEventListener("abort", onExternalAbort);

      if (!res.ok) {
        const error = await res.json().catch(() => ({ detail: "Unknown error" }));
        // `detail` is a string on most routes but a structured object on the
        // typed-degradation routes (e.g. /api/calibration's unavailable
        // response). Stringifying an object here yields "[object Object]", so
        // read its message and hand the whole thing to the caller instead —
        // that's what lets a page render an honest state rather than a generic
        // "Failed to load".
        const detail: unknown = error?.detail;
        const message =
          typeof detail === "string" && detail
            ? detail
            : typeof (detail as { message?: unknown })?.message === "string"
              ? (detail as { message: string }).message
              : `API error: ${res.status}`;
        const apiError = new Error(message) as ApiError;
        apiError.status = res.status;
        apiError.detail = detail;

        // 429 is the one !res.ok status the server tells us how to recover from
        // (CAL-P1023, #3297). Before this, it threw here on the first attempt
        // and the advertised `Retry-After` was discarded unread — so a reader
        // whose network was two seconds over the 60/min anonymous bucket got a
        // hard "Failed to load", not the page. That is not a rare state: carrier
        // CGNAT, office Wi-Fi and university NAT put many readers behind one
        // IPv4 and therefore one bucket.
        //
        // SWR's own retry is off globally on purpose (`SWRProvider`, #L2-137:
        // single source of retry), which is exactly why the 429 has to be
        // handled HERE and not by re-enabling that.
        //
        // The wait is bounded by `timeoutMs` — the caller's OWN per-attempt
        // budget, so this is derived from what the caller already agreed to
        // spend, not a second pinned constant (ruling 075). The limiter's window
        // is fixed at 60s, so `retry_after` runs 1..60 and a large value means
        // the window has barely started: waiting `timeoutMs` and retrying then
        // would burn the reader's seconds AND still be inside the same saturated
        // window. So an over-budget wait is not clamped, it is REFUSED — throw
        // now and let the page say we were throttled, which is true and fast.
        // `error`, not `detail`: the limiter puts `retry_after` at the root
        // of the body, beside `detail`, and `detail` itself is the message
        // string. Passing `detail` here type-checks, passes a parser unit
        // test written to the same mistake, and silently never retries —
        // which is exactly what a production run of this path showed.
        //
        // Parsed BEFORE the retry decision and attached to the error, not
        // inside it (#5072): the branch below declines the wait when it is
        // over budget and throws, and the thing that then has to decide when
        // to come back — the poll recovery in `lib/pollRecovery.ts` — was
        // being handed an error with the answer stripped out of it.
        const retryAfterMs =
          res.status === 429
            ? parseRetryAfterMs(res.headers.get("retry-after"), error)
            : null;
        if (retryAfterMs !== null) {
          apiError.retryAfterMs = retryAfterMs;
        }

        if (res.status === 429 && attempt < maxRetries) {
          if (retryAfterMs !== null && retryAfterMs <= timeoutMs) {
            await new Promise((r) =>
              setTimeout(r, retryAfterMs + Math.random() * RETRY_AFTER_JITTER_MS),
            );
            // The reader may have navigated away during the wait; a retry then
            // is a request nobody is waiting for.
            if (externalSignal?.aborted) {
              throw new DOMException("Aborted", "AbortError");
            }
            continue;
          }
        }

        throw apiError;
      }

      // Observability hook (L2-189). Runs before body parse so callers can read
      // response headers. Best-effort only — never let it affect the response.
      if (options?.onResponse) {
        try {
          options.onResponse(res, { authenticated: !!token });
        } catch {
          /* telemetry must never change rendering or retries */
        }
      }

      return res.json();
    } catch (err: unknown) {
      clearTimeout(timeout);
      externalSignal?.removeEventListener("abort", onExternalAbort);
      // Caller aborted (not a timeout) — surface immediately, never retry.
      if (externalSignal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
      }
      const isTimeout = err instanceof DOMException && err.name === "AbortError";
      const isNetworkError = err instanceof TypeError && (err.message.includes("fetch") || err.message.includes("network"));
      if ((isTimeout || isNetworkError) && attempt < maxRetries) {
        await new Promise(r => setTimeout(r, 1000 * 2 ** attempt));
        continue;
      }
      if (isTimeout) {
        throw new Error("The request timed out. Wait a moment and try again.");
      }
      throw err;
    }
  }
  throw new Error("We could not reach the server. Check your connection and try again.");
}

/**
 * Authenticated fetch wrapper for POST/PUT/DELETE with JSON body.
 * Optionally accepts a direct token to bypass _getAuthToken (useful when
 * the caller has already obtained a fresh token, e.g. after re-auth).
 */
async function apiMutate<T>(
  endpoint: string,
  method: string,
  body?: unknown,
  directToken?: string | null,
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  // Use direct token if provided, otherwise fall back to the global getter
  if (directToken) {
    headers["Authorization"] = `Bearer ${directToken}`;
  } else if (_getAuthToken) {
    const token = await _getAuthToken();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }
  }

  const res = await fetch(`${API_URL}${endpoint}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    const error = await res.json().catch(() => ({ detail: "Unknown error" }));
    throw new Error(error.detail || `API error: ${res.status}`);
  }

  return res.json();
}

/**
 * Fetch list of events with optional filters
 */
export async function fetchEvents(params?: {
  sport?: string;
  status?: string;
  days?: number;
  past_days?: number;
  limit?: number;
  offset?: number;
  league_page?: boolean;
}): Promise<EventsResponse> {
  const searchParams = new URLSearchParams();

  if (params?.sport) searchParams.set("sport", params.sport);
  if (params?.status) searchParams.set("status", params.status);
  if (params?.days) searchParams.set("days", params.days.toString());
  if (params?.past_days !== undefined) searchParams.set("past_days", params.past_days.toString());
  if (params?.limit !== undefined) searchParams.set("limit", params.limit.toString());
  if (params?.offset) searchParams.set("offset", params.offset.toString());
  if (params?.league_page) searchParams.set("league_page", "true");

  const query = searchParams.toString();
  return apiFetch<EventsResponse>(`/api/events${query ? `?${query}` : ""}`);
}

/**
 * Claim the Event page's parse-time boot for one endpoint (LAT-P219, #2846).
 *
 * Shared by the four fetchers `app/events/[id]/page.tsx` calls before its hero can print an answer.
 * One helper rather than four copies of the race: the only thing that differs between the four call
 * sites is the endpoint string and the response type.
 *
 * Returns `null` for every "no usable boot" case — nothing parked, a different URL, a non-2xx, a
 * rejected fetch, or a boot that never settled — and the caller falls through to `apiFetch`, which
 * keeps its timeout, its retries and its typed errors.
 *
 * RACED, NOT AWAITED. A parked fetch is a bare `fetch()` in a script tag with no timeout and no
 * retries; during a #2724 database spell, awaiting it would strand the reader on a skeleton for as
 * long as the server held the connection, where the normal path would have given up and retried.
 * `hubBoot.ts` documented that hazard first and this is the same deadline for the same reason.
 */
async function claimEventBooted<T>(endpoint: string): Promise<T | null> {
  const booted = claimEventBoot(`${API_URL}${endpoint}`);
  if (!booted?.response) return null;

  const TIMED_OUT = Symbol("event-boot-timeout");
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const res = await Promise.race([
      booted.response,
      new Promise<typeof TIMED_OUT>((resolve) => {
        timer = setTimeout(() => resolve(TIMED_OUT), EVENT_BOOT_CLAIM_TIMEOUT_MS);
      }),
    ]);
    if (res !== TIMED_OUT && res.ok) {
      return (await res.json()) as T;
    }
  } catch {
    /* boot fetch failed — the caller's normal request below is the fallback */
  } finally {
    // `finally`, not a line after the race: a REJECTED boot skips straight to the catch, and a timer
    // left armed there keeps a 20 s handle alive for a request nobody is waiting on.
    if (timer) clearTimeout(timer);
  }
  return null;
}

/**
 * Fetch a single event by ID
 *
 * LAT-P219: on a cold `/events/{id}` load the document may already have this exact request in
 * flight, issued at HTML parse time. `fetchEventsByIds` calls this in a loop and is unaffected — the
 * claim is keyed on the exact URL, so at most the one booted id can match, and only once.
 */
export async function fetchEvent(
  id: number, fresh = false,
  // #10090: a caller that paces its own fresh reads (the event page's owed
  // reconcile pair) passes 0 so a failure is one request, not three.
  freshOptions?: { maxRetries?: number },
): Promise<EventDetailResponse> {
  if (fresh) return apiFetch<EventDetailResponse>(`/api/events/${id}?fresh=true`, { cache: "no-store", ...freshOptions });
  const endpoint = `/api/events/${id}`;
  const booted = await claimEventBooted<EventDetailResponse>(endpoint);
  if (booted) return booted;
  return apiFetch<EventDetailResponse>(endpoint);
}

export type { SettledBatchResult } from "@/lib/types";

async function fetchSettledBatch<T>(
  ids: number[],
  fetcher: (id: number) => Promise<T>,
): Promise<SettledBatchResult<T>> {
  if (ids.length === 0) return { items: [], failedIds: [] };

  const results = await Promise.allSettled(ids.map(fetcher));
  const items: T[] = [];
  const failedIds: number[] = [];

  results.forEach((result, idx) => {
    if (result.status === "fulfilled") {
      items.push(result.value);
      return;
    }
    const status = (result.reason as { status?: number } | undefined)?.status;
    // 404/410 are confirmed removals/retirements, not retryable read failures.
    if (status !== 404 && status !== 410) {
      failedIds.push(ids[idx]);
    }
  });

  return { items, failedIds };
}

/**
 * Fetch multiple events by IDs, preserving per-ID failures alongside loaded items.
 */
export async function fetchEventsByIdsSettled(
  ids: number[],
): Promise<SettledBatchResult<EventDetailResponse>> {
  return fetchSettledBatch(ids, (id) => fetchEvent(id));
}

/**
 * Fetch multiple events by IDs
 * Returns events in the same order as the input IDs, filtering out any that fail to load
 */
export async function fetchEventsByIds(ids: number[]): Promise<EventDetailResponse[]> {
  return (await fetchEventsByIdsSettled(ids)).items;
}

/**
 * Fetch odds history for an event
 */
export async function fetchEventHistory(
  id: number,
  hours = 24,
  /**
   * #6948: `"since_start"` omits points captured before kick-off. Optional, and OMITTED means
   * today's payload byte for byte — an unrecognised or absent value serves the whole journey, so a
   * parameter whose job is to drop data fails open. Callers that need the pre-kickoff half (the
   * chart's "All" range) pass nothing.
   */
  range?: "since_start",
  fresh = false,
  /** #10090: as `fetchEvent` — only a fresh read takes it. */
  freshOptions?: { maxRetries?: number },
): Promise<EventHistoryResponse> {
  const endpoint = `/api/events/${id}/history?hours=${hours}${range ? `&range=${range}` : ""}`;
  if (fresh) return apiFetch<EventHistoryResponse>(`${endpoint}&fresh=true`, { cache: "no-store", ...freshOptions });
  // LAT-P219: only the event page's own window (`EVENT_BOOT_HISTORY_HOURS`) is ever parked, so a
  // caller asking for a different `hours` simply finds no matching entry and falls through.
  const booted = await claimEventBooted<EventHistoryResponse>(endpoint);
  if (booted) return booted;
  return apiFetch<EventHistoryResponse>(endpoint);
}

/**
 * #4974 slice 1 — a finished event's recorded blend checkpoints. The page asks
 * only once the event is finished; any failure leaves today's chart.
 */
export async function fetchEventPublications(id: number): Promise<EventPublicationsResponse> {
  return apiFetch<EventPublicationsResponse>(`/api/events/${id}/publications`);
}

/**
 * Fetch list of supported sports
 */
export async function fetchSports(): Promise<SportsResponse> {
  return apiFetch<SportsResponse>("/api/sports");
}

/**
 * Fetch live odds directly from API (bypasses database)
 */
export async function fetchLiveOdds(sportKey: string): Promise<LiveOddsResponse> {
  return apiFetch<LiveOddsResponse>(`/api/events/live-odds/${sportKey}`);
}

/**
 * Search events by team name or other criteria
 */
export async function searchEvents(params: {
  q: string;
  sport?: string;
  tags?: string[];
  page?: number;
  per_page?: number;
}, options?: { signal?: AbortSignal; cache?: RequestCache }): Promise<SearchResponse> {
  const searchParams = new URLSearchParams();
  searchParams.set("q", params.q);
  if (params.sport) searchParams.set("sport", params.sport);
  if (params.tags && params.tags.length > 0) searchParams.set("tags", JSON.stringify(params.tags));
  if (params.page) searchParams.set("page", params.page.toString());
  if (params.per_page) searchParams.set("per_page", params.per_page.toString());

  // #239 Item 4: send the Discover session id so the backend search-query log can
  // attribute anonymous searches (mirrors fetchFeed). Signed-in users are already
  // attributed via the Bearer token apiFetch attaches.
  const sessionId = getDiscoverSessionId();
  const headers = sessionId ? { "x-session-id": sessionId } : undefined;
  // #10727: the caller's signal cancels a superseded results request — apiFetch
  // aborts the in-flight attempt and skips its retries.
  return apiFetch<SearchResponse>(`/api/events/search?${searchParams.toString()}`, {
    headers,
    signal: options?.signal,
    ...(options?.cache ? { cache: options.cache } : {}),
  });
}

/**
 * Fetch smart search suggestions for the zero-state search page
 */
export async function fetchSearchSuggestions(): Promise<SearchSuggestionsResponse> {
  return apiFetch<SearchSuggestionsResponse>("/api/events/search-suggestions");
}

/**
 * Typeahead search — lightweight suggestions for the search bar
 */
export interface TypeaheadSuggestion {
  type: "team" | "event" | "futures" | "event_concept" | "hub";
  text: string;
  // Team fields
  abbreviation?: string;
  logo?: string;
  team_id?: number;
  team_slug?: string;
  query_names_team?: boolean;
  sport_key?: string;
  // Event fields
  event_id?: number;
  status?: string;
  sport?: string;
  commence_time?: string;
  // #9226: a finished event row's result, present only when the served status
  // is completed/closed and both sides were reported (live rows never carry it).
  home_score?: number;
  away_score?: number;
  // #9550: the venue's grade of a match we hold as `suspended` — the pair the
  // event detail route serves, so the dropdown says what the page says.
  venue_settled?: boolean | null;
  venue_settled_result?: string | null;
  // #5811 @see Event.venue_closed_no_winner
  venue_closed_no_winner?: boolean;
  // #13000 (250: A) @see Event.score_source_unavailable
  score_source_unavailable?: boolean;
  // #9208: ESPN's word for a called-off match ("Canceled" / "Postponed"),
  // served only on a `suspended` row. Read through authorityStoppageLabel —
  // never printed raw.
  stoppage?: string | null;
  // Event concept fields (#999 L2-65: tournament pages)
  event_key?: string;
  // Hub fields (L2-88: competition-hub landing shortcut)
  competition?: string;
  href?: string;
  emoji?: string;
  // Futures fields
  market_id?: number;
  market_tier?: number;
  market_type_label?: string;
  // #993 Slice A: the answer, carried into the dropdown (top 3, #23-normalized)
  top_outcomes?: TypeaheadOutcome[];
  // #10298: present only when this futures row is Polymarket's listing for a game
  // whose own row is in the same dropdown; the row then prints no percentages.
  related_game_listing?: RelatedGameListing | null;
  // T2-1 (#5058): the season answers a team row carries, already in reading
  // order and already elected server-side. Absent — not empty — when the team
  // has none.
  season_answers?: TeamSeasonAnswer[];
}

/**
 * One season fact on a team row (T2-1 / #5058). `label` is authored by the
 * backend and rendered verbatim: the threshold it names ("10+ regular-season
 * wins") is chosen from the venue's own ladder, so re-deriving the wording here
 * would be a second opinion about which question is being answered.
 */
export interface TeamSeasonAnswer {
  key: "season_wins" | "make_playoffs";
  label: string;
  probability: number;
  threshold?: number;
  season?: string | null;
  market_id?: number | null;
  outcome_id?: number | null;
  observed_at?: string | null;
  sources?: { source?: string | null; probability?: number | null; market_name?: string | null }[];
}

/** Lean outcome shape carried by typeahead futures suggestions (#993). */
export interface TypeaheadOutcome {
  name: string;
  probability: number | null;
  movement: number | null;
  // #14707: the whole percent the server decided for this row, when it did.
  rendered_percent?: number | null;
}

export interface TypeaheadResponse {
  suggestions: TypeaheadSuggestion[];
  collections?: SearchResponse["collections"];
  query: string;
  did_you_mean?: string;
}

export interface SearchCompletion {
  text: string;
  type: "team" | "futures" | "event";
  sport_key?: string | null;
  team_slug?: string | null;
  event_id?: number | null;
  market_id?: number | null;
}

export interface SearchCompletionsResponse {
  query: string;
  completions: SearchCompletion[];
}

export async function fetchTypeahead(
  q: string,
  signal?: AbortSignal
): Promise<TypeaheadResponse> {
  return apiFetch<TypeaheadResponse>(
    `/api/events/typeahead?q=${encodeURIComponent(q)}`,
    { signal }
  );
}

export async function fetchSearchCompletions(
  q: string,
  signal?: AbortSignal
): Promise<SearchCompletionsResponse> {
  return apiFetch<SearchCompletionsResponse>(
    `/api/events/search/completions?q=${encodeURIComponent(q)}`,
    { signal }
  );
}

// Team page
export interface TeamPageTeam {
  id: number;
  slug: string;
  name: string;
  abbreviation: string | null;
  sport_key: string | null;
  sport_name: string | null;
  location: string | null;
  primary_color: string | null;
  secondary_color: string | null;
  logo_small: string | null;
  logo_large: string | null;
  record: string | null;
  standings: Record<string, unknown> | null;
  season_stats: Record<string, unknown> | null;
  roster: Array<{ name: string; headshot?: string; espn_id?: string }> | null;
}

export interface TeamFutureItem {
  outcome_id: number;
  outcome_name: string;
  market_id: number;
  market_name: string;
  market_tier: number | null;
  category: string | null;
  source: string;
  probability: number | null;
  probability_change_24h: number | null;
  rank: number | null;
  total_outcomes: number | null;
  resolution_date: string | null;
  /** L2-174 Item 3d — settled-WON grade (see types.ts TeamFutureItem). */
  is_winner?: boolean | null;
  /** #10078 — the tier the team page shows this row at (see types.ts TeamFutureItem). */
  display_tier?: number | null;
  /** #11493 — the grid's verdict on this row's column (see ChampionshipPathEntry.state). */
  state?: TeamDecidedState | null;
}

/**
 * #11493 — a team's decided verdict on one season question, republished by
 * `/api/teams/{id}` from the championship grid (`routes/teams.py::_stamp_grid_states`).
 * Absent when the question is undecided or unknown; `probability` is unchanged.
 */
export type TeamDecidedState = "eliminated" | "won";

export interface ChampionshipPathComponent {
  market_id: number;
  outcome_id: number | null;
  source: string | null;
  probability: number;
  observed_at?: string | null;
}

export interface ChampionshipPathEntry {
  tier: number;
  label: string;
  market_name: string;
  market_id: number;
  market_ids?: number[];
  components?: ChampionshipPathComponent[];
  probability: number | null;
  rank: number | null;
  movement: number | null;
  // Season this number describes, e.g. "2026-27" / "2026" (Queue #242 Item 1,
  // backend teams.py::_get_championship_path). Absent/null when the market carries
  // no season and the league has no current-season string.
  season?: string | null;
  // #11493: "eliminated" when the championship grid has this club out of this
  // step's question, "won" when it has clinched it. The probability keeps the
  // venue's last price (an eliminated leg trades at 0.001 until graded), so a
  // reader must be shown the verdict, not the number.
  state?: TeamDecidedState | null;
}

/**
 * Season context descriptor attached to the team-page payload (Queue #242 Item 1,
 * backend `season_windows.season_descriptor`). Declares WHICH season every
 * team-page number describes. `season` is null for continuous/unknown leagues
 * (only NBA/MLB/NFL/NHL carry a season string), in which case chips stay hidden.
 */
export interface SeasonDescriptor {
  league: string | null;
  season: string | null; // e.g. "2026-27"
  phase: string; // e.g. "playoffs" | "regular_season" | "in_season"
  label: string; // e.g. "2026-27 · Playoffs"
}

/**
 * Compact per-game shape returned by the team page endpoint
 * (`backend/app/routes/teams.py::_format_event_brief`). This is intentionally
 * NOT the full `Event` type — the team payload carries only the fields below.
 * `win_probability` is the CURRENT aggregate for the team-in-question's side
 * (home if `is_home`, else away); it is not a pre-game/closing line.
 *
 * L2-158: `pregame_win_probability` / `completed_at` are declared here but NOT
 * yet emitted by the backend (filed gap — see teams.py `_format_event_brief`).
 * The recent-result "we had them at X%" + upset treatment reads them when they
 * land; until then recent cards stay result-first (a settled game's current
 * win_probability is the frozen outcome, not a pre-game expectation).
 */
export interface TeamGameBrief {
  id: number;
  home_team: string;
  away_team: string;
  home_score: number | null;
  away_score: number | null;
  score_source_unavailable?: boolean;
  // live/056 — was a fifth inline copy of the status union, and it was the copy
  // that had never heard of `suspended`. `EventStatus`' own docstring exists
  // because three payloads carried three copies; this one was outside that
  // sweep, so the team page could not even TYPE the state its rail now
  // carries. One definition, spent here.
  status: EventStatus;
  commence_time: string | null;
  // #8841: a placeholder start the venue has not announced — date, no clock.
  start_is_tbd?: boolean | null;
  sport_key: string | null;
  is_home: boolean;
  opponent: string;
  win_probability: number | null; // 0-1, team-relative, current aggregate
  pregame_win_probability?: number | null; // 0-1, team-relative, pre-game/closing (backend gap)
  completed_at?: string | null;
  // #9208 — ESPN's stoppage word ("Canceled", "Postponed") on a suspended row only;
  // read it through `authorityStoppageLabel`, never print it raw.
  stoppage?: string | null;
  // #2866 — the ONLY thing a G1/G2 chip may be drawn from. Both are the
  // provider's own words: MLB Stats API's `doubleHeader` and `gameNumber`,
  // already parsed into `TruthGame` by `backend/app/tasks/schedule_sentinel.py`
  // but never carried onto `Event` or emitted by `_format_event_brief`. So they
  // are absent from every payload today, and `assignGameNumbers` returns {}.
  // They are declared here rather than after the fact because the alternative
  // — inferring a doubleheader from a same-day opponent pair — is what dressed
  // a duplicate row as a deliberate feature. Optional, and they stay optional:
  // a missing authority is "we do not know", never "no".
  doubleheader?: boolean | null;
  game_number?: number | null;
}

export interface TeamPageResponse {
  team: TeamPageTeam;
  // Season context for the whole page (Queue #242 Item 1). Null for leagues
  // without a modeled season string; consumers hide season chips when absent.
  season?: SeasonDescriptor | null;
  upcoming_events: TeamGameBrief[];
  recent_events: TeamGameBrief[];
  futures: TeamFutureItem[];
  championship_path: ChampionshipPathEntry[];
  championship_path_market_ids?: number[];
  // #13604: sent only when the futures read did not finish. Absent means the
  // `futures` list is the whole answer.
  futures_unavailable?: boolean;
  futures_partial?: boolean;
  futures_omitted_count?: number;
}

export interface TeamChampionshipPathResponse {
  team_id: number;
  championship_path: ChampionshipPathEntry[];
  stream_market_ids: number[];
  built_at: number;
}

export async function fetchTeamPage(identifier: string): Promise<TeamPageResponse> {
  return apiFetch<TeamPageResponse>(`/api/teams/${encodeURIComponent(identifier)}`);
}

export async function fetchTeamChampionshipPath(
  identifier: number | string,
  signal?: AbortSignal,
): Promise<TeamChampionshipPathResponse> {
  const res = await fetch(
    `${API_URL}/api/teams/${encodeURIComponent(String(identifier))}/championship-path`,
    { cache: "no-store", signal },
  );
  if (!res.ok) {
    throw new Error(`Team championship path fetch failed (${res.status})`);
  }
  return res.json() as Promise<TeamChampionshipPathResponse>;
}

// Prop families (#242 backend / L2-167 card): a team's futures/prop markets grouped
// into cohort-compare "families" (Next Team races, award races, threshold ladders).
// Each family carries one row per distinct entity, pre-sorted (settled rows sink
// below live rows; live by probability desc). Only families with >=2 entities are
// returned by the backend.
export interface PropFamilyRow {
  entity: string;
  market_id: number | null;
  outcome_id: number | null;
  probability: number | null; // 0-1
  source: string;
  sources: string[];
  cross_source: Record<string, number | null>;
  group_id: string | null;
  status: string;
  settled: boolean;
  result: "won" | "lost" | null;
  top_outcome: string | null;
  merged_market_ids?: number[];
}

export interface PropFamily {
  family_key: string;
  label: string;
  entity_count: number;
  sources: string[];
  rows: PropFamilyRow[];
}

export interface TeamPropFamiliesResponse {
  team: { id: number; name: string; slug: string | null };
  families: PropFamily[];
  total_families: number;
  // #2311: roster names the player-prop search covered, of how many the roster
  // holds. Absent for rosterless teams. Read it through `propRosterCoverage`
  // (lib/propRosterCoverage.ts), which validates it, never directly.
  roster_search?: { searched: number; total: number; truncated: boolean };
  // LAT-P138 envelope; absent on a build that lost every branch.
  cache?: { quality?: string; availability?: string; created_at?: string };
}

export async function fetchTeamPropFamilies(
  identifier: string,
): Promise<TeamPropFamiliesResponse> {
  return apiFetch<TeamPropFamiliesResponse>(
    `/api/teams/${encodeURIComponent(identifier)}/prop-families`,
  );
}

/**
 * Fetch all-time highest and lowest Excitement Index events
 */
export async function fetchEIRankings(params?: {
  sport?: string;
  limit?: number;
}): Promise<EIRankingsResponse> {
  const searchParams = new URLSearchParams();

  if (params?.sport) searchParams.set("sport", params.sport);
  if (params?.limit) searchParams.set("limit", params.limit.toString());

  const query = searchParams.toString();
  return apiFetch<EIRankingsResponse>(`/api/events/ei-rankings${query ? `?${query}` : ""}`);
}

/** @deprecated Use fetchEIRankings instead */
export const fetchPulseRankings = fetchEIRankings;

/**
 * Format probability as percentage string
 */
export async function fetchEventConcept(key: string): Promise<EventConceptResponse> {
  return apiFetch<EventConceptResponse>(`/api/event/${encodeURIComponent(key)}`, {
    cache: "no-store",
  });
}

export function formatProbability(
  prob: number | null | undefined,
  options?: ProbabilityFormatOptions,
): string {
  if (prob === null || prob === undefined) return "-";
  // UX-P046: delegate the rounding so a small-but-real probability never prints
  // as "0%" (which reads as impossible). The "-" for absent data is unchanged,
  // and every value that already rounded inside 1%-99% prints identically.
  // UX-P114: a caller drawing BOTH sides of one question passes the server's
  // card-level integer so the two do not sum to 101; omitting it is unchanged.
  // An OBJECT, not a bare number — see `formatProbabilityPercent` for the
  // `.map(fn)` index trap that shape exists to turn into a type error.
  return formatProbabilityPercent(prob, options);
}

/**
 * For live games, returns the best available probability by checking model sources
 * (ESPN, stat model) against betting odds. When models significantly diverge from
 * stale betting odds (>15%), the model probability is used instead.
 *
 * For non-live games, always returns betting odds.
 */
export interface BestProbability {
  homeProb: number | null;
  awayProb: number | null;
  /** Whether we're using betting odds or a model source */
  source: "betting" | "model";
  /** Display name of the source when using a model (e.g., "ESPN") */
  sourceName: string | null;
}

export function getBestProbability(event: {
  status: string;
  current_odds?: { home_probability: number | null; away_probability: number | null } | null;
  win_probability_sources?: Record<string, { value: number; display_name: string; type: string; color: string }> | null;
}): BestProbability {
  const bettingHome = event.current_odds?.home_probability ?? null;
  const bettingAway = event.current_odds?.away_probability ?? null;

  // For non-live games, always use betting odds
  if (event.status !== "live") {
    return { homeProb: bettingHome, awayProb: bettingAway, source: "betting", sourceName: null };
  }

  // For live games, check model sources
  const sources = event.win_probability_sources;
  if (!sources) {
    return { homeProb: bettingHome, awayProb: bettingAway, source: "betting", sourceName: null };
  }

  // Prefer ESPN (gold standard during live games), then stat model
  const modelEntry = sources.espn || sources.stat_model;
  if (!modelEntry || modelEntry.value === undefined || modelEntry.value === null) {
    return { homeProb: bettingHome, awayProb: bettingAway, source: "betting", sourceName: null };
  }

  const modelHome = modelEntry.value;

  // If model and betting odds diverge significantly (>15%), betting odds are stale
  if (bettingHome !== null && Math.abs(modelHome - bettingHome) > 0.15) {
    return {
      homeProb: modelHome,
      awayProb: 1 - modelHome,
      source: "model",
      sourceName: modelEntry.display_name,
    };
  }

  // Betting odds are fresh enough, use them
  return { homeProb: bettingHome, awayProb: bettingAway, source: "betting", sourceName: null };
}

// L2-48: formatMoneyline removed — the no-odds thesis is categorical (probability
// only, never "-150/+130"). Do not reintroduce an American-odds formatter.

/**
 * Format date for display
 */
export function formatGameTime(isoString: string): string {
  const date = new Date(isoString);
  return withReaderZone(date.toLocaleString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }), date);
}

/**
 * Check if a game is starting soon (within 1 hour)
 */
export function isStartingSoon(isoString: string): boolean {
  const gameTime = new Date(isoString);
  const now = new Date();
  const diff = gameTime.getTime() - now.getTime();
  return diff > 0 && diff < 60 * 60 * 1000; // Within 1 hour
}

// ============================================================================
// Futures/Outrights API
// ============================================================================

/**
 * Fetch list of futures markets with optional filters
 */
export async function fetchFuturesMarkets(params?: {
  sport?: string;
  status?: string;
  limit?: number;
}): Promise<FuturesMarketsResponse> {
  const searchParams = new URLSearchParams();

  if (params?.sport) searchParams.set("sport", params.sport);
  if (params?.status) searchParams.set("status", params.status);
  if (params?.limit) searchParams.set("limit", params.limit.toString());

  const query = searchParams.toString();
  return apiFetch<FuturesMarketsResponse>(`/api/futures${query ? `?${query}` : ""}`);
}

/**
 * Fetch a single futures market by ID
 */
export async function fetchFuturesMarket(
  id: number,
  options?: { fresh?: boolean; signal?: AbortSignal; representation?: FuturesRepresentation }
): Promise<FuturesMarketDetailResponse> {
  // #9387/#10224: `representation` is sent only when a caller opts in, so every
  // default caller's URL is byte-identical to before.
  const params = new URLSearchParams();
  if (options?.fresh) params.set("fresh", "true");
  const verified = options?.representation === VERIFIED_TITLE;
  if (verified) params.set("representation", VERIFIED_TITLE);
  const qs = params.toString();
  const detail = await apiFetch<FuturesMarketDetailResponse>(`/api/futures/${id}${qs ? `?${qs}` : ""}`,
    options?.fresh ? { cache: "no-store", maxRetries: 0, signal: options.signal } : undefined);
  // Out rows carry a terminal value for installed apps. The web uses their
  // grade for display and excludes that value from current-price calculations.
  const visibleDetail = detail.outcomes?.some((outcome) => outcome.is_out === true)
    ? {
        ...detail,
        outcomes: detail.outcomes.map((outcome) =>
          outcome.is_out === true ? { ...outcome, probability: null } : outcome,
        ),
      }
    : detail;
  return verified ? sanitizeVerifiedTitleDetail(visibleDetail) : visibleDetail;
}

/**
 * Fetch a futures market group (cross-source comparison + threshold variants)
 */
export async function fetchFuturesGroup(groupId: string): Promise<FuturesGroupResponse> {
  return apiFetch<FuturesGroupResponse>(
    `/api/futures/groups/${encodeURIComponent(groupId)}`
  );
}

/**
 * List all market groups (multi-source and threshold groups)
 */
export async function fetchFuturesGroups(opts?: {
  source?: string;
  group_type?: string;
  sport?: string;
  limit?: number;
  offset?: number;
}): Promise<FuturesGroupsListResponse> {
  const params = new URLSearchParams();
  if (opts?.source) params.set("source", opts.source);
  if (opts?.group_type) params.set("group_type", opts.group_type);
  if (opts?.sport) params.set("sport", opts.sport);
  if (opts?.limit) params.set("limit", String(opts.limit));
  if (opts?.offset) params.set("offset", String(opts.offset));
  const qs = params.toString();
  return apiFetch<FuturesGroupsListResponse>(`/api/futures/groups${qs ? `?${qs}` : ""}`);
}

/**
 * Fetch grouped futures feed for display.
 *
 * Returns markets intelligently grouped into stat props, playoff progressions,
 * threshold variants, and ungrouped markets - ready for rendering with the
 * appropriate card components.
 */
export async function fetchGroupedFeed(opts?: {
  category?: string;
  sport?: string;
  sportsOnly?: boolean;
  limit?: number;
}): Promise<GroupedFeedResponse> {
  const params = new URLSearchParams();
  if (opts?.category) params.set("category", opts.category);
  if (opts?.sport) params.set("sport", opts.sport);
  if (opts?.sportsOnly) params.set("sports_only", "true");
  if (opts?.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  return apiFetch<GroupedFeedResponse>(`/api/futures/grouped-feed${qs ? `?${qs}` : ""}`);
}

/**
 * Fetch multiple futures markets by IDs, preserving per-ID failures alongside loaded items.
 */
export async function fetchFuturesByIdsSettled(
  ids: number[],
): Promise<SettledBatchResult<FuturesMarketDetailResponse>> {
  return fetchSettledBatch(ids, (id) =>
    id === 108326 || id === 112897
      ? fetchFuturesMarket(id, { representation: VERIFIED_TITLE })
      : fetchFuturesMarket(id)
  );
}

/**
 * Fetch multiple futures markets by IDs
 * Returns markets in the same order as the input IDs, filtering out any that fail to load
 */
export async function fetchFuturesByIds(ids: number[]): Promise<FuturesMarketDetailResponse[]> {
  return (await fetchFuturesByIdsSettled(ids)).items;
}

/**
 * Fetch odds history for a futures market
 */
export async function fetchFuturesHistory(
  marketId: number,
  hours = 168,
  outcomeId?: number,
  topN?: number,
  champion?: string,
  options?: { fresh?: boolean; signal?: AbortSignal; range?: HistoryRangeRequest; maxRetries?: number }
): Promise<FuturesHistoryResponse> {
  const params = new URLSearchParams();
  params.set("hours", hours.toString());
  if (outcomeId) params.set("outcome_id", outcomeId.toString());
  if (topN) params.set("top_n", topN.toString());
  // #232: settled winner-field champion name so /history resolves the winner's
  // evolution line to 1.0 (odds_api winner fields never carry an is_winner grade).
  if (champion) params.set("champion", champion);
  // #683: the question's whole history. `hours` stays as the floor, so a server
  // that does not know the option serves today's window (lib/historyRange.ts).
  if (options?.range) params.set("range", options.range);
  if (options?.fresh) params.set("fresh", "true");

  const hasFetchOpts = Boolean(
    options?.fresh || options?.signal || options?.maxRetries !== undefined
  );
  const fetchOpts = hasFetchOpts
    ? {
        ...(options?.fresh ? { cache: "no-store" as const } : {}),
        ...(options?.maxRetries !== undefined
          ? { maxRetries: options.maxRetries }
          : options?.fresh
            ? { maxRetries: 0 }
            : {}),
        ...(options?.signal ? { signal: options.signal } : {}),
      }
    : undefined;

  const body = await apiFetch<FuturesHistoryResponse>(
    `/api/futures/${marketId}/history?${params.toString()}`,
    fetchOpts
  );
  // #11186: privately record the range THIS request asked for, so a page body
  // from a server that sends no `history_range` is still known to answer it
  // (1M and All share hours on a young market). Only this request's answer is
  // stamped: same market and hours, and no served block naming another range.
  const served = body?.history_range;
  if (body?.market_id === marketId && body.hours === hours && (served == null || served.requested === options?.range)) {
    stampHistoryRequest(body, options?.range);
  }
  return body;
}

/**
 * Fetch aggregated odds history across multiple markets (cross-source).
 * Falls back to single-market history if only one ID is provided.
 */
export async function fetchMultiMarketHistory(
  marketIds: number[],
  hours = 168,
  topN?: number,
  options?: { range?: HistoryRangeRequest }
): Promise<FuturesHistoryResponse> {
  if (marketIds.length === 1) {
    return fetchFuturesHistory(
      marketIds[0], hours, undefined, topN, undefined,
      options?.range ? { range: options.range } : undefined,
    );
  }
  const params = new URLSearchParams();
  params.set("market_ids", marketIds.join(","));
  params.set("hours", hours.toString());
  if (topN) params.set("top_n", topN.toString());
  if (options?.range) params.set("range", options.range);

  return apiFetch<FuturesHistoryResponse>(
    `/api/futures/multi-history?${params.toString()}`
  );
}

/**
 * Fetch futures movers (biggest probability changes)
 */
export async function fetchFuturesMovers(
  hours = 24,
  limit = 20
): Promise<FuturesMoversResponse> {
  return apiFetch<FuturesMoversResponse>(
    `/api/futures/movers?hours=${hours}&limit=${limit}`
  );
}

/**
 * Fetch tournament progression table for a futures market.
 * Cross-references sibling markets at different stages.
 */
export async function fetchProgression(
  marketId: number,
  topN?: number,
  golfCardReceipt?: string | null
): Promise<ProgressionResponse> {
  const query = new URLSearchParams();
  if (topN) query.set("top_n", String(topN));
  // UX-P271: name the golf card snapshot on screen so the Win column binds to it
  // rather than to whatever the server's cache holds at request time.
  if (golfCardReceipt) query.set("golf_card_receipt", golfCardReceipt);
  const params = query.toString();
  return apiFetch<ProgressionResponse>(
    `/api/futures/${marketId}/progression${params ? `?${params}` : ""}`
  );
}

/**
 * Fetch probability timeline for a futures market.
 * Returns time-bucketed median probabilities per outcome for multi-line charts.
 */
export async function fetchProbabilityTimeline(
  marketId: number,
  top?: number,
  hours?: number,
  options?: { fresh?: boolean; signal?: AbortSignal; representation?: FuturesRepresentation }
): Promise<ProbabilityTimelineResponse> {
  const params = new URLSearchParams();
  if (top !== undefined) params.set("top", String(top));
  if (hours !== undefined) params.set("hours", String(hours));
  // #9387/#10224: opt-in only; default callers' URLs are unchanged.
  if (options?.representation === VERIFIED_TITLE) params.set("representation", VERIFIED_TITLE);
  const qs = params.toString();
  return apiFetch<ProbabilityTimelineResponse>(
    `/api/futures/${marketId}/probability-timeline${qs ? `?${qs}` : ""}`,
    options?.fresh ? { cache: "no-store", maxRetries: 0, signal: options.signal } : undefined
  );
}

/**
 * Fetch cross-source merged probability timeline for markets sharing a canonical key.
 * Returns averaged probabilities across sources in the same shape as fetchProbabilityTimeline.
 */
export async function fetchCrossSourceTimeline(
  canonicalKey: string,
  top?: number,
  hours?: number
): Promise<ProbabilityTimelineResponse> {
  const params = new URLSearchParams();
  params.set("canonical_key", canonicalKey);
  if (top !== undefined) params.set("top", String(top));
  if (hours !== undefined) params.set("hours", String(hours));
  return apiFetch<ProbabilityTimelineResponse>(
    `/api/futures/cross-source-timeline?${params.toString()}`
  );
}

/**
 * Fetch related futures for an event (team-linked championship/award markets)
 */
export async function fetchRelatedFutures(
  eventId: number
): Promise<RelatedFuturesResponse> {
  return apiFetch<RelatedFuturesResponse>(
    `/api/events/${eventId}/related-futures`
  );
}

export interface EventNuggetsResponse {
  event_id: number;
  home_team: string;
  away_team: string;
  sport: string | null;
  sport_name?: string | null;
  status: string | null;
  commence_time: string | null;
  nuggets: GameNuggetItem[];
  first_eight_kinds: number;
  everything_map: KindCountEntry[];
  excluded_counts?: Record<string, number>;
  generated_at?: string | null;
}

/**
 * Fetch ranked below-the-charts highlights and category jump counts for a game.
 */
export async function fetchEventNuggets(
  eventId: number,
  limit = 12,
): Promise<EventNuggetsResponse> {
  return apiFetch<EventNuggetsResponse>(
    `/api/events/${eventId}/nuggets?limit=${limit}`,
  );
}

/**
 * Fetch game-level markets for an event (totals spectrum, player props, spreads)
 */
export interface GameMarketsResponse {
  event_id: number;
  home_team: string;
  away_team: string;
  home_score: number | null;
  away_score: number | null;
  // #4571 — the same event row's score stamp `/api/events/{id}` carries; present
  // only when a writer has read the score. #10294 lets the hero take it.
  score_source?: string | null;
  score_observed_at?: string | null;
  status: string;
  totals: {
    threshold: number;
    over_probability: number;
    pregame_mark?: number | null;
    source: string;
    market_type: string;
    market_name: string;
    outcome_name: string;
    movement: number | null;
    bookmaker_count?: number;
  }[];
  player_props: {
    source_mark?: SourceMark;
    market_name: string;
    outcome_name: string;
    threshold: number | null;
    over_probability: number;
    source: string;
    movement: number | null;
    player_headshot?: string;
    player_team?: "home" | "away";
    // Queue #190 Item 3: server-side settled grading (present only when the
    // event is completed/closed). actual = box-score stat value, hit = graded
    // result respecting over/under direction.
    actual?: number | null;
    hit?: boolean | null;
    is_winner?: boolean | null;
    resolution_source?: string | null;
    // #195: THE SCRIPT baseline (pregame mark as over-probability) + the opening
    // line it falls back to before the commence-time mark is pinned.
    pregame_mark?: number | null;
    opening_over_probability?: number | null;
    // #9483 — served on every row (production /events/14780559/game-markets,
    // 2026-10-15): the quote's observation clock, the venue outcomes behind it,
    // and whether the row was inverted onto the over axis. Optional because an
    // older body may omit them; the cards treat an absent clock as not recent.
    observed_at?: string | null;
    contributor_outcome_ids?: number[];
    _inverted?: boolean;
    _market_id?: number;
  }[];
  // #9483 NBA slice — the producer's typed question matrix (contract 10238.v1).
  // Read only through `decodeQuestionMatrix`, which is lenient by design.
  game_question_matrix?: unknown;
  team_totals: {
    threshold: number;
    over_probability: number;
    source: string;
    market_type: string;
    market_name: string;
    outcome_name: string;
    movement: number | null;
    observed_at?: string | null;
    // #10590: the OVER's settled verdict (#6239), even on an Under-named leg.
    is_winner?: boolean | null;
    resolution_source?: string | null;
  }[];
  spreads: {
    market_name: string;
    outcome_name: string;
    threshold: number | null;
    probability: number | null;
    pregame_mark?: number | null;
    source: string;
  }[];
  period_markets: {
    market_name: string;
    outcome_name: string;
    threshold: number | null;
    probability: number | null;
    source: string;
    market_type: string;
    over_probability?: number;
    movement?: number | null;
    period?: string | null;
    observed_at?: string | null;
    // #10590: own-leg verdict on a `probability` row; the OVER's on an
    // over-axis row.
    is_winner?: boolean | null;
    resolution_source?: string | null;
  }[];
  /** #10850: closed, not-yet-graded period rows — never priced, graded from `period_score`. */
  closed_period_markets?: ClosedPeriodRow[] | null;
  matchups: {
    market_name: string;
    type: "h2h" | "3ball";
    source: string;
    outcomes: {
      name: string;
      probability: number;
      /**
       * #10980 — the same two keys `other` declares below (#6138), and dropped
       * here the same way: `/events/14780558` (BUF 37 – LAR 34) served all six
       * head-to-head legs `resolution_source: "api_settlement"` with their
       * winners, and the card printed `Last quotes 100% / 0%`. Optional and
       * nullable for the reason written on `other`: absent is an older payload,
       * a served null is "nobody graded this".
       */
      is_winner?: boolean | null;
      resolution_source?: string | null;
    }[];
  }[];
  other: {
    market_name: string;
    outcome_name: string;
    probability: number | null;
    source: string;
    /**
     * #4970 card half. When we last SAW this row's price — the newest
     * `captured_at` behind the number, served by #5325.
     *
     * 🔴 OPTIONAL BECAUSE THE WIRE MAKES IT OPTIONAL, not as defensive padding.
     * latency/342's contract says the key is always present and only the value
     * is nullable, measured `ABSENT: 0` over 2,652 legs — but that sample was
     * eight LIVE events. Censused over the whole slate (119 events + one live
     * specimen, 601 priced legs, 2026-09-12 00:30Z) the key is **absent
     * entirely** on 23 of them, and every single absence is on a `completed`
     * event (16 in `other`, 5 in `totals`, 2 in `spreads`; 15 of the 23 carry
     * `resolution_source: api_settlement`). Six more are present-and-null, also
     * all completed.
     *
     * Absent and null mean the same thing to a reader — "no observation on
     * record" — and `formatSourceAge` collapses them, so declaring it `?:` and
     * `| null` is the honest type rather than two states nobody can act on.
     * Typing it as required would compile and then be wrong on every settled
     * event. See #4970's comment thread.
     */
    observed_at?: string | null;
    /**
     * #6138 — THE VERDICT WAS ALWAYS ON THE WIRE AND NEVER DECLARED HERE.
     *
     * The server has served both keys on this bucket for as long as it has
     * served them on `player_props` above; this type did not say so, so the
     * fields were dropped at the boundary and `SpecialEventMarkets` printed
     * `last quote 100%` beside `Chicago wins 1H / Chicago wins game` on a game
     * Chicago had won four hours earlier. Measured over four settled NFL pages
     * (`14780142`, `14780147`, `14780145`, `14637256`, 2026-09-14 11:25Z):
     * 247 of 275 `other` rows carry a published grade — 79 winners, 168 losers
     * — and every one of them rendered as a price.
     *
     * The three states are the ones `FuturesOutcome.resolution_source` already
     * documents and `outcomeRowVerdict` already discriminates: a string is a
     * grade, a served `null` is "nobody graded this", ABSENT is "this payload
     * cannot say" — which is what an older serialiser returns for the length of
     * every deploy, since Vercel ships ahead of Heroku. Optional and nullable is
     * the honest type; a required one would compile and then be wrong.
     */
    is_winner?: boolean | null;
    resolution_source?: string | null;
    /** #8596: the market id, so the page can tell which section already shows it. */
    _market_id?: number | null;
    /**
     * #1529: present only as `"moneyline"`, on a row of a market the server
     * already classified as the full game's winner (never a player container).
     * Absent means not established — the row stays an Other question.
     */
    market_type?: string | null;
  }[];
  pace: {
    total_scored: number;
    projected_total: number | null;
    fraction_elapsed: number;
    time_remaining_display: string;
  } | null;
  // #195: THE SCRIPT → THE DIVERGENCE → WHAT HIT payload consumed by
  // components/event/PropsSection.tsx (PropMark contract). Present (possibly
  // empty) on every game-markets response; each row is a graded/priced prop.
  props_script?: {
    key: string;
    label: string;
    pregame_mark: number | null;
    current: number | null;
    graded_result?: "hit" | "miss" | "push" | null;
    graded_label?: string | null;
    // #5088: this row is settled ON ITS OWN, while the event is still live — a
    // first-five-innings window that closed in the sixth. `PropsSection` already
    // branches on it (`rowState = item.settled ? "graded" : state`) and the golf
    // concept page has carried it since The Open; the GAME page's payload type
    // never declared it, so the mapping could not thread it through.
    settled?: boolean | null;
  }[];
}

export async function fetchGameMarkets(
  eventId: number
): Promise<GameMarketsResponse> {
  const endpoint = `/api/events/${eventId}/game-markets`;
  const booted = await claimEventBooted<GameMarketsResponse>(endpoint);
  if (booted) return booted;
  return apiFetch<GameMarketsResponse>(endpoint);
}

/**
 * Fetch related events for a futures market (upcoming/recent games featuring contender teams)
 */
export async function fetchRelatedEvents(
  marketId: number
): Promise<RelatedEventsResponse> {
  return apiFetch<RelatedEventsResponse>(
    `/api/futures/${marketId}/related-events`
  );
}

/**
 * Fetch team championship progression for an event's teams
 */
export async function fetchTeamProgression(eventId: number): Promise<TeamProgressionResponse> {
  const endpoint = `/api/events/${eventId}/team-progression`;
  const booted = await claimEventBooted<TeamProgressionResponse>(endpoint);
  if (booted) return booted;
  return apiFetch<TeamProgressionResponse>(endpoint);
}

/**
 * Fetch line movement analysis and AI explanations for an event
 */
export async function fetchLineMovement(eventId: number): Promise<LineMovementResponse> {
  return apiFetch<LineMovementResponse>(
    `/api/events/${eventId}/line-movement`
  );
}

export interface LineMovementResponse {
  event_id: number;
  movements: LineMovement[];
  explanation: string | null;
  disagreement_explanation: string | null;
  disagreement_data: {
    sportsbook_home_prob: number;
    prediction_market_home_prob: number;
    source: string;
    divergence: number;
  } | null;
  context: {
    injuries_count: number;
    news_count: number;
    has_game_state: boolean;
  } | null;
  cached: boolean;
  created_at: string;
}

export interface LineMovement {
  timestamp_start: string;
  timestamp_end: string;
  home_prob_before: number;
  home_prob_after: number;
  change: number;
  magnitude: number;
  direction: string;
  context: string;
  is_major: boolean;
}

// L2-48: formatAmericanOdds removed — the no-odds thesis is categorical
// (probability only). Do not reintroduce an American-odds formatter.

// ============================================================================
// Unified Feed API
// ============================================================================

/** Exact painted leaves; the stream dispatcher owns pacing, retries and abort. */
export async function fetchDiscoverPriceCards(eventIds: number[], marketIds: number[], signal?: AbortSignal): Promise<DiscoverPriceCards> {
  const query = new URLSearchParams({ event_ids: eventIds.join(','), market_ids: marketIds.join(',') });
  return apiFetch<DiscoverPriceCards>(`/api/feed/price-cards?${query}`, {
    signal, cache: 'no-store', maxRetries: 0,
  });
}

/**
 * Fetch the unified feed of interesting events and futures
 */
export async function fetchFeed(
  params?: {
    limit?: number;
    offset?: number;
    sport?: string;
    my_teams_only?: boolean;
    include_futures?: boolean;
    include_events?: boolean;
    event_pct?: number;
    tags?: string[];
    mode?: string;
    category?: string;
    /** #5102/#5105 — pin this page to a previous page's `edition` token. Optional;
     *  absent sends no parameter, so every existing caller's URL is unchanged. */
    edition?: string;
  },
  // L2-242 / C133 — for the PROVEN first request of a fresh, signed-out,
  // zero-interaction visitor, omit `x-session-id` so the backend serves the
  // shared `anon` warm feed instead of minting a guaranteed-cold `s:<uuid>` key.
  // Omitting these opts (every existing caller, and all pagination) keeps the
  // exact prior behavior: mint + attach the session id.
  opts?: {
    sharedAnonEligible?: boolean;
    authenticated?: boolean;
    hasInMemoryInteraction?: boolean;
  }
): Promise<FeedResponse> {
  const searchParams = new URLSearchParams();

  if (params?.limit) searchParams.set("limit", params.limit.toString());
  if (params?.offset) searchParams.set("offset", params.offset.toString());
  if (params?.sport) searchParams.set("sport", params.sport);
  if (params?.my_teams_only) searchParams.set("my_teams_only", "true");
  if (params?.include_futures === false) searchParams.set("include_futures", "false");
  if (params?.include_events === false) searchParams.set("include_events", "false");
  if (params?.event_pct != null) searchParams.set("event_pct", params.event_pct.toString());
  if (params?.tags?.length) searchParams.set("tags", JSON.stringify(params.tags));
  if (params?.mode) searchParams.set("mode", params.mode);
  if (params?.category) searchParams.set("category", params.category);
  if (params?.edition) searchParams.set("edition", params.edition);

  // #12095 — the Discover deck's own shape (no mode, filter or narrowing)
  // names the slate its events carry; any other feed CLEARS it, so a swipe on
  // a category page never carries the Discover slate.
  const isDiscoverDeck =
    !params?.mode && !params?.category && !params?.sport && !params?.tags?.length &&
    !params?.my_teams_only && params?.include_futures !== false && params?.include_events !== false;

  // #12288 / Ruling 252: A — website opts in via `machinery=1` only when the
  // public website switch is on; older iOS (1.0.6) omits it and receives none.
  if (
    isDiscoverDeck &&
    process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 === "true"
  ) {
    searchParams.set("machinery", "1");
  }

  const query = searchParams.toString();
  // A suppressed request must NOT read-through-mint a session id; only the
  // session-scoped path calls the minting getter.
  const suppressSessionId = resolveSharedAnonSuppression({
    eligible: !!opts?.sharedAnonEligible,
    authenticated: !!opts?.authenticated,
    hasInMemoryInteraction: !!opts?.hasInMemoryInteraction,
  });
  const sessionId = suppressSessionId ? undefined : getDiscoverSessionId();
  const headers = sessionId ? { "x-session-id": sessionId } : undefined;

  const endpoint = `/api/feed${query ? `?${query}` : ""}`;

  // L2-189: measure client time-to-response and emit bounded, non-PII latency
  // telemetry from the exposed feed headers. All best-effort — never affects
  // the value returned to the caller.
  const startedAt =
    typeof performance !== "undefined" ? performance.now() : Date.now();

  // LAT-P184 (D-C, staged loading). The document may already have this exact
  // request in flight — issued at HTML parse time, before a single chunk of the
  // entry graph had executed. Claim it rather than re-issuing it.
  //
  // The claim is gated on `suppressSessionId` and on an exact URL match, so it
  // can only ever hand back the shared-anon warm response to the shared-anon
  // request. Anything else — a mismatch, a non-2xx, a rejected fetch — falls
  // through to the normal `apiFetch` path, which keeps its retries and its
  // typed errors.
  //
  // LAT-P218: THE CLAIM IS RACED AGAINST A DEADLINE. It used to `await` the parked promise bare. A
  // parked fetch is a naked `fetch()` in a script tag — no timeout, no retries — whereas `apiFetch`
  // has both (20 s per attempt, two retries). So during a #2724 database spell a bare await stranded
  // the reader on a skeleton for as long as the server held the connection, while the un-booted path
  // would have given up and retried. `hubBoot.ts` documented that hazard and raced its own claim;
  // this one did not, and LAT-P218 puts the Sports tab on this same claim, so the exposure now spans
  // two of the three highest-traffic surfaces. The deadline matches `apiFetch`'s own per-attempt
  // timeout, so the worst case is one extra attempt's wait rather than an unbounded one.
  if (suppressSessionId && !headers) {
    const booted = claimBootFeed(`${API_URL}${endpoint}`);
    if (booted?.response) {
      const TIMED_OUT = Symbol("feed-boot-timeout");
      let timer: ReturnType<typeof setTimeout> | undefined;
      try {
        const res = await Promise.race([
          booted.response,
          new Promise<typeof TIMED_OUT>((resolve) => {
            timer = setTimeout(() => resolve(TIMED_OUT), FEED_BOOT_CLAIM_TIMEOUT_MS);
          }),
        ]);
        if (res !== TIMED_OUT && res.ok) {
          const parsed = normalizeFeedNumbers((await res.json()) as FeedResponse);
          try {
            reportFeedTelemetry(res, {
              endpoint: "/api/feed",
              authenticated: false,
              hasSessionId: false,
              durationMs: bootDurationMs(
                booted,
                typeof performance !== "undefined"
                  ? performance.now()
                  : Date.now()
              ),
            });
          } catch {
            /* telemetry must never change what the caller receives */
          }
          noteDiscoverSlate(isDiscoverDeck ? parsed : null);
          return parsed;
        }
      } catch {
        /* boot fetch failed — the normal request below is the fallback */
      } finally {
        if (timer) clearTimeout(timer);
      }
    }
  }

  const page = normalizeFeedNumbers(await apiFetch<FeedResponse>(endpoint, {
    headers,
    onResponse: (res, meta) => {
      const now =
        typeof performance !== "undefined" ? performance.now() : Date.now();
      reportFeedTelemetry(res, {
        endpoint: "/api/feed",
        authenticated: meta.authenticated,
        hasSessionId: !!sessionId,
        durationMs: now - startedAt,
      });
    },
  }));
  noteDiscoverSlate(isDiscoverDeck ? page : null);
  return page;
}

/**
 * #14515 — every game of one calendar day, for the Sports page's row of days.
 * `day` is a date in the reader's own time zone, so the zone goes with it: the
 * browser's name for it, or its offset when the browser gives no name.
 */
export async function fetchSportsDay(day: string): Promise<SportsDayResponse> {
  const params = new URLSearchParams({ day });
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) params.set("tz", zone);
  else params.set("tz_offset_minutes", String(-new Date().getTimezoneOffset()));
  const page = await apiFetch<SportsDayResponse>(`/api/feed/sports-day?${params}`);
  // An unreadable answer is a failed read, never a day without games.
  if (!Array.isArray(page?.items)) throw new Error("The list of games came back unreadable");
  return normalizeFeedNumbers(page);
}

// ============================================================================
// Tag Counts API (for category pages)
// ============================================================================

export interface TagCountsResponse {
  counts: Record<string, { events: number; futures: number }>;
}

/**
 * Fetch item counts grouped by sport tag.
 * Powers the category index grid showing "12 events, 5 futures" per category.
 */
export async function fetchTagCounts(): Promise<TagCountsResponse> {
  return apiFetch<TagCountsResponse>("/api/feed/tag-counts");
}

// ============================================================================
// Market Was Wrong API
// ============================================================================

export interface MarketMovesItem {
  type: "upset" | "market_error" | "futures_mover";
  score: number;
  description: string;
  // Event upset / market error fields
  event_id?: number;
  sport?: string;
  sport_name?: string;
  home_team?: string;
  away_team?: string;
  home_score?: number;
  away_score?: number;
  winner?: string;
  loser?: string;
  winner_score?: number;
  loser_score?: number;
  winner_opening_prob?: number;
  loser_opening_prob?: number;
  market_error?: number;
  is_upset?: boolean;
  commence_time?: string;
  // Futures mover fields
  market_id?: number;
  market_name?: string;
  market_tier?: number;
  llm_sport_category?: string;
  outcome_name?: string;
  current_probability?: number;
  change_24h?: number;
  direction?: string;
}

export interface MarketMovesResponse {
  items: MarketMovesItem[];
  total: number;
  hours: number;
  generated_at: string;
}

/**
 * Fetch 'The Market Was Wrong' — recent upsets and big market surprises
 */
export async function fetchMarketMoves(params?: {
  hours?: number;
  limit?: number;
}): Promise<MarketMovesResponse> {
  const searchParams = new URLSearchParams();
  if (params?.hours) searchParams.set("hours", params.hours.toString());
  if (params?.limit) searchParams.set("limit", params.limit.toString());
  const query = searchParams.toString();
  return apiFetch<MarketMovesResponse>(`/api/market-moves${query ? `?${query}` : ""}`);
}

// ============================================================================
// User & Pins API (authenticated endpoints)
// ============================================================================

export interface PinsResponse {
  events: number[];
  futures: number[];
}

/**
 * Fetch the current user's pinned event and futures IDs
 */
export async function fetchUserPins(): Promise<PinsResponse> {
  return apiFetch<PinsResponse>("/api/me/pins");
}

/**
 * Bulk sync pins to the server (used for localStorage migration on first login)
 */
export async function syncPins(pins: {
  events: number[];
  futures: number[];
}): Promise<PinsResponse> {
  return apiMutate<PinsResponse>("/api/me/pins", "PUT", pins);
}

/**
 * Add a single pin
 */
export async function addPin(
  pinType: "event" | "future",
  targetId: number
): Promise<void> {
  await apiMutate("/api/me/pins", "POST", {
    pin_type: pinType,
    target_id: targetId,
  });
}

/**
 * Remove a single pin
 */
export async function removePin(
  pinType: "event" | "future",
  targetId: number
): Promise<void> {
  await apiMutate(`/api/me/pins/${pinType}/${targetId}`, "DELETE");
}

// ============================================================================
// Onboarding & Preferences API
// ============================================================================

/**
 * In-flight coalescing for `GET /api/me/preferences`.
 *
 * On a single hard authenticated load, multiple mount-time consumers request the
 * same preferences: the app-shell `preferred_sport` GA4 property (via
 * `usePreferredSportProperty` in `PinSyncEffect`) plus a route's own
 * `useCategoryInterests` (on `/sports` and `/preferences`). Without coalescing
 * these fire as separate identical requests. We share ONE in-flight promise so
 * concurrent consumers hit the network once.
 *
 * Keyed by the resolved auth token so a user switch never reuses the prior user's
 * in-flight promise, and cleared on settle so nothing is cached across loads
 * (a subsequent load — including after logout — always makes a fresh request).
 * Anonymous callers never reach here: `useCategoryInterests` reads localStorage
 * when unauthenticated and never calls this function.
 */
let _inFlightPreferences: {
  token: string | null;
  promise: Promise<UserPreferencesResponse>;
} | null = null;

/**
 * Settles when no save of the levels is on its way any more; one that never comes back counts for
 * ten seconds (#16633). A save sends the whole list. So a read must not overtake it, or that page's
 * next save would put the old list back, and a quick save must not overtake a slow one before it.
 */
let _levelsLanded: Promise<unknown> = Promise.resolve();
const LEVELS_WAIT_MS = 10_000;

/** Resolves when `work` has ended, well or badly, or after `ms`. */
function settled(work: Promise<unknown>, ms: number): Promise<void> {
  return new Promise((resolve) => {
    const limit = setTimeout(resolve, ms);
    const done = () => {
      clearTimeout(limit);
      resolve();
    };
    work.then(done, done);
  });
}

/**
 * Fetch the current user's preferences and team favorites
 */
export async function fetchUserPreferences(): Promise<UserPreferencesResponse> {
  await _levelsLanded;
  const token = await getAuthTokenWithTimeout();

  // Reuse an in-flight request only for the SAME auth identity.
  if (_inFlightPreferences && _inFlightPreferences.token === token) {
    return _inFlightPreferences.promise;
  }

  const promise = apiFetch<UserPreferencesResponse>("/api/me/preferences").finally(
    () => {
      // Clear on settle so nothing persists across loads / user switches.
      if (_inFlightPreferences?.promise === promise) {
        _inFlightPreferences = null;
      }
    },
  );
  _inFlightPreferences = { token, promise };
  return promise;
}

/** Update email opt-in preferences (#15245 Child B: `oddly_fun`). */
export async function updateEmailPreferences(
  updates: {
    digest?: boolean;
    bug_updates?: boolean;
    market_alerts?: boolean;
    oddly_fun?: boolean;
  },
  directToken?: string | null,
): Promise<{ status: string; email_preferences?: Record<string, boolean> }> {
  return apiMutate("/api/me/preferences/email", "PATCH", updates, directToken);
}

/**
 * Submit complete onboarding data (location, teams, sport affinities).
 * Accepts an optional direct token to ensure the freshest auth token is used.
 */
export async function submitOnboarding(
  data: OnboardingSubmission,
  directToken?: string | null,
): Promise<{ status: string; onboarding_completed: boolean }> {
  return apiMutate("/api/me/onboarding", "POST", data, directToken);
}

/**
 * Search teams by name for autocomplete
 */
export async function searchTeams(q: string): Promise<TeamSearchResult[]> {
  if (q.length < 2) return [];
  return apiFetch<TeamSearchResult[]>(
    `/api/me/teams/search?q=${encodeURIComponent(q)}`
  );
}

/**
 * Find teams by location/city with metro alias expansion
 */
export async function searchTeamsByLocation(
  q: string
): Promise<TeamSearchResult[]> {
  if (q.length < 2) return [];
  return apiFetch<TeamSearchResult[]>(
    `/api/me/teams/by-location?q=${encodeURIComponent(q)}`
  );
}

// ============================================================================
// Favorites CRUD (inline editing from preferences page)
// ============================================================================

/**
 * Add a single team favorite
 */
export async function addFavorite(
  teamId: number,
  relationType: string
): Promise<void> {
  await apiMutate("/api/me/favorites", "POST", {
    team_id: teamId,
    relation_type: relationType,
  });
}

/**
 * Remove a single team favorite
 */
export async function removeFavorite(
  teamId: number,
  relationType: string
): Promise<void> {
  await apiMutate(
    `/api/me/favorites/${teamId}?relation_type=${encodeURIComponent(relationType)}`,
    "DELETE"
  );
}

/**
 * Update sport affinities
 */
export async function updateSportAffinities(
  affinities: Record<string, number>
): Promise<void> {
  const earlier = _levelsLanded;
  const getToken = _getAuthToken;
  const inTurn = async () => {
    // The account of the tap: when its turn comes, another one may have signed in (#1496).
    const token = getToken ? await getToken() : null;
    if (getToken && !token) throw new Error("Authentication required");
    await earlier;
    await apiMutate(
      "/api/me/preferences/sport-affinities",
      "PUT",
      { sport_affinities: affinities },
      token,
    );
  };
  const save = inTurn();
  _levelsLanded = earlier
    .then(() => settled(save, LEVELS_WAIT_MS))
    .then(() => {
      // A read that began before this save can still bring the old list. Nobody may join it now.
      _inFlightPreferences = null;
    });
  await save;
}

// ============================================================================
// Golf API
// ============================================================================

/**
 * Fetch sport hierarchy — all sports with leagues and showcase events
 */
export async function fetchSportHierarchy(): Promise<SportHierarchyListResponse> {
  return apiFetch<SportHierarchyListResponse>("/api/sports/hierarchy");
}

/**
 * Fetch hierarchy for a single sport — leagues + showcase events
 */
export async function fetchSportHierarchyDetail(sportSlug: string): Promise<SportHierarchy> {
  return apiFetch<SportHierarchy>(`/api/sports/hierarchy/${encodeURIComponent(sportSlug)}`);
}

/**
 * Fetch Golf landing page data — all tournaments with aggregated odds
 */
export async function fetchGolfData(
  rebindToken?: string | null
): Promise<GolfResponse> {
  // UX-P271: this response is served `public, max-age=300,
  // stale-while-revalidate=60`, so a plain re-request can be answered from the
  // HTTP cache with the very card the progression endpoint just told us it could
  // not bind to. Varying the URL varies the cache key, which is what actually
  // reaches the origin — a request header would not, since the stale entry is
  // already storable and reusable.
  const suffix = rebindToken
    ? `?rebind=${encodeURIComponent(rebindToken)}`
    : "";
  return apiFetch<GolfResponse>(`/api/golf${suffix}`);
}

/**
 * Fetch Golf tournament detail — markets grouped by type for a single tournament
 */
export async function fetchGolfTournament(slug: string): Promise<GolfTournamentDetailResponse> {
  return apiFetch<GolfTournamentDetailResponse>(`/api/golf/tournaments/${encodeURIComponent(slug)}`);
}

/**
 * Fetch live golf leaderboard from DataGolf
 */
export async function fetchGolfLeaderboard(tour: string = "pga"): Promise<GolfLeaderboardResponse> {
  return apiFetch<GolfLeaderboardResponse>(`/api/golf/leaderboard?tour=${encodeURIComponent(tour)}`);
}

// ============================================================================
// March Madness API
// ============================================================================

export async function fetchMarchMadness(type: 'mens' | 'womens'): Promise<MarchMadnessResponse> {
  return apiFetch<MarchMadnessResponse>(`/api/march-madness/${type}`);
}

// ============================================================================
// Futures Browse API (Search tab category browsing)
// ============================================================================

/**
 * Browse futures markets by category with pagination.
 * Used by the Search tab for lazy-loading category sections.
 */
export async function fetchFuturesBrowse(params: {
  category?: string;
  q?: string;
  sort?: "biggest" | "soonest";
  limit?: number;
  offset?: number;
}): Promise<FuturesBrowseResponse> {
  const searchParams = new URLSearchParams();
  if (params.category) searchParams.set("category", params.category);
  if (params.q) searchParams.set("q", params.q);
  if (params.sort) searchParams.set("sort", params.sort);
  if (params.limit) searchParams.set("limit", params.limit.toString());
  if (params.offset) searchParams.set("offset", params.offset.toString());

  const query = searchParams.toString();
  return apiFetch<FuturesBrowseResponse>(`/api/futures/browse${query ? `?${query}` : ""}`);
}

/**
 * Fetch lightweight category counts for the Search tab grid.
 */
export async function fetchFuturesCategories(): Promise<FuturesCategoriesResponse> {
  return apiFetch<FuturesCategoriesResponse>("/api/futures/categories");
}

// ============================================================================
// Team Futures API (My Stuff → "Your Teams' Odds")
// ============================================================================

/**
 * Fetch futures outcomes for the current user's followed teams.
 * Requires auth.
 */
export async function fetchMyTeamFutures(
  limit?: number
): Promise<TeamFuturesResponse> {
  const params = new URLSearchParams();
  if (limit) params.set("limit", limit.toString());
  const query = params.toString();
  return apiFetch<TeamFuturesResponse>(
    `/api/me/team-futures${query ? `?${query}` : ""}`
  );
}

/**
 * Fetch league-wide playoff progression grid.
 * Cross-source merged probabilities for each team at each playoff round.
 */
export async function fetchPlayoffGrid(
  sport: string,
  league?: string,
  season?: string,
  topN?: number
): Promise<PlayoffGridResponse> {
  const params = new URLSearchParams();
  params.set("sport", sport);
  if (league) params.set("league", league);
  if (season) params.set("season", season);
  if (topN) params.set("top_n", String(topN));
  return apiFetch<PlayoffGridResponse>(
    `/api/futures/playoff-grid?${params.toString()}`
  );
}

/**
 * Fetch championship progression grid for a league.
 * New endpoint: GET /api/playoffs/{league_slug}
 */
export async function fetchChampionshipGrid(
  leagueSlug: string,
  top?: number
): Promise<ChampionshipGridResponse> {
  const params = new URLSearchParams();
  if (top) params.set("top", String(top));
  const query = params.toString();
  return apiFetch<ChampionshipGridResponse>(
    `/api/playoffs/${leagueSlug}${query ? `?${query}` : ""}`
  );
}

/**
 * Fetch all open futures markets for a league, grouped by section.
 */
export interface LeagueMarketOutcome {
  id: number;
  name: string;
  probability: number | null;
  opening_probability: number | null;
  rank: number | null;
  movement_24h: number | null;
  team_id: number | null;
  /**
   * #3868 — this contender's question has been ANSWERED, so the card must draw
   * a result and not a percentage. A grade, never a probability: a live book
   * prints 0.9995 for a day before it settles, so certainty is not settlement.
   *
   * Optional for the whole of a split deploy — Vercel ships the frontend before
   * Heroku, so an older payload carries neither field. Both read as absent, and
   * absent renders exactly as it did before (#3508's rule).
   */
  settled?: boolean;
  /** True won, false lost, null/absent nobody has looked. Only read when `settled`. */
  is_winner?: boolean | null;
}

export interface LeagueMarket {
  id: number;
  name: string;
  source: string;
  external_id?: string | null;
  market_tier: number | null;
  category: string;
  resolution_date: string | null;
  outcome_count: number;
  top_outcomes: LeagueMarketOutcome[];
  canonical_market_key: string | null;
  section: string;
  /** Set on hub props that were reclassified out of "matches" (e.g. MMA). */
  prop_type?: string;
  /**
   * The tournament this match belongs to, as the venue names it — "US Open Men
   * Singles", "ATP Challenger Seville". Optional, and absent for the whole of a
   * split deploy: Vercel ships the frontend before Heroku, and the label only
   * lands once the next Kalshi poll rewrites the row. Renders as nothing when
   * missing, never as a guess (#3508).
   */
  competition?: string | null;
  /**
   * The venue's name for the match a prop belongs to — "Valorant: TYLOO vs Team
   * Liquid (BO3) - VCT Champions Group C". The hub serves it ONLY on a card
   * whose own name names no match ("Games Total: O/U 4.5"), so its presence is
   * the whole rule for the eyebrow (#8524).
   */
  event_title?: string | null;
}

/**
 * One game on a league rail (UX-P062 / #1743, Alex's 2026-08-11 amendment).
 *
 * Served by `/api/leagues/{sport_key}` rather than fetched separately, because the
 * TIER is declared by that route and a census counting content the page sourced
 * elsewhere can silently diverge from what the reader sees.
 */
export interface LeagueGameBrief {
  id: number;
  home_team: string;
  away_team: string;
  commence_time: string | null;
  status: string;
  home_score: number | null;
  away_score: number | null;
  /** Null when we never measured one — render nothing, never a 0% claim. */
  home_win_probability: number | null;
  // ── UX-P074 (#1860), ruling 047 ──
  // The rail renders the SHARED event card, so the envelope carries what that
  // card draws. These use the SAME key names `/api/events` uses, because a
  // second name for the same field is a second thing to learn and a second
  // thing to get wrong. All optional: an older cached payload (the league
  // mirror lives up to 24h) still renders, just without the chrome.
  external_id?: string | null;
  sport?: string | null;
  completed_at?: string | null;
  current_odds?: {
    home_probability: number | null;
    away_probability: number | null;
    // ── #11576 ── the projected final the game's own page serves, added by
    // `_attach_card_projected_pairs` (#11295, `utils/card_projected_pair.py`)
    // on the upcoming rail only, and only when admitted: an unadmitted key is
    // absent, never null. `live_projection` is the same in-play object
    // `/api/events` serves; the card checks every field of it
    // (`admittedLiveProjection`), so it stays `unknown` here.
    projected_home_score?: number | null;
    projected_away_score?: number | null;
    projection_captured_at?: string | null;
    live_projection?: unknown;
  };
  opening_odds?: { home_probability: number; away_probability: number };
  prematch_odds?: FeedEventData["prematch_odds"];
  home_team_data?: TeamData;
  away_team_data?: TeamData;
  espn?: { period?: string; game_clock?: string; broadcast?: string };
  // ── #6739 second half / #7070 ──
  // The venue's own verdict on a rail row that has no score of ours, under the
  // SAME names `/api/events/{id}` has served since #6381 and with the same
  // three states (absent = never asked · `false` = asked, nothing graded ·
  // `true` = a source settled its markets). Served on ALL THREE rails, because
  // a `suspended` row reaches the results rail too and pinning one rail would
  // leave its sibling saying the opposite thing on the same page.
  // @see Event.venue_settled for what the result string is and is not.
  venue_settled?: boolean;
  venue_settled_result?: string | null;
  // #5811 @see Event.venue_closed_no_winner
  venue_closed_no_winner?: boolean;
  // #13000 (250: A) @see Event.score_source_unavailable
  score_source_unavailable?: boolean;
  // ── #8515 ── the provider's doubleheader flag + game number, same names as
  // `TeamGameBrief` and `Event`. @see Event.doubleheader
  doubleheader?: boolean | null;
  game_number?: number | null;
  // ── #11296 ── a results-rail final's forecast from before the scheduled start,
  // its refusal, and the actual score's period. Same names and shapes as
  // `Event`; the producer (`_attach_pregame_projections` in
  // `routes/league_futures.py`) serves them on `recent_results` only.
  pregame_projection?: Event["pregame_projection"];
  pregame_projection_unavailable?: Event["pregame_projection_unavailable"];
  final_score_period?: Event["final_score_period"];
}

export interface LeagueFuturesResponse {
  sport_key: string;
  sections: Record<string, LeagueMarket[]>;
  total_markets: number;
  // UX-P062 (#1743, epic #1741) — the same entity envelope the hub carries
  // (spec §7). `tier` is DECLARED and rendered, never inferred (ruling 021).
  tier?: EntityTier | null;
  availability?: EntityAvailability;
  pool_counts?: { answers: number; dropped: number; settled: number };
  section_counts?: Record<
    string,
    { total: number; shown: number; dropped: number; answers: number }
  >;
  // Alex's amendment: games are the league page's freshest content, and the tier
  // census counts them. `has_more` declares the cap rather than applying it
  // silently (spec §4 — an uncounted cap reads as coverage).
  upcoming_games?: LeagueGameBrief[];
  upcoming_games_has_more?: boolean;
  recent_results?: LeagueGameBrief[];
  recent_results_has_more?: boolean;
  /**
   * Matches whose kickoff has passed while the row still says `scheduled` —
   * #3211. Its OWN rail rather than part of `recent_results`, and the reason is
   * measured: these rows are stamped midnight of the current day (gotcha #14),
   * so on a `commence_time DESC LIMIT 8` rail they sort above every Final and
   * took all eight slots, pushing the league's actual results off the page.
   */
  unreported_games?: LeagueGameBrief[];
  unreported_games_has_more?: boolean;
  /** Settled games behind "The record" — spec §5.3. Deliberately excludes
   *  `unreported_games`: a match nobody reported is not a receipt. */
  record_n?: number;
}

export async function fetchLeagueMarkets(sportKey: string): Promise<LeagueFuturesResponse> {
  return apiFetch<LeagueFuturesResponse>(`/api/leagues/${sportKey}`);
}

// ---------------------------------------------------------------------------
// Competition Hub (B1 / #1028) — GET /api/hub/{competition}
// ---------------------------------------------------------------------------

/** An upcoming event/card in the hub rail (links to /event/{key}). */
export interface HubUpcoming {
  key: string;
  name: string;
  domain: string;
  // `unknown` is a first-class value, not a gap: the tennis rail has no
  // trustworthy start signal, so it declares the phase unknown rather than
  // guessing one (UX-P209 / CERT-519). `HubStatusPill` withholds the label for
  // it — see that file for why the open `| string` arm must stay silent too.
  status: "upcoming" | "live" | "settled" | "unknown" | string;
  start_date: string | null;
  /** When the tournament ENDS. The tennis rail has no start date to serve (its
   *  only date is the winner market's resolution), so it serves this instead of
   *  mislabelling an end as a start (UX-P178). Absent or null on the domains
   *  that know a real start. */
  end_date?: string | null;
  is_major: boolean;
  fight_count?: number | null;
}

export interface HubResponse {
  competition: string;
  label: string;
  title: string;
  emoji: string;
  blurb: string;
  sport_key: string;
  // UX-P167 (#2167) — the section heading vocabulary, declared per competition.
  //
  // Sport-SPECIFIC words only: the combat hubs send
  // `{matches: "Fight Markets", props: "Fight Props", season_stats: "Fighter
  // Stats"}` and golf/tennis/esports send `{}`. The client holds the neutral
  // default for every key, so an absent field (an older cached payload — the hub
  // mirror lives up to 24h) reads plain and true rather than reading like
  // another sport. Optional for exactly that reason.
  section_labels?: Record<string, string>;
  /** Heading over the `upcoming` rail — "Upcoming Cards" for combat, "Upcoming Tournaments" for golf/tennis. */
  upcoming_label?: string;
  /**
   * The same heading with no phase claim in it — "Cards", "Tournaments".
   *
   * UX-P210 (CERT-525): "Upcoming Tournaments" is a claim about every card on
   * the rail, and the listers admit `live` and (for tennis) `unknown` cards
   * beside the upcoming ones. `lib/hubUpcomingHeading.ts` picks between the two
   * words against the cards actually rendered. Optional for the same reason
   * `section_labels` is: a payload cached before this shipped carries no twin,
   * and the rail then prints no heading rather than the affirmative one.
   */
  upcoming_label_neutral?: string;
  upcoming: HubUpcoming[];
  sections: Record<string, LeagueMarket[]>;
  total_markets: number;
  // UX-P061 (#1742, epic #1741) — the entity envelope, spec §7.
  //
  // `tier` is DECLARED by the backend and rendered, never inferred (ruling 021):
  // the moment web and SwiftUI each count arrays to pick a layout, the same
  // competition renders as a map on one and an answer on the other, and the
  // parity bug is unfindable because both clients are "correct".
  tier?: EntityTier | null;
  // Ruling 025's conforming vocabulary. Distinct from the legacy
  // `cache.availability` (`live|stale_ok|unavailable`), which stays where it is.
  availability?: EntityAvailability;
  // Every count the page renders arrives IN the payload; clients never derive
  // shown/total by measuring arrays.
  pool_counts?: { answers: number; dropped: number; settled: number };
  section_counts?: Record<
    string,
    { total: number; shown: number; dropped: number; answers: number }
  >;
}

export async function fetchHub(competition: string): Promise<HubResponse> {
  return apiFetch<HubResponse>(`/api/hub/${encodeURIComponent(competition)}`);
}

/**
 * Fetch golf season schedule from DataGolf across all tours.
 */
export async function fetchGolfSchedule(): Promise<GolfScheduleResponse> {
  return apiFetch<GolfScheduleResponse>("/api/playoffs/golf/schedule");
}

/**
 * Fetch futures outcomes for specified teams (public, no auth).
 * Used for share links.
 */
export async function fetchSharedTeamFutures(
  teamIds: number[],
  limit?: number
): Promise<SharedTeamFuturesResponse> {
  const params = new URLSearchParams();
  params.set("team_ids", teamIds.join(","));
  if (limit) params.set("limit", limit.toString());
  return apiFetch<SharedTeamFuturesResponse>(
    `/api/shared/team-futures?${params.toString()}`
  );
}

export interface ResolutionItem {
  /** FuturesMarket id — link the settled result back to /futures/{id}. */
  market_id: number;
  market_name: string;
  category: string | null;
  guess: string;
  threshold: number;
  actual: number;
  correct: boolean;
  created_at: string | null;
}

export async function fetchResolutions(): Promise<{ resolutions: ResolutionItem[] }> {
  return apiFetch<{ resolutions: ResolutionItem[] }>("/api/predictions/resolutions");
}

export interface EconMarketRow {
  q: string;
  prob: number;
  /**
   * Which outcome `prob` belongs to — "10% or above" under "What will the
   * tariff rate on Canadian imports be on Jan 1, 2027?", where the bare 85%
   * reads as a confidence and is really the price of one rung (#6696).
   *
   * OPTIONAL in the type and explicitly null in the payload when there is
   * nothing worth naming: the question already answers itself, or the leg is a
   * Yes/No that only restates it. The `?` is for the hourly Redis cache, which
   * can serve a payload built before the field existed.
   */
  leader?: string | null;
  src: string;
  delta: number | null;
  market_id: number;
}

export interface EconThemeFed {
  count: number;
  fomc_meetings: { date: string; mo: string; dist: number[][]; resolved: boolean; market_id: number }[];
  rate_cuts: number[][];
  rate_cuts_market_id?: number | null;
  side_markets: EconMarketRow[];
}

export interface EconThemeInflation {
  count: number;
  // `q` is the market's own question and is what the card prints; `mo` is the
  // short period hint. `upcoming` means "not yet released" and is true of every
  // block — `is_next` is the one that may claim to be next (#2564).
  cpi_releases: { mo: string; q: string; brackets: number[][]; upcoming: boolean; is_next: boolean; peakIs: number; market_id: number }[];
  side_markets: EconMarketRow[];
}

export interface EconThemeRecession {
  count: number;
  main_prob: number | null;
  /**
   * The question `main_prob` answers, straight off the selected market
   * (UX-P273 / #2674). The card renders this rather than a hardcoded label,
   * so the question and the number cannot describe different markets.
   */
  main_q: string | null;
  main_market_id: number | null;
  gdp_quarters: { q: string; dist: number[][]; market_id: number }[];
  side_markets: EconMarketRow[];
}

export interface EconThemeMarkets {
  count: number;
  today: { sym: string; prob: number; dir: string; range: string; src: string }[];
  stocks: { sym: string; prob: number; delta: number | null; src: string }[];
  side_markets: EconMarketRow[];
}

export interface EconThemeEnergy {
  count: number;
  gas: { label: string; val: string; prob: number; brackets: number[][]; src: string }[];
  // Mixed by construction: a modal-bracket row (carries `sym`/`range`, no
  // single outcome to name) or a plain `_market_row` that fell through to one,
  // which carries `leader` like every other Market row.
  oil: { sym?: string; prob: number; range?: string; src: string; q?: string; leader?: string | null }[];
}

/** Gold, silver, copper, platinum and palladium price series (#7809).
 *  Their own theme rather than rows inside `energy`: that section's
 *  `side_markets` is capped at 8 and crude oil already filled 7, so a metal
 *  folded in there was dropped by a cap rather than shown. `cards` are the
 *  cumulative "Above $X" ladders drawn as bracket histograms, the same shape
 *  as the natural-gas card; `markets` catches any that produced no brackets. */
export interface EconThemeMetals {
  count: number;
  cards: { label: string; val: string; prob: number; brackets: number[][]; src: string }[];
  markets: EconMarketRow[];
}

export interface EconThemeSimple {
  count: number;
  markets: EconMarketRow[];
}

/** A multi-outcome market too wide for a Market row.
 *  `kind: "ladder"` rows are independent cumulative thresholds and legitimately
 *  sum over 100%; `kind: "brackets"` rows are a normalized partition. */
export interface EconDistribution {
  q: string;
  kind: "ladder" | "brackets";
  rows: [number, string][];
  reached_labels?: string[];
  src: string;
  market_id: number;
}

export interface EconThemeGovernment extends EconThemeSimple {
  distributions: EconDistribution[];
}

export interface EconThemeHousing {
  count: number;
  /** The mortgage card, carrying its own question and the shape of its rows
   *  (#6702). Null when no mortgage ladder is open — and absent entirely from a
   *  payload the hourly precompute built before this field existed, which the
   *  page must also survive. */
  mortgage_dist?: EconDistribution | null;
  markets: EconMarketRow[];
}

export interface EconData {
  total_markets: number;
  updated_at: string;
  themes: {
    fed: EconThemeFed;
    inflation: EconThemeInflation;
    jobs: EconThemeSimple;
    recession: EconThemeRecession;
    markets: EconThemeMarkets;
    energy: EconThemeEnergy;
    /** Optional for the same reason as `mortgage_dist` above: the hourly
     *  precompute's cached payload predates this field, and the page renders
     *  the section only when it arrives with a non-zero count. */
    metals?: EconThemeMetals;
    housing: EconThemeHousing;
    trade: EconThemeSimple;
    government: EconThemeGovernment;
  };
  by_source: { kalshi: number; polymarket: number };
}

export async function fetchEconomics(): Promise<EconData> {
  return apiFetch<EconData>("/api/economics");
}

export interface PoliticsMarketRow {
  q: string;
  prob: number;
  src: string;
  market_id: number;
  top_outcomes: { name: string; prob: number; rendered_percent?: number | null; image_title?: string | null }[];
  outcome_count: number;
  // Rungs `/futures/{id}` shows beyond `top_outcomes` (#9109). Absent on a
  // payload built before it shipped.
  more_count?: number;
  // #9474: `false` = the legs can all be true (a deadline or threshold ladder,
  // a pick-several list), so no leg is "the leader". Absent/null on an older
  // payload or an unstamped row.
  mutually_exclusive?: boolean | null;
}

export interface PoliticsCandidate {
  name: string;
  // "" = the party is not evidenced (#7228). The server stopped asserting "I"
  // on an unrecognised name, so the badge is omitted rather than made up.
  party: "R" | "D" | "I" | "";
  kalshi: number | null;
  poly: number | null;
  merged: number;
  // The whole percent to print for `merged`, when the server shared the field out
  // to 100. Absent when it did not.
  rendered_percent?: number | null;
  change_7d: number | null;
  history: { t: string; p: number }[];
}

export interface PoliticsThemePresidential {
  count: number;
  headline_q: string | null;
  candidates: PoliticsCandidate[];
  /** Priced candidates beyond the ones in `candidates`. Absent on an older payload. */
  more_count?: number;
  has_dual_source: boolean;
  kalshi_market_id: number | null;
  poly_market_id: number | null;
  side_markets: PoliticsMarketRow[];
}

export interface ChamberControl {
  gop: number;
  dem: number;
  market_id: number;
  source?: string;
  winner?: string;
}

export interface PoliticsThemeCongressional {
  count: number;
  markets: PoliticsMarketRow[];
  chamber_control: {
    senate: ChamberControl | null;
    house: ChamberControl | null;
  };
  senate_map: Record<string, number> | null;
}

export interface PoliticsThemeSimple {
  count: number;
  markets: PoliticsMarketRow[];
}

export interface CrossSourceMatch {
  q: string;
  /** The single outcome both `kalshi` and `poly` price. Optional only because
   *  /api/politics is served from an hourly precompute: for up to an hour
   *  after a deploy the cached body predates the field. */
  outcome?: string;
  kalshi: number;
  poly: number;
  merged?: number;
  delta: number;
  category: string;
  kalshi_market_id: number;
  poly_market_id: number;
}

export interface PoliticsData {
  total_markets: number;
  updated_at: string;
  themes: {
    presidential: PoliticsThemePresidential;
    congressional: PoliticsThemeCongressional;
    gubernatorial: PoliticsThemeSimple;
    policy: PoliticsThemeSimple;
    scotus: PoliticsThemeSimple;
    international: PoliticsThemeSimple;
    other: PoliticsThemeSimple;
  };
  cross_source: CrossSourceMatch[];
  by_source: { kalshi: number; polymarket: number };
}

export async function fetchPolitics(): Promise<PoliticsData> {
  return apiFetch<PoliticsData>("/api/politics");
}

// Entertainment v2 types — enriched market rows with kind/volume/delta/image
export interface EntMarketRow {
  q: string;
  prob: number;
  src: string;
  market_id: number;
  external_id: string;
  kind: string;
  top_outcomes: { name: string; prob: number; delta_24h: number }[];
  outcome_count: number;
  volume_24h: number | null;
  resolution_date: string | null;
  image_url: string | null;
  hook: string | null;
  /** #9468: the legs are one cumulative ladder ("Before Dec 4", "Before Dec 5"…), served in rung order — not a race. */
  ladder?: boolean;
  /** #9803: on a cumulative ladder, the tightest rung the market still calls likely — served only when it is not `top_outcomes[0]`. */
  headline?: { name: string; prob: number } | null;
  /** #7382: on `trending[0]` only — up to six of the same priced rungs, `top_outcomes` as its prefix; read by the web lead alone. */
  lead_outcomes?: { name: string; prob: number; delta_24h: number }[];
}

export interface EntThresholdGroup {
  title: string;
  image_url: string | null;
  thresholds: { label: string; prob: number; market_id: number }[];
}

export interface EntThemeMusic {
  count: number;
  spotify_race: EntMarketRow[];
  billboard_watch: EntMarketRow[];
  billboard_groups: EntThresholdGroup[];
  album_drops: EntMarketRow[];
  artist_streaming: EntMarketRow[];
  side_markets: EntMarketRow[];
}

export interface EntThemeMoviesTV {
  count: number;
  rt_groups: EntThresholdGroup[];
  rt_markets: EntMarketRow[];
  box_office_groups: EntThresholdGroup[];
  box_office: EntMarketRow[];
  reality_tv: EntMarketRow[];
  side_markets: EntMarketRow[];
}

export interface EntThemeTechCulture {
  count: number;
  markets: EntMarketRow[];
}

export interface EntertainmentData {
  total_markets: number;
  updated_at: string;
  trending: EntMarketRow[];
  themes: {
    music: EntThemeMusic;
    movies_tv: EntThemeMoviesTV;
    tech_culture: EntThemeTechCulture;
  };
  cultural_moments: EntMarketRow[];
  by_source: { kalshi: number; polymarket: number };
}

export async function fetchEntertainment(): Promise<EntertainmentData> {
  return apiFetch<EntertainmentData>("/api/entertainment");
}

export async function fetchTrendingSearches(): Promise<{ trending: { query: string; count: number }[] }> {
  return apiFetch<{ trending: { query: string; count: number }[] }>("/api/events/search/trending");
}

export interface CalibrationBucket {
  bucket_idx: number;
  source: string;
  category: string;
  price_moved?: boolean | null;
  n: number;
  winners: number;
  avg_prob: number;
  sum_prob: number;
  sum_sq_err: number;
  ci_lower: number;
  ci_upper: number;
}

/**
 * Queue 297: how fresh the served snapshot is. Absent (or `status !== "stale"`)
 * means the payload is current. When present and stale, the page MUST say so —
 * a dated last-good is honest, an undated one presented as live is not.
 */
export interface CalibrationCacheState {
  status: string; // "stale" when serving a last-good copy
  reason?: string; // main_key_absent | redis_unavailable | compute_deadline
  generated_at?: string; // when the served snapshot was actually built
  age_s?: number; // how old it is, in seconds
}

/**
 * #2007 (CAL-P076/P077): the payload dates its own INPUTS, not just itself.
 *
 * `generated_at` says when the curve was serialised. It said "two minutes ago"
 * over a futures bank that had not been re-read in six hours, because the bank
 * is complete-forever and every hourly beat re-serialises it under a fresh
 * timestamp. This block is the other half of the sentence: `staged_at` is when
 * the bank last actually advanced, and `units_drifted` is how much of it has
 * moved underneath since.
 *
 * `measured: false` is a real state and carries a `reason`. An unreadable
 * disclosure is undisclosed drift, and the server refuses `fresh` on it — so a
 * consumer must never read a missing count as zero. See
 * `lib/calibrationStaleness.ts` for the rendering decision.
 */
/**
 * `producer` as `calibration_publish_gate._producer_block` emits it (#2649).
 *
 * Every field optional and nullable: this crosses a version boundary, and
 * `beats_missed` is `null` server-side whenever the artifact age is unknown.
 */
export interface CalibrationProducerState {
  task?: string;
  interval_s?: number | null;
  stall_after_s?: number | null;
  age_s?: number | null;
  beats_missed?: number | null;
  stalled?: boolean;
}

export interface CalibrationStagedState {
  measured: boolean;
  reason?: string;
  staged_at?: string;
  staged_age_s?: number;
  units_banked?: number;
  units_this_beat?: number | null;
  units_drifted?: number | null;
  units_drift_checkable?: number | null;
  units_drift_unknown?: number | null;
  units_drifted_as_of?: string;
  bank_advanced_this_beat?: boolean | null;
  frozen_over_drift?: boolean;
}

export interface CalibrationData {
  cache?: CalibrationCacheState | null;
  /**
   * Ruling 025's envelope: `fresh` | `stale` | `degraded` | `empty`.
   *
   * Optional because an older cached payload predates it — and absent is NOT
   * `fresh`. The page treats absence as "this artifact carries no envelope" and
   * falls back to `cache.status`, which is the pre-#2007 behaviour.
   */
  availability?: string;
  staged?: CalibrationStagedState | null;
  /**
   * The hourly producer's own verdict on itself (#2649). Optional for the same
   * reason `availability` is — an older payload predates it — and absent must
   * never be read as a healthy beat. `stalled` is pessimistic by construction
   * server-side: an unknown artifact age publishes as `true`.
   */
  producer?: CalibrationProducerState | null;
  buckets: CalibrationBucket[];
  total_markets: number;
  total_outcomes: number;
  total_winners: number;
  mce_ci_lower: number;
  mce_ci_upper: number;
  mce_closing_line: number | null;
  mce_opening_price: number | null;
  /**
   * How many COMPLETED EVENTS carry a closing probability.
   *
   * #7472 corrected this doc: it said "sportsbook rows", and the page printed
   * the field under that noun. The producer
   * (`precompute_calibration.py`, "Query 7: Closing line coverage") counts
   * `events` rows with `status IN ('completed','closed')` and both scores set
   * — every graded game, no source filter — so it is neither a row count nor
   * scoped to the Odds API. The sportsbook population the accuracy page speaks
   * about is two orders of magnitude larger and counted elsewhere.
   *
   * No reader-facing surface states this field any more; it stays on the type
   * because the payload publishes it. Optional: older cached payloads omit it.
   */
  closing_line_coverage?: {
    has_closing: number;
    needs_closing: number;
    total: number;
  } | null;
  liquidity_filter?: CalibrationLiquidityFilter | null;
  /**
   * #5401 (q270). Optional like every other filter block: a payload banked
   * before the bump carries no writer bar, and absent must read as "this
   * artifact predates the rule", never as "nothing was excluded".
   */
  writer_bar_filter?: CalibrationWriterBarFilter | null;
  /**
   * CAL-P1216's coverage census: the full first-match-wins partition of the
   * covered futures population into "on the curve" and one named exclusion
   * each. Typed as `unknown` on purpose — `readCoverageAccounting`
   * (`lib/calibrationCoverage.ts`) validates every field it reads, so a
   * structural type here would only let the page trust a shape nobody checked.
   * Absent, or present with `status: "unavailable"`, for any payload the
   * out-of-band walk has not been proved to describe.
   */
  calibration_coverage_census?: unknown;
  // #997: minimum resolved-outcome count for a chartable sub-category, set
  // server-side (Redis-tunable) so web + native gate on the same bar.
  min_category_outcomes?: number;
  // Queue 299 (#1012) made the held-out disposition machine-readable: a cohort
  // whose defective rows were excluded can legitimately fall under the sample
  // bar, and "parked" is the honest answer — not a quietly missing chart.
  // Optional: older cached payloads carry only category + outcomes.
  small_sample_categories?: {
    category: string;
    outcomes: number;
    disposition?: string;
    publish_bar?: number;
    ece?: number | null;
  }[];
  /**
   * Queue 297 Item 3 / C111 P2: the payload names its own population contract
   * (e.g. "q299"). Without it a last-good snapshot built under an older
   * population could be served under current UI labels and no consumer — web,
   * native, or the browser rail — could tell.
   */
  population_version?: string;
  // L2-73 payload v2 (#999 §F): display semantics server-side so web + native
  // render the same story. All optional (older cached payloads omit them).
  date_range?: { start: string; end: string } | null;
  by_source?: CalibrationSourceMetric[];
  /**
   * Reader-facing names for the keys in `by_source` (#3357, CAL-P1025).
   *
   * Optional because a dated fallback tier can serve a payload banked before
   * the block existed; `makeSourceLabeller` treats its absence as "guess",
   * which is the state every surface was permanently in until now.
   */
  source_labels?: Record<string, CalibrationSourceLabel>;
  by_category?: CalibrationCategoryMetric[];
  corrections?: CalibrationCorrection[];
  // L2-103 Item 4: read-side exclusion counts (raw → published reconciliation).
  void_filter?: CalibrationExclusionFilter | null;
  soccer_2way_filter?: CalibrationExclusionFilter | null;
  esports_multi_bundle_filter?: CalibrationExclusionFilter | null;
  /**
   * CAL-P114 / CAL-P117, ruled by Alex 2026-08-28 (option b): the structural
   * non-partition-bundle exclusion, and it ships WITH its disclosure. Rows that
   * were published as N independent rungs of one market — an intraday index
   * ladder, a player-prop container — stop entering the curve, and the count
   * that left is named on the page so nobody later reads the smaller curve as a
   * fixed one.
   *
   * `excluded_by_cell` is keyed `"<source>/<category>"`, because this filter is
   * allowlisted per `(source, category)` and a single total would hide which
   * cell it acted on. CAL-P114 measured why the allowlist cannot be keyed on
   * category alone: `polymarket/economics` goes 3.91 -> 17.75 if it is.
   */
  nonexclusive_bundle_filter?: CalibrationNonexclusiveBundleFilter | null;
  // Queue #220/221 Item 3: exclusion-symmetry census — the poly never-traded
  // cohort still counted in the curve (Kalshi excludes all bands, poly only the
  // near-0.50 placeholder band).
  exclusion_symmetry?: CalibrationExclusionSymmetry | null;
  /** CAL-P067 item 5: rows held out of the published curves pending review. */
  quarantine?: CalibrationQuarantine[] | null;
  generated_at: string;
}

export interface CalibrationExclusionSymmetry {
  note: string;
  poly_never_traded_total: number;
  poly_never_traded_in_curve: number;
  poly_never_traded_excluded_by_band: number;
  per_source?: Record<string, { never_traded_excluded: string; rule: string; asymmetry_note?: string }>;
}

/** L2-73: per-source calibration metrics computed server-side (ece = n-weighted,
 *  the headline; mce = equal-weighted worst-bucket sensitivity). */
export interface CalibrationSourceMetric {
  source: string;
  ece: number | null;   // n-weighted (headline)
  mce?: number | null;  // equal-weighted worst-bucket sensitivity (secondary)
  n: number;
  gated?: boolean;
}

/**
 * The server's reader-facing name for one source key (#3357, CAL-P1025).
 *
 * `declared` is false when the name was GENERATED from the key because nobody
 * has named that source yet — a floor, not a fix, and kept visible so a client
 * or a probe can tell the two apart.
 */
export interface CalibrationSourceLabel {
  label: string;
  declared: boolean;
}

export interface CalibrationCategoryMetric {
  category: string;
  ece: number | null;
  mce?: number | null;
  n: number;
  gated?: boolean;
  /**
   * CAL-P067 (Fable ruling): whether this cell's curve is a measurement of its
   * population or only of the graded part of it.
   *
   * A calibration cell answers "when we said 30%, how often did it happen?",
   * which needs a grade — so the rows in the curve are exactly the graded rows
   * and the selection criterion IS the measured property. Under a 50% graded
   * share the number is not provable, and the page says so instead of printing
   * a confident pp figure. `unknown` means the graded share was never measured,
   * which is NOT a pass.
   */
  provability?: "provable" | "not_provable_selection_biased" | "unknown";
  /** Graded / resolved for this cell. Shown whenever the verdict is not `provable`. */
  graded_share?: number | null;
  provability_reason?: string;
}

/**
 * CAL-P067 item 5: outcomes held OUT of the published curves pending review.
 *
 * Alex ruled the 2,069 date-disagreement outcomes out of published curves as
 * under-review. They are neither graded-and-counted nor quietly dropped: a
 * quarantine is a stated, dated, reversible exclusion, and the page discloses
 * its size so the curve's denominator is never silently short.
 */
export interface CalibrationQuarantine {
  /**
   * Printed verbatim as the row label, so it is reader copy and not a machine
   * key (standing notice 34). The machine key and the method sentence ride in
   * `note`, which the page deliberately does not render.
   */
  reason: string;
  outcomes: number;
  status: "under_review";
  note?: string;
  opened?: string | null;
  /** #6275: how many MARKETS the held outcomes came from. Not rendered today. */
  markets?: number;
}

/** L2-73 §E: the corrections log — "what we found and fixed" (trust panel). */
export interface CalibrationCorrection {
  date: string;
  title: string;
  rows: number | null;
  description: string;
}

export interface CalibrationLiquidityFilter {
  applies_to: string;
  rule: string;
  kalshi_included: number;
  kalshi_excluded: number;
}

/** L2-103 Item 4: read-side exclusion transparency counts (already in the payload
 *  from the precompute task). Surfacing them reconciles the raw resolved-outcome
 *  count with the published curve count so the headline drop is fully explained. */
export interface CalibrationExclusionFilter {
  applies_to: string;
  rule: string;
  excluded: number;
  events_excluded?: number;
  bookmaker_excluded?: number;
}

/**
 * #5401 (q270): the Kalshi writer bar. The curve no longer grades an opening
 * that Kalshi's own writer would have refused to record — a price with no bid
 * behind it, or a book so wide nobody could have traded at the number.
 *
 * Separate from `CalibrationExclusionFilter` for one reason that matters to the
 * page: it publishes `included` beside `excluded`, so the bullet can state a
 * share of the Kalshi set rather than a bare count, the way the liquidity
 * filter already does.
 *
 * `relation_to_liquidity_filter` exists because the two Kalshi bars NEST — every
 * row the liquidity bar drops is also below this one — so the counts overlap and
 * must never be added together to make a total. It is a machine-readable note
 * for an auditor reading the payload, not page copy (notice 34): the page reads
 * the counts and writes its own sentence.
 */
export interface CalibrationWriterBarFilter {
  applies_to: string;
  rule: string;
  included: number;
  excluded: number;
  relation_to_liquidity_filter?: string;
}

export interface CalibrationNonexclusiveBundleFilter {
  /** Human-readable scope, e.g. "kalshi/economics, polymarket/baseball". */
  applies_to: string;
  rule: string;
  excluded: number;
  included?: number;
  /** `"<source>/<category>" -> rows removed`. */
  excluded_by_cell?: Record<string, number>;
  /**
   * CAL-P119, ruled by Alex 2026-08-28 ("EXCLUDE NOW + FIX WRITER"): the cells
   * whose exclusion is **temporary by design**, keyed `"<source>/<category>"`,
   * mapped to the named condition that ENDS the exclusion.
   *
   * Not every cell in this filter leaves for the same reason, and the
   * difference is the reader's, not a bookkeeping detail. An intraday index
   * ladder is excluded because its rungs were never competing answers to one
   * question — that is structural and permanent. `polymarket/baseball`'s
   * Player-Props legs are excluded because a WRITER produced their published
   * price, uncorrelated with the market's own quote (a leg quoted 0.0355
   * published at 0.5005). Those are real questions with intact market quotes,
   * so when the writer is repaired those rows return.
   *
   * 🔴 CERT-647: "those rows", NOT "this exclusion". Only the M1/R3 arms end
   * with the writer repair; the R1/R2 arms are the same defect already written
   * to the back catalogue and a forward fix does not un-write them. The cell is
   * present here ONLY while `temporary_excluded > 0`, so when the temporary
   * cohort empties the key disappears and the sentence leaves the page on its
   * own — while the historical remainder stays excluded and stays counted in
   * `excluded_by_cell`.
   *
   * A cell listed here MUST render its revert condition AND its count. The
   * failure this exists to stop is the page implying a temporary removal is a
   * permanent one; the failure CERT-647 caught is the mirror image — implying a
   * permanent removal is a temporary one, by rendering one promise over a count
   * whose majority never comes back.
   */
  temporary_by_cell?: Record<string, string>;
  /**
   * Rank 1's own counts, so the temporary half of the bullet is checkable on
   * its own rather than only as part of `excluded` — which is the SUM of two
   * different rules (the structural bundle filter and K').
   *
   * 🔴 CERT-647: `temporary_excluded` counts the M1/R3 cohort ONLY — the rows
   * that actually re-enter. It previously carried the full R1+R2+R3+M1 union,
   * which made the field's own name false. `historical_excluded` is the
   * complement; the two sum to K''s per-cell total in `excluded_by_cell`, so
   * the bullet still adds up. Neither may be derived by subtracting one rule's
   * total from another's.
   */
  temporary_excluded?: number;
  temporary_excluded_markets?: number;
  historical_excluded?: number;
}

export async function fetchCalibration(): Promise<CalibrationData> {
  return apiFetch<CalibrationData>("/api/calibration");
}

export interface EvalsLadderGradeCount {
  graded: number;
  latest_at: string | null;
}

export interface EvalsLadderGradesResponse {
  daily_cards: EvalsLadderGradeCount;
  rodeo_cards: EvalsLadderGradeCount;
  groupings: EvalsLadderGradeCount;
}

export async function fetchEvalsLadderGrades(): Promise<EvalsLadderGradesResponse> {
  return apiFetch<EvalsLadderGradesResponse>("/api/evals/ladder-grades");
}

export interface EvalsSearchSummary {
  as_of: string;
  weighted_by: string;
  practice: {
    searches: number;
    graded: number;
    excluded?: number;
    total_weight: number;
    right_first: number;
    wrong_first: number;
    unclear: number;
    nothing_shown: number;
  };
  held_back: {
    searches: number;
    graded: number;
  };
}

export async function fetchEvalsSearch(): Promise<EvalsSearchSummary> {
  return apiFetch<EvalsSearchSummary>("/api/evals/search");
}

export interface EvalsGroupingsSummary {
  as_of: string;
  total: number;
  keep: number;
  kill: number;
  keep_rate: number;
}

export async function fetchEvalsGroupings(): Promise<EvalsGroupingsSummary> {
  return apiFetch<EvalsGroupingsSummary>("/api/evals/groupings");
}

export interface EvalsLiveSummaryWatcher {
  id: string;
  state: "red_reporting" | "red_stopped" | "closed_fixed";
  run_at: string;
  receipt?: { label: string; href: string } | null;
  issues?: number[];
  closed?: number[];
}

export interface EvalsLiveSummaryResponse {
  as_of: string;
  watchers?: {
    total: number;
    working: number;
    overdue: number;
    reporting?: number;
    stopped?: number;
    unknown?: number;
    execution_health?: {
      working: number;
      overdue: number;
      stopped: number;
      unknown: number;
    } | null;
    items?: EvalsLiveSummaryWatcher[];
  } | null;
  speed?: {
    seven_day?: {
      share_pct: number;
      over_two_sec: number;
      reads: number;
      max_day_share_pct: number;
      window_start: string;
      window_end: string;
    } | null;
    discover?: { share_pct: number } | null;
    search?: { share_pct: number } | null;
    related_markets?: { share_pct: number } | null;
  } | null;
  coverage?: {
    shown: number;
    listed: number;
    held: number;
    games: number;
    as_of?: string;
  } | null;
  card_quality?: {
    as_of?: string;
    writer?: { thumbs_up_pct: number | null; thumbs_up: number; ratings: number } | null;
    scheduled?: { thumbs_up_pct: number | null; thumbs_up: number; ratings: number } | null;
  } | null;
}

/**
 * Live operational snapshot for public `/evals` (#14082 / #14083).
 * Gracefully returns `null` when unavailable or unshipped so the page falls
 * back to its committed records without throwing or showing error alarms.
 */
export async function fetchEvalsLiveSummary(): Promise<EvalsLiveSummaryResponse | null> {
  try {
    const data = await apiFetch<EvalsLiveSummaryResponse>("/api/evals/live-summary");
    if (!data || typeof data.as_of !== "string" || !data.as_of.trim()) return null;
    return data;
  } catch {
    return null;
  }
}

/** L2-103 Item 2: a real sample of the outcomes inside one calibration bucket,
 *  so a skeptic can click any point and verify what it's made of. */
export interface CalibrationExample {
  market_name: string;
  outcome_name: string;
  price: number; // predicted probability, 0-1
  result: string; // "Yes" / "No" (settled outcome)
  settle_date: string | null;
  // #994: audit ids for futures sources; never rendered.
  market_id?: number;
  outcome_id?: number;
}

/** #994: how a futures sample was drawn. `published_generation_membership` is
 *  "unverified" because the rows are evaluated now while the chart can be an
 *  earlier published update (see lib/calibrationExamples.ts). */
export interface CalibrationExamplesSampling {
  basis?: string;
  scope?: string;
  cohort?: string;
  sampled_at?: string;
  published_generation_membership?: string;
}

export interface CalibrationExamplesResponse {
  source: string;
  bucket_idx: number;
  examples: CalibrationExample[];
  note?: string | null;
  sampling?: CalibrationExamplesSampling | null;
}

/**
 * #11527: how long the Accuracy page's drill-in waits for its examples, and
 * that it asks once.
 *
 * On `apiFetch`'s defaults (20 s an attempt, two retries, 1 s and 2 s between
 * them) a request that never answered left "Loading examples…" on screen for
 * 63 s before the panel's error line appeared. This one read gets its own
 * budget; the defaults stay as they are for every other caller.
 *
 * One attempt, not two shorter ones. The route has a slow path of its own — a
 * seed scan capped at 5 s before it falls back (`_EXAMPLES_SETTLED_SEED_CAP_S`,
 * `backend/app/routes/calibration.py`) — and a retry would cut that off partway
 * and start it again from nothing. The reader began this read with a tap and
 * the error line says "Try again", so their next tap is the retry. It also
 * means a 429 is not waited out here: it shows the error line at once.
 *
 * 12 s leaves room for the 2.5 s auth-token wait ahead of the fetch, so the
 * error line is up inside 15 s either way.
 */
export const CALIBRATION_EXAMPLES_TIMEOUT_MS = 12_000;
export const CALIBRATION_EXAMPLES_MAX_RETRIES = 0;

export async function fetchCalibrationExamples(
  source: string,
  bucketIdx: number,
  wellTraded: boolean,
): Promise<CalibrationExamplesResponse> {
  const params = new URLSearchParams({
    source,
    bucket: String(bucketIdx),
    well_traded: wellTraded ? "1" : "0",
  });
  return apiFetch<CalibrationExamplesResponse>(`/api/calibration/examples?${params.toString()}`, {
    timeoutMs: CALIBRATION_EXAMPLES_TIMEOUT_MS,
    maxRetries: CALIBRATION_EXAMPLES_MAX_RETRIES,
  });
}

export interface SourceCoverageSport {
  sport: string;
  total: number;
  betting: number;
  espn: number;
  stat_model: number;
  kalshi: number;
  polymarket: number;
  mlb: number;
}

export interface SourceAccuracy {
  source: string;
  observations: number;
  brier: number;
  brier_ci: number;
  mae: number;
  buckets: { idx: number; n: number; avg_prob: number; actual: number }[];
}

export interface PairwiseDisagreement {
  source_a: string;
  source_b: string;
  count: number;
  avg_divergence: number;
  a_closer_pct: number;
  by_phase: Record<string, { comparisons: number; a_closer_pct: number }>;
  by_sport: Record<string, { comparisons: number; a_closer_pct: number }>;
}

export interface CaseStudy {
  event_id: number;
  home_team: string;
  away_team: string;
  sport: string;
  score: string;
  home_won: boolean;
  max_divergence: number;
  date: string;
  series: Record<string, { t: string; p: number }[]>;
}

export interface SourceIntelligenceData {
  generated_at: string;
  coverage: {
    total_events: number;
    multi_source_events: number;
    by_source_count: { sources: number; events: number }[];
    by_sport: SourceCoverageSport[];
  };
  source_accuracy: SourceAccuracy[];
  disagreements: {
    total_comparisons: number;
    rate_5pp: number;
    rate_10pp: number;
    rate_20pp: number;
    by_sport: { sport: string; comparisons: number; rate_5pp: number }[];
    pairwise: PairwiseDisagreement[];
  };
  case_studies: CaseStudy[];
}

export async function fetchSourceIntelligence(): Promise<SourceIntelligenceData> {
  return apiFetch<SourceIntelligenceData>("/api/source-intelligence");
}

/**
 * Tournament hub — the US Open championship boards (UX-P131).
 *
 * Types live in `lib/tournament.ts` beside the pure presentation logic they
 * belong to; only the fetcher is here. An unregistered slug 404s by design —
 * there is no nearest-tournament fallback, because that is exactly how the US
 * Open lost its own page to Cincinnati once already (#1793).
 */
export async function fetchTournament(
  slug: string,
  /**
   * Which half of the payload (latency/135). Omitted means the whole thing, which is what every
   * caller outside the hub page still asks for.
   *
   * `HUB_SECTIONS_FIRST` is the 20 KB (gzipped) first screen — the chart, the day's card and the
   * meta around them; `HUB_SECTIONS_REST` is the grid and the finished list, 67 KB that render
   * nothing until a reader scrolls or taps. The page asks for them in that order and merges with
   * `mergeTournamentSections`.
   */
  sections?: string
): Promise<TournamentPayload> {
  const endpoint = hubBootPath(slug, sections);

  // LAT-P217 (staged loading, after LAT-P184). The document may already have this exact request in
  // flight — issued at HTML parse time, before a single chunk of the entry graph had executed. On
  // Slow 4G that is 1.8 s of dead time on the hub's critical path. Claim it rather than re-issuing it.
  //
  // The claim is gated on an exact URL match and the boot only fires for signed-out readers, so the
  // parked body is one this reader's own request would have produced byte-for-byte. Anything else — a
  // mismatch, a non-2xx, a rejected fetch, a boot that never settles — falls through to `apiFetch`,
  // which keeps its timeout, its retries and its typed errors.
  const booted = claimHubBoot(`${API_URL}${endpoint}`);
  if (booted?.response) {
    // Raced, not awaited: see HUB_BOOT_CLAIM_TIMEOUT_MS. A bare parked fetch has no timeout, and
    // during a #2724 spell awaiting it would strand the reader on a skeleton indefinitely.
    const TIMED_OUT = Symbol("hub-boot-timeout");
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const res = await Promise.race([
        booted.response,
        new Promise<typeof TIMED_OUT>((resolve) => {
          timer = setTimeout(() => resolve(TIMED_OUT), HUB_BOOT_CLAIM_TIMEOUT_MS);
        }),
      ]);
      if (res !== TIMED_OUT && res.ok) {
        return (await res.json()) as TournamentPayload;
      }
    } catch {
      /* boot fetch failed — the normal request below is the fallback */
    } finally {
      // `finally`, not a line after the race: a REJECTED boot skips straight to the catch, and a
      // timer left armed there keeps a 20 s handle alive for a request nobody is waiting on.
      if (timer) clearTimeout(timer);
    }
  }

  return apiFetch<TournamentPayload>(endpoint);
}

/* UX-P152: `fetchTournamentMatch` was DELETED here. The match page it fetched
 * is gone — a match is an ordinary event and renders on `/events/{id}`. Its
 * replacement is `fetchEventTournament` below, keyed on the event id rather
 * than on a tournament-private matchup key.
 */


/**
 * A standard event's tournament extensions — advancement and the match's other
 * questions (UX-P152).
 *
 * Returns `{tournament: null}` for almost every event, which is the ordinary
 * answer and not an error: the caller renders nothing and the endpoint answers
 * it in one indexed read.
 */
export async function fetchEventTournament(
  eventId: number
): Promise<EventTournamentResponse> {
  return apiFetch<EventTournamentResponse>(`/api/tournaments/by-event/${eventId}`);
}

export async function fetchPairedMetricsByCeremony(
  ceremony: string,
  signal?: AbortSignal,
): Promise<{ sets: import("@/lib/discover/visualForms").PairedMetricSet[]; count: number }> {
  return apiFetch(`/api/paired-metrics?ceremony=${encodeURIComponent(ceremony)}`, {
    signal,
    cache: "no-store",
  });
}

export async function fetchPairedMetricByMarket(
  marketId: number,
): Promise<{ set: import("@/lib/discover/visualForms").PairedMetricSet | null }> {
  return apiFetch(`/api/paired-metrics/by-market/${marketId}`);
}
