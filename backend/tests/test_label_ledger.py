"""Fictional owner and helper. No configured schedule, live account or provider."""

from copy import deepcopy
from datetime import timedelta
from fractions import Fraction
from hashlib import sha256

import httpx
import pytest

from app.services import cu_label_inbox as service
from app.services import cu_label_terms as terms
from app.utils import cu_label_inbox as inbox
from app.utils import label_ledger as ledger
from tests.test_cu_label_inbox import START, UID, ROOT, task


def digits(key):
    return str(int(sha256(key.encode()).hexdigest(), 16))


def schedule(key="rain"):
    def price(name):
        return digits(key + name)[:1] + "." + digits(key + name)[-5:]

    return dict(
        rates={k: price(k) for k in ledger.KINDS},
        daily_cap=None,
        minimum_checks=str(len(key)),
        recent_checks=str(len(key) + 1),
        zero_percent=digits(key)[-1],
        full_percent=str(100 - int(digits(key)[1])),
        catch_bonus=price("bonus"),
        start_day=START.astimezone(ledger.PT).date().isoformat(),
    )


def read(book, at=START):
    return ledger.summary(book, UID, "Reviewer", at.astimezone(ledger.PT).date(), True)


def add(book, plan, idx, at=START, **kwargs):
    return ledger.record(
        book,
        identity=str(idx),
        kind="triage",
        correct=kwargs.pop("correct", None),
        now=at,
        plan=plan,
        elapsed_ms=kwargs.pop("elapsed_ms", None),
        **kwargs,
    )


def cents(value):
    return int(value * 100 + Fraction(1, 2))


def test_defaults_never_accrue_and_invalid_terms_are_refused():
    b = inbox.new_book()
    plan = schedule()
    assert terms.valid_plan(plan)
    assert not add(b, None, "empty")
    assert not add(b, plan, "early", START - timedelta(days=1))
    assert not b.get("work")
    for field in plan:
        broken = deepcopy(plan)
        broken.pop(field)
        assert not terms.valid_plan(broken)
        broken[field] = True
        assert not terms.valid_plan(broken)
    for fields in [
        dict(rates={}),
        dict(zero_percent=plan["full_percent"]),
        dict(minimum_checks=str(-len(plan))),
        dict(recent_checks=""),
        dict(start_day="invalid"),
        dict(daily_cap="NaN"),
    ]:
        assert not terms.valid_plan(dict(plan, **fields))


def test_recent_facts_only_and_no_future_grade_reprices_yesterday():
    b = inbox.new_book()
    plan = schedule()
    threshold = int(plan["minimum_checks"])
    width = int(plan["recent_checks"])
    rate = Fraction(plan["rates"]["triage"])
    for i in range(threshold - 1):
        assert add(b, plan, i, correct=False)
    assert read(b)["earning_detail"]["accuracy_applies"] is False
    assert read(b)["earning_detail"]["since_payment"]["cents"] == cents(
        rate * (threshold - 1)
    )
    assert add(b, plan, threshold, correct=False)
    assert not read(b)["earning_detail"]["since_payment"]["cents"]
    assert add(b, plan, "pass", correct=True)
    points = Fraction(100, width)
    low, high = Fraction(plan["zero_percent"]), Fraction(plan["full_percent"])
    due = rate * width * (points - low) / (high - low)
    assert read(b)["earning_detail"]["since_payment"]["cents"] == cents(due)
    tomorrow = START + timedelta(days=1)
    for i in range(width):
        assert add(b, plan, f"next{i}", tomorrow, correct=True)
    info = read(b, tomorrow)["earning_detail"]
    assert info["checks_correct"] == info["checks_total"] == width
    assert info["ready"]["cents"] == cents(due)
    assert info["since_payment"]["cents"] == cents(due + rate * width)


def test_limit_bonus_on_confirmation_day_and_original_schedule():
    b = inbox.new_book()
    first, changed = schedule(), schedule("cloud")
    first["daily_cap"] = first["rates"]["triage"]
    assert add(b, first, "choice", catch=dict(answer="fix", grade=UID))
    shown = read(b)
    assert shown["earning_detail"]["limit_reached"]
    assert not add(b, first, "choice")
    assert add(b, first, "later")
    assert read(b)["earning_detail"]["unpaid_answers"] == 1
    tomorrow = START + timedelta(days=1)
    assert add(b, changed, "after", tomorrow)
    receipt = shown["catches"][0]["receipt"]
    with pytest.raises(ValueError):
        ledger.confirm(b, UID + 1, receipt, tomorrow)
    assert ledger.confirm(b, UID, receipt, tomorrow)
    assert not ledger.confirm(b, UID, receipt, tomorrow)
    assert not read(b, tomorrow)["catches"]
    assert not read(b, tomorrow)["earning_detail"]["pending_catches"]
    bonus = Fraction(first["catch_bonus"])
    estimate = Fraction(changed["rates"]["triage"]) + bonus
    assert read(b, tomorrow)["earnings"]["today"]["cents"] == cents(estimate)
    assert read(b, tomorrow)["earning_detail"]["ready"]["cents"] == cents(
        Fraction(first["daily_cap"])
    )


def test_one_rounding_on_payment_and_only_completed_days():
    b = inbox.new_book()
    plans = [schedule(k) for k in ("cloud", "fog")]
    total = Fraction()
    for idx in range(len(ledger.KINDS)):
        plan = plans[idx % len(plans)]
        total += Fraction(plan["rates"]["triage"])
        add(b, plan, idx, elapsed_ms=UID)
    assert read(b)["settlement_id"] is None
    # First instant of the next Pacific calendar day.
    day = START.astimezone(ledger.PT).replace(hour=0, minute=0, second=0) + timedelta(
        days=1
    )
    assert not read(b, day - timedelta(microseconds=1))["settlement_id"]
    offered = read(b, day)
    assert offered["earning_detail"]["ready"]["cents"] == cents(total)
    assert offered["hourly"][0]["per_hour"]["cents"] == cents(
        total * 3600000 / (UID * len(ledger.KINDS))
    )
    token = offered["settlement_id"]
    add(b, plan, "unclosed", day)
    with pytest.raises(ValueError):
        ledger.settle(b, UID, "Reviewer", token, UID, day)
    assert ledger.settle(b, UID, "Reviewer", token, UID + 1, day)
    assert not ledger.settle(b, UID, "Reviewer", token, UID + 1, day)
    assert b["payments"][-1]["amount"]["cents"] == cents(total)
    after = read(b, day)["earning_detail"]
    assert after["counted"] == 1 and not after["ready"]["cents"]
    assert after["since_payment"]["cents"] == cents(Fraction(plan["rates"]["triage"]))


@pytest.mark.asyncio
async def test_terms_and_catches_on_real_routes(monkeypatch):
    from app.main import app
    from app.services import get_db, get_db_rw
    from app.utils.durable_state import EnvelopeRead
    from tests.test_daily_real_card_label_set_14562 import (
        _setup_db,
        _install_auth_and_db,
        _AsyncSessionAdapter,
    )
    from app.routes import admin_ranking_eval as routes
    from app.models.models import RankingGrade

    prior = dict(app.dependency_overrides)
    db, owner, one, two = _setup_db()
    _install_auth_and_db(monkeypatch, db, {"a": one, "b": two, "lead": owner})
    assert get_db in app.dependency_overrides and get_db_rw in app.dependency_overrides
    sessions = {}
    now = [START]

    async def load(db, identity, **kwargs):
        env = deepcopy(sessions.get(identity))
        return EnvelopeRead("ok" if env else "missing", "durable", envelope=env)

    async def save(db, env, expected_generation):
        old = sessions.get(env.identity)
        if expected_generation != (old.generation if old else None):
            return {"status": "cas-miss"}
        sessions[env.identity] = deepcopy(env)
        return {"status": "ok"}

    async def flush(adapter):
        adapter._s.flush()

    async def no_game(_):
        return {}

    monkeypatch.setattr(service, "read_snapshot", load)
    monkeypatch.setattr(service, "publish_cas_snapshot_in_txn", save)
    monkeypatch.setattr(service, "utc_now", lambda: now[0])
    monkeypatch.setattr(routes, "load_game_cards_triage_spec", no_game)
    monkeypatch.setattr(_AsyncSessionAdapter, "flush", flush, raising=False)
    own = {"Authorization": "Bearer lead"}
    who = {"Authorization": "Bearer a"}
    other = {"Authorization": "Bearer b"}
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver" + ROOT + "/",
        ) as c:
            offer = (await c.get("progress", headers=own)).json()["plan_editor"]
            assert offer["values"] is None
            plan = schedule()
            plan["daily_cap"] = plan["rates"]["triage"]
            update = dict(revision=offer["revision"], values=plan)
            for headers in (who, other, {}):
                assert (
                    await c.post("plan", headers=headers, json=update)
                ).status_code == 403
            bad = deepcopy(update)
            bad["values"]["start_day"] = "bad"
            refused = await c.post("plan", headers=own, json=bad)
            assert (
                refused.status_code == 422 and plan["catch_bonus"] not in refused.text
            )
            answer = await c.post("plan", headers=own, json=update)
            assert (
                answer.status_code == 200
                and "no-store" in answer.headers["cache-control"]
            )
            assert (await c.post("plan", headers=own, json=update)).status_code == 409
            for headers in [who, other]:
                report = (await c.get("progress", headers=headers)).json()
                assert (
                    "plan_editor" not in report
                    and report["personal"]["earning_detail"]["counted"] == 0
                )
            batch = "label-triage-v1"
            description = (
                "Your choices show which example cards need a clearer caption."
            )
            monkeypatch.setitem(routes.get_batch_spec(batch), "used_for", description)
            listing = (await c.get("batches", headers=who)).json()
            offered = next(b for b in listing["batches"] if b["batch_id"] == batch)
            data = (await c.get("batch/" + batch, headers=who)).json()
            summary = (
                await c.get("summary", params={"batch_id": batch}, headers=who)
            ).json()
            for entry in (offered, data, summary):
                assert entry["used_for"] == description
            first = data["items"][0]
            choice = dict(
                batch_id=batch,
                item_key=first["item_key"],
                position=first["position"],
                answer="fix",
                note="Fictional correction",
                elapsed_ms=UID,
            )
            for retry in range(2):
                response = await c.post("answers", headers=who, json=choice)
                assert response.status_code == 200, response.text
                detail = response.json()["earning_detail"]
                assert (
                    detail["counted"] == 1
                    and detail["limit_reached"]
                    and detail["pending_catches"] == 1
                )
            assert choice["note"] not in str(sessions)
            assert db.query(RankingGrade).count() >= 1
            shown = (await c.get("progress", headers=own)).json()
            assert shown["plan_editor"]["values"] == plan
            account = next(h for h in shown["helpers"] if h["catches"])
            assert account["catches"][0]["note"] == choice["note"]
            assert account["hourly"][0]["per_hour"]["cents"] > 0
            assert (await c.get("progress", headers=other)).json()["personal"][
                "earning_detail"
            ]["counted"] == 0
            private = await c.get("progress", headers=who)
            assert (
                "plan_editor" not in private.text and choice["note"] not in private.text
            )
            confirm = dict(receipt=account["catches"][0]["receipt"])
            assert (await c.post("catch", headers=who, json=confirm)).status_code == 403
            for repeat in range(2):
                assert (
                    await c.post("catch", headers=own, json=confirm)
                ).status_code == 200
            now[0] += timedelta(days=1)
            shown = (await c.get("progress", headers=own)).json()
            account = next(h for h in shown["helpers"] if h["settlement_id"])
            assert account["catches"] == []
            paid = dict(settlement_id=account["settlement_id"])
            assert (await c.post("paid", headers=own, json=paid)).status_code == 200
            assert (await c.post("paid", headers=own, json=paid)).status_code == 200
            personal = (await c.get("progress", headers=who)).json()["personal"]
            assert not personal["earning_detail"]["since_payment"]["cents"]
            assert "hourly" not in personal and "catches" not in personal
            # A real assigned check earns credit, a skip does not.
            assigned = await service.enqueue(
                _AsyncSessionAdapter(db),
                two.id,
                [task(20, "fact"), task(21, "group")],
                reserved=set(),
            )
            work = (await c.get("batch/" + assigned, headers=other)).json()
            for row, value in zip(work["items"], ["true", "skip"]):
                response = await c.post(
                    "answers",
                    headers=other,
                    json=dict(
                        batch_id=assigned,
                        position=row["position"],
                        item_key=row["item_key"],
                        answer=value,
                    ),
                )
                assert response.json()["earning_detail"]["counted"] == 1
            assert response.json()["earning_detail"]["checks_total"] == 1

            # A newly offered type can precede its bookkeeping mapping.
            other_item = data["items"][1]
            unrated = dict(
                batch_id=batch,
                position=other_item["position"],
                item_key=other_item["item_key"],
                answer="keep",
            )
            with monkeypatch.context() as patch:
                patch.delitem(ledger.BY_KIND, "keep_fix_drop")
                saved = await c.post("answers", headers=who, json=unrated)
                assert saved.status_code == 200
                receipt = saved.json()
                assert receipt["status"] == "ok" and receipt["answer"] == "keep"
                detail = receipt["earning_detail"]
                assert detail["missing_rate"] and not detail["limit_reached"]
                assert not detail["counted"]
                assert (
                    db.query(RankingGrade)
                    .filter_by(slate_id=batch, item_key=other_item["item_key"])
                    .count()
                    == 1
                )
            retry = (await c.post("answers", headers=who, json=unrated)).json()
            assert not retry["earning_detail"]["counted"]
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
        db.close()


def test_clock_change_and_partial_limit_never_count_a_day_twice():
    # Use the fall Pacific overlap, generated from the fixture's calendar.
    from datetime import datetime, timezone

    now = datetime(START.year, 11, 1, tzinfo=ledger.PT)
    sunday = now + timedelta(days=(6 - now.weekday()) % 7)
    before = sunday.replace(hour=1, minute=40, fold=0).astimezone(timezone.utc)
    after = sunday.replace(hour=1, minute=5, fold=1).astimezone(timezone.utc)
    assert before < after
    b = inbox.new_book()
    plan = schedule()
    unit = Fraction(plan["rates"]["triage"])
    from decimal import Decimal

    plan["daily_cap"] = str(Decimal(plan["rates"]["triage"]) * 3 / 2)
    add(b, plan, "before", before)
    add(b, plan, "after", after)
    shown = read(b, after)["earning_detail"]
    assert shown["limit_reached"] and shown["counted"] == 2
    assert shown["since_payment"]["cents"] == cents(unit * 3 / 2)
    assert not shown["ready"]["cents"]
    assert (
        read(b, after + timedelta(days=1))["earning_detail"]["ready"]
        == shown["since_payment"]
    )


def test_new_terms_do_not_rewrite_completed_or_same_day_work():
    b = inbox.new_book()
    plan = schedule()
    amount = Fraction(plan["rates"]["triage"])
    add(b, plan, "first")
    plan["rates"] = schedule("storm")["rates"]
    assert read(b)["earning_detail"]["since_payment"]["cents"] == cents(amount)
    add(b, plan, "second")
    amount += Fraction(plan["rates"]["triage"])
    assert read(b)["earning_detail"]["since_payment"]["cents"] == cents(amount)
    day = START + timedelta(days=1)
    receipt = read(b, day)["settlement_id"]
    assert ledger.settle(b, UID, "Reviewer", receipt, UID + 1, day)
    assert read(b, day)["earning_detail"]["counted"] == 0
    assert not read(b, day)["earning_detail"]["since_payment"]["cents"]


def test_unpaid_card_does_not_resume_after_late_accuracy_change():
    b = inbox.new_book()
    settings = schedule()
    settings["daily_cap"] = settings["rates"]["triage"]
    add(b, settings, "first")
    for i in range(int(settings["minimum_checks"])):
        add(b, settings, i, correct=False)
    assert read(b)["earning_detail"]["limit_reached"]
    add(b, settings, "after")
    assert read(b)["earning_detail"]["counted"] == 1
    assert read(b)["earning_detail"]["unpaid_answers"] == len(b["work"]) - 1


def test_midnight_clock_skew_keeps_the_later_day_and_its_limit():
    b = inbox.new_book()
    plan = schedule()
    plan["daily_cap"] = plan["rates"]["triage"]
    midnight = (START.astimezone(ledger.PT) + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    slower = midnight - timedelta(seconds=1)
    assert add(b, plan, "first", midnight)
    assert add(b, plan, "second", slower)
    assert {r["day"] for r in b["work"]} == {midnight.date().isoformat()}
    for clock in (slower, midnight):
        detail = read(b, clock)["earning_detail"]
        assert detail["counted"] == detail["unpaid_answers"] == 1
        assert detail["limit_reached"] and detail["provisional"]
        assert not detail["ready"]["cents"]


def test_late_save_and_catch_after_recording_never_reopen_a_closed_day():
    b = inbox.new_book()
    plan = schedule()
    midnight = (START.astimezone(ledger.PT) + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    slower = midnight - timedelta(seconds=1)
    assert add(b, plan, "before", slower, catch=dict(answer="fix", grade=UID))
    token = read(b, midnight)["settlement_id"]
    assert ledger.settle(b, UID, "Reviewer", token, UID + 1, midnight)
    assert ledger.confirm(b, UID, ledger.catch_receipt(UID, b["work"][0]), slower)
    assert add(b, plan, "after", slower)
    assert (
        b["work"][0]["confirmed"] == b["work"][1]["day"] == midnight.date().isoformat()
    )
    detail = read(b, slower)["earning_detail"]
    assert detail["counted"] == 1 and not detail["ready"]["cents"]
    expected = Fraction(plan["rates"]["triage"]) + Fraction(plan["catch_bonus"])
    assert detail["since_payment"]["cents"] == cents(expected)


@pytest.mark.parametrize("broken", ["empty", "equal", "reversed", "window"])
def test_old_accuracy_inputs_cannot_divide_by_zero_or_deduct_pay(broken):
    b = inbox.new_book()
    plan = schedule()
    if broken == "empty":
        plan["minimum_checks"] = str(0)
    elif broken == "equal":
        plan["full_percent"] = plan["zero_percent"]
    elif broken == "reversed":
        plan["full_percent"], plan["zero_percent"] = (
            plan["zero_percent"],
            plan["full_percent"],
        )
    else:
        plan["recent_checks"] = str(0)
    size = max(1, int(plan["minimum_checks"]))
    for idx in range(size):
        assert add(b, plan, idx, correct=None if broken == "empty" else False)
    detail = read(b)["earning_detail"]
    assert not detail["accuracy_applies"]
    assert detail["since_payment"]["cents"] == cents(
        size * Fraction(plan["rates"]["triage"])
    )


def test_every_served_card_kind_is_covered_by_the_shared_schedule():
    from app.utils.daily_label_set import build_daily_triage_spec
    from app.utils.game_cards_label_batch import (
        _game_card_triage_item,
        build_game_cards_triage_spec,
    )
    from app.utils.unified_labeling import UNIFIED_LABEL_BATCHES, get_mixed_batch_items
    from tests.test_daily_real_card_label_set_14562 import _make_discover_slate

    day = START.date().isoformat()
    slate = _make_discover_slate(day)
    daily = build_daily_triage_spec(
        dict(candidates=slate.candidates, served_order=slate.served_order),
        day_str=day,
        today_str=day,
    )
    game = build_game_cards_triage_spec(
        [
            _game_card_triage_item(
                item_key="fixture",
                category="weather",
                date_line=day,
                prompt_text="Will the harbor freeze?",
                sub_text="",
                preview_rows=[],
            )
        ]
    )
    keys = set()
    for spec in [daily, game, *UNIFIED_LABEL_BATCHES.values()]:
        items = get_mixed_batch_items(spec["batch_id"], spec_override=spec)
        assert items, spec["batch_id"]
        keys.update(ledger.BY_KIND[item["kind"]] for item in items)
    keys.update(set(inbox.KINDS) - {"fact"})
    assert keys == ledger.KINDS.keys()
