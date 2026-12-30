"""Pure helpers for Content Understanding dual-rater fact labeling (#13900).

Design invariants:
1. Blindness: neither primary nor second rater ever sees the other's answers on
   a market while labeling. A tiebreak rater sees both fact answers only after
   both raters have submitted and disagree on >= 1 fact field.
2. Taste isolation: stakes and breadth are rated last (1-5), agreement counts
   within 1 step, and taste disagreements are NEVER tie-broken — they go to Alex.
3. No real labeler identities appear anywhere in code or defaults. Labelers type
   their own name in the UI.
4. No LLM `discover_llm` metadata is exposed in labeling candidates.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, quote_plus
from zoneinfo import ZoneInfo

from app.utils.cu_frame import (
    _CURRENCY_SIGNS,
    _TITLE_DATES,
    _normalize_window_date,
    COMPARATORS,
    FRAME_SLOTS,
    HORIZON_KINDS,
    MEASURES,
    normalize_comparator,
    normalize_horizon_kind,
    normalize_measure,
    normalize_value,
)
from app.utils.market_team_sport import market_event_slug

EVENT_DATE_CANNOT_TELL = "cannot_tell"
EVENT_DATE_UNKNOWN = "date_unknown"
VALID_SPLITS: tuple[str, ...] = ("practice", "sealed", "dev")
VALID_ROLES: tuple[str, ...] = ("helper", "primary", "second", "tiebreak")
VALID_SCOPES: tuple[str, ...] = ("shared_100", "all")
VALID_STRUCTURES: tuple[str, ...] = ("ladder", "dated_bucket", "neither")
VALID_SUBJECT_MODES: tuple[str, ...] = ("candidate", "custom", "none_of_these", "not_sure")
FACT_FIELDS: tuple[str, ...] = ("subjects", "event_date", "geography")
TASTE_FIELDS: tuple[str, ...] = ("stakes", "breadth")
CLAIM_SLOTS: tuple[str, ...] = FRAME_SLOTS
NONE_OF_THESE = "none_of_these"
PRACTICE_PASS_THRESHOLD = 8
REVIEW_METADATA_KEY = "_review"
_ET_ZONE = ZoneInfo("America/New_York")

# Ten curated practice cards teaching every named trap (#13900 / 485: A / 486: B).
# Pass gate: at least 8 of 10 right opens the sealed Shared 100 set; missed cards come round again.
PRACTICE_ROUND_CARDS: tuple[dict[str, Any], ...] = (
    {
        "market_id": 70885527,
        "trap": "league_game_with_canadian_team",
        "market_snapshot": {
            "market_id": 70885527,
            "title": "Senators vs. Predators",
            "source": "polymarket",
            "external_id": "0xff559d07a335e14ed2d2487f34df8ba027c51e2574fbbdc581cbb08f7eceadfb",
            "category": "game_prop",
            "llm_sport_category": "hockey",
            "linked_start": "2026-11-30T18:00:00+00:00",
            "resolution_date": "2026-11-30T18:00:00+00:00",
            "rules_text": "",
            "outcomes": [
                {"name": "Senators", "probability": 0.455},
                {"name": "Predators", "probability": 0.545},
            ],
            "outcome_names": ["Senators", "Predators"],
        },
        "subjects": {"selection_kind": "candidate", "selected": ["Predators", "Senators"]},
        "accepted_subject_sets": (
            ("Predators", "Senators"),
            ("Ottawa Senators", "Nashville Predators"),
        ),
        "event_date": {"mode": "date", "value": "2026-11-30"},
        "geography": "us",
        "typical_stakes": (2, 3),
        "typical_breadth": (2, 3),
        "rule_sentence": (
            "NHL, NBA, MLB, NFL, and US college games go under US even when a Canadian team plays."
        ),
        "explanation": (
            "Pick both teams (Senators and Predators). The scheduled start is Nov 30, 2026, and an NHL game stays under US even with a Canadian team."
        ),
    },
    {
        "market_id": 72770923,
        "trap": "us_company_own_number",
        "subjects": {"selection_kind": "candidate", "selected": ["Amazon"]},
        "accepted_subject_sets": (("Amazon",), ("AMZN",), ("Amazon", "AMZN")),
        "event_date": {"mode": "date", "value": "2026-11-30"},
        "geography": "us",
        "typical_stakes": (2, 3),
        "typical_breadth": (2, 4),
        "rule_sentence": "A US company's own price or metric goes under US, not Global.",
        "explanation": (
            "Pick Amazon, use Nov 30, 2026 from the title, and choose US because this is a single US company's stock close."
        ),
    },
    {
        "market_id": 52755572,
        "trap": "worldwide_total_vs_company",
        "subjects": {"selection_kind": "candidate", "selected": ["Ferrari"]},
        "accepted_subject_sets": (("Ferrari",),),
        "event_date": {"mode": "no_single_day", "value": None},
        "geography": "global",
        "typical_stakes": (2, 3),
        "typical_breadth": (2, 3),
        "rule_sentence": "A worldwide total goes under Global, even when it is about one brand.",
        "explanation": (
            "Pick Ferrari, choose No single day because 'in 2026' spans the full year, and choose Global because total car shipments are a worldwide total."
        ),
    },
    {
        "market_id": 58495125,
        "trap": "awards_show_date_not_on_card",
        "subjects": {"selection_kind": "none_of_these", "selected": []},
        "accepted_subject_sets": (),
        "event_date": {"mode": "date_unknown", "value": None},
        "geography": "us",
        "typical_stakes": (2, 4),
        "typical_breadth": (3, 5),
        "rule_sentence": (
            "Do not look dates up: when an event happens on one real day you do not know from the card or venue link, choose It has a date, I don't know it."
        ),
        "explanation": (
            "Names asks for a named person, team, company, bill, tournament, or country in the title — not a ceremony name or actors listed only in options (None of these). Do not look up the Oscars date (choose It has a date, I don't know it), and put the US show under US."
        ),
    },
    {
        "market_id": 70136122,
        "trap": "settlement_date_not_event_day",
        "subjects": {"selection_kind": "none_of_these", "selected": []},
        "accepted_subject_sets": (),
        "event_date": {"mode": "date", "value": "2028-11-07", "allow_date_unknown": True},
        "geography": "local",
        "typical_stakes": (1, 2),
        "typical_breadth": (1, 2),
        "rule_sentence": (
            "Pick the real day the event happens (Nov 7, 2028 US Election Day) — never a later venue settlement date — or choose It has a date, I don't know it when not shown on the card."
        ),
        "explanation": (
            "No candidate is named in the title (None of these). Vermont's election day is Nov 7, 2028 (Kalshi settles later on May 7, 2029), and a state House district is Local."
        ),
    },
    {
        "market_id": 56722496,
        "trap": "name_missing_from_chips",
        "subjects": {"selection_kind": "candidate", "selected": ["Cowboys", "Commanders"]},
        "accepted_subject_sets": (
            ("Cowboys", "Commanders"),
            ("Dallas Cowboys", "Washington Commanders"),
        ),
        "event_date": {"mode": "no_single_day", "value": None},
        "geography": "us",
        "typical_stakes": (2, 3),
        "typical_breadth": (2, 4),
        "rule_sentence": (
            "Keep the right chips and tap Add a name for any named team or person in the title that is missing from the chips."
        ),
        "explanation": (
            "Pick Cowboys from the chips and add Commanders with Add a name. A season series spans multiple games (No single day) in the NFL (US)."
        ),
    },
    {
        "market_id": 5455924,
        "trap": "by_deadline",
        "subjects": {"selection_kind": "candidate", "selected": ["China", "Taiwan"]},
        "accepted_subject_sets": (("China", "Taiwan"),),
        "event_date": {"mode": "no_single_day", "value": None},
        "geography": "global",
        "typical_stakes": (5, 5),
        "typical_breadth": (5, 5),
        "rule_sentence": "A 'by' or 'before' deadline can happen on any day in the window, so choose No single day.",
        "explanation": (
            "Include both China and Taiwan, choose No single day because 'by December 31, 2027' is a deadline window, and choose Global because two countries are involved."
        ),
    },
    {
        "market_id": 72559511,
        "trap": "city_place",
        "subjects": {"selection_kind": "none_of_these", "selected": []},
        "accepted_subject_sets": (),
        "event_date": {"mode": "date", "value": "2026-11-28"},
        "geography": "local",
        "typical_stakes": (1, 2),
        "typical_breadth": (1, 2),
        "rule_sentence": "A city goes under Where as Local, not in Names.",
        "explanation": (
            "Cities belong in Where (Local), not Names (None of these), and Nov 28, 2026 is printed right in the title."
        ),
    },
    {
        "market_id": 68806126,
        "trap": "title_names_nobody",
        "subjects": {"selection_kind": "none_of_these", "selected": []},
        "accepted_subject_sets": (),
        "event_date": {"mode": "date", "value": "2026-11-30"},
        "geography": "global",
        "typical_stakes": (2, 4),
        "typical_breadth": (3, 4),
        "rule_sentence": "Look only at the title for Names — if companies or people appear only in the options, choose None of these.",
        "explanation": (
            "No company is named in the title (None of these), 'end of November 2026' is Nov 30, 2026, and world company rankings are Global."
        ),
    },
    {
        "market_id": 61373121,
        "trap": "one_country_league",
        "subjects": {"selection_kind": "candidate", "selected": ["Boca Juniors"]},
        "accepted_subject_sets": (("Boca Juniors",),),
        "event_date": {"mode": "no_single_day", "value": None},
        "geography": "country:AR",
        "typical_stakes": (2, 3),
        "typical_breadth": (2, 3),
        "rule_sentence": (
            "Pick the team (Boca Juniors) only — a country that only says where a league or team is based goes under Where, not Names."
        ),
        "explanation": (
            "Pick Boca Juniors only — Argentina only says where the league is based, so put it under Where -> One country (Argentina, AR), not Names; choose No single day for the 2026 season."
        ),
    },
)
PRACTICE_CARD_IDS: tuple[int, ...] = tuple(int(c["market_id"]) for c in PRACTICE_ROUND_CARDS)
PRACTICE_CARD_BY_ID: dict[int, dict[str, Any]] = {int(c["market_id"]): c for c in PRACTICE_ROUND_CARDS}

SHARED_100_SEED_PREFIX = "cu-shared-100-v1:"
SHARED_100_TARGET = 100
SHARED_100_READER_WEIGHTED_TARGET = 67

_BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_PATHS: dict[str, Path] = {
    "sealed": _BACKEND_DIR / "data" / "evals" / "cu_sealed_300_v1.json",
    "dev": _BACKEND_DIR / "data" / "evals" / "cu_dev_200_v1.json",
}
DEFAULT_REPEATABILITY_PATH = _BACKEND_DIR / "data" / "evals" / "cu_dev_shared_100_ids_v1.json"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CANONICAL_WINDOW_DATE_RE = re.compile(r"^(?:\d{4}-\d{2}-\d{2}|\d{4}-\d{2}|\d{4}|--\d{2}-\d{2})$")
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
_COUNTRY_CODE_RE = re.compile(r"^country:([A-Za-z]{2})$")
_BARE_ALPHA2_RE = re.compile(r"^[A-Za-z]{2}$")
_CURRENCY_SIGNS_CLASS = "".join(re.escape(c) for c in _CURRENCY_SIGNS)
_LEADING_CURRENCY_VALUE_RE = re.compile(
    rf"^\s*([+\-−]?)\s*([{_CURRENCY_SIGNS_CLASS}])\s*(.+?)\s*$"
)

# Canonical ISO 3166-1 alpha-2 codes + English names (excluding custom alias helpers below).
ISO_COUNTRY_NAMES: dict[str, str] = {
    "AF": "Afghanistan", "AL": "Albania", "DZ": "Algeria", "AD": "Andorra", "AO": "Angola",
    "AG": "Antigua and Barbuda", "AR": "Argentina", "AM": "Armenia", "AU": "Australia",
    "AT": "Austria", "AZ": "Azerbaijan", "BS": "Bahamas", "BH": "Bahrain", "BD": "Bangladesh",
    "BB": "Barbados", "BY": "Belarus", "BE": "Belgium", "BZ": "Belize", "BJ": "Benin",
    "BT": "Bhutan", "BO": "Bolivia", "BA": "Bosnia and Herzegovina", "BW": "Botswana",
    "BR": "Brazil", "BN": "Brunei", "BG": "Bulgaria", "BF": "Burkina Faso", "BI": "Burundi",
    "CV": "Cabo Verde", "KH": "Cambodia", "CM": "Cameroon", "CA": "Canada",
    "CF": "Central African Republic", "TD": "Chad", "CL": "Chile", "CN": "China",
    "CO": "Colombia", "KM": "Comoros", "CG": "Congo", "CD": "DR Congo", "CR": "Costa Rica",
    "CI": "Cote d'Ivoire", "HR": "Croatia", "CU": "Cuba", "CY": "Cyprus",
    "CZ": "Czech Republic", "DK": "Denmark", "DJ": "Djibouti", "DM": "Dominica",
    "DO": "Dominican Republic", "EC": "Ecuador", "EG": "Egypt", "SV": "El Salvador",
    "GQ": "Equatorial Guinea", "ER": "Eritrea", "EE": "Estonia", "SZ": "Eswatini",
    "ET": "Ethiopia", "FJ": "Fiji", "FI": "Finland", "FR": "France", "GA": "Gabon",
    "GM": "Gambia", "GE": "Georgia", "DE": "Germany", "GH": "Ghana", "GR": "Greece",
    "GD": "Grenada", "GT": "Guatemala", "GN": "Guinea", "GW": "Guinea-Bissau",
    "GY": "Guyana", "HT": "Haiti", "HN": "Honduras", "HK": "Hong Kong", "HU": "Hungary",
    "IS": "Iceland", "IN": "India", "ID": "Indonesia", "IR": "Iran", "IQ": "Iraq",
    "IE": "Ireland", "IL": "Israel", "IT": "Italy", "JM": "Jamaica", "JP": "Japan",
    "JO": "Jordan", "KZ": "Kazakhstan", "KE": "Kenya", "KI": "Kiribati",
    "KP": "North Korea", "KR": "South Korea", "XK": "Kosovo", "KW": "Kuwait",
    "KG": "Kyrgyzstan", "LA": "Laos", "LV": "Latvia", "LB": "Lebanon", "LS": "Lesotho",
    "LR": "Liberia", "LY": "Libya", "LI": "Liechtenstein", "LT": "Lithuania",
    "LU": "Luxembourg", "MO": "Macao", "MG": "Madagascar", "MW": "Malawi",
    "MY": "Malaysia", "MV": "Maldives", "ML": "Mali", "MT": "Malta",
    "MH": "Marshall Islands", "MR": "Mauritania", "MU": "Mauritius", "MX": "Mexico",
    "FM": "Micronesia", "MD": "Moldova", "MC": "Monaco", "MN": "Mongolia",
    "ME": "Montenegro", "MA": "Morocco", "MZ": "Mozambique", "MM": "Myanmar",
    "NA": "Namibia", "NR": "Nauru", "NP": "Nepal", "NL": "Netherlands",
    "NZ": "New Zealand", "NI": "Nicaragua", "NE": "Niger", "NG": "Nigeria",
    "MK": "North Macedonia", "NO": "Norway", "OM": "Oman", "PK": "Pakistan", "PW": "Palau",
    "PS": "Palestine", "PA": "Panama", "PG": "Papua New Guinea", "PY": "Paraguay",
    "PE": "Peru", "PH": "Philippines", "PL": "Poland", "PT": "Portugal", "PR": "Puerto Rico",
    "QA": "Qatar", "RO": "Romania", "RU": "Russia", "RW": "Rwanda",
    "KN": "Saint Kitts and Nevis", "LC": "Saint Lucia",
    "VC": "Saint Vincent and the Grenadines", "WS": "Samoa", "SM": "San Marino",
    "ST": "Sao Tome and Principe", "SA": "Saudi Arabia", "SN": "Senegal", "RS": "Serbia",
    "SC": "Seychelles", "SL": "Sierra Leone", "SG": "Singapore", "SK": "Slovakia",
    "SI": "Slovenia", "SB": "Solomon Islands", "SO": "Somalia", "ZA": "South Africa",
    "SS": "South Sudan", "ES": "Spain", "LK": "Sri Lanka", "SD": "Sudan",
    "SR": "Suriname", "SE": "Sweden", "CH": "Switzerland", "SY": "Syria",
    "TW": "Taiwan", "TJ": "Tajikistan", "TZ": "Tanzania", "TH": "Thailand",
    "TL": "Timor-Leste", "TG": "Togo", "TO": "Tonga", "TT": "Trinidad and Tobago",
    "TN": "Tunisia", "TR": "Turkey", "TM": "Turkmenistan", "TV": "Tuvalu",
    "UG": "Uganda", "UA": "Ukraine", "AE": "United Arab Emirates", "GB": "United Kingdom",
    "US": "United States", "UY": "Uruguay", "UZ": "Uzbekistan", "VU": "Vanuatu",
    "VA": "Vatican City", "VE": "Venezuela", "VN": "Vietnam", "YE": "Yemen",
    "ZM": "Zambia", "ZW": "Zimbabwe",
}
_COUNTRY_NAME_ALIASES: dict[str, str] = {
    **{name.lower(): code for code, name in ISO_COUNTRY_NAMES.items()},
    "uk": "GB",
    "u.k.": "GB",
    "britain": "GB",
    "great britain": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
    "usa": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "america": "US",
    "united states of america": "US",
    "uae": "AE",
    "czechia": "CZ",
    "ivory coast": "CI",
    "côte d'ivoire": "CI",
    "türkiye": "TR",
    "turkiye": "TR",
    "cape verde": "CV",
    "burma": "MM",
    "republic of korea": "KR",
    "democratic republic of the congo": "CD",
    "republic of the congo": "CG",
    "russian federation": "RU",
    "swaziland": "SZ",
    "holy see": "VA",
    "palestinian territories": "PS",
    "macau": "MO",
}

_QUESTION_WORDS = frozenset({
    "will", "who", "what", "when", "where", "which", "how",
    "is", "are", "was", "were", "does", "do", "did",
    "can", "could", "would", "should", "has", "have", "had",
})
_LEADING_CHIP_STRIP = _QUESTION_WORDS | frozenset({
    "the", "a", "an", "any", "another", "next", "before", "after", "by",
    "in", "on", "at", "for", "of", "to", "from", "with", "during",
    "rain", "snow", "snowfall", "highest", "lowest", "temperature", "total",
    "average", "most", "least",
})
_TRAILING_CHIP_STRIP = frozenset({
    "the", "a", "an", "of", "and", "or", "for", "in", "on", "at", "by", "to",
    "vs", "v", "y", "de",
})
_GENERIC_CHIP_WORDS = _QUESTION_WORDS | _LEADING_CHIP_STRIP | _TRAILING_CHIP_STRIP | frozenset({
    "yes", "no", "over", "under", "above", "below", "more", "less",
    "winner", "champion", "first", "last", "new", "all", "other", "none",
    "best", "worst", "top", "artist", "ai", "model", "country", "state",
    "city", "game", "match", "team", "player", "person", "market", "score",
    "price", "rate", "number", "count", "season", "year", "month", "week",
    "day", "time", "military", "action", "open", "close", "high", "low",
    "home", "away", "tie", "draw", "neither", "both", "two", "three",
    "four", "five", "percent", "points", "goals", "wins", "runs", "votes",
    "inc", "corp", "ltd", "llc", "plc",
})
_DATE_ONLY_CHIP_RE = re.compile(
    r"^(?:(?:before|after|by|on|in|until|through|end of|week of)\s+)?"
    r"(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
    r"(?:\s+\d{1,2}(?:st|nd|rd|th)?)?(?:,?\s+\d{4})?"
    r"(?:\s*[-–]\s*(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+)?"
    r"\d{1,2}(?:,?\s+\d{4})?)?"
    r"|q[1-4]\s+\d{4}|\d{4}(?:[-–]\d{2,4})?|(?:mon|tues|wednes|thurs|fri|satur|sun)day)$",
    re.IGNORECASE,
)
_TITLE_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-zÀ-ÖØ-öø-ÿ0-9])(?:[A-ZÀ-Þ][A-Za-zÀ-ÖØ-öø-ÿ0-9&'.-]*"
    r"(?:\s+(?:of|the|and|for|in|on|at|y|de|del|la|el|van|von|al|"
    r"[A-ZÀ-Þ][A-Za-zÀ-ÖØ-öø-ÿ0-9&'.-]*|\d{1,3}(?![\d%$.,])))*)"
)
_TICKER_PAREN_RE = re.compile(r"(?<=[A-Za-z.])\s*\([A-Z]{1,6}\)")
_LOCAL_WEATHER_HOME_PLACE_RE = re.compile(
    r"\b(?:highest|lowest|high|low|mean|average|median)?\s*"
    r"(?:temperature|temp|rain|snow(?:fall)?|precipitation|home\s+value)\s+"
    r"(?:in|at|for)\s+(?:the\s+)?[A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){0,3}(?:\s+area)?\b",
    re.IGNORECASE,
)
_ELECTION_SEAT_OR_PARTY_RE = re.compile(
    r"(?:\b(?:democratic|republican|libertarian|green|independent)\s+party\b"
    r"|\b(?:house|senate|assembly|district|ward|precinct|legislature)\s+[A-Za-z0-9-]+-\d+\b"
    r"|\b(?:state\s+house|state\s+senate|house\s+district|senate\s+district|assembly\s+district|city\s+council)\b"
    r"|^no\s+next\b|^match\s+winner$)",
    re.IGNORECASE,
)
_COMPETITION_STAGE_CHIP_RE = re.compile(
    r"(?:\bplayoffs?\b|\bpostseason\b|\bfinals?\b|\bplay-?in\b)",
    re.IGNORECASE,
)
_ABBREV_END_RE = re.compile(r"(?:^|[.\s])[A-Za-z]\.$")


def frozen_split_exists(
    split: str,
    *,
    dataset_paths: dict[str, Path] | None = None,
) -> bool:
    if split not in VALID_SPLITS:
        raise ValueError(f"Unsupported dataset split: {split!r}")
    paths = dataset_paths or DEFAULT_DATASET_PATHS
    lookup_split = "dev" if split == "practice" else split
    path = paths.get(lookup_split)
    return bool(path and path.exists())


def get_claim_vocabulary() -> dict[str, list[str]]:
    """Return writer claim choices (with 'none_of_these') for the labeling UI."""
    return {
        "measures": sorted(MEASURES),
        "comparators": sorted(COMPARATORS),
        "horizon_kinds": sorted(HORIZON_KINDS),
        "special_options": [NONE_OF_THESE],
    }


def load_practice_markets(
    *,
    dataset_paths: dict[str, Path] | None = None,
) -> list[dict[str, Any]]:
    """Return the ten ordered practice-round cards (dev file plus embedded snapshots)."""
    dev_markets = load_frozen_split("dev", dataset_paths=dataset_paths)
    by_id = {int(m["market_id"]): m for m in dev_markets}
    out: list[dict[str, Any]] = []
    for spec in PRACTICE_ROUND_CARDS:
        mid = int(spec["market_id"])
        if mid in by_id:
            out.append(by_id[mid])
        elif isinstance(spec.get("market_snapshot"), dict):
            out.append(dict(spec["market_snapshot"]))
    return out


def load_frozen_split(
    split: str,
    *,
    dataset_paths: dict[str, Path] | None = None,
) -> list[dict[str, Any]]:
    if split not in VALID_SPLITS:
        raise ValueError(f"Unsupported dataset split: {split!r}")
    if split == "practice":
        return load_practice_markets(dataset_paths=dataset_paths)
    paths = dataset_paths or DEFAULT_DATASET_PATHS
    path = paths.get(split)
    if not path or not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    markets = payload.get("markets")
    return list(markets) if isinstance(markets, list) else []


def load_repeatability_priority_ids(repeatability_path: Path | None = None) -> list[int]:
    path = repeatability_path or DEFAULT_REPEATABILITY_PATH
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        raw_ids = payload
    elif isinstance(payload, dict) and isinstance(payload.get("market_ids"), list):
        raw_ids = payload["market_ids"]
    elif isinstance(payload, dict):
        raw_ids = [
            row.get("market_id")
            for row in (payload.get("comparison", {}).get("changed_markets") or [])
            if isinstance(row, dict)
        ]
    else:
        return []
    out: list[int] = []
    for item in raw_ids:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


def _shared_sort_key(market_id: int) -> str:
    return hashlib.sha256(f"{SHARED_100_SEED_PREFIX}{market_id}".encode("utf-8")).hexdigest()


def select_shared_100_ids(markets: list[dict[str, Any]]) -> list[int]:
    """Deterministically pick the shared 100 markets (67 reader-weighted + 33 spread)."""
    if len(markets) <= SHARED_100_TARGET:
        return [int(m["market_id"]) for m in markets]

    reader = sorted(
        (m for m in markets if m.get("draw_bucket") == "reader_weighted"),
        key=lambda m: _shared_sort_key(int(m["market_id"])),
    )
    other = sorted(
        (m for m in markets if m.get("draw_bucket") != "reader_weighted"),
        key=lambda m: _shared_sort_key(int(m["market_id"])),
    )
    rw_take = reader[:SHARED_100_READER_WEIGHTED_TARGET]
    rem = SHARED_100_TARGET - len(rw_take)
    other_take = other[:rem]
    selected = rw_take + other_take
    if len(selected) < SHARED_100_TARGET:
        used = {int(m["market_id"]) for m in selected}
        leftover = [
            m
            for m in sorted(markets, key=lambda m: _shared_sort_key(int(m["market_id"])))
            if int(m["market_id"]) not in used
        ]
        selected.extend(leftover[: SHARED_100_TARGET - len(selected)])
    selected.sort(key=lambda m: _shared_sort_key(int(m["market_id"])))
    return [int(m["market_id"]) for m in selected]


def order_queue_markets(
    markets: list[dict[str, Any]],
    *,
    split: str,
    scope: str = "shared_100",
    repeatability_priority_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Order labeling queue: practice keeps 1-5 order; dev leads with #13899 changed markets."""
    by_id = {int(m["market_id"]): m for m in markets}
    if split == "practice":
        return [by_id[mid] for mid in PRACTICE_CARD_IDS if mid in by_id] or list(markets)
    if split == "dev":
        ordered_ids: list[int] = []
        seen: set[int] = set()
        for mid in repeatability_priority_ids or []:
            if mid in by_id and mid not in seen:
                ordered_ids.append(mid)
                seen.add(mid)
        for m in markets:
            mid = int(m["market_id"])
            if mid not in seen:
                ordered_ids.append(mid)
                seen.add(mid)
        ordered = [by_id[mid] for mid in ordered_ids]
        return ordered[:SHARED_100_TARGET] if scope == "shared_100" else ordered

    shared_ids = select_shared_100_ids(markets)
    if scope == "shared_100":
        return [by_id[mid] for mid in shared_ids if mid in by_id]
    shared_set = set(shared_ids)
    rest = [m for m in markets if int(m["market_id"]) not in shared_set]
    return [by_id[mid] for mid in shared_ids if mid in by_id] + rest


def _clean_subject_chip(raw: str) -> str | None:
    """Strip leading question/filler words, dates, and generic phrases from one candidate."""
    s = " ".join(raw.split()).strip(" ,:;?\"'()")
    if s.endswith(".") and not _ABBREV_END_RE.search(s):
        s = s.rstrip(".")
    tokens = s.split()
    while tokens and tokens[0].lower().rstrip(".") in _LEADING_CHIP_STRIP:
        tokens.pop(0)
    while tokens and tokens[-1].lower().rstrip(".") in _TRAILING_CHIP_STRIP:
        tokens.pop()
    s = " ".join(tokens).strip(" ,:;?\"'()")
    if s.endswith(".") and not _ABBREV_END_RE.search(s):
        s = s.rstrip(".")
    if not s or len(s) < 2 or len(s) > 80:
        return None
    if s[0].isdigit():
        return None
    if _DATE_ONLY_CHIP_RE.match(s):
        return None
    if _ELECTION_SEAT_OR_PARTY_RE.search(s):
        return None
    norm_tokens = [re.sub(r"[^a-z0-9]", "", t.lower()) for t in s.split()]
    norm_tokens = [t for t in norm_tokens if t]
    if not norm_tokens or all(t in _GENERIC_CHIP_WORDS for t in norm_tokens):
        return None
    return s


def extract_subject_candidates(market: dict[str, Any]) -> list[str]:
    """Blind candidate extraction strictly from the market title (never outcomes or LLM output)."""
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        cleaned = _clean_subject_chip(raw)
        if not cleaned:
            return
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            candidates.append(cleaned)

    title = str(market.get("title") or "")
    # Remove parenthesized stock tickers (`Amazon (AMZN)` -> `Amazon`), local weather/home-value
    # places (`temperature in Denver`, `home value in Denver Metro`), and explicit dates.
    dateless_title = _TITLE_DATES.sub(" ", title)
    dateless_title = _TICKER_PAREN_RE.sub("", dateless_title)
    dateless_title = _LOCAL_WEATHER_HOME_PLACE_RE.sub(" ", dateless_title)
    for match in _TITLE_CANDIDATE_RE.findall(dateless_title):
        _add(match)

    if any(not _COMPETITION_STAGE_CHIP_RE.search(c) for c in candidates):
        candidates = [c for c in candidates if not _COMPETITION_STAGE_CHIP_RE.search(c)]
    return candidates[:12]


_UNIT_MULTIPLIER = {"k": 1_000.0, "m": 1_000_000.0, "b": 1_000_000_000.0}


def _scaled_float(num_raw: str, suffix: str | None) -> float:
    val = float(num_raw.replace(",", ""))
    if suffix:
        val *= _UNIT_MULTIPLIER.get(suffix.lower(), 1.0)
    return val


def _numeric_outcome_sort_key(label: str) -> tuple[int, float, float] | None:
    text = " ".join((label or "").strip().split())
    if not text:
        return None
    low = text.lower()
    if any(word in low for word in ("yes", "no", "draw", "tie", "party", "minister", "spread", "o/u")):
        return None
    clean = re.sub(r"[°$£€¥₹₩%]", " ", text).replace("−", "-")
    clean_low = clean.lower()

    # Exact lower tail ("41°F or below", "Under 10", "<$458K", "35 or fewer")
    if re.search(r"\b(?:or\s+below|or\s+fewer|or\s+less|below|under)\b", clean_low) or text.lstrip().startswith("<"):
        nums = re.findall(r"(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*([kmb])?", clean_low)
        if len(nums) == 1:
            n = _scaled_float(nums[0][0], nums[0][1])
            return (-1, n, n)

    # Exact upper tail ("60°F or higher", "Above 249", "Above 13000", "200 or more", "$482K+")
    if (
        re.search(r"\b(?:or\s+higher|or\s+more|above|over|more\s+than|at\s+least)\b", clean_low)
        or text.rstrip().endswith("+")
    ):
        nums = re.findall(r"(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*([kmb])?", clean_low)
        if len(nums) == 1:
            n = _scaled_float(nums[0][0], nums[0][1])
            return (1, n, n)

    # Before / By YYYY deadlines ("Before 2027" .. "Before 2030")
    m_before = re.match(r"^(?:before|by|through|after)\s+(\d{4})$", clean_low)
    if m_before:
        yr = float(m_before.group(1))
        return (0, yr, yr)

    # Range ("48-49", "3 to 9", "$458K - $463K", "10 to 24")
    m_range = re.match(
        r"^\s*(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*([kmb])?f?\s*(?:-|–|to)\s*(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*([kmb])?f?\s*$",
        clean_low,
    )
    if m_range:
        lo = _scaled_float(m_range.group(1), m_range.group(2))
        hi = _scaled_float(m_range.group(3), m_range.group(4))
        return (0, lo, hi)

    # Single bare count/integer ("0", "1", "2")
    m_single = re.match(r"^\s*(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*([kmb])?\s*$", clean_low)
    if m_single:
        n = _scaled_float(m_single.group(1), m_single.group(2))
        return (0, n, n)

    return None


def sort_outcomes_for_display(outcomes: list[Any]) -> list[Any]:
    """Naturally order numeric bucket/threshold/year options ascending without altering named lists."""
    if len(outcomes) <= 1:
        return list(outcomes)
    keyed: list[tuple[tuple[int, float, float], int, Any]] = []
    for idx, item in enumerate(outcomes):
        label = item.get("name") if isinstance(item, dict) else str(item or "")
        sort_key = _numeric_outcome_sort_key(str(label or ""))
        if sort_key is None:
            return list(outcomes)
        keyed.append((sort_key, idx, item))
    keyed.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in keyed]


def normalize_subjects_answer(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("subjects_answer must be an object")
    mode = str(raw.get("selection_kind") or "").strip().lower()
    if mode not in VALID_SUBJECT_MODES:
        raise ValueError(f"subjects_answer.selection_kind must be one of {VALID_SUBJECT_MODES}")
    selected_raw = raw.get("selected") or []
    if not isinstance(selected_raw, list):
        raise ValueError("subjects_answer.selected must be a list")
    selected = sorted({" ".join(str(x).split()).strip() for x in selected_raw if str(x).strip()})
    if mode in {"candidate", "custom"} and not selected:
        raise ValueError(f"subjects_answer.selected is required when selection_kind={mode!r}")
    if mode in {"none_of_these", "not_sure"}:
        selected = []
    return {"selection_kind": mode, "selected": selected}


def normalize_geography_answer(raw: Any) -> str | None:
    if raw is None:
        return None
    text = " ".join(str(raw).split()).strip()
    if not text:
        return None
    low = text.lower()
    if low in {"us", "global", "local"}:
        return low
    m = _COUNTRY_CODE_RE.match(text)
    if m:
        code = m.group(1).upper()
        if code == "US":
            return "us"
        if code not in ISO_COUNTRY_NAMES:
            raise ValueError(f"Unsupported ISO country code: country:{code}")
        return f"country:{code}"
    if _BARE_ALPHA2_RE.match(text):
        code = text.upper()
        if code == "US":
            return "us"
        if code in ISO_COUNTRY_NAMES:
            return f"country:{code}"
    if low in _COUNTRY_NAME_ALIASES:
        code = _COUNTRY_NAME_ALIASES[low]
        return "us" if code == "US" else f"country:{code}"
    raise ValueError(
        "geography_answer must be 'us', 'global', 'local', or a valid country code/name"
    )


def _normalize_vocab_slot(raw: Any, slot: str) -> str | None:
    if raw is None:
        return None
    text = " ".join(str(raw).split()).strip()
    if not text:
        return None
    if text.lower().replace(" ", "_") == NONE_OF_THESE:
        return NONE_OF_THESE
    if slot == "measure":
        norm = normalize_measure(text)
        if not norm:
            raise ValueError(f"claim_frame.measure {text!r} must be a known measure or 'none_of_these'")
        return norm
    if slot == "comparator":
        norm = normalize_comparator(text)
        if not norm:
            raise ValueError(f"claim_frame.comparator {text!r} must be a known comparator or 'none_of_these'")
        return norm
    if slot == "horizon_kind":
        norm = normalize_horizon_kind(text)
        if not norm:
            raise ValueError(f"claim_frame.horizon_kind {text!r} must be a known deadline kind or 'none_of_these'")
        return norm
    return text


def _split_value_and_unit(raw_val: str | None, raw_unit: str | None) -> tuple[str | None, str | None]:
    """Extract currency/percent sign from value when typed inline (e.g. '$100,000' -> '100,000', '$')."""
    if raw_val is None:
        return None, raw_unit
    val_text = raw_val
    unit_text = raw_unit

    m_cur = _LEADING_CURRENCY_VALUE_RE.match(val_text)
    if m_cur:
        sign, cur, rest = m_cur.group(1), m_cur.group(2), m_cur.group(3)
        candidate = f"{sign}{rest}".strip()
        cleaned_num = normalize_value(candidate)
        if cleaned_num is not None:
            val_text = cleaned_num
            if not unit_text:
                unit_text = cur
            return val_text, unit_text

    if val_text.endswith("%"):
        cleaned_num = normalize_value(val_text[:-1].strip())
        if cleaned_num is not None:
            val_text = cleaned_num
            if not unit_text:
                unit_text = "%"
            return val_text, unit_text

    cleaned_num = normalize_value(val_text)
    return (cleaned_num if cleaned_num is not None else val_text), unit_text


def _infer_currency_unit_from_title(value: str | None, title: str | None) -> str | None:
    """When unit was left blank, recover leading currency symbol directly before `value` in title."""
    if not value or not title:
        return None
    escaped = re.escape(value)
    pattern = re.compile(
        r"(?<![0-9A-Za-z.])(?<!\d-)(?<![+\-−])(?<!\d,)"
        + escaped
        + r"(?![0-9A-Za-z])(?!\.\d)(?!,\d{3}(?:\D|$))",
        re.IGNORECASE,
    )
    candidates = [title]
    stripped = _THOUSANDS_COMMA_RE.sub("", title)
    if stripped != title:
        candidates.append(stripped)
    found: set[str] = set()
    for text in candidates:
        for match in pattern.finditer(text):
            before = text[: match.start()].rstrip()
            if before and before[-1] in _CURRENCY_SIGNS:
                found.add(before[-1])
    return next(iter(found)) if len(found) == 1 else None


def _clean_window_date(raw_wd: str | None, title: str | None) -> str | None:
    if not raw_wd:
        return None
    if _CANONICAL_WINDOW_DATE_RE.match(raw_wd):
        return raw_wd
    if title:
        cleaned = _normalize_window_date(raw_wd, title)
        if cleaned:
            return cleaned
    cleaned_self = _normalize_window_date(raw_wd, raw_wd)
    return cleaned_self or raw_wd


def normalize_claim_frame(raw: Any, *, title: str | None = None) -> dict[str, Any] | None:
    """Validate and normalize one claim frame, keeping raw typed text alongside cleaned slots."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("claim_frame must be an object or null")

    existing_raw = raw.get("raw") if isinstance(raw.get("raw"), dict) else None
    raw_slots: dict[str, str | None] = {}
    any_set = False
    for slot in CLAIM_SLOTS:
        src_val = existing_raw.get(slot) if existing_raw and slot in existing_raw else raw.get(slot)
        if src_val is None:
            s = None
        else:
            trimmed = " ".join(str(src_val).split()).strip()
            s = trimmed or None
        raw_slots[slot] = s
        if s is not None:
            any_set = True

    if not any_set:
        return None

    measure = _normalize_vocab_slot(raw_slots["measure"], "measure")
    comparator = _normalize_vocab_slot(raw_slots["comparator"], "comparator")
    horizon_kind = _normalize_vocab_slot(raw_slots["horizon_kind"], "horizon_kind")

    clean_value, clean_unit = _split_value_and_unit(raw_slots["value"], raw_slots["unit"])
    if clean_value and not clean_unit and title:
        inferred = _infer_currency_unit_from_title(clean_value, title)
        if inferred:
            clean_unit = inferred
    clean_window_date = _clean_window_date(raw_slots["window_date"], title)

    return {
        "measure": measure,
        "comparator": comparator,
        "value": clean_value,
        "unit": clean_unit,
        "horizon_kind": horizon_kind,
        "window_date": clean_window_date,
        "raw": raw_slots,
    }


def extract_review_metadata(claim_frame: Any) -> dict[str, Any]:
    """Read `_review` metadata stored safely inside `claim_frame` without migrating."""
    if not isinstance(claim_frame, dict):
        return {
            "flagged_unsure": False,
            "first_submission": None,
            "revision_count": 0,
            "changed_fields": [],
            "revised_at": None,
        }
    raw_rev = claim_frame.get(REVIEW_METADATA_KEY)
    if not isinstance(raw_rev, dict):
        return {
            "flagged_unsure": False,
            "first_submission": None,
            "revision_count": 0,
            "changed_fields": [],
            "revised_at": None,
        }
    changed = raw_rev.get("changed_fields")
    return {
        "flagged_unsure": bool(raw_rev.get("flagged_unsure")),
        "first_submission": raw_rev.get("first_submission") if isinstance(raw_rev.get("first_submission"), dict) else None,
        "revision_count": int(raw_rev.get("revision_count") or 0),
        "changed_fields": [str(f) for f in changed if isinstance(f, str)] if isinstance(changed, list) else [],
        "revised_at": str(raw_rev["revised_at"]) if raw_rev.get("revised_at") else None,
    }


def merge_review_into_claim_frame(
    clean_frame: dict[str, Any] | None,
    review_meta: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Attach `_review` revision/flag metadata to `claim_frame` without leaking into CLAIM_SLOTS."""
    base = dict(clean_frame) if isinstance(clean_frame, dict) else {}
    if not isinstance(review_meta, dict):
        return base or None
    base[REVIEW_METADATA_KEY] = review_meta
    return base


def _snapshot_answers(row: dict[str, Any], *, saved_at: str | None = None) -> dict[str, Any]:
    return {
        "subjects_answer": row.get("subjects_answer"),
        "event_date_answer": row.get("event_date_answer"),
        "no_single_day": bool(row.get("no_single_day")),
        "geography_answer": row.get("geography_answer"),
        "stakes": row.get("stakes"),
        "breadth": row.get("breadth"),
        "evidence_note": row.get("evidence_note"),
        "flagged_unsure": bool(row.get("flagged_unsure")),
        "saved_at": saved_at,
    }


def compute_changed_fields(
    first_sub: dict[str, Any],
    current_sub: dict[str, Any],
    *,
    market_title: str | None = None,
) -> list[str]:
    """Return field names whose answer changed between the first save and a revision.

    This compares one person with themselves, so the exact cleaned answers must be
    equal. The looser name rule two people are compared by would hide an edit that
    drops a party or swaps a long name for a shared word.
    """
    changed: list[str] = []
    for field in FACT_FIELDS:
        if _canonical_fact_value(first_sub, field, market_title=market_title) != _canonical_fact_value(
            current_sub, field, market_title=market_title
        ):
            changed.append(field)
    for field in TASTE_FIELDS:
        if first_sub.get(field) != current_sub.get(field):
            changed.append(field)
    return changed


def validate_label_submission(
    payload: dict[str, Any],
    *,
    existing_market_rows: list[dict[str, Any]] | None = None,
    market_title: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize one CU fact-labeling or tiebreak submission."""
    split = str(payload.get("dataset_split") or "").strip().lower()
    if split not in VALID_SPLITS:
        raise ValueError(f"Invalid dataset_split {split!r}")

    role = str(payload.get("role") or "").strip().lower()
    if role not in VALID_ROLES:
        raise ValueError(f"Invalid role {role!r}")

    rater = " ".join(str(payload.get("rater") or "").split()).strip()
    if not rater or len(rater) > 64:
        raise ValueError("rater must be a non-empty typed name (<= 64 chars)")

    try:
        market_id = int(payload.get("market_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("market_id must be an integer") from exc

    no_single_day = bool(payload.get("no_single_day", False))
    event_date_raw = payload.get("event_date_answer")
    event_date_token = str(event_date_raw).strip() if event_date_raw is not None else ""
    event_date_low = event_date_token.lower()
    if no_single_day and event_date_low in {EVENT_DATE_CANNOT_TELL, EVENT_DATE_UNKNOWN}:
        raise ValueError("Cannot choose both 'No single day' and a special event_date mode")

    event_date: str | None
    if no_single_day:
        event_date = None
    elif event_date_low == EVENT_DATE_CANNOT_TELL:
        event_date = EVENT_DATE_CANNOT_TELL
    elif event_date_low == EVENT_DATE_UNKNOWN:
        event_date = EVENT_DATE_UNKNOWN
    elif not event_date_token:
        raise ValueError(
            "event_date_answer is required (calendar day, 'No single day', 'Cannot tell', or 'date_unknown')"
        )
    else:
        event_date = event_date_token
        if not _DATE_RE.match(event_date):
            raise ValueError("event_date_answer must be YYYY-MM-DD when provided")

    structure_raw = payload.get("structure_answer")
    if structure_raw is None or (isinstance(structure_raw, str) and not structure_raw.strip()):
        structure: str | None = None
    else:
        structure = str(structure_raw).strip().lower()
        if structure not in VALID_STRUCTURES:
            raise ValueError(f"structure_answer must be one of {VALID_STRUCTURES}")

    subjects = normalize_subjects_answer(payload.get("subjects_answer"))
    geography = normalize_geography_answer(payload.get("geography_answer"))
    if not geography:
        raise ValueError("geography_answer is required (us, global, local, or a country)")
    claim_frame = normalize_claim_frame(payload.get("claim_frame"), title=market_title)

    evidence_note_raw = payload.get("evidence_note")
    evidence_note = str(evidence_note_raw).strip() if evidence_note_raw is not None else None
    if evidence_note == "":
        evidence_note = None

    flagged_unsure = bool(payload.get("flagged_unsure", False))
    stakes = payload.get("stakes")
    breadth = payload.get("breadth")

    if role == "tiebreak":
        # Standing #13900 rule: taste is NEVER tie-broken (goes to Alex).
        if stakes is not None or breadth is not None:
            raise ValueError("stakes and breadth cannot be submitted in tiebreak mode")
        if not evidence_note:
            raise ValueError("evidence_note explaining written evidence is required for tiebreak")
        if existing_market_rows is not None:
            pair = _extract_distinct_rater_pair(existing_market_rows, split=split)
            if pair is None:
                raise ValueError("Tiebreak requires both helpers to finish first")
            if not fact_disagreements(pair[0], pair[1], market_title=market_title):
                raise ValueError("Tiebreak only applies when both helpers disagree on a fact field")
    else:
        for name, val in (("stakes", stakes), ("breadth", breadth)):
            if not isinstance(val, int) or isinstance(val, bool) or val < 1 or val > 5:
                raise ValueError(f"{name} must be an integer from 1 to 5")

    return {
        "dataset_split": split,
        "market_id": market_id,
        "rater": rater,
        "role": role,
        "subjects_answer": subjects,
        "event_date_answer": event_date,
        "no_single_day": no_single_day if event_date is None else False,
        "geography_answer": geography,
        "structure_answer": structure,
        "claim_frame": claim_frame,
        "stakes": None if role == "tiebreak" else int(stakes),
        "breadth": None if role == "tiebreak" else int(breadth),
        "evidence_note": evidence_note,
        "flagged_unsure": flagged_unsure,
    }


def _subject_tokens(name: str) -> tuple[str, ...]:
    cleaned = re.sub(r"['’]", "", name.strip().lower())
    cleaned = re.sub(r"[^\w]+", " ", cleaned).replace("_", " ")
    return tuple(tok for tok in cleaned.split() if tok)


def _contains_token_subsequence(seq: tuple[str, ...], sub: tuple[str, ...]) -> bool:
    if not sub or len(sub) > len(seq):
        return False
    return any(seq[idx : idx + len(sub)] == sub for idx in range(len(seq) - len(sub) + 1))


def _subjects_match(name_a: str, name_b: str) -> bool:
    """True when either name holds the other as whole words in a row ("Otters", "Northfield Otters").

    cu_eval_scorecard imports this and the pairing below, so the labeling page and
    the scorecard keep one rule.
    """
    ta = _subject_tokens(name_a)
    tb = _subject_tokens(name_b)
    if not ta or not tb:
        return False
    return _contains_token_subsequence(ta, tb) or _contains_token_subsequence(tb, ta)


# One suggestion or one typed name can hold two parties ("Avaland and Bexland").
_PARTY_JOINER_RE = re.compile(r"\s+(?:and|&|at|vs?\.?|versus)\s+", re.IGNORECASE)


def named_parties(names: Iterable[Any]) -> list[str]:
    """The separate parties an answer names, each listed once.

    A country whose own name has an "and" in it (Trinidad and Tobago) stays whole.
    """
    parties: dict[tuple[str, ...], str] = {}
    for raw in names:
        name = " ".join(str(raw or "").split())
        whole = name.lower() in _COUNTRY_NAME_ALIASES
        for piece in [name] if whole else _PARTY_JOINER_RE.split(name):
            tokens = _subject_tokens(piece)
            if tokens:
                parties.setdefault(tokens, piece)
    return list(parties.values())


def count_paired_names(names_a: list[str], names_b: list[str]) -> int:
    """The most names that can be paired off when each name is used only once (#13900)."""
    partner_of: dict[int, int] = {}

    def _place(idx: int, tried: set[int]) -> bool:
        for other, name in enumerate(names_b):
            if other in tried or not _subjects_match(names_a[idx], name):
                continue
            tried.add(other)
            # Take a free name, or one whose partner can move to another.
            if other not in partner_of or _place(partner_of[other], tried):
                partner_of[other] = idx
                return True
        return False

    return sum(1 for idx in range(len(names_a)) if _place(idx, set()))


def _names_pair_one_to_one(names_a: Iterable[Any], names_b: Iterable[Any]) -> bool:
    """Both answers name the same number of parties and every one has its own partner."""
    parties_a = named_parties(names_a)
    parties_b = named_parties(names_b)
    return len(parties_a) == len(parties_b) == count_paired_names(parties_a, parties_b)


def _cleaned_claim_for_compare(
    frame: Any,
    *,
    market_title: str | None = None,
) -> dict[str, str | None] | None:
    if not isinstance(frame, dict):
        return None
    norm = normalize_claim_frame(frame, title=market_title)
    if not norm:
        return None
    return {slot: norm.get(slot) for slot in CLAIM_SLOTS}


def _canonical_fact_value(
    row: dict[str, Any],
    field: str,
    *,
    market_title: str | None = None,
) -> Any:
    if field == "subjects":
        subj = row.get("subjects_answer") or {}
        mode = str(subj.get("selection_kind") or "").strip().lower()
        if mode in {"none_of_these", "not_sure"}:
            return (mode, ())
        names = tuple(sorted(_subject_tokens(str(x)) for x in (subj.get("selected") or []) if str(x).strip()))
        return ("named", names)
    if field == "event_date":
        if row.get("no_single_day"):
            return ("no_single_day", None)
        val = row.get("event_date_answer")
        low = str(val or "").strip().lower()
        if low == EVENT_DATE_CANNOT_TELL:
            return (EVENT_DATE_CANNOT_TELL, None)
        if low == EVENT_DATE_UNKNOWN:
            return (EVENT_DATE_UNKNOWN, None)
        return ("date", str(val).strip() if val else None)
    if field == "geography":
        val = row.get("geography_answer")
        if not val:
            return None
        try:
            norm = normalize_geography_answer(val)
            return norm.lower() if norm else None
        except ValueError:
            return str(val).strip().lower()
    if field == "structure":
        val = row.get("structure_answer")
        return str(val).strip().lower() if val else None
    if field == "claim_frame":
        cleaned = _cleaned_claim_for_compare(row.get("claim_frame"), market_title=market_title) or {}
        pairs = []
        for slot in CLAIM_SLOTS:
            v = cleaned.get(slot)
            if v is None:
                pairs.append((slot, None))
            else:
                low = str(v).strip().lower()
                if slot == "value":
                    low = _THOUSANDS_COMMA_RE.sub("", low)
                pairs.append((slot, low))
        return tuple(pairs)
    raise ValueError(f"Unknown fact field: {field!r}")


def _fact_fields_agree(
    row_a: dict[str, Any],
    row_b: dict[str, Any],
    field: str,
    *,
    market_title: str | None = None,
) -> bool:
    if field == "subjects":
        subj_a = row_a.get("subjects_answer") or {}
        subj_b = row_b.get("subjects_answer") or {}
        mode_a = str(subj_a.get("selection_kind") or "").strip().lower()
        mode_b = str(subj_b.get("selection_kind") or "").strip().lower()
        if mode_a in {"none_of_these", "not_sure"} or mode_b in {"none_of_these", "not_sure"}:
            return mode_a == mode_b
        return _names_pair_one_to_one(subj_a.get("selected") or [], subj_b.get("selected") or [])
    return _canonical_fact_value(row_a, field, market_title=market_title) == _canonical_fact_value(
        row_b, field, market_title=market_title
    )


def fact_disagreements(
    row_a: dict[str, Any],
    row_b: dict[str, Any],
    *,
    market_title: str | None = None,
) -> list[str]:
    """Return list of fact fields where two submissions differ."""
    return [
        field
        for field in FACT_FIELDS
        if not _fact_fields_agree(row_a, row_b, field, market_title=market_title)
    ]


def _sorted_distinct_helpers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return distinct `helper` submissions ordered deterministically by normalized rater name."""
    helpers = [r for r in rows if str(r.get("role") or "").strip().lower() == "helper"]
    by_rater: dict[str, dict[str, Any]] = {}
    for r in sorted(
        helpers,
        key=lambda row: (
            " ".join(str(row.get("rater") or "").split()).strip().lower(),
            str(row.get("rater") or ""),
            str(row.get("updated_at") or ""),
            str(row.get("id") or ""),
        ),
    ):
        key = " ".join(str(r.get("rater") or "").split()).strip().lower()
        if key and key not in by_rater:
            by_rater[key] = r
    return [by_rater[k] for k in sorted(by_rater.keys())]


def _extract_helper_pair(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Pick two distinct `helper` submissions deterministically (Ruling 486: B)."""
    helpers = _sorted_distinct_helpers(rows)
    if len(helpers) >= 2:
        return (helpers[0], helpers[1])
    return None


def _is_helper_protocol(rows: list[dict[str, Any]], *, split: str | None = None) -> bool:
    """True on `sealed` (Ruling 486: B) or whenever `role == 'helper'` is used.

    On the sealed set, owner `primary` rows never supply fact answers, whether or not
    any helper has saved a card yet.
    """
    if split == "sealed":
        return True
    return any(str(r.get("role") or "").strip().lower() == "helper" for r in rows)


def _extract_distinct_rater_pair(
    rows: list[dict[str, Any]],
    *,
    split: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Pick the blind two-rater fact pair for one market.

    Under Ruling 486: B, whenever `role == 'helper'` rows exist, only two distinct
    helpers form the pair; the owner's `primary` pass never pairs into fact agreement.
    Without helpers (legacy dev/unit fixtures), pair `primary` and `second`.
    """
    if _is_helper_protocol(rows, split=split):
        return _extract_helper_pair(rows)

    primary = [r for r in rows if r.get("role") == "primary"]
    second = [r for r in rows if r.get("role") == "second"]
    if primary and second:
        for a in primary:
            for b in second:
                if str(a.get("rater") or "").strip().lower() != str(b.get("rater") or "").strip().lower():
                    return (a, b)
    non_tb = [r for r in rows if r.get("role") in {"primary", "second"}]
    by_rater: dict[str, dict[str, Any]] = {}
    for r in non_tb:
        key = str(r.get("rater") or "").strip().lower()
        if key and key not in by_rater:
            by_rater[key] = r
    if len(by_rater) >= 2:
        vals = list(by_rater.values())
        return (vals[0], vals[1])
    return None


def _strip_taste(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "rater": row.get("rater"),
        "role": row.get("role"),
        "subjects_answer": row.get("subjects_answer"),
        "event_date_answer": row.get("event_date_answer"),
        "no_single_day": bool(row.get("no_single_day")),
        "geography_answer": row.get("geography_answer"),
        "structure_answer": row.get("structure_answer"),
        "claim_frame": {
            k: v
            for k, v in (row.get("claim_frame") or {}).items()
            if k != REVIEW_METADATA_KEY
        }
        if isinstance(row.get("claim_frame"), dict)
        else row.get("claim_frame"),
        "evidence_note": row.get("evidence_note"),
    }


def visible_labels_for_rater(
    market_rows: list[dict[str, Any]],
    *,
    role: str,
    rater: str,
    split: str | None = None,
) -> dict[str, Any]:
    """Enforce blind visibility on queue items.

    - Helper, primary, and second labelers only ever see their OWN submission
      (if any) plus whether both fact labelers finished this market.
    - Tiebreak raters see both helpers' fact answers (never stakes/breadth) ONLY
      when both helpers finished AND disagree on >= 1 fact field. When an earlier
      owner (`primary`) pass exists alongside helpers (or on `sealed`), it is
      shown ONLY here as `third_opinion` (facts only, Ruling 486: B).
    """
    norm_rater = " ".join(rater.split()).strip().lower()
    if role not in VALID_ROLES:
        own_row = None
    else:
        own_row = next(
            (
                r
                for r in market_rows
                if " ".join(str(r.get("rater") or "").split()).strip().lower() == norm_rater
                and r.get("role") == role
            ),
            None,
        )
    pair = _extract_distinct_rater_pair(market_rows, split=split)
    if role in {"helper", "primary", "second"}:
        return {
            "own_label": own_row,
            "pair_complete": pair is not None,
            "peer_labels": [],
            "third_opinion": None,
            "disagreeing_fact_fields": [],
        }

    if pair is None:
        return {
            "own_label": own_row,
            "pair_complete": False,
            "peer_labels": [],
            "third_opinion": None,
            "disagreeing_fact_fields": [],
        }

    diffs = fact_disagreements(pair[0], pair[1])
    if not diffs:
        return {
            "own_label": own_row,
            "pair_complete": True,
            "peer_labels": [],
            "third_opinion": None,
            "disagreeing_fact_fields": [],
        }

    owner_primary = next((r for r in market_rows if r.get("role") == "primary"), None)
    third_opinion = (
        _strip_taste(owner_primary)
        if owner_primary is not None and _is_helper_protocol(market_rows, split=split)
        else None
    )

    return {
        "own_label": own_row,
        "pair_complete": True,
        "peer_labels": [_strip_taste(pair[0]), _strip_taste(pair[1])],
        "third_opinion": third_opinion,
        "disagreeing_fact_fields": diffs,
    }


def _summarize_field_for_example(row: dict[str, Any], field: str, *, market_title: str | None = None) -> Any:
    if field == "subjects":
        return row.get("subjects_answer")
    if field == "event_date":
        if row.get("no_single_day"):
            return "no_single_day"
        low = str(row.get("event_date_answer") or "").strip().lower()
        if low == EVENT_DATE_CANNOT_TELL:
            return EVENT_DATE_CANNOT_TELL
        if low == EVENT_DATE_UNKNOWN:
            return EVENT_DATE_UNKNOWN
        return row.get("event_date_answer")
    if field == "geography":
        return row.get("geography_answer")
    if field == "structure":
        return row.get("structure_answer")
    if field == "claim_frame":
        return _cleaned_claim_for_compare(row.get("claim_frame"), market_title=market_title)
    return row.get(field)


def _compute_revision_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cards_revised = 0
    answers_changed = 0
    flagged_unsure_count = 0
    by_field: dict[str, int] = {f: 0 for f in (*FACT_FIELDS, *TASTE_FIELDS)}
    by_rater_map: dict[str, dict[str, Any]] = {}

    for row in rows:
        rev = extract_review_metadata(row.get("claim_frame"))
        flagged = bool(row.get("flagged_unsure")) or rev["flagged_unsure"]
        changed_fields = list(row.get("changed_fields") or rev["changed_fields"] or [])
        revision_count = int(row.get("revision_count") or rev["revision_count"] or 0)
        rater = str(row.get("rater") or "")
        role = str(row.get("role") or "")
        rater_key = f"{role}:{' '.join(rater.split()).strip().lower()}"
        bucket = by_rater_map.setdefault(
            rater_key,
            {
                "rater": rater,
                "role": role,
                "total_cards": 0,
                "cards_revised": 0,
                "answers_changed": 0,
                "flagged_unsure_count": 0,
            },
        )
        bucket["total_cards"] += 1
        if flagged:
            flagged_unsure_count += 1
            bucket["flagged_unsure_count"] += 1
        if revision_count > 0 or changed_fields:
            cards_revised += 1
            bucket["cards_revised"] += 1
            delta = len(changed_fields)
            answers_changed += delta
            bucket["answers_changed"] += delta
            for f in changed_fields:
                if f in by_field:
                    by_field[f] += 1

    return {
        "cards_revised": cards_revised,
        "answers_changed": answers_changed,
        "flagged_unsure_count": flagged_unsure_count,
        "by_field": {k: v for k, v in by_field.items() if v > 0},
        "by_rater": sorted(by_rater_map.values(), key=lambda item: (item["role"], item["rater"].lower())),
    }


def compute_cu_fact_agreement(
    rows: list[dict[str, Any]],
    *,
    split: str,
    markets_by_id: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute per-field dual-rater agreement.

    Under Ruling 486: B (whenever `role == 'helper'` exists, or on `sealed` when only
    `primary` + `helper` exist), fact agreement is strictly between two `helper`
    raters while the owner's `primary` pass stands as the taste key and helpers'
    taste answers are reported beside the owner's in `taste_comparison`.
    """
    split_rows = [row for row in rows if row.get("dataset_split") == split]
    helper_mode = _is_helper_protocol(split_rows, split=split)

    by_market: dict[int, list[dict[str, Any]]] = {}
    for row in split_rows:
        by_market.setdefault(int(row["market_id"]), []).append(row)

    paired_markets = 0
    needs_tiebreak = 0
    resolved_tiebreaks = 0
    counts: dict[str, dict[str, int]] = {
        f: {"agreed": 0, "total": 0}
        for f in (*FACT_FIELDS, *TASTE_FIELDS)
    }
    disagreement_examples: dict[str, list[dict[str, Any]]] = {
        f: [] for f in (*FACT_FIELDS, *TASTE_FIELDS)
    }

    owner_taste_rows = 0
    taste_comp_counts: dict[str, dict[str, int]] = {
        f: {"owner_total": 0, "helper_pairs": 0, "within_1_of_owner": 0}
        for f in TASTE_FIELDS
    }
    taste_samples: list[dict[str, Any]] = []
    extra_helper_markets: list[dict[str, Any]] = []
    event_date_disagreement_count = 0
    event_date_unknown_disagreement_count = 0

    for market_id, mrows in sorted(by_market.items()):
        meta = (markets_by_id or {}).get(market_id) or {}
        title = meta.get("title") or meta.get("name")
        owner_row = next((r for r in mrows if r.get("role") == "primary"), None)
        helpers = _sorted_distinct_helpers(mrows)
        if len(helpers) > 2:
            extra_helper_markets.append(
                {
                    "market_id": market_id,
                    "title": title,
                    "helper_names": [r.get("rater") for r in helpers],
                    "paired_helpers": [helpers[0].get("rater"), helpers[1].get("rater")],
                    "extra_helpers": [r.get("rater") for r in helpers[2:]],
                }
            )

        if owner_row is not None:
            has_owner_taste = any(isinstance(owner_row.get(f), int) for f in TASTE_FIELDS)
            if has_owner_taste:
                owner_taste_rows += 1
            for tf in TASTE_FIELDS:
                if isinstance(owner_row.get(tf), int):
                    taste_comp_counts[tf]["owner_total"] += 1

        if helper_mode and owner_row is not None and helpers:
            for h in helpers:
                for tf in TASTE_FIELDS:
                    ov = owner_row.get(tf)
                    hv = h.get(tf)
                    if isinstance(ov, int) and isinstance(hv, int):
                        taste_comp_counts[tf]["helper_pairs"] += 1
                        if abs(ov - hv) <= 1:
                            taste_comp_counts[tf]["within_1_of_owner"] += 1
            if len(taste_samples) < 25:
                taste_samples.append(
                    {
                        "market_id": market_id,
                        "title": title,
                        "owner": {
                            "rater": owner_row.get("rater"),
                            "stakes": owner_row.get("stakes"),
                            "breadth": owner_row.get("breadth"),
                        },
                        "helpers": [
                            {
                                "rater": h.get("rater"),
                                "stakes": h.get("stakes"),
                                "breadth": h.get("breadth"),
                            }
                            for h in helpers
                        ],
                    }
                )

        pair = _extract_distinct_rater_pair(mrows, split=split)
        if pair is None:
            continue
        paired_markets += 1
        a, b = pair
        has_fact_diff = False
        for field in FACT_FIELDS:
            counts[field]["total"] += 1
            if _fact_fields_agree(a, b, field, market_title=title):
                counts[field]["agreed"] += 1
            else:
                has_fact_diff = True
                if field == "event_date":
                    event_date_disagreement_count += 1
                    a_du = (
                        not a.get("no_single_day")
                        and str(a.get("event_date_answer") or "").strip().lower() == EVENT_DATE_UNKNOWN
                    )
                    b_du = (
                        not b.get("no_single_day")
                        and str(b.get("event_date_answer") or "").strip().lower() == EVENT_DATE_UNKNOWN
                    )
                    if a_du != b_du:
                        event_date_unknown_disagreement_count += 1
                if len(disagreement_examples[field]) < 5:
                    disagreement_examples[field].append(
                        {
                            "market_id": market_id,
                            "primary": _summarize_field_for_example(a, field, market_title=title),
                            "second": _summarize_field_for_example(b, field, market_title=title),
                        }
                    )

        for taste_field in TASTE_FIELDS:
            va = a.get(taste_field)
            vb = b.get(taste_field)
            if isinstance(va, int) and isinstance(vb, int):
                counts[taste_field]["total"] += 1
                if abs(va - vb) <= 1:
                    counts[taste_field]["agreed"] += 1
                elif len(disagreement_examples[taste_field]) < 5:
                    disagreement_examples[taste_field].append(
                        {
                            "market_id": market_id,
                            "primary": va,
                            "second": vb,
                        }
                    )

        if has_fact_diff:
            tb = next((r for r in mrows if r.get("role") == "tiebreak"), None)
            if tb is not None:
                resolved_tiebreaks += 1
            else:
                needs_tiebreak += 1

    field_summary: list[dict[str, Any]] = []
    below_80_fields: list[str] = []
    for field in (*FACT_FIELDS, *TASTE_FIELDS):
        c = counts[field]
        total = c["total"]
        rate = round(c["agreed"] / total, 4) if total else None
        # Under 486: B, owner's taste answers stand as the key regardless of helper taste spread.
        is_owner_taste = helper_mode and field in TASTE_FIELDS and owner_taste_rows > 0
        below_80 = (not is_owner_taste) and (rate is not None and rate < 0.80)
        if below_80:
            below_80_fields.append(field)
        field_summary.append(
            {
                "field": field,
                "metric": "within_1" if field in TASTE_FIELDS else "exact",
                "agreed": c["agreed"],
                "total": total,
                "agreement_rate": rate,
                "below_80_pct": below_80,
                "tiebreak_allowed": field not in TASTE_FIELDS,
                "taste_key_source": "owner" if is_owner_taste else "raters",
            }
        )

    taste_comparison = {
        "mode": "two_helpers_facts_owner_taste" if helper_mode else "legacy_dual_rater",
        "owner_taste_cards": owner_taste_rows,
        "fields": [
            {
                "field": tf,
                "owner_answered": taste_comp_counts[tf]["owner_total"],
                "helper_comparisons": taste_comp_counts[tf]["helper_pairs"],
                "within_1_of_owner": taste_comp_counts[tf]["within_1_of_owner"],
                "within_1_rate": (
                    round(taste_comp_counts[tf]["within_1_of_owner"] / taste_comp_counts[tf]["helper_pairs"], 4)
                    if taste_comp_counts[tf]["helper_pairs"]
                    else None
                ),
            }
            for tf in TASTE_FIELDS
        ],
        "samples": taste_samples,
    }

    return {
        "split": split,
        "protocol_mode": "two_helpers_facts_owner_taste" if helper_mode else "legacy_dual_rater",
        "paired_markets": paired_markets,
        "needs_tiebreak": needs_tiebreak,
        "resolved_tiebreaks": resolved_tiebreaks,
        "below_80_fields": below_80_fields,
        "disagreement_examples": {k: v for k, v in disagreement_examples.items() if v},
        "fields": field_summary,
        "taste_comparison": taste_comparison,
        "revision_summary": _compute_revision_summary(split_rows),
        "extra_helper_markets": extra_helper_markets,
        "event_date_disagreements_total": event_date_disagreement_count,
        "event_date_unknown_disagreements": event_date_unknown_disagreement_count,
    }


_FIELD_TO_SCORECARD_KEY: dict[str, str] = {
    "subjects": "entities",
    "event_date": "event_date",
    "geography": "geography",
    "structure": "junk_flags",
    "claim_frame": "frame",
    "stakes": "stakes",
    "breadth": "breadth",
}


def _row_to_scorecard_answers(
    row: dict[str, Any],
    *,
    taste_pair: tuple[dict[str, Any], dict[str, Any]] | None = None,
    taste_single: dict[str, Any] | None = None,
    withheld_fields: set[str] | frozenset[str] = frozenset(),
    market_title: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Convert a DB label row into scorecard answers plus `unlisted_measure` flag."""
    subj = row.get("subjects_answer") or {}
    mode = subj.get("selection_kind")
    selected = subj.get("selected") or []

    structure = row.get("structure_answer")
    has_structure = structure is not None and str(structure).strip() != ""
    junk_flags = [structure] if structure in {"ladder", "dated_bucket"} else []

    raw_claim = row.get("claim_frame")
    claim = _cleaned_claim_for_compare(raw_claim, market_title=market_title) or {}
    unlisted_measure = claim.get("measure") == NONE_OF_THESE

    answers: dict[str, Any] = {
        "geography": row.get("geography_answer"),
    }
    raw_event_date = row.get("event_date_answer")
    event_date_token = str(raw_event_date).strip() if raw_event_date is not None else ""
    event_date_low = event_date_token.lower()
    if row.get("no_single_day"):
        answers["event_date"] = None
    elif event_date_low == EVENT_DATE_CANNOT_TELL:
        # Store "cannot_tell" explicitly in the key so a writer that invents a
        # specific calendar day is scored wrong (rather than omitted), while still
        # tracking the separate cannot_tell_event_date_count summary counter.
        answers["event_date"] = EVENT_DATE_CANNOT_TELL
    elif event_date_low == EVENT_DATE_UNKNOWN:
        # Ruling 485: A — "It has a date, I don't know it": omit from the day score,
        # the same way "Not sure" is left out of the names score.
        pass
    elif event_date_token:
        answers["event_date"] = event_date_token

    if has_structure:
        answers["junk_flags"] = junk_flags
    if raw_claim is not None and not unlisted_measure:
        frame_candidate = {
            "measure": claim.get("measure"),
            "comparator": None if claim.get("comparator") == NONE_OF_THESE else claim.get("comparator"),
            "value": claim.get("value"),
            "unit": claim.get("unit"),
            "horizon_kind": None if claim.get("horizon_kind") == NONE_OF_THESE else claim.get("horizon_kind"),
            "window_date": claim.get("window_date"),
        }
        frame: dict[str, Any] | None = (
            frame_candidate if any(v is not None for v in frame_candidate.values()) else None
        )
        answers["frame"] = frame
    # When measure == "none_of_these" (or claim_frame omitted), leave "frame" out of answers.

    if mode in {"candidate", "custom"}:
        answers["entities"] = list(selected)
    # When selection_kind is "none_of_these" or "not_sure", omit "entities" from answers
    # so the market is left out of the subject score. "none_of_these" is flagged on the
    # exported row so the scorecard reports writer names on those markets on their own line.

    for taste_field in TASTE_FIELDS:
        if taste_field in withheld_fields:
            continue
        if taste_pair is not None:
            va = taste_pair[0].get(taste_field)
            vb = taste_pair[1].get(taste_field)
            vals = sorted({v for v in (va, vb) if isinstance(v, int) and not isinstance(v, bool)})
            if vals:
                answers[taste_field] = vals[0] if len(vals) == 1 else vals
        elif taste_single is not None:
            val = taste_single.get(taste_field)
            if isinstance(val, int) and not isinstance(val, bool):
                answers[taste_field] = val

    for withheld_field in withheld_fields:
        scorecard_key = _FIELD_TO_SCORECARD_KEY.get(withheld_field)
        if scorecard_key:
            answers.pop(scorecard_key, None)

    return answers, unlisted_measure


def build_answer_key_bundle(
    markets_by_id: dict[int, dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    split: str,
) -> dict[str, Any]:
    """Build answer-key rows alongside agreement, withheld (<80%) fields, and unlisted counts."""
    agreement = compute_cu_fact_agreement(rows, split=split, markets_by_id=markets_by_id)
    withheld_fields = list(agreement["below_80_fields"])
    withheld_taste_fields = [f for f in TASTE_FIELDS if f in withheld_fields]
    withheld_set = set(withheld_fields)
    withheld_examples = {
        f: agreement["disagreement_examples"].get(f, [])
        for f in withheld_fields
    }

    split_rows = [r for r in rows if r.get("dataset_split") == split]
    helper_mode = _is_helper_protocol(split_rows, split=split)

    by_market: dict[int, list[dict[str, Any]]] = {}
    for row in split_rows:
        by_market.setdefault(int(row["market_id"]), []).append(row)

    exported: list[dict[str, Any]] = []
    unlisted_measure_count = 0
    cannot_tell_event_date_count = 0
    date_unknown_event_date_count = 0
    none_of_these_subjects_count = 0
    for mid, mrows in sorted(by_market.items()):
        tiebreak = next((r for r in mrows if r.get("role") == "tiebreak"), None)
        pair = _extract_distinct_rater_pair(mrows, split=split)
        owner_row = next((r for r in mrows if r.get("role") == "primary"), None)
        helpers = [r for r in mrows if r.get("role") == "helper"]

        if helper_mode:
            # Ruling 486: B — fact key comes ONLY from two helpers + tiebreak, never owner's primary pass.
            if pair is None and tiebreak is None:
                continue
            source_row = tiebreak or pair[0]
            taste_pair = None if owner_row is not None else pair
            taste_single = owner_row
        else:
            single = owner_row or mrows[0]
            source_row = tiebreak or (pair[0] if pair else single)
            taste_pair = pair
            taste_single = single if pair is None and tiebreak is None else None

        meta = markets_by_id.get(mid) or {}
        title = meta.get("title") or meta.get("name")
        answers, unlisted_measure = _row_to_scorecard_answers(
            source_row,
            taste_pair=taste_pair,
            taste_single=taste_single,
            withheld_fields=withheld_set,
            market_title=title,
        )
        # If pair differed on facts and no tiebreak yet, drop un-broken fields so scorecard
        # only scores resolved facts.
        unresolved = []
        if pair and tiebreak is None:
            unresolved = fact_disagreements(pair[0], pair[1], market_title=title)
            for uf in unresolved:
                answers.pop(_FIELD_TO_SCORECARD_KEY[uf], None)

        if unlisted_measure and "claim_frame" not in unresolved:
            unlisted_measure_count += 1
        src_date_low = str(source_row.get("event_date_answer") or "").strip().lower()
        if (
            not source_row.get("no_single_day")
            and src_date_low == EVENT_DATE_CANNOT_TELL
            and "event_date" not in unresolved
        ):
            cannot_tell_event_date_count += 1
        if (
            not source_row.get("no_single_day")
            and src_date_low == EVENT_DATE_UNKNOWN
            and "event_date" not in unresolved
        ):
            date_unknown_event_date_count += 1
        subj_mode = str((source_row.get("subjects_answer") or {}).get("selection_kind") or "").strip().lower()
        is_none_of_these_subjects = (
            subj_mode == "none_of_these"
            and "subjects" not in unresolved
            and "subjects" not in withheld_set
        )
        if is_none_of_these_subjects:
            none_of_these_subjects_count += 1

        exported.append(
            {
                "market_id": mid,
                "dataset_split": split,
                "resolution_source": (
                    "tiebreak"
                    if tiebreak
                    else ("dual_agreed" if pair and not unresolved else "partial_or_single")
                ),
                "unresolved_fact_fields": unresolved,
                "unlisted_measure": bool(unlisted_measure and "claim_frame" not in unresolved),
                "none_of_these_subjects": is_none_of_these_subjects,
                "helper_taste_ratings": [
                    {"rater": h.get("rater"), "stakes": h.get("stakes"), "breadth": h.get("breadth")}
                    for h in helpers
                ]
                if helpers
                else [],
                "market_meta": {
                    "market_id": mid,
                    "title": title,
                    "source": meta.get("source"),
                    "category": meta.get("llm_sport_category") or meta.get("category"),
                    "outcome_names": meta.get("outcome_names") or [],
                    "outcome_relation": meta.get("outcome_relation"),
                    "draw_bucket": meta.get("draw_bucket"),
                    "event_id": meta.get("event_id"),
                    "linked_game_id": meta.get("linked_game_id"),
                    "linked_start": meta.get("linked_start"),
                    "start_source": meta.get("start_source"),
                    "linked_league": meta.get("linked_league"),
                    "home_team_league": meta.get("home_team_league"),
                    "away_team_league": meta.get("away_team_league"),
                },
                "answers": answers,
            }
        )
    return {
        "rows": exported,
        "agreement": agreement,
        "withheld_fields": withheld_fields,
        "withheld_taste_fields": withheld_taste_fields,
        "withheld_examples": withheld_examples,
        "unlisted_measure_count": unlisted_measure_count,
        "cannot_tell_event_date_count": cannot_tell_event_date_count,
        "date_unknown_event_date_count": date_unknown_event_date_count,
        "none_of_these_subjects_count": none_of_these_subjects_count,
    }


def build_answer_key_rows(
    markets_by_id: dict[int, dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    split: str,
) -> list[dict[str, Any]]:
    """Build scorecard-compatible answer rows from primary/second/tiebreak labels."""
    return build_answer_key_bundle(markets_by_id, rows, split=split)["rows"]


_KALSHI_SERIES_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_KALSHI_EVENT_TICKER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)+$")
_POLYMARKET_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$", re.IGNORECASE)


def build_venue_market_link(
    market: dict[str, Any],
    db_row: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Return a venue URL and label so every card links out to check its full rules."""
    db_meta = db_row.get("market_metadata") if isinstance(db_row, dict) else None
    source = str((db_row or {}).get("source") or market.get("source") or "").strip().lower()
    external_id = str((db_row or {}).get("external_id") or market.get("external_id") or "").strip()
    title = " ".join(str(market.get("title") or market.get("name") or "").split()).strip()
    mid = int(market["market_id"])

    if source == "kalshi":
        series = external_id.split("-", 1)[0].strip() if external_id else ""
        if series and _KALSHI_SERIES_PREFIX_RE.match(series):
            if _KALSHI_EVENT_TICKER_RE.match(external_id):
                return {
                    "venue_url": f"https://kalshi.com/markets/{quote(series.lower())}/{quote(external_id.lower())}",
                    "venue_link_label": "Open on Kalshi",
                }
            return {
                "venue_url": f"https://kalshi.com/markets/{quote(series.lower())}",
                "venue_link_label": "Open on Kalshi",
            }
        return {
            "venue_url": f"https://kalshi.com/markets?search={quote_plus(title)}" if title else "https://kalshi.com/markets",
            "venue_link_label": "Find on Kalshi",
        }

    if source == "polymarket":
        meta_slug = market_event_slug(db_meta)
        if not meta_slug and isinstance(db_meta, dict):
            for key in ("slug", "market_slug"):
                candidate = db_meta.get(key)
                if isinstance(candidate, str) and candidate.strip():
                    meta_slug = candidate.strip()
                    break
        if meta_slug:
            return {
                "venue_url": f"https://polymarket.com/event/{quote(meta_slug.strip().lower())}",
                "venue_link_label": "Open on Polymarket",
            }
        if external_id and _POLYMARKET_SLUG_RE.match(external_id) and not external_id.isdigit():
            return {
                "venue_url": f"https://polymarket.com/event/{quote(external_id.lower())}",
                "venue_link_label": "Open on Polymarket",
            }
        return {
            "venue_url": f"https://polymarket.com/markets?_q={quote_plus(title)}" if title else "https://polymarket.com/markets",
            "venue_link_label": "Find on Polymarket",
        }

    return {
        "venue_url": f"https://bainluck.com/futures/{mid}",
        "venue_link_label": "Open on Bain Luck",
    }


_EVENT_DATE_NOT_KNOWN_TOKENS: frozenset[str] = frozenset({
    EVENT_DATE_CANNOT_TELL,
    "unknown",
    "not_sure",
    "not sure",
    "idk",
    "unsure",
    "abstain",
})

_MONTH_SHORT: tuple[str, ...] = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def _normalize_date_score_token(value: str | None) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) == 10 and _DATE_RE.match(text):
        return text
    if ("T" in text or " " in text) and len(text) > 10:
        iso_candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            dt: datetime | None = datetime.fromisoformat(iso_candidate)
        except ValueError:
            dt = None
        if dt is not None and dt.tzinfo is not None:
            return dt.astimezone(_ET_ZONE).date().isoformat()
    if len(text) >= 10 and _DATE_RE.match(text[:10]):
        return text[:10]
    return text


def score_event_date_against_key(
    gold_event_date: str | None,
    writer_event_date: str | None,
) -> bool:
    """Compare a writer event_date against the resolved human key per the 472: A matching rule.

    - Resolved ``cannot_tell``: a writer claiming a specific day is scored wrong
      (an invented day), while leaving it blank / null / ``cannot_tell`` / not-known is right.
    - Resolved ``None`` (``No single day``): right iff writer returns ``None`` or blank.
    - Specific ``YYYY-MM-DD``: right on exact normalized match.
    """
    gold = _normalize_date_score_token(gold_event_date)
    writer = _normalize_date_score_token(writer_event_date)
    if gold.lower() == EVENT_DATE_CANNOT_TELL:
        return writer == "" or writer.lower() in _EVENT_DATE_NOT_KNOWN_TOKENS
    if not gold:
        return writer == ""
    return writer == gold


def _format_plain_calendar_date(raw: str) -> str:
    text = str(raw or "").strip()
    if len(text) >= 10 and _DATE_RE.match(text[:10]):
        yr, mo, dy = text[:10].split("-")
        m_idx = int(mo) - 1
        d_num = int(dy)
        if 0 <= m_idx < len(_MONTH_SHORT) and 1 <= d_num <= 31:
            return f"{_MONTH_SHORT[m_idx]} {d_num}, {int(yr)}"
    return text


def _format_subjects_label(subjects_answer: dict[str, Any] | None) -> str:
    if not isinstance(subjects_answer, dict):
        return "Blank"
    kind = str(subjects_answer.get("selection_kind") or "").strip().lower()
    if kind == "none_of_these":
        return "None of these"
    if kind == "not_sure":
        return "Not sure"
    selected = [str(s).strip() for s in (subjects_answer.get("selected") or []) if str(s).strip()]
    return ", ".join(selected) if selected else "Blank"


_MONTH_LOOKUP: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_TEXT_MONTH_DAY_RE = re.compile(
    r"\b("
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
    r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?\b",
    re.IGNORECASE,
)
_TEXT_ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_TEXT_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b")


def _iso_dt_to_et_date(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if len(text) == 10 and _DATE_RE.match(text):
        return text
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_ET_ZONE).date().isoformat()


def _extract_dates_from_text(text: str, *, default_year: int) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _push(yr: int, mo: int, dy: int) -> None:
        try:
            iso = datetime(yr, mo, dy).date().isoformat()
        except ValueError:
            return
        if iso not in seen:
            seen.add(iso)
            found.append(iso)

    for m in _TEXT_ISO_DATE_RE.finditer(text):
        _push(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    for m in _TEXT_SLASH_DATE_RE.finditer(text):
        _push(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    for m in _TEXT_MONTH_DAY_RE.finditer(text):
        mo = _MONTH_LOOKUP.get(m.group(1).lower().rstrip("."))
        dy = int(m.group(2))
        yr = int(m.group(3)) if m.group(3) else default_year
        if mo:
            _push(yr, mo, dy)
    return found


def extract_date_candidates(
    market: dict[str, Any],
    db_meta_row: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Extract unique candidate calendar days with plain-English source labels (485: A)."""
    title = str(market.get("title") or market.get("name") or "")
    rules_text = str(market.get("rules_text") or (db_meta_row or {}).get("description") or "")
    linked_start_day = _iso_dt_to_et_date(market.get("linked_start") or (db_meta_row or {}).get("commence_time"))
    payout_day = _iso_dt_to_et_date(market.get("resolution_date"))
    anchor = linked_start_day or payout_day
    default_year = int(anchor[:4]) if anchor else 2026

    candidates: list[dict[str, str]] = []
    by_date: dict[str, dict[str, str]] = {}

    def _add(date_iso: str | None, source_label: str) -> None:
        if not date_iso or not _DATE_RE.match(date_iso):
            return
        if date_iso in by_date:
            if source_label not in by_date[date_iso]["source"]:
                by_date[date_iso]["source"] = f"{by_date[date_iso]['source']} · {source_label}"
            return
        entry = {
            "date": date_iso,
            "label": _format_plain_calendar_date(date_iso),
            "source": source_label,
        }
        by_date[date_iso] = entry
        candidates.append(entry)

    for d in _extract_dates_from_text(title, default_year=default_year):
        _add(d, "From the title")
    if linked_start_day:
        _add(linked_start_day, "From scheduled start")
    for d in _extract_dates_from_text(rules_text, default_year=default_year):
        _add(d, "From the venue's rules")
    if payout_day:
        raw_source = str((db_meta_row or {}).get("source") or market.get("source") or "").strip().lower()
        venue_name = "Kalshi" if raw_source == "kalshi" else ("Polymarket" if raw_source == "polymarket" else "Venue")
        _add(payout_day, f"{venue_name} payout date")

    return candidates


def _format_event_date_label(event_date_answer: str | None, no_single_day: bool) -> str:
    if no_single_day:
        return "No single day"
    low = str(event_date_answer or "").strip().lower()
    if low == EVENT_DATE_CANNOT_TELL:
        return "Cannot tell"
    if low == EVENT_DATE_UNKNOWN:
        return "It has a date, I don't know it"
    if not event_date_answer:
        return "Blank"
    return _format_plain_calendar_date(str(event_date_answer))


def _format_geography_label(geography_answer: str | None) -> str:
    if not geography_answer:
        return "Blank"
    low = geography_answer.strip().lower()
    if low == "local":
        return "Local"
    if low == "us":
        return "US (nationwide)"
    if low == "global":
        return "Global (multiple countries)"
    m = _COUNTRY_CODE_RE.match(geography_answer.strip())
    if m:
        code = m.group(1).upper()
        name = ISO_COUNTRY_NAMES.get(code, code)
        return f"One country: {name} ({code})"
    return geography_answer


def compute_practice_status(
    practice_rows: list[dict[str, Any]],
    rater: str,
) -> dict[str, Any]:
    """Compute mandatory 10-card practice completion and 8/10 pass status for one rater."""
    norm_rater = " ".join(rater.split()).strip().lower()
    rows_by_mid: dict[int, dict[str, Any]] = {}
    for row in practice_rows:
        if row.get("dataset_split") != "practice":
            continue
        if " ".join(str(row.get("rater") or "").split()).strip().lower() != norm_rater:
            continue
        mid = int(row["market_id"])
        if mid not in PRACTICE_CARD_BY_ID:
            continue
        rows_by_mid[mid] = row

    ordered_completed: list[int] = []
    correct_ids: list[int] = []
    missed_ids: list[int] = []
    unattempted_ids: list[int] = []

    for mid in PRACTICE_CARD_IDS:
        row = rows_by_mid.get(mid)
        if row is None:
            unattempted_ids.append(mid)
            continue
        ordered_completed.append(mid)
        fb = evaluate_practice_submission(mid, row)
        if fb and fb["all_facts_matched"]:
            correct_ids.append(mid)
        else:
            missed_ids.append(mid)

    required = len(PRACTICE_CARD_IDS)
    pass_threshold = PRACTICE_PASS_THRESHOLD
    correct_count = len(correct_ids)
    unlocked = correct_count >= pass_threshold
    needs_retry = (len(ordered_completed) >= required) and (not unlocked) and bool(missed_ids)

    return {
        "required": required,
        "pass_threshold": pass_threshold,
        "completed": len(ordered_completed),
        "correct": correct_count,
        "unlocked_sealed": unlocked,
        "needs_retry": needs_retry,
        "completed_ids": ordered_completed,
        "correct_ids": correct_ids,
        "missed_ids": missed_ids,
        "unattempted_ids": unattempted_ids,
        "practice_card_ids": list(PRACTICE_CARD_IDS),
    }


def evaluate_practice_submission(
    market_id: int,
    submission: dict[str, Any],
) -> dict[str, Any] | None:
    """Grade one practice-round card and return immediate 1-sentence rule feedback."""
    spec = PRACTICE_CARD_BY_ID.get(int(market_id))
    if spec is None:
        return None

    gold_subj = spec["subjects"]
    user_subj = submission.get("subjects_answer") or {}
    accepted_sets = spec.get("accepted_subject_sets") or ()
    if accepted_sets and user_subj.get("selection_kind") in {"candidate", "custom"}:
        subjects_ok = any(
            _names_pair_one_to_one(user_subj.get("selected") or [], allowed) for allowed in accepted_sets
        )
    else:
        subjects_ok = _fact_fields_agree(
            {"subjects_answer": gold_subj},
            {"subjects_answer": user_subj},
            "subjects",
        )

    gold_date = spec["event_date"]
    gold_mode = gold_date["mode"]
    gold_date_row = {
        "no_single_day": gold_mode == "no_single_day",
        "event_date_answer": (
            EVENT_DATE_CANNOT_TELL
            if gold_mode == "cannot_tell"
            else (EVENT_DATE_UNKNOWN if gold_mode == "date_unknown" else gold_date.get("value"))
        ),
    }
    used_honest_date_unknown = (
        gold_mode == "date"
        and bool(gold_date.get("allow_date_unknown"))
        and not submission.get("no_single_day")
        and str(submission.get("event_date_answer") or "").strip().lower() == EVENT_DATE_UNKNOWN
    )
    date_ok = True if used_honest_date_unknown else _fact_fields_agree(gold_date_row, submission, "event_date")

    geo_ok = _fact_fields_agree(
        {"geography_answer": spec["geography"]},
        submission,
        "geography",
    )

    right_date_label = _format_event_date_label(
        gold_date_row["event_date_answer"],
        gold_date_row["no_single_day"],
    )
    if used_honest_date_unknown and gold_date.get("value"):
        plain_day = _format_plain_calendar_date(str(gold_date["value"]))
        right_date_label = f"Right. If you are sure of it, the day is {plain_day}"

    fields = [
        {
            "field": "subjects",
            "label": "Which named people, teams, companies or countries is it about?",
            "matched": subjects_ok,
            "your_answer": _format_subjects_label(user_subj),
            "right_answer": _format_subjects_label(gold_subj),
        },
        {
            "field": "event_date",
            "label": "The event's own day",
            "matched": date_ok,
            "your_answer": _format_event_date_label(
                submission.get("event_date_answer"),
                bool(submission.get("no_single_day")),
            ),
            "right_answer": right_date_label,
        },
        {
            "field": "geography",
            "label": "Where",
            "matched": geo_ok,
            "your_answer": _format_geography_label(submission.get("geography_answer")),
            "right_answer": _format_geography_label(spec["geography"]),
        },
    ]

    return {
        "market_id": int(market_id),
        "all_facts_matched": subjects_ok and date_ok and geo_ok,
        "fields": fields,
        "typical_stakes": list(spec["typical_stakes"]),
        "typical_breadth": list(spec["typical_breadth"]),
        "rule_sentence": spec.get("rule_sentence") or spec["explanation"],
        "explanation": spec["explanation"],
    }
