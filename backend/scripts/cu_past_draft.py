"""Make a private, copy-only Daily ballot with a separate answer key.
Callers supply only screened, completed past days. Never reads a schedule.
"""

from random import Random
from datetime import date

STEPS = ("easy", "medium", "hard")


def visible(card):
    out = {
        k: card[k]
        for k in ("kind", "prompt", "context", "roastHigh", "roastLow")
        if k in card
    }
    if "options" in card:
        out["options"] = [row["label"] for row in card["options"]]
    return out


def blind(days, *, before: date, seed: int):
    """Shuffle cards and sets independently. Withhold any incomplete set."""
    rng = Random(seed)
    keys = {}
    cards = []
    sets = []
    held = []
    for day in sorted(days):
        if date.fromisoformat(day) >= before:
            raise ValueError("past days only")
        baseline, challenge = days[day]
        sides = [[], []]
        for step in STEPS:
            groups = [s["step_cards"][step] for s in (baseline, challenge)]
            if any(len(g) != 5 for g in groups):
                raise ValueError("invalid step")
            for pos, (a, b) in enumerate(zip(*groups, strict=True), 1):
                identity = f"{day}-{step}-{pos}"
                if a.get("held") or b.get("held"):
                    held.append(identity)
                    continue
                pair = [visible(a), visible(b)]
                for i, item in enumerate(pair):
                    sides[i].append(item)
                cards.append((identity, pair))
        if len(sides[0]) == 15:
            sets.append((day, sides))

    def shuffle(items, prefix):
        rng.shuffle(items)
        packets = []
        for i, (ref, pair) in enumerate(items, 1):
            code = f"{prefix}{i:03d}"
            flip = rng.randrange(2)
            keys[code] = {"reference": ref, "draft": "AB"[1 - flip]}
            packets.append(
                {
                    "id": code,
                    "A": pair[flip],
                    "B": pair[1 - flip],
                    "choice": None,
                    "reason": None,
                }
            )
        return packets

    return {"cards": shuffle(cards, "C"), "editions": shuffle(sets, "E")}, {
        "pairs": keys,
        "held": held,
    }
