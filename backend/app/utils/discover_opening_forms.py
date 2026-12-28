"""Visual form limit shared by opening selection and final page repair."""

from collections.abc import Mapping
from typing import Any

OPENING_MIX_MAX_PER_FORM = 2


def card_visual_form_id(item: Mapping[str, Any]) -> str | None:
    """Return the visual ``machinery_card.form_id`` of a Discover item, if any."""
    if not isinstance(item, Mapping):
        return None
    data = item.get("data")
    if not isinstance(data, Mapping):
        return None
    roundup = data.get("roundup")
    if not isinstance(roundup, Mapping):
        return None
    machinery_card = roundup.get("machinery_card")
    if not isinstance(machinery_card, Mapping):
        return None
    form_id = machinery_card.get("form_id")
    if isinstance(form_id, str):
        cleaned = form_id.strip()
        return cleaned or None
    return None
