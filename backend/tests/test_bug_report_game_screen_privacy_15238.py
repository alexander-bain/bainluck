"""Tests for Call 251 (#15238): game-screen screenshot descriptions stay private in Admin."""

from __future__ import annotations

from app.tasks.bug_report_github import (
    GAME_SCREEN_WITHHELD_NOTICE,
    PRIVACY_WITHHELD_NOTICE,
    format_issue_body,
    public_screenshot_summary_for_issue,
)


def test_call_251_game_board_description_with_made_up_names_and_scores_is_withheld() -> None:
    made_up_summary = (
        "Leaderboard on friends' board 'Sunday Picks':\n"
        "- Taro Chen (You): 1,420 pts\n"
        "- Maren Lindqvist: 1,180 pts\n"
        "- Pure Luck: 950 pts"
    )
    body = format_issue_body(
        report_id=9001,
        description="Board alignment looks slightly cramped.",
        category="ui",
        app_state={"platform": "ios", "source": "testflight", "current_page": "unknown"},
        has_screenshot=True,
        screenshot_summary=made_up_summary,
        is_admin=True,
    )
    assert GAME_SCREEN_WITHHELD_NOTICE in body
    for leaked in ("Taro Chen", "Maren Lindqvist", "Sunday Picks", "1,420", "1,180", "950"):
        assert leaked not in body


def test_call_251_game_card_description_with_made_up_words_and_percent_is_withheld() -> None:
    made_up_summary = (
        "Card 4 of 15 on the daily game screen shows prompt "
        "'Will Zephyr Harbor pass the referendum?' with Yes 63% and No 37%."
    )
    body = format_issue_body(
        report_id=9002,
        description="Option pill spacing looks off.",
        category="ui",
        app_state={"platform": "ios", "source": "testflight"},
        has_screenshot=True,
        screenshot_summary=made_up_summary,
        is_admin=True,
    )
    assert GAME_SCREEN_WITHHELD_NOTICE in body
    for leaked in ("Zephyr Harbor", "referendum", "63%", "37%", "Card 4 of 15"):
        assert leaked not in body


def test_call_251_game_card_result_description_is_withheld() -> None:
    made_up_summary = (
        "Card result screen shows 'Right on' badge, '+120 pts', "
        "Your pick: Silver Comet at 54%, roast line: 'Bold call paid off.'"
    )
    body = format_issue_body(
        report_id=9003,
        description="Result banner feels subtle.",
        category="ui",
        app_state={"platform": "ios", "source": "testflight"},
        has_screenshot=True,
        screenshot_summary=made_up_summary,
        is_admin=True,
    )
    assert GAME_SCREEN_WITHHELD_NOTICE in body
    for leaked in ("Silver Comet", "+120 pts", "Bold call paid off", "54%"):
        assert leaked not in body


def test_call_251_app_state_game_route_or_tab_withholds_even_generic_summary() -> None:
    for state in (
        {"current_page": "/guess", "platform": "ios"},
        {"current_tab": "play", "platform": "ios"},
        {"screen": "daily_game", "platform": "ios"},
    ):
        body = format_issue_body(
            report_id=9004,
            description="Button seems slightly low.",
            category="ui",
            app_state=state,
            has_screenshot=True,
            screenshot_summary="A white screen with a blue primary button near the bottom edge.",
            is_admin=True,
        )
        assert GAME_SCREEN_WITHHELD_NOTICE in body
        assert "blue primary button" not in body


def test_call_251_market_page_description_passes_through_whole() -> None:
    market_summary = (
        "- Celtics at Heat market page shows blended probability 58% for Celtics and 42% for Heat.\n"
        "- Kalshi 57% · Polymarket 59% · Sources row wraps cleanly."
    )
    body = format_issue_body(
        report_id=9005,
        description="Spacing around chart legend is tight.",
        category="ui",
        app_state={"platform": "ios", "current_page": "/events/12345", "source": "testflight"},
        has_screenshot=True,
        screenshot_summary=market_summary,
        is_admin=True,
    )
    assert market_summary in body
    assert GAME_SCREEN_WITHHELD_NOTICE not in body
    assert PRIVACY_WITHHELD_NOTICE not in body

    # Call 289: non-admin public issues withhold even safe picture descriptions.
    non_admin_body = format_issue_body(
        report_id=9005,
        description="Spacing around chart legend is tight.",
        category="ui",
        app_state={"platform": "ios", "current_page": "/events/12345"},
        has_screenshot=True,
        screenshot_summary=market_summary,
        is_admin=False,
        is_testflight=True,
    )
    assert PRIVACY_WITHHELD_NOTICE in non_admin_body
    assert "Celtics at Heat" not in non_admin_body


def test_call_251_other_screen_with_email_you_or_name_score_is_withheld() -> None:
    email_body = format_issue_body(
        report_id=9006,
        description="Profile screen header clipping",
        category="ui",
        app_state={"platform": "ios", "current_page": "/profile", "source": "testflight"},
        has_screenshot=True,
        screenshot_summary="Account settings screen showing signed-in user jordan.lee@example.com.",
    )
    assert PRIVACY_WITHHELD_NOTICE in email_body
    assert "jordan.lee@example.com" not in email_body

    you_body = format_issue_body(
        report_id=9007,
        description="Badge text alignment",
        category="ui",
        app_state={"platform": "ios", "current_page": "/hub/nba"},
        has_screenshot=True,
        screenshot_summary="Header shows Devon (You) above the list.",
    )
    assert PRIVACY_WITHHELD_NOTICE in you_body
    assert "Devon" not in you_body

    score_body = format_issue_body(
        report_id=9008,
        description="Row overlap on list",
        category="ui",
        app_state={"platform": "ios", "current_page": "/unknown"},
        has_screenshot=True,
        screenshot_summary="1. Quinn Patel — 840",
    )
    assert PRIVACY_WITHHELD_NOTICE in score_body
    assert "Quinn Patel" not in score_body
    assert "840" not in score_body


def test_call_251_unsure_or_malformed_inputs_fail_closed() -> None:
    # Malformed non-dict app_state fails closed
    summary, withheld = public_screenshot_summary_for_issue(
        "Some screenshot text",
        app_state=["unexpected"],  # type: ignore[arg-type]
    )
    assert withheld is True
    assert summary in (GAME_SCREEN_WITHHELD_NOTICE, PRIVACY_WITHHELD_NOTICE)


def test_call_251_game_title_signal_withholds_made_up_screen_without_other_signals() -> None:
    made_up_summary = (
        "Top heading reads 'Oddly Fun' above a Share link and a Not now button."
    )
    body = format_issue_body(
        report_id=9009,
        description="Button spacing looks slightly tight.",
        category="ui",
        app_state={"platform": "ios", "source": "testflight"},
        has_screenshot=True,
        screenshot_summary=made_up_summary,
        is_admin=True,
    )
    assert GAME_SCREEN_WITHHELD_NOTICE in body
    for leaked in ("Oddly Fun", "Share link", "Not now button"):
        assert leaked not in body


def test_call_251_rodeo_name_signal_withholds_made_up_screen_without_other_signals() -> None:
    made_up_summary = (
        "Header displays 'Rodeo' next to a Reset button and a Streak counter of 7."
    )
    body = format_issue_body(
        report_id=9010,
        description="Header wrapping looks odd.",
        category="ui",
        app_state={"platform": "ios", "source": "testflight"},
        has_screenshot=True,
        screenshot_summary=made_up_summary,
        is_admin=True,
    )
    assert GAME_SCREEN_WITHHELD_NOTICE in body
    for leaked in ("Rodeo", "Reset button", "Streak counter"):
        assert leaked not in body


def test_call_251_showdown_name_signal_withholds_made_up_screen_without_other_signals() -> None:
    made_up_summary = (
        "Banner shows 'Showdown' above two toggles and a Submit choice button."
    )
    body = format_issue_body(
        report_id=9011,
        description="Banner contrast seems low.",
        category="ui",
        app_state={"platform": "ios", "source": "testflight"},
        has_screenshot=True,
        screenshot_summary=made_up_summary,
        is_admin=True,
    )
    assert GAME_SCREEN_WITHHELD_NOTICE in body
    for leaked in ("Showdown", "Submit choice button", "two toggles"):
        assert leaked not in body
