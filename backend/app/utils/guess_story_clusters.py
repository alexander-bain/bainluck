"""Internal story identity for Daily and Showdown. Never put card text in a key."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.utils.guess_rodeo_rules import resolve_card_cluster

# The two venues often name the same trophy with the league and "Champion"
# instead. Match the *whole* title after removing the contestant and edition.
_CHAMPION = r" (?:champions?|championship|title|winner)"
_OSCARS = r"(?:the )?(?:\d{1,3}(?:st|nd|rd|th) )?(?:oscars?|academy awards?)"
_BOARDS = {
    "super_bowl": r"(?:nfl )?super ?bowl(?: [ivxlc]+| \d{1,3})?|(?:nfl|pro football)"
    + _CHAMPION,
    "nba_finals": r"nba finals?|(?:nba|pro basketball)" + _CHAMPION,
    "world_series": r"(?:mlb )?world series|(?:mlb|pro baseball)" + _CHAMPION,
    "stanley_cup": r"(?:nhl )?stanley cup(?: finals?)?|(?:nhl|pro hockey)" + _CHAMPION,
    "cfp": r"(?:cfp|college football playoffs?)(?: national (?:championship|champion|title))?"
    r"|(?:ncaa football|ncaaf|cfb|college football)(?: national)?" + _CHAMPION,
    "masters": r"(?:pga (?:tour )?)?(?:the )?masters(?: golf)?(?: tournament)?",
    "oscars_picture": rf"(?:{_OSCARS} (?:for )?)?best picture(?: (?:at )?{_OSCARS})?",
}
# Match only a season board or an individual outcome under that board.
_TICKERS = {
    "KXSB": "super_bowl",
    "KXNBA": "nba_finals",
    "KXMLB": "world_series",
    "KXNHL": "stanley_cup",
    "KXNCAAF": "cfp",
    "KXOSCARPIC": "oscars_picture",
}
_EDITION = re.compile(r"\b(?:in )?(?:19|20)\d\d(?:\s*[-–—/]\s*(?:\d\d)?\d\d)?\b")
_WIN_VERB = re.compile(r"\b(?:wins?|winning|winner of|champions? of|takes? home) ")
_WIN_SUFFIX = re.compile(
    r" (?:winners?|champions?|title|outright|to win|who (?:wins|will win))$"
)


def _board(text: Any) -> str:
    if not isinstance(text, str) or not text:
        return ""
    words = " ".join(re.findall(r"[a-z0-9]+", _EDITION.sub(" ", text.casefold())))
    if "best picture" in words and re.search(r"\b(?:golden globes?|baftas?)\b", words):
        return ""
    # A bare board name or "Will <side> win the <cup>?" both count. The
    # suffix test leaves MVPs, qualifiers, individual games and nominees apart.
    title = _WIN_VERB.split(words)[-1].removeprefix("the ")
    short = _WIN_SUFFIX.sub("", title)
    for key, pattern in _BOARDS.items():
        if re.fullmatch(pattern, title) or (
            short != title and re.fullmatch(pattern, short)
        ):
            return f"story:{key}"
    return ""


def _get(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, Mapping) else getattr(obj, key, None)


def _positive_id(raw: Any) -> int | None:
    # Metadata may be incomplete. Never make a shared bucket out of zero or None.
    if isinstance(raw, str) and len(raw) <= 19 and raw.isdecimal():
        raw = int(raw)
    return raw if type(raw) is int and raw > 0 else None


def _canonical_id(obj: Any) -> int | None:
    return _positive_id(_get(obj, "canonical_market_id")) or _positive_id(
        _get(_get(obj, "market_metadata"), "canonical_market_id")
    )


def _identity(obj: Any) -> dict[str, Any]:
    # Verified details expose the linked game as container_of_event_id.
    return {
        "event_id": _positive_id(_get(obj, "event_id"))
        or _positive_id(_get(obj, "container_of_event_id")),
        "group_id": _get(obj, "group_id"),
        "market_id": _positive_id(_get(obj, "market_id")),
        "id": _get(obj, "id"),
    }


def _competition(obj: Any) -> str:
    if obj is None:
        return ""
    ticker = re.fullmatch(
        r"(KX[A-Z]+)-\d{2}(?:-[A-Z0-9]+)?", str(_get(obj, "external_id") or "").upper()
    )
    if ticker and ticker[1] in _TICKERS:
        return "story:" + _TICKERS[ticker[1]]
    for field in ("name", "market_name", "title", "question", "q", "prompt"):
        if key := _board(_get(obj, field)):
            return key
    # Single-outcome legs sometimes carry only the entrant's name. Require
    # an actual winner board here, since an event name alone can include props.
    group = _get(obj, "group_title") or _get(
        _get(obj, "market_metadata"), "event_title"
    )
    if isinstance(group, str) and re.search(
        r"\b(?:winners?|champions?|wins?)\b", group, re.IGNORECASE
    ):
        return _board(group)
    return ""


def story_cluster(
    card: Any = None,
    market: Any = None,
    *,
    market_id: int | None = None,
    card_id: int | None = None,
) -> str:
    """One dealing key, preserving the event/group/market fallback on ordinary cards."""
    existing = str(_get(card, "cluster") or "").strip()
    if existing.startswith("story:"):
        return existing
    return (
        _competition(market)
        or _competition(card)
        or existing
        or resolve_card_cluster(
            _identity(card),
            _identity(market),
            market_id=_canonical_id(market) or _canonical_id(card) or market_id,
            card_id=card_id,
        )
    )


def story_clusters(
    template: Mapping[str, Any],
    market_details: Mapping[int, Any] | None = None,
    *,
    provenance: Sequence[Mapping[str, Any]] | None = None,
) -> frozenset[str]:
    """All Daily collision keys, including both halves of a cross-market pair.

    Retain the exact market alias even for a named trophy. A historical
    snapshot may have only IDs, while today's detail has an event and a name.
    A card's slot ID is local to its edition and cannot identify a story.
    """
    refs = [template, template.get("source")]
    # The writer ranks unvalidated responses. A malformed list must reach
    # the normal rejection path without terminating the rest of the batch.
    for field in ("options", "sources"):
        if isinstance(values := template.get(field), (list, tuple)):
            refs.extend(values)
    cid = str(template.get("id") or template.get("card_id") or "")
    if provenance and cid:
        refs.extend(
            row
            for row in provenance
            if isinstance(row, Mapping) and str(row.get("card_id")) == cid
        )
    keys: set[str] = set()
    market_ids: set[int] = set()
    for ref in refs:
        if not isinstance(ref, Mapping):
            continue
        if board := _competition(ref):
            keys.add(board)
        if cluster := str(ref.get("cluster") or "").strip():
            keys.add(cluster)
        identity = _identity(ref)
        if identity["event_id"] is not None or str(identity["group_id"] or "").strip():
            keys.add(resolve_card_cluster(identity))
        if mid := identity["market_id"]:
            market_ids.add(mid)
        if canonical := _canonical_id(ref):
            market_ids.add(canonical)

    for mid in market_ids:
        keys.add(f"market:{mid}")
        market = (market_details or {}).get(mid)
        if market is not None:
            keys.add(resolve_card_cluster(market=_identity(market), market_id=mid))
            if canonical := _canonical_id(market):
                keys.add(f"market:{canonical}")
            if board := _competition(market):
                keys.add(board)
    keys.discard("")
    return frozenset(keys)
