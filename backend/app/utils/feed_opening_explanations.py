"""Final explanation check for Discover and category pages (#16621).

Title projections intentionally clear venue copy and a read-time roundup can
replace its rows. Check the resulting cards, including cache hits. The first
20 visible cards and the first 20 standalone futures are different windows.
Neither is the ten-seat why-now rule.
"""

from collections.abc import Sequence

from app.utils.feed_market_quality import (
    has_specific_explanation,
    has_strong_hook,
    is_wholly_silent_card,
)
from app.utils.feed_reasons import (
    claims_undated_baseline,
    contains_diagnostic_phrase,
    displayed_field_reason,
    pregame_records_caption,
)

OPENING_SIZE = 20


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _specific(line: str, title: str) -> bool:
    # A status, a repeated heading or an inventory count is not a caption.
    return bool(
        line
        and line.casefold() not in {"n/a", "none", "unknown"}
        and any(c.isalpha() for c in line)
        and line.casefold().rstrip("?") != title.casefold().rstrip("?")
        and not contains_diagnostic_phrase(line)
        and not claims_undated_baseline(line)
        and has_specific_explanation(hook_description=None, headline=line, reason="")
    )


def _from_card(kind: str, data: dict) -> str:
    if kind == "futures":
        return displayed_field_reason(data)
    if kind == "event":
        away, home = _text(data.get("away_team")), _text(data.get("home_team"))
        if data.get("status") == "scheduled":
            return (
                pregame_records_caption(
                    away_label=away,
                    away_record=_text(data.get("away_record")),
                    home_label=home,
                    home_record=_text(data.get("home_record")),
                )
                or ""
            )
        a, h = data.get("away_score"), data.get("home_score")
        if (
            away
            and home
            and data.get("status") in ("completed", "final")
            and type(a) is int
            and type(h) is int
            and min(a, h) >= 0
        ):
            return f"{away} {a}, {home} {h}"
    if kind == "bundle":
        question = _text(data.get("shared_question"))
        if question and data.get("items"):
            return question
        roundup = data.get("roundup")
        if isinstance(roundup, dict):
            summary = _text(roundup.get("context_line") or roundup.get("subtitle"))
            if summary:
                return summary
            rows = roundup.get("rows")
            if isinstance(rows, list):
                labels = [
                    _text(r.get("label")) for r in rows[:2] if isinstance(r, dict)
                ]
                if len(set(labels)) == 2 and all(labels):
                    return "Compare " + " and ".join(labels) + "."
    if kind == "collection":
        edition = data.get("edition")
        if isinstance(edition, dict):
            league, week, season = (
                _text(edition.get("league")),
                edition.get("week"),
                edition.get("season"),
            )
            if league and type(week) is int and week > 0 and type(season) is int:
                return f"{league.upper()} · Week {week} of the {season} season"
    if kind == "concept":
        bout = data.get("headline_bout")
        competitors = bout.get("competitors") if isinstance(bout, dict) else None
        if isinstance(competitors, list) and len(competitors) == 2:
            names = [_text(c.get("name")) for c in competitors if isinstance(c, dict)]
            if len(set(names)) == 2 and all(names):
                return " vs. ".join(names)
    if kind == "tournament":
        venue, location = _text(data.get("venue")), _text(data.get("location"))
        if venue and location:
            return f"{venue} · {location}"
    return ""


def _explained(item: dict) -> dict | None:
    data = item.get("data")
    if not isinstance(data, dict):
        return None
    kind = item.get("type")
    title = _text(data.get("name") or data.get("title"))
    reason, headline = _text(item.get("reason")), _text(item.get("headline"))
    hook = _text(data.get("hook_description")) if kind != "event" else ""
    if not is_wholly_silent_card(item) and (
        _specific(reason, title)
        or _specific(headline, title)
        or (has_strong_hook(hook) and _specific(hook, title))
    ):
        return item

    # Never restore copy from the old board. Use the actual on-card context or
    # derive one fact from the same fields that survived the final projection.
    for line in (_text(item.get("context_summary")), _from_card(kind, data)):
        if not _specific(line, title):
            continue
        repaired = {**item, "reason": line, "context_summary": line}
        if not is_wholly_silent_card(repaired):
            return repaired
    return None


def _has_subject(item: dict) -> bool:
    data = item.get("data") if isinstance(item, dict) else None
    return isinstance(data, dict) and any(
        data.get(k)
        for k in (
            "title",
            "name",
            "representation",
            "home_team",
            "headline_bout",
            "roundup",
            "edition",
        )
    )


def explain_feed_opening(items: Sequence[dict], *, offset: int = 0) -> Sequence[dict]:
    """Preserve relative order and cache objects. Withhold only on thin supply."""
    # An edition manifest with only position/ID records has no displayed
    # subjects (#4695). Never exempt an individual blank in a real deck.
    if offset >= OPENING_SIZE or not any(map(_has_subject, items)):
        return items
    seats = OPENING_SIZE - offset
    singles = OPENING_SIZE if offset == 0 else 0
    kept, deferred = [], []
    futures = 0
    changed = False
    for pos, item in enumerate(items):
        if len(kept) >= seats and futures >= singles:
            if not changed:
                return items
            return kept + deferred + list(items[pos:])
        standalone = isinstance(item, dict) and item.get("type") == "futures"
        if len(kept) >= seats and not standalone:
            kept.append(item)
            continue
        checked = _explained(item) if isinstance(item, dict) else None
        if checked is None:
            deferred.append(item)
            changed = True
        else:
            kept.append(checked)
            futures += int(standalone)
            changed |= checked is not item
    if not changed:
        return items
    # On thin pages a deferred future may still be in the sentinel's window
    # even after the twentieth physical card.
    if len(kept) >= seats:
        kept.extend(
            card
            for card in deferred
            if isinstance(card, dict)
            and (card.get("type") != "futures" or futures >= singles)
        )
    return kept
