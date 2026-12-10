"""The nine identity ties reviewed for Cincinnati search in #13756.

Entity.entity_metadata["city_tie"] holds the city's Wikidata ID and name, the
connection, the source URL, and the date the connection was checked.
"""

import json
from functools import lru_cache
from pathlib import Path

CITY_TIE_KEY = "city_tie"
CINCINNATI_CITY_ID = "Q43196"
CINCINNATI_TIES_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "cu_cincinnati_city_ties.json"
)


@lru_cache(maxsize=1)
def reviewed_cincinnati_ties() -> dict[str, dict]:
    """Read the reviewed ties used by the local loader and the search slice."""
    document = json.loads(CINCINNATI_TIES_PATH.read_bytes())
    return {
        item_id: {
            "kind": entry["kind"],
            CITY_TIE_KEY: {
                "city_id": CINCINNATI_CITY_ID,
                "city": "Cincinnati",
                "connection": entry["connection"],
                "source": f"https://www.wikidata.org/wiki/{item_id}",
                "as_of": document["as_of"],
            },
        }
        for item_id, entry in document["entities"].items()
    }
