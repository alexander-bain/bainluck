"""#11620: an answer that covers several Fed meetings says what happens at which one.

"Fed decisions (Oct-Jan)" listed "Pause-Hike-Hike". A reader could not tell which
meeting each word was about. The answer now reads "Oct no change, Dec hike, Jan hike".
"""

from __future__ import annotations

import itertools
import re

import pytest

from app.utils.container_machinery import _clean_outcome_label
from app.utils.plain_rate_outcome import plain_rate_outcome_label
from app.utils.series_card_labels import reader_outcome_name

_WORD = {"Cut": "cut", "Hike": "hike", "Pause": "no change"}

# Every span of three meetings in a row, as the venue titles it, with the month of each
# meeting. ``None``: the Fed holds that meeting in April or May, October or November,
# depending on the year, so no month is printed for it.
_SPANS = {
    "Fed decisions (Jan-Apr)": ["Jan", "Mar", "Apr"],
    "Fed decisions (Mar-Jun)": ["Mar", None, "Jun"],
    "Fed decisions (Apr-Jul)": ["Apr", "Jun", "Jul"],
    "Fed decisions (May-Jul)": ["May", "Jun", "Jul"],
    "Fed decisions (Jun-Sep)": ["Jun", "Jul", "Sep"],
    "Fed decisions (Jul–Oct)": ["Jul", "Sep", "Oct"],
    "Fed decisions (Sep–Dec)": ["Sep", None, "Dec"],
    "Fed decisions (Oct-Jan)": ["Oct", "Dec", "Jan"],
    "Fed decisions (Dec-Mar)": ["Dec", "Jan", "Mar"],
    "Fed decisions December 2026 to March 2027?": ["Dec", "Jan", "Mar"],
    "Will the FOMC do this in the next three decisions (Oct-Dec-Jan)?": ["Oct", "Dec", "Jan"],
}


def _label(name: str, title: str | None) -> str:
    return reader_outcome_name(None, name, market_name=title) or name


def test_the_reported_market_reads_meeting_by_meeting():
    title = "Fed decisions (Oct-Jan)"
    assert _label("Pause-Hike-Hike", title) == "Oct no change, Dec hike, Jan hike"
    assert _label("Pause-Hike-Pause", title) == "Oct no change, Dec hike, Jan no change"
    assert _label("Pause-Pause-Pause", title) == "No change at all 3 meetings"
    assert _label("Other", title) == "Other"


@pytest.mark.parametrize("dash", ["-", "–", "—", " - "])
@pytest.mark.parametrize("title", list(_SPANS))
def test_every_path_on_every_span_names_its_meetings(title: str, dash: str):
    months = _SPANS[title]
    seen = set()
    for steps in itertools.product(_WORD, repeat=3):
        text = _label(dash.join(steps), title)
        if len(set(steps)) == 1:
            assert text.lower() == f"{_WORD[steps[0]]} at all 3 meetings"
        else:
            assert text.split(", ") == [
                f"{month or 'then'} {_WORD[step]}" for month, step in zip(months, steps)
            ]
        assert len(text) <= 39, "longer than one row of a 390 px phone"
        seen.add(text)
    assert len(seen) == 27, "two different paths may never read the same"


@pytest.mark.parametrize(
    "title",
    [
        None,
        "Fed decisions in the next three meetings?",
        "Fed decisions (Aug-Dec)",  # no meeting in August
        "Fed decisions (Oct-Mar)",  # four meetings, three words
        "Fed decisions (Oct-Dec)",  # two meetings, three words
        "Bank of Japan decisions (Oct-Jan)",  # another bank has other dates
        "Federated Hermes decisions (Oct-Jan)",
        "Fed: Mary and Jane decide",  # names are not months
    ],
)
def test_no_month_is_guessed(title: str | None):
    assert _label("Pause-Hike-Cut", title) == "No change, hike, cut"


def test_two_and_four_meetings():
    assert _label("Hold-Cut", "Fed decisions (Oct-Dec)") == "Oct no change, Dec cut"
    assert _label("Hold-Cut", "Fed decisions (Oct-Jan)") == "No change, cut"
    assert _label("Hold-Hold", "Fed decisions (Oct-Dec)") == "No change at both meetings"
    assert (
        _label("Cut-Cut-Pause-Pause", "Fed decisions (Oct-Mar)")
        == "Oct cut, Dec cut, Jan no change, Mar no change"
    )


@pytest.mark.parametrize(
    "name",
    [
        "Other",
        "Yes",
        "Cut",
        "Pause",
        "No change",
        "Cut-off",
        "Hike-Smith",
        "Pause-Hike-Rain",
        "Spider-Man",
        "Pause-",
        "Oct-Dec-Jan",
        "2-1",
        "",
    ],
)
def test_other_answers_keep_their_words(name: str):
    assert plain_rate_outcome_label(name, market_name="Fed decisions (Oct-Jan)") is None


def test_a_single_meeting_keeps_the_wording_of_13196():
    title = "Fed Decision in March?"
    assert _label("25 bps increase", title) == "Quarter-point increase"
    assert _label("50+ bps decrease", title) == "Half-point or larger cut"
    assert _label("No change", title) == "No change"


def test_the_grouping_card_drops_the_venues_shorthand_too():
    text = _clean_outcome_label("Pause-Hike-Hike")
    assert not re.search(r"pause", text, re.IGNORECASE)
    assert text == "No change, hike, hike"
