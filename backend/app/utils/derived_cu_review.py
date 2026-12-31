"""Stable identities and answer-free owner previews for derived cards (#16813)."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict, deque
from collections.abc import Callable
from typing import Any

from app.utils.guess_rodeo_card_kinds import fold_label

BATCH_PREFIX = "label-drafts-derived-cu-"
DUEL = "cross_world_duel"
REVIEW_KINDS = (
    "group_by_fact",
    DUEL,
    "everyone_but_favorite",
    "sum_of_named_outcomes",
    "one_of_two",
)
# No event family may fill more than this share of a staged wave. The practice
# audit in inspect_staged_draft_diversity.py holds its rehearsals to the same 15%.
MAX_SERIES_SHARE = 0.15
# Families whose markets rarely repeat one shared prefix. First match wins.
_SERIES_FAMILIES = tuple(
    (family, re.compile(rf"\b(?:{words})\b"))
    for family, words in (
        ("wnba", "wnba"),
        (
            "college football",
            "college football|ncaa football|ncaaf|cfp|heisman|doak walker|biletnikoff|(?:rose|orange|sugar|cotton|peach|fiesta) bowl",
        ),
        (
            "college basketball",
            "college basketball|ncaa .*basketball|ncaab|march madness|final four|naismith|wooden award|nit",
        ),
        (
            "nfl",
            "nfl|national football league|super ?bowl|pro football|afc (?!asian|cup|champions)|nfc|lombardi",
        ),
        (
            "nba",
            "nba|national basketball association|pro basketball|larry o'brien|sixth man|clutch player",
        ),
        (
            "mlb",
            (
                "mlb|major league baseball|[an]l[cd]s|world series(?! of)|pro baseball|(?:^| )(?:al|nl) (?:east|west|central|mvp|cy|rookie|"
                "manager|pennant|champion.*|winner|reliever|comeback)|(?:^|the )(?:american|national) league|cy young"
            ),
        ),
        (
            "nhl",
            (
                "nhl|national hockey league|stanley cup|pro hockey|hart|vezina|norris|calder|conn smythe|art ross|selke|"
                "rocket richard|jack adams|lady byng|presidents' trophy"
            ),
        ),
        ("oscars", "oscars?|academy awards?"),
        ("grammys", "grammys?"),
        ("emmys", "emmys?"),
        ("golden globes", "golden globes?"),
        ("formula 1", "formula (?:1|one)|f1|grand prix"),
        ("champions league", "champions league|ucl"),
        ("premier league", "premier league|epl"),
        ("mls", "mls|major league soccer"),
        ("nascar", "nascar|daytona|xfinity|truck series"),
        ("tonys", "tonys?"),
        ("world cup", "world cup"),
        ("olympics", "olympics?|olympic games"),
    )
)
# A title such as "Offensive Rookie of the Year" names no league, so its sport decides.
_DOMAIN_FAMILY = {
    "football": "nfl",
    "american football": "nfl",
    "basketball": "nba",
    "baseball": "mlb",
    "hockey": "nhl",
    "ice hockey": "nhl",
}
_CATEGORY_FAMILIES = (
    (
        "emmys",
        re.compile(
            r"^outstanding\b|^best .*\b(?:drama|comedy|limited|television|tv|anthology)\b"
        ),
    ),
    ("tonys", re.compile(r"^best (?:new |revival of a )*(?:musical|play)$")),
    (
        "grammys",
        re.compile(
            r"^best (?:.*\b)?(?:album|artist|pop|rock|rap|r b|country|latin|dance|jazz|metal)\b|"
            r"^(?:record|album|song|producer|songwriter) of the year"
        ),
    ),
    ("oscars", re.compile(r"^best\b")),
)
_SERIES_EVENT = (
    r"(?:league|cup|trophy|prize|awards?|championship|open|masters|classic|invitational|derby|"
    r"grand prix|tournament|contest|challenge|competition|bowl|series|festival|games|tour|"
    r"conference|division|finals?|title|playoffs?)"
)
_SERIES_PREFIX_RE = re.compile(rf"^.*?\b{_SERIES_EVENT}\b(?: (?:of|de|du|di) .*)?")
_COLLEGE_RE = re.compile(
    r"^(?:sec|acc|mac|big (?:ten|12|east)|pac 12|sun belt|mountain west|american athletic|"
    r"conference usa|ivy league|atlantic 10|aac|wcc|american conference|ncaa|national|"
    r"national champion(?:ship)?)$"
)
_ASKS_WHO_RE = re.compile(
    r"^(?:(?:who|which \w+|what \w+) (?:will win|wins|will be(?: crowned)?)|\w+ to win|winner of|winner)\b(?: the\b)?"
)
# What can follow a league or a tournament without making it another event.
_SIDE_CONTEST_RE = re.compile(
    r" ?\b(?:(?:finals |all star )?(?:mvp|most (?:valuable|improved) player)|"
    r"(?:(?:offensive|defensive|comeback|breakout|young) )?"
    r"(?:player|rookie|coach|manager|goalkeeper|newcomer) of the (?:year|season|tournament|month)|"
    r"golden (?:boot|glove|ball)|season \d{1,2}|singles|doubles|group [a-l]|"
    r"winners?|champions?|championship|finals?|title|uk|us|usa|australia|canada|celebrity|all stars|"
    r"(?:north|south|east|west|central|eastern|western|northern|southern|atlantic|pacific|"
    r"metropolitan|northwest|southwest|southeast|northeast)(?: (?:conference|division))?)$"
)


def _digest(value: Any) -> str:
    data = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


def rodeo_draft_id(
    *, card_kind: str, market_id: int, formula: dict, prompt: str, sub: str
) -> str:
    """Bind a review to the exact card. A changing live quote is not its identity."""
    if (
        card_kind not in REVIEW_KINDS
        or card_kind == DUEL
        or type(market_id) is not int
        or market_id < 1
        or not isinstance(formula, dict)
        or not formula
        or not isinstance(prompt, str)
        or not prompt.strip()
        or not isinstance(sub, str)
    ):
        raise ValueError("invalid_derived_card")
    return "cu-rodeo:" + _digest([card_kind, market_id, formula, prompt, sub])


def _draft(candidate: dict, *, synthetic: bool) -> dict:
    kind = candidate["card_kind"]
    if kind == DUEL:
        sides = [candidate["side_a"], candidate["side_b"]]
        card = {
            "source": "guess",
            "category": "Shared fact duel",
            "prompt_text": "Which is more likely?",
            "sub_text": candidate["hook"],
            "preview_rows": [{"label": side["prompt"]} for side in sides],
            "layout": "binary",
        }
        evidence = [
            [side["market_id"], side["outcome_id"], side["seed_id"], side["citation"]]
            for side in sides
        ]
        key = "cu-duel:" + _digest(
            [card, candidate["fact_key"], candidate["fact_value"], evidence]
        )
    else:
        key = rodeo_draft_id(
            card_kind=kind,
            market_id=candidate["market_id"],
            formula=candidate["formula"],
            prompt=candidate["prompt"],
            sub=candidate["sub"],
        )
        card = {
            "source": "guess",
            "category": "Rodeo",
            "prompt_text": candidate["prompt"],
            "sub_text": candidate["sub"],
        }
    if synthetic:
        # An exercise can never share a release key with a real card.
        key = "practice:" + key
        card["date_line"] = "Practice · simulated markets"
    return {"draft_id": key, "card": card}


def series_key(title: str, domain: str | None = "") -> str:
    """Name the event family of a market title, so side contests share one budget.

    ``domain`` places a title that names no league: "Coach of the Year" in
    football spends the same budget as every other football card.
    """
    name = fold_label(title)
    name = re.sub(r"\b20\d{2}(?:[-/]\d{2,4})?\b|\b\d+(?:st|nd|rd|th)\b", " ", name)
    name = " ".join(re.sub(r"[^a-z0-9' ]", " ", name).split())
    name = re.sub(r"^the ", "", _ASKS_WHO_RE.sub("", name).strip())
    for family, words in _SERIES_FAMILIES:
        if words.search(name):
            return family
    # "Best Director at the Laurel Awards" belongs to the Laurel Awards.
    name = re.sub(r"^.*\bat the ", "", name)
    for family, words in _CATEGORY_FAMILIES:
        if words.search(name):
            return family
    name = re.sub(r"^(?:atp|wta|itf) ", "", name)
    stem = " ".join(
        re.sub(
            r"\b(?:men's|women's|mixed|boys'|girls'|junior)(?= |$)", " ", name
        ).split()
    )
    while (shorter := _SIDE_CONTEST_RE.sub("", stem)) != stem:
        stem = shorter
    world = " ".join(re.sub(r"[^a-z]", " ", fold_label(domain or "")).split())
    if _COLLEGE_RE.match(re.sub(r" (?:conference|tournament)$", "", stem)):
        return f"college {world}".strip()
    if world in ("motorsport", "motorsports", "auto racing", "racing") and re.search(
        r" \d{3}$", stem
    ):
        return "nascar"
    # In a sport with one main league, every other title spends that league's budget.
    if not stem or world in _DOMAIN_FAMILY:
        return _DOMAIN_FAMILY.get(world, f"{world} awards")
    match = _SERIES_PREFIX_RE.match(stem)
    # A bare noun such as "tour" or "cup" is not a family.
    return match[0] if match and " " in match[0] else stem


def _markets(candidate: dict) -> set[int]:
    if candidate["card_kind"] == DUEL:
        return {candidate["side_a"]["market_id"], candidate["side_b"]["market_id"]}
    return {candidate["market_id"]}


def _series_cap(size: int) -> int:
    return max(1, int(MAX_SERIES_SHARE * size + 1e-9))


def review_batch(
    candidates: list[dict],
    *,
    max_derived_per_run: int,
    synthetic: bool,
    series_of: Callable[[int], str] | None = None,
) -> dict:
    """Take turns by kind. Use each market at most once, including both duel sides.

    ``series_of`` maps a market id to its event family and turns on the series
    budget. The budget is a share of the wave that is actually produced, so a
    short wave is selected again under the smaller budget.
    """
    if type(max_derived_per_run) is not int or not 1 <= max_derived_per_run <= 500:
        raise ValueError("invalid_review_limit")
    if series_of is None:
        drafts = _select(candidates, max_derived_per_run, synthetic=synthetic)
    else:
        size = max_derived_per_run
        while True:
            drafts = _select(
                candidates,
                size,
                synthetic=synthetic,
                series_of=series_of,
                cap=_series_cap(size),
            )
            if not drafts or _series_cap(len(drafts)) == _series_cap(size):
                break
            size = len(drafts)
    if not drafts:
        raise ValueError("no_eligible_review_cards")
    return {"batch_id": BATCH_PREFIX + _digest(drafts)[:24], "drafts": drafts}


def _select(
    candidates: list[dict],
    max_derived_per_run: int,
    *,
    synthetic: bool,
    series_of: Callable[[int], str] | None = None,
    cap: int = 0,
) -> list[dict]:
    queues = defaultdict(deque)
    for candidate in candidates:
        queues[candidate["card_kind"]].append(candidate)
    drafts = []
    seen_copy, used_markets, used_series = set(), set(), Counter()
    while len(drafts) < max_derived_per_run:
        before = len(drafts)
        for kind in REVIEW_KINDS:
            while queues[kind]:
                candidate = queues[kind].popleft()
                markets = _markets(candidate)
                if markets & used_markets:
                    continue
                series = {series_of(m) for m in markets} if series_of else set()
                if any(used_series[s] >= cap for s in series):
                    continue
                draft = _draft(candidate, synthetic=synthetic)
                copy = _digest(draft["card"])
                if copy in seen_copy:
                    continue
                drafts.append(draft)
                seen_copy.add(copy)
                used_markets.update(markets)
                used_series.update(series)
                break
            if len(drafts) == max_derived_per_run:
                break
        if before == len(drafts):
            break
    return drafts
