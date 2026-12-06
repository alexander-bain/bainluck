"""Tests for pure Stage 2 Rodeo rules in app.utils.guess_rodeo_rules (#14919)."""

from __future__ import annotations

import ast
from pathlib import Path

from app.utils.guess_rodeo_rules import (
    RODEO_MAX_NEW_CARDS_PER_RUN,
    RODEO_MAX_PERCENT,
    RODEO_MAX_PER_TOPIC,
    RODEO_MIN_PERCENT,
    RODEO_STATEMENT_MAX_CHARS,
    RODEO_TOPICS,
    is_dealable,
    rodeo_topic,
    statement_faults,
)


def test_guess_rodeo_rules_is_pure_no_db_network_or_llm_imports():
    path = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "utils"
        / "guess_rodeo_rules.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    joined = "\n".join(imported)
    for forbidden in (
        "sqlalchemy",
        "httpx",
        "aiohttp",
        "urllib",
        "requests",
        "openai",
        "anthropic",
        "app.models",
        "app.services",
    ):
        assert forbidden not in joined


def test_rodeo_constants_match_design():
    assert RODEO_MIN_PERCENT == 5
    assert RODEO_MAX_PERCENT == 95
    assert RODEO_MAX_PER_TOPIC == 50
    assert RODEO_MAX_NEW_CARDS_PER_RUN == 40
    assert set(RODEO_TOPICS) == {
        "Sports",
        "Screen and music",
        "Space and tech",
        "World and money",
    }


def test_is_dealable_bounds_in_both_directions():
    assert is_dealable(5) is True
    assert is_dealable(22) is True
    assert is_dealable(50) is True
    assert is_dealable(95) is True
    assert is_dealable(50.0) is True

    assert is_dealable(4) is False
    assert is_dealable(96) is False
    assert is_dealable(0) is False
    assert is_dealable(100) is False
    assert is_dealable(50.5) is False
    assert is_dealable(True) is False
    assert is_dealable(False) is False
    assert is_dealable(None) is False
    assert is_dealable(float("nan")) is False
    assert is_dealable("50") is False


def test_rodeo_topic_maps_eligible_profiles_and_drops_junk_or_niche():
    assert rodeo_topic({"topic": "sports", "audience_scope": "broad", "junk_flags": []}) == "Sports"
    assert rodeo_topic({"topic": "entertainment", "audience_scope": "mainstream", "junk_flags": []}) == "Screen and music"
    assert rodeo_topic({"topic": "culture", "audience_scope": "broad", "junk_flags": []}) == "Screen and music"
    assert rodeo_topic({"topic": "tech", "audience_scope": "broad", "junk_flags": []}) == "Space and tech"
    assert rodeo_topic({"topic": "politics", "audience_scope": "broad", "junk_flags": []}) == "World and money"
    assert rodeo_topic({"topic": "economics", "audience_scope": "broad", "junk_flags": []}) == "World and money"
    assert rodeo_topic({"topic": "geopolitics", "audience_scope": "broad", "junk_flags": []}) == "World and money"

    assert rodeo_topic({"topic": "sports", "audience_scope": "broad", "junk_flags": ["ladder"]}) is None
    assert rodeo_topic({"topic": "sports", "audience_scope": "niche", "junk_flags": []}) is None
    assert rodeo_topic({"topic": "politics", "audience_scope": "local", "junk_flags": []}) is None
    assert rodeo_topic({"topic": "tech", "audience_scope": "specialist", "junk_flags": []}) is None
    assert rodeo_topic({"topic": "politics", "geography": "local", "junk_flags": []}) is None
    assert rodeo_topic({"topic": "tech", "breadth": 2, "junk_flags": []}) is None
    assert rodeo_topic({"topic": "crypto", "audience_scope": "broad", "junk_flags": []}) is None
    assert rodeo_topic({"topic": "other", "audience_scope": "broad", "junk_flags": []}) is None
    assert rodeo_topic(None) is None


def test_statement_faults_pins_three_bad_shapes_and_three_good_ones():
    # Three good shapes (natural plain statements)
    assert statement_faults("Apple releases a foldable phone in 2027", "Hardware announcements") == []
    assert statement_faults("The Kansas City Chiefs win the Super Bowl", "NFL playoffs") == []
    assert statement_faults("Taylor Swift wins Album of the Year", "Grammy Awards") == []
    assert statement_faults("U.S. inflation finishes the year above target", "Macro outlook") == []

    # Three bad shapes pinned from #14931 review
    assert "dash_joiner" in statement_faults("Chiefs — Super Bowl winner")
    assert "dash_joiner" in statement_faults("Chiefs – Super Bowl winner")
    assert "leading_not_colon" in statement_faults("Not: Apple releases a foldable phone in 2027")
    assert "colon_label" in statement_faults("Boston Celtics: 2026 NBA Champion")

    # Core structural & copy-ban checks
    assert "empty_prompt" in statement_faults("")
    assert "prompt_too_long" in statement_faults("x" * (RODEO_STATEMENT_MAX_CHARS + 1))
    assert "question_mark" in statement_faults("Will Taylor Swift win?")
    assert "question_mark" in statement_faults("Taylor Swift wins", "Does she?")
    assert "multiple_sentences" in statement_faults("First claim. Second claim")
    assert "percent_or_decimal" in statement_faults("Inflation hits 3.5 in December")
    assert "percent_or_decimal" in statement_faults("Chances exceed 50% this week")
    assert "venue-kalshi" in statement_faults("Kalshi lists this award winner")
    assert "venue-polymarket" in statement_faults("Trump wins", "On Polymarket")
    assert "copy-price-family" in statement_faults("Oil stays priced above target")
    assert "copy-sportsbook" in statement_faults("Sportsbooks favor Celtics")
    assert "copy-moneyline" in statement_faults("Celtics win on the moneyline")
    assert "copy-over-under" in statement_faults("Game clears the over/under")
    assert "copy-blend" in statement_faults("World view blends sources")
    assert "copy-coming-soon" in statement_faults("Next race coming soon")

    # Exempt ordinary compound ("record book") stays clean.
    assert statement_faults("Ohtani breaks the single season record book", "MLB awards") == []
