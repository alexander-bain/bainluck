"""#14691: the two old pushes are off the schedule (179-A), but when one ran it went
to everybody who had not said no, devices without an account too. The owner's rule is
the other way round: a notification comes only when asked for (172-A, 525). The save
broke it as well: switching the summary stored a yes to both of the others.

Real models, the real save and a real session on an in-memory database; only the
sending is replaced.
"""

from __future__ import annotations

import ast
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.tasks.push_notifications as push
from app.models.models import (
    DeviceToken,
    FuturesMarket,
    FuturesOutcome,
    Sport,
    Team,
    User,
    UserFavorite,
    UserPin,
    UserPreference,
)
from app.routes.user import (
    UpdatePushPreferencesRequest,
    get_preferences,
    update_push_preferences,
)

TASKS = Path(push.__file__).resolve().parent
MARKET_ID = 61
SENDERS = {
    "daily_challenge": push._send_daily_challenge_push,
    "big_moves": push._send_big_move_alerts,
}


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


def _people(name: str) -> dict[str, dict | None]:
    """Who has a device, and what is stored about them. Everybody pinned the market."""
    other = next(key for key in SENDERS if key != name)
    return {
        "said yes": {name: True},
        "said no": {name: False},
        "never asked": {},
        "nothing stored": None,
        "said yes to the other push": {other: True},
        "said yes to the summary": {"morning_digest": True},
        "a broken answer": {name: None},
    }


def _moving_market() -> FuturesMarket:
    return FuturesMarket(
        id=MARKET_ID,
        source="kalshi",
        external_id="MADE-UP-PIE",
        name="Who wins the harbor pie contest?",
        status="open",
        outcomes=[
            FuturesOutcome(
                name="Mara Quill",
                external_id="m",
                current_probability=0.62,
                probability_change_24h=0.30,
            )
        ],
    )


def _person(user_id: int, device: str, prefs: dict | None) -> list:
    """Somebody with a phone and a pin on the moving market."""
    return [
        User(id=user_id, push_preferences=prefs),
        UserPin(user_id=user_id, pin_type="future", target_id=MARKET_ID),
        DeviceToken(device_token=device, platform="ios", user_id=user_id),
    ]


@pytest.fixture
def engine(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    for model in (
        Sport,
        Team,
        FuturesMarket,
        FuturesOutcome,
        User,
        UserPreference,
        UserFavorite,
        DeviceToken,
        UserPin,
    ):
        model.__table__.create(bind=engine)

    @asynccontextmanager
    async def _task_session():
        async with _session(engine) as db:
            yield db

    monkeypatch.setattr("app.tasks.base.get_task_session", _task_session)
    yield engine
    engine.dispose()


@asynccontextmanager
async def _session(engine):
    async with AsyncSession(expire_on_commit=False) as db:
        db.sync_session.bind = engine
        yield db


@pytest.fixture
def out(monkeypatch) -> list[str]:
    sent: list[str] = []
    monkeypatch.setattr(
        push, "_send_fcm_message", lambda token, **_: sent.append(token)
    )
    return sent


@pytest.mark.parametrize("name", SENDERS)
async def test_only_the_person_who_said_yes_gets_the_push(name, engine, out):
    with Session(engine) as seed:
        seed.add(_moving_market())
        for user_id, (who, prefs) in enumerate(_people(name).items(), start=1):
            seed.add_all(_person(user_id, who, prefs))
        seed.add(DeviceToken(device_token="no account", platform="ios", user_id=None))
        seed.commit()

    summary = await SENDERS[name]()

    assert out == ["said yes"]
    assert (summary["sent"], summary["failed"]) == (1, 0)


SUMMARY_ON = {"morning_digest": True}
SUMMARY_OFF = {"morning_digest": False}


@pytest.mark.parametrize(
    ("stored", "saves", "asked_for"),
    [
        # The iPhone sends one choice: its summary switch.
        (None, [SUMMARY_ON], {"morning_digest"}),
        ({}, [SUMMARY_ON], {"morning_digest"}),
        ({}, [SUMMARY_ON, SUMMARY_OFF], set()),
        # Turning one off says nothing about the other.
        ({}, [{"daily_challenge": False}], set()),
        ({}, [{"big_moves": False}], set()),
        # A yes brings that push and no other, until it is taken back.
        ({}, [{"daily_challenge": True}], {"daily_challenge"}),
        ({}, [{"big_moves": True}, SUMMARY_ON], {"big_moves", "morning_digest"}),
        ({}, [{"daily_challenge": True}, {"daily_challenge": False}], set()),
        (
            {},
            [{"daily_challenge": True, "big_moves": True}, {"big_moves": False}],
            {"daily_challenge"},
        ),
        # What was answered before stays as it was answered.
        ({"daily_challenge": False}, [SUMMARY_ON], {"morning_digest"}),
        ({"big_moves": True}, [SUMMARY_OFF], {"big_moves"}),
    ],
)
async def test_after_a_save_each_push_comes_only_when_it_was_asked_for(
    stored, saves, asked_for, engine, out
):
    with Session(engine) as seed:
        seed.add(_moving_market())
        seed.add_all(_person(1, "phone", stored))
        seed.commit()

    for answer in saves:
        async with _session(engine) as db:
            user = await db.get(User, 1)
            reply = await update_push_preferences(
                UpdatePushPreferencesRequest(**answer), user=user, db=db
            )
            await db.commit()

    async with _session(engine) as db:
        user = await db.get(User, 1)
        row = user.push_preferences
        page = (await get_preferences(user=user, db=db)).push_preferences.model_dump()

    came = set()
    for name, send in SENDERS.items():
        out.clear()
        await send()
        if out:
            came.add(name)

    assert came == asked_for - {"morning_digest"}
    # The row holds the answers and nothing that was never answered.
    assert set(row) == {*(stored or {}), *(key for save in saves for key in save)}
    assert {key for key, yes in page.items() if yes} == asked_for
    assert reply == {"status": "updated", "push_preferences": page}


async def test_a_reader_without_an_account_is_told_no_for_every_push():
    page = await get_preferences(user=None, db=None)

    assert set(page.push_preferences.model_dump().values()) == {False}


def test_no_push_job_reads_a_missing_answer_as_a_yes():
    """The class: `prefs.get("some push", True)` anywhere in the jobs that send."""
    found = []
    for path in sorted(TASKS.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "push_preferences" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and "pref" in ast.unparse(node.func.value)
                and [ast.unparse(arg) for arg in node.args[1:]] == ["True"]
            ):
                found.append(f"{path.name}:{node.lineno}")
    assert found == []
