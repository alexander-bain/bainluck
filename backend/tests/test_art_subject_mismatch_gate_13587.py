"""Tests for #13587: portrait/subject mismatch gate in container machinery."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils.container_machinery import (
    SubjectArtResolver,
    art_subject_mismatch_reason,
    discover_machinery_candidate_paths,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.discover_fun_tags import clear_fun_markets_cache
from app.utils.discover_image_policy import resolve_discover_market_image

NOW = datetime(2026, 11, 23, 18, 0, tzinfo=timezone.utc)


def test_resolver_matches_cast_actor_prefix_only_when_actor_is_verified() -> None:
    resolver = SubjectArtResolver()
    benedict = resolver.resolve("Benedict Cumberbatch as Doctor Strange?", allow_team_lookup=False)
    assert benedict["kind"] == "person"
    assert "Benedict Cumberbatch TMDB portrait" in str(benedict.get("detail") or "")
    assert str(benedict.get("url") or "").startswith("https://image.tmdb.org/")

    jackman = resolver.resolve("Hugh Jackman as Wolverine?", allow_team_lookup=False)
    assert jackman["url"] == "https://image.tmdb.org/t/p/w185/4Xujtewxqt6aU0Y81tsS9gkjizk.jpg"
    assert jackman["url"] and jackman["url"] != benedict["url"]
    assert jackman["kind"] == "person"
    assert "Hugh Jackman" in jackman["detail"]
    relative = resolver.resolve("Hugh Jackman Jr. as Wolverine?", allow_team_lookup=False)
    assert relative["url"] is None
    assert relative["kind"] == "monogram"
    assert "Cumberbatch" not in str(jackman.get("detail") or "")


def test_art_subject_mismatch_gate_allows_artist_work_and_stage_names_but_blocks_wrong_face() -> None:
    resolver = SubjectArtResolver()
    benedict = resolver.resolve("Benedict Cumberbatch", allow_team_lookup=False)
    assert art_subject_mismatch_reason(
        ["Hugh Jackman as Wolverine?"], benedict, resolver=resolver
    )

    mariah = resolver.resolve("Mariah Carey", allow_team_lookup=False)
    assert (
        art_subject_mismatch_reason(
            ["Rank 1 to 2", '"All I Want for Christmas Is You" in the Hot 100\'s top 2 on Dec 19'],
            mariah,
            resolver=resolver,
        )
        is None
    )

    kevin = resolver.resolve("Kevin Parker", allow_team_lookup=False)
    assert art_subject_mismatch_reason(["Tame Impala"], kevin, resolver=resolver) is None

    joe = resolver.resolve("Joe Keery", allow_team_lookup=False)
    assert (
        art_subject_mismatch_reason(["End of Beginning – Djo"], joe, resolver=resolver)
        is None
    )

    haaland = resolver.resolve("Erling Braut Haaland", allow_team_lookup=False)
    assert (
        art_subject_mismatch_reason(["Erling Braut Haaland"], haaland, resolver=resolver)
        is None
    )


@pytest.mark.asyncio
async def test_cast_delayed_cancelled_never_shows_cumberbatch_on_hugh_jackman_row() -> None:
    clear_fun_markets_cache()
    paths_by_slug = {p.stem: p for p in discover_machinery_candidate_paths()}
    defn = load_machinery_definition(paths_by_slug["machinery-cast-delayed-cancelled"])
    markets = [
        {
            "id": 109214,
            "name": "Avengers: Doomsday: Cast",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 90000.0,
            "outcomes": [
                {"id": 10921401, "name": "Hugh Jackman as Wolverine?", "probability": 0.94},
                {"id": 10921402, "name": "Benedict Cumberbatch as Doctor Strange?", "probability": 0.60},
            ],
        },
        {
            "id": 59172754,
            "name": "Dune vs Avengers: Highest Rotten Tomatoes Score",
            "status": "open",
            "source": "polymarket",
            "llm_sport_category": "entertainment",
            "volume": 80000.0,
            "outcomes": [{"id": 5917275401, "name": "Dune: Part Three", "probability": 0.83}],
        },
        {
            "id": 108275,
            "name": "Will there be an announcement that The Simpsons is ending?",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 70000.0,
            "outcomes": [{"id": 10827501, "name": "Yes", "probability": 0.67}],
        },
        {
            "id": 56867561,
            "name": "Avengers: Secret Wars delayed?",
            "status": "open",
            "source": "polymarket",
            "llm_sport_category": "entertainment",
            "volume": 65000.0,
            "outcomes": [{"id": 5686756101, "name": "Yes", "probability": 0.50}],
        },
        {
            "id": 108506,
            "name": "Miles Morales cast",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 60000.0,
            "outcomes": [{"id": 10850601, "name": "Caleb McLaughlin", "probability": 0.19}],
        },
        {
            "id": 108275,
            "name": "Will there be an announcement that The Simpsons is ending?",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 55000.0,
            "outcomes": [{"id": 10827501, "name": "Yes", "probability": 0.67}],
        },
    ]

    res = await produce_container_machinery({"markets": markets, "teams": []}, defn, now=NOW)
    sec_items = res.sections[0]["visual_block"]["items"]
    jackman_item = next(it for it in sec_items if int(it["market_id"]) == 109214)
    jackman_art = jackman_item["outcomes"][0]["art"]
    expected = SubjectArtResolver().resolve("Hugh Jackman", allow_team_lookup=False)
    assert expected["url"] and "Hugh Jackman" in expected["detail"]
    assert jackman_art["url"] == expected["url"]
    assert jackman_art["kind"] == "person"
    assert jackman_art["initials"] == "HJ"
    assert "Cumberbatch" not in str(jackman_art.get("detail") or "")

    jackman_card_row = next(
        r for r in res.machinery_card["rows"] if int(r["market_id"]) == 109214
    )
    jackman_card_art = jackman_card_row["art"]
    assert jackman_card_art["url"] == expected["url"]
    assert jackman_card_art["kind"] == "person"
    assert jackman_card_art["initials"] == "HJ"
    assert "Cumberbatch" not in str(jackman_card_art.get("detail") or "")


@pytest.mark.asyncio
async def test_cast_delayed_cancelled_allows_cumberbatch_when_he_leads() -> None:
    clear_fun_markets_cache()
    paths_by_slug = {p.stem: p for p in discover_machinery_candidate_paths()}
    defn = load_machinery_definition(paths_by_slug["machinery-cast-delayed-cancelled"])
    markets = [
        {
            "id": 109214,
            "name": "Avengers: Doomsday: Cast",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 90000.0,
            "outcomes": [{"id": 10921402, "name": "Benedict Cumberbatch as Doctor Strange?", "probability": 0.94}],
        },
        {
            "id": 59172754,
            "name": "Dune vs Avengers: Highest Rotten Tomatoes Score",
            "status": "open",
            "source": "polymarket",
            "llm_sport_category": "entertainment",
            "volume": 80000.0,
            "outcomes": [{"id": 5917275401, "name": "Dune: Part Three", "probability": 0.83}],
        },
        {
            "id": 108275,
            "name": "Will there be an announcement that The Simpsons is ending?",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 70000.0,
            "outcomes": [{"id": 10827501, "name": "Yes", "probability": 0.67}],
        },
    ]

    res = await produce_container_machinery({"markets": markets, "teams": []}, defn, now=NOW)
    card_row0_art = res.machinery_card["rows"][0]["art"]
    assert "Benedict Cumberbatch TMDB portrait" in str(card_row0_art.get("detail") or "")
    assert str(card_row0_art.get("url") or "").startswith("https://image.tmdb.org/")


@pytest.mark.asyncio
@pytest.mark.parametrize("subject", ["Hugh Jackman", "Hugh Jackman Jr."])
async def test_set_page_art_gate_drops_mismatched_explicit_person_portrait(
    monkeypatch: pytest.MonkeyPatch, subject: str
) -> None:
    import app.utils.discover_fun_tags as dft

    clear_fun_markets_cache()
    paths_by_slug = {p.stem: p for p in discover_machinery_candidate_paths()}
    defn = load_machinery_definition(paths_by_slug["machinery-cast-delayed-cancelled"])

    # Simulate a stale/wrong per-market art_subject hint on a named contender row.
    orig_art_subj = dft.fun_market_art_subject

    def fake_art_subj(market_id: int, *, sub_tag: str | None = None) -> str | None:
        if int(market_id) == 109214:
            return "Benedict Cumberbatch"
        return orig_art_subj(market_id, sub_tag=sub_tag)

    monkeypatch.setattr(dft, "fun_market_art_subject", fake_art_subj)
    markets = [
        {
            "id": 109214,
            "name": "Avengers: Doomsday: Cast",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 90000.0,
            "outcomes": [{"id": 10921401, "name": f"{subject} as Wolverine?", "probability": 0.94}],
        },
        {
            "id": 108506,
            "name": "Miles Morales cast",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 60000.0,
            "outcomes": [{"id": 10850601, "name": "Caleb McLaughlin", "probability": 0.19}],
        },
        {
            "id": 108275,
            "name": "Will there be an announcement that The Simpsons is ending?",
            "status": "open",
            "source": "kalshi",
            "llm_sport_category": "entertainment",
            "volume": 55000.0,
            "outcomes": [{"id": 10827501, "name": "Yes", "probability": 0.67}],
        },
    ]

    res = await produce_container_machinery({"markets": markets, "teams": []}, defn, now=NOW)
    item = next(
        it for it in res.sections[0]["visual_block"]["items"] if int(it["market_id"]) == 109214
    )
    art = item["outcomes"][0]["art"]
    assert "Cumberbatch" not in str(art.get("detail") or "")
    if subject == "Hugh Jackman":
        assert art["url"] == SubjectArtResolver().resolve("Hugh Jackman")["url"]
        assert art["kind"] == "person"
    else:
        assert art["url"] is None
        assert art["kind"] == "monogram"


@pytest.mark.parametrize(
    ("name", "near_name", "image"),
    [
        ("Amanda Seyfried", "Amanda Seyfried-Lane", "gtBUIpZ3dvLpOMIVORxE6sHSyZj.jpg"),
        ("Evan Mobley", "Evan Mobley Jr.", "4432158.png"),
        ("Alperen Şengün", "Şengün", "4871144.png"),
        ("Jaren Jackson Jr.", "Jaren Jackson", "4277961.png"),
    ],
)
def test_verified_portrait_stays_with_its_full_name(name, near_name, image):
    resolver = SubjectArtResolver()
    exact = resolver.resolve(name, allow_team_lookup=False)
    assert exact["kind"] == "person"
    assert exact["url"].endswith("/" + image)
    assert resolver.resolve(near_name, allow_team_lookup=False)["url"] != exact["url"]
    assert art_subject_mismatch_reason(["Benedict Cumberbatch"], exact, resolver=resolver)


@pytest.mark.parametrize(
    "name",
    [
        "Amanda Seyfried", "Tao Okamoto", "Carey Mulligan", "Sally Field", "Brad Pitt",
        "Hannah Einbinder", "Michelle Pfeiffer", "Linda Cardellini", "Stephen Root",
        "Charles Melton", "Aaron Sorkin", "Callum Turner", "Jesse Plemons", "Leonardo DiCaprio",
        "Evan Mobley", "Jalen Brunson", "Chet Holmgren", "Jaren Jackson Jr.", "Darius Garland",
        "Norman Powell", "De'Andre Hunter", "Naz Reid", "Donovan Mitchell", "Scottie Barnes",
        "Amen Thompson", "LaMelo Ball", "Alperen Sengun", "Alperen Şengün", "Hugh Jackman",
        "Lana Del Rey",
    ],
)
def test_discover_portraits_do_not_spread_to_near_names(name: str) -> None:
    resolver = SubjectArtResolver()
    url = resolver.resolve(name, allow_team_lookup=False)["url"]
    assert url
    assert resolve_discover_market_image(name=f"Will {name} win an award?")["image_url"] == url
    for other in (name + " Jr.", "New " + name, name + "-Lane", name.split()[-1]):
        assert resolver.resolve(other, allow_team_lookup=False)["url"] != url
        assert resolve_discover_market_image(name=f"Will {other} win an award?")["image_url"] != url
