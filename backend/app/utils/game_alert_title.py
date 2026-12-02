"""Short titles shared by ordinary game alerts and Live Activity starts (#14333)."""

from collections.abc import Mapping
from unicodedata import category, normalize

from app.utils.activitykit_payload import GameActivitySnapshot
from app.utils.search_fixture_dedup import is_individual_sport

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


def _label(value: str | None) -> str | None:
    cleaned = " ".join((value or "").split())
    return cleaned if cleaned and cleaned.isprintable() else None


def _short_label(name: str, location: str | None, sport: str | None) -> str | None:
    if is_individual_sport(sport):
        # Keep one surname per player in a doubles label.
        return "/".join(side.split()[-1] for side in name.split("/") if side.strip())
    label = _label(location)
    if label and (
        name.casefold() == label.casefold()
        or name.casefold().startswith(label.casefold() + " ")
    ):
        return label
    return None


def build_game_alert_title(
    snapshot: GameActivitySnapshot,
    *,
    between: str,
    prefix: str = "",
    home_first: bool = False,
    locations: TeamLocations = (None, None),
) -> str:
    """Use full names, held short names, or registered codes for both sides."""
    away, home = snapshot.away_team.strip(), snapshot.home_team.strip()

    def text(left: str, right: str) -> str:
        first, second = (right, left) if home_first else (left, right)
        return f"{prefix}{first}{between}{second}"

    original = text(away, home)
    if banner_title_width(original) <= BANNER_TITLE_MAX_WIDTH:
        return original

    labels = (
        (
            _short_label(away, locations[0], snapshot.sport),
            _short_label(home, locations[1], snapshot.sport),
        ),
        (_label(snapshot.away_abbreviation), _label(snapshot.home_abbreviation)),
    )
    for left, right in labels:
        if left and right and left.casefold() != right.casefold():
            candidate = text(left, right)
            if banner_title_width(candidate) <= BANNER_TITLE_MAX_WIDTH:
                return candidate

    return original
