"""The offline replay of Diverging Twins and Biggest Riser over a recorded history.

It runs on the practice history: invented names, and no price after October 1, 2025.
"""

from __future__ import annotations

import json
import os
import socket
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest

from app.utils import guess_movement_card_kinds as kinds
from scripts import movement_history as mh
from scripts import replay_movement_game_cards as replay

DAY = timedelta(days=1)
LAST = date(2025, 10, 1)


def _body() -> dict:
    """Three of the practice fields: enough for both kinds, and quick to replay."""
    body = mh.practice()
    body["markets"] = body["markets"][:3]
    return body


@pytest.fixture(scope="module")
def practice() -> mh.History:
    return mh.parse(json.dumps(_body()))


@pytest.fixture
def small(monkeypatch) -> None:
    monkeypatch.setattr(replay, "practice", _body)


def _cut(history: mh.History, at: datetime) -> mh.History:
    """The file as it would be if the recording had stopped at ``at``."""
    body = _body()
    body["exported_at"] = at.isoformat()
    for market in body["markets"]:
        for outcome in market["outcomes"]:
            for source, rows in outcome["readings"].items():
                outcome["readings"][source] = [r for r in rows if r[0] <= at.timestamp()]
            outcome["volume_24h"] = [r for r in outcome["volume_24h"] if r[0] <= at.timestamp()]
    return mh.parse(json.dumps(body))


# --- the days and refreshes it replays ----------------------------------------------------


def test_it_replays_every_midnight_whose_week_is_in_the_file(practice):
    days = replay.midnights(practice)
    assert days[-1] == LAST
    assert days == [days[0] + n * DAY for n in range(len(days))]
    # 36 days of prices: the first week-old midnight with a steady eight hours before it.
    assert days[0] == date(2025, 9, 3)
    assert replay.midnights(practice, last=2) == [LAST - DAY, LAST]


def test_the_last_midnight_is_one_in_pacific_time(practice):
    """At 8 PM Pacific the day is already over in UTC."""
    evening = datetime(2025, 10, 1, 3, tzinfo=timezone.utc)
    assert replay.midnights(_cut(practice, evening))[-1] == LAST - DAY


def test_refreshes_are_evenly_spaced_and_end_with_the_recording(practice):
    times = replay.refreshes(practice, hours=6, last_days=2)
    assert times[-1] == practice.exported_at
    assert {b - a for a, b in zip(times, times[1:])} == {timedelta(hours=6)}
    assert times[-1] - times[0] == 2 * DAY


def test_a_replay_begins_with_the_first_price_of_any_source(practice):
    """A week and its steady eight hours after that price, and not an hour before."""
    body = _body()
    first = datetime(2025, 9, 20, 16, tzinfo=timezone.utc)
    for market in body["markets"]:
        for outcome in market["outcomes"]:
            outcome["readings"] = {"kalshi": []}
    sources = body["markets"][1]["outcomes"][0]["readings"]
    sources["kalshi"] = [[int((first + 2 * DAY).timestamp()), 0.2, None, None, None]]
    sources["another"] = [
        [int((first + n * DAY).timestamp()), 0.2, None, None, None] for n in (0, 9)
    ]
    history = mh.parse(json.dumps(body))
    week = first + 7 * DAY + timedelta(hours=8)
    assert replay.refreshes(history, hours=1)[0] == week
    assert replay.midnights(history)[0] == date(2025, 9, 28)  # midnight is at 07:00 UTC
    sources.clear()
    nothing = mh.parse(json.dumps(body))
    assert replay.midnights(nothing) == replay.refreshes(nothing) == []


def test_the_clock_of_a_replay_is_the_end_of_its_recording(practice, monkeypatch):
    """The computer that recorded may be ahead of the one that replays."""

    class Behind(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2025, 9, 30, 12, tzinfo=timezone.utc)

    monkeypatch.setattr(kinds, "datetime", Behind)
    assert replay.midnights(practice)[-1] == LAST
    assert replay.daily(practice, [LAST]).midnights == 1


# --- what it finds ------------------------------------------------------------------------


def test_both_kinds_come_out_for_both_games(practice):
    daily = replay.daily(practice, [LAST])
    made = {(c["kind"], c["window_days"]) for c in daily.cards}
    assert made == {(kinds.TWINS, 7), (kinds.RISER, 7), (kinds.RISER, 30)}
    rodeo = replay.rodeo(practice, replay.refreshes(practice, hours=6, last_days=1))
    assert {(c["kind"], c["window_days"]) for c in rodeo.cards} == made


def test_no_card_was_ever_refused_by_the_validator(practice):
    """The two halves read the same prices two ways. On this history they never disagree."""
    found = replay.daily(practice, replay.midnights(practice, last=4))
    assert found.cards
    assert not [reason for reason in found.refusals if reason.startswith("not_proved")]


def test_a_midnight_card_is_proved_again_when_the_day_is_opened_later(practice):
    found = replay.daily(practice, [LAST - DAY])
    assert found.cards
    assert dict(found.opened_later) == {"still_true": len(found.cards)}


def test_a_day_is_looked_at_twice_and_never_beyond_the_end_of_the_file(practice, monkeypatch):
    looks = []
    monkeypatch.setattr(replay, "as_of", lambda _history, at: looks.append(at) or [])
    monkeypatch.setattr(
        replay, "movement_cards", lambda *_: kinds.Run(cards=(), refusals=Counter(few=1))
    )
    found = replay.daily(practice, [LAST - DAY, LAST])
    end = practice.exported_at
    assert looks == [end - DAY, end - DAY + timedelta(hours=9), end]
    assert (found.midnights, found.refusals) == (2, {"few": 2})


@pytest.mark.parametrize("ends, said", [(0, "still_true"), (-1, "recording_ends_first")])
def test_a_day_opened_as_the_recording_ends_is_still_proved(practice, ends, said):
    """Nine hours after a midnight is the last moment that is looked at."""
    opened = mh.PRACTICE_END - DAY + timedelta(hours=9)
    history = _cut(practice, opened + timedelta(seconds=ends))
    found = replay.daily(history, [LAST - DAY])
    assert found.cards
    assert dict(found.opened_later) == {said: len(found.cards)}


def test_a_midnight_card_that_no_longer_holds_is_counted_by_its_fault(practice, monkeypatch):
    monkeypatch.setattr(replay, "card_faults", lambda *_: ["too_old_now", "differs.front"])
    found = replay.daily(practice, [LAST - DAY])
    assert dict(found.opened_later) == {"too_old_now": len(found.cards)}


def test_a_card_that_nobody_could_open_later_is_not_called_still_true(practice):
    """The recording ends at its last midnight. Nobody knows the morning after."""
    found = replay.daily(practice, [LAST])
    assert dict(found.opened_later) == {"recording_ends_first": len(found.cards)}


def test_a_card_whose_market_settled_before_the_day_was_opened_is_counted_apart(practice):
    body = _body()
    settled = replay.daily(practice, [LAST - DAY]).cards[0]["evidence"]["options"][0]["market_id"]
    market = next(m for m in body["markets"] if m["id"] == settled)
    at = kinds.daily_clock(LAST - DAY).as_of + timedelta(hours=3)
    market["settled_at"] = at.isoformat()
    market["outcomes"][0].update(won=True, decided_at=at.isoformat())
    found = replay.daily(mh.parse(json.dumps(body)), [LAST - DAY])
    assert found.opened_later["settled_since"] >= 1
    assert found.opened_later["still_true"] >= 1
    assert sum(found.opened_later.values()) == len(found.cards)


@pytest.mark.parametrize("back", [0, 1, 3])
def test_a_replay_knows_nothing_from_after_the_instant(practice, back):
    """The file cut off at midnight gives the same cards as the whole file."""
    day = LAST - back * DAY
    at = kinds.daily_clock(day).as_of
    whole = replay.daily(practice, [day])
    short = replay.daily(_cut(practice, at), [day])
    assert short.cards == whole.cards
    assert short.refusals == whole.refusals


def test_a_rodeo_card_is_kept_with_new_numbers_or_retired_with_a_reason(practice):
    times = replay.refreshes(practice, hours=12, last_days=3)
    found = replay.rodeo(practice, times)
    retired = sum(n for reason, n in found.refreshed.items() if reason != "kept")
    assert found.refreshed["kept"] > 0
    assert len(found.standing) == len(found.cards) - retired
    ids = [card["card_id"] for card in found.cards]
    assert retired > 0 and len(ids) == len(set(ids))  # also of those that came back
    first = {}
    for card in found.cards:
        first.setdefault(card["card_id"], card)
    for card in found.standing.values():
        assert card["as_of"] == times[-1].isoformat()  # none is left with an old week on it
        assert first[card["card_id"]]["kind"] == card["kind"]


def _card(card_id: str, *outcomes: int, kind: str = kinds.RISER, window: int = 7, **fields) -> dict:
    options = [{"outcome_id": n, "market_id": 1} for n in outcomes]
    return {
        "card_id": card_id,
        "kind": kind,
        "window_days": window,
        "evidence": {"options": options},
        **fields,
    }


def test_the_bank_keeps_retires_and_tops_up(practice, monkeypatch):
    """Three refreshes. A contender has one seat for each kind and window."""
    made = [
        [
            _card("a", 1, 2, 3),
            _card("b", 3, 4, 5),
            _card("month", 1, 2, 3, window=30),
            _card("twins", 1, 2, kind=kinds.TWINS),
        ],
        [_card("c", 2, 6, 7), _card("d", 8, 9, 10)],
        [_card("c", 2, 6, 7)],
    ]
    runs = iter([kinds.Run(cards=tuple(cards), refusals=Counter(few=1)) for cards in made])
    monkeypatch.setattr(replay, "movement_cards", lambda *_: next(runs))

    def reread(card, _states, clock):
        if card["card_id"] == "a" and clock.as_of == times[2]:
            return None, "unsteady_now"
        return {**card, "read": clock.as_of}, None

    monkeypatch.setattr(replay, "refresh_card", reread)
    times = replay.refreshes(practice, hours=6)[-3:]
    found = replay.rodeo(practice, times)
    assert [card["card_id"] for card in found.cards] == ["a", "month", "twins", "d", "c"]
    assert {card_id: card.get("read") for card_id, card in found.standing.items()} == {
        "month": times[2],
        "twins": times[2],
        "d": times[2],
        "c": None,
    }
    assert (found.refreshes, found.refreshed, found.refusals) == (
        3,
        {"kept": 6, "unsteady_now": 1},
        {"few": 3},
    )


# --- what it says -------------------------------------------------------------------------


def test_the_summary_counts_each_game_by_kind_and_by_reason(practice):
    def dealt(kind, window, day, pairing="same_field"):
        return {"kind": kind, "window_days": window, "as_of": day, "pairing": pairing}

    days = replay.Daily(
        midnights=3,
        cards=[
            dealt(kinds.RISER, 7, 1),
            dealt(kinds.RISER, 30, 1),
            dealt(kinds.RISER, 7, 2),
            dealt(kinds.TWINS, 7, 2, "cross_world"),
        ],
        refusals=Counter(few=2, close=5, apart=2),
        opened_later=Counter(still_true=3, settled_since=1),
    )
    bank = replay.Rodeo(
        refreshes=9,
        cards=[dealt(kinds.TWINS, 7, 1)] * 2,
        refusals=Counter(few=4),
        refreshed=Counter(kept=1, gone=2),
        standing={"a": {}},
    )
    said = replay.summary(practice, days, bank)
    readings = sum(len(o["readings"]["kalshi"]) for m in _body()["markets"] for o in m["outcomes"])
    assert said == {
        "origin": "synthetic",
        "markets": 3,
        "outcomes": 13,
        "readings": readings,
        "daily": {
            "midnights": 3,
            "midnights_with_a_card": 2,
            "cards": {"biggest_riser 30d": 1, "biggest_riser 7d": 2, "diverging_twins 7d": 1},
            "pairings": {"same_field": 3, "cross_world": 1},
            "opened_later": {"still_true": 3, "settled_since": 1},
            "refusals": {"close": 5, "apart": 2, "few": 2},
        },
        "rodeo": {
            "refreshes": 9,
            "cards": {"diverging_twins 7d": 2},
            "refreshed": {"gone": 2, "kept": 1},
            "standing_at_the_end": 1,
            "refusals": {"few": 4},
        },
    }
    assert list(said["daily"]["refusals"]) == ["close", "apart", "few"]  # the largest first


def test_a_card_in_words_has_the_reveal_below_a_line():
    def option(label, line):
        return {"label": label, "line": line}

    card = {
        "front": {
            "context": None,
            "prompt": "Which one surged?",
            "stamp": "As of Wed Oct 1, 12:00 AM PT",
            "options": [
                option("Harbor Seals", "to win the 2026 Pell Cup"),
                option("Night Ferry", None),
            ],
        },
        "reveal": {
            "headline": "Harbor Seals surged.",
            "detail": "It went from 20% to 44%.",
            "rows": [{"label": "Harbor Seals", "text": "20% \u2192 44%"}],
        },
    }
    assert replay.in_words(card).splitlines() == [
        # fmt: off
        "Which one surged?", "  Harbor Seals \u00b7 to win the 2026 Pell Cup", "  Night Ferry",
        "As of Wed Oct 1, 12:00 AM PT", "  ---", "Harbor Seals surged.", "It went from 20% to 44%.",
        "  Harbor Seals: 20% \u2192 44%",
        # fmt: on
    ]


def test_the_latest_cards_of_each_kind_and_window_are_shown_in_turn():
    cards = [
        _card("old", 1),
        _card("month", 1, window=30),
        _card("new", 2),
        _card("twins", 1, kind=kinds.TWINS),
        _card("newest", 3),
    ]
    shown = replay.latest_of_each(cards, 2)
    assert [card["card_id"] for card in shown] == ["newest", "month", "twins", "new"]
    assert replay.latest_of_each(cards, 0) == []


# --- the command --------------------------------------------------------------------------


def _main(capsys, *argv) -> tuple[int, dict]:
    code = replay.main([str(a) for a in argv])
    return code, json.loads(capsys.readouterr().out)


def test_the_command_prints_counts_and_nothing_a_card_says(small, capsys):
    code, said = _main(capsys, "--synthetic", "--last", 2, "--refresh-hours", 12)
    assert code == 0
    assert said["origin"] == "synthetic"
    assert said["daily"]["midnights"] == 2
    assert said["daily"]["cards"]["diverging_twins 7d"] >= 1
    assert said["rodeo"]["refreshed"]["kept"] >= 1
    printed = json.dumps(said)
    for market in mh.practice()["markets"]:
        assert market["name"] not in printed
        assert not [o["name"] for o in market["outcomes"] if o["name"] in printed]


def test_cards_are_shown_in_words_only_when_asked(small, capsys):
    """One of each kind and window, with what the reveal adds under a line."""
    code = replay.main(["--synthetic", "--last", "1", "--refresh-hours", "24", "--show", "1"])
    out = capsys.readouterr().out
    assert code == 0
    assert out.count("As of Wed Oct 1, 12:00 AM PT") == 3
    for prompt in ("Which one surged?", "over the last 7 days?", "over the last 30 days?"):
        assert out.count(prompt) == 1
    assert " → " in out


def test_a_file_is_replayed_and_its_cards_are_written_privately(tmp_path, capsys):
    source, out = tmp_path / "history.json", tmp_path / "cards.json"
    source.write_text(json.dumps(_body()))
    code, said = _main(capsys, source, "--last", 1, "--refresh-hours", 24, "--out", out)
    assert code == 0
    assert os.stat(out).st_mode & 0o777 == 0o600
    cards = json.loads(out.read_text())
    assert len(cards["daily"]) == sum(said["daily"]["cards"].values())
    assert cards["origin"] == "synthetic"


def test_nothing_is_replayed_from_a_file_that_is_not_clear(tmp_path, capsys):
    source = tmp_path / "history.json"
    source.write_text('{"schema": "movement-history/v1", "schema": "movement-history/v1"}')
    assert _main(capsys, source) == (2, {"error": "invalid_history"})
    assert _main(capsys, tmp_path / "missing.json") == (2, {"error": "invalid_history"})


def test_cards_are_written_only_to_a_new_file_in_a_private_folder(
    small, tmp_path, capsys, monkeypatch
):
    monkeypatch.setattr(replay, "daily", lambda *_: replay.Daily())
    monkeypatch.setattr(replay, "rodeo", lambda *_: replay.Rodeo())
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "taken.json").write_text("mine")
    for name, error in (
        ("repo/cards.json", "inside_a_repository"),
        ("taken.json", "file_exists"),
        ("nowhere/cards.json", "cannot_be_written"),
    ):
        assert _main(capsys, "--synthetic", "--out", tmp_path / name) == (2, {"error": error})
    assert (tmp_path / "taken.json").read_text() == "mine"
    assert not [path for path in tmp_path.rglob("cards.json")]
    monkeypatch.chdir(tmp_path)  # ``--out "$CARDS"`` where nobody set it
    assert _main(capsys, "--synthetic", "--out", "") == (2, {"error": "file_exists"})


def test_a_disk_that_is_full_at_the_end_does_not_take_the_counts(
    small, tmp_path, capsys, monkeypatch
):
    """They are an hour's work."""
    monkeypatch.setattr(replay, "daily", lambda *_: replay.Daily(midnights=7))
    monkeypatch.setattr(replay, "rodeo", lambda *_: replay.Rodeo())

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(replay, "write_private", full)
    assert replay.main(["--synthetic", "--out", str(tmp_path / "cards.json")]) == 2
    counts, _, error = capsys.readouterr().out.rpartition("\n{")
    assert json.loads(counts)["daily"]["midnights"] == 7
    assert json.loads("{" + error) == {"error": "cannot_be_written"}


def test_a_slip_in_the_folder_is_told_before_the_work(small, tmp_path, capsys, monkeypatch):
    """A month of real markets takes an hour, and its counts would be lost."""

    def an_hour_of_work(*_):
        raise AssertionError("the folder was not looked at first")

    monkeypatch.setattr(replay, "daily", an_hour_of_work)
    (tmp_path / "cards.json").touch()
    for slip, error in (
        (tmp_path / "nowhere" / "cards.json", "cannot_be_written"),
        (tmp_path / "cards.json", "file_exists"),
    ):
        said = _main(capsys, "--synthetic", "--out", slip)
        assert said == (2, {"error": error})


def test_the_options_say_what_is_replayed_and_the_file_has_both_games(
    small, tmp_path, capsys, monkeypatch
):
    asked = []

    def daily(_history, days):
        asked.append(days)
        return replay.Daily(cards=[_card("day", 1, as_of="Oct 1", pairing="same_field")])

    def rodeo(_history, times):
        asked.append(times)
        return replay.Rodeo(cards=[_card("bank", 2)])

    monkeypatch.setattr(replay, "daily", daily)
    monkeypatch.setattr(replay, "rodeo", rodeo)
    out = tmp_path / "cards.json"
    assert _main(capsys, "--synthetic", "--last", 2, "--refresh-hours", 24, "--out", out)[0] == 0
    assert asked == [[LAST - DAY, LAST], [mh.PRACTICE_END - n * DAY for n in (2, 1, 0)]]
    written = json.loads(out.read_text())
    assert {game: [card["card_id"] for card in written[game]] for game in ("daily", "rodeo")} == {
        "daily": ["day"],
        "rodeo": ["bank"],
    }


@pytest.mark.parametrize(
    "given", [[], ["--synthetic", "history.json"]], ids=["nothing", "two at once"]
)
def test_one_history_is_replayed_at_a_time(small, monkeypatch, given):
    for reader in ("load", "parse"):
        monkeypatch.setattr(replay, reader, lambda *_: pytest.fail("a history was read"))
    with pytest.raises(SystemExit) as stopped:
        replay.main(given)
    assert stopped.value.code == 2


@pytest.mark.parametrize("option", ["--last", "--refresh-hours"])
@pytest.mark.parametrize("number", ["0", "-6", "20000000"])
def test_no_days_and_no_hours_are_refused(monkeypatch, option, number):
    """Refreshes that are no hours apart would never end, and some that are would end before year 1."""
    monkeypatch.setattr(replay, "midnights", lambda *_: pytest.fail("the replay began"))
    with pytest.raises(SystemExit) as stopped:
        replay.main(["--synthetic", option, number])
    assert stopped.value.code == 2


def test_it_opens_no_connection(small, monkeypatch, capsys):
    def refuse(*_a, **_k):
        raise AssertionError("the replay is offline")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(mh, "create_engine", refuse)
    code, _ = _main(capsys, "--synthetic", "--last", 1, "--refresh-hours", 24)
    assert code == 0


def test_a_recording_shorter_than_a_week_says_so(capsys, tmp_path):
    body = _body()
    cut = datetime(2025, 9, 28, tzinfo=timezone.utc).timestamp()
    for market in body["markets"]:
        for outcome in market["outcomes"]:
            outcome["readings"] = {
                s: [r for r in rows if r[0] >= cut] for s, rows in outcome["readings"].items()
            }
    source = tmp_path / "history.json"
    source.write_text(json.dumps(body))
    assert _main(capsys, source) == (2, {"error": "less_than_a_week"})
