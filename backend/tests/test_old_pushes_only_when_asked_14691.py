"""#14691: the two old pushes are off the schedule (179-A), but when one ran it went
to everybody who had not said no, devices without an account too. The owner's rule is
the other way round: a notification comes only when asked for (172-A, 525).

Real models and a real session on an in-memory database; only the sending is replaced.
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
    User,
    UserPin,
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


@pytest.fixture
async def sent(monkeypatch, request):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    for model in (Sport, FuturesMarket, FuturesOutcome, User, DeviceToken, UserPin):
        model.__table__.create(bind=engine)
    with Session(engine) as seed:
        seed.add(
            FuturesMarket(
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
        )
        for user_id, (who, prefs) in enumerate(_people(request.param).items(), start=1):
            seed.add(User(id=user_id, push_preferences=prefs))
            seed.add(UserPin(user_id=user_id, pin_type="future", target_id=MARKET_ID))
            seed.add(DeviceToken(device_token=who, platform="ios", user_id=user_id))
        seed.add(DeviceToken(device_token="no account", platform="ios", user_id=None))
        seed.commit()

    @asynccontextmanager
    async def _task_session():
        async with AsyncSession(expire_on_commit=False) as db:
            db.sync_session.bind = engine
            yield db

    out: list[str] = []
    monkeypatch.setattr("app.tasks.base.get_task_session", _task_session)
    monkeypatch.setattr(push, "_send_fcm_message", lambda token, **_: out.append(token))
    yield request.param, out
    engine.dispose()


@pytest.mark.parametrize("sent", SENDERS, indirect=True)
async def test_only_the_person_who_said_yes_gets_the_push(sent):
    name, tokens = sent

    summary = await SENDERS[name]()

    assert tokens == ["said yes"]
    assert (summary["sent"], summary["failed"]) == (1, 0)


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
