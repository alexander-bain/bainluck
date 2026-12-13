"""Invented review assignments only."""

from copy import deepcopy
import pytest
from app.utils.originals_engine.originals import digest
from app.utils.originals_engine.verdict import review


def packet():
    pool = [
        {"id": str(i), "kind": "count" + str(i % 2), "number": "12"} for i in range(10)
    ]
    plan = {
        "links": [
            {"id": "l1", "ref": "m1", "subject": "Q11", "no_subject": False},
            {"id": "l2", "ref": "m2", "subject": None, "no_subject": False},
        ],
        "numbers": [{"id": "n0", "candidate": "0"}, {"id": "n1", "candidate": "1"}],
        "originals": [{"id": "p1", "candidate": "4", "engine": "B"}],
        "sets": [],
        "days": [],
    }
    votes = {
        "links": [
            {"id": "l1", "decision": "one", "subject_id": "Q11"},
            {"id": "l2", "decision": "none"},
        ],
        "numbers": [
            {"id": "n0", "status": "verified", "answer": "12"},
            {"id": "n1", "status": "verified", "answer": "12"},
        ],
        "originals": [{"id": "p1", "prefer": "B", "run_A": False, "run_B": True}],
    }
    return pool, plan, digest([pool, plan]), votes


def test_missing_packets_are_pending_and_unresolved_is_not_a_correct_abstention():
    pool, plan, pin, ballot = packet()
    r = review(pool, plan, pin, {})
    assert r["arithmetic"]["eligible_candidates"] == 0
    assert not r["preferences"]["days"]["passed"]
    assert not r["meets_checks"] and not r["publish"]
    r = review(pool, plan, pin, ballot)
    assert r["identities"]["correct"] == 1
    assert r["preferences"]["originals"]["qualified_originals"] == 1
    assert not r["meets_checks"]


@pytest.mark.parametrize(
    "status,answer", [("unsupported", None), ("verified", "13"), ("verified", "12%")]
)
def test_one_miss_removes_the_entire_kind_including_unseen_candidates(status, answer):
    pool, plan, pin, ballot = packet()
    ballot["numbers"][0].update(status=status, answer=answer)
    result = review(pool, plan, pin, ballot)
    assert result["arithmetic"]["rejected"] == ["count0"]
    assert result["arithmetic"]["eligible_candidates"] == 5
    assert result["arithmetic"]["rejected_candidates"] == 5
    assert not result["preferences"]["originals"]["qualified_originals"]


def test_unknown_and_missing_number_do_not_pass():
    pool, plan, pin, ballot = packet()
    ballot["numbers"] = [dict(id="n0", status="unknown")]
    r = review(pool, plan, pin, ballot)
    assert r["arithmetic"]["pending"] == ["count0", "count1"]
    assert not r["arithmetic"]["rejected"]
    assert not r["arithmetic"]["all_checked"]


@pytest.mark.parametrize(
    "fault",
    [
        "foreign",
        "double",
        "units",
        "pin",
        "pool",
        "preference",
        "invalid",
        "wrong_id",
        "bad_side",
        "repeat",
    ],
)
def test_reject_malformed_or_substituted_ballots(fault):
    pool, plan, pin, ballot = packet()
    if fault == "foreign":
        ballot["numbers"][0]["id"] = "absent"
    if fault == "double":
        ballot["links"] *= 2
    if fault == "units":
        ballot["numbers"][0]["answer"] = 12
    if fault == "pin":
        plan["sets"] = plan["originals"]
    if fault == "pool":
        pool[0]["number"] = "13"
    if fault == "preference":
        ballot["originals"][0]["run_A"] = 1
    if fault == "invalid":
        ballot["links"][0]["decision"] = "yes"
    if fault == "wrong_id":
        ballot["links"][0]["subject_id"] = None
    if fault == "bad_side":
        plan["originals"][0]["engine"] = "C"
        pin = digest([pool, plan])
    if fault == "repeat":
        plan["numbers"].append({"id": "n2", "candidate": "1"})
        pin = digest([pool, plan])
    with pytest.raises(ValueError):
        review(pool, plan, pin, ballot)


def test_link_denominators_are_separate_and_ties_stay_in_panel():
    pool, plan, pin, ballot = packet()
    ballot["originals"][0].update(prefer="tie")
    ballot["links"][0]["subject_id"] = "Q99"
    r = review(pool, plan, pin, ballot)
    panel = r["preferences"]["originals"]
    assert panel["ties_or_neither"] == panel["answered"] == 1
    assert panel["preferred"] == 0
    assert r["identities"]["attempted"] == r["identities"]["wrong_links"] == 1
    assert r["identities"]["answered"] == 2


def test_boundaries_and_no_automatic_publication():
    pool = [
        {"id": str(i), "kind": "g" + str(i % 50), "number": "1"} for i in range(10000)
    ]
    plan = {"links": [], "numbers": []}
    votes = deepcopy(plan)
    for i in range(500):
        key = "l" + str(i)
        plan["links"].append(
            dict(
                id=key,
                ref="m" + str(i),
                subject="Q1" if i < 460 else None,
                no_subject=False,
            )
        )
        votes["links"].append(
            dict(id=key, decision="one", subject_id="Q1" if i >= 10 else "Q2")
        )
    for i in range(50):
        key = "m" + str(i)
        plan["numbers"].append(dict(id=key, candidate=str(i)))
        votes["numbers"].append(dict(id=key, status="verified", answer="1"))
    for name, n in [("days", 7), ("sets", 50), ("originals", 1000)]:
        plan[name] = [
            dict(id=name + str(i), candidate=str(i), engine="A") for i in range(n)
        ]
        votes[name] = [
            dict(
                id=name + str(i),
                prefer="A" if i < 0.6 * n else "tie",
                run_A=True,
                run_B=False,
            )
            for i in range(n)
        ]
    pin = digest([pool, plan])
    result = review(pool, plan, pin, votes)
    assert result["meets_checks"] and not result["publish"]
    assert not result["identities"]["within_link_error_rate"]
    votes["days"][0]["prefer"] = "tie"
    assert not review(pool, plan, pin, votes)["meets_checks"]
    votes["days"][0]["prefer"] = "A"
    votes["originals"][0]["run_A"] = False
    assert not review(pool, plan, pin, votes)["meets_checks"]
