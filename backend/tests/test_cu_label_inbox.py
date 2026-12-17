"""Fictional signed-in inbox tests. No user accounts or snapshots outside the test."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.utils import cu_label_inbox as inbox
from app.services import cu_label_inbox as service

START = datetime(2024, 6, 1, 12, tzinfo=timezone.utc)
UID = 23
ROOT = "/api/admin/ranking/label"


def task(i, kind="search"):
    info = dict(
        purpose=kind,
        category="weather",
        source_day=START.date().isoformat(),
        source="public_market",
        refs=[i],
        prompt=f"Rain at Port {i}?",
    )
    chance = dict(
        title=f"Showers in Port {i} on Saturday?",
        rows=[
            dict(label=name, percent=p)
            for name, p in zip(("Morning", "Afternoon", "Evening"), (37, 48, 22))
        ],
    )
    if kind == "search":
        info.update(
            panels=[chance, dict(chance, title=f"Showers in Port {i} on Sunday?")],
            methods=["text", "date"],
        )
    elif kind == "played":
        info.update(
            panels=[dict(title="Will the ferry run?")],
            source_day=(START.date() - timedelta(days=1)).isoformat(),
            source="completed_play",
            family="daily",
            aliases=["played:test"],
        )
    elif kind in ("visual", "group"):
        info.update(panels=[chance])
    else:
        info.update(panels=[dict(title=f"Port {i} measures rain at its airport.")])
        if kind not in ("words", "lookup"):
            info.update(claim="Rain is recorded at the airport.")
        if kind == "fact":
            info.update(expected="true")
    return inbox.Exercise.model_validate(info)


def submit(book, position, value, at, ms=2300, note=None):
    return inbox.answer(
        book,
        position=position,
        key=book["active"]["items"][position - 1]["key"],
        value=value,
        elapsed_ms=ms,
        now=at,
        note=note,
    )


def play(*, rushed=False, miss=False):
    book = inbox.new_book()
    sample = [task(i) for i in range(1, 11)]
    for j, round_ in enumerate(
        [sample, [task(i, "fact") for i in range(11, 16)], sample[:5]]
    ):
        stamp = START + timedelta(minutes=j)
        inbox.assign(book, UID, round_, stamp, reserved=set())
        for p, row in enumerate(book["active"]["items"], 1):
            choice = (
                ("false" if miss and p == 1 else "true")
                if j == 1
                else ("b" if row["flip"] else "a")
            )
            submit(
                book,
                p,
                choice,
                stamp + timedelta(seconds=3 * p),
                ms=350 if j == 1 and rushed else 2400,
            )
    return book


def seed_posted_entries(book):
    """Exercise the read and settlement paths without setting a rate or policy."""
    from tests.test_label_credit import generated_cents

    for key, signal in book["signals"].items():
        book["credits"].append(
            dict(
                id=key,
                day=signal["day"],
                kind=inbox.KINDS[signal["purpose"]],
                cents=generated_cents(key),
            )
        )


@pytest.mark.parametrize("purpose", list(inbox.KINDS))
def test_roundtrip_and_no_solution_fields(purpose):
    b = inbox.new_book()
    inbox.assign(b, UID, [task(1, purpose)], START, reserved=set())
    spec = inbox.spec(b)
    client = spec["real_items"][0]
    assert client["position"] == 1
    assert set(client) == {"item_key", "position", "choices", "kind", "prompt", "card"}
    for k in [
        "expected",
        "refs",
        "methods",
        "need_bps",
        "repeat",
        "flip",
        "source_day",
    ]:
        assert k not in client["card"]
    if purpose == "visual":
        a, b = client["card"]["card_a"], client["card"]["card_b"]
        assert a["preview_rows"] == b["preview_rows"]
        assert {a["layout"], b["layout"]} == {"rows", "bars"}
    choices = [x["value"] for x in client["choices"]]
    if purpose == "lookup":
        assert choices == ["preview", "skip"]
        choices = [*inbox.MAIN[purpose], "skip"]
    assert len({inbox.grade_code(purpose, c) for c in choices}) == len(choices)


def test_categories_stale_and_protected():
    book = inbox.new_book()
    with pytest.raises(ValueError):
        inbox.assign(book, UID, [task(1)], START, reserved={1})
    inbox.assign(book, UID, [task(1)], START, reserved=set())
    assert not inbox.visible(book, ["economics"], START)
    assert inbox.visible(book, ["weather"], START)
    assert not inbox.visible(book, None, START + timedelta(hours=48))
    with pytest.raises(ValueError):
        inbox.assign(book, UID, [task(2)], START, reserved=set())
    with pytest.raises(ValueError):
        inbox.Exercise.model_validate(dict(task(1).model_dump(), source="unreleased"))
    with pytest.raises(ValueError):
        inbox.Exercise.model_validate(dict(task(1).model_dump(), private_answer="b"))


def test_cannot_replace_a_completed_answer_or_turn_skip_into_vote():
    b = inbox.new_book()
    inbox.assign(b, UID, [task(1, "words"), task(2), task(3)], START, reserved=set())
    with pytest.raises(ValueError):
        submit(b, 1, "typed", START)
    with pytest.raises(ValueError):
        submit(b, 2, "a", START)
    with pytest.raises(ValueError):
        submit(b, 1, "skip", START, note="leftover")
    assert submit(b, 1, "skip", START)
    assert not b["signals"]
    assert submit(b, 1, "skip", START) is None
    with pytest.raises(ValueError):
        submit(b, 1, "typed", START, note="rain")
    submit(b, 2, "neither", START)
    submit(b, 3, "tie", START)
    assert {r["vote"] for r in b["signals"].values()} == {"tie", "neither"}


def test_two_completed_personal_fact_blocks_ignore_skips_retries_and_old_checks():
    b = inbox.new_book()
    b["checks"] = {str(i): i % 2 == 0 for i in range(100, 125)}

    def snapshot():
        return inbox.progress(b, UID, "Tester", START.date())

    assert "fact_windows" not in snapshot()
    choices = ["skip"] + ["true"] * 7 + ["false"] * 3 + ["true"] * 10 + ["false"] * 10
    for index, choice in enumerate(choices):
        now = START + timedelta(minutes=index)
        inbox.assign(b, UID, [task(index + 1, "fact")], now, reserved=set())
        at = now + timedelta(seconds=3)
        assert submit(b, 1, choice, at)
        assert submit(b, 1, choice, at) is None
        with pytest.raises(ValueError, match="Already answered"):
            submit(b, 1, "false" if choice == "true" else "true", at)
        if index < 20:
            assert "fact_windows" not in snapshot()
        elif index < 30:
            assert snapshot()["fact_windows"] == dict(previous=7, recent=10)
    assert b["fact_blocks"] == dict(size=0, right=0, complete=[10, 0])
    assert snapshot()["fact_windows"] == dict(previous=10, recent=0)
    assert snapshot()["facts"] == dict(total=55, correct=30)
    assert "fact_windows" not in inbox.progress(
        b, UID, "Helper", START.date(), can_record=True
    )
    assert snapshot()["earnings"] is None and not b["credits"]


def test_group_instructions_only_offer_actions_on_the_card():
    b = inbox.new_book()
    inbox.assign(b, UID, [task(11, "group")], START, reserved=set())
    item = inbox.spec(b)["real_items"][0]
    guide = " ".join(item["card"]["what_to_check"])
    assert "note" not in guide and "Fix" in guide
    assert "fix" in {choice["value"] for choice in item["choices"]}


def test_earned_once_then_full_settlement_without_resetting_history():
    b = play()
    before = inbox.progress(b, UID, "Tester", START.date())
    assert before["earnings"] is None and before["pending"] == 0
    assert before["facts"] == before["consistency"] == dict(correct=5, total=5)
    seed_posted_entries(b)
    assert len(b["credits"]) == 10
    own = inbox.progress(b, UID, "Tester", START.date())
    assert own["settlement_id"] is None and own["earnings"]["unpaid"]["cents"] > 0
    token = inbox.progress(b, UID, "Tester", START.date(), can_record=True)[
        "settlement_id"
    ]
    with pytest.raises(ValueError):
        inbox.settle(b, UID + 1, "Tester", token, 55, START)
    assert inbox.settle(b, UID, "Tester", token, 55, START)
    assert not inbox.settle(b, UID, "Tester", token, 55, START)
    statement = inbox.progress(b, UID, "Tester", START.date(), can_record=True)
    assert statement["earnings"]["since_payment"]["cents"] == 0
    assert statement["earnings"]["all_time"] == own["earnings"]["all_time"]
    assert not statement["settlement_id"] and len(b["payments"]) == 1


@pytest.mark.parametrize("options", [{}, {"rushed": True}, {"miss": True}])
def test_ranking_filters_and_private_drafts_never_reprice_or_create_entries(options):
    from tests.test_cu_label_terms import _values

    book = play(**options)
    book["terms_draft"] = _values("draft")
    assert not book["credits"]
    assert inbox.progress(book, UID, "Reviewer", START.date())["earnings"] is None
    seed_posted_entries(book)
    before = inbox.progress(book, UID, "Reviewer", START.date(), can_record=True)
    book["terms_draft"] = _values("replacement")
    book["repeats"].clear()
    book["checks"].clear()
    for row in book["signals"].values():
        row["rushed"] = not row["rushed"]
    after = inbox.progress(book, UID, "Reviewer", START.date(), can_record=True)
    assert before["earnings"] == after["earnings"]
    assert before["settlement_id"] == after["settlement_id"]
    book["credits"].append(book["credits"][0])
    with pytest.raises(ValueError, match="Duplicate"):
        inbox.progress(book, UID, "Reviewer", START.date())


@pytest.mark.asyncio
async def test_real_routes_private_assignments_and_confirmation(monkeypatch):
    from app.main import app
    from app.routes import admin_ranking_eval as routes
    from app.services import get_db, get_db_rw
    from app.utils.durable_state import EnvelopeRead
    from app.models.models import RankingGrade
    from tests.test_daily_real_card_label_set_14562 import (
        _setup_db,
        _install_auth_and_db,
        _AsyncSessionAdapter,
    )

    db, owner, one, two = _setup_db()
    prior = dict(app.dependency_overrides)
    _install_auth_and_db(monkeypatch, db, {"one": one, "two": two, "lead": owner})
    stored = {}

    async def read(_db, identity, **kwargs):
        value = deepcopy(stored.get(identity))
        return EnvelopeRead("ok" if value else "missing", "durable", envelope=value)

    async def write(_db, env, expected_generation):
        prev = stored.get(env.identity)
        if expected_generation != (prev.generation if prev else None):
            return {"status": "cas-miss"}
        stored[env.identity] = deepcopy(env)
        return {"status": "ok"}

    async def no_game(_db):
        return {}

    monkeypatch.setattr(service, "read_snapshot", read)
    monkeypatch.setattr(service, "publish_cas_snapshot_in_txn", write)
    monkeypatch.setattr(routes, "load_game_cards_triage_spec", no_game)
    monkeypatch.setattr(service, "utc_now", lambda: START + timedelta(hours=1))
    assert get_db in app.dependency_overrides and get_db_rw in app.dependency_overrides
    request = {"Authorization": "Bearer one"}
    stranger = {"Authorization": "Bearer two"}
    lead = {"Authorization": "Bearer lead"}
    try:
        adapter = _AsyncSessionAdapter(db)
        book = play()
        seed_posted_entries(book)
        await service.save(adapter, one.id, book, None, START)
        tasks = [task(60, "words"), task(61, "fact")]
        with pytest.raises(ValueError, match="Text collection is off"):
            await service.enqueue(adapter, one.id, tasks, reserved=set())
        # A round created before text collection was turned off can still be
        # resumed. Its saved item identifiers and positions have to stay stable.
        with monkeypatch.context() as old:
            old.setattr(service, "_TEXT_STORAGE_APPROVED", True)
            batch = await service.enqueue(adapter, one.id, tasks, reserved=set())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver" + ROOT + "/",
        ) as c:
            assert (await c.get("progress")).status_code == 403
            for headers, opt_in, n in [
                (request, 1, 1),
                (request, 0, 0),
                (stranger, 1, 0),
            ]:
                res = await c.get(
                    "batches", params={"cu_inbox": opt_in}, headers=headers
                )
                assert [x["batch_id"] for x in res.json()["batches"]].count(batch) == n
            path = f"batch/{batch}"
            assert (await c.get(path, headers=stranger)).status_code == 404
            assert (
                await c.get(f"summary?batch_id={batch}", headers=stranger)
            ).status_code == 404
            detail = await c.get(path, headers=request)
            assert "no-store" in detail.headers["cache-control"]
            data = detail.json()
            assert not data["examples"] and len(data["items"]) == 2
            row = data["items"][0]
            assert data["choices"] == row["choices"]
            assert [c["value"] for c in row["choices"]] == ["skip"]
            assert "Text collection is off" in row["prompt"]
            assert "Save search" not in detail.text
            body = dict(
                batch_id=batch,
                item_key=row["item_key"],
                position=1,
                answer="typed",
                note="rain tomorrow",
                elapsed_ms=1400,
                expert=True,
                grader="spoof",
            )
            assert (
                await c.post("answers", headers=stranger, json=body)
            ).status_code == 404
            assert (
                await c.post("answers", headers=request, json=dict(body, item_key="x"))
            ).status_code == 422
            # No private input or progress can persist while text is disabled.
            for attempt in (body, dict(body, answer="skip"), dict(body, answer="a")):
                blocked = await c.post("answers", headers=request, json=attempt)
                assert blocked.status_code == 422 and body["note"] not in blocked.text
            assert db.query(RankingGrade).count() == 0
            assert (await c.get(path, headers=request)).json()["already_completed"] == 0
            monkeypatch.setattr(service, "_TEXT_STORAGE_APPROVED", True)
            for _ in range(2):
                res = await c.post("answers", headers=request, json=body)
                assert res.status_code == 200 and res.json()["expert"] is False
            assert db.query(RankingGrade).one().grader == f"user:{one.id}"
            data = (
                await c.get(path + "?include_completed=true", headers=request)
            ).json()
            assert data["already_completed"] == 1 and data["items"][0]["position"] == 2
            assert (await c.get(f"summary?batch_id={batch}", headers=request)).json()[
                "done_count"
            ] == 1
            res = await c.get("progress", headers=request)
            assert "no-store" in res.headers["cache-control"]
            assert (
                not res.json()["helpers"]
                and not res.json()["personal"]["settlement_id"]
            )
            assert "rain tomorrow" not in res.text

            # The owner's personal view must never even fetch the helper roster.
            def forbidden(*args):
                raise AssertionError("Read another account for personal progress")

            with monkeypatch.context() as isolated:
                isolated.setattr(service, "helper_accounts", forbidden)
                for suffix in ("", "?personal_only=false"):
                    own = await c.get("progress" + suffix, headers=request)
                    assert own.status_code == 200
                    assert own.json() == res.json()
                path_progress = "progress?personal_only=true"
                assert (await c.get(path_progress)).status_code == 403
                for who in (lead, request):
                    private = await c.get(path_progress, headers=who)
                    assert private.status_code == 200
                    assert "no-store" in private.headers["cache-control"]
                    assert private.json()["helpers"] == []
                    assert private.json()["personal"]["settlement_id"] is None
                    if who == request:
                        assert private.json()["personal"] == res.json()["personal"]
                isolated.setattr(service.practice, "catalog", lambda _: object())
                assert (await c.get("progress", headers=lead)).json()["helpers"] == []
            from tests.test_cu_label_terms import _values

            account, new_account = (await c.get("progress", headers=lead)).json()[
                "helpers"
            ]
            # A registered reviewer needs no prior assignment to receive a draft.
            assert new_account["earnings"] is None
            assert new_account["terms_editor"]["values"] is None
            first_edit = dict(
                new_account["terms_editor"], values=_values("initial draft")
            )
            assert (
                await c.post("terms", headers=lead, json=first_edit)
            ).status_code == 200
            assert (
                await c.post("terms", headers=lead, json=first_edit)
            ).status_code == 409
            new_personal = (await c.get("progress", headers=stranger)).json()
            assert new_personal["personal"]["earnings"] is None
            assert new_personal["helpers"] == []
            assert "terms_editor" not in new_personal["personal"]
            with pytest.raises(service.HTTPException):
                await service.save(
                    adapter, owner.id, book, None, START, helper_only=True
                )

            assert "terms_editor" not in res.json()["personal"]
            assert account["earnings"] == res.json()["personal"]["earnings"]
            private_values = _values("settings")
            editor = account["terms_editor"]
            assert editor["values"] is None
            edit = dict(editor, values=private_values)
            for headers in (request, stranger, {}):
                blocked = await c.post("terms", headers=headers, json=edit)
                assert blocked.status_code == 403
                assert private_values["rate"] not in blocked.text
            with monkeypatch.context() as rehearsal:
                rehearsal.setattr(service.practice, "catalog", lambda _: object())
                assert (
                    await c.post("terms", headers=lead, json=edit)
                ).status_code == 403
            receipt = await c.post("terms", headers=lead, json=edit)
            assert receipt.status_code == 200 and receipt.json() == {"status": "ok"}
            assert "no-store" in receipt.headers["cache-control"]
            assert (await c.post("terms", headers=lead, json=edit)).status_code == 409
            saved = (await c.get("progress", headers=lead)).json()["helpers"][0]
            assert saved["terms_editor"]["values"] == private_values
            assert saved["terms_editor"]["revision"] != editor["revision"]
            assert saved["earnings"] == account["earnings"]
            for suffix in ("", "?personal_only=true", "?personal_only=false"):
                private = await c.get("progress" + suffix, headers=request)
                assert private.json() == res.json()
                assert private_values["rate"] not in private.text
            assert (
                "terms_editor"
                not in (await c.get("progress?personal_only=true", headers=lead)).text
            )
            record = {"settlement_id": account["settlement_id"]}
            assert (
                await c.post("paid", headers=request, json=record)
            ).status_code == 403
            assert (
                await c.post("paid", headers=lead, json=dict(record, amount="x"))
            ).status_code == 422
            assert (
                await c.post("paid", headers=lead, json={"settlement_id": "a" * 64})
            ).status_code == 409
            with monkeypatch.context() as rehearsal:
                rehearsal.setattr(service.practice, "catalog", lambda _: object())
                assert (
                    await c.post("paid", headers=lead, json=record)
                ).status_code == 403
            for _ in range(2):
                assert (
                    await c.post("paid", headers=lead, json=record)
                ).status_code == 200
            after = (await c.get("progress", headers=request)).json()["personal"]
            assert not after["earnings"]["unpaid"]["cents"]
            doc, version = await service.load(db, one.id)
            assert len(doc["payments"]) == 1
            with pytest.raises(service.HTTPException) as err:
                await service.save(adapter, one.id, doc, version - 1, START)
            assert err.value.status_code == 409
            check = data["items"][0]
            result = (
                await c.post(
                    "answers",
                    headers=request,
                    json=dict(
                        body,
                        item_key=check["item_key"],
                        position=2,
                        answer="false",
                        note=None,
                    ),
                )
            ).json()
            assert result["check_feedback"]["caught"] is False
            assert "supports" in result["check_feedback"]["line"]
            assert "expected_answer" not in result["check_feedback"]
            with pytest.raises(service.HTTPException):
                await service.save(adapter, 9_999, book, None, START)
            one.deletion_retry_at = START
            db.commit()
            with pytest.raises(service.HTTPException):
                await service.save(adapter, one.id, doc, version, START)
            one.deletion_retry_at = None
            one.label_allowed_categories = ["sports"]
            db.commit()
            assert (await c.get(path, headers=request)).status_code == 404
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
        db.close()


@pytest.mark.asyncio
async def test_validation_trace_cannot_disclose_private_input(monkeypatch):
    import traceback
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    monkeypatch.setattr(service, "_TEXT_STORAGE_APPROVED", True)
    monkeypatch.setattr(service, "assigned", AsyncMock(return_value=(UID, {}, 1)))
    monkeypatch.setattr(service, "account_access_level", lambda _: "labeler")

    def fail(**kwargs):
        raise ValueError(kwargs["note"])

    monkeypatch.setattr(inbox, "answer", lambda *args, **kw: fail(**kw))
    body = SimpleNamespace(
        batch_id="test",
        position=1,
        item_key="x",
        answer="typed",
        note="private fictional query",
        elapsed_ms=1800,
    )
    with pytest.raises(service.HTTPException) as err:
        await service.submit(None, None, body, None)
    assert err.value.status_code == 422
    assert body.note not in "".join(traceback.format_exception(err.value))


def test_finished_assignment_distinguishes_skips_and_taste_from_checked_facts():
    b = inbox.new_book()
    b["checks"] = {"99": True}
    inbox.assign(
        b,
        UID,
        [task(1, "fact"), task(2, "group"), task(3, "fact"), task(4, "fact")],
        START,
        reserved=set(),
    )
    for position, pick in enumerate(("true", "drop", "skip", "false"), 1):
        assert "check_score" not in inbox.round_summary(b)
        submit(b, position, pick, START + timedelta(seconds=position * 2))
    assert inbox.round_summary(b) == dict(
        done_count=4,
        answered_count=3,
        skipped_count=1,
        check_score=dict(checks_correct=1, checks_total=2, accuracy_pct=50),
    )
    assert inbox.spec(b)["used_for"] == inbox.USES["group"]


@pytest.mark.parametrize("purpose", list(inbox.KINDS))
def test_each_task_has_reader_copy_and_no_placeholder(purpose):
    b = inbox.new_book()
    inbox.assign(b, UID, [task(1, purpose)], START, reserved=set())
    spec = inbox.spec(b)
    assert spec["used_for"] == inbox.USES[purpose] and spec["used_for"].strip()
    assert (spec["question_kind"] == "keep_fix_drop") == (purpose == "group")
    assert all(c["hint"] for c in spec["choices"])
    raw = b["active"]["items"][0]["task"]
    for text in (
        "  ",
        " <empty> ",
        "<rejected> <skipped>",
        "\u200b",
        "...",
        "<empty>\u200b<missing>",
    ):
        raw["panels"][0]["title"] = text
        with pytest.raises(ValueError):
            inbox.Exercise.model_validate(raw)
        assert not inbox.visible(b, None, START)


def test_assignment_checks_both_panels_and_accepts_numeric_choices():
    raw = task(1, "search").model_dump()
    panel = raw["panels"][1]
    panel["title"] = "海岸に雨が降る？"
    panel["rows"][0]["label"] = "< 10%"
    inbox.Exercise.model_validate(raw)
    panel["rows"][0]["label"] = "\u200b"
    with pytest.raises(ValueError):
        inbox.Exercise.model_validate(raw)


def test_group_choices_preserve_old_grades_and_follow_shared_storage(monkeypatch):
    from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, SURFACE_TO_DB_MAP

    mapping = SURFACE_TO_DB_MAP[SURFACE_LABEL_TRIAGE]
    monkeypatch.setitem(mapping, "dull", "dull")
    item = task(9, "group")
    assert [c["value"] for c in item.choices()] == [
        "keep",
        "fix",
        "dull",
        "drop",
        "skip",
    ]
    assert inbox.grade_code("group", "dull") == (inbox.SURFACE, "dull")
    assert inbox.grade_code("group", "drop") == (inbox.SURFACE, "neither")
    b = inbox.new_book()
    inbox.assign(b, UID, [item], START, reserved=set())
    submit(b, 1, "dull", START + timedelta(seconds=4))
    assert list(b["signals"].values())[0]["vote"] == "dull"
    monkeypatch.delitem(mapping, "dull")
    with pytest.raises(ValueError):
        inbox.grade_code("group", "dull")
    assert "dull" not in {c["value"] for c in item.choices()}


@pytest.mark.asyncio
async def test_purpose_and_fact_score_reach_assigned_set_endpoints(monkeypatch):

    b = inbox.new_book()
    batch = inbox.assign(b, UID, [task(11, "fact")], START, reserved=set())

    async def load(*_):
        return b, 1

    monkeypatch.setattr(service, "load", load)
    monkeypatch.setattr(service, "account", lambda _: UID)
    monkeypatch.setattr(service, "account_access_level", lambda _: "labeler")
    monkeypatch.setattr(service, "utc_now", lambda: START)
    option = await service.option(None, None, None)
    detail = await service.detail(None, None, batch, None)
    assert option["used_for"] == detail["used_for"] == inbox.USES["fact"]
    assert "check_score" not in detail and "expected" not in str(detail)
    submit(b, 1, "true", START + timedelta(seconds=3))
    summary = await service.detail(None, None, batch, None, summary=True)
    assert summary["used_for"] == detail["used_for"]
    assert summary["check_score"] == dict(
        checks_total=1, checks_correct=1, accuracy_pct=100
    )


@pytest.mark.asyncio
async def test_returning_to_inbox_preserves_skip_counts_and_only_final_facts(monkeypatch):
    book = inbox.new_book()
    tasks = [task(1, "group"), task(2, "fact"), task(3, "identity")]
    inbox.assign(book, UID, tasks, START, reserved=set())

    async def load(*_):
        return deepcopy(book), 1

    monkeypatch.setattr(service, "load", load)
    monkeypatch.setattr(service, "account", lambda _: UID)
    monkeypatch.setattr(service, "account_access_level", lambda _: "labeler")
    monkeypatch.setattr(service, "utc_now", lambda: START + timedelta(minutes=1))
    initial = await service.option(None, None, None)
    assert "check_score" not in initial and "answered_count" not in initial
    submit(book, 1, "skip", START + timedelta(seconds=3))
    submit(book, 2, "true", START + timedelta(seconds=6))
    partial = await service.option(None, None, None)
    assert partial["completed_count"] == 2
    assert partial["answered_count"] == partial["skipped_count"] == 1
    assert "check_score" not in partial
    submit(book, 3, "false", START + timedelta(seconds=9))
    final = await service.option(None, None, None)
    assert final["completed_count"] == final["total_items"] == 3
    assert final["answered_count"] == 2 and final["skipped_count"] == 1
    assert final["check_score"] == dict(
        checks_total=1, checks_correct=1, accuracy_pct=100
    )
    assert "expected" not in str(final) and "items" not in final


def test_a_hidden_fact_and_an_ungraded_match_have_the_same_visible_instructions():
    identity = task(7, "identity").item("test", 1, False)
    fact = task(7, "fact").item("test", 1, False)
    assert identity == fact


def test_resuming_a_mixed_assignment_explains_the_first_unanswered_card():
    book = inbox.new_book()
    inbox.assign(
        book, UID, [task(1, "search"), task(2, "identity")], START, reserved=set()
    )
    first, second = inbox.spec(book)["real_items"]
    assert first["choices"] != second["choices"]
    submit(book, 1, "skip", START + timedelta(seconds=2))
    resumed = inbox.spec(book)
    assert resumed["choices"] == second["choices"]
    assert resumed["question_kind"] == second["kind"]
    assert resumed["real_items"] == [first, second]


@pytest.mark.parametrize("purpose", list(inbox.KINDS))
def test_assignment_validates_every_shared_wording_example(purpose):
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "shared/text/no_words_cases_call379.json"
    examples = json.loads(path.read_text(encoding="utf-8"))
    assert len(examples) >= 53
    raw = task(5, purpose).model_dump()
    for case in examples:
        raw["panels"][-1]["title"] = case["subject"]
        if case["no_words"]:
            with pytest.raises(ValueError):
                inbox.Exercise.model_validate(raw)
        else:
            inbox.Exercise.model_validate(raw)
    raw["panels"][-1]["title"] = "<3.5>"
    inbox.Exercise.model_validate(raw)


@pytest.mark.parametrize("alias", [True, False])
def test_next_assignment_starts_with_fresh_evidence_even_after_skip(alias):
    book = inbox.new_book()
    inbox.assign(book, UID, [task(8, "visual")], START, reserved=set())
    submit(book, 1, "skip", START + timedelta(seconds=2))
    returning = task(10, "group")
    if alias:
        returning.aliases = ["m8"]
    else:
        returning.refs = [10, 8]
    now = START + timedelta(minutes=1)
    before = deepcopy(book)
    assert inbox.followup(book, [returning], now, reserved=set()) == []
    with pytest.raises(ValueError, match="new source"):
        inbox.assign(book, UID, [returning], now, reserved=set())
    assert book == before
    fresh = task(11, "group")
    pool = [returning, fresh]
    assert inbox.followup(book, pool, now, reserved=set()) == [fresh, returning]
    inbox.assign(book, UID, pool, now, reserved=set())
    assert book["active"]["items"][0]["task"]["refs"] == [11]
    assert pool == [returning, fresh]
    assert "previous set" in inbox.spec(book)["intro"]
    submit(book, 1, "keep", now + timedelta(seconds=2))
    assert inbox.spec(book)["real_items"][1]["position"] == 2
    submit(book, 2, "fix", now + timedelta(seconds=4))
    assert book["signals"][returning.canonical_id()]["vote"] == "fix"


def test_collection_fix_has_the_same_scope_and_skips_supply_no_wording():
    fix = next(c for c in task(1, "group").choices() if c["value"] == "fix")
    assert fix["hint"].lower() in inbox.GUIDE["group"].lower()
    book = inbox.new_book()
    inbox.assign(book, UID, [task(3, "words")], START, reserved=set())
    submit(book, 1, "skip", START + timedelta(seconds=2))
    assert "No wording was submitted" in inbox.spec(book)["used_for"]


def test_returning_market_with_intervening_set_is_still_kept_out_of_opener_and_warned():
    """A market from an earlier set cannot open two sets later when a different set sits in between."""
    book = inbox.new_book()
    t1 = START
    inbox.assign(book, UID, [task(8, "visual")], t1, reserved=set())
    submit(book, 1, "skip", t1 + timedelta(seconds=2))

    # Intervening set uses a completely different market (9).
    t2 = t1 + timedelta(minutes=1)
    inbox.assign(book, UID, [task(9, "group")], t2, reserved=set())
    submit(book, 1, "keep", t2 + timedelta(seconds=2))

    # Third set tries to serve market 8 again (as a returning source) alone -> refused, and with fresh 12 -> warned & 12 opens.
    t3 = t2 + timedelta(minutes=1)
    returning = task(10, "group")
    returning.aliases = ["m8"]
    assert inbox.followup(book, [returning], t3, reserved=set()) == []
    fresh = task(12, "group")
    pool = [returning, fresh]
    assert inbox.followup(book, pool, t3, reserved=set()) == [fresh, returning]
    inbox.assign(book, UID, pool, t3, reserved=set())
    assert book["active"]["items"][0]["task"]["refs"] == [12]
    assert "previous set" in inbox.spec(book)["intro"]


@pytest.mark.asyncio
async def test_owner_progress_lists_graded_admins_and_backfills_before_change_grades(monkeypatch):
    from app.main import app
    from app.models.models import RankingGrade, User
    from app.routes import admin_ranking_eval as routes
    from app.utils.durable_state import EnvelopeRead
    from tests.test_label_ledger import schedule
    from tests.test_daily_real_card_label_set_14562 import (
        _install_auth_and_db,
        _setup_db,
    )

    db, owner, helper_u, admin_graded = _setup_db()
    owner.display_name = "Jordan"
    helper_u.display_name = "Maya"
    admin_graded.access_level = "admin"
    admin_graded.display_name = "Devon"
    admin_idle = User(
        id=44,
        firebase_uid="admin-idle-44",
        email="sora@example.test",
        display_name="Sora",
        access_level="admin",
    )
    db.add(admin_idle)
    db.commit()

    prior = dict(app.dependency_overrides)
    _install_auth_and_db(
        monkeypatch,
        db,
        {
            "maya": helper_u,
            "devon": admin_graded,
            "sora": admin_idle,
            "jordan": owner,
        },
    )
    stored = {}

    async def read(_db, identity, **kwargs):
        value = deepcopy(stored.get(identity))
        return EnvelopeRead("ok" if value else "missing", "durable", envelope=value)

    async def write(_db, env, expected_generation):
        prev = stored.get(env.identity)
        if expected_generation != (prev.generation if prev else None):
            return {"status": "cas-miss"}
        stored[env.identity] = deepcopy(env)
        return {"status": "ok"}

    async def no_game(_db):
        return {}

    monkeypatch.setattr(service, "read_snapshot", read)
    monkeypatch.setattr(service, "publish_cas_snapshot_in_txn", write)
    monkeypatch.setattr(routes, "load_game_cards_triage_spec", no_game)
    monkeypatch.setattr(service, "utc_now", lambda: START + timedelta(days=1))

    # Pre-existing grades created before this change (book["work"] is empty).
    db.add(
        RankingGrade(
            slate_id="label-claim-v1",
            surface="label_triage",
            grader=f"user:{admin_graded.id}",
            expert=True,
            position=1,
            item_key="triage-pre-1",
            grade="interesting",
            note="Check the closing year.",
            served_card_json={"kind": "keep_fix_drop", "title": "Harbor Pier opening"},
            graded_at=START,
        )
    )
    db.add(
        RankingGrade(
            slate_id="label-claim-v1",
            surface="label_triage",
            grader=f"user:{owner.id}",
            expert=True,
            position=2,
            item_key="owner-grade-1",
            grade="shareable",
            served_card_json={"kind": "keep_fix_drop", "title": "Owner card"},
            graded_at=START,
        )
    )
    db.commit()

    lead = {"Authorization": "Bearer jordan"}
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver" + ROOT + "/",
        ) as c:
            res = await c.get("progress", headers=lead)
            assert res.status_code == 200
            body = res.json()
            assert body["plan_editor"]["values"] is None
            labels = [h["label"] for h in body["helpers"]]
            assert labels == [f"Maya · {helper_u.id}", f"Devon · {admin_graded.id}"]
            assert all("Sora" not in lbl and "Jordan" not in lbl for lbl in labels)
            assert body["helpers"][1]["earnings"] is None

            # Save shared pay settings, then re-read progress: Devon's pre-change grade computes earnings and catch.
            values = schedule("helper-panel")
            plan_res = await c.post(
                "plan",
                headers=lead,
                json={"revision": body["plan_editor"]["revision"], "values": values},
            )
            assert plan_res.status_code == 200

            after = (await c.get("progress", headers=lead)).json()
            devon_row = after["helpers"][1]
            assert devon_row["label"] == f"Devon · {admin_graded.id}"
            assert devon_row["earnings"] is not None
            assert devon_row["earnings"]["since_payment"]["cents"] > 0
            assert devon_row["earning_detail"]["counted"] == 1
            assert devon_row["catches"] == []
            assert devon_row["settlement_id"]

            # Read-only guarantee: computing Devon's row writes nothing into stored books.
            assert stored.get(f"{service.ROOT}{admin_graded.id}") is None

            # Recording a payment saves ONLY the payment (zero earnings/work rows saved).
            paid_res = await c.post(
                "paid",
                headers=lead,
                json={"settlement_id": devon_row["settlement_id"]},
            )
            assert paid_res.status_code == 200 and paid_res.json() == {"status": "ok"}
            devon_book = stored[f"{service.ROOT}{admin_graded.id}"].payload
            assert len(devon_book.get("payments") or []) == 1
            assert not devon_book.get("work")
            assert not devon_book.get("schedules")

            reloaded = (await c.get("progress", headers=lead)).json()
            devon_after_pay = reloaded["helpers"][1]
            assert devon_after_pay["earnings"]["unpaid"]["cents"] == 0
            assert devon_after_pay["earning_detail"]["ready"]["cents"] == 0
            assert (
                devon_after_pay["earnings"]["all_time"]["cents"]
                == devon_row["earnings"]["since_payment"]["cents"]
            )
            assert devon_after_pay["settlement_id"] is None

            # Future grades by a non-owner admin record no ledger work or earning_detail in submit().
            from tests.test_daily_real_card_label_set_14562 import (
                _AsyncSessionAdapter,
            )

            devon_task = task(901, "group")
            async_db = _AsyncSessionAdapter(db)
            batch_id = await service.enqueue(
                async_db, admin_graded.id, [devon_task], reserved=set()
            )
            await service.commit_answer(async_db)
            devon_enrolled, _ = await service.load(async_db, admin_graded.id)
            devon_item_key = devon_enrolled["active"]["items"][0]["key"]
            assert devon_item_key
            ans_res = await c.post(
                "answers",
                headers={"Authorization": "Bearer devon"},
                json={
                    "batch_id": batch_id,
                    "position": 1,
                    "item_key": devon_item_key,
                    "answer": "keep",
                    "elapsed_ms": 1200,
                },
            )
            assert ans_res.status_code == 200
            assert "earning_detail" not in ans_res.json()
            devon_book_after = stored[f"{service.ROOT}{admin_graded.id}"].payload
            assert not devon_book_after.get("work")

            # Role stayed unchanged.
            db.refresh(admin_graded)
            assert admin_graded.access_level == "admin"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
        db.close()


@pytest.mark.asyncio
async def test_ledger_helper_payment_ignores_pre_start_finished_assignment_and_skipped_grades(monkeypatch):
    from app.main import app
    from app.models.models import RankingGrade
    from app.routes import admin_ranking_eval as routes
    from app.utils.durable_state import EnvelopeRead
    from tests.test_label_ledger import schedule
    from tests.test_daily_real_card_label_set_14562 import (
        _AsyncSessionAdapter,
        _install_auth_and_db,
        _setup_db,
    )

    db, owner, helper_u, _ = _setup_db()
    owner.display_name = "Jordan"
    helper_u.display_name = "Maya"
    db.commit()

    prior = dict(app.dependency_overrides)
    _install_auth_and_db(monkeypatch, db, {"maya": helper_u, "jordan": owner})
    stored = {}

    async def read(_db, identity, **kwargs):
        value = deepcopy(stored.get(identity))
        return EnvelopeRead("ok" if value else "missing", "durable", envelope=value)

    async def write(_db, env, expected_generation):
        prev = stored.get(env.identity)
        if expected_generation != (prev.generation if prev else None):
            return {"status": "cas-miss"}
        stored[env.identity] = deepcopy(env)
        return {"status": "ok"}

    async def no_game(_db):
        return {}

    monkeypatch.setattr(service, "read_snapshot", read)
    monkeypatch.setattr(service, "publish_cas_snapshot_in_txn", write)
    monkeypatch.setattr(routes, "load_game_cards_triage_spec", no_game)
    monkeypatch.setattr(service, "utc_now", lambda: START + timedelta(days=1))

    lead = {"Authorization": "Bearer jordan"}
    maya = {"Authorization": "Bearer maya"}
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver" + ROOT + "/",
        ) as c:
            progress0 = (await c.get("progress", headers=lead)).json()
            values = schedule("helper-panel")
            # Plan starts on START's PT date (START + 1 day is today).
            plan_res = await c.post(
                "plan",
                headers=lead,
                json={"revision": progress0["plan_editor"]["revision"], "values": values},
            )
            assert plan_res.status_code == 200

            # Enqueue 2 tasks for Maya (1 checked fact + 1 group skipped) and submit them.
            async_db = _AsyncSessionAdapter(db)
            batch_id = await service.enqueue(
                async_db,
                helper_u.id,
                [task(701, "fact"), task(702, "group")],
                reserved=set(),
            )
            await service.commit_answer(async_db)
            enrolled, _ = await service.load(async_db, helper_u.id)
            k1 = enrolled["active"]["items"][0]["key"]
            k2 = enrolled["active"]["items"][1]["key"]
            r1 = await c.post(
                "answers",
                headers=maya,
                json={"batch_id": batch_id, "position": 1, "item_key": k1, "answer": "true", "elapsed_ms": 1200},
            )
            assert r1.status_code == 200
            live_cents = r1.json()["earning_detail"]["since_payment"]["cents"]
            assert live_cents > 0
            r2 = await c.post(
                "answers",
                headers=maya,
                json={"batch_id": batch_id, "position": 2, "item_key": k2, "answer": "skip", "elapsed_ms": 1200},
            )
            assert r2.status_code == 200

            # Simulate finished assignment (active & signals cleared while live work remains in book['work']).
            book_now, ver_now = await service.load(async_db, helper_u.id)
            book_now["active"] = None
            book_now["signals"] = {}
            await service.save(async_db, helper_u.id, book_now, ver_now, START + timedelta(days=1), helper_only=True)
            await service.commit_answer(async_db)

            # Add pre-start-day grade directly (`graded_at < start_day`). Skipped answer `r2` is already in DB on PASS surface.
            db.add(
                RankingGrade(
                    slate_id="pre-start-slate",
                    surface="label_triage",
                    grader=f"user:{helper_u.id}",
                    expert=False,
                    position=1,
                    item_key="pre-start-item",
                    grade="interesting",
                    served_card_json={"kind": "keep_fix_drop", "title": "Old card"},
                    graded_at=START - timedelta(days=5),
                )
            )
            db.commit()

            # Progress must equal exact live ledger amount (zero double-counts).
            # Advance clock to closed_day + 1 (START + 2 days) so START+1 becomes settleable, mirroring real settlement.
            monkeypatch.setattr(service, "utc_now", lambda: START + timedelta(days=2))
            after = (await c.get("progress", headers=lead)).json()
            maya_row = next(h for h in after["helpers"] if h["label"] == f"Maya · {helper_u.id}")
            assert maya_row["earnings"]["since_payment"]["cents"] == live_cents
            assert maya_row["earning_detail"]["counted"] == 1
            assert maya_row["settlement_id"]

            # Payment records exact live amount (not doubled).
            paid_res = await c.post(
                "paid",
                headers=lead,
                json={"settlement_id": maya_row["settlement_id"]},
            )
            assert paid_res.status_code == 200
            maya_book = stored[f"{service.ROOT}{helper_u.id}"].payload
            assert len(maya_book["payments"]) == 1
            assert maya_book["payments"][0]["recorded_cents"] == live_cents
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
        db.close()
