"""Recall and promote a single headline within existing Search inventory (#14073)."""

from datetime import UTC, datetime

from app.utils.instant_answer_ranking import _SHORT, Candidate, rank_instant_answers

# Whole-query only. Preserve literal recall alongside each alternative. Short forms
# here must also reach titles that omit the city, given name or official subtitle.
_ALTERNATIVES = {
    "niners": ("49ers",),
    "wolves": ("timberwolves",),
    "mahommes": ("mahomes",),
    "wemby": ("wembanyama",),
    "gta 6": ("grand theft auto", "vi"),
    "gta vi": ("grand theft auto", "6"),
    "fed cut": ("federal reserve", "cut"),
}


def recall(terms: list[str]) -> tuple[str, ...] | None:
    values = _ALTERNATIVES.get(" ".join(terms).casefold())
    return values if values and len(values) == len(terms) else None


def _owned(text: str, query: str) -> bool:
    words = " ".join(
        "".join(c if c.isalnum() else " " for c in text.casefold()).split()
    )
    full = f" {words} "
    if query in ("gta vi", "gta 6"):
        return any(
            f" {name} {number} " in full
            for name in ("grand theft auto", "gta")
            for number in ("6", "vi")
        )
    if query == "fed cut":
        return (" fed " in full or " federal reserve " in full) and any(
            f" {word} " in full for word in ("cut", "cuts", "cutting")
        )
    if query == "oscars":
        # Keep the existing singular recall arm and awards twin folding.
        # Never promote a person solely for having the first name Oscar.
        return any(
            form in full for form in (" oscars ", " academy awards ", " oscar winner ")
        )
    return f" {_ALTERNATIVES[query][0]} " in full


def headline(query: str, cards: list[dict], *, dropdown: bool = False) -> dict | None:
    """Return the page's best eligible answer, retaining all original records.

    The dropdown calls this before caching, directly after the route's open,
    unexpired SQL admission. The full page rechecks expiry even on cache hits.
    """
    if not query:
        return None
    query = " ".join(query.casefold().split())
    if query != "oscars" and query not in _ALTERNATIVES:
        return None
    now = datetime.now(UTC)
    eligible = {}
    seen = set()
    tiers = {}
    for index, card in enumerate(cards):
        if (
            not isinstance(card, dict)
            or card.get("no_recent_probability")
            or card.get("related_game_listing")
        ):
            continue
        title = card.get("text" if dropdown else "name")
        key = card.get("market_id" if dropdown else "id")
        if not isinstance(title, str) or not key or str(key) in seen:
            continue
        if card.get("status", "open" if dropdown else None) != "open":
            continue
        expiry = card.get("resolution_date")
        if expiry is not None:
            try:
                expiry = datetime.fromisoformat(expiry)
                if expiry.tzinfo is None or expiry <= now:
                    continue
            except (ValueError, TypeError):
                continue
        owns = _owned(title, query)
        if not owns and not any(
            isinstance(o, dict) and _owned(str(o.get("name", "")), query)
            for o in (card.get("top_outcomes") or [])
        ):
            continue
        # Preserve the upstream volume order within a tier. The serialized
        # result intentionally omits trade volume, so do not invent a price.
        tier = card.get("market_tier")
        priority = (0 if tier in (1, 2, 3) else 2 if tier in (4, 5) else 1, not owns)
        seen.add(str(key))
        # Bind the known alias only after the title or an outcome establishes
        # its owner. Use the canonical name for the ranker's expanded match.
        canonical = _SHORT.get(query) or _ALTERNATIVES[query][0]
        # Key the final tie by the upstream (volume-ranked) position.
        order = f"{index:08d}"
        tiers.setdefault(priority, []).append(
            Candidate(
                key=order,
                name=title,
                status="open",
                volume=0,
                sources=len(card.get("contributing_sources") or (card.get("source"),)),
                entities=(canonical,),
                expires=expiry,
            )
        )
        eligible[order] = card
    if not tiers:
        return None
    winners = rank_instant_answers(query, tiers[min(tiers)], now=now)
    return eligible[winners[0].key] if winners else None


def prioritize_window(markets: list, expanded: list) -> list:
    """Reorder loaded candidates only, leaving admission and dedup to the route."""
    query = " ".join(term for term, _ in expanded).casefold()
    if len(markets) < 2 or (query != "oscars" and query not in _ALTERNATIVES):
        return markets

    cards = []
    for m in markets:
        expiry = getattr(m, "resolution_date", None)
        cards.append(
            {
                "id": getattr(m, "id", None),
                "name": getattr(m, "name", None),
                "status": getattr(m, "status", None),
                "market_tier": getattr(m, "market_tier", None),
                "resolution_date": expiry.isoformat()
                if isinstance(expiry, datetime)
                else expiry,
            }
        )
    winner = headline(query, cards)
    if winner is None or winner is cards[0]:
        return markets
    index = cards.index(winner)
    return [markets[index], *markets[:index], *markets[index + 1 :]]


def promote_market(payload: dict) -> dict:
    """Copy on write. Keep pagination, member counts, and game order intact."""
    query = payload.get("query")
    cards = payload.get("futures")
    if (
        not isinstance(query, str)
        or not cards
        or (payload.get("pagination") or {}).get("page", 1) != 1
    ):
        return payload
    leader = headline(query, cards)
    if leader is None:
        return payload
    out = payload
    if cards[0] is not leader:
        out = {**payload, "futures": [leader, *(r for r in cards if r is not leader)]}
    for i, family in enumerate(payload.get("futures_families") or []):
        old = family.get("headline") or {}
        members = family.get("members") or []
        if old.get("id") != leader["id"]:
            if not any(r.get("id") == leader["id"] for r in members):
                continue
            family = {
                **family,
                "headline": leader,
                "members": [old if r.get("id") == leader["id"] else r for r in members],
            }
        if i or old.get("id") != leader["id"]:
            families = payload["futures_families"]
            out = {
                **out,
                "futures_families": [family, *families[:i], *families[i + 1 :]],
            }
        break
    return out
