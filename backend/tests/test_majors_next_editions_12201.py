"""#12201: each of the seven competitions whose calendar ran out has a next edition.

The Horizon Sentinel filed seven "calendar runs out" issues (#12136-#12142):
``majors_calendar.yaml`` had nothing after the 2026 edition of each. So the
settled US Open, Vuelta and Open Championship pages served
``competition.next_edition: null`` and showed no "Next edition" line. Fable read
each next date from its organizer or governing body; three aren't announced and
go in as approximate, which the served block now says, so the client can print
the month instead of a day.

#12430, #12431, #15752: the same for the Grammys, the Super Bowl and the Oscars, and
for the three competitions whose alarm was due within sixty days of that fix.

Config invariants against the real file, at a frozen instant (gotcha #44).
"""

import importlib
from datetime import date, datetime, timedelta, timezone

import pytest

from app.utils import competition_identity as ci
from app.utils.majors_calendar import load_calendar

# The package re-exports a task under this name, so import the module itself.
hs = importlib.import_module("app.tasks.horizon_sentinel")

NOW = datetime(2026, 11, 9, 17, 0, tzinfo=timezone.utc)

# competition -> (next edition's slug, start, end, date_confidence)
NEXT = {
    "mlb-all-star-game": ("mlb-all-star-2027", "2027-07-13", "2027-07-13", "confirmed"),
    "the-open-championship": ("the-open-championship-2027", "2027-07-15", "2027-07-18", "confirmed"),
    "us-open-tennis": ("us-open-tennis-2027", "2027-08-30", "2027-09-12", "approximate"),
    "vuelta-a-espana": ("vuelta-2027", "2027-09-04", "2027-09-26", "approximate"),
    "nfl-kickoff-game": ("nfl-kickoff-2027", "2027-09-10", "2027-09-10", "approximate"),
    "emmy-awards": ("emmys-2027", "2027-09-12", "2027-09-12", "approximate"),
    "abu-dhabi-grand-prix": ("f1-abu-dhabi-2027", "2027-12-12", "2027-12-12", "confirmed"),
}


def test_the_horizon_sentinel_finds_none_of_the_seven_running_out():
    running_out = {f["competition"] for f in hs.competitions_running_out(load_calendar(), NOW.date())}
    assert running_out.isdisjoint(NEXT), sorted(running_out & set(NEXT))


@pytest.mark.parametrize("competition", sorted(NEXT))
def test_each_competitions_last_edition_on_file_is_the_new_one(competition):
    slug, start, end, confidence = NEXT[competition]
    last = ci.editions_of(competition)[-1]
    assert (last["slug"], str(last["start"]), str(last["end"])) == (slug, start, end)
    assert last["date_confidence"] == confidence


@pytest.mark.parametrize(
    "concept_key,competition",
    [
        ("event:tennis:us-open-2026", "us-open-tennis"),
        ("event:cycling:vuelta-2026", "vuelta-a-espana"),
        ("event:golf:the-open-championship", "the-open-championship"),
        ("event:awards:emmys-2026", "emmy-awards"),
    ],
)
def test_a_settled_2026_page_serves_its_next_edition_with_its_confidence(concept_key, competition):
    slug, start, end, confidence = NEXT[competition]
    block = ci.competition_block(concept_key, now=NOW)
    assert block is not None and block["slug"] == competition
    assert block["next_edition"] == {
        "name": block["next_edition"]["name"],
        "slug": slug,
        "concept_key": block["next_edition"]["concept_key"],
        "start": start,
        "end": end,
        "date_confidence": confidence,
    }


def test_an_approximate_edition_says_so_and_a_confirmed_one_says_so():
    """The block passes the calendar's own word through; it never infers one."""
    masters = ci.competition_block("event:golf:the-masters", now=NOW)
    assert masters["next_edition"]["date_confidence"] == "confirmed"
    abu_dhabi = ci.competition_block("event:f1:abu-dhabi-2026", now=NOW)
    assert abu_dhabi["next_edition"]["slug"] == "f1-abu-dhabi-2026"
    assert abu_dhabi["next_edition"]["date_confidence"] == "approximate"


def test_the_open_keeps_its_durable_key_and_the_newest_edition_owns_it():
    from app.utils.majors_calendar import calendar_entry_by_concept_key

    entry = calendar_entry_by_concept_key()["event:golf:the-open-championship"]
    assert entry["slug"] == "the-open-championship-2027"


# --- #12430 / #12431 / #15752 -------------------------------------------------

# The morning the three open alarms were read.
ALARM_DAY = date(2026, 12, 23)

# competition -> (next edition's slug, start, end, date_confidence)
NEXT_2028 = {
    "grammy-awards": ("grammys-2028", "2028-02-06", "2028-02-06", "approximate"),
    "super-bowl": ("super-bowl-62", "2028-02-13", "2028-02-13", "confirmed"),
    "academy-awards": ("oscars-2028", "2028-03-05", "2028-03-05", "confirmed"),
    "march-madness": ("march-madness-2028", "2028-03-14", "2028-04-03", "approximate"),
    "the-masters": ("masters-2028", "2028-04-06", "2028-04-09", "confirmed"),
    "wrestlemania": ("wrestlemania-44", "2028-04-08", "2028-04-09", "approximate"),
}


@pytest.mark.parametrize("days_on", [0, 30, 60])
def test_nothing_runs_out_that_day_or_in_the_sixty_days_after(days_on):
    day = ALARM_DAY + timedelta(days=days_on)
    assert hs.competitions_running_out(load_calendar(), day) == []


@pytest.mark.parametrize("competition", sorted(NEXT_2028))
def test_each_2028_edition_is_on_file(competition):
    slug, start, end, confidence = NEXT_2028[competition]
    entry = next(e for e in ci.editions_of(competition) if e["slug"] == slug)
    assert (str(entry["start"]), str(entry["end"])) == (start, end)
    assert entry["date_confidence"] == confidence


@pytest.mark.parametrize(
    "competition,slug,start,end",
    [
        # Two rows were a week early: with a 2028 row behind them, the real event
        # would have been called over before it was played.
        ("super-bowl", "super-bowl-61", "2027-02-14", "2027-02-14"),
        ("wrestlemania", "wrestlemania-43", "2027-04-10", "2027-04-11"),
        ("grammy-awards", "grammys-2027", "2027-02-07", "2027-02-07"),
        ("academy-awards", "oscars-2027", "2027-03-14", "2027-03-14"),
    ],
)
def test_the_2027_edition_is_next_until_its_announced_last_day(competition, slug, start, end):
    last_day = datetime.fromisoformat(f"{end}T12:00:00+00:00")
    entry = ci.next_edition(competition, last_day)
    assert (entry["slug"], str(entry["start"]), str(entry["end"])) == (slug, start, end)
    assert entry["date_confidence"] == "confirmed"
    assert ci.next_edition(competition, last_day + timedelta(days=1))["slug"] != slug


@pytest.mark.parametrize("days_after", [-30, 0, 1, 400])
def test_a_dated_page_names_its_own_edition_before_and_after_the_ceremony(days_after):
    """An awards page prints no date of its own, so its header borrows the block's.
    With `next_edition` alone, "The Oscars 2027" would read March 2028 the next day."""
    ceremony = datetime(2027, 3, 14, 12, tzinfo=timezone.utc)
    block = ci.competition_block(
        "event:awards:oscars-2027", now=ceremony + timedelta(days=days_after)
    )
    assert block["edition"]["slug"] == "oscars-2027"
    assert block["edition"]["start"] == "2027-03-14"


@pytest.mark.parametrize(
    "standing_key",
    ["event:golf:the-masters", "event:golf:ryder-cup", "event:golf:the-open-championship"],
)
def test_a_standing_page_is_no_edition_in_particular(standing_key):
    """The Open's rows carry the standing key itself, so a bare key match would call
    its page the last row on file."""
    block = ci.competition_block(standing_key, now=NOW)
    assert block["edition"] is None
    assert block["next_edition"] is not None


def test_the_2028_masters_row_does_not_take_the_masters_page_from_the_2027_one():
    """The last row on a concept key owns it, and that row's dates drive the pin. The
    2028 row may take the standing key once the 2027 tournament is over, not before."""
    from app.utils.majors_calendar import calendar_entry_by_concept_key

    owner = calendar_entry_by_concept_key().get("event:golf:the-masters")
    assert owner is None or owner["slug"] == "masters-2027"
