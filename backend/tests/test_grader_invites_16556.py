"""Labeled links that let friends and family in to grade (#16556, ruling 3A).

The owner makes one link per person or group and can switch each on or off. What
these guard: nobody but the owner's own account can see or change them, a link
that could not be read is never reported as "no links", two changes at once never
lose one, and the secret part of a link never reaches a log or an address.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import httpx
import pytest

from app.main import app
from app.routes import admin_utils
from app.services import friends_round_service, get_db, get_db_rw, grader_invites
from app.services.durable_snapshots import STATUS_CAS_MISS, STATUS_ERROR, STATUS_OK
from app.utils.durable_state import MISSING, OK, UNAVAILABLE, EnvelopeRead

URL = "/api/admin/grader-invites"
LINK = "https://www.bainluck.com/grade#invite="
MACHINE_TOKEN = "machine-token-for-tests-only"
READONLY_TOKEN = "readonly-token-for-tests-only-0123456789"


class Store:
    """The one stored document, with the real compare-and-swap rule."""

    def __init__(self) -> None:
        self.envelope = None
        self.reads = 0
        self.fail_read = False
        self.fail_write = False
        #: Runs between the read and the write, as a second browser tab would.
        self.meanwhile = None

    async def read(self, _db, identity, **_kw):
        self.reads += 1
        assert identity == grader_invites.IDENTITY
        if self.fail_read:
            return EnvelopeRead(UNAVAILABLE, "durable", error="connection reset")
        if self.envelope is None:
            return EnvelopeRead(MISSING, "durable")
        return EnvelopeRead(OK, "durable", envelope=self.envelope)

    async def publish(self, _db, envelope, *, expected_generation):
        if self.meanwhile:
            meanwhile, self.meanwhile = self.meanwhile, None
            await meanwhile()
        if self.fail_write:
            return {"status": STATUS_ERROR, "error": "disk full"}
        current = self.envelope.generation if self.envelope else None
        if current != expected_generation:
            return {"status": STATUS_CAS_MISS}
        assert current is None or envelope.generation > current
        self.envelope = envelope
        return {"status": STATUS_OK}


@pytest.fixture
def store(monkeypatch) -> Store:
    held = Store()
    monkeypatch.setattr(grader_invites, "read_snapshot", held.read)
    monkeypatch.setattr(grader_invites, "publish_cas_snapshot", held.publish)
    return held


@pytest.fixture
def client(monkeypatch, store):
    people = {
        level: 900 + i
        for i, level in enumerate(("reader", "labeler", "admin", "owner"))
    }

    # Only the Firebase lookup is faked: the real router dependency stamps the request.
    async def who_is_this(request, db=None):
        level = admin_utils.bearer_credentials(request)
        if level not in people:
            return None
        return people[level], f"{level}@example.com", level, level.title()

    async def no_db():
        yield SimpleNamespace()

    monkeypatch.setenv("ADMIN_TOKEN", MACHINE_TOKEN)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_TOKEN)
    monkeypatch.setattr(admin_utils, "_resolve_account_identity", who_is_this)
    monkeypatch.setitem(app.dependency_overrides, get_db, no_db)
    monkeypatch.setitem(app.dependency_overrides, get_db_rw, no_db)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


def as_(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {who}"}


async def make(client, label: str) -> dict:
    res = await client.post(URL, json={"label": label}, headers=as_("owner"))
    assert res.status_code == 201, res.text
    return res.json()


def secret_of(invite: dict) -> str:
    return invite["link"].removeprefix(LINK)


async def listed(client) -> list[dict]:
    res = await client.get(URL, headers=as_("owner"))
    assert res.status_code == 200, res.text
    return res.json()["invites"]


@pytest.mark.asyncio
async def test_the_owner_makes_labeled_links_and_sees_the_newest_first(client):
    assert await listed(client) == []
    mom = await make(client, "  Mom ")
    chat = await make(client, "Family   group chat")

    assert (mom["label"], mom["active"]) == ("Mom", True)
    assert chat["label"] == "Family group chat"
    assert [i["label"] for i in await listed(client)] == ["Family group chat", "Mom"]
    assert mom["link"] != chat["link"] and mom["id"] != chat["id"]
    for invite in (mom, chat):
        # After the "#", so no browser ever sends it to a server's address log.
        page, _, code = invite["link"].partition("#invite=")
        assert page == "https://www.bainluck.com/grade"
        # Long and random enough that nobody guesses one, and never the id.
        assert len(code) >= 22 and invite["id"] not in code


@pytest.mark.asyncio
async def test_each_link_says_how_many_joined_by_it(client, monkeypatch):
    mom, chat = await make(client, "Mom"), await make(client, "Family group chat")
    # There is no real database here, so the count fails. The links are still shown,
    # and a count that is not known is never a zero.
    assert [i["joined"] for i in await listed(client)] == [None, None]

    async def joined_by_link(_db):
        return {mom["id"]: 3}

    monkeypatch.setattr(friends_round_service, "joined_by_link", joined_by_link)
    counts = {i["id"]: i["joined"] for i in await listed(client)}
    assert counts == {mom["id"]: 3, chat["id"]: 0}


@pytest.mark.asyncio
async def test_one_switch_turns_one_link_off_and_on_again(client):
    mom, chat = await make(client, "Mom"), await make(client, "Family group chat")

    off = await client.patch(
        f"{URL}/{mom['id']}", json={"active": False}, headers=as_("owner")
    )
    assert off.status_code == 200 and off.json()["active"] is False
    assert {i["label"]: i["active"] for i in await listed(client)} == {
        "Mom": False,
        "Family group chat": True,
    }

    on = await client.patch(
        f"{URL}/{mom['id']}", json={"active": True}, headers=as_("owner")
    )
    # The same link works again: nobody has to be sent a new one.
    assert on.json()["active"] is True and on.json()["link"] == mom["link"]
    assert chat["link"] in {i["link"] for i in await listed(client)}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "who", ["reader", "labeler", "admin", MACHINE_TOKEN, READONLY_TOKEN, "nobody"]
)
async def test_nobody_but_the_owners_account_can_see_or_change_links(
    client, store, who
):
    mom = await make(client, "Mom")
    reads = store.reads

    answers = [
        await client.get(URL, headers=as_(who)),
        await client.post(URL, json={"label": "Sneaky"}, headers=as_(who)),
        await client.patch(
            f"{URL}/{mom['id']}", json={"active": False}, headers=as_(who)
        ),
    ]
    assert [a.status_code for a in answers] == [403, 403, 403]
    assert secret_of(mom) not in "".join(a.text for a in answers)
    assert store.reads == reads, "refused before anything was read"


@pytest.mark.asyncio
async def test_links_that_cannot_be_read_are_an_error_not_an_empty_list(client, store):
    await make(client, "Mom")
    store.fail_read = True
    assert (await client.get(URL, headers=as_("owner"))).status_code == 503

    # And a link made while the others are unreadable must not replace them.
    held = store.envelope
    assert (
        await client.post(URL, json={"label": "Dad"}, headers=as_("owner"))
    ).status_code == 503
    assert store.envelope is held


@pytest.mark.asyncio
async def test_a_failed_save_is_reported_and_changes_nothing(client, store):
    mom = await make(client, "Mom")
    store.fail_write = True
    res = await client.patch(
        f"{URL}/{mom['id']}", json={"active": False}, headers=as_("owner")
    )
    assert res.status_code == 503
    store.fail_write = False
    assert (await listed(client))[0]["active"] is True


@pytest.mark.asyncio
async def test_two_changes_at_once_keep_both(client, store):
    mom = await make(client, "Mom")

    async def another_tab():
        await make(client, "Family group chat")

    store.meanwhile = another_tab
    res = await client.patch(
        f"{URL}/{mom['id']}", json={"active": False}, headers=as_("owner")
    )
    assert res.status_code == 200
    assert {i["label"]: i["active"] for i in await listed(client)} == {
        "Mom": False,
        "Family group chat": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["", "   ", "x" * 61])
async def test_a_label_is_needed_and_kept_short(client, label):
    res = await client.post(URL, json={"label": label}, headers=as_("owner"))
    assert res.status_code == 422
    assert await listed(client) == []


@pytest.mark.asyncio
async def test_two_links_cannot_share_a_label(client):
    await make(client, "Mom")
    res = await client.post(URL, json={"label": " mom"}, headers=as_("owner"))
    assert res.status_code == 409 and "Mom" in res.json()["detail"]
    assert len(await listed(client)) == 1


@pytest.mark.asyncio
async def test_the_number_of_links_is_bounded(client, monkeypatch):
    monkeypatch.setattr(grader_invites, "MAX_INVITES", 2)
    await make(client, "Mom")
    await make(client, "Dad")
    assert (
        await client.post(URL, json={"label": "One more"}, headers=as_("owner"))
    ).status_code == 409


@pytest.mark.asyncio
async def test_an_unknown_link_is_not_found(client):
    res = await client.patch(
        f"{URL}/nope", json={"active": False}, headers=as_("owner")
    )
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_the_secret_part_of_a_link_stays_out_of_logs_addresses_and_caches(
    client, store, caplog
):
    caplog.set_level(logging.DEBUG)
    mom = await make(client, "Mom")
    off = await client.patch(
        f"{URL}/{mom['id']}", json={"active": False}, headers=as_("owner")
    )
    store.fail_write = True
    failed = await client.patch(
        f"{URL}/{mom['id']}", json={"active": True}, headers=as_("owner")
    )

    secret = secret_of(mom)
    assert secret not in caplog.text
    assert secret not in str(off.request.url) and secret not in failed.text
    page = await client.get(URL, headers=as_("owner"))
    assert page.headers["cache-control"] == "no-store"
