"""Daily template helpers shared by pack selection, writing and rule checks."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

# Keep the measure and action, replacing the variable subject, rung and deadline.
# Merely sharing an opener, a topic or a set of choices is not enough.
_COUNT_PROP = re.compile(
    r"\bhow (?:many|much) (?P<measure>\w+(?: \w+){0,5}?) "
    r"(?:will|can|could|do|does|did|would) (?:\w+ ){1,10}?"
    r"(?P<action>\w+(?: (?:at|in|on|for|against|from|with) .+)?)$"
)
_RUNG_PROP = re.compile(
    r"\b(?:will|can|could|did|would) (?:\w+ ){1,10}?(?P<action>\w+) "
    r"(?:(?:at least|at most|more than|fewer than|over|under) \d+ "
    r"|\d+ or (?:more|fewer|less) |\d+ (?=\w+s\b))"
    r"(?P<measure>[^\W\d_]+(?: \w+){0,5})$"
)
_DEADLINE = re.compile(r" (?:by|before|through|until|during|this|next|in \d{4})\b")


def _referenced_market_ids(template: Mapping[str, Any]) -> list[int]:
    ids: list[int] = []
    if isinstance(template.get("source"), Mapping) and template["source"].get("market_id") is not None:
        ids.append(int(template["source"]["market_id"]))
    elif template.get("kind") == "versus":
        for opt in template.get("options") or ():
            if isinstance(opt, Mapping) and opt.get("market_id") is not None:
                ids.append(int(opt["market_id"]))
    elif template.get("kind") == "leader":
        top_mid = template.get("market_id")
        seen_leader_ids: set[int] = set()
        if top_mid is not None:
            mid_int = int(top_mid)
            seen_leader_ids.add(mid_int)
            ids.append(mid_int)
        for opt in template.get("options") or ():
            if isinstance(opt, Mapping) and opt.get("market_id") is not None:
                opt_mid = int(opt["market_id"])
                if opt_mid not in seen_leader_ids:
                    seen_leader_ids.add(opt_mid)
                    ids.append(opt_mid)
    return ids


def _prop_stem(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    # An unqualified number can be part of an entity's name or edition.
    text = re.sub(r"(?<=\d)\+", " or more ", text.casefold())
    words = " ".join(re.findall(r"\w+", text))
    stem = _DEADLINE.split(words, maxsplit=1)[0]
    match = _COUNT_PROP.search(stem) or _RUNG_PROP.search(stem)
    if not match:
        return None
    return f"{match['action']}:{match['measure']}"


def template_family_key(
    card: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> str | None:
    """Return an internal prop identity. Never put its text in a fault."""
    for field in ("prompt", "short", "name"):
        if key := _prop_stem(card.get(field)):
            return key
    if market_details:
        ids = set(_referenced_market_ids(card))
        if len(ids) == 1:
            detail = market_details.get(next(iter(ids)))
            if isinstance(detail, Mapping):
                return _prop_stem(detail.get("name"))
    return None


def required_template_families(
    later_steps: Sequence[Sequence[str | None]], used: set[str]
) -> set[str]:
    """Save a later step's last distinct options when the current step has a choice."""
    required: set[str] = set()
    for keys in later_steps:
        available = {key for key in keys if key and key not in used}
        if len(available) + keys.count(None) <= 5:
            required.update(available)
    return required
