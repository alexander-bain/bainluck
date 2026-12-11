import pytest

from audit_entity_link_recovery import (
    index_cities,
    index_names,
    propose,
    resolve_weather_city,
)


def _place(state, country, station, code):
    return {
        "kind": "place",
        "label": "Port Quill",
        "facts": {
            "type": [{"id": "Q515", "label": "city"}],
            "in_state": {"label": state},
            "country": [{"label": country}],
            "weather_stations": [station],
            "provider_location_codes": {"fixture-venue": [code]},
        },
    }


@pytest.fixture
def places():
    return {
        "Q10": _place("Morrow Vale", "Eastmark", "PQ-E", "P100"),
        "Q20": _place("Juniper Reach", "Westmere", "PQ-W", "P200"),
    }


@pytest.mark.parametrize(
    ("market", "answer"),
    [
        ({"name": "Rain in Port Quill in December?"}, None),
        ({"name": "Rain in Port Quill, Morrow Vale, in December?"}, "Q10"),
        ({"name": "Rain in Port Quill in December?", "country": "Westmere"}, "Q20"),
        ({"name": "Rain in Port Quill in December?", "station": "PQ-E"}, "Q10"),
        (
            {
                "name": "Rain in Port Quill in December?",
                "source": "fixture-venue",
                "location_code": "P200",
            },
            "Q20",
        ),
        (
            {
                "name": "Rain in Port Quill in December?",
                "source": "another-venue",
                "location_code": "P200",
            },
            None,
        ),
        (
            {
                "name": "Rain in Port Quill, Morrow Vale, in December?",
                "country": "Westmere",
            },
            None,
        ),
    ],
)
def test_namesakes_require_location_evidence(places, market, answer):
    assert resolve_weather_city(market, index_cities(places)) == answer


def test_two_settlements_can_be_known_via_seed_place_facts(places):
    indexed = index_cities(
        {
            "Q10": places["Q10"],
            "Q99": {
                "kind": "person",
                "label": "Mara Quill",
                "facts": {
                    "birthplace_city": {"id": "Q20", "label": "Port Quill"},
                    "birthplace_state": {"label": "Juniper Reach"},
                },
            },
        }
    )
    assert indexed.aliases["port quill"] == {"Q10", "Q20"}
    assert (
        resolve_weather_city({"name": "Rain in Port Quill in December?"}, indexed)
        is None
    )
    assert (
        resolve_weather_city(
            {"name": "Rain in Port Quill, Juniper Reach, in December?"}, indexed
        )
        is None
    )


def test_namesake_guard_applies_before_weather_family_fallback(places):
    finding = {"rule": {"surface": "Port Quill", "wikidata_id": "Q10"}}
    market = {"name": "Rain in Port Quill in December?", "category": "weather"}
    families = {("weather", ("rain", "in", "port", "quill")): {"correct": {1}}}
    assert propose(finding, 2, market, families, index_names(places, [])) is None
    assert propose(
        finding, 2, market, families, index_names({"Q10": places["Q10"]}, [])
    ) == (
        "Q10",
        "family",
    )
