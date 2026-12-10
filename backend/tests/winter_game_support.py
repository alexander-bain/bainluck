"""Fixtures and surface assertions for the dated game previews."""

from datetime import datetime, timezone

import pytest

from app.utils import container_machinery as machinery
from app.utils.roundup_containers import (
    RoundupMembers,
    compose_roundup_container,
    compose_roundup_feed_item,
)

NFL = "americanfootball_nfl"
NBA = "basketball_nba"


def freeze(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            frozen = instant.astimezone(tz or timezone.utc)
            return frozen if tz is not None else frozen.replace(tzinfo=None)

    monkeypatch.setattr(machinery, "datetime", Clock)


def definition(schedule_group: str) -> dict:
    slug = f"machinery-{schedule_group}"
    files = {path.stem: path for path in machinery.discover_machinery_candidate_paths()}
    assert slug in files, f"Missing candidate {slug}"
    return machinery.load_machinery_definition(files[slug])


def snapshot(games: list[dict]) -> dict:
    return {"events": games, "markets": [], "paired_sets": {}, "market_histories": {}}


def check_surfaces(defn: dict, built, ids: list[int]) -> dict:
    assert isinstance(built, RoundupMembers), built
    producer = machinery.build_container_machinery_producer(defn)
    page = compose_roundup_container(producer, built)
    feed = compose_roundup_feed_item(producer, built)
    assert feed is not None
    assert [member["id"] for member in page["sections"][0]["members"]] == ids
    assert [row["event_id"] for row in feed["data"]["roundup"]["rows"]] == ids[:3]
    return feed
