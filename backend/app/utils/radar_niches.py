"""What is specific about one person's guesses, and three live markets for them (#16662).

``probability_radar`` files every guess under five broad topics. This file is one step
finer. What a market is about, how it is built and who it names are already stored with
it by Content Understanding, so a person's guesses can be sorted by those too: awards
shows, head-to-head matchups, big world news, the odd ones, Velta Cloud.

Like that file it reads no database and asks no model. It takes plain rows and gives
plain numbers and the sentences made from them.

What it holds to:

* A strength or a blind spot needs ``MIN_TOPIC_PICKS`` guesses with a result, on that
  many different markets, and its count is part of the words. A market guessed twice
  counts once, by the first guess: the second time its number had been shown.
* One bad miss is not a habit. A band of chances is only called a blind spot when most
  guesses in it lean the same way.
* Nobody is told they are good and bad at the same guesses.
* A niche is only ever one of the names in this file, or somebody the entity links
  verified. A word the enrichment made up that is not listed here is left out.
* Each live market says why it is there in one sentence of this person's own counts.
  Nothing a model wrote is repeated, and nothing is said that was not counted.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.utils import probability_radar as radar
from app.utils.cu_frame import is_resolved_ref
from app.utils.discover_llm_view import coerce_v2_rating
from app.utils.friends_round import title_key
from app.utils.guess_served_cards import bank_card_number

#: At this share right a niche is a strength, and at its mirror a blind spot.
STRONG_PERCENT = 65
WEAK_PERCENT = 100 - STRONG_PERCENT
#: An average gap this wide in one band of chances is a blind spot, when at least
#: this share of the guesses lean the same way.
BLIND_POINTS = 6
SAME_WAY_PERCENT = 60
#: Guesses in a band that land this close on average, either way, are a strength. It
#: is less than a blind spot, so the two can stand side by side.
STEADY_POINTS = 5
#: Two niches that share this much of the smaller one are the same news twice.
SAME_GUESSES = 0.8
MAX_STRENGTHS = 3
MAX_BLIND_SPOTS = 2
#: Niches of each sort kept with an edition, best first.
MAX_ROWS = 12
#: Names kept with an edition, the most guessed about first.
MAX_KNOWN = 60

BIG_STAKES = 4
ODD = 3
#: A change in one day, in points, that is worth a mention.
MOVE_POINTS = 5

# ── The niches, by name ─────────────────────────────────────────────────────

#: key -> (its label, the same inside a sentence: "You're strong on awards shows.")
NICHES: dict[str, tuple[str, str]] = {
    # What it is about.
    "area:nfl": ("NFL", "the NFL"),
    "area:college_football": ("College football", "college football"),
    "area:football": ("Football", "football"),
    "area:nba": ("NBA", "the NBA"),
    "area:wnba": ("WNBA", "the WNBA"),
    "area:college_basketball": ("College basketball", "college basketball"),
    "area:basketball": ("Basketball", "basketball"),
    "area:mlb": ("MLB", "MLB"),
    "area:baseball": ("Baseball", "baseball"),
    "area:nhl": ("NHL", "the NHL"),
    "area:hockey": ("Hockey", "hockey"),
    "area:soccer": ("Soccer", "soccer"),
    "area:golf": ("Golf", "golf"),
    "area:tennis": ("Tennis", "tennis"),
    "area:mma": ("MMA", "MMA"),
    "area:boxing": ("Boxing", "boxing"),
    "area:motorsports": ("Motorsports", "motorsports"),
    "area:cricket": ("Cricket", "cricket"),
    "area:olympics": ("The Olympics", "the Olympics"),
    "area:esports": ("Esports", "esports"),
    "area:sports_awards": ("Sports awards", "sports awards"),
    "area:awards": ("Awards shows", "awards shows"),
    "area:movies": ("Movies", "movies"),
    "area:tv": ("TV shows", "TV shows"),
    "area:music": ("Music", "music"),
    "area:celebrities": ("Celebrities", "celebrities"),
    "area:elections": ("Elections", "elections"),
    "area:people_in_office": ("Who gets the job", "who gets the job in government"),
    "area:politics": ("Politics", "politics"),
    "area:war_and_peace": ("War and peace", "war and peace"),
    "area:world_affairs": ("World affairs", "world affairs"),
    "area:interest_rates": ("Interest rates", "interest rates"),
    "area:economy": ("The economy", "the economy"),
    "area:companies": ("Big companies", "big companies"),
    "area:economics": ("Money news", "money news"),
    "area:crypto": ("Crypto", "crypto"),
    "area:weather": ("Weather", "the weather"),
    "area:health": ("Health", "health news"),
    "area:ai": ("AI", "AI"),
    "area:space": ("Space", "space"),
    # How much it matters, and how odd it is.
    "weight:big": ("Big world news", "big world news"),
    "odd:odd": ("The odd ones", "the odd ones"),
    # How it is built.
    "shape:duel": ("Head to head", "head-to-head matchups"),
    "shape:field": ("Open races", "races with several names"),
    "shape:quantity": ("Number targets", "number targets"),
    "shape:deadline": ("Deadlines", "deadlines"),
    "shape:schedule": ("Repeat events", "events that come around again and again"),
    # How long it runs.
    "span:week": ("Daily and weekly markets", "daily and weekly markets"),
    "span:quarter": ("Monthly and quarterly markets", "monthly and quarterly markets"),
    "span:year": ("Year-long markets", "year-long markets"),
    "span:years": ("Markets that run for years", "markets that run for years"),
}

#: Between equals the listed order decides, so the NBA comes before basketball. A name
#: comes before all of them.
_LISTED = {key: place for place, key in enumerate(NICHES)}

_SPORTS: dict[str, str] = {
    "football": "football",
    "americanfootball": "football",
    "american_football": "football",
    "basketball": "basketball",
    "baseball": "baseball",
    "hockey": "hockey",
    "icehockey": "hockey",
    "ice_hockey": "hockey",
    "soccer": "soccer",
    "golf": "golf",
    "tennis": "tennis",
    "mma": "mma",
    "ufc": "mma",
    "boxing": "boxing",
    "motorsports": "motorsports",
    "motorsport": "motorsports",
    "formula_1": "motorsports",
    "f1": "motorsports",
    "nascar": "motorsports",
    "cricket": "cricket",
    "olympics": "olympics",
    "esports": "esports",
}
#: A stored league -> (its niche, the sport it has to agree with).
_LEAGUES: dict[str, tuple[str, str]] = {
    "nfl": ("nfl", "football"),
    "ncaaf": ("college_football", "football"),
    "nba": ("nba", "basketball"),
    "wnba": ("wnba", "basketball"),
    "ncaab": ("college_basketball", "basketball"),
    "wncaab": ("college_basketball", "basketball"),
    "mlb": ("mlb", "baseball"),
    "nhl": ("nhl", "hockey"),
}
_AWARD_WORDS = frozenset({"awards", "award", "mvp"})

_SCREEN_AREAS: dict[str, str] = {
    **dict.fromkeys(
        (
            "awards",
            "award",
            "awards_shows",
            "oscars",
            "academy_awards",
            "emmys",
            "grammys",
            "golden_globes",
            "tonys",
        ),
        "awards",
    ),
    **dict.fromkeys(("movies", "movie", "film", "films", "box_office"), "movies"),
    **dict.fromkeys(
        ("tv", "television", "tv_shows", "reality_tv", "reality", "streaming"), "tv"
    ),
    **dict.fromkeys(("music", "spotify", "albums", "songs", "music_charts"), "music"),
    **dict.fromkeys(
        ("celebrity", "celebrities", "royals", "royal_family"), "celebrities"
    ),
}
_POLITICS_AREAS: dict[str, str] = {
    **dict.fromkeys(
        (
            "elections",
            "election",
            "primaries",
            "primary",
            "midterms",
            "presidential_election",
            "house_elections",
            "senate_elections",
        ),
        "elections",
    ),
    **dict.fromkeys(
        ("cabinet", "appointments", "nominations", "press_secretary"),
        "people_in_office",
    ),
    **dict.fromkeys(
        ("ceasefire", "war", "conflict", "peace", "peace_deals"), "war_and_peace"
    ),
}
_MONEY_AREAS: dict[str, str] = {
    **dict.fromkeys(
        ("fed", "interest_rates", "interest_rate", "central_banks", "monetary_policy"),
        "interest_rates",
    ),
    **dict.fromkeys(
        ("inflation", "jobs", "employment", "unemployment", "gdp", "recession"),
        "economy",
    ),
    **dict.fromkeys(
        ("ipo", "ipos", "valuation", "earnings", "mergers", "companies"), "companies"
    ),
}
_TECH_AREAS: dict[str, str] = {
    **dict.fromkeys(("ai", "artificial_intelligence", "ai_models"), "ai"),
    **dict.fromkeys(("space", "nasa", "spacex", "space_exploration"), "space"),
    **dict.fromkeys(
        ("ipo", "ipos", "valuation", "earnings", "mergers", "companies"), "companies"
    ),
}
#: A stored topic -> (its narrower areas by subtopic, the area every one of them is in).
_TOPIC_AREAS: dict[str, tuple[dict[str, str], str | None]] = {
    "entertainment": (_SCREEN_AREAS, None),
    "culture": (_SCREEN_AREAS, None),
    "politics": (_POLITICS_AREAS, "politics"),
    "geopolitics": (_POLITICS_AREAS, "world_affairs"),
    "economics": (_MONEY_AREAS, "economics"),
    "crypto": ({}, "crypto"),
    "weather": ({}, "weather"),
    "health": ({}, "health"),
    "tech": (_TECH_AREAS, None),
}
#: Where high stakes are the world's. A TV final can have high stakes too.
_WORLD_TOPICS = frozenset({"politics", "geopolitics", "economics", "health", "weather"})
_SHAPES = {"duel": "duel", "field": "field", "quantity": "quantity"}
_TEMPORAL = {"deadline": "deadline", "periodic": "schedule"}
_SPANS = {
    "intraday": "week",
    "daily": "week",
    "weekly": "week",
    "monthly": "quarter",
    "quarterly": "quarter",
    "annual": "year",
    "multi_year": "years",
}


def _word(raw: Any) -> str:
    text = raw if isinstance(raw, str) else ""
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def _areas(topic: str, subtopic: str, category: str, league: str) -> list[str]:
    """What a market is about, narrowest first. Nothing when the stored words disagree."""
    if topic == "esports":
        return ["esports"]
    if topic == "sports":
        filed, said = _SPORTS.get(category), _SPORTS.get(subtopic)
        if filed and said and filed != said:
            return []
        sport = filed or said
        named = _LEAGUES.get(league)
        found = ["sports_awards"] if subtopic in _AWARD_WORDS else []
        if named and named[1] == sport:
            found.append(named[0])
        return found + ([sport] if sport else [])
    narrower, whole = _TOPIC_AREAS.get(topic, ({}, None))
    return [a for a in (narrower.get(subtopic), whole) if a]


def _int_ids(raw: Any) -> list[int]:
    ids = raw if isinstance(raw, (list, tuple)) else ()
    return [i for i in ids if isinstance(i, int) and not isinstance(i, bool) and i > 0]


def market_facts(
    profile: Mapping[str, Any] | None,
    *,
    category: Any = None,
    league: Any = None,
    shape: Any = None,
    linked: Any = None,
) -> dict[str, Any]:
    """The niches a market is in and who it verifiably names, from what is stored with it.

    ``profile`` is its Content Understanding (v2) profile, ``linked`` the ids its title
    was tied to in the entity registry. The same reading is used for a market somebody
    has guessed on and for a live one, so the two can be matched.
    """
    profile = profile if isinstance(profile, Mapping) else {}
    topic = _word(profile.get("topic"))
    keys = [
        f"area:{area}"
        for area in _areas(
            topic,
            _word(profile.get("subtopic")),
            _word(category),
            _word(league),
        )
    ]
    stakes = coerce_v2_rating(profile.get("stakes")) or 0
    if stakes >= BIG_STAKES and topic in _WORLD_TOPICS:
        keys.append("weight:big")
    oddity = coerce_v2_rating(profile.get("oddity")) or 1
    if oddity >= ODD:
        keys.append("odd:odd")
    if (built := _SHAPES.get(_word(shape))) is not None:
        keys.append(f"shape:{built}")
    if (timed := _TEMPORAL.get(_word(profile.get("temporal_class")))) is not None:
        keys.append(f"shape:{timed}")
    frame = profile.get("frame")
    span = (
        _SPANS.get(_word(frame.get("horizon_kind")))
        if isinstance(frame, Mapping)
        else None
    )
    if span is not None:
        keys.append(f"span:{span}")
    subjects = profile.get("subjects")
    named = [
        subject.get("entity_id")
        for subject in (subjects if isinstance(subjects, list) else ())
        if isinstance(subject, Mapping) and is_resolved_ref(subject.get("ref"))
    ]
    return {
        "niches": list(dict.fromkeys(keys)),
        "entities": list(dict.fromkeys(_int_ids(linked) + _int_ids(named))),
        "oddity": oddity,
    }


# ── What one person's guesses say ───────────────────────────────────────────

#: Links, markup, dashes this product does not print, and two words that would read as
#: betting talk in a sentence about chances.
_NOT_A_NAME = re.compile(
    r"https?:|www\.|\w\.\w{2,}|&#?\w+;|[<>{}\\|\u2013\u2014]|\b(?:edge|sharp)\b", re.I
)
_MAX_NAME = 40


def clean_name(raw: Any) -> str | None:
    """An entity's name as it may be printed, or None: too long, a link, a refused word.

    A character that is not seen, or that turns the text around it, is refused too.
    """
    name = " ".join(raw.split()) if isinstance(raw, str) else ""
    if not any(c.isalnum() for c in name) or len(name) > _MAX_NAME:
        return None
    if _NOT_A_NAME.search(name) or any(unicodedata.category(c)[0] == "C" for c in name):
        return None
    return None if radar.refused_words(name) else name


def _bound(right: int, of: int, *, upper: bool = False) -> float:
    """A cautious reading of ``right`` out of ``of``: what it is at least, or at most.

    Only used to put niches in order, so that 28 of 30 comes before 5 of 5.
    """
    z = 1.96
    share, room = right / of, z * z / of
    spread = z * math.sqrt((share * (1 - share) + room / 4) / of)
    return (share + room / 2 + (spread if upper else -spread)) / (1 + room)


def _rank(key: str) -> int:
    return _LISTED.get(key, -1)


def _marked(
    rows: Sequence[tuple[dict[str, Any], frozenset[int]]],
    told: list[frozenset[int]],
) -> list[dict[str, Any]]:
    """The first rows, with ``again`` on each that is about guesses in ``told`` already.

    Such a row is nothing new to say, and still a reason for a market. The others are
    added to ``told``.
    """
    kept = []
    for row, markets in rows[:MAX_ROWS]:
        if any(
            len(markets & other) >= SAME_GUESSES * min(len(markets), len(other))
            for other in told
        ):
            row = {**row, "again": True}
        else:
            told.append(markets)
        kept.append(row)
    return kept


def _percent(part: int, whole: int) -> int:
    return radar.whole_percent(part, whole)


def first_tries(
    answers: Sequence[Mapping[str, Any]], behind: Sequence[Sequence[int]]
) -> list[tuple[Mapping[str, Any], Sequence[int]]]:
    """The first guess on each market, with the markets it was about, oldest first.

    After a guess its number is shown, so a second one on the same market says nothing
    about the person. Everything an edition claims about guessing is counted from
    these. ``answers`` are newest first and ``behind`` holds the markets each was about.
    """
    firsts: list[tuple[Mapping[str, Any], Sequence[int]]] = []
    met: set[Any] = set()
    for answer, markets in zip(reversed(answers), reversed(behind), strict=True):
        subject = tuple(markets) or (_card_itself(answer),)
        if met.isdisjoint(subject):
            firsts.append((answer, markets))
        met.update(subject)
    return firsts


def build_specific(
    answers: Sequence[Mapping[str, Any]],
    behind: Sequence[Sequence[int]],
    picks: Iterable[Mapping[str, Any]],
    facts: Mapping[int, Mapping[str, Any]],
    names: Mapping[int, str],
) -> dict[str, Any]:
    """What is kept with an edition beside its five topics: plain counts, no sentences.

    ``answers`` are newest first and ``behind`` holds the markets each was about.
    ``facts`` are ``market_facts`` by market, ``names`` the registry's names by entity.
    """
    called = {i: clean for i, raw in names.items() if (clean := clean_name(raw))}

    def filed(market: int) -> list[str]:
        about = facts.get(market) or {}
        return [
            *(k for k in about.get("niches") or () if k in NICHES),
            *(f"name:{i}" for i in about.get("entities") or () if i in called),
        ]

    def row(key: str, **counts: int) -> dict[str, Any]:
        kind, _, ident = key.partition(":")
        return {
            "key": key,
            **({"name": called[int(ident)]} if kind == "name" else {}),
            **counts,
        }

    right: dict[str, dict[int, bool]] = {}
    known: dict[int, set[int]] = {}
    firsts = first_tries(answers, behind)
    for answer, markets in firsts:
        # A card about several markets is about no single niche.
        if len(markets) != 1:
            continue
        market = markets[0]
        for entity in (facts.get(market) or {}).get("entities") or ():
            if entity in called:
                known.setdefault(entity, set()).add(market)
        credit = radar.call_credit(answer)
        if credit is None or credit == 1:  # exactly 50 took no side
            continue
        for key in filed(market):
            right.setdefault(key, {})[market] = credit == 2

    fun: dict[str, dict[int, bool]] = {}
    for pick in picks:  # newest first: the latest word on a card stands
        verdict = radar.called_fun(pick.get("verdict"))
        if verdict is None:
            continue
        for market, liked in zip(
            (pick.get("market_a"), pick.get("market_b")), verdict, strict=True
        ):
            for key in filed(market) if market is not None else ():
                fun.setdefault(key, {}).setdefault(market, liked)

    counted = [
        (row(key, right=sum(by.values()), of=len(by)), frozenset(by))
        for key, by in right.items()
        if len(by) >= radar.MIN_TOPIC_PICKS
    ]
    strong = [
        r for r in counted if _percent(r[0]["right"], r[0]["of"]) >= STRONG_PERCENT
    ]
    strong.sort(
        key=lambda r: (
            -_bound(r[0]["right"], r[0]["of"]),
            _rank(r[0]["key"]),
            r[0]["key"],
        )
    )
    weak = [r for r in counted if _percent(r[0]["right"], r[0]["of"]) <= WEAK_PERCENT]
    weak.sort(
        key=lambda r: (
            _bound(r[0]["right"], r[0]["of"], upper=True),
            _rank(r[0]["key"]),
            r[0]["key"],
        )
    )
    liked = [
        (row(key, fun=sum(by.values()), of=len(by)), frozenset(by))
        for key, by in fun.items()
        if len(by) >= radar.MIN_TOPIC_PICKS
        and _percent(sum(by.values()), len(by)) >= radar.EASY_TO_PLEASE_PERCENT
    ]
    liked.sort(
        key=lambda r: (
            -_bound(r[0]["fun"], r[0]["of"]),
            _rank(r[0]["key"]),
            r[0]["key"],
        )
    )
    most = sorted(known.items(), key=lambda item: (-len(item[1]), item[0]))[:MAX_KNOWN]
    told: list[frozenset[int]] = []
    return {
        "strong": _marked(strong, told),
        # After the strengths: the same guesses are not called good and bad.
        "weak": _marked(weak, told),
        "liked": _marked(liked, []),
        "known": [
            {"id": i, "name": called[i], "of": len(markets)} for i, markets in most
        ],
        "bands": _bands([answer for answer, _markets in firsts]),
    }


def _card_itself(answer: Mapping[str, Any]) -> Any:
    """What tells one card from another when no market is known behind it."""
    card = answer.get("card_id")
    number = bank_card_number(card)
    if number is not None:
        return ("bank", number)
    if not card:
        return object()  # nothing to tell it by, so it is only itself
    return (answer.get("game_kind"), answer.get("day_pt"), card)


def _bands(firsts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """How far off slider guesses were, by band of chances.

    ``points`` is the average gap with its direction, ``miss`` the average gap either
    way, and ``same`` how many of the guesses lean in the direction of ``points``.
    """
    gaps: dict[str, list[int]] = {}
    for band, gap in radar.slider_gaps(firsts):
        gaps.setdefault(band, []).append(gap)
    rows = []
    for bias in radar.bucket_bias(firsts):
        of, found = bias["picks"], gaps[bias["key"]]
        miss = sum(abs(gap) for gap in found)
        rows.append(
            {
                "key": bias["key"],
                "of": of,
                "points": bias["points"],
                "miss": (2 * miss + of) // (2 * of),
                "same": sum(gap * bias["points"] > 0 for gap in found),
            }
        )
    return rows


# ── The words ───────────────────────────────────────────────────────────────

_BANDS = {
    key: (label, label[:1].lower() + label[1:]) for key, label, *_rest in radar.BUCKETS
}


def _names(row: Mapping[str, Any]) -> tuple[str, str] | None:
    """A saved row's label, alone and inside a sentence. None for a niche no longer listed."""
    if str(row.get("key") or "").startswith("name:"):
        name = clean_name(row.get("name"))
        return (name, name) if name else None
    return NICHES.get(str(row.get("key")))


def _guesses(count: int) -> str:
    return f"{count} {'guess' if count == 1 else 'guesses'}"


def _sentence(text: str) -> str:
    """``text`` with its full stop. A name can bring its own: "Orrin Vale Jr."."""
    return text if text[-1] in ".!?" else f"{text}."


def _way(band: Mapping[str, Any]) -> str:
    return "high" if band["points"] > 0 else "low"


def _off(band: Mapping[str, Any]) -> str:
    return f"{abs(band['points'])} points too {_way(band)} on average"


def _blind_bands(specific: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """The bands somebody keeps misjudging the same way, the widest gap first."""
    bands = [
        band
        for band in (specific or {}).get("bands") or ()
        if band["key"] in _BANDS
        and band["of"] >= radar.MIN_BUCKET_PICKS
        and abs(band["points"]) >= BLIND_POINTS
        and 100 * band["same"] >= SAME_WAY_PERCENT * band["of"]
    ]
    return sorted(bands, key=lambda band: -abs(band["points"]))


def _rows(specific: Mapping[str, Any] | None, part: str) -> list[Mapping[str, Any]]:
    return [row for row in (specific or {}).get(part) or () if _names(row)]


def _told(specific: Mapping[str, Any] | None, part: str) -> list[Mapping[str, Any]]:
    """The rows that may be claimed: none that says the same guesses again."""
    return [row for row in _rows(specific, part) if not row.get("again")]


def _claim(row: Mapping[str, Any]) -> dict[str, Any]:
    names = _names(row)
    assert names is not None  # ``_rows`` left the others out
    return {
        "key": row["key"],
        "label": names[0],
        "line": f"Right on {row['right']} of {row['of']}",
        "picks": row["of"],
    }


def strengths(specific: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What this person is good at, best first, each with the count behind it."""
    found = [_claim(row) for row in _told(specific, "strong")]
    for band in (specific or {}).get("bands") or ():
        if (
            band["key"] in _BANDS
            and band["of"] >= radar.MIN_BUCKET_PICKS
            and band["miss"] <= STEADY_POINTS
            and abs(band["points"]) < radar.LEAN_POINTS
        ):
            points = "point" if band["miss"] == 1 else "points"
            found.append(
                {
                    "key": f"band:{band['key']}",
                    "label": _BANDS[band["key"]][0],
                    "line": (
                        f"{band['miss']} {points} off on average · {_guesses(band['of'])}"
                    ),
                    "picks": band["of"],
                }
            )
    return found[:MAX_STRENGTHS]


def blind_spots(specific: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What trips this person up: the widest band of chances, then the weakest niche."""
    bands = [
        {
            "key": f"band:{band['key']}",
            "label": _BANDS[band["key"]][0],
            "line": f"{_off(band)} · {_guesses(band['of'])}",
            "picks": band["of"],
        }
        for band in _blind_bands(specific)
    ]
    niches = [_claim(row) for row in _told(specific, "weak")]
    return (bands[:1] + niches[:1] + bands[1:] + niches[1:])[:MAX_BLIND_SPOTS]


def lead(
    specific: Mapping[str, Any] | None, summary: Mapping[str, Any]
) -> dict[str, Any] | None:
    """The most specific thing an edition can open with, or None: the takeaway leads then.

    The first sentence is what the bars show: a niche this person is strong on, or else
    the takeaway. The second is the biggest blind spot. Each brings its own count.
    """
    base = radar.takeaway(summary)
    overall = summary["accuracy"]["overall"]
    if overall is None or not overall["enough"]:
        return None
    proven = _told(specific, "strong")
    title, basis, bars = base["title"], base["basis"], base["bars"]
    if proven:
        best = proven[0]
        title = _sentence(f"You're strong on {_names(best)[1]}")  # type: ignore[index]
        basis = f"Right on {best['right']} of {best['of']}."
        bars = [
            {**bars[0], "percent": _percent(best["right"], best["of"])},
            *bars[1:],
        ]
    bands, weak = _blind_bands(specific), _told(specific, "weak")
    if bands:
        label, spoken = _BANDS[bands[0]["key"]]
        title += f" You guess {spoken} too {_way(bands[0])}."
        basis += f" {label}: {_off(bands[0])}, over {_guesses(bands[0]['of'])}."
    elif weak and (proven or not radar.ahead_on_a_topic(summary)):
        # Not after "You're good at world news": the weak niche may be part of it.
        label, spoken = _names(weak[0])  # type: ignore[misc]
        title += _sentence(f" Your blind spot is {spoken}")
        basis += f" {label}: right on {weak[0]['right']} of {weak[0]['of']}."
    elif not proven:
        return None
    return {"title": title, "bars": bars, "basis": basis}


# ── Three live markets, and why each one ────────────────────────────────────

#: How much each kind of reason counts for. A name first, then what a market is about.
_PROVEN = {"name": 100, "area": 80}
_LIKED = {"name": 90, "area": 70}
_PROVEN_OTHER, _LIKED_OTHER = 60, 50
_BIAS, _KNOWN_WELL, _KNOWN = 58, 55, 45
_TOPIC_FUN, _TOPIC_STRONG, _TOPIC_SEEN = 42, 40, 20
#: A headline everybody has already seen gives way to anything that is only this person's.
_OBVIOUS, _SETTLED_LOOKING = 30, 10
_MOVING, _UNDER_THE_RADAR = 15, 10
#: The second market for the same reason has to be that much better than another reason.
_SAID_ALREADY = 25
_SURE_PERCENT = 75
#: With fewer live cards than this there is no telling which ones everybody has seen.
_MIN_CARDS_TO_RANK = 10


def _topic_reasons(summary: Mapping[str, Any]) -> dict[str, tuple[int, str]]:
    """The broad reason for each of the five topics this person has touched."""
    reasons: dict[str, tuple[int, str]] = {}
    accuracy = {row["key"]: row for row in summary["accuracy"]["topics"]}
    taste = {row["key"]: row for row in summary["taste"]["topics"]}
    for place, key in enumerate(radar.wheelhouse_topics(summary)):
        spoken = radar.SPOKEN_TOPICS[key]
        right, fun = accuracy.get(key), taste.get(key)
        if fun and fun["enough"] and fun["percent"] >= radar.EASY_TO_PLEASE_PERCENT:
            score, text = (
                _TOPIC_FUN,
                f"You called {fun['fun']} of {fun['cards']} cards on {spoken} fun.",
            )
        elif right and right["enough"] and right["vs_luck"] >= radar.AHEAD_POINTS:
            score = _TOPIC_STRONG
            # No share right: it would count a guess of exactly 50 as half right.
            text = f"You're beating a coin flip on {spoken}, over {_guesses(right['picks'])}."
        elif right:
            score, text = _TOPIC_SEEN, f"You've guessed on {spoken} before."
        else:
            score, text = _TOPIC_SEEN, f"You've graded cards on {spoken} before."
        reasons[key] = (score - 2 * place, text)
    return reasons


def _reason(
    card: Mapping[str, Any],
    specific: Mapping[str, Any] | None,
    bands: Mapping[str, Mapping[str, Any]],
    topics: Mapping[str, tuple[int, str]],
    *,
    quiet: bool,
) -> tuple[int, str, str] | None:
    """The best reason for one card: its weight, what it is about, and the sentence."""
    facts = card.get("facts") or {}
    entities = set(facts.get("entities") or ())
    keys = {*(facts.get("niches") or ()), *(f"name:{i}" for i in entities)}
    found: list[tuple[int, str, str]] = []
    for part, weights, other in (
        ("strong", _PROVEN, _PROVEN_OTHER),
        ("liked", _LIKED, _LIKED_OTHER),
    ):
        for row in _rows(specific, part):
            if row["key"] not in keys:
                continue
            spoken = _names(row)[1]  # type: ignore[index]
            text = (
                _sentence(f"You got {row['right']} of {row['of']} right on {spoken}")
                if part == "strong"
                else f"You called {row['fun']} of {row['of']} cards on {spoken} fun."
            )
            found.append(
                (weights.get(row["key"].partition(":")[0], other), row["key"], text)
            )
    for row in (specific or {}).get("known") or ():
        name = clean_name(row["name"])
        if row["id"] in entities and name:
            more = row["of"] > 1
            text = _sentence(
                f"You've guessed on {row['of']} other markets about {name}"
                if more
                else f"You've guessed on another market about {name}"
            )
            found.append((_KNOWN_WELL if more else _KNOWN, f"name:{row['id']}", text))
    # Only a chance of Yes: the leader of a race at 41% is nobody's underdog.
    band = bands.get(radar.band_of(card["percent"])) if card["answer"] is None else None
    if band is not None and (quiet or facts.get("oddity", 1) >= ODD):
        spoken = _BANDS[band["key"]][1]
        found.append(
            (
                _BIAS,
                f"band:{band['key']}",
                f"You guess {spoken} {_off(band)}. This is one.",
            )
        )
    if card.get("topic") in topics:
        score, text = topics[card["topic"]]
        found.append((score, f"topic:{card['topic']}", text))
    return max(found, key=lambda reason: reason[0]) if found else None


def choose_picks(
    cards: Sequence[Mapping[str, Any]],
    specific: Mapping[str, Any] | None,
    summary: Mapping[str, Any],
    *,
    seen: Iterable[int] = (),
    limit: int = radar.WHEELHOUSE,
) -> list[dict[str, Any]]:
    """Up to ``limit`` live markets for this person, each with one sentence on why.

    ``cards`` are live cards in the order the site would rank them. A market this person
    has already played is never among them, and neither is a second one on the same story.
    """
    skipped = {int(market) for market in seen}
    topics = _topic_reasons(summary)
    bands = {band["key"]: band for band in _blind_bands(specific)}
    volumes = sorted(float(card.get("volume") or 0) for card in cards)
    ranked = len(volumes) >= _MIN_CARDS_TO_RANK
    loud = volumes[int(len(volumes) * 0.9)] if ranked else math.inf
    middle = volumes[len(volumes) // 2] if ranked else -math.inf

    waiting: list[tuple[int, str, str, Mapping[str, Any]]] = []
    for card in cards:
        if int(card["market_id"]) in skipped:
            continue
        volume = float(card.get("volume") or 0)
        odd = (card.get("facts") or {}).get("oddity", 1) >= ODD
        reason = _reason(card, specific, bands, topics, quiet=volume < middle)
        if reason is None:
            continue
        score, about, why = reason
        move = int(card.get("move") or 0)
        if abs(move) >= MOVE_POINTS:
            score += _MOVING
            why = f"{'Up' if move > 0 else 'Down'} {abs(move)} points in the last day. {why}"
        if volume >= loud and not odd:
            score -= _OBVIOUS
        if card["percent"] >= _SURE_PERCENT:
            score -= _SETTLED_LOOKING
        if odd and volume < middle:
            score += _UNDER_THE_RADAR
        waiting.append((score, about, why, card))

    chosen: list[dict[str, Any]] = []
    said: dict[str, int] = {}
    stories: set[str] = set()
    while waiting and len(chosen) < limit:
        # ``max`` keeps the first of equals, which is the site's own order.
        best = max(
            waiting, key=lambda entry: entry[0] - _SAID_ALREADY * said.get(entry[1], 0)
        )
        waiting.remove(best)
        _score, about, why, card = best
        same = {f"title:{title_key(str(card['title']))}"}
        if card.get("story"):
            same.add(f"story:{card['story']}")
        if same & stories:
            continue
        stories |= same
        said[about] = said.get(about, 0) + 1
        market = int(card["market_id"])
        chosen.append(
            {
                "market_id": market,
                "title": str(card["title"]),
                "answer": card.get("answer"),
                "percent": int(card["percent"]),
                "topic": card.get("topic"),
                "topic_label": radar.TOPIC_LABELS.get(str(card.get("topic")), ""),
                "href": f"/futures/{market}",
                "why": why,
            }
        )
    return chosen
