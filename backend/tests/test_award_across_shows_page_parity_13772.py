"""#13772: a card that compares two shows prints each market page's own numbers.

Through the real database path of the card and the real route of the page, on the
test database of ``test_futures_verified_title_9387``.
"""

from __future__ import annotations

import json

from app.routes import paired_metrics
from app.services import paired_metric_register
from tests import test_futures_verified_title_9387 as rig
from tests.test_futures_verified_title_9387 import _route_io  # noqa: F401 (autouse)


async def test_each_column_prints_what_its_own_market_page_prints(
    monkeypatch, tmp_path
):
    """A full field that adds up to 104% is printed as shares of 100 in both places."""
    films = ("Film A", "Film B", "Film C")

    def winner_market(mid, prices):
        rows = [
            rig._outcome(mid * 10 + i, film, price, rig.KALSHI_AT)
            for i, (film, price) in enumerate(zip(films, prices))
        ]
        market = rig._market(mid, "kalshi", f"KXAWARD{mid}-27", "Award winner", rows)
        market.market_type = "field"
        return market

    show, oscars = winner_market(7200001, (0.5, 0.3, 0.24)), winner_market(
        7200002, (0.6, 0.3, 0.14)
    )
    registry = tmp_path / "sets.json"
    registry.write_text(
        json.dumps(
            {
                "sets": {
                    "older": {
                        "stage_2_market": {"id": oscars.id},
                        "entries": [
                            {
                                "subject": film,
                                "stage_2_outcome": film,
                                "stage_2_market_id": oscars.id,
                            }
                            for film in films
                        ],
                    },
                    "shows": {
                        "entries_from": "older",
                        "compares_shows": True,
                        "title": "Two shows",
                        "stage_1_market": {"id": show.id},
                        "stage_2_market": {"id": oscars.id},
                        "market_links": [
                            {"id": oscars.id, "label": "Oscars"},
                            {"id": show.id, "label": "The other show"},
                        ],
                    },
                }
            }
        )
    )
    monkeypatch.setattr(paired_metric_register, "PAIRED_METRIC_REGISTER_PATH", registry)

    pages = {
        m.id: (await rig.detail(m.id, [show, oscars], "source"))[0]
        for m in (show, oscars)
    }
    with rig._at():
        card = (
            await paired_metrics.list_paired_metrics(
                ceremony=None, set_id="shows", db=rig._DB([show, oscars])
            )
        )["sets"][0]
    assert [e["subject"] for e in card["entries"]] == list(films)
    for entry in card["entries"]:
        for stage, market in (("stage_1", show), ("stage_2", oscars)):
            row = rig.by_name(pages[market.id], entry["subject"])
            assert entry[f"{stage}_probability"] == row["probability"]
            assert entry[f"{stage}_rendered_percent"] == row["rendered_percent"]
    assert sum(e["stage_1_rendered_percent"] for e in card["entries"]) == 100
