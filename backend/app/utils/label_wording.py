"""Validate text shown in assigned reviews, local results and flag feedback."""

from app.utils.daily_label_set import is_placeholder_card_text


def has_label_text(value: str) -> bool:
    """Ignore placeholder tokens and invisible separators, but keep numeric options."""
    return isinstance(value, str) and not is_placeholder_card_text(value)
