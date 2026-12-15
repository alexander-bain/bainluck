"""Validate text shown in assigned reviews, local results and flag feedback."""

import re

from app.utils.daily_label_set import is_placeholder_card_text


def has_label_text(value: str) -> bool:
    """Ignore placeholder tokens and invisible separators, but keep numeric options."""
    if is_placeholder_card_text(value):
        return False
    return any(char.isalnum() for char in re.sub(r"<[^<>]*>", "", value))
