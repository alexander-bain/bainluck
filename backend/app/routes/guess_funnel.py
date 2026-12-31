"""100% cookieless, privacy-safe first-party Daily Challenge funnel & UTM attribution (#16556).

Stores ONLY aggregate integer counters per Pacific day inside the existing
``durable_snapshots`` table (zero schema migration required), keyed by:
``(day_pt, utm_source, utm_medium, utm_campaign, utm_content, device_class, step)``

Privacy & safety invariants:
- ZERO cookies, ZERO user/session/device IDs, ZERO IP addresses, ZERO user-agent strings.
- Strict Pydantic ``extra="forbid"`` rejects any unexpected/identifying fields.
- Strict lowercase allowlist sanitizer collapses missing/invalid ``utm_source`` to
  ``"direct"`` and missing/invalid other tags to ``"none"``.
- Hard per-day cardinality cap (``MAX_DISTINCT_KEYS_PER_DAY = 250``) collapses any
  unseen UTM 5-tuple once the cap is hit into ``other|other|other|other|<device>``
  so query-string spam cannot bloat storage.
- Public write endpoint ``POST /api/guess/funnel/event`` is deliberately NOT in
  ``_EXEMPT_PREFIXES`` so the global anonymous rate limiter applies.
- Admin read endpoint ``GET /api/admin/analytics/daily-funnel`` requires
  ``admin_account_identity`` + ``_check_admin_secret(..., allow_readonly=True)``.
- Conversion ratios compare aggregate step event counts rather than unique
  visitors (a returning tab records a fresh ``landing`` event).
- ``card_1_tap`` is the first tap on a card 1 answer; ``card_1`` is that answer
  locked in; ``card_2``, ``card_3`` and ``card_4`` are those cards locked in;
  ``share`` is a completed native
  share or link copy from the Daily results screen (tracked separately from
  ``board_posted``); ``question_share`` is card 1 sent to a friend on its own.
  Friends who open that link land on ``utm_source=share utm_content=one_question``,
  or on ``one_question_back`` when they had already answered that card. A
  ``question_share`` on one of those rows is a friend passing it on; whoever opens
  that link lands on ``one_question_passed_on``. From an ad visitor it can also be any of the
  first five cards, sent from an answer that had just surprised them: those friends land on
  ``card_surprise``. An ad's own question, asked before the day's cards, can be sent too: those
  friends land on ``ask_rival``, or on ``ask_rival_passed_on`` when a friend passed it on. Their
  ``card_1`` is that question. A friend can send their five-card score back: whoever opens that
  link lands on ``score_back``.
  Days stored before these steps existed read as 0.
- Each stored count also writes one ``daily_funnel_count`` line to the private
  server log with that campaign row's running totals for the Pacific day. It
  holds the same aggregate values as the snapshot and nothing else, so a
  scheduled report can read them without an admin sign-in.
- ``five_card_result`` is a paid-ad visitor reaching the result shown after five
  cards; ``five_card_share`` is one of the five sent to a friend from that screen.
  Neither is a finish: ``card_15_finish`` still means all fifteen cards. A friend who
  opens that link lands on their own row, ``utm_source=share``
  ``utm_content=five_card_surprise`` (``five_card_question`` while it sent card 1
  only, ``five_card`` while it sent the whole game). ``_b`` or ``_c`` on the end says
  which version of the invitation sent it. That screen stopped asking on December 31, 2026
  (nobody had sent one), so later days read 0 there. ``_bar``
  says that the sender was in no such version but in ``after_five_2``, version b, and ``_other``
  that nobody was counted for it, as in a new tab or a preview. For ``_b`` on a
  phone, ``five_card_share`` is Messages opening with the text written, since whether it was
  sent stays on the phone: compare the friends who arrive. When it was one of cards 2 to 5
  they answer it before the game, and that answer is their ``card_1``.
  A row stored before these two steps existed never tracks them as a zero.
- ``five_card_app_seen`` is the small "Get the app" line under that same result, the first
  time it shows clear of the tab bar and the privacy banner, or is tapped before that;
  ``five_card_app_tap`` is a tap on it, so no page load has a tap without a sighting.
  The line is drawn only where the App Store link is reported to open (an Apple device,
  not inside Instagram's browser), so set taps against ``five_card_app_seen`` and not
  against ``five_card_result``. A result brought back by a reload is not counted as seen
  again unless it is tapped there. Neither says the app was installed: App Store Connect
  counts that, under the campaign ``web-five-card-get-the-app``.
- ``five_card_continue`` is Card 6 locked in on a visit that reached
  ``five_card_result``, so ``five_card_continue / five_card_result`` measures
  matched paid-checkpoint continuation without mixing in ordinary direct games.
- ``card_6`` is Card 6 locked in across all visits (separating general
  ``card_6 / card_5`` continuation from Round-2 slider survival
  ``card_10 / card_6``).
- ``results_card_share`` is reserved for a single highlight card shared from the
  fifteen-card results screen (distinct from full-game ``share`` and five-card
  ``five_card_share``). Until a live client action emits it, it stays in
  ``UNWIRED_FUNNEL_STEPS`` and reports ``null`` (unavailable) rather than ``0``.
  Pre-existing rows never backfill ``0`` for any newly added step.
- ``five_card_remind_seen`` and ``five_card_remind_tap`` are "Remind me tomorrow", which
  takes that line's place on Android and in Instagram's browser on an iPhone, counted the
  same way. A tap opens a calendar with the note filled in and does not say it was saved.
  Someone who opens the game from the note lands on ``utm_source=calendar``.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import logging
import re
from typing import Any, Dict, List, Literal, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes.admin_utils import _check_admin_secret, admin_account_identity
from app.services import get_db, get_db_rw
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    publish_cas_snapshot,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.log_safe import log_safe

logger = logging.getLogger(__name__)

_PT_TZ = ZoneInfo("America/Los_Angeles")

router = APIRouter(prefix="/api/guess/funnel", tags=["Guess Funnel"])
admin_router = APIRouter(prefix="/api/admin/analytics", tags=["Admin Analytics"])

DAILY_FUNNEL_STEPS: Tuple[str, ...] = (
    "landing",
    "card_1_tap",
    "card_1",
    "card_2",
    "card_3",
    "card_4",
    "card_5",
    "five_card_result",
    "five_card_continue",
    "five_card_share",
    "card_6",
    "card_10",
    "card_15_finish",
    "board_posted",
    "share",
    "results_card_share",
    "question_share",
    "five_card_app_seen",
    "five_card_app_tap",
    "five_card_remind_seen",
    "five_card_remind_tap",
)
#: Steps accepted by the ingest schema whose live client action is not yet wired.
#: Kept out of automatic ``row_tracked_steps`` and reported as ``None`` rather than
#: ``0`` so unmeasured steps never masquerade as measured zeroes.
UNWIRED_FUNNEL_STEPS: frozenset[str] = frozenset({"results_card_share"})
WIRED_FUNNEL_STEPS: Tuple[str, ...] = tuple(
    s for s in DAILY_FUNNEL_STEPS if s not in UNWIRED_FUNNEL_STEPS
)
DAILY_FUNNEL_DEVICES: Tuple[str, ...] = ("mobile", "tablet", "desktop", "unknown")
PER_CARD_DROPOFF_SEQUENCE: Tuple[str, ...] = (
    "card_1",
    "card_2",
    "card_5",
    "card_10",
    "card_15_finish",
    "share",
)

DailyFunnelStep = Literal[
    "landing",
    "card_1_tap",
    "card_1",
    "card_2",
    "card_3",
    "card_4",
    "card_5",
    "five_card_result",
    "five_card_continue",
    "five_card_share",
    "card_6",
    "card_10",
    "card_15_finish",
    "board_posted",
    "share",
    "results_card_share",
    "question_share",
    "five_card_app_seen",
    "five_card_app_tap",
    "five_card_remind_seen",
    "five_card_remind_tap",
]
DailyFunnelDevice = Literal["mobile", "tablet", "desktop", "unknown"]

DAILY_FUNNEL_SNAPSHOT_PREFIX = "daily-funnel-utm:"
DAILY_FUNNEL_SCHEMA_VERSION = "1"
MAX_DISTINCT_KEYS_PER_DAY = 250
MAX_CAS_RETRIES = 6

DEFAULT_SOURCE = "direct"
DEFAULT_TAG = "none"
OVERFLOW_TAG = "other"
_UTM_SAFE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_pt() -> date:
    return _now_utc().astimezone(_PT_TZ).date()


def snapshot_identity_for_day(day_pt: date) -> str:
    return f"{DAILY_FUNNEL_SNAPSHOT_PREFIX}{day_pt.isoformat()}"


def sanitize_utm_tag(raw: Optional[str], fallback: str) -> str:
    if not isinstance(raw, str):
        return fallback
    cleaned = raw.strip().lower()
    if not cleaned or not _UTM_SAFE_RE.match(cleaned):
        return fallback
    return cleaned


def _compose_dim_key(
    utm_source: str,
    utm_medium: str,
    utm_campaign: str,
    utm_content: str,
    device_class: str,
) -> str:
    return f"{utm_source}|{utm_medium}|{utm_campaign}|{utm_content}|{device_class}"


def _parse_dim_key(dim_key: str) -> Optional[Tuple[str, str, str, str, str]]:
    parts = str(dim_key).split("|")
    if len(parts) != 5:
        return None
    src, med, camp, content, dev = parts
    if dev not in DAILY_FUNNEL_DEVICES:
        return None
    return (src, med, camp, content, dev)


def _pct(numerator: int, denominator: int) -> Optional[float]:
    if denominator <= 0:
        return None
    return round((numerator / denominator) * 100.0, 1)


def _rates_for_counts(counts: Dict[str, int]) -> Dict[str, Optional[float]]:
    landing = counts.get("landing", 0)
    card_1_tap = counts.get("card_1_tap", 0)
    card_1 = counts.get("card_1", 0)
    card_2 = counts.get("card_2", 0)
    card_5 = counts.get("card_5", 0)
    card_10 = counts.get("card_10", 0)
    finish = counts.get("card_15_finish", 0)
    board = counts.get("board_posted", 0)
    share = counts.get("share", 0)
    return {
        "landing_to_card_1_tap": _pct(card_1_tap, landing),
        "landing_to_card_1": _pct(card_1, landing),
        "card_1_to_card_2": _pct(card_2, card_1),
        "card_2_to_card_5": _pct(card_5, card_2),
        "card_1_to_card_5": _pct(card_5, card_1),
        "card_5_to_card_10": _pct(card_10, card_5),
        "card_10_to_finish": _pct(finish, card_10),
        "finish_to_board": _pct(board, finish),
        "finish_to_share": _pct(share, finish),
        "landing_to_finish": _pct(finish, landing),
        "landing_to_board": _pct(board, landing),
        "landing_to_share": _pct(share, landing),
    }


def _tracked_steps_for_row(
    step_map: Dict[str, Any],
    *,
    dim_key: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> set[str]:
    """Return full-window tracked funnel steps for a single stored row dict.

    When a snapshot carries explicit ``row_tracked_steps`` (written whenever a
    day snapshot is upgraded mid-day or created post-upgrade), trust the frozen
    full-window list for ``dim_key`` so post-upgrade events added to a legacy
    row never retroactively mark pre-upgrade steps fully measured.

    For legacy snapshots without ``row_tracked_steps``, fall back to key
    presence on ``step_map`` so a genuine measured zero (key present with value
    ``0``) stays distinct from a pre-tracking step (key absent).
    """
    raw_row_tracked = (
        payload.get("row_tracked_steps") if isinstance(payload, dict) else None
    )
    if dim_key is not None and isinstance(raw_row_tracked, dict):
        explicit = raw_row_tracked.get(dim_key)
        if isinstance(explicit, list):
            return {
                s
                for s in explicit
                if isinstance(s, str)
                and s in DAILY_FUNNEL_STEPS
                and s not in UNWIRED_FUNNEL_STEPS
            }
    return {
        s
        for s in DAILY_FUNNEL_STEPS
        if s in step_map and s not in UNWIRED_FUNNEL_STEPS
    }


def _matched_pair_pct(
    day_records: List[Dict[str, Any]],
    numerator_step: str,
    denominator_step: str,
) -> Optional[float]:
    """Compute ``numerator / denominator`` across only days tracking both steps."""
    matched = [
        rec
        for rec in day_records
        if numerator_step in rec["tracked_steps"]
        and denominator_step in rec["tracked_steps"]
    ]
    if not matched:
        return None
    num = sum(rec["counts"].get(numerator_step, 0) for rec in matched)
    den = sum(rec["counts"].get(denominator_step, 0) for rec in matched)
    return _pct(num, den)


def _matched_sum_pair_pct(
    day_records: List[Dict[str, Any]],
    numerator_steps: Tuple[str, ...],
    denominator_step: str,
) -> Optional[float]:
    """Compute ``sum(numerator_steps) / denominator_step`` across days tracking all required steps."""
    required = set(numerator_steps) | {denominator_step}
    matched = [
        rec
        for rec in day_records
        if required.issubset(rec["tracked_steps"])
    ]
    if not matched:
        return None
    num = sum(
        sum(max(0, int(rec["counts"].get(step, 0) or 0)) for step in numerator_steps)
        for rec in matched
    )
    den = sum(max(0, int(rec["counts"].get(denominator_step, 0) or 0)) for rec in matched)
    return _pct(num, den)


#: The Pacific day the score screen stopped offering a friend link (#17055). From then on nobody
#: could send one, so ``five_card_share`` against ``five_card_result`` is worked out only from the
#: days before it, when it was offered all day. The counts themselves are kept for every day.
FIVE_CARD_SHARE_ENDED = date(2026, 12, 31)


def _offered_friend_link(rec: Dict[str, Any]) -> bool:
    """Whether the score screen offered its friend link through the whole of this day."""
    return str(rec["day_pt"]) < FIVE_CARD_SHARE_ENDED.isoformat()


_STAGE_1_STEPS = frozenset(
    {"landing", "card_5", "five_card_result", "five_card_continue", "five_card_share", "card_6", "card_10"}
)
_STAGE_2_WIRED_STEPS = frozenset({"card_5", "card_6", "card_15_finish", "share"})


def compute_checkpoint_bridge(
    day_records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute the two-stage 5-card -> 15-card checkpoint scorecard over matched tracked days.

    - ``round_2_continuation_from_five_card_result`` divides ``five_card_continue``
      (visits that reached ``five_card_result`` and continued to Card 6) by
      ``five_card_result``, preventing unmatched organic/direct ``card_6`` visits
      from inflating paid continuation above 100%.
    - ``results_total_share_rate`` stays ``None`` while ``results_card_share`` is
      unwired/untracked rather than reading ``0`` without a measurement.
    - Pre-existing day rows missing newly added steps yield ``None`` for ratios that
      require them rather than backfilling zeros.
    - ``five_card_share_rate`` leaves out the days from ``FIVE_CARD_SHARE_ENDED`` on, when the
      score screen no longer offered the link: ``None`` when no other day is in the window.
    """
    stage_1_measured_days = sum(
        1 for rec in day_records if _STAGE_1_STEPS.issubset(rec["tracked_steps"])
    )
    stage_2_measured_days = sum(
        1 for rec in day_records if _STAGE_2_WIRED_STEPS.issubset(rec["tracked_steps"])
    )
    return {
        "stage_1_five_card": {
            "five_card_completion_rate": _matched_pair_pct(day_records, "card_5", "landing"),
            "round_2_continuation_from_five_card_result": _matched_pair_pct(
                day_records, "five_card_continue", "five_card_result"
            ),
            "round_2_continuation_from_card_5": _matched_pair_pct(
                day_records, "card_6", "card_5"
            ),
            "round_2_survival_rate": _matched_pair_pct(day_records, "card_10", "card_6"),
            "five_card_share_rate": _matched_pair_pct(
                [rec for rec in day_records if _offered_friend_link(rec)],
                "five_card_share",
                "five_card_result",
            ),
            "measured_days": stage_1_measured_days,
        },
        "stage_2_fifteen_card": {
            "full_finish_from_card_5": _matched_pair_pct(
                day_records, "card_15_finish", "card_5"
            ),
            "full_finish_from_card_6": _matched_pair_pct(
                day_records, "card_15_finish", "card_6"
            ),
            "results_total_share_rate": _matched_sum_pair_pct(
                day_records, ("share", "results_card_share"), "card_15_finish"
            ),
            "measured_days": stage_2_measured_days,
        },
    }


def _matched_rates_for_days(
    day_records: List[Dict[str, Any]],
) -> Dict[str, Optional[float]]:
    return {
        "landing_to_card_1_tap": _matched_pair_pct(day_records, "card_1_tap", "landing"),
        "landing_to_card_1": _matched_pair_pct(day_records, "card_1", "landing"),
        "card_1_to_card_2": _matched_pair_pct(day_records, "card_2", "card_1"),
        "card_2_to_card_5": _matched_pair_pct(day_records, "card_5", "card_2"),
        "card_1_to_card_5": _matched_pair_pct(day_records, "card_5", "card_1"),
        "card_5_to_card_10": _matched_pair_pct(day_records, "card_10", "card_5"),
        "card_10_to_finish": _matched_pair_pct(day_records, "card_15_finish", "card_10"),
        "finish_to_board": _matched_pair_pct(day_records, "board_posted", "card_15_finish"),
        "finish_to_share": _matched_pair_pct(day_records, "share", "card_15_finish"),
        "landing_to_finish": _matched_pair_pct(day_records, "card_15_finish", "landing"),
        "landing_to_board": _matched_pair_pct(day_records, "board_posted", "landing"),
        "landing_to_share": _matched_pair_pct(day_records, "share", "landing"),
    }


# --- one row for each ad (#15273, ruling 916) -----------------------------------------------------
#
# An ad's link carries its campaign in ``utm_campaign`` and the ad itself (the "creative") in
# ``utm_content``. The rows above keep those apart but also split each ad by device, and their
# rates are measured from the landing. To compare ads the owner's rule is narrower: each step
# against the step before it, over only the Pacific days that measured both.
#
# ``PAID_FLOW_SINCE`` is the first whole Pacific day on the paid flow as it is now. What a paid
# visitor sees changed on Mon Dec 28, 2026 PT (both answers clear on card 2, #16866, and the
# result after five cards, #16872) and again early on Tue Dec 29 PT (answers kept in reach on
# short phones and a reload going back to the card, #16895, merged 12:39 AM). On Thu Dec 31 PT
# the two older friend links came off card 1 and the score (#17055). A window that reaches back
# before this day mixes an older flow with the present one, and the page says so.
# Move this day, and the page's copy of it, when the paid flow next changes.
PAID_FLOW_SINCE = date(2027, 1, 1)

#: A paid ad's link, by the same test the page uses to open on card 1
#: (``frontend/lib/guess/adLink.ts``): ``utm_medium`` is ``paid`` or starts ``paid_`` / ``paid-``.
#: Tags are stored trimmed and in lower case. Only these rows are "ads" below: a direct visit,
#: a friend's link or a social post with the same campaign or ad tag is other traffic, and it
#: never sees the score after five cards.
_PAID_MEDIUM_RE = re.compile(r"^paid(?:[_-]|$)")


def is_paid_medium(utm_medium: str) -> bool:
    return bool(_PAID_MEDIUM_RE.match((utm_medium or "").strip().lower()))


#: Pairs that are shown with their counts but given no share and never named as a drop,
#: because not everyone counted at the first step can take the second, and nothing stored
#: says how many could.
#:
#: - ``landing`` to ``card_1_tap``: a landing is counted every time the ad's link opens,
#:   also on a reload and on a return to a game already begun (an ordinary save or a paid
#:   one, carried on at card 2, 3, 4 or 5). Those visits have no first tap left to make.
#: - ``card_5`` to ``five_card_result``: the score after five cards is offered only to a
#:   game that began from a paid link and is on today's cards. ``card_5`` under an ad's tags
#:   also counts a game begun another way and carried on through the ad's link.
#:
#: Between cards the step before is always one whose players can all take the next, so
#: those shares stay. A game carried on joins at the card it had reached, which can make a
#: share between cards read high, never low.
PAIRS_WITHOUT_A_KNOWN_SHARE: frozenset = frozenset(
    {("landing", "card_1_tap"), ("card_5", "five_card_result")}
)

#: A paid visitor's steps in the order they happen. Counts are stored for every one of them.
PAID_AD_SEQUENCE: Tuple[str, ...] = (
    "landing",
    "card_1_tap",
    "card_1",
    "card_2",
    "card_3",
    "card_4",
    "card_5",
    "five_card_result",
    "five_card_share",
)


def _adjacent_transitions(
    day_records: List[Dict[str, Any]],
    sequence: Tuple[str, ...] = PAID_AD_SEQUENCE,
) -> List[Dict[str, Any]]:
    """Each step of ``sequence`` against the one before it, on the days that measured both.

    A day on which either step was not yet counted is left out of that pair on both sides,
    so a step that started being counted later is never read as a drop. A pair that no day
    measured is ``available: False`` with no numbers. A pair in
    ``PAIRS_WITHOUT_A_KNOWN_SHARE`` keeps its counts and is ``comparable: False`` with no
    share. The friend link also leaves out the days from ``FIVE_CARD_SHARE_ENDED`` on, on both
    sides, and says so in ``ended_on``. These are event counts, not people.
    """
    out: List[Dict[str, Any]] = []
    for from_step, to_step in zip(sequence, sequence[1:]):
        comparable = (from_step, to_step) not in PAIRS_WITHOUT_A_KNOWN_SHARE
        ended = to_step == "five_card_share"
        ended_on = {"ended_on": FIVE_CARD_SHARE_ENDED.isoformat()} if ended else {}
        active = [
            i
            for i, rec in enumerate(day_records)
            if rec["counts"].get(from_step, 0) > 0 or rec["counts"].get(to_step, 0) > 0
        ]
        both_at = {
            i
            for i, rec in enumerate(day_records)
            if from_step in rec["tracked_steps"]
            and to_step in rec["tracked_steps"]
            and (not ended or _offered_friend_link(rec))
        }
        both = [day_records[i] for i in sorted(both_at)]
        measured = [i for i in active if i in both_at]
        excluded_days = len(active) - len(measured)
        if not both:
            out.append(
                {
                    "from_step": from_step,
                    "to_step": to_step,
                    "from_count": 0,
                    "to_count": 0,
                    "retain_pct": None,
                    "available": False,
                    "comparable": comparable,
                    "measured_days": 0,
                    "excluded_days": excluded_days,
                    **ended_on,
                }
            )
            continue
        from_count = sum(max(0, int(rec["counts"].get(from_step, 0) or 0)) for rec in both)
        to_count = sum(max(0, int(rec["counts"].get(to_step, 0) or 0)) for rec in both)
        out.append(
            {
                "from_step": from_step,
                "to_step": to_step,
                "from_count": from_count,
                "to_count": to_count,
                "retain_pct": _pct(to_count, from_count) if comparable else None,
                "available": True,
                "comparable": comparable,
                "measured_days": len(measured),
                "excluded_days": excluded_days,
                **ended_on,
            }
        )
    return out


def _creative_rows(
    creative_days: Dict[Tuple[str, str, str, str], Dict[str, Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """One row for each ad: its counts over the window and each step against the one before."""
    rows: List[Dict[str, Any]] = []
    for (src, med, camp, content), by_day in creative_days.items():
        records = [by_day[day] for day in sorted(by_day)]
        counts = {step: 0 for step in DAILY_FUNNEL_STEPS}
        for rec in records:
            for step in DAILY_FUNNEL_STEPS:
                counts[step] += max(0, int(rec["counts"].get(step, 0) or 0))
        active_days = sorted(
            rec["day_pt"]
            for rec in records
            if any(rec["counts"].get(step, 0) > 0 for step in DAILY_FUNNEL_STEPS)
        )
        rows.append(
            {
                "utm_source": src,
                "utm_medium": med,
                "utm_campaign": camp,
                "utm_content": content,
                "counts": counts,
                "transitions": _adjacent_transitions(records),
                "active_days": len(active_days),
                "first_day": active_days[0] if active_days else None,
                "last_day": active_days[-1] if active_days else None,
                "days_before_paid_flow": sum(
                    1 for day in active_days if day < PAID_FLOW_SINCE.isoformat()
                ),
            }
        )
    rows.sort(
        key=lambda r: (
            -r["counts"]["landing"],
            -r["counts"]["card_5"],
            r["utm_source"],
            r["utm_campaign"],
            r["utm_content"],
        )
    )
    return rows


def _transition_entry(
    from_step: str,
    to_step: str,
    from_count: int,
    to_count: int,
    *,
    available: bool,
    measured_days: int,
    excluded_days: int,
) -> Dict[str, Any]:
    if not available:
        return {
            "from_step": from_step,
            "to_step": to_step,
            "from_count": 0,
            "to_count": 0,
            "drop_count": 0,
            "retain_pct": None,
            "drop_pct": None,
            "available": False,
            "measured_days": 0,
            "excluded_days": excluded_days,
        }
    if from_count > 0:
        drop_count = max(0, from_count - to_count)
        retain_pct = _pct(to_count, from_count)
        drop_pct = round(max(0.0, ((from_count - to_count) / from_count) * 100.0), 1)
    else:
        drop_count = 0
        retain_pct = None
        drop_pct = None
    return {
        "from_step": from_step,
        "to_step": to_step,
        "from_count": from_count,
        "to_count": to_count,
        "drop_count": drop_count,
        "retain_pct": retain_pct,
        "drop_pct": drop_pct,
        "available": True,
        "measured_days": measured_days,
        "excluded_days": excluded_days,
    }


def _pick_biggest_drop(
    transitions: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    biggest_drop: Optional[Dict[str, Any]] = None
    for entry in transitions:
        if not entry.get("available", True):
            continue
        drop_pct = entry.get("drop_pct")
        drop_count = entry.get("drop_count", 0)
        if drop_pct is not None and drop_pct > 0:
            if biggest_drop is None or (
                drop_pct > biggest_drop["drop_pct"]
                or (
                    drop_pct == biggest_drop["drop_pct"]
                    and drop_count > biggest_drop["drop_count"]
                )
            ):
                biggest_drop = entry
    return biggest_drop


def compute_per_card_dropoff(
    counts: Dict[str, int],
    *,
    day_records: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build adjacent Card 1 -> Card 2 -> Card 5 -> Card 10 -> Card 15 -> Share drop-offs.

    When ``day_records`` is provided (each with ``day_pt``, ``counts``, and
    ``tracked_steps``), comparisons use the same measured days on both sides:
    - If at least one day tracks all six steps, all transitions use that common
      measured window so mixed pre-tracking days cannot distort ``biggest_drop``.
    - If no day tracks all six steps (e.g. older pre-tracking snapshots), each
      transition uses only days where both of its steps were tracked, and pairs
      with zero measured days are marked ``available=False`` and excluded from
      ``biggest_drop``.
    - Days with zero counts across the sequence (missing/inactive days) do not
      trigger pre-tracking warnings; days with a measured zero on a tracked day
      remain included.
    """
    transitions: List[Dict[str, Any]] = []

    if day_records is None:
        has_any = any(max(0, int(counts.get(s, 0) or 0)) > 0 for s in PER_CARD_DROPOFF_SEQUENCE)
        for idx in range(len(PER_CARD_DROPOFF_SEQUENCE) - 1):
            from_step = PER_CARD_DROPOFF_SEQUENCE[idx]
            to_step = PER_CARD_DROPOFF_SEQUENCE[idx + 1]
            from_count = max(0, int(counts.get(from_step, 0) or 0))
            to_count = max(0, int(counts.get(to_step, 0) or 0))
            transitions.append(
                _transition_entry(
                    from_step,
                    to_step,
                    from_count,
                    to_count,
                    available=True,
                    measured_days=1 if has_any else 0,
                    excluded_days=0,
                )
            )
        return {
            "steps": list(PER_CARD_DROPOFF_SEQUENCE),
            "transitions": transitions,
            "biggest_drop": _pick_biggest_drop(transitions),
            "comparison_scope": "aggregate",
            "measured_days": 1 if has_any else 0,
            "excluded_days": 0,
            "has_unmeasured_days": False,
            "tracked_days": [],
            "untracked_days": [],
        }

    full_seq = set(PER_CARD_DROPOFF_SEQUENCE)
    data_days = [
        rec
        for rec in day_records
        if any(rec["counts"].get(s, 0) > 0 for s in PER_CARD_DROPOFF_SEQUENCE)
    ]
    common_days = [
        rec for rec in day_records if full_seq.issubset(rec["tracked_steps"])
    ]
    common_data_days = [
        rec for rec in data_days if full_seq.issubset(rec["tracked_steps"])
    ]
    untracked_data_days = [
        rec for rec in data_days if not full_seq.issubset(rec["tracked_steps"])
    ]

    if common_days:
        excluded_count = len(untracked_data_days)
        for idx in range(len(PER_CARD_DROPOFF_SEQUENCE) - 1):
            from_step = PER_CARD_DROPOFF_SEQUENCE[idx]
            to_step = PER_CARD_DROPOFF_SEQUENCE[idx + 1]
            from_count = sum(max(0, int(rec["counts"].get(from_step, 0) or 0)) for rec in common_days)
            to_count = sum(max(0, int(rec["counts"].get(to_step, 0) or 0)) for rec in common_days)
            transitions.append(
                _transition_entry(
                    from_step,
                    to_step,
                    from_count,
                    to_count,
                    available=True,
                    measured_days=len(common_data_days),
                    excluded_days=excluded_count,
                )
            )
        return {
            "steps": list(PER_CARD_DROPOFF_SEQUENCE),
            "transitions": transitions,
            "biggest_drop": _pick_biggest_drop(transitions),
            "comparison_scope": "common_window",
            "measured_days": len(common_data_days),
            "excluded_days": excluded_count,
            "has_unmeasured_days": excluded_count > 0,
            "tracked_days": sorted(rec["day_pt"] for rec in common_data_days),
            "untracked_days": sorted(rec["day_pt"] for rec in untracked_data_days),
        }

    # No day tracks all six steps (e.g., pre-tracking snapshots / old days only).
    for idx in range(len(PER_CARD_DROPOFF_SEQUENCE) - 1):
        from_step = PER_CARD_DROPOFF_SEQUENCE[idx]
        to_step = PER_CARD_DROPOFF_SEQUENCE[idx + 1]
        pair_days = [
            rec
            for rec in day_records
            if from_step in rec["tracked_steps"] and to_step in rec["tracked_steps"]
        ]
        pair_data_days = [
            rec
            for rec in pair_days
            if rec["counts"].get(from_step, 0) > 0 or rec["counts"].get(to_step, 0) > 0
        ]
        pair_excluded = [
            rec
            for rec in data_days
            if not (from_step in rec["tracked_steps"] and to_step in rec["tracked_steps"])
        ]
        if not pair_days:
            transitions.append(
                _transition_entry(
                    from_step,
                    to_step,
                    0,
                    0,
                    available=False,
                    measured_days=0,
                    excluded_days=len(pair_excluded),
                )
            )
            continue
        from_count = sum(max(0, int(rec["counts"].get(from_step, 0) or 0)) for rec in pair_days)
        to_count = sum(max(0, int(rec["counts"].get(to_step, 0) or 0)) for rec in pair_days)
        transitions.append(
            _transition_entry(
                from_step,
                to_step,
                from_count,
                to_count,
                available=True,
                measured_days=len(pair_data_days),
                excluded_days=len(pair_excluded),
            )
        )
    return {
        "steps": list(PER_CARD_DROPOFF_SEQUENCE),
        "transitions": transitions,
        "biggest_drop": _pick_biggest_drop(transitions),
        "comparison_scope": "available_pairs",
        "measured_days": 0,
        "excluded_days": len(untracked_data_days),
        "has_unmeasured_days": len(untracked_data_days) > 0,
        "tracked_days": [],
        "untracked_days": sorted(rec["day_pt"] for rec in untracked_data_days),
    }


def _empty_step_counts() -> Dict[str, int]:
    return {step: 0 for step in DAILY_FUNNEL_STEPS}


def _empty_wired_step_counts() -> Dict[str, int]:
    return {step: 0 for step in WIRED_FUNNEL_STEPS}


def _counts_with_unwired_null(
    counts: Dict[str, int],
    tracked_steps: set[str],
) -> Dict[str, Optional[int]]:
    """Return raw counts with unwired/untracked zero steps exposed as ``None`` (unavailable)."""
    out: Dict[str, Optional[int]] = {}
    for step in DAILY_FUNNEL_STEPS:
        val = int(counts.get(step, 0) or 0)
        if step in UNWIRED_FUNNEL_STEPS and step not in tracked_steps and val == 0:
            out[step] = None
        else:
            out[step] = val
    return out


def _apply_increment_to_payload(
    existing_payload: Optional[Dict[str, Any]],
    *,
    day_pt: date,
    utm_source: str,
    utm_medium: str,
    utm_campaign: str,
    utm_content: str,
    device_class: str,
    step: str,
) -> Tuple[Dict[str, Any], bool, str]:
    """Pure fold of one increment into a day's aggregate snapshot payload."""
    raw_rows = existing_payload.get("rows") if isinstance(existing_payload, dict) else None
    raw_row_tracked = (
        existing_payload.get("row_tracked_steps")
        if isinstance(existing_payload, dict)
        else None
    )
    rows: Dict[str, Dict[str, int]] = {}
    row_tracked_steps: Dict[str, List[str]] = {}
    if isinstance(raw_rows, dict):
        for k, v in raw_rows.items():
            if not isinstance(k, str) or not isinstance(v, dict):
                continue
            # Preserve only the keys that existed on each pre-existing row so
            # upgrading a snapshot mid-day never backfills 0 onto unmeasured
            # pre-upgrade groups or marks them tracked.
            rows[k] = {
                s: max(0, int(v.get(s, 0) or 0))
                for s in DAILY_FUNNEL_STEPS
                if s in v
            }
            # Freeze each pre-existing row's full-window coverage to what it
            # already tracked BEFORE any new post-upgrade step key is added.
            existing_tracked = (
                raw_row_tracked.get(k) if isinstance(raw_row_tracked, dict) else None
            )
            if isinstance(existing_tracked, list):
                row_tracked_steps[k] = [
                    s
                    for s in WIRED_FUNNEL_STEPS
                    if s in existing_tracked
                ]
            else:
                row_tracked_steps[k] = [
                    s for s in WIRED_FUNNEL_STEPS if s in v
                ]

    dim_key = _compose_dim_key(
        utm_source, utm_medium, utm_campaign, utm_content, device_class
    )
    capped = False
    if dim_key not in rows and len(rows) >= MAX_DISTINCT_KEYS_PER_DAY:
        dim_key = _compose_dim_key(
            OVERFLOW_TAG, OVERFLOW_TAG, OVERFLOW_TAG, OVERFLOW_TAG, device_class
        )
        capped = True

    bucket = rows.get(dim_key)
    if bucket is None:
        # Brand-new row initialized from zero post-upgrade tracks all wired steps.
        # Unwired steps (e.g. results_card_share) are never backfilled to 0.
        bucket = _empty_wired_step_counts()
        rows[dim_key] = bucket
        row_tracked_steps[dim_key] = list(WIRED_FUNNEL_STEPS)
    bucket[step] = bucket.get(step, 0) + 1

    common_tracked_steps = [
        s
        for s in WIRED_FUNNEL_STEPS
        if row_tracked_steps and all(s in ts for ts in row_tracked_steps.values())
    ]
    prev_capped = bool(existing_payload.get("capped", False)) if isinstance(existing_payload, dict) else False
    return (
        {
            "day_pt": day_pt.isoformat(),
            "distinct_keys": len(rows),
            "capped": prev_capped or capped,
            "tracked_steps": common_tracked_steps,
            "row_tracked_steps": row_tracked_steps,
            "rows": rows,
        },
        capped,
        dim_key,
    )


def _log_running_totals(
    *, day_pt: date, dim_key: str, step: str, counts: Dict[str, int]
) -> None:
    """Log one campaign row's running totals for the day, after they are stored.

    Totals only rise within a stored day, so a reader takes the highest value per
    row and day, and a lost or out-of-order line corrects itself on the row's next
    count. If a day's snapshot is ever rebuilt from empty, its totals restart.
    """
    parsed = _parse_dim_key(dim_key)
    if parsed is None:
        return
    src, med, camp, content, dev = parsed
    totals = " ".join(f"{s}={counts.get(s, 0)}" for s in WIRED_FUNNEL_STEPS)
    logger.info(
        "daily_funnel_count day_pt=%s utm_source=%s utm_medium=%s utm_campaign=%s "
        "utm_content=%s device=%s step=%s %s",
        day_pt.isoformat(),
        log_safe(src),
        log_safe(med),
        log_safe(camp),
        log_safe(content),
        log_safe(dev),
        log_safe(step),
        totals,
    )


class DailyFunnelEventIn(BaseModel):
    """Strict, privacy-safe aggregate increment payload (extra fields forbidden)."""

    model_config = ConfigDict(extra="forbid")

    step: DailyFunnelStep
    utm_source: Optional[str] = Field(default=None, max_length=120)
    utm_medium: Optional[str] = Field(default=None, max_length=120)
    utm_campaign: Optional[str] = Field(default=None, max_length=120)
    utm_content: Optional[str] = Field(default=None, max_length=120)
    device_class: Optional[DailyFunnelDevice] = "unknown"
    day_pt: Optional[date] = None

    @field_validator("day_pt")
    @classmethod
    def _validate_day_pt(cls, value: Optional[date]) -> Optional[date]:
        if value is None:
            return None
        today = _today_pt()
        if abs((value - today).days) > 1:
            raise ValueError("day_pt must be within one day of today (Pacific)")
        return value


@router.post("/event", status_code=202)
async def record_daily_funnel_event(
    body: DailyFunnelEventIn,
    db: AsyncSession = Depends(get_db_rw),
) -> Dict[str, Any]:
    """Increment one cookieless aggregate Daily funnel counter via CAS snapshot."""
    target_day = body.day_pt or _today_pt()
    utm_source = sanitize_utm_tag(body.utm_source, DEFAULT_SOURCE)
    utm_medium = sanitize_utm_tag(body.utm_medium, DEFAULT_TAG)
    utm_campaign = sanitize_utm_tag(body.utm_campaign, DEFAULT_TAG)
    utm_content = sanitize_utm_tag(body.utm_content, DEFAULT_TAG)
    device_class = body.device_class or "unknown"
    identity = snapshot_identity_for_day(target_day)

    last_status = "error"
    for _ in range(MAX_CAS_RETRIES):
        read = await read_snapshot(
            db,
            identity,
            expected_version=DAILY_FUNNEL_SCHEMA_VERSION,
            max_age_s=float("inf"),
        )
        if read.status == "unavailable":
            raise HTTPException(
                status_code=503,
                detail="Daily funnel storage is temporarily unavailable.",
            )
        existing_payload: Optional[Dict[str, Any]] = None
        expected_gen: Optional[int] = None
        if read.ok and read.envelope is not None and isinstance(read.envelope.payload, dict):
            existing_payload = read.envelope.payload
            expected_gen = read.envelope.generation
        elif read.status not in ("missing",):
            # Corrupt/version-mismatched envelope: log distinctly and still respect
            # expected_gen if present so we never silently stomp a concurrent valid write.
            logger.warning(
                "daily_funnel_utm write read returned status=%s for %s (generation=%s)",
                read.status,
                identity,
                read.envelope.generation if read.envelope is not None else None,
            )
            if read.envelope is not None:
                expected_gen = read.envelope.generation

        new_payload, capped, dim_key = _apply_increment_to_payload(
            existing_payload,
            day_pt=target_day,
            utm_source=utm_source,
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content=utm_content,
            device_class=device_class,
            step=body.step,
        )
        now = _now_utc()
        next_gen = generation_for(now)
        if expected_gen is not None and next_gen <= expected_gen:
            next_gen = expected_gen + 1

        envelope = DurableEnvelope.build(
            identity=identity,
            schema_version=DAILY_FUNNEL_SCHEMA_VERSION,
            payload=new_payload,
            generated_at=now,
            generation=next_gen,
            complete=True,
            source="guess_funnel",
        )
        result = await publish_cas_snapshot(
            db, envelope, expected_generation=expected_gen
        )
        last_status = str(result.get("status") or "error")
        if last_status == "ok":
            _log_running_totals(
                day_pt=target_day,
                dim_key=dim_key,
                step=body.step,
                counts=new_payload["rows"][dim_key],
            )
            return {
                "accepted": True,
                "day_pt": target_day.isoformat(),
                "step": body.step,
                "utm_source": utm_source,
                "capped": capped,
            }
        if last_status != STATUS_CAS_MISS:
            break

    logger.warning(
        "daily_funnel_utm CAS write did not succeed for %s (status=%s)",
        identity,
        last_status,
    )
    raise HTTPException(
        status_code=503,
        detail="Could not persist Daily funnel count right now.",
    )


@admin_router.get(
    "/daily-funnel",
    dependencies=[Depends(admin_account_identity)],
)
async def get_daily_funnel_summary(
    request: Request,
    days: int = Query(default=7, ge=1, le=30),
    end_day: Optional[date] = Query(default=None),
    utm_source: Optional[str] = Query(default=None, max_length=60),
    utm_campaign: Optional[str] = Query(default=None, max_length=60),
    utm_content: Optional[str] = Query(default=None, max_length=60),
    device_class: Optional[str] = Query(default=None, max_length=20),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Read cookieless aggregate Daily Challenge funnel counts for admin analytics."""
    if "secret" in request.query_params:
        raise HTTPException(
            status_code=403,
            detail="Query-string secret is not accepted; use Authorization: Bearer header.",
        )
    _check_admin_secret(None, request=request, allow_readonly=True)

    target_end = end_day or _today_pt()
    start_day = target_end - timedelta(days=days - 1)
    ordered_days = [start_day + timedelta(days=offset) for offset in range(days)]

    src_filter = sanitize_utm_tag(utm_source, "") if utm_source else ""
    camp_filter = sanitize_utm_tag(utm_campaign, "") if utm_campaign else ""
    # One ad (#15273). A value that is not a tag matches nothing, never everything.
    content_filter = sanitize_utm_tag(utm_content, "\x00") if utm_content else ""
    dev_filter = device_class.strip().lower() if device_class else ""
    if dev_filter and dev_filter not in DAILY_FUNNEL_DEVICES:
        dev_filter = ""

    available_sources: set[str] = set()
    available_campaigns: set[str] = set()
    available_contents: set[str] = set()
    available_devices: set[str] = set()
    capped_days: List[str] = []
    # (source, medium, campaign, content) -> day -> that ad's counts on every device that day.
    creative_days: Dict[Tuple[str, str, str, str], Dict[str, Dict[str, Any]]] = defaultdict(dict)

    summary_totals = _empty_step_counts()
    grouped_rows: Dict[Tuple[str, str, str, str, str], Dict[str, int]] = defaultdict(
        _empty_step_counts
    )
    grouped_day_records: Dict[Tuple[str, str, str, str, str], List[Dict[str, Any]]] = defaultdict(
        list
    )
    by_day_rows: List[Dict[str, Any]] = []
    day_records: List[Dict[str, Any]] = []

    for day in reversed(ordered_days):
        identity = snapshot_identity_for_day(day)
        read = await read_snapshot(
            db,
            identity,
            expected_version=DAILY_FUNNEL_SCHEMA_VERSION,
            max_age_s=float("inf"),
        )
        day_counts = _empty_step_counts()
        day_capped = False
        if read.status == "unavailable":
            logger.warning(
                "daily_funnel_utm read unavailable for %s",
                identity,
            )
            raise HTTPException(
                status_code=503,
                detail="Daily funnel storage is temporarily unavailable.",
            )
        if read.status == "missing":
            by_day_rows.append(
                {
                    "day_pt": day.isoformat(),
                    "counts": _counts_with_unwired_null(day_counts, set()),
                    "capped": day_capped,
                    "tracked_steps": [],
                    "checkpoint_bridge": compute_checkpoint_bridge([]),
                }
            )
            continue
        if not read.ok or read.envelope is None or not isinstance(read.envelope.payload, dict):
            logger.warning(
                "daily_funnel_utm read returned unreadable status=%s for %s",
                read.status,
                identity,
            )
            raise HTTPException(
                status_code=503,
                detail="Daily funnel snapshot could not be read.",
            )

        payload = read.envelope.payload
        day_capped = bool(payload.get("capped", False))
        if day_capped:
            capped_days.append(day.isoformat())
        raw_rows = payload.get("rows")
        day_tracked_steps: Optional[set[str]] = None
        if isinstance(raw_rows, dict):
            for dim_key, step_map in raw_rows.items():
                parsed = _parse_dim_key(dim_key)
                if parsed is None or not isinstance(step_map, dict):
                    continue
                src, med, camp, content, dev = parsed
                available_sources.add(src)
                if camp != DEFAULT_TAG:
                    available_campaigns.add(camp)
                available_devices.add(dev)
                # The ads to choose from are the paid ads of the source and campaign chosen.
                paid_link = is_paid_medium(med)
                if (
                    content != DEFAULT_TAG
                    and paid_link
                    and (not src_filter or src == src_filter)
                    and (not camp_filter or camp == camp_filter)
                ):
                    available_contents.add(content)

                if src_filter and src != src_filter:
                    continue
                if camp_filter and camp != camp_filter:
                    continue
                # Choosing an ad narrows the whole read to that paid ad. The same tag on a
                # friend's link or a social post is not the ad.
                if content_filter and (content != content_filter or not paid_link):
                    continue
                if dev_filter and dev != dev_filter:
                    continue

                # Evaluate step coverage strictly after filtering, intersecting
                # across matching rows so an unrelated post-upgrade row (e.g.
                # direct desktop) can never mark pre-upgrade paid rows tracked.
                row_tracked = _tracked_steps_for_row(
                    step_map, dim_key=dim_key, payload=payload
                )
                if day_tracked_steps is None:
                    day_tracked_steps = set(row_tracked)
                else:
                    day_tracked_steps.intersection_update(row_tracked)

                row_day_counts = _empty_step_counts()
                agg_bucket = grouped_rows[parsed]
                for step in DAILY_FUNNEL_STEPS:
                    val = max(0, int(step_map.get(step, 0) or 0))
                    if val == 0:
                        continue
                    row_day_counts[step] = val
                    agg_bucket[step] += val
                    day_counts[step] += val
                    summary_totals[step] += val
                grouped_day_records[parsed].append(
                    {
                        "day_pt": day.isoformat(),
                        "counts": row_day_counts,
                        "tracked_steps": row_tracked,
                    }
                )
                # The same ad on another device that day is the same ad: add the counts, and
                # call a step measured only where every one of its rows measured it.
                if not paid_link:
                    continue
                ad_day = creative_days[(src, med, camp, content)].get(day.isoformat())
                if ad_day is None:
                    creative_days[(src, med, camp, content)][day.isoformat()] = {
                        "day_pt": day.isoformat(),
                        "counts": dict(row_day_counts),
                        "tracked_steps": set(row_tracked),
                    }
                else:
                    for step, val in row_day_counts.items():
                        ad_day["counts"][step] += val
                    ad_day["tracked_steps"].intersection_update(row_tracked)

        resolved_day_tracked = day_tracked_steps if day_tracked_steps is not None else set()
        day_record = {
            "day_pt": day.isoformat(),
            "counts": day_counts,
            "tracked_steps": resolved_day_tracked,
        }
        day_records.append(day_record)
        by_day_rows.append(
            {
                "day_pt": day.isoformat(),
                "counts": _counts_with_unwired_null(day_counts, resolved_day_tracked),
                "capped": day_capped,
                "tracked_steps": [s for s in DAILY_FUNNEL_STEPS if s in resolved_day_tracked],
                "checkpoint_bridge": compute_checkpoint_bridge([day_record]),
            }
        )

    summary_tracked_set: set[str] = set()
    for rec in day_records:
        summary_tracked_set.update(rec["tracked_steps"])

    rows_payload = []
    for (src, med, camp, content, dev), counts in grouped_rows.items():
        row_recs = grouped_day_records[(src, med, camp, content, dev)]
        row_tracked_set: set[str] = set()
        for rec in row_recs:
            row_tracked_set.update(rec["tracked_steps"])
        rows_payload.append(
            {
                "utm_source": src,
                "utm_medium": med,
                "utm_campaign": camp,
                "utm_content": content,
                "device_class": dev,
                "counts": _counts_with_unwired_null(counts, row_tracked_set),
                "tracked_steps": [s for s in DAILY_FUNNEL_STEPS if s in row_tracked_set],
                "rates": _matched_rates_for_days(row_recs),
                "checkpoint_bridge": compute_checkpoint_bridge(row_recs),
            }
        )
    rows_payload.sort(
        key=lambda r: (
            -(r["counts"]["landing"] or 0),
            -(r["counts"]["card_15_finish"] or 0),
            r["utm_source"],
            r["utm_campaign"],
            r["device_class"],
        )
    )

    return {
        "window_days": days,
        # The choices this answer was made for, as the server took them: a page that still
        # shows an earlier answer while a new one loads labels it with these, not with what
        # is chosen now. A device that is not one of ours is ignored, so it is not echoed.
        "applied": {
            "days": days,
            "utm_source": src_filter or None,
            "utm_campaign": camp_filter or None,
            "utm_content": (
                (utm_content or "").strip().lower()[:60] or None
                if content_filter
                else None
            ),
            "device_class": dev_filter or None,
        },
        "start_day": start_day.isoformat(),
        "end_day": target_end.isoformat(),
        "summary_totals": _counts_with_unwired_null(summary_totals, summary_tracked_set),
        "tracked_steps": [s for s in DAILY_FUNNEL_STEPS if s in summary_tracked_set],
        "conversion_rates": _matched_rates_for_days(day_records),
        "checkpoint_bridge": compute_checkpoint_bridge(day_records),
        "per_card_dropoff": compute_per_card_dropoff(
            summary_totals, day_records=day_records
        ),
        "rows": rows_payload,
        "creatives": _creative_rows(creative_days),
        "creatives_scope": "paid_links",
        "pairs_without_a_known_share": [list(pair) for pair in sorted(PAIRS_WITHOUT_A_KNOWN_SHARE)],
        "paid_sequence": list(PAID_AD_SEQUENCE),
        "paid_flow_since": PAID_FLOW_SINCE.isoformat(),
        "five_card_share_ended": FIVE_CARD_SHARE_ENDED.isoformat(),
        "days_before_paid_flow": sum(1 for day in ordered_days if day < PAID_FLOW_SINCE),
        "by_day": by_day_rows,
        "filters": {
            "utm_sources": sorted(available_sources),
            "utm_campaigns": sorted(available_campaigns),
            "utm_contents": sorted(available_contents),
            "device_classes": [
                d for d in DAILY_FUNNEL_DEVICES if d in available_devices
            ] or list(DAILY_FUNNEL_DEVICES),
        },
        "capped_days": sorted(capped_days),
        "max_distinct_keys_per_day": MAX_DISTINCT_KEYS_PER_DAY,
    }
