"""The writers' countable rules, counted over a whole Daily day (#15070).

``writer_brief.md`` says them in words. The nightly writer's door counts most of them
card by card while it writes; a day written by hand in ``daily_schedule.json`` met
nobody who counted. ``day_rule_faults`` reads one day in that shape, whoever wrote it.

A fault names its rule and the card slots, never a card's words, league or show ("one
kind" is awards shows). Pure: no database, no network, no model.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.utils.guess_daily_templates import _referenced_market_ids, template_family_key
from app.utils.guess_rodeo_rules import has_context_lean_language
from app.utils.nfl_team_matching import NFL_TEAM_NAMES
from app.utils.statpal_league_rosters import LEAGUE_TEAM_NAMES

STEPS = ("easy", "medium", "hard")
MAX_FROM_ONE_LEAGUE_OR_SHOW = 2
MAX_FROM_ONE_TEMPLATE_FAMILY = 1
MAX_AWARDS_SHOW_CARDS = 3

_LEAGUE_WORDS: dict[str, str] = {
    "nfl": r"nfl|super bowl|afc|nfc|pro football",
    "nba": r"nba|pro basketball",
    "nhl": r"nhl|stanley cup|pro hockey",
    "mlb": r"mlb|world series|pro baseball",
    "college_football": r"college football|heisman",
    "premier_league": r"premier league",
    "champions_league": r"champions league",
}
_SHOW_WORDS: dict[str, str] = {
    "oscars": r"oscars?|academy awards?",
    "grammys": r"grammys?",
    "golden_globes": r"golden globes?",
    "emmys": r"emmys?",
    "game_awards": r"the game awards",
    "baftas": r"baftas?",
}
_NAMED = {
    key: re.compile(rf"\b(?:{words})\b", re.IGNORECASE)
    for key, words in {**_LEAGUE_WORDS, **_SHOW_WORDS}.items()
}


def _team_words() -> dict[str, str]:
    """``bears`` → ``nfl`` for the last word of each team name that one league owns."""
    rosters = {
        "nfl": NFL_TEAM_NAMES,
        "nba": LEAGUE_TEAM_NAMES["basketball_nba"],
        "nhl": LEAGUE_TEAM_NAMES["icehockey_nhl"],
        "mlb": LEAGUE_TEAM_NAMES["baseball_mlb"],
    }
    owners: dict[str, set[str]] = defaultdict(set)
    for league, names in rosters.items():
        for name in names:
            owners[name.split()[-1].lower()].add(league)
    return {
        word: next(iter(leagues))
        for word, leagues in owners.items()
        if len(leagues) == 1
    }


_TEAM_WORDS = _team_words()


def _card_text(card: Mapping[str, Any]) -> str:
    parts = [card.get(key) for key in ("prompt", "short", "context", "sub")]
    for option in card.get("options") or ():
        if isinstance(option, Mapping):
            parts += [option.get("label"), option.get("outcome_name")]
    return " ".join(str(part) for part in parts if part)


def _leagues_and_shows(card: Mapping[str, Any]) -> set[str]:
    text = _card_text(card)
    found = {key for key, words in _NAMED.items() if words.search(text)}
    if card.get("topic") == "Sports":
        # A team's name as a name: "Bears", not "bears".
        for word in re.findall(r"\b[A-Z0-9][A-Za-z0-9]+\b", text):
            if word.lower() in _TEAM_WORDS:
                found.add(_TEAM_WORDS[word.lower()])
    return found


LEADER_PROMPT_ACCEPTED_PHRASES: tuple[str, ...] = (
    "most likely",
    "likeliest",
    "the highest chance",
    "the best chance",
)


_LEADER_PROMPT_ACCEPTED_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(phrase) for phrase in LEADER_PROMPT_ACCEPTED_PHRASES) + r")\b",
    re.IGNORECASE,
)


def leader_prompt_is_valid(prompt: str) -> bool:
    """Return True iff a pick-the-favorite ``leader`` prompt asks which option is most likely (ruling 714)."""
    text = str(prompt or "").strip()
    return bool(text and _LEADER_PROMPT_ACCEPTED_RE.search(text))


_OPTION_GENERIC_TOKENS: frozenset[str] = frozenset(
    {
        "team",
        "club",
        "film",
        "movie",
        "album",
        "song",
        "show",
        "best",
        "award",
        "awards",
        "series",
        "city",
        "state",
        "east",
        "west",
        "north",
        "south",
        "league",
        "finals",
        "final",
        "game",
        "games",
        "world",
        "open",
        "make",
        "makes",
        "reach",
        "reaches",
        "wins",
        "take",
        "takes",
        "championship",
        "conference",
        "division",
        "season",
        "main",
        "prize",
    }
)


_STOP_WORDS = frozenset(
    {
        "about",
        "after",
        "again",
        "against",
        "another",
        "around",
        "because",
        "before",
        "being",
        "between",
        "could",
        "every",
        "first",
        "from",
        "have",
        "higher",
        "likely",
        "more",
        "much",
        "neither",
        "never",
        "other",
        "reach",
        "season",
        "should",
        "since",
        "still",
        "than",
        "that",
        "their",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "today",
        "under",
        "until",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "would",
        "year",
        "years",
    }
)


_SUBJECT_GENERIC_PHRASES: frozenset[str] = frozenset(
    {
        "will",
        "which",
        "who",
        "what",
        "when",
        "where",
        "why",
        "how",
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "over",
        "under",
        "above",
        "below",
        "this",
        "that",
        "these",
        "those",
        "both",
        "all",
        "most",
        "some",
        "any",
        "every",
        "each",
        "another",
        "next",
        "last",
        "first",
        "second",
        "third",
        "new",
        "old",
        "high",
        "low",
        "top",
        "best",
        "big",
        "major",
        "minor",
        "open",
        "close",
        "win",
        "wins",
        "winner",
        "lose",
        "yes",
        "no",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "spring",
        "summer",
        "fall",
        "winter",
        "east",
        "west",
        "north",
        "south",
        "eastern",
        "western",
        "northern",
        "southern",
        "conference",
        "division",
        "league",
        "season",
        "series",
        "finals",
        "final",
        "game",
        "games",
        "world",
        "cup",
        "championship",
        "award",
        "awards",
        "selection",
        "selection sunday",
        "city",
        "council",
        "vote",
        "weekend",
        "box",
        "office",
        "market",
        "markets",
        "current",
        "nuclear",
        "high-speed",
        "robotaxi",
        "battery",
        "cell",
        "critics",
        "flight",
        "rumored",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "twelve",
        "nba",
        "nfl",
        "mlb",
        "nhl",
        "wnba",
        "mls",
        "ufc",
        "pga",
        "atp",
        "wta",
        "f1",
        "ncaa",
        "oscar",
        "oscars",
        "grammy",
        "grammys",
        "emmy",
        "emmys",
        "year",
        "years",
    }
)


_SUBJECT_GENERIC_MULTIWORD_PHRASES: frozenset[str] = frozenset(
    {
        "super bowl",
        "golden globe",
        "golden globes",
        "premier league",
        "champions league",
        "world series",
        "world cup",
        "stanley cup",
        "grand slam",
        "best picture",
        "best actor",
        "best actress",
        "best director",
        "best supporting",
        "regular season",
        "eastern conference",
        "western conference",
        "selection sunday",
        "game awards",
        "academy awards",
        "box office",
        "person of the year",
        "rookie of the year",
        "album of the year",
        "song of the year",
        "game of the year",
        "pro football",
        "pro basketball",
        "college football",
        "college basketball",
        "pro hockey",
        "pro baseball",
    }
)


_YES_NO_OUTCOMES: frozenset[str] = frozenset({"yes", "no"})


def _extract_market_rules_text(detail: Mapping[str, Any]) -> str:
    """Collect distinct market rules text from detail dict or nested market_metadata."""
    parts: list[str] = []
    seen: set[str] = set()
    meta = detail.get("market_metadata")
    candidates: list[Any] = [
        detail.get("rules"),
        detail.get("rules_primary"),
        detail.get("rules_secondary"),
    ]
    if isinstance(meta, Mapping):
        candidates.extend(
            [
                meta.get("rules_primary"),
                meta.get("rules"),
                meta.get("rules_secondary"),
            ]
        )
    for raw in candidates:
        cleaned = " ".join(str(raw or "").split())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            parts.append(cleaned)
    return " ".join(parts)


def _context_lines(template: Mapping[str, Any]) -> list[str]:
    return [
        str(template.get(k) or "").strip()
        for k in ("context", "sub")
        if str(template.get(k) or "").strip()
    ]


def _option_mention_text(value: str) -> str:
    """Compare option names the same way across display typography and spacing."""
    return " ".join(value.casefold().replace("’", "'").replace("‑", "-").split())


def _context_names_partial_options(
    template: Mapping[str, Any],
    line: str,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> bool:
    """Return True on leader/versus when `line` names one/some options and omits others."""
    kind = str(template.get("kind") or "").strip()
    if kind not in ("leader", "versus"):
        return False
    options = [opt for opt in (template.get("options") or ()) if isinstance(opt, Mapping)]
    if len(options) < 2:
        return False

    low_line = _option_mention_text(str(line or ""))
    if not low_line:
        return False

    option_phrases: list[list[str]] = []
    option_tokens: list[set[str]] = []
    for opt in options:
        phrases: list[str] = []
        toks: set[str] = set()
        for key in ("label", "short", "outcome_name"):
            raw = str(opt.get(key) or "").strip()
            if not raw or raw.casefold() in _YES_NO_OUTCOMES:
                continue
            cleaned_phrase = _option_mention_text(raw)
            if len(cleaned_phrase) >= 3 and cleaned_phrase not in _OPTION_GENERIC_TOKENS:
                phrases.append(cleaned_phrase)
            for tok in re.findall(r"[a-z0-9]{4,}", raw.casefold()):
                if tok not in _STOP_WORDS and tok not in _OPTION_GENERIC_TOKENS:
                    toks.add(tok)
        mid = opt.get("market_id")
        if market_details and mid is not None:
            detail = market_details.get(int(mid))
            if isinstance(detail, Mapping):
                rules_txt = _extract_market_rules_text(detail)
                for pm in re.findall(
                    r"\(([A-Z][A-Za-z0-9'’.-]+(?:\s+[A-Z][A-Za-z0-9'’.-]+){1,4})\)",
                    rules_txt,
                ):
                    phrases.append(_option_mention_text(pm))
        option_phrases.append(phrases)
        option_tokens.append(toks)

    phrase_counts: dict[str, int] = {}
    for plist in option_phrases:
        for p in set(plist):
            phrase_counts[p] = phrase_counts.get(p, 0) + 1
    token_counts: dict[str, int] = {}
    for tset in option_tokens:
        for t in tset:
            token_counts[t] = token_counts.get(t, 0) + 1

    matched_options = 0
    for idx in range(len(options)):
        unique_phrases = [p for p in set(option_phrases[idx]) if phrase_counts.get(p, 0) == 1]
        unique_tokens = [t for t in option_tokens[idx] if token_counts.get(t, 0) == 1]
        hit = any(re.search(rf"\b{re.escape(p)}\b", low_line) for p in unique_phrases) or any(
            re.search(rf"\b{re.escape(t)}\b", low_line) for t in unique_tokens
        )
        if hit:
            matched_options += 1

    return 0 < matched_options < len(options)


_SUBJECT_TICKERS = {
    "aapl": "apple", "nvda": "nvidia", "tsla": "tesla", "nflx": "netflix",
    "goog": "alphabet", "googl": "alphabet", "amzn": "amazon", "msft": "microsoft",
    "dis": "disney", "ntdoy": "nintendo", "spot": "spotify", "adbe": "adobe",
    "intc": "intel", "qcom": "qualcomm", "orcl": "oracle", "pltr": "palantir",
    "avgo": "broadcom", "coin": "coinbase", "abnb": "airbnb", "wmt": "walmart",
    "cost": "costco", "sbux": "starbucks", "nke": "nike", "rddt": "reddit",
    "btc": "bitcoin", "eth": "ethereum", "sol": "solana", "doge": "dogecoin",
}
# A title or a choice starts with a capital even when it isn't a name. Only
# known names and explicit entity fields can identify a lone word there.
_KNOWN_SUBJECTS = frozenset({
    *_SUBJECT_TICKERS.values(),
    "google", "meta", "openai", "anthropic", "spacex", "tiktok", "amd", "samsung",
    "uber", "youtube", "instagram", "facebook", "whatsapp", "ripple", "litecoin",
    "drake", "beyoncé", "zendaya", "rihanna", "adele", "madonna", "cher", "shakira", "eminem",
})
_SUBJECT_SKIP = (
    _SUBJECT_GENERIC_PHRASES
    | _STOP_WORDS
    | _OPTION_GENERIC_TOKENS
    | {
        "is", "are", "am", "was", "were", "be", "been", "has", "had", "can", "might", "must",
        "do", "does", "did", "if", "or", "at", "by", "on", "as", "in", "to", "of", "an",
        "it", "its", "not", "vs", "versus", "up", "down", "out", "off", "none", "unknown",
        "announce", "announces", "hit", "hits", "get", "gets", "go", "goes", "lead", "leads",
        "beat", "beats", "pass", "passes", "finish", "finishes", "end", "ends", "rise", "rises",
        "falls", "become", "becomes", "release", "releases", "launch", "launches",
        "inc", "incorporated", "corporation", "corp", "company", "co", "ltd", "limited", "llc", "plc",
        "q1", "q2", "q3", "q4", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept",
        "oct", "nov", "dec", "mon", "tue", "tues", "wed", "thu", "thurs", "fri", "sat", "sun",
        "quarter", "day", "days", "week", "weeks", "month", "months", "pm", "et", "pt", "utc",
        "usd", "eur", "gbp", "mph", "km", "kg", "million", "billion", "trillion", "percent", "points",
        "gdp", "cpi", "ceo", "ipo", "ai", "us", "u.s", "usa", "u.s.a", "uk", "u.k", "eu", "fed",
        "mvp", "afc", "nfc", "cfp", "ncaaf", "ncaab", "wncaab", "playoff", "playoffs",
        "champion", "champions", "trophy", "title",
    }
)
_SUBJECT_HEADERS = frozenset(
    word for phrase in _SUBJECT_GENERIC_MULTIWORD_PHRASES for word in phrase.split()
)
_PROPER_WORD = r"[A-ZÀ-ÖØ-Þ][^\W_]*(?:[.'’-][^\W_]+)*"
_PROPER_SPAN = re.compile(rf"\b{_PROPER_WORD}(?:\s+{_PROPER_WORD})*\b")
_CLAUSE_START = re.compile(r"""(?:^|[.?!:—–-])[\s"'“‘(\[]*$""")


def _text_subjects(text: str, *, structured: bool = False) -> set[str]:
    text = unicodedata.normalize("NFC", text)
    keys: set[str] = set()
    spans = [(0, text)] if structured else (
        (m.start(), m.group()) for m in _PROPER_SPAN.finditer(text)
    )
    for start, span in spans:
        parts: list[tuple[int, str]] = []
        for pos, word in enumerate(span.replace("’", "'").split()):
            key = word.rstrip(".").casefold().removesuffix("'s")
            if len(key) < 2 or key in _SUBJECT_SKIP:
                continue
            if word.isupper():
                key = _SUBJECT_TICKERS.get(key, key)
            if key in _KNOWN_SUBJECTS:
                keys.add(key)
            parts.append((pos, key))
        if len(parts) > 1:
            # Keep multi-word names atomic. A shared first name isn't a match.
            name = " ".join(key for _, key in parts)
            if name not in _SUBJECT_GENERIC_MULTIWORD_PHRASES:
                keys.add(name)
        elif parts:
            pos, key = parts[0]
            if key not in _SUBJECT_HEADERS and (
                structured or pos or not _CLAUSE_START.search(text[:start])
            ):
                keys.add(key)
    if "google" in keys:
        keys.add("alphabet")
    return keys


def _metadata_subjects(detail: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for data in (detail, detail.get("market_metadata")):
        if not isinstance(data, Mapping):
            continue
        for field in ("primary_entity", "subject_entity"):
            entity = data.get(field)
            if isinstance(entity, Mapping):
                entity = entity.get("canonical_name") or entity.get("name")
            if isinstance(entity, str):
                keys.update(_text_subjects(entity, structured=True))
        ticker = data.get("ticker")
        if isinstance(ticker, str):
            # Match complete symbol roots only. Shared venue prefixes and
            # arbitrary series codes aren't company names.
            root = re.split(r"[-._/]", ticker.rsplit(":", 1)[-1].strip().casefold(), maxsplit=1)[0]
            root = root.removeprefix("$").removeprefix("kx")
            if brand := _SUBJECT_TICKERS.get(root):
                keys.add(brand)
            elif root in _KNOWN_SUBJECTS:
                keys.add(root)
    return keys


def _card_subject_keys(
    template: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> set[str]:
    """Identify subjects from selected claims, choices and their referenced markets."""
    keys: set[str] = set()
    selected_outcomes: set[str] = set()
    texts: list[str] = [
        str(template.get("prompt") or ""),
        str(template.get("short") or ""),
    ]
    for opt in template.get("options") or ():
        if isinstance(opt, Mapping):
            for key in ("label", "short", "outcome_name"):
                val = str(opt.get(key) or "").strip()
                if val and val.casefold() not in _YES_NO_OUTCOMES:
                    texts.append(val)
                    if key == "outcome_name" and template.get("kind") == "versus":
                        selected_outcomes.add(val)
    src = template.get("source")
    if isinstance(src, Mapping):
        oname = str(src.get("outcome_name") or "").strip()
        if oname and oname.casefold() not in _YES_NO_OUTCOMES:
            texts.append(oname)
            selected_outcomes.add(oname)
    if market_details:
        for mid in _referenced_market_ids(template):
            detail = market_details.get(mid)
            if not isinstance(detail, Mapping):
                continue
            keys.update(_metadata_subjects(detail))
            name = str(detail.get("name") or "")
            if ":" in name:
                prefix, name = name.split(":", 1)
                keys.update(_text_subjects(prefix) & _KNOWN_SUBJECTS)
            texts.append(name)
    for text in set(texts):
        # A selected name can stand alone on either leg. Only an exact
        # proper word gets the entity-field treatment, never a whole claim.
        exact_name = text in selected_outcomes and re.fullmatch(_PROPER_WORD, text) is not None
        keys.update(_text_subjects(text, structured=exact_name))
    return keys


@dataclass(frozen=True)
class CardRules:
    """Countable facts about one template, reusable while trying different sets."""

    slot: str
    groups: set[str]
    markets: list[int]
    subjects: set[str]
    faults: list[str]
    family: str | None

    @property
    def awards(self) -> bool:
        return bool(self.groups & _SHOW_WORDS.keys())


def card_rules(
    card: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> CardRules:
    slot = str(card.get("id") or "?")
    faults: list[str] = []
    if card.get("kind") == "leader" and not leader_prompt_is_valid(
        str(card.get("prompt") or "")
    ):
        faults.append(f"leader_question_in_the_wrong_form:{slot}")
    for line in _context_lines(card):
        if has_context_lean_language(line):
            faults.append(f"line_tells_what_people_expect:{slot}")
        if _context_names_partial_options(card, line, market_details):
            faults.append(f"line_names_some_choices_only:{slot}")
    return CardRules(
        slot,
        _leagues_and_shows(card),
        _referenced_market_ids(card),
        _card_subject_keys(card, market_details),
        faults,
        template_family_key(card, market_details),
    )


def day_rule_faults(
    day_entry: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[str]:
    """Every countable rule the day's fifteen scheduled cards break, as ``rule:slots``."""
    scheduled = day_entry.get("step_cards") or {}
    return selection_faults(
        card_rules(card, market_details)
        for step in STEPS
        for card in scheduled.get(step) or ()
        if isinstance(card, Mapping)
    )


def selection_faults(cards: Iterable[CardRules]) -> list[str]:
    """Apply the same limits to a complete day or a growing selection."""
    faults: list[str] = []
    slots_by_group: dict[str, list[str]] = defaultdict(list)
    slots_by_family: dict[str, list[str]] = defaultdict(list)
    slot_by_market: dict[int, str] = {}
    slot_by_subject: dict[str, str] = {}
    awards: list[str] = []
    for card in cards:
        slot = card.slot
        if card.family:
            slots_by_family[card.family].append(slot)
        for group in card.groups:
            slots_by_group[group].append(slot)
        if card.awards:
            awards.append(slot)
        faults.extend(card.faults)
        twins = {
            slot_by_market[mid] for mid in card.markets if mid in slot_by_market
        } | {
            slot_by_subject[key] for key in card.subjects if key in slot_by_subject
        }
        faults += [
            f"same_subject_twice:{twin},{slot}" for twin in sorted(twins - {slot})
        ]
        for mid in card.markets:
            slot_by_market.setdefault(mid, slot)
        for key in card.subjects:
            slot_by_subject.setdefault(key, slot)

    # The evening check files these in public. Never emit keys or card text.
    for slots in slots_by_family.values():
        if len(slots) > MAX_FROM_ONE_TEMPLATE_FAMILY:
            faults.append(f"repeated_template_family:{','.join(slots)}")
    for _group, slots in sorted(slots_by_group.items()):
        if len(slots) > MAX_FROM_ONE_LEAGUE_OR_SHOW:
            faults.append(f"more_than_two_from_one_league_or_show:{','.join(slots)}")
    if len(awards) > MAX_AWARDS_SHOW_CARDS:
        faults.append(f"more_than_three_of_one_kind:{','.join(awards)}")
    return faults
