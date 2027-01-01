"""Semantic combination engine for the Bain Luck discovery research loop.

Implements:
- Stage 0 hard anti-redundancy veto (``forbidden_pair``)
- 5 inverted indices + 6 candidate-generation operators (G1, G1b, G2, G3, G4, G5a/b, G6)
- Two-stage scoring & entity/atom diversity selection
- Bain Luck copy-ban-compliant card compiler (no leaked percentages in prompts!)
- Builder B / E ``W1`` 5-button rubric forecast (#14083)
- Historical combination redundancy auditor
"""

from __future__ import annotations

import heapq
import itertools
import json
import math
import operator
import random
import re
import sqlite3
import sys
import unicodedata
from array import array
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from .atomize import _ALIAS_PATTERNS
from .club_codes import CLUB_CODES, PLACE_CODES, code_of, halves, homes
from .gemini_adapter import has_number_literal
from .schema import ComboCandidate, sha256_text
from .split_guard import excluded_stories, subject_key, subject_keys

# ---------------------------------------------------------------------------
# Copy-ban & lexical constants
# ---------------------------------------------------------------------------

_COPY_BAN_WORDS_RE = re.compile(
    r"\b(?:questions?|kalshi|polymarket|venues?|bets?|betting|traders?|stale|odds|wagers?|gambl(?:e|ing))\b",
    re.IGNORECASE,
)

_PCT_TOKEN_RE = re.compile(r"\s*\(?\s*\d+(?:\.\d+)?\s*%\s*\)?")

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "before", "between", "by",
        "can", "did", "do", "does", "during", "end", "for", "from", "get", "go",
        "has", "have", "he", "her", "his", "how", "in", "into", "is", "it",
        "its", "jan", "january", "feb", "february", "mar", "march", "apr",
        "april", "may", "jun", "june", "jul", "july", "aug", "august", "sep",
        "september", "oct", "october", "nov", "november", "dec", "december",
        "more", "next", "no", "not", "of", "on", "or", "out", "over", "per",
        "she", "than", "that", "the", "their", "them", "they", "this", "to",
        "under", "up", "us", "was", "were", "what", "when", "where", "which",
        "who", "will", "with", "year", "yes", "2024", "2025", "2026", "2027",
        "2028", "2029", "2030", "31", "30", "1", "market", "u.s.", "united",
        "states",
    }
)

_SPORTS_HIERARCHY_PREDICATES = frozenset({"playoff_qualification", "championship_winner"})
_SPORTS_HIERARCHY_RE = re.compile(
    r"\b(?:playoffs?|postseason|conference|division|afc|nfc|al\s+pennant|nl\s+pennant|"
    r"finals|super\s+bowl|world\s+series|stanley\s+cup|championship|title)\b",
    re.IGNORECASE,
)

_AWARD_BODY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("oscar", re.compile(r"\b(?:oscar|academy\s+award)\b", re.IGNORECASE)),
    ("golden_globe", re.compile(r"\bgolden\s+globe\b", re.IGNORECASE)),
    ("bafta", re.compile(r"\bbafta\b", re.IGNORECASE)),
    ("sag", re.compile(r"\b(?:sag\s+award|actor\s+award|screen\s+actors\s+guild)\b", re.IGNORECASE)),
    ("emmy", re.compile(r"\bemmy\b", re.IGNORECASE)),
    ("grammy", re.compile(r"\bgrammy\b", re.IGNORECASE)),
    ("tony", re.compile(r"\btony\s+award\b", re.IGNORECASE)),
    ("nobel", re.compile(r"\bnobel\b", re.IGNORECASE)),
    ("pulitzer", re.compile(r"\bpulitzer\b", re.IGNORECASE)),
    ("heisman", re.compile(r"\bheisman\b", re.IGNORECASE)),
    ("mvp", re.compile(r"\bmvp\b", re.IGNORECASE)),
    ("cy_young", re.compile(r"\bcy\s+young\b", re.IGNORECASE)),
    ("ballon_dor", re.compile(r"\bballon\s+d'?or\b", re.IGNORECASE)),
]

_AMBIGUOUS_CITY_RE = re.compile(r"\b(?:george\s+washington|washington\s+state|jordan\s+love|michael\s+jordan|miami\s*\(?oh)\b", re.IGNORECASE)
_TECH_JARGON_RE = re.compile(
    r"\b(?:h100|h200|b200|gb200|gpu|mmlu|gpqa|swe[\s-]bench|lmarena|bps|basis\s+points|"
    r"ebitda|gaap|pce|pmi|jolts|rotten\s+tomatoes|metacritic|arr\s*>|eps\b|yield\s+spread)\b",
    re.IGNORECASE,
)

# Founder-priority predicate labels for G1 cards
_PREDICATE_LABELS: dict[str, tuple[str, str]] = {
    "company_bankruptcy_distress": ("Which company faces bankruptcy first?", "Corporate distress watch"),
    "album_release": ("Which album drops first?", "Long-awaited album releases"),
    "celebrity_engagement": ("Which engagement happens first?", "Celebrity engagement watch"),
    "celebrity_pregnancy": ("Which baby announcement comes first?", "Celebrity family watch"),
    "movie_or_game_delay": ("Which release gets delayed?", "Release-date delay watch"),
    "award_win": ("Which award win is most likely?", "Major awards race"),
    "super_bowl_halftime_performer": ("Who is most likely to headline the halftime show?", "Super Bowl halftime contenders"),
    "presidential_campaign_launch": ("Who is most likely to launch a presidential run?", "2028 campaign launch watch"),
    "company_acquisition": ("Which acquisition is most likely to happen?", "Dealmaking watch"),
    "athlete_retirement": ("Which star is most likely to retire?", "Retirement watch"),
    "time_person_of_year": ("Who is most likely to be named Person of the Year?", "Year-end honors watch"),
    "math_conjecture_solved": ("Which unsolved math problem cracks first?", "Unsolved math milestones"),
    "artist_auction_record": ("Which artist is most likely to set an auction record?", "Fine-art auction watch"),
    "ipo_listing": ("Which company goes public first?", "IPO watch"),
    "ceo_or_coach_exit": ("Who is most likely to exit their top job?", "Leadership turnover watch"),
    "box_office_milestone": ("Which movie hits its box-office mark?", "Box-office milestones"),
    "space_mission": ("Which space milestone lands first?", "Space exploration watch"),
    "fed_rate_move": ("Which central bank move is most likely?", "Rate-decision watch"),
    "ai_model_leader": ("Which AI lab holds the top spot?", "AI frontier race"),
    "championship_winner": ("Which champion is most likely?", "Championship outlook"),
    "playoff_qualification": ("Which team makes the postseason?", "Playoff race"),
    "sports_player_milestone": ("Which player milestone lands?", "Star milestone watch"),
    "consumer_price_threshold": ("Which everyday price mark hits first?", "Checkout-lane price watch"),
    "city_snow_or_temp": ("Which city hits its weather mark?", "City weather watch"),
    "tax_or_bill_passed": ("Which law is most likely to pass?", "Policy & law watch"),
    "religion_or_absurd_tail": ("Which wild long shot is least unlikely?", "Extreme long-shot board"),
}

_GEO_DISPLAY_OVERRIDES = {
    "us:ny:nyc": "New York City",
    "us:ny:buffalo": "Buffalo",
    "us:ca:la": "Los Angeles",
    "us:ca:sf": "San Francisco",
    "us:ca:san_diego": "San Diego",
    "us:ca:sacramento": "Sacramento",
    "us:dc:washington": "Washington, D.C.",
    "us:nv:las_vegas": "Las Vegas",
    "us:mo:kansas_city": "Kansas City",
    "us:mo:st_louis": "St. Louis",
    "us:la:new_orleans": "New Orleans",
    "us:wi:green_bay": "Green Bay",
    "us:tn:nashville": "Nashville",
    "us:ut:salt_lake_city": "Salt Lake City",
    "us:ok:oklahoma_city": "Oklahoma City",
    "us:tx:san_antonio": "San Antonio",
    "us:ny": "New York",
    "us:ca": "California",
    "us:tx": "Texas",
    "us:fl": "Florida",
    "us:il": "Illinois",
    "us:pa": "Pennsylvania",
    "us:oh": "Ohio",
    "us:mi": "Michigan",
    "us:ga": "Georgia",
    "us:ma": "Massachusetts",
    "us:wa": "Washington",
    "us:co": "Colorado",
    "us:az": "Arizona",
    "us:mn": "Minnesota",
    "us:wi": "Wisconsin",
    "us:or": "Oregon",
    "us:tn": "Tennessee",
    "us:nv": "Nevada",
    "us:nc": "North Carolina",
    "us:nj": "New Jersey",
    "us:va": "Virginia",
    "us:ut": "Utah",
    "us:md": "Maryland",
    "us:in": "Indiana",
    "us:mo": "Missouri",
    "us:la": "Louisiana",
}

_MACRO_DISPLAY = {
    "sports": "Sports",
    "entertainment_celebrity": "Culture",
    "tech_ai": "Tech & AI",
    "politics_law": "Politics & Law",
    "economy_weather": "Economy & Weather",
    "science_weird_religion": "Science & Wild Cards",
}

_PREDICATE_G1_BLOCKLIST = frozenset({
    "general",
    "sports_general",
    "sports_player_milestone",
    "city_snow_or_temp",
})

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_LEXICAL_LIMIT = 0.48


def _tokens(text: str) -> set[str]:
    if not text:
        return set()
    raw = re.findall(r"[a-z0-9]+", text.lower())
    return {t for t in raw if len(t) >= 2 and t not in _STOPWORDS}


def _token_jaccard(t1: str, t2: str) -> float:
    return _set_jaccard(_tokens(t1), _tokens(t2))


def _set_jaccard(s1, s2):
    if not s1 or not s2:
        return 0.0
    return len(s1 & s2) / len(s1 | s2)


def _award_body(text: str) -> str | None:
    for name, pat in _AWARD_BODY_PATTERNS:
        if pat.search(text):
            return name
    return None


def _norm_entity(val: str | None) -> str:
    return (val or "").strip().lower()


def _subject_name(value):
    return subject_key(str(value or ""))


def _name_words(text):
    return frozenset(re.findall(r"[^\W_]+", text.casefold()))


def _spelling_key(text):
    return _subject_name(re.sub(r"^\s*the\s+", "", text, flags=re.IGNORECASE))


def _known_aliases():
    """Every spelling the atomizer folds into each canonical alias."""
    known = {}
    for pattern, canon in _ALIAS_PATTERNS:
        body = pattern.pattern.removeprefix(r"\b(?:").removesuffix(r")\b")
        names = [canon.replace("_", " "), *body.replace("\\", "").split("|")]
        known[_subject_name(canon)] = (
            {_spelling_key(n) for n in names}, [_name_words(n) for n in names]
        )
    return known


_KNOWN_ALIASES = _known_aliases()
_NO_SUBJECT = frozenset({
    "", "unknown", "none", "other", "na", "null", "nan", "nil", "various", "multiple", "unspecified", "notspecified",
    "tbd", "tba", "notapplicable", "nobody", "noone", "field", "thefield", "general", "misc",
    # a kind of subject, not one of them
    "someone", "anyone", "person", "people", "president", "primeminister", "ceo", "governor", "senator",
    "mayor", "king", "pope", "company", "thecompany", "team", "player", "club", "country", "government",
    "court", "party", "candidate", "winner", "film", "movie", "album", "song", "artist", "actor", "actress",
})
# Many unrelated subjects carry these words in their own full names.
_SHARED_ALIASES = frozenset({
    "unitedstates", "unitedkingdom", "newyorkcity", "sanfrancisco", "washingtondc",
    "artificialintelligence",
})
# Spellings in the alias table that are also the full name of something else. So is any
# one-word short form ("Chiefs", "SWIFT", "Eagles"): a rugby club, a bank network and a
# band. Alone they cannot say which one the member is, so they never link.
_AMBIGUOUS_SPELLINGS = frozenset({"oklahomacity"})
# Two or more clubs carry each of these, so two equal names may be two clubs.
_SHARED_NICKNAMES = frozenset({
    "bears", "bills", "blues", "broncos", "bulldogs", "cardinals", "chiefs", "cowboys", "devils", "dolphins",
    "eagles", "giants", "hawks", "heat", "hornets", "hurricanes", "jaguars", "jazz", "jets", "kings", "lions",
    "magic", "panthers", "pirates", "raiders", "rangers", "rockets", "royals", "saints", "sharks", "spartans",
    "stars", "storm", "suns", "thunder", "tigers", "titans", "trojans", "united", "warriors", "wild",
    "wildcats",
})


# Nicknames whose letters do not begin the full name. For keeping two names apart only.
_OTHER_FORMS = {
    "sixers": "76ers", "niners": "49ers", "wolves": "timberwolves", "canes": "hurricanes", "habs": "canadiens",
    "dubs": "warriors", "philly": "philadelphia", "cincy": "cincinnati", "barca": "barcelona", "avs": "avalanche", "isles": "islanders",
    "fins": "dolphins", "phins": "dolphins", "boys": "cowboys", "buccos": "pirates", "dbacks": "diamondbacks",
    "backs": "diamondbacks", "halos": "angels", "skins": "redskins", "vikes": "vikings", "bravos": "braves",
    "griz": "grizzlies", "wiz": "wizards", "pack": "packers",
    # one place spelled two ways
    "st": "saint", "ste": "sainte", "mt": "mount", "ft": "fort", "n": "north", "s": "south", "e": "east", "w": "west",
}
_SHORT_SPELLINGS = tuple(
    (re.compile(rf"\b{short}$", re.IGNORECASE), full)
    for short, full in (("A's", "Athletics"), ("O's", "Orioles"), ("M's", "Mariners"), ("D-?backs", "Diamondbacks"))
)
# Fans' words that more than one club answers to, with the clubs that do.
_SLANG = {
    "sox": ("sox red", "sox white"),
    "bolts": ("chargers", "lightning"),
    "birds": ("eagles", "falcons", "ravens", "cardinals", "seahawks", "orioles", "jays"),
    "bombers": ("yankees",),
}
_SINGULAR_NICKNAMES = frozenset({
    "heat", "magic", "jazz", "thunder", "wild", "avalanche", "lightning", "kraken", "mammoth",
})
# Places that end as a plural nickname does.
_PLACES_IN_S = frozenset({
    "angeles", "orleans", "minneapolis", "indianapolis", "annapolis", "dallas", "vegas", "louis", "memphis",
    "texas", "kansas", "arkansas", "illinois", "massachusetts", "paris", "athens", "columbus", "states", "cities",
    "falls", "springs", "rapids", "heights", "hills", "plains", "lakes", "rivers", "islands", "pines", "oaks",
    "shores", "woods", "fields", "gardens", "meadows", "sands", "keys", "waters", "bluffs", "corners", "mills",
    "parks", "gates", "bridges", "wells", "cross", "moines", "cruces", "christi", "wales", "cyprus", "honduras",
})
# A title that names a league gets the league as its alias, whichever club it is about.
_LEAGUE_ALIASES = frozenset({"nfl", "nba", "mlb", "nhl"})


def _without_article(name):
    """"the Comets" is the bare nickname, not a longer name."""
    return re.sub(r"^\s*the\s+(?=\S)", "", name, flags=re.IGNORECASE)


def _is_ambiguous(name, alias):
    primary = _subject_name(name)
    return primary in _AMBIGUOUS_SPELLINGS or (
        primary != alias and len(_name_words(_without_article(name))) < 2
    )


def _alias_role(member):
    """Resolve identity, not the raw alias: "same", "clue" or None.

    The atomizer aliases the first name it recognizes in a title, which may
    be a league, opponent, city or topic. "same" names the primary itself.
    "clue" is a possible name for it: exclude on it, never link on it. None
    names something else. Generated ent_ phrases are always clues, since a
    nickname and a venue look alike there.
    """
    alias = _subject_name(member.get("alias_subject_id"))
    if alias in ("", "unknown"):
        return None
    name = str(member.get("primary_entity") or "")
    primary = _subject_name(name)
    if primary in _NO_SUBJECT:
        return "clue"
    if alias == primary:
        return "same"
    if alias not in _KNOWN_ALIASES:
        return "clue"
    spellings, names = _KNOWN_ALIASES[alias]
    if _spelling_key(name) in spellings:
        return "clue" if _is_ambiguous(name, alias) else "same"
    # "Lakers" and "Donald J. Trump" may be the canonical subject. A shared
    # one-word nickname ("Valley Eagles") is not evidence of that.
    words, canon = _name_words(name), names[0]
    shortened = words and any(words <= n for n in names)
    extended = len(canon) > 1 and canon <= words and alias not in _SHARED_ALIASES
    return "clue" if shortened or extended else None


def _link_keys(member):
    """The only keys that may claim two members share a subject."""
    name = _without_article(_name(member))
    primary = _subject_name(name)
    # One letter names nothing by itself: C, C++ and C# are three languages.
    if not primary or primary in _NO_SUBJECT or primary in _SHARED_NICKNAMES:
        return set()
    # The key drops every sign and folds "ß". One that is part of a name ("Tarn+", a
    # "$" token) has to stay, or it links to the name without it.
    if signs := "".join(re.findall(r"[+#$!@*\u00df\u1e9e]", name)):
        return {primary + signs}
    if len(primary) < 2:
        return set()
    alias = _subject_name(member.get("alias_subject_id"))
    # A generated alias only repeats the words. A listed one says who they mean.
    if _alias_role(member) == "same" and (
        alias in _KNOWN_ALIASES or not _may_be_a_club(member, alias) or _club_nickname(name)
    ):
        return {primary, alias}
    if alias == primary and _may_be_a_club(member, alias):
        return set()
    if _may_be_a_club(member, alias) and not _club_nickname(name):
        # "Comets" or "New Pell" in a basketball title and in a hockey title are two
        # clubs. Half a club's name links only beside the same alias, never without one.
        return set() if alias in ("", "unknown") else {f"{primary}@{alias}"}
    return {primary}


# The entity type is the extractor's own word: "team", "sports_team", "politician".
_CLUB_KIND = re.compile(r"team|club|franchise")
_NOT_A_CLUB = re.compile(
    r"person|people|human|politician|athlete|player|coach|artist|actor|actress|musician|singer|celebrity|"
    r"author|director|executive|company|corporation|business|brand|product|film|movie|album|song|show|topic"
)


def _may_be_a_club(member, alias):
    kind = _norm_entity(member.get("primary_entity_type"))
    return bool(_CLUB_KIND.search(kind)) or (alias in _LEAGUE_ALIASES and not _NOT_A_CLUB.search(kind))


def _team_span(member):
    """Typed as a team or club itself: "team", "sports_team", "football club". Not "team owner"."""
    kind = _norm_entity(member.get("primary_entity_type"))
    return bool(re.search(r"(?:team|club|franchise)$", kind)) and not _NOT_A_CLUB.search(kind)


def _name(member):
    """A member's name, with a team's code back in the capitals its own title has.

    The check that a name is in its title does not look at case, so a title that says SFO
    or OKC Thunder can come back as "sfo" or "okc thunder". A code is a code only in
    capitals (club_codes.py). It is put back as the title writes it, and nothing else is
    changed. Two things have to hold. The span is typed as a team or club: a person's or a
    company's name is never touched. And the title itself has the code in capitals: a word
    the title writes small or as a name stays one ("no", "la", "ne", "Cal", "Utah").

    The title is the wording Tier 1 was given. For a field's option that is the option and
    its field's title together, and the code is most often in the field's title.
    """
    name = str(member.get("primary_entity") or "")
    given = str(member.get("canonical_proposition") or member.get("raw_title") or "")
    return _as_titled(name, given) if _team_span(member) else name


@lru_cache(maxsize=65536)
def _as_titled(name, title):
    spans = [
        m.group(0)
        for m in re.finditer(re.escape(name), title, flags=re.IGNORECASE)
        if not title[max(m.start() - 1, 0):m.start()].isalnum() and not title[m.end():m.end() + 1].isalnum()
    ]
    if name in spans:
        return name  # the title has it just as it is here

    def put_back(word):
        codes = [span[word.start():word.end()] for span in spans]
        return next((code for code in codes if code_of(code)), word.group(0))

    return re.sub(r"\S+", put_back, name)


def _club_words(name):
    """A club's place and nickname, spelled out: ("New Pell", "A's") is [New, Pell], athletics.

    Either half can be missing. A name with no nickname is all place.
    """
    text = _without_article(name).replace("\u2019", "'").strip()
    for short, full in _SHORT_SPELLINGS:
        text = short.sub(full, text)
    words = re.findall(r"[^\W_]+", text)
    if not words:
        return [], None
    place, last = words[:-1], words[-1].casefold()
    last = _OTHER_FORMS.get(last, last)
    if last == "sox" and place and place[-1].casefold() in ("red", "white"):
        # "sox red" is no short form of "reds".
        return place[:-1], f"sox {place[-1].casefold()}"
    plural = last.endswith("s") and last not in _PLACES_IN_S and len(last) >= 4
    if last in _SLANG or plural or last in _SINGULAR_NICKNAMES:
        return place, last
    return words, None


def _cut(word):
    return word.isupper() and len(word) < 4


def _club_nickname(name):
    """The nickname that ends a club's full name, or None when the name is not full.

    Clubs are plural but for a few. A name that ends any other way is taken for the
    place alone, which another club or another sport can share. A nickname alone, a
    place cut to its initials and fans' slang are not full either.
    """
    place, nickname = _club_words(name)
    return None if not place or nickname in _SLANG or any(map(_cut, place)) else nickname


def _one_nickname(a, b):
    """Whether one nickname may be the other cut short: Mavs, Timberwolves and Wolves."""
    if a in _SLANG or b in _SLANG:
        return a == b or a in _SLANG.get(b, ()) or b in _SLANG.get(a, ())
    short, long = sorted((a, b), key=len)
    stem = short.removesuffix("s")
    return short == long or (len(stem) >= 3 and long.startswith(stem)) or (
        len(short) >= 5 and long.endswith(short)
    )


def _place_fits(words, club):
    """Whether the words before a nickname, or alone, can be where a listed club plays.

    No words fit any club. A word may be cut short, as in "San Fran", "Phila." and "Okla. City".
    """
    code = code_of(" ".join(words))
    if code:
        tables = CLUB_CODES.values()
        return any(t.get(code) == club for t in tables) or halves(club)[0] in PLACE_CODES.get(code, ())
    said = [_OTHER_FORMS.get(w.casefold(), w.casefold()) for w in words]
    return any(
        _cut_short(said, [_OTHER_FORMS.get(w, w) for w in re.findall(r"[^\W_]+", home.casefold())])
        for home in homes(club)
    )


def _cut_short(said, home):
    """Every word said is a word of the place, whole or cut after three letters or more.

    The cut is of the word as it is written. "Saints" is not "Saint" Louis, and "Angels"
    is not Los "Angeles".
    """
    left = list(home)
    for word in said:
        match = next((w for w in left if w == word or (len(word) >= 3 and w.startswith(word))), None)
        if match is None:
            return False
        left.remove(match)
    return True


@lru_cache(maxsize=65536)
def _clubs_meant(name, league):
    """Every club of the four leagues a name can mean, from its code, place, nickname or both.

    Empty when the list does not account for the name. In a title that names a league the
    clubs are that league's.
    """
    text = _without_article(name).replace("\u2019", "'").replace(".", "").strip()
    for short, full in _SHORT_SPELLINGS:
        text = short.sub(full, text)
    words = re.findall(r"[^\W_]+", text)
    if not words:
        return frozenset()
    last = _OTHER_FORMS.get(words[-1].casefold(), words[-1].casefold())
    # A code is no short nickname: CAR is Carolina, not the Cards.
    whole_code = bool(code_of(text))
    found = set()
    for club in {c for key, t in CLUB_CODES.items() if league in (key, "") for c in t.values()}:
        nickname = halves(club)[1].casefold()
        tail = len(nickname.split())
        if " ".join(words[-tail:]).casefold() == nickname:
            place = words[:-tail]
        elif not whole_code and (last, nickname) != ("kings", "vikings") and _one_nickname(_club_words(nickname)[1], last):
            place = words[:-1]
        else:
            place = words
        if _place_fits(place, club):
            found.add(club)
    return frozenset(found)


def _league(member):
    alias = _subject_name(member.get("alias_subject_id"))
    return alias if alias in _LEAGUE_ALIASES else ""


def _listed_clubs(member):
    """The listed clubs a member can be. AZ the company is no club, whatever its letters."""
    if _not_a_club(member):
        return frozenset()
    return _clubs_meant(_name(member), _league(member))


def _listed_apart(a, b):
    """True or False when the list settles whether two members are two clubs, None when not."""
    ours, theirs = _listed_clubs(a), _listed_clubs(b)
    if not ours or not theirs:
        return None
    if ours & theirs:
        return False
    if not _league(a) and not _league(b):
        # "Miami" and "the Hurricanes" may be a club of neither list. A code is a pro club's.
        halved = [_club_words(str(m.get("primary_entity") or "")) for m in (a, b)]
        codes = [code_of(_name(m)) for m in (a, b)]
        if not any(codes) and any(not halved[i][1] and not halved[1 - i][0] for i in (0, 1)):
            return False
    return True


def _not_a_club(member):
    return bool(_NOT_A_CLUB.search(_norm_entity(member.get("primary_entity_type"))))


def _readings(member, beside=None):
    """The names a member may go by beside one the list does not account for.

    A code is spelled out as its clubs. Unless its own league has it, it may be neither
    ("POR" beside "Portugal"), so it is also read as it stands. Beside a company or a
    person it is only read as it stands: ATL is not "Atlanta" in "Atlanta Labs".
    """
    name = _without_article(_name(member))
    if _not_a_club(member) or (beside is not None and _not_a_club(beside)):
        return [name]
    code = code_of(name)
    clubs = sorted(_listed_clubs(member)) if code else []
    if clubs and _league(member):
        return clubs
    # With no league named, CHI may be a club of that city on no list.
    return [*clubs, *sorted(PLACE_CODES.get(code, ())), name]


def _unlisted_code_fits(code, name):
    """Whether a code can stand for a name, for clubs on no list: a soccer club, a college.

    The four leagues' clubs never come here: their codes are looked up (club_codes.py).
    Nothing is guessed from letters inside a word. A code fits a name whose words begin
    with its letters, one each: NP and NPF are both New Pell and New Pell Foxes. It fits
    one word that begins with all of it: POR and Portugal, or NP and NPF. The caller tries
    it both ways round.
    """
    code = code.casefold()
    if len(name) == 1:
        return name[0].casefold().startswith(code)
    initials = "".join(w if _cut(w) else w[0] for w in name).casefold()
    return code.startswith(initials) or (len(code) > 1 and initials.startswith(code))


def _one_club(a, b):
    """Two spellings that may be one club, however much of either name is there.

    What both give has to agree: related nicknames, and places by their words or codes.
    A person is never a club: "Tessa J. Brooks" has no place code and no nickname.
    """
    if _not_a_club(a) or _not_a_club(b):
        return False
    clubs = [_may_be_a_club(m, _subject_name(m.get("alias_subject_id"))) for m in (a, b)]
    return any(_one_club_name(x, y, clubs) for x in _readings(a) for y in _readings(b))


def _one_club_name(a, b, clubs):
    (place_a, nick_a), (place_b, nick_b) = _club_words(a), _club_words(b)
    one, two = (Counter(w.casefold() for w in place) for place in (place_a, place_b))
    if nick_a and nick_b:
        if not _one_nickname(nick_a, nick_b):
            return False
        # A missing place or a code ("NP", "CLE") cannot tell related nicknames apart.
        coded = any(map(_cut, (*place_a, *place_b)))
        return coded or not one - two or not two - one
    if all(clubs) and bool(nick_a) != bool(nick_b) and not (place_a and place_b):
        return True  # "New Pell" and "the Foxes" share nothing to tell them apart by
    if not any(clubs):
        return False
    for place, nick, other in ((place_a, nick_a, place_b), (place_b, nick_b, place_a)):
        if place and not nick and len(other) == 1 and _cut(other[0]) and _unlisted_code_fits(other[0], place):
            return True  # "New Pell" and "NP Foxes"
    # One of them may be a code and nothing else, for the place or for the whole name.
    whole = [re.findall(r"[^\W_]+", name) for name in (a, b)]
    return any(
        len(whole[i]) == 1 and _cut(whole[i][0]) and whole[1 - i] and _unlisted_code_fits(whole[i][0], whole[1 - i])
        for i in (0, 1)
    )


def _story(member):
    """The story a member may not share with another member of its card.

    The stored cluster is also the split between development and sealed rows, so it
    joins on any shared alias and every market that names one league is one cluster.
    That keeps the split safe and is left alone. Inside such a cluster two clubs are
    two stories, told apart by the nickname that ends a full name: no two clubs of one
    of these leagues share it, however the place before it is spelled. A name that is
    only a place or only a nickname could be the other club, so it stays in the
    league's story.
    """
    cluster = member.get("story_cluster_id")
    if not cluster or _subject_name(member.get("alias_subject_id")) not in _LEAGUE_ALIASES:
        return cluster
    listed = sorted(_listed_clubs(member))
    nickname = listed[0].casefold() if listed else _club_nickname(_name(member))
    return f"{cluster}|{nickname}" if nickname else cluster


def subject_tokens(member: dict[str, Any]) -> frozenset[str]:
    """Bind both the warehouse alias and normalized display spelling.

    A punctuation variant cannot create another contender or get another
    exposure. The display name remains useful when either alias is missing.
    For exclusion only: a shared token is never a factual link (_link_keys).
    """
    cluster = member.get("_screen_cluster")
    extra = frozenset({"entity_cluster:" + cluster}) if cluster else frozenset()
    return extra | frozenset(
        token
        for key in ("alias_subject_id", "primary_entity")
        if key == "primary_entity" or _alias_role(member)
        for token in subject_keys(member.get(key)) if token != "unknown"
    )


def _subject(member):
    return _subject_name(member.get("alias_subject_id" if _alias_role(member) else "primary_entity"))


def _bare_words(name):
    name = unicodedata.normalize("NFKD", name)
    if _subject_name(name) in _NO_SUBJECT:
        return Counter()
    bare = "".join(ch for ch in name if not unicodedata.combining(ch))
    return Counter(_OTHER_FORMS.get(w, w) for w in re.findall(r"[^\W_]+", bare.casefold()))


def _may_shorten(words, other):
    """Every word begins a different word of the other name: "Mavs", "Steph Tarn"."""
    left = list(other.elements())
    for word in words.elements():
        stem = word.removesuffix("s") if len(word) > 3 else word
        match = next((w for w in left if w == word or (len(stem) >= 3 and w.startswith(stem))), None)
        if match is None:
            return False
        left.remove(match)
    return True


def _short_form(a, b):
    """Whether one name's words may be the other's cut short.

    A team's code has to be a whole word of it as it stands: DEN does not begin Denzel.
    """
    whole = any(code_of(_name(m)) and _may_be_a_club(m, _league(m)) for m in (a, b))
    for x in _readings(a, b):
        for y in _readings(b, a):
            one, two = _bare_words(x), _bare_words(y)
            if not one or not two:
                continue
            if (not one - two or not two - one) if whole else (_may_shorten(one, two) or _may_shorten(two, one)):
                return True
    return False


def _distinct_subjects(members):
    """No shared token, and no name that may be the short form of another's.

    "Mavericks" and "Dallas Mavericks", or one name with and without its accents, may be
    one subject. That is enough to keep them apart from each other. It links nothing.
    """
    members = list(members)
    for i, a in enumerate(members):
        for b in members[:i]:
            if subject_tokens(a) & subject_tokens(b):
                return False
            apart = _listed_apart(a, b)
            if apart is None:
                apart = not _one_club(a, b) and not _short_form(a, b)
            if not apart:
                return False
    return True


def _sanitize_copy(text: str, *, strip_pct: bool = False) -> str:
    s = (text or "").strip()
    if strip_pct:
        s = _PCT_TOKEN_RE.sub("", s)
    # Replace any banned word cleanly without leaving broken grammar.
    replacements = {
        "questions": "picks",
        "question": "pick",
        "kalshi": "market",
        "polymarket": "market",
        "venues": "sources",
        "venue": "source",
        "betting": "forecasting",
        "bets": "calls",
        "bet": "call",
        "traders": "forecasters",
        "trader": "forecaster",
        "stale": "dated",
        "odds": "chances",
        "wagers": "calls",
        "wager": "call",
        "gambling": "forecasting",
        "gamble": "forecast",
    }

    def _sub(match: re.Match[str]) -> str:
        w = match.group(0)
        rep = replacements.get(w.lower(), "")
        if not rep:
            return ""
        return rep.capitalize() if w[0].isupper() else rep

    s = _COPY_BAN_WORDS_RE.sub(_sub, s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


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

_STOCK_STRIKE_RE = re.compile(
    r"\b(?:close|finish|trade|hit)\s+(?:above|below|\(high\)|\(low\))\s+\$|"
    r"\([A-Z]{2,5}\)\s*(?:close|hit|above|below|in\s+)",
    re.IGNORECASE,
)

_ARREST_RE = re.compile(r"\barrest(?:ed)?\b", re.IGNORECASE)

_GAME_SPREAD_OR_MATCHUP_RE = re.compile(
    r"\b(?:spread|o/u|over/under|1h\b|2h\b|halftime\s+result|moneyline|btts)\b|\bvs\.?\s+",
    re.IGNORECASE,
)

_EARNINGS_CALL_RE = re.compile(
    r"what\s+will\s+.+\s+say\s+during\s+their\s+next\s+earnings\s+call",
    re.IGNORECASE,
)


def _display_title(m: dict[str, Any]) -> str:
    """Return a self-contained display proposition (never bare single-word leg names)."""
    raw = str(m.get("raw_title") or "").strip()
    canon = str(m.get("canonical_proposition") or "").strip()
    if m.get("atom_kind") == "field_outcome_leg" and canon:
        if " — " in canon:
            leg, parent = canon.split(" — ", 1)
            parent_clean = parent.strip().rstrip("?").strip()
            leg_clean = leg.strip()
            if leg_clean and parent_clean:
                return f"{leg_clean} ({parent_clean})"
        return canon
    return raw or canon


def _clean_member_label(m: dict[str, Any], *, max_len: int = 86) -> str:
    raw = _display_title(m)
    # Strip trailing question mark only when embedding inside a phrase; keep neat.
    clean = _sanitize_copy(raw, strip_pct=True)
    if len(clean) > max_len:
        cut = clean[: max_len - 1].rsplit(" ", 1)[0]
        clean = cut + "…"
    return clean


def _short_phrase(m: dict[str, Any]) -> str:
    """Compact declarative phrase stripped of leading 'Will ' and trailing '?'."""
    s = _clean_member_label(m, max_len=78)
    s = re.sub(r"^Will\s+", "", s, flags=re.IGNORECASE)
    s = s.rstrip("?").strip()
    return s


def _format_geo(geo_key: str | None) -> str:
    if not geo_key:
        return "the same place"
    if geo_key in _GEO_DISPLAY_OVERRIDES:
        return _GEO_DISPLAY_OVERRIDES[geo_key]
    tail = geo_key.split(":")[-1].replace("_", " ").title()
    return tail


def _format_salient_num(unit: str | None, val: float | None) -> str:
    if val is None or not unit:
        return "the same number"
    is_int = abs(val - round(val)) < 1e-6
    if unit == "usd_per_unit":
        return f"${round(val)}" if is_int else f"${val:.2f}"
    if unit == "usd_major_milestone":
        if val >= 1e12:
            t = val / 1e12
            return f"${round(t)}T" if abs(t - round(t)) < 1e-6 else f"${t:.1f}T"
        if val >= 1e9:
            b = val / 1e9
            return f"${round(b)}B" if abs(b - round(b)) < 1e-6 else f"${b:.1f}B"
        if val >= 1e6:
            mm = val / 1e6
            return f"${round(mm)}M" if abs(mm - round(mm)) < 1e-6 else f"${mm:.1f}M"
        return f"${round(val):,}"
    if unit == "usd_price":
        return f"${round(val):,}" if is_int else f"${val:,.2f}"
    label_num = f"{round(val):,}" if is_int else f"{val:g}"
    unit_map = {
        "touchdowns": "touchdowns",
        "home_runs": "home runs",
        "points": "points",
        "goals": "goals",
        "oscars": "Oscars",
        "grammys": "Grammys",
        "emmys": "Emmys",
        "games_won": "wins",
        "inches": "inches",
        "degrees": "degrees",
        "bps": "bps",
        "rate_cuts": "rate cuts",
        "seats": "seats",
        "percent": "%",
    }
    u = unit_map.get(unit, "")
    return f"{label_num}{u}" if u == "%" else f"{label_num} {u}".strip()


def _within_margin(a, b, margin):
    """Compare the quoted decimal endpoints, including the exact boundary."""
    from decimal import Decimal

    gap = abs(a - b)
    if abs(gap - margin) > 1e-14:
        return gap < margin
    return abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal(str(margin))


def _atom_prob(m: dict[str, Any]) -> float:
    p = m.get("p_market")
    if p is None:
        return 0.5
    return float(p)


def _atom_fam(m: dict[str, Any]) -> float:
    f = m.get("familiarity_score")
    return float(f) if f is not None else 1.5


def _atom_stakes(m: dict[str, Any]) -> float:
    s = m.get("stakes_score")
    return float(s) if s is not None else 1.5


def _atom_prior(m: dict[str, Any]) -> float:
    p = m.get("unaided_prior_p")
    return float(p) if p is not None else 0.35


# ---------------------------------------------------------------------------
# Stage 0 Hard Anti-Redundancy Veto
# ---------------------------------------------------------------------------


def _is_frame(m: dict[str, Any]) -> bool:
    return str(m.get("model_version") or "").startswith("tier1:")


def _honor(m: dict[str, Any]) -> str | None:
    if _is_frame(m):
        return _norm_entity(m.get("secondary_entity"))
    return _award_body(_display_title(m))


def forbidden_pair(
    a: dict[str, Any],
    b: dict[str, Any],
    *,
    allow_parallel_same_predicate: bool = False,
) -> tuple[bool, str]:
    """Return ``(is_forbidden, reason)`` for pairing atoms ``a`` and ``b``."""
    aid_a = a.get("atom_id")
    aid_b = b.get("atom_id")
    if aid_a and aid_b and aid_a == aid_b:
        return True, "same_atom"

    twin_a = a.get("twin_equivalence_id")
    twin_b = b.get("twin_equivalence_id")
    if twin_a and twin_b and twin_a == twin_b:
        return True, "same_twin"

    ent_a = a.get("entailment_group_id")
    ent_b = b.get("entailment_group_id")
    if ent_a and ent_b and ent_a == ent_b:
        return True, "same_entailment_ladder"

    sc_a, sc_b = _story(a), _story(b)
    if sc_a and sc_b and sc_a == sc_b:
        return True, "same_story_cluster"
    # Inside one stored cluster both names have to be full, with unrelated nicknames.
    cluster = a.get("story_cluster_id")
    if cluster and cluster == b.get("story_cluster_id") and (
        cluster in (sc_a, sc_b) or _listed_apart(a, b) is False or _one_nickname(sc_a.split("|")[-1], sc_b.split("|")[-1])
    ):
        return True, "same_story_cluster"

    pg_a = a.get("parent_group_id")
    pg_b = b.get("parent_group_id")
    if pg_a and pg_b and pg_a == pg_b:
        return True, "same_mutually_exclusive_event"

    pe_a = _norm_entity(a.get("primary_entity"))
    pe_b = _norm_entity(b.get("primary_entity"))
    pred_a = (a.get("predicate_family") or "").strip()
    pred_b = (b.get("predicate_family") or "").strip()
    title_a = _display_title(a)
    title_b = _display_title(b)

    # Sports hierarchy & subset entailment on the same team
    same_subject = bool(subject_tokens(a) & subject_tokens(b))
    if same_subject:
        et_a = a.get("primary_entity_type")
        et_b = b.get("primary_entity_type")
        if {et_a, et_b} & {"sports_team", "team"}:
            a_hier = (pred_a in _SPORTS_HIERARCHY_PREDICATES) or (not _is_frame(a) and bool(_SPORTS_HIERARCHY_RE.search(title_a)))
            b_hier = (pred_b in _SPORTS_HIERARCHY_PREDICATES) or (not _is_frame(b) and bool(_SPORTS_HIERARCHY_RE.search(title_b)))
            if a_hier and b_hier:
                return True, "sports_hierarchy_entailment"

        if allow_parallel_same_predicate and pred_a != "award_win":
            return True, "same_entity_same_predicate"
        # Same (primary_entity, predicate_family) across dates or numeric thresholds
        if pred_a and pred_a == pred_b and pred_a not in ("general", "sports_general"):
            if allow_parallel_same_predicate and pred_a == "award_win":
                aw_a = _honor(a)
                aw_b = _honor(b)
                if aw_a and aw_b and aw_a != aw_b:
                    pass  # G1b multi-honor distinct award bodies allowed!
                else:
                    return True, "same_entity_same_predicate"
            else:
                return True, "same_entity_same_predicate"

    # High lexical overlap guard for heterogeneous pairs (relaxed for parallel G1 / G1b frames)
    jacc = _token_jaccard(title_a, title_b)
    if jacc > _LEXICAL_LIMIT:
        is_parallel_g1 = (
            allow_parallel_same_predicate and pe_a and pe_b and not same_subject and pred_a == pred_b
        )
        is_distinct_award_g1b = (
            allow_parallel_same_predicate
            and pe_a
            and same_subject
            and pred_a == "award_win"
            and pred_b == "award_win"
            and bool(_honor(a))
            and bool(_honor(b))
            and _honor(a) != _honor(b)
        )
        if is_parallel_g1 or is_distinct_award_g1b:
            pass
        else:
            return True, "high_lexical_overlap"

    return False, ""


# ---------------------------------------------------------------------------
# Card Compiler & W1 5-Button Forecast
# ---------------------------------------------------------------------------


# Neutral wording is identical across arms. Only the verifier receives the
# precise proposition to test. A retrieval score is never evidence of a link.
_FRAME_CLAIMS = {
    "G1_parallel_family": "Distinct subjects face the same test over comparable periods.",
    "G1b_cross_format": "Distinct subjects face the same test across formats and comparable periods.",
    "G1b_multi_honor": "One subject competes for the same honor at distinct award bodies.",
    "G2_persona_crossroads": "The same subject faces two distinct, non-nested outcomes.",
    "G3_civic_collision": "The outcomes explicitly involve the same place in distinct domains.",
    "G4_numeric_rhyme": "The same numeric threshold and unit appear for distinct subjects.",
    "G5a_contested_yardstick": "Numerical coincidence only. No factual connection claimed.",
    "G5b_longshot_yardstick": "Numerical coincidence only. No factual connection claimed.",
    "G6_llm_scout": "The options describe a specific shared tension with different stakes or outcomes. No causal claim.",
    "matched_random_control": "",
}


def compile_combo_card(
    generator: str, members: list[dict[str, Any]]
) -> tuple[str, str, str, str]:
    """Return ``(prompt, headline, bridge_reason, context_line)``.

    Strictly enforces Bain Luck copy bans and never leaks ``%`` probabilities
    inside ``prompt``.
    """
    gen = generator or ""
    if not members:
        return ("", "", "", "")

    if all(_is_frame(m) for m in members):
        degree = "more" if len(members) == 2 else "most"
        prompt = f"Which of these is {degree} likely to happen?"
        return prompt, "Pick the likeliest outcome", _FRAME_CLAIMS[gen], ""

    if gen == "G1_parallel_family":
        pred = members[0].get("predicate_family") or ""
        prompt, headline = _PREDICATE_LABELS.get(
            pred, ("Which of these is most likely to happen?", "Parallel lineup")
        )
        ents = [str(m.get("primary_entity") or _short_phrase(m)) for m in members]
        bridge = f"Parallel {pred.replace('_', ' ')} lineup across {len(members)} distinct subjects ({', '.join(ents[:4])})."
        ctx = f"{len(members)} independent contenders — pick the one with the strongest real-world chance."
    elif gen == "G1b_multi_honor":
        ent = str(members[0].get("primary_entity") or "this contender")
        awards = [_award_body(str(m.get("raw_title") or "")) or "award" for m in members]
        award_names = ", ".join(a.replace("_", " ").title() for a in awards)
        prompt = f"Which honor is {ent} most likely to take home?"
        headline = f"{ent}: multi-honor sweep check"
        bridge = f"Same subject ({ent}) compared across {len(members)} distinct honors ({award_names})."
        ctx = "Compare recognition across separate voting bodies — no duplicate races."
    elif gen == "G2_persona_crossroads" and len(members) >= 2:
        a, b = members[0], members[1]
        ent = str(a.get("primary_entity") or b.get("primary_entity") or "This name")
        prompt = f"More likely for {ent}: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = f"{ent} at a crossroads"
        if (a.get("polarity") or 0) * (b.get("polarity") or 0) == -1:
            bridge = f"Same subject ({ent}) pulled between triumph and setback across two separate outcomes."
        else:
            ld_a = (a.get("life_domain") or "one lane").replace("_", " ")
            ld_b = (b.get("life_domain") or "another lane").replace("_", " ")
            bridge = f"Same subject ({ent}) bridging {ld_a} and {ld_b}."
        ctx = "One name, two completely different chapters."
    elif gen == "G3_civic_collision" and len(members) >= 2:
        a, b = members[0], members[1]
        geo_key = (
            a.get("geo_anchor")
            if a.get("geo_anchor") and a.get("geo_anchor") == b.get("geo_anchor")
            else (a.get("geo_state") or b.get("geo_state"))
        )
        geo_label = _format_geo(geo_key)
        dom_a = _MACRO_DISPLAY.get(a.get("macro_domain") or "", "one world")
        dom_b = _MACRO_DISPLAY.get(b.get("macro_domain") or "", "another world")
        prompt = f"In {geo_label}, which happens first: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = f"{geo_label}: {dom_a} meets {dom_b}"
        bridge = f"Shared civic anchor ({geo_label}) colliding {dom_a} with {dom_b}."
        ctx = "Same hometown, two totally different headlines."
    elif gen == "G4_numeric_rhyme" and len(members) >= 2:
        a, b = members[0], members[1]
        num_label = _format_salient_num(a.get("salient_unit"), a.get("salient_number"))
        prompt = f"Same {num_label} bar — which is more likely: {_short_phrase(a)} or {_short_phrase(b)}?"
        headline = f"The {num_label} showdown"
        bridge = f"Exact salient numeric rhyme ({num_label}) across unrelated subjects."
        ctx = "Two unrelated milestones sharing one number people recognize instantly."
    elif gen in ("G5_orthogonal_yardstick", "G5a_contested_yardstick", "G5b_longshot_yardstick") and len(members) >= 2:
        a, b = members[0], members[1]
        dom_a = _MACRO_DISPLAY.get(a.get("macro_domain") or "", "One world")
        dom_b = _MACRO_DISPLAY.get(b.get("macro_domain") or "", "Another world")
        if gen == "G5b_longshot_yardstick":
            prompt = f"Two long shots, completely different worlds — which is actually more likely: {_short_phrase(a)} or {_short_phrase(b)}?"
            headline = f"Long-shot yardstick: {dom_a} vs {dom_b}"
            bridge = f"Orthogonal long-shot pair colliding {dom_a} and {dom_b} in a tight low-probability band."
            ctx = "Neither feels likely — yet intuition rarely ranks these two cleanly."
        else:
            prompt = f"Which one is actually more likely: {_short_phrase(a)} — or {_short_phrase(b)}?"
            headline = f"Cross-world toss-up: {dom_a} vs {dom_b}"
            bridge = f"Contested orthogonal pair pitting {dom_a} against {dom_b} at nearly matched chances."
            ctx = "Two completely separate stories sitting neck and neck."
    elif gen == "G6_llm_scout" and len(members) >= 2:
        a, b = members[0], members[1]
        prompt = f"Which happens: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = f"{a.get('primary_entity') or 'Story A'!s} vs {b.get('primary_entity') or 'Story B'!s}"
        bridge = _FRAME_CLAIMS[gen]
        ctx = "Side-by-side comparison across two independent storylines."
    elif gen == "matched_random_control" and len(members) >= 2:
        a, b = members[0], members[1]
        prompt = f"Which is more likely: {_short_phrase(a)} — or {_short_phrase(b)}?"
        headline = "Side-by-side comparison"
        bridge = "Matched baseline pair without a structured narrative bridge."
        ctx = "Two separate outcomes compared straight up."
    else:
        phrases = [_short_phrase(m) for m in members[:2]]
        prompt = f"Which is more likely: {' — or '.join(phrases)}?"
        headline = "Side-by-side matchup"
        bridge = "Comparative matchup across distinct outcomes."
        ctx = "Pick the side you think carries the higher real-world chance."

    prompt = _sanitize_copy(prompt, strip_pct=True)
    headline = _sanitize_copy(headline, strip_pct=True)
    bridge = _sanitize_copy(bridge, strip_pct=False)
    ctx = _sanitize_copy(ctx, strip_pct=True)
    return prompt, headline, bridge, ctx


def compute_w1_forecast(
    generator: str, members: list[dict[str, Any]], bridge_reason: str
) -> tuple[int, dict[str, int], str]:
    """Builder B / E ``W1`` 5-button rubric forecast (#14083).

    Checks:
      a: two independently recognizable subjects
      b: precise relationship beyond topic/date
      c: credible intuitive case for two different leaders
      d: vivid consequence or reversal
      e: understood in one reading with no specialist terms

    Returns ``(total_score, vector_dict, predicted_grade)`` where
    ``5->great, 4->keep, 3->dull, <=2->drop``.
    """
    if len(members) < 2:
        vec = {"a": 0, "b": 0, "c": 0, "d": 0, "e": 0}
        return 0, vec, "drop"

    fams = [_atom_fam(m) for m in members]
    probs = [_atom_prob(m) for m in members]
    stakes = [_atom_stakes(m) for m in members]
    arbs = [float(m.get("is_arbitrary_line") or 0.0) for m in members]
    entities = [_norm_entity(m.get("primary_entity")) for m in members]
    titles = [_display_title(m) for m in members]

    distinct_ents = {e for e in entities if e}
    # a: two independently recognizable subjects (for G2/G1b same entity counts if two distinct lanes/awards)
    if generator in ("G2_persona_crossroads", "G1b_multi_honor"):
        check_a = 1 if (min(fams) >= 2.2 and len(distinct_ents) >= 1) else 0
    else:
        check_a = 1 if (len(distinct_ents) >= 2 and min(fams) >= 2.2) else 0

    # b: precise relationship beyond generic topic/date
    structured_gens = {
        "G1_parallel_family",
        "G1b_multi_honor",
        "G1b_cross_format",
        "G2_persona_crossroads",
        "G3_civic_collision",
        "G4_numeric_rhyme",
        "G5_orthogonal_yardstick",
        "G5a_contested_yardstick",
        "G5b_longshot_yardstick",
        "G6_llm_scout",
    }
    check_b = 1 if (generator in structured_gens and len(bridge_reason.strip()) >= 16) else 0

    # c: credible intuitive case for two different leaders
    probs_sorted = sorted(probs, reverse=True)
    p1, p2 = probs_sorted[0], probs_sorted[1]
    spread = p1 - p2
    if generator == "G5b_longshot_yardstick":
        check_c = 1 if spread <= 0.04 else 0
    elif len(members) >= 3:
        check_c = 1 if (p1 <= 0.65 or (p1 > 0 and p2 / p1 >= 0.30)) else 0
    else:
        check_c = 1 if spread <= 0.25 else 0

    # d: vivid consequence or reversal
    pols = {int(m.get("polarity") or 0) for m in members}
    has_polarity_reversal = (1 in pols and -1 in pols)
    stakes_contrast = max(stakes) - min(stakes)
    check_d = 1 if (max(stakes) >= 2.4 or has_polarity_reversal or stakes_contrast >= 1.2) else 0

    # e: understood in one reading with no specialist terms
    has_jargon = any(bool(_TECH_JARGON_RE.search(t)) for t in titles)
    max_title_len = max(len(t) for t in titles)
    check_e = 1 if (max(arbs) <= 2.0 and not has_jargon and max_title_len <= 115) else 0

    vec = {"a": check_a, "b": check_b, "c": check_c, "d": check_d, "e": check_e}
    total = sum(vec.values())
    if total == 5:
        grade = "great"
    elif total == 4:
        grade = "keep"
    elif total == 3:
        grade = "dull"
    else:
        grade = "drop"
    return total, vec, grade


# ---------------------------------------------------------------------------
# Scoring helper -> ComboCandidate
# ---------------------------------------------------------------------------


class _SingleScores(dict):
    """Calculate the pool threshold once, rather than sorting it for each pair."""

    def __init__(self, scores):
        super().__init__(scores)
        self.cutoff = max(0.30, heapq.nlargest(150, scores.values())[-1]) if len(scores) >= 150 else 0.30


def _build_candidate(
    generator: str,
    members: list[dict[str, Any]],
    *,
    single_scores: dict[str, float] | None = None,
    group_cohesion: float = 1.0,
    odd_member_out_penalty: float = 0.0,
) -> ComboCandidate:
    ordered = sorted(members, key=lambda m: (str(m.get("atom_id") or "")))
    atom_ids = tuple(str(m["atom_id"]) for m in ordered)
    combo_id = f"{generator}:{sha256_text('|'.join(atom_ids))[:14]}"

    # Stable blind shuffle. The IDs in a key must have the same order as
    # titles and probabilities, including when the inputs were reversed.
    display_members = list(ordered)
    random.Random(combo_id).shuffle(display_members)
    atom_ids = tuple(str(m["atom_id"]) for m in display_members)
    titles = tuple(_display_title(m) for m in display_members)
    probs = tuple(round(_atom_prob(m), 4) for m in display_members)
    entities = tuple(str(m.get("primary_entity") or "Unknown") for m in display_members)
    life_domains = tuple(str(m.get("life_domain") or "general") for m in display_members)

    prompt, headline, bridge_reason, context_line = compile_combo_card(generator, display_members)
    w1_score, w1_vec, w1_grade = compute_w1_forecast(generator, display_members, bridge_reason)

    fams = [_atom_fam(m) for m in display_members]
    stakes = [_atom_stakes(m) for m in display_members]
    fam_floor = min(fams)
    fam_mean = sum(fams) / len(fams)

    # Score the top two leaders regardless of the display shuffle.
    leader, runner_up = sorted(ordered, key=_atom_prob, reverse=True)[:2]
    gap = _atom_prob(leader) - _atom_prob(runner_up)
    prob_tension = math.exp(-gap / 0.12)
    intuition_inversion = int(gap * (_atom_prior(leader) - _atom_prior(runner_up)) < -0.0005)

    stakes_contrast = max(stakes) - min(stakes)
    pols = [int(m.get("polarity") or 0) for m in display_members]
    antipodal_bonus = 1.0 if (len(display_members) == 2 and pols[0] * pols[1] == -1) else 0.0

    # A ranking bonus that missing scores can leave enabled. Whole and part
    # grades and preferences are measured separately after the offer.
    ordinary_ingredients = 1
    if single_scores:
        threshold = (single_scores if isinstance(single_scores, _SingleScores) else _SingleScores(single_scores)).cutoff
        for m in display_members:
            sc = single_scores.get(str(m["atom_id"]))
            if sc is not None and sc >= threshold:
                ordinary_ingredients = 0
                break
    else:
        for m in display_members:
            inc = m.get("discover_incumbent_score")
            dr = m.get("discover_rank")
            if (dr is not None and int(dr) <= 150) or (inc is not None and float(inc) >= 0.30 and float(inc) <= 1.0):
                ordinary_ingredients = 0
                break

    # Generator-specific synergy term
    gen_prior = {
        "G2_persona_crossroads": 0.90,
        "G3_civic_collision": 0.85,
        "G4_numeric_rhyme": 0.88,
        "G5b_longshot_yardstick": 0.92,
        "G5a_contested_yardstick": 0.78,
        "G1_parallel_family": 0.82,
        "G1b_multi_honor": 0.80,
        "G1b_cross_format": 0.80,
        "G6_llm_scout": 0.86,
        "matched_random_control": 0.10,
    }.get(generator, 0.50)

    synergy_score = (
        0.35 * gen_prior
        + 0.22 * prob_tension
        + 0.16 * min(1.0, fam_floor / 3.5)
        + 0.12 * group_cohesion
        + 0.10 * antipodal_bonus
        + 0.08 * min(1.0, stakes_contrast / 2.5)
        + 0.07 * float(intuition_inversion)
        - 0.20 * odd_member_out_penalty
    )
    score = (
        0.36 * (fam_floor / 4.0)
        + 0.12 * (fam_mean / 4.0)
        + 0.20 * prob_tension
        + 0.18 * synergy_score
        + 0.10 * (w1_score / 5.0)
        + 0.04 * float(ordinary_ingredients)
        - 0.18 * odd_member_out_penalty
    )

    from .topic_priors import features

    feats = {
        **features(display_members),
        "fam_floor": round(fam_floor, 3),
        "fam_mean": round(fam_mean, 3),
        "prob_tension": round(prob_tension, 4),
        "intuition_inversion": float(intuition_inversion),
        "stakes_contrast": round(stakes_contrast, 3),
        "antipodal_bonus": antipodal_bonus,
        "ordinary_ingredients": float(ordinary_ingredients),
        "group_cohesion": round(group_cohesion, 3),
        "odd_member_out_penalty": round(odd_member_out_penalty, 3),
        "synergy_score": round(synergy_score, 4),
        "k": float(len(display_members)),
        "p_max": round(max(probs), 4),
        "p_min": round(min(probs), 4),
        "p_spread": round(max(probs) - min(probs), 4),
    }

    return ComboCandidate(
        combo_id=combo_id,
        generator=generator,
        atom_ids=atom_ids,
        titles=titles,
        probabilities=probs,
        entities=entities,
        life_domains=life_domains,
        prompt=prompt,
        headline=headline,
        bridge_reason=bridge_reason,
        context_line=context_line,
        score=round(score, 5),
        synergy_score=round(synergy_score, 5),
        familiarity_floor=round(fam_floor, 3),
        prob_tension=round(prob_tension, 4),
        intuition_inversion=intuition_inversion,
        stakes_contrast=round(stakes_contrast, 3),
        ordinary_ingredients=ordinary_ingredients,
        w1_score=w1_score,
        w1_vector=w1_vec,
        w1_predicted_grade=w1_grade,
        feature_dict=feats,
    )


# ---------------------------------------------------------------------------
# Data Loading
# ---------------------------------------------------------------------------


def _excluded_json(conn):
    # Pass one bound value to SQLite even when many stories are quarantined.
    return json.dumps(sorted(story for story in excluded_stories(conn) if story))


def _load_valid_atoms(
    conn: sqlite3.Connection, *, require_semantics: bool = False
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            m.atom_id, m.snapshot_id, m.market_id, m.source, m.external_id, m.parent_group_id,
            m.atom_kind, m.raw_title, m.canonical_proposition, m.category,
            m.llm_sport_category, m.p_market, m.volume_24h, m.lifetime_volume,
            m.event_linked, m.outcome_count, m.days_to_resolution,
            m.old_1450_eligible, m.discover_incumbent_score, m.discover_rank,
            m.twin_equivalence_id, m.entailment_group_id, m.story_cluster_id,
            m.alias_subject_id, m.cv_fold, m.is_sealed_eval,
            s.primary_entity, s.primary_entity_type, s.secondary_entity,
            s.geo_anchor, s.geo_state, s.macro_domain, s.life_domain,
            s.predicate_family, s.polarity, s.salient_number, s.salient_unit,
            s.horizon_bucket, s.is_arbitrary_line, s.familiarity_score,
            s.stakes_score, s.unaided_prior_p, s.model_version, s.extra_json,
            CASE WHEN ? THEN s.embedding_f32 END AS embedding_f32
        FROM market_atoms m
        LEFT JOIN atom_semantics s ON s.atom_id = m.atom_id
        WHERE m.book_valid = 1
          AND m.is_sealed_eval = 0 AND m.cv_fold BETWEEN 0 AND 4
          AND m.event_linked = 0
          AND m.atom_kind IN ('binary_market', 'field_outcome_leg')
          AND m.story_cluster_id <> ''
          AND m.story_cluster_id NOT IN (SELECT value FROM json_each(?))
          AND m.taste_valid = 1
          AND m.p_market IS NOT NULL
          AND m.p_market >= 0.002
          AND m.p_market <= 0.998
          AND (? = 0 OR (s.model_version LIKE 'tier1:%'
                          AND s.model_version NOT LIKE 'tier1:development-%'))
        ORDER BY m.atom_id
        """,
        (require_semantics, _excluded_json(conn), require_semantics),
    )
    if require_semantics:
        return _frame_pool(rows)
    out = [dict(r) for r in rows]
    return [
        a for a in out
        if not (
            a.get("atom_kind") == "field_outcome_leg"
            and _NON_ENTITY_LEG_RE.search(str(a.get("raw_title") or "").strip())
        )
        and not _EARNINGS_CALL_RE.search(_display_title(a))
        and not _GAME_SPREAD_OR_MATCHUP_RE.search(_display_title(a))
    ]


def _pick_representative_per_twin(atoms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the highest-familiarity / highest-volume representative per twin cluster."""
    best: dict[str, dict[str, Any]] = {}
    for a in atoms:
        key = a.get("twin_equivalence_id") or a["atom_id"]
        cur = best.get(key)
        if cur is None:
            best[key] = a
            continue
        score_a = (_atom_fam(a), float(a.get("volume_24h") or 0.0), float(a.get("lifetime_volume") or 0.0))
        score_c = (_atom_fam(cur), float(cur.get("volume_24h") or 0.0), float(cur.get("lifetime_volume") or 0.0))
        if score_a > score_c:
            best[key] = a
    return list(best.values())


# ---------------------------------------------------------------------------
# Candidate Generators (5 Inverted Indices + 6 Operators)
# ---------------------------------------------------------------------------


def _all_pairs_valid(
    members: list[dict[str, Any]], *, allow_parallel_same_predicate: bool = False
) -> bool:
    for a, b in itertools.combinations(members, 2):
        veto, _ = forbidden_pair(
            a, b, allow_parallel_same_predicate=allow_parallel_same_predicate
        )
        if veto:
            return False
    return True


def _gen_g1_parallel_family(
    idx_predicate: dict[str, list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 500,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    for pred, bucket in idx_predicate.items():
        if pred in _PREDICATE_G1_BLOCKLIST:
            continue
        # Clean pool: distinct recognizable entities, non-arbitrary, p >= 0.015, no game props
        clean = [
            a
            for a in bucket
            if a.get("primary_entity")
            and _atom_fam(a) >= 1.8
            and _atom_prob(a) >= 0.015
            and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
            and not _TECH_JARGON_RE.search(str(a.get("raw_title") or ""))
        ]
        # One best atom per primary_entity
        by_ent: dict[str, dict[str, Any]] = {}
        for a in clean:
            ek = _subject(a)
            prev = by_ent.get(ek)
            if prev is None or (_atom_fam(a), float(a.get("volume_24h") or 0.0)) > (
                _atom_fam(prev),
                float(prev.get("volume_24h") or 0.0),
            ):
                by_ent[ek] = a
        ent_pool = sorted(
            by_ent.values(),
            key=lambda a: (-_atom_fam(a), -_atom_stakes(a), -_atom_prob(a)),
        )
        if len(ent_pool) < 3:
            continue

        # Take top slices of size 4, 3, 5 prioritizing coherent familiarity and macro_domain
        by_dom: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for a in ent_pool:
            by_dom[a.get("macro_domain") or "general"].append(a)
        pools_to_try = list(by_dom.values()) + [ent_pool]

        seen_sets: set[tuple[str, ...]] = set()
        for sub_pool in pools_to_try:
            if len(sub_pool) < 3:
                continue
            for start in range(0, min(len(sub_pool), 16), 2):
                window = sub_pool[start : start + 6]
                for k in (4, 3, 5):
                    if len(window) < k:
                        continue
                    grp = window[:k]
                    if not _distinct_subjects(grp) or not _all_pairs_valid(grp, allow_parallel_same_predicate=True):
                        continue
                    ps = sorted([_atom_prob(m) for m in grp], reverse=True)
                    p1, p2 = ps[0], ps[1]
                    if not (p1 <= 0.65 or (p1 > 0 and p2 / p1 >= 0.30)):
                        continue
                    dom_set = {m.get("macro_domain") for m in grp}
                    odd_pen = 0.25 if len(dom_set) > 2 else (0.10 if len(dom_set) == 2 else 0.0)
                    fams = [_atom_fam(m) for m in grp]
                    if max(fams) - min(fams) >= 1.5:
                        odd_pen += 0.25
                    key = tuple(sorted(m["atom_id"] for m in grp))
                    if key in seen_sets:
                        continue
                    seen_sets.add(key)
                    out.append(
                        _build_candidate(
                            "G1_parallel_family",
                            grp,
                            single_scores=single_scores,
                            group_cohesion=1.0 if len(dom_set) == 1 else 0.78,
                            odd_member_out_penalty=odd_pen,
                        )
                    )
                    if len(out) >= limit:
                        return out
    return out


def _gen_g1b_multi_honor(
    idx_entity: dict[str, list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 250,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    for bucket in idx_entity.values():
        awards: dict[str, dict[str, Any]] = {}
        for a in bucket:
            if a.get("predicate_family") != "award_win" or _atom_fam(a) < 1.8:
                continue
            body = _award_body(str(a.get("raw_title") or ""))
            if not body:
                continue
            prev = awards.get(body)
            if prev is None or _atom_fam(a) > _atom_fam(prev):
                awards[body] = a
        if len(awards) < 2:
            continue
        grp = sorted(awards.values(), key=lambda x: -_atom_prob(x))[:4]
        if not _all_pairs_valid(grp, allow_parallel_same_predicate=True):
            continue
        out.append(
            _build_candidate(
                "G1b_multi_honor",
                grp,
                single_scores=single_scores,
                group_cohesion=0.95,
            )
        )
        if len(out) >= limit:
            break
    return out


def _gen_g2_persona_crossroads(
    idx_entity: dict[str, list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 600,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    arrest_count = 0
    for bucket in idx_entity.values():
        if len(bucket) < 2:
            continue
        clean = [
            a
            for a in bucket
            if _atom_fam(a) >= 2.0
            and not _TECH_JARGON_RE.search(_display_title(a))
        ]
        if len(clean) < 2:
            continue
        # Cap per-entity pairs so mega-entities (Trump, Elon) don't swamp generation time.
        clean.sort(key=lambda a: (-_atom_stakes(a), -_atom_fam(a)))
        sub = clean[:18]
        ent_added = 0
        for a, b in itertools.combinations(sub, 2):
            ld_a, ld_b = a.get("life_domain"), b.get("life_domain")
            pol_a, pol_b = int(a.get("polarity") or 0), int(b.get("polarity") or 0)
            if not ((ld_a != ld_b) or (pol_a * pol_b == -1)):
                continue
            # Avoid trivial sports league vs division pairs
            if {a.get("predicate_family"), b.get("predicate_family")} <= {
                "championship_winner", "playoff_qualification", "sports_general"
            }:
                continue
            # Require primary_entity to appear cleanly in both leg titles
            ent_tok = _norm_entity(a.get("primary_entity")).split()[0] if a.get("primary_entity") else ""
            if ent_tok and len(ent_tok) >= 3:
                if ent_tok not in _display_title(a).lower() or ent_tok not in _display_title(b).lower():
                    continue
            has_arrest = bool(
                _ARREST_RE.search(_display_title(a)) or _ARREST_RE.search(_display_title(b))
            )
            if has_arrest and arrest_count >= 1:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            if has_arrest:
                arrest_count += 1
            out.append(
                _build_candidate(
                    "G2_persona_crossroads",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.96,
                )
            )
            ent_added += 1
            if ent_added >= 12 or len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out


def _gen_g3_civic_collision(
    idx_geo: dict[tuple[str, str], list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 500,
) -> list[ComboCandidate]:
    out: list[ComboCandidate] = []
    # Cities first, then states with stricter familiarity bar.
    keys_sorted = sorted(idx_geo.keys(), key=lambda kv: (0 if kv[0] == "city" else 1, kv[1]))
    for level, geo_key in keys_sorted:
        bucket = idx_geo[(level, geo_key)]
        if len(bucket) < 2:
            continue
        fam_bar = 2.0 if level == "city" else 2.5
        clean = [
            a
            for a in bucket
            if _atom_fam(a) >= fam_bar
            and not _AMBIGUOUS_CITY_RE.search(str(a.get("raw_title") or ""))
        ]
        if len(clean) < 2:
            continue
        by_dom: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for a in clean:
            by_dom[a.get("macro_domain") or "general"].append(a)
        if len(by_dom) < 2:
            continue
        for d, bucket in by_dom.items():
            bucket.sort(key=lambda x: (-_atom_fam(x), -_atom_stakes(x)))
            by_dom[d] = bucket[:8]

        geo_added = 0
        dom_keys = sorted(by_dom.keys())
        for d1, d2 in itertools.combinations(dom_keys, 2):
            for a in by_dom[d1]:
                for b in by_dom[d2]:
                    # Never pair two generic temperature/weather markets
                    if a.get("predicate_family") == "city_snow_or_temp" and b.get("predicate_family") == "city_snow_or_temp":
                        continue
                    veto, _ = forbidden_pair(a, b)
                    if veto:
                        continue
                    cohesion = 0.95 if level == "city" else 0.78
                    out.append(
                        _build_candidate(
                            "G3_civic_collision",
                            [a, b],
                            single_scores=single_scores,
                            group_cohesion=cohesion,
                        )
                    )
                    geo_added += 1
                    if geo_added >= 10 or len(out) >= limit:
                        break
                if geo_added >= 10 or len(out) >= limit:
                    break
            if geo_added >= 10 or len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out


def _gen_g4_numeric_rhyme(
    idx_salient_num: dict[tuple[str, float], list[dict[str, Any]]],
    *,
    single_scores: dict[str, float] | None,
    limit: int = 400,
) -> list[ComboCandidate]:
    priority_units = {"usd_per_unit": 0, "usd_major_milestone": 1, "usd_price": 2, "touchdowns": 3, "count_milestone": 4}
    keys_sorted = sorted(
        idx_salient_num.keys(),
        key=lambda uv: (priority_units.get(uv[0], 9), uv[1]),
    )
    out: list[ComboCandidate] = []
    for unit, val in keys_sorted:
        if unit in ("percent", "degrees", "bps"):
            continue
        bucket = idx_salient_num[(unit, val)]
        clean = [
            a
            for a in bucket
            if _atom_fam(a) >= 1.8
            and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
            and a.get("primary_entity")
            and not _STOCK_STRIKE_RE.search(_display_title(a))
        ]
        if len(clean) < 2:
            continue
        clean.sort(key=lambda a: (-_atom_fam(a), -_atom_stakes(a)))
        sub = clean[:18]
        added = 0
        for a, b in itertools.combinations(sub, 2):
            if _norm_entity(a.get("primary_entity")) == _norm_entity(b.get("primary_entity")):
                continue
            # Cross-domain / cross-phenomenon requirement so G4 never pairs two NFL TD props
            if (a.get("macro_domain") == b.get("macro_domain")) and (a.get("life_domain") == b.get("life_domain")):
                continue
            if abs(_atom_prob(a) - _atom_prob(b)) > 0.38:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            out.append(
                _build_candidate(
                    "G4_numeric_rhyme",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.92 if unit in ("usd_per_unit", "usd_major_milestone") else 0.82,
                )
            )
            added += 1
            if added >= 12 or len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out


def _eligible_member(a):
    return (a.get("is_sealed_eval") == 0 and a.get("cv_fold") in range(5)
            and bool(a.get("story_cluster_id")) and a.get("event_linked") == 0)


def _gen_g5_orthogonal_yardstick(
    atoms: list[dict[str, Any]],
    *,
    single_scores: dict[str, float] | None,
    limit_contested: int = 350,
    limit_longshot: int = 350,
) -> list[ComboCandidate]:
    atoms = [a for a in atoms if _eligible_member(a)]
    out_a: list[ComboCandidate] = []
    out_b: list[ComboCandidate] = []

    contested = [
        a
        for a in atoms
        if 0.22 <= _atom_prob(a) <= 0.78
        and _atom_fam(a) >= 3.0
        and a.get("primary_entity")
        and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
        and not _TECH_JARGON_RE.search(_display_title(a))
    ]
    contested.sort(key=lambda a: _atom_prob(a))
    # Two-pointer window for |p_a - p_b| <= 0.035
    for i, a in enumerate(contested):
        if len(out_a) >= limit_contested:
            break
        pa = _atom_prob(a)
        da = a.get("macro_domain")
        tried = 0
        for j in range(i + 1, len(contested)):
            b = contested[j]
            if not _within_margin(_atom_prob(b), pa, 0.035):
                break
            if b.get("macro_domain") == da:
                continue
            if _token_jaccard(str(a.get("raw_title") or ""), str(b.get("raw_title") or "")) >= 0.12:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            out_a.append(
                _build_candidate(
                    "G5a_contested_yardstick",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.72,
                )
            )
            tried += 1
            if tried >= 3 or len(out_a) >= limit_contested:
                break

    longshots = [
        a
        for a in atoms
        if 0.008 <= _atom_prob(a) <= 0.12
        and _atom_fam(a) >= 3.0
        and a.get("primary_entity")
        and float(a.get("is_arbitrary_line") or 0.0) <= 2.0
        and not _TECH_JARGON_RE.search(_display_title(a))
    ]
    # Prioritize vivid stakes contrast in longshots (e.g. sports futility vs sacred/absurd/global tail)
    longshots.sort(key=lambda a: _atom_prob(a))
    for i, a in enumerate(longshots):
        if len(out_b) >= limit_longshot:
            break
        pa = _atom_prob(a)
        da = a.get("macro_domain")
        tried = 0
        for j in range(i + 1, len(longshots)):
            b = longshots[j]
            if not _within_margin(_atom_prob(b), pa, 0.03):
                break
            if b.get("macro_domain") == da:
                continue
            veto, _ = forbidden_pair(a, b)
            if veto:
                continue
            stakes_gap = abs(_atom_stakes(a) - _atom_stakes(b))
            out_b.append(
                _build_candidate(
                    "G5b_longshot_yardstick",
                    [a, b],
                    single_scores=single_scores,
                    group_cohesion=0.80 if stakes_gap >= 0.8 else 0.70,
                )
            )
            tried += 1
            if tried >= 4 or len(out_b) >= limit_longshot:
                break

    return out_a + out_b


def _gen_g6_llm_scout(
    atom_map: dict[str, dict[str, Any]],
    g6_proposals: list[dict[str, Any]] | None,
    *,
    single_scores: dict[str, float] | None,
) -> list[ComboCandidate]:
    if not g6_proposals:
        return []
    out: list[ComboCandidate] = []
    for prop in g6_proposals:
        raw_ids = prop.get("atom_ids") or []
        if not isinstance(raw_ids, list) or len(raw_ids) < 2:
            continue
        members = [atom_map[aid] for aid in raw_ids if aid in atom_map]
        if len(members) != len(raw_ids) or not all(map(_eligible_member, members)):
            continue
        if not _all_pairs_valid(members):
            continue
        out.append(
            _build_candidate(
                "G6_llm_scout",
                members,
                single_scores=single_scores,
                group_cohesion=0.88,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Public Ranking & Diversity Selection
# ---------------------------------------------------------------------------


def _dot(a, b):
    return sum(map(operator.mul, a, b))


def _frame_pool(rows):
    """Admit only released frames with finite, compatible dense vectors.

    Never fill a missing semantic slot from the old title classifier. Holdouts,
    unusable fields, and failed / partial extraction rows cannot be witnesses.
    """
    atoms = []
    versions = set()
    for row in rows:
        a = dict(row)
        raw = a.pop("embedding_f32")
        if not _eligible_member(a) or not _is_frame(a) or not raw or len(raw) % 4:
            continue
        extra = json.loads(a.pop("extra_json") or "{}")
        admitted = set(extra.get("tier1_admitted_fields", []))
        required = {
            "primary_entity",
            "predicate_family",
            "life_domain",
            "horizon_bucket",
        }
        if extra.get("tier1_slots_abstained") or "tier1_admitted_fields" not in extra or any(
            _norm_entity(a.get(k)) in {"", "unknown", "none", "other"} for k in required
        ):
            continue
        for key, slot in (
            ("familiarity_score", "familiarity_0_4"),
            ("is_arbitrary_line", "is_arbitrary_line_0_4"),
            ("unaided_prior_p", "unaided_prior_pct"),
            ("stakes_score", "stakes_0_4"),
        ):
            if slot not in admitted:
                a[key] = None
        if a["is_arbitrary_line"] is not None and a["is_arbitrary_line"] > 2:
            continue
        # A bare field answer is not a self-contained proposition.
        if a["atom_kind"] == "field_outcome_leg" and (
            not a["canonical_proposition"]
            or a["canonical_proposition"] == a["raw_title"]
        ):
            continue
        if not _display_title(a) or _COPY_BAN_WORDS_RE.search(_display_title(a)):
            continue
        v = array("f", raw)
        if sys.byteorder != "little":
            v.byteswap()
        norm = math.sqrt(_dot(v, v))
        if not math.isfinite(norm) or not norm:
            continue
        a["_vector"], a["_norm"] = v, norm
        a["_number_key"] = _number_key(a)
        a["_frame_sha"] = sha256_text(json.dumps(extra, sort_keys=True))
        versions.add((a["snapshot_id"], a["model_version"], len(v), tuple(sorted(admitted)), extra.get("tier1_slot_model")))
        atoms.append(a)
    if len(versions) > 1:
        raise ValueError("Cannot compare frames across snapshots, models or dimensions")
    return atoms


def _cosine(a, b):
    score = _dot(a["_vector"], b["_vector"]) / (a["_norm"] * b["_norm"])
    return max(-1.0, min(1.0, score))


def _dense_conflicts(row):
    for field in ("twin_equivalence_id", "entailment_group_id", "parent_group_id"):
        if row.get(field):
            yield field, row[field]
    for token in subject_tokens(row):
        yield "subject", token


def _dense_neighbors(atoms, *, contrast=False, stable=True, lexical=True):
    """Nine exact cross-predicate neighbors per anchor, with bounded memory.

    Sparse sign sketches miss nearby candidates and can select duplicates.
    Stream cosine blocks instead. Exclude same-predicate and same-story items
    before taking the best nine. In contrast mode, apply the necessary
    stakes / polarity and price tests before truncation. A near duplicate
    cannot use up the budget just by being close in embedding space.
    Stage 0 still checks every selected pair.
    """
    if len(atoms) < 2:
        return
    ordered = sorted(atoms, key=lambda a: a["atom_id"])
    words = [_tokens(_display_title(a)) for a in ordered] if contrast and stable and lexical else []
    barriers = defaultdict(list)
    if contrast and stable:
        for i, row in enumerate(ordered):
            for token in _dense_conflicts(row):
                barriers[token].append(i)
    try:
        import numpy as np
    except ImportError:
        # Small offline fixtures can exercise the same selection without NumPy.
        for a in ordered:
            blocked = {j for key in _dense_conflicts(a) for j in barriers.get(key, ())}
            anchor_words = _tokens(_display_title(a)) if words else None
            others = (
                b
                for j, b in enumerate(ordered)
                if j not in blocked
                and b["predicate_family"] != a["predicate_family"]
                and _story(b) != _story(a)
                and (not words or _set_jaccard(anchor_words, words[j]) <= _LEXICAL_LIMIT)
                and (
                    not contrast
                    or (
                        round(_atom_prob(a), 4) != round(_atom_prob(b), 4)
                        and (
                            (a["polarity"] or 0) * (b["polarity"] or 0) == -1
                            or abs(_atom_stakes(a) - _atom_stakes(b)) >= 1.0
                        )
                    )
                )
            )
            for b in heapq.nlargest(9, others, key=lambda other: _cosine(a, other)):
                yield a, b
        return

    mat = np.asarray([a["_vector"] for a in ordered], dtype=np.float32)
    mat /= np.linalg.norm(mat, axis=1, keepdims=True)
    predicates = np.unique([a["predicate_family"] for a in ordered], return_inverse=True)[1]
    stories = np.unique([_story(a) for a in ordered], return_inverse=True)[1]
    if contrast:
        price = np.array([round(_atom_prob(a), 4) for a in ordered])
        stakes = np.array([_atom_stakes(a) for a in ordered])
        polarity = np.array([a["polarity"] or 0 for a in ordered])
    for start in range(0, len(ordered), 64):
        block = mat[start : start + 64] @ mat.T
        for i, row in enumerate(block, start):
            row[(stories == stories[i]) | (predicates == predicates[i])] = -np.inf
            if contrast:
                lacks_contrast = (polarity * polarity[i] != -1) & (
                    np.abs(stakes - stakes[i]) < 1.0
                )
                row[lacks_contrast | (price == price[i])] = -np.inf
                if stable:
                    for token in _dense_conflicts(ordered[i]):
                        row[barriers[token]] = -np.inf
            # Refill from the same cosine order if paraphrases took a slot.
            # Widen geometrically only on a shortfall. Preserve exact ties.
            size = min(len(row), 9)
            consumed = kept = 0
            while True:
                cutoff = np.partition(row, -size)[-size]
                possible = np.flatnonzero((row >= cutoff) & np.isfinite(row))
                for j in possible[np.argsort(-row[possible], kind="stable")[consumed:]]:
                    if words and _set_jaccard(words[i], words[j]) > _LEXICAL_LIMIT:
                        continue
                    yield ordered[i], ordered[j]
                    kept += 1
                    if kept == 9:
                        break
                consumed = len(possible)
                if kept == 9 or consumed == len(row) or not np.isfinite(cutoff):
                    break
                size = min(len(row), 2 * consumed)


def _number_key(a):
    """Match exact visible quantities. A threshold, never a displayed price forecast."""
    number, unit = a.get("salient_number"), _norm_entity(a.get("salient_unit"))
    if (
        not unit
        or unit in {"unknown", "none", "other"}
        or number is None
        or not math.isfinite(number)
    ):
        return None
    if not has_number_literal(_display_title(a), number):
        return None
    if unit in {"usd", "usd_per_unit", "usd_price", "usd_major_milestone"}:
        unit = "usd"
    return unit, number


def _civic_key(value):
    geo = _norm_entity(value)
    return None if geo in {"", "none", "unknown", "other"} else geo


def _indices_for(a):
    # Extra name variants are conservative exclusions. A possible alias
    # alone cannot supply the positive link for a shared-person question.
    entities = sorted(_link_keys(a))
    pred, horizon = a["predicate_family"], a["horizon_bucket"]
    if pred not in _PREDICATE_G1_BLOCKLIST:
        yield "G1_parallel_family", (pred, a["life_domain"], horizon, a["polarity"])
    for ent in entities:
        if pred == "award_win" and _honor(a):
            yield "G1b_multi_honor", (ent, horizon)
        yield "G2_persona_crossroads", ent
    for key in ("geo_anchor", "geo_state"):
        geo = _civic_key(a[key])
        if geo:
            yield "G3_civic_collision", (key, geo)
    if a["_number_key"]:
        yield "G4_numeric_rhyme", a["_number_key"]
    if 0.22 <= _atom_prob(a) <= 0.78:
        yield "G5a_contested_yardstick", horizon
    if 0.008 <= _atom_prob(a) <= 0.12:
        yield "G5b_longshot_yardstick", horizon


def _frame_match(generator, members):
    """Recheck every relation at admission, even externally proposed pairs."""
    if not 2 <= len(members) <= 5 or generator not in _FRAME_CLAIMS:
        return False
    if len(members) > 2 and not generator.startswith("G1"):
        return False
    if len({m["atom_id"] for m in members}) != len(members):
        return False
    if len({_display_title(m).casefold() for m in members}) != len(members):
        return False
    probs = sorted((round(_atom_prob(a), 4) for a in members), reverse=True)
    if probs[0] == probs[1]:
        return False
    predicates = {a["predicate_family"] for a in members}
    domains = {a["life_domain"] for a in members}
    if generator not in {"G2_persona_crossroads", "G1b_multi_honor"} and not _distinct_subjects(members):
        return False
    a, b = members[:2]
    if generator != "G6_llm_scout":
        shared = set.intersection(*(set(_indices_for(m)) for m in members))
        if generator == "matched_random_control":
            return (
                all(gen.startswith("G5") for gen, _ in shared) and len(predicates) == 2
            )
        slot = generator
        if generator in {"G1_parallel_family", "G1b_cross_format"}:
            if (len({m["atom_kind"] for m in members}) > 1) != (
                generator == "G1b_cross_format"
            ):
                return False
            slot = "G1_parallel_family"
        if not any(gen == slot for gen, _ in shared):
            return False
        if generator.startswith("G5"):
            width = 0.035 if generator.startswith("G5a") else 0.030
            return (
                _within_margin(_atom_prob(a), _atom_prob(b), width)
                and len(domains) == 2
                and len(predicates) == 2
                and all(gen.startswith("G5") for gen, _ in shared)
            )
    opposite = (a["polarity"] or 0) * (b["polarity"] or 0) == -1
    if generator == "G1b_multi_honor":
        return len({_honor(m) for m in members}) == len(members)
    if generator == "G2_persona_crossroads":
        return len(predicates) == 2 and (len(domains) == 2 or opposite)
    if generator == "G3_civic_collision":
        return len(domains) == 2 and len(predicates) == 2
    if generator == "G6_llm_scout":
        return len(predicates) == 2 and (
            opposite or abs(_atom_stakes(a) - _atom_stakes(b)) >= 1.0
        )
    return True


def _retain_parallel(pool, limit=500):
    """Give an unseen subject its best group before adding more variations."""
    if len(pool) <= limit:
        return pool
    seen = set()
    leaders, repeats = [], []
    for ids, value in sorted(pool.items(), key=lambda it: (-it[1][0], it[0])):
        subjects = {s for a in value[2] for s in subject_tokens(a)}
        if subjects - seen:
            leaders.append((ids, value))
            seen.update(subjects)
        else:
            repeats.append((ids, value))
        if len(leaders) == limit:
            break
    return dict((leaders + repeats)[:limit])


def _conflict_runs(generator, bucket, *, skip_linked=False):
    """Keep nearby options first, then skip runs that cannot supply a rival.

    The input is sorted by price. Skip contiguous runs of a hard conflict in
    one step, then check each surviving pair in full. Full proposals are
    bounded even when several different conflicts alternate. The ordinary window
    is always examined first and retains its order.
    """
    parallel = generator.startswith("G1")
    fields = [
        "story_cluster_id",
        "entailment_group_id",
        "twin_equivalence_id",
        "parent_group_id",
    ]
    if generator in {
        "G2_persona_crossroads",
        "G3_civic_collision",
    } or generator.startswith("G5"):
        fields.append("predicate_family")
    if generator == "G3_civic_collision" or generator.startswith("G5"):
        fields.append("life_domain")
    n = len(bucket)
    columns = [
        [_story(row) if field == "story_cluster_id" else row.get(field) for row in bucket] for field in fields
    ]
    if skip_linked and generator.startswith("G5"):
        # G5 cannot reuse a G3 place or a G4 numerical relation. Match
        # the admission keys exactly, including their missing-value rules.
        # Admission also rejects equal displayed titles, including those
        # without lexical tokens. Wrap the key so no title is a null sentinel.
        columns.append([(_display_title(row).casefold(),) for row in bucket])
        for key in ("geo_state", "geo_anchor"):
            columns.append([_civic_key(row.get(key)) for row in bucket])
        columns.append([row.get("_number_key") or None for row in bucket])
    if generator == "G1b_multi_honor":
        columns.append([_honor(row) for row in bucket])
    elif generator != "G2_persona_crossroads":
        columns.append([_subject(row) for row in bucket])
    if not parallel:
        columns.append([round(_atom_prob(row), 4) for row in bucket])
    runs = []
    for values in columns:
        stop = list(range(1, n + 1))
        for j in range(n - 2, -1, -1):
            if values[j] == values[j + 1]:
                stop[j] = stop[j + 1]
        runs.append((values, stop))

    return runs


def _yardstick_skip(bucket):
    """Jump over a union of two blockers, even if they alternate.

    An interval is blocked iff its length equals the number sharing the
    domain plus those sharing the predicate minus the intersection. Three
    linear posting lists support a binary search without all-pairs storage.
    """
    from bisect import bisect_left

    domains, predicates, both = (defaultdict(list) for _ in range(3))
    for j, b in enumerate(bucket):
        d, p = b["life_domain"], b["predicate_family"]
        domains[d].append(j)
        predicates[p].append(j)
        both[d, p].append(j)

    def first(anchor, start):
        d, p = anchor["life_domain"], anchor["predicate_family"]
        if bucket[start]["life_domain"] != d and bucket[start]["predicate_family"] != p:
            return start

        def count(end):
            return (
                bisect_left(domains[d], end)
                + bisect_left(predicates[p], end)
                - bisect_left(both[d, p], end)
            )

        before = count(start)
        low, high = start, len(bucket)
        while low < high:
            mid = (low + high) // 2
            if count(mid + 1) - before == mid + 1 - start:
                low = mid + 1
            else:
                high = mid
        return low

    return first


def _word_skip(words):
    """Find the next possible G5 rival without scanning repeated wording.

    Each node stores the intersection of titles in a contiguous price interval
    and its maximum title length in tokens. The shared hits lower-bound every
    intersection, and hence give an upper bound on each union. Only prune if
    even this conservative Jaccard exceeds the hard veto. Leaves are exact.
    """
    n = len(words)
    size = 1 << (n - 1).bit_length()
    nodes = [(set(), 0)] * (2 * size)
    for j, tokens in enumerate(words):
        nodes[size + j] = tokens, len(tokens)
    for j in range(size - 1, 0, -1):
        a, x = nodes[2 * j]
        b, y = nodes[2 * j + 1]
        nodes[j] = a & b, max(x, y)

    def first(anchor, start, node=1, lo=0, hi=size):
        if hi <= start or lo >= n:
            return n
        common, longest = nodes[node]
        hits = len(anchor & common)
        if hits and hits / (len(anchor) + longest - hits) > _LEXICAL_LIMIT:
            return n
        if hi == lo + 1:
            return lo
        mid = (lo + hi) // 2
        found = first(anchor, start, 2 * node, lo, mid)
        if found < n:
            return found
        return first(anchor, start, 2 * node + 1, mid, hi)

    return first


def _subject_run_ends(subjects):
    """For each spelling, skip only neighbors known to share that spelling."""
    ends = [{} for _ in range(len(subjects) + 1)]
    for j in range(len(subjects) - 1, -1, -1):
        ends[j] = {t: ends[j + 1].get(t, j + 1) for t in subjects[j]}
    return ends


def _common_vetoes(words, runs, subjects=()):
    """Index frequent conflicts that can alternate across the price window.

    Store at most 16 bitsets per column, independently of the number of
    distinct values. Single-use words cannot be in another row's intersection
    but still count in its union. Everything unindexed takes the ordinary path.
    """
    n = len(words)
    universe = (1 << n) - 1

    def masks(values, *, multiple=False):
        counts = Counter(t for row in values for t in row) if multiple else Counter(values)
        frequent = {
            key: bytearray((n + 7) // 8)
            for key, count in counts.most_common(16)
            if count > 1 and key not in ("", None, "unknown")
        }
        for j, row in enumerate(values):
            for key in row if multiple else (row,):
                if key in frequent:
                    frequent[key][j // 8] |= 1 << (j % 8)
        return {key: int.from_bytes(bits, "little") for key, bits in frequent.items()}

    conflicts = [(values, masks(values)) for values, _ in runs]
    aliases = masks(subjects, multiple=True)
    counts = Counter(t for w in words for t in w)
    titles = masks([(frozenset(t for t in w if counts[t] > 1), len(w)) for w in words])

    def remaining(i):
        blocked = 0
        for values, index in conflicts:
            blocked |= index.get(values[i], 0)
        if subjects:
            for token in subjects[i]:
                blocked |= aliases.get(token, 0)
        for (common, size), positions in titles.items():
            hits = len(words[i] & common)
            if hits and hits / (len(words[i]) + size - hits) > _LEXICAL_LIMIT:
                blocked |= positions
        return universe ^ blocked

    return remaining


def _price_window(generator, bucket, propose, *, refill, stable=True, lexical=True):
    """Fill at most four local proposals per anchor using the same vetoes."""
    parallel = generator.startswith("G1")
    width = 4
    n = len(bucket)
    runs = (
        _conflict_runs(generator, bucket, skip_linked=stable and lexical)
        if refill and n > width + 1
        else []
    )

    skip_union = (
        _yardstick_skip(bucket)
        if stable and runs and generator.startswith("G5")
        else None
    )

    words = [_tokens(_display_title(b)) for b in bucket] if skip_union and lexical else []
    # Use exactly the same aliases as _distinct_subjects. A shared
    # secondary spelling is a veto even if the preferred keys differ.
    subjects = [subject_tokens(b) for b in bucket] if words else []
    ends = _subject_run_ends(subjects)
    word_skip = common_vetoes = None
    margin = 0.035 if generator.startswith("G5a") else 0.030

    def add(group, j):
        trial = [bucket[k] for k in group] + [bucket[j]]
        if not propose(_lineup_relation(generator, trial), trial):
            return False
        if parallel:
            group.append(j)
        return True

    for i, anchor in enumerate(bucket[:-1]):
        group = [i]
        initial = list(range(i + 1, min(i + width + 1, n)))
        if parallel:
            initial.sort(key=lambda j, a=anchor: -_cosine(a, bucket[j]))
        accepted = sum(add(group, j) for j in initial)
        if not runs or accepted == width:
            continue

        # A parallel lineup must be disjoint from all its chosen options.
        # For independent pairs only the anchor is shared. Cap probes even
        # if several different kinds of conflict alternate.
        j = i + width + 1
        probes = 0
        scans = 0
        available = None
        while probes < 16 and j < n and accepted < width:
            scans += 1
            if words and scans > 8:
                if common_vetoes is None:
                    common_vetoes = _common_vetoes(words, runs, subjects)
                if available is None:
                    available = common_vetoes(i)
                # Jump to the lowest surviving position without reordering.
                suffix = available >> j
                if not suffix:
                    break
                j += (suffix & -suffix).bit_length() - 1
            if skip_union:
                j = skip_union(anchor, j)
                if j == n:
                    break
                if words and not _within_margin(_atom_prob(anchor), _atom_prob(bucket[j]), margin):
                    break  # All later prices are farther away.
            skip = max(
                (
                    stop[j]
                    for values, stop in runs
                    if values[j] not in ("", None, "unknown")
                    and any(values[k] == values[j] for k in group)
                ),
                default=j,
            )
            if subjects:
                for token in subjects[i]:
                    skip = max(skip, ends[j].get(token, j))
            if skip > j:
                j = skip
                # G5 structural conflicts can also be wording conflicts.
                # Charge only a surviving probe, regardless of veto order.
                if words:
                    continue
            elif words and _set_jaccard(words[i], words[j]) > _LEXICAL_LIMIT:
                # The heterogeneous-pair veto is unconditional for G5.
                # A known rejection cannot consume a search probe.
                j += 1
                # Pay for the index only after a long run of rejected rivals.
                if j - i > 12 and j < n:
                    if word_skip is None:
                        word_skip = _word_skip(words)
                    j = word_skip(words[i], j)
                continue
            else:
                accepted += add(group, j)
                j += 1
            probes += 1


def _lineup_relation(generator, group):
    if generator == "G1_parallel_family" and len({m["atom_kind"] for m in group}) > 1:
        return "G1b_cross_format"
    return generator


def _frame_candidates(
    atoms,
    single_scores,
    g6_proposals,
    *,
    hybrid=True,
    refill=True,
    contrast=True,
    stable=True,
    lexical=True,
    bridges_only=False,
):
    """Slot joins and dense retrieval. Bound both fan-out and retained proposals."""
    by_id = {a["atom_id"]: a for a in atoms}
    index = defaultdict(list)
    for a in atoms:
        for key in _indices_for(a):
            index[key].append(a)

    # Retain the highest-priority proposals per relation over the entire
    # catalog. Only these pay for copy compilation and the detailed rubric.
    best = defaultdict(dict)

    def propose(gen, group) -> bool:
        if not _frame_match(gen, group):
            return False
        ids = tuple(sorted(a["atom_id"] for a in group))
        pool = best[gen]
        if ids in pool:
            return True
        if not _all_pairs_valid(
            group, allow_parallel_same_predicate=gen.startswith("G1")
        ):
            return False
        similarity = min(_cosine(a, b) for a, b in itertools.combinations(group, 2))
        if gen == "G6_llm_scout" and similarity <= 0:
            return False
        # Cross-domain yardsticks benefit from distance, not paraphrases.
        cohesion = (1 + (-similarity if gen.startswith("G5") else similarity)) / 2
        p1, p2 = sorted((_atom_prob(a) for a in group), reverse=True)[:2]
        priority = (
            min(map(_atom_fam, group)) / 4 + cohesion + math.exp(-(p1 - p2) / 0.12)
        )
        pool[ids] = (priority, cohesion, group)
        if len(pool) >= 1000:
            if hybrid and gen.startswith("G1"):
                best[gen] = _retain_parallel(pool)
            else:
                best[gen] = dict(heapq.nlargest(500, pool.items(), key=lambda kv: kv[1][0]))

        return True

    for (gen, _), bucket in index.items():
        if len(bucket) < 2:
            continue
        # Keep the close-probability search. For parallel lineups also
        # search across the cohort, even when the closest analogy is far
        # away in price. Replaying an earlier research panel is immutable.
        bucket.sort(key=lambda a: (_atom_prob(a), a["atom_id"]))
        if bridges_only:
            from .competitive import bridge_window

            bridge_window(gen, bucket, propose)
            continue
        # Original development panels retain their exact search. Full
        # yardsticks may skip same-domain or tied runs inside the same
        # price margin. The full relation check still applies to each pair.
        _price_window(
            gen,
            bucket,
            propose,
            refill=hybrid and refill and (contrast or not gen.startswith("G5")),
            stable=stable,
            lexical=lexical,
        )
        if not hybrid or len(bucket) <= 2 or not gen.startswith("G1"):
            continue
        from .parallel_neighbors import parallel_neighbors
        for a, neighbors in parallel_neighbors(bucket):
            group = [a]
            for b in neighbors:
                if len(group) == 5:
                    break
                relation = _lineup_relation(gen, [*group, b])
                if propose(relation, group + [b]):
                    group.append(b)
    if not bridges_only:
        for a, b in _dense_neighbors(
            atoms, contrast=hybrid and refill and contrast, stable=stable, lexical=lexical
        ):
            propose("G6_llm_scout", [a, b])
    for prop in (() if bridges_only else g6_proposals or []):
        ids = prop.get("atom_ids") or []
        if len(ids) == 2 and all(aid in by_id for aid in ids):
            # Untrusted notes or claimed causal links are never forwarded.
            propose("G6_llm_scout", [by_id[aid] for aid in ids])

    results = []
    for gen, pool in best.items():
        if hybrid and gen.startswith("G1"):
            pool = _retain_parallel(pool)
        for _, cohesion, members in heapq.nlargest(
            500, pool.values(), key=lambda x: x[0]
        ):
            results.append(
                _build_candidate(
                    gen, members, single_scores=single_scores, group_cohesion=cohesion
                )
            )
    return results


def _semantic_atoms(conn, development_panel=0):
    if not development_panel:
        return _load_valid_atoms(conn, require_semantics=True)
    from .semantics import development_rows

    rows = development_rows(conn, size=development_panel)
    excluded = excluded_stories(conn)
    return _frame_pool(
        row
        for row in rows
        if row["model_version"].startswith("tier1:development-")
        and row["is_sealed_eval"] == 0
        and row["story_cluster_id"] not in excluded
        and row["book_valid"] == row["taste_valid"] == 1
        and row["event_linked"] == 0
        and row["atom_kind"] in {"binary_market", "field_outcome_leg"}
        and row["p_market"] is not None
        and 0.002 <= row["p_market"] <= 0.998
    )


def _available_slots(conn, snapshot, development_panel):
    """Every shortlisted card counts against one shared snapshot limit."""
    table = "tier2_shortlists" if development_panel else "tier2_development_shortlists"
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone():
        return 300
    allocated = conn.execute(
        f"SELECT COALESCE(sum(size),0) FROM {table} WHERE snapshot=?", (snapshot,)
    ).fetchone()[0]
    return 300 - allocated


def _fits_reader(candidate, by_id):
    """Do not pay to verify options the product will have to discard."""
    from .card_faces import combo_face

    try:
        combo_face(candidate.prompt, candidate.titles, [by_id[a] for a in candidate.atom_ids])
    except ValueError:
        return False
    return True


def _extend_tied_lineups(chosen, valid, by_id, min_anchors):
    """Prefer more distinct options only on an exact tie with a nested lineup.

    Protect all other shortlisted choices, including their story aliases, and
    retain enough measured pairs for the requested control comparisons.
    """
    from .stage_batches import _combo_marks

    def measured(c):
        return (
            c.generator != "matched_random_control"
            and len(c.atom_ids) == 2
            and all(by_id[k].get("volume_24h") is not None for k in c.atom_ids)
        )

    occupied = set().union(*(_combo_marks(c, by_id) for c in chosen))
    anchors = sum(map(measured, chosen))
    options = defaultdict(list)
    for c in valid:
        if c.generator.startswith("G1") and len(c.atom_ids) > 2:
            options[c.generator, c.score, c.w1_score].append(c)
    for current in chosen:
        tied = options.get((current.generator, current.score, current.w1_score))
        if not tied or (measured(current) and anchors <= min_anchors):
            yield current
            continue
        base = set(current.atom_ids)
        existing = _combo_marks(current, by_id)
        for candidate in sorted(tied, key=lambda c: (-len(c.atom_ids), c.combo_id)):
            if not base < set(candidate.atom_ids):
                continue
            extra = _combo_marks(candidate, by_id) - existing
            if not occupied.intersection(extra):
                occupied.update(extra)
                anchors -= measured(current)
                yield candidate
                break
        else:
            yield current


def _final_lineups(shortlist, alternatives, atoms, reserved):
    """Extend after controls are drawn so a tie cannot reshuffle the study."""
    from .stage_batches import _select_batch_2_combos

    if not alternatives or not shortlist:
        return shortlist
    by_id = {a["atom_id"]: a for a in atoms}
    extended = list(
        _extend_tied_lineups(shortlist, alternatives, by_id, min(6, reserved))
    )
    if extended == shortlist:
        return shortlist

    def selected(cards):
        # Each position is unchanged or a strict superset. Require exactly
        # the same selected positions, arms, control identities and anchors.
        positions = {c.combo_id: i for i, c in enumerate(cards)}
        rows = _select_batch_2_combos(
            cards, [], atoms, random.Random(472), require_verified=True
        )
        return {
            positions[r["candidate"].combo_id]: (r["acquisition_arm"], r["match"])
            for r in rows
        }

    return extended if selected(extended) == selected(shortlist) else shortlist


def _study_priority(ranked, atoms, *, alternatives=None):
    """Reserve viable ingredients before a common relation consumes a scarce one.

    This is a dry run of the existing slate constraints. It uses no grades,
    creates no assignments and confers no verification on a candidate.
    """
    from .stage_batches import _select_batch_2_combos

    by_id = {a["atom_id"]: a for a in atoms}
    valid = [c for c in ranked if _fits_reader(c, by_id)]
    provisional = _select_batch_2_combos(
        valid, [], atoms, random.Random(472), require_verified=True
    )
    if alternatives is not None:
        alternatives.extend(
            c for c in valid if c.generator.startswith("G1") and len(c.atom_ids) > 2
        )
    priority = {row["candidate"].combo_id for row in provisional}
    return sorted(valid, key=lambda c: c.combo_id not in priority)


def semantic_shortlist(
    path: Path, *, limit: int = 300, development_panel: int = 0, evidence=None
) -> list[ComboCandidate]:
    """Blind Stage 0 pool, including matched control slots within the cap."""
    if not 1 <= limit <= 300:
        raise ValueError("Tier 2 requires a shortlist of at most 300")
    with closing(sqlite3.connect(str(path))) as conn:
        conn.row_factory = sqlite3.Row
        # Tier 2 binds the original twin representative and exact source keys.
        # Keep screen metadata out of the verification digest for older receipts.
        atoms = _pick_representative_per_twin(_semantic_atoms(conn, development_panel))
        if evidence is not None:
            from .competitive import selection_input, screen_member
            from .fresh_trial import FreshTrial
            from .exposure import offer_components

            if development_panel:
                raise ValueError("cannot change a historical panel")
            screen = selection_input(evidence)
            grader = evidence["grader_id"]
            excluded, components = offer_components(conn, grader)
            trial = FreshTrial(conn, evidence, components, excluded, grader, datetime.now(UTC))
            crypto = {r[0] for r in conn.execute(
                "SELECT atom_id FROM market_atoms WHERE is_crypto=1"
            )}
            atoms = [
                dict(a, _screen_cluster=cluster)
                for a in atoms
                if a["atom_id"] in trial.allowed and a["atom_id"] not in crypto
                and (cluster := screen_member(a, screen))
            ]
        if not atoms:
            return []
        if not development_panel:
            from .split_guard import story_components

            if evidence is None:
                _, components = story_components(conn)
            else:
                components = trial.components
            for a in atoms:
                a["exposure_component"] = components[a["story_cluster_id"]]
        limit = min(
            limit, _available_slots(conn, atoms[0]["snapshot_id"], development_panel)
        )
    return _shortlist_atoms(atoms, limit, development_panel, bridges_only=evidence is not None)


def _shortlist_atoms(
    atoms,
    limit,
    development_panel,
    *,
    refill=True,
    lineups=True,
    contrast=True,
    protect=True,
    stable=True,
    lexical=True,
    audit_pairs=None,
    bridges_only=False,
):
    """Pure Stage 0 selection. No receipts, grades or provider calls."""
    from .stage_batches import _build_matched_random_controls, _select_batch_2_combos

    if limit <= 0:
        return []
    stable = stable and not development_panel and contrast and refill
    if stable:
        # Same order for representatives, anchors and both seeded control pools.
        atoms = sorted(atoms, key=lambda a: a["atom_id"])
    reserved = min(12, limit // 5)
    alternatives = [] if refill and lineups and not development_panel and not bridges_only else None
    proposals = _rank_atoms(
        atoms,
        require_semantics=True,
        top_k=limit,
        hybrid=not development_panel,
        protect_study=not development_panel,
        audit_pairs=audit_pairs,
        bridges_only=bridges_only,
        refill=refill,
        alternatives=alternatives,
        contrast=contrast,
        stable=stable,
        lexical=lexical,
    )

    if not reserved or not proposals:
        return _final_lineups(proposals, alternatives, atoms, reserved)
    # Protect a core of anchors before filling the tail. Reserving every
    # proposed leg first can leave no eligible legs for matched controls.
    core = proposals[:min(limit - reserved, max(1, len(proposals) // 3))]
    def assemble(anchors):
        """One fixed random draw. Exclude anchors before sampling controls."""
        protected = {c.combo_id for c in anchors}
        tail = [c for c in proposals if c.combo_id not in protected]
        controls = _build_matched_random_controls(
            atoms,
            anchors,
            {c.combo_id for c in proposals},
            random.Random(472),
            n_fam_matched=reserved // 2,
            n_prob_matched=reserved - reserved // 2,
            check_shortlist=not development_panel,
            competitive_only=bridges_only,
        )
        by_id = {a["atom_id"]: a for a in atoms}
        exposures = Counter()
        used = set()
        admitted = []
        for c in anchors + controls + tail:
            if len(admitted) == limit:
                break
            group = [by_id[k] for k in c.atom_ids]
            subjects = {t for m in group for t in subject_tokens(m)}
            if used.intersection(c.atom_ids) or any(
                exposures[t] >= 2 for t in subjects
            ):
                continue
            if c.generator == "matched_random_control":
                if not _frame_match(c.generator, group):
                    continue
                if not development_panel and not _fits_reader(c, by_id):
                    continue
            admitted.append(c)
            used.update(c.atom_ids)
            exposures.update(subjects)
        return _final_lineups(admitted, alternatives, atoms, reserved)

    first = assemble(core)
    if development_panel or not protect or not contrast or not refill:
        return first

    def draw(candidates):
        return _select_batch_2_combos(
            candidates, [], atoms, random.Random(472), require_verified=True
        )

    # A control drawn from outside the first third can still consume a
    # selected ingredient. Protect the provisional questions on this same
    # slate. Do not reserve the entire tail or sacrifice another study arm.
    baseline = draw(first)
    planned = [row["candidate"] for row in draw(proposals)]
    if len(planned) <= len(baseline) - sum(bool(row["match"]) for row in baseline):
        return first
    protected = {c.combo_id for c in planned}
    extra = [c for c in core if c.combo_id not in protected]
    second = assemble((planned + extra)[: limit - reserved])
    trial = draw(second)

    def coverage(rows):
        return Counter(row["acquisition_arm"] for row in rows)

    if (
        len(trial) > len(baseline)
        and coverage(trial) >= coverage(baseline)
        and sum(len(r["candidate"].atom_ids) > 2 for r in trial)
        >= sum(len(r["candidate"].atom_ids) > 2 for r in baseline)
    ):
        return second
    return first


def _legacy_candidates(rep_atoms, atom_map, single_scores, g6_proposals):
    """Deterministic offline baseline only, never admitted to Tier 2."""
    # Build 5 inverted indices
    idx_predicate: dict[str, list[dict[str, Any]]] = defaultdict(list)
    idx_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    idx_geo: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    idx_salient_num: dict[tuple[str, float], list[dict[str, Any]]] = defaultdict(list)

    for a in rep_atoms:
        pred = (a.get("predicate_family") or "").strip()
        if pred:
            idx_predicate[pred].append(a)
        for ent in sorted(_link_keys(a)):
            idx_entity[ent].append(a)
        ga = a.get("geo_anchor")
        gs = a.get("geo_state")
        if ga and ga.count(":") >= 2:
            idx_geo[("city", ga)].append(a)
        if gs:
            idx_geo[("state", gs)].append(a)
        su = a.get("salient_unit")
        sn = a.get("salient_number")
        if su and sn is not None:
            key_val = round(float(sn), 2)
            idx_salient_num[(su, key_val)].append(a)

    # Run all 6+ operators
    candidates: list[ComboCandidate] = []
    candidates.extend(
        _gen_g1_parallel_family(idx_predicate, single_scores=single_scores)
    )
    candidates.extend(_gen_g1b_multi_honor(idx_entity, single_scores=single_scores))
    candidates.extend(
        _gen_g2_persona_crossroads(idx_entity, single_scores=single_scores)
    )
    candidates.extend(_gen_g3_civic_collision(idx_geo, single_scores=single_scores))
    candidates.extend(
        _gen_g4_numeric_rhyme(idx_salient_num, single_scores=single_scores)
    )
    candidates.extend(
        _gen_g5_orthogonal_yardstick(rep_atoms, single_scores=single_scores)
    )
    candidates.extend(
        _gen_g6_llm_scout(atom_map, g6_proposals, single_scores=single_scores)
    )

    return candidates


def generate_and_rank_combinations(
    warehouse_db_path: Path,
    *,
    max_candidates: int = 2000,
    top_k: int = 60,
    single_scores: dict[str, float] | None = None,
    g6_proposals: list[dict[str, Any]] | None = None,
    require_semantics: bool | None = None,
) -> list[ComboCandidate]:
    """Use Tier 1 when published. The offline legacy path cannot enter Tier 2."""
    conn = sqlite3.connect(str(warehouse_db_path))
    conn.row_factory = sqlite3.Row
    try:
        if require_semantics is None:
            require_semantics = bool(
                conn.execute(
                    "SELECT 1 FROM atom_semantics WHERE model_version LIKE 'tier1:%' LIMIT 1"
                ).fetchone()
            )
        all_atoms = _load_valid_atoms(conn, require_semantics=require_semantics)
    finally:
        conn.close()

    return _rank_atoms(
        all_atoms,
        max_candidates=max_candidates,
        top_k=top_k,
        single_scores=single_scores,
        g6_proposals=g6_proposals,
        require_semantics=require_semantics,
    )


def _rank_atoms(
    all_atoms,
    *,
    max_candidates=2000,
    top_k=60,
    single_scores=None,
    g6_proposals=None,
    require_semantics=True,
    hybrid=True,
    refill=True,
    contrast=True,
    stable=True,
    lexical=True,
    alternatives=None,
    protect_study=False,
    audit_pairs=None,
    bridges_only=False,
):
    all_atoms = [a for a in all_atoms if _eligible_member(a)]
    if len(all_atoms) < 2:
        return []

    atom_map = {a["atom_id"]: a for a in all_atoms}
    rep_atoms = _pick_representative_per_twin(all_atoms)

    if single_scores:
        single_scores = _SingleScores(single_scores)
    if require_semantics:
        candidates = _frame_candidates(
            rep_atoms,
            single_scores,
            g6_proposals,
            hybrid=hybrid,
            refill=refill,
            contrast=contrast,
            stable=stable,
            lexical=lexical,
            bridges_only=bridges_only,
        )
    else:
        candidates = _legacy_candidates(
            rep_atoms, atom_map, single_scores, g6_proposals
        )

    # Prefer specific typed links over a generic scout on the same ingredients.
    best_by_key: dict[tuple[str, ...], ComboCandidate] = {}
    for c in candidates:
        if c.generator not in {"G2_persona_crossroads", "G1b_multi_honor"} and not _distinct_subjects(
            atom_map[aid] for aid in c.atom_ids
        ):
            continue
        key = tuple(sorted(c.atom_ids))
        prev = best_by_key.get(key)
        if prev is None or (
            (not require_semantics or c.generator != "G6_llm_scout")
            and c.score > prev.score
        ):
            best_by_key[key] = c

    ranked = sorted(
        best_by_key.values(), key=lambda c: (-c.score, -c.w1_score, c.combo_id)
    )
    if require_semantics:
        # Reserve the leading candidates in each operator before global cuts.
        # Otherwise an abundant family can crowd out every rarer arm.
        counts = Counter()
        leaders, rest = [], []
        for c in ranked:
            counts[c.generator] += 1
            target = (
                leaders if counts[c.generator] <= top_k // len(_FRAME_CLAIMS) else rest
            )
            target.append(c)
        ranked = leaders + rest
        if protect_study:
            ranked = _study_priority(ranked, all_atoms, alternatives=alternatives)
            if audit_pairs is not None:
                # Capture only real, reader-valid Stage 0 candidates. The audit
                # cannot turn a subset of a longer question into a verified pair.
                audit_pairs.update(
                    ((c.generator, frozenset(c.atom_ids)), c)
                    for c in ranked
                    if len(c.atom_ids) == 2
                )
    ranked = ranked[:max_candidates]

    # Diversity selection: soft cap max_appearances_per_entity = 2 in top 50,
    # max 1 atom reused across top 50, plus balanced generator quota on pass 1.
    selected: list[ComboCandidate] = []
    selected_ids: set[str] = set()
    ent_counts: Counter[str] = Counter()
    atom_counts: Counter[str] = Counter()
    gen_counts: Counter[str] = Counter()

    # The offline fallback has no protected operator shortlist. Give each
    # operator one opportunity before filling remaining slots by score.
    # This prevents a second generic juxtaposition consuming the last
    # eligible ingredient for a more specific link on a small catalog.
    per_gen_soft_cap = max(6, top_k // 5) if require_semantics else 1

    def _try_pass(max_ent: int, max_atom: int, enforce_gen_cap: bool) -> None:
        for c in ranked:
            if len(selected) >= top_k:
                return
            if c.combo_id in selected_ids:
                continue
            if enforce_gen_cap and gen_counts[c.generator] >= per_gen_soft_cap:
                continue
            if any(atom_counts[aid] >= max_atom for aid in c.atom_ids):
                continue
            unique_ents = {t for aid in c.atom_ids for t in subject_tokens(atom_map[aid])}
            if any(ent_counts[e] >= max_ent for e in unique_ents):
                continue
            selected.append(c)
            selected_ids.add(c.combo_id)
            gen_counts[c.generator] += 1
            for aid in c.atom_ids:
                atom_counts[aid] += 1
            for e in unique_ents:
                ent_counts[e] += 1

    # Pass 1: strict diversity (disjoint atoms, max 2 per entity, balanced generators)
    _try_pass(max_ent=2, max_atom=1, enforce_gen_cap=True)
    # Pass 2: drop generator cap, keep strict entity & atom caps
    _try_pass(max_ent=2, max_atom=1, enforce_gen_cap=False)
    # A shortage cannot justify a repeated ingredient or a third exposure.
    return selected


# ---------------------------------------------------------------------------
# Historical Combination Redundancy Audit
# ---------------------------------------------------------------------------


def audit_historical_combos_redundancy(
    conn: sqlite3.Connection, combo_rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """Run Stage 0 ``forbidden_pair`` over historical combinations to measure veto rates."""
    atom_ids: set[str] = set()
    for row in combo_rows:
        ids = row.get("atom_ids")
        if not ids and row.get("atom_ids_json"):
            try:
                ids = json.loads(row["atom_ids_json"])
            except (TypeError, ValueError):
                ids = []
        if isinstance(ids, (list, tuple)):
            for aid in ids:
                if isinstance(aid, str) and aid:
                    atom_ids.add(aid)

    atom_map: dict[str, dict[str, Any]] = {}
    excluded = _excluded_json(conn)
    id_list = sorted(atom_ids)
    for i in range(0, len(id_list), 900):
        sub = id_list[i : i + 900]
        ph = ",".join("?" for _ in sub)
        rows = conn.execute(
            f"""
            SELECT m.atom_id, m.parent_group_id, m.raw_title, m.canonical_proposition,
                   m.twin_equivalence_id, m.entailment_group_id, m.story_cluster_id,
                   s.primary_entity, s.primary_entity_type, s.predicate_family,
                   m.alias_subject_id, s.model_version, s.secondary_entity
            FROM market_atoms m
            LEFT JOIN atom_semantics s ON s.atom_id = m.atom_id
            WHERE m.atom_id IN ({ph}) AND m.is_sealed_eval=0 AND m.event_linked=0
              AND m.story_cluster_id <> ''
              AND m.story_cluster_id NOT IN (SELECT value FROM json_each(?))
            """,
            (*sub, excluded),
        ).fetchall()
        for r in rows:
            atom_map[r[0]] = {
                "atom_id": r[0],
                "parent_group_id": r[1],
                "raw_title": r[2],
                "canonical_proposition": r[3],
                "twin_equivalence_id": r[4],
                "entailment_group_id": r[5],
                "story_cluster_id": r[6],
                "primary_entity": r[7],
                "primary_entity_type": r[8],
                "predicate_family": r[9],
                "alias_subject_id": r[10],
                "model_version": r[11],
                "secondary_entity": r[12],
            }

    total_checked = 0
    vetoed_combos = 0
    reason_counts: Counter[str] = Counter()
    pair_reason_counts: Counter[str] = Counter()
    samples: list[dict[str, Any]] = []

    for row in combo_rows:
        ids = row.get("atom_ids")
        if not ids and row.get("atom_ids_json"):
            try:
                ids = json.loads(row["atom_ids_json"])
            except (TypeError, ValueError):
                ids = []
        if not isinstance(ids, (list, tuple)):
            continue
        if len(ids) < 2:
            continue
        total_checked += 1
        if any(aid not in atom_map for aid in ids):
            # Assignment-level exclusion. Do not read or sample withheld content.
            reason_counts["ineligible_or_missing"] += 1
            vetoed_combos += 1
            continue
        members = [atom_map[aid] for aid in ids]
        reasons: list[str] = []
        for a, b in itertools.combinations(members, 2):
            veto, reason = forbidden_pair(a, b)
            if veto:
                reasons.append(reason)
                pair_reason_counts[reason] += 1
        if reasons:
            vetoed_combos += 1
            reason_counts[reasons[0]] += 1
            if len(samples) < 15:
                samples.append(
                    {
                        "item_key": row.get("item_key") or row.get("combo_id"),
                        "primary_reason": reasons[0],
                        "all_reasons": sorted(set(reasons)),
                        "titles": [m.get("raw_title") for m in members],
                    }
                )

    ineligible = reason_counts["ineligible_or_missing"]
    measurable = total_checked - ineligible
    redundant = vetoed_combos - ineligible
    return {
        "ineligible_or_missing": ineligible,
        "measurable_combos": measurable,
        "redundant_combos": redundant,
        "redundancy_rate": round(redundant / measurable, 4) if measurable else None,
        "total_combos_checked": total_checked,
        "vetoed_combos": vetoed_combos,
        "veto_rate": round(vetoed_combos / max(1, total_checked), 4),
        "primary_reason_counts": dict(reason_counts.most_common()),
        "pair_reason_counts": dict(pair_reason_counts.most_common()),
        "sample_vetoed": samples,
    }


# ---------------------------------------------------------------------------
# Offline combination ranker. Evaluation requires disjoint held-out questions.
# ---------------------------------------------------------------------------

_COMBO_GENS = (
    "G1_parallel_family",
    "G1b_cross_format",
    "G1b_multi_honor",
    "G2_persona_crossroads",
    "G3_civic_collision",
    "G4_numeric_rhyme",
    "G5a_contested_yardstick",
    "G5b_longshot_yardstick",
    "G6_llm_scout",
    "matched_random_control",
)


def _combo_feature_vector(
    generator: str,
    feats: dict[str, Any],
    w1_score: float = 0.0,
) -> list[float]:
    vec = [1.0 if generator == g else 0.0 for g in _COMBO_GENS]
    for key, scale in (
        ("fam_floor", 4.0),
        ("fam_mean", 4.0),
        ("prob_tension", 1.0),
        ("intuition_inversion", 1.0),
        ("stakes_contrast", 4.0),
        ("antipodal_bonus", 1.0),
        ("ordinary_ingredients", 1.0),
        ("group_cohesion", 1.0),
        ("synergy_score", 1.0),
        ("tier2_snap", 4.0),
        ("tier2_humor", 4.0),
        ("tier2_lift", 4.0),
        ("tier2_play", 4.0),
    ):
        raw = feats.get(key)
        vec.append(float(raw) / scale if raw is not None else 0.0)
    from .topic_priors import NAMES

    vec.extend(float(feats.get("lp_" + key, 0.0)) for key in NAMES)
    vec.append(float(w1_score) / 5.0)
    return vec


def _centered_ridge_python(rows, labels, l2):
    """Small fixed-width E2 fit for backend-only readers without NumPy."""
    def dot(a, b):
        return math.fsum(x * y for x, y in zip(a, b, strict=True))

    n = len(labels)
    mean_y = sum(labels) / n
    target = [y - mean_y for y in labels]
    columns = list(zip(*rows, strict=True))
    means = [math.fsum(col) / n for col in columns]
    centered = [[x - mu for x in col] for col, mu in zip(columns, means, strict=True)]

    # Cholesky of X'X + l2 I. Positive ridge keeps even repeated or empty
    # features nonsingular. Solve L z = X'y as each row of L becomes available.
    lower, z = [], []
    for col in centered:
        row = []
        for j, prev in enumerate(lower):
            row.append((dot(col, centered[j]) - dot(row, prev[:-1])) / prev[-1])
        pivot = dot(col, col) + l2 - dot(row, row)
        if not math.isfinite(pivot) or pivot <= 0:
            raise ValueError("invalid combination ridge system")
        diag = math.sqrt(pivot)
        z.append((dot(col, target) - dot(row, z)) / diag)
        lower.append([*row, diag])

    # L' w = z, then restore the unpenalized intercept.
    weights = [0.0] * len(z)
    for i in reversed(range(len(z))):
        rest = math.fsum(lower[j][i] * weights[j] for j in range(i + 1, len(z)))
        weights[i] = (z[i] - rest) / lower[i][i]
    return weights, mean_y - dot(means, weights)


class E2_ComboRanker:
    """Regularized experimental ranker for a Great whole-question grade."""

    def __init__(self, *, l2: float = 2.0) -> None:
        self.l2 = l2
        self.weights: list[float] = []
        self.bias: float = 0.5

    def fit(self, labeled_rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Fit only. No in-sample or full-label centered validation score."""
        self.weights, self.bias = [], 0.5
        if any(
            r.get("surface") == "label_claim" or r.get("is_sealed_eval")
            or r.get("answer") not in ("great", "keep", "fix", "dull", "drop")
            for r in labeled_rows
        ) or len({r.get("grader_id") for r in labeled_rows}) > 1:
            raise ValueError("invalid or mixed combination judgments")
        labels = [float(r["answer"] == "great") for r in labeled_rows]
        n_great = int(sum(labels))
        if len(labels) < 6 or not 0 < n_great < len(labels):
            return {"status": "insufficient_data", "n": len(labels)}
        rows = [
            _combo_feature_vector(
                r["generator"], r.get("feature_dict") or {}, float(r["w1_score"])
            )
            for r in labeled_rows
        ]
        if not all(math.isfinite(x) for row in rows for x in row):
            raise ValueError("invalid combination features")
        try:
            import numpy as np
        except ModuleNotFoundError as exc:
            if exc.name != "numpy":
                raise
            self.weights, self.bias = _centered_ridge_python(rows, labels, self.l2)
        else:
            y = np.array(labels)
            x = np.asarray(rows, dtype=np.float64)
            mid = x.mean(axis=0)
            x -= mid
            weights = np.linalg.solve(
                x.T @ x + self.l2 * np.eye(x.shape[1]), x.T @ (y - y.mean())
            )
            self.weights = weights.tolist()
            self.bias = float(y.mean() - mid @ weights)
        return {"status": "ok", "n": len(labels), "n_great": n_great}

    def _raw(self, generator, features, w1):
        values = _combo_feature_vector(generator, features, w1)
        return self.bias + sum(w*x for w,x in zip(self.weights,values,strict=True))

    def score(self, cand: ComboCandidate) -> float:
        if not self.weights:
            return cand.score
        raw = self._raw(cand.generator, cand.feature_dict, float(cand.w1_score))
        return max(0.0, min(1.0, float(raw)))

    def rerank(self, candidates: list[ComboCandidate], *, alpha: float = 0.55) -> list[ComboCandidate]:
        if not self.weights:
            return candidates
        from dataclasses import replace as _dc_replace

        out: list[ComboCandidate] = []
        for c in candidates:
            e2_s = self.score(c)
            blended = round(alpha * e2_s + (1.0 - alpha) * c.score, 5)
            fd = dict(c.feature_dict)
            fd["e2_combo_pred"] = round(e2_s, 4)
            out.append(_dc_replace(c, score=blended, feature_dict=fd))
        out.sort(key=lambda c: (-c.score, -c.w1_score, c.combo_id))
        return out
