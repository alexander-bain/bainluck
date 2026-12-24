#!/usr/bin/env python3
"""Four-layer event matching accuracy audit.

Layer 1: Event existence — does the game exist with all sources?
Layer 2: Market → event linking — are game markets linked correctly?
Layer 3: Futures surfacing — do season futures show on event pages?
Layer 4: Market completeness — are we showing every market we should?

Usage:
    # Layer 2 only (internal, no Manus needed)
    python3 scripts/audit_event_matching.py --layer2-only --sport baseball_mlb

    # Full audit with Manus ground truth
    python3 scripts/audit_event_matching.py --ground-truth path/to/gt.json

    # Self-check (Layer 1+2 from feed, no Manus)
    python3 scripts/audit_event_matching.py --self-check
"""

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

# notice 39 / #4642: name this probe on the wire. The insert makes
# `app` importable when the script is run directly from anywhere.
import os as _bl_os
import sys as _bl_sys
_bl_sys.path.insert(0, _bl_os.path.dirname(_bl_os.path.dirname(_bl_os.path.abspath(__file__))))

from app.utils.agent_origin import tagged

API_BASE = "https://api.bainluck.com"
RESULTS_DIR = Path(__file__).parent / "audit_results"

# Game-level Kalshi ticker prefixes by sport
# (from sport_keys.py KALSHI_TICKER_TO_SPORT_KEY)
GAME_TICKER_PREFIXES: dict[str, list[str]] = {
    "baseball_mlb": [
        "kxmlbgame", "kxmlbspread", "kxmlbtotal", "kxmlbteamtotal",
        "kxmlbf5", "kxmlbf5spread", "kxmlbf5total",
        "kxmlbhit", "kxmlbhr", "kxmlbks", "kxmlbtb", "kxmlbhrr", "kxmlbrfi",
    ],
    "basketball_nba": [
        "kxnbagame", "kxnbaspread", "kxnbatotal", "kxnbateamtotal",
        "kxnba1hwinner", "kxnba1hspread", "kxnba1htotal",
        "kxnbapts", "kxnbaast", "kxnbareb", "kxnbablk", "kxnbastl", "kxnba3pt",
        "kxnbapa", "kxnbapr", "kxnbapra", "kxnbara",
        "kxnba2d", "kxnbato", "kxnbafb",
    ],
    "icehockey_nhl": [
        "kxnhlgame", "kxnhlspread", "kxnhltotal",
        "kxnhlgoals", "kxnhlsaves", "kxnhlsog",
    ],
}


# A self-check makes up to 19 public reads, so space them out.
MIN_SECONDS_BETWEEN_READS = 6.0


@dataclass
class ReadSpacer:
    """Starts a public read no sooner than ``seconds`` after the last one ended."""

    seconds: float = MIN_SECONDS_BETWEEN_READS
    last_ended: float | None = None

    def __enter__(self) -> "ReadSpacer":
        if self.last_ended is not None:
            wait = self.seconds - (time.monotonic() - self.last_ended)
            if wait > 0:
                time.sleep(wait)
        return self

    def __exit__(self, *exc: object) -> None:
        self.last_ended = time.monotonic()


PUBLIC_READS = ReadSpacer()


def api_get(path: str) -> dict:
    url = f"{API_BASE}{path}"
    req = Request(url, headers=tagged(url))
    with PUBLIC_READS, urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


# The signed-out Discover feed stopped listing single games on Nov 20, 2026, so
# the audit read it, found no game and printed zeros. Games live on this one.
GAMES_FEED_PATH = "/api/feed?mode=sports&limit=200"


class NoGamesInFeed(RuntimeError):
    """The feed answered, but with no game in it: nothing was measured."""


def get_feed_events(sport: str | None = None) -> list[dict]:
    """Get today's game events from the Sports feed.

    The feed returns a nested `items[].data` shape with a `type`
    discriminator: 'event' (games), 'futures', 'tournament', 'concept'. Only
    'event' cards carry game fields (home_team/away_team/sport); the others have
    sport=None (or no sport key at all) and no teams. Iterating every item and
    reading ev.get("sport") on non-event cards is what rendered every row as
    `? @ ?` and broke the L1-L4 self-check (CLAUDE.md matching-table freshness
    note). Filter to type == 'event' so the layers see real games.

    Raises `NoGamesInFeed` when the feed holds no game at all: a receipt full of
    zeros reads like a clean result. A `sport` that is simply not playing today
    still returns an empty list.
    """
    data = api_get(GAMES_FEED_PATH)
    games = []
    for item in data.get("items", []):
        if item.get("type") != "event":
            continue
        ev = item.get("data") or {}
        if ev.get("status", "") in ("live", "scheduled", "open", "completed"):
            games.append(ev)
    if not games:
        raise NoGamesInFeed(
            f"{GAMES_FEED_PATH} answered with no games, so there is nothing to measure."
        )
    return [ev for ev in games if not sport or (ev.get("sport") or "") == sport]


def _get_or_empty(path: str) -> dict:
    """A failed read is an empty payload (its own status) and says why on stderr."""
    try:
        return api_get(path)
    except Exception as exc:
        print(f"read failed: {path}: {exc}", file=sys.stderr)
        return {}


def get_game_markets(event_id: int) -> dict:
    """Get game markets for an event."""
    return _get_or_empty(f"/api/events/{event_id}/game-markets")


def get_related_futures(event_id: int) -> dict:
    """Get related futures for an event."""
    return _get_or_empty(f"/api/events/{event_id}/related-futures")


# ---------------------------------------------------------------------------
# Served-payload contract (#12516)
#
# This audit reads the PUBLIC payloads, not the database, so its "schema" is the
# served shape. Three reads had drifted off it, silently (no error, wrong count):
#
#   * L1 counted `bookmaker_odds` and `espn.espn_id` as sources. Neither key is
#     on a feed game card any more (`app/utils/feed_scoring.py::format_event_data`
#     serves `current_odds.bookmaker_count` and an `espn` block with only clock,
#     period and broadcast), so both always read False.
#   * L1 counted EVERY `win_probability_sources` key as a source, including the
#     derived `bainluck_aggregate` blend and `final_result`; one source plus the
#     blend read as two.
#   * L2/L4 walked five game-markets sections; the route serves seven
#     (`period_markets` and `matchups` were added), so those rows were invisible.
#
# The constants below are what the evaluators read; the contract test
# (`tests/test_audit_event_matching_layers.py`) ties them to the producers.
# ---------------------------------------------------------------------------

GAME_MARKET_SECTIONS: tuple[str, ...] = (
    "totals",
    "player_props",
    "team_totals",
    "spreads",
    "period_markets",
    "matchups",
    "other",
)

# Registry keys (`app/config/win_prob_sources.py`) that are independent outside
# readings. `stat_model` is ours, `bainluck_aggregate` is the blend of the
# others, `final_result` is the settlement — none is a source of coverage.
MARKET_SOURCES: frozenset[str] = frozenset({"betting", "kalshi", "polymarket"})
MODEL_SOURCES: frozenset[str] = frozenset({"espn", "mlb"})
COVERAGE_SOURCES: frozenset[str] = MARKET_SOURCES | MODEL_SOURCES

# L1 full coverage: at least this many independent sources on the card.
L1_FULL_COVERAGE_MIN_SOURCES = 2

# L4 section types a game of each sport is expected to carry (see layer4_games).
L4_EXPECTED_SECTIONS: dict[str, tuple[str, ...]] = {
    "baseball_mlb": ("player_props", "totals", "spreads"),
    "basketball_nba": ("player_props", "totals", "spreads"),
    "icehockey_nhl": ("player_props", "totals"),
}

# L4 Kalshi market types that reliably carry liquidity (see run_l4_deep).
L4_REQUIRED_KALSHI_TYPES: dict[str, frozenset[str]] = {
    "baseball_mlb": frozenset({"player_hits", "home_runs", "strikeouts"}),
    "basketball_nba": frozenset({"moneyline", "spread", "total_runs"}),
    "icehockey_nhl": frozenset({"moneyline"}),
}


def event_sources(ev: dict) -> list[str]:
    """Independent sources on one feed game card, sorted.

    Reads the two places the card serves coverage: `win_probability_sources`
    (registry keys only — derived and bookkeeping keys never count) and
    `current_odds.bookmaker_count`, which is where the sportsbook consensus
    lives when no `betting` reading was written into the source map.
    """
    found: set[str] = set()
    wps = ev.get("win_probability_sources") or {}
    if isinstance(wps, dict):
        found.update(k for k in wps if k in COVERAGE_SOURCES)
    odds = ev.get("current_odds") or {}
    if isinstance(odds, dict):
        count = odds.get("bookmaker_count")
        if isinstance(count, (int, float)) and not isinstance(count, bool) and count > 0:
            found.add("betting")
    return sorted(found)


def game_market_items(gm: dict) -> list[dict]:
    """Every row in a game-markets payload, across all served sections."""
    items: list[dict] = []
    for section in GAME_MARKET_SECTIONS:
        rows = gm.get(section) or []
        if isinstance(rows, list):
            items.extend(r for r in rows if isinstance(r, dict))
    return items


def _team_matches(expected: str, served: str) -> bool:
    a = (expected or "").strip().lower()
    b = (served or "").strip().lower()
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    return a.split()[-1] == b.split()[-1]


def evaluate_layer1(events: list[dict]) -> dict:
    """L1 — event existence with sources, from the feed's own game cards."""
    by_count: Counter = Counter()
    full = partial = unpriced = 0
    for ev in events:
        sources = event_sources(ev)
        by_count[len(sources)] += 1
        if not any(s in MARKET_SOURCES for s in sources):
            unpriced += 1
        if len(sources) >= L1_FULL_COVERAGE_MIN_SOURCES:
            full += 1
        else:
            partial += 1
    return {
        "events": len(events),
        "full_coverage": full,
        "partial_coverage": partial,
        "no_market_source": unpriced,
        "by_source_count": {str(k): by_count[k] for k in sorted(by_count)},
    }


def evaluate_layer2_event(event: dict, gm: dict) -> dict:
    """L2 — are this game's markets linked to THIS game?

    `unlinked`: a sport we expect Kalshi game markets for shows none.
    `mislinked`: the payload answers for another event or other teams.
    `endpoint_failed`: the payload is empty (fetch failed).
    """
    sport = event.get("sport") or ""
    if not gm:
        return {"status": "endpoint_failed", "kalshi_markets": 0, "items": 0}
    items = game_market_items(gm)
    kalshi = {i.get("market_name", "") for i in items if i.get("source") == "kalshi"}
    kalshi.discard("")
    served_id = gm.get("event_id")
    mislinked = served_id is not None and served_id != event.get("id")
    if not mislinked and gm.get("home_team") and gm.get("away_team"):
        mislinked = not (
            _team_matches(event.get("home_team", ""), gm["home_team"])
            and _team_matches(event.get("away_team", ""), gm["away_team"])
        )
    if mislinked:
        status = "mislinked"
    elif sport in GAME_TICKER_PREFIXES and not kalshi:
        status = "unlinked"
    else:
        status = "linked"
    return {"status": status, "kalshi_markets": len(kalshi), "items": len(items)}


def _leak_patterns(sport: str) -> list[re.Pattern]:
    """Championship patterns of every OTHER sport (wrong-sport leak detector)."""
    return [
        pattern
        for other, types in EXPECTED_MARKET_TYPES.items()
        if other != sport
        for name, pattern in types
        if name == "championship"
    ]


def evaluate_layer3_event(event: dict, rf: dict) -> dict:
    """L3 — do the expected season futures surface on the game page?"""
    sport = event.get("sport") or ""
    if not rf:
        return {"status": "endpoint_failed", "missing": [], "leaks": 0}
    expected = EXPECTED_MARKET_TYPES.get(sport, [])
    leak_patterns = _leak_patterns(sport)
    missing: list[str] = []
    leaks = 0
    for side, key in (("home", "home_team_futures"), ("away", "away_team_futures")):
        labels = [
            f.get("clean_label") or f.get("market_name") or ""
            for f in (rf.get(key) or [])
            if isinstance(f, dict)
        ]
        for market_type, pattern in expected:
            if not any(pattern.search(label) for label in labels):
                missing.append(f"{side}_{market_type}")
        leaks += sum(1 for label in labels if any(p.search(label) for p in leak_patterns))
    if leaks:
        status = "leak"
    elif missing:
        status = "missing"
    else:
        status = "complete"
    return {"status": status, "missing": missing, "leaks": leaks}


# Full-game Kalshi types, read the way the game page reads them (#12516 review).
# The page's own classifier (`_classify_game_market`) labels every row; a served
# `market_type` IS that label and wins. Segment labels (half/quarter/inning/
# period/map/set winners, totals and spreads) never count as the full game,
# whatever words their title carries, and neither does any row in a period
# section.
_FULL_GAME_LABELS: dict[str, str] = {
    "moneyline": "moneyline",
    "game_total": "total_runs",
    "spread": "spread",
}
_SEGMENT_SECTIONS: frozenset[str] = frozenset({"period_markets", "closed_period_markets"})
_HITS_RE = re.compile(r"\bhits?\b")


# A combined stat ("Hits + Runs + RBIs", "H+R+RBI", "Hits, Runs & RBIs") is its
# own market. It names hits, but it is not the standalone hits market L4
# requires, so it must never stand for it (review of #16337 at 38ee3f4b24).
# A "+" joins two stat WORDS; after a digit it is a threshold ("2+ Hits").
_COMBINED_STAT_RE = re.compile(r"[a-z]\s*\+\s*[a-z]|&|\brbis?\b|,|\band\b")
_HITS_RUNS_RBIS_RE = re.compile(r"\b(?:hits?|h|runs?|r|rbis?)\b")


def _player_prop_types(name: str) -> set[str]:
    lower = name.lower()
    stat = lower.split(":", 1)[1] if ":" in lower else lower
    if _COMBINED_STAT_RE.search(stat):
        return {"hits_runs_rbis"} if _HITS_RUNS_RBIS_RE.search(stat) else set()
    types: set[str] = set()
    if ":" in lower and _HITS_RE.search(stat):
        types.add("player_hits")
    if "home run" in stat:
        types.add("home_runs")
    if "strikeout" in stat:
        types.add("strikeouts")
    if "total bases" in stat:
        types.add("total_bases")
    return types


def kalshi_row_types(row: dict, section: str) -> set[str]:
    """L4 types one served Kalshi row stands for (empty for any other source)."""
    from app.utils.game_market_class import kalshi_series_period, names_a_scoped_segment
    from app.utils.game_market_classification import _classify_game_market

    if row.get("source") != "kalshi":
        return set()
    name = row.get("market_name") or ""
    external_id = row.get("external_id") or None
    if section == "player_props":
        return _player_prop_types(name)
    label = row.get("market_type") or _classify_game_market(name, external_id)
    if label == "player_prop":
        return _player_prop_types(name)
    if label == "team_total":
        return {"team_total"}
    is_segment = (
        section in _SEGMENT_SECTIONS
        or names_a_scoped_segment(name)
        or kalshi_series_period(external_id) is not None
        or label not in _FULL_GAME_LABELS
    )
    if is_segment:
        f5 = kalshi_series_period(external_id) in {"f5", "f5total", "f5spread"}
        return {"first_5"} if f5 or "first 5" in name.lower() else set()
    return {_FULL_GAME_LABELS[label]}


def kalshi_types_in_payload(gm: dict) -> set[str]:
    """Every L4 Kalshi type a game-markets payload serves, section-aware."""
    types: set[str] = set()
    for section in GAME_MARKET_SECTIONS + ("closed_period_markets",):
        rows = gm.get(section) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict):
                types |= kalshi_row_types(row, section)
    return types


def evaluate_layer4_event(event: dict, gm: dict) -> dict:
    """L4 — is this game showing every market type it should?"""
    sport = event.get("sport") or ""
    if not gm:
        return {"status": "endpoint_failed", "missing_sections": [], "missing_kalshi_types": []}
    missing_sections = [s for s in L4_EXPECTED_SECTIONS.get(sport, ()) if not gm.get(s)]
    present = kalshi_types_in_payload(gm)
    missing_types = sorted(L4_REQUIRED_KALSHI_TYPES.get(sport, frozenset()) - present)
    status = "incomplete" if (missing_sections or missing_types) else "complete"
    return {
        "status": status,
        "missing_sections": missing_sections,
        "missing_kalshi_types": missing_types,
    }


def layer4_games(events: list[dict], limit: int) -> tuple[str, list[dict]]:
    """The games L4 looks at, and which kind they are.

    Games being played come first. When none is, the next ones to start stand in:
    `run_l4_deep` holds a scheduled game to the same Kalshi types as a live one,
    and a morning run would otherwise leave the fourth layer empty. The receipt
    says which it was, because a game that has not started can also lack a market
    the venue has not opened yet.
    """
    ours = [e for e in events if e.get("sport") in L4_EXPECTED_SECTIONS]
    live = [e for e in ours if e.get("status") == "live"]
    if live:
        return "live", live[:limit]
    soon = sorted(
        (e for e in ours if e.get("status") == "scheduled"),
        key=lambda e: str(e.get("commence_time") or ""),
    )
    return ("next_to_start", soon[:limit]) if soon else ("none", [])


def build_four_layer_receipt(
    events: list[dict],
    fetch_game_markets=None,
    fetch_related_futures=None,
    *,
    l2_sample: int = 10,
    l3_sample: int = 5,
    l4_sample: int = 3,
    now: datetime | None = None,
) -> dict:
    """Aggregate-only, dated four-layer receipt (no titles, no ids).

    Fetchers are injectable so the receipt can be computed from frozen payloads
    in tests; by default they hit the public read-only endpoints.
    """
    fetch_gm = fetch_game_markets or get_game_markets
    fetch_rf = fetch_related_futures or get_related_futures
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%MZ")

    l2_events = [e for e in events if e.get("sport") in GAME_TICKER_PREFIXES][:l2_sample]
    l3_events = [e for e in events if e.get("sport") in EXPECTED_MARKET_TYPES][:l3_sample]
    l4_kind, l4_events = layer4_games(events, l4_sample)

    gm_cache: dict = {}

    def _gm(ev: dict) -> dict:
        key = ev.get("id")
        if key not in gm_cache:
            gm_cache[key] = fetch_gm(key) or {}
        return gm_cache[key]

    l2 = Counter(evaluate_layer2_event(e, _gm(e))["status"] for e in l2_events)
    l3_rows = [evaluate_layer3_event(e, fetch_rf(e.get("id")) or {}) for e in l3_events]
    l3 = Counter(r["status"] for r in l3_rows)
    l4_rows = [evaluate_layer4_event(e, _gm(e)) for e in l4_events]
    l4 = Counter(r["status"] for r in l4_rows)

    def _counts(c: Counter, keys: tuple[str, ...], sampled: int) -> dict:
        out = {k: c.get(k, 0) for k in keys}
        out["sampled"] = sampled
        return out

    return {
        "audit": "event_matching_four_layer",
        "measured_at": stamp,
        "source": "public read-only payloads",
        "layer1_event_existence": evaluate_layer1(events),
        "layer2_market_linkage": _counts(
            l2, ("linked", "unlinked", "mislinked", "endpoint_failed"), len(l2_events)
        ),
        "layer3_futures_surfacing": {
            **_counts(l3, ("complete", "missing", "leak", "endpoint_failed"), len(l3_events)),
            "missing_by_type": dict(
                Counter(m.split("_", 1)[1] for r in l3_rows for m in r["missing"])
            ),
        },
        "layer4_market_completeness": {
            **_counts(l4, ("complete", "incomplete", "endpoint_failed"), len(l4_events)),
            "games": l4_kind,
            "missing_sections": dict(
                Counter(s for r in l4_rows for s in r["missing_sections"])
            ),
            "missing_kalshi_types": dict(
                Counter(t for r in l4_rows for t in r["missing_kalshi_types"])
            ),
        },
    }


# ---------------------------------------------------------------------------
# Layer 2: Market → Event Linking
# ---------------------------------------------------------------------------

@dataclass
class MarketLinkResult:
    ticker_prefix: str
    ticker_pattern: str
    status: str  # linked, unlinked, mislinked, not_in_db
    event_id: int | None = None
    expected_event_id: int | None = None
    market_name: str = ""
    actual_event_id: int | None = None


@dataclass
class Layer2Report:
    event_id: int
    event_name: str
    sport: str
    total_expected: int = 0
    linked: int = 0
    unlinked: int = 0
    mislinked: int = 0
    not_in_db: int = 0
    details: list = field(default_factory=list)
    root_causes: dict = field(default_factory=lambda: Counter())


def find_markets_for_event(event_id: int, sport: str) -> dict:
    """Query the game-markets endpoint to see what's linked."""
    gm = get_game_markets(event_id)
    markets_by_source = defaultdict(list)

    for item in game_market_items(gm):
        markets_by_source[item.get("source", "unknown")].append(item)

    return dict(markets_by_source)


def audit_layer2_for_event(event: dict) -> Layer2Report:
    """Check all expected Kalshi game tickers for an event."""
    event_id = event.get("id")
    home = event.get("home_team", "")
    away = event.get("away_team", "")
    sport = event.get("sport", "")
    event_name = f"{away} @ {home}"

    report = Layer2Report(
        event_id=event_id,
        event_name=event_name,
        sport=sport,
    )

    prefixes = GAME_TICKER_PREFIXES.get(sport, [])
    if not prefixes:
        return report

    # Get what's actually showing on the game-markets endpoint
    gm = get_game_markets(event_id)
    # Count unique Kalshi markets showing
    all_items = game_market_items(gm)
    kalshi_markets = set()
    for item in all_items:
        if item.get("source") == "kalshi":
            kalshi_markets.add(item.get("market_name", ""))
    kalshi_count = len(kalshi_markets)

    report.total_expected = len(prefixes)
    report.linked = kalshi_count  # approximate — markets showing = linked + surfacing

    # Summary
    total_props = len(gm.get("player_props", []))
    total_totals = len(gm.get("totals", []))
    total_spreads = len(gm.get("spreads", []))
    total_other = len(gm.get("other", []))

    report.details.append({
        "summary": f"{kalshi_count} Kalshi markets showing, {total_props} player props, {total_totals} totals, {total_spreads} spreads, {total_other} other",
    })

    return report


# ---------------------------------------------------------------------------
# Layer 3: Futures Surfacing
# ---------------------------------------------------------------------------

@dataclass
class Layer3Report:
    event_id: int
    event_name: str
    sport: str
    home_futures: dict = field(default_factory=dict)
    away_futures: dict = field(default_factory=dict)
    leaks: list = field(default_factory=list)
    missing: list = field(default_factory=list)

# Expected market types per sport. Each entry is a human-readable name
# mapped to a regex that matches against clean_label values in the API response.
# This checks for specific markets, not just display_category buckets.
EXPECTED_MARKET_TYPES: dict[str, list[tuple[str, re.Pattern]]] = {
    "baseball_mlb": [
        ("championship", re.compile(r"World Series Champion", re.I)),
        ("pennant", re.compile(r"(AL|NL|American League|National League) Champion", re.I)),
        ("division", re.compile(r"(AL|NL)\s+(East|West|Central)\s+Winner", re.I)),
        ("make_playoffs", re.compile(r"Make.*Playoffs|Playoff Qualif", re.I)),
    ],
    "basketball_nba": [
        ("championship", re.compile(r"NBA Champ", re.I)),
        ("conference", re.compile(r"(Eastern|Western) Conference Champion", re.I)),
        ("division", re.compile(r"Division", re.I)),
        ("make_playoffs", re.compile(r"Make.*Playoffs|Playoff Qualif", re.I)),
    ],
    "icehockey_nhl": [
        ("championship", re.compile(r"Stanley Cup", re.I)),
        ("conference", re.compile(r"(Eastern|Western) Conference", re.I)),
        ("division", re.compile(r"Division", re.I)),
    ],
}


def audit_layer3_for_event(event: dict) -> Layer3Report:
    """Check related futures surfacing on an event detail page.

    Uses label-level matching: instead of checking display_category names,
    checks whether specific market labels (e.g., "World Series Champion",
    "NL Champion") appear in the related futures response.
    """
    event_id = event.get("id")
    home = event.get("home_team", "")
    away = event.get("away_team", "")
    sport = event.get("sport", "")

    report = Layer3Report(
        event_id=event_id,
        event_name=f"{away} @ {home}",
        sport=sport,
    )

    rf = get_related_futures(event_id)
    if not rf:
        report.missing.append("related_futures_endpoint_failed")
        return report


    expected = EXPECTED_MARKET_TYPES.get(sport, [])

    for side, key in [("home", "home_team_futures"), ("away", "away_team_futures")]:
        futures = rf.get(key, [])
        labels = [f.get("clean_label", "") for f in futures]

        target = report.home_futures if side == "home" else report.away_futures
        for market_type, pattern in expected:
            found = any(pattern.search(label) for label in labels)
            target[market_type] = found
            if not found:
                report.missing.append(f"{side}_{market_type}")

    return report


# ---------------------------------------------------------------------------
# Self-check mode (Layer 1 + 2, no Manus)
# ---------------------------------------------------------------------------

def run_self_check(sport: str | None = None, as_json: bool = False) -> dict:
    """Quick internal audit using feed events as ground truth.

    Every layer is computed by the pure evaluators above, so what this prints
    is exactly what the synthetic tests pin. `as_json` prints the aggregate
    receipt only (no titles, no ids) — the form that may be published.
    """
    events = get_feed_events(sport)
    receipt = build_four_layer_receipt(events)
    if sport:
        receipt["sport"] = sport
    if as_json:
        print(json.dumps(receipt, indent=2, sort_keys=True))
        return receipt

    print(f"\n{'='*60}")
    print("  EVENT MATCHING SELF-CHECK")
    print(f"  {receipt['measured_at']}")
    if sport:
        print(f"  Sport: {sport}")
    print(f"{'='*60}\n")

    l1 = receipt["layer1_event_existence"]
    print(f"  Feed events: {l1['events']}")
    print("\n  LAYER 1 — SOURCE COVERAGE (independent sources per game card):")
    for count, n in sorted(l1["by_source_count"].items(), key=lambda kv: -int(kv[0])):
        print(f"    {n:3d} events with {count} sources")
    print(
        f"    full (>= {L1_FULL_COVERAGE_MIN_SOURCES}): {l1['full_coverage']}, "
        f"partial: {l1['partial_coverage']}, no market source: {l1['no_market_source']}"
    )

    for title, key, fields in (
        ("LAYER 2 — MARKET LINKAGE", "layer2_market_linkage",
         ("linked", "unlinked", "mislinked", "endpoint_failed")),
        ("LAYER 3 — RELATED FUTURES", "layer3_futures_surfacing",
         ("complete", "missing", "leak", "endpoint_failed")),
        (f"LAYER 4 — MARKET COMPLETENESS ({receipt['layer4_market_completeness']['games']})",
         "layer4_market_completeness",
         ("complete", "incomplete", "endpoint_failed")),
    ):
        layer = receipt[key]
        print(f"\n  {title} (sampled {layer['sampled']}):")
        print("    " + ", ".join(f"{f}: {layer[f]}" for f in fields))
        for extra in ("missing_by_type", "missing_sections", "missing_kalshi_types"):
            if layer.get(extra):
                print(f"    {extra}: {layer[extra]}")
    print()
    return receipt


# ---------------------------------------------------------------------------
# Layer 2 only mode
# ---------------------------------------------------------------------------

def run_layer2_only(sport: str):
    """Detailed Layer 2 audit for a single sport."""
    print(f"\n{'='*60}")
    print(f"  LAYER 2 AUDIT — {sport.upper()}")
    print(f"  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}\n")

    events = get_feed_events(sport)
    if not events:
        print(f"  No events found for {sport}")
        return

    # Filter to events that should have Kalshi markets
    eligible = [e for e in events if e.get("status") in ("live", "scheduled", "open", "completed")]
    print(f"  Events in feed: {len(eligible)}")

    prefixes = GAME_TICKER_PREFIXES.get(sport, [])
    print(f"  Expected ticker prefixes: {len(prefixes)}")
    print(f"  Prefixes: {', '.join(prefixes)}")
    print()

    total_kalshi_markets = 0
    total_props = 0
    events_with_kalshi = 0
    events_without = 0
    all_market_sources = Counter()

    for ev in eligible:
        event_id = ev["id"]
        home = ev.get("home_team", "")
        away = ev.get("away_team", "")
        status = ev.get("status", "?")

        gm = get_game_markets(event_id)
        props = gm.get("player_props", [])
        all_items = game_market_items(gm)

        # Count by source
        sources = Counter()
        for item in all_items:
            sources[item.get("source", "?")] += 1

        kalshi_count = sources.get("kalshi", 0)
        for src, count in sources.items():
            all_market_sources[src] += count

        if kalshi_count > 0:
            events_with_kalshi += 1
        else:
            events_without += 1

        total_kalshi_markets += kalshi_count
        total_props += len(props)

        # Show per-event summary
        src_str = ", ".join(f"{s}:{c}" for s, c in sources.most_common())
        icon = "✓" if kalshi_count > 0 else "✗"
        print(f"  {icon} {away[:18]:18s} @ {home[:18]:18s} [{status:9s}]  {src_str}")

    print("\n  SUMMARY:")
    print(f"    Events with Kalshi markets: {events_with_kalshi}/{len(eligible)} ({100*events_with_kalshi/max(len(eligible),1):.0f}%)")
    print(f"    Total Kalshi market items: {total_kalshi_markets}")
    print(f"    Total player props: {total_props}")
    print(f"    Market sources: {dict(all_market_sources.most_common())}")

    if events_without > 0:
        print(f"\n  ⚠ {events_without} events have ZERO Kalshi markets — these need investigation")

    print()


# ---------------------------------------------------------------------------
# Full four-layer audit with Manus ground truth
# ---------------------------------------------------------------------------

MANUS_RESULTS = Path(__file__).parent / ".." / ".." / "Manus" / "audit_results"


def run_full_audit(gt_path_str: str, save: bool = False, compare: bool = False):
    """Full four-layer audit using Manus ground truth."""
    if gt_path_str == "latest":
        gt_path = MANUS_RESULTS / "latest" / "event_matching_ground_truth.json"
    else:
        gt_path = Path(gt_path_str)

    if not gt_path.exists():
        print(f"Ground truth not found: {gt_path}", file=sys.stderr)
        print("Run: MANUS_API_KEY=... python3 scripts/manus_health_suite.py --modules event_matching", file=sys.stderr)
        sys.exit(1)

    gt = json.loads(gt_path.read_text())
    gt_date = gt.get("date", "unknown")

    print(f"\n{'='*60}")
    print("  FOUR-LAYER EVENT MATCHING AUDIT")
    print(f"  Ground truth: {gt_date}")
    print(f"  Compared at:  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}")

    # Get feed events for matching
    feed_events = get_feed_events()

    # --- Layer 1: Event Existence ---
    games = gt.get("games_today", [])
    print(f"\n  LAYER 1 — EVENT EXISTENCE ({len(games)} games in ground truth):")

    l1_found = 0
    l1_partial = 0
    l1_missing = 0

    for game in games:
        sport = game.get("sport", "")
        home = game.get("home_team", "")
        away = game.get("away_team", "")

        # Find matching event in feed
        matched_event = None
        for ev in feed_events:
            ev_sport = ev.get("sport", "")
            ev_home = ev.get("home_team", "")
            ev_away = ev.get("away_team", "")
            if ev_sport != sport:
                continue
            # Fuzzy team match
            home_match = (home.lower() in ev_home.lower() or ev_home.lower() in home.lower() or
                         home.split()[-1].lower() in ev_home.lower())
            away_match = (away.lower() in ev_away.lower() or ev_away.lower() in away.lower() or
                         away.split()[-1].lower() in ev_away.lower())
            if home_match and away_match:
                matched_event = ev
                break

        if matched_event:
            # Check source coverage
            sources = event_sources(matched_event)
            source_count = len(sources)

            if source_count >= L1_FULL_COVERAGE_MIN_SOURCES:
                l1_found += 1
                icon = "✓"
            else:
                l1_partial += 1
                icon = "⚠"
            sources_str = ", ".join(sources)
            print(f"    {icon} {away[:18]:18s} @ {home[:18]:18s}  {source_count} sources ({sources_str})")
        else:
            l1_missing += 1
            print(f"    ✗ {away[:18]:18s} @ {home[:18]:18s}  NOT FOUND in our DB")

    total_l1 = len(games)
    print(f"\n    Score: {l1_found}/{total_l1} fully covered, {l1_partial} partial, {l1_missing} missing")

    # --- Layer 3+4: Deep Audits ---
    deep_audits = gt.get("deep_audits", [])
    if deep_audits:
        print(f"\n  LAYER 3+4 — DEEP AUDITS ({len(deep_audits)} games):")

        for audit in deep_audits:
            home = audit.get("home_team", "")
            away = audit.get("away_team", "")
            sport = audit.get("sport", "")
            event_url = audit.get("bainluck_event_url", "")

            print(f"\n    {away} @ {home}:")

            # Layer 4: Market completeness
            gt_kalshi = audit.get("kalshi_markets", [])

            if gt_kalshi:
                # Extract event ID from URL
                event_id = None
                if event_url:
                    parts = event_url.strip("/").split("/")
                    if parts:
                        try:
                            event_id = int(parts[-1])
                        except ValueError:
                            pass

                if event_id:
                    gm = get_game_markets(event_id)
                    all_items = game_market_items(gm)
                    our_kalshi_names = set(i.get("market_name", "").lower() for i in all_items if i.get("source") == "kalshi")

                    print(f"      Layer 4 (Kalshi): {len(gt_kalshi)} markets on Kalshi, {len(our_kalshi_names)} showing on bainluck")
                    for m in gt_kalshi:
                        ticker = m.get("ticker", "")
                        name = m.get("name", "")
                        if not any(name.lower() in n or n in name.lower() for n in our_kalshi_names if n):
                            print(f"        ✗ NOT SHOWING: {ticker} — {name}")

            # Layer 3: Related futures
            bl_detail = audit.get("bainluck_event_detail", {})
            rf = bl_detail.get("related_futures", {})
            if rf:
                missing_cats = []
                for cat in ["championship", "conference_or_pennant", "division", "make_playoffs"]:
                    if not rf.get(cat):
                        missing_cats.append(cat)
                leaks = rf.get("wrong_sport_leaks", [])

                if missing_cats:
                    print(f"      Layer 3: Missing futures: {', '.join(missing_cats)}")
                else:
                    print("      Layer 3: ✓ All expected futures categories present")
                if leaks:
                    print(f"      Layer 3: ⚠ Wrong-sport leaks: {leaks}")

    # Summary
    print(f"\n{'='*60}")
    print("  SUMMARY")
    print(f"  Layer 1 (Event Existence): {l1_found + l1_partial}/{total_l1} ({100*(l1_found+l1_partial)/max(total_l1,1):.0f}%)")
    if deep_audits:
        print("  Layer 3+4: See deep audit details above")
    print(f"{'='*60}\n")

    if save:
        RESULTS_DIR.mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        result = {
            "ground_truth_date": gt_date,
            "compared_at": datetime.now(timezone.utc).isoformat(),
            "layer1": {"total": total_l1, "found": l1_found, "partial": l1_partial, "missing": l1_missing},
            "deep_audits": len(deep_audits),
        }
        out_path = RESULTS_DIR / f"event_matching_{ts}.json"
        out_path.write_text(json.dumps(result, indent=2))
        print(f"Saved: {out_path}")


# ---------------------------------------------------------------------------
# Layer 4 deep: Kalshi API → bainluck comparison
# ---------------------------------------------------------------------------

KALSHI_API_BASE = "https://api.elections.kalshi.com/trade-api/v2"


def _kalshi_get(path: str) -> dict:
    """Get from Kalshi API (no auth needed for public endpoints)."""
    import os
    url = f"{KALSHI_API_BASE}{path}"
    req = __import__("urllib.request", fromlist=["Request"]).Request(url, headers=tagged(url))
    req.add_header("Accept", "application/json")
    api_key = os.getenv("KALSHI_API_KEY", "")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    with urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def run_l4_deep(sport: str):
    """Deep L4 audit: query Kalshi for all game tickers, compare vs bainluck."""
    print(f"\n{'='*60}")
    print(f"  LAYER 4 DEEP AUDIT — {sport.upper()}")
    print(f"  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}\n")

    prefixes = GAME_TICKER_PREFIXES.get(sport, [])
    if not prefixes:
        print(f"  No game ticker prefixes defined for {sport}")
        return

    # Get live/scheduled events from our feed
    events = get_feed_events(sport)
    live_events = [e for e in events if e.get("status") in ("live", "scheduled")]
    print(f"  Live/scheduled events: {len(live_events)}")

    if not live_events:
        print("  No live/scheduled events to audit")
        return

    # For each event, search Kalshi for matching tickers
    for ev in live_events[:3]:
        event_id = ev["id"]
        home = ev.get("home_team", "?")
        away = ev.get("away_team", "?")
        status = ev.get("status", "?")

        print(f"\n  {away[:20]:20s} @ {home[:20]:20s} [{status}]")

        # Get what we show
        gm = get_game_markets(event_id)
        our_items = game_market_items(gm)
        our_kalshi = [i for i in our_items if i.get("source") == "kalshi"]
        our_market_names = set(i.get("market_name", "").lower() for i in our_kalshi)
        our_tickers = set()
        for i in our_kalshi:
            ext = i.get("external_id", "") or ""
            if ext:
                our_tickers.add(ext.lower())

        print(f"    bainluck: {len(our_market_names)} unique Kalshi markets, {len(our_kalshi)} outcomes")

        # Instead of querying Kalshi's API (which mixes dates/games), compare
        # what our DB has (via game-markets endpoint) against expected market types.
        kalshi_event_types = kalshi_types_in_payload(gm)

        # Required types: markets that reliably have liquidity on Kalshi.
        # "Bonus" types exist on Kalshi but often have zero liquidity
        # (no bids/asks/trades) — we correctly skip those.
        _REQUIRED_LIVE = {
            "baseball_mlb": {"player_hits", "home_runs", "strikeouts"},
            "basketball_nba": {"moneyline", "spread", "total_runs"},
            "icehockey_nhl": {"moneyline"},
        }
        _BONUS_LIVE = {
            "baseball_mlb": {"moneyline", "spread", "total_runs", "first_5"},
            "basketball_nba": set(),
            "icehockey_nhl": {"spread", "total_runs"},
        }
        _REQUIRED_SCHED = {
            "baseball_mlb": {"player_hits", "home_runs", "strikeouts"},
            "basketball_nba": {"moneyline", "spread", "total_runs"},
            "icehockey_nhl": {"moneyline"},
        }
        sport_key = ev.get("sport", "")
        required = (_REQUIRED_LIVE if status == "live" else _REQUIRED_SCHED).get(sport_key, set())
        bonus = _BONUS_LIVE.get(sport_key, set()) if status == "live" else set()

        missing_required = required - kalshi_event_types
        missing_bonus = bonus - kalshi_event_types
        present_bonus = bonus & kalshi_event_types

        if missing_required:
            print(f"    Kalshi: ✗ Missing required: {', '.join(sorted(missing_required))}")
            print(f"      Present: {', '.join(sorted(kalshi_event_types)) or 'none'}")
        else:
            bonus_str = ""
            if present_bonus:
                bonus_str = f" + {len(present_bonus)} bonus"
            if missing_bonus:
                bonus_str += f" ({len(missing_bonus)} illiquid on Kalshi)"
            print(f"    Kalshi: ✓ All required types ({len(required)}{bonus_str})")

        # Polymarket coverage
        our_poly = [i for i in our_items if i.get("source") == "polymarket"]
        poly_market_names = sorted(set(i.get("market_name", "") for i in our_poly))
        has_poly_moneyline = any(
            "vs" in n.lower() or " at " in n.lower()
            for n in poly_market_names
        )

        # Also check related futures for Polymarket season markets
        rf = get_related_futures(event_id)
        poly_rf = 0
        if rf:
            for side in ["home_team_futures", "away_team_futures"]:
                poly_rf += sum(1 for f in rf.get(side, []) if f.get("source") == "polymarket")

        poly_status = []
        if our_poly:
            poly_status.append(f"{len(poly_market_names)} game mkts")
        if has_poly_moneyline:
            poly_status.append("moneyline ✓")
        if poly_rf:
            poly_status.append(f"{poly_rf} futures")
        if not our_poly and not poly_rf:
            poly_status.append("none found")

        print(f"    Polymarket: {', '.join(poly_status)}")

    print()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global API_BASE
    parser = argparse.ArgumentParser(description="Event matching accuracy audit")
    parser.add_argument("--ground-truth", help="Path to ground truth JSON, or 'latest'")
    parser.add_argument("--layer2-only", action="store_true", help="Run Layer 2 only (internal)")
    parser.add_argument("--self-check", action="store_true", help="Quick self-check (no Manus)")
    parser.add_argument("--l4-deep", action="store_true", help="Deep L4: Kalshi API comparison")
    parser.add_argument("--sport", help="Filter to specific sport (e.g., baseball_mlb)")
    parser.add_argument("--save", action="store_true", help="Save results")
    parser.add_argument("--compare", action="store_true", help="Compare vs previous")
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument("--api-base", default=API_BASE, help="API base URL")
    args = parser.parse_args()

    # #12516: this used to `import scripts.audit_event_matching` and set the
    # attribute there — a SECOND module object when the file runs as __main__,
    # so the override never reached `api_get`.
    API_BASE = args.api_base

    try:
        _run(args, parser)
    except NoGamesInFeed as exc:
        sys.exit(f"Nothing measured: {exc}")


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.self_check:
        run_self_check(args.sport, as_json=args.json)
    elif args.layer2_only:
        if not args.sport:
            print("--layer2-only requires --sport", file=sys.stderr)
            sys.exit(1)
        run_layer2_only(args.sport)
    elif args.l4_deep:
        if not args.sport:
            print("--l4-deep requires --sport", file=sys.stderr)
            sys.exit(1)
        run_l4_deep(args.sport)
    elif args.ground_truth:
        run_full_audit(args.ground_truth, args.save, args.compare)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
