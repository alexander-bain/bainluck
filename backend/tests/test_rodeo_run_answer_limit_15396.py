"""#15396 row 36: how many answers of one game the account keeps.

The website sends the newest 200 answers of a longer Rodeo run, because a save with
more is refused as a whole. Its half of this pair is ``longRodeoRunSaves.test.ts``:
whoever changes the number here changes it there.
"""

import pytest
from pydantic import ValidationError

from app.routes.guess_sync import GuessUserGameSaveIn


def _run(answers: int) -> dict:
    return {
        "game_kind": "rodeo",
        "day_pt": "2024-11-15",
        "client_game_id": "r-made-up",
        "cards_count": 480,
        "answers": [
            {
                "card_index": i,
                "card_id": f"srv-{i}",
                "card_kind": "rodeo",
                "topic": "Sports",
                "guess_value": 52,
                "answer_value": 50,
            }
            for i in range(answers)
        ],
    }


def test_a_long_run_is_taken_with_200_answers():
    assert len(GuessUserGameSaveIn(**_run(200)).answers) == 200


def test_a_save_with_more_than_200_answers_is_refused_as_a_whole():
    with pytest.raises(ValidationError, match="at most 200 items"):
        GuessUserGameSaveIn(**_run(201))
