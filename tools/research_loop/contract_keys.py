"""Venue-scoped identities for exclusion only, never for assigning a grade."""

from __future__ import annotations


def contract_keys(source, external) -> list[tuple[str, str]]:
    """Keep the warehouse spelling and index the Kalshi leg by ticker too.

    The left side is the event, not the market. Two outcomes in an event
    must not match via their prefix. Colons at other venues remain opaque.
    """
    if not source or not external:
        return []
    venue = str(source)
    key = str(external)
    # Predecessor verification needs the original spelling first.
    keys = [(venue, key)]
    if venue.casefold() == "kalshi":
        if venue != "kalshi":
            keys.append(("kalshi", key))
        event, _, ticker = key.partition(":")
        if event.strip() and ticker.strip() and ":" not in ticker:
            keys.append(("kalshi", ticker))
    return keys


def comparison_keys(source, external):
    """Hash candidates separately downstream so historical pins stay valid."""
    return tuple(f"fun:{v}:{k}" for v, k in contract_keys(source, external))


def shown_keys(key):
    parts = key.split(":", 2)
    if len(parts) == 3 and parts[0] == "fun" and parts[1].casefold() == "kalshi":
        return {key, *comparison_keys(*parts[1:])}
    return {key}
