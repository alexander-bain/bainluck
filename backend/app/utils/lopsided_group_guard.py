"""Call 217 lopsided-group guard for small (3–5 row) Discover groups (#15084).

PILLAR: DISCOVER · SHIP: a small group on a card never looks like a grouping mistake.

Rule (Call 217): in any 3–5 row group, if a single value of a tight trait
(``league``, ``team``, ``title``, or ``person``) is held by more than half of
the rows (``count * 2 > n``) but not all of them (``count < n``), the group is
lopsided. Balanced splits (e.g. ``2+2``), uniform groups (``count == n``), and
all-distinct groups (``count == 1``) stay intact.

Repairs either narrow to the majority trait and refill from ``fallback_pool``
(requiring the caller's card copy to name that shared trait) or diversify by
capping the majority trait at ``n // 2`` and refilling with non-majority rows.
When neither yields a non-lopsided group of at least ``min_members``, callers
refuse the group rather than ship a lopsided card or false copy.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TypeVar

T = TypeVar("T")

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_VERIFIED_ART_PATH = _DATA_DIR / "discover" / "verified_discover_art.json"
_PAIRED_REGISTER_PATH = _DATA_DIR / "groupings" / "paired_metric_register.json"
_SUBJECT_ART_PATH = _DATA_DIR / "groupings" / "machinery_subject_art.json"

ALL_CALL_217_TRAITS: tuple[str, ...] = ("league", "team", "title", "person")

_GENERIC_SPORT_CATEGORIES: frozenset[str] = frozenset(
    {
        "sports",
        "politics",
        "entertainment",
        "economics",
        "weather",
        "tech",
        "culture",
        "world",
        "finance",
        "general",
        "other",
        "science",
        "health",
        "crypto",
        "business",
    }
)

_LEAGUE_LABELS: dict[str, str] = {
    "basketball_nba": "NBA",
    "basketball_ncaab": "College Basketball",
    "basketball_wncaab": "Women's College Basketball",
    "basketball_wnba": "WNBA",
    "icehockey_nhl": "NHL",
    "americanfootball_nfl": "NFL",
    "americanfootball_ncaaf": "College Football",
    "baseball_mlb": "MLB",
    "soccer_epl": "Premier League",
    "soccer_uefa_champs_league": "Champions League",
    "soccer_spain_la_liga": "La Liga",
    "soccer_germany_bundesliga": "Bundesliga",
    "soccer_italy_serie_a": "Serie A",
    "soccer_france_ligue_one": "Ligue 1",
    "soccer_usa_mls": "MLS",
    "mma_mixed_martial_arts": "MMA",
    "golf_pga": "PGA Tour",
    "tennis_atp": "ATP",
    "tennis_wta": "WTA",
}

_PERSON_ART_KINDS: frozenset[str] = frozenset(
    {"person", "headshot", "portrait", "tmdb_headshot", "tmdb_person"}
)
_QUOTED_TITLE_RE = re.compile(r'["“]([^"”]{2,80})["”]')

# Curated NBA/NFL/NHL/MLB canonical names -> unambiguous aliases (multi-word or
# distinctive nicknames only; ambiguous common words like "Heat", "Wild", "Magic",
# "Nets", "Suns", "Stars", "Jazz" are matched by city+team name rather than bare word).
_CURATED_TEAMS: dict[str, tuple[str, tuple[str, ...]]] = {
    "los angeles lakers": ("Lakers", ("Los Angeles Lakers", "LA Lakers", "Lakers")),
    "los angeles clippers": ("Clippers", ("Los Angeles Clippers", "LA Clippers", "Clippers")),
    "boston celtics": ("Celtics", ("Boston Celtics", "Celtics")),
    "golden state warriors": ("Warriors", ("Golden State Warriors", "Warriors")),
    "new york knicks": ("Knicks", ("New York Knicks", "NY Knicks", "Knicks")),
    "brooklyn nets": ("Brooklyn Nets", ("Brooklyn Nets",)),
    "miami heat": ("Miami Heat", ("Miami Heat",)),
    "chicago bulls": ("Chicago Bulls", ("Chicago Bulls",)),
    "denver nuggets": ("Nuggets", ("Denver Nuggets", "Nuggets")),
    "dallas mavericks": ("Mavericks", ("Dallas Mavericks", "Mavericks", "Mavs")),
    "oklahoma city thunder": ("Oklahoma City Thunder", ("Oklahoma City Thunder", "OKC Thunder")),
    "milwaukee bucks": ("Bucks", ("Milwaukee Bucks", "Bucks")),
    "philadelphia 76ers": ("76ers", ("Philadelphia 76ers", "76ers", "Sixers")),
    "indiana pacers": ("Pacers", ("Indiana Pacers", "Pacers")),
    "cleveland cavaliers": ("Cavaliers", ("Cleveland Cavaliers", "Cavaliers", "Cavs")),
    "minnesota timberwolves": ("Timberwolves", ("Minnesota Timberwolves", "Timberwolves", "T-Wolves")),
    "phoenix suns": ("Phoenix Suns", ("Phoenix Suns",)),
    "san antonio spurs": ("San Antonio Spurs", ("San Antonio Spurs",)),
    "houston rockets": ("Houston Rockets", ("Houston Rockets",)),
    "memphis grizzlies": ("Grizzlies", ("Memphis Grizzlies", "Grizzlies")),
    "new orleans pelicans": ("Pelicans", ("New Orleans Pelicans", "Pelicans")),
    "sacramento kings": ("Sacramento Kings", ("Sacramento Kings",)),
    "portland trail blazers": ("Trail Blazers", ("Portland Trail Blazers", "Trail Blazers")),
    "utah jazz": ("Utah Jazz", ("Utah Jazz",)),
    "detroit pistons": ("Pistons", ("Detroit Pistons", "Pistons")),
    "toronto raptors": ("Raptors", ("Toronto Raptors", "Raptors")),
    "atlanta hawks": ("Atlanta Hawks", ("Atlanta Hawks",)),
    "orlando magic": ("Orlando Magic", ("Orlando Magic",)),
    "charlotte hornets": ("Hornets", ("Charlotte Hornets", "Hornets")),
    "washington wizards": ("Wizards", ("Washington Wizards", "Wizards")),
    "los angeles dodgers": ("Dodgers", ("Los Angeles Dodgers", "LA Dodgers", "Dodgers")),
    "new york yankees": ("Yankees", ("New York Yankees", "Yankees")),
    "boston red sox": ("Red Sox", ("Boston Red Sox", "Red Sox")),
    "new york mets": ("New York Mets", ("New York Mets",)),
    "philadelphia phillies": ("Phillies", ("Philadelphia Phillies", "Phillies")),
    "houston astros": ("Astros", ("Houston Astros", "Astros")),
    "san diego padres": ("Padres", ("San Diego Padres", "Padres")),
    "seattle mariners": ("Mariners", ("Seattle Mariners", "Mariners")),
    "baltimore orioles": ("Orioles", ("Baltimore Orioles", "Orioles")),
    "toronto blue jays": ("Blue Jays", ("Toronto Blue Jays", "Blue Jays")),
    "chicago white sox": ("White Sox", ("Chicago White Sox", "White Sox")),
    "chicago cubs": ("Chicago Cubs", ("Chicago Cubs",)),
    "atlanta braves": ("Atlanta Braves", ("Atlanta Braves",)),
    "edmonton oilers": ("Oilers", ("Edmonton Oilers", "Oilers")),
    "toronto maple leafs": ("Maple Leafs", ("Toronto Maple Leafs", "Maple Leafs")),
    "boston bruins": ("Bruins", ("Boston Bruins", "Bruins")),
    "new york rangers": ("NY Rangers", ("New York Rangers",)),
    "colorado avalanche": ("Avalanche", ("Colorado Avalanche", "Avalanche")),
    "florida panthers": ("Florida Panthers", ("Florida Panthers",)),
    "tampa bay lightning": ("Tampa Bay Lightning", ("Tampa Bay Lightning",)),
    "vegas golden knights": ("Golden Knights", ("Vegas Golden Knights", "Golden Knights")),
}

_CURATED_TITLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "gta vi": ("GTA VI", ("GTA VI", "GTA 6", "Grand Theft Auto VI", "Grand Theft Auto 6")),
    "elder scrolls vi": ("Elder Scrolls VI", ("The Elder Scrolls VI", "Elder Scrolls VI", "Elder Scrolls 6")),
    "half life 3": ("Half-Life 3", ("Half-Life 3", "Half Life 3")),
    "switch 2": ("Nintendo Switch 2", ("Nintendo Switch 2", "Switch 2")),
    "hollow knight silksong": ("Hollow Knight: Silksong", ("Hollow Knight: Silksong", "Hollow Knight Silksong", "Silksong")),
    "the witcher 4": ("The Witcher 4", ("The Witcher 4", "Witcher 4")),
    "red dead redemption 3": ("Red Dead Redemption 3", ("Red Dead Redemption 3",)),
    "mario kart 9": ("Mario Kart 9", ("Mario Kart 9",)),
}

_CURATED_PERSONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "donald trump": ("Donald Trump", ("Donald Trump", "Donald J. Trump", "President Trump", "Trump")),
    "joe biden": ("Joe Biden", ("Joe Biden", "President Biden", "Biden")),
    "elon musk": ("Elon Musk", ("Elon Musk", "Musk")),
    "kamala harris": ("Kamala Harris", ("Kamala Harris", "Harris")),
    "gavin newsom": ("Gavin Newsom", ("Gavin Newsom", "Newsom")),
    "jd vance": ("JD Vance", ("JD Vance", "J.D. Vance", "Vance")),
    "jerome powell": ("Jerome Powell", ("Jerome Powell", "Powell")),
    "sam altman": ("Sam Altman", ("Sam Altman", "Altman")),
    "lebron james": ("LeBron James", ("LeBron James", "LeBron")),
    "stephen curry": ("Stephen Curry", ("Stephen Curry", "Steph Curry", "Curry")),
    "victor wembanyama": ("Victor Wembanyama", ("Victor Wembanyama", "Wembanyama")),
    "shohei ohtani": ("Shohei Ohtani", ("Shohei Ohtani", "Ohtani")),
    "patrick mahomes": ("Patrick Mahomes", ("Patrick Mahomes", "Mahomes")),
    "taylor swift": ("Taylor Swift", ("Taylor Swift",)),
    "timothee chalamet": ("Timothee Chalamet", ("Timothee Chalamet", "Chalamet")),
}

_PREFIX_STOP_FIRST_WORDS: frozenset[str] = frozenset(
    {
        "will",
        "who",
        "what",
        "when",
        "where",
        "which",
        "how",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "can",
        "could",
        "should",
        "would",
        "next",
        "new",
        "first",
        "most",
        "best",
        "top",
        "high",
        "low",
        "highest",
        "lowest",
        "total",
        "global",
        "world",
        "united",
        "federal",
        "fed",
        "super",
        "champions",
        "premier",
        "nba",
        "nfl",
        "nhl",
        "mlb",
        "ncaab",
        "ncaaf",
        "wnba",
        "ufc",
        "atp",
        "wta",
    }
)
_PREFIX_GENERIC_PHRASES: frozenset[str] = frozenset(
    {
        "united states",
        "new york",
        "los angeles",
        "san francisco",
        "white house",
        "supreme court",
        "federal reserve",
        "super bowl",
        "world cup",
        "best picture",
        "best actor",
        "best actress",
        "best director",
        "box office",
        "video games",
        "video game",
        "the game",
        "red carpet",
        "prime minister",
    }
)
_PREFIX_BOUNDARY_WORDS: frozenset[str] = frozenset(
    {
        "to",
        "will",
        "be",
        "is",
        "are",
        "has",
        "have",
        "had",
        "release",
        "released",
        "releases",
        "launch",
        "launched",
        "launches",
        "delay",
        "delayed",
        "sales",
        "sell",
        "sells",
        "sold",
        "price",
        "priced",
        "cost",
        "costs",
        "score",
        "scores",
        "scored",
        "review",
        "reviews",
        "rating",
        "win",
        "wins",
        "winner",
        "gross",
        "grosses",
        "grossing",
        "hit",
        "hits",
        "reach",
        "reaches",
        "above",
        "below",
        "before",
        "after",
        "by",
        "in",
        "on",
        "at",
        "for",
        "of",
        "vs",
        "versus",
        "nominated",
        "ban",
        "banned",
        "ship",
        "ships",
    }
)


@dataclass(frozen=True)
class TraitHit:
    trait: str
    key: str
    display_name: str
    count: int
    total: int


def _fold_ascii(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = ascii_only.lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_meaningful_title_alias(alias: str) -> bool:
    folded = _fold_ascii(alias)
    if not folded or len(folded) < 4:
        return False
    tokens = folded.split()
    return len(tokens) >= 2 or any(ch.isdigit() for ch in folded)


def _is_meaningful_person_alias(alias: str) -> bool:
    folded = _fold_ascii(alias)
    if not folded or len(folded) < 4:
        return False
    tokens = folded.split()
    if tokens[0] in {"house", "senate", "trump", "president", "will", "who"} and len(tokens) > 2:
        return False
    return len(tokens) >= 2 or folded in {"zendaya"}


@dataclass(frozen=True)
class _EntityPatternIndex:
    team_patterns: tuple[tuple[re.Pattern[str], str, str], ...]
    team_aliases: Mapping[str, tuple[str, str]]
    title_patterns: tuple[tuple[re.Pattern[str], str, str], ...]
    title_aliases: Mapping[str, tuple[str, str]]
    person_patterns: tuple[tuple[re.Pattern[str], str, str], ...]
    person_aliases: Mapping[str, tuple[str, str]]


def _compile_alias_table(
    entries: Mapping[str, tuple[str, Sequence[str]]],
) -> tuple[tuple[tuple[re.Pattern[str], str, str], ...], dict[str, tuple[str, str]]]:
    alias_pairs: list[tuple[str, str, str]] = []
    alias_lookup: dict[str, tuple[str, str]] = {}
    for canonical_key, (display_name, aliases) in entries.items():
        canon = _fold_ascii(canonical_key)
        if not canon:
            continue
        for raw_alias in aliases:
            folded = _fold_ascii(raw_alias)
            if not folded:
                continue
            alias_lookup.setdefault(folded, (canon, display_name))
            # Match literal punctuation/spacing variants in folded/raw text cleanly.
            alias_pairs.append((str(raw_alias).strip(), canon, display_name))
    # Longest patterns first so multi-word aliases match ahead of shorter tokens.
    seen_regex: set[str] = set()
    compiled: list[tuple[re.Pattern[str], str, str]] = []
    for raw_alias, canon, display_name in sorted(
        alias_pairs, key=lambda x: (-len(x[0]), x[0].lower())
    ):
        parts = [p for p in str(raw_alias).split() if p]
        if not parts:
            continue
        escaped = r"\s+".join(re.escape(p) for p in parts)
        if escaped in seen_regex:
            continue
        seen_regex.add(escaped)
        pat = re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)
        compiled.append((pat, canon, display_name))
    return tuple(compiled), alias_lookup


@lru_cache(maxsize=1)
def _load_entity_patterns() -> _EntityPatternIndex:
    teams: dict[str, tuple[str, list[str]]] = {
        k: (disp, list(aliases)) for k, (disp, aliases) in _CURATED_TEAMS.items()
    }
    titles: dict[str, tuple[str, list[str]]] = {
        k: (disp, list(aliases)) for k, (disp, aliases) in _CURATED_TITLES.items()
    }
    persons: dict[str, tuple[str, list[str]]] = {
        k: (disp, list(aliases)) for k, (disp, aliases) in _CURATED_PERSONS.items()
    }

    if _SUBJECT_ART_PATH.exists():
        try:
            ms = json.loads(_SUBJECT_ART_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            ms = {}
        for team_name in (ms.get("nfl_teams") or {}).keys():
            if not isinstance(team_name, str) or not team_name.strip():
                continue
            parts = team_name.strip().split()
            short = parts[-1]
            canon = _fold_ascii(team_name)
            if not canon:
                continue
            aliases = [team_name.strip()]
            if len(short) >= 4 and short.lower() not in {"rams", "jets", "bills", "bears", "lions"}:
                aliases.append(short)
            if canon in teams:
                teams[canon][1].extend(aliases)
            else:
                teams[canon] = (short, aliases)

        for subj in ms.get("subjects") or ():
            if not isinstance(subj, Mapping):
                continue
            if str(subj.get("kind") or "").strip().lower() not in _PERSON_ART_KINDS:
                continue
            raw_aliases = [str(a).strip() for a in (subj.get("aliases") or ()) if str(a).strip()]
            valid = [a for a in raw_aliases if _is_meaningful_person_alias(a)]
            if not valid:
                continue
            canon = _fold_ascii(valid[0])
            if canon in persons:
                persons[canon][1].extend(valid)
            elif canon:
                persons[canon] = (valid[0], valid)

    if _VERIFIED_ART_PATH.exists():
        try:
            va = json.loads(_VERIFIED_ART_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            va = {}
        for entry in va.get("entries") or ():
            if not isinstance(entry, Mapping):
                continue
            kind = str(entry.get("kind") or "").strip().lower()
            raw_aliases = [str(a).strip() for a in (entry.get("aliases") or ()) if str(a).strip()]
            if not raw_aliases:
                continue
            if kind in _PERSON_ART_KINDS:
                valid = [a for a in raw_aliases if _is_meaningful_person_alias(a)]
                if not valid:
                    continue
                canon = _fold_ascii(valid[0])
                if canon in persons:
                    persons[canon][1].extend(valid)
                elif canon:
                    persons[canon] = (valid[0], valid)
            elif kind in {"film", "series", "show", "game"}:
                valid = [a for a in raw_aliases if _is_meaningful_title_alias(a)]
                if not valid:
                    continue
                canon = _fold_ascii(valid[0])
                if canon in titles:
                    titles[canon][1].extend(valid)
                elif canon:
                    titles[canon] = (valid[0], valid)

    if _PAIRED_REGISTER_PATH.exists():
        try:
            pm = json.loads(_PAIRED_REGISTER_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pm = {}
        for pset in (pm.get("sets") or {}).values():
            if not isinstance(pset, Mapping):
                continue
            for entry in pset.get("entries") or ():
                if not isinstance(entry, Mapping):
                    continue
                art = entry.get("art")
                if not isinstance(art, Mapping):
                    continue
                if str(art.get("kind") or "").strip().lower() != "tmdb_poster":
                    continue
                subj = str(entry.get("subject") or "").strip()
                if subj and _is_meaningful_title_alias(subj):
                    canon = _fold_ascii(subj)
                    if canon not in titles:
                        titles[canon] = (subj, [subj])

    team_pats, team_aliases = _compile_alias_table(teams)
    title_pats, title_aliases = _compile_alias_table(titles)
    person_pats, person_aliases = _compile_alias_table(persons)
    return _EntityPatternIndex(
        team_patterns=team_pats,
        team_aliases=team_aliases,
        title_patterns=title_pats,
        title_aliases=title_aliases,
        person_patterns=person_pats,
        person_aliases=person_aliases,
    )


def _league_display(sport_key: str) -> str:
    low = sport_key.strip().lower()
    if low in _LEAGUE_LABELS:
        return _LEAGUE_LABELS[low]
    if "_" in low:
        suffix = low.split("_", 1)[1]
        if len(suffix) <= 6 and suffix.isalpha():
            return suffix.upper()
    if len(low) <= 6 and low.isalpha():
        return low.upper()
    return low.replace("_", " ").title()


def _read_attr_or_key(obj: Any, key: str) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key)
    return getattr(obj, key, None)


def _row_mappings(row: Any) -> list[Any]:
    layers = [row]
    for nested_key in ("data", "card", "raw_market", "event"):
        nested = _read_attr_or_key(row, nested_key)
        if nested is not None and nested is not row:
            layers.append(nested)
            if nested_key == "data":
                inner_card = _read_attr_or_key(nested, "card")
                if inner_card is not None:
                    layers.append(inner_card)
    return layers


def _first_field(layers: Sequence[Any], *keys: str) -> Any:
    for layer in layers:
        for key in keys:
            val = _read_attr_or_key(layer, key)
            if val is not None and val != "":
                return val
    return None


def _all_fields(layers: Sequence[Any], *keys: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for layer in layers:
        for key in keys:
            val = _read_attr_or_key(layer, key)
            if isinstance(val, str):
                cleaned = val.strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    out.append(cleaned)
    return out


def _canonicalize_team(name: str, index: _EntityPatternIndex) -> tuple[str, str]:
    folded = _fold_ascii(name)
    if folded in index.team_aliases:
        return index.team_aliases[folded]
    return folded, name.strip()


def _canonicalize_person(name: str, index: _EntityPatternIndex) -> tuple[str, str]:
    folded = _fold_ascii(name)
    if folded in index.person_aliases:
        return index.person_aliases[folded]
    return folded, name.strip()


def _canonicalize_title(name: str, index: _EntityPatternIndex) -> tuple[str, str]:
    folded = _fold_ascii(name)
    if folded in index.title_aliases:
        return index.title_aliases[folded]
    return folded, name.strip()


def extract_row_traits(
    row: Any,
    *,
    traits: Sequence[str] = ALL_CALL_217_TRAITS,
) -> dict[str, list[tuple[str, str]]]:
    """Extract normalized ``(key, display_name)`` pairs per requested trait from one row."""
    index = _load_entity_patterns()
    layers = _row_mappings(row)
    result: dict[str, list[tuple[str, str]]] = {t: [] for t in traits}

    texts = _all_fields(layers, "market_name", "name", "title", "subject", "label")
    combined_text = " | ".join(texts)

    if "league" in result:
        raw_sport = _first_field(layers, "sport_key", "sport", "league")
        if raw_sport is None:
            for layer in layers:
                sport_obj = _read_attr_or_key(layer, "sport")
                if sport_obj is not None and not isinstance(sport_obj, str):
                    raw_sport = _read_attr_or_key(sport_obj, "key")
                    if raw_sport:
                        break
        if isinstance(raw_sport, str):
            sk = raw_sport.strip().lower()
            if sk and sk not in _GENERIC_SPORT_CATEGORIES:
                result["league"].append((sk, _league_display(sk)))

    if "team" in result:
        seen_teams: dict[str, str] = {}
        explicit_teams = _all_fields(
            layers,
            "home_team",
            "home_team_name",
            "away_team",
            "away_team_name",
            "underdog",
            "underdog_team",
            "favorite",
            "favorite_team",
            "team",
            "team_name",
        )
        for tm in explicit_teams:
            canon, disp = _canonicalize_team(tm, index)
            if canon and canon not in seen_teams:
                seen_teams[canon] = disp
        if combined_text:
            for pat, canon, disp in index.team_patterns:
                if canon not in seen_teams and pat.search(combined_text):
                    seen_teams[canon] = disp
        result["team"] = list(seen_teams.items())

    if "title" in result:
        seen_titles: dict[str, str] = {}
        explicit_titles = _all_fields(
            layers,
            "film_title",
            "title_entity",
            "game_title",
            "series_title",
            "show_title",
        )
        for ttl in explicit_titles:
            canon, disp = _canonicalize_title(ttl, index)
            if canon and canon not in seen_titles:
                seen_titles[canon] = disp
        for txt in texts:
            for qm in _QUOTED_TITLE_RE.finditer(txt):
                quoted = qm.group(1).strip()
                canon, disp = _canonicalize_title(quoted, index)
                if canon and canon not in seen_titles:
                    seen_titles[canon] = disp
        if combined_text:
            for pat, canon, disp in index.title_patterns:
                if canon not in seen_titles and pat.search(combined_text):
                    seen_titles[canon] = disp
        result["title"] = list(seen_titles.items())

    if "person" in result:
        seen_persons: dict[str, str] = {}
        explicit_persons = _all_fields(layers, "person", "person_name")
        for person in explicit_persons:
            canon, disp = _canonicalize_person(person, index)
            if canon and canon not in seen_persons:
                seen_persons[canon] = disp
        for layer in layers:
            art = _read_attr_or_key(layer, "art")
            if isinstance(art, Mapping):
                kind = str(art.get("kind") or "").strip().lower()
                if kind in _PERSON_ART_KINDS:
                    cname = str(art.get("canonical_name") or "").strip()
                    if cname:
                        canon, disp = _canonicalize_person(cname, index)
                        if canon and canon not in seen_persons:
                            seen_persons[canon] = disp
        if combined_text:
            for pat, canon, disp in index.person_patterns:
                if canon not in seen_persons and pat.search(combined_text):
                    seen_persons[canon] = disp
        result["person"] = list(seen_persons.items())

    return result


def _candidate_title_prefix(text: str) -> tuple[str, str] | None:
    """Extract a leading multi-token proper/title subject phrase before a market verb/clause."""
    cleaned = re.sub(r"[?\"“”]+", " ", str(text or "")).strip()
    if not cleaned:
        return None
    raw_tokens = re.split(r"\s+", cleaned)
    if not raw_tokens:
        return None
    if raw_tokens[0].lower().rstrip(".,:;") in _PREFIX_STOP_FIRST_WORDS:
        return None
    collected: list[str] = []
    for idx, tok in enumerate(raw_tokens):
        stripped = tok.rstrip(".,:;!?")
        if not stripped:
            break
        low = stripped.lower().rstrip("'s").rstrip("’s")
        if idx > 0 and low in _PREFIX_BOUNDARY_WORDS:
            break
        if stripped in {"—", "-", ":"}:
            break
        is_proper_or_num = (
            stripped[0].isupper()
            or any(ch.isdigit() for ch in stripped)
            or stripped.upper() in {"II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"}
            or (low in {"of", "the", "and", "in", "on", "for"} and idx > 0)
        )
        if not is_proper_or_num:
            break
        collected.append(stripped)
        if len(collected) >= 5:
            break
    while collected and collected[-1].lower() in {"of", "the", "and", "in", "on", "for"}:
        collected.pop()
    if len(collected) < 2:
        return None
    display = " ".join(collected)
    folded = _fold_ascii(display)
    if not folded or folded in _PREFIX_GENERIC_PHRASES:
        return None
    return folded, display


def _rows_with_group_traits(
    rows: Sequence[Any],
    *,
    traits: Sequence[str],
    extract_fn: Callable[[Any], Mapping[str, Sequence[tuple[str, str]]]] | None,
) -> list[dict[str, list[tuple[str, str]]]]:
    per_row: list[dict[str, list[tuple[str, str]]]] = []
    for row in rows:
        extracted = (
            extract_fn(row)
            if extract_fn is not None
            else extract_row_traits(row, traits=traits)
        )
        per_row.append({t: list(extracted.get(t) or ()) for t in traits})

    # If checking titles across a small group, detect shared proper-noun title
    # prefixes (e.g. "Baldur's Gate 4 release?" / "Baldur's Gate 4 GOTY?")
    # when not already classified as a team or person.
    if "title" in traits and extract_fn is None:
        prefix_by_row: list[tuple[str, str] | None] = []
        prefix_counts: Counter[str] = Counter()
        for row, traits_map in zip(rows, per_row):
            if traits_map.get("title"):
                prefix_by_row.append(None)
                continue
            layers = _row_mappings(row)
            texts = _all_fields(layers, "market_name", "name", "title", "label")
            cand = _candidate_title_prefix(texts[0]) if texts else None
            if cand is not None:
                key, _ = cand
                team_keys = {k for k, _ in traits_map.get("team", ())}
                person_keys = {k for k, _ in traits_map.get("person", ())}
                if key in team_keys or key in person_keys:
                    cand = None
            prefix_by_row.append(cand)
            if cand is not None:
                prefix_counts[cand[0]] += 1
        for traits_map, cand in zip(per_row, prefix_by_row):
            if cand is not None and prefix_counts[cand[0]] >= 2:
                traits_map.setdefault("title", []).append(cand)

    return per_row


def find_lopsided_trait(
    rows: Sequence[Any],
    *,
    traits: Sequence[str] = ALL_CALL_217_TRAITS,
    extract_fn: Callable[[Any], Mapping[str, Sequence[tuple[str, str]]]] | None = None,
) -> TraitHit | None:
    """Return a ``TraitHit`` if a 3–5 row group has a strict majority (not all) on one trait."""
    n = len(rows)
    if n < 3 or n > 5:
        return None

    per_row = _rows_with_group_traits(rows, traits=traits, extract_fn=extract_fn)
    best: TraitHit | None = None
    for trait in traits:
        counts: Counter[str] = Counter()
        display_by_key: dict[str, str] = {}
        for row_traits in per_row:
            seen_in_row: set[str] = set()
            for key, display_name in row_traits.get(trait) or ():
                if not key or key in seen_in_row:
                    continue
                seen_in_row.add(key)
                counts[key] += 1
                display_by_key.setdefault(key, display_name or key)
        if not counts:
            continue
        top_key, top_count = counts.most_common(1)[0]
        if top_count * 2 > n and top_count < n:
            cand = TraitHit(
                trait=trait,
                key=top_key,
                display_name=display_by_key.get(top_key, top_key),
                count=top_count,
                total=n,
            )
            if best is None or cand.count > best.count:
                best = cand
    return best


def _row_has_trait(
    row: Any,
    trait: str,
    key: str,
    *,
    traits: Sequence[str],
    extract_fn: Callable[[Any], Mapping[str, Sequence[tuple[str, str]]]] | None,
    shared_title_fallback: tuple[str, str] | None = None,
) -> bool:
    extracted = (
        extract_fn(row)
        if extract_fn is not None
        else extract_row_traits(row, traits=traits)
    )
    if any(k == key for k, _ in (extracted.get(trait) or ())):
        return True
    if trait == "title" and extract_fn is None and shared_title_fallback is not None:
        layers = _row_mappings(row)
        texts = _all_fields(layers, "market_name", "name", "title", "label")
        cand = _candidate_title_prefix(texts[0]) if texts else None
        if cand is not None and cand[0] == key:
            return True
    return False


def repair_lopsided_group(
    selected: Sequence[T],
    fallback_pool: Sequence[T] = (),
    *,
    traits: Sequence[str] = ALL_CALL_217_TRAITS,
    min_members: int = 3,
    target_count: int | None = None,
    allow_narrow: bool = True,
    allow_diversify: bool = True,
    id_fn: Callable[[T], Any] | None = None,
    extract_fn: Callable[[T], Mapping[str, Sequence[tuple[str, str]]]] | None = None,
) -> tuple[list[T] | None, TraitHit | None]:
    """Repair a lopsided 3–5 row group, or return ``(None, hit)`` to refuse it.

    Returns:
      - ``(list(selected), None)`` when already non-lopsided.
      - ``(narrowed_rows, hit)`` when narrowed to the majority trait ``hit`` (caller
        must make card copy name ``hit.display_name``).
      - ``(diversified_rows, None)`` when capped and diversified with non-``hit`` rows
        (caller keeps original cross-topic card copy).
      - ``(None, hit)`` when unrepairable (caller must refuse the group).
    """
    current = list(selected)
    hit = find_lopsided_trait(current, traits=traits, extract_fn=extract_fn)
    if hit is None:
        return current, None

    desired_count = target_count if target_count is not None else len(current)
    eff_min = max(2, int(min_members))
    key_fn = id_fn or id
    shared_title = (hit.key, hit.display_name) if hit.trait == "title" else None

    def _matches_hit(item: T) -> bool:
        return _row_has_trait(
            item,
            hit.trait,
            hit.key,
            traits=traits,
            extract_fn=extract_fn,
            shared_title_fallback=shared_title,
        )

    if allow_narrow:
        kept = [it for it in current if _matches_hit(it)]
        seen_ids = {key_fn(it) for it in kept}
        for cand in fallback_pool:
            if len(kept) >= desired_count:
                break
            cid = key_fn(cand)
            if cid in seen_ids:
                continue
            if _matches_hit(cand):
                kept.append(cand)
                seen_ids.add(cid)
        if len(kept) >= eff_min and find_lopsided_trait(
            kept, traits=traits, extract_fn=extract_fn
        ) is None:
            return kept, hit

    if allow_diversify:
        max_allowed = len(current) // 2
        kept_div: list[T] = []
        hit_kept = 0
        for it in current:
            if _matches_hit(it):
                if hit_kept < max_allowed:
                    kept_div.append(it)
                    hit_kept += 1
            else:
                kept_div.append(it)
        seen_div = {key_fn(it) for it in kept_div}
        for cand in fallback_pool:
            if len(kept_div) >= desired_count:
                break
            cid = key_fn(cand)
            if cid in seen_div:
                continue
            if not _matches_hit(cand):
                kept_div.append(cand)
                seen_div.add(cid)
        if len(kept_div) >= eff_min and find_lopsided_trait(
            kept_div, traits=traits, extract_fn=extract_fn
        ) is None:
            return kept_div, None

    return None, hit
