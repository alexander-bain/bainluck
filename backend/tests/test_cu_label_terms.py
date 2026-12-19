"""Only generated inputs, local requests and in-memory snapshots."""

import json
import re
import traceback
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request

from app.services import cu_label_inbox as inbox
from app.services import cu_label_terms as terms
from app.utils.durable_state import checksum_payload

OWNER, FIRST, SECOND = range(1, 4)
LABEL = "Reviewer"


def _values(seed: str) -> dict[str, str]:
    # Synthesize exact strings, including precision that a float would lose.
    def number(field: str) -> str:
        digits = str(int(checksum_payload([seed, field]), 16))
        return digits[0] + "." + digits[1:]

    low, high = sorted((number("lower"), number("upper")), key=Decimal)
    return dict(
        rate=number("rate"),
        daily_cap=number("limit"),
        minimum_multiplier=low,
        maximum_multiplier=high,
        catch_bonus=number("extra"),
    )


def _request(body, *, query=b"", mime=b"application/json") -> Request:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()

    async def receive():
        return {"type": "http.request", "body": raw}

    return Request(
        {
            "type": "http",
            "path": "/label/terms",
            "query_string": query,
            "headers": [(b"content-type", mime)],
        },
        receive,
    )


@pytest.fixture
def records(monkeypatch):
    books = {uid: {"history": ["unchanged"], "terms": None} for uid in (FIRST, SECOND)}
    versions = dict.fromkeys(books, 17)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    async def roster(_):
        for uid in (OWNER, *books):
            yield uid, LABEL, uid != OWNER

    async def load(_, uid):
        return deepcopy(books[uid]), versions[uid]

    async def save(_, uid, book, version, now, *, helper_only):
        assert helper_only
        assert versions[uid] == version
        books[uid] = deepcopy(book)
        versions[uid] += 1

    monkeypatch.setattr(inbox, "helper_accounts", roster)
    monkeypatch.setattr(inbox, "load", load)
    monkeypatch.setattr(inbox, "save", AsyncMock(side_effect=save))
    return db, books, versions


def test_revision_covers_account_label_version_and_exact_draft():
    book = {"terms_draft": _values("original")}
    shown = terms.editor(FIRST, LABEL, book, 17)
    assert set(shown) == {"revision", "values"}
    assert re.fullmatch("[0-9a-f]{64}", shown["revision"])
    assert shown["values"] == book["terms_draft"]
    shown["values"]["rate"] = _values("other")["rate"]
    assert book["terms_draft"] == _values("original")
    for other in (
        (SECOND, LABEL, book, 17),
        (FIRST, "Renamed", book, 17),
        (FIRST, LABEL, book, 18),
        (FIRST, LABEL, {"terms_draft": shown["values"]}, 17),
    ):
        assert terms.editor(*other)["revision"] != shown["revision"]
    with pytest.raises(HTTPException) as error:
        terms.editor(FIRST, LABEL, {"terms_draft": {"unexpected": shown}}, 17)
    assert error.value.status_code == 503
    assert shown["revision"] not in str(error.value)


async def test_draft_changes_only_the_selected_account_and_cannot_replay(records):
    db, books, versions = records
    before = deepcopy(books)
    for seed in ("initial", "replace"):
        shown = terms.editor(SECOND, LABEL, books[SECOND], versions[SECOND])
        if seed == "initial":
            assert shown["values"] is None
        values = _values(seed)
        if seed == "replace":
            values["minimum_multiplier"] = values["maximum_multiplier"]
            values["daily_cap"] = values["daily_cap"].partition(".")[0]
        body = dict(shown, values=values)
        assert await inbox.save_terms(db, _request(body), OWNER) == {"status": "ok"}
        assert books[FIRST] == before[FIRST]
        assert books[SECOND] == dict(before[SECOND], terms_draft=values)
        assert (
            terms.editor(SECOND, LABEL, books[SECOND], versions[SECOND])["values"]
            == values
        )
        with pytest.raises(HTTPException) as error:
            await inbox.save_terms(db, _request(body), OWNER)
        assert error.value.status_code == 409
    assert db.commit.await_count == inbox.save.await_count == 2


async def test_wrong_target_or_stale_snapshot_is_never_written(records):
    db, books, versions = records
    for target, version in (
        (OWNER, versions[FIRST]),
        (SECOND, versions[SECOND] - 1),
        (FIRST, None),
    ):
        body = terms.editor(target, LABEL, books[FIRST], version)
        body["values"] = _values("private")
        with pytest.raises(HTTPException) as error:
            await inbox.save_terms(db, _request(body), OWNER)
        assert error.value.status_code == 409
    inbox.save.assert_not_awaited()
    db.commit.assert_not_awaited()


async def test_invalid_input_never_reaches_storage_or_echoes(records, caplog):
    db, books, versions = records
    values = _values("private")
    revision = terms.editor(FIRST, LABEL, books[FIRST], versions[FIRST])["revision"]
    body = dict(revision=revision, values=values)
    rate = values["rate"]
    invalid = [
        _request(body, query=b"x=y"),
        _request(body, mime=b"text/plain"),
        _request(dict(body, uid=SECOND)),
        _request(dict(body, revision=revision.upper())),
        _request(dict(body, values=dict(values, unexpected=rate))),
        _request(dict(body, values={"rate": rate})),
        _request(dict(body, values=None)),
        _request(
            dict(
                body,
                values=dict(
                    values,
                    minimum_multiplier=values["maximum_multiplier"],
                    maximum_multiplier=values["minimum_multiplier"],
                ),
            )
        ),
        _request(json.dumps(body).encode()[:-1]),
        _request(
            (json.dumps(body)[:-1] + ', "revision": "' + revision + '"}').encode()
        ),
    ]
    for bad in (
        "",
        " " + rate,
        rate + " ",
        "+" + rate,
        "-" + rate,
        "0" + rate,
        rate + "e" + rate[0],
        rate + ".",
        "NaN",
        "Infinity",
        "٣",
        rate * 100,
        True,
        None,
        [],
        {},
        float(rate),
    ):
        invalid.append(_request(dict(body, values=dict(values, rate=bad))))
    for request in invalid:
        with pytest.raises(HTTPException) as error:
            await inbox.save_terms(db, request, OWNER)
        assert error.value.status_code == 422
        assert "no-store" in error.value.headers["Cache-Control"]
        trace = "".join(traceback.format_exception(error.value))
        assert rate not in trace and revision not in trace
    assert rate not in caplog.text and revision not in caplog.text
    inbox.save.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("failure", ["conflict", "commit", "rollback"])
async def test_write_failure_rolls_back_without_leaking_inputs(
    records, failure, caplog
):
    db, books, versions = records
    values = _values("private")
    body = terms.editor(FIRST, LABEL, books[FIRST], versions[FIRST])
    body["values"] = values
    if failure == "conflict":
        inbox.save.side_effect = HTTPException(409, values["rate"])
    else:
        db.commit.side_effect = RuntimeError(values["rate"])
        if failure == "rollback":
            db.rollback.side_effect = RuntimeError(values["rate"])
    with pytest.raises(HTTPException) as error:
        await inbox.save_terms(db, _request(body), OWNER)
    db.rollback.assert_awaited_once()
    assert error.value.status_code == (409 if failure == "conflict" else 503)
    trace = "".join(traceback.format_exception(error.value))
    assert values["rate"] not in trace and values["rate"] not in caplog.text
