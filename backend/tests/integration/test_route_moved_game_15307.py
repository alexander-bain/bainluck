"""#15307 through the real app: ``GET /api/events/{id}/moved``.

SHIP: an old link to a game that was merged into another row opens that game.
The rule itself runs against a real Postgres in
``test_dangling_duplicate_tag_8308_pg.py``; this pins the address, its two
answers, and that no other ``/api/events`` route shadows it.
"""

import pytest

from app.routes import moved_games


@pytest.fixture
def moved(monkeypatch):
    asked = []

    async def lookup(db, event_id):
        asked.append(event_id)
        return {15316409: 15318575}.get(event_id)

    monkeypatch.setattr(moved_games, "moved_game_id", lookup)
    return asked


async def test_a_merged_game_names_where_it_went(client, moved):
    response = await client.get("/api/events/15316409/moved")
    assert response.status_code == 200
    assert response.json() == {"event_id": 15316409, "moved_to": 15318575}
    assert "max-age" in response.headers["cache-control"]
    assert moved == [15316409]


async def test_an_id_no_merge_recorded_is_not_sent_anywhere(client, moved):
    response = await client.get("/api/events/99999999/moved")
    assert response.status_code == 404
    assert "moved_to" not in response.json()


@pytest.mark.parametrize("bad", ["0", "-3", "4294967296", "orioles"])
async def test_a_segment_that_cannot_be_a_game_asks_nothing(client, moved, bad):
    assert (await client.get(f"/api/events/{bad}/moved")).status_code == 422
    assert moved == []


async def test_with_nothing_on_record_the_real_lookup_says_so(client, mock_db):
    """The wiring to the database, on a session whose every read is empty."""
    response = await client.get("/api/events/15316409/moved")
    assert response.status_code == 404
