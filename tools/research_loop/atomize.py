"""Atomize the full Bain Luck SQLite catalog into the research-loop warehouse.

Emits three atom kinds:
  - binary_market:      explicit Yes/No propositions with at least one priced side
  - field_market:       named fields, including two-way races
  - field_outcome_leg:  top-12 non-generic priced legs (0.015 <= p <= 0.95) per clean field

Enforces permissive book_valid & taste_valid (NO volume_24h > 0 or 5%-95% cutoff),
computes old_1450_eligible for exact universe expansion measurement, replays Discover's
classify_market_quality scoring, builds equivalence/alias/story-cluster IDs via fast
Union-Find with inverted word-trigram indexing, assigns deterministic 85/15 SHA-256
cluster splits (5 dev CV folds + sealed eval vault), and attaches cached Gemini
Decision 2 continuous trait vectors into atom_semantics.
"""

from __future__ import annotations

import collections
import datetime
import hashlib
import json
import math
import re
import sqlite3
import sys
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Any

from .checkpoints import StageError, warehouse_path
from .club_codes import CLUB_CODES, halves
from .contract_keys import contract_keys
from .schema import init_warehouse, sha256_file, sha256_json, sha256_text
from .split_guard import QUESTION_START_RE as _QUESTION_START_RE
from .split_guard import subject_key, subject_keys

_BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

try:
    from app.utils.feed_market_quality import (
        apply_quality_score,
        classify_market_quality,
        range_ladder_missing_middle,
    )

    _HAS_FMQ = True
except Exception:
    _HAS_FMQ = False
    apply_quality_score = None  # type: ignore[assignment]
    classify_market_quality = None  # type: ignore[assignment]
    range_ladder_missing_middle = None  # type: ignore[assignment]

TRAIT_NAMES = (
    "familiarity",
    "stakes",
    "novelty",
    "curiosity",
    "conversation",
    "intuition",
    "specificity",
    "surprise",
)

# Crypto is kept out of the loop. A title is read in three steps, because several coin
# names are also a hockey club, a country's code, a person or a plain word.
#
# 1. Words that name nothing but crypto, in any case. A coin with its own ticker in
#    brackets is one of them: "Solana (SOL)", "Stellar (XLM)".
_CRYPTO_ONLY_RE = re.compile(
    r"\b(?:bitcoin|btc|ethereum|dogecoin|xrp|crypto(?:currency|currencies)?|memecoin|"
    r"meme\s+coin|altcoin|cardano|bnb|avax|litecoin|ltc|stablecoin|defi|usdt|usdc|"
    r"chainlink|matic|uniswap|web3|nft|nfts|toncoin|lightning\s+network)\b",
    re.IGNORECASE,
)
_COIN_WITH_TICKER_RE = re.compile(
    r"\b(?:(?i:solana)\s*\(\s*\$?SOL|(?i:sui)\s*\(\s*\$?SUI|(?i:pepe)\s*\(\s*\$?PEPE|"
    r"(?i:polygon)\s*\(\s*\$?(?:POL|MATIC)|(?i:bonk)\s*\(\s*\$?BONK|(?i:shiba(?:\s+inu)?)\s*\(\s*\$?SHIB|"
    r"(?i:doge)\s*\(\s*\$?DOGE|(?i:stellar)\s*\(\s*\$?XLM|(?i:cosmos)\s*\(\s*\$?ATOM|"
    r"(?i:magic)\s*\(\s*\$?MAGIC)\s*\)"
)
# 2. Coin names the filter has always had that are also something else. Such a word is a
#    coin unless the title makes clear that it is not.
_COIN_NAME_RE = re.compile(
    r"\b(?:avalanche|solana|doge|ripple|pepe|polygon|tether|halving|bonk|shiba(?:\s+inu)?|satoshi)\b",
    re.IGNORECASE,
)
#    Tickers that are also a word, a name or a country's code. A ticker is in capitals.
_COIN_TICKER_RE = re.compile(r"\b(?:sol|eth|ada|sui)\b", re.IGNORECASE)
#    Names with the word in them that are never the coin. They are read out of the title first,
#    so "Avalanche above $40 the night the Colorado Avalanche play" still has a coin in it.
#    Snow is written small: "an avalanche" is snow and "an Avalanche ETF" is not.
_NOT_THE_COIN_RE = re.compile(
    r"\b(?:colorado\s+avalanche|(?:an|deadly|fatal|snow)\s+(?-i:avalanche)|"
    r"(?-i:avalanche)\s+(?:warnings?|danger|deaths?|victims?|fatalit(?:y|ies))|"
    r"del\s+sol|sol\s+de\s+\w+|eth\s+z(?:u|ü)rich|sui\s+generis|ripple\s+effects?|"
    r"halving\s+(?:the|its|their|of)|solana\s+beach|doge\s+of\s+venice|coin\s+(?:toss|flip))\b",
    re.IGNORECASE,
)
#    Wording that only a coin's market has. Beside one of those words it decides, whatever
#    the category says: the rules categorizer files "Avalanche above $40" under hockey.
_COIN_SIGN_RE = re.compile(
    r"[$€£]\s?\d|\b(?:usd|dollars?|cents?|price[ds]?|tokens?|coins?|blockchains?|on-?chain|mainnet|testnet|"
    r"airdrops?|staking|staked|market\s+cap|all[- ]time\s+high|new\s+highs?|etfs?|tvl|"
    r"validators?|hard\s+fork|depeg\w*|up\s+or\s+down|coinbase|binance|bybit|okx|upbit|"
    r"robinhood|listing|list(?:s|ed)?\s+(?:on|by)|delist\w*|"
    r"(?:trad(?:e|es|ed|ing)|clos(?:e|es|ed|ing)|settl(?:e|es|ed|ing))\s+(?:above|below|over|under|at|near|higher|lower))\b",
    re.IGNORECASE,
)
#    What makes clear that it is not a coin: the catalog's own sport category, or a league
#    or competition in the title. The category is no help for Avalanche, because it comes
#    from rules that read that very word as hockey. There the title has to show the club:
#    its full name, a league or competition, or another NHL club beside it.
_SPORT_CATEGORIES = frozenset({
    "sports", "athletics", "aussierules", "baseball", "basketball", "boxing", "chess", "cricket",
    "darts", "esports", "football", "golf", "hockey", "horse_racing", "lacrosse", "mma",
    "motorsports", "olympics", "poker", "rugby", "snooker", "soccer", "tennis",
})
_SPORT_SIGN_RE = re.compile(
    r"\b(?:nhl|nba|nfl|mlb|mls|wnba|nwsl|ncaa|stanley\s+cup|super\s+bowl|world\s+series|"
    r"playoffs?|postseason|(?:western|eastern)\s+conference|premier\s+league|champions\s+league|"
    r"la\s+liga|laliga|serie\s+a|bundesliga|ligue\s+1|world\s+cup|olympics?|wimbledon|"
    r"roland\s+garros|(?:us|french|australian)\s+open|atp|wta|grand\s+slam|ufc|pga|"
    r"formula\s+(?:1|one)|f1|grand\s+prix)\b",
    re.IGNORECASE,
)
_BESIDE_ANOTHER_NHL_CLUB_RE = re.compile(
    r"\b(?:" + "|".join(sorted(
        {re.escape(halves(club)[1]) for club in CLUB_CODES["nhl"].values()} - {"Avalanche", "Kraken", "Lightning"}
    )) + r")\b"  # as a club writes its name, with capitals. Kraken and Lightning are an exchange and a network too.
)
#    Three words have one more plain meaning each: snow in a weather market, a dog beside
#    dog words, and the department whose initials are DOGE where its full name is given.
_ALSO_CLEAR = {
    "avalanche": lambda text, cats: "weather" in cats,
    "shiba": lambda text, cats: bool(re.search(r"\b(?:dogs?|pupp(?:y|ies)|breeds?|kennel|best\s+in\s+show)\b", text, re.I)),
}
_DOGE_THE_DEPARTMENT_RE = re.compile(r"\bdepartment\s+of\s+government\s+efficiency\b", re.IGNORECASE)
# 3. Names the filter never had, which are far more often a club or a plain word: Kraken,
#    Lightning, Magic, Galaxy, Cosmos, Genesis, Stellar. One of them is crypto only beside
#    a word that nothing but a coin's market uses. A price is not enough: clubs have payrolls.
_SOMETIMES_COIN_RE = re.compile(r"\b(?:kraken|lightning|magic|galaxy|cosmos|genesis|stellar)\b", re.IGNORECASE)
_COIN_WORD_RE = re.compile(r"\b(?:tokens?|coins?|blockchains?|on-?chain|mainnet|airdrops?|staking)\b", re.IGNORECASE)


def _is_crypto(title: str, category: Any = None, llm_cat: Any = None) -> bool:
    """Whether a market is crypto: the catalog says so, or its title does."""
    cats = {str(c or "").strip().lower() for c in (category, llm_cat)}
    if "crypto" in cats or _CRYPTO_ONLY_RE.search(title) or _COIN_WITH_TICKER_RE.search(title):
        return True
    text = _NOT_THE_COIN_RE.sub(" ", title)
    if _DOGE_THE_DEPARTMENT_RE.search(text):
        text = re.sub(r"\bdoge\b", " ", text, flags=re.IGNORECASE)
    if _SOMETIMES_COIN_RE.search(text) and _COIN_WORD_RE.search(text):
        return True
    names = {m.group(0).split()[0].lower() for m in _COIN_NAME_RE.finditer(text)}
    tickers = [m for m in _COIN_TICKER_RE.finditer(text)]
    if not names and not tickers:
        return False
    # A ticker in capitals outside brackets. In brackets after a name it is a country: "(SUI)".
    loose = {
        m.group(0).lower() for m in tickers
        if m.group(0).isupper() and not (text[:m.start()].rstrip().endswith("(") and text[m.end():].lstrip().startswith(")"))
    }
    # A coin's wording is crypto whatever else the title says, and so is a coin beside a second coin.
    if _COIN_SIGN_RE.search(text) or (names and len(names | loose) > 1):
        return True
    league = bool(_SPORT_SIGN_RE.search(text))
    sport = league or bool(cats & _SPORT_CATEGORIES)
    for name in names:
        if name == "avalanche":
            plain = league or bool(_BESIDE_ANOTHER_NHL_CLUB_RE.search(text))
        else:
            plain = sport
        if not plain and not _ALSO_CLEAR.get(name, lambda *_: False)(text, cats):
            return True
    return not sport and any(m.group(0).isupper() for m in tickers)


# Mirrors discover_fun_tags._TASTE_GUARD_RULES (Ruling 273: B & Ruling 623: B).
# Explicitly KEEPS celebrity engagement, wedding, pregnancy, baby, divorce, trial,
# arrest, bankruptcy, and default.
_TASTE_GUARD_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "health",
        re.compile(
            r"\b(?:cancer|tumo(?:u)?r|hospitali[sz]ed|diagnos(?:ed|is)\s+with|"
            r"dementia|alzheimer'?s|stroke|heart\s+attack|overdose|"
            r"mental\s+breakdown|health\s+crisis|terminal\s+illness|"
            r"life\s+support|in\s+a\s+coma|miscarriage)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "death_or_harm",
        re.compile(
            r"\b(?:die|dies|died|death|dead|pass\s+away|passed\s+away|"
            r"suicide|assassinat(?:e|ed|es|ion)|murder(?:ed|s|ing)?|"
            r"mass\s+shooting|school\s+shooting|terrorist(?:s)?|"
            r"genocide|nuclear\s+weapon(?:s)?|detonat(?:e|ed|ion)|"
            r"porn(?:ography)?|rape|pedophil(?:e|es|ia)|outlive)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "censored_slur",
        re.compile(r"\b[a-z]\*{2,}[a-z]?\b", re.IGNORECASE),
    ),
)

_NON_ENTITY_LEG_RE = re.compile(
    r"^(?:[\$\d<>≥≤+\-%]|\d+\s*[-–/]\s*\d+|"
    r"(?:at\s+least|at\s+most|more\s+than|less\s+than|above|below|over|under|"
    r"between|before|after|by|in|on|during|through|until)\s+|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
    r"q[1-4]\b|20\d{2}\b|acquired\b|acquisition\b|ipo\b|bankrupt(?:cy)?\b|"
    r"no\s+(?:cut|change|hike|winner|one)\b)",
    re.IGNORECASE,
)

_GENERIC_LEG_NAMES = frozenset(
    {
        "other",
        "no",
        "yes",
        "none",
        "draw",
        "tie",
        "field",
        "any other",
        "someone else",
        "none of the above",
        "n/a",
        "na",
        "neither",
    }
)

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_PAST_YEAR_RE = re.compile(r"\b(?:in|during|by\s+end\s+of|for)\s+(202[0-5])\b", re.IGNORECASE)
_PAST_MONTH_YEAR_RE = re.compile(
    r"\b(?:by|before|in|on)\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)(?:\s+(\d{1,2}),?)?\s+(202\d)\b",
    re.IGNORECASE,
)

# Numeric strike and date-clause strippers for entailment_group_id.
_STRIKE_RE = re.compile(
    r"(?:\b(?:over|under|at\s+least|at\s+most|more\s+than|less\s+than|above|below|between)\s+)?"
    r"(?:[$€£]?\d[\d,]*(?:\.\d+)?(?:\s*(?:k|m|b|bn|million|billion|thousand|%|bps|pts|points|yards|yds|goals|wins|hits|rebounds|assists|touchdowns|tds|ppg|°f|°c|degrees))?\+?)",
    re.IGNORECASE,
)
_COMPARE_OP_RE = re.compile(r"(?:>=|<=|>|<|\b\d+\s*[-–]\s*\d+\b)", re.IGNORECASE)
_DATE_CLAUSE_RE = re.compile(
    r"\b(?:by|before|on|in|through|until|after|during)\s+"
    r"(?:the\s+end\s+of\s+|end\s+of\s+)?"
    r"(?:q[1-4]\s*20\d{2}|20\d{2}(?:-\d{2})?|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)(?:\s+\d{1,2})?(?:,?\s+20\d{2})?)\b",
    re.IGNORECASE,
)

# Canonical entity / team alias table addressing Call 462 alias diversity defect.
_ALIAS_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:u\.s\.a\.|u\.s\.|united states of america|united states)\b", re.I), "united_states"),
    (re.compile(r"\b(?:u\.k\.|united kingdom|great britain)\b", re.I), "united_kingdom"),
    (re.compile(r"\b(?:nyc|new york city)\b", re.I), "new_york_city"),
    (re.compile(r"\b(?:sf|san francisco)\b", re.I), "san_francisco"),
    (re.compile(r"\b(?:la lakers|los angeles lakers)\b", re.I), "los_angeles_lakers"),
    (re.compile(r"\b(?:la clippers|los angeles clippers)\b", re.I), "los_angeles_clippers"),
    (re.compile(r"\b(?:la dodgers|los angeles dodgers)\b", re.I), "los_angeles_dodgers"),
    (re.compile(r"\b(?:la rams|los angeles rams)\b", re.I), "los_angeles_rams"),
    (re.compile(r"\b(?:la chargers|los angeles chargers)\b", re.I), "los_angeles_chargers"),
    (re.compile(r"\b(?:okc|oklahoma city thunder|oklahoma city)\b", re.I), "oklahoma_city_thunder"),
    (re.compile(r"\b(?:buffalo bills|bills)\b", re.I), "buffalo_bills"),
    (re.compile(r"\b(?:kansas city chiefs|chiefs)\b", re.I), "kansas_city_chiefs"),
    (re.compile(r"\b(?:san francisco 49ers|49ers|niners)\b", re.I), "san_francisco_49ers"),
    (re.compile(r"\b(?:philadelphia eagles|eagles)\b", re.I), "philadelphia_eagles"),
    (re.compile(r"\b(?:new england patriots|patriots|pats)\b", re.I), "new_england_patriots"),
    (re.compile(r"\b(?:dallas cowboys|cowboys)\b", re.I), "dallas_cowboys"),
    (re.compile(r"\b(?:boston celtics|celtics)\b", re.I), "boston_celtics"),
    (re.compile(r"\b(?:golden state warriors|warriors)\b", re.I), "golden_state_warriors"),
    (re.compile(r"\b(?:ny knicks|new york knicks|knicks)\b", re.I), "new_york_knicks"),
    (re.compile(r"\b(?:ny yankees|new york yankees|yankees)\b", re.I), "new_york_yankees"),
    (re.compile(r"\b(?:man utd|manchester united|man united)\b", re.I), "manchester_united"),
    (re.compile(r"\b(?:man city|manchester city)\b", re.I), "manchester_city"),
    (re.compile(r"\b(?:psg|paris saint germain|paris saint-germain|paris sg)\b", re.I), "paris_saint_germain"),
    (re.compile(r"\b(?:barca|barcelona|fc barcelona)\b", re.I), "fc_barcelona"),
    (re.compile(r"\b(?:real madrid|los blancos)\b", re.I), "real_madrid"),
    (re.compile(r"\b(?:spurs|tottenham hotspur|tottenham)\b", re.I), "tottenham_hotspur"),
    (re.compile(r"\b(?:san antonio spurs)\b", re.I), "san_antonio_spurs"),
    (re.compile(r"\b(?:federal reserve|the fed)\b", re.I), "federal_reserve"),
    (re.compile(r"\b(?:donald trump|trump)\b", re.I), "donald_trump"),
    (re.compile(r"\b(?:elon musk|musk)\b", re.I), "elon_musk"),
    (re.compile(r"\b(?:taylor swift|swift)\b", re.I), "taylor_swift"),
    (re.compile(r"\b(?:gavin newsom|newsom)\b", re.I), "gavin_newsom"),
    (re.compile(r"\b(?:jd vance|j\.d\. vance|vance)\b", re.I), "jd_vance"),
    (re.compile(r"\b(?:philly|philadelphia)\b", re.I), "philadelphia"),
    (re.compile(r"\b(?:dc|d\.c\.|washington dc|washington d\.c\.)\b", re.I), "washington_dc"),
    (re.compile(r"\b(?:ai|artificial intelligence)\b", re.I), "artificial_intelligence"),
    (re.compile(r"\b(?:gdp|gross domestic product)\b", re.I), "gdp"),
    (re.compile(r"\b(?:cpi|consumer price index)\b", re.I), "cpi"),
    (re.compile(r"\b(?:nfl)\b", re.I), "nfl"),
    (re.compile(r"\b(?:nba)\b", re.I), "nba"),
    (re.compile(r"\b(?:mlb)\b", re.I), "mlb"),
    (re.compile(r"\b(?:nhl)\b", re.I), "nhl"),
)

_STOPWORDS = frozenset(
    {"the", "a", "an", "of", "to", "in", "on", "for", "by", "at", "be", "is", "are", "will", "does", "do", "and", "or", "with", "from"}
)

_TRAIT_TO_SEM_COL = {
    "familiarity": "familiarity_score",
    "stakes": "stakes_score",
    "novelty": "novelty_score",
    "curiosity": "curiosity_score",
    "conversation": "conversation_score",
    "intuition": "intuition_score",
    "specificity": "specificity_score",
    "surprise": "surprise_score",
}


class _UnionFind:
    __slots__ = ("parent", "rank")

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.rank = [0] * n

    def add(self) -> int:
        pos = len(self.parent)
        self.parent.append(pos)
        self.rank.append(0)
        return pos

    def find(self, x: int) -> int:
        p = self.parent
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


def _parse_dt(raw: str | None) -> datetime.datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Postgres format "2026-12-19 23:22:55+00" -> add :00 if tz lacks minutes
    if len(s) > 10 and re.search(r"[+-]\d{2}$", s):
        s = s + ":00"
    s = s.replace(" ", "T", 1) if " " in s and "T" not in s else s
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _has_past_date_in_title(title: str, as_of_dt: datetime.datetime) -> bool:
    if _PAST_YEAR_RE.search(title):
        return True
    for m in _PAST_MONTH_YEAR_RE.finditer(title):
        mon = _MONTHS.get(m.group(1).lower())
        day = int(m.group(2)) if m.group(2) else 28
        year = int(m.group(3))
        if mon is None:
            continue
        try:
            cand = datetime.datetime(year, mon, min(day, 28), 23, 59, tzinfo=datetime.timezone.utc)
        except ValueError:
            continue
        if cand < as_of_dt - datetime.timedelta(days=1):
            return True
    return False


def _norm_basic(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").casefold().strip()
    t = t.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    t = re.sub(r"[®™?.,!:;\"'()\[\]]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _make_alias_subject_id(text: str) -> str | None:
    t = (text or "").replace("\u2019", "'")
    # Distinguish San Antonio Spurs from Tottenham Hotspur
    if re.search(r"\bsan antonio spurs\b", t, re.I):
        return "san_antonio_spurs"
    for pat, canon in _ALIAS_PATTERNS:
        if canon == "tottenham_hotspur" and re.search(r"\bsan antonio\b", t, re.I):
            continue
        if pat.search(t):
            return canon
    # Avoid clipping a multi-word subject by spending the name budget
    # on a leading question auxiliary or article.
    t = _QUESTION_START_RE.sub("", t.strip(), count=1)
    # Fallback: first capitalized 2-word entity phrase if present
    m = re.search(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b", t)
    if m:
        ent = re.sub(r"\s+", "_", m.group(1).lower())
        if ent not in ("will_the", "pro_basketball", "pro_football", "super_bowl"):
            return f"ent_{ent}"
    return None


def _make_twin_equivalence_id(title: str) -> str:
    t = _norm_basic(title)
    t = re.sub(r"\b(?:in|by|before|during|for)\s+20\d{2}\b", "", t)
    t = re.sub(r"^(?:will\s+(?:the\s+)?|does\s+(?:the\s+)?|is\s+(?:the\s+)?)", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return f"twin_{sha256_text(t)[:12]}"


def _make_entailment_group_id(title: str, source_group_id: str | None = None) -> str:
    t = (title or "").lower()
    t = _DATE_CLAUSE_RE.sub(" ", t)
    t = _COMPARE_OP_RE.sub(" ", t)
    t = _STRIKE_RE.sub(" # ", t)
    t = _norm_basic(t)
    t = re.sub(r"^(?:will\s+(?:the\s+)?|does\s+(?:the\s+)?|is\s+(?:the\s+)?)", "", t)
    t = re.sub(r"\b(?:or\s+more|or\s+less|or\s+higher|or\s+lower|or\s+above|or\s+below|at\s+least|at\s+most)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) < 6 and source_group_id:
        return f"entgrp_{sha256_text(source_group_id)[:12]}"
    return f"ent_{sha256_text(t)[:12]}"


def _check_taste(text: str) -> tuple[int, str | None]:
    for reason, pat in _TASTE_GUARD_RULES:
        if pat.search(text):
            return 0, reason
    return 1, None


def _compute_shannon_entropy_norm(probs: list[float]) -> float | None:
    pos = [p for p in probs if p > 0]
    if len(pos) < 2:
        return None
    s = sum(pos)
    if s <= 0:
        return None
    norm = [p / s for p in pos]
    h = -sum(p * math.log(p) for p in norm)
    return round(h / math.log(len(norm)), 6)


def _compute_discover_replay(
    title: str,
    sport_category: str | None,
    outcome_names: list[str],
    external_id: str,
    p_market: float | None,
    volume_24h: float | None,
    days_to_res: float | None,
) -> tuple[float, str, str | None]:
    """Deterministic replay of Discover ranking + feed_market_quality ceiling/penalty."""
    if p_market is None:
        closeness = 0.0
    else:
        closeness = max(0.0, 1.0 - 2.0 * abs(p_market - 0.5))
    vol_term = min(1.0, math.log1p(max(0.0, volume_24h or 0.0)) / 12.0)
    if days_to_res is None:
        urgency = 0.3
    elif days_to_res <= 7:
        urgency = 1.0
    elif days_to_res <= 30:
        urgency = 0.75
    elif days_to_res <= 180:
        urgency = 0.5
    else:
        urgency = 0.25
    raw_score = 100.0 * (0.45 * closeness + 0.35 * vol_term + 0.20 * urgency)

    if _HAS_FMQ and classify_market_quality is not None and apply_quality_score is not None:
        q = classify_market_quality(
            market_name=title,
            sport_category=sport_category,
            outcome_names=outcome_names,
            external_id=external_id,
            status="open",
        )
        final_score = float(apply_quality_score(raw_score, q))
        if q.quality_class == "low_quality":
            final_score = min(final_score, 35.0)
        return round(final_score, 4), q.quality_class, q.story_key
    return round(raw_score, 4), "normal", None


def _cluster_split(cluster_id: str) -> tuple[int | None, int]:
    digest = sha256_text(f"split-v1:{cluster_id}")
    bucket = int(digest[:8], 16) % 20
    if bucket >= 17:
        return None, 1
    return int(digest[8:16], 16) % 5, 0


def _trigrams_for_text(norm_text: str) -> frozenset[str]:
    toks = [w for w in norm_text.split() if w not in _STOPWORDS and len(w) > 1]
    if len(toks) < 3:
        return frozenset()
    return frozenset(f"{toks[i]} {toks[i+1]} {toks[i+2]}" for i in range(len(toks) - 2))


def _identity_digests(atom):
    """Use the same normalized wording and subject keys as scoring and admission."""
    from .single_engine import normalized_text

    # Preserve lookup in historical digest registries which included the
    # generated prefix, while adding the same key as the plain subject.
    alias = atom["alias_subject_id"] or ""
    if alias.casefold().startswith("ent_"):
        yield bytes.fromhex(sha256_json(["alias", "ent" + subject_key(alias)]))
    for key in sorted(subject_keys(alias)):
        yield bytes.fromhex(sha256_json(["alias", key]))
    for field, value in (
        ("atom", atom["atom_id"]),
        *(("venue", value) for value in contract_keys(atom["source"], atom["external_id"])),
        ("parent", atom["parent_group_id"]),
        ("twin", atom["twin_equivalence_id"]),
        ("entailment", atom["entailment_group_id"]),
        ("wording", normalized_text(atom["canonical_proposition"])),
    ):
        if value:
            yield bytes.fromhex(sha256_json([field, value]))


def _registry_digest(conn):
    digest = hashlib.sha256()
    for row in conn.execute(
        "SELECT snapshot_id,atom_id,story_cluster_id,cv_fold,is_sealed_eval FROM market_atoms ORDER BY atom_id"
    ):
        digest.update(json.dumps(tuple(row)).encode())
    for key, cluster, fold, sealed in conn.execute(
        "SELECT identity_digest,story_cluster_id,cv_fold,is_sealed_eval FROM story_membership ORDER BY identity_digest"
    ):
        digest.update(key)
        digest.update(json.dumps([cluster, fold, sealed]).encode())
    return digest.hexdigest()


def _inherit_splits(path, uf, positions, as_of):
    """Only read opaque membership and structural metadata from the prior inventory."""
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    ) as conn:
        conn.execute("BEGIN")
        snapshot = conn.execute(
            "SELECT snapshot_id, exported_at FROM catalog_snapshots"
        ).fetchall()
        previous_time = _parse_dt(snapshot[0][1]) if len(snapshot) == 1 else None
        if previous_time is None or previous_time > as_of:
            raise StageError("Require a single predecessor no later than this snapshot")
        receipt = conn.execute(
            "SELECT value_json FROM run_metadata WHERE key='story_membership_v1'"
        ).fetchone()
        if not receipt or json.loads(receipt[0]) != _registry_digest(conn):
            raise StageError("Missing or invalid predecessor split registry")
        previous = {}
        for key, cid, fold, sealed in conn.execute(
            "SELECT identity_digest,story_cluster_id,cv_fold,is_sealed_eval FROM story_membership"
        ):
            if cid not in previous:
                previous[cid] = (uf.add(), fold, sealed)
            pos, stored_fold, stored_seal = previous[cid]
            if (stored_fold, stored_seal) != (fold, sealed):
                raise StageError("Inconsistent prior story assignment")
            positions[key] = pos
        if not previous:
            raise StageError("Empty predecessor split registry")
        for cid, fold, sealed in conn.execute(
            "SELECT DISTINCT story_cluster_id,cv_fold,is_sealed_eval FROM market_atoms"
        ):
            if cid not in previous or previous[cid][1:] != (fold, sealed):
                raise StageError(
                    "Predecessor inventory no longer matches its split registry"
                )
        # Older registries pinned only the full venue key. Derive a leg's
        # ticker from the same row only after verifying that exact binding.
        for source, external, cid in conn.execute(
            """SELECT source,external_id,story_cluster_id FROM market_atoms
               WHERE lower(source)='kalshi' AND instr(external_id, ':')>0"""
        ):
            keys = contract_keys(source, external)
            if len(keys) < 2:
                continue
            pos = previous[cid][0]
            full = bytes.fromhex(sha256_json(["venue", keys[0]]))
            if positions.get(full) != pos:
                raise StageError("Unbound predecessor contract")
            for key in keys[1:]:
                digest = bytes.fromhex(sha256_json(["venue", key]))
                uf.union(pos, positions.setdefault(digest, pos))
        # Both semantic roles can change between snapshots. Carry forward
        # their exclusion aliases even if the old source disappears.
        for alias, primary, secondary, cid in conn.execute(
            """SELECT m.alias_subject_id,s.primary_entity,s.secondary_entity,m.story_cluster_id
               FROM market_atoms m LEFT JOIN atom_semantics s USING(atom_id)"""
        ):
            pos = previous[cid][0]
            names = subject_keys(alias) | subject_keys(primary) | subject_keys(secondary)
            for subject in sorted(names - {"unknown"}):
                digest = bytes.fromhex(sha256_json(["alias", subject]))
                uf.union(pos, positions.setdefault(digest, pos))
        from .exposure import snapshot_exposures

        return snapshot[0][0], previous, snapshot_exposures(conn)


def _assign_stories(atoms, mkt_indices, uf, prior_warehouse, as_of):
    """Keep historical components connected even if their old bridge disappears."""
    positions = {}
    predecessor, previous, history = None, {}, set()
    if prior_warehouse is not None:
        predecessor, previous, history = _inherit_splits(prior_warehouse, uf, positions, as_of)

    market_position = {
        atoms[idx]["market_id"]: pos for pos, idx in enumerate(mkt_indices)
    }
    for atom in atoms:
        pos = market_position[atom["market_id"]]
        for key in _identity_digests(atom):
            uf.union(pos, positions.setdefault(key, pos))

    # Several previous components may merge only if their original folds agree.
    # Reject a bridge before any writes. This includes a dev/vault collision.
    splits = {}
    for cid, (pos, fold, sealed) in sorted(previous.items()):
        root = uf.find(pos)
        assigned = splits.setdefault(root, (cid, fold, sealed))
        if assigned[1:] != (fold, sealed):
            raise StageError("New identity connects incompatible previous splits")

    anchors = {}
    for pos, idx in enumerate(mkt_indices):
        root = uf.find(pos)
        aid = atoms[idx]["atom_id"]
        anchors[root] = min(anchors.get(root, aid), aid)
    for root, anchor in anchors.items():
        if root not in splits:
            cid = f"cl_{sha256_text(anchor)[:12]}"
            splits[root] = (cid, *_cluster_split(cid))
    for atom in atoms:
        root = uf.find(market_position[atom["market_id"]])
        atom["story_cluster_id"], atom["cv_fold"], atom["is_sealed_eval"] = splits[root]

    # The full historical map survives absences and later reappearances.
    rows = ((key, *splits[uf.find(pos)]) for key, pos in positions.items())
    # Unresolved comparison sides are opaque venue identities, not stories.
    # Carry them across any number of snapshots alongside resolved exclusions.
    pending = {(g, key) for g, key in history if key.startswith("fun:")}
    history -= pending
    if any(cid not in previous for _, cid in history):
        raise StageError("Exposure missing from predecessor registry")
    carried = sorted(
        pending | {(g, splits[uf.find(previous[cid][0])][0]) for g, cid in history}
    )
    return predecessor, rows, carried


def atomize_catalog(
    catalog_db_path: Path,
    warehouse_db_path: Path,
    *,
    as_of_iso: str = "2026-12-19T23:22:55+00:00",
    gemini_traits_by_title: dict[str, dict[str, float]] | None = None,
    prior_warehouse: Path | None = None,
) -> dict[str, Any]:
    """Create one immutable inventory. Supply its predecessor to carry earlier splits.

    Only opaque identity membership and grader-specific exclusions carry over. The
    predecessor is never mutated or used to initialize a new spend allowance.
    """
    warehouse_db_path = warehouse_path(warehouse_db_path)
    if prior_warehouse is not None:
        prior_warehouse = warehouse_path(prior_warehouse)
        if warehouse_db_path == prior_warehouse:
            raise StageError("Use a fresh destination for a successor snapshot")
    as_of_dt = _parse_dt(as_of_iso)
    if as_of_dt is None:
        raise ValueError(f"Invalid as_of_iso: {as_of_iso!r}")
    min_res_dt = as_of_dt + datetime.timedelta(hours=12)

    cat_sha = sha256_file(catalog_db_path)
    snapshot_id = f"snap_{cat_sha[:12]}"

    cat = sqlite3.connect(catalog_db_path.resolve().as_uri() + "?mode=ro", uri=True)
    cat.row_factory = sqlite3.Row
    try:
        mcols = {r[1] for r in cat.execute("PRAGMA table_info(markets)").fetchall()}
        has_lifetime_vol = "lifetime_volume" in mcols
        has_rules_text = "rules_text" in mcols
        has_open_interest = "open_interest" in mcols

        select_cols = [
            "market_id", "source", "market_external_id", "market_title", "category",
            "llm_sport_category", "market_type", "group_id", "mutually_exclusive",
            "event_linked", "status", "resolution_date", "volume_24h",
        ]
        select_cols.append("lifetime_volume" if has_lifetime_vol else "NULL AS lifetime_volume")
        select_cols.append("rules_text" if has_rules_text else "NULL AS rules_text")
        select_cols.append("open_interest" if has_open_interest else "NULL AS open_interest")

        markets = cat.execute(f"SELECT {', '.join(select_cols)} FROM markets").fetchall()
        outcomes_by_mid: dict[int, list[tuple[str, str, float | None]]] = collections.defaultdict(list)
        total_outcomes = 0
        for row in cat.execute(
            "SELECT market_id, outcome_external_id, outcome_title, raw_probability FROM outcomes"
        ):
            total_outcomes += 1
            p_raw = row[3]
            p_val = float(p_raw) if p_raw is not None else None
            outcomes_by_mid[int(row[0])].append((str(row[1]), str(row[2] or ""), p_val))
    finally:
        cat.close()

    atoms: list[dict[str, Any]] = []
    kind_counts: dict[str, int] = collections.Counter()
    old_1450_count = 0
    valid_both_count = 0
    book_invalid_reasons: dict[str, int] = collections.Counter()
    taste_invalid_reasons: dict[str, int] = collections.Counter()

    for m in markets:
        mid = int(m["market_id"])
        source = str(m["source"])
        ext_id = str(m["market_external_id"])
        title = str(m["market_title"] or "").strip()
        category = m["category"]
        llm_cat = m["llm_sport_category"]
        group_id = m["group_id"]
        event_linked = int(m["event_linked"] or 0)
        res_date_raw = m["resolution_date"]
        res_dt = _parse_dt(res_date_raw)
        days_to_res = (
            round((res_dt - as_of_dt).total_seconds() / 86400.0, 4)
            if res_dt is not None
            else None
        )
        vol_24h = float(m["volume_24h"]) if m["volume_24h"] is not None else None
        lifetime_vol = float(m["lifetime_volume"]) if m["lifetime_volume"] is not None else None
        rules_text = m["rules_text"]
        open_interest = float(m["open_interest"]) if m["open_interest"] is not None else None

        outs = outcomes_by_mid.get(mid, [])
        outcome_count = len(outs)
        outcome_names = [o[1] for o in outs]
        priced = [(o[0], o[1], o[2]) for o in outs if o[2] is not None and 0.0 <= o[2] <= 1.0]

        is_crypto = int(_is_crypto(title, category, llm_cat))
        is_short_non_will = 1 if not _QUESTION_START_RE.match(title) else 0
        past_stale = (res_dt is not None and res_dt <= min_res_dt) or _has_past_date_in_title(
            title, as_of_dt
        )
        taste_valid, taste_reason = _check_taste(title)

        twin_id = _make_twin_equivalence_id(title)
        entail_id = _make_entailment_group_id(title, group_id)
        alias_id = _make_alias_subject_id(title)

        # Source labels determine the side, even if an outcome is unpriced.
        # Two named contestants are still a field. Never infer Yes from rank.
        labels = [name.strip().casefold() for name in outcome_names]
        unique_labels = set(labels)
        binary_labels = {"yes", "no"}
        is_field = not unique_labels.issubset(binary_labels)
        ambiguous = (
            not labels or "" in unique_labels or len(unique_labels) != len(labels)
            or (is_field and not unique_labels.isdisjoint(binary_labels))
            or any(p is not None and not 0 <= p <= 1 for _, _, p in outs)
        )
        is_yes_no = False
        p_market: float | None = None
        field_top2_closeness: float | None = None
        field_entropy: float | None = None
        book_valid = 1
        book_reason: str | None = None

        if is_field:
            atom_kind = "field_market"
            probs_desc = sorted([p for _, _, p in priced], reverse=True)
            p1 = probs_desc[0] if probs_desc else 0.0
            p2 = probs_desc[1] if len(probs_desc) > 1 else 0.0
            p_market = p1 if probs_desc else None
            field_top2_closeness = round(p2 / p1, 6) if p1 > 0 else None
            field_entropy = _compute_shannon_entropy_norm(probs_desc)
            prob_sum = sum(probs_desc)
            if ambiguous:
                book_valid, book_reason = 0, "ambiguous_labels_or_prices"
            elif len(priced) < 2:
                book_valid, book_reason = 0, "insufficient_priced_contenders"
            elif is_crypto:
                book_valid, book_reason = 0, "crypto"
            elif past_stale:
                book_valid, book_reason = 0, "past_or_stale"
            elif p_market is None or not (0.005 <= p_market <= 0.985):
                book_valid, book_reason = 0, "prob_out_of_bounds"
            elif prob_sum < 0.60:
                book_valid, book_reason = 0, "field_sum_too_low"
            elif _HAS_FMQ and range_ladder_missing_middle is not None and range_ladder_missing_middle(outcome_names, None):
                book_valid, book_reason = 0, "range_ladder_missing_middle"
        else:
            atom_kind = "binary_market"
            yes_no_map = {n.strip().lower(): p for _, n, p in priced}
            if ambiguous:
                book_valid, book_reason = 0, "ambiguous_labels_or_prices"
            elif "yes" in yes_no_map and "no" in yes_no_map:
                is_yes_no = True
                p_yes, p_no = yes_no_map["yes"], yes_no_map["no"]
                p_market = p_yes
                overround = p_yes + p_no
                if not (0.85 <= overround <= 1.18):
                    book_valid, book_reason = 0, "binary_overround_invalid"
            elif len(priced) == 1 and "yes" in yes_no_map:
                is_yes_no = True
                p_market = yes_no_map["yes"]
            elif "no" in yes_no_map:
                p_market = 1.0 - yes_no_map["no"]
            else:
                p_market = None

            if book_valid:
                if is_crypto:
                    book_valid, book_reason = 0, "crypto"
                elif past_stale:
                    book_valid, book_reason = 0, "past_or_stale"
                elif p_market is None or not (0.005 <= p_market <= 0.985):
                    book_valid, book_reason = 0, "prob_out_of_bounds"

        # old_1450_eligible: non-crypto, future, binary Yes/No starting with Will/Does/Is/etc.,
        # 0.05 <= p <= 0.95, volume_24h > 0, not game_prop.
        old_1450 = int(
            (not is_field)
            and is_yes_no
            and (not is_crypto)
            and (not past_stale)
            and (not is_short_non_will)
            and (str(category or "").lower() != "game_prop")
            and (p_market is not None and 0.05 <= p_market <= 0.95)
            and (vol_24h is not None and vol_24h > 0)
        )
        old_1450_count += old_1450
        if book_valid and taste_valid:
            valid_both_count += 1
        elif not book_valid:
            book_invalid_reasons[book_reason or "unknown"] += 1
        if not taste_valid:
            taste_invalid_reasons[taste_reason or "unknown"] += 1

        d_score, d_qclass, d_skey = _compute_discover_replay(
            title, llm_cat, outcome_names, ext_id, p_market, vol_24h, days_to_res
        )
        atom_id = f"{'fld' if is_field else 'bin'}:{source}:{ext_id}"
        kind_counts[atom_kind] += 1
        atoms.append(
            {
                "atom_id": atom_id,
                "snapshot_id": snapshot_id,
                "market_id": mid,
                "source": source,
                "external_id": ext_id,
                "parent_group_id": group_id,
                "atom_kind": atom_kind,
                # Keep the complete board for the display decision. The model
                # still gets its original raw score, never the opposite quote.
                "source_quotes_json": json.dumps({
                    "exclusive": str(m["mutually_exclusive"]).lower() in ("true", "t", "1"),
                    "rows": [(name.strip(), price) for _, name, price in outs],
                }, allow_nan=False) if book_valid else None,
                "raw_title": title,
                "canonical_proposition": title,
                "rules_text": rules_text,
                "category": category,
                "llm_sport_category": llm_cat,
                "p_market": p_market,
                "bid_ask_spread": None,
                "lifetime_volume": lifetime_vol,
                "volume_24h": vol_24h,
                "open_interest": open_interest,
                "event_linked": event_linked,
                "outcome_count": outcome_count,
                "field_top2_closeness": field_top2_closeness,
                "field_entropy": field_entropy,
                "resolution_date": res_date_raw,
                "days_to_resolution": days_to_res,
                "is_crypto": is_crypto,
                "is_short_non_will": is_short_non_will,
                "old_1450_eligible": old_1450,
                "book_valid": book_valid,
                "book_invalid_reason": book_reason,
                "taste_valid": taste_valid,
                "taste_invalid_reason": taste_reason,
                "discover_incumbent_score": d_score,
                "discover_quality_class": d_qclass,
                "discover_story_key": d_skey,
                "discover_rank": None,
                "twin_equivalence_id": twin_id,
                "entailment_group_id": entail_id,
                "alias_subject_id": alias_id,
                "_cluster_norm": _norm_basic(title),
                "_cluster_cat": str(llm_cat or category or "other").lower(),
            }
        )

        # Emit field_outcome_leg atoms for clean multi-outcome fields (top 12 by prob).
        if is_field and book_valid:
            clean_legs = [
                (o_ext, o_name.strip(), p_leg)
                for o_ext, o_name, p_leg in priced
                if o_name.strip()
                and o_name.strip().lower() not in _GENERIC_LEG_NAMES
                and not _NON_ENTITY_LEG_RE.search(o_name.strip())
                and 0.015 <= p_leg <= 0.985
            ]
            clean_legs.sort(key=lambda x: (-x[2], x[1]))
            # A favorite above the independent leg ceiling is still part
            # of its parent board. Keep its split and exclusion identities
            # without promoting it to a playable leg or using a model slot.
            visible = [o for o in clean_legs if o[2] > 0.95][:5]
            independent = [o for o in clean_legs if o[2] <= 0.95][:12]
            for o_ext, o_name, p_leg in visible + independent:
                display_only = p_leg > 0.95
                leg_prop = f"{o_name} — {title}"
                leg_taste_valid, leg_taste_reason = _check_taste(leg_prop)
                leg_score, leg_qclass, leg_skey = _compute_discover_replay(
                    leg_prop, llm_cat, [o_name], f"{ext_id}:{o_ext}", p_leg, vol_24h, days_to_res
                )
                leg_id = f"leg:{source}:{ext_id}:{sha256_text(o_ext or o_name)[:10]}"
                kind_counts["field_outcome_leg"] += 1
                if display_only:
                    book_invalid_reasons["parent_display_only"] += 1
                elif leg_taste_valid:
                    valid_both_count += 1
                else:
                    taste_invalid_reasons[leg_taste_reason or "unknown"] += 1
                atoms.append(
                    {
                        "atom_id": leg_id,
                        "snapshot_id": snapshot_id,
                        "market_id": mid,
                        "source": source,
                        "external_id": f"{ext_id}:{o_ext}",
                        "parent_group_id": group_id or f"{source}:{ext_id}",
                        "atom_kind": "field_outcome_leg",
                        "raw_title": o_name,
                        "canonical_proposition": leg_prop,
                        "rules_text": rules_text,
                        "category": category,
                        "llm_sport_category": llm_cat,
                        "p_market": p_leg,
                        "bid_ask_spread": None,
                        "lifetime_volume": lifetime_vol,
                        "volume_24h": vol_24h,
                        "open_interest": open_interest,
                        "event_linked": event_linked,
                        "outcome_count": outcome_count,
                        "field_top2_closeness": field_top2_closeness,
                        "field_entropy": field_entropy,
                        "resolution_date": res_date_raw,
                        "days_to_resolution": days_to_res,
                        "is_crypto": is_crypto,
                        "is_short_non_will": 1,
                        "old_1450_eligible": 0,
                        "book_valid": int(not display_only),
                        "book_invalid_reason": "parent_display_only" if display_only else None,
                        "source_quotes_json": None,
                        "taste_valid": leg_taste_valid,
                        "taste_invalid_reason": leg_taste_reason,
                        "discover_incumbent_score": leg_score,
                        "discover_quality_class": leg_qclass,
                        "discover_story_key": leg_skey,
                        "discover_rank": None,
                        "twin_equivalence_id": _make_twin_equivalence_id(leg_prop),
                        "entailment_group_id": entail_id,
                        "alias_subject_id": _make_alias_subject_id(o_name) or alias_id,
                        "_cluster_norm": _norm_basic(title),
                        "_cluster_cat": str(llm_cat or category or "other").lower(),
                    }
                )

    # Assign Discover ranks across valid atoms (descending incumbent score).
    ranked_indices = sorted(
        (i for i, a in enumerate(atoms) if a["book_valid"] and a["taste_valid"]),
        key=lambda i: atoms[i]["discover_incumbent_score"],
        reverse=True,
    )
    for rank, idx in enumerate(ranked_indices, 1):
        atoms[idx]["discover_rank"] = rank

    # Fast Union-Find story clustering over market-level atoms (legs inherit parent market cluster).
    mkt_indices = [i for i, a in enumerate(atoms) if a["atom_kind"] in ("binary_market", "field_market")]
    uf = _UnionFind(len(mkt_indices))
    trigram_sets: list[frozenset[str]] = []
    trigram_index: dict[tuple[str, str], list[int]] = collections.defaultdict(list)

    for pos, a_idx in enumerate(mkt_indices):
        a = atoms[a_idx]
        tgs = _trigrams_for_text(a["_cluster_norm"])
        trigram_sets.append(tgs)
        cat_k = a["_cluster_cat"]
        for tg in tgs:
            trigram_index[(cat_k, tg)].append(pos)

    # Inverted trigram Jaccard >= 0.60 within same category (skip ultra-common trigrams df > 50).
    for _key, posting in trigram_index.items():
        if len(posting) < 2 or len(posting) > 50:
            continue
        for p_i in range(len(posting)):
            u = posting[p_i]
            su = trigram_sets[u]
            if not su:
                continue
            for p_j in range(p_i + 1, len(posting)):
                v = posting[p_j]
                if uf.find(u) == uf.find(v):
                    continue
                sv = trigram_sets[v]
                inter = len(su & sv)
                if inter * 5 >= 3 * (len(su) + len(sv) - inter):  # Jaccard >= 0.60
                    uf.union(u, v)

    if not mkt_indices:
        raise StageError("Cannot commit an empty inventory")
    predecessor, membership, carried = _assign_stories(
        atoms, mkt_indices, uf, prior_warehouse, as_of_dt
    )
    distinct_clusters = {a["story_cluster_id"] for a in atoms}
    sealed_clusters = {a["story_cluster_id"] for a in atoms if a["is_sealed_eval"]}

    # Persist into warehouse SQLite.
    conn = init_warehouse(warehouse_db_path)
    try:
        atom_cols = [
            "atom_id", "snapshot_id", "market_id", "source", "external_id", "parent_group_id",
            "atom_kind", "raw_title", "canonical_proposition", "rules_text", "category",
            "llm_sport_category", "p_market", "bid_ask_spread", "lifetime_volume", "volume_24h",
            "open_interest", "event_linked", "outcome_count", "source_quotes_json", "field_top2_closeness",
            "field_entropy", "resolution_date", "days_to_resolution", "is_crypto",
            "is_short_non_will", "old_1450_eligible", "book_valid", "book_invalid_reason",
            "taste_valid", "taste_invalid_reason", "discover_incumbent_score",
            "discover_quality_class", "discover_story_key", "discover_rank",
            "twin_equivalence_id", "entailment_group_id", "story_cluster_id",
            "alias_subject_id", "cv_fold", "is_sealed_eval",
        ]
        atom_placeholders = ",".join("?" for _ in atom_cols)

        # Attach cached Gemini Decision 2 continuous traits into atom_semantics.
        traits_attached = 0
        sem_rows: list[tuple[Any, ...]] = []
        if gemini_traits_by_title:
            for a in atoms:
                th = sha256_text(a["raw_title"].strip())
                fk = f"fun:{a['source']}:{a['external_id']}"
                vec = (
                    gemini_traits_by_title.get(a["atom_id"])
                    or gemini_traits_by_title.get(th)
                    or gemini_traits_by_title.get(fk)
                )
                if not isinstance(vec, dict):
                    continue
                traits_attached += 1
                sem_rows.append(
                    (
                        a["atom_id"],
                        "cached-gemini-decision-2-v1",
                        float(vec["familiarity"]) if "familiarity" in vec else None,
                        float(vec["stakes"]) if "stakes" in vec else None,
                        float(vec["novelty"]) if "novelty" in vec else None,
                        float(vec["curiosity"]) if "curiosity" in vec else None,
                        float(vec["conversation"]) if "conversation" in vec else None,
                        float(vec["intuition"]) if "intuition" in vec else None,
                        float(vec["specificity"]) if "specificity" in vec else None,
                        float(vec["surprise"]) if "surprise" in vec else None,
                        json.dumps(vec, sort_keys=True),
                    )
                )

        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if any(
                conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                for table in (
                    "catalog_snapshots",
                    "market_atoms",
                    "atom_semantics",
                    "unified_judgments",
                    "prospective_predictions",
                    "spend_ledger",
                )
            ):
                raise StageError(
                    "Immutable inventory. Use a new warehouse and prior_warehouse"
                )
            conn.execute("""CREATE TABLE story_membership (
                identity_digest BLOB PRIMARY KEY CHECK(length(identity_digest)=32),
                story_cluster_id TEXT NOT NULL,
                cv_fold INTEGER,
                is_sealed_eval INTEGER NOT NULL,
                CHECK ((is_sealed_eval=1 AND cv_fold IS NULL) OR
                       (is_sealed_eval=0 AND cv_fold IS NOT NULL AND cv_fold BETWEEN 0 AND 4))
            ) WITHOUT ROWID""")
            conn.executemany("INSERT INTO story_membership VALUES(?,?,?,?)", membership)
            conn.execute(
                """
                INSERT INTO catalog_snapshots
                (snapshot_id, exported_at, source_db_sha256, total_markets, total_outcomes, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    as_of_iso,
                    cat_sha,
                    len(markets),
                    total_outcomes,
                    f"source={catalog_db_path.name}",
                ),
            )
            conn.executemany(
                f"INSERT INTO market_atoms({','.join(atom_cols)}) VALUES({atom_placeholders})",
                [tuple(a[c] for c in atom_cols) for a in atoms],
            )
            if sem_rows:
                conn.executemany(
                    """
                    INSERT INTO atom_semantics(
                        atom_id, model_version,
                        familiarity_score, stakes_score, novelty_score, curiosity_score,
                        conversation_score, intuition_score, specificity_score, surprise_score,
                        cached_8_traits_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    sem_rows,
                )

            summary = {
                "snapshot_id": snapshot_id,
                "source_db_sha256": cat_sha,
                "total_markets": len(markets),
                "total_outcomes": total_outcomes,
                "total_atoms": len(atoms),
                "outcome_policy": "source_quotes_v2",
                "atom_counts_by_kind": dict(kind_counts),
                "old_1450_eligible": old_1450_count,
                "book_and_taste_valid_atoms": valid_both_count,
                "book_and_taste_valid_markets": sum(
                    1
                    for a in atoms
                    if a["atom_kind"] in ("binary_market", "field_market")
                    and a["book_valid"]
                    and a["taste_valid"]
                ),
                "book_invalid_reasons": dict(book_invalid_reasons.most_common()),
                "taste_invalid_reasons": dict(taste_invalid_reasons.most_common()),
                "distinct_story_clusters": len(distinct_clusters),
                "sealed_vault_clusters": len(sealed_clusters),
                "dev_clusters": len(distinct_clusters) - len(sealed_clusters),
                "cached_traits_attached": traits_attached,
                "used_feed_market_quality": _HAS_FMQ,
            }
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if predecessor is not None:
                summary["prior_offers_digest"] = sha256_json(carried)
                conn.execute("INSERT INTO run_metadata VALUES(?,?,?)",
                             ("prior_offers_v1", json.dumps(carried), now_iso))
                conn.execute(
                    "INSERT INTO run_metadata VALUES(?,?,?)",
                    ("prior_snapshot_id", json.dumps(predecessor), now_iso),
                )
            conn.execute(
                "INSERT INTO run_metadata VALUES(?,?,?)",
                ("story_membership_v1", json.dumps(_registry_digest(conn)), now_iso),
            )
            conn.execute(
                "INSERT INTO run_metadata(key, value_json, updated_at) VALUES(?, ?, ?)",
                ("atomize_summary", json.dumps(summary, sort_keys=True), now_iso),
            )
        return summary
    finally:
        conn.close()
