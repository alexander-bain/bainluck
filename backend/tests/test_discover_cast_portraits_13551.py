"""Guard the identity of the four actors on Discover cards and cast rows."""

import pytest

from app.utils.container_machinery import SubjectArtResolver
from app.utils.discover_image_policy import resolve_discover_market_image


@pytest.mark.parametrize(
    ("name", "person_id", "image"),
    [
        ("Penélope Cruz", 955, "n5SFgmvJSENQt8poE4qYacUnKOi.jpg"),
        ("Penelope Cruz", 955, "n5SFgmvJSENQt8poE4qYacUnKOi.jpg"),
        ("John Leguizamo", 5723, "kwYCdxTlDh9zauUCg4mp2XTCQTw.jpg"),
        ("Sam Rockwell", 6807, "afYhNpLwpa65Yy0Q0g00FNFhzx5.jpg"),
        ("Samantha Morton", 2206, "kHSfnDFbfeKah823y0Gr14lbt31.jpg"),
    ],
)
def test_actor_portrait_requires_the_whole_name(name, person_id, image):
    resolver = SubjectArtResolver()
    url = f"https://image.tmdb.org/t/p/w185/{image}"
    for actor in (name, f"{name} as the Judge?"):
        art = resolver.resolve(actor, allow_team_lookup=False)
        assert art["kind"] == "person"
        assert art["url"] == url

    card = resolve_discover_market_image(name=f"Will {name} become a judge?")
    assert card["image_url"] == url
    assert card["image_presentation"] == "portrait"
    assert card["image_credit"] == "TMDB"
    assert card["image_source_page"] == f"https://www.themoviedb.org/person/{person_id}"

    for other in (f"Morgan {name}", f"{name}-Lane", f"{name} Jr."):
        assert resolver.resolve(other, allow_team_lookup=False)["url"] != url
        for cached in (None, url):
            result = resolve_discover_market_image(
                name=f"Will {other} become a judge?", image_url=cached
            )
            assert result["image_url"] is None
            assert not result.get("image_credit")
            assert not result.get("image_source_page")
