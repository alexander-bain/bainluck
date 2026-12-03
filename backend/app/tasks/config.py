"""
Shared constants and configuration for Celery tasks.
"""

from app.utils.sport_keys import ESPN_SPORT_MAPPING, STATPAL_SPORT_MAPPING, STATPAL_PBP_SPORTS  # noqa: F401 — re-exported


def socket_keepalive_options() -> dict:
    """#1197: explicit TCP keepalive timers for every Redis connection.

    ``socket_keepalive=True`` alone (the #233 keepalive fix) enables keepalive but
    leaves the OS-default idle timer — ~2h on Linux — which is FAR longer than
    Heroku Redis's idle-reap window, so a pooled connection still gets silently
    reaped and dies on its next reuse with a TLS ``[SSL: UNEXPECTED_EOF]`` handshake
    error (the ~294/24h churn #233's keepalive did not move). These timers make the
    kernel probe the connection after 60s idle (then every 15s ×4) so it stays alive
    well inside the reap window, cutting the reconnect frequency the handshake EOFs
    ride on.

    Only includes options that exist on the running platform — Linux (Heroku) has
    ``TCP_KEEPIDLE``/``TCP_KEEPINTVL``/``TCP_KEEPCNT``; macOS CI hosts do not — so a
    dev/test import never breaks. Returns ``{}`` on platforms with none available
    (redis-py then falls back to plain ``socket_keepalive=True``).
    """
    import socket

    opts: dict = {}
    for name, value in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 15), ("TCP_KEEPCNT", 4)):
        const = getattr(socket, name, None)
        if const is not None:
            opts[const] = value
    return opts

# Adaptive polling state keys in Redis
POLL_STATE_KEY = "bainluck:poll_state"
LAST_ODDS_HASH_KEY = "bainluck:last_odds_hash"

# Polling intervals (in seconds)
# Tiered approach based on game proximity (optimized for 5M calls/month)

#: How often the beat delivers `app.tasks.poll_all_odds`. **A HARD FLOOR ON EVERY
#: INTERVAL BELOW IT**: no gate value, however small, can produce more than one
#: poll per delivery, so the fastest cadence this system can express is one
#: delivery. `test_live_cadence_lat_p159.py` asserts this equals the live beat
#: schedule entry, so the two cannot drift (#2236's discipline).
ODDS_POLL_BEAT_SECONDS = 30

#: 🔴 A GATE OF 32 s AGAINST A 30 s BEAT POLLS EVERY 60 s, NOT EVERY 32 (LAT-P159).
#: This constant said 32 and carried the comment "the main use case!", and the
#: system has never once polled a live game at 32 s. `should_poll_now()` gates on
#: `elapsed >= LIVE_POLL_INTERVAL`, so with a 30 s beat two consecutive deliveries
#: can never both pass and the real cadence is the beat rounded UP to 60 s.
#: Measured on production 2026-08-31, from two independent surfaces:
#:
#:     beat delivers the task    every  30.1 s  (223 deliveries / 6,710 s)
#:     the task actually RUNS    every  60.0 s  (median of 49 consecutive gaps)
#:                               every  64.9 s  (1,331 terminals / 24 h)
#:
#: Half of every delivery was discarded, and the reason was two seconds. So the
#: gate is set BELOW the beat, with room for the pass's own duration (measured
#: p50 4.1 s / p95 15.1 s): "live" means "every delivery the beat gives us".
#:
#: ⚠️ THIS WAS OBSERVED IN AUGUST AND FILED AS A DESIGN. LAT-P039 (#1609/#1716)
#: measured the same 32-against-30 relationship on 2026-08-11 and taught the
#: adherence surface to expect it — see `redis_state.record_task_delivery` and
#: `utils/schedule_adherence`. That was right about the INSTRUMENT (a self-gated
#: decline is not a missed beat) and it stopped there. Explaining an anomaly is
#: not deciding it is correct, and an instrument taught to expect a symptom makes
#: the defect permanently invisible.

#: The p95 of the odds pass itself, measured on production 2026-08-31 over the 50
#: most recent runs (p50 4.1 s, p90 9.4 s, p95 15.1 s), rounded UP to whole
#: seconds. It is load-bearing: `update_poll_state` stamps the clock when the pass
#: FINISHES, so a pass eats its own duration out of the next delivery's elapsed
#: budget. Re-measuring this re-derives the gate below instead of leaving two
#: literals to drift apart (#2236).
SLOWEST_MEASURED_ODDS_PASS_SECONDS = 16

#: 🔴 AND THE GATE IS MET WITH ROOM, NOT EXACTLY (CERT-515, this lane, two cycles
#: ago: "a cycle that closes exactly as the mirror expires has covered nothing").
#: The first draft of this queue set the gate to `ODDS_POLL_BEAT_SECONDS // 2` =
#: 15, which leaves 30 - 15.1 = **14.9 s** for a p95 pass — one tenth of a second
#: on the wrong side of the bound, i.e. the same defect being repaired on the
#: branch next door, written again by the same author in the same session. This
#: file's own guard caught it. Four seconds of margin over the measured p95.
LIVE_POLL_MARGIN_SECONDS = 4

#: 30 - 16 - 4 = 10. Every term is measured or declared above; none is a literal
#: chosen to make the arithmetic come out.
LIVE_POLL_INTERVAL = (
    ODDS_POLL_BEAT_SECONDS - SLOWEST_MEASURED_ODDS_PASS_SECONDS - LIVE_POLL_MARGIN_SECONDS
)
# Fable 3:33 PM Nov 16 2026 (direction 215, "use the plan we already pay for"):
# 921,709 of 5,000,000 credits used ~17 days into the cycle, about 1.6M a month.
# Pregame calls are the cheap ones (one bulk call per sport costs markets x
# regions, whatever the number of games), so they get faster first:
#   soon  (0-2 h, the code's window) 300 s -> 120 s  (tier 2: 4 min, tier 3: 8 min)
#   later (2-6 h)                   3600 s -> 300 s  (tier 2: 10 min, tier 3: 20 min)
# The quota guard is unchanged: LIVE_ONLY under 50K left, FULL_STOP under 20K.
SOON_POLL_INTERVAL = 120      # 2 minutes for games starting in 0-2 hours (was 300)
LATER_POLL_INTERVAL = 300     # 5 minutes for games starting in 2-6 hours (was 3600)

# Adaptive polling thresholds (for when odds aren't changing)
# When odds stay the same, gradually slow down to conserve API calls
FAST_POLL_INTERVAL = 60       # 1 minute when data is changing
MEDIUM_POLL_INTERVAL = 300    # 5 minutes after unchanged polls
SLOW_POLL_INTERVAL = 600      # 10 minutes after many unchanged polls

# Thresholds for slowing down
MEDIUM_THRESHOLD = 5   # Slow to medium after this many unchanged polls (softened from 3)
SLOW_THRESHOLD = 10    # Slow to slow after this many unchanged polls (softened from 6)

# Sport-specific max durations (in hours) for staleness detection
# Used to infer when a single-day match has likely ended if odds go stale
SPORT_MAX_DURATIONS = {
    # Tennis can go very long, especially Grand Slam 5-setters
    "tennis": 6.0,
    # Most team sports are 2-4 hours
    "basketball": 3.5,
    "baseball": 5.0,  # Extra innings possible
    "americanfootball": 4.5,
    "icehockey": 3.5,
    "mma": 4.0,  # Full card duration
    "boxing": 3.0,
    "golf": 8.0,  # Round can be long
    "lacrosse": 3.0,
    # Default for unknown sports
    "default": 4.0,
}

# Multi-day formats checked alongside SPORT_MAX_DURATIONS by backend staleness/odds
# guards without stretching the 12h single-day UI countdown ceiling (#6381, #14178).
MULTIDAY_SPORT_MAX_DURATIONS = {
    "cricket_test_match": 120.0,  # 5-day Test match (#14178)
}

# Staleness thresholds for marking events as "closed"
ODDS_STALE_MINUTES = 30  # Minutes without odds update to consider stale
MIN_HOURS_BEFORE_STALENESS_CHECK = 1.5  # Don't check staleness until match has been live this long

# Discovery intervals by league tier (in seconds)
# Tier 1 (NBA, NFL, etc.) gets polled most frequently; tier 4 (minor leagues) least.
# The beat schedule fires discover_events every 15 min, but per-sport Redis gating
# inside the task skips sports that were polled too recently for their tier.
DISCOVER_TIER1_INTERVAL = 900    # 15 min — reverted from 1800 (March emergency conservation)
DISCOVER_TIER2_INTERVAL = 1800   # 30 min — reverted from 3600 (March emergency conservation)
# Nov 16 2026 (direction 215): tiers 3-4 2 h / 4 h -> 30 min, i.e. every run of
# the 30-minute discover beat, so no game beyond 6 h waits hours for a price.
DISCOVER_TIER3_INTERVAL = 1800   # 30 min (was 7200)
DISCOVER_TIER4_INTERVAL = 1800   # 30 min (was 14400)

# Futures poll less frequently since they change slowly
FUTURES_POLL_INTERVAL = 3600  # 1 hour default

# ---------------------------------------------------------------------------
# Sport polling tiers — controls frequency AND region coverage per sport
# ---------------------------------------------------------------------------
# Tier 1: Core US sports — default intervals, us+us2 regions for live/soon
# Tier 2: Secondary — 2x slower intervals, us region only
# Tier 3: Long tail — 4x slower intervals, us region only (default for unlisted)
SPORT_POLLING_TIERS: dict[str, int] = {
    # Tier 1 — core
    "basketball_nba": 1,
    "basketball_ncaab": 1,
    "icehockey_nhl": 1,
    "baseball_mlb": 1,
    "americanfootball_nfl": 1,
    # Tier 2 — secondary
    "basketball_wnba": 2,
    "americanfootball_ncaaf": 2,
    "soccer_epl": 2,
    "soccer_usa_mls": 2,
    "soccer_uefa_champs_league": 2,
    "mma_mixed_martial_arts": 2,
}

# Per-sport region overrides (temporary or permanent).
# When set, overrides the default tier-based region selection for live/soon polls.
SPORT_REGION_OVERRIDES: dict[str, str] = {}  # Cleared — MLB restored to us+us2 (was demoted March-May 2026)

# Per-sport minimum poll intervals (seconds). Applied as a floor AFTER tier
# multipliers and adaptive slowdown. Useful for high-event-count sports where
# even Tier 3 defaults are too aggressive.
SPORT_MIN_POLL_INTERVALS: dict[str, int] = {
    "aussierules_afl": 600,  # 10 minutes
}
SPORT_POLLING_DEFAULT_TIER = 3

# Interval multipliers: applied to base poll_interval (live/soon/later)
SPORT_TIER_MULTIPLIERS: dict[int, int] = {
    1: 1,    # default intervals  (live=32s, soon=5m, later=1h)
    2: 2,    # 2x slower          (live=64s, soon=10m, later=2h)
    3: 4,    # 4x slower          (live=128s, soon=20m, later=4h)
}

# StatPal polling intervals
STATPAL_SCHEDULE_POLL_INTERVAL = 3600      # 1 hour — fixture/schedule sync
STATPAL_INJURY_POLL_INTERVAL = 900         # 15 min — injury reports
STATPAL_LIVE_PLAY_POLL_INTERVAL = 60       # 1 min — play-by-play for live games
