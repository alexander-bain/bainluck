"""Deduplicate generic ``*_other`` women's team rows when a league-keyed logo row exists (#14218)."""

from __future__ import annotations

import re
from typing import Callable, Sequence, TypeVar

from app.utils.event_twin_fold import team_name_fold_key
from app.utils.sport_keys import competition_gender, sport_family_key

_T = TypeVar("_T")
_WOMENS_SUFFIX_RE = re.compile(r"\s*\((?:w|women)\)\s*$", re.IGNORECASE)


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
