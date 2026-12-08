"""#15191 / Call 237 — spell out playoff/tournament round shorthand on display titles."""

import pytest

from app.utils.market_display_name import (
    clean_market_display_name,
    fill_market_display_name_blank,
)
from app.utils.market_label_normalization import (
    get_merge_group,
    get_whole_label_merge_group,
    normalize_market_label,
    rewrite_playoff_round_shorthand,
    rewrite_venue_league_vocabulary,
)


class TestRoundShorthandDisplayedName:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("to make Quarters", "to reach the quarterfinals"),
            ("to make Semis", "to reach the semifinals"),
            ("Conference Semis", "Conference Semifinals"),
            ("to make the Final", "to reach the final"),
            (
                "NCAA Football: CFB Playoffs team to make Quarters",
                "College Football Playoff: teams to reach the quarterfinals",
            ),
            (
                "NCAA Football: CFB Playoffs team to make Semis",
                "College Football Playoff: teams to reach the semifinals",
            ),
            (
                "UEFA Champions League: Team to advance to 2027 quarters",
                "UEFA Champions League: Team to advance to the 2027 quarterfinals",
            ),
            (
                "UEFA Europa League: Team to advance to 2027 semis",
                "UEFA Europa League: Team to advance to the 2027 semifinals",
            ),
            (
                "UEFA Champions League: Team to advance to 2027 final",
                "UEFA Champions League: Team to advance to the 2027 final",
            ),
            (
                "NBA Playoffs: Eastern Conference Semis",
                "NBA Playoffs: Eastern Conference Semifinals",
            ),
            (
                "NBA: Team to Make Playoffs",
                "NBA: teams to reach the playoffs",
            ),
            (
                "NFL: Team to Make the Playoffs",
                "NFL: teams to reach the playoffs",
            ),
            (
                "Patriots to Make the Playoffs",
                "Patriots to Make the Playoffs",
            ),
            (
                "Will Georgia Make the 2026-27 CFB Playoffs?",
                "Will Georgia reach the 2026-27 College Football Playoff?",
            ),
        ],
    )
    def test_rewrites_round_shorthand_across_sports(self, raw: str, expected: str):
        assert rewrite_playoff_round_shorthand(raw) == expected
        assert clean_market_display_name(raw) == expected
        assert fill_market_display_name_blank(raw, "Georgia", outcome_count=4) == expected
        # Idempotent
        assert rewrite_playoff_round_shorthand(expected) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "1st Quarter Winner",
            "Most points in a quarter",
            "2nd Quarter Total Points",
            "Quarterback Drafted 1st Overall",
            "All four quarters tied",
            "Points in both quarters",
            "How many Semi Trucks will Tesla Produce in a quarter in 2026?",
            "Players to Make One Three-Pointer this Season",
            "Team to make the 1st Overall Pick in the 2027 NFL Draft",
            "SEC removes quarterly reporting requirement?",
        ],
    )
    def test_leaves_game_periods_and_non_round_phrases_unchanged(self, raw: str):
        assert rewrite_playoff_round_shorthand(raw) == raw
        assert rewrite_venue_league_vocabulary(raw) == raw
        assert clean_market_display_name(raw) == raw

    def test_rewrites_together_with_venue_league_vocabulary_and_preserves_whitespace(self):
        raw = "  Pro Football: Team to Make Postseason  "
        assert (
            rewrite_venue_league_vocabulary(raw)
            == "  NFL: teams to reach the postseason  "
        )

    def test_matching_keys_stay_unchanged(self):
        assert normalize_market_label("Pro Football: 2027 Champion") == "Champion"
        assert (
            get_merge_group(normalize_market_label("NCAA Tournament: Team to make Semifinals"))
            == "make_final_four"
        )
        assert get_whole_label_merge_group("AL MVP") == "al_mvp"
        assert normalize_market_label("UEFA Champions League: Team to advance to 2027 quarters") == (
            "UEFA Champions League: Team to advance to 2027 quarters"
        )
