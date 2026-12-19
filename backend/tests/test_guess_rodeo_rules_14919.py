"""Tests for pure Stage 2 Rodeo rules in app.utils.guess_rodeo_rules (#14919)."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.utils import guess_rodeo_rules
from app.utils.guess_rodeo_rules import (
    RODEO_MAX_NEW_CARDS_PER_RUN,
    RODEO_MAX_PERCENT,
    RODEO_MAX_PER_TOPIC,
    RODEO_MIN_PERCENT,
    RODEO_STATEMENT_MAX_CHARS,
    RODEO_SUB_MAX_CHARS,
    RODEO_TOPICS,
    is_dealable,
    rodeo_topic,
    statement_faults,
    statement_market_faults,
)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        anchor = datetime(2026, 3, 15, 22, 0, 0, tzinfo=timezone.utc)
        return anchor.astimezone(tz) if tz is not None else anchor.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_rules_clock(monkeypatch):
    monkeypatch.setattr(guess_rodeo_rules, "datetime", _FrozenDatetime)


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
    assert RODEO_MAX_NEW_CARDS_PER_RUN == 6
    assert set(RODEO_TOPICS) == {
        "Sports",
        "Screen and music",
        "Space and tech",
        "World and money",
    }


def test_rodeo_max_new_cards_per_run_held_at_six_call_226():
    """Call 226 / 687: A — keep per-run Rodeo writer cap at <=6 while un-cleared so it never exhausts Daily's shared daily stop."""
    assert RODEO_MAX_NEW_CARDS_PER_RUN == 6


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


def test_statement_market_faults_catches_tonights_eight_statement_failures():
    # 1. Invented year: "in 2024" on 2027 Best Picture market
    assert "invented_year" in statement_market_faults(
        "The Odyssey wins the Oscar for Best Picture in 2024",
        market_name="Oscar Winner: Best Picture",
        outcome_name="The Odyssey",
        resolution_date=datetime(2027, 3, 15, tzinfo=timezone.utc),
    )

    # 2. Relative time: "this season", "next game", "tonight", "this week"
    assert "relative_time" in statement_market_faults(
        "Brock Purdy wins the NFL MVP award this season",
        market_name="MVP Winner?",
        outcome_name="Brock Purdy",
    )
    assert "relative_time" in statement_market_faults(
        "The Houston Texans defeat the Pittsburgh Steelers in their next game",
        market_name="Houston vs Pittsburgh",
        outcome_name="Houston",
    )
    assert "relative_time" in statement_market_faults(
        "Ducks win tonight",
        market_name="Ducks vs Jets",
        outcome_name="Ducks",
    )

    # 3. Dated market missing its date: Billboard Hot 100 (Dec 19, 2026)
    assert "missing_market_date" in statement_market_faults(
        "All I Want for Christmas Is You reaches rank 1 or 2 on the Billboard Hot 100",
        market_name='"All I Want for Christmas Is You" Billboard Hot 100 rank (Dec 19, 2026)',
        outcome_name="Rank 1 to 2",
    )
    assert (
        statement_market_faults(
            "All I Want for Christmas Is You reaches rank 1 or 2 on Dec 19, 2026",
            market_name='"All I Want for Christmas Is You" Billboard Hot 100 rank (Dec 19, 2026)',
            outcome_name="Rank 1 to 2",
        )
        == []
    )

    # 4. Rung words & cumulative date-ladder preposition ("on" vs "by")
    assert "wrong_rung_preposition" in statement_market_faults(
        "Anthropic announces bankruptcy on December 31, 2029",
        market_name="Anthropic announces bankruptcy?",
        outcome_name="December 31, 2029",
        is_cumulative_date_ladder=True,
    )
    assert (
        statement_market_faults(
            "Anthropic announces bankruptcy by December 31, 2029",
            market_name="Anthropic announces bankruptcy?",
            outcome_name="December 31, 2029",
            is_cumulative_date_ladder=True,
        )
        == []
    )
    assert "missing_rung_word" in statement_market_faults(
        "GTA VI sells 36 million units before 2027",
        market_name="GTA VI Reported units sold before 2027",
        outcome_name="At least 36 million",
    )
    assert "missing_rung_word" in statement_market_faults(
        "GTA VI sells at least 36 million units in 2027",
        market_name="GTA VI Reported units sold before 2027",
        outcome_name="At least 36 million",
    )

    # 5. Invented stage ("playoffs", "final", "championship") absent from market
    assert "invented_stage" in statement_market_faults(
        "The Los Angeles Lakers defeat the Oklahoma City Thunder in the playoffs",
        market_name="Lakers vs. Thunder",
        outcome_name="Lakers",
    )
    assert (
        statement_market_faults(
            "Illinois wins the 2027 Men's College Basketball Championship",
            market_name="Men's 2027 College Basketball Champion",
            outcome_name="Illinois",
        )
        == []
    )

    # 6. Invented clause of reason or consequence
    assert "added_reason_or_consequence" in statement_market_faults(
        "TIME names Democrats as Person of the Year for their midterm election success in 2026",
        market_name="TIME Person of the Year 2026: Which theme?",
        outcome_name="Democrats / Midterms",
    )
    assert "added_reason_or_consequence" in statement_market_faults(
        "The AI bubble bursts in 2026, leading to significant market corrections",
        market_name="AI bubble burst in 2026?",
        outcome_name="Yes",
    )

    # 7. Nomination market written as "wins"
    assert "nominee_written_as_winner" in statement_market_faults(
        "You Can See Everything wins the Oscar for Best Picture",
        market_name="Oscar nominees: Best Picture",
        outcome_name="You Can See Everything",
    )
    assert (
        statement_market_faults(
            "You Can See Everything is nominated for Best Picture",
            market_name="Oscar nominees: Best Picture",
            outcome_name="You Can See Everything",
        )
        == []
    )


def test_statement_market_faults_preserves_order_words_and_bracketed_versions():
    # 8. Order words ("first", "again", "another", "only"): Fable's Text Arena specimen
    assert "missing_order_word" in statement_market_faults(
        "Gemini reaches a score of 1550 on Text Arena",
        market_name="Which AI will be the first to hit 1550 on Text Arena?",
        outcome_name="Gemini",
    )
    assert (
        statement_market_faults(
            "Gemini is the first AI to reach 1550 on Text Arena",
            market_name="Which AI will be the first to hit 1550 on Text Arena?",
            outcome_name="Gemini",
        )
        == []
    )
    assert "missing_order_word" in statement_market_faults(
        "OpenAI wins the benchmark crown",
        market_name="Will OpenAI win only if Altman returns?",
        outcome_name="Yes",
    )
    assert "missing_order_word" in statement_market_faults(
        "Bitcoin trades at 100k in 2027",
        market_name="Will Bitcoin hit 100k again before another crash?",
        outcome_name="Yes",
    )
    assert (
        statement_market_faults(
            "Bitcoin hits 100k again before another crash",
            market_name="Will Bitcoin hit 100k again before another crash?",
            outcome_name="Yes",
        )
        == []
    )

    # 9. Named version or bracketed threshold/version number + combined statement_faults check
    opus_market = "Next Claude Opus (5.6+) released by December 15, 2026?"
    opus_good = "Claude Opus 5.6 or later is released by December 15, 2026"
    opus_bad = "Claude AI releases its next major version by December 15, 2026"
    assert statement_faults(opus_good, "AI releases") == []
    assert statement_market_faults(opus_good, market_name=opus_market, outcome_name="Yes") == []
    assert "missing_version_or_bracketed_number" in statement_market_faults(
        opus_bad, market_name=opus_market, outcome_name="Yes"
    )

    # Non-version decimal thresholds & rates still fail statement_faults even with capitalized nouns,
    # while decimal totals expressed cleanly without decimals ("At least 4 goals") pass both checks.
    goals_market = "Team goals (3.5+) in Arsenal vs Chelsea"
    assert "percent_or_decimal" in statement_faults("Arsenal scores 3.5 or more goals", "Premier League")
    assert "percent_or_decimal" in statement_faults("Team Total 2.5 hits", "Premier League")
    assert "percent_or_decimal" in statement_faults("Spread 3.5 is covered", "NFL")
    assert "percent_or_decimal" in statement_faults("Fed Rate 4.5 holds", "Macro outlook")
    assert "percent_or_decimal" in statement_faults("Tesla stock closes above Apple 150.5", "Equities")
    assert statement_faults("Arsenal scores at least 4 goals", "Premier League") == []
    assert (
        statement_market_faults(
            "Arsenal scores at least 4 goals", market_name=goals_market, outcome_name="Yes"
        )
        == []
    )
    assert statement_faults("At least 4 goals are scored in Game 1", "Premier League") == []
    assert (
        statement_market_faults(
            "At least 4 goals are scored in Game 1",
            market_name="Over 3.5 goals in Game 1",
            outcome_name="Yes",
        )
        == []
    )

    assert "missing_version_or_bracketed_number" in statement_market_faults(
        "SpaceX launches Starship in 2027",
        market_name="SpaceX launches Starship v3 (3+) by June 30, 2027?",
        outcome_name="Yes",
    )
    assert (
        statement_faults("SpaceX launches Starship v3.1 by June 30, 2027", "Space flight") == []
        and statement_market_faults(
            "SpaceX launches Starship v3.1 by June 30, 2027",
            market_name="SpaceX launches Starship v3.1 by June 30, 2027?",
            outcome_name="Yes",
        )
        == []
    )
    assert "missing_version_or_bracketed_number" in statement_market_faults(
        "Federal Reserve cuts rates in 2027",
        market_name="Federal Reserve makes [2] rate cuts in 2027?",
        outcome_name="Yes",
    )
    assert (
        statement_market_faults(
            "Federal Reserve makes 2 rate cuts in 2027",
            market_name="Federal Reserve makes [2] rate cuts in 2027?",
            outcome_name="Yes",
        )
        == []
    )

    # Non-narrowing brackets like (2026) or (Game 1) must NOT trip Rule 9.
    assert statement_faults("The Odyssey wins the Oscar for Best Picture", "Academy Awards") == []
    assert (
        statement_market_faults(
            "The Odyssey wins the Oscar for Best Picture",
            market_name="Oscars Best Picture (2026)",
            outcome_name="The Odyssey",
        )
        == []
    )
    assert statement_faults("Boston Celtics beat the Lakers", "Pro basketball") == []
    assert (
        statement_market_faults(
            "Boston Celtics beat the Lakers",
            market_name="NBA Matchup (Game 1)",
            outcome_name="Boston Celtics",
        )
        == []
    )


def test_sub_allows_up_to_two_sentences_within_limit_and_keeps_every_ban():
    # Two short sentences inside 200 chars pass when copy is clean.
    assert (
        statement_faults(
            "Rory McIlroy wins the 2027 Open Championship",
            "The 2027 Open is at St Andrews, the home of golf. McIlroy won the Open in 2014.",
        )
        == []
    )

    # Prompt stays strictly one sentence even when sub is empty or two sentences.
    assert "multiple_sentences" in statement_faults("First claim. Second claim", "")
    assert "multiple_sentences" in statement_faults(
        "First claim. Second claim", "Single clean context."
    )

    # Three sentences in sub still fail; over 200 chars in sub still fails.
    assert "multiple_sentences" in statement_faults(
        "Megan Thee Stallion releases a new album",
        "First fact. Second fact. Third fact.",
    )
    assert "sub_too_long" in statement_faults(
        "Megan Thee Stallion releases a new album",
        "x" * (RODEO_SUB_MAX_CHARS + 1),
    )

    # Every other sub ban still applies across two-sentence subs.
    assert "question_mark" in statement_faults(
        "Megan Thee Stallion releases a new album",
        "Her last album came out in 2024. Ready for another?",
    )
    assert "percent_or_decimal" in statement_faults(
        "Megan Thee Stallion releases a new album",
        "Her last album came out in 2024. Odds moved past 50%.",
    )
    assert "venue-kalshi" in statement_faults(
        "Megan Thee Stallion releases a new album",
        "Her last album came out in 2024. Kalshi carries this market.",
    )
    assert "dash_joiner" in statement_faults(
        "Megan Thee Stallion releases a new album",
        "Her last album came out in 2024. Texas — big tour ahead.",
    )
    assert "copy-price-family" in statement_faults(
        "Megan Thee Stallion releases a new album",
        "Her last album came out in 2024. The market priced a summer drop.",
    )


def test_decimal_line_requires_whole_number_equal_or_refuses_unexpressible_line_14972():
    # 1. Dropping the whole-number equal of a half-point line ("Over 3.5 goals") is rejected.
    assert "missing_decimal_line_whole_number" in statement_market_faults(
        "The match has plenty of goals",
        market_name="Arsenal vs Chelsea: Over 3.5 goals?",
        outcome_name="Yes",
    )
    assert (
        statement_faults("Arsenal and Chelsea score at least 4 goals", "Premier League match") == []
        and statement_market_faults(
            "Arsenal and Chelsea score at least 4 goals",
            market_name="Arsenal vs Chelsea: Over 3.5 goals?",
            outcome_name="Yes",
        )
        == []
    )
    assert (
        statement_market_faults(
            "Arsenal and Chelsea score at least four goals",
            market_name="Arsenal vs Chelsea: Over 3.5 goals?",
            outcome_name="Yes",
        )
        == []
    )

    # Under 3.5 accepts 3 or fewer / fewer than 4, refuses vague copy.
    assert "missing_decimal_line_whole_number" in statement_market_faults(
        "Arsenal and Chelsea keep the match low scoring",
        market_name="Arsenal vs Chelsea: Under 3.5 goals?",
        outcome_name="Yes",
    )
    assert (
        statement_market_faults(
            "Arsenal and Chelsea combine for 3 or fewer goals",
            market_name="Arsenal vs Chelsea: Under 3.5 goals?",
            outcome_name="Yes",
        )
        == []
    )

    # 2. Continuous / non-half decimal lines AND half-point measures (rates, degrees,
    #    magnitudes, money, prices, ambiguous units) have no whole-number equal and are refused.
    assert "unexpressible_decimal_line" in statement_market_faults(
        "The Fed keeps rates high in March",
        market_name="Fed funds rate above 4.25% in March?",
        outcome_name="Yes",
    )
    assert "unexpressible_decimal_line" in statement_market_faults(
        "US unemployment is 5 or higher in March",
        market_name="US unemployment rate above 4.5% in March?",
        outcome_name="Yes",
    )
    assert "unexpressible_decimal_line" in statement_market_faults(
        "The world warms by 2 degrees in 2027",
        market_name="Global temperature anomaly above 1.5°C in 2027?",
        outcome_name="Yes",
    )
    assert "unexpressible_decimal_line" in statement_market_faults(
        "An earthquake of magnitude 8 or more strikes in 2027",
        market_name="Will there be a 7.5 or above earthquake in 2027?",
        outcome_name="Yes",
    )
    assert "unexpressible_decimal_line" in statement_market_faults(
        "New Jersey gas is above 4 dollars at the end of the year",
        market_name="New Jersey gas price at year-end 2026",
        outcome_name="Above 3.5000",
    )
    assert "unexpressible_decimal_line" in statement_market_faults(
        "Bitcoin tops 150 thousand in 2027",
        market_name="Bitcoin above 149.5k in 2027?",
        outcome_name="Yes",
    )

    # Space-separated count units ("Over 6.5 Ks") still carry a whole-number equal.
    assert (
        statement_market_faults(
            "Pitcher records seven strikeouts",
            market_name="Over 6.5 Ks",
            outcome_name="Yes",
        )
        == []
    )
    assert (
        statement_market_faults(
            "Pitcher records at least 7 Ks",
            market_name="Over 6.5 Ks",
            outcome_name="Yes",
        )
        == []
    )

    # Spread lines in games still have a whole-number equal.
    assert "missing_decimal_line_whole_number" in statement_market_faults(
        "Chicago wins easily against Detroit",
        market_name="Chicago vs Detroit: Spread",
        outcome_name="Chicago -3.5",
    )
    assert (
        statement_market_faults(
            "Chicago wins by at least 4 against Detroit",
            market_name="Chicago vs Detroit: Spread",
            outcome_name="Chicago -3.5",
        )
        == []
    )

    # 3. Exact .0 integer lines (magnitude 7.0) and model versions (Starship v3.1, Opus 4.5) stay unaffected.
    assert (
        statement_market_faults(
            "The world has 17, 18 or 19 big earthquakes in 2026",
            market_name="How many 7.0 or above earthquakes in 2026?",
            outcome_name="17–19",
        )
        == []
    )
    assert (
        statement_market_faults(
            "Anthropic releases Claude Opus 4.5 before July 2026",
            market_name="Anthropic releases Claude Opus 4.5 before July 2026?",
            outcome_name="Yes",
        )
        == []
    )


def test_title_colon_and_question_mark_allowed_only_when_verbatim_in_source_14919():
    # Colon or '?' allowed ONLY when in outcome_name or inside quotation marks in market_name.
    assert (
        statement_faults(
            "Avengers: Doomsday gets an audience score of 85 or higher on Rotten Tomatoes",
            "Doomsday opens in December",
            market_name='"Avengers: Doomsday" Popcornmeter Score?',
            outcome_name="85+",
        )
        == []
    )
    assert (
        statement_faults(
            "Spider-Man: Brand New Day gets an Oscar nomination for visual effects",
            "Nominations come out in January",
            market_name='Will "Spider-Man: Brand New Day" be nominated for Best Visual Effects at the 99th Academy Awards?',
            outcome_name="Yes",
        )
        == []
    )
    assert (
        statement_faults(
            "Spider-Man: Brand New Day gets an Oscar nomination for visual effects",
            "Nominations come out in January",
            market_name="Will \u201cSpider-Man: Brand New Day\u201d be nominated for Best Visual Effects?",
            outcome_name="Yes",
        )
        == []
    )
    assert (
        statement_faults(
            "Avatar: Fire and Ash wins top 2026 box office",
            "Holiday release",
            market_name="Top 2026 Box Office Movie",
            outcome_name="Avatar: Fire and Ash",
        )
        == []
    )
    # Four Fable 12:16 AM PT cases that MUST be refused (unquoted market Label: value and midterms note).
    assert "colon_label" in statement_faults(
        "Oscar Winner: Best Picture goes to Sinners",
        "",
        market_name="Oscar Winner: Best Picture",
        outcome_name="Sinners",
    )
    assert "colon_label" in statement_faults(
        "Pro Football: 2027 Champion is the Chiefs",
        "",
        market_name="Pro Football: 2027 Champion",
        outcome_name="Kansas City Chiefs",
    )
    assert "colon_label" in statement_faults(
        "NBA: 2027 Champion is Boston",
        "",
        market_name="NBA: 2027 Champion",
        outcome_name="Boston Celtics",
    )
    assert "question_mark" in statement_faults(
        "Democrats hold more than 50 seats after the Midterms?",
        "",
        market_name="How many Senate seats will Democrats hold after the Midterms? (Higher strikes)",
        outcome_name="51 or more",
    )
    assert "colon_label" in statement_faults(
        "Boston Celtics: 2026 NBA Champion",
        "Basketball championship",
        market_name="2026 NBA Champion",
        outcome_name="Boston Celtics",
    )

    # Question mark belonging to a title verbatim in outcome_name or quoted in market_name passes;
    # real question sentences and unquoted market-name question marks fail.
    assert (
        statement_faults(
            "Cardi B wins the Grammy for best rap album",
            "Her album is called AM I THE DRAMA? She won this award in 2019.",
            market_name="Grammy Winner: Best Rap Album?",
            outcome_name="AM I THE DRAMA? - Cardi B",
        )
        == []
    )
    assert "question_mark" in statement_faults(
        "Will Cardi B win?",
        "Grammy Awards",
        market_name="Will Cardi B win?",
        outcome_name="Yes",
    )
    assert "question_mark" in statement_faults(
        "Cardi B wins the Grammy for best rap album",
        "Her album is AM I THE DRAMA? Will she win?",
        market_name="Grammy Winner: Best Rap Album?",
        outcome_name="AM I THE DRAMA? - Cardi B",
    )
    assert "question_mark" in statement_faults(
        "The Lakers win the title?",
        "",
        market_name="Will the Lakers win the title?",
        outcome_name="Yes",
    )
    assert "question_mark" in statement_faults(
        "The Lakers take the title?",
        "",
        market_name="Will the Lakers win the title?",
        outcome_name="Yes",
    )
    assert "question_mark" in statement_faults(
        "The Lakers win the title",
        "Could this be the year for the title?",
        market_name="Will the Lakers win the title?",
        outcome_name="Yes",
    )
    assert "question_mark" in statement_faults(
        "The Fed cuts rates in January?",
        "",
        market_name="Will the Fed cut rates in January?",
        outcome_name="Yes",
    )
    assert (
        statement_faults(
            "The film Who Framed Roger Rabbit? returns to theaters",
            "Classic comedy",
            market_name='Will "Who Framed Roger Rabbit?" be re-released?',
            outcome_name="Yes",
        )
        == []
    )
    assert "question_mark" in statement_faults(
        "The film Who Framed Roger Rabbit? returns to theaters",
        "Classic comedy",
        market_name="Will Who Framed Roger Rabbit? be re-released?",
        outcome_name="Yes",
    )


def test_edition_year_and_named_golf_championship_14992():
    """#14992: accept market edition_year and named golf championships without stage/year false positives."""
    assert (
        statement_market_faults(
            "Rory McIlroy wins the 2027 Open Championship",
            market_name="The Open Winner",
            outcome_name="Rory McIlroy",
            edition_year=2027,
        )
        == []
    )
    assert (
        statement_market_faults(
            "Rory McIlroy wins the Open Championship",
            market_name="The Open Winner",
            outcome_name="Rory McIlroy",
            edition_year=2027,
        )
        == []
    )
    assert (
        statement_market_faults(
            "Rory McIlroy wins the Open",
            market_name="The Open Winner",
            outcome_name="Rory McIlroy",
            edition_year=2027,
        )
        == []
    )
    assert statement_market_faults(
        "Rory McIlroy wins the 2028 Open Championship",
        market_name="The Open Winner",
        outcome_name="Rory McIlroy",
        edition_year=2027,
    ) == ["invented_year"]

    assert (
        statement_market_faults(
            "Scottie Scheffler wins the 2027 PGA Championship",
            market_name="PGA Winner",
            outcome_name="Scottie Scheffler",
            edition_year="2027",
        )
        == []
    )
    assert statement_market_faults(
        "Team Alpha wins the championship",
        market_name="The Open Winner",
        outcome_name="Team Alpha",
        edition_year=2027,
    ) == ["invented_stage"]

    from datetime import datetime, timezone
    from types import SimpleNamespace
    from app.utils.guess_rodeo_bank import _market_edition_year

    now = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    odds_market = SimpleNamespace(
        source="odds_api",
        external_id="golf_the_open_winner",
        market_metadata={
            "odds_api_current_event": {
                "scope": "current_quotes_only",
                "sport_key": "golf_the_open_winner",
                "event_id": "ev-open-2027",
                "commence_time": "2027-07-15T06:00:00+00:00",
                "polled_at": now.isoformat(),
            }
        },
    )
    assert _market_edition_year(odds_market, now=now) == "2027"


@pytest.mark.parametrize(
    ("bad_sub", "expected_fault"),
    (
        ("Viewed as the clear favorite this spring.", "context_gives_away_lean"),
        ("Currently rated unlikely after two losses.", "context_gives_away_lean"),
        ("A coin flip heading into the final week.", "context_gives_away_lean"),
        ("Odds sit at 65% ahead of kickoff.", "percent_or_decimal"),
        ("Trades at 62 cents on early markets.", "context_gives_away_lean"),
    ),
)
def test_rodeo_statement_faults_refuses_leaky_sub_call311(bad_sub: str, expected_fault: str):
    faults = statement_faults("Mapleton City wins the regional cup", bad_sub)
    assert expected_fault in faults


def test_rodeo_statement_faults_keeps_neutral_sub_call311():
    assert statement_faults("Mapleton City wins the regional cup", "The final is played in June.") == []
