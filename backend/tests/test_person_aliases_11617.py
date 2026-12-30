"""#11617: reviewed initials name one person, and nothing else does."""

from dataclasses import replace

import pytest

from app.config.person_aliases import (
    REVIEWED_PERSON_ALIASES,
    resolve_reviewed_person_alias,
)

REVIEWED = REVIEWED_PERSON_ALIASES[0]


@pytest.mark.parametrize("query", ["SGA", "sga", "Sga", "  SGA  "])
def test_the_initials_name_the_athlete_the_rosters_already_hold(query):
    person = resolve_reviewed_person_alias(query)
    assert person is not None
    assert (person.canonical_name, person.provider, person.provider_id) == (
        "Shai Gilgeous-Alexander",
        "espn",
        "4278073",
    )
    assert person.sport_key == "basketball_nba"


@pytest.mark.parametrize(
    "query",
    [
        "",
        "SG",
        "SGAR",
        # The letters inside a longer word.
        "Damsgaard",
        "Chhattisgarh",
        "S.G.A.",
        "SGA MVP",
        "Will SGA win MVP",
        "NBA SGA",
        "Shai Gilgeous-Alexander",
        "ai",
        "ipo",
        "weather",
    ],
)
def test_nothing_else_is_read_as_a_person(query):
    assert resolve_reviewed_person_alias(query) is None


@pytest.mark.parametrize("kind", ["team", "competition", "event_concept", "market"])
def test_an_asked_for_kind_that_is_not_a_person_gets_no_person(kind):
    assert resolve_reviewed_person_alias("SGA", kind=kind) is None


def test_another_sports_filter_gets_no_person():
    assert resolve_reviewed_person_alias("SGA", sport_key="football_nfl") is None
    assert resolve_reviewed_person_alias(
        "SGA", kind="person", sport_key="basketball_nba"
    )


def test_two_people_with_the_same_initials_are_not_chosen_between():
    other = replace(REVIEWED, canonical_name="Sana Gale Alder", provider_id="other")
    for records in [(REVIEWED, other), (other, REVIEWED)]:
        assert resolve_reviewed_person_alias("SGA", aliases=records) is None


def test_the_same_initials_in_two_sports_need_the_sport():
    other = replace(REVIEWED, sport_key="football_nfl", provider_id="other")
    records = (REVIEWED, other)
    assert resolve_reviewed_person_alias("SGA", aliases=records) is None
    assert (
        resolve_reviewed_person_alias(
            "SGA", sport_key="basketball_nba", aliases=records
        )
        == REVIEWED
    )


def test_a_repeated_entry_is_not_a_second_person():
    records = (REVIEWED, REVIEWED)
    assert resolve_reviewed_person_alias("SGA", aliases=records) == REVIEWED


def test_two_names_for_one_provider_id_are_refused():
    records = (REVIEWED, replace(REVIEWED, canonical_name="Another Spelling"))
    assert resolve_reviewed_person_alias("SGA", aliases=records) is None


@pytest.mark.parametrize(
    "field",
    ["canonical_name", "sport_key", "provider", "provider_id", "evidence_url"],
)
def test_a_half_written_rival_refuses_the_set(field):
    records = (REVIEWED, replace(REVIEWED, **{field: ""}))
    assert resolve_reviewed_person_alias("SGA", aliases=records) is None
    assert (
        resolve_reviewed_person_alias(
            "SGA", sport_key="basketball_nba", aliases=records
        )
        is None
    )
