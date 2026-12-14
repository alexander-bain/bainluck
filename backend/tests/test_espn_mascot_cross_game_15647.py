"""#15647 — bare ESPN mascot name must not match a different school's game."""

from datetime import datetime, timezone
from types import SimpleNamespace

from app.tasks.espn_sync import (
    espn_names_match,
    espn_team_matches,
    espn_team_matches_distinctly,
    get_espn_name_variants,
)
from app.utils.espn_helpers import match_event_to_espn


def _espn_team(display_name, short_name, name, location):
    return SimpleNamespace(
        display_name=display_name,
        short_name=short_name,
        name=name,
        location=location,
    )


def test_bare_mascot_is_excluded_when_display_and_location_present():
    abilene = _espn_team("Abilene Christian Wildcats", "Abilene Christian", "Wildcats", "Abilene Christian")
    assert "Wildcats" not in get_espn_name_variants(abilene)
    assert espn_team_matches(["Kentucky Wildcats"], abilene) is False
    assert espn_names_match(["Kentucky Wildcats"], abilene) is False


def test_unanchored_kentucky_vs_sdsu_does_not_match_abilene_christian_vs_south_dakota():
    kickoff = datetime(2025, 11, 28, 20, 30, tzinfo=timezone.utc)
    our_event = SimpleNamespace(
        id=15348584,
        espn_id=None,
        commence_time=kickoff,
        home_team_name="Kentucky Wildcats",
        away_team_name="South Dakota State Jackrabbits",
        home_team_normalized=None,
        away_team_normalized=None,
        home_team_alt_names=None,
        away_team_alt_names=None,
    )
    wrong_espn = SimpleNamespace(
        espn_id="401918545",
        date=datetime(2025, 11, 28, 16, 0, tzinfo=timezone.utc),
        home_team=_espn_team("Abilene Christian Wildcats", "Abilene Christian", "Wildcats", "Abilene Christian"),
        away_team=_espn_team("South Dakota Coyotes", "South Dakota", "Coyotes", "South Dakota"),
    )
    matched, method = match_event_to_espn(
        our_event, [wrong_espn], {"401918545": wrong_espn}, set(), espn_team_matches
    )
    assert matched is None
    assert method is None


def test_real_kentucky_vs_sdsu_still_matches():
    kickoff = datetime(2025, 11, 28, 20, 30, tzinfo=timezone.utc)
    our_event = SimpleNamespace(
        id=15355499,
        espn_id=None,
        commence_time=kickoff,
        home_team_name="Kentucky Wildcats",
        away_team_name="South Dakota State Jackrabbits",
        home_team_normalized=None,
        away_team_normalized=None,
        home_team_alt_names=None,
        away_team_alt_names=None,
    )
    real_espn = SimpleNamespace(
        espn_id="401918999",
        date=kickoff,
        home_team=_espn_team("Kentucky Wildcats", "Kentucky", "Wildcats", "Kentucky"),
        away_team=_espn_team("South Dakota State Jackrabbits", "South Dakota St", "Jackrabbits", "South Dakota State"),
    )
    matched, method = match_event_to_espn(
        our_event, [real_espn], {"401918999": real_espn}, set(), espn_team_matches
    )
    assert matched is real_espn
    assert method == "name"


def test_bare_mascot_excluded_when_location_is_missing():
    eastgate = _espn_team("Eastgate Owls", "Eastgate", "Owls", None)
    assert "Owls" not in get_espn_name_variants(eastgate)
    assert espn_team_matches_distinctly(["Westgate Owls"], eastgate) is False


def test_our_bare_mascot_alone_does_not_match_school_but_matches_pro_team():
    abilene = _espn_team("Abilene Christian Wildcats", "Abilene Christian", "Wildcats", "Abilene Christian")
    assert espn_team_matches(["Wildcats"], abilene) is False
    assert espn_names_match(["Wildcats"], abilene) is False
    assert espn_team_matches_distinctly(["Wildcats"], abilene) is False
    # School still matches by full name or place name
    assert espn_team_matches(["Abilene Christian Wildcats"], abilene) is True
    assert espn_team_matches(["Abilene Christian"], abilene) is True

    # Pro team still matches by mascot alone, city alone, or full name
    celtics = _espn_team("Boston Celtics", "BOS", "Celtics", "Boston")
    assert espn_team_matches(["Celtics"], celtics) is True
    assert espn_team_matches(["Boston"], celtics) is True
    assert espn_team_matches(["Boston Celtics"], celtics) is True

    # Single-name or place-name club still matches
    arsenal = _espn_team("Arsenal", "Arsenal", "Arsenal", None)
    assert espn_team_matches(["Arsenal"], arsenal) is True
    san_luis = _espn_team("Atlético de San Luis", "Atlético de San Luis", "Atlético de San Luis", None)
    assert espn_team_matches(["San Luis"], san_luis) is True
