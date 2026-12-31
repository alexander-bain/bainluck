"""
Bain Luck API
Main FastAPI application entry point.
"""

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager, suppress
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
import sentry_sdk

# ---------------------------------------------------------------------------
# Structured JSON logging for production (Heroku)
# ---------------------------------------------------------------------------
if os.getenv("DYNO"):
    from pythonjsonlogger import jsonlogger

    _json_handler = logging.StreamHandler()
    _json_handler.setFormatter(jsonlogger.JsonFormatter(
        fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
        rename_fields={"asctime": "timestamp", "levelname": "level"},
    ))
    logging.root.handlers = [_json_handler]
    logging.root.setLevel(logging.INFO)

logger = logging.getLogger(__name__)

from app.routes import activitykit
from app.routes import devices
from app.routes import paired_metrics
from app.routes import metrickit
from app.routes import containers, events, search, event_stream, event_publications, market_stream, sports, health, futures, admin, admin_analytics, admin_backfill_linkage, admin_backfill_odds, admin_cu_labeling, admin_judgments, admin_llm_diagnosis, admin_source_health, admin_rate_limit, admin_speed_switch, admin_feed_config, admin_label_pass, admin_team_clusters, admin_cockpit, admin_file_issue, admin_cohort, admin_ranking_eval, admin_trial_manifests, taste_arena, auth, user, feed, feed_prices, market_moves, oscars, oscars_pool, golf, event, hub, march_madness, playoffs, tournaments, weather, economics, politics, entertainment, league_futures, predictions, og_image, teams, prop_families, feedback, calibration, evals, evals_ladder, source_intelligence, notifications, challenges, unsubscribe, telemetry, guess, guess_quality, guess_showdown, guess_sync, funnel, guess_funnel, guess_first_day
from app.routes import probability_radar
from app.routes import guess_bots, guess_crowd, guess_versions
from app.routes import guess_ad_openers
from app.routes import guess_live_pulse
from app.services.database import init_db
from app.utils import event_hubs, event_relations

# Bind once here so routes and collection readers need no dependency on the
# proposer or the Kit renderer. This does not enable publication.
event_relations.hub_reader = event_hubs

# Initialize Sentry error tracking
# Set SENTRY_DSN env var in Heroku to enable
sentry_dsn = os.getenv("SENTRY_DSN")
if sentry_dsn:
    # #1501: the filter that used to live inline here now lives in
    # app/utils/sentry_filter.py, so the CELERY WORKERS get the same policy.
    # Workers boot from app.tasks.celery_app and never import this module, which
    # is why every top quota burner was worker-side and completely unfiltered.
    # The inline version also matched "WorkerLost" (billiard's class is
    # WorkerLostError), omitted SoftTimeLimitExceeded entirely, and tested
    # `"redis" in str(exc)` against a message that only ever names the EC2
    # endpoint — so it dropped almost nothing even in the web dyno.
    from app.utils.sentry_filter import (
        build_before_send,
        redact_breadcrumb,
        redact_transaction,
    )

    _before_send = build_before_send()

    sentry_sdk.init(
        dsn=sentry_dsn,
        environment=os.getenv("SENTRY_ENVIRONMENT", "production"),
        release=os.getenv("HEROKU_SLUG_COMMIT"),
        traces_sample_rate=0.1,
        profiles_sample_rate=0.1,
        send_default_pii=False,
        # Where a person's sign-in would be kept: see "What a person signs in
        # with" in app/utils/sentry_filter.py.
        include_local_variables=False,
        max_request_body_size="never",
        before_send=_before_send,
        before_send_transaction=redact_transaction,
        before_breadcrumb=redact_breadcrumb,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle startup and shutdown events."""
    # Startup
    await init_db()
    # #1917 (LAT-P070): attach the per-statement DB timer to the request path's
    # engine. Installed HERE and not in app.services.database, deliberately: the
    # listener is what makes `db_ms` real, and installing it at engine-creation
    # time would attach it inside every Celery worker too, where there is no
    # request and therefore nothing to attribute. Idempotent — a double call
    # returns False rather than double-counting every query in the fleet.
    try:
        from app.services.database import engine as _request_engine
        from app.utils.request_timing import install_request_db_timer

        install_request_db_timer(_request_engine)
    except Exception:  # pragma: no cover - never block startup on instrumentation
        logger.debug("request DB timer install skipped", exc_info=True)
    # Queue 271 / #1197: warm the process-shared async Redis client so the feed +
    # calibration request paths reuse ONE pool instead of constructing/closing a
    # pool per request (the churn that amplifies the Heroku Redis TLS flakiness).
    try:
        from app.utils.request_cache import get_shared_async_redis

        await get_shared_async_redis()
    except Exception:  # pragma: no cover - never block startup on Redis
        logger.debug("shared async redis warm-up skipped", exc_info=True)
    # #12290: pre-warm process-local search/list lookup caches, sync Redis, and
    # background search-suggestions refresh before accepting requests on a new worker.
    try:
        from app.routes.events import (
            startup_cache_warm_enabled,
            warm_search_process_caches,
        )

        if startup_cache_warm_enabled():
            await warm_search_process_caches()
    except Exception:  # pragma: no cover - never block startup on cache warm-up
        logger.debug("startup search cache warm-up skipped", exc_info=True)
    from app.services.database import engine
    from app.services.onboarding_team_aliases import refresh_onboarding_venue_aliases
    from app.utils.team_futures_shared_cache import warm_open_fk_index_l1
    from app.utils.web_memory_obs import run_worker_memory_logger, web_memory_obs_enabled

    alias_refresh = asyncio.create_task(
        refresh_onboarding_venue_aliases(engine), name="onboarding-venue-aliases"
    )
    open_fk_warm = asyncio.create_task(
        warm_open_fk_index_l1(engine), name="team-futures-open-fk-warm"
    )
    bg_tasks = [alias_refresh, open_fk_warm]
    if web_memory_obs_enabled():
        bg_tasks.append(
            asyncio.create_task(
                run_worker_memory_logger(started_at=time.monotonic()),
                name="web-memory-obs",
            )
        )
    try:
        yield
    finally:
        for bg_task in bg_tasks:
            bg_task.cancel()
            with suppress(asyncio.CancelledError):
                await bg_task
        try:
            from app.utils.request_cache import close_shared_async_redis

            await close_shared_async_redis()
        except Exception:  # pragma: no cover - shutdown best-effort
            logger.debug("shared async redis close skipped", exc_info=True)


app = FastAPI(
    title="Bain Luck API",
    description="Convert sports betting odds into win probabilities",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS configuration
#
# Queue 302 (#1525 Shape C): CORSMiddleware MUST be the OUTERMOST middleware so
# that EVERY response — including short-circuit responses produced by inner
# middleware that never reach the route (a RateLimitMiddleware 429, an auth 401,
# an unhandled 500) — passes back out through the CORS send-wrapper and receives
# the `Access-Control-Allow-Origin` / `Access-Control-Expose-Headers` a browser
# needs. When CORS was added FIRST (innermost) a rate-limit 429 emitted OUTSIDE
# it carried no CORS headers, so the browser reported an opaque `ERR_FAILED`
# ("Failed to load feed") and JavaScript could not read the status or
# `Retry-After` (#1525 Shape C — distinct from Shape A client abort / Shape B
# RSC prefetch abort, which are client-owned). Outermost placement also means
# preflight OPTIONS are answered by CORS before RateLimitMiddleware runs, so a
# preflight no longer consumes the request's rate budget.
#
# Starlette applies middleware from LAST-added (outermost) to first-added
# (innermost), so the actual `add_middleware(CORSMiddleware, ...)` call lives
# below, AFTER every other middleware registration — see the CORS block near the
# end of this middleware section. The origin allowlist / regex / expose-headers
# used there are defined here.
allowed_origins = [
    "http://localhost:3000",  # Next.js dev
    "http://127.0.0.1:3000",
    "https://bainluck.com",
    "https://www.bainluck.com",
    # Vercel preview/production URLs
    "https://bainluck.vercel.app",
]

# Add production frontend URL from environment
frontend_url = os.getenv("FRONTEND_URL")
if frontend_url:
    allowed_origins.append(frontend_url)

# Allow all Vercel preview deployments
allowed_origin_regex = r"https://bainluck.*\.vercel\.app"


# ---------------------------------------------------------------------------
# Response compression (#1636) — registered FIRST so it is the INNERMOST
# middleware, i.e. closest to the routes.
#
# The API shipped no `Content-Encoding` at all: every JSON body went out raw.
# Measured on production 2026-08-31, `curl --compressed` against api.bainluck.com
# (the sandbox proxy was ruled out as the cause first — it passes Vercel's
# `content-encoding: gzip` through unchanged, so the absence was real, not an
# artefact of the reader):
#
#     /api/feed?limit=40       133,722 B  ->  17,965 B   (7.4x)
#     /api/calibration         449,180 B  ->  67,888 B   (6.6x)
#     /api/entertainment       101,698 B  ->  23,682 B   (4.3x)
#     /api/politics             41,463 B  ->   7,505 B   (5.5x)
#     /api/events/search        27,630 B  ->   4,385 B   (6.3x)
#
# INNERMOST is deliberate: LatencyMiddleware and `request_timing` then wrap the
# compression, so its cost lands in `X-Response-Time` and in the slow-event ring
# instead of hiding underneath them. CORS stays outermost and only adds headers,
# so a compressed body is unaffected by it.
#
# `compresslevel=6`, NOT Starlette's default of 9. Benchmarked on the real
# production payloads above rather than assumed — level 9 buys 3.5% smaller
# bodies for 118% more CPU, and the worst case is the one that matters:
# /api/calibration costs 3.99 ms at L6 versus 9.73 ms at L9 for 3,325 bytes.
# On a 2-worker dyno that CPU is contended; the bytes are not worth it.
#
# `minimum_size=1000`: below ~1 MTU a saved byte does not save a round trip, and
# #1636 explicitly asked that the ~844 B scheduled-game payloads stay raw.
# Starlette's own default (500) would have compressed them.
#
# Starlette's GZipMiddleware already excludes `text/event-stream`, skips bodies
# that arrive with a `Content-Encoding` set, skips `http.response.pathsend`, and
# adds `Vary: Accept-Encoding` on BOTH the gzip and the identity path. The two
# StreamingResponse call sites in the tree (`routes/admin_judgments.py`) are CSV
# attachment downloads, not SSE, and stream through it correctly.
# ---------------------------------------------------------------------------
from starlette.middleware.gzip import GZipMiddleware  # noqa: E402

RESPONSE_GZIP_MINIMUM_SIZE = 1000
RESPONSE_GZIP_COMPRESSLEVEL = 6

app.add_middleware(
    GZipMiddleware,
    minimum_size=RESPONSE_GZIP_MINIMUM_SIZE,
    compresslevel=RESPONSE_GZIP_COMPRESSLEVEL,
)


# ---------------------------------------------------------------------------
# Rate limiting (limits library + Redis)
# ---------------------------------------------------------------------------
from app.utils.rate_limit import RateLimitMiddleware
from app.middleware.latency import LatencyMiddleware

app.add_middleware(RateLimitMiddleware)
app.add_middleware(LatencyMiddleware)


# C30 / Queue #264: cache-isolation policy (CACHE_RULES + the identity-aware
# rewrite) lives in app.utils.http_cache_policy so the middleware and the
# two-principal contract tests share one decision. Re-exported here for any
# caller/test that imports it from app.main.
from app.utils.http_cache_policy import CACHE_RULES, apply_cache_policy  # noqa: E402,F401
from app.utils.latency_stats import sanitize_user_agent  # noqa: E402


@app.middleware("http")
async def request_timing(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())[:8]
    request.state.request_id = request_id
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time"] = f"{duration_ms:.0f}ms"
    if duration_ms > 1000 and "/admin" not in request.url.path:
        ua = sanitize_user_agent(request.headers.get("user-agent")) or "-"
        logger.warning(
            "SLOW %s %s [%s] %dms ua=%s",
            request.method,
            request.url.path,
            request_id,
            duration_ms,
            ua,
        )
    elif duration_ms > 500 and "/admin" not in request.url.path:
        ua = sanitize_user_agent(request.headers.get("user-agent")) or "-"
        logger.info(
            "MODERATE %s %s [%s] %dms ua=%s",
            request.method,
            request.url.path,
            request_id,
            duration_ms,
            ua,
        )

    # Authentication and identity ALWAYS win over latency caching. Protected /
    # personalized / identity-bearing responses become private+no-store; route
    # directives are preserved; anonymous public routes keep their TTLs.
    apply_cache_policy(request, response)
    return response


# ---------------------------------------------------------------------------
# CORS (registered LAST so it is the OUTERMOST middleware) — see the CORS
# configuration comment near the top of this section for why. This wraps
# RateLimitMiddleware, LatencyMiddleware, and request_timing so that every
# response, including an inner-middleware short-circuit like a 429, is CORS-valid
# for allowed origins (#1525 Shape C / Queue 302). Disallowed / missing /
# malformed origins are still NOT reflected — CORSMiddleware's own allowlist +
# regex are unchanged; credentials/origin-reflection rules are unchanged.
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=allowed_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # LAT-P175 (#2431): CHOSEN, not inherited. Omitting `max_age` takes
    # Starlette's default of 600 s, which nobody picked — and the Discover feed
    # request carries `x-session-id` (a non-simple header, `lib/api.ts`), so it
    # is preflighted `bainluck.com` → `api.bainluck.com`. Any load more than ten
    # minutes after the previous one re-pays a full round trip, measured at
    # 215-252 ms on production, BEFORE the feed GET is allowed to start.
    #
    # 7200 is Chrome's hard cap on preflight-cache lifetime; a larger number is
    # silently clamped there, so it is the largest value that is honest about
    # what the browser will actually do. Firefox honours up to 86400 and Safari
    # caps at 600, so this helps Chrome and Firefox and is a no-op on Safari.
    #
    # 🔴 ITS HONEST LIMIT: this does NOT fix the next-morning cold load. That
    # visit is far outside any preflight cache and re-pays the round trip
    # regardless. This buys the within-session and same-afternoon return only;
    # the measured Priority 2 residual is #2143, not this.
    max_age=7200,
    # L2-189: expose feed timing/cache headers so the browser can read them
    # cross-origin (bainluck.com → api.bainluck.com). CORS hides any
    # non-safelisted response header unless it is listed here; these are set
    # per-request by routes/feed.py (_set_feed_timing_header /
    # _set_feed_cache_status / _finalize_feed_response) and power browser-visible
    # latency telemetry.
    # Queue 275/277 (#1475): X-Feed-Stages / X-Feed-Counts / X-Feed-Count-Scope /
    # X-Feed-Singleflight are the identity-free stage/coverage/scope/singleflight
    # diagnostics emitted on EVERY feed return path; expose them so a browser
    # field debugger can read all feed/request headers cross-origin.
    # Queue 281 (#1475): X-Feed-Golf-Provenance is the one bounded, allowlisted
    # golf-base publisher signal (fresh/last_good/inline/unavailable) — identity-
    # free, so Ops can positively verify the shared golf base cross-origin.
    expose_headers=[
        "X-Response-Time",
        "X-Request-ID",
        "X-Feed-Elapsed-Ms",
        "X-Feed-Cache",
        "X-Feed-Stages",
        "X-Feed-Counts",
        "X-Feed-Count-Scope",
        "X-Feed-Singleflight",
        "X-Feed-Golf-Provenance",
    ],
)


# #5952 — the admin account session. Every router that carries an admin route
# mounts this dependency, which resolves the signed-in Google account to an
# allowlisted admin identity once per request and leaves it on `request.state`
# for the synchronous `_check_admin_secret` gate to read. Without it that gate
# has no way to reach Firebase or the database, and the ~390 admin routes can
# only ever accept the machine token. It authorizes nothing by itself and never
# raises; `test_admin_account_auth_5952.py` asserts every admin route has it.
from app.routes.admin_utils import admin_account_identity  # noqa: E402

ADMIN_ROUTER_DEPENDENCIES = [Depends(admin_account_identity)]

# Include routers
app.include_router(health.router, tags=["Health"])
app.include_router(sports.router, prefix="/api/sports", tags=["Sports"])
# The Search routes (routes/search.py) keep their /api/events addresses. Mounted before
# the events router so /search can never be read as its /{event_id}.
app.include_router(search.router, prefix="/api/events", tags=["Events"])
app.include_router(events.router, prefix="/api/events", tags=["Events"])
# live/034 — SSE live push. Same `/api/events` prefix as the REST reader so a
# client builds one base URL, not two.
app.include_router(event_stream.router, prefix="/api/events", tags=["Events Live Stream"])
# #4974 — stored probability checkpoints for the finished-game chart. Same
# `/api/events` prefix as `/history`; read-only.
app.include_router(event_publications.router, prefix="/api/events", tags=["Events Publications"])
app.include_router(market_stream.router, prefix="/api/markets", tags=["Market Quote Stream"])
app.include_router(futures.router, prefix="/api/futures", tags=["Futures"])
app.include_router(admin.router, prefix="/api/admin", tags=["Admin"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_analytics.router, prefix="/api/admin", tags=["Admin Analytics"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_backfill_linkage.router, prefix="/api", tags=["Admin Linkage"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_backfill_odds.router, prefix="/api", tags=["Admin Sparsity"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_judgments.router, prefix="/api", tags=["Admin Judgments"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_llm_diagnosis.router, prefix="/api", tags=["Admin LLM"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_source_health.router, prefix="/api", tags=["Admin Source Health"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_rate_limit.router, prefix="/api", tags=["Admin Rate Limit"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_speed_switch.router, prefix="/api", tags=["Admin Speed Switch"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_feed_config.router, prefix="/api/admin", tags=["Admin Feed Config"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_label_pass.router, prefix="/api/admin", tags=["Admin Label Pass"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_cu_labeling.router, prefix="/api/admin", tags=["Admin CU Labeling"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_team_clusters.router, prefix="/api/admin", tags=["Admin Team Clusters"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_cockpit.router, prefix="/api", tags=["Admin Cockpit"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_file_issue.router, prefix="/api", tags=["Admin File Issue"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_cohort.router, prefix="/api", tags=["Admin Cohort"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_ranking_eval.router, prefix="/api", tags=["Admin Ranking Eval"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(admin_trial_manifests.router, prefix="/api", tags=["Admin Trial Manifests"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(taste_arena.router, prefix="/api/admin", tags=["Taste Arena"], dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(auth.router, prefix="/api/auth", tags=["Auth"])
app.include_router(user.router, prefix="/api/me", tags=["User"])
app.include_router(user.shared_router, prefix="/api/shared", tags=["Shared"])
app.include_router(feed.router, prefix="/api/feed", tags=["Feed"])
app.include_router(feed_prices.router, prefix="/api/feed", tags=["Feed"])
app.include_router(market_moves.router, prefix="/api/market-moves", tags=["Market Moves"])
app.include_router(oscars.router, prefix="/api/oscars", tags=["Oscars"])
app.include_router(oscars_pool.router, prefix="/api/oscars", tags=["Oscars Pool"])
app.include_router(golf.router, prefix="/api/golf", tags=["Golf"])
app.include_router(event.router, prefix="/api/event", tags=["Event Concept"])
app.include_router(hub.router, prefix="/api/hub", tags=["Competition Hub"])
# #2927 Phase 4. Behind CONTAINERS_READ_ENABLED (default off) — the route
# serves 404 until a container is actually assembled, so a half-assembled
# hub can never be reached. Mounted in BOTH main.py and routes/__init__.py,
# because a router mounted in only one of them is invisible (gotcha #2).
app.include_router(containers.router, prefix="/api/containers", tags=["Containers"])
app.include_router(march_madness.router, prefix="/api/march-madness", tags=["March Madness"])
app.include_router(playoffs.router, prefix="/api/playoffs", tags=["Playoffs"])
app.include_router(tournaments.router, prefix="/api/tournaments", tags=["Tournaments"])
app.include_router(weather.router, prefix="/api/weather", tags=["Weather"])
app.include_router(economics.router, prefix="/api/economics", tags=["Economics"])
app.include_router(politics.router, prefix="/api/politics", tags=["Politics"])
app.include_router(entertainment.router, prefix="/api/entertainment", tags=["Entertainment"])
app.include_router(paired_metrics.router, prefix="/api", tags=["Paired Metrics"])
app.include_router(league_futures.router, prefix="/api/leagues", tags=["Leagues"])
app.include_router(teams.router, prefix="/api/teams", tags=["Teams"])
app.include_router(prop_families.router, prefix="/api/teams", tags=["Prop Families"])
app.include_router(calibration.router, prefix="/api", tags=["Calibration"])
app.include_router(evals.router, prefix="/api", tags=["Evals"])
app.include_router(evals_ladder.router, prefix="/api", tags=["Evals"])
app.include_router(source_intelligence.router, prefix="/api", tags=["Source Intelligence"])
app.include_router(predictions.router)
app.include_router(feedback.router)
app.include_router(telemetry.router)
app.include_router(metrickit.router)
app.include_router(guess.router)
app.include_router(guess_sync.router)
app.include_router(guess_quality.router)
app.include_router(guess_showdown.router)
app.include_router(probability_radar.router)
app.include_router(guess_versions.router)
app.include_router(guess_crowd.router)
app.include_router(guess_bots.router)
app.include_router(guess_ad_openers.router)
app.include_router(guess_live_pulse.router)
app.include_router(funnel.router)
app.include_router(funnel.admin_router, dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(guess_funnel.router)
app.include_router(guess_first_day.router)
app.include_router(guess_funnel.admin_router, dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(notifications.router, dependencies=ADMIN_ROUTER_DEPENDENCIES)
app.include_router(activitykit.router)
app.include_router(devices.router)
app.include_router(challenges.router, prefix="/api/challenges", tags=["Challenges"])
app.include_router(unsubscribe.router)
app.include_router(og_image.router)


@app.get("/")
async def root():
    """Root endpoint."""
    return {
        "name": "Bain Luck API",
        "version": "0.1.0",
        "docs": "/docs",
    }


@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    """Disallow crawlers on the API origin (#13350)."""
    return PlainTextResponse(
        "User-agent: *\nDisallow: /\n",
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )
