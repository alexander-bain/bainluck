"""Guard for the self-check feed parser (Queue #193 Item 3, CLAUDE.md L1-L4
matching-table freshness note).

The feed returns a nested `items[].data` shape with a `type`
discriminator ('event' / 'futures' / 'tournament' / 'concept'). Only 'event'
cards carry game fields (home_team/away_team/sport); the others have sport=None
or no sport key. The old parser iterated every item and read ev.get("sport")
on non-event cards, which rendered every self-check row as `? @ ?` and made the
L1-L4 audit unrunnable. get_feed_events must filter to type == 'event'.
"""

import pytest

import scripts.audit_event_matching as aem


_MIXED_FEED = {
    "items": [
        {
            "type": "event",
            "data": {
                "id": 1,
                "sport": "basketball_nba",
                "home_team": "Celtics",
                "away_team": "Knicks",
                "status": "live",
            },
        },
        {
            "type": "event",
            "data": {
                "id": 2,
                "sport": "baseball_mlb",
                "home_team": "Rays",
                "away_team": "Red Sox",
                "status": "completed",
            },
        },
        # futures cards leak through the old status filter (status='open') but
        # have sport=None and no teams -> the `? @ ?` rows we must exclude.
        {
            "type": "futures",
            "data": {
                "id": 3,
                "sport": None,
                "name": "Will the U.S. confirm aliens exist?",
                "status": "open",
            },
        },
        {"type": "tournament", "data": {"name": "The Open Championship"}},
        {"type": "concept", "data": {"name": "Fight Night", "status": "upcoming"}},
    ]
}


def test_get_feed_events_returns_only_event_cards(monkeypatch):
    monkeypatch.setattr(aem, "api_get", lambda path: _MIXED_FEED)
    events = aem.get_feed_events()
    # only the two type=='event' cards, never futures/tournament/concept
    assert len(events) == 2
    assert {e["id"] for e in events} == {1, 2}
    # every returned event carries real game fields — no `? @ ?` rows
    for e in events:
        assert e.get("home_team")
        assert e.get("away_team")
        assert e.get("sport")


def test_get_feed_events_excludes_non_event_types(monkeypatch):
    monkeypatch.setattr(aem, "api_get", lambda path: _MIXED_FEED)
    events = aem.get_feed_events()
    names = {e.get("name") for e in events}
    # the futures/tournament/concept names must never appear
    assert "Will the U.S. confirm aliens exist?" not in names
    assert "The Open Championship" not in names
    assert "Fight Night" not in names


def test_get_feed_events_sport_filter_still_works(monkeypatch):
    monkeypatch.setattr(aem, "api_get", lambda path: _MIXED_FEED)
    events = aem.get_feed_events(sport="baseball_mlb")
    assert [e["id"] for e in events] == [2]


def test_get_feed_events_reads_the_sports_feed(monkeypatch):
    """#12516: Discover holds no single games, so the audit measured nothing."""
    asked: list[str] = []

    def _get(path: str) -> dict:
        asked.append(path)
        return _MIXED_FEED

    monkeypatch.setattr(aem, "api_get", _get)
    assert len(aem.get_feed_events()) == 2
    assert asked == ["/api/feed?mode=sports&limit=200"]


@pytest.mark.parametrize(
    "feed",
    [
        {},
        {"items": []},
        # The shape Discover answers with today: cards, and not one game.
        {"items": [i for i in _MIXED_FEED["items"] if i["type"] != "event"]},
    ],
)
def test_a_feed_with_no_games_stops_the_audit(monkeypatch, feed):
    monkeypatch.setattr(aem, "api_get", lambda path: feed)
    with pytest.raises(aem.NoGamesInFeed):
        aem.get_feed_events()
    monkeypatch.setattr("sys.argv", ["audit_event_matching.py", "--self-check", "--json"])
    with pytest.raises(SystemExit) as stopped:
        aem.main()
    assert stopped.value.code not in (0, None)


def test_a_sport_with_no_game_today_is_an_empty_list_not_an_error(monkeypatch):
    monkeypatch.setattr(aem, "api_get", lambda path: _MIXED_FEED)
    assert aem.get_feed_events(sport="icehockey_nhl") == []


def test_public_reads_are_spaced_out(monkeypatch):
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    clock = [100.0]
    slept: list[float] = []

    def _sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(aem, "urlopen", lambda req, timeout=0: _Resp())
    monkeypatch.setattr(aem, "_last_read_at", None)
    monkeypatch.setattr(aem.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(aem.time, "sleep", _sleep)
    for _ in range(3):
        aem.api_get("/x")
    assert slept == [aem.MIN_SECONDS_BETWEEN_READS] * 2
