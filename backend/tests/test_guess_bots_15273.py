"""The AI bots play the day's cards at night, and only whole games are shown (#15273)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.routes import guess_bots as route
from app.routes import guess_funnel
from app.services import durable_snapshots, get_db_rw, llm_request
from app.services.llm_models import (
    ASTRA_MODEL,
    GEMINI_MODEL,
    MODELS,
    STRONGEST_MODEL,
    cost_upper_bound_usd,
    estimate_cost_usd,
)
from app.tasks import guess_bots as task
from app.utils import guess_bots
from app.utils.durable_state import EnvelopeRead
from app.utils.guess_daily import full_guess, full_points

NOW = datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc)  # 1:00 PM PT
DAY = date(2025, 6, 15)
URL = "/api/guess/bots"


def card(n, kind, **more):
    return {
        "id": f"c{n}",
        "kind": kind,
        "prompt": f"Question {n}",
        "context": f"Shown only after the answer to {n}",
        **more,
    }


def two(n):
    options = [{"label": f"This {n}", "percent": 61}, {"label": f"That {n}", "percent": 22}]
    return card(n, "versus", options=options)


CARDS = (
    [card(n, "side", answer=77) for n in (1, 2, 3)]
    + [two(4), two(5)]
    + [card(n, "four", options=[10, 30, 50, 70], answer=30) for n in range(6, 11)]
    + [card(n, "chance", answer=43) for n in range(11, 16)]
)


def reply(**change):
    rows = [{"card": n, "answer": 1 if n <= 10 else 40, "why": "It is early yet."} for n in range(1, 16)]
    for n, value in change.items():
        rows[int(n[1:]) - 1].update(value)
    return json.dumps({"answers": rows})


# What a bot is shown, and what counts as a game


def test_a_bot_sees_the_words_before_the_answer_and_never_the_answer():
    system, user = guess_bots.build_messages(CARDS, "2025-06-15")
    text = user["content"]
    assert [m["role"] for m in (system, user)] == ["system", "user"]
    assert "15. Question 15" in text and "0 = This 4, 1 = That 4" in text
    assert "0 = 10%, 1 = 30%, 2 = 50%, 3 = 70%" in text
    for hidden in ("77", "61", "22", "43", "Shown only after"):
        assert hidden not in text


def test_a_card_kind_the_daily_does_not_use_is_refused():
    with pytest.raises(ValueError):
        guess_bots.build_messages([card(1, "duo")], "2025-06-15")


def test_fifteen_answers_a_player_could_give_are_a_game():
    game = guess_bots.read_game(CARDS, f"```json\n{reply()}\n```")
    assert game["answers"] == [1] * 10 + [40] * 5
    assert game["reasons"] == ["It is early yet."] * 15


@pytest.mark.parametrize(
    "text",
    [
        "I would rather not.",
        "{}",
        '{"answers": [1, 2, 3]}',
        '{"answers": 4}',
        reply(c1={"answer": 2}),
        reply(c1={"answer": "1"}),
        reply(c1={"answer": True}),
        reply(c15={"answer": 101}),
        reply(c15={"answer": 40.5}),
        reply(c2={"card": 1}),
        reply(c2={"card": 16}),
    ],
)
def test_anything_less_is_no_game(text):
    assert guess_bots.read_game(CARDS, text) is None


def test_a_line_that_cannot_be_shown_is_left_out_and_the_answer_stands():
    game = guess_bots.read_game(
        CARDS,
        reply(
            c1={"why": "See https://example.com"},
            c2={"why": "x" * 161},
            c3={"why": None},
            c4={"why": "  Too   far\noff. "},
        ),
    )
    assert game["reasons"][:5] == ["", "", "", "Too far off.", "It is early yet."]
    assert game["answers"][:4] == [1, 1, 1, 1]


@pytest.mark.parametrize(
    "line",
    [
        "Place a bet now.",
        "Make a wager today.",
        "A safe bet, really.",
        "Betting on them would pay.",
        "Gamble on the underdog.",
        "The odds are long.",
        "Put your money on Boston.",
        "Risk $20 on it.",
        "Bookmakers like them.",
    ],
)
def test_a_line_in_betting_words_is_left_out_and_the_answer_stands(line):
    game = guess_bots.read_game(CARDS, reply(c1={"why": line}))
    assert game["reasons"][0] == "" and game["reasons"][1] == "It is early yet."
    assert game["answers"][0] == 1


@pytest.mark.parametrize(
    "line",
    ["They have a better team.", "It is close between the two.", "Their best player is back.", "Alphabet is growing fast.", "It rarely happens this early."],
)
def test_an_ordinary_line_is_kept(line):
    assert guess_bots.read_game(CARDS, reply(c1={"why": line}))["reasons"][0] == line


def test_only_a_higher_score_than_every_bot_beats_them():
    pack = {"cards": CARDS}
    best = [full_guess(c) for c in CARDS]
    top = sum(full_points(c) for c in CARDS)
    games = {"fable": guess_bots.read_game(CARDS, reply()), "astra": {"answers": best, "reasons": [""] * 15}}
    payload = {"cards": guess_bots.cards_fingerprint(CARDS), "games": games}
    assert guess_bots.best_score(payload, pack) == top
    assert guess_bots.record_against([(top, payload, pack), (top + 1, payload, pack), (0, None, pack)]) == {
        "beat_days": 1,
        "total_days": 2,
    }
    assert guess_bots.record_against([(top, None, pack), (top, payload, {"cards": CARDS[:5]})]) is None


async def test_many_stored_days_are_read_at_once_and_a_failure_is_no_absence():
    asked = ["guess-bots:2025-06-14", "guess-bots:2025-06-15"]
    rows = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))
    db = SimpleNamespace(execute=AsyncMock(return_value=rows))
    reads = await durable_snapshots.read_snapshots(db, asked + asked)
    assert {one: read.missing for one, read in reads.items()} == dict.fromkeys(asked, True)
    assert db.execute.await_count == 2  # the time limit, then one query for all of them
    assert db.execute.await_args.args[1] == {"identities": asked}

    db.execute.side_effect = RuntimeError("no database")
    reads = await durable_snapshots.read_snapshots(db, asked)
    assert [read.unavailable for read in reads.values()] == [True, True]

    db.execute.reset_mock()
    assert await durable_snapshots.read_snapshots(db, []) == {}
    db.execute.assert_not_awaited()


def test_a_game_on_other_cards_is_not_shown():
    game = guess_bots.read_game(CARDS, reply())
    payload = {"cards": guess_bots.cards_fingerprint(CARDS), "games": {"fable": game, "other": game}}
    assert list(guess_bots.games_for(payload, CARDS)) == ["fable"]
    changed = [*CARDS[:14], card(15, "chance", answer=43, prompt="Another question")]
    assert guess_bots.games_for(payload, changed) == {}


# The night's run


class _Refused(Exception):
    """The provider said no before generating anything, so nothing is charged."""


class _Night:
    """Today's cards, the stored row and the three providers, all in memory."""

    def __init__(self):
        self.row = None
        self.read_status = None
        self.write_status = "ok"
        #: Which writes of the night fail, counted from 1.
        self.failed_writes = set()
        self.writes = 0
        self.replies = {bot.key: reply() for bot in guess_bots.BOTS}
        self.no_key = set()
        self.asked = []
        self.cost = 0.05

    async def read(self, _db, _identity, **_kwargs):
        status = self.read_status or ("ok" if self.row else "missing")
        return EnvelopeRead(status=status, tier="durable", envelope=self.row)

    async def publish(self, _db, envelope, *, expected_generation):
        assert (self.row.generation if self.row else None) == expected_generation
        self.writes += 1
        if self.writes in self.failed_writes:
            return {"status": "error"}
        if self.write_status == "ok":
            self.row = envelope
        return {"status": self.write_status}

    def client(self, bot):
        return None if bot.key in self.no_key else SimpleNamespace(key=bot.key)

    def complete(self, name, client, *, job_budget, **kwargs):
        assert name == "guess_bot_play"
        assert "tools" not in kwargs and kwargs["max_retries"] == 0
        self.asked.append((client.key, kwargs["model_override"]))
        assert client.key in self.row.payload["asked"], "asked before it was written down"
        answer = self.replies[client.key]
        if isinstance(answer, _Refused):
            raise answer
        if not job_budget._reserve(llm_request._to_micros(self.cost)):
            raise llm_request.LLMBudgetExceeded("job budget exhausted")
        if isinstance(answer, Exception):
            raise answer
        message = SimpleNamespace(message=SimpleNamespace(content=answer))
        return llm_request.ChatResult(SimpleNamespace(choices=[message]), "m", self.cost)


@pytest.fixture
def night():
    held = _Night()

    @asynccontextmanager
    async def session(**_kwargs):
        yield SimpleNamespace()

    edition = SimpleNamespace(pack_json={"cards": CARDS})
    with patch.object(task, "get_task_session", session), \
         patch.object(task, "get_or_freeze_daily_edition", new=AsyncMock(return_value=edition)), \
         patch.object(task, "read_snapshot", side_effect=held.read), \
         patch.object(task, "publish_cas_snapshot", side_effect=held.publish), \
         patch.object(task, "STORE_WAIT_S", 0), \
         patch.object(task, "build_client", side_effect=held.client), \
         patch.object(task, "complete_chat_detailed", side_effect=held.complete):
        yield held


async def test_three_bots_play_once_and_later_runs_ask_nobody(night):
    first = await task.run_play_guess_bots(now_utc=NOW)
    assert first["terminal"] == "complete"
    assert first["played"] == ["fable", "astra", "gemini"]
    assert first["spent_usd"] == pytest.approx(0.15)
    assert night.asked == [("fable", STRONGEST_MODEL), ("astra", ASTRA_MODEL), ("gemini", GEMINI_MODEL)]
    assert set(night.row.payload) == {"cards", "games", "asked", "earlier_usd"}
    assert night.row.payload["asked"] == pytest.approx({"fable": 0.05, "astra": 0.05, "gemini": 0.05})
    again = await task.run_play_guess_bots(now_utc=NOW)
    assert again["terminal"] == "complete" and len(night.asked) == 3


async def test_a_bot_that_may_have_played_is_left_out_for_the_day(night):
    night.replies["astra"] = RuntimeError("the connection dropped")
    night.replies["gemini"] = "no idea"
    first = await task.run_play_guess_bots(now_utc=NOW)
    assert first["terminal"] == "partial" and first["played"] == ["fable"]
    assert first["left_out"]["gemini"] == "not_a_whole_game"
    assert set(night.row.payload["games"]) == {"fable"}
    # Both replies were paid for, or may have been.
    assert guess_bots.spent_in(night.row.payload) == pytest.approx(0.15)
    night.replies["astra"] = night.replies["gemini"] = reply()
    again = await task.run_play_guess_bots(now_utc=NOW)
    assert again["played"] == ["fable"]
    assert again["left_out"] == {"astra": "asked_already", "gemini": "asked_already"}
    assert [key for key, _ in night.asked] == ["fable", "astra", "gemini"]


async def test_a_bot_whose_provider_refused_is_asked_again_later(night):
    night.replies["astra"] = _Refused("busy")
    assert (await task.run_play_guess_bots(now_utc=NOW))["played"] == ["fable", "gemini"]
    assert guess_bots.spent_in(night.row.payload) == pytest.approx(0.10)
    night.replies["astra"] = reply()
    assert (await task.run_play_guess_bots(now_utc=NOW))["terminal"] == "complete"
    assert [key for key, _ in night.asked] == ["fable", "astra", "gemini", "astra"]


@pytest.mark.parametrize("place", [0, 1, 2])
async def test_a_game_that_could_not_be_stored_is_never_played_twice(night, place):
    # Each bot takes two writes: before it is asked, and its game. All three tries of that game fail.
    night.failed_writes = {2 * place + 2 + n for n in range(task.STORE_TRIES)}
    for _ in range(3):
        done = await task.run_play_guess_bots(now_utc=NOW)
    keys = [bot.key for bot in guess_bots.BOTS]
    assert sorted(key for key, _ in night.asked) == sorted(keys)
    assert done["played"] == [key for key in keys if key != keys[place]]
    # What it may have cost stays taken, at the most it can be.
    most = cost_upper_bound_usd(
        guess_bots.BOTS[place].model, guess_bots.build_messages(CARDS, "2025-06-15"), task.MAX_OUTPUT_TOKENS
    )
    assert night.row.payload["asked"][keys[place]] == pytest.approx(most, abs=1e-6)
    assert done["spent_usd"] == pytest.approx(0.10 + most, abs=1e-3)


async def test_a_game_is_stored_on_a_later_try(night):
    night.failed_writes = {2, 3}
    done = await task.run_play_guess_bots(now_utc=NOW)
    assert done["terminal"] == "complete" and len(night.asked) == 3


async def test_changed_cards_are_played_again_within_the_same_limit(night):
    await task.run_play_guess_bots(now_utc=NOW)
    changed = [*CARDS[:14], card(15, "chance", answer=43, prompt="Another question")]
    edition = SimpleNamespace(pack_json={"cards": changed})
    with patch.object(task, "get_or_freeze_daily_edition", new=AsyncMock(return_value=edition)):
        done = await task.run_play_guess_bots(now_utc=NOW)
    assert done["terminal"] == "complete" and len(night.asked) == 6
    assert done["spent_usd"] == pytest.approx(0.30)
    assert guess_bots.spent_in(night.row.payload) == pytest.approx(0.30)


async def test_a_missing_key_is_named_and_the_others_play(night, caplog):
    night.no_key = {"gemini"}
    with caplog.at_level("WARNING", logger=task.logger.name):
        done = await task.run_play_guess_bots(now_utc=NOW)
    assert done["played"] == ["fable", "astra"]
    assert "bot=gemini why=no_key:GEMINI_API_KEY" in caplog.text


async def test_the_nights_limit_holds_over_every_run(night):
    night.cost = 0.45
    first = await task.run_play_guess_bots(now_utc=NOW)
    assert first["played"] == ["fable", "astra"]
    assert first["left_out"] == {"gemini": "over_the_nights_limit"}
    second = await task.run_play_guess_bots(now_utc=NOW)
    assert second["played"] == ["fable", "astra"]
    assert second["spent_usd"] <= task.MAX_USD_PER_NIGHT


async def test_when_nothing_can_be_written_down_nobody_is_asked(night):
    night.write_status = "error"
    done = await task.run_play_guess_bots(now_utc=NOW)
    assert done["terminal"] == "failed" and night.asked == []


async def test_when_the_spending_cannot_be_read_nobody_is_asked(night):
    night.read_status = "unavailable"
    assert (await task.run_play_guess_bots(now_utc=NOW))["terminal"] == "failed"
    assert night.asked == []


def test_the_most_a_night_can_reserve_fits_the_limit():
    long_cards = [{**c, "prompt": "x" * 140} for c in CARDS]
    messages = guess_bots.build_messages(long_cards, "2025-06-15")
    most = sum(cost_upper_bound_usd(bot.model, messages, task.MAX_OUTPUT_TOKENS) for bot in guess_bots.BOTS)
    assert most <= task.MAX_USD_PER_NIGHT == 1.0


def test_a_client_is_built_only_with_a_key(monkeypatch):
    for bot in guess_bots.BOTS:
        monkeypatch.delenv(bot.key_env, raising=False)
        assert task.build_client(bot) is None


def test_googles_hidden_thinking_is_charged():
    usage = SimpleNamespace(prompt_tokens=1_000, completion_tokens=500, total_tokens=4_000)
    spec = MODELS[GEMINI_MODEL]
    assert estimate_cost_usd(GEMINI_MODEL, usage) == pytest.approx(
        (1_000 * spec.input_per_m + 3_000 * spec.output_per_m) / 1_000_000
    )
    assert estimate_cost_usd(ASTRA_MODEL, usage) == pytest.approx((1_000 * 8 + 500 * 40) / 1_000_000)


# What a reader gets


def _get(day, *, pack, envelope=None, status=None):
    app = FastAPI()
    app.include_router(route.router)

    async def _db():
        yield SimpleNamespace(scalar=AsyncMock(return_value=pack))

    app.dependency_overrides[get_db_rw] = _db
    read = EnvelopeRead(status=status or ("ok" if envelope else "missing"), tier="durable", envelope=envelope)
    with patch.object(guess_funnel, "_now_utc", return_value=NOW), \
         patch.object(route, "read_snapshot", new=AsyncMock(return_value=read)):
        return TestClient(app).get(URL, params={"day": day})


def test_the_reply_has_each_bot_that_played_and_no_spending():
    game = guess_bots.read_game(CARDS, reply())
    envelope = SimpleNamespace(
        payload={
            "cards": guess_bots.cards_fingerprint(CARDS),
            "games": {"gemini": game, "fable": game},
            "asked": {"gemini": 0.1, "fable": 0.1},
            "earlier_usd": 0.0,
        }
    )
    got = _get("2025-06-15", pack={"cards": CARDS}, envelope=envelope)
    assert got.headers["Cache-Control"] == "public, max-age=300"
    assert [bot["name"] for bot in got.json()["bots"]] == ["Fable", "Gemini"]
    assert set(got.json()) == {"day", "bots"}
    assert set(got.json()["bots"][0]) == {"key", "name", "answers", "reasons"}


def test_without_games_there_are_no_bots():
    assert _get("2025-06-15", pack={"cards": CARDS}, status="missing").json()["bots"] == []
    assert _get("2025-06-14", pack=None).json()["bots"] == []
    assert _get("2025-06-16", pack=None).status_code == 404


@pytest.mark.parametrize("status", ["unavailable", "malformed"])
def test_a_failed_read_is_not_kept_as_a_day_without_bots(status):
    got = _get("2025-06-15", pack={"cards": CARDS}, status=status)
    assert got.status_code == 503
    assert "Cache-Control" not in got.headers


def test_the_app_and_the_schedule_have_them():
    from app.main import app
    from app.tasks import celery_app

    assert any(getattr(r, "path", None) == URL for r in app.routes)
    beat = celery_app.conf.beat_schedule["play-guess-bots"]
    assert beat["task"] in celery_app.tasks
    assert beat["schedule"].hour == {8, 10, 13}


def test_they_play_before_the_backlog_and_never_beside_the_scout():
    """On `background` the first night's run was still queued hours into the day (#15273)."""
    from app.tasks import SCOUT_NIGHTLY_QUEUE, _HEAVY_KEEP_ON_BACKGROUND, celery_app

    beats = celery_app.conf.beat_schedule
    beat, scout = beats["play-guess-bots"], beats["discover-fun-scout-nightly"]
    assert beat["options"]["queue"] == SCOUT_NIGHTLY_QUEUE == scout["options"]["queue"]
    assert celery_app.conf.task_routes[beat["task"]] == {"queue": SCOUT_NIGHTLY_QUEUE}
    assert beat["task"] not in _HEAVY_KEEP_ON_BACKGROUND

    def starts(entry):
        when = entry["schedule"]
        return [hour * 60 + minute for hour in when.hour for minute in when.minute]

    def longest(entry):
        return celery_app.tasks[entry["task"]].time_limit / 60

    for bots_at in starts(beat):
        for scout_at in starts(scout):
            assert bots_at + longest(beat) <= scout_at or scout_at + longest(scout) <= bots_at


def test_each_bot_is_asked_at_low_effort_in_its_own_makers_shape(monkeypatch):
    """One registered effort for the task: the night's cost rests on it, and "max" is the
    first model's own default."""
    from app.services.llm_models import chat_request_kwargs

    for name in ("LLM_MODEL", "LLM_MODEL_GUESS_BOT_PLAY", "LLM_EFFORT_GUESS_BOT_PLAY"):
        monkeypatch.delenv(name, raising=False)
    sent = {
        bot.key: chat_request_kwargs(
            "guess_bot_play", max_output_tokens=50, temperature=0.0, model_override=bot.model
        )
        for bot in guess_bots.BOTS
    }
    assert sent == {
        "fable": {"model": STRONGEST_MODEL, "max_tokens": 50, "output_config": {"effort": "low"}},
        "astra": {"model": ASTRA_MODEL, "max_completion_tokens": 50, "reasoning_effort": "low"},
        "gemini": {"model": GEMINI_MODEL, "max_completion_tokens": 50, "reasoning_effort": "low"},
    }
