"""
ESPN API client for fetching team data, live scores, and win probabilities.

Uses ESPN's undocumented public API endpoints.
These endpoints are used by many applications but are not officially supported,
so they may change without notice. We implement conservative rate limiting and
graceful fallbacks.

TWO CONTRACTS THIS MODULE NOW HOLDS (lane1/045, Alex ruling 2026-09-01):

1. **We do not name ourselves to ESPN.** ESPN began refusing the
   ``User-Agent: BainLuck/1.0`` this client used to send. Measured 2026-09-01
   21:4x PDT against ``soccer/bra.1/scoreboard``::

       User-Agent: BainLuck/1.0        -> 403
       User-Agent: Mozilla/5.0         -> 403
       (User-Agent header removed)     -> 403
       (httpx default, python-httpx/x) -> 200

   So the client sends the httpx default UA and, on a 403, retries ONCE with
   the User-Agent header removed entirely. The no-UA retry is a belt, not the
   fix — it measured 403 on the day it was written (the earlier Q506 reading of
   200 did not reproduce) and is kept because it costs one request on a path
   that is already failing, and because it is the ruling's letter.

2. **An empty list never means "the request failed"** (gotcha #53). ``_get``
   raises :class:`ESPNAuthorityDark` on a transport failure or any non-2xx that
   is not a 404; every public fetch converts that to ``None``. ``[]``/``{}``
   now means only "ESPN answered, and there is nothing there". A caller that
   receives ``None`` must keep the last known state and must NOT infer or
   fabricate — an authority that did not answer has not said anything.

   Consecutive darkness is counted in module state and, past
   :data:`AUTHORITY_DARK_THRESHOLD`, logged ONCE at ERROR so it reaches Sentry.
   The 403 above went unnoticed for an unknown period precisely because ``[]``
   was silent.
"""

import asyncio
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
import httpx

logger = logging.getLogger(__name__)

# Base URLs for ESPN API
ESPN_API_BASE = "https://site.api.espn.com/apis/site/v2/sports"
ESPN_CORE_API = "https://sports.core.api.espn.com/v2/sports"
#: #12824: the predictor request's pinned language and region (ESPN's own `$ref`).
PREDICTOR_PIN = "lang=en&region=us"
# #10103: sports whose box scores keep each athlete's ESPN id, team and picture
# (`box_score_data.player_identities`). Widen this only together with a reader.
# #10237: MLB's reader is the After props read (`prop_expectation_actual`), which
# refuses any name the identity list does not make unique.
BOX_SCORE_IDENTITY_SPORTS = frozenset({"americanfootball_nfl", "baseball_mlb"})
# Standings live on the `apis/v2` host, NOT under `apis/site/v2`. Its own
# constant because the wrong one does not fail: measured 2026-09-21,
# `apis/site/v2/sports/baseball/mlb/standings` answers **200** with the body
# `{"fullViewLink": {...}}` — no entries, no error. `_get` returns that dict,
# it is truthy, the parser finds nothing and reports `{}`, which reads as
# "ESPN says nobody has clinched" and disables this authority silently and
# permanently (gotcha #53: an empty 200 is a response shape, not an absence).
# So nobody tidies the one URL that differs into the shared base.
ESPN_STANDINGS_BASE = "https://site.api.espn.com/apis/v2/sports"

# THE UNDATED COLLEGE BOARD IS ESPN'S FEATURED SLICE, NOT THE SLATE (#8682).
# `GET football/college-football/scoreboard` with no query answers the games
# ESPN chooses to feature — measured 2026-09-25 18:5xZ: **18** events, none of
# them `USA @ UK` or `CONN @ M-OH`. `?groups=80` (ESPN's FBS group) answers the
# whole FBS week, **71** events, Thu–Sat. #5697 measured the same slice from
# the live side and widened the live pass per event by DATE; the scheduled
# (pre-game) pass has no event day to widen by, because it walks every
# scheduled row, so it asks for the full group instead.
#
# Keyed by our sport key; the value is ESPN's `groups` id. Read by the
# pre-game pass, dated live-widening (`_fetch_dated_board`),
# `_fetch_scheduled_dated`, both straggler passes (`_ask_boards_by_espn_id` and
# `_settle_deep_authority_stragglers`), and `_backfill_espn_ids`. The live pass's
# undated creation board (`espn_data` handed to
# `create_events_from_unmatched_espn`) stays unchanged (#8682, #14108).
#
# #13241 / #13229: college basketball has the exact same featured-slice trap.
# Measured 2026-11-20 against ESPN's live scoreboard: the undated board returns
# 6 men's / 5 women's featured games, whereas `?groups=50` (ESPN's Division I
# group) returns the full 59 men's / 41 women's D-I slate. Without `groups=50`,
# non-featured college basketball teams' `Team.current_record` went stale from
# the prior season and were refused on game pages.
ESPN_FULL_SLATE_GROUPS: dict[str, str] = {
    "americanfootball_ncaaf": "80",
    "basketball_ncaab": "50",
    "basketball_wncaab": "50",
}

# Mapping from our sport keys to ESPN sport/league paths
from app.utils.sport_keys import (  # noqa: E402
    ESPN_GROUP_SCOPED_BOARDS,
    SPORT_LEAGUE_MAP,
)
from app.utils.postseason_series import (  # noqa: E402
    PlayoffSeries,
    parse_playoff_series,
)

#: Which identity served a request. Recorded and logged on change so an
#: operator can see, without a repro, whether we are on the primary path.
PATH_DEFAULT_UA = "default_ua"      # httpx's own User-Agent
PATH_NO_UA = "no_ua"                # User-Agent header removed entirely

#: Consecutive unanswered ESPN requests before the darkness is announced at
#: ERROR. One announcement per dark spell, not one per request.
AUTHORITY_DARK_THRESHOLD = 10


class ESPNAuthorityDark(RuntimeError):
    """ESPN did not answer.

    Raised for a transport failure or any non-2xx that is not a 404. NOT raised
    for "the resource does not exist" (404) and never for an honestly empty
    payload — those are answers. Public methods convert this to ``None`` so a
    caller can tell "ESPN says there are no games" (``[]``) from "ESPN did not
    answer" (``None``).
    """

    def __init__(self, url: str, status: Optional[int] = None, error: Optional[str] = None):
        self.url = url
        self.status = status
        self.error = error
        detail = f"HTTP {status}" if status is not None else (error or "transport failure")
        super().__init__(f"ESPN authority dark ({detail}) for {url}")


@dataclass
class _AuthorityState:
    """Module-level health of the ESPN authority. Process-local by design.

    Not persisted: the question it answers is "is this worker getting answers
    from ESPN right now", and a counter that survives a dyno restart would
    answer a different, staler question.
    """

    consecutive_failures: int = 0
    total_failures: int = 0
    total_answers: int = 0
    announced: bool = False
    dark_since: Optional[str] = None
    last_status: Optional[int] = None
    last_error: Optional[str] = None
    last_url: Optional[str] = None
    served_path: Optional[str] = None
    served_counts: dict[str, int] = field(default_factory=dict)


_AUTHORITY = _AuthorityState()


def espn_authority_state() -> dict:
    """Readable snapshot of ESPN's answering health (admin/tests/reports)."""
    return {
        "consecutive_failures": _AUTHORITY.consecutive_failures,
        "total_failures": _AUTHORITY.total_failures,
        "total_answers": _AUTHORITY.total_answers,
        "is_dark": _AUTHORITY.consecutive_failures >= AUTHORITY_DARK_THRESHOLD,
        "dark_since": _AUTHORITY.dark_since,
        "last_status": _AUTHORITY.last_status,
        "last_error": _AUTHORITY.last_error,
        "last_url": _AUTHORITY.last_url,
        "served_path": _AUTHORITY.served_path,
        "served_counts": dict(_AUTHORITY.served_counts),
    }


def reset_espn_authority_state() -> None:
    """Reset the counter. For tests and for an operator-triggered re-probe."""
    global _AUTHORITY
    _AUTHORITY = _AuthorityState()


def _record_espn_answered(path: str) -> None:
    """ESPN answered — including with a 404, which is an answer, not darkness."""
    was_dark = _AUTHORITY.consecutive_failures >= AUTHORITY_DARK_THRESHOLD
    _AUTHORITY.consecutive_failures = 0
    _AUTHORITY.total_answers += 1
    _AUTHORITY.dark_since = None
    _AUTHORITY.announced = False
    _AUTHORITY.served_counts[path] = _AUTHORITY.served_counts.get(path, 0) + 1
    if _AUTHORITY.served_path != path:
        # Which path served is logged on CHANGE, not per request: ESPN is polled
        # thousands of times a day and a per-request line would be noise.
        logger.info("ESPN API now being served on the %s path", path)
        _AUTHORITY.served_path = path
    if was_dark:
        logger.error(
            "ESPN AUTHORITY RECOVERED — answering again on the %s path after "
            "%d consecutive failures. Update the ESPN item on "
            ".claude/handoff/TOP-PRODUCT-DEFECTS.md.",
            path,
            _AUTHORITY.total_failures,
        )


def _record_espn_dark(url: str, status: Optional[int], error: Optional[str]) -> None:
    """One unanswered request. Announces at ERROR once per dark spell."""
    _AUTHORITY.consecutive_failures += 1
    _AUTHORITY.total_failures += 1
    _AUTHORITY.last_status = status
    _AUTHORITY.last_error = error
    _AUTHORITY.last_url = url
    if _AUTHORITY.dark_since is None:
        _AUTHORITY.dark_since = datetime.now(timezone.utc).isoformat()
    if (
        _AUTHORITY.consecutive_failures >= AUTHORITY_DARK_THRESHOLD
        and not _AUTHORITY.announced
    ):
        _AUTHORITY.announced = True
        # ERROR, so it reaches Sentry and the /health triage threshold. The
        # durable instrument is the defect board — this line names it so the
        # operator who sees the Sentry issue knows where the status line goes.
        logger.error(
            "ESPN AUTHORITY DARK: %d consecutive unanswered requests "
            "(last %s for %s, error=%s, dark since %s). ESPN-derived scores, "
            "schedules and win probabilities are FROZEN at their last known "
            "state — nothing is being inferred from the silence. File/refresh "
            "the ESPN item's status line on "
            ".claude/handoff/TOP-PRODUCT-DEFECTS.md.",
            _AUTHORITY.consecutive_failures,
            f"HTTP {status}" if status is not None else "transport failure",
            url,
            error,
            _AUTHORITY.dark_since,
        )


def _normalize_win_percentage(value) -> Optional[float]:
    """ESPN's ``homeWinPercentage``, in the 0–1 unit the rest of the app uses.

    ESPN is not consistent about the unit ACROSS ITS OWN SURFACES, so this is the
    one place that decides. The ``winprobability`` array on ``/summary`` returns a
    FRACTION — MLB 0.499, NFL 0.5853, NBA 0.137, probed 2026-08-31 and re-measured
    2026-09-16 — while the scoreboard's ``situation.lastPlay.probability`` has
    historically returned a PERCENTAGE (83.1 = 83.1%). Two readers, two units, one
    field name.

    Reading the fraction as a percentage is not a rounding error. An
    unconditional ``/100`` on the summary path wrote **118,824 backfilled rows
    across 989 events with 118,821 of them below 2%** (#2486) — an ESPN line glued
    to the floor of every one of those charts, and, because the blend takes a
    weighted median across sources, an aggregate line that hops ~45pp whenever
    that arm's weight shifts (#6461: 29 jumps ≥5pp on one event, 14 of them this).

    So: divide only what is actually a percentage, and refuse what is neither.

    * ``> 1.0`` is a percentage; divide it.
    * ``0.0``–``1.0`` inclusive is already a probability; PASS IT THROUGH. The
      genuine-low case is the load-bearing one — ESPN really does report 0.0066
      for the wrong end of a blowout, and that row must stay 0.0066 rather than
      be "rescued" to 66%. A blanket ×100 of what is already stored is wrong for
      exactly this reason (#2486's own refusal), and a blanket ÷100 here is the
      same mistake in the other direction.
    * anything that does not land in ``[0, 1]`` after that — a negative, a value
      over 100, a NaN, a string ESPN put where a number belongs — is ``None``,
      i.e. NO READING. Both callers already treat ``None`` as "no probability for
      this point", which drops one point rather than storing a number that cannot
      be a probability (gotcha #53: an unparseable answer is not a reading).
    """
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num > 1.0:
        num = num / 100.0
    if not (0.0 <= num <= 1.0):  # also catches NaN, whose comparisons are all False
        return None
    return num


def _play_wallclocks(summary: dict) -> dict[str, datetime]:
    """``playId`` → the instant ESPN says that play happened (#8514).

    Each ``winprobability`` point names the play it follows, and the same
    ``/summary`` carries that play with a ``wallclock`` — the evidenced time the
    reading belongs at. MLB, WNBA and NBA list plays at the top level; NFL and
    college football nest them under ``drives``. Joined on 2026-09-25 against
    one finished game per sport: MLB 64/64 and 79/79 points, NFL 184/185,
    NCAAF 181/182, WNBA 360/360. A play with no parseable ``wallclock`` is left
    out, so its point has no evidenced time and the backfill does not store it.
    """
    plays = list(summary.get("plays") or [])
    drives = summary.get("drives") or {}
    if isinstance(drives, dict):
        for drive in drives.get("previous") or []:
            if isinstance(drive, dict):
                plays.extend(drive.get("plays") or [])
        current = drives.get("current")
        if isinstance(current, dict):
            plays.extend(current.get("plays") or [])

    out: dict[str, datetime] = {}
    for play in plays:
        if not isinstance(play, dict):
            continue
        play_id, raw = play.get("id"), play.get("wallclock")
        if play_id is None or not isinstance(raw, str):
            continue
        try:
            at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        out[str(play_id)] = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return out


@dataclass
class ESPNTeam:
    """Team data from ESPN."""
    espn_id: str
    name: str
    abbreviation: Optional[str]
    display_name: Optional[str]
    short_name: Optional[str]
    nickname: Optional[str]
    primary_color: Optional[str]
    secondary_color: Optional[str]
    logo_url: Optional[str]
    logo_url_dark: Optional[str]
    record: Optional[str]  # e.g., "34-18"
    location: Optional[str] = None  # ESPN "location" field: city, region, or school name


@dataclass
class ESPNVenue:
    """Venue data from ESPN."""
    espn_id: str
    name: str
    city: Optional[str]
    state: Optional[str]
    country: Optional[str]
    capacity: Optional[int]


@dataclass
class ESPNInjury:
    """Injury data from ESPN summary endpoint."""
    player_name: str
    team_name: str
    status: str           # "Out", "Day-To-Day", "Questionable", "Probable"
    injury_type: str      # "Knee", "Hamstring", etc.
    position: Optional[str] = None


@dataclass
class ESPNNewsHeadline:
    """News headline from ESPN summary endpoint."""
    headline: str
    published: Optional[str] = None


@dataclass
class ESPNEvent:
    """Event/game data from ESPN."""
    espn_id: str
    name: str
    short_name: Optional[str]
    date: datetime
    status: str  # "scheduled", "in", "post"
    status_detail: Optional[str]  # "1st Quarter", "Final", etc.
    period: Optional[int]
    clock: Optional[str]  # "4:32"
    home_team: Optional[ESPNTeam]
    away_team: Optional[ESPNTeam]
    home_score: Optional[int]
    away_score: Optional[int]
    venue: Optional[ESPNVenue]
    broadcasts: list[str]
    home_win_probability: Optional[float]
    season_type: Optional[int] = None  # 1=preseason, 2=regular, 3=postseason
    # #3397: ESPN says this competition is over and nobody finished it
    # (`state="post"`, `completed` not True — postponed/abandoned/canceled).
    # Carried as its own field rather than folded into `status` because every
    # reader of `status` compares it against "in"/"post"/"final" and none of
    # them should change meaning; see `espn_stopped_without_result`.
    stopped_without_result: bool = False
    # #8841: ESPN's `timeValid`. False means `date` is the date-only placeholder
    # (T04:00Z = midnight Eastern), not a start anybody announced. `date` stays
    # set — the Eastern DATE is right and matching/board-day reads need it — but
    # no rail may write it as a start time; they read
    # `app.utils.espn_start_time.espn_start_time`.
    time_valid: bool = True
    # #8841 equal-instant: ESPN said `timeValid: true` IN SO MANY WORDS. Not the
    # negation of `time_valid` — an absent key is "valid" there (no payload
    # moves) but is no announcement here, so it can never vouch that a start
    # already on the row is real. Read by `espn_start_time.espn_announced_start`.
    time_announced: bool = False
    # #9020 / CERT-3657: set by `update_event_fields_from_espn` when this
    # reading's clock and period outran the wall clock and were refused from the
    # row. Not ESPN's — OUR verdict on it, carried on the reading so the same
    # pass's history writers (`write_espn_win_probability`, the stat model)
    # refuse the same position instead of charting it as the newest state.
    # Re-assigned on every update call, so a reading processed twice is judged
    # afresh each time.
    position_outran_wall: bool = False
    # #9216: which game of its series this is and how the series stands, read
    # off `competitions[0].notes` + `.series`. None for anything that is not a
    # playoff series. Read by `app.utils.postseason_series.certain_to_be_played`.
    playoff_series: Optional[PlayoffSeries] = None
    # #10305 D2: what ESPN literally sent for each competitor, in payload order,
    # as `(team_id, homeAway)` pairs — `homeAway` raw, None when absent. The
    # home/away fields above come from an if/else whose `else` arm takes every
    # non-"home" competitor, so a missing or duplicated side is invisible there;
    # this is the evidence a reader needs to refuse one. Empty for a reading that
    # was not parsed from a payload (every other constructor), which a reader
    # must treat as "no side evidence", never as agreement.
    competitor_sides: tuple[tuple[str, Optional[str]], ...] = ()


def _espn_competitor_side(competitor) -> tuple[str, Optional[str]]:
    """One competitor's literal ``(team_id, homeAway)`` (#10305 D2).

    Never raises: it runs inside ``_parse_event``'s competitor loop, whose
    outer ``except`` would turn a recording failure into a lost event.
    """
    if not isinstance(competitor, dict):
        return ("", None)
    team = competitor.get("team")
    team_id = team.get("id") if isinstance(team, dict) else None
    return (str(team_id) if team_id is not None else "", competitor.get("homeAway"))


def _espn_time_valid_flag(competition: dict, event_data: dict):
    """ESPN's raw ``timeValid`` — competition first, then the event/header level."""
    flag = competition.get("timeValid")
    if flag is None:
        flag = event_data.get("timeValid")
    return flag


def espn_time_announced(competition: dict, event_data: dict) -> bool:
    """Did ESPN explicitly say ``timeValid: true``? (#8841 equal-instant)

    Only a literal ``True`` counts: absent, ``None`` or anything else is not an
    announcement. Same two payload shapes as :func:`espn_time_valid`.
    """
    return _espn_time_valid_flag(competition, event_data) is True


def espn_time_valid(competition: dict, event_data: dict) -> bool:
    """Has ESPN announced a start time for this competition? (#8841)

    Two payload shapes, like ``status``/``date`` in ``_parse_event``: the
    scoreboard puts ``timeValid`` on ``competitions[0]``; the summary puts it on
    ``header``, which ``get_event`` spreads into the top level. Measured
    2026-09-26 on BOS @ NYY 401907924: scoreboard ``competitions[0].timeValid``
    False (event level absent); summary ``header.timeValid`` False
    (``header.competitions[0]`` absent). Only an explicit ``False`` counts —
    an absent key is the pre-#8841 reading (valid), so no other payload moves.
    """
    return _espn_time_valid_flag(competition, event_data) is not False


def espn_terminal_state(status_type: dict) -> Optional[str]:
    """``"post"`` when ESPN says this competition is OVER, else ``None``.

    🔴 **WHY THE NAME IS NOT ENOUGH (#2908).** `_parse_event` derived its
    three-valued status from `status.type.name`, and the only terminal name it
    knew was ``STATUS_FINAL``. **Soccer does not use it.** Measured across every
    ESPN-mapped league on 2026-09-02/03:

        baseball/mlb              STATUS_FINAL       state=post  completed=True
        football/college-football STATUS_FINAL       state=post  completed=True
        tennis/atp                STATUS_FINAL       state=post  completed=True
        soccer/fra.1              STATUS_FULL_TIME   state=post  completed=True
        soccer/esp.1              STATUS_FULL_TIME   state=post  completed=True

    So a finished match fell through to the raw name, `update_event_fields_from_espn`'s
    settle branch never fired, and the row stayed ``live`` while the same sync
    wrote ``period = "FT"`` onto it from `status_detail` — one row saying two
    things, and the Live Now rail believing the wrong one.

    THE FIX IS TO READ THE FIELD ESPN PUBLISHES FOR THIS. `status.type.state` is
    already ESPN's own `pre`/`in`/`post`, and `_parse_header_scores` has read it
    (with `completed`) since #980/#981. This is that same rule, applied to the
    scoreboard parser.

    **BOTH conditions, and `completed` is the load-bearing one.** A census of
    5,672 soccer fixtures across 34 ESPN leagues, 2026-02-01 → 2026-09-04
    (`LIVE-060-EVIDENCE-PROVENANCE`), returns exactly five terminal names — and
    ``STATUS_CANCELED``, which the first version of this docstring named, is not
    one of them:

        STATUS_FULL_TIME   5,572  post  completed=True    settles
        STATUS_FINAL_PEN      57  post  completed=True    settles
        STATUS_FINAL_AET       7  post  completed=True    settles
        STATUS_POSTPONED       7  post  completed=False   must NOT settle
        STATUS_ABANDONED       1  post  completed=False   must NOT settle

    So the name-only parser was blind to three names, not one, and ``state``
    alone would settle two that nobody finished. ``STATUS_ABANDONED`` is the
    case that shows why the second half of the rule is load-bearing: it stops
    mid-match, so it arrives with a real clock and a real period, and only
    ``completed=False`` separates it from a result. Settling on `state` alone
    would stamp a Final and a 0-0 on it, which is the CERT-752 class exactly: a
    false LIVE traded for a false FINAL, and only one of the two grades.

    **`state == "in"` is deliberately NOT translated here.** It would newly flip
    soccer rows live from the authority, and ``STATUS_DELAYED`` is ``state="in"``
    before a ball is bowled — a live-flip this bug does not need and this change
    has not measured. One behaviour changes: a match ESPN says is finished ends.
    """
    if not isinstance(status_type, dict):
        return None
    state = str(status_type.get("state") or "").strip().lower()
    if state == "post" and status_type.get("completed") is True:
        return "post"
    return None


def espn_stopped_without_result(status_type: dict) -> bool:
    """``True`` when ESPN says this competition is OVER and **nobody finished
    it** — the other half of :func:`espn_terminal_state`'s rule (#3397).

    🔴 **WHY A ROW NEEDED THIS (#3397).** `espn_terminal_state` reads exactly
    the two rows of its own census that settle, and correctly returns ``None``
    for the two that must not. But ``None`` reaches
    `update_event_fields_from_espn` as *no opinion*, and its if/elif chain then
    matches neither the settle branch (``ee.status in ("post", "final")``) nor
    the live branch (``ee.status == "in"``) — so the status column is never
    touched. Measured on production 2026-09-05: event 15291065, D.C. United @
    FC Cincinnati, carried ``status='live'`` with ``period='Postponed'`` written
    by the very same sync pass. The pill read ``Postponed 0'`` while the chart
    header read ``● Live`` and the tab bar counted it — one row saying two
    things, which is verbatim the failure `espn_terminal_state`'s own docstring
    was written about, arriving through the branch it left open.

    **THIS IS AN ALLOWLIST ON ``state``, NOT A DENYLIST ON THE NAME.** The
    tempting fix is to test the stoppage words — and `schedule_sentinel` already
    hand-maintains exactly that set (``_ESPN_POSTPONED``: POSTPONED, CANCELED,
    CANCELLED, SUSPENDED, ABANDONED, with the British spelling carried because
    somebody was bitten once). A denylist on a status column admits every state
    nobody anticipated, and ESPN's vocabulary is open at the top: FORFEIT,
    DELAYED and RAIN_DELAY are all names that set is blind to. ``state`` is not
    open — it is ESPN's own three-valued ``pre``/``in``/``post``, published on
    every competition, and ``completed`` is the boolean that splits ``post`` in
    two. Reading the closed pair catches a name ESPN has not invented yet.

    **What it deliberately does NOT catch: ``STATUS_DELAYED``.** ESPN reports a
    delay as ``state="in"`` before a ball is bowled (`espn_terminal_state`'s
    docstring measured this and declined to translate ``in`` for the same
    reason). A delayed game is therefore *claimed by the authority to be in
    progress*, and demoting it would need the name — the rotting test this
    function exists to avoid — on a population this change has not measured.
    One behaviour changes here: a match ESPN says stopped without a result stops
    reading live.

    The census is `espn_terminal_state`'s, unchanged — 5,672 soccer fixtures
    across 34 ESPN leagues, 2026-02-01 → 2026-09-04. These are its bottom two
    rows, the ones that return ``None`` there and ``True`` here::

        STATUS_POSTPONED       7  post  completed=False   stopped, no result
        STATUS_ABANDONED       1  post  completed=False   stopped, no result

    ``completed`` is load-bearing in both directions: ``STATUS_ABANDONED`` stops
    mid-match, so it arrives with a real clock and a real period and only
    ``completed=False`` separates it from a result.
    """
    if not isinstance(status_type, dict):
        return False
    state = str(status_type.get("state") or "").strip().lower()
    return state == "post" and status_type.get("completed") is not True


def espn_not_started_state(status_type: dict) -> bool:
    """``True`` when ESPN's own ``state`` says this competition has NOT begun.

    **WHY THE NAME WAS NOT ENOUGH (#5324, delayed start).** `_parse_event`
    translated exactly one not-started name, ``STATUS_SCHEDULED``, and every
    other name fell through to its raw lowercase form. The whole not-started
    machinery — the pre-game filler refusal, the filler withdrawal, the
    authority demotion and the promoter's hold — keys on ``"scheduled"``, so a
    game ESPN delayed BEFORE its first pitch reached none of it. Measured on
    production 2026-09-27 17:28Z (notice 26 — ESPN's own board):

        401817103 BAL @ NYY  STATUS_RAIN_DELAY  state=pre  id=17
                             detail 'Rain Delay', displayClock '0:00', 0-0
        ours 15319530        status 'live', period 'Rain Delay', clock '0:00', 0-0
        MLB 823490           'Delayed Start' (Preview, reason Rain)

    The clock promoted the row at its listed 17:05Z start, the live pass copied
    the board's filler onto it, and search read ``● LIVE`` Yankees 0 Orioles 0
    for a game nobody had started.

    **``state`` IS THE CLOSED FIELD**, the reason `espn_terminal_state` and
    `espn_stopped_without_result` read it: ``pre``/``in``/``post`` is ESPN's own
    three-valued answer, so a pre-game name nobody has written down yet
    (``STATUS_DELAYED`` published as ``pre``, a TBD) is covered without a list.

    **What it deliberately does NOT catch: ``STATUS_DELAYED`` as ``state="in"``**
    — ESPN publishes that both before a ball is bowled and mid-game, and it stays
    the raw ``status_delayed`` that every not-started predicate is silent on.
    Nothing ``pre`` carries a result, and a non-zero board score still lands
    through `update_event_fields_from_espn`'s safety valve, so a board that says
    ``pre`` with play on it is not blanked.
    """
    if not isinstance(status_type, dict):
        return False
    return str(status_type.get("state") or "").strip().lower() == "pre"


def espn_golf_champion(event: dict) -> Optional[str]:
    """Who won a finished ESPN golf event, or None (#9212).

    Only ``STATUS_FINAL`` has a champion. A suspended, cancelled or unfinished
    event has none, whatever its leaderboard order says.

    ESPN marks ``winner: true`` on a team event's winning side (Presidents Cup:
    USA) and marks no one on a stroke-play board, where the final ``order`` is
    the finishing position (FedEx Open de France 2026-09-27: Matt Fitzpatrick
    ``order`` 1 at -20). A playoff is settled by the time ESPN says final, so its
    winner is ``order`` 1 too. Exactly one competitor must answer; two, or none,
    is None rather than a pick.
    """
    status_type = (event.get("status") or {}).get("type") or {}
    if status_type.get("name") != "STATUS_FINAL":
        return None
    competitions = event.get("competitions") or [{}]
    competitors = [c for c in ((competitions[0] or {}).get("competitors") or []) if isinstance(c, dict)]
    flagged = [c for c in competitors if c.get("winner") is True]
    pick = flagged or [c for c in competitors if c.get("order") == 1]
    if len(pick) != 1:
        return None
    who = pick[0].get("athlete") or pick[0].get("team") or {}
    name = (who.get("displayName") or "").strip()
    return name or None


class ESPNAPIService:
    """Client for ESPN's public API endpoints."""

    def __init__(
        self,
        timeout: float = 10.0,
        rate_limit_delay: float = 0.5,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        """
        Initialize ESPN API client.

        Args:
            timeout: Request timeout in seconds
            rate_limit_delay: Delay between requests in seconds
            transport: Optional httpx transport. Tests inject a MockTransport
                here; injecting it at CONSTRUCTION (rather than swapping the
                attribute afterwards) is what makes the fake actually serve,
                because a client built with proxy env vars mounts the proxy
                ahead of its default transport and a swapped attribute is
                never consulted.
        """
        self.timeout = timeout
        self.rate_limit_delay = rate_limit_delay
        self._transport = transport
        self._client: Optional[httpx.AsyncClient] = None
        self._client_no_ua: Optional[httpx.AsyncClient] = None

    def _client_kwargs(self) -> dict:
        kwargs: dict = {
            "timeout": self.timeout,
            "headers": {"Accept": "application/json"},
        }
        if self._transport is not None:
            # mounts={} so an ambient proxy cannot outrank the injected wire.
            kwargs["transport"] = self._transport
            kwargs["mounts"] = {}
        return kwargs

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create the primary HTTP client.

        No ``User-Agent`` is set: httpx supplies its own (``python-httpx/x``),
        which is the identity ESPN currently answers. Do not put a product UA
        back here — see the module docstring for the measurement.
        """
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(**self._client_kwargs())
        return self._client

    async def _get_no_ua_client(self) -> httpx.AsyncClient:
        """Client that sends NO ``User-Agent`` header at all (403 fallback).

        httpx injects a default UA into every client, so the header is popped
        after construction — passing ``""`` sends an *empty* UA, which is a
        different (and measured-403) thing.
        """
        if self._client_no_ua is None or self._client_no_ua.is_closed:
            client = httpx.AsyncClient(**self._client_kwargs())
            client.headers.pop("user-agent", None)
            self._client_no_ua = client
        return self._client_no_ua

    async def close(self):
        """Close the HTTP clients."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
        self._client = None
        if self._client_no_ua and not self._client_no_ua.is_closed:
            await self._client_no_ua.aclose()
        self._client_no_ua = None

    def _dark(
        self, url: str, *, status: Optional[int] = None, error: Optional[str] = None
    ) -> ESPNAuthorityDark:
        """Record + log one unanswered request and build the exception to raise."""
        _record_espn_dark(url, status=status, error=error)
        logger.warning(
            "ESPN API did not answer: %s for %s (%d consecutive) — treating as "
            "AUTHORITY DARK, not as an empty result",
            f"HTTP {status}" if status is not None else f"transport error: {error}",
            url,
            _AUTHORITY.consecutive_failures,
        )
        return ESPNAuthorityDark(url, status=status, error=error)

    async def _get(self, url: str) -> Optional[dict]:
        """GET one ESPN URL.

        Returns the decoded body on 200, and ``None`` on a 404 — the resource
        does not exist, which is an answer.

        Raises:
            ESPNAuthorityDark: transport failure, or any other non-2xx. The
                caller must NOT read this as "nothing there".
        """
        try:
            client = await self._get_client()
            response = await client.get(url)
            served_path = PATH_DEFAULT_UA

            if response.status_code == 429:
                logger.warning("ESPN API rate limited, waiting before retry: %s", url)
                await asyncio.sleep(5)
                response = await client.get(url)

            if response.status_code == 403:
                # Refused on identity, not on the resource. One retry with the
                # User-Agent header removed entirely, then we are dark.
                logger.warning(
                    "ESPN API 403 on the %s path for %s — retrying once with no "
                    "User-Agent header",
                    PATH_DEFAULT_UA,
                    url,
                )
                no_ua_client = await self._get_no_ua_client()
                response = await no_ua_client.get(url)
                served_path = PATH_NO_UA

            if response.status_code == 404:
                logger.info("ESPN API 404 (resource absent, authority alive) for %s", url)
                _record_espn_answered(served_path)
                return None

            if response.status_code != 200:
                raise self._dark(url, status=response.status_code)

            await asyncio.sleep(self.rate_limit_delay)
            body = response.json()
            _record_espn_answered(served_path)
            return body

        except ESPNAuthorityDark:
            raise
        except httpx.TimeoutException as e:
            raise self._dark(url, error=f"timeout: {e}") from e
        except Exception as e:
            raise self._dark(url, error=f"{type(e).__name__}: {e}") from e

    def _get_espn_path(self, sport_key: str) -> Optional[tuple[str, str]]:
        """Get ESPN sport/league path from our sport key.

        A group-scoped key (#5697, FCS) answers its shared league path: every
        per-EVENT endpoint (summary, win probability, roster) is keyed by id and
        is right on it. The LIST that is not — the scoreboard — adds the group
        in :meth:`get_scoreboard`.
        """
        path = SPORT_LEAGUE_MAP.get(sport_key)
        if path:
            return path
        scoped = ESPN_GROUP_SCOPED_BOARDS.get(sport_key)
        return (scoped[0], scoped[1]) if scoped else None

    def _parse_color(self, color: Optional[str]) -> Optional[str]:
        """Parse ESPN color to hex format."""
        if not color:
            return None
        # ESPN returns colors without # prefix
        if not color.startswith("#"):
            return f"#{color}"
        return color

    def _parse_team(self, team_data: dict) -> Optional[ESPNTeam]:
        """Parse ESPN team data into ESPNTeam object."""
        try:
            team = team_data.get("team", team_data)

            # Get logo URL
            # The teams endpoint returns "logos" (array of objects with href/rel)
            # The scoreboard endpoint returns "logo" (single URL string)
            logo_url = None
            logo_url_dark = None
            logos = team.get("logos", [])
            for logo in logos:
                if logo.get("rel", [None])[0] == "default":
                    logo_url = logo.get("href")
                elif logo.get("rel", [None])[0] == "dark":
                    logo_url_dark = logo.get("href")
            if not logo_url and logos:
                logo_url = logos[0].get("href")
            # Fallback: scoreboard uses a single "logo" string
            if not logo_url:
                logo_url = team.get("logo")

            # Get record
            record = None
            records = team_data.get("records", [])
            for rec in records:
                if rec.get("type") == "total":
                    record = rec.get("summary")
                    break

            return ESPNTeam(
                espn_id=str(team.get("id")),
                name=team.get("name"),
                abbreviation=team.get("abbreviation"),
                display_name=team.get("displayName"),
                short_name=team.get("shortDisplayName"),
                nickname=team.get("nickname"),
                primary_color=self._parse_color(team.get("color")),
                secondary_color=self._parse_color(team.get("alternateColor")),
                logo_url=logo_url,
                logo_url_dark=logo_url_dark,
                record=record,
                location=team.get("location"),
            )
        except Exception as e:
            logger.error(f"Error parsing ESPN team: {e}")
            return None

    def _parse_venue(self, venue_data: dict) -> Optional[ESPNVenue]:
        """Parse ESPN venue data into ESPNVenue object."""
        try:
            address = venue_data.get("address", {})
            return ESPNVenue(
                espn_id=str(venue_data.get("id")),
                name=venue_data.get("fullName", venue_data.get("name")),
                city=address.get("city"),
                state=address.get("state"),
                country=address.get("country"),
                capacity=venue_data.get("capacity"),
            )
        except Exception as e:
            logger.error(f"Error parsing ESPN venue: {e}")
            return None

    async def get_teams(self, sport_key: str) -> Optional[list[ESPNTeam]]:
        """
        Get all teams for a sport/league.

        Args:
            sport_key: Our internal sport key (e.g., "basketball_nba")

        Returns:
            List of ESPNTeam objects, ``[]`` when ESPN lists none, or ``None``
            when ESPN did not answer (authority dark — keep last known state).
        """
        path = self._get_espn_path(sport_key)
        if not path:
            logger.warning(f"No ESPN mapping for sport key: {sport_key}")
            return []
        if sport_key in ESPN_GROUP_SCOPED_BOARDS:
            # #5697. `/teams` does not honour `groups` (measured: `groups=81`
            # still lists 300 schools across divisions), so this list would be
            # the whole shared league, not the key's competition — the input a
            # name matcher binds the wrong school from. Teams for these keys
            # come off their own group-scoped scoreboard instead.
            return []

        sport, league = path
        # #13144: ESPN defaults/caps at 100 when limit=100, which truncates
        # Division I college leagues alphabetically around F (NCAAB ~365,
        # WNCAAB ~363, NCAAF ~763). ESPN_GROUP_SCOPED_BOARDS already returned
        # [] above (#5697).
        url = f"{ESPN_API_BASE}/{sport}/{league}/teams?limit=1000"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return []

        teams = []
        for team_data in data.get("sports", [{}])[0].get("leagues", [{}])[0].get("teams", []):
            team = self._parse_team(team_data)
            if team:
                teams.append(team)

        logger.info(f"Fetched {len(teams)} teams for {sport_key}")
        return teams

    async def get_standings_reading(self, sport_key: str) -> Optional[dict[str, dict]]:
        """ESPN's standings as grid authority: ``{"claims": …, "records": …}``.

        ``claims`` is ``{espn_team_id: clinch claim}`` (#7663) and ``records``
        is ``{espn_team_id: "95-60"}`` (#7675). See :mod:`app.utils.espn_clinch`
        for what a claim is and why it is read off the ``description`` rather
        than the letter or the numeric value, and for why a record is trimmed
        from ``overall`` rather than rebuilt from the W/L/T stats.

        Both readings come from ONE body and are therefore one fetch. They are
        returned together rather than by two methods so that a caller wanting
        both cannot accidentally ask ESPN for the same standings twice.

        Returns both maps EMPTY when ESPN answers with nothing to report (an
        out-of-season or not-yet-played league, which is an answer), and
        ``None`` when ESPN did not answer — gotcha #53, the two must not
        collapse: a caller that blanked cells on a dark authority would erase
        the grid.

        No ``season`` parameter. ESPN's season-less standings body already
        labels itself ``season.year: 2027`` while serving 2026's played table,
        so a season we computed and a season ESPN believes in are two different
        numbers and pinning ours would be a clock bomb (gotcha #44). Letting
        ESPN choose, and requiring games played on the entry, is the pair that
        makes the reading safe.
        """
        empty: dict[str, dict] = {"claims": {}, "records": {}}

        path = self._get_espn_path(sport_key)
        if not path:
            return empty

        sport, league = path
        url = f"{ESPN_STANDINGS_BASE}/{sport}/{league}/standings"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return empty

        from app.utils.espn_clinch import (
            is_preseason_standings,
            parse_standings_clinch,
            parse_standings_records,
        )

        # A PRESEASON table is not an authority on anything the grid shows
        # (#7675). Measured 2026-09-21 the NHL and NBA standings were both
        # reporting preseason, and serving those records would have put a
        # preseason record beside 25 NHL clubs — the very defect this reading
        # exists to remove. Gated here, at the boundary, so one check covers
        # both readings and neither parser has to know about the other.
        if is_preseason_standings(data):
            logger.info("ESPN standings for %s are preseason — no reading", sport_key)
            return empty

        return {
            "claims": parse_standings_clinch(data),
            "records": parse_standings_records(data),
        }

    async def get_team(self, sport_key: str, team_id: str) -> Optional[ESPNTeam]:
        """
        Get a specific team by ESPN ID.

        Args:
            sport_key: Our internal sport key
            team_id: ESPN team ID

        Returns:
            ESPNTeam object, or None when the team is absent OR ESPN did not
            answer. A single-object lookup cannot distinguish the two; callers
            that need the distinction should read :func:`espn_authority_state`.
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return None

        sport, league = path
        url = f"{ESPN_API_BASE}/{sport}/{league}/teams/{team_id}"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return None

        return self._parse_team(data.get("team", data))

    async def get_golf_scoreboard(self, league: str) -> Optional[list[dict]]:
        """ESPN's golf scoreboard for one tour (`pga`, `eur`, `liv`), as plain dicts.

        Golf has no teams or scores, so `get_scoreboard`'s ESPNEvent shape does not
        fit it. Each dict carries ``name``, ``start`` / ``end`` (ESPN's ISO stamps),
        ``state`` (`pre` / `in` / `post`), ``status`` (e.g. `STATUS_IN_PROGRESS`) and
        ``champion`` (#9212: who won a `STATUS_FINAL` event, else None — see
        :func:`espn_golf_champion`).

        Returns ``[]`` for an empty board and ``None`` when ESPN did not answer: an
        absent tournament proves nothing (#7450).
        """
        url = f"{ESPN_API_BASE}/golf/{league}/scoreboard"
        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return []
        events: list[dict] = []
        for e in data.get("events") or []:
            status_type = (e.get("status") or {}).get("type") or {}
            events.append({
                "name": e.get("name") or "",
                "start": e.get("date"),
                "end": e.get("endDate"),
                "state": status_type.get("state"),
                "status": status_type.get("name"),
                "champion": espn_golf_champion(e),
            })
        return events

    async def get_golf_calendar(self, league: str) -> Optional[list[dict]]:
        """ESPN's season calendar for one golf tour, as plain dicts (#8591).

        The scoreboard's ``leagues[0].calendar`` lists every event of the season,
        not only this week's board. Each dict carries ``name`` (ESPN's label) and
        ``start`` / ``end`` (ESPN's ISO stamps).

        Returns ``[]`` when ESPN answered with no calendar and ``None`` when ESPN
        did not answer, the same split as `get_golf_scoreboard`.
        """
        url = f"{ESPN_API_BASE}/golf/{league}/scoreboard"
        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return []
        leagues = data.get("leagues") or [{}]
        entries: list[dict] = []
        for c in (leagues[0] or {}).get("calendar") or []:
            if not isinstance(c, dict):
                continue
            entries.append({
                "name": c.get("label") or "",
                "start": c.get("startDate"),
                "end": c.get("endDate"),
            })
        return entries

    async def get_scoreboard(
        self,
        sport_key: str,
        date: Optional[str] = None,
        groups: Optional[str] = None,
    ) -> Optional[list[ESPNEvent]]:
        """
        Get scoreboard (list of games) for a sport/league.

        Args:
            sport_key: Our internal sport key
            date: Optional date in YYYYMMDD format (defaults to today)
            groups: Optional ESPN group id (``"80"`` = FBS); see
                :data:`ESPN_FULL_SLATE_GROUPS`. Defaults to the key's own group
                when it is group-scoped (``ESPN_GROUP_SCOPED_BOARDS``, #5697) —
                so every caller, dated or not, asks FCS for the FCS board.

        Returns:
            List of ESPNEvent objects, ``[]`` when ESPN's slate is genuinely
            empty, or ``None`` when ESPN did not answer. ``None`` means the
            authority is dark: an event's absence from the board proves
            NOTHING, so no caller may settle, void or complete on it.
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return []

        sport, league = path
        url = f"{ESPN_API_BASE}/{sport}/{league}/scoreboard"
        if groups is None and sport_key in ESPN_GROUP_SCOPED_BOARDS:
            groups = ESPN_GROUP_SCOPED_BOARDS[sport_key][2]
        query = []
        if date:
            query.append(f"dates={date}")
        if groups:
            query.append(f"groups={groups}")
        if query:
            url += "?" + "&".join(query)

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return []

        events = []
        for event_data in data.get("events", []):
            event = self._parse_event(event_data)
            if event:
                events.append(event)

        logger.info(f"Fetched {len(events)} events for {sport_key}")
        return events

    async def get_combat_card_board(
        self, sport_key: str, dates: Optional[str] = None
    ) -> Optional[dict]:
        """The RAW scoreboard body for a combat sport (#4485).

        Deliberately not `get_scoreboard`. On a combat board ESPN models a CARD
        as the event and its BOUTS as `competitions[]`, so `_parse_event` — which
        reads one competition and two teams — collapses a thirteen-fight card
        into whichever bout sorted first and drops the card's own `name`, which
        is the only field this caller wants.

        Returns the body, ``{}`` when ESPN answered with nothing, or ``None``
        when the authority is dark. `None` is not an empty board: a card's
        absence from a dark read proves nothing, and the caller must not publish
        a listing built from one.
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return {}

        sport, league = path
        url = f"{ESPN_API_BASE}/{sport}/{league}/scoreboard"
        if dates:
            url += f"?dates={dates}"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        return data or {}

    def _parse_event(self, event_data: dict) -> Optional[ESPNEvent]:
        """Parse ESPN event data into ESPNEvent object."""
        try:
            competition = event_data.get("competitions", [{}])[0]
            # TWO PAYLOAD SHAPES REACH THIS PARSER, and only one of them puts
            # `status`/`date` at the top level (#6280).
            #
            #   * `get_scoreboard` — a board event: `date` and `status` are on
            #     the event itself, and `competitions[0]` carries the rest.
            #   * `get_event` — a `summary?event=` answer, which has NO `date`
            #     and NO `status` on `header` at all. Both live one level down,
            #     on `header.competitions[0]`. Measured against
            #     `football/college-football/summary?event=401858511`
            #     2026-09-15 06:1xZ: `header` keys are competitions/id/league/
            #     links/season/timeValid/uid/week — no date, no status.
            #
            # Without the fallback, every summary parse returned `status=""`
            # and `date=None` while teams and scores came through correctly, so
            # the failure was silent and shaped exactly like "ESPN says nothing
            # is scheduled". The fallback fires ONLY when the top level lacks
            # the key, so the board path cannot change behaviour.
            status_data = event_data.get("status") or competition.get("status") or {}
            status_type = status_data.get("type", {})

            # Parse status
            status_name = status_type.get("name", "").lower()
            if status_name == "status_scheduled":
                status = "scheduled"
            elif status_name == "status_in_progress":
                status = "in"
            elif status_name == "status_final":
                status = "post"
            elif espn_not_started_state(status_type):
                # #5324 (delayed start): ESPN's own `pre` under a name other
                # than STATUS_SCHEDULED — STATUS_RAIN_DELAY before first pitch.
                status = "scheduled"
            else:
                status = espn_terminal_state(status_type) or status_name

            # Parse teams
            home_team = None
            away_team = None
            home_score = None
            away_score = None
            competitor_sides = []

            for competitor in competition.get("competitors", []):
                competitor_sides.append(_espn_competitor_side(competitor))
                team = self._parse_team(competitor)
                raw_score = competitor.get("score")
                if raw_score is not None:
                    try:
                        score = int(raw_score)
                    except (ValueError, TypeError):
                        score = None
                else:
                    score = None

                if competitor.get("homeAway") == "home":
                    home_team = team
                    home_score = score
                else:
                    away_team = team
                    away_score = score

            # Parse venue
            venue = None
            venue_data = competition.get("venue")
            if venue_data:
                venue = self._parse_venue(venue_data)

            # Parse broadcasts
            broadcasts = []
            for broadcast in competition.get("broadcasts", []):
                for name in broadcast.get("names", []):
                    broadcasts.append(name)

            # Parse win probability (if available)
            home_win_prob = None
            situation = competition.get("situation", {})
            if situation:
                # The scoreboard's unit is a percentage (83.1 = 83.1%); the
                # summary's is a fraction. `_normalize_win_percentage` is the one
                # place that knows, and it is called from both (#2486).
                home_win_prob = _normalize_win_percentage(
                    situation.get("lastPlay", {}).get("probability", {}).get("homeWinPercentage")
                )

            # Parse date — same two shapes as `status` above.
            date_str = event_data.get("date") or competition.get("date")
            date = datetime.fromisoformat(date_str.replace("Z", "+00:00")) if date_str else None

            # Parse season type (1=preseason, 2=regular, 3=postseason)
            season_type_val = None
            season_type_raw = event_data.get("season", {}).get("type")
            if isinstance(season_type_raw, int):
                season_type_val = season_type_raw

            # #9216: its own guard — a series object ESPN reshapes must cost the
            # series reading, never the event (gotcha #42).
            try:
                playoff_series = parse_playoff_series(competition)
            except Exception:  # noqa: BLE001
                playoff_series = None

            return ESPNEvent(
                espn_id=str(event_data.get("id")),
                name=event_data.get("name"),
                short_name=event_data.get("shortName"),
                date=date,
                status=status,
                status_detail=status_type.get("detail"),
                period=status_data.get("period"),
                clock=status_data.get("displayClock"),
                home_team=home_team,
                away_team=away_team,
                home_score=home_score,
                away_score=away_score,
                venue=venue,
                broadcasts=broadcasts,
                home_win_probability=home_win_prob,
                season_type=season_type_val,
                stopped_without_result=espn_stopped_without_result(status_type),
                time_valid=espn_time_valid(competition, event_data),
                time_announced=espn_time_announced(competition, event_data),
                playoff_series=playoff_series,
                competitor_sides=tuple(competitor_sides),
            )
        except Exception as e:
            logger.error(f"Error parsing ESPN event: {e}")
            return None

    async def get_event(self, sport_key: str, event_id: str) -> Optional[ESPNEvent]:
        """
        Get a specific event/game by ESPN ID.

        Args:
            sport_key: Our internal sport key
            event_id: ESPN event ID

        Returns:
            ESPNEvent object, or None when the event is absent OR ESPN did not
            answer (read :func:`espn_authority_state` to tell them apart).
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return None

        sport, league = path
        url = f"{ESPN_API_BASE}/{sport}/{league}/summary?event={event_id}"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return None

        # The summary endpoint has different structure
        event_data = data.get("header", {}).get("competitions", [{}])[0] if data.get("header") else {}

        # Also get win probability from predictor
        home_win_prob = None
        predictor = data.get("predictor", {})
        if predictor:
            home_team_data = predictor.get("homeTeam", {})
            home_win_prob = home_team_data.get("gameProjection")
            if home_win_prob:
                home_win_prob = float(home_win_prob) / 100  # Convert percentage

        if not event_data:
            return None

        event = self._parse_event({"competitions": [event_data], **data.get("header", {})})
        if event and home_win_prob is not None:
            event.home_win_probability = home_win_prob

        return event

    async def get_predictor(self, sport_key: str, event_id: str) -> Optional[dict]:
        """ESPN's pregame matchup predictor for one game, raw (#12824).

        ``sports.core.api.espn.com/.../events/{id}/competitions/{id}/predictor``.
        Returns the body, ``None`` when ESPN has no predictor for the game (404,
        an answer), and raises :class:`ESPNAuthorityDark` when ESPN did not
        answer. The body's ``lastModified`` is the only age it carries; the
        caller decides whether it is recent enough to show
        (``tasks/espn_predictor.predictor_home_probability``).
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return None
        sport, league = path
        # Pinned (#12824, Fable 5:16 AM Nov 17): the language and region ESPN's
        # own `$ref` carries, so the copy we are served does not depend on
        # where the caller sits. Two routes fetched the bare URL eleven hours
        # apart and got Aug 31 and Nov 16 copies of the same predictor.
        url = (
            f"{ESPN_CORE_API}/{sport}/leagues/{league}"
            f"/events/{event_id}/competitions/{event_id}/predictor"
            f"?{PREDICTOR_PIN}"
        )
        return await self._get(url)

    async def get_win_probability(self, sport_key: str, event_id: str) -> Optional[list[dict]]:
        """
        Get win probability data over time for a game.

        Args:
            sport_key: Our internal sport key
            event_id: ESPN event ID

        Returns:
            List of {play_id, wallclock, seconds_left, home_win_probability}
            dicts, or None when ESPN publishes no win-probability series for the
            game OR did not answer. ``wallclock`` is the aware datetime of the
            play the point follows, or None when the summary carries none.
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return None

        sport, league = path
        url = f"{ESPN_API_BASE}/{sport}/{league}/summary?event={event_id}"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return None

        # Get win probability chart data
        win_prob_data = data.get("winprobability", [])
        if not win_prob_data:
            return None

        # #8514: the evidenced time of each point, from the play it names.
        wallclocks = _play_wallclocks(data)

        result = []
        for point in win_prob_data:
            play_id = point.get("playId")
            result.append({
                "play_id": play_id,
                "wallclock": wallclocks.get(str(play_id)) if play_id is not None else None,
                "seconds_left": point.get("secondsLeft"),
                # 🔴 #2486. This line read `point.get("homeWinPercentage", 0) / 100`
                # for as long as the task existed, and this array is a FRACTION —
                # so every backfilled ESPN chart line was drawn at 1/100 of its
                # true value. The caller drops a `None` point rather than writing
                # a number that is not a probability.
                "home_win_probability": _normalize_win_percentage(
                    point.get("homeWinPercentage")
                ),
            })

        return result

    async def get_event_context(
        self, sport_key: str, event_id: str
    ) -> Optional[dict]:
        """
        Get injury reports, news headlines, box score, and scoring plays for an event.

        Uses the /summary endpoint (same as get_event) and parses the
        injuries, news, boxscore, and scoringPlays sections.

        Args:
            sport_key: Our internal sport key
            event_id: ESPN event ID

        Returns:
            {"injuries": list[ESPNInjury], "news": list[ESPNNewsHeadline],
             "box_score": dict, "scoring_plays": list[dict]}, or ``None`` when
            ESPN did not answer. An empty context means "ESPN has nothing for
            this game"; ``None`` means we do not know — do not write from it.
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return {"injuries": [], "news": [], "box_score": {}, "scoring_plays": []}

        sport, league = path
        url = f"{ESPN_API_BASE}/{sport}/{league}/summary?event={event_id}"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return {"injuries": [], "news": [], "box_score": {}, "scoring_plays": []}

        injuries = self._parse_injuries(data)
        news = self._parse_news(data)
        box_score = self._parse_boxscore(data)
        scoring_plays = self._parse_scoring_plays(data)

        scores = self._parse_header_scores(data)

        return {
            "injuries": injuries,
            "news": news,
            "box_score": box_score,
            "scoring_plays": scoring_plays,
            "scores": scores,
            # #10103 / #10237: only the sports whose prop reader consumes it
            # (NFL, MLB). Every other sport's stored box stays byte-identical.
            "box_score_player_identities": (
                self._parse_boxscore_player_identities(data)
                if sport_key in BOX_SCORE_IDENTITY_SPORTS
                else []
            ),
        }

    @staticmethod
    def _parse_boxscore_player_identities(summary_data: dict) -> list[dict]:
        """Who actually played in THIS game, by ESPN's own ids (#10103).

        ``_parse_boxscore`` keys the numeric box by display name and drops the
        athlete's id, his team and his picture. A prop page then had to borrow
        all three from today's ``teams.roster_players``, so a player traded
        after the game would be shown in his new colours on the old game.
        ESPN's box already says which team each athlete played for in this
        game, so that is kept here, in a list beside the numeric box, which is
        left unchanged.

        One entry per (athlete id, team id):
        ``{"name", "athlete_id", "team_id", "side", "headshot"?}``. ``side`` is
        ESPN's own ``homeAway`` for that team in this game's header, and
        ``None`` if the header does not name the team. Nothing is resolved
        here. A reader decides whether a name is unique, and refuses one that
        is not.
        """
        boxscore = summary_data.get("boxscore") or {}
        if not isinstance(boxscore, dict):
            return []
        side_by_team: dict[str, str] = {}
        competitions = (summary_data.get("header") or {}).get("competitions") or []
        if competitions and isinstance(competitions[0], dict):
            for comp in competitions[0].get("competitors") or []:
                if not isinstance(comp, dict):
                    continue
                team_id = str((comp.get("team") or {}).get("id") or "").strip()
                if team_id and comp.get("homeAway") in ("home", "away"):
                    side_by_team[team_id] = comp["homeAway"]

        identities: list[dict] = []
        seen: set[tuple[str, str]] = set()
        for team_group in boxscore.get("players") or []:
            if not isinstance(team_group, dict):
                continue
            team_id = str((team_group.get("team") or {}).get("id") or "").strip()
            if not team_id:
                continue
            for stat_group in team_group.get("statistics") or []:
                if not isinstance(stat_group, dict):
                    continue
                for athlete_entry in stat_group.get("athletes") or []:
                    athlete = (athlete_entry or {}).get("athlete") or {}
                    if not isinstance(athlete, dict):
                        continue
                    name = (athlete.get("displayName") or "").strip()
                    athlete_id = str(athlete.get("id") or "").strip()
                    if not name or not athlete_id:
                        continue
                    if (athlete_id, team_id) in seen:
                        continue
                    seen.add((athlete_id, team_id))
                    entry = {
                        "name": name,
                        "athlete_id": athlete_id,
                        "team_id": team_id,
                        "side": side_by_team.get(team_id),
                    }
                    headshot = athlete.get("headshot")
                    href = headshot.get("href") if isinstance(headshot, dict) else None
                    if href:
                        entry["headshot"] = href
                    identities.append(entry)
        return identities

    @staticmethod
    def _parse_header_scores(data: dict) -> dict:
        """Extract home/away scores and period scores from the summary header.

        Returns ``{"home_score": int, "away_score": int,
        "home_period_scores": [int | None, ...],
        "away_period_scores": [int | None, ...]}``.

        A null/unparseable linescore entry is a HOLE (``None``), never a zero
        and never an exception (#1926: ESPN serves null linescores on
        completed games). Every downstream reader refuses a window containing
        a non-int, so ``None`` keeps the period COUNT right (inning/quarter
        alignment) while withholding verdicts; a stored 0 would publish
        results off numbers nobody reported.
        """
        header = data.get("header", {})
        competitions = header.get("competitions", [])
        if not competitions:
            return {}
        result: dict = {}
        # #980/#981: expose whether ESPN considers the game FINAL. A
        # prematurely-"completed" event (commence +1day bug #981) can still be
        # in-progress on ESPN; without this, a mid-game score gets written as a
        # final and corrupts calibration. state == "post" / completed == True.
        _stype = (competitions[0].get("status", {}) or {}).get("type", {}) or {}
        result["is_final"] = bool(
            _stype.get("completed") is True
            or _stype.get("state") == "post"
            or _stype.get("name") == "STATUS_FINAL"
        )
        # #10237 (#10268): `is_final` above is as loose as #980 needs (ESPN
        # puts a postponed game in `post` too) and stays exactly as it is.
        # These two keys add the raw facts a box writer needs to say what THIS
        # response claimed: ESPN's status triple, unjudged, and the response's
        # own event id. `header.id` is the summary's event id, the same field
        # `get_event` already reads (`header` keys measured 9/15: competitions/
        # id/league/links/season/timeValid/uid/week).
        result["provider_event_id"] = str(header.get("id") or "").strip() or None
        result["provider_status"] = {
            "name": _stype.get("name"),
            "state": _stype.get("state"),
            "completed": _stype.get("completed"),
        }
        for comp in competitions[0].get("competitors", []):
            raw = comp.get("score")
            try:
                score = int(raw) if raw is not None else None
            except (ValueError, TypeError):
                score = None

            period_scores = []
            for ls in comp.get("linescores", []) or []:
                if not isinstance(ls, dict):
                    period_scores.append(None)
                    continue
                raw = ls.get("displayValue")
                if raw is None or (isinstance(raw, str) and not raw.strip()):
                    period_scores.append(None)
                    continue
                try:
                    period_scores.append(int(raw))
                except (ValueError, TypeError):
                    period_scores.append(None)

            if comp.get("homeAway") == "home":
                result["home_score"] = score
                if period_scores:
                    result["home_period_scores"] = period_scores
            else:
                result["away_score"] = score
                if period_scores:
                    result["away_period_scores"] = period_scores
        return result

    def _parse_injuries(self, summary_data: dict) -> list[ESPNInjury]:
        """Parse injury data from ESPN summary response."""
        injuries = []
        for team_group in summary_data.get("injuries", []):
            team_name = team_group.get("team", {}).get("displayName", "")
            for item in team_group.get("injuries", []):
                athlete = item.get("athlete", {})
                player_name = athlete.get("displayName", "")
                if not player_name:
                    continue
                status = item.get("status", "Unknown")
                injury_type = item.get("details", {}).get("type", "Unknown") if isinstance(item.get("details"), dict) else "Unknown"
                position = athlete.get("position", {}).get("abbreviation") if isinstance(athlete.get("position"), dict) else None
                injuries.append(ESPNInjury(
                    player_name=player_name,
                    team_name=team_name,
                    status=status,
                    injury_type=injury_type,
                    position=position,
                ))
        return injuries

    def _parse_news(self, summary_data: dict) -> list[ESPNNewsHeadline]:
        """Parse news headlines from ESPN summary response."""
        headlines = []
        articles = summary_data.get("news", {}).get("articles", [])
        if not isinstance(articles, list):
            return []
        for article in articles:
            headline = article.get("headline", "")
            if not headline:
                continue
            published = article.get("published")
            headlines.append(ESPNNewsHeadline(
                headline=headline,
                published=published,
            ))
        return headlines

    # Stat name normalization: ESPN abbreviation → canonical name.
    #
    # ⚠️ THIS MAP IS THE LEGACY FALLBACK ONLY (#1990). It is ONE FLAT NAMESPACE
    # shared by every sport AND, worse, by every stat GROUP within a sport — so
    # an abbreviation that means two different quantities in two groups lands in
    # one key. Measured instances, all of them silent wrong-quantity writes:
    #   * baseball  `H`/`R`/`BB`/`HR` mean hits/runs/walks/HR *made* in the
    #     batting group and *allowed* in the pitching group. Shane Baz's
    #     6.1 IP / 4 H / 3 R line was stored as {"hits": 4, "runs": 3, ...} —
    #     indistinguishable from a batter's line except by the absence of AB.
    #   * football  `YDS` and `TD` appear in 7 and 6 groups respectively and
    #     overwrite each other; `INT` is thrown in `passing` and caught in
    #     `interceptions`; `REC` is a catch in `receiving` and a fumble
    #     recovery in `fumbles`.
    #   * hockey    `S` is shotsTotal for a skater — stored as "saves".
    #                `SOG` is shootoutGoals, not shots-on-goal.
    # The fix is `_GROUP_STAT_MAP` below, which resolves per (group, ESPN key).
    # Anything still resolved through THIS map is a group we have not yet
    # audited against a real payload. Do not add a sport here — add a group.
    _STAT_NORMALIZE: dict[str, str] = {
        # Basketball — audited 2026-08-18 against NBA 401859966, WNBA 401857152
        # and NCAAB 401856600: a single unnamed stat group per team, so the flat
        # namespace is safe here and these stay put.
        "PTS": "points", "REB": "rebounds", "AST": "assists",
        "STL": "steals", "BLK": "blocks", "TO": "turnovers",
        "3PT": "three pointers", "OREB": "offensive rebounds",
        "DREB": "defensive rebounds", "FG": "field goals",
        "FT": "free throws", "MIN": "minutes",
        "PF": "personal fouls", "+/-": "plus minus",
        # NOTE — deliberately REMOVED, each verified dead or wrong against a
        # real payload on 2026-08-18 (#1990). Restoring one re-opens a defect:
        #   "SO"                        baseball never emits it; ESPN says "K"
        #   "SACK"                      football emits "SACKS"
        #   "PASS/RUSH/REC YDS"         never emitted; the label is bare "YDS"
        #   "SH"/"SOG" (soccer)         soccer summaries carry NO
        #                               boxscore.players at all — they use
        #                               `rosters` — so these could never fire
        #   "S": "saves"                hockey `S` is a SKATER's shotsTotal
        #   "SOG": "shots on goal"      hockey `SOG` is shootoutGoals
        # Football/baseball/hockey now resolve through _GROUP_STAT_MAP.
    }

    # Group-scoped stat resolution (#1990). Keyed by the ESPN stat group, then
    # by ESPN's OWN `keys` entry rather than its display abbreviation.
    #
    # Why `keys` and not `labels`: `keys` are already near-canonical
    # ("strikeouts", "earnedRuns") instead of abbreviations, so they do not
    # break when ESPN restyles a column header — which is the entire failure
    # mode that made `SO` dead for the lifetime of the map. `labels` remains the
    # fallback via _GROUP_LABEL_MAP when `keys` is absent or misaligned.
    #
    # A column absent from a group's table is DROPPED, deliberately: an
    # unmapped stat is better than a stat under a name that means something
    # else. Every table below was read off a live payload, cited per group.
    _GROUP_STAT_MAP: dict[str, dict[str, str]] = {
        # --- Baseball (MLB 401816574, 2026-08-18) --------------------------
        # Batting keeps the bare names the seven existing stored keys already
        # use — this half must not move or every stored batter row changes
        # shape. `strikeouts` is NEW here and is the batter's K.
        "batting": {
            "atBats": "at bats",
            "runs": "runs",
            "hits": "hits",
            "RBIs": "rbis",
            "homeRuns": "home runs",
            "walks": "walks",
            "strikeouts": "strikeouts",
            "avg": "batting average",
            "onBasePct": "on base percentage",
            "slugAvg": "slugging percentage",
            "pitches": "pitches seen",
        },
        # Pitching is namespaced so it can never again be read as batting.
        # "6.1" IP parses to 6.1 — innings, not a compound.
        "pitching": {
            "fullInnings.partInnings": "innings pitched",
            "strikeouts": "pitching strikeouts",
            "hits": "pitching hits allowed",
            "runs": "pitching runs allowed",
            "earnedRuns": "earned runs",
            "walks": "pitching walks allowed",
            "homeRuns": "pitching home runs allowed",
            "ERA": "era",
            "pitches": "pitch count",
        },
        # --- Hockey (NHL 401803652, 2026-04-15) ----------------------------
        # `forwards`, `defenses` and `skaters` carry an identical column set;
        # they are aliased onto "skaters" below.
        "skaters": {
            "goals": "goals",
            "assists": "assists",
            "blockedShots": "blocked shots",
            "hits": "hits",
            "takeaways": "takeaways",
            "giveaways": "giveaways",
            "penaltyMinutes": "penalty minutes",
            "shotsTotal": "shots",
            "shootoutGoals": "shootout goals",
            "plusMinus": "plus minus",
            "faceoffsWon": "faceoffs won",
        },
        "goalies": {
            "saves": "saves",
            "goalsAgainst": "goals against",
            "shotsAgainst": "shots against",
            "savePct": "save percentage",
            "penaltyMinutes": "penalty minutes",
        },
        # --- Football (NFL 401873272, 2026-08-18) --------------------------
        # Namespaced because YDS/TD/INT/REC each mean different quantities in
        # different groups. No player-prop resolver reads football box scores
        # today, so these names are new rather than moved.
        "passing": {
            "completions/passingAttempts": "completions",
            "passingYards": "passing yards",
            "passingTouchdowns": "passing touchdowns",
            "interceptions": "interceptions thrown",
            "sacks-sackYardsLost": "sacks taken",
        },
        "rushing": {
            "rushingAttempts": "carries",
            "rushingYards": "rushing yards",
            "rushingTouchdowns": "rushing touchdowns",
            "longRushing": "long rush",
        },
        "receiving": {
            "receptions": "receptions",
            "receivingYards": "receiving yards",
            "receivingTouchdowns": "receiving touchdowns",
            "receivingTargets": "targets",
            "longReception": "long reception",
        },
        "fumbles": {
            "fumbles": "fumbles",
            "fumblesLost": "fumbles lost",
            "fumblesRecovered": "fumbles recovered",
        },
        "defensive": {
            "totalTackles": "tackles",
            "soloTackles": "solo tackles",
            "sacks": "sacks",
            "tacklesForLoss": "tackles for loss",
            "passesDefended": "passes defended",
            "QBHits": "qb hits",
            "defensiveTouchdowns": "defensive touchdowns",
        },
        "interceptions": {
            "interceptions": "interceptions caught",
            "interceptionYards": "interception yards",
            "interceptionTouchdowns": "interception touchdowns",
        },
        "kickreturns": {
            "kickReturns": "kick returns",
            "kickReturnYards": "kick return yards",
            "kickReturnTouchdowns": "kick return touchdowns",
        },
        "puntreturns": {
            "puntReturns": "punt returns",
            "puntReturnYards": "punt return yards",
            "puntReturnTouchdowns": "punt return touchdowns",
        },
        "kicking": {
            "fieldGoalsMade/fieldGoalAttempts": "field goals",
            "extraPointsMade/extraPointAttempts": "extra points",
            "totalKickingPoints": "kicking points",
        },
        "punting": {
            "punts": "punts",
            "puntYards": "punt yards",
            "puntsInside20": "punts inside 20",
        },
    }

    # Fallback when a group's `keys` array is missing or misaligned with
    # `stats` (NFL `passing` ships 8 keys for 7 columns — see
    # _resolve_stat_columns). Keyed by group, then by the display label.
    _GROUP_LABEL_MAP: dict[str, dict[str, str]] = {
        "batting": {
            "AB": "at bats", "R": "runs", "H": "hits", "RBI": "rbis",
            "HR": "home runs", "BB": "walks", "K": "strikeouts",
            "AVG": "batting average", "OBP": "on base percentage",
            "SLG": "slugging percentage", "#P": "pitches seen",
        },
        "pitching": {
            "IP": "innings pitched", "K": "pitching strikeouts",
            "H": "pitching hits allowed", "R": "pitching runs allowed",
            "ER": "earned runs", "BB": "pitching walks allowed",
            "HR": "pitching home runs allowed", "ERA": "era",
            "PC": "pitch count",
        },
        "skaters": {
            "G": "goals", "A": "assists", "BS": "blocked shots",
            "HT": "hits", "TK": "takeaways", "GV": "giveaways",
            "PIM": "penalty minutes", "S": "shots",
            "SOG": "shootout goals", "+/-": "plus minus", "FW": "faceoffs won",
        },
        "goalies": {
            "SV": "saves", "GA": "goals against", "SA": "shots against",
            "SV%": "save percentage", "PIM": "penalty minutes",
        },
        "passing": {
            "C/ATT": "completions", "YDS": "passing yards",
            "TD": "passing touchdowns", "INT": "interceptions thrown",
            "SACKS": "sacks taken",
        },
        "rushing": {
            "CAR": "carries", "YDS": "rushing yards",
            "TD": "rushing touchdowns", "LONG": "long rush",
        },
        "receiving": {
            "REC": "receptions", "YDS": "receiving yards",
            "TD": "receiving touchdowns", "TGTS": "targets",
            "LONG": "long reception",
        },
        "fumbles": {
            "FUM": "fumbles", "LOST": "fumbles lost", "REC": "fumbles recovered",
        },
        "defensive": {
            "TOT": "tackles", "SOLO": "solo tackles", "SACKS": "sacks",
            "TFL": "tackles for loss", "PD": "passes defended",
            "QB HTS": "qb hits", "TD": "defensive touchdowns",
        },
        "interceptions": {
            "INT": "interceptions caught", "YDS": "interception yards",
            "TD": "interception touchdowns",
        },
        "kickreturns": {
            "NO": "kick returns", "YDS": "kick return yards",
            "TD": "kick return touchdowns",
        },
        "puntreturns": {
            "NO": "punt returns", "YDS": "punt return yards",
            "TD": "punt return touchdowns",
        },
        "kicking": {"FG": "field goals", "XP": "extra points", "PTS": "kicking points"},
        "punting": {"NO": "punts", "YDS": "punt yards", "In 20": "punts inside 20"},
    }

    # ESPN spells the group under `type` for baseball and under `name` for
    # football and hockey; basketball carries neither. `forwards`/`defenses`
    # duplicate the `skaters` column set.
    _GROUP_ALIASES: dict[str, str] = {
        "forwards": "skaters",
        "defenses": "skaters",
        "defense": "skaters",
    }

    # Stats that count toward double-double / triple-double
    _DD_CATEGORIES = {"points", "rebounds", "assists", "steals", "blocks"}

    @classmethod
    def _group_key(cls, stat_group: dict) -> str:
        """Normalized identity of an ESPN stat group ('batting', 'passing', …).

        Returns "" when ESPN declares no group — basketball, where a single
        unnamed group per team makes the flat map safe.
        """
        raw = stat_group.get("type") or stat_group.get("name") or ""
        if not isinstance(raw, str):
            return ""
        normalized = raw.strip().lower()
        return cls._GROUP_ALIASES.get(normalized, normalized)

    @classmethod
    def _resolve_stat_columns(
        cls, stat_group: dict, group: str, n_values: int
    ) -> list[str | None]:
        """Canonical name per column, positionally aligned with a player's stats.

        `None` marks a column to drop. Resolution order per column:
          1. group-scoped ESPN `keys` entry  — canonical, restyle-proof
          2. group-scoped display label      — when `keys` is unusable
          3. the flat legacy _STAT_NORMALIZE — un-namespaced groups only

        `keys` is used ONLY when it lines up with the value count. ESPN ships 8
        `keys` for the 7 columns of an NFL `passing` group (adjQBR + QBRating
        for one RTG column), and a blind zip there would shift every stat one
        position to the left — silently writing each player's yards under
        completions. Length equality is the whole guard.
        """
        labels = stat_group.get("names") or stat_group.get("labels") or []
        keys = stat_group.get("keys") or []
        key_map = cls._GROUP_STAT_MAP.get(group, {})
        label_map = cls._GROUP_LABEL_MAP.get(group, {})
        use_keys = bool(keys) and len(keys) == n_values and bool(key_map)

        resolved: list[str | None] = []
        for i in range(n_values):
            canonical = None
            if use_keys:
                canonical = key_map.get(keys[i])
            if canonical is None and i < len(labels):
                label = labels[i]
                if isinstance(label, str):
                    canonical = label_map.get(label)
                    if canonical is None and not key_map:
                        # Only fall through to the flat map for groups we have
                        # NOT namespaced. A namespaced group that misses a
                        # column drops it rather than borrowing another
                        # sport's meaning for the abbreviation.
                        canonical = cls._STAT_NORMALIZE.get(label.upper())
            resolved.append(canonical)
        return resolved

    def _parse_boxscore(self, summary_data: dict) -> dict:
        """Parse box score data from ESPN summary response.

        Returns dict of player_name → {stat_name: value, ...}.
        Compound stats like "10-22" (made-attempts) are parsed to extract
        the made value. Double-doubles and triple-doubles are computed.

        Group-aware since #1990: a pitcher's line and a batter's line land
        under different keys, so a consumer can no longer read hits-allowed as
        hits. See _GROUP_STAT_MAP.
        """
        players_data = {}
        boxscore = summary_data.get("boxscore", {})
        if not boxscore:
            return players_data

        for team_group in boxscore.get("players", []):
            for stat_group in team_group.get("statistics", []):
                stat_names = stat_group.get("names", []) or stat_group.get("labels", [])
                if not stat_names:
                    continue
                group = self._group_key(stat_group)
                columns = self._resolve_stat_columns(
                    stat_group, group, len(stat_names)
                )

                for athlete_entry in stat_group.get("athletes", []):
                    athlete = athlete_entry.get("athlete", {})
                    player_name = athlete.get("displayName")
                    if not player_name:
                        continue

                    raw_stats = athlete_entry.get("stats", [])
                    if len(raw_stats) != len(stat_names):
                        continue

                    parsed: dict[str, float] = {}
                    for canonical, value_str in zip(columns, raw_stats):
                        if not canonical:
                            continue

                        # Parse the value
                        val = self._parse_stat_value(value_str)
                        if val is not None:
                            parsed[canonical] = val

                    if not parsed:
                        continue

                    # Compute double-doubles and triple-doubles
                    dd_count = sum(
                        1 for cat in self._DD_CATEGORIES
                        if parsed.get(cat, 0) >= 10
                    )
                    if dd_count >= 2:
                        parsed["double doubles"] = 1
                    if dd_count >= 3:
                        parsed["triple doubles"] = 1

                    # Merge into existing entry (multiple stat groups per player)
                    if player_name in players_data:
                        players_data[player_name].update(parsed)
                    else:
                        players_data[player_name] = parsed

        return players_data

    @staticmethod
    def _parse_stat_value(value_str: str) -> float | None:
        """Parse a single stat value string from ESPN.

        Handles:
        - Simple numbers: "28" → 28.0
        - Compound stats: "10-22" or "13/22" (made-attempts) → 10.0 / 13.0
        - Percentages: ".455" → 0.455
        - Dashes/empty: "--" or "" → None
        - Non-finite: "INF", "NaN" → None (#9713)

        #9713: ESPN prints a pitcher's ERA as "INF" when he has allowed an
        earned run without recording an out, and ``float("INF")`` accepts it.
        ``json.dumps`` then writes ``Infinity``, which is not JSON, and Postgres
        refuses the whole box. Red Sox at Yankees (15319563) lost every box write
        from 01:59Z on 9/30. The live pass kept a 2-run line score through a 9–0
        final, and the settled pass, which has no per-game savepoint, lost its
        whole transaction on that game every minute. A stat with no finite value
        is dropped like a dash.
        """
        if not value_str or value_str.strip() in ("--", "-", ""):
            return None

        value_str = value_str.strip()

        # Compound stat: "10-22" → extract the made value (first number).
        # ESPN uses BOTH separators for the same made/attempted idea and which
        # one you get depends on the sport: basketball FG is "9-16", football
        # C/ATT is "13/22" and kicking FG/XP are "2/2". Only the dash was
        # handled, so every football completion, field goal and extra point
        # parsed to None and was dropped — the column was mapped the whole
        # time, which is why this never looked like a mapping gap (#1990).
        for sep in ("-", "/"):
            if sep in value_str and not value_str.startswith(sep):
                parts = value_str.split(sep)
                if len(parts) == 2:
                    try:
                        made = float(parts[0])
                    except ValueError:
                        return None
                    return made if math.isfinite(made) else None

        try:
            value = float(value_str)
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    def _parse_scoring_plays(self, summary_data: dict) -> list[dict]:
        """Parse scoring plays from ESPN summary response.

        ESPN's /summary endpoint has a `scoringPlays` key with an array of plays:
        [{
            "type": {"text": "Three Point Jumper"},
            "text": "J. Tatum makes 24-foot three point jumper",
            "shortText": "J. Tatum 24' 3PT",
            "period": {"number": 1},
            "clock": {"displayValue": "9:42"},
            "homeScore": "3",
            "awayScore": "0",
            "team": {"id": "2"}
        }]

        Returns a list of parsed play dicts ready for storage.
        """
        plays = []
        for play in summary_data.get("scoringPlays", []):
            try:
                description = play.get("text", "")
                short_text = play.get("shortText", "")
                play_type = ""
                type_data = play.get("type")
                if isinstance(type_data, dict):
                    play_type = type_data.get("text", "")
                elif isinstance(type_data, str):
                    play_type = type_data

                period_data = play.get("period", {})
                period_num = period_data.get("number") if isinstance(period_data, dict) else None

                clock_data = play.get("clock", {})
                clock_display = clock_data.get("displayValue", "") if isinstance(clock_data, dict) else ""

                home_score_str = play.get("homeScore", "")
                away_score_str = play.get("awayScore", "")
                # #5140: a score of 0 is a score. `if x` turned an integer 0 into None,
                # and a None side is what makes the wall-clock lookup miss.
                home_score = int(home_score_str) if home_score_str not in ("", None) else None
                away_score = int(away_score_str) if away_score_str not in ("", None) else None

                # Team info
                team_data = play.get("team", {})
                team_name = ""
                if isinstance(team_data, dict):
                    team_name = team_data.get("displayName", "") or team_data.get("shortDisplayName", "") or ""

                plays.append({
                    "description": description,
                    "short_text": short_text,
                    "type": play_type,
                    "period": period_num,
                    "clock": clock_display,
                    "home_score": home_score,
                    "away_score": away_score,
                    "team": team_name,
                })
            except Exception as e:
                logger.debug(f"Error parsing scoring play: {e}")
                continue

        return plays

    async def get_team_roster(self, sport_key: str, team_id: str) -> Optional[list[dict]]:
        """
        Fetch roster for an ESPN team.

        Args:
            sport_key: Our internal sport key (e.g., "basketball_nba")
            team_id: ESPN team ID

        Returns:
            List of {"name": str, "position": str|None} dicts, or ``None`` when
            ESPN did not answer (authority dark — keep the stored roster).
        """
        path = self._get_espn_path(sport_key)
        if not path:
            return []

        sport, league = path
        url = f"{ESPN_API_BASE}/{sport}/{league}/teams/{team_id}/roster"

        try:
            data = await self._get(url)
        except ESPNAuthorityDark:
            return None
        if not data:
            return []

        athletes = []
        for group in data.get("athletes", []):
            # Grouped format: {"position": "Guards", "items": [...]}
            if isinstance(group, dict) and "items" in group:
                items = group["items"]
            else:
                # Flat format or single athlete dict
                items = [group] if isinstance(group, dict) else []
            for athlete in items:
                name = athlete.get("fullName") or athlete.get("displayName")
                if name:
                    pos = athlete.get("position", {})
                    pos_abbrev = pos.get("abbreviation") if isinstance(pos, dict) else None
                    entry: dict = {"name": name, "position": pos_abbrev}
                    # Extract ESPN player ID and headshot URL
                    athlete_id = str(athlete.get("id", "")) if athlete.get("id") else None
                    if athlete_id:
                        entry["espn_id"] = athlete_id
                    headshot = athlete.get("headshot", {})
                    headshot_href = headshot.get("href") if isinstance(headshot, dict) else None
                    if headshot_href:
                        entry["headshot"] = headshot_href
                    athletes.append(entry)

        logger.info(f"ESPN roster: {len(athletes)} players for team {team_id} ({sport_key})")
        return athletes

    async def search_teams(
        self,
        query: str,
        sport_key: Optional[str] = None,
    ) -> Optional[list[ESPNTeam]]:
        """
        Search for teams by name.

        Args:
            query: Search query
            sport_key: Optional sport to filter by

        Returns:
            List of matching ESPNTeam objects, or ``None`` when ESPN did not
            answer for the requested sport. In the all-sports case a dark sport
            is skipped rather than failing the whole search — a partial result
            is still an answer for the sports that did reply.
        """
        if sport_key:
            teams = await self.get_teams(sport_key)
            if teams is None:
                return None
            query_lower = query.lower()
            return [
                t for t in teams
                if query_lower in (t.name or "").lower()
                or query_lower in (t.display_name or "").lower()
                or query_lower in (t.nickname or "").lower()
                or query_lower in (t.abbreviation or "").lower()
            ]
        else:
            # Search across multiple sports
            results = []
            for key in SPORT_LEAGUE_MAP.keys():
                teams = await self.get_teams(key)
                if teams is None:
                    continue
                query_lower = query.lower()
                for t in teams:
                    if (
                        query_lower in (t.name or "").lower()
                        or query_lower in (t.display_name or "").lower()
                        or query_lower in (t.nickname or "").lower()
                    ):
                        results.append(t)
            return results


# Singleton instance
_espn_service: Optional[ESPNAPIService] = None


def get_espn_service() -> ESPNAPIService:
    """Get or create the ESPN API service singleton."""
    global _espn_service
    if _espn_service is None:
        _espn_service = ESPNAPIService()
    return _espn_service
