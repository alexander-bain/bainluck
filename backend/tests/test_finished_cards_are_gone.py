"""The 19 cards whose dates passed are not built, listed or served any more."""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from app.utils.container_machinery import (
    discover_machinery_candidate_paths,
    is_machinery_candidate_slug,
    serve_machinery_candidate_preview,
)
from app.utils.roundup_containers import (
    CONTAINERS_DATA_DIR,
    ROUNDUP_PRODUCERS,
    ensure_optional_roundup_candidates,
    serve_roundup,
)
from tests.finished_cards import FINISHED_CARDS_DIR

FINISHED = sorted(path.stem for path in FINISHED_CARDS_DIR.glob("*.json"))


def test_there_are_19_and_each_kept_example_is_the_card_it_is_named_for():
    assert len(FINISHED) == 19
    for path in FINISHED_CARDS_DIR.glob("*.json"):
        assert json.loads(path.read_text(encoding="utf-8"))["slug"] == path.stem


@pytest.mark.asyncio
@pytest.mark.parametrize("slug", FINISHED)
async def test_a_finished_card_is_gone_from_every_place_that_builds_cards(
    slug, monkeypatch
):
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "1")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "false")
    ensure_optional_roundup_candidates()
    assert slug not in ROUNDUP_PRODUCERS
    assert not (CONTAINERS_DATA_DIR / f"{slug}.json").exists()
    assert slug not in {path.stem for path in discover_machinery_candidate_paths()}
    assert is_machinery_candidate_slug(slug) is False
    assert await serve_machinery_candidate_preview(slug, []) is None
    with pytest.raises(HTTPException) as gone:
        await serve_roundup(slug, [])
    assert gone.value.status_code == 404


def test_no_card_that_is_left_names_a_finished_one():
    folders = (CONTAINERS_DATA_DIR, discover_machinery_candidate_paths()[0].parent)
    for path in (path for folder in folders for path in folder.glob("*.json")):
        stored = json.loads(path.read_text(encoding="utf-8"))
        links = {stored.get("parent_slug")}
        links |= {child.get("slug") for child in stored.get("children") or ()}
        assert not links & set(FINISHED), path.name
