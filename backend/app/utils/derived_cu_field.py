"""Reads one served market for derived cards: its percentages, title and options (#16813).

Pure module: no database, network or model. It decides three things before any card is
composed, each by a closed rule that refuses what it does not recognise:

- *percentages*: the whole numbers the API served are the ones a card may add up;
- *title*: the market's name as a noun phrase that "X wins the ..." restates exactly;
- *options*: contenders that can win something, never ranges, outcomes of a vote, or
  a row that stands for nobody in particular.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Collection, Iterable, Sequence

from app.utils.graded_card import rendered_percent
from app.utils.outcome_display import (
    _VENUE_FLOOR_PRICE,
    _allocate_whole_percents,
    is_venue_floor_price,
)

#: The API serves probabilities rounded to eight places (``normalize_display_probs``).
_SERVED_STEP = 5e-9
#: ``raw_mass`` arrives rounded, so the floor's served value is matched this closely.
_FLOOR_MATCH = 2e-7
#: How closely the mass before scaling has to add up again from the served values.
_MASS_MATCH = 5e-6
#: What it serves for a leg at the one-cent venue floor: "at most 1%", outside the 100.
_SERVED_FLOOR = math.nextafter(_VENUE_FLOOR_PRICE, 0.0)


def served_mass_tolerance(size: int) -> float:
    """How far rounding alone can move the sum of ``size`` served probabilities."""
    return size * _SERVED_STEP + 1e-12


def _allocate(rows: Sequence[dict[str, Any]], floors: Collection[int]) -> list[int] | None:
    """Largest-remainder points for a field that comes to one, else ``None``."""
    probs = [float(row["probability"]) for row in rows]
    # A leg at the one-cent floor may sit inside the scaled total or beside it.
    masses = (math.fsum(probs), math.fsum(p for i, p in enumerate(probs) if i not in floors))
    if len(rows) < 2 or min(abs(m - 1) for m in masses) > served_mass_tolerance(len(rows)):
        return None
    at_floor = [i in floors for i in range(len(rows))]
    exact = [0.0 if at else p * 100 for p, at in zip(probs, at_floor)]
    return _allocate_whole_percents(list(rows), exact, at_floor, 100)


def _incomplete_scale(rows: Sequence[dict[str, Any]], raw_mass: float | None) -> float:
    """What the display divided an incomplete field with no books by: its whole mass, or one.

    This is ``display_probability_divisor`` for a field with an unpriced row and no book
    evidence. Only a field over a hundred is scaled, and a scaled field comes to one.
    """
    mass = math.fsum(float(row["probability"]) for row in rows)
    if (
        raw_mass is None
        or len(rows) < 2
        or raw_mass <= 1.0
        or abs(mass - 1) > served_mass_tolerance(len(rows))
    ):
        return 1.0
    return raw_mass


def price_scale(rows: Sequence[dict[str, Any]], raw_mass: float) -> float:
    """What a served probability is multiplied by to get the venue's own price back.

    The display divides a field by its mass without the floor legs, or leaves it alone.
    Multiplying a field it left alone by the mass moves every price off its own book.
    Beside an unpriced option it divides by the whole mass or by nothing, and the same
    arithmetic gives that back: no leg there is served as a floor leg of this kind.
    """
    floors, _ = _floor_legs(rows, raw_mass)
    rest = math.fsum(float(row["probability"]) for i, row in enumerate(rows) if i not in floors)
    if abs(rest - 1) > served_mass_tolerance(len(rows)):
        return 1.0
    return raw_mass - len(floors) * _VENUE_FLOOR_PRICE


def _floor_legs(rows: Sequence[dict[str, Any]], raw_mass: float) -> tuple[frozenset[int], bool]:
    """The rows priced at the one-cent floor before scaling, and whether the field was scaled.

    This is the display's own rule (``_divisor_from_values``). A field with recorded books
    (any ``kalshi_no_bid`` key) has no floor legs: a cent there is a price. Otherwise every
    leg at exactly one cent is one, the divisor leaves them out, and a field whose other
    legs come to less than one is not scaled at all. The mass before scaling has to add up
    again, so a price that only looks like the floor's served value is not taken for it.
    """
    if any("kalshi_no_bid" in row for row in rows):
        return frozenset(), True
    probs = [float(row["probability"]) for row in rows]
    for value in sorted(set(probs)):
        legs = frozenset(i for i, p in enumerate(probs) if abs(p - value) <= _FLOOR_MATCH)
        cents = len(legs) * _VENUE_FLOOR_PRICE
        rest = math.fsum(p for i, p in enumerate(probs) if i not in legs)
        divisor = raw_mass - cents
        # At exactly one the served value says which: scaling caps the leg just under a cent.
        scaled = divisor > 1 + _MASS_MATCH or (
            abs(divisor - 1) <= _MASS_MATCH and value < _VENUE_FLOOR_PRICE
        )
        expected = min(_VENUE_FLOOR_PRICE / divisor, _SERVED_FLOOR) if scaled else _VENUE_FLOOR_PRICE
        if (
            abs(value - expected) <= _FLOOR_MATCH
            and abs(rest * (divisor if scaled else 1) + cents - raw_mass) <= _MASS_MATCH
        ):
            return legs, scaled
    return frozenset(), True


def served_percents(
    rows: Sequence[dict[str, Any]], *, raw_mass: float | None = None, unpriced_beside: bool = False
) -> list[int]:
    """The whole percentages a reader sees for these served probabilities.

    ``allotted_percents``, or each row rounded alone where the page allots nothing.
    """
    whole = allotted_percents(rows, raw_mass=raw_mass, unpriced_beside=unpriced_beside)
    return whole or [rendered_percent(row["probability"]) for row in rows]


def allotted_percents(
    rows: Sequence[dict[str, Any]], *, raw_mass: float | None = None, unpriced_beside: bool = False
) -> list[int] | None:
    """The whole percentages the API allots over this field, or ``None`` when it allots none.

    A field with no allotment is one the market page calls independent prices
    (``outcome_prices_are_independent``): no card may add its rows together.

    A complete one-winner field gets its points by largest remainder over the whole
    field, so 0.334/0.333/0.333 prints 34/33/33 while rounding each row alone prints
    33/33/33. The points are allotted over the probabilities exactly as served. They
    are never normalized a second time: three rows that tied before rounding sum to
    0.99999999 afterwards, and dividing by that breaks the tie the other way (19/33/48
    became 18/33/49). Rounding keeps order, so served remainders rank as the real ones
    did, and a true tie still falls to the name and id, as the API breaks it.

    A leg stored at the venue's one-cent floor means "at most 1%" and prints 0. One
    field has one answer: whether a leg is at the floor is worked out from ``raw_mass``
    and the recorded books, never from the percentages somebody supplied.

    A field that does not come to one was served unscaled, one row at a time.

    ``unpriced_beside`` says the display's own field also lists an option with no price,
    which the export leaves out. The display then has two rules of its own. With recorded
    books that row is one nobody bids on: the priced rows get ``floor(mass * 100)`` points
    by largest remainder, the larger price first on a tie, so 0.344/0.333/0.313 prints
    35/33/31. With no books the field is incomplete: one that comes to more than a hundred
    is divided by its whole mass, one-cent legs included, and any other is left as it is.
    """
    probs = [float(row["probability"]) for row in rows]
    mass = math.fsum(probs)
    booked = any("kalshi_no_bid" in row for row in rows)
    if unpriced_beside and not booked:
        scale = _incomplete_scale(rows, raw_mass)
        if scale == 1.0:
            return None
        floor = min(round(_VENUE_FLOOR_PRICE / scale, 8), _SERVED_FLOOR)
        at_floor = [abs(p - floor) <= _FLOOR_MATCH for p in probs]
        exact = [0.0 if at else p * 100 for p, at in zip(probs, at_floor)]
        return _allocate_whole_percents(list(rows), exact, at_floor, 100)
    if (
        unpriced_beside
        and len(rows) >= 2
        and not any("kalshi_no_bid" not in row and is_venue_floor_price(p) for row, p in zip(rows, probs))
        # Unscaled prices are served as they are, so this is the display's own sum. A field
        # it scaled down from over a hundred can fall a hair under one. It is not this.
        and 0 < mass < 1
        and not (raw_mass is not None and raw_mass > 1 + 5e-7)
    ):
        return _allocate_whole_percents(
            list(rows),
            [p * 100 for p in probs],
            [False] * len(rows),
            math.floor(mass * 100 + 1e-10),
            prefer_larger_on_tie=True,
        )
    floors, scaled = _floor_legs(rows, raw_mass) if raw_mass else (frozenset(), True)
    return _allocate(rows, floors) if scaled else None


# --- names -------------------------------------------------------------------------


def plain_name(name: str) -> str:
    """One spelling of one name: composed accents, a plain apostrophe, single spaces.

    Accents, suffixes, initials and word order are never dropped. A father and son, or
    two players who differ by an accent, are different people.
    """
    text = unicodedata.normalize("NFC", name)
    return " ".join(text.replace("\u2019", "'").replace("\u02bc", "'").split())


_SAME_LETTER = str.maketrans({"\u00f8": "o", "\u0142": "l", "\u0111": "d", "\u00f0": "d", "\u00e6": "ae", "\u0153": "oe", "\u0131": "i"})
_NAME_SUFFIX = frozenset({"jr", "junior", "sr", "senior"})
_CLUB_AFFIX = frozenset({"fc", "cf", "sc", "afc"})


def listing_key(name: str) -> tuple[str, ...]:
    """What two rows for one contender share, however each is spelled. It refuses, never joins.

    "J.J. Vale" and "JJ Vale", "Ari Vale" and "Ari Vale Jr.", "S\u00f8ren" and "Soren", or
    "Lake Comets" and "Lake Comets F.C." may be one contender listed twice, or two. No card
    can tell which, so a field with both is refused. No fact is looked up by this key.
    """
    letters = bare_letters(plain_name(name)).lower().translate(_SAME_LETTER)
    words = [w for w in re.findall(r"[^\W_]+", letters) if w != "the"]
    joined: list[str] = []
    initials = False
    for word in words:
        if len(word) == 1 and initials:
            joined[-1] += word  # "J. J." is "JJ", and "F.C." is "FC"
        else:
            joined.append(word)
        initials = len(word) == 1
    # "Lakeside FC", "Lakeside F.C." and "FC Lakeside" are one club's name. "Junior" can be
    # a first name, so it is dropped only after one.
    return tuple(
        w for i, w in enumerate(joined) if w not in _CLUB_AFFIX and not (i and w in _NAME_SUFFIX)
    )


def bare_letters(text: str) -> str:
    """The text without accents. A screen reads this too: an accent hides no word."""
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch))


def is_plain_text(text: str) -> bool:
    """Latin letters and ordinary marks, spelled as they look.

    Every screen compares words. A Cyrillic letter inside a Latin word, a fullwidth
    letter or a mark nobody sees gets past all of them, and makes one contender two.
    """
    composed = unicodedata.normalize("NFC", text)
    if not composed.isprintable() or unicodedata.normalize("NFKC", composed) != composed:
        return False
    for ch in composed:
        if unicodedata.category(ch)[0] in "MC":
            return False
        if not (ch < "\u0250" or "\u1e00" <= ch < "\u1f00" or "\u2010" <= ch <= "\u2026"):
            return False
    return True


#: Sports whose contests are named by the event and not by a league. The venue's label
#: says which sport it is. A label for anything else joins nothing.
_DOMAIN_BY_LABEL = {
    "atp": "tennis",
    "wta": "tennis",
    "tennis": "tennis",
    "pga": "golf",
    "golf": "golf",
    "table tennis": "table_tennis",
    "table_tennis": "table_tennis",
}
#: Labels that agree with a title's own league or ceremony. Any other label contradicts
#: the title, and then nobody in the field is looked up.
_LABELS_OF = {
    "football": {"football", "nfl", "americanfootball_nfl", "sports"},
    "basketball": {"basketball", "nba", "basketball_nba", "sports"},
    "awards": {"awards", "oscars", "golden globes", "emmys", "grammys", "movies", "music", "culture"},
}
#: The events a sport's label is trusted for. "Open" alone is also a junior, mixed, disc
#: or pickleball event, and the catalog's golfers are all of the men's tour.
_TOUR_EVENTS = {
    "tennis": r"(?:Men's |Women's )?(?:Australian Open|French Open|Roland Garros|Wimbledon"
    r"(?: Championships?)?|US Open|U\.S\. Open)(?: (?:Men's|Women's))?(?: Singles)?",
    "golf": r"(?:Men's )?(?:Masters(?: Tournament)?|PGA Championship|US Open|U\.S\. Open|"
    r"Open Championship|British Open|Players Championship)",
    "table_tennis": r"(?:Men's |Women's )?World Table Tennis Championships(?: (?:Men's |Women's )?Singles)?",
}


def _is_tour_event(domain: str, phrase: str) -> bool:
    event = re.sub(r"^the |\b20\d\d(?:[-\u2013/]\d\d)?\b", " ", phrase)
    return bool(re.fullmatch(_TOUR_EVENTS.get(domain, "(?!)"), " ".join(event.split())))


_VOTE_LABEL = re.compile(r"politic|election|government", re.IGNORECASE)


def is_vote_label(label: str) -> bool:
    return bool(_VOTE_LABEL.search(label))


# --- titles ------------------------------------------------------------------------

_YEAR = r"20\d\d"
_SEASON = r"20\d\d[-\u2013/]\d\d"
_EDITION = rf"(?P<edition>{_SEASON}|{_YEAR})"

#: League names as the venues write them, with the catalog domain of that league's teams.
#: ``None`` means the league is known and no entity in the catalog plays in it.
_LEAGUES: dict[str, str | None] = {
    "Pro Football": "football",
    "NFL": "football",
    "Pro Basketball": "basketball",
    "NBA": "basketball",
    "WNBA": None,
    "NHL": None,
    "Pro Hockey": None,
    "MLB": None,
    "Pro Baseball": None,
    "MLS": None,
    "NCAA Football": None,
    "College Football": None,
    "NCAA Men's Basketball": None,
    "NCAA Women's Basketball": None,
    "EPL": None,
    "Premier League": None,
    "English Premier League": None,
    "Bundesliga": None,
    "Serie A": None,
    "LALIGA": None,
    "LaLiga": None,
    "La Liga": None,
    "Ligue 1": None,
    "UEFA Champions League": None,
    "UEFA Europa League": None,
    "UEFA Conference League": None,
    "World Juniors": None,
}
_CONFERENCES = ("AFC", "NFC", "Eastern Conference", "Western Conference")
_AWARDS = (
    "MVP",
    "(?:AP )?(?:Offensive |Defensive )?(?:Player|Rookie|Coach) of the Year",
    "(?:AP )?Comeback Player of the Year",
    "Sixth Man of the Year",
    "Most Improved Player",
    "(?:AL |NL )?Cy Young Award",
    "(?:AL |NL )?MVP",
)
_CEREMONIES = (
    "Oscars",
    "Academy Awards",
    "Golden Globes",
    "Emmys",
    "Grammys",
    "Grammy Awards",
    "BAFTAs",
    "BAFTA Awards",
    "BAFTA Film Awards",
    "SAG Awards",
    "Actor Awards",
    "Critics Choice Awards",
    "Critics' Choice Awards",
    "Tony Awards",
    "Game Awards",
)
#: Contests known by a bare name. "Pell 2031 Winner" could be a seat, a district or a
#: round, so a name that is not here has to end in a noun that says contest.
_NAMED_CONTESTS = (
    "Eurovision",
    "Eurovision Song Contest",
    "Junior Eurovision",
    "Festival da Canção",
    "Melodifestivalen",
    "Melodi Grand Prix",
    "Dansk Melodi Grand Prix",
    "Vidbir",
    "Sanremo",
    "Benidorm Fest",
    "Supernova",
    "Eesti Laul",
    "Dora",
    "Söngvakeppnin",
    "Uuden Musiikin Kilpailu",
    "UMK",
    "Krajowe Preselekcje",
    "Eurovizija.LT",
    "EMA",
)
#: National heats of one song contest, titled "Country: Contest 2031 Winner".
_COUNTRIES = (
    "Albania|Armenia|Australia|Austria|Azerbaijan|Belgium|Croatia|Cyprus|Czechia|Denmark|"
    "Estonia|Finland|France|Georgia|Germany|Greece|Iceland|Ireland|Israel|Italy|Latvia|"
    "Lithuania|Luxembourg|Malta|Moldova|Montenegro|Netherlands|Norway|Poland|Portugal|"
    "Romania|San Marino|Serbia|Slovenia|Spain|Sweden|Switzerland|Ukraine|United Kingdom"
)
#: Contests named by a noun that says so. A title ending otherwise is not assumed to be one.
_CONTEST_NOUN = (
    r"(?:Cup|Prize|Trophy|Open|Championships?|Masters|Classic|Invitational|Awards?|"
    r"Grand Prix|Tournament|Shield|Bowl|Contest|Festival|Medal|Nations League)"
)
_NAMED_TROPHIES = ("Ballon d'Or", "Heisman Trophy", "Tour de France", "Kentucky Derby")

#: A word that makes the market about something other than winning the whole thing: a
#: stage of it, a place in it, a nomination for it, a count, a holder on a date, a vote.
_NOT_THE_TITLE = re.compile(
    r"\b(?:first|next|round|rounds|stage|group|finals?|semi\w*|quarter\w*|leg|pole|sprint|"
    r"qualif\w*|split|week|weekly|month|monthly|day|daily|phase|half|halftime|runners?|"
    r"second|third|2nd|3rd|top|most|least|fewest|leaders?|scorers?|seeds?|rank\w*|reach\w*|"
    r"make|makes|advance\w*|relegat\w*|promot\w*|worst|last|skin|fantasy|draft|picks?|vs|v|"
    r"versus|nomin\w*|finalists?|shortlist\w*|announce\w*|how|number|who|whom|which|what|"
    r"when|where|will|price|gross\w*|end|exact|margin|score|scores|points?|total|record|"
    r"nationality|country of|elections?|electoral|primar(?:y|ies)|mayor\w*|governor\w*|"
    r"senat\w*|house|president\w*|parliament\w*|leadership|referendum|minister|premier|"
    r"party|vote|votes|games?|match(?:es)?|race|heat|pool|seat|district|council|assembly|"
    r"congress|knesset|sejm|attorney|office|hosts?|losers?|sponsors?|winners?|"
    r"ministership|ministry|chancellor|reigning|defending|opening|closing|"
    r"attendance|host\w*|coach\w*|fired|before|after|during|sheriff|judge|dressed|speech\w*|"
    r"missing|withdraw\w*|eliminat\w*|"
    # a day that will pass, news about a contest, a vote, an honour several people share
    r"this|tonight\w*|today\w*|tomorrow\w*|weekend\w*|(?:mon|tues|wednes|thurs|fri|satur|sun)days?|"
    r"attend\w*|boycott\w*|misses|missed|enters?|entered|entering|dj|ads?|airport|speaker\w*|odds|"
    r"lifetime|achievement|fellowship|peace|conference)\b|[#&?!:/%$]",
    re.IGNORECASE,
)
_LEAGUE_TITLE = "Premier League"  # its own name holds a word refused above


def _whole_edition(edition: str) -> bool:
    """A year, or a season whose second year follows the first."""
    if len(edition) == 4:
        return True
    return (int(edition[:4]) + 1) % 100 == int(edition[-2:])


def _alternatives(names: Iterable[str]) -> str:
    return "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))


_LEAGUE_RE = rf"(?P<league>{_alternatives(_LEAGUES)})"
_LEAGUE_CHAMPION = re.compile(
    rf"{_LEAGUE_RE}: {_EDITION} (?:(?P<part>{_alternatives(_CONFERENCES)}) |(?P<national>National ))?"
    r"Champions?(?: Winner)?"
)
_LEAGUE_AWARD = re.compile(
    rf"{_LEAGUE_RE}: {_EDITION} (?P<award>{'|'.join(_AWARDS)})(?: Winner)?"
)
_CEREMONY = re.compile(
    rf"(?P<ceremony>{_alternatives(_CEREMONIES)}) (?P<edition>{_YEAR}): "
    r"(?P<category>[A-Z][A-Za-z' ,-]{2,70}?) Winner"
)
_COUNTRY_CONTEST = re.compile(
    rf"(?P<country>{_COUNTRIES}): (?P<contest>[^:]{{3,60}}?) (?P<edition>{_YEAR}) Winner"
)
_EDITION_FIRST = re.compile(rf"{_EDITION} (?P<contest>[^:]{{3,70}}?) Winner")
_WINNER_LAST = re.compile(rf"(?P<contest>[^:]{{3,70}}?) {_EDITION} Winner")
_EDITION_LAST = re.compile(rf"(?P<contest>[^:]{{3,70}}?) Winner {_EDITION}")
_PLAIN = re.compile(rf"(?:{_YEAR} )?(?P<contest>[^:]{{3,78}}?)(?: {_YEAR})?")


@dataclass(frozen=True)
class Contest:
    """What one market decides, as ``wins {phrase}``."""

    phrase: str
    series: str
    #: The catalog domain the title itself names, by its league or its ceremony.
    domain: str | None = None
    #: What wins it: ``team``, ``person``, ``work`` (a film, an album) or unstated.
    entrant: str | None = None

    def looks_up(self, label: str, entity_domain: str, kind: str) -> bool:
        """Whether an entity's facts can belong to somebody in this contest.

        Two people share a name more often than two teams do, so the title has to put
        the field in the catalog's own league, ceremony or sport, the venue's label has
        to agree, and the contest has to be one that this kind of entrant wins.
        """
        key = label.strip().casefold()
        if self.entrant is not None and self.entrant != kind:
            return False
        if self.domain is not None:
            return self.domain == entity_domain and key in _LABELS_OF[self.domain]
        return (
            kind == "person"
            and _DOMAIN_BY_LABEL.get(key) == entity_domain
            and _is_tour_event(entity_domain, self.phrase)
        )


def _names_a_contest(contest: str) -> bool:
    """A listed name, or capitalized words ending in a contest noun and nothing else.

    "Host of the Cedar Cup" and "Attendance at the Cedar Cup" end in the same noun. A
    lowercase word means the title says something about a contest, not its name.
    """
    if contest in _NAMED_CONTESTS or contest in _NAMED_TROPHIES:
        return True
    text = contest.replace(_LEAGUE_TITLE, "League")
    return (
        bool(re.search(rf"\b{_CONTEST_NOUN}$", contest))
        # "the Pell Awards" is a night of many awards. One of them is named by its category.
        and not contest.endswith(" Awards")
        and not _NOT_THE_TITLE.search(text)
        and not re.search(r"[\d,;()]", text)
        and all(word[0].isupper() for word in re.findall(r"[^\W\d_][^\s]*", text))
    )


_SERIES_FAMILIES = (
    ("nfl", r"super bowl|nfl|pro football|afc|nfc|gridiron|lombardi"),
    ("nba", r"nba|pro basketball|larry o'brien"),
    ("mlb", r"mlb|pro baseball|world series|cy young"),
    ("nhl", r"nhl|pro hockey|stanley cup"),
    ("college football", r"ncaa football|college football|heisman|rose bowl|cfp"),
    ("oscars", r"oscars?|academy awards?"),
    ("grammys", r"grammys?"),
    ("emmys", r"emmys?"),
    ("golden globes", r"golden globes?"),
    ("bafta", r"baftas?"),
    ("actor awards", r"sag awards?|actor awards?|screen actors guild(?: awards?)?"),
    ("critics choice", r"critics'? choice"),
    ("champions league", r"champions league"),
    ("europa league", r"europa league"),
    ("conference league", r"conference league"),
    ("mls", r"mls|major league soccer"),
    ("wnba", r"wnba"),
    ("world juniors", r"world juniors?"),
    ("premier league", r"epl|premier league"),
    ("laliga", r"laliga|la liga"),
    ("song contest", "|".join(re.escape(n.casefold()) for n in _NAMED_CONTESTS)),
    ("us open", r"u\.?s\.? open"),
    ("the open", r"^(?:british )?open\b"),
    ("the masters", r"augusta|masters tournament|^masters\b"),
    ("wimbledon", r"wimbledon"),
    ("college basketball", r"ncaa (?:\S+ )?basketball|college basketball|march madness"),
    ("world cup", r"world cup"),
)


def series_key(title: str) -> str:
    """The event series a market belongs to, for a batch's diversity budget.

    Side contests share their event's budget: a conference title, a player award and the
    championship are one series. Two years of one contest are one series as well.
    """
    # "Who will win the 2031 Men's Pell Open?" and "2032 Pell Open Winner" are one event.
    text = re.sub(r"^who will win ", "", plain_name(title).casefold()).rstrip("? ")
    text = re.sub(r"\b20\d\d(?:[-\u2013/]\d\d)?\b|\b(?:wo)?men'?s?\b|\bwinners?\b", " ", text)
    text = re.sub(r"^(?:the )+", "", " ".join(text.split()))
    for name, pattern in _SERIES_FAMILIES:
        if re.search(rf"(?<!\w)(?:{pattern})(?!\w)", text):
            return name
    # A ceremony or league before the colon is the event, the rest is a category of it.
    head = text.split(":")[0]
    words = re.findall(r"[^\W_]+", head)
    drop = {"the", "champion", "champions"}
    return " ".join(w for w in words if w not in drop) or text


_PERSON_CATEGORY = re.compile(r"\b(?:Actor|Actress|Director|Artist|Performer|Host)\b")
#: Every word of a ceremony's category has to be one that ceremonies use. "Best Dressed"
#: and "Longest Speech" at the same ceremony are not awards.
_CATEGORY_WORDS = frozenset(
    "Best Outstanding Actor Actress Supporting Lead Leading Role Director Directing Directorial Debut "
    "Picture Feature Film Films Motion Animated Documentary International Foreign British English Non-English "
    "Non Language Original Adapted Screenplay Writing Score Song Cinematography Editing Costume Design Production "
    "Makeup Make-Up Up Hair Hairstyling Styling Visual Effects Sound Short Live Action Casting Drama Comedy Musical "
    "Music Series Limited Anthology Television TV Movie Album Record Year New Artist Rap Pop Rock Country "
    "R&B Jazz Folk Latin Dance Electronic Alternative Metal Gospel Vocal Solo Duo Group Performance Performer "
    "Ensemble Cast Play Revival Choreography Book Video Game Ongoing Independent Narrative Art Direction "
    "Role-Playing Playing Adventure Strategy Family Indie Reality Variety Talk Show Program Podcast "
    "Young Rising Star Female Male Breakthrough Debut Producer Songwriter Stunt Stunts Box Office Achievement "
    "Cinematic of the in a an and by for".split()
)
_WORK_CATEGORY = re.compile(
    r"\b(?:Album|Song|Record|Recording|Film|Picture|Movie|Series|Show|Video|Game|Feature|"
    r"Short|Score|Screenplay|Performance|Soundtrack|Documentary|Special)\b"
)


def read_contest(title: str) -> Contest | None:
    """The contest a market title names, or ``None`` when the shape is not on the list.

    Every pattern matches the whole title and keeps the title's own words and year. No
    year is supplied, converted or dropped, and no league name is expanded. A market whose
    title is a range, a ranking, a stage, a holder on a date or a match has no reading.
    """
    if any(unicodedata.category(ch) == "Cc" for ch in title):
        return None  # a line break is not a space: the title may be two things
    name = plain_name(title)
    if wrapped := re.fullmatch(r"Who will win (?:the )?(?P<rest>[^?]+)\?", name):
        name = wrapped["rest"]
        # The wrapper adds nothing a noun phrase needs. The rest must stand by itself.
        if not name[:1].isupper() and not name[:1].isdigit():
            return None
    if not is_plain_text(name):
        return None
    series = series_key(name)

    def contest(
        phrase: str,
        *,
        league: str | None = None,
        domain: str | None = None,
        entrant: str | None = None,
    ) -> Contest:
        return Contest(phrase, series, _LEAGUES[league] if league else domain, entrant)

    if m := _LEAGUE_CHAMPION.fullmatch(name):
        if not _whole_edition(m["edition"]):
            return None
        part = f" {m['part']}" if m["part"] else " national" if m["national"] else ""
        return contest(
            f"the {m['edition']} {m['league']}{part} title", league=m["league"], entrant="team"
        )
    if m := _LEAGUE_AWARD.fullmatch(name):
        if not _whole_edition(m["edition"]):
            return None
        # A coach or a rookie can share an established player's name. The catalog holds
        # neither, so a match there is the wrong person.
        newcomer = re.search(r"Coach|Rookie", m["award"])
        return contest(
            f"the {m['edition']} {m['league']} {m['award']}",
            league=m["league"],
            entrant="newcomer" if newcomer else "person",
        )
    if m := _CEREMONY.fullmatch(name):
        category = m["category"]
        if (
            len(category.split()) > 8
            or _NOT_THE_TITLE.search(category)
            or category.count("Best") > 1
            or not all(w in _CATEGORY_WORDS for w in re.findall(r"[^\W\d_][\w'&]*", category))
        ):
            return None
        # Films and albums are named after people. Their options are not those people.
        person = _PERSON_CATEGORY.search(category) and not _WORK_CATEGORY.search(category)
        return contest(
            f"{category} at the {m['edition']} {m['ceremony']}",
            domain="awards",
            entrant="person" if person else "work",
        )
    if m := _COUNTRY_CONTEST.fullmatch(name):
        if not _names_a_contest(m["contest"]):
            return None
        owner = f"{m['country']}'" if m["country"].endswith("s") else f"{m['country']}'s"
        # The heats of one international contest share its budget, whatever each is called.
        return Contest(f"{owner} {m['contest']} {m['edition']}", "song contest", entrant="work")
    for pattern in (_EDITION_FIRST, _EDITION_LAST, _WINNER_LAST):
        if m := pattern.fullmatch(name):
            what = m["contest"]
            if not _names_a_contest(what) or not _whole_edition(m["edition"]):
                return None
            if what in _NAMED_CONTESTS:
                # A contest known by a bare name keeps the order and takes no article.
                return contest(f"{what} {m['edition']}", entrant="work")
            return contest(f"the {m['edition']} {what.removeprefix('The ')}")
    if m := _PLAIN.fullmatch(name):
        if _names_a_contest(m["contest"]) and m["contest"] not in _NAMED_CONTESTS:
            return contest(f"the {name.removeprefix('The ')}")
    return None


# --- options -----------------------------------------------------------------------

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_NUM = r"[-+]?\s?[$\u00a3\u20ac\u00a5\u20b9]?\s?-?\d[\d,]*(?:\.\d+)?\s?(?:k|mm?|bn?|t|million|billion|trillion)?"
_UNIT = (
    r"(?:\s?(?:%|bps|\u00b0\s?[cf]?|[cf]\b|mm|cm|ft|in(?:ches)?|\"|'|minutes?|hours?|days?|weeks?|"
    r"months?|years?|points?|seats?|votes?|wins?|games?|goals?|sets?|rounds?|percent))?"
)
_LESS_OR_MORE = (
    r"(?:<=?|>=?|\u2264|\u2265|below|above|under|over|less than|more than|fewer than|"
    r"greater than|at least|at most|up to|exactly|around|about)"
)
_OR_MORE = r"(?:\s?\+|\s?or (?:more|higher|lower|below|above|less|fewer|greater|over|under))"
_NOTE = r"(?:\s?\([^)]*\))?"
_VALUE_RE = re.compile(
    rf"(?:{_LESS_OR_MORE}\s?{_NUM}{_UNIT}(?:\s?-\s?{_NUM}{_UNIT})?(?:\s[a-z]+){{0,3}}"
    rf"|top\s\d+|within\s\d+\s\w+"
    rf"|{_NUM}{_UNIT}{_OR_MORE}{_UNIT}|{_NUM}{_UNIT}"
    rf"|{_NUM}{_UNIT}\s?(?:-|to|or|and)\s?{_NUM}{_UNIT}"
    rf"|\d+(?:st|nd|rd|th)(?:\s?-\s?\d+(?:st|nd|rd|th))?(?: \w+)?(?:{_OR_MORE})?"
    rf"|{_NUM}(?:\s[a-z]+){{1,2}}){_NOTE}",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    rf"(?:(?:on or )?(?:before|by|after|in|on|prior to|until|through|not by)\s)?"
    rf"(?:(?:early|mid|late|end of)[ -])?"
    rf"(?:{_MONTH}(?:\s\d{{1,2}}(?:st|nd|rd|th)?)?(?:\s?-\s?(?:{_MONTH}\s?)?(?:\d{{1,2}})?)?(?:,?\s20\d\d)?"
    rf"|q[1-4](?:\s20\d\d)?|20\d\d)(?:\s(?:or|and) (?:earlier|later|before|after))?",
    re.IGNORECASE,
)
_STEP = r"(?:hike|cut|pause|hold|raise|lower)"
_MOVE_RE = re.compile(
    rf"(?:{_NUM}\+?\s?(?:bps|basis points?)(?:\s\w+)?|no change|unchanged|increase|decrease|up|down|"
    rf"flat|negative|positive|higher|lower|yes|no|even|odd|{_STEP}(?:-{_STEP})*)",
    re.IGNORECASE,
)
_CATCHALL_RE = re.compile(
    r"(?:.*\b(?:nobody|no one|not listed|unlisted|undecided|to be (?:determined|decided|announced|"
    r"confirmed)|cancel+ed|postponed|abandoned|co-?(?:champions?|winners?)|multiple (?:winners?|"
    r"champions?|teams|people)|all of (?:the above|them)|no winner|two or more)\b.*|"
    r"(?:all |the )*(?:rest|remaining|remainder)(?: .*)?|not .*|none listed|no qualifier|yes|no|multiple|n\.a|"
    r"(?:the )?others|(?:any|every|some)(?:one|body) (?:but|except|besides|other than) .*|"
    r"(?:it is|it's|ends in) a (?:tie|draw)|.*\b(?:not held|not awarded|withheld|does not (?:occur|happen))|undetermined|"
    r"(?:the )?wild ?card(?: .*)?|field \(.*|cualquier.*|otr[oa]s? .*|sonstige[rsn]?|"
    # a kind of contender, not one of them
    r".* (?:winners?|champions?|teams?|clubs?|players?|contenders?|contestants?|entrants?|qualifiers?|"
    r"nominees?|candidates?)|.*\((?:withdrawn|eliminated|injured|retired|disqualified|out|any)\)?|"
    r"more than one.*|"
    r"otr[oa]s?|autres?|andere[rs]?|altr[oia]|outr[oa]s?|ingen|ninguno|nadie|niemand|personne|"
    r"nessuno|ninguém|aucun\w*|keiner|(?:any(?:one|body)?|some(?:one|body)?|every(?:one|body)?) ?(?:else|other)?(?: \w+)?|others?|"
    r"(?:the )?(?:rest of the )?field|another(?: \w+)?|none(?: of (?:the above|these|them))?|"
    r"neither|both|tb[acd]|unknown|unspecified|various|n/?a|"
    r"other\W.*|all others?|tie|tied|draw|a (?:tie|draw)|dead heat|shared|joint \w+|"
    r"cancel+ed|postponed|abandoned|void(?:ed)?|vacant|never|not (?:awarded|held|announced)|"
    r"no (?:one|body|winner|award|result|contest|champion|decision|release|replacement|event|"
    r"tournament|title|other|\w+ (?:chosen|awarded|by .*|before .*|in 20\d\d))|"
    # nobody wins it, or more than one does
    r"no-?one|noone|no (?:\w+ ){0,2}(?:cup|trophy|prize|award|title|recipient|season|race|final|ceremony|show)|"
    r"(?:\w+ )?vacant|(?:\w+-way |a )?tie(?: for .*)?|the draw|dead-heat|two winners|shared(?: \w+)?|"
    r".*\b(?:ends?|ended|finish\w*|result\w*) in a (?:tie|draw)\b.*|"
    r".*\b(?:won't|wont|will not) be (?:held|awarded|given|played|completed)\b.*|"
    r".*\b(?:does(?:n't| not)|did(?:n't| not)|will not|won't) (?:happen|take place|occur)\b.*|"
    r".*\b(?:not completed|not given|never held|called off|rained out|voided|suspended)\b.*|"
    r"several|washout|deadlock(?:ed)?|hung|unawarded|forfeit(?:ed)?|refund(?:ed)?|push|lockout|strike|"
    r"incomplete|null|ends early|inconclusive|unresolved|"
    # a kind of contender, not one of them
    r"write-?ins?(?: \w+)?|independents?|.*\bto be named\b.*|"
    r"an? (?:rookie|newcomer|amateur|debutante?|qualifier|outsider|unknown|woman|man|player|team|club|film))",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(
    r"(?:[\W\d_]*|(?:film|movie|show|song|album|artist|actor|actress|director|person|player|candidate|"
    r"country|team|club|company|contestant|entrant|nominee|name|option|outcome|runner)"
    r" (?:[a-z]{1,2}|\d{1,3})|placeholder\b.*|.*\btb[ad]\b.*|(.)\1{3,}|"
    # a slot in the draw, not who fills it
    r"(?:winner|loser|runner-up) of .+|bye|(?:top|bottom|\d+(?:st|nd|rd|th)|no\.? ?\d+) seed|"
    r"(?:driver|rider|horse|golfer|fighter|boxer|car|seed|qualifier|finalist|semi-?finalist|entry|act|band|"
    r"group|pot) (?:[a-z]|\d{1,3}))",
    re.IGNORECASE,
)


_SPELLED = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_QUANTITY = rf"(?:\d[\d,.]*|{_SPELLED})"
#: An option nobody is called: "3 or more", "Two to four", "Before June", "10-12", "2nd seed". One bare
#: month or number can be a name. One of these among names still refuses the field.
_CLEAR_RANGE_RE = re.compile(
    rf"(?:{_LESS_OR_MORE}|before|after|by|until|through|prior to)\s"
    rf"(?:{_QUANTITY}\b.*|{_MONTH}(?:\s.*)?|q[1-4]\b.*|20\d\d\b.*)"
    rf"|{_QUANTITY}{_OR_MORE}.*|{_QUANTITY}\s?(?:-|to)\s?{_QUANTITY}|\d+(?:st|nd|rd|th)\s\w+",
    re.IGNORECASE,
)
#: Words beside a name that say how the contender is doing, in the venue's shorthand.
_STATUS_NOTE = re.compile(
    r"\s(?:ML|ATS|DNF|DNS|DQ|WD|MC|CUT|KO|TKO|T\d+)$"
    r"|(?i:\s(?:has won|have won|by k\.?o\.?|by decision|long ?shot|fav\w*|\d+(?:st|nd|rd|th)|doubtful|"
    r"disqualified|questionable|probable|clinch(?:es|ed)|repeats|seeded|unseeded|retiring|withdrew|"
    r"withdrawn|withdraws|retired|retires|eliminated|injured|suspended|scratched|dropped out|pulled out)$)"
    # the same said at more length: "eliminated from contention", "ruled out", "out of the race"
    r"|(?i:\s(?:withdr[ae]w\w*|eliminat\w+|disqualif\w+|ruled out|knocked out|dropped out|pulled out|"
    r"out of (?:the )?\w+|no longer \w+)\b)"
    r"|(?i:\s(?:beats|defeats|def\.?|x)\s)"
    r"|\([^)]*\)\s*$|[*\u2020\u2021]"
)


_STATUS_LEAD = re.compile(r"(?:champions?|defending|reigning)\s", re.IGNORECASE)


def has_status_note(name: str) -> bool:
    """Whether a name carries a note on its standing: "(WD)", "ML", "2nd", "has won", "*"."""
    text = plain_name(name).rstrip(" .!,;:")  # "withdrawn." is "withdrawn"
    return bool(_STATUS_NOTE.search(text) or _STATUS_LEAD.match(text))


def _leg(name: str) -> str | None:
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", plain_name(name))
    text = re.sub(r"\s-\s", "-", text)
    for kind, pattern in (("move", _MOVE_RE), ("date", _DATE_RE), ("value", _VALUE_RE)):
        if pattern.fullmatch(text):
            return kind
    return None


def _joins_two_others(names: Sequence[str]) -> bool:
    """One option that is two of the others together: both would pay on a shared win.

    "A over B" and "A vs B" name a result between two contenders. One of the others in it
    is enough.
    """
    plain = [n.casefold() for n in names]

    def others_in(one: str) -> int:
        return sum(1 for other in plain if other and other != one and re.search(rf"\b{re.escape(other)}\b", one))

    joined = [n.casefold() for n in names if re.search(r" (?:and|or|&) |[/,]", n)]
    result = [n.casefold() for n in names if re.search(r" (?:over|beats|defeats|def\.?|vs?\.?|versus|x) ", n, re.IGNORECASE)]
    return any(others_in(one) > 1 for one in joined) or any(others_in(one) for one in result)


def option_field_fault(names: Sequence[str]) -> str | None:
    """Why these options are not a field of named contenders, or ``None``.

    A range, a date or a direction does not win anything, and a field of them is refused
    whatever its title says. One bare month or number among names is a name: people are
    called April, films 1917 and clubs 49ers. A row for "nobody in particular", a tie or
    a slot the venue has not filled refuses the field too, because a sentence about the
    named contenders can be false when that row pays.
    """
    cleaned = [bare_letters(plain_name(n)).strip(" .,;:!*\"'()[]{}|…“”‘-_") for n in names]
    kinds = [_leg(n) or _leg(c) for n, c in zip(names, cleaned)]
    rest = [n for n, kind in zip(cleaned, kinds) if kind is None and not _CATCHALL_RE.fullmatch(n)]
    measured = [
        n
        for n, kind in zip(cleaned, kinds)
        if kind and re.search(r"\d|before|after|by |earlier|later|within|no change", n, re.IGNORECASE)
    ]
    if any(kinds) and (not rest or (len(measured) >= 2 and 2 * len(measured) >= len(cleaned))):
        return "range_field"
    if any(_CLEAR_RANGE_RE.fullmatch(re.sub(r"[\u2010-\u2015\u2212]", "-", n)) for n in cleaned):
        return "range_field"
    if any(_PLACEHOLDER_RE.fullmatch(n) and not kind for n, kind in zip(cleaned, kinds)):
        return "placeholder_option"
    if any(_CATCHALL_RE.fullmatch(n) for n in cleaned) or _joins_two_others(cleaned):
        return "catchall_option"
    return None
