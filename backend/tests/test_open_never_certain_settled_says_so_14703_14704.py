"""Open is never certain, and over is never open (#14703, #14704).

Two halves of one rule on the server.

* A SENTENCE states a chance somebody could still be wrong about. A quote sitting
  exactly on 0 or 1 is the floor or the ceiling of a book, not an answer, so the
  sentence says ``<1%`` / ``>99%`` beside a card that prints the same. Only a
  caller stating a result may print the two ends plainly.
* A GOLF TOURNAMENT with a named champion is over. The tour's own schedule can
  read "in-progress" for hours after the last putt, and the tournament's page
  went on listing live chances for a field whose winner its card already named.

Every name, market and price here is made up, and nothing reads the clock.
"""

import pytest

from app.routes.admin_ranking_eval import _card_entry_to_deck_item, _deck_percent_text
from app.utils.event_concept import _golf_status, golf_detail_to_envelope
from app.utils.feed_market_quality import _discover_binary_hero_percent
from app.utils.feed_reasons import _display_pct, compose_live_claim
from app.utils.kit_container_page_builder import _pct_display


class TestTheSentenceFormatter:
    @pytest.mark.parametrize(
        "probability, while_open, once_settled",
        [
            (0, "<1", "0"),
            (0.004, "<1", "<1"),
            (0.996, ">99", ">99"),
            (1, ">99", "100"),
            # Controls: nothing away from the two ends depends on the flag.
            (0.195, "20", "20"),
            (0.5, "50", "50"),
            (0.99, "99", "99"),
        ],
    )
    def test_open_and_settled_at_each_value(
        self, probability, while_open, once_settled
    ):
        assert _display_pct(probability) == while_open
        assert _display_pct(probability, settled=True) == once_settled

    def test_the_cards_own_whole_number_keeps_the_rule(self):
        assert _display_pct(1.0, 100) == ">99"
        assert _display_pct(0.0, 0) == "<1"
        assert _display_pct(0.7049, 71) == "71"

    def test_no_price_is_still_not_a_floor(self):
        """``None`` is "no price", and it must not collapse into "almost no chance"."""
        assert _display_pct(None) == "0"

    def test_a_game_quoted_at_the_ceiling_is_not_called_certain(self):
        claim = compose_live_claim(
            home_team="Riverton Hawks",
            away_team="Lakeside Bears",
            status="live",
            home_score=80,
            away_score=41,
            home_probability=1.0,
            away_probability=0.0,
            opening_home_prob=0.62,
            sport="basketball_nba",
        )
        assert claim is not None
        assert claim.sentence == "Riverton Hawks chance rose from 62% to >99%"


class TestEveryOtherServerCaller:
    """The same formatter answers for the container pages, the hero and the deck."""

    @pytest.mark.parametrize(
        "probability, text",
        [(0.0, "<1%"), (0.004, "<1%"), (0.62, "62%"), (0.996, ">99%"), (1.0, ">99%")],
    )
    def test_container_page_and_deck(self, probability, text):
        assert _pct_display(probability) == text
        assert _deck_percent_text({"probability": probability}) == text

    def test_the_deck_prints_the_row_a_reader_would_see(self):
        rows = [
            {
                "label": "Riverton",
                "market_id": 1,
                "probability": 1.0,
                "rendered_percent": 100,
            },
            {
                "label": "Lakeside",
                "market_id": 2,
                "probability": 0.41,
                "rendered_percent": 41,
            },
            {
                "label": "Hillview",
                "market_id": 3,
                "probability": 0.0,
                "rendered_percent": 0,
            },
        ]
        item = _card_entry_to_deck_item(
            {
                "slug": "snow",
                "title": "Will it snow this month?",
                "rows": rows,
                "stronger_single_alternative": {
                    "probability": 0.41,
                    "name": "Lakeside",
                },
            },
            pos=1,
            kind_slug="snow",
            relations=[],
            level="member",
        )
        assert '"value": ">99%"' in _json(item)
        assert '"value": "41%"' in _json(item)
        assert '"value": "<1%"' in _json(item)

    def test_the_hero_string_is_the_one_the_website_draws(self):
        def card(p):
            return {
                "top_outcomes": [
                    {
                        "name": "Yes",
                        "probability": p,
                        "rendered_percent": round(p * 100),
                    },
                    {
                        "name": "No",
                        "probability": 1 - p,
                        "rendered_percent": round((1 - p) * 100),
                    },
                ]
            }

        assert _discover_binary_hero_percent(card(1.0)) == ">99%"
        assert _discover_binary_hero_percent(card(0.07)) == "7%"


def _json(value) -> str:
    import json

    return json.dumps(value, default=str)


def _tournament(**extra) -> dict:
    return {
        "tournament": {
            "name": "Pine Valley Open",
            "slug": "pine-valley-open",
            "schedule_status": "in-progress",
            "champion": None,
            **extra,
        },
        "golfers": [
            {"name": "Avery Stone", "probability": 0.52},
            {"name": "Blake Rivers", "probability": 0.44},
            {"name": "Casey Moor", "probability": 0.03},
        ],
    }


class TestANamedChampionEndsTheTournament:
    def test_the_specimen_the_schedule_still_says_in_progress(self):
        envelope = golf_detail_to_envelope(
            "event:golf:pine-valley-open",
            "pine-valley-open",
            _tournament(champion="Blake Rivers"),
        )
        assert envelope["event"]["status"] == "settled"
        won = {c["name"]: c.get("won") for c in envelope["primary"]["competitors"]}
        # The winner is marked, and the last price leader is not.
        assert won == {"Avery Stone": None, "Blake Rivers": True, "Casey Moor": None}

    @pytest.mark.parametrize("schedule", ["in-progress", "live", "upcoming", "", None])
    def test_it_outranks_every_open_word_the_schedule_can_use(self, schedule):
        assert (
            _golf_status({"schedule_status": schedule, "champion": "Blake Rivers"})
            == "settled"
        )

    def test_CONTROL_no_champion_decides_exactly_as_before(self):
        assert (
            _golf_status({"schedule_status": "in-progress", "champion": None}) == "live"
        )
        assert _golf_status({"schedule_status": "in-progress"}) == "live"
        assert _golf_status({"schedule_status": "completed"}) == "settled"
        assert _golf_status({"schedule_status": ""}) == "upcoming"

    def test_CONTROL_a_live_field_is_passed_through_untouched(self):
        data = _tournament()
        envelope = golf_detail_to_envelope("k", "s", data)
        assert envelope["event"]["status"] == "live"
        assert envelope["primary"]["competitors"] is data["golfers"]

    def test_a_champion_with_no_row_of_their_own_crowns_nobody(self):
        """A cup side ESPN shortens, or a player outside the rows served."""
        envelope = golf_detail_to_envelope(
            "k", "s", _tournament(champion="Somebody Else")
        )
        assert envelope["event"]["status"] == "settled"
        assert not any(c.get("won") for c in envelope["primary"]["competitors"])
