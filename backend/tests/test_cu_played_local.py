"""Only invented games and frozen served records. Never read the game schedule."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from app.main import app
from app.models.models import RankingGrade
from app.services import cu_label_inbox as service
from app.services.cu_label_search_local import LocalCatalog
from app.services.cu_played_local import History, Served
from app.utils import cu_label_inbox as inbox
from app.utils import cu_label_learning as learn
from tests.test_cu_label_inbox import START
from tests.test_cu_label_search_local import session as _route_session

played_session = _route_session


def past(kind="daily", days=1):
    then = START - timedelta(days=days)
    day = then.astimezone(inbox.PT).date()
    game = SimpleNamespace(
        id=11, user_id=98, game_kind=kind, day_pt=day, cards_count=1, completed_at=then
    )
    card = dict(
        game_id=11,
        day_pt=day,
        game_kind=kind,
        card_id="card",
        card_index=0,
        card_kind="chance",
        market_id=65,
        outcome_id=2,
        topic="weather",
        answer_value=39,
    )
    answer = SimpleNamespace(
        **card, user_id=98, answered_at=then - timedelta(minutes=2), guess_value=41
    )
    return (
        game,
        answer,
        Served(
            **card,
            statement="Will it rain in Mist Valley?",
            context="Use the station at the ferry stop."
        ),
    )


def history():
    return History(reserved=frozenset({"m108"}))


@pytest.mark.parametrize(
    "kind,days",
    [("daily", 0), ("rodeo", 0), ("daily", -1), ("rodeo", -1), ("showdown", 1)],
)
def test_only_completed_days(kind, days):
    with pytest.raises(ValueError):
        history().register(*past(kind, days), now=START)


@pytest.mark.parametrize(
    "target,key,value",
    [
        ("game", "completed_at", None),
        ("game", "cards_count", 0),
        ("game", "completed_at", START),
        ("answer", "user_id", 23),
        ("answer", "game_id", 12),
        ("answer", "answered_at", None),
        ("answer", "guess_value", None),
        ("card", "card_id", "other"),
        ("card", "card_index", 1),
        ("card", "answer_value", 38),
        ("card", "outcome_id", None),
        ("card", "market_id", 108),
    ],
)
def test_missing_or_different_evidence(target, key, value):
    game, answer, card = past()
    if target == "card":
        card = replace(card, **{key: value})
    else:
        setattr(game if target == "game" else answer, key, value)
    with pytest.raises(ValueError):
        history().register(game, answer, card, now=START)


def test_no_unregistered_assignment():
    h = history()
    g, a, c = past()
    t = h.register(g, a, c, now=START)
    assert not history().accepts(t.model_dump())
    t.panels[0].title = "Different words"
    assert not h.accepts(t.model_dump())
    with pytest.raises(ValueError):
        h.register(g, a, replace(c, statement="Different words"), now=START)
    with pytest.raises(ValueError):
        History(reserved=frozenset({"m65"})).register(g, a, c, now=START)


@pytest.mark.parametrize("kind", ["daily", "rodeo"])
@pytest.mark.parametrize("value", [*inbox.MAIN["played"], "skip"])
async def test_past_plays_in_actual_inbox(played_session, monkeypatch, kind, value):
    s = played_session
    s.store.clear()
    h = history()
    t = h.register(*past(kind), now=START)
    batch = await service.enqueue(s.adapter, s.uid, [t], reserved=set())
    route = "batch/" + batch
    assert (await s.client.get(route)).status_code == 404
    monkeypatch.setattr(
        app.state,
        "local_label_search",
        LocalCatalog((), reserved=frozenset(), history=h),
    )
    assert (
        await s.client.get(route, headers={"forwarded": "for=localhost"})
    ).status_code == 404
    response = await s.client.get(route)
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["card"]["category"] == kind.title()
    assert [c["value"] for c in item["choices"]] == [
        "great",
        "good",
        "meh",
        "bad",
        "skip",
    ]
    assert "guess_value" not in response.text and "answer_value" not in response.text
    body = dict(
        batch_id=batch,
        position=1,
        item_key=item["item_key"],
        answer=value,
        elapsed_ms=2500,
    )
    s.clock[0] += timedelta(seconds=4)
    for bad in [
        dict(note="text"),
        dict(played_reason="other"),
        dict(answer="good", played_reason="confusing"),
    ]:
        assert (
            await s.client.post("answers", json=dict(body, **bad))
        ).status_code == 422
    if value in ("meh", "bad"):
        body["played_reason"] = "confusing"
    for _ in range(2):
        res = await s.client.post("answers", json=body)
        assert res.status_code == 200, res.text
    assert (
        await s.client.post("answers", json=dict(body, played_reason="too_hard"))
    ).status_code == 422
    grade = s.db.query(RankingGrade).one()
    assert (grade.surface, grade.grade) == inbox.grade_code("played", value)
    assert not grade.note
    book, _ = await service.load(s.adapter, s.uid)
    assert not learn.played_digest(book, START.date())
    assert not book["credits"]
    if value == "skip":
        assert not book["signals"]
        return
    (vote,) = book["signals"].values()
    assert vote["vote"] == value and vote["status"] == "pending"
    assert vote["played_reason"] == body.get("played_reason")
    book["period"] += [
        dict(role=role, rushed=False, correct=True)
        for role in ["check", "repeat"]
        for _ in range(5)
    ]
    inbox._review_period(book)
    assert not book["credits"]
    assert not learn.work(book)
    digest = learn.played_digest(book, START.date())[kind + "/weather"]
    assert digest["votes"][value] == 1 and digest["liked_share"] is None
    assert bool(digest["reasons"]) == ("played_reason" in body)
    assert not learn.played_digest(book, START.date() - timedelta(days=1))
    vote["rushed"] = True
    assert not learn.played_digest(book, START.date())
