"""Rehearse the owner inbox with invented fields, contest names and prices.

Use the same verified entities and fact checks as snapshot mode. These fixtures
are private practice material and have no correspondence to live market IDs.
"""

from collections import defaultdict


def synthetic_markets(catalog: dict) -> list[dict]:
    events = {
        "awards": "Laurel Prize",
        "basketball": "Hoops Trophy",
        "football": "Gridiron Cup",
        "golf": "Invitational",
        "tennis": "Singles Open",
        "table_tennis": "Paddle Cup",
    }
    venues = (
        "Alder",
        "Birch",
        "Cedar",
        "Driftwood",
        "Elm",
        "Fern",
        "Grove",
        "Hazel",
        "Ivy",
        "Juniper",
        "Kestrel",
        "Linden",
        "Maple",
        "Northwood",
        "Oak",
        "Pine",
    )
    fields = defaultdict(list)
    for row in sorted(catalog.values(), key=lambda e: e["seed_id"]):
        if row["domain"] in events and row["kind"] == "person":
            fields[row["domain"]].append(row)
    markets = []
    for round_index, venue in enumerate(venues):
        for domain, event in events.items():
            entrants = fields[domain][3 * round_index : 3 * round_index + 3]
            if len(entrants) < 3:
                continue
            mid = 8_800_000 + len(markets)
            prices = ((0.47, 0.32, 0.21), (0.41, 0.37, 0.22), (0.51, 0.31, 0.18))[
                mid % 3
            ]
            markets.append(
                {
                    "id": mid,
                    "name": f"{venue} {event}",
                    "domain": domain,
                    "status": "open",
                    "mutually_exclusive": True,
                    "outcomes": [
                        {
                            "id": 10 * mid + i,
                            "seed_id": row["seed_id"],
                            "name": row["name"],
                            "probability": prices[i],
                        }
                        for i, row in enumerate(entrants)
                    ],
                }
            )
    return markets
