"""Team search shows a club once: women's ``*_other`` copies (#14218) and cup copies (#13338).

Search also shows a SCHOOL once per sport people follow it in (#14073): its football, men's
basketball and women's basketball rows, and not the catch-all ``*_other`` copy of one of them.
"""

from __future__ import annotations

import re
from typing import Callable, Sequence, TypeVar

from app.utils.event_twin_fold import team_name_fold_key
from app.utils.sport_keys import competition_gender, sport_family_key

_T = TypeVar("_T")
_WOMENS_SUFFIX_RE = re.compile(r"\s*\((?:w|women)\)\s*$", re.IGNORECASE)

#: #13338. Men's club leagues whose cups we also store a club row for, by country.
#: Only the countries whose league and cup names were read side by side on the
#: issue, plus the two leagues that share the Leagues Cup. Adding a country here
#: means checking that no other country's club carries one of its names.
_CLUB_LEAGUE_COUNTRY: dict[str, str] = {
    "soccer_epl": "england",
    "soccer_efl_champ": "england",
    "soccer_england_league1": "england",
    "soccer_england_league2": "england",
    "soccer_spain_la_liga": "spain",
    "soccer_spain_segunda_division": "spain",
    "soccer_italy_serie_a": "italy",
    "soccer_italy_serie_b": "italy",
    "soccer_germany_bundesliga": "germany",
    "soccer_germany_bundesliga2": "germany",
    "soccer_germany_liga3": "germany",
    "soccer_france_ligue_one": "france",
    "soccer_france_ligue_two": "france",
    "soccer_usa_mls": "usa",
    "soccer_mexico_ligamx": "mexico",
}
_EUROPE = frozenset({"england", "spain", "italy", "germany", "france"})

#: The countries whose clubs can play in each cup. The EFL Trophy is absent on
#: purpose: its big-club entries are youth sides under the senior club's name.
_CUP_COUNTRIES: dict[str, frozenset[str]] = {
    "soccer_england_efl_cup": frozenset({"england"}),
    "soccer_fa_cup": frozenset({"england"}),
    "soccer_spain_copa_del_rey": frozenset({"spain"}),
    "soccer_italy_coppa_italia": frozenset({"italy"}),
    "soccer_germany_dfb_pokal": frozenset({"germany"}),
    "soccer_france_coupe_de_france": frozenset({"france"}),
    "soccer_uefa_champs_league": _EUROPE,
    "soccer_uefa_champs_league_qualification": _EUROPE,
    "soccer_uefa_europa_league": _EUROPE,
    "soccer_uefa_europa_conference_league": _EUROPE,
    "soccer_concacaf_leagues_cup": frozenset({"usa", "mexico"}),
}
#: Clubs of every country play these, so a row says nothing about which one.
_WORLDWIDE_CLUB_KEYS = frozenset({"soccer_club_friendlies"})


def dedupe_generic_womens_team_rows(
    rows: Sequence[_T],
    *,
    get_name: Callable[[_T], str | None],
    get_sport_key: Callable[[_T], str | None],
    get_logo: Callable[[_T], str | None],
) -> list[_T]:
    """Drop a logo-less ``*_other`` ``(W)``/``(Women)`` duplicate when a league-keyed row with logo exists."""
    specific_womens: set[tuple[str, str]] = set()
    for row in rows:
        skey = (get_sport_key(row) or "").strip().lower()
        logo = (get_logo(row) or "").strip()
        name = get_name(row)
        if (
            skey
            and not skey.endswith("_other")
            and competition_gender(skey) == "women"
            and logo
            and name
        ):
            specific_womens.add(
                (sport_family_key(skey) or skey, team_name_fold_key(name))
            )

    if not specific_womens:
        return list(rows)

    out: list[_T] = []
    for row in rows:
        skey = (get_sport_key(row) or "").strip().lower()
        logo = (get_logo(row) or "").strip()
        name = get_name(row) or ""
        if skey.endswith("_other") and not logo and _WOMENS_SUFFIX_RE.search(name):
            base_name = _WOMENS_SUFFIX_RE.sub("", name).strip()
            key = (sport_family_key(skey) or skey, team_name_fold_key(base_name))
            if key in specific_womens:
                continue
        out.append(row)
    return out


def fold_club_cup_rows(
    rows: Sequence[_T],
    *,
    get_name: Callable[[_T], str | None],
    get_sport_key: Callable[[_T], str | None],
    get_espn_id: Callable[[_T], str | None],
) -> list[_T]:
    """Let a club's league row stand for its cup rows. Pure (#13338).

    ``teams`` holds one row per competition, and a cup row often has no ESPN id,
    so "Arsenal" came back once for the league and once more for each cup. A cup
    row gives way to the league row, in the first of their places, only when it
    can be nobody else:

    * the full names are equal, accents and punctuation aside;
    * the league belongs to a country whose clubs play in that cup, and it is
      the only league listed for that name (for a cup played by several
      countries, the only one anywhere in the list);
    * no two different ESPN ids are involved.

    Anything short of that keeps its own line: showing a club twice is a
    nuisance, hiding one club behind another is a wrong answer. Rows that carry
    the same ESPN id AND the same name are left alone too, because the caller
    already serves those as one club with its competitions listed.
    """
    leagues: dict[str, list[int]] = {}
    cups: dict[str, list[int]] = {}
    unknown_country: set[str] = set()
    for index, row in enumerate(rows):
        sport_key = (get_sport_key(row) or "").strip().lower()
        name = team_name_fold_key(get_name(row) or "")
        if not name or not sport_key.startswith("soccer_"):
            continue
        if sport_key in _CLUB_LEAGUE_COUNTRY:
            leagues.setdefault(name, []).append(index)
        elif sport_key in _CUP_COUNTRIES:
            cups.setdefault(name, []).append(index)
        elif (
            competition_gender(sport_key) == "men"
            and sport_key not in _WORLDWIDE_CLUB_KEYS
        ):
            # A league or cup this table does not place: it could be another
            # country's club of the same name, so no shared cup is decidable.
            unknown_country.add(name)

    def country(index: int) -> str:
        return _CLUB_LEAGUE_COUNTRY[(get_sport_key(rows[index]) or "").strip().lower()]

    def spelled(index: int) -> str:
        return " ".join((get_name(rows[index]) or "").casefold().split())

    stands_for: dict[int, int] = {}
    for name, cup_indexes in cups.items():
        homes = leagues.get(name, [])
        for home_country in {country(index) for index in homes}:
            own = [index for index in homes if country(index) == home_country]
            own_ids = {get_espn_id(rows[index]) or None for index in own}
            if len(own) > 1 and (len(own_ids) > 1 or None in own_ids):
                continue  # Two divisions and no proof they are one club.
            alone = len(own) == len(homes) and name not in unknown_country
            entered = []
            for index in cup_indexes:
                key = (get_sport_key(rows[index]) or "").strip().lower()
                countries = _CUP_COUNTRIES[key]
                if home_country in countries and (len(countries) == 1 or alone):
                    entered.append(index)
            espn_id = next(iter(own_ids))
            cup_ids = {get_espn_id(rows[index]) or None for index in entered} - {None}
            if espn_id is None and len(cup_ids) > 1:
                continue  # The cups name two clubs and the league names neither.
            for index in entered:
                cup_id = get_espn_id(rows[index]) or None
                if espn_id and cup_id and cup_id != espn_id:
                    continue
                if cup_id and cup_id == espn_id and spelled(index) == spelled(own[0]):
                    continue
                stands_for[index] = own[0]

    if not stands_for:
        return list(rows)
    out: list[_T] = []
    placed: set[int] = set()
    for index in range(len(rows)):
        shown = stands_for.get(index, index)
        if shown not in placed:
            placed.add(shown)
            out.append(rows[shown])
    return out


# --- a school on Search: one row per sport, no catch-all copies (#14073) ---------------------
#
# ``teams`` holds one row per sport for a school, all under one name ("Harbor State Gulls" for
# football, men's and women's basketball, baseball, lacrosse), and ingest also makes a row
# under the sport's catch-all key (``basketball_other``) when it cannot place a fixture in a
# league, often with ``(W)`` after the name. Search collapsed the same-name rows to the
# football row (#8993), so a search for a school showed football and the catch-all copy: the
# basketball rows a reader could follow were hidden and the one that says nothing was shown.

#: The sports a school is listed under on Search, in the order they are listed.
SCHOOL_SPORT_KEYS: tuple[str, ...] = (
    "americanfootball_ncaaf",
    "basketball_ncaab",
    "basketball_wncaab",
)


#: What a school's card says its sport is (ruled 2026-12-27): the plain name a fan says,
#: not the league's initials. Three rows of one school read "Football", "Men's Basketball"
#: and "Women's Basketball", which tells them apart at a glance; "NCAAB" and "WNCAAB" did
#: not. The same words are served to every client, so the website and the app agree.
SCHOOL_SPORT_LABELS: dict[str, str] = {
    "americanfootball_ncaaf": "Football",
    "basketball_ncaab": "Men's Basketball",
    "basketball_wncaab": "Women's Basketball",
}


def school_sport_label(sport_key: str | None) -> str | None:
    """The plain name of a school's sport, or None for a row that is not one of the three
    sports a school is listed under. Pure."""
    return SCHOOL_SPORT_LABELS.get((sport_key or "").strip().lower())


def label_school_cards(cards: list[dict]) -> list[dict]:
    """Set ``sport_label`` on each team card of a school's sport. A card of any other
    sport is returned as it came, with no such key: its client names the league as before.
    The same list, in the same order."""
    for card in cards:
        label = school_sport_label(card.get("sport_key"))
        if label:
            card["sport_label"] = label
    return cards


def _is_college_key(sport_key: str) -> bool:
    return "ncaa" in sport_key


def drop_generic_copies_of_college_rows(
    rows: Sequence[_T],
    *,
    get_name: Callable[[_T], str | None],
    get_sport_key: Callable[[_T], str | None],
) -> list[_T]:
    """Drop a catch-all row that repeats a college row of the same list. Pure.

    A ``*_other`` row goes only when the row it repeats is there to stand for it:

    * named ``X (W)`` or ``X (Women)``: a women's college row named ``X`` in the same sport;
    * named ``X``: a men's college row named ``X`` in the same sport.

    Names are compared whole, accents and punctuation aside. College rows only: a school's
    name carries its mascot, so two different teams do not share one, while a catch-all
    ``Arsenal`` beside a league ``Arsenal`` can be another country's club (that case is
    ``fold_club_cup_rows``' to decide). Every other row keeps its place.
    """
    college: set[tuple[str, str, str]] = set()
    for row in rows:
        sport_key = (get_sport_key(row) or "").strip().lower()
        name = team_name_fold_key(get_name(row) or "")
        if not name or sport_key.endswith("_other") or not _is_college_key(sport_key):
            continue
        gender = "women" if competition_gender(sport_key) == "women" else "men"
        college.add((sport_family_key(sport_key) or sport_key, gender, name))
    if not college:
        return list(rows)

    out: list[_T] = []
    for row in rows:
        sport_key = (get_sport_key(row) or "").strip().lower()
        name = get_name(row) or ""
        if sport_key.endswith("_other") and name:
            womens = bool(_WOMENS_SUFFIX_RE.search(name))
            base = team_name_fold_key(_WOMENS_SUFFIX_RE.sub("", name).strip())
            family = sport_family_key(sport_key) or sport_key
            if base and (family, "women" if womens else "men", base) in college:
                continue
        out.append(row)
    return out


def school_sport_rank(sport_key: str | None) -> int:
    """Where a school's row stands among its same-name rows: football, men's basketball,
    women's basketball, then any other college sport. 0 for a row that is not a college's,
    so nothing but a school's own rows is ever reordered by it. Pure."""
    key = (sport_key or "").strip().lower()
    if not _is_college_key(key):
        return 0
    if key in SCHOOL_SPORT_KEYS:
        return SCHOOL_SPORT_KEYS.index(key)
    return len(SCHOOL_SPORT_KEYS)


def query_opens_name(query: str | None, name: str | None) -> bool:
    """Are the typed words the first words of this name? Pure.

    ``stanford`` opens "Stanford Cardinal" and ``notre dame`` opens "Notre Dame Fighting
    Irish". ``tigers`` opens no school's name, and ``stan`` is not a word of one.
    """
    typed = _words(query)
    named = _words(name)
    return bool(typed) and len(typed) <= len(named) and named[: len(typed)] == typed


def _words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").casefold().replace("'", ""))


def school_sport_cards(
    cards: Sequence[dict],
    rows: Sequence[_T],
    query: str | None,
    *,
    get_id: Callable[[_T], int | None],
    get_name: Callable[[_T], str | None],
    get_sport_key: Callable[[_T], str | None],
    card_fields: Callable[[_T], dict],
    cap: int,
) -> list[dict]:
    """The card list with the leading school shown once per sport. Pure.

    ``cards`` is the list Search already ranked and capped (one card per name) and ``rows``
    is the whole window it was made from. When the FIRST card is a school and the search
    opens with the school's own name, that school's other rows under ``SCHOOL_SPORT_KEYS``
    follow it, in that order. Nothing else changes: the first card stays first, the cards
    after it keep their order behind the school's rows, and the list is cut at ``cap``.

    Only the leading school, and only when its name was typed. ``tigers`` leads with one
    school and names forty: three rows of the first would push the others off a list of
    five. ``michigan`` opens two schools' names; the one Search already leads with is the
    one listed by sport.

    A row is the same school's when its whole name is the leader's, accents and
    punctuation aside. Each added card is the leader's card with the row's own fields
    (``card_fields``) laid over it, so it carries exactly the keys the leader carries.
    """
    cards = list(cards)
    if not cards or cap <= 0:
        return cards[: max(cap, 0)]
    lead = cards[0]
    by_id = {get_id(row): row for row in rows}
    lead_row = by_id.get(lead.get("id"))
    if lead_row is None:
        return cards[:cap]
    lead_key = (get_sport_key(lead_row) or "").strip().lower()
    lead_name = get_name(lead_row) or ""
    if not _is_college_key(lead_key) or lead_key.endswith("_other"):
        return cards[:cap]
    if not query_opens_name(query, lead_name):
        return cards[:cap]
    name = team_name_fold_key(lead_name)
    shown = {card.get("id") for card in cards}
    wanted: dict[str, _T] = {}
    for row in rows:
        sport_key = (get_sport_key(row) or "").strip().lower()
        if (
            sport_key in SCHOOL_SPORT_KEYS
            and sport_key != lead_key
            and sport_key not in wanted
            and get_id(row) not in shown
            and team_name_fold_key(get_name(row) or "") == name
        ):
            wanted[sport_key] = row
    added = [
        {**lead, **card_fields(wanted[sport_key])}
        for sport_key in SCHOOL_SPORT_KEYS
        if sport_key in wanted
    ]
    return [lead, *added, *cards[1:]][:cap]
