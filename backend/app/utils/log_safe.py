"""A value fit for one log line.

A search, a cache key or an error's text goes into the log as it came. A reader can
type a line break, and a log line that ends early and starts again reads as two: the
second is whatever they wrote. With the breaks taken out, nothing in a logged value
can be read as a log line of its own.

In a module of its own, importing nothing, so that a route and the caches a route
calls can both use the one rule.
"""

from __future__ import annotations


def log_safe(value: object) -> str:
    """``value`` as text, on one line."""
    return str(value).replace("\r", "").replace("\n", "")
