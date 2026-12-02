"""Short titles shared by ordinary game alerts and Live Activity starts (#14333)."""

from collections.abc import Mapping
from itertools import product
from unicodedata import category, normalize

from app.utils.activitykit_payload import GameActivitySnapshot
from app.utils.search_fixture_dedup import is_individual_sport
from app.utils.team_short_name import is_college_sport, school_label

# A 375-point iPhone SE (3rd gen) banner on iOS 26.5 displayed 16 wide
# letters whole and clipped 22. Leave a margin below the 16-W probe (about
# 235 points at 15 pt semibold) and round glyph widths up to whole points.
BANNER_TITLE_MAX_WIDTH = 220
TeamLocations = tuple[str | None, str | None]  # away, home

_GLYPH_WIDTH = {
    char: width
    for width, chars in (
        (4, " ijl"),
        (5, "I.,:!|'’"),
        (6, "frt"),
        (8, "/"),
        (9, "EFJLeacknosuvxyz7–"),
        (10, "BPRSTZbdghpq012345689"),
        (11, "ACDKVXY&"),
        (12, "GHNOQU"),
        (13, "w"),
        (14, "Mm@"),
        (15, "W%"),
    )
    for char in chars
}


def banner_title_width(title: str) -> int:
    return sum(
        _GLYPH_WIDTH.get(char, 16 if char.isascii() else 20)
        for char in normalize("NFD", title)
        if category(char) != "Mn"
    )


def alert_team_locations(detail: Mapping[str, object]) -> TeamLocations:
    def location(key: str) -> str | None:
        data = detail.get(key)
        value = data.get("location") if isinstance(data, Mapping) else None
        return value if isinstance(value, str) else None

    return location("away_team_data"), location("home_team_data")


def _name_choices(
    name: str, location: str | None, code: str | None, sport: str | None
) -> tuple[str, ...]:
    name = " ".join(name.split())
    code = " ".join((code or "").split())
    if is_individual_sport(sport):
        # Tennis pairs keep a surname for each player where that fits.
        players = [side.split() for side in name.split("/") if side.strip()]
        surnames = "/".join(words[-1] for words in players)
        initials = "/".join(
            "".join(word[0].upper() for word in words[:3]) for words in players
        )
        choices = (name, surnames, code, initials)
    else:
        words = name.split()
        initials = "".join(word[0].upper() for word in words[:4])
        compact = initials if len(words) > 1 else name[:3]
        city = " ".join((location or "").split())
        if is_college_sport(sport):
            short = school_label(name, city)
        elif city and (
            name.casefold() == city.casefold()
            or name.casefold().startswith(city.casefold() + " ")
        ):
            short = city
        else:
            short = name if len(words) == 1 else None
        choices = (short, code, compact)
    return tuple(
        dict.fromkeys(label for label in choices if label and label.isprintable())
    )


def build_game_alert_title(
    snapshot: GameActivitySnapshot,
    *,
    between: str,
    prefix: str = "",
    home_first: bool = False,
    locations: TeamLocations = (None, None),
) -> str | None:
    """Use the shortest necessary names without clipping either side or score."""
    away = _name_choices(
        snapshot.away_team, locations[0], snapshot.away_abbreviation, snapshot.sport
    )
    home = _name_choices(
        snapshot.home_team, locations[1], snapshot.home_abbreviation, snapshot.sport
    )
    first, second = (home, away) if home_first else (away, home)
    if not first or not second:
        return None
    if (
        first[0].casefold() == second[0].casefold()
        and len(first) > 1
        and len(second) > 1
    ):
        # Where both sides have a better identifier, avoid a shared city label.
        first, second = first[1:], second[1:]

    def fitting(left: str, right: str) -> str | None:
        if left.casefold() == right.casefold():
            return None
        title = f"{prefix}{left}{between}{right}"
        return title if banner_title_width(title) <= BANNER_TITLE_MAX_WIDTH else None

    preferred = fitting(first[0], second[0])
    if preferred is not None:
        return preferred
    home_code, away_code = snapshot.home_abbreviation, snapshot.away_abbreviation
    if (
        home_code
        and away_code
        and home_code.strip() in home
        and away_code.strip() in away
    ):
        codes = (
            (home_code.strip(), away_code.strip())
            if home_first
            else (away_code.strip(), home_code.strip())
        )
        if (compact := fitting(*codes)) is not None:
            return compact
    for left, right in product(first, second):
        if (candidate := fitting(left, right)) is not None:
            return candidate
    return None
