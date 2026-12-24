"""Apply a private screen to a common singles pool before either side ranks it."""

from __future__ import annotations

import json
from pathlib import Path
import re
import unicodedata


def read_rules(path: Path):
    """Patterns are local data. Every clause in a row must match."""
    if (
        path.is_symlink()
        or path.resolve().is_relative_to(Path(__file__).resolve().parents[2])
        or not path.is_file()
        or path.stat().st_mode & 0o077
    ):
        raise ValueError("Need a private rules file outside the checkout")
    rules = json.loads(path.read_bytes())
    if (
        not isinstance(rules, list)
        or not rules
        or not all(
            isinstance(group, list)
            and group
            and all(isinstance(p, str) and p.strip() for p in group)
            for group in rules
        )
    ):
        raise ValueError("Missing rules for singles")
    try:
        return tuple(tuple(re.compile(p, re.I) for p in group) for group in rules)
    except re.error:
        raise ValueError("Invalid local rule") from None


def allowed(record: dict, rules) -> bool:
    if not isinstance(record.get("title"), str) or not record["title"].strip():
        return False
    parts = [
        record.get(k)
        for k in (
            "title",
            "topic",
            "subtopic",
            "league",
            "category",
            "subject",
            "series",
        )
    ]
    text = " ".join(str(x) for x in parts if isinstance(x, str) and x)
    text = re.sub(
        r"[\W_]+",
        " ",
        unicodedata.normalize("NFKC", text).casefold().replace("$", " dollar "),
    )
    return not any(all(p.search(text) for p in group) for group in rules)


def screened(doc: dict, rules) -> dict:
    """Leave history, comparisons and presentation candidates unchanged."""
    packet = doc["snapshot"]
    rows = [row for row in packet["markets"] if allowed(row, rules)]
    keys = {row["key"] for row in rows}
    return {
        **doc,
        "snapshot": {
            **packet,
            "markets": rows,
            **{
                k: [item for item in packet[k] if item in keys]
                for k in ("code", "daily")
            },
        },
    }
