"""Game-page below-the-charts nugget ranker (#13511, Ruling 355: A).

Builds up to 12 ranked nuggets across six uniform kinds from existing
``/game-markets``, ``/related-futures``, and ``/team-progression`` payloads
without inventing per-sport components, padding sparse sports, leaking venue
names or American odds, or letting a game's own props masquerade as season
stakes.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import math
import re
from typing import Any, Mapping, Optional

from app.utils.graded_card import rendered_percent
from app.utils.sport_keys import sport_display_name

FINISHED_EVENT_STATUSES: frozenset[str] = frozenset({"completed", "closed", "final"})


def _nugget_percent(prob: Any) -> int:
    """Round probability [0, 1] with the website's half-up rendered_percent."""
    pct = rendered_percent(prob)
    if pct is not None:
        return pct
    return int(round(float(prob) * 100.0))


def _nugget_delta_points(delta: float) -> int:
    mag = _nugget_percent(abs(delta))
    if mag == 0:
        return 0
    return -mag if delta < 0 else mag

NUGGET_KINDS: tuple[str, ...] = (
    "game_flow",
    "players",
    "teams",
    "moments",
    "stakes",
    "oddities",
)

NUGGET_KIND_LABELS: dict[str, str] = {
    "game_flow": "Game flow",
    "players": "Players",
    "teams": "Teams",
    "moments": "Moments",
    "stakes": "Stakes",
    "oddities": "Oddities",
}

NUGGET_KIND_TARGETS: dict[str, str] = {
    "game_flow": "totals-spreads",
    "players": "player-props",
    "teams": "team-totals",
    "moments": "period-markets",
    "stakes": "related-futures",
    "oddities": "other-markets",
}

NUGGET_FORMS: tuple[str, ...] = (
    "duel_bar",
    "ladder",
    "pregame_vs_now",
    "history_line",
    "faces_row",
)

NUGGET_FIRST_EIGHT = 8
NUGGET_DEFAULT_LIMIT = 12
NUGGET_MAX_PER_KIND_FIRST_EIGHT = 2
NUGGET_MAX_PER_KIND_EXTENDED = 3
NUGGET_MAX_EVEN_LINES_FIRST_EIGHT = 2
NUGGET_MAX_OBSERVED_AGE_HOURS = 48.0
NUGGET_LIVE_MAX_OBSERVED_AGE_HOURS = 6.0
LADDER_MIDDLE_PROB_MIN = 0.30
LADDER_MIDDLE_PROB_MAX = 0.70
LADDER_MOVE_MIN_POINTS = 3

_READER_LEAGUE_NAMES: dict[str, str] = {
    "americanfootball_nfl": "NFL",
    "americanfootball_ncaaf": "College Football",
    "americanfootball_cfl": "CFL",
    "americanfootball_ufl": "UFL",
    "basketball_nba": "NBA",
    "basketball_wnba": "WNBA",
    "basketball_ncaab": "Men's College Basketball",
    "basketball_wncaab": "Women's College Basketball",
    "basketball_euroleague": "EuroLeague",
    "icehockey_nhl": "NHL",
    "icehockey_ncaa": "College Hockey",
    "baseball_mlb": "MLB",
    "baseball_ncaa": "College Baseball",
    "soccer_epl": "Premier League",
    "soccer_usa_mls": "MLS",
    "soccer_uefa_champs_league": "Champions League",
    "soccer_uefa_europa_league": "Europa League",
    "soccer_uefa_nations_league": "UEFA Nations League",
    "soccer_spain_la_liga": "La Liga",
    "soccer_germany_bundesliga": "Bundesliga",
    "soccer_italy_serie_a": "Serie A",
    "soccer_italy_serie_b": "Serie B",
    "soccer_france_ligue_one": "Ligue 1",
    "soccer_efl_champ": "Championship",
    "soccer_england_league1": "League One",
    "soccer_england_league2": "League Two",
    "soccer_mexico_ligamx": "Liga MX",
    "tennis_atp": "ATP",
    "tennis_wta": "WTA",
    "tennis_other": "Tennis",
    "golf_pga": "PGA Tour",
    "golf_lpga": "LPGA",
    "mma_ufc": "UFC",
    "mma_mixed_martial_arts": "MMA",
    "esports": "Esports",
    "esports_other": "Esports",
}


def reader_league_name(sport: Any) -> Optional[str]:
    """Return a plain reader-facing league name from a Sport ORM row or key string."""
    if sport is None:
        return None
    if isinstance(sport, str):
        key = sport.strip()
        stored_name = None
    else:
        key = str(getattr(sport, "key", None) or "").strip()
        stored_name = getattr(sport, "name", None)
    if key in _READER_LEAGUE_NAMES:
        return _READER_LEAGUE_NAMES[key]
    raw_name = str(stored_name or "").strip()
    if raw_name and key and raw_name.lower() != key.replace("_", " ").lower():
        resolved = sport_display_name(key, raw_name)
        if resolved and resolved != key:
            return resolved
    if key:
        fallback = sport_display_name(key, key)
        if fallback and "_" not in fallback:
            return fallback
        parts = [p for p in key.split("_") if p and p != "other"]
        if len(parts) > 1:
            return " ".join(parts[1:]).title()
        return key.replace("_", " ").title()
    return raw_name or None

_VENUE_RE = re.compile(
    r"\b(?:kalshi|polymarket|draftkings|fanduel|betmgm|caesars|betrivers|espn\s*bet|fanatics|bet365|pinnacle|bovada)\b",
    re.IGNORECASE,
)
_QUESTION_WORD_RE = re.compile(r"\bquestions\b", re.IGNORECASE)
_QUESTION_SINGULAR_RE = re.compile(r"\bquestion\b", re.IGNORECASE)
_AMERICAN_ODDS_PAREN_RE = re.compile(r"\(\s*[+-]\d{3,5}\s*\)")
_AMERICAN_ODDS_INLINE_RE = re.compile(r"(?<!\w)[+-]\d{3,5}(?!\w)")
_MULTISPACE_RE = re.compile(r"\s{2,}")

_GAME_OWN_CATEGORIES = (
    "prop",
    "player_prop",
    "game_prop",
    "team_total",
    "spread",
    "total",
    "quarter",
    "half",
    "period",
    "moneyline",
    "game_line",
)
_GAME_OWN_NAME_HINT_RE = re.compile(
    r"\b(?:anytime touchdown|first touchdown|first score|passing yards|rushing yards|"
    r"receiving yards|receptions|three pointers|rebounds|assists|1q|2q|3q|4q|1h|2h|"
    r"o/u\s*\d|over/under\s*\d)\b",
    re.IGNORECASE,
)
_WINNER_NOISE_RE = re.compile(
    r"\b(?:moneyline|match winner|match result|3-way|three-way|full time result)\b",
    re.IGNORECASE,
)


def sanitize_nugget_text(text: str) -> str:
    """Enforce wording rules (#13511): no venue names, no 'question', no American odds."""
    if not text:
        return ""
    cleaned = _QUESTION_WORD_RE.sub("markets", text)
    cleaned = _QUESTION_SINGULAR_RE.sub("market", cleaned)
    cleaned = _AMERICAN_ODDS_PAREN_RE.sub("", cleaned)
    cleaned = _AMERICAN_ODDS_INLINE_RE.sub("", cleaned)
    cleaned = _VENUE_RE.sub("", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\s+([,.:;!?])", r"\1", cleaned)
    cleaned = _MULTISPACE_RE.sub(" ", cleaned).strip(" :-–—|")
    return cleaned


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=timezone.utc) if raw.tzinfo is None else raw.astimezone(timezone.utc)
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _valid_prob(val: Any) -> Optional[float]:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    if f <= 0.01 or f >= 0.99:
        return None
    return f


def _is_fresh_and_priced(
    row: Mapping[str, Any],
    *,
    prob: Any,
    now: datetime,
    max_age_hours: float,
    excluded_counts: Counter[str],
    timestamp_key: str = "observed_at",
) -> Optional[float]:
    sm = row.get("source_mark")
    if isinstance(sm, Mapping) and sm.get("state") in {"withheld", "none"}:
        excluded_counts["unpriced_or_extreme"] += 1
        return None
    p = _valid_prob(prob)
    if p is None:
        excluded_counts["unpriced_or_extreme"] += 1
        return None
    ts_raw = row.get(timestamp_key) or row.get("last_updated") or row.get("observed_at")
    ts = _parse_iso_utc(ts_raw)
    if ts is not None:
        age_hours = (now - ts).total_seconds() / 3600.0
        if age_hours > max_age_hours:
            excluded_counts["stale"] += 1
            return None
    return p


def _format_num(val: Any) -> str:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return ""
    f = float(val)
    if f.is_integer():
        return str(int(f))
    return f"{f:g}"


def _normalize_pregame_mark_source(raw: Any) -> Optional[str]:
    if raw in ("kickoff_pin", "opening"):
        return str(raw)
    return None


def _extract_movement(
    *,
    prob: float,
    pregame_mark: Any = None,
    pregame_mark_source: Any = None,
    change_24h: Any = None,
    allow_pregame_mark: bool = False,
) -> tuple[Optional[int], Optional[str], Optional[int]]:
    """Return ``(change_points, change_since, pregame_percent)`` using dated readings only.

    Never uses placeholder ``opening_probability`` or opening fallback marks;
    ``pregame_mark`` is only honored on a game's own markets after kickoff when
    its provenance explicitly confirms ``pregame_mark_source == "kickoff_pin"``.
    """
    now_pct = _nugget_percent(prob)
    if (
        allow_pregame_mark
        and _normalize_pregame_mark_source(pregame_mark_source) == "kickoff_pin"
        and not isinstance(pregame_mark, bool)
        and isinstance(pregame_mark, (int, float))
    ):
        ref = float(pregame_mark)
        if 0.0 <= ref <= 1.0:
            ref_pct = _nugget_percent(ref)
            diff = now_pct - ref_pct
            return diff, "pregame", ref_pct
    if not isinstance(change_24h, bool) and isinstance(change_24h, (int, float)):
        diff = _nugget_delta_points(float(change_24h))
        return diff, "24h", None
    return None, None, None


_CLAIM_ENTITY_RE = r"[A-Z0-9À-Þ](?:[A-Za-zÀ-ÖØ-öø-ÿ0-9'.&-]| (?=[A-Za-zÀ-ÖØ-öø-ÿ0-9'.&-]))*?"
_CLAIM_NUM_RE = r"\d+(?:\.\d+)?"
_CLAIM_UNIT_RE = r"(?:points|goals|runs)"
_CLAIM_PERIOD_IN_RE = (
    r"(?:in the (?:first|second|third|fourth) quarter|in the (?:first|second) half"
    r"|in the (?:first|second|third) period|in overtime)"
)
_CLAIM_PERIOD_NOUN_RE = (
    r"(?:the (?:first|second|third|fourth) quarter|the (?:first|second) half"
    r"|the (?:first|second|third) period|overtime)"
)
_CLAIM_MOVE_REQ_RE = r",\s+(?:up|down)\s+\d+\s+percentage\s+points?\s+(?:since pregame|in 24 hours)"
_CLAIM_MOVE_OPT_RE = rf"(?:{_CLAIM_MOVE_REQ_RE})?"
_MALFORMED_CLAIM_RE = re.compile(
    r"[():?]|\bwins\s+by\b|\bwin\s+by\b.+\b(?:stay|win|lead|trail)\b|"
    r"\bstay\s+within\b.*\bstay\b|\bpoints\s+(?:stay|win|lead|trail)\b|"
    r"\b\d+\s+points?\s+(?:since pregame|in 24 hours)\b|"
    r"\bwin(?:s)?\s+(?:relegated|top\s+\d+|title|qf|sf|r32|win|make\s+playoffs?|make\s+cut)\b|"
    r"\bmake(?:s)?\s+playoff\b|"
    r"\b(?:o/u|over/under|vs\.?|versus|fantasy points)\b",
    re.IGNORECASE,
)

_DST_LABEL_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:"
    r"d\s*/\s*st"
    r"|d_st"
    r"|dst"
    r"|defen(?:se|ce|sive)\s*(?:/|and|or|&)\s*special\s+teams?"
    r"|special\s+teams?"
    r"|defen(?:se|ce|sive)\s+touchdowns?"
    r"|defen(?:se|ce)"
    r")(?:[^a-z0-9]|$)",
    re.IGNORECASE,
)


def _is_dst_label(*values: Any) -> bool:
    """True when any label denotes defense / special teams rather than a named player or full team."""
    return any(
        isinstance(val, str) and bool(_DST_LABEL_RE.search(val))
        for val in values
    )

CLAIM_TEMPLATES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "total_ou_line",
        re.compile(
            rf"^(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:More|Fewer)\s+than\s+{_CLAIM_NUM_RE})"
            rf"\s+total\s+{_CLAIM_UNIT_RE}{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "spread_line",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:win(?:\s+by\s+(?:\d+\s+or\s+more|more\s+than\s+{_CLAIM_NUM_RE})|"
            rf"\s+or\s+tie|\s+or\s+lose\s+by\s+(?:\d+\s+or\s+fewer|fewer\s+than\s+{_CLAIM_NUM_RE}))?)"
            rf"{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "prop_stat_line",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:"
            rf"pass(?:es)?\s+for\s+(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+yards|"
            rf"rush(?:es)?\s+for\s+(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+yards|"
            rf"(?:have|has)\s+(?:an\s+assist|"
            rf"(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+"
            rf"(?:receiving\s+yards|receptions|assists|[a-z][a-z\s-]{{1,24}}\s+yards))|"
            rf"totals?\s+(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+"
            rf"(?:passing\s+and\s+rushing|rushing\s+and\s+receiving)\s+yards|"
            rf"throws?\s+(?:an?\s+(?:passing\s+touchdown|interception)|"
            rf"(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+(?:passing\s+touchdowns?|interceptions?))|"
            rf"scores?\s+(?:a\s+(?:(?:rushing\s+|receiving\s+)?touchdown|goal|point)|"
            rf"(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+"
            rf"(?:(?:rushing\s+|receiving\s+)?touchdowns?|points|goals))|"
            rf"completes?\s+(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+passes|"
            rf"makes?\s+(?:a\s+three-pointer|(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+three-pointers?)|"
            rf"grabs?\s+(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+rebounds|"
            rf"records?\s+(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+[a-z][a-z\s-]{{1,24}}|"
            rf"reach(?:es)?\s+(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+[a-z][a-z\s-]{{1,28}}"
            rf"){_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "player_touchdown",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+scores\s+(?:a\s+|the\s+(?:first|last)\s+)?touchdown{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "player_binary_milestone",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:records\s+a\s+(?:double|triple)[\s-]double|"
            rf"hits\s+a\s+home\s+run|scores\s+a\s+hat\s+trick|keeps\s+a\s+clean\s+sheet|"
            rf"makes\s+a\s+hole\s+in\s+one){_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "team_total_line",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+scores?\s+"
            rf"(?:a\s+(?:goal|run|point)|"
            rf"(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:more|fewer)\s+than\s+{_CLAIM_NUM_RE})\s+"
            rf"{_CLAIM_UNIT_RE}){_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "period_total_line",
        re.compile(
            rf"^(?:A\s+(?:goal|run|point)|"
            rf"(?:{_CLAIM_NUM_RE}\s+or\s+(?:more|fewer)|(?:More|Fewer)\s+than\s+{_CLAIM_NUM_RE})"
            rf"\s+{_CLAIM_UNIT_RE})\s+{_CLAIM_PERIOD_IN_RE}{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "period_spread",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:lead(?:\s+(?:or\s+tie|by\s+(?:\d+\s+or\s+more|more\s+than\s+{_CLAIM_NUM_RE})))?\s+at\s+halftime|"
            rf"(?:stay\s+within\s+\d+|trail\s+by\s+fewer\s+than\s+{_CLAIM_NUM_RE})\s+(?:at\s+halftime|{_CLAIM_PERIOD_IN_RE})|"
            rf"win\s+(?:or\s+tie\s+)?{_CLAIM_PERIOD_NOUN_RE}(?:\s+by\s+(?:\d+\s+or\s+more|more\s+than\s+{_CLAIM_NUM_RE}))?)"
            rf"{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "period_tie",
        re.compile(rf"^Game is tied\s+{_CLAIM_PERIOD_IN_RE}{_CLAIM_MOVE_OPT_RE}$"),
    ),
    (
        "period_winner",
        re.compile(rf"^{_CLAIM_ENTITY_RE}\s+win\s+{_CLAIM_PERIOD_NOUN_RE}{_CLAIM_MOVE_OPT_RE}$"),
    ),
    (
        "oddity_overtime",
        re.compile(rf"^Game goes to overtime{_CLAIM_MOVE_OPT_RE}$"),
    ),
    (
        "oddity_safety",
        re.compile(rf"^A safety is scored in the game{_CLAIM_MOVE_OPT_RE}$"),
    ),
    (
        "oddity_two_point",
        re.compile(rf"^A two-point conversion succeeds{_CLAIM_MOVE_OPT_RE}$"),
    ),
    (
        "oddity_btts",
        re.compile(rf"^Both teams to score{_CLAIM_MOVE_OPT_RE}$"),
    ),
    (
        "stakes_relegated",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:is|are)\s+relegated{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "stakes_top_finish",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:finish|finishes)\s+in\s+the\s+top\s+\d+{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "stakes_cut",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:make|makes|miss|misses)\s+the\s+cut{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "stakes_team_outcome",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:win|wins|make|makes|clinch|clinches|reach|reaches|lead|leads)\s+"
            rf"[A-Za-zÀ-ÖØ-öø-ÿ0-9'.&\s-]+{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
    (
        "stakes_finalist",
        re.compile(
            rf"^{_CLAIM_ENTITY_RE}\s+(?:is|are)\s+(?:an?|the)\s+[A-Za-zÀ-ÖØ-öø-ÿ0-9'.&\s-]+\s+finalist{_CLAIM_MOVE_OPT_RE}$"
        ),
    ),
)


def match_claim_template(claim: str) -> Optional[str]:
    """Return the matched named template key, or ``None`` if ``claim`` is malformed."""
    clean = _MULTISPACE_RE.sub(" ", (claim or "")).strip()
    if len(clean) < 6 or _MALFORMED_CLAIM_RE.search(clean):
        return None
    for name, pattern in CLAIM_TEMPLATES:
        if pattern.fullmatch(clean):
            return name
    return None


def _is_moved_rung(change_points: Optional[int], change_since: Optional[str]) -> bool:
    return (
        change_points is not None
        and abs(change_points) >= LADDER_MOVE_MIN_POINTS
        and change_since in {"pregame", "24h"}
    )


def _format_movement_clause(change_points: int, change_since: str) -> str:
    abs_chg = abs(change_points)
    direction = "up" if change_points > 0 else "down"
    pt_word = "percentage point" if abs_chg == 1 else "percentage points"
    when = "since pregame" if change_since == "pregame" else "in 24 hours"
    return f"{direction} {abs_chg} {pt_word} {when}"


def _select_ladder_rung(
    rungs: list[dict[str, Any]],
    *,
    excluded: Counter[str],
) -> Optional[dict[str, Any]]:
    """Select one nugget per ladder: moved rung if any moved >=3pt, else middle nearest 50%."""
    if not rungs:
        return None
    moved = [r for r in rungs if r["moved"]]
    if moved:
        pick = min(
            moved,
            key=lambda r: (
                -r["abs_chg"],
                abs(r["prob"] - 0.50),
                r["prefer_order"],
                -r["score"],
                r["cand"]["id"],
            ),
        )
        return pick["cand"]

    middle = [r for r in rungs if LADDER_MIDDLE_PROB_MIN <= r["prob"] <= LADDER_MIDDLE_PROB_MAX]
    if not middle:
        excluded["far_rung_unmoved"] += len(rungs)
        return None
    pick = min(
        middle,
        key=lambda r: (
            abs(r["prob"] - 0.50),
            r["prefer_order"],
            -r["score"],
            r["cand"]["id"],
        ),
    )
    return pick["cand"]


def _select_nugget_form(
    *,
    change_points: Optional[int],
    change_since: Optional[str],
    default_form: str,
) -> str:
    if change_since == "pregame" and change_points is not None and abs(change_points) >= 3:
        return "pregame_vs_now"
    return default_form


def _is_even_set_line(
    prob: float,
    change_points: Optional[int],
    *,
    is_set_line: bool,
) -> bool:
    if not is_set_line:
        return False
    pct = _nugget_percent(prob)
    return 48 <= pct <= 52 and (change_points is None or abs(change_points) < 3)


def _compute_score(
    *,
    prob: float,
    change_points: Optional[int],
    change_since: Optional[str] = None,
    is_live: bool,
    source_count: int = 1,
    has_picture: bool = False,
    stakes_tier: Optional[int] = None,
    base_bonus: float = 0.0,
    is_set_line: bool = False,
) -> tuple[float, str]:
    reasons: list[str] = []
    score = base_bonus

    move_abs = abs(change_points) if change_points is not None else 0
    if move_abs > 0:
        move_w = move_abs * (5.2 if is_live else 4.5)
        score += move_w
        sign = "+" if (change_points or 0) > 0 else ""
        pt_word = "percentage point" if move_abs == 1 else "percentage points"
        when = "since pregame" if change_since == "pregame" else "in 24h"
        reasons.append(f"Moved {sign}{change_points} {pt_word} {when}")

    is_even_line = _is_even_set_line(prob, change_points, is_set_line=is_set_line)
    if not is_set_line and prob >= 0.72:
        score += 8.0
        reasons.append("strong favorite")

    if is_live and 0.15 <= prob <= 0.85:
        score += 6.0
        reasons.append("live shift")

    if source_count >= 2:
        score += min(source_count, 5) * 3.0
        reasons.append("multi-source")

    if has_picture:
        score += 4.0

    if stakes_tier is not None and stakes_tier <= 2:
        score += 16.0 if stakes_tier == 1 else 12.0
        reasons.append("season stakes")

    if not reasons:
        reasons.append("set line" if is_even_line else "top active market")

    return score, " · ".join(reasons[:3])


def _collect_game_market_ids(game_markets: Mapping[str, Any]) -> set[int]:
    ids: set[int] = set()
    for sec in ("totals", "spreads", "team_totals", "player_props", "period_markets", "other"):
        for row in game_markets.get(sec) or ():
            if isinstance(row, Mapping):
                mid = row.get("_market_id") or row.get("market_id")
                if isinstance(mid, int):
                    ids.add(mid)
    om_map = game_markets.get("outcome_market_ids")
    if isinstance(om_map, Mapping):
        for val in om_map.values():
            if isinstance(val, int):
                ids.add(val)
    for mid in game_markets.get("stream_market_ids") or ():
        if isinstance(mid, int):
            ids.add(mid)
    return ids


def _is_game_own_futures_row(
    row: Mapping[str, Any],
    *,
    game_market_ids: set[int],
    home_team: str,
    away_team: str,
) -> bool:
    mid = row.get("market_id")
    if isinstance(mid, int) and mid in game_market_ids:
        return True
    dc = str(row.get("display_category") or row.get("category") or "").strip().lower()
    if any(tok in dc for tok in _GAME_OWN_CATEGORIES):
        return True
    mname = str(row.get("market_name") or "")
    low_name = mname.lower()
    if _GAME_OWN_NAME_HINT_RE.search(mname):
        return True
    h_low = home_team.strip().lower()
    a_low = away_team.strip().lower()
    if h_low and a_low and h_low in low_name and a_low in low_name:
        if any(k in low_name for k in ("spread", "total", "quarter", "half", "winner", "prop")):
            return True
    return False


def _total_unit_word(sport: str) -> str:
    s = (sport or "").lower()
    if "soccer" in s:
        return "goals"
    if "hockey" in s or "nhl" in s:
        return "goals"
    if "baseball" in s or "mlb" in s:
        return "runs"
    return "points"


_TEAM_MATCH_STOPWORDS = frozenset({
    "fc", "sc", "cf", "ac", "afc", "nfc", "city", "state", "united", "real",
    "club", "athletic", "sporting", "san", "los", "las", "new", "bay", "fort",
    "st", "saint", "de", "la", "the", "and", "of", "at", "vs", "win", "wins",
    "over", "under", "more", "than", "points", "point", "yes", "no", "tie",
})
_KALSHI_WINS_BY_RE = re.compile(
    r"^(.+?)\s+wins?\s+by\s+(?:over|more\s+than)\s+(\d+(?:\.\d+)?)(?:\s+points?)?$",
    re.IGNORECASE,
)
_KALSHI_AT_LEAST_BY_RE = re.compile(
    r"^(.+?)\s+wins?\s+by\s+at\s+least\s+(\d+)(?:\s+points?)?$",
    re.IGNORECASE,
)


def _extract_kalshi_spread_clause(raw: str) -> Optional[tuple[str, float]]:
    clean = sanitize_nugget_text(raw or "").strip()
    m = _KALSHI_WINS_BY_RE.match(clean)
    if m:
        try:
            return m.group(1).strip(), -abs(float(m.group(2)))
        except ValueError:
            return None
    m_least = _KALSHI_AT_LEAST_BY_RE.match(clean)
    if m_least:
        try:
            margin = int(m_least.group(2))
            if margin >= 1:
                return m_least.group(1).strip(), -(float(margin) - 0.5)
        except ValueError:
            return None
    return None


def _resolve_known_team(raw: str, *, home_team: str, away_team: str) -> Optional[str]:
    """Resolve ``raw`` strictly to ``away_team`` or ``home_team``, else ``None``."""
    clean = sanitize_nugget_text(raw or "").strip()
    if not clean:
        return None
    kalshi_clause = _extract_kalshi_spread_clause(clean)
    if kalshi_clause is not None:
        clean = kalshi_clause[0]
    low = re.sub(r"(?<=\w\s)st\.?$", "state", clean.lower())
    if low in {"yes", "no", "over", "under", "draw", "tie"}:
        return None

    a_low = away_team.strip().lower()
    h_low = home_team.strip().lower()
    if a_low and (low == a_low or (len(low) >= 3 and low in a_low and low not in h_low) or (a_low in low and h_low not in low)):
        return away_team
    if h_low and (low == h_low or (len(low) >= 3 and low in h_low and low not in a_low) or (h_low in low and a_low not in low)):
        return home_team

    raw_toks = {
        tok
        for tok in re.findall(r"[^\W_]+", low)
        if len(tok) >= 4 and tok not in _TEAM_MATCH_STOPWORDS
    }
    if not raw_toks:
        return None
    a_toks = {tok for tok in re.findall(r"[^\W_]+", a_low) if len(tok) >= 4 and tok not in _TEAM_MATCH_STOPWORDS}
    h_toks = {tok for tok in re.findall(r"[^\W_]+", h_low) if len(tok) >= 4 and tok not in _TEAM_MATCH_STOPWORDS}
    a_hits = len(raw_toks & a_toks)
    h_hits = len(raw_toks & h_toks)
    if a_hits > 0 and h_hits == 0:
        return away_team
    if h_hits > 0 and a_hits == 0:
        return home_team
    if a_hits != h_hits and max(a_hits, h_hits) > 0:
        return away_team if a_hits > h_hits else home_team
    return None


def _team_subject(
    team_name: str,
    *,
    home_team: str,
    away_team: str,
    home_logo: Optional[str],
    away_logo: Optional[str],
) -> dict[str, Any]:
    clean_name = team_name.strip() or home_team
    resolved = _resolve_known_team(clean_name, home_team=home_team, away_team=away_team)
    logo: Optional[str] = None
    if resolved == away_team:
        logo = away_logo
        clean_name = away_team
    elif resolved == home_team:
        logo = home_logo
        clean_name = home_team
    return {
        "name": clean_name,
        "image_url": logo,
        "image_kind": "logo" if logo else None,
    }


def _candidate_dict(
    *,
    nid: str,
    kind: str,
    subject: dict[str, Any],
    claim: str,
    prob: float,
    change_points: Optional[int],
    change_since: Optional[str],
    pregame_percent: Optional[int],
    pregame_mark_source: Optional[str] = None,
    form: str,
    rank_reason: str,
    score: float,
    observed_at: Optional[str],
    source_surface: str,
    source_market_id: Optional[int] = None,
    source_outcome_id: Optional[int] = None,
    dedup_key: Optional[str] = None,
    is_even_line: bool = False,
) -> dict[str, Any]:
    clean_claim = sanitize_nugget_text(claim)
    clean_reason = sanitize_nugget_text(rank_reason)
    return {
        "id": nid,
        "kind": kind,
        "kind_label": NUGGET_KIND_LABELS[kind],
        "subject": subject,
        "claim": clean_claim,
        "probability": prob,
        "percent": _nugget_percent(prob),
        "change_points": change_points,
        "change_since": change_since,
        "pregame_percent": pregame_percent,
        "pregame_mark_source": pregame_mark_source,
        "form": form,
        "rank_reason": clean_reason,
        "score": round(score, 2),
        "observed_at": observed_at,
        "source_surface": source_surface,
        "source_market_id": source_market_id,
        "source_outcome_id": source_outcome_id,
        "_dedup_key": dedup_key or nid,
        "_is_even_line": is_even_line,
    }


_MATCHUP_PREFIX_RE = re.compile(
    r"^[^:]+?\b(?:vs\.?|versus|@|at)\b[^:]*:\s*",
    re.IGNORECASE,
)
_PERIOD_TOKEN_RE = re.compile(
    r"\b(1Q|Q1|2Q|Q2|3Q|Q3|4Q|Q4|1H|H1|2H|H2|OT|1P|2P|3P|"
    r"1st\s+quarter|first\s+quarter|2nd\s+quarter|second\s+quarter|"
    r"3rd\s+quarter|third\s+quarter|4th\s+quarter|fourth\s+quarter|"
    r"1st\s+half|first\s+half|2nd\s+half|second\s+half|overtime)\b",
    re.IGNORECASE,
)
_OU_LINE_RE = re.compile(
    r"\b(?:o/u|over/under|total(?:\s+points|\s+goals|\s+runs)?)\b[^0-9+-]*([0-9]+(?:\.[0-9]+)?)",
    re.IGNORECASE,
)
_PAREN_LINE_RE = re.compile(r"\(([+-]?[0-9]+(?:\.[0-9]+)?)\)")
_SIDE_PAREN_RE = re.compile(r"\(\s*(over|under)\s*\)", re.IGNORECASE)
_UNREADABLE_CLAIM_RE = re.compile(r"[:?]|\bo/u\b|\bover/under\b|\bvs\.?\b", re.IGNORECASE)
_SPREAD_TEAM_TOK_RE = r"(?:[^\W_]|['.-])+"
_SPREAD_PAREN_TEAM_RE = re.compile(
    rf"({_SPREAD_TEAM_TOK_RE}(?:\s+{_SPREAD_TEAM_TOK_RE}){{0,4}})\s*\(\s*([+-]?\d+(?:\.\d+)?)\s*\)"
)
_SPREAD_INLINE_TEAM_RE = re.compile(
    rf"({_SPREAD_TEAM_TOK_RE}(?:\s+{_SPREAD_TEAM_TOK_RE}){{0,4}})\s+([+-]\d+(?:\.\d+)?)\b"
)
_GOAL_SPORT_TOKENS = ("soccer", "hockey", "nhl", "ahl", "khl")

_LEAGUE_CONFERENCE_TEAMS: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "nfl": (
        (
            "the AFC",
            (
                "buffalo bills", "miami dolphins", "new england patriots", "new york jets",
                "baltimore ravens", "cincinnati bengals", "cleveland browns", "pittsburgh steelers",
                "houston texans", "indianapolis colts", "jacksonville jaguars", "tennessee titans",
                "denver broncos", "kansas city chiefs", "las vegas raiders", "los angeles chargers",
            ),
        ),
        (
            "the NFC",
            (
                "dallas cowboys", "new york giants", "philadelphia eagles", "washington commanders",
                "chicago bears", "detroit lions", "green bay packers", "minnesota vikings",
                "atlanta falcons", "carolina panthers", "new orleans saints", "tampa bay buccaneers",
                "arizona cardinals", "los angeles rams", "san francisco 49ers", "seattle seahawks",
            ),
        ),
    ),
    "nba": (
        (
            "the Eastern Conference",
            (
                "boston celtics", "brooklyn nets", "new york knicks", "philadelphia 76ers",
                "toronto raptors", "chicago bulls", "cleveland cavaliers", "detroit pistons",
                "indiana pacers", "milwaukee bucks", "atlanta hawks", "charlotte hornets",
                "miami heat", "orlando magic", "washington wizards",
            ),
        ),
        (
            "the Western Conference",
            (
                "dallas mavericks", "houston rockets", "memphis grizzlies", "new orleans pelicans",
                "san antonio spurs", "denver nuggets", "minnesota timberwolves", "oklahoma city thunder",
                "portland trail blazers", "utah jazz", "golden state warriors", "los angeles clippers",
                "los angeles lakers", "phoenix suns", "sacramento kings",
            ),
        ),
    ),
    "nhl": (
        (
            "the Eastern Conference",
            (
                "boston bruins", "buffalo sabres", "detroit red wings", "florida panthers",
                "montreal canadiens", "ottawa senators", "tampa bay lightning", "toronto maple leafs",
                "carolina hurricanes", "columbus blue jackets", "new jersey devils", "new york islanders",
                "new york rangers", "philadelphia flyers", "pittsburgh penguins", "washington capitals",
            ),
        ),
        (
            "the Western Conference",
            (
                "chicago blackhawks", "colorado avalanche", "dallas stars", "minnesota wild",
                "nashville predators", "st. louis blues", "utah hockey club", "utah mammoth",
                "winnipeg jets", "anaheim ducks", "calgary flames", "edmonton oilers",
                "los angeles kings", "san jose sharks", "seattle kraken", "vancouver canucks",
                "vegas golden knights",
            ),
        ),
    ),
    "mlb": (
        (
            "the AL",
            (
                "baltimore orioles", "boston red sox", "new york yankees", "tampa bay rays",
                "toronto blue jays", "chicago white sox", "cleveland guardians", "detroit tigers",
                "kansas city royals", "minnesota twins", "houston astros", "los angeles angels",
                "athletics", "oakland athletics", "seattle mariners", "texas rangers",
            ),
        ),
        (
            "the NL",
            (
                "atlanta braves", "miami marlins", "new york mets", "philadelphia phillies",
                "washington nationals", "chicago cubs", "cincinnati reds", "milwaukee brewers",
                "pittsburgh pirates", "st. louis cardinals", "arizona diamondbacks",
                "colorado rockies", "los angeles dodgers", "san diego padres", "san francisco giants",
            ),
        ),
    ),
}


def _strip_matchup_prefix(raw: str) -> str:
    text = sanitize_nugget_text(raw or "")
    for _ in range(2):
        nxt = _MATCHUP_PREFIX_RE.sub("", text).strip(" :-–—|")
        if nxt == text:
            break
        text = nxt
    return text


def _plain_period_phrases(period_raw: str, market_name: str = "") -> Optional[tuple[str, str]]:
    for src in (period_raw, market_name):
        if not src:
            continue
        m = _PERIOD_TOKEN_RE.search(src)
        token = (m.group(1) if m else src).strip().lower()
        token = re.sub(r"\s+", " ", token)
        mapping = {
            "1q": ("in the first quarter", "the first quarter"),
            "q1": ("in the first quarter", "the first quarter"),
            "1st quarter": ("in the first quarter", "the first quarter"),
            "first quarter": ("in the first quarter", "the first quarter"),
            "2q": ("in the second quarter", "the second quarter"),
            "q2": ("in the second quarter", "the second quarter"),
            "2nd quarter": ("in the second quarter", "the second quarter"),
            "second quarter": ("in the second quarter", "the second quarter"),
            "3q": ("in the third quarter", "the third quarter"),
            "q3": ("in the third quarter", "the third quarter"),
            "3rd quarter": ("in the third quarter", "the third quarter"),
            "third quarter": ("in the third quarter", "the third quarter"),
            "4q": ("in the fourth quarter", "the fourth quarter"),
            "q4": ("in the fourth quarter", "the fourth quarter"),
            "4th quarter": ("in the fourth quarter", "the fourth quarter"),
            "fourth quarter": ("in the fourth quarter", "the fourth quarter"),
            "1h": ("in the first half", "the first half"),
            "h1": ("in the first half", "the first half"),
            "1st half": ("in the first half", "the first half"),
            "first half": ("in the first half", "the first half"),
            "2h": ("in the second half", "the second half"),
            "h2": ("in the second half", "the second half"),
            "2nd half": ("in the second half", "the second half"),
            "second half": ("in the second half", "the second half"),
            "ot": ("in overtime", "overtime"),
            "overtime": ("in overtime", "overtime"),
            "1p": ("in the first period", "the first period"),
            "2p": ("in the second period", "the second period"),
            "3p": ("in the third period", "the third period"),
        }
        if token in mapping:
            return mapping[token]
    return None


def _resolve_team_display(raw: str, *, home_team: str, away_team: str) -> str:
    resolved = _resolve_known_team(raw, home_team=home_team, away_team=away_team)
    if resolved is not None:
        return resolved
    return sanitize_nugget_text(raw or "").strip()


def _looks_like_clean_claim(claim: str) -> bool:
    if not claim or len(claim.strip()) < 6:
        return False
    if "(" in claim or ")" in claim:
        return False
    return not _UNREADABLE_CLAIM_RE.search(claim)


def _plain_spread_claim(
    team: str,
    spread: float,
    *,
    period_in: Optional[str] = None,
    period_noun: Optional[str] = None,
) -> str:
    mag = abs(spread)
    is_half_point = abs(mag - math.floor(mag) - 0.5) < 1e-6
    is_first_half = period_in == "in the first half"

    if abs(spread) < 1e-9:
        if period_in is None:
            return f"{team} win"
        if is_first_half:
            return f"{team} lead at halftime"
        return f"{team} win {period_noun or period_in}"

    if spread < 0:
        if is_half_point:
            need = int(math.floor(mag)) + 1
            if period_in is None:
                return f"{team} win by {need} or more"
            if is_first_half:
                return f"{team} lead by {need} or more at halftime"
            return f"{team} win {period_noun} by {need} or more"
        n_s = _format_num(mag)
        if period_in is None:
            return f"{team} win by more than {n_s}"
        if is_first_half:
            return f"{team} lead by more than {n_s} at halftime"
        return f"{team} win {period_noun} by more than {n_s}"

    if is_half_point:
        margin = int(math.floor(mag))
        if period_in is None:
            return f"{team} win or tie" if margin == 0 else f"{team} win or lose by {margin} or fewer"
        if is_first_half:
            return (
                f"{team} lead or tie at halftime"
                if margin == 0
                else f"{team} stay within {margin} at halftime"
            )
        return (
            f"{team} win or tie {period_noun}"
            if margin == 0
            else f"{team} stay within {margin} {period_in}"
        )

    n_s = _format_num(mag)
    if period_in is None:
        return f"{team} win or lose by fewer than {n_s}"
    if is_first_half:
        return f"{team} trail by fewer than {n_s} at halftime"
    return f"{team} trail by fewer than {n_s} {period_in}"


def _parse_spread_threshold(
    row: Mapping[str, Any],
    *,
    subj_name: str,
    home_team: str,
    away_team: str,
) -> Optional[float]:
    out_name = sanitize_nugget_text(str(row.get("outcome_name") or "")).strip()
    kalshi_clause = _extract_kalshi_spread_clause(out_name)
    if kalshi_clause is not None:
        return kalshi_clause[1]

    out_m = re.search(r"([+-]\d+(?:\.\d+)?)", out_name)
    if out_m:
        try:
            return float(out_m.group(1))
        except ValueError:
            pass

    mname_clean = _strip_matchup_prefix(str(row.get("market_name") or ""))
    for pattern in (_SPREAD_PAREN_TEAM_RE, _SPREAD_INLINE_TEAM_RE):
        m = pattern.search(mname_clean)
        if not m:
            continue
        raw_team = m.group(1)
        for _ in range(2):
            nxt = re.sub(
                r"^(?:1H|2H|1Q|2Q|3Q|4Q|1P|2P|3P|(?:1st|first|2nd|second|3rd|third|4th|fourth)\s+(?:half|quarter|period)|overtime|spread|point\s+spread)\b[:\s-]*",
                "",
                raw_team,
                flags=re.I,
            ).strip()
            if nxt == raw_team:
                break
            raw_team = nxt
        if not raw_team or not re.search(r"[^\W\d_]", raw_team):
            continue
        try:
            val = float(m.group(2))
        except ValueError:
            continue
        named_team = _resolve_known_team(raw_team, home_team=home_team, away_team=away_team)
        if named_team and subj_name:
            if named_team.lower() == subj_name.lower():
                return val
            if (
                home_team
                and away_team
                and {named_team.lower(), subj_name.lower()} == {home_team.lower(), away_team.lower()}
            ):
                return -val
        out_low = out_name.lower()
        if (
            not out_name
            or out_low in {"yes", "no", "over", "under", "draw", "tie"}
            or not re.search(r"[^\W\d_]", out_name)
        ):
            return None
        if _resolve_known_team(out_name, home_team=raw_team, away_team="") is not None:
            return val
        return -val

    thresh = row.get("threshold")
    if isinstance(thresh, (int, float)) and not isinstance(thresh, bool):
        return float(thresh)
    return None


def _resolve_team_conference(team: str, *, sport: str = "") -> str:
    low_t = sanitize_nugget_text(team or "").strip().lower()
    low_s = (sport or "").lower()
    if "nfl" in low_s or "football" in low_s:
        families = ("nfl",)
    elif "nba" in low_s or "basketball" in low_s:
        families = ("nba",)
    elif "nhl" in low_s or "hockey" in low_s:
        families = ("nhl",)
    elif "mlb" in low_s or "baseball" in low_s:
        families = ("mlb",)
    else:
        families = ("nfl", "nba", "nhl", "mlb")

    for fam in families:
        for conf_name, teams in _LEAGUE_CONFERENCE_TEAMS[fam]:
            for canonical in teams:
                mascot = canonical.rsplit(" ", 1)[-1]
                if low_t == canonical or (len(low_t) >= 4 and (low_t in canonical or mascot == low_t or canonical.endswith(f" {low_t}"))):
                    return conf_name
    return "their conference"


def _champion_prize_for_sport(sport: str = "") -> str:
    low_s = (sport or "").strip().lower()
    if not low_s:
        return "the title"
    if "soccer_epl" in low_s or low_s == "epl" or "premier league" in low_s:
        return "the Premier League"
    if "la_liga" in low_s or "la liga" in low_s:
        return "La Liga"
    if "bundesliga" in low_s:
        return "the Bundesliga"
    if "serie_a" in low_s or "serie a" in low_s:
        return "Serie A"
    if "ligue_one" in low_s or "ligue_1" in low_s or "ligue 1" in low_s:
        return "Ligue 1"
    if "europa_conference" in low_s or "conference_league" in low_s or "conference league" in low_s:
        return "the UEFA Conference League"
    if "champs_league" in low_s or "champions_league" in low_s or "champions league" in low_s:
        return "the Champions League"
    if "europa_league" in low_s or "europa league" in low_s:
        return "the Europa League"
    if "fa_cup" in low_s or "fa cup" in low_s:
        return "the FA Cup"
    if "efl_cup" in low_s or "efl cup" in low_s or "carabao" in low_s:
        return "the EFL Cup"
    if "mls" in low_s:
        return "the MLS Cup"
    if "world_cup" in low_s or "world cup" in low_s:
        return "the World Cup"
    if "nfl" in low_s:
        return "the Super Bowl"
    if "nhl" in low_s:
        return "the Stanley Cup"
    if "mlb" in low_s:
        return "the World Series"
    if "wnba" in low_s:
        return "the WNBA title"
    if "nba" in low_s:
        return "the NBA title"
    if "ncaaf" in low_s or "ncaab" in low_s or "wncaab" in low_s:
        return "the national championship"
    if "golf" in low_s:
        return "the tournament"
    return "the title"


def _normalize_prize_phrase(prize: str, *, team: str, sport: str = "") -> str:
    clean = _MULTISPACE_RE.sub(" ", prize).strip(" :-–—")
    low = clean.lower()
    if low in {"champion", "championship", "league champion", "title", "outright winner"}:
        return _champion_prize_for_sport(sport)
    if low in {"conference", "conference champion", "conference championship", "conference title"}:
        return _resolve_team_conference(team, sport=sport)
    if low in {"nfl super bowl", "super bowl"} or "super bowl" in low:
        return "the Super Bowl"
    if low in {"nhl stanley cup", "stanley cup", "stanley cup finals"} or "stanley cup" in low:
        return "the Stanley Cup"
    if low in {"mlb world series", "world series"} or "world series" in low:
        return "the World Series"
    if "college football national championship" in low or low == "national championship":
        return "the national championship"
    if "premier league" in low:
        return "the Premier League"
    if "la liga" in low:
        return "La Liga"
    if "bundesliga" in low:
        return "the Bundesliga"
    if "serie a" in low:
        return "Serie A"
    if "ligue 1" in low:
        return "Ligue 1"
    if "conference league" in low:
        return "the UEFA Conference League"
    if "champions league" in low:
        return "the Champions League"
    if "europa league" in low:
        return "the Europa League"
    if "fa cup" in low:
        return "the FA Cup"
    if "efl cup" in low or "carabao cup" in low:
        return "the EFL Cup"
    if "mls cup" in low:
        return "the MLS Cup"
    if "world cup" in low:
        return "the World Cup"
    if "wnba" in low and ("championship" in low or "finals" in low or "title" in low):
        return "the WNBA title"
    if low in {"nba championship", "nba finals"}:
        return "the NBA Finals"
    if low == "nba cup":
        return "the NBA Cup"
    if low in {"afc champion", "afc championship", "afc title"}:
        return "the AFC"
    if low in {"nfc champion", "nfc championship", "nfc title"}:
        return "the NFC"
    if low in {"eastern conference champion", "eastern conference championship", "eastern conference"}:
        return "the Eastern Conference"
    if low in {"western conference champion", "western conference championship", "western conference"}:
        return "the Western Conference"
    if low in {"al champion", "american league champion", "american league"}:
        return "the AL"
    if low in {"nl champion", "national league champion", "national league"}:
        return "the NL"
    if low in {"al / nl champ", "al/nl champ", "pennant"}:
        return "the pennant"
    if re.fullmatch(r"(?:afc|nfc|al|nl)\s+(?:north|south|east|west|central)", low):
        parts = clean.split()
        return f"the {parts[0].upper()} {parts[1].capitalize()}"
    if low in {"playoff", "playoffs", "postseason"}:
        return "the playoffs"
    if low in {"division", "the division", "division winner", "division title"}:
        return "the division"
    cleaned_label = re.sub(r"\bDivision Winner\b", "the division", clean, flags=re.I)
    cleaned_label = re.sub(r"\bChampion\b", "title", cleaned_label, flags=re.I)
    cleaned_label = _MULTISPACE_RE.sub(" ", re.sub(r"\bWinner\b", "", cleaned_label, flags=re.I)).strip(" :-–—")
    if cleaned_label.lower() in {"title", "championship", ""}:
        return _champion_prize_for_sport(sport) if clean else ""
    return cleaned_label


def _plain_moment_parts(
    row: Mapping[str, Any],
    *,
    home_team: str,
    away_team: str,
    unit: str,
    change_points: Optional[int],
    change_since: Optional[str],
) -> Optional[tuple[str, Optional[tuple[str, str]], int, Optional[str]]]:
    """Return ``(claim, ladder_key, prefer_order, canonical_team)`` for a period row."""
    period_raw = str(row.get("period") or "").strip()
    mname_clean = _strip_matchup_prefix(str(row.get("market_name") or ""))
    oname_clean = sanitize_nugget_text(str(row.get("outcome_name") or ""))
    side_paren = _SIDE_PAREN_RE.search(mname_clean)
    mname_no_side = _SIDE_PAREN_RE.sub("", mname_clean).strip()
    phrases = _plain_period_phrases(period_raw, mname_no_side)
    if phrases is None:
        return None
    period_in, period_noun = phrases
    moved = _is_moved_rung(change_points, change_since)

    # 1. Period totals ladder
    side_word: Optional[str] = None
    for cand_side in (oname_clean, str(row.get("side") or ""), side_paren.group(1) if side_paren else ""):
        low_s = cand_side.strip().lower()
        if low_s.startswith("under"):
            side_word = "Under"
            break
        if low_s.startswith("over"):
            side_word = "Over"
            break
    ou_m = _OU_LINE_RE.search(mname_no_side)
    num_str = _format_num(row.get("threshold")) or (ou_m.group(1) if ou_m else "")
    if side_word and num_str:
        claim = _format_over_under_total_claim(
            num_str,
            unit,
            is_under=(side_word == "Under"),
            suffix=period_in,
        )
        if moved and change_points is not None and change_since is not None:
            claim = f"{claim}, {_format_movement_clause(change_points, change_since)}"
        prefer = 0 if side_word == "Over" else 1
        return claim, (period_noun, "total"), prefer, None

    # 2. Period spreads ladder
    low_m = mname_no_side.lower()
    if "spread" in low_m or row.get("threshold") is not None or _extract_kalshi_spread_clause(oname_clean) is not None:
        team_raw = oname_clean
        kalshi_sp = _extract_kalshi_spread_clause(oname_clean)
        if kalshi_sp is not None:
            team_raw = kalshi_sp[0]
        elif not team_raw or team_raw.lower() in {"yes", "no"}:
            team_raw = _PAREN_LINE_RE.sub("", mname_no_side.split(":", 1)[-1]).strip()
        team_disp = _resolve_known_team(team_raw, home_team=home_team, away_team=away_team)
        if team_disp is None:
            return None
        sp_val = _parse_spread_threshold(
            row,
            subj_name=team_disp,
            home_team=home_team,
            away_team=away_team,
        )
        if sp_val is not None:
            claim = _plain_spread_claim(
                team_disp,
                sp_val,
                period_in=period_in,
                period_noun=period_noun,
            )
            if moved and change_points is not None and change_since is not None:
                claim = f"{claim}, {_format_movement_clause(change_points, change_since)}"
            prefer = 0 if sp_val < 0 else 1
            return claim, (period_noun, "spread"), prefer, team_disp

    # 3. Period winner / tie (non-ladder; team must resolve strictly)
    if oname_clean:
        if oname_clean.lower() in {"draw", "tie"}:
            claim = f"Game is tied {period_in}"
            if moved and change_points is not None and change_since is not None:
                claim = f"{claim}, {_format_movement_clause(change_points, change_since)}"
            return claim, None, 1, None
        team_disp = _resolve_known_team(oname_clean, home_team=home_team, away_team=away_team)
        if team_disp is not None and any(
            tok in low_m for tok in ("winner", "moneyline", "result", "win", "lead", "quarter", "half", "period")
        ):
            claim = f"{team_disp} win {period_noun}"
            if moved and change_points is not None and change_since is not None:
                claim = f"{claim}, {_format_movement_clause(change_points, change_since)}"
            return claim, None, 0, team_disp

    return None


def _plain_moment_claim(
    row: Mapping[str, Any],
    *,
    home_team: str,
    away_team: str,
    unit: str,
    prob: float,
    change_points: Optional[int],
    change_since: Optional[str] = None,
) -> Optional[str]:
    del prob
    parts = _plain_moment_parts(
        row,
        home_team=home_team,
        away_team=away_team,
        unit=unit,
        change_points=change_points,
        change_since=change_since,
    )
    return parts[0] if parts is not None else None


def _plain_oddity_claim(
    row: Mapping[str, Any],
    *,
    home_team: str,
    away_team: str,
    unit: str,
    sport: str = "",
) -> Optional[str]:
    del home_team, away_team, unit
    mname = _strip_matchup_prefix(str(row.get("market_name") or ""))
    oname = sanitize_nugget_text(str(row.get("outcome_name") or ""))
    low_m = mname.lower()
    low_o = oname.lower()

    # Touchdown scorer markets ("1st Touchdown: Mike Gesicki", "Chase Brown: Anytime Touchdown")
    if "touchdown" in low_m or "touchdown" in low_o or "first td" in low_m:
        if _is_dst_label(mname, oname):
            return None
        if "team first td" in low_m or re.search(
            r"\b(?:1st|first)\s+(?!touchdown\b)[a-z0-9'.-]+\s+touchdown\b", low_m
        ):
            return None
        scorer = ""
        if ":" in mname:
            left, right = mname.split(":", 1)
            if "touchdown" in left.lower() and right.strip():
                scorer = right.strip()
            elif (
                "touchdown" in right.lower()
                and "touchdown" not in left.lower()
                and left.strip()
                and low_o in {"yes", ""}
            ):
                scorer = left.strip()
        if not scorer and low_o not in {"yes", "no", "over", "under", ""}:
            scorer = oname
        if scorer and "total" not in low_m and _looks_like_clean_claim(scorer):
            if any(k in low_m for k in ("1st", "first")):
                return f"{scorer} scores the first touchdown"
            if "last" in low_m:
                return f"{scorer} scores the last touchdown"
            return f"{scorer} scores a touchdown"

    # Overtime
    if "overtime" in low_m:
        if low_o in {"yes", "overtime", ""}:
            return "Game goes to overtime"
        return None

    # Safety / two-point conversion
    if "safety" in low_m and low_o in {"yes", ""}:
        return "A safety is scored in the game"
    if any(k in low_m for k in ("two-point", "two point", "2-point", "2 point")) and low_o in {"yes", ""}:
        return "A two-point conversion succeeds"

    # "Both teams to score" without an explicit qualifier only makes literal sense in goal sports
    is_goal_sport = any(tok in (sport or "").lower() for tok in _GOAL_SPORT_TOKENS)
    if "both teams to score" in low_m or "both teams score" in low_m or "btts" in low_m:
        if not is_goal_sport:
            return None
        if low_o in {"yes", ""}:
            return "Both teams to score"
        return None

    # No free-form fallback: any unmodeled oddity title (e.g. "Weather Delay") is dropped.
    return None


def _plain_stakes_claim(
    s_name: str,
    raw_label: str,
    out_name: str,
    *,
    is_player: bool = False,
    sport: str = "",
) -> str:
    label = sanitize_nugget_text(raw_label or "").strip()
    out_clean = sanitize_nugget_text(out_name or "").strip()
    target = out_clean if (out_clean and out_clean.lower() not in {"yes", "no"}) else s_name
    win_verb = "wins" if is_player else "win"
    make_verb = "makes" if is_player else "make"
    be_verb = "is" if is_player else "are"
    reach_verb = "reaches" if is_player else "reach"
    finish_verb = "finishes" if is_player else "finish"
    if not label or not target:
        return ""
    low_l = _MULTISPACE_RE.sub(" ", label.lower()).strip()
    if low_l.startswith("will "):
        return ""
    if low_l in {"relegated", "relegation", "to be relegated"}:
        return f"{target} {be_verb} relegated"
    top_m = re.fullmatch(r"(?:finish\s+(?:in\s+(?:the\s+)?)?)?top\s+(\d+)(?:\s+finish)?", low_l)
    if top_m:
        return f"{target} {finish_verb} in the top {top_m.group(1)}"
    if low_l in {"make playoffs", "make playoff", "make the playoffs", "playoffs", "postseason"}:
        return f"{target} {make_verb} the playoffs"
    if low_l in {"make cut", "make the cut"}:
        return f"{target} {make_verb} the cut"
    if low_l in {"r32", "round of 32"}:
        return f"{target} {reach_verb} the Round of 32"
    if low_l == "sweet 16":
        return f"{target} {reach_verb} the Sweet 16"
    if low_l in {"elite 8", "elite eight"}:
        return f"{target} {reach_verb} the Elite Eight"
    if low_l in {"final four", "final 4"}:
        return f"{target} {reach_verb} the Final Four"
    if low_l in {"qf", "quarterfinal", "quarterfinals", "quarter-final", "quarter-finals"}:
        return f"{target} {reach_verb} the quarterfinals"
    if low_l in {"sf", "semifinal", "semifinals", "semi-final", "semi-finals"}:
        return f"{target} {reach_verb} the semifinals"
    if low_l == "title game":
        return f"{target} {reach_verb} the title game"
    if low_l in {"final", "finals"}:
        return f"{target} {reach_verb} the final"
    if low_l in {"al / nl champ", "al/nl champ", "pennant"}:
        return f"{target} {win_verb} the pennant"
    if low_l in {"champion", "championship", "win"}:
        return f"{target} {win_verb} {_champion_prize_for_sport(sport)}"
    if low_l == "win division":
        return f"{target} {win_verb} the division"
    if "finalist" in low_l:
        award = re.sub(r"\bfinalists?\b", "", label, flags=re.I).strip()
        if not award:
            return f"{target} {be_verb} a finalist"
        article = "an" if re.match(r"^(?:[aeiouAEIOU]|[MNFHLRSX]\b|[MNFHLRSX][A-Z])", award) else "a"
        return f"{target} {be_verb} {article} {award} finalist"
    if low_l.startswith("win "):
        prize = _normalize_prize_phrase(label[4:].strip(), team=target, sport=sport)
        return f"{target} {win_verb} {prize}" if prize else ""
    if low_l.startswith("make "):
        dest = _normalize_prize_phrase(label[5:].strip(), team=target, sport=sport)
        return f"{target} {make_verb} {dest}" if dest else ""
    if target.lower() in low_l:
        rest = re.sub(re.escape(target), "", label, flags=re.I).strip(" :-–—")
        if rest:
            prize = _normalize_prize_phrase(rest, team=target, sport=sport)
            return f"{target} {win_verb} {prize}" if prize else ""
        return ""
    mascot = target.rsplit(" ", 1)[-1].lower()
    if len(mascot) >= 4 and re.match(rf"^{re.escape(mascot)}\s+(?:win|wins|to\s+win)\s+(.+)$", low_l):
        rest_m = re.match(rf"^{re.escape(mascot)}\s+(?:win|wins|to\s+win)\s+(.+)$", label, flags=re.I)
        if rest_m:
            prize = _normalize_prize_phrase(rest_m.group(1), team=target, sport=sport)
            return f"{target} {win_verb} {prize}" if prize else ""
    prize = _normalize_prize_phrase(label, team=target, sport=sport)
    if not prize or prize.lower().startswith("will "):
        return ""
    return f"{target} {win_verb} {prize}"


def _canonical_player_stat_key(raw: str) -> str:
    clean = re.sub(r"\b\d+(?:\.\d+)?\+?\b", "", (raw or "").strip().lower())
    clean = re.sub(r"[^a-z]+", "_", clean).strip("_")
    aliases = {
        "passing_tds": "passing_touchdowns",
        "pass_tds": "passing_touchdowns",
        "passing_td": "passing_touchdowns",
        "rushing_tds": "rushing_touchdowns",
        "rush_tds": "rushing_touchdowns",
        "receiving_tds": "receiving_touchdowns",
        "rec_tds": "receiving_touchdowns",
        "tds": "touchdowns",
        "td": "touchdowns",
        "pass_yds": "passing_yards",
        "rush_yds": "rushing_yards",
        "rec_yds": "receiving_yards",
        "3pm": "three_pointers",
        "threes": "three_pointers",
    }
    return aliases.get(clean, clean)


_SINGULAR_TEAM_ENDINGS: frozenset[str] = frozenset({
    "heat", "magic", "jazz", "thunder", "avalanche", "lightning", "wild", "kraken",
    "cardinal", "orange", "tide", "irish", "pack", "herd", "wave", "hurricane",
    "spirit", "reign", "current", "pride", "courage",
    "texas", "arkansas", "kansas", "illinois", "memphis", "rutgers", "umass",
    "miss", "dallas", "louis", "juventus", "betis", "santos", "nantes", "reims",
    "lens", "metz", "paris", "ajax", "fk", "fc", "sc", "cf", "ac",
    "state", "michigan", "madrid", "barcelona", "arsenal", "chelsea",
})
_PLURAL_SOCCER_WORDS: frozenset[str] = frozenset({
    "wolves", "spurs", "wanderers", "rovers", "rangers", "hibs",
})


def _subject_is_plural_team(name: str, *, is_player: bool = False) -> bool:
    """True when ``name`` takes a plural English verb (e.g. ``Buckeyes`` vs ``Ohio State``)."""
    if is_player:
        return False
    clean = sanitize_nugget_text(name or "").strip().rstrip(".")
    if not clean:
        return False
    last = clean.rsplit(" ", 1)[-1].lower()
    if last in _SINGULAR_TEAM_ENDINGS:
        return False
    if last == "sox" or last in _PLURAL_SOCCER_WORDS:
        return True
    if last.endswith(("'s", "\u2019s", "ss", "us", "is")):
        return False
    return last.endswith("s")


def _quantity_phrase(
    val_str: str,
    *,
    is_under: bool = False,
    is_at_least_count: bool = False,
) -> Optional[str]:
    """Turn a rung or O/U threshold into plain fan-English bounds."""
    try:
        v = float(val_str)
    except ValueError:
        return None
    frac = v - math.floor(v)
    if abs(frac - 0.5) < 1e-6:
        base = int(math.floor(v))
        return f"{base} or fewer" if is_under else f"{base + 1} or more"
    n_s = _format_num(v) or val_str
    if is_under:
        return f"fewer than {n_s}"
    if is_at_least_count:
        return f"{n_s} or more"
    return f"more than {n_s}"


_SINGULAR_TOTAL_UNITS: dict[str, str] = {
    "goals": "goal",
    "runs": "run",
    "points": "point",
}


def _format_over_under_total_claim(
    threshold_str: str,
    unit: str,
    *,
    is_under: bool = False,
    is_total: bool = False,
    suffix: str = "",
) -> str:
    qty = _quantity_phrase(threshold_str, is_under=is_under, is_at_least_count=False)
    if not qty:
        return ""
    if not is_total and qty == "1 or more" and unit in _SINGULAR_TOTAL_UNITS:
        singular_unit = _SINGULAR_TOTAL_UNITS[unit]
        return " ".join(p for p in (f"A {singular_unit}", suffix) if p).strip()
    if qty.startswith(("more ", "fewer ")):
        qty = qty[0].upper() + qty[1:]
    parts = [qty]
    if is_total:
        parts.append("total")
    parts.append(unit)
    if suffix:
        parts.append(suffix)
    return " ".join(parts).strip()


def _format_team_total_claim(
    team_name: str,
    threshold_str: str,
    unit: str,
    *,
    is_under: bool = False,
) -> str:
    qty = _quantity_phrase(threshold_str, is_under=is_under, is_at_least_count=False)
    if not qty or not team_name:
        return ""
    verb = "score" if _subject_is_plural_team(team_name) else "scores"
    if qty == "1 or more" and unit in _SINGULAR_TOTAL_UNITS:
        return f"{team_name} {verb} a {_SINGULAR_TOTAL_UNITS[unit]}"
    return f"{team_name} {verb} {qty} {unit}"


def _format_player_prop_expectation(
    subject_name: str,
    canonical_stat: str,
    stat_display: str,
    num_str: str,
    *,
    is_plural: bool = False,
    is_under: bool = False,
    is_at_least_count: bool = True,
) -> Optional[str]:
    clean_stat_key = re.sub(r"^team_", "", canonical_stat or "")
    qty = _quantity_phrase(
        num_str, is_under=is_under, is_at_least_count=is_at_least_count
    )
    if not subject_name or not qty:
        return None

    def v(plural_form: str, singular_form: str) -> str:
        return plural_form if is_plural else singular_form

    is_one_or_more = qty == "1 or more"
    if clean_stat_key == "passing_yards":
        return f"{subject_name} {v('pass', 'passes')} for {qty} yards"
    if clean_stat_key == "rushing_yards":
        return f"{subject_name} {v('rush', 'rushes')} for {qty} yards"
    if clean_stat_key == "receiving_yards":
        return f"{subject_name} {v('have', 'has')} {qty} receiving yards"
    if clean_stat_key in ("passing_and_rushing_yards", "passing_rushing_yards"):
        return f"{subject_name} {v('total', 'totals')} {qty} passing and rushing yards"
    if clean_stat_key in ("rushing_and_receiving_yards", "rushing_receiving_yards"):
        return f"{subject_name} {v('total', 'totals')} {qty} rushing and receiving yards"
    if clean_stat_key == "passing_touchdowns":
        if is_one_or_more:
            return f"{subject_name} {v('throw', 'throws')} a passing touchdown"
        return f"{subject_name} {v('throw', 'throws')} {qty} passing touchdowns"
    if clean_stat_key == "rushing_touchdowns":
        if is_one_or_more:
            return f"{subject_name} {v('score', 'scores')} a rushing touchdown"
        return f"{subject_name} {v('score', 'scores')} {qty} rushing touchdowns"
    if clean_stat_key == "receiving_touchdowns":
        if is_one_or_more:
            return f"{subject_name} {v('score', 'scores')} a receiving touchdown"
        return f"{subject_name} {v('score', 'scores')} {qty} receiving touchdowns"
    if clean_stat_key == "touchdowns":
        if is_one_or_more:
            return f"{subject_name} {v('score', 'scores')} a touchdown"
        return f"{subject_name} {v('score', 'scores')} {qty} touchdowns"
    if clean_stat_key == "receptions":
        return f"{subject_name} {v('have', 'has')} {qty} receptions"
    if clean_stat_key in ("completions", "passing_completions"):
        return f"{subject_name} {v('complete', 'completes')} {qty} passes"
    if clean_stat_key in ("interceptions", "passing_interceptions"):
        if is_one_or_more:
            return f"{subject_name} {v('throw', 'throws')} an interception"
        return f"{subject_name} {v('throw', 'throws')} {qty} interceptions"
    if clean_stat_key == "three_pointers":
        if is_one_or_more:
            return f"{subject_name} {v('make', 'makes')} a three-pointer"
        return f"{subject_name} {v('make', 'makes')} {qty} three-pointers"
    if clean_stat_key == "goals":
        if is_one_or_more:
            return f"{subject_name} {v('score', 'scores')} a goal"
        return f"{subject_name} {v('score', 'scores')} {qty} goals"
    if clean_stat_key == "points":
        if is_one_or_more:
            return f"{subject_name} {v('score', 'scores')} a point"
        return f"{subject_name} {v('score', 'scores')} {qty} points"
    if clean_stat_key == "rebounds":
        return f"{subject_name} {v('grab', 'grabs')} {qty} rebounds"
    if clean_stat_key == "assists":
        if is_one_or_more:
            return f"{subject_name} {v('have', 'has')} an assist"
        return f"{subject_name} {v('have', 'has')} {qty} assists"
    if clean_stat_key in ("strikeouts", "hits", "saves", "blocks", "steals", "shots"):
        return f"{subject_name} {v('record', 'records')} {qty} {clean_stat_key}"
    if clean_stat_key == "shots_on_goal":
        return f"{subject_name} {v('record', 'records')} {qty} shots on goal"

    clean_stat = _MULTISPACE_RE.sub(
        " ",
        re.sub(r"[^a-z\s-]", "", re.sub(r"^team\s+", "", stat_display.lower())),
    ).strip()
    if not clean_stat or "fantasy" in clean_stat or len(clean_stat) > 28:
        return None
    if clean_stat.endswith(" yards"):
        prefix = clean_stat[: -len(" yards")].strip()
        if prefix:
            return f"{subject_name} {v('have', 'has')} {qty} {prefix} yards"
    return f"{subject_name} {v('reach', 'reaches')} {qty} {clean_stat}"


def _format_binary_player_event(player_name: str, raw_stat: str) -> Optional[str]:
    low = (raw_stat or "").strip().lower()
    if "touchdown" in low:
        return f"{player_name} scores a touchdown"
    if "triple" in low and "double" in low:
        return f"{player_name} records a triple-double"
    if "double" in low:
        return f"{player_name} records a double-double"
    if "home run" in low:
        return f"{player_name} hits a home run"
    if "hat trick" in low:
        return f"{player_name} scores a hat trick"
    if "clean sheet" in low:
        return f"{player_name} keeps a clean sheet"
    if "hole in one" in low:
        return f"{player_name} makes a hole in one"
    return None


def _extract_candidates(
    *,
    event_info: Mapping[str, Any],
    game_markets: Mapping[str, Any],
    related_futures: Mapping[str, Any],
    team_progression: Mapping[str, Any],
    now: datetime,
) -> tuple[list[dict[str, Any]], Counter[str], Counter[str]]:
    excluded: Counter[str] = Counter()
    eligible_counts: Counter[str] = Counter()
    candidates: list[dict[str, Any]] = []

    home_team = str(event_info.get("home_team") or game_markets.get("home_team") or "Home").strip()
    away_team = str(event_info.get("away_team") or game_markets.get("away_team") or "Away").strip()
    sport = str(event_info.get("sport") or "")
    status = str(event_info.get("status") or game_markets.get("status") or "").lower()
    is_live = status in {"live", "in_progress"}
    is_post_kickoff = status in {"live", "in_progress", "completed"}
    max_age = NUGGET_LIVE_MAX_OBSERVED_AGE_HOURS if is_live else NUGGET_MAX_OBSERVED_AGE_HOURS

    home_logo = (
        event_info.get("home_logo")
        or ((team_progression.get("home_team") or {}).get("logo_url") if isinstance(team_progression.get("home_team"), Mapping) else None)
    )
    away_logo = (
        event_info.get("away_logo")
        or ((team_progression.get("away_team") or {}).get("logo_url") if isinstance(team_progression.get("away_team"), Mapping) else None)
    )
    matchup_label = f"{away_team} at {home_team}"
    unit = _total_unit_word(sport)

    # 1. game_flow: one rung per ladder for totals & spreads
    total_rungs: list[dict[str, Any]] = []
    for row in game_markets.get("totals") or ():
        if not isinstance(row, Mapping):
            continue
        over_prob = row.get("over_probability")
        p = _is_fresh_and_priced(
            row,
            prob=over_prob if over_prob is not None else row.get("probability"),
            now=now,
            max_age_hours=max_age,
            excluded_counts=excluded,
        )
        if p is None:
            continue
        thresh = row.get("threshold")
        out_name = sanitize_nugget_text(str(row.get("outcome_name") or "Over")).strip()
        if over_prob is not None:
            # `events.py` already normalizes `over_probability` onto the Over axis
            # even when `outcome_name` labels the complementary Under leg.
            side_word = "Over"
        else:
            low_out = out_name.lower()
            if "under" in low_out:
                side_word = "Under"
            elif "over" in low_out:
                side_word = "Over"
            else:
                excluded["unreadable_claim"] += 1
                continue
        t_str = _format_num(thresh)
        if not t_str:
            ou_m = _OU_LINE_RE.search(str(row.get("market_name") or ""))
            t_str = ou_m.group(1) if ou_m else ""
        if not t_str:
            excluded["unreadable_claim"] += 1
            continue
        pm_src = _normalize_pregame_mark_source(row.get("pregame_mark_source"))
        chg, since, pre = _extract_movement(
            prob=p,
            pregame_mark=row.get("pregame_mark"),
            pregame_mark_source=pm_src,
            change_24h=row.get("probability_change_24h", row.get("change_24h")),
            allow_pregame_mark=is_post_kickoff,
        )
        moved = _is_moved_rung(chg, since)
        claim = _format_over_under_total_claim(
            t_str,
            unit,
            is_under=(side_word == "Under"),
            is_total=True,
        )
        if moved and chg is not None and since is not None and claim:
            claim = f"{claim}, {_format_movement_clause(chg, since)}"
        if not claim or match_claim_template(claim) is None:
            excluded["unreadable_claim"] += 1
            continue
        is_even = _is_even_set_line(p, chg, is_set_line=True)
        form = _select_nugget_form(change_points=chg, change_since=since, default_form="duel_bar")
        sc, why = _compute_score(
            prob=p,
            change_points=chg,
            change_since=since,
            is_live=is_live,
            base_bonus=10.0,
            is_set_line=True,
        )
        cand = _candidate_dict(
            nid=f"game_flow:total:{row.get('_market_id') or t_str}:{side_word.lower()}",
            kind="game_flow",
            subject={"name": matchup_label, "image_url": None, "image_kind": None},
            claim=claim,
            prob=p,
            change_points=chg,
            change_since=since,
            pregame_percent=pre,
            pregame_mark_source=pm_src,
            form=form,
            rank_reason=why,
            score=sc,
            observed_at=row.get("observed_at"),
            source_surface="game_markets",
            source_market_id=row.get("_market_id"),
            dedup_key="game_flow:total",
            is_even_line=is_even,
        )
        total_rungs.append({
            "prob": p,
            "score": sc,
            "moved": moved,
            "abs_chg": abs(chg) if chg is not None else 0,
            "prefer_order": 0 if side_word == "Over" else 1,
            "cand": cand,
        })
    picked_total = _select_ladder_rung(total_rungs, excluded=excluded)
    if picked_total is not None:
        eligible_counts["game_flow"] += 1
        candidates.append(picked_total)

    spread_rungs: list[dict[str, Any]] = []
    for row in game_markets.get("spreads") or ():
        if not isinstance(row, Mapping):
            continue
        p = _is_fresh_and_priced(
            row,
            prob=row.get("probability"),
            now=now,
            max_age_hours=max_age,
            excluded_counts=excluded,
        )
        if p is None:
            continue
        out_name = sanitize_nugget_text(str(row.get("outcome_name") or "")).strip()
        mname = _strip_matchup_prefix(str(row.get("market_name") or ""))
        kalshi_sp = _extract_kalshi_spread_clause(out_name)
        if kalshi_sp is not None:
            resolved_team = _resolve_known_team(kalshi_sp[0], home_team=home_team, away_team=away_team)
        elif out_name:
            resolved_team = _resolve_known_team(out_name, home_team=home_team, away_team=away_team)
        else:
            resolved_team = home_team
        if resolved_team is None:
            excluded["unreadable_claim"] += 1
            continue
        subj = _team_subject(
            resolved_team,
            home_team=home_team,
            away_team=away_team,
            home_logo=home_logo,
            away_logo=away_logo,
        )
        sp_val = _parse_spread_threshold(
            row,
            subj_name=subj["name"],
            home_team=home_team,
            away_team=away_team,
        )
        if sp_val is None or not subj["name"]:
            excluded["unreadable_claim"] += 1
            continue
        pm_src = _normalize_pregame_mark_source(row.get("pregame_mark_source"))
        chg, since, pre = _extract_movement(
            prob=p,
            pregame_mark=row.get("pregame_mark"),
            pregame_mark_source=pm_src,
            change_24h=row.get("probability_change_24h", row.get("change_24h")),
            allow_pregame_mark=is_post_kickoff,
        )
        moved = _is_moved_rung(chg, since)
        claim = _plain_spread_claim(subj["name"], sp_val)
        if moved and chg is not None and since is not None:
            claim = f"{claim}, {_format_movement_clause(chg, since)}"
        if match_claim_template(claim) is None:
            excluded["unreadable_claim"] += 1
            continue
        is_even = _is_even_set_line(p, chg, is_set_line=True)
        form = _select_nugget_form(change_points=chg, change_since=since, default_form="duel_bar")
        sc, why = _compute_score(
            prob=p,
            change_points=chg,
            change_since=since,
            is_live=is_live,
            has_picture=bool(subj["image_url"]),
            base_bonus=9.5,
            is_set_line=True,
        )
        cand = _candidate_dict(
            nid=f"game_flow:spread:{row.get('_market_id') or mname}:{out_name.lower()}",
            kind="game_flow",
            subject=subj,
            claim=claim,
            prob=p,
            change_points=chg,
            change_since=since,
            pregame_percent=pre,
            pregame_mark_source=pm_src,
            form=form,
            rank_reason=why,
            score=sc,
            observed_at=row.get("observed_at"),
            source_surface="game_markets",
            source_market_id=row.get("_market_id"),
            dedup_key="game_flow:spread",
            is_even_line=is_even,
        )
        spread_rungs.append({
            "prob": p,
            "score": sc,
            "moved": moved,
            "abs_chg": abs(chg) if chg is not None else 0,
            "prefer_order": 0 if sp_val < 0 else 1,
            "cand": cand,
        })
    picked_spread = _select_ladder_rung(spread_rungs, excluded=excluded)
    if picked_spread is not None:
        eligible_counts["game_flow"] += 1
        candidates.append(picked_spread)

    # 2. players & team-stat props: numeric ladders grouped by (subject, stat) pick 1 rung nearest 50% (or moved)
    def _is_team_stat_other_row(row_obj: Mapping[str, Any]) -> bool:
        if str(row_obj.get("typing_refusal") or "").strip().lower() == "team_subject":
            return True
        tail = _strip_matchup_prefix(str(row_obj.get("market_name") or ""))
        if not re.match(r"^team\s+", tail, re.IGNORECASE):
            return False
        return not re.fullmatch(
            r"team\s+(?:total(?:\s+points)?|points|score)",
            tail.strip(),
            re.IGNORECASE,
        )

    def _is_dst_other_row(row_obj: Mapping[str, Any]) -> bool:
        return bool(
            re.search(r"\bD/ST\b", str(row_obj.get("market_name") or ""), re.IGNORECASE)
            or re.search(r"\bD/ST\s*:\s*\S+", str(row_obj.get("outcome_name") or ""), re.IGNORECASE)
        )

    prop_ladders: dict[tuple[str, str], list[dict[str, Any]]] = {}
    best_binary_props: dict[tuple[str, str], dict[str, Any]] = {}
    team_stat_ladders: dict[tuple[str, str], list[dict[str, Any]]] = {}
    best_binary_team_props: dict[tuple[str, str], dict[str, Any]] = {}
    prop_source_rows = list(game_markets.get("player_props") or ()) + [
        r for r in (game_markets.get("other") or ())
        if isinstance(r, Mapping) and _is_team_stat_other_row(r) and not _is_dst_other_row(r)
    ]
    for row in prop_source_rows:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("side") or "").lower() == "under":
            continue
        raw_p = row.get("over_probability", row.get("probability"))
        p = _is_fresh_and_priced(
            row,
            prob=raw_p,
            now=now,
            max_age_hours=max_age,
            excluded_counts=excluded,
        )
        if p is None:
            continue

        player_field = row.get("player")
        stat_field = row.get("stat")
        line_field = row.get("line")
        raw_thresh = row.get("threshold")
        raw_line_label = (
            str(line_field.get("label") or "").strip()
            if isinstance(line_field, Mapping)
            else _format_num(raw_thresh)
        )
        if not raw_line_label:
            _colon_line = re.search(r":\s*(\d+(?:\.\d+)?\+?)\s*$", str(row.get("outcome_name") or ""))
            if _colon_line:
                raw_line_label = _colon_line.group(1).strip()
        line_num_val: Optional[str] = None
        if isinstance(line_field, Mapping) and not isinstance(line_field.get("value"), bool) and isinstance(line_field.get("value"), (int, float)):
            line_num_val = _format_num(line_field.get("value"))
        elif isinstance(raw_thresh, (int, float)) and not isinstance(raw_thresh, bool):
            line_num_val = _format_num(raw_thresh)
        elif raw_line_label:
            m_lbl_num = re.search(r"(\d+(?:\.\d+)?)", raw_line_label)
            if m_lbl_num:
                line_num_val = _format_num(float(m_lbl_num.group(1)))

        player_name = ""
        player_key = ""
        stat_label = ""
        stat_key = ""
        disp_line = raw_line_label

        if isinstance(player_field, Mapping):
            player_name = sanitize_nugget_text(str(player_field.get("name") or "")).strip()
            player_key = str(player_field.get("key") or player_name).lower()
            stat_label = (
                str(stat_field.get("label") or stat_field.get("key") or "")
                if isinstance(stat_field, Mapping)
                else str(stat_field or "")
            ).strip()
            stat_key = (
                str(stat_field.get("key") or stat_label).lower()
                if isinstance(stat_field, Mapping)
                else stat_label.lower()
            ).strip()
        else:
            raw_out = sanitize_nugget_text(str(row.get("outcome_name") or "")).split(":")[0].strip()
            mname_clean = _strip_matchup_prefix(str(row.get("market_name") or ""))
            if raw_out and raw_out.lower() not in {"over", "under", "yes", "no"}:
                player_name = raw_out
                stat_label = (
                    str(stat_field.get("label") or stat_field.get("key") or "")
                    if isinstance(stat_field, Mapping)
                    else str(stat_field or "")
                ).strip()
                stat_key = stat_label.lower()
                if not stat_label and mname_clean:
                    m_tail = re.match(r"^(?:(\d+(?:\.\d+)?\+?\s+))?(.+)$", mname_clean)
                    if m_tail:
                        if not line_num_val and m_tail.group(1):
                            disp_line = m_tail.group(1).strip()
                            line_num_val = _format_num(float(disp_line.rstrip("+")))
                        stat_label = m_tail.group(2).strip()
                        stat_key = stat_label.lower()
            elif mname_clean and _looks_like_clean_claim(mname_clean):
                m_untyped = re.match(
                    r"^([A-Z][A-Za-z'.-]+(?:\s+[A-Z][A-Za-z'.-]+){1,2})\s+(?:(\d+(?:\.\d+)?\+?)\s+)?(.+)$",
                    mname_clean,
                )
                if m_untyped:
                    player_name = m_untyped.group(1).strip()
                    tok_num = (m_untyped.group(2) or "").strip()
                    if tok_num:
                        disp_line = tok_num
                        line_num_val = _format_num(float(tok_num.rstrip("+")))
                    stat_label = m_untyped.group(3).strip()
                    stat_key = stat_label.lower()
            player_key = player_name.lower()

        if (
            not player_name
            or "(" in player_name
            or ")" in player_name
            or "?" in player_name
            or ":" in player_name
            or player_name.lower() in {"fantasy points", "passing yards", "rushing yards", "receiving yards"}
            or "fantasy" in stat_label.lower()
            or "fantasy" in stat_key.lower()
        ):
            excluded["unreadable_claim"] += 1
            continue

        mname_after_matchup = _strip_matchup_prefix(str(row.get("market_name") or ""))
        if _is_dst_label(
            player_name,
            row.get("outcome_name"),
            mname_after_matchup,
            stat_label,
            stat_key,
        ):
            excluded["unreadable_claim"] += 1
            continue

        has_typed_player = isinstance(player_field, Mapping) and bool(
            str(player_field.get("name") or "").strip()
        )
        has_team_subject_marker = (
            str(row.get("typing_refusal") or "").strip().lower() == "team_subject"
        )
        has_team_stat_prefix = bool(
            stat_key.startswith("team_")
            or stat_label.lower().startswith("team ")
            or re.match(r"^team\s+", mname_after_matchup, re.IGNORECASE)
        )
        is_team_stat = bool(
            not has_typed_player
            and (has_team_subject_marker or has_team_stat_prefix)
        )
        raw_canonical_stat = _canonical_player_stat_key(stat_key or stat_label)
        canonical_stat = (
            _canonical_player_stat_key(re.sub(r"^team_", "", raw_canonical_stat))
            if is_team_stat
            else raw_canonical_stat
        )
        if not canonical_stat:
            excluded["unreadable_claim"] += 1
            continue

        if is_team_stat:
            subj = _team_subject(
                player_name,
                home_team=home_team,
                away_team=away_team,
                home_logo=home_logo,
                away_logo=away_logo,
            )
            subject_name = subj["name"]
            subject_key = subject_name.lower()
            is_plural_subject = _subject_is_plural_team(subject_name)
        else:
            subject_name = player_name
            subject_key = player_key
            is_plural_subject = False
            headshot = row.get("player_headshot")
            if not headshot:
                side_tag = str(row.get("player_team") or "").lower()
                fallback_logo = home_logo if side_tag == "home" else (away_logo if side_tag == "away" else None)
                subj = {"name": player_name, "image_url": fallback_logo, "image_kind": "logo" if fallback_logo else None}
            else:
                subj = {"name": player_name, "image_url": headshot, "image_kind": "headshot"}

        is_at_least_count = bool(
            (isinstance(line_field, Mapping) and line_field.get("kind") == "count_at_least")
            or "+" in str(disp_line or "")
            or "+" in str(row.get("outcome_name") or "")
        )
        pm_src = _normalize_pregame_mark_source(row.get("pregame_mark_source"))
        chg, since, pre = _extract_movement(
            prob=p,
            pregame_mark=row.get("pregame_mark"),
            pregame_mark_source=pm_src,
            change_24h=row.get("probability_change_24h", row.get("change_24h")),
            allow_pregame_mark=is_post_kickoff,
        )
        moved = _is_moved_rung(chg, since)
        is_ladder_prop = line_num_val is not None
        clean_stat_display = (
            re.sub(r"^team\s+", "", stat_label, flags=re.IGNORECASE).strip()
            if is_team_stat
            else stat_label
        )
        if is_ladder_prop and line_num_val is not None:
            exp_claim = _format_player_prop_expectation(
                subject_name,
                canonical_stat,
                clean_stat_display or canonical_stat.replace("_", " "),
                line_num_val,
                is_plural=is_plural_subject,
                is_under=False,
                is_at_least_count=is_at_least_count,
            )
            if exp_claim and moved and chg is not None and since is not None:
                claim = f"{exp_claim}, {_format_movement_clause(chg, since)}"
            else:
                claim = exp_claim or ""
        else:
            bin_claim = _format_binary_player_event(subject_name, clean_stat_display or stat_key)
            if bin_claim and moved and chg is not None and since is not None:
                claim = f"{bin_claim}, {_format_movement_clause(chg, since)}"
            else:
                claim = bin_claim or ""

        if not claim or match_claim_template(claim) is None:
            excluded["unreadable_claim"] += 1
            continue

        is_even = _is_even_set_line(p, chg, is_set_line=True)
        src_cnt = int(row.get("source_count") or 1)
        has_headshot = bool(not is_team_stat and row.get("player_headshot"))
        target_kind = "teams" if is_team_stat else "players"
        form = _select_nugget_form(
            change_points=chg,
            change_since=since,
            default_form="faces_row" if has_headshot else "ladder",
        )
        sc, why = _compute_score(
            prob=p,
            change_points=chg,
            change_since=since,
            is_live=is_live,
            source_count=src_cnt,
            has_picture=has_headshot,
            base_bonus=7.8 if is_team_stat else 8.0,
            is_set_line=True,
        )
        cand = _candidate_dict(
            nid=f"{target_kind}:{row.get('_market_id') or subject_key}:{canonical_stat}:{disp_line or 'bin'}",
            kind=target_kind,
            subject=subj,
            claim=claim,
            prob=p,
            change_points=chg,
            change_since=since,
            pregame_percent=pre,
            pregame_mark_source=pm_src,
            form=form,
            rank_reason=why,
            score=sc,
            observed_at=row.get("observed_at"),
            source_surface="game_markets",
            source_market_id=row.get("_market_id"),
            dedup_key=f"{target_kind}:{subject_key}:{canonical_stat}",
            is_even_line=is_even,
        )
        pair = (subject_key, canonical_stat)
        if is_team_stat:
            if is_ladder_prop:
                team_stat_ladders.setdefault(pair, []).append({
                    "prob": p,
                    "score": sc,
                    "moved": moved,
                    "abs_chg": abs(chg) if chg is not None else 0,
                    "prefer_order": 0,
                    "cand": cand,
                })
            elif pair not in best_binary_team_props or cand["score"] > best_binary_team_props[pair]["score"]:
                best_binary_team_props[pair] = cand
        elif is_ladder_prop:
            prop_ladders.setdefault(pair, []).append({
                "prob": p,
                "score": sc,
                "moved": moved,
                "abs_chg": abs(chg) if chg is not None else 0,
                "prefer_order": 0,
                "cand": cand,
            })
        elif pair not in best_binary_props or cand["score"] > best_binary_props[pair]["score"]:
            best_binary_props[pair] = cand

    for ladder_rungs in prop_ladders.values():
        picked_prop = _select_ladder_rung(ladder_rungs, excluded=excluded)
        if picked_prop is not None:
            eligible_counts["players"] += 1
            candidates.append(picked_prop)
    for cand in best_binary_props.values():
        eligible_counts["players"] += 1
        candidates.append(cand)
    for ladder_rungs in team_stat_ladders.values():
        picked_team_stat = _select_ladder_rung(ladder_rungs, excluded=excluded)
        if picked_team_stat is not None:
            eligible_counts["teams"] += 1
            candidates.append(picked_team_stat)
    for cand in best_binary_team_props.values():
        eligible_counts["teams"] += 1
        candidates.append(cand)

    # 3. teams: one rung per team total ladder nearest 50% (or moved)
    team_total_ladders: dict[str, list[dict[str, Any]]] = {}
    for row in game_markets.get("team_totals") or ():
        if not isinstance(row, Mapping):
            continue
        tt_over_prob = row.get("over_probability")
        p = _is_fresh_and_priced(
            row,
            prob=tt_over_prob if tt_over_prob is not None else row.get("probability"),
            now=now,
            max_age_hours=max_age,
            excluded_counts=excluded,
        )
        if p is None:
            continue
        t_str = _format_num(row.get("threshold"))
        if not t_str:
            excluded["unreadable_claim"] += 1
            continue
        t_raw = str(row.get("team_name") or "").strip()
        resolved_t = _resolve_known_team(t_raw, home_team=home_team, away_team=away_team) if t_raw else None
        if resolved_t is None:
            resolved_t = away_team if row.get("team_side") == "away" else (home_team if row.get("team_side") == "home" else (t_raw or home_team))
        subj = _team_subject(
            resolved_t,
            home_team=home_team,
            away_team=away_team,
            home_logo=home_logo,
            away_logo=away_logo,
        )
        tt_side = (
            "over"
            if tt_over_prob is not None
            else ("under" if "under" in str(row.get("side") or row.get("outcome_name") or "").lower() else "over")
        )
        pm_src = _normalize_pregame_mark_source(row.get("pregame_mark_source"))
        chg, since, pre = _extract_movement(
            prob=p,
            pregame_mark=row.get("pregame_mark"),
            pregame_mark_source=pm_src,
            change_24h=row.get("probability_change_24h", row.get("change_24h")),
            allow_pregame_mark=is_post_kickoff,
        )
        moved = _is_moved_rung(chg, since)
        claim = _format_team_total_claim(
            subj["name"],
            t_str,
            unit,
            is_under=(tt_side == "under"),
        )
        if moved and chg is not None and since is not None and claim:
            claim = f"{claim}, {_format_movement_clause(chg, since)}"
        if not claim or match_claim_template(claim) is None:
            excluded["unreadable_claim"] += 1
            continue
        is_even = _is_even_set_line(p, chg, is_set_line=True)
        form = _select_nugget_form(change_points=chg, change_since=since, default_form="ladder")
        sc, why = _compute_score(
            prob=p,
            change_points=chg,
            change_since=since,
            is_live=is_live,
            has_picture=bool(subj["image_url"]),
            base_bonus=7.5,
            is_set_line=True,
        )
        tkey = str(row.get("team_side") or subj["name"]).lower()
        cand = _candidate_dict(
            nid=f"teams:{row.get('_market_id') or tkey}:{t_str}",
            kind="teams",
            subject=subj,
            claim=claim,
            prob=p,
            change_points=chg,
            change_since=since,
            pregame_percent=pre,
            pregame_mark_source=pm_src,
            form=form,
            rank_reason=why,
            score=sc,
            observed_at=row.get("observed_at"),
            source_surface="game_markets",
            source_market_id=row.get("_market_id"),
            dedup_key=f"teams:{tkey}",
            is_even_line=is_even,
        )
        team_total_ladders.setdefault(tkey, []).append({
            "prob": p,
            "score": sc,
            "moved": moved,
            "abs_chg": abs(chg) if chg is not None else 0,
            "prefer_order": 0 if tt_side == "over" else 1,
            "cand": cand,
        })
    for ladder_rungs in team_total_ladders.values():
        picked_tt = _select_ladder_rung(ladder_rungs, excluded=excluded)
        if picked_tt is not None:
            eligible_counts["teams"] += 1
            candidates.append(picked_tt)

    # 4. moments: period_markets ladders (total/spread) pick 1 rung nearest 50% (or moved)
    moment_ladders: dict[tuple[str, str], list[dict[str, Any]]] = {}
    best_moments: dict[str, dict[str, Any]] = {}
    for row in game_markets.get("period_markets") or ():
        if not isinstance(row, Mapping):
            continue
        p = _is_fresh_and_priced(
            row,
            prob=row.get("probability", row.get("over_probability")),
            now=now,
            max_age_hours=max_age,
            excluded_counts=excluded,
        )
        if p is None:
            continue
        pm_src = _normalize_pregame_mark_source(row.get("pregame_mark_source"))
        chg, since, pre = _extract_movement(
            prob=p,
            pregame_mark=row.get("pregame_mark"),
            pregame_mark_source=pm_src,
            change_24h=row.get("probability_change_24h", row.get("change_24h")),
            allow_pregame_mark=is_post_kickoff,
        )
        parts = _plain_moment_parts(
            row,
            home_team=home_team,
            away_team=away_team,
            unit=unit,
            change_points=chg,
            change_since=since,
        )
        if parts is None:
            excluded["unreadable_claim"] += 1
            continue
        claim, ladder_key, prefer_order, canonical_team = parts
        if match_claim_template(claim) is None:
            excluded["unreadable_claim"] += 1
            continue
        period = str(row.get("period") or "").strip()
        mname = str(row.get("market_name") or "").strip()
        oname = str(row.get("outcome_name") or "").strip()
        if canonical_team is not None:
            subj = _team_subject(
                canonical_team,
                home_team=home_team,
                away_team=away_team,
                home_logo=home_logo,
                away_logo=away_logo,
            )
        else:
            subj = {
                "name": period or matchup_label,
                "image_url": None,
                "image_kind": None,
            }
        moved = _is_moved_rung(chg, since)
        is_ladder_moment = ladder_key is not None
        is_even = _is_even_set_line(p, chg, is_set_line=is_ladder_moment)
        form = _select_nugget_form(change_points=chg, change_since=since, default_form="duel_bar")
        sc, why = _compute_score(
            prob=p,
            change_points=chg,
            change_since=since,
            is_live=is_live,
            base_bonus=6.5,
            is_set_line=is_ladder_moment,
        )
        mkey = f"{row.get('_market_id') or mname}:{period}"
        dedup = f"moments:{ladder_key[0]}:{ladder_key[1]}" if ladder_key else f"moments:{period or mname}"
        cand = _candidate_dict(
            nid=f"moments:{mkey}:{oname.lower()}",
            kind="moments",
            subject=subj,
            claim=claim,
            prob=p,
            change_points=chg,
            change_since=since,
            pregame_percent=pre,
            pregame_mark_source=pm_src,
            form=form,
            rank_reason=why,
            score=sc,
            observed_at=row.get("observed_at"),
            source_surface="game_markets",
            source_market_id=row.get("_market_id"),
            dedup_key=dedup,
            is_even_line=is_even,
        )
        if ladder_key is not None:
            moment_ladders.setdefault(ladder_key, []).append({
                "prob": p,
                "score": sc,
                "moved": moved,
                "abs_chg": abs(chg) if chg is not None else 0,
                "prefer_order": prefer_order,
                "cand": cand,
            })
        else:
            eligible_counts["moments"] += 1
            if cand["_dedup_key"] not in best_moments or cand["score"] > best_moments[cand["_dedup_key"]]["score"]:
                best_moments[cand["_dedup_key"]] = cand
    for ladder_rungs in moment_ladders.values():
        picked_mom = _select_ladder_rung(ladder_rungs, excluded=excluded)
        if picked_mom is not None:
            eligible_counts["moments"] += 1
            candidates.append(picked_mom)
    candidates.extend(best_moments.values())

    # 5. stakes: team_progression + related_futures (strictly excluding game's own props)
    game_market_ids = _collect_game_market_ids(game_markets)
    best_stakes: dict[str, dict[str, Any]] = {}

    for side_key, fallback_team, fallback_logo in (
        ("home_team", home_team, home_logo),
        ("away_team", away_team, away_logo),
    ):
        t_obj = team_progression.get(side_key)
        if not isinstance(t_obj, Mapping):
            continue
        t_name = str(t_obj.get("name") or fallback_team)
        t_logo = t_obj.get("logo_url") or fallback_logo
        subj = {"name": t_name, "image_url": t_logo, "image_kind": "logo" if t_logo else None}
        for stage in t_obj.get("stages") or ():
            if not isinstance(stage, Mapping):
                continue
            if stage.get("state") in {"won", "eliminated"}:
                excluded["unpriced_or_extreme"] += 1
                continue
            p = _valid_prob(stage.get("probability"))
            if p is None:
                excluded["unpriced_or_extreme"] += 1
                continue
            s_key = str(stage.get("key") or stage.get("label") or "stage")
            s_label = str(stage.get("label") or s_key)
            is_individual_prog = any(
                tok in (sport or "").lower()
                for tok in ("golf", "tennis", "mma", "ufc", "boxing")
            )
            claim = _plain_stakes_claim(t_name, s_label, "", is_player=is_individual_prog, sport=sport)
            if not claim or match_claim_template(claim) is None:
                excluded["unreadable_claim"] += 1
                continue
            eligible_counts["stakes"] += 1
            chg, since, pre = _extract_movement(
                prob=p,
                change_24h=stage.get("trend_24h"),
                allow_pregame_mark=False,
            )
            src_cnt = len(stage.get("sources") or ())
            form = _select_nugget_form(change_points=chg, change_since=since, default_form="history_line")
            sc, why = _compute_score(
                prob=p,
                change_points=chg,
                change_since=since,
                is_live=is_live,
                source_count=src_cnt,
                has_picture=bool(t_logo),
                stakes_tier=1,
                base_bonus=7.5,
            )
            cand = _candidate_dict(
                nid=f"stakes:prog:{side_key}:{s_key}",
                kind="stakes",
                subject=subj,
                claim=claim,
                prob=p,
                change_points=chg,
                change_since=since,
                pregame_percent=pre,
                pregame_mark_source=None,
                form=form,
                rank_reason=why,
                score=sc,
                observed_at=None,
                source_surface="team_progression",
                dedup_key=f"stakes:{t_name.lower()}:{s_label.lower()}",
                is_even_line=False,
            )
            if cand["_dedup_key"] not in best_stakes or cand["score"] > best_stakes[cand["_dedup_key"]]["score"]:
                best_stakes[cand["_dedup_key"]] = cand

    for fut_key, side_team, side_logo in (
        ("home_team_futures", home_team, home_logo),
        ("away_team_futures", away_team, away_logo),
        ("series_markets", matchup_label, None),
    ):
        for row in related_futures.get(fut_key) or ():
            if not isinstance(row, Mapping):
                continue
            if _is_game_own_futures_row(
                row,
                game_market_ids=game_market_ids,
                home_team=home_team,
                away_team=away_team,
            ):
                excluded["game_own_props_in_related"] += 1
                continue
            out_name = str(row.get("outcome_name") or "").strip()
            if out_name.lower() == "no":
                excluded["unreadable_claim"] += 1
                continue
            p = _is_fresh_and_priced(
                row,
                prob=row.get("probability"),
                now=now,
                max_age_hours=NUGGET_MAX_OBSERVED_AGE_HOURS,
                excluded_counts=excluded,
                timestamp_key="last_updated",
            )
            if p is None:
                continue

            mp = row.get("matched_player")
            has_matched_player = isinstance(mp, Mapping) and bool(
                mp.get("name") or mp.get("headshot_url") or mp.get("image_url")
            )
            if has_matched_player and isinstance(mp, Mapping):
                s_name = str(mp.get("name") or out_name or side_team)
                s_img = mp.get("headshot_url") or mp.get("image_url") or side_logo
                s_kind = "headshot" if (mp.get("headshot_url") or mp.get("image_url")) else ("logo" if s_img else None)
                subj = {"name": s_name, "image_url": s_img, "image_kind": s_kind}
                out_for_claim = out_name
                is_player_stake = True
            else:
                resolved_team = (
                    _resolve_known_team(out_name, home_team=home_team, away_team=away_team)
                    if (out_name and out_name.lower() not in {"yes", "no"})
                    else None
                )
                if (
                    resolved_team is None
                    and fut_key in {"home_team_futures", "away_team_futures"}
                    and (not out_name or out_name.lower() == "yes")
                ):
                    resolved_team = side_team
                if resolved_team is not None:
                    subj = _team_subject(
                        resolved_team,
                        home_team=home_team,
                        away_team=away_team,
                        home_logo=home_logo,
                        away_logo=away_logo,
                    )
                    s_name = resolved_team
                    s_img = subj["image_url"]
                    out_for_claim = (
                        resolved_team
                        if out_name and out_name.lower() not in {"yes", "no"}
                        else ""
                    )
                    is_player_stake = False
                else:
                    s_name = out_name if (out_name and out_name.lower() not in {"yes", "no"}) else side_team
                    s_img = side_logo
                    s_kind = "logo" if side_logo else None
                    subj = {"name": s_name, "image_url": s_img, "image_kind": s_kind}
                    out_for_claim = out_name
                    is_player_stake = bool(out_name) and out_name.lower() not in {"yes", "no"}

            label = str(row.get("clean_label") or row.get("market_name") or "").strip()
            claim = _plain_stakes_claim(s_name, label, out_for_claim, is_player=is_player_stake, sport=sport)
            if not claim or match_claim_template(claim) is None:
                excluded["unreadable_claim"] += 1
                continue
            eligible_counts["stakes"] += 1

            chg, since, pre = _extract_movement(
                prob=p,
                change_24h=row.get("probability_change_24h", row.get("change_24h")),
                allow_pregame_mark=False,
            )
            tier = row.get("market_tier")
            tier_int = int(tier) if isinstance(tier, int) and not isinstance(tier, bool) else None
            books = int(row.get("bookmaker_count") or 1)
            form = _select_nugget_form(change_points=chg, change_since=since, default_form="history_line")
            sc, why = _compute_score(
                prob=p,
                change_points=chg,
                change_since=since,
                is_live=is_live,
                source_count=books,
                has_picture=bool(s_img),
                stakes_tier=tier_int,
                base_bonus=6.0 + float(row.get("relevance_score") or 0.0) * 0.05,
                is_set_line=False,
            )
            mid = row.get("market_id")
            oid = row.get("outcome_id")
            dkey = f"stakes:{mid or label.lower()}:{s_name.lower()}"
            cand = _candidate_dict(
                nid=f"stakes:rf:{mid}:{oid}",
                kind="stakes",
                subject=subj,
                claim=claim,
                prob=p,
                change_points=chg,
                change_since=since,
                pregame_percent=pre,
                pregame_mark_source=None,
                form=form,
                rank_reason=why,
                score=sc,
                observed_at=row.get("last_updated"),
                source_surface="related_futures",
                source_market_id=mid if isinstance(mid, int) else None,
                source_outcome_id=oid if isinstance(oid, int) else None,
                dedup_key=dkey,
                is_even_line=False,
            )
            if dkey not in best_stakes or cand["score"] > best_stakes[dkey]["score"]:
                best_stakes[dkey] = cand
    candidates.extend(best_stakes.values())

    # 6. oddities: non-moneyline rows from game_markets["other"]
    best_oddities: dict[str, dict[str, Any]] = {}
    for row in game_markets.get("other") or ():
        if not isinstance(row, Mapping):
            continue
        if _is_team_stat_other_row(row) or _is_dst_other_row(row):
            continue
        mname = str(row.get("market_name") or "").strip()
        oname = str(row.get("outcome_name") or "").strip()
        if _WINNER_NOISE_RE.search(mname):
            continue
        if oname.lower() in {"no", "under"} and mname:
            # Prefer affirmative proposition over plain negation
            continue
        if oname.lower() in {home_team.lower(), away_team.lower(), "draw", "tie"} and not mname:
            continue
        p = _is_fresh_and_priced(
            row,
            prob=row.get("probability", row.get("over_probability")),
            now=now,
            max_age_hours=max_age,
            excluded_counts=excluded,
        )
        if p is None:
            continue
        claim = _plain_oddity_claim(
            row, home_team=home_team, away_team=away_team, unit=unit, sport=sport
        )
        if claim is None or match_claim_template(claim) is None:
            excluded["unreadable_claim"] += 1
            continue
        eligible_counts["oddities"] += 1
        if claim.endswith((" scores the first touchdown", " scores the last touchdown", " scores a touchdown")):
            scorer_name = claim.rsplit(" scores ", 1)[0].strip()
            headshot = row.get("player_headshot")
            subj = {
                "name": scorer_name,
                "image_url": headshot if headshot else None,
                "image_kind": "headshot" if headshot else None,
            }
        else:
            subj = {"name": matchup_label, "image_url": None, "image_kind": None}
        pm_src = _normalize_pregame_mark_source(row.get("pregame_mark_source"))
        chg, since, pre = _extract_movement(
            prob=p,
            pregame_mark=row.get("pregame_mark"),
            pregame_mark_source=pm_src,
            change_24h=row.get("probability_change_24h", row.get("change_24h")),
            allow_pregame_mark=is_post_kickoff,
        )
        is_even = _is_even_set_line(p, chg, is_set_line=True)
        form = _select_nugget_form(change_points=chg, change_since=since, default_form="duel_bar")
        sc, why = _compute_score(
            prob=p,
            change_points=chg,
            change_since=since,
            is_live=is_live,
            base_bonus=5.5,
            is_set_line=True,
        )
        mid = row.get("_market_id")
        if claim.endswith(" scores the first touchdown"):
            dkey = "oddities:first_td"
        elif claim.endswith(" scores the last touchdown"):
            dkey = "oddities:last_td"
        elif claim.endswith(" scores a touchdown"):
            dkey = "oddities:anytime_td"
        else:
            dkey = f"oddities:{claim.lower()}"
        cand = _candidate_dict(
            nid=f"oddities:{mid or len(best_oddities)}:{oname.lower()}",
            kind="oddities",
            subject=subj,
            claim=claim,
            prob=p,
            change_points=chg,
            change_since=since,
            pregame_percent=pre,
            pregame_mark_source=pm_src,
            form=form,
            rank_reason=why,
            score=sc,
            observed_at=row.get("observed_at"),
            source_surface="game_markets",
            source_market_id=mid if isinstance(mid, int) else None,
            dedup_key=dkey,
            is_even_line=is_even,
        )
        cur = best_oddities.get(dkey)
        if cur is None or (cand["score"], cand["probability"]) > (cur["score"], cur["probability"]):
            best_oddities[dkey] = cand
    candidates.extend(best_oddities.values())

    return candidates, eligible_counts, excluded


_PERIOD_WINNER_MARKET_TYPES: frozenset[str] = frozenset(
    {
        "quarter_winner",
        "half_winner",
        "period_winner",
        "inning_winner",
        "period_moneyline",
        "1h_moneyline",
        "1q_moneyline",
    }
)


def _is_period_winner_row(row: Mapping[str, Any]) -> bool:
    mtype = str(row.get("market_type") or "").strip().lower()
    if mtype in _PERIOD_WINNER_MARKET_TYPES:
        return True
    if row.get("threshold") is not None or row.get("over_probability") is not None:
        return False
    mname = str(row.get("market_name") or "")
    return bool(
        re.search(r"\b(?:winner|moneyline)\b", mname, re.I)
        and not re.search(r"\b(?:spread|total|o/u|over|under)\b", mname, re.I)
    )


def _browser_line_group_key(row: Mapping[str, Any], idx: int) -> Any:
    mname = str(row.get("market_name") or "").strip()
    thresh = row.get("threshold")
    if not mname and thresh is None:
        return ("idx", idx)
    return ("line", str(row.get("source") or ""), mname.lower(), str(thresh))


def _count_opened_sections(
    *,
    game_markets: Mapping[str, Any],
    related_futures: Mapping[str, Any],
    team_progression: Mapping[str, Any],
    home_team: str,
    away_team: str,
) -> dict[str, int]:
    """Count what opens in each target section on the event page."""
    totals_rows = [r for r in (game_markets.get("totals") or ()) if isinstance(r, Mapping)]
    spread_rows = [r for r in (game_markets.get("spreads") or ()) if isinstance(r, Mapping)]
    player_rows = [r for r in (game_markets.get("player_props") or ()) if isinstance(r, Mapping)]

    team_keys: set[Any] = set()
    for idx, row in enumerate(game_markets.get("team_totals") or ()):
        if isinstance(row, Mapping):
            team_keys.add(_browser_line_group_key(row, idx))

    period_keys: set[Any] = set()
    for idx, row in enumerate(game_markets.get("period_markets") or ()):
        if not isinstance(row, Mapping):
            continue
        if _is_period_winner_row(row):
            mname = str(row.get("market_name") or "").strip()
            phrases = _plain_period_phrases(str(row.get("period") or ""), mname)
            if phrases is not None:
                period_keys.add(("pw", phrases[1]))
            else:
                period_keys.add(("pw", _strip_matchup_prefix(mname).lower() or f"idx:{idx}"))
        else:
            period_keys.add(_browser_line_group_key(row, idx))

    stakes_keys: set[Any] = set()
    for side_key in ("home_team", "away_team"):
        t_obj = team_progression.get(side_key)
        if not isinstance(t_obj, Mapping):
            continue
        for s_idx, stage in enumerate(t_obj.get("stages") or ()):
            if not isinstance(stage, Mapping):
                continue
            if stage.get("state") in {"won", "eliminated"}:
                continue
            if _valid_prob(stage.get("probability")) is not None:
                stakes_keys.add(("prog", side_key, str(stage.get("key") or stage.get("label") or s_idx)))

    game_market_ids = _collect_game_market_ids(game_markets)
    for fut_key in ("home_team_futures", "away_team_futures", "series_markets"):
        for r_idx, row in enumerate(related_futures.get(fut_key) or ()):
            if not isinstance(row, Mapping):
                continue
            if _is_game_own_futures_row(
                row,
                game_market_ids=game_market_ids,
                home_team=home_team,
                away_team=away_team,
            ):
                continue
            if str(row.get("outcome_name") or "").strip().lower() == "no":
                continue
            mid = row.get("market_id")
            oid = row.get("outcome_id")
            if mid is not None:
                stakes_keys.add(("rf", mid, oid))
            else:
                stakes_keys.add(("rf_idx", fut_key, r_idx))

    home_low = home_team.strip().lower()
    away_low = away_team.strip().lower()
    other_keys: set[Any] = set()
    for o_idx, row in enumerate(game_markets.get("other") or ()):
        if not isinstance(row, Mapping):
            continue
        mname = str(row.get("market_name") or "").strip()
        oname = str(row.get("outcome_name") or "").strip()
        if _WINNER_NOISE_RE.search(mname):
            continue
        if not mname and oname.lower() in {home_low, away_low, "draw", "tie"}:
            continue
        mid = row.get("_market_id") or row.get("market_id")
        if mid is not None:
            other_keys.add(("mid", mid))
        elif mname:
            other_keys.add(("mname", mname.lower()))
        else:
            other_keys.add(("idx", o_idx))

    return {
        "game_flow": len(totals_rows) + len(spread_rows),
        "players": len(player_rows),
        "teams": len(team_keys),
        "moments": len(period_keys),
        "stakes": len(stakes_keys),
        "oddities": len(other_keys),
    }


def rank_game_nuggets(
    *,
    event_info: Mapping[str, Any],
    game_markets: Mapping[str, Any],
    related_futures: Mapping[str, Any],
    team_progression: Mapping[str, Any],
    limit: int = NUGGET_DEFAULT_LIMIT,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Rank up to ``limit`` (default 12) nuggets across the 6 kinds for one event."""
    clock_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    clamped_limit = max(1, min(int(limit), NUGGET_DEFAULT_LIMIT))

    status_norm = str(event_info.get("status") or "").strip().lower()
    if status_norm in FINISHED_EVENT_STATUSES:
        return {
            "event_id": event_info.get("event_id"),
            "home_team": event_info.get("home_team"),
            "away_team": event_info.get("away_team"),
            "sport": event_info.get("sport"),
            "sport_name": event_info.get("sport_name") or reader_league_name(event_info.get("sport")),
            "status": event_info.get("status"),
            "commence_time": event_info.get("commence_time"),
            "nuggets": [],
            "first_eight_kinds": 0,
            "everything_map": [
                {
                    "kind": k,
                    "label": NUGGET_KIND_LABELS[k],
                    "count": 0,
                    "target_section": NUGGET_KIND_TARGETS[k],
                }
                for k in NUGGET_KINDS
            ],
            "excluded_counts": {"finished_game": 1},
            "generated_at": clock_now.isoformat(),
        }

    candidates, _eligible_counts, excluded_counts = _extract_candidates(
        event_info=event_info,
        game_markets=game_markets,
        related_futures=related_futures,
        team_progression=team_progression,
        now=clock_now,
    )

    # Deduplicate by internal key keeping highest score, then sort globally
    by_dedup: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        dkey = cand["_dedup_key"]
        if dkey not in by_dedup or cand["score"] > by_dedup[dkey]["score"]:
            by_dedup[dkey] = cand
    pool = sorted(
        by_dedup.values(),
        key=lambda c: (-float(c["score"]), c["kind"], c["id"]),
    )

    selected: list[dict[str, Any]] = []
    selected_ids: set[str] = set()
    seen_claims: set[str] = set()
    kind_counts: Counter[str] = Counter()
    seen_subject_kinds: set[tuple[str, str]] = set()

    def _take(item: dict[str, Any]) -> None:
        selected_ids.add(item["id"])
        seen_claims.add(str(item["claim"]).strip().lower())
        kind_counts[item["kind"]] += 1
        seen_subject_kinds.add((item["kind"], str(item["subject"]["name"]).lower()))
        clean = {k: v for k, v in item.items() if k not in {"_dedup_key", "_is_even_line"}}
        clean["position"] = len(selected) + 1
        selected.append(clean)

    # Pass 1 (variety guarantee): pick the top-scoring nugget from each available kind
    # in score order so >= 4 kinds always enter the first eight.
    first_eight_cap = min(clamped_limit, NUGGET_FIRST_EIGHT)
    seen_pass1_kinds: set[str] = set()
    for item in pool:
        if len(selected) >= first_eight_cap:
            break
        k = item["kind"]
        ckey = str(item["claim"]).strip().lower()
        if k in seen_pass1_kinds or ckey in seen_claims:
            continue
        seen_pass1_kinds.add(k)
        _take(item)

    # Pass 2 (first 8): fill remaining slots up to 8 respecting <= 2 per kind
    # and preferring distinct (kind, subject).
    for avoid_same_subject in (True, False):
        if len(selected) >= first_eight_cap:
            break
        for item in pool:
            if len(selected) >= first_eight_cap:
                break
            if item["id"] in selected_ids or str(item["claim"]).strip().lower() in seen_claims:
                continue
            if kind_counts[item["kind"]] >= NUGGET_MAX_PER_KIND_FIRST_EIGHT:
                continue
            sk_pair = (item["kind"], str(item["subject"]["name"]).lower())
            if avoid_same_subject and sk_pair in seen_subject_kinds:
                continue
            _take(item)

    # Pass 3 (seats 9..limit): extend by score up to limit (<= 3 per kind).
    for item in pool:
        if len(selected) >= clamped_limit:
            break
        if item["id"] in selected_ids or str(item["claim"]).strip().lower() in seen_claims:
            continue
        if kind_counts[item["kind"]] >= NUGGET_MAX_PER_KIND_EXTENDED:
            continue
        _take(item)

    opened_counts = _count_opened_sections(
        game_markets=game_markets,
        related_futures=related_futures,
        team_progression=team_progression,
        home_team=str(event_info.get("home_team") or "").strip(),
        away_team=str(event_info.get("away_team") or "").strip(),
    )
    everything_map = [
        {
            "kind": k,
            "label": NUGGET_KIND_LABELS[k],
            "count": int(opened_counts.get(k, 0)),
            "target_section": NUGGET_KIND_TARGETS[k],
        }
        for k in NUGGET_KINDS
    ]

    return {
        "event_id": event_info.get("event_id"),
        "home_team": event_info.get("home_team"),
        "away_team": event_info.get("away_team"),
        "sport": event_info.get("sport"),
        "sport_name": event_info.get("sport_name") or reader_league_name(event_info.get("sport")),
        "status": event_info.get("status"),
        "commence_time": event_info.get("commence_time"),
        "nuggets": selected,
        "first_eight_kinds": len({n["kind"] for n in selected[:NUGGET_FIRST_EIGHT]}),
        "everything_map": everything_map,
        "excluded_counts": dict(excluded_counts),
        "generated_at": clock_now.isoformat(),
    }
