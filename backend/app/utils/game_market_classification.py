"""Pure game-market name and Kalshi ticker classification helpers.

Extracted from ``app.routes.events`` so Celery workers (such as
``venue_poll_30s``) can classify markets without importing FastAPI route modules.
"""

from __future__ import annotations

import re
from typing import Optional

from app.utils.game_market_class import (
    is_game_winner_market,
    is_named_team_ou_market,
    kalshi_series_period,
    names_a_scoped_segment,
)
from app.utils.prop_window import names_a_contest_segment

_PLAYER_PROP_RE = re.compile(
    r"(?:points|assists|rebounds|steals|blocks|three.?pointers?|3.?pointers?|"
    r"turnovers|strikeouts|hits|runs|home.?runs|goals|saves|sacks|"
    r"passing.?yards|rushing.?yards|receiving.?yards|touchdowns|"
    r"PRA|PA|PR|RA|double.?doubles?|triple.?doubles?|first.?basket)\b",
    re.IGNORECASE,
)

_PLAYER_PROP_OU_RE = re.compile(
    r"^\s*(?P<who>[^:]{2,60}?)\s*:\s*(?P<stat>[^:]*?)\bO/U\b\s*\d+(?:\.\d+)?\s*$",
    re.IGNORECASE,
)
_MATCHUP_SUBJECT_RE = re.compile(r"\b(?:vs\.?|at)\b", re.IGNORECASE)
_PLAYER_PROP_OU_STAT_RE = re.compile(
    r"\b(?:bases|rbis?|walks|doubles|triples|singles|outs|"
    r"receptions|completions|attempts|longest\s+(?:reception|rush))\b",
    re.IGNORECASE,
)


def _is_player_prop_ou_market(name: str) -> bool:
    """True for Polymarket's "<Player>: <Stat> O/U <line>" player-prop shape."""
    m = _PLAYER_PROP_OU_RE.match(name or "")
    if not m:
        return False
    if _MATCHUP_SUBJECT_RE.search(m.group("who")):
        return False
    stat = m.group("stat")
    return bool(_PLAYER_PROP_RE.search(stat) or _PLAYER_PROP_OU_STAT_RE.search(stat))


def _is_team_stat_market(name: str) -> bool:
    """Check if this is a team-level stat market (not a player prop)."""
    colon_idx = name.find(":")
    if colon_idx < 0:
        return False
    after_colon = name[colon_idx + 1:].strip()
    return bool(re.fullmatch(
        r"(?:points|assists|rebounds|steals|blocks|three.?pointers?|3.?pointers?|"
        r"turnovers|strikeouts|hits|runs|home.?runs|goals|saves|sacks|"
        r"passing.?yards|rushing.?yards|receiving.?yards|touchdowns|kills|"
        r"double.?doubles?|triple.?doubles?)",
        after_colon,
        re.IGNORECASE,
    ))


_SCORING_RACE_RE = re.compile(r"\brace to\s+\d+(?:\.\d+)?\s+points?\b", re.IGNORECASE)
_EXTRA_INNINGS_RE = re.compile(r"\bextra\s+innings?\b", re.IGNORECASE)


def _is_scoring_race_market(name: str) -> bool:
    """True for "…: Race to 14 Points" — a team market, never a player prop."""
    return bool(_SCORING_RACE_RE.search(name or ""))


def _is_extra_innings_market(name: str) -> bool:
    """True for "…: Extra Innings" — never a player prop."""
    return bool(_EXTRA_INNINGS_RE.search(name or ""))


_SINGLE_INNING_RE = re.compile(r"\binning\b")
_BTTS_RE = re.compile(r"\bbtts\b|\bboth teams to score\b")
_NON_SCORING_TOTAL_RE = re.compile(r"\b(?:bases|corners?)\b")


def _is_kalshi_game_winner_series(external_id: Optional[str]) -> bool:
    """True for a Kalshi ticker whose SERIES token ends in GAME (`KXMLBGAME-…`)."""
    if not external_id:
        return False
    series = external_id.split("-", 1)[0].upper()
    return series.startswith("KX") and series.endswith("GAME")


def _names_a_match_segment(name: str) -> bool:
    """True if a title scopes itself to a PART of the match (#1529)."""
    return names_a_contest_segment(name) or names_a_scoped_segment(name)


def _classify_game_market(name: str, external_id: Optional[str] = None) -> str:
    """Classify a game-level market name into a type.

    Distinguishes team-level stat markets ("Cleveland at LA: Rebounds")
    from player props ("Trae Young Points") by checking whether the
    stat word is the ENTIRE content after the colon (team stat) vs.
    having a player name before it (player prop).

    Falls back to the Kalshi ticker prefix (``external_id``) when the
    market *name* doesn't contain explicit period markers such as "1st
    Half" or "2H".
    """
    lower = name.lower()

    _HALF_PATTERNS = ("1st half", "1h", "2nd half", "2h", "first half", "second half",
                      "first 5 innings", "1st 5 innings", "f5 innings", "f5")
    _QUARTER_PATTERNS = ("1st quarter", "2nd quarter", "3rd quarter", "4th quarter",
                         "1q", "2q", "3q", "4q")

    if any(x in lower for x in ("head-to-head", "h2h", "head to head")):
        return "h2h"
    if "matchup" in lower and any(x in lower for x in ("golf", "vs.", "vs ")):
        return "h2h"
    if any(x in lower for x in ("3-ball", "3ball", "three-ball", "three ball", "3 ball")):
        return "3ball"

    if _is_scoring_race_market(name):
        return "scoring_race"

    if _BTTS_RE.search(lower):
        return "btts"

    if "total" in lower or "o/u" in lower:
        if _is_player_prop_ou_market(name):
            return "player_prop"
        if "team" in lower:
            return "team_total"
        if _NON_SCORING_TOTAL_RE.search(lower):
            return "stat_total"
        if _SINGLE_INNING_RE.search(lower):
            return "inning_total"
        if any(x in lower for x in _HALF_PATTERNS):
            return "half_total"
        if any(x in lower for x in _QUARTER_PATTERNS):
            return "quarter_total"
        if is_named_team_ou_market(name):
            return "team_total"
        ticker_type = _classify_from_ticker(external_id) if external_id else None
        if ticker_type and ticker_type.endswith("_total"):
            return ticker_type
        return "game_total"
    if "over" in lower or "under" in lower:
        if _PLAYER_PROP_RE.search(name) and not _is_team_stat_market(name):
            return "player_prop"
        return "game_total"
    if "spread" in lower or "margin" in lower or "handicap" in lower:
        if _SINGLE_INNING_RE.search(lower):
            return "inning_spread"
        if any(x in lower for x in _HALF_PATTERNS):
            return "half_spread"
        if any(x in lower for x in _QUARTER_PATTERNS):
            return "quarter_spread"
        ticker_type = _classify_from_ticker(external_id) if external_id else None
        if ticker_type and ticker_type.endswith("_spread"):
            return ticker_type
        return "spread"
    if _is_team_stat_market(name):
        return "team_total"
    if (
        _PLAYER_PROP_RE.search(name)
        and not _is_kalshi_game_winner_series(external_id)
        and not _is_extra_innings_market(name)
    ):
        return "player_prop"
    if "moneyline" in lower or "winner" in lower or "win" in lower:
        if _SINGLE_INNING_RE.search(lower):
            return "inning_winner"
        if any(x in lower for x in _HALF_PATTERNS):
            return "half_winner"
        if any(x in lower for x in _QUARTER_PATTERNS):
            return "quarter_winner"
        ticker_type = _classify_from_ticker(external_id) if external_id else None
        if ticker_type and ticker_type.endswith("_winner"):
            return ticker_type
        if _names_a_match_segment(name):
            return "segment_winner"
        return "moneyline"

    if external_id:
        ticker_type = _classify_from_ticker(external_id)
        if ticker_type != "other":
            return ticker_type

    if _names_a_match_segment(name):
        return "segment_winner"
    if kalshi_series_period(external_id) is None and is_game_winner_market(
        name, external_id
    ):
        return "moneyline"
    return "other"


_KALSHI_PERIOD_LEAGUE_PREFIXES = (
    "nba", "nfl", "nhl", "mlb", "wnba", "mls", "ncaab", "ncaamb", "ncaaf"
)

_TICKER_PERIOD_MAP: dict[str, str] = {}
for _league in _KALSHI_PERIOD_LEAGUE_PREFIXES:
    for _h in ("1h", "2h"):
        _TICKER_PERIOD_MAP[f"kx{_league}{_h}total"] = "half_total"
        _TICKER_PERIOD_MAP[f"kx{_league}{_h}spread"] = "half_spread"
        _TICKER_PERIOD_MAP[f"kx{_league}{_h}winner"] = "half_winner"
    for _q in ("1q", "2q", "3q", "4q"):
        _TICKER_PERIOD_MAP[f"kx{_league}{_q}total"] = "quarter_total"
        _TICKER_PERIOD_MAP[f"kx{_league}{_q}spread"] = "quarter_spread"
        _TICKER_PERIOD_MAP[f"kx{_league}{_q}winner"] = "quarter_winner"

_KALSHI_INNING_LEAGUE_PREFIXES = ("mlb",)

for _league in _KALSHI_INNING_LEAGUE_PREFIXES:
    _TICKER_PERIOD_MAP[f"kx{_league}inningtotal"] = "inning_total"
    _TICKER_PERIOD_MAP[f"kx{_league}inningspread"] = "inning_spread"
    _TICKER_PERIOD_MAP[f"kx{_league}inningwin"] = "inning_winner"


def _classify_from_ticker(external_id: str) -> str:
    """Derive market type from a Kalshi external_id (ticker)."""
    ticker_lower = external_id.lower()
    for prefix, mtype in _TICKER_PERIOD_MAP.items():
        if ticker_lower.startswith(prefix):
            return mtype
    if "spread" in ticker_lower:
        return "spread"
    if "total" in ticker_lower:
        return "game_total"
    if "winner" in ticker_lower or "game" in ticker_lower:
        return "moneyline"
    return "other"
