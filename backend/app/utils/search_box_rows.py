"""Which row each search box shows first while somebody types (#1206).

``/api/events/typeahead`` answers one list. The app draws it as it comes. The website
draws published collections in front of it, and its wide box then moves the teams that
the typed words name to the top. So one answer can lead to three different first rows.

These are the website's own rules, written a second time for the nightly check:
``typeaheadWithCollections`` in ``frontend/lib/discover/collectionFeed.ts`` and
``rankTeamsFirst`` in ``frontend/components/SearchBar.tsx``. The cases in
``contracts/search_box_first_row.json`` run through both real boxes and through this file.

Not a row: the line "Showing results for ...", which changes the words, and the
completions, which stand below the list.
"""

from __future__ import annotations

import re
from typing import Any

from app.utils.container_presentation import (
    container_public_href,
    normalize_container_web_href,
)

APP = "app (the server's own list)"
PHONE_WEB = "phone website"
WIDE_WEB = "wide website"
BOXES = (APP, PHONE_WEB, WIDE_WEB)

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def rows_by_box(answer: Any, query: str) -> dict[str, list[dict] | None]:
    """The rows of each box, in order. ``None``: this answer does not say.

    An answer that names a lost part is no answer for the boxes that draw this part:
    without the markets, or without the collections, another row stands first.
    """
    served = answer.get("suggestions") if isinstance(answer, dict) else None
    lost = answer.get("degraded") if isinstance(answer, dict) else None
    lost = lost if isinstance(lost, list) else []
    if not isinstance(served, list) or "futures" in lost:
        return dict.fromkeys(BOXES)
    served = [row for row in served if isinstance(row, dict)]
    if "collections" in lost:
        return {APP: served, PHONE_WEB: None, WIDE_WEB: None}
    cards = answer.get("collections")
    collections = [
        row
        for card in (cards if isinstance(cards, list) else [])
        if (row := _collection_row(card)) is not None
    ]
    taken = {row["href"] for row in collections}
    phone = [*collections, *(r for r in served if (r.get("href") or "") not in taken)]
    wide = sorted(phone, key=lambda row: not _is_named_team(row, query))
    return {APP: served, PHONE_WEB: phone, WIDE_WEB: wide}


def _collection_row(card: Any) -> dict | None:
    """The row the website draws for a collection, or ``None`` when it draws none."""
    if not isinstance(card, dict) or card.get("state") != "published":
        return None
    name, slug, to = card.get("name"), card.get("slug"), card.get("destination")
    if not (_count(card.get("id")) and _count(card.get("revision"))):
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    if not isinstance(slug, str) or len(slug) > 200 or not _SLUG.fullmatch(slug):
        return None
    href = container_public_href(slug)
    if not isinstance(to, dict) or (to.get("kind"), to.get("slug")) != ("container", slug):
        return None
    # An old address still opens the page. The new one does not with the inner name in it.
    web = str(to.get("web") or "")
    if not web or normalize_container_web_href(web, slug) != href:
        return None
    if web.startswith("/containers/") and web != href:
        return None
    if card.get("has_members") is not True:
        games, markets = _count(card.get("game_count")), _count(card.get("question_count"))
        if games is None or markets is None or games + markets == 0:
            return None
    return {"type": "collection", "text": name.strip(), "href": href}


def _count(value: Any) -> int | None:
    """A whole number that is not negative, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value >= 0 and value == int(value) else None


def _is_named_team(row: dict, query: str) -> bool:
    """Is this the row of a team that the typed words name? The wide box shows it first."""
    typed = query.strip().lower()
    if not typed or row.get("type") != "team":
        return False
    if isinstance(row.get("query_names_team"), bool):
        return row["query_names_team"]
    name = str(row.get("text") or "").lower()
    if not name:
        return False
    if name.startswith(typed) or typed.startswith(name):
        return True
    if len(typed) >= 3 and typed in name:
        return True
    return str(row.get("abbreviation") or "").lower() == typed
