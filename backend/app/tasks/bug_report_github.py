"""
Create GitHub Issues from rage-shake bug reports.

Event-driven: enqueued after each bug report submission.
The issue lands on the project board Inbox so /triage picks it up.

Pure formatting functions live here. The Celery task wrapper lives in
tasks/__init__.py following the same pattern as send_bug_fixed_email_task.
"""

import functools
import importlib.util
import logging
import os
import re
import time
from collections.abc import Mapping
from typing import Any

import httpx

from app.utils.issue_labels import ensure_taxonomy, priority_label, triage_at_birth

GAME_SCREEN_WITHHELD_NOTICE = "A game screen. Its description is in Admin."
PRIVACY_WITHHELD_NOTICE = "Screenshot description withheld. Its description is in Admin."
TYPED_DESCRIPTION_WITHHELD_NOTICE = "Typed report words withheld (Ruling 760: A). Full report is in Admin."
CRASH_LOG_WITHHELD_NOTICE = "Crash log withheld (Call 289). Full crash log is in Admin."

_EMAIL_IN_SUMMARY_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_EMAIL_ADDRESS_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def redact_email_addresses(text: str) -> str:
    """Replace anything shaped like an email address before shortening or formatting."""
    return _EMAIL_ADDRESS_RE.sub("[redacted]", text)
_YOU_MARKER_RE = re.compile(r"\(\s*you\s*\)", re.IGNORECASE)
_NAME_SCORE_LINE_RE = re.compile(
    r"^\s*(?:[#•\-*]\s*|\d+[.)]\s+)?[A-Za-z@][A-Za-z0-9_.']*(?:\s+[A-Za-z0-9_.']+){0,2}"
    r"\s*(?:[:\-–—|·]|\s+)\s*\+?\d[\d,]*(?:\.\d+)?"
    r"(?:\s*(?:pts?|points?)\b|\s*/\s*\d+\b)",
    re.IGNORECASE,
)
_RANKED_SCORE_LINE_RE = re.compile(
    r"^\s*(?:#\d+|\d+[.)])\s+[A-Za-z@][A-Za-z0-9_.']*(?:\s+[A-Za-z0-9_.']+){0,2}"
    r"\s*(?:[:\-–—|·]|\s+)\s*\+?\d[\d,]*(?:\s*(?:pts?|points?))?\s*$",
    re.IGNORECASE,
)
_GAME_ROUTE_OR_TAB_RE = re.compile(
    r"(?:^|/)(?:guess|play|rodeo|showdown)(?:/|$|\?)"
    r"|\b(?:play|guess|rodeo|showdown|oddly[_\s-]?fun|daily[_\s-]?game|pure[_\s-]?luck|leaderboard|standings|friends?[_\s-]?board)\b",
    re.IGNORECASE,
)
_GAME_TEXT_SIGNAL_RE = re.compile(
    r"(?:"
    r"\boddly\s+fun\b"
    r"|\brodeo\b"
    r"|\bshowdown\b"
    r"|\bpure\s+luck\b"
    r"|\byou\s+vs\.?\s+pure\s+luck\b"
    r"|\bdaily\s+(?:game|guess|board|challenge|rodeo|showdown|set|slate|picks?)\b"
    r"|\b(?:leaderboard|standings)\b"
    r"|\b(?:group|friend|friends|family|daily)['’]?s?\s+board\b"
    r"|\bjoin\s+a\s+friend['’]?s?\s+board\b"
    r"|\bboard\s+(?:members?|title|rank|names?)\b"
    r"|\ball\s+\d+\s+cards?\b"
    r"|\bcard\s+#?\d+(?:\s*(?:/|of)\s*\d+)?\b"
    r"|\b(?:tap|slider|flip)\s+cards?\b"
    r"|\bpick\s+the\s+favorite\b"
    r"|\bmost\s+likely\b"
    r"|\b(?:right\s+on|not\s+quite|nice\s+call|your\s+pick)\b"
    r"|\b\d+\s*/\s*\d+\s*\((?:taps|cards)\)"
    r"|\byou\s+\d+\s*/\s*\d+\b"
    r"|\bcard\b[^\n]{0,80}(?:\b(?:prompt|answer|pick|result|reveal|swipe|slider|tap|likely|percent|pts?|points)\b|%)"
    r"|\b(?:prompt|answer|pick|result|reveal|swipe|slider|tap)\b[^\n]{0,80}\bcard\b"
    r"|\b\d+\s*(?:pts?|points)\b"
    r")",
    re.IGNORECASE,
)


def _app_state_signals_game_screen(app_state: dict | None) -> bool:
    if app_state is None:
        return False
    if not isinstance(app_state, dict):
        return True  # fail closed on malformed app_state
    for key in (
        "current_page",
        "current_tab",
        "page",
        "route",
        "screen",
        "screen_name",
        "view",
        "tab",
        "url",
        "path",
    ):
        val = app_state.get(key)
        if val is not None and _GAME_ROUTE_OR_TAB_RE.search(str(val).strip()):
            return True
    for key in ("game_state", "daily_game", "game_mode", "board_id", "edition_code", "card_id"):
        if app_state.get(key):
            return True
    return False


def public_screenshot_summary_for_issue(
    screenshot_summary: str | None,
    *,
    app_state: dict | None = None,
    description: str | None = None,
) -> tuple[str | None, bool]:
    """Return ``(public_text, is_withheld)`` for the GitHub issue body (Call 251 / #15238).

    A game screen never prints its model-written description publicly. Any other screen
    still publishes unless code detects personal/game-privacy risks (email, ``(You)``,
    or a name paired with a score/points). Unsure / errors fail closed.
    """
    if screenshot_summary is None:
        return None, False
    if not isinstance(screenshot_summary, str):
        return PRIVACY_WITHHELD_NOTICE, True
    cleaned = screenshot_summary.strip()
    if not cleaned:
        return None, False
    try:
        # Call 251 Rule 1: game screen detection from page/app state, reporter description, or model text.
        if _app_state_signals_game_screen(app_state):
            return GAME_SCREEN_WITHHELD_NOTICE, True
        for text_blob in (description or "", cleaned):
            if text_blob and _GAME_TEXT_SIGNAL_RE.search(text_blob):
                return GAME_SCREEN_WITHHELD_NOTICE, True

        # Call 251 Rule 2: non-game privacy check before publishing.
        if _EMAIL_IN_SUMMARY_RE.search(cleaned) or _YOU_MARKER_RE.search(cleaned):
            return PRIVACY_WITHHELD_NOTICE, True
        for line in cleaned.splitlines():
            if _NAME_SCORE_LINE_RE.search(line) or _RANKED_SCORE_LINE_RE.search(line):
                return PRIVACY_WITHHELD_NOTICE, True

        # Call 251 Rule 4: safe non-game screen publishes as written.
        return cleaned, False
    except Exception:
        # Call 251 Rule 3: unsure is withheld.
        return PRIVACY_WITHHELD_NOTICE, True

logger = logging.getLogger(__name__)

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
REPO = "alexander-bain/bainluck"
PROJECT_ID = os.environ.get("GITHUB_PROJECT_ID", "PVT_kwHOC0ai9c4BYbAV")
STATUS_FIELD_ID = os.environ.get("GITHUB_STATUS_FIELD_ID", "PVTSSF_lAHOC0ai9c4BYbAVzhTg_gk")
INBOX_OPTION_ID = os.environ.get("GITHUB_INBOX_OPTION_ID", "f75ad846")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "https://bainluck.com")

CATEGORY_TO_AREA = {
    "ios": "area:native",
    "ui": "area:frontend",
    "data_quality": "area:data",
    "performance": "area:backend",
    "feature_request": "area:frontend",
}

# A rage shake that arrives with no category — or one we have not mapped — is still
# a report from a person looking at a screen, so it routes to the surface rather
# than to nothing. Before Q434 an unmapped category produced an issue with NO
# ``area:*`` at all, which board lint counts as an un-routed card.
DEFAULT_BUG_REPORT_AREA = "area:frontend"

# Category → ``type:*``. `BOARD-TAXONOMY.md` invariant 1 wants a type on every open
# issue and this rail emitted none, so every rage-shake issue was born failing the
# lint. A feature request is not a bug even when it arrives through the bug channel.
CATEGORY_TO_TYPE = {
    "feature_request": "type:feature",
    "performance": "type:perf",
}
DEFAULT_BUG_REPORT_TYPE = "type:bug"

SEVERITY_TO_PRIORITY = {
    "P0": "priority:p0",
    "P1": "priority:p1",
    "P2": "priority:p2",
    "P3": "priority:p3",
}


def compute_severity(description: str | None) -> str:
    desc = (description or "").lower()
    if re.search(r"data loss|wrong data|incorrect|duplicate|security", desc):
        return "P0"
    if re.search(r"crash|broken|can't|cannot|500|error|blank|missing|won't load", desc):
        return "P1"
    if re.search(r"ugly|weird|minor|typo|color|font|spacing|alignment", desc):
        return "P3"
    return "P2"


def compute_root_cause(description: str | None) -> str:
    desc = (description or "").lower()
    if re.search(r"odds|probability|percent|%|number", desc):
        return "Data display / aggregation issue"
    if re.search(r"chart|graph|axis|line", desc):
        return "Chart rendering issue"
    if re.search(r"load|slow|spinner|blank", desc):
        return "Performance / loading issue"
    if re.search(r"twice|duplicate|repeated", desc):
        return "Duplicate data rendering"
    if re.search(r"source|attribution|kalshi|polymarket|espn", desc):
        return "Source display / attribution issue"
    if re.search(r"layout|overlap|cut off|truncat", desc):
        return "Layout / responsive issue"
    return "UI/display issue"


_ALLOWED_CATEGORIES = frozenset({
    "ui",
    "data_quality",
    "performance",
    "feature_request",
    "ios",
    "other",
})
_ALLOWED_RAGE_SHAKE_KINDS = frozenset(
    {"rage shake"} | {f"rage shake ({cat})" for cat in _ALLOWED_CATEGORIES}
)

_CHALLENGE_SCREEN_RE = re.compile(
    r"^(?:\s*Challenge(?:\s*\(.*)?|(?:/guess)?/challenge(?:/[^/?#]+.*)?)$",
    re.IGNORECASE | re.DOTALL,
)
_KNOWN_FIXED_SCREENS = frozenset({
    "Feed",
    "Discover",
    "Leagues",
    "Search",
    "My Stuff",
    "Golf",
    "Golf Leaderboard",
    "Preferences",
    "Discover Labeling",
    "Today's Labeling",
    "Futures Browser",
    "Prediction Stats",
    "Weather",
    "Economics",
    "Politics",
    "Entertainment",
    "About",
    "Daily Challenge",
    "Challenge",
    "Calibration",
    "TestFlight feedback",
    "/discover",
    "/sports",
    "/about",
    "/weather",
    "/economics",
    "/politics",
    "/entertainment",
    "/calibration",
    "/feed",
    "/leagues",
    "/search",
    "/play",
    "/guess",
    "/preferences",
    "/futures",
    "/events",
    "/hub",
    "/tournaments",
    "/collections",
    "/teams",
    "/unknown",
    "Event Detail",
    "Futures Detail",
    "Event Models",
    "League Grid",
    "Sport Category",
    "Team Detail",
    "Tournament Hub",
    "Collection",
    "Fight Card",
})
_TAB_SCREEN_RE = re.compile(r"^Tab \d{1,2}$")
_SLUG_BODY = r"(?=[a-z0-9-]*[a-z])[a-z0-9]+(?:-[a-z0-9]+)*"
_BRACKET_ID_SCREEN_RE = re.compile(
    r"^(?:Event Detail \(id: (?P<event_id>\d{1,12})\)|Futures Detail \(id: (?P<futures_id>\d{1,12})\)|Event Models \((?P<models_id>\d{1,12})\))$"
)
_BRACKET_SLUG_SCREEN_RE = re.compile(
    rf"^(?P<kind>League Grid|Sport Category|Team Detail|Tournament Hub|Collection|Fight Card) \((?P<slug>{_SLUG_BODY})\)$"
)
_PATH_ID_SCREEN_RE = re.compile(r"^/(?P<kind>events|futures)/(?P<id>\d{1,12})$")
_PATH_SLUG_SCREEN_RE = re.compile(
    rf"^/(?P<kind>hub|leagues|tournaments|collections|teams)/(?P<slug>{_SLUG_BODY})$"
)
_VERSION_TOKEN_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){0,2}$")
_BUILD_NUMBER_RE = re.compile(r"^\d{1,6}$")
_COMBINED_BUILD_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){0,2}) \((\d{1,6})\)$")
_OS_VERSION_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){1,2}$")
_DEVICE_MODEL_RE = re.compile(
    r"^(?:Mac|(?:iPhone|iPad|iPod|Watch|Mac)\d{1,2},\d{1,2}|arm64|x86_64"
    r"|(?:iPhone|iPad)(?:\s+\d{1,2})?(?:\s+(?:Pro|Max|Plus|Mini|Air|SE)){0,3})$"
)
_PLATFORM_CANONICAL = {
    "ios": "iOS",
    "macos": "macOS",
    "ipados": "iPadOS",
    "web": "web",
}
_NETWORK_ALLOWED = frozenset({
    "wifi",
    "cellular",
    "ethernet",
    "connected",
    "offline",
    "mobile_data",
    "none",
    "unknown",
})


def is_server_testflight_session_id(session_id: object) -> bool:
    """True only when ``session_id`` came from the signed TestFlight webhook intake."""
    return isinstance(session_id, str) and session_id.startswith(("tf-shot:", "tf-crash:"))


def _report_kind_label(
    app_state: dict | None,
    category: str | None = None,
    *,
    is_admin: bool = False,
    is_testflight: bool = False,
) -> str:
    state = app_state or {}
    if is_testflight:
        tf_kind = str(state.get("testflight_kind") or "").strip().lower()
        return "TestFlight crash" if tf_kind == "crash" else "TestFlight screenshot"
    if not is_admin:
        raw_kind = str(state.get("kind") or "").strip()
        if raw_kind:
            return raw_kind if raw_kind in _ALLOWED_RAGE_SHAKE_KINDS else "other"
        cat = (category or "").strip()
        if not cat:
            return "rage shake"
        return f"rage shake ({cat})" if cat in _ALLOWED_CATEGORIES else "other"
    if state.get("source") == "testflight":
        return "TestFlight crash" if state.get("testflight_kind") == "crash" else "TestFlight screenshot"
    kind = str(state.get("kind") or "").strip()
    if kind:
        return kind
    cat = (category or "").strip()
    return f"rage shake ({cat})" if cat else "rage shake"


@functools.lru_cache(maxsize=1)
def _ensure_collection_producers_registered() -> None:
    from app.utils.roundup_containers import (
        _register_builtin_producers,
        ensure_optional_roundup_candidates,
    )

    _register_builtin_producers()
    ensure_optional_roundup_candidates()
    if importlib.util.find_spec("app.utils.biggest_movers") is not None:
        importlib.import_module("app.utils.biggest_movers")


def _is_collection_served_to_readers(slug: str) -> bool:
    """Return True only when ``slug`` is a public, enabled, active, unsuspended container."""
    from app.utils.grouping_licence_registry import (
        get_kind_licence_status,
        load_grouping_licences,
    )
    from app.utils.roundup_containers import ROUNDUP_PRODUCERS

    _ensure_collection_producers_registered()
    producer = ROUNDUP_PRODUCERS.get(slug)
    if producer is None:
        return False
    if str(getattr(producer, "stage", "public") or "public").strip().lower() != "public":
        return False
    if producer.enabled is not None and not producer.enabled():
        return False
    now_ts = time.time()
    if (producer.valid_from is not None and now_ts < producer.valid_from) or (
        producer.valid_until is not None and now_ts >= producer.valid_until
    ):
        return False
    rule_cfg = producer.rule if isinstance(producer.rule, Mapping) else {}
    producer_kind = str(rule_cfg.get("producer") or "").strip()
    if producer_kind:
        active_licences = load_grouping_licences()
        if (
            producer_kind in (active_licences.get("kinds") or {})
            and get_kind_licence_status(active_licences, producer_kind) == "SUSPENDED"
        ):
            return False
    if importlib.util.find_spec("app.utils.biggest_movers") is not None:
        from app.utils.biggest_movers import BIGGEST_MOVERS_BY_SLUG, biggest_movers_licensed

        if slug in BIGGEST_MOVERS_BY_SLUG and not biggest_movers_licensed():
            return False
    return True


def _extract_screen_record_ref(val: str) -> tuple[str, str, str] | None:
    """Return ``(record_kind, id_or_slug, kind_fallback)`` for id/slug-bearing screens."""
    m_bid = _BRACKET_ID_SCREEN_RE.fullmatch(val)
    if m_bid:
        if m_bid.group("event_id") is not None:
            return ("event", m_bid.group("event_id"), "Event Detail")
        if m_bid.group("futures_id") is not None:
            return ("futures", m_bid.group("futures_id"), "Futures Detail")
        if m_bid.group("models_id") is not None:
            return ("event", m_bid.group("models_id"), "Event Models")

    m_pid = _PATH_ID_SCREEN_RE.fullmatch(val)
    if m_pid:
        kind = m_pid.group("kind")
        return ("event" if kind == "events" else "futures", m_pid.group("id"), f"/{kind}")

    if len(val) <= 80:
        m_bs = _BRACKET_SLUG_SCREEN_RE.fullmatch(val)
        if m_bs:
            kind_label = m_bs.group("kind")
            slug = m_bs.group("slug")
            kind_map = {
                "League Grid": "league",
                "Sport Category": "sport_category",
                "Team Detail": "team",
                "Tournament Hub": "tournament",
                "Collection": "collection",
                "Fight Card": "fight_card",
            }
            return (kind_map[kind_label], slug, kind_label)

        m_ps = _PATH_SLUG_SCREEN_RE.fullmatch(val)
        if m_ps:
            kind_path = m_ps.group("kind")
            slug = m_ps.group("slug")
            path_map = {
                "hub": "hub",
                "leagues": "league",
                "tournaments": "tournament",
                "collections": "collection",
                "teams": "team",
            }
            return (path_map[kind_path], slug, f"/{kind_path}")

    return None


def _is_known_static_record(kind: str, ref: str) -> bool:
    if kind == "league":
        from app.config.league_configs import LEAGUE_CONFIGS, resolve_league_slug

        return resolve_league_slug(ref) in LEAGUE_CONFIGS
    if kind == "sport_category":
        from app.utils.roundup_containers import _CLIENT_SPORT_CATEGORIES

        return ref in _CLIENT_SPORT_CATEGORIES
    if kind == "hub":
        from app.routes.hub import HUB_CONFIGS

        return ref.lower() in HUB_CONFIGS
    if kind == "tournament":
        from app.routes.golf import MAJOR_TOURNAMENTS
        from app.routes.tournaments import REGISTERED_TOURNAMENTS
        from app.utils.event_soccer import SOCCER_TOURNAMENTS

        return (
            ref in REGISTERED_TOURNAMENTS
            or ref in SOCCER_TOURNAMENTS
            or ref.replace("-", "_") in MAJOR_TOURNAMENTS
        )
    if kind == "collection":
        return _is_collection_served_to_readers(ref)
    if kind == "fight_card":
        return ref == "ufc-this-weekend"
    return False


async def _db_scalar_exists(db: Any, stmt: Any) -> bool:
    if db is None or not hasattr(db, "execute"):
        return False
    try:
        res = await db.execute(stmt)
        if res is None:
            return False
        if hasattr(res, "scalar_one_or_none"):
            val = res.scalar_one_or_none()
            if val is not None:
                return True
        if hasattr(res, "scalars"):
            sc = res.scalars()
            if hasattr(sc, "first"):
                return sc.first() is not None
            if hasattr(sc, "all"):
                return bool(sc.all())
        return False
    except Exception:
        return False


async def _screen_record_exists(kind: str, ref: str, db: Any) -> bool:
    if _is_known_static_record(kind, ref):
        return True
    if db is None:
        return False

    from sqlalchemy import select

    if kind == "event":
        from app.models.models import Event

        try:
            row_id = int(ref)
        except ValueError:
            return False
        return await _db_scalar_exists(db, select(Event.id).where(Event.id == row_id).limit(1))

    if kind == "futures":
        from app.models.models import FuturesMarket

        try:
            row_id = int(ref)
        except ValueError:
            return False
        return await _db_scalar_exists(
            db, select(FuturesMarket.id).where(FuturesMarket.id == row_id).limit(1)
        )

    if kind == "team":
        from app.models.models import Team

        return await _db_scalar_exists(db, select(Team.id).where(Team.slug == ref).limit(1))

    if kind == "sport_category":
        from app.models.models import Sport

        return await _db_scalar_exists(db, select(Sport.id).where(Sport.key == ref).limit(1))

    if kind == "fight_card":
        try:
            from app.utils import event_combat as _ec  # noqa: F401
            from app.utils.event_concept import get_adapter

            adapter = get_adapter("ufc")
            if adapter is not None:
                return (await adapter.build_event(ref, db)) is not None
        except Exception:
            return False

    return False


def _extract_raw_report_screen(app_state: dict | None, raw_screen: str | None = None) -> str:
    if raw_screen is not None and str(raw_screen).strip():
        return str(raw_screen).strip()
    state = app_state or {}
    for key in ("current_page", "current_tab", "screen", "screen_name", "page"):
        val = str(state.get(key) or "").strip()
        if val:
            return val
    return "?"


def _sanitize_public_screen(
    raw: object,
    *,
    is_admin: bool = False,
    allow_verified_ref: bool = False,
) -> str:
    val = str(raw or "").strip()
    if not val or val == "?":
        return "?"
    if _CHALLENGE_SCREEN_RE.match(val):
        return "Challenge"
    if is_admin:
        return val
    if val in _KNOWN_FIXED_SCREENS or _TAB_SCREEN_RE.match(val):
        return val
    ref_info = _extract_screen_record_ref(val)
    if ref_info is not None:
        kind, ref, kind_fallback = ref_info
        if allow_verified_ref or _is_known_static_record(kind, ref):
            return val
        return kind_fallback
    return "other screen"


async def resolve_public_report_screen(
    app_state: dict | None,
    db: Any = None,
    *,
    raw_screen: str | None = None,
    is_admin: bool = False,
) -> str:
    """Resolve and verify id/slug-bearing screen labels against server records for non-admin reports."""
    val = _extract_raw_report_screen(app_state, raw_screen=raw_screen)
    if not val or val == "?":
        return "?"
    if _CHALLENGE_SCREEN_RE.match(val):
        return "Challenge"
    if is_admin:
        return val
    if val in _KNOWN_FIXED_SCREENS or _TAB_SCREEN_RE.match(val):
        return val
    ref_info = _extract_screen_record_ref(val)
    if ref_info is None:
        return "other screen"
    kind, ref, kind_fallback = ref_info
    if await _screen_record_exists(kind, ref, db):
        return val
    return kind_fallback


def _report_screen(
    app_state: dict | None,
    *,
    is_admin: bool = False,
    allow_verified_ref: bool = False,
) -> str:
    val = _extract_raw_report_screen(app_state)
    return _sanitize_public_screen(
        val,
        is_admin=is_admin,
        allow_verified_ref=allow_verified_ref,
    )


def _sanitize_version_token(raw: object) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    return val if _VERSION_TOKEN_RE.fullmatch(val) else ""


def _sanitize_build_number(raw: object) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    return val if _BUILD_NUMBER_RE.fullmatch(val) else ""


def _sanitize_public_build_display(raw: object) -> str:
    val = str(raw or "").strip()
    if not val:
        return "unknown"
    if (
        _COMBINED_BUILD_RE.fullmatch(val)
        or _BUILD_NUMBER_RE.fullmatch(val)
        or _VERSION_TOKEN_RE.fullmatch(val)
    ):
        return val
    return "unknown"


def _report_build(app_state: dict | None, *, is_admin: bool = False) -> str:
    state = app_state or {}
    raw_version = str(state.get("app_version") or state.get("cf_bundle_short_version") or "").strip()
    raw_build = str(state.get("build") or state.get("build_number") or state.get("cf_bundle_version") or "").strip()
    if is_admin:
        if raw_version and raw_build and raw_build != raw_version:
            return f"{raw_version} ({raw_build})"
        return raw_build or raw_version or "unknown"
    version = _sanitize_version_token(raw_version)
    build = _sanitize_build_number(raw_build)
    if version and build and build != version:
        return f"{version} ({build})"
    return build or version or "unknown"


def _sanitize_platform(raw: object, *, is_admin: bool = False, is_testflight: bool = False) -> str:
    val = str(raw or "").strip()
    if is_admin:
        return val or "unknown"
    if not val:
        return "unknown"
    lowered = val.lower()
    if is_testflight and lowered.endswith(" (testflight)"):
        base = lowered[: -len(" (testflight)")].strip()
        canon = _PLATFORM_CANONICAL.get(base)
        return f"{canon} (TestFlight)" if canon else "unknown"
    canon = _PLATFORM_CANONICAL.get(lowered)
    if not canon:
        return "unknown"
    return f"{canon} (TestFlight)" if is_testflight else canon


def _sanitize_device_model(raw: object, *, is_admin: bool = False) -> str:
    val = str(raw or "").strip()
    if is_admin:
        return val or "?"
    if not val:
        return "unknown"
    if len(val) <= 32 and _DEVICE_MODEL_RE.fullmatch(val):
        return val
    return "unknown"


def _sanitize_os_version(raw: object, *, is_admin: bool = False) -> str:
    val = str(raw or "").strip()
    if is_admin:
        return val or "?"
    if not val or len(val) > 20:
        return "unknown"
    return val if _OS_VERSION_RE.fullmatch(val) else "unknown"


def _sanitize_network(raw: object, *, is_admin: bool = False) -> str:
    val = str(raw or "").strip()
    if is_admin:
        return val or "?"
    if not val:
        return "unknown"
    return val if val.lower() in _NETWORK_ALLOWED else "unknown"


def _resolve_signed_in(app_state: dict | None, *, is_signed_in: bool | None = None) -> bool:
    if is_signed_in is not None:
        return bool(is_signed_in)
    state = app_state or {}
    raw_name = str(state.get("user_name") or "").strip()
    return bool(state.get("user_id")) or (
        bool(raw_name) and raw_name.lower() != "anonymous"
    )


def format_issue_title(
    description: str | None,
    *,
    category: str | None = None,
    app_state: dict | None = None,
    report_id: int | None = None,
    is_admin: bool = False,
    is_testflight: bool = False,
    verified_screen: str | None = None,
) -> str:
    if not is_admin:
        kind = _report_kind_label(app_state, category, is_admin=False, is_testflight=is_testflight)
        if verified_screen is not None:
            screen = _sanitize_public_screen(
                verified_screen, is_admin=False, allow_verified_ref=True
            ).replace("\n", " ")
        else:
            screen = _report_screen(app_state, is_admin=False).replace("\n", " ")
        if len(screen) > 48:
            screen = screen[:45] + "..."
        suffix = f" (report #{report_id})" if report_id is not None else ""
        return f"[Bug Report] {kind} on {screen}{suffix}"
    if not description or not description.strip():
        return "[Bug Report] No description (screenshot only)"
    clean = redact_email_addresses(description).strip().replace("\n", " ")
    if len(clean) > 80:
        clean = clean[:77] + "..."
    return f"[Bug Report] {clean}"


def format_issue_body(
    report_id: int,
    description: str | None,
    category: str | None,
    app_state: dict | None,
    has_screenshot: bool,
    *,
    screenshot_summary: str | None = None,
    is_admin: bool = False,
    is_signed_in: bool | None = None,
    is_testflight: bool = False,
    verified_screen: str | None = None,
) -> str:
    desc = (
        redact_email_addresses(description)
        if (is_admin and description)
        else ("(no description)" if is_admin else TYPED_DESCRIPTION_WITHHELD_NOTICE)
    )
    severity = compute_severity(description)
    raw_cat = (category or "").strip()
    cat = (raw_cat or "other") if (is_admin or raw_cat in _ALLOWED_CATEGORIES) else "other"
    root_cause = compute_root_cause(description)

    state = app_state or {}
    effective_testflight = is_testflight or (is_admin and state.get("source") == "testflight")
    kind = _report_kind_label(
        state,
        category,
        is_admin=is_admin,
        is_testflight=effective_testflight,
    )
    platform = _sanitize_platform(
        state.get("platform"),
        is_admin=is_admin,
        is_testflight=effective_testflight,
    )
    device = _sanitize_device_model(state.get("device_model"), is_admin=is_admin)
    os_version = _sanitize_os_version(state.get("os_version"), is_admin=is_admin)
    if verified_screen is not None and not is_admin:
        page = _sanitize_public_screen(verified_screen, is_admin=False, allow_verified_ref=True)
    else:
        page = _report_screen(state, is_admin=is_admin)
    build = _report_build(state, is_admin=is_admin)
    network = _sanitize_network(state.get("network"), is_admin=is_admin)
    user_display = "signed in" if _resolve_signed_in(state, is_signed_in=is_signed_in) else "not signed in"

    admin_url = f"{FRONTEND_URL}/admin/bug-reports?id={report_id}"

    lines = [
        "## Bug Report",
        "",
        f"**Severity:** {severity} (auto)  ",
        f"**Category:** {cat} (auto)  ",
        f"**Root Cause (estimated):** {root_cause}",
        "",
        "### Description",
        desc,
        "",
        "### Device Context",
        "| Field | Value |",
        "|-------|-------|",
        f"| Kind | {kind} |",
        f"| Platform | {platform} {os_version}, {device} |",
        f"| Build | {build} |",
        f"| Page | {page} |",
        f"| Network | {network} |",
        f"| User | {user_display} |",
        f"| Report ID | #{report_id} |",
        "",
    ]

    crash_log = state.get("crash_log") if effective_testflight else None
    if crash_log:
        if is_admin:
            head = "\n".join(redact_email_addresses(str(crash_log)).splitlines()[:60]).replace("`", "'")
            lines += ["<details><summary>Crash log (first 60 lines)</summary>", "", "```", head, "```", "</details>", ""]
        else:
            lines += ["### Crash log", "", CRASH_LOG_WITHHELD_NOTICE, ""]

    if is_admin:
        public_summary, is_withheld = public_screenshot_summary_for_issue(
            screenshot_summary,
            app_state=app_state,
            description=description,
        )
    elif screenshot_summary is not None and (
        not isinstance(screenshot_summary, str) or bool(screenshot_summary.strip())
    ):
        public_summary, is_withheld = PRIVACY_WITHHELD_NOTICE, True
    else:
        public_summary, is_withheld = None, False

    if public_summary:
        lines.append("### Screenshot description")
        if not is_withheld:
            lines.append("*Written by a model from the screenshot (the image itself stays private in Admin).*")
        lines.append("")
        lines.append(public_summary)
        lines.append("")

    if has_screenshot:
        lines.append("### Screenshot")
        lines.append(f"[View screenshot + full app state (report #{report_id}) →]({admin_url})")
        lines.append("")

    lines.append("---")
    if effective_testflight:
        tf_footer_kind = "crash" if state.get("testflight_kind") == "crash" else "screenshot"
        lines.append(
            f"*Auto-created from TestFlight {tf_footer_kind} feedback (report #{report_id}); "
            f"the full submission is in App Store Connect. [Admin detail →]({admin_url})*"
        )
    else:
        lines.append(f"*Auto-created from rage shake (report #{report_id}). [Admin detail →]({admin_url})*")

    return "\n".join(lines)


# #885: reporter provenance. Alex's directive — "clarify whether the shake came
# from me or anyone else; bugs from anyone serious, but feature requests /
# product misunderstandings from anyone else taken with a grain of salt."
def _owner_emails() -> set[str]:
    raw = os.environ.get("ADMIN_USER_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_owner_email(email: str | None) -> bool:
    """True if the reporter's email is an owner/admin email (ADMIN_USER_EMAILS)."""
    if not email:
        return False
    return email.strip().lower() in _owner_emails()


# Categories that are NOT bugs — a feature request / product misunderstanding.
# From a non-owner these are taken "with a grain of salt": no individual issue.
_NON_BUG_CATEGORIES = {"feature_request"}


def should_file_individual_issue(category: str | None, is_owner: bool) -> bool:
    """#885 routing policy. Owner → always an individual issue. Non-owner → an
    individual issue only for BUG categories; a non-owner feature-request /
    product-misunderstanding is NOT filed individually (it stays in the admin
    staging archive / a future weekly digest)."""
    if is_owner:
        return True
    return (category or "") not in _NON_BUG_CATEGORIES


def build_labels(
    category: str | None, severity: str, is_owner: bool = False
) -> list[str]:
    """The labels a rage-shake issue is born with — priority, area AND type, always.

    ``compute_severity`` only ever returns P0–P3, so the old ``if priority:`` guard
    looked total; it was not, because ``build_labels`` is public and a caller passing
    any other severity string produced an unprioritized issue with no error. The
    priority now resolves through the canonical mapping, which has no ``None``
    branch (an unrecognised severity lands on the ratified P2 default).
    """
    cat = category or ""
    labels = ["bug-report", "needs-agent"]
    labels.append(CATEGORY_TO_AREA.get(cat) or DEFAULT_BUG_REPORT_AREA)
    labels.append(priority_label(severity))
    labels.append(CATEGORY_TO_TYPE.get(cat) or DEFAULT_BUG_REPORT_TYPE)
    # #885: provenance — owner vs external reporter
    labels.append("reporter:owner" if is_owner else "reporter:external")
    return labels


# #975 (#885 follow-up): cross-report dedup. A stable fingerprint of
# page + category + estimated diagnosis. Two DIFFERENT reports of the SAME
# underlying problem share a fingerprint, so the second accretes evidence on the
# first's issue instead of filing a duplicate. A shared fingerprint is only the
# first step: the caller also asks same_report_words (#15863), because two
# unrelated bugs on one page often get the same guessed diagnosis.
def compute_fingerprint(
    app_state: dict | None, category: str | None, description: str | None
) -> str:
    import hashlib

    state = app_state or {}
    page = (state.get("current_page") or state.get("current_tab") or "").strip().lower()
    cat = (category or "other").strip().lower()
    diagnosis = compute_root_cause(description).strip().lower()
    raw = f"{page}|{cat}|{diagnosis}"
    # 220-A: a TestFlight report carries no screen name, so page+category would
    # fold every tester's report into one issue. Each submission files its own.
    if state.get("source") == "testflight" and state.get("testflight_submission_id"):
        raw = f"testflight|{state['testflight_submission_id']}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# #15863: the fingerprint above is a guess from the screen, the category and a
# keyword diagnosis, and most reports get the same default diagnosis. On its own
# it folded four different reports from one tab into one old issue.
_SAME_REPORT_SHARED_WORDS = 0.6
_REPORT_WORD_RE = re.compile(r"[^\W_]+")
# Words that carry no meaning of their own. "after", "before" and every number stay:
# a report about question 3 is not one about question 4.
_REPORT_FILLER_WORDS = frozenset(
    "a an the this that these those it its is are was were be been am i im ive me my we our us "
    "you your he she they them their and or but so if when while then than of to in on at by for "
    "from with as do does did doing has have had just very really please again still also there "
    "here can could would should will".split()
)
_REPORT_NEGATIONS = frozenset(
    "no not never none cant cannot dont doesnt didnt isnt arent wasnt wont".split()
)


def _report_words(text: str | None) -> set[str]:
    plain = re.sub(r"['’]", "", (text or "").lower())
    return set(_REPORT_WORD_RE.findall(plain)) - _REPORT_FILLER_WORDS


def same_report_words(a: str | None, b: str | None) -> bool:
    """Whether two reports say the same thing in the same words, whatever their order.

    One report may add detail to the other, and that is all. When each has a word
    the other lacks ("the save button", "the share button"), or only one of them
    says "not", they are two reports. The words they share must also be at least
    60% of all the words used, and a report with fewer than two words that carry
    meaning is never folded into another one. A wrong split costs a person one
    look; a wrong fold hides a fault.
    """
    words_a, words_b = _report_words(a), _report_words(b)
    if len(words_a) < 2 or len(words_b) < 2:
        return False
    if not (words_a.issubset(words_b) or words_b.issubset(words_a)):
        return False
    if (words_a ^ words_b) & _REPORT_NEGATIONS:
        return False
    return len(words_a & words_b) >= _SAME_REPORT_SHARED_WORDS * len(words_a | words_b)


def comment_on_issue(issue_number: int, body: str) -> None:
    """Append a comment to an existing GitHub issue (recurrence dedup)."""
    resp = httpx.post(
        f"https://api.github.com/repos/{REPO}/issues/{issue_number}/comments",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json={"body": body},
        timeout=30,
    )
    resp.raise_for_status()


def update_issue_body(issue_number: int, body: str) -> None:
    """Replace an existing issue's BODY (sentinel re-detect refresh, #1948/UX-P092).

    The dedupe path used to be comment-only, so a sentinel issue's body was
    frozen at whatever the first run happened to see — forever. #1483 sat for
    nineteen days with a body describing two unrelated failures while the flow
    had acquired a whole new p1 class. Comments carried the current set after
    UX-P091, but the body is what a reader reads first and what the title is
    judged against.

    Only the body is touched: no state, no labels, no title. Callers are
    responsible for keeping the fingerprint declaration inside the new body —
    `sentinel_filing.reconcile_issue` refuses to call this otherwise, because
    the GREEN close path matches on that declaration alone and a body without it
    is an issue orphaned from its own lifecycle."""
    resp = httpx.patch(
        f"https://api.github.com/repos/{REPO}/issues/{issue_number}",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json={"body": body},
        timeout=30,
    )
    resp.raise_for_status()


def close_issue(issue_number: int, comment: str | None = None) -> None:
    """Close an OPEN GitHub issue, optionally leaving a recovery comment first.

    Used by the shared sentinel filing rail (app/tasks/sentinel_filing.py) for the
    RED→GREEN lifecycle: when a sentinel re-checks GREEN, its canonical open issue
    is commented + closed so the board self-heals. The comment is posted before the
    close so the audit trail (why it closed) survives on the issue timeline. A
    comment failure is non-fatal — the close still proceeds (a closed issue with no
    recovery note is still the correct terminal state)."""
    if comment:
        try:
            comment_on_issue(issue_number, comment)
        except Exception as exc:  # pragma: no cover - defensive, close still runs
            logger.warning("close_issue: recovery comment failed on #%d: %s", issue_number, exc)
    resp = httpx.patch(
        f"https://api.github.com/repos/{REPO}/issues/{issue_number}",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json={"state": "closed", "state_reason": "completed"},
        timeout=30,
    )
    resp.raise_for_status()


def format_digest_body(reports: list[dict], week_label: str) -> str:
    """#975 / Ruling 760: A: roll up weekly external feature-requests without typed words or PII."""
    lines = [
        f"## External feature-requests — week of {week_label}",
        "",
        f"{len(reports)} external (non-owner) feature-request / product-feedback "
        "shake(s) this week. These are NOT individually filed (taken with a grain "
        "of salt per #885); reviewed in aggregate here.",
        "",
        "| Report | Kind | Screen | Build | User | Summary |",
        "|--------|------|--------|-------|------|---------|",
    ]
    for r in reports:
        state = r.get("app_state") if isinstance(r.get("app_state"), dict) else None
        row_admin = r.get("is_admin") is True
        row_tf = bool(r.get("is_testflight"))
        if row_admin:
            kind = str(
                r.get("kind") or _report_kind_label(state, r.get("category"), is_admin=True, is_testflight=row_tf)
            ).replace("|", "/")
            screen = _sanitize_public_screen(
                r.get("screen") or r.get("page") or _report_screen(state, is_admin=True),
                is_admin=True,
            ).replace("|", "/")
            build = str(r.get("build") or _report_build(state, is_admin=True)).replace("|", "/")
        else:
            raw_kind = str(r.get("kind") or "").strip()
            allowed_kinds = (
                {"TestFlight crash", "TestFlight screenshot"}
                if row_tf
                else _ALLOWED_RAGE_SHAKE_KINDS
            )
            if raw_kind:
                kind = raw_kind if raw_kind in allowed_kinds else "other"
            else:
                kind = _report_kind_label(state, r.get("category"), is_admin=False, is_testflight=row_tf)
            kind = kind.replace("|", "/")
            if r.get("verified_screen") is not None:
                screen = _sanitize_public_screen(
                    r.get("verified_screen"),
                    is_admin=False,
                    allow_verified_ref=True,
                ).replace("|", "/")
            else:
                screen = _sanitize_public_screen(
                    r.get("screen") or r.get("page") or _report_screen(state, is_admin=False),
                    is_admin=False,
                ).replace("|", "/")
            raw_build = str(r.get("build") or "").strip()
            if raw_build:
                build = _sanitize_public_build_display(raw_build)
            else:
                build = _report_build(state, is_admin=False)
            build = build.replace("|", "/")
        signed_in = r.get("is_signed_in")
        if signed_in is None:
            signed_in = bool(r.get("user_id") or r.get("user_email"))
        user_display = "signed in" if signed_in else "not signed in"
        if row_admin:
            desc = redact_email_addresses(str(r.get("description") or "(no description)")).replace("\n", " ").strip()
            if len(desc) > 100:
                desc = desc[:97] + "..."
        else:
            desc = "Withheld (Ruling 760: A; see Admin)"
        lines.append(f"| #{r['id']} | {kind} | {screen} | {build} | {user_display} | {desc} |")
    lines.append("")
    lines.append("*Auto-generated weekly digest (rage-shake v2, #885/#975).*")
    return "\n".join(lines)


def create_github_issue(title: str, body: str, labels: list[str]) -> tuple[int, str]:
    """Create a GitHub issue. **Every backend filing rail funnels through here**, so
    this is where the taxonomy floor is enforced: an issue can never be POSTed
    without a ``priority:*`` label.

    Each rail still derives its OWN priority from its own severity — that is the
    meaningful signal and it wins. This call only supplies the ratified P2 default
    when a rail supplied nothing, which is what happened for the weekly digest and
    for any cockpit filing whose severity field was blank. Enforcing it at the one
    chokepoint rather than in each of the eight callers is deliberate: a rail added
    next month inherits the floor without anyone remembering to.

    #12539 (121-A): the same chokepoint refuses to BIRTH an issue at P1. A rail's
    ``priority:p1`` is filed as ``needs-triage`` at the P2 floor, and the morning
    triage promotes it. Re-observations never come through here, so a P1 a human
    set is untouched."""
    resp = httpx.post(
        f"https://api.github.com/repos/{REPO}/issues",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        # 121-A (#12539): a new issue is never born at P1; it files needs-triage.
        json={"title": title, "body": body, "labels": ensure_taxonomy(triage_at_birth(labels))},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["number"], data["node_id"]


def _graphql_error_messages(data: object) -> str:
    """Format GitHub GraphQL ``errors`` payload cleanly when present."""
    if not isinstance(data, dict):
        return ""
    errors = data.get("errors")
    if not errors:
        return ""
    msgs = [
        str(err.get("message") or err) if isinstance(err, dict) else str(err)
        for err in errors
    ]
    return "; ".join(msgs)


def add_to_project_board(issue_node_id: str) -> None:
    query = """
    mutation($projectId: ID!, $contentId: ID!) {
        addProjectV2ItemById(input: {projectId: $projectId, contentId: $contentId}) {
            item { id }
        }
    }
    """
    resp = httpx.post(
        "https://api.github.com/graphql",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
        },
        json={
            "query": query,
            "variables": {"projectId": PROJECT_ID, "contentId": issue_node_id},
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        logger.warning(
            "Unexpected GraphQL payload adding %s to project %s: %r",
            issue_node_id, PROJECT_ID, data,
        )
        return

    # GitHub GraphQL returns HTTP 200 with ``data: null`` or ``addProjectV2ItemById: null``
    # plus ``errors: [...]`` when the token lacks project scope or PROJECT_ID is invalid.
    err_msg = _graphql_error_messages(data)
    data_obj = data.get("data") if isinstance(data.get("data"), dict) else {}
    add_obj = data_obj.get("addProjectV2ItemById") if isinstance(data_obj.get("addProjectV2ItemById"), dict) else {}
    item_obj = add_obj.get("item") if isinstance(add_obj.get("item"), dict) else {}
    item_id = item_obj.get("id")

    if err_msg:
        logger.warning(
            "GitHub GraphQL error adding %s to project %s: %s",
            issue_node_id, PROJECT_ID, err_msg,
        )
    if not item_id:
        if not err_msg:
            logger.warning(
                "GitHub GraphQL returned no project item id adding %s to project %s",
                issue_node_id, PROJECT_ID,
            )
        return

    if STATUS_FIELD_ID and INBOX_OPTION_ID:
        _set_project_status(item_id)


def _set_project_status(item_id: str) -> None:
    query = """
    mutation($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
        updateProjectV2ItemFieldValue(input: {
            projectId: $projectId,
            itemId: $itemId,
            fieldId: $fieldId,
            value: {singleSelectOptionId: $optionId}
        }) {
            projectV2Item { id }
        }
    }
    """
    resp = httpx.post(
        "https://api.github.com/graphql",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
        },
        json={
            "query": query,
            "variables": {
                "projectId": PROJECT_ID,
                "itemId": item_id,
                "fieldId": STATUS_FIELD_ID,
                "optionId": INBOX_OPTION_ID,
            },
        },
        timeout=30,
    )
    resp.raise_for_status()
    try:
        data = resp.json()
    except ValueError:
        return
    err_msg = _graphql_error_messages(data)
    if err_msg:
        logger.warning(
            "GitHub GraphQL error setting status on item %s in project %s: %s",
            item_id, PROJECT_ID, err_msg,
        )
