"""Team search shows a club once: women's ``*_other`` copies (#14218) and cup copies (#13338)."""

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
