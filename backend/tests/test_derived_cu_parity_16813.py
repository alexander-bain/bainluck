"""Verify both private practice sets through the offline replay and owner routes."""

import pytest

from app.models.models import RankingGrade
from app.utils.derived_cu_review import BATCH_PREFIX
from scripts import derived_cu_parity as parity
from tests.test_private_card_drafts_857 import (
    LIST,
    ROOT,
    client,
    setup,  # noqa: F401 -- pytest fixture
    upload,
)


def _practice(key: str) -> dict:
    return {
        "batch_id": BATCH_PREFIX + key,
        "drafts": [
            {
                "draft_id": f"practice:{key}:{slot}",
                "card": {
                    "source": "guess",
                    "prompt_text": f"Practice {slot}",
                    "sub_text": "Synthetic comparison.",
                    "layout": "binary",
                    "preview_rows": [{"label": "First"}, {"label": "Second"}],
                },
            }
            for slot in range(2)
        ],
    }


@pytest.mark.asyncio
async def test_in_memory_replay_is_count_only_and_keeps_batch_ids_disjoint():
    current, prior = _practice("second"), _practice("first")
    assert await parity.verify_reopen(current, prior) == {
        "reopened": 2,
        "previous_reopened": 2,
    }
    with pytest.raises(ValueError, match="review_id_collision"):
        await parity.verify_reopen(current, current)
    current["drafts"][0]["draft_id"] = prior["drafts"][0]["draft_id"]
    with pytest.raises(ValueError, match="review_id_collision"):
        await parity.verify_reopen(current, prior)
    current["drafts"][0]["draft_id"] = "outside-practice"
    with pytest.raises(ValueError, match="practice_only"):
        await parity.verify_reopen(current, prior)


@pytest.mark.asyncio
async def test_normalization_cannot_mask_a_copy_change():
    current = _practice("second")
    current["drafts"][0]["card"]["sub_text"] += " "
    with pytest.raises(ValueError, match="review_mismatch"):
        await parity.verify_reopen(current, _practice("first"))


@pytest.mark.asyncio
async def test_replay_rejects_loss_of_the_first_set(monkeypatch):
    current, prior = _practice("second"), _practice("first")
    key = current["batch_id"]
    monkeypatch.setattr(parity, "_reopen", lambda batches: {key: batches[key]})
    with pytest.raises(ValueError, match="review_batch_mismatch"):
        await parity.verify_reopen(current, prior)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["lost", "order", "wording", "choices"])
async def test_replay_rejects_reader_drift(monkeypatch, change):
    current, prior = _practice("second"), _practice("first")
    build = parity.labels.build_batch_payload

    def damaged(key, **kwargs):
        result = build(key, **kwargs)
        if key == prior["batch_id"]:
            return result
        rows = result["items"]
        if change == "lost":
            rows.pop()
        elif change == "order":
            rows.reverse()
        elif change == "wording":
            rows[0]["card"]["title"] = "Changed"
        elif change == "choices":
            rows[0]["card"]["preview_rows"].reverse()
        return result

    monkeypatch.setattr(parity.labels, "build_batch_payload", damaged)
    with pytest.raises(ValueError, match=r"^review_.*mismatch$"):
        await parity.verify_reopen(current, prior)


@pytest.mark.asyncio
@pytest.mark.usefixtures("setup")
async def test_january_and_first_replay_reopen_separately_for_owner_only(request):
    from scripts.stage_january_derived_cu import rehearse

    db, _, _ = request.getfixturevalue("setup")
    current, prior, report = await rehearse()
    assert report["faults"] == {}
    stats = report["inbox"]
    counts = {
        prior["batch_id"]: stats["previous_reopened"],
        current["batch_id"]: stats["reopened"],
    }
    expected = {}
    for body in (prior, current):
        key = body["batch_id"]
        response = await upload(body)
        assert response.status_code == 200
        assert response.json() == {"batch_id": key, "count": counts[key]}
        expected[key] = await parity.validate_batch(body)

    for _ in range(2):
        async with client("o") as owner:
            listed = (await owner.get(LIST)).json()["batches"]
            for key, originals in expected.items():
                assert [
                    row["total_items"] for row in listed if row["batch_id"] == key
                ] == [counts[key]]
                detail = await owner.get(ROOT + "/batch/" + key)
                assert detail.status_code == 200
                assert "no-store" in detail.headers["cache-control"]
                actual = detail.json()["items"]
                assert [(row["item_key"], row["card"]) for row in actual] == [
                    (row["item_key"], row["card"]) for row in originals
                ]
    async with client("a") as helper:
        listed = await helper.get(LIST)
        for key in counts:
            assert key not in listed.text
            assert (await helper.get(ROOT + "/batch/" + key)).status_code == 403
    assert db.query(RankingGrade).count() == 0
