"""Person names and recycled images on Discover. No remote image reads."""

import pytest

from app.utils import discover_image_policy as policy


@pytest.fixture
def portraits(tmp_path, monkeypatch):
    import json

    path = tmp_path / "art.json"
    entries = []
    for i, name in enumerate(
        [
            "Jamie Hale",
            "Eli Park",
            "Jo Şen",
            "JoAnne Lake",
            "De'Anna May",
            "Will Lake",
            "Téo Bell Jr.",
        ]
    ):
        entries.append(
            {
                "entity_key": f"person-{i}",
                "kind": "person",
                "presentation": "portrait",
                "url": f"https://images.example.test/{i}.jpg",
                "aliases": [name],
                "verified_subject": name,
                "credit": "Example",
                "source_page": f"https://example.test/{i}",
            }
        )
    path.write_text(
        json.dumps({"entries": entries, "allowed_hosts": ["images.example.test"]})
    )
    monkeypatch.setattr(policy, "_REGISTER_CACHE", [])
    monkeypatch.setattr(policy, "_REGISTER_PATH", path)
    return {e["verified_subject"]: e["url"] for e in entries}


def picture(name, **extra):
    return policy.sanitize_discover_feed_item(
        {"type": "futures", "data": {"name": name, **extra}}
    )["data"]


@pytest.mark.parametrize(
    "subject",
    [
        "Jamie Hale Jr.",
        "Jamie Hale Senior",
        "Jamie Hale III",
        "Jane Jamie Hale",
        "Jamie Hale-Lee",
        "Jo Şen Jr.",
        "De'Anna May Jr.",
        "JoAnne Lake Jr.",
        "Jamie Haleford",
        "Jami Hale",
        "Jamie Hale Sr.",
        "Jamie Hale IV",
    ],
)
def test_near_name_cannot_borrow_a_portrait(portraits, subject):
    result = picture(f"Will {subject} win an award?")
    assert result["image_url"] is None
    assert result["image_monogram"]["label"] == subject


def test_unparsed_family_suffix_and_cached_credit(portraits):
    for title in ("Jamie Hale Jr. for governor?", "Will Jamie Hale Jr. win an award?"):
        result = picture(
            title,
            image_url=portraits["Jamie Hale"],
            image_credit="Stale",
            image_source_page="https://example.test/old",
            image_width=320,
            image_height=500,
        )
        assert result["image_url"] is None
        assert "image_credit" not in result and "image_source_page" not in result
        assert result["image_width"] is result["image_height"] is None


def test_named_person_beats_an_opponent_and_cached_leader(portraits):
    title = "Will Eli Park beat Jamie Hale?"
    result = picture(
        title, top_outcomes=[{"name": "Jamie Hale"}], image_url=portraits["Jamie Hale"]
    )
    assert result["image_url"] == portraits["Eli Park"]
    assert result["image_credit"] == "Example"
    assert result["image_source_page"] == "https://example.test/1"
    unknown = picture(
        "Will Ellis Park beat Jamie Hale?", top_outcomes=[{"name": "Jamie Hale"}]
    )
    assert unknown["image_url"] is None


def test_exact_alias_including_suffix_still_works(portraits):
    for name, url in portraits.items():
        assert picture(f"Will {name} win an award?")["image_url"] == url
    assert (
        picture("Will Teo Bell Jr. win an award?")["image_url"]
        == portraits["Téo Bell Jr."]
    )
    assert picture("Will Téo Bell win an award?")["image_url"] is None


def test_person_leader_keeps_a_matching_portrait(portraits):
    result = picture(
        "Next CEO of Example Holdings?",
        top_outcomes=[{"name": "Jamie Hale"}, {"name": "Eli Park"}],
        image_url=portraits["Eli Park"],
    )
    assert result["image_url"] == portraits["Jamie Hale"]
    assert picture(**result)["image_url"] == portraits["Jamie Hale"]


def test_suffix_protects_identity_but_does_not_replace_surname_initial(portraits):
    result = picture("Will Jamie Hale Jr. win best actor?")
    assert result["image_monogram"]["label"] == "Jamie Hale Jr."
    assert result["image_monogram"]["initials"] == "JH"


@pytest.mark.parametrize(
    "other",
    [
        "Morgan Jamie Hale",
        "Jamie Hale jr.",
        "Jamie Hale-Lee",
        "Jamie Hale III",
        "Ana De'Anna May",
        "Lea Téo Bell Jr.",
    ],
)
@pytest.mark.parametrize(
    "predicate", ["become a judge", "direct a film", "receive a nomination"]
)
def test_unfamiliar_predicate_does_not_license_a_partial_name(
    portraits, other, predicate
):
    title = f"Will {other} {predicate}?"
    assert picture(title)["image_url"] is None
    shorter = next(name for name in portraits if name in other)
    cached = picture(
        title,
        image_url=portraits[shorter],
        image_credit="Old credit",
        image_source_page="https://example.test/old",
        image_width=200,
        image_height=300,
    )
    assert cached["image_url"] is None
    assert "image_credit" not in cached and "image_source_page" not in cached
    assert cached["image_width"] is cached["image_height"] is None
    assert picture(**cached)["image_url"] is None


def test_preserve_full_name_after_will_even_when_verb_changes(portraits):
    for name, url in portraits.items():
        assert picture(f"Will {name} become a judge?")["image_url"] == url
    assert (
        picture("Will Morgan Jamie Hale become a judge?")["image_monogram"]["label"]
        == "Morgan Jamie Hale"
    )
    assert (
        picture("Will Teo Bell Jr. direct a film?")["image_url"]
        == portraits["Téo Bell Jr."]
    )


def test_partial_leader_match_cannot_override_a_longer_name(portraits):
    title = "Will Morgan Jamie Hale become the next CEO of Example Holdings?"
    result = picture(
        title,
        image_url=portraits["Jamie Hale"],
        top_outcomes=[{"name": "Jamie Hale"}],
    )
    assert result["image_url"] is None
    assert result["image_monogram"]["label"] == "Morgan Jamie Hale"
    assert result["image_monogram"]["initials"] == "MH"


def test_subject_with_no_person_match_keeps_its_original_kind(portraits):
    title = "Will Plum Lane Airport become a hub?"
    assert policy.classify_market_visual_subject(title).kind == "topic"
    assert (
        policy.classify_market_visual_subject("Will Example Holdings IPO?").kind
        == "organization"
    )


@pytest.mark.parametrize("ending", ["'s", "’s"])
def test_possessive_keeps_the_full_owner_name(portraits, ending):
    for name, url in portraits.items():
        title = f"Will {name}{ending} next film win?"
        card = picture(title)
        assert card["image_url"] == url
        assert picture(**card)["image_url"] == url
        assert picture(title, image_url=portraits["Eli Park"])["image_url"] == url

    for other in (
        "Morgan Jamie Hale",
        "Jamie Hale West",
        "Jamie Hale Jr.",
        "Jamie Hale jr.",
    ):
        title = f"Will {other}{ending} next film win?"
        assert picture(title)["image_url"] is None
        cached = picture(title, image_url=portraits["Jamie Hale"], image_credit="Old")
        assert cached["image_url"] is None
        assert "image_credit" not in cached
        assert cached["image_monogram"]["label"] == other


def test_registered_business_keeps_its_own_possessive(portraits, monkeypatch):
    registry = policy._load_verified_register()
    logo = "https://images.example.test/logo.png"
    business = dict(
        registry["jamie hale"], kind="organization", presentation="logo", url=logo
    )
    monkeypatch.setitem(registry, "jamie hale s", business)
    title = "Will Jamie Hale’s open a second store?"
    assert policy.classify_market_visual_subject(title).kind == "organization"
    assert picture(title)["image_url"] == logo
    assert picture(title, image_url=portraits["Jamie Hale"])["image_url"] == logo
