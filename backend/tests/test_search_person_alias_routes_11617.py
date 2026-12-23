"""#11617: typing a person's reviewed initials asks both search routes for the person.

The routes run for real over a database that records every statement and its
bound values, so what is measured is what each route asks for. The clock is fixed,
so two runs of one search bind the same values.
"""

import re
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import person_aliases
from app.routes import events as ev
from tests.test_search_club_short_forms_9834 import (
    _recording_db,
    _search,
    _tables_asked_for,
)

FULL_NAME = "Shai Gilgeous-Alexander"


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        fixed = datetime(2020, 6, 1, 12, tzinfo=UTC)
        return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def fixed_inputs(monkeypatch):
    monkeypatch.setattr(ev, "datetime", FixedDatetime)
    monkeypatch.setattr(
        ev,
        "time",
        SimpleNamespace(monotonic=lambda: 1000.0, perf_counter=lambda: 1000.0),
    )
    monkeypatch.setattr(ev, "_record_search_query", MagicMock())


async def call(route: str, query: str) -> tuple[dict, list]:
    """One search on one route: its answer, and every statement it sent."""
    seen: list = []
    # A cold roster index each time, so every run pays for the same reads.
    with patch.object(ev, "_roster_index_expires_at", 0):
        if route == "search":
            return await _search(query, seen), seen
        redis = MagicMock()
        redis.get.return_value = None
        request = MagicMock()
        request.headers = {}
        with (
            patch("app.tasks.redis_state.get_redis_client", return_value=redis),
            patch.object(ev, "_record_trending", MagicMock()),
        ):
            body = await ev.typeahead_search(
                q=query,
                debug_evidence=False,
                debug_timing=False,
                db=_recording_db(seen),
                request=request,
            )
        return body, seen


def _is_the_typed_initials(value: str) -> bool:
    return re.search(r"(?<![a-z])sga(?![a-z])", value.lower()) is not None


def _teams_and_games(seen) -> list:
    """Every statement but the markets rail and the dropdown's spelling guess.

    That guess runs only when nothing at all was found, as in this empty database,
    and reads the typed text on purpose (the note beside it in `typeahead_search`).
    """
    return [
        (sql, values)
        for sql, values in seen
        if "futures_markets" not in sql and "word_similarity" not in sql
    ]


@pytest.mark.parametrize("route", ["search", "typeahead"])
async def test_the_initials_ask_for_the_same_team_games_and_markets(route):
    body, seen = await call(route, "SGA")
    _, full_name = await call(route, FULL_NAME)

    assert body["query"] == "SGA", "what the reader typed is echoed as typed"
    assert _tables_asked_for(seen, "shai") == {"teams", "events", "futures"}
    assert len(seen) == len(full_name), "the initials add no read of their own"
    assert _teams_and_games(seen) == _teams_and_games(full_name)
    # The markets rail asks for everything the full name asks for, and the typed
    # initials beside it. The dropdown's last order key (`word:*`) reads the typed
    # text on purpose (the T2-3 note beside it); it orders rows and finds none.
    for (sql, with_initials), (_, by_name) in zip(seen, full_name):
        if "futures_markets" not in sql:
            continue
        assert all(v.endswith(":*") for v in set(by_name) - set(with_initials))
        assert all(_is_the_typed_initials(v) for v in set(with_initials) - set(by_name))


@pytest.mark.parametrize("route", ["search", "typeahead"])
async def test_a_market_titled_with_the_initials_is_still_asked_for(route):
    _, seen = await call(route, "SGA")
    assert any(
        "%sga%" in values and any("[:alnum:]" in v for v in values)
        for sql, values in seen
        if "futures_markets" in sql
    )


@pytest.mark.parametrize(
    ("title", "found"),
    [
        ("SGA regulatory decision", True),
        ("Will SGA win MVP?", True),
        ("Highest scorer: SGA", True),
        ("Torben Damsgaard: Goals", False),
        ("Chhattisgarh election winner?", False),
    ],
)
def test_the_initials_match_a_title_only_as_a_word(title, found):
    alias = person_aliases.REVIEWED_PERSON_ALIASES[0]
    (arm,) = ev._person_alias_literal_futures_arms("SGA", alias)
    (pattern,) = [v for v in arm.compile().params.values() if "[:alnum:]" in str(v)]
    python_pattern = pattern.replace("[^[:alnum:]]", "[^0-9A-Za-z]")
    assert bool(re.search(python_pattern, title, re.IGNORECASE)) is found


def test_no_alias_adds_no_arm():
    assert ev._person_alias_literal_futures_arms("SGA", None) == []


async def test_another_sports_filter_is_not_read_as_the_person():
    seen: list = []
    rc = MagicMock()
    rc.get.return_value = None
    with (
        patch("app.tasks.redis_state.get_redis_client", return_value=rc),
        patch(
            "app.routes.events._load_gei_percentiles", new=AsyncMock(return_value={})
        ),
        patch("app.routes.events._build_team_lookup", new=AsyncMock(return_value={})),
        patch(
            "app.routes.events.folded_probability_sources_batch",
            new=AsyncMock(return_value={}),
        ),
        patch("app.routes.events._record_trending", new=MagicMock()),
    ):
        await ev.search_events(
            request=MagicMock(),
            response=MagicMock(),
            q="SGA",
            db=_recording_db(seen),
            sport="football_nfl",
            tags=None,
            page=1,
            per_page=25,
            days_back=30,
            include_upcoming=True,
            debug_timing=False,
            current_user=None,
        )
    assert not _tables_asked_for(seen, "shai")
    assert _tables_asked_for(seen, "sga")


@pytest.mark.parametrize("route", ["search", "typeahead"])
async def test_two_people_with_the_initials_are_not_chosen_between(route, monkeypatch):
    first = person_aliases.REVIEWED_PERSON_ALIASES[0]
    monkeypatch.setattr(
        person_aliases,
        "REVIEWED_PERSON_ALIASES",
        (first, replace(first, provider_id="different-person")),
    )
    body, seen = await call(route, "SGA")
    assert body["query"] == "SGA"
    assert not _tables_asked_for(seen, "shai")
    assert _tables_asked_for(seen, "sga")


@pytest.mark.parametrize("route", ["search", "typeahead"])
@pytest.mark.parametrize(
    "query",
    [
        "Harlow",
        "Harlowton Branch",
        "ai",
        "ipo",
        "weather",
        "man utd",
        "SG",
        "SGAR",
        "SGA MVP",
    ],
)
async def test_every_other_search_sends_exactly_what_it_sent_before(
    route, query, monkeypatch
):
    body, seen = await call(route, query)
    monkeypatch.setattr(person_aliases, "REVIEWED_PERSON_ALIASES", ())
    control_body, control_seen = await call(route, query)
    assert body == control_body
    assert seen == control_seen
