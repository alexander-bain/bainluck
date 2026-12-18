"""Fictional offers only. Test the ranking separately from member omissions."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
from itertools import count
from math import comb
from pathlib import Path

import pytest

from app.utils import fun_choices as c

NOW = datetime(2024, 2, 1, tzinfo=timezone.utc)


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "tools/exceptional")
    )
    return importlib.import_module("format_trial")


def exported(rows):
    return dict(count=len(rows), rows=rows)


def packet(t, n=24, duplicate_title=False, tied_members=False, *, training_n=None):
    keys = (k for i in count() if c.practice_key(k := f"fun:fiction:raft{i}"))
    catalog = []

    def make(day, at, n):
        deck, results = [], []
        for i in range(n):
            members = []
            for j in range(3 + i % 2):
                k = next(keys)
                subject = "cloud" + k.split(":")[-1]
                long = j == 1 or (day == "future" and tied_members and j == 2)
                extra = " with a green roof" if long else ""
                action = "be delayed" if i < n // 2 else "reach the river"
                title = f"Will {subject}{extra} {action}?"
                if day == "future" and duplicate_title and i == j == 0:
                    title = catalog[0]["title"].upper()
                catalog.append(dict(key=k, title=title, subject=subject, topic="film"))
                members.append(c.Market(k, title, "film", ""))
            a, b = c.Side("Only this?", (members[0],)), c.Side("Which?", tuple(members))
            deck.append(
                c.Choice("presentation", a, b)
                if i % 2
                else c.Choice("presentation", b, a)
            )
            if i < n // 2:
                results.append(
                    dict(answer="right" if i % 2 else "left", comparison_omit=2)
                )
            else:
                results.append(
                    dict(
                        answer=["both", "neither", "left" if i % 2 else "right"][i % 3]
                    )
                )
        # Ordinary market votes and repeats contribute zero presentation votes.
        a, b = (c.Side("", (m,)) for m in members[:2])
        deck.append(c.Choice("market", a, b))
        results.append(dict(answer="left"))
        deck.append(deck[0].swap(deck[0].item(day, 1)["item_key"]))
        results.append(dict(answer="right", comparison_omit=3))
        offers = t.offers(day, deck, captured=min(NOW, at - timedelta(hours=1)))
        return offers, [
            dict(row, **vote, time=at.isoformat())
            for row, vote in zip(t._evidence(offers), results, strict=True)
        ]

    history_offers, prior = make(
        "earlier", NOW - timedelta(days=1), n if training_n is None else training_n
    )
    offers, later = make("future", NOW + timedelta(hours=1), n)
    return (
        dict(
            comparisons=exported(prior),
            history_offers=history_offers,
            offers=offers,
            markets=catalog,
        ),
        later,
    )


def run(t, inputs, answers):
    plan = t.prepare(inputs, NOW)
    records = exported(inputs["comparisons"]["rows"] + answers)
    return t.score(plan, records, t.digest(plan), NOW + timedelta(hours=2))


def test_frozen_rank_and_explicit_omissions_beat_random_on_a_planted_signal(trial):
    doc, answers = packet(trial)
    frozen = trial.prepare(doc, NOW)
    assert frozen == trial.prepare(deepcopy(doc), NOW)
    assert "Will " not in trial.n.canonical(frozen)
    report = run(trial, doc, answers)
    assert "fun:" not in trial.n.canonical(report)
    assert "choice-" not in trial.n.canonical(report)
    assert (
        report["repeats"]
        == report["training"]["repeats"]
        == dict(compared=1, matched=1)
    )
    assert report["training"]["presentations"] == 24 and report["excluded"] == 0
    trial_scores = report["preference"]
    assert trial_scores["status"] == "measured"
    assert trial_scores["all"] == dict(count=24, group=12, single=4, both=4, neither=4)
    assert trial_scores["ranked"]["group"] == 12 > trial_scores["shuffled"]["group"]
    assert trial_scores["ranked"]["neither"] == 0
    assert trial_scores["random_expected"] == 6
    assert trial_scores["random_tail"] == pytest.approx(1 / comb(24, 12))
    omitted = report["omissions"]
    assert omitted["explicit"] == omitted["hits"] == omitted["scored"] == 12
    assert omitted["status"] == "measured"
    assert omitted["random_expected"] == pytest.approx(6 / 3 + 6 / 4)
    assert omitted["random_tail"] == pytest.approx((1 / 3 * 1 / 4) ** 6)


def test_disagreement_and_bad_predictions_are_visible(trial):
    doc, answers = packet(trial)
    for row in answers[:12]:
        row.update(answer="neither", comparison_omit=1)
    answers[-1]["answer"] = "left"
    report = run(trial, doc, answers)
    assert report["repeats"] == dict(compared=1, matched=0)
    assert report["preference"]["ranked"]["neither"] == 12
    assert report["preference"]["random_tail"] == 1
    assert report["omissions"]["hits"] == 0 and report["omissions"]["random_tail"] == 1


def test_abstain_when_thin_or_no_separation(trial):
    doc, answers = packet(trial, n=6)
    report = run(trial, doc, answers)
    assert (
        report["preference"]["status"]
        == report["omissions"]["status"]
        == "not enough votes"
    )
    assert "ranked" not in report["preference"]
    assert report["omissions"]["explicit"] == 3 and report["omissions"]["scored"] == 0
    doc, answers = packet(trial)
    for row in doc["comparisons"]["rows"][:24]:
        row["answer"] = "both"
        row.pop("comparison_omit", None)
    report = run(trial, doc, answers)
    assert report["preference"]["status"] == "no separation"
    assert report["omissions"]["status"] == "not enough votes"


@pytest.mark.parametrize("training", [19, 20])
def test_training_presentation_minimum_with_enough_later_votes(trial, training):
    doc, answers = packet(trial, training_n=training)
    report = run(trial, doc, answers)
    assert report["training"]["presentations"] == training
    preference = report["preference"]
    assert preference["all"]["count"] == 24
    assert preference["status"] == (
        "measured" if training == 20 else "not enough votes"
    )
    assert ("ranked" in preference) == (training == 20)


@pytest.mark.parametrize("training", [9, 10])
def test_training_omission_minimum_with_enough_later_votes(trial, training):
    doc, answers = packet(trial)
    for row in doc["comparisons"]["rows"][training:12]:
        del row["comparison_omit"]
    report = run(trial, doc, answers)
    assert report["training"]["omissions"] == training
    assert report["preference"]["status"] == "measured"
    omissions = report["omissions"]
    assert omissions["explicit"] == 12
    assert omissions["scored"] == (12 if training == 10 else 0)
    expected = "measured" if training == 10 else "not enough votes"
    assert omissions["status"] == expected
    # The scorer also guards its own threshold, even given enough predictions.
    assert trial._omissions([(3, True)] * 12, training)["status"] == expected


@pytest.mark.parametrize("field", ["subject", "family"])
def test_overlap_with_prior_or_another_offer_excluded_before_scoring(trial, field):
    doc, answers = packet(trial)
    markets = doc["markets"]
    if field == "family":
        markets[0][field] = "imaginary-event"
        markets[-5][field] = "other-event"
    copy = markets[0][field]
    markets[-1][field] = " \u200b" + copy.upper() if field == "subject" else copy
    markets[-9][field] = markets[-5][field]
    report = run(trial, doc, answers)
    assert report["excluded"] == 2
    assert report["preference"]["all"]["count"] == 22


def test_reserved_keys_and_future_answers_refused(trial):
    doc, _ = packet(trial, n=4)
    reserved = next(
        k for i in count() if not c.practice_key(k := f"fun:fiction:reserved{i}")
    )
    for row in [doc["offers"][0], doc["comparisons"]["rows"][0]]:
        good = row["left_keys"][1]
        row["left_keys"][1] = reserved
        with pytest.raises(ValueError):
            trial.prepare(doc, NOW)
        row["left_keys"][1] = good
    for name, value in [
        ("answer", "left"),
        ("comparison_omit", 2),
        ("time", NOW.isoformat()),
    ]:
        doc["offers"][0][name] = value
        with pytest.raises(ValueError):
            trial.prepare(doc, NOW)
        del doc["offers"][0][name]
    doc["comparisons"]["rows"][0]["time"] = NOW.isoformat()
    with pytest.raises(ValueError):
        trial.prepare(doc, NOW)


def test_pin_changed_or_incomplete_export_and_invalid_repeat_refused(trial):
    doc, answers = packet(trial, n=6)
    plan = trial.prepare(doc, NOW)
    pin = trial.digest(plan)
    rows = doc["comparisons"]["rows"] + answers
    end = NOW + timedelta(hours=2)
    with pytest.raises(ValueError):
        trial.score(dict(plan, excluded=1), exported(rows), pin, end)
    with pytest.raises(ValueError):
        trial.score(plan, exported(rows[:-1]), pin, end)
    with pytest.raises(ValueError):
        trial.score(plan, exported(rows + [rows[-1]]), pin, end)
    for index, change in [
        (0, dict(answer="both")),
        (-3, dict(time=NOW.isoformat())),
        (-3, dict(time=(end + timedelta(minutes=1)).isoformat())),
        (-2, dict(left_keys=rows[0]["right_keys"])),
        (-1, dict(repeat_of=rows[-2]["item_key"])),
        (-1, dict(comparison_omit=True)),
        (-1, dict(comparison_omit=4)),
    ]:
        modified = deepcopy(rows)
        modified[index].update(change)
        with pytest.raises(ValueError):
            trial.score(plan, exported(modified), pin, end)


def test_offline_dealer_evidence_covers_the_whole_day_but_only_presentations_score(
    trial,
):
    from tests.test_fun_choice_spacing_852 import records

    sample = records(160)
    offers = trial.offers(
        "invented-day", c.deck("invented-day", sample, set(), []), captured=NOW
    )
    assert len(offers) == 50
    seen = {
        k
        for row in offers
        if row["kind"] == "presentation"
        for k in row["right_keys"] + row["left_keys"]
    }
    markets = [
        dict(key=m.key, title=m.title, topic=m.topic, subject=m.key)
        for m in sample
        if m.key in seen
    ]
    inputs = dict(
        offers=offers, history_offers=[], markets=markets, comparisons=exported([])
    )
    answers = [
        dict(row, answer="both", time=(NOW + timedelta(minutes=i + 1)).isoformat())
        for i, row in enumerate(trial._evidence(offers))
    ]
    report = run(trial, inputs, answers)
    assert report["repeats"] == dict(compared=5, matched=5)
    assert report["preference"]["all"]["both"] == 10
    assert report["preference"]["status"] == "not enough votes"


def test_daily_cross_topic_pair_does_not_allow_member_omission(trial):
    keys = (k for j in count() if c.practice_key(k := f"fun:boat:{j}"))
    a = c.Market(next(keys), "Will the blue kite land?", "film", "")
    b = c.Market(next(keys), "Will the stone float?", "art", "")
    pair = c.Choice("presentation", c.Side("Two?", (a, b)), c.Side("One?", (a,)))
    offers = trial.offers("invented", [pair], captured=NOW)
    doc = dict(
        offers=offers,
        comparisons=exported([]),
        history_offers=[],
        markets=[
            dict(key=m.key, title=m.title, topic=m.topic, subject=m.key) for m in [a, b]
        ],
    )
    answers = [
        dict(
            trial._evidence(offers)[0],
            time=(NOW + timedelta(hours=1)).isoformat(),
            answer="right",
        )
    ]
    assert run(trial, doc, answers)["preference"]["all"]["single"] == 1
    with pytest.raises(ValueError):
        run(trial, doc, [dict(answers[0], comparison_omit=1)])


@pytest.mark.parametrize("scope", ["history_offers", "offers"])
def test_original_titles_are_bound_even_if_the_digest_is_rewritten(trial, scope):
    doc, _ = packet(trial)
    row = doc[scope][1]
    key = row["right_keys"][1]
    member = next(m for m in doc["markets"] if m["key"] == key)
    member["title"] = "Will the glass tram reach the river?"
    with pytest.raises(ValueError, match="titles"):
        trial.prepare(doc, NOW)
    row["receipt"]["title_sha256"][1][1] = trial.r.fingerprint(member["title"])
    with pytest.raises(ValueError, match="titles"):
        trial.prepare(doc, NOW)


@pytest.mark.parametrize("scope", ["history_offers", "offers"])
def test_receipt_required_for_every_presentation_and_reversal_before_answers(
    trial, scope
):
    doc, _ = packet(trial, n=4)
    for index in [0, -1]:
        x = deepcopy(doc)
        del x[scope][index]["receipt"]
        with pytest.raises(ValueError):
            trial.prepare(x, NOW)
        x = deepcopy(doc)
        x[scope][index]["receipt"]["title_sha256"][0].pop()
        with pytest.raises(ValueError):
            trial.prepare(x, NOW)
        x = deepcopy(doc)
        x[scope][index]["receipt"]["captured"] = (
            NOW if scope == "history_offers" else NOW + timedelta(hours=1)
        ).isoformat()
        with pytest.raises(ValueError):
            trial.prepare(x, NOW)
    del doc[scope]
    with pytest.raises(ValueError):
        trial.prepare(doc, NOW)


def test_official_score_requires_exact_offer_order_and_original_item_keys(trial):
    doc, answers = packet(trial, n=6)
    answers[1], answers[2] = answers[2], answers[1]
    with pytest.raises(ValueError, match="order"):
        run(trial, doc, answers)
    answers[1], answers[2] = answers[2], answers[1]
    answers[1]["item_key"] = "choice-" + trial.digest("different served title")
    with pytest.raises(ValueError, match="titles"):
        run(trial, doc, answers)


def test_same_normalized_title_in_two_valid_dealer_receipts_is_excluded(trial):
    doc, answers = packet(trial, duplicate_title=True)
    assert run(trial, doc, answers)["excluded"] == 1


def test_tied_weak_member_predictions_do_not_count_as_attempts(trial):
    doc, answers = packet(trial, tied_members=True)
    report = run(trial, doc, answers)
    assert report["omissions"]["explicit"] == 12
    assert report["omissions"]["scored"] == report["omissions"]["hits"] == 0
    assert report["omissions"]["status"] == "not enough votes"


def test_reversal_with_new_prompt_is_not_a_repeat_even_with_valid_key(trial):
    doc, _ = packet(trial, n=4)
    markets = {
        row["key"]: c.Market(row["key"], row["title"], row["topic"], "")
        for row in doc["markets"]
    }
    original = doc["offers"][0]
    swap = c.Choice(
        "presentation",
        c.Side("Changed?", tuple(markets[k] for k in original["right_keys"])),
        c.Side("Which?", tuple(markets[k] for k in original["left_keys"])),
        original["item_key"],
    )
    doc["offers"][-1] = trial._offer("future", len(doc["offers"]), swap, NOW)
    with pytest.raises(ValueError, match="Changed reversal"):
        trial.prepare(doc, NOW)


def test_altering_and_resealing_title_receipt_cannot_match_official_score_day(trial):
    doc, answers = packet(trial, n=4)
    first = doc["offers"][1]
    key = first["right_keys"][1]
    next(row for row in doc["markets"] if row["key"] == key)[
        "title"
    ] = "Will the airship return?"
    markets = {
        row["key"]: c.Market(row["key"], row["title"], row["topic"], "")
        for row in doc["markets"]
    }
    changed = c.Choice(
        "presentation",
        c.Side("Only this?", tuple(markets[k] for k in first["left_keys"])),
        c.Side("Which?", tuple(markets[k] for k in first["right_keys"])),
    )
    doc["offers"][1] = trial._offer("future", 2, changed, NOW)
    with pytest.raises(ValueError, match="served titles"):
        run(trial, doc, answers)


def test_earlier_answers_do_not_train_but_still_block_reuse_and_history_edits(trial):
    doc, later = packet(trial)
    early = dict(
        later[0],
        item_key="choice-" + "f" * 64,
        time=(NOW - timedelta(days=3)).isoformat(),
    )
    previous = [early] + doc["comparisons"]["rows"]
    doc["comparisons"] = exported(previous)
    enrollment = NOW - timedelta(days=2)
    with pytest.raises(ValueError, match="Incomplete dealer history"):
        trial.prepare(doc, NOW)
    plan = trial.prepare(doc, NOW, enrolled=enrollment)
    assert plan["training"]["earlier_answers_excluded"] == 1
    assert plan["training"]["presentations"] == 24
    assert plan["excluded"] == 1
    assert later[0]["item_key"] not in plan["predictions"]
    pin = trial.digest(plan)
    answers = exported(previous + later)
    assert trial.score(plan, answers, pin, NOW + timedelta(hours=2))["excluded"] == 1
    early["answer"] = "neither"
    with pytest.raises(ValueError, match="Changed history"):
        trial.score(plan, answers, pin, NOW + timedelta(hours=2))
    with pytest.raises(ValueError, match="Receipt predates"):
        trial.prepare(doc, NOW, enrolled=NOW - timedelta(days=1, minutes=20))
    with pytest.raises(ValueError, match="Incomplete dealer"):
        trial.prepare(doc, NOW, enrolled=NOW - timedelta(days=4))


def test_enrollment_pin_is_required_before_reading_the_input(
    trial, tmp_path, monkeypatch, capsys
):
    directory = tmp_path / "private"
    missing = tmp_path / "does-not-exist"
    monkeypatch.setattr("sys.argv", ["test", "begin", str(directory)])
    trial.main()
    assert (
        trial.digest(trial.n.read(directory / "start.json"))
        == capsys.readouterr().out.strip()
    )
    monkeypatch.setattr(
        "sys.argv", ["test", "prepare", str(directory), str(missing), "--pin", "bad"]
    )
    with pytest.raises(ValueError, match="Wrong start"):
        trial.main()
    assert not (directory / "plan.json").exists()


def test_full_private_trial_replays_once_and_writes_totals_only(
    trial, tmp_path, monkeypatch, capsys
):
    directory = tmp_path / "private"
    inputs, results = tmp_path / "train.json", tmp_path / "answers.json"
    packet_in, answers = packet(trial)
    inputs.write_text(trial.n.canonical(packet_in))
    results.write_text(
        trial.n.canonical(exported(packet_in["comparisons"]["rows"] + answers))
    )

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return current

    monkeypatch.setattr(trial, "datetime", Clock)
    current = NOW - timedelta(days=2)
    monkeypatch.setattr("sys.argv", ["test", "begin", str(directory)])
    trial.main()
    begin = capsys.readouterr().out.strip()
    current = NOW
    monkeypatch.setattr(
        "sys.argv", ["test", "prepare", str(directory), str(inputs), "--pin", begin]
    )
    trial.main()
    prepared = capsys.readouterr().out.strip()
    current = NOW + timedelta(hours=2)
    monkeypatch.setattr(
        "sys.argv", ["test", "score", str(directory), str(results), "--pin", prepared]
    )
    trial.main()
    output = capsys.readouterr().out
    file = directory / "totals.json"
    assert file.read_text() == output and file.stat().st_mode & 0o077 == 0
    assert all(term not in output for term in ("Will ", "choice-", "fun:"))
    assert trial.n.read(file)["preference"]["ranked"]["group"] == 12
    with pytest.raises(ValueError):
        trial.main()
