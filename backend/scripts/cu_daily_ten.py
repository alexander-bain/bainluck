"""Pure selection guards for a private ten-card Discover replay."""

from collections import Counter
import re

_RANKS = (
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
)


def rank_label(label):
    m = re.fullmatch(r"(\d+)( or lower)?", label.strip())
    if m:
        n = int(m.group(1))
        if n < 1 or n > len(_RANKS):
            raise ValueError("unknown rank")
        return _RANKS[n - 1] + (m.group(2) or "")
    if not label.strip() or re.search(r"…|\.{3}| [A-Z]$|[-:/]$", label.strip()):
        raise ValueError("incomplete name")
    return label.strip()


def eligible(card):
    data = card["members"]
    if not data or any(x.get("protected") or not x.get("supported") for x in data):
        return False
    if card["form"] == "contrast" and (
        len(data) != 2
        or not any(x.get("familiar") is True for x in data)
        or not card.get("why", "").strip()
    ):
        return False
    if card["form"] in ("lineup", "field") and not (
        card.get("complete") or card.get("selection", "").strip()
    ):
        return False
    return True


def arrange(cards, count=10):
    """Prefer broad subjects, then vary topics. Fall back to local items last."""
    pool = [c for c in cards if eligible(c)]
    placed = []
    used = set()
    topics = Counter()
    while pool and len(placed) < count:

        def key(c):
            m = c["members"]
            local = any(
                x.get("geography") == "local"
                or x.get("district")
                or x.get("daily_city_weather")
                for x in m
            )
            value = sum(x["breadth"] + x.get("stakes", 0) / 2 for x in m) / len(m)
            value += int(any(x.get("familiar") for x in m))
            value += int(c["form"] in ("contrast", "field", "lineup"))
            value -= topics[c["topic"]] + 2 * int(
                bool(placed) and placed[-1]["topic"] == c["topic"]
            )
            return local, -value, c["key"]

        chosen = min(pool, key=key)
        placed.append(chosen)
        topics[chosen["topic"]] += 1
        used.update(x["id"] for x in chosen["members"])
        pool = [c for c in pool if all(x["id"] not in used for x in c["members"])]
    return placed
